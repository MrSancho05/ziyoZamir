"""v36 🏪 Kanonik do'konlar reyestri + 📅 Google Sheets sana tuzatish + 💳 to'liq qarz hisobotlari.

1) 6 ta kanonik do'kon seed qilinadi (idempotent); «Mobaks», «Qorasaroy», «Rustam do'kon», «Alkan Group», «Furnimax»,
   «Farhod kromka» -> aynan kanonik nom, NOL dublikat. «Баланс магазинов» dagi «Mobaks» qatori «Мобах» ga
   birlashtiriladi (mavjud 1,500,000 uzs saqlanadi, ikkinchi qator yaratilmaydi).
2) Haqiqatan yangi do'kon: qayta ishga tushgandan keyin ham saqlanadi va Dashboard chiplari + bot tugmalarida chiqadi.
   O'rta moslik — «🔍 ... Balki «Мобах» ...?» (✅ Ha / ➕ Yangi do'kon).
3) parse_sheet_date(46372) / «46,372 uzs» -> «16.12.2026»; repair_store_balance_dates «Баланс магазинов» sana
   kataklarini tuzatadi va E / G ustunlariga DATE «dd.MM.yyyy» formatini qo'yadi (idempotent).
4) Do'kon bo'yicha va umumiy hisobot: jami olingan, to'langan, qolgan qarz, oxirgi operatsiya — 🔘 tugmalar va 🤖 AI.

Tarmoq yo'q: soxta Spreadsheet (tests/test_debt_sheets_sync.py dagi). `python tests/test_store_registry_dates_and_reports.py .`"""
import asyncio
import logging
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

REPO = sys.argv[1] if len(sys.argv) > 1 and __import__("os").path.isdir(sys.argv[1] + "/app") else "."
sys.path.insert(0, REPO)
sys.path.insert(0, str(Path(__file__).resolve().parent))
import app.handlers  # noqa: E402,F401

import test_debt_sheets_sync as base  # noqa: E402
from app.core.permissions import Role  # noqa: E402
from app.handlers import ai_confirm, debt_manage, menus  # noqa: E402
from app.handlers.menus import MnCb  # noqa: E402
from app.keyboards.callbacks import AiPickCb  # noqa: E402
from app.locales.texts import get_texts  # noqa: E402
from app.services import ai_agent as AA  # noqa: E402
from app.services import store_debt_report as SR  # noqa: E402
from app.services import supplier_debts as SD  # noqa: E402
from app.services.drafts import DRAFTS, DraftStore  # noqa: E402
from app.services.sheet_dates import DATE_PATTERN, parse_sheet_date, plan_date_repairs  # noqa: E402
from app.services.store_resolver import (CANONICAL_STORES, EXACT, HIGH_LEVEL, MEDIUM_LEVEL, NEW,  # noqa: E402
                                         order_stores, resolve_store_name, store_key)
from app.services.web_server import EntryError, EntryService, capabilities  # noqa: E402
from app.storage.database import Database  # noqa: E402

logging.disable(logging.CRITICAL)
TZ = ZoneInfo("Asia/Tashkent")
T = get_texts("uz")
run = base.run
D1, D2, D3 = date(2026, 12, 2), date(2026, 12, 10), date(2026, 12, 16)
VARIANTS = {"Mobaks": "Мобах", "Мобакс": "Мобах", "Qorasaroy": "Корасарой", "Rustam do'kon": "Рустам докон",
            "Rustam dokon": "Рустам докон", "Alkan Group": "Алкан Гроуп", "Алкан Груп": "Алкан Гроуп",
            "Furnimax": "Фурнимакс", "Farhod kromka": "Фарход кромка"}


# ---------- soxta Sheets: FORMULA render — xom qiymat (haqiqiy API kabi), repeatCell so'rovlari yoziladi ----------
class WS(base.FakeWS):
    def get_all_values(self, value_render_option=None):
        if "FORMULA" in str(value_render_option).upper():
            return base.FakeWS.get_all_values(self, "UNFORMATTED")
        return base.FakeWS.get_all_values(self, value_render_option)

    def get_values(self, rng="A1:Z5"):
        return [[str(x) for x in r] for r in self.grid[:5]]


class SS(base.FakeSS):
    def __init__(self):
        super().__init__()
        self.formats = []

    def add_worksheet(self, title, rows=1000, cols=9):
        self._sid += 1
        ws = self.sheets[title] = WS(self, title, rows, cols, self._sid)
        return ws

    def batch_update(self, body):
        for r in body.get("requests", []):
            rc = r.get("repeatCell")
            if rc and "numberFormat" in rc["cell"].get("userEnteredFormat", {}):
                self.formats.append(rc)
        return super().batch_update(body)


class Sheets(base.FakeSheets):
    def __init__(self):
        self.spreadsheet = SS()


class FakeWarehouse:
    """Справочник «Поставщики» (faqat ro'yxat) — seed / yangi do'kon shu yerga ham yoziladi."""

    def __init__(self):
        self.dir = []

    def _supplier_list_sync(self):
        return list(self.dir)

    async def resolve_name(self, kind, name):
        return None, []

    async def add_supplier_dir(self, name):
        if store_key(name) not in {store_key(x) for x in self.dir}:
            self.dir.append(name)
        return True

    async def remove_supplier_dir(self, name):
        self.dir = [x for x in self.dir if store_key(x) != store_key(name)]
        return 1

    async def rename_supplier(self, old, new):
        self.dir = [new if store_key(x) == store_key(old) else x for x in self.dir]
        if store_key(new) not in {store_key(x) for x in self.dir}:
            self.dir.append(new)
        return {"directory": 1, "inflow": 0}


def make(tmp, sheets=None, wh=None):
    debts = SD.SupplierDebtService(sheets or Sheets(), Database(Path(tmp) / "zz.db"), TZ)
    debts.retry_delays = (0, 0, 0)
    debts.warehouse = wh if wh is not None else FakeWarehouse()
    run(debts.ensure_sheets())
    return debts


def summary(debts):
    return debts._sheets.spreadsheet.sheets[SD.SUMMARY_TAB]


def summary_names(debts):
    return [r[0] for r in summary(debts).grid[1:] if r and str(r[0]).strip()]


def admin(role=Role.ADMIN):
    return base.admin(role=role)


def agent(debts):
    a = AA.AIAgent(api_key="", model="fake", tz=TZ, warehouse=SimpleNamespace(), client=SimpleNamespace(), debts=debts)
    a.drafts = DraftStore()
    return a


def ctx(user):
    return AA.Ctx(user_id=user.id, role=user.role, lang="uz", name=user.full_name)


def settings():
    return SimpleNamespace(timezone=TZ, boss_ids=(), admin_ids=())


def buttons(kb):
    return [b.text for row in kb.inline_keyboard for b in row]


# ============================== 1) kanonik do'konlar + resolver ==============================
class CanonicalStores(unittest.TestCase):
    def test_variants_resolve_to_exact_canonical(self):
        for raw, canon in VARIANTS.items():
            m = resolve_store_name(raw)
            self.assertEqual(m.canonical, canon, raw)
            self.assertIn(m.level, (EXACT, HIGH_LEVEL), raw)

    def test_thresholds_medium_and_new(self):
        m = resolve_store_name("Kromka")                   # umumiy so'z: jim bog'lanmaydi — so'raladi
        self.assertEqual((m.level, m.canonical), (MEDIUM_LEVEL, "Фарход кромка"))
        self.assertTrue(0.58 <= m.score < 0.78)
        self.assertEqual(resolve_store_name("Zarina market").level, NEW)
        self.assertEqual(resolve_store_name("Furnimak").level, HIGH_LEVEL)

    def test_seed_is_idempotent_and_zero_duplicates(self):
        with tempfile.TemporaryDirectory() as tmp:
            debts = make(tmp)
            res = run(debts.seed_canonical_stores())
            self.assertEqual(res["seeded"], list(CANONICAL_STORES))
            run(debts.seed_canonical_stores())              # 2-marta — hech narsa ko'paymaydi
            stores = run(debts.stores())
            for c in CANONICAL_STORES:
                self.assertEqual(sum(1 for s in stores if store_key(s) == store_key(c)), 1, c)
            names = summary_names(debts)
            for c in CANONICAL_STORES:                     # v38: 0 uzs (faolsiz) qator «Баланс магазинов» da YO'Q
                self.assertEqual(names.count(c), 0, c)
            from app.services.resolve import FOOD_STORE        # 🥗 doimiy hisob (avvaldan) — kanoniklardan tashqari
            self.assertEqual(sorted(x for x in debts.warehouse.dir if x != FOOD_STORE), sorted(CANONICAL_STORES))
            ordered = run(debts.ordered_stores())
            self.assertEqual(ordered[:6], list(CANONICAL_STORES))

    def test_variants_record_into_canonical_store(self):
        with tempfile.TemporaryDirectory() as tmp:
            debts = make(tmp)
            run(debts.seed_canonical_stores())
            for i, raw in enumerate(VARIANTS):
                run(debts.purchase(D1, raw, f"xarid {i}", 100_000, "Ali"))
            stores = run(debts.stores())
            self.assertEqual(len([s for s in stores if store_key(s) in {store_key(c) for c in CANONICAL_STORES}]), 6)
            self.assertEqual(len(stores), 7)                 # 6 kanonik + 🥗 Озиқ-овқат — boshqa dublikat yo'q
            self.assertEqual(run(debts.balance("Мобах")).purchased, 200_000)          # Mobaks + Мобакс
            self.assertEqual(run(debts.balance("Рустам докон")).purchased, 200_000)   # do'kon / dokon
            self.assertEqual(sorted(set(r[1] for r in base.ledger(debts).grid[1:])),
                             sorted(set(VARIANTS.values())))

    def test_mobaks_summary_row_merged_with_totals_preserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            debts = make(tmp)
            ws = summary(debts)                              # qo'lda kiritilgan eski qator: «Mobaks» 1,500,000 uzs
            ws.update([["Mobaks", 1500000, 0, 1500000, "", "Долг"]], "A2:F2")
            run(debts.seed_canonical_stores())
            names = summary_names(debts)
            self.assertNotIn("Mobaks", names)
            self.assertEqual(names.count("Мобах"), 1)
            row = next(r for r in ws.grid[1:] if r and r[0] == "Мобах")
            self.assertEqual(SD.SupplierDebtService._num(row[1]), 1_500_000)
            self.assertEqual(SD.SupplierDebtService._num(row[3]), 1_500_000)

    def test_mobaks_sqlite_entries_renamed(self):
        with tempfile.TemporaryDirectory() as tmp:
            debts = make(tmp)
            run(debts._db.execute("INSERT INTO supplier_debts (created_at, day, store, description, purchase, paid, who) "
                                  "VALUES (0, '2026-12-01', 'Mobaks', 'eski', 1500000, 0, 'x')"))
            run(debts.seed_canonical_stores())
            self.assertNotIn("Mobaks", run(debts.stores()))
            self.assertEqual(run(debts.balance("Мобах")).debt, 1_500_000)


# ============================== 2) yangi do'kon: saqlanadi + chiplar / tugmalar ==============================
class NewStorePersistence(unittest.TestCase):
    def test_new_store_persists_and_surfaces_everywhere(self):
        with tempfile.TemporaryDirectory() as tmp:
            sheets = Sheets()
            debts = make(tmp, sheets)
            run(debts.seed_canonical_stores())
            m = run(debts.match_store("Zarina Market"))
            self.assertEqual(m.level, NEW)
            run(debts.purchase(D2, "Zarina Market", "profil", 750_000, "Ali", new_store=True))
            self.assertIn("Zarina Market", summary_names(debts))
            self.assertIn("Zarina Market", debts.warehouse.dir)

            # ♻️ qayta ishga tushish: yangi servis, o'sha SQLite
            again = SD.SupplierDebtService(sheets, Database(Path(tmp) / "zz.db"), TZ)
            again.warehouse = debts.warehouse
            run(again.seed_canonical_stores())
            self.assertIn("Zarina Market", run(again.stores()))
            self.assertEqual(run(again.match_store("zarina market")).canonical, "Zarina Market")
            self.assertEqual(run(again.match_store("Зарина маркет")).canonical, "Zarina Market")

            # 📊 Dashboard chiplari
            svc = EntryService(debts=again, settings=settings())
            opts = run(svc.options("uz", capabilities(None)))
            self.assertEqual(opts["store_chips"][:6], list(CANONICAL_STORES))
            self.assertIn("Zarina Market", opts["store_chips"])
            self.assertEqual(len(opts["store_chips"]), len(set(map(store_key, opts["store_chips"]))))

            # 🔘 bot: «🏪 Do'kon qarzi» tugmalari
            cb = base.Cb()
            run(menus.debt_ops_pick(cb, MnCb(a="dp"), T, admin(), debts=again))
            labels = buttons(cb.message.answers[-1].kb)
            self.assertTrue(labels[0].startswith("🏪 Рустам докон"))
            self.assertTrue(any("Zarina Market" in x for x in labels))

    def test_dashboard_near_match_then_new_store(self):
        with tempfile.TemporaryDirectory() as tmp:
            debts = make(tmp)
            run(debts.seed_canonical_stores())
            svc = EntryService(debts=debts, settings=settings())
            user = admin()
            body = {"kind": "debt_purchase", "store": "Kromka", "amount": "500000", "confirmed_000": True}
            with self.assertRaises(EntryError) as e:
                run(svc.build(user, body, T))
            self.assertEqual((e.exception.code, e.exception.extra["canonical"]), ("near_store", "Фарход кромка"))
            d = run(svc.build(user, dict(body, new_party=True), T))
            self.assertEqual(d.payload["store"], "Kromka")
            self.assertTrue(d.payload["new_store"])
            d2 = run(svc.build(user, dict(body, store="Mobaks"), T))      # yuqori moslik — jim
            self.assertEqual(d2.payload["store"], "Мобах")
            self.assertNotIn("new_store", d2.payload)
            hint = run(svc.store_match("Furnimax"))
            self.assertEqual((hint["level"], hint["canonical"]), ("exact", "Фурнимакс"))

    def test_bot_add_store_near_prompt(self):
        with tempfile.TemporaryDirectory() as tmp:
            debts = make(tmp)
            run(debts.seed_canonical_stores())
            from aiogram.fsm.context import FSMContext
            from aiogram.fsm.storage.base import StorageKey
            from aiogram.fsm.storage.memory import MemoryStorage
            state = FSMContext(MemoryStorage(), StorageKey(bot_id=1, chat_id=1, user_id=1))
            msg = base.Msg("Kromka")
            run(debt_manage.store_add_name(msg, T, admin(), state, debts=debts))
            ans = msg.answers[-1]
            self.assertEqual(ans.text, T["store_near_q"].format(raw="Kromka", canonical="Фарход кромка"))
            self.assertEqual(buttons(ans.kb)[:2], ["✅ Ha, Фарход кромка", T["store_near_new"]])
            msg2 = base.Msg("Mobaks")
            run(debt_manage.store_add_name(msg2, T, admin(), state, debts=debts))
            self.assertIn("Мобах", msg2.answers[-1].text)               # mavjud — dublikat qo'shilmaydi

    def test_ai_near_match_pick_buttons(self):
        with tempfile.TemporaryDirectory() as tmp:
            debts = make(tmp)
            run(debts.seed_canonical_stores())
            a, user = agent(debts), admin()
            c = ctx(user)
            res = run(a.run_tool("draft_store_purchase", {"store": "Kromka", "amount": "500000"}, c))
            self.assertEqual(res["status"], "awaiting_user_choice")
            self.assertEqual(c.picks[0]["canon"], "Фарход кромка")
            msg = base.Msg()
            run(ai_confirm.send_picks(msg, T, user.id, c.picks))
            self.assertIn("Balki «Фарход кромка»", msg.answers[-1].text)
            self.assertEqual(buttons(msg.answers[-1].kb)[:2], ["✅ Ha, Фарход кромка", T["store_near_new"]])
            # ➕ Yangi do'kon sifatida -> qoralama yangi nom bilan (o'xshash nomga bog'lanmaydi)
            key = next(iter(k for k, v in ai_confirm.PICKS.items() if v.get("raw") == "Kromka"))
            cb = base.Cb()
            run(ai_confirm.on_pick(cb, AiPickCb(k=key, i=1), T, user, ai_agent=a))
            did = base.draft_of(cb.message.answers[-1].kb)
            d = a.drafts.take(did) or DRAFTS.take(did)
            self.assertEqual(d.payload["store"], "Kromka")
            self.assertTrue(d.payload.get("new_store"))
            # 🎙 yuqori moslik — tugmasiz, darhol kanonik nom
            c2 = ctx(user)
            run(a.run_tool("draft_store_purchase", {"store": "Mobaks", "amount": "500000"}, c2))
            self.assertEqual(c2.drafts[0].payload["store"], "Мобах")


# ============================== 3) sanalar: «46,372 uzs» -> «16.12.2026» ==============================
class SheetDates(unittest.TestCase):
    def test_parse_sheet_date(self):
        for v in (46372, 46372.0, "46372", "46,372 uzs", "46 372 сум", "16.12.2026", "2026-12-16", "16/12/2026"):
            self.assertEqual(parse_sheet_date(v), "16.12.2026", v)
        for v in ("", None, "abc", 500000, "1,500,000 uzs"):
            self.assertEqual(parse_sheet_date(v), "", v)
        self.assertEqual(SD.SupplierDebtService._cell_day("46,372 uzs"), "2026-12-16")

    def test_plan_skips_formulas_and_numbers(self):
        vals = [["h"] * 7, ["A", 1, 2, 3, "=IFERROR(MAXIFS(...))", "Долг", 46372],
                ["B", 1, 2, 3, "46,372 uzs", "Долг", ""]]
        self.assertEqual(plan_date_repairs(vals, (4, 6)), [{"range": "E3", "values": [["2026-12-16"]]}])

    def test_repair_store_balance_dates(self):
        with tempfile.TemporaryDirectory() as tmp:
            debts = make(tmp)
            ws = summary(debts)
            ws.update([["Мобах", 1500000, 0, 1500000, "46,372 uzs", "Долг", "46,300 uzs"]], "A2:G2")
            res = run(debts.repair_store_balance_dates())
            self.assertEqual(res["fixed"], 2)
            row = ws.grid[1]
            self.assertEqual(parse_sheet_date(row[4]), "16.12.2026")
            self.assertEqual(parse_sheet_date(row[6]), "05.10.2026")
            self.assertEqual(SD.SupplierDebtService._num(row[1]), 1_500_000)      # pul ustunlari tegilmagan
            fmts = {(f["range"]["sheetId"], f["range"]["startColumnIndex"]): f["cell"]["userEnteredFormat"]
                    ["numberFormat"] for f in debts._sheets.spreadsheet.formats}
            for col in (4, 6):
                self.assertEqual(fmts[(ws.id, col)], {"type": "DATE", "pattern": DATE_PATTERN})
            self.assertEqual(DATE_PATTERN, "dd.MM.yyyy")
            self.assertEqual(run(debts.repair_store_balance_dates())["fixed"], 0)  # idempotent

    def test_new_summary_rows_get_date_format(self):
        with tempfile.TemporaryDirectory() as tmp:
            debts = make(tmp)
            run(debts.purchase(D1, "Фурнимакс", "petlya", 300_000, "Ali"))
            run(debts.pay(D3, "Фурнимакс", 300_000, "Ali"))                  # yopiladi -> G yoziladi
            row = summary_names(debts).index("Фурнимакс") + 2
            cols = {f["range"]["startColumnIndex"] for f in debts._sheets.spreadsheet.formats
                    if f["range"].get("startRowIndex") == row - 1 and f["range"].get("endRowIndex") == row
                    and f["range"]["sheetId"] == summary(debts).id}
            self.assertEqual(cols, {1, 4, 6})                              # B:D — «#,##0 "uzs"», E/G — sana
            g = summary(debts).grid[row - 1][6]
            self.assertEqual(parse_sheet_date(g), "16.12.2026")
            self.assertIn('IF(MAX(MAXIFS(', summary(debts).grid[row - 1][4])        # bo'sh do'kon -> «», 1899 emas


# ============================== 4) hisobotlar: tugmalar + AI ==============================
class Reports(unittest.TestCase):
    def _data(self, tmp):
        debts = make(tmp)
        run(debts.seed_canonical_stores())
        run(debts.purchase(D1, "Mobaks", "LDSP", 1_500_000, "Ali"))
        run(debts.purchase(D2, "Мобах", "kromka", 500_000, "Ali"))
        run(debts.pay(D3, "Мобакс", 800_000, "Ali"))
        run(debts.purchase(D1, "Furnimax", "petlya", 300_000, "Ali"))
        run(debts.pay(D2, "Фурнимакс", 300_000, "Ali"))                      # ✅ yopilgan
        return debts

    def test_store_and_overall_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            debts = self._data(tmp)
            rep = run(SR.store_summary(debts, run(SR.resolve(debts, "Mobaks"))))
            self.assertEqual((rep["store"], rep["purchased"], rep["paid"], rep["debt"]),
                             ("Мобах", 2_000_000, 800_000, 1_200_000))
            self.assertEqual((rep["last_operation"], rep["status"], rep["last_closed"]), ("16.12.2026", "Долг", ""))
            self.assertEqual([h["date"] for h in rep["history"]], ["02.12.2026", "10.12.2026", "16.12.2026"])
            self.assertEqual([h["balance"] for h in rep["history"]], [1_500_000, 2_000_000, 1_200_000])
            closed = run(SR.store_summary(debts, "Фурнимакс"))
            self.assertEqual((closed["debt"], closed["status"], closed["last_closed"]), (0, "Закрыт", "10.12.2026"))
            ov = run(SR.overall_summary(debts))
            self.assertEqual((ov["total_purchased"], ov["total_paid"], ov["total_debt"]),
                             (2_300_000, 1_100_000, 1_200_000))
            self.assertEqual(ov["stores"][0]["store"], "Мобах")
            self.assertEqual(ov["stores"][0]["last_operation"], "16.12.2026")

    def test_bot_buttons_store_and_overall(self):
        with tempfile.TemporaryDirectory() as tmp:
            debts = self._data(tmp)
            user = admin()
            msg = base.Msg()
            run(menus.debts_menu(msg, T, user, debts=debts))
            self.assertIn(T["btn_overall_report"], buttons(msg.answers[-1].kb))
            bals = run(debts.balances(include_closed=True))
            i = next(k for k, b in enumerate(bals) if b.store == "Мобах")
            cb = base.Cb()
            run(menus.store_report(cb, MnCb(a="st", i=i), T, user, debts=debts))
            text = cb.message.answers[-1].text
            for part in ("Мобах", "Jami olingan: <b>2,000,000 uzs</b>", "To'langan qismi: <b>800,000 uzs</b>",
                         "Qolgan joriy qarz: <b>1,200,000 uzs</b>", "Oxirgi operatsiya: <b>16.12.2026</b>",
                         "02.12.2026", "10.12.2026"):
                self.assertIn(part, text)
            self.assertIn(T["btn_store_pdf"], buttons(cb.message.answers[-1].kb))
            cb2 = base.Cb()
            run(menus.overall_report(cb2, T, user, debts=debts))
            text2 = cb2.message.answers[-1].text
            for part in ("Jami olingan: <b>2,300,000 uzs</b>", "Jami to'langan: <b>1,100,000 uzs</b>",
                         "Jami qolgan qarz: <b>1,200,000 uzs</b>", "Фурнимакс", "oxirgi: 16.12.2026"):
                self.assertIn(part, text2)

    def test_ai_agent_reports_any_spelling(self):
        with tempfile.TemporaryDirectory() as tmp:
            debts = self._data(tmp)
            a, user = agent(debts), admin()
            res = run(a.run_tool("get_supplier_debts", {"store": "Mobaks"}, ctx(user)))
            self.assertEqual((res["report"], res["store"], res["purchased"], res["paid"], res["remaining_debt"]),
                             ("store", "Мобах", 2_000_000, 800_000, 1_200_000))
            self.assertEqual(res["last_operation"], "16.12.2026")
            self.assertEqual(len(res["history"]), 3)
            res2 = run(a.run_tool("get_supplier_debts", {"store": "Furnimax"}, ctx(user)))
            self.assertEqual((res2["remaining_debt"], res2["last_closed"]), (0, "10.12.2026"))
            ov = run(a.run_tool("get_supplier_debts", {}, ctx(user)))
            self.assertEqual((ov["report"], ov["total_purchased"], ov["total_paid"], ov["total_debt_sum"]),
                             ("overall", 2_300_000, 1_100_000, 1_200_000))
            self.assertTrue(all("last_operation" in s for s in ov["stores"]))

    def test_order_stores(self):
        self.assertEqual(order_stores(["Zeta", "Мобах", "Alfa", "Рустам докон"], {"Zeta": 5})[:4],
                         ["Рустам докон", "Мобах", "Zeta", "Alfa"])


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]] + [a for a in sys.argv[1:] if a.startswith("-")], verbosity=1)
