"""📥 Tanqis (yoki barcha) mahsulotlar hisoboti: Excel (.xlsx) va PDF.

Ustunlar: № | Наименование товара | Категория | Ед. изм. | Остаток | Мин. остаток | Yetishmayotgan miqdor
(yetishmayotgan = Мин. остаток − Остаток, manfiy bo'lsa 0). Ro'yxat foydalanuvchi ekranda ko'rgan ro'yxatning
o'zi (UserStore), kategoriya va birlik katalogdan (Остатки и Расходы) qo'shiladi."""
from __future__ import annotations

import io
from dataclasses import dataclass
from datetime import datetime
from typing import Dict, Iterable, List, Optional, Sequence
from zoneinfo import ZoneInfo

from app.models import DeficitItem
from app.services.categories import label as cat_label
from app.services.i18n_names import localize_product_name
from app.services.reports.pdf import FONT, FONT_BOLD, _pdf_safe


@dataclass
class ReportRow:
    name: str
    category: str
    unit: str
    stock: float
    min_stock: float

    @property
    def short(self) -> float:
        return max(0.0, self.min_stock - self.stock)


def build_rows(items: Sequence[DeficitItem], catalog: Iterable, lang: str) -> List[ReportRow]:
    by_name: Dict[str, object] = {p.name.strip().casefold(): p for p in catalog}
    rows = []
    for it in items:
        p = by_name.get(it.name.strip().casefold())
        category = cat_label(p.category, lang) if p is not None and p.category else "—"
        # to'liq nom foydalanuvchi yozuvida (uz lotin / ўзбек кирилл / рус) — kesilmaydi
        rows.append(ReportRow(name=localize_product_name(it.name, lang), category=_pdf_safe(category) or category, unit=getattr(p, "unit", "") or "—",
                              stock=it.stock, min_stock=it.norm))
    # eng ko'p yetishmaydigani birinchi
    rows.sort(key=lambda r: (-r.short, r.name.casefold()))
    return rows


def _num(x: float):
    return int(x) if float(x).is_integer() else round(x, 2)


def _headers(t: Dict[str, str]) -> List[str]:
    return [t["rep_col_num"], t["rep_col_name"], t["rep_col_category"], t["rep_col_unit"], t["rep_col_stock"],
            t["rep_col_min"], t["rep_col_short"]]


def build_xlsx(rows: Sequence[ReportRow], t: Dict[str, str], title: str, tz: Optional[ZoneInfo]) -> bytes:
    from openpyxl import Workbook                      # faqat kerak bo'lganda (bot ishga tushishi bunga bog'liq emas)
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = t["rep_sheet_name"][:31]
    now = datetime.now(tz).strftime("%d.%m.%Y %H:%M") if tz else datetime.now().strftime("%d.%m.%Y %H:%M")
    ws["A1"] = title
    ws["A1"].font = Font(bold=True, size=14, color="1F3A5F")
    ws["A2"] = f"{t['rep_generated']}: {now} · {t['rep_total']}: {len(rows)}"
    ws["A2"].font = Font(italic=True, color="6B7785")

    head = _headers(t)
    thin = Side(style="thin", color="D5DCE4")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    for c, text in enumerate(head, start=1):
        cell = ws.cell(row=4, column=c, value=text)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="1F3A5F")
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = border
    red = Font(bold=True, color="C62828")
    zebra = PatternFill("solid", fgColor="F2F6FA")
    for i, r in enumerate(rows, start=1):
        values = [i, r.name, r.category, r.unit, _num(r.stock), _num(r.min_stock), _num(r.short)]
        for c, v in enumerate(values, start=1):
            cell = ws.cell(row=4 + i, column=c, value=v)
            cell.border = border
            if i % 2 == 0:
                cell.fill = zebra
            if c >= 5:
                cell.number_format = "#,##0" if not isinstance(v, float) or v.is_integer() else "#,##0.##"
                cell.alignment = Alignment(horizontal="right")
            if c in (1, 4):
                cell.alignment = Alignment(horizontal="center")
        if r.short > 0:
            ws.cell(row=4 + i, column=7).font = red
    for c, width in enumerate((6, 42, 24, 10, 12, 14, 16), start=1):
        ws.column_dimensions[get_column_letter(c)].width = width
    ws.row_dimensions[4].height = 30
    ws.freeze_panes = "A5"
    if rows:
        ws.auto_filter.ref = f"A4:G{4 + len(rows)}"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def build_pdf(rows: Sequence[ReportRow], t: Dict[str, str], title: str, tz: Optional[ZoneInfo]) -> bytes:
    """📄 Executive: KPI (jami / tugagan / kam / yetarli), jadval va rangli holat belgilari."""
    from app.services.reports.executive import Pill, build_exec_pdf, status_of
    pills = {"out": t.get("pdf_st_out", "TUGAGAN"), "low": t.get("pdf_st_low", "KAM"),
             "ok": t.get("pdf_st_ok", "YETARLI")}
    data, red = [], []
    counts = {"out": 0, "low": 0, "ok": 0}
    for i, r in enumerate(rows):
        st = status_of(r.stock, r.min_stock)
        counts[st] += 1
        data.append([str(i + 1), r.name, r.category, r.unit, _fmt(r.stock), _fmt(r.min_stock), _fmt(r.short),
                     Pill(st, pills[st])])
        if r.short > 0:
            red.append((i, 6))
    kpis = [(t["rep_total"], str(len(rows))), (pills["out"], str(counts["out"])), (pills["low"], str(counts["low"])),
            (pills["ok"], str(counts["ok"]))]
    return build_exec_pdf(title, "", kpis, [{
        "headers": _headers(t) + [t.get("col_status", "Holat")], "rows": data,
        "widths": [22, 158, 82, 36, 50, 52, 62, 77], "right_cols": (4, 5, 6), "red_cells": red}],
        tz=tz, page_fmt=t.get("pdf_page", "Sahifa {n} / {total}"))


def _fmt(x: float) -> str:
    v = _num(x)
    return f"{v:,}".replace(",", " ") if isinstance(v, int) else f"{v:g}"
