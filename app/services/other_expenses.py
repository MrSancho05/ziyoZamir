"""🧾 Boshqa xarajatlar — ombor tovarlariga aloqasi yo'q xarajatlar (benzin, ofis, transport, ta'mirlash ...).

Alohida Google Sheets varag'i «Прочие расходы»: Дата | Категория | Описание | Сумма (сум) | Ответственный.
Varaq bo'lmasa — bot o'zi yaratadi. Ombor qiymati / Приход / Расход hisoblariga aralashmaydi."""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, replace
from datetime import date, datetime
from typing import Dict, List, Optional, Tuple

from gspread.exceptions import WorksheetNotFound
from gspread.utils import ValueInputOption, ValueRenderOption, rowcol_to_a1

from app.services import cache_bus
from app.services.sheet_rows import insert_row_by_date
from app.services.sheets import SheetsClient
from app.services.warehouse import _cell, _find_col, _header_index, clean_text, num_out, parse_number, to_date

logger = logging.getLogger(__name__)

HEADERS = ("Дата", "Категория", "Описание", "Сумма (сум)", "Ответственный")
# (sheetga yoziladigan nom, uz tugmasi, ru tugmasi)
DEFAULT_CATEGORIES: Tuple[Tuple[str, str, str], ...] = (
    ("Топливо / Бензин", "⛽ Yoqilg'i / Benzin", "⛽ Топливо / Бензин"),
    ("Офис / Помещение", "🏢 Xona / Ofis jihozlari", "🏢 Помещение / Офис"),
    ("Транспорт / Грузы", "🚚 Transport / Yuk", "🚚 Транспорт / Грузы"),
    ("Ремонт", "🔧 Ta'mirlash", "🔧 Ремонт"),
    ("Озиқ-овқат", "🥗 Oziq-ovqat", "🥗 Питание (Озиқ-овқат)"),
    ("Прочее", "📌 Boshqa", "📌 Прочее"),
)
CACHE_TTL = 60.0


def _is_food(category: str) -> bool:
    from app.services.resolve import is_food_label
    return is_food_label(category)


def _norm_category(category: str) -> str:
    """🥗 «Do'kon xarajati», «Bozorlik», «Oziq-ovqat» ... -> yagona «Озиқ-овқат»."""
    from app.services.resolve import FOOD_CATEGORY
    return FOOD_CATEGORY if _is_food(category) else category


def category_label(name: str, lang: str) -> str:
    for canon, uz, ru in DEFAULT_CATEGORIES:
        if canon.casefold() == str(name).strip().casefold():
            if lang == "cyrl":
                from app.locales.translit import latin_to_cyrillic
                return latin_to_cyrillic(uz)
            return ru if lang == "ru" else uz
    return f"🧾 {name}" if name else "🧾 —"


@dataclass
class OtherExpense:
    day: date
    category: str
    description: str
    amount: float
    who: str
    row: int = 0                 # varaqdagi qator raqami (1 dan)
    tab: str = ""                # qaysi varaqda («Прочие расходы 2026»)

    def expect(self) -> Dict[str, object]:
        return {"row": self.row, "iso": self.day.isoformat(), "amount": self.amount, "description": self.description,
                "tab": self.tab, "category": self.category}


@dataclass
class OtherSummary:
    total: float
    count: int
    by_category: Dict[str, float]
    rows: List[OtherExpense]


class OtherExpensesService:
    def __init__(self, sheets: SheetsClient, tab: str, tz) -> None:
        self._sheets = sheets
        self.base = tab
        self._tz = tz
        self._rows: List[OtherExpense] = []
        self._ts = 0.0
        self.food_mirror = None      # 🥗 food_report.FoodMirror: oziq-ovqat -> «Озиқ-овқат» qarzi (main.py)

    @property
    def tab(self) -> str:
        fn = getattr(self._sheets, "year_title", None)
        return fn(self.base) if fn is not None else self.base

    @tab.setter
    def tab(self, value: str) -> None:
        self.base = value

    def _titles(self) -> List[str]:
        """O'qiladigan varaqlar: yilsiz eski nom + oxirgi yillar («Прочие расходы 2025 / 2026 / 2027»)."""
        fn = getattr(self._sheets, "year_title", None)
        if fn is None:
            return [self.base]
        year = datetime.now(self._tz).year if self._tz else date.today().year
        out = []
        for y in range(year - 4, year + 1):
            t = fn(self.base, y)
            if t not in out:
                out.append(t)
        return out

    def _ws(self, title: Optional[str] = None):
        """Varaq bo'lmasa yaratiladi va sarlavhalar yoziladi."""
        ss = self._sheets.spreadsheet
        title = title or self.tab
        try:
            ws = ss.worksheet(title)
        except WorksheetNotFound:
            ws = ss.add_worksheet(title, rows=500, cols=len(HEADERS))
            ws.update([list(HEADERS)], "A1:E1", value_input_option=ValueInputOption.raw)
            try:
                ss.batch_update({"requests": [
                    {"repeatCell": {"range": {"sheetId": ws.id, "startRowIndex": 0, "endRowIndex": 1},
                                    "cell": {"userEnteredFormat": {"textFormat": {"bold": True}}},
                                    "fields": "userEnteredFormat.textFormat.bold"}},
                    {"updateSheetProperties": {"properties": {"sheetId": ws.id, "gridProperties": {"frozenRowCount": 1}},
                                               "fields": "gridProperties.frozenRowCount"}}]})
            except Exception:
                logger.warning("«%s» sarlavhasini formatlab bo'lmadi", title, exc_info=True)
            _money_format(ss, title)                  # 💵 «Сумма (сум)» — #,##0" uzs"
            logger.info("«%s» varag'i yaratildi", title)
            forget = getattr(self._sheets, "forget_titles", None)
            if forget is not None:
                forget()
        return ws

    @staticmethod
    def _cols(header) -> Dict[str, Optional[int]]:
        return {"date": _find_col(header, "Дата"), "cat": _find_col(header, "Категория"),
                "desc": _find_col(header, "Описание"), "sum": _find_col(header, "Сумма (сум)", "сумма"),
                "who": _find_col(header, "Ответственный", "ответствен")}

    def _read_sync(self) -> List[OtherExpense]:
        out: List[OtherExpense] = []
        for title in self._titles():
            try:
                out += self._read_one(title)
            except WorksheetNotFound:
                continue
        return out

    def _read_one(self, title: str) -> List[OtherExpense]:
        ws = self._sheets.spreadsheet.worksheet(title) if title != self.tab else self._ws()
        values = ws.get_all_values(value_render_option=ValueRenderOption.unformatted)
        if not values:
            return []
        h = _header_index(values, "Категория", "Сумма")
        c = self._cols(values[h])
        out = []
        year = date.today().year
        for i, row in enumerate(values[h + 1:], start=h + 2):
            amount = parse_number(_cell(row, c["sum"]))
            day = to_date(_cell(row, c["date"]), year)
            if not amount or day is None:
                continue
            out.append(OtherExpense(day=day, category=_norm_category(str(_cell(row, c["cat"])).strip()),
                                    description=str(_cell(row, c["desc"])).strip(), amount=amount,
                                    who=str(_cell(row, c["who"])).strip(), row=i, tab=ws.title))
        return out

    def reset_cache(self) -> None:
        self._ts = 0.0

    def _locate(self, expect: Dict[str, object]) -> Tuple[object, OtherExpense]:
        title = str(expect.get("tab") or self.tab)
        ws = self._ws(title)
        rows = self._read_one(title)
        def same(r: OtherExpense) -> bool:
            return (r.day.isoformat() == expect.get("iso") and abs(r.amount - float(expect.get("amount") or 0)) < 1e-6
                    and r.description == expect.get("description"))
        hit = next((r for r in rows if r.row == int(expect.get("row") or 0) and same(r)), None)
        if hit is None:
            matches = [r for r in rows if same(r)]
            if len(matches) != 1:
                raise LookupError("other expense row moved")
            hit = matches[0]
        return ws, hit

    def _delete_sync(self, expect: Dict[str, object]) -> OtherExpense:
        ws, r = self._locate(expect)
        self._sheets.spreadsheet.batch_update({"requests": [{"deleteDimension": {"range": {
            "sheetId": ws.id, "dimension": "ROWS", "startIndex": r.row - 1, "endIndex": r.row}}}]})
        return r

    async def _mirror(self, action: str, *args) -> None:
        if self.food_mirror is None:
            return
        try:
            from app.services import audit_trail
            with audit_trail.quiet():
                await getattr(self.food_mirror, action)(*args)
        except Exception:
            logger.exception("🥗 Oziq-ovqat qarzini (%s) «Долги магазинам» ga ko'chirib bo'lmadi", action)

    async def delete(self, expect: Dict[str, object]) -> OtherExpense:
        r = await self._sheets.run(self._delete_sync, expect)
        self._ts = 0.0
        if _is_food(r.category):
            await self._mirror("removed", r.day.isoformat(), r.amount, r.description)
        cache_bus.invalidate_all()
        from app.services import audit_trail
        await audit_trail.log("del_other", r.description, {"date": r.day, "category": r.category, "amount": r.amount})
        return r

    def _update_sync(self, expect: Dict[str, object], fields: Dict[str, object]) -> OtherExpense:
        """fields: amount, category, description, iso."""
        ws, r = self._locate(expect)
        values = ws.get_all_values()
        h = _header_index(values, "Категория", "Сумма") if values else 0
        c = self._cols(values[h] if values else HEADERS)
        data = []
        for key, col, conv in (("iso", "date", str), ("category", "cat", str),
                               ("description", "desc", lambda v: clean_text(str(v), 200)),
                               ("amount", "sum", lambda v: num_out(float(v)))):
            if key in fields and c.get(col) is not None:
                data.append({"range": rowcol_to_a1(r.row, c[col] + 1), "values": [[conv(fields[key])]]})
        if data:
            ws.batch_update(data, value_input_option=ValueInputOption.user_entered)
        return r

    async def update(self, expect: Dict[str, object], fields: Dict[str, object]) -> OtherExpense:
        r = await self._sheets.run(self._update_sync, expect, fields)       # r — tahrirdan oldingi qator
        self._ts = 0.0
        if self.food_mirror is not None:
            new = replace(r, day=date.fromisoformat(str(fields["iso"])) if fields.get("iso") else r.day,
                          category=str(fields.get("category") or r.category),
                          description=str(fields.get("description") or r.description),
                          amount=float(fields["amount"]) if fields.get("amount") is not None else r.amount)
            await self._mirror("changed", r, new)
        cache_bus.invalidate_all()
        from app.services import audit_trail
        await audit_trail.log("edit_other", r.description, {"date": r.day, "old_amount": r.amount, "fields": fields})
        return r

    async def rows(self, force: bool = False) -> List[OtherExpense]:
        if force or time.monotonic() - self._ts > CACHE_TTL:
            self._rows = await self._sheets.run(self._read_sync)
            self._ts = time.monotonic()
        return self._rows

    async def ensure_sheet(self) -> None:
        await self._sheets.run(self._ws)

    def _add_sync(self, day: date, category: str, description: str, amount: float, who: str) -> int:
        ws = self._ws()
        values = ws.get_all_values()
        h = _header_index(values, "Категория", "Сумма") if values else 0
        c = self._cols(values[h] if values else HEADERS)
        c = {k: (v if v is not None else i) for i, (k, v) in enumerate(c.items())}
        cells: List[object] = [None] * (max(c.values()) + 1)          # begona ustunlarga tegilmaydi (None)
        for k, v in (("date", day.isoformat()), ("cat", category), ("desc", clean_text(description, 200)),
                     ("sum", num_out(amount)), ("who", who)):
            cells[c[k]] = v
        # 📅 xronologik: o'tgan sana — yangiroq qatorlar ustiga
        target = insert_row_by_date(ws, c["date"], day, cells, header_rows=h + 1,
                                    spreadsheet=self._sheets.spreadsheet).row
        return target

    async def add(self, day: date, category: str, description: str, amount: float, who: str) -> int:
        row = await self._sheets.run(self._add_sync, day, category, description, amount, who)
        self._ts = 0.0
        from app.services import undo
        undo.note(k="other", e={"row": row, "iso": day.isoformat(), "amount": float(amount), "tab": self.tab,
                                "description": clean_text(description, 200), "category": category})
        if _is_food(category):                       # 🥗 oziq-ovqat — to'lanmagan qarz (🔴 Активный долг)
            with undo.nested():
                await self._mirror("added", day, description, amount, who)
        cache_bus.invalidate_all()
        from app.services import audit_trail
        await audit_trail.log("other", description, {"date": day, "category": category, "amount": amount})
        return row

    async def summary(self, start: date, end: date) -> OtherSummary:
        rows = [r for r in await self.rows() if start <= r.day <= end]
        by_cat: Dict[str, float] = {}
        for r in rows:
            by_cat[r.category or "—"] = by_cat.get(r.category or "—", 0.0) + r.amount
        return OtherSummary(total=sum(r.amount for r in rows), count=len(rows),
                            by_category=dict(sorted(by_cat.items(), key=lambda kv: -kv[1])), rows=rows)


def _money_format(ss, title: str) -> None:
    try:
        from app.services import sheet_format
        sheet_format.retrofit_sync(ss, [title], convert=False)
    except Exception:
        logger.warning("«%s» pul formatini qo'llab bo'lmadi", title, exc_info=True)
