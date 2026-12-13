import os
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from dotenv import load_dotenv

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
ADMIN_IDS = [int(x) for x in os.getenv("ADMIN_ID", "").replace(" ", "").split(",") if x.strip().lstrip("-").isdigit()]
WEBAPP_URL = os.getenv("WEBAPP_URL", "").strip()
ORDERS_CHANNEL_ID = os.getenv("ORDERS_CHANNEL_ID", "").strip()
SUPPORT_USERNAME = os.getenv("SUPPORT_USERNAME", "").strip()
CARD_NUMBER = os.getenv("CARD_NUMBER", "").strip()
CARD_HOLDER = os.getenv("CARD_HOLDER", "").strip()
MIN_TOPUP = int(os.getenv("MIN_TOPUP", "1000") or 1000)


DB_SSL = False
USING_SQLITE = False


def _db_url() -> str:
    global DB_SSL, USING_SQLITE
    url = os.getenv("DATABASE_URL", "").strip()
    if not url:
        USING_SQLITE = True
        return "sqlite+aiosqlite:///./local.db"  # faqat lokal sinov uchun
    if url.startswith("postgres://"):
        url = url.replace("postgres://", "postgresql+asyncpg://", 1)
    elif url.startswith("postgresql://"):
        url = url.replace("postgresql://", "postgresql+asyncpg://", 1)
    # asyncpg 'sslmode' parametrini tanimaydi: olib tashlab, ssl'ni alohida beramiz
    parts = urlsplit(url)
    q = dict(parse_qsl(parts.query))
    mode = q.pop("sslmode", None)
    if mode in ("require", "verify-ca", "verify-full"):
        DB_SSL = True
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(q), parts.fragment))


DATABASE_URL = _db_url()
