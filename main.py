import asyncio
import threading

import pandas as pd
import streamlit as st

st.set_page_config(page_title="SHodlik AI STT Admin", page_icon="⚡", layout="wide")


def check_secrets() -> list[str]:
    """Secrets xatosini tushunarli ko'rsatadi (token qiymati chiqarilmaydi)."""
    def value(key: str) -> str:
        try:
            return str(st.secrets.get(key, "")).strip()
        except Exception:
            return ""

    problems = []
    left, sep, right = value("BOT_TOKEN").partition(":")
    if not (sep and left.isdigit() and right):
        problems.append("BOT_TOKEN yo'q yoki formati noto'g'ri (123456789:AA... ko'rinishida bo'lishi kerak)")
    for key in ("ADMIN_ID", "TELEGRAM_DB_CHANNEL_ID", "ARCHIVE_CHANNEL_ID"):
        if not value(key).lstrip("-").isdigit():
            problems.append(f"{key} yo'q yoki son emas")
    return problems


problems = check_secrets()
if problems:
    st.error("Streamlit Secrets to'liq emas (Manage app → Settings → Secrets):\n\n- " + "\n- ".join(problems))
    st.stop()

from bot_handlers import dp, bot, cleanup_loop, ram_monitor, reset_runtime
import database
from config import ADMIN_ID, TELEGRAM_DB_CHANNEL_ID
from database import get_stats, get_user_count, get_users_page, get_daily_user_growth, increment_page_view


st.markdown("""
<style>
.stApp { background-color: #0e1117; color: #00ffcc; }
div[data-testid="stMetric"] { background-color: #1c1f26; border: 2px solid #00ffcc; border-radius: 10px; padding: 15px; text-align: center;}
div[data-testid="stMetricLabel"] { color: #ff00ff !important; font-weight: bold; }
div[data-testid="stMetricValue"] { color: #ffffff !important; }
</style>
""", unsafe_allow_html=True)

@st.cache_resource(show_spinner=False)
def bot_start_lock():
    return threading.Lock()


def run_bot_in_background():
    async def runner():
        reset_runtime()  # asyncio obyektlari shu thread'ning loop'iga tegishli bo'lsin
        # Baza o'qilmaguncha bot ishga tushmaydi (ma'lumot yo'qolmasligi uchun).
        while True:
            try:
                await database.load(bot, TELEGRAM_DB_CHANNEL_ID)
                break
            except Exception as e:
                print(f"DB load error: {e}")
                await asyncio.sleep(30)
        saver = asyncio.create_task(database.autosave(bot, ADMIN_ID))
        cleaner = asyncio.create_task(cleanup_loop())  # RAM va vaqtinchalik fayllar
        watcher = asyncio.create_task(ram_monitor())  # 80% dan oshsa adminga xabar
        try:
            await bot.delete_webhook(drop_pending_updates=True)
            await dp.start_polling(bot, handle_signals=False)
        except Exception as e:
            print(f"Polling Error: {e}")
        finally:
            saver.cancel()
            cleaner.cancel()
            watcher.cancel()
            await database.flush(bot)
            await bot.session.close()  # keyingi ishga tushishda yangi sessiya ochiladi

    # Ikki sahifa bir vaqtda ochilsa ham bot faqat bitta thread'da ishga tushishi shart.
    with bot_start_lock():
        if not any(t.name == "BotThread" and t.is_alive() for t in threading.enumerate()):
            threading.Thread(target=lambda: asyncio.run(runner()), name="BotThread", daemon=True).start()


run_bot_in_background()

if not database.ready.wait(timeout=20):
    st.warning(f"Telegram bazasi yuklanmadi: {database.load_error or 'kutilmoqda, sahifani yangilang'}")
    st.stop()

if "visited" not in st.session_state:
    st.session_state.visited = True
    increment_page_view()

try:
    stats = get_stats()
    user_count = get_user_count()
    st.title("⚡ SHodlik AI STT - Boshqaruv Paneli")
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("👥 Foydalanuvchilar", f"{user_count} ta")
    c2.metric("🔄 Jami Tahlillar", f"{stats.get('total_processed', 0)} ta")
    c3.metric("🎙 Audio Tahlillar", f"{stats.get('audio', 0)} ta")
    c4.metric("👁 Saytga Tashriflar", f"{stats.get('page_views', 0)} marta")

    growth = get_daily_user_growth(90)
    if growth:
        st.markdown("### 📈 Foydalanuvchilar o'sishi")
        df = pd.DataFrame(growth)
        if "date" in df.columns and "new_users" in df.columns:
            df["date"] = pd.to_datetime(df["date"])
            st.line_chart(df.set_index("date")["new_users"])

    st.markdown("### 📋 So'nggi foydalanuvchilar")
    users = get_users_page(50)
    if users:
        rows = []
        for u in users:
            rows.append({
                "Ism": u.get("name", "-"), "Username": u.get("username", "-"),
                "ID": u.get("id", "-"), "Qo'shilgan": u.get("joined_at", "-"),
                "Audio": u.get("audio_count", 0), "Oxirgi faollik": u.get("last_active", "-"),
            })
        st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)
    else:
        st.info("Hozircha userlar yo'q.")
except Exception as e:
    st.warning(f"Dashboard xatosi: {e}")
