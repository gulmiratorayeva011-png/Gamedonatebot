from datetime import datetime
from sqlalchemy import LargeBinary, BigInteger, Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


def _id():
    return mapped_column(Integer, primary_key=True, autoincrement=True)


def _now():
    return mapped_column(DateTime, default=datetime.utcnow)


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = _id()
    tg_id: Mapped[int] = mapped_column(BigInteger, unique=True, index=True)
    username: Mapped[str | None] = mapped_column(String(64), nullable=True)
    first_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    lang: Mapped[str | None] = mapped_column(String(2), nullable=True)
    balance: Mapped[int] = mapped_column(BigInteger, default=0)
    bonus_balance: Mapped[int] = mapped_column(BigInteger, default=0)
    is_banned: Mapped[bool] = mapped_column(Boolean, default=False)
    referred_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    created_at: Mapped[datetime] = _now()


class Category(Base):
    __tablename__ = "categories"
    id: Mapped[int] = _id()
    slug: Mapped[str] = mapped_column(String(32), unique=True)
    emoji: Mapped[str] = mapped_column(String(8), default="🛒")
    name_uz: Mapped[str] = mapped_column(String(64))
    name_ru: Mapped[str] = mapped_column(String(64))
    name_en: Mapped[str] = mapped_column(String(64))
    sort: Mapped[int] = mapped_column(Integer, default=0)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    image_url: Mapped[str | None] = mapped_column(String(256), nullable=True)
    badge: Mapped[str | None] = mapped_column(String(16), nullable=True)  # kartadagi belgi: Global, GIFTS...
    grp: Mapped[str] = mapped_column(String(10), default="games")  # games | services


class Product(Base):
    __tablename__ = "products"
    id: Mapped[int] = _id()
    category_id: Mapped[int] = mapped_column(ForeignKey("categories.id"), index=True)
    name_uz: Mapped[str] = mapped_column(String(128))
    name_ru: Mapped[str] = mapped_column(String(128))
    name_en: Mapped[str] = mapped_column(String(128))
    desc_uz: Mapped[str] = mapped_column(Text, default="")
    desc_ru: Mapped[str] = mapped_column(Text, default="")
    desc_en: Mapped[str] = mapped_column(Text, default="")
    image_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    price: Mapped[int] = mapped_column(BigInteger)  # so'm, butun son
    stock: Mapped[int] = mapped_column(Integer, default=-1)  # -1 = cheksiz
    min_qty: Mapped[int] = mapped_column(Integer, default=1)
    max_qty: Mapped[int] = mapped_column(Integer, default=1)
    requires_game_id: Mapped[bool] = mapped_column(Boolean, default=False)
    game: Mapped[str | None] = mapped_column(String(16), nullable=True)  # roblox|pubg|standoff2|freefire
    auto_delivery: Mapped[bool] = mapped_column(Boolean, default=False)
    delivery_provider: Mapped[str | None] = mapped_column(String(64), nullable=True)
    sold_count: Mapped[int] = mapped_column(Integer, default=0)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = _now()


class Order(Base):
    __tablename__ = "orders"
    id: Mapped[int] = _id()
    public_id: Mapped[str] = mapped_column(String(16), unique=True, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
    product_name: Mapped[str] = mapped_column(String(128))
    qty: Mapped[int] = mapped_column(Integer, default=1)
    unit_price: Mapped[int] = mapped_column(BigInteger)
    discount: Mapped[int] = mapped_column(BigInteger, default=0)
    total: Mapped[int] = mapped_column(BigInteger)
    cashback: Mapped[int] = mapped_column(BigInteger, default=0)
    game_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    nickname: Mapped[str | None] = mapped_column(String(128), nullable=True)
    nick_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    bonus_used: Mapped[int] = mapped_column(BigInteger, default=0)
    promo_code: Mapped[str | None] = mapped_column(String(32), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    idem_key: Mapped[str] = mapped_column(String(64), unique=True)
    channel_msg_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    created_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class Payment(Base):
    __tablename__ = "payments"
    id: Mapped[int] = _id()
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    method: Mapped[str] = mapped_column(String(16), default="card")
    amount: Mapped[int] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(16), default="pending")  # pending|approved|rejected
    receipt_file_id: Mapped[str | None] = mapped_column(String(256), nullable=True)
    external_id: Mapped[str | None] = mapped_column(String(128), unique=True, nullable=True)
    processed_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    created_at: Mapped[datetime] = _now()


class Transaction(Base):
    __tablename__ = "transactions"
    id: Mapped[int] = _id()
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    type: Mapped[str] = mapped_column(String(16))  # topup|purchase|refund|admin_add|admin_sub
    amount: Mapped[int] = mapped_column(BigInteger)  # + kirim, - chiqim
    balance_after: Mapped[int] = mapped_column(BigInteger)
    ref: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = _now()


class Channel(Base):
    __tablename__ = "channels"
    id: Mapped[int] = _id()
    kind: Mapped[str] = mapped_column(String(16), default="required")  # required|promo|orders
    chat_id: Mapped[str] = mapped_column(String(64))
    username: Mapped[str | None] = mapped_column(String(64), nullable=True)
    url: Mapped[str | None] = mapped_column(String(256), nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class Admin(Base):
    __tablename__ = "admins"
    id: Mapped[int] = _id()
    tg_id: Mapped[int] = mapped_column(BigInteger, unique=True)
    role: Mapped[str] = mapped_column(String(16), default="admin")  # owner|admin|operator
    created_at: Mapped[datetime] = _now()


class Referral(Base):
    __tablename__ = "referrals"
    id: Mapped[int] = _id()
    referrer_tg_id: Mapped[int] = mapped_column(BigInteger, index=True)
    referred_tg_id: Mapped[int] = mapped_column(BigInteger, unique=True)
    bonus_paid: Mapped[int] = mapped_column(BigInteger, default=0)
    created_at: Mapped[datetime] = _now()


class Setting(Base):
    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text, default="")


# --- Keyingi bosqichlar uchun jadvallar (hozircha bot ishlatmaydi) ---
class PromoCode(Base):
    __tablename__ = "promocodes"
    id: Mapped[int] = _id()
    code: Mapped[str] = mapped_column(String(32), unique=True)
    kind: Mapped[str] = mapped_column(String(10), default="discount")  # discount | balance
    percent: Mapped[int] = mapped_column(Integer, default=0)
    amount: Mapped[int] = mapped_column(BigInteger, default=0)
    max_uses: Mapped[int] = mapped_column(Integer, default=0)
    per_user: Mapped[int] = mapped_column(Integer, default=1)
    used: Mapped[int] = mapped_column(Integer, default=0)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class Discount(Base):
    __tablename__ = "discounts"
    id: Mapped[int] = _id()
    title: Mapped[str] = mapped_column(String(128))
    percent: Mapped[int] = mapped_column(Integer, default=0)
    product_id: Mapped[int | None] = mapped_column(ForeignKey("products.id"), nullable=True)
    starts_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    ends_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class GameAccount(Base):
    __tablename__ = "game_accounts"
    id: Mapped[int] = _id()
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    game: Mapped[str] = mapped_column(String(16))
    game_id: Mapped[str] = mapped_column(String(64))
    nickname: Mapped[str | None] = mapped_column(String(128), nullable=True)


class Notification(Base):
    __tablename__ = "notifications"
    id: Mapped[int] = _id()
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    kind: Mapped[str] = mapped_column(String(24))
    text: Mapped[str] = mapped_column(Text)
    is_read: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = _now()


class Cashback(Base):
    __tablename__ = "cashbacks"
    id: Mapped[int] = _id()
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    order_id: Mapped[int | None] = mapped_column(ForeignKey("orders.id"), nullable=True)
    amount: Mapped[int] = mapped_column(BigInteger)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = _now()


class Favorite(Base):
    __tablename__ = "favorites"
    id: Mapped[int] = _id()
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))


class Review(Base):
    __tablename__ = "reviews"
    id: Mapped[int] = _id()
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), unique=True)
    stars: Mapped[int] = mapped_column(Integer)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    visible: Mapped[bool] = mapped_column(Boolean, default=True)


class SupportChat(Base):
    __tablename__ = "support_chats"
    id: Mapped[int] = _id()
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    status: Mapped[str] = mapped_column(String(12), default="open")
    operator_tg_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    created_at: Mapped[datetime] = _now()


class SupportMessage(Base):
    __tablename__ = "support_messages"
    id: Mapped[int] = _id()
    chat_id: Mapped[int] = mapped_column(ForeignKey("support_chats.id"), index=True)
    from_operator: Mapped[bool] = mapped_column(Boolean, default=False)
    text: Mapped[str | None] = mapped_column(Text, nullable=True)
    file_id: Mapped[str | None] = mapped_column(String(256), nullable=True)
    created_at: Mapped[datetime] = _now()


class Receipt(Base):
    __tablename__ = "receipts"
    id: Mapped[int] = _id()
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), unique=True)
    file_path: Mapped[str | None] = mapped_column(String(256), nullable=True)
    created_at: Mapped[datetime] = _now()


class DeliveryLog(Base):
    __tablename__ = "delivery_logs"
    id: Mapped[int] = _id()
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), index=True)
    provider: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(16))
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = _now()


class FinancialRecord(Base):
    __tablename__ = "financial_records"
    id: Mapped[int] = _id()
    kind: Mapped[str] = mapped_column(String(16))  # income|expense|cashback
    amount: Mapped[int] = mapped_column(BigInteger)
    ref: Mapped[str | None] = mapped_column(String(64), nullable=True)
    note: Mapped[str | None] = mapped_column(String(256), nullable=True)
    created_at: Mapped[datetime] = _now()


class PromoUse(Base):
    __tablename__ = "promo_uses"
    id: Mapped[int] = _id()
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    promo_id: Mapped[int] = mapped_column(ForeignKey("promocodes.id"), index=True)
    order_id: Mapped[int | None] = mapped_column(ForeignKey("orders.id"), nullable=True)


class Media(Base):
    """Admin yuklagan rasmlar (kategoriya/mahsulot). /media/{id} orqali beriladi."""
    __tablename__ = "media"
    id: Mapped[int] = _id()
    data: Mapped[bytes] = mapped_column(LargeBinary)
    mime: Mapped[str] = mapped_column(String(32), default="image/jpeg")
    created_at: Mapped[datetime] = _now()


class PayCard(Base):
    """Balans to'ldirish uchun to'lov kartalari (admin boshqaradi)."""
    __tablename__ = "pay_cards"
    id: Mapped[int] = _id()
    number: Mapped[str] = mapped_column(String(32))
    holder: Mapped[str] = mapped_column(String(64))
    bank: Mapped[str | None] = mapped_column(String(64), nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class ChannelEvent(Base):
    """Kanalga yuborilgan hodisalar (takroriy xabardan himoya): key bir marta yoziladi."""
    __tablename__ = "channel_events"
    id: Mapped[int] = _id()
    key: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = _now()
