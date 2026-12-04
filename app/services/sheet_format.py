"""💵 Google Sheets: barcha pul ustunlari `#,##0" uzs"` (NUMBER) ko'rinishida — formulalar va qiymatlar o'zgarmaydi.

• `is_money_header(h)` — sarlavha bo'yicha pul ustunini aniqlaydi (`сум`, `uzs`, `цена`, `долг`, `баланс`,
  `оплачено`, `куплено`, `итого` ...). «Расход / Приход / Остаток» alohida so'zlari MIQDOR ustuni bo'lishi mumkin,
  shuning uchun ular faqat pul belgisi (`сум`/`uzs`/`цена`...) bilan birga bo'lsa pul hisoblanadi.
• `retrofit_sync(spreadsheet)` — idempotent: pul ustunlariga butun ustun bo'ylab `userEnteredFormat.numberFormat`
  (kelajakdagi qatorlar ham meros qiladi) va matn ko'rinishidagi «500000» / «500,000 uzs» katak qiymatlarini haqiqiy
  songa aylantiradi. Formulalar (`=...`) HECH QACHON o'zgartirilmaydi.
• `Магазин {year}` — oy bloklari: har bir blokning summa ustuni (kunlar + «Итог»)."""
from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)

PATTERN = '#,##0" uzs"'
NUMBER_FORMAT = {"type": "NUMBER", "pattern": PATTERN}
BASES = ("Приход", "Расход", "Остатки и Расходы", "Магазин", "Долги магазинам", "Баланс магазинов",
         "Прочие расходы")
_STRONG = ("сум", "uzs", "цена", "долг", "баланс", "оплачено", "куплено", "покупки", "стоимость", "qarz", "narx",
           "summa", "xarajat", "narxi")
_WEAK = ("расход", "приход", "остаток", "итого", "jami", "chiqim", "kirim", "qoldiq")
_NOT_MONEY = ("кол-во", "количество", "qty", "miqdor", "шт", "ед. изм", "упаков", "дата", "sana", "статус",
              "наименование", "категория", "ответствен", "поставщик", "описание", "цикл", "кто внёс", "операция",
              "мин.", "заказ", "магазин по", "день")
_TAB_RE = re.compile(r"^(?:" + "|".join(re.escape(b) for b in BASES) + r")(?: \d{4})?$")
_TEXT_NUM = re.compile(r"^\s*-?[\d\s\u00a0.,]*\d\s*(?:uzs|so'?m|сум|сўм)?\s*$", re.I)


def _norm(h: Any) -> str:
    return " ".join(str(h or "").split()).casefold().replace("ё", "е")


def is_money_header(h: Any) -> bool:
    low = _norm(h)
    if not low or any(w in low for w in _NOT_MONEY):
        return False
    if any(w in low for w in _STRONG):
        return True
    return False


def is_money_tab(title: str) -> bool:
    return bool(_TAB_RE.match(str(title or "").strip()))


def _to_number(s: str) -> Optional[float]:
    t = re.sub(r"uzs|so'?m|сум|сўм|[\s\u00a0]", "", s, flags=re.I)
    if re.fullmatch(r"-?\d{1,3}(,\d{3})+(\.\d+)?", t):
        t = t.replace(",", "")
    elif re.fullmatch(r"-?\d{1,3}(\.\d{3})+", t):
        t = t.replace(".", "")
    elif re.fullmatch(r"-?\d+,\d{1,2}", t):
        t = t.replace(",", ".")
    try:
        v = float(t)
    except ValueError:
        return None
    return int(v) if v == int(v) else round(v, 2)


def money_columns(values: Sequence[Sequence[Any]]) -> Tuple[Optional[int], List[int]]:
    """(sarlavha qatori indeksi, pul ustunlari indekslari) — dastlabki 6 qatordan eng ko'p pul ustuni topilgani."""
    best: Tuple[Optional[int], List[int]] = (None, [])
    for i, row in enumerate(values[:6]):
        cols = [c for c, h in enumerate(row) if is_money_header(h)]
        if len(cols) > len(best[1]):
            best = (i, cols)
    return best


def _grid_req(sheet_id: int, c0: int, r0: int, r1: Optional[int] = None) -> Dict[str, Any]:
    rng = {"sheetId": sheet_id, "startRowIndex": r0, "startColumnIndex": c0, "endColumnIndex": c0 + 1}
    if r1 is not None:
        rng["endRowIndex"] = r1
    return {"repeatCell": {"range": rng, "cell": {"userEnteredFormat": {"numberFormat": dict(NUMBER_FORMAT)}},
                           "fields": "userEnteredFormat.numberFormat"}}


INVENTORY_BASE = "Остатки и Расходы"
# «Остатки и Расходы {yil}»: aynan shu pul ustunlari (ma'lumot, formula va yig'indi qatorlari) — 500,000 uzs
INVENTORY_MONEY = ("средняя цена", "сумма остатка", "сумма расхода", "сумма прихода")


def inventory_money_columns(values: Sequence[Sequence[Any]]) -> Tuple[Optional[int], List[int]]:
    """(sarlavha qatori, [Средняя цена (сум), Сумма остатка (сум), Сумма расхода (сум), Сумма прихода (сум)])."""
    for i, row in enumerate(values[:8]):
        cols = [c for c, h in enumerate(row) if any(k in _norm(h) for k in INVENTORY_MONEY)]
        if cols:
            return i, cols
    return None, []


def inventory_requests(sheet_id: int, values: Sequence[Sequence[Any]]) -> List[Dict[str, Any]]:
    """Остатки varag'i: har bir pul ustuni sarlavhadan YUQORIDAGI (yig'indi) va PASTDAGI barcha qatorlar
    (kelajakdagi qatorlar ham) — `#,##0" uzs"`. Faqat format: AVERAGEIF / SUMIFS formulalari o'zgarmaydi."""
    hdr, cols = inventory_money_columns(values)
    reqs: List[Dict[str, Any]] = []
    if hdr is None:
        return reqs
    for c in cols:
        if hdr > 0:
            reqs.append(_grid_req(sheet_id, c, 0, hdr))
        reqs.append(_grid_req(sheet_id, c, hdr + 1))
    return reqs


def build_requests(title: str, sheet_id: int, values: Sequence[Sequence[Any]]) -> List[Dict[str, Any]]:
    """Bitta varaq uchun `repeatCell` so'rovlari."""
    reqs: List[Dict[str, Any]] = []
    if title.startswith(INVENTORY_BASE):
        reqs = inventory_requests(sheet_id, values)
        done = {r["repeatCell"]["range"]["startColumnIndex"] for r in reqs}
        hdr, cols = money_columns(values)
        if hdr is not None:
            reqs += [_grid_req(sheet_id, c, hdr + 1) for c in cols if c not in done]
        return reqs
    if title.startswith("Магазин"):
        from app.services.shop_grid import find_shop_blocks
        for b in find_shop_blocks([list(r) for r in values]):
            reqs.append(_grid_req(sheet_id, b.amount_col, b.header_row, b.total_row))   # 0-indexed: sarlavhadan keyin
        return reqs
    hdr, cols = money_columns(values)
    if hdr is None:
        return reqs
    return [_grid_req(sheet_id, c, hdr + 1) for c in cols]


def text_to_number_updates(title: str, values: Sequence[Sequence[Any]]) -> List[Dict[str, Any]]:
    """Pul ustunlaridagi matnli sonlar ('500000', '500,000 uzs') -> haqiqiy son. Formulalar o'zgarmaydi."""
    from gspread.utils import rowcol_to_a1
    out: List[Dict[str, Any]] = []
    cells: List[Tuple[int, int]] = []
    if title.startswith("Магазин"):
        from app.services.shop_grid import find_shop_blocks
        for b in find_shop_blocks([list(r) for r in values]):
            cells += [(r - 1, b.amount_col) for r in b.day_rows.values()]
    else:
        hdr, cols = money_columns(values)
        if hdr is None:
            return out
        cells = [(r, c) for r in range(hdr + 1, len(values)) for c in cols]
    for r, c in cells:
        row = values[r] if r < len(values) else []
        v = row[c] if c < len(row) else None
        if not isinstance(v, str) or not v.strip() or v.lstrip().startswith("="):
            continue
        if not _TEXT_NUM.match(v):
            continue
        n = _to_number(v)
        if n is None:
            continue
        out.append({"range": f"'{title}'!{rowcol_to_a1(r + 1, c + 1)}", "values": [[n]]})
    return out


def retrofit_sync(spreadsheet: Any, titles: Optional[Sequence[str]] = None, convert: bool = True) -> Dict[str, int]:
    """Barcha pul varaqlarini (yoki `titles`) formatlaydi. Takror chaqirish xavfsiz (idempotent)."""
    meta = spreadsheet.fetch_sheet_metadata()
    sheets = [(s["properties"]["title"], s["properties"]["sheetId"]) for s in meta.get("sheets", [])]
    chosen = [(t, i) for t, i in sheets if (t in titles if titles is not None else is_money_tab(t))]
    if not chosen:
        return {"tabs": 0, "formats": 0, "converted": 0}
    res = spreadsheet.values_batch_get([f"'{t}'" for t, _ in chosen], params={"valueRenderOption": "FORMULA"})
    reqs: List[Dict[str, Any]] = []
    updates: List[Dict[str, Any]] = []
    for (title, sid), vr in zip(chosen, res.get("valueRanges", [])):
        vals = vr.get("values", [])
        reqs += build_requests(title, sid, vals)
        if convert:
            updates += text_to_number_updates(title, vals)
    if updates:
        spreadsheet.values_batch_update({"valueInputOption": "USER_ENTERED", "data": updates})
    for i in range(0, len(reqs), 100):
        spreadsheet.batch_update({"requests": reqs[i:i + 100]})
    return {"tabs": len(chosen), "formats": len(reqs), "converted": len(updates)}


async def retrofit(warehouse: Any, titles: Optional[Sequence[str]] = None, convert: bool = True) -> Dict[str, int]:
    """Bot ishga tushganda va varaq o'zgarganda: `await retrofit(warehouse)`."""
    sheets = warehouse._sheets
    try:
        res = await sheets.run(retrofit_sync, sheets.spreadsheet, titles, convert)
        logger.info("💵 Pul formati #,##0 \"uzs\": %s", res)
        return res
    except Exception:
        logger.warning("Pul formatini qo'llab bo'lmadi", exc_info=True)
        return {}
