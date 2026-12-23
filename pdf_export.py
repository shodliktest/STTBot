"""Transkriptni dizaynli PDF qilish. Faqat Python (fpdf2), tashqi ofis dasturi kerak emas.

Shriftlar `fonts/` ichida (DejaVu): lotin, kirill va arab yozuvi.
"""
from __future__ import annotations

from pathlib import Path

from fpdf import FPDF

from html_export import clean_segments, stamp

FONT_DIR = Path(__file__).with_name("fonts")

INK = (30, 32, 48)
MUTED = (112, 117, 140)
ACCENT = (79, 70, 229)
ACCENT_2 = (13, 148, 136)
BANNER = (38, 33, 92)
CHIP_BG = (236, 238, 254)
CARD_BG = (247, 248, 252)
CHIP_COLORS = ((79, 70, 229), (13, 148, 136), (219, 39, 119), (217, 119, 6))

LABELS = {
    "uz": {"sections": "bo'lim", "duration": "Davomiyligi", "audio": "Audio tili", "translation": "Tarjima"},
    "ru": {"sections": "фрагм.", "duration": "Длительность", "audio": "Язык аудио", "translation": "Перевод"},
    "en": {"sections": "parts", "duration": "Duration", "audio": "Audio language", "translation": "Translation"},
}


def _is_rtl(text: str) -> bool:
    for ch in text:
        code = ord(ch)
        if 0x0590 <= code <= 0x08FF or 0xFB1D <= code <= 0xFEFC:
            return True
        if ch.isalpha():
            return False
    return False


class _Doc(FPDF):
    footer_text = "SHodlik AI STT"

    def header(self):
        if self.page_no() > 1:
            self.set_fill_color(*ACCENT)
            self.rect(0, 0, self.w, 2.2, style="F")
            self.set_y(12)

    def footer(self):
        self.set_y(-13)
        self.set_draw_color(226, 228, 238)
        self.line(self.l_margin, self.get_y(), self.w - self.r_margin, self.get_y())
        self.set_font("dejavu", size=8)
        self.set_text_color(*MUTED)
        self.cell(self.epw / 2, 9, self.footer_text)
        self.cell(self.epw / 2, 9, f"{self.page_no()} / {{nb}}", align="R")


def _paragraph(pdf: FPDF, text: str, x: float, width: float, size: float, color, style: str = ""):
    pdf.set_font("dejavu", style, size)
    pdf.set_text_color(*color)
    pdf.set_x(x)
    pdf.multi_cell(width, size * 0.53, text, align="R" if _is_rtl(text) else "L",
                   new_x="LMARGIN", new_y="NEXT", wrapmode="WORD")


def _height(pdf: FPDF, text: str, width: float, size: float, style: str = "") -> float:
    pdf.set_font("dejavu", style, size)
    lines = pdf.multi_cell(width, size * 0.53, text, dry_run=True, output="LINES")
    return len(lines) * size * 0.53


def _banner(pdf: _Doc, title: str, meta: list[str]):
    pdf.set_font("dejavu", "B", 18)
    title_h = _height(pdf, title, pdf.w - 32, 18, "B")
    height = 26 + title_h + 12
    pdf.set_fill_color(*BANNER)
    pdf.rect(0, 0, pdf.w, height, style="F")
    pdf.set_fill_color(*ACCENT)
    pdf.rect(0, height, pdf.w * 0.6, 2.2, style="F")
    pdf.set_fill_color(*ACCENT_2)
    pdf.rect(pdf.w * 0.6, height, pdf.w * 0.4, 2.2, style="F")
    pdf.set_xy(16, 10)
    pdf.set_font("dejavu", "B", 9)
    pdf.set_text_color(165, 180, 252)
    pdf.cell(0, 6, "SHODLIK AI  •  TRANSCRIPT")
    pdf.set_y(19)
    _paragraph(pdf, title, 16, pdf.w - 32, 18, (255, 255, 255), "B")
    pdf.set_xy(16, pdf.get_y() + 3)
    pdf.set_font("dejavu", size=8.5)
    for item in meta:
        width = pdf.get_string_width(item) + 7
        if pdf.get_x() + width > pdf.w - 16:
            break
        pdf.set_fill_color(68, 62, 132)
        pdf.set_text_color(230, 232, 255)
        pdf.cell(width, 6.4, item, align="C", fill=True)
        pdf.set_x(pdf.get_x() + 2.5)
    pdf.set_y(height + 9)


def build_pdf(segments, title: str, *, view: str = "split", lang: str = "uz",
              audio_lang: str = "", created: str = "") -> bytes:
    """`split` — vaqt belgili kartalar, `full` — yaxlit matn. Tarjima bo'lsa, ostida rangli chiqadi."""
    rows = clean_segments(segments)
    labels = LABELS.get(lang, LABELS["uz"])
    pdf = _Doc(format="A4")
    pdf.add_font("dejavu", "", str(FONT_DIR / "DejaVuSans.ttf"))
    pdf.add_font("dejavu", "B", str(FONT_DIR / "DejaVuSans-Bold.ttf"))
    pdf.set_text_shaping(True)  # arab harflari to'g'ri ulanishi va o'ngdan chapga yozilishi uchun
    pdf.set_margins(16, 14, 16)
    pdf.set_auto_page_break(True, margin=18)
    pdf.set_title(title)
    pdf.add_page()

    meta = [f"{labels['duration']}: {stamp(max((r['end'] for r in rows), default=0))}",
            f"{len(rows)} {labels['sections']}"]
    if audio_lang:
        meta.append(f"{labels['audio']}: {audio_lang}")
    if created:
        meta.append(created[:16])
    _banner(pdf, title, meta)

    if view == "full":
        _full(pdf, rows)
    else:
        _cards(pdf, rows)
    return bytes(pdf.output())


def _cards(pdf: _Doc, rows: list[dict]):
    chip_w, gap = 19, 5
    for i, row in enumerate(rows):
        x = pdf.l_margin + chip_w + gap
        width = pdf.epw - chip_w - gap - 3
        text_h = _height(pdf, row["text"], width, 11)
        tr_h = _height(pdf, row["tr"], width - 4, 10) + 2.5 if row["tr"] else 0
        total = text_h + tr_h + 6
        usable = pdf.h - pdf.b_margin
        if pdf.get_y() + total > usable and total < usable - 20:
            pdf.add_page()
        top, page = pdf.get_y(), pdf.page_no()
        color = CHIP_COLORS[(i // 5) % len(CHIP_COLORS)]
        if top + total <= usable:  # bitta sahifaga sig'adigan karta uchun fon
            pdf.set_fill_color(*CARD_BG)
            pdf.rect(x - 3, top, width + 6, total, style="F", round_corners=True, corner_radius=2.5)
        pdf.set_fill_color(*color)
        pdf.rect(pdf.l_margin, top + 1.5, chip_w, 6.4, style="F", round_corners=True, corner_radius=2)
        pdf.set_xy(pdf.l_margin, top + 1.5)
        pdf.set_font("dejavu", "B", 8.5)
        pdf.set_text_color(255, 255, 255)
        pdf.cell(chip_w, 6.4, stamp(row["start"]), align="C")
        pdf.set_y(top + 3)
        _paragraph(pdf, row["text"], x, width, 11, INK)
        if row["tr"]:
            y = pdf.get_y() + 1.5
            pdf.set_y(y)
            start_page = pdf.page_no()
            _paragraph(pdf, row["tr"], x + 4, width - 4, 10, ACCENT)
            if pdf.page_no() == start_page:
                pdf.set_fill_color(*color)
                pdf.rect(x, y, 1, pdf.get_y() - y, style="F")
        if pdf.page_no() == page:
            pdf.set_y(top + total + 2.5)
        else:
            pdf.set_y(pdf.get_y() + 4)


def _full(pdf: _Doc, rows: list[dict]):
    """Bo'laklarni paragraflarga birlashtiradi (taxminan 450 belgidan, gap oxirida)."""
    groups: list[list[dict]] = [[]]
    size = 0
    for row in rows:
        groups[-1].append(row)
        size += len(row["text"])
        if size > 450 and row["text"].rstrip().endswith((".", "!", "?", "…", "؟", "۔")) or size > 900:
            groups.append([])
            size = 0
    for group in filter(None, groups):
        _paragraph(pdf, " ".join(r["text"] for r in group), pdf.l_margin, pdf.epw, 11.5, INK)
        translated = " ".join(r["tr"] for r in group if r["tr"])
        if translated:
            pdf.ln(2)
            _paragraph(pdf, translated, pdf.l_margin + 5, pdf.epw - 5, 10.5, ACCENT)
        pdf.ln(5)
