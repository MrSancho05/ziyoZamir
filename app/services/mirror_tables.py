"""🗄 Nomli SQLite ko'zgu jadvallar: catalog, masters, ledger_income / ledger_outgoing, store_debts, store_balances,
workers, attendance, expenses. Varaq nusxasi o'zgargan zahoti SHU tranzaksiyaning o'zida yangilanadi."""
from __future__ import annotations

import hashlib
import json
from collections import defaultdict, deque
from datetime import date
from typing import Any, Dict, List, Set

SCHEMA = """
CREATE TABLE IF NOT EXISTS catalog (
    name_key TEXT PRIMARY KEY, name TEXT NOT NULL, aliases TEXT NOT NULL DEFAULT '[]', category TEXT, ui_category TEXT,
    unit TEXT, min_norm REAL NOT NULL DEFAULT 0, pack REAL NOT NULL DEFAULT 1, stock REAL NOT NULL DEFAULT 0,
    avg_price REAL NOT NULL DEFAULT 0, value REAL NOT NULL DEFAULT 0, sheet_row INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS idx_catalog_ui ON catalog (ui_category);
CREATE TABLE IF NOT EXISTS masters (name TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS ledger_income (
    operation_id TEXT NOT NULL UNIQUE, sheet TEXT NOT NULL, sheet_row INTEGER NOT NULL, op_date TEXT, name TEXT NOT NULL,
    name_key TEXT NOT NULL, unit TEXT, qty REAL NOT NULL, price REAL, total REAL, party TEXT);
CREATE INDEX IF NOT EXISTS idx_income_date ON ledger_income (op_date);
CREATE INDEX IF NOT EXISTS idx_income_name ON ledger_income (name_key, op_date);
CREATE TABLE IF NOT EXISTS ledger_outgoing (
    operation_id TEXT NOT NULL UNIQUE, sheet TEXT NOT NULL, sheet_row INTEGER NOT NULL, op_date TEXT, name TEXT NOT NULL,
    name_key TEXT NOT NULL, unit TEXT, qty REAL NOT NULL, price REAL, total REAL, party TEXT, purpose TEXT);
CREATE INDEX IF NOT EXISTS idx_outgoing_date ON ledger_outgoing (op_date);
CREATE INDEX IF NOT EXISTS idx_outgoing_name ON ledger_outgoing (name_key, op_date);
CREATE TABLE IF NOT EXISTS store_debts (
    operation_id TEXT NOT NULL UNIQUE, sheet TEXT NOT NULL, sheet_row INTEGER NOT NULL, op_date TEXT, store TEXT NOT NULL,
    store_key TEXT NOT NULL, description TEXT, purchase REAL NOT NULL DEFAULT 0, paid REAL NOT NULL DEFAULT 0, who TEXT,
    status TEXT);
CREATE INDEX IF NOT EXISTS idx_debts_store ON store_debts (store_key, op_date);
CREATE TABLE IF NOT EXISTS store_balances (
    store_key TEXT PRIMARY KEY, store TEXT NOT NULL, purchased REAL, paid REAL, debt REAL, last_op TEXT, status TEXT,
    closed_on TEXT, sheet_row INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS workers (
    sheet TEXT NOT NULL, row_index INTEGER NOT NULL, month INTEGER NOT NULL, name TEXT NOT NULL, salary REAL, payable REAL,
    PRIMARY KEY (sheet, row_index));
CREATE TABLE IF NOT EXISTS attendance (
    sheet TEXT NOT NULL, row_index INTEGER NOT NULL, day TEXT NOT NULL, mark TEXT NOT NULL,
    PRIMARY KEY (sheet, row_index, day),
    FOREIGN KEY (sheet, row_index) REFERENCES workers (sheet, row_index) ON DELETE CASCADE);
CREATE INDEX IF NOT EXISTS idx_attendance_day ON attendance (day);
CREATE TABLE IF NOT EXISTS expenses (
    kind TEXT NOT NULL, sheet TEXT NOT NULL, sheet_row INTEGER NOT NULL, op_date TEXT NOT NULL, category TEXT,
    description TEXT, amount REAL NOT NULL, who TEXT, PRIMARY KEY (sheet, sheet_row));
CREATE INDEX IF NOT EXISTS idx_expenses_date ON expenses (op_date);
CREATE TABLE IF NOT EXISTS sheet_row_mapping (
    operation_id TEXT PRIMARY KEY, entity TEXT NOT NULL, sheet TEXT NOT NULL, sheet_row INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS user_product_stats (
    user_id INTEGER NOT NULL, product_key TEXT NOT NULL, direction TEXT NOT NULL, day TEXT NOT NULL,
    count INTEGER NOT NULL DEFAULT 0, last_used_at REAL NOT NULL, PRIMARY KEY (user_id, product_key, direction, day));
"""


def _key(s: Any) -> str:
    return " ".join(str(s or "").split()).casefold()


def _tag(sheet: str, content: tuple, n: int) -> str:
    raw = json.dumps([sheet, *content, n], ensure_ascii=False, default=str)
    return "s-" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:20]


class Projector:
    def __init__(self, db, warehouse=None, debts=None, attendance=None, other=None, shop=None) -> None:
        self.wh, self.debts, self.att, self.other, self.shop = warehouse, debts, attendance, other, shop
        db.transaction(lambda c: [c.execute(s) for s in SCHEMA.split(";\n") if s.strip()])

    def __call__(self, c: Any, titles: Set[str], group: str = "") -> None:
        wh = self.wh
        if wh is not None:
            flow_changed = {wh.inflow_tab, wh.outflow_tab, wh.inventory_tab} & titles
            if flow_changed:                                  # qoldiq — kirim va chiqim formulasi
                self._catalog(c)
            if wh.directory_tab in titles:
                self._masters(c)
            for kind, table in (("in", "ledger_income"), ("out", "ledger_outgoing")):
                base = wh.inflow_base if kind == "in" else wh.outflow_base
                for t in titles:
                    if t == base or t.startswith(base + " "):
                        self._ledger(c, kind, table, t, group)
        if self.debts is not None:
            for t in titles:
                if t.startswith("Долги магазинам"):
                    self._debts(c, t, group)
            if self.debts.summary_tab in titles or self.debts.ledger_tab in titles:
                self._balances(c)
        for t in titles:
            if self.att is not None and self._year_of(self.att, t):
                self._workers(c, t, self._year_of(self.att, t))
            if self.shop is not None and self._year_of(self.shop, t):
                self._food(c, t, self._year_of(self.shop, t))
            if self.other is not None and (t == self.other.base or t.startswith(self.other.base + " ")):
                self._other(c, t)

    @staticmethod
    def _year_of(svc: Any, title: str) -> int:
        tail = title.rsplit(" ", 1)[-1]
        return int(tail) if tail.isdigit() and len(tail) == 4 and svc.tab_name(int(tail)) == title else 0

    def _catalog(self, c: Any) -> None:
        from app.services.categories import group_key
        from app.services.i18n_names import aliases
        c.execute("DELETE FROM catalog")
        c.executemany("INSERT OR IGNORE INTO catalog VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", [
            (_key(p.name), p.name, json.dumps(aliases(p.name), ensure_ascii=False), p.category, group_key(p.category or ""),
             p.unit, p.min_stock, p.pack, p.stock, p.avg_price, p.value, p.row) for p in self.wh._read_catalog()])

    def _masters(self, c: Any) -> None:
        from app.services.warehouse import MASTER
        c.execute("DELETE FROM masters")
        c.executemany("INSERT OR IGNORE INTO masters VALUES (?)", [(n,) for n in self.wh._read_directory().get(MASTER, [])])

    def _ids(self, c: Any, table: str, sheet: str, contents: List[tuple], columns: str, group: str) -> List[str]:
        """Barqaror operation_id: mazmuni o'zgarmagan qator (joyi siljisa ham) o'z ID sini saqlaydi."""
        old: Dict[tuple, deque] = defaultdict(deque)
        for r in c.execute(f"SELECT operation_id, {columns} FROM {table} WHERE sheet = ? ORDER BY sheet_row", (sheet,)):
            old[tuple(r)[1:]].append(r[0])
        first, taken, out, seen, fresh = not old, set(), [], defaultdict(int), 0
        for x in contents:
            if old.get(x):
                op = old[x].popleft()
            elif group and not first:
                op, fresh = f"{group}:{table[:9]}:{fresh}", fresh + 1
                while op in taken or c.execute(f"SELECT 1 FROM {table} WHERE operation_id = ?", (op,)).fetchone():
                    op, fresh = f"{group}:{table[:9]}:{fresh}", fresh + 1
            else:
                op = _tag(sheet, x, seen[x])
                while op in taken:
                    seen[x] += 1
                    op = _tag(sheet, x, seen[x])
            taken.add(op)
            out.append(op)
        return out

    def _map(self, c: Any, entity: str, sheet: str, ids: List[str], rows: List[int]) -> None:
        c.execute("DELETE FROM sheet_row_mapping WHERE entity = ? AND sheet = ?", (entity, sheet))
        c.executemany("INSERT OR REPLACE INTO sheet_row_mapping VALUES (?, ?, ?, ?)",
                      [(i, entity, sheet, r) for i, r in zip(ids, rows)])

    def _ledger(self, c: Any, kind: str, table: str, sheet: str, group: str) -> None:
        es = self.wh._entries_sync(kind, sheet)
        rows = [(e.day.isoformat() if e.day else None, e.name, float(e.qty), e.party or "") for e in es]
        ids = self._ids(c, table, sheet, rows, "op_date, name, qty, party", group)
        c.execute(f"DELETE FROM {table} WHERE sheet = ?", (sheet,))
        extra = kind == "out"
        c.executemany(f"INSERT INTO {table} VALUES ({', '.join('?' * (12 if extra else 11))})", [
            (i, sheet, e.row, d, n, _key(n), e.unit, q, e.price, e.total, p) + ((e.purpose,) if extra else ())
            for i, e, (d, n, q, p) in zip(ids, es, rows)])
        self._map(c, table, sheet, ids, [e.row for e in es])

    def _debts(self, c: Any, sheet: str, group: str) -> None:
        d = self.debts
        vals = d._values(d._sheets.spreadsheet.worksheet(sheet))
        keep, where = [], []
        for i, r in enumerate(vals[1:], start=2):
            r = list(r) + [""] * (9 - len(r))
            if str(r[1]).strip():
                keep.append((d._cell_day(r[0]), str(r[1]).strip(), str(r[2]).strip(), d._num(r[3]), d._num(r[4]),
                             str(r[7]), str(r[8])))
                where.append(i)
        ids = self._ids(c, "store_debts", sheet, [x[:5] for x in keep], "op_date, store, description, purchase, paid", group)
        c.execute("DELETE FROM store_debts WHERE sheet = ?", (sheet,))
        c.executemany("INSERT INTO store_debts VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", [
            (i, sheet, w, x[0], x[1], _key(x[1]), x[2], x[3], x[4], x[5], x[6]) for i, w, x in zip(ids, where, keep)])
        self._map(c, "store_debts", sheet, ids, where)

    def _balances(self, c: Any) -> None:
        d = self.debts
        c.execute("DELETE FROM store_balances")
        ws = d._sheets.spreadsheet.sheet(d.summary_tab)
        if ws is None:
            return
        for i, r in enumerate(ws.rect(0, None, 0, 7, "UNFORMATTED")[1:], start=2):
            r = list(r) + [""] * (7 - len(r))
            if str(r[0]).strip():
                c.execute("INSERT OR REPLACE INTO store_balances VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", (
                    _key(r[0]), str(r[0]).strip(), d._num(r[1]), d._num(r[2]), d._num(r[3]),
                    d._cell_day(r[4]) if r[4] else "", str(r[5]), d._cell_day(r[6]) if r[6] else "", i))

    def _workers(self, c: Any, sheet: str, year: int) -> None:
        from app.services.attendance_grid import find_blocks
        a = self.att
        vals = a._sheets.spreadsheet.worksheet(sheet).get_all_values()
        c.execute("DELETE FROM workers WHERE sheet = ?", (sheet,))
        for b in [b for b in find_blocks(vals) if b.month]:
            sc, pc = a._money_cols(vals, b)
            pay = a._salaries(vals, b.grid, pc) if pc is not None else {}
            sal = a._salaries(vals, b.grid, sc) if sc is not None else {}
            for w in a._workers(b):
                c.execute("INSERT OR REPLACE INTO workers VALUES (?, ?, ?, ?, ?, ?)",
                          (sheet, w.row, b.month, w.name, sal.get(w.row), pay.get(w.row)))
                for d, mark in w.marks.items():
                    try:
                        day = date(year, b.month, d).isoformat()
                    except ValueError:
                        continue
                    c.execute("INSERT OR REPLACE INTO attendance VALUES (?, ?, ?, ?)", (sheet, w.row, day, str(mark)))

    def _food(self, c: Any, sheet: str, year: int) -> None:
        from app.services.shop_grid import block_amount, find_shop_blocks
        s = self.shop
        c.execute("DELETE FROM expenses WHERE sheet = ?", (sheet,))
        for b in [b for b in find_shop_blocks(s._sheets.spreadsheet.worksheet(sheet).get_all_values()) if b.month]:
            for d, row in b.day_rows.items():
                amount = block_amount(b, d)
                if amount:
                    try:
                        day = date(year, b.month, d).isoformat()
                    except ValueError:
                        continue
                    c.execute("INSERT OR REPLACE INTO expenses VALUES ('food', ?, ?, ?, 'Озиқ-овқат', '', ?, '')",
                              (sheet, row, day, amount))

    def _other(self, c: Any, sheet: str) -> None:
        c.execute("DELETE FROM expenses WHERE sheet = ?", (sheet,))
        c.executemany("INSERT OR REPLACE INTO expenses VALUES ('other', ?, ?, ?, ?, ?, ?, ?)", [
            (sheet, r.row, r.day.isoformat(), r.category, r.description, r.amount, r.who) for r in self.other._read_one(sheet)])
