"""v26: kanonik 66 mahsulot (RU | UZ Lotin | UZ Кирилл), barqaror ID reyestri, Sheets <-> SQLite <-> bot <->
Dashboard <-> PDF nom sinxroni, til qulfi. unittest; `python test_v26.py <repo>`."""
import asyncio
import copy
import sys
import tempfile
import unittest
from pathlib import Path
from zoneinfo import ZoneInfo

REPO = sys.argv[1] if len(sys.argv) > 1 and __import__("os").path.isdir(sys.argv[1] + "/app") else "."
sys.path.insert(0, REPO)
from gspread.exceptions import WorksheetNotFound  # noqa: E402
from gspread.utils import a1_to_rowcol  # noqa: E402

import app.handlers  # noqa: E402,F401
from app.services import cache_bus, sheet_sync  # noqa: E402
from app.services import web_server as WS  # noqa: E402
from app.services.i18n_names import localize_product_name, set_name_overrides  # noqa: E402
from app.services.product_catalog import (CANON, KV, MIGRATION_KEY, ProductRegistry, match_canon,  # noqa: E402
                                          migrate_catalog)
from app.services.sheet_sync import SheetSync  # noqa: E402
from app.services.warehouse import LanguageLockError, WarehouseService, dir_rows  # noqa: E402
from app.storage.database import Database  # noqa: E402
from app.services.reports.pdf import register_fonts  # noqa: E402
register_fonts(Path(REPO) / "assets" / "fonts")

TZ = ZoneInfo("Asia/Tashkent")
RUN = asyncio.new_event_loop()


def run(coro):
    return RUN.run_until_complete(coro)


# ---------------- gspread ga o'xshash xotiradagi jadval ----------------
class FakeWS:
    _ids = 0

    def __init__(self, title, rows):
        FakeWS._ids += 1
        self.id, self.title, self.grid = FakeWS._ids, title, [list(r) for r in rows]

    @property
    def row_count(self):
        return max(len(self.grid), 1000)

    @property
    def col_count(self):
        return max([len(r) for r in self.grid] + [26])

    def add_rows(self, n):
        pass

    def add_cols(self, n):
        pass

    def get_all_values(self, **_):
        w = max([len(r) for r in self.grid] + [0])
        return [[str(c) if c is not None else "" for c in r] + [""] * (w - len(r)) for r in self.grid]

    def _set(self, r, c, v):
        while len(self.grid) < r:
            self.grid.append([])
        row = self.grid[r - 1]
        while len(row) < c:
            row.append("")
        row[c - 1] = v

    def batch_update(self, data, **_):
        for x in data:
            r0, c0 = a1_to_rowcol(x["range"].split(":")[0])
            for i, vals in enumerate(x["values"]):
                for j, v in enumerate(vals):
                    self._set(r0 + i, c0 + j, v)

    def update(self, values=None, range_name=None, **_):
        if isinstance(values, str) and not isinstance(range_name, str):
            values, range_name = range_name, values
        if isinstance(values, str):                            # update(range, values) tartibi
            values, range_name = range_name, values
        self.batch_update([{"range": range_name, "values": values}])

    def col(self, header):
        h = next(i for i, r in enumerate(self.grid) if header in r)
        c = self.grid[h].index(header)
        return [r[c] if c < len(r) else "" for r in self.grid[h + 1:]]


class FakeSpreadsheet:
    def __init__(self, tabs):
        self.tabs = tabs

    def worksheet(self, title):
        if title not in self.tabs:
            raise WorksheetNotFound(title)
        return self.tabs[title]

    def batch_update(self, body):
        return {}

    def fetch_sheet_metadata(self, params=None):
        return {"sheets": []}

    def values_batch_get(self, ranges):
        return {"valueRanges": [{"values": self.worksheet(r.strip("'")).get_all_values()} for r in ranges]}


class FakeSheets:
    def __init__(self, ss):
        self.spreadsheet = ss

    async def run(self, fn, *a, **kw):
        return fn(*a, **kw)

    def year_title(self, base, year=None):
        return f"{base} 2026" if f"{base} 2026" in self.spreadsheet.tabs else base


DIR_H = ["Ед. изм.", "Мастера", "Ответственные", "Наименование товара (RU)", "Наименование (UZ Lotin)",
         "Наименование (UZ Кирилл)", "Поставщики"]
INV_H = ["Наименование товара", "Категория", "Ед. изм.", "Остаток на складе", "Средняя цена (сум)", "Мин. остаток",
         "Статус", "Сумма остатка (сум)"]
LEGACY = ["Ручка 128мм ", "Кромка 1x19", "Пена монтажная Титан", "Перчатки", "  Крючок", "Саморезы 30 мм",
          "Клей ПВА (850 гр)", "Клей ПВА 850гр", "Салазки 40", "ДСП белый"]


def build():
    inv = [INV_H] + [[n, "Фурнитура", "шт", 10 + i, 1000, 5, "", 0] for i, n in enumerate(LEGACY)]
    d = [DIR_H] + [["шт" if i == 0 else "", "Самад уста" if i == 0 else "", "", n, "", "", ""]
                   for i, n in enumerate(LEGACY)]
    inflow = [["Дата", "Наименование товара", "Ед. изм.", "Количество", "Цена за ед. (сум)", "Общая сумма (сум)",
               "Поставщик / Примечание"],
              ["2026-11-02", "ручка 128 мм", "шт", 5, 1000, 5000, "Akfa"],
              ["2026-11-03", "Кромка 1х19", "м", 50, 300, 15000, "Akfa"],
              ["2026-11-04", "Крючок", "шт", 3, 500, 1500, "Akfa"]]
    outflow = [["Дата", "Наименование товара", "Количество расхода", "Заказ / Цех / На какое изделие", "Ответственный",
                "Сумма расхода (сум)"],
               ["2026-11-05", "Крючок", 1, "Шкаф", "Самад уста", 500]]
    debts = [["Дата", "Магазин", "Описание", "Покупка", "Оплата"], ["2026-11-02", "Akfa", "Кромка 1x19", 15000, 0],
             ["2026-11-04", "Akfa", "Крючок", 1500, 0]]
    tabs = {"Остатки и Расходы 2026": inv, "Справочник": d, "Приход 2026": inflow, "Расход 2026": outflow,
            "Долги магазинам 2026": debts}
    ss = FakeSpreadsheet({t: FakeWS(t, rows) for t, rows in tabs.items()})
    wh = WarehouseService(FakeSheets(ss), "Остатки и Расходы", "Приход", "Расход", "Справочник", TZ)

    class Debts:
        ledger_tab = "Долги магазинам 2026"
        renamed = []

        async def rename_description(self, old, new):
            self.renamed.append((old, new))
            return 0
    wh.debts = Debts()
    return ss, wh


class Env:
    """Bitta umumiy muhit: migratsiya bir marta, keyin testlar ketma-ket."""
    db = None


def setUpModule():
    Env.db = Database(Path(tempfile.mkdtemp()) / "t.db")
    Env.ss, Env.wh = build()
    Env.wh.registry = ProductRegistry(Env.db)
    Env.kv = KV(Env.db)
    # eski nomli SQLite yozuvlari (flow_rows, unpriced_items, new_products, snapshot, hisobot keshi)
    db = Env.db
    run(db.execute("INSERT INTO flow_rows (day, sheet, label, qty, amount) VALUES ('2026-11-02','inflow','ручка 128 мм',5,5000)"))
    run(db.execute("INSERT INTO flow_rows (day, sheet, label, qty, amount) VALUES ('2026-11-04','inflow','Крючок',3,1500)"))
    run(db.execute("INSERT INTO unpriced_items (product_name, qty, entry_date, created_at) VALUES ('Крючок',1,'2026-11-04',0)"))
    run(db.execute("INSERT INTO new_products (created_at, day, name) VALUES (0,'2026-11-04','Крючок')"))
    run(db.execute("INSERT INTO flow_snapshots (sheet, day, hash, rows_json) VALUES ('in','2026-11-04','h', ?)",
                   ('[["2026-11-04", "Крючок", "шт", "3"]]',)))
    run(db.execute("INSERT INTO report_cache (kind, report_key, lang, payload) VALUES ('w','k','uz','Крючок')"))
    Env.res = run(migrate_catalog(Env.wh, Env.wh.registry, Env.kv))


def tearDownModule():
    Env.db.close()


def names_everywhere(ss, name):
    """Bu nom (aniq matn) qaysi varaq kataklarida bor."""
    out = {}
    for t, ws in ss.tabs.items():
        n = sum(1 for r in ws.grid for c in r if isinstance(c, str) and c == name)
        if n:
            out[t] = n
    return out


class T1Catalog(unittest.TestCase):
    def test_66_unique_and_matchable(self):
        self.assertEqual(len(CANON), 66)
        for col in range(3):
            self.assertEqual(len({c[col] for c in CANON}), 66)
        for i, names in enumerate(CANON):
            for n in names:
                self.assertEqual(match_canon(n), i, n)

    def test_legacy_aliases_map_to_existing_items(self):
        from app.services.product_catalog import ALIASES
        self.assertEqual(len(CANON), 66)
        self.assertEqual(len(ALIASES), 10)
        for legacy, target in ALIASES.items():
            i = match_canon(legacy)
            self.assertIsNotNone(i, legacy)
            self.assertEqual(CANON[i][0], target, legacy)
        self.assertEqual(CANON[match_canon("Ролик мебельный с тормозом")][1:], ("Rolik tormozli", "Ролик тормозли"))
        self.assertEqual(CANON[match_canon("Гвозди строительные")][1:], ("Mix", "Мих"))
        self.assertEqual(CANON[match_canon("Маска защитная KN95")][1:], ("Himoya niqobi", "Ҳимоя ниқоби"))
        self.assertIsNone(match_canon("Ножка мебельная 30 см"))
        self.assertFalse(any(c[0] == "Ножка мебельная 30 см" for c in CANON))

    def test_language_lock_on_canon(self):
        from app.services.i18n_names import script_conflict
        for ru, uz, cy in CANON:
            self.assertFalse(script_conflict(ru, "ru"), ru)
            self.assertFalse(script_conflict(uz, "uz"), uz)
            self.assertFalse(script_conflict(cy, "cyrl"), cy)

    def test_fuzzy_is_conservative(self):
        self.assertIsNone(match_canon("Салазки 40"))            # «Салязка 40» yoki «Салазки 40 см» — noaniq
        self.assertIsNone(match_canon("ДСП белый"))
        self.assertIsNone(match_canon("Ручка 129 мм"))          # raqam boshqa — hech qachon
        self.assertEqual(CANON[match_canon("Ручка 128мм ")][0], "Ручка 128 мм")
        self.assertEqual(CANON[match_canon("Кромка 1х19")][0], "Кромка 1×19")


class T2Migration(unittest.TestCase):
    def test_all_66_in_directory_three_languages(self):
        rows = dir_rows(Env.ss.tabs["Справочник"].get_all_values())
        trip = {(ru, uz, cy) for _r, ru, uz, cy in rows}
        for c in CANON:
            self.assertIn(c, trip, c)
        rus = [ru for _r, ru, _u, _c in rows]
        for c in CANON:
            self.assertEqual(rus.count(c[0]), 1, c[0])          # dublikat yo'q

    def test_legacy_renamed_in_all_operational_tabs(self):
        inv = Env.ss.tabs["Остатки и Расходы 2026"].col("Наименование товара")
        self.assertIn("Ручка 128 мм", inv)
        self.assertIn("Кромка 1×19", inv)
        self.assertIn("Пена монтажная «Титан»", inv)
        self.assertIn("Крючок", inv)                             # bo'shliqlar tozalandi
        self.assertIn("Саморез 30 мм", inv)
        self.assertEqual(Env.ss.tabs["Приход 2026"].col("Наименование товара")[:2], ["Ручка 128 мм", "Кромка 1×19"])
        self.assertIn("Кромка 1×19", Env.ss.tabs["Долги магазинам 2026"].col("Описание"))
        for legacy in ("Ручка 128мм ", "Кромка 1x19", "Пена монтажная Титан", "  Крючок", "ручка 128 мм"):
            self.assertEqual(names_everywhere(Env.ss, legacy), {}, legacy)
        # stok yo'qolmadi (qator va qiymat saqlangan)
        grid = Env.ss.tabs["Остатки и Расходы 2026"].grid
        self.assertEqual(next(r for r in grid if r[0] == "Ручка 128 мм")[3], 10)

    def test_conflicts_and_unmatched_left_untouched(self):
        self.assertIn("Клей ПВА (850 гр)", Env.res["conflicts"])
        inv = Env.ss.tabs["Остатки и Расходы 2026"].col("Наименование товара")
        self.assertIn("Клей ПВА 850гр", inv)                     # ikki qator birlashtirilmadi (qoldiq ikki marta emas)
        self.assertIn("Салазки 40", Env.res["unmatched"])
        self.assertIn("ДСП белый", inv)

    def test_sqlite_has_no_stale_names(self):
        db = Env.db
        labels = [r["label"] for r in run(db.fetchall("SELECT label FROM flow_rows"))]
        self.assertEqual(sorted(labels), ["Крючок", "Ручка 128 мм"])
        reg = run(Env.wh.registry.all())
        by_ru = {r["ru"]: r for r in reg}
        for ru, uz, cy in CANON:
            self.assertIn(ru, by_ru)
            self.assertEqual((by_ru[ru]["uz"], by_ru[ru]["cyrl"]), (uz, cy), ru)
        self.assertEqual(len({r["id"] for r in reg}), len(reg))
        for legacy in ("Ручка 128мм", "Кромка 1x19", "Пена монтажная Титан"):
            self.assertIsNone(run(Env.wh.registry.get(legacy)), legacy)

    def test_migration_runs_once(self):
        self.assertTrue(run(Env.kv.get(MIGRATION_KEY)))
        self.assertEqual(run(migrate_catalog(Env.wh, Env.wh.registry, Env.kv)), {"skipped": True})

    def test_memory_overrides_match_canon(self):
        run(Env.wh.directory("product"))
        for ru, uz, cy in CANON:
            self.assertEqual(localize_product_name(ru, "uz"), uz)
            self.assertEqual(localize_product_name(ru, "cyrl"), cy)
            self.assertEqual(localize_product_name(ru, "ru"), ru)


class T3SheetsToEverywhere(unittest.TestCase):
    def test_manual_rename_in_sheet_propagates(self):
        wh, ss = Env.wh, Env.ss
        sync = SheetSync(wh)
        sheet_sync.install(sync)
        try:
            run(sync.check())                                     # boshlang'ich holat
            old_id = run(wh.registry.get("Перчатки"))["id"]
            run(wh.catalog())                                     # keshni to'ldiramiz (eskirgan nom shu yerda qolmasin)
            d = ss.tabs["Справочник"]
            r = next(i for i, row in enumerate(d.grid) if len(row) > 3 and row[3] == "Перчатки")
            d.grid[r][3] = "Перчатки рабочие"                    # ✍️ Google Sheets da qo'lda
            self.assertTrue(run(sync.check()))
            self.assertEqual(names_everywhere(ss, "Перчатки"), {})
            self.assertIn("Перчатки рабочие", ss.tabs["Остатки и Расходы 2026"].col("Наименование товара"))
            self.assertEqual(run(wh.registry.get("Перчатки рабочие"))["id"], old_id)      # ID o'zgarmadi
            names = [p.name for p in run(wh.catalog())]
            self.assertIn("Перчатки рабочие", names)
            self.assertNotIn("Перчатки", names)
            # 🌐 UZ Lotin ustuni Sheets da o'zgartirildi -> bot / AI darhol
            r = next(i for i, row in enumerate(d.grid) if len(row) > 3 and row[3] == "Ручка 128 мм")
            d.grid[r][4] = "Ruchka 128 mm (oq)"
            run(sync.check())
            self.assertEqual(localize_product_name("Ручка 128 мм", "uz"), "Ruchka 128 mm (oq)")
            self.assertEqual(run(wh.registry.get("Ручка 128 мм"))["uz"], "Ruchka 128 mm (oq)")
            # 📊 Dashboard + 📄 PDF qatorlari
            dash = dashboard_names(wh, "ru")
            self.assertIn("Перчатки рабочие", dash)
            self.assertNotIn("Перчатки", dash)
            self.assertIn("Ruchka 128 mm (oq)", dashboard_names(wh, "uz"))
            self.assertIn("Перчатки рабочие", pdf_names(wh, "ru"))
        finally:
            sheet_sync.install(None)

    def test_interval_is_3s(self):
        self.assertLessEqual(sheet_sync.INTERVAL, 3.0)
        self.assertLessEqual(sheet_sync.FRESH_TTL, 3.0)


class T4BotToEverywhere(unittest.TestCase):
    def test_bot_rename_propagates(self):
        wh, ss = Env.wh, Env.ss
        rid = run(wh.registry.get("Крючок"))["id"]
        run(wh.catalog())
        run(wh.rename_product("Крючок", "Крючок двойной", lang="ru"))
        self.assertEqual(names_everywhere(ss, "Крючок"), {})
        for tab in ("Остатки и Расходы 2026", "Приход 2026", "Расход 2026", "Справочник", "Долги магазинам 2026"):
            self.assertIn(tab, names_everywhere(ss, "Крючок двойной"), tab)
        self.assertEqual(run(wh.registry.get("Крючок двойной"))["id"], rid)
        db = Env.db
        self.assertIn("Крючок двойной", [r["label"] for r in run(db.fetchall("SELECT label FROM flow_rows"))])
        self.assertEqual([r["product_name"] for r in run(db.fetchall("SELECT product_name FROM unpriced_items"))],
                         ["Крючок двойной"])
        self.assertEqual([r["name"] for r in run(db.fetchall("SELECT name FROM new_products"))], ["Крючок двойной"])
        self.assertIn("Крючок двойной", run(db.fetchone("SELECT rows_json FROM flow_snapshots"))["rows_json"])
        self.assertIsNone(run(db.fetchone("SELECT * FROM report_cache")))            # eski matnli kesh o'chirildi
        self.assertIn("Крючок двойной", [p.name for p in run(wh.catalog())])     # kutmasdan
        self.assertIn("Крючок двойной", dashboard_names(wh, "ru"))
        self.assertIn("Крючок двойной", pdf_names(wh, "ru"))
        self.assertIn(("Крючок", "Крючок двойной"), wh.debts.renamed)

    def test_bot_local_name_only_own_column(self):
        wh = Env.wh
        run(wh.set_localized_name("Луза", "uz", "Luza katta"))
        row = next(r for r in dir_rows(Env.ss.tabs["Справочник"].get_all_values()) if r[1] == "Луза")
        self.assertEqual(row[1:], ("Луза", "Luza katta", "Луза"))
        self.assertEqual(localize_product_name("Луза", "uz"), "Luza katta")
        self.assertEqual(run(wh.registry.get("Луза"))["uz"], "Luza katta")


class T5LanguageLock(unittest.TestCase):
    def test_lock(self):
        wh = Env.wh
        before = copy.deepcopy(Env.ss.tabs["Справочник"].grid)
        with self.assertRaises(LanguageLockError):
            run(wh.rename_product("Пилка", "Pilka", lang="uz"))            # uz foydalanuvchi RU nomni o'zgartira olmaydi
        with self.assertRaises(LanguageLockError):
            run(wh.set_localized_name("Пилка", "uz", "Пилка янги"))        # uz ustuniga kirill
        with self.assertRaises(LanguageLockError):
            run(wh.set_localized_name("Пилка", "cyrl", "Pilka yangi"))     # кирилл ustuniga lotin
        with self.assertRaises(LanguageLockError):
            run(wh.set_localized_name("Пилка", "ru", "Qo'lqop"))           # RU ga o'zbek lotin
        self.assertEqual(Env.ss.tabs["Справочник"].grid, before)          # hech narsa yozilmadi


def dashboard_names(wh, lang):
    class Shop:
        async def period_stats(self, s, e):
            from app.services.shop_grid import ShopStats
            return ShopStats(total=0, per_day={}, missing=[], months_missing=[])

    class Flows:
        async def rows(self, *a):
            return []

        async def preview(self, d):
            return {}

        async def summary(self, *a):
            return {}

    class Att:
        async def period_stats(self, s, e):
            from app.services.attendance_grid import PeriodStats
            return PeriodStats(workers=[], recorded_days=0, work_days=0, missing=[], unrecorded=[])
    svc = WS.DashboardService(Shop(), Flows(), Att(), wh, TZ)
    cache_bus.register(svc.clear)
    d = run(svc.raw("m", 0, 0))
    return [x["name"] for x in svc.render(d, lang, 0)["warehouse"]]


def pdf_names(wh, lang):
    from app.locales.texts import get_texts
    from app.models import DeficitItem
    from app.services.reports.deficit_report import build_pdf, build_rows
    cat = run(wh.catalog())
    rows = build_rows([DeficitItem(p.name, 1, 99) for p in cat], cat, lang)
    pdf = build_pdf(rows, get_texts(lang), "Test", TZ)
    assert pdf[:4] == b"%PDF"
    return [r.name for r in rows]


if __name__ == "__main__":
    import logging
    logging.disable(logging.CRITICAL)
    set_name_overrides({})
    prog = unittest.main(argv=[sys.argv[0], "-v"], exit=False)
    r = prog.result
    print(f"test_v26 {'OK' if r.wasSuccessful() else 'FAILED'} ({r.testsRun} tests, {len(r.failures)} failures, "
          f"{len(r.errors)} errors)")
    sys.exit(0 if r.wasSuccessful() else 1)
