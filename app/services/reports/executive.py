"""📄 Executive PDF dvigateli (DejaVu Sans, kirill / o'zbek harflari to'liq) — barcha hisobotlar uchun bitta uslub.

- Brendli sarlavha bandi: ZIYO ZAMIR MCHJ · hisobot nomi · aniq Asia/Tashkent vaqti (har sahifada);
- KPI qatori (kartalar, oltin urg'u chizig'i);
- ustunli, chegarali jadval: sarlavha har sahifada takrorlanadi, yengil zebra, raqamlar o'ngga tekislangan;
- holat «tabletkalari»: TUGAGAN (qizil) / KAM (sariq) / YETARLI (yashil);
- pastki qator: «Ziyo Zamir MCHJ · vaqt» va «Sahifa X / Y».
Barcha matnlar `clean()` dan o'tadi: `html.unescape` (Telegram uchun escape qilingan «o&#x27;» -> «o'») va
shriftda yo'q belgilar (emoji) olib tashlanadi."""
from __future__ import annotations

import html
import io
from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence
from zoneinfo import ZoneInfo

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfgen import canvas as rl_canvas
from reportlab.platypus import Flowable, KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

FONT = "AppFont"
FONT_BOLD = "AppFont-Bold"
UZ_TZ = ZoneInfo("Asia/Tashkent")

NAVY = colors.HexColor("#0B1F33")
INK = colors.HexColor("#111827")
MUTED = colors.HexColor("#6B7280")
LINE = colors.HexColor("#E3E8EF")
ZEBRA = colors.HexColor("#F6F8FB")
EMERALD = colors.HexColor("#10B981")
GOLD = colors.HexColor("#F59E0B")
HEAD = colors.HexColor("#13283F")
PILL = {"out": (colors.HexColor("#FDE2E2"), colors.HexColor("#B91C1C")),
        "low": (colors.HexColor("#FEF3C7"), colors.HexColor("#B45309")),
        "ok": (colors.HexColor("#D1FAE5"), colors.HexColor("#047857")),
        "none": (colors.HexColor("#E5E7EB"), colors.HexColor("#374151"))}      # Belgilanmagan
BRAND = "ZIYO ZAMIR MCHJ"
BAND_H = 66
TOTAL_LABEL = "JAMI / ИТОГО"


def clean(text: Any) -> str:
    """HTML entity (&#x27; &amp; ...) -> oddiy belgi; shriftda yo'q belgilar (emoji) olib tashlanadi."""
    s = html.unescape(html.unescape(str(text if text is not None else "")))
    out = []
    for ch in s:
        o = ord(ch)
        if o < 0x2000 or 0x2000 <= o <= 0x206F or o == 0x2212:
            out.append(ch)
    return "".join(out).strip()


def para_text(text: Any) -> str:
    """Paragraph uchun xavfsiz (mini-HTML belgilari escape qilinadi)."""
    return clean(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def now_str(tz=None) -> str:
    return datetime.now(tz or UZ_TZ).strftime("%d.%m.%Y %H:%M")


def status_of(stock: float, min_stock: float) -> str:
    """out — tugagan (≤ 0), low — kam (≤ min), ok — yetarli."""
    if stock <= 0:
        return "out"
    if min_stock and stock <= min_stock:
        return "low"
    return "ok"


class Pill(Flowable):
    """Rangli holat belgisi (yumaloq to'rtburchak)."""

    def __init__(self, kind: str, text: str, size: float = 7.2) -> None:
        super().__init__()
        self.kind, self.text, self.size = kind, clean(text), size
        from reportlab.pdfbase.pdfmetrics import stringWidth
        self.width = stringWidth(self.text, FONT_BOLD, size) + 12
        self.height = size + 7

    def wrap(self, aw, ah):
        return self.width, self.height

    def draw(self):
        bg, fg = PILL.get(self.kind, PILL["ok"])
        c = self.canv
        c.setFillColor(bg)
        c.roundRect(0, 0, self.width, self.height, self.height / 2, fill=1, stroke=0)
        c.setFillColor(fg)
        c.setFont(FONT_BOLD, self.size)
        c.drawCentredString(self.width / 2, 3.6, self.text)


def _numbered_canvas(page_fmt: str):
    class NumberedCanvas(rl_canvas.Canvas):
        """Ikki bosqich: barcha sahifalar saqlanadi, keyin «Sahifa X / Y» yoziladi."""

        def __init__(self, *a, **kw):
            super().__init__(*a, **kw)
            self._saved: List[dict] = []

        def showPage(self):
            self._saved.append(dict(self.__dict__))
            self._startPage()

        def save(self):
            total = len(self._saved)
            for state in self._saved:
                self.__dict__.update(state)
                self.setFont(FONT, 7.5)
                self.setFillColor(MUTED)
                self.drawRightString(A4[0] - 28, 18, page_fmt.format(n=self._pageNumber, total=total))
                super().showPage()
            super().save()
    return NumberedCanvas


def _decor(title: str, stamp: str, period: str = ""):
    """Executive sarlavha bandi: ZIYO ZAMIR MCHJ · hisobot nomi · davr / sana · yaratilgan vaqt (Asia/Tashkent)."""
    def on_page(c, _doc):
        w, h = A4
        c.saveState()
        c.setFillColor(NAVY)
        c.rect(0, h - BAND_H, w, BAND_H, fill=1, stroke=0)
        c.setFillColor(EMERALD)
        c.rect(0, h - BAND_H - 2.2, w * 0.62, 2.2, fill=1, stroke=0)
        c.setFillColor(GOLD)
        c.rect(w * 0.62, h - BAND_H - 2.2, w * 0.38, 2.2, fill=1, stroke=0)
        c.setFillColor(GOLD)
        c.setFont(FONT_BOLD, 8.5)
        c.drawString(28, h - 20, " ".join(BRAND))
        c.setFillColor(colors.white)
        c.setFont(FONT_BOLD, 14)
        c.drawString(28, h - 41, clean(title)[:80])
        if period:
            c.setFont(FONT, 8.5)
            c.setFillColor(colors.HexColor("#CBD5E1"))
            c.drawString(28, h - 56, clean(period)[:110])
        c.setFont(FONT, 8)
        c.setFillColor(colors.HexColor("#CBD5E1"))
        c.drawRightString(w - 28, h - 20, "Asia/Tashkent")
        c.setFillColor(colors.white)
        c.setFont(FONT_BOLD, 10)
        c.drawRightString(w - 28, h - 38, stamp)
        c.setStrokeColor(LINE)
        c.setLineWidth(0.6)
        c.line(28, 30, w - 28, 30)
        c.setFont(FONT, 7.5)
        c.setFillColor(MUTED)
        c.drawString(28, 18, f"Ziyo Zamir MCHJ · {stamp}")
        c.restoreState()
    return on_page


STYLES = {
    "sub": ParagraphStyle("sub", fontName=FONT, fontSize=9.5, leading=13, textColor=MUTED),
    "h2": ParagraphStyle("h2", fontName=FONT_BOLD, fontSize=11.5, leading=15, textColor=NAVY),
    "kl": ParagraphStyle("kl", fontName=FONT, fontSize=8, leading=10, textColor=MUTED),
    "kv": ParagraphStyle("kv", fontName=FONT_BOLD, fontSize=14, leading=17, textColor=INK),
    "cell": ParagraphStyle("cell", fontName=FONT, fontSize=8.5, leading=10.8, textColor=INK),
    "num": ParagraphStyle("num", fontName=FONT, fontSize=8.5, leading=10.8, textColor=INK, alignment=2),
    "bold": ParagraphStyle("bold", fontName=FONT_BOLD, fontSize=8.5, leading=10.8, textColor=INK),
    "boldnum": ParagraphStyle("boldnum", fontName=FONT_BOLD, fontSize=8.5, leading=10.8, textColor=INK, alignment=2),
    "head": ParagraphStyle("head", fontName=FONT_BOLD, fontSize=8.2, leading=10.4, textColor=colors.white,
                           alignment=1),
    "line": ParagraphStyle("line", fontName=FONT, fontSize=10, leading=14, textColor=INK),
    "lineb": ParagraphStyle("lineb", fontName=FONT_BOLD, fontSize=11, leading=15, textColor=NAVY),
}


def kpi_strip(kpis: Sequence[Sequence[Any]], width: float) -> Optional[Table]:
    """[(yorliq, qiymat), ...] — 4 tagacha bir qatorda (ko'p bo'lsa keyingi qatorga)."""
    kpis = [k for k in kpis if k]
    if not kpis:
        return None
    per = min(4, len(kpis))
    cw = width / per
    grid, row = [], []
    for label, value in kpis:
        row.append([Paragraph(para_text(label), STYLES["kl"]), Paragraph(para_text(value), STYLES["kv"])])
        if len(row) == per:
            grid.append(row)
            row = []
    if row:
        grid.append(row + [""] * (per - len(row)))
    t = Table(grid, colWidths=[cw] * per)
    style = [("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F8FAFC")),
             ("BOX", (0, 0), (-1, -1), 0.6, LINE), ("INNERGRID", (0, 0), (-1, -1), 4, colors.white),
             ("TOPPADDING", (0, 0), (-1, -1), 8), ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
             ("LEFTPADDING", (0, 0), (-1, -1), 10), ("VALIGN", (0, 0), (-1, -1), "TOP")]
    for r in range(len(grid)):
        style.append(("LINEABOVE", (0, r), (-1, r), 2.2, GOLD))
    t.setStyle(TableStyle(style))
    return t


def data_table(headers: Sequence[str], rows: Sequence[Sequence[Any]], widths: Sequence[float],
               right_cols: Sequence[int] = (), total: Optional[Sequence[Any]] = None,
               row_colors: Optional[Dict[int, str]] = None, red_cells: Sequence[tuple] = ()) -> Table:
    """Jadval. Katak qiymati Pill / Flowable bo'lishi mumkin; right_cols — o'ngga tekislangan raqam ustunlari."""
    right = set(right_cols)
    red = {tuple(x) for x in red_cells}

    def cell(v: Any, ci: int, bold: bool = False, alert: bool = False):
        if isinstance(v, Flowable):
            return v
        st = ("boldnum" if ci in right else "bold") if (bold or alert) else ("num" if ci in right else "cell")
        style = STYLES[st]
        if alert:
            style = ParagraphStyle(f"{st}-red", parent=style, textColor=PILL["out"][1])
        return Paragraph(para_text(v), style)
    data: List[List[Any]] = [[Paragraph(para_text(h), STYLES["head"]) for h in headers]]
    for ri, r in enumerate(rows):
        data.append([cell(v, i, alert=(ri, i) in red) for i, v in enumerate(r)])
    if total:
        data.append([cell(v, i, True) for i, v in enumerate(total)])
    t = Table(data, colWidths=list(widths), repeatRows=1)
    style = [("BACKGROUND", (0, 0), (-1, 0), HEAD), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
             ("LINEBELOW", (0, 0), (-1, -1), 0.4, LINE), ("BOX", (0, 0), (-1, -1), 0.6, LINE),
             ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, ZEBRA]),
             ("TOPPADDING", (0, 0), (-1, -1), 4.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 4.5),
             ("LEFTPADDING", (0, 0), (-1, -1), 5), ("RIGHTPADDING", (0, 0), (-1, -1), 5)]
    for i, color in (row_colors or {}).items():
        style.append(("BACKGROUND", (0, i + 1), (-1, i + 1), colors.HexColor(color)))
    if total:
        style += [("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#EEF2F7")),
                  ("LINEABOVE", (0, -1), (-1, -1), 1.2, NAVY)]
    t.setStyle(TableStyle(style))
    return t


def build_exec_pdf(title: str, subtitle: str = "", kpis: Sequence[Sequence[Any]] = (),
                   sections: Sequence[Dict[str, Any]] = (), tz=None, page_fmt: str = "Sahifa {n} / {total}",
                   footer_note: str = "", lines: Sequence[str] = (), period: str = "") -> bytes:
    """sections: [{"heading", "headers", "rows", "widths", "right_cols", "total", "row_colors", "red_cells"}].
    lines — oddiy matnli bo'lim (sarlavha: «:» bilan tugagan yoki BOSH HARFLI qatorlar qalin).
    period — sarlavha bandidagi davr / sana qatori («01.11.2026 — 30.11.2026»)."""
    stamp = now_str(tz)
    period = period or stamp[:10]               # davr berilmasa — hisobot sanasi (Asia/Tashkent)
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=28, rightMargin=28, topMargin=BAND_H + 18,
                            bottomMargin=42, title=clean(title), author="Ziyo Zamir MCHJ")
    width = A4[0] - 56
    story: List[Any] = []
    if subtitle:
        story += [Paragraph(para_text(subtitle), STYLES["sub"]), Spacer(1, 10)]
    strip = kpi_strip(kpis, width)
    if strip is not None:
        story += [strip, Spacer(1, 14)]
    for s in sections:
        tb = data_table(s["headers"], s["rows"], s["widths"], s.get("right_cols", ()), s.get("total"),
                        s.get("row_colors"), s.get("red_cells", ()))
        if s.get("heading"):
            head = [Paragraph(para_text(s["heading"]), STYLES["h2"]), Spacer(1, 5)]
            if s.get("note"):
                head += [Paragraph(para_text(s["note"]), STYLES["sub"]), Spacer(1, 5)]
            story += [KeepTogether(head)]
        story += [tb, Spacer(1, 14)]
    for raw in lines:
        line = clean(raw)
        if not line:
            story.append(Spacer(1, 6))
            continue
        bold = not str(raw).startswith((" ", "•")) and (line.endswith(":") or line.isupper())
        story.append(Paragraph(para_text(line), STYLES["lineb" if bold else "line"]))
    if footer_note:
        story += [Spacer(1, 6), Paragraph(para_text(footer_note), STYLES["sub"])]
    if not story:
        story.append(Spacer(1, 1))
    deco = _decor(title, stamp, period)
    doc.build(story, onFirstPage=deco, onLaterPages=deco, canvasmaker=_numbered_canvas(page_fmt))
    return buf.getvalue()
