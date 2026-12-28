"""🧹 «Долги магазинам {yil}» va «Баланс магазинов {yil}» ni tartibga keltirish (idempotent).

• Jadvaldan o'ngdagi kataklar foni oq (#FFFFFF): ranglar faqat A..J / A..H da qoladi.
• Bo'sh «Column 9» / «Column 11»: Table chegarasi haqiqiy ustunlargacha qisqaradi, sarlavha yozuvi o'chiriladi.
  Ustunda birorta qiymat yoki formula bo'lsa — tegilmaydi.
• «Товар / Описание»: `#xesh`, «Магазин varag'idan», «· Магазин» kabi texnik yozuvlar toza matnga almashadi
  (faqat C ustuni; sana, summa, holat va «Кому долг» tegilmaydi).

Bot ishga tushganda (SQLite nusxasi yoqilishidan oldin, to'g'ridan-to'g'ri Google ga) chaqiriladi."""
from __future__ import annotations

import logging
import re
from typing import Any, Dict, List

from gspread.utils import ValueInputOption, ValueRenderOption, rowcol_to_a1

from app.services.debt_text import clean_description
from app.services.supplier_debts import LEDGER_HEADERS, LEDGER_TAB, SUMMARY_HEADERS, SUMMARY_TAB, WHITE

logger = logging.getLogger(__name__)

MAX_COLS = 26                                               # A..Z
_STRAY = re.compile(r"(?:column|столбец|ustun)\s*\d+", re.I)
_META = "sheets(properties(sheetId,title,gridProperties),tables(tableId,name,range))"


def _headers_for(title: str):
    for base, headers in ((LEDGER_TAB, LEDGER_HEADERS), (SUMMARY_TAB, SUMMARY_HEADERS)):
        if re.fullmatch(rf"{re.escape(base)}(?: \d{{4}})?", title):
            return headers
    return None


def cleanup_debt_sheets_sync(spreadsheet: Any) -> Dict[str, int]:
    out = {"tabs": 0, "columns": 0, "descriptions": 0}
    meta = spreadsheet.fetch_sheet_metadata(params={"fields": _META})
    for sheet in meta.get("sheets", []):
        props = sheet.get("properties", {})
        title = props.get("title", "")
        headers = _headers_for(title)
        if headers is None:
            continue
        try:
            _clean_tab(spreadsheet, props, sheet.get("tables") or [], headers, out)
            out["tabs"] += 1
        except Exception:
            logger.warning("🧹 «%s» ni tozalab bo'lmadi", title, exc_info=True)
    if out["columns"] or out["descriptions"]:
        logger.info("🧹 Qarz varaqlari: %d ta bo'sh ustun olib tashlandi, %d ta izoh tozalandi", out["columns"],
                    out["descriptions"])
    return out


def _clean_tab(ss: Any, props: Dict[str, Any], tables: List[Dict[str, Any]], headers, out: Dict[str, int]) -> None:
    title, sheet_id, width = props["title"], props["sheetId"], len(headers)
    ws = ss.worksheet(title)
    values = ws.get_all_values(value_render_option=ValueRenderOption.formula)
    head = [str(x).strip() for x in (values[0] if values else [])]
    if head[:2] != list(headers[:2]):                      # sarlavha bizniki emas — tegilmaydi
        logger.warning("🧹 «%s»: sarlavha o'zgargan — tegilmadi", title)
        return
    grid = props.get("gridProperties", {})
    rows, cols = int(grid.get("rowCount", len(values))), int(grid.get("columnCount", width))

    if "Товар / Описание" in headers:                      # izohlar
        c = headers.index("Товар / Описание")
        data = []
        for i, row in enumerate(values[1:], start=2):
            old = row[c] if len(row) > c else ""
            if isinstance(old, str) and old and not old.startswith("=") and clean_description(old) != old:
                data.append({"range": rowcol_to_a1(i, c + 1), "values": [[clean_description(old)]]})
        if data:
            ws.batch_update(data, value_input_option=ValueInputOption.raw)
            out["descriptions"] += len(data)

    if cols > width:                                        # jadvaldan o'ngdagi fon — oq
        ss.batch_update({"requests": [{"repeatCell": {
            "range": {"sheetId": sheet_id, "startRowIndex": 0, "endRowIndex": rows,
                      "startColumnIndex": width, "endColumnIndex": min(cols, MAX_COLS)},
            "cell": {"userEnteredFormat": {"backgroundColor": WHITE}},
            "fields": "userEnteredFormat.backgroundColor"}}]})

    for table in tables:
        rng = dict(table.get("range") or {})
        end = int(rng.get("endColumnIndex", 0))
        if rng.get("startRowIndex", 0) or rng.get("startColumnIndex", 0) or end <= width:
            continue
        busy = [c for c in range(width, end) if not _empty_column(values, c)]
        if busy:
            logger.warning("🧹 «%s»: %s-ustunda ma'lumot bor — jadval o'zgartirilmadi", title,
                           rowcol_to_a1(1, busy[0] + 1)[:-1])
            continue
        rng.update(sheetId=sheet_id, endColumnIndex=width)
        ss.batch_update({"requests": [{"updateTable": {"table": {"tableId": table["tableId"], "range": rng},
                                                       "fields": "range"}}]})
        out["columns"] += end - width

    stray = [c for c in range(width, len(head)) if head[c] and _empty_column(values, c)]
    if stray:                                               # jadvaldan tashqarida qolgan «Column N» yozuvi
        ws.batch_update([{"range": rowcol_to_a1(1, c + 1), "values": [[""]]} for c in stray],
                        value_input_option=ValueInputOption.raw)


def _empty_column(values: List[List[Any]], c: int) -> bool:
    """Sarlavhasi bo'sh yoki «Column N», ostida birorta qiymat / formula yo'q."""
    head = str(values[0][c]).strip() if values and c < len(values[0]) else ""
    if head and not _STRAY.fullmatch(head):
        return False
    return all(c >= len(row) or row[c] in ("", None) for row in values[1:])


async def cleanup_debt_sheets(sheets: Any) -> Dict[str, int]:
    return await sheets.run(lambda: cleanup_debt_sheets_sync(sheets.spreadsheet))
