# SHodlik AI STT — Telegram Object Storage Edition

## Arxitektura
- **Private Telegram channel:** yagona saqlash joyi. Firebase ishlatilmaydi.
- **`stt_db.json.gz` (pin qilingan xabar):** users, statistika va `audio_index`. Bot ishga tushganda o'qiydi, o'zgarish bo'lsa har 10 soniyada yangilaydi.
- **Kunlik zaxira:** `stt_db_backup_YYYY-MM-DD.json.gz`.
- **Original audio/voice va script JSON fayllari** kanalga alohida yuboriladi.
- `SHA-256(audio)` — deduplication kaliti.

## Muhim qoidalar
- Bot kanalda admin bo'lishi va **Post messages** hamda **Edit messages** huquqiga ega bo'lishi kerak.
- Baza xabarini o'chirmang, pindan olmang va kanalda boshqa xabar pin qilmang.
- Botning faqat bitta nusxasi ishlashi kerak.
- To'satdan o'chib qolsa, oxirgi ~10 soniyadagi o'zgarishlar yo'qolishi mumkin.

## Tiklash
Zaxira faylini botga admin akkauntidan yuboring. Yo'q yozuvlar bazaga qo'shiladi.

## Eski Firebase ma'lumotlarini ko'chirish (bir marta)
```bash
pip install firebase-admin
python tools/export_firebase.py service-account.json
```
Hosil bo'lgan `stt_import.json.gz` faylini botga admin akkauntidan yuboring.
`service-account.json` faylini repoga qo'shmang. Ko'chirib bo'lgach `tools/` papkasini o'chirishingiz mumkin.

## Required Streamlit Secrets
```toml
BOT_TOKEN = "..."
ADMIN_ID = 1416457518
TELEGRAM_DB_CHANNEL_ID = -1001234567890
WHISPER_MODEL = "base"
```

## Deployment
Use the root `main.py` as the Streamlit entry point.
