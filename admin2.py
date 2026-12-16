"""Admin panel (2-qism): kategoriyalar/o'yinlar, mahsulot nomi/tavsif/rasm, kartalar, adminlar,
sozlamalar, menyu dizayni (rang + premium emoji), buyurtma qidirish."""
import asyncio
import ipaddress
import logging
import re
import socket
import secrets
from datetime import datetime, timedelta
from urllib.parse import urlparse

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder
from sqlalchemy import func, select

import channels
import config
from admin import IsAdmin, btn, cb_prods, kb, product_card
from bot import (GAMES, UI_KEYS, UI_STYLE_DEFAULT, admin_order_kb, admin_order_text, build_menu, e, get_user_by_id)
from database import Session
from i18n import t
from models import Admin, Category, FinancialRecord, Media, Order, PayCard, Product, PromoCode
from i18n import money
from services import (cashback_pct, get_channel, get_finance, get_setting, get_ui, min_topup, promo_users, ref_bonus, set_setting)

log = logging.getLogger("admin2")
router = Router()
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())


class B(StatesGroup):
    input = State()


LN = ["uz", "ru", "en"]
LNAME = {"uz": "🇺🇿 O‘zbekcha", "ru": "🇷🇺 Русский", "en": "🇬🇧 English"}
CANCEL = "\n\nBekor qilish: /cancel"


async def ask2(cb: CallbackQuery, state: FSMContext, act: str, prompt: str, **data):
    await state.clear()
    await state.set_state(B.input)
    await state.update_data(act=act, **data)
    await cb.message.answer(prompt + CANCEL)
    await cb.answer()


def lang_q(what: str, step: int) -> str:
    return f"{what} — {LNAME[LN[step]]}" + ("\n(Birinchi tildagi bilan bir xil bo‘lsa «-» yuboring)" if step else "")


async def start_langs(cb, state, act, what, **data):
    await ask2(cb, state, act, lang_q(what, 0), step=0, vals={}, what=what, **data)


def num(txt: str):
    txt = re.sub(r"[\s,]", "", txt or "")
    return int(txt) if re.fullmatch(r"-?\d+", txt) else None


ALLOWED_IMG = {"image/jpeg", "image/png", "image/webp", "image/gif"}  # SVG ruxsat etilmaydi (xavfsizlik)


async def _public_host(host: str) -> bool:
    """Ichki tarmoq manzillariga so'rov yuborilmasligi uchun (SSRF himoyasi)."""
    try:
        infos = await asyncio.to_thread(socket.getaddrinfo, host, None)
    except Exception:
        return False
    for i in infos:
        ip = ipaddress.ip_address(i[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            return False
    return True


async def fetch_image(url: str):
    """To'g'ridan-to'g'ri rasm havolasidan yuklaydi -> (bytes, mime) yoki None."""
    import httpx
    async with httpx.AsyncClient(timeout=12, follow_redirects=False, headers={"User-Agent": "Mozilla/5.0"}) as c:
        for _ in range(4):
            u = urlparse(url)
            if u.scheme not in ("http", "https") or not u.hostname or not await _public_host(u.hostname):
                return None
            try:
                r = await c.get(url)
            except Exception:
                return None
            if r.is_redirect and r.headers.get("location"):
                url = str(httpx.URL(url).join(r.headers["location"]))
                continue
            ct = (r.headers.get("content-type") or "").split(";")[0].strip().lower()
            if r.status_code == 200 and ct in ALLOWED_IMG and 0 < len(r.content) <= 3_000_000:
                return r.content, ct
            return None
    return None


async def save_media(bot: Bot, msg: Message):
    """Telefondan yuborilgan rasm YOKI rasm havolasi (https://...jpg) -> bazaga saqlaydi -> '/media/ID' yoki None."""
    data = mime = None
    if msg.photo:
        data, mime = (await bot.download(msg.photo[-1].file_id)).read(), "image/jpeg"
    elif msg.document and (msg.document.mime_type or "") in ALLOWED_IMG and (msg.document.file_size or 0) < 3_000_000:
        data, mime = (await bot.download(msg.document.file_id)).read(), msg.document.mime_type
    elif re.match(r"https?://", (msg.text or "").strip()):
        got = await fetch_image((msg.text or "").strip())
        if got:
            data, mime = got
    if not data:
        return None
    async with Session() as s:
        async with s.begin():
            m = Media(data=data, mime=mime)
            s.add(m)
            await s.flush()
            mid = m.id
    return f"/media/{mid}"


# ------------------------------------------------------------------ buyurtmalar
@router.callback_query(F.data.startswith("b:ol:"))
async def cb_ol(cb: CallbackQuery):
    st = cb.data.split(":")[2]
    q = select(Order).order_by(Order.id.desc()).limit(10)
    q = q.where(Order.status.in_(["pending", "processing"])) if st == "active" else q.where(Order.status == st)
    async with Session() as s:
        orders = (await s.scalars(q)).all()
    if not orders:
        return await cb.answer("Bo‘sh ✅", show_alert=True)
    for o in orders:
        await cb.message.answer(admin_order_text(o, await get_user_by_id(o.user_id)), reply_markup=admin_order_kb(o.public_id, o.status))
    await cb.answer()


@router.callback_query(F.data == "b:ofind")
async def cb_ofind(cb: CallbackQuery, state: FSMContext):
    await ask2(cb, state, "o_find", "🔎 Buyurtma ID sini yuboring:")


# ------------------------------------------------------------------ kategoriyalar (o'yinlar)
async def cat_card(cid: int):
    async with Session() as s:
        c = await s.get(Category, cid)
        n = await s.scalar(select(func.count(Product.id)).where(Product.category_id == cid)) if c else 0
    if not c:
        return None, None
    text = (f"🗂 <b>{e(c.emoji)} {e(c.name_uz)}</b> (#{c.id})\n🇷🇺 {e(c.name_ru)}\n🇬🇧 {e(c.name_en)}\n"
            f"🛍 Mahsulotlar: {n}\n🖼 Rasm: {'bor' if c.image_url else 'yo‘q (standart rasm)'}\n🏷 Belgi: {c.badge or '—'} · 🗂 Guruh: {'Servislar' if c.grp == 'services' else 'O‘yinlar'}\n👁 {'faol ✅' if c.active else 'yashirin 🚫'}")
    return text, kb(
        [btn("📝 Nom", f"b:ce:{cid}:nm"), btn("😀 Emoji", f"b:ce:{cid}:em")],
        [btn("🖼 Rasm", f"b:ce:{cid}:im"), btn("🚫 Yashirish" if c.active else "✅ Ko‘rsatish", f"b:ce:{cid}:tg")],
        [btn("🏷 Belgi", f"b:ce:{cid}:bd"), btn("🗂 Guruh", f"b:ce:{cid}:gp")],
        [btn("🗑 O‘chirish", f"b:ce:{cid}:del")], [btn("⬅️ Kategoriyalar", "b:cats")])


@router.callback_query(F.data == "b:cats")
async def cb_cats(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    async with Session() as s:
        cats = (await s.scalars(select(Category).order_by(Category.sort, Category.id))).all()
    b = InlineKeyboardBuilder()
    for c in cats:
        b.button(text=f"{'' if c.active else '🚫 '}{c.emoji} {c.name_uz}", callback_data=f"b:c:{c.id}")
    b.button(text="➕ Yangi kategoriya (o‘yin)", callback_data="b:cadd")
    b.button(text="⬅️ Admin panel", callback_data="a:menu")
    b.adjust(2)
    await cb.message.edit_text("🗂 <b>Kategoriyalar (o‘yinlar)</b>\nYangi o‘yin qo‘shish uchun ➕ ni bosing.", reply_markup=b.as_markup())
    await cb.answer()


@router.callback_query(F.data.startswith("b:c:"))
async def cb_cat(cb: CallbackQuery):
    text, markup = await cat_card(int(cb.data.split(":")[2]))
    if not text:
        return await cb.answer("Topilmadi", show_alert=True)
    await cb.message.edit_text(text, reply_markup=markup)
    await cb.answer()


@router.callback_query(F.data == "b:cadd")
async def cb_cadd(cb: CallbackQuery, state: FSMContext):
    await start_langs(cb, state, "nm_c_new", "📝 Yangi o‘yin/kategoriya nomi")


@router.callback_query(F.data.startswith("b:cng:"))
async def cb_cng(cb: CallbackQuery, state: FSMContext):
    d = await state.get_data()
    if d.get("act") != "c_new_group":
        return await cb.answer("Sessiya tugagan", show_alert=True)
    names = d["names"]
    async with Session() as s:
        async with s.begin():
            top = await s.scalar(select(func.coalesce(func.max(Category.sort), 0)).select_from(Category))
            c = Category(slug="c" + secrets.token_hex(3), emoji=d["emoji"], name_uz=names["uz"], name_ru=names["ru"], name_en=names["en"],
                         sort=(top or 0) + 1, image_url=d.get("url"), badge=d.get("badge") or "", grp=cb.data.split(":")[2])
            s.add(c)
            await s.flush()
            cid = c.id
    await state.clear()
    text, markup = await cat_card(cid)
    await cb.message.answer("✅ Yangi o‘yin/kategoriya qo‘shildi. Endi «🛍 Mahsulotlar → ➕» orqali unga donat mahsulotlarini qo‘shing.\n\n" + text, reply_markup=markup)
    await cb.answer()


@router.callback_query(F.data.startswith("b:ce:"))
async def cb_ce(cb: CallbackQuery, state: FSMContext):
    _, _, cid, f = cb.data.split(":")
    cid = int(cid)
    if f == "nm":
        return await start_langs(cb, state, "nm_c_edit", "📝 Kategoriya nomi", cid=cid)
    if f == "em":
        return await ask2(cb, state, "c_emoji", "😀 Yangi emoji yuboring (masalan 🎮):", cid=cid)
    if f == "im":
        return await ask2(cb, state, "c_img", "🖼 Rasm yuboring (telefondan) yoki rasmning to‘g‘ridan-to‘g‘ri havolasini yuboring (https://...jpg). Olib tashlash uchun «-»:", cid=cid)
    if f == "bd":
        return await ask2(cb, state, "c_badge", "🏷 Kartadagi belgini yuboring (masalan Global, AVTO, GIFTS). Olib tashlash uchun «-»:", cid=cid)
    if f in ("tg", "gp"):
        async with Session() as s:
            async with s.begin():
                c = await s.get(Category, cid)
                if c and f == "tg":
                    c.active = not c.active
                elif c:
                    c.grp = "games" if c.grp == "services" else "services"
        text, markup = await cat_card(cid)
        await cb.message.edit_text(text, reply_markup=markup)
        return await cb.answer("OK")
    if f == "del":
        async with Session() as s:
            n = await s.scalar(select(func.count(Product.id)).where(Product.category_id == cid))
        if n:
            return await cb.answer(f"Ichida {n} ta mahsulot bor. Avval ularni o‘chiring yoki kategoriyani yashiring.", show_alert=True)
        async with Session() as s:
            async with s.begin():
                c = await s.get(Category, cid)
                if c:
                    await s.delete(c)
        await cb.answer("O‘chirildi")
        await cb_cats(cb, state)


# ------------------------------------------------------------------ mahsulot qo'shimcha tahrir
@router.callback_query(F.data.startswith("b:pe:"))
async def cb_pe(cb: CallbackQuery, state: FSMContext):
    _, _, pid, f = cb.data.split(":")
    pid = int(pid)
    if f == "nm":
        return await start_langs(cb, state, "nm_p_edit", "📝 Mahsulot nomi", pid=pid)
    if f == "ds":
        return await start_langs(cb, state, "ds_p_edit", "🗒 Mahsulot tavsifi (o‘chirish uchun birinchisiga «-»)", pid=pid)
    if f == "im":
        return await ask2(cb, state, "p_img", "🖼 Rasm yuboring (telefondan) yoki rasmning to‘g‘ridan-to‘g‘ri havolasini yuboring (https://...jpg). Olib tashlash uchun «-»:", pid=pid)
    if f == "mx":
        return await ask2(cb, state, "p_maxq", "🔢 Bir buyurtmada eng ko‘p miqdor (1 = faqat bittadan):", pid=pid)
    if f == "gm":
        b = InlineKeyboardBuilder()
        b.button(text="ID kerak emas", callback_data=f"b:pgm:{pid}:none")
        for g, label in GAMES.items():
            b.button(text=f"🆔 {label}", callback_data=f"b:pgm:{pid}:{g}")
        b.button(text="⬅️ Orqaga", callback_data=f"a:p:{pid}")
        b.adjust(1)
        await cb.message.edit_text("🎮 Xarid uchun qaysi ID kerak?\n«Game ID» — nickname tekshirilmaydi, admin qo‘lda tekshiradi (yangi o‘yinlar uchun).",
                                   reply_markup=b.as_markup())
        return await cb.answer()
    if f == "del":
        async with Session() as s:
            n = await s.scalar(select(func.count(Order.id)).where(Order.product_id == pid))
        async with Session() as s:
            async with s.begin():
                p = await s.get(Product, pid)
                if p and n:
                    p.active = False
                elif p:
                    await s.delete(p)
        await cb.answer("Buyurtmalari bor: yashirildi" if n else "O‘chirildi", show_alert=bool(n))
        await cb_prods(cb, state)


@router.callback_query(F.data.startswith("b:pgm:"))
async def cb_pgm(cb: CallbackQuery):
    _, _, pid, g = cb.data.split(":")
    async with Session() as s:
        async with s.begin():
            p = await s.get(Product, int(pid))
            if p:
                p.requires_game_id, p.game = (g != "none"), (None if g == "none" else g)
    text, markup = await product_card(int(pid))
    await cb.message.edit_text(text, reply_markup=markup)
    await cb.answer("OK")


# ------------------------------------------------------------------ to'lov kartalari
@router.callback_query(F.data == "b:cards")
async def cb_cards(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    async with Session() as s:
        cards = (await s.scalars(select(PayCard).order_by(PayCard.id))).all()
    b = InlineKeyboardBuilder()
    lines = []
    for c in cards:
        lines.append(f"{'✅' if c.active else '🚫'} <code>{e(c.number)}</code> — {e(c.holder)}" + (f" ({e(c.bank)})" if c.bank else ""))
        b.button(text=f"{'🚫 O‘chirib qo‘yish' if c.active else '✅ Yoqish'} …{c.number[-4:]}", callback_data=f"b:ct:{c.id}")
        b.button(text=f"🗑 …{c.number[-4:]}", callback_data=f"b:cx:{c.id}")
    b.button(text="➕ Karta qo‘shish", callback_data="b:cdnew")
    b.button(text="⬅️ Admin panel", callback_data="a:menu")
    b.adjust(2)
    note = "" if cards or not config.CARD_NUMBER else "\n\n<i>Hozir .env dagi karta ishlatilmoqda. Karta qo‘shsangiz, o‘sha ishlatiladi.</i>"
    await cb.message.edit_text("💳 <b>To‘lov kartalari</b>\nFoydalanuvchilar balansni shu kartalarga to‘ldiradi (bot va Mini App).\n\n" +
                               ("\n".join(lines) or "Karta yo‘q.") + note, reply_markup=b.as_markup())
    await cb.answer()


@router.callback_query(F.data.startswith("b:ct:"))
async def cb_ctoggle(cb: CallbackQuery, state: FSMContext):
    async with Session() as s:
        async with s.begin():
            c = await s.get(PayCard, int(cb.data.split(":")[2]))
            if c:
                c.active = not c.active
    await cb_cards(cb, state)


@router.callback_query(F.data.startswith("b:cx:"))
async def cb_cdel(cb: CallbackQuery, state: FSMContext):
    async with Session() as s:
        async with s.begin():
            c = await s.get(PayCard, int(cb.data.split(":")[2]))
            if c:
                await s.delete(c)
    await cb_cards(cb, state)


@router.callback_query(F.data == "b:cdnew")
async def cb_cdnew(cb: CallbackQuery, state: FSMContext):
    await ask2(cb, state, "cd_num", "💳 Karta raqamini yuboring (16 raqam):")


# ------------------------------------------------------------------ adminlar
@router.callback_query(F.data == "b:adm")
async def cb_adm(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    async with Session() as s:
        rows = (await s.scalars(select(Admin).order_by(Admin.id))).all()
    b = InlineKeyboardBuilder()
    lines = []
    for a in rows:
        owner = a.tg_id in config.ADMIN_IDS
        lines.append(f"{'👑' if owner else '👤'} <code>{a.tg_id}</code>" + (" (asosiy)" if owner else ""))
        if not owner and a.tg_id != cb.from_user.id:
            b.button(text=f"🗑 {a.tg_id}", callback_data=f"b:ad:{a.tg_id}")
    b.button(text="➕ Admin qo‘shish", callback_data="b:aadd")
    b.button(text="⬅️ Admin panel", callback_data="a:menu")
    b.adjust(2)
    await cb.message.edit_text("👑 <b>Adminlar</b>\n\n" + "\n".join(lines), reply_markup=b.as_markup())
    await cb.answer()


@router.callback_query(F.data.startswith("b:ad:"))
async def cb_addel(cb: CallbackQuery, state: FSMContext):
    tg = int(cb.data.split(":")[2])
    if tg not in config.ADMIN_IDS and tg != cb.from_user.id:
        async with Session() as s:
            async with s.begin():
                a = await s.scalar(select(Admin).where(Admin.tg_id == tg))
                if a:
                    await s.delete(a)
    await cb_adm(cb, state)


@router.callback_query(F.data == "b:aadd")
async def cb_aadd(cb: CallbackQuery, state: FSMContext):
    await ask2(cb, state, "ad_add", "👤 Yangi adminning Telegram ID sini yuboring (u botda /start bosgan bo‘lsin):")


# ------------------------------------------------------------------ sozlamalar
@router.callback_query(F.data == "b:set")
async def cb_set(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    await cb.message.edit_text(
        f"⚙️ <b>Sozlamalar</b>\n\n💳 Minimal to‘ldirish: <b>{money(await min_topup())}</b>\n🎁 Referal bonusi: <b>{money(await ref_bonus())}</b>\n"
        f"💎 Cashback: <b>{await cashback_pct()}%</b> (bajarilgan buyurtma summasidan, bonus balansga)",
        reply_markup=kb([btn("✏️ Minimal to‘ldirish", "b:setmin")], [btn("🎁 Referal bonusi", "a:refset")],
                        [btn("💎 Cashback foizi", "b:setcb")], [btn("⬅️ Admin panel", "a:menu")]))
    await cb.answer()


@router.callback_query(F.data == "b:setcb")
async def cb_setcb(cb: CallbackQuery, state: FSMContext):
    await ask2(cb, state, "set_cb", "💎 Cashback foizini yuboring (0–50, 0 = o‘chirish):")


@router.callback_query(F.data == "b:setmin")
async def cb_setmin(cb: CallbackQuery, state: FSMContext):
    await ask2(cb, state, "set_min", "✏️ Minimal to‘ldirish summasini yuboring (so‘m):")


# ------------------------------------------------------------------ menyu dizayni (rang + premium emoji)
SIC = {"primary": "🔵", "success": "🟢", "danger": "🔴", "none": "⚪"}


async def ui_screen():
    ui = await get_ui()
    b = InlineKeyboardBuilder()
    for k in UI_KEYS:
        st = ui.get(f"style_{k}", UI_STYLE_DEFAULT[k])
        b.button(text=f"{SIC.get(st, '⚪')} {t('uz', 'menu_' + k)}{' ✨' if ui.get('icon_' + k) else ''}", callback_data=f"b:uk:{k}")
    b.button(text="👁 Sinab ko‘rish", callback_data="b:uitest")
    b.button(text="⬅️ Admin panel", callback_data="a:menu")
    b.adjust(2)
    text = ("🎨 <b>Menyu dizayni</b>\n\nHar bir tugmaning <b>rangi</b> (🔵🟢🔴) va <b>premium emoji</b> belgisini (✨) tanlang.\n"
            "Premium emoji ishlashi uchun bot egasida <b>Telegram Premium</b> bo‘lishi shart.\n"
            "Foydalanuvchilarda yangi menyu /start dan keyin ko‘rinadi.")
    return text, b.as_markup()


@router.callback_query(F.data == "b:ui")
async def cb_ui(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    text, markup = await ui_screen()
    await cb.message.edit_text(text, reply_markup=markup)
    await cb.answer()


@router.callback_query(F.data.startswith("b:uk:"))
async def cb_uk(cb: CallbackQuery):
    k = cb.data.split(":")[2]
    await cb.message.edit_text(f"🎨 <b>{e(t('uz', 'menu_' + k))}</b> tugmasi", reply_markup=kb(
        [btn("🔵 Ko‘k", f"b:us:{k}:primary"), btn("🟢 Yashil", f"b:us:{k}:success")],
        [btn("🔴 Qizil", f"b:us:{k}:danger"), btn("⚪ Oddiy", f"b:us:{k}:none")],
        [btn("✨ Premium emoji qo‘yish", f"b:uii:{k}")], [btn("🗑 Emojini olib tashlash", f"b:uid:{k}")],
        [btn("⬅️ Orqaga", "b:ui")]))
    await cb.answer()


@router.callback_query(F.data.startswith("b:us:"))
async def cb_us(cb: CallbackQuery):
    _, _, k, st = cb.data.split(":")
    await set_setting(f"ui_style_{k}", st)
    text, markup = await ui_screen()
    await cb.message.edit_text(text, reply_markup=markup)
    await cb.answer("Saqlandi")


@router.callback_query(F.data.startswith("b:uii:"))
async def cb_uii(cb: CallbackQuery, state: FSMContext):
    await ask2(cb, state, "ui_icon", "✨ Menga <b>bitta premium emoji</b> yuboring (klaviaturadan premium emoji tanlab, boshqa matnsiz yuboring):",
               key=cb.data.split(":")[2])


@router.callback_query(F.data.startswith("b:uid:"))
async def cb_uid(cb: CallbackQuery):
    await set_setting(f"ui_icon_{cb.data.split(':')[2]}", "")
    text, markup = await ui_screen()
    await cb.message.edit_text(text, reply_markup=markup)
    await cb.answer("Olib tashlandi")


@router.callback_query(F.data == "b:uitest")
async def cb_uitest(cb: CallbackQuery):
    try:
        await cb.message.answer("👁 Sinov menyusi (sizdagi ko‘rinish):", reply_markup=await build_menu("uz", True))
    except Exception as ex:
        await cb.message.answer(f"❌ Telegram menyuni qabul qilmadi: <code>{e(ex)}</code>\n\nSabab: premium emoji ID noto‘g‘ri yoki bot egasida Telegram Premium yo‘q. "
                                f"Emojini olib tashlang yoki boshqasini yuboring.")
    await cb.answer()


# ------------------------------------------------------------------ matn/rasm kiritish (FSM)
@router.message(B.input, ~F.text.startswith("/"))
async def on_input2(msg: Message, state: FSMContext, bot: Bot):
    d = await state.get_data()
    act = d.get("act")
    txt = (msg.text or msg.caption or "").strip()
    bad = lambda: msg.answer("❌ Noto‘g‘ri qiymat. Qayta yuboring yoki /cancel.")
    if act and act.startswith(("pr_", "fe_", "set_cb")):
        return await promo_fin_input(msg, state, bot, d, act, txt)

    # ---- uch tilli matn (nom/tavsif)
    if act in ("nm_c_new", "nm_c_edit", "nm_p_edit", "ds_p_edit"):
        step, vals = d.get("step", 0), d.get("vals", {})
        is_desc = act.startswith("ds")
        if txt == "-" and step > 0:
            val = vals["uz"]
        elif txt == "-" and is_desc:
            val = ""
        elif 2 <= len(txt) <= (1000 if is_desc else 100):
            val = txt
        else:
            return await bad()
        vals[LN[step]] = val
        if step < 2:
            await state.update_data(vals=vals, step=step + 1)
            return await msg.answer(lang_q(d["what"], step + 1) + CANCEL)
        if act == "nm_c_new":
            await state.update_data(act="c_new_emoji", names=vals)
            return await msg.answer("😀 Emoji yuboring (masalan 🎮):" + CANCEL)
        async with Session() as s:
            async with s.begin():
                if act == "nm_c_edit":
                    c = await s.get(Category, d["cid"])
                    c.name_uz, c.name_ru, c.name_en = vals["uz"], vals["ru"], vals["en"]
                else:
                    p = await s.get(Product, d["pid"])
                    if is_desc:
                        p.desc_uz, p.desc_ru, p.desc_en = vals["uz"], vals["ru"], vals["en"]
                    else:
                        p.name_uz, p.name_ru, p.name_en = vals["uz"], vals["ru"], vals["en"]
        await state.clear()
        if act == "nm_c_edit":
            text, markup = await cat_card(d["cid"])
        else:
            text, markup = await product_card(d["pid"])
        return await msg.answer("✅ Saqlandi.\n\n" + text, reply_markup=markup)

    # ---- yangi kategoriya
    if act == "c_new_emoji":
        if not txt or len(txt) > 8:
            return await bad()
        await state.update_data(act="c_new_img", emoji=txt)
        return await msg.answer("🖼 O‘yin rasmini yuboring (kvadrat yoki gorizontal; telefondan yoki https://...jpg havolasi) yoki standart rasm uchun «-»:" + CANCEL)
    if act == "c_new_img":
        url = None
        if txt != "-" or msg.photo or msg.document:
            url = await save_media(bot, msg)
            if not url:
                return await msg.answer("❌ Rasm yuboring, to‘g‘ridan-to‘g‘ri rasm havolasini yuboring yoki «-» yozing." + CANCEL)
        await state.update_data(act="c_new_badge", url=url)
        return await msg.answer("🏷 Kartadagi belgi (masalan Global, AVTO, GIFTS) yoki «-»:" + CANCEL)
    if act == "c_new_badge":
        await state.update_data(act="c_new_group", badge="" if txt == "-" else txt[:16])
        return await msg.answer("🗂 Qaysi guruhga qo‘shiladi?", reply_markup=kb([btn("🎮 O‘yinlar", "b:cng:games"), btn("🛠 Servislar", "b:cng:services")]))
    if act == "c_badge":
        async with Session() as s:
            async with s.begin():
                (await s.get(Category, d["cid"])).badge = "" if txt == "-" else txt[:16]
        await state.clear()
        text, markup = await cat_card(d["cid"])
        return await msg.answer("✅ Saqlandi.\n\n" + text, reply_markup=markup)

    # ---- kategoriya emoji / rasm, mahsulot rasmi
    if act == "c_emoji":
        if not txt or len(txt) > 8:
            return await bad()
        async with Session() as s:
            async with s.begin():
                (await s.get(Category, d["cid"])).emoji = txt
        await state.clear()
        text, markup = await cat_card(d["cid"])
        return await msg.answer("✅ Saqlandi.\n\n" + text, reply_markup=markup)
    if act in ("c_img", "p_img"):
        if txt == "-" and not msg.photo and not msg.document:
            url = None
        else:
            url = await save_media(bot, msg)
            if not url:
                return await msg.answer("❌ Rasm yuboring yoki «-» yozing." + CANCEL)
        async with Session() as s:
            async with s.begin():
                row = await s.get(Category, d["cid"]) if act == "c_img" else await s.get(Product, d["pid"])
                row.image_url = url
        await state.clear()
        text, markup = await (cat_card(d["cid"]) if act == "c_img" else product_card(d["pid"]))
        return await msg.answer("✅ Rasm yangilandi.\n\n" + text, reply_markup=markup)
    if act == "p_maxq":
        n = num(txt)
        if not n or not (1 <= n <= 1000):
            return await bad()
        async with Session() as s:
            async with s.begin():
                p = await s.get(Product, d["pid"])
                p.max_qty = n
                p.min_qty = min(p.min_qty, n)
        await state.clear()
        text, markup = await product_card(d["pid"])
        return await msg.answer("✅ Saqlandi.\n\n" + text, reply_markup=markup)

    # ---- buyurtma qidirish
    if act == "o_find":
        async with Session() as s:
            o = await s.scalar(select(Order).where(Order.public_id == txt.upper()))
        if not o:
            return await msg.answer("❌ Buyurtma topilmadi. Qayta yuboring yoki /cancel.")
        await state.clear()
        return await msg.answer(admin_order_text(o, await get_user_by_id(o.user_id)), reply_markup=admin_order_kb(o.public_id, o.status))

    # ---- karta qo'shish
    if act == "cd_num":
        digits = re.sub(r"\D", "", txt)
        if not (12 <= len(digits) <= 19):
            return await bad()
        await state.update_data(act="cd_holder", number=digits)
        return await msg.answer("👤 Karta egasining ismini yuboring:" + CANCEL)
    if act == "cd_holder":
        if not (2 <= len(txt) <= 64):
            return await bad()
        await state.update_data(act="cd_bank", holder=txt)
        return await msg.answer("🏦 Bank nomi (masalan Uzcard, Humo) yoki «-»:" + CANCEL)
    if act == "cd_bank":
        async with Session() as s:
            async with s.begin():
                s.add(PayCard(number=d["number"], holder=d["holder"], bank=None if txt == "-" else txt[:64], active=True))
        await state.clear()
        return await msg.answer("✅ Karta qo‘shildi.", reply_markup=kb([btn("💳 Kartalar", "b:cards")]))

    # ---- admin qo'shish
    if act == "ad_add":
        if not txt.isdigit():
            return await bad()
        async with Session() as s:
            async with s.begin():
                if not await s.scalar(select(Admin.id).where(Admin.tg_id == int(txt))):
                    s.add(Admin(tg_id=int(txt), role="admin"))
        await state.clear()
        try:
            await bot.send_message(int(txt), "👑 Siz admin qilindingiz. /start ni bosing.")
        except Exception:
            pass
        return await msg.answer("✅ Admin qo‘shildi.", reply_markup=kb([btn("👑 Adminlar", "b:adm")]))

    # ---- sozlamalar
    if act == "set_min":
        n = num(txt)
        if not n or n < 1:
            return await bad()
        await set_setting("min_topup", n)
        await state.clear()
        return await msg.answer("✅ Saqlandi.", reply_markup=kb([btn("⚙️ Sozlamalar", "b:set")]))

    # ---- premium emoji
    if act == "ui_icon":
        ids = [x.custom_emoji_id for x in (msg.entities or []) if x.type == "custom_emoji"]
        if not ids:
            return await msg.answer("❌ Premium emoji topilmadi. Faqat <b>premium emoji</b> yuboring (oddiy emoji emas)." + CANCEL)
        await set_setting(f"ui_icon_{d['key']}", ids[0])
        await state.clear()
        text, markup = await ui_screen()
        return await msg.answer("✅ Premium emoji saqlandi. «👁 Sinab ko‘rish» bilan tekshiring.\n\n" + text, reply_markup=markup)


# ------------------------------------------------------------------ promokodlar (bonus / chegirma %, / chegirma so'm)
def promo_label(p: PromoCode) -> str:
    if p.kind == "balance":
        return f"💰 bonus {money(p.amount)}"
    return f"💸 {p.percent}%" if p.percent else f"💵 −{money(p.amount)}"


@router.callback_query(F.data == "b:promo")
async def cb_promos(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    async with Session() as s:
        ps = (await s.scalars(select(PromoCode).order_by(PromoCode.id.desc()).limit(30))).all()
    b = InlineKeyboardBuilder()
    for p in ps:
        b.button(text=f"{'✅' if p.active else '🚫'} {p.code} · {promo_label(p)}", callback_data=f"b:pm:{p.id}")
    b.button(text="➕ Promokod yaratish", callback_data="b:pnew")
    b.button(text="⬅️ Admin panel", callback_data="a:menu")
    b.adjust(1)
    await cb.message.edit_text("🎟 <b>Promokodlar</b>\n\n💰 Bonus — kod kiritilganda hamyonga pul tushadi\n💸 Chegirma — xarid narxini kamaytiradi",
                               reply_markup=b.as_markup())
    await cb.answer()


async def promo_card(pid: int):
    async with Session() as s:
        p = await s.get(PromoCode, pid)
    if not p:
        return None, None
    exp = f"{p.expires_at:%d.%m.%Y %H:%M}" if p.expires_at else "muddatsiz"
    text = (f"🎟 <b><code>{p.code}</code></b>\nTur: {promo_label(p)}\n👥 Ishlatilgan: {p.used}/{p.max_uses or '∞'}\n"
            f"🔁 Bir foydalanuvchiga: {p.per_user} marta\n⏳ Muddat: {exp}\n🚦 {'faol ✅' if p.active else 'o‘chirilgan 🚫'}")
    return text, kb([btn("🚫 O‘chirish" if p.active else "✅ Yoqish", f"b:pmt:{pid}")], [btn("👥 Kim ishlatgan", f"b:pmu:{pid}")],
                    [btn("⬅️ Promokodlar", "b:promo")])


@router.callback_query(F.data.startswith("b:pm:"))
async def cb_pm(cb: CallbackQuery):
    text, markup = await promo_card(int(cb.data.split(":")[2]))
    if not text:
        return await cb.answer("Topilmadi", show_alert=True)
    await cb.message.edit_text(text, reply_markup=markup)
    await cb.answer()


@router.callback_query(F.data.startswith("b:pmt:"))
async def cb_pmt(cb: CallbackQuery):
    pid = int(cb.data.split(":")[2])
    async with Session() as s:
        async with s.begin():
            p = await s.get(PromoCode, pid)
            if p:
                p.active = not p.active
    text, markup = await promo_card(pid)
    await cb.message.edit_text(text, reply_markup=markup)
    await cb.answer("OK")


@router.callback_query(F.data.startswith("b:pmu:"))
async def cb_pmu(cb: CallbackQuery):
    rows = await promo_users(int(cb.data.split(":")[2]))
    lines = [f"👤 {e(r[0])} (@{e(r[1])}) <code>{r[2]}</code> — {r[3]} marta" for r in rows]
    await cb.message.answer("👥 <b>Ishlatganlar</b>\n\n" + ("\n".join(lines) or "Hali hech kim ishlatmagan."))
    await cb.answer()


@router.callback_query(F.data == "b:pnew")
async def cb_pnew(cb: CallbackQuery):
    await cb.message.edit_text("🎟 Promokod turini tanlang:", reply_markup=kb(
        [btn("💰 Bonus (hamyonga pul tushadi)", "b:pnt:balance")], [btn("💸 Chegirma — foiz (%)", "b:pnt:percent")],
        [btn("💵 Chegirma — summa (so‘m)", "b:pnt:fixed")], [btn("⬅️ Orqaga", "b:promo")]))
    await cb.answer()


@router.callback_query(F.data.startswith("b:pnt:"))
async def cb_pnew_type(cb: CallbackQuery, state: FSMContext):
    await ask2(cb, state, "pr_code", "🎟 Promokod nomini yuboring (A-Z, 0-9, 3–20 belgi, masalan ISMOIL5000) yoki <code>auto</code>:",
               kind=cb.data.split(":")[2])


# ------------------------------------------------------------------ moliya (daromad / xarajat / sof foyda)
PL = {"day": "Bugun", "month": "Shu oy", "all": "Jami"}


@router.callback_query(F.data.startswith("b:fin"))
async def cb_fin(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    parts = cb.data.split(":")
    period = parts[2] if len(parts) > 2 and parts[2] in PL else "day"
    f = await get_finance(period)
    text = (f"💹 <b>Moliya — {PL[period]}</b>\n\n🛒 Bajarilgan buyurtmalar: <b>{f['orders']}</b>\n💰 Tushum: <b>{money(f['revenue'])}</b>\n"
            f"💸 Xarajatlar: <b>{money(f['expense'])}</b>\n💎 Cashback: <b>{money(f['cashback'])}</b>\n🎁 Referal bonuslari: <b>{money(f['bonus'])}</b>\n"
            f"━━━━━━━━━━\n📈 <b>Sof foyda: {money(f['net'])}</b>\n\n<i>Xarajatni «➕ Xarajat» orqali o‘zingiz kiritasiz (masalan, mahsulot tannarxi).</i>")
    try:
        await cb.message.edit_text(text, reply_markup=kb([btn("Bugun", "b:fin:day"), btn("Shu oy", "b:fin:month"), btn("Jami", "b:fin:all")],
                                                        [btn("➕ Xarajat qo‘shish", "b:fexp")], [btn("⬅️ Admin panel", "a:menu")]))
    except Exception:
        pass
    await cb.answer()


@router.callback_query(F.data == "b:fexp")
async def cb_fexp(cb: CallbackQuery, state: FSMContext):
    await ask2(cb, state, "fe_amt", "💸 Xarajat summasini yuboring (so‘m):")


async def promo_fin_input(msg: Message, state: FSMContext, bot: Bot, d: dict, act: str, txt: str):
    bad = lambda: msg.answer("❌ Noto‘g‘ri qiymat. Qayta yuboring yoki /cancel.")
    kind = d.get("kind")
    if act == "pr_code":
        code = secrets.token_hex(3).upper() if txt.lower() == "auto" else txt.upper()
        if not re.fullmatch(r"[A-Z0-9_]{3,20}", code):
            return await bad()
        async with Session() as s:
            if await s.scalar(select(PromoCode.id).where(PromoCode.code == code)):
                return await msg.answer("❌ Bunday kod bor. Boshqasini yuboring.")
        if kind == "percent":
            await state.update_data(act="pr_pct", code=code)
            return await msg.answer("💸 Chegirma foizi (1–100):" + CANCEL)
        await state.update_data(act="pr_amt", code=code)
        return await msg.answer(("💰 Foydalanuvchi hamyoniga tushadigan summa (so‘m):" if kind == "balance"
                                 else "💵 Chegirma summasi (so‘m):") + CANCEL)
    if act in ("pr_pct", "pr_amt"):
        n = num(txt)
        if not n or n <= 0 or (act == "pr_pct" and n > 100) or n > 100_000_000:
            return await bad()
        await state.update_data(act="pr_limit", **({"pct": n} if act == "pr_pct" else {"amt": n}))
        return await msg.answer("👥 Jami necha marta ishlatilishi mumkin? (0 = cheksiz; bonus kod uchun kamida 1)" + CANCEL)
    if act == "pr_limit":
        n = num(txt)
        if n is None or n < 0 or (kind == "balance" and n < 1):
            return await msg.answer("❌ Bonus kod uchun limit kamida 1 bo‘lishi shart (pul chiqib ketmasligi uchun).")
        await state.update_data(act="pr_per", limit=n)
        return await msg.answer("🔁 Bitta foydalanuvchi necha marta ishlata oladi? (1–100)" + CANCEL)
    if act == "pr_per":
        n = num(txt)
        if not n or not (1 <= n <= 100):
            return await bad()
        await state.update_data(act="pr_days", per=n)
        return await msg.answer("⏳ Necha kun amal qiladi? (0 = muddatsiz)" + CANCEL)
    if act == "pr_days":
        n = num(txt)
        if n is None or n < 0:
            return await bad()
        exp = datetime.utcnow() + timedelta(days=n) if n else None
        async with Session() as s:
            async with s.begin():
                pc = PromoCode(code=d["code"], kind="balance" if kind == "balance" else "discount", percent=d.get("pct", 0),
                               amount=d.get("amt", 0), max_uses=d["limit"], per_user=d["per"], expires_at=exp, active=True)
                s.add(pc)
                await s.flush()
                promo_id = pc.id
        await state.clear()
        posted = await channels.on_promo_created(promo_id)
        return await msg.answer(f"✅ Promokod <code>{d['code']}</code> yaratildi.\n" +
                                ("📣 Promokod kanaliga yuborildi." if posted else "ℹ️ Promokod kanali belgilanmagan, post yuborilmadi."),
                                reply_markup=kb([btn("🎟 Promokodlar", "b:promo")]))
    if act == "fe_amt":
        n = num(txt)
        if not n or n <= 0:
            return await bad()
        await state.update_data(act="fe_note", amt=n)
        return await msg.answer("📝 Izoh (nimaga sarflandi) yoki «-»:" + CANCEL)
    if act == "fe_note":
        async with Session() as s:
            async with s.begin():
                s.add(FinancialRecord(kind="expense", amount=d["amt"], note=None if txt == "-" else txt[:200]))
        await state.clear()
        return await msg.answer("✅ Xarajat qo‘shildi.", reply_markup=kb([btn("💹 Moliya", "b:fin")]))
    if act == "set_cb":
        n = num(txt)
        if n is None or not (0 <= n <= 50):
            return await bad()
        await set_setting("cashback_pct", n)
        await state.clear()
        return await msg.answer(f"✅ Cashback: <b>{n}%</b>", reply_markup=kb([btn("⚙️ Sozlamalar", "b:set")]))
