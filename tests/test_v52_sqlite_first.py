"""v52: SQLite-first + sync_queue, ↩️ Undo, 🕕 kechki savol, 💾 zaxira, yangi Sklad / Usta menyusi, ⚡ shaxsiy top-6.

Run: `python -m pytest tests/test_v52_sqlite_first.py`"""
import asyncio
import gzip
import sqlite3
import sys
import tempfile
import time
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace as NS

sys.path.insert(0, str(Path(__file__).resolve().parent))
from mirror_env import TODAY, TZ, MirrorWorld, V, W, World, run  # noqa: E402
from pay_steps import pay_taps  # noqa: E402

from app.core.permissions import Role  # noqa: E402
from app.handlers import quick  # noqa: E402
from app.keyboards import hubs as H  # noqa: E402
from app.keyboards.reply import all_menu_keys, main_menu_kb  # noqa: E402
from app.locales.texts import TEXTS, get_texts  # noqa: E402
from app.services import actor, backup, keyboard_refresh as KR, undo, voice_guide as VG  # noqa: E402
from app.services import ai_agent as AA  # noqa: E402

T = get_texts("uz")
UNDO, UNDONE = "↩️ Bekor qilish", "↩️ Bekor qilindi — oldingi holat tiklandi."
SK = ["📦 Ombor", "📝 Yo'qlama", "🥗 Oziq-ovqat", "⚙️ Qo'shimcha"]
LANGS = ("uz", "cyrl", "ru")


def labels(kb):
    return [b.text for r in kb.keyboard for b in r]


# ============================== 1–2. SQLite-first ==============================
class HotPaths(MirrorWorld):
    def test_wal(self):
        got = [self.db.query(f"PRAGMA {p}")[0][0] for p in ("journal_mode", "synchronous", "busy_timeout", "foreign_keys")]
        self.assertEqual(got, ["wal", 1, 5000, 1])

    def test_reads_never_touch_google(self):
        self.g.down = True                                      # internet umuman yo'q
        p = self.phone(Role.STOREKEEPER)
        p.say("📦 Ombor").tap("📊 Qoldiqlar")
        p.say("📦 Ombor").tap("⚠️ Tanqislar*")
        p.say("📦 Ombor").tap("➖ Chiqim")
        self.assertTrue([x for x in p.labels() if "Ruchka (" in x])
        self.phone(Role.ADMIN).say("💸 Moliya").tap("💳 Do'konlar qarzi")
        run(self.wh.low_items())
        run(self.wh.top_products("in"))
        run(self.wh.all_entries("in"))
        run(self.debts.balances())
        run(self.debts.entries())
        run(self.wh.catalog(force=True))
        self.assertEqual((self.g.reads, self.g.writes), (0, 0))

    def test_catalog_under_10_ms(self):
        run(self.wh.catalog(force=True))
        best = min(self._ms() for _ in range(10))
        self.assertLess(best, 10)

    def _ms(self):
        t = time.perf_counter()
        run(self.wh.catalog())
        return (time.perf_counter() - t) * 1000

    def test_write_is_local_first_then_google_once(self):
        before = self.stock_of()
        self.out(2)
        self.assertEqual((self.stock_of(), self.g.writes), (before - 2, 0))
        self.assertEqual([r["status"] for r in self.queue()], ["pending"])
        rows = len(self.remote_rows("Расход"))
        self.assertEqual(self.drain()["pending"], 0)
        self.assertEqual(len(self.remote_rows("Расход")), rows + 1)
        self.assertEqual([r["status"] for r in self.queue()], ["done"])
        self.assertEqual(len({r["operation_id"] for r in self.queue()}), 1)
        self.drain()
        self.assertEqual(len(self.remote_rows("Расход")), rows + 1)

    def test_lost_answer_and_429_never_duplicate(self):
        rows = len(self.remote_rows("Приход"))
        self.inn(4, day=date(2026, 12, 10))
        self.g.fail = [("after", 0), ("before", 429), ("before", 503)]
        while self.m.pending():
            self.db.transaction(lambda c: c.execute("UPDATE sync_queue SET next_retry_at = 0"))
            run(self.m.drain_once())
        got = self.remote_rows("Приход")
        self.assertEqual(len(got), rows + 1)
        # 📅 o'tgan sana: 01.12 va 15.12 orasiga qo'yiladi
        self.assertEqual([r[0] for r in got], ["01.12.2026", "10.12.2026", "15.12.2026"])
        self.assertEqual(self.stock_of(), self.g_stock("Ручка"))

    def g_stock(self, name):
        return next(r[3] for r in self.g.rows("Остатки и Расходы")[1:] if r[0] == name)

    def test_terminal_failure_alerts_admin_and_keeps_data(self):
        said = []

        async def alert(text):
            said.append(text)
        self.m.on_failure = alert
        before = self.stock_of()
        self.out(3)
        self.g.fail = [("before", 400)] * 9
        for _ in range(4):
            self.db.transaction(lambda c: c.execute("UPDATE sync_queue SET next_retry_at = 0"))
            run(self.m.drain_once())
        self.assertEqual((len(said), self.m.health()["failed"]), (1, 1))
        self.assertEqual(self.stock_of(), before - 3)
        run(self.m.pull(True))                                  # solishtirish ham uni yo'qotmaydi
        self.assertEqual(self.stock_of(), before - 3)
        self.g.fail = []
        self.assertEqual(self.m.retry_failed(), 1)              # 🔁 Qayta yuborish
        self.drain()
        self.assertEqual((self.m.health()["failed"], self.g_stock("Ручка")), (0, before - 3))

    def test_manual_sheet_edit_is_pulled_without_losing_pending(self):
        before = self.stock_of("Клей")
        self.out(2)
        for c, v in enumerate(["18.12.2026", "Клей", "кг", 7, 1000, 7000, "qo'lda"]):       # Sheets da qo'lda qator
            next(t for t in self.g.tabs.values() if t.title == "Приход").put(3, c, v)
        self.g.engine.reset()
        run(self.m.pull())
        self.assertEqual(self.stock_of("Клей"), before + 7)
        self.assertEqual(self.stock_of(), 11.0)                 # yuborilmagan chiqim joyida
        self.drain()
        self.assertEqual((self.g_stock("Ручка"), self.g_stock("Клей")), (11, before + 7))

    def test_restart_keeps_pending_operations(self):
        from app.services.sheets import SheetsClient
        self.out(2)
        cl = SheetsClient.from_spreadsheet(self.g, TZ)
        m = cl.attach(self.db)
        m.register(warehouse=self.wh, debts=self.debts, other=self.wh.other, shop=self.shop, flows=self.fl)
        self.assertEqual(m.pending(), 1)

    def test_debt_balance_updates_and_syncs(self):
        run(self.debts.purchase(TODAY, "Мобах", "test", 70_000, "Ali"))
        run(self.debts.pay(TODAY, "Мобах", 20_000, "Ali"))
        self.assertEqual((run(self.debts.balance("Мобах")).debt, self.g.writes), (50_000, 0))
        self.drain()
        from app.services import supplier_debts as SD
        row = next(r for r in self.remote_rows(SD.SUMMARY_TAB) if r[0] == "Мобах")
        self.assertIn("Долг", row[5])                           # 🛡 F ustuni: ruxsat etilgan qiymat
        self.assertEqual(self.db.query("SELECT COUNT(*) AS n FROM store_debts")[0]["n"], 2)

    def test_mirror_tables(self):
        run(self.wh.catalog(force=True))
        self.out(1)
        for name, n in (("catalog", 4), ("ledger_income", 2), ("ledger_outgoing", 3)):
            self.assertEqual(self.db.query(f"SELECT COUNT(*) AS n FROM {name}")[0]["n"], n, name)
        idx = {r["name"] for r in self.db.query("SELECT name FROM sqlite_master WHERE type = 'index'")}
        self.assertTrue([i for i in idx if "ledger" in i or "catalog" in i], idx)

    def test_low_stock_alert_comes_without_google(self):
        heard = []

        async def listener(new, catalog):
            heard.append([p.name for p in new])
        self.g.down = True
        from app.services.stock_alerts import DeficitTracker
        tr = self.wh.deficit_tracker = DeficitTracker()
        tr.listener = listener
        run(self.wh.catalog(force=True))
        run(self.wh.update_product("Ручка", min_stock=5))
        self.out(10)
        run(self.wh.catalog(force=True))
        run(asyncio.sleep(0.05))
        self.assertIn(["Ручка"], heard)
        self.assertEqual(self.g.writes, 0)


# ============================== 7. ↩️ Undo ==============================
class NewYear(MirrorWorld):
    def test_new_year_sheet_is_created_and_used(self):
        """📅 1-yanvar: «Магазин 2027» varag'i Google da yaratiladi, keyin yana SQLite dan ishlaydi."""
        day = date(2027, 1, 2)
        run(self.shop.set_day(day, 90_000, True))
        self.drain()
        run(self.m.pull(True))
        self.assertIn("Магазин 2027", [t.title for t in self.g.tabs.values()])
        self.assertEqual(run(self.shop.get_day(day))[1], 90_000)


class Undo(MirrorWorld):
    def chiqim(self, p=None):
        p = p or self.phone(Role.STOREKEEPER)
        return p.say("📦 Ombor").tap("➖ Chiqim").say("Samadga 2 ta ruchka").tap("✅ Saqlash")

    def test_outflow_undo_before_sync(self):
        before = self.stock_of()
        p = self.chiqim()
        self.assertEqual(self.stock_of(), before - 2)
        p.tap(UNDO)
        self.assertEqual((p.text, self.stock_of()), (UNDONE, before))
        self.assertEqual({r["status"] for r in self.queue()}, {"cancelled"})
        rows = self.remote_rows("Расход")
        self.drain()
        self.assertEqual(self.remote_rows("Расход"), rows)

    def test_outflow_undo_after_sync_removes_the_google_row(self):
        before, rows = self.stock_of(), self.remote_rows("Расход")
        p = self.chiqim()
        self.drain()
        self.assertEqual(len(self.remote_rows("Расход")), len(rows) + 1)
        p.tap(UNDO)
        self.drain()
        self.assertEqual((self.remote_rows("Расход"), self.stock_of()), (rows, before))

    def test_double_tap_saves_and_undoes_once(self):
        p = self.phone(Role.STOREKEEPER).say("📦 Ombor").tap("➖ Chiqim").say("Samadga 2 ta ruchka")
        before = self.stock_of()
        data = next(b.callback_data for r in p.last.kb.inline_keyboard for b in r if b.text == "✅ Saqlash")
        st, sd = run(p.state.get_state()), run(p.state.get_data())
        p.press(data)
        run(p.state.set_state(st)), run(p.state.set_data(sd))    # ikkinchi bosish: eski holat hali o'qilgan edi
        p.press(data)
        self.assertEqual(self.stock_of(), before - 2)
        op = self.db.query("SELECT operation_id FROM operations")[0]["operation_id"]
        self.assertEqual([run(undo.revert(op, p.user.id)) for _ in range(2)], [undo.OK, undo.DONE])
        self.assertEqual(self.stock_of(), before)

    def test_two_outflows_in_one_message_are_two_operations(self):
        before = self.stock_of()
        p = self.chiqim().tap("➖ Yana chiqim").say("Samadga 2 ta ruchka").tap("✅ Saqlash")
        self.assertEqual(self.stock_of(), before - 4, p.text)

    def test_expired_and_foreign(self):
        p = self.chiqim()
        op = self.db.query("SELECT operation_id FROM operations")[0]["operation_id"]
        self.assertEqual(run(undo.revert(op, 999)), undo.FOREIGN)
        self.db.transaction(lambda c: c.execute("UPDATE operations SET created_at = created_at - 60"))
        p.tap(UNDO)
        self.assertEqual(p.alerts, [T["un_late"]])
        self.assertNotIn(UNDO, p.labels())

    def test_inflow_with_debt(self):
        before = self.stock_of()
        p = self.phone(Role.STOREKEEPER).say("📦 Ombor").tap("➕ Kirim").say("Mobaksdan 5 ta ruchka 3000 dan").tap("💳 Qarzga").tap("Асил")
        self.assertEqual((self.stock_of(), run(self.debts.balance("Мобах")).debt), (before + 5, 15_000))
        p.tap(UNDO)
        self.assertEqual((self.stock_of(), run(self.debts.balance("Мобах")).debt), (before, 0))

    def test_used_inflow_is_not_undone_below_zero(self):
        async def job():
            async with undo.operation("op-in", "inflow", 1):
                from app.services.warehouse import InflowItem
                await self.wh.save_inflow([InflowItem(name="Клей", unit="кг", qty=4, price=1, supplier="Akfa")])
        run(job())
        self.out(8, name="Клей")
        with self.assertRaises(undo.NegativeUndo):
            run(undo.revert("op-in", 1))
        self.assertEqual(self.stock_of("Клей"), 1)

    def test_expenses_debt_payment_and_correction(self):
        total = lambda: self.db.query("SELECT COALESCE(SUM(amount), 0) AS s FROM expenses")[0]["s"]  # noqa: E731

        async def other():
            async with undo.operation("o1", "other", 1):
                await self.wh.other.add(TODAY, "Транспорт", "taxi", 50_000, "Ali")

        async def pay():
            async with undo.operation("o3", "debt_pay", 1):
                await self.debts.pay(TODAY, "Мобах", 20_000, "Ali")

        async def adj():
            async with undo.operation("o4", "adjust", 1):
                await self.wh.adjust_stock("Ручка", delta=-3)
        run(self.debts.purchase(TODAY, "Мобах", "x", 70_000, "Ali"))
        for job, op, probe in ((other, "o1", total), (pay, "o3", lambda: run(self.debts.balance("Мобах")).debt), (adj, "o4", self.stock_of)):
            was = probe()
            run(job())
            self.assertNotEqual(probe(), was, op)
            self.assertEqual(run(undo.revert(op, 1)), undo.OK, op)
            self.assertEqual(probe(), was, op)

    def test_food_expense_restores_the_previous_amount(self):
        async def food(op, amount):
            async with undo.operation(op, "shop", 1):
                await self.shop.set_day(TODAY, amount, True)
        run(food("f1", 100_000))
        run(food("f2", 123_000))
        self.assertEqual(run(self.shop.get_day(TODAY))[1], 123_000)
        self.assertEqual(run(undo.revert("f2", 1)), undo.OK)
        self.assertEqual(run(self.shop.get_day(TODAY))[1], 100_000)
        self.assertEqual(run(undo.revert("f1", 1)), undo.OK)
        self.assertIsNone(run(self.shop.get_day(TODAY))[1])

    def test_every_ai_card_can_be_undone(self):
        from app.keyboards.callbacks import AiCb
        self.agent._shop = self.shop
        run(self.debts.purchase(TODAY, "Мобах", "x", 70_000, "A"))

        def state():
            return (self.stock_of(), self.stock_of(V.PETLYA), run(self.debts.balance("Мобах")).debt,
                    self.db.query("SELECT COALESCE(SUM(amount), 0) AS s FROM expenses")[0]["s"])
        for role, tool, kw in (
                (Role.STOREKEEPER, "draft_inflow", dict(product="Ruchka", quantity=5, price_per_unit=3000, supplier="Mobaks")),
                (Role.STOREKEEPER, "draft_outflow", dict(product="Ruchka", quantity=2, recipient="Самад уста")),
                (Role.ADMIN, "draft_store_payment", dict(store="Mobaks", amount="10 000")),
                (Role.ADMIN, "draft_store_purchase", dict(store="Mobaks", amount="50 000", description="Petlya pryamoy 10 dona")),
                (Role.STOREKEEPER, "draft_shop_expense", dict(amount="45 000", description="non")),
                (Role.STOREKEEPER, "draft_other_expense", dict(amount="45 000", description="taxi", category="Транспорт"))):
            d = self.tool(tool, role=role, **kw).drafts[0]
            p = self.phone(role).say("📦 Ombor")
            d.user_id, was = p.user.id, state()
            from app.services import purchase_card as PC
            for data in (pay_taps(d.id) if PC.needs_pay(d) else [AiCb(a="ok", d=str(d.id)).pack()]):
                p.press(data)
            self.assertNotEqual(state(), was, tool)
            p.tap(UNDO)
            self.assertEqual((state(), UNDONE in [m.text for m in p.mine]), (was, True), tool)

    def test_attendance_mark(self):
        name = run(self.attendance.day_marks(TODAY))[0]

        async def mark():
            async with undo.operation("a1", "worker_mark", 1):
                await self.attendance.set_mark(TODAY, name.row, name.name, "-")
        run(mark())
        run(undo.revert("a1", 1))
        self.assertEqual(run(self.attendance.day_marks(TODAY))[0].mark, name.mark)

    def test_master_outflow_has_undo(self):
        self.db.transaction(lambda c: c.execute("INSERT INTO users (id, full_name, role, status) VALUES (13, 'U', 'master', 'active')"))
        p = self.phone(Role.MASTER)
        p.user.master_name = "Самад уста"
        before = self.stock_of()
        p.say("➖ Chiqim").say("ruchka").say("2")
        ok = next((x for x in p.labels() if x.startswith("✅")), None)
        self.assertTrue(ok, p.labels())
        p.tap(ok).tap(UNDO)
        self.assertEqual((p.text, self.stock_of()), (UNDONE, before))


# ============================== 5–6. menyular ==============================
class Menus(World):
    def test_storekeeper_is_strictly_2x2(self):
        kb = main_menu_kb(T, Role.STOREKEEPER, phone=True)
        self.assertEqual((labels(kb), [len(r) for r in kb.keyboard]), (SK, [2, 2]))
        for lang in LANGS:
            t = get_texts(lang)
            self.assertFalse([x for x in labels(main_menu_kb(t, Role.STOREKEEPER, phone=True))
                              if any(w in x.lower() for w in ("dashboard", "yordam", "ёрдам", "помощь"))])

    def test_phone_row_only_until_verified(self):
        self.assertEqual(len(main_menu_kb(T, Role.STOREKEEPER, phone=False).keyboard), 3)
        no, yes = [NS(role=Role.STOREKEEPER, real_role=Role.STOREKEEPER, lang="uz", phone=p, id=5, full_name="A", username="",
                      status="active") for p in (None, "+998901112233")]
        self.assertNotEqual(KR.user_signature("https://x", no), KR.user_signature("https://x", yes))

    def test_hubs(self):
        p = self.phone(Role.STOREKEEPER).say("📦 Ombor")
        self.assertEqual([re_low(x) for x in p.labels()],
                         ["➕ Kirim", "➖ Chiqim", "📊 Qoldiqlar", "⚠️ Tanqislar", "⚙️ Tanqislarni boshqarish",
                          "🔇 Yashirilgan mahsulotlar", "📋 Mahsulotlar", "🔄 Korrektirovka"])
        p = self.phone(Role.STOREKEEPER).say("⚙️ Qo'shimcha")
        self.assertEqual(p.labels(), ["📊 To'lov hisoboti", "💰 Ishchilar & Oylik", "🧾 Boshqa xarajatlar", "🎤 Ovozli buyruqlar",
                                      "🌐 Til"])
        self.assertFalse([w for w in ("Yo'qlama", "Oziq") if w in p.text])
        for act in ("ai", "users", "roll", "sync", "debts", "report"):
            self.assertFalse(H.can(Role.STOREKEEPER, act), act)
        self.assertEqual([r for r in Role if H.can(r, "sync")], [Role.ADMIN])

    def test_direct_flows_and_old_buttons(self):
        for said, want in (("📝 Yo'qlama", "Yo'qlama"), ("🥗 Oziq-ovqat", "Oziq"), ("🎤 Yordam", "Qo'shimcha"),
                           ("📊 Qoldiq & Tanqis", "Ombor"), ("➕ Kirim", "KIRIM"), ("➖ Chiqim", "CHIQIM")):
            self.assertIn(want, self.phone(Role.STOREKEEPER).say(said).text, said)

    def test_yoqlama_back_closes_it(self):
        p = self.phone(Role.STOREKEEPER).say("📝 Yo'qlama")
        p.tap("⬅️ Orqaga")
        self.assertEqual(p.mine, [])

    def test_master_has_no_mening_olganlarim(self):
        self.assertEqual(labels(main_menu_kb(T, Role.MASTER, phone=True)), ["➖ Chiqim", "📊 Qoldiqlar", "⚙️ Qo'shimcha"])
        for lang in LANGS:
            self.assertFalse([k for k, v in TEXTS[lang].items() if isinstance(v, str) and (
                "ening olganlarim" in v or "енинг олганларим" in v or "Что я взял" in v)], lang)
        self.assertFalse([k for k in all_menu_keys(Role.MASTER) if "mine" in k])
        self.assertEqual(self.phone(Role.MASTER).say("⚙️ Qo'shimcha").labels(), ["🎤 Ovozli buyruqlar", "🌐 Til"])
        self.assertEqual(set(VG.role_items(Role.MASTER)), {"m_take", "find"})
        self.assertNotIn("my_outflows", {x.name for x in AA.AIAgent("", "", TZ).tools_for(Role.MASTER)})
        self.assertIn("my_outflows", {x.name for x in AA.AIAgent("", "", TZ).tools_for(Role.ADMIN)})
        p = self.phone(Role.MASTER).say("📋 Mening olganlarim")          # telefonda qolgan eski tugma
        self.assertEqual(p.text, T["m_help"])

    def test_old_keyboards_refresh_silently(self):
        sig = KR.user_signature("https://x", NS(role=Role.MASTER, real_role=Role.MASTER, lang="uz", phone="+1", id=1,
                                                full_name="A", username="", status="active"))
        self.assertRegex(sig, r"^[0-9a-f]{16}\+?$")

    def test_admin_sync_screen(self):
        p = self.phone(Role.ADMIN).say("🛠 Boshqaruv").tap("🔄 Sinxron holati")
        self.assertIn("Hammasi yetkazilgan", p.text)
        self.assertNotIn("🔄 Sinxron holati", self.phone(Role.BOSS).say("🛠 Boshqaruv").labels())


def re_low(x):
    return x.split(" (")[0]


# ============================== 8. 🕕 kechki savol, 4. 💾 zaxira ==============================
class Evening(World):
    def ops(self, holiday=False, n=0):
        from app.services.jobs import OpsScheduler
        self.sent = []
        o = OpsScheduler.__new__(OpsScheduler)

        async def list_by_role(role):
            self.assertEqual(role, Role.STOREKEEPER)
            return [NS(id=7, lang="uz", is_active=True)]

        async def is_holiday(day):
            return holiday

        async def counts(day):
            return n, 0

        async def send(chat_id, text, reply_markup=None, **kw):
            self.sent.append((chat_id, text, [b.text for r in reply_markup.inline_keyboard for b in r]))
        from app.storage.report_log import ReportLog
        from datetime import time as clock
        o._repo, o._attendance, o._wh = NS(list_by_role=list_by_role), NS(is_holiday=is_holiday), NS(day_counts=counts)
        o._bot, o._log, o._checkin_at, o._retry = NS(send_message=send), ReportLog(self.db), clock(18, 0), {}
        for k in ("_tries", "_failed", "_next_try", "_retry_at"):
            setattr(o, k, {})
        return o

    def test_only_storekeeper_once_with_three_buttons(self):
        o = self.ops()
        run(o._evening_checkin(datetime(2026, 12, 18, 17, 59, tzinfo=TZ)))
        self.assertEqual(self.sent, [])
        for _ in range(2):
            run(o._evening_checkin(datetime(2026, 12, 18, 18, 0, tzinfo=TZ)))
        self.assertEqual(self.sent, [(7, "Bugun ombordan kirim yoki chiqim bo'ldimi?", ["➕ Kirim", "➖ Chiqim", "✅ Bugun yo'q"])])

    def test_count_holiday_sunday(self):
        run(self.ops(n=3)._evening_checkin(datetime(2026, 12, 18, 18, 5, tzinfo=TZ)))
        self.assertIn("3 ta amal", self.sent[0][1])
        run(self.ops(holiday=True)._evening_checkin(datetime(2026, 12, 21, 18, 5, tzinfo=TZ)))
        self.assertEqual(self.sent, [])
        run(self.ops()._evening_checkin(datetime(2026, 12, 20, 18, 5, tzinfo=TZ)))      # yakshanba
        self.assertEqual(self.sent, [])

    def test_buttons_work(self):
        kb = quick.checkin_kb(T)
        for i, want in ((0, "KIRIM"), (1, "CHIQIM")):
            p = self.phone(Role.STOREKEEPER).say("⚙️ Qo'shimcha")
            p.press(kb.inline_keyboard[0][i].callback_data)
            self.assertIn(want, p.text)
        p = self.phone(Role.STOREKEEPER).say("⚙️ Qo'shimcha")
        p.press(kb.inline_keyboard[1][0].callback_data)
        self.assertEqual((p.text, p.alerts, len(p.mine)), (T["ck_thanks"], [], 1))

    def test_backup(self):
        sent = []

        async def send_document(chat, doc, **kw):
            sent.append(chat)
        with tempfile.TemporaryDirectory() as d:
            for i in range(12):
                run(backup.run(NS(send_document=send_document), self.db, [1], Path(d), datetime(2026, 12, 1, 3, 30) + timedelta(days=i), 10))
            files = sorted(Path(d).iterdir())
            self.assertEqual((len(files), sent), (10, [1] * 12))
            raw = Path(d) / "x.db"
            raw.write_bytes(gzip.decompress(files[-1].read_bytes()))
            con = sqlite3.connect(raw)
            self.assertEqual(con.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertTrue(con.execute("SELECT COUNT(*) FROM categories").fetchone()[0])
            con.close()


# ============================== 9. ⚡ shaxsiy top-6 ==============================
class Top6(MirrorWorld):
    def names(self, uid, flow="out"):
        return [p.name for p in run(self.wh.top_products(flow, user_id=uid))]

    def test_personal_first_then_global(self):
        self.assertEqual(self.names(50)[0], "Ручка")                    # umumiy tarix
        run(self.wh.usage._db.execute("INSERT INTO user_product_stats VALUES (50, 'клей', 'out', ?, 3, 1)", (self.wh.today().isoformat(),)))
        old = (self.wh.today() - timedelta(days=20)).isoformat()
        run(self.wh.usage._db.execute("INSERT INTO user_product_stats VALUES (50, 'петля угловая', 'out', ?, 99, 1)", (old,)))
        got = self.names(50)
        self.assertEqual(got[:2], ["Клей", "Ручка"])                    # 14 kundan eskisi hisobga olinmaydi
        self.assertEqual((self.names(51)[0], len(got) <= 6), ("Ручка", True))
        p = self.phone(Role.STOREKEEPER, uid=50)
        with_actor = actor.set_actor(50, "x") if hasattr(actor, "set_actor") else None
        p.say("📦 Ombor").tap("➖ Chiqim")
        self.assertTrue([x for x in p.labels() if x.startswith("Ruchka (")], (p.labels(), with_actor))


class EarlyAnswers(unittest.TestCase):
    def test_slow_handler_is_answered_and_alert_is_not_lost(self):
        from aiogram.methods import AnswerCallbackQuery
        from app.services.early_answer import AnswerGuard, EarlyAnswer
        from aiogram.types import CallbackQuery, User
        early, out = EarlyAnswer(0.01), []
        guard = AnswerGuard(early)

        async def send(bot, method):
            out.append(type(method).__name__)

        class Cb(CallbackQuery):
            async def answer(self, *a, **kw):
                await guard(send, None, AnswerCallbackQuery(callback_query_id=self.id))
        cb = Cb(id="q1", from_user=User(id=1, is_bot=False, first_name="a"), chat_instance="1", data="x")

        async def handler(event, data):
            await asyncio.sleep(0.05)
            await guard(send, None, AnswerCallbackQuery(callback_query_id="q1", text="⛔", show_alert=True))
        run(early(handler, cb, {}))
        self.assertEqual(out, ["AnswerCallbackQuery", "SendMessage"])


if __name__ == "__main__":
    unittest.main(argv=sys.argv[:1])
