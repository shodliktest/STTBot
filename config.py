import streamlit as st
import pytz

BOT_TOKEN = st.secrets.get("BOT_TOKEN", "TOKEN_YOQ")
ADMIN_ID = int(st.secrets.get("ADMIN_ID", 0))
TELEGRAM_DB_CHANNEL_ID = int(st.secrets.get("TELEGRAM_DB_CHANNEL_ID", 0))  # baza: manifest, users, indeks
ARCHIVE_CHANNEL_ID = int(st.secrets.get("ARCHIVE_CHANNEL_ID", 0))          # audio va transkriptlar arxivi
WHISPER_MODEL = str(st.secrets.get("WHISPER_MODEL", "base"))
# Groq API kalitlari (1 dan 10 gacha). Bo'sh bo'lsa, hamma ish mahalliy Whisper'da bajariladi.
GROQ_KEYS = [str(v) for v in (st.secrets.get(f"GROQ_API_KEY{i}") for i in range(1, 11)) if v]
GROQ_MODEL = str(st.secrets.get("GROQ_MODEL", "whisper-large-v3"))
# Tarjima uchun Groq LLM modeli (matn modeli, transkripsiya emas)
GROQ_TRANSLATE_MODEL = str(st.secrets.get("GROQ_TRANSLATE_MODEL", "openai/gpt-oss-120b"))
if GROQ_TRANSLATE_MODEL.startswith("llama-"):  # Groq bu modellarni 2026-08-16 da o'chirgan
    GROQ_TRANSLATE_MODEL = "openai/gpt-oss-120b"
# Ixtiyoriy rasmiy tarjima kaliti (Azure Translator, bepul F0 rejasi)
AZURE_KEY = str(st.secrets.get("AZURE_TRANSLATOR_KEY", ""))
AZURE_REGION = str(st.secrets.get("AZURE_TRANSLATOR_REGION", ""))
RAM_LIMIT_MB = int(st.secrets.get("RAM_LIMIT_MB", 0))  # 0 = avtomatik aniqlash
UZ_TZ = pytz.timezone("Asia/Tashkent")
