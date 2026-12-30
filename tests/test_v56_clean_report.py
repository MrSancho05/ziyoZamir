"""v56: ranglar jadval ichida, bo'sh «Column N» ustunlari, toza «Товар / Описание», 📊 Skladchi to'lov hisoboti."""
import copy
import sys
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
import app.handlers  # noqa: E402,F401
import test_voice_ai_upgrades as VA  # noqa: E402
from fake_google import FakeGoogle  # noqa: E402
from mirror_env import MirrorWorld, run  # noqa: E402

from app.core.permissions import Role  # noqa: E402
from app.keyboards import hubs as H  # noqa: E402
from app.services import pay_report as PR  # noqa: E402
from app.services.debt_text import clean_description, split_description  # noqa: E402
from app.services.sheet_cleanup import cleanup_debt_sheets_sync  # noqa: E402
from app.services.supplier_debts import GREEN, LEDGER_HEADERS, SUMMARY_HEADERS, WHITE  # noqa: E402
from app.services.warehouse import paid_party  # noqa: E402

DEBTS, BALANCE = "Долги магазинам 2026", "Баланс магазинов 2026"
LEDGER, SUMMARY = "Долги магазинам", "Баланс магазинов"          # sinov kitobida yil qo'shimchasisiz
BTN = "📊 To'lov hisoboti"


def today() -> date:
    return datetime.now(ZoneInfo("Asia/Tashkent")).date()


def recording(g) -> list:
    """Google ga ketgan barcha batch_update so'rovlari (format so'rovlari ham)."""
    seen, original = [], g.batch_update

    def batch_update(body):
        seen.extend(copy.deepcopy(body.get("requests", [])))
        return original(body)
    g.batch_update = batch_update
    return seen


def fills(requests, sheet_id):
    return [r["repeatCell"] for r in requests if "repeatCell" in r
            and r["repeatCell"]["range"]["sheetId"] == sheet_id
            and "backgroundColor" in r["repeatCell"]["cell"].get("userEnteredFormat", {})]


class Description(unittest.TestCase):
    def test_hashes_and_shop_tags_are_removed(self):
        cases = {
            "Магазин varag'idan #991450 · Магазин": ("Oziq-ovqat", "shop"),
            "Oziq-ovqat #748314 · Магазин": ("Oziq-ovqat", "shop"),
            "Bozorcha xarajati #CE17F3 · Магазин": ("Bozorcha xarajati", "shop"),
            "bozorcha harajati #7D6F36 · Магазин": ("Bozorcha harajati", "shop"),
            "Oziq-ovqat xarajatlari #E733AC · Магазин": ("Oziq-ovqat xarajatlari", "shop"),
            "Kromka 1*19 — 2 rulon": ("Kromka 1*19 — 2 rulon", ""),
            "Salaska 40 sm — 30 juft": ("Salaska 40 sm — 30 juft", ""),
        }
        for raw, want in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(split_description(raw), want)
                self.assertEqual(clean_description(want[0]), want[0])          # qayta tozalash o'zgartirmaydi


class Painting(MirrorWorld):
    def test_row_colors_stop_at_last_table_column(self):
        seen = recording(self.g)
        run(self.debts.purchase(today(), "Мобах", "Kromka — 2 rulon", 100_000, "Ali"))
        run(self.debts.pay(today(), "Мобах", 40_000, "Ali"))
        run(self.debts.pay(today(), "Мобах", 60_000, "Ali"))
        self.drain()
        for tab, width in ((LEDGER, len(LEDGER_HEADERS)), (SUMMARY, len(SUMMARY_HEADERS))):
            reqs = fills(seen, self.g.sheet(tab).id)
            self.assertTrue(reqs, tab)
            for r in reqs:
                self.assertEqual((r["range"].get("startColumnIndex"), r["range"].get("endColumnIndex")), (0, width))
        self.assertEqual((len(LEDGER_HEADERS), len(SUMMARY_HEADERS)), (10, 8))
        self.assertIn(GREEN, [r["cell"]["userEnteredFormat"]["backgroundColor"]
                              for r in fills(seen, self.g.sheet(LEDGER).id)])

    def test_new_entries_are_stored_clean_and_keep_their_ids(self):
        run(self.debts.purchase(today(), "Мобах", "Магазин varag'idan #991450 · Магазин", 50_000, "Ali",
                                tx_id="tx-991450"))
        row = self.db.query("SELECT * FROM supplier_debts WHERE tx_id = 'tx-991450'")[0]
        self.assertEqual((row["description"], row["source"]), ("Oziq-ovqat", "shop"))
        self.drain()
        cells = [r[2] for r in self.remote_rows(LEDGER)]
        self.assertIn("Oziq-ovqat", cells)
        self.assertFalse([c for c in cells if "#" in c or "Магазин" in c])

    def test_old_rows_in_sqlite_are_cleaned_once(self):
        run(self.db.execute("INSERT INTO supplier_debts(day, store, description, purchase, paid, who, created_at) "
                            "VALUES (?,?,?,?,?,?,?)", (today().isoformat(), "Мобах",
                                                       "Oziq-ovqat #748314 · Магазин", 10_000, 0, "Ali", "x")))
        self.debts._ready = False
        run(self.debts.ensure())
        row = self.db.query("SELECT description, source FROM supplier_debts WHERE created_at = 'x'")[0]
        self.assertEqual((row["description"], row["source"]), ("Oziq-ovqat", "shop"))


class Cleanup(unittest.TestCase):
    def book(self, extra_value=""):
        g = FakeGoogle()
        debts = [list(LEDGER_HEADERS) + ["Column 11"],
                 [46000, "Озиқ-овқат", "Магазин varag'idan #89968D · Магазин", 120000, "", 120000, "Qarz", "Ali", "",
                  "Асил", extra_value]]
        balance = [list(SUMMARY_HEADERS) + ["Column 9"],
                   ["Мобах", 100, 0, 100, 46000, "Qarzdor", "", "Kromka"] + [""]]
        g.seed(DEBTS, debts, table="Table5")
        g.seed(BALANCE, balance, table="Table6")
        return g

    def table_end(self, g, tab):
        return g.sheet(tab).tables[0]["range"]["endColumnIndex"]

    def test_clears_right_of_table_removes_empty_columns_and_cleans_text(self):
        g = self.book()
        seen = recording(g)
        out = cleanup_debt_sheets_sync(g)
        self.assertEqual(out, {"tabs": 2, "columns": 2, "descriptions": 1})
        self.assertEqual((self.table_end(g, DEBTS), self.table_end(g, BALANCE)), (10, 8))
        for tab, width in ((DEBTS, 10), (BALANCE, 8)):
            reqs = fills(seen, g.sheet(tab).id)
            self.assertEqual([(r["range"]["startColumnIndex"], r["range"]["endColumnIndex"],
                               r["cell"]["userEnteredFormat"]["backgroundColor"]) for r in reqs],
                             [(width, 26, WHITE)])
            self.assertEqual(str(g.rows(tab, "FORMATTED")[0][width]), "")
        row = g.rows(DEBTS, "UNFORMATTED")[1]
        self.assertEqual(row[2], "Oziq-ovqat")
        self.assertEqual((row[3], row[5], row[6], row[9]), (120000, 120000, "Qarz", "Асил"))
        self.assertEqual(cleanup_debt_sheets_sync(g), {"tabs": 2, "columns": 0, "descriptions": 0})

    def test_column_with_data_is_never_removed(self):
        g = self.book(extra_value="muhim yozuv")
        cleanup_debt_sheets_sync(g)
        self.assertEqual(self.table_end(g, DEBTS), 11)
        self.assertEqual(g.rows(DEBTS, "FORMATTED")[0][10], "Column 11")
        self.assertEqual(g.rows(DEBTS, "FORMATTED")[1][10], "muhim yozuv")


class Report(MirrorWorld):
    def setUp(self):
        super().setUp()
        self.d = today()
        self.old = self.d - timedelta(days=400)                                   # joriy yil filtriga tushmaydi
        self.agent.today = today                  # sinov dunyosi 18.12 ga qotirilgan — bu yerda haqiqiy «bugun»
        d = self.d
        run(self.debts.purchase(d, "Мобах", "Qarz tovar", 100_000, "Ali", party="Асил"))
        run(self.debts.purchase(d, "Qorasaroy", "Boshqa qarz", 70_000, "Ali", party="Анвар ака"))
        run(self.debts.purchase(self.old, "Мобах", "Eski qarz", 999_000, "Ali", party="Асил"))
        self.inn(5, 2000, d, supplier=paid_party("Akfa", "naqd", "З-З-М"))        # 10 000
        self.inn(3, 1000, d, supplier=paid_party("Мобах", "karta", "Асил"))       # 3 000
        self.inn(2, 4000, d, supplier=paid_party("", "naqd", "Асил"))             # 8 000
        self.inn(1, 7000, self.old, supplier=paid_party("Akfa", "naqd", "З-З-М"))

    def collect(self, start=None, end=None, **kw):
        return run(PR.collect(self.debts, self.wh, start or self.d, end or self.d, **kw))

    def test_filters_by_period_method_and_actor(self):
        self.assertEqual((len(self.collect().lines), self.collect().total), (5, 191_000))
        self.assertEqual(self.collect(method="naqd").total, 18_000)
        self.assertEqual(self.collect(method="karta").total, 3_000)
        self.assertEqual(self.collect(method="qarz").total, 170_000)
        self.assertEqual(self.collect(actor=PR.actor_key("Асил")).total, 111_000)
        self.assertEqual(self.collect(method="naqd", actor=PR.actor_key("ZZM")).total, 10_000)
        self.assertEqual(self.collect(method="qarz", actor=PR.actor_key("Анвар ака")).total, 70_000)
        self.assertEqual(self.collect(self.old, self.old).total, 1_006_000)

    def test_debt_repayment_is_not_counted_as_purchase(self):
        run(self.debts.pay(self.d, "Мобах", 50_000, "Ali"))
        rep = self.collect()
        self.assertEqual((rep.total, rep.repaid, rep.repaid_count), (191_000, 50_000, 1))

    def test_period_bounds(self):
        t = date(2027, 5, 20)
        self.assertEqual(PR.period_bounds("m", t), (date(2027, 5, 1), t))
        self.assertEqual(PR.period_bounds("l", t), (date(2027, 4, 1), date(2027, 4, 30)))
        self.assertEqual(PR.period_bounds("y", t), (date(2027, 1, 1), t))
        self.assertEqual(PR.period_bounds("q1", t), (date(2027, 1, 1), date(2027, 3, 31)))
        self.assertEqual(PR.period_bounds("q4", t), (date(2026, 10, 1), date(2026, 12, 31)))

    def test_text_queries(self):
        t, actors = date(2026, 12, 28), ["З-З-М", "Асил"]
        q = lambda s: PR.parse_query(s, t, actors)                                    # noqa: E731
        got = q("1-dekabrdan 28-dekabrgacha naqdga olinganlarni ko'rsat")
        self.assertEqual((got["s"], got["e"], got["m"], got["a"]), ("2026-12-01", "2026-12-28", "naqd", ""))
        self.assertEqual((q("bu oydagi karta to'lovlari")["m"], q("bu oydagi karta to'lovlari")["p"]), ("karta", "m"))
        self.assertEqual((q("Asilga yozilgan qarzlar")["m"], q("Asilga yozilgan qarzlar")["a"]),
                         ("qarz", PR.actor_key("Асил")))
        got = q("ZZM naqdga olgan narsalar")
        self.assertEqual((got["m"], got["a"]), ("naqd", PR.actor_key("З-З-М")))
        for other in ("qarzlar", "Mobaks qarzi qancha", "Akfaga 2 mln karta", "petlya 10 ta keldi naqd",
                      "karta bilan benzin 500 000 to'lovi", "naqdga olingan", "Asilga 10 ta petlya",
                      "Asilning oyligi qancha", "Asil qancha petlya oldi", "naqd pul qancha qoldi"):
            self.assertIsNone(q(other), other)

    # ---- tugmalar ----
    def test_storekeeper_buttons_filter_and_pdf(self):
        p = self.phone(Role.STOREKEEPER)
        p.say(p.t["btn_h_more"])
        self.assertIn(BTN, p.labels())
        self.assertNotIn(p.t["btn_ai"], p.labels())
        p.tap(BTN)
        self.assertIn("191,000 uzs", p.text)
        self.assertNotIn("Dashboard", " ".join(p.labels()) + p.text)
        self.assertEqual(p.labels(), ["🔎 Filtr", "📄 PDF", "⬅️ Orqaga"])    # 2 qator, 14 tugmali devor yo'q (bo'limdan ochilgan)
        p.tap("🔎 Filtr")
        p.tap("💳 Turi:*").tap("💵 Naqd")
        p.tap("✅ Ko'rsatish")
        self.assertIn("18,000 uzs", p.text)
        p.tap("🔎 Filtr").tap("👤 Kim:*").tap("Асил").tap("✅ Ko'rsatish")
        self.assertIn("8,000 uzs", p.text)
        self.assertNotIn("10,000 uzs", p.text)
        p.tap("🔎 Filtr").tap("💳 Turi:*").tap("Hammasi").tap("✅ Ko'rsatish")
        self.assertIn("111,000 uzs", p.text)
        p.tap("🔎 Filtr").tap("📅 Davr:*").tap("Chorak / Mavsum").tap("1-chorak")
        p.tap("📅 Davr:*").tap("📅 Sana oralig'i")
        p.say("kecha emas")
        self.assertIn("01.12.2026", p.text)                                    # namuna bilan qayta so'raydi
        p.say(f"{self.old:%d.%m.%Y} - {self.old:%d.%m.%Y}")
        self.assertIn(f"{self.old:%d.%m.%Y}", p.text)
        self.assertIn("999,000 uzs", p.text)
        p.tap("📄 PDF")
        docs = [m for name, m in p.bot.calls if name == "SendDocument"]
        self.assertEqual(len(docs), 1)
        self.assertTrue(docs[0].document.data.startswith(b"%PDF"))

    def test_only_storekeeper_gets_the_button_and_master_cannot_open_it(self):
        self.assertIn("payrep", H.hub_acts(Role.STOREKEEPER))
        for role in (Role.MASTER, Role.WORKER):
            self.assertNotIn("payrep", H.hub_acts(role))
        self.assertFalse(H.can(Role.MASTER, "payrep"))
        self.assertNotIn("ai", H.hub_acts(Role.STOREKEEPER))

    # ---- matn va ovoz ----
    def test_text_query_answers_without_gemini(self):
        gemini = VA.FakeGemini(script={})
        self.agent._client = gemini
        p = self.phone(Role.STOREKEEPER)
        p.say("ZZM naqdga olgan narsalar")
        self.assertIn("To'lov hisoboti", p.text)
        self.assertIn("10,000 uzs", p.text)
        self.assertNotIn("8,000 uzs", p.text)
        self.assertEqual(gemini.calls, 0)
        self.assertIn("📄 PDF", p.labels())

    def test_model_tool_returns_the_same_card(self):
        self.agent._client = VA.FakeGemini(script={"hisobla": ("payment_report", {"method": "karta",
                                                                                 "actor": "Asilga"})})
        reply = run(self.agent.ask(77, Role.STOREKEEPER, "uz", "kartadan nima ketganini hisobla"))
        self.assertEqual((reply.report["m"], reply.report["a"], reply.text), ("karta", PR.actor_key("Асил"), ""))


if __name__ == "__main__":
    unittest.main()
