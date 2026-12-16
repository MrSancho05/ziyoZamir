"""v29: adaptiv Dashboard — rolga qarab qisqartirish, ➕ tezkor kiritish (ai_confirm.execute bilan bir xil yo'l),
💵 «000» qoidasi, 📊 hisobot marshrutlari va dashboard.html tuzilmasi (5 bo'lim, pull-to-refresh, BackButton).
unittest; `python tests/test_v29_dashboard.py <repo>`."""
import asyncio
import re
import sys
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

REPO = sys.argv[1] if len(sys.argv) > 1 and __import__("os").path.isdir(sys.argv[1] + "/app") else "."
sys.path.insert(0, REPO)
import app.handlers  # noqa: E402,F401
from aiohttp.test_utils import TestClient, TestServer  # noqa: E402

from app.core.permissions import Role  # noqa: E402
from app.handlers import ai_confirm  # noqa: E402
from app.locales.texts import get_texts  # noqa: E402
from app.services import web_server as WS  # noqa: E402
from app.utils.periods import Range  # noqa: E402

TZ = ZoneInfo("Asia/Tashkent")


def run(coro):
    return asyncio.run(coro)


def user(role=Role.BOSS, uid=7):
    return SimpleNamespace(id=uid, full_name="Test User", username="", phone="", role=role, lang="uz", is_active=True)


class Wh:
    """Minimal WarehouseService: katalog + Справочник."""
    def __init__(self):
        self.items = {"Петля Blum": SimpleNamespace(name="Петля Blum", unit="dona", stock=10.0, pack=1.0, avg_price=48000.0)}

    async def product(self, name, force=False):
        return self.items.get(name)

    async def resolve_name(self, kind, name):
        known = {"supplier": ["Akfa Plust"], "recipient": ["Самад Уста", "Самад Ака"]}[kind]
        exact = next((k for k in known if k.casefold() == name.casefold()), None)
        similar = [k for k in known if name.casefold()[:3] in k.casefold()] if not exact else []
        return exact, similar


class Debts:
    async def canonical_store(self, name):
        return "Akfa Plust" if name.lower().startswith("akfa") else name

    async def balance(self, store):
        return SimpleNamespace(store=store, debt=500000.0 if store == "Akfa Plust" else 0.0)


class Shop:
    async def get_day(self, day):
        return True, 100000


def svc():
    return WS.EntryService(warehouse=Wh(), shop=Shop(), debts=Debts(), settings=SimpleNamespace(timezone=TZ))


T = get_texts("uz")


class T1Amount(unittest.TestCase):
    def test_full_amounts(self):
        self.assertEqual(WS.parse_amount("500 000"), 500000)
        self.assertEqual(WS.parse_amount("30k"), 30000)
        self.assertEqual(WS.parse_amount("3,5 mln"), 3500000)

    def test_ask_000(self):
        with self.assertRaises(WS.EntryError) as cm:
            WS.parse_amount("8")
        self.assertEqual(cm.exception.code, "ask000")
        self.assertEqual(cm.exception.extra["options"], [8000, 8])
        self.assertEqual(WS.parse_amount("8 000", confirmed=True), 8000)    # chip tanlangandan keyin

    def test_invalid(self):
        for bad in ("", "abc", "-5", "0"):
            with self.assertRaises(WS.EntryError):
                WS.parse_amount(bad)


class T2Build(unittest.TestCase):
    def build(self, body, role=Role.BOSS):
        return run(svc().build(user(role), body, T))

    def code(self, body):
        with self.assertRaises(WS.EntryError) as cm:
            self.build(body)
        return cm.exception.code

    def test_inflow_draft(self):
        d = self.build({"kind": "inflow", "product": "Петля Blum", "qty": "5", "price": "48 000", "party": "akfa plust"})
        self.assertEqual(d.kind, "inflow")
        self.assertEqual((d.payload["qty"], d.payload["price"], d.payload["supplier"]), (5.0, 48000.0, "Akfa Plust"))
        self.assertEqual(d.source, "webapp")

    def test_inflow_errors(self):
        self.assertEqual(self.code({"kind": "inflow", "product": "Yo'q", "qty": "1", "party": "x"}), "no_product")
        self.assertEqual(self.code({"kind": "inflow", "product": "Петля Blum", "qty": "0", "party": "x"}), "bad_qty")
        self.assertEqual(self.code({"kind": "inflow", "product": "Петля Blum", "qty": "1", "party": ""}), "need_supplier")

    def test_outflow_stock_and_party(self):
        self.assertEqual(self.code({"kind": "outflow", "product": "Петля Blum", "qty": "11", "party": "Самад Уста"}), "no_stock")
        self.assertEqual(self.code({"kind": "outflow", "product": "Петля Blum", "qty": "1", "party": "Самад"}),
                         "ambiguous_party")
        self.assertEqual(self.code({"kind": "outflow", "product": "Петля Blum", "qty": "1", "party": "Zafar"}), "new_party")
        d = self.build({"kind": "outflow", "product": "Петля Blum", "qty": "1", "party": "Zafar", "new_party": True})
        self.assertEqual(d.payload["recipient"], "Zafar")

    def test_food_is_additive_shop(self):
        d = self.build({"kind": "food", "amount": "50 000", "note": "non"})
        self.assertEqual(d.kind, "shop")
        self.assertEqual((d.payload["add"], d.payload["amount"], d.payload["old"]), (50000, 150000, 100000))

    def test_food_store_or_category_routes_to_shop(self):
        self.assertEqual(self.build({"kind": "debt_purchase", "store": "Oziq-ovqat", "amount": "40 000"}).kind, "shop")
        self.assertEqual(self.build({"kind": "other", "category": "Озиқ-овқат", "amount": "40 000"}).kind, "shop")

    def test_other_needs_note_and_category(self):
        self.assertEqual(self.code({"kind": "other", "category": "Ремонт", "amount": "40 000"}), "need_note")
        self.assertEqual(self.code({"kind": "other", "category": "???", "amount": "40 000", "note": "x"}), "bad_category")
        d = self.build({"kind": "other", "category": "Ремонт", "amount": "40 000", "note": "Eshik"})
        self.assertEqual((d.kind, d.payload["amount"]), ("other", 40000))

    def test_debt_pay(self):
        d = self.build({"kind": "debt_pay", "store": "Akfa Plust", "amount": ""})
        self.assertEqual(d.payload["amount"], 500000.0)                    # bo'sh — to'liq yopish
        self.assertEqual(self.code({"kind": "debt_pay", "store": "Akfa Plust", "amount": "900 000"}), "over_debt")
        self.assertEqual(self.code({"kind": "debt_pay", "store": "Boshqa", "amount": ""}), "no_debt")

    def test_dates(self):
        self.assertEqual(self.code({"kind": "food", "amount": "50 000", "date": "2999-01-01"}), "future_date")
        self.assertEqual(self.code({"kind": "food", "amount": "50 000", "date": "xx"}), "bad_date")
        self.assertEqual(self.code({"kind": "nope"}), "bad_kind")

    def test_permissions_match_bot(self):
        sk = user(Role.STOREKEEPER)
        d = run(svc().build(sk, {"kind": "debt_pay", "store": "Akfa Plust"}, T))
        self.assertFalse(ai_confirm.allowed(sk, d))                       # Sklad qarz yopa olmaydi
        self.assertTrue(ai_confirm.allowed(user(Role.BOSS), d))


class T3Redact(unittest.TestCase):
    def payload(self):
        return {"kpi": {"food": {"value": 1}, "shop": {"value": 1}, "other": {"value": 5}, "debt": {"value": 9, "stores": 2},
                        "attendance": {"rate": 90}},
                "debts": {"total": 9, "stores": [{"name": "A"}], "history": {"A": []}}, "food_items": [{"amount": 1}],
                "other_categories": [{"value": 5}], "series": {"food": [1, 2], "shop": [1, 2], "other": [3, 4], "inflow": [5, 6]},
                "capital": {"stock_value": 100, "debt": 9, "net": 91, "outflow_total": 7}}

    def test_storekeeper_sees_no_money_outside_warehouse(self):
        caps = WS.capabilities(user(Role.STOREKEEPER))
        self.assertFalse(caps["can"]["debts"])
        self.assertFalse(caps["can"]["expenses"])
        p = WS.redact(self.payload(), caps)
        self.assertEqual(p["debts"]["stores"], [])
        self.assertIsNone(p["kpi"]["debt"]["value"])
        self.assertEqual(p["food_items"], [])
        self.assertEqual(p["series"]["food"], [0, 0])
        self.assertEqual(p["series"]["inflow"], [5, 6])
        self.assertIsNone(p["capital"]["net"])
        self.assertEqual(p["capital"]["stock_value"], 100)

    def test_boss_untouched(self):
        p = WS.redact(self.payload(), WS.capabilities(user(Role.BOSS)))
        self.assertEqual(p["debts"]["total"], 9)
        self.assertEqual(p["capital"]["net"], 91)

    def test_caps_follow_bot_permissions(self):
        boss = WS.capabilities(user(Role.BOSS))["can"]
        self.assertTrue(boss["debt_pay"] and boss["inflow"] and boss["food"])
        self.assertFalse(boss["other"])                                    # botda ham Bossda yo'q (MANAGE_WAREHOUSE)
        self.assertTrue(WS.capabilities(user(Role.ADMIN))["can"]["other"])


class FakeSvc:
    def __init__(self):
        self.ops = None

    def today(self):
        return date(2026, 12, 6)

    def last_days(self, n):
        return Range(tf=f"last{n}", start=date(2026, 11, 24), end=date(2026, 12, 6), prev_start=date(2026, 11, 1),
                     prev_end=date(2026, 11, 23))

    async def raw(self, *a):
        return None

    def render(self, d, lang, off):
        return {"ok": True, "kpi": {"debt": {"value": 1, "stores": 1}, "attendance": None}, "debts": {"total": 1},
                "capital": {"stock_value": 1, "net": 1}}


class FakeOps:
    def __init__(self):
        self.calls, self.bot = [], SimpleNamespace(sent=[])

        async def send_document(uid, doc, **kw):
            self.bot.sent.append((uid, doc.filename))
        self.bot.send_document = send_document

    async def options(self, lang, caps):
        return {"ok": True, "products": [], "me": caps}

    async def submit(self, u, body, lang):
        self.calls.append(body)
        if body.get("amount") == "8":
            raise WS.EntryError("ask000", options=[8000, 8])
        return {"ok": True, "kind": body["kind"], "message": "ok"}

    async def report(self, u, kind, fmt, lang, rng):
        self.calls.append((kind, fmt, rng.start.isoformat(), rng.end.isoformat()))
        return b"%PDF-1.4", f"{kind}.{fmt}", "application/pdf" if fmt == "pdf" else "text/csv; charset=utf-8"


class T4Routes(unittest.TestCase):
    def setUp(self):
        self.role = Role.BOSS
        from app.services import sheet_sync

        async def fresh():
            return None
        sheet_sync.ensure_fresh = fresh

    def client(self):
        s = FakeSvc()
        s.ops = FakeOps()
        self.ops = s.ops

        async def authorize(req):
            if req.headers.get("X-Telegram-Init-Data") != "ok" and req.query.get("auth") != "ok":
                return "unauthorized"
            req["user"], req["user_lang"] = user(self.role), "uz"
            return None
        return TestClient(TestServer(WS.create_app(s, authorize)))

    def go(self, fn):
        async def body():
            c = self.client()
            await c.start_server()
            try:
                return await fn(c)
            finally:
                await c.close()
        return run(body())

    def test_routes_require_auth(self):
        async def f(c):
            out = []
            for m, path in (("GET", "/api/dashboard"), ("GET", "/api/options"), ("POST", "/api/entry"),
                            ("GET", "/api/report?kind=stock&fmt=pdf")):
                r = await c.request(m, path)
                out.append(r.status)
            r = await c.get("/dashboard")
            out.append(r.status)
            return out
        self.assertEqual(self.go(f), [401, 401, 401, 401, 200])

    def test_dashboard_has_caps_and_redacts(self):
        self.role = Role.STOREKEEPER

        async def f(c):
            return await (await c.get("/api/dashboard", headers={"X-Telegram-Init-Data": "ok"})).json()
        d = self.go(f)
        self.assertEqual(d["me"]["role"], "storekeeper")
        self.assertIsNone(d["kpi"]["debt"]["value"])
        self.assertIsNone(d["capital"]["net"])

    def test_entry_ok_and_000(self):
        async def f(c):
            h = {"X-Telegram-Init-Data": "ok"}
            a = await c.post("/api/entry", json={"kind": "food", "amount": "50 000"}, headers=h)
            b = await c.post("/api/entry", json={"kind": "food", "amount": "8"}, headers=h)
            bad = await c.post("/api/entry", data="not json", headers=h)
            return a.status, await a.json(), b.status, await b.json(), bad.status
        sa, ja, sb, jb, sbad = self.go(f)
        self.assertEqual((sa, ja["ok"]), (200, True))
        self.assertEqual((sb, jb["error"], jb["options"]), (422, "ask000", [8000, 8]))
        self.assertEqual(sbad, 400)

    def test_report_file_and_chat(self):
        async def f(c):
            r = await c.get("/api/report?kind=attendance&fmt=csv&days=14&auth=ok")
            disp, body = r.headers.get("Content-Disposition"), await r.read()
            j = await (await c.get("/api/report?kind=stock&fmt=pdf&deliver=chat",
                                   headers={"X-Telegram-Init-Data": "ok"})).json()
            bad = await c.get("/api/report?kind=nope&fmt=pdf", headers={"X-Telegram-Init-Data": "ok"})
            return r.status, disp, body, j, bad.status
        st, disp, body, j, bad = self.go(f)
        self.assertEqual(st, 200)
        self.assertIn('attachment; filename="attendance.csv"', disp)
        self.assertEqual(body, b"%PDF-1.4")
        self.assertEqual(self.ops.calls[0], ("attendance", "csv", "2026-11-24", "2026-12-06"))   # 14 kunlik davr
        self.assertTrue(j["ok"])
        self.assertEqual(self.ops.bot.sent, [(7, "stock.pdf")])
        self.assertEqual(bad, 400)


class T5Html(unittest.TestCase):
    html = (Path(REPO) / "app" / "webapp" / "dashboard.html").read_text(encoding="utf-8")

    def test_brand_tokens_preserved(self):
        """«Obsidian & Emerald Precision»: semantik tokenlar (tungi + kunduzgi), eski nomlar — taxallus."""
        for token in ("--bg-canvas: #090D10", "--bg-surface: #10171C", "--bg-elevated: #151F26", "--border-subtle: rgba(255, 255, 255, .07)",
                      "--accent-primary: #10B981", "--accent-primary-strong: #059669", "--accent-gold: #D4A853",
                      "--semantic-danger:", "--semantic-warning:", "--semantic-success:", "--text-primary:", "--text-secondary:",
                      ":root[data-theme=\"light\"]", "--bg-canvas: #F6F8F7", "--bg-surface: #FFFFFF", "--border-subtle: rgba(15, 23, 42, .07)",
                      "0 4px 20px -2px rgba(15, 23, 42, .05)", "inset 0 1px 0 rgba(255, 255, 255, .06)",
                      "--bg: var(--bg-canvas)", "--em: var(--accent-primary)"):
            self.assertIn(token, self.html)
        self.assertNotIn("conic-gradient(from 210deg", self.html)          # neon ZZ / FAB gradient olib tashlandi

    def test_fab_and_vector_icons(self):
        self.assertIn("background: linear-gradient(135deg, #10B981, #059669); border: 4px solid var(--bg-surface);", self.html)   # ➕ FAB
        self.assertIn('stroke-width="1.75"', self.html)                       # bir xil 1.75px SVG ikonalar
        for name in ("in:", "out:", "utensils:", "store:", "checkCircle:", "banknote:", "home:", "box:", "card:", "chart:"):
            self.assertIn(name, self.html)
        for k in ("rgba(16, 185, 129, .14)", "rgba(14, 165, 233, .14)", "rgba(245, 158, 11, .14)", "rgba(244, 63, 94, .14)",
                  "rgba(99, 102, 241, .14)"):                                  # Tezkor amallar plitkalari
            self.assertIn(k, self.html)
        self.assertIn("font-variant-numeric: tabular-nums", self.html)
        self.assertIn("smooth: 0.4", self.html)                               # kubik egri
        self.assertIn('id="ringLegend"', self.html)                           # donut: interaktiv legenda

    def test_ui_has_no_os_emoji(self):
        """Dashboard UI (markup + JS, izohlarsiz) — OS emoji yo'q: hammasi vektor ikonalar."""
        body = self.html[self.html.index("<body"):]
        body = re.sub(r"<!--.*?-->", "", body, flags=re.S)
        body = re.sub(r"(?m)//[^\n]*$", "", body)
        emoji = re.compile("[\U0001F000-\U0001FAFF☀-➿⬀-⯿⏩-⏺]")
        self.assertEqual(emoji.findall(body), [])

    def test_sections_and_navigation(self):
        for v in ("home", "wh", "debts", "reports"):
            self.assertRegex(self.html, rf'class="view" data-v="{v}"')
            self.assertRegex(self.html, rf'<button data-v="{v}">')                  # pastki navigatsiya
        self.assertIn('id="plus"', self.html)
        self.assertIn('id="menuBtn"', self.html)
        self.assertIn("env(safe-area-inset-bottom)", self.html)
        self.assertIn("@media (min-width: 768px)", self.html)
        self.assertIn("max-width: 1440px", self.html)

    def test_drawer_settings(self):
        for i in ('id="lsw"', "O'zbek Lotin", "Ўзбек Кирилл", "Русский", 'id="year"', 'id="themeSeg"', 'data-t="system"',
                  'id="refresh"', 'id="pRole"'):
            self.assertIn(i, self.html)

    def test_pull_to_refresh_and_telegram(self):
        self.assertIn('id="ptr"', self.html)
        self.assertIn("overscroll-behavior-y: contain", self.html)
        self.assertIn("disableVerticalSwipes", self.html)
        self.assertIn("tg.expand()", self.html)
        self.assertRegex(self.html, r'addEventListener\("touchmove"[\s\S]{0,400}passive: false')
        self.assertIn('backButtonClicked", goBack', self.html)

    def test_api_contract(self):
        for path in ("api/dashboard?", "api/options?", '"api/entry"', "api/report?"):
            self.assertIn(path, self.html)
        for f in ("Barchasi", "Qoldig'i bor", "Tugagan", "Narxi kiritilmagan", "confirmed_000"):
            self.assertIn(f, self.html)

    def test_no_class_collision_with_body_lock(self):
        self.assertIsNone(re.search(r"^\s*\.lock\s*\{", self.html, re.M))   # body.lock — faqat scroll qulfi


if __name__ == "__main__":
    import logging
    logging.disable(logging.CRITICAL)
    prog = unittest.main(argv=[sys.argv[0], "-v"], exit=False)
    r = prog.result
    print(f"test_v29_dashboard {'OK' if r.wasSuccessful() else 'FAILED'} ({r.testsRun} tests, {len(r.failures)} failures, "
          f"{len(r.errors)} errors)")
    sys.exit(0 if r.wasSuccessful() else 1)
