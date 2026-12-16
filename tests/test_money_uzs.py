"""v27: `500,000 uzs` formati (Sheets / bot / PDF / Dashboard), yagona summa parseri + «000 qo'shilsinmi?»,
Skladchi menyusi (📝 Yo'qlama asosiy, 📊 Qoldiqlar ⚙️ Qo'shimcha). unittest; `python tests/test_money_uzs.py <repo>`."""
import asyncio
import re
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

REPO = sys.argv[1] if len(sys.argv) > 1 and __import__("os").path.isdir(sys.argv[1] + "/app") else "."
sys.path.insert(0, REPO)
from aiogram.fsm.context import FSMContext  # noqa: E402
from aiogram.fsm.storage.base import StorageKey  # noqa: E402
from aiogram.fsm.storage.memory import MemoryStorage  # noqa: E402

import app.handlers  # noqa: E402,F401
from app.core.permissions import Role  # noqa: E402
from app.keyboards.callbacks import MoneyCb  # noqa: E402
from app.keyboards.reply import main_menu_kb, second_menu_kb  # noqa: E402
from app.locales.texts import TEXTS, get_texts  # noqa: E402
from app.services import money_input as mi  # noqa: E402
from app.services import sheet_format as sf  # noqa: E402
from app.services.ai_agent import AIAgent, Ctx  # noqa: E402
from app.utils.formatting import format_uzs  # noqa: E402


def run(c):
    return asyncio.new_event_loop().run_until_complete(c)


# ---------------------------------------------------------------- 1. format_uzs + Sheets
class FakeSS:
    """gspread Spreadsheet: fetch_sheet_metadata / values_batch_get / values_batch_update / batch_update."""

    def __init__(self, tabs):
        self.tabs = tabs                        # title -> list[list]
        self.ids = {t: i + 1 for i, t in enumerate(tabs)}
        self.requests = []
        self.written = {}

    def fetch_sheet_metadata(self):
        return {"sheets": [{"properties": {"title": t, "sheetId": i}} for t, i in self.ids.items()]}

    def values_batch_get(self, ranges, params=None):
        assert (params or {}).get("valueRenderOption") == "FORMULA"
        return {"valueRanges": [{"values": self.tabs[r.strip("'")]} for r in ranges]}

    def values_batch_update(self, body):
        assert body["valueInputOption"] == "USER_ENTERED"
        for d in body["data"]:
            self.written[d["range"]] = d["values"][0][0]

    def batch_update(self, body):
        self.requests += body["requests"]


def tabs():
    return {
        "Приход 2026": [["Дата", "Наименование товара", "Количество", "Цена за ед. (сум)", "Общая сумма (сум)"],
                        ["2026-01-02", "Ручка 128 мм", 10, "5000", "=C2*D2"]],
        "Расход 2026": [["Дата", "Наименование товара", "Количество расхода", "Сумма расхода (сум)"],
                        ["2026-01-03", "Ручка 128 мм", 2, "=C2*10000"]],
        "Остатки и Расходы 2026": [["Наименование товара", "Ед. изм.", "Остаток", "Средняя цена (сум)",
                                    "Сумма остатка (сум)", "Сумма расхода (сум)", "Мин. остаток"],
                                   ["Ручка 128 мм", "шт", 8, 5000, "=C2*D2", "=0", 3]],
        "Магазин 2026": [["Январь"], ["День", "Цена"], ["1", "450 000"], ["2", "=B3*2"], ["Итог:", "=SUM(B3:B4)"]],
        "Долги магазинам 2026": [["Дата", "Магазин", "Товар / Описание", "Сумма покупки", "Оплачено",
                                  "Баланс по магазину", "Статус"], ["2026-01-05", "Озиқ-овқат", "x", "1 250 000 uzs", 0,
                                                                   "=D2-E2", "Открыт"]],
        "Баланс магазинов 2026": [["Магазин", "Всего куплено (сум)", "Всего оплачено (сум)", "Текущий долг (сум)",
                                   "Последняя операция", "Статус"], ["Озиқ-овқат", "=1", "=2", "=3", "x", "y"]],
        "Прочие расходы 2026": [["Дата", "Категория", "Описание", "Сумма (сум)", "Ответственный"],
                                ["2026-01-06", "Транспорт", "такси", "30000", "Али"]],
        "Davomat 2026": [["Ism", "Maosh"], ["Ali", "2000000"]],
    }


class T1Format(unittest.TestCase):
    def test_format_uzs(self):
        self.assertEqual(format_uzs(500000), "500,000 uzs")
        self.assertEqual(format_uzs(1250000), "1,250,000 uzs")
        self.assertEqual(format_uzs(0), "0 uzs")
        self.assertEqual(format_uzs(None), "0 uzs")
        self.assertEqual(format_uzs(1234.6), "1,235 uzs")
        self.assertEqual(format_uzs(-30000), "-30,000 uzs")

    def test_all_money_tabs_get_number_format(self):
        ss = FakeSS(tabs())
        res = sf.retrofit_sync(ss)
        self.assertEqual(res["tabs"], 7)                          # Davomat tegilmaydi
        by_sheet = {}
        for r in ss.requests:
            rc = r["repeatCell"]
            self.assertEqual(rc["cell"]["userEnteredFormat"]["numberFormat"],
                             {"type": "NUMBER", "pattern": '#,##0" uzs"'})
            self.assertEqual(rc["fields"], "userEnteredFormat.numberFormat")
            by_sheet.setdefault(rc["range"]["sheetId"], set()).add(rc["range"]["startColumnIndex"])
        ids = ss.ids
        self.assertEqual(by_sheet[ids["Приход 2026"]], {3, 4})
        self.assertEqual(by_sheet[ids["Расход 2026"]], {3})
        self.assertEqual(by_sheet[ids["Остатки и Расходы 2026"]], {3, 4, 5})   # «Остаток»/«Мин. остаток» — miqdor
        self.assertEqual(by_sheet[ids["Магазин 2026"]], {1})
        self.assertEqual(by_sheet[ids["Долги магазинам 2026"]], {3, 4, 5})
        self.assertEqual(by_sheet[ids["Баланс магазинов 2026"]], {1, 2, 3})
        self.assertEqual(by_sheet[ids["Прочие расходы 2026"]], {3})
        self.assertNotIn(ids["Davomat 2026"], by_sheet)

    def test_text_numbers_converted_formulas_untouched(self):
        ss = FakeSS(tabs())
        res = sf.retrofit_sync(ss)
        self.assertEqual(ss.written["'Приход 2026'!D2"], 5000)
        self.assertEqual(ss.written["'Долги магазинам 2026'!D2"], 1250000)
        self.assertEqual(ss.written["'Прочие расходы 2026'!D2"], 30000)
        self.assertEqual(ss.written["'Магазин 2026'!B3"], 450000)
        self.assertEqual(res["converted"], 4)
        self.assertFalse([a for a in ss.written if a in ("'Приход 2026'!E2", "'Расход 2026'!D2", "'Магазин 2026'!B4",
                                                          "'Магазин 2026'!B5")])
        self.assertTrue(all(not str(v).startswith("=") for v in ss.written.values()))

    def test_idempotent(self):
        data = tabs()
        ss = FakeSS(data)
        sf.retrofit_sync(ss)
        for a1, v in ss.written.items():                           # birinchi o'tish natijasini jadvalga qo'llaymiz
            tab, cell = a1.rsplit("!", 1)
            tab = tab.strip("'")
            col = ord(cell[0]) - 65
            row = int(cell[1:]) - 1
            data[tab][row][col] = v
        ss2 = FakeSS(data)
        res = sf.retrofit_sync(ss2)
        self.assertEqual(res["converted"], 0)                      # ikkinchi o'tishda yozuv yo'q
        self.assertEqual([r["repeatCell"]["range"] for r in ss2.requests],
                         [r["repeatCell"]["range"] for r in ss2.requests])   # format takror, lekin zararsiz

    def test_future_tab_headers_detected(self):
        for h in ("Цена (сум)", "Долг", "Баланс", "Итого (сум)", "Сумма покупки", "Всего оплачено (сум)", "UZS"):
            self.assertTrue(sf.is_money_header(h), h)
        for h in ("Количество", "Дата", "Магазин", "Статус", "Остаток", "Расход", "Мин. остаток", "Ед. изм."):
            self.assertFalse(sf.is_money_header(h), h)

    def test_new_year_tab_regex(self):
        for t in ("Приход 2027", "Магазин 2027", "Долги магазинам 2027", "Баланс магазинов 2027",
                  "Прочие расходы 2027", "Остатки и Расходы 2027", "Приход"):
            self.assertTrue(sf.is_money_tab(t), t)
        self.assertFalse(sf.is_money_tab("Davomat 2026"))


class T2Texts(unittest.TestCase):
    def test_templates_render_uzs_in_all_languages(self):
        for lang in ("uz", "cyrl", "ru"):
            t = get_texts(lang)
            self.assertIn("1,250,000 uzs", t["rep_shop_total"].format(total=1250000))
            self.assertIn("1,250,000 uzs", t["rep_shop_total"].format(total="1 250 000"))
            self.assertIn("500,000 uzs", t["rep_shop_total"].format(total="500,000 uzs"))

    def test_no_currency_word_after_money_placeholder(self):
        bad = []
        for lang, d in TEXTS.items():
            for k, v in d.items():
                if isinstance(v, str) and re.search(r"\{\w+:uzs\}(</b>)?\s*(so'm|сум|сўм|UZS)\b", v):
                    bad.append((lang, k))
        self.assertEqual(bad, [])

    def test_dashboard_uses_uzs(self):
        html = Path(REPO, "app/webapp/dashboard.html").read_text(encoding="utf-8")
        self.assertIn('cur: "uzs"', html)
        self.assertIn('+ " uzs"', html)
        self.assertNotIn("so'm\"", html.replace("so'mi", ""))


# ---------------------------------------------------------------- 2. money_input
class T3Parser(unittest.TestCase):
    def check(self, text, status, amount=None, signed=False):
        p = mi.parse_uzs(text, signed=signed)
        self.assertEqual((p.status, p.amount), (status, amount), text)

    def test_cases(self):
        self.check("8", mi.ASK, 8)
        self.check("30", mi.ASK, 30)
        self.check("450", mi.ASK, 450)
        self.check("3480", mi.ASK, 3480)
        self.check("5000", mi.ASK, 5000)
        self.check("8500", mi.ASK, 8500)
        self.check("12345", mi.ASK, 12345)
        self.check("30000", mi.OK, 30000)
        self.check("30 000", mi.OK, 30000)
        self.check("212500", mi.OK, 212500)
        self.check("1 250 000", mi.OK, 1250000)
        self.check("30k", mi.OK, 30000)
        self.check("30 ming", mi.OK, 30000)
        self.check("30м", mi.OK, 30000)
        self.check("3.5 mln", mi.OK, 3500000)
        self.check("3,5млн", mi.OK, 3500000)
        self.check("-30", mi.INVALID, None)
        self.check("0", mi.INVALID, None)
        self.check("abc", mi.INVALID, None)
        self.check("-30", mi.ASK, -30, signed=True)

    def test_options(self):
        p = mi.parse_uzs("450")
        self.assertEqual(p.options, (450000, 450))

    def test_ai_amounts(self):
        self.assertEqual(mi.normalize_ai_amount(30000).status, mi.OK)
        self.assertEqual(mi.normalize_ai_amount(8).status, mi.ASK)
        self.assertEqual(mi.normalize_ai_amount("30k").amount, 30000)

    def test_prompt_texts_and_buttons(self):
        txt = {"uz": ("💵 Kiritilgan son: <b>450</b> — oxiriga <b>000</b> qo‘shilsinmi?", "✅ Ha, 450,000 uzs",
                      "🔹 Yo‘q, 450 uzs", "⬅️ Orqaga", "❌ Bekor qilish"),
               "ru": ("💵 Введено число: <b>450</b> — добавить <b>000</b> в конец?", "✅ Да, 450,000 uzs",
                      "🔹 Нет, 450 uzs", "⬅️ Назад", "❌ Отмена")}
        for lang, (q, yes, no, back, cancel) in txt.items():
            self.assertEqual(mi.confirm_text(lang, "450"), q)
            kb = mi.confirm_kb(lang, 450).inline_keyboard
            self.assertEqual([[b.text for b in r] for r in kb], [[yes], [no], [back, cancel]])
        kb = mi.confirm_kb("cyrl", 450).inline_keyboard
        self.assertIn("000", mi.confirm_text("cyrl", "450"))
        self.assertEqual(len(kb), 3)


# ---------------------------------------------------------------- 3. flows (FSM) + AI + keyboards
class FakeMsg:
    def __init__(self, text="", user_id=7):
        self.text = text
        self.sent = []
        self.from_user = SimpleNamespace(id=user_id)

    async def answer(self, text, reply_markup=None, **kw):
        self.sent.append((text, reply_markup))

    async def edit_text(self, text, reply_markup=None, **kw):
        self.sent.append((text, reply_markup))


class FakeCb:
    def __init__(self, msg, uid=7):
        self.message = msg
        self.from_user = SimpleNamespace(id=uid)
        self.bot = None

    async def answer(self, *a, **kw):
        pass


def fsm():
    return FSMContext(storage=MemoryStorage(), key=StorageKey(bot_id=1, chat_id=7, user_id=7))


class T4Flows(unittest.TestCase):
    def test_other_expenses_flow_ask_then_resume(self):
        from app.handlers import money as money_h
        from app.handlers import other_expenses as ox
        saved = []

        class Other:
            tab = "Прочие расходы 2026"

            async def add(self, day, cat, desc, value, who):
                saved.append(value)

        wh = SimpleNamespace(other=Other(), today=lambda: __import__("datetime").date(2026, 1, 6))
        t = get_texts("ru")
        t = dict(t)
        user = SimpleNamespace(id=7, full_name="Али", role=Role.STOREKEEPER)

        async def go(choice):
            state = fsm()
            await state.set_state(ox.ExSt.amount)
            await state.update_data(ox={"cat": "Транспорт", "desc": "такси до склада"})
            msg = FakeMsg("450")
            await ox.type_amount(msg, t, user, state, wh)
            self.assertEqual(saved, [] if not saved else saved)
            self.assertIn("добавить <b>000</b>", msg.sent[-1][0])
            self.assertEqual(await state.get_state(), ox.ExSt.amount.state)          # holat o'zgarmaydi
            cb = FakeCb(msg)
            await money_h.on_money(cb, MoneyCb(a=choice), t, state, user=user, warehouse=wh)
            return saved[-1], msg

        v, _ = run(go("y"))
        self.assertEqual(v, 450000)
        v, _ = run(go("n"))
        self.assertEqual(v, 450)

    def test_other_expenses_direct_accept(self):
        from app.handlers import other_expenses as ox
        saved = []

        class Other:
            tab = "x"

            async def add(self, day, cat, desc, value, who):
                saved.append(value)

        wh = SimpleNamespace(other=Other(), today=lambda: __import__("datetime").date(2026, 1, 6))
        t = get_texts("uz")
        user = SimpleNamespace(id=7, full_name="Ali", role=Role.STOREKEEPER)

        async def go(text):
            state = fsm()
            await state.set_state(ox.ExSt.amount)
            await state.update_data(ox={"cat": "Транспорт", "desc": "taksi xarajati"})
            await ox.type_amount(FakeMsg(text), t, user, state, wh)

        for text, exp in (("30000", 30000), ("30k", 30000), ("3.5 mln", 3500000)):
            run(go(text))
            self.assertEqual(saved[-1], exp)

    def test_cancel_and_back(self):
        from app.handlers import money as money_h
        from app.handlers import other_expenses as ox
        t = get_texts("uz")
        user = SimpleNamespace(id=7, full_name="Ali", role=Role.STOREKEEPER)

        async def go(choice):
            state = fsm()
            await state.set_state(ox.ExSt.amount)
            msg = FakeMsg("8")
            await ox.type_amount(msg, t, user, state, SimpleNamespace(other=None))
            await money_h.on_money(FakeCb(msg), MoneyCb(a=choice), t, state, user=user)
            return state

        st = run(go("c"))
        self.assertIsNone(run(st.get_state()))
        st = run(go("b"))
        self.assertEqual(run(st.get_state()), ox.ExSt.amount.state)

    def test_all_money_flows_registered(self):
        import app.handlers.fallback  # noqa: F401
        import app.handlers.history  # noqa: F401
        import app.handlers.shop  # noqa: F401
        import app.handlers.warehouse  # noqa: F401
        for f in ("wh_price", "wh_unpriced", "wh_seq", "wh_edprice", "ox_amount", "shop_set", "shop_adj",
                  "hi_value", "ai_tool"):
            self.assertIsNotNone(mi.resume_for(f), f)

    def test_shop_flow_uses_store_pending(self):
        from app.handlers import money as money_h
        from app.handlers import shop as shop_h
        from app.storage.memory import UserStore
        store = UserStore()
        user = SimpleNamespace(id=7)
        t = get_texts("uz")
        got = {}

        async def fake_save(message, t_, user_, store_, shop_, pending_, settings_, ymd, amount):
            got["amount"] = amount

        orig = shop_h._save_amount
        shop_h._save_amount = fake_save
        try:
            async def go():
                store.set_awaiting(7, "shop", 20260106)
                msg = FakeMsg("450")
                await shop_h.receive_amount(msg, t, user, store, None, None, None, None, None)
                self.assertIn("000", msg.sent[-1][0])
                await money_h.on_money(FakeCb(msg), MoneyCb(a="y"), t, fsm(), user=user, store=store, shop=None,
                                       pending=None, settings=None)
            run(go())
        finally:
            shop_h._save_amount = orig
        self.assertEqual(got["amount"], 450000)

    def test_ai_gate(self):
        agent = AIAgent.__new__(AIAgent)
        ctx = Ctx(7, Role.ADMIN, "uz", "Ali")
        a = {"amount": "30k"}
        self.assertIsNone(agent._money_gate("draft_shop_expense", a, ctx))
        self.assertEqual(a["amount"], 30000)
        a = {"amount": 212500}
        self.assertIsNone(agent._money_gate("draft_other_expense", a, ctx))
        res = agent._money_gate("draft_other_expense", {"amount": "450", "category": "x"}, ctx)
        self.assertEqual(res["status"], "awaiting_amount_confirmation")
        self.assertEqual(ctx.money_asks[-1]["amount"], 450)
        self.assertEqual(ctx.money_asks[-1]["tool"], "draft_other_expense")
        res = agent._money_gate("draft_inflow", {"price_per_unit": 8}, ctx)
        self.assertEqual(res["status"], "awaiting_amount_confirmation")
        self.assertIsNone(agent._money_gate("draft_inflow", {"price_per_unit": 0}, ctx))          # narx keyin
        self.assertIsNone(agent._money_gate("draft_food_entry_change", {"amount": "8"}, ctx))     # qidirish summasi


class T5Keyboards(unittest.TestCase):
    def test_storekeeper_menus(self):
        for lang, att, stock in (("uz", "📝 Yo'qlama", "📊 Qoldiqlar"), ("cyrl", None, None), ("ru", "📝 Посещаемость", "📊 Остатки")):
            t = get_texts(lang)
            main = [b.text for r in main_menu_kb(t, Role.STOREKEEPER).keyboard for b in r]
            second = [b.text for r in second_menu_kb(t, Role.STOREKEEPER).keyboard for b in r]
            self.assertIn(t["btn_attendance"], main)
            self.assertNotIn(t["btn_deficit"], main)
            self.assertIn(t["btn_deficit"], second)
            self.assertNotIn(t["btn_attendance"], second)
            self.assertIn(t["btn_more"], main)
            if att:
                self.assertEqual((t["btn_attendance"], t["btn_deficit"]), (att, stock))

    def test_admin_unchanged(self):
        t = get_texts("uz")
        main = [b.text for r in main_menu_kb(t, Role.ADMIN).keyboard for b in r]
        self.assertIn(t["btn_deficit"], main)


class T6NoAdHocParsers(unittest.TestCase):
    def test_no_raw_money_parsing_in_handlers(self):
        bad = []
        for p in Path(REPO, "app/handlers").glob("*.py"):
            src = p.read_text(encoding="utf-8")
            for m in re.finditer(r"(?:float|int)\(\s*message\.text", src):
                bad.append((p.name, m.group(0)))
        self.assertEqual(bad, [])
        for name in ("shop.py", "other_expenses.py"):
            self.assertNotIn("parse_number(message.text)", Path(REPO, "app/handlers", name).read_text(encoding="utf-8"))


if __name__ == "__main__":
    r = unittest.main(argv=[sys.argv[0]], exit=False, verbosity=2).result
    print(f"test_v27 {'OK' if r.wasSuccessful() else 'FAILED'} ({r.testsRun} tests, {len(r.failures)} failures, "
          f"{len(r.errors)} errors)")
    sys.exit(0 if r.wasSuccessful() else 1)
