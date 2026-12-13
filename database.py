import logging
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from config import DATABASE_URL, DB_SSL, ADMIN_IDS
from models import Base, Category, Admin

log = logging.getLogger("db")
engine = create_async_engine(DATABASE_URL, pool_pre_ping=True, connect_args={"ssl": True} if DB_SSL else {})
Session = async_sessionmaker(engine, expire_on_commit=False)

CATEGORIES = [
    ("roblox", "🧱", "Roblox", "Roblox", "Roblox"),
    ("pubg", "🔫", "PUBG Mobile", "PUBG Mobile", "PUBG Mobile"),
    ("stars", "⭐", "Telegram Stars", "Telegram Stars", "Telegram Stars"),
    ("premium", "💎", "Telegram Premium", "Telegram Premium", "Telegram Premium"),
    ("gifts", "🎁", "Telegram Gifts", "Telegram Gifts", "Telegram Gifts"),
    ("standoff2", "🎯", "Standoff 2", "Standoff 2", "Standoff 2"),
    ("freefire", "🔥", "Free Fire", "Free Fire", "Free Fire"),
    ("brawl", "🥊", "Brawl Stars", "Brawl Stars", "Brawl Stars"),
    ("steam", "🎮", "Steam", "Steam", "Steam"),
    ("other", "🛠", "Boshqa xizmatlar", "Другие услуги", "Other services"),
]


async def init_db():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with Session() as s:
        async with s.begin():
            have = {c.slug for c in (await s.scalars(select(Category))).all()}
            for i, (slug, emoji, uz, ru, en) in enumerate(CATEGORIES):
                if slug not in have:
                    s.add(Category(slug=slug, emoji=emoji, name_uz=uz, name_ru=ru, name_en=en, sort=i))
            have_admins = {a.tg_id for a in (await s.scalars(select(Admin))).all()}
            for tg in ADMIN_IDS:
                if tg not in have_admins:
                    s.add(Admin(tg_id=tg, role="owner"))
    log.info("DB tayyor")
