"""Pul bilan bog'liq barcha amallar: atomik, takrorlanishdan himoyalangan."""
import secrets
from datetime import datetime, timedelta

from sqlalchemy import delete, desc, func, select, update
from sqlalchemy.exc import IntegrityError

import config
from database import Session
from models import (Channel, Favorite, FinancialRecord, Notification, Order, PayCard, Payment, Product, PromoCode, PromoUse,
                    Referral, Review, Setting, Transaction, User)

DEFAULT_REF_BONUS = 2000


def new_public_id() -> str:
    return secrets.token_hex(4).upper()


# ------------------------------------------------------------ sozlamalar / kanallar
async def get_setting(key: str, default: str = "") -> str:
    async with Session() as s:
        row = await s.get(Setting, key)
    return row.value if row else default


async def set_setting(key: str, value) -> None:
    async with Session() as s:
        async with s.begin():
            row = await s.get(Setting, key)
            if row:
                row.value = str(value)
            else:
                s.add(Setting(key=key, value=str(value)))


async def ref_bonus() -> int:
    v = await get_setting("ref_bonus", str(DEFAULT_REF_BONUS))
    return int(v) if v.isdigit() else DEFAULT_REF_BONUS


async def get_channel(kind: str):
    async with Session() as s:
        return await s.scalar(select(Channel).where(Channel.kind == kind, Channel.active.is_(True)).order_by(Channel.id.desc()))


# ------------------------------------------------------------ promokod
async def check_promo(session, user_id: int, code: str, base: int, lock: bool = False):
    """-> (PromoCode|None, chegirma, xato_kaliti|None)"""
    q = select(PromoCode).where(PromoCode.code == (code or "").strip().upper(), PromoCode.active.is_(True))
    if lock:
        q = q.with_for_update()
    pc = await session.scalar(q)
    if (not pc or (pc.expires_at and pc.expires_at < datetime.utcnow())
            or (pc.max_uses and pc.used >= pc.max_uses)):
        return None, 0, "promo_invalid"
    if pc.kind == "balance":
        return None, 0, "promo_balance"  # balansga tushadigan kod: chegirma emas
    used = await session.scalar(select(func.count(PromoUse.id)).where(PromoUse.user_id == user_id, PromoUse.promo_id == pc.id))
    if (used or 0) >= (pc.per_user or 1):
        return None, 0, "promo_used"
    disc = base * pc.percent // 100 if pc.percent else pc.amount
    return pc, min(int(disc), base), None


# ------------------------------------------------------------ buyurtma
async def create_order(session, user_id: int, product_id: int, qty: int, game_id, nickname, verified: bool,
                       idem_key: str, promo_code: str | None = None):
    """-> (order|None, xato_kaliti|None). Bonus/balans yechish, zaxira, promokod va buyurtma bitta tranzaksiyada."""
    try:
        async with session.begin():
            existing = await session.scalar(select(Order).where(Order.idem_key == idem_key))
            if existing:
                return existing, None
            p = await session.scalar(select(Product).where(Product.id == product_id).with_for_update())
            if not p or not p.active or not (p.min_qty <= qty <= p.max_qty):
                return None, "err_unavail"
            if p.stock >= 0 and p.stock < qty:
                return None, "err_stock"
            base = p.price * qty
            pc, disc = None, 0
            if promo_code:
                pc, disc, perr = await check_promo(session, user_id, promo_code, base, lock=True)
                if perr:
                    return None, perr
            total = base - disc
            u = await session.scalar(select(User).where(User.id == user_id).with_for_update())
            if not u or u.is_banned:
                return None, "banned"
            bonus_use = min(u.bonus_balance, total)
            need = total - bonus_use
            if u.balance < need:
                return None, "err_balance"
            u.bonus_balance -= bonus_use
            u.balance -= need
            if p.stock >= 0:
                p.stock -= qty
            p.sold_count += qty
            order = Order(public_id=new_public_id(), user_id=user_id, product_id=p.id, product_name=p.name_uz, qty=qty,
                          unit_price=p.price, discount=disc, total=total, bonus_used=bonus_use,
                          promo_code=pc.code if pc else None, game_id=game_id, nickname=nickname,
                          nick_verified=verified, status="pending", idem_key=idem_key)
            session.add(order)
            await session.flush()
            if need:
                session.add(Transaction(user_id=user_id, type="purchase", amount=-need, balance_after=u.balance, ref=order.public_id))
            if bonus_use:
                session.add(Transaction(user_id=user_id, type="bonus_spend", amount=-bonus_use, balance_after=u.bonus_balance, ref=order.public_id))
            if pc:
                pc.used += 1
                session.add(PromoUse(user_id=user_id, promo_id=pc.id, order_id=order.id))
        return order, None
    except IntegrityError:
        await session.rollback()
        existing = await session.scalar(select(Order).where(Order.idem_key == idem_key))
        return (existing, None) if existing else (None, "err_unavail")


async def change_status(session, public_id: str, new_status: str, by_user_id: int | None = None):
    """-> (order|None, xato|None). Bekor qilishda pul/bonus/zaxira/promokod qaytadi (bir marta).
    'done' bo'lganda referal bonusi (birinchi bajarilgan xarid uchun) beriladi."""
    allowed = {"pending": {"processing", "done", "cancelled"}, "processing": {"done", "cancelled"}}
    async with session.begin():
        o = await session.scalar(select(Order).where(Order.public_id == public_id).with_for_update())
        if not o:
            return None, "order_not_found"
        if by_user_id is not None and (o.user_id != by_user_id or new_status != "cancelled" or o.status != "pending"):
            return o, "cannot_cancel"
        if new_status not in allowed.get(o.status, set()):
            return o, "cannot_cancel"
        if new_status == "cancelled":
            pay = o.total - (o.bonus_used or 0)
            bonus = o.bonus_used or 0
            row = (await session.execute(
                update(User).where(User.id == o.user_id)
                .values(balance=User.balance + pay, bonus_balance=User.bonus_balance + bonus)
                .returning(User.balance, User.bonus_balance))).first()
            if pay:
                session.add(Transaction(user_id=o.user_id, type="refund", amount=pay, balance_after=row[0], ref=o.public_id))
            if bonus:
                session.add(Transaction(user_id=o.user_id, type="bonus_refund", amount=bonus, balance_after=row[1], ref=o.public_id))
            p = await session.scalar(select(Product).where(Product.id == o.product_id).with_for_update())
            if p:
                if p.stock >= 0:
                    p.stock += o.qty
                p.sold_count = max(0, p.sold_count - o.qty)
            if o.promo_code:
                pc = await session.scalar(select(PromoCode).where(PromoCode.code == o.promo_code).with_for_update())
                if pc:
                    pc.used = max(0, pc.used - 1)
                await session.execute(delete(PromoUse).where(PromoUse.order_id == o.id))
        if new_status == "done":
            buyer_tg = await session.scalar(select(User.tg_id).where(User.id == o.user_id))
            ref = await session.scalar(select(Referral).where(Referral.referred_tg_id == buyer_tg, Referral.bonus_paid == 0).with_for_update())
            if ref:
                st = await session.get(Setting, "ref_bonus")
                bonus = int(st.value) if st and st.value.isdigit() else DEFAULT_REF_BONUS
                if bonus > 0:
                    r = (await session.execute(
                        update(User).where(User.tg_id == ref.referrer_tg_id).values(bonus_balance=User.bonus_balance + bonus)
                        .returning(User.id, User.bonus_balance))).first()
                    if r:
                        ref.bonus_paid = bonus
                        session.add(Transaction(user_id=r[0], type="ref_bonus", amount=bonus, balance_after=r[1], ref=o.public_id))
                        o._ref_notify = (ref.referrer_tg_id, bonus)
        if new_status == "done":  # cashback: bajarilgan buyurtma summasidan foiz, bonus balansga
            st = await session.get(Setting, "cashback_pct")
            pct = int(st.value) if st and st.value.isdigit() and int(st.value) <= 50 else 0
            cb = o.total * pct // 100
            if cb > 0:
                r = (await session.execute(update(User).where(User.id == o.user_id)
                                           .values(bonus_balance=User.bonus_balance + cb).returning(User.bonus_balance))).first()
                session.add(Transaction(user_id=o.user_id, type="cashback", amount=cb, balance_after=r[0], ref=o.public_id))
                session.add(FinancialRecord(kind="cashback", amount=cb, ref=o.public_id, note="cashback"))
                o.cashback = cb
            rn = getattr(o, "_ref_notify", None)
            if rn:
                session.add(FinancialRecord(kind="bonus", amount=rn[1], ref=o.public_id, note="referal bonusi"))
        o.status = new_status
    return o, None


# ------------------------------------------------------------ balans
async def adjust_balance(session, tg_id: int, delta: int, kind: str, ref: str | None = None):
    """Admin balans qo'shish/ayirish. -> yangi balans yoki None."""
    async with session.begin():
        cond = [User.tg_id == tg_id]
        if delta < 0:
            cond.append(User.balance >= -delta)
        row = (await session.execute(
            update(User).where(*cond).values(balance=User.balance + delta).returning(User.id, User.balance))).first()
        if not row:
            return None
        session.add(Transaction(user_id=row[0], type=kind, amount=delta, balance_after=row[1], ref=ref))
    return row[1]


async def resolve_payment(session, payment_id: int, approve: bool, admin_tg: int):
    """To'lovni bir marta qayta ishlash. -> (user_tg_id, amount) yoki None (allaqachon ishlangan)."""
    async with session.begin():
        row = (await session.execute(
            update(Payment).where(Payment.id == payment_id, Payment.status == "pending")
            .values(status="approved" if approve else "rejected", processed_by=admin_tg)
            .returning(Payment.user_id, Payment.amount))).first()
        if not row:
            return None
        uid, amount = row
        if approve:
            b = (await session.execute(
                update(User).where(User.id == uid).values(balance=User.balance + amount).returning(User.balance))).first()
            session.add(Transaction(user_id=uid, type="topup", amount=amount, balance_after=b[0], ref=f"PAY{payment_id}"))
        tg = await session.scalar(select(User.tg_id).where(User.id == uid))
    return tg, amount


# ------------------------------------------------------------ statistika
async def get_stats() -> dict:
    local = datetime.utcnow() + timedelta(hours=5)  # Toshkent
    d0 = local.replace(hour=0, minute=0, second=0, microsecond=0)
    day0, month0 = d0 - timedelta(hours=5), d0.replace(day=1) - timedelta(hours=5)

    def rev(since):
        return select(func.coalesce(func.sum(Order.total), 0)).where(Order.status == "done", Order.created_at >= since)

    async with Session() as s:
        return {
            "users": await s.scalar(select(func.count(User.id))) or 0,
            "new_today": await s.scalar(select(func.count(User.id)).where(User.created_at >= day0)) or 0,
            "orders": await s.scalar(select(func.count(Order.id))) or 0,
            "pending": await s.scalar(select(func.count(Order.id)).where(Order.status.in_(["pending", "processing"]))) or 0,
            "today": await s.scalar(rev(day0)) or 0,
            "month": await s.scalar(rev(month0)) or 0,
            "total": await s.scalar(select(func.coalesce(func.sum(Order.total), 0)).where(Order.status == "done")) or 0,
        }


async def redeem_promo(session, user_id: int, code: str):
    """Balansga pul tushiradigan promokod. -> (summa|None, xato_kaliti|None). Bir foydalanuvchi limitdan oshib ishlata olmaydi."""
    async with session.begin():
        pc = await session.scalar(select(PromoCode).where(
            PromoCode.code == (code or "").strip().upper(), PromoCode.active.is_(True)).with_for_update())
        if (not pc or (pc.expires_at and pc.expires_at < datetime.utcnow())
                or (pc.max_uses and pc.used >= pc.max_uses)):
            return None, "promo_invalid"
        if pc.kind != "balance":
            return None, "promo_discount_only"
        used = await session.scalar(select(func.count(PromoUse.id)).where(PromoUse.user_id == user_id, PromoUse.promo_id == pc.id))
        if (used or 0) >= (pc.per_user or 1):
            return None, "promo_used"
        row = (await session.execute(
            update(User).where(User.id == user_id, User.is_banned.is_(False))
            .values(balance=User.balance + pc.amount).returning(User.balance))).first()
        if not row:
            return None, "banned"
        pc.used += 1
        session.add(PromoUse(user_id=user_id, promo_id=pc.id, order_id=None))
        session.add(Transaction(user_id=user_id, type="promo", amount=pc.amount, balance_after=row[0], ref=pc.code))
        amount = pc.amount
    return amount, None


async def list_cards() -> list[dict]:
    async with Session() as s:
        cards = (await s.scalars(select(PayCard).where(PayCard.active.is_(True)).order_by(PayCard.id))).all()
    out = [{"id": c.id, "number": c.number, "holder": c.holder, "bank": c.bank or ""} for c in cards]
    if not out and config.CARD_NUMBER:  # eski usul: .env dagi karta
        out = [{"id": 0, "number": config.CARD_NUMBER, "holder": config.CARD_HOLDER, "bank": ""}]
    return out


async def min_topup() -> int:
    v = await get_setting("min_topup", "")
    return int(v) if v.isdigit() and int(v) > 0 else config.MIN_TOPUP


async def get_ui() -> dict:
    """Menyu dizayni sozlamalari: {'style_shop': 'primary', 'icon_shop': '<emoji id>'}"""
    async with Session() as s:
        rows = (await s.scalars(select(Setting).where(Setting.key.like("ui\\_%", escape="\\")))).all()
    return {r.key[3:]: r.value for r in rows}


# ------------------------------------------------------------------ bildirishnoma, sevimli, baho, reyting, moliya
async def add_notification(user_id: int, kind: str, text: str) -> None:
    try:
        async with Session() as s:
            async with s.begin():
                s.add(Notification(user_id=user_id, kind=kind, text=text[:1000]))
    except Exception:
        pass


async def cashback_pct() -> int:
    v = await get_setting("cashback_pct", "0")
    return int(v) if v.isdigit() and int(v) <= 50 else 0


async def toggle_favorite(user_id: int, product_id: int) -> bool:
    """-> True (qo'shildi) / False (olib tashlandi)"""
    async with Session() as s:
        async with s.begin():
            row = await s.scalar(select(Favorite).where(Favorite.user_id == user_id, Favorite.product_id == product_id))
            if row:
                await s.delete(row)
                return False
            s.add(Favorite(user_id=user_id, product_id=product_id))
            return True


async def favorite_ids(user_id: int) -> list[int]:
    async with Session() as s:
        return list((await s.scalars(select(Favorite.product_id).where(Favorite.user_id == user_id))).all())


async def add_review(user_id: int, public_id: str, stars: int, comment: str | None = None):
    """Faqat o'zining BAJARILGAN buyurtmasiga, bir marta. -> xato kaliti yoki None"""
    if not 1 <= stars <= 5:
        return "bad_stars"
    async with Session() as s:
        async with s.begin():
            o = await s.scalar(select(Order).where(Order.public_id == public_id, Order.user_id == user_id))
            if not o or o.status != "done":
                return "not_allowed"
            if await s.scalar(select(Review.id).where(Review.order_id == o.id)):
                return "already"
            s.add(Review(user_id=user_id, product_id=o.product_id, order_id=o.id, stars=stars, comment=(comment or "").strip()[:500] or None))
    return None


async def get_ratings() -> dict:
    async with Session() as s:
        rows = (await s.execute(select(Review.product_id, func.avg(Review.stars), func.count(Review.id))
                                .where(Review.visible.is_(True)).group_by(Review.product_id))).all()
    return {r[0]: (round(float(r[1]), 1), r[2]) for r in rows}


async def get_leaderboard(period: str = "week", limit: int = 10) -> list[dict]:
    since = None
    if period == "week":
        since = datetime.utcnow() - timedelta(days=7)
    elif period == "month":
        since = (datetime.utcnow() + timedelta(hours=5)).replace(day=1, hour=0, minute=0, second=0, microsecond=0) - timedelta(hours=5)
    q = (select(User.first_name, func.sum(Order.total).label("s"), func.count(Order.id))
         .join(User, User.id == Order.user_id).where(Order.status == "done")
         .group_by(User.id, User.first_name).order_by(desc("s")).limit(limit))
    if since:
        q = q.where(Order.created_at >= since)
    async with Session() as s:
        rows = (await s.execute(q)).all()
    return [{"name": (r[0] or "?")[:3] + "***", "total": int(r[1] or 0), "orders": r[2]} for r in rows]  # maxfiy: ism qisqartiriladi


async def promo_users(promo_id: int, limit: int = 40):
    async with Session() as s:
        return (await s.execute(
            select(User.first_name, User.username, User.tg_id, func.count(PromoUse.id))
            .join(User, User.id == PromoUse.user_id).where(PromoUse.promo_id == promo_id)
            .group_by(User.id, User.first_name, User.username, User.tg_id).limit(limit))).all()


async def get_finance(period: str = "day") -> dict:
    local = datetime.utcnow() + timedelta(hours=5)
    d0 = local.replace(hour=0, minute=0, second=0, microsecond=0)
    since = {"day": d0 - timedelta(hours=5), "month": d0.replace(day=1) - timedelta(hours=5)}.get(period)

    def fr(kind):
        q = select(func.coalesce(func.sum(FinancialRecord.amount), 0)).where(FinancialRecord.kind == kind)
        return q.where(FinancialRecord.created_at >= since) if since else q

    oq = select(func.coalesce(func.sum(Order.total), 0), func.count(Order.id)).where(Order.status == "done")
    if since:
        oq = oq.where(Order.created_at >= since)
    async with Session() as s:
        revenue, orders = (await s.execute(oq)).first()
        cashback = await s.scalar(fr("cashback")) or 0
        bonus = await s.scalar(fr("bonus")) or 0
        expense = await s.scalar(fr("expense")) or 0
    revenue = int(revenue or 0)
    return {"revenue": revenue, "orders": orders, "cashback": int(cashback), "bonus": int(bonus), "expense": int(expense),
            "net": revenue - int(expense) - int(cashback) - int(bonus)}
