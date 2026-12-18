"""v41: 🍩 «Sarf tuzilmasi» — grafik segmenti va drill-down ro'yxati BITTA manbadan (1:1).

Tekshiriladi:
1. `amount > 0` bo'lgan har bir kategoriya uchun drill-down qatorlari bo'sh emas va yig'indisi segmentga teng;
2. kategoriyasi aniqlanmagan qatorlar «Boshqa» so'ralganda TO'LIQ qaytadi (Jami 0 yo'q);
3. har bir qatorda sana, nom, kategoriya / manba va summa bor; miqdor `format_qty` (`.0` yo'q);
4. katalogda kategoriyasi yo'q / nomi biroz farqli tovarlar «Boshqa» ga emas, haqiqiy kategoriyaga tushadi.
Run: `python tests/test_expense_breakdown_drilldown.py .`"""
import asyncio
import json
import sys
import unittest
from datetime import date
from types import SimpleNamespace
from zoneinfo import ZoneInfo

REPO = sys.argv[1] if len(sys.argv) > 1 and __import__("os").path.isdir(sys.argv[1] + "/app") else "."
sys.path.insert(0, REPO)

from aiohttp.test_utils import TestClient, TestServer  # noqa: E402

from app.services import web_server as WS  # noqa: E402
from app.services.warehouse import Product  # noqa: E402

TZ = ZoneInfo("Asia/Tashkent")
TODAY = date(2026, 12, 18)


def run(coro):
    return asyncio.get_event_loop().run_until_complete(coro)


def product(name, category, unit="dona", price=1000.0):
    return Product(name=name, category=category, unit=unit, pack=1, stock=10, avg_price=price, min_stock=0,
                   status="", row=2)


CATALOG = [product("Петля", "Фурнитура"), product("Саморез 4x16", "Крепеж / Метизы", "kg"),
           product("Клей ПВА", ""),                     # kategoriya ustuni bo'sh -> avto (kalit so'z «пва»)
           product("Ручка скоба", "Фурнитура"), product("Мебельный щит", "")]
OUT_ROWS = [
    (date(2026, 12, 15), "Петля", 40.0, 120000.4),
    (date(2026, 12, 15), "Саморез 4x16", 2.5, 37500.0),
    (date(2026, 12, 16), "Клей ПВА", 3.0, 90000.0),
    (date(2026, 12, 16), "петля ", 10.0, 30000.0),          # katta-kichik harf / bo'sh joy
    (date(2026, 12, 17), "Ручка-скоба", 5.0, 50000.0),      # katalogda «Ручка скоба» (yozuv farqi)
    (date(2026, 12, 17), "Мебельный щит", 1.0, 400000.0),   # haqiqatan aniqlanmagan -> «Boshqa»
    (date(2026, 12, 18), "Noma'lum detal X", 2.0, 15000.6),  # katalogda yo'q -> «Boshqa»
]


def raw():
    d = WS.RawData(rng=WS.shifted_range("m", TODAY, WS.WINTER, 0))
    d.catalog = list(CATALOG)
    d.cats = {p.name.casefold(): p.category for p in CATALOG}
    d.units = {p.name.casefold(): p.unit for p in CATALOG}
    d.out_rows = list(OUT_ROWS)
    d.out_detail = [{"date": "2026-12-15", "name": "Петля", "qty": 40, "who": "Самад Уста", "amount": 120000,
                     "purpose": ""}]
    return d


def service():
    svc = WS.DashboardService.__new__(WS.DashboardService)
    svc._wh = SimpleNamespace(outflow_tab="Расход 2026")
    svc._tz = TZ
    svc.today = lambda: TODAY
    data = raw()

    async def fake_raw(*a, **k):
        return data
    svc.raw = fake_raw
    return svc, data


class Breakdown(unittest.TestCase):
    def setUp(self):
        self.svc, self.data = service()
        self.items, self.cats = self.svc.outflow_breakdown(self.data, "uz")

    def test_every_slice_matches_its_rows(self):
        self.assertTrue(self.cats)
        for c in self.cats:
            rows = [x for x in self.items if x["cat"] == c["key"]]
            self.assertTrue(rows, c)
            self.assertEqual(sum(x["amount"] for x in rows), c["value"], c)
            self.assertEqual(len(rows), c["count"])
        self.assertEqual(sum(c["value"] for c in self.cats), sum(x["amount"] for x in self.items))

    def test_boshqa_only_genuinely_uncategorized(self):
        other = next(c for c in self.cats if c["key"] == WS.OTHER_KEY)
        self.assertEqual(other["name"], "Boshqa")
        rows = [x["raw"] for x in self.items if x["cat"] == WS.OTHER_KEY]
        self.assertEqual(sorted(rows), sorted(["Мебельный щит", "Noma'lum detal X"]))
        self.assertEqual(other["value"], 400000 + 15001)
        by = {x["raw"]: x["cat"] for x in self.items}
        self.assertEqual(by["петля "], "Фурнитура")
        self.assertEqual(by["Ручка-скоба"], "Фурнитура")
        self.assertEqual(by["Клей ПВА"], "Клей и Химия")

    def test_item_fields(self):
        for x in self.items:
            for k in ("date", "name", "cat_label", "source", "amount", "qty"):
                self.assertIn(k, x)
            self.assertTrue(x["date"] and x["name"] and x["cat_label"] and x["source"])
            self.assertIsInstance(x["amount"], int)
            self.assertNotRegex(str(x["qty"]), r"\.0$|\.$")
        self.assertEqual([x["date"] for x in self.items], sorted((x["date"] for x in self.items), reverse=True))
        petlya = next(x for x in self.items if x["raw"] == "Петля")
        self.assertEqual((petlya["qty"], petlya["who"], petlya["source"]), ("40", "Самад Уста", "Расход 2026"))
        self.assertEqual(next(x for x in self.items if x["raw"] == "Саморез 4x16")["qty"], "2.5")

    def test_render_uses_same_source(self):
        payload = self.svc.render(self.data, "uz", 0)
        self.assertEqual(payload["categories"], self.cats)

    def test_api_breakdown_endpoint(self):
        async def authorize(request):
            request["user"] = None
            return None
        app = WS.create_app(self.svc, authorize)

        async def go():
            client = TestClient(TestServer(app))
            await client.start_server()
            try:
                out = {}
                for c in self.cats + [{"key": WS.OTHER_KEY}]:
                    r = await client.get("/api/breakdown?tf=m&lang=uz&cat=" + c["key"])
                    out[c["key"]] = (r.status, json.loads(await r.read()))
                return out
            finally:
                await client.close()
        res = run(go())
        for c in self.cats:
            st, body = res[c["key"]]
            self.assertEqual(st, 200)
            self.assertTrue(body["items"])
            self.assertEqual((body["total"], body["count"]), (c["value"], c["count"]))
            self.assertEqual(sum(x["amount"] for x in body["items"]), c["value"])
        st, body = res[WS.OTHER_KEY]
        self.assertEqual(body["count"], 2)                              # «Boshqa» — Jami 0 emas


class Frontend(unittest.TestCase):
    def test_modal_uses_server_rows(self):
        from pathlib import Path
        html = (Path(REPO) / "app" / "webapp" / "dashboard.html").read_text(encoding="utf-8")
        self.assertIn('fetchT("api/breakdown?"', html)
        self.assertIn("drillOut(cats[p.dataIndex])", html)
        self.assertNotIn("catOf[e.name] === cat", html)                 # eski mos kelmaydigan filtr yo'q


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]], verbosity=2)
