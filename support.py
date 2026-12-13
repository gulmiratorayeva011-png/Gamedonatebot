"""Operator bilan jonli chat (bot ichida). Foydalanuvchi -> adminlar; admin 'Javob berish' tugmasi orqali javob beradi."""
import logging

from aiogram import Bot, F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from sqlalchemy import select

from bot import admin_ids, e, is_admin
from database import Session
from i18n import t
from models import SupportChat, SupportMessage, User

log = logging.getLogger("support")
router = Router()


class Sup(StatesGroup):
    chat = State()


class Reply(StatesGroup):
    text = State()


def end_kb(lang):
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=t(lang, "sup_end"), callback_data="sup:end")]])


def op_kb(cid):
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✍️ Javob berish", callback_data=f"sup:reply:{cid}"),
        InlineKeyboardButton(text="✅ Yopish", callback_data=f"sup:close:{cid}"),
    ]])


def extract(msg: Message):
    """-> (tur, matn, file_id) yoki None"""
    text = msg.text or msg.caption or ""
    if msg.photo:
        return "photo", text, msg.photo[-1].file_id
    if msg.document:
        return "doc", text, msg.document.file_id
    if msg.text:
        return "text", text, None
    return None


async def send_any(bot: Bot, chat_id: int, kind: str, text: str, file_id, markup=None):
    if kind == "photo":
        return await bot.send_photo(chat_id, file_id, caption=text[:1000] or None, reply_markup=markup)
    if kind == "doc":
        return await bot.send_document(chat_id, file_id, caption=text[:1000] or None, reply_markup=markup)
    return await bot.send_message(chat_id, text, reply_markup=markup)


@router.message(Command("cancel"))
async def cmd_cancel(msg: Message, state: FSMContext):
    await state.clear()
    await msg.answer("↩️ Bekor qilindi.")


@router.callback_query(F.data == "sup:start")
async def sup_start(cb: CallbackQuery, user: User, state: FSMContext):
    await state.clear()
    await state.set_state(Sup.chat)
    await cb.message.answer(t(user.lang, "sup_start"), reply_markup=end_kb(user.lang))
    await cb.answer()


@router.callback_query(F.data == "sup:end")
async def sup_end(cb: CallbackQuery, user: User, state: FSMContext):
    await state.clear()
    await cb.message.edit_reply_markup(reply_markup=None)
    await cb.message.answer(t(user.lang, "sup_ended"))
    await cb.answer()


@router.message(Sup.chat, ~F.text.startswith("/"))
async def sup_msg(msg: Message, user: User, bot: Bot):
    ex = extract(msg)
    if not ex:
        return await msg.answer("📎 Matn, rasm yoki hujjat yuboring.")
    kind, text, file_id = ex
    async with Session() as s:
        async with s.begin():
            chat = await s.scalar(select(SupportChat).where(SupportChat.user_id == user.id, SupportChat.status == "open"))
            if not chat:
                chat = SupportChat(user_id=user.id)
                s.add(chat)
                await s.flush()
            s.add(SupportMessage(chat_id=chat.id, from_operator=False, text=text, file_id=file_id))
            cid = chat.id
    head = (f"💬 <b>Murojaat #{cid}</b>\n👤 {e(user.first_name)} (@{e(user.username)}) <code>{user.tg_id}</code>\n\n")
    for tg in await admin_ids():
        try:
            await send_any(bot, tg, kind, head + e(text), file_id, op_kb(cid))
        except Exception as ex2:
            log.warning("Operatorga yuborib bo'lmadi %s: %s", tg, ex2)
    await msg.answer(t(user.lang, "sup_sent"), reply_markup=end_kb(user.lang))


@router.callback_query(F.data.startswith("sup:reply:"))
async def sup_reply_start(cb: CallbackQuery, state: FSMContext):
    if not await is_admin(cb.from_user.id):
        return await cb.answer("⛔", show_alert=True)
    cid = int(cb.data.split(":")[2])
    await state.clear()
    await state.set_state(Reply.text)
    await state.update_data(cid=cid)
    await cb.message.answer(f"✍️ Murojaat #{cid} uchun javobni yuboring (matn, rasm yoki hujjat).\nBekor qilish: /cancel")
    await cb.answer()


@router.message(Reply.text, ~F.text.startswith("/"))
async def sup_reply_send(msg: Message, state: FSMContext, bot: Bot):
    if not await is_admin(msg.from_user.id):
        return
    ex = extract(msg)
    if not ex:
        return await msg.answer("📎 Matn, rasm yoki hujjat yuboring.")
    kind, text, file_id = ex
    cid = (await state.get_data()).get("cid")
    async with Session() as s:
        async with s.begin():
            chat = await s.get(SupportChat, cid)
            u = await s.get(User, chat.user_id) if chat else None
            if chat and u:
                chat.operator_tg_id = msg.from_user.id
                s.add(SupportMessage(chat_id=chat.id, from_operator=True, text=text, file_id=file_id))
    await state.clear()
    if not u:
        return await msg.answer("❌ Murojaat topilmadi.")
    try:
        await send_any(bot, u.tg_id, kind, t(u.lang, "sup_reply", text=e(text)), file_id, end_kb(u.lang))
        await msg.answer("✅ Javob yuborildi.")
    except Exception:
        await msg.answer("❌ Foydalanuvchiga yuborib bo‘lmadi (bot bloklangan bo‘lishi mumkin).")


@router.callback_query(F.data.startswith("sup:close:"))
async def sup_close(cb: CallbackQuery, bot: Bot):
    if not await is_admin(cb.from_user.id):
        return await cb.answer("⛔", show_alert=True)
    cid = int(cb.data.split(":")[2])
    async with Session() as s:
        async with s.begin():
            chat = await s.get(SupportChat, cid)
            u = await s.get(User, chat.user_id) if chat else None
            if chat:
                chat.status = "closed"
    if u:
        try:
            await bot.send_message(u.tg_id, t(u.lang, "sup_closed"))
        except Exception:
            pass
    try:
        await cb.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass
    await cb.answer("✅ Yopildi")
