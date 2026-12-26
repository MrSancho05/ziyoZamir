"""Sinov dunyosi: haqiqiy ombor / qarz / davomat xizmatlari (soxta Google Sheets, vaqtinchalik SQLite) + telefonlar."""
import sys
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_v43_sync_voice_dates as V  # noqa: E402  (REPO yo'lini ham sozlaydi)
import test_v48_low_stock_pdf as L  # noqa: E402
import test_workers_and_future_dates as W  # noqa: E402
from bot_sim import Phone  # noqa: E402

from app.core.permissions import Role  # noqa: E402
from app.services import test_mode  # noqa: E402
from app.services.flows import FlowsService  # noqa: E402
from app.storage.flows_store import FlowStore  # noqa: E402
from app.services.other_expenses import OtherExpensesService  # noqa: E402
from app.services.shop import ShopService  # noqa: E402
from app.storage.attendance_store import AttendanceStore  # noqa: E402
from app.storage.categories import CategoryStore  # noqa: E402
from app.storage.database import Database  # noqa: E402
from app.storage.pending import PendingReports  # noqa: E402
from app.storage.report_cache import ReportCache  # noqa: E402
from app.storage.suppressions import SuppressionStore  # noqa: E402
from app.storage.users import UserRepository  # noqa: E402

TZ = ZoneInfo("Asia/Tashkent")


class World(V.Base):
    """`self.phone(Role.X)` — shu roldagi odamning telefoni; hammasi bitta jadvalga yozadi."""
    stock = 12

    def runTest(self):
        pass

    def setUp(self):
        super().setUp()
        self._mode, test_mode._on = test_mode._on, False
        self.addCleanup(setattr, test_mode, "_on", self._mode)
        self.book.seed("Справочник", [["Ед. изм.", "Мастера", "Ответственные", "Наименование товара", "Поставщики"],
                                      ["шт", "Самад уста", "Ulug'bek", "Ручка", "Akfa"], ["кг", "Анвар уста", "", "", ""]])
        self.db = Database(Path(self.tmp.name) / "world.sqlite3")
        self.addCleanup(self.db.close)
        self.repo = UserRepository(self.db)
        self.wh.suppressions, self.wh.cat_store = SuppressionStore(self.db), CategoryStore(self.db)
        V.run(self.wh.cat_store.ensure_seeded())
        self.wh.other = OtherExpensesService(self.client, "Прочие расходы", TZ)
        self.agent._flows = FlowsService(self.client, FlowStore(self.db), {"inflow": "Приход", "outflow": "Расход"})
        self.attendance, _ws = W.service()

        async def records():
            return [{"Наименование товара": p.name, "Мин. остаток": 0, "Остаток на складе": p.stock} for p in await self.wh.catalog()]
        self.sheets = SimpleNamespace(get_records=records)

    def phone(self, role, uid=None, **deps):
        uid = uid or 10 + list(Role).index(role)
        u = SimpleNamespace(**{**vars(V.user(role, uid)), "real_role": role, "display": "Test"})
        base = dict(warehouse=self.wh, flows=self.flows(), settings=SimpleNamespace(
            **{**vars(V.settings()), "page_size": 10}), debts=self.debts, ai_agent=self.agent, repo=self.repo,
            attendance=self.attendance, shop=ShopService(self.client, "Магазин {year}", TZ), sheets=self.sheets,
            pending=PendingReports(self.db), att_store=AttendanceStore(self.db), report_cache=ReportCache(self.db),
            audit=None)
        return Phone(u, V.run, **{**base, **deps})
