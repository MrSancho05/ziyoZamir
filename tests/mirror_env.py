"""SQLite-first sinov dunyosi: bot_env.World + soxta Google (FakeGoogle) + haqiqiy nusxa, sync_queue va ↩️ Undo."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bot_env import TZ, V, W, World  # noqa: E402
from fake_google import FakeGoogle  # noqa: E402

from app.services import food_tx, undo  # noqa: E402
from app.services.flows import FlowsService  # noqa: E402
from app.services.mirror_tables import Projector  # noqa: E402
from app.services.other_expenses import OtherExpensesService  # noqa: E402
from app.services.sheets import SheetsClient  # noqa: E402
from app.services.shop import ShopService  # noqa: E402
from app.services.supplier_debts import SupplierDebtService  # noqa: E402
from app.services.warehouse import WarehouseService  # noqa: E402
from app.storage.flows_store import FlowStore  # noqa: E402
from app.storage.usage import UsageStore  # noqa: E402

run, TODAY = V.run, V.TODAY


class MirrorWorld(World):
    def setUp(self):
        super().setUp()
        old, g = self.book, FakeGoogle()
        for title, ws in list(old.tabs.items()):
            if title in ("Приход", "Расход", "Справочник"):
                g.seed(title, [list(r) for r in ws.grid if any(str(c or "").strip() for c in r)], table=f"T{len(g.tabs)}")
        # qoldiq — haqiqiy jadvaldagi kabi formula: boshlang'ich + kirim - chiqim
        inv = [list(r) for r in old.tabs["Остатки и Расходы"].grid if any(str(c or "").strip() for c in r)]
        for i, r in enumerate(inv[1:], start=2):
            r[3] = f"={self.stock if r[0] == V.PETLYA else 5}+SUMIF('Приход'!B:B,A{i},'Приход'!D:D)-SUMIF('Расход'!B:B,A{i},'Расход'!C:C)"
        g.seed("Остатки и Расходы", inv, table="Inv")
        g.seed("Магазин 2026", [["Декабрь", ""], ["День", "Цена"]] + [[str(d), ""] for d in range(1, 32)] +
               [["Итог:", "=SUM(B3:B33)"]])
        self.g = g
        cl = self.client = SheetsClient.from_spreadsheet(g, TZ)
        wh = WarehouseService(cl, "Остатки и Расходы", "Приход", "Расход", "Справочник", TZ)
        wh.suppressions, wh.cat_store, wh.product_log = self.wh.suppressions, self.wh.cat_store, None
        self.wh = wh
        self.debts = wh.debts = SupplierDebtService(cl, self.db, TZ)
        self.debts.warehouse, self.debts.retry_delays = wh, (0, 0, 0)
        run(self.debts.ensure_sheets())
        run(self.debts.seed_canonical_stores())
        wh.other = OtherExpensesService(cl, "Прочие расходы", TZ)
        run(wh.other.ensure_sheet())
        self.shop = ShopService(cl, "Магазин {year}", TZ)
        self.fl = FlowsService(cl, FlowStore(self.db), {"inflow": "Приход", "outflow": "Расход"})
        self.agent._wh, self.agent._debts, self.agent._flows = wh, self.debts, self.fl
        for a in ("debts", "warehouse"):
            if hasattr(self.agent, a):
                setattr(self.agent, a, self.debts if a == "debts" else wh)
        self.m = cl.attach(self.db)
        self.m.register(warehouse=wh, debts=self.debts, other=wh.other, shop=self.shop, flows=self.fl)
        self.m.project = Projector(self.db, wh, self.debts, None, wh.other, self.shop)
        assert run(self.m.start())
        wh.usage = UsageStore(self.db)
        self.ledger = wh.food_ledger = self.shop.food_sync = food_tx.FoodLedger(self.db, self.shop, self.debts, TZ)
        undo.install(self.db, 30, warehouse=wh, debts=self.debts, shop=self.shop, attendance=self.attendance,
                     att_store=None, ledger=self.ledger, sheets=cl, flows=self.fl, settings=V.settings())
        self.addCleanup(undo.uninstall)
        self.g.reads = self.g.writes = 0

    def phone(self, role, uid=None, **deps):
        return super().phone(role, uid, **{**dict(sheets=self.client, shop=self.shop, flows=self.fl), **deps})

    # ---- yordamchi ----
    def drain(self):
        ok = run(self.m.drain(20))
        self.assertTrue(ok)
        return self.m.health()

    def stock_of(self, name="Ручка"):
        return run(self.wh.product(name, force=True)).stock

    def remote_rows(self, tab):
        return [r for r in self.g.rows(tab, "FORMATTED")[1:] if any(str(c or "").strip() for c in r)]

    def queue(self, *status):
        rows = self.db.query("SELECT * FROM sync_queue ORDER BY id")
        return [r for r in rows if not status or r["status"] in status]

    def out(self, qty=2, day=None, name="Ручка"):
        from app.services.warehouse import OutflowItem
        it = [OutflowItem(name=name, unit="шт", qty=qty, purpose="Шкаф", recipient="Самад уста", stock_before=0)]
        return run(self.wh.save_outflow(it, day) if day else self.wh.save_outflow(it))

    def inn(self, qty=4, price=2000, day=None, name="Ручка", supplier="Akfa"):
        from app.services.warehouse import InflowItem
        it = [InflowItem(name=name, unit="шт", qty=qty, price=price, supplier=supplier)]
        return run(self.wh.save_inflow(it, day) if day else self.wh.save_inflow(it))
