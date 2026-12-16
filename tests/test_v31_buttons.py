"""v31: per-user MenuButtonWebApp, tugmali do'kon / qarz CRUD (AI siz) va Admin'dan 4 funksiyani olib tashlash.
unittest; `python tests/test_v31_buttons.py <repo>`."""
import asyncio
import importlib
import sys
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

REPO = sys.argv[1] if len(sys.argv) > 1 and __import__("os").path.isdir(sys.argv[1] + "/app") else "."
sys.path.insert(0, REPO)
import app.handlers  # noqa: E402,F401
from aiogram.fsm.context import FSMContext  # noqa: E402
from aiogram.fsm.storage.base import StorageKey  # noqa: E402
from aiogram.fsm.storage.memory import MemoryStorage  # noqa: E402
from aiogram.types import MenuButtonDefault, MenuButtonWebApp  # noqa: E402

from app.core.permissions import ROLE_PERMISSIONS, Permission, Role, has_permission  # noqa: E402
from app.handlers import ai_confirm, debt_manage as dm  # noqa: E402
from app.keyboards.callbacks import AiCb, DmCb  # noqa: E402
from app.keyboards.reply import all_menu_keys, main_menu_kb, second_menu_kb  # noqa: E402
from app.locales.texts import TEXTS, get_texts  # noqa: E402
from app.services import ai_agent as AA  # noqa: E402
from app.services import cache_bus  # noqa: E402
from app.services import webapp_menu  # noqa: E402
from app.services.drafts import DRAFTS  # noqa: E402
from app.keyboards.webapp import set_webapp_url  # noqa: E402

TZ = ZoneInfo("Asia/Tashkent")
SETTINGS = SimpleNamespace(timezone=TZ)
T = get_texts("uz")


def run(coro):
    return asyncio.run(coro)


def user(role, uid=7, lang="uz"):
    return SimpleNamespace(id=uid, full_name="Test", username="", phone="1", role=role, real_role=role, lang=lang,
                           is_active=True, master_name=None)


# ======================= 1) 🔘 per-user MenuButtonWebApp =======================
class FakeMenuBot:
    def __init__(self):
        self.calls = []

    async def set_chat_menu_button(self, chat_id=None, menu_button=None):
        self.calls.append((chat_id, menu_button))


class T1MenuButton(unittest.TestCase):
    def setUp(self):
        set_webapp_url("https://zz.example.com/dashboard")

    def tearDown(self):
        set_webapp_url("")

    def sync(self, role, lang="uz", uid=11):
        bot = FakeMenuBot()
        ok = run(webapp_menu.sync_user_menu_button(bot, uid, role, lang))
        return ok, bot.calls

    def test_boss_and_admin_get_webapp_button(self):
        for role in (Role.BOSS, Role.ADMIN, "boss", "admin"):
            ok, calls = self.sync(role, uid=5)
            self.assertTrue(ok)
            chat_id, btn = calls[0]
            self.assertEqual(chat_id, 5)
            self.assertIsInstance(btn, MenuButtonWebApp)
            self.assertEqual(btn.web_app.url, "https://zz.example.com/dashboard?lang=uz")

    def test_label_and_url_follow_language(self):
        _ok, calls = self.sync(Role.BOSS, "ru")
        btn = calls[0][1]
        self.assertEqual(btn.text, get_texts("ru")["menu_btn_dashboard"])
        self.assertIn("lang=ru", btn.web_app.url)
        self.assertNotEqual(get_texts("ru")["menu_btn_dashboard"], get_texts("uz")["menu_btn_dashboard"])

    def test_everyone_else_gets_default(self):
        for role in (Role.STOREKEEPER, Role.MASTER, Role.WORKER, None, "nonsense"):
            ok, calls = self.sync(role)
            self.assertTrue(ok)
            self.assertIsInstance(calls[0][1], MenuButtonDefault, role)

    def test_inactive_user_loses_button(self):
        bot = FakeMenuBot()
        u = user(Role.BOSS)
        u.is_active = False
        run(webapp_menu.sync_menu_button(bot, u))
        self.assertIsInstance(bot.calls[0][1], MenuButtonDefault)

    def test_disabled_without_https_and_errors_are_swallowed(self):
        set_webapp_url("")
        self.assertEqual(self.sync(Role.BOSS)[1], [])

        class Boom:
            async def set_chat_menu_button(self, **kw):
                raise RuntimeError("blocked")
        set_webapp_url("https://zz.example.com/")
        self.assertFalse(run(webapp_menu.sync_user_menu_button(Boom(), 1, Role.BOSS, "uz")))

    def test_start_handler_syncs(self):
        from app.handlers import start

        class Msg:
            def __init__(self):
                self.out = []

            async def answer(self, text, reply_markup=None, **kw):
                self.out.append(text)
        bot, msg = FakeMenuBot(), Msg()
        repo = SimpleNamespace(list_pending=lambda: asyncio.sleep(0, result=[]))
        run(start.cmd_start(msg, T, user(Role.ADMIN, 9), repo, bot))
        self.assertIsInstance(bot.calls[0][1], MenuButtonWebApp)
        bot2 = FakeMenuBot()
        run(start.cmd_start(Msg(), T, user(Role.STOREKEEPER, 9), repo, bot2))
        self.assertIsInstance(bot2.calls[0][1], MenuButtonDefault)


class T1bNoReplyDashboardButton(unittest.TestCase):
    def test_reply_keyboard_has_no_dashboard_button(self):
        label = {v["btn_dashboard"] for v in TEXTS.values() if "btn_dashboard" in v}
        for role in Role:
            self.assertNotIn("btn_dashboard", all_menu_keys(role))
            for kb in (main_menu_kb(T, role), second_menu_kb(T, role)):
                texts = {b.text for row in kb.keyboard for b in row}
                self.assertFalse(texts & label, role)


# ======================= 3) ✂️ Admin: 4 funksiya olib tashlandi =======================
class T3AdminRemoval(unittest.TestCase):
    def test_keyboard_buttons(self):
        admin = set(all_menu_keys(Role.ADMIN))
        for gone in ("btn_check", "btn_shop_check", "btn_top_products", "btn_role_test", "btn_admin_back"):
            self.assertNotIn(gone, admin)
        boss = set(all_menu_keys(Role.BOSS))
        self.assertTrue({"btn_check", "btn_shop_check"} <= boss)          # Boss tahlili saqlanadi

    def test_permissions(self):
        self.assertFalse(hasattr(Permission, "VIEW_TOP_PRODUCTS"))
        self.assertFalse(has_permission(Role.ADMIN, Permission.VIEW_ANALYTICS))
        self.assertTrue(has_permission(Role.BOSS, Permission.VIEW_ANALYTICS))
        for role, perms in ROLE_PERMISSIONS.items():
            if role != Role.BOSS:
                self.assertNotIn(Permission.VIEW_ANALYTICS, perms)

    def test_modules_and_routes_gone(self):
        for mod in ("app.handlers.top_products", "app.services.top_products", "app.services.top_products_text",
                    "app.handlers.attendance_view"):
            with self.assertRaises(ImportError):
                importlib.import_module(mod)
        roles = importlib.import_module("app.handlers.roles")
        for name in ("pick_role", "open_role_test", "back_to_admin", "RealAdmin"):
            self.assertFalse(hasattr(roles, name), name)
        from app.keyboards import callbacks, inline
        self.assertFalse(hasattr(callbacks, "RoleCb") or hasattr(callbacks, "TopCb"))
        self.assertFalse(hasattr(inline, "role_pick_kb") or hasattr(inline, "top_periods_kb"))
        from app.storage.memory import UserStore
        self.assertFalse(hasattr(UserStore, "set_role_override"))
        for lang in TEXTS.values():
            for key in ("btn_role_test", "btn_admin_back", "btn_top_products", "role_pick"):
                self.assertNotIn(key, lang)

    def test_ai_tools_for_admin(self):
        agent = AA.AIAgent(api_key="", model="m", tz=TZ, client=object())
        admin = {t.name for t in agent.tools_for(Role.ADMIN)}
        boss = {t.name for t in agent.tools_for(Role.BOSS)}
        store = {t.name for t in agent.tools_for(Role.STOREKEEPER)}
        for gone in ("top_products", "attendance_summary", "shop_expenses", "other_expenses"):
            self.assertNotIn(gone, admin, gone)
        self.assertTrue({"attendance_summary", "shop_expenses", "other_expenses"} <= boss)
        self.assertIn("shop_expenses", store)                              # Sklad o'z ruxsati bilan
        self.assertNotIn("top_products", boss | store)
        # AI orqali ham chaqirib bo'lmaydi
        ctx = AA.Ctx(1, Role.ADMIN, "uz")
        res = run(agent.run_tool("attendance_summary", {}, ctx))
        self.assertEqual(res, {"error": "tool not allowed for this role"})

    def test_analysis_handlers_deny_admin(self):
        from app.handlers import analytics
        self.assertEqual(analytics.PERMISSIONS, {"att": Permission.VIEW_ANALYTICS, "shop": Permission.VIEW_ANALYTICS})


# ======================= 2) 🏪 / 💳 tugmali CRUD =======================
class Entry(SimpleNamespace):
    @property
    def kind(self):
        return "purchase" if self.purchase > 0 else "payment"

    @property
    def amount(self):
        return self.purchase if self.purchase > 0 else self.paid


class FakeDebts:
    """SupplierDebtService o'rnida (Sheets yo'q): jurnal + do'konlar; har amal keshni tozalaydi (haqiqiydek)."""

    def __init__(self):
        self.stores_ = ["Akfa Plust", "Mebel Market"]
        self.rows = [Entry(id=1, day="2026-12-01", store="Akfa Plust", description="Plita", purchase=2_000_000.0,
                           paid=0.0, who="Ali", closed_on=""),
                     Entry(id=2, day="2026-12-03", store="Akfa Plust", description="To'lov", purchase=0.0,
                           paid=500_000.0, who="Ali", closed_on=""),
                     Entry(id=3, day="2026-12-04", store="Mebel Market", description="Ruchka", purchase=300_000.0,
                           paid=0.0, who="Ali", closed_on="")]
        self.log = []

    def _debt(self, store):
        return sum(e.purchase - e.paid for e in self.rows if e.store == store)

    async def balance(self, store):
        return SimpleNamespace(store=store, debt=self._debt(store), cycle_paid=0, cycle_purchased=0, last_closed="")

    async def balances(self, include_closed=False):
        return [SimpleNamespace(store=s, debt=self._debt(s), cycle_paid=0, cycle_purchased=0, last_closed="")
                for s in self.stores_]

    async def find_store(self, name):
        exact = next((s for s in self.stores_ if s.casefold() == name.casefold()), None)
        return exact, ([] if exact else [s for s in self.stores_ if name.casefold()[:3] in s.casefold()])

    async def register_store(self, name):
        self.stores_.append(name)
        self.log.append(("add", name))
        cache_bus.invalidate_all()
        return name

    async def rename_store(self, old, new):
        self.stores_ = [new if s == old else s for s in self.stores_]
        for e in self.rows:
            if e.store == old:
                e.store = new
        self.log.append(("rename", old, new))
        cache_bus.invalidate_all()
        return {"sqlite": 2}

    async def delete_store(self, store):
        self.stores_.remove(store)
        n = len([e for e in self.rows if e.store == store])
        self.rows = [e for e in self.rows if e.store != store]
        self.log.append(("del_store", store))
        cache_bus.invalidate_all()
        return {"sqlite": n}

    async def entry(self, eid):
        return next((e for e in self.rows if e.id == eid), None)

    async def entries(self, store="", day=None, text="", kind="", limit=30):
        rows = [e for e in reversed(self.rows) if not store or e.store == store]
        return rows[:limit]

    async def edit_entry(self, eid, amount=None, description=None, day=None):
        e = await self.entry(eid)
        if amount is not None:
            if e.kind == "purchase":
                e.purchase = float(amount)
            else:
                e.paid = float(amount)
        if description is not None:
            e.description = description
        self.log.append(("edit", eid, amount, description))
        cache_bus.invalidate_all()
        return e

    async def tx_ids(self, ids):
        return {}

    async def delete_entry(self, eid):
        e = await self.entry(eid)
        self.rows = [x for x in self.rows if x.id != eid]
        self.log.append(("delete", eid))
        cache_bus.invalidate_all()
        return e

    async def pay(self, day, store, amount, who, note="To'lov"):
        self.rows.append(Entry(id=99, day=day.isoformat(), store=store, description=note, purchase=0.0,
                               paid=float(amount), who=who, closed_on=""))
        self.log.append(("pay", store, amount))
        cache_bus.invalidate_all()
        return await self.balance(store)


class Out:
    def __init__(self):
        self.msgs = []

    async def answer(self, text, reply_markup=None, **kw):
        self.msgs.append((text, reply_markup))
        return self

    async def edit_text(self, text, reply_markup=None, **kw):
        self.msgs.append((text, reply_markup))

    async def edit_reply_markup(self, reply_markup=None, **kw):
        pass


class CB(Out):
    def __init__(self):
        super().__init__()
        self.alerts = []
        self.message = self

    async def answer(self, text=None, reply_markup=None, show_alert=False, **kw):    # callback.answer() va message.answer()
        if reply_markup is not None or (text and not show_alert and len(str(text)) > 12):
            self.msgs.append((text, reply_markup))
        elif text:
            self.alerts.append(text)


class Msg(Out):
    def __init__(self, text):
        super().__init__()
        self.text = text


def fsm():
    return FSMContext(MemoryStorage(), StorageKey(bot_id=1, chat_id=1, user_id=1))


def buttons(markup):
    return [b for row in markup.inline_keyboard for b in row] if markup else []


def last_markup(out):
    return next(m for _t, m in reversed(out.msgs) if m is not None)


def find_btn(markup, needle):
    return next(b for b in buttons(markup) if needle in b.text)


class T2ButtonCrud(unittest.TestCase):
    def setUp(self):
        DRAFTS._items.clear()
        self.debts = FakeDebts()
        self.boss = user(Role.BOSS, 21)
        self.state = fsm()
        self.cleared = 0

        def bump():
            self.cleared += 1
        cache_bus._listeners.clear()
        cache_bus.register(bump)

    def cb(self, fn, **data):
        import inspect
        out = CB()
        kw = dict(debts=self.debts)
        if "callback_data" in inspect.signature(fn).parameters:
            kw["callback_data"] = DmCb(**data)
        run(fn(out, t=T, user=self.boss, state=self.state, **kw))
        return out

    def confirm(self, draft_id, who=None):
        out = CB()
        run(ai_confirm.on_draft(out, AiCb(a="ok", d=draft_id), T, who or self.boss, settings=SETTINGS, debts=self.debts))
        return out

    def draft(self):
        return next(iter(DRAFTS._items.values()))

    # ---- ruxsat ----
    def test_only_boss_and_admin_see_entry_points(self):
        self.assertEqual(len(dm.entry_points(T, user(Role.BOSS))), 2)
        self.assertEqual(len(dm.entry_points(T, user(Role.ADMIN))), 2)
        for role in (Role.STOREKEEPER, Role.MASTER, Role.WORKER):
            self.assertEqual(dm.entry_points(T, user(role)), [])

    def test_denied_for_storekeeper(self):
        out = CB()
        run(dm.stores_menu(out, T, user(Role.STOREKEEPER), self.state, debts=self.debts))
        self.assertIn(T["no_permission"], [m[0] for m in out.msgs] + out.alerts)
        self.assertEqual(DRAFTS._items, {})

    # ---- 🏪 do'konlar ----
    def test_store_list_shows_balances(self):
        out = CB()
        run(dm.stores_menu(out, T, self.boss, self.state, debts=self.debts))
        text, markup = out.msgs[-1]
        self.assertIn("1,500,000 uzs", text)                       # Akfa: 2,000,000 - 500,000
        self.assertIn("300,000 uzs", text)
        labels = [b.text for b in buttons(markup)]
        self.assertEqual(labels, [T["dg_btn_add"], T["dg_btn_rename"], T["dg_btn_delete"]])

    def test_add_store(self):
        self.cb(dm.store_add_ask, a="sa")
        msg = Msg("Yangi Do'kon")
        run(dm.store_add_name(msg, T, self.boss, self.state, debts=self.debts))
        d = self.draft()
        self.assertEqual((d.kind, d.payload, d.source), ("store_add", {"name": "Yangi Do'kon"}, "menu"))
        self.confirm(d.id)
        self.assertIn("Yangi Do'kon", self.debts.stores_)
        self.assertGreaterEqual(self.cleared, 1)                   # kesh tozalandi

    def test_add_store_rejects_duplicates_and_short(self):
        self.cb(dm.store_add_ask, a="sa")
        for text in ("x", "akfa plust"):
            msg = Msg(text)
            run(dm.store_add_name(msg, T, self.boss, self.state, debts=self.debts))
            self.assertEqual(DRAFTS._items, {})
            self.assertTrue(msg.msgs)

    def test_rename_store(self):
        self.cb(dm.store_rename_ask, a="sri", i=0)
        run(dm.store_rename_name(Msg("Akfa Group"), T, self.boss, self.state, debts=self.debts))
        d = self.draft()
        self.assertEqual((d.kind, d.payload), ("store_rename", {"old": "Akfa Plust", "new": "Akfa Group"}))
        self.confirm(d.id)
        self.assertEqual(self.debts.stores_[0], "Akfa Group")
        self.assertTrue(all(e.store != "Akfa Plust" for e in self.debts.rows))

    def test_delete_store_warns_when_debt_active_and_deletes_on_confirm(self):
        out = CB()
        run(dm.store_delete_card(out, DmCb(a="sdi", i=0), T, self.boss, debts=self.debts))
        text = out.msgs[-1][0]
        self.assertIn("1,500,000 uzs", text)                       # ⚠️ aktiv qarz ogohlantirishi
        self.assertIn("Akfa Plust", text)
        d = self.draft()
        self.assertEqual(d.kind, "store_del")
        self.assertEqual(self.debts.stores_, ["Akfa Plust", "Mebel Market"])    # tasdiqlashgacha o'chmagan
        self.confirm(d.id)
        self.assertEqual(self.debts.stores_, ["Mebel Market"])
        self.assertEqual([e.id for e in self.debts.rows], [3])

    # ---- 💳 qarz yozuvlari ----
    def test_list_pagination_and_entry_card_has_four_actions(self):
        for i in range(10, 22):
            self.debts.rows.append(Entry(id=i, day="2026-12-05", store="Akfa Plust", description=f"x{i}",
                                         purchase=1000.0 * i, paid=0.0, who="", closed_on=""))
        out = CB()
        run(dm.entries_list(out, DmCb(a="el", i=0), T, self.boss, debts=self.debts))
        text, markup = out.msgs[-1]
        rows = [b for b in buttons(markup) if b.callback_data.startswith("dg:ec")]
        self.assertEqual(len(rows), dm.PAGE)
        self.assertIn("1/2", text)
        self.assertIn("Akfa Plust", rows[0].text)
        self.assertIn("uzs", rows[0].text)
        out2 = CB()
        run(dm.entries_list(out2, DmCb(a="el", i=0, p=1), T, self.boss, debts=self.debts))
        self.assertIn("2/2", out2.msgs[-1][0])
        card = CB()
        run(dm.entry_card(card, DmCb(a="ec", e=1, i=0, p=0), T, self.boss, self.state, debts=self.debts))
        labels = [b.text for b in buttons(card.msgs[-1][1])]
        for key in ("dg_btn_amount", "dg_btn_note", "dg_btn_settle", "dg_btn_del"):
            self.assertIn(T[key], labels)

    def test_edit_amount_with_000_confirmation(self):
        self.cb(dm.amount_ask, a="ea", e=1)
        msg = Msg("600")                                            # qisqa son -> «000 qo'shilsinmi?»
        run(dm.amount_take(msg, T, self.boss, self.state, debts=self.debts))
        self.assertEqual(DRAFTS._items, {})
        ask_text, ask_kb = msg.msgs[-1]
        self.assertIn("000", ask_text)
        self.assertIn("600,000 uzs", buttons(ask_kb)[0].text)
        out = Out()                                                 # ✅ «8 000» tanlandi (MoneyCb davomi)
        run(dm._resume_amount(out, T, self.state, 600_000, user=self.boss, debts=self.debts, extra={"eid": 1}))
        d = self.draft()
        self.assertEqual((d.kind, d.payload["amount"], d.payload["id"]), ("debt_edit", 600_000.0, 1))
        self.assertIn("600,000 uzs", out.msgs[-1][0])
        self.confirm(d.id)
        self.assertEqual(self.debts.rows[0].purchase, 600_000.0)
        self.assertEqual(self.debts._debt("Akfa Plust"), 100_000.0)

    def test_edit_amount_full_number_and_negative_guard(self):
        self.cb(dm.amount_ask, a="ea", e=1)
        run(dm.amount_take(Msg("1 800 000"), T, self.boss, self.state, debts=self.debts))
        self.assertEqual(self.draft().payload["amount"], 1_800_000.0)
        DRAFTS._items.clear()
        self.cb(dm.amount_ask, a="ea", e=1)
        msg = Msg("100 000")                                        # qarz -400,000 ga tushadi -> rad
        run(dm.amount_take(msg, T, self.boss, self.state, debts=self.debts))
        self.assertEqual(DRAFTS._items, {})
        self.assertIn("uzs", msg.msgs[-1][0])

    def test_edit_note(self):
        self.cb(dm.note_ask, a="en", e=1)
        run(dm.note_take(Msg("Plita 18mm"), T, self.boss, self.state, debts=self.debts))
        d = self.draft()
        self.assertEqual((d.payload["description"], d.payload["amount"]), ("Plita 18mm", None))
        self.confirm(d.id)
        self.assertEqual(self.debts.rows[0].description, "Plita 18mm")
        self.assertEqual(self.debts._debt("Akfa Plust"), 1_500_000.0)       # summa o'zgarmadi

    def test_settle_full_and_partial(self):
        out = CB()
        run(dm.settle_choose(out, DmCb(a="ep", e=1), T, self.boss, self.state, debts=self.debts))
        self.assertIn("1,500,000 uzs", buttons(out.msgs[-1][1])[0].text)
        full = CB()
        run(dm.settle_full(full, DmCb(a="epf", e=1), T, self.boss, debts=self.debts, settings=SETTINGS))
        d = self.draft()
        self.assertEqual((d.kind, d.payload["amount"]), ("debt_pay", 1_500_000.0))
        self.confirm(d.id)
        self.assertEqual(self.debts._debt("Akfa Plust"), 0.0)
        # qisman
        DRAFTS._items.clear()
        self.debts.rows = [r for r in self.debts.rows if r.id != 99]
        self.debts.rows[0].purchase = 2_000_000.0
        self.cb(dm.settle_partial_ask, a="epp", e=1)
        msg = Msg("500")                                            # «000?» so'rovi
        run(dm.settle_partial_take(msg, T, self.boss, self.state, debts=self.debts, settings=SETTINGS))
        self.assertEqual(DRAFTS._items, {})
        out2 = Out()
        run(dm._resume_pay(out2, T, self.state, 500_000, user=self.boss, debts=self.debts, settings=SETTINGS))
        d2 = self.draft()
        self.assertEqual(d2.payload["amount"], 500_000.0)
        self.confirm(d2.id)
        self.assertEqual(self.debts.log[-1][:2], ("pay", "Akfa Plust"))

    def test_partial_payment_over_debt_rejected(self):
        self.cb(dm.settle_partial_ask, a="epp", e=3)
        msg = Msg("5 000 000")
        run(dm.settle_partial_take(msg, T, self.boss, self.state, debts=self.debts, settings=SETTINGS))
        self.assertEqual(DRAFTS._items, {})
        self.assertIn("300,000 uzs", msg.msgs[-1][0])

    def test_delete_entry_cascade_and_cache(self):
        out = CB()
        run(dm.entry_delete(out, DmCb(a="ed", e=1), T, self.boss, debts=self.debts))
        d = self.draft()
        self.assertEqual(d.kind, "debt_del")
        self.assertIn("2,000,000 uzs", out.msgs[-1][0])
        before = self.cleared
        self.confirm(d.id)
        self.assertEqual([e.id for e in self.debts.rows], [2, 3])
        self.assertEqual(self.debts.log[-1], ("delete", 1))
        self.assertGreater(self.cleared, before)                    # dashboard / sheets keshi tozalandi

    def test_cascade_uses_food_ledger_when_tx_linked(self):
        """tx_id bog'langan oziq-ovqat xaridi: FoodLedger orqali (Магазин + Долги + Баланс + SQLite) o'chadi."""
        calls = []

        async def tx_ids(ids):
            return {1: "TX1"}
        self.debts.tx_ids = tx_ids

        class Ledger:
            async def tx(self, tx):
                return {"amount": 1}

            async def delete(self, tx, who=None, notify=True):
                calls.append(tx)
        from app.services.cascade import delete_debt_entry
        run(delete_debt_entry(self.debts, Ledger(), 1))
        self.assertEqual(calls, ["TX1"])

    def test_foreign_or_stale_entry(self):
        out = CB()
        run(dm.entry_delete(out, DmCb(a="ed", e=777), T, self.boss, debts=self.debts))
        self.assertEqual(out.alerts, [T["ai_fail_debt_moved"]])
        self.assertEqual(DRAFTS._items, {})

    def test_works_without_ai_agent(self):
        """Hech qayerda ai_agent / Gemini kerak emas: modul AIAgent import qilmaydi."""
        src = Path(dm.__file__).read_text(encoding="utf-8")
        self.assertNotIn("ai_agent", src)
        self.assertNotIn("genai", src)

    def test_menu_has_entry_buttons(self):
        from app.handlers import menus
        out = Out()
        run(menus.debts_menu(out, T, self.boss, debts=self.debts))
        labels = [b.text for b in buttons(out.msgs[-1][1])]
        self.assertIn(T["dg_btn_stores"], labels)
        self.assertIn(T["dg_btn_debts"], labels)
        out2 = Out()
        self.debts.stores_.clear()
        run(menus.debts_menu(out2, T, self.boss, debts=self.debts))
        self.assertIn(T["dg_btn_stores"], [b.text for b in buttons(out2.msgs[-1][1])])   # bo'sh — birinchi do'kon


class T4Texts(unittest.TestCase):
    def test_all_languages_have_new_keys(self):
        keys = [k for k in TEXTS["uz"] if k.startswith("dg_")] + ["menu_btn_dashboard"]
        self.assertGreater(len(keys), 30)
        for lang in TEXTS:
            for k in keys:
                self.assertIn(k, TEXTS[lang], (lang, k))


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0], "-v"] if "-v" in sys.argv else [sys.argv[0]])
