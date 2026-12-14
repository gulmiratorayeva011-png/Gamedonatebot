"""Mini App uchun API. Barcha so'rovlar Telegram initData imzosi bilan serverda tekshiriladi."""
import base64
import hashlib
import hmac
import json
import logging
import re
import time
from urllib.parse import parse_qsl

from aiogram.types import BufferedInputFile, InlineKeyboardButton, InlineKeyboardMarkup
from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel
from sqlalchemy import func, select

import bot as botmod
import botctx
import config
from database import Session
from models import Category, Order, Payment, Product, Referral, Transaction, User
from nickname import check_nickname
from services import change_status, create_order, get_stats, list_cards, min_topup, redeem_promo, ref_bonus

router = APIRouter(prefix="/api")
log = logging.getLogger("api")


# ------------------------------------------------------------------ autentifikatsiya
def verify_init_data(init_data: str) -> dict:
    if not init_data or not config.BOT_TOKEN:
        raise HTTPException(401, "open_in_telegram")
    pairs = dict(parse_qsl(init_data, keep_blank_values=True))
    got = pairs.pop("hash", None)
    check = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
    secret = hmac.new(b"WebAppData", config.BOT_TOKEN.encode(), hashlib.sha256).digest()
    calc = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    if not got or not hmac.compare_digest(calc, got):
        raise HTTPException(401, "bad_signature")
    if time.time() - int(pairs.get("auth_date", "0") or 0) > 86400:
        raise HTTPException(401, "expired")
    try:
        return json.loads(pairs["user"])
    except Exception:
        raise HTTPException(401, "bad_user")


async def current_user(x_init_data: str = Header(default="")) -> User:
    tg = verify_init_data(x_init_data)
    async with Session() as s:
        async with s.begin():
            user = await s.scalar(select(User).where(User.tg_id == tg["id"]))
            if not user:
                lc = (tg.get("language_code") or "uz")[:2]
                user = User(tg_id=tg["id"], username=tg.get("username"), first_name=tg.get("first_name"),
                            lang=lc if lc in ("uz", "ru", "en") else "uz")
                s.add(user)
            elif not user.lang:
                user.lang = "uz"
    if user.is_banned:
        raise HTTPException(403, "banned")
    if botctx.bot and not await botmod.is_admin(user.tg_id):
        miss = await botmod.missing_channels(botctx.bot, user.tg_id)
        if miss:
            raise HTTPException(403, {"code": "sub", "channels": [
                {"name": c.username or c.chat_id, "url": c.url or (f"https://t.me/{c.username.lstrip('@')}" if c.username else "")}
                for c in miss]})
    return user


async def admin_user(user: User = Depends(current_user)) -> User:
    if not await botmod.is_admin(user.tg_id):
        raise HTTPException(403, "forbidden")
    return user


# ------------------------------------------------------------------ yordamchilar
def dt(x):
    return x.strftime("%d.%m %H:%M") if x else ""


def order_dict(o: Order) -> dict:
    return {"pid": o.public_id, "name": o.product_name, "qty": o.qty, "total": o.total, "status": o.status,
            "gid": o.game_id, "nick": o.nickname, "date": dt(o.created_at)}


# ------------------------------------------------------------------ foydalanuvchi API
@router.get("/bootstrap")
async def bootstrap(user: User = Depends(current_user)):
    async with Session() as s:
        cats = (await s.scalars(select(Category).where(Category.active.is_(True)).order_by(Category.sort))).all()
        prods = (await s.scalars(select(Product).where(Product.active.is_(True)).order_by(Product.id.desc()).limit(300))).all()
        orders = (await s.scalars(select(Order).where(Order.user_id == user.id).order_by(Order.id.desc()).limit(20))).all()
        hist = (await s.scalars(select(Transaction).where(Transaction.user_id == user.id).order_by(Transaction.id.desc()).limit(15))).all()
        refs = await s.scalar(select(func.count(Referral.id)).where(Referral.referrer_tg_id == user.tg_id)) or 0
        earned = await s.scalar(select(func.coalesce(func.sum(Referral.bonus_paid), 0)).where(Referral.referrer_tg_id == user.tg_id)) or 0
        fresh = await s.get(User, user.id)
    return {
        "user": {"name": user.first_name or "—", "tg": user.tg_id, "lang": user.lang, "balance": fresh.balance, "bonus": fresh.bonus_balance},
        "cats": [{"id": c.id, "s": c.slug, "img": c.image_url, "e": c.emoji, "n": {"uz": c.name_uz, "ru": c.name_ru, "en": c.name_en}} for c in cats],
        "prods": [{"id": p.id, "cat": p.category_id, "n": {"uz": p.name_uz, "ru": p.name_ru, "en": p.name_en},
                   "d": {"uz": p.desc_uz, "ru": p.desc_ru, "en": p.desc_en}, "price": p.price, "stock": p.stock,
                   "img": p.image_url, "needid": p.requires_game_id, "game": p.game, "min": p.min_qty, "max": p.max_qty, "sold": p.sold_count}
                  for p in prods],
        "orders": [order_dict(o) for o in orders],
        "hist": [{"type": h.type, "amount": h.amount, "date": dt(h.created_at)} for h in hist],
        "ref": {"link": f"https://t.me/{botctx.username}?start=ref{user.tg_id}", "count": refs, "earned": earned, "bonus": await ref_bonus()},
        "bot": botctx.username,
        "cards": await list_cards(), "mintop": await min_topup(),
    }


class LangIn(BaseModel):
    lang: str


@router.post("/lang")
async def set_lang(b: LangIn, user: User = Depends(current_user)):
    if b.lang not in ("uz", "ru", "en"):
        raise HTTPException(400, "bad_lang")
    async with Session() as s:
        async with s.begin():
            u = await s.get(User, user.id)
            u.lang = b.lang
    return {"ok": True}


class NickIn(BaseModel):
    pid: int
    game_id: str


@router.post("/nick")
async def nick(b: NickIn, user: User = Depends(current_user)):
    async with Session() as s:
        p = await s.get(Product, b.pid)
    if not p or not p.requires_game_id:
        raise HTTPException(400, "err_unavail")
    gid = b.game_id.strip()
    if not re.fullmatch(r"[A-Za-z0-9_\-]{3,32}", gid):
        return {"status": "invalid"}
    return await check_nickname(p.game, gid)


class OrderIn(BaseModel):
    pid: int
    qty: int = 1
    game_id: str | None = None
    skip: bool = False
    promo: str | None = None
    idem: str


@router.post("/order")
async def make_order(b: OrderIn, user: User = Depends(current_user)):
    async with Session() as s:
        p = await s.get(Product, b.pid)
    if not p or not p.active:
        raise HTTPException(400, "err_unavail")
    gid = nickname = None
    verified = False
    if p.requires_game_id:
        gid = (b.game_id or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9_\-]{3,32}", gid):
            raise HTTPException(400, "bad_id")
        res = await check_nickname(p.game, gid)  # serverda qayta tekshiriladi, mijozga ishonilmaydi
        if res["status"] == "invalid":
            raise HTTPException(400, "nick_invalid")
        if res["status"] == "ok":
            nickname, verified = res["nickname"], True
        elif not b.skip:
            raise HTTPException(400, "nick_unavail")
    idem = re.sub(r"[^A-Za-z0-9\-]", "", b.idem)[:32]
    if not idem:
        raise HTTPException(400, "err_unavail")
    async with Session() as s:
        order, err = await create_order(s, user.id, p.id, b.qty, gid, nickname, verified, f"{user.tg_id}:{idem}",
                                        promo_code=(b.promo or "").strip() or None)
    if err:
        raise HTTPException(400, err)
    if botctx.bot:
        try:
            await botmod.notify_admins_new_order(botctx.bot, order, user)
            await botmod.post_order_channel(botctx.bot, order, user)
        except Exception:
            pass
    return {"pid": order.public_id, "status": order.status, "total": order.total}


class CancelIn(BaseModel):
    pid: str


@router.post("/cancel")
async def cancel(b: CancelIn, user: User = Depends(current_user)):
    async with Session() as s:
        o, err = await change_status(s, b.pid, "cancelled", by_user_id=user.id)
    if err:
        raise HTTPException(400, err)
    if botctx.bot:
        await botmod.post_order_channel(botctx.bot, o, user)
    return {"ok": True}


# ------------------------------------------------------------------ admin API
@router.get("/admin/stats")
async def admin_stats(_: User = Depends(admin_user)):
    return await get_stats()


@router.get("/admin/orders")
async def admin_orders(status: str = "active", _: User = Depends(admin_user)):
    q = select(Order).order_by(Order.id.desc()).limit(40)
    if status == "active":
        q = q.where(Order.status.in_(["pending", "processing"]))
    elif status in ("done", "cancelled"):
        q = q.where(Order.status == status)
    async with Session() as s:
        orders = (await s.scalars(q)).all()
        users = {u.id: u for u in (await s.scalars(select(User).where(User.id.in_([o.user_id for o in orders])))).all()} if orders else {}
    return [{**order_dict(o), "user": (users[o.user_id].first_name or "") if o.user_id in users else "",
             "utg": users[o.user_id].tg_id if o.user_id in users else None, "verified": o.nick_verified} for o in orders]


class StatusIn(BaseModel):
    pid: str
    status: str


@router.post("/admin/status")
async def admin_status(b: StatusIn, _: User = Depends(admin_user)):
    if b.status not in ("processing", "done", "cancelled") or not botctx.bot:
        raise HTTPException(400, "bad_status")
    o, err = await botmod.apply_status(botctx.bot, b.pid, b.status)
    if err:
        raise HTTPException(400, err)
    return {"ok": True, "status": o.status}


@router.get("/admin/products")
async def admin_products(_: User = Depends(admin_user)):
    async with Session() as s:
        ps = (await s.scalars(select(Product).order_by(Product.id).limit(200))).all()
    return [{"id": p.id, "name": p.name_uz, "price": p.price, "stock": p.stock, "active": p.active} for p in ps]


class ProductIn(BaseModel):
    id: int
    active: bool | None = None
    price: int | None = None
    stock: int | None = None


@router.post("/admin/product")
async def admin_product(b: ProductIn, _: User = Depends(admin_user)):
    if (b.price is not None and b.price <= 0) or (b.stock is not None and b.stock < -1):
        raise HTTPException(400, "bad_value")
    async with Session() as s:
        async with s.begin():
            p = await s.get(Product, b.id)
            if not p:
                raise HTTPException(404, "not_found")
            if b.active is not None:
                p.active = b.active
            if b.price is not None:
                p.price = b.price
            if b.stock is not None:
                p.stock = b.stock
    return {"ok": True}


# ------------------------------------------------------------------ promokod (balansga tushadigan) va balans to'ldirish
class PromoIn(BaseModel):
    code: str


@router.post("/promo")
async def redeem(b: PromoIn, user: User = Depends(current_user)):
    async with Session() as s:
        amount, err = await redeem_promo(s, user.id, b.code)
    if err:
        raise HTTPException(400, err)
    return {"amount": amount}


class TopupIn(BaseModel):
    amount: int
    receipt: str  # data:image/jpeg;base64,...


@router.post("/topup")
async def topup(b: TopupIn, user: User = Depends(current_user)):
    if not botctx.bot:
        raise HTTPException(503, "send_failed")
    if b.amount < await min_topup() or b.amount > 100_000_000:
        raise HTTPException(400, "bad_amount")
    try:
        raw = base64.b64decode(b.receipt.split(",", 1)[-1])
    except Exception:
        raise HTTPException(400, "bad_receipt")
    if not raw or len(raw) > 6_000_000:
        raise HTTPException(400, "bad_receipt")
    async with Session() as s:
        async with s.begin():
            pay = Payment(user_id=user.id, method="card", amount=b.amount)
            s.add(pay)
            await s.flush()
            pid = pay.id
    markup = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ Tasdiqlash", callback_data=f"pay:ok:{pid}", style="success"),
        InlineKeyboardButton(text="❌ Rad etish", callback_data=f"pay:no:{pid}", style="danger"),
    ]])
    cap = (f"💳 To‘lov #{pid} (Mini App)\n👤 {botmod.e(user.first_name)} (@{botmod.e(user.username)}) <code>{user.tg_id}</code>\n"
           f"💰 {botmod.money(b.amount)}")
    file_id = None
    for tg in await botmod.admin_ids():
        try:
            if file_id:
                await botctx.bot.send_photo(tg, file_id, caption=cap, reply_markup=markup)
            else:
                m = await botctx.bot.send_photo(tg, BufferedInputFile(raw, "receipt.jpg"), caption=cap, reply_markup=markup)
                file_id = m.photo[-1].file_id
        except Exception as ex:
            log.warning("Chekni adminga yuborib bo'lmadi %s: %s", tg, ex)
    async with Session() as s:
        async with s.begin():
            p = await s.get(Payment, pid)
            if file_id:
                p.receipt_file_id = file_id
            else:
                p.status = "rejected"  # hech bir adminga yetib bormadi
    if not file_id:
        raise HTTPException(502, "send_failed")
    return {"ok": True, "id": pid}
