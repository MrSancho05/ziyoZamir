"""v59: sana / to'lov turi javoblari faqat bazadan, 🟢 to'langan xaridlar jurnali, 💳 hamma qarzni bitta kartada yopish."""
import re
import sys
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import app.handlers  # noqa: E402,F401
import test_voice_ai_upgrades as VA  # noqa: E402
from mirror_env import MirrorWorld, run  # noqa: E402

from app.core.permissions import Role  # noqa: E402
from app.locales.texts import get_texts  # noqa: E402
from app.services import arrival_debt, pay_report as PR  # noqa: E402
from app.services.supplier_debts import GREEN, LEDGER_HEADERS, SUMMARY_HEADERS  # noqa: E402
from app.services.warehouse import InflowItem  # noqa: E402

LEDGER, SUMMARY = "Долги магазинам", "Баланс магазинов"
DAY, TODAY = date(2026, 12, 29), date(2026, 12, 30)


class Base(MirrorWorld):
    def setUp(self):
        super().setUp()
        self.wh.today = self.agent.today = lambda: TODAY
        self.t = get_texts("uz")
        self.agent._client = VA.FakeGemini()
        self.users = 100

    def buy(self, name="Salazka 50 sm", qty=30, price=26_400, store="Мобах", day=DAY, key="k1", **kw):
        item = InflowItem(name=name, unit="juft", qty=qty, price=price, supplier=store)
        return run(arrival_debt.save(self.debts, self.wh, [item], day, "Ali", key, **kw))

    def credit(self, **kw):
        return self.buy(force_credit=True, party="Асил", **kw)

    def paid(self, method="naqd", payer="З-З-М", **kw):
        return self.buy(cash=True, method=method, payer=payer, **kw)

    def ledger_rows(self):
        self.drain()
        return self.remote_rows(LEDGER)

    def balance_rows(self):
        self.drain()
        return {r[0]: r for r in self.remote_rows(SUMMARY) if r and r[0]}

    def paid_rows(self):
        return [r for r in self.ledger_rows() if str(r[6]).startswith(("Naqd", "Karta"))]


class PaymentTypeReport(Base):
    def setUp(self):
        super().setUp()
        self.credit()

    def ask(self, text):
        self.users += 1                                       # har savol alohida — «kuting» to'sig'isiz
        p = self.phone(Role.ADMIN, self.users)
        p.say(text)
        return p.last.text

    def test_credit_purchase_is_always_reported_as_credit(self):
        out = self.ask("29-dekabr kirimlarini ko'rsat")
        for part in ("📌 Qarzga", "Salazka 50 sm", "792,000 uzs", "Мобах", "Асил"):
            self.assertIn(part, out)
        self.assertNotIn("Naqdga", out)

    def test_opposite_question_corrects_the_user(self):
        for text in ("29-dekabr naqdga olinganmi?", "29 dekabr kuni salazka kartaga olinganmi"):
            out = self.ask(text)
            for part in ("Salazka 50 sm", "emas", "QARZGA", "792,000 uzs", "Мобах"):
                self.assertIn(part, out, text)
            self.assertNotIn("topilmadi", out.lower())
            self.assertNotIn(self.t["pr_empty"], out)
        self.assertEqual(self.agent._client.calls, 0)          # Gemini umuman chaqirilmadi

    def test_ledger_and_arrival_amounts_that_differ_are_both_shown(self):
        run(self.db.execute("UPDATE supplier_debts SET purchase = 360000"))    # jurnalda summa qo'lda tuzatilgan
        out = self.ask("29-dekabr naqdga olinganmi?")
        self.assertIn("360,000 uzs", out)
        self.assertIn("«Приход»da esa 792,000 uzs", out)

    def test_follow_up_without_a_date_is_left_to_the_conversation(self):
        self.assertIsNone(PR.parse_query("ular naqdga olinganmi?", TODAY))
        self.assertEqual(PR.parse_query("29-dekabr ular naqdga olinganmi?", TODAY)["m"], "naqd")

    def test_voice_tool_uses_the_same_database_truth(self):
        self.agent._client = VA.FakeGemini(speech="29 dekabr naqdga olinganmi", script={
            "naqdga": ("payment_report", {"method": "naqd", "start_date": "2026-12-29", "end_date": "2026-12-29"})})
        reply = run(self.agent.ask(77, Role.STOREKEEPER, "uz", audio=b"x", voice=True))
        rep = run(PR.collect(self.debts, self.wh, DAY, DAY, "naqd", unmarked=True))
        self.assertEqual(reply.report["m"], "naqd")
        self.assertIn("naqdga emas, <b>QARZGA</b> olingan (792,000 uzs, Мобах)", PR.render(self.t, rep))

    def test_payment_claim_without_a_tool_is_replaced_by_the_report(self):
        agent = self.agent
        agent._client = VA.FakeGemini(speech="salazka qanday olingan")

        async def claim(model, contents, config=None):
            from types import SimpleNamespace
            return SimpleNamespace(function_calls=None, text="Salazka 50 sm naqdga olingan.", candidates=[])
        agent._client.aio.models.generate_content = claim
        reply = run(agent.ask(77, Role.ADMIN, "uz", audio=b"x", voice=True))
        self.assertIsNotNone(reply.report)
        self.assertEqual(reply.text, "")

    def test_claim_detector(self):
        from app.services.ai_agent import _claims_payment
        self.assertTrue(_claims_payment("Naqdga olingan."))
        self.assertTrue(_claims_payment("29-dekabr kuni naqdga qilingan xarid topilmadi."))
        for fine in ("Qarzga yoki naqdga olinganmi?", "Tayyor.", "Kartaga yozilsinmi?"):
            self.assertFalse(_claims_payment(fine), fine)

    def test_paid_lines_are_labelled(self):
        self.paid("karta", "Асил", name="Ручка", qty=2, price=1000, key="k2")
        out = self.ask("29-dekabr kirimlarini ko'rsat")
        self.assertIn("📌 Qarzga", out)
        self.assertIn("💳 Kartaga", out)


class PaidTrail(Base):
    def test_paid_purchase_is_green_in_ledger_and_not_in_balance(self):
        from test_v56_clean_report import fills, recording
        seen = recording(self.g)
        self.paid()
        rows = self.paid_rows()
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row[2], "Salazka 50 sm — 30 juft")
        self.assertEqual((row[3], row[4]), ("792,000 uzs", "792,000 uzs"))
        self.assertEqual((row[6], row[8]), ("Naqd · З-З-М", "🟢 Оплачено"))
        self.assertNotIn("Мобах", self.balance_rows())
        self.assertEqual(run(self.debts.balances()), [])
        green = [f for f in fills(seen, self.g.sheet(LEDGER).id)
                 if f["cell"]["userEnteredFormat"]["backgroundColor"] == GREEN]
        self.assertTrue(green)
        self.assertTrue(all(f["range"]["endColumnIndex"] == len(LEDGER_HEADERS) == 10 for f in green))

    def test_paid_rows_never_change_the_debt_of_the_same_store(self):
        self.credit()
        self.paid("karta", "Асил", name="Ручка", qty=5, price=1000, key="k2")
        self.drain()
        self.assertEqual([(b.store, b.debt) for b in run(self.debts.balances())], [("Мобах", 792_000)])
        row = self.balance_rows()["Мобах"]
        self.assertEqual((row[1], row[3]), ("792,000 uzs", "792,000 uzs"))
        run(self.debts.pull_sheet_changes())                     # solishtirish to'langan qatorni qarz demaydi
        self.assertEqual([(b.store, b.debt) for b in run(self.debts.balances())], [("Мобах", 792_000)])
        self.assertEqual(len(self.paid_rows()), 1)

    def test_no_duplicates_and_delete_removes_the_trail(self):
        self.paid()
        run(self.wh._paid_log([DAY]))
        run(self.wh._paid_log([DAY], [[DAY.isoformat(), "Salazka 50 sm", 30]]))
        self.assertEqual(len(self.paid_rows()), 1)
        entry = run(self.wh.flow_entries("in", "Salazka 50 sm", DAY, limit=5))[0]
        run(self.wh.delete_entry({"kind": "in", "row": entry.row, "name": entry.name, "qty": entry.qty,
                                  "iso": entry.day.isoformat()}))
        self.assertEqual(self.paid_rows(), [])


class LiveFormulaUpgrade(Base):
    def test_old_balance_formulas_are_upgraded_once_and_manual_values_stay(self):
        lt = "'Долги магазинам'"
        old = f'=IFERROR(MAXIFS({lt}!A:A,{lt}!B:B,A2),"")'               # jonli jadvaldagi eng eski shakl
        def seed():
            ws = self.debts._ws(SUMMARY, SUMMARY_HEADERS)
            ws.update([["Мобах", f"=SUMIFS({lt}!D:D,{lt}!B:B,A2)", 5000, "=B2-C2", old,
                        '=IF(D2>0,"Долг","Закрыт")']], "A2:F2", value_input_option="USER_ENTERED")

        def formulas():
            return self.debts._ws(SUMMARY, SUMMARY_HEADERS).get_all_values(value_render_option="FORMULA")
        run(self.client.run(seed))
        self.assertEqual(run(self.client.run(self.debts._upgrade_summary_sync)), 3)     # B, E, F
        self.assertEqual(run(self.client.run(self.debts._upgrade_summary_sync)), 0)
        row = run(self.client.run(formulas))[1]
        self.assertIn('"Naqd*"', row[1])
        self.assertEqual(str(row[2]), "5000")
        self.assertIn("IF(MAX(MAXIFS(", row[4])
        self.assertIn('"Оплачено"', row[5])


class Checklist(unittest.TestCase):
    def test_voice_checklist_covers_every_role_with_checkboxes(self):
        text = (Path(__file__).resolve().parents[1] / "docs" / "VOICE_SYSTEM_TEST_CHECKLIST_UZ.md").read_text("utf-8")
        parts = dict(zip(("Admin", "Boss", "Skladchi", "Usta", "Ishchi"), re.split(r"^## [1-5]\. ", text, flags=re.M)[1:]))
        self.assertEqual(len(parts), 5)
        ids = re.findall(r"^- \[ \] ([A-Z]-\d+) \|", text, re.M)
        self.assertEqual(len(ids), len(set(ids)))
        for role, letter in zip(parts, "ABSUI"):
            self.assertGreaterEqual(len(re.findall(rf"^- \[ \] {letter}-\d+ \| .+ \| .+ \| .+$", parts[role], re.M)), 5,
                                    role)


class CloseAll(Base):
    def setUp(self):
        super().setUp()
        self.credit()                                            # Мобах 792,000
        run(self.debts.purchase(DAY, "Qorasaroy", "Kromka", 208_000, "Ali"))
        run(self.debts.purchase(DAY, "Akfa", "Petlya", 50_000, "Ali"))
        run(self.debts.pay(TODAY, "Akfa", 50_000, "Ali"))         # allaqachon yopilgan
        self.drain()

    def owed(self):
        return {b.store: b.debt for b in run(self.debts.balances())}

    def card(self, p):
        p.say("hamma do'konlar qarzini yop")
        return p.last

    def test_one_card_lists_every_debtor_and_confirm_closes_all(self):
        p = self.phone(Role.BOSS)
        card = self.card(p)
        stores = list(self.owed())
        for part in (*stores, "792,000 uzs", "208,000 uzs", "1,000,000 uzs", "0 uzs (Оплачено)"):
            self.assertIn(part, card.text)
        self.assertNotIn("Akfa", card.text)
        self.assertEqual(self.agent._client.calls, 0)
        self.assertIn("✅ Hammasini yopish", p.labels())
        self.assertIn(self.t["ai_btn_no"], p.labels())
        self.assertEqual(len(self.owed()), 2)                     # tasdiqsiz hech narsa yopilmaydi
        p.tap("✅ Hammasini yopish")
        self.assertEqual(self.owed(), {})
        rows = self.balance_rows()
        for store in (*stores, "Akfa"):                           # qatorlar o'chirilmaydi
            self.assertEqual(rows[store][3], "0 uzs", store)
            self.assertEqual(rows[store][1], rows[store][2], store)
            self.assertEqual(rows[store][5], "Оплачено", store)
        for store in stores:
            self.assertEqual(rows[store][6], TODAY.strftime("%d.%m.%Y"), store)
        labels = [r[8] for r in self.ledger_rows() if r[1] in stores]
        self.assertTrue(labels and all(x.startswith("🟢 Оплачено") for x in labels), labels)

    def test_debtors_are_sorted_above_settled_stores(self):
        run(self.debts.sort_summary())
        self.drain()
        order = [r[0] for r in self.remote_rows(SUMMARY) if r and r[0]]
        self.assertEqual(order[:2], ["Мобах", "Корасарой"])
        for row in self.balance_rows().values():                  # surilgan formulalar o'z qatorini hisoblaydi
            if row[0] == "Мобах":
                self.assertEqual(row[3], "792,000 uzs")
            if row[0] == "Akfa":
                self.assertEqual((row[1], row[3]), ("50,000 uzs", "0 uzs"))

    def test_menu_shows_only_debtors_then_all_closed(self):
        p = self.phone(Role.ADMIN)
        p.say(self.t["btn_h_fin"])
        p.tap(self.t["btn_debts"])
        self.assertIn("1,000,000 uzs", p.text)
        self.assertNotIn("Akfa —", p.text)
        p.tap("✅ Hamma qarzni yopish")
        p.tap("✅ Hammasini yopish")
        self.assertIn("Barcha do'konlar qarzi yopildi", p.text)
        p.say(self.t["btn_h_fin"])
        p.tap(self.t["btn_debts"])
        self.assertIn("✅ Hamma do'konlar qarzi yopilgan (0 uzs)", p.text)
        self.assertNotIn("✅ Hamma qarzni yopish", p.labels())

    def test_changed_debt_after_the_card_closes_nothing(self):
        p = self.phone(Role.ADMIN)
        self.card(p)
        run(self.debts.purchase(TODAY, "Akfa", "Yangi", 10_000, "Ali"))
        p.tap("✅ Hammasini yopish")
        self.assertIn(self.t["debt_all_moved"], p.text)
        self.assertEqual(sum(self.owed().values()), 1_010_000)

    def test_failure_in_the_middle_rolls_everything_back(self):
        p = self.phone(Role.ADMIN)
        self.card(p)
        real, calls = self.debts.pay, []

        async def flaky(*a, **kw):
            calls.append(a)
            if len(calls) == 2:
                raise RuntimeError("uzildi")
            return await real(*a, **kw)
        with mock.patch.object(self.debts, "pay", flaky):
            p.tap("✅ Hammasini yopish")
        self.assertEqual(len(calls), 2)
        self.assertEqual(sum(self.owed().values()), 1_000_000)

    def test_lower_roles_cannot_close(self):
        for role in (Role.STOREKEEPER, Role.MASTER):
            p = self.phone(role)
            p.say("hamma do'konlar qarzini yop")
            self.assertNotIn("✅ Hammasini yopish", p.labels())
        self.assertEqual(sum(self.owed().values()), 1_000_000)


if __name__ == "__main__":
    unittest.main()
