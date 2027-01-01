import calendar
import logging
from datetime import date
from typing import Iterable

from gspread.exceptions import WorksheetNotFound

from app.locales.texts import MONTHS
from app.services.attendance_grid import (
    EXCUSED,
    MINUS,
    PLUS,
    Block,
    Grid,
    PeriodStats,
    cell_ref,
    compute_stats,
    find_block,
    find_blocks,
    is_markable_day,
    is_saturday,
    mark_duplicates,
    months_in_range,
)
from app.services.local_book import is_local
from app.services.payroll import (
    MonthReport,
    compute_pay,
    find_money_cols,
    parse_money,
    working_days_in_month,
)
from app.services.sheets import MONEY_PATTERN, SheetsClient
from app.services.workers import (
    AddResult,
    DayMark,
    HolidayResult,
    MarkResult,
    RemoveResult,
    Roster,
    SalaryResult,
    WorkerError,
    clean_worker_name,
    extend_range_end,
    is_summary_name,
    shift_formula,
)

logger = logging.getLogger(__name__)

RED = {"red": 0.9, "green": 0.45, "blue": 0.45}      # yakshanba (dam olish kuni)
SAT_COLOR = {"red": 1.0, "green": 0.9, "blue": 0.6}   # shanba (ixtiyoriy ish kuni)
WHITE = {"red": 1.0, "green": 1.0, "blue": 1.0}
GAP_ROWS = 2                                          # oy bloklari orasidagi bo'sh qatorlar


def _is_formula(value) -> bool:
    return isinstance(value, str) and value.startswith("=")


def _runs(rows: list[int]) -> list[tuple[int, int]]:
    """Ketma-ket qatorlar oraliqlari: [3, 4, 5, 8] -> [(3, 5), (8, 8)]."""
    out: list[tuple[int, int]] = []
    for r in sorted(rows):
        if out and r == out[-1][1] + 1:
            out[-1] = (out[-1][0], r)
        else:
            out.append((r, r))
    return out


def _fill(sheet_id: int, row0: int, row1: int, col0: int, col1: int, color: dict) -> dict:
    """Google Sheets API: [row0, row1) x [col0, col1) kataklarni bo'yash (0 dan sanaladi)."""
    return {"repeatCell": {
        "range": {"sheetId": sheet_id, "startRowIndex": row0, "endRowIndex": row1,
                  "startColumnIndex": col0, "endColumnIndex": col1},
        "cell": {"userEnteredFormat": {"backgroundColor": color}},
        "fields": "userEnteredFormat.backgroundColor",
    }}


class TemplateMissingError(Exception):
    """Yillik varaq ham yo'q, nusxa olinadigan oldingi yil varag'i ham yo'q."""

    def __init__(self, tab: str) -> None:
        super().__init__(tab)
        self.tab = tab


class LayoutError(Exception):
    """Jadval tuzilishi kutilganga mos emas (kun raqamlari qatori / oy bloki topilmadi)."""


class SheetChangedError(Exception):
    """Yo'qlama olish paytida jadvaldagi ishchilar ro'yxati o'zgarib qolgan."""


class HolidayError(Exception):
    """Rasmiy dam kuni: shu kunga yo'qlama belgisi qo'yilmaydi."""


class AttendanceService:
    """Yo'qlama jadvali: har YIL uchun bitta varaq (masalan 'Davomat 2026'), ichida oylar
    bloklar bo'lib ketma-ket joylashadi. Blok oy nomi (sarlavha qatori) bo'yicha topiladi.

    Yangi oy: oxirgi blokning nusxasi pastga qo'yiladi. Yangi yil: oldingi yil varag'ining
    oxirgi bloki bilan yangi varaq ochiladi."""

    def __init__(self, sheets: SheetsClient, tab_format: str, deduct_excused: bool = False,
                 holidays=None) -> None:
        self._sheets = sheets
        self._tab_format = tab_format
        self._deduct_excused = deduct_excused
        self._painted: set[tuple[int, int]] = set()
        self._holidays = holidays                    # app.storage.holidays.HolidayStore | None

    # ---------------- 📅 rasmiy dam kunlari ----------------
    @property
    def _off(self) -> set[date]:
        """Rasmiy dam kunlari (xotiradagi nusxa; `_run` avval SQLite dan yuklaydi)."""
        return self._holidays.days if self._holidays is not None else set()

    async def _run(self, fn, *args):
        if self._holidays is not None:
            await self._holidays.load()
        return await self._sheets.run(fn, *args)

    async def is_holiday(self, day: date) -> bool:
        return self._holidays is not None and day in await self._holidays.load()

    async def holidays(self) -> list[date]:
        return sorted(await self._holidays.load()) if self._holidays is not None else []

    async def declare_holidays(self, days: Iterable[date], by: int | None = None) -> HolidayResult:
        """Kun(lar)ni rasmiy dam kuni qiladi: ustun(lar) qizil, belgilar tozalanadi, ushlanma yo'q. Oy bloki hali
        yo'q bo'lsa — SQLite da saqlanadi va blok ochilganda o'zi qizil bo'ladi. Yakshanba baribir dam kuni."""
        days = sorted({d for d in days if is_markable_day(d)})
        if self._holidays is None or not days:
            raise ValueError("holidays")
        await self._holidays.load()
        cleared, pending = await self._sheets.run(self._apply_holidays, days)
        await self._holidays.add(days, by)
        return HolidayResult(days, cleared, pending)

    async def cancel_holidays(self, days: Iterable[date]) -> list[date]:
        """Dam kunini bekor qiladi: ustun rangi oddiy holatga qaytadi (belgilar qayta qo'yiladi)."""
        known = set(await self.holidays())
        days = sorted(set(days) & known)
        if days:
            await self._sheets.run(self._unpaint_holidays, days)
            await self._holidays.remove(days)
        return days

    def _by_month(self, days: list[date]) -> dict[tuple[int, int], list[date]]:
        out: dict[tuple[int, int], list[date]] = {}
        for d in days:
            out.setdefault((d.year, d.month), []).append(d)
        return out

    def _apply_holidays(self, days: list[date]) -> tuple[int, list[tuple[int, int]]]:
        cleared, pending = 0, []
        for (year, month), group in self._by_month(days).items():
            found = self._get_block(year, month, create=False)
            if found is None:
                pending.append((year, month))
                continue
            ws, values, block = found
            cols = [block.grid.day_cols[d.day] for d in group if d.day in block.grid.day_cols]
            workers = self._workers(block)
            if not cols or not workers:
                continue
            self._sheets.spreadsheet.batch_update({"requests": [
                _fill(ws.id, block.header_row - 1, block.last_row, c, c + 1, RED) for c in cols]})
            nums = {d.day for d in group}
            cleared += sum(1 for r in workers for d in r.marks if d in nums)
            ranges = [f"{cell_ref(a, c)}:{cell_ref(b, c)}" for c in cols for a, b in _runs([r.row for r in workers])]
            ws.batch_clear(ranges)                   # faqat shu kun(lar) ustuni, faqat ishchi qatorlari
            for r in workers:
                line = values[r.row - 1]
                for c in cols:
                    if c < len(line):
                        line[c] = ""
            self._safe_write_payable(ws, year, month, values)
            logger.info("Dam kunlari: %s, %s-oy, %d kun, %d belgi tozalandi", self.tab_name(year), month,
                        len(cols), cleared)
        return cleared, pending

    def _unpaint_holidays(self, days: list[date]) -> None:
        for (year, month), group in self._by_month(days).items():
            found = self._get_block(year, month, create=False)
            if found is None:
                continue
            ws, _values, block = found
            reqs = [_fill(ws.id, block.header_row - 1, block.last_row, c, c + 1,
                          RED if d.weekday() == 6 else SAT_COLOR if is_saturday(d) else WHITE)
                    for d in group for c in [block.grid.day_cols.get(d.day)] if c is not None]
            if reqs:
                self._sheets.spreadsheet.batch_update({"requests": reqs})

    # ---------------- ommaviy (async) ----------------
    async def load_day(self, day: date) -> tuple[list[str], list[str | None]]:
        return await self._run(self._load_day, day)

    async def set_marks(self, day: date, names: list[str], changes: dict[int, str | None]) -> None:
        """Faqat o'zgargan ishchilarning katakchalarini jadvalga darhol yozadi.
        `changes`: ishchi tartib raqami -> belgi (None = katakchani tozalash).
        Boshqa ishchilarning belgilari jadvaldagi joriy holatida qoladi."""
        await self._run(self._set_marks, day, names, changes)

    async def is_day_recorded(self, day: date) -> bool:
        return await self._run(self._is_day_recorded, day)

    async def peek_day(self, day: date) -> tuple[list[str], list[str | None]] | None:
        """Faqat o'qiydi, hech narsa yaratmaydi. Oy bloki yoki kun ustuni yo'q bo'lsa None."""
        return await self._run(self._peek_day, day)

    async def day_marks(self, day: date) -> list[DayMark] | None:
        """Bir kunning belgilari qator raqami bilan (bir xil ismlar ham alohida). Blok yo'q bo'lsa None."""
        return await self._run(self._day_marks, day)

    async def worker_names(self, year: int, month: int) -> list[str] | None:
        """Oy blokidagi ishchilar ismlari (admin ishchini jadvaldagi ism bilan bog'lashi uchun)."""
        return await self._run(self._worker_names, year, month)

    async def day_statuses(self, days: list[date]) -> dict[date, str]:
        """Har bir kun uchun: 'rec' (yo'qlama olingan), 'none' (olinmagan), 'nosheet' (jadvalda oy bloki yo'q)."""
        return await self._run(self._day_statuses, days)

    async def month_payroll(self, year: int, month: int, until: date) -> MonthReport:
        """Oy davomati + maosh hisobi (`until` sanagacha). Hech narsa yaratmaydi."""
        return await self._run(self._month_payroll, year, month, until)

    async def period_stats(self, start: date, end: date) -> PeriodStats:
        grids = await self._run(self._read_grids, months_in_range(start, end))
        return compute_stats(grids, start, end, self._off)

    # ---------------- ✏️ bitta ishchi, bitta kun ----------------
    async def month_roster(self, day: date) -> Roster | None:
        """`day` oyidagi ishchilar (qatorlari bilan). Hech narsa yaratmaydi — blok yo'q bo'lsa None."""
        return await self._run(self._month_roster, day)

    async def set_mark(self, day: date, row: int, name: str, mark: str | None) -> MarkResult:
        """FAQAT (row, day) katagini yozadi. Qatordagi ism yozishdan oldin qayta tekshiriladi."""
        res = await self._run(self._set_mark, day, row, name, mark)
        from app.services import undo
        undo.note(k="mark", day=day.isoformat(), row=row, name=name, old=res.old)
        return res

    # ---------------- 👷 ishchilar ro'yxati: FAQAT joriy oy bloki ----------------
    async def roster(self, today: date) -> Roster:
        """Joriy oy (today — Asia/Tashkent bugun) blokidagi ishchilar (kerak bo'lsa blok yaratiladi)."""
        return await self._run(self._roster, today)

    async def add_worker(self, today: date, name: str, salary: int) -> AddResult:
        return await self._run(self._add_worker, today, name, salary)

    async def remove_worker(self, today: date, row: int, name: str) -> RemoveResult:
        """Aynan `row` qatoridagi ishchi (ismi `name` bo'lsagina) o'chiriladi — bir xil ismli boshqasiga tegilmaydi."""
        return await self._run(self._remove_worker, today, row, name)

    async def set_salary(self, today: date, row: int, name: str, salary: int) -> SalaryResult:
        """Joriy oy blokidagi bitta «Oylik maosh» katagi. Eski oylar va to'lov formulasi o'zgarmaydi."""
        return await self._run(self._set_salary, today, row, name, salary)

    @staticmethod
    def _workers(block: Block) -> list:
        return [r for r in block.grid.rows if not is_summary_name(r.name)]

    def _roster(self, today: date) -> Roster:
        _ws, values, block = self._get_block(today.year, today.month, create=True)
        return self._roster_of(today, values, block)

    def _month_roster(self, day: date) -> Roster | None:
        found = self._get_block(day.year, day.month, create=False)
        return self._roster_of(day, found[1], found[2]) if found else None

    def _roster_of(self, day: date, values: list[list[str]], block: Block) -> Roster:
        workers = self._workers(block)
        salary_col, _ = self._money_cols(values, block)
        salaries = self._salaries(values, block.grid, salary_col) if salary_col is not None else {}
        return Roster(day.year, day.month, [r.name for r in workers],
                      [salaries.get(r.row) for r in workers], [r.row for r in workers])

    def _worker_at(self, ws, block: Block, row: int, name: str):
        """Blokdagi aynan `row` qatori: ishchi (sarlavha / «Жами» emas) va ismi `name`. Yozishdan bevosita oldin
        qatorning o'zi ham jadvaldan qayta o'qiladi. Mos kelmasa — WorkerError("moved"), hech narsa o'zgarmaydi."""
        hit = next((r for r in self._workers(block) if r.row == row), None)
        if hit is None or hit.name != name:
            raise WorkerError("moved", name)
        live = ws.row_values(row)
        if not live or str(live[0]).strip() != name:
            raise WorkerError("moved", name)
        return hit

    def _pay_of(self, ws, values: list[list[str]], block: Block, row: int, year: int,
                month: int) -> tuple[int | None, int | None]:
        """(oylik, to'lanadigan maosh). To'lov katagi formula bo'lsa — jadval hisoblagan qiymat, aks holda bot hisobi."""
        salary_col, payable_col = self._money_cols(values, block)
        if salary_col is None:
            return None, None
        salaries = self._salaries(values, block.grid, salary_col)
        pay = next(p for p in compute_pay(block.grid.rows, salaries, year, month, self._deduct_excused, self._off)
                   if p.row == row)
        payable = pay.payable
        if payable_col is not None:
            cell = ws.row_values(row, value_render_option="FORMULA")
            if payable_col < len(cell) and _is_formula(cell[payable_col]):
                shown = ws.row_values(row)
                payable = parse_money(shown[payable_col]) if payable_col < len(shown) else payable
        return pay.salary, payable

    def _set_salary(self, today: date, row: int, name: str, salary: int) -> SalaryResult:
        if not 0 < int(salary) < 10**12:
            raise WorkerError("bad_input", name)
        found = self._get_block(today.year, today.month, create=False)
        if found is None:
            raise WorkerError("not_found", name)
        ws, values, block = found
        salary_col, _ = self._money_cols(values, block)
        if salary_col is None:
            raise LayoutError()
        self._worker_at(ws, block, row, name)
        old = self._salaries(values, block.grid, salary_col).get(row)
        self._sheets.spreadsheet.batch_update({"requests": [{"repeatCell": {
            "range": {"sheetId": ws.id, "startRowIndex": row - 1, "endRowIndex": row,
                      "startColumnIndex": salary_col, "endColumnIndex": salary_col + 1},
            "cell": {"userEnteredFormat": {"numberFormat": {"type": "NUMBER", "pattern": MONEY_PATTERN}}},
            "fields": "userEnteredFormat.numberFormat"}}]})
        ws.update(range_name=cell_ref(row, salary_col), values=[[int(salary)]])
        line = values[row - 1]
        line.extend([""] * (salary_col + 1 - len(line)))
        line[salary_col] = str(int(salary))
        self._safe_write_payable(ws, today.year, today.month, values, only_row=row)
        _, payable = self._pay_of(ws, values, block, row, today.year, today.month)
        logger.info("Oylik o'zgardi: %s, %s-oy, %s-qator", self.tab_name(today.year), today.month, row)
        return SalaryResult(name, row, old, int(salary), payable, today.year, today.month)

    def _set_mark(self, day: date, row: int, name: str, mark: str | None) -> MarkResult:
        if mark not in (PLUS, MINUS, EXCUSED, None) or not is_markable_day(day):
            raise ValueError(f"Noto'g'ri belgi yoki kun: {mark!r}, {day}")
        if day in self._off:
            raise HolidayError()
        found = self._get_block(day.year, day.month, create=False)
        if found is None or day.day not in found[2].grid.day_cols:
            raise WorkerError("not_found", name)
        ws, values, block = found
        hit = self._worker_at(ws, block, row, name)
        if is_saturday(day) and mark != PLUS:
            mark = None                              # shanba ixtiyoriy: «kelmadi» = bo'sh katak, ushlanma yo'q
        old, col = hit.marks.get(day.day), block.grid.day_cols[day.day]
        ws.update(range_name=cell_ref(row, col), values=[[mark or ""]])
        line = values[row - 1]
        line.extend([""] * (col + 1 - len(line)))
        line[col] = mark or ""
        block = find_block(values, day.month)
        self._safe_write_payable(ws, day.year, day.month, values, only_row=row)
        salary, payable = self._pay_of(ws, values, block, row, day.year, day.month)
        return MarkResult(name, row, mark, old, salary, payable)

    def _add_worker(self, today: date, name: str, salary: int) -> AddResult:
        name = clean_worker_name(name)
        if not name or not 0 < int(salary) < 10**12:
            raise WorkerError("bad_input", name)
        ws, values, block = self._get_block(today.year, today.month, create=True)
        workers = self._workers(block)
        if not workers:
            raise LayoutError()                      # format/formula olinadigan namuna qator yo'q
        salary_col, payable_col = self._money_cols(values, block)
        if salary_col is None:
            raise LayoutError()
        anchor = workers[-1].row                     # joriy oy blokidagi oxirgi ishchi (1 dan)
        new_row = anchor + 1
        template = list(ws.row_values(anchor, value_render_option="FORMULA"))
        width = max(int(getattr(ws, "col_count", 0) or 0), len(template), salary_col + 1,
                    (payable_col or 0) + 1)
        day_cols = set(block.grid.day_cols.values())
        sid = ws.id
        self._sheets.spreadsheet.batch_update({"requests": [
            # 1) bitta bo'sh qator: pastdagi qatorlar (jami, keyingi bloklar) suriladi, ustiga yozilmaydi
            {"insertDimension": {"range": {"sheetId": sid, "dimension": "ROWS",
                                           "startIndex": anchor, "endIndex": anchor + 1},
                                 "inheritFromBefore": True}},
            # 2) oxirgi ishchi qatorining formati: chegaralar, tekislash, shanba/yakshanba ranglari, pul formati
            {"copyPaste": {"source": {"sheetId": sid, "startRowIndex": anchor - 1, "endRowIndex": anchor,
                                      "startColumnIndex": 0, "endColumnIndex": width},
                           "destination": {"sheetId": sid, "startRowIndex": anchor, "endRowIndex": anchor + 1,
                                           "startColumnIndex": 0, "endColumnIndex": width},
                           "pasteType": "PASTE_FORMAT"}},
            # 3) Oylik maosh — raqam, `#,##0" uzs"`
            {"repeatCell": {"range": {"sheetId": sid, "startRowIndex": anchor, "endRowIndex": anchor + 1,
                                      "startColumnIndex": salary_col, "endColumnIndex": salary_col + 1},
                            "cell": {"userEnteredFormat": {"numberFormat": {"type": "NUMBER",
                                                                            "pattern": MONEY_PATTERN}}},
                            "fields": "userEnteredFormat.numberFormat"}},
        ]})
        row: list = [""] * width
        row[0] = name
        row[salary_col] = int(salary)
        payable_formula = False
        for ci, v in enumerate(template):
            if ci in (0, salary_col) or ci in day_cols:
                continue                             # kunlar 1..31 bo'sh qoladi
            if isinstance(v, str) and v.startswith("="):
                row[ci] = shift_formula(v, new_row - anchor)
                payable_formula = payable_formula or ci == payable_col
        ws.update(range_name=f"{cell_ref(new_row, 0)}:{cell_ref(new_row, width - 1)}", values=[row],
                  value_input_option="USER_ENTERED")
        # «Жами» qatorlari: SUM(AH10:AH12) kabi oraliq oxirgi ishchida tugasa — yangi qatorgacha kengaytiriladi
        # (Sheets oraliq oxiridan keyin qo'yilgan qatorni o'zi qo'shmaydi)
        first = workers[0].row
        for r in block.grid.rows:
            if r.row > anchor and is_summary_name(r.name):
                srow = r.row + 1
                cur = list(ws.row_values(srow, value_render_option="FORMULA"))
                fixed = [extend_range_end(v, first, anchor, new_row) for v in cur]
                for ci, (a, b) in enumerate(zip(cur, fixed)):
                    if a != b:
                        ws.update(range_name=cell_ref(srow, ci), values=[[b]], value_input_option="USER_ENTERED")
        if payable_col is not None and not payable_formula:
            self._safe_write_payable(ws, today.year, today.month)    # formula yo'q — qiymat hisoblanadi
        logger.info("Ishchi qo'shildi: %s, %s-oy, %s-qator", self.tab_name(today.year), today.month, new_row)
        return AddResult(name, new_row, int(salary), today.year, today.month)

    def _remove_worker(self, today: date, row: int, name: str) -> RemoveResult:
        found = self._get_block(today.year, today.month, create=False)
        if found is None:
            raise WorkerError("not_found", name)
        ws, _values, block = found
        workers = self._workers(block)
        if len(workers) <= 1 and workers and workers[0].row == row:
            raise WorkerError("last", name)          # namuna qator qolishi kerak (keyingi oylar shundan oladi)
        hit = self._worker_at(ws, block, row, name)
        self._sheets.spreadsheet.batch_update({"requests": [{"deleteDimension": {"range": {
            "sheetId": ws.id, "dimension": "ROWS", "startIndex": hit.row - 1, "endIndex": hit.row}}}]})
        logger.info("Ishchi o'chirildi: %s, %s-oy, %s-qator", self.tab_name(today.year), today.month, hit.row)
        return RemoveResult(name, hit.row, today.year, today.month)

    # ---------------- varaq va bloklar (sinxron) ----------------
    def tab_name(self, year: int) -> str:
        return self._tab_format.format(year=year, month=1)

    def _find_ws(self, year: int):
        try:
            return self._sheets.spreadsheet.worksheet(self.tab_name(year))
        except WorksheetNotFound:
            return None

    def _get_block(self, year: int, month: int, create: bool):
        """(varaq, qiymatlar, blok) yoki None. create=True bo'lsa yo'q varaq/blok yaratiladi."""
        ws = self._find_ws(year)
        if ws is None:
            if not create:
                return None
            ws = self._create_year_ws(year, month)

        values = ws.get_all_values()
        block = find_block(values, month)
        if block is None:
            if not create:
                return None
            if not find_blocks(values):
                raise LayoutError()
            return self._append_month_block(ws, values, year, month)

        self._paint_once(ws, block, year, month, reset=False)
        return ws, values, block

    def _create_year_ws(self, year: int, month: int, title: str | None = None):
        """Yangi yil: oldingi yil varag'ining NUSXASIDA oxirgi oy bloki (faol ishchilar, oylik) qoladi, qolgani
        o'chiriladi va belgilar tozalanadi. Manba varaqqa tegilmaydi. `title` — vaqtinchalik nom."""
        name = title or self.tab_name(year)
        template = None
        for back in range(1, 6):
            template = self._find_ws(year - back)
            if template is not None:
                break
        if template is None:
            raise TemplateMissingError(name)

        blocks = find_blocks(template.get_all_values())
        if not blocks:
            raise LayoutError()
        last = blocks[-1]

        new_ws = self._sheets.spreadsheet.duplicate_sheet(
            source_sheet_id=template.id, new_sheet_name=name
        )
        if last.title_row > 1:
            new_ws.delete_rows(1, last.title_row - 1)   # oxirgi blokdan yuqoridagi hamma narsa

        values = new_ws.get_all_values()
        block = find_blocks(values)[0]
        span = self._reset_block(new_ws, block, year, month)
        values = new_ws.get_all_values()
        block = find_block(values, month)
        self._scrub_copy(new_ws, values, block)
        self._painted.discard((year, month))
        self._paint_once(new_ws, block, year, month, reset=True, span=span)
        self._safe_write_payable(new_ws, year, month)
        logger.info("Yangi yil varag'i yaratildi: %s", name)
        return new_ws

    def _scrub_copy(self, ws, values, block: Block) -> None:
        """Yangi yil nusxasida o'tgan yildan hech narsa qolmasin: to'lanadigan maosh qiymatlari (formula emas),
        blokdan pastdagi yozuvlar va katak izohlari."""
        ranges = []
        _salary, payable = self._money_cols(values, block)
        if payable is not None and block.grid.rows:
            formulas = ws.col_values(payable + 1, value_render_option="FORMULA")
            ranges += [cell_ref(r.row, payable) for r in self._workers(block)
                       if r.row - 1 < len(formulas) and str(formulas[r.row - 1]) and not _is_formula(formulas[r.row - 1])]
        width = max(int(getattr(ws, "col_count", 0) or 0), 1)
        if len(values) > block.last_row:
            ranges.append(f"{cell_ref(block.last_row + 1, 0)}:{cell_ref(len(values), width - 1)}")
        if ranges:
            ws.batch_clear(ranges)
        self._sheets.spreadsheet.batch_update({"requests": [{"updateCells": {
            "range": {"sheetId": ws.id}, "fields": "note"}}]})

    def _append_month_block(self, ws, values, year: int, month: int):
        """Oxirgi blokning nusxasini (format, ishchilar, oylik ustuni bilan) pastga qo'yadi."""
        template = find_blocks(values)[-1]
        height = template.last_row - template.title_row + 1
        new_title = template.last_row + 1 + GAP_ROWS
        new_last = new_title + height - 1
        if ws.row_count < new_last:
            ws.add_rows(new_last - ws.row_count)

        self._sheets.spreadsheet.batch_update({"requests": [{"copyPaste": {
            "source": {"sheetId": ws.id, "startRowIndex": template.title_row - 1,
                       "endRowIndex": template.last_row,
                       "startColumnIndex": 0, "endColumnIndex": ws.col_count},
            "destination": {"sheetId": ws.id, "startRowIndex": new_title - 1,
                            "endRowIndex": new_last,
                            "startColumnIndex": 0, "endColumnIndex": ws.col_count},
            "pasteType": "PASTE_NORMAL",
        }}]})

        pasted = next(b for b in find_blocks(ws.get_all_values()) if b.title_row == new_title)
        span = self._reset_block(ws, pasted, year, month)
        values = ws.get_all_values()
        block = find_block(values, month)
        self._paint_once(ws, block, year, month, reset=True, span=span)
        self._safe_write_payable(ws, year, month)
        logger.info("Yangi oy bloki qo'shildi: %s, %s-oy", self.tab_name(year), month)
        return ws, ws.get_all_values(), find_block(ws.get_all_values(), month)

    def _reset_block(self, ws, block: Block, year: int, month: int) -> tuple[int, int]:
        """Nusxadagi belgilarni tozalaydi, kun raqamlari va oy nomini yangilaydi.
        Qaytaradi: kun ustunlari oralig'i (c_min, c_max), 31 tagacha."""
        if not block.grid.day_cols:
            raise LayoutError()
        # Kun ustunlari ketma-ket: 1-kun ustunidan 31 tasi. Nusxa 30 kunlik oydan kelgan bo'lsa,
        # undagi 31-ustun bo'sh bo'ladi, shuning uchun oralig'ni nusxaga qarab emas, 1-kundan hisoblaymiz.
        c_min = block.grid.day_cols.get(1, min(block.grid.day_cols.values()))
        c_max = c_min + 30

        if block.grid.rows:
            ws.batch_clear([f"{cell_ref(block.header_row + 1, c_min)}:{cell_ref(block.last_row, c_max)}"])

        days_in_month = calendar.monthrange(year, month)[1]
        header = [d if d <= days_in_month else "" for d in range(1, 32)]
        ws.update(range_name=f"{cell_ref(block.header_row, c_min)}:{cell_ref(block.header_row, c_max)}",
                  values=[header])
        ws.update(range_name=cell_ref(block.title_row, block.title_col),
                  values=[[MONTHS["ru"][month - 1]]])
        return c_min, c_max

    # ---------------- kun bo'yicha o'qish / yozish ----------------
    def _load_day(self, day: date) -> tuple[list[str], list[str | None]]:
        _, _, block = self._get_block(day.year, day.month, create=True)
        if day.day not in block.grid.day_cols:
            raise LayoutError()
        rows = self._workers(block)
        return [r.name for r in rows], [r.marks.get(day.day) for r in rows]

    def _set_marks(self, day: date, names: list[str], changes: dict[int, str | None]) -> None:
        if not changes:
            return
        ws, values, block = self._get_block(day.year, day.month, create=True)
        grid = block.grid
        if day.day not in grid.day_cols:
            raise LayoutError()
        rows = self._workers(block)
        if [r.name for r in rows] != names:
            raise SheetChangedError()
        if day in self._off:
            raise HolidayError()

        target: dict[int, str] = {}                  # jadval qatori (1 dan) -> yoziladigan qiymat
        for idx, mark in changes.items():
            if not 0 <= idx < len(rows) or mark not in (PLUS, MINUS, EXCUSED, None):
                raise ValueError(f"Noto'g'ri belgi yoki ishchi raqami: {idx!r}, {mark!r}")
            target[rows[idx].row] = "" if mark is None else mark

        col = grid.day_cols[day.day]
        r_min, r_max = min(target), max(target)
        # Oraliqdagi o'zgarmagan kataklar jadvaldagi joriy qiymatida qoladi
        column = []
        for row_no in range(r_min, r_max + 1):
            line = values[row_no - 1] if row_no - 1 < len(values) else []
            column.append([target.get(row_no, line[col] if col < len(line) else "")])
        ws.update(range_name=f"{cell_ref(r_min, col)}:{cell_ref(r_max, col)}", values=column)

        # Maosh ustunini qayta hisoblash uchun jadvalni qayta o'qimaymiz: nusxani o'zimiz yangilaymiz
        for row_no, value in target.items():
            line = values[row_no - 1]
            line.extend([""] * (col + 1 - len(line)))
            line[col] = value
        self._safe_write_payable(ws, day.year, day.month, values)

    def _peek_day(self, day: date) -> tuple[list[str], list[str | None]] | None:
        found = self._get_block(day.year, day.month, create=False)
        if found is None:
            return None
        grid = found[2].grid
        if day.day not in grid.day_cols:
            return None
        rows = self._workers(found[2])
        return [r.name for r in rows], [r.marks.get(day.day) for r in rows]

    def _day_marks(self, day: date) -> list[DayMark] | None:
        found = self._get_block(day.year, day.month, create=False)
        if found is None or day.day not in found[2].grid.day_cols:
            return None
        return mark_duplicates([DayMark(r.name, r.row, r.marks.get(day.day)) for r in self._workers(found[2])])

    def _worker_names(self, year: int, month: int) -> list[str] | None:
        found = self._get_block(year, month, create=False)
        return [r.name for r in self._workers(found[2])] if found else None

    def _day_statuses(self, days: list[date]) -> dict[date, str]:
        if not days:
            return {}
        grids = self._read_grids(months_in_range(min(days), max(days)))
        out: dict[date, str] = {}
        for d in days:
            grid = grids.get((d.year, d.month))
            if d in self._off:
                out[d] = "holiday"
            elif grid is None or d.day not in grid.day_cols:
                out[d] = "nosheet"
            elif any(d.day in r.marks for r in grid.rows):
                out[d] = "rec"
            else:
                out[d] = "none"
        return out

    def _is_day_recorded(self, day: date) -> bool:
        found = self._get_block(day.year, day.month, create=False)
        if found is None:
            return False
        grid = found[2].grid
        return day.day in grid.day_cols and any(day.day in r.marks for r in grid.rows)

    def _read_grids(self, months: list[tuple[int, int]]) -> dict[tuple[int, int], Grid | None]:
        cache: dict[int, list[list[str]] | None] = {}
        grids: dict[tuple[int, int], Grid | None] = {}
        for year, month in months:
            if year not in cache:
                ws = self._find_ws(year)
                cache[year] = ws.get_all_values() if ws is not None else None
            values = cache[year]
            block = find_block(values, month) if values is not None else None
            if block is not None:
                block.grid.rows[:] = self._workers(block)
            grids[(year, month)] = block.grid if block is not None else None
        return grids

    # ---------------- bo'yash ----------------
    def _paint_once(self, ws, block: Block, year: int, month: int, reset: bool,
                    span: tuple[int, int] | None = None) -> None:
        """Dastur ishlagan davrda har bir oy blokini bir marta bo'yaydi.
        Bo'yash xatosi yo'qlama olishga to'sqinlik qilmaydi."""
        if (year, month) in self._painted or is_local(ws):   # lokal nusxada rang yo'q — fon ishchisi bo'yaydi
            return
        self._painted.add((year, month))
        try:
            self._paint_weekends(ws, block, year, month, reset, span)
        except Exception:
            logger.warning("Dam olish kunlarini bo'yab bo'lmadi: %s, %s-oy", self.tab_name(year),
                           month, exc_info=True)

    def _paint_weekends(self, ws, block: Block, year: int, month: int, reset: bool,
                        span: tuple[int, int] | None = None) -> None:
        """Yakshanba ustunlarini qizil, shanba ustunlarini och sariq (ixtiyoriy ish kuni) qiladi
        (kun raqamidan oxirgi ishchigacha).
        reset=True (yangi nusxa): avval hamma kun ustunlari oqlanadi, chunki nusxa oldingi
        oyning qizil ustunlari bilan kelgan. `span` - nusxadagi barcha kun ustunlari (31 tagacha)."""
        grid = block.grid
        if not grid.day_cols or not grid.rows:
            return
        row0, row1 = block.header_row - 1, block.last_row     # [row0, row1) - 0 dan
        days_in_month = calendar.monthrange(year, month)[1]
        cols = list(grid.day_cols.values())

        requests = []
        if reset:
            c0, c1 = span if span else (min(cols), max(cols))
            requests.append(_fill(ws.id, row0, row1, c0, c1 + 1, WHITE))
        for day, col in grid.day_cols.items():
            if day > days_in_month:
                continue
            weekday = date(year, month, day).weekday()
            if weekday == 6 or date(year, month, day) in self._off:      # yakshanba / rasmiy dam kuni
                requests.append(_fill(ws.id, row0, row1, col, col + 1, RED))
            elif weekday == 5:
                requests.append(_fill(ws.id, row0, row1, col, col + 1, SAT_COLOR))
        if requests:
            self._sheets.spreadsheet.batch_update({"requests": requests})

    # ---------------- maosh ----------------
    @staticmethod
    def _salaries(values: list[list[str]], grid: Grid, salary_col: int) -> dict[int, int | None]:
        out: dict[int, int | None] = {}
        for r in grid.rows:
            line = values[r.row - 1] if r.row - 1 < len(values) else []
            out[r.row] = parse_money(line[salary_col]) if salary_col < len(line) else None
        return out

    @staticmethod
    def _money_cols(values: list[list[str]], block: Block) -> tuple[int | None, int | None]:
        return find_money_cols(values, block.grid.day_cols,
                               rows=(block.title_row - 1, block.header_row - 1))

    def _safe_write_payable(self, ws, year: int, month: int,
                            values: list[list[str]] | None = None, only_row: int | None = None) -> None:
        """Maosh ustunini yangilash xatosi yo'qlamani saqlashga to'sqinlik qilmasin."""
        try:
            self._write_payable(ws, year, month, values, only_row)
        except Exception:
            logger.warning("To'lanadigan maoshni yangilab bo'lmadi: %s, %s-oy", self.tab_name(year),
                           month, exc_info=True)

    def _write_payable(self, ws, year: int, month: int,
                       values: list[list[str]] | None = None, only_row: int | None = None) -> None:
        """Shu oy blokidagi 'Oy uchun berilishi kerak bo'lgan maosh' ustunini qayta hisoblaydi.
        Katakda FORMULA bo'lsa tegilmaydi — jadval uni +/- va oylikdan o'zi hisoblaydi. «Жами» qatorlari ham
        o'zgarmaydi. `values` berilsa (yangilangan nusxa), jadval qayta o'qilmaydi."""
        if values is None:
            values = ws.get_all_values()
        block = find_block(values, month)
        if block is None or not block.grid.rows:
            return
        salary_col, payable_col = self._money_cols(values, block)
        if salary_col is None or payable_col is None:
            return
        grid = block.grid
        pays = compute_pay(grid.rows, self._salaries(values, grid, salary_col),
                           year, month, self._deduct_excused, self._off)

        formulas = ws.col_values(payable_col + 1, value_render_option="FORMULA")
        updates = []
        for r, pay in zip(grid.rows, pays):
            if pay.payable is None or is_summary_name(r.name) or (only_row is not None and r.row != only_row):
                continue
            cur = formulas[r.row - 1] if r.row - 1 < len(formulas) else ""
            if _is_formula(cur) or parse_money(cur) == pay.payable:
                continue
            updates.append({"range": cell_ref(r.row, payable_col), "values": [[pay.payable]]})
        if updates:
            ws.batch_update(updates)

    def _month_payroll(self, year: int, month: int, until: date) -> MonthReport:
        first = date(year, month, 1)
        end = min(date(year, month, calendar.monthrange(year, month)[1]), until)
        work_days = working_days_in_month(year, month)

        ws = self._find_ws(year)
        values = ws.get_all_values() if ws is not None else []
        block = find_block(values, month)
        if block is None:
            stats = compute_stats({(year, month): None}, first, end, self._off)
            return MonthReport(stats, None, work_days, self._deduct_excused, tab_found=False)

        block.grid.rows[:] = self._workers(block)    # «Жами» qatori ishchi emas: hisobot va jamiga qo'shilmaydi
        stats = compute_stats({(year, month): block.grid}, first, end, self._off)
        salary_col, _ = self._money_cols(values, block)
        pays = None
        if salary_col is not None:
            pays = compute_pay(block.grid.rows, self._salaries(values, block.grid, salary_col),
                               year, month, self._deduct_excused, self._off)
        return MonthReport(stats, pays, work_days, self._deduct_excused)
