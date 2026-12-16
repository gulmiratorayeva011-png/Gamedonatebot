import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from sqlalchemy import text

import os

from fastapi import HTTPException, Response
from fastapi.staticfiles import StaticFiles

import botctx
import config
from database import Session, engine, init_db
from models import Media

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("main")
state = {"bot_task": None}


@asynccontextmanager
async def lifespan(app: FastAPI):
    if config.USING_SQLITE:
        log.warning("DATABASE_URL YO'Q: vaqtinchalik SQLite ishlatilmoqda, deploydan keyin ma'lumotlar YO'QOLADI!")
    await init_db()
    bot = None
    if config.BOT_TOKEN:
        from bot import create_bot
        bot, dp = create_bot()
        await bot.delete_webhook(drop_pending_updates=False)
        botctx.bot = bot
        botctx.username = (await bot.get_me()).username
        await setup_bot(bot)
        task = asyncio.create_task(dp.start_polling(bot, handle_signals=False))
        task.add_done_callback(lambda t: t.cancelled() or (t.exception() and log.error("Bot to'xtadi: %r", t.exception())))
        state["bot_task"] = task
        log.info("Bot polling ishga tushdi")
    else:
        log.error("BOT_TOKEN topilmadi — bot ISHLAMAYDI, faqat API ishlayapti")
    yield
    if state["bot_task"]:
        state["bot_task"].cancel()
    if bot:
        await bot.session.close()
    await engine.dispose()


async def setup_bot(bot):
    """Buyruqlar ro'yxati va Mini App menyu tugmasi (xato bo'lsa ham bot ishlayveradi)."""
    try:
        from aiogram.types import BotCommand, MenuButtonWebApp, WebAppInfo
        await bot.set_my_commands([BotCommand(command="start", description="🏠 Bosh menyu"),
                                   BotCommand(command="order", description="🔎 Buyurtmani ID bo‘yicha topish"),
                                   BotCommand(command="cancel", description="↩️ Bekor qilish")])
        if config.WEBAPP_URL:
            await bot.set_chat_menu_button(menu_button=MenuButtonWebApp(text="✨ Do‘kon", web_app=WebAppInfo(url=config.WEBAPP_URL + "/")))
        else:
            log.warning("WEBAPP_URL aniqlanmadi (Railway'da Generate Domain qiling) — Mini App tugmasi qo'yilmadi")
    except Exception as ex:
        log.warning("Bot sozlamalari (commands/menu) o'rnatilmadi: %s", ex)


app = FastAPI(title="ISMOIL SHOP API", lifespan=lifespan)


@app.get("/health")
async def health():
    async with engine.connect() as c:
        await c.execute(text("SELECT 1"))
    task = state["bot_task"]
    return {"status": "ok", "db": True, "bot_configured": bool(config.BOT_TOKEN),
            "bot_running": bool(task and not task.done())}


from api import router as api_router  # noqa: E402

app.include_router(api_router)
from admin_api import router as admin_api_router  # noqa: E402

app.include_router(admin_api_router)


@app.get("/media/{mid}")
async def media(mid: int):
    async with Session() as s:
        m = await s.get(Media, mid)
    if not m:
        raise HTTPException(404)
    return Response(m.data, media_type=m.mime, headers={"Cache-Control": "public, max-age=86400", "X-Content-Type-Options": "nosniff"})


@app.get("/")
async def root():
    return {"service": "ISMOIL SHOP", "miniapp": "/app/", "admin": "/app/admin.html", "health": "/health"}


app.mount("/app", StaticFiles(directory=os.path.join(os.path.dirname(os.path.abspath(__file__)), "webapp"), html=True), name="app")
