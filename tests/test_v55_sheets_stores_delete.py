"""v55: Google Sheets da qo'lda o'chirish / tahrir -> SQLite; «➕ Yangi do'kon»; «kirimni o'chir» — bugungi qator."""
import logging
import sys
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import app.handlers  # noqa: E402,F401
import test_voice_ai_upgrades as VA  # noqa: E402
from mirror_env import TODAY, MirrorWorld, run  # noqa: E402

from app.core.permissions import Role  # noqa: E402
from app.services import sheets_reconcile as SR  # noqa: E402
from app.services.supplier_debts import SupplierDebtService  # noqa: E402
from app.services.warehouse import SUPPLIER  # noqa: E402

NEW = "➕ Yangi do'kon"
PROMPT = "Yangi do'kon nomini yozing"

LOG = "app.services.write_behind"


class Base(MirrorWorld):
    def setUp(self):
        super().setUp()
        SR.install(self.client, self.debts)
        self.addCleanup(SR.uninstall)

    # ---- Google Sheets ning o'zida, brauzerda qilingandek ----
    def row_of(self, tab, match):
        rows = self.g.rows(tab, "FORMATTED")
        return next(i for i, r in enumerate(rows) if i and match(r))

    def delete_in_google(self, tab, match):
        i = self.row_of(tab, match)
        t = self.g.sheet(tab)
        self.g._rq_deleteDimension({"range": {"sheetId": t.id, "dimension": "ROWS", "startIndex": i,
                                              "endIndex": i + 1}})
        self.g.engine.reset()

    def edit_in_google(self, tab, match, col, value):
        self.g.sheet(tab).put(self.row_of(tab, match), col, value)
        self.g.engine.reset()

    def today_in(self, name="Ручка"):
        return run(self.wh.flow_entries("in", name, self.wh.today()))


class Reconcile(Base):
    def test_row_deleted_in_sheets_disappears_and_stock_returns(self):
        before = self.stock_of()
        self.inn(7)
        self.drain()
        run(self.m.pull())
        self.delete_in_google("Приход", lambda r: r[3] == "7")
        off = logging.root.manager.disable                      # boshqa testlar logni o'chirib qo'ygan bo'lishi mumkin
        logging.disable(logging.NOTSET)
        self.addCleanup(logging.disable, off)
        with self.assertLogs(LOG, "INFO") as log:
            run(SR.reconcile_from_sheets())
        self.assertIn("Приход", "\n".join(log.output))
        self.assertEqual((self.today_in(), self.stock_of()), ([], before))
        rows = self.db.query("SELECT qty FROM ledger_income WHERE op_date = ?", (self.wh.today().isoformat(),))
        self.assertEqual(len(rows), 0)

    def test_deleted_right_after_the_bot_wrote_it(self):
        """Yozildi -> Google ga ketdi -> keyingi o'qishdan OLDIN o'chirildi: varaq oldingi holatiga qaytadi."""
        run(self.m.pull())
        before = self.stock_of()
        self.inn(7)
        self.drain()
        self.delete_in_google("Приход", lambda r: r[3] == "7")
        run(self.m.pull())
        self.assertEqual((self.today_in(), self.stock_of()), ([], before))

    def test_pending_rows_are_never_wiped(self):
        before = self.stock_of()
        self.inn(7)                                           # hali yuborilmagan
        run(self.debts.purchase(TODAY, "Мобах", "pending", 30_000, "Ali"))
        run(SR.reconcile_from_sheets())
        run(self.m.pull(True))
        run(self.debts.pull_sheet_changes())
        self.assertEqual(len(self.today_in()), 1)
        self.assertEqual(self.stock_of(), before + 7)
        self.assertEqual(run(self.debts.balance("Мобах")).debt, 30_000)
        self.assertTrue(self.queue("pending"))
        self.drain()
        self.assertEqual(len([r for r in self.remote_rows("Приход") if r[3] == "7"]), 1)

    def test_quantity_edited_in_sheets_comes_back(self):
        before = self.stock_of()
        self.inn(7)
        self.drain()
        self.edit_in_google("Приход", lambda r: r[3] == "7", 3, 3)
        run(SR.reconcile_from_sheets())
        self.assertEqual([e.qty for e in self.today_in()], [3])
        self.assertEqual(self.stock_of(), before + 3)

    def test_ttl_spares_the_google_api(self):
        run(SR.reconcile_from_sheets())
        reads = self.g.reads
        for _ in range(5):
            run(SR.reconcile_from_sheets(ttl=SR.TTL))
        self.assertEqual(self.g.reads, reads)


class Debts(Base):
    def setUp(self):
        super().setUp()
        run(self.debts.purchase(TODAY, "Мобах", "petlya", 70_000, "Ali"))
        run(self.debts.purchase(TODAY, "Мобах", "kromka", 40_000, "Ali"))
        self.drain()
        self.tab = self.debts.ledger_tab

    def debt(self, store="Мобах"):
        return run(self.debts.balance(store)).debt

    def summary(self):
        return [r[0] for r in self.remote_rows(self.debts.summary_tab)]

    def test_deleted_debt_row_leaves_no_ghost(self):
        self.delete_in_google(self.tab, lambda r: r[2] == "petlya")
        run(SR.reconcile_from_sheets())
        self.assertEqual(self.debt(), 40_000)
        self.assertEqual([e.description for e in run(self.debts.entries())], ["kromka"])
        self.assertEqual(len(self.db.query("SELECT * FROM supplier_debts_removed")), 1)
        self.drain()
        run(self.debts.reconcile_debts_with_sheets())           # ishga tushishdagi solishtirish ham qaytarmaydi
        self.drain()
        self.assertEqual([r[2] for r in self.remote_rows(self.tab)], ["kromka"])

    def test_every_row_of_a_store_deleted(self):
        self.delete_in_google(self.tab, lambda r: r[2] == "petlya")
        self.delete_in_google(self.tab, lambda r: r[2] == "kromka")
        run(SR.reconcile_from_sheets())
        self.drain()
        self.assertEqual((self.debt(), self.summary()), (0, []))

    def test_edited_amount_and_store_are_taken_from_sheets(self):
        self.edit_in_google(self.tab, lambda r: r[2] == "petlya", 3, 50_000)
        self.edit_in_google(self.tab, lambda r: r[2] == "kromka", 1, "Фурнимакс")
        run(SR.reconcile_from_sheets())
        self.drain()
        self.assertEqual((self.debt(), self.debt("Фурнимакс")), (50_000, 40_000))
        run(self.debts.reconcile_debts_with_sheets())           # qo'lda tahrir eski qiymatga qaytarilmaydi
        self.drain()
        self.assertEqual(sorted(r[1] for r in self.remote_rows(self.tab)), ["Мобах", "Фурнимакс"])
        self.assertEqual((self.debt(), self.debt("Фурнимакс")), (50_000, 40_000))

    def test_wiped_sheet_does_not_wipe_sqlite(self):
        for i in range(6):
            run(self.debts.purchase(TODAY, "Мобах", f"x{i}", 1_000 + i, "Ali"))
        self.drain()
        t = self.g.sheet(self.tab)
        t.grid[1:] = []
        self.g.engine.reset()
        run(SR.reconcile_from_sheets())
        self.assertEqual(len(run(self.debts.entries(limit=100))), 8)


class NewStore(Base):
    def speak(self, said, calls, role=Role.ADMIN):
        self.agent._client = VA.FakeGemini(speech=said, script={"keldi": calls})
        p = self.phone(role)
        p.say(said)
        return p

    def inflow(self, qty, supplier=""):
        args = {"product": "Ручка", "quantity": qty, "price_per_unit": 1000}
        return "draft_inflow", dict(args, supplier=supplier) if supplier else args

    def stores(self):
        return run(self.debts.stores())

    def test_new_store_from_the_income_card_keeps_product_and_quantity(self):
        p = self.speak("5 ta ruchka keldi", [self.inflow(5)])
        self.assertIn(NEW, p.labels())
        self.assertEqual(p.labels()[-2:], [NEW, "❌ Bekor qilish"])
        p.tap(NEW)
        self.assertIn(PROMPT, p.text)
        self.assertEqual(p.labels(), ["⬅️ Orqaga", "❌ Bekor qilish"])
        p.tap("⬅️ Orqaga")
        self.assertIn(NEW, p.labels())
        p.tap(NEW).say("  Jasur Mebel ")
        self.assertIn("Jasur Mebel", p.text)
        self.assertIn("✅ To'langan", p.labels())
        self.assertIn("💳 Qarzga", p.labels())
        draft = list(self.agent.drafts._items.values())[0]
        self.assertEqual((draft.payload["qty"], draft.payload["supplier"]), (5, "Jasur Mebel"))
        p.tap("🏪 Do'konni o'zgartirish")                     # tahrirlash tugmalarida ham bor
        self.assertIn(NEW, p.labels())
        self.assertIn("Jasur Mebel", p.labels())

    def test_new_store_is_permanent_and_never_cloned(self):
        name, existed = run(self.debts.create_store("Jasur Mebel"))
        self.assertEqual((name, existed), ("Jasur Mebel", False))
        for spelled in ("jasur mebel", "ЖАСУР МЕБЕЛ", "Jasur  MEBEL"):
            self.assertEqual(run(self.debts.create_store(spelled)), ("Jasur Mebel", True), spelled)
        self.assertEqual(run(self.debts.create_store("mobaks")), ("Мобах", True))
        for bad in ("", "   ", "123", "Naqd"):
            self.assertEqual(run(self.debts.create_store(bad)), ("", False), bad)
        restarted = SupplierDebtService(self.client, self.db, self.debts._tz)
        self.assertEqual([s for s in run(restarted.stores()) if "jasur" in s.lower()], ["Jasur Mebel"])
        self.assertIn("Jasur Mebel", run(self.wh.known_names(SUPPLIER)))
        self.drain()
        cells = [str(c) for r in self.g.rows("Справочник", "FORMATTED") for c in r]
        self.assertEqual(cells.count("Jasur Mebel"), 1)
        p = self.speak("5 ta ruchka keldi", [self.inflow(5)])   # keyingi safar — 1 bosishli tugma
        self.assertIn("Jasur Mebel", p.labels())

    def test_batch_card_new_store(self):
        p = self.speak("5 ta ruchka va 3 ta ruchka keldi", [self.inflow(5), self.inflow(3)])
        self.assertIn(NEW, p.labels(), p.text)
        p.tap(NEW)
        self.assertIn(PROMPT, p.text)
        p.say("Jasur Mebel")
        self.assertIn("Jasur Mebel", p.text)
        self.assertIn("💳 Qarzga", p.labels())

    def test_menu_income_new_store(self):
        p = self.phone(Role.STOREKEEPER)
        p.say("📦 Ombor").tap("➕ Kirim").say("Ruchka 5 ta")
        while NEW not in p.labels():
            p.tap("⏭*")
        labels = p.labels()
        self.assertLess(labels.index(NEW), labels.index("❌ Bekor qilish"))
        p.tap(NEW)
        self.assertIn(PROMPT, p.text)
        p.tap("⬅️ Orqaga")
        self.assertIn(NEW, p.labels())
        p.tap(NEW).say("Jasur Mebel")
        self.assertIn("narxi", p.text)                        # sehrgar davom etadi: mahsulot va miqdor joyida
        self.assertIn("Ruchka — 5 dona", p.text)
        p.say("1000")
        self.assertIn("Jasur Mebel", p.text)
        self.assertIn("Jasur Mebel", self.stores())

    def test_debt_menu_new_store(self):
        run(self.debts.purchase(TODAY, "Мобах", "petlya", 70_000, "Ali"))
        p = self.phone(Role.ADMIN).say("💸 Moliya")
        p.tap("💳 Do'konlar qarzi").tap(p.t["dm_btn_buy"])
        self.assertIn(NEW, p.labels(), p.labels())
        p.tap(NEW).say("Jasur Mebel")
        self.assertIn("Jasur Mebel", p.text)
        self.assertIn("Jasur Mebel", self.stores())


class DeleteRanking(Base):
    """Jadvalda eski qatorlar bor (01.12, 15.12) — model aynan eski qatorni ko'rsatsa ham."""

    def old_row(self):
        return next(e.row for e in run(self.wh.flow_entries("in", "Ручка")) if e.day == date(2026, 12, 1))

    def speak(self, said, calls=None):
        calls = calls or [("find_entries", {"kind": "inflow", "product": "Ручка"}),
                          ("draft_delete_entry", {"kind": "inflow", "row": self.old_row()})]
        self.agent._client = VA.FakeGemini(speech=said, script={"ruchka": calls, "kirim": calls})
        self.agent.today = lambda: self.wh.today()
        p = self.phone(Role.ADMIN)
        p.say(said)
        return p

    def left(self):
        return [r[3] for r in self.remote_rows("Приход")]

    def confirm(self, p):
        p.tap(p.t["ai_btn_ok"])
        self.drain()

    def test_today_word_targets_todays_row(self):
        self.inn(7)
        self.drain()
        p = self.speak("bugungi ruchka kirimini o'chir")
        self.assertIn(self.wh.today().strftime("%d.%m.%Y"), p.text)
        self.assertNotIn("01.12", p.text)
        self.confirm(p)
        self.assertEqual(self.left(), ["10", "1"])

    def test_today_row_gone_from_sheets_never_falls_back_to_old(self):
        self.inn(7)
        self.drain()
        self.delete_in_google("Приход", lambda r: r[3] == "7")
        p = self.speak("bugungi ruchka kirimini o'chir")
        self.assertIn("Bugun uchun mos kirim topilmadi", p.text)
        self.assertNotIn(p.t["ai_btn_ok"], p.labels())
        self.assertEqual(self.agent.drafts._items, {})
        self.assertEqual(self.left(), ["10", "1"])

    def test_voice_with_date_today_is_also_strict(self):
        p = self.speak("ruchka", [("find_entries", {"kind": "inflow", "product": "Ручка",
                                                    "date": self.wh.today().isoformat()}),
                                  ("draft_delete_entry", {"kind": "inflow", "row": self.old_row()})])
        self.assertIn("Bugun uchun", p.text)
        self.assertEqual(self.agent.drafts._items, {})

    def test_without_today_word_today_is_listed_first(self):
        self.inn(7)
        p = self.speak("ruchka kirimini o'chir")
        first, second = p.labels()[:2]
        self.assertTrue(first.startswith("📅 " + self.wh.today().strftime("%d.%m")), p.labels())
        self.assertIn("7 dona", first)
        self.assertIn("14,000 uzs", first)
        self.assertIn("Akfa", first)
        self.assertTrue(second.startswith("📅 01.12"), p.labels())

    def test_several_old_rows_newest_first_and_tapped_one_is_deleted(self):
        p = self.speak("ruchka kirimini o'chir")
        self.assertEqual([x[:7] for x in p.labels()[:2]], ["📅 15.12", "📅 01.12"])
        p.tap(p.labels()[1])
        self.assertIn("01.12.2026", p.text)
        self.confirm(p)
        self.assertEqual(self.left(), ["1"])

    def test_quantity_in_the_phrase_picks_that_row(self):
        p = self.speak("10 ta ruchka kirimini o'chir")
        self.assertIn("01.12.2026", p.text)
        self.assertIn(p.t["ai_btn_ok"], p.labels())

    def test_todays_income_question_after_manual_delete(self):
        self.inn(7)
        self.drain()
        self.delete_in_google("Приход", lambda r: r[3] == "7")
        self.agent.today = lambda: self.wh.today()
        from app.services import ai_agent as AA
        ctx = AA.Ctx(1, Role.ADMIN, "uz", "T")
        ctx.text, ctx.only_today = "bugun nima kirim bo'ldi?", True
        run(SR.reconcile_from_sheets())
        res = run(self.agent.run_tool("find_entries", {"kind": "inflow"}, ctx))
        self.assertEqual((res["count"], res["entries"], ctx.notice), (0, [], ""))


if __name__ == "__main__":
    unittest.main()
