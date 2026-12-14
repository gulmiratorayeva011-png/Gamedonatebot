import logging
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from config import ADMIN_IDS, DATABASE_URL, DB_SSL
from models import Admin, Base, Category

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
]

MIGRATIONS = [
    "ALTER TABLE orders ADD COLUMN IF NOT EXISTS bonus_used BIGINT DEFAULT 0",
    "ALTER TABLE orders ADD COLUMN IF NOT EXISTS promo_code VARCHAR(32)",
    "ALTER TABLE categories ADD COLUMN IF NOT EXISTS image_url VARCHAR(256)",
    "ALTER TABLE promocodes ADD COLUMN IF NOT EXISTS kind VARCHAR(10) DEFAULT 'discount'",
    "ALTER TABLE promo_uses ALTER COLUMN order_id DROP NOT NULL",
]


async def init_db():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        if engine.dialect.name == "postgresql":
            for ddl in MIGRATIONS:
                await conn.execute(text(ddl))
    async with Session() as s:
        async with s.begin():
            have = {c.slug for c in (await s.scalars(select(Category))).all()}
            for i, (slug, emoji, uz, ru, en) in enumerate(CATEGORIES):
                if slug not in have:
                    s.add(Category(slug=slug, emoji=emoji, name_uz=uz, name_ru=ru, name_en=en, sort=i))
            # "Boshqa xizmatlar" kategoriyasi olib tashlandi
            await s.execute(update(Category).where(Category.slug == "other").values(active=False))
            have_admins = {a.tg_id for a in (await s.scalars(select(Admin))).all()}
            for tg in ADMIN_IDS:
                if tg not in have_admins:
                    s.add(Admin(tg_id=tg, role="owner"))
    log.info("DB tayyor")
