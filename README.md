# ISMOIL DONATE BOT — v2 (Bot + Mini App + Admin panel)

## Hozir ishlaydigan funksiyalar
- /start, til tanlash (uz/ru/en), tilni profildan almashtirish
- Majburiy obuna (`/addchannel`), obunani tekshirish tugmasi
- Do'kon: kategoriyalar → mahsulotlar → miqdor → ID → nickname tekshirish → tasdiqlash → balansdan to'lash
- Atomik to'lov: balans yechish + zaxira + buyurtma bitta tranzaksiyada, takroriy bosishdan himoya
- Buyurtmalarim, /order ID bilan qidirish, buyurtmani bekor qilish (pul qaytadi)
- Hamyon: balans, bonus balans (ko'rsatiladi), tranzaksiyalar tarixi
- Balansni to'ldirish: karta + chek rasmi → admin tasdiqlaydi (ikki marta qo'shilishdan himoyalangan)
- Admin: yangi buyurtma xabari, holat tugmalari, foydalanuvchiga xabar, buyurtmalar kanaliga post va tahrir
- Admin buyruqlari (`/admin`): balans, ban, mahsulot qo'shish/narx/zaxira, kanal qo'shish
- Profil + referal havola va taklif qilinganlar soni
- Barcha 22 jadval yaratiladi (ba'zilari keyingi bosqichda ishlatiladi)

## HALI YO'Q (keyingi bosqichlar)
Mini App, admin Mini App, Click/Payme/Uzum, promokod, cashback, referal bonus puli, operator chat,
sevimlilar, baholar, elektron chek (PDF), reyting, bildirishnomalar markazi, promokod kanali,
avtomatik yetkazib berish, moliyaviy hisobotlar, ommaviy xabar, backup.
Bular botda tugma sifatida ham ko'rsatilmagan.

## Codespaces'dan GitHub'ga (bitta buyruq)
Zipni Codespace ildiziga yuklang va yozing:
```
unzip -o ismoil_donate_bot_fixed.zip && bash deploy.sh
```

## Ishga tushirish (Railway)
1. Kodni GitHub'ga yuklang.
2. Railway → New Project → Deploy from GitHub repo.
3. Railway → New → Database → PostgreSQL. `DATABASE_URL` ni bot servisiga ulang (Variables → Add Reference).
4. Variables: `BOT_TOKEN` (@BotFather), `ADMIN_ID` (o'z Telegram ID'ingiz, @userinfobot orqali). Ixtiyoriy: `ORDERS_CHANNEL_ID`, `CARD_NUMBER`, `CARD_HOLDER`, `SUPPORT_USERNAME` (`.env.example` ga qarang).
5. Deploy. `/health` manzili `bot_running: true` ko'rsatishi kerak.
6. Botda `/start`, so'ng `/admin`.

## Birinchi sozlash
- Mahsulot: `/addproduct roblox|800 Robux|95000|-1|1|1|roblox`
- Majburiy kanal: botni kanalga ADMIN qiling, so'ng `/addchannel -1001234567890|@kanal|https://t.me/kanal`
- Buyurtmalar kanali: botni kanalga admin qiling, `ORDERS_CHANNEL_ID` ni kiriting.
- Test uchun balans: `/addbalance TG_ID 100000`

## Nickname tekshirish
- Roblox: ochiq Roblox API orqali ishlaydi (kalit kerak emas).
- PUBG / Standoff 2 / Free Fire: rasmiy ochiq API yo'q. Provayder API'sini `NICK_API_*` o'zgaruvchilariga kiriting.
  Kiritilmasa bot "tekshirib bo'lmadi" deb ochiq aytadi va ID admin'ga «tekshirilmagan» belgisi bilan boradi. Soxta nickname ko'rsatilmaydi.

## Muhim
- Railway'da replika soni 1 bo'lsin (bot polling rejimida).
- Bu kod hali haqiqiy Telegram va Railway'da sinalmagan: birinchi ishga tushirishda loglarni kuzating.


## v2 yangiliklari
- **Mini App** (`/app/`): zamonaviy dizayn, dark/light, 3 til, do'kon, hamyon, buyurtmalar, profil, referal. initData serverda tekshiriladi.
- **Admin panel botda**: bosh menyudagi «🛠 Admin panel» tugmasi (yoki /admin): statistika, buyurtmalar, mahsulotlar (qo'shish/narx/zaxira/yashirish), foydalanuvchilar (balans, ban, xabar), kanallar, promokodlar, referal bonusi, ommaviy xabar, murojaatlar.
- **Admin Mini App** (`/app/admin.html`): statistika, buyurtma holatlari, mahsulot narxi/zaxirasi.
- **Operator chat**: Yordam → «Operator bilan yozish». Admin xabarni oladi, «Javob berish» tugmasi bilan javob beradi (matn, rasm, hujjat).
- **Referal**: havola, taklif qilinganlar, bonus birinchi xarid BAJARILGANDA beriladi. Bonus miqdori admin panelda.
- **Kanallar** (admin panel → Kanallar): majburiy obuna (bir nechta), promokod kanali, buyurtmalar kanali. Bot kanalda admin bo'lsin.
- **Promokod**: admin panelda yaratiladi, promokod kanaliga avtomatik post, xaridda «🎟 Promokod» tugmasi.
- Bonus balans xaridda birinchi ishlatiladi. «Boshqa xizmatlar» kategoriyasi olib tashlandi.

## Mini App manzili
Railway'da **Generate Domain** qiling: `WEBAPP_URL` o'zi aniqlanadi (qo'lda yozish shart emas).
Mini App: `https://DOMEN/app/` · Admin: `https://DOMEN/app/admin.html`

## Hali yo'q
Click/Payme/Uzum avtomatik to'lov, cashback, PDF chek, reyting, avtomatik yetkazib berish, moliyaviy hisobot/CSV, backup,
admin rollari (hozir barcha adminlar teng huquqli), mahsulot rasmi yuklash.


## v3 yangiliklari
- **Promokod turlari:** chegirma (%) va **balansga pul tushadigan** kod. Balans kodi: Hamyon → «🎟 Promokod kiritish» (bot va Mini App). Har bir foydalanuvchi bir marta, limit majburiy (kamida 1).
- **To'lov kartalari:** admin panel → 💳 Kartalar (bir nechta karta). Bot va Mini App'dan balans to'ldirish: summa → kartaga o'tkazish → chek rasmi → admin tasdiqlaydi.
- **Admin panel to'liq:** 🗂 Kategoriyalar (yangi o'yin qo'shish: nom 3 tilda, emoji, rasm), mahsulot nomi/tavsifi/rasmi/o'yin ID turi/max miqdor/o'chirish, 👑 Adminlar, ⚙️ Sozlamalar, 📦 buyurtmalarni filtr va ID bo'yicha qidirish.
- **Yangi o'yin uchun donat:** Kategoriyalar → ➕, so'ng Mahsulotlar → ➕. O'yin ID kerak bo'lsa «Game ID» turini tanlang (nickname qo'lda tekshiriladi).
- **Rasmlar:** kategoriya/mahsulot rasmini admin panelda yuklaysiz (bazada saqlanadi, Railway qayta ishga tushsa ham yo'qolmaydi). Rasm yuklanmasa, standart original rasm ko'rsatiladi.
- **Rangli menyu va premium emoji:** admin panel → 🎨 Menyu dizayni. Rang (🔵🟢🔴) hammada ishlaydi. Premium emoji faqat bot egasida Telegram Premium bo'lsa ishlaydi.
- Yordam bo'limida admin username ko'rsatilmaydi; faqat operator chat.
- `aiogram>=3.25` kerak (tugma ranglari uchun).
