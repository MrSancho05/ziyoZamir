"""v38 Parts 2 + 3: «Баланс магазинов» lists only stores with real activity, and every active store (and
«📊 Barcha do'konlar») gets the 🥗 Oziq-ovqat-style period report (Kunlik / Haftalik / Oylik / Mavsumiy /
Yillik + offset) in the bot, the dashboard API and the AI agent.

Non-regression shield: dates stay DATE «dd.MM.yyyy» (Мобах E = 16.12.2026), money stays NUMBER «#,##0" uzs"»,
the 6 canonical stores stay in the registry / pickers / resolver, active rows (Мобах, Озиқ-овқат) are never touched.

Run: python tests/test_active_stores_only_and_reports.py .   (or pytest)"""
import asyncio
import json
import logging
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
from aiohttp.test_utils import TestClient, TestServer  # noqa: E402

import test_debt_sheets_sync as base  # noqa: E402
import test_store_registry_dates_and_reports as v36  # noqa: E402
import test_zero_corruption_all_sheets as zc  # noqa: E402
from app.handlers import debt_manage, menus  # noqa: E402
from app.locales.texts import get_texts  # noqa: E402
from app.services import store_period_report as SPR  # noqa: E402
from app.services import supplier_debts as SD  # noqa: E402
from app.services import web_server as WS  # noqa: E402
from app.services.resolve import FOOD_STORE  # noqa: E402
from app.services.store_resolver import CANONICAL_STORES, resolve_store_name, store_key  # noqa: E402
from app.utils.periods import WINTER  # noqa: E402

logging.disable(logging.CRITICAL)
TZ = zc.TZ
T = get_texts("uz")
run = base.run
TODAY = date(2026, 12, 17)                  # Thursday
YMD = 20261217
WHO = "Admin Ali"


def names_in_summary(book):
    return [r[0] for _i, r in zc.summary_rows(book)]


def row_of(book, store):
    for i, r in zc.summary_rows(book):
        if store_key(r[0]) == store_key(store):
            return i
    return None


def append_idle(book, store):
    """A leftover 0 uzs | 0 uzs | 0 uzs row (what the old seeding created for every canonical store)."""
    s = zc.tab(book, SD.SUMMARY_TAB)
    r = max([i for i, row in enumerate(s.grid) if row and str(row[0]).strip()] + [0]) + 1
    for c, v in enumerate([store, 0, 0, 0, "", "Закрыт", ""]):
        s.put(r, c, v, True)
    return r


def seed_activity(debts):
    """Мобах 2,000,000 on 16.12.2026 (+ history), Корасарой, 🥗 Озиқ-овқат."""
    run(debts.purchase(date(2026, 11, 20), "Мобах", "DSP noyabr", 300_000, WHO))
    run(debts.purchase(date(2026, 12, 10), "Мобах", "kromka", 500_000, WHO))
    run(debts.pay(date(2026, 12, 12), "Мобах", 400_000, WHO))
    run(debts.purchase(date(2026, 12, 16), "Мобах", "DSP", 2_000_000, WHO))
    run(debts.purchase(date(2026, 12, 16), "Корасарой", "profil", 800_000, WHO))
    run(debts.purchase(date(2026, 3, 5), FOOD_STORE, "non", 120_000, WHO))


# ============================== Part 2: active stores only ==============================
class ActiveOnly(unittest.TestCase):
    def test_seeding_never_creates_zero_rows(self):
        book = zc.Book()
        with tempfile.TemporaryDirectory() as tmp:
            _client, debts = zc.make_debts(tmp, book)
            self.assertEqual([n for n in names_in_summary(book) if store_key(n) != store_key(FOOD_STORE)], [])
            reg = {store_key(x) for x in run(debts.stores())}
            for c in CANONICAL_STORES:
                self.assertIn(store_key(c), reg, c)
                self.assertEqual(resolve_store_name(c).canonical, c)
            self.assertEqual(run(debts.active_balances()), [])
            idle = {store_key(b.store) for b in run(debts.balances(include_closed=True, include_idle=True))}
            for c in CANONICAL_STORES:
                self.assertIn(store_key(c), idle, c)

    def test_startup_cleanup_deletes_zero_rows_keeps_active(self):
        book = zc.Book()
        with tempfile.TemporaryDirectory() as tmp:
            client, debts = zc.make_debts(tmp, book)
            seed_activity(debts)
            # production leftovers: every canonical store with 0 / 0 / 0
            for c in CANONICAL_STORES:
                if row_of(book, c) is None:
                    append_idle(book, c)
            before = names_in_summary(book)
            for c in ("Рустам докон", "Алкан Гроуп", "Фурнимакс", "Фарход кромка"):
                self.assertIn(c, before)
            # 🔁 startup
            res = run(debts.seed_canonical_stores())
            run(zc.repair_all_sheets_data_integrity(client))
            self.assertGreaterEqual(res["pruned"], 4)
            after = sorted(map(store_key, names_in_summary(book)))
            self.assertEqual(after, sorted(map(store_key, ["Мобах", "Корасарой", FOOD_STORE])))
            # ✅ Мобах: 2,000,000 on 16.12.2026 untouched, DATE / NUMBER formats intact
            s, i = SD.SUMMARY_TAB, row_of(book, "Мобах")
            self.assertEqual(zc.shown(book, s, i, 4), "16.12.2026")
            self.assertEqual(zc.fmt(book, s, i, 4), zc.DATE_F)
            self.assertEqual(zc.fmt(book, s, i, 6), zc.DATE_F)
            for c in (1, 2, 3):
                self.assertEqual(zc.fmt(book, s, i, c), zc.MONEY_F)
            self.assertEqual(zc.shown(book, s, i, 3), "2,400,000 uzs")
            zc.assert_sheet_integrity(self, book, debts)
            # canonical stores: still in the registry, pickers and resolver
            reg = {store_key(x) for x in run(debts.stores())}
            picks = {store_key(x) for x in run(debts.ordered_stores())}
            for c in CANONICAL_STORES:
                self.assertIn(store_key(c), reg, c)
                self.assertIn(store_key(c), picks, c)
            manage = {store_key(getattr(x, "store", x)) for x in run(debt_manage._stores(debts))}
            for c in CANONICAL_STORES:
                self.assertIn(store_key(c), manage, c)
            # second start is a no-op
            self.assertEqual(run(debts.seed_canonical_stores())["pruned"], 0)

    def test_food_row_is_pinned_even_at_zero(self):
        book = zc.Book()
        with tempfile.TemporaryDirectory() as tmp:
            _client, debts = zc.make_debts(tmp, book)
            if row_of(book, FOOD_STORE) is None:
                append_idle(book, FOOD_STORE)
            append_idle(book, "Фурнимакс")
            run(debts.seed_canonical_stores())
            self.assertIsNotNone(row_of(book, FOOD_STORE))
            self.assertIsNone(row_of(book, "Фурнимакс"))

    def test_manual_amount_rows_are_never_deleted(self):
        book = zc.Book()
        with tempfile.TemporaryDirectory() as tmp:
            _client, debts = zc.make_debts(tmp, book)
            r = append_idle(book, "Qo'lda Kiritilgan")
            zc.tab(book, SD.SUMMARY_TAB).put(r, 1, 150000, True)
            run(debts.prune_idle_summary_rows())
            self.assertIsNotNone(row_of(book, "Qo'lda Kiritilgan"))

    def test_first_debt_adds_row_and_full_payment_keeps_closed_row(self):
        book = zc.Book()
        with tempfile.TemporaryDirectory() as tmp:
            _client, debts = zc.make_debts(tmp, book)
            self.assertIsNone(row_of(book, "Корасарой"))
            run(debts.purchase(date(2026, 12, 16), "Qorasaroy", "profil", 800_000, WHO))
            s, i = SD.SUMMARY_TAB, row_of(book, "Корасарой")
            self.assertIsNotNone(i, names_in_summary(book))
            for c in (1, 2, 3):
                self.assertEqual(zc.fmt(book, s, i, c), zc.MONEY_F)
            self.assertEqual(zc.fmt(book, s, i, 4), zc.DATE_F)
            self.assertEqual(zc.fmt(book, s, i, 6), zc.DATE_F)
            self.assertEqual(zc.shown(book, s, i, 1), "800,000 uzs")
            self.assertEqual(zc.shown(book, s, i, 4), "16.12.2026")
            zc.assert_sheet_integrity(self, book, debts)
            # 💳 paid off -> «Закрыт» row stays (a real, settled store)
            run(debts.pay(date(2026, 12, 17), "Корасарой", 800_000, WHO))
            run(debts.seed_canonical_stores())                         # a restart must not prune it either
            i = row_of(book, "Корасарой")
            self.assertIsNotNone(i)
            self.assertEqual(zc.value(book, s, i, 5), "Оплачено")
            self.assertEqual(zc.shown(book, s, i, 6), "17.12.2026")
            self.assertEqual(zc.fmt(book, s, i, 6), zc.DATE_F)
            self.assertIn("Корасарой", [b.store for b in run(debts.active_balances())])
            zc.assert_sheet_integrity(self, book, debts)

    def test_deleting_only_entry_prunes_the_row(self):
        book = zc.Book()
        with tempfile.TemporaryDirectory() as tmp:
            _client, debts = zc.make_debts(tmp, book)
            run(debts.purchase(date(2026, 12, 16), "Мобах", "DSP", 2_000_000, WHO))
            run(debts.purchase(date(2026, 12, 15), "Фурнимакс", "xato", 90_000, WHO))
            self.assertIsNotNone(row_of(book, "Фурнимакс"))
            eid = run(debts.entries("Фурнимакс"))[0].id
            run(debts.delete_entry(eid))
            run(debts.sync_summary("Фурнимакс"))
            self.assertIsNone(row_of(book, "Фурнимакс"), names_in_summary(book))
            self.assertIn(store_key("Фурнимакс"), {store_key(x) for x in run(debts.ordered_stores())})
            self.assertEqual(zc.shown(book, SD.SUMMARY_TAB, row_of(book, "Мобах"), 4), "16.12.2026")
            zc.assert_sheet_integrity(self, book, debts)

    def test_bot_and_dashboard_lists_skip_idle_stores(self):
        book = zc.Book()
        with tempfile.TemporaryDirectory() as tmp:
            _client, debts = zc.make_debts(tmp, book)
            seed_activity(debts)
            # 🔘 bot «💳 Do'konlar qarzi»
            msg = base.Msg()
            run(menus.debts_menu(msg, T, zc.admin(), debts=debts))
            texts = " ".join(b.text for row in msg.answers[-1].kb.inline_keyboard for b in row)
            for idle in ("Рустам докон", "Алкан Гроуп", "Фурнимакс", "Фарход кромка"):
                self.assertNotIn(idle, texts)
            self.assertIn("Мобах", texts)
            self.assertIn(T["btn_all_period"], texts)
            # 📊 dashboard: cards = active only, store chips (pickers) = all canonical stores
            svc = WS.EntryService(debts=debts, settings=zc.settings())
            opts = run(svc.options("uz", WS.capabilities(zc.admin())))
            for c in CANONICAL_STORES:
                self.assertIn(store_key(c), {store_key(x) for x in opts["store_chips"]}, c)
            cards = {store_key(b.store) for b in run(debts.balances(include_closed=True))}
            self.assertEqual(cards, {store_key(x) for x in ("Мобах", "Корасарой", FOOD_STORE)})


# ============================== Part 3: per-store period reports ==============================
class Reports(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.book = zc.Book()
        _client, cls.debts = zc.make_debts(cls.tmp.name, cls.book)
        seed_activity(cls.debts)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def rep(self, store, tf, offset=0, season=WINTER):
        return run(SPR.period_report(self.debts, store, tf, TODAY, season, offset, "uz"))[1]

    # ---- the single source ----
    def test_service_all_timeframes(self):
        m = self.rep("Мобах", "m")
        self.assertEqual((m["purchased"], m["paid"], m["operations"]), (2_500_000, 400_000, 3))
        self.assertEqual((m["start"], m["end"]), ("01.12.2026", "17.12.2026"))
        # like-for-like comparison (Oziq-ovqat rule): 01.11 – 17.11, the 20.11 purchase is outside it
        self.assertEqual((m["prev_start"], m["prev_end"], m["prev_purchased"]), ("01.11.2026", "17.11.2026", 0))
        self.assertEqual(m["debt_at_end"], 2_400_000)
        prev = self.rep("Мобах", "m", -1)
        self.assertEqual((prev["purchased"], prev["operations"]), (300_000, 1))
        y = self.rep("Мобах", "y")
        self.assertEqual((y["purchased"], y["paid"]), (2_800_000, 400_000))
        s = self.rep("Мобах", "s", season=WINTER)
        self.assertEqual(s["purchased"], 2_500_000)
        w = self.rep("Мобах", "w")
        self.assertEqual(w["purchased"], 2_000_000)                  # 14.12 – 20.12
        d = self.rep("Мобах", "d")
        self.assertEqual(d["operations"], 0)                         # nothing on 17.12
        d1 = self.rep("Мобах", "d", -1)
        self.assertEqual((d1["purchased"], d1["start"]), (2_000_000, "16.12.2026"))
        # every row is dd.MM.yyyy
        for it in self.rep("Мобах", "y")["items"]:
            self.assertRegex(it["date"], r"^\d{2}\.\d{2}\.\d{4}$")

    def test_all_stores_scope_lists_active_only(self):
        a = self.rep(None, "m")
        self.assertEqual(a["scope"], "all")
        self.assertEqual(a["purchased"], 3_300_000)
        stores = {x["store"]: x for x in a["stores"]}
        # 🥗 no December operations, but still owes 120,000 -> listed with its debt; idle stores never
        self.assertEqual(set(stores), {"Мобах", "Корасарой", FOOD_STORE})
        self.assertEqual((stores[FOOD_STORE]["operations"], stores[FOOD_STORE]["debt_at_end"]), (0, 120_000))
        self.assertEqual(stores["Корасарой"]["purchased"], 800_000)
        y = self.rep(None, "y")
        self.assertIn(FOOD_STORE, {x["store"] for x in y["stores"]})
        for idle in ("Рустам докон", "Алкан Гроуп", "Фурнимакс", "Фарход кромка"):
            self.assertNotIn(idle, {x["store"] for x in y["stores"]})

    def test_tf_words_and_store_aliases(self):
        self.assertEqual([SPR.norm_tf(x) for x in ("kunlik", "haftalik", "oylik", "mavsumiy", "yillik", "год")],
                         ["d", "w", "m", "s", "y", "y"])
        self.assertIsNone(run(SPR.resolve_store(self.debts, "barcha")))
        self.assertEqual(run(SPR.resolve_store(self.debts, "Mobaks")), "Мобах")

    # ---- 🔘 bot ----
    def _press(self, **kw):
        cb = base.Cb()
        data = menus.SpCb(**kw)
        run(menus.store_period(cb, data, T, zc.admin(), debts=self.debts, settings=zc.settings()))
        return cb

    def _idx(self, store):
        return [b.store for b in run(self.debts.active_balances())].index(store)

    def test_bot_period_menu_result_toggle_and_navigation(self):
        i = self._idx("Мобах")
        menu = self._press(s=i, a="m").message.answers[-1]
        labels = [b.text for row in menu.kb.inline_keyboard for b in row]
        for k in ("an_tf_daily", "an_tf_weekly", "an_tf_monthly", "an_tf_seasonal", "an_tf_yearly"):
            self.assertIn(T[k], labels)
        self.assertIn("Мобах", menu.text)
        # Oylik -> a NEW message with the brief report
        res = self._press(s=i, a="tf", tf="m", y=YMD).message.answers[-1]
        self.assertIn("2,500,000 uzs", res.text)
        self.assertIn("400,000 uzs", res.text)
        kb = [b for row in res.kb.inline_keyboard for b in row]
        self.assertIn(T["an_detail"], [b.text for b in kb])
        self.assertIn(T["spr_prev"], [b.text for b in kb])
        self.assertNotIn(T["spr_next"], [b.text for b in kb])         # current period: no «Keyingi»
        # Batafsil -> item lines (dd.MM.yyyy)
        det = self._press(s=i, a="tog", tf="m", md="d", y=YMD).message.answers[-1]
        self.assertIn("16.12.2026", det.text)
        self.assertIn("2,000,000 uzs", det.text)
        self.assertIn(T["an_brief"], [b.text for row in det.kb.inline_keyboard for b in row])
        # ◀️ Oldingi -> November
        nov = self._press(s=i, a="nav", tf="m", o=-1, y=YMD).message.answers[-1]
        self.assertIn("300,000 uzs", nov.text)
        self.assertIn(T["spr_next"], [b.text for row in nov.kb.inline_keyboard for b in row])
        # Mavsumiy -> season picker, then Qish
        sp = self._press(s=i, a="tf", tf="s", y=YMD).message.answers[-1]
        self.assertEqual(sp.text, T["an_season_prompt"])
        win = self._press(s=i, a="go", tf="s", se=WINTER, y=YMD).message.answers[-1]
        self.assertIn("2,500,000 uzs", win.text)
        # Kunlik (17.12 is empty) -> graceful empty text, still navigable
        day = self._press(s=i, a="tf", tf="d", y=YMD).message.answers[-1]
        self.assertNotIn("2,000,000 uzs", day.text)
        self.assertIn(T["spr_prev"], [b.text for row in day.kb.inline_keyboard for b in row])
        # Haftalik / Yillik
        self.assertIn("2,000,000 uzs", self._press(s=i, a="tf", tf="w", y=YMD).message.answers[-1].text)
        self.assertIn("2,800,000 uzs", self._press(s=i, a="tf", tf="y", y=YMD).message.answers[-1].text)

    def test_bot_all_stores(self):
        res = self._press(s=-1, a="tf", tf="m", y=YMD).message.answers[-1]
        self.assertIn("3,300,000 uzs", res.text)
        self.assertIn("Корасарой", res.text)
        self.assertNotIn("Фурнимакс", res.text)

    def test_bot_store_report_has_period_button(self):
        cb = base.Cb()
        run(menus.store_report(cb, menus.MnCb(a="st", i=self._idx("Мобах")), T, zc.admin(), debts=self.debts))
        labels = [b.text for row in cb.message.answers[-1].kb.inline_keyboard for b in row]
        self.assertIn(T["btn_store_period"], labels)

    def test_bot_permission(self):
        from app.core.permissions import Role
        cb = base.Cb()
        run(menus.store_period(cb, menus.SpCb(s=-1, a="m"), T, base.admin(role=Role.WORKER), debts=self.debts))
        self.assertEqual(cb.alerts, [T["no_permission"]])
        self.assertEqual(cb.message.answers, [])

    # ---- 📊 dashboard API ----
    def _api(self, query, user=None):
        user = user or zc.admin()

        async def authorize(request):
            request["user"] = user
            return None
        svc = SimpleNamespace(debts=self.debts, today=lambda: TODAY)
        app = WS.create_app(svc, authorize)

        async def go():
            client = TestClient(TestServer(app))
            await client.start_server()
            try:
                r = await client.get("/api/store_report?" + query)
                return r.status, json.loads(await r.read()), r.headers.get("Cache-Control", "")
            finally:
                await client.close()
        return run(go())

    def test_dashboard_api(self):
        st, d, cache = self._api("store=Mobaks&tf=m&lang=uz")
        self.assertEqual(st, 200, d)
        self.assertIn("no-store", cache)
        self.assertEqual((d["store"], d["purchased"], d["paid"], d["operations"]), ("Мобах", 2_500_000, 400_000, 3))
        self.assertEqual(sorted(d["active_stores"]), sorted(["Мобах", "Корасарой", FOOD_STORE]))
        self.assertIn("2,500,000 uzs", d["text"])
        st, d, _ = self._api("store=Мобах&tf=m&offset=-1")
        self.assertEqual(d["purchased"], 300_000)
        st, d, _ = self._api("store=all&tf=y")
        self.assertEqual((d["scope"], d["purchased"]), ("all", 3_720_000))
        st, d, _ = self._api("store=Мобах&tf=s&season=0")
        self.assertEqual(d["purchased"], 2_500_000)
        st, d, _ = self._api("store=Мобах&tf=w")
        self.assertEqual(d["purchased"], 2_000_000)
        st, d, _ = self._api("store=Мобах&tf=d&offset=-1")
        self.assertEqual((d["purchased"], d["start"]), (2_000_000, "16.12.2026"))
        st, d, _ = self._api("store=Мобах&tf=m&offset=5")              # future offsets are clamped to 0
        self.assertEqual(d["purchased"], 2_500_000)
        st, d, _ = self._api("store=Мобах&tf=m&offset=x")
        self.assertEqual(st, 400)

    def test_dashboard_api_forbidden_without_debt_permission(self):
        from app.core.permissions import Role
        st, d, _ = self._api("store=all&tf=m", user=base.admin(role=Role.MASTER))
        self.assertEqual(st, 403)

    # ---- 🤖 AI agent ----
    def _ai(self, args):
        a = v36.agent(self.debts)
        a.today = lambda: TODAY
        return run(a.run_tool("get_supplier_debts", args, v36.ctx(zc.admin())))

    def test_ai_any_timeframe(self):
        r = self._ai({"store": "Mobaks", "period": "oylik"})
        self.assertEqual((r["report"], r["store"], r["purchased"], r["paid"]), ("store_period", "Мобах", 2_500_000, 400_000))
        self.assertEqual(r["previous_period"]["end"], "17.11.2026")
        self.assertEqual(r["debt_at_period_end"], 2_400_000)
        self.assertEqual(self._ai({"store": "Мобах", "period": "m", "offset": -1})["purchased"], 300_000)
        self.assertEqual(self._ai({"store": "Мобах", "period": "y"})["purchased"], 2_800_000)
        self.assertEqual(self._ai({"store": "Мобах", "period": "s", "season": 0})["purchased"], 2_500_000)
        self.assertEqual(self._ai({"store": "Мобах", "period": "w"})["purchased"], 2_000_000)
        self.assertEqual(self._ai({"store": "Мобах", "period": "d", "offset": -1})["purchased"], 2_000_000)
        allm = self._ai({"store": "all", "period": "m"})
        self.assertEqual((allm["report"], allm["purchased"]), ("all_stores_period", 3_300_000))
        self.assertEqual({x["store"] for x in allm["stores"]}, {"Мобах", "Корасарой", FOOD_STORE})
        # without period: the classic balance report still works
        bal = self._ai({"store": "Мобах"})
        self.assertEqual(bal["report"], "store")
        self.assertEqual(bal["remaining_debt"], 2_400_000)

    def test_ai_short_rule(self):
        from app.services import ai_agent as AA
        hit = None
        for rx, fn in AA._SHORT_RULES:
            m = rx.match(AA._norm_short("Barcha do'konlar oylik hisobot"))
            if m:
                hit = fn(m)
                break
        self.assertEqual(hit, ("get_supplier_debts", {"store": "all", "period": "m"}))


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]], verbosity=2)
