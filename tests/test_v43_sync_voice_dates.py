"""v43: Приход <-> Долги магазинам, 💵 naqd istisnosi, ixcham karta / do'konni almashtirish, 🎤 yordam, sanalar.

Soxta Google Sheets / Telegram (haqiqiy jadvalga ulanilmaydi).
1. Qoldig'i 0 bo'lgan katalog tovari qarzga olinsa ham — «Приход» va «Долги магазинам» ikkalasiga yoziladi.
2. Oddiy kirim kuzatiladigan do'kondan (Mobaks) — bog'langan qarz + Баланс магазинов; qayta bajarilsa takrorlanmaydi.
3. Naqd: tasdiqlashdan oldin ham, keyin ham — Приход qoladi, qarz yo'q, balans yangilanadi.
4. 🎤 Ovozli buyruqlar rol bo'yicha; 5 qatorli karta; do'kon so'rash va almashtirish qolgan maydonlarni saqlaydi.
5. O'tgan sanalar jadvalda yangiroq qatorlardan YUQORIGA qo'yiladi; Баланс магазинов joyida yangilanadi.
Run: `python tests/test_v43_sync_voice_dates.py .`"""
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace

REPO = sys.argv[1] if len(sys.argv) > 1 and __import__("os").path.isdir(sys.argv[1] + "/app") else "."
sys.path.insert(0, REPO)
sys.path.insert(0, str(Path(__file__).resolve().parent))
import app.handlers  # noqa: E402,F401
import test_v42_workers_holidays_credit as V  # noqa: E402
import test_workers_and_future_dates as W  # noqa: E402
import test_zero_corruption_all_sheets as Z  # noqa: E402

from app.core.permissions import Role  # noqa: E402
from app.handlers import ai_confirm, fallback, warehouse as hw  # noqa: E402
from app.handlers.roles import voice_help, voice_help_text  # noqa: E402
from app.keyboards.callbacks import AiCb, AiStCb, WhCb  # noqa: E402
from app.keyboards.reply import all_menu_keys, main_menu_kb  # noqa: E402
from app.locales.texts import get_texts  # noqa: E402
from app.services import ai_agent as AA, arrival_debt as AD, purchase_card as PC  # noqa: E402
from app.services.drafts import DraftStore  # noqa: E402
from app.services.warehouse import WarehouseService  # noqa: E402
from app.utils.date_text import mentioned_day, parse_day  # noqa: E402

run, Msg, Cb, user, fsm, settings, buttons = W.run, W.Msg, W.Cb, W.user, W.fsm, W.settings, W.buttons
TODAY = W.TODAY                                   # 18.12.2026 (juma)
T = get_texts("uz")
PETLYA = "Петля прямой"


class Base(unittest.TestCase):
    stock = 0

    def setUp(self):
        clock = W.FixedToday()
        clock.__enter__()
        self.addCleanup(clock.__exit__)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.book = Z.Book()
        self.book.seed("Приход", [Z.IN_H, ["2026-12-01", "Ручка", "шт", 10, 2000, "=D2*E2", "Akfa"],
                                  ["2026-12-15", "Ручка", "шт", 1, 2000, "=D3*E3", "Akfa"]])
        self.book.seed("Расход", [Z.OUT_H, ["2026-12-01", "Ручка", 2, "Шкаф", "Самад уста", 4000],
                                  ["2026-12-15", "Ручка", 1, "Шкаф", "Самад уста", 2000]])
        self.book.seed("Остатки и Расходы", [V.INV_H] + [
            [n, "Фурнитура", u, self.stock if n == PETLYA else 10, 1000, 0, "", 10000]
            for n, u in ((PETLYA, "шт"), ("Петля угловая", "шт"), ("Ручка", "шт"), ("Клей", "кг"))])
        self.client, self.debts = Z.make_debts(self.tmp.name, self.book)
        self.wh = WarehouseService(self.client, "Остатки и Расходы", "Приход", "Расход", "Справочник", W.TZ)
        self.wh.debts = self.debts
        self.agent = AA.AIAgent(api_key="", model="fake", tz=W.TZ, warehouse=self.wh, client=SimpleNamespace(),
                                debts=self.debts)
        self.agent.drafts = DraftStore()
        self.agent.today = lambda: TODAY

    # ---- yordamchi ----
    def flows(self):
        class F:
            async def commit(self, *a, **kw):
                return None

            async def resync_day(self, *a, **kw):
                return None
        return F()

    def tool(self, name, said="", role=Role.ADMIN, **args):
        c = AA.Ctx(1, role, "uz", "Test")
        if said:
            d = mentioned_day(said, TODAY)
            c.said_day, c.said_cash = d.isoformat() if d else "", PC.said_cash(said)
        c.res = run(self.agent.run_tool(name, args, c))
        return c

    def do(self, draft, role=Role.ADMIN):
        return run(ai_confirm.execute(draft, T, user(role), self.wh, self.flows(), None, None, settings(), None, None,
                                      debts=self.debts))

    def click(self, action, draft_id, role=Role.ADMIN, cb=None, **kw):
        cb = cb or Cb()
        cb.bot = None
        data = AiCb(a=action, d=str(draft_id))
        fn = ai_confirm.on_was_cash if action == "ch" else ai_confirm.on_draft
        extra = {} if action == "ch" else dict(warehouse=self.wh, flows=self.flows(), settings=settings())
        run(fn(cb, data, T, user(role), ai_agent=self.agent, debts=self.debts, **extra, **kw))
        return cb

    def say(self, text, role=Role.ADMIN):
        m = Msg(text)
        return m, run(ai_confirm.purchase_reply(m, T, user(role), self.agent, self.debts, self.wh))

    def arrivals(self, name=PETLYA):
        return [r for r in run(self.wh.flow_entries("in", "", None, limit=500)) if r.name == name]

    def purchases(self):
        return run(self.debts.entries(kind="purchase"))

    def debt(self, store="Мобах"):
        return run(self.debts.balance(store)).debt

    def summary(self):
        return [r[0] for _i, r in Z.summary_rows(self.book)]

    def dates(self, tab, col=0):
        n = len(Z.tab(self.book, tab).grid)
        return [Z.shown(self.book, tab, i, col) for i in range(1, n) if Z.shown(self.book, tab, i, col)]


# ============================== 1–3. Приход <-> Долги магазинам, naqd ==============================
class Sync(Base):
    def test_zero_stock_credit_purchase_goes_to_both(self):
        self.assertEqual(run(self.wh.product(PETLYA, force=True)).stock, 0)
        c = self.tool("draft_store_purchase", store="Mobaks", amount="50 000", description="Petlya pryamoy 10 dona")
        self.assertIn(T["pc_t_both"], c.drafts[0].card)
        self.do(c.drafts[0])
        e, = self.purchases()
        r, = self.arrivals()
        self.assertEqual((r.qty, r.price, r.day, r.party), (10, 5000, TODAY, f"{e.store} · Долг #{e.id}"))
        self.assertEqual((e.store, e.purchase, self.debt()), ("Мобах", 50000, 50000))

    def test_unknown_product_only_debt(self):
        c = self.tool("draft_store_purchase", store="Mobaks", amount="70 000", description="Televizor 1 dona")
        self.assertIn(T["pc_t_debt"], c.drafts[0].card)
        self.do(c.drafts[0])
        self.assertEqual((len(self.purchases()), self.arrivals(), self.debt()), (1, [], 70000))

    def test_plain_arrival_from_tracked_store_creates_linked_debt(self):
        c = self.tool("draft_inflow", product=PETLYA, quantity=10, price_per_unit=5000, supplier="Mobaks")
        d = c.drafts[0]
        self.assertIn(T["pc_t_both"], d.card)
        out = self.do(d)
        e, = self.purchases()
        r, = self.arrivals()
        self.assertEqual((e.purchase, e.day, e.store), (50000, TODAY.isoformat(), "Мобах"))
        self.assertEqual(r.party, f"Мобах · Долг #{e.id}")
        self.assertEqual(self.debt(), 50000)
        self.assertIn(f"#{e.id}", out)
        self.assertEqual(self.summary().count("Мобах"), 1)
        # 🔁 shu qarz yozuvi bo'yicha qayta moslash — ikkinchi «Приход» qatori yo'q
        from app.services import credit_inflow as CI
        res = run(CI.record(self.debts._db, self.wh, e.id, TODAY, e.store, e.description, e.purchase))
        self.assertEqual((res.status, len(self.arrivals())), ("exists", 1))

    def test_same_draft_key_is_idempotent(self):
        item = [hw.InflowItem(PETLYA, "шт", 10, 5000, "Mobaks")]
        a = run(AD.save(self.debts, self.wh, item, TODAY, "Test", "in:x"))
        b = run(AD.save(self.debts, self.wh, item, TODAY, "Test", "in:x"))
        self.assertEqual((a.debts[0].entry_id, len(self.purchases())), (b.debts[0].entry_id, 1))

    def test_debt_written_earlier_is_linked_not_doubled(self):
        run(self.debts.purchase(TODAY, "Мобах", "Petlya pryamoy 10 dona", 50000, "Boss"))
        c = self.tool("draft_inflow", product=PETLYA, quantity=10, price_per_unit=5000, supplier="Mobaks")
        self.assertIn("⚠️", c.drafts[0].card)                                      # shu summa allaqachon bor
        self.do(c.drafts[0])
        e, = self.purchases()
        self.assertEqual((self.arrivals()[0].party, self.debt()), (f"Мобах · Долг #{e.id}", 50000))

    def test_untracked_store_and_unpriced_stay_out_of_debt(self):
        self.do(self.tool("draft_inflow", product=PETLYA, quantity=1, price_per_unit=5000, supplier="Yangi Ombor").drafts[0])
        c = self.tool("draft_inflow", product=PETLYA, quantity=2, price_per_unit=0, supplier="Mobaks")
        self.assertIn(T["pc_no_price_debt"], c.drafts[0].card)
        self.assertIn(T["pc_done_unpriced"], self.do(c.drafts[0]))
        self.assertEqual((len(self.arrivals()), self.purchases()), (2, []))

    def test_failed_arrival_rolls_the_debt_back(self):
        c = self.tool("draft_inflow", product=PETLYA, quantity=10, price_per_unit=5000, supplier="Mobaks")

        async def boom(*a, **kw):
            raise RuntimeError("429")
        self.wh.save_inflow = boom
        with self.assertRaises(RuntimeError):
            self.do(c.drafts[0])
        self.assertEqual((self.purchases(), self.debt()), ([], 0))

    def test_cash_before_confirmation(self):
        c = self.tool("draft_inflow", product=PETLYA, quantity=10, price_per_unit=5000, supplier="Mobaks")
        d = c.drafts[0]
        labels = [b.text for b in buttons(ai_confirm.draft_kb(T, d))]
        self.assertEqual(labels[:4], [T["ai_btn_ok"], T["ai_btn_no"], T["pc_btn_store"], T["pc_btn_cash"]])
        cb = self.click("cs", d.id)
        self.assertIn(T["pc_t_cash"], cb.message.answers[-1].text)
        self.click("ok", d.id)
        r, = self.arrivals()
        self.assertEqual((r.qty, r.party), (10, "Мобах · Naqd"))
        self.assertEqual((self.purchases(), self.debt()), ([], 0))
        self.assertEqual(run(self.wh.last_supplier(PETLYA)), "Мобах")
        # naqd kirimni o'chirish — boshqa qarz yozuvlariga tegmaydi
        run(self.debts.purchase(TODAY, "Мобах", "Boshqa", 50000, "Boss"))
        from app.services.cascade import reverse_inflow_debt
        self.assertIsNone(run(reverse_inflow_debt(self.debts, r.day, r.party, r.name, r.qty, r.unit, r.price)))

    def test_cash_toggle_back_and_multi_item(self):
        c = self.tool("draft_store_purchase", store="Mobaks", amount="50 000", description="Petlya pryamoy 10 dona")
        d = c.drafts[0]
        self.click("cs", d.id)
        self.click("cs", d.id)
        self.assertEqual((d.kind, PC.goes_to_debt(d)), ("debt_purchase", True))
        c = self.tool("draft_store_purchase", store="Mobaks", amount="90 000",
                      description="Petlya pryamoy 10 dona, kley 2 kg", payment="cash")
        self.do(c.drafts[0])
        self.assertEqual((len(self.arrivals()), len(self.arrivals("Клей")), self.purchases()), (1, 1, []))

    def test_cash_phrases(self):
        for said in ("Mobaksdan petlya 10 ta naqdga keldi", "Мобаксдан 10 та петля нақдга олинди",
                     "Mobaksdan petlya keldi, to'langan", "bu qarzga emas", "Мобакс петля 10 шт, оплачено наличными"):
            self.assertTrue(PC.said_cash(said), said)
        for said in ("Mobaksga 2 mln to'landi", "Mobaksdan qarzga petlya 10 ta", "petlya 10 ta keldi",
                     "Akfadan qarzga petlya, Mobaksdan naqdga ruchka"):
            self.assertFalse(PC.said_cash(said), said)
        c = self.tool("draft_inflow", said="Mobaksdan petlya 10 ta naqdga keldi", product=PETLYA, quantity=10,
                      price_per_unit=5000, supplier="Mobaks")
        self.assertIn(T["pc_t_cash"], c.drafts[0].card)

    def test_cash_afterwards_keeps_arrival_removes_only_its_debt(self):
        run(self.debts.purchase(TODAY, "Мобах", "Televizor 1 dona", 70000, "Boss"))
        c = self.tool("draft_inflow", product=PETLYA, quantity=10, price_per_unit=5000, supplier="Mobaks")
        cb = self.click("ok", c.drafts[0].id)
        btn = buttons(cb.message.answers[-1].kb)[0]
        self.assertEqual(btn.text, T["pc_btn_was_cash"])
        entry = AiCb.unpack(btn.callback_data).d
        before = self.arrivals()[0]
        self.assertEqual(self.debt(), 120000)
        for role, seen in ((Role.WORKER, 0), (Role.MASTER, 0), (Role.STOREKEEPER, 1)):
            self.agent.drafts = DraftStore()
            self.click("ch", entry, role=role)
            self.assertEqual(len(self.agent.drafts._items), seen, role)
        d = next(iter(self.agent.drafts._items.values()))
        self.assertEqual(self.debt(), 120000)                                      # ✅ bosilmaguncha hech narsa o'zgarmaydi
        self.click("ok", d.id, role=Role.STOREKEEPER)
        after = self.arrivals()[0]
        self.assertEqual((after.row, after.day, after.qty, after.price), (before.row, before.day, before.qty, before.price))
        self.assertEqual(after.party, "Мобах · Naqd")
        self.assertEqual([e.purchase for e in self.purchases()], [70000])
        self.assertEqual(self.debt(), 70000)
        Z.assert_sheet_integrity(self, self.book, self.debts)

    def test_cash_afterwards_by_phrase_and_when_already_paid(self):
        c = self.tool("draft_inflow", product=PETLYA, quantity=10, price_per_unit=5000, supplier="Mobaks")
        self.agent.drafts.take(c.drafts[0].id)
        self.do(c.drafts[0])
        _m, done = self.say("bu naqd edi", role=Role.BOSS)
        self.assertTrue(done)
        d = next(iter(self.agent.drafts._items.values()))
        self.assertEqual(d.kind, "to_cash")
        run(self.debts.pay(TODAY, "Мобах", 50000, "Boss"))
        with self.assertRaises(ai_confirm.DraftFailed):                            # to'lab bo'lingan qarz — manfiy bo'lmaydi
            self.do(d)
        self.assertEqual(self.arrivals()[0].party.split(" · ")[1][:4], "Долг")

    def test_cart_defaults_to_credit_for_tracked_store_and_cash_toggle(self):
        item = {"name": PETLYA, "unit": "шт", "qty": 10, "price": 5000, "who": "Мобах", "pack": 1}
        for cash in (False, True):
            st = fsm()
            run(st.set_state(hw.WhSt.search))
            run(st.update_data(flow=hw.FLOW_IN, cart=[item]))
            cb = Cb()
            if cash:
                run(hw.toggle_credit(cb, T, st, warehouse=self.wh))
                self.assertIn(T["wh_cart_pay_cash"], cb.message.answers[-1].text)
            run(hw.save_cart(cb, T, user(Role.ADMIN), st, self.wh, self.flows(), None, settings(), None))
        self.assertEqual(len(self.purchases()), 1)
        self.assertEqual(sorted(r.party for r in self.arrivals()),
                         sorted([f"Мобах · Долг #{self.purchases()[0].id}", "Мобах · Naqd"]))


# ============================== 4. karta, do'kon, 🎤 yordam ==============================
class Cards(Base):
    stock = 50

    def fields(self, d):
        p = d.payload
        return p["name"], p["qty"], p["price"], p["iso"]

    def test_card_is_short(self):
        c = self.tool("draft_inflow", said="Petlya 10 ta 5000 dan Mobaksdan kecha keldi", product=PETLYA, quantity=10,
                      price_per_unit=5000, supplier="Mobaks")
        text = ai_confirm.card_text(T, c.drafts[0])
        self.assertLessEqual(len(text.splitlines()), 5)
        for part in ("🏪 Мобах", "— 10 ", "50,000 uzs", "📅 Sana: 17.12.2026", "Долг"):
            self.assertIn(part, text)
        c = self.tool("draft_outflow", product=PETLYA, quantity=2, recipient="Самад уста", new_recipient="yes")
        self.assertIn("📅 Sana: 18.12.2026", ai_confirm.card_text(T, c.drafts[0]))

    def test_missing_store_then_button(self):
        c = self.tool("draft_inflow", said="20.11 petlya 10 ta 5000 keldi", product=PETLYA, quantity=10, price_per_unit=5000)
        d = c.drafts[0]
        self.assertEqual(c.res["status"], "awaiting_user_choice")
        self.assertTrue(ai_confirm.card_text(T, d).startswith(T["pc_ask_store"]))
        kb = buttons(ai_confirm.draft_kb(T, d))
        self.assertNotIn(T["ai_btn_ok"], [b.text for b in kb])
        self.assertIn("Мобах", [b.text for b in kb])
        self.click("ok", d.id)                                                     # do'konsiz tasdiqlab bo'lmaydi
        with self.assertRaises(ai_confirm.DraftFailed):
            self.do(d)
        before = self.fields(d)
        i = AiStCb.unpack(next(b for b in kb if b.text == "Мобах").callback_data).i
        cb = Cb()
        run(ai_confirm.on_store(cb, AiStCb(d=d.id, i=i), T, user(Role.ADMIN), ai_agent=self.agent, debts=self.debts))
        self.assertEqual((self.fields(d), d.payload["supplier"]), (before, "Мобах"))
        self.assertEqual(before, (PETLYA, 10, 5000, "2026-11-20"))
        self.assertIn(T["pc_t_both"], cb.message.answers[-1].text)

    def test_missing_store_then_typed_name(self):
        for typed, want in (("Mobaksdan", "Мобах"), ("Yangi Stroy", "Yangi Stroy")):
            self.agent.drafts = DraftStore()
            d = self.tool("draft_store_purchase", amount="50 000", description="Petlya pryamoy 10 dona").drafts[0]
            m, done = self.say(typed)
            self.assertTrue(done, typed)
            self.assertEqual((PC.store_of(d.payload), d.payload["amount"], d.payload["description"]),
                             (want, 50000, "Petlya pryamoy 10 dona"))

    def test_product_name_does_not_become_a_store(self):
        d = self.tool("draft_inflow", product=PETLYA, quantity=1, price_per_unit=5000).drafts[0]
        self.assertFalse(self.say("Ruchka")[1])
        self.assertEqual(d.payload["supplier"], "")

    def test_switch_store_by_words_button_and_tool(self):
        for text in ("yo'q, bu do'kon emas, Mobaks", "Mobaksga o'zgartir", "Мобаксга ўзгартир", "не тот магазин, Мобакс"):
            self.agent.drafts = DraftStore()
            d = self.tool("draft_inflow", said="kecha", product=PETLYA, quantity=10, price_per_unit=5000,
                          supplier="Рустам докон").drafts[0]
            before = self.fields(d)
            m, done = self.say(text)
            self.assertTrue(done, text)
            self.assertEqual((self.fields(d), d.payload["supplier"]), (before, "Мобах"), text)
            self.assertIn("🏪 Мобах", m.answers[-1].text)
            self.assertLessEqual(len(m.answers[-1].text.splitlines()), 5)
        cb = self.click("st", d.id)
        self.assertIn(T["pc_ask_store"], cb.message.answers[-1].text)
        c = self.tool("change_draft_store", store="Рустам докон")
        self.assertEqual((c.drafts, self.fields(d), d.payload["supplier"]), ([d], before, "Рустам докон"))

    def test_other_messages_are_not_store_names(self):
        self.tool("draft_inflow", product=PETLYA, quantity=10, price_per_unit=5000, supplier="Mobaks")
        for text in ("Qarzlar", "Petlya qoldiq", "Tilni rus tiliga o'zgartir", "do'kon qarzlari", "Samadga 10 petlya",
                     "sanani kechaga o'zgartir"):
            self.assertFalse(self.say(text)[1], text)
        self.assertFalse(self.say("Mobaksga o'zgartir", role=Role.MASTER)[1])

    def test_fallback_answers_without_ai(self):
        d = self.tool("draft_inflow", product=PETLYA, quantity=10, price_per_unit=5000, supplier="Рустам докон").drafts[0]
        m = Msg("Mobaksga o'zgartir")
        run(fallback.unknown_message(m, T, user(Role.ADMIN), fsm(), self.wh, self.agent, None, debts=self.debts))
        self.assertEqual(d.payload["supplier"], "Мобах")

    def test_voice_help_per_role(self):
        seen = {}
        for lang in ("uz", "cyrl", "ru"):
            t = get_texts(lang)
            for role in (Role.BOSS, Role.ADMIN, Role.STOREKEEPER):
                text = voice_help_text(t, role)
                self.assertLess(len(text), 2500)
                self.assertEqual(text.count("<code>"), text.count("</code>"))
                self.assertIn("btn_voice_help", all_menu_keys(role))
                self.assertIn(t["btn_voice_help"], [b.text for r in main_menu_kb(t, role).keyboard for b in r])
                seen[role] = {k for k in ("vh_in", "vh_debt", "vh_out", "vh_sal_get", "vh_sal_set", "vh_att", "vh_hol")
                              if t[k] in text}
        base = {"vh_in", "vh_debt", "vh_out", "vh_sal_set"}
        self.assertEqual(seen[Role.ADMIN], base | {"vh_sal_get", "vh_att", "vh_hol"})
        self.assertEqual(seen[Role.BOSS], base | {"vh_sal_get"})                   # davomatni Boss belgilamaydi
        self.assertEqual(seen[Role.STOREKEEPER], base | {"vh_att", "vh_hol"})      # maosh hisoboti Skladga yopiq
        m = Msg("/voice_help")
        run(voice_help(m, T, user(Role.WORKER), fsm()))
        self.assertEqual(m.answers[-1].text, T["no_permission"])

    def test_documented_word_order_is_understood(self):
        stores = run(self.debts.stores())
        cases = {
            "iltimos, anaqa petlya 10 ta 5000 keldi yozib qo'y": ("draft_inflow", {
                "product": "petlya", "quantity": 10.0, "price_per_unit": 5000}),
            "Mobaks petlya 10 ta 50 ming keldi": ("draft_store_purchase", {
                "store": "Мобах", "amount": "50 ming", "description": "petlya 10 ta"}),
            "Petlya 5 ta ketdi": ("draft_outflow", {"product": "petlya", "quantity": 5.0}),
            "Petlya 5 ta kecha ketdi": ("draft_outflow", {"product": "petlya", "quantity": 5.0, "date": "2026-12-17"}),
            "Behruz oyligi": ("payroll_summary", {"worker": "Behruz"}),
            "Behruz oyligi 2.5 mln": ("draft_worker_salary", {"worker": "Behruz", "new_salary": "2.5 mln"}),
            "Behruz 15-dekabr kelmadi": ("draft_worker_mark", {"worker": "Behruz", "date": "2026-12-15", "status": "-"}),
            "28.12.2026 - 31.12.2026 dam": ("draft_holidays", {"start_date": "2026-12-28", "end_date": "2026-12-31"}),
        }
        for text, want in cases.items():
            self.assertEqual(AA.parse_short(text, TODAY, stores), want, text)


# ============================== 5. sanalar va xronologik qator ==============================
class Dates(Base):
    stock = 50

    def test_parse(self):
        self.assertEqual(TODAY, date(2026, 12, 18))
        for text, want in (("10-dekabrga", (2026, 12, 10)), ("10 dekabr", (2026, 12, 10)), ("10 декабря", (2026, 12, 10)),
                           ("10-декабрга", (2026, 12, 10)), ("10.12", (2026, 12, 10)), ("10.12.2026", (2026, 12, 10)),
                           ("kecha", (2026, 12, 17)), ("вчера", (2026, 12, 17)), ("o'tgan juma", (2026, 12, 11)),
                           ("3 sentabr", (2026, 9, 3)), ("5-октябрда", (2026, 10, 5))):
            self.assertEqual(parse_day(text, TODAY, entry=True), date(*want), text)
        self.assertIsNone(mentioned_day("Petlya 2.5 mln keldi", TODAY))

    def test_unclear_date_is_asked_never_today(self):
        c = self.tool("draft_inflow", product=PETLYA, quantity=1, price_per_unit=1, supplier="Mobaks", date="qachondir")
        self.assertEqual(c.drafts, [])
        self.assertIn("qachondir", c.res["message"])

    def test_text_date_wins_when_model_forgets_it(self):
        c = self.tool("draft_inflow", said="10-dekabrga petlya 10 ta yozib qo'y", product=PETLYA, quantity=10,
                      price_per_unit=5000, supplier="Mobaks")
        self.assertEqual(c.drafts[0].payload["iso"], "2026-12-10")
        self.assertEqual(self.tool("draft_inflow", said="petlya 10 ta", product=PETLYA, quantity=10, price_per_unit=5000,
                                   supplier="Mobaks").drafts[0].payload["iso"], TODAY.isoformat())

    def test_past_rows_go_above_newer_and_balance_stays_in_place(self):
        def arrive(when, price):
            self.do(self.tool("draft_inflow", product=PETLYA, quantity=1, price_per_unit=price, supplier="Mobaks",
                              date=when).drafts[0])
        for when, price in (("", 1000), ("10-dekabrga", 2000), ("kecha", 3000), ("30.11.2026", 4000)):
            arrive(when, price)
        order = ["30.11.2026", "01.12.2026", "10.12.2026", "15.12.2026", "17.12.2026", "18.12.2026"]
        self.assertEqual(self.dates("Приход"), order)
        self.assertEqual([r.day.strftime("%d.%m.%Y") for r in sorted(self.arrivals(), key=lambda r: r.row)],
                         ["30.11.2026", "10.12.2026", "17.12.2026", "18.12.2026"])
        n = len(Z.tab(self.book, "Приход").grid)
        for i in range(1, n):                                                      # formula o'z qatorini hisoblaydi
            q, p = Z.value(self.book, "Приход", i, 3), Z.value(self.book, "Приход", i, 4)
            if q and p:
                self.assertEqual(Z.value(self.book, "Приход", i, 5), q * p)
        ledger = [e for e in self.purchases()]
        rows = [e.sheet_row for e in sorted(ledger, key=lambda e: e.day)]
        self.assertEqual(rows, sorted(rows))                                       # Долги магазинам ham sana tartibida
        by_id = {e.id: e for e in ledger}
        for r in self.arrivals():                                                  # 🔗 raqam o'z yozuvini ko'rsatadi
            e = by_id[int(r.party.split("#")[1])]
            self.assertEqual((e.day, e.purchase), (r.day.isoformat(), r.price))
        self.assertEqual(self.summary().count("Мобах"), 1)
        self.assertEqual(self.debt(), 10000)
        Z.assert_sheet_integrity(self, self.book, self.debts)

    def test_unformatted_date_cells_are_still_ordered(self):
        self.assertEqual(Z.shown(self.book, "Приход", 2, 0), "46371")               # sana formati yo'q katak
        self.do(self.tool("draft_inflow", product=PETLYA, quantity=1, price_per_unit=1000, supplier="Mobaks",
                          date="10-dekabrga").drafts[0])
        self.assertEqual(self.arrivals()[0].row, 3)

    def test_outflow_past_date_above_newer(self):
        for when in ("", "10-dekabrga", "kecha"):
            self.do(self.tool("draft_outflow", product=PETLYA, quantity=1, recipient="Самад уста", new_recipient="yes", date=when).drafts[0])
        self.assertEqual(self.dates("Расход"), ["01.12.2026", "10.12.2026", "15.12.2026", "17.12.2026", "18.12.2026"])


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]])
