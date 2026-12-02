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
                    footer_note: str = "", kpis: Sequence[Sequence[Any]] = (),
                    page_fmt: str = "Sahifa {n} / {total}") -> bytes:
    """Executive uslub (app/services/reports/executive.py): brend bandi, KPI, jadval, «Sahifa X / Y»."""
    from app.services.reports.executive import build_exec_pdf
    return build_exec_pdf(title, subtitle, kpis, [{"headers": headers, "rows": rows, "widths": widths,
                                                   "right_cols": right_cols, "total": total,
                                                   "row_colors": row_colors}],
                          tz=tz, page_fmt=page_fmt, footer_note=footer_note)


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
        row_colors=colors_, right_cols=(3, 4, 5), footer_note=t["st_note"],
        kpis=[(t["st_col_buy"], fmt_money(bought)), (t["st_col_paid"], fmt_money(paid)), (t["st_col_bal"], fmt_money(bal))],
        page_fmt=t.get("pdf_page", "Sahifa {n} / {total}"))


def build_sections_pdf(title: str, subtitle: str, kpis: Sequence[Sequence[str]],
                       sections: Sequence[Sequence[Any]], tz=None, page_fmt: str = "Sahifa {n} / {total}") -> bytes:
    """📄 Hisobot: KPI kartalari, keyin bo'limlar — har biri (sarlavha, ustunlar, qatorlar, kengliklar) jadvali.
    Raqamli ustunlar (qiymatlari raqam ko'rinishida) avtomatik o'ngga tekislanadi."""
    import re as _re
    from app.services.reports.executive import build_exec_pdf
    out = []
    for heading, headers, rows, widths in sections:
        right = [i for i in range(len(headers))
                 if rows and all(_re.fullmatch(r"[−\-+]?[\d\s.,%]+", str(r[i]).strip() or "0") for r in rows
                                 if i < len(r))]
        out.append({"heading": heading, "headers": headers, "rows": rows, "widths": widths, "right_cols": right})
    return build_exec_pdf(title, subtitle, kpis, out, tz=tz, page_fmt=page_fmt)
