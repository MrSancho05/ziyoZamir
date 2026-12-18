"""v40: Dashboard — soxta «vaqt tugadi» banneri yo'q, do'stona aloqa xabari (barcha tillar), toza sarlavha.

Run: `python tests/test_dashboard_banner_header.py .`"""
import asyncio
import re
import sys
import time
import unittest
from pathlib import Path

REPO = sys.argv[1] if len(sys.argv) > 1 and __import__("os").path.isdir(sys.argv[1] + "/app") else "."
sys.path.insert(0, REPO)

from app.services import web_server as WS  # noqa: E402

HTML_PATH = Path(REPO) / "app" / "webapp" / "dashboard.html"


def run(coro):
    return asyncio.get_event_loop().run_until_complete(coro)


class Assets(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = HTML_PATH.read_text(encoding="utf-8")
        cls.assets = "\n".join(p.read_text(encoding="utf-8", errors="ignore")
                               for p in (Path(REPO) / "app" / "webapp").rglob("*") if p.is_file())

    def test_clutter_and_alarming_wording_removed(self):
        for bad in ("Ijroiya kokpiti", "Командный центр", "Asia/Tashkent", "Dashboard manzili eskirgan",
                    "vaqt tugadi", "адрес Dashboard устарел", "время ожидания истекло", "netTimeout",
                    'id="ttl"', "L.ttl"):
            self.assertNotIn(bad, self.assets, bad)

    def test_friendly_messages_every_language(self):
        expected = [
            ("Internet aloqasi uzildi", "Iltimos, internetingizni tekshirib ko'ring va qayta urinib ko'ring.",
             "Qayta urinish"),
            ("Интернет алоқаси узилди", "Илтимос, интернетингизни текшириб кўринг ва қайта уриниб кўринг.",
             "Қайта уриниш"),
            ("Нет подключения к интернету", "Пожалуйста, проверьте интернет-соединение и попробуйте снова.",
             "Повторить"),
        ]
        for title, body, btn in expected:
            for s in (title, body, btn):
                self.assertIn(s, self.html, s)

    def test_live_indicator_only_status_word(self):
        self.assertRegex(self.html, r'uz: \{ sub: "Jonli",')
        self.assertRegex(self.html, r'ru: \{ sub: "Онлайн",')
        self.assertIn('<h1>Ziyo Zamir</h1>', self.html)

    def test_timeout_and_silent_retry(self):
        ms = int(re.search(r"const FETCH_MS = (\d+)", self.html).group(1))
        self.assertGreaterEqual(ms, 25000)                              # sovuq mobil tarmoq uchun yetarli
        self.assertIn("fetchPeriodRetry(q, ctl.signal)", self.html)    # avval jim qayta urinish
        # ma'lumot ekranda bo'lsa (fon yangilanishi) — banner emas, jim fon qayta urinishi
        self.assertIn("(state.data || hit) && !opts.manual", self.html)
        self.assertIn("netBanner(false); clearTimeout(load.bg);", self.html)   # muvaffaqiyatda darhol yopiladi


class Backend(unittest.TestCase):
    def test_slow_sheet_sync_does_not_block_response(self):
        from app.services import sheet_sync

        class Slow:
            async def ensure_fresh(self):
                await asyncio.sleep(5)
        old = sheet_sync._current
        sheet_sync._current = Slow()
        try:
            t0 = time.perf_counter()
            run(WS._fresh_bounded(0.05))
            self.assertLess(time.perf_counter() - t0, 1.0)
        finally:
            sheet_sync._current = old
            for task in list(WS._BG_TASKS):
                task.cancel()

    def test_stale_cache_served_while_rebuilding(self):
        svc = WS.DashboardService.__new__(WS.DashboardService)
        svc._cache, svc._locks, svc._ttl = {}, {}, 0.0
        svc.today = lambda: "d"
        stale = WS.RawData.__new__(WS.RawData)
        stale.built_at = 0.0
        key = ("d", "w", 0, 0, 0)
        svc._cache[key] = stale

        async def scenario():
            lock = svc._locks.setdefault(key, asyncio.Lock())
            await lock.acquire()                       # boshqa so'rov qayta qurmoqda
            try:
                return await asyncio.wait_for(svc.raw("w", 0, 0, 0), 1.0)
            finally:
                lock.release()
        self.assertIs(run(scenario()), stale)


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]], verbosity=2)
