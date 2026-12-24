"""v48: chiqimdan keyin DARHOL «Tanqis mahsulotlar» PDF — faqat Skladchiga, Admin ga tasdiq.

Soxta Telegram / ombor (haqiqiy jadvalga ulanilmaydi). Run: `python tests/test_v48_low_stock_pdf.py .`"""
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

REPO = sys.argv[1] if len(sys.argv) > 1 and __import__("os").path.isdir(sys.argv[1] + "/app") else "."
sys.path.insert(0, REPO)
sys.path.insert(0, str(Path(__file__).resolve().parent))
import app.handlers  # noqa: E402,F401
import test_v43_sync_voice_dates as V  # noqa: E402

from aiogram.exceptions import TelegramForbiddenError  # noqa: E402

from app.core.permissions import Role  # noqa: E402
from app.handlers import ai_confirm  # noqa: E402
from app.services import test_mode  # noqa: E402
from app.services.reports.pdf import register_fonts  # noqa: E402
from app.services.stock_alerts import StockAlerts  # noqa: E402

run, T = V.run, V.T
TZ = ZoneInfo("Asia/Tashkent")
register_fonts(Path(REPO) / "assets" / "fonts")


def product(name, stock, norm, unit="шт"):
    return SimpleNamespace(name=name, stock=stock, min_stock=norm, unit=unit, category="",
                           is_low=norm > 0 and stock <= norm)


def u(uid, role, name="", lang="uz", active=True):
    return SimpleNamespace(id=uid, role=role, full_name=name or f"u{uid}", lang=lang, is_active=active)


class Bot:
    def __init__(self, fail=()):
        self.docs, self.msgs, self.fail = [], [], set(fail)

    async def send_document(self, uid, document, caption="", **_):
        if uid in self.fail:
            raise TelegramForbiddenError(method=None, message="bot was blocked by the user")
        self.docs.append((uid, document.data, caption, document.filename))

    async def send_message(self, uid, text, **_):
        self.msgs.append((uid, text))


class Repo:
    def __init__(self, *users):
        self.users = users

    async def list_by_role(self, role):
        return [x for x in self.users if x.role == role]


ADMIN, KEEPER, BOSS, MASTER = u(1, Role.ADMIN), u(2, Role.STOREKEEPER, "Sklad"), u(3, Role.BOSS), u(4, Role.MASTER)


def alerts(catalog, bot, *users, admin_ids=(1,)):
    async def read(force=False):
        return catalog
    return StockAlerts(bot, Repo(*(users or (ADMIN, KEEPER, BOSS, MASTER))), TZ,
                       warehouse=SimpleNamespace(catalog=read), admin_ids=admin_ids)


CATALOG = [product("Ручка 128 мм", 3, 10), product("Скоба F15", 0, 5, "пачка"), product("Клей", 50, 10, "кг"),
           product("Петля прямая", 9, 10)]


def setUpModule():
    global _was
    _was, test_mode._on = test_mode._on, False               # production: go_live()


def tearDownModule():
    test_mode._on = _was


class Immediate(unittest.TestCase):
    def test_one_item_goes_to_storekeeper_only_and_admin_is_told(self):
        bot = Bot()
        self.assertEqual(run(alerts(CATALOG, bot).immediate(["Ручка 128 мм"], actor=BOSS)), 1)
        (uid, data, caption, filename), = bot.docs
        self.assertEqual((uid, filename), (2, "tanqis_mahsulotlar.pdf"))
        self.assertIn("Oxirgi chiqim: Ruchka 128 mm (qoldi: 3 dona / norma: 10 dona)", caption)
        self.assertTrue(data.startswith(b"%PDF"))
        admin = [m for i, m in bot.msgs if i == 1]
        self.assertEqual(len(admin), 1)
        self.assertIn("Tanqis mahsulotlar PDF hisoboti Skladchiga yetkazildi.", admin[0])
        self.assertIn("Jami tanqis: 3 ta · Tugagan: 1 ta", admin[0])
        if shutil.which("pdftotext"):
            with tempfile.NamedTemporaryFile(suffix=".pdf") as f:
                f.write(data)
                f.flush()
                text = subprocess.run(["pdftotext", "-layout", f.name, "-"], capture_output=True, text=True).stdout
            for want in ("Tanqis mahsulotlar ro'yxati", "Ruchka 128 mm", "Skoba F15", "3 dona", "10 dona", "7 dona",
                         "0 pachka", "TUGAGAN", "TANQIS", "Jami tanqis: 3 ta"):
                self.assertIn(want, text)
            self.assertNotIn("Kley", text)
            self.assertLess(text.index("Ruchka 128 mm"), text.index("Skoba F15"))     # hozirgina tushgan birinchi

    def test_already_low_item_dropping_again_alerts_again(self):
        bot = Bot()
        a = alerts([product("Ручка 128 мм", 3, 10)], bot)
        run(a.immediate(["Ручка 128 мм"]))
        a._wh.catalog = alerts([product("Ручка 128 мм", 0, 10)], bot)._wh.catalog
        run(a.immediate(["Ручка 128 мм"]))
        self.assertEqual(len(bot.docs), 2)
        self.assertIn("qoldi: 0 dona", bot.docs[1][2])

    def test_above_norm_sends_nothing(self):
        bot = Bot()
        run(alerts(CATALOG, bot).immediate(["Клей"], actor=BOSS))
        self.assertEqual((bot.docs, bot.msgs), ([], []))

    def test_zero_stock_without_norm_alerts(self):
        bot = Bot()
        run(alerts([product("Клей", 0, 0)], bot).immediate(["Клей"]))
        self.assertEqual(len(bot.docs), 1)

    def test_no_storekeeper_admin_gets_reason_and_fallback_pdf(self):
        bot = Bot()
        run(alerts(CATALOG, bot, ADMIN, u(2, Role.STOREKEEPER, active=False)).immediate(["Ручка 128 мм"]))
        (uid, _data, caption, _n), = bot.docs
        self.assertEqual(uid, 1)
        self.assertIn(T["cr_no_keeper"], caption)

    def test_blocked_storekeeper_admin_gets_reason_and_fallback_pdf(self):
        bot = Bot(fail={2})
        run(alerts(CATALOG, bot).immediate(["Ручка 128 мм"]))
        (uid, _data, caption, _n), = bot.docs
        self.assertEqual(uid, 1)
        self.assertIn("bot was blocked by the user", caption)

    def test_admin_who_is_the_storekeeper_is_not_told_twice(self):
        bot = Bot()
        run(alerts(CATALOG, bot, KEEPER, admin_ids=(2,)).immediate(["Ручка 128 мм"]))
        self.assertEqual((len(bot.docs), bot.msgs), (1, []))


class OutflowFlow(V.Base):
    """Tasdiqlangan 📤 Chiqim: yoziladi va darhol PDF; Telegram xatosi chiqimni bekor qilmaydi."""

    def setUp(self):
        super().setUp()
        grid = V.Z.tab(self.book, "Остатки и Расходы").grid
        ws = self.book.worksheet(V.Z.tab(self.book, "Остатки и Расходы").title)
        row = next(i for i, r in enumerate(grid) if r and str(r[0]) == "Ручка")
        ws.put(row, 5, 50, True)                             # Мин. остаток > qoldiq
        self.wh.invalidate()

    def outflow(self, bot):
        self.wh.stock_alerts = StockAlerts(bot, Repo(ADMIN, KEEPER), TZ, warehouse=self.wh, admin_ids=(1,))
        c = self.tool("draft_outflow", product="Ручка", quantity=1, recipient="Самад уста", new_recipient="yes")
        before = len(run(self.wh.flow_entries("out", "", None, limit=500)))
        run(ai_confirm.execute(c.drafts[0], T, V.user(Role.ADMIN), self.wh, self.flows(), None, None,
                               V.settings(), bot, Repo(ADMIN, KEEPER), debts=self.debts))
        self.assertEqual(len(run(self.wh.flow_entries("out", "", None, limit=500))), before + 1)

    def test_outflow_sends_pdf_at_once(self):
        bot = Bot()
        self.outflow(bot)
        self.assertEqual([d[0] for d in bot.docs], [2])

    def test_delivery_failure_keeps_the_outflow(self):
        bot = Bot(fail={1, 2})
        self.outflow(bot)
        self.assertTrue(any(i == 1 and "Skladchiga yetmadi" in m for i, m in bot.msgs))


if __name__ == "__main__":
    unittest.main(argv=sys.argv[:1])
