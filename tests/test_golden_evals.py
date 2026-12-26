"""🏆 Golden to'plam: haqiqiy ombor nomlari (66 ta) bo'yicha 35+ jonli ibora — ovoz / matn tahlili o'zgarmasin.

AI modelisiz: bot kodining o'zi (nom tozalash, tutqich / skoba kodlari, sana, summa, do'kon, niyat) tekshiriladi.
Run: `python -m pytest tests/test_golden_evals.py`"""
import sys
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace as NS

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_v45_menus_guide_linking as V45  # noqa: E402
from bot_env import V, World  # noqa: E402
from mirror_env import MirrorWorld  # noqa: E402

from app.core.permissions import Role  # noqa: E402
from app.locales.texts import get_texts  # noqa: E402
from app.services import ai_agent as AA, credit_inflow as CI, money_input as MI, purchase_card as PC  # noqa: E402
from app.services import i18n_names, product_query as PQ, voice_guide as VG  # noqa: E402
from app.services.product_catalog import CANON  # noqa: E402
from app.services.store_resolver import resolve_store_name  # noqa: E402
from app.utils.date_text import mentioned_day  # noqa: E402

T, run, TODAY = get_texts("uz"), V.run, V.TODAY           # 18.12.2026
CATALOG = [NS(name=n[0], unit="шт", pack=1.0, stock=10.0, category="", avg_price=0.0) for n in CANON]

ONE = {                                                    # ibora -> aynan bitta mahsulot
    "Mix mahsuloti": "Гвозди", "Mix mahsulot": "Гвозди", "Mix kram": "Гвозди", "Mix 48 kg": "Гвозди",
    "Mix tovari": "Гвозди",
    "Salaska 50 mahsulotidan": "Салазки 50 см", "Salaska 50dan": "Салазки 50 см", "Salaska 50ni": "Салазки 50 см",
    "12.8 lik ruchka": "Ручка 128 мм", "16 lik ruchka": "Ручка 160 мм", "16 lik": "Ручка 160 мм",
    "19 lik": "Ручка 192 мм", "19.2 lik": "Ручка 192 мм", "19 lik ruchka": "Ручка 192 мм",
    "ef 15 skoba": "Скоба F15",
    "nojka 6 sm": "Ножка мебельная 6 см", "nojka 8 sm": "Ножка мебельная 8 см", "nojka 10 sm": "Ножка мебельная 10 см",
    "ножка 6 см": "Ножка мебельная 6 см", "ножка 8 см": "Ножка мебельная 8 см", "ножка 10 см": "Ножка мебельная 10 см",
    "shpingalet": "Шпингалет", "шпингалет": "Шпингалет", "Kromka PVX 1x35": "Кромка 1×35", "Кромка ПВХ 2×19": "Кромка 2×19",
}
MANY = {                                                   # ibora -> «Qaysi birini nazarda tutdingiz?»
    "Petlya mahsulotidan": "Петля", "Samorez tovari": "Саморез", "skoba": "Скоба", "ruchka": "Ручка"}
DATES = {"20-dekabrga": date(2026, 12, 20), "kecha": date(2026, 12, 17), "20.12": date(2026, 12, 20)}
MONEY = {"50": 50, "100": 100, "150": 150, "50 000": 50_000, "50 ming": 50_000, "2 yarim mln": 2_500_000}


class Golden(unittest.TestCase):
    def test_at_least_35_utterances(self):
        n = len(ONE) + len(MANY) + len(DATES) + len(MONEY) + 12      # + do'kon / niyat testlari
        self.assertGreaterEqual(n, 35)

    def test_one_product(self):
        for said, want in ONE.items():
            with self.subTest(said):
                p, cands = AA.AIAgent._match_product(said, CATALOG)
                self.assertEqual((p.name if p else None, cands), (want, []))
                self.assertEqual(CI.match(said, CATALOG).name, want)

    def test_ambiguous_category_offers_only_that_category(self):
        for said, word in MANY.items():
            with self.subTest(said):
                p, cands = AA.AIAgent._match_product(said, CATALOG)
                self.assertIsNone(p)
                self.assertGreaterEqual(len(cands), 4)
                self.assertTrue(all(word in c for c in cands), cands)

    def test_staple_and_handle_codes(self):
        self.assertEqual(PQ.staple_code(PQ.normalize_query("ef 15 skoba")), "F15")
        for said in ("ji 10 10", "ji 10 10 skoba"):
            self.assertEqual(PQ.staple_code(PQ.normalize_query(said)), "G1010")
        with_g = CATALOG + [NS(name="Скоба G1010", unit="пачка", pack=1.0, stock=1.0, category="", avg_price=0.0)]
        self.assertEqual(AA.AIAgent._match_product("ji 10 10", with_g)[0].name, "Скоба G1010")
        self.assertIn("128", PQ.normalize_query("12.8 lik ruchka"))

    def test_dates(self):
        for said, day in DATES.items():
            self.assertEqual(mentioned_day(said, TODAY), day, said)

    def test_exact_amounts_never_scaled(self):
        for said, n in MONEY.items():
            p = MI.parse_uzs(said)
            self.assertEqual((p.status, p.amount), (MI.OK, n), said)
        for lang in ("uz", "cyrl", "ru"):
            for v in get_texts(lang).values():
                self.assertNotIn("uchta nol", str(v).lower())

    def test_store_cash_and_quiet(self):
        self.assertEqual(resolve_store_name("Mobaks").canonical, "Мобах")
        self.assertTrue(PC.said_cash("naqd"))
        self.assertTrue(PC.is_cash_reply("naqd"))
        self.assertTrue(AA.wants_quiet("rahbarga yuborma"))
        self.assertFalse(AA.wants_quiet("rahbarga yubor"))


class Conversation(World):
    def test_ambiguous_keeps_quantity_master_date(self):
        c = self.tool("draft_outflow", product="petlya", quantity=7, recipient="Самад уста", new_recipient="yes",
                      said="kecha Samadga 7 ta petlya ketdi")
        pk, = c.picks
        self.assertIn(T["prod_pick"], pk["text"])
        self.assertEqual((pk["args"]["quantity"], pk["args"]["recipient"], pk["args"]["date"]), (7, "Самад уста", "2026-12-17"))

    def test_store_correction_moves_the_card(self):
        c = self.tool("draft_store_purchase", store="Акфа", amount="50 000", description="Petlya pryamoy 10 dona")
        if not c.drafts:                                           # noma'lum do'kon: avval so'raladi
            c = self.tool("draft_store_purchase", store="Рустам", amount="50 000", description="Petlya pryamoy 10 dona")
        _m, res = self.say("yo'q, Mobaks")
        self.assertTrue(res)
        d = self.agent.drafts.latest(1, ("debt_purchase",))
        self.assertEqual((d.payload["store"], d.payload["amount"]), ("Мобах", 50_000))


class Buttons(MirrorWorld):
    """Tugmali ➖ Chiqim oynasi ham ovozdagi bilan bir xil tushunadi (Sklad va Usta)."""

    def setUp(self):
        super().setUp()
        old = dict(i18n_names._OVERRIDES)                      # boshqa testlar qoldirgan nomlar aralashmasin
        self.addCleanup(lambda: (i18n_names._OVERRIDES.clear(), i18n_names._OVERRIDES.update(old)))
        i18n_names._OVERRIDES.clear()
        tab = next(x for x in self.g.tabs.values() if x.title == "Остатки и Расходы")
        for i, n in enumerate(CANON, start=5):
            for c, v in enumerate([n[0], "Фурнитура", "шт", 20, 1000, 0, "", 20000]):
                tab.put(i, c, v)
        self.g.engine.reset()
        run(self.m.pull(True))
        self.wh.invalidate()

    def test_storekeeper(self):
        for said, want in (("Salaska 50dan", "Salazka 50 sm"), ("16 lik", "Ruchka 160 mm"), ("19 lik", "Ruchka 192 mm"),
                           ("mix kram", "Mix"), ("ef 15 skoba", "Skoba F15"), ("nojka 8 sm", "Nojka 8 sm"),
                           ("Samadga 2 ta 12.8 lik ruchka", "Ruchka 128 mm</b> — 2 dona")):
            p = self.phone(Role.STOREKEEPER).say("📦 Ombor").tap("➖ Chiqim").say(said)
            self.assertIn(want, p.text, said)

    def test_master(self):
        for said, want in (("Salaska 50", "Salazka 50 sm"), ("16 lik", "Ruchka 160 mm"), ("ef 15 skoba", "Skoba F15"),
                           ("2 ta 12.8 lik ruchka oldim", "Ruchka 128 mm</b> — 2 dona"), ("mix 3 kg", "Mix</b> — 3 dona")):
            p = self.phone(Role.MASTER)
            p.user.master_name = "Самад уста"
            self.assertIn(want, p.say("➖ Chiqim").say(said).text, said)


class Guidance(V45.T3Hints):
    """Ishchi / maosh / davomat / hisobot — hech qachon «omborga qo'shish» emas; hazil / ob-havo — muloyim chegara."""

    def runTest(self):
        pass

    def test_no_add_to_warehouse_for_people(self):
        for said, tool in (("Behruzning maoshi qancha", ("payroll_summary", {"worker": "Behruz"}, {"error": "x"})),
                           ("Sanjar bugun kelganmi", ("attendance_summary", {}, {"error": "x"})),
                           ("oylik hisobot", ("period_report", {}, {"error": "x"}))):
            self.assertEqual(AA.missing_product(said, [tool]), "", said)

    def test_unclear_report_gets_report_examples(self):
        r = self.ask("hisobot", T["ai_offtopic"], role=Role.BOSS)
        self.assertNotEqual(r.text, T["ai_offtopic"])
        self.assertIn("hisobot", r.text.lower())
        self.assertNotIn("petlya", r.text.lower())
        self.assertFalse(VG.is_refusal(r.text))

    def test_off_topic_is_polite(self):
        for said in ("ob-havo qanday", "bitta hazil aytib ber"):
            self.assertEqual(self.ask(said, T["ai_offtopic"], role=Role.BOSS).text, T["ai_offtopic"], said)


if __name__ == "__main__":
    unittest.main(argv=sys.argv[:1])
