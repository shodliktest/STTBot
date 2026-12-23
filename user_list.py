"""Admin yuborgan foydalanuvchilar ro'yxatini (bot 'Userlar' sahifasi chiqargan matn) zaxira formatiga o'tkazadi.

Ro'yxat qatori ko'rinishi:
    <b>1. Ism</b> (ID: <code>123</code>)
       📅 Qo'shilgan: 2026-09-07 20:32:15
       🎧 Audiolar: 0 ta | ⏳ Oxirgi: Hali yubormagan
"""
import html
import re

HEADER_RE = re.compile(r"FOYDALANUVCHILAR RO['’ʻ]YXATI")
ENTRY_RE = re.compile(
    r"<b>\d+\.\s*(?P<name>.*?)</b>\s*\(ID:\s*<code>(?P<id>\d+)</code>\)\s*\n"
    r"\s*📅 Qo['’ʻ]shilgan:\s*(?P<joined>[^\n]*?)\s*\n"
    r"\s*🎧 Audiolar:\s*(?P<audio>\d+)\s*ta\s*\|\s*⏳ Oxirgi:\s*(?P<last>[^\n]*)",
    re.S,
)
ID_RE = re.compile(r"ID:\s*<code>\d+</code>")


def is_user_list(text: str) -> bool:
    return bool(HEADER_RE.search(html.unescape(text)))


def parse_user_list(text: str) -> tuple[dict, int]:
    """Qaytaradi: (zaxira ma'lumoti, o'qib bo'lmagan qatorlar soni)."""
    text = html.unescape(text)
    users: dict[str, dict] = {}
    for m in ENTRY_RE.finditer(text):
        uid = m["id"]
        users[uid] = {
            "id": uid,
            "name": m["name"].strip(),
            "username": "Mavjud emas",
            "joined_at": m["joined"].strip(),
            "audio_count": int(m["audio"]),
            "transcript_count": 0,
            "last_audio_time": html.unescape(m["last"]).strip(),
        }
    if not users:
        raise ValueError("Ro'yxatda foydalanuvchi topilmadi.")
    skipped = len(ID_RE.findall(text)) - len(users)
    return {"users": users, "stats": {}, "daily": {}, "records": {}}, max(0, skipped)
