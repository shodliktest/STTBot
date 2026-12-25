"""Tarjima: bir-biridan mustaqil xizmatlar zanjiri. Har bir gap butunligicha tarjima qilinadi.

Tartib: Azure (kalit bo'lsa) -> Google -> Microsoft -> Groq AI (kalit bo'lsa) -> Google Web -> MyMemory.
Bir xizmat ishlamasa, tarjima qilinmagan gaplar keyingisiga o'tadi. Hech bir kalit majburiy emas.
Ketma-ket xato bergan xizmat vaqtincha o'chiriladi, shunda userlar uni kutib qolmaydi.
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
from deep_translator import GoogleTranslator
from deep_translator import google as _google_mod

import groq_stt
from config import AZURE_KEY, AZURE_REGION, GROQ_TRANSLATE_MODEL

VERSION = "3"                 # admin testida ko'rinadi: serverda qaysi kod ishlayotganini bilish uchun
TIMEOUT = (5, 15)             # (ulanish, o'qish) sekund
DISABLE_AFTER = 3             # ketma-ket shuncha xato bo'lsa, xizmat o'chadi
DISABLE_FOR = 600             # ... shuncha sekundga
USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/129.0 Safari/537.36")
MAIN_SOURCES = ("uz", "ru", "en", "ar")  # boshqa til aniqlansa, xizmat o'zi aniqlaydi ("auto")
SAMPLE = "Men bugun maktabga bordim va do'stlarim bilan uchrashdim."
LANG_NAMES = {"uz": "Uzbek (Latin script)", "ru": "Russian", "en": "English", "ar": "Arabic"}

# deep_translator so'rovlarida timeout yo'q: javob kelmasa, abadiy osilib qoladi.
_google_mod.requests = SimpleNamespace(get=functools.partial(requests.get, timeout=TIMEOUT))


class ProviderError(Exception):
    def __init__(self, message: str, fatal: bool = False):
        super().__init__(message)
        self.fatal = fatal  # qayta urinishdan foyda yo'q (bloklangan, limit): darhol o'chiriladi


def describe(error: Exception) -> str:
    """Log va admin uchun qisqa sabab. So'rov URL'i va user matni yozilmaydi."""
    if isinstance(error, (ProviderError, groq_stt.GroqError)):
        return str(error)
    return type(error).__name__


def _source(code: str | None) -> str:
    return code if code in MAIN_SOURCES else "auto"


def _json(resp) -> object:
    if resp.status_code != 200:
        raise ProviderError(f"HTTP {resp.status_code}", fatal=resp.status_code in (401, 403, 404, 429))
    try:
        return resp.json()
    except ValueError:
        raise ProviderError("javob JSON emas (server bloklangan bo'lishi mumkin)") from None


class Provider:
    name = ""
    max_items = 1      # bitta so'rovdagi gaplar
    max_chars = 5000   # bitta so'rovdagi belgilar
    max_text = 5000    # bitta gapning eng katta uzunligi

    def __init__(self):
        self.fails = 0
        self.off_until = 0.0
        self.last_error = ""
        self._lock = threading.Lock()

    def configured(self) -> bool:
        return True

    def supports(self, source: str | None, target: str) -> bool:
        return True

    def blocked(self) -> bool:
        return time.time() < self.off_until

    def ok(self) -> None:
        with self._lock:
            self.fails, self.off_until, self.last_error = 0, 0.0, ""

    def fail(self, error: Exception) -> None:
        with self._lock:
            self.fails += 1
            self.last_error = describe(error)
            if getattr(error, "fatal", False) or self.fails >= DISABLE_AFTER:
                self.fails = 0
                self.off_until = time.time() + DISABLE_FOR
        print(f"Translate error [{self.name}]: {self.last_error}"
              + (f" (o'chirildi: {DISABLE_FOR} s)" if self.blocked() else ""))

    def translate(self, texts: list[str], target: str, source: str | None) -> list[str]:
        raise NotImplementedError


class Google(Provider):
    name = "Google"
    url = "https://translate.googleapis.com/translate_a/single"

    def translate(self, texts, target, source):
        out = []
        for text in texts:
            data = _json(requests.post(
                self.url, params={"client": "gtx", "sl": _source(source), "tl": target, "dt": "t"},
                data={"q": text}, headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT))
            try:
                out.append("".join(part[0] for part in data[0] if part and part[0]))
            except (TypeError, IndexError, KeyError):
                raise ProviderError("kutilmagan javob") from None
        return out


def _microsoft_texts(data: object, count: int) -> list[str]:
    try:
        out = [str(item["translations"][0]["text"]) for item in data]
    except (TypeError, IndexError, KeyError):
        raise ProviderError("kutilmagan javob") from None
    if len(out) != count:
        raise ProviderError("gaplar soni mos kelmadi")
    return out


class Microsoft(Provider):
    name = "Microsoft"
    url = "https://edge.microsoft.com/translate/translatetext"
    max_items = 40
    max_chars = 4000

    def translate(self, texts, target, source):
        sl = _source(source)
        resp = requests.post(
            self.url, params={"from": "" if sl == "auto" else sl, "to": target, "isEnterpriseClient": "false"},
            json=texts, headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT)
        return _microsoft_texts(_json(resp), len(texts))


class Azure(Provider):
    """Rasmiy Microsoft Translator (ixtiyoriy kalit bilan). Eng barqaror yo'l."""
    name = "Azure"
    url = "https://api.cognitive.microsofttranslator.com/translate"
    max_items = 50
    max_chars = 5000

    def configured(self):
        return bool(AZURE_KEY)

    def translate(self, texts, target, source):
        params = {"api-version": "3.0", "to": target}
        if _source(source) != "auto":
            params["from"] = source
        headers = {"Ocp-Apim-Subscription-Key": AZURE_KEY}
        if AZURE_REGION:
            headers["Ocp-Apim-Subscription-Region"] = AZURE_REGION
        resp = requests.post(self.url, params=params, headers=headers,
                             json=[{"Text": text} for text in texts], timeout=TIMEOUT)
        return _microsoft_texts(_json(resp), len(texts))


def _parse_array(raw: str, count: int) -> list[str] | None:
    """Model javobidan `count` ta satrli JSON massivni ajratadi. Mos kelmasa None."""
    match = re.search(r"\[.*\]", raw, re.S)
    if not match:
        return None
    try:
        data = json.loads(match.group(0))
    except ValueError:
        return None
    if isinstance(data, list) and len(data) == count and all(isinstance(x, str) for x in data):
        return data
    return None


class GroqAI(Provider):
    name = "Groq AI"
    max_items = 15
    max_chars = 2000

    def configured(self):
        return groq_stt.has_keys()

    def translate(self, texts, target, source):
        system = (
            "You are a professional translator. The input is a JSON array of consecutive sentences "
            f"from one speech recording. Translate each of them into {LANG_NAMES.get(target, target)} "
            "as a whole, natural sentence, using the neighbouring sentences as context. "
            "Reply with ONLY a JSON array of strings: exactly one translation per input sentence, same order."
        )
        raw = groq_stt.chat(system, json.dumps(texts, ensure_ascii=False), GROQ_TRANSLATE_MODEL)
        out = _parse_array(raw, len(texts))
        if out is None:
            raise ProviderError("javob formati noto'g'ri")
        return out


class GoogleWeb(Provider):
    name = "Google Web"

    def translate(self, texts, target, source):
        return [GoogleTranslator(source=_source(source), target=target).translate(text) or "" for text in texts]


class MyMemory(Provider):
    name = "MyMemory"
    url = "https://api.mymemory.translated.net/get"
    max_text = 450  # xizmat chegarasi 500 belgi
    codes = {"uz": "uz-UZ", "ru": "ru-RU", "en": "en-GB", "ar": "ar-SA", "tr": "tr-TR",
             "kk": "kk-KZ", "ky": "ky-KG", "tg": "tg-TJ", "de": "de-DE", "fr": "fr-FR"}

    def supports(self, source, target):
        return source in self.codes and target in self.codes  # manba tili majburiy

    def translate(self, texts, target, source):
        out = []
        for text in texts:
            data = _json(requests.get(
                self.url, params={"q": text, "langpair": f"{self.codes[source]}|{self.codes[target]}"},
                timeout=TIMEOUT))
            try:
                status = str(data["responseStatus"])
                translated = str(data["responseData"]["translatedText"] or "")
            except (TypeError, KeyError):
                raise ProviderError("kutilmagan javob") from None
            if status != "200" or translated.startswith("MYMEMORY WARNING"):
                raise ProviderError(f"limit yoki xato ({status})", fatal=True)
            out.append(translated)
        return out


PROVIDERS: list[Provider] = [Azure(), Google(), Microsoft(), GroqAI(), GoogleWeb(), MyMemory()]


def _unchanged(text: str, translated: str) -> bool:
    """Uzun gap o'zgarmay qaytgan bo'lsa, xizmat uni tarjima qilmagan."""
    def norm(value: str) -> str:
        return re.sub(r"\W+", " ", value).strip().casefold()
    return len(text.split()) >= 4 and norm(text) == norm(translated)


def _groups(idx: list[int], texts: list[str], max_items: int, max_chars: int):
    group, size = [], 0
    for i in idx:
        if group and (len(group) >= max_items or size + len(texts[i]) > max_chars):
            yield group
            group, size = [], 0
        group.append(i)
        size += len(texts[i])
    if group:
        yield group


async def translate_many(texts: list[str], target: str, source: str | None) -> tuple[list[str], int]:
    """Qaytaradi: (tarjimalar, tarjima topilmagan gaplar soni). Topilmaganining o'rni bo'sh qoladi."""
    result = [""] * len(texts)
    same: dict[int, str] = {}
    used: dict[str, int] = {}
    idx = [i for i, text in enumerate(texts) if text.strip()]
    for provider in PROVIDERS:
        pending = [i for i in idx if not result[i] and len(texts[i]) <= provider.max_text]
        if not pending or not provider.configured() or provider.blocked() or not provider.supports(source, target):
            continue
        for group in _groups(pending, texts, provider.max_items, provider.max_chars):
            try:
                out = await asyncio.to_thread(provider.translate, [texts[i] for i in group], target, source)
            except Exception as e:
                provider.fail(e)
                if provider.blocked():
                    break
                continue
            provider.ok()
            for i, value in zip(group, out):
                value = (value or "").strip()
                if not value:
                    continue
                if _unchanged(texts[i], value):
                    same[i] = value  # keyingi xizmat yaxshiroq bersa, o'shanisi olinadi
                    continue
                result[i] = value
                used[provider.name] = used.get(provider.name, 0) + 1
    for i, value in same.items():  # gap haqiqatan o'zgarmasligi ham mumkin (ism, boshqa til)
        result[i] = result[i] or value
    failed = sum(1 for i in idx if not result[i])
    print(f"Tarjima v{VERSION}: {len(idx)} gap -> {target}, xizmatlar: {used or '-'}, qolgani: {failed}")
    return result, failed


def errors() -> str:
    """Har xizmatning oxirgi xatosi (admin xabari uchun)."""
    return "\n".join(f"{p.name}: {p.last_error}" for p in PROVIDERS if p.last_error)


async def self_test(target: str = "ru", source: str = "uz") -> list[tuple[str, bool | None, str, float]]:
    """Har xizmatni alohida sinaydi. Qaytaradi: (nom, ishladimi yoki None=kalit yo'q, izoh, sekund)."""
    async def run(provider: Provider):
        if not provider.configured():
            return provider.name, None, "kalit yo'q", 0.0
        started = time.time()
        try:
            out = (await asyncio.to_thread(provider.translate, [SAMPLE], target, source))[0].strip()
        except Exception as e:
            return provider.name, False, describe(e), time.time() - started
        if not out or _unchanged(SAMPLE, out):
            return provider.name, False, "tarjima qilmadi", time.time() - started
        provider.ok()  # o'chirib qo'yilgan bo'lsa, qayta yoqiladi
        return provider.name, True, out, time.time() - started

    return list(await asyncio.gather(*(run(p) for p in PROVIDERS)))
