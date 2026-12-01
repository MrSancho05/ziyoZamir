"""📅 Yangi yilga o'tish (1-yanvar 00:05 Asia/Tashkent avtomatik yoki Admin buyrug'i bilan).

1. Arxiv: «Приход», «Расход», «Остатки и Расходы» nusxalanadi -> «Приход 2026», «Расход 2026», «Остатки и Расходы
   2026»; nusxalardagi formulalar QIYMATga aylantiriladi (eski yil raqamlari o'zgarmaydi) va varaqlar
   ogohlantiruvchi himoya bilan qulflanadi. Arxivda faqat eski yil qatorlari qoladi.
2. Ishchi «Приход» / «Расход» dan eski yil qatorlari butunlay o'chiriladi (birinchi qator — formulalar namunasi —
   bo'shatilib qoldiriladi). Jadval (Table) va SUMIFS / qoldiq formulalari, ≥ 0 tekshiruvlari joyida qoladi.
3. Boshlang'ich qoldiq: FAQAT qoldig'i > 0 VA o'rtacha narxi > 0 bo'lgan tovarlar yangi yil «Приход» iga
   1-yanvar sanasi bilan «Начальный остаток {yil}» bo'lib yoziladi (miqdor + narx). Narxsiz yoki 0 qoldiqli tovarlar
   o'tkazilmaydi (katalogda qoladi, qoldiq 0 dan boshlanadi). Bu qatorlar Dashboard da «xarid» hisoblanmaydi.
Takror ishga tushirish xavfsiz: jadvaldagi `zz_rollover_{yil}` belgisi bo'lsa — hech narsa qilinmaydi."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Dict, List, Optional, Tuple

from gspread.exceptions import WorksheetNotFound

from app.services.flows_grid import OPENING_MARK

logger = logging.getLogger(__name__)

MARKER = "zz_rollover_{year}"


@dataclass
class RolloverPlan:
    year: int
    carried: List[Tuple[str, str, float, float]] = field(default_factory=list)   # (nom, birlik, qoldiq, narx)
    skipped_no_price: List[str] = field(default_factory=list)
    old_rows: Dict[str, int] = field(default_factory=dict)                      # varaq -> eski yil qatorlari
    done: bool = False

    @property
    def nothing(self) -> bool:
        """Eski yil qatorlari yo'q — o'tkaziladigan narsa yo'q (qoldiq IKKI MARTA yozilmasligi uchun to'xtatiladi)."""
        return not any(self.old_rows.values())

    @property
    def carried_value(self) -> float:
        return sum(q * p for _n, _u, q, p in self.carried)


def _marker_exists(wh, year: int) -> bool:
    meta = wh._sheets.spreadsheet.fetch_sheet_metadata(params={"fields": "developerMetadata(metadataKey)"})
    return any(m.get("metadataKey") == MARKER.format(year=year) for m in meta.get("developerMetadata", []) or [])


def _date_rows(wh, title: str, year: int) -> Tuple[Any, int, List[int], List[int]]:
    """(ws, sarlavha indeksi, eski yil qatorlari (1 dan), yangi yil qatorlari)."""
    from app.services.warehouse import _cell, _find_col, _header_index, to_date
    ws = wh._ws(title)
    values = ws.get_all_values()
    h = _header_index(values, "Наименование товара", "наименование")
    header = values[h] if values else []
    dc = _find_col(header, "Дата")
    dc = 0 if dc is None else dc
    nc = _find_col(header, "Наименование товара", "наименование")
    old, new = [], []
    current: Optional[date] = None
    for i, row in enumerate(values[h + 1:], start=h + 2):
        if not str(_cell(row, nc)).strip():
            continue
        d = to_date(_cell(row, dc), year - 1)
        current = d or current
        if current is None:
            continue
        (old if current.year < year else new).append(i)
    return ws, h, old, new


def plan_sync(wh, year: int) -> RolloverPlan:
    """Hech narsa yozmaydi: nimalar o'tkaziladi."""
    from app.services.warehouse import _cell, _find_col, _header_index, _key, parse_number, to_date
    plan = RolloverPlan(year)
    plan.done = _marker_exists(wh, year)
    net_new: Dict[str, float] = {}
    for title, sign in ((wh.inflow_tab, 1.0), (wh.outflow_tab, -1.0)):
        ws, h, old, new = _date_rows(wh, title, year)
        plan.old_rows[title] = len(old)
        values = ws.get_all_values()
        header = values[h] if values else []
        nc = _find_col(header, "Наименование товара", "наименование")
        qc = (_find_col(header, "Количество", "кол") if sign > 0 else
              _find_col(header, "Количество расхода", "количество", "кол"))
        for r in new:                                   # yangi yilda allaqachon kiritilganlar qoldiqdan ayriladi
            row = values[r - 1]
            net_new[_key(_cell(row, nc))] = net_new.get(_key(_cell(row, nc)), 0.0) + sign * (
                parse_number(_cell(row, qc)) or 0.0)
    for p in wh._read_catalog():
        stock = round(p.stock - net_new.get(_key(p.name), 0.0), 4)
        if stock <= 0:
            continue
        if not p.avg_price or p.avg_price <= 0:
            plan.skipped_no_price.append(p.name)
            continue
        plan.carried.append((p.name, p.unit, stock, round(p.avg_price, 2)))
    return plan


def _archive(wh, title: str, year: int) -> str:
    """Varaq nusxasi «{title} {old}» -> formulalar qiymatga -> yangi yil qatorlari olib tashlanadi -> himoya."""
    ss = wh._sheets.spreadsheet
    name = f"{title} {year - 1}"
    try:
        ss.worksheet(name)
        return name                                       # avval yaratilgan
    except WorksheetNotFound:
        pass
    src = wh._ws(title)
    res = ss.batch_update({"requests": [{"duplicateSheet": {"sourceSheetId": src.id, "newSheetName": name,
                                                            "insertSheetIndex": 999}}]})
    new_id = None
    try:
        new_id = res["replies"][0]["duplicateSheet"]["properties"]["sheetId"]
    except (KeyError, IndexError, TypeError):
        new_id = ss.worksheet(name).id
    ws = ss.worksheet(name)
    grid = {"sheetId": new_id, "startRowIndex": 0, "startColumnIndex": 0}
    reqs = [{"copyPaste": {"source": grid, "destination": grid, "pasteType": "PASTE_VALUES"}}]
    ss.batch_update({"requests": reqs})
    if title in (wh.inflow_tab, wh.outflow_tab):
        _ws, _h, _old, new = _date_rows(wh, name, year)
        if new:
            ss.batch_update({"requests": [{"deleteDimension": {"range": {
                "sheetId": new_id, "dimension": "ROWS", "startIndex": r - 1, "endIndex": r}}}
                for r in sorted(new, reverse=True)]})
    ss.batch_update({"requests": [{"addProtectedRange": {"protectedRange": {
        "range": {"sheetId": new_id}, "description": f"Архив {year - 1} — только чтение",
        "warningOnly": True}}}]})
    logger.info("Arxiv varaq yaratildi: %s", ws.title)
    return name


def _clear_old(wh, title: str, year: int) -> int:
    """Ishchi varaqdan eski yil qatorlari: birinchi ma'lumot qatori (formulalar namunasi) bo'shatiladi, qolganlari
    o'chiriladi."""
    from gspread.utils import ValueInputOption, ValueRenderOption, rowcol_to_a1
    ws, h, old, _new = _date_rows(wh, title, year)
    if not old:
        return 0
    template = h + 2
    ss = wh._sheets.spreadsheet
    drop = [r for r in old if r != template]
    if drop:
        ss.batch_update({"requests": [{"deleteDimension": {"range": {
            "sheetId": ws.id, "dimension": "ROWS", "startIndex": r - 1, "endIndex": r}}}
            for r in sorted(drop, reverse=True)]})
    if template in old:
        tpl = ws.get(f"{template}:{template}", value_render_option=ValueRenderOption.formula)
        row = tpl[0] if tpl else []
        data = [{"range": rowcol_to_a1(template, c + 1), "values": [[""]]}
                for c, v in enumerate(row) if not (isinstance(v, str) and v.startswith("="))]
        if data:
            ws.batch_update(data, value_input_option=ValueInputOption.raw)
        try:
            ss.batch_update({"requests": [wh._bg_request(ws, template, len(row) or 8, None)]})
        except Exception:
            pass
    return len(old)


def apply_sync(wh, year: int) -> RolloverPlan:
    from app.services.warehouse import InflowItem
    plan = plan_sync(wh, year)
    if plan.done or plan.nothing:
        if plan.nothing:
            plan.carried = []
        return plan
    for title in (wh.inflow_tab, wh.outflow_tab, wh.inventory_tab):
        _archive(wh, title, year)
    for title in (wh.inflow_tab, wh.outflow_tab):
        _clear_old(wh, title, year)
    if plan.carried:
        items = [InflowItem(name=n, unit=u, qty=q, price=p, supplier=f"{OPENING_MARK} {year}")
                 for n, u, q, p in plan.carried]
        wh._inflow_sync(items, date(year, 1, 1).isoformat(), date(year, 1, 1))
    wh._sheets.spreadsheet.batch_update({"requests": [{"createDeveloperMetadata": {"developerMetadata": {
        "metadataKey": MARKER.format(year=year), "metadataValue": date.today().isoformat(),
        "location": {"spreadsheet": True}, "visibility": "DOCUMENT"}}}]})
    plan.done = True
    return plan


async def plan(wh, year: int) -> RolloverPlan:
    return await wh._sheets.run(plan_sync, wh, year)


async def rollover_new_year(wh, year: int) -> RolloverPlan:
    """Asosiy kirish nuqtasi (jobs.py — 1-yanvar 00:05; Admin — tasdiqlash kartasi orqali)."""
    res = await wh._sheets.run(apply_sync, wh, year)
    wh.invalidate()
    logger.info("📅 Yangi yil %s: %d ta tovar o'tkazildi (%.0f so'm), narxsiz o'tkazilmadi: %d",
                year, len(res.carried), res.carried_value, len(res.skipped_no_price))
    return res
