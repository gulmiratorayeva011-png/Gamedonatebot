"""Botdagi Admin panel: hammasi tugmalar orqali boshqariladi."""
import asyncio
import logging
import re
import secrets
from datetime import datetime, timedelta

from aiogram import Bot, F, Router
from aiogram.filters import BaseFilter, Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message, WebAppInfo
from aiogram.utils.keyboard import InlineKeyboardBuilder
from sqlalchemy import select

import config
from bot import GAMES, admin_order_kb, admin_order_text, apply_status, e, get_user, is_admin
from database import Session
from i18n import all_t, money
from models import Category, Channel, Order, Product, PromoCode, SupportChat, SupportMessage, User
from services import adjust_balance, get_channel, get_stats, ref_bonus, set_setting

log = logging.getLogger("admin")
router = Router()


class IsAdmin(BaseFilter):
    async def __call__(self, event) -> bool:
        return bool(event.from_user) and await is_admin(event.from_user.id)


router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())


class A(StatesGroup):
    input = State()


def btn(text, data=None, url=None):
    return InlineKeyboardButton(text=text, callback_data=data) if data else InlineKeyboardButton(text=text, url=url)


def kb(*rows):
    return InlineKeyboardMarkup(inline_keyboard=[list(r) for r in rows])


BACK = kb([btn("⬅️ Admin panel", "a:menu")])
TITLE = "🛠 <b>Admin panel</b>\nBo‘limni tanlang:"


def menu_kb():
    rows = [
        [btn("📊 Statistika", "a:stats"), btn("📦 Buyurtmalar", "a:orders")],
        [btn("🗂 Kategoriyalar", "b:cats"), btn("🛍 Mahsulotlar", "a:prods")],
        [btn("👥 Foydalanuvchilar", "a:users"), btn("🎟 Promokodlar", "a:promo")],
        [btn("💳 Kartalar", "b:cards"), btn("📢 Kanallar", "a:ch")],
        [btn("🎁 Referal", "a:ref"), btn("📣 Xabar yuborish", "a:bc")],
        [btn("💬 Murojaatlar", "a:sup"), btn("🎨 Menyu dizayni", "b:ui")],
        [btn("👑 Adminlar", "b:adm"), btn("⚙️ Sozlamalar", "b:set")],
    ]
    if config.WEBAPP_URL:
        rows.append([InlineKeyboardButton(text="🖥 Admin Mini App", web_app=WebAppInfo(url=config.WEBAPP_URL + "/admin.html"))])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def ask(cb: CallbackQuery, state: FSMContext, act: str, prompt: str, **data):
    await state.clear()
    await state.set_state(A.input)
    await state.update_data(act=act, **data)
    await cb.message.answer(prompt + "\n\nBekor qilish: /cancel")
    await cb.answer()


# ------------------------------------------------------------------ menyu
@router.message(Command("admin"))
@router.message(F.text.in_(all_t("menu_admin")))
async def admin_open(msg: Message, state: FSMContext):
    await state.clear()
    await msg.answer(TITLE, reply_markup=menu_kb())


@router.callback_query(F.data == "a:menu")
async def cb_menu(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    await cb.message.edit_text(TITLE, reply_markup=menu_kb())
    await cb.answer()


# ------------------------------------------------------------------ statistika
@router.callback_query(F.data == "a:stats")
async def cb_stats(cb: CallbackQuery):
    s = await get_stats()
    await cb.message.edit_text(
        f"📊 <b>Statistika</b>\n\n👥 Foydalanuvchilar: <b>{s['users']}</b> (bugun +{s['new_today']})\n"
        f"📦 Buyurtmalar: <b>{s['orders']}</b>\n⏳ Kutilayotgan: <b>{s['pending']}</b>\n\n"
        f"💰 Bugun: <b>{money(s['today'])}</b>\n📅 Shu oy: <b>{money(s['month'])}</b>\n🏦 Jami: <b>{money(s['total'])}</b>\n\n"
        f"<i>Tushum — bajarilgan buyurtmalar bo‘yicha.</i>", reply_markup=BACK)
    await cb.answer()


# ------------------------------------------------------------------ buyurtmalar
@router.callback_query(F.data == "a:orders")
async def cb_orders(cb: CallbackQuery):
    await cb.message.edit_text("📦 <b>Buyurtmalar</b>", reply_markup=kb(
        [btn("⏳ Faol", "b:ol:active"), btn("✅ Bajarilgan", "b:ol:done")],
        [btn("❌ Bekor qilingan", "b:ol:cancelled"), btn("🔎 ID bo‘yicha", "b:ofind")],
        [btn("⬅️ Admin panel", "a:menu")]))
    await cb.answer()


# ------------------------------------------------------------------ mahsulotlar
@router.callback_query(F.data == "a:prods")
async def cb_prods(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    async with Session() as s:
        ps = (await s.scalars(select(Product).order_by(Product.id).limit(40))).all()
    b = InlineKeyboardBuilder()
    for p in ps:
        b.button(text=f"{'' if p.active else '🚫 '}{p.id}. {p.name_uz} — {money(p.price)}", callback_data=f"a:p:{p.id}")
    b.button(text="➕ Mahsulot qo‘shish", callback_data="a:padd")
    b.button(text="⬅️ Admin panel", callback_data="a:menu")
    b.adjust(1)
    await cb.message.edit_text("🛍 <b>Mahsulotlar</b>", reply_markup=b.as_markup())
    await cb.answer()


async def product_card(pid: int):
    async with Session() as s:
        p = await s.get(Product, pid)
    if not p:
        return None, None
    stock = "cheksiz" if p.stock < 0 else str(p.stock)
    text = (f"🛍 <b>{e(p.name_uz)}</b> (#{p.id})\n💰 Narx: <b>{money(p.price)}</b>\n📦 Zaxira: <b>{stock}</b>\n"
            f"🔢 Max miqdor: {p.max_qty}\n🛒 Sotilgan: {p.sold_count}\n🎮 O‘yin ID: {GAMES.get(p.game, 'kerak emas')}\n"
            f"🖼 Rasm: {'bor' if p.image_url else 'yo‘q'}\n👁 Holat: {'faol ✅' if p.active else 'yashirin 🚫'}")
    return text, kb(
        [btn("✏️ Narx", f"a:pe:{p.id}:price"), btn("📦 Zaxira", f"a:pe:{p.id}:stock")],
        [btn("📝 Nom", f"b:pe:{p.id}:nm"), btn("🗒 Tavsif", f"b:pe:{p.id}:ds")],
        [btn("🖼 Rasm", f"b:pe:{p.id}:im"), btn("🎮 O‘yin ID", f"b:pe:{p.id}:gm")],
        [btn("🔢 Max miqdor", f"b:pe:{p.id}:mx"), btn("🚫 Yashirish" if p.active else "✅ Ko‘rsatish", f"a:pt:{p.id}")],
        [btn("🗑 O‘chirish", f"b:pe:{p.id}:del")],
        [btn("⬅️ Mahsulotlar", "a:prods")])


@router.callback_query(F.data.startswith("a:p:"))
async def cb_prod(cb: CallbackQuery):
    text, markup = await product_card(int(cb.data.split(":")[2]))
    if not text:
        return await cb.answer("Topilmadi", show_alert=True)
    await cb.message.edit_text(text, reply_markup=markup)
    await cb.answer()


@router.callback_query(F.data.startswith("a:pt:"))
async def cb_ptoggle(cb: CallbackQuery):
    pid = int(cb.data.split(":")[2])
    async with Session() as s:
        async with s.begin():
            p = await s.get(Product, pid)
            if p:
                p.active = not p.active
    text, markup = await product_card(pid)
    await cb.message.edit_text(text, reply_markup=markup)
    await cb.answer("OK")


@router.callback_query(F.data.startswith("a:pe:"))
async def cb_pedit(cb: CallbackQuery, state: FSMContext):
    _, _, pid, field = cb.data.split(":")
    if field == "price":
        await ask(cb, state, "p_price", "✏️ Yangi narxni yuboring (so‘m):", pid=int(pid))
    else:
        await ask(cb, state, "p_stock", "📦 Yangi zaxirani yuboring (-1 = cheksiz):", pid=int(pid))


@router.callback_query(F.data == "a:padd")
async def cb_padd(cb: CallbackQuery):
    async with Session() as s:
        cats = (await s.scalars(select(Category).where(Category.active.is_(True)).order_by(Category.sort))).all()
    b = InlineKeyboardBuilder()
    for c in cats:
        b.button(text=f"{c.emoji} {c.name_uz}", callback_data=f"a:pc:{c.id}")
    b.button(text="⬅️ Orqaga", callback_data="a:prods")
    b.adjust(2)
    await cb.message.edit_text("➕ Kategoriyani tanlang:", reply_markup=b.as_markup())
    await cb.answer()


@router.callback_query(F.data.startswith("a:pc:"))
async def cb_pcat(cb: CallbackQuery, state: FSMContext):
    await ask(cb, state, "p_name", "📝 Mahsulot nomini yuboring (masalan: 800 Robux):", cat=int(cb.data.split(":")[2]))


@router.callback_query(F.data.startswith("a:pg:"))
async def cb_pgame(cb: CallbackQuery, state: FSMContext):
    game = cb.data.split(":")[2]
    await state.update_data(act="p_max", game=None if game == "none" else game)
    await cb.message.answer("🔢 Bir buyurtmada eng ko‘p miqdor? (1 = faqat bittadan)")
    await cb.answer()


# ------------------------------------------------------------------ foydalanuvchilar
async def user_card(tg: int):
    u = await get_user(tg)
    if not u:
        return None, None
    text = (f"👤 <b>{e(u.first_name)}</b> (@{e(u.username)})\n🆔 <code>{u.tg_id}</code>\n🌐 Til: {u.lang or '—'}\n"
            f"💰 Balans: <b>{money(u.balance)}</b>\n🎁 Bonus: <b>{money(u.bonus_balance)}</b>\n🚦 {'🚫 bloklangan' if u.is_banned else 'faol ✅'}")
    return text, kb(
        [btn("➕ Balans", f"a:ub:{tg}:add"), btn("➖ Balans", f"a:ub:{tg}:sub")],
        [btn("✅ Blokdan chiqarish" if u.is_banned else "🚫 Bloklash", f"a:ub:{tg}:ban"), btn("✉️ Xabar", f"a:ub:{tg}:msg")],
        [btn("⬅️ Admin panel", "a:menu")])


@router.callback_query(F.data == "a:users")
async def cb_users(cb: CallbackQuery, state: FSMContext):
    await ask(cb, state, "u_find", "👥 Foydalanuvchi Telegram ID yoki @username yuboring:")


@router.callback_query(F.data.startswith("a:ub:"))
async def cb_ubtn(cb: CallbackQuery, state: FSMContext):
    _, _, tg, act = cb.data.split(":")
    tg = int(tg)
    if act == "ban":
        async with Session() as s:
            async with s.begin():
                u = await s.scalar(select(User).where(User.tg_id == tg))
                if u:
                    u.is_banned = not u.is_banned
        text, markup = await user_card(tg)
        await cb.message.edit_text(text, reply_markup=markup)
        return await cb.answer("OK")
    if act in ("add", "sub"):
        return await ask(cb, state, "u_bal", f"💰 Summani yuboring ({'qo‘shish' if act == 'add' else 'ayirish'}, so‘m):", tg=tg, mode=act)
    await ask(cb, state, "u_msg", "✉️ Foydalanuvchiga yuboriladigan xabarni yozing:", tg=tg)


# ------------------------------------------------------------------ kanallar
KIND = {"required": "📢 Majburiy obuna", "promo": "🎟 Promokod kanali", "orders": "🧾 Buyurtmalar kanali"}


@router.callback_query(F.data == "a:ch")
async def cb_channels(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    async with Session() as s:
        chans = (await s.scalars(select(Channel).order_by(Channel.kind, Channel.id))).all()
    lines = [f"{KIND.get(c.kind, c.kind)}: {e(c.username or c.chat_id)}" for c in chans] or ["Hali kanal qo‘shilmagan."]
    b = InlineKeyboardBuilder()
    for c in chans:
        b.button(text=f"🗑 {c.username or c.chat_id}", callback_data=f"a:chd:{c.id}")
    b.button(text="➕ Majburiy obuna kanali", callback_data="a:cha:required")
    b.button(text="🎟 Promokod kanalini belgilash", callback_data="a:cha:promo")
    b.button(text="🧾 Buyurtmalar kanalini belgilash", callback_data="a:cha:orders")
    b.button(text="⬅️ Admin panel", callback_data="a:menu")
    b.adjust(1)
    await cb.message.edit_text("📢 <b>Kanallar</b>\n\n" + "\n".join(lines) +
                               "\n\n<i>Bot har bir kanalda ADMIN bo‘lishi shart.</i>", reply_markup=b.as_markup())
    await cb.answer()


@router.callback_query(F.data.startswith("a:cha:"))
async def cb_chadd(cb: CallbackQuery, state: FSMContext):
    kind = cb.data.split(":")[2]
    await ask(cb, state, "ch_add", f"{KIND[kind]}: botni kanalga admin qiling, so‘ng kanal @username yoki ID sini (-100...) yuboring:", kind=kind)


@router.callback_query(F.data.startswith("a:chd:"))
async def cb_chdel(cb: CallbackQuery):
    async with Session() as s:
        async with s.begin():
            ch = await s.get(Channel, int(cb.data.split(":")[2]))
            if ch:
                await s.delete(ch)
    await cb.answer("O‘chirildi")
    await cb.message.edit_text("🗑 O‘chirildi.", reply_markup=kb([btn("📢 Kanallar", "a:ch")], [btn("⬅️ Admin panel", "a:menu")]))


async def save_channel(bot: Bot, kind: str, arg: str):
    chat = await bot.get_chat(int(arg) if re.fullmatch(r"-?\d+", arg) else ("@" + arg.lstrip("@")))
    warn = ""
    try:
        m = await bot.get_chat_member(chat.id, bot.id)
        if m.status not in ("administrator", "creator"):
            warn = "\n⚠️ Bot bu kanalda admin emas!"
    except Exception:
        warn = "\n⚠️ Botning kanaldagi huquqini tekshirib bo‘lmadi."
    url = f"https://t.me/{chat.username}" if chat.username else chat.invite_link
    if not url:
        try:
            url = await bot.export_chat_invite_link(chat.id)
        except Exception:
            url = None
    async with Session() as s:
        async with s.begin():
            if kind != "required":
                for c in (await s.scalars(select(Channel).where(Channel.kind == kind))).all():
                    await s.delete(c)
            s.add(Channel(kind=kind, chat_id=str(chat.id), username=("@" + chat.username) if chat.username else chat.title,
                          url=url, active=True))
    return chat, warn


# ------------------------------------------------------------------ promokodlar
@router.callback_query(F.data == "a:promo")
async def cb_promos(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    async with Session() as s:
        ps = (await s.scalars(select(PromoCode).where(PromoCode.active.is_(True)).order_by(PromoCode.id.desc()).limit(15))).all()
    b = InlineKeyboardBuilder()
    lines = []
    for p in ps:
        lim = p.max_uses or "∞"
        lines.append(f"<code>{p.code}</code> — {'💰 ' + money(p.amount) if p.kind == 'balance' else str(p.percent) + '%'} · {p.used}/{lim}")
        b.button(text=f"❌ {p.code}", callback_data=f"a:pd:{p.id}")
    b.button(text="➕ Promokod yaratish", callback_data="a:pnew")
    b.button(text="⬅️ Admin panel", callback_data="a:menu")
    b.adjust(2)
    await cb.message.edit_text("🎟 <b>Promokodlar</b>\n\n" + ("\n".join(lines) or "Faol promokod yo‘q."), reply_markup=b.as_markup())
    await cb.answer()


@router.callback_query(F.data.startswith("a:pd:"))
async def cb_pdel(cb: CallbackQuery):
    async with Session() as s:
        async with s.begin():
            p = await s.get(PromoCode, int(cb.data.split(":")[2]))
            if p:
                p.active = False
    await cb.answer("O‘chirildi")
    await cb.message.edit_text("❌ Promokod o‘chirildi.", reply_markup=kb([btn("🎟 Promokodlar", "a:promo")]))


@router.callback_query(F.data == "a:pnew")
async def cb_pnew(cb: CallbackQuery):
    await cb.message.edit_text("🎟 Promokod turini tanlang:", reply_markup=kb(
        [btn("💸 Chegirma (%)", "a:pnt:discount")], [btn("💰 Balansga pul tushadi", "a:pnt:balance")],
        [btn("⬅️ Orqaga", "a:promo")]))
    await cb.answer()


@router.callback_query(F.data.startswith("a:pnt:"))
async def cb_pnew_type(cb: CallbackQuery, state: FSMContext):
    await ask(cb, state, "pr_code", "🎟 Promokod nomini yuboring (A-Z, 0-9, 3–20 belgi) yoki <code>auto</code> deb yozing:",
              kind=cb.data.split(":")[2])


# ------------------------------------------------------------------ referal
@router.callback_query(F.data == "a:ref")
async def cb_ref(cb: CallbackQuery):
    await cb.message.edit_text(
        f"🎁 <b>Referal</b>\n\nHar bir taklif qilingan do‘st birinchi xaridi bajarilgach, taklif qiluvchiga beriladigan bonus:\n"
        f"<b>{money(await ref_bonus())}</b>", reply_markup=kb([btn("✏️ O‘zgartirish", "a:refset")], [btn("⬅️ Admin panel", "a:menu")]))
    await cb.answer()


@router.callback_query(F.data == "a:refset")
async def cb_refset(cb: CallbackQuery, state: FSMContext):
    await ask(cb, state, "ref_set", "🎁 Yangi bonus miqdorini yuboring (so‘m, 0 = o‘chirish):")


# ------------------------------------------------------------------ ommaviy xabar
@router.callback_query(F.data == "a:bc")
async def cb_bc(cb: CallbackQuery, state: FSMContext):
    await ask(cb, state, "bc", "📣 Hamma foydalanuvchiga yuboriladigan xabarni yuboring (matn, rasm yoki video):")


@router.callback_query(F.data == "a:bcgo")
async def cb_bcgo(cb: CallbackQuery, state: FSMContext, bot: Bot):
    d = await state.get_data()
    await state.clear()
    if not d.get("mid"):
        return await cb.answer("Sessiya tugagan", show_alert=True)
    await cb.message.edit_reply_markup(reply_markup=None)
    await cb.answer("Yuborilmoqda...")
    asyncio.create_task(broadcast(bot, cb.from_user.id, d["chat"], d["mid"]))


async def broadcast(bot: Bot, admin_tg: int, from_chat: int, mid: int):
    async with Session() as s:
        ids = (await s.scalars(select(User.tg_id).where(User.is_banned.is_(False)))).all()
    ok = fail = 0
    for tg in ids:
        try:
            await bot.copy_message(tg, from_chat, mid)
            ok += 1
        except Exception:
            fail += 1
        await asyncio.sleep(0.05)
    try:
        await bot.send_message(admin_tg, f"📣 Yuborildi: <b>{ok}</b> ta, xato: {fail} ta.")
    except Exception:
        pass


# ------------------------------------------------------------------ murojaatlar
@router.callback_query(F.data == "a:sup")
async def cb_sup(cb: CallbackQuery):
    shown = 0
    async with Session() as s:
        chats = (await s.scalars(select(SupportChat).where(SupportChat.status == "open").order_by(SupportChat.id.desc()).limit(10))).all()
        for c in chats:
            last = await s.scalar(select(SupportMessage).where(SupportMessage.chat_id == c.id).order_by(SupportMessage.id.desc()).limit(1))
            u = await s.get(User, c.user_id)
            flag = "🔴 javob berilmagan" if (last and not last.from_operator) else "🟢 javob berilgan"
            snippet = e((last.text or "📎 fayl")[:200]) if last else "—"
            await cb.message.answer(f"💬 <b>Murojaat #{c.id}</b> · {flag}\n👤 {e(u.first_name)} <code>{u.tg_id}</code>\n\n{snippet}",
                                    reply_markup=kb([btn("✍️ Javob berish", f"sup:reply:{c.id}"), btn("✅ Yopish", f"sup:close:{c.id}")]))
            shown += 1
    await cb.answer("Ochiq murojaat yo‘q ✅" if not shown else None, show_alert=not shown)


# ------------------------------------------------------------------ matn kiritish (FSM)
def num(txt: str):
    txt = re.sub(r"[\s,]", "", txt or "")
    return int(txt) if re.fullmatch(r"-?\d+", txt) else None


@router.message(A.input, ~F.text.startswith("/"))
async def on_input(msg: Message, state: FSMContext, bot: Bot):
    d = await state.get_data()
    act, txt = d.get("act"), (msg.text or "").strip()
    bad = lambda: msg.answer("❌ Noto‘g‘ri qiymat. Qayta yuboring yoki /cancel.")

    if act in ("p_price", "p_stock"):
        n = num(txt)
        if n is None or (act == "p_price" and n <= 0) or (act == "p_stock" and n < -1):
            return await bad()
        async with Session() as s:
            async with s.begin():
                p = await s.get(Product, d["pid"])
                if p:
                    if act == "p_price":
                        p.price = n
                    else:
                        p.stock = n
        await state.clear()
        text, markup = await product_card(d["pid"])
        return await msg.answer("✅ Yangilandi.\n\n" + text, reply_markup=markup)

    if act == "p_name":
        if not (2 <= len(txt) <= 100):
            return await bad()
        await state.update_data(act="p_newprice", name=txt)
        return await msg.answer("💰 Narxini yuboring (so‘m):")
    if act == "p_newprice":
        n = num(txt)
        if not n or n <= 0:
            return await bad()
        await state.update_data(act="p_newstock", price=n)
        return await msg.answer("📦 Zaxira miqdori? (-1 = cheksiz)")
    if act == "p_newstock":
        n = num(txt)
        if n is None or n < -1:
            return await bad()
        await state.update_data(act="p_game", stock=n)
        b = InlineKeyboardBuilder()
        b.button(text="ID kerak emas", callback_data="a:pg:none")
        for g, label in GAMES.items():
            b.button(text=f"🆔 {label}", callback_data=f"a:pg:{g}")
        b.adjust(1)
        return await msg.answer("🎮 Xarid uchun o‘yin ID kerakmi?", reply_markup=b.as_markup())
    if act == "p_max":
        n = num(txt)
        if not n or not (1 <= n <= 1000):
            return await bad()
        async with Session() as s:
            async with s.begin():
                p = Product(category_id=d["cat"], name_uz=d["name"], name_ru=d["name"], name_en=d["name"], price=d["price"],
                            stock=d["stock"], min_qty=1, max_qty=n, requires_game_id=bool(d.get("game")), game=d.get("game"))
                s.add(p)
                await s.flush()
                pid = p.id
        await state.clear()
        text, markup = await product_card(pid)
        return await msg.answer("✅ Mahsulot qo‘shildi.\n\n" + text, reply_markup=markup)

    if act == "u_find":
        u = None
        async with Session() as s:
            if txt.lstrip("@").isdigit():
                u = await s.scalar(select(User).where(User.tg_id == int(txt.lstrip("@"))))
            else:
                u = await s.scalar(select(User).where(User.username.ilike(txt.lstrip("@"))))
        if not u:
            return await msg.answer("❌ Foydalanuvchi topilmadi. Qayta yuboring yoki /cancel.")
        await state.clear()
        text, markup = await user_card(u.tg_id)
        return await msg.answer(text, reply_markup=markup)
    if act == "u_bal":
        n = num(txt)
        if not n or n <= 0:
            return await bad()
        delta = n if d["mode"] == "add" else -n
        async with Session() as s:
            new = await adjust_balance(s, d["tg"], delta, "admin_add" if delta > 0 else "admin_sub", ref=f"adm{msg.from_user.id}")
        await state.clear()
        if new is None:
            return await msg.answer("❌ Balans yetarli emas yoki foydalanuvchi topilmadi.")
        u = await get_user(d["tg"])
        try:
            await bot.send_message(d["tg"], f"💰 Balans: {'+' if delta > 0 else ''}{money(delta, u.lang)}")
        except Exception:
            pass
        text, markup = await user_card(d["tg"])
        return await msg.answer("✅ Bajarildi.\n\n" + text, reply_markup=markup)
    if act == "u_msg":
        await state.clear()
        try:
            await bot.copy_message(d["tg"], msg.chat.id, msg.message_id)
            return await msg.answer("✅ Yuborildi.")
        except Exception:
            return await msg.answer("❌ Yuborib bo‘lmadi.")

    if act == "ch_add":
        try:
            chat, warn = await save_channel(bot, d["kind"], txt)
        except Exception as ex:
            return await msg.answer(f"❌ Kanal topilmadi ({e(ex)}). Bot kanalga qo‘shilganini tekshiring.")
        await state.clear()
        return await msg.answer(f"✅ {KIND[d['kind']]}: <b>{e(chat.title)}</b> saqlandi.{warn}", reply_markup=kb([btn("📢 Kanallar", "a:ch")]))

    if act == "pr_code":
        code = secrets.token_hex(3).upper() if txt.lower() == "auto" else txt.upper()
        if not re.fullmatch(r"[A-Z0-9_]{3,20}", code):
            return await bad()
        async with Session() as s:
            if await s.scalar(select(PromoCode.id).where(PromoCode.code == code)):
                return await msg.answer("❌ Bunday kod bor. Boshqasini yuboring.")
        if d.get("kind") == "balance":
            await state.update_data(act="pr_amt", code=code)
            return await msg.answer("💰 Har bir foydalanuvchi balansiga tushadigan summa (so‘m):")
        await state.update_data(act="pr_pct", code=code)
        return await msg.answer("💸 Chegirma foizi (1–100):")
    if act == "pr_amt":
        n = num(txt)
        if not n or not (0 < n <= 100_000_000):
            return await bad()
        await state.update_data(act="pr_limit", amt=n)
        return await msg.answer("👥 Necha kishi ishlata oladi? (kamida 1)")
    if act == "pr_pct":
        n = num(txt)
        if not n or not (1 <= n <= 100):
            return await bad()
        await state.update_data(act="pr_limit", pct=n)
        return await msg.answer("👥 Foydalanish limiti? (0 = cheksiz)")
    if act == "pr_limit":
        n = num(txt)
        if n is None or n < 0 or (d.get("kind") == "balance" and n < 1):
            return await msg.answer("❌ Noto‘g‘ri. Balans kodi uchun limit kamida 1 bo‘lishi shart (pul chiqib ketmasligi uchun).")
        await state.update_data(act="pr_days", limit=n)
        return await msg.answer("⏳ Necha kun amal qiladi? (0 = muddatsiz)")
    if act == "pr_days":
        n = num(txt)
        if n is None or n < 0:
            return await bad()
        exp = datetime.utcnow() + timedelta(days=n) if n else None
        kind = d.get("kind", "discount")
        async with Session() as s:
            async with s.begin():
                s.add(PromoCode(code=d["code"], kind=kind, percent=d.get("pct", 0), amount=d.get("amt", 0),
                                max_uses=d["limit"], per_user=1, expires_at=exp, active=True))
        await state.clear()
        posted = await post_promo(bot, d["code"], kind, d.get("pct", 0), d.get("amt", 0), d["limit"], n)
        return await msg.answer(f"✅ Promokod <code>{d['code']}</code> yaratildi.\n" +
                                ("📣 Promokod kanaliga yuborildi." if posted else "ℹ️ Promokod kanali belgilanmagan, post yuborilmadi."),
                                reply_markup=kb([btn("🎟 Promokodlar", "a:promo")]))

    if act == "ref_set":
        n = num(txt)
        if n is None or n < 0:
            return await bad()
        await set_setting("ref_bonus", n)
        await state.clear()
        return await msg.answer(f"✅ Referal bonusi: <b>{money(n)}</b>", reply_markup=BACK)

    if act == "bc":
        await state.update_data(act="bc_confirm", chat=msg.chat.id, mid=msg.message_id)
        await bot.copy_message(msg.chat.id, msg.chat.id, msg.message_id)
        return await msg.answer("☝️ Shu xabar hamma foydalanuvchiga yuboriladi. Tasdiqlaysizmi?",
                                reply_markup=kb([btn("✅ Yuborish", "a:bcgo"), btn("❌ Bekor", "a:menu")]))


async def post_promo(bot: Bot, code: str, kind: str, pct: int, amt: int, limit: int, days: int) -> bool:
    ch = await get_channel("promo")
    if not ch:
        return False
    me = await bot.get_me()
    if kind == "balance":
        what = f"💰 Balansga: <b>{money(amt)}</b>\n"
        how = "Botda «👛 Hamyon → 🎟 Promokod kiritish» orqali kiriting 👇"
    else:
        what = f"💸 Chegirma: <b>{pct}%</b>\n"
        how = "Xarid paytida «🎟 Promokod» tugmasi orqali kiriting 👇"
    text = (f"🎟 <b>Yangi promokod!</b>\n\n🔑 Kod: <code>{code}</code>\n{what}"
            f"⏳ Muddat: {str(days) + ' kun' if days else 'muddatsiz'}\n👥 Limit: {limit if limit else 'cheksiz'}\n\n{how}")
    try:
        await bot.send_message(ch.chat_id, text, reply_markup=kb([btn("🛍 Botga o‘tish", url=f"https://t.me/{me.username}")]))
        return True
    except Exception as ex:
        log.warning("Promo kanalga yuborib bo'lmadi: %s", ex)
        return False
