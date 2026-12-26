"""Google Sheets client + 🛡 schema-enforced write layer (v37 zero-corruption engine).

Every gspread write made through `SheetsClient.run(...)` is recorded by a `WriteTracker` (Worksheet / Spreadsheet
proxies). When the call returns, still under the same lock, `SheetSchemaEngine.after_write` runs:

1. Columns are resolved by HEADER, never by position (`classify_header`): DATE / MONEY / QTY / TEXT.
2. Explicit `numberFormat` `repeatCell` for every classified column, rows 2..1000 (or further when the data is
   longer). The formats come from `FORMATS`:
   • DATE: dd.MM.yyyy
   • MONEY: #,##0" uzs"
   • QTY: #,##0 (536, 1,348 — never «536.»); a cell holding a real fraction (1.5) gets #,##0.## on that cell only
   • TEXT: TEXT (never on formula columns)
3. Google Sheets Tables (Table1..4) are expanded with `updateTable` so appended rows stay inside the table.
4. Post-write verification guard («Баланс магазинов» / «Долги магазинам»): the date cells are read back. If a cell
   shows «46,372 uzs», it is healed at once: the value is rewritten as ISO with USER_ENTERED, and the cell gets a
   DATE format.

Startup (main.py, every run, unconditionally):
• `enforce_all_sheets_column_formats(sheets)` formats every managed tab and ensures the required columns exist
  inside the Table range.
• `repair_all_sheets_data_integrity(sheets)` scans with FORMULA and FORMATTED renders:
  – date serials and «… uzs» text in date columns become real dates (dd.MM.yyyy), e.g. Мобах E3 → 16.12.2026;
  – «500,000 uzs» text in money columns becomes a number.
  Formulas are never rewritten. A second run writes nothing (idempotent)."""
from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

import gspread

logger = logging.getLogger(__name__)

WORKSHEET_TTL = 120.0        # soniya: jadvalda qo'lda o'chirilgan / qayta nomlangan varaq shu vaqtda seziladi
# shu amallardan keyin keshdagi Worksheet obyektlari (qator soni, varaqlar ro'yxati) eskiradi
_STRUCTURAL = ("batch_update", "add_worksheet", "del_worksheet", "duplicate_sheet", "reorder_worksheets")


class BackOffClient(gspread.http_client.BackOffHTTPClient):
    """429 / 408 / 5xx: 2, 4, 8 … 64 s kutib qayta (jami ~2 daqiqa); undan keyin xato qaytadi."""
    _MAX_BACKOFF = 64


# =====================================================================================================
# 🧭 Column schema: header -> kind -> numberFormat
# =====================================================================================================
DATE, MONEY, QTY, TEXT = "date", "money", "qty", "text"
DATE_PATTERN = "dd.MM.yyyy"
MONEY_PATTERN = '#,##0" uzs"'
# «#,##0.##» butun sonni «536.» qilib ko'rsatadi (Google Sheets oxirgi nuqtani tashlamaydi). Shuning uchun ustun —
# «#,##0», faqat haqiqiy kasr qiymatli kataklar (1.5 kg) — alohida «#,##0.##» (qiymatlar o'zgarmaydi).
QTY_PATTERN = "#,##0"
QTY_FRACTION_PATTERN = "#,##0.##"
QTY_FRAC = "qty_frac"
FORMATS: Dict[str, Dict[str, str]] = {
    DATE: {"type": "DATE", "pattern": DATE_PATTERN},
    MONEY: {"type": "NUMBER", "pattern": MONEY_PATTERN},
    QTY: {"type": "NUMBER", "pattern": QTY_PATTERN},
    QTY_FRAC: {"type": "NUMBER", "pattern": QTY_FRACTION_PATTERN},
    TEXT: {"type": "TEXT"},
}


def is_fraction(v: Any) -> bool:
    """Haqiqiy kasr son (1.5, 2.25) — True; 536 / 536.0 / matn / formula — False."""
    if isinstance(v, bool) or v in (None, ""):
        return False
    if isinstance(v, str):
        if v.startswith("="):
            return False
        try:
            v = float(v.replace("\xa0", "").replace(" ", "").replace(",", ""))
        except ValueError:
            return False
    try:
        f = float(v)
    except (TypeError, ValueError):
        return False
    return f == f and abs(f - round(f)) > 1e-9
FORMAT_ROWS = 1000                       # repeatCell: 2..1000-qatorlar (ma'lumot uzunroq bo'lsa — undan ham pastgacha)
SCHEMA_TTL = 300.0
META_TTL = 60.0
EPOCH = date(1899, 12, 30)
SERIAL_MIN, SERIAL_MAX = 35000, 70000

# Boshqariladigan varaqlar (yil qo'shimchasi bilan ham: «Приход 2026»)
SUMMARY_BASE = "Баланс магазинов"
LEDGER_BASE = "Долги магазинам"
MANAGED_BASES = (SUMMARY_BASE, LEDGER_BASE, "Приход", "Расход", "Справочник", "Прочие расходы",
                 "Остатки и Расходы")
GUARDED_BASES = (SUMMARY_BASE, LEDGER_BASE)          # post-write read-back (sana kataklari)

_YEAR = re.compile(r"\s+\d{4}$")
_MONEY_EXACT = {"сумма", "оплачено", "баланс по магазину", "сумма покупки", "сумма расхода", "сумма прихода",
                "цена за ед.", "цена за ед", "покупка", "оплата"}
_TEXT_PREFIX = ("магазин", "статус", "наименование", "ед. изм", "ед.изм", "категория", "мастер", "ответствен",
                "примечание", "описание", "поставщик", "кто внес", "цикл", "товар", "заказ")
_NO_TEXT = {"статус"}                     # «Статус» — IF(...) formula ustuni: TEXT formati formulani matnga aylantiradi
_TEXT_NUM = re.compile(r"^\s*-?[\d\s .,]*\d\s*(?:uzs|so'?m|сум|сўм)?\s*$", re.I)
_SUFFIX = re.compile(r"\s*(?:uzs|so'?m|сум|сўм)\.?\s*$", re.I)


def _hnorm(h: Any) -> str:
    return " ".join(str(h or "").split()).casefold().replace("ё", "е")


def base_title(title: str) -> str:
    """«Приход 2026» -> «Приход»."""
    return _YEAR.sub("", str(title or "").strip())


def is_managed(title: str) -> bool:
    return base_title(title) in MANAGED_BASES


def is_guarded(title: str) -> bool:
    return base_title(title) in GUARDED_BASES


def classify_header(h: Any) -> Optional[str]:
    """Sarlavha -> DATE / MONEY / QTY / TEXT (yoki None — ustun formatiga tegilmaydi)."""
    low = _hnorm(h)
    if not low:
        return None
    if low.startswith(("дата", "sana", "срок")) or "последняя операция" in low or "последнего закрытия" in low:
        return DATE
    if ("(сум)" in low or "uzs" in low or low in _MONEY_EXACT or low.startswith(("сумма", "цена", "стоимость",
                                                                                   "средняя цена"))):
        return MONEY
    if (low.startswith(("количество", "кол-во", "мин. ", "мин ")) or "(шт)" in low or "(кол-во)" in low
            or "остат" in low):
        return QTY
    if low == "тип" or low.startswith("тип ") or low.startswith(_TEXT_PREFIX):
        return TEXT
    try:
        from app.services.sheet_format import is_money_header
        if is_money_header(h):
            return MONEY
    except Exception:                                    # pragma: no cover
        pass
    return None


def _serial_date(v: Any) -> Optional[date]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return EPOCH + timedelta(days=int(f)) if SERIAL_MIN <= f <= SERIAL_MAX else None


def serial_to_iso(v: Any) -> str:
    """46372 -> «2026-12-16» (date(1899,12,30) + timedelta(days=int(serial)))."""
    d = _serial_date(v)
    return d.strftime("%Y-%m-%d") if d else ""


def cell_to_iso(v: Any) -> str:
    """Sana ustuni katagi -> ISO («» — sana emas). 46372, «46,372 uzs», «16.12.2026», «2026-12-16»."""
    from app.services.sheet_dates import to_iso
    if isinstance(v, bool) or v in (None, ""):
        return ""
    if isinstance(v, (int, float)):
        return serial_to_iso(v)
    return to_iso(v)


def shows_broken_date(formatted: Any) -> bool:
    """Ekranda sana emas: «46,372 uzs», «46372», «46 372» (sana ustunida)."""
    s = str(formatted or "").strip()
    if not s:
        return False
    if re.search(r"uzs|сум|so'?m", s, re.I):
        return True
    return bool(re.fullmatch(r"-?[\d\s ,]+(?:\.\d+)?", s)) and _serial_date(re.sub(r"[\s ,]", "", s)) is not None


def money_text_to_number(v: Any) -> Optional[float]:
    if not isinstance(v, str) or not v.strip() or v.lstrip().startswith("=") or not _TEXT_NUM.match(v):
        return None
    from app.services.sheet_format import _to_number
    return _to_number(v)


def col_letter(col: int) -> str:
    """0 dan: 0 -> A, 26 -> AA."""
    out, n = "", col + 1
    while n:
        n, rem = divmod(n - 1, 26)
        out = chr(65 + rem) + out
    return out


def a1(row: int, col: int) -> str:
    """0 dan boshlangan (qator, ustun) -> «E3»."""
    return f"{col_letter(col)}{row + 1}"


def q(title: str) -> str:
    return "'" + str(title).replace("'", "''") + "'"


def _required_headers() -> Dict[str, Tuple[Tuple[str, ...], bool]]:
    """Majburiy ustunlar: {asosiy nom: (sarlavhalar, joyi qat'iymi)}. Qat'iy — formulalar ustun harfiga bog'liq."""
    out: Dict[str, Tuple[Tuple[str, ...], bool]] = {}
    try:
        from app.services.supplier_debts import LEDGER_HEADERS, SUMMARY_HEADERS
        out[LEDGER_BASE] = (tuple(LEDGER_HEADERS), True)
        out[SUMMARY_BASE] = (tuple(SUMMARY_HEADERS), True)
    except Exception:                                    # pragma: no cover
        pass
    try:
        from app.services.other_expenses import HEADERS as OTHER_HEADERS
        out["Прочие расходы"] = (tuple(OTHER_HEADERS), False)
    except Exception:                                    # pragma: no cover
        pass
    return out


@dataclass
class TabSchema:
    title: str
    sheet_id: int
    header_row: int                                       # 0 dan
    headers: List[str]
    kinds: Dict[int, str]
    formula_cols: Set[int]
    last_row: int                                         # 1 dan: oxirgi to'ldirilgan qator (sarlavha bo'lsa ham)
    row_count: int
    col_count: int
    tables: List[Dict[str, Any]] = field(default_factory=list)
    loaded: float = field(default_factory=time.monotonic)
    frac: Set[Tuple[int, int]] = field(default_factory=set)   # (qator 0 dan, ustun) — kasr miqdorli QTY kataklar

    def cols(self, kind: str) -> List[int]:
        return sorted(c for c, k in self.kinds.items() if k == kind)

    def col(self, header: str) -> Optional[int]:
        want = _hnorm(header)
        return next((i for i, h in enumerate(self.headers) if _hnorm(h) == want), None)

    @property
    def width(self) -> int:
        return max([0] + [i + 1 for i, h in enumerate(self.headers) if str(h).strip()])


def detect_header_row(values: Sequence[Sequence[Any]], limit: int = 8) -> int:
    best, score = 0, 0
    for i, row in enumerate(values[:limit]):
        n = sum(1 for h in row if classify_header(h))
        if n > score:
            best, score = i, n
    return best


def build_schema(title: str, sheet_id: int, values: Sequence[Sequence[Any]], row_count: int = 0, col_count: int = 0,
                 tables: Optional[List[Dict[str, Any]]] = None) -> TabSchema:
    """`values` — FORMULA render (formulalar «=...» ko'rinishida)."""
    hdr = detect_header_row(values) if values else 0
    headers = [str(h) for h in (values[hdr] if len(values) > hdr else [])]
    formula_cols: Set[int] = set()
    for row in values[hdr + 1:]:
        for c, v in enumerate(row):
            if isinstance(v, str) and v.startswith("="):
                formula_cols.add(c)
    kinds: Dict[int, str] = {}
    for c, h in enumerate(headers):
        k = classify_header(h)
        if k is None:
            continue
        if k == TEXT and (c in formula_cols or _hnorm(h) in _NO_TEXT):
            continue                                      # TEXT formati formulani matnga aylantirib qo'yadi
        kinds[c] = k
    last = max([0] + [i + 1 for i, r in enumerate(values) if any(str(x).strip() for x in r)])
    s = TabSchema(title, sheet_id, hdr, headers, kinds, formula_cols, last, int(row_count or 0),
                  int(col_count or 0), list(tables or []))
    s.frac = fraction_cells(s, values)
    return s


def fraction_cells(s: TabSchema, values: Sequence[Sequence[Any]], start: int = 0) -> Set[Tuple[int, int]]:
    """QTY ustunlaridagi kasr qiymatli kataklar. `values` — UNFORMATTED (yoki FORMULA: formula kataklar o'tadi);
    `start` — values[0] qaysi qatorga (0 dan) to'g'ri keladi."""
    out: Set[Tuple[int, int]] = set()
    cols = s.cols(QTY)
    for i, row in enumerate(values):
        r = start + i
        if r <= s.header_row:
            continue
        for c in cols:
            if c < len(row) and is_fraction(row[c]):
                out.add((r, c))
    return out


def _repeat(sheet_id: int, r0: int, r1: int, c0: int, c1: int, kind: str) -> Dict[str, Any]:
    return {"repeatCell": {
        "range": {"sheetId": sheet_id, "startRowIndex": r0, "endRowIndex": r1, "startColumnIndex": c0,
                  "endColumnIndex": c1},
        "cell": {"userEnteredFormat": {"numberFormat": dict(FORMATS[kind])}},
        "fields": "userEnteredFormat.numberFormat"}}


def format_requests(s: TabSchema) -> List[Dict[str, Any]]:
    """Har bir turdagi ketma-ket ustunlar bitta `repeatCell` bilan (sarlavhadan keyingi qatordan)."""
    r0 = s.header_row + 1
    r1 = max(FORMAT_ROWS, s.last_row + 200)
    if s.row_count:
        r1 = min(r1, s.row_count)
    if r1 <= r0:
        return []
    out: List[Dict[str, Any]] = []
    cols = sorted(s.kinds)
    i = 0
    while i < len(cols):
        j = i
        while j + 1 < len(cols) and cols[j + 1] == cols[j] + 1 and s.kinds[cols[j + 1]] == s.kinds[cols[i]]:
            j += 1
        out.append(_repeat(s.sheet_id, r0, r1, cols[i], cols[j] + 1, s.kinds[cols[i]]))
        i = j + 1
    # 📦 kasr miqdorlar (1.5): ustun formatidan KEYIN, faqat shu kataklar (ketma-ket qatorlar bitta so'rovda)
    qty_cols = set(s.cols(QTY))
    by_col: Dict[int, List[int]] = {}
    for r, c in s.frac:
        if c in qty_cols and r0 <= r < r1:
            by_col.setdefault(c, []).append(r)
    for c in sorted(by_col):
        rows = sorted(by_col[c])
        a = b = rows[0]
        for r in rows[1:] + [None]:
            if r is not None and r == b + 1:
                b = r
                continue
            out.append(_repeat(s.sheet_id, a, b + 1, c, c + 1, QTY_FRAC))
            if r is not None:
                a = b = r
    return out


def table_requests(s: TabSchema, last_row: Optional[int] = None) -> List[Dict[str, Any]]:
    """Table (sarlavhasi shu varaq sarlavha qatorida) — oxirgi ma'lumot qatori va barcha sarlavhalarni qamraydi.
    Hech qachon kichraytirilmaydi."""
    out: List[Dict[str, Any]] = []
    last = max(s.last_row, int(last_row or 0))
    for tb in s.tables:
        rng = dict(tb.get("range") or {})
        if not tb.get("tableId") or rng.get("startRowIndex", 0) != s.header_row:
            continue
        old = dict(rng, sheetId=s.sheet_id)
        new = dict(old)
        new["endRowIndex"] = max(int(rng.get("endRowIndex", 0) or 0), last)
        new["endColumnIndex"] = max(int(rng.get("endColumnIndex", 0) or 0), s.width)
        if s.row_count:
            new["endRowIndex"] = min(new["endRowIndex"], s.row_count)
        if new != old:
            out.append({"updateTable": {"table": {"tableId": tb["tableId"], "range": new}, "fields": "range"}})
            tb["range"] = {k: v for k, v in new.items()}
    return out


# =====================================================================================================
# ✍️ Write tracking (Worksheet / Spreadsheet proxies)
# =====================================================================================================
_WS_WRITES = ("update", "batch_update", "append_row", "append_rows", "insert_row", "insert_rows", "update_cell",
              "update_cells", "update_acell", "clear", "batch_clear", "delete_rows", "delete_row", "format",
              "batch_format", "insert_cols", "delete_columns", "add_rows", "add_cols")
_SS_VALUE_WRITES = ("values_update", "values_append", "values_batch_update", "values_clear", "values_batch_clear")
_CELL_REQUESTS = ("copyPaste", "cutPaste", "insertDimension", "deleteDimension", "appendCells", "updateCells",
                  "pasteData", "insertRange", "deleteRange", "moveDimension", "autoFill", "sortRange",
                  "findReplace", "appendDimension")
_SHIFTS = ("insertDimension", "deleteDimension", "moveDimension", "insertRange", "deleteRange", "sortRange",
           "cutPaste")
_A1 = re.compile(r"^(?:(?P<t>'(?:[^']|'')+'|[^!]+)!)?\$?(?P<c1>[A-Z]*)\$?(?P<r1>\d*)(?::\$?(?P<c2>[A-Z]*)\$?(?P<r2>\d*))?$")


def _parse_range(rng: str) -> Tuple[Optional[str], Optional[int], Optional[int]]:
    """«'Баланс магазинов'!E3:G5» -> («Баланс магазинов», 3, 5). Qatorlar noma'lum bo'lsa — None."""
    m = _A1.match(str(rng or "").strip())
    if not m:
        return None, None, None
    t = m["t"]
    if t and t.startswith("'"):
        t = t[1:-1].replace("''", "'")
    r1 = int(m["r1"]) if m["r1"] else None
    r2 = int(m["r2"]) if m["r2"] else r1
    return t, r1, r2


class WriteTracker:
    """Qaysi varaqlarga (va qaysi qatorlarga) yozilgani. `rows=None` — noma'lum / tuzilma o'zgardi (qayta o'qiladi)."""

    def __init__(self) -> None:
        self._mx = threading.Lock()
        self._titles: Dict[str, Optional[Set[int]]] = {}
        self._sheet_ids: Dict[int, Optional[Set[int]]] = {}
        self._suspended = 0

    @property
    def suspended(self) -> bool:
        return self._suspended > 0

    @contextlib.contextmanager
    def suspend(self):
        with self._mx:
            self._suspended += 1
        try:
            yield
        finally:
            with self._mx:
                self._suspended -= 1

    @staticmethod
    def _merge(store: Dict[Any, Optional[Set[int]]], key: Any, rows: Optional[Iterable[int]]) -> None:
        if key in store and store[key] is None:
            return
        if rows is None:
            store[key] = None
            return
        store.setdefault(key, set()).update(int(r) for r in rows if r)

    def mark(self, title: Optional[str], rows: Optional[Iterable[int]] = None) -> None:
        if not title or self.suspended:
            return
        with self._mx:
            self._merge(self._titles, str(title), rows)

    def mark_sheet(self, sheet_id: Any, rows: Optional[Iterable[int]] = None) -> None:
        if sheet_id is None or self.suspended:
            return
        with self._mx:
            self._merge(self._sheet_ids, int(sheet_id), rows)

    def pending(self) -> bool:
        return bool(self._titles or self._sheet_ids)

    def take(self) -> Tuple[Dict[str, Optional[Set[int]]], Dict[int, Optional[Set[int]]]]:
        with self._mx:
            t, s = self._titles, self._sheet_ids
            self._titles, self._sheet_ids = {}, {}
        return t, s


def _rows_of_values(rng: Optional[str], values: Any) -> Optional[Set[int]]:
    _t, r1, r2 = _parse_range(rng or "")
    if r1 is None:
        return None
    n = len(values) if isinstance(values, (list, tuple)) else 1
    return set(range(r1, max(r2 or r1, r1 + max(n, 1) - 1) + 1))


def _ws_write_rows(name: str, args: tuple, kwargs: dict) -> Optional[Set[int]]:
    """Worksheet yozuvi -> 1 dan qator raqamlari (aniqlab bo'lmasa — None)."""
    try:
        if name == "update":
            rng = kwargs.get("range_name")
            vals = kwargs.get("values")
            for a in args:
                if isinstance(a, str) and rng is None:
                    rng = a
                elif isinstance(a, (list, tuple)) and vals is None:
                    vals = a
            if rng is None:
                return set(range(1, len(vals or []) + 1)) if vals else None
            return _rows_of_values(rng, vals)
        if name == "batch_update":
            data = args[0] if args else kwargs.get("data", [])
            out: Set[int] = set()
            for d in data or []:
                rows = _rows_of_values(d.get("range"), d.get("values"))
                if rows is None:
                    return None
                out |= rows
            return out
        if name in ("update_cell",):
            return {int(args[0])} if args else None
        if name == "update_acell":
            return _rows_of_values(args[0] if args else kwargs.get("label"), [[0]])
    except Exception:
        return None
    return None


def _request_rows(req: Dict[str, Any]) -> Tuple[List[int], Optional[Set[int]]]:
    """batch_update so'rovi -> (sheetId lar, qatorlar yoki None)."""
    kind = next(iter(req), "")
    body = req.get(kind) or {}
    ids: List[int] = []
    rows: Optional[Set[int]] = set()

    def walk(x: Any) -> None:
        nonlocal rows
        if isinstance(x, dict):
            if "sheetId" in x:
                ids.append(x["sheetId"])
                if rows is not None:
                    if "endRowIndex" in x:
                        rows.update(range(int(x.get("startRowIndex", 0)) + 1, int(x["endRowIndex"]) + 1))
                    elif kind not in ("appendDimension", "updateCells"):
                        rows = None
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    walk(body)
    if kind in _SHIFTS or kind in ("appendCells", "appendDimension"):
        rows = None
    return ids, rows


def _affects_format(req: Dict[str, Any]) -> bool:
    kind = next(iter(req), "")
    if kind in _CELL_REQUESTS:
        return True
    if kind == "repeatCell":
        f = str((req.get(kind) or {}).get("fields", ""))
        return f in ("*", "userEnteredFormat") or "numberFormat" in f
    return False


class TrackedWorksheet:
    """gspread Worksheet o'rami: har bir yozuv `WriteTracker` ga belgilanadi (qolgani — o'zgarishsiz)."""

    __slots__ = ("_ws", "_tracker")

    def __init__(self, ws: Any, tracker: WriteTracker) -> None:
        object.__setattr__(self, "_ws", ws)
        object.__setattr__(self, "_tracker", tracker)

    @property
    def unwrapped(self) -> Any:
        return self._ws

    def __getattr__(self, name: str) -> Any:
        attr = getattr(self._ws, name)
        if name not in _WS_WRITES or not callable(attr):
            return attr
        tracker, ws = self._tracker, self._ws

        def write(*args: Any, **kwargs: Any) -> Any:
            res = attr(*args, **kwargs)
            rows = _ws_write_rows(name, args, kwargs)
            tracker.mark(getattr(ws, "title", None), rows)
            return res
        return write

    def __setattr__(self, name: str, value: Any) -> None:
        setattr(self._ws, name, value)

    def __eq__(self, other: Any) -> bool:
        other = other._ws if isinstance(other, TrackedWorksheet) else other
        return self._ws == other

    def __hash__(self) -> int:
        return hash(self._ws)

    def __repr__(self) -> str:
        return f"Tracked({self._ws!r})"


def _wrap_ws(obj: Any, tracker: WriteTracker) -> Any:
    if obj is None or isinstance(obj, TrackedWorksheet) or not hasattr(obj, "title") or not hasattr(obj, "id"):
        return obj
    return TrackedWorksheet(obj, tracker)


class CachedSpreadsheet:
    """gspread `Spreadsheet.worksheet(title)` har chaqiruvda metadata so'raydi (~0.4 s). Bu o'ram Worksheet
    obyektini eslab qoladi; tuzilmani o'zgartiradigan amallardan keyin kesh tozalanadi. Barcha yozuvlar
    `tracker` ga belgilanadi (🛡 schema engine shu asosida formatlaydi va tekshiradi)."""

    def __init__(self, spreadsheet: Any, tracker: Optional[WriteTracker] = None) -> None:
        self._ss = spreadsheet
        self._cache: Dict[str, Tuple[float, Any]] = {}
        self.tracker = tracker or WriteTracker()

    @property
    def raw(self) -> Any:
        return self._ss

    def worksheet(self, title: str) -> Any:
        hit = self._cache.get(title)
        if hit is not None and time.monotonic() - hit[0] < WORKSHEET_TTL:
            return hit[1]
        ws = _wrap_ws(self._ss.worksheet(title), self.tracker)
        self._cache[title] = (time.monotonic(), ws)
        return ws

    def forget(self) -> None:
        self._cache.clear()

    def _mark_requests(self, body: Any) -> None:
        for req in (body or {}).get("requests", []) if isinstance(body, dict) else []:
            if not isinstance(req, dict) or not _affects_format(req):
                continue
            ids, rows = _request_rows(req)
            for sid in ids:
                self.tracker.mark_sheet(sid, rows)

    def _mark_values(self, name: str, args: tuple, kwargs: dict) -> None:
        if name == "values_batch_update":
            body = args[0] if args else kwargs.get("body") or {}
            for d in body.get("data", []):
                t, _r1, _r2 = _parse_range(d.get("range", ""))
                self.tracker.mark(t, _rows_of_values(d.get("range"), d.get("values")))
        elif name == "values_batch_clear":
            body = args[0] if args else kwargs.get("body") or {}
            for rng in body.get("ranges", []):
                t, _r1, _r2 = _parse_range(rng)
                self.tracker.mark(t, None)
        else:
            rng = args[0] if args else kwargs.get("range")
            t, _r1, _r2 = _parse_range(rng or "")
            body = kwargs.get("body") or (args[2] if len(args) > 2 else {})
            vals = body.get("values") if isinstance(body, dict) else None
            self.tracker.mark(t, None if name == "values_append" else _rows_of_values(rng, vals))

    def __getattr__(self, name: str) -> Any:
        attr = getattr(self._ss, name)
        if not callable(attr):
            return attr
        if name in ("add_worksheet", "duplicate_sheet", "get_worksheet", "get_worksheet_by_id", "worksheets"):
            def wrapped(*args: Any, **kwargs: Any) -> Any:
                try:
                    res = attr(*args, **kwargs)
                finally:
                    if name in _STRUCTURAL:
                        self._cache.clear()
                if isinstance(res, list):
                    return [_wrap_ws(w, self.tracker) for w in res]
                return _wrap_ws(res, self.tracker)
            return wrapped
        if name in _SS_VALUE_WRITES:
            def values(*args: Any, **kwargs: Any) -> Any:
                res = attr(*args, **kwargs)
                self._mark_values(name, args, kwargs)
                return res
            return values
        if name not in _STRUCTURAL:
            return attr

        def structural(*args: Any, **kwargs: Any) -> Any:
            try:
                res = attr(*args, **kwargs)
            finally:
                self._cache.clear()
            if name == "batch_update":
                self._mark_requests(args[0] if args else kwargs.get("body"))
            return res
        return structural


# =====================================================================================================
# 🛡 Schema engine
# =====================================================================================================
def _batch_get(ss: Any, ranges: List[str], render: str) -> List[List[List[Any]]]:
    if not ranges:
        return []
    out: List[List[List[Any]]] = []
    for i in range(0, len(ranges), 50):
        part = ranges[i:i + 50]
        res = ss.values_batch_get(part, params={"valueRenderOption": render})
        vrs = (res or {}).get("valueRanges", [])
        out += [list(vr.get("values", []) or []) for vr in vrs]
        out += [[] for _ in range(len(part) - len(vrs))]
    return out


class SheetSchemaEngine:
    """Sarlavha bo'yicha ustun sxemasi + format / jadval / sana tekshiruvi. Barcha usullar SINXRON (gspread),
    `SheetsClient` qulfi ostida chaqiriladi."""

    def __init__(self, spreadsheet: Any) -> None:
        self.ss = spreadsheet
        self._schemas: Dict[str, TabSchema] = {}
        self._meta: Tuple[float, Dict[str, Dict[str, Any]]] = (0.0, {})
        self.stats = {"enforced": 0, "healed": 0, "tables": 0}
        self.startup_report: Optional[Dict[str, Any]] = None      # repair_all_sheets_data_integrity natijasi
        self._rejected: Set[str] = set()                           # API rad etgan so'rovlar (takrorlanmaydi)

    # ---------- metadata ----------
    @property
    def tracker(self) -> Optional[WriteTracker]:
        return getattr(self.ss, "tracker", None)

    def _quiet(self):
        t = self.tracker
        return t.suspend() if t is not None else contextlib.nullcontext()

    def metadata(self, force: bool = False) -> Dict[str, Dict[str, Any]]:
        ts, meta = self._meta
        if meta and not force and time.monotonic() - ts < META_TTL:
            return meta
        fields = ("sheets(properties(sheetId,title,gridProperties(rowCount,columnCount)),"
                  "tables(tableId,name,range))")
        try:
            raw = self.ss.fetch_sheet_metadata(params={"fields": fields})
        except TypeError:
            raw = self.ss.fetch_sheet_metadata()
        meta = {}
        for sh in (raw or {}).get("sheets", []):
            p = sh.get("properties", {})
            g = p.get("gridProperties", {}) or {}
            meta[p.get("title", "")] = {"sheetId": p.get("sheetId"), "rowCount": g.get("rowCount", 0),
                                        "colCount": g.get("columnCount", 0), "tables": sh.get("tables", []) or []}
        self._meta = (time.monotonic(), meta)
        return meta

    def managed_titles(self) -> List[str]:
        return [t for t in self.metadata(force=True) if is_managed(t)]

    def forget(self, title: Optional[str] = None) -> None:
        if title is None:
            self._schemas.clear()
            self._meta = (0.0, {})
        else:
            self._schemas.pop(title, None)

    # ---------- schema ----------
    def load(self, titles: Sequence[str], values: Optional[Dict[str, List[List[Any]]]] = None) -> Dict[str, TabSchema]:
        titles = [t for t in dict.fromkeys(titles) if t]
        if not titles:
            return {}
        meta = self.metadata(force=any(t not in self._meta[1] for t in titles))
        titles = [t for t in titles if t in meta]
        if values is None:
            got = _batch_get(self.ss, [q(t) for t in titles], "FORMULA")
            values = dict(zip(titles, got))
        out = {}
        for t in titles:
            m = meta[t]
            s = build_schema(t, m["sheetId"], values.get(t, []), m["rowCount"], m["colCount"],
                             [dict(tb) for tb in m["tables"]])
            self._schemas[t] = s
            out[t] = s
        # formula QTY ustunlari (masalan «Остаток»): kasr natijalar faqat UNFORMATTED render da ko'rinadi
        need = [t for t, s in out.items() if set(s.cols(QTY)) & s.formula_cols]
        if need:
            try:
                for t, vals in zip(need, _batch_get(self.ss, [q(t) for t in need], "UNFORMATTED_VALUE")):
                    out[t].frac = fraction_cells(out[t], vals)
            except Exception:
                logger.debug("QTY kasr kataklarini o'qib bo'lmadi", exc_info=True)
        return out

    def refresh_fractions(self, s: TabSchema, rows: Iterable[int]) -> None:
        """Yozilgan qatorlar (1 dan): QTY kataklar qayta o'qiladi — yangi kasr qiymat «2» bo'lib ko'rinmasin."""
        cols = s.cols(QTY)
        rows = sorted(r for r in rows if r > s.header_row + 1)
        if not cols or not rows:
            return
        r0, r1 = rows[0], rows[-1]
        if r1 - r0 > 2000:
            return
        ranges = [f"{q(s.title)}!{col_letter(c)}{r0}:{col_letter(c)}{r1}" for c in cols]
        got = _batch_get(self.ss, ranges, "UNFORMATTED_VALUE")
        s.frac = {(r, c) for r, c in s.frac if not (r0 - 1 <= r <= r1 - 1 and c in cols)}
        for c, vals in zip(cols, got):
            for k, row in enumerate(vals):
                if row and is_fraction(row[0]):
                    s.frac.add((r0 - 1 + k, c))

    def schema(self, title: str, force: bool = False) -> Optional[TabSchema]:
        s = self._schemas.get(title)
        if s is None or force or time.monotonic() - s.loaded > SCHEMA_TTL:
            s = self.load([title]).get(title)
        return s

    # ---------- required columns ----------
    def header_fixes(self, s: TabSchema) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[str]]:
        """(qiymat yozuvlari, grid so'rovlari, ogohlantirishlar) — yetishmayotgan majburiy ustunlar."""
        spec = _required_headers().get(base_title(s.title))
        if not spec:
            return [], [], []
        need, fixed = spec
        head = list(s.headers)
        writes: List[Dict[str, Any]] = []
        warns: List[str] = []
        have = {_hnorm(h) for h in head if str(h).strip()}
        targets: List[Tuple[int, str]] = []
        if fixed:
            for i, h in enumerate(need):
                cur = head[i] if i < len(head) else ""
                if not str(cur).strip():
                    targets.append((i, h))
                elif _hnorm(cur) != _hnorm(h):
                    warns.append(f"{s.title}: {col_letter(i)} = «{cur}», kutilgan «{h}» (ustun siljishi)")
        else:
            nxt = s.width
            for h in need:
                if _hnorm(h) not in have:
                    targets.append((nxt, h))
                    nxt += 1
        for i, h in targets:
            writes.append({"range": f"{q(s.title)}!{a1(s.header_row, i)}", "values": [[h]]})
            while len(head) <= i:
                head.append("")
            head[i] = h
        grid: List[Dict[str, Any]] = []
        width = max([0] + [i + 1 for i, h in enumerate(head) if str(h).strip()])
        if s.col_count and width > s.col_count:
            grid.append({"appendDimension": {"sheetId": s.sheet_id, "dimension": "COLUMNS",
                                             "length": width - s.col_count}})
            s.col_count = width
        if targets:
            s.headers = head
            for c, h in enumerate(head):
                k = classify_header(h)
                if k and not (k == TEXT and (c in s.formula_cols or _hnorm(h) in _NO_TEXT)):
                    s.kinds[c] = k
        return writes, grid, warns

    # ---------- enforcement ----------
    def _send(self, requests: List[Dict[str, Any]], writes: Optional[List[Dict[str, Any]]] = None,
              input_option: str = "USER_ENTERED") -> None:
        with self._quiet():
            if writes:
                for i in range(0, len(writes), 500):
                    self.ss.values_batch_update({"valueInputOption": input_option, "data": writes[i:i + 500]})
            requests = [r for r in requests if self._sig(r) not in self._rejected]
            for i in range(0, len(requests), 100):
                part = requests[i:i + 100]
                try:
                    self.ss.batch_update({"requests": part})
                except Exception:
                    if len(part) == 1:
                        self._reject(part[0])
                        continue
                    # batch atomik: bitta rad etilgan so'rov qolganlarini to'xtatmasin
                    for r in part:
                        try:
                            self.ss.batch_update({"requests": [r]})
                        except Exception:
                            self._reject(r)

    @staticmethod
    def _sig(req: Dict[str, Any]) -> str:
        import json
        return json.dumps(req, sort_keys=True, ensure_ascii=False)

    def _reject(self, req: Dict[str, Any]) -> None:
        self._rejected.add(self._sig(req))
        logger.warning("🛡 Google Sheets so'rovni rad etdi (keyin qayta yuborilmaydi): %s", self._sig(req)[:300],
                       exc_info=True)

    def enforce(self, titles: Optional[Sequence[str]] = None, last_rows: Optional[Dict[str, int]] = None,
                schemas: Optional[Dict[str, TabSchema]] = None) -> Dict[str, Any]:
        """Barcha (yoki berilgan) boshqariladigan varaqlar: majburiy ustunlar, numberFormat, Table chegarasi."""
        titles = list(titles) if titles is not None else self.managed_titles()
        schemas = dict(schemas or {})
        missing = [t for t in titles if t not in schemas]
        if missing:
            schemas.update(self.load(missing))
        reqs: List[Dict[str, Any]] = []
        grid: List[Dict[str, Any]] = []
        heads: List[Dict[str, Any]] = []
        warns: List[str] = []
        for t in titles:
            s = schemas.get(t)
            if s is None:
                continue
            w, g, wn = self.header_fixes(s)
            heads += w
            grid += g
            warns += wn
            tr = table_requests(s, (last_rows or {}).get(t))
            self.stats["tables"] += len(tr)
            reqs += format_requests(s) + tr
        for w in warns:
            logger.warning("🛡 %s", w)
        if grid:
            self._send(grid)                              # avval ustunlar (grid) — keyin sarlavhalar
        if heads:
            self._send([], heads, "RAW")
        self._send(reqs)
        reqs = grid + reqs
        self.stats["enforced"] += 1
        return {"tabs": len([t for t in titles if t in schemas]), "requests": len(reqs), "headers": len(heads),
                "warnings": warns}

    def after_write(self, titles: Dict[str, Optional[Set[int]]], sheet_ids: Dict[int, Optional[Set[int]]]) -> Dict[str, Any]:
        """Har bir yozuvdan keyin (SheetsClient._locked): format + Table + 🛡 sana tekshiruvi."""
        marks: Dict[str, Optional[Set[int]]] = {}

        def merge(t: str, rows: Optional[Set[int]]) -> None:
            if t in marks and marks[t] is None:
                return
            marks[t] = None if rows is None else (marks.get(t) or set()) | set(rows)
        for t, rows in titles.items():
            if is_managed(t):
                merge(t, rows)
        if sheet_ids:
            meta = self.metadata()
            by_id = {m["sheetId"]: t for t, m in meta.items()}
            if any(sid not in by_id for sid in sheet_ids):
                by_id = {m["sheetId"]: t for t, m in self.metadata(force=True).items()}
            for sid, rows in sheet_ids.items():
                t = by_id.get(sid)
                if t and is_managed(t):
                    merge(t, rows)
        if not marks:
            return {}
        stale = []
        for t, rows in marks.items():
            s = self._schemas.get(t)
            if (s is None or rows is None or time.monotonic() - s.loaded > SCHEMA_TTL
                    or any(r <= s.header_row + 1 for r in rows)):
                stale.append(t)
        if stale:
            self.load(stale)
        last_rows: Dict[str, int] = {}
        for t, rows in marks.items():
            s = self._schemas.get(t)
            if s is not None and rows:
                s.last_row = max(s.last_row, max(rows))
                last_rows[t] = s.last_row
                if t not in stale and s.cols(QTY):
                    try:
                        with self._quiet():
                            self.refresh_fractions(s, rows)
                    except Exception:
                        logger.debug("QTY kasr kataklarini yangilab bo'lmadi", exc_info=True)
        res = self.enforce(list(marks), last_rows, {t: self._schemas[t] for t in marks if t in self._schemas})
        healed = 0
        for t, rows in marks.items():
            if is_guarded(t):
                healed += self.verify_dates(t, rows)["healed"]
        res["healed"] = healed
        return res

    # ---------- 🛡 post-write verification ----------
    def verify_dates(self, title: str, rows: Optional[Iterable[int]] = None) -> Dict[str, int]:
        """Sana kataklarini o'qib tekshiradi; «46,372 uzs» ko'rinsa — darhol tuzatadi (ISO + DATE format)."""
        s = self._schemas.get(title) or self.schema(title)
        out = {"checked": 0, "healed": 0, "unhealed": 0}
        if s is None:
            return out
        cols = s.cols(DATE)
        rows = sorted(r for r in (rows or []) if r > s.header_row + 1) if rows else []
        r0, r1 = (rows[0], rows[-1]) if rows else (s.header_row + 2, max(s.last_row, s.header_row + 2))
        if not cols or r1 < r0:
            return out
        ranges = [f"{q(title)}!{col_letter(c)}{r0}:{col_letter(c)}{r1}" for c in cols]
        shown = _batch_get(self.ss, ranges, "FORMATTED_VALUE")
        bad: List[Tuple[int, int]] = []
        for c, vals in zip(cols, shown):
            for k, row in enumerate(vals):
                v = row[0] if row else ""
                out["checked"] += 1
                if shows_broken_date(v):
                    bad.append((r0 + k, c))
        if not bad:
            return out
        raw = _batch_get(self.ss, [f"{q(title)}!{a1(r - 1, c)}" for r, c in bad], "FORMULA")
        writes, reqs = [], []
        for (r, c), vals in zip(bad, raw):
            v = vals[0][0] if vals and vals[0] else ""
            reqs.append(_repeat(s.sheet_id, r - 1, r, c, c + 1, DATE))
            if isinstance(v, str) and not v.startswith("="):
                iso = cell_to_iso(v)
                if iso:
                    writes.append({"range": f"{q(title)}!{a1(r - 1, c)}", "values": [[iso]]})
        self._send(reqs, writes)
        again = _batch_get(self.ss, [f"{q(title)}!{a1(r - 1, c)}" for r, c in bad], "FORMATTED_VALUE")
        for (r, c), vals in zip(bad, again):
            v = vals[0][0] if vals and vals[0] else ""
            if shows_broken_date(v):
                out["unhealed"] += 1
                logger.error("🛡 %s!%s hali ham «%s» — qo'lda tekshiring", title, a1(r - 1, c), v)
            else:
                out["healed"] += 1
        self.stats["healed"] += out["healed"]
        if out["healed"]:
            logger.warning("🛡 %s: %d ta sana katagi «uzs» ko'rinishidan tuzatildi", title, out["healed"])
        return out

    # ---------- 🛠 repair ----------
    def plan_repairs(self, s: TabSchema, formula_vals: Sequence[Sequence[Any]],
                     shown: Sequence[Sequence[Any]]) -> Tuple[List[Dict[str, Any]], Dict[str, int]]:
        writes: List[Dict[str, Any]] = []
        stats = {"dates": 0, "money": 0, "suspect": 0}
        dates, money = s.cols(DATE), s.cols(MONEY)
        for r in range(s.header_row + 1, len(formula_vals)):
            row = formula_vals[r]
            srow = shown[r] if r < len(shown) else []
            for c in dates:
                v = row[c] if c < len(row) else ""
                if v in ("", None) or isinstance(v, bool) or (isinstance(v, str) and v.startswith("=")):
                    continue
                sv = srow[c] if c < len(srow) else ""
                if isinstance(v, (int, float)):
                    if _serial_date(v) is None:
                        if v:
                            stats["suspect"] += 1
                            logger.warning("🛡 %s!%s: sana ustunida %r (ustun siljishi?)", s.title, a1(r, c), v)
                        continue
                    if not shows_broken_date(sv) and re.fullmatch(r"\d{1,2}\.\d{1,2}\.\d{4}", str(sv).strip()):
                        continue                          # haqiqiy sana va to'g'ri ko'rinadi
                iso = cell_to_iso(v)
                if iso:
                    writes.append({"range": f"{q(s.title)}!{a1(r, c)}", "values": [[iso]]})
                    stats["dates"] += 1
            for c in money:
                v = row[c] if c < len(row) else ""
                n = money_text_to_number(v)
                if n is not None:
                    writes.append({"range": f"{q(s.title)}!{a1(r, c)}", "values": [[n]]})
                    stats["money"] += 1
        return writes, stats

    def repair(self, titles: Optional[Sequence[str]] = None) -> Dict[str, Any]:
        titles = list(titles) if titles is not None else self.managed_titles()
        meta = self.metadata()
        titles = [t for t in titles if t in meta]
        if not titles:
            return {"tabs": 0, "dates": 0, "money": 0, "suspect": 0, "healed": 0}
        fvals = dict(zip(titles, _batch_get(self.ss, [q(t) for t in titles], "FORMULA")))
        svals = dict(zip(titles, _batch_get(self.ss, [q(t) for t in titles], "FORMATTED_VALUE")))
        schemas = self.load(titles, fvals)
        writes: List[Dict[str, Any]] = []
        total = {"tabs": len(titles), "dates": 0, "money": 0, "suspect": 0}
        for t in titles:
            w, st = self.plan_repairs(schemas[t], fvals.get(t, []), svals.get(t, []))
            writes += w
            for k in st:
                total[k] += st[k]
        if writes:
            self._send([], writes)
        res = self.enforce(titles, schemas=schemas)
        total["formats"] = res["requests"]
        total["headers"] = res["headers"]
        total["healed"] = sum(self.verify_dates(t)["healed"] for t in titles if is_guarded(t))
        return total


class LazySpreadsheet:
    """Birinchi murojaatda ochiladi (ishga tushishda Google javob bermagan bo'lsa)."""

    def __init__(self, opener: Callable[[], Any]) -> None:
        self._open, self._ss = opener, None

    def __getattr__(self, name: str) -> Any:
        if name.startswith("__"):
            raise AttributeError(name)
        if self._ss is None:
            self._ss = self._open()
        return getattr(self._ss, name)


# =====================================================================================================
# 🔌 Client
# =====================================================================================================
class SheetsClient:
    """Google Sheets bilan ishlaydi. gspread sinxron, shuning uchun barcha
    chaqiruvlar alohida oqimda, bitta qulf (lock) ostida bajariladi. Har bir yozuvdan keyin 🛡 schema engine."""

    guard_enabled = True

    def __init__(self, settings: Any) -> None:
        # ⏳ Google Sheets: daqiqasiga 60 o'qish chegarasi (429) — so'rov darajasida kutib qayta yuboriladi
        # (butun amal qayta bajarilmaydi, yozuvlar ikki marta tushmaydi)
        gc = gspread.service_account(filename=str(settings.credentials_file), http_client=BackOffClient)
        name = settings.spreadsheet_name
        try:
            book: Any = gc.open(name)
        except Exception:                                     # Google vaqtincha javob bermadi — bot SQLite bilan ishlayveradi
            logger.warning("Google Sheets ochilmadi, keyinroq qayta uriniladi", exc_info=True)
            book = LazySpreadsheet(lambda: gc.open(name))
        self._setup(book, settings.timezone, settings.worksheet_name)

    @classmethod
    def from_spreadsheet(cls, spreadsheet: Any, tz: Any = None, inventory_base: str = "Остатки и Расходы") -> "SheetsClient":
        """Tayyor Spreadsheet obyekti bilan (testlar / skriptlar)."""
        self = cls.__new__(cls)
        self._setup(spreadsheet, tz, inventory_base)
        return self

    def _setup(self, spreadsheet: Any, tz: Any, inventory_base: str) -> None:
        self._spreadsheet = CachedSpreadsheet(spreadsheet)
        self._tz = tz
        self._titles: Dict[str, Tuple[float, bool]] = {}
        self._inventory_base = inventory_base
        self._lock = threading.RLock()
        self.schema = SheetSchemaEngine(self._spreadsheet)
        self.mirror: Any = None                               # write_behind.Mirror — ⚡ SQLite-first rejimi

    @property
    def remote(self) -> Any:
        """Haqiqiy Google Sheets (fon sinxronizatsiyasi, migratsiyalar)."""
        return self._spreadsheet

    @property
    def remote_lock(self) -> Any:
        return self._lock

    @property
    def is_local(self) -> bool:
        return self.mirror is not None and self.mirror.active

    @property
    def spreadsheet(self):
        """Hozirgi amal ishlaydigan kitob: SQLite nusxasi (odatda) yoki Google Sheets (fon ishchisi / migratsiya)."""
        from app.services.write_behind import active_book, is_direct_context
        return active_book() or (self.mirror.book if self.is_local and not is_direct_context() else self._spreadsheet)

    def attach(self, db: Any) -> Any:
        """⚡ SQLite nusxasi va navbatni ulaydi (`mirror.start()` dan keyin barcha o'qish / yozish lokal)."""
        from app.services.write_behind import Mirror
        self.mirror = Mirror(self, db)
        return self.mirror

    def after_write(self) -> None:
        self._after_write()

    def locked(self, fn: Callable[..., Any], args: tuple, kwargs: dict) -> Any:
        return self._locked(fn, args, kwargs)

    def _after_write(self) -> None:
        tracker = self._spreadsheet.tracker
        if not tracker.pending():
            return
        titles, sheet_ids = tracker.take()
        if not self.guard_enabled:
            return
        try:
            self.schema.after_write(titles, sheet_ids)
        except Exception:
            self.schema.forget()
            logger.warning("🛡 Yozuvdan keyingi format / tekshiruv bajarilmadi", exc_info=True)

    def _locked(self, fn: Callable[..., Any], args: tuple, kwargs: dict) -> Any:
        with self._lock:
            try:
                result = fn(*args, **kwargs)
            except Exception:
                forget = getattr(self._spreadsheet, "forget", None)   # keshdagi varaq eskirgan bo'lishi mumkin
                if forget is not None:
                    forget()
                self._after_write()                                    # yarim yozilgan bo'lsa ham format to'g'ri
                raise
            self._after_write()
            return result

    async def run(self, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        if self.is_local:
            return await self.mirror.run(fn, args, kwargs)
        return await asyncio.to_thread(self._locked, fn, args, kwargs)

    # ---------- 📅 yil qo'shimchali varaqlar: «Приход 2026», «Расход 2026», ... ----------
    def _exists(self, title: str) -> bool:
        book = self.spreadsheet
        if book is not self._spreadsheet:                    # lokal nusxa: xotiradan
            return book.sheet(title) is not None
        hit = self._titles.get(title)
        if hit is not None and time.monotonic() - hit[0] < WORKSHEET_TTL:
            return hit[1]
        try:
            self._spreadsheet.worksheet(title)
            ok = True
        except gspread.exceptions.WorksheetNotFound:
            ok = False
        self._titles[title] = (time.monotonic(), ok)
        return ok

    def year_title(self, base: str, year: Optional[int] = None) -> str:
        """`{base} {year}` bor bo'lsa — o'sha; bo'lmasa eng yaqin oldingi yil varag'i (yangi yil varag'i hali
        yaratilmagan bo'lsa ham bot ishlayveradi); hech biri bo'lmasa — yilsiz eski nom (orqaga moslik)."""
        y = year or datetime.now(self._tz).year
        for yy in (y, y - 1, y - 2):
            title = f"{base} {yy}"
            if self._exists(title):
                return title
        return base

    def forget_titles(self) -> None:
        self._titles.clear()
        forget = getattr(self._spreadsheet, "forget", None)
        if forget is not None:
            forget()
        schema = getattr(self, "schema", None)
        if schema is not None:
            schema.forget()

    @contextlib.asynccontextmanager
    async def direct(self):
        """Tuzilma ishlari bloki (yangi yil): SQLite rejimida ham hammasi Google Sheets ning o'zida bajariladi."""
        if not self.is_local:
            yield
            return
        async with self.mirror.direct():
            yield

    async def get_records(self) -> list[dict[str, Any]]:
        title = self.year_title(self._inventory_base)
        return await self.run(lambda: self.spreadsheet.worksheet(title).get_all_records())


# =====================================================================================================
# 🚀 Startup entry points (main.py / web_server)
# =====================================================================================================
def _engine_of(sheets: Any) -> SheetSchemaEngine:
    eng = getattr(sheets, "schema", None)
    if isinstance(eng, SheetSchemaEngine):
        return eng
    eng = SheetSchemaEngine(getattr(sheets, "spreadsheet", sheets))
    try:
        sheets.schema = eng
    except Exception:
        pass
    return eng


def enforce_all_sheets_column_formats_sync(spreadsheet_or_sheets: Any,
                                           titles: Optional[Sequence[str]] = None) -> Dict[str, Any]:
    return _engine_of(spreadsheet_or_sheets).enforce(titles)


def repair_all_sheets_data_integrity_sync(spreadsheet_or_sheets: Any,
                                          titles: Optional[Sequence[str]] = None) -> Dict[str, Any]:
    return _engine_of(spreadsheet_or_sheets).repair(titles)


async def _run(sheets: Any, fn: Callable[..., Any], *args: Any) -> Any:
    runner = getattr(sheets, "run", None)
    if runner is None:
        return fn(*args)
    return await runner(fn, *args)


async def enforce_all_sheets_column_formats(sheets: Any, titles: Optional[Sequence[str]] = None) -> Dict[str, Any]:
    """Startup va qo'lda chaqirish: barcha boshqariladigan varaqlarning ustun formatlari (sarlavha bo'yicha)."""
    eng = _engine_of(sheets)
    try:
        res = await _run(sheets, eng.enforce, titles)
        logger.info("🛡 Ustun formatlari: %s", res)
        return res
    except Exception:
        logger.warning("🛡 Ustun formatlarini qo'llab bo'lmadi", exc_info=True)
        return {}


async def repair_all_sheets_data_integrity(sheets: Any, titles: Optional[Sequence[str]] = None) -> Dict[str, Any]:
    """Har ishga tushishda (shartsiz): «46,372 uzs» sanalar, matnli summalar -> to'g'ri qiymat + format."""
    eng = _engine_of(sheets)
    try:
        res = await _run(sheets, eng.repair, titles)
        eng.startup_report = res
        logger.info("🛠 Ma'lumot yaxlitligi: %s", res)
        return res
    except Exception:
        logger.warning("🛠 Ma'lumot yaxlitligini tiklab bo'lmadi", exc_info=True)
        return {}


async def startup_integrity(sheets: Any, force: bool = False) -> Dict[str, Any]:
    """main.py va web_server ishga tushishida: formatlar + tiklash. Shu jarayonda allaqachon bajarilgan bo'lsa
    (main.py dan keyin web_server) — takrorlanmaydi."""
    eng = _engine_of(sheets)
    if eng.startup_report is not None and not force:
        return eng.startup_report
    await enforce_all_sheets_column_formats(sheets)
    return await repair_all_sheets_data_integrity(sheets)
