"""v42: 9 bandlik so'rovning tekshiruvi (soxta Google Sheets / Telegram; haqiqiy jadvalga ulanilmaydi).

1. «ni omborga qo'shish» — faqat ombor tovari so'rovida; ishchi / maosh / davomat / hisobotda hech qachon.
2. Admin menyusi: «👷 Ishchilar», «📈 Hisobot»; «AI maslahat» va «Qarzlarni sinxronlash» yo'q.
3. «Санжар» (35-qator) va «Sanjar» (38-qator) — ikkalasi hisobotda; 38 o'chsa 35 qoladi.
4. Bitta ishchi / bitta kun: faqat bitta katak; kelajak sana va ruxsatsiz rollar bloklanadi.
5. Dam kunlari: SQLite, qizil ustun, belgilar tozalanadi, ushlanma 0, yangi oy blokida ham qizil.
6. Qarzga xarid -> Приход (bir marta), noma'lum tovar — faqat qarz.
7. Summalar: 50 / 100 / 150 aynan; faqat «ming» / «mln» ko'paytiradi; «uchta nol» savoli yo'q.
8. Oylikni o'zgartirish: faqat joriy oy, faqat bitta qator, formula saqlanadi, bir xil ismlar — tugmalar.
Run: `python tests/test_v42_workers_holidays_credit.py .`"""
import re
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace

REPO = sys.argv[1] if len(sys.argv) > 1 and __import__("os").path.isdir(sys.argv[1] + "/app") else "."
sys.path.insert(0, REPO)
sys.path.insert(0, str(Path(__file__).resolve().parent))
import app.handlers  # noqa: E402,F401
import test_workers_and_future_dates as W  # noqa: E402
import test_zero_corruption_all_sheets as Z  # noqa: E402

from app.core.permissions import Role  # noqa: E402
from app.handlers import ai_confirm, fallback, workers as wk  # noqa: E402
from app.keyboards.callbacks import AiPickCb  # noqa: E402
from app.keyboards.reply import all_menu_keys  # noqa: E402
from app.locales.texts import TEXTS, get_texts  # noqa: E402
from app.services import ai_agent as AA, credit_inflow as CI, money_input  # noqa: E402
from app.services.attendance import RED, AttendanceService, HolidayError  # noqa: E402
from app.services.attendance_report import format_month  # noqa: E402
from app.services.drafts import DRAFTS, Draft  # noqa: E402
from app.services.warehouse import WarehouseService  # noqa: E402
from app.services.workers import WorkerError  # noqa: E402
from app.storage.database import Database  # noqa: E402
from app.storage.holidays import HolidayStore  # noqa: E402

run, Msg, Cb, user, fsm, settings, buttons = W.run, W.Msg, W.Cb, W.user, W.fsm, W.settings, W.buttons
TODAY = W.TODAY                                   # 18.12.2026 (juma)
T = get_texts("uz")
SANJAR_CYR, SANJAR_LAT = 35, 38


class Ws(W.FakeWs):
    """To'lov formulasini haqiqiy jadval kabi hisoblaydi: =AG-AG/26*COUNTIF(B:AF,"-") va =SUM(...)."""

    def _render(self, v):
        if not (isinstance(v, str) and v.startswith("=")):
            return super()._render(v)
        m = re.fullmatch(r'=AG(\d+)-AG\1/26\*COUNTIF\(B\1:AF\1,"-"\)', v)
        if m:
            line = self.cells[int(m.group(1)) - 1]
            base = float(line[W.SAL] or 0)
            return f"{round(base - base / 26 * line[1:32].count('-')):,} uzs"
        return "0"


class Book(W.FakeBook):
    def batch_update(self, body):
        for req in body["requests"]:
            b = req.get("copyPaste")
            if b and b["pasteType"] == "PASTE_NORMAL":          # yangi oy bloki: qiymat + formula + format
                self.requests.append(req)
                s, d, ws = b["source"], b["destination"], self.ws
                shift = d["startRowIndex"] - s["startRowIndex"]
                for i in range(s["startRowIndex"], s["endRowIndex"]):
                    ws.cells[i + shift] = [W._REF.sub(lambda m: f"{m.group(2)}{int(m.group(4)) + shift}", v)
                                           if isinstance(v, str) and v.startswith("=") else v for v in ws.cells[i]]
                    ws.fmt[i + shift] = list(ws.fmt[i])
            else:
                super().batch_update({"requests": [req]})


class Sheets(W.FakeSheets):
    def __init__(self, ws):
        self.spreadsheet = Book(ws)


NOV = [("Behruz", 2000000), ("Санжар", 2000000), ("Sanjar", 4000000)]
DEC = [("Ali", 3000000), ("Behruz", 2000000), ("Furqat", 2600000), ("Санжар", 2000000), ("Olmosh", 2000000),
       ("Komil", 2000000), ("Sanjar", 4000000)]


def make_ws():
    nov = W._block("Ноябрь", 30, NOV, 1)                                        # 1..6
    dec = W._block("Декабрь", 31, DEC, 30)                                      # sarlavha 30-31, ishchilar 32..38
    return Ws("Davomat 2026", nov + [[""] for _ in range(30 - 1 - len(nov))] + dec)


class Base(unittest.TestCase):
    def setUp(self):
        clock = W.FixedToday()
        clock.__enter__()
        self.addCleanup(clock.__exit__)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Database(Path(self.tmp.name) / "h.db")
        self.addCleanup(self.db.close)
        self.ws = make_ws()
        self.svc = self.service(self.ws)
        DRAFTS._items.clear()

    def service(self, ws, db=None):
        return AttendanceService(Sheets(ws), "Davomat {year}", holidays=HolidayStore(db or self.db))

    def row(self, n):
        return self.ws.cells[n - 1]

    def agent(self):
        return W.make_agent(attendance=self.svc) if hasattr(W, "make_agent") else W.agent(attendance=self.svc)

    def confirm(self, d, role=Role.ADMIN):
        return run(ai_confirm.execute(d, T, user(role), None, None, None, None, settings(), None, None,
                                      attendance=self.svc))

    def changed(self, before):
        """O'zgargan kataklar: {(qator, ustun)} (1 dan / 0 dan)."""
        return {(r + 1, c) for r, line in enumerate(self.ws.cells) for c, v in enumerate(line)
                if v != before[r][c]}

    def copy(self):
        return [list(r) for r in self.ws.cells]


# ============================== 1. «ni omborga qo'shish» ==============================
class AddButton(unittest.TestCase):
    QUERIES = ["Behruzni oyligini körsat", "Behruzning maoshi qancha", "Sanjar bugun kelganmi",
               "yo'qlamani ko'rsat", "ishchilar ro'yxati", "oylik hisobot", "28-dekabr dam kuni", "salom", "Показать зарплату Санжара"]

    def ask(self, text, reply, role=Role.ADMIN):
        class Agent:
            async def ask(self, *a, **kw):
                return reply
        m = Msg(text)
        m.caption = m.photo = m.voice = m.audio = m.video_note = m.document = None
        m.forward_origin = None
        orig, fallback.Thinking = fallback.Thinking, _Thinking
        audio, fallback.is_audio = fallback.is_audio, lambda _m: False
        mime, fallback.media_mime = fallback.media_mime, lambda _m: None
        try:
            run(fallback._ask_ai(m, T, user(role), fsm(), Agent()))
        finally:
            fallback.Thinking, fallback.is_audio, fallback.media_mime = orig, audio, mime
        return m.answers[-1]

    def reply(self, missing):
        return SimpleNamespace(text="Behruz: 2 000 000 uzs", new_lang=None, dashboard=False, drafts=[], files=[],
                               list=None, list_paged=False, analytic=False, picks=[], missing_product=missing)

    def test_intent_detector(self):
        for q in self.QUERIES:
            for calls in ([], [("search_products", {"query": q}, {"items": []})],
                          [("product_stock", {"product": "Behruz"}, {"error": "product not found"})]):
                self.assertEqual(AA.missing_product(q, calls), "", (q, calls))

    def test_no_button_for_worker_reply_but_kept_for_products(self):
        for q in self.QUERIES:
            self.assertIsNone(self.ask(q, self.reply(AA.missing_product(q, []))).kb, q)
        kb = self.ask("shlang qancha bor", self.reply("shlang")).kb
        self.assertIn("omborga qo'shish", buttons(kb)[0].text)
        self.assertIsNone(self.ask("shlang qancha bor", self.reply("shlang"), Role.BOSS).kb)


class _Thinking:
    def __init__(self, *a):
        self.waiting = None

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


# ============================== 2. menyu ==============================
class Menu(unittest.TestCase):
    def labels(self, *kbs):
        return [b.text for kb in kbs for row in kb.keyboard for b in row]

    def test_admin_buttons(self):
        for lang in ("uz", "ru", "cyrl"):
            t = get_texts(lang)
            got = [t[k] for k in all_menu_keys(Role.ADMIN)]
            self.assertIn(t["btn_workers"], got)
            self.assertIn(t["btn_report"], got)
            self.assertNotIn(t["btn_report_ai"], got)
            self.assertNotIn(t["btn_debt_sync"], got)
        self.assertEqual(T["btn_workers"], "💰 Ishchilar & Oylik")
        self.assertEqual(T["btn_report"], "📈 Hisobotlar")
        self.assertIn("btn_ai", all_menu_keys(Role.BOSS))
        self.assertNotIn("btn_ai", all_menu_keys(Role.ADMIN))


# ============================== 3. bir xil ismli ishchilar ==============================
class DuplicateNames(Base):
    def test_salary_report_lists_both(self):
        rep = run(self.svc.month_payroll(2026, 12, TODAY))
        both = {p.row: (p.name, p.salary) for p in rep.pays if p.row in (SANJAR_CYR, SANJAR_LAT)}
        self.assertEqual(both, {35: ("Санжар", 2000000), 38: ("Sanjar", 4000000)})
        text = format_month(T, "uz", "Dekabr", rep)
        self.assertIn("Санжар (35-qator)", text)
        self.assertIn("Sanjar (38-qator)", text)
        res = run(self.agent()._t_payroll(W.actx()))
        got = {w["name"]: w["salary"] for w in res["workers"]}
        self.assertEqual((got["Санжар (35-qator)"], got["Sanjar (38-qator)"]), (2000000, 4000000))
        self.assertEqual(len(res["workers"]), len(DEC))                          # «Жами» qatori ishchi emas
        self.assertEqual(res["total_payable"], sum(s for _n, s in DEC))
        self.assertNotIn("Жами", run(self.svc.load_day(TODAY))[0])
        from app.services.workers import is_summary_name
        self.assertEqual([is_summary_name(x) for x in ("Жами", "Итого:", "Jami maosh", "Жамила", "Jamiyat")],
                         [True, True, True, False, False])

    def test_exact_same_name_twice(self):
        self.row(38)[0] = "Санжар"
        rep = run(self.svc.month_payroll(2026, 12, TODAY))
        self.assertEqual([(p.row, p.salary) for p in rep.pays if p.name == "Санжар"], [(35, 2000000), (38, 4000000)])
        run(self.svc.remove_worker(TODAY, 38, "Санжар"))
        self.assertEqual((self.row(35)[0], self.row(35)[W.SAL]), ("Санжар", 2000000))
        self.assertEqual(self.row(38)[0], "Жами")

    def test_button_delete_row_38_keeps_row_35(self):
        st, cb = fsm(), Cb()
        run(wk.start_remove(cb, T, user(Role.ADMIN), st, attendance=self.svc, settings=settings(), lang="uz"))
        btn = {b.text: b.callback_data for b in buttons(cb.message.answers[-1].kb)}
        self.assertIn("👤 Санжар · 2,000,000 uzs (35-qator)", btn)
        data = wk.WkCb.unpack(btn["👤 Sanjar · 4,000,000 uzs (38-qator)"])
        self.assertEqual((data.a, data.i), ("rmpick", 38))
        before, sheets = self.copy(), self.svc._sheets.spreadsheet
        run(wk.pick_remove(cb, data, T, user(Role.ADMIN), st, settings=settings()))
        self.assertEqual(self.changed(before), set())
        ok = wk.WkCb.unpack(buttons(cb.message.answers[-1].kb)[0].callback_data)
        run(wk.do_remove(cb, ok, T, user(Role.ADMIN), st, attendance=self.svc, settings=settings()))
        dels = [r["deleteDimension"]["range"] for r in sheets.requests if "deleteDimension" in r]
        self.assertEqual([(d["startIndex"], d["endIndex"]) for d in dels], [(37, 38)])
        self.assertEqual(self.ws.cells[:37], before[:37])                       # 35-qator va noyabr joyida
        self.assertNotIn("Sanjar", [r[0] for r in self.ws.cells[29:]])
        self.assertIn("(38-qator)", cb.message.answers[-1].text)

    def test_moved_row_header_and_total_are_never_deleted(self):
        before = self.copy()
        for row, name in ((38, "Санжар"), (35, "Sanjar"), (31, "Исм"), (30, "Декабрь"), (39, "Жами"), (4, "Санжар"), (99, "Ali")):
            with self.assertRaises(WorkerError):
                run(self.svc.remove_worker(TODAY, row, name))
        self.assertEqual(self.copy(), before)

    def test_ai_delete_asks_which_one(self):
        a, c = self.agent(), W.actx()
        run(a._w_worker(c, action="remove", name="Sanjar"))
        self.assertEqual(c.drafts, [])
        self.assertEqual(c.picks[0]["options"], ["Санжар · 2,000,000 uzs (35-qator)", "Sanjar · 4,000,000 uzs (38-qator)"])
        ai_confirm.PICKS["k1"] = dict(c.picks[0], uid=1)
        cb = Cb()
        run(ai_confirm.on_pick(cb, AiPickCb(k="k1", i=1), T, user(Role.ADMIN), ai_agent=a))
        d = [x for x in a.drafts._items.values()][-1]
        self.assertEqual((d.kind, d.payload["row"], d.payload["name"]), ("worker_remove", 38, "Sanjar"))
        self.confirm(d)
        names = [r[0] for r in self.ws.cells[31:]]
        self.assertIn("Санжар", names)
        self.assertNotIn("Sanjar", names)


# ============================== 4. bitta ishchi, bitta kun ==============================
class SingleMark(Base):
    def test_only_target_cell_changes(self):
        before = self.copy()
        res = run(self.svc.set_mark(date(2026, 12, 16), 38, "Sanjar", "-"))
        self.assertEqual(self.changed(before), {(38, 16)})                      # 16-kun = 16-ustun (0 dan)
        self.assertEqual(self.row(38)[16], "-")
        self.assertEqual(res.payable, round(4000000 - 4000000 / 26))
        self.assertTrue(str(self.row(38)[W.PAY]).startswith("=AG38"))
        self.assertEqual(run(self.svc.set_mark(date(2026, 12, 16), 38, "Sanjar", "+")).payable, 4000000)

    def test_voice_flow_past_day_and_future_block(self):
        a, c = self.agent(), W.actx(Role.STOREKEEPER)
        run(a._w_worker_mark(c, worker="Behruz", date="16-dekabr", status="keldi"))
        self.assertEqual({k: c.drafts[-1].payload[k] for k in ("iso", "row", "mark")},
                         {"iso": "2026-12-16", "row": 33, "mark": "+"})
        before = self.copy()
        out = self.confirm(c.drafts[-1], Role.STOREKEEPER)
        self.assertEqual(self.changed(before), {(33, 16)})
        self.assertIn("2,000,000 uzs", out)
        n = len(c.drafts)
        res = run(a._w_worker_mark(c, worker="Behruz", date="21-dekabr", status="+"))
        self.assertEqual((res["error"], len(c.drafts)), ("blocked_future_date", n))
        res = run(a._w_worker_mark(c, worker="Sanjar", date="16-dekabr", status="-"))
        self.assertEqual((len(c.drafts), len(c.picks[-1]["options"])), (n, 2))

    def test_button_flow(self):
        st, cb, u = fsm(), Cb(), user(Role.STOREKEEPER)
        kw = {"attendance": self.svc, "settings": settings()}
        run(wk.start_mark(cb, T, u, st, lang="uz", **kw))
        run(wk.pick_mark(cb, wk.WkCb(a="mkp", i=34), T, u, st, **kw))
        days = [b.text for b in buttons(cb.message.answers[-1].kb)]
        self.assertEqual(days[0], "18.12")
        self.assertNotIn("19.12", days)
        m = Msg("20.12.2026")
        run(wk.type_mark_day(m, T, u, st, **kw))                                # kelajak: rad, holat saqlanadi
        self.assertIn("Kelajakdagi", m.answers[-1].text)
        run(wk.pick_mark_day(cb, wk.WkCb(a="mkd", i=20261217), T, u, st, **kw))
        self.assertEqual([b.text for b in buttons(cb.message.answers[-1].kb)][:2], [T["wk_btn_came"], T["wk_btn_absent"]])
        before = self.copy()
        run(wk.do_mark(cb, wk.WkCb(a="mkoff"), T, u, st, **kw))
        self.assertEqual(self.changed(before), {(34, 17)})
        self.assertIn("2,500,000 uzs", cb.message.answers[-1].text)             # 2 600 000 - 100 000

    def test_roles(self):
        a = self.agent()
        tools = {r: {x.name for x in a.tools_for(r)} for r in Role}
        for role in (Role.ADMIN, Role.STOREKEEPER):
            self.assertTrue({"draft_worker_mark", "draft_holidays"} <= tools[role])
        for role in (Role.BOSS, Role.MASTER, Role.WORKER):
            self.assertFalse({"draft_worker_mark", "draft_holidays"} & tools[role], role)
            for h, kw in ((wk.start_mark, {"attendance": self.svc, "settings": settings()}),
                          (wk.holidays_menu, {"attendance": self.svc}), (wk.ask_holiday, {})):
                cb = Cb()
                run(h(cb, T, user(role), fsm(), **kw))
                self.assertEqual(cb.alerts[-1], T["wk_att_denied"], (role, h.__name__))


# ============================== 5. dam kunlari ==============================
class Holidays(Base):
    def test_voice_range_paints_clears_and_no_deduction(self):
        for r in range(32, 39):                                                  # 28..31 dekabr: belgilar bor
            self.row(r)[28], self.row(r)[29], self.row(r)[30], self.row(r)[31] = "-", "+", "-", "-"
            self.row(r)[16] = "-"                                                # 16-dekabr — oddiy kun
        a, c = self.agent(), W.actx(Role.STOREKEEPER)
        run(a._w_holidays(c, start_date="28-dekabrdan 31-dekabrgacha (shu jumladan) dam kunlari"))
        d = c.drafts[-1]
        self.assertEqual((d.kind, d.payload), ("holidays", {"start": "2026-12-28", "end": "2026-12-31"}))
        before = self.copy()
        self.confirm(d, Role.STOREKEEPER)
        self.assertEqual(self.changed(before), {(r, c_) for r in range(32, 39) for c_ in (28, 29, 30, 31)})
        for col in (28, 29, 30, 31):
            self.assertTrue(all(self.ws.bg.get((r, col)) == RED for r in range(30, 38)), col)
            self.assertNotIn((2, col), self.ws.bg)                               # noyabr bloki bo'yalmaydi
        self.assertNotEqual(self.ws.bg.get((31, 25)), RED)
        rep = run(self.svc.month_payroll(2026, 12, date(2026, 12, 31)))
        self.assertEqual({p.deduct_days for p in rep.pays}, {1})                 # faqat 16-dekabr
        self.assertEqual(self.ws._render(self.row(35)[W.PAY]), f"{round(2000000 - 2000000 / 26):,} uzs")
        # SQLite: qayta ishga tushganda ham saqlanadi
        again = self.service(self.ws, Database(Path(self.tmp.name) / "h.db"))
        self.assertEqual(run(again.holidays()), [date(2026, 12, x) for x in (28, 29, 30, 31)])
        with self.assertRaises(HolidayError):
            run(again.set_mark(date(2026, 12, 28), 35, "Санжар", "-"))

    def test_stray_minus_on_holiday_is_not_deducted(self):
        run(self.svc.declare_holidays([date(2026, 12, 15)], 1))
        self.row(35)[15] = "-"                                                   # keyin qo'lda yozilgan
        rep = run(self.svc.month_payroll(2026, 12, TODAY))
        self.assertEqual(next(p.deduction for p in rep.pays if p.row == 35), 0)

    def test_new_month_block_keeps_declared_days_red(self):
        ws = Ws("Davomat 2026", W._block("Ноябрь", 30, NOV, 1) + [[""] for _ in range(20)])
        svc = self.service(ws)
        res = run(svc.declare_holidays([date(2026, 12, x) for x in (28, 29, 30, 31)], 1))
        self.assertEqual(res.pending, [(2026, 12)])                              # blok hali yo'q
        run(svc.roster(TODAY))                                                   # dekabr bloki yaratiladi (9-qator)
        self.assertEqual(ws.cells[8][1], "Декабрь")
        for col in (28, 29, 30, 31, 27):                                         # 27 — yakshanba
            self.assertEqual(ws.bg.get((10, col)), RED, col)
        self.assertNotEqual(ws.bg.get((10, 25)), RED)

    def test_button_flow_and_cancel(self):
        st, u = fsm(), user(Role.ADMIN)
        run(wk.ask_holiday(Cb(), T, u, st))
        m = Msg("28.12.2026 - 31.12.2026")
        run(wk.take_holiday(m, T, u, st, settings=settings()))
        self.assertEqual(run(self.svc.holidays()), [])                           # tasdiqlanmaguncha hech narsa yo'q
        d = list(DRAFTS._items.values())[-1]
        self.confirm(d)
        self.assertEqual(len(run(self.svc.holidays())), 4)
        cb = Cb()
        run(wk.drop_holiday(cb, wk.WkCb(a="holx", i=20261228), T, u, attendance=self.svc))
        self.confirm(list(DRAFTS._items.values())[-1])
        self.assertEqual(run(self.svc.holidays()), [])
        self.assertNotEqual(self.ws.bg[(31, 28)], RED)


# ============================== 6. qarzga xarid -> Приход ==============================
INV_H = ["Наименование товара", "Категория", "Ед. изм.", "Остаток на складе", "Средняя цена (сум)", "Мин. остаток",
         "Статус", "Сумма остатка (сум)"]


class Credit(unittest.TestCase):
    def setUp(self):
        clock = W.FixedToday()
        clock.__enter__()
        self.addCleanup(clock.__exit__)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.book = Z.Book()
        self.inflow = self.book.seed("Приход", [Z.IN_H, ["2026-12-01", "Ручка", "шт", 10, 2000, "=D2*E2", "Akfa"]])
        self.book.seed("Расход", [Z.OUT_H, ["2026-12-01", "Ручка", 2, "Шкаф", "Самад уста", 4000]])
        self.book.seed("Остатки и Расходы", [INV_H] + [
            [n, "Фурнитура", u, 10, 1000, 0, "", 10000] for n, u in (("Петля прямой", "шт"), ("Петля угловая", "шт"),
                                                                    ("Ручка", "шт"), ("Клей", "кг"))])
        self.client, self.debts = Z.make_debts(self.tmp.name, self.book)
        self.wh = WarehouseService(self.client, "Остатки и Расходы", "Приход", "Расход", "Справочник", W.TZ)

    def flows(self):
        class F:
            async def commit(self, *a, **kw):
                return None
        return F()

    def buy(self, desc, amount=50000, iso="2026-12-17", store="Мобах", **extra):
        d = Draft("d%d" % (len(self.rows()) + int(amount)), 1, "debt_purchase",
                  dict({"store": store, "amount": amount, "description": desc, "iso": iso}, **extra), "card")
        return run(ai_confirm.execute(d, T, user(Role.ADMIN), self.wh, self.flows(), None, None, settings(), None, None,
                                      debts=self.debts))

    def rows(self):
        return [r for r in run(self.wh.flow_entries("in", "", None, limit=500)) if r.name != "Ручка"]

    def purchases(self):
        return run(self.debts.entries(kind="purchase"))

    def test_known_product_goes_to_both(self):
        out = self.buy("Petlya pryamoy 10 dona")
        e = self.purchases()[0]
        self.assertEqual((e.purchase, e.day), (50000, "2026-12-17"))
        self.assertEqual(run(self.debts.balance("Мобах")).debt, 50000)
        r, = self.rows()
        self.assertEqual((r.name, r.qty, r.price, r.day, r.party),
                         ("Петля прямой", 10, 5000, date(2026, 12, 17), f"{e.store} · Долг #{e.id}"))
        i = r.row - 1
        self.assertEqual(Z.shown(self.book, "Приход", i, 0), "17.12.2026")
        self.assertEqual(Z.value(self.book, "Приход", i, 5), 50000)
        self.assertIn("✅ Kirimga ham qo'shildi: ", out)
        self.assertIn("10 dona", out)
        self.assertNotIn("10.0", out)
        self.assertEqual(run(self.wh.last_supplier("Петля прямой")), e.store)     # do'kon nomi teg'siz

    def test_idempotent(self):
        self.buy("Petlya pryamoy 10 dona")
        e = self.purchases()[0]
        args = (self.debts._db, self.wh, e.id, date(2026, 12, 17), e.store, e.description, e.purchase)
        self.assertEqual(run(CI.record(*args)).status, "exists")
        run(self.debts._db.execute("DELETE FROM debt_inflows"))                   # baza yo'qolgan — jadvaldagi teg yetadi
        self.assertEqual(run(CI.record(*args)).status, "exists")
        self.assertEqual(len(self.rows()), 1)

    def test_two_equal_purchases_are_two_inflows(self):
        self.buy("Petlya pryamoy 10 dona")
        self.buy("Petlya pryamoy 10 dona")
        self.assertEqual((len(self.purchases()), len(self.rows())), (2, 2))

    def test_unknown_ambiguous_and_no_quantity_only_debt(self):
        for k, desc in enumerate(("Televizor 3 dona", "Petlya 10 dona", "furnitura", "Kley 5 dona"), 1):
            out = self.buy(desc, 1000 * k)
            self.assertEqual((len(self.purchases()), self.rows()), (k, []), desc)
            self.assertIn("Kirimga yozilmadi", out)

    def test_failed_write_keeps_debt_and_can_retry(self):
        orig = self.wh.save_inflow

        async def boom(*a, **kw):
            raise RuntimeError("429")
        self.wh.save_inflow = boom
        self.assertIn(T["ci_failed"], self.buy("Petlya pryamoy 10 dona"))
        self.wh.save_inflow = orig
        e = self.purchases()[0]
        res = run(CI.record(self.debts._db, self.wh, e.id, date(2026, 12, 17), e.store, e.description, e.purchase))
        self.assertEqual((res.status, len(self.rows())), ("added", 1))

    def test_food_is_never_an_inflow(self):
        self.assertNotIn("Приход", self.buy("Kley 2 kg non", store="Озиқ-овқат"))
        self.assertEqual(self.rows(), [])

    def test_deleting_inflow_reverses_exactly_its_debt(self):
        from app.services.cascade import reverse_inflow_debt
        self.buy("Petlya pryamoy 3 dona", 100000)                                 # 33 333.33 — yaxlitlash
        self.buy("Televizor 1 dona", 70000)
        r, = self.rows()
        self.assertIsNotNone(run(reverse_inflow_debt(self.debts, r.day, r.party, r.name, r.qty, r.unit, r.price)))
        self.assertEqual([e.purchase for e in self.purchases()], [70000])

    def test_one_message_never_doubles_the_inflow(self):
        a = AA.AIAgent(api_key="", model="fake", tz=W.TZ, warehouse=self.wh, client=SimpleNamespace(), debts=self.debts)
        a.today = lambda: TODAY
        c = W.actx()
        run(a._w_debt_purchase(c, store="Мобах", amount="50 000", description="Petlya pryamoy 10 dona"))
        self.assertIn(T["pc_t_in"], c.drafts[0].card)                             # 📥 Приход; qarzmi — tugmada
        res = run(a._w_inflow(c, product="Petlya pryamoy", quantity=10, supplier="Мобах"))
        self.assertEqual((res["status"], len(c.drafts)), ("already_included", 1))


# ============================== 7. summalar ==============================
class Amounts(unittest.TestCase):
    def test_exact_values(self):
        for text, want in (("50", 50), ("100", 100), ("150", 150), ("50 000", 50000), ("50000", 50000),
                           ("50 ming", 50000), ("50 минг", 50000), ("50 тысяч", 50000), ("50 тыс", 50000), ("50k", 50000),
                           ("2 mln", 2000000), ("2 млн", 2000000), ("2.5 mln", 2500000), ("3 million", 3000000)):
            p = money_input.parse_uzs(text)
            self.assertEqual((p.status, p.amount), (money_input.OK, want), text)
            if "k" not in text:
                self.assertEqual(AA._money(text), want, text)

    def test_no_zero_prompt_left(self):
        self.assertEqual({k for k in vars(money_input) if k.isupper() and "ASK" in k}, set())
        for lang, texts in TEXTS.items():
            for key, v in texts.items():
                self.assertNotRegex(str(v).lower(), r"uchta nol|учта нол|три нуля|000 qo'sh", (lang, key))


# ============================== 8. oylikni o'zgartirish ==============================
class Salary(Base):
    def test_voice_disambiguates_and_touches_one_cell(self):
        a, c = self.agent(), W.actx(Role.BOSS)
        run(a._w_worker_salary(c, worker="Sanjar", new_salary="2.5 mln"))
        self.assertEqual((c.drafts, len(c.picks[0]["options"])), ([], 2))
        run(a._w_worker_salary(c, worker=c.picks[0]["options"][0], new_salary=c.picks[0]["args"]["new_salary"]))
        d = c.drafts[-1]
        self.assertEqual((d.payload["row"], d.payload["old"], d.payload["salary"]), (35, 2000000, 2500000))
        for part in ("2,000,000 uzs", "2,500,000 uzs", "Dekabr"):
            self.assertIn(part, d.card)
        self.row(35)[16] = "-"
        before, formula = self.copy(), self.row(35)[W.PAY]
        out = self.confirm(d, Role.BOSS)
        self.assertEqual(self.changed(before), {(35, W.SAL)})                    # noyabr, Sanjar, formulalar — tegilmagan
        self.assertEqual((self.row(35)[W.SAL], self.row(35)[W.PAY]), (2500000, formula))
        self.assertIn("uzs", self.ws.fmt[34][W.SAL])
        self.assertIn(f"{round(2500000 - 2500000 / 26):,} uzs", out)

    def test_button_flow(self):
        st, cb, u = fsm(), Cb(), user(Role.STOREKEEPER)
        run(wk.start_salary(cb, T, u, st, attendance=self.svc, settings=settings(), lang="uz"))
        self.assertIn("👤 Sanjar · 4,000,000 uzs (38-qator)", [b.text for b in buttons(cb.message.answers[-1].kb)])
        run(wk.pick_salary(cb, wk.WkCb(a="salp", i=38), T, u, st, settings=settings()))
        before = self.copy()
        run(wk.take_new_salary(Msg("4 500 ming"), T, u, st))
        self.assertEqual(self.changed(before), set())
        d = list(DRAFTS._items.values())[-1]
        self.assertEqual((d.kind, d.payload["row"], d.payload["salary"]), ("worker_salary", 38, 4500000))
        self.confirm(d, Role.STOREKEEPER)
        self.assertEqual(self.changed(before), {(38, W.SAL)})

    def test_other_roles_denied(self):
        for role in (Role.MASTER, Role.WORKER):
            self.assertNotIn("draft_worker_salary", {x.name for x in self.agent().tools_for(role)})
            cb = Cb()
            run(wk.start_salary(cb, T, user(role), fsm(), attendance=self.svc, settings=settings()))
            self.assertEqual(cb.alerts[-1], T["wk_denied"])


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]], verbosity=2)
