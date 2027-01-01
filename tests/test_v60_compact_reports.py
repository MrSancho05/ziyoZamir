"""v60: qisqa sahifalangan javoblar, 🔎 Filtr ortidagi filtrlar va mahsulot kartasida «Oxirgi narx»."""
import re
import sys
import unittest
from unittest import mock
from datetime import date
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
import app.handlers  # noqa: E402,F401
import test_voice_ai_upgrades as VA  # noqa: E402
from mirror_env import MirrorWorld, run  # noqa: E402

from app.core.permissions import Role  # noqa: E402
from app.locales.texts import get_texts  # noqa: E402
from app.services import pages, voice_guide as VG  # noqa: E402

PETLYA, DAY, TODAY = "Петля прямой", date(2026, 12, 29), date(2026, 12, 30)
ENTRY = re.compile(r"^• ", re.M)                                    # hisobotdagi bitta yozuv


class Base(MirrorWorld):
    def setUp(self):
        super().setUp()
        self.wh.today = self.agent.today = lambda: TODAY
        today = mock.patch("app.handlers.pay_report._today", lambda settings=None: TODAY)   # sahifa / filtr tugmalari
        today.start()
        self.addCleanup(today.stop)
        self.t = get_texts("uz")
        self.agent._client = VA.FakeGemini()
        self.users = 200

    def admin(self, role=Role.ADMIN):
        self.users += 1                                             # har safar yangi odam — «kuting» yo'q
        return self.phone(role, self.users)

    def many(self, n=7):
        """Dunyoda allaqachon 2 ta «Ручка» kirimi bor (01.12, 15.12) — jami n + 2."""
        for i in range(n):
            self.inn(qty=i + 1, price=1000, day=date(2026, 12, 1 + i), name="Ручка", supplier=f"Dokon{i % 3}")

    def report(self):
        p = self.admin()
        p.say("dekabr kirimlarini ko'rsat")
        return p


class ShortReport(Base):
    def test_nine_records_are_split_into_pages_of_five(self):
        self.many()
        p = self.report()
        self.assertEqual(p.labels(), ["⬅️", "1/2", "➡️", "🔎 Filtr", "📄 PDF"])
        self.assertEqual(len(p.last.kb.inline_keyboard), 2)                  # 14 tugmali devor yo'q
        self.assertEqual(len(ENTRY.findall(p.text)), 5)
        for wall in ("Kim bo'yicha", "Do'konlar:", "Yirik yozuvlar"):
            self.assertNotIn(wall, p.text)
        first, message = p.text, p.last.id
        p.tap("➡️")
        self.assertEqual(p.last.id, message)                                 # o'sha xabar tahrirlandi
        self.assertEqual(len(ENTRY.findall(p.text)), 4)
        self.assertIn("2/2", p.labels())
        self.assertIn("Jami: 9 ta — 50,000 uzs", p.text)
        p.tap("➡️")                                                         # oxirgi sahifada yana — o'zgarmaydi
        self.assertIn("2/2", p.labels())
        p.tap("⬅️")
        self.assertEqual(p.text, first)

    def test_filter_opens_behind_one_button_and_show_returns_to_the_report(self):
        self.many()
        run(__import__("app.services.arrival_debt", fromlist=["x"]).save(
            self.debts, self.wh, [__import__("app.services.warehouse", fromlist=["x"]).InflowItem(
                name="Ручка", unit="шт", qty=5, price=2000, supplier="Мобах")], DAY, "Ali", "c1",
            force_credit=True, party="Асил"))
        p = self.report()
        before = p.text
        p.tap("🔎 Filtr")
        self.assertEqual(p.labels(), ["📅 Davr: Shu oy", "💳 Turi: Hammasi", "👤 Kim: Hammasi", "⬅️ Orqaga",
                                      "✅ Ko'rsatish"])
        p.tap("💳 Turi: Hammasi").tap("📌 Qarzga")
        self.assertIn("💳 Turi: 📌 Qarzga", p.labels())                       # filtr oynasiga qaytdi
        p.tap("⬅️ Orqaga")
        self.assertEqual(p.text, before)                                     # o'zgartirmasdan qaytish
        p.tap("🔎 Filtr").tap("💳 Turi: Hammasi").tap("📌 Qarzga").tap("✅ Ko'rsatish")
        self.assertIn("Jami: 1 ta — 10,000 uzs", p.text)
        self.assertIn("📌 Qarzga", p.text)
        self.assertEqual(p.labels(), ["🔎 Filtr", "📄 PDF"])                  # bitta sahifa — raqamlar yo'q
        p.tap("📄 PDF")
        docs = [m for name, m in p.bot.calls if name == "SendDocument"]
        self.assertTrue(docs[-1].document.data.startswith(b"%PDF"))

    def test_product_question_shows_only_that_product_and_keeps_it_while_paging(self):
        self.many(5)
        self.inn(qty=100, price=3600, day=date(2026, 12, 15), name=PETLYA, supplier="Мобах")
        p = self.admin()
        p.say("Ручка kirimlari va narxlarini ko'rsat")
        self.assertEqual(self.agent._client.calls, 0)
        self.assertIn("📦 <b>Ruchka</b> — kirimlar", p.text)
        self.assertIn("Oxirgi narx: <b>2,000 uzs</b> (15.12.2026 · Akfa)", p.text)
        self.assertNotIn("Petlya", p.text)
        p.tap("➡️")
        self.assertNotIn("Petlya", p.text)                                   # filtr sahifada saqlanadi
        self.assertIn("Jami: 7 ta", p.text)
        p.tap("🔎 Filtr").tap("✅ Ko'rsatish")
        self.assertIn("Jami: 7 ta", p.text)

    def test_unknown_product_from_the_model_does_not_dump_everything(self):
        self.many(5)
        self.agent._client = VA.FakeGemini(script={"gazlift": ("payment_report", {"product": "gazlift"})})
        p = self.admin()
        p.say("menga gazlift bo'yicha nima bo'lganini aytib ber iltimos")
        self.assertIn(self.t["pr_empty"], p.text)
        self.assertNotIn("Ruchka", p.text)


class LastPrice(Base):
    def setUp(self):
        super().setUp()
        self.inn(qty=10, price=3000, day=date(2026, 12, 1), name=PETLYA, supplier="Akfa")
        self.inn(qty=10, price=3600, day=date(2026, 12, 15), name=PETLYA, supplier="Мобах")

    def check(self, text):
        for part in ("📦 <b>Petlya pryamoy</b>", "• Kategoriya:", "• Qoldiq:",
                     "• Oxirgi narx: <b>3,600 uzs</b> (15.12.2026 · Мобах)", "• O'rtacha narx:", "• Min. norma:"):
            self.assertIn(part, text)
        self.assertLess(text.index("Oxirgi narx"), text.index("O'rtacha narx"))

    def test_info_and_last_price_questions_use_the_database_card(self):
        for question in ("Петля прямой haqida ma'lumot", "Петля прямой bo'yicha ma'lumot",
                         "Петля прямой oxirgi narxi qancha?"):
            p = self.admin()
            p.say(question)
            self.check(p.last.text)
        self.assertEqual(self.agent._client.calls, 0)

    def test_voice_tool_draws_the_same_card(self):
        self.agent._client = VA.FakeGemini(script={"petlya": ("product_info", {"product": PETLYA})})
        p = self.admin()
        p.say("petlya narxini aytib yubor iltimos menga")
        self.check(p.last.text)

    def test_latest_date_wins_even_when_typed_later(self):
        self.inn(qty=1, price=9999, day=date(2026, 11, 1), name=PETLYA, supplier="Eski")     # orqaga sanada
        found = run(self.wh.last_inflow(PETLYA))
        self.assertEqual((found.price, found.day, found.store), (3600.0, date(2026, 12, 15), "Мобах"))

    def test_no_priced_income_is_said_plainly_and_master_sees_no_price(self):
        self.assertIsNone(run(self.wh.last_inflow("Клей")))
        p = self.admin()
        p.say("Клей haqida ma'lumot")
        self.assertIn("• Oxirgi narx: hali kiritilmagan", p.text)
        self.assertNotIn("product_info", {x.name for x in self.agent.tools_for(Role.MASTER)})
        master = self.admin(Role.MASTER)
        master.say("Петля прямой haqida ma'lumot")
        self.assertNotIn("narx", master.text.lower())
        self.assertNotIn("3,600", master.text)


class LongAnswers(Base):
    def test_free_text_ai_answer_is_paginated(self):
        answer = "Natijalar:\n" + "\n".join(f"- qator {i}" for i in range(1, 13))

        async def long(model, contents, config=None):
            return SimpleNamespace(function_calls=None, text=answer, candidates=[])

        self.agent._client = SimpleNamespace(aio=SimpleNamespace(models=SimpleNamespace(generate_content=long)))
        p = self.admin()
        p.say("omborni menga bafurja tushuntirib ber iltimos")
        self.assertIn("1/3", p.labels())
        self.assertEqual(p.text.count("qator "), 5)
        p.tap("➡️")
        self.assertEqual(p.text.count("qator "), 5)
        self.assertIn("qator 6", p.text)
        p.tap("➡️")
        self.assertEqual(p.text.count("qator "), 2)
        self.assertIn("3/3", p.labels())

    def test_split_keeps_short_text_and_closes_tags(self):
        self.assertEqual(pages.split("<b>Sarlavha</b>\n• bir\n• ikki"), ["<b>Sarlavha</b>\n• bir\n• ikki"])
        parts = pages.split("<b>" + "\n".join(f"• {i}" for i in range(12)) + "</b>")
        self.assertEqual(len(parts), 3)
        for part in parts:
            self.assertEqual(part.count("<b>"), part.count("</b>"))
        wall = pages.split("so'z " * 1200)
        self.assertGreater(len(wall), 3)
        self.assertTrue(all(len(x) <= pages.MAX_CHARS for x in wall))

    def test_debtor_menu_shows_five_stores_per_page(self):
        names = ("Akfa", "Мобах", "Корасарой", "Фурнимакс", "Jomiy bozori", "Anvar Dekor", "Sirg'ali", "Temir Savdo")
        for i, name in enumerate(names):
            run(self.debts.purchase(DAY, name, "petlya", 1000 * (i + 1), "Ali"))
        p = self.admin()
        p.say(self.t["btn_debts"])
        stores = [x for x in p.labels() if x.startswith("📄")]
        self.assertEqual(len(stores), 5)
        self.assertIn("1/2", p.labels())
        p.tap("➡️")
        self.assertEqual(len([x for x in p.labels() if x.startswith("📄")]), 3)


class Guide(unittest.TestCase):
    def test_voice_guide_describes_last_price_and_filter(self):
        t = get_texts("uz")

        def shown(role):
            return "".join(VG._fill(t, t["vc_" + item]) for item in VG.card_items(role))

        for role in (Role.ADMIN, Role.BOSS, Role.STOREKEEPER):
            for want in ("Petlya pryamoy haqida ma'lumot", "Petlya pryamoy oxirgi narxi qancha?",
                         "Petlya kirimlari va narxlarini ko'rsat", "🔎 Filtr", "📄 PDF"):
                self.assertIn(want, shown(role), (role, want))
        for want in ("oxirgi narx", "🔎 Filtr", "haqida ma'lumot"):
            self.assertNotIn(want, shown(Role.MASTER))


if __name__ == "__main__":
    unittest.main()
