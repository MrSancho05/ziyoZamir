import csv
import io

from typing import Optional

from app.models import DeficitItem
from app.services.i18n_names import localize_product_name
from app.utils.formatting import fmt_num


def _name(name: str, lang: Optional[str]) -> str:
    return localize_product_name(name, lang) if lang else name


def build_deficit_csv(items: list[DeficitItem], t: dict[str, str], lang: Optional[str] = None) -> bytes:
    output = io.StringIO()
    writer = csv.writer(output)

    writer.writerow([t["pdf_title"]])
    writer.writerow([f"{t['total_count']}: {len(items)}"])
    writer.writerow([])
    writer.writerow([t["col_num"], t["col_name"], t["col_norm"], t["col_stock"]])

    for idx, item in enumerate(items, 1):
        writer.writerow([idx, _name(item.name, lang), fmt_num(item.norm), fmt_num(item.stock)])
    writer.writerow(["JAMI", f"{len(items)}", "", ""])

    return _encode(output)


def build_all_products_csv(items: list[DeficitItem], t: dict[str, str], lang: Optional[str] = None) -> bytes:
    """Barcha mahsulotlar (holat ustuni bilan: tanqis / yetarli)."""
    output = io.StringIO()
    writer = csv.writer(output)

    writer.writerow([t["all_pdf_title"]])
    writer.writerow([f"{t['all_total_count']}: {len(items)}"])
    writer.writerow([])
    writer.writerow([t["col_num"], t["col_name"], t["col_norm"], t["col_stock"], t["col_status"]])

    for idx, item in enumerate(items, 1):
        status = t["status_deficit"] if item.is_deficit else t["status_ok"]
        writer.writerow([idx, _name(item.name, lang), fmt_num(item.norm), fmt_num(item.stock), status])
    deficit = sum(1 for i in items if i.is_deficit)
    writer.writerow(["JAMI", f"{len(items)}", "", "", f"{t['status_deficit']}: {deficit}"])
    return _encode(output)


def _encode(output: io.StringIO) -> bytes:
    # utf-8-sig: Excel kirill harflarini to'g'ri ochishi uchun
    return output.getvalue().encode("utf-8-sig")
