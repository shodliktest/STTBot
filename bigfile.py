"""20 MB dan katta fayllarni MTProto (Telethon) orqali yuklab olish.

Bot API bunday faylni bermaydi. Telethon o'sha bot tokeni bilan ulanadi, lekin
Secrets'da API_ID va API_HASH kerak (my.telegram.org). Ular yo'q bo'lsa,
chegara avvalgidek 20 MB bo'lib qoladi.
"""

import asyncio

from telethon import TelegramClient, utils
from telethon.sessions import StringSession
from telethon.tl.types import InputPeerChannel

from config import API_HASH, API_ID, BOT_TOKEN

_client: TelegramClient | None = None
_lock: asyncio.Lock | None = None


def enabled() -> bool:
    return bool(API_ID and API_HASH)


def reset() -> None:
    """Yangi event loop uchun ulanish qaytadan ochiladi."""
    global _client, _lock
    _client = None
    _lock = None


async def _connect() -> TelegramClient:
    global _client, _lock
    _lock = _lock or asyncio.Lock()
    async with _lock:
        if _client is None or not _client.is_connected():
            client = TelegramClient(StringSession(), API_ID, API_HASH, receive_updates=False)
            await client.start(bot_token=BOT_TOKEN)
            _client = client
        return _client


async def download(chat_id: int, message_id: int, dst: str) -> None:
    client = await _connect()
    # Superguruhda xabar raqami guruhga tegishli; shaxsiy chatda botning o'ziga.
    peer = InputPeerChannel(int(str(chat_id)[4:]), 0) if str(chat_id).startswith("-100") else None
    message = await client.get_messages(peer, ids=message_id)
    if not message or not message.media or utils.get_peer_id(message.peer_id) != chat_id:
        raise RuntimeError("MTProto: xabar yoki fayl topilmadi")
    if not await client.download_media(message, file=dst):
        raise RuntimeError("MTProto: fayl yuklanmadi")
