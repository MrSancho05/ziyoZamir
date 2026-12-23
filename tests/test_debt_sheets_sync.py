"""v33 🔄 Qarzlar: SQLite <-> Google Sheets ikki tomonlama sinxron (O'CHIRISH / TAHRIRLASH / YOPISH).

Ildiz sabab (regressiya testi bilan): «Долги магазинам» pul ustunlari `#,##0" uzs"` formatida — varaq
«500,000 uzs» qaytarardi, eski `_num` buni 0 deb o'qir, qator topilmas, SQLite o'zgarar, varaq esa yo'q ->
«✅ O'chirildi», jadvalda «arvoh» qator, Dashboard ≠ Sheets.

1) Qo'shish — SQLite + Sheets (ikkalasida bir xil balans).
2) Tahrirlash — aynan o'sha qator (USER_ENTERED, ISO sana), balans so'mgacha bir xil.
3) Qisman / to'liq yopish — ikkala manbada bir xil balans, sikl ✅ Закрыт.
4) O'chirish — deleteDimension (qator jismonan yo'qoladi) + SQLite, 🔘 tugma va 🤖 AI qoralamasi orqali; 0 «arvoh».
   429 / 503 — qayta urinish; baribir xato — «✅» EMAS, aniq xabar, SQLite o'zgarmaydi.
5) Ishga tushishdagi solishtirish — eski «arvoh» qatorlar o'chadi, yo'q yozuvlar qo'shiladi, idempotent.

Tarmoq yo'q: soxta Spreadsheet (FORMATTED / UNFORMATTED render, deleteDimension). `python tests/test_debt_sheets_sync.py .`"""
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
import app.handlers  # noqa: E402,F401
from gspread.exceptions import WorksheetNotFound  # noqa: E402

from app.core.permissions import Role  # noqa: E402
from app.handlers import ai_confirm, debt_manage, menus  # noqa: E402
from app.keyboards.callbacks import AiCb, DmCb  # noqa: E402
from app.keyboards.reply import all_menu_keys  # noqa: E402
from app.locales.texts import get_texts  # noqa: E402
from app.services import ai_agent as AA  # noqa: E402
from app.services import supplier_debts as SD  # noqa: E402
from app.services.drafts import DRAFTS, DraftStore  # noqa: E402
from app.storage.database import Database  # noqa: E402

logging.disable(logging.CRITICAL)
TZ = ZoneInfo("Asia/Tashkent")
T = get_texts("uz")
EPOCH = date(1899, 12, 30)
D1, D2, D3 = date(2026, 3, 2), date(2026, 3, 10), date(2026, 3, 20)


def run(coro):
    return asyncio.get_event_loop().run_until_complete(coro)


# ============================== soxta Google Sheets ==============================
class APIErr(Exception):
    def __init__(self, code):
        super().__init__(f"APIError [{code}]")
        self.code = code


def _col(letters):
    n = 0
    for ch in letters:
        n = n * 26 + ord(ch) - 64
    return n


class FakeWS:
    MONEY = {"Долги магазинам": (3, 4, 5), "Баланс магазинов": (1, 2, 3)}

    def __init__(self, ss, title, rows, cols, sid):
        self.ss, self.title, self.id = ss, title, sid
        self.grid, self._rows, self.col_count = [], rows, cols

    @property
    def row_count(self):
        return max(self._rows, len(self.grid))

    def add_rows(self, n):
        self._rows = self.row_count + n

    def add_cols(self, n):
        self.col_count += n

    # Sheets USER_ENTERED: ISO sana -> seriya raqami, raqamli matn -> son
    @staticmethod
    def _enter(v, user_entered):
        if not user_entered or not isinstance(v, str):
            return float(v) if isinstance(v, int) and not isinstance(v, bool) else v
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
            return (date.fromisoformat(v) - EPOCH).days
        if re.fullmatch(r"-?\d+(\.\d+)?", v):
            return float(v)
        return v

    def _set(self, r, c, v, ue):
        while len(self.grid) < r:
            self.grid.append([])
        row = self.grid[r - 1]
        while len(row) < c:
            row.append("")
        row[c - 1] = self._enter(v, ue)

    def update(self, values, range_name, value_input_option=None):
        self.ss.maybe_fail("update")
        m = re.fullmatch(r"([A-Z]+)(\d+)(?::([A-Z]+)(\d+))?", range_name)
        c0, r0 = _col(m[1]), int(m[2])
        ue = "USER" in str(value_input_option).upper()
        for i, vals in enumerate(values):
            for j, v in enumerate(vals):
                self._set(r0 + i, c0 + j, v, ue)

    def batch_update(self, data, value_input_option=None):
        self.ss.maybe_fail("update")
        for d in data:
            self.update(d["values"], d["range"], value_input_option)

    def _formatted(self, c, v):
        base = "Долги магазинам" if self.title.startswith("Долги") else "Баланс магазинов"
        if c == 0 and base.startswith("Долги") and isinstance(v, (int, float)):
            return (EPOCH + timedelta(days=int(v))).strftime("%d.%m.%Y")
        if c in self.MONEY[base] and isinstance(v, (int, float)):
            return f"{v:,.0f} uzs"                     # 💵 #,##0" uzs" — eski xatoning manbai
        return "" if v is None else str(v)

    def get_all_values(self, value_render_option=None):
        self.ss.reads += 1
        last = max([0] + [i + 1 for i, r in enumerate(self.grid) if any(str(x).strip() for x in r)])
        rows = [list(r) for r in self.grid[:last]]
        width = max([0] + [len(r) for r in rows])
        rows = [r + [""] * (width - len(r)) for r in rows]
        if "UNFORMATTED" in str(value_render_option).upper():
            return rows
        return [[self._formatted(c, v) for c, v in enumerate(r)] for r in rows]


class FakeSS:
    def __init__(self):
        self.sheets, self.deleted, self.reads, self._sid = {}, [], 0, 100
        self.fail = {}

    def maybe_fail(self, op):
        q = self.fail.get(op)
        if q:
            exc = q.pop(0)
            if exc is not None:
                raise exc

    def worksheet(self, title):
        if title not in self.sheets:
            raise WorksheetNotFound(title)
        return self.sheets[title]

    def add_worksheet(self, title, rows=1000, cols=9):
        self._sid += 1
        ws = self.sheets[title] = FakeWS(self, title, rows, cols, self._sid)
        return ws

    def batch_update(self, body):
        reqs = body.get("requests", [])
        if any("deleteDimension" in r for r in reqs):
            self.maybe_fail("delete")
        for r in reqs:
            by_id = {w.id: w for w in self.sheets.values()}
            if "insertDimension" in r:                       # 📅 chronological insert
                g = r["insertDimension"]["range"]
                by_id[g["sheetId"]].grid.insert(g["startIndex"], [""] * 9)
            elif "copyPaste" in r and r["copyPaste"]["pasteType"] == "PASTE_NORMAL":
                a, b = r["copyPaste"]["source"], r["copyPaste"]["destination"]
                grid = by_id[a["sheetId"]].grid
                grid[b["startRowIndex"]] = list(grid[a["startRowIndex"]])
            elif "updateCells" in r:
                g = r["updateCells"]["range"]
                by_id[g["sheetId"]].grid[g["startRowIndex"]] = [""] * 9
            d = r.get("deleteDimension")
            if not d:
                continue
            rng = d["range"]
            ws = next(w for w in self.sheets.values() if w.id == rng["sheetId"])
            del ws.grid[rng["startIndex"]:rng["endIndex"]]
            self.deleted.append((ws.title, rng["startIndex"] + 1))


class FakeSheets:
    def __init__(self):
        self.spreadsheet = FakeSS()

    async def run(self, fn, *args, **kwargs):
        return fn(*args, **kwargs)


def ledger(debts):
    return debts._sheets.spreadsheet.sheets[SD.LEDGER_TAB]


def sheet_rows(debts, store=None):
    """Varaqdagi qarz qatorlari (sarlavhasiz): [(iso, store, desc, purchase, paid)]."""
    out = []
    for r in ledger(debts).grid[1:]:
        if len(r) < 5 or not str(r[1]).strip():
            continue
        if store and SD._key(r[1]) != SD._key(store):
            continue
        out.append((SD.SupplierDebtService._cell_day(r[0]), r[1], r[2], SD.SupplierDebtService._num(r[3]),
                    SD.SupplierDebtService._num(r[4])))
    return out


def sheet_balance(debts, store):
    """«Баланс по магазину» / «Текущий долг» SUMIFS formulalari aynan shuni hisoblaydi: Σ D − Σ E."""
    return round(sum(p - d for _i, _s, _d, p, d in sheet_rows(debts, store)), 2)


def make_debts(tmp):
    debts = SD.SupplierDebtService(FakeSheets(), Database(Path(tmp) / "zz.db"), TZ)
    debts.retry_delays = (0, 0, 0)
    run(debts.ensure_sheets())
    return debts


def admin(uid=1, role=Role.ADMIN):
    return SimpleNamespace(id=uid, full_name="Admin Ali", username="", phone="+998900000000", role=role,
                           real_role=role, lang="uz", is_active=True, master_name="", worker_name=None)


class Msg:
    def __init__(self, text=""):
        self.text, self.answers = text, []

    async def answer(self, text, reply_markup=None, **kw):
        self.answers.append(SimpleNamespace(text=text, kb=reply_markup))
        return self

    async def edit_text(self, text, reply_markup=None, **kw):
        return await self.answer(text, reply_markup)


class Cb:
    def __init__(self):
        self.message, self.alerts = Msg(), []

    async def answer(self, text=None, show_alert=False, **kw):
        self.alerts.append(text)


def draft_of(kb):
    """Karta tugmalaridan qoralama id (AiCb.d)."""
    for row in kb.inline_keyboard:
        for b in row:
            if (b.callback_data or "").startswith("ai:"):
                return AiCb.unpack(b.callback_data).d
    raise AssertionError("no draft button")


def confirm(debts, draft, user):
    settings = SimpleNamespace(timezone=TZ, boss_ids=(), admin_ids=())
    return run(ai_confirm.run_confirmed(draft, T, user, debts=debts, settings=settings))


def button_delete(debts, entry_id, user):
    """🔘 Tugma: «🗑 O'chirish» -> qoralama kartasi -> «✅ Tasdiqlash» (ai_confirm.run_confirmed)."""
    cb = Cb()
    run(debt_manage.entry_delete(cb, DmCb(a="ed", e=entry_id), T, user, debts=debts))
    return confirm(debts, DRAFTS.take(draft_of(cb.message.answers[-1].kb)), user)


def ai_delete(debts, entry_id, user):
    """🤖 AI: delete_supplier_debt_entry vositasi -> qoralama -> tasdiqlash."""
    agent = AA.AIAgent(api_key="", model="fake", tz=TZ, warehouse=SimpleNamespace(), client=SimpleNamespace(),
                       debts=debts)
    agent.drafts = DraftStore()
    ctx = AA.Ctx(user_id=user.id, role=user.role, lang="uz", name=user.full_name)
    res = run(agent.run_tool("delete_supplier_debt_entry", {"entry_id": entry_id}, ctx))
    assert "error" not in res, res
    return confirm(debts, ctx.drafts[-1], user)


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.debts = make_debts(self._tmp.name)
        self.ss = self.debts._sheets.spreadsheet

    def tearDown(self):
        self.debts._db._conn.close()
        self._tmp.cleanup()

    def assertInSync(self, store):
        """Dashboard (SQLite) balansi == Google Sheets balansi, so'mgacha; qatorlar soni ham bir xil."""
        bal = run(self.debts.balance(store)).debt
        self.assertAlmostEqual(bal, sheet_balance(self.debts, store), places=2)
        n_db = len(run(self.debts.entries(store, limit=999)))
        self.assertEqual(n_db, len(sheet_rows(self.debts, store)), "SQLite va Sheets qatorlari soni")
        return bal


# ============================== 0) ildiz sabab ==============================
class T0RootCause(unittest.TestCase):
    def test_formatted_money_is_parsed(self):
        n = SD.SupplierDebtService._num
        self.assertEqual(n("500,000 uzs"), 500000)
        self.assertEqual(n("1 250 000 сум"), 1250000)
        self.assertEqual(n("1.250.000"), 1250000)
        self.assertEqual(n("1,234.50"), 1234.5)
        self.assertEqual(n(750000.0), 750000)
        self.assertEqual(n(""), 0)

    def test_cell_day(self):
        d = SD.SupplierDebtService._cell_day
        self.assertEqual(d((D1 - EPOCH).days), D1.isoformat())
        self.assertEqual(d("02.03.2026"), "2026-03-02")
        self.assertEqual(d("2026-03-02"), "2026-03-02")

    def test_formatted_render_no_longer_breaks_locate(self):
        with tempfile.TemporaryDirectory() as tmp:
            debts = make_debts(tmp)
            run(debts.purchase(D1, "Akfa Plust", "Profil", 1000000, "Ali"))
            e = run(debts.entries("Akfa Plust"))[0]
            formatted = ledger(debts).get_all_values()
            self.assertIn("1,000,000 uzs", formatted[e.sheet_row - 1])          # foydalanuvchi ko'radigan ko'rinish
            self.assertEqual(debts._locate(formatted, e), e.sheet_row)     # ko'rinish bo'yicha ham topiladi
            debts._db._conn.close()


# ============================== 1) qo'shish ==============================
class T1Add(Base):
    def test_purchase_and_payment_written_to_both(self):
        run(self.debts.purchase(D1, "Akfa Plust", "Profil 6m", 1500000, "Ali"))
        run(self.debts.purchase(D2, "Akfa Plust", "Petlya", 500000, "Ali"))
        rows = sheet_rows(self.debts, "Akfa Plust")
        self.assertEqual(rows[0], ("2026-03-02", "Akfa Plust", "Profil 6m", 1500000, 0))
        self.assertEqual(self.assertInSync("Akfa Plust"), 2000000)
        for e in run(self.debts.entries("Akfa Plust")):
            self.assertEqual(sheet_rows(self.debts)[e.sheet_row - 2][2], e.description)   # sheet_row aniq

    def test_append_retries_429_without_duplicate(self):
        self.ss.fail["update"] = [APIErr(429)]
        run(self.debts.purchase(D1, "Akfa Plust", "Profil", 300000, "Ali"))
        self.assertEqual(self.assertInSync("Akfa Plust"), 300000)

    def test_append_failure_saves_nothing(self):
        self.ss.fail["update"] = [APIErr(503)] * 4
        with self.assertRaises(SD.DebtSyncError):
            run(self.debts.purchase(D1, "Akfa Plust", "Profil", 300000, "Ali"))
        self.assertEqual(run(self.debts.entries("Akfa Plust")), [])
        self.assertEqual(sheet_rows(self.debts, "Akfa Plust"), [])

    def test_sqlite_failure_rolls_back_sheet_row(self):
        db = self.debts._db
        real = db.execute

        async def broken(sql, params=()):
            if sql.lstrip().startswith("INSERT INTO supplier_debts"):
                raise RuntimeError("disk full")
            return await real(sql, params)
        db.execute = broken
        with self.assertRaises(RuntimeError):
            run(self.debts.purchase(D1, "Akfa Plust", "Profil", 300000, "Ali"))
        db.execute = real
        self.assertEqual(sheet_rows(self.debts, "Akfa Plust"), [])         # yarim yozuv qolmadi


# ============================== 2) tahrirlash ==============================
class T2Edit(Base):
    def test_edit_updates_exact_row_with_iso_date(self):
        run(self.debts.purchase(D1, "Akfa Plust", "Profil", 1000000, "Ali"))
        run(self.debts.purchase(D1, "Ideal", "Kromka", 1000000, "Ali"))     # boshqa do'kon, bir xil summa
        e = run(self.debts.entries("Akfa Plust"))[0]
        run(self.debts.edit_entry(e.id, amount=1250000, description="Profil 8m", day=D2))
        self.assertEqual(sheet_rows(self.debts, "Akfa Plust"), [("2026-03-10", "Akfa Plust", "Profil 8m", 1250000, 0)])
        self.assertEqual(sheet_rows(self.debts, "Ideal")[0][3], 1000000)    # boshqa qator tegilmadi
        raw = ledger(self.debts).grid[e.sheet_row - 1][0]
        self.assertEqual(raw, (D2 - EPOCH).days)                            # USER_ENTERED: haqiqiy sana
        self.assertEqual(self.assertInSync("Akfa Plust"), 1250000)

    def test_edit_failure_leaves_both_unchanged(self):
        run(self.debts.purchase(D1, "Akfa Plust", "Profil", 1000000, "Ali"))
        e = run(self.debts.entries("Akfa Plust"))[0]
        self.ss.fail["update"] = [APIErr(503)] * 4
        with self.assertRaises(SD.DebtSyncError):
            run(self.debts.edit_entry(e.id, amount=2000000))
        self.assertEqual(run(self.debts.entry(e.id)).purchase, 1000000)
        self.assertEqual(self.assertInSync("Akfa Plust"), 1000000)

    def test_edit_draft_fail_loud(self):
        run(self.debts.purchase(D1, "Akfa Plust", "Profil", 1000000, "Ali"))
        e = run(self.debts.entries("Akfa Plust"))[0]
        d = DRAFTS.add(1, "debt_edit", {"id": e.id, "amount": 900000, "expect": [e.store, e.purchase, e.paid]}, "")
        self.ss.fail["update"] = [APIErr(503)] * 4
        ok, text = confirm(self.debts, DRAFTS.take(d.id), admin())
        self.assertFalse(ok)
        self.assertEqual(text, T["debt_sync_failed"])
        self.assertNotIn("✅", text.split("—")[0])


# ============================== 3) yopish ==============================
class T3Settle(Base):
    def test_partial_then_full(self):
        run(self.debts.purchase(D1, "Akfa Plust", "Profil", 1000000, "Ali"))
        run(self.debts.purchase(D2, "Akfa Plust", "Petlya", 500000, "Ali"))
        run(self.debts.pay(D2, "Akfa Plust", 400000, "Ali"))
        self.assertEqual(self.assertInSync("Akfa Plust"), 1100000)
        d = DRAFTS.add(1, "debt_pay", {"store": "Akfa Plust", "amount": 1100000, "iso": D3.isoformat()}, "")
        ok, _text = confirm(self.debts, DRAFTS.take(d.id), admin())
        self.assertTrue(ok)
        self.assertEqual(self.assertInSync("Akfa Plust"), 0)
        labels = [r[8] for r in ledger(self.debts).grid[1:] if len(r) > 8 and r[1] == "Akfa Plust"]
        self.assertTrue(labels and all(str(x).startswith("✅ Закрыт") for x in labels), labels)

    def test_close_months_and_settle_all(self):
        run(self.debts.purchase(date(2026, 1, 5), "Akfa Plust", "Yanvar", 700000, "Ali"))
        run(self.debts.purchase(date(2026, 2, 5), "Akfa Plust", "Fevral", 300000, "Ali"))
        run(self.debts.purchase(D1, "Ideal", "Kromka", 250000, "Ali"))
        run(self.debts.close_months("Akfa Plust", [(2026, 1)], D3, "Ali"))
        self.assertEqual(self.assertInSync("Akfa Plust"), 300000)
        stores = [[b.store, b.debt] for b in run(self.debts.balances())]
        d = DRAFTS.add(1, "debt_settle_all", {"stores": stores, "iso": D3.isoformat()}, "")
        ok, _ = confirm(self.debts, DRAFTS.take(d.id), admin())
        self.assertTrue(ok)
        self.assertEqual(self.assertInSync("Akfa Plust"), 0)
        self.assertEqual(self.assertInSync("Ideal"), 0)

    def test_pay_failure_not_reported_as_paid(self):
        run(self.debts.purchase(D1, "Akfa Plust", "Profil", 1000000, "Ali"))
        self.ss.fail["update"] = [APIErr(503)] * 4
        d = DRAFTS.add(1, "debt_pay", {"store": "Akfa Plust", "amount": 1000000, "iso": D3.isoformat()}, "")
        ok, text = confirm(self.debts, DRAFTS.take(d.id), admin())
        self.assertFalse(ok)
        self.assertEqual(text, T["debt_sync_failed"])
        self.assertEqual(self.assertInSync("Akfa Plust"), 1000000)


# ============================== 4) o'chirish ==============================
class T4Delete(Base):
    def _seed(self):
        run(self.debts.purchase(D1, "Akfa Plust", "Profil", 1000000, "Ali"))
        run(self.debts.purchase(D2, "Akfa Plust", "Profil", 1000000, "Ali"))     # bir xil summa va izoh
        run(self.debts.purchase(D2, "Ideal", "Kromka", 250000, "Ali"))
        run(self.debts.pay(D3, "Akfa Plust", 300000, "Ali"))
        return {e.day: e for e in run(self.debts.entries("Akfa Plust", kind="purchase"))}

    def _check_deleted(self, ok, text, before_rows, entry_id):
        self.assertTrue(ok, text)
        self.assertTrue(text.startswith(T["ai_done"].split("{")[0].strip()[:1]))
        self.assertIsNone(run(self.debts.entry(entry_id)))
        self.assertEqual(len(ledger(self.debts).grid), before_rows - 1)          # qator jismonan yo'q
        self.assertTrue(self.ss.deleted)                                         # deleteDimension
        self.assertInSync("Akfa Plust")
        self.assertInSync("Ideal")

    def test_button_delete_physically_removes_row(self):
        by_day = self._seed()
        n = len(ledger(self.debts).grid)
        ok, text = button_delete(self.debts, by_day["2026-03-10"].id, admin())
        self._check_deleted(ok, text, n, by_day["2026-03-10"].id)
        self.assertEqual([r[0] for r in sheet_rows(self.debts, "Akfa Plust") if r[3]], ["2026-03-02"])  # aynan shu
        self.assertEqual(run(self.debts.balance("Akfa Plust")).debt, 700000)

    def test_ai_draft_delete_physically_removes_row(self):
        by_day = self._seed()
        n = len(ledger(self.debts).grid)
        ok, text = ai_delete(self.debts, by_day["2026-03-02"].id, admin(role=Role.BOSS))
        self._check_deleted(ok, text, n, by_day["2026-03-02"].id)
        self.assertEqual([r[0] for r in sheet_rows(self.debts, "Akfa Plust") if r[3]], ["2026-03-10"])

    def test_delete_payment_restores_debt(self):
        self._seed()
        pay = run(self.debts.entries("Akfa Plust", kind="payment"))[0]
        ok, _ = button_delete(self.debts, pay.id, admin())
        self.assertTrue(ok)
        self.assertEqual(self.assertInSync("Akfa Plust"), 2000000)

    def test_delete_after_full_close_reopens_in_both(self):
        run(self.debts.purchase(D1, "Akfa Plust", "Profil", 1000000, "Ali"))
        run(self.debts.pay(D2, "Akfa Plust", 1000000, "Ali"))
        self.assertEqual(self.assertInSync("Akfa Plust"), 0)
        pay = run(self.debts.entries("Akfa Plust", kind="payment"))[0]
        ok, _ = ai_delete(self.debts, pay.id, admin())
        self.assertTrue(ok)
        self.assertEqual(self.assertInSync("Akfa Plust"), 1000000)
        self.assertEqual(run(self.debts.open_entries("Akfa Plust"))[0].purchase, 1000000)   # sikl qayta ochildi

    def test_transient_503_is_retried(self):
        by_day = self._seed()
        n = len(ledger(self.debts).grid)
        self.ss.fail["delete"] = [APIErr(503), APIErr(429)]
        ok, text = button_delete(self.debts, by_day["2026-03-02"].id, admin())
        self._check_deleted(ok, text, n, by_day["2026-03-02"].id)

    def test_persistent_failure_is_loud_and_keeps_sqlite(self):
        by_day = self._seed()
        n = len(ledger(self.debts).grid)
        self.ss.fail["delete"] = [APIErr(503)] * 4
        for fn in (button_delete, ai_delete):
            self.ss.fail["delete"] = [APIErr(503)] * 4
            ok, text = fn(self.debts, by_day["2026-03-02"].id, admin())
            self.assertFalse(ok)
            self.assertEqual(text, T["debt_sync_failed"])                     # «✅ O'chirildi» EMAS
            self.assertIsNotNone(run(self.debts.entry(by_day["2026-03-02"].id)))
            self.assertEqual(len(ledger(self.debts).grid), n)
            self.assertInSync("Akfa Plust")

    def test_sqlite_failure_after_sheet_delete_restores_row(self):
        by_day = self._seed()
        db = self.debts._db
        real = db.execute

        async def broken(sql, params=()):
            if sql.lstrip().startswith("DELETE FROM supplier_debts"):
                raise RuntimeError("locked")
            return await real(sql, params)
        db.execute = broken
        ok, text = button_delete(self.debts, by_day["2026-03-02"].id, admin())
        db.execute = real
        self.assertFalse(ok)
        self.assertEqual(sheet_balance(self.debts, "Akfa Plust"), run(self.debts.balance("Akfa Plust")).debt)

    def test_row_missing_in_sheet_still_deletes_cleanly(self):
        by_day = self._seed()
        e = by_day["2026-03-02"]
        del ledger(self.debts).grid[e.sheet_row - 1]                          # kimdir qo'lda o'chirgan
        ok, _ = button_delete(self.debts, e.id, admin())
        self.assertTrue(ok)
        self.assertIsNone(run(self.debts.entry(e.id)))
        self.assertEqual(sheet_balance(self.debts, "Akfa Plust"), run(self.debts.balance("Akfa Plust")).debt)

    def test_delete_store_removes_all_rows(self):
        self._seed()
        d = DRAFTS.add(1, "store_del", {"name": "Akfa Plust"}, "")
        ok, _ = confirm(self.debts, DRAFTS.take(d.id), admin())
        self.assertTrue(ok)
        self.assertEqual(sheet_rows(self.debts, "Akfa Plust"), [])
        self.assertEqual(run(self.debts.entries("Akfa Plust")), [])
        self.assertInSync("Ideal")

    def test_inflow_cascade_reverses_debt_in_both(self):
        from app.services.cascade import inflow_piece, reverse_inflow_debt
        piece = inflow_piece("Петля Blum", 10, "шт", 12500)
        run(self.debts.purchase(D1, "Akfa Plust", f"{piece}, Винт 4x16 100 шт × 200", 145000, "Ali"))
        hit = run(reverse_inflow_debt(self.debts, D1, "Akfa Plust", "Петля Blum", 10, "шт", 12500))
        self.assertIsNotNone(hit)
        self.assertEqual(self.assertInSync("Akfa Plust"), 20000)
        self.ss.fail["update"] = [APIErr(503)] * 4
        self.ss.fail["delete"] = [APIErr(503)] * 4                             # qolgan 20 000 — qator o'chadi
        with self.assertRaises(SD.DebtSyncError):                             # jim emas — ai_confirm xabar beradi
            run(reverse_inflow_debt(self.debts, D1, "Akfa Plust", "Винт 4x16", 100, "шт", 200))


# ============================== 5) solishtirish ==============================
class T5Reconcile(Base):
    def _ghost(self, day, store, desc, purchase, paid):
        ws = ledger(self.debts)
        r = len(ws.grid) + 1
        ws.update([[day, store, desc, purchase, paid, "=F", "=G", "Ali", SD.CYCLE_ACTIVE]], f"A{r}:I{r}",
                  value_input_option="USER_ENTERED")

    def test_startup_removes_orphans_and_adds_missing(self):
        run(self.debts.purchase(D1, "Akfa Plust", "Profil", 1000000, "Ali"))
        run(self.debts.purchase(D2, "Ideal", "Kromka", 250000, "Ali"))
        # eski xato izlari: SQLite da o'chgan, varaqda qolgan 2 ta «arvoh» qator
        self._ghost("2026-02-01", "Akfa Plust", "Profil", 1000000, 0)
        self._ghost("2026-02-03", "Ideal", "To'lov", 0, 50000)
        # yil boshidagi ko'chirish qatori — faqat varaqda bo'ladi, tegilmasligi kerak
        self._ghost("2026-01-01", "Ideal", f"{SD.CARRY_DESC} 2025", 0, 0)
        # SQLite da bor, varaqda yo'q yozuv
        run(self.debts._db.execute(
            "INSERT INTO supplier_debts (created_at, day, store, description, purchase, paid, who) "
            "VALUES (0, ?, 'Akfa Plust', 'Petlya', 300000, 0, 'Ali')", (D3.isoformat(),)))
        self.assertNotEqual(sheet_balance(self.debts, "Akfa Plust"), run(self.debts.balance("Akfa Plust")).debt)
        preview = run(self.debts.reconcile_debts_with_sheets(dry_run=True))
        self.assertEqual((preview["orphans"], preview["added"]), (2, 1))
        self.assertEqual(len(sheet_rows(self.debts)), 5)                       # sinov hech narsani o'zgartirmadi
        res = run(self.debts.reconcile_debts_with_sheets())
        self.assertEqual((res["orphans"], res["added"]), (2, 1))
        self.assertEqual(self.assertInSync("Akfa Plust"), 1300000)
        self.assertEqual(run(self.debts.balance("Ideal")).debt, sheet_balance(self.debts, "Ideal"))
        self.assertTrue(any(SD.CARRY_DESC in r[2] for r in sheet_rows(self.debts, "Ideal")))
        for e in run(self.debts.entries(limit=99)):                            # sheet_row lar yangilandi
            self.assertEqual(sheet_rows(self.debts)[e.sheet_row - 2][3:5], (e.purchase, e.paid))
        again = run(self.debts.reconcile_debts_with_sheets())                  # idempotent
        self.assertEqual((again["orphans"], again["added"]), (0, 0))

    def test_guard_when_sqlite_empty(self):
        for i in range(3):
            self._ghost(f"2026-02-0{i + 1}", "Akfa Plust", "Profil", 100000, 0)
        res = run(self.debts.reconcile_debts_with_sheets())
        self.assertEqual(res["orphans"], 0)
        self.assertTrue(res["guarded"])
        self.assertEqual(len(sheet_rows(self.debts, "Akfa Plust")), 3)

    def test_admin_button_and_ai_tool(self):
        run(self.debts.purchase(D1, "Akfa Plust", "Profil", 1000000, "Ali"))
        self._ghost("2026-02-01", "Akfa Plust", "Profil", 1000000, 0)
        for role in Role:                                                      # menyudan olib tashlangan (avto)
            self.assertNotIn("btn_debt_sync", all_menu_keys(role))
        msg = Msg(T["btn_debt_sync"])
        run(menus.debt_sync_menu(msg, T, admin(), debts=self.debts))
        self.assertIn("<b>1</b>", msg.answers[-1].text)
        ok, text = confirm(self.debts, DRAFTS.take(draft_of(msg.answers[-1].kb)), admin())
        self.assertTrue(ok, text)
        self.assertInSync("Akfa Plust")
        msg = Msg()                                                            # endi hammasi mos
        run(menus.debt_sync_menu(msg, T, admin(), debts=self.debts))
        self.assertEqual(msg.answers[-1].kb, None)
        boss = Msg()
        run(menus.debt_sync_menu(boss, T, admin(role=Role.BOSS), debts=self.debts))
        self.assertEqual(boss.answers[-1].text, T["no_permission"])
        agent = AA.AIAgent(api_key="", model="fake", tz=TZ, warehouse=SimpleNamespace(), client=SimpleNamespace(),
                           debts=self.debts)
        self.assertIn("draft_debt_sync", {t.name for t in agent.tools_for(Role.ADMIN)})
        self.assertNotIn("draft_debt_sync", {t.name for t in agent.tools_for(Role.BOSS)})
        for lang in ("uz", "ru", "cyrl"):
            tx = get_texts(lang)
            for k in ("btn_debt_sync", "debt_sync_failed", "debt_sync_done", "debt_sync_card", "debt_sync_clean",
                      "debt_sync_guarded", "debt_sync_inflow_failed"):
                self.assertIn(k, tx, (lang, k))


if __name__ == "__main__":
    asyncio.set_event_loop(asyncio.new_event_loop())
    unittest.main(argv=[sys.argv[0]], verbosity=1)
