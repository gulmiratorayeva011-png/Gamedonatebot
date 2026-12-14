"""Telegram kanallariga xabar yuborish. Kanalga FAQAT 4 ta hodisa yuboriladi:

  1. 🎁 PROMOKOD yaratildi        -> promokod kanali
  2. ⛔ PROMOKOD tugadi           -> promokod kanali
  3. 🛒 YANGI BUYURTMA            -> buyurtmalar kanali
  4. ✅ BUYURTMA BAJARILDI        -> buyurtmalar kanali

Majburiy obuna kanaliga hech narsa yuborilmaydi (u faqat obuna tekshirish uchun).
Bekor qilish, jarayonda, to'lov kabi boshqa holatlar uchun funksiya ham yo'q.
Har bir hodisa kaliti (key) bazaga bir marta yoziladi: takroriy xabar yuborilmaydi."""
import html
import logging

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

import botctx
from database import Session
from i18n import money
from models import Channel, ChannelEvent, PromoCode

log = logging.getLogger("channels")


# ------------------------------------------------------------------ xabar shablonlari (Telegram HTML)
def promo_value(kind: str, percent: int, amount: int) -> str:
    if kind == "balance":
        return f"💵 Bonus: <b>{money(amount)}</b>"
    return f"💵 Chegirma: <b>{percent}%</b>" if percent else f"💵 Chegirma: <b>{money(amount)}</b>"


def _promo_body(code: str, kind: str, percent: int, amount: int, used: int, limit: int) -> str:
    return (f"🎁 <b>PROMOKOD</b>\n\n🏷 Promokod: <code>{html.escape(code)}</code>\n{promo_value(kind, percent, amount)}\n"
            f"👥 Limit: <b>{used}/{limit if limit else '∞'}</b>")


def tpl_promo_created(code, kind, percent, amount, used, limit) -> str:
    return _promo_body(code, kind, percent, amount, used, limit)


def tpl_promo_ended(code, kind, percent, amount, used, limit) -> str:
    return _promo_body(code, kind, percent, amount, used, limit) + "\n\n⛔ <b>Bu promokod tugadi!</b>"


def tpl_order_new(pid: str, name: str, qty: int, total: int) -> str:
    return (f"🛒 <b>YANGI BUYURTMA</b>\n\n🆔 Buyurtma: <code>{pid}</code>\n📦 Mahsulot: <b>{html.escape(name)}</b>\n"
            f"🔢 Miqdor: <b>{qty}</b>\n💰 To‘lov: <b>{money(total)}</b>\n🕐 Holat: <b>Kutilmoqda</b>")


def tpl_order_done(pid: str, name: str, qty: int, total: int) -> str:
    return (f"✅ <b>BUYURTMA BAJARILDI</b>\n\n🆔 Buyurtma: <code>{pid}</code>\n📦 Mahsulot: <b>{html.escape(name)}</b>\n"
            f"🔢 Bajarilgan miqdor: <b>{qty}</b>\n💰 To‘lov: <b>{money(total)}</b>\n✅ Holat: <b>Bajarildi</b>")


# ------------------------------------------------------------------ past darajadagi yordamchilar
async def _get_channel(kind: str):
    async with Session() as s:
        return await s.scalar(select(Channel).where(Channel.kind == kind, Channel.active.is_(True)).order_by(Channel.id.desc()))


async def _claim(key: str) -> bool:
    """Hodisani 'band qiladi'. False bo'lsa, u allaqachon yuborilgan (takror)."""
    try:
        async with Session() as s:
            async with s.begin():
                s.add(ChannelEvent(key=key))
        return True
    except IntegrityError:
        return False


async def _bot_url() -> str:
    if not botctx.username and botctx.bot:
        botctx.username = (await botctx.bot.get_me()).username
    return f"https://t.me/{botctx.username}"


async def _send(kind: str, key: str, text: str, button: bool = True) -> bool:
    bot = botctx.bot
    if not bot:
        return False
    ch = await _get_channel(kind)  # kanal belgilanmagan bo'lsa: hech narsa yuborilmaydi va hodisa band qilinmaydi
    if not ch:
        return False
    if not await _claim(key):
        return False
    try:
        markup = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🤖 Botga o‘tish", url=await _bot_url())]]) if button else None
        await bot.send_message(ch.chat_id, text, reply_markup=markup, disable_web_page_preview=True)
        return True
    except Exception as ex:
        log.warning("Kanalga yuborib bo'lmadi (%s, %s): %s", kind, key, ex)
        return False


async def _promo_by_id(pid: int):
    async with Session() as s:
        return await s.get(PromoCode, pid)


async def _promo_by_code(code: str):
    async with Session() as s:
        return await s.scalar(select(PromoCode).where(PromoCode.code == (code or "").strip().upper()))


# ------------------------------------------------------------------ 4 ta hodisa (har biri alohida funksiya)
async def on_promo_created(promo_id: int) -> bool:
    """🎁 Faqat yangi promokod yaratilganda."""
    p = await _promo_by_id(promo_id)
    if not p:
        return False
    return await _send("promo", f"promo_new:{p.id}", tpl_promo_created(p.code, p.kind, p.percent, p.amount, p.used, p.max_uses))


async def check_promo_exhausted(code: str | None) -> bool:
    """⛔ Faqat limit tugaganda (bir marta). Promokod ishlatilgandan keyin chaqiriladi."""
    if not code:
        return False
    p = await _promo_by_code(code)
    if not p or not p.max_uses or p.used < p.max_uses:
        return False
    return await _send("promo", f"promo_end:{p.id}", tpl_promo_ended(p.code, p.kind, p.percent, p.amount, p.used, p.max_uses), button=False)


async def on_order_created(order) -> bool:
    """🛒 Faqat yangi buyurtma yaratilganda. (Ishlatilgan promokod limiti tugagan bo'lsa, ⛔ xabari ham tekshiriladi.)"""
    sent = await _send("orders", f"order_new:{order.id}", tpl_order_new(order.public_id, order.product_name, order.qty, order.total))
    await check_promo_exhausted(getattr(order, "promo_code", None))
    return sent


async def on_order_done(order) -> bool:
    """✅ Faqat buyurtma muvaffaqiyatli bajarilganda."""
    return await _send("orders", f"order_done:{order.id}", tpl_order_done(order.public_id, order.product_name, order.qty, order.total))
