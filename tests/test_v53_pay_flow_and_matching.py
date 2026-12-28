"""v53: «Баланс магазинов» formati + izoh, «kromka 1.19 dan» -> «kromka 1*19», 💳 Qarzga / ✅ To'langan."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import app.handlers  # noqa: E402,F401
import test_v43_sync_voice_dates as V43  # noqa: E402
import test_zero_corruption_all_sheets as Z  # noqa: E402
from bot_env import World  # noqa: E402

from app.core.permissions import Role  # noqa: E402
from app.handlers import ai_confirm  # noqa: E402
from app.keyboards.callbacks import AiPayCb  # noqa: E402
from app.locales.texts import get_texts  # noqa: E402
from app.services import credit_inflow as CI, data_fix, payment_actors as PA  # noqa: E402
from app.services import supplier_debts as SD  # noqa: E402

T = get_texts("uz")
run = V43.run
TAPE = "kromka 1*19"
SAID = ("kromka 1.19", "kromka 1.19 dan", "kromka 1x19", "kromka 1*19", "Kromka 1,19", "kromka 1×19")


def labels(draft):
    return [b.text for row in ai_confirm.draft_kb(T, draft).inline_keyboard for b in row]


class Base(V43.Base):
    def setUp(self):
        super().setUp()
        grid = Z.tab(self.book, "Остатки и Расходы").grid
        ws = self.book.worksheet(Z.tab(self.book, "Остатки и Расходы").title)
        for c, v in enumerate([TAPE, "Кромка ПВХ", "шт", 10, 1000, 0, "", 10000]):
            ws.put(len(grid), c, v, True)
        self.wh.invalidate()

    def tap(self, draft, a, i=0, cb=None):
        cb = cb or V43.Cb()
        cb.bot = None
        run(ai_confirm.on_pay(cb, AiPayCb(a=a, d=draft.id, i=i), T, V43.user(Role.ADMIN), ai_agent=self.agent,
                              debts=self.debts, warehouse=self.wh, flows=self.flows(), settings=V43.settings()))
        return cb

    def balance_row(self, store):
        """Ko'rinadigan qiymatlar (formulalar hisoblangan)."""
        i, row = next((i, r) for i, r in Z.summary_rows(self.book) if r[0] == store)
        return [Z.shown(self.book, SD.SUMMARY_TAB, i, c) for c in range(len(row))]

    def ledger_rows(self):
        return [r for r in Z.tab(self.book, SD.LEDGER_TAB).grid[1:] if r and str(r[0]).strip()]

    def buy(self, store, amount, text):
        c = self.tool("draft_store_purchase", store=store, amount=amount, description=text)
        d, = c.drafts
        return d


# ============================== 1) «Баланс магазинов»: uzs format + izoh ==============================
class Balance(Base):
    def test_money_columns_stay_numeric_and_get_uzs_format(self):
        d = self.buy("Mobaks", "490 000", "kromka 1*19 2 ta")
        self.tap(d, "credit")
        self.tap(d, "debtor", 0)
        row = self.balance_row("Мобах")
        self.assertEqual(run(self.debts.balance("Мобах")).debt, 490_000)          # formulalar son bilan ishlaydi
        self.assertEqual(row[1], "490,000 uzs")
        header = Z.tab(self.book, SD.SUMMARY_TAB).grid[0]
        self.assertEqual(header[SD.DESC_COL], "Последнее описание")
        self.assertEqual(row[SD.DESC_COL], f"{TAPE} — 2 ta")
        req = SD.money_format_request(7)["repeatCell"]
        self.assertEqual(req["cell"]["userEnteredFormat"]["numberFormat"]["pattern"], '#,##0" uzs"')
        self.assertEqual((req["range"]["startColumnIndex"], req["range"]["endColumnIndex"]), (1, 4))
        Z.assert_sheet_integrity(self, self.book, self.debts)

    def test_description_has_no_technical_tags(self):
        run(self.debts.purchase(V43.TODAY, "Озиқ-овқат", "Oziq-ovqat #277A26 · Магазин", 50_000, "Ali"))
        self.assertEqual(run(self.debts.last_description("Озиқ-овқат")), "Oziq-ovqat")

    def test_table_column_types_are_removed_so_formats_show(self):
        ss = Z.tab(self.book, SD.SUMMARY_TAB)
        span = {"sheetId": ss.id, "startRowIndex": 0, "endRowIndex": 6, "startColumnIndex": 0, "endColumnIndex": 8}
        self.book.tables[ss.id] = [{"tableId": "t1", "range": span,
                                    "columnProperties": [{"columnIndex": i, "columnName": str(i),
                                                          "columnType": "DOUBLE"} for i in range(8)]}]
        self.book.requests.clear()
        self.assertEqual(data_fix.fix_balance_format_sync(self.book), 1)
        update, = [r["updateTable"] for r in self.book.requests if "updateTable" in r]
        typed = [c["columnIndex"] for c in update["table"]["columnProperties"] if c.get("columnType")]
        self.assertEqual(typed, [0, 5, 7])                                        # B:D, E, G — tursiz


# ============================== 2) «kromka 1.19 dan» ==============================
class Matching(Base):
    def test_dimension_spellings_match(self):
        catalog = run(self.wh.catalog())
        for said in SAID:
            self.assertEqual([p.name for p in CI.suggest(said, catalog)][:1], [TAPE], said)
        for said in SAID:
            if "dan" not in said:
                self.assertTrue(CI.is_exact(said, TAPE), said)

    def test_suffixed_name_asks_before_writing(self):
        c = self.tool("draft_inflow", product="kromka 1.19 dan", quantity=2, price_per_unit=5000, supplier="Mobaks")
        d, = c.drafts
        self.assertEqual(labels(d), [f"📦 {TAPE}", T["pick_new"], T["ai_btn_no"]])
        self.assertIn("Shuni nazarda tutdingizmi?", ai_confirm.card_text(T, d))
        self.tap(d, "credit")                                                     # tovar tanlanmaguncha yozilmaydi
        self.assertEqual((self.arrivals(TAPE), self.purchases()), ([], []))
        self.tap(d, "pick", 0)
        self.assertEqual(labels(d)[:2], [T["pay_btn_credit"], T["pay_btn_paid"]])
        self.tap(d, "credit")
        self.tap(d, "debtor", 0)
        r, = self.arrivals(TAPE)
        self.assertEqual((r.qty, self.debt()), (2, 10_000))

    def test_credit_purchase_never_skips_the_arrival_silently(self):
        d = self.buy("Mobaks", "10 000", "kromka 1.19 dan 2 ta")
        if f"📦 {TAPE}" in labels(d):                                             # yaqin moslik — so'raladi
            self.tap(d, "pick", 0)
        self.tap(d, "credit")
        self.tap(d, "debtor", 0)
        r, = self.arrivals(TAPE)
        self.assertEqual((r.qty, self.debt()), (2, 10_000))


# ============================== 3) 💳 Qarzga / ✅ To'langan ==============================
class Flow(Base):
    def test_every_income_asks_first(self):
        for d in (self.buy("Mobaks", "10 000", "kromka 1*19 2 ta"),
                  self.tool("draft_inflow", product=TAPE, quantity=1, price_per_unit=5000,
                            supplier="Yangi Ombor").drafts[0]):
            self.assertEqual(labels(d)[:2], [T["pay_btn_credit"], T["pay_btn_paid"]])
            self.assertIn(T["ai_btn_no"], labels(d))
            cb = V43.Cb()
            cb.bot = None
            self.click("ok", d.id, cb=cb)                                         # eski «✅» tugmasi
            self.assertEqual((self.arrivals(TAPE), self.purchases()), ([], []))

    def test_credit_new_store_then_adds_on_top(self):
        for amount, total in (("10 000", 10_000), ("25 000", 35_000)):
            d = self.buy("Jomiy bozori", amount, "kromka 1*19 2 ta")
            d.payload["new_store"] = True
            self.tap(d, "credit")
            self.assertEqual(labels(d)[:2], ["Асил", T["pay_btn_new_debtor"]])
            self.tap(d, "debtor", 0)
            self.assertEqual(run(self.debts.balance("Jomiy bozori")).debt, total)
            row = self.balance_row("Jomiy bozori")
            self.assertEqual((row[3], row[SD.DESC_COL]), (f"{total:,} uzs", f"{TAPE} — 2 ta"))
        self.assertEqual([r[SD.PARTY_COL] for r in self.ledger_rows()], ["Асил", "Асил"])
        self.assertEqual(len(self.arrivals(TAPE)), 2)

    def test_new_debtor_name_is_saved_as_a_button(self):
        d = self.buy("Mobaks", "10 000", "kromka 1*19 2 ta")
        self.tap(d, "credit")
        state = V43.fsm()
        cb = V43.Cb()
        cb.bot = None
        run(ai_confirm.on_pay(cb, AiPayCb(a="new", d=d.id), T, V43.user(Role.ADMIN), state=state,
                              ai_agent=self.agent, debts=self.debts))
        self.assertEqual(cb.message.answers[-1].text, T["pay_type_debtor"])
        message = V43.Msg("Bobur aka")
        run(ai_confirm.pay_name_text(message, T, V43.user(Role.ADMIN), state, ai_agent=self.agent,
                                     debts=self.debts, warehouse=self.wh, flows=self.flows(),
                                     settings=V43.settings()))
        self.assertEqual(self.ledger_rows()[-1][SD.PARTY_COL], "Bobur aka")
        self.assertEqual(self.debt(), 10_000)
        self.assertEqual(run(PA.names(self.debts._db, PA.DEBTOR)), ["Асил", "Bobur aka"])
        again = self.buy("Mobaks", "7 000", "kromka 1*19 1 ta")
        self.tap(again, "credit")
        self.assertIn("Bobur aka", labels(again))

    def test_paid_goes_to_inflow_only(self):
        d = self.buy("Mobaks", "10 000", "kromka 1*19 2 ta")
        self.tap(d, "paid")
        self.assertEqual(labels(d)[:2], [T["pay_btn_karta"], T["pay_btn_naqd"]])
        self.tap(d, "method", 0)
        self.assertEqual(labels(d)[:3], ["З-З-М", "Асил", T["pay_btn_new_payer"]])
        self.tap(d, "back")
        self.tap(d, "method", 1)
        cb = self.tap(d, "payer", 1)
        r, = self.arrivals(TAPE)
        self.assertEqual((r.qty, r.party), (2, "Мобах · Naqd · Асил"))
        self.assertEqual((self.purchases(), self.debt()), ([], 0))
        self.assertIn("✅ To'langan", cb.message.answers[-1].text)

    def test_new_payer_name_is_saved_as_a_button(self):
        self.assertEqual(run(PA.add(self.debts._db, PA.PAYER, "  Vali  ")), "Vali")
        self.assertEqual(run(PA.add(self.debts._db, PA.PAYER, "vali")), "Vali")   # dublikat qo'shilmaydi
        self.assertEqual(run(PA.names(self.debts._db, PA.PAYER)), ["З-З-М", "Асил", "Vali"])
        d = self.buy("Mobaks", "10 000", "kromka 1*19 2 ta")
        self.tap(d, "paid")
        self.tap(d, "method", 0)
        self.tap(d, "payer", 2)
        self.assertEqual(self.arrivals(TAPE)[0].party, "Мобах · Karta · Vali")
        self.assertEqual(self.purchases(), [])


class Batch(Base):
    """Bitta xabarda bir nechta kirim: bitta tanlov hammasiga."""

    def two(self):
        self.agent.drafts = V43.DraftStore()
        drafts = [self.tool("draft_inflow", product=n, quantity=1, price_per_unit=5000, supplier="Mobaks").drafts[0]
                  for n in (TAPE, V43.PETLYA)]
        msg = V43.Msg()
        bid = run(ai_confirm.send_drafts(msg, T, drafts))
        return bid, [b.text for b in msg.answers[-1].kb.inline_keyboard[0]]

    def press(self, bid, a, i=0):
        cb = V43.Cb()
        cb.bot = None
        run(ai_confirm.on_batch_pay(cb, AiPayCb(a=a, d=bid, i=i, b=1), T, V43.user(Role.ADMIN), ai_agent=self.agent,
                                    debts=self.debts, warehouse=self.wh, flows=self.flows(),
                                    settings=V43.settings()))
        return cb

    def test_credit_all(self):
        bid, first = self.two()
        self.assertEqual(first, [T["pay_batch_credit"], T["pay_batch_paid"]])
        self.press(bid, "credit")
        self.assertEqual(self.purchases(), [])
        self.press(bid, "debtor", 0)
        self.assertEqual((len(self.purchases()), self.debt()), (2, 10_000))
        self.assertEqual((len(self.arrivals(TAPE)), len(self.arrivals())), (1, 1))

    def test_paid_all(self):
        bid, _ = self.two()
        self.press(bid, "paid")
        self.press(bid, "method", 1)
        self.press(bid, "payer", 0)
        self.assertEqual((self.purchases(), self.debt()), ([], 0))
        self.assertEqual({r.party for r in self.arrivals(TAPE) + self.arrivals()}, {"Мобах · Naqd · З-З-М"})


class ThroughTheBot(World):
    """Haqiqiy dispatcher: karta -> 💳 Qarzga -> ➕ Yangi nom -> yozilgan ism."""

    def test_typed_name_reaches_the_card(self):
        d = self.tool("draft_store_purchase", store="Mobaks", amount="10 000",
                      description="Petlya pryamoy 2 dona").drafts[0]
        p = self.phone(Role.ADMIN).say("📦 Ombor")
        d.user_id = p.user.id
        p.press(AiPayCb(a="credit", d=d.id).pack())
        p.press(AiPayCb(a="new", d=d.id).pack())
        p.say("Bobur aka")
        self.assertEqual(self.debt(), 10_000)
        self.assertEqual(self.purchases()[0].description, f"{V43.PETLYA} — 2 dona")        # katalog nomi
        self.assertEqual(run(PA.names(self.debts._db, PA.DEBTOR)), ["Асил", "Bobur aka"])


if __name__ == "__main__":
    unittest.main()
