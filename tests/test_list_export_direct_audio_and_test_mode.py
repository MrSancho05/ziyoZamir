"""v34: 📄 ro'yxat sahifalari / PDF / CSV, 🎙 ovoz to'g'ridan-to'g'ri Gemini ga, 🔕 Test rejimi.

1) «Tanqis mahsulotlar» (34 ta, 7 sahifa): 1/7 -> … -> 7/7 -> ⬅️, 📄 PDF va 📊 CSV — HAQIQIY aiogram Dispatcher
   (butun router daraxti) orqali, qayta-qayta: hech qachon «⌛ Bu tasdiqlash eskirgan». Ildiz sabab: v32 dagi 👆
   oluvchi tanlash tugmasi (AiPickCb) ham «ap» prefiksida edi va ai_confirm routeri ro'yxat tugmalarini «tutib»
   olardi. Bot qayta ishga tushsa (xotira bo'sh) — ro'yxat SQLite retseptidan jim qayta tuziladi.
2) 🎙 Ovoz: bitta Gemini chaqiruvi (audio baytlari bilan), alohida transkripsiya va «🎙 Eshitdim» xabari yo'q.
3) 🔕 silent_test_mode=True: kirim, chiqim, boshqa xarajat, oziq-ovqat, qarz, o'chirish — Bossga 0 ta real vaqt
   xabari; rejalashtirilgan kunlik hisobotlar yuboriladi; False — darhol yana yuboriladi.

Tarmoq yo'q. `python tests/test_list_export_direct_audio_and_test_mode.py .`"""
import asyncio
import logging
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace

REPO = sys.argv[1] if len(sys.argv) > 1 and __import__("os").path.isdir(sys.argv[1] + "/app") else "."
sys.path.insert(0, REPO)
sys.path.insert(0, str(Path(REPO) / "tests"))
import app.handlers  # noqa: E402,F401
from aiogram import Bot, Dispatcher  # noqa: E402
from aiogram.client.session.base import BaseSession  # noqa: E402
from aiogram.filters.callback_data import CallbackData  # noqa: E402
from aiogram.types import Update  # noqa: E402

import test_system_and_load as S  # noqa: E402  (soxta ombor 66 mahsulot, Boss qutisi, ✅ tasdiqlash)
import test_voice_ai_upgrades as V  # noqa: E402  (ovozli soxta Gemini, xabar)
from app.core.permissions import Role  # noqa: E402
from app.handlers import ai_confirm, fallback, menus, voice  # noqa: E402
from app.keyboards.callbacks import AiCb, AiPg, AiPickCb  # noqa: E402
from app.keyboards import callbacks as CB  # noqa: E402
from app.locales.texts import get_texts  # noqa: E402
from app.services import ai_agent as AA  # noqa: E402
from app.services import ai_lists, boss_ledger, notify, test_mode  # noqa: E402
from app.services.drafts import DRAFTS  # noqa: E402
from app.storage.database import Database  # noqa: E402

logging.disable(logging.CRITICAL)
T = get_texts("uz")
TZ = S.TZ
EXPIRED = T["ai_draft_expired"]
S.INTENTS["tanqis"] = ("low_stock_products", {})          # «Tanqis mahsulotlar» -> low_stock_products


def run(coro):
    return asyncio.get_event_loop().run_until_complete(coro)


# ============================== haqiqiy aiogram Dispatcher (Telegram yo'q) ==============================
class RecSession(BaseSession):
    """Bot API so'rovlari yoziladi (callback javoblari, tahrirlar, hujjatlar)."""

    def __init__(self):
        super().__init__()
        self.calls = []

    async def make_request(self, bot, method, timeout=None):
        self.calls.append(method)
        name = type(method).__name__
        if name in ("SendDocument", "SendMessage"):
            from aiogram.types import Chat, Message
            return Message(message_id=1000 + len(self.calls), date=datetime.now(), chat=Chat(id=7, type="private"))
        return True

    async def stream_content(self, *a, **kw):
        if False:
            yield b""

    async def close(self):
        return None


SESSION = RecSession()
BOT = Bot("123456:TEST-token-for-offline-dispatch", session=SESSION)
DP = Dispatcher()
DP.include_router(app.handlers.router)                    # butun router daraxti — haqiqiy marshrutlash
CTX = {}


async def _inject(handler, event, data):
    data.update(CTX)
    return await handler(event, data)


DP.callback_query.outer_middleware(_inject)
_UPD = [0]


def click(data, uid=7):
    """Tugma bosilishi: Update -> Dispatcher -> (qaysi router tutsa) handler."""
    _UPD[0] += 1
    n = _UPD[0]
    upd = Update.model_validate({"update_id": n, "callback_query": {
        "id": str(n), "from": {"id": uid, "is_bot": False, "first_name": "Ali"}, "chat_instance": "ci", "data": data,
        "message": {"message_id": 77, "date": 1767225600, "chat": {"id": uid, "type": "private"},
                    "from": {"id": 123456, "is_bot": True, "first_name": "bot"}, "text": "📋 list"}}})
    before = len(SESSION.calls)
    run(DP.feed_update(BOT, upd))
    return SESSION.calls[before:]


def alerts(calls):
    """Callback popup / toast matnlari («⏳» — PDF/CSV tayyorlanmoqda belgisi hisobga olinmaydi)."""
    return [c.text for c in calls if type(c).__name__ == "AnswerCallbackQuery" and c.text and c.text != "⏳"]


def edits(calls):
    return [c.text for c in calls if type(c).__name__ == "EditMessageText"]


def docs(calls):
    return [c.document.filename for c in calls if type(c).__name__ == "SendDocument"]


def kb_data(markup):
    return {b.text: b.callback_data for row in markup.inline_keyboard for b in row}


# ============================== 1) 📄 sahifalash, PDF, CSV ==============================
class T1ListPagingExport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = S.make_db()
        cls.tmp = tempfile.TemporaryDirectory()
        cls.state_db = Database(Path(cls.tmp.name) / "lists.db")
        run(ai_lists.install(cls.state_db))
        cls.wh = S.FakeWarehouse(cls.db)

    @classmethod
    def tearDownClass(cls):
        cls.state_db.close()
        cls.tmp.cleanup()

    def setUp(self):
        AA.COOLDOWN = 0
        self.admin = S.mk_user(Role.ADMIN, 7)
        self.agent = S.make_agent(self.wh, S.FakeGemini(latency=0))
        CTX.clear()
        CTX.update(t=T, user=self.admin, settings=S.SETTINGS, ai_agent=self.agent)

    def ask_low(self):
        msg = S.FakeMessage("Tanqis mahsulotlar", self.admin.id)
        run(fallback._ask_ai(msg, T, self.admin, S.FakeState(), self.agent))
        pager = next(a for a in msg.answers if a.text.startswith("📋"))
        return pager

    def test_prefixes_are_unique(self):
        import app.handlers.menus as M
        seen = {}
        for cls in CallbackData.__subclasses__():
            p = cls.__prefix__
            self.assertNotIn(p, seen, f"{cls.__name__} va {seen.get(p)} — bir xil prefiks «{p}»")
            seen[p] = cls.__name__
        self.assertNotEqual(AiPickCb.__prefix__, AiPg.__prefix__)
        self.assertTrue(M.MnCb and CB.DmCb)
        with self.assertRaises((ValueError, TypeError)):
            AiPickCb.unpack(AiPg(a="pg", p=1, k="abcd").pack())

    def test_paging_pdf_csv_repeatedly_never_expired(self):
        pager = self.ask_low()
        self.assertIn("1/7", " ".join(kb_data(pager.reply_markup)))         # 34 ta tanqis, 5 tadan -> 7 sahifa
        data = kb_data(pager.reply_markup)
        self.assertEqual(list(data), ["⬅️", "1/7", "➡️", "📄 PDF", "📊 CSV"])
        files = []
        for _round in range(3):                                            # qayta-qayta, istalgan tartibda
            calls = click(data["➡️"])
            self.assertEqual(alerts(calls), [])
            self.assertTrue(edits(calls) and "6." in edits(calls)[0], edits(calls))       # 2/7: 6–10
            self.assertNotIn("11.", edits(calls)[0])                        # bir sahifada ko'pi bilan 5 ta
            page = [c for c in calls if type(c).__name__ == "EditMessageText"][0].reply_markup
            self.assertIn("2/7", kb_data(page))
            for n, first in zip(range(3, 8), (11, 16, 21, 26, 31)):
                calls = click(kb_data(page)["➡️"])
                self.assertIn(f"{first}.", edits(calls)[0])
                page = [c for c in calls if type(c).__name__ == "EditMessageText"][0].reply_markup
                self.assertIn(f"{n}/7", kb_data(page))
            for fmt in ("📄 PDF", "📊 CSV"):
                calls = click(data[fmt])
                self.assertEqual(alerts(calls), [])
                files += docs(calls)
            self.assertNotIn(EXPIRED, alerts(click(data["1/7"])))              # noop
            calls = click(kb_data(page)["⬅️"])                              # 6/7
            self.assertIn("26.", edits(calls)[0])
        self.assertEqual(sum(f.endswith(".pdf") for f in files), 3)
        self.assertEqual(sum(f.endswith(".csv") for f in files), 3)
        for c in SESSION.calls:                                            # hech qayerda «eskirgan» yo'q
            if type(c).__name__ == "AnswerCallbackQuery":
                self.assertNotEqual(c.text, EXPIRED)

    def test_list_rebuilt_after_restart(self):
        pager = self.ask_low()
        data = kb_data(pager.reply_markup)
        ai_lists._CACHE.clear()                                            # 🔄 bot qayta ishga tushdi
        ai_lists._LATEST.clear()
        calls = click(data["➡️"])
        self.assertEqual(alerts(calls), [])
        self.assertIn("6.", edits(calls)[0])
        ai_lists._CACHE.clear()
        ai_lists._LATEST.clear()
        calls = click(data["📊 CSV"])
        self.assertEqual(alerts(calls), [])
        self.assertTrue(docs(calls)[0].endswith(".csv"))

    def test_old_button_without_key_uses_latest(self):
        self.ask_low()
        calls = click(AiPg(a="pg", p=1).pack())                            # eski xabar (kalitsiz)
        self.assertEqual(alerts(calls), [])
        self.assertIn("6.", edits(calls)[0])

    def test_write_drafts_still_single_use(self):
        """Ro'yxatlar muddatsiz — lekin yozuv qoralamalari baribir bir martalik (ikki marta yozilmaydi)."""
        d = DRAFTS.add(self.admin.id, "other", {"iso": date.today().isoformat()}, "card")
        DRAFTS.take(d.id)
        calls = click(AiCb(a="ok", d=d.id).pack())
        self.assertEqual(alerts(calls), [EXPIRED])


# ============================== 2) 🎙 ovoz to'g'ridan-to'g'ri ==============================
class T2DirectAudio(unittest.TestCase):
    def setUp(self):
        AA.COOLDOWN = 0

    def test_voice_single_gemini_call_no_echo_any_role(self):
        for role in (Role.ADMIN, Role.STOREKEEPER, Role.BOSS, Role.MASTER):
            script = {"kirim": V.INFLOW} if role != Role.MASTER else {
                "oldim": ("draft_outflow", {"product": "Петля Blum", "quantity": 2})}
            gem = V.FakeGemini(speech="Petlya 50 kirim" if role != Role.MASTER else "2 ta petlya oldim",
                               script=script)
            agent = V.make_agent(gem)
            msg = V.Msg(voice=True)
            run(voice.voice_to_agent(msg, T, V.user(role), V.State(), agent, V.FakeWarehouse()))
            self.assertEqual(gem.audio_calls, 1, role)                       # audio -> Gemini, bitta so'rov
            self.assertEqual(len(gem.mimes), 1, role)                        # baytlar o'zi (inline_data)
            self.assertTrue(V.no_echo(msg), role)
            self.assertFalse(any("🎙" in (a.text or "") and "«" in (a.text or "") for a in msg.answers), role)
            self.assertEqual(len(agent.drafts._items), 1, role)              # karta darhol

    def test_no_transcription_api_left(self):
        self.assertFalse(hasattr(AA.AIAgent, "transcribe"))
        self.assertFalse(hasattr(fallback, "hear"))
        import inspect
        from app.handlers import master
        for mod in (fallback, master, voice, AA):
            self.assertNotIn("ai_heard", inspect.getsource(mod))
            self.assertNotIn("m_heard", inspect.getsource(mod))


# ============================== 3) 🔕 Test rejimi ==============================
class FakeDebts:
    def __init__(self):
        self.rows = {1: SimpleNamespace(id=1, day="2026-03-02", store="Akfa Plust", description="Profil",
                                        purchase=500000.0, paid=0.0, kind="purchase", amount=500000.0, closed_on="")}

    async def purchase(self, day, store, desc, amount, who, tx_id=None):
        return SimpleNamespace(store=store, debt=1500000.0)

    async def entry(self, i):
        return self.rows.get(int(i))

    async def tx_ids(self, ids):
        return {}

    async def delete_entry(self, i):
        return self.rows.pop(int(i))

    async def balance(self, store):
        return SimpleNamespace(store=store, debt=0.0)


class T3TestMode(unittest.TestCase):
    def setUp(self):
        AA.COOLDOWN = 0
        S.BOSS_INBOX.clear()
        self.db = S.make_db()
        self.wh = S.FakeWarehouse(self.db)
        self.tmp = tempfile.TemporaryDirectory()
        self.sdb = Database(Path(self.tmp.name) / "settings.db")

    def tearDown(self):
        run(test_mode.set_on(False))
        test_mode._db = None
        self.sdb.close()
        self.tmp.cleanup()

    def ops(self):
        """kirim, chiqim, boshqa xarajat (✅ tugmasi), qarz, o'chirish (qarz yozuvi), oziq-ovqat (FoodLedger)."""
        admin = S.mk_user(Role.ADMIN, 300)
        agent = S.make_agent(self.wh, S.FakeGemini(latency=0))
        cards = []

        async def go():
            for text in ("Petlya 10 kirim", "Petlya 2 chiqim", "benzin 200 ming"):
                agent._last.clear()
                reply = await agent.ask(admin.id, admin.role, "uz", text=text)
                for d in reply.drafts:
                    d.payload["notify_boss"] = True               # 🔔 kartadagi «Bossga yuborish» (real vaqt)
                    d.payload.pop("deferred", None)
                    cards.append(ai_confirm.card_text(T, d))
                    cb = await S.confirm(agent, self.wh, admin, d)
                    cards.append(cb.message.text)
            debts = FakeDebts()
            for kind, payload in (("debt_purchase", {"iso": "2026-03-02", "store": "Akfa Plust",
                                                     "description": "Profil", "amount": 1000000}),
                                  ("debt_del", {"id": 1, "expect": ["Akfa Plust", 500000.0, 0.0]})):
                d = DRAFTS.add(admin.id, kind, payload, "card", source="menu")
                ok, text = await ai_confirm.run_confirmed(DRAFTS.take(d.id), T, admin, bot=S.FakeBot(), repo=object(),
                                                          settings=S.SETTINGS, debts=debts)
                self.assertTrue(ok, text)
                cards.append(text)
            from app.services.food_tx import FoodLedger
            led = FoodLedger.__new__(FoodLedger)
            led.bot, led.repo = S.FakeBot(), SimpleNamespace(get=lambda uid: asyncio.sleep(0, None))
            await led._notify("add", date(2026, 3, 2), 450000, "Ali", "non")    # 🥗 oziq-ovqat xabari
        run(go())
        return cards

    def test_default_on_and_persisted(self):
        self.assertTrue(run(test_mode.install(self.sdb)))                  # birinchi ishga tushish — YOQILGAN
        run(test_mode.set_on(False))
        self.assertFalse(run(test_mode.install(self.sdb)))                 # qayta ishga tushishda ham saqlanadi
        row = run(self.sdb.fetchone("SELECT value FROM app_settings WHERE key = 'silent_test_mode'"))
        self.assertEqual(row["value"], "0")

    def test_on_sends_zero_realtime_keeps_scheduled(self):
        run(test_mode.install(self.sdb))
        self.assertTrue(test_mode.is_on())
        cards = self.ops()
        self.assertEqual(S.BOSS_INBOX, [])                                 # Bossga 0 ta real vaqt xabari
        self.assertTrue(any(T["test_mode_card"] in c for c in cards))       # 🔕 kartada / natijada belgi
        for e in run(boss_ledger.entries(S.today().isoformat())):
            self.assertEqual(e["status"], boss_ledger.STATUS_TEST)         # kechki «yuborilmadi» ro'yxatiga emas
        # ⏰ rejalashtirilgan kunlik hisobot (18:30 / 20:00) — o'sha jarayon, Test rejimida ham boradi
        from app.services.boss_reports import send_to_bosses

        async def scheduled_job():
            notify.scheduled_task()                                        # OpsScheduler.run() / ReportScheduler.run()
            return await send_to_bosses(S.FakeBot(), object(), lambda t, lang: "📊 KECHKI KUNLIK HISOBOT")
        self.assertEqual(run(asyncio.get_event_loop().create_task(scheduled_job())), 1)
        self.assertEqual([c for c, *_ in S.BOSS_INBOX], [S.BOSS.id, S.ADMIN_MIRROR.id])

    def test_schedulers_mark_their_task(self):
        import inspect
        from app.services.jobs import OpsScheduler
        from app.services.scheduler import ReportScheduler
        for cls in (OpsScheduler, ReportScheduler):
            self.assertIn("scheduled_task()", inspect.getsource(cls.run), cls.__name__)

    def test_off_restores_realtime_immediately(self):
        run(test_mode.install(self.sdb))
        self.ops()
        self.assertEqual(S.BOSS_INBOX, [])
        run(test_mode.set_on(False))                                       # tugma — kod o'zgarmaydi
        cards = self.ops()
        bosses = [c for c, *_ in S.BOSS_INBOX if c == S.BOSS.id]
        self.assertEqual(len(bosses), 6)                                   # kirim, chiqim, xarajat, qarz, o'chirish, 🥗
        self.assertFalse(any(T["test_mode_card"] in c for c in cards))

    def test_explicit_report_send_allowed_and_card_text(self):
        run(test_mode.install(self.sdb))
        from app.services.boss_reports import send_to_bosses
        with notify.report_scope():                                        # «📤 Bossga yuborish» tugmasi
            self.assertEqual(run(send_to_bosses(S.FakeBot(), object(), lambda t, lang: "📤 hisobot")), 1)
        with notify.mute_boss(True), notify.report_scope():                # qo'lda 🔕 baribir ustun
            self.assertEqual(run(send_to_bosses(S.FakeBot(), object(), lambda t, lang: "x")), 0)
        d = DRAFTS.add(1, "other", {}, "💸 card")
        self.assertIn(T["test_mode_card"], ai_confirm.card_text(T, d))

    def test_admin_toggle_button_and_command(self):
        run(test_mode.install(self.sdb))
        text, kb = menus.test_mode_card(T)
        self.assertEqual(kb.inline_keyboard[0][0].text, T["test_mode_btn_on"])
        admin = S.mk_user(Role.ADMIN, 1)
        msg = S.FakeMessage("/test_mode", 1)
        run(menus.test_mode_cmd(msg, T, admin))
        self.assertEqual(msg.answers[0].reply_markup.inline_keyboard[0][0].text, T["test_mode_btn_on"])
        cb = S.FakeCallback()
        run(menus.test_mode_toggle(cb, T, admin))
        self.assertFalse(test_mode.is_on())
        self.assertEqual(cb.alerts, [T["test_mode_now_off"]])
        run(menus.test_mode_toggle(cb, T, admin))
        self.assertTrue(test_mode.is_on())
        boss = S.mk_user(Role.BOSS, 2)
        cb2 = S.FakeCallback()
        run(menus.test_mode_toggle(cb2, T, boss))                          # faqat Admin
        self.assertTrue(test_mode.is_on())
        self.assertEqual(cb2.alerts, [T["no_permission"]])
        msg = S.FakeMessage(T["btn_manage"], 1)                            # 🛠 Boshqaruv ichida tugma

        class St:
            async def clear(self):
                return None
        run(menus.open_second(msg, T, admin, St()))
        self.assertEqual(msg.answers[-1].reply_markup.inline_keyboard[0][0].text, T["test_mode_btn_on"])
        for lang in ("uz", "ru", "cyrl"):
            for k in ("test_mode_btn_on", "test_mode_btn_off", "test_mode_card", "test_mode_status_on",
                      "test_mode_status_off", "ai_list_gone"):
                self.assertIn(k, get_texts(lang), (lang, k))


if __name__ == "__main__":
    asyncio.set_event_loop(asyncio.new_event_loop())
    unittest.main(argv=[sys.argv[0]], verbosity=1)
