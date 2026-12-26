"""Streamlit ilovasini uyg'oq ushlab turadi (GitHub Actions ishga tushiradi).

Sahifani brauzerda ochadi, ilova uxlab qolgan bo'lsa tugmani bosadi va ilova
haqiqatan ishga tushganini tekshiradi. Tushmasa, xato kodi bilan chiqadi.

Skrinshot va sahifa matni ataylab saqlanmaydi: repo ochiq, sahifada esa
foydalanuvchilar ro'yxati bor.
"""

import os
import re
import sys
import time

from playwright.sync_api import sync_playwright

URL = os.environ.get("APP_URL", "https://sttbot.streamlit.app/")
WAIT_SECONDS = int(os.environ.get("WAIT_SECONDS", "300"))  # bir urinishda kutish
STAY_SECONDS = int(os.environ.get("STAY_SECONDS", "30"))  # bot ishga tushishi uchun
ATTEMPTS = 3
WAKE_BUTTON = re.compile("get this app back up", re.I)


def log(text: str):
    print(text, flush=True)


def app_is_running(page) -> bool:
    """Ilova interfeysi chizilganmi (asosiy sahifada yoki ichki iframe'da)."""
    for frame in page.frames:
        try:
            if frame.query_selector('[data-testid="stApp"]'):
                return True
        except Exception:  # iframe shu payt qayta yuklanayotgan bo'lishi mumkin
            pass
    return False


def visit(page) -> bool:
    page.goto(URL, wait_until="domcontentloaded", timeout=60_000)
    deadline = time.monotonic() + WAIT_SECONDS
    clicked = False
    while time.monotonic() < deadline:
        button = page.get_by_role("button", name=WAKE_BUTTON)
        if button.count():
            if not clicked:
                log("😴 Ilova uxlab qolgan, uyg'otish tugmasi bosilmoqda...")
                button.first.click()
                clicked = True
        elif app_is_running(page):
            log("✅ Ilova uxlagan edi, endi ishga tushdi." if clicked else "✅ Ilova uyg'oq.")
            page.wait_for_timeout(STAY_SECONDS * 1000)
            return True
        page.wait_for_timeout(5000)
    log(f"⌛ {WAIT_SECONDS} soniyada ilova ochilmadi (sahifa sarlavhasi: {page.title()!r}).")
    return False


def main() -> int:
    with sync_playwright() as p:
        browser = p.chromium.launch()
        for attempt in range(1, ATTEMPTS + 1):
            log(f"🚀 Urinish #{attempt}: {URL}")
            context = browser.new_context()
            try:
                if visit(context.new_page()):
                    return 0
            except Exception as e:
                log(f"⚠️ Xato: {str(e)[:200]}")
                time.sleep(15)
            finally:
                context.close()
    log(f"❌ {ATTEMPTS} marta urinishdan keyin ham ilova ishga tushmadi.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
