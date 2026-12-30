"""v37 🛡 Zero-corruption Google Sheets engine.

1) `repair_all_sheets_data_integrity`:
   • Мобах E3 = 46372 (inherited money format, shown as «46,372 uzs») or the text «46,372 uzs» → «16.12.2026».
     The column gets a DATE «dd.MM.yyyy» repeatCell. A second run is idempotent.
   • «1,500,000 uzs» text in money columns → number.
   • Missing columns are restored and the Table is expanded.
2) One pipeline for the Dashboard API, the bot buttons and the AI agent, across Рустам докон, Корасарой, Мобах and a
   new 7th store «Yangi Stroy Market». After every write:
   • date cells are DATE-formatted and never «uzs»;
   • money cells are numbers;
   • there are no duplicate store rows;
   • per-store and overall totals (Sheets formulas vs SQLite) match to 1 uzs;
   • Статус «Закрыт» goes with «Дата последнего закрытия», «Долг» with an empty date.
   A broken format is healed straight away by the post-write verification guard.
3) Kirim / Chiqim (the real WarehouseService._append, whose PASTE_FORMAT template copies the wrong format),
   🥗 Oziq-ovqat and 🧾 Boshqa xarajat: columns stay aligned, formats hold and the Table is expanded.

No network: a mini Google Sheets model (formulas SUMIFS / MAXIFS / IF evaluated; number formats per cell; Tables;
FORMULA / UNFORMATTED / FORMATTED renders). Run: `python tests/test_zero_corruption_all_sheets.py .`"""
import asyncio
import logging
import re
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

REPO = sys.argv[1] if len(sys.argv) > 1 and __import__("os").path.isdir(sys.argv[1] + "/app") else "."
sys.path.insert(0, REPO)
sys.path.insert(0, str(Path(__file__).resolve().parent))
import app.handlers  # noqa: E402,F401
from gspread.exceptions import WorksheetNotFound  # noqa: E402

import test_debt_sheets_sync as base  # noqa: E402
import test_store_registry_dates_and_reports as v36  # noqa: E402
from app.handlers import ai_confirm, debt_manage  # noqa: E402
from app.locales.texts import get_texts  # noqa: E402
from app.services import sheets as SH  # noqa: E402
from app.services import supplier_debts as SD  # noqa: E402
from app.services.drafts import DRAFTS, Draft  # noqa: E402
from app.services.other_expenses import OtherExpensesService  # noqa: E402
from app.services.sheets import (DATE_PATTERN, MONEY_PATTERN, QTY_PATTERN, SheetsClient,  # noqa: E402
                                 classify_header, enforce_all_sheets_column_formats,
                                 repair_all_sheets_data_integrity)
from app.services.store_resolver import CANONICAL_STORES, store_key  # noqa: E402
from app.services.warehouse import InflowItem, OutflowItem, WarehouseService  # noqa: E402
from app.services.web_server import EntryService  # noqa: E402
from app.storage.database import Database  # noqa: E402

logging.disable(logging.CRITICAL)
TZ = ZoneInfo("Asia/Tashkent")
T = get_texts("uz")
run = base.run
EPOCH = date(1899, 12, 30)
D1, D2, D3 = date(2026, 12, 2), date(2026, 12, 10), date(2026, 12, 16)
NEW7 = "Yangi Stroy Market"
DATE_F = {"type": "DATE", "pattern": DATE_PATTERN}
MONEY_F = {"type": "NUMBER", "pattern": MONEY_PATTERN}
QTY_F = {"type": "NUMBER", "pattern": QTY_PATTERN}


# ============================== mini Google Sheets ==============================
class Lit(str):
    """Text-formatted (or RAW) literal: never evaluated as a formula."""


def _col(letters):
    n = 0
    for ch in letters:
        n = n * 26 + ord(ch) - 64
    return n - 1


def _cell(ref):
    m = re.fullmatch(r"\$?([A-Z]+)\$?(\d+)", ref)
    return int(m[2]) - 1, _col(m[1])


def _num(v):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else 0.0


class Tab:
    def __init__(self, book, title, rows, cols, sid):
        self.book, self.title, self.id = book, title, sid
        self.grid, self._rows, self.col_count = [], rows, cols

    # ---- grid ----
    @property
    def row_count(self):
        return max(self._rows, len(self.grid))

    def add_rows(self, n):
        self._rows = self.row_count + n

    def add_cols(self, n):
        self.col_count += n

    def raw(self, r, c):
        return self.grid[r][c] if r < len(self.grid) and c < len(self.grid[r]) else ""

    def put(self, r, c, v, ue):
        while len(self.grid) <= r:
            self.grid.append([])
        row = self.grid[r]
        while len(row) <= c:
            row.append("")
        row[c] = self.book.enter(self, r, c, v, ue)

    # ---- render ----
    def render(self, r, c, mode):
        v = self.raw(r, c)
        if mode == "FORMULA":
            return str(v) if isinstance(v, Lit) else v
        v = self.book.evaluate(self, r, c)
        if mode == "UNFORMATTED":
            return v
        return self.book.formatted(v, self.book.cell_fmt(self.id, r, c))

    def rect(self, r0, r1, c0, c1, mode):
        last = max([0] + [i + 1 for i, row in enumerate(self.grid) if any(str(x).strip() for x in row)])
        width = max([0] + [len(r) for r in self.grid])
        r1 = min(last, r1) if r1 is not None else last
        c1 = min(width, c1) if c1 is not None else width
        return [[self.render(r, c, mode) for c in range(c0, c1)] for r in range(r0, r1)]

    def get_all_values(self, value_render_option=None, **_):
        self.book.reads += 1
        mode = str(value_render_option or "FORMATTED").upper()
        mode = "FORMULA" if "FORMULA" in mode else "UNFORMATTED" if "UNFORMATTED" in mode else "FORMATTED"
        return self.rect(0, None, 0, None, mode)

    def get_values(self, rng="A1:Z5", **_):
        r0, r1, c0, c1 = self.book.bounds(rng)
        return self.rect(r0, r1, c0, c1, "FORMATTED")

    def get(self, rng, value_render_option=None, **_):
        mode = "FORMULA" if "FORMULA" in str(value_render_option).upper() else "FORMATTED"
        r0, r1, c0, c1 = self.book.bounds(rng)
        return self.rect(r0, r1, c0, c1, mode)

    # ---- writes ----
    def update(self, values=None, range_name=None, value_input_option=None, **_):
        if isinstance(values, str):
            values, range_name = range_name, values
        r0, _r1, c0, _c1 = self.book.bounds(range_name or "A1")
        ue = "USER" in str(value_input_option).upper()
        for i, vals in enumerate(values):
            for j, v in enumerate(vals):
                self.put(r0 + i, c0 + j, v, ue)

    def batch_update(self, data, value_input_option=None, **_):
        for d in data:
            self.update(d["values"], d["range"], value_input_option)


class Book:
    def __init__(self):
        self.tabs, self.rules, self.tables, self.requests, self.reads, self._sid = {}, [], {}, [], 0, 100

    # ---- worksheets ----
    def worksheet(self, title):
        if title not in self.tabs:
            raise WorksheetNotFound(title)
        return self.tabs[title]

    def add_worksheet(self, title, rows=1000, cols=26):
        self._sid += 1
        ws = self.tabs[title] = Tab(self, title, rows, cols, self._sid)
        return ws

    def by_id(self, sid):
        return next(t for t in self.tabs.values() if t.id == sid)

    def seed(self, title, rows, table=True, rows_total=1000):
        ws = self.add_worksheet(title, rows_total, max(len(r) for r in rows))
        for r, row in enumerate(rows):
            for c, v in enumerate(row):
                ws.put(r, c, v, True)
        if table:
            self.tables.setdefault(ws.id, []).append({"tableId": f"t{ws.id}", "name": f"Table{len(self.tables)}",
                                                      "range": {"startRowIndex": 0, "endRowIndex": max(len(rows), 2),
                                                                "startColumnIndex": 0, "endColumnIndex": len(rows[0])}})
        return ws

    # ---- formats ----
    def rule(self, sid, r0, r1, c0, c1, fmt):
        self.rules.append((sid, r0, r1, c0, c1, fmt))

    def cell_fmt(self, sid, r, c):
        for s, r0, r1, c0, c1, fmt in reversed(self.rules):
            if s == sid and r0 <= r and (r1 is None or r < r1) and c0 <= c and (c1 is None or c < c1):
                return fmt
        return None

    @staticmethod
    def formatted(v, fmt):
        if isinstance(v, bool):
            return "TRUE" if v else "FALSE"
        if isinstance(v, (int, float)):
            t = (fmt or {}).get("type")
            if t == "DATE":
                return (EPOCH + timedelta(days=int(v))).strftime("%d.%m.%Y")
            if t == "NUMBER" and "uzs" in fmt.get("pattern", ""):
                return f"{v:,.0f} uzs"
            if t == "NUMBER":
                return f"{v:,.2f}".rstrip("0").rstrip(".")
            return str(int(v)) if float(v).is_integer() else str(v)
        return "" if v is None else str(v)

    def enter(self, tab, r, c, v, ue):
        if isinstance(v, bool):
            return v
        if not ue:
            return Lit(v) if isinstance(v, str) and v.startswith("=") else v
        if isinstance(v, str):
            if (self.cell_fmt(tab.id, r, c) or {}).get("type") == "TEXT":
                return Lit(v)                        # real Sheets: TEXT format keeps "=..." as text
            if v.startswith("="):
                return v
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
                return (date.fromisoformat(v) - EPOCH).days
            if re.fullmatch(r"-?\d+(\.\d+)?", v):
                f = float(v)
                return int(f) if f.is_integer() else f
        return v

    # ---- formulas (exactly the shapes the app writes) ----
    def evaluate(self, tab, r, c, depth=0):
        v = tab.raw(r, c)
        if isinstance(v, Lit) or not (isinstance(v, str) and v.startswith("=")):
            return str(v) if isinstance(v, Lit) else v
        if depth > 6:
            return "#REF!"
        f = v[1:]

        def val(ref, t=tab):
            rr, cc = _cell(ref)
            return self.evaluate(t, rr, cc, depth + 1)

        m = re.fullmatch(r"SUMIFS\('(.+?)'!([A-Z]):\2,'\1'!B:B,A(\d+)\)-SUMIFS\([^()]*\"Naqd\*\"\)"
                         r"-SUMIFS\([^()]*\"Karta\*\"\)", f)     # xarid paytida to'langan qatorlarsiz
        if m:
            lt, key, sc = self.worksheet(m[1]), str(val(f"A{m[3]}")).casefold(), _col(m[2])
            return sum(_num(self.evaluate(lt, i, sc, depth + 1)) for i in range(1, len(lt.grid))
                       if str(self.evaluate(lt, i, 1, depth + 1)).casefold() == key
                       and not str(self.evaluate(lt, i, 6, depth + 1)).startswith(("Naqd", "Karta")))
        m = re.fullmatch(r"IFERROR\(IF\(MAX\(MAXIFS\('(.+?)'!A:A,'\1'!B:B,A(\d+),.+\),\"\"\)", f)
        if m:
            lt, key = self.worksheet(m[1]), str(val(f"A{m[2]}")).casefold()
            vals = [_num(self.evaluate(lt, i, 0, depth + 1)) for i in range(1, len(lt.grid))
                    if str(self.evaluate(lt, i, 1, depth + 1)).casefold() == key
                    and str(self.evaluate(lt, i, 6, depth + 1)) in ("Долг", "Закрыт")]
            mx = max(vals) if vals else 0
            return "" if mx == 0 else mx
        m = re.fullmatch(r"SUMIFS\('(.+?)'!([A-Z]):\2,'\1'!([A-Z]):\3,A(\d+)\)", f)
        if m:
            lt, key = self.worksheet(m[1]), str(val(f"A{m[4]}")).casefold()
            sc, kc = _col(m[2]), _col(m[3])
            return sum(_num(self.evaluate(lt, i, sc, depth + 1)) for i in range(1, len(lt.grid))
                       if str(self.evaluate(lt, i, kc, depth + 1)).casefold() == key)
        m = re.fullmatch(r"IFERROR\(IF\(MAXIFS\('(.+?)'!A:A,'\1'!B:B,A(\d+)\)=0,\"\",MAXIFS\(.+\)\),\"\"\)", f)
        if m:
            lt, key = self.worksheet(m[1]), str(val(f"A{m[2]}")).casefold()
            vals = [_num(self.evaluate(lt, i, 0, depth + 1)) for i in range(1, len(lt.grid))
                    if str(self.evaluate(lt, i, 1, depth + 1)).casefold() == key]
            mx = max(vals) if vals else 0
            return "" if mx == 0 else mx
        m = re.fullmatch(r"SUMIFS\(\$D\$2:D(\d+),\$B\$2:B\1,B\1\)-SUMIFS\(\$E\$2:E\1,\$B\$2:B\1,B\1\)", f)
        if m:
            end, key = int(m[1]), str(val(f"B{m[1]}")).casefold()
            rows = [i for i in range(1, end) if str(self.evaluate(tab, i, 1, depth + 1)).casefold() == key]
            return sum(_num(self.evaluate(tab, i, 3, depth + 1)) - _num(self.evaluate(tab, i, 4, depth + 1))
                       for i in rows)
        m = re.fullmatch(r"([A-Z]+\d+)([-*+])([A-Z]+\d+)", f)
        if m:
            a, b = _num(val(m[1])), _num(val(m[3]))
            return a - b if m[2] == "-" else a * b if m[2] == "*" else a + b
        m = re.fullmatch(r'IF\(([A-Z]+\d+)>0,"(.*?)","(.*?)"\)', f)
        if m:
            return m[2] if _num(val(m[1])) > 0 else m[3]
        return "#ERROR!"

    # ---- ranges ----
    @staticmethod
    def bounds(rng):
        """→ (r0, r1, c0, c1) 0-based, end-exclusive (None = open)."""
        rng = str(rng).split("!")[-1]
        m = re.fullmatch(r"(\d+):(\d+)", rng)
        if m:
            return int(m[1]) - 1, int(m[2]), 0, None
        m = re.fullmatch(r"\$?([A-Z]+)\$?(\d*)(?::\$?([A-Z]+)\$?(\d*))?", rng)
        c0 = _col(m[1])
        r0 = int(m[2]) - 1 if m[2] else 0
        c1 = _col(m[3]) + 1 if m[3] else c0 + 1
        r1 = (int(m[4]) if m[4] else None) if m[3] else (r0 + 1 if m[2] else None)
        return r0, r1, c0, c1

    def _split(self, rng):
        title, rest = (rng.split("!", 1) + [""])[:2] if "!" in rng else (rng, "")
        return self.worksheet(title.strip("'").replace("''", "'")), rest

    # ---- Spreadsheet API ----
    def fetch_sheet_metadata(self, params=None):
        return {"sheets": [{"properties": {"sheetId": t.id, "title": t.title,
                                           "gridProperties": {"rowCount": t.row_count, "columnCount": t.col_count}},
                            "tables": [dict(tb, range=dict(tb["range"])) for tb in self.tables.get(t.id, [])]}
                           for t in self.tabs.values()]}

    def values_batch_get(self, ranges, params=None):
        mode = str((params or {}).get("valueRenderOption", "FORMATTED_VALUE")).upper()
        mode = "FORMULA" if mode == "FORMULA" else "UNFORMATTED" if "UNFORMATTED" in mode else "FORMATTED"
        out = []
        for rng in ranges:
            ws, rest = self._split(rng)
            self.reads += 1
            if not rest:
                out.append({"range": rng, "values": ws.rect(0, None, 0, None, mode)})
            else:
                r0, r1, c0, c1 = self.bounds(rest)
                out.append({"range": rng, "values": ws.rect(r0, r1, c0, c1, mode)})
        return {"valueRanges": out}

    def values_batch_update(self, body):
        ue = "USER" in str(body.get("valueInputOption", "")).upper()
        for d in body.get("data", []):
            ws, rest = self._split(d["range"])
            r0, _r1, c0, _c1 = self.bounds(rest)
            for i, vals in enumerate(d["values"]):
                for j, v in enumerate(vals):
                    ws.put(r0 + i, c0 + j, v, ue)

    def batch_update(self, body):
        for req in body.get("requests", []):
            self.requests.append(req)
            kind, b = next(iter(req.items()))
            if kind == "repeatCell":
                fmt = b["cell"].get("userEnteredFormat", {})
                if "numberFormat" in fmt:
                    g = b["range"]
                    self.rule(g["sheetId"], g.get("startRowIndex", 0), g.get("endRowIndex"),
                              g.get("startColumnIndex", 0), g.get("endColumnIndex"), dict(fmt["numberFormat"]))
            elif kind == "updateTable":
                tb = b["table"]
                if "range" not in tb:                      # faqat ustun xususiyatlari yangilanadi
                    continue
                for t in self.tables.get(tb["range"]["sheetId"], []):
                    if t["tableId"] == tb["tableId"]:
                        t["range"] = {k: v for k, v in tb["range"].items() if k != "sheetId"}
            elif kind == "deleteDimension":
                g = b["range"]
                del self.by_id(g["sheetId"]).grid[g["startIndex"]:g["endIndex"]]
            elif kind == "insertDimension":
                g = b["range"]
                ws = self.by_id(g["sheetId"])
                for _ in range(g["endIndex"] - g["startIndex"]):
                    ws.grid.insert(g["startIndex"], [])
                self._shift_refs(ws, g["startIndex"], g["endIndex"] - g["startIndex"])
            elif kind == "appendDimension":
                ws = self.by_id(b["sheetId"])
                if b["dimension"] == "COLUMNS":
                    ws.add_cols(b["length"])
                else:
                    ws.add_rows(b["length"])
            elif kind == "copyPaste":
                self._paste(b)
            elif kind == "updateCells" and "rows" not in b and "userEnteredValue" in b["fields"]:
                g = b["range"]                                 # clear values
                for r in range(g["startRowIndex"], g["endRowIndex"]):
                    for c in range(g["startColumnIndex"], g["endColumnIndex"]):
                        ws = self.by_id(g["sheetId"])
                        if r < len(ws.grid) and c < len(ws.grid[r]):
                            ws.grid[r][c] = ""
        return {}

    def _shift_refs(self, ws, start, n):
        """Real Sheets: inserting rows moves every reference below them (same tab and 'Tab'!A1 refs)."""
        ref = re.compile(r"(?:'([^']+)'!)?(\$?[A-Z]{1,2}\$?)(\d+)(?::(\$?[A-Z]{1,2}\$?)(\d+))?")
        for tab in self.tabs.values():
            for row in tab.grid:
                for c, v in enumerate(row):
                    if not isinstance(v, str) or isinstance(v, Lit) or not v.startswith("="):
                        continue

                    def sub(m, tab=tab):
                        if (m[1] or tab.title) != ws.title:
                            return m[0]
                        mv = lambda x: str(int(x) + n if int(x) > start else int(x))  # noqa: E731
                        return (f"'{m[1]}'!" if m[1] else "") + m[2] + mv(m[3]) + (
                            f":{m[4]}{mv(m[5])}" if m[4] else "")
                    row[c] = ref.sub(sub, v)
        for s, r0, r1, c0, c1, fmt in list(self.rules):
            if s == ws.id:
                i = self.rules.index((s, r0, r1, c0, c1, fmt))
                self.rules[i] = (s, r0 + n if r0 > start else r0, r1 if r1 is None or r1 <= start else r1 + n,
                                 c0, c1, fmt)

    def _paste(self, b):
        s, d = b["source"], b["destination"]
        ws = self.by_id(s["sheetId"])
        for c in range(s["startColumnIndex"], s["endColumnIndex"]):
            src = s["startRowIndex"]
            if b["pasteType"] == "PASTE_NORMAL":
                f = ws.raw(src, c)
                for r in range(d["startRowIndex"], d["endRowIndex"]):
                    ws.put(r, c, "", False)
                    ws.grid[r][c] = f if isinstance(f, Lit) or not str(f).startswith("=") else re.sub(
                        r"(\$?)([A-Z]+)(\$?)(\d+)", lambda m: m[1] + m[2] + m[3] + (
                            m[4] if m[3] else str(int(m[4]) + r - src)), f)
                    self.rule(ws.id, r, r + 1, c, c + 1, self.cell_fmt(ws.id, src, c))
            elif b["pasteType"] == "PASTE_FORMAT":
                self.rule(ws.id, d["startRowIndex"], d["endRowIndex"], c, c + 1, self.cell_fmt(ws.id, src, c))
            elif b["pasteType"] == "PASTE_FORMULA":
                f = ws.raw(src, c)
                for r in range(d["startRowIndex"], d["endRowIndex"]):
                    shift = r - src
                    ws.put(r, c, re.sub(r"(\$?)([A-Z]+)(\$?)(\d+)", lambda m: m[1] + m[2] + m[3] + (
                        m[4] if m[3] else str(int(m[4]) + shift)), f), True)


# ============================== helpers ==============================
def tab(book, base_name):
    return book.tabs[base_name]


def shown(book, base_name, r, c):
    t = tab(book, base_name)
    return t.render(r, c, "FORMATTED")


def value(book, base_name, r, c):
    return tab(book, base_name).render(r, c, "UNFORMATTED")


def fmt(book, base_name, r, c):
    t = tab(book, base_name)
    return book.cell_fmt(t.id, r, c)


def admin():
    return v36.admin()


def settings():
    return SimpleNamespace(timezone=TZ, boss_ids=(), admin_ids=())


def make_debts(tmp, book):
    client = SheetsClient.from_spreadsheet(book, TZ)
    debts = SD.SupplierDebtService(client, Database(Path(tmp) / "zz.db"), TZ)
    debts.retry_delays = (0, 0, 0)
    debts.warehouse = v36.FakeWarehouse()
    run(debts.ensure_sheets())
    run(debts.seed_canonical_stores())
    return client, debts


def summary_rows(book):
    return [(i, r) for i, r in enumerate(tab(book, SD.SUMMARY_TAB).grid) if i > 0 and r and str(r[0]).strip()]


def assert_sheet_integrity(tc, book, debts):
    """Every invariant of the zero-corruption contract, checked against the rendered sheet."""
    s, led = tab(book, SD.SUMMARY_TAB), tab(book, SD.LEDGER_TAB)
    # ---- no duplicate store rows ----
    keys = [store_key(r[0]) for _i, r in summary_rows(book)]
    tc.assertEqual(len(keys), len(set(keys)), keys)
    # ---- date cells: DATE format, never «uzs» ----
    for t, cols in ((s, (4, 6)), (led, (0,))):
        for r in range(1, len(t.grid)):
            for c in cols:
                txt = t.render(r, c, "FORMATTED")
                tc.assertNotIn("uzs", txt, f"{t.title}!{SH.a1(r, c)}")
                if txt:
                    tc.assertRegex(txt, r"^\d{2}\.\d{2}\.\d{4}$", f"{t.title}!{SH.a1(r, c)}")
                tc.assertEqual(book.cell_fmt(t.id, r, c), DATE_F, f"{t.title}!{SH.a1(r, c)}")
    # ---- money cells: numbers + money format ----
    for r in range(1, len(led.grid)):
        if not str(led.raw(r, 1)).strip():
            continue
        for c in (3, 4, 5):
            tc.assertIsInstance(led.render(r, c, "UNFORMATTED"), (int, float), f"ledger {SH.a1(r, c)}")
            tc.assertEqual(book.cell_fmt(led.id, r, c), MONEY_F)
    # ---- per-store and overall totals: Sheets == SQLite (to 1 uzs) ----
    bals = {store_key(b.store): b for b in run(debts.balances(include_closed=True))}
    total_sheet = total_db = 0.0
    for i, row in summary_rows(book):
        b = bals.get(store_key(row[0]))
        bought, paid, debt = (s.render(i, c, "UNFORMATTED") for c in (1, 2, 3))
        for c in (1, 2, 3):
            tc.assertEqual(book.cell_fmt(s.id, i, c), MONEY_F)
        tc.assertIsInstance(debt, (int, float), row[0])
        total_sheet += debt
        if b is None:
            tc.assertLess(abs(debt), 1, row[0])
            continue
        tc.assertLess(abs(debt - b.debt), 1, row[0])
        tc.assertLess(abs(bought - b.purchased), 1, row[0])
        tc.assertLess(abs(paid - b.paid), 1, row[0])
        total_db += b.debt
        # ---- Статус + Дата последнего закрытия ----
        status, closed = s.render(i, 5, "UNFORMATTED"), s.render(i, 6, "FORMATTED")
        if debt > 0.5:
            tc.assertEqual((status, closed), ("Долг", ""), row[0])
        else:
            tc.assertEqual(status, "Оплачено", row[0])
            if b.purchased > 0.5:
                tc.assertRegex(closed, r"^\d{2}\.\d{2}\.\d{4}$", row[0])
    tc.assertLess(abs(total_sheet - total_db), 1)
    tc.assertLess(abs(total_db - sum(b.debt for b in bals.values())), 1)


def legacy_book():
    """Bug state from production: inherited «#,##0 uzs» on B:G; Мобах E3 = 46372 → «46,372 uzs»."""
    book = Book()
    s = book.seed(SD.SUMMARY_TAB, [list(SD.SUMMARY_HEADERS),
                                   ["Рустам докон", 0, 0, 0, "", "Закрыт", ""],
                                   ["Мобах", 1500000, 0, "1,500,000 uzs", 46372, "Долг", ""]])
    book.rule(s.id, 1, 1000, 1, 7, dict(MONEY_F))
    led = book.seed(SD.LEDGER_TAB, [list(SD.LEDGER_HEADERS),
                                    ["46,372 uzs", "Мобах", "eski", "500,000 uzs", 0, "", "", "x", ""]])
    book.rule(led.id, 1, 1000, 0, 6, dict(MONEY_F))
    return book


# ============================== 1) repair ==============================
class Repair(unittest.TestCase):
    def test_classify_headers(self):
        for h in ("Дата", "Последняя операция", "Дата последнего закрытия", "Срок"):
            self.assertEqual(classify_header(h), SH.DATE, h)
        for h in ("Всего куплено (сум)", "Сумма", "Цена за ед. (сум)", "Сумма расхода (сум)", "Остаток (сум)",
                  "Сумма покупки", "Оплачено", "Баланс по магазину", "Текущий долг (сум)"):
            self.assertEqual(classify_header(h), SH.MONEY, h)
        for h in ("Количество", "В упаковке (шт)", "Мин. остаток", "Остаток", "Количество расхода"):
            self.assertEqual(classify_header(h), SH.QTY, h)
        for h in ("Магазин", "Статус", "Наименование товара", "Ед. изм.", "Категория", "Мастера", "Ответственные",
                  "Примечание", "Тип"):
            self.assertEqual(classify_header(h), SH.TEXT, h)
        self.assertEqual(SH.serial_to_iso(46372), "2026-12-16")

    def test_mobax_e3_46372_repaired_to_16_12_2026(self):
        book = legacy_book()
        client = SheetsClient.from_spreadsheet(book, TZ)
        self.assertEqual(shown(book, SD.SUMMARY_TAB, 2, 4), "46,372 uzs")           # the bug, reproduced
        res = run(repair_all_sheets_data_integrity(client))
        self.assertEqual(shown(book, SD.SUMMARY_TAB, 2, 4), "16.12.2026")
        self.assertEqual(value(book, SD.SUMMARY_TAB, 2, 4), 46372)                  # a real date serial
        sid = tab(book, SD.SUMMARY_TAB).id
        date_reqs = [r["repeatCell"] for r in book.requests if "repeatCell" in r
                     and r["repeatCell"]["range"]["sheetId"] == sid
                     and r["repeatCell"]["cell"]["userEnteredFormat"]["numberFormat"] == DATE_F]
        self.assertTrue(any(g["range"]["startColumnIndex"] <= 4 < g["range"]["endColumnIndex"]
                            and g["range"]["startRowIndex"] <= 2 < g["range"]["endRowIndex"] for g in date_reqs))
        self.assertTrue(any(g["range"]["startColumnIndex"] <= 6 < g["range"]["endColumnIndex"] for g in date_reqs))
        self.assertEqual(fmt(book, SD.SUMMARY_TAB, 2, 4), DATE_F)
        # 💵 «1,500,000 uzs» text -> number; ledger «46,372 uzs» date / «500,000 uzs» money
        self.assertEqual(value(book, SD.SUMMARY_TAB, 2, 3), 1500000)
        self.assertEqual(shown(book, SD.LEDGER_TAB, 1, 0), "16.12.2026")
        self.assertEqual(value(book, SD.LEDGER_TAB, 1, 3), 500000)
        self.assertGreaterEqual(res["dates"], 2)
        self.assertGreaterEqual(res["money"], 2)
        # ♻️ idempotent: nothing more to rewrite
        again = run(repair_all_sheets_data_integrity(client))
        self.assertEqual((again["dates"], again["money"], again["healed"]), (0, 0, 0))

    def test_text_46372_uzs_in_e3_and_missing_column_and_table(self):
        book = legacy_book()
        s = tab(book, SD.SUMMARY_TAB)
        s.grid[2][4] = "46,372 uzs"
        s.grid[0][6] = ""                                  # «Дата последнего закрытия» header lost
        book.tables[s.id][0]["range"]["endRowIndex"] = 2   # Table1 does not cover row 3
        client = SheetsClient.from_spreadsheet(book, TZ)
        run(repair_all_sheets_data_integrity(client))
        self.assertEqual(shown(book, SD.SUMMARY_TAB, 2, 4), "16.12.2026")
        self.assertEqual(s.grid[0][6], "Дата последнего закрытия")
        self.assertEqual(fmt(book, SD.SUMMARY_TAB, 2, 6), DATE_F)
        self.assertGreaterEqual(book.tables[s.id][0]["range"]["endRowIndex"], 3)

    def test_column_shift_is_reported_never_overwritten(self):
        book = legacy_book()
        s = tab(book, SD.SUMMARY_TAB)
        s.grid[0][4] = "Комментарий"                       # someone moved a column
        res = run(enforce_all_sheets_column_formats(SheetsClient.from_spreadsheet(book, TZ)))
        self.assertTrue(any("ustun siljishi" in w for w in res["warnings"]))
        self.assertEqual(s.grid[0][4], "Комментарий")

    def test_one_rejected_request_does_not_block_the_rest(self):
        class Picky(Book):
            def batch_update(self, body):
                if any("updateTable" in r for r in body.get("requests", [])):
                    raise RuntimeError("APIError [400]: table column type")
                return super().batch_update(body)
        book = legacy_book()
        book.__class__ = Picky
        s = tab(book, SD.SUMMARY_TAB)
        book.tables[s.id][0]["range"]["endRowIndex"] = 2
        client = SheetsClient.from_spreadsheet(book, TZ)
        run(repair_all_sheets_data_integrity(client))
        self.assertEqual(shown(book, SD.SUMMARY_TAB, 2, 4), "16.12.2026")      # formats still applied
        self.assertEqual(len(client.schema._rejected), 1)
        n = len(book.requests)
        run(enforce_all_sheets_column_formats(client))
        self.assertFalse(any("updateTable" in r for r in book.requests[n:]))    # not retried

    def test_text_format_never_on_formula_columns(self):
        book = Book()
        client, debts = None, None
        with tempfile.TemporaryDirectory() as tmp:
            client, debts = make_debts(tmp, book)
            run(debts.purchase(D1, "Мобах", "profil", 100_000, "Ali"))
            s, led = tab(book, SD.SUMMARY_TAB), tab(book, SD.LEDGER_TAB)
            for t, c in ((s, 5), (led, 6), (led, 5)):
                self.assertNotEqual((book.cell_fmt(t.id, 1, c) or {}).get("type"), "TEXT", (t.title, c))
            self.assertEqual(fmt(book, SD.SUMMARY_TAB, 1, 0), {"type": "TEXT"})          # «Магазин»
            row = next(i for i, r in summary_rows(book) if r[0] == "Мобах")
            self.assertEqual(value(book, SD.SUMMARY_TAB, row, 5), "Долг")              # formula, not text


# ============================== 2) unified pipeline ==============================
class Pipeline(unittest.TestCase):
    def test_dashboard_bot_ai_seven_stores(self):
        book = Book()
        with tempfile.TemporaryDirectory() as tmp:
            client, debts = make_debts(tmp, book)
            # inherited money format on the whole summary (the root cause in production)
            book.rule(tab(book, SD.SUMMARY_TAB).id, 1, 1000, 1, 7, dict(MONEY_F))
            run(repair_all_sheets_data_integrity(client))
            user = admin()
            svc = EntryService(debts=debts, settings=settings())
            a = v36.agent(debts)

            def dashboard(body):
                res = run(svc.submit(user, dict(body, confirmed_000=True), "uz"))
                self.assertTrue(res.get("ok", True), res)
                assert_sheet_integrity(self, book, debts)

            def ai(tool, args):
                c = v36.ctx(user)
                run(a.run_tool(tool, args, c))
                self.assertTrue(c.drafts, (tool, args, c.picks))
                run(ai_confirm.run_confirmed(c.drafts[0], T, user, debts=debts, settings=settings()))
                assert_sheet_integrity(self, book, debts)

            def bot_pay(store, amount):
                msg = base.Msg()
                run(debt_manage._pay_draft(msg, T, user, debts, store, amount, settings()))
                d = DRAFTS.take(base.draft_of(msg.answers[-1].kb))
                run(ai_confirm.run_confirmed(d, T, user, debts=debts, settings=settings()))
                assert_sheet_integrity(self, book, debts)

            def bot_purchase(store, amount, desc):
                d = Draft(id="b1", user_id=user.id, kind="debt_purchase", source="bot", card="",
                          payload={"store": store, "amount": amount, "description": desc, "iso": D2.isoformat()})
                run(ai_confirm.run_confirmed(d, T, user, debts=debts, settings=settings()))
                assert_sheet_integrity(self, book, debts)

            # 🏪 Рустам докон: Dashboard xarid -> 🔘 bot qisman to'lov -> 🤖 AI xarid
            dashboard({"kind": "debt_purchase", "store": "Rustam dokon", "amount": "1200000", "note": "profil",
                       "date": D1.isoformat()})
            bot_pay("Рустам докон", 500_000)
            ai("draft_store_purchase", {"store": "Рустам до'кон", "amount": "300000"})
            # 🏪 Корасарой: 🤖 AI xarid -> Dashboard to'liq yopish (Закрыт + sana)
            ai("draft_store_purchase", {"store": "Qorasaroy", "amount": "800000"})
            dashboard({"kind": "debt_pay", "store": "Корасарой", "amount": "full", "date": D3.isoformat()})
            # 🏪 Мобах: 🔘 bot xarid («Mobaks») -> 🤖 AI to'lov -> Dashboard yangi xarid (qarz qayta ochiladi)
            bot_purchase("Mobaks", 2_000_000, "DSP")
            ai("draft_store_payment", {"store": "Мобах", "amount": "2000000"})
            dashboard({"kind": "debt_purchase", "store": "Мобах", "amount": "350000", "date": D3.isoformat()})
            # 🆕 7-do'kon: Dashboard (yangi) -> 🤖 AI xarid -> 🔘 bot qisman to'lov
            dashboard({"kind": "debt_purchase", "store": NEW7, "amount": "640000", "note": "kley",
                       "date": D2.isoformat(), "new_party": True})
            ai("draft_store_purchase", {"store": "yangi stroy market", "amount": "160000"})
            bot_pay(NEW7, 250_000)

            names = [r[0] for _i, r in summary_rows(book)]
            from app.services.resolve import FOOD_STORE
            # v38: «Баланс магазинов» — faqat faol do'konlar (kanoniklar va 🥗 reyestrda / tanlovda qoladi)
            self.assertEqual(sorted(map(store_key, names)),
                             sorted(map(store_key, ["Рустам докон", "Корасарой", "Мобах", NEW7])))
            for c in list(CANONICAL_STORES) + [FOOD_STORE]:
                self.assertIn(store_key(c), {store_key(x) for x in run(debts.stores())}, c)
            want = {"Рустам докон": 1_000_000, "Корасарой": 0, "Мобах": 350_000, NEW7: 550_000}
            for store, debt in want.items():
                self.assertLess(abs(run(debts.balance(store)).debt - debt), 1, store)
            rows = dict((r[0], i) for i, r in summary_rows(book))
            s = SD.SUMMARY_TAB

            def last_op(store):          # undated AI drafts use «today»: derive from SQLite, not the calendar
                days = [e.day for e in run(debts.entries(store))]
                return date.fromisoformat(max(days)).strftime("%d.%m.%Y")
            self.assertEqual(shown(book, s, rows["Корасарой"], 4), last_op("Корасарой"))   # Последняя операция
            self.assertEqual(shown(book, s, rows["Корасарой"], 6), "16.12.2026")      # закрытие
            self.assertEqual(value(book, s, rows["Корасарой"], 5), "Оплачено")
            self.assertEqual((value(book, s, rows["Мобах"], 5), shown(book, s, rows["Мобах"], 6)), ("Долг", ""))
            self.assertEqual(shown(book, s, rows["Мобах"], 4), last_op("Мобах"))
            self.assertEqual(shown(book, s, rows[NEW7], 3), "550,000 uzs")
            led = tab(book, SD.LEDGER_TAB)
            last = max(i for i, r in enumerate(led.grid) if any(str(x).strip() for x in r)) + 1
            self.assertGreaterEqual(book.tables[led.id][0]["range"]["endRowIndex"] if led.id in book.tables
                                    else last, last)

    def test_post_write_guard_heals_uzs_dates(self):
        """A date stored as TEXT «46,372 uzs» cannot be fixed by a format: the read-back guard rewrites it."""
        book = Book()
        with tempfile.TemporaryDirectory() as tmp:
            client, debts = make_debts(tmp, book)
            run(debts.purchase(D3, "Фурнимакс", "petlya", 300_000, "Ali"))
            led, s = tab(book, SD.LEDGER_TAB), tab(book, SD.SUMMARY_TAB)
            r = next(i for i, x in enumerate(led.grid) if i > 0 and x and x[1] == "Фурнимакс")
            led.grid[r][0] = Lit("46,372 uzs")                                   # corruption: text date
            row = next(i for i, x in enumerate(s.grid) if i > 0 and x and x[0] == "Фурнимакс")
            book.rule(s.id, row, row + 1, 4, 7, dict(MONEY_F))                    # corruption: money format
            self.assertEqual(shown(book, SD.LEDGER_TAB, r, 0), "46,372 uzs")
            healed = client.schema.stats["healed"]
            run(debts.pay(D3, "Фурнимакс", 300_000, "Ali"))                      # closes the cycle: writes row r
            self.assertEqual(shown(book, SD.LEDGER_TAB, r, 0), "16.12.2026")
            self.assertEqual(value(book, SD.LEDGER_TAB, r, 0), 46372)             # real date, not text
            self.assertGreater(client.schema.stats["healed"], healed)
            self.assertEqual(shown(book, SD.SUMMARY_TAB, row, 4), "16.12.2026")
            self.assertEqual(shown(book, SD.SUMMARY_TAB, row, 6), "16.12.2026")
            assert_sheet_integrity(self, book, debts)

    def test_every_client_write_is_enforced(self):
        """Any write through SheetsClient.run re-asserts the schema formats of the tab it touched."""
        book = Book()
        with tempfile.TemporaryDirectory() as tmp:
            client, debts = make_debts(tmp, book)
            s = tab(book, SD.SUMMARY_TAB)
            book.rule(s.id, 1, 1000, 0, 7, dict(MONEY_F))                         # everything «uzs»
            before = client.schema.stats["enforced"]
            run(client.run(lambda: client.spreadsheet.worksheet(SD.SUMMARY_TAB).update(
                [["Тест"]], "A40", value_input_option="USER_ENTERED")))
            self.assertEqual(client.schema.stats["enforced"], before + 1)
            self.assertEqual(fmt(book, SD.SUMMARY_TAB, 5, 4), DATE_F)
            self.assertEqual(fmt(book, SD.SUMMARY_TAB, 5, 6), DATE_F)
            self.assertEqual(fmt(book, SD.SUMMARY_TAB, 5, 1), MONEY_F)
            self.assertEqual(fmt(book, SD.SUMMARY_TAB, 5, 0), {"type": "TEXT"})
            run(client.run(lambda: client.spreadsheet.worksheet(SD.SUMMARY_TAB).get_all_values()))
            self.assertEqual(client.schema.stats["enforced"], before + 1)             # reads cost nothing

    def test_duplicate_summary_row_is_collapsed_on_write(self):
        book = Book()
        with tempfile.TemporaryDirectory() as tmp:
            client, debts = make_debts(tmp, book)
            run(debts.purchase(D1, "Алкан Гроуп", "x", 100_000, "Ali"))
            s = tab(book, SD.SUMMARY_TAB)
            sr = len([r for r in s.grid if r and str(r[0]).strip()]) + 1
            run(client.run(s.update, [["Алкан Гроуп"]], f"A{sr}", value_input_option="USER_ENTERED"))
            run(debts.purchase(D2, "Alkan Group", "y", 50_000, "Ali"))
            self.assertEqual(sum(1 for _i, r in summary_rows(book) if store_key(r[0]) == store_key("Алкан Гроуп")), 1)
            assert_sheet_integrity(self, book, debts)


# ============================== 3) Kirim / Chiqim / Oziq-ovqat / Boshqa xarajat ==============================
IN_H = ["Дата", "Наименование товара", "Ед. изм.", "Количество", "Цена за ед. (сум)", "Общая сумма (сум)",
        "Поставщик / Примечание"]
OUT_H = ["Дата", "Наименование товара", "Количество расхода", "Заказ / Цех / На какое изделие", "Ответственный",
         "Сумма расхода (сум)"]


class Flows(unittest.TestCase):
    def _book(self):
        book = Book()
        inflow = book.seed("Приход", [IN_H, ["2026-12-01", "Петля", "шт", 10, 2000, "=D2*E2", "Akfa"]])
        outflow = book.seed("Расход", [OUT_H, ["2026-12-01", "Петля", 2, "Шкаф", "Самад уста", "=C2*E2"]])
        # template row 2 carries the WRONG formats: PASTE_FORMAT would spread «46,372 uzs» dates
        for ws in (inflow, outflow):
            book.rule(ws.id, 1, 2, 0, 7, dict(MONEY_F))
        return book

    def test_kirim_chiqim_oziq_boshqa_aligned_and_formatted(self):
        book = self._book()
        with tempfile.TemporaryDirectory() as tmp:
            client, debts = make_debts(tmp, book)
            run(enforce_all_sheets_column_formats(client))
            wh = WarehouseService(client, "Остатки и Расходы", "Приход", "Расход", "Справочник", TZ)
            rows_in = run(client.run(wh._inflow_sync, [InflowItem("Ручка 128мм", "шт", 25, 1500.0, "Мобах"),
                                                       InflowItem("Кромка 1x19", "м", 12.5, None, "Akfa")],
                                     D3.isoformat()))
            rows_out = run(client.run(wh._outflow_sync, [OutflowItem("Петля", "шт", 3, "Шкаф", "Самад уста")],
                                      D3.isoformat()))
            other = OtherExpensesService(client, "Прочие расходы", TZ)
            run(other.add(D3, "Transport", "taksi", 50_000, "Ali"))
            run(debts.purchase(D3, "Озиқ-овқат", "non, choy", 150_000, "Ali"))          # 🥗 Oziq-ovqat

            # 📥 Kirim: aligned under headers, formats from SCHEMA (not the pasted template)
            for r in rows_in:
                i = r - 1
                self.assertEqual(shown(book, "Приход", i, 0), "16.12.2026")
                self.assertEqual(fmt(book, "Приход", i, 0), DATE_F)
                # whole quantities «#,##0» (no «25.»); a real fraction (12.5 m) keeps «#,##0.##» on its own cell
                want = QTY_F if float(value(book, "Приход", i, 3)).is_integer() else \
                    {"type": "NUMBER", "pattern": SH.QTY_FRACTION_PATTERN}
                self.assertEqual(fmt(book, "Приход", i, 3), want)
                self.assertEqual(fmt(book, "Приход", i, 4), MONEY_F)
                self.assertEqual(fmt(book, "Приход", i, 5), MONEY_F)
                self.assertEqual(fmt(book, "Приход", i, 1), {"type": "TEXT"})
            i = rows_in[0] - 1
            self.assertEqual([value(book, "Приход", i, c) for c in (1, 2, 3, 4, 6)],
                             ["Ручка 128мм", "шт", 25, 1500, "Мобах"])
            self.assertEqual(value(book, "Приход", i, 5), 37500)                     # formula copied, not shifted
            self.assertEqual(shown(book, "Приход", i, 5), "37,500 uzs")
            self.assertEqual(shown(book, "Приход", rows_in[1] - 1, 3), "12.5")
            inflow = tab(book, "Приход")
            self.assertGreaterEqual(book.tables[inflow.id][0]["range"]["endRowIndex"], rows_in[-1])
            # 📤 Chiqim
            j = rows_out[0] - 1
            self.assertEqual(shown(book, "Расход", j, 0), "16.12.2026")
            self.assertEqual([value(book, "Расход", j, c) for c in (1, 2, 3, 4)], ["Петля", 3, "Шкаф", "Самад уста"])
            self.assertEqual((fmt(book, "Расход", j, 2), fmt(book, "Расход", j, 5)), (QTY_F, MONEY_F))
            self.assertGreaterEqual(book.tables[tab(book, "Расход").id][0]["range"]["endRowIndex"], rows_out[-1])
            # 🧾 Boshqa xarajat
            o = tab(book, "Прочие расходы")
            k = max(i for i, r in enumerate(o.grid) if any(str(x).strip() for x in r))
            self.assertEqual([shown(book, "Прочие расходы", k, c) for c in range(5)],
                             ["16.12.2026", "Transport", "taksi", "50,000 uzs", "Ali"])
            self.assertIsInstance(value(book, "Прочие расходы", k, 3), (int, float))
            self.assertEqual(fmt(book, "Прочие расходы", k, 1), {"type": "TEXT"})
            # 🥗 Oziq-ovqat: debt ledger + summary with the same guarantees
            assert_sheet_integrity(self, book, debts)
            from app.services.resolve import FOOD_STORE
            self.assertLess(abs(run(debts.balance(FOOD_STORE)).debt - 150_000), 1)
            # ♻️ startup repair afterwards: nothing to fix
            res = run(repair_all_sheets_data_integrity(client))
            self.assertEqual((res["dates"], res["money"], res["healed"]), (0, 0, 0))


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]] + [a for a in sys.argv[2:]], verbosity=1)
