"""📄 Umumiy jadval PDF (DejaVu, kirill / o'zbek harflari to'liq): do'kon hisob varaqasi, narxsiz tovarlar va h.k.

`build_table_pdf(title, subtitle, headers, rows, widths, tz, ...)` — sarlavha, izoh qatori, jadval (sarlavha har
sahifada takrorlanadi), ixtiyoriy jami qatori va qator ranglari (yashil / sariq)."""
from __future__ import annotations

import io
from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence

from app.services.reports.pdf import FONT, FONT_BOLD, _pdf_safe

GREEN = "#D9EAD3"
YELLOW = "#FFF2CC"


def fmt_money(x: Any) -> str:
    try:
        v = round(float(x or 0))
    except (TypeError, ValueError):
        return str(x)
    return f"{v:,}".replace(",", " ")


def build_table_pdf(title: str, subtitle: str, headers: Sequence[str], rows: Sequence[Sequence[Any]],
                    widths: Sequence[float], tz=None, total: Optional[Sequence[Any]] = None,
                    row_colors: Optional[Dict[int, str]] = None, right_cols: Sequence[int] = (),
                    footer_note: str = "") -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    now = datetime.now(tz).strftime("%d.%m.%Y %H:%M") if tz else datetime.now().strftime("%d.%m.%Y %H:%M")
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=28, rightMargin=28, topMargin=32, bottomMargin=36,
                            title=_pdf_safe(title))
    h1 = ParagraphStyle("h1", fontName=FONT_BOLD, fontSize=15, leading=19, textColor=colors.HexColor("#1F3A5F"))
    sub = ParagraphStyle("sub", fontName=FONT, fontSize=9.5, leading=13, textColor=colors.HexColor("#4B5563"))
    cell = ParagraphStyle("cell", fontName=FONT, fontSize=8.5, leading=10.5)
    bold = ParagraphStyle("bold", fontName=FONT_BOLD, fontSize=8.5, leading=10.5)
    head = ParagraphStyle("head", fontName=FONT_BOLD, fontSize=8.5, leading=10.5, textColor=colors.white, alignment=1)

    def p(text, style=cell):
        return Paragraph(_pdf_safe(str(text)).replace("&", "&amp;").replace("<", "&lt;"), style)

    data: List[List[Any]] = [[p(h, head) for h in headers]]
    for r in rows:
        data.append([p(v) for v in r])
    if total:
        data.append([p(v, bold) for v in total])
    table = Table(data, colWidths=list(widths), repeatRows=1)
    style = [
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1F3A5F")),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#D5DCE4")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F7F9FC")]),
        ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]
    for c in right_cols:
        style.append(("ALIGN", (c, 1), (c, -1), "RIGHT"))
    for i, color in (row_colors or {}).items():
        style.append(("BACKGROUND", (0, i + 1), (-1, i + 1), colors.HexColor(color)))
    if total:
        style.append(("BACKGROUND", (0, len(data) - 1), (-1, len(data) - 1), colors.HexColor("#E8EEF7")))
    table.setStyle(TableStyle(style))

    def footer(canvas, _doc):
        canvas.setFont(FONT, 7.5)
        canvas.setFillColor(colors.HexColor("#6B7785"))
        canvas.drawString(28, 20, f"Ziyo Zamir MCHJ · {now}")
        canvas.drawRightString(A4[0] - 28, 20, str(canvas.getPageNumber()))

    story = [Paragraph(_pdf_safe(title), h1), Spacer(1, 4)]
    if subtitle:
        story += [Paragraph(_pdf_safe(subtitle).replace("&", "&amp;").replace("<", "&lt;"), sub), Spacer(1, 10)]
    story.append(table)
    if footer_note:
        story += [Spacer(1, 8), Paragraph(_pdf_safe(footer_note).replace("&", "&amp;").replace("<", "&lt;"), sub)]
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()


def debt_statement_pdf(t: Dict[str, str], store: str, entries: Sequence[Any], last_closed: str, tz=None) -> bytes:
    """💳 Do'kon hisob varaqasi: faqat oxirgi yopilishdan KEYINGI yozuvlar (sana, tovar, xarid, to'lov, qoldiq)."""
    rows, colors_ = [], {}
    bal = 0.0
    bought = paid = 0.0
    for i, e in enumerate(entries):
        bal += e.purchase - e.paid
        bought += e.purchase
        paid += e.paid
        d = e.day[8:10] + "." + e.day[5:7] + "." + e.day[:4] if len(e.day) >= 10 else e.day
        rows.append([str(i + 1), d, e.description or "—", fmt_money(e.purchase) if e.purchase else "",
                     fmt_money(e.paid) if e.paid else "", fmt_money(bal)])
        if e.paid and not e.purchase:
            colors_[i] = YELLOW
    since = (last_closed[8:10] + "." + last_closed[5:7] + "." + last_closed[:4]) if last_closed else ""
    subtitle = (t["st_since"].format(date=since) if since else t["st_all"]) + " · " + t["st_debt_now"].format(
        debt=fmt_money(bal))
    return build_table_pdf(
        t["st_title"].format(store=store), subtitle,
        [t["st_col_n"], t["st_col_date"], t["st_col_item"], t["st_col_buy"], t["st_col_paid"], t["st_col_bal"]],
        rows, [22, 62, 205, 80, 80, 90], tz,
        total=["", "", t["st_total"], fmt_money(bought), fmt_money(paid), fmt_money(bal)],
        row_colors=colors_, right_cols=(3, 4, 5), footer_note=t["st_note"])


def build_sections_pdf(title: str, subtitle: str, kpis: Sequence[Sequence[str]],
                       sections: Sequence[Sequence[Any]], tz=None) -> bytes:
    """📄 Hisobot: sarlavha, KPI kartalari (3 ustunli to'r), keyin bo'limlar — har biri (sarlavha, ustunlar,
    qatorlar, kengliklar) jadvali."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    now = datetime.now(tz).strftime("%d.%m.%Y %H:%M") if tz else datetime.now().strftime("%d.%m.%Y %H:%M")
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=28, rightMargin=28, topMargin=32, bottomMargin=36,
                            title=_pdf_safe(title))

    def esc(x: Any) -> str:
        return _pdf_safe(str(x)).replace("&", "&amp;").replace("<", "&lt;")
    h1 = ParagraphStyle("h1", fontName=FONT_BOLD, fontSize=17, leading=21, textColor=colors.HexColor("#1F3A5F"))
    h2 = ParagraphStyle("h2", fontName=FONT_BOLD, fontSize=12, leading=15, textColor=colors.HexColor("#1F3A5F"))
    sub = ParagraphStyle("sub", fontName=FONT, fontSize=9.5, leading=13, textColor=colors.HexColor("#4B5563"))
    klab = ParagraphStyle("kl", fontName=FONT, fontSize=8.5, leading=11, textColor=colors.HexColor("#6B7785"))
    kval = ParagraphStyle("kv", fontName=FONT_BOLD, fontSize=13, leading=16, textColor=colors.HexColor("#111827"))
    cell = ParagraphStyle("cell", fontName=FONT, fontSize=8.5, leading=10.5)
    head = ParagraphStyle("head", fontName=FONT_BOLD, fontSize=8.5, leading=10.5, textColor=colors.white, alignment=1)
    story: List[Any] = [Paragraph(esc(title), h1), Spacer(1, 3), Paragraph(esc(subtitle), sub), Spacer(1, 12)]
    cards = [[Paragraph(esc(k), klab), Paragraph(esc(v), kval)] for k, v in kpis]
    if cards:
        grid: List[List[Any]] = []
        row: List[Any] = []
        for c in cards:
            row.append(c)
            if len(row) == 3:
                grid.append(row)
                row = []
        if row:
            grid.append(row + [""] * (3 - len(row)))
        kt = Table(grid, colWidths=[179] * 3)
        kt.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F2F6FA")),
                                ("BOX", (0, 0), (-1, -1), 0.6, colors.HexColor("#D5DCE4")),
                                ("INNERGRID", (0, 0), (-1, -1), 0.6, colors.white),
                                ("TOPPADDING", (0, 0), (-1, -1), 7), ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
                                ("VALIGN", (0, 0), (-1, -1), "TOP")]))
        story += [kt, Spacer(1, 14)]
    for heading, headers, rows, widths in sections:
        data = [[Paragraph(esc(h), head) for h in headers]] + [[Paragraph(esc(v), cell) for v in r] for r in rows]
        tb = Table(data, colWidths=list(widths), repeatRows=1)
        tb.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1F3A5F")),
            ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#D5DCE4")),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F7F9FC")]),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))
        story += [KeepTogether([Paragraph(esc(heading), h2), Spacer(1, 4)]), tb, Spacer(1, 12)]

    def footer(canvas, _doc):
        canvas.setFont(FONT, 7.5)
        canvas.setFillColor(colors.HexColor("#6B7785"))
        canvas.drawString(28, 20, f"Ziyo Zamir MCHJ · {now}")
        canvas.drawRightString(A4[0] - 28, 20, str(canvas.getPageNumber()))
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()
