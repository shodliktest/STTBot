from __future__ import annotations

import asyncio
import ctypes
import gc
import glob
import hashlib
import json
import re
import sys
import time
from pathlib import Path
from typing import Any

from aiogram import Bot, Dispatcher, F, types
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import BufferedInputFile
from aiogram.utils.keyboard import InlineKeyboardBuilder


import bigfile
import database
import messages
import groq_stt
import translator
import ram
import user_list
from config import BOT_TOKEN, ADMIN_ID, WHISPER_MODEL, ARCHIVE_CHANNEL_ID, RAM_LIMIT_MB, GROQ_MODEL, BIG_LIMIT_MB
from html_export import HTML_VERSION, build_html, clean_segments, stamp
from pdf_export import build_pdf
from telegram_storage import TelegramStorage
from utils import get_uz_time, clean_text, delete_temp_files, split_html_text
from keyboards import (
    get_main_menu, get_lang_kb, get_tr_kb, get_split_kb, get_format_kb,
    get_admin_kb, get_list_format_kb, get_contact_kb,
    get_transcripts_pagination_kb, get_transcript_format_kb,
    get_user_list_pagination_kb,
)
from messages import (
    DEFAULT_LANG, LANGS, TARGETS, t, every, get_new_user_admin_msg, get_pechat_html,
)

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()
storage = TelegramStorage(bot, ARCHIVE_CHANNEL_ID)  # audio va transkriptlar arxivi


class UserStates(StatesGroup):
    waiting_for_contact_msg = State()


class AdminStates(StatesGroup):
    waiting_for_bc = State()
    waiting_for_user_id_ts = State()


class NoSpeech(Exception):
    pass


class NoAudio(Exception):
    """Faylda ovoz yo'lagi yo'q yoki uni o'qib bo'lmadi."""


JobKey = tuple[int, int]  # (chat_id, audio xabari ID) — har bir audio alohida sessiya

# Bir vaqtda bitta transkripsiya: Community Cloud RAM uchun ataylab.
# asyncio.Lock FIFO: navbat tartibi queue_order bilan mos keladi.
process_lock = asyncio.Lock()
render_slots = asyncio.Semaphore(2)    # tarjima va PDF/HTML tayyorlash
queue_order: list[JobKey] = []         # navbatda turganlar (birinchisi keyingi)
queued_msgs: dict[JobKey, types.Message] = {}
JOB_TIMEOUT = 15 * 60                  # bitta audio uchun maksimal vaqt (sekund)
SENTENCE_END = re.compile(r"[.!?…؟。][\"'»”)\]]*$")
SENTENCE_LIMIT = 600                   # tinish belgisiz matn shu uzunlikda kesiladi
SENTENCE_PAUSE = 3.0                   # sekund; bundan uzun jimlik gapni tugatadi
RENDER_TIMEOUT = 10 * 60               # tarjima + fayl tayyorlash + yuborish
user_data: dict[JobKey, dict[str, Any]] = {}

# ---------------- RAM avto-tozalash ----------------
CLEAN_INTERVAL = 60            # tozalovchi necha sekundda bir ishlaydi
IDLE_SECONDS = 10 * 60         # shuncha vaqt audio bo'lmasa, baza keshi ham bo'shatiladi
SESSION_TTL = 30 * 60          # format tanlanmay qolgan audio ma'lumoti saqlanadigan vaqt
TEMP_PATTERN = "/tmp/stt_*"    # vaqtinchalik audio fayllari
WORKER = str(Path(__file__).with_name("whisper_worker.py"))
_last_job = time.monotonic()


def reset_runtime() -> None:
    """Bot qayta ishga tushganda (yangi event loop) asyncio obyektlarini yangilaydi."""
    global process_lock, render_slots
    process_lock = asyncio.Lock()
    render_slots = asyncio.Semaphore(2)
    queue_order.clear()
    queued_msgs.clear()
    user_data.clear()
    bigfile.reset()


def free_memory() -> None:
    """Keraksiz obyektlarni yig'adi va bo'shagan xotirani tizimga qaytaradi (Linux)."""
    gc.collect()
    try:
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except (OSError, AttributeError):
        pass


def memory_mb() -> int:
    try:
        with open("/proc/self/status") as f:
            return next(int(line.split()[1]) // 1024 for line in f if line.startswith("VmRSS:"))
    except (OSError, StopIteration):
        return 0


async def cleanup_once() -> None:
    now = time.monotonic()
    for key, session in list(user_data.items()):
        if now - session.get("ts", now) > SESSION_TTL:
            user_data.pop(key, None)
    if process_lock.locked() or queue_order:
        return  # ish ketayotganda fayllarga tegilmaydi
    delete_temp_files(*glob.glob(TEMP_PATTERN))  # uzilib qolgan ishlardan qolgan fayllar
    if now - _last_job >= IDLE_SECONDS:
        await database.release_cache()
        free_memory()


async def cleanup_loop() -> None:
    while True:
        try:
            await cleanup_once()
        except Exception as e:
            print(f"Cleanup error: {e}")
        await asyncio.sleep(CLEAN_INTERVAL)


def get_file_hash(filepath: str) -> str:
    h = hashlib.sha256()
    with open(filepath, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()




def split_sentences(rows: list[dict]) -> list[dict]:
    """Bitta Whisper bo'lagi ichida gap tugasa, so'z vaqtlari bo'yicha o'sha joydan bo'ladi."""
    out: list[dict] = []
    for row in rows:
        words = row["words"]
        if not words or "".join(w["w"] for w in words).split() != row["text"].split():
            out.append(row)
            continue
        first = 0
        for i, word in enumerate(words):
            last = i == len(words) - 1
            if not (last or SENTENCE_END.search(word["w"].strip())):
                continue
            part = words[first:i + 1]
            out.append(dict(row, words=part, text="".join(w["w"] for w in part).strip(),
                            start=row["start"] if first == 0 else part[0]["s"],
                            end=row["end"] if last else part[-1]["e"]))
            first = i + 1
    return out


def merge_sentences(rows: list[dict]) -> list[dict]:
    """Whisper bo'laklarini to'liq gaplarga birlashtiradi (vaqt va so'zlar saqlanadi).

    Gap tinish belgisi bilan tugaydi. Tinish belgisi bo'lmasa, uzun pauza yoki uzunlik chegarasida kesiladi.
    """
    merged: list[dict] = []
    cur = None
    for row in rows:
        if cur and (row["start"] - cur["end"] > SENTENCE_PAUSE
                    or len(cur["text"]) + len(row["text"]) > SENTENCE_LIMIT):
            merged.append(cur)
            cur = None
        if cur is None:
            cur = dict(row, words=list(row["words"]), has_words=bool(row["words"]))
        else:
            cur["text"] += " " + row["text"]
            cur["end"] = row["end"]
            cur["words"] += row["words"]
            cur["has_words"] = cur["has_words"] and bool(row["words"])
        if SENTENCE_END.search(cur["text"]):
            merged.append(cur)
            cur = None
    if cur:
        merged.append(cur)
    for row in merged:
        if not row.pop("has_words"):  # so'z vaqtlari to'liq bo'lmasa, butun gap birga yonadi
            row["words"] = []
    return merged


async def build_segments(segments: list[dict], tr_lang: str, source: str | None = None) -> tuple[list[dict], int]:
    """`tr` maydoniga tarjima qo'shadi. Qaytaradi: (qatorlar, tarjima topilmagan gaplar soni).
    Har bir qator to'liq gap. Arxivda faqat asl transkript saqlanadi."""
    rows = clean_segments(segments)
    if tr_lang not in TARGETS:
        return rows, 0
    rows = merge_sentences(split_sentences(rows))
    texts = [" ".join(row["text"].split()) for row in rows]
    translated, failed = await translator.translate_many(texts, tr_lang, source)
    for row, text in zip(rows, translated):
        row["tr"] = text
    return rows, failed


def chat_html_parts(rows: list[dict], view: str) -> str:
    blocks = []
    for row in rows:
        head = f"<b>[{stamp(row['start'])}]</b> " if view == "split" else ""
        block = head + clean_text(row["text"])
        if row["tr"]:
            block += f"\n└ <i>{clean_text(row['tr'])}</i>"
        blocks.append(block)
    return "\n\n".join(blocks)


def language_name(lang: str, code: str | None) -> str:
    if not code:
        return ""
    return t(lang, f"l_{code}") if code in TARGETS else code.upper()


def file_title(name: str) -> str:
    return Path(name or "Audio").stem[:80] or "Audio"


async def _send_bytes(chat_id: int, reply_to: int | None, raw: bytes, filename: str, caption: str):
    await bot.send_document(
        chat_id=chat_id, document=BufferedInputFile(raw, filename=filename),
        caption=caption, reply_to_message_id=reply_to, parse_mode="HTML",
    )


async def _send_chat(chat_id: int, reply_to: int | None, full_html: str):
    for chunk in split_html_text(full_html):
        try:
            await bot.send_message(chat_id, chunk, parse_mode="HTML", reply_to_message_id=reply_to)
        except Exception:
            await bot.send_message(chat_id, clean_text(chunk), reply_to_message_id=reply_to)
        await asyncio.sleep(0.8)


# ================= FOYDALANUVCHI MENYUSI =================
@dp.message(Command("start"))
async def cmd_start(m: types.Message):
    try:
        is_new = database.update_user(m.from_user, False)
        lang = database.get_lang(m.from_user.id)
        if is_new:
            try:
                u_link = f"@{m.from_user.username}" if m.from_user.username else "Mavjud emas"
                msg = get_new_user_admin_msg(m.from_user.full_name, m.from_user.id, u_link, get_uz_time())
                await bot.send_message(ADMIN_ID, msg, parse_mode="HTML")
            except Exception as e:
                print(f"new user notify error: {e}")
        await database.flush(bot)
        await m.answer(t(lang, "welcome", name=clean_text(m.from_user.first_name)),
                       reply_markup=get_main_menu(m.from_user.id, lang), parse_mode="HTML")
        if is_new:
            await m.answer("🌐 Tilni tanlang / Выберите язык / Choose a language:", reply_markup=get_lang_kb())
    except Exception as e:
        await m.answer(t(DEFAULT_LANG, "db_error"))
        print(f"start error: {e}")


@dp.message(Command("lang"))
@dp.message(F.text.in_(every("menu_lang")))
async def lang_menu(m: types.Message):
    await m.answer(t(database.get_lang(m.from_user.id), "choose_lang"), reply_markup=get_lang_kb())


@dp.callback_query(F.data.startswith("lang:"))
async def set_language(call: types.CallbackQuery):
    lang = call.data.split(":", 1)[1]
    if lang not in LANGS:
        await call.answer()
        return
    database.update_user(call.from_user, False)
    database.set_lang(call.from_user.id, lang)
    await call.answer()
    await call.message.delete()
    await call.message.answer(t(lang, "lang_saved"), reply_markup=get_main_menu(call.from_user.id, lang))
    await database.flush(bot)


@dp.message(F.text.in_(every("menu_start")))
async def start_hint(m: types.Message):
    await m.answer(t(database.get_lang(m.from_user.id), "send_audio"))


@dp.message(F.text.in_(every("menu_help")))
async def help_handler(m: types.Message):
    await m.answer(t(database.get_lang(m.from_user.id), "help"), parse_mode="HTML")


@dp.message(F.text.in_(every("menu_contact")))
async def contact_h(m: types.Message):
    lang = database.get_lang(m.from_user.id)
    await m.answer(t(lang, "contact_prompt"), reply_markup=get_contact_kb(lang), parse_mode="HTML")


@dp.message(F.text.in_(every("menu_site")))
async def web_h(m: types.Message):
    lang = database.get_lang(m.from_user.id)
    kb = InlineKeyboardBuilder()
    kb.button(text=t(lang, "web_btn"), url="https://shodlikai.github.io/new_3/dastur.html", style="primary")
    await m.answer(t(lang, "web_prompt"), reply_markup=kb.as_markup())


@dp.callback_query(F.data == "msg_to_admin")
async def feedback_init(call: types.CallbackQuery, state: FSMContext):
    await state.set_state(UserStates.waiting_for_contact_msg)
    await call.message.answer(t(database.get_lang(call.from_user.id), "write_msg"), parse_mode="HTML")
    await call.answer()


@dp.message(UserStates.waiting_for_contact_msg)
async def feedback_done(m: types.Message, state: FSMContext):
    await state.clear()
    lang = database.get_lang(m.from_user.id)
    text = m.text or "(matn emas)"
    admin_msg = (
        f"📩 <b>YANGI MUROJAAT:</b>\n\n"
        f"👤 Kimdan: {clean_text(m.from_user.full_name)}\n"
        f"🆔 <b>ID:</b> <code>{m.from_user.id}</code>\n"
        f"📝 Xabar:\n{clean_text(text)}"
    )
    try:
        await bot.send_message(ADMIN_ID, admin_msg, parse_mode="HTML")
        await m.answer(t(lang, "feedback_sent"))
    except Exception as e:
        print(f"feedback error: {e}")
        await m.answer(t(lang, "feedback_error"))


def _is_backup_file(m: types.Message) -> bool:
    name = m.document.file_name if m.document else None
    return bool(name and re.fullmatch(r"stt_(backup|import).*\.json(\.gz)?", name))


@dp.message(F.chat.id == ADMIN_ID, _is_backup_file)
async def import_backup_handler(m: types.Message):
    """Admin zaxira faylini yuborsa, yo'q yozuvlar bazaga qo'shiladi."""
    try:
        data = database.decode_backup(await storage.download_file_id(m.document.file_id))
        users, records = await database.import_backup(bot, data)
        await database.flush(bot)
        await m.answer(f"✅ Import tugadi.\nYangi userlar: {users}\nYangi audio yozuvlar: {records}")
    except Exception as e:
        await m.answer(f"❌ Import xatosi: {e}")


def _is_user_list_file(m: types.Message) -> bool:
    name = m.document.file_name if m.document else None
    return bool(name and name.lower().endswith(".txt"))


@dp.message(F.chat.id == ADMIN_ID, _is_user_list_file)
async def import_user_list_handler(m: types.Message):
    """Admin 'Foydalanuvchilar ro'yxati' matnini .txt hujjat qilib yuborsa, userlarni bazaga qo'shadi."""
    try:
        raw = await storage.download_file_id(m.document.file_id)
        text = raw.decode("utf-8", errors="replace")
        if not user_list.is_user_list(text):
            await m.answer("❌ Bu foydalanuvchilar ro'yxati emas.")
            return
        data, skipped = user_list.parse_user_list(text)
        new_users, _ = await database.import_backup(bot, data)
        await database.flush(bot)
        await m.answer(
            f"✅ Ro'yxat import qilindi.\n"
            f"Ro'yxatda: {len(data['users'])} ta user\n"
            f"Yangi qo'shildi: {new_users} ta\n"
            f"O'qib bo'lmagan qator: {skipped} ta")
    except Exception as e:
        await m.answer(f"❌ Import xatosi: {e}")


@dp.message(F.chat.id == ADMIN_ID, F.reply_to_message)
async def admin_reply_to_user(m: types.Message):
    orig = m.reply_to_message.text or m.reply_to_message.caption or ""
    match = re.search(r"ID:\s*(\d+)", orig)
    if not match:
        return
    try:
        uid = int(match.group(1))
        head = t(database.get_lang(uid), "admin_reply")
        await bot.send_message(uid, f"{head}\n\n{clean_text(m.text or '')}", parse_mode="HTML")
        await m.answer("✅ Javob yuborildi.")
    except Exception as e:
        await m.answer(f"❌ Yetkazib bo'lmadi: {e}")


# ================= 1-BOSQICH: AUDIO -> MATN (navbat bilan) =================
def _queue_text(key: JobKey, lang: str) -> str:
    if key in queue_order:
        pos = queue_order.index(key) + 1
        busy = t(lang, "queue_busy" if process_lock.locked() else "queue_near")
        return f"{t(lang, 'queue_pos', pos=pos)}\n{busy}"
    return t(lang, "starting")


async def _refresh_queue() -> None:
    """Navbatdagi har bir foydalanuvchi xabaridagi o'rinni yangilaydi."""
    for key in list(queue_order):
        msg = queued_msgs.get(key)
        data = user_data.get(key)
        if msg is None:
            continue
        try:
            await msg.edit_text(_queue_text(key, data["lang"] if data else DEFAULT_LANG), parse_mode="HTML")
        except Exception:
            pass


MEDIA_EXTENSIONS = (".mp3", ".m4a", ".aac", ".wav", ".ogg", ".oga", ".opus", ".flac", ".amr", ".wma",
                    ".mp4", ".mov", ".mkv", ".webm", ".avi", ".3gp", ".m4v")
MAX_DOWNLOAD = 20 * 1024 * 1024  # Bot API: bot bundan katta faylni yuklab ololmaydi
MAX_FILE = BIG_LIMIT_MB * 1024 * 1024 if bigfile.enabled() else MAX_DOWNLOAD
messages.MAX_MB = MAX_FILE // (1024 * 1024)
BIG_JOB_TIMEOUT = 45 * 60              # 20 MB dan katta fayl uchun
CHUNK_BYTES = 10 * 1024 * 1024         # bundan katta MP3 Groq uchun bo'laklanadi (limit 25 MB)
CHUNK_SECONDS = 600


def _is_media_document(m: types.Message) -> bool:
    doc = m.document
    if not doc:
        return False
    if (doc.mime_type or "").startswith(("audio/", "video/")):
        return True
    return (doc.file_name or "").lower().endswith(MEDIA_EXTENSIONS)


@dp.message(F.audio | F.voice | F.video | F.video_note)
@dp.message(_is_media_document)
async def handle_audio_file(m: types.Message):
    media = m.audio or m.voice or m.video or m.video_note or m.document
    lang = database.get_lang(m.from_user.id)
    if database.get_config().get("maintenance") and m.from_user.id != ADMIN_ID:
        await m.answer(t(lang, "maintenance"))
        return
    if media.file_size and media.file_size > MAX_FILE:
        await m.answer(t(lang, "too_big"), parse_mode="HTML")
        return

    # Audio va ovozli xabar o'z holicha ishlatiladi, qolganidan ffmpeg bilan ovoz ajratiladi.
    big = (media.file_size or 0) > MAX_DOWNLOAD  # MTProto bilan olinadi va yengil MP3 qilinadi
    convert = big or not (m.audio or m.voice)
    default_name = "Voice_Message" if m.voice else "Video" if (m.video or m.video_note) else "Audio"
    mime = "audio/mpeg" if convert else getattr(media, "mime_type", None) or ("audio/mpeg" if m.audio else "audio/ogg")
    database.update_user(m.from_user, True)
    key: JobKey = (m.chat.id, m.message_id)
    data = user_data[key] = {
        "fid": media.file_id, "mid": m.message_id, "lang": lang,
        "uname": f"@{m.from_user.username}" if m.from_user.username else m.from_user.full_name,
        "audio_name": getattr(media, "file_name", None) or default_name,
        "is_voice": bool(m.voice), "big": big, "chat_id": m.chat.id, "ts": time.monotonic(),
        "convert": convert, "mime": mime,
        "audio_fid": None if convert else media.file_id,  # HTML pleer uchun audio
        "segments": None, "language": None, "tr_lang": None, "view": None, "busy": False,
    }
    await run_transcription(m, key, data)


async def run_transcription(m: types.Message, key: JobKey, data: dict):
    global _last_job
    lang = data["lang"]
    queue_order.append(key)
    try:
        wait_msg = await m.answer(_queue_text(key, lang), parse_mode="HTML")
    except Exception as e:  # user botni bloklagan va h.k.: navbatda "arvoh" qolmasin
        print(f"Queue message failed: {key}: {e}")
        queue_order.remove(key)
        user_data.pop(key, None)
        return
    queued_msgs[key] = wait_msg
    a_path = f"/tmp/stt_{key[0]}_{key[1]}.bin"
    mp3_path = f"/tmp/stt_{key[0]}_{key[1]}.mp3"
    failure = None
    try:
        async with process_lock:
            # Navbatdan chiqdi: endi bu xabar progress xabariga aylanadi.
            queue_order.remove(key)
            queued_msgs.pop(key, None)
            await _refresh_queue()
            await asyncio.wait_for(_prepare(key[0], data, wait_msg, a_path), timeout=BIG_JOB_TIMEOUT if data["big"] else JOB_TIMEOUT)
    except asyncio.TimeoutError:
        print(f"Job timeout: {key}")
        failure = "timeout"
    except NoSpeech:
        failure = "no_speech"
    except NoAudio:
        failure = "no_audio"
    except Exception as e:
        print(f"Processing error: {e}")
        failure = "error"
    finally:
        if key in queue_order:
            queue_order.remove(key)
        queued_msgs.pop(key, None)
        delete_temp_files(a_path, mp3_path)
        _last_job = time.monotonic()
        free_memory()
        print(f"Job done: {key}, bot RAM {memory_mb()} MB")
        await _refresh_queue()

    if failure:
        user_data.pop(key, None)
        await m.answer(t(lang, failure))
        return
    data["ts"] = time.monotonic()
    source = data["language"]
    text = (t(lang, "detected", audio=language_name(lang, source)) if source else t(lang, "detected_unknown"))
    markup = get_tr_kb(lang, key[1], source)
    try:
        await wait_msg.edit_text(text, reply_markup=markup, parse_mode="HTML")
    except Exception:
        await m.answer(text, reply_markup=markup, parse_mode="HTML")


async def extract_audio(src: str, dst: str) -> None:
    """Videodan (yoki fayl ko'rinishidagi audiodan) nutq uchun yengil mono MP3 oladi."""
    proc = await asyncio.create_subprocess_exec(
        "ffmpeg", "-v", "error", "-nostdin", "-y", "-i", src, "-vn", "-ac", "1", "-ar", "22050", "-b:a", "32k", dst)
    try:
        if await proc.wait() != 0:
            raise NoAudio()
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()


async def _fetch_source(chat_id: int, data: dict, path: str) -> None:
    """User yuborgan faylni diskka yuklaydi."""
    if data["big"]:
        await bigfile.download(chat_id, data["mid"], path)
    else:
        f_info = await bot.get_file(data["fid"])
        await bot.download_file(f_info.file_path, path)


async def _load_audio(data: dict) -> bytes:
    """HTML pleer uchun audio baytlari."""
    if data["audio_fid"]:
        return await storage.download_file_id(data["audio_fid"])
    # Arxivga saqlanmagan bo'lsa, manbadan qayta ajratib olamiz.
    base = f"/tmp/stt_r{data['mid']}_{time.monotonic_ns()}"
    try:
        await _fetch_source(data["chat_id"], data, f"{base}.bin")
        await extract_audio(f"{base}.bin", f"{base}.mp3")
        return await asyncio.to_thread(Path(f"{base}.mp3").read_bytes)
    finally:
        delete_temp_files(f"{base}.bin", f"{base}.mp3")


async def _transcribe(a_path: str) -> dict:
    """Uzun MP3 bo'laklab yuboriladi, natija vaqtlari surilib bitta qilib yig'iladi."""
    if not a_path.endswith(".mp3") or Path(a_path).stat().st_size <= CHUNK_BYTES:
        return await _transcribe_one(a_path)
    prefix = f"{a_path[:-4]}_part"
    try:
        proc = await asyncio.create_subprocess_exec(
            "ffmpeg", "-v", "error", "-nostdin", "-y", "-i", a_path, "-f", "segment",
            "-segment_time", str(CHUNK_SECONDS), "-c", "copy", f"{prefix}%03d.mp3")
        try:
            if await proc.wait() != 0:
                raise RuntimeError("ffmpeg audioni bo'laklay olmadi")
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
        segments, language = [], None
        parts = [p for p in sorted(Path(prefix).parent.glob(f"{Path(prefix).name}*.mp3"))
                 if p.stat().st_size > 4096]  # oxirida bir necha baytlik bo'sh bo'lak qolishi mumkin
        for i, part in enumerate(parts):
            result = await _transcribe_one(str(part))
            language = language or result.get("language")
            shift = i * CHUNK_SECONDS
            for seg in result.get("segments") or []:
                seg["start"] += shift
                seg["end"] += shift
                for word in seg.get("words") or []:
                    word["s"] += shift
                    word["e"] += shift
                segments.append(seg)
            print(f"Bo'lak {i + 1}/{len(parts)} tayyor")
        return {"language": language, "segments": segments}
    finally:
        delete_temp_files(*map(str, Path(prefix).parent.glob(f"{Path(prefix).name}*.mp3")))


async def _transcribe_one(a_path: str) -> dict:
    """Avval Groq API (kalitlar navbati), limit yoki xato bo'lsa mahalliy Whisper."""
    remote = await groq_stt.transcribe(a_path)
    if remote is not None:
        return remote
    print("Groq natija bermadi yoki kalit yo'q: mahalliy Whisper ishlaydi")
    return await _transcribe_local(a_path)


async def _transcribe_local(a_path: str) -> dict:
    """Whisper'ni alohida jarayonda ishga tushiradi. Timeout bo'lsa jarayon to'xtatiladi."""
    out_path = f"{a_path}.json"
    proc = await asyncio.create_subprocess_exec(sys.executable, WORKER, a_path, out_path, WHISPER_MODEL)
    try:
        code = await proc.wait()
        if code != 0:
            raise RuntimeError(f"Whisper jarayoni {code} kodi bilan to'xtadi (-9 bo'lsa, xotira yetmagan)")
        return json.loads(await asyncio.to_thread(Path(out_path).read_text, encoding="utf-8"))
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
        delete_temp_files(out_path)


async def _archive_new(file_hash: str, segments: list[dict], language: str | None, data: dict,
                       saved_media: dict | None, audio: bytes) -> dict:
    """Yangi audio uchun arxiv: transkript JSON, PDF va HTML. Yozuv maydonlarini qaytaradi."""
    rows = clean_segments(segments)
    name = data.get("audio_name", "Audio")
    base = f"stt_{file_hash[:16]}"
    created = get_uz_time()
    pdf = await asyncio.to_thread(build_pdf, rows, file_title(name), created=created,
                                  audio_lang=language_name("uz", language))
    pdf_msg = await storage.save_document(pdf, f"{base}.pdf", "STT PDF")
    html_msg = await storage.save_document(
        build_html(rows, file_title(name), source="SHodlik AI STT", created=created,
                   audio=audio, mime=data["mime"]).encode("utf-8"),
        f"{base}.html", "STT HTML")
    json_msg = await storage.save_json(
        {"schema_version": 1, "file_hash": file_hash, "audio_name": name, "created_at": created,
         "language": language, "segments": rows},
        f"{base}.json", "STT TRANSCRIPT")
    return {
        "status": "completed",
        "audio_name": name,
        "language": language,
        "audio_message_id": saved_media["message_id"] if saved_media else None,
        "audio_file_id": saved_media["file_id"] if saved_media else data["audio_fid"],
        "transcript_message_id": json_msg.message_id,
        "transcript_file_id": json_msg.document.file_id,
        "pdf_file_id": pdf_msg.document.file_id,
        "html_file_id": html_msg.document.file_id,
        "html_version": HTML_VERSION,
        "mime": data["mime"],
        "segments_count": len(rows),
        "created_at": created,
        "source_file_id": data["fid"],
    }


async def _progress(msg: types.Message, percent: int, status: str) -> None:
    blocks = max(0, min(10, percent // 10))
    try:
        await msg.edit_text(f"🚀 <b>{status}</b>\n<code>{'🟩'*blocks}{'⬜'*(10-blocks)}</code> {percent}%",
                            parse_mode="HTML")
    except Exception:
        pass


async def _prepare(chat_id: int, data: dict, wait_msg: types.Message, a_path: str) -> None:
    """Audioni yuklab, arxivdan topadi yoki Whisper bilan matnga aylantiradi."""
    lang = data["lang"]
    await _progress(wait_msg, 10, t(lang, "p_download"))
    await _fetch_source(chat_id, data, a_path)
    file_hash = await asyncio.to_thread(get_file_hash, a_path)

    await _progress(wait_msg, 20, t(lang, "p_check"))
    index = await database.get_audio_index(bot, file_hash)

    segments, language = None, None
    if index and index.get("status") == "completed" and index.get("transcript_file_id"):
        await _progress(wait_msg, 60, t(lang, "p_cached"))
        try:
            payload = await storage.load_json(index["transcript_file_id"])
            segments, language = payload.get("segments"), payload.get("language") or index.get("language")
        except Exception as e:
            print(f"Archive read failed: {e}")

    if segments:
        await database.reuse_audio(bot, file_hash, chat_id)
        if data["convert"] and index.get("audio_file_id"):
            data["audio_fid"] = index["audio_file_id"]
            data["mime"] = index.get("mime") or data["mime"]
    else:
        src_path = a_path
        if data["convert"]:
            src_path = f"{a_path[:-4]}.mp3"
            await extract_audio(a_path, src_path)
        await _progress(wait_msg, 30, t(lang, "p_archive"))
        saved_media = None
        try:
            if not data["convert"]:
                saved_media = await storage.save_audio(
                    data["fid"], "voice" if data.get("is_voice") else "audio", data.get("audio_name"))
            elif Path(src_path).stat().st_size <= MAX_DOWNLOAD:  # kattasini keyin yuklab bo'lmaydi
                saved_media = await storage.upload_audio(
                    await asyncio.to_thread(Path(src_path).read_bytes), f"{file_title(data['audio_name'])}.mp3")
                data["audio_fid"] = saved_media["file_id"]
        except Exception as e:
            print(f"Archive audio error: {e}")

        await _progress(wait_msg, 40, t(lang, "p_ai"))
        result = await _transcribe(src_path)
        segments, language = result.get("segments"), result.get("language")
        if not segments:
            raise NoSpeech()

        await _progress(wait_msg, 85, t(lang, "p_save"))
        audio = await asyncio.to_thread(Path(src_path).read_bytes)
        archive = await _archive_new(file_hash, segments, language, data, saved_media, audio)
        await database.save_audio(bot, file_hash, archive, user_id=chat_id)

    data["segments"], data["language"], data["hash"] = segments, language, file_hash


# ================= 2-BOSQICH: TARJIMA -> KO'RINISH -> FORMAT =================
def _session(call: types.CallbackQuery) -> tuple[JobKey, dict | None, str]:
    """callback_data: `<tur>:<audio xabari ID>:<qiymat>`."""
    _, mid, value = call.data.split(":", 2)
    key = (call.message.chat.id, int(mid))
    data = user_data.get(key)
    if data is not None and not data.get("segments"):
        data = None
    return key, data, value


async def _expired(call: types.CallbackQuery) -> None:
    await call.answer(t(database.get_lang(call.from_user.id), "not_found"), show_alert=True)


@dp.callback_query(F.data.startswith("tr:"))
async def set_translation_mode(call: types.CallbackQuery):
    key, data, value = _session(call)
    if not data:
        await _expired(call)
        return
    data["tr_lang"] = value
    await call.message.edit_text(t(data["lang"], "ask_view"),
                                 reply_markup=get_split_kb(data["lang"], key[1]), parse_mode="HTML")
    await call.answer()


@dp.callback_query(F.data.startswith("v:"))
async def set_view_mode(call: types.CallbackQuery):
    key, data, value = _session(call)
    if not data:
        await _expired(call)
        return
    data["view"] = value
    await call.message.edit_text(t(data["lang"], "ask_format"),
                                 reply_markup=get_format_kb(data["lang"], key[1]), parse_mode="HTML")
    await call.answer()


@dp.callback_query(F.data.startswith("f:"))
async def run_render(call: types.CallbackQuery):
    key, data, fmt = _session(call)
    if not data:
        await _expired(call)
        return
    lang = data["lang"]
    if data["busy"]:  # tugma ikki marta bosilsa, ikkinchisi e'tiborga olinmaydi
        await call.answer(t(lang, "busy"))
        return
    data["busy"] = True
    await call.answer()
    try:
        await _progress(call.message, 10, t(lang, "p_render"))  # joy bo'shashini kutayotganda ham ko'rinsin
        async with render_slots:
            await _progress(call.message, 30, t(lang, "p_render"))
            # Muddatsiz ish joyni egallab, hamma userlarni to'sib qo'ymasin.
            await asyncio.wait_for(_deliver(key[0], data, fmt, call.message), timeout=RENDER_TIMEOUT)
    except Exception as e:
        print(f"Render error: {e!r}")
        data["busy"] = False
        data["ts"] = time.monotonic()
        await call.message.answer(t(lang, "error"))
        try:  # qayta urinish uchun tugmalarni qaytaramiz
            await call.message.edit_text(t(lang, "ask_format"), reply_markup=get_format_kb(lang, key[1]),
                                         parse_mode="HTML")
        except Exception:
            pass
        return
    finally:
        free_memory()
    user_data.pop(key, None)
    try:
        await call.message.delete()
    except Exception:
        pass


_tr_alerted_at = 0.0


async def _alert_translation() -> None:
    """Hech bir tarjima xizmati ishlamadi: admin sababini logsiz ko'rsin (15 daqiqada bir marta)."""
    global _tr_alerted_at
    if time.time() - _tr_alerted_at < 15 * 60:
        return
    _tr_alerted_at = time.time()
    try:
        await bot.send_message(ADMIN_ID, "⚠️ Tarjima ishlamadi. Sabablar:\n"
                               f"{translator.errors() or 'noma`lum'}\n\n"
                               "Tekshirish: Admin Panel → 🌐 Tarjima testi")
    except Exception as e:
        print(f"Translation alert failed: {e}")


async def _deliver(chat_id: int, data: dict, fmt: str, status_msg: types.Message) -> None:
    lang, view, tr_lang = data["lang"], data["view"] or "split", data["tr_lang"] or "orig"
    rows, failed = await build_segments(data["segments"], tr_lang, data.get("language"))
    title = file_title(data.get("audio_name"))
    bot_me = await bot.get_me()
    now = get_uz_time()
    pechat = get_pechat_html(lang, clean_text(data["uname"]), bot_me.username, now)
    if failed:
        pechat += "\n\n" + t(lang, "tr_failed" if failed == len(rows) else "tr_partial")
        if failed == len(rows):
            await _alert_translation()

    await _progress(status_msg, 70, t(lang, "p_send"))
    if fmt == "pdf":
        raw = await asyncio.to_thread(build_pdf, rows, title, view=view, lang=lang, created=now,
                                      audio_lang=language_name(lang, data["language"]))
        await _send_bytes(chat_id, data["mid"], raw, f"{title}.pdf", pechat)
    elif fmt == "html":
        audio = await _load_audio(data)
        raw = await asyncio.to_thread(
            lambda: build_html(rows, title, source="SHodlik AI STT", created=now,
                               audio=audio, mime=data["mime"], lang=lang).encode("utf-8"))
        await _send_bytes(chat_id, data["mid"], raw, f"{title}.html", pechat)
    else:
        await _send_chat(chat_id, data["mid"], chat_html_parts(rows, view) + pechat)

    database.bump_stats("audio", "total_processed", f"format_{fmt}")
    database.record_transcript(chat_id)
    try:
        await database.flush(bot)
    except Exception as e:
        print(f"DB save error: {e}")  # autosave qayta urinadi


# ================= ADMIN =================
@dp.message(F.text == "🔑 Admin Panel", F.chat.id == ADMIN_ID)
async def admin_main(m: types.Message):
    await m.answer("🛠 <b>Admin Boshqaruv Paneli</b>", reply_markup=get_admin_kb(), parse_mode="HTML")


def _ram_state() -> tuple[bool, int]:
    return process_lock.locked(), len(queue_order)


async def ram_monitor() -> None:
    async def send(text: str):
        await bot.send_message(ADMIN_ID, text, parse_mode="HTML")
    await ram.monitor(send, _ram_state, RAM_LIMIT_MB)


@dp.callback_query(F.data.in_({"adm_ram", "adm_ram_refresh"}), F.from_user.id == ADMIN_ID)
async def ram_cb(call: types.CallbackQuery):
    text = ram.report(ram.usage(RAM_LIMIT_MB), *_ram_state())
    kb = InlineKeyboardBuilder()
    kb.button(text="🔄 Yangilash", callback_data="adm_ram_refresh", style="primary")
    try:
        if call.data == "adm_ram_refresh":
            await call.message.edit_text(text, reply_markup=kb.as_markup(), parse_mode="HTML")
        else:
            await call.message.answer(text, reply_markup=kb.as_markup(), parse_mode="HTML")
    except Exception as e:  # matn o'zgarmagan bo'lsa Telegram xato qaytaradi
        print(f"RAM report: {e}")
    await call.answer()


@dp.callback_query(F.data == "adm_tr", F.from_user.id == ADMIN_ID)
async def translation_test_cb(call: types.CallbackQuery):
    await call.answer()
    msg = await call.message.answer("🌐 Tarjima xizmatlari tekshirilmoqda...")
    lines = [f"🌐 Tarjima testi (kod v{translator.VERSION})", f"Uz → Ru: {translator.SAMPLE}", ""]
    for name, ok, note, seconds in await translator.self_test():
        if ok is None:
            lines.append(f"➖ {name}: {note}")
        else:
            lines.append(f"{'✅' if ok else '❌'} {name} ({seconds:.1f}s): {note[:200]}")
    lines += ["", f"🎙 Audio tahlili (Groq, {GROQ_MODEL})"]
    keys = await asyncio.to_thread(groq_stt.probe)
    if not keys:
        lines.append("➖ Groq kaliti yo'q: audio mahalliy Whisper'da ishlanadi")
    for number, ok, note, seconds in keys:
        lines.append(f"{'✅' if ok else '❌'} kalit #{number} ({seconds:.1f}s) {note}".rstrip())
    await msg.edit_text("\n".join(lines)[:4000], parse_mode=None)


@dp.callback_query(F.data == "adm_stats")
async def stats_cb(call: types.CallbackQuery):
    s = database.get_stats()
    msg = (
        f"📊 <b>Statistika:</b>\n\n"
        f"👥 Userlar: {database.get_user_count()}\n"
        f"🔄 Jami tahlillar: {s.get('total_processed', 0)}\n"
        f"🎙 Audiodan: {s.get('audio', 0)}\n"
        f"📕 PDF: {s.get('format_pdf', 0)} (eski TXT: {s.get('format_txt', 0)})\n"
        f"🌐 HTML: {s.get('format_html', 0)}\n"
        f"💬 Chat: {s.get('format_chat', 0)}\n"
        f"📚 Yetkazilgan transkriptlar: {s.get('transcripts_delivered', 0)}"
    )
    await call.message.answer(msg, parse_mode="HTML")
    await call.answer()


@dp.callback_query(F.data == "adm_backup")
async def backup_cb(call: types.CallbackQuery):
    await call.answer("Zaxira tayyorlanmoqda...")
    data = await database.export_all(bot)
    name = f"stt_backup_{get_uz_time()[:10]}.json.gz"
    await bot.send_document(call.message.chat.id, BufferedInputFile(database.encode_backup(data), filename=name),
                            caption=f"💾 Zaxira — {len(data['users'])} user, {len(data['records'])} audio")


@dp.callback_query(F.data == "adm_list_menu")
async def list_menu_cb(call: types.CallbackQuery):
    await call.message.edit_text("📋 <b>Userlar ro'yxati:</b>", reply_markup=get_list_format_kb(), parse_mode="HTML")
    await call.answer()


@dp.callback_query(F.data.startswith("list_"))
async def generate_user_list(call: types.CallbackQuery):
    fmt = call.data.replace("list_", "")
    await call.message.delete()
    users = database.get_users_page(50, 0)
    total = database.get_user_count()
    if not users:
        await call.message.answer("❌ Hozircha foydalanuvchilar yo'q.")
        return
    await send_user_page(call.message.chat.id, users, 1, total, fmt)


async def send_user_page(chat_id: int, users: list[dict], page: int, total: int, fmt: str):
    lines = [f"📋 <b>FOYDALANUVCHILAR ({total} ta)</b> — {page}-sahifa\n"]
    start_no = (page - 1) * 50
    for i, u in enumerate(users, start_no + 1):
        lines.append(
            f"<b>{i}. {clean_text(u.get('name','Nomsiz'))}</b>\n"
            f"🆔 <code>{u.get('id','')}</code>\n"
            f"📅 Qo'shilgan: {u.get('joined_at','-')} | 🕒 Oxirgi faollik: {u.get('last_active','-')}\n"
            f"🎧 Yuborgan audio: {u.get('audio_count',0)} | 📚 Olgan transkript: {u.get('transcript_count',0)}\n"
        )
    text = "\n".join(lines)
    if fmt == "chat":
        for chunk in split_html_text(text):
            await bot.send_message(chat_id, chunk, parse_mode="HTML")
    else:
        raw = re.sub(r"<[^>]+>", "", text).encode("utf-8")
        await bot.send_document(chat_id, BufferedInputFile(raw, filename=f"users_{page}.txt"),
                                caption=f"📋 Userlar — {page}-sahifa")
    if page * 50 < total:
        await bot.send_message(chat_id, "➡️ Keyingi sahifa:", reply_markup=get_user_list_pagination_kb(page, fmt, has_next=True, has_prev=(page > 1)))


@dp.callback_query(F.data.startswith("users_pg_"))
async def users_page_cb(call: types.CallbackQuery):
    _, _, page_s, fmt = call.data.split("_", 3)
    page = int(page_s)
    users = database.get_users_page(50, (page - 1) * 50)
    total = database.get_user_count()
    await send_user_page(call.message.chat.id, users, page, total, fmt)
    await call.answer()


@dp.callback_query(F.data == "adm_bc")
async def bc_cb(call: types.CallbackQuery, state: FSMContext):
    await call.message.answer("📢 <b>Broadcast:</b> Xabarni yuboring:")
    await state.set_state(AdminStates.waiting_for_bc)
    await call.answer()


@dp.message(AdminStates.waiting_for_bc)
async def bc_process(m: types.Message, state: FSMContext):
    await state.clear()
    prog = await m.answer("⏳ Tarqatish boshlandi...")
    sent = 0
    failed = 0
    for uid in database.get_user_ids():
        try:
            await bot.copy_message(chat_id=int(uid), from_chat_id=ADMIN_ID, message_id=m.message_id)
            sent += 1
            await asyncio.sleep(0.08)
        except Exception:
            failed += 1
        if (sent + failed) % 25 == 0:
            try:
                await prog.edit_text(f"⏳ Tarqatilmoqda... {sent+failed}\n✅ {sent} | ❌ {failed}")
            except Exception:
                pass
    await prog.edit_text(f"✅ Tugadi.\nYuborildi: {sent}\nXato/bloklagan: {failed}")


@dp.callback_query(F.data == "adm_view_ts")
async def ask_ts_user_id(call: types.CallbackQuery, state: FSMContext):
    await call.message.answer("🔍 Foydalanuvchi ID raqamini yuboring:")
    await state.set_state(AdminStates.waiting_for_user_id_ts)
    await call.answer()


@dp.message(AdminStates.waiting_for_user_id_ts)
async def process_ts_search(m: types.Message, state: FSMContext):
    await state.clear()
    uid = (m.text or "").strip()
    msg = await m.answer("⏳ Qidirilmoqda...")
    records = await database.user_audio(bot, uid)
    if not records:
        await msg.edit_text(f"❌ <code>{clean_text(uid)}</code> bo'yicha tahlil topilmadi.", parse_mode="HTML")
        return
    await show_transcript_page(msg, uid, records, 1)


async def show_transcript_page(message: types.Message, user_id: str, records: list[dict], page: int):
    per = 5
    total_pages = max(1, (len(records) + per - 1) // per)
    items = records[(page-1)*per:page*per]
    text = f"📂 <b>User:</b> <code>{user_id}</code>\n📊 <b>Jami:</b> {len(records)}\n📄 <b>Sahifa:</b> {page}/{total_pages}\n\n"
    for idx, item in enumerate(items, 1):
        text += (f"<b>[{idx}]</b> 🎵 {clean_text(item.get('audio_name','Nomsiz'))}\n"
                 f"🕒 {item.get('created_at','-')} | 🔁 Qayta ishlatilgan: {item.get('use_count', 0)}\n\n")
    await message.edit_text(text, reply_markup=get_transcripts_pagination_kb(user_id, page, total_pages, items), parse_mode="HTML")


@dp.callback_query(F.data.startswith("ts_pg_"))
async def ts_pagination_handler(call: types.CallbackQuery):
    _, _, uid, page_s = call.data.split("_", 3)
    records = await database.user_audio(bot, uid)
    await show_transcript_page(call.message, uid, records, int(page_s))
    await call.answer()


@dp.callback_query(F.data.startswith("ts_sel_"))
async def ts_select_handler(call: types.CallbackQuery):
    key = call.data.replace("ts_sel_", "")
    await call.message.edit_text("💾 <b>Natijani tanlang:</b>", reply_markup=get_transcript_format_kb(key), parse_mode="HTML")
    await call.answer()


async def _send_archived(chat_id: int, record: dict, fmt: str):
    """Arxivdagi transkript JSON'dan so'ralgan formatni hosil qiladi."""
    payload = await storage.load_json(record["transcript_file_id"])
    rows = clean_segments(payload.get("segments", []))
    title = file_title(record.get("audio_name"))
    language = payload.get("language") or record.get("language")
    if fmt == "pdf":
        raw = await asyncio.to_thread(build_pdf, rows, title, created=record.get("created_at", ""),
                                      audio_lang=language_name("uz", language))
        await _send_bytes(chat_id, None, raw, f"{title}.pdf", "📂 So'ralgan tahlil")
    elif fmt == "html":
        audio = None
        if record.get("audio_file_id"):
            try:
                audio = await storage.download_file_id(record["audio_file_id"])
            except Exception as e:
                print(f"Archive audio read failed: {e}")
        raw = build_html(rows, title, source="SHodlik AI STT", created=record.get("created_at"),
                         audio=audio, mime=record.get("mime", "audio/mpeg")).encode("utf-8")
        await _send_bytes(chat_id, None, raw, f"{title}.html", "📂 So'ralgan tahlil")
    else:
        await _send_chat(chat_id, None, chat_html_parts(rows, "split"))


@dp.callback_query(F.data.startswith("ts_fmt_"))
async def ts_send_handler(call: types.CallbackQuery):
    parts = call.data.split("_", 3)
    fmt, key = parts[2], parts[3]
    record = await database.find_audio(bot, key)
    await call.message.delete()
    if not record or not record.get("transcript_file_id"):
        await call.message.answer("❌ Arxivdagi transkript topilmadi.")
        return
    try:
        await _send_archived(call.message.chat.id, record, fmt)
    except Exception as e:
        await call.message.answer(f"❌ Arxivdan o'qilmadi: {e}")


@dp.message()
async def unknown_handler(m: types.Message):
    lang = database.get_lang(m.from_user.id)
    await m.answer(t(lang, "guide", name=clean_text(m.from_user.first_name)),
                   reply_markup=get_main_menu(m.from_user.id, lang), parse_mode="HTML")
