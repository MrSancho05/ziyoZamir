"""v28 Phase 2: «Остатки и Расходы» -> `#,##0" uzs"` (yig'indi qatorlari ham), Boss davr so'rovlari.
unittest; `python tests/test_v28_period.py <repo>`."""
import asyncio
import sys
import unittest
from datetime import date
from types import SimpleNamespace
from zoneinfo import ZoneInfo

REPO = sys.argv[1] if len(sys.argv) > 1 and __import__("os").path.isdir(sys.argv[1] + "/app") else "."
sys.path.insert(0, REPO)
from app.core.permissions import Role  # noqa: E402
from app.services import sheet_format as sf  # noqa: E402
from app.services.period_query import parse_period, wants_history  # noqa: E402

T = date(2026, 12, 4)                     # payshanba (Asia/Tashkent)


class T1Inventory(unittest.TestCase):
    VALUES = [["Итого стоимость склада:", "", "", "", "=SUM(E4:E100)", "=SUM(F4:F100)"],
              [""],
              ["Наименование товара", "Ед. изм.", "Остаток", "Средняя цена (сум)", "Сумма остатка (сум)",
               "Сумма расхода (сум)", "Мин. остаток"],
              ["Петля", "шт", 8, "=IFERROR(AVERAGEIF(...),0)", "=ROUND(C4*D4, 0)", "=ROUND(SUMIFS(...), 0)", 3]]

    def test_columns_and_summary_rows(self):
        hdr, cols = sf.inventory_money_columns(self.VALUES)
        self.assertEqual((hdr, cols), (2, [3, 4, 5]))
        reqs = sf.inventory_requests(7, self.VALUES)
        ranges = [r["repeatCell"]["range"] for r in reqs]
        for c in (3, 4, 5):
            self.assertIn({"sheetId": 7, "startRowIndex": 0, "endRowIndex": 2, "startColumnIndex": c,
                           "endColumnIndex": c + 1}, ranges)                     # yig'indi qatorlari (yuqorida)
            self.assertIn({"sheetId": 7, "startRowIndex": 3, "startColumnIndex": c, "endColumnIndex": c + 1},
                          ranges)                                                 # ma'lumot + kelajak qatorlari
        for r in reqs:
            self.assertEqual(r["repeatCell"]["cell"]["userEnteredFormat"]["numberFormat"]["pattern"], '#,##0" uzs"')
            self.assertEqual(r["repeatCell"]["fields"], "userEnteredFormat.numberFormat")

    def test_build_requests_for_tab_never_touches_formulas(self):
        reqs = sf.build_requests("Остатки и Расходы 2026", 7, self.VALUES)
        self.assertTrue(all("repeatCell" in r for r in reqs))             # faqat format, qiymat yozilmaydi
        self.assertFalse(sf.text_to_number_updates("Остатки и Расходы 2026", self.VALUES))
        self.assertTrue(sf.build_requests("Остатки и Расходы 2027", 7, self.VALUES))   # yangi yil varag'i ham

    def test_quantity_columns_untouched(self):
        cols = {r["repeatCell"]["range"]["startColumnIndex"] for r in sf.build_requests("Остатки и Расходы 2026", 1,
                                                                                         self.VALUES)}
        self.assertNotIn(2, cols)                                         # «Остаток» — miqdor
        self.assertNotIn(6, cols)                                         # «Мин. остаток»


class T2Periods(unittest.TestCase):
    CASES = {
        "bugun": ("day", "2026-12-04", "2026-12-04"),
        "kecha": ("day", "2026-12-03", "2026-12-03"),
        "03.12.2026": ("day", "2026-12-03", "2026-12-03"),
        "shu hafta": ("week", "2026-11-30", "2026-12-04"),
        "o'tgan hafta": ("week", "2026-11-23", "2026-11-29"),
        "shu oy": ("month", "2026-12-01", "2026-12-04"),
        "noyabr oyi": ("month", "2026-11-01", "2026-11-30"),
        "kuzgi mavsum": ("season", "2026-09-01", "2026-11-30"),
        "4-chorak": ("quarter", "2026-10-01", "2026-12-04"),
        "2026 yil": ("year", "2026-01-01", "2026-12-04"),
        "15.11.2026 dan 04.12.2026 gacha": ("range", "2026-11-15", "2026-12-04"),
        "сегодня": ("day", "2026-12-04", "2026-12-04"),
        "прошлая неделя": ("week", "2026-11-23", "2026-11-29"),
        "4 квартал": ("quarter", "2026-10-01", "2026-12-04"),
        "с 01.10.2026 по 31.10.2026": ("range", "2026-10-01", "2026-10-31"),
        "oxirgi 10 kun": ("range", "2026-11-25", "2026-12-04"),
        "o'tgan yil": ("year", "2025-01-01", "2025-12-31"),
    }

    def test_cases(self):
        for text, (kind, a, b) in self.CASES.items():
            p = parse_period(text, T)
            self.assertIsNotNone(p, text)
            self.assertEqual((p.kind, p.start.isoformat(), p.end.isoformat()), (kind, a, b), text)

    def test_not_a_period(self):
        for text in ("kirim yozuvlari", "Akfa qarzi", "yozuvni o'chir"):
            self.assertIsNone(parse_period(text, T), text)

    def test_history_only_when_asked(self):
        self.assertTrue(wants_history("Akfaga qachon qancha to'langan?"))
        self.assertTrue(wants_history("когда сколько платили"))
        self.assertFalse(wants_history("noyabr oyi qarz qancha"))


class FakeDebts:
    def __init__(self):
        self.e = [SimpleNamespace(day="2026-11-10", store="Akfa", purchase=3_000_000, paid=0),
                  SimpleNamespace(day="2026-11-20", store="Akfa", purchase=0, paid=1_000_000),
                  SimpleNamespace(day="2026-10-01", store="Akfa", purchase=0, paid=500_000)]

    async def balances(self, include_closed=False):
        return [SimpleNamespace(store="Akfa", debt=2_000_000, last_closed="2026-10-01")]

    async def period_totals(self, s, e):
        rows = [x for x in self.e if s.isoformat() <= x.day <= e.isoformat()]
        return sum(x.purchase for x in rows), sum(x.paid for x in rows)

    async def find_store(self, name):
        return "Akfa", []

    async def entries(self, store="", day=None, text="", kind="", limit=30):
        return [x for x in self.e if kind != "payment" or x.paid > 0]


class T3Tool(unittest.TestCase):
    def setUp(self):
        from app.services.ai_agent import AIAgent, Ctx
        self.agent = AIAgent("", "", ZoneInfo("Asia/Tashkent"))
        self.agent._debts = FakeDebts()
        self.agent.today = lambda: T
        self.ctx = Ctx(1, Role.BOSS, "uz")

    def run_tool(self, **kw):
        return asyncio.run(self.agent._t_period_report(self.ctx, **kw))

    def test_registered_for_boss_and_admin(self):
        for role in (Role.BOSS, Role.ADMIN):
            self.assertIn("period_report", {t.name for t in self.agent.tools_for(role)})
        self.assertNotIn("period_report", {t.name for t in self.agent.tools_for(Role.STOREKEEPER)})

    def test_debt_period_without_history(self):
        r = self.run_tool(period="noyabr oyi", sections="qarz")
        self.assertEqual(r["period"], ["2026-11-01", "2026-11-30"])
        self.assertEqual(r["qarz"]["period_purchased"], 3_000_000)
        self.assertEqual(r["qarz"]["period_paid"], 1_000_000)
        self.assertEqual(r["qarz"]["active_unpaid_text"], "2,000,000 uzs")
        self.assertNotIn("payment_history", r["qarz"])
        self.assertNotIn("kirim", r)

    def test_history_when_asked(self):
        r = self.run_tool(period="2026 yil", sections="qarz", store="Akfa", history="yes")
        self.assertEqual([p["paid_text"] for p in r["qarz"]["payment_history"]], ["1,000,000 uzs", "500,000 uzs"])
        self.assertEqual(r["qarz"]["closures"], [{"store": "Akfa", "closed_on": "2026-10-01"}])

    def test_unknown_period(self):
        self.assertIn("error", self.run_tool(period="qandaydir"))


if __name__ == "__main__":
    res = unittest.main(argv=[sys.argv[0], "-v"], exit=False).result
    print(f"test_v28_period {'OK' if res.wasSuccessful() else 'FAIL'} ({res.testsRun} tests, "
          f"{len(res.failures)} failures, {len(res.errors)} errors)")
    sys.exit(0 if res.wasSuccessful() else 1)
