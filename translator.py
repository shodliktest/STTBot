"""Tarjima zanjiri: avval Groq LLM (gaplar bitta so'rovda), keyin MyMemory, keyin Google.

- Groq LLM gaplarni to'liq jumlalar sifatida tarjima qiladi va bir so'rovda bir nechta gapni oladi.
  Shuning uchun so'rovlar soni kam bo'ladi va tilni yaxshiroq tushunadi.
- Biror xizmat ketma-ket xato bersa, u bir muddat o'chiriladi (circuit breaker).
  Shunda hamma userlar bitta o'lik xizmatni kutib qolmaydi.
- Natija: har gap uchun tarjima yoki "" (hech bir xizmat bermagan).
"""
from __future__ import annotations

import asyncio
import functools
import json
import re
import threading
import time
from types import SimpleNamespace

import requests
from deep_translator import GoogleTranslator, MyMemoryTranslator
from deep_translator import google as _google_mod
from deep_translator import mymemory as _mymemory_mod

import groq_stt
from config import GROQ_TRANSLATE_MODEL

HTTP_TIMEOUT = 15        # har bir HTTP so'rov uchun (sekund)
DISABLE_AFTER = 3        # ketma-ket shuncha xato bo'lsa, xizmat vaqtincha o'chadi
DISABLE_FOR = 600        # o'chirilgan xizmat shuncha sekund kutadi
LLM_GROUP_ITEMS = 25     # bitta LLM so'rovida gaplar soni
LLM_GROUP_CHARS = 2500   # ... va umumiy belgilar

LANG_NAMES = {
    "uz": "Uzbek (Latin script)", "ru": "Russian", "en": "English", "ar": "Arabic",
    "tr": "Turkish", "kk": "Kazakh", "ky": "Kyrgyz", "tg": "Tajik", "tk": "Turkmen",
    "tt": "Tatar", "zh": "Chinese", "de": "German", "fr": "French", "es": "Spanish",
    "fa": "Persian",
}

# deep_translator so'rovlariga timeout qo'yamiz: Google yoki MyMemory javob bermasa, osilib qolmasin.
for _mod in (_google_mod, _mymemory_mod):
    _mod.requests = SimpleNamespace(get=functools.partial(requests.get, timeout=HTTP_TIMEOUT))


class _Breaker:
    def __init__(self, name: str):
        self.name = name
        self.fails = 0
        self.off_until = 0.0
        self.lock = threading.Lock()

    def ready(self) -> bool:
        return time.time() >= self.off_until

    def ok(self) -> None:
        with self.lock:
            self.fails = 0

    def fail(self) -> None:
        with self.lock:
            self.fails += 1
            if self.fails >= DISABLE_AFTER:
                self.fails = 0
                self.off_until = time.time() + DISABLE_FOR
                print(f"Tarjima xizmati vaqtincha o'chirildi: {self.name} ({DISABLE_FOR} soniya)")


_llm = _Breaker("groq-llm")
_mymemory_breaker = _Breaker("mymemory")
_google_breaker = _Breaker("google")


def _name(code: str | None) -> str:
    return LANG_NAMES.get(code or "", code or "auto")


# --- Groq LLM ---------------------------------------------------------------

def _parse_array(raw: str, n: int) -> list[str] | None:
    """Model javobidan n ta satrli JSON massivni ajratadi. Mos kelmasa None."""
    match = re.search(r"\[.*\]", raw, re.S)
    if not match:
        return None
    try:
        data = json.loads(match.group(0))
    except ValueError:
        return None
    if isinstance(data, dict):  # {"translations": [...]} ko'rinishi
        lists = [v for v in data.values() if isinstance(v, list)]
        data = lists[0] if lists else None
    if isinstance(data, list) and len(data) == n and all(isinstance(x, str) for x in data):
        return [x.strip() for x in data]
    return None


def _llm_group_sync(texts: list[str], target: str, source: str) -> list[str] | None:
    system = (
        f"You are a professional translator. Translate every item of the JSON array from "
        f"{_name(source)} into {_name(target)}. Translate the full meaning of each item, "
        "keep names and numbers, and do not add notes. "
        "Reply with ONLY a JSON array of strings with the same length and order as the input."
    )
    raw = groq_stt.chat(system, json.dumps(texts, ensure_ascii=False), GROQ_TRANSLATE_MODEL)
    if raw is None:
        return None
    return _parse_array(raw, len(texts))


def _groups(idx: list[int], texts: list[str]):
    group, size = [], 0
    for i in idx:
        cost = len(texts[i]) + 2
        if group and (len(group) >= LLM_GROUP_ITEMS or size + cost > LLM_GROUP_CHARS):
            yield group
            group, size = [], 0
        group.append(i)
        size += cost
    if group:
        yield group


async def _llm_pass(texts, idx, target, source, result) -> list[int]:
    """Groq orqali tarjima. Qaytaradi: hali tarjima qilinmagan indekslar."""
    if not source or not groq_stt.available() or not _llm.ready():
        return idx
    for group in _groups(idx, texts):
        out = await asyncio.to_thread(_llm_group_sync, [texts[i] for i in group], target, source)
        if out is None:
            _llm.fail()
            break  # kalitlar yo'q, limit yoki xato: qolganini line-by-line qilamiz
        _llm.ok()
        for i, value in zip(group, out):
            result[i] = value
    return [i for i in idx if not result[i]]


# --- MyMemory va Google (bitta gap) -----------------------------------------

def _mymemory(text: str, target: str, source: str) -> str:
    return MyMemoryTranslator(source=source, target=target).translate(text) or ""


def _google(text: str, target: str, source: str | None) -> str:
    return GoogleTranslator(source=source or "auto", target=target).translate(text) or ""


def _line_sync(text: str, target: str, source: str | None) -> str:
    providers = []
    if source and _mymemory_breaker.ready():
        providers.append((_mymemory_breaker, "mymemory", lambda: _mymemory(text, target, source)))
    if _google_breaker.ready():
        providers.append((_google_breaker, "google", lambda: _google(text, target, source)))
    for breaker, name, call in providers:
        try:
            out = call().strip()
        except Exception as e:
            print(f"Tarjima ({name}) xato: {type(e).__name__}: {str(e)[:120]}")
            breaker.fail()
            continue
        if out:
            breaker.ok()
            return out
        breaker.fail()
    return ""


# --- Asosiy kirish nuqtasi ---------------------------------------------------

async def translate_many(texts: list[str], target: str, source: str | None) -> tuple[list[str], int]:
    """Gaplarni tarjima qiladi. Qaytaradi: (tarjimalar ro'yxati, tarjima topilmagan gaplar soni)."""
    result = [""] * len(texts)
    idx = [i for i, text in enumerate(texts) if text.strip()]
    if not idx:
        return result, 0
    pending = await _llm_pass(texts, idx, target, source, result)
    print(f"Tarjima: {len(idx)} ta gap, Groq LLM {len(idx) - len(pending)} ta, qolgani alohida xizmatlar orqali")
    for i in pending:
        result[i] = await asyncio.to_thread(_line_sync, texts[i], target, source)
    return result, sum(1 for i in idx if not result[i])
