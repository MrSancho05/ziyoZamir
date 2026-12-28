"""v54: bitta xabardagi 2+ mahsulot — bitta karta; «polugarbatiy» / «petlya» moslashtirish; «Dilmurod akaga» usta."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import app.handlers  # noqa: E402,F401
import test_v43_sync_voice_dates as V43  # noqa: E402
import test_voice_ai_upgrades as VA  # noqa: E402
from bot_env import World  # noqa: E402

from app.core.permissions import Role  # noqa: E402
from app.services import name_match as NM, payment_actors as PA, undo  # noqa: E402
from app.services.ai_agent import AIAgent  # noqa: E402
from app.services.i18n_names import set_name_overrides  # noqa: E402
from app.services.product_catalog import CANON  # noqa: E402
from app.services.resolve import resolve_master_name  # noqa: E402

run = V43.run
GARB, POLU, PRYAM, OYNA = "Петля горбатая", "Петля полугорбатая", "Петля прямая", "Петля для стекла"
STOCK = {GARB: 740, PRYAM: 650, POLU: 250, OYNA: 6}
UZ = {r: u for r, u, _c in CANON}
USTA = "Дилмурод уста"
MASTERS = ["Шавкат уста", "Бегзод уста", USTA, "Самат уста"]


def out(product, qty, who="Dilmurod aka"):
    args = {"product": product, "quantity": qty}
    if who:
        args["recipient"] = who
    return "draft_outflow", args


THREE = [out("petlya garbati", 8), out("petlya pryamoy", 8), out("petlya polugarbatiy", 2)]


class Base(World):
    def setUp(self):
        super().setUp()
        set_name_overrides({})
        self.addCleanup(set_name_overrides, {})
        head = ["Ед. изм.", "Мастера", "Ответственные", "Наименование товара (RU)", "Наименование (UZ Lotin)",
                "Наименование (UZ Кирилл)", "Поставщики"]
        self.book.seed("Справочник", [head] + [
            ["шт" if i == 0 else "", m, "", n, UZ[n], "", "Akfa" if i == 0 else ""]
            for i, (m, n) in enumerate(zip(MASTERS, STOCK))])
        # qoldiq ustuni (D) — haqiqiy jadvaldagidek formula: boshlang'ich + Приход − Расход
        self.book.seed("Остатки и Расходы", [V43.V.INV_H] + [
            [n, "Фурнитура", "шт", f"=L{i}-K{i}", 1000, 0, "", 10000, q,
             f"=SUMIFS('Приход'!D:D,'Приход'!B:B,A{i})", f"=SUMIFS('Расход'!C:C,'Расход'!B:B,A{i})", f"=I{i}+J{i}"]
            for i, (n, q) in enumerate(STOCK.items(), start=2)])
        set_name_overrides({r: {"uz": u, "cyrl": c} for r, u, c in CANON})
        self.wh.invalidate()
        undo.install(self.db, 30, warehouse=self.wh, debts=self.debts, flows=self.flows(), settings=V43.settings())
        self.addCleanup(undo.uninstall)

    def speak(self, said, calls, role=Role.ADMIN):
        self.agent._client = VA.FakeGemini(speech=said, script={"berdim": calls, "keldi": calls})
        p = self.phone(role)
        p.say(said)
        return p

    def stock(self):
        return {p.name: int(p.stock) for p in run(self.wh.catalog(force=True))}

    def rows(self, title="Расход"):
        import test_zero_corruption_all_sheets as Z
        return [r for r in Z.tab(self.book, title).grid[1:] if any(str(c).strip() for c in r)]


class Matching(unittest.TestCase):
    def setUp(self):
        from types import SimpleNamespace
        set_name_overrides({r: {"uz": u, "cyrl": c} for r, u, c in CANON})
        self.addCleanup(set_name_overrides, {})
        self.catalog = [SimpleNamespace(name=r, unit="шт", stock=1, pack=1) for r, _u, _c in CANON]

    def hit(self, said):
        product, cands = AIAgent._match_product(said, self.catalog)
        return product.name if product else cands

    def test_polugarbati_spellings(self):
        for said in ("petlya polugarbati", "petlya polugarbatiy", "petlya polugarbat", "polugarbatiy",
                     "polu garbati", "polugorbati", "polugorbatiy", "полугорбатый", "петля полугорбатый",
                     "Petlya polugarbatiy 2 ta", "polugarbatiy petlya"):
            self.assertEqual(self.hit(said), POLU, said)

    def test_siblings_resolve_exactly(self):
        for want, said in ((PRYAM, ("petlya pryamoy", "pryamoy", "pryamoy petlya", "прямой", "петля прямой")),
                           (GARB, ("petlya garbati", "petlya garbatiy", "garbatiy", "gorbati", "горбатый"))):
            for s in said:
                self.assertEqual(self.hit(s), want, s)

    def test_family_shows_every_variant(self):
        for said in ("petlya", "петля", "petlyadan", "petlya qandaydir"):
            self.assertEqual(set(self.hit(said)), {PRYAM, GARB, POLU, OYNA}, said)
        self.assertEqual(NM.family("Samadga petlya 5", [r for r, _u, _c in CANON]), [])    # gap — oila emas

    def test_dilmurod_resolves(self):
        masters = MASTERS + ["Алака"]
        for said in ("Dilmurod akaga", "Dilmurod aka", "Dilmurodga", "Dilmurod ustaga", "Дилмурод акага", "Dilmurod"):
            self.assertEqual(resolve_master_name(said, masters)[0], USTA, said)


class Single(Base):
    def test_polugarbatiy_voice_goes_straight_to_the_card(self):
        p = self.speak("Dilmurod akaga ikkita petlya polugarbatiy berdim.", [out("petlya polugarbatiy", 2)])
        self.assertEqual(len(p.mine), 1, [m.text for m in p.mine])
        self.assertIn("Petlya polugarbati", p.text)
        self.assertIn(USTA, p.text)
        self.assertIn("2 dona", p.text)
        self.assertNotIn("Qaysi birini", p.text)
        self.assertNotIn("Kimga berilganini", p.text)

    def test_petlya_lists_all_variants_in_one_message(self):
        p = self.speak("Dilmurod akaga ikkita petlya berdim", [out("petlya", 2)])
        self.assertEqual(len(p.mine), 1, [m.text for m in p.mine])
        labels = " | ".join(p.labels())
        for name, qty in STOCK.items():
            self.assertIn(f"{UZ[name]} ({qty} dona)", labels)


class Batch(Base):
    def test_three_items_one_card_one_receipt_one_undo(self):
        p = self.speak("Dilmurod akaga 8 ta petlya garbati, 8 ta petlya pryamoy, 2 ta petlya polugarbatiy berdim",
                       THREE)
        self.assertEqual(len(p.mine), 1, [m.text for m in p.mine])
        self.assertIn(f"CHIQIM — {USTA}", p.text)
        for line in ("Petlya garbati — 8 dona (740 → 732)", "Petlya pryamoy — 8 dona (650 → 642)",
                     "Petlya polugarbati — 2 dona (250 → 248)"):
            self.assertIn(line, p.text)
        self.assertEqual(p.labels(), ["✅ Hammasini saqlash", "❌ Bekor qilish"])
        self.assertEqual(self.rows(), self.rows()[:2])                    # tasdiqlanmaguncha hech narsa

        p.tap("✅ Hammasini saqlash")
        self.assertEqual(len(p.mine), 1, [m.text for m in p.mine])
        self.assertIn("Saqlandi — 3 ta mahsulot", p.text)
        self.assertEqual(p.labels(), [p.t["un_btn"]])
        self.assertEqual(len(self.rows()), 5)
        self.assertEqual({r[4] for r in self.rows()[2:]}, {USTA})
        self.assertEqual(self.stock(), {GARB: 732, PRYAM: 642, POLU: 248, OYNA: 6})

        p.tap(p.t["un_btn"])
        self.assertEqual(self.stock(), STOCK)
        self.assertEqual(len(self.rows()), 2)

    def test_ambiguous_row_is_chosen_inside_the_same_card(self):
        p = self.speak("Dilmurod akaga 8 ta petlya garbati va 2 ta petlya berdim",
                       [out("petlya garbati", 8), out("petlya", 2)])
        self.assertEqual(len(p.mine), 1)
        self.assertIn("2. ❓ «petlya»", p.text)
        self.assertNotIn("✅ Hammasini saqlash", p.labels())
        self.assertEqual(sum(label.startswith("📦") for label in p.labels()), 4)
        p.tap("📦 Petlya polugarbati (250 dona)")
        self.assertEqual(len(p.mine), 1)
        self.assertIn("2. ✅ Petlya polugarbati — 2 dona (250 → 248)", p.text)
        p.tap("✅ Hammasini saqlash")
        self.assertEqual(self.stock()[POLU], 248)

    def test_missing_master_is_asked_on_the_card(self):
        p = self.speak("8 ta petlya garbati, 8 ta petlya pryamoy berdim",
                       [out("petlya garbati", 8, ""), out("petlya pryamoy", 8, "")])
        self.assertEqual(len(p.mine), 1)
        self.assertIn("Kimga berildi?", p.text)
        self.assertIn(f"👷 {USTA}", p.labels())
        p.tap(f"👷 {USTA}").tap("✅ Hammasini saqlash")
        self.assertEqual({r[4] for r in self.rows()[2:]}, {USTA})

    def test_negative_stock_row_is_blocked(self):
        p = self.speak("Dilmurod akaga 8 ta petlya garbati, 9 ta oyna petlya berdim",
                       [out("petlya garbati", 8), out("oyna uchun petlya", 9)])
        self.assertIn("⛔", p.text)
        self.assertIn("faqat 6", p.text)
        p.tap("✅ Saqlash (1 ta)")
        self.assertEqual(self.stock(), {**STOCK, GARB: 732})

    def test_skip_row_and_cancel(self):
        p = self.speak("Dilmurod akaga 8 ta petlya garbati va 2 ta petlya berdim",
                       [out("petlya garbati", 8), out("petlya", 2)])
        p.tap("⏭ Bu qatorsiz")
        self.assertIn("✅ Saqlash (1 ta)", p.labels())
        p.tap("❌ Bekor qilish")
        self.assertEqual(p.labels(), [])
        self.assertEqual(self.stock(), STOCK)

    def test_failure_midway_writes_nothing(self):
        p = self.speak("Dilmurod akaga 8 ta petlya garbati, 8 ta petlya pryamoy berdim", THREE[:2])

        async def boom(*a, **kw):
            raise RuntimeError("sheets")
        original, self.wh.remember_name = self.wh.remember_name, boom       # qatorlar yozilgach yiqiladi
        p.tap("✅ Hammasini saqlash")
        self.wh.remember_name = original
        self.assertIn("Saqlanmadi", p.text)
        self.assertEqual(self.stock(), STOCK)
        self.assertEqual(len(self.rows()), 2)
        p.tap("✅ Hammasini saqlash")                                     # qayta urinish
        self.assertEqual(len(self.rows()), 4)

    def test_inflow_batch_pay_once_one_receipt_undo(self):
        calls = [("draft_inflow", {"product": UZ[n], "quantity": 5, "price_per_unit": 1000, "supplier": "Akfa"})
                 for n in (GARB, PRYAM)]
        p = self.speak("Akfadan 5 ta petlya garbati va 5 ta petlya pryamoy keldi", calls)
        self.assertEqual(len(p.mine), 1)
        self.assertEqual(p.labels(), ["💳 Qarzga", "✅ To'langan", "❌ Bekor qilish"])
        p.tap("💳 Qarzga").tap("Асил")
        self.assertIn("Saqlandi — 2 ta mahsulot", p.mine[0].text)
        self.assertEqual(self.stock(), {**STOCK, GARB: 745, PRYAM: 655})
        self.assertEqual(self.debt("Akfa"), 10_000)
        p.tap(p.t["un_btn"], p.mine[0])
        self.assertEqual(self.stock(), STOCK)
        self.assertEqual(self.debt("Akfa"), 0)

    def test_mixed_batch_rolls_back_both_sides_and_retries(self):
        calls = [("draft_inflow", {"product": UZ[GARB], "quantity": 5, "price_per_unit": 1000, "supplier": "Akfa"}),
                 out("petlya pryamoy", 3)]
        p = self.speak("5 ta petlya garbati keldi, 3 ta petlya pryamoy berdim", calls)
        self.assertEqual(len(p.mine), 1)

        async def boom(*a, **kw):
            raise RuntimeError("sheets")
        original, self.wh.remember_name = self.wh.remember_name, boom
        p.tap("💳 Qarzga").tap("Асил")
        self.wh.remember_name = original
        self.assertIn("Saqlanmadi", p.text)
        self.assertEqual(self.stock(), STOCK)
        self.assertEqual(self.debt("Akfa"), 0)
        p.tap("✅ Hammasini saqlash")
        self.assertEqual(self.stock(), {**STOCK, GARB: 745, PRYAM: 647})
        self.assertEqual(self.debt("Akfa"), 5_000)

    def test_purchase_card_in_same_answer_is_not_recorded_twice(self):
        calls = [("draft_store_purchase", {"store": "Akfa", "amount": "10 000", "description": "petlya garbati 5 dona"}),
                 ("draft_inflow", {"product": UZ[GARB], "quantity": 5}),
                 ("draft_inflow", {"product": UZ[PRYAM], "quantity": 2, "supplier": "Akfa"})]
        p = self.speak("Akfadan petlya keldi", calls)
        cards = " ".join(m.text for m in p.mine)
        self.assertEqual(cards.count("Petlya garbati"), 1, cards)

    def test_inflow_batch_new_payer_name_is_saved(self):
        calls = [("draft_inflow", {"product": UZ[n], "quantity": 5, "price_per_unit": 1000, "supplier": "Akfa"})
                 for n in (GARB, PRYAM)]
        p = self.speak("Akfadan 5 ta petlya garbati va 5 ta petlya pryamoy keldi", calls)
        p.tap("✅ To'langan").tap("💳 Karta").tap("➕ Yangi").say("Bobur aka")
        self.assertIn("Saqlandi — 2 ta mahsulot", p.text)
        self.assertEqual(self.debt("Akfa"), 0)
        self.assertEqual(self.stock()[GARB], 745)
        self.assertIn("Bobur aka", run(PA.names(self.debts._db, PA.PAYER)))


if __name__ == "__main__":
    unittest.main()
