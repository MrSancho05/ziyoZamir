"""💳 Do'konlarga qarz (nasiya xaridlar) — 2 ta umumiy varaq + SQLite + Jonli Dashboard.

Varaqlar (yo'q bo'lsa avtomatik yaratiladi, har do'kon uchun alohida varaq EMAS):
1. «Долги магазинам» (jurnal): Дата | Магазин | Товар / Описание | Сумма покупки | Оплачено |
   Баланс по магазину | Статус | Кто внёс. F va G — har qatorda formula (shu do'kon bo'yicha yig'ma qoldiq).
2. «Баланс магазинов» (1 do'kon — 1 qator): Магазин | Всего куплено (сум) | Всего оплачено (сум) |
   Текущий долг (сум) | Последняя операция | Статус — hammasi SUMIFS / MAXIFS formulalari.
SQLite `supplier_debts` — botning tezkor va izchil manbasi (balanslar shu yerdan). Har yozuvdan keyin cache_bus."""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from dataclasses import asdict, dataclass
from datetime import date, timedelta
from typing import Any, Dict, List, Optional, Tuple

from gspread.exceptions import WorksheetNotFound
from gspread.utils import ValueInputOption, ValueRenderOption, rowcol_to_a1

from app.services import cache_bus
from app.services.debt_text import clean_description, split_description
from app.services.search import normalize
from app.services.sheet_rows import insert_row_by_date
from app.services.sheets import MONEY_PATTERN, SheetsClient
from app.storage.database import Database
from app.utils.formatting import format_qty, format_uzs

logger = logging.getLogger(__name__)

LEDGER_TAB = "Долги магазинам"
SUMMARY_TAB = "Баланс магазинов"
LEDGER_HEADERS = ("Дата", "Магазин", "Товар / Описание", "Сумма покупки", "Оплачено", "Баланс по магазину",
                  "Статус", "Кто внёс", "Цикл / Статус", "Кому долг")
SUMMARY_HEADERS = ("Магазин", "Всего куплено (сум)", "Всего оплачено (сум)", "Текущий долг (сум)",
                   "Последняя операция", "Статус", "Дата последнего закрытия", "Последнее описание")
PARTY_COL = LEDGER_HEADERS.index("Кому долг")            # J: qarz kimning nomiga yozilgan
DESC_COL = SUMMARY_HEADERS.index("Последнее описание")   # H: oxirgi amal nima uchun edi
GREEN = {"red": 0xD9 / 255, "green": 0xEA / 255, "blue": 0xD3 / 255}       # #D9EAD3 — yopilgan sikl
YELLOW = {"red": 1.0, "green": 0xF2 / 255, "blue": 0xCC / 255}             # #FFF2CC — qisman to'lov
CYCLE_ACTIVE = "🔴 Активный долг"
WHITE = {"red": 1.0, "green": 1.0, "blue": 1.0}                            # #FFFFFF — qayta ochilgan sikl
CYCLE_PARTIAL = "🟡 Частичная оплата"
CYCLE_PAID = "🟢 Оплачено"                         # joriy siklda xarid to'liq qoplangan (sikl hali ochiq)
CYCLE_CLOSED = "✅ Закрыт ({date})"
AUDIT_COLS = ("created_by_user_id", "created_by_name", "created_by_username", "created_by_phone")
PAY_NOTE = "To'lov"
# 🟢 Xarid paytida to'langan (naqd / karta): jurnalda faqat iz («Приход» dan hosil bo'ladi). G («Статус») da
# «Naqd · З-З-М» turadi; qarz hisobi, «Баланс магазинов» va SQLite bu qatorlarni KO'RMAYDI.
PAID_LABELS = ("Naqd", "Karta")
NO_STORE_CELL = "—"
CARRY_DESC = "Перенос долга из"                  # 📅 yangi yil: o'tgan yildan ko'chirilgan ochiq qarz


def money_format_request(sheet_id: int, start_row: int = 1, end_row: Optional[int] = None) -> Dict[str, Any]:
    """«Баланс магазинов» B:D — `#,##0" uzs"` (faqat ko'rinish: qiymat va formulalar son bo'lib qoladi)."""
    rng: Dict[str, Any] = {"sheetId": sheet_id, "startRowIndex": start_row, "startColumnIndex": 1, "endColumnIndex": 4}
    if end_row is not None:
        rng["endRowIndex"] = end_row
    return {"repeatCell": {"range": rng, "cell": {"userEnteredFormat": {"numberFormat": {"type": "NUMBER",
                                                                                       "pattern": MONEY_PATTERN}}},
                           "fields": "userEnteredFormat.numberFormat"}}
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
CREATE TABLE IF NOT EXISTS supplier_stores (
    name        TEXT PRIMARY KEY,
    created_at  INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS stores (
    name        TEXT PRIMARY KEY,
    skey        TEXT NOT NULL,
    is_default  INTEGER NOT NULL DEFAULT 0,
    priority    INTEGER NOT NULL DEFAULT 100,
    hidden      INTEGER NOT NULL DEFAULT 0,
    created_at  INTEGER NOT NULL,
    last_used   INTEGER NOT NULL DEFAULT 0
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_stores_skey ON stores (skey);
CREATE TABLE IF NOT EXISTS supplier_debts_removed (
    entry_id    INTEGER NOT NULL,
    removed_at  INTEGER NOT NULL,
    row_json    TEXT NOT NULL
);
"""
SIMILAR = 0.84                       # do'kon nomlari o'xshashligi (dublikat ogohlantirish)
RETRY_DELAYS = (0.5, 1.0, 2.0)       # ⏳ 429 / 503: qisqa eksponensial kutish (amal darajasida, idempotent)
TRANSIENT = (408, 429, 500, 502, 503, 504)
EPOCH = date(1899, 12, 30)           # Google Sheets sana seriya raqami (UNFORMATTED_VALUE) boshlanishi


class DebtSyncError(RuntimeError):
    """🔴 Google Sheets bilan sinxronlab bo'lmadi — SQLite o'zgartirilmagan (yoki orqaga qaytarilgan).
    Foydalanuvchiga «✅» o'rniga aniq xato ko'rsatiladi (ai_confirm.run_confirmed)."""

    def __init__(self, op: str, cause: Optional[BaseException] = None) -> None:
        super().__init__(f"debt sheets sync failed: {op}: {cause!r}")
        self.op = op
        self.cause = cause


def is_paid_row(row: List[Any]) -> bool:
    return len(row) > 6 and str(row[6]).split(" · ")[0].strip() in PAID_LABELS


def paid_desc(name: str, qty: float, unit: str) -> str:
    return clean_description(f"{name} — {format_qty(qty)} {unit or ''}".strip())


def _status(exc: BaseException) -> Optional[int]:
    for attr in ("code", "status_code", "status"):
        v = getattr(exc, attr, None)
        if isinstance(v, int):
            return v
    resp = getattr(exc, "response", None)
    v = getattr(resp, "status_code", None)
    return v if isinstance(v, int) else None


def _transient(exc: BaseException) -> bool:
    """429 (kvota) / 503 (vaqtincha) / tarmoq uzilishi — qayta urinish mumkin."""
    if _status(exc) in TRANSIENT:
        return True
    return isinstance(exc, (ConnectionError, TimeoutError))


@dataclass
class DebtEntry:
    """«Долги магазинам» dagi bitta yozuv (SQLite id — barqaror; sheet_row — varaqdagi qator)."""
    id: int
    day: str
    store: str
    description: str
    purchase: float
    paid: float
    who: str
    sheet_row: Optional[int]
    closed_on: str = ""                       # ✅ yopilgan sikl sanasi (bo'sh — joriy sikl)
    party: str = ""                           # 👤 qarz kimning nomiga («Асил» ...)
    source: str = ""                          # "shop" (Магазин kun summasi) / "other" (Прочие расходы) / ""

    @property
    def kind(self) -> str:
        return "purchase" if self.purchase > 0 else "payment"

    @property
    def amount(self) -> float:
        return self.purchase if self.purchase > 0 else self.paid


@dataclass
class StoreBalance:
    store: str
    purchased: float
    paid: float
    last_day: str
    last_closed: str = ""                     # «Дата последнего закрытия»
    cycle_purchased: float = 0.0              # joriy sikl (oxirgi yopilishdan keyin)
    cycle_paid: float = 0.0

    @property
    def debt(self) -> float:
        return round(self.purchased - self.paid, 2)

    @property
    def is_active(self) -> bool:
        """Haqiqiy faollik bor: Всего куплено > 0 yoki Всего оплачено > 0 (faqat reyestrdagi 0 / 0 — yo'q)."""
        return self.purchased > 0.009 or self.paid > 0.009 or bool(self.last_day)


def _ru_day(iso: str) -> str:
    try:
        y, m, d = str(iso).split("-")
        return f"{d}.{m}.{y}"
    except ValueError:
        return str(iso)


def _key(name: str) -> str:
    return normalize(name).replace(" ", "")


class SupplierDebtService:
    def __init__(self, sheets: SheetsClient, db: Database, tz) -> None:
        self._sheets = sheets
        self._db = db
        self._tz = tz
        self._ready = False

    # ---------- 📅 yil varaqlari ----------
    def _year_title(self, base: str, year: Optional[int] = None) -> str:
        fn = getattr(self._sheets, "year_title", None)
        year = year or getattr(self, "_year_override", None)         # 📅 yangi yilga o'tish paytida
        return fn(base, year) if fn is not None else base

    @property
    def ledger_tab(self) -> str:
        return self._year_title(LEDGER_TAB)

    @property
    def summary_tab(self) -> str:
        return self._year_title(SUMMARY_TAB)

    def _all_year_tabs(self) -> List[Tuple[str, Tuple[str, ...]]]:
        from datetime import datetime as _dt
        year = _dt.now(self._tz).year if self._tz else date.today().year
        out: List[Tuple[str, Tuple[str, ...]]] = []
        for base, headers in ((LEDGER_TAB, LEDGER_HEADERS), (SUMMARY_TAB, SUMMARY_HEADERS)):
            for y in range(year - 4, year + 1):
                title = self._year_title(base, y)
                if (title, headers) not in out:
                    out.append((title, headers))
        return out

    def ledger_for(self, e: "DebtEntry") -> str:
        """Yozuv o'z yili varag'ida: 2026 yozuvi — «Долги магазинам 2026» (yashirin arxiv bo'lsa ham)."""
        try:
            return self._year_title(LEDGER_TAB, int(str(e.day)[:4]))
        except ValueError:
            return self.ledger_tab

    async def ensure(self) -> None:
        if not self._ready:
            for stmt in [s for s in SCHEMA.split(";") if s.strip()]:
                await self._db.execute(stmt)
            # 🔁 sikllar: yozuv qaysi kuni yopilgan; do'kon oxirgi marta qachon 0 ga tushgan
            cols = [("supplier_debts", "closed_on"), ("supplier_stores", "last_closed")]
            cols += [("supplier_debts", c) for c in AUDIT_COLS]          # 👤 kim kiritdi (audit)
            cols.append(("supplier_debts", "tx_id"))                       # 🔗 Магазин / food_tx bilan bog'lanish
            cols.append(("supplier_debts", "party"))                       # 👤 «Кому долг»
            cols.append(("supplier_debts", "source"))                      # 🧽 ko'rinmas manba belgisi
            for table, col in cols:
                try:
                    await self._db.execute(f"ALTER TABLE {table} ADD COLUMN {col} TEXT")
                except Exception:
                    pass                                    # ustun allaqachon bor
            for r in await self._db.fetchall("SELECT id, description, source FROM supplier_debts"):
                text, source = split_description(r["description"])          # 🧽 eski yozuvlar (idempotent)
                if text != (r["description"] or "") or source and not r["source"]:
                    await self._db.execute("UPDATE supplier_debts SET description = ?, source = ? WHERE id = ?",
                                           (text, r["source"] or source, r["id"]))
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
                    {"repeatCell": {"range": {"sheetId": ws.id, "startRowIndex": 0, "endRowIndex": 1,
                                              "startColumnIndex": 0, "endColumnIndex": len(headers)},
                                    "cell": {"userEnteredFormat": {"textFormat": {"bold": True}}},
                                    "fields": "userEnteredFormat.textFormat.bold"}},
                    {"updateSheetProperties": {"properties": {"sheetId": ws.id,
                                                              "gridProperties": {"frozenRowCount": 1}},
                                               "fields": "gridProperties.frozenRowCount"}}]
                from app.services.sheet_dates import date_format_request
                requests += [date_format_request(ws.id, c) for c in self._date_cols(title)]   # 📅 dd.MM.yyyy
                from app.services.sheet_format import build_requests
                requests += build_requests(title, ws.id, [list(headers)])     # 💵 pul ustunlari: #,##0" uzs"
                ss.batch_update({"requests": requests})
            except Exception:
                logger.warning("«%s» sarlavhasini formatlab bo'lmadi", title, exc_info=True)
            logger.info("«%s» varag'i yaratildi", title)
            return ws

    def _ensure_sheets_sync(self) -> None:
        for title, headers in ((self.ledger_tab, LEDGER_HEADERS), (self.summary_tab, SUMMARY_HEADERS)):
            ws = self._ws(title, headers)
            head = (ws.get_all_values() or [[]])[0]
            missing = [(i, h) for i, h in enumerate(headers) if i >= len(head) or not str(head[i]).strip()]
            if missing:
                if ws.col_count < len(headers):
                    ws.add_cols(len(headers) - ws.col_count)
                for i, h in missing:
                    ws.update([[h]], rowcol_to_a1(1, i + 1), value_input_option=ValueInputOption.raw)

    async def ensure_sheets(self) -> None:
        await self.ensure()
        await self._sheets.run(self._ensure_sheets_sync)
        try:
            await self._sheets.run(self._upgrade_summary_sync)
        except Exception:
            logger.warning("«Баланс магазинов» formulalarini yangilab bo'lmadi", exc_info=True)
        await self.ensure_food_store()
        await self.refresh_descriptions()

    async def rename_description(self, old: str, new: str) -> int:
        """✏️ Mahsulot nomi o'zgarganda: izohi aynan shu nom bo'lgan qarz yozuvlari (varaq bilan bir xil qoida)."""
        await self.ensure()
        rows = await self._db.fetchall("SELECT id, description FROM supplier_debts")
        ids = [r["id"] for r in rows if _key(clean_description(r["description"])) == _key(clean_description(old))]
        for i in ids:
            await self._db.execute("UPDATE supplier_debts SET description = ? WHERE id = ?", (new, i))
        if ids:
            cache_bus.invalidate_all()
        return len(ids)

    async def ensure_food_store(self) -> None:
        """🥗 «Озиқ-овқат» — doimiy qarz hisobi (Баланс магазинов da alohida karta, qarz 0 bo'lsa ham)."""
        from app.services.resolve import FOOD_STORE
        if not any(_key(s) == _key(FOOD_STORE) for s in await self.stores()):
            await self.register_store(FOOD_STORE)

    def _append_sync(self, day: date, store: str, description: str, purchase: float, paid: float, who: str,
                     state: Optional[Dict[str, Any]] = None, tab: Optional[str] = None, party: str = "") -> int:
        """Jurnalga qator (USER_ENTERED, ISO sana) — sanasi bo'yicha xronologik joyiga (`insert_row_by_date`).
        `state` — qayta urinishda qator ikki marta tushmasin; o'rtaga qo'yilsa state["shift"] = (varaq, qator);
        `tab` — boshqa yil varag'i (tiklash / solishtirish), u holda «Баланс магазинов» ga tegilmaydi."""
        description = clean_description(description)
        title = tab or self.ledger_tab
        ledger = self._ws(title, LEDGER_HEADERS)
        if state is not None and state.get("row"):
            r = int(state["row"])                           # ⏳ oldingi urinishda yozilgan — takrorlanmaydi
        else:
            slot = insert_row_by_date(ledger, 0, day, lambda n: [
                day.isoformat(), store, description, purchase or 0, paid or 0,
                f"=SUMIFS($D$2:D{n},$B$2:B{n},B{n})-SUMIFS($E$2:E{n},$B$2:B{n},B{n})",
                f'=IF(F{n}>0,"Долг","Закрыт")', who, CYCLE_PARTIAL if paid and not purchase else CYCLE_ACTIVE,
                party],
                spreadsheet=self._sheets.spreadsheet, values=self._values(ledger), state=state)
            r = slot.row
            if slot.opened and state is not None:
                state["shift"] = (title, r)                 # pastdagi yozuvlarning SQLite raqami +1
            if state is not None:
                state["row"] = r
            if paid and not purchase:
                self._paint_sync(ledger, [r], YELLOW)
        if title != self.ledger_tab:
            return r
        # «Баланс магазинов»: do'kon qatori bo'lmasa — formulalar bilan qo'shiladi
        summary = self._ws(self.summary_tab, SUMMARY_HEADERS)
        svalues = summary.get_all_values()
        if not any(_key(x[0]) == _key(store) for x in svalues[1:] if x and str(x[0]).strip()):
            sr = max([1] + [i + 1 for i, x in enumerate(svalues) if i > 0 and x and str(x[0]).strip()]) + 1
            if summary.row_count < sr:
                summary.add_rows(100)
            f = self._summary_formulas(sr)
            summary.update([[store, f[1], f[2], f[3], f[4], f[5]]],
                           f"A{sr}:F{sr}", value_input_option=ValueInputOption.user_entered)
            self._format_summary_dates_sync(summary, [sr])
        return r

    # ---------------- jurnal qatorini topish / o'zgartirish (Google Sheets) ----------------
    @staticmethod
    def _num(v: Any) -> float:
        """Katak qiymati -> son. UNFORMATTED (500000) ham, ko'rinish («500,000 uzs», «500 000 сум», «1.234,5»)
        ham to'g'ri o'qiladi — avval `#,##0" uzs"` formatli qatorlar 0 deb o'qilib, topilmay qolardi."""
        if isinstance(v, bool):
            return float(v)
        if isinstance(v, (int, float)):
            return float(v)
        s = re.sub(r"uzs|so'?m|сум|сўм|[\s\u00a0]", "", str(v or ""), flags=re.I)
        if not s:
            return 0.0
        if re.fullmatch(r"-?\d{1,3}(,\d{3})+(\.\d+)?", s):
            s = s.replace(",", "")
        elif re.fullmatch(r"-?\d{1,3}(\.\d{3})+(,\d+)?", s):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", ".")
        try:
            return float(s)
        except ValueError:
            return 0.0

    @staticmethod
    def _cell_day(v: Any) -> str:
        """A katak -> ISO «YYYY-MM-DD»: seriya raqami (46000), «DD.MM.YYYY», «YYYY-MM-DD», «DD/MM/YYYY»."""
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            try:
                return (EPOCH + timedelta(days=int(v))).isoformat()
            except (OverflowError, ValueError):
                return ""
        s = str(v or "").strip()
        m = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})(?:[ T].*)?", s)
        if m:
            return f"{int(m[1]):04d}-{int(m[2]):02d}-{int(m[3]):02d}"
        m = re.fullmatch(r"(\d{1,2})[./](\d{1,2})[./](\d{4})", s)
        if m:
            return f"{int(m[3]):04d}-{int(m[2]):02d}-{int(m[1]):02d}"
        if re.fullmatch(r"\d{4,6}(\.\d+)?", s):
            return SupplierDebtService._cell_day(float(s))
        from app.services.sheet_dates import to_iso
        return to_iso(s) or s                               # «46,372 uzs» (pul formatli sana) -> ISO

    @staticmethod
    def _values(ws) -> List[List[Any]]:
        """Jurnal qiymatlari formatlanmagan holda (pul — son, sana — seriya): mos qatorni aniq topish uchun."""
        try:
            return ws.get_all_values(value_render_option=ValueRenderOption.unformatted)
        except TypeError:                                   # soddalashtirilgan / eski worksheet obyekti
            return ws.get_all_values()

    def _matches(self, row: List[Any], e: "DebtEntry") -> bool:
        """Do'kon + tur (xarid / to'lov) + summa so'mgacha aniq."""
        return (len(row) > 4 and not is_paid_row(row) and _key(row[1]) == _key(e.store)
                and abs(self._num(row[3]) - e.purchase) < 0.01
                and abs(self._num(row[4]) - e.paid) < 0.01)

    def _level(self, row: List[Any], e: "DebtEntry") -> int:
        """Moslik darajasi: 3 — sana + izoh, 2 — sana yoki izoh, 1 — faqat (do'kon, tur, summa)."""
        same_day = self._cell_day(row[0]) == e.day
        same_desc = _key(clean_description(row[2] if len(row) > 2 else "")) == _key(clean_description(e.description))
        return 3 if same_day and same_desc else (2 if same_day or same_desc else 1)

    def _locate(self, values: List[List[Any]], e: "DebtEntry", taken: Any = (), min_level: int = 1) -> Optional[int]:
        """Varaqdagi qator (1 dan), deterministik: (do'kon, tur, summa) mos kelganlar ichidan avval to'liq mos
        (sana + izoh), so'ng saqlangan qator (sheet_row), so'ng eng yuqoridagi.
        `taken` — boshqa yozuvlarga allaqachon biriktirilgan qatorlar."""
        hits = [(self._level(row, e), i + 1) for i, row in enumerate(values)
                if i > 0 and i + 1 not in taken and self._matches(row, e)]
        hits = [(lv, h) for lv, h in hits if lv >= min_level]
        if not hits:
            return None
        return max(hits, key=lambda x: (x[0], x[1] == e.sheet_row, -x[1]))[1]

    def _assign(self, values: List[List[Any]], entries: List["DebtEntry"], taken: Any = ()) -> Dict[int, int]:
        """{SQLite id: varaq qatori} — har qator faqat BITTA yozuvga. Avval hamma uchun to'liq mos qatorlar, keyin
        sana / izoh, oxirida faqat summa: bir yozuvning qatori yo'qolgan bo'lsa, u boshqa (bir xil summali)
        yozuvning qatorini «tortib olmaydi» (noto'g'ri qator o'chib ketmaydi)."""
        used = set(taken)
        out: Dict[int, int] = {}
        order = sorted(entries, key=lambda x: (x.sheet_row is None, x.id))
        for level in (3, 2, 1):
            for e in order:
                if e.id in out:
                    continue
                r = self._locate(values, e, used, level)
                if r is not None:
                    out[e.id] = r
                    used.add(r)
        return out

    def _find(self, values: List[List[Any]], e: "DebtEntry", peers: List["DebtEntry"]) -> Optional[int]:
        return self._assign(values, [e] + [p for p in peers if p.id != e.id]).get(e.id)

    def _edit_sync(self, e: "DebtEntry", day: str, desc: str, purchase: float, paid: float,
                   peers: List["DebtEntry"] = ()) -> Optional[int]:
        """✏️ Aynan o'sha qator A:E — USER_ENTERED, sana ISO «YYYY-MM-DD» (Sheets sana sifatida taniydi).
        F (Баланс по магазину) va G (Статус) formulalari o'z-o'zidan qayta hisoblanadi."""
        ledger = self._ws(self.ledger_for(e), LEDGER_HEADERS)
        r = self._find(self._values(ledger), e, list(peers))
        if r is None:
            return None
        ledger.update([[day, e.store, clean_description(desc), purchase or 0, paid or 0]], f"A{r}:E{r}",
                      value_input_option=ValueInputOption.user_entered)
        return r

    def _delete_entry_sync(self, tab: str, e: "DebtEntry", state: Dict[str, Any],
                           peers: List["DebtEntry"] = ()) -> Optional[int]:
        """🗑 Qatorni topib deleteDimension. Qayta urinishda (429/503) birinchi urinish aslida bajarilgan
        bo'lsa — qo'shni bir xil qator ikkinchi marta o'chirilmaydi (`state` — birinchi o'qish izi)."""
        ws = self._ws(tab, LEDGER_HEADERS)
        values = self._values(ws)
        if "row" in state:
            r0 = state["row"]
            if r0 is None:
                return None
            gone = len(values) == state["n"] - 1 and (values[r0 - 1] if r0 - 1 < len(values) else None) == state["next"]
            if gone:
                return r0
        r = self._find(values, e, list(peers))
        state.update(row=r, n=len(values), next=values[r] if r is not None and r < len(values) else None)
        if r is not None:
            self._delete_rows_sync(tab, LEDGER_HEADERS, [r])
        return r

    async def _run(self, op: str, fn, *args: Any, **kwargs: Any) -> Any:
        """Sheets amali: 429 / 503 / tarmoq — 0.5, 1, 2 s kutib qayta (funksiyalar idempotent). Baribir bo'lmasa —
        DebtSyncError (SQLite o'zgartirilmaydi, foydalanuvchiga aniq xabar)."""
        delays = getattr(self, "retry_delays", RETRY_DELAYS)
        for attempt in range(len(delays) + 1):
            try:
                return await self._sheets.run(fn, *args, **kwargs)
            except DebtSyncError:
                raise
            except Exception as exc:
                if attempt < len(delays) and _transient(exc):
                    logger.warning("⏳ Sheets %s: %s — %.1f s dan keyin qayta (%d)", op, exc, delays[attempt],
                                   attempt + 1)
                    await asyncio.sleep(delays[attempt])
                    continue
                logger.error("🔴 Sheets %s bajarilmadi: %r", op, exc)
                raise DebtSyncError(op, exc) from exc

    def _paint_sync(self, ws, rows: List[int], color: Dict[str, float]) -> None:
        """Qator(lar) foni: 🟢 #D9EAD3 — yopilgan, 🟡 #FFF2CC — qisman to'lov (A:I)."""
        reqs = [{"repeatCell": {"range": {"sheetId": ws.id, "startRowIndex": r - 1, "endRowIndex": r,
                                          "startColumnIndex": 0, "endColumnIndex": len(LEDGER_HEADERS)},
                                "cell": {"userEnteredFormat": {"backgroundColor": color}},
                                "fields": "userEnteredFormat.backgroundColor"}} for r in sorted(set(rows))]
        if reqs:
            try:
                self._sheets.spreadsheet.batch_update({"requests": reqs})
            except Exception:
                logger.warning("Qarz qatorlarini bo'yab bo'lmadi", exc_info=True)

    @staticmethod
    def _fill_req(sheet_id: int, rows: List[int], color: Dict[str, float], ncols: int) -> List[Dict[str, Any]]:
        return [{"repeatCell": {"range": {"sheetId": sheet_id, "startRowIndex": r - 1, "endRowIndex": r,
                                          "startColumnIndex": 0, "endColumnIndex": ncols},
                                "cell": {"userEnteredFormat": {"backgroundColor": color}},
                                "fields": "userEnteredFormat.backgroundColor"}} for r in sorted(set(rows))]

    def _recolor_sync(self, store: str, plan: List[Tuple["DebtEntry", str, Dict[str, float]]],
                      summary_color: Dict[str, float], active: bool = True) -> List[Tuple[int, int]]:
        """🎨 Joriy sikl qatorlari: holat (I) + fon; «Баланс магазинов» do'kon qatori foni. Bitta batch."""
        found: List[Tuple[int, int]] = []
        reqs: List[Dict[str, Any]] = []
        by_tab: Dict[str, list] = {}
        for item in plan:
            by_tab.setdefault(self.ledger_for(item[0]), []).append(item)
        for tab, items in by_tab.items():
            ledger = self._ws(tab, LEDGER_HEADERS)
            values = self._values(ledger)
            labels, paints = [], {}
            hit = self._assign(values, [x[0] for x in items])
            for e, label, color in items:
                r = hit.get(e.id)
                if r is None:
                    continue
                row = values[r - 1]
                if (row[8] if len(row) > 8 else "") != label:
                    labels.append({"range": f"I{r}", "values": [[label]]})
                paints.setdefault(id(color), (color, []))[1].append(r)
                if tab == self.ledger_tab:
                    found.append((e.id, r))
            if labels:
                ledger.batch_update(labels, value_input_option=ValueInputOption.raw)
            for color, rows in paints.values():
                reqs += self._fill_req(ledger.id, rows, color, len(LEDGER_HEADERS))
        try:
            sr = self._summary_row_sync(store) if active else None     # faolsiz do'kon — qator yaratilmaydi
            if sr is None:
                raise LookupError(store)
            reqs += self._fill_req(self._ws(self.summary_tab, SUMMARY_HEADERS).id, [sr], summary_color,
                                   len(SUMMARY_HEADERS))
        except LookupError:
            pass
        except Exception:
            logger.warning("«Баланс магазинов» qatorini topib bo'lmadi", exc_info=True)
        if reqs:
            try:
                self._sheets.spreadsheet.batch_update({"requests": reqs})
            except Exception:
                logger.warning("Qarz ranglarini yangilab bo'lmadi", exc_info=True)
        return found

    async def recolor(self, store: str) -> None:
        """🎨 Ranglar va holatlar qarz holatiga mos: yangi to'lanmagan — oq, qisman — #FFF2CC, to'liq — #D9EAD3.
        To'lov / yopilish o'chirilsa ham shu yerdan to'g'ri holatga qaytadi. Xato — jim (yozuv saqlangan)."""
        from app.services.debt_months import allocate, purchase_status
        try:
            entries = await self.open_entries(store)
            covered = allocate(entries)
            look = {"paid": (CYCLE_PAID, GREEN), "partial": (CYCLE_PARTIAL, YELLOW),
                    "open": (CYCLE_ACTIVE, WHITE), "payment": (CYCLE_PARTIAL, YELLOW)}
            plan = [(e, *look[purchase_status(e, covered)]) for e in entries]
            bal = await self.balance(store)
            summary = GREEN if bal.debt <= 0.009 else (YELLOW if bal.cycle_paid > 0.009 else WHITE)
            found = await self._sheets.run(self._recolor_sync, store, plan, summary, bal.is_active)
            for i, r in found:
                await self._db.execute("UPDATE supplier_debts SET sheet_row = ? WHERE id = ?", (r, i))
        except Exception:
            logger.warning("%s: qarz ranglarini yangilab bo'lmadi", store, exc_info=True)
        await self.sync_summary(store)

    async def sync_summary(self, store: str) -> Dict[str, int]:
        """🧮 Har bir o'zgarishdan keyin «Баланс магазинов» qatori: bitta qator (dublikat yo'q), B:F formulalari
        joyida (Всего куплено / оплачено / Текущий долг = B−C / Последняя операция / Статус), «Дата последнего
        закрытия» — qarz 0 bo'lsa oxirgi yopilish sanasi, aks holda bo'sh. Xato — jim (yozuv saqlangan)."""
        try:
            bal = await self.balance(store)
            if not bal.is_active:                       # 🧹 oxirgi yozuv o'chirildi — 0 uzs qator qolmaydi
                return {"pruned": await self.prune_idle_summary_rows(only=store)}
            closed = await self.last_closed(store) if bal.debt <= 0.009 else ""
            return await self._sheets.run(self._sync_summary_sync, store, bal.debt, closed,
                                          await self.last_description(store))
        except Exception:
            logger.warning("%s: «Баланс магазинов» qatorini tekshirib bo'lmadi", store, exc_info=True)
            return {}

    def _summary_formulas(self, sr: int) -> Dict[int, str]:
        lt = self.ledger_tab.replace("'", "''")
        return {1: self._sum_formula(lt, "D", sr), 2: self._sum_formula(lt, "E", sr),
                3: f"=B{sr}-C{sr}", 4: self._last_op_formula(lt, sr), 5: self._status_formula(sr)}

    async def _descriptions(self) -> Dict[str, str]:
        """{do'kon kaliti: oxirgi yozuv tavsifi} — «Последнее описание» ustuni uchun."""
        from app.services.food_report import plain_description
        out: Dict[str, str] = {}
        rows = await self._db.fetchall("SELECT store, description, purchase, paid FROM supplier_debts ORDER BY day, id")
        for r in rows:
            text = clean_description(plain_description(r["description"]))
            if not float(r["purchase"] or 0):
                text = f"{text or PAY_NOTE}: {format_uzs(float(r['paid'] or 0))}"
            out[_key(r["store"])] = (text or "Xarid")[:200]
        return out

    async def last_description(self, store: str) -> str:
        await self.ensure()
        return (await self._descriptions()).get(_key(store), "")

    async def refresh_descriptions(self) -> int:
        """🛠 Idempotent (ishga tushganda): mavjud do'kon qatorlarining «Последнее описание» ustuni to'ldiriladi."""
        await self.ensure()
        try:
            return await self._sheets.run(self._refresh_desc_sync, await self._descriptions())
        except Exception:
            logger.warning("«Последнее описание» ustunini to'ldirib bo'lmadi", exc_info=True)
            return 0

    def _refresh_desc_sync(self, want: Dict[str, str]) -> int:
        summary = self._ws(self.summary_tab, SUMMARY_HEADERS)
        data = []
        for i, row in enumerate(summary.get_all_values()[1:], start=2):
            text = want.get(_key(row[0])) if row and str(row[0]).strip() else None
            if text and (row[DESC_COL] if len(row) > DESC_COL else "") != text:
                data.append({"range": rowcol_to_a1(i, DESC_COL + 1), "values": [[text]]})
        if data:
            summary.batch_update(data, value_input_option=ValueInputOption.raw)
        return len(data)

    def _sync_summary_sync(self, store: str, debt: float, closed_iso: str, description: str = "") -> Dict[str, int]:
        from app.services.sheet_dates import to_iso
        out = {"deduped": 0, "formulas": 0, "closed": 0}
        summary = self._ws(self.summary_tab, SUMMARY_HEADERS)

        def read() -> List[List[Any]]:
            try:
                return summary.get_all_values(value_render_option=ValueRenderOption.formula)
            except TypeError:
                return summary.get_all_values()
        values = read()
        rows = [i + 1 for i, r in enumerate(values) if i > 0 and r and _key(r[0]) == _key(store)]
        if len(rows) > 1:
            out["deduped"] = self._dedupe_summary_sync(store)
            values = read()
            rows = [i + 1 for i, r in enumerate(values) if i > 0 and r and _key(r[0]) == _key(store)]
        if not rows:
            rows = [self._summary_row_sync(store)]
            values = read()
        sr = rows[0]
        row = values[sr - 1] if sr - 1 < len(values) else []
        data = []
        for c, f in self._summary_formulas(sr).items():
            cur = row[c] if c < len(row) else ""
            if cur in ("", None):                     # bo'sh katak — formula tiklanadi (qo'lda summa tegilmaydi)
                data.append({"range": rowcol_to_a1(sr, c + 1), "values": [[f]]})
        out["formulas"] = len(data)
        cur_g = row[6] if len(row) > 6 else ""
        want = closed_iso if debt <= 0.009 else ""
        have = to_iso(cur_g) if cur_g not in ("", None) else ""
        if have != want or (not want and str(cur_g).strip()):
            data.append({"range": f"G{sr}", "values": [[want]]})
            out["closed"] = 1
        if data:
            summary.batch_update(data, value_input_option=ValueInputOption.user_entered)
            self._format_summary_dates_sync(summary, [sr])
        if (row[DESC_COL] if len(row) > DESC_COL else "") != description:      # H: matn — RAW (formula emas)
            summary.update([[description]], rowcol_to_a1(sr, DESC_COL + 1), value_input_option=ValueInputOption.raw)
        return out

    async def month_debts(self, store: str):
        """📅 {(yil, oy): qolgan qarz} — joriy sikl, oyma-oy (eng eskisi birinchi)."""
        from app.services.debt_months import month_outstanding
        return month_outstanding(await self.open_entries(await self.canonical_store(store)))

    async def close_months(self, store: str, months, day: date, who: str) -> List[Tuple[Tuple[int, int], float]]:
        """💸 Tanlangan oylar qarzini yopish: har oy uchun «Оплата за MM.YYYY» to'lovi (aynan o'sha oy qoldig'i).
        Hammasi yopilsa — sikl avtomatik ✅ Закрыт. Qaytaradi: [((yil, oy), summa)]."""
        from app.services.debt_months import month_outstanding, pay_note
        store = await self.canonical_store(store)
        done = []
        for m in sorted(set(tuple(x) for x in months)):
            rest = month_outstanding(await self.open_entries(store)).get(m, 0.0)
            if rest > 0.009:
                await self.record(day, store, pay_note(*m), 0, rest, who)
                done.append((m, rest))
        return done

    def _close_sync(self, store: str, entries: List["DebtEntry"], day: date,
                    label: str = "") -> List[Tuple[int, int]]:
        """✅ Sikl yopildi: shu sikl qatorlari «✅ Закрыт (DD.MM.YYYY)» + yashil; «Баланс магазинов» G = sana.
        Qaytaradi: (entry id, varaq qatori)."""
        label = label or CYCLE_CLOSED.format(date=day.strftime("%d.%m.%Y"))
        found: List[Tuple[int, int]] = []
        by_tab: Dict[str, List["DebtEntry"]] = {}
        for e in entries:
            by_tab.setdefault(self.ledger_for(e), []).append(e)
        for tab in set(by_tab) | {self.ledger_tab}:
            ledger = self._ws(tab, LEDGER_HEADERS)
            values = self._values(ledger)
            rows = []
            hit = self._assign(values, by_tab.get(tab, []))
            for e in by_tab.get(tab, []):
                r = hit.get(e.id)
                if r is not None:
                    rows.append(r)
                    if tab == self.ledger_tab:
                        found.append((e.id, r))
            if tab == self.ledger_tab:          # 📅 o'tgan yildan ko'chirilgan qarz qatori ham yopiladi
                rows += [i + 1 for i, row in enumerate(values) if i > 0 and len(row) > 2 and _key(row[1]) == _key(store)
                         and str(row[2]).startswith(CARRY_DESC)
                         and not str(row[8] if len(row) > 8 else "").startswith(("✅", CYCLE_PAID + " ("))]
            if rows:
                ledger.batch_update([{"range": f"I{r}", "values": [[label]]} for r in rows],
                                    value_input_option=ValueInputOption.raw)
                self._paint_sync(ledger, rows, GREEN)
        sr = self._summary_row_sync(store)
        summary = self._ws(self.summary_tab, SUMMARY_HEADERS)
        summary.update([[day.isoformat()]], f"G{sr}", value_input_option=ValueInputOption.user_entered)
        self._format_summary_dates_sync(summary, [sr])
        return found

    def _reopen_sync(self, store: str, entries: List["DebtEntry"], last_closed: str) -> List[Tuple[int, int]]:
        """↩️ Yopilgan sikl bekor: qatorlar «🔴 Активный долг» (qisman to'lovlar — «🟡 Частичная оплата»),
        fon oq (#FFFFFF; qisman to'lov — sariq); «Дата последнего закрытия» = oldingi yopilish yoki bo'sh."""
        found: List[Tuple[int, int, bool]] = []
        by_tab: Dict[str, List["DebtEntry"]] = {}
        for e in entries:
            by_tab.setdefault(self.ledger_for(e), []).append(e)
        for tab, items in by_tab.items():
            ledger = self._ws(tab, LEDGER_HEADERS)
            values = self._values(ledger)
            rows: List[Tuple[int, int, bool]] = []
            hit = self._assign(values, items)
            for e in items:
                r = hit.get(e.id)
                if r is not None:
                    rows.append((e.id, r, bool(e.paid and not e.purchase)))
            if rows:
                ledger.batch_update([{"range": f"I{r}", "values": [[CYCLE_PARTIAL if pay else CYCLE_ACTIVE]]}
                                     for _i, r, pay in rows], value_input_option=ValueInputOption.raw)
                self._paint_sync(ledger, [r for _i, r, pay in rows if not pay], WHITE)
                self._paint_sync(ledger, [r for _i, r, pay in rows if pay], YELLOW)
            if tab == self.ledger_tab:
                found += rows
        sr = self._summary_row_sync(store)
        summary = self._ws(self.summary_tab, SUMMARY_HEADERS)
        summary.update([[last_closed or ""]], f"G{sr}", value_input_option=ValueInputOption.user_entered)
        self._format_summary_dates_sync(summary, [sr])
        return [(i, r) for i, r, _p in found]

    async def _reopen_if_broken(self, store: str, closed_on: str) -> int:
        """Yopilgan sikldagi yozuv o'chirilsa / o'zgartirilsa va do'kon qarzi endi 0 bo'lmasa — o'sha sikl
        to'liq qayta ochiladi (SQLite, varaq ranglari va holati, «Дата последнего закрытия», Dashboard)."""
        if not closed_on:
            return 0
        bal = await self.balance(store)
        if bal.debt <= 0.009:
            return 0
        rows = await self._db.fetchall("SELECT * FROM supplier_debts WHERE closed_on = ?", (closed_on,))
        entries = [self._entry(r) for r in rows if _key(r["store"]) == _key(store)]
        for e in entries:
            await self._db.execute("UPDATE supplier_debts SET closed_on = NULL WHERE id = ?", (e.id,))
        prev = ""
        for r in await self._db.fetchall("SELECT store, MAX(closed_on) AS c FROM supplier_debts "
                                         "WHERE closed_on IS NOT NULL GROUP BY store"):
            if _key(r["store"]) == _key(store):
                prev = r["c"] or ""
        for r in await self._db.fetchall("SELECT name FROM supplier_stores"):
            if _key(r["name"]) == _key(store):
                await self._db.execute("UPDATE supplier_stores SET last_closed = ? WHERE name = ?",
                                       (prev or None, r["name"]))
        try:
            found = await self._sheets.run(self._reopen_sync, store, entries, prev)
            for i, r in found:
                await self._db.execute("UPDATE supplier_debts SET sheet_row = ? WHERE id = ?", (r, i))
        except Exception:
            logger.exception("Qayta ochilgan siklni varaqda belgilab bo'lmadi")
        logger.info("↩️ %s: %s dagi yopilish bekor qilindi (%d ta yozuv), qarz %.0f", store, closed_on, len(entries),
                    bal.debt)
        cache_bus.invalidate_all()
        return len(entries)

    def _delete_rows_sync(self, title: str, headers: Tuple[str, ...], rows: List[int]) -> int:
        """Qatorlar butunlay o'chiriladi (deleteDimension, pastdan yuqoriga) — jadval ichida bo'sh qator qolmaydi."""
        if not rows:
            return 0
        ws = self._ws(title, headers)
        reqs = [{"deleteDimension": {"range": {"sheetId": ws.id, "dimension": "ROWS", "startIndex": r - 1,
                                               "endIndex": r}}} for r in sorted(set(rows), reverse=True)]
        self._sheets.spreadsheet.batch_update({"requests": reqs})
        return len(reqs)

    def _summary_row_sync(self, store: str) -> int:
        """«Баланс магазинов» da do'kon qatori (yo'q bo'lsa — SUMIFS formulalari bilan, qarz 0)."""
        summary = self._ws(self.summary_tab, SUMMARY_HEADERS)
        svalues = summary.get_all_values()
        for i, x in enumerate(svalues):
            if i > 0 and x and _key(x[0]) == _key(store):
                return i + 1
        sr = max([1] + [i + 1 for i, x in enumerate(svalues) if i > 0 and x and str(x[0]).strip()]) + 1
        if summary.row_count < sr:
            summary.add_rows(100)
        f = self._summary_formulas(sr)
        summary.update([[store, f[1], f[2], f[3], f[4], f[5]]],
                       f"A{sr}:F{sr}", value_input_option=ValueInputOption.user_entered)
        self._format_summary_dates_sync(summary, [sr])
        return sr

    # ---------------- 📅 sana ustunlari: hech qachon «46,372 uzs» emas ----------------
    @staticmethod
    def _date_cols(title: str) -> Tuple[int, ...]:
        """Sana ustunlari (0 dan): jurnal — A (Дата); «Баланс магазинов» — E (Последняя операция), G (закрытие)."""
        return (0,) if title.startswith(LEDGER_TAB) else (4, 6)

    @staticmethod
    def _last_op_formula(lt: str, sr: int) -> str:
        """«Последняя операция»: oxirgi yozuv sanasi (yozuv yo'q — bo'sh, 30.12.1899 emas)."""
        base = f"MAXIFS('{lt}'!A:A,'{lt}'!B:B,A{sr},'{lt}'!G:G,"
        mx = f'MAX({base}"Долг"),{base}"Закрыт"))'          # to'langan (Naqd / Karta) qatorlar kirmaydi
        return f'=IFERROR(IF({mx}=0,"",{mx}),"")'

    @staticmethod
    def _sum_formula(lt: str, col: str, sr: int) -> str:
        """Do'kon bo'yicha jami — xarid paytida to'langan (Naqd / Karta) qatorlarsiz."""
        head = f"SUMIFS('{lt}'!{col}:{col},'{lt}'!B:B,A{sr}"
        return f"={head})-{head},'{lt}'!G:G,\"Naqd*\")-{head},'{lt}'!G:G,\"Karta*\")"

    @staticmethod
    def _status_formula(sr: int) -> str:
        return f'=IF(D{sr}>0,"Долг","Оплачено")'

    def _upgrade_summary_sync(self) -> int:
        """Idempotent: avval bot yozgan eski formulalar yangisiga almashadi (qo'lda kiritilgan qiymatga tegilmaydi)."""
        ws = self._ws(self.summary_tab, SUMMARY_HEADERS)
        try:
            values = ws.get_all_values(value_render_option=ValueRenderOption.formula)
        except TypeError:
            values = ws.get_all_values()
        lt_re = r"'((?:[^']|'')+)'"
        sums = {1: "D", 2: "E"}
        data = []
        for i, row in enumerate(values[1:], start=2):
            for c, col in sums.items():
                m = re.fullmatch(rf"=SUMIFS\({lt_re}!{col}:{col},'\1'!B:B,A(\d+)\)", str(row[c] if c < len(row) else ""))
                if m:
                    data.append((i, c, self._sum_formula(m[1], col, int(m[2]))))
            m = re.match(rf"=IFERROR\((?:IF\()?MAXIFS\({lt_re}!A:A,'\1'!B:B,A(\d+)\)", str(row[4] if len(row) > 4 else ""))
            if m:
                data.append((i, 4, self._last_op_formula(m[1], int(m[2]))))
            m = re.fullmatch(r'=IF\(D(\d+)>0,"Долг","Закрыт"\)', str(row[5] if len(row) > 5 else ""))
            if m:
                data.append((i, 5, self._status_formula(int(m[1]))))
        if data:
            ws.batch_update([{"range": rowcol_to_a1(i, c + 1), "values": [[f]]} for i, c, f in data],
                            value_input_option=ValueInputOption.user_entered)
        return len(data)

    def _format_summary_dates_sync(self, ws, rows: List[int]) -> None:
        """Shu qator(lar): B:D — pul «#,##0 uzs» (qiymat son bo'lib qoladi), E va G — DATE «dd.MM.yyyy»."""
        from app.services.sheet_dates import date_format_request
        rows = sorted(set(rows))
        reqs = [date_format_request(ws.id, c, r - 1, r) for r in rows for c in (4, 6)]
        reqs += [money_format_request(ws.id, r - 1, r) for r in rows]
        if not reqs:
            return
        try:
            self._sheets.spreadsheet.batch_update({"requests": reqs})
        except Exception:
            logger.warning("«Баланс магазинов» formatini qo'yib bo'lmadi", exc_info=True)

    def _repair_dates_sync(self) -> Dict[str, int]:
        """🛠 Idempotent: «Баланс магазинов» (E, G) va «Долги магазинам» (A) dagi «46,372 uzs» / 46372 kataklari ->
        haqiqiy sana (ISO, USER_ENTERED), so'ng butun sana ustunlari DATE «dd.MM.yyyy». Formulalar tegilmaydi.
        📥 Приход / 📤 Расход «Дата» ustuni ham DATE formatiga keltiriladi."""
        from app.services.sheet_dates import date_format_request, plan_date_repairs
        out = {"fixed": 0, "formats": 0}
        reqs: List[Dict[str, Any]] = []
        for title, headers in ((self.summary_tab, SUMMARY_HEADERS), (self.ledger_tab, LEDGER_HEADERS)):
            ws = self._ws(title, headers)
            try:
                values = ws.get_all_values(value_render_option=ValueRenderOption.formula)
            except TypeError:
                values = ws.get_all_values()
            cols = self._date_cols(title)
            fixes = plan_date_repairs(values, cols)
            if fixes:
                ws.batch_update(fixes, value_input_option=ValueInputOption.user_entered)
                out["fixed"] += len(fixes)
            reqs += [date_format_request(ws.id, c) for c in cols]
        wh = getattr(self, "warehouse", None)
        for tab in (getattr(wh, "inflow_tab", None), getattr(wh, "outflow_tab", None)):
            if not tab:
                continue
            try:
                ws = self._sheets.spreadsheet.worksheet(tab)
                head = ws.get_values("A1:Z5")
            except Exception:
                continue
            for r, row in enumerate(head or []):
                c = next((i for i, h in enumerate(row) if str(h).strip().casefold() == "дата"), None)
                if c is not None:
                    reqs.append(date_format_request(ws.id, c, r + 1))
                    break
        if reqs:
            self._sheets.spreadsheet.batch_update({"requests": reqs})
            out["formats"] = len(reqs)
        return out

    async def repair_store_balance_dates(self) -> Dict[str, int]:
        """Ishga tushishda (main.py): «46,372 uzs» -> «16.12.2026». Xato — jim (keyingi ishga tushishda qayta)."""
        await self.ensure()
        try:
            res = await self._sheets.run(self._repair_dates_sync)
            logger.info("📅 Sana kataklari tuzatildi: %s", res)
            return res
        except Exception:
            logger.warning("📅 Sana kataklarini tuzatib bo'lmadi", exc_info=True)
            return {"fixed": 0, "formats": 0}

    def _rename_sync(self, old: str, new: str) -> Dict[str, int]:
        out: Dict[str, int] = {}
        for title, headers in self._all_year_tabs():        # 📅 arxiv (yashirin) yillar ham — yozuvlar topilsin
            if title not in (self.ledger_tab, self.summary_tab):
                try:
                    self._sheets.spreadsheet.worksheet(title)
                except WorksheetNotFound:
                    continue                                    # yo'q yil varag'i yaratilmaydi
            ws = self._ws(title, headers)
            col = 1 if title.startswith(LEDGER_TAB) else 0
            data = [{"range": rowcol_to_a1(i + 1, col + 1), "values": [[new]]}
                    for i, row in enumerate(ws.get_all_values()) if i > 0 and len(row) > col and _key(row[col]) == _key(old)]
            if data:
                ws.batch_update(data, value_input_option=ValueInputOption.raw)
            out[title] = len(data)
        return out

    def _store_rows_sync(self, store: str) -> Tuple[List[int], List[int]]:
        ledger = self._ws(self.ledger_tab, LEDGER_HEADERS).get_all_values()
        summary = self._ws(self.summary_tab, SUMMARY_HEADERS).get_all_values()
        return ([i + 1 for i, r in enumerate(ledger) if i > 0 and len(r) > 1 and _key(r[1]) == _key(store)],
                [i + 1 for i, r in enumerate(summary) if i > 0 and r and _key(r[0]) == _key(store)])

    # ---------------- 🔄 SQLite <-> Google Sheets solishtirish ----------------
    @property
    def _mx(self) -> asyncio.Lock:
        """Qarz yozuvlari (yozish / tahrir / o'chirish / solishtirish) navbat bilan — yarim yozilgan qator
        solishtirishda «arvoh» deb o'chirilmasin."""
        lock = self.__dict__.get("_mx_lock")
        if lock is None:
            lock = self.__dict__["_mx_lock"] = asyncio.Lock()
        return lock

    def _ledger_titles_sync(self) -> List[str]:
        """Mavjud «Долги магазинам» varaqlari (joriy + o'tgan yillar). Yo'q varaq yaratilmaydi."""
        out: List[str] = []
        for title, _h in self._all_year_tabs():
            if not title.startswith(LEDGER_TAB) or title in out:
                continue
            try:
                self._sheets.spreadsheet.worksheet(title)
            except WorksheetNotFound:
                continue
            out.append(title)
        return out

    @staticmethod
    def _debt_like(row: List[Any]) -> bool:
        """Bot yozgan qarz qatori ko'rinishi: do'kon, sana, xarid yoki to'lov summasi. Yil boshidagi
        «Перенос долга из …» (faqat varaqda bo'ladi) va bo'sh / jami qatorlar hisobga olinmaydi."""
        if (len(row) < 5 or not _key(row[1]) or is_paid_row(row)
                or str(row[2] if len(row) > 2 else "").startswith(CARRY_DESC)):
            return False
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", SupplierDebtService._cell_day(row[0])):
            return False
        return SupplierDebtService._num(row[3]) > 0.009 or SupplierDebtService._num(row[4]) > 0.009

    def _reconcile_sync(self, by_tab: Dict[str, List["DebtEntry"]], dry_run: bool) -> Dict[str, Any]:
        out: Dict[str, Any] = {"orphans": 0, "added": 0, "matched": 0, "guarded": [], "rows": [], "stores": set()}
        titles = self._ledger_titles_sync()
        for title in by_tab:
            if title not in titles:
                titles.append(title)
        for title in titles:
            entries = by_tab.get(title, [])
            ws = self._ws(title, LEDGER_HEADERS)
            values = self._values(ws)
            hit = self._assign(values, entries)                   # SQLite id -> varaq qatori (bittadan)
            taken: Dict[int, int] = {r: i for i, r in hit.items()}
            missing = [e for e in entries if e.id not in hit]
            orphans = [i + 1 for i, row in enumerate(values) if i > 0 and i + 1 not in taken and self._debt_like(row)]
            out["matched"] += len(taken)
            ids = {e.id for e in entries}
            # 🛡 SQLite bo'sh / yangidan yaratilgan bo'lsa varaq tozalab yuborilmaydi
            if orphans and (not entries or (len(orphans) > 10 and len(orphans) > len(taken))):
                logger.warning("🔄 «%s»: %d ta mos kelmagan qator — xavfsizlik uchun o'chirilmadi (SQLite: %d)",
                               title, len(orphans), len(entries))
                out["guarded"].append((title, len(orphans)))
                orphans = []
            for r in orphans:
                out["stores"].add(str(values[r - 1][1]))
            for e in missing:
                out["stores"].add(e.store)
            out["orphans"] += len(orphans)
            out["added"] += len(missing)
            if dry_run:
                continue
            if orphans:
                logger.info("🔄 «%s»: %d ta «arvoh» qator o'chirilmoqda: %s", title, len(orphans), orphans)
                self._delete_rows_sync(title, LEDGER_HEADERS, orphans)
            gone = sorted(orphans)
            for r, i in taken.items():
                shift = sum(1 for g in gone if g < r)
                out["rows"].append((i, r - shift))
            for e in sorted(missing, key=lambda x: (x.day, x.id)):
                st: Dict[str, Any] = {}
                r = self._append_sync(date.fromisoformat(e.day), e.store, e.description, e.purchase, e.paid,
                                      e.who, st, title, e.party)
                if st.get("shift"):                                # o'rtaga qo'yildi — pastdagilar suriladi
                    out["rows"] = [(i, x + 1 if i in ids and x >= r else x) for i, x in out["rows"]]
                out["rows"].append((e.id, r))
        return out

    async def reconcile_debts_with_sheets(self, dry_run: bool = False) -> Dict[str, Any]:
        """🔄 Idempotent: (1) SQLite da yo'q (o'chirilgan) qarz qatorlari varaqdan butunlay olib tashlanadi
        (deleteDimension), (2) SQLite dagi har bir yozuv varaqda bor bo'lishi ta'minlanadi (yo'q bo'lsa qo'shiladi),
        (3) sheet_row yangilanadi, holat / ranglar qayta hisoblanadi, keshlar tozalanadi.
        Ishga tushishda (main.py) va Admin «🔄 Qarzlarni sinxronlash» tugmasidan chaqiriladi."""
        await self.ensure()
        await self.pull_sheet_changes()      # avval Sheets -> SQLite: qo'lda o'chirilgan qator qayta yozilmaydi
        async with self._mx:
            entries = [self._entry(r) for r in await self._db.fetchall("SELECT * FROM supplier_debts ORDER BY id")]
            by_tab: Dict[str, List[DebtEntry]] = {}
            for e in entries:
                by_tab.setdefault(self.ledger_for(e), []).append(e)
            res = await self._run("reconcile", self._reconcile_sync, by_tab, dry_run)
            for i, r in res["rows"]:
                await self._db.execute("UPDATE supplier_debts SET sheet_row = ? WHERE id = ?", (r, i))
        if not dry_run:
            for store in sorted(res["stores"]):
                await self.recolor(store)
            cache_bus.invalidate_all()
        res["stores"] = sorted(res["stores"])
        res.pop("rows", None)
        logger.info("🔄 Qarz solishtirish: %s", res)
        return res

    # ---------------- 🔄 Google Sheets -> SQLite (qo'lda o'chirish / tahrir) ----------------
    async def pull_sheet_changes(self) -> Dict[str, int]:
        """Varaqda qo'lda o'chirilgan qarz qatori SQLite dan ham olinadi (nusxasi `supplier_debts_removed` da qoladi),
        qo'lda o'zgartirilgan sana / do'kon / izoh / summa SQLite ga ko'chiriladi; balanslar qayta hisoblanadi.
        Faqat avval varaqqa yozilgan (`sheet_row`) yozuvlarga tegiladi; yuborilmagan amallar nusxada turibdi."""
        await self.ensure()
        mirror = getattr(self._sheets, "mirror", None) if getattr(self._sheets, "is_local", False) else None
        if mirror is not None and mirror.unapplied:
            return {"removed": 0, "updated": 0}               # nusxa to'liq emas — hech narsa o'chirilmaydi
        async with self._mx:
            by_tab: Dict[str, List[DebtEntry]] = {}
            for r in await self._db.fetchall("SELECT * FROM supplier_debts ORDER BY id"):
                e = self._entry(r)
                by_tab.setdefault(self.ledger_for(e), []).append(e)
            gone, changed, rows = await self._sheets.run(self._diff_ledger_sync, by_tab)
            for e in gone:
                await self._db.execute(
                    "INSERT INTO supplier_debts_removed (entry_id, removed_at, row_json) VALUES (?, ?, ?)",
                    (e.id, int(time.time()), json.dumps(asdict(e), ensure_ascii=False)))
                await self._db.execute("DELETE FROM supplier_debts WHERE id = ?", (e.id,))
            for e, fields in changed:
                await self._db.execute(f"UPDATE supplier_debts SET {', '.join(f'{k} = ?' for k in fields)} WHERE id = ?",
                                       (*fields.values(), e.id))
            for i, r in rows:
                await self._db.execute("UPDATE supplier_debts SET sheet_row = ? WHERE id = ?", (r, i))
        stores = {e.store for e in gone} | {e.store for e, _f in changed} | \
            {f["store"] for _e, f in changed if "store" in f}
        if not stores:
            return {"removed": 0, "updated": 0}
        for e in gone + [x for x, _f in changed]:
            await self._reopen_if_broken(e.store, e.closed_on)
        for store in sorted(stores):
            await self.recolor(store)
        cache_bus.invalidate_all()
        logger.info("🔄 Qarz daftari Google Sheets bo'yicha yangilandi: %d yozuv o'chirildi, %d yozuv tahrirlandi "
                    "(%s)", len(gone), len(changed), ", ".join(sorted(stores)))
        return {"removed": len(gone), "updated": len(changed)}

    def _diff_ledger_sync(self, by_tab: Dict[str, List["DebtEntry"]]):
        gone: List[DebtEntry] = []
        changed: List[Tuple[DebtEntry, Dict[str, Any]]] = []
        rows: List[Tuple[int, int]] = []
        titles = self._ledger_titles_sync()
        for title, entries in by_tab.items():
            if title not in titles:                           # varaq yo'q / nomi o'zgargan — tegilmaydi
                continue
            values = self._values(self._ws(title, LEDGER_HEADERS))
            head = [_key(x) for x in (values[0] if values else [])]
            if len(head) < 5 or head[1] != _key(LEDGER_HEADERS[1]) or head[4] != _key(LEDGER_HEADERS[4]):
                logger.warning("🔄 «%s»: sarlavha o'zgargan — solishtirilmadi", title)
                continue
            hit = self._assign(values, entries)
            self._pair_edited(values, entries, hit)
            lost = [e for e in entries if e.id not in hit and e.sheet_row]
            if len(lost) > 5 and len(lost) > len(hit):
                logger.warning("🔄 «%s»: %d ta yozuv varaqda topilmadi — xavfsizlik uchun o'chirilmadi", title,
                               len(lost))
                lost = []
            gone += lost
            for e in entries:
                r = hit.get(e.id)
                if r is None:
                    continue
                if r != e.sheet_row:
                    rows.append((e.id, r))
                fields = self._row_changes(values[r - 1], e)
                if fields:
                    changed.append((e, fields))
        return gone, changed, rows

    def _pair_edited(self, values: List[List[Any]], entries: List["DebtEntry"], hit: Dict[int, int]) -> None:
        """Summasi yoki do'koni qo'lda o'zgartirilgan qator «o'chirilgan» hisoblanmasin: sana, do'kon, izoh, summa —
        to'rttadan kamida uchtasi (o'sha qator raqamida ikkitasi) mos kelsa, bu o'sha yozuv."""
        free = {i + 1: row for i, row in enumerate(values)
                if i > 0 and i + 1 not in hit.values() and len(row) > 4 and _key(row[1]) and not is_paid_row(row)
                and not str(row[2]).startswith(CARRY_DESC)}
        for e in entries:
            if e.id in hit or not e.sheet_row:
                continue
            best = None
            for r, row in free.items():
                score = ((self._cell_day(row[0]) == e.day) + (_key(row[1]) == _key(e.store))
                         + (_key(clean_description(row[2])) == _key(clean_description(e.description)))
                         + (abs(self._num(row[3]) - e.purchase) < 0.01 and abs(self._num(row[4]) - e.paid) < 0.01))
                rank = (score, r == e.sheet_row, -abs(r - e.sheet_row))
                if (score >= 3 or (score == 2 and r == e.sheet_row)) and (best is None or rank > best[0]):
                    best = (rank, r)
            if best is not None:
                hit[e.id] = best[1]
                free.pop(best[1])

    def _row_changes(self, row: List[Any], e: "DebtEntry") -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        day, store, desc = self._cell_day(row[0]), str(row[1]).strip(), str(row[2]).strip()
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", day) and day != e.day:
            out["day"] = day
        if store and _key(store) != _key(e.store):
            out["store"] = store
        if desc and _key(clean_description(desc)) != _key(clean_description(e.description)):
            out["description"] = clean_description(desc)
        purchase, paid = self._num(row[3]), self._num(row[4])
        if (purchase > 0.009 or paid > 0.009) and (abs(purchase - e.purchase) >= 0.01 or abs(paid - e.paid) >= 0.01):
            out.update(purchase=purchase, paid=paid)
        return out

    # ---------------- amallar ----------------
    async def canonical_store(self, name: str, new_store: bool = False) -> str:
        """Saqlangan kanonik nom (dublikat yaratilmaydi): «Mobaks» -> «Мобах», «Rustam do'kon» -> «Рустам докон».
        new_store=True — foydalanuvchi «➕ Yangi do'kon» ni tanlagan: faqat yozuvi aynan bir xil nom birlashtiriladi."""
        from app.services.resolve import FOOD_STORE, is_food
        from app.services.store_resolver import clean_name, store_key
        name = clean_name(name)
        if is_food(name):                                   # 🥗 «oziq-ovqat qarzi» -> «Озиқ-овқат» hisobi
            return FOOD_STORE
        if new_store:
            k = store_key(name)
            return next((s for s in await self.stores() if store_key(s) == k), name)
        m = await self.match_store(name)
        if m.is_known:
            return m.canonical
        if m.needs_confirm:
            return name                                     # o'rta moslik: avval foydalanuvchidan so'raladi
        exact, _similar = await self.find_store(name, include_suppliers=True)   # Справочник «Поставщики» / Приход
        return exact or name

    async def match_store(self, name: str):
        """🔍 resolve_store_name: EXACT / HIGH (jim) / MEDIUM («Balki ...?») / NEW."""
        from app.services.resolve import FOOD_STORE
        from app.services.store_resolver import resolve_store_name
        names = [s for s in await self.stores() if _key(s) != _key(FOOD_STORE)]
        return resolve_store_name(name, names)

    async def stores(self) -> List[str]:
        """Barcha do'konlar: kanonik reyestr (`stores`) + ro'yxatga olinganlar (xaridsiz ham) + jurnaldagilar."""
        await self.ensure()
        out: Dict[str, str] = {}
        hidden = set()
        for r in await self._db.fetchall("SELECT name, hidden FROM stores ORDER BY priority, name"):
            if r["hidden"]:
                hidden.add(_key(r["name"]))
                continue
            out.setdefault(_key(r["name"]), r["name"])
        for r in await self._db.fetchall("SELECT name FROM supplier_stores ORDER BY name"):
            if _key(r["name"]) not in hidden:
                out.setdefault(_key(r["name"]), r["name"])
        for r in await self._db.fetchall("SELECT DISTINCT store FROM supplier_debts"):
            out.setdefault(_key(r["store"]), r["store"])
        return list(out.values())

    async def ordered_stores(self, include_food: bool = False) -> List[str]:
        """⚡ Tezkor tanlov (Dashboard chiplari, bot tugmalari): 6 ta standart -> oxirgi ishlatilganlar -> alifbo."""
        from app.services.resolve import FOOD_STORE
        from app.services.store_resolver import order_stores
        await self.ensure()
        used: Dict[str, int] = {}
        for r in await self._db.fetchall("SELECT name, last_used FROM stores"):
            used[r["name"]] = int(r["last_used"] or 0)
        for r in await self._db.fetchall("SELECT store, MAX(created_at) AS t FROM supplier_debts GROUP BY store"):
            used[r["store"]] = max(used.get(r["store"], 0), int(r["t"] or 0))
        names = [s for s in await self.stores() if include_food or _key(s) != _key(FOOD_STORE)]
        return order_stores(names, used)

    async def _registry_add(self, name: str, is_default: bool = False, priority: int = 100) -> str:
        """Reyestrga (SQLite `stores`) — idempotent; yashirilgan bo'lsa qayta ko'rinadi. Qaytaradi: saqlangan nom."""
        from app.services.store_resolver import clean_name, store_key
        await self.ensure()
        name = clean_name(name)
        k = store_key(name)
        if not k:
            return name
        row = await self._db.fetchone("SELECT name FROM stores WHERE skey = ?", (k,))
        if row is not None:
            await self._db.execute("UPDATE stores SET hidden = 0, is_default = MAX(is_default, ?), "
                                   "priority = MIN(priority, ?) WHERE skey = ?", (int(is_default), priority, k))
            return row["name"]
        await self._db.execute("INSERT OR IGNORE INTO stores (name, skey, is_default, priority, hidden, created_at, "
                               "last_used) VALUES (?, ?, ?, ?, 0, ?, 0)",
                               (name, k, int(is_default), priority, int(time.time())))
        return name

    async def _touch_store(self, name: str) -> None:
        from app.services.store_resolver import store_key
        k = store_key(name)
        if await self._db.fetchone("SELECT 1 FROM stores WHERE skey = ?", (k,)) is None:
            await self._registry_add(name)
        await self._db.execute("UPDATE stores SET last_used = ? WHERE skey = ?", (int(time.time()), k))

    # ---------------- 🏪 6 ta kanonik do'kon + taxalluslarni birlashtirish ----------------
    def _summary_names_sync(self) -> List[str]:
        try:
            ws = self._sheets.spreadsheet.worksheet(self.summary_tab)
        except WorksheetNotFound:
            return []
        return [str(r[0]).strip() for i, r in enumerate(ws.get_all_values()) if i > 0 and r and str(r[0]).strip()]

    def _ensure_summary_rows_sync(self, names: List[str]) -> int:
        """«Баланс магазинов»: yo'q qatorlar (SUMIFS formulalari, qarz 0) — bitta o'qish bilan."""
        have = {_key(n) for n in self._summary_names_sync()}
        added = 0
        for n in names:
            if _key(n) not in have:
                self._summary_row_sync(n)
                have.add(_key(n))
                added += 1
        return added

    def _dedupe_summary_sync(self, store: str) -> int:
        """Bir do'konning ikki qatori (masalan «Mobaks» -> «Мобах» dan keyin): formula (SUMIFS) yoki bo'sh nusxa
        o'chiriladi; qo'lda kiritilgan summali qator HECH QACHON o'chirilmaydi (jami saqlanadi)."""
        ws = self._ws(self.summary_tab, SUMMARY_HEADERS)
        try:
            values = ws.get_all_values(value_render_option=ValueRenderOption.formula)
        except TypeError:
            values = ws.get_all_values()
        rows = [i + 1 for i, r in enumerate(values) if i > 0 and r and _key(r[0]) == _key(store)]
        if len(rows) < 2:
            return 0

        def manual(r: int) -> bool:
            row = values[r - 1]
            cells = [row[c] if c < len(row) else "" for c in (1, 2, 3)]
            return any(not str(v).startswith("=") and self._num(v) > 0.009 for v in cells)

        keep = next((r for r in rows if manual(r)), rows[0])
        drop = [r for r in rows if r != keep and not manual(r)]
        self._delete_rows_sync(self.summary_tab, SUMMARY_HEADERS, drop)
        return len(drop)

    async def merge_store_aliases(self) -> Dict[str, str]:
        """🔗 O'rnatilgan taxalluslar («Mobaks» / «Мобакс» -> «Мобах» ...): SQLite, «Долги магазинам»,
        «Баланс магазинов» (mavjud jami saqlanadi — qator nomi o'zgaradi, ikkinchi qator yaratilmaydi), Справочник."""
        from app.services.store_resolver import alias_of
        await self.ensure()
        names = list(await self.stores())
        try:
            names += await self._sheets.run(self._summary_names_sync)
        except Exception:
            logger.warning("«Баланс магазинов» nomlarini o'qib bo'lmadi", exc_info=True)
        done: Dict[str, str] = {}
        for n in dict.fromkeys(names):
            canon = alias_of(n)
            if not canon or n == canon or n in done:
                continue
            try:
                await self.rename_store(n, canon)
                await self._sheets.run(self._dedupe_summary_sync, canon)
                done[n] = canon
                logger.info("🔗 Do'kon taxallusi birlashtirildi: «%s» -> «%s»", n, canon)
            except Exception:
                logger.exception("«%s» ni «%s» bilan birlashtirib bo'lmadi", n, canon)
        return done

    async def seed_canonical_stores(self) -> Dict[str, Any]:
        """Ishga tushishda (idempotent): avval taxalluslar birlashtiriladi, so'ng 6 ta kanonik do'kon reyestrga
        (SQLite `stores`), «Баланс магазинов» (qarz 0 qator) va Справочник «Поставщики» ga yoziladi."""
        from app.services.store_resolver import CANONICAL_STORES
        await self.ensure()
        merged = await self.merge_store_aliases()
        hidden = {_key(r["name"]) for r in await self._db.fetchall("SELECT name FROM stores WHERE hidden = 1")}
        seeded = [n for n in CANONICAL_STORES if _key(n) not in hidden]
        for i, n in enumerate(CANONICAL_STORES):
            if _key(n) in hidden:
                continue                                    # 🗑 foydalanuvchi o'chirgan — qayta tiklanmaydi
            await self._registry_add(n, is_default=True, priority=i)
            await self._db.execute("INSERT OR IGNORE INTO supplier_stores (name, created_at) VALUES (?, ?)",
                                   (n, int(time.time())))
        added = 0                                           # 🧹 kanoniklar «Баланс магазинов» ga YOZILMAYDI
        wh = getattr(self, "warehouse", None)
        if wh is not None:
            try:
                have = {_key(x) for x in await self._sheets.run(wh._supplier_list_sync)}
                for n in seeded:
                    if _key(n) not in have:
                        await self._dir_sync("add", n)
            except Exception:
                logger.warning("Справочник «Поставщики» ni tekshirib bo'lmadi", exc_info=True)
        pruned = await self.prune_idle_summary_rows()
        if added or merged or pruned:
            cache_bus.invalidate_all()
        return {"seeded": seeded, "summary_rows": added, "merged": merged, "pruned": pruned}

    # ---------------- 🧹 «Баланс магазинов»: faqat faol do'konlar ----------------
    async def _active_keys(self) -> set:
        return {_key(b.store) for b in await self.active_balances()}

    async def prune_idle_summary_rows(self, only: Optional[str] = None) -> int:
        """🧹 Ishga tushishda va o'chirish / bekor qilishdan keyin: hech qanday yozuvi yo'q (0 uzs | 0 uzs | 0 uzs)
        do'kon qatorlari deleteDimension bilan o'chiriladi. Faol (xaridi / to'lovi bor) va yopilgan («Закрыт»,
        haqiqiy sanalar bilan) qatorlar, 🥗 «Озиқ-овқат» va qo'lda summa kiritilgan qatorlar saqlanadi.
        `only` — faqat shu do'kon qatori tekshiriladi. Xato — jim (0)."""
        await self.ensure()
        try:
            keys = await self._active_keys()
            return await self._sheets.run(self._prune_idle_sync, keys, only)
        except Exception:
            logger.warning("«Баланс магазинов»: bo'sh qatorlarni tozalab bo'lmadi", exc_info=True)
            return 0

    def _prune_idle_sync(self, active_keys: set, only: Optional[str] = None) -> int:
        from app.services.resolve import FOOD_STORE
        try:
            ws = self._sheets.spreadsheet.worksheet(self.summary_tab)
        except WorksheetNotFound:
            return 0
        try:
            formulas = ws.get_all_values(value_render_option=ValueRenderOption.formula)
        except TypeError:
            formulas = ws.get_all_values()
        try:
            shown = ws.get_all_values(value_render_option=ValueRenderOption.unformatted)
        except TypeError:
            shown = formulas
        drop: List[int] = []
        for i, row in enumerate(formulas):
            if i == 0 or not row or not str(row[0]).strip():
                continue
            k = _key(row[0])
            if (only is not None and k != _key(only)) or k in active_keys or k == _key(FOOD_STORE):
                continue
            vals = shown[i] if i < len(shown) else row
            money = [self._num(vals[c]) if c < len(vals) else 0.0 for c in (1, 2, 3)]
            manual = any(not str(row[c] if c < len(row) else "").startswith("=") and self._num(row[c]) > 0.009
                         for c in (1, 2, 3) if c < len(row))
            if manual or any(abs(v) > 0.009 for v in money):
                continue                                    # varaqda haqiqiy summa bor — tegilmaydi
            drop.append(i + 1)
        if drop:
            self._delete_rows_sync(self.summary_tab, SUMMARY_HEADERS, drop)
            logger.info("🧹 «Баланс магазинов»: %d ta faolsiz (0 uzs) qator o'chirildi", len(drop))
        return len(drop)

    async def find_store(self, name: str, include_suppliers: bool = False) -> Tuple[Optional[str], List[str]]:
        """(mos do'kon yoki None, o'xshash nomlar): kirill/lotin, qo'shimchalar («Akfa do'konidan»), prefiks va
        Levenshtein >= 0.72 (app/services/resolve.py). include_suppliers — Справочник «Поставщики» va Приход
        tarixidagi do'konlar ham (qarz yozuvi hali bo'lmasa ham o'sha nom olinadi)."""
        from app.services.resolve import FOOD_STORE, is_food, resolve
        from app.services.store_resolver import resolve_store_name
        if not _key(name):
            return None, []
        if is_food(name):                                   # 🥗 «Oziq-ovqat» / «Озиқ-овқат» / «продукты»
            return FOOD_STORE, []
        names = await self.stores()
        m = resolve_store_name(name, [n for n in names if _key(n) != _key(FOOD_STORE)])
        if m.is_known:                                      # «Mobaks» -> «Мобах», «Qorasaroy» -> «Корасарой»
            return m.canonical, [m.canonical] + m.others
        exact, similar = resolve(name, names)
        if exact or not include_suppliers:
            return exact, similar
        wh = getattr(self, "warehouse", None)
        if wh is None:
            return None, similar
        from app.services.warehouse import SUPPLIER
        return await wh.resolve_name(SUPPLIER, name)

    async def register_store(self, name: str) -> str:
        """🏪 Yangi do'kon (xaridsiz ham): SQLite reyestri + Справочник «Поставщики». «Баланс магазинов» qatori —
        faqat birinchi haqiqiy xarid / to'lovda (0 uzs «bo'sh» qatorlar yaratilmaydi)."""
        await self.ensure()
        name = await self._registry_add(name)               # 🏪 kanonik reyestr: tezkor tanlov + avtomatik moslik
        await self._db.execute("INSERT OR IGNORE INTO supplier_stores (name, created_at) VALUES (?, ?)",
                               (name, int(time.time())))
        await self._dir_sync("add", name)
        cache_bus.invalidate_all()
        return name

    async def create_store(self, raw: str) -> Tuple[str, bool]:
        """«➕ Yangi do'kon»: (saqlangan nom, avval bor edimi). Katta-kichik harf yoki lotin / kirill farqi bilan
        yozilgan mavjud do'kon o'sha nomida qoladi (nusxa ochilmaydi). Yangi nom — SQLite reyestri + Справочник
        «Поставщики» (navbat orqali Google Sheets ga); tugmalarda yuqorida turadi. ("", False) — nom yaroqsiz."""
        from app.services.resolve import FOOD_STORE, is_food
        from app.services.store_resolver import EXACT, clean_name, store_key
        from app.services.warehouse import SUPPLIER, is_no_store
        name = clean_name(raw)
        if not store_key(name) or not re.search(r"[^\W\d_]", name) or is_no_store(name):
            return "", False
        if is_food(name):
            return FOOD_STORE, True
        await self.ensure()
        m = await self.match_store(name)                     # taxalluslar: «Mobaks» -> «Мобах»
        found = m.canonical if m.level == EXACT else None
        if found is None:
            known = await self.stores()
            wh = getattr(self, "warehouse", None)
            if wh is not None and hasattr(wh, "known_names"):
                known += await wh.known_names(SUPPLIER)
            k = store_key(name)
            found = next((s for s in known if store_key(s) == k), None)
        name = await self.register_store(found or name)
        await self._touch_store(name)
        return name, found is not None

    async def _dir_sync(self, action: str, name: str, new: str = "") -> None:
        wh = getattr(self, "warehouse", None)
        if wh is None:
            return
        try:
            if action == "add":
                await wh.add_supplier_dir(name)
            elif action == "del":
                await wh.remove_supplier_dir(name)
            else:
                await wh.rename_supplier(name, new)
        except Exception:
            logger.warning("Справочник «Поставщики» / Приход ni yangilab bo'lmadi", exc_info=True)

    def _entry(self, r) -> DebtEntry:
        keys = r.keys() if hasattr(r, "keys") else []
        return DebtEntry(int(r["id"]), r["day"], r["store"], r["description"] or "", float(r["purchase"] or 0),
                         float(r["paid"] or 0), r["who"] or "", r["sheet_row"],
                         (r["closed_on"] if "closed_on" in keys else None) or "",
                         (r["party"] if "party" in keys else None) or "",
                         (r["source"] if "source" in keys else None) or "")

    async def entry(self, entry_id: int) -> Optional[DebtEntry]:
        await self.ensure()
        r = await self._db.fetchone("SELECT * FROM supplier_debts WHERE id = ?", (int(entry_id),))
        return self._entry(r) if r else None

    async def entries(self, store: str = "", day: Optional[date] = None, text: str = "", kind: str = "",
                      limit: int = 30) -> List[DebtEntry]:
        """🔎 Jurnal yozuvlari (eng yangisi birinchi): do'kon, sana, izoh matni, tur (purchase / payment)."""
        await self.ensure()
        rows = [self._entry(r) for r in await self._db.fetchall(
            "SELECT * FROM supplier_debts ORDER BY day DESC, id DESC")]
        if store:
            canon, similar = await self.find_store(store)
            keys = {_key(canon)} if canon else {_key(s) for s in similar}
            rows = [e for e in rows if _key(e.store) in keys]
        if day is not None:
            rows = [e for e in rows if e.day == day.isoformat()]
        if text:
            q = normalize(text)
            rows = [e for e in rows if q in normalize(e.description)]
        if kind in ("purchase", "payment"):
            rows = [e for e in rows if e.kind == kind]
        return rows[:limit]

    async def edit_entry(self, entry_id: int, amount: Optional[float] = None, description: Optional[str] = None,
                         day: Optional[date] = None) -> DebtEntry:
        """✏️ Xarid / to'lov yozuvini tahrirlash: varaq qatori (balans formulalari qayta hisoblanadi) + SQLite."""
        e = await self.entry(entry_id)
        if e is None:
            raise LookupError(entry_id)
        purchase, paid = e.purchase, e.paid
        if amount is not None:
            if e.kind == "purchase":
                purchase = float(amount)
            else:
                paid = float(amount)
        desc, source = (e.description, "") if description is None else split_description(description)
        iso = e.day if day is None else day.isoformat()
        async with self._mx:
            await self._edit_locked(e, iso, desc, purchase, paid)
            if source and source != e.source:
                await self._db.execute("UPDATE supplier_debts SET source = ? WHERE id = ?", (source, e.id))
        await self._reopen_if_broken(e.store, e.closed_on)     # ✏️ yopilgan siklni buzgan bo'lsa — qayta ochiladi
        await self._settle(e.store, day or date.fromisoformat(e.day))
        cache_bus.invalidate_all()
        from app.services import audit_trail
        await audit_trail.log("debt_edit", e.store, {"id": e.id, "date": iso, "description": desc,
                                                     "old": e.amount, "purchase": purchase, "paid": paid})
        return await self.entry(e.id)

    async def _peers(self, e: "DebtEntry") -> List["DebtEntry"]:
        """Shu varaqdagi shu do'konning boshqa yozuvlari (qator ularniki bo'lsa — tegilmaydi)."""
        tab = self.ledger_for(e)
        return [x for x in (self._entry(r) for r in await self._db.fetchall("SELECT * FROM supplier_debts"))
                if x.id != e.id and _key(x.store) == _key(e.store) and self.ledger_for(x) == tab]

    async def _edit_locked(self, e: "DebtEntry", iso: str, desc: str, purchase: float, paid: float) -> None:
        # 1) Google Sheets — aynan o'sha qator (topilmasa — varaqda yo'q edi: shu yozuv qayta qo'shiladi)
        row = await self._run("edit", self._edit_sync, e, iso, desc, purchase, paid, await self._peers(e))
        if row is None:
            logger.warning("«%s» da #%s yozuv topilmadi — varaqqa qayta yozildi", self.ledger_for(e), e.id)
            st: Dict[str, Any] = {}
            row = await self._run("edit", self._append_sync, date.fromisoformat(iso), e.store, desc, purchase, paid,
                                  e.who, st, self.ledger_for(e), e.party)
            await self._after_sheet_insert(st)
        # 2) SQLite — xato bo'lsa varaq eski qiymatlarga qaytariladi (ikkala manba bir xil qoladi)
        try:
            await self._db.execute(
                "UPDATE supplier_debts SET day = ?, description = ?, purchase = ?, paid = ?, sheet_row = ? "
                "WHERE id = ?", (iso, desc, purchase, paid, row, e.id))
        except Exception:
            moved = DebtEntry(e.id, iso, e.store, desc, purchase, paid, e.who, row, e.closed_on)
            try:
                await self._run("edit-rollback", self._edit_sync, moved, e.day, e.description, e.purchase, e.paid)
            except Exception:
                logger.exception("✏️ #%s: varaqni orqaga qaytarib bo'lmadi (solishtirish tuzatadi)", e.id)
            raise

    async def _settle(self, store: str, day: date) -> None:
        """Tahrir / o'chirishdan keyin: qarz 0 ga tushgan bo'lsa — sikl yopiladi; ranglar qayta hisoblanadi."""
        try:
            bal = await self.balance(store)
            if bal.debt <= 0.009 and (bal.cycle_purchased > 0.009 or bal.cycle_paid > 0.009):
                await self.close_cycle(store, day)
        except Exception:
            logger.warning("%s: siklni tekshirib bo'lmadi", store, exc_info=True)
        await self.recolor(store)

    async def _after_sheet_insert(self, state: Dict[str, Any], skip: Any = None) -> None:
        """📅 Qator o'rtaga qo'yildi: undan pastdagi yozuvlarning SQLite dagi qator raqami +1 (id lar o'zgarmaydi)."""
        if not state.get("shift"):
            return
        tab, row = state["shift"]
        for x in await self._db.fetchall("SELECT * FROM supplier_debts WHERE sheet_row >= ?", (row,)):
            e = self._entry(x)
            if e.id != skip and self.ledger_for(e) == tab:
                await self._db.execute("UPDATE supplier_debts SET sheet_row = sheet_row + 1 WHERE id = ?", (e.id,))

    async def _after_sheet_delete(self, rows: List[int], tab: Optional[str] = None) -> None:
        """O'chirilgan qatorlardan pastdagilarning SQLite dagi qator raqamlari suriladi (faqat shu varaqdagilar)."""
        tab = tab or self.ledger_tab
        same = [self._entry(x) for x in await self._db.fetchall("SELECT * FROM supplier_debts WHERE sheet_row > 0")]
        ids = [e.id for e in same if self.ledger_for(e) == tab]
        for r in sorted(set(rows), reverse=True):
            for i in ids:
                await self._db.execute("UPDATE supplier_debts SET sheet_row = sheet_row - 1 "
                                       "WHERE id = ? AND sheet_row > ?", (i, r))

    async def delete_entry(self, entry_id: int) -> DebtEntry:
        """🗑 Bitta xarid / to'lov: varaqdan qator butunlay (deleteDimension) + SQLite."""
        e = await self.entry(entry_id)
        if e is None:
            raise LookupError(entry_id)

        tab = self.ledger_for(e)
        async with self._mx:
            await self._delete_locked(e, tab)
        await self._reopen_if_broken(e.store, e.closed_on)     # 🗑 xato yopilish / to'lov — to'liq qaytariladi
        await self.recolor(e.store)                             # 🎨 qisman / to'liq ranglar qaytariladi
        cache_bus.invalidate_all()
        from app.services import audit_trail
        await audit_trail.log("debt_del", e.store, {"id": e.id, "date": e.day, "description": e.description,
                                                    "purchase": e.purchase, "paid": e.paid})
        return e

    async def _delete_locked(self, e: "DebtEntry", tab: str) -> None:
        # 1) Google Sheets — qator butunlay (deleteDimension). Xato -> DebtSyncError, SQLite tegilmaydi.
        r = await self._run("delete", self._delete_entry_sync, tab, e, {}, await self._peers(e))
        if r is None:
            logger.warning("🗑 #%s «%s» da topilmadi (allaqachon yo'q) — faqat SQLite", e.id, tab)
        # 2) SQLite — xato bo'lsa varaqdagi qator qayta tiklanadi
        try:
            await self._db.execute("DELETE FROM supplier_debts WHERE id = ?", (e.id,))
        except Exception:
            if r is not None:
                try:
                    await self._run("delete-rollback", self._append_sync, date.fromisoformat(e.day), e.store,
                                    e.description, e.purchase, e.paid, e.who, {}, tab, e.party)
                except Exception:
                    logger.exception("🗑 #%s: varaq qatorini tiklab bo'lmadi (solishtirish tuzatadi)", e.id)
            raise
        if r is not None:
            await self._after_sheet_delete([r], tab)

    async def rename_store(self, old: str, new: str) -> Dict[str, int]:
        """✏️ Do'kon nomi HAMMA joyda: «Долги магазинам», «Баланс магазинов», Справочник «Поставщики»,
        Приход «Поставщик / Примечание», SQLite. SUMIFS formulalari nom katagiga bog'liq — buzilmaydi."""
        await self.ensure()
        new = " ".join(str(new or "").split())[:60]
        res = await self._sheets.run(self._rename_sync, old, new)
        n = 0
        for r in await self._db.fetchall("SELECT id, store FROM supplier_debts"):
            if _key(r["store"]) == _key(old):
                await self._db.execute("UPDATE supplier_debts SET store = ? WHERE id = ?", (new, r["id"]))
                n += 1
        closed = ""
        for r in await self._db.fetchall("SELECT name, last_closed FROM supplier_stores"):
            if _key(r["name"]) == _key(old):
                closed = r["last_closed"] or closed
                await self._db.execute("DELETE FROM supplier_stores WHERE name = ?", (r["name"],))
        await self._db.execute("INSERT OR IGNORE INTO supplier_stores (name, created_at, last_closed) VALUES (?, ?, ?)",
                               (new, int(time.time()), closed or None))
        await self._registry_rename(old, new)
        await self._dir_sync("rename", old, new)
        res["sqlite"] = n
        cache_bus.invalidate_all()
        return res

    def _delete_store_sync(self, store: str) -> Tuple[int, int, Dict[str, List[int]]]:
        by_tab: Dict[str, List[int]] = {}
        for title in self._ledger_titles_sync():        # 📅 o'tgan yillar jurnali ham — «arvoh» qolmasin
            ws = self._ws(title, LEDGER_HEADERS)
            by_tab[title] = [i + 1 for i, r in enumerate(ws.get_all_values())
                             if i > 0 and len(r) > 1 and _key(r[1]) == _key(store)]
            self._delete_rows_sync(title, LEDGER_HEADERS, by_tab[title])
        _led, summ = self._store_rows_sync(store)
        self._delete_rows_sync(self.summary_tab, SUMMARY_HEADERS, summ)
        return sum(len(x) for x in by_tab.values()), len(summ), by_tab

    def _dedupe_food_sync(self, store: str) -> int:
        """Ikki nom bitta do'kon bo'ldi: «Баланс магазинов» da faqat birinchi qator qoladi."""
        _led, summ = self._store_rows_sync(store)
        return self._delete_rows_sync(self.summary_tab, SUMMARY_HEADERS, summ[1:]) if len(summ) > 1 else 0

    async def delete_store(self, store: str) -> Dict[str, int]:
        """🗑 Do'kon butunlay: jurnal qatorlari va «Баланс магазинов» qatori (deleteDimension), Справочник, SQLite."""
        await self.ensure()

        async with self._mx:
            n_led, n_sum, led_rows = await self._run("delete-store", self._delete_store_sync, store)
            ids = [r["id"] for r in await self._db.fetchall("SELECT id, store FROM supplier_debts")
                   if _key(r["store"]) == _key(store)]
            for i in ids:
                await self._db.execute("DELETE FROM supplier_debts WHERE id = ?", (i,))
            for title, rows in led_rows.items():
                await self._after_sheet_delete(rows, title)
        for r in await self._db.fetchall("SELECT name FROM supplier_stores"):
            if _key(r["name"]) == _key(store):
                await self._db.execute("DELETE FROM supplier_stores WHERE name = ?", (r["name"],))
        from app.services.store_resolver import store_key
        await self._db.execute("UPDATE stores SET hidden = 1 WHERE skey = ?", (store_key(store),))   # qayta seed qilinmaydi
        await self._dir_sync("del", store)
        cache_bus.invalidate_all()
        return {"ledger_rows": n_led, "summary_rows": n_sum, "sqlite": len(ids)}

    async def _registry_rename(self, old: str, new: str) -> None:
        from app.services.store_resolver import clean_name, store_key
        ko, kn = store_key(old), store_key(new)
        row = await self._db.fetchone("SELECT * FROM stores WHERE skey = ?", (ko,))
        target = await self._db.fetchone("SELECT * FROM stores WHERE skey = ?", (kn,))
        if row is None:
            if target is None:
                await self._registry_add(new)
            return
        if target is not None and ko != kn:                 # «Mobaks» -> «Мобах» (mavjud): eski yozuv olib tashlanadi
            await self._db.execute("UPDATE stores SET last_used = MAX(last_used, ?), hidden = 0 WHERE skey = ?",
                                   (int(row["last_used"] or 0), kn))
            await self._db.execute("DELETE FROM stores WHERE skey = ?", (ko,))
            return
        await self._db.execute("UPDATE stores SET name = ?, skey = ?, hidden = 0 WHERE skey = ?",
                               (clean_name(new), kn, ko))

    async def entry_by_tx(self, tx_id: str) -> Optional[DebtEntry]:
        await self.ensure()
        r = await self._db.fetchone("SELECT * FROM supplier_debts WHERE tx_id = ? ORDER BY id DESC", (str(tx_id),))
        return self._entry(r) if r else None

    async def set_tx(self, entry_id: int, tx_id: Optional[str]) -> None:
        await self.ensure()
        await self._db.execute("UPDATE supplier_debts SET tx_id = ? WHERE id = ?", (tx_id, int(entry_id)))

    async def tx_ids(self, ids: List[int]) -> Dict[int, str]:
        await self.ensure()
        out: Dict[int, str] = {}
        for i in ids:
            r = await self._db.fetchone("SELECT tx_id FROM supplier_debts WHERE id = ?", (int(i),))
            if r is not None and r["tx_id"]:
                out[int(i)] = r["tx_id"]
        return out

    async def record(self, day: date, store: str, description: str, purchase: float, paid: float,
                     who: str, tx_id: Optional[str] = None, new_store: bool = False,
                     party: str = "", closed_label: str = "") -> StoreBalance:
        await self.ensure()
        store = await self.canonical_store(store, new_store=new_store)
        known = any(_key(s) == _key(store) for s in await self.stores())
        description, source = split_description(description)          # 🧽 xesh / yorliqlar ko'rinmaydi
        async with self._mx:
            await self._record_locked(day, store, description, purchase, paid, who, tx_id, party, source)
        await self._touch_store(store)                       # ⚡ tezkor tanlovda yuqoriga + reyestrda saqlanadi
        if not known:
            await self._dir_sync("add", store)               # 🏪 yangi do'kon — Справочник «Поставщики» ham
        bal = await self.balance(store)
        if paid and bal.debt <= 0.009:
            await self.close_cycle(store, day, closed_label)  # ✅ qarz to'liq yopildi
            bal = await self.balance(store)
        await self.recolor(store)                            # 🎨 oq / #FFF2CC / #D9EAD3
        cache_bus.invalidate_all()
        from app.services import audit_trail
        await audit_trail.log("debt_purchase" if purchase else "debt_pay", store,
                              {"date": day, "description": description, "purchase": purchase, "paid": paid})
        return bal

    async def _record_locked(self, day: date, store: str, description: str, purchase: float, paid: float, who: str,
                             tx_id: Optional[str], party: str = "", source: str = "") -> None:
        # 1) Google Sheets (429/503 — qayta, qator ikki marta tushmaydi). Xato -> DebtSyncError, hech narsa saqlanmaydi.
        st: Dict[str, Any] = {}
        row = await self._run("append", self._append_sync, day, store, description, purchase, paid, who, st,
                              None, party)
        from app.services import actor as _actor
        a = _actor.current()
        # 2) SQLite — xato bo'lsa yangi varaq qatori o'chiriladi (yarim yozuv / «arvoh» qator qolmaydi)
        try:
            await self._db.execute(
                "INSERT INTO supplier_debts (created_at, day, store, description, purchase, paid, who, sheet_row, "
                "created_by_user_id, created_by_name, created_by_username, created_by_phone, tx_id, party, source) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (int(time.time()), day.isoformat(), store, description, float(purchase or 0), float(paid or 0), who,
                 row, a.user_id, a.name or who, a.username, a.phone, tx_id, party, source))
        except Exception:
            ghost = DebtEntry(0, day.isoformat(), store, description, float(purchase or 0), float(paid or 0), who, row)
            try:
                await self._run("append-rollback", self._delete_entry_sync, self.ledger_tab, ghost, {},
                                await self._peers(ghost))
            except Exception:
                logger.exception("Qarz qatorini orqaga qaytarib bo'lmadi (solishtirish tuzatadi)")
            raise
        new = await self._db.fetchone("SELECT MAX(id) AS id FROM supplier_debts")
        from app.services import undo
        undo.note(k="debt", id=new["id"])                    # ↩️ qator + balans + qayta ochilgan sikl
        await self._after_sheet_insert(st, skip=new["id"] if new else None)
        await self._db.execute("INSERT OR IGNORE INTO supplier_stores (name, created_at) VALUES (?, ?)",
                               (store, int(time.time())))

    async def open_entries(self, store: str) -> List["DebtEntry"]:
        """Joriy sikl: oxirgi yopilishdan KEYINGI (hali yopilmagan) yozuvlar, sana bo'yicha."""
        await self.ensure()
        rows = await self._db.fetchall(
            "SELECT * FROM supplier_debts WHERE closed_on IS NULL ORDER BY day, id")
        return [self._entry(r) for r in rows if _key(r["store"]) == _key(store)]

    async def close_cycle(self, store: str, day: date, label: str = "") -> int:
        """✅ Do'kon qarzi 0: joriy sikl yozuvlari yopiladi (varaqda yashil), «Дата последнего закрытия» = day."""
        entries = await self.open_entries(store)
        found = []
        try:
            found = await self._sheets.run(self._close_sync, store, entries, day, label)
        except Exception:
            logger.exception("Yopilgan siklni varaqda belgilab bo'lmadi")
        for e in entries:
            await self._db.execute("UPDATE supplier_debts SET closed_on = ? WHERE id = ?", (day.isoformat(), e.id))
        for i, r in found:
            await self._db.execute("UPDATE supplier_debts SET sheet_row = ? WHERE id = ?", (r, i))
        for r in await self._db.fetchall("SELECT name FROM supplier_stores"):
            if _key(r["name"]) == _key(store):
                await self._db.execute("UPDATE supplier_stores SET last_closed = ? WHERE name = ?",
                                       (day.isoformat(), r["name"]))
                break
        else:
            await self._db.execute("INSERT OR IGNORE INTO supplier_stores (name, created_at, last_closed) "
                                   "VALUES (?, ?, ?)", (store, int(time.time()), day.isoformat()))
        cache_bus.invalidate_all()
        return len(entries)

    async def last_closed(self, store: str) -> str:
        await self.ensure()
        for r in await self._db.fetchall("SELECT name, last_closed FROM supplier_stores"):
            if _key(r["name"]) == _key(store):
                return r["last_closed"] or ""
        return ""

    async def purchase(self, day: date, store: str, description: str, amount: float, who: str,
                       tx_id: Optional[str] = None, new_store: bool = False, party: str = "") -> StoreBalance:
        return await self.record(day, store, description, amount, 0, who, tx_id=tx_id, new_store=new_store,
                                 party=party)

    async def set_party(self, entry_id: int, party: str) -> None:
        """👤 «Кому долг» bo'sh yozuvga nom qo'yish (oldin yozilgan qarzga kirim bog'langanda)."""
        e = await self.entry(entry_id)
        if e is None or e.party or not party:
            return

        def write(peers: List["DebtEntry"]) -> None:
            ledger = self._ws(self.ledger_for(e), LEDGER_HEADERS)
            r = self._find(self._values(ledger), e, peers)
            if r is not None:
                ledger.update([[party]], rowcol_to_a1(r, PARTY_COL + 1), value_input_option=ValueInputOption.raw)
        async with self._mx:
            await self._run("party", write, await self._peers(e))
            await self._db.execute("UPDATE supplier_debts SET party = ? WHERE id = ?", (party, e.id))

    async def pay(self, day: date, store: str, amount: float, who: str, note: str = "To'lov",
                  closed_label: str = "") -> StoreBalance:
        return await self.record(day, store, note, 0, amount, who, closed_label=closed_label)

    async def close_all(self, day: date, who: str) -> List[Tuple[str, float]]:
        """🔒 HAMMA do'konning ochiq qarzi: har biriga to'lov yoziladi, sikl «🟢 Оплачено (sana)», «Баланс
        магазинов» da qarzdorlar tepada. Qatorlar o'chirilmaydi. Qaytaradi: [(do'kon, yopilgan summa)]."""
        label = f"{CYCLE_PAID} ({day.strftime('%d.%m.%Y')})"
        done: List[Tuple[str, float]] = []
        for b in await self.balances():
            await self.pay(day, b.store, b.debt, who, closed_label=label)
            done.append((b.store, b.debt))
        await self.sort_summary()
        return done

    async def sort_summary(self) -> int:
        """«Баланс магазинов»: qarzi borlar tepada, yopilganlar pastda (qatorlar saqlanadi). Xato — jim."""
        try:
            debts = [[_key(b.store), b.debt, b.cycle_paid]
                     for b in await self.balances(include_closed=True, include_idle=True)]
            async with self._mx:
                return await self._run("sort", self._sort_summary_sync, debts)
        except Exception:
            logger.warning("«Баланс магазинов» ni saralab bo'lmadi", exc_info=True)
            return 0

    def _sort_summary_sync(self, debts: List[List[Any]]) -> int:
        owed = {k: (d, p) for k, d, p in debts}
        ws = self._ws(self.summary_tab, SUMMARY_HEADERS)
        try:
            values = ws.get_all_values(value_render_option=ValueRenderOption.formula)
        except TypeError:
            values = ws.get_all_values()
        width = len(SUMMARY_HEADERS)
        rows = [i + 1 for i, r in enumerate(values) if i > 0 and r and str(r[0]).strip()]
        if any(str(x).strip() for r in rows for x in values[r - 1][width:]):
            return 0                                        # H dan o'ngda qo'lda yozuv bor — qatorlar surilmaydi
        debt = lambda r: owed.get(_key(values[r - 1][0]), (0.0, 0.0))[0]                     # noqa: E731
        order = sorted(rows, key=lambda r: (debt(r) <= 0.009, -debt(r), _key(values[r - 1][0])))
        data, text = [], []
        for target, src in zip(rows, order):
            row = (list(values[src - 1]) + [""] * width)[:width]
            row = [re.sub(rf"(?<![A-Za-z!$:])([A-H]){src}(?!\d)", rf"\g<1>{target}", x)
                   if isinstance(x, str) and x.startswith("=") else x for x in row]
            data.append({"range": f"A{target}:G{target}", "values": [row[:DESC_COL]]})
            text.append({"range": rowcol_to_a1(target, DESC_COL + 1), "values": [[row[DESC_COL]]]})
        if order != rows:
            ws.batch_update(data, value_input_option=ValueInputOption.user_entered)
            ws.batch_update(text, value_input_option=ValueInputOption.raw)
            self._format_summary_dates_sync(ws, rows)
        reqs: List[Dict[str, Any]] = []
        for target, src in zip(rows, order):
            d, p = owed.get(_key(values[src - 1][0]), (0.0, 0.0))
            color = GREEN if d <= 0.009 else (YELLOW if p > 0.009 else WHITE)
            reqs += self._fill_req(ws.id, [target], color, width)
        if reqs:
            self._sheets.spreadsheet.batch_update({"requests": reqs})
        return len(rows) if order != rows else 0

    # ---------------- 🟢 to'langan (naqd / karta) xaridlar izi ----------------
    async def sync_paid(self, year: int, live: List[List[Any]], fresh: List[List[Any]]) -> Dict[str, int]:
        """«Долги магазинам {year}» dagi 🟢 qatorlar «Приход» ga mos: `live` — Приход dagi barcha to'langan
        qatorlar [sana, do'kon, izoh, summa, «Naqd · Асил», nom, miqdor], `fresh` — hozir yozilganlari
        [sana, nom, miqdor]. Faqat `fresh` yangi qator ochadi (eski yozuvlar orqaga to'ldirilmaydi);
        o'chirilgan / tahrirlangan «Приход» qatori jurnalda ham o'chadi / yangilanadi. Qayta chaqirish xavfsiz."""
        await self.ensure()
        from app.services import actor as _actor
        a = _actor.current()
        title = self._year_title(LEDGER_TAB, year)
        async with self._mx:
            res = await self._run("paid", self._sync_paid_sync, title, live, fresh, a.name or "")
            if res.get("removed"):
                await self._after_sheet_delete(res["removed"], title)
            for r in res.get("opened", []):
                await self._after_sheet_insert({"shift": (title, r)})
        return {"added": res.get("added", 0), "removed": len(res.get("removed", [])), "updated": res.get("updated", 0)}

    def _sync_paid_sync(self, title: str, live: List[List[Any]], fresh: List[List[Any]], who: str) -> Dict[str, Any]:
        out: Dict[str, Any] = {"added": 0, "updated": 0, "removed": [], "opened": []}
        try:
            self._sheets.spreadsheet.worksheet(title)
        except WorksheetNotFound:
            if not fresh:
                return out
        ws = self._ws(title, LEDGER_HEADERS)
        values = self._values(ws)
        rows = {i + 1: (self._cell_day(r[0]), str(r[1]), str(r[2]), self._num(r[3]), str(r[6]))
                for i, r in enumerate(values) if i > 0 and is_paid_row(r)}
        left = dict(enumerate(live))
        name_of = lambda desc: _key(desc.split(" — ")[0])                                   # noqa: E731
        is_fresh = lambda x: any(x[0] == f[0] and _key(x[5]) == _key(f[1]) and abs(x[6] - f[2]) < 1e-6   # noqa: E731
                                 for f in fresh)
        matched: Dict[int, int] = {}
        levels = (
            lambda r, x: r[0] == x[0] and _key(r[2]) == _key(x[2]) and abs(r[3] - x[3]) < 0.01 and r[4] == x[4],
            lambda r, x: r[0] == x[0] and name_of(r[2]) == _key(x[5]),
            lambda r, x: r[0] == x[0] and _key(r[1]) == _key(x[1] or NO_STORE_CELL) and abs(r[3] - x[3]) < 0.01)
        for same in levels:
            for r, row in rows.items():
                if r in matched:
                    continue
                k = next((k for k, x in left.items() if same(row, x)), None)
                if k is not None:
                    matched[r] = k
                    left.pop(k)
        for r, k in matched.items():
            x, row = live[k], rows[r]
            store = x[1] or NO_STORE_CELL
            same_store = _key(row[1]) == _key(store)
            if (_key(row[2]) == _key(x[2]) and abs(row[3] - x[3]) < 0.01 and row[4] == x[4]
                    and (same_store or not is_fresh(x))):
                continue                                # o'zgarmagan (do'kon nomini almashtirish ham saqlanadi)
            ws.batch_update([{"range": f"B{r}:E{r}", "values": [[store if is_fresh(x) else row[1], x[2], x[3], x[3]]]},
                             {"range": f"G{r}", "values": [[x[4]]]}], value_input_option=ValueInputOption.user_entered)
            out["updated"] += 1
        gone = [r for r in rows if r not in matched]
        if len(gone) > 5 and len(gone) > len(matched):
            logger.warning("🟢 «%s»: %d ta to'langan qator «Приход» da yo'q — xavfsizlik uchun qoldirildi", title,
                           len(gone))
        elif gone:
            self._delete_rows_sync(title, LEDGER_HEADERS, gone)
            out["removed"] = sorted(gone)
        for x in sorted((x for x in left.values() if is_fresh(x)), key=lambda x: x[0]):
            slot = insert_row_by_date(ws, 0, date.fromisoformat(x[0]), lambda n: [
                x[0], x[1] or NO_STORE_CELL, x[2], x[3], x[3],
                f"=SUMIFS($D$2:D{n},$B$2:B{n},B{n})-SUMIFS($E$2:E{n},$B$2:B{n},B{n})", x[4], who, CYCLE_PAID, ""],
                spreadsheet=self._sheets.spreadsheet, values=self._values(ws))
            if slot.opened:
                out["opened"].append(slot.row)
            money = {"repeatCell": {"range": {"sheetId": ws.id, "startRowIndex": slot.row - 1, "endRowIndex": slot.row,
                                              "startColumnIndex": 3, "endColumnIndex": 6},
                                    "cell": {"userEnteredFormat": {"numberFormat": {"type": "NUMBER",
                                                                                    "pattern": MONEY_PATTERN}}},
                                    "fields": "userEnteredFormat.numberFormat"}}
            try:
                self._sheets.spreadsheet.batch_update({"requests": [money] + self._fill_req(
                    ws.id, [slot.row], GREEN, len(LEDGER_HEADERS))})
            except Exception:
                logger.warning("To'langan qatorni formatlab bo'lmadi", exc_info=True)
            out["added"] += 1
        return out

    async def balances(self, include_closed: bool = False, include_idle: bool = False) -> List[StoreBalance]:
        """Do'konlar balansi. include_closed — qarzi 0 bo'lganlar ham (yopilgan); include_idle — hali hech qanday
        yozuvi yo'q (faqat reyestrdagi, 0 / 0) do'konlar ham (tanlov ro'yxatlari uchun). Hisobot ro'yxatlari —
        faqat faol do'konlar (Всего куплено > 0 yoki Всего оплачено > 0)."""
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
        for r in await self._db.fetchall("SELECT name, last_closed FROM supplier_stores"):
            b = merged.setdefault(_key(r["name"]), StoreBalance(r["name"], 0.0, 0.0, ""))
            b.last_closed = r["last_closed"] or b.last_closed
        for r in await self._db.fetchall("SELECT store, SUM(purchase) AS p, SUM(paid) AS d FROM supplier_debts "
                                         "WHERE closed_on IS NULL GROUP BY store"):
            b = merged.get(_key(r["store"]))
            if b is not None:
                b.cycle_purchased += float(r["p"] or 0)
                b.cycle_paid += float(r["d"] or 0)
        out = sorted(merged.values(), key=lambda b: (-b.debt, b.store.casefold()))
        if not include_idle:
            out = [b for b in out if b.is_active]
        return out if include_closed else [b for b in out if b.debt > 0.009]

    async def active_balances(self) -> List[StoreBalance]:
        """📋 Hisobot / Баланс магазинов ro'yxati: faqat haqiqiy faolligi bor do'konlar (qarzli + yopilganlar)."""
        return await self.balances(include_closed=True)

    async def is_active_store(self, store: str) -> bool:
        return any(_key(b.store) == _key(store) for b in await self.active_balances())

    async def balance(self, store: str) -> StoreBalance:
        for b in await self.balances(include_closed=True, include_idle=True):
            if _key(b.store) == _key(store):
                return b
        return StoreBalance(store, 0.0, 0.0, "")

    async def history(self, limit_per_store: int = 40) -> Dict[str, List[Dict[str, Any]]]:
        """📊 Dashboard drill-down: har bir do'konning yozuvlari (eng yangisi birinchi)."""
        await self.ensure()
        rows = await self._db.fetchall(
            "SELECT day, store, description, purchase, paid, who, closed_on FROM supplier_debts "
            "ORDER BY day DESC, id DESC")
        out: Dict[str, List[Dict[str, Any]]] = {}
        names: Dict[str, str] = {}
        for r in rows:
            k = _key(r["store"])
            name = names.setdefault(k, r["store"])
            lst = out.setdefault(name, [])
            if len(lst) < limit_per_store:
                lst.append({"date": r["day"], "desc": r["description"] or "", "purchase": float(r["purchase"] or 0),
                            "paid": float(r["paid"] or 0), "who": r["who"] or "", "closed": r["closed_on"] or ""})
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
