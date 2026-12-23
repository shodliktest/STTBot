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

from deep_translator import GoogleTranslator

import database
import user_list
from config import BOT_TOKEN, ADMIN_ID, WHISPER_MODEL, ARCHIVE_CHANNEL_ID
from html_export import HTML_VERSION, build_html, build_txt, clean_segments, stamp
from telegram_storage import TelegramStorage
from utils import get_uz_time, clean_text, delete_temp_files, split_html_text
from keyboards import (
    get_main_menu, get_tr_kb, get_split_kb, get_format_kb,
    get_admin_kb, get_list_format_kb, get_contact_kb,
    get_transcripts_pagination_kb, get_transcript_format_kb,
    get_user_list_pagination_kb,
)
from messages import (
    get_welcome_msg, get_guide_msg, get_new_user_admin_msg,
    get_pechat_html, HELP_MSG, AUDIO_RECEIVED_MSG,
    VIEW_MODE_MSG, FORMAT_MODE_MSG,
)

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()
storage = TelegramStorage(bot, ARCHIVE_CHANNEL_ID)  # audio va transkriptlar arxivi


class UserStates(StatesGroup):
    waiting_for_contact_msg = State()


class AdminStates(StatesGroup):
    waiting_for_bc = State()
    waiting_for_user_id_ts = State()


# Bir vaqtda bitta tahlil: Community Cloud RAM uchun ataylab.
# asyncio.Lock FIFO: navbat tartibi queue_order bilan mos keladi.
process_lock = asyncio.Lock()
queue_order: list[int] = []            # navbatda turgan chat_id lar (birinchisi keyingi)
queued_msgs: dict[int, types.Message] = {}
JOB_TIMEOUT = 15 * 60                  # bitta audio uchun maksimal vaqt (sekund)
user_data: dict[int, dict[str, Any]] = {}

# ---------------- RAM avto-tozalash ----------------
CLEAN_INTERVAL = 60            # tozalovchi necha sekundda bir ishlaydi
IDLE_SECONDS = 10 * 60         # shuncha vaqt audio bo'lmasa, baza keshi ham bo'shatiladi
SESSION_TTL = 30 * 60          # format tanlanmay qolgan audio ma'lumoti saqlanadigan vaqt
TEMP_PATTERN = "/tmp/stt_*"    # vaqtinchalik audio va natija fayllari
WORKER = str(Path(__file__).with_name("whisper_worker.py"))
_last_job = time.monotonic()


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
    for chat_id, session in list(user_data.items()):
        if now - session.get("ts", now) > SESSION_TTL:
            user_data.pop(chat_id, None)
    if process_lock.locked() or queue_order:
        return  # ish ketayotganda fayl va modelga tegilmaydi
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


def translate_text(text: str, target: str) -> str:
    return GoogleTranslator(source="auto", target=target).translate(text)


async def build_segments(segments: list[dict], tr_lang: str) -> list[dict]:
    """Tarjima rejimiga ko'ra: `tr` maydoniga tarjima qo'shadi yoki matnni almashtiradi.
    Keshda faqat asl transkript saqlanadi, tarjima har so'rovda hisoblanadi."""
    rows = clean_segments(segments)
    if tr_lang == "orig":
        return rows
    target = "uz" if "uz" in tr_lang else tr_lang
    for row in rows:
        try:
            translated = await asyncio.to_thread(translate_text, row["text"], target)
        except Exception:
            translated = ""
        if tr_lang == "uz_only" and translated:
            row["text"] = translated
            row["words"] = []  # so'z vaqtlari asl matnga tegishli
        else:
            row["tr"] = translated
    return rows


def chat_html_parts(rows: list[dict], view: str) -> str:
    blocks = []
    for row in rows:
        head = f"<b>[{stamp(row['start'])}]</b> " if view == "split" else ""
        block = head + clean_text(row["text"])
        if row["tr"]:
            block += f"\n└ <i>{clean_text(row['tr'])}</i>"
        blocks.append(block)
    return "\n\n".join(blocks)


async def _send_bytes(chat_id: int, reply_to: int, raw: bytes, filename: str, caption: str):
    await bot.send_document(
        chat_id=chat_id, document=BufferedInputFile(raw, filename=filename),
        caption=caption, reply_to_message_id=reply_to, parse_mode="HTML",
    )


@dp.message(Command("start"))
async def cmd_start(m: types.Message):
    try:
        is_new = database.update_user(m.from_user, False)
        if is_new:
            try:
                u_link = f"@{m.from_user.username}" if m.from_user.username else "Mavjud emas"
                msg = get_new_user_admin_msg(m.from_user.full_name, m.from_user.id, u_link, get_uz_time())
                await bot.send_message(ADMIN_ID, msg, parse_mode="HTML")
            except Exception as e:
                print(f"new user notify error: {e}")
        await database.flush(bot)
        await m.answer(get_welcome_msg(m.from_user.first_name), reply_markup=get_main_menu(m.from_user.id), parse_mode="HTML")
    except Exception as e:
        await m.answer("❌ Server bazasiga ulanishda vaqtinchalik xatolik. Keyinroq urinib ko'ring.")
        print(f"start error: {e}")


@dp.message(F.text == "ℹ️ Yordam")
async def help_handler(m: types.Message):
    await m.answer(HELP_MSG, parse_mode="HTML")


@dp.message(F.text == "👨‍💻 Bog'lanish")
async def contact_h(m: types.Message):
    await m.answer("👨‍💻 Admin bilan bog'lanish uchun tugmani bosing:", reply_markup=get_contact_kb(), parse_mode="HTML")


@dp.callback_query(F.data == "msg_to_admin")
async def feedback_init(call: types.CallbackQuery, state: FSMContext):
    await state.set_state(UserStates.waiting_for_contact_msg)
    await call.message.answer("📝 <b>Xabaringizni yozing:</b>", parse_mode="HTML")
    await call.answer()


@dp.message(UserStates.waiting_for_contact_msg)
async def feedback_done(m: types.Message, state: FSMContext):
    await state.clear()
    text = m.text or "(matn emas)"
    admin_msg = (
        f"📩 <b>YANGI MUROJAAT:</b>\n\n"
        f"👤 Kimdan: {clean_text(m.from_user.full_name)}\n"
        f"🆔 <b>ID:</b> <code>{m.from_user.id}</code>\n"
        f"📝 Xabar:\n{clean_text(text)}"
    )
    try:
        await bot.send_message(ADMIN_ID, admin_msg, parse_mode="HTML")
        await m.answer("✅ Xabaringiz adminga yetkazildi.")
    except Exception as e:
        print(f"feedback error: {e}")
        await m.answer("❌ Xatolik yuz berdi. Keyinroq urinib ko'ring.")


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
        await bot.send_message(int(match.group(1)), f"👨‍💻 <b>Admin javobi:</b>\n\n{clean_text(m.text or '')}", parse_mode="HTML")
        await m.answer("✅ Javob yuborildi.")
    except Exception as e:
        await m.answer(f"❌ Yetkazib bo'lmadi: {e}")


@dp.message(F.audio | F.voice)
async def handle_audio_file(m: types.Message):
    file_id = m.audio.file_id if m.audio else m.voice.file_id
    file_size = m.audio.file_size if m.audio else m.voice.file_size
    if database.get_config().get("maintenance") and m.from_user.id != ADMIN_ID:
        await m.answer("🛠 Bot hozir texnik ishlarda. Keyinroq urinib ko'ring.")
        return
    if file_size and file_size > 20 * 1024 * 1024:
        await m.answer("❌ <b>Hajm 20MB dan oshmasligi kerak.</b>", parse_mode="HTML")
        return

    database.update_user(m.from_user, True)
    u_tag = f"@{m.from_user.username}" if m.from_user.username else m.from_user.full_name
    audio_name = m.audio.file_name if m.audio and m.audio.file_name else "Voice_Message"
    user_data[m.chat.id] = {
        "fid": file_id, "mid": m.message_id, "uname": u_tag,
        "tr_lang": None, "view": None, "audio_name": audio_name, "is_voice": bool(m.voice),
        "ts": time.monotonic(),
        "mime": (m.audio.mime_type if m.audio else m.voice.mime_type) or ("audio/mpeg" if m.audio else "audio/ogg"),
    }
    await m.answer(AUDIO_RECEIVED_MSG, reply_markup=get_tr_kb(), parse_mode="HTML")


@dp.callback_query(F.data.startswith("tr_"))
async def set_translation_mode(call: types.CallbackQuery):
    data = user_data.get(call.message.chat.id)
    if not data:
        await call.answer("Audio topilmadi. Qayta yuboring.", show_alert=True)
        return
    data["tr_lang"] = call.data.replace("tr_", "")
    await call.message.edit_text(VIEW_MODE_MSG, reply_markup=get_split_kb(), parse_mode="HTML")
    await call.answer()


@dp.callback_query(F.data.startswith("v_"))
async def set_view_mode(call: types.CallbackQuery):
    data = user_data.get(call.message.chat.id)
    if not data:
        await call.answer("Audio topilmadi. Qayta yuboring.", show_alert=True)
        return
    data["view"] = call.data.replace("v_", "")
    await call.message.edit_text(FORMAT_MODE_MSG, reply_markup=get_format_kb(), parse_mode="HTML")
    await call.answer()


def _queue_text(chat_id: int) -> str:
    if chat_id in queue_order:
        pos = queue_order.index(chat_id) + 1
        busy = "Hozir boshqa audio qayta ishlanmoqda." if process_lock.locked() else "Navbat sizga yaqin."
        return f"⏳ <b>Navbatda:</b> {pos}-o'rin\n{busy}"
    return "🚀 AI ishga tushmoqda..."


async def _refresh_queue() -> None:
    """Navbatdagi har bir foydalanuvchi xabaridagi o'rinni yangilaydi."""
    for chat_id in list(queue_order):
        msg = queued_msgs.get(chat_id)
        if msg is None:
            continue
        try:
            await msg.edit_text(_queue_text(chat_id), parse_mode="HTML")
        except Exception:
            pass


@dp.callback_query(F.data.startswith("f_"))
async def run_analysis(call: types.CallbackQuery):
    chat_id = call.message.chat.id
    fmt = call.data.replace("f_", "")
    data = user_data.get(chat_id)
    if not data:
        await call.message.answer("❌ Ma'lumotlar topilmadi. Audio-ni qaytadan yuboring.")
        return
    await call.answer()
    await call.message.delete()
    queue_order.append(chat_id)
    wait_msg = await call.message.answer(_queue_text(chat_id), parse_mode="HTML")
    queued_msgs[chat_id] = wait_msg

    ext = "html" if fmt == "html" else "txt"
    a_path = f"/tmp/stt_{chat_id}_{data['mid']}.bin"
    r_path = f"/tmp/stt_{chat_id}_{data['mid']}.{ext}"
    try:
        async with process_lock:
            # Navbatdan chiqdi: endi bu xabar progress xabariga aylanadi.
            queue_order.remove(chat_id)
            queued_msgs.pop(chat_id, None)
            await _refresh_queue()
            await asyncio.wait_for(
                _process_audio(chat_id, data, fmt, wait_msg, a_path, r_path), timeout=JOB_TIMEOUT)
    except asyncio.TimeoutError:
        print(f"Job timeout: chat {chat_id}")
        await call.message.answer("❌ Tahlil juda uzoq davom etdi va to'xtatildi. Kichikroq audio bilan urinib ko'ring.")
    except Exception as e:
        print(f"Processing error: {e}")
        try:
            await call.message.answer("❌ Tahlil vaqtida xatolik yuz berdi. Qayta urinib ko'ring.")
        except Exception:
            pass
    finally:
        if chat_id in queue_order:
            queue_order.remove(chat_id)
        queued_msgs.pop(chat_id, None)
        delete_temp_files(a_path, r_path)
        if user_data.get(chat_id) is data:  # ish paytida yuborilgan yangi audio o'chmasin
            user_data.pop(chat_id, None)
        global _last_job
        _last_job = time.monotonic()
        free_memory()
        print(f"Job done: chat {chat_id}, bot RAM {memory_mb()} MB")
        await _refresh_queue()


async def _transcribe(a_path: str) -> list[dict]:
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


async def _archive_new(file_hash: str, segments: list[dict], data: dict, saved_media: dict | None, audio: bytes) -> dict:
    """Yangi audio uchun arxiv: audio, transkript JSON, TXT va HTML. Yozuv maydonlarini qaytaradi."""
    rows = clean_segments(segments)
    name = data.get("audio_name", "Audio")
    base = f"stt_{file_hash[:16]}"
    created = get_uz_time()
    txt_msg = await storage.save_document(build_txt(rows, "split").encode("utf-8"), f"{base}.txt", "STT TXT")
    html_msg = await storage.save_document(
        build_html(rows, name, source="SHodlik AI STT", created=created,
                   audio=audio, mime=data["mime"]).encode("utf-8"),
        f"{base}.html", "STT HTML")
    json_msg = await storage.save_json(
        {"schema_version": 1, "file_hash": file_hash, "audio_name": name, "created_at": created, "segments": rows},
        f"{base}.json", "STT TRANSCRIPT")
    return {
        "status": "completed",
        "audio_name": name,
        "audio_message_id": saved_media["message_id"] if saved_media else None,
        "audio_file_id": saved_media["file_id"] if saved_media else data["fid"],
        "transcript_message_id": json_msg.message_id,
        "transcript_file_id": json_msg.document.file_id,
        "txt_file_id": txt_msg.document.file_id,
        "html_file_id": html_msg.document.file_id,
        "html_version": HTML_VERSION,
        "mime": data["mime"],
        "segments_count": len(rows),
        "created_at": created,
        "source_file_id": data["fid"],
    }


async def _process_audio(chat_id: int, data: dict, fmt: str, wait_msg: types.Message, a_path: str, r_path: str):
    async def progress(percent: int, status: str):
        blocks = max(0, min(10, percent // 10))
        try:
            await wait_msg.edit_text(
                f"🚀 <b>{status}</b>\n<code>{'🟩'*blocks}{'⬜'*(10-blocks)}</code> {percent}%",
                parse_mode="HTML",
            )
        except Exception:
            pass

    await progress(10, "Audio yuklanmoqda...")
    f_info = await bot.get_file(data["fid"])
    await bot.download_file(f_info.file_path, a_path)
    file_hash = await asyncio.to_thread(get_file_hash, a_path)

    await progress(20, "Arxiv tekshirilmoqda...")
    index = await database.get_audio_index(bot, file_hash)

    segments = None
    if index and index.get("status") == "completed" and index.get("transcript_file_id"):
        await progress(40, "⚡ Tayyor transkript arxivdan olinmoqda...")
        try:
            segments = (await storage.load_json(index["transcript_file_id"])).get("segments")
        except Exception as e:
            print(f"Archive read failed: {e}")
            segments = None

    if segments:
        archive = index
        await database.reuse_audio(bot, file_hash, chat_id)
    else:
        await progress(25, "Audio arxivga saqlanmoqda...")
        try:
            saved_media = await storage.save_audio(
                data["fid"], "voice" if data.get("is_voice") else "audio", data.get("audio_name"))
        except Exception as e:
            print(f"Archive audio error: {e}")
            saved_media = None

        await progress(35, "AI tahlil qilmoqda...")
        segments = await _transcribe(a_path)
        if not segments:
            raise RuntimeError("Audio ichidan nutq topilmadi.")

        await progress(60, "Transkript arxivlanmoqda...")
        audio = await asyncio.to_thread(Path(a_path).read_bytes)
        archive = await _archive_new(file_hash, segments, data, saved_media, audio)
        await database.save_audio(bot, file_hash, archive, user_id=chat_id)

    await progress(75, "Tarjima va natija tayyorlanmoqda...")
    rows = await build_segments(segments, data["tr_lang"])
    name = data.get("audio_name", "Audio")
    bot_me = await bot.get_me()
    now = get_uz_time()
    pechat_html = get_pechat_html(data["uname"], bot_me.username, now)
    original = data["tr_lang"] == "orig"

    await progress(95, "Natija yuborilmoqda...")
    if fmt == "txt":
        if original and data["view"] == "split" and archive.get("txt_file_id"):
            await bot.send_document(chat_id=chat_id, document=archive["txt_file_id"], caption=pechat_html,
                                    reply_to_message_id=data["mid"], parse_mode="HTML")
        else:
            raw = build_txt(rows, data["view"]).encode("utf-8")
            await _send_bytes(chat_id, data["mid"], raw, f"{name}.txt", pechat_html)
    elif fmt == "html":
        if original and archive.get("html_file_id") and archive.get("html_version") == HTML_VERSION:
            await bot.send_document(chat_id=chat_id, document=archive["html_file_id"], caption=pechat_html,
                                    reply_to_message_id=data["mid"], parse_mode="HTML")
        else:
            audio = await asyncio.to_thread(Path(a_path).read_bytes)
            html_doc = build_html(rows, name, source="SHodlik AI STT", created=now,
                                  audio=audio, mime=data["mime"]).encode("utf-8")
            await _send_bytes(chat_id, data["mid"], html_doc, f"{name}.html", pechat_html)
    else:
        full_html = chat_html_parts(rows, data["view"]) + pechat_html
        for chunk in split_html_text(full_html):
            try:
                await bot.send_message(chat_id, chunk, parse_mode="HTML", reply_to_message_id=data["mid"])
            except Exception:
                await bot.send_message(chat_id, clean_text(chunk), reply_to_message_id=data["mid"])
            await asyncio.sleep(0.8)

    database.bump_stats("audio", "total_processed", f"format_{fmt}")
    database.record_transcript(chat_id)
    try:
        await database.flush(bot)
    except Exception as e:
        print(f"DB save error: {e}")  # autosave qayta urinadi
    await progress(100, "Tayyor! ✅")
    await asyncio.sleep(0.5)
    try:
        await wait_msg.delete()
    except Exception:
        pass


# ================= ADMIN =================
@dp.message(F.text == "🔑 Admin Panel", F.chat.id == ADMIN_ID)
async def admin_main(m: types.Message):
    await m.answer("🛠 <b>Admin Boshqaruv Paneli</b>", reply_markup=get_admin_kb(), parse_mode="HTML")


@dp.callback_query(F.data == "adm_stats")
async def stats_cb(call: types.CallbackQuery):
    s = database.get_stats()
    msg = (
        f"📊 <b>Statistika:</b>\n\n"
        f"👥 Userlar: {database.get_user_count()}\n"
        f"🔄 Jami tahlillar: {s.get('total_processed', 0)}\n"
        f"🎙 Audiodan: {s.get('audio', 0)}\n"
        f"📄 TXT: {s.get('format_txt', 0)}\n"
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
    """Arxivdagi tayyor fayl bo'lsa, shuni yuboradi; bo'lmasa transkript JSON'dan hosil qiladi."""
    file_key = {"txt": "txt_file_id", "html": "html_file_id"}.get(fmt)
    stale_html = fmt == "html" and record.get("html_version") != HTML_VERSION
    if file_key and record.get(file_key) and not stale_html:
        await bot.send_document(chat_id, record[file_key], caption=f"📂 {clean_text(record.get('audio_name', ''))}")
        return
    payload = await storage.load_json(record["transcript_file_id"])
    rows = clean_segments(payload.get("segments", []))
    name = record.get("audio_name", "Audio")
    if fmt == "txt":
        await bot.send_document(chat_id, BufferedInputFile(build_txt(rows).encode("utf-8"), filename=f"{name}.txt"),
                                caption="📂 So'ralgan tahlil")
    elif fmt == "html":
        audio = None
        if record.get("audio_file_id"):
            try:
                audio = await storage.download_file_id(record["audio_file_id"])
            except Exception as e:
                print(f"Archive audio read failed: {e}")
        raw = build_html(rows, name, source="SHodlik AI STT", created=record.get("created_at"),
                         audio=audio, mime=record.get("mime", "audio/mpeg")).encode("utf-8")
        await bot.send_document(chat_id, BufferedInputFile(raw, filename=f"{name}.html"), caption="📂 So'ralgan tahlil")
    else:
        for chunk in split_html_text(chat_html_parts(rows, "split")):
            await bot.send_message(chat_id, chunk, parse_mode="HTML")
            await asyncio.sleep(0.4)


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


@dp.message(F.text == "🌐 Saytga kirish")
async def web_h(m: types.Message):
    kb = InlineKeyboardBuilder()
    kb.button(text="🌐 Saytni ochish", url="https://shodlikai.github.io/new_3/dastur.html")
    await m.answer("Veb-sahifaga o'tish:", reply_markup=kb.as_markup())


@dp.message()
async def unknown_handler(m: types.Message):
    if m.text in ["🎧 Tahlil boshlash", "🌐 Saytga kirish", "👨‍💻 Bog'lanish", "ℹ️ Yordam", "🔑 Admin Panel"]:
        return
    await m.answer(get_guide_msg(m.from_user.first_name), reply_markup=get_main_menu(m.from_user.id), parse_mode="HTML")

