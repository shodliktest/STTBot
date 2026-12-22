"""Transkriptni TXT va interaktiv HTML ko'rinishida tayyorlash.

HTML sahifa bitta fayl: CSS, JS va ma'lumot ichiga o'rnatilgan, tashqi kutubxona kerak emas.
"""
from __future__ import annotations

import html
import json
import re
from datetime import datetime

_TOKEN = re.compile(r"__(TITLE|META|TR_BTN|CSS|JS|DATA|SEGMENTS)__")


def stamp(seconds: float) -> str:
    total = max(0, int(seconds))
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def clean_segments(segments) -> list[dict]:
    rows = []
    for seg in segments or []:
        text = str(seg.get("text", "")).strip()
        if not text:
            continue
        rows.append({
            "start": float(seg.get("start", 0) or 0),
            "text": text,
            "tr": str(seg.get("tr") or "").strip(),
        })
    return rows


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


def build_html(segments, title: str, *, source: str = "", created: str | None = None) -> str:
    rows = clean_segments(segments)
    has_tr = any(r["tr"] for r in rows)
    duration = stamp(max((r["start"] for r in rows), default=0))
    created = created or datetime.now().strftime("%Y-%m-%d %H:%M")

    pills = [f"⏱ {duration}", f"📝 {len(rows)} bo'lim", f"📅 {created}"]
    if source:
        pills.append(f"🎧 {source}")
    meta = "".join(f'<span class="pill">{html.escape(p)}</span>' for p in pills)

    items = []
    for i, row in enumerate(rows):
        label = stamp(row["start"])
        raw = html.escape(row["text"], quote=True)
        tr = ""
        if row["tr"]:
            tr = f'<p class="tr" data-raw="{html.escape(row["tr"], quote=True)}">{html.escape(row["tr"])}</p>'
        items.append(
            f'<article class="seg" data-i="{i}">'
            f'<button class="ts" type="button" aria-label="{label} dan boshlab nusxalash">{label}</button>'
            f'<div class="body"><p class="orig" data-raw="{raw}">{raw}</p>{tr}</div>'
            f'</article>'
        )

    tr_btn = ('<button class="btn" id="toggleTr" type="button" aria-pressed="true">🇺🇿 Tarjima</button>'
              if has_tr else "")
    plain = build_txt(rows, "split")
    data = {"title": title, "filename": f"{_safe_filename(title)}.txt", "plain": plain}

    values = {
        "TITLE": html.escape(title),
        "META": meta,
        "TR_BTN": tr_btn,
        "CSS": _CSS,
        "JS": _JS,
        "DATA": _safe_json(data),
        "SEGMENTS": "\n".join(items),
    }
    return _TOKEN.sub(lambda m: values[m.group(1)], _TEMPLATE)


_TEMPLATE = """<!doctype html>
<html lang="uz">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light dark">
<title>__TITLE__</title>
<style>__CSS__</style>
</head>
<body>
<div class="progress" id="progress"></div>
<header class="hero">
  <h1>__TITLE__</h1>
  <div class="meta">__META__</div>
</header>
<div class="toolbar"><div class="toolbar-inner">
  <input type="search" id="q" placeholder="Matndan qidirish ( / )" aria-label="Matndan qidirish" autocomplete="off">
  <span class="count" id="count" aria-live="polite"></span>
  <button class="btn" id="prev" type="button" aria-label="Oldingi natija">↑</button>
  <button class="btn" id="next" type="button" aria-label="Keyingi natija">↓</button>
  <button class="btn" id="toggleTs" type="button" aria-pressed="true">⏱ Vaqt</button>
  __TR_BTN__
  <button class="btn" id="fsDown" type="button" aria-label="Shriftni kichraytirish">A−</button>
  <button class="btn" id="fsUp" type="button" aria-label="Shriftni kattalashtirish">A+</button>
  <button class="btn" id="theme" type="button" aria-label="Mavzuni almashtirish">🌓</button>
  <button class="btn" id="copy" type="button">📋 Nusxa</button>
  <button class="btn" id="dl" type="button">⬇️ TXT</button>
</div></div>
<main id="list">__SEGMENTS__</main>
<button class="btn toTop" id="top" type="button">↑ Yuqoriga</button>
<div id="toast" role="status" aria-live="polite"></div>
<script id="stt-data" type="application/json">__DATA__</script>
<script>__JS__</script>
</body>
</html>
"""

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
@media print{
  .toolbar,.progress,.toTop,#toast{display:none!important}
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
      say(ok ? okMsg : "Nusxalab bo'lmadi");
    }
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(text).then(function () { say(okMsg); }, fallback);
    } else {
      fallback();
    }
  }

  function highlight(el, term) {
    el.querySelectorAll(".orig, .tr").forEach(function (p) {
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
    if (!term) { counter.textContent = segs.length + " ta bo'lim"; return; }
    if (!matches.length) { counter.textContent = "Topilmadi"; return; }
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

  document.getElementById("copy").onclick = function () { copyText(DATA.plain, "Matn nusxalandi ✅"); };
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
    if (btn) {
      var raw = seg.querySelector(".orig").getAttribute("data-raw") || "";
      copyText("[" + btn.textContent + "] " + raw, "Bo'lim nusxalandi ✅");
      return;
    }
    segs.forEach(function (s) { s.classList.remove("focus"); });
    seg.classList.add("focus");
  });

  function onScroll() {
    var h = document.documentElement.scrollHeight - window.innerHeight;
    bar.style.width = (h > 0 ? (window.scrollY / h) * 100 : 0) + "%";
    topBtn.classList.toggle("show", window.scrollY > 600);
  }
  window.addEventListener("scroll", onScroll, { passive: true });
  topBtn.onclick = function () { window.scrollTo({ top: 0, behavior: "smooth" }); };
  counter.textContent = segs.length + " ta bo'lim";
  onScroll();
})();
"""
