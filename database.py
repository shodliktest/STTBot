"""Telegram kanalidagi ma'lumotlar bazasi (Firebase o'rniga).

Bot API kanal tarixini o'qiy olmaydi, shuning uchun butun baza bitta
`stt_db.json.gz` hujjati sifatida kanalda PIN qilinadi:

* ishga tushganda: get_chat(kanal).pinned_message -> yuklab olib, xotiraga o'qiladi;
* o'zgarish bo'lsa: o'sha xabarning fayli joyida yangilanadi (har 10 soniyada);
* kuniga bir marta: pin qilinmagan zaxira nusxa yuboriladi.

Audio va script JSON fayllari avvalgidek kanalga alohida yuboriladi.
"""
from __future__ import annotations

import asyncio
import copy
import gzip
import io
import json
import threading
from typing import Any, Optional

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import BufferedInputFile, InputMediaDocument

from utils import get_uz_time

DB_FILENAME = "stt_db.json.gz"
SCHEMA_VERSION = 1
SAVE_INTERVAL = 10
# Bot API 20 MB dan katta faylni yuklab bera olmaydi.
SIZE_WARNING = 15 * 1024 * 1024

_STATS_DEFAULTS = {
    "total_processed": 0,
    "audio": 0,
    "video": 0,
    "format_txt": 0,
    "format_chat": 0,
    "page_views": 0,
}


def _empty() -> dict:
    return {
        "schema_version": SCHEMA_VERSION,
        "users": {},
        "stats": dict(_STATS_DEFAULTS),
        "daily_stats": {},
        "audio_index": {},
        "meta": {},
    }


# Bot thread yozadi, Streamlit thread o'qiydi.
_lock = threading.RLock()
_data = _empty()
_version = 0
_saved_version = 0
_message_id: Optional[int] = None
_flush_lock: Optional[asyncio.Lock] = None

ready = threading.Event()
load_error: Optional[str] = None


def _touch():
    global _version
    _version += 1


def _require_ready():
    # Baza o'qilmasdan yozilsa, eski ma'lumot ustidan yozib yuborish xavfi bor.
    if not ready.is_set():
        raise RuntimeError("Telegram bazasi hali yuklanmagan.")


def _encode() -> tuple[bytes, int]:
    with _lock:
        raw = json.dumps(_data, ensure_ascii=False, separators=(",", ":"))
        version = _version
    return gzip.compress(raw.encode("utf-8")), version


def decode(raw: bytes) -> dict:
    """gzip yoki oddiy JSON bazani o'qiydi va tuzilishini tekshiradi."""
    if raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    data = json.loads(raw.decode("utf-8"))
    if not isinstance(data, dict) or data.get("schema_version") != SCHEMA_VERSION or not isinstance(data.get("users"), dict):
        raise ValueError("Bu STT baza fayli emas.")
    base = _empty()
    for key, value in data.items():
        if key == "stats":
            base["stats"].update(value)
        else:
            base[key] = value
    return base


# ================= TELEGRAM =================
async def _create(bot: Bot, chat_id: int):
    global _message_id, _saved_version
    payload, version = _encode()
    msg = await bot.send_document(
        chat_id, BufferedInputFile(payload, filename=DB_FILENAME),
        caption="🗄 STT DATABASE — o'chirmang va pindan olmang", disable_notification=True,
    )
    try:
        await bot.pin_chat_message(chat_id, msg.message_id, disable_notification=True)
    except Exception:
        try:
            await bot.delete_message(chat_id, msg.message_id)
        except Exception:
            pass
        raise
    _message_id = msg.message_id
    _saved_version = version


async def load(bot: Bot, chat_id: int):
    """Pin qilingan bazani o'qiydi; pin yo'q bo'lsa yangisini yaratadi."""
    global _data, _message_id, _flush_lock, _version, _saved_version, load_error
    _flush_lock = asyncio.Lock()  # har bir event loop uchun yangi
    if ready.is_set():
        return
    try:
        if not chat_id:
            raise RuntimeError("TELEGRAM_DB_CHANNEL_ID sozlanmagan.")
        pinned = (await bot.get_chat(chat_id)).pinned_message
        if pinned is None:
            with _lock:
                _data = _empty()
            await _create(bot, chat_id)
        else:
            doc = getattr(pinned, "document", None)
            if not doc or doc.file_name != DB_FILENAME:
                raise RuntimeError(f"Kanalda pin qilingan xabar {DB_FILENAME} emas. Boshqa pinlarni olib tashlang.")
            file_info = await bot.get_file(doc.file_id)
            out = io.BytesIO()
            await bot.download_file(file_info.file_path, out)
            loaded = decode(out.getvalue())
            with _lock:
                _data = loaded
                _version = _saved_version = 0
            _message_id = pinned.message_id
    except Exception as exc:
        load_error = str(exc)
        raise
    load_error = None
    ready.set()


async def flush(bot: Bot, chat_id: int):
    """O'zgarish bo'lsa, kanaldagi bazani yangilaydi."""
    global _saved_version
    if not ready.is_set():
        return
    async with _flush_lock:
        if _version == _saved_version:
            return
        payload, version = _encode()
        media = InputMediaDocument(
            media=BufferedInputFile(payload, filename=DB_FILENAME),
            caption=f"🗄 STT DATABASE — {get_uz_time()}\nO'chirmang va pindan olmang",
        )
        try:
            await bot.edit_message_media(media=media, chat_id=chat_id, message_id=_message_id)
            _saved_version = version
        except TelegramBadRequest as exc:
            if "not found" not in str(exc).lower():
                raise
            await _create(bot, chat_id)  # baza xabari o'chirilgan


async def _daily_backup(bot: Bot, chat_id: int):
    day = get_uz_time()[:10]
    with _lock:
        if _data["meta"].get("last_backup") == day or not _data["users"]:
            return
    payload, _ = _encode()
    await bot.send_document(
        chat_id, BufferedInputFile(payload, filename=f"stt_db_backup_{day}.json.gz"),
        caption=f"💾 Kunlik zaxira — {day}", disable_notification=True,
    )
    with _lock:
        _data["meta"]["last_backup"] = day
        _touch()


async def autosave(bot: Bot, chat_id: int, admin_id: int):
    failures = 0
    warned_size = False
    while True:
        await asyncio.sleep(SAVE_INTERVAL)
        try:
            await _daily_backup(bot, chat_id)
            await flush(bot, chat_id)
            failures = 0
            if not warned_size and len(_encode()[0]) > SIZE_WARNING:
                warned_size = True
                await bot.send_message(admin_id, "⚠️ STT bazasi 15 MB dan oshdi. 20 MB dan keyin bot uni o'qiy olmaydi.")
        except Exception as exc:
            failures += 1
            print(f"DB save error: {exc}")
            if failures == 3:
                try:
                    await bot.send_message(admin_id, f"⚠️ STT bazasi kanalga saqlanmayapti: {exc}", parse_mode=None)
                except Exception:
                    pass


def merge(incoming: dict) -> tuple[int, int]:
    """Import/tiklash: yo'q yozuvlarni qo'shadi. Qayta import qilish xavfsiz."""
    _require_ready()
    new_users = new_audio = 0
    with _lock:
        for uid, user in incoming["users"].items():
            current = _data["users"].get(uid)
            if current is None:
                _data["users"][uid] = user
                new_users += 1
                continue
            if user.get("joined_at"):
                current["joined_at"] = min(current.get("joined_at") or user["joined_at"], user["joined_at"])
            current["audio_count"] = max(current.get("audio_count", 0), user.get("audio_count", 0))
        for file_hash, record in incoming.get("audio_index", {}).items():
            current = _data["audio_index"].get(file_hash)
            if current is None:
                _data["audio_index"][file_hash] = record
                new_audio += 1
            else:
                ids = set(current.get("user_ids", [])) | set(record.get("user_ids", []))
                if record.get("user_id"):
                    ids.add(record["user_id"])
                current["user_ids"] = sorted(ids)
        for key, value in incoming.get("stats", {}).items():
            _data["stats"][key] = max(_data["stats"].get(key, 0), value)
        for day, row in incoming.get("daily_stats", {}).items():
            old = _data["daily_stats"].get(day, {}).get("new_users", 0)
            _data["daily_stats"][day] = {"date": day, "new_users": max(old, row.get("new_users", 0))}
        _touch()
    return new_users, new_audio


# ================= USERS / STATS =================
def update_user(user, added_audio: bool = False) -> bool:
    _require_ready()
    uid = str(user.id)
    now = get_uz_time()
    username = f"@{user.username}" if user.username else "Mavjud emas"
    with _lock:
        record = _data["users"].get(uid)
        is_new = record is None
        if is_new:
            record = _data["users"][uid] = {
                "id": uid, "joined_at": now, "audio_count": 0, "last_audio_time": "Hali yubormagan",
            }
            day = _data["daily_stats"].setdefault(now[:10], {"date": now[:10], "new_users": 0})
            day["new_users"] += 1
        record.update(name=user.full_name, username=username, last_active=now)
        if added_audio:
            record["audio_count"] = record.get("audio_count", 0) + 1
            record["last_audio_time"] = now
        _touch()
    return is_new


def _increment(*keys: str):
    _require_ready()
    with _lock:
        for key in keys:
            _data["stats"][key] = _data["stats"].get(key, 0) + 1
        _touch()


def update_stats(file_type: str, output_format: str):
    _increment(
        "total_processed",
        "audio" if file_type == "audio" else "video",
        "format_txt" if output_format == "txt" else "format_chat",
    )


def increment_page_view():
    try:
        _increment("page_views")
    except Exception as exc:
        print(f"Page view error: {exc}")


def get_stats() -> dict[str, Any]:
    with _lock:
        return dict(_data["stats"])


def get_user_count() -> int:
    with _lock:
        return len(_data["users"])


def get_user_ids() -> list[str]:
    with _lock:
        return list(_data["users"])


def get_users_page(limit: int = 50, offset: int = 0) -> list[dict]:
    with _lock:
        users = sorted(_data["users"].values(), key=lambda u: u.get("joined_at", ""), reverse=True)
        return copy.deepcopy(users[offset:offset + limit])


def get_daily_user_growth(limit_days: int = 90) -> list[dict]:
    with _lock:
        days = sorted(_data["daily_stats"])[-limit_days:]
        return [dict(_data["daily_stats"][d]) for d in days]


# ================= AUDIO INDEX =================
def get_audio_index(file_hash: str) -> Optional[dict]:
    with _lock:
        return copy.deepcopy(_data["audio_index"].get(file_hash))


def save_audio_index(file_hash: str, data: dict):
    _require_ready()
    with _lock:
        record = _data["audio_index"].setdefault(file_hash, {})
        ids = set(record.get("user_ids", []))
        ids.update(str(x) for x in (record.get("user_id"), data.get("user_id")) if x)
        record.update(data, file_hash=file_hash, updated_at=get_uz_time(), user_ids=sorted(ids))
        _touch()


def get_user_transcripts(user_id: str) -> list[dict]:
    uid = str(user_id)
    with _lock:
        rows = [
            {"id": h, **copy.deepcopy(r)}
            for h, r in _data["audio_index"].items()
            if r.get("user_id") == uid or uid in r.get("user_ids", [])
        ]
    rows.sort(key=lambda x: x.get("created_at", ""), reverse=True)
    return rows


def get_transcript_by_id(key: str) -> Optional[dict]:
    """`key` — hashning boshi (callback_data 64 baytdan oshmasligi uchun)."""
    if len(key) < 32:
        return None
    with _lock:
        for file_hash, record in _data["audio_index"].items():
            if file_hash.startswith(key):
                return copy.deepcopy(record)
    return None
