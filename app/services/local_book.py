"""🗄 Google Sheets faylining lokal nusxasi (gspread bilan bir xil interfeys).

Barcha xizmatlar (ombor, qarz, davomat, do'kon, xarajat) o'zgarmagan kodi bilan shu nusxada o'qiydi va yozadi:
`worksheet(...).get_all_values()`, `batch_update({"requests": [...]})` va h.k. Formulalar — `formulas.Engine`.
Har bir yozuv `calls` ga ham tushadi: fon ishchisi aynan shu chaqiruvlarni Google Sheets ga yuboradi."""
from __future__ import annotations

import copy
import re
from datetime import date, timedelta
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from gspread.exceptions import WorksheetNotFound

from app.services.formulas import Engine, Err, Unsupported, col_index, moved, shifted

EPOCH = date(1899, 12, 30)
FORMAT_ONLY = {"repeatCell", "setDataValidation", "addProtectedRange", "updateDimensionProperties", "updateBorders",
               "autoResizeDimensions", "addConditionalFormatRule", "deleteConditionalFormatRule",
               "deleteProtectedRange", "updateProtectedRange"}
STRUCTURAL = {"insertDimension", "deleteDimension", "appendDimension", "addSheet", "duplicateSheet", "deleteSheet",
              "copyPaste"}
_RANGE = re.compile(r"\$?([A-Z]{0,3})\$?(\d*)(?::\$?([A-Z]{0,3})\$?(\d*))?$")
_NUM = re.compile(r"[-+]?\d+(\.\d+)?$")
_ISO = re.compile(r"(\d{4})-(\d{1,2})-(\d{1,2})$")


def bounds(rng: str) -> Tuple[int, Optional[int], int, Optional[int]]:
    """«A2:C5» -> (1, 5, 0, 3); ochiq tomoni — None."""
    m = _RANGE.match(str(rng).strip())
    if not m or not (m[1] or m[2]):
        raise Unsupported(f"range {rng}")
    r0 = int(m[2]) - 1 if m[2] else 0
    c0 = col_index(m[1]) if m[1] else 0
    if m[3] is None and m[4] is None:
        return r0, (r0 + 1 if m[2] else None), c0, (c0 + 1 if m[1] else None)
    return r0, (int(m[4]) if m[4] else None), c0, (col_index(m[3]) + 1 if m[3] else None)


def split_title(rng: str) -> Tuple[str, str]:
    if "!" in rng:
        k = rng.rindex("!")
        t, rest = rng[:k], rng[k + 1:]
    else:
        t, rest = rng, ""
    if t.startswith("'") and t.endswith("'"):
        t = t[1:-1].replace("''", "'")
    return t, rest


def quoted(title: str) -> str:
    return "'" + title.replace("'", "''") + "'"


def _mode(opt: Any) -> str:
    s = str(getattr(opt, "value", opt) or "").upper()
    return "FORMULA" if "FORMULA" in s and "UNF" not in s else "UNFORMATTED" if "UNFORMATTED" in s else "FORMATTED"


def entered(v: Any) -> Any:
    """USER_ENTERED: matn katakka qanday tushadi (sana — seriya raqami, «1500» — son)."""
    if not isinstance(v, str) or v.startswith("="):
        return v
    s = v.strip()
    m = _ISO.match(s)
    if m:
        try:
            return (date(int(m[1]), int(m[2]), int(m[3])) - EPOCH).days
        except ValueError:
            return v
    if _NUM.match(s):
        f = float(s)
        return int(f) if f.is_integer() else f
    return v


def _blank(v: Any) -> bool:
    return v is None or (isinstance(v, str) and not v.strip())


class Tab:
    """Bitta varaq. grid — kiritilgan qiymatlar (formula ham), seen — Google ko'rsatgan qiymat, shown — ko'rinishi."""

    def __init__(self, book: "LocalBook", sheet_id: int, title: str, rows: int = 1000, cols: int = 26,
                 hidden: bool = False, tables: Optional[List[Dict[str, Any]]] = None) -> None:
        self.book, self.id, self.title = book, int(sheet_id), title
        self.rows, self.cols, self.hidden = int(rows), int(cols), hidden
        self.tables = tables or []
        self.grid: List[List[Any]] = []
        self.seen: List[List[Any]] = []
        self.shown: List[List[Any]] = []

    def clone(self, book: "LocalBook") -> "Tab":
        t = Tab(book, self.id, self.title, self.rows, self.cols, self.hidden, copy.deepcopy(self.tables))
        t.grid, t.seen, t.shown = ([list(r) for r in g] for g in (self.grid, self.seen, self.shown))
        return t

    def dump(self) -> Dict[str, Any]:
        return {"id": self.id, "title": self.title, "rows": self.rows, "cols": self.cols, "hidden": self.hidden,
                "tables": self.tables, "grid": self.grid, "seen": self.seen, "shown": self.shown}

    @classmethod
    def load(cls, book: "LocalBook", d: Dict[str, Any]) -> "Tab":
        t = cls(book, d["id"], d["title"], d["rows"], d["cols"], d.get("hidden", False), d.get("tables") or [])
        t.grid, t.seen, t.shown = d["grid"], d["seen"], d["shown"]
        return t

    # ---- kataklar ----
    def raw(self, r: int, c: int) -> Any:
        row = self.grid[r] if r < len(self.grid) else ()
        v = row[c] if c < len(row) else ""
        return "" if v is None else v

    def cached(self, r: int, c: int) -> Any:
        row = self.seen[r] if r < len(self.seen) else ()
        v = row[c] if c < len(row) else None
        return "" if v is None else v

    def put(self, r: int, c: int, v: Any) -> None:
        for g, x in ((self.grid, v), (self.seen, None), (self.shown, None)):
            while len(g) <= r:
                g.append([])
            row = g[r]
            if len(row) <= c:
                row.extend([None if g is not self.grid else ""] * (c + 1 - len(row)))
            row[c] = x

    def width(self) -> int:
        return max([0] + [len(r) for r in self.grid])

    def last_row(self) -> int:
        n = len(self.grid)
        while n and all(_blank(v) for v in self.grid[n - 1]):
            n -= 1
        return n

    def value(self, r: int, c: int, mode: str) -> Any:
        f = self.raw(r, c)
        if mode == "FORMULA":
            return f
        v = self.book.engine.value(self, r, c)
        if mode == "UNFORMATTED":
            return str(v) if isinstance(v, Err) else v
        row = self.shown[r] if r < len(self.shown) else ()
        s = row[c] if c < len(row) else None
        formula = isinstance(f, str) and f.startswith("=")
        if s is not None and (not formula or v == self.cached(r, c)):
            return s
        return self.book.formatted(self, r, c, v)

    def rect(self, r0: int, r1: Optional[int], c0: int, c1: Optional[int], mode: str) -> List[List[Any]]:
        last, width = self.last_row(), self.width()
        r1 = last if r1 is None else min(r1, last)
        c1 = width if c1 is None else min(c1, width)
        return [[self.value(r, c, mode) for c in range(c0, c1)] for r in range(r0, r1)]


class LocalWorksheet:
    """gspread `Worksheet` o'rnida."""

    def __init__(self, book: "LocalBook", sheet_id: int) -> None:
        self.spreadsheet, self._id = book, sheet_id

    @property
    def tab(self) -> Tab:
        t = self.spreadsheet.tabs.get(self._id)
        if t is None:
            raise WorksheetNotFound(str(self._id))
        return t

    id = property(lambda self: self._id)
    title = property(lambda self: self.tab.title)
    row_count = property(lambda self: max(self.tab.rows, len(self.tab.grid)))
    col_count = property(lambda self: max(self.tab.cols, self.tab.width()))

    # ---- o'qish ----
    def get_all_values(self, value_render_option: Any = None, **_kw: Any) -> List[List[Any]]:
        t = self.tab
        return t.rect(0, None, 0, None, _mode(value_render_option))

    def get_values(self, range_name: str = "", value_render_option: Any = None, **_kw: Any) -> List[List[Any]]:
        if not range_name:
            return self.get_all_values(value_render_option)
        return self.tab.rect(*bounds(range_name), _mode(value_render_option))

    def get(self, range_name: str = "", value_render_option: Any = None, **_kw: Any) -> List[List[Any]]:
        out = []
        for row in self.get_values(range_name, value_render_option):
            while row and _blank(row[-1]):
                row.pop()
            out.append(row)
        while out and not out[-1]:
            out.pop()
        return out or [[]]

    def row_values(self, row: int, value_render_option: Any = None, **_kw: Any) -> List[Any]:
        return self.get(f"{row}:{row}", value_render_option)[0]

    def col_values(self, col: int, value_render_option: Any = None, **_kw: Any) -> List[Any]:
        t, mode = self.tab, _mode(value_render_option)
        out = [t.value(r, col - 1, mode) for r in range(t.last_row())]
        while out and _blank(out[-1]):
            out.pop()
        return out

    def get_all_records(self, **_kw: Any) -> List[Dict[str, Any]]:
        vals = self.get_all_values("UNFORMATTED")
        if not vals:
            return []
        return [{str(h): v for h, v in zip(vals[0], row) if str(h).strip()} for row in vals[1:]]

    # ---- yozish ----
    def update(self, values: Any = None, range_name: Any = None, value_input_option: Any = None, **_kw: Any) -> None:
        if isinstance(values, str) or (values is None and isinstance(range_name, list)):
            values, range_name = range_name, values
        self.batch_update([{"range": range_name or "A1", "values": values}], value_input_option)

    def batch_update(self, data: Iterable[Dict[str, Any]], value_input_option: Any = None, **_kw: Any) -> None:
        data = [{"range": f"{quoted(self.title)}!{d['range']}", "values": d["values"]} for d in data]
        if data:
            self.spreadsheet.values_batch_update({"valueInputOption": "USER_ENTERED" if "USER" in str(
                getattr(value_input_option, "value", value_input_option)).upper() else "RAW", "data": data})

    def batch_clear(self, ranges: Iterable[str]) -> None:
        self.spreadsheet.values_batch_clear({"ranges": [f"{quoted(self.title)}!{r}" for r in ranges]})

    def add_rows(self, n: int) -> None:
        self.spreadsheet.batch_update({"requests": [{"appendDimension": {
            "sheetId": self._id, "dimension": "ROWS", "length": int(n)}}]})

    def add_cols(self, n: int) -> None:
        self.spreadsheet.batch_update({"requests": [{"appendDimension": {
            "sheetId": self._id, "dimension": "COLUMNS", "length": int(n)}}]})

    def delete_rows(self, start: int, end: Optional[int] = None) -> None:
        self.spreadsheet.batch_update({"requests": [{"deleteDimension": {"range": {
            "sheetId": self._id, "dimension": "ROWS", "startIndex": start - 1, "endIndex": end or start}}}]})

    def __getattr__(self, name: str) -> Any:
        if name.startswith("__"):
            raise AttributeError(name)
        raise Unsupported(f"worksheet.{name}")


class LocalBook:
    """gspread `Spreadsheet` o'rnida. `is_local` — bo'yash kabi faqat ko'rinishga oid ishlar o'tkazib yuboriladi."""

    is_local = True

    def __init__(self) -> None:
        self.tabs: Dict[int, Tab] = {}
        self.metadata: List[Dict[str, Any]] = []
        self.distrust: Set[Tuple[int, int]] = set()       # (varaq, ustun): hisobi Google bilan mos kelmagan
        self.calls: List[Tuple[str, Dict[str, Any]]] = []
        self.engine = Engine(self)
        self._undo: Optional[Dict[str, Any]] = None
        self._kinds: Dict[int, Tuple[Any, Dict[int, str]]] = {}

    # ---- tranzaksiya ----
    def begin(self) -> None:
        self.calls = []
        self._undo = {"tabs": {}, "ids": list(self.tabs), "meta": list(self.metadata)}

    def commit_ids(self) -> Set[int]:
        """O'zgargan varaqlar (ID)."""
        u = self._undo or {"tabs": {}, "ids": []}
        return set(u["tabs"]) | (set(self.tabs) ^ set(u["ids"]))

    def commit(self) -> None:
        self._undo = None

    def rollback(self) -> None:
        u, self._undo, self.calls = self._undo, None, []
        if u is None:
            return
        old = {i: u["tabs"].get(i) or self.tabs[i] for i in u["ids"]}
        self.tabs, self.metadata = old, u["meta"]
        self.engine.reset()

    def _touch(self, tab: Tab) -> Tab:
        if self._undo is not None and tab.id not in self._undo["tabs"] and tab.id in self._undo["ids"]:
            self._undo["tabs"][tab.id] = tab.clone(self)
        self.engine.reset()
        return tab

    def clone(self) -> "LocalBook":
        b = LocalBook()
        b.tabs = {i: t.clone(b) for i, t in self.tabs.items()}
        b.metadata, b.distrust = list(self.metadata), set(self.distrust)
        return b

    def adopt(self, other: "LocalBook") -> None:
        """`other` holati shu obyektga ko'chadi (obyekt o'zi o'zgarmaydi — xizmatlar unga havola saqlaydi)."""
        self.tabs = other.tabs
        for t in self.tabs.values():
            t.book = self
        self.metadata, self.distrust = other.metadata, other.distrust
        self._kinds.clear()
        self.engine.reset()

    # ---- varaqlar ----
    def sheet(self, title: str) -> Optional[Tab]:
        k = title.casefold()
        return next((t for t in self.tabs.values() if t.title.casefold() == k), None)

    def worksheet(self, title: str) -> LocalWorksheet:
        t = self.sheet(title)
        if t is None:
            raise WorksheetNotFound(title)
        return LocalWorksheet(self, t.id)

    def worksheets(self) -> List[LocalWorksheet]:
        return [LocalWorksheet(self, i) for i in self.tabs]

    def forget(self) -> None:
        """CachedSpreadsheet bilan moslik."""

    def _free_id(self) -> int:
        n = max([1000] + [i for i in self.tabs if i < 2_000_000_000]) + 7
        return n if n < 2_100_000_000 else next(i for i in range(1000, 10 ** 6) if i not in self.tabs)

    def add_worksheet(self, title: str, rows: int = 1000, cols: int = 26, **_kw: Any) -> LocalWorksheet:
        sid = self._free_id()
        self.batch_update({"requests": [{"addSheet": {"properties": {
            "sheetId": sid, "title": title, "gridProperties": {"rowCount": int(rows), "columnCount": int(cols)}}}}]})
        return LocalWorksheet(self, sid)

    def duplicate_sheet(self, source_sheet_id: int, insert_sheet_index: Any = None, new_sheet_id: Any = None,
                        new_sheet_name: Optional[str] = None) -> LocalWorksheet:
        sid = new_sheet_id or self._free_id()
        req = {"sourceSheetId": source_sheet_id, "newSheetId": sid, "newSheetName": new_sheet_name}
        if insert_sheet_index is not None:
            req["insertSheetIndex"] = insert_sheet_index
        self.batch_update({"requests": [{"duplicateSheet": req}]})
        return LocalWorksheet(self, sid)

    def table_column(self, name: str, column: str) -> Optional[Tuple[Tab, int, int, int]]:
        """Table1[Количество] -> (varaq, birinchi qator, oxirgi qator, ustun)."""
        for t in self.tabs.values():
            for tb in t.tables:
                if str(tb.get("name", "")).casefold() != name.casefold():
                    continue
                g = tb.get("range") or {}
                r0, c0 = int(g.get("startRowIndex", 0)), int(g.get("startColumnIndex", 0))
                for c in range(c0, int(g.get("endColumnIndex", t.width()))):
                    if " ".join(str(t.raw(r0, c)).split()).casefold() == " ".join(column.split()).casefold():
                        return t, r0 + 1, int(g.get("endRowIndex", len(t.grid))), c
        return None

    # ---- ko'rinish ----
    def kinds(self, tab: Tab) -> Dict[int, str]:
        from app.services.sheets import classify_header, detect_header_row, is_managed
        if not is_managed(tab.title):
            return {}
        head = tab.grid[:8]
        key = [list(r) for r in head[:1]]
        hit = self._kinds.get(tab.id)
        if hit is None or hit[0] != key:
            h = detect_header_row(head) if head else 0
            row = head[h] if h < len(head) else []
            hit = self._kinds[tab.id] = (key, {c: k for c, k in ((c, classify_header(x)) for c, x in enumerate(row)) if k})
        return hit[1]

    def formatted(self, tab: Tab, r: int, c: int, v: Any) -> str:
        if v is None or v == "":
            return ""
        if isinstance(v, bool):
            return "TRUE" if v else "FALSE"
        if not isinstance(v, (int, float)):
            return str(v)
        kind = self.kinds(tab).get(c)
        if kind == "date" and 0 < v < 200000:
            return (EPOCH + timedelta(days=int(v))).strftime("%d.%m.%Y")
        if kind == "money":
            return f"{v:,.0f} uzs"
        if float(v).is_integer():
            return f"{int(v):,}" if kind == "qty" else str(int(v))
        s = f"{v:,.2f}" if kind == "qty" else f"{v:.10g}"
        return s.rstrip("0").rstrip(".") if "." in s and "e" not in s else s

    # ---- Spreadsheet API: o'qish ----
    def fetch_sheet_metadata(self, params: Any = None) -> Dict[str, Any]:
        return {"sheets": [{"properties": {"sheetId": t.id, "title": t.title, "hidden": t.hidden,
                                           "gridProperties": {"rowCount": max(t.rows, len(t.grid)), "columnCount": t.cols}},
                            "tables": copy.deepcopy(t.tables), "protectedRanges": []} for t in self.tabs.values()],
                "developerMetadata": list(self.metadata)}

    def values_batch_get(self, ranges: List[str], params: Any = None) -> Dict[str, Any]:
        mode, out = _mode((params or {}).get("valueRenderOption")), []
        for rng in ranges:
            title, rest = split_title(rng)
            out.append({"range": rng, "values": self.worksheet(title).get_values(rest, mode)})
        return {"valueRanges": out}

    # ---- Spreadsheet API: yozish ----
    def values_batch_update(self, body: Dict[str, Any]) -> Dict[str, Any]:
        user = "USER" in str(body.get("valueInputOption", "")).upper()
        for d in body.get("data", []):
            title, rest = split_title(d["range"])
            t = self.sheet(title)
            if t is None:
                raise WorksheetNotFound(title)
            self._touch(t)
            r0, _r1, c0, _c1 = bounds(rest or "A1")
            for i, row in enumerate(d["values"]):
                for j, v in enumerate(row):
                    if v is not None:
                        t.put(r0 + i, c0 + j, entered(v) if user else v)
        self.calls.append(("values", copy.deepcopy(body)))
        return {}

    def values_batch_clear(self, body: Dict[str, Any]) -> Dict[str, Any]:
        for rng in body.get("ranges", []):
            title, rest = split_title(rng)
            t = self.sheet(title)
            if t is None:
                raise WorksheetNotFound(title)
            self._clear(t, *bounds(rest or "A1:ZZ"))
        self.calls.append(("clear", copy.deepcopy(body)))
        return {}

    def _clear(self, t: Tab, r0: int, r1: Optional[int], c0: int, c1: Optional[int]) -> None:
        self._touch(t)
        for r in range(r0, len(t.grid) if r1 is None else min(r1, len(t.grid))):
            for c in range(c0, len(t.grid[r]) if c1 is None else min(c1, len(t.grid[r]))):
                t.put(r, c, "")

    def batch_update(self, body: Dict[str, Any]) -> Dict[str, Any]:
        for req in body.get("requests", []):
            kind, b = next(iter(req.items()))
            if kind in FORMAT_ONLY:
                continue
            fn = getattr(self, "_rq_" + kind, None)
            if fn is None:
                raise Unsupported(kind)
            fn(b)
        if body.get("requests"):
            self.calls.append(("batch", copy.deepcopy(body)))
        return {}

    def _tab(self, sid: int) -> Tab:
        t = self.tabs.get(int(sid or 0))
        if t is None:
            raise WorksheetNotFound(str(sid))
        return t

    def _shift(self, tab: Tab, start: int, delta: int) -> None:
        """Qator qo'shildi / o'chdi: barcha varaqlardagi havolalar siljiydi."""
        for t in self.tabs.values():
            for r, row in enumerate(t.grid):
                for c, v in enumerate(row):
                    if isinstance(v, str) and v.startswith("="):
                        new = shifted(v, t.title, tab.title, start, delta)
                        if new != v:
                            self._touch(t)
                            t.grid[r][c] = new
        for tb in tab.tables:
            g = tb.get("range") or {}
            for k in ("startRowIndex", "endRowIndex"):
                n = int(g.get(k, 0))
                if delta > 0:
                    g[k] = n + delta if n > start else n
                else:
                    g[k] = max(start, n + delta) if n > start else n

    def _rq_insertDimension(self, b: Dict[str, Any]) -> None:
        g = b["range"]
        if g.get("dimension") != "ROWS":
            raise Unsupported("insert columns")
        t, i, n = self._touch(self._tab(g.get("sheetId"))), g["startIndex"], g["endIndex"] - g["startIndex"]
        for grid in (t.grid, t.seen, t.shown):
            if i < len(grid):
                grid[i:i] = [[] for _ in range(n)]
        t.rows += n
        self._shift(t, i, n)

    def _rq_deleteDimension(self, b: Dict[str, Any]) -> None:
        g = b["range"]
        if g.get("dimension") != "ROWS":
            raise Unsupported("delete columns")
        t, i, j = self._touch(self._tab(g.get("sheetId"))), g["startIndex"], g["endIndex"]
        for grid in (t.grid, t.seen, t.shown):
            del grid[i:j]
        t.rows = max(1, t.rows - (j - i))
        self._shift(t, i, i - j)

    def _rq_appendDimension(self, b: Dict[str, Any]) -> None:
        t = self._touch(self._tab(b.get("sheetId")))
        if b["dimension"] == "ROWS":
            t.rows = max(t.rows, len(t.grid)) + b["length"]
        else:
            t.cols += b["length"]

    def _rq_copyPaste(self, b: Dict[str, Any]) -> None:
        kind = b.get("pasteType", "PASTE_NORMAL")
        if kind in ("PASTE_FORMAT", "PASTE_DATA_VALIDATION"):
            return
        if kind not in ("PASTE_NORMAL", "PASTE_FORMULA", "PASTE_VALUES"):
            raise Unsupported(kind)
        s, d = b["source"], b["destination"]
        src, dst = self._tab(s.get("sheetId")), self._touch(self._tab(d.get("sheetId")))
        h, w = s["endRowIndex"] - s["startRowIndex"], s["endColumnIndex"] - s["startColumnIndex"]
        block = [[src.raw(s["startRowIndex"] + i, s["startColumnIndex"] + j) for j in range(w)] for i in range(h)]
        for r in range(d["startRowIndex"], max(d["endRowIndex"], d["startRowIndex"] + h)):
            for c in range(d["startColumnIndex"], max(d["endColumnIndex"], d["startColumnIndex"] + w)):
                i, j = (r - d["startRowIndex"]) % h, (c - d["startColumnIndex"]) % w
                v = block[i][j]
                if isinstance(v, str) and v.startswith("="):
                    v = moved(v, r - s["startRowIndex"] - i, c - s["startColumnIndex"] - j)
                if v != "" or (r < len(dst.grid) and c < len(dst.grid[r])):
                    dst.put(r, c, v)

    def _rq_updateCells(self, b: Dict[str, Any]) -> None:
        if "userEnteredValue" not in b.get("fields", ""):
            return                                          # izoh / format — faqat Google Sheets da
        g = b.get("range")
        if "rows" in b or g is None:
            raise Unsupported("updateCells rows")
        self._clear(self._tab(g.get("sheetId")), g.get("startRowIndex", 0), g.get("endRowIndex"),
                    g.get("startColumnIndex", 0), g.get("endColumnIndex"))

    def _rq_updateTable(self, b: Dict[str, Any]) -> None:
        tb = b["table"]
        for t in self.tabs.values():
            for own in t.tables:
                if own.get("tableId") == tb.get("tableId"):
                    if "range" in tb:
                        self._touch(t)
                        own["range"] = {k: v for k, v in tb["range"].items() if k != "sheetId"}
                    return

    def _rq_addSheet(self, b: Dict[str, Any]) -> None:
        p = b["properties"]
        g = p.get("gridProperties", {})
        self.tabs[int(p["sheetId"])] = Tab(self, p["sheetId"], p["title"], g.get("rowCount", 1000), g.get("columnCount", 26))
        self.engine.reset()

    def _rq_deleteSheet(self, b: Dict[str, Any]) -> None:
        self.tabs.pop(self._tab(b.get("sheetId")).id, None)
        self.engine.reset()

    def _rq_duplicateSheet(self, b: Dict[str, Any]) -> None:
        t = self._tab(b["sourceSheetId"]).clone(self)
        t.id, t.title, t.tables, t.hidden = int(b.get("newSheetId") or self._free_id()), b["newSheetName"], [], False
        self.tabs[t.id] = t
        self.engine.reset()

    def _rq_updateSheetProperties(self, b: Dict[str, Any]) -> None:
        p, fields = b["properties"], b.get("fields", "")
        t = self._tab(p.get("sheetId"))
        if "title" in fields:
            raise Unsupported("rename sheet")               # formulalardagi nomlarni Google o'zi almashtiradi
        if "hidden" in fields:
            self._touch(t).hidden = bool(p.get("hidden"))

    def _rq_createDeveloperMetadata(self, b: Dict[str, Any]) -> None:
        self.metadata = self.metadata + [dict(b["developerMetadata"])]

    def __getattr__(self, name: str) -> Any:
        if name.startswith("__"):
            raise AttributeError(name)
        raise Unsupported(f"spreadsheet.{name}")


def build(meta: Dict[str, Any], grids: Dict[str, List[List[Any]]], seen: Optional[Dict[str, List[List[Any]]]] = None,
          shown: Optional[Dict[str, List[List[Any]]]] = None, prev: Optional[LocalBook] = None) -> LocalBook:
    """Google javobidan nusxa. `seen` / `shown` bo'lmasa — oldingi nusxadagi (katak o'zgarmagan bo'lsa) olinadi."""
    book = LocalBook()
    book.metadata = list((meta or {}).get("developerMetadata", []) or [])
    if prev is not None:
        book.distrust = set(prev.distrust)
    for sh in (meta or {}).get("sheets", []):
        p = sh.get("properties", {})
        g = p.get("gridProperties", {}) or {}
        t = Tab(book, p.get("sheetId", 0), p.get("title", ""), g.get("rowCount", 1000), g.get("columnCount", 26),
                bool(p.get("hidden")), copy.deepcopy(sh.get("tables", []) or []))
        t.grid = [["" if v is None else v for v in r] for r in grids.get(t.title, [])]
        if seen is not None and shown is not None:
            t.seen = [list(r) for r in seen.get(t.title, [])]
            t.shown = [list(r) for r in shown.get(t.title, [])]
        elif prev is not None and t.id in prev.tabs:
            old = prev.tabs[t.id]
            for r, row in enumerate(t.grid):
                same = r < len(old.grid) and old.grid[r] == row
                t.seen.append(list(old.seen[r]) if same and r < len(old.seen) else [])
                t.shown.append(list(old.shown[r]) if same and r < len(old.shown) else [])
        book.tabs[t.id] = t
    return book


def is_local(ws: Any) -> bool:
    return isinstance(ws, LocalWorksheet)
