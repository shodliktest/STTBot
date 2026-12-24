import streamlit as st
import pytz

BOT_TOKEN = st.secrets.get("BOT_TOKEN", "TOKEN_YOQ")
ADMIN_ID = int(st.secrets.get("ADMIN_ID", 0))
TELEGRAM_DB_CHANNEL_ID = int(st.secrets.get("TELEGRAM_DB_CHANNEL_ID", 0))  # baza: manifest, users, indeks
ARCHIVE_CHANNEL_ID = int(st.secrets.get("ARCHIVE_CHANNEL_ID", 0))          # audio va transkriptlar arxivi
WHISPER_MODEL = str(st.secrets.get("WHISPER_MODEL", "base"))
RAM_LIMIT_MB = int(st.secrets.get("RAM_LIMIT_MB", 0))  # 0 = avtomatik aniqlash
UZ_TZ = pytz.timezone("Asia/Tashkent")
