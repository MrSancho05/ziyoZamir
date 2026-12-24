"""1) «Количество расхода» never shows «536.»; 2) format_qty: 300.0 -> «300», 1.5 -> «1.5»;
3) masters ONLY from Справочник «Мастера» (no «Ответственные», no «Корректировка остатка (±)»);
4) ✅ one update notice per new commit to Admin / Boss, zero on a restart with the same commit.

Run: python tests/test_qty_masters_deploy_notice.py .   (or pytest)"""
import asyncio
import logging
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

REPO = sys.argv[1] if len(sys.argv) > 1 and __import__("os").path.isdir(sys.argv[1] + "/app") else "."
sys.path.insert(0, REPO)
sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_zero_corruption_all_sheets as zc  # noqa: E402
from app.core.permissions import Role  # noqa: E402
from app.services import deploy_notice as DN  # noqa: E402
from app.services import sheets as SH  # noqa: E402
from app.services import warehouse as WH  # noqa: E402
from app.storage.database import Database  # noqa: E402
from app.storage.users import UserRepository  # noqa: E402
from app.utils.formatting import format_qty, to_sheet_qty  # noqa: E402

logging.disable(logging.CRITICAL)
TZ = ZoneInfo("Asia/Tashkent")
run = zc.run


def sheets_render(v, fmt):
    """Google Sheets semantics for the two quantity patterns: «#,##0.##» keeps the decimal point on whole numbers."""
    pattern = (fmt or {}).get("pattern", "")
    if pattern == "#,##0":
        return f"{round(v):,}"
    if pattern == "#,##0.##":
        whole, frac = f"{v:,.2f}".split(".")
        return f"{whole}.{frac.rstrip('0')}"          # 536 -> «536.»  (the production bug)
    raise AssertionError(f"unexpected qty format {fmt}")


# ============================== 2) format_qty ==============================
class FormatQty(unittest.TestCase):
    def test_whole_and_fractional(self):
        self.assertEqual([format_qty(x) for x in (300.0, 1.0, 536.0, 100.0, 0.0, 300, "300.0")],
                         ["300", "1", "536", "100", "0", "300", "300"])
        self.assertEqual([format_qty(x) for x in (1.5, 2.25, 0.125, "1,5")], ["1.5", "2.25", "0.125", "1.5"])
        for x in (300.0, 1.0, 536.0, 1348.0, 75.0):
            s = format_qty(x)
            self.assertFalse(s.endswith(".") or s.endswith(".0"), s)
        self.assertEqual(format_qty(1348.0, ","), "1,348")
        self.assertEqual(format_qty(12500.0, " "), "12 500")
        self.assertEqual(to_sheet_qty(300.0), 300)
        self.assertIsInstance(to_sheet_qty(300.0), int)
        self.assertEqual(to_sheet_qty(1.5), 1.5)
        self.assertEqual(WH.num_out(300.0), 300)
        self.assertIsInstance(WH.num_out(300.0), int)

    def test_every_qty_helper_uses_it(self):
        from app.handlers import ai_confirm, fallback, history, master
        from app.handlers import warehouse as hw
        from app.services import ai_agent, boss_reports, cascade, digest, notices
        for fn in (ai_confirm._n, fallback._n, history._n, hw._n, ai_agent._n, cascade._n, master._qty,
                   notices.qty, boss_reports._q if hasattr(boss_reports, "_q") else ai_agent._n):
            self.assertEqual(fn(300.0), "300", fn)
            self.assertEqual(fn(1.5), "1.5", fn)
        self.assertEqual(digest.__dict__.get("_q", ai_agent._n)(300.0), "300")

    def test_recipient_prompt_has_no_dot_zero(self):
        from app.handlers import ai_confirm
        from app.locales.texts import get_texts
        t = get_texts("uz")
        sent = []

        class Msg:
            async def answer(self, text, reply_markup=None, **kw):
                sent.append(text)
        pk = {"kind": "recipient", "tool": "draft_outflow", "param": "recipient",
              "args": {"product": "Петля прямая", "quantity": 300.0}, "options": ["Шавкат уста", "Самат уста"]}
        run(ai_confirm.send_picks(Msg(), t, 1, [pk]))
        self.assertIn("× 300 — kimga berildi?", sent[0])
        self.assertNotIn("300.0", sent[0])


# ============================== 1) Sheets quantity format ==============================
class SheetQtyFormat(unittest.TestCase):
    HEAD = ["Дата", "Наименование товара", "Количество расхода", "Заказ / Цех / На какое изделие", "Ответственный"]
    QTYS = [536, 598, 1348, 200, 1, 100, 52, 75, 1.5]

    def book(self):
        b = zc.Book()
        rows = [self.HEAD] + [["2026-12-1%d" % (i % 9), f"Tovar {i}", q, "", "Шавкат уста"]
                              for i, q in enumerate(self.QTYS)]
        b.seed("Расход 2026", rows)
        b.rule(b.tabs["Расход 2026"].id, 1, 1000, 2, 3, {"type": "NUMBER", "pattern": "#,##0.##"})   # legacy
        return b

    def test_pattern_constant(self):
        self.assertEqual(SH.QTY_PATTERN, "#,##0")
        self.assertEqual(SH.FORMATS[SH.QTY], {"type": "NUMBER", "pattern": "#,##0"})
        self.assertNotIn(".", SH.QTY_PATTERN)

    def test_existing_cells_reformatted_without_trailing_dot(self):
        b = self.book()
        tab = b.tabs["Расход 2026"]
        self.assertEqual(sheets_render(536, b.cell_fmt(tab.id, 1, 2)), "536.")           # the bug, before
        client = SH.SheetsClient.from_spreadsheet(b, TZ)
        run(SH.enforce_all_sheets_column_formats(client))
        shown = [sheets_render(tab.render(r, 2, "UNFORMATTED"), b.cell_fmt(tab.id, r, 2))
                 for r in range(1, len(self.QTYS) + 1)]
        self.assertEqual(shown, ["536", "598", "1,348", "200", "1", "100", "52", "75", "1.5"])
        for s in shown:
            self.assertFalse(s.endswith("."), s)
        # values are untouched
        self.assertEqual([tab.render(r, 2, "UNFORMATTED") for r in range(1, len(self.QTYS) + 1)], self.QTYS)

    def test_new_rows_whole_and_fractional(self):
        b = self.book()
        tab = b.tabs["Расход 2026"]
        client = SH.SheetsClient.from_spreadsheet(b, TZ)
        run(SH.enforce_all_sheets_column_formats(client))
        n = len(self.QTYS) + 2

        def append(r, q):
            ws = client.spreadsheet.worksheet("Расход 2026")
            ws.update([["2026-12-18", "Петля прямая", to_sheet_qty(q), "", "Самат уста"]], f"A{r}:E{r}",
                      value_input_option="USER_ENTERED")
        run(client.run(append, n, 300.0))
        run(client.run(append, n + 1, 2.25))
        self.assertEqual(tab.render(n - 1, 2, "UNFORMATTED"), 300)
        self.assertEqual(sheets_render(300, b.cell_fmt(tab.id, n - 1, 2)), "300")
        self.assertEqual(sheets_render(2.25, b.cell_fmt(tab.id, n, 2)), "2.25")
        self.assertEqual(sheets_render(536, b.cell_fmt(tab.id, 1, 2)), "536")             # overlays survive
        self.assertEqual(sheets_render(1.5, b.cell_fmt(tab.id, len(self.QTYS), 2)), "1.5")

    def test_format_requests_unit(self):
        values = [self.HEAD] + [["", "x", q, "", ""] for q in (536, 1.5, 2.25, 7)]
        s = SH.build_schema("Расход 2026", 5, values, 1000, 5)
        reqs = SH.format_requests(s)
        qty = [r["repeatCell"] for r in reqs if r["repeatCell"]["range"]["startColumnIndex"] == 2]
        self.assertEqual(qty[0]["cell"]["userEnteredFormat"]["numberFormat"]["pattern"], "#,##0")
        frac = [(r["range"]["startRowIndex"], r["range"]["endRowIndex"]) for r in qty[1:]]
        self.assertEqual(frac, [(2, 4)])                                   # 1.5 and 2.25 only, merged
        self.assertTrue(all(r["cell"]["userEnteredFormat"]["numberFormat"]["pattern"] == "#,##0.##"
                            for r in qty[1:]))


# ============================== 3) masters loader ==============================
DIRECTORY = [
    ["Ед. изм.", "Мастера", "Ответственные", "Наименование товара", "Поставщики"],
    ["шт", "Шавкат уста", "Sanjarbek Bahrombekov", "Петля прямая", "Akfa"],
    ["кг", "Бегзод уста", "XON JANOBLARI", "Шуруп", ""],
    ["м", "Корректировка остатка (-)", "MISHKAT ADMIN", "Кромка", ""],
    ["", "Дилмурод уста", "", "", ""],
    ["", "", "", "", ""],
    ["", "Самат уста", "", "", ""],
    ["", " корректировка остатка (+) ", "", "", ""],
    ["", "Алака", "", "", ""],
    ["", "Sardor", "", "", ""],
    ["", "Шавкат уста", "", "", ""],
    ["", "Ulug'bek", "", "", ""],
]
EXPECTED = ["Шавкат уста", "Бегзод уста", "Дилмурод уста", "Самат уста", "Алака", "Sardor", "Ulug'bek"]
FORBIDDEN = {"Sanjarbek Bahrombekov", "XON JANOBLARI", "MISHKAT ADMIN", "Корректировка остатка (-)",
             "Корректировка остатка (+)"}


class Masters(unittest.TestCase):
    def wh(self):
        w = object.__new__(WH.WarehouseService)
        w.directory_tab = "Справочник"
        w._ws = lambda title: SimpleNamespace(get_all_values=lambda: [list(r) for r in DIRECTORY])
        d = w._read_directory()

        async def directory(kind):
            return d.get(kind, [])
        w.directory = directory
        return w, d

    def test_pure_loader(self):
        self.assertEqual(WH.masters_from_directory(DIRECTORY), EXPECTED)
        self.assertEqual(WH.masters_from_directory([]), [])
        self.assertEqual(WH.masters_from_directory([["Ответственные"], ["MISHKAT ADMIN"]]), [])

    def test_directory_recipient_picker_and_resolver(self):
        w, d = self.wh()
        self.assertEqual(d[WH.MASTER], EXPECTED)
        self.assertEqual(d[WH.RECIPIENT], EXPECTED)
        self.assertEqual(run(w.masters()), EXPECTED)
        self.assertEqual(run(w.known_names(WH.RECIPIENT)), EXPECTED)
        self.assertEqual(run(w.top_names(WH.RECIPIENT, 8)), EXPECTED)            # «kimga berildi?» buttons
        for names in (d[WH.RECIPIENT], run(w.top_names(WH.RECIPIENT, 8)), run(w.known_names(WH.RECIPIENT))):
            self.assertFalse(FORBIDDEN & set(names), names)
            self.assertFalse(any("корректировка" in n.casefold() for n in names))
        self.assertIn("MISHKAT ADMIN", d[WH.RESPONSIBLE])                       # still its own list
        canon, _similar = run(w.resolve_name(WH.RECIPIENT, "MISHKAT ADMIN"))
        self.assertNotEqual(canon, "MISHKAT ADMIN")
        canon, _similar = run(w.resolve_name(WH.RECIPIENT, "Самат уста"))
        self.assertEqual(canon, "Самат уста")


# ============================== 4) deploy notice ==============================
class Bot:
    def __init__(self, blocked=()):
        self.sent, self.blocked = [], set(blocked)

    async def send_message(self, chat_id, text, **kw):
        if chat_id in self.blocked:
            raise RuntimeError("Forbidden: bot was blocked by the user")
        self.sent.append((chat_id, text))


class DeployNotice(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.tmp.name) / "d.db")
        self.repo = UserRepository(self.db)
        for uid, role in ((10, Role.BOSS), (11, Role.WORKER), (12, Role.STOREKEEPER), (13, Role.MASTER)):
            run(self.repo.create_pending(uid, f"U{uid}", None, "uz"))
            run(self.repo.activate(uid, role))
        self.settings = SimpleNamespace(admin_ids=frozenset({1}), timezone=TZ)
        self.now = datetime(2026, 12, 18, 9, 30, tzinfo=TZ)

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def notify(self, bot, sha, subject="Fix qty format"):
        return run(DN.notify_admins_of_update(bot, self.db, self.settings, self.repo, DN.Version(sha, subject),
                                              now=self.now))

    def stored(self):
        row = run(self.db.fetchone("SELECT value FROM kv WHERE key = ?", (DN.KV_KEY,)))
        return row["value"] if row else None

    def test_new_commit_notifies_only_admin_ids_once(self):
        bot = Bot()
        run(self.repo.create_pending(14, "U14", None, "uz"))
        run(self.repo.activate(14, Role.ADMIN))                                # bazadagi admin, ADMIN_IDS da emas
        self.assertEqual(self.notify(bot, "abc1234"), 1)
        self.assertEqual([c for c, _ in bot.sent], [1])     # faqat ADMIN_IDS: boss / sklad / ishchi / usta yo'q
        text = bot.sent[0][1]
        for part in ("✅ <b>Bot muvaffaqiyatli yangilandi!</b>", "🔖 Versiya: <code>abc1234</code>",
                     "📝 O'zgarish: Fix qty format", "🕒 Vaqt: 18.12.2026 09:30"):
            self.assertIn(part, text)
        self.assertEqual(self.stored(), "abc1234")
        # ordinary restart with the same commit -> zero notifications
        bot2 = Bot()
        for _ in range(3):
            self.assertEqual(self.notify(bot2, "abc1234"), 0)
        self.assertEqual(bot2.sent, [])
        # next deploy -> one more each
        bot3 = Bot()
        self.assertEqual(self.notify(bot3, "def5678", "Masters only from Мастера <b>"), 1)
        self.assertIn("Masters only from Мастера &lt;b&gt;", bot3.sent[0][1])
        self.assertEqual(self.stored(), "def5678")

    def test_blocked_admin_does_not_break_others(self):
        self.settings.admin_ids = frozenset({1, 2})
        bot = Bot(blocked={1})
        self.assertEqual(self.notify(bot, "abc1234"), 1)
        self.assertEqual([c for c, _ in bot.sent], [2])
        self.assertEqual(self.stored(), "abc1234")

    def test_unknown_version_sends_nothing(self):
        bot = Bot()
        self.assertEqual(self.notify(bot, ""), 0)
        self.assertEqual(bot.sent, [])
        self.assertIsNone(self.stored())

    def test_current_version_from_git_or_fallback(self):
        v = DN.current_version(Path(REPO).resolve())
        self.assertRegex(v.sha, r"^[0-9a-f]{7,}$")
        missing = DN.current_version(Path(self.tmp.name))                       # not a git checkout
        self.assertIsInstance(missing.sha, str)


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]], verbosity=2)
