# SHodlik AI STT — Telegram Storage Edition

Telegram bot: audio/voice → Whisper transkripsiya → TXT, HTML (interaktiv) yoki chat.
Firebase ishlatilmaydi. Hamma ma'lumot Telegram kanallarida saqlanadi.

## Arxitektura

**1. DB kanali (maxfiy)** — baza. Bot kanalda admin bo'lishi kerak.
- `stt_manifest.json.gz` — **pin qilingan**. Sozlamalar, umumiy statistika, kunlik statistika, fayllar ko'rsatkichlari, zaxiralar ro'yxati.
- `stt_users.json.gz` — barcha foydalanuvchilar: ism, username, qo'shilgan vaqt, oxirgi faollik, yuborgan audio soni, olgan transkript soni.
- `stt_shard_XX.json.gz` (256 ta) — audio indeks. `XX` = SHA-256 hashning boshidagi 2 ta hex belgi. Har bir audio uchun: hash, foydalanuvchilar, qayta ishlatilgan soni, Telegram `file_id`/`message_id` havolalari.
- `stt_backup_YYYY-MM-DD.json.gz` — kunlik to'liq zaxira. Oxirgi 7 tasi saqlanadi.

**2. Arxiv kanali (maxfiy)** — har bir audio uchun:
- asl audio (`audio` yoki `voice`),
- `stt_<hash>.txt` — transkript matni (vaqt belgilari bilan),
- `stt_<hash>.html` — interaktiv sahifa: audio ichiga joylangan pleer va so'zma-so'z karaoke (server kerak emas; fayl audiodan ~35% katta),
- `stt_<hash>.json` — bo'laklar (`segments`). Qayta render qilish va tarjima uchun manba.

Tarjima keshlanmaydi: arxivda faqat asl transkript saqlanadi, tarjima har so'rovda hisoblanadi.

**Muhim:** Bot API xabarni `message_id` bo'yicha o'qib bera olmaydi. Shuning uchun har bir fayl uchun `message_id` (almashtirish/o'chirish) va `file_id` (yuklab olish) saqlanadi.

## Hajm chegaralari
- Bot 20 MB dan katta faylni **yuklab** ololmaydi. Bazaning har bir fayli (shard, users, manifest) 15 MB dan oshganda ogohlantirish chiqadi.
- Shardlash shu muammo uchun: 256 ta shard, har biri ~1/256 ma'lumot.
- Zaxira fayli 20 MB dan katta bo'lsa, uni botga qaytarib yuklab bo'lmaydi.

## Ishonchlilik
- Ma'lumot har 10 soniyada faqat o'zgargan fayllarga yoziladi. Bot to'satdan to'xtasa, oxirgi ~10 soniyadagi o'zgarishlar yo'qolishi mumkin.
- Telegram 429 (`retry_after`) xatolarida bot kutib qayta urinadi.
- Bir vaqtda faqat bitta bot nusxasi ishlashi kerak.

## Streamlit Secrets
```toml
BOT_TOKEN = "123456789:AAExample"
ADMIN_ID = 1416457518
TELEGRAM_DB_CHANNEL_ID = -1001234567890      # baza kanali
ARCHIVE_CHANNEL_ID = -1009876543210          # audio va transkript arxivi
WHISPER_MODEL = "base"
```

Kanallar:
1. Ikkala kanalni yarating va **private** qiling.
2. Botni ikkala kanalga **administrator** qiling: *Post messages*, *Edit messages of others*, *Pin messages*.
3. DB kanalida boshqa xabarni pin qilmang. Baza pin qilingan manifestni topa olmasa, bot ishga tushmaydi.

## Admin funksiyalari
- Statistika, userlar ro'yxati (TXT yoki chat), broadcast.
- Foydalanuvchi bo'yicha audiolar va transkriptlar (TXT/HTML/chat).
- **💾 Zaxira olish** — hozirgi holatning to'liq nusxasi.
- **Zaxira/import tiklash** — admin `stt_backup_*.json.gz` (yoki eski Firebase eksporti) faylini botga yuboradi. Mavjud yozuvlar takrorlanmaydi.

## Eski Firebase ma'lumotlarini ko'chirish (bir marta)
```bash
pip install firebase-admin
python tools/export_firebase.py service-account.json
```
Hosil bo'lgan `stt_import.json.gz` faylini botga admin akkauntidan yuboring. `service-account.json` ni repoga qo'shmang.

## Deployment
Streamlit'da root `main.py` — entry point. Bot shu jarayonda polling rejimida ishlaydi.
Eslatma: Whisper va torch katta RAM talab qiladi. Community Cloud limiti past bo'lsa, `WHISPER_MODEL = "tiny"` yoki botni alohida servisga ajratish kerak.

## RAM va avto-tozalash

- Whisper har bir audio uchun alohida jarayonda (`whisper_worker.py`) ishlaydi. Jarayon yopilgach, torch va model xotirasi tizimga qaytadi. Model diskdan har safar qayta yuklanadi.
- Har bir ishdan keyin vaqtinchalik fayllar o'chiriladi.
- Format tanlanmay qolgan audio ma'lumoti 30 daqiqadan keyin o'chiriladi.
- 10 daqiqa audio bo'lmasa, saqlab bo'lingan baza keshi bo'shatiladi.

## Ishlash tartibi

1. Audio kelgach, bot avval uni matnga aylantiradi (navbat bilan) va tilini aniqlaydi.
2. Tarjima tili so'raladi: audio tilining o'zi ro'yxatda chiqmaydi (uz, ru, en, ar).
3. Ko'rinish va format tanlanadi: PDF, chat yoki HTML (audio + karaoke).

Interfeys tili (o'zbek, rus, ingliz) menyudagi "⚙️ Til" tugmasi yoki `/lang` bilan almashtiriladi.
PDF `pdf_export.py` da yasaladi (fpdf2), shriftlar `fonts/` ichida (DejaVu). Xitoy/yapon yozuvlari qo'llab-quvvatlanmaydi.

Audio va ovozli xabardan tashqari video, dumaloq video va fayl ko'rinishidagi audio/video ham qabul qilinadi (20 MB gacha). Ulardan `ffmpeg` (packages.txt) bilan ovoz MP3 qilib ajratiladi.

## RAM nazorati

Admin panel → **🧠 RAM holati** joriy sarfni ko'rsatadi. 80% dan oshsa, adminga xabar yuboriladi (baland qolsa har 15 daqiqada). Limit noto'g'ri aniqlansa, secrets'ga `RAM_LIMIT_MB` yozing.
