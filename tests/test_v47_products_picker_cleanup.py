"""v47: «Статус» ustuni turi, ustalarni tozalash, tutqich / skoba normalizatsiyasi, «Qaysi birini nazarda
tutdingiz?» tugmalari, nojka / shpingalet, yangi tovar + kirim bitta tasdiqda.

Soxta Google Sheets / Telegram (haqiqiy jadvalga ulanilmaydi).
Run: `python tests/test_v47_products_picker_cleanup.py .`"""
import random
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

REPO = sys.argv[1] if len(sys.argv) > 1 and __import__("os").path.isdir(sys.argv[1] + "/app") else "."
sys.path.insert(0, REPO)
sys.path.insert(0, str(Path(__file__).resolve().parent))
import app.handlers  # noqa: E402,F401
import test_catalog_sync as C  # noqa: E402
import test_v43_sync_voice_dates as V  # noqa: E402

from app.handlers import ai_confirm  # noqa: E402
from app.keyboards.callbacks import AiPayCb, AiPickCb  # noqa: E402
from app.services import data_fix, product_query as PQ  # noqa: E402
from app.services.credit_inflow import match  # noqa: E402

run, Z, T, user = V.run, V.Z, V.T, V.user
HANDLES = ["Ручка пятак", "Ручка 128 мм", "Ручка 160 мм", "Ручка 192 мм"]
STAPLES = ["Скоба F15", "Скоба F25", "Скоба F30", "Скоба J10 (0.6)", "Скоба J10 (0.8)", "Скоба J10 (10)",
           "Скоба невидимка", "Скоба G1010"]


class Names(unittest.TestCase):
    def test_handle_sizes_only_for_handles(self):
        for q, want in (("12.8 lik ruchka", "128"), ("ruchka 12,8", "128"), ("16 lik ruchka", "160"),
                        ("19 lik ruchka", "192"), ("19.2 lik ruchka", "192"), ("ручка 9,6", "96")):
            self.assertEqual(PQ.normalize_query(q).split()[-1], want, q)
        self.assertEqual(PQ.normalize_query("Samadga 16 dona ruchka"), "Samadga 16 dona ruchka")
        self.assertIn("32 000 so'm", PQ.normalize_query("ruchka 32 000 so'm"))
        self.assertEqual(PQ.normalize_query("samorez 16"), "samorez 16")

    def test_staple_codes(self):
        self.assertEqual(PQ.normalize_query("ef 15 skoba"), "F15 skoba")
        self.assertEqual(PQ.normalize_query("g 10 10"), "G1010")
        self.assertEqual(PQ.normalize_query("ji 10-10 skoba"), "G1010 skoba")
        self.assertEqual(PQ.staple_code("Скоба J10 (0.6)"), "J1006")

    def test_leg_and_latch_renames(self):
        for n in ("6", "8", "10"):
            self.assertEqual(PQ.rename_uz(f"mebel oyog'i {n} sm"), f"nojka {n} sm")
            self.assertEqual(PQ.rename_uz(f"{n} sm mebel oyog'i"), f"nojka {n} sm")
            self.assertEqual(PQ.rename_cyrl(f"{n} см мебель оёғи"), f"ножка {n} см")
            self.assertEqual(PQ.rename_ru(f"Ножка мебельная {n} см"), f"Ножка мебельная {n} см")
        self.assertEqual(PQ.rename_uz("Mebel shpingaleti"), "Shpingalet")
        self.assertEqual(PQ.rename_cyrl("мебель шпингалети"), "шпингалет")
        self.assertEqual(PQ.rename_ru("мебельный шпингалет"), "шпингалет")
        self.assertEqual(PQ.rename_ru("Шпингалет мебельный"), "Шпингалет")


class Picker(V.Base):
    def setUp(self):
        super().setUp()
        grid = Z.tab(self.book, "Остатки и Расходы").grid
        ws = self.book.worksheet(Z.tab(self.book, "Остатки и Расходы").title)
        for i, n in enumerate(HANDLES + STAPLES, start=len(grid)):
            for c, v in enumerate([n, "Фурнитура", "шт", 12, 1000, 0, "", 12000]):
                ws.put(i, c, v, True)
        self.wh.invalidate()

    def pick(self, c, i):
        key = f"k{id(c)}"
        ai_confirm.PICKS[key] = dict(c.picks[0], uid=1)
        cb, sent, picks = V.Cb(), [], []

        async def drafts(_m, _t, ds):
            sent.extend(ds)

        async def again(_m, _t, _u, ps):
            picks.extend(ps)
        old = ai_confirm.send_drafts, ai_confirm.send_picks
        ai_confirm.send_drafts, ai_confirm.send_picks = drafts, again
        try:
            run(ai_confirm.on_pick(cb, AiPickCb(k=key, i=i), T, user(V.Role.ADMIN), ai_agent=self.agent))
        finally:
            ai_confirm.send_drafts, ai_confirm.send_picks = old
        return sent, picks

    def test_sizes_and_codes_resolve_directly(self):
        catalog = run(self.wh.catalog())
        for q, want in (("12.8 lik ruchka", "Ручка 128 мм"), ("ruchka 12,8", "Ручка 128 мм"),
                        ("16 lik ruchka", "Ручка 160 мм"), ("19 lik ruchka", "Ручка 192 мм"),
                        ("19.2 lik ruchka", "Ручка 192 мм"), ("ef 15 skoba", "Скоба F15"),
                        ("g 10 10", "Скоба G1010")):
            found, cands = self.agent._match_product(q, catalog)
            self.assertEqual(getattr(found, "name", cands), want, q)
            self.assertEqual(match(q, catalog).name, want, q)

    def test_category_query_keeps_fields_and_continues(self):
        c = self.tool("draft_outflow", product="skoba", quantity=2, recipient="Самад уста", new_recipient="yes",
                      said="kecha Samadga 2 pachka skoba ketdi")
        pk, = c.picks
        self.assertIn(T["prod_pick"], pk["text"])
        self.assertEqual(len(pk["options"]), 8)
        self.assertIn("(12", pk["labels"][0])
        self.assertEqual((pk["args"]["quantity"], pk["args"]["recipient"]), (2, "Самад уста"))
        self.assertFalse(c.drafts)
        sent, _ = self.pick(c, pk["options"].index("Скоба F15"))
        p = sent[0].payload
        self.assertEqual((p["name"], p["qty"], p["recipient"], p["iso"]),
                         ("Скоба F15", 2, "Самад уста", pk["args"]["date"]))

    def test_ambiguous_search_and_credit_purchase(self):
        c = self.tool("search_products", query="skoba")
        self.assertGreaterEqual(len(c.picks[0]["options"]), 4)
        c = self.tool("draft_store_purchase", store="Mobaks", amount="70 000", description="skoba 2 dona")
        d, = c.drafts                                   # «Shuni nazarda tutdingizmi?» — kartaning o'zida
        labels = [b.text for row in ai_confirm.draft_kb(T, d).inline_keyboard for b in row]
        self.assertGreaterEqual(sum(x.startswith("📦 ") for x in labels), 3)
        self.assertIn(T["pick_new"], labels)
        run(ai_confirm.on_pay(V.Cb(), AiPayCb(a="pick", d=d.id), T, user(V.Role.ADMIN), ai_agent=self.agent,
                              warehouse=self.wh, debts=self.debts))
        self.assertEqual(d.payload["single"]["qty"], 2)

    def test_unknown_arrival_adds_product_and_row_in_one_tap(self):
        c = self.tool("draft_inflow", product="Televizor kronshteyni", quantity=4, price_per_unit=5000,
                      supplier="Mobaks", unit="dona")
        d = c.drafts[0]
        self.assertIn(T["np_ask"].split("</b>")[1], d.card)
        self.assertEqual([b.text for b in ai_confirm.draft_kb(T, d).inline_keyboard[0]],
                         [T["pay_btn_credit"], T["pay_btn_paid"]])
        out = self.do(d)
        self.assertIn("Omborga qo'shildi", out)
        self.assertNotIn("0 ta", out)
        name = "Televizor kronshteyni"
        self.assertEqual(run(self.wh.product(name, force=True)).stock is not None, True)
        r, = self.arrivals(name)
        self.assertEqual((r.qty, r.price, r.day), (4, 5000, V.TODAY))
        e, = self.purchases()
        self.assertEqual((e.purchase, r.party), (20000, f"Мобах · Долг #{e.id}"))

    def test_unknown_credit_purchase_adds_product(self):
        c = self.tool("draft_store_purchase", store="Mobaks", amount="70 000", description="Televizor 1 dona")
        d = c.drafts[0]
        self.assertIn(T["pc_t_in"], d.card)
        self.do(d)
        r, = self.arrivals("Televizor")
        self.assertEqual((r.qty, r.price, self.debt()), (1, 70000, 70000))


class Cleanup(unittest.TestCase):
    def test_masters_removed_and_reassigned_to_four(self):
        inflow = [["Дата", "Наименование товара", "Получатель"], ["2026-12-04", "x", "Улугбек уста"]]
        outflow = [["Дата", "Наименование товара", "Количество расхода", "Заказ", "Ответственный"],
                   ["2026-12-04", "x", 2, "", "Sardor"], ["2026-12-04", "x", 1, "", "Ulug'bek"],
                   ["2026-12-04", "x", 1, "", "Алака"]]
        tabs = {"Приход 2026": C.FakeWS("Приход 2026", inflow), "Расход 2026": C.FakeWS("Расход 2026", outflow)}
        ss = C.FakeSpreadsheet(tabs)
        ss.worksheets = lambda: list(tabs.values())
        canon = ["Самат уста", "Шавкат уста", "Дилмурод уста", "Бегзод уста"]
        report = data_fix._reassign_sync(ss, canon, random.Random(1))
        self.assertEqual(sum(report["Расход 2026"].values()), 2)
        self.assertEqual(sum(report["Приход 2026"].values()), 1)
        col = tabs["Расход 2026"].col("Ответственный")
        self.assertTrue(col[0] in canon and col[1] in canon)
        self.assertEqual(col[2], "Алака")
        self.assertTrue(all(data_fix.KEPT.match(n) for n in canon))
        self.assertFalse(data_fix.KEPT.match("Алака"))
        for n in ("Sardor", "Сардор уста", "Ulug'bek", "Улугбек", "Ulugʻbek usta"):
            self.assertTrue(data_fix.is_removed_master(n), n)

    def test_cleanup_end_to_end_runs_once(self):
        d = [C.DIR_H] + [["шт" if i == 0 else "", m, "", ru, uz, cy, ""] for i, (m, ru, uz, cy) in enumerate((
            ("Самат уста", "Ножка мебельная 6 см", "Mebel oyog'i 6 sm", "Мебел оёғи 6 см"),
            ("Sardor", "Шпингалет мебельный", "Mebel shpingaleti", "Мебел шпингалети"),
            ("Ulug'bek", "Клей", "Kley", "Клей")))]
        inv = [C.INV_H] + [[n, "Фурнитура", "шт", 1, 1, 0, "", 1] for n in
                           ("Ножка мебельная 6 см", "Шпингалет мебельный", "Клей")]
        inflow = [["Дата", "Наименование товара", "Ед. изм.", "Количество", "Цена за ед. (сум)", "Общая сумма (сум)",
                   "Поставщик / Примечание"], ["2026-11-02", "Шпингалет мебельный", "шт", 5, 1, 5, "Akfa"]]
        outflow = [["Дата", "Наименование товара", "Количество расхода", "Заказ", "Ответственный", "Сумма"],
                   ["2026-12-04", "Шпингалет мебельный", 1, "", "Sardor", 1]]
        tabs = {"Остатки и Расходы 2026": inv, "Справочник": d, "Приход 2026": inflow, "Расход 2026": outflow}
        ss = C.FakeSpreadsheet({t: C.FakeWS(t, r) for t, r in tabs.items()})
        ss.worksheets = lambda: list(ss.tabs.values())
        wh = C.WarehouseService(C.FakeSheets(ss), "Остатки и Расходы", "Приход", "Расход", "Справочник", C.TZ)
        store = {}

        class KV:
            async def get(self, k):
                return store.get(k)

            async def set(self, k, v):
                store[k] = v
        res = run(data_fix.run_cleanup(wh, KV(), None, random.Random(2)))
        self.assertEqual(res["masters"]["removed"], ["Sardor", "Ulug'bek"])
        self.assertEqual(res["products"]["ru"], 1)
        sheet = ss.tabs["Справочник"]
        self.assertEqual([m for m in sheet.col("Мастера") if m], ["Самат уста"])
        self.assertEqual(sheet.col("Наименование (UZ Lotin)")[:2], ["Nojka 6 sm", "Shpingalet"])
        self.assertEqual(sheet.col("Наименование (UZ Кирилл)")[:2], ["Ножка 6 см", "Шпингалет"])
        self.assertEqual(sheet.col("Наименование товара (RU)")[:2], ["Ножка мебельная 6 см", "Шпингалет"])
        self.assertEqual(ss.tabs["Расход 2026"].col("Ответственный"), ["Самат уста"])
        self.assertEqual(ss.tabs["Приход 2026"].col("Наименование товара"), ["Шпингалет"])
        self.assertEqual(run(data_fix.run_cleanup(wh, KV(), None)), {"skipped": True})

    def test_status_column_type_removed_from_tables(self):
        sent = []

        class SS:
            def fetch_sheet_metadata(self, params=None):
                cols = [{"columnName": "Магазин", "columnType": "TEXT"},
                        {"columnIndex": 5, "columnName": "Статус", "columnType": "DOUBLE"}]
                return {"sheets": [{"properties": {"sheetId": 7, "title": t},
                                    "tables": [{"tableId": "a", "columnProperties": [dict(c) for c in cols],
                                                "range": {"startRowIndex": 0, "startColumnIndex": 0}}]}
                                   for t in ("Баланс магазинов 2027", "Приход 2027")]}

            def batch_update(self, body):
                sent.extend(body["requests"])
        self.assertEqual(data_fix.fix_status_columns_sync(SS()), 1)
        table = sent[0]["updateTable"]["table"]
        self.assertNotIn("columnType", table["columnProperties"][1])
        self.assertEqual(sent[1]["setDataValidation"]["range"]["startColumnIndex"], 5)
        self.assertNotIn("TEXT", str(sent[2]))                  # formula matnga aylanmasin


if __name__ == "__main__":
    unittest.main(argv=sys.argv[:1])
