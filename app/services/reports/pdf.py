import io
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import simpleSplit
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

from app.models import DeficitItem
from app.utils.formatting import fmt_num

FONT = "AppFont"
FONT_BOLD = "AppFont-Bold"

# PDF dagi sana/vaqt server (Frankfurt) vaqti bilan emas, O'zbekiston vaqti bilan yoziladi
UZ_TZ = ZoneInfo("Asia/Tashkent")


def pdf_now(tz: ZoneInfo | None = None) -> str:
    """Hozirgi vaqt (O'zbekiston, UTC+5 yoki berilgan `settings.timezone`) \"dd.mm.yyyy HH:MM\" ko'rinishida."""
    return datetime.now(tz or UZ_TZ).strftime("%d.%m.%Y %H:%M")


def register_fonts(fonts_dir: Path) -> None:
    """Dastur ishga tushganda BIR marta chaqiriladi."""
    regular_candidates = [
        fonts_dir / "DejaVuSans.ttf",
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
        Path("C:/Windows/Fonts/arial.ttf"),
    ]
    bold_candidates = [
        fonts_dir / "DejaVuSans-Bold.ttf",
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
        Path("C:/Windows/Fonts/arialbd.ttf"),
    ]

    regular = next((p for p in regular_candidates if p.exists()), None)
    if regular is None:
        raise RuntimeError("Kirill shrifti topilmadi! assets/fonts/DejaVuSans.ttf ni qo'shing.")
    bold = next((p for p in bold_candidates if p.exists()), regular)

    pdfmetrics.registerFont(TTFont(FONT, str(regular)))
    pdfmetrics.registerFont(TTFont(FONT_BOLD, str(bold)))


def build_deficit_pdf(items: list[DeficitItem], t: dict[str, str], tz: ZoneInfo | None = None) -> bytes:
    return _build_pdf(items, t, t["pdf_title"], t["total_count"], tz, mark_deficit=False)


def build_all_products_pdf(items: list[DeficitItem], t: dict[str, str], tz: ZoneInfo | None = None) -> bytes:
    """Barcha mahsulotlar: tanqis mahsulotlarning qoldig'i qizil bilan ajratiladi."""
    return _build_pdf(items, t, t["all_pdf_title"], t["all_total_count"], tz, mark_deficit=True)


def _build_pdf(items: list[DeficitItem], t: dict[str, str], title: str, count_label: str,
               tz: ZoneInfo | None, mark_deficit: bool) -> bytes:
    """📄 Executive jadval: KPI qatori, №, mahsulot, Мин. остаток, Остаток, holat (TUGAGAN / KAM / YETARLI)."""
    from app.services.reports.executive import Pill, build_exec_pdf, status_of
    pills = {"out": t.get("pdf_st_out", "TUGAGAN"), "low": t.get("pdf_st_low", "KAM"),
             "ok": t.get("pdf_st_ok", "YETARLI")}
    rows, red = [], []
    out_n = low_n = 0
    for i, item in enumerate(items):
        st = status_of(item.stock, item.norm)
        if not mark_deficit and st == "ok":
            st = "low"                                   # tanqislar ro'yxati: hammasi kamida «KAM»
        if mark_deficit and st == "low" and not item.is_deficit:
            st = "ok"
        out_n += st == "out"
        low_n += st == "low"
        rows.append([str(i + 1), item.name, fmt_num(item.norm), fmt_num(item.stock), Pill(st, pills[st])])
        if st != "ok":
            red.append((i, 3))
    kpis = [(count_label, str(len(items))), (pills["out"], str(out_n)), (pills["low"], str(low_n))]
    if mark_deficit:
        kpis.append((pills["ok"], str(len(items) - out_n - low_n)))
    return build_exec_pdf(title, "", kpis, [{
        "headers": [t["col_num"], t["col_name"], t["col_norm"], t["col_stock"], t.get("col_status", "Holat")],
        "rows": rows, "widths": [28, 300, 66, 66, 79], "right_cols": (2, 3), "red_cells": red}],
        tz=tz, page_fmt=t.get("pdf_page", "Sahifa {n} / {total}"))


def _pdf_safe(text: str) -> str:
    """HTML entity lar («o&#x27;» -> «o'») ochiladi; shriftda yo'q belgilar (emoji) olib tashlanadi."""
    from app.services.reports.executive import clean
    return clean(text)


def build_text_pdf(title: str, lines: list[str], tz: ZoneInfo | None = None,
                   page_fmt: str = "Sahifa {n} / {total}") -> bytes:
    """Matnli hisobot (oylik yig'ma hisobot ilovasi) — executive sarlavha bandi, qalin bo'lim sarlavhalari."""
    from app.services.reports.executive import build_exec_pdf
    return build_exec_pdf(title, lines=lines, tz=tz, page_fmt=page_fmt)
