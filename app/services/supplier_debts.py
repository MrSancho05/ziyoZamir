"""💳 Do'konlarga qarz (nasiya xaridlar) — 2 ta umumiy varaq + SQLite + Jonli Dashboard.

Varaqlar (yo'q bo'lsa avtomatik yaratiladi, har do'kon uchun alohida varaq EMAS):
1. «Долги магазинам» (jurnal): Дата | Магазин | Товар / Описание | Сумма покупки | Оплачено |
   Баланс по магазину | Статус | Кто внёс. F va G — har qatorda formula (shu do'kon bo'yicha yig'ma qoldiq).
2. «Баланс магазинов» (1 do'kon — 1 qator): Магазин | Всего куплено (сум) | Всего оплачено (сум) |
   Текущий долг (сум) | Последняя операция | Статус — hammasi SUMIFS / MAXIFS formulalari.
SQLite `supplier_debts` — botning tezkor va izchil manbasi (balanslar shu yerdan). Har yozuvdan keyin cache_bus."""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import date
from typing import Any, Dict, List, Optional, Tuple

from gspread.exceptions import WorksheetNotFound
from gspread.utils import ValueInputOption, rowcol_to_a1

from app.services import cache_bus
from app.services.search import normalize
from app.services.sheets import SheetsClient
from app.storage.database import Database

logger = logging.getLogger(__name__)

LEDGER_TAB = "Долги магазинам"
SUMMARY_TAB = "Баланс магазинов"
LEDGER_HEADERS = ("Дата", "Магазин", "Товар / Описание", "Сумма покупки", "Оплачено", "Баланс по магазину",
                  "Статус", "Кто внёс")
SUMMARY_HEADERS = ("Магазин", "Всего куплено (сум)", "Всего оплачено (сум)", "Текущий долг (сум)",
                   "Последняя операция", "Статус")
SCHEMA = """
CREATE TABLE IF NOT EXISTS supplier_debts (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at  INTEGER NOT NULL,
    day         TEXT NOT NULL,
    store       TEXT NOT NULL,
    description TEXT,
    purchase    REAL NOT NULL DEFAULT 0,
    paid        REAL NOT NULL DEFAULT 0,
    who         TEXT,
    sheet_row   INTEGER
);
CREATE INDEX IF NOT EXISTS idx_supplier_debts_store ON supplier_debts (store);
"""


@dataclass
class StoreBalance:
    store: str
    purchased: float
    paid: float
    last_day: str

    @property
    def debt(self) -> float:
        return round(self.purchased - self.paid, 2)


def _key(name: str) -> str:
    return normalize(name).replace(" ", "")


class SupplierDebtService:
    def __init__(self, sheets: SheetsClient, db: Database, tz) -> None:
        self._sheets = sheets
        self._db = db
        self._tz = tz
        self._ready = False

    async def ensure(self) -> None:
        if not self._ready:
            for stmt in [s for s in SCHEMA.split(";") if s.strip()]:
                await self._db.execute(stmt)
            self._ready = True

    # ---------------- varaqlar ----------------
    def _ws(self, title: str, headers: Tuple[str, ...]):
        ss = self._sheets.spreadsheet
        try:
            return ss.worksheet(title)
        except WorksheetNotFound:
            ws = ss.add_worksheet(title, rows=1000, cols=len(headers))
            ws.update([list(headers)], f"A1:{rowcol_to_a1(1, len(headers))}", value_input_option=ValueInputOption.raw)
            try:
                requests = [
                    {"repeatCell": {"range": {"sheetId": ws.id, "startRowIndex": 0, "endRowIndex": 1},
                                    "cell": {"userEnteredFormat": {"textFormat": {"bold": True}}},
                                    "fields": "userEnteredFormat.textFormat.bold"}},
                    {"updateSheetProperties": {"properties": {"sheetId": ws.id,
                                                              "gridProperties": {"frozenRowCount": 1}},
                                               "fields": "gridProperties.frozenRowCount"}}]
                date_col = 0 if title == LEDGER_TAB else 4
                requests.append({"repeatCell": {
                    "range": {"sheetId": ws.id, "startRowIndex": 1, "startColumnIndex": date_col,
                              "endColumnIndex": date_col + 1},
                    "cell": {"userEnteredFormat": {"numberFormat": {"type": "DATE", "pattern": "dd.mm.yyyy"}}},
                    "fields": "userEnteredFormat.numberFormat"}})
                ss.batch_update({"requests": requests})
            except Exception:
                logger.warning("«%s» sarlavhasini formatlab bo'lmadi", title, exc_info=True)
            logger.info("«%s» varag'i yaratildi", title)
            return ws

    def _ensure_sheets_sync(self) -> None:
        self._ws(LEDGER_TAB, LEDGER_HEADERS)
        self._ws(SUMMARY_TAB, SUMMARY_HEADERS)

    async def ensure_sheets(self) -> None:
        await self.ensure()
        await self._sheets.run(self._ensure_sheets_sync)

    def _append_sync(self, day: date, store: str, description: str, purchase: float, paid: float, who: str) -> int:
        ledger = self._ws(LEDGER_TAB, LEDGER_HEADERS)
        values = ledger.get_all_values()
        last = max([1] + [i + 1 for i, r in enumerate(values) if i > 0 and any(str(x).strip() for x in r)])
        r = last + 1
        if ledger.row_count < r:
            ledger.add_rows(200)
        row = [day.isoformat(), store, description, purchase or 0, paid or 0,
               f"=SUMIFS($D$2:D{r},$B$2:B{r},B{r})-SUMIFS($E$2:E{r},$B$2:B{r},B{r})",
               f'=IF(F{r}>0,"Долг","Закрыт")', who]
        ledger.update([row], f"A{r}:H{r}", value_input_option=ValueInputOption.user_entered)
        # «Баланс магазинов»: do'kon qatori bo'lmasa — formulalar bilan qo'shiladi
        summary = self._ws(SUMMARY_TAB, SUMMARY_HEADERS)
        svalues = summary.get_all_values()
        if not any(_key(x[0]) == _key(store) for x in svalues[1:] if x and str(x[0]).strip()):
            sr = max([1] + [i + 1 for i, x in enumerate(svalues) if i > 0 and x and str(x[0]).strip()]) + 1
            if summary.row_count < sr:
                summary.add_rows(100)
            lt = LEDGER_TAB.replace("'", "''")
            summary.update([[store,
                             f"=SUMIFS('{lt}'!D:D,'{lt}'!B:B,A{sr})",
                             f"=SUMIFS('{lt}'!E:E,'{lt}'!B:B,A{sr})",
                             f"=B{sr}-C{sr}",
                             f"=IFERROR(MAXIFS('{lt}'!A:A,'{lt}'!B:B,A{sr}),\"\")",
                             f'=IF(D{sr}>0,"Долг","Закрыт")']],
                           f"A{sr}:F{sr}", value_input_option=ValueInputOption.user_entered)
        return r

    # ---------------- amallar ----------------
    async def canonical_store(self, name: str) -> str:
        """Mavjud do'kon nomi (katta-kichik harf, kirill/lotin farqisiz) yoki yangi nom."""
        name = " ".join(str(name or "").split())[:60]
        for b in await self.balances(include_closed=True):
            if _key(b.store) == _key(name):
                return b.store
        return name

    async def record(self, day: date, store: str, description: str, purchase: float, paid: float,
                     who: str) -> StoreBalance:
        await self.ensure()
        store = await self.canonical_store(store)
        row = None
        try:
            row = await self._sheets.run(self._append_sync, day, store, description, purchase, paid, who)
        except Exception:
            logger.exception("Qarz jurnalini Google Sheets ga yozib bo'lmadi (hech narsa saqlanmadi)")
            raise
        await self._db.execute(
            "INSERT INTO supplier_debts (created_at, day, store, description, purchase, paid, who, sheet_row) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (int(time.time()), day.isoformat(), store, description, float(purchase or 0), float(paid or 0), who, row))
        cache_bus.invalidate_all()
        return await self.balance(store)

    async def purchase(self, day: date, store: str, description: str, amount: float, who: str) -> StoreBalance:
        return await self.record(day, store, description, amount, 0, who)

    async def pay(self, day: date, store: str, amount: float, who: str, note: str = "Оплата") -> StoreBalance:
        return await self.record(day, store, note, 0, amount, who)

    async def balances(self, include_closed: bool = False) -> List[StoreBalance]:
        await self.ensure()
        rows = await self._db.fetchall(
            "SELECT store, SUM(purchase) AS p, SUM(paid) AS d, MAX(day) AS last FROM supplier_debts GROUP BY store")
        merged: Dict[str, StoreBalance] = {}
        for r in rows:
            k = _key(r["store"])
            b = merged.get(k)
            if b is None:
                merged[k] = StoreBalance(r["store"], float(r["p"] or 0), float(r["d"] or 0), r["last"] or "")
            else:
                b.purchased += float(r["p"] or 0)
                b.paid += float(r["d"] or 0)
                b.last_day = max(b.last_day, r["last"] or "")
        out = sorted(merged.values(), key=lambda b: -b.debt)
        return out if include_closed else [b for b in out if b.debt > 0.009]

    async def balance(self, store: str) -> StoreBalance:
        for b in await self.balances(include_closed=True):
            if _key(b.store) == _key(store):
                return b
        return StoreBalance(store, 0.0, 0.0, "")

    async def history(self, limit_per_store: int = 40) -> Dict[str, List[Dict[str, Any]]]:
        """📊 Dashboard drill-down: har bir do'konning yozuvlari (eng yangisi birinchi)."""
        await self.ensure()
        rows = await self._db.fetchall(
            "SELECT day, store, description, purchase, paid, who FROM supplier_debts ORDER BY day DESC, id DESC")
        out: Dict[str, List[Dict[str, Any]]] = {}
        names: Dict[str, str] = {}
        for r in rows:
            k = _key(r["store"])
            name = names.setdefault(k, r["store"])
            lst = out.setdefault(name, [])
            if len(lst) < limit_per_store:
                lst.append({"date": r["day"], "desc": r["description"] or "", "purchase": float(r["purchase"] or 0),
                            "paid": float(r["paid"] or 0), "who": r["who"] or ""})
        return out

    async def period_totals(self, start: date, end: date) -> Tuple[float, float]:
        """(davrda qarzga olingan, davrda to'langan)."""
        await self.ensure()
        r = await self._db.fetchone(
            "SELECT SUM(purchase) AS p, SUM(paid) AS d FROM supplier_debts WHERE day BETWEEN ? AND ?",
            (start.isoformat(), end.isoformat()))
        return (float(r["p"] or 0), float(r["d"] or 0)) if r else (0.0, 0.0)

    async def total_debt(self) -> Tuple[float, int]:
        open_ = await self.balances()
        return sum(b.debt for b in open_), len(open_)
