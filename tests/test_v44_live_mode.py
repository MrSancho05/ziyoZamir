"""v44: bot jonli rejimda — eski test holati o'chiriladi, /test_mode va tugma foydalanuvchiga yopiq.
Run: `python tests/test_v44_live_mode.py .`"""
import asyncio
import sys
import tempfile
import unittest
from pathlib import Path

REPO = sys.argv[1] if len(sys.argv) > 1 and __import__("os").path.isdir(sys.argv[1] + "/app") else "."
sys.path.insert(0, REPO)
import app.handlers  # noqa: E402,F401

from app.handlers import menus  # noqa: E402
from app.services import notify, test_mode  # noqa: E402
from app.storage.database import Database  # noqa: E402


class Live(unittest.TestCase):
    def test_go_live_overrides_stored_test_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "s.db")

            async def go():
                await test_mode.install(db)              # yangi baza: standart holat saqlanadi
                await test_mode.set_on(True)
                await test_mode.go_live(db)              # qayta ishga tushish
                self.assertFalse(test_mode.is_on())
                self.assertFalse(notify.boss_muted())
                self.assertFalse(await test_mode.install(db))
            try:
                asyncio.run(go())
            finally:
                test_mode._db, test_mode._on = None, False
                db.close()

    def test_no_user_entry_points(self):
        names = {h.callback.__name__ for obs in (menus.router.message, menus.router.callback_query)
                 for h in obs.handlers}
        self.assertFalse(names & {"test_mode_cmd", "test_mode_toggle"})


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]])
