"""Groq Whisper API orqali transkripsiya. Bir nechta kalit navbat bilan ishlaydi.

Kalit limitga urilsa, u vaqtincha chetlanadi va keyingisi olinadi.
Hamma kalitlar band bo'lsa yoki xizmat ishlamasa, None qaytadi va bot mahalliy Whisper'ga o'tadi.
Kalitlar hech qachon log yoki javobga yozilmaydi.
"""
from __future__ import annotations

import io
import threading
import time
import wave

import requests

from config import GROQ_KEYS, GROQ_MODEL

URL = "https://api.groq.com/openai/v1/audio/transcriptions"
DEFAULT_BLOCK = 60 * 60          # 429 bo'lsa va Retry-After yo'q bo'lsa, 1 soat chetlanadi
MAX_BLOCK = 24 * 60 * 60         # kunlik limit uchun
BAD_KEY_BLOCK = MAX_BLOCK        # 401/403: kalit noto'g'ri yoki o'chirilgan
TIMEOUT = (15, 180)              # (ulanish, o'qish) sekund; keyin mahalliy Whisper ishlaydi

# Groq ko'rsatadigan to'liq til nomlari -> bot ishlatadigan kod
LANG_CODES = {
    "uzbek": "uz", "russian": "ru", "english": "en", "arabic": "ar", "turkish": "tr",
    "kazakh": "kk", "kyrgyz": "ky", "tajik": "tg", "turkmen": "tk", "tatar": "tt",
    "chinese": "zh", "german": "de", "french": "fr", "spanish": "es", "persian": "fa",
}


class GroqError(Exception):
    def __init__(self, message: str, fatal: bool = False):
        super().__init__(message)
        self.fatal = fatal


class _Pool:
    """Kalitlar navbati. Limit transkripsiya ("stt") va tarjima ("chat") uchun alohida hisoblanadi."""

    def __init__(self, keys: list[str]):
        self.keys = keys
        self.blocked_until: dict[tuple[str, int], float] = {}
        self.next = 0
        self.lock = threading.Lock()

    def order(self, kind: str = "stt") -> list[int]:
        """Hozir ishlatsa bo'ladigan kalitlar, navbat bo'yicha aylanib."""
        now = time.time()
        with self.lock:
            idx = [(self.next + i) % len(self.keys) for i in range(len(self.keys))]
            self.next = (self.next + 1) % len(self.keys)
        return [i for i in idx if self.blocked_until.get((kind, i), 0) <= now]

    def block(self, i: int, seconds: float, kind: str | None = None) -> None:
        """kind=None: kalit ikkala xizmat uchun ham chetlanadi (noto'g'ri kalit)."""
        seconds = min(max(seconds, 60), MAX_BLOCK)
        with self.lock:
            for k in ((kind,) if kind else ("stt", "chat")):
                self.blocked_until[(k, i)] = time.time() + seconds
        print(f"Groq key #{i + 1} chetlandi ({kind or 'hammasi'}): {int(seconds)} soniya")


_pool = _Pool(GROQ_KEYS) if GROQ_KEYS else None
print(f"Groq kalitlari: {len(GROQ_KEYS)} ta")


def has_keys() -> bool:
    return _pool is not None


def available(kind: str = "stt") -> bool:
    return bool(_pool and _pool.order(kind))


def _filename(path: str) -> str:
    """Fayl boshidagi belgilarga qarab kengaytma tanlaydi."""
    with open(path, "rb") as f:
        head = f.read(12)
    if head.startswith(b"OggS"):
        return "audio.ogg"
    if head.startswith(b"RIFF"):
        return "audio.wav"
    if head.startswith(b"fLaC"):
        return "audio.flac"
    if head[4:8] == b"ftyp":
        return "audio.m4a"
    if head.startswith(b"\x1a\x45\xdf\xa3"):
        return "audio.webm"
    return "audio.mp3"


def _parse(data: dict) -> dict:
    """Groq javobini bot formatiga keltiradi: segmentlar va har so'zning vaqti."""
    words = data.get("words") or []
    segs = data.get("segments") or []
    if not segs and (data.get("text") or "").strip():
        segs = [{"start": 0.0, "end": float(data.get("duration") or 0), "text": data["text"]}]
    out = [{"start": round(float(s.get("start", 0)), 2), "end": round(float(s.get("end", 0)), 2),
            "text": str(s.get("text", "")), "words": []} for s in segs]
    k = 0
    for w in words if out else []:  # har so'z o'rtasi tushgan bitta qatorga beriladi
        start, end = float(w["start"]), float(w["end"])
        while k < len(out) - 1 and (start + end) / 2 >= out[k]["end"]:
            k += 1
        out[k]["words"].append({"w": str(w.get("word", "")), "s": round(start, 2), "e": round(end, 2)})
    raw = str(data.get("language") or "").strip().lower()
    code = LANG_CODES.get(raw, raw[:2] or None)
    return {"language": code, "segments": out}


def _post_audio(key: str, name: str, fileobj):
    return requests.post(
        URL,
        headers={"Authorization": f"Bearer {key}"},
        files={"file": (name, fileobj, "application/octet-stream")},
        data={"model": GROQ_MODEL, "response_format": "verbose_json",
              "timestamp_granularities[]": ["word", "segment"]},
        timeout=TIMEOUT,
    )


def probe() -> list[tuple[int, bool, str, float]]:
    """Har kalitni 1 soniyalik jim audio bilan sinaydi. Qaytaradi: (kalit raqami, ishladimi, izoh, sekund)."""
    if _pool is None:
        return []
    sample = io.BytesIO()
    with wave.open(sample, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(bytes(32000))
    results = []
    for i, key in enumerate(_pool.keys):
        started = time.time()
        try:
            resp = _post_audio(key, "test.wav", io.BytesIO(sample.getvalue()))
        except requests.RequestException as e:
            results.append((i + 1, False, type(e).__name__, time.time() - started))
            continue
        note = ""
        if resp.status_code != 200:
            note = f"HTTP {resp.status_code}"
            try:
                note += f" {resp.json()['error']['message'][:100]}"
            except (KeyError, TypeError, ValueError):
                pass
        results.append((i + 1, resp.status_code == 200, note, time.time() - started))
    return results


def _transcribe_sync(path: str) -> dict | None:
    if _pool is None:
        return None
    for i in _pool.order("stt")[:3]:  # bitta audio uchun ko'pi bilan 3 kalit sinaladi
        try:
            with open(path, "rb") as f:
                resp = _post_audio(_pool.keys[i], _filename(path), f)
        except requests.RequestException as e:
            print(f"Groq so'rov xatosi: {type(e).__name__}")
            continue
        if resp.status_code == 200:
            print(f"Groq: audio matnga aylantirildi ({GROQ_MODEL}, kalit #{i + 1})")
            return _parse(resp.json())
        if resp.status_code == 429:
            try:
                retry = float(resp.headers.get("retry-after", DEFAULT_BLOCK))
            except ValueError:
                retry = DEFAULT_BLOCK
            _pool.block(i, retry, "stt")
            continue
        if resp.status_code in (401, 403):
            _pool.block(i, BAD_KEY_BLOCK)
            continue
        print(f"Groq javob: {resp.status_code}")
        return None  # fayl yoki so'rov xatosi: mahalliy Whisper ishlaydi
    return None


async def transcribe(path: str) -> dict | None:
    """Natija yoki None (kalitlar tugagan, xizmat yoki fayl xatosi): None bo'lsa mahalliy Whisper ishlaydi."""
    import asyncio
    return await asyncio.to_thread(_transcribe_sync, path)


CHAT_URL = "https://api.groq.com/openai/v1/chat/completions"


def chat(system: str, user: str, model: str) -> str:
    """Groq chat javobi. Ishlamasa GroqError (sababi bilan, kalitsiz)."""
    if _pool is None:
        raise GroqError("kalit yo'q", fatal=True)
    body = {"model": model, "temperature": 0.2,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
    if model.startswith("openai/gpt-oss"):
        body.update(reasoning_effort="low", include_reasoning=False)
    reason = "hamma kalitlar vaqtincha band"
    for i in _pool.order("chat")[:3]:
        try:
            resp = requests.post(CHAT_URL, headers={"Authorization": f"Bearer {_pool.keys[i]}"},
                                 json=body, timeout=(10, 60))
        except requests.RequestException as e:
            reason = type(e).__name__
            continue
        if resp.status_code == 200:
            try:
                return str(resp.json()["choices"][0]["message"]["content"])
            except (KeyError, IndexError, TypeError, ValueError):
                raise GroqError("kutilmagan javob") from None
        reason = f"HTTP {resp.status_code}"
        if resp.status_code == 429:
            try:
                retry = float(resp.headers.get("retry-after", DEFAULT_BLOCK))
            except ValueError:
                retry = DEFAULT_BLOCK
            _pool.block(i, retry, "chat")
        elif resp.status_code in (401, 403):
            _pool.block(i, BAD_KEY_BLOCK)
        else:  # model o'chirilgan yoki so'rov xatosi: boshqa kalit ham yordam bermaydi
            try:
                reason += f" {resp.json()['error']['message'][:120]}"
            except (KeyError, TypeError, ValueError):
                pass
            raise GroqError(reason, fatal=resp.status_code in (400, 404))
    raise GroqError(reason)
