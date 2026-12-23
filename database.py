"""Telegram kanalidagi ma'lumotlar bazasi (Firebase o'rniga).

DB kanali (maxfiy, bot admin bo'lishi shart):
  stt_manifest.json.gz          pin qilingan. Sozlamalar, statistika, kunlik statistika,
                                fayl ko'rsatkichlari, zaxiralar ro'yxati.
  stt_users.json.gz             barcha foydalanuvchilar (ism, qo'shilgan vaqt, faollik, sanoqlar).
  stt_shard_XX.json.gz  (x256)  audio indeks. XX = SHA-256 hashning boshidagi 2 ta hex belgi.
  stt_backup_YYYY-MM-DD.json.gz kunlik to'liq zaxira. Oxirgi 7 tasi saqlanadi.

Bot API xabarni message_id bo'yicha o'qib bera olmaydi. Shuning uchun har bir
fayl uchun message_id (almashtirish/o'chirish uchun) va file_id (yuklab olish
uchun) saqlanadi.
"""
from __future__ import annotations

import asyncio
import copy
import gzip
import io
import json
import re
import threading
from collections import OrderedDict
from typing import Any, Optional

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramRetryAfter
from aiogram.types import BufferedInputFile, InputMediaDocument

from utils import get_uz_time

SCHEMA = 2
SHARD_PREFIXES = [f"{i:02x}" for i in range(256)]
MANIFEST_NAME = "stt_manifest.json.gz"
USERS_NAME = "stt_users.json.gz"
SAVE_INTERVAL = 10
SHARD_CACHE_MAX = 32  # xotirada bir vaqtda turadigan shardlar soni (RAM chegarasi)
WARN_BYTES = 15 * 1024 * 1024  # Bot API 20 MB dan katta faylni yuklab bermaydi
BACKUPS_KEEP = 7
DAILY_KEEP = 400
HASH_RE = re.compile(r"[0-9a-f]{64}")

DEFAULT_CONFIG = {
    "default_translation": "orig",
    "default_view": "split",
    "default_format": "txt",
    "maintenance": False,
}
STAT_KEYS = ("total_processed", "audio", "format_txt", "format_html", "format_chat",
             "page_views", "transcripts_delivered")

ready = threading.Event()
load_error: Optional[str] = None

_lock = threading.RLock()  # bot thread yozadi, Streamlit thread o'qiydi
_manifest: dict = {}
_manifest_ptr: dict = {}  # pin qilingan manifest: {"message_id", "file_id"}
_users: dict[str, dict] = {}
_shards: OrderedDict[str, dict] = OrderedDict()  # prefix -> {"prefix", "records": {hash: rec}}, LRU
_dirty_shards: set[str] = set()
_saving_shards: set[str] = set()  # hozir Telegram'ga yozilayotganlar: keshdan chiqarilmaydi
_dirty_users = False
_dirty_manifest = False
_chat_id = 0
_flush_lock: Optional[asyncio.Lock] = None
_shard_lock: Optional[asyncio.Lock] = None


# ================= KODLASH =================
def _encode(obj: Any) -> bytes:
    raw = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return gzip.compress(raw, mtime=0)  # mtime=0: bir xil ma'lumot bir xil bayt


def _decode(raw: bytes) -> Any:
    if raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    return json.loads(raw.decode("utf-8"))


def _fresh_manifest() -> dict:
    return {
        "schema_version": SCHEMA,
        "created_at": get_uz_time(),
        "config": dict(DEFAULT_CONFIG),
        "stats": {k: 0 for k in STAT_KEYS},
        "daily": {},
        "files": {},
        "backups": [],
        "last_backup": None,
    }


def _check_manifest(m: Any) -> dict:
    if not isinstance(m, dict) or m.get("schema_version") != SCHEMA:
        raise RuntimeError("Manifest versiyasi mos emas.")
    m["config"] = {**DEFAULT_CONFIG, **m.get("config", {})}
    m["stats"] = {**{k: 0 for k in STAT_KEYS}, **m.get("stats", {})}
    for key, default in (("daily", {}), ("files", {}), ("backups", []), ("last_backup", None)):
        m.setdefault(key, default)
    return m


def _require() -> None:
    if not ready.is_set():
        raise RuntimeError("Telegram bazasi hali yuklanmagan.")


def _ptr(name: str) -> dict:
    return _manifest["files"].setdefault(name, {})


def _add_user(rec: dict, uid: Any) -> None:
    uid = str(uid)
    ids = rec.setdefault("user_ids", [])
    if uid not in ids:
        ids.append(uid)


def _trim_daily() -> None:
    days = sorted(_manifest["daily"])
    for day in days[:-DAILY_KEEP]:
        del _manifest["daily"][day]


# ================= TELEGRAM YORDAMCHILARI =================
async def _call(fn, *args, **kwargs):
    """Telegram 429 (retry_after) bersa kutib, qayta urinadi."""
    for _ in range(4):
        try:
            return await fn(*args, **kwargs)
        except TelegramRetryAfter as exc:
            await asyncio.sleep(exc.retry_after + 1)
    return await fn(*args, **kwargs)


async def _download(bot: Bot, file_id: str) -> bytes:
    info = await _call(bot.get_file, file_id)
    out = io.BytesIO()
    await _call(bot.download_file, info.file_path, out)
    return out.getvalue()


async def _replace(bot: Bot, name: str, payload: bytes, caption: str, ptr: dict) -> dict:
    """Mavjud xabardagi faylni almashtiradi. Xabar yo'q bo'lsa, yangisini yuboradi."""
    if ptr.get("message_id"):
        try:
            res = await _call(
                bot.edit_message_media,
                media=InputMediaDocument(media=BufferedInputFile(payload, filename=name), caption=caption),
                chat_id=_chat_id, message_id=ptr["message_id"],
            )
            if getattr(res, "document", None):
                return {"message_id": ptr["message_id"], "file_id": res.document.file_id}
        except TelegramBadRequest as exc:
            low = str(exc).lower()
            if not any(s in low for s in ("not found", "to edit", "can't be edited")):
                raise
    msg = await _call(bot.send_document, _chat_id, BufferedInputFile(payload, filename=name),
                      caption=caption, disable_notification=True)
    return {"message_id": msg.message_id, "file_id": msg.document.file_id}


async def _write(bot: Bot, name: str, obj: Any, ptr: dict) -> None:
    payload = _encode(obj)
    if len(payload) > WARN_BYTES:
        print(f"WARNING: {name} hajmi {len(payload)} bayt — 20 MB chegarasiga yaqin")
    ptr.update(await _replace(bot, name, payload, f"🗄 {name} — {get_uz_time()}", ptr))


async def _write_manifest(bot: Bot, manifest: dict) -> None:
    old_id = _manifest_ptr.get("message_id")
    payload = _encode(manifest)
    ptr = await _replace(bot, MANIFEST_NAME, payload,
                         f"🗄 STT MANIFEST — {get_uz_time()}\nO'chirmang va pindan olmang",
                         dict(_manifest_ptr))
    if ptr["message_id"] != old_id:
        await _call(bot.pin_chat_message, _chat_id, ptr["message_id"], disable_notification=True)
    _manifest_ptr.clear()
    _manifest_ptr.update(ptr)


# ================= YUKLASH / SAQLASH =================
async def load(bot: Bot, chat_id: int) -> None:
    """Bazani Telegram'dan o'qiydi. Pin yo'q bo'lsa, yangisini yaratadi."""
    global _chat_id, _flush_lock, _shard_lock, _manifest, _users, load_error
    global _dirty_users, _dirty_manifest
    _flush_lock = asyncio.Lock()
    _shard_lock = asyncio.Lock()
    if ready.is_set():
        return
    try:
        if not chat_id:
            raise RuntimeError("TELEGRAM_DB_CHANNEL_ID sozlanmagan.")
        _chat_id = chat_id
        pinned = (await _call(bot.get_chat, chat_id)).pinned_message

        if pinned is None:
            manifest, users = _fresh_manifest(), {}
            await _write(bot, USERS_NAME, {"users": users}, manifest["files"].setdefault("users", {}))
            _manifest_ptr.clear()
            await _write_manifest(bot, manifest)
        else:
            doc = pinned.document
            if doc is None or doc.file_name != MANIFEST_NAME:
                raise RuntimeError(f"Kanalda pin qilingan xabar {MANIFEST_NAME} emas. Boshqa xabarni pindan oling.")
            manifest = _check_manifest(_decode(await _download(bot, doc.file_id)))
            _manifest_ptr.clear()
            _manifest_ptr.update({"message_id": pinned.message_id, "file_id": doc.file_id})
            uptr = manifest["files"].get("users")
            if uptr and uptr.get("file_id"):
                users = _decode(await _download(bot, uptr["file_id"]))["users"]
            elif uptr:
                raise RuntimeError("users fayli ko'rsatkichi buzilgan.")
            else:
                users = {}

        with _lock:
            _manifest = manifest
            _users = users
            _shards.clear()
            _dirty_shards.clear()
            _dirty_users = False
            _dirty_manifest = False
        load_error = None
        ready.set()
    except Exception as exc:
        load_error = str(exc)
        raise


def _evict_shards(keep: str) -> None:
    """Keshdan eng kam ishlatilgan, o'zgarmagan shardlarni chiqaradi.
    O'zgargan shard va hozir yuklangan (`keep`) shard hech qachon chiqarilmaydi."""
    while len(_shards) > SHARD_CACHE_MAX:
        victim = next((p for p in _shards
                       if p != keep and p not in _dirty_shards and p not in _saving_shards), None)
        if victim is None:
            break
        del _shards[victim]


async def release_cache() -> None:
    """Bot bo'sh turganda saqlab bo'lingan shardlarni xotiradan chiqaradi."""
    if not ready.is_set():
        return
    async with _flush_lock:
        with _lock:
            for prefix in [p for p in _shards if p not in _dirty_shards]:
                del _shards[prefix]


async def _shard(bot: Bot, prefix: str) -> dict:
    with _lock:
        if prefix in _shards:
            _shards.move_to_end(prefix)
            return _shards[prefix]
    async with _shard_lock:
        with _lock:
            if prefix in _shards:
                _shards.move_to_end(prefix)
                return _shards[prefix]
            ptr = _manifest["files"].get(f"shard_{prefix}", {})
        if ptr.get("file_id"):
            obj = _decode(await _download(bot, ptr["file_id"]))
        else:
            obj = {"prefix": prefix, "records": {}}
        obj.setdefault("records", {})
        with _lock:
            _shards[prefix] = obj
            _evict_shards(keep=prefix)
        return obj


async def flush(bot: Bot) -> None:
    """Faqat o'zgargan qismlarni Telegram'da yangilaydi."""
    global _dirty_shards, _dirty_users, _dirty_manifest
    if not ready.is_set():
        return
    async with _flush_lock:
        with _lock:
            if not (_dirty_shards or _dirty_users or _dirty_manifest):
                return
            shards = {p: copy.deepcopy(_shards[p]) for p in _dirty_shards}
            users = copy.deepcopy(_users) if _dirty_users else None
            _saving_shards.update(shards)
            _dirty_shards = set()
            _dirty_users = False
            _dirty_manifest = False
        try:
            for prefix, obj in shards.items():
                await _write(bot, f"stt_shard_{prefix}.json.gz", obj, _ptr(f"shard_{prefix}"))
            if users is not None:
                await _write(bot, USERS_NAME, {"users": users}, _ptr("users"))
            with _lock:
                snapshot = copy.deepcopy(_manifest)
            await _write_manifest(bot, snapshot)
            with _lock:
                _saving_shards.clear()
                _evict_shards(keep="")  # saqlangach, endi o'zgarmagan shardlarni chiqarish mumkin
        except Exception:
            with _lock:
                _saving_shards.clear()
                _dirty_shards |= set(shards)
                _dirty_users = _dirty_users or users is not None
                _dirty_manifest = True
            raise


async def autosave(bot: Bot, admin_id: int) -> None:
    failures = 0
    while True:
        await asyncio.sleep(SAVE_INTERVAL)
        try:
            await flush(bot)
            await daily_backup(bot)
            failures = 0
        except Exception as exc:
            failures += 1
            print(f"DB save error: {exc}")
            if failures == 3:
                try:
                    await bot.send_message(admin_id, f"⚠️ STT bazasi saqlanmayapti: {exc}", parse_mode=None)
                except Exception:
                    pass


# ================= FOYDALANUVCHILAR / STATISTIKA =================
def update_user(user, added_audio: bool = False) -> bool:
    """Foydalanuvchini yangilaydi. Yangi bo'lsa True qaytaradi."""
    global _dirty_users, _dirty_manifest
    _require()
    uid = str(user.id)
    now = get_uz_time()
    day = now[:10]
    with _lock:
        rec = _users.get(uid)
        is_new = rec is None
        if is_new:
            rec = _users[uid] = {
                "id": uid, "joined_at": now, "audio_count": 0,
                "transcript_count": 0, "last_audio_time": "Hali yubormagan",
            }
            _manifest["daily"].setdefault(day, {"date": day, "new_users": 0})["new_users"] += 1
            _trim_daily()
        rec.update(
            name=user.full_name,
            username=f"@{user.username}" if user.username else "Mavjud emas",
            last_active=now,
        )
        if added_audio:
            rec["audio_count"] = rec.get("audio_count", 0) + 1
            rec["last_audio_time"] = now
        _dirty_users = True
        _dirty_manifest = True
    return is_new


def get_lang(user_id: Any) -> str:
    with _lock:
        return _users.get(str(user_id), {}).get("lang") or "uz"


def set_lang(user_id: Any, lang: str) -> None:
    global _dirty_users
    _require()
    with _lock:
        rec = _users.get(str(user_id))
        if rec is not None:
            rec["lang"] = lang
            _dirty_users = True


def record_transcript(user_id: Any) -> None:
    """Foydalanuvchiga transkript yetkazilganda chaqiriladi."""
    global _dirty_users
    _require()
    with _lock:
        rec = _users.get(str(user_id))
        if rec:
            rec["transcript_count"] = rec.get("transcript_count", 0) + 1
            rec["last_active"] = get_uz_time()
            _dirty_users = True
    bump_stats("transcripts_delivered")


def bump_stats(*keys: str) -> None:
    global _dirty_manifest
    _require()
    with _lock:
        for key in keys:
            _manifest["stats"][key] = _manifest["stats"].get(key, 0) + 1
        _dirty_manifest = True


def increment_page_view() -> None:
    try:
        bump_stats("page_views")
    except Exception as exc:
        print(f"Page view error: {exc}")


def get_stats() -> dict[str, Any]:
    with _lock:
        return dict(_manifest.get("stats", {}))


def get_config() -> dict:
    with _lock:
        return dict(_manifest.get("config", DEFAULT_CONFIG))


def set_config(key: str, value: Any) -> None:
    global _dirty_manifest
    _require()
    with _lock:
        _manifest["config"][key] = value
        _dirty_manifest = True


def get_user_count() -> int:
    with _lock:
        return len(_users)


def get_user_ids() -> list[str]:
    with _lock:
        return list(_users)


def get_users_page(limit: int = 50, offset: int = 0) -> list[dict]:
    with _lock:
        rows = sorted(_users.values(), key=lambda u: u.get("joined_at", ""), reverse=True)
        return copy.deepcopy(rows[offset:offset + limit])


def get_daily_user_growth(limit_days: int = 90) -> list[dict]:
    with _lock:
        days = sorted(_manifest.get("daily", {}))[-limit_days:]
        return [dict(_manifest["daily"][d]) for d in days]


# ================= AUDIO INDEKS (SHARD) =================
async def get_audio_index(bot: Bot, file_hash: str) -> Optional[dict]:
    _require()
    shard = await _shard(bot, file_hash[:2])
    with _lock:
        rec = shard["records"].get(file_hash)
        return copy.deepcopy(rec) if rec else None


async def save_audio(bot: Bot, file_hash: str, fields: dict, user_id: Any = None) -> None:
    _require()
    shard = await _shard(bot, file_hash[:2])
    now = get_uz_time()
    with _lock:
        rec = shard["records"].setdefault(
            file_hash, {"hash": file_hash, "created_at": now, "user_ids": [], "use_count": 0})
        rec.update(fields)
        rec["updated_at"] = now
        if user_id is not None:
            _add_user(rec, user_id)
        _dirty_shards.add(file_hash[:2])


async def reuse_audio(bot: Bot, file_hash: str, user_id: Any) -> None:
    """Keshdan foydalanilganda: sanoq va oxirgi foydalanish vaqti yangilanadi."""
    shard = await _shard(bot, file_hash[:2])
    with _lock:
        rec = shard["records"].get(file_hash)
        if rec is None:
            return
        rec["use_count"] = rec.get("use_count", 0) + 1
        rec["last_used_at"] = get_uz_time()
        _add_user(rec, user_id)
        _dirty_shards.add(file_hash[:2])


async def find_audio(bot: Bot, key: str) -> Optional[dict]:
    """Hash boshidagi belgilar bo'yicha topadi (callback_data uchun qisqa kalit)."""
    key = key.lower()
    if len(key) < 2 or not re.fullmatch(r"[0-9a-f]+", key):
        return None
    shard = await _shard(bot, key[:2])
    with _lock:
        for h, rec in shard["records"].items():
            if h.startswith(key):
                return copy.deepcopy(rec)
    return None


async def user_audio(bot: Bot, user_id: Any) -> list[dict]:
    uid = str(user_id)
    rows = []
    for prefix in SHARD_PREFIXES:
        shard = await _shard(bot, prefix)
        with _lock:
            rows += [{**copy.deepcopy(r), "id": r["hash"]}
                     for r in shard["records"].values() if uid in r.get("user_ids", [])]
    rows.sort(key=lambda r: r.get("last_used_at") or r.get("created_at", ""), reverse=True)
    return rows


# ================= ZAXIRA / IMPORT =================
async def export_all(bot: Bot) -> dict:
    _require()
    records: dict[str, dict] = {}
    for prefix in SHARD_PREFIXES:
        shard = await _shard(bot, prefix)
        with _lock:
            records.update(copy.deepcopy(shard["records"]))
    with _lock:
        return {
            "format": "stt-backup",
            "schema_version": SCHEMA,
            "created_at": get_uz_time(),
            "config": copy.deepcopy(_manifest["config"]),
            "stats": copy.deepcopy(_manifest["stats"]),
            "daily": copy.deepcopy(_manifest["daily"]),
            "users": copy.deepcopy(_users),
            "records": records,
        }


def encode_backup(data: dict) -> bytes:
    return _encode(data)


def decode_backup(raw: bytes) -> dict:
    """Yangi zaxira yoki eski Firebase eksporti (`audio_index`) formatini qabul qiladi."""
    data = _decode(raw)
    if not isinstance(data, dict) or "users" not in data:
        raise ValueError("Bu STT zaxira fayli emas.")
    if "records" in data:
        return data
    if "audio_index" not in data:
        raise ValueError("Noma'lum zaxira formati.")
    records = {}
    for h, rec in data["audio_index"].items():
        rec = dict(rec)
        if not rec.get("user_ids") and rec.get("user_id"):
            rec["user_ids"] = [str(rec["user_id"])]
        records[h] = rec
    return {
        "users": data.get("users", {}),
        "stats": data.get("stats", {}),
        "daily": data.get("daily_stats", {}),
        "config": data.get("config", {}),
        "records": records,
    }


async def import_backup(bot: Bot, data: dict) -> tuple[int, int]:
    """Yo'q yozuvlarni qo'shadi. Qayta import qilish xavfsiz (dublikat bo'lmaydi)."""
    global _dirty_users, _dirty_manifest
    _require()
    new_users = new_records = 0
    with _lock:
        for uid, u in data.get("users", {}).items():
            cur = _users.get(str(uid))
            if cur is None:
                _users[str(uid)] = {**u, "id": str(uid)}
                new_users += 1
            else:
                joined = [v for v in (cur.get("joined_at"), u.get("joined_at")) if v]
                if joined:
                    cur["joined_at"] = min(joined)
                for k in ("audio_count", "transcript_count"):
                    cur[k] = max(cur.get(k, 0), u.get(k, 0))
        for k, v in data.get("stats", {}).items():
            if isinstance(v, (int, float)):
                _manifest["stats"][k] = max(_manifest["stats"].get(k, 0), v)
        for day, row in data.get("daily", {}).items():
            old = _manifest["daily"].get(day, {}).get("new_users", 0)
            _manifest["daily"][day] = {"date": day, "new_users": max(old, row.get("new_users", 0))}
        _trim_daily()
        _dirty_users = True
        _dirty_manifest = True

    for h, rec in data.get("records", {}).items():
        if not HASH_RE.fullmatch(h):
            continue
        shard = await _shard(bot, h[:2])
        with _lock:
            cur = shard["records"].get(h)
            if cur is None:
                shard["records"][h] = {**rec, "hash": h}
                new_records += 1
            else:
                for uid in rec.get("user_ids", []):
                    _add_user(cur, uid)
                cur["use_count"] = max(cur.get("use_count", 0), rec.get("use_count", 0))
            _dirty_shards.add(h[:2])
    return new_users, new_records


async def daily_backup(bot: Bot) -> bool:
    global _dirty_manifest
    _require()
    today = get_uz_time()[:10]
    with _lock:
        if _manifest.get("last_backup") == today or not _users:
            return False
    data = await export_all(bot)
    name = f"stt_backup_{today}.json.gz"
    msg = await _call(bot.send_document, _chat_id, BufferedInputFile(_encode(data), filename=name),
                      caption=f"💾 Kunlik zaxira — {today}", disable_notification=True)
    with _lock:
        _manifest["backups"].append({"date": today, "message_id": msg.message_id, "file_id": msg.document.file_id})
        old = _manifest["backups"][:-BACKUPS_KEEP]
        _manifest["backups"] = _manifest["backups"][-BACKUPS_KEEP:]
        _manifest["last_backup"] = today
        _dirty_manifest = True
    for item in old:
        try:
            await _call(bot.delete_message, _chat_id, item["message_id"])
        except Exception:
            pass
    return True
