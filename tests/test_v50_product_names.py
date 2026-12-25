"""v50: «mahsuloti», «tovari», «kram», «-dan», «-ni» kabi qo'shimchalar mahsulot topishga xalaqit bermaydi.

Run: `python tests/test_v50_product_names.py .`"""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_v43_sync_voice_dates as V  # noqa: E402  (REPO yo'lini ham sozlaydi)

from app.services import credit_inflow as CI  # noqa: E402
from app.services import product_clean as PQ  # noqa: E402
from app.services.ai_agent import NEW_PRODUCT, AIAgent, _new_name, _new_unit, missing_product  # noqa: E402

NAMES = ["Mix", "Salaska 50", "Salaska 45", "Петля прямая", "Петля накладная", "Саморез 3x16", "Ручка 128 мм",
         "Ручка", "Кромка 22", "Фалга", "Расходный материал", "Клей Мебельный"]
CATALOG = [SimpleNamespace(name=n, unit="шт", pack=1.0, stock=10.0, category="", avg_price=0.0) for n in NAMES]
run = V.run


def hit(query):
    product, cands = AIAgent._match_product(query, CATALOG)
    return (product.name if product else None), cands


class Matching(unittest.TestCase):
    def test_mix(self):
        for q in ("Mix", "Mix mahsuloti", "Mix mahsulot", "Mix kram", "Mix tovari", "mix materialidan",
                  "Mix 48 kg", "Mix kilogramm", "Mix маҳсулотидан", "Mix moli", "Mixdan"):
            self.assertEqual(hit(q), ("Mix", []), q)
            self.assertEqual(CI.match(q, CATALOG).name, "Mix", q)

    def test_salaska_50(self):
        for q in ("Salaska 50 mahsulotidan", "Salaska 50dan", "Salaska 50 mahsuloti", "Salaska 50ni",
                  "Salaska 50 dan", "Salaska 50 ga", "Саласка 50 маҳсулотлари", "Salaska 50 mahsulotlaridan"):
            self.assertEqual(hit(q), ("Salaska 50", []), q)
            self.assertEqual(CI.match(q, CATALOG).name, "Salaska 50", q)

    def test_other_products_and_picker(self):
        for q in ("Samorez tovari", "Samorezni", "Samorezdan", "Samorez mahsulotidan"):
            self.assertEqual(hit(q), ("Саморез 3x16", []), q)
        for q in ("Petlya mahsulotidan", "Petlyadan", "Петлядан"):
            product, cands = hit(q)
            self.assertIsNone(product, q)
            self.assertEqual(sorted(cands), ["Петля накладная", "Петля прямая"], q)
        self.assertEqual(hit("Ruchkadan"), ("Ручка", []))
        self.assertEqual(hit("Ruchka 128 mm"), ("Ручка 128 мм", []))

    def test_names_ending_like_suffixes_are_safe(self):
        for q, want in (("Falga", "Фалга"), ("Falgadan", "Фалга"), ("Ruchka", "Ручка"),
                        ("Расходный материал", "Расходный материал"), ("Kromka 22", "Кромка 22")):
            self.assertEqual(hit(q), (want, []), q)

    def test_other_number_is_never_taken_silently(self):
        product, _cands = hit("Salaska 60dan")
        self.assertIsNone(product)

    def test_unknown_is_clean(self):
        for q in ("Zanjir mahsulotidan", "Zanjirdan", "Zanjir kram", "Zanjir tovari", "Zanjirni"):
            self.assertEqual(hit(q), (None, []), q)
            self.assertEqual(_new_name(q), "Zanjir", q)
        for name in ("Falga", "Voronka", "Sim 2 mm", "Kardan", "Televizor kronshteyni", "Balkon ekrani"):
            self.assertEqual(PQ.new_name(name), name)
        self.assertEqual(_new_unit("kram"), "кг")
        self.assertEqual(missing_product("Zanjirdan qancha", [("search_products", {"query": "Zanjirdan"},
                                                               {"matches": []})]), "Zanjir")


class Flows(V.Base):
    """AI vositalari orqali: mavjud tovar — to'g'ri karta, yangi tovar — toza nom bilan «qo'shib, kirim qilamizmi»."""

    def test_inflow_and_outflow_use_the_existing_product(self):
        for q in ("Ручка mahsuloti", "Ruchka kram", "Ruchkadan", "Ruchka tovari"):
            c = self.tool("draft_inflow", product=q, quantity=48, unit="kg")
            (d,), = [c.drafts]
            self.assertEqual((d.payload["name"], d.payload.get("new_product"), c.picks), ("Ручка", None, []), q)
        c = self.tool("draft_outflow", product="Ruchka mahsulotidan", quantity=1, recipient="Самад уста",
                      new_recipient="yes")
        self.assertEqual(c.drafts[0].payload["name"], "Ручка")

    def test_unknown_product_offers_clean_new_name(self):
        c = self.tool("draft_inflow", product="Zanjir mahsulotidan", quantity=3, unit="kg")
        self.assertEqual((c.drafts[0].payload["name"], c.drafts[0].payload["new_product"]), ("Zanjir", True))
        self.assertNotIn(NEW_PRODUCT, str(c.picks))


if __name__ == "__main__":
    unittest.main(argv=sys.argv[:1])
