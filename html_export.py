"""Transkriptni TXT va interaktiv HTML ko'rinishida tayyorlash.

HTML sahifa bitta fayl: CSS, JS, ma'lumot va (berilsa) audio ichiga o'rnatilgan.
Audio bo'lsa, pleer va so'zma-so'z karaoke subtitr ishlaydi. Internet va server kerak emas.
"""
from __future__ import annotations

import base64
import html
import json
import re
from datetime import datetime

_TOKEN = re.compile(r"__(TITLE|META|TR_BTN|CSS|JS|DATA|SEGMENTS|PLAYER|BODY_CLASS|LANG|L_[a-z_]+?)__")
HTML_VERSION = 3  # arxivdagi eski HTML (audiosiz) qayta ishlatilmasligi uchun


# Sahifadagi yozuvlar: (o'zbek, rus, ingliz)
_UI = {
    "sections": ("bo'lim", "фрагм.", "parts"),
    "search": ("Matndan qidirish ( / )", "Поиск по тексту ( / )", "Search the text ( / )"),
    "prev": ("Oldingi natija", "Предыдущий результат", "Previous result"),
    "next": ("Keyingi natija", "Следующий результат", "Next result"),
    "time": ("Vaqt", "Время", "Time"),
    "translation": ("Tarjima", "Перевод", "Translation"),
    "smaller": ("Shriftni kichraytirish", "Уменьшить шрифт", "Smaller text"),
    "larger": ("Shriftni kattalashtirish", "Увеличить шрифт", "Larger text"),
    "theme": ("Mavzuni almashtirish", "Сменить тему", "Switch theme"),
    "copy": ("Nusxa", "Копировать", "Copy"),
    "top": ("Yuqoriga", "Наверх", "Top"),
    "seek": ("Audio joyi", "Позиция аудио", "Audio position"),
    "back": ("5 soniya orqaga", "На 5 секунд назад", "Back 5 seconds"),
    "fwd": ("5 soniya oldinga", "На 5 секунд вперёд", "Forward 5 seconds"),
    "play": ("Ijro etish", "Воспроизвести", "Play"),
    "pause": ("Pauza", "Пауза", "Pause"),
    "rate": ("Tezlik", "Скорость", "Speed"),
    "follow": ("Matnni avtomatik surish", "Автопрокрутка текста", "Auto-scroll the text"),
    "audio_error": ("Bu brauzer audioni ijro eta olmadi. Faylni Chrome'da oching.",
                    "Браузер не смог воспроизвести аудио. Откройте файл в Chrome.",
                    "This browser could not play the audio. Open the file in Chrome."),
    "none": ("Topilmadi", "Не найдено", "Not found"),
    "copy_fail": ("Nusxalab bo'lmadi", "Не удалось скопировать", "Could not copy"),
    "copied": ("Matn nusxalandi ✅", "Текст скопирован ✅", "Text copied ✅"),
    "copied_part": ("Bo'lim nusxalandi ✅", "Фрагмент скопирован ✅", "Part copied ✅"),
}


def ui_labels(lang: str) -> dict[str, str]:
    index = {"uz": 0, "ru": 1, "en": 2}.get(lang, 0)
    return {key: values[index] for key, values in _UI.items()}


def stamp(seconds: float) -> str:
    total = max(0, int(seconds))
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def _letters(value: str) -> str:
    return re.sub(r"\W+", "", value).casefold()


def _align_words(text: str, words: list[dict]) -> list[dict]:
    """So'z matni qator matnidan, vaqti so'zlar ro'yxatidan olinadi.

    Groq/OpenAI so'zlarni bo'shliq va tinish belgisisiz qaytaradi, faster-whisper esa bo'shliq bilan.
    """
    joined = "".join(w["w"] for w in words)
    if not words or joined.split() == text.split() and (joined[:1].isspace() or len(words) > len(text.split())):
        return words  # faster-whisper formati (bo'shliqli) yoki bo'shliqsiz yoziladigan til
    owner = [i for i, w in enumerate(words) for _ in _letters(w["w"])]  # har harf qaysi so'zniki
    if not owner:
        return []
    out, pos = [], 0
    for token in text.split():
        size = len(_letters(token))
        first = words[owner[min(pos, len(owner) - 1)]]
        last = words[owner[min(pos + max(size, 1) - 1, len(owner) - 1)]]
        pos += size
        out.append({"w": " " + token, "s": first["s"], "e": last["e"]})
    return out


def clean_segments(segments) -> list[dict]:
    rows = []
    for seg in segments or []:
        text = str(seg.get("text", "")).strip()
        if not text:
            continue
        start = float(seg.get("start", 0) or 0)
        words = []
        for w in seg.get("words") or []:
            token = str(w.get("w", w.get("word", "")))
            if not token.strip():
                continue
            s = float(w.get("s", w.get("start", start)) or 0)
            e = float(w.get("e", w.get("end", s)) or s)
            words.append({"w": token, "s": round(s, 2), "e": round(e, 2)})
        rows.append({
            "start": start,
            "end": float(seg.get("end", start) or start),
            "text": text,
            "tr": str(seg.get("tr") or "").strip(),
            "words": _align_words(text, words),
        })
    return rows


def _words_html(words: list[dict]) -> tuple[str, str]:
    """(span'li HTML, oddiy matn). So'z oldidagi bo'shliq span'dan tashqarida qoladi."""
    parts, plain = [], []
    for i, word in enumerate(words):
        token = word["w"].strip()
        lead = " " if i and word["w"][:1].isspace() else ""
        parts.append(f'{lead}<span class="w" data-s="{word["s"]:.2f}" data-e="{word["e"]:.2f}">{html.escape(token)}</span>')
        plain.append(lead + token)
    return "".join(parts), "".join(plain)


def _player_html(audio: bytes, mime: str, labels: dict[str, str]) -> str:
    mime = mime if re.fullmatch(r"audio/[\w.+-]+", mime or "") else "audio/mpeg"
    encoded = base64.b64encode(audio).decode("ascii")
    player = re.sub(r"__L_([a-z_]+?)__", lambda m: html.escape(labels[m.group(1)], quote=True), _PLAYER)
    return player.replace("__AUDIO__", f'<script id="stt-audio" type="application/octet-stream" data-mime="{mime}">{encoded}</script>')


def build_txt(segments, view: str = "split") -> str:
    """`split` — har bo'lak vaqt belgisi bilan. `full` — yaxlit matn."""
    blocks = []
    for row in clean_segments(segments):
        if view == "split":
            block = f"[{stamp(row['start'])}] {row['text']}"
        else:
            block = row["text"]
        if row["tr"]:
            block += f"\n   ({row['tr']})" if view == "split" else f"\n({row['tr']})"
        blocks.append(block)
    return "\n\n".join(blocks)


def _safe_json(obj) -> str:
    """JSON'ni <script> ichiga xavfsiz joylash uchun belgilarni escape qiladi."""
    return (json.dumps(obj, ensure_ascii=False)
            .replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026"))


def _safe_filename(title: str) -> str:
    cleaned = re.sub(r"[^\w\- ]+", "", title, flags=re.UNICODE).strip()
    return (cleaned[:60] or "transkript")


MAX_EMBED_AUDIO = 30 * 1024 * 1024


def build_html(segments, title: str, *, source: str = "", created: str | None = None,
               audio: bytes | None = None, mime: str = "audio/mpeg", lang: str = "uz") -> str:
    labels = ui_labels(lang)
    rows = clean_segments(segments)
    if audio and len(audio) > MAX_EMBED_AUDIO:  # bot 50 MB dan katta hujjat yubora olmaydi
        audio = None
    has_tr = any(r["tr"] for r in rows)
    duration = stamp(max((r["start"] for r in rows), default=0))
    created = created or datetime.now().strftime("%Y-%m-%d %H:%M")

    pills = [f"⏱ {duration}", f"📝 {len(rows)} {labels['sections']}", f"📅 {created}"]
    if source:
        pills.append(f"🎧 {source}")
    meta = "".join(f'<span class="pill">{html.escape(p)}</span>' for p in pills)

    items = []
    for i, row in enumerate(rows):
        label = stamp(row["start"])
        if row["words"]:
            body, plain_text = _words_html(row["words"])
        else:
            body, plain_text = html.escape(row["text"]), row["text"]
        raw = html.escape(plain_text, quote=True)
        tr = ""
        if row["tr"]:
            tr = f'<p class="tr" dir="auto" data-raw="{html.escape(row["tr"], quote=True)}">{html.escape(row["tr"])}</p>'
        items.append(
            f'<article class="seg" data-i="{i}" data-s="{row["start"]:.2f}">'
            f'<button class="ts" type="button" aria-label="{label}">{label}</button>'
            f'<div class="body"><p class="orig" dir="auto" data-raw="{raw}">{body}</p>{tr}</div>'
            f'</article>'
        )

    tr_btn = (f'<button class="btn" id="toggleTr" type="button" aria-pressed="true">🌍 {labels["translation"]}</button>'
              if has_tr else "")
    plain = build_txt(rows, "split")
    data = {"title": title, "filename": f"{_safe_filename(title)}.txt", "plain": plain, "t": labels}

    values = {
        "TITLE": html.escape(title),
        "META": meta,
        "TR_BTN": tr_btn,
        "CSS": _CSS,
        "JS": _JS,
        "DATA": _safe_json(data),
        "SEGMENTS": "\n".join(items),
        "PLAYER": _player_html(audio, mime, labels) if audio else "",
        "LANG": lang if lang in ("uz", "ru", "en") else "uz",
        **{f"L_{key}": html.escape(value, quote=True) for key, value in labels.items()},
        "BODY_CLASS": "has-audio" if audio else "",
    }
    return _TOKEN.sub(lambda m: values[m.group(1)], _TEMPLATE)


_TEMPLATE = """<!doctype html>
<html lang="__LANG__">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light dark">
<title>__TITLE__</title>
<style>__CSS__</style>
</head>
<body class="__BODY_CLASS__">
<div class="progress" id="progress"></div>
<header class="hero">
  <h1>__TITLE__</h1>
  <div class="meta">__META__</div>
</header>
<div class="toolbar"><div class="toolbar-inner">
  <input type="search" id="q" placeholder="__L_search__" aria-label="__L_search__" autocomplete="off">
  <span class="count" id="count" aria-live="polite"></span>
  <button class="btn" id="prev" type="button" aria-label="__L_prev__">↑</button>
  <button class="btn" id="next" type="button" aria-label="__L_next__">↓</button>
  <button class="btn" id="toggleTs" type="button" aria-pressed="true">⏱ __L_time__</button>
  __TR_BTN__
  <button class="btn" id="fsDown" type="button" aria-label="__L_smaller__">A−</button>
  <button class="btn" id="fsUp" type="button" aria-label="__L_larger__">A+</button>
  <button class="btn" id="theme" type="button" aria-label="__L_theme__">🌓</button>
  <button class="btn" id="copy" type="button">📋 __L_copy__</button>
  <button class="btn" id="dl" type="button">⬇️ TXT</button>
</div></div>
<main id="list">__SEGMENTS__</main>
<button class="btn toTop" id="top" type="button">↑ __L_top__</button>
<div id="toast" role="status" aria-live="polite"></div>
__PLAYER__
<script id="stt-data" type="application/json">__DATA__</script>
<script>__JS__</script>
</body>
</html>
"""

_PLAYER = """<div class="player" id="player">
  <div class="player-in">
    <input type="range" id="seek" min="0" max="1000" value="0" aria-label="__L_seek__">
    <div class="player-row">
      <span class="time" id="curTime">00:00</span>
      <button class="btn" id="back" type="button" aria-label="__L_back__">−5s</button>
      <button class="btn play" id="play" type="button" aria-label="__L_play__">▶</button>
      <button class="btn" id="fwd" type="button" aria-label="__L_fwd__">+5s</button>
      <select class="btn" id="rate" aria-label="__L_rate__">
        <option value="0.75">0.75×</option><option value="1" selected>1×</option>
        <option value="1.25">1.25×</option><option value="1.5">1.5×</option><option value="2">2×</option>
      </select>
      <button class="btn" id="follow" type="button" aria-pressed="true" aria-label="__L_follow__">📍</button>
      <span class="time" id="durTime">--:--</span>
    </div>
    <div class="player-error" id="audioError" hidden>__L_audio_error__</div>
  </div>
</div>
<audio id="audio" preload="metadata"></audio>
__AUDIO__"""

_CSS = """
:root{--bg:#f6f7fb;--surface:#ffffff;--text:#1b1d26;--muted:#6b7085;--line:#e3e6ef;--accent:#4f46e5;--accent-soft:#eceefe;--mark:#fde68a;--current:#c7d2fe;--radius:14px;color-scheme:light}
:root[data-theme="dark"]{--bg:#0e1017;--surface:#161923;--text:#e8eaf3;--muted:#9197ad;--line:#272c3a;--accent:#8e90ff;--accent-soft:#1d2140;--mark:#79570f;--current:#363a72;color-scheme:dark}
@media (prefers-color-scheme: dark){
  :root:not([data-theme="light"]){--bg:#0e1017;--surface:#161923;--text:#e8eaf3;--muted:#9197ad;--line:#272c3a;--accent:#8e90ff;--accent-soft:#1d2140;--mark:#79570f;--current:#363a72;color-scheme:dark}
}
*{box-sizing:border-box}
html{scroll-behavior:smooth}
body{margin:0;background:var(--bg);color:var(--text);font-family:system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;font-size:var(--fs,17px);line-height:1.7;-webkit-font-smoothing:antialiased}
.progress{position:fixed;top:0;left:0;height:3px;width:0;background:linear-gradient(90deg,var(--accent),#c084fc);z-index:20;transition:width .1s linear}
.hero{max-width:840px;margin:0 auto;padding:32px 20px 12px}
h1{font-size:1.45rem;line-height:1.3;margin:0 0 10px;letter-spacing:-.01em}
.meta{display:flex;flex-wrap:wrap;gap:8px}
.pill{background:var(--accent-soft);color:var(--accent);font-size:.82rem;padding:4px 11px;border-radius:999px;font-weight:500}
.toolbar{position:sticky;top:0;z-index:10;background:var(--bg);opacity:.97;border-bottom:1px solid var(--line)}
.toolbar-inner{max-width:840px;margin:0 auto;padding:10px 20px;display:flex;flex-wrap:wrap;gap:8px;align-items:center}
input[type=search]{flex:1 1 200px;min-width:0;padding:9px 16px;border-radius:999px;border:1px solid var(--line);background:var(--surface);color:var(--text);font:inherit;font-size:.92rem}
input[type=search]:focus{outline:2px solid var(--accent);outline-offset:1px}
.btn{border:1px solid var(--line);background:var(--surface);color:var(--text);padding:7px 13px;border-radius:999px;font:inherit;font-size:.85rem;cursor:pointer;white-space:nowrap;transition:border-color .15s,background .15s}
.btn:hover{border-color:var(--accent)}
.btn:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
.btn[aria-pressed="true"]{background:var(--accent-soft);border-color:var(--accent);color:var(--accent)}
.count{font-size:.85rem;color:var(--muted);min-width:64px;text-align:center;font-variant-numeric:tabular-nums}
main{max-width:840px;margin:0 auto;padding:10px 20px 100px}
.seg{display:grid;grid-template-columns:auto 1fr;gap:14px;padding:14px 16px;border-radius:var(--radius);border:1px solid transparent;transition:background .2s,border-color .2s,box-shadow .2s;cursor:default}
.seg:hover{background:var(--surface);border-color:var(--line)}
.seg.focus{box-shadow:inset 3px 0 0 var(--accent)}
.seg.current{background:var(--current);border-color:transparent}
.seg.hidden{display:none}
.ts{font:600 .78rem ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;color:var(--accent);background:var(--accent-soft);border:0;border-radius:8px;padding:4px 9px;height:fit-content;margin-top:3px;cursor:pointer}
.ts:hover{filter:brightness(.96)}
.ts:focus-visible{outline:2px solid var(--accent)}
.orig{margin:0;overflow-wrap:anywhere}
.tr{margin:6px 0 0;color:var(--muted);font-style:italic;border-left:3px solid var(--accent);padding-left:12px;overflow-wrap:anywhere}
mark{background:var(--mark);color:inherit;border-radius:4px;padding:0 2px}
.no-ts .ts{display:none}
.no-ts .seg{grid-template-columns:1fr}
.no-tr .tr{display:none}
.toTop{position:fixed;right:18px;bottom:18px;opacity:0;pointer-events:none;transition:opacity .2s}
.toTop.show{opacity:1;pointer-events:auto}
#toast{position:fixed;left:50%;bottom:24px;transform:translate(-50%,20px);opacity:0;background:var(--text);color:var(--bg);padding:10px 18px;border-radius:999px;font-size:.9rem;transition:opacity .25s,transform .25s;pointer-events:none;z-index:30}
#toast.show{opacity:1;transform:translate(-50%,0)}
@media (max-width:560px){
  .hero{padding:24px 16px 8px}
  main{padding:8px 12px 100px}
  .toolbar-inner{padding:10px 12px}
  .seg{padding:12px;gap:10px}
}
.w{border-radius:4px;transition:background .12s,color .12s}
.has-audio .w,.has-audio .orig{cursor:pointer}
.w.hit{background:var(--mark)}
.seg.playing{background:var(--surface);border-color:var(--accent)}
.seg.playing .w.said{color:var(--accent)}
.seg.playing .w.now{background:var(--accent);color:#fff;box-shadow:0 0 0 2px var(--accent)}
.seg.playing:not(:has(.w)) .orig{color:var(--accent);font-weight:600}
.player{position:fixed;left:0;right:0;bottom:0;z-index:25;background:var(--surface);border-top:1px solid var(--line);box-shadow:0 -6px 24px rgba(0,0,0,.12);padding:8px 12px calc(10px + env(safe-area-inset-bottom))}
.player-in{max-width:840px;margin:0 auto}
.player input[type=range]{width:100%;accent-color:var(--accent);margin:0 0 6px}
.player-row{display:flex;align-items:center;justify-content:center;gap:6px}
.player-row .btn{padding:6px 10px}
.player-row .play{min-width:56px;font-size:1.1rem;background:var(--accent);border-color:var(--accent);color:#fff}
.time{font:600 .78rem ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;color:var(--muted);min-width:44px;text-align:center}
.player-error{color:#dc2626;font-size:.85rem;text-align:center;margin-top:6px}
.has-audio main{padding-bottom:190px}
.has-audio .toTop{bottom:120px}
.has-audio #toast{bottom:130px}
@media (max-width:400px){.time{display:none}}
@media print{
  .toolbar,.progress,.toTop,#toast,.player{display:none!important}
  body{background:#fff;color:#000}
  .seg{break-inside:avoid;border:0}
  .seg:hover{background:none}
}
"""

_JS = r"""
(function () {
  "use strict";
  var DATA = JSON.parse(document.getElementById("stt-data").textContent);
  var root = document.documentElement, body = document.body;
  var list = document.getElementById("list");
  var segs = [].slice.call(list.querySelectorAll(".seg"));
  var input = document.getElementById("q");
  var counter = document.getElementById("count");
  var toast = document.getElementById("toast");
  var bar = document.getElementById("progress");
  var topBtn = document.getElementById("top");
  var tsBtn = document.getElementById("toggleTs");
  var trBtn = document.getElementById("toggleTr");
  var matches = [], cur = -1, timer = null;

  function store(k, v) { try { localStorage.setItem(k, v); } catch (e) {} }
  function load(k) { try { return localStorage.getItem(k); } catch (e) { return null; } }
  function setPressed(btn, on) { if (btn) btn.setAttribute("aria-pressed", on ? "true" : "false"); }

  var ESC = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
  function esc(s) { return s.replace(/[&<>"']/g, function (c) { return ESC[c]; }); }

  function say(msg) {
    toast.textContent = msg;
    toast.classList.add("show");
    clearTimeout(say.t);
    say.t = setTimeout(function () { toast.classList.remove("show"); }, 1700);
  }

  function copyText(text, okMsg) {
    function fallback() {
      var ta = document.createElement("textarea");
      ta.value = text;
      ta.setAttribute("readonly", "");
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      var ok = false;
      try { ok = document.execCommand("copy"); } catch (e) {}
      document.body.removeChild(ta);
      say(ok ? okMsg : DATA.t.copy_fail);
    }
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(text).then(function () { say(okMsg); }, fallback);
    } else {
      fallback();
    }
  }

  // So'z span'lari bor qatorda ularni buzmasdan belgilaymiz.
  function highlightWords(p, term) {
    var ranges = [], text = p.textContent.toLowerCase(), t = term.toLowerCase(), i = 0;
    while (t && (i = text.indexOf(t, i)) !== -1) { ranges.push([i, i + t.length]); i += t.length; }
    var pos = 0;
    [].forEach.call(p.childNodes, function (node) {
      var end = pos + node.textContent.length;
      if (node.nodeType === 1) {
        var from = pos;
        node.classList.toggle("hit", ranges.some(function (r) { return r[0] < end && r[1] > from; }));
      }
      pos = end;
    });
  }

  function highlight(el, term) {
    el.querySelectorAll(".orig, .tr").forEach(function (p) {
      if (p.querySelector(".w")) { highlightWords(p, term); return; }
      var raw = p.getAttribute("data-raw") || "";
      if (!term) { p.textContent = raw; return; }
      var re = new RegExp(term.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"), "gi");
      var out = "", last = 0, m;
      while ((m = re.exec(raw)) !== null) {
        out += esc(raw.slice(last, m.index)) + "<mark>" + esc(m[0]) + "</mark>";
        last = m.index + m[0].length;
        if (m[0].length === 0) re.lastIndex++;
      }
      p.innerHTML = out + esc(raw.slice(last));
    });
  }

  function matchesTerm(el, term) {
    var t = term.toLowerCase();
    return [".orig", ".tr"].some(function (sel) {
      var p = el.querySelector(sel);
      return !!p && (p.getAttribute("data-raw") || "").toLowerCase().indexOf(t) !== -1;
    });
  }

  function go(step) {
    if (!matches.length) return;
    var len = matches.length;
    if (cur >= 0) matches[cur].classList.remove("current");
    if (cur < 0) cur = step < 0 ? len - 1 : 0;
    else cur = (cur + step + len) % len;
    matches[cur].classList.add("current");
    matches[cur].scrollIntoView({ behavior: "smooth", block: "center" });
    counter.textContent = (cur + 1) + " / " + len;
  }

  function runSearch() {
    var term = input.value.trim();
    matches = [];
    cur = -1;
    segs.forEach(function (el) {
      var hit = !term || matchesTerm(el, term);
      el.classList.toggle("hidden", !hit);
      el.classList.remove("current");
      highlight(el, term);
      if (term && hit) matches.push(el);
    });
    if (!term) { counter.textContent = segs.length + " " + DATA.t.sections; return; }
    if (!matches.length) { counter.textContent = DATA.t.none; return; }
    go(1);
  }

  input.addEventListener("input", function () {
    clearTimeout(timer);
    timer = setTimeout(runSearch, 150);
  });
  input.addEventListener("keydown", function (e) {
    if (e.key === "Enter") {
      e.preventDefault();
      if (!matches.length) runSearch();
      go(e.shiftKey ? -1 : 1);
    } else if (e.key === "Escape") {
      input.value = "";
      runSearch();
      input.blur();
    }
  });
  document.addEventListener("keydown", function (e) {
    if (e.target !== input && e.key === "/") { e.preventDefault(); input.focus(); }
  });
  document.getElementById("next").onclick = function () { go(1); };
  document.getElementById("prev").onclick = function () { go(-1); };

  tsBtn.onclick = function () {
    var hidden = body.classList.toggle("no-ts");
    setPressed(tsBtn, !hidden);
    store("stt-ts", hidden ? "0" : "1");
  };
  if (trBtn) trBtn.onclick = function () {
    var hidden = body.classList.toggle("no-tr");
    setPressed(trBtn, !hidden);
    store("stt-tr", hidden ? "0" : "1");
  };
  if (load("stt-ts") === "0") { body.classList.add("no-ts"); setPressed(tsBtn, false); }
  if (trBtn && load("stt-tr") === "0") { body.classList.add("no-tr"); setPressed(trBtn, false); }

  var fs = parseInt(load("stt-fs"), 10) || 17;
  function applyFs() {
    fs = Math.min(24, Math.max(13, fs));
    root.style.setProperty("--fs", fs + "px");
    store("stt-fs", String(fs));
  }
  document.getElementById("fsUp").onclick = function () { fs += 1; applyFs(); };
  document.getElementById("fsDown").onclick = function () { fs -= 1; applyFs(); };
  applyFs();

  function applyTheme(t) { root.setAttribute("data-theme", t); store("stt-theme", t); }
  var savedTheme = load("stt-theme");
  if (savedTheme) applyTheme(savedTheme);
  document.getElementById("theme").onclick = function () {
    var current = root.getAttribute("data-theme");
    var dark = current === "dark" ||
      (!current && window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches);
    applyTheme(dark ? "light" : "dark");
  };

  document.getElementById("copy").onclick = function () { copyText(DATA.plain, DATA.t.copied); };
  document.getElementById("dl").onclick = function () {
    var blob = new Blob([DATA.plain], { type: "text/plain;charset=utf-8" });
    var url = URL.createObjectURL(blob);
    var a = document.createElement("a");
    a.href = url;
    a.download = DATA.filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(function () { URL.revokeObjectURL(url); }, 1000);
  };

  list.addEventListener("click", function (e) {
    var seg = e.target.closest(".seg");
    if (!seg) return;
    var btn = e.target.closest(".ts");
    if (seekTo) {
      var word = e.target.closest(".w");
      if (word) { seekTo(parseFloat(word.getAttribute("data-s"))); return; }
      if (btn || e.target.closest(".orig")) { seekTo(parseFloat(seg.getAttribute("data-s"))); return; }
    }
    if (btn) {
      var raw = seg.querySelector(".orig").getAttribute("data-raw") || "";
      copyText("[" + btn.textContent + "] " + raw, DATA.t.copied_part);
      return;
    }
    segs.forEach(function (s) { s.classList.remove("focus"); });
    seg.classList.add("focus");
  });

  // ---------- Audio pleer va karaoke ----------
  var seekTo = null;
  var audioNode = document.getElementById("stt-audio");
  if (audioNode) (function () {
    var audio = document.getElementById("audio");
    var playBtn = document.getElementById("play");
    var seek = document.getElementById("seek");
    var curEl = document.getElementById("curTime");
    var durEl = document.getElementById("durTime");
    var followBtn = document.getElementById("follow");
    var errBox = document.getElementById("audioError");
    var starts = segs.map(function (s) { return parseFloat(s.getAttribute("data-s")); });
    var active = -1, follow = true, dragging = false, frame = 0;

    try {
      var bin = atob(audioNode.textContent.trim());
      var bytes = new Uint8Array(bin.length);
      for (var i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
      audio.src = URL.createObjectURL(new Blob([bytes], { type: audioNode.getAttribute("data-mime") }));
      audioNode.textContent = "";  // base64 nusxasi xotirada qolmasin
    } catch (e) { errBox.hidden = false; }

    function fmt(t) {
      t = Math.max(0, Math.floor(t || 0));
      var h = Math.floor(t / 3600), m = Math.floor(t % 3600 / 60), s = t % 60;
      function two(n) { return (n < 10 ? "0" : "") + n; }
      return (h ? two(h) + ":" : "") + two(m) + ":" + two(s);
    }
    function duration() { return isFinite(audio.duration) ? audio.duration : 0; }

    function findSeg(t) {
      var lo = 0, hi = starts.length - 1, found = -1;
      while (lo <= hi) {
        var mid = (lo + hi) >> 1;
        if (starts[mid] <= t) { found = mid; lo = mid + 1; } else hi = mid - 1;
      }
      return found;
    }

    function clearSeg(el) {
      el.classList.remove("playing");
      el.querySelectorAll(".w").forEach(function (w) { w.classList.remove("now", "said"); });
    }

    function sync() {
      var t = audio.currentTime;
      if (!dragging && duration()) seek.value = Math.round(t / duration() * 1000);
      curEl.textContent = fmt(t);
      var i = findSeg(t + 0.05);
      if (i !== active) {
        if (active >= 0) clearSeg(segs[active]);
        active = i;
        if (i >= 0) {
          segs[i].classList.add("playing");
          if (follow && !audio.paused && !segs[i].classList.contains("hidden")) {
            segs[i].scrollIntoView({ behavior: "smooth", block: "center" });
          }
        }
      }
      if (i < 0) return;
      var words = segs[i].querySelectorAll(".w"), last = -1;
      for (var k = 0; k < words.length; k++) {
        if (parseFloat(words[k].getAttribute("data-s")) <= t + 0.05) last = k;
      }
      words.forEach(function (w, k) {
        w.classList.toggle("said", k < last);
        w.classList.toggle("now", k === last);
      });
    }

    function loop() { sync(); if (!audio.paused) frame = requestAnimationFrame(loop); }
    function play() { var p = audio.play(); if (p && p.catch) p.catch(function () {}); }
    function toggle() { if (audio.paused) play(); else audio.pause(); }
    function jump(t) {
      audio.currentTime = Math.max(0, duration() ? Math.min(t, duration()) : t);
      sync();
    }
    seekTo = function (t) { jump(t); play(); };

    audio.addEventListener("play", function () {
      playBtn.textContent = "⏸"; playBtn.setAttribute("aria-label", DATA.t.pause);
      cancelAnimationFrame(frame); loop();
    });
    audio.addEventListener("pause", function () {
      playBtn.textContent = "▶"; playBtn.setAttribute("aria-label", DATA.t.play);
      cancelAnimationFrame(frame); sync();
    });
    audio.addEventListener("loadedmetadata", function () { if (duration()) durEl.textContent = fmt(duration()); });
    audio.addEventListener("durationchange", function () { if (duration()) durEl.textContent = fmt(duration()); });
    audio.addEventListener("timeupdate", sync);
    audio.addEventListener("seeked", sync);
    audio.addEventListener("error", function () { errBox.hidden = false; });

    playBtn.onclick = toggle;
    document.getElementById("back").onclick = function () { jump(audio.currentTime - 5); };
    document.getElementById("fwd").onclick = function () { jump(audio.currentTime + 5); };
    document.getElementById("rate").onchange = function () {
      audio.defaultPlaybackRate = audio.playbackRate = parseFloat(this.value);
    };
    followBtn.onclick = function () { follow = !follow; setPressed(followBtn, follow); };
    seek.addEventListener("input", function () {
      dragging = true;
      if (duration()) curEl.textContent = fmt(seek.value / 1000 * duration());
    });
    seek.addEventListener("change", function () {
      dragging = false;
      if (duration()) jump(seek.value / 1000 * duration());
    });
    document.addEventListener("keydown", function (e) {
      if (e.code === "Space" && !/^(INPUT|SELECT|BUTTON)$/.test(e.target.tagName)) { e.preventDefault(); toggle(); }
    });
  })();

  function onScroll() {
    var h = document.documentElement.scrollHeight - window.innerHeight;
    bar.style.width = (h > 0 ? (window.scrollY / h) * 100 : 0) + "%";
    topBtn.classList.toggle("show", window.scrollY > 600);
  }
  window.addEventListener("scroll", onScroll, { passive: true });
  topBtn.onclick = function () { window.scrollTo({ top: 0, behavior: "smooth" }); };
  counter.textContent = segs.length + " " + DATA.t.sections;
  onScroll();
})();
"""
