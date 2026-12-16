"""Admin Mini App uchun to'liq boshqaruv API. Har bir so'rovda Telegram initData imzosi va admin huquqi serverda tekshiriladi."""
import asyncio
import base64
import logging
import re
import secrets
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import desc, func, or_, select

import admin2
import botctx
import bot as botmod
import channels
import config
from admin import save_channel
from api import admin_user, dt, order_dict
from database import Session
from i18n import t
from models import (Admin, Category, Channel, FinancialRecord, Media, Order, PayCard, Product, PromoCode, PromoUse, Referral,
                    SupportChat, SupportMessage, User)
from services import (adjust_balance, cashback_pct, get_finance, get_stats, min_topup, promo_users, ref_bonus, set_setting, get_ui)

log = logging.getLogger("admin_api")
router = APIRouter(prefix="/api/admin")
GAMES_OK = {"roblox", "pubg", "standoff2", "freefire", "custom"}


def bad(code: str, status: int = 400):
    raise HTTPException(status, code)


def need_bot():
    if not botctx.bot:
        bad("bot_off", 503)
    return botctx.bot


# ------------------------------------------------------------------ statistika / moliya
@router.get("/stats")
async def stats(_: User = Depends(admin_user)):
    return await get_stats()


@router.get("/finance")
async def finance(period: str = "day", _: User = Depends(admin_user)):
    return await get_finance(period if period in ("day", "month", "all") else "day")


class ExpenseIn(BaseModel):
    amount: int
    note: str = ""


@router.post("/expense")
async def expense(b: ExpenseIn, _: User = Depends(admin_user)):
    if b.amount <= 0 or b.amount > 10_000_000_000:
        bad("bad_value")
    async with Session() as s:
        async with s.begin():
            s.add(FinancialRecord(kind="expense", amount=b.amount, note=b.note[:200] or None))
    return {"ok": True}


# ------------------------------------------------------------------ buyurtmalar
@router.get("/orders")
async def orders(status: str = "active", q: str = "", _: User = Depends(admin_user)):
    qy = select(Order).order_by(Order.id.desc()).limit(40)
    if q.strip():
        qy = qy.where(Order.public_id == q.strip().upper())
    elif status == "active":
        qy = qy.where(Order.status.in_(["pending", "processing"]))
    elif status in ("done", "cancelled"):
        qy = qy.where(Order.status == status)
    async with Session() as s:
        rows = (await s.scalars(qy)).all()
        users = {u.id: u for u in (await s.scalars(select(User).where(User.id.in_([o.user_id for o in rows])))).all()} if rows else {}
    return [{**order_dict(o), "user": (users[o.user_id].first_name or "") if o.user_id in users else "",
             "utg": users[o.user_id].tg_id if o.user_id in users else None} for o in rows]


class StatusIn(BaseModel):
    pid: str
    status: str


@router.post("/status")
async def status(b: StatusIn, _: User = Depends(admin_user)):
    if b.status not in ("processing", "done", "cancelled"):
        bad("bad_status")
    o, err = await botmod.apply_status(need_bot(), b.pid, b.status)
    if err:
        bad(err)
    return {"ok": True, "status": o.status}


# ------------------------------------------------------------------ rasm yuklash (telefondan yoki havola)
async def _store(data: bytes, mime: str) -> str:
    async with Session() as s:
        async with s.begin():
            m = Media(data=data, mime=mime)
            s.add(m)
            await s.flush()
            mid = m.id
    return f"/media/{mid}"


class UpIn(BaseModel):
    data: str


@router.post("/upload")
async def upload(b: UpIn, _: User = Depends(admin_user)):
    head, _, body = b.data.partition(",")
    mime = (re.match(r"data:([\w/+.-]+);base64", head) or [None, "image/jpeg"])[1]
    if mime not in admin2.ALLOWED_IMG:
        bad("bad_image")
    try:
        raw = base64.b64decode(body or head)
    except Exception:
        bad("bad_image")
    if not raw or len(raw) > 4_000_000:
        bad("bad_image")
    return {"url": await _store(raw, mime)}


class UrlIn(BaseModel):
    url: str


@router.post("/upload_url")
async def upload_url(b: UrlIn, _: User = Depends(admin_user)):
    got = await admin2.fetch_image(b.url.strip())
    if not got:
        bad("bad_image")
    return {"url": await _store(*got)}


# ------------------------------------------------------------------ kategoriyalar (o'yinlar)
@router.get("/categories")
async def categories(_: User = Depends(admin_user)):
    async with Session() as s:
        cats = (await s.scalars(select(Category).order_by(Category.sort, Category.id))).all()
        counts = dict((await s.execute(select(Product.category_id, func.count(Product.id)).group_by(Product.category_id))).all())
    return [{"id": c.id, "emoji": c.emoji, "uz": c.name_uz, "ru": c.name_ru, "en": c.name_en, "badge": c.badge or "", "grp": c.grp or "games",
             "image": c.image_url, "active": c.active, "products": counts.get(c.id, 0)} for c in cats]


class CatIn(BaseModel):
    id: int | None = None
    emoji: str
    uz: str
    ru: str = ""
    en: str = ""
    badge: str = ""
    grp: str = "games"
    image: str | None = None  # None = o'zgartirmaslik, "" = olib tashlash
    active: bool = True


@router.post("/category")
async def category(b: CatIn, _: User = Depends(admin_user)):
    if not (1 <= len(b.emoji) <= 8) or not (2 <= len(b.uz) <= 64) or b.grp not in ("games", "services") or len(b.badge) > 16:
        bad("bad_value")
    ru, en = b.ru.strip() or b.uz, b.en.strip() or b.uz
    async with Session() as s:
        async with s.begin():
            if b.id:
                c = await s.get(Category, b.id)
                if not c:
                    bad("not_found", 404)
            else:
                top = await s.scalar(select(func.coalesce(func.max(Category.sort), 0)).select_from(Category))
                c = Category(slug="c" + secrets.token_hex(3), sort=(top or 0) + 1)
                s.add(c)
            c.emoji, c.name_uz, c.name_ru, c.name_en, c.badge, c.grp, c.active = b.emoji, b.uz, ru, en, b.badge, b.grp, b.active
            if b.image is not None:
                c.image_url = b.image or None
    return {"ok": True}


class IdIn(BaseModel):
    id: int


@router.post("/category/delete")
async def category_delete(b: IdIn, _: User = Depends(admin_user)):
    async with Session() as s:
        n = await s.scalar(select(func.count(Product.id)).where(Product.category_id == b.id))
    if n:
        bad("has_products")
    async with Session() as s:
        async with s.begin():
            c = await s.get(Category, b.id)
            if c:
                await s.delete(c)
    return {"ok": True}


# ------------------------------------------------------------------ mahsulotlar
@router.get("/products")
async def products(_: User = Depends(admin_user)):
    async with Session() as s:
        ps = (await s.scalars(select(Product).order_by(Product.category_id, Product.id).limit(500))).all()
    return [{"id": p.id, "cat": p.category_id, "uz": p.name_uz, "ru": p.name_ru, "en": p.name_en, "duz": p.desc_uz, "dru": p.desc_ru,
             "den": p.desc_en, "price": p.price, "stock": p.stock, "max": p.max_qty, "game": p.game or "", "active": p.active,
             "image": p.image_url, "sold": p.sold_count} for p in ps]


class ProdIn(BaseModel):
    id: int | None = None
    cat: int
    uz: str
    ru: str = ""
    en: str = ""
    duz: str = ""
    dru: str = ""
    den: str = ""
    price: int
    stock: int = -1
    max: int = 1
    game: str = ""
    active: bool = True
    image: str | None = None


@router.post("/product")
async def product(b: ProdIn, _: User = Depends(admin_user)):
    if (not 2 <= len(b.uz) <= 128 or b.price <= 0 or b.stock < -1 or not 1 <= b.max <= 1000 or (b.game and b.game not in GAMES_OK)):
        bad("bad_value")
    ru, en = b.ru.strip() or b.uz, b.en.strip() or b.uz
    async with Session() as s:
        async with s.begin():
            if not await s.get(Category, b.cat):
                bad("not_found", 404)
            if b.id:
                p = await s.get(Product, b.id)
                if not p:
                    bad("not_found", 404)
            else:
                p = Product(category_id=b.cat, price=b.price)
                s.add(p)
            p.category_id, p.name_uz, p.name_ru, p.name_en = b.cat, b.uz, ru, en
            p.desc_uz, p.desc_ru, p.desc_en = b.duz, b.dru or b.duz, b.den or b.duz
            p.price, p.stock, p.max_qty, p.active = b.price, b.stock, b.max, b.active
            p.min_qty = min(p.min_qty or 1, b.max)
            p.game, p.requires_game_id = (b.game or None), bool(b.game)
            if b.image is not None:
                p.image_url = b.image or None
    return {"ok": True}


@router.post("/product/delete")
async def product_delete(b: IdIn, _: User = Depends(admin_user)):
    async with Session() as s:
        n = await s.scalar(select(func.count(Order.id)).where(Order.product_id == b.id))
    async with Session() as s:
        async with s.begin():
            p = await s.get(Product, b.id)
            if p and n:
                p.active = False
            elif p:
                await s.delete(p)
    return {"ok": True, "hidden": bool(n)}


# ------------------------------------------------------------------ foydalanuvchilar
@router.get("/users")
async def users(q: str = "", _: User = Depends(admin_user)):
    q = q.strip().lstrip("@")
    qy = select(User).order_by(User.id.desc()).limit(20)
    if q.isdigit():
        qy = qy.where(User.tg_id == int(q))
    elif q:
        qy = qy.where(or_(User.username.ilike(f"%{q}%"), User.first_name.ilike(f"%{q}%")))
    async with Session() as s:
        rows = (await s.scalars(qy)).all()
    return [{"tg": u.tg_id, "name": u.first_name or "", "username": u.username or "", "balance": u.balance, "bonus": u.bonus_balance,
             "banned": u.is_banned, "lang": u.lang or ""} for u in rows]


class BalIn(BaseModel):
    tg: int
    amount: int
    mode: str


@router.post("/user/balance")
async def user_balance(b: BalIn, me: User = Depends(admin_user)):
    if b.amount <= 0 or b.amount > 1_000_000_000 or b.mode not in ("add", "sub"):
        bad("bad_value")
    delta = b.amount if b.mode == "add" else -b.amount
    async with Session() as s:
        new = await adjust_balance(s, b.tg, delta, "admin_add" if delta > 0 else "admin_sub", ref=f"adm{me.tg_id}")
    if new is None:
        bad("err_balance")
    if botctx.bot:
        try:
            u = await botmod.get_user(b.tg)
            await botctx.bot.send_message(b.tg, f"💰 {'+' if delta > 0 else ''}{botmod.money(delta, u.lang)}")
        except Exception:
            pass
    return {"balance": new}


class BanIn(BaseModel):
    tg: int
    ban: bool


@router.post("/user/ban")
async def user_ban(b: BanIn, _: User = Depends(admin_user)):
    async with Session() as s:
        async with s.begin():
            u = await s.scalar(select(User).where(User.tg_id == b.tg))
            if not u:
                bad("not_found", 404)
            u.is_banned = b.ban
    return {"ok": True}


class MsgIn(BaseModel):
    tg: int
    text: str


@router.post("/user/message")
async def user_message(b: MsgIn, _: User = Depends(admin_user)):
    if not 1 <= len(b.text) <= 3500:
        bad("bad_value")
    try:
        await need_bot().send_message(b.tg, botmod.e(b.text))
    except HTTPException:
        raise
    except Exception:
        bad("send_failed")
    return {"ok": True}


# ------------------------------------------------------------------ promokodlar
@router.get("/promos")
async def promos(_: User = Depends(admin_user)):
    async with Session() as s:
        ps = (await s.scalars(select(PromoCode).order_by(PromoCode.id.desc()).limit(50))).all()
    return [{"id": p.id, "code": p.code, "kind": "balance" if p.kind == "balance" else ("percent" if p.percent else "fixed"),
             "value": p.amount if (p.kind == "balance" or not p.percent) else p.percent, "used": p.used, "max": p.max_uses,
             "per": p.per_user, "exp": dt(p.expires_at) if p.expires_at else "", "active": p.active} for p in ps]


class PromoIn(BaseModel):
    code: str
    kind: str
    value: int
    limit: int = 0
    per_user: int = 1
    days: int = 0


@router.post("/promo")
async def promo(b: PromoIn, _: User = Depends(admin_user)):
    code = secrets.token_hex(3).upper() if b.code.strip().lower() == "auto" else b.code.strip().upper()
    ok_val = 1 <= b.value <= (100 if b.kind == "percent" else 100_000_000)
    if (not re.fullmatch(r"[A-Z0-9_]{3,20}", code) or b.kind not in ("balance", "percent", "fixed") or not ok_val
            or b.limit < 0 or (b.kind == "balance" and b.limit < 1) or not 1 <= b.per_user <= 100 or b.days < 0):
        bad("bad_value")
    async with Session() as s:
        if await s.scalar(select(PromoCode.id).where(PromoCode.code == code)):
            bad("exists")
    async with Session() as s:
        async with s.begin():
            pc = PromoCode(code=code, kind="balance" if b.kind == "balance" else "discount", percent=b.value if b.kind == "percent" else 0,
                           amount=b.value if b.kind != "percent" else 0, max_uses=b.limit, per_user=b.per_user, active=True,
                           expires_at=datetime.utcnow() + timedelta(days=b.days) if b.days else None)
            s.add(pc)
            await s.flush()
            pid = pc.id
    posted = await channels.on_promo_created(pid)
    return {"ok": True, "code": code, "posted": posted}


@router.post("/promo/toggle")
async def promo_toggle(b: IdIn, _: User = Depends(admin_user)):
    async with Session() as s:
        async with s.begin():
            p = await s.get(PromoCode, b.id)
            if not p:
                bad("not_found", 404)
            p.active = not p.active
    return {"ok": True}


@router.get("/promo/users")
async def promo_who(id: int, _: User = Depends(admin_user)):
    return [{"name": r[0] or "", "username": r[1] or "", "tg": r[2], "times": r[3]} for r in await promo_users(id)]


# ------------------------------------------------------------------ kartalar
@router.get("/cards")
async def cards(_: User = Depends(admin_user)):
    async with Session() as s:
        cs = (await s.scalars(select(PayCard).order_by(PayCard.id))).all()
    return [{"id": c.id, "number": c.number, "holder": c.holder, "bank": c.bank or "", "active": c.active} for c in cs]


class CardIn(BaseModel):
    number: str
    holder: str
    bank: str = ""


@router.post("/card")
async def card(b: CardIn, _: User = Depends(admin_user)):
    digits = re.sub(r"\D", "", b.number)
    if not 12 <= len(digits) <= 19 or not 2 <= len(b.holder.strip()) <= 64:
        bad("bad_value")
    async with Session() as s:
        async with s.begin():
            s.add(PayCard(number=digits, holder=b.holder.strip(), bank=b.bank.strip()[:64] or None, active=True))
    return {"ok": True}


@router.post("/card/toggle")
async def card_toggle(b: IdIn, _: User = Depends(admin_user)):
    async with Session() as s:
        async with s.begin():
            c = await s.get(PayCard, b.id)
            if c:
                c.active = not c.active
    return {"ok": True}


@router.post("/card/delete")
async def card_delete(b: IdIn, _: User = Depends(admin_user)):
    async with Session() as s:
        async with s.begin():
            c = await s.get(PayCard, b.id)
            if c:
                await s.delete(c)
    return {"ok": True}


# ------------------------------------------------------------------ kanallar
@router.get("/channels")
async def channels_list(_: User = Depends(admin_user)):
    async with Session() as s:
        cs = (await s.scalars(select(Channel).order_by(Channel.kind, Channel.id))).all()
    return [{"id": c.id, "kind": c.kind, "name": c.username or c.chat_id, "chat": c.chat_id} for c in cs]


class ChanIn(BaseModel):
    kind: str
    ref: str


@router.post("/channel")
async def channel_add(b: ChanIn, _: User = Depends(admin_user)):
    if b.kind not in ("required", "promo", "orders"):
        bad("bad_value")
    try:
        chat, warn = await save_channel(need_bot(), b.kind, b.ref.strip())
    except HTTPException:
        raise
    except Exception:
        bad("channel_not_found")
    return {"ok": True, "title": chat.title, "warn": warn}


@router.post("/channel/delete")
async def channel_delete(b: IdIn, _: User = Depends(admin_user)):
    async with Session() as s:
        async with s.begin():
            c = await s.get(Channel, b.id)
            if c:
                await s.delete(c)
    return {"ok": True}


# ------------------------------------------------------------------ sozlamalar / referal
@router.get("/settings")
async def settings(_: User = Depends(admin_user)):
    return {"min_topup": await min_topup(), "cashback_pct": await cashback_pct(), "ref_bonus": await ref_bonus()}


class SetIn(BaseModel):
    min_topup: int | None = None
    cashback_pct: int | None = None
    ref_bonus: int | None = None


@router.post("/settings")
async def settings_save(b: SetIn, _: User = Depends(admin_user)):
    if b.min_topup is not None:
        if not 1 <= b.min_topup <= 100_000_000:
            bad("bad_value")
        await set_setting("min_topup", b.min_topup)
    if b.cashback_pct is not None:
        if not 0 <= b.cashback_pct <= 50:
            bad("bad_value")
        await set_setting("cashback_pct", b.cashback_pct)
    if b.ref_bonus is not None:
        if not 0 <= b.ref_bonus <= 10_000_000:
            bad("bad_value")
        await set_setting("ref_bonus", b.ref_bonus)
    return {"ok": True}


@router.get("/referrals")
async def referrals(_: User = Depends(admin_user)):
    async with Session() as s:
        total = await s.scalar(select(func.count(Referral.id))) or 0
        paid = await s.scalar(select(func.coalesce(func.sum(Referral.bonus_paid), 0))) or 0
        top = (await s.execute(select(Referral.referrer_tg_id, func.count(Referral.id).label("c")).group_by(Referral.referrer_tg_id)
                               .order_by(desc("c")).limit(5))).all()
        names = {u.tg_id: u.first_name for u in (await s.scalars(select(User).where(User.tg_id.in_([r[0] for r in top])))).all()} if top else {}
    return {"count": total, "paid": int(paid), "bonus": await ref_bonus(),
            "top": [{"tg": r[0], "name": names.get(r[0]) or "", "count": r[1]} for r in top]}


# ------------------------------------------------------------------ ommaviy xabar
_bc = {"running": False}


async def _run_bc(admin_tg: int, text: str):
    ok = fail = 0
    try:
        async with Session() as s:
            ids = (await s.scalars(select(User.tg_id).where(User.is_banned.is_(False)))).all()
        for tg in ids:
            try:
                await botctx.bot.send_message(tg, text)
                ok += 1
            except Exception:
                fail += 1
            await asyncio.sleep(0.05)
    finally:
        _bc["running"] = False
    try:
        await botctx.bot.send_message(admin_tg, f"📣 Yuborildi: <b>{ok}</b> ta, xato: {fail} ta.")
    except Exception:
        pass


class BcIn(BaseModel):
    text: str


@router.post("/broadcast")
async def broadcast(b: BcIn, me: User = Depends(admin_user)):
    need_bot()
    if not 1 <= len(b.text.strip()) <= 3500:
        bad("bad_value")
    if _bc["running"]:
        bad("busy", 409)
    _bc["running"] = True  # ikki marta bosilsa, ikkinchi yuborish bo'lmaydi
    async with Session() as s:
        n = await s.scalar(select(func.count(User.id)).where(User.is_banned.is_(False))) or 0
    asyncio.create_task(_run_bc(me.tg_id, botmod.e(b.text.strip())))
    return {"started": n}


# ------------------------------------------------------------------ murojaatlar (operator chat)
@router.get("/support")
async def support(_: User = Depends(admin_user)):
    out = []
    async with Session() as s:
        chats = (await s.scalars(select(SupportChat).where(SupportChat.status == "open").order_by(SupportChat.id.desc()).limit(20))).all()
        for c in chats:
            last = await s.scalar(select(SupportMessage).where(SupportMessage.chat_id == c.id).order_by(SupportMessage.id.desc()).limit(1))
            u = await s.get(User, c.user_id)
            out.append({"id": c.id, "name": u.first_name or "", "tg": u.tg_id, "text": ((last.text or "📎 fayl") if last else "")[:300],
                        "unanswered": bool(last and not last.from_operator)})
    return out


class ReplyIn(BaseModel):
    id: int
    text: str


@router.post("/support/reply")
async def support_reply(b: ReplyIn, me: User = Depends(admin_user)):
    if not 1 <= len(b.text.strip()) <= 3500:
        bad("bad_value")
    async with Session() as s:
        async with s.begin():
            c = await s.get(SupportChat, b.id)
            u = await s.get(User, c.user_id) if c else None
            if not u:
                bad("not_found", 404)
            c.operator_tg_id = me.tg_id
            s.add(SupportMessage(chat_id=c.id, from_operator=True, text=b.text.strip()))
    try:
        await need_bot().send_message(u.tg_id, t(u.lang, "sup_reply", text=botmod.e(b.text.strip())))
    except HTTPException:
        raise
    except Exception:
        bad("send_failed")
    return {"ok": True}


@router.post("/support/close")
async def support_close(b: IdIn, _: User = Depends(admin_user)):
    async with Session() as s:
        async with s.begin():
            c = await s.get(SupportChat, b.id)
            u = await s.get(User, c.user_id) if c else None
            if c:
                c.status = "closed"
    if u and botctx.bot:
        try:
            await botctx.bot.send_message(u.tg_id, t(u.lang, "sup_closed"))
        except Exception:
            pass
    return {"ok": True}


# ------------------------------------------------------------------ menyu dizayni (rang)
@router.get("/ui")
async def ui(_: User = Depends(admin_user)):
    ui_ = await get_ui()
    return [{"key": k, "label": t("uz", f"menu_{k}"), "style": ui_.get(f"style_{k}", botmod.UI_STYLE_DEFAULT[k]), "icon": bool(ui_.get(f"icon_{k}"))}
            for k in botmod.UI_KEYS]


class UiIn(BaseModel):
    key: str
    style: str


@router.post("/ui")
async def ui_set(b: UiIn, _: User = Depends(admin_user)):
    if b.key not in botmod.UI_KEYS or b.style not in ("primary", "success", "danger", "none"):
        bad("bad_value")
    await set_setting(f"ui_style_{b.key}", b.style)
    return {"ok": True}


# ------------------------------------------------------------------ adminlar
@router.get("/admins")
async def admins(_: User = Depends(admin_user)):
    async with Session() as s:
        rows = (await s.scalars(select(Admin).order_by(Admin.id))).all()
    return [{"tg": a.tg_id, "owner": a.tg_id in config.ADMIN_IDS} for a in rows]


class TgIn(BaseModel):
    tg: int


@router.post("/admin")
async def admin_add(b: TgIn, _: User = Depends(admin_user)):
    async with Session() as s:
        async with s.begin():
            if not await s.scalar(select(Admin.id).where(Admin.tg_id == b.tg)):
                s.add(Admin(tg_id=b.tg, role="admin"))
    if botctx.bot:
        try:
            await botctx.bot.send_message(b.tg, "👑 Siz admin qilindingiz. /start ni bosing.")
        except Exception:
            pass
    return {"ok": True}


@router.post("/admin/delete")
async def admin_delete(b: TgIn, me: User = Depends(admin_user)):
    if b.tg in config.ADMIN_IDS or b.tg == me.tg_id:
        bad("forbidden", 403)
    async with Session() as s:
        async with s.begin():
            a = await s.scalar(select(Admin).where(Admin.tg_id == b.tg))
            if a:
                await s.delete(a)
    return {"ok": True}
