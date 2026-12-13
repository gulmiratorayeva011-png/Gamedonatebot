"""Pul bilan bog'liq barcha amallar: atomik, takrorlanishdan himoyalangan."""
import secrets
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from models import Order, Payment, Product, Transaction, User


def new_public_id() -> str:
    return secrets.token_hex(4).upper()


async def create_order(session, user_id: int, product_id: int, qty: int, game_id, nickname, verified: bool, idem_key: str):
    """-> (order|None, error|None). Balans yechish, zaxira va buyurtma bitta tranzaksiyada."""
    try:
        async with session.begin():
            existing = await session.scalar(select(Order).where(Order.idem_key == idem_key))
            if existing:
                return existing, None
            p = await session.scalar(select(Product).where(Product.id == product_id).with_for_update())
            if not p or not p.active:
                return None, "err_unavail"
            if not (p.min_qty <= qty <= p.max_qty):
                return None, "err_unavail"
            if p.stock >= 0 and p.stock < qty:
                return None, "err_stock"
            total = p.price * qty
            row = (await session.execute(
                update(User).where(User.id == user_id, User.balance >= total, User.is_banned.is_(False))
                .values(balance=User.balance - total).returning(User.balance)
            )).first()
            if not row:
                return None, "err_balance"
            if p.stock >= 0:
                p.stock -= qty
            p.sold_count += qty
            order = Order(
                public_id=new_public_id(), user_id=user_id, product_id=p.id, product_name=p.name_uz,
                qty=qty, unit_price=p.price, total=total, game_id=game_id, nickname=nickname,
                nick_verified=verified, status="pending", idem_key=idem_key,
            )
            session.add(order)
            await session.flush()
            session.add(Transaction(user_id=user_id, type="purchase", amount=-total, balance_after=row[0], ref=order.public_id))
        return order, None
    except IntegrityError:
        await session.rollback()
        existing = await session.scalar(select(Order).where(Order.idem_key == idem_key))
        return (existing, None) if existing else (None, "err_unavail")


async def change_status(session, public_id: str, new_status: str, by_user_id: int | None = None):
    """-> (order|None, error|None). Bekor qilishda pul va zaxira qaytariladi (faqat bir marta)."""
    allowed = {
        "pending": {"processing", "done", "cancelled"},
        "processing": {"done", "cancelled"},
    }
    async with session.begin():
        o = await session.scalar(select(Order).where(Order.public_id == public_id).with_for_update())
        if not o:
            return None, "order_not_found"
        if by_user_id is not None and (o.user_id != by_user_id or new_status != "cancelled" or o.status != "pending"):
            return o, "cannot_cancel"
        if new_status not in allowed.get(o.status, set()):
            return o, "cannot_cancel"
        if new_status == "cancelled":
            row = (await session.execute(
                update(User).where(User.id == o.user_id).values(balance=User.balance + o.total).returning(User.balance)
            )).first()
            session.add(Transaction(user_id=o.user_id, type="refund", amount=o.total, balance_after=row[0], ref=o.public_id))
            p = await session.scalar(select(Product).where(Product.id == o.product_id).with_for_update())
            if p:
                if p.stock >= 0:
                    p.stock += o.qty
                p.sold_count = max(0, p.sold_count - o.qty)
        o.status = new_status
    return o, None


async def adjust_balance(session, tg_id: int, delta: int, kind: str, ref: str | None = None):
    """Admin balans qo'shish/ayirish. -> yangi balans yoki None."""
    async with session.begin():
        cond = [User.tg_id == tg_id]
        if delta < 0:
            cond.append(User.balance >= -delta)
        row = (await session.execute(
            update(User).where(*cond).values(balance=User.balance + delta).returning(User.id, User.balance)
        )).first()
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
            .returning(Payment.user_id, Payment.amount)
        )).first()
        if not row:
            return None
        uid, amount = row
        if approve:
            b = (await session.execute(
                update(User).where(User.id == uid).values(balance=User.balance + amount).returning(User.balance)
            )).first()
            session.add(Transaction(user_id=uid, type="topup", amount=amount, balance_after=b[0], ref=f"PAY{payment_id}"))
        tg = await session.scalar(select(User.tg_id).where(User.id == uid))
    return tg, amount
