"""📅 Sanali jurnallarga qator qo'shish — har doim xronologik joyiga (Приход, Расход, Долги магазинам, Прочие расходы).

`insert_row_by_date(ws, date_col_idx, entry_date, row_values, header_rows=1)`:
  • sana oxirgi qatorlardan keyin (yoki teng) — odatdagidek oxiriga yoziladi;
  • sana eskiroq — «sana <= entry_date» bo'lgan oxirgi qatordan keyin, birinchi yangiroq qatordan oldin bo'sh qator
    ochiladi (`insertDimension`) va qiymatlar shu yerga yoziladi. Formulalar, boshqa varaqlardagi diapazonlar va
    qator formati buzilmaydi;
  • eng birinchi ma'lumot qatoridan ham oldin bo'lsa — qator uning ORTIDAN ochiladi va birinchi qator pastga
    ko'chiriladi: `$D$2:D…` / `Приход!B2:B…` kabi 2-qatordan boshlangan havolalar yangi qatorni ham qamrab oladi;
  • oxirida «Итого / Жами» qatori bo'lsa — yangi qator uning ustiga qo'yiladi va jami diapazoni kengaytiriladi.

Dublikat qatorli «Баланс магазинов» kabi yig'ma varaqlar bu yerdan foydalanmaydi (o'z qatorida yangilanadi)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any, Callable, Dict, List, Optional, Sequence, Union

from gspread.utils import ValueInputOption, ValueRenderOption, rowcol_to_a1

from app.services.sheet_dates import to_date
from app.services.workers import extend_range_end, is_summary_name

DateReader = Callable[[Any], Optional[date]]


@dataclass(frozen=True)
class Slot:
    """Yangi qator(lar) joyi. row — 1 dan; opened=True — qator ochish kerak (aks holda bo'sh joyga yoziladi)."""
    row: int
    opened: bool = False
    at_top: bool = False                 # eng birinchi ma'lumot qatori oldiga
    total_row: Optional[int] = None      # «Итого» qatori (ochilgandan KEYINGI raqami emas — hozirgisi)
    last: int = 0                        # oxirgi ma'lumot qatori (1 dan; bo'sh varaqda — sarlavha qatori)
    has_data: bool = True


def _filled(row: Sequence[Any]) -> bool:
    return any(str(x).strip() for x in row or [])


def _is_total(row: Sequence[Any], date_col: int, read: DateReader) -> bool:
    """«Итого», «Жами», «Jami» — sanasi yo'q va boshlang'ich kataklaridan birida jami so'zi bor qator."""
    if read(row[date_col] if date_col < len(row) else "") is not None:
        return False
    return any(is_summary_name(x) for x in list(row or [])[:3] if isinstance(x, str) and x.strip())


def find_slot(values: Sequence[Sequence[Any]], date_col_idx: int, entry_date: Optional[date], header_rows: int = 1,
              read: DateReader = to_date, filled: Optional[Callable[[Sequence[Any]], bool]] = None,
              totals_row: bool = True) -> Slot:
    """Xronologik joy. Tartibi buzilgan eski jurnalda ham barqaror: tepada yangiroq, pastda eskiroq qatorlar eng kam
    bo'ladigan joy tanlanadi (tartibli jurnalda bu — aynan «sana <= entry_date» oxirgi qatoridan keyin).
    entry_date=None — faqat oxiriga (bugungi yozuvlar)."""
    has = filled or _filled
    rows = [(i + 1, row) for i, row in enumerate(values) if i >= header_rows]
    totals = {r for r, row in rows if totals_row and _filled(row) and _is_total(row, date_col_idx, read)}
    data = [(r, row) for r, row in rows if r not in totals and has(row)]
    total = min((r for r in totals if not data or r > data[-1][0]), default=None)     # oxiridagi jami qatori
    last = data[-1][0] if data else header_rows
    end = Slot(last + 1, total is not None and last + 1 >= total, total_row=total, last=last, has_data=bool(data))
    if entry_date is None or not data:
        return end
    dated = [(r, d) for r, d in ((r, read(row[date_col_idx] if date_col_idx < len(row) else "")) for r, row in data)
             if d is not None]
    newer_above, older_below = 0, sum(1 for _r, d in dated if d < entry_date)
    best_row, best = None, None
    for r, d in dated:                                       # nomzod: shu qatorning oldi
        cost = newer_above + older_below
        if d > entry_date and (best is None or cost <= best):
            best_row, best = r, cost
        newer_above += d > entry_date
        older_below -= d < entry_date
    if best_row is None or newer_above + older_below <= best:         # oxiri — teng bo'lsa ham afzal
        return end
    return Slot(best_row, True, best_row == data[0][0], total, last)


def open_requests(sheet_id: int, slot: Slot, width: int, count: int = 1) -> List[Dict[str, Any]]:
    """`slot` uchun `count` ta bo'sh qator ochadigan batchUpdate so'rovlari (qiymatlar keyin yoziladi)."""
    if not slot.opened:
        return []
    start = slot.row - 1                                     # 0 dan
    if not slot.at_top:
        return [{"insertDimension": {"range": {"sheetId": sheet_id, "dimension": "ROWS", "startIndex": start,
                                               "endIndex": start + count},
                                     "inheritFromBefore": slot.has_data}}]

    def rng(r0: int, n: int) -> Dict[str, int]:
        return {"sheetId": sheet_id, "startRowIndex": r0, "endRowIndex": r0 + n, "startColumnIndex": 0,
                "endColumnIndex": width}
    return [
        {"insertDimension": {"range": {"sheetId": sheet_id, "dimension": "ROWS", "startIndex": start + 1,
                                       "endIndex": start + 1 + count}, "inheritFromBefore": True}},
        {"copyPaste": {"source": rng(start, 1), "destination": rng(start + count, 1), "pasteType": "PASTE_NORMAL"}},
        {"updateCells": {"range": rng(start, count), "fields": "userEnteredValue"}},      # eski qiymatlar tozalanadi
    ]


def _extend_totals(ws, slot: Slot, count: int, first_data: int) -> None:
    """Qator «Итого» ustiga qo'yildi: SUM(D2:D9) o'z-o'zidan kengaymaydi — oxirgi qatorgacha cho'ziladi."""
    if slot.total_row is None or not slot.opened or slot.row <= slot.last:
        return
    r = slot.total_row + count
    row = (ws.get(f"{r}:{r}", value_render_option=ValueRenderOption.formula) or [[]])[0]
    data = []
    for c, f in enumerate(row):
        new = extend_range_end(f, first_data, slot.last, slot.row + count - 1) if isinstance(f, str) else f
        if new != f:
            data.append({"range": rowcol_to_a1(r, c + 1), "values": [[new]]})
    if data:
        ws.batch_update(data, value_input_option=ValueInputOption.user_entered)


def open_rows(ws, slot: Slot, width: int, count: int = 1, spreadsheet: Any = None, header_rows: int = 1) -> None:
    """Qatorlarni ochadi; oxiriga yozishda varaq qatorlari yetmasa — qo'shadi."""
    if slot.opened:
        (spreadsheet or ws.spreadsheet).batch_update({"requests": open_requests(ws.id, slot, width, count)})
        _extend_totals(ws, slot, count, header_rows + 1)
    elif ws.row_count < slot.row + count - 1:
        ws.add_rows(slot.row + count - 1 - ws.row_count + 100)


RowValues = Union[Sequence[Any], Callable[[int], Sequence[Any]]]


def insert_row_by_date(ws, date_col_idx: int, entry_date: date, row_values: RowValues, header_rows: int = 1,
                       spreadsheet: Any = None, values: Optional[Sequence[Sequence[Any]]] = None,
                       state: Optional[Dict[str, Any]] = None, clear_background: bool = True) -> Slot:
    """Bitta qatorni sanasi bo'yicha joyiga yozadi (USER_ENTERED) va joyini qaytaradi.

    row_values — ro'yxat yoki `funksiya(qator_raqami) -> ro'yxat` (qator raqamiga bog'liq formulalar uchun);
    None qiymatli kataklarga tegilmaydi. `state` — tarmoq xatosidan keyingi qayta urinishda qator ikki marta
    ochilmasligi uchun: chaqiruvchi bir xil lug'atni qayta beradi."""
    ss = spreadsheet if spreadsheet is not None else getattr(ws, "spreadsheet", None)
    state = state if state is not None else {}
    slot = state.get("slot")
    if slot is None:
        if values is None:
            try:
                values = ws.get_all_values(value_render_option=ValueRenderOption.unformatted)
            except TypeError:                                # soddalashtirilgan worksheet obyekti
                values = ws.get_all_values()
        slot = find_slot(values, date_col_idx, entry_date, header_rows)
        cells = list(row_values(slot.row) if callable(row_values) else row_values)
        width = max([len(cells)] + [len(r) for r in values])
        open_rows(ws, slot, width, 1, ss, header_rows)
        state["slot"] = slot
    cells = list(row_values(slot.row) if callable(row_values) else row_values)
    data = [{"range": rowcol_to_a1(slot.row, c + 1), "values": [[v]]} for c, v in enumerate(cells) if v is not None]
    if len(data) == len(cells):                              # uzluksiz qator — bitta diapazon
        end = rowcol_to_a1(slot.row, len(cells))
        ws.update([cells], f"A{slot.row}:{end}", value_input_option=ValueInputOption.user_entered)
    elif data:
        ws.batch_update(data, value_input_option=ValueInputOption.user_entered)
    if slot.opened and clear_background and ss is not None:   # qo'shni qatorning yashil / sariq foni ko'chmasin
        ss.batch_update({"requests": [{"repeatCell": {
            "range": {"sheetId": ws.id, "startRowIndex": slot.row - 1, "endRowIndex": slot.row,
                      "startColumnIndex": 0, "endColumnIndex": len(cells)},
            "cell": {}, "fields": "userEnteredFormat.backgroundColor"}}]})
    return slot
