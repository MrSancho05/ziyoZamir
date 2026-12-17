"""🔄 Zero-/start ReplyKeyboardMarkup refresh.

(a) unchanged signature -> zero sends (normal restarts never spam);
(b) changed WEBAPP_URL or a changed button label -> exactly 1 silent send per active user + last_kb_sig updated;
blocked users don't abort the loop; the per-message middleware refreshes users who missed it (not inside FSM flows).

Run: python tests/test_keyboard_refresh.py .   (or pytest)"""
import asyncio
import logging
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

REPO = sys.argv[1] if len(sys.argv) > 1 and __import__("os").path.isdir(sys.argv[1] + "/app") else "."
sys.path.insert(0, REPO)

from app.core.permissions import Role  # noqa: E402
from app.keyboards import webapp as W  # noqa: E402
from app.locales import texts as TX  # noqa: E402
from app.services import keyboard_refresh as KR  # noqa: E402
from app.storage.database import Database  # noqa: E402
from app.storage.users import UserRepository  # noqa: E402

logging.disable(logging.CRITICAL)
URL1 = "https://one.trycloudflare.com/dashboard"
URL2 = "https://two.trycloudflare.com/dashboard"


def run(coro):
    try:
        loop = asyncio.get_event_loop()
        if loop.is_closed():
            raise RuntimeError
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
    return loop.run_until_complete(coro)


class Bot:
    def __init__(self, blocked=()):
        self.sent, self.blocked = [], set(blocked)

    async def send_message(self, chat_id, text, reply_markup=None, disable_notification=None, **kw):
        if chat_id in self.blocked:
            raise RuntimeError("Forbidden: bot was blocked by the user")
        self.sent.append(SimpleNamespace(chat_id=chat_id, text=text, kb=reply_markup, silent=disable_notification))


class Base(unittest.TestCase):
    def setUp(self):
        KR.SEND_DELAY = 0
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.tmp.name) / "kb.db")
        self.repo = UserRepository(self.db)
        for uid, role, lang, phone in ((1, Role.BOSS, "uz", "+998901"), (2, Role.ADMIN, "ru", "+998902"),
                                       (3, Role.WORKER, "uz", None), (4, Role.STOREKEEPER, "cyrl", "+998904")):
            run(self.repo.create_pending(uid, f"User {uid}", None, lang))
            run(self.repo.activate(uid, role))
            run(self.repo.set_lang(uid, lang))
            if phone:
                run(self.repo.set_phone(uid, phone))
        run(self.repo.create_pending(9, "Pending", None, "uz"))             # not active -> never messaged

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def sigs(self):
        return {u.id: u.last_kb_sig for u in run(self.repo.list_active())}


class Signature(unittest.TestCase):
    def test_short_hex_and_sensitive_to_url_and_labels(self):
        s1 = KR.compute_keyboard_signature(URL1)
        self.assertRegex(s1, r"^[0-9a-f]{16}$")
        self.assertEqual(s1, KR.compute_keyboard_signature(URL1 + "/"))        # normalized
        self.assertNotEqual(s1, KR.compute_keyboard_signature(URL2))
        old = TX.TEXTS["uz"]["btn_inflow"]
        try:
            TX.TEXTS["uz"]["btn_inflow"] = old + " ✨"
            self.assertNotEqual(s1, KR.compute_keyboard_signature(URL1))
        finally:
            TX.TEXTS["uz"]["btn_inflow"] = old
        self.assertEqual(s1, KR.compute_keyboard_signature(URL1))


class Refresh(Base):
    def test_first_start_then_unchanged_restart_sends_nothing(self):
        bot = Bot()
        self.assertEqual(run(KR.refresh_keyboards(bot, self.repo, URL1)), 4)
        self.assertEqual(sorted(m.chat_id for m in bot.sent), [1, 2, 3, 4])
        self.assertTrue(all(m.silent is True for m in bot.sent))
        by = {m.chat_id: m for m in bot.sent}
        self.assertEqual(by[2].text, TX.get_texts("ru")["kb_refreshed"])
        self.assertIn(TX.get_texts("uz")["btn_my"], [b.text for row in by[3].kb.keyboard for b in row])    # worker
        self.assertIn(TX.get_texts("uz")["btn_debts"], [b.text for row in by[1].kb.keyboard for b in row])  # boss
        self.assertTrue(all(self.sigs().values()))
        # (a) restart with the same URL and buttons -> zero sends
        bot2 = Bot()
        for _ in range(3):
            self.assertEqual(run(KR.refresh_keyboards(bot2, self.repo, URL1)), 0)
        self.assertEqual(bot2.sent, [])

    def test_url_change_sends_one_per_user_and_updates_sig(self):
        run(KR.refresh_keyboards(Bot(), self.repo, URL1))
        before = self.sigs()
        bot = Bot()
        self.assertEqual(run(KR.refresh_keyboards(bot, self.repo, URL2)), 4)
        self.assertEqual(sorted(m.chat_id for m in bot.sent), [1, 2, 3, 4])      # exactly 1 each
        after = self.sigs()
        self.assertTrue(all(after[k] != before[k] for k in before))
        self.assertEqual(run(KR.refresh_keyboards(Bot(), self.repo, URL2)), 0)

    def test_label_change_sends_one_per_affected_user(self):
        run(KR.refresh_keyboards(Bot(), self.repo, URL1))
        old = TX.TEXTS["uz"]["btn_inflow"]
        try:
            TX.TEXTS["uz"]["btn_inflow"] = old + " ✨"            # Boss (uz) has «Kirim»; worker / ru / cyrl don't
            bot = Bot()
            self.assertEqual(run(KR.refresh_keyboards(bot, self.repo, URL1)), 1)
            self.assertEqual([m.chat_id for m in bot.sent], [1])
            self.assertTrue(bot.sent[0].silent)
            self.assertEqual(run(KR.refresh_keyboards(Bot(), self.repo, URL1)), 0)
        finally:
            TX.TEXTS["uz"]["btn_inflow"] = old

    def test_blocked_user_does_not_abort_loop(self):
        bot = Bot(blocked={2})
        self.assertEqual(run(KR.refresh_keyboards(bot, self.repo, URL1)), 3)
        self.assertEqual(sorted(m.chat_id for m in bot.sent), [1, 3, 4])
        self.assertIsNone(self.sigs()[2])                         # retried next time, others are not
        bot2 = Bot()
        run(KR.refresh_keyboards(bot2, self.repo, URL1))
        self.assertEqual([m.chat_id for m in bot2.sent], [2])

    def test_watcher_refreshes_on_start_and_url_change(self):
        from app.services import webapp_menu as WM
        saved = W._WEBAPP_URL
        bot = Bot()
        bot.set_chat_menu_button = lambda **kw: asyncio.sleep(0)

        async def scenario():
            W.set_webapp_url(URL1)
            task = asyncio.create_task(WM.watch_webapp_url(bot, self.repo, interval=0.02))
            for _ in range(100):                                    # menu sync sleeps 50 ms per user first
                await asyncio.sleep(0.02)
                if len(bot.sent) >= 4:
                    break
            await asyncio.sleep(0.1)
            n1 = len(bot.sent)
            W.set_webapp_url(URL2)
            for _ in range(100):
                await asyncio.sleep(0.02)
                if len(bot.sent) >= 8:
                    break
            await asyncio.sleep(0.1)
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            return n1, len(bot.sent)
        try:
            n1, n2 = run(scenario())
        finally:
            W._WEBAPP_URL = saved
        self.assertEqual((n1, n2), (4, 8))


class Middleware(Base):
    class Msg:
        def __init__(self, text="📥 Kirim"):
            self.text, self.contact, self.answers = text, None, []

        async def answer(self, text, reply_markup=None, disable_notification=None, **kw):
            self.answers.append((text, reply_markup, disable_notification))

    class State:
        def __init__(self, s=None):
            self.s = s

        async def get_state(self):
            return self.s

    def _call(self, uid, msg, state=None):
        mw = KR.KeyboardRefreshMiddleware(self.repo)
        user = run(self.repo.get(uid))
        handled = []

        async def handler(event, data):
            handled.append(event)
        orig = KR.Message
        KR.Message = self.Msg                                        # isinstance check against the fake
        try:
            run(mw(handler, msg, {"user": user, "t": TX.get_texts(user.lang), "state": self.State(state)}))
        finally:
            KR.Message = orig
        self.assertEqual(handled, [msg])                             # the real handler always runs

    def test_next_tap_refreshes_once(self):
        saved = W._WEBAPP_URL
        try:
            W.set_webapp_url(URL1)
            m = self.Msg()
            self._call(1, m)
            self.assertEqual(len(m.answers), 1)
            self.assertTrue(m.answers[0][2])
            m2 = self.Msg()
            self._call(1, m2)
            self.assertEqual(m2.answers, [])
            # same signature as the startup refresh -> the watcher won't message this user again
            self.assertEqual(run(KR.refresh_keyboards(Bot(), self.repo, URL1)), 3)
        finally:
            W._WEBAPP_URL = saved

    def test_skips_fsm_flows_and_start(self):
        saved = W._WEBAPP_URL
        try:
            W.set_webapp_url(URL1)
            m = self.Msg()
            self._call(3, m, state="Inflow:qty")
            self.assertEqual(m.answers, [])
            s = self.Msg("/start")
            self._call(3, s)
            self.assertEqual(s.answers, [])                          # /start sends the menu itself
            self.assertIsNotNone(self.sigs()[3])
        finally:
            W._WEBAPP_URL = saved


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]], verbosity=2)
