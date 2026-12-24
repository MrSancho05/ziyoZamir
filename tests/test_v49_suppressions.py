"""v49: tanqis eslatmasini yashirish (7 / 30 kun, doimiy), sarflanganda uyg'onish, Мин. норма tahriri va ruxsatlar.

Soxta Telegram / ombor, haqiqiy SQLite (vaqtinchalik fayl). Run: `python tests/test_v49_suppressions.py .`"""
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_v48_low_stock_pdf as L  # noqa: E402  (REPO yo'lini ham sozlaydi)

from app.core.permissions import Role  # noqa: E402
from app.handlers import ai_confirm, stock_manage  # noqa: E402
from app.keyboards.callbacks import SmCb  # noqa: E402
from app.services import test_mode  # noqa: E402
from app.storage.database import Database  # noqa: E402
from app.storage.suppressions import MUTE, SNOOZE, SuppressionStore  # noqa: E402

run, T, V = L.run, L.T, L.V
DAY = 86400


def setUpModule():
    global _was
    _was, test_mode._on = test_mode._on, False


def tearDownModule():
    test_mode._on = _was


class State:
    def __init__(self):
        self.state, self.data = None, {}

    async def clear(self):
        self.state, self.data = None, {}

    async def set_state(self, s):
        self.state = s

    async def update_data(self, **kw):
        self.data.update(kw)

    async def get_data(self):
        return dict(self.data)


class Msg:
    def __init__(self, text=""):
        self.text, self.out = text, []

    async def answer(self, text, reply_markup=None):
        self.out.append((text, reply_markup))

    async def edit_text(self, text, reply_markup=None):
        self.out.append((text, reply_markup))


class Cb:
    def __init__(self):
        self.message, self.alerts = Msg(), []

    async def answer(self, text=None, show_alert=False):
        self.alerts.append(text)


def actor(role):
    """Admin (id=1) dan boshqa odam."""
    return SimpleNamespace(**{**vars(V.user(role)), "id": 7})


def buttons(kb):
    return [b.text for row in kb.inline_keyboard for b in row]


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.dir.name) / "t.sqlite3")
        self.store = SuppressionStore(self.db)
        self.catalog = [L.product("Ручка 128 мм", 3, 10), L.product("Скоба F15", 0, 5, "пачка"),
                        L.product("Клей", 50, 10, "кг")]
        self.bot = L.Bot()
        self.alerts = L.alerts(self.catalog, self.bot)
        self.alerts._wh.suppressions = self.store

    def tearDown(self):
        self.db.close()
        self.dir.cleanup()

    def mute(self, name, mode=MUTE, days=None, now=None):
        run(self.store.set_suppression(name, mode, 2, "skladchi", days, now=now))


def pdf_text(data):
    if not shutil.which("pdftotext"):
        return None
    with tempfile.NamedTemporaryFile(suffix=".pdf") as f:
        f.write(data)
        f.flush()
        return subprocess.run(["pdftotext", "-layout", f.name, "-"], capture_output=True, text=True).stdout


class Filtering(Base):
    def test_snoozed_and_muted_are_left_out_of_the_pdf(self):
        for mode, days in ((SNOOZE, 7), (SNOOZE, 30), (MUTE, None)):
            self.bot.docs.clear(), self.bot.msgs.clear()
            self.mute("Скоба F15", mode, days)
            run(self.alerts.immediate(["Ручка 128 мм"]))
            (_uid, data, _caption, _name), = self.bot.docs
            text = pdf_text(data)
            if text:
                self.assertNotIn("Skoba F15", text)
                self.assertIn("Yashirilgan (eslatilmayotgan): 1 ta", " ".join(text.split()))
            admin, = [m for i, m in self.bot.msgs if i == 1]
            self.assertIn("Jami tanqis: 1 ta", admin)
            self.assertIn("Yashirilgan (eslatilmayotgan): 1 ta", admin)

    def test_expired_snooze_returns_by_itself(self):
        now = time.time()
        self.mute("Скоба F15", SNOOZE, 7, now=now)
        self.assertTrue(run(self.store.is_product_suppressed("скоба  f15", now + 7 * DAY - 5)))
        self.assertFalse(run(self.store.is_product_suppressed("Скоба F15", now + 7 * DAY + 5)))
        self.assertEqual(run(self.store.list_active_suppressions(now + 8 * DAY)), [])
        self.mute("Скоба F15", SNOOZE, 7, now=now - 8 * DAY)
        run(self.alerts.immediate(["Ручка 128 мм"]))
        admin, = [m for i, m in self.bot.msgs if i == 1]
        self.assertIn("Jami tanqis: 2 ta", admin)

    def test_consumption_wakes_a_suppressed_item(self):
        for mode, days in ((SNOOZE, 30), (MUTE, None)):
            self.bot.docs.clear()
            self.mute("Ручка 128 мм", mode, days)
            run(self.alerts.immediate(["Ручка 128 мм"]))
            self.assertFalse(run(self.store.is_product_suppressed("Ручка 128 мм")))
            (_uid, _data, caption, _name), = self.bot.docs
            self.assertIn("Ruchka 128 mm", caption)

    def test_all_suppressed_and_none_consumed_sends_nothing(self):
        self.mute("Ручка 128 мм")
        self.mute("Скоба F15")
        run(self.alerts.immediate(["Клей"]))                               # me'yorda, sarflandi
        run(self.alerts.immediate(["Ручка 128 мм"], consumed=False))       # yozuv tuzatildi
        run(self.alerts.on_deficit(self.catalog[:2], self.catalog))        # 3 daqiqalik PDF
        self.assertEqual((self.bot.docs, self.bot.msgs), ([], []))
        self.assertEqual(len(run(self.store.list_active_suppressions())), 2)

    def test_rename_keeps_suppression(self):
        self.mute("Скоба F15")
        run(self.store.rename("Скоба F15", "Скоба F16"))
        self.assertTrue(run(self.store.is_product_suppressed("Скоба F16")))
        self.assertFalse(run(self.store.is_product_suppressed("Скоба F15")))


class Menu(Base):
    def call(self, fn, action, role, name="", **kw):
        cb = Cb()
        data = SmCb(a=action, k=stock_manage._hash(name) if name else "")
        run(fn(cb, data, T, **kw))
        return cb

    def test_only_storekeeper_admin_boss(self):
        allow = stock_manage.CanManageAlerts()
        for role in Role:
            ok = run(allow(None, user=V.user(role)))
            self.assertEqual(ok, role in (Role.STOREKEEPER, Role.ADMIN, Role.BOSS), role)
        self.assertLessEqual(len(SmCb(a="close", k="f" * 12, i=999).pack().encode()), 64)

    def test_storekeeper_snooze_notifies_admin_boss_does_not(self):
        for role, expected in ((Role.STOREKEEPER, 1), (Role.BOSS, 0)):
            self.bot.msgs.clear()
            user = actor(role)
            cb = self.call(stock_manage.suppress, "s7", role, "Скоба F15", user=user, state=State(),
                           warehouse=self.alerts._wh, bot=self.bot, repo=L.Repo(L.ADMIN, L.KEEPER))
            notes = [m for _i, m in self.bot.msgs]
            self.assertEqual(len(notes), expected, role)
            if notes:
                self.assertEqual(notes[0], 'ℹ️ Skladchi "Skoba F15" mahsulotini 7 kunga tanqis eslatmasidan yashirdi.')
            self.assertNotIn("Skoba F15 —", " ".join(buttons(cb.message.out[-1][1])))
            self.assertIn("🔇 Yashirilganlar (1)", buttons(cb.message.out[-1][1]))

    def test_hidden_screen_and_restore(self):
        self.mute("Скоба F15", SNOOZE, 7)
        text, kb = run(stock_manage.hidden_view(T, self.alerts._wh))
        self.assertIn("Skoba F15", text)
        self.assertIn("gacha (Skladchi)", text)
        self.assertIn("🔊 Qaytarish: Skoba F15", buttons(kb))
        self.call(stock_manage.restore, "on", Role.ADMIN, "Скоба F15", warehouse=self.alerts._wh)
        self.assertEqual(run(self.store.list_active_suppressions()), [])


class NormAndOutflow(V.Base):
    """Haqiqiy WarehouseService (soxta jadval): Мин. норма yozilishi va tasdiqlangan 📤 Chiqimda uyg'onish."""

    def setUp(self):
        super().setUp()
        self.dir = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.dir.name) / "t.sqlite3")
        self.wh.suppressions = SuppressionStore(self.db)
        self.name = next(p.name for p in run(self.wh.catalog(force=True)) if p.name == "Ручка")

    def tearDown(self):
        self.db.close()
        self.dir.cleanup()
        super().tearDown()

    def set_norm(self, raw, role=Role.STOREKEEPER, bot=None):
        state, msg = State(), Msg(raw)
        run(state.update_data(sm_name=self.name))
        run(stock_manage.take_norm(msg, T, actor(role), state, self.wh, bot=bot, repo=L.Repo(L.ADMIN)))
        return msg

    def is_low(self):
        return run(self.wh.product(self.name, force=True)).is_low

    def test_norm_edit_writes_the_sheet_and_leaves_low_list(self):
        stock = run(self.wh.product(self.name, force=True)).stock
        bot = L.Bot()
        self.set_norm(str(int(stock) + 10), bot=bot)
        self.assertTrue(self.is_low())
        self.set_norm("1", bot=bot)
        self.assertGreater(stock, 1)
        self.assertEqual(run(self.wh.product(self.name, force=True)).min_stock, 1)
        self.assertFalse(self.is_low())
        self.assertEqual(len(bot.msgs), 2)
        for bad in ("-5", "abc"):
            self.assertEqual(self.set_norm(bad).out[-1][0], T["sm_norm_bad"])

    def test_zero_norm_turns_the_alert_off(self):
        self.set_norm("0")
        self.assertEqual(run(self.wh.product(self.name, force=True)).min_stock, 0)
        self.assertTrue(run(self.wh.suppressions.is_product_suppressed(self.name)))

    def test_confirmed_outflow_wakes_and_alerts(self):
        self.set_norm("1000")
        run(self.wh.suppressions.set_suppression(self.name, MUTE, 2, "skladchi"))
        bot = L.Bot()
        repo = L.Repo(L.ADMIN, L.KEEPER)
        self.wh.stock_alerts = L.StockAlerts(bot, repo, L.TZ, warehouse=self.wh, admin_ids=(1,))
        c = self.tool("draft_outflow", product="Ручка", quantity=1, recipient="Самад уста", new_recipient="yes")
        run(ai_confirm.execute(c.drafts[0], T, V.user(Role.ADMIN), self.wh, self.flows(), None, None,
                               V.settings(), bot, repo, debts=self.debts))
        self.assertFalse(run(self.wh.suppressions.is_product_suppressed(self.name)))
        self.assertEqual([d[0] for d in bot.docs], [2])


if __name__ == "__main__":
    unittest.main(argv=sys.argv[:1])
