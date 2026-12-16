# ISMOIL SHOP — Telegram bot + Mini App + Admin panel

Bitta backend (FastAPI) va bitta baza (PostgreSQL) bilan ishlaydigan Telegram savdo tizimi.
Bot va Mini App bir xil ma'lumotlardan foydalanadi: balans, buyurtmalar, mahsulotlar sinxron.
Mini App'ni ochmasdan ham hamma asosiy xizmat oddiy chat orqali ishlaydi.

## Imkoniyatlar
- **Bot (chat):** /start, kategoriyalar, qidiruv, mashhur, mahsulot kartasi (baho ⭐), sevimlilar ❤️, buyurtma (miqdor, ID, nickname tekshirish, promokod), buyurtmalar tarixi va holati, bekor qilish, hamyon, balansni karta orqali to'ldirish, tranzaksiyalar tarixi, bonus va cashback, promokod (`/promo KOD`), referal, reyting 🏆, bildirishnomalar, operator bilan jonli chat, 3 til.
- **Mini App** (qora / to'q kulrang / yashil): bosh sahifa, katalog, qidiruv, sevimlilar, savat, buyurtmalar va elektron chek, hamyon (to'ldirish, promokod, tarix), profil (til, mavzu, referal, reyting), bildirishnomalar, yordam.
- **Elektron chek:** buyurtma bajarilganda chatga chek keladi, Mini App'da chek ko'rinadi. (PDF chek yo'q.)
- **Promokodlar (2 tur):**
  - 💰 **Bonus** (masalan ISMOIL5000): kod kiritilganda hamyonga pul tushadi.
  - 💸 **Chegirma** (SALE10 = 10% yoki SALE5000 = 5 000 so'm): faqat xarid narxini kamaytiradi.
  - Admin: tur, qiymat, jami limit, bitta foydalanuvchiga necha marta, muddat, yoqish/o'chirish, kim ishlatganini ko'rish.
  - Takroriy foydalanishdan bazada himoyalangan; bonus kod uchun limit majburiy.
- **Cashback:** admin foiz belgilaydi, bajarilgan buyurtmadan bonus balansga tushadi. Bonus balans xaridda avval ishlatiladi.
- **Admin panel (botda, tugmalar orqali):** statistika, buyurtmalar, kategoriyalar (yangi o'yin qo'shish), mahsulotlar (nom 3 tilda, tavsif, rasm, narx, zaxira), foydalanuvchilar (balans, ban, xabar), promokodlar, kartalar, kanallar, referal, cashback, ommaviy xabar, murojaatlar, moliya (daromad / xarajat / sof foyda), adminlar, menyu dizayni. **Admin Mini App** (`/app/admin.html`) ham botdagi panel bilan bir xil 15 bo'limga ega: statistika, buyurtmalar (filtr va ID bo'yicha qidirish), kategoriyalar, mahsulotlar (nom/tavsif 3 tilda, rasm, narx, zaxira), foydalanuvchilar (balans, ban, xabar), promokodlar, kartalar, kanallar, referal, ommaviy xabar, murojaatlar (javob berish), menyu rangi, moliya (xarajat qo'shish), adminlar, sozlamalar. Premium emoji faqat botdagi panel orqali qo'yiladi.

## Kanal xabarlari (qat'iy qoida)
Kanalga **faqat 4 ta hodisa** yuboriladi, har biri bir martadan (takrorlanmaydi):
| Hodisa | Qaysi kanalga |
|---|---|
| 🎁 PROMOKOD yaratildi | promokod kanali |
| ⛔ PROMOKOD tugadi (limit to'ldi) | promokod kanali |
| 🛒 YANGI BUYURTMA | buyurtmalar kanali |
| ✅ BUYURTMA BAJARILDI | buyurtmalar kanali |

Bekor qilish, jarayonda, to'lov va boshqa holatlar uchun kanalga hech narsa yuborilmaydi.
**Majburiy obuna kanaliga hech narsa yuborilmaydi.** Uchala sozlamaga bitta kanalni ulash mumkin: baribir har hodisa bitta xabar chiqaradi.
Kanallar admin panel → 📢 Kanallar orqali ulanadi (bot kanalda **admin** bo'lishi shart).

## To'lov va yetkazib berish (halollik)
- Click / Payme / Uzum uchun avtomatik to'lov tekshiruvi **yo'q** (merchant kalitlari kerak). Hozir: karta + chek rasmi → admin tasdiqlaydi. Soxta "to'landi" ko'rsatilmaydi.
- Avtomatik yetkazib berish **yo'q**: buyurtmalarni admin bajaradi (Stars, Premium, Gifts ham rasmiy yo'l bilan qo'lda).
- Nickname: Roblox ochiq API orqali. PUBG / Standoff 2 / Free Fire uchun `NICK_API_*` kerak; bo'lmasa bot "tekshirib bo'lmadi" deydi va ID «tekshirilmagan» belgisi bilan adminga boradi.

## Railway'ga joylash
1. Kodni GitHub'ga yuklang, Railway → Deploy from GitHub repo.
2. Loyihaga **PostgreSQL** qo'shing; bot servisida `DATABASE_URL = ${{Postgres.DATABASE_URL}}`.
3. Variables: `BOT_TOKEN`, `ADMIN_ID` (+ ixtiyoriy `.env.example` dagilar).
4. Settings → Networking → **Generate Domain** (Mini App manzili o'zi aniqlanadi).
5. `/health` da `bot_running: true` bo'lishi kerak. Replika soni 1 bo'lsin.
6. Botda `/start` → «🛠 Admin panel» → kategoriya va mahsulot qo'shing, kartani va kanallarni ulang.

## Rasmlar
- Standart rasmlar: original, zamonaviy SVG (`webapp/img`): har bir kategoriya uchun karta va mahsulot (UC, Robux, Stars...) rasmi. Rasmiy o'yin logotiplari/rasmlari **kodga qo'shilmagan** (mualliflik huquqi).
- O'z rasmingizni qo'yish: Admin panel → 🗂 Kategoriyalar → kategoriya → 🖼 Rasm (telefondan yuboring **yoki** rasmning to'g'ridan-to'g'ri havolasini `https://...jpg` yuboring). Mahsulot rasmi: Mahsulotlar → mahsulot → 🖼 Rasm. Rasm bazada saqlanadi.
- Yangi o'yin qo'shish: Kategoriyalar → ➕ (nom 3 tilda, emoji, rasm, belgi, guruh), so'ng Mahsulotlar → ➕.
- Google'dan olingan rasmlarni ishlatish huquqi uchun javobgarlik sizda: ruxsat/litsenziyasini tekshiring.

## Eslatmalar
- NFT kategoriyasi standart ro'yxatda **yo'q** (avval siz NFT kerak emas degan edingiz). Kerak bo'lsa: Admin panel → Kategoriyalar → ➕.
- Premium emoji tugmalarda faqat bot egasida Telegram Premium bo'lsa ishlaydi (Admin panel → 🎨 Menyu dizayni).
- `aiogram>=3.25` (tugma ranglari uchun). Telegram'da hali sinalmagan: birinchi ishga tushirishda loglarni kuzating.
- Mini App'da operator chati botga yo'naltiradi (chat botda ishlaydi).
