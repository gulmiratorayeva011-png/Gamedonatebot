import html
import logging
import re
import secrets
from datetime import datetime
from urllib.parse import quote

from aiogram import BaseMiddleware, Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, KeyboardButton, Message,
                           MenuButtonWebApp, ReplyKeyboardMarkup, WebAppInfo)
from aiogram.utils.keyboard import InlineKeyboardBuilder
from sqlalchemy import func, or_, select
from sqlalchemy import update as sa_update

import channels
import config
from database import Session
from i18n import all_t, loc, money, t
from models import (Admin, Category, Channel, Notification, Order, Payment, Product, Referral, Transaction, User)
from nickname import check_nickname
from services import (add_notification, add_review, adjust_balance, cashback_pct, favorite_ids, get_leaderboard, get_ratings,
                      toggle_favorite, change_status, check_promo, create_order, get_channel, get_ui, list_cards, min_topup,
                      redeem_promo, ref_bonus, resolve_payment)

log = logging.getLogger("bot")
router = Router()
GAMES = {"roblox": "Roblox", "pubg": "PUBG Mobile", "standoff2": "Standoff 2", "freefire": "Free Fire"}
_bot_username: str | None = None


class Buy(StatesGroup):
    qty = State()
    gameid = State()
    promo = State()


class Shop(StatesGroup):
    search = State()


class Wallet(StatesGroup):
    promo = State()


class Topup(StatesGroup):
    amount = State()
    receipt = State()


# ---------------------------------------------------------------- helpers
async def is_admin(tg_id: int) -> bool:
    if tg_id in config.ADMIN_IDS:
        return True
    async with Session() as s:
        return bool(await s.scalar(select(Admin.id).where(Admin.tg_id == tg_id)))


async def get_user(tg_id: int) -> User | None:
    async with Session() as s:
        return await s.scalar(select(User).where(User.tg_id == tg_id))


def e(x) -> str:
    return html.escape(str(x)) if x is not None else ""


def status_text(lang, st):
    return t(lang, f"st_{st}")


UI_KEYS = ["shop", "orders", "wallet", "fav", "profile", "ref", "top", "help"]
UI_STYLE_DEFAULT = {"shop": "primary", "orders": "success", "wallet": "primary", "fav": "danger", "profile": "success", "ref": "primary", "top": "success", "help": "danger"}


def mbtn(lang, key, ui, plain=False):
    """Menyu tugmasi: rang (style) va premium emoji (icon_custom_emoji_id) admin panelda sozlanadi."""
    kw = {}
    if not plain:
        st = ui.get(f"style_{key}", UI_STYLE_DEFAULT.get(key))
        if st in ("primary", "success", "danger"):
            kw["style"] = st
        if ui.get(f"icon_{key}"):
            kw["icon_custom_emoji_id"] = ui[f"icon_{key}"]
    return KeyboardButton(text=t(lang, f"menu_{key}"), **kw)


async def build_menu(lang, admin=False, plain=False) -> ReplyKeyboardMarkup:
    ui = {} if plain else await get_ui()
    m = lambda k: mbtn(lang, k, ui, plain)
    rows = [[m("shop"), m("orders")], [m("wallet"), m("fav")], [m("profile"), m("ref")], [m("top"), m("help")]]
    if admin:
        rows.append([KeyboardButton(text=t(lang, "menu_admin"), **({} if plain else {"style": "primary"}))])
    return ReplyKeyboardMarkup(resize_keyboard=True, keyboard=rows)


def lang_kb(prefix="lang") -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="🇺🇿 O‘zbekcha", callback_data=f"{prefix}:uz"),
        InlineKeyboardButton(text="🇷🇺 Русский", callback_data=f"{prefix}:ru"),
        InlineKeyboardButton(text="🇬🇧 English", callback_data=f"{prefix}:en"),
    ]])


async def missing_channels(bot: Bot, tg_id: int):
    async with Session() as s:
        chans = (await s.scalars(select(Channel).where(Channel.kind == "required", Channel.active.is_(True)))).all()
    missing = []
    for ch in chans:
        try:
            m = await bot.get_chat_member(ch.chat_id, tg_id)
            if m.status in ("left", "kicked"):
                missing.append(ch)
        except Exception as ex:  # bot kanalda admin emas / kanal topilmadi: foydalanuvchini bloklamaymiz, logga yozamiz
            log.warning("Obuna tekshirib bo'lmadi %s: %s", ch.chat_id, ex)
    return missing


def sub_kb(lang, chans) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    for i, ch in enumerate(chans, 1):
        url = ch.url or (f"https://t.me/{ch.username.lstrip('@')}" if ch.username else None)
        if url:
            b.row(InlineKeyboardButton(text=f"📢 {ch.username or i}", url=url))
    b.row(InlineKeyboardButton(text=t(lang, "sub_check"), callback_data="sub:check"))
    return b.as_markup()


# ---------------------------------------------------------------- guard
class Guard(BaseMiddleware):
    async def __call__(self, handler, event, data):
        u = event.from_user
        if not u:
            return await handler(event, data)
        bot: Bot = data["bot"]
        txt = event.text if isinstance(event, Message) else None
        cd = event.data if isinstance(event, CallbackQuery) else None
        free = (txt and txt.startswith("/start")) or (cd and (cd.startswith("lang:") or cd == "sub:check"))
        user = await get_user(u.id)
        admin = await is_admin(u.id)
        if user and user.is_banned and not admin:
            if isinstance(event, CallbackQuery):
                await event.answer(t(user.lang, "banned"), show_alert=True)
            else:
                await event.answer(t(user.lang, "banned"))
            return
        if free:
            return await handler(event, data)
        if not user or not user.lang:
            if isinstance(event, CallbackQuery):
                await event.answer(t(None, "need_start"), show_alert=True)
            else:
                await event.answer(t(None, "need_start"))
            return
        if not admin:
            miss = await missing_channels(bot, u.id)
            if miss:
                target = event.message if isinstance(event, CallbackQuery) else event
                await target.answer(t(user.lang, "sub_required"), reply_markup=sub_kb(user.lang, miss))
                if isinstance(event, CallbackQuery):
                    await event.answer()
                return
        data["user"] = user
        return await handler(event, data)


# ---------------------------------------------------------------- start / language / subscription
APP_BTN = {"uz": "✨ Do‘kon", "ru": "✨ Магазин", "en": "✨ Shop"}


async def set_app_button(bot: Bot, tg_id: int, lang: str | None):
    """Yozish maydoni yonidagi Mini App tugmasi (har bir foydalanuvchi tiliga mos)."""
    if not config.WEBAPP_URL:
        return
    try:
        await bot.set_chat_menu_button(chat_id=tg_id, menu_button=MenuButtonWebApp(
            text=APP_BTN.get(lang or "uz", APP_BTN["uz"]), web_app=WebAppInfo(url=config.WEBAPP_URL + "/")))
    except Exception as ex:
        log.warning("Mini App menyu tugmasi o'rnatilmadi (%s): %s", tg_id, ex)


async def send_menu(msg: Message, user: User):
    await set_app_button(msg.bot, user.tg_id, user.lang)
    fresh = await get_user(user.tg_id) or user
    text = t(user.lang, "welcome", name=e(user.first_name or ""), bal=money(fresh.balance, user.lang))
    admin = await is_admin(user.tg_id)
    try:
        await msg.answer(text, reply_markup=await build_menu(user.lang, admin))
    except Exception as ex:  # masalan premium emoji ID noto'g'ri bo'lsa: oddiy menyuga qaytamiz
        log.warning("Rangli menyu yuborilmadi, oddiy menyu ishlatildi: %s", ex)
        await msg.answer(text, reply_markup=await build_menu(user.lang, admin, plain=True))


async def send_help(target: Message, user: User):
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=t(user.lang, "help_op"), callback_data="sup:start")]])
    await target.answer(t(user.lang, "help"), reply_markup=kb)


@router.message(CommandStart())
async def cmd_start(msg: Message, command: CommandObject, state: FSMContext, bot: Bot):
    await state.clear()
    fu = msg.from_user
    arg = command.args or ""
    ref, is_new = None, False
    async with Session() as s:
        async with s.begin():
            user = await s.scalar(select(User).where(User.tg_id == fu.id))
            if not user:
                is_new = True
                if arg.startswith("ref") and arg[3:].isdigit() and int(arg[3:]) != fu.id:
                    if await s.scalar(select(User.id).where(User.tg_id == int(arg[3:]))):
                        ref = int(arg[3:])
                user = User(tg_id=fu.id, username=fu.username, first_name=fu.first_name, referred_by=ref)
                s.add(user)
                if ref:
                    s.add(Referral(referrer_tg_id=ref, referred_tg_id=fu.id))
            else:
                user.username, user.first_name = fu.username, fu.first_name
    if not user.lang:
        return await msg.answer(t(None, "choose_lang"), reply_markup=lang_kb())
    if not await is_admin(fu.id):
        miss = await missing_channels(bot, fu.id)
        if miss:
            return await msg.answer(t(user.lang, "sub_required"), reply_markup=sub_kb(user.lang, miss))
    await send_menu(msg, user)
    if arg == "support":
        await send_help(msg, user)


@router.callback_query(F.data.startswith("lang:"))
async def cb_lang(cb: CallbackQuery, bot: Bot):
    lang = cb.data.split(":")[1]
    if lang not in ("uz", "ru", "en"):
        return await cb.answer()
    async with Session() as s:
        async with s.begin():
            user = await s.scalar(select(User).where(User.tg_id == cb.from_user.id))
            if not user:
                return await cb.answer(t(None, "need_start"), show_alert=True)
            user.lang = lang
    await cb.message.delete()
    await cb.message.answer(t(lang, "lang_changed"))
    if not await is_admin(cb.from_user.id):
        miss = await missing_channels(bot, cb.from_user.id)
        if miss:
            return await cb.message.answer(t(lang, "sub_required"), reply_markup=sub_kb(lang, miss))
    await send_menu(cb.message, user)
    await cb.answer()


@router.callback_query(F.data == "sub:check")
async def cb_sub(cb: CallbackQuery, bot: Bot):
    user = await get_user(cb.from_user.id)
    lang = user.lang if user else None
    miss = await missing_channels(bot, cb.from_user.id)
    if miss:
        return await cb.answer(t(lang, "sub_fail"), show_alert=True)
    await cb.message.delete()
    if user and user.lang:
        await send_menu(cb.message, user)
    await cb.answer(t(lang, "sub_ok"))


# ---------------------------------------------------------------- shop
@router.message(F.text.in_(all_t("menu_shop")))
async def shop(msg: Message, user: User, state: FSMContext):
    await state.clear()
    await show_categories(msg, user)


async def show_categories(target: Message, user: User, edit=False):
    async with Session() as s:
        cats = (await s.scalars(select(Category).where(Category.active.is_(True)).order_by(Category.sort))).all()
    b = InlineKeyboardBuilder()
    for c in cats:
        b.button(text=f"{c.emoji} {loc(c, 'name', user.lang)}", callback_data=f"cat:{c.id}")
    b.adjust(2)
    b.row(InlineKeyboardButton(text=t(user.lang, "popular"), callback_data="pop"),
          InlineKeyboardButton(text=t(user.lang, "search_btn"), callback_data="srch"))
    if edit:
        await target.edit_text(t(user.lang, "categories"), reply_markup=b.as_markup())
    else:
        await target.answer(t(user.lang, "categories"), reply_markup=b.as_markup())


@router.callback_query(F.data == "shop")
async def cb_shop(cb: CallbackQuery, user: User):
    await show_categories(cb.message, user, edit=True)
    await cb.answer()


def prod_list(prods, lang, back="shop"):
    b = InlineKeyboardBuilder()
    for p in prods:
        b.button(text=f"{loc(p, 'name', lang)} — {money(p.price, lang)}", callback_data=f"prod:{p.id}")
    b.button(text=t(lang, "back"), callback_data=back)
    b.adjust(1)
    return b.as_markup()


@router.callback_query(F.data == "pop")
async def cb_pop(cb: CallbackQuery, user: User):
    async with Session() as s:
        prods = (await s.scalars(select(Product).where(Product.active.is_(True), Product.stock != 0)
                                 .order_by(Product.sold_count.desc(), Product.id.desc()).limit(8))).all()
    if not prods:
        return await cb.answer(t(user.lang, "no_products"), show_alert=True)
    await cb.message.edit_text(t(user.lang, "popular"), reply_markup=prod_list(prods, user.lang))
    await cb.answer()


@router.callback_query(F.data == "srch")
async def cb_srch(cb: CallbackQuery, user: User, state: FSMContext):
    await state.set_state(Shop.search)
    await cb.message.answer(t(user.lang, "search_enter"))
    await cb.answer()


@router.message(Shop.search, ~F.text.startswith("/"))
async def got_search(msg: Message, user: User, state: FSMContext):
    q = (msg.text or "").strip()[:40]
    await state.clear()
    if len(q) < 2:
        return await msg.answer(t(user.lang, "search_none"))
    like = f"%{q}%"
    async with Session() as s:
        prods = (await s.scalars(select(Product).where(
            Product.active.is_(True), or_(Product.name_uz.ilike(like), Product.name_ru.ilike(like), Product.name_en.ilike(like))
        ).limit(10))).all()
    if not prods:
        return await msg.answer(t(user.lang, "search_none"))
    await msg.answer(t(user.lang, "search_res"), reply_markup=prod_list(prods, user.lang))


@router.callback_query(F.data.startswith("cat:"))
async def cb_cat(cb: CallbackQuery, user: User):
    cid = int(cb.data.split(":")[1])
    async with Session() as s:
        cat = await s.get(Category, cid)
        prods = (await s.scalars(select(Product).where(Product.category_id == cid, Product.active.is_(True))
                                 .order_by(Product.price).limit(40))).all()
    if not prods:
        b = InlineKeyboardBuilder()
        b.button(text=t(user.lang, "back"), callback_data="shop")
        await cb.message.edit_text(t(user.lang, "no_products"), reply_markup=b.as_markup())
        return await cb.answer()
    b = InlineKeyboardBuilder()
    for p in prods:
        b.button(text=f"{loc(p, 'name', user.lang)} — {money(p.price, user.lang)}", callback_data=f"prod:{p.id}")
    b.button(text=t(user.lang, "back"), callback_data="shop")
    b.adjust(1)
    await cb.message.edit_text(t(user.lang, "products_in", cat=e(loc(cat, "name", user.lang))), reply_markup=b.as_markup())
    await cb.answer()


@router.callback_query(F.data.startswith("prod:"))
async def cb_prod(cb: CallbackQuery, user: User):
    pid = int(cb.data.split(":")[1])
    async with Session() as s:
        p = await s.get(Product, pid)
    if not p or not p.active:
        return await cb.answer(t(user.lang, "err_unavail"), show_alert=True)
    if p.stock == 0:
        stock = t(user.lang, "out_stock")
    elif p.stock < 0:
        stock = t(user.lang, "in_stock")
    else:
        stock = t(user.lang, "left", n=p.stock)
    rat = (await get_ratings()).get(p.id)
    if rat:
        stock += f" · ⭐ {rat[0]} ({rat[1]})"
    is_fav = p.id in await favorite_ids(user.id)
    text = t(user.lang, "product_card", name=e(loc(p, "name", user.lang)), desc=e(loc(p, "desc", user.lang)),
             price=money(p.price, user.lang), stock=stock)
    b = InlineKeyboardBuilder()
    if p.stock != 0:
        b.button(text=t(user.lang, "buy"), callback_data=f"buy:{p.id}")
    b.button(text=t(user.lang, "fav_del" if is_fav else "fav_add"), callback_data=f"fav:{p.id}")
    b.button(text=t(user.lang, "back"), callback_data=f"cat:{p.category_id}")
    b.adjust(1)
    await cb.message.edit_text(text, reply_markup=b.as_markup())
    await cb.answer()


@router.callback_query(F.data.startswith("buy:"))
async def cb_buy(cb: CallbackQuery, user: User, state: FSMContext):
    pid = int(cb.data.split(":")[1])
    async with Session() as s:
        p = await s.get(Product, pid)
    if not p or not p.active or p.stock == 0:
        return await cb.answer(t(user.lang, "err_unavail"), show_alert=True)
    await state.clear()
    await state.update_data(pid=pid, token=secrets.token_hex(6))
    await cb.answer()
    if p.max_qty > p.min_qty:
        await state.set_state(Buy.qty)
        return await cb.message.answer(t(user.lang, "enter_qty", min=p.min_qty, max=p.max_qty))
    await state.update_data(qty=p.min_qty)
    await after_qty(cb.message, user, state, p)


@router.message(Buy.qty, ~F.text.startswith("/"))
async def got_qty(msg: Message, user: User, state: FSMContext):
    d = await state.get_data()
    async with Session() as s:
        p = await s.get(Product, d.get("pid"))
    if not p:
        await state.clear()
        return await msg.answer(t(user.lang, "err_session"))
    txt = (msg.text or "").strip()
    if not txt.isdigit() or not (p.min_qty <= int(txt) <= p.max_qty):
        return await msg.answer(t(user.lang, "bad_qty", min=p.min_qty, max=p.max_qty))
    await state.update_data(qty=int(txt))
    await after_qty(msg, user, state, p)


async def after_qty(target: Message, user: User, state: FSMContext, p: Product):
    if p.requires_game_id:
        await state.set_state(Buy.gameid)
        return await target.answer(t(user.lang, "enter_id", game=GAMES.get(p.game, "")))
    await state.set_state(None)
    await show_summary(target, user, state, p)


@router.message(Buy.gameid, ~F.text.startswith("/"))
async def got_gameid(msg: Message, user: User, state: FSMContext):
    d = await state.get_data()
    async with Session() as s:
        p = await s.get(Product, d.get("pid"))
    if not p:
        await state.clear()
        return await msg.answer(t(user.lang, "err_session"))
    gid = (msg.text or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_\-]{3,32}", gid):
        return await msg.answer(t(user.lang, "bad_id"))
    wait = await msg.answer(t(user.lang, "checking"))
    res = await check_nickname(p.game, gid)
    await wait.delete()
    b = InlineKeyboardBuilder()
    if res["status"] == "ok":
        await state.update_data(game_id=gid, nickname=res["nickname"], verified=True)
        info = f"Nickname: <b>{e(res['nickname'])}</b>"
        if p.game == "roblox":
            info = f"Username: <b>{e(res['nickname'])}</b>\nDisplay Name: <b>{e(res['display'])}</b>"
        b.button(text=t(user.lang, "yes"), callback_data="nick:yes")
        b.button(text=t(user.lang, "retry"), callback_data="nick:retry")
        return await msg.answer(t(user.lang, "nick_ok", info=info), reply_markup=b.as_markup())
    if res["status"] == "invalid":
        return await msg.answer(t(user.lang, "nick_invalid"))
    await state.update_data(game_id=gid, nickname=None, verified=False)
    b.button(text=t(user.lang, "skip"), callback_data="nick:yes")
    b.button(text=t(user.lang, "retry"), callback_data="nick:retry")
    b.adjust(1)
    await msg.answer(t(user.lang, "nick_unavail"), reply_markup=b.as_markup())


@router.callback_query(F.data.startswith("nick:"))
async def cb_nick(cb: CallbackQuery, user: User, state: FSMContext):
    d = await state.get_data()
    if not d.get("pid") or not d.get("game_id"):
        return await cb.answer(t(user.lang, "err_session"), show_alert=True)
    async with Session() as s:
        p = await s.get(Product, d["pid"])
    await cb.answer()
    if cb.data == "nick:retry":
        await state.set_state(Buy.gameid)
        return await cb.message.answer(t(user.lang, "enter_id", game=GAMES.get(p.game, "")))
    await state.set_state(None)
    await show_summary(cb.message, user, state, p)


async def show_summary(target: Message, user: User, state: FSMContext, p: Product):
    d = await state.get_data()
    qty = d.get("qty", 1)
    base = p.price * qty
    disc = 0
    if d.get("promo"):
        async with Session() as s:
            _, disc, err = await check_promo(s, user.id, d["promo"], base)
        if err:
            disc = 0
            await state.update_data(promo=None)
    game = ""
    if d.get("game_id"):
        game = f"🆔 ID: <code>{e(d['game_id'])}</code>" + (f" ({e(d['nickname'])})" if d.get("nickname") else " ⚠️") + "\n"
    if disc:
        game += f"🎟 {e(d['promo'])}: −{money(disc, user.lang)}\n"
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=t(user.lang, "confirm"), callback_data=f"ok:{d['token']}", style="success"),
         InlineKeyboardButton(text=t(user.lang, "cancel"), callback_data="abort", style="danger")],
        [InlineKeyboardButton(text=t(user.lang, "promo_btn"), callback_data="promo")],
    ])
    await target.answer(t(user.lang, "summary", name=e(loc(p, "name", user.lang)), qty=qty,
                          total=money(base - disc, user.lang), game=game), reply_markup=kb)


@router.callback_query(F.data == "promo")
async def cb_promo(cb: CallbackQuery, user: User, state: FSMContext):
    d = await state.get_data()
    if not d.get("pid"):
        return await cb.answer(t(user.lang, "err_session"), show_alert=True)
    await state.set_state(Buy.promo)
    await cb.message.answer(t(user.lang, "promo_enter"))
    await cb.answer()


@router.message(Buy.promo, ~F.text.startswith("/"))
async def got_promo(msg: Message, user: User, state: FSMContext):
    d = await state.get_data()
    async with Session() as s:
        p = await s.get(Product, d.get("pid"))
        if not p:
            await state.clear()
            return await msg.answer(t(user.lang, "err_session"))
        _, disc, err = await check_promo(s, user.id, msg.text or "", p.price * d.get("qty", 1))
    if err == "promo_balance":
        async with Session() as s2:
            amount, err2 = await redeem_promo(s2, user.id, msg.text or "")
        if err2:
            return await msg.answer(t(user.lang, err2))
        await msg.answer(t(user.lang, "promo_redeemed", amount=money(amount, user.lang)))
        await channels.check_promo_exhausted(msg.text)
        await state.set_state(None)
        return await show_summary(msg, user, state, p)
    if err:
        return await msg.answer(t(user.lang, err))
    await state.update_data(promo=(msg.text or "").strip().upper())
    await state.set_state(None)
    await show_summary(msg, user, state, p)


@router.callback_query(F.data == "abort")
async def cb_abort(cb: CallbackQuery, user: User, state: FSMContext):
    await state.clear()
    await cb.message.edit_reply_markup(reply_markup=None)
    await cb.message.answer(t(user.lang, "aborted"))
    await cb.answer()


@router.callback_query(F.data.startswith("ok:"))
async def cb_confirm(cb: CallbackQuery, user: User, state: FSMContext, bot: Bot):
    d = await state.get_data()
    token = cb.data.split(":")[1]
    if not d.get("pid") or d.get("token") != token:
        return await cb.answer(t(user.lang, "err_session"), show_alert=True)
    await state.clear()  # ikkinchi bosishni to'sadi
    await cb.message.edit_reply_markup(reply_markup=None)
    async with Session() as s:
        order, err = await create_order(s, user.id, d["pid"], d.get("qty", 1), d.get("game_id"), d.get("nickname"),
                                        bool(d.get("verified")), f"{user.tg_id}:{token}", promo_code=d.get("promo"))
    if err:
        await cb.message.answer(t(user.lang, err))
        return await cb.answer()
    await cb.message.answer(t(user.lang, "order_created", pid=order.public_id, status=status_text(user.lang, order.status)))
    await cb.answer()
    await notify_admins_new_order(bot, order, user)
    await channels.on_order_created(order)


# ---------------------------------------------------------------- admin notifications / channel
def admin_order_kb(pid: str, status: str) -> InlineKeyboardMarkup | None:
    row = []
    if status == "pending":
        row.append(InlineKeyboardButton(text="🔄 Jarayonga", callback_data=f"adm:processing:{pid}", style="primary"))
    if status in ("pending", "processing"):
        row.append(InlineKeyboardButton(text="✅ Bajarildi", callback_data=f"adm:done:{pid}", style="success"))
        row.append(InlineKeyboardButton(text="❌ Bekor", callback_data=f"adm:cancelled:{pid}", style="danger"))
    return InlineKeyboardMarkup(inline_keyboard=[row]) if row else None


def admin_order_text(o: Order, user: User | None = None) -> str:
    who = f"{e(user.first_name)} (@{e(user.username)}) <code>{user.tg_id}</code>" if user else str(o.user_id)
    gid = ""
    if o.game_id:
        gid = f"\n🆔 Game ID: <code>{e(o.game_id)}</code>\n👤 Nickname: {e(o.nickname) if o.nickname else '—'} " + (
            "✅" if o.nick_verified else "⚠️ tekshirilmagan")
    return (f"🧾 <b>Buyurtma <code>{o.public_id}</code></b>\n👤 {who}\n📦 {e(o.product_name)} × {o.qty}\n"
            f"💰 {money(o.total)}{gid}\n📌 {t('uz', 'st_' + o.status)}\n🕒 {o.created_at:%Y-%m-%d %H:%M}")


async def admin_ids() -> list[int]:
    async with Session() as s:
        ids = set(config.ADMIN_IDS) | set((await s.scalars(select(Admin.tg_id))).all())
    return list(ids)


async def notify_admins_new_order(bot: Bot, o: Order, user: User):
    for tg in await admin_ids():
        try:
            await bot.send_message(tg, "🆕 " + admin_order_text(o, user), reply_markup=admin_order_kb(o.public_id, o.status))
        except Exception as ex:
            log.warning("Adminga yuborib bo'lmadi %s: %s", tg, ex)


async def get_user_by_id(uid: int):
    async with Session() as s:
        return await s.get(User, uid)


async def notify_user_status(bot: Bot, o: Order, send: bool = True):
    async with Session() as s:
        u = await s.get(User, o.user_id)
    if not send:
        return u
    try:
        await bot.send_message(u.tg_id, t(u.lang, "status_changed", pid=o.public_id, status=status_text(u.lang, o.status)))
    except Exception:
        pass
    return u


RC = {"uz": ("ELEKTRON CHEK", "Mahsulot", "Narx", "Chegirma", "Bonusdan", "To‘langan", "Cashback", "Sana", "Holat"),
      "ru": ("ЭЛЕКТРОННЫЙ ЧЕК", "Товар", "Цена", "Скидка", "Из бонусов", "Оплачено", "Кэшбэк", "Дата", "Статус"),
      "en": ("E-RECEIPT", "Product", "Price", "Discount", "From bonus", "Paid", "Cashback", "Date", "Status")}


def receipt_text(o: Order, lang: str | None) -> str:
    L = RC.get(lang or "uz", RC["uz"])
    lines = [f"🧾 <b>ISMOIL SHOP — {L[0]}</b>", "━━━━━━━━━━━━", f"№ <code>{o.public_id}</code>",
             f"📅 {L[7]}: {o.created_at:%d.%m.%Y %H:%M}", f"📦 {L[1]}: {e(o.product_name)} × {o.qty}"]
    if o.game_id:
        lines.append(f"🆔 ID: <code>{e(o.game_id)}</code>" + (f" ({e(o.nickname)})" if o.nickname else ""))
    lines.append(f"💵 {L[2]}: {money(o.unit_price * o.qty, lang or 'uz')}")
    if o.discount:
        lines.append(f"🎟 {L[3]}: −{money(o.discount, lang or 'uz')}" + (f" ({e(o.promo_code)})" if o.promo_code else ""))
    if o.bonus_used:
        lines.append(f"🎁 {L[4]}: {money(o.bonus_used, lang or 'uz')}")
    lines.append(f"💰 <b>{L[5]}: {money(o.total, lang or 'uz')}</b>")
    if o.cashback:
        lines.append(f"💎 {L[6]}: +{money(o.cashback, lang or 'uz')}")
    lines.append(f"✅ {L[8]}: {t(lang, 'st_done')}")
    return "\n".join(lines)


async def apply_status(bot: Bot, pid: str, status: str):
    """Holatni o'zgartiradi: foydalanuvchi, kanal, bildirishnoma; 'done' bo'lsa chek + baho so'rovi + referal xabari."""
    async with Session() as s:
        o, err = await change_status(s, pid, status)
    if err:
        return o, err
    u = await notify_user_status(bot, o, send=status != "done")
    if o.status == "done":
        await channels.on_order_done(o)
    await add_notification(o.user_id, "order", t(u.lang, "status_changed", pid=o.public_id, status=status_text(u.lang, o.status)))
    if o.status == "done":
        try:
            rk = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=f"{n}⭐", callback_data=f"rate:{o.public_id}:{n}") for n in range(1, 6)]])
            await bot.send_message(u.tg_id, receipt_text(o, u.lang) + "\n\n" + t(u.lang, "rate_ask"), reply_markup=rk)
        except Exception:
            pass
        if o.cashback:
            await add_notification(o.user_id, "cashback", f"💎 Cashback +{money(o.cashback, u.lang)}")
    rn = getattr(o, "_ref_notify", None)
    if rn:
        r = await get_user(rn[0])
        try:
            await bot.send_message(rn[0], t(r.lang if r else None, "ref_bonus_got", amount=money(rn[1], r.lang if r else "uz")))
        except Exception:
            pass
        if r:
            await add_notification(r.id, "referral", t(r.lang, "ref_bonus_got", amount=money(rn[1], r.lang)))
    return o, None


@router.callback_query(F.data.startswith("adm:"))
async def cb_admin_order(cb: CallbackQuery, bot: Bot):
    if not await is_admin(cb.from_user.id):
        return await cb.answer("⛔", show_alert=True)
    _, st, pid = cb.data.split(":")
    o, err = await apply_status(bot, pid, st)
    if err:
        return await cb.answer("❌ " + t("uz", err), show_alert=True)
    u = await get_user_by_id(o.user_id)
    try:
        await cb.message.edit_text(admin_order_text(o, u), reply_markup=admin_order_kb(o.public_id, o.status))
    except Exception:
        pass
    await cb.answer("OK")


# ---------------------------------------------------------------- orders
@router.message(F.text.in_(all_t("menu_orders")))
async def my_orders(msg: Message, user: User):
    async with Session() as s:
        orders = (await s.scalars(select(Order).where(Order.user_id == user.id).order_by(Order.id.desc()).limit(10))).all()
    if not orders:
        return await msg.answer(t(user.lang, "orders_empty"))
    b = InlineKeyboardBuilder()
    for o in orders:
        b.button(text=f"{o.public_id} · {status_text(user.lang, o.status)}", callback_data=f"ord:{o.public_id}")
    b.adjust(1)
    await msg.answer(t(user.lang, "orders_title"), reply_markup=b.as_markup())


def order_view(user: User, o: Order):
    game = f"ID: <code>{e(o.game_id)}</code>" + (f" ({e(o.nickname)})" if o.nickname else "") + "\n" if o.game_id else ""
    text = t(user.lang, "order_detail", pid=o.public_id, name=e(o.product_name), qty=o.qty, total=money(o.total, user.lang),
             game=game, status=status_text(user.lang, o.status), date=f"{o.created_at:%Y-%m-%d %H:%M}")
    kb = None
    if o.status == "pending":
        kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=t(user.lang, "cancel_order"), callback_data=f"cx:{o.public_id}")]])
    return text, kb


@router.callback_query(F.data.startswith("ord:"))
async def cb_order(cb: CallbackQuery, user: User):
    async with Session() as s:
        o = await s.scalar(select(Order).where(Order.public_id == cb.data.split(":")[1], Order.user_id == user.id))
    if not o:
        return await cb.answer(t(user.lang, "order_not_found"), show_alert=True)
    text, kb = order_view(user, o)
    await cb.message.answer(text, reply_markup=kb)
    await cb.answer()


@router.callback_query(F.data.startswith("cx:"))
async def cb_cancel(cb: CallbackQuery, user: User, bot: Bot):
    async with Session() as s:
        o, err = await change_status(s, cb.data.split(":")[1], "cancelled", by_user_id=user.id)
    if err:
        return await cb.answer(t(user.lang, err), show_alert=True)
    await cb.message.edit_reply_markup(reply_markup=None)
    await cb.message.answer(t(user.lang, "order_cancelled"))
    for tg in await admin_ids():
        try:
            await bot.send_message(tg, f"❌ Foydalanuvchi buyurtmani bekor qildi: <code>{o.public_id}</code>")
        except Exception:
            pass
    await cb.answer()


@router.message(Command("order"))
async def cmd_order(msg: Message, command: CommandObject, user: User):
    pid = (command.args or "").strip().upper()
    if not pid:
        return await msg.answer(t(user.lang, "orders_title"))
    admin = await is_admin(msg.from_user.id)
    async with Session() as s:
        q = select(Order).where(Order.public_id == pid)
        if not admin:
            q = q.where(Order.user_id == user.id)
        o = await s.scalar(q)
        owner = await s.get(User, o.user_id) if o else None
    if not o:
        return await msg.answer(t(user.lang, "order_not_found"))
    if admin:
        return await msg.answer(admin_order_text(o, owner), reply_markup=admin_order_kb(o.public_id, o.status))
    text, kb = order_view(user, o)
    await msg.answer(text, reply_markup=kb)


# ---------------------------------------------------------------- wallet
@router.message(F.text.in_(all_t("menu_wallet")))
async def wallet(msg: Message, user: User, state: FSMContext):
    await state.clear()
    fresh = await get_user(user.tg_id)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=t(user.lang, "topup"), callback_data="topup", style="success")],
        [InlineKeyboardButton(text=t(user.lang, "wallet_promo"), callback_data="wprm", style="primary")],
        [InlineKeyboardButton(text=t(user.lang, "history"), callback_data="hist")],
    ])
    text = t(user.lang, "wallet", bal=money(fresh.balance, user.lang), bonus=money(fresh.bonus_balance, user.lang))
    pct = await cashback_pct()
    if pct:
        text += f"\n💎 Cashback: <b>{pct}%</b>"
    await msg.answer(text, reply_markup=kb)


@router.callback_query(F.data == "hist")
async def cb_hist(cb: CallbackQuery, user: User):
    async with Session() as s:
        rows = (await s.scalars(select(Transaction).where(Transaction.user_id == user.id).order_by(Transaction.id.desc()).limit(15))).all()
    if not rows:
        return await cb.answer(t(user.lang, "history_empty"), show_alert=True)
    lines = [f"{r.created_at:%d.%m %H:%M} · {r.type} · {'+' if r.amount > 0 else ''}{money(r.amount, user.lang)}" for r in rows]
    await cb.message.answer(t(user.lang, "history_title") + "\n".join(lines))
    await cb.answer()


def fmt_card(c: dict) -> str:
    n = "".join(ch for ch in c["number"] if ch.isdigit())
    num = " ".join(n[i:i + 4] for i in range(0, len(n), 4)) or c["number"]
    return f"<code>{e(num)}</code>\n{e(c['holder'])}" + (f" · {e(c['bank'])}" if c.get("bank") else "")


@router.callback_query(F.data == "topup")
async def cb_topup(cb: CallbackQuery, user: User, state: FSMContext):
    if not await list_cards():
        return await cb.answer(t(user.lang, "topup_no_card"), show_alert=True)
    await state.clear()
    await state.set_state(Topup.amount)
    await cb.message.answer(t(user.lang, "topup_enter", min=await min_topup()))
    await cb.answer()


@router.message(Topup.amount, ~F.text.startswith("/"))
async def topup_amount(msg: Message, user: User, state: FSMContext):
    txt = re.sub(r"[\s,]", "", msg.text or "")
    mn = await min_topup()
    if not txt.isdigit() or int(txt) < mn or int(txt) > 100_000_000:
        return await msg.answer(t(user.lang, "topup_bad", min=mn))
    cards = await list_cards()
    await state.update_data(amount=int(txt))
    await state.set_state(Topup.receipt)
    await msg.answer(t(user.lang, "topup_card", amount=money(int(txt), user.lang), card="\n\n".join(fmt_card(c) for c in cards)))


@router.callback_query(F.data == "wprm")
async def cb_wprm(cb: CallbackQuery, user: User, state: FSMContext):
    await state.clear()
    await state.set_state(Wallet.promo)
    await cb.message.answer(t(user.lang, "wallet_promo_enter"))
    await cb.answer()


@router.message(Wallet.promo, ~F.text.startswith("/"))
async def got_wallet_promo(msg: Message, user: User, state: FSMContext):
    async with Session() as s:
        amount, err = await redeem_promo(s, user.id, msg.text or "")
    if err:
        return await msg.answer(t(user.lang, err))
    await state.clear()
    await channels.check_promo_exhausted(msg.text)
    await add_notification(user.id, "promo", t(user.lang, "promo_redeemed", amount=money(amount, user.lang)))
    await msg.answer(t(user.lang, "promo_redeemed", amount=money(amount, user.lang)))


@router.message(Topup.receipt, ~F.text.startswith("/"))
async def topup_receipt(msg: Message, user: User, state: FSMContext, bot: Bot):
    if not msg.photo:
        return await msg.answer(t(user.lang, "topup_need_photo"))
    d = await state.get_data()
    await state.clear()
    file_id = msg.photo[-1].file_id
    async with Session() as s:
        async with s.begin():
            pay = Payment(user_id=user.id, method="card", amount=d["amount"], receipt_file_id=file_id)
            s.add(pay)
            await s.flush()
            pid = pay.id
    await msg.answer(t(user.lang, "topup_sent"))
    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ Tasdiqlash", callback_data=f"pay:ok:{pid}"),
        InlineKeyboardButton(text="❌ Rad etish", callback_data=f"pay:no:{pid}"),
    ]])
    cap = f"💳 To‘lov #{pid}\n👤 {e(user.first_name)} (@{e(user.username)}) <code>{user.tg_id}</code>\n💰 {money(d['amount'])}"
    for tg in await admin_ids():
        try:
            await bot.send_photo(tg, file_id, caption=cap, reply_markup=kb)
        except Exception as ex:
            log.warning("Chekni adminga yuborib bo'lmadi %s: %s", tg, ex)


@router.callback_query(F.data.startswith("pay:"))
async def cb_pay(cb: CallbackQuery, bot: Bot):
    if not await is_admin(cb.from_user.id):
        return await cb.answer("⛔", show_alert=True)
    _, act, pid = cb.data.split(":")
    async with Session() as s:
        res = await resolve_payment(s, int(pid), act == "ok", cb.from_user.id)
    if not res:
        await cb.message.edit_reply_markup(reply_markup=None)
        return await cb.answer("Allaqachon qayta ishlangan", show_alert=True)
    tg, amount = res
    u = await get_user(tg)
    key = "topup_approved" if act == "ok" else "topup_rejected"
    await add_notification(u.id, "payment", t(u.lang, key, amount=money(amount, u.lang)))
    try:
        await bot.send_message(tg, t(u.lang, key, amount=money(amount, u.lang)))
    except Exception:
        pass
    mark = "✅ Tasdiqlandi" if act == "ok" else "❌ Rad etildi"
    await cb.message.edit_caption(caption=(cb.message.html_text or "") + f"\n\n{mark}", reply_markup=None)
    await cb.answer("OK")


# ---------------------------------------------------------------- profile / help
@router.message(F.text.in_(all_t("menu_profile")))
async def profile(msg: Message, user: User, bot: Bot):
    global _bot_username
    if not _bot_username:
        _bot_username = (await bot.get_me()).username
    fresh = await get_user(user.tg_id)
    async with Session() as s:
        refs = await s.scalar(select(func.count(Referral.id)).where(Referral.referrer_tg_id == user.tg_id))
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=t(user.lang, "change_lang"), callback_data="chlang")],
                                               [InlineKeyboardButton(text=t(user.lang, "notif_btn"), callback_data="notif")]])
    await msg.answer(t(user.lang, "profile", name=e(user.first_name), username=("@" + e(user.username)) if user.username else "—",
                       tg=user.tg_id, bal=money(fresh.balance, user.lang), bonus=money(fresh.bonus_balance, user.lang), refs=refs or 0,
                       link=f"https://t.me/{_bot_username}?start=ref{user.tg_id}"), reply_markup=kb)


@router.callback_query(F.data == "chlang")
async def cb_chlang(cb: CallbackQuery):
    await cb.message.answer(t(None, "choose_lang"), reply_markup=lang_kb())
    await cb.answer()


@router.message(F.text.in_(all_t("menu_help")))
async def help_(msg: Message, user: User):
    await send_help(msg, user)


async def bot_username(bot: Bot) -> str:
    global _bot_username
    if not _bot_username:
        _bot_username = (await bot.get_me()).username
    return _bot_username


@router.message(F.text.in_(all_t("menu_ref")))
async def referral(msg: Message, user: User, bot: Bot):
    link = f"https://t.me/{await bot_username(bot)}?start=ref{user.tg_id}"
    async with Session() as s:
        refs = await s.scalar(select(func.count(Referral.id)).where(Referral.referrer_tg_id == user.tg_id))
        earned = await s.scalar(select(func.coalesce(func.sum(Referral.bonus_paid), 0)).where(Referral.referrer_tg_id == user.tg_id))
    share = f"https://t.me/share/url?url={quote(link)}&text={quote(t(user.lang, 'ref_share_text'))}"
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=t(user.lang, "ref_share"), url=share)]])
    await msg.answer(t(user.lang, "ref_text", bonus=money(await ref_bonus(), user.lang), refs=refs or 0,
                       earned=money(earned or 0, user.lang), link=link), reply_markup=kb)


@router.message(F.text.in_(all_t("menu_app")))
async def open_app(msg: Message, user: User):
    if not config.WEBAPP_URL:
        return await msg.answer("⚠️ Mini App manzili sozlanmagan.")
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
        text=t(user.lang, "open_app"), web_app=WebAppInfo(url=config.WEBAPP_URL + "/"))]])
    await msg.answer("✨ <b>ISMOIL SHOP</b> Mini App", reply_markup=kb)


# ---------------------------------------------------------------- sevimlilar / reyting / baho / bildirishnoma / promo
@router.message(F.text.in_(all_t("menu_fav")))
async def favorites(msg: Message, user: User):
    ids = await favorite_ids(user.id)
    async with Session() as s:
        prods = (await s.scalars(select(Product).where(Product.id.in_(ids), Product.active.is_(True)))).all() if ids else []
    if not prods:
        return await msg.answer(t(user.lang, "fav_empty"))
    await msg.answer(t(user.lang, "fav_title"), reply_markup=prod_list(prods, user.lang))


@router.callback_query(F.data.startswith("fav:"))
async def cb_fav(cb: CallbackQuery, user: User):
    on = await toggle_favorite(user.id, int(cb.data.split(":")[1]))
    await cb.answer(t(user.lang, "fav_added" if on else "fav_removed"))
    try:
        rows = [[InlineKeyboardButton(text=t(user.lang, "fav_del" if on else "fav_add"), callback_data=b.callback_data)
                 if b.callback_data == cb.data else b for b in row] for row in cb.message.reply_markup.inline_keyboard]
        await cb.message.edit_reply_markup(reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    except Exception:
        pass


async def top_screen(lang: str, period: str):
    rows = await get_leaderboard(period)
    medals = ["🥇", "🥈", "🥉"]
    lines = [f"{medals[i] if i < 3 else str(i + 1) + '.'} {e(r['name'])} — {money(r['total'], lang)} ({r['orders']})" for i, r in enumerate(rows)]
    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text=("✅ " if period == p else "") + t(lang, f"top_{p}"), callback_data=f"top:{p}") for p in ("week", "month", "all")]])
    return t(lang, "top_title") + "\n\n" + ("\n".join(lines) or t(lang, "top_empty")), kb


@router.message(F.text.in_(all_t("menu_top")))
async def top_menu(msg: Message, user: User):
    text, kb = await top_screen(user.lang, "week")
    await msg.answer(text, reply_markup=kb)


@router.callback_query(F.data.startswith("top:"))
async def cb_top(cb: CallbackQuery, user: User):
    period = cb.data.split(":")[1]
    text, kb = await top_screen(user.lang, period if period in ("week", "month", "all") else "week")
    try:
        await cb.message.edit_text(text, reply_markup=kb)
    except Exception:
        pass
    await cb.answer()


@router.callback_query(F.data.startswith("rate:"))
async def cb_rate(cb: CallbackQuery, user: User):
    _, pid, n = cb.data.split(":")
    err = await add_review(user.id, pid, int(n))
    if err == "already":
        return await cb.answer(t(user.lang, "rate_already"), show_alert=True)
    if err:
        return await cb.answer("❌", show_alert=True)
    try:
        await cb.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass
    await cb.answer(t(user.lang, "rate_thanks"), show_alert=True)


@router.callback_query(F.data == "notif")
async def cb_notif(cb: CallbackQuery, user: User):
    async with Session() as s:
        rows = (await s.scalars(select(Notification).where(Notification.user_id == user.id).order_by(Notification.id.desc()).limit(10))).all()
    async with Session() as s:
        async with s.begin():
            await s.execute(sa_update(Notification).where(Notification.user_id == user.id).values(is_read=True))
    text = t(user.lang, "notif_empty") if not rows else t(user.lang, "notif_title") + "\n".join(
        f"{'▫️' if n.is_read else '🔹'} {n.text}\n<i>{n.created_at:%d.%m %H:%M}</i>" for n in rows)
    await cb.message.answer(text)
    await cb.answer()


@router.message(Command("promo"))
async def cmd_promo(msg: Message, command: CommandObject, user: User):
    code = (command.args or "").strip()
    if not code:
        return await msg.answer(t(user.lang, "wallet_promo_enter"))
    async with Session() as s:
        amount, err = await redeem_promo(s, user.id, code)
    if err:
        return await msg.answer(t(user.lang, err))
    await channels.check_promo_exhausted(code)
    await add_notification(user.id, "promo", t(user.lang, "promo_redeemed", amount=money(amount, user.lang)))
    await msg.answer(t(user.lang, "promo_redeemed", amount=money(amount, user.lang)))


# ---------------------------------------------------------------- admin commands
async def admin_only(msg: Message) -> bool:
    if not await is_admin(msg.from_user.id):
        return False
    return True


@router.message(Command("adminhelp"))
async def cmd_adminhelp(msg: Message):
    if not await admin_only(msg):
        return
    await msg.answer(
        "🛠 <b>Admin buyruqlari</b>\n\n"
        "/orders — kutilayotgan va jarayondagi buyurtmalar\n"
        "/order ID — buyurtmani topish\n"
        "/addbalance TG_ID SUMMA\n/subbalance TG_ID SUMMA\n"
        "/ban TG_ID · /unban TG_ID\n"
        "/addproduct kategoriya_slug|Nomi|Narx|Zaxira(-1=cheksiz)|Min|Max|Game(yoki -)\n"
        "/setprice ID SUMMA · /setstock ID SON · /delproduct ID (o‘chirish emas, yashiradi)\n"
        "/products — mahsulotlar ro‘yxati\n"
        "/addchannel CHAT_ID|@username|https://t.me/... — majburiy obuna kanali\n"
        "/delchannel CHAT_ID\n"
        "/addadmin TG_ID (faqat owner)")


@router.message(Command("orders"))
async def cmd_orders(msg: Message):
    if not await admin_only(msg):
        return
    async with Session() as s:
        orders = (await s.scalars(select(Order).where(Order.status.in_(["pending", "processing"])).order_by(Order.id).limit(15))).all()
        users = {u.id: u for u in (await s.scalars(select(User).where(User.id.in_([o.user_id for o in orders])))).all()} if orders else {}
    if not orders:
        return await msg.answer("Yangi buyurtma yo‘q.")
    for o in orders:
        await msg.answer(admin_order_text(o, users.get(o.user_id)), reply_markup=admin_order_kb(o.public_id, o.status))


@router.message(Command("addbalance", "subbalance"))
async def cmd_balance(msg: Message, command: CommandObject, bot: Bot):
    if not await admin_only(msg):
        return
    parts = (command.args or "").split()
    if len(parts) != 2 or not parts[0].isdigit() or not parts[1].isdigit() or int(parts[1]) <= 0:
        return await msg.answer("Format: /addbalance TG_ID SUMMA")
    delta = int(parts[1]) * (1 if command.command == "addbalance" else -1)
    async with Session() as s:
        new = await adjust_balance(s, int(parts[0]), delta, "admin_add" if delta > 0 else "admin_sub", ref=f"adm{msg.from_user.id}")
    if new is None:
        return await msg.answer("❌ Foydalanuvchi topilmadi yoki balans yetarli emas.")
    await msg.answer(f"✅ Yangi balans: {money(new)}")
    u = await get_user(int(parts[0]))
    try:
        await bot.send_message(u.tg_id, f"💰 {t(u.lang, 'menu_wallet')}: {'+' if delta > 0 else ''}{money(delta, u.lang)}")
    except Exception:
        pass


@router.message(Command("ban", "unban"))
async def cmd_ban(msg: Message, command: CommandObject):
    if not await admin_only(msg):
        return
    arg = (command.args or "").strip()
    if not arg.isdigit():
        return await msg.answer("Format: /ban TG_ID")
    async with Session() as s:
        async with s.begin():
            u = await s.scalar(select(User).where(User.tg_id == int(arg)))
            if not u:
                return await msg.answer("Topilmadi.")
            u.is_banned = command.command == "ban"
    await msg.answer("✅ Bajarildi.")


@router.message(Command("addproduct"))
async def cmd_addproduct(msg: Message, command: CommandObject):
    if not await admin_only(msg):
        return
    try:
        slug, name, price, stock, mn, mx, game = [x.strip() for x in (command.args or "").split("|")]
        price, stock, mn, mx = int(price), int(stock), int(mn), int(mx)
        assert price > 0 and 1 <= mn <= mx
    except Exception:
        return await msg.answer("Format: /addproduct roblox|800 Robux|95000|-1|1|1|roblox")
    game = None if game in ("-", "") else game
    if game and game not in GAMES:
        return await msg.answer(f"Game: {', '.join(GAMES)} yoki -")
    async with Session() as s:
        async with s.begin():
            cat = await s.scalar(select(Category).where(Category.slug == slug))
            if not cat:
                return await msg.answer("Kategoriya slug topilmadi: " + ", ".join(c.slug for c in (await s.scalars(select(Category))).all()))
            p = Product(category_id=cat.id, name_uz=name, name_ru=name, name_en=name, price=price, stock=stock,
                        min_qty=mn, max_qty=mx, requires_game_id=bool(game), game=game)
            s.add(p)
            await s.flush()
            pid = p.id
    await msg.answer(f"✅ Mahsulot qo‘shildi, ID: {pid}")


@router.message(Command("products"))
async def cmd_products(msg: Message):
    if not await admin_only(msg):
        return
    async with Session() as s:
        ps = (await s.scalars(select(Product).order_by(Product.id).limit(60))).all()
    await msg.answer("\n".join(f"{p.id}. {p.name_uz} — {money(p.price)} · zaxira {p.stock} {'' if p.active else '(yashirin)'}" for p in ps) or "Bo‘sh.")


@router.message(Command("setprice", "setstock", "delproduct"))
async def cmd_product_edit(msg: Message, command: CommandObject):
    if not await admin_only(msg):
        return
    parts = (command.args or "").split()
    need = 1 if command.command == "delproduct" else 2
    if len(parts) != need or not all(x.lstrip("-").isdigit() for x in parts):
        return await msg.answer("Format: /setprice ID SUMMA · /setstock ID SON · /delproduct ID")
    async with Session() as s:
        async with s.begin():
            p = await s.get(Product, int(parts[0]))
            if not p:
                return await msg.answer("Topilmadi.")
            if command.command == "setprice":
                if int(parts[1]) <= 0:
                    return await msg.answer("Narx > 0 bo‘lsin.")
                p.price = int(parts[1])
            elif command.command == "setstock":
                p.stock = int(parts[1])
            else:
                p.active = False
    await msg.answer("✅ Bajarildi.")


@router.message(Command("addchannel"))
async def cmd_addchannel(msg: Message, command: CommandObject):
    if not await admin_only(msg):
        return
    parts = [x.strip() for x in (command.args or "").split("|")]
    if len(parts) != 3:
        return await msg.answer("Format: /addchannel -1001234567890|@kanal|https://t.me/kanal")
    async with Session() as s:
        async with s.begin():
            s.add(Channel(kind="required", chat_id=parts[0], username=parts[1] or None, url=parts[2] or None))
    await msg.answer("✅ Kanal qo‘shildi. Bot kanalda admin bo‘lishi shart, aks holda obuna tekshirilmaydi.")


@router.message(Command("delchannel"))
async def cmd_delchannel(msg: Message, command: CommandObject):
    if not await admin_only(msg):
        return
    async with Session() as s:
        async with s.begin():
            for ch in (await s.scalars(select(Channel).where(Channel.chat_id == (command.args or "").strip()))).all():
                await s.delete(ch)
    await msg.answer("✅ Bajarildi.")


@router.message(Command("addadmin"))
async def cmd_addadmin(msg: Message, command: CommandObject):
    if msg.from_user.id not in config.ADMIN_IDS:
        return
    arg = (command.args or "").strip()
    if not arg.isdigit():
        return await msg.answer("Format: /addadmin TG_ID")
    async with Session() as s:
        async with s.begin():
            if not await s.scalar(select(Admin.id).where(Admin.tg_id == int(arg))):
                s.add(Admin(tg_id=int(arg), role="admin"))
    await msg.answer("✅ Admin qo‘shildi.")


# ---------------------------------------------------------------- factory
def create_bot():
    bot = Bot(config.BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher(storage=MemoryStorage())
    dp.message.outer_middleware(Guard())
    dp.callback_query.outer_middleware(Guard())
    dp.include_router(router)
    from admin import router as admin_router
    from support import router as support_router
    from admin2 import router as admin2_router
    dp.include_router(admin_router)
    dp.include_router(admin2_router)
    dp.include_router(support_router)
    return bot, dp
