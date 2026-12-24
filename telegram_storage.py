"""Telegram kanali — fayl arxivi (audio, transkript JSON/TXT/HTML).

Bot kanalda admin bo'lishi shart. Arxiv kanali ARCHIVE_CHANNEL_ID da.
"""
from __future__ import annotations

import io
import json
from typing import Any

from aiogram import Bot, types
from aiogram.types import BufferedInputFile

from config import ARCHIVE_CHANNEL_ID


class TelegramStorage:
    def __init__(self, bot: Bot, chat_id: int | str | None = None):
        self.bot = bot
        self.chat_id = chat_id if chat_id is not None else ARCHIVE_CHANNEL_ID

    def _id(self) -> int:
        if not self.chat_id:
            raise RuntimeError("ARCHIVE_CHANNEL_ID sozlanmagan.")
        return int(self.chat_id)

    async def save_audio(self, file_id: str, kind: str, filename: str | None = None) -> dict:
        """Asl audioni arxiv kanaliga yuboradi. message_id va file_id qaytaradi."""
        if kind == "voice":
            msg = await self.bot.send_voice(chat_id=self._id(), voice=file_id, caption="STT AUDIO")
            return {"message_id": msg.message_id, "file_id": msg.voice.file_id}
        msg = await self.bot.send_audio(chat_id=self._id(), audio=file_id, caption=(filename or "STT AUDIO")[:1024])
        return {"message_id": msg.message_id, "file_id": msg.audio.file_id}

    async def upload_audio(self, raw: bytes, filename: str) -> dict:
        """Videodan ajratilgan audioni arxiv kanaliga yuklaydi."""
        msg = await self.bot.send_audio(chat_id=self._id(), audio=BufferedInputFile(raw, filename=filename),
                                        caption=filename[:1024])
        return {"message_id": msg.message_id, "file_id": msg.audio.file_id}

    async def save_document(self, raw: bytes, filename: str, caption: str = "") -> types.Message:
        return await self.bot.send_document(
            chat_id=self._id(), document=BufferedInputFile(raw, filename=filename),
            caption=caption[:1024], disable_notification=True,
        )

    async def save_json(self, payload: dict[str, Any], filename: str, caption: str = "") -> types.Message:
        raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        return await self.save_document(raw, filename, caption)

    async def download_file_id(self, file_id: str) -> bytes:
        file_info = await self.bot.get_file(file_id)
        out = io.BytesIO()
        await self.bot.download_file(file_info.file_path, out)
        return out.getvalue()

    async def load_json(self, file_id: str) -> dict[str, Any]:
        return json.loads((await self.download_file_id(file_id)).decode("utf-8"))

    async def copy_to_user(self, user_chat_id: int, message_id: int) -> types.MessageId:
        return await self.bot.copy_message(chat_id=user_chat_id, from_chat_id=self._id(), message_id=message_id)
