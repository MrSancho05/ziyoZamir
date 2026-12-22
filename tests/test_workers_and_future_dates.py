"""v39: 👷 ishchilarni qo'shish / o'chirish (faqat joriy oy bloki) va 📅 kelajak sanadan himoya.

Tekshiriladi:
1. Faqat Boss / Admin / Sklad qo'shadi-o'chiradi; Usta va Ishchi rad etiladi.
2. Qo'shish faqat joriy oy blokiga (oxirgi ishchidan keyin) qator qo'yadi, oldingi oyga tegmaydi, format ko'chadi,
   «Oy uchun berilishi kerak bo'lgan maosh» formulasi siljitiladi, jami qatori ustiga yozilmaydi.
3. O'xshash ism (aynan, katta-kichik harf, kirill/lotin) topilsa — tasdiq so'raladi.
4. O'chirish faqat joriy oydagi bitta qatorni o'chiradi; o'tgan oy va qo'shni qatorlar saqlanadi.
5. `validate_not_future_date`: bugun va o'tgan kun — ruxsat; 19-dekabr (bugun 18-dekabr) — xarajat / oziq-ovqat,
   kirim, ombor Приход/Расход, yo'qlama oqimlarida bloklanadi va «📅 Bugungi sana bilan» / «❌» taklif qilinadi.
Run: `python tests/test_workers_and_future_dates.py .`"""
import asyncio
import re
import sys
import unittest
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

REPO = sys.argv[1] if len(sys.argv) > 1 and __import__("os").path.isdir(sys.argv[1] + "/app") else "."
sys.path.insert(0, REPO)
sys.path.insert(0, str(Path(__file__).resolve().parent))
import app.handlers  # noqa: E402,F401

from aiogram.fsm.context import FSMContext  # noqa: E402
from aiogram.fsm.storage.base import StorageKey  # noqa: E402
from aiogram.fsm.storage.memory import MemoryStorage  # noqa: E402

from app.core.permissions import Permission, Role, has_permission  # noqa: E402
from app.handlers import ai_confirm, attendance as att_h, shop as shop_h, workers as wk  # noqa: E402
from app.keyboards.callbacks import AiCb, AttCb, ShopCb  # noqa: E402
from app.keyboards.reply import main_menu_kb, second_menu_kb  # noqa: E402
from app.locales.texts import get_texts  # noqa: E402
from app.services import ai_agent as AA  # noqa: E402
from app.services.attendance import AttendanceService  # noqa: E402
from app.services.attendance_grid import cell_ref  # noqa: E402
from app.services.drafts import DraftStore  # noqa: E402
from app.services.workers import WorkerError, shift_formula, similar_workers, suggest_salary  # noqa: E402
from app.utils.dates import future_date_kb, validate_not_future_date  # noqa: E402

TZ = ZoneInfo("Asia/Tashkent")
TODAY = date(2026, 12, 18)
TOMORROW = date(2026, 12, 19)
T = get_texts("uz")


def run(coro):
    return asyncio.get_event_loop().run_until_complete(coro)


# ============================== soxta Google Sheets (yo'qlama varag'i) ==============================
_REF = re.compile(r"(?<![A-Za-z0-9_.$])(\$?)([A-Z]{1,3})(\$?)(\d+)(?![A-Za-z0-9_(])")


def _col(letters):
    n = 0
    for ch in letters:
        n = n * 26 + ord(ch) - 64
    return n - 1


def _shift_refs(formula, at_row, delta):
    """Sheets: qator qo'shilganda/o'chirilganda `at_row` (1 dan) va undan keyingi qatorlarga havolalar siljiydi."""
    if not isinstance(formula, str) or not formula.startswith("="):
        return formula
    parts = formula.split('"')
    for i in range(0, len(parts), 2):
        parts[i] = _REF.sub(lambda m: m.group(0) if int(m.group(4)) < at_row else
                            f"{m.group(1)}{m.group(2)}{m.group(3)}{int(m.group(4)) + delta}", parts[i])
    return '"'.join(parts)


class FakeWs:
    def __init__(self, title, rows, width=36):
        self.title, self.id = title, 7
        self.width = width
        self.cells = [list(r) + [""] * (width - len(r)) for r in rows]
        self.fmt = [[None] * width for _ in rows]           # (r, c) -> format nomi
        self.updates = []
        self.bg = {}                                         # (r, c) 0 dan -> backgroundColor

    @property
    def col_count(self):
        return self.width

    @property
    def row_count(self):
        return len(self.cells)

    def _render(self, v):
        return "0" if isinstance(v, str) and v.startswith("=") else ("" if v is None else str(v))

    def get_all_values(self):
        out = [[self._render(v) for v in r] for r in self.cells]
        while out and not any(out[-1]):
            out.pop()
        return [list(r) for r in out]

    def col_values(self, col, value_render_option=None):
        vals = [r[col - 1] if value_render_option == "FORMULA" else self._render(r[col - 1]) for r in self.cells]
        while vals and vals[-1] in ("", None):
            vals.pop()
        return ["" if v is None else v for v in vals]

    def batch_update(self, data, **kw):
        for d in data:
            self.update(range_name=d["range"], values=d["values"])

    def row_values(self, row, value_render_option=None):
        line = self.cells[row - 1]
        vals = [("" if v is None else v) if value_render_option == "FORMULA" else self._render(v) for v in line]
        while vals and vals[-1] == "":
            vals.pop()
        return vals

    def update(self, values=None, range_name=None, value_input_option=None, **kw):
        a, _, b = range_name.partition(":")
        m = re.fullmatch(r"([A-Z]+)(\d+)", a)
        c0, r0 = _col(m.group(1)), int(m.group(2))
        for i, line in enumerate(values):
            while len(self.cells) < r0 + i:
                self.cells.append([""] * self.width)
                self.fmt.append([None] * self.width)
            for j, v in enumerate(line):
                self.cells[r0 - 1 + i][c0 + j] = v
        self.updates.append(range_name)

    def batch_clear(self, ranges):
        for rng in ranges:
            a, _, b = rng.partition(":")
            ma, mb = re.fullmatch(r"([A-Z]+)(\d+)", a), re.fullmatch(r"([A-Z]+)(\d+)", b)
            for r in range(int(ma.group(2)), int(mb.group(2)) + 1):
                for c in range(_col(ma.group(1)), _col(mb.group(1)) + 1):
                    self.cells[r - 1][c] = ""

    def snapshot(self, r0, r1):
        """[r0, r1] (1 dan) qatorlarning qiymat + format nusxasi."""
        return [(list(self.cells[i]), list(self.fmt[i])) for i in range(r0 - 1, r1)]


class FakeBook:
    def __init__(self, ws):
        self.ws, self.requests = ws, []

    def worksheet(self, name):
        from gspread.exceptions import WorksheetNotFound
        if name != self.ws.title:
            raise WorksheetNotFound(name)
        return self.ws

    def batch_update(self, body):
        ws = self.ws
        for req in body["requests"]:
            self.requests.append(req)
            kind, b = next(iter(req.items()))
            if kind == "insertDimension":
                k = b["range"]["startIndex"]
                ws.cells = [[_shift_refs(v, k + 1, 1) for v in r] for r in ws.cells]
                ws.cells.insert(k, [""] * ws.width)
                ws.fmt.insert(k, list(ws.fmt[k - 1]) if b.get("inheritFromBefore") else [None] * ws.width)
            elif kind == "deleteDimension":
                k0, k1 = b["range"]["startIndex"], b["range"]["endIndex"]
                del ws.cells[k0:k1]
                del ws.fmt[k0:k1]
                ws.cells = [[_shift_refs(v, k1 + 1, -(k1 - k0)) for v in r] for r in ws.cells]
            elif kind == "copyPaste":
                s, d = b["source"], b["destination"]
                assert b["pasteType"] == "PASTE_FORMAT"
                for i in range(d["endRowIndex"] - d["startRowIndex"]):
                    for c in range(d["startColumnIndex"], min(d["endColumnIndex"], ws.width)):
                        ws.fmt[d["startRowIndex"] + i][c] = ws.fmt[s["startRowIndex"] + i][c]
            elif kind == "repeatCell":
                r = b["range"]
                pattern = b["cell"]["userEnteredFormat"].get("numberFormat", {}).get("pattern")
                color = b["cell"]["userEnteredFormat"].get("backgroundColor")
                for i in range(r["startRowIndex"], r["endRowIndex"]):
                    for c in range(r["startColumnIndex"], r["endColumnIndex"]):
                        if pattern:
                            ws.fmt[i][c] = pattern
                        if color:
                            ws.bg[(i, c)] = color
            else:
                raise AssertionError(kind)


class FakeSheets:
    def __init__(self, ws):
        self.spreadsheet = FakeBook(ws)

    async def run(self, fn, *args):
        return fn(*args)


SAL, PAY = 32, 33            # AG, AH (kunlar: B..AF = 1..31)


def _block(title, days, workers, first_row):
    """(qatorlar, formatlar): sarlavha, kun raqamlari, ishchilar (ism, oylik), «Жами» qatori."""
    rows = [["", title], ["Исм"] + [str(d) for d in range(1, days + 1)] + [""] * (31 - days)
            + ["Oylik maosh", "Oy uchun berilishi kerak bo'lgan maosh"]]
    for k, (name, salary) in enumerate(workers):
        r = first_row + 2 + k
        line = [name] + [""] * 31 + [salary, f'=AG{r}-AG{r}/26*COUNTIF(B{r}:AF{r},"-")']
        rows.append(line)
    last = first_row + 1 + len(workers)
    rows.append(["Жами"] + [""] * 32 + [f"=SUM(AH{first_row + 2}:AH{last})"])
    return rows


def make_sheet():
    nov = _block("Ноябрь", 30, [("Ali", 2000000), ("Behruz", 2000000), ("Sanjar", 2500000)], 1)   # 1..6
    gap = [[""], [""]]                                                                              # 7..8
    dec = _block("Декабрь", 31, [("Ali", 2000000), ("Бехруз", 2000000), ("Санжар", 2500000)], 9)  # 9..14
    ws = FakeWs("Davomat 2026", nov + gap + dec)
    for r in range(len(ws.cells)):                      # chegaralar + yakshanba/shanba ranglari
        for c in range(ws.width):
            ws.fmt[r][c] = "border"
        if r >= 10:                                     # dekabr kun ustunlari: 5, 6, 12, 13 ... (shanba/yakshanba)
            for d in (5, 6, 12, 13, 19, 20, 26, 27):
                ws.fmt[r][d] = "weekend"
    return ws


def service(ws=None):
    ws = ws or make_sheet()
    return AttendanceService(FakeSheets(ws), "Davomat {year}"), ws


# ============================== soxta Telegram ==============================
class Msg:
    def __init__(self, text=""):
        self.text, self.answers = text, []

    async def answer(self, text, reply_markup=None, **kw):
        self.answers.append(SimpleNamespace(text=text, kb=reply_markup))
        return self

    async def edit_text(self, text, reply_markup=None, **kw):
        return await self.answer(text, reply_markup)

    async def edit_reply_markup(self, reply_markup=None, **kw):
        return self


class Cb:
    def __init__(self):
        self.message, self.alerts = Msg(), []

    async def answer(self, text=None, show_alert=False, **kw):
        self.alerts.append(text)


def user(role, uid=1):
    return SimpleNamespace(id=uid, full_name="Test", username="", phone="+998900000000", role=role, real_role=role,
                           lang="uz", is_active=True, master_name="", worker_name=None)


def fsm(uid=1):
    return FSMContext(storage=MemoryStorage(), key=StorageKey(bot_id=1, chat_id=uid, user_id=uid))


def settings():
    return SimpleNamespace(timezone=TZ, boss_ids=(), admin_ids=())


def buttons(kb):
    return [b for row in kb.inline_keyboard for b in row]


class _FrozenDateTime(datetime):
    @classmethod
    def now(cls, tz=None):
        return datetime(TODAY.year, TODAY.month, TODAY.day, 12, 0, tzinfo=tz)


class FixedToday:
    """Handlerlardagi Asia/Tashkent bugungi sanasini 18.12.2026 ga qotiradi (test sanasi kalendarga bog'liq emas)."""

    def __enter__(self):
        import app.utils.dates as D
        self._orig, self._d = D.today_tashkent, D
        D.today_tashkent = lambda tz=None: TODAY
        self._shop, self._att = shop_h._today, att_h._today
        shop_h._today = att_h._today = lambda s: TODAY
        self._dt = ai_confirm.datetime
        ai_confirm.datetime = _FrozenDateTime
        return self

    def __exit__(self, *a):
        self._d.today_tashkent = self._orig
        shop_h._today, att_h._today = self._shop, self._att
        ai_confirm.datetime = self._dt


# ============================== 1. ruxsatlar ==============================
class Permissions(unittest.TestCase):
    def test_only_boss_admin_storekeeper(self):
        for role in (Role.BOSS, Role.ADMIN, Role.STOREKEEPER):
            self.assertTrue(has_permission(role, Permission.MANAGE_WORKERS), role)
            self.assertTrue(wk.can_manage(user(role)))
        for role in (Role.MASTER, Role.WORKER, None):
            self.assertFalse(has_permission(role, Permission.MANAGE_WORKERS), role)

    def test_menu_button_visible_only_for_allowed_roles(self):
        label = T["btn_workers"]

        def texts(kb):
            return [b.text for row in kb.keyboard for b in row]
        self.assertIn(label, texts(main_menu_kb(T, Role.BOSS)))
        self.assertIn(label, texts(main_menu_kb(T, Role.STOREKEEPER)))
        self.assertIn(label, texts(second_menu_kb(T, Role.ADMIN)))
        for role in (Role.MASTER, Role.WORKER):
            self.assertNotIn(label, texts(main_menu_kb(T, role)) + texts(second_menu_kb(T, role)))

    def test_new_top_level_button_changes_keyboard_signature(self):
        from app.services import keyboard_refresh as KR
        from app.keyboards import reply
        before = KR.compute_keyboard_signature("https://x.example/app")
        orig = dict(reply._MAIN)
        try:
            reply._MAIN[Role.BOSS] = tuple(k for k in orig[Role.BOSS] if k != "btn_workers")
            old = KR.compute_keyboard_signature("https://x.example/app")
        finally:
            reply._MAIN.clear()
            reply._MAIN.update(orig)
        self.assertNotEqual(before, old)     # last_kb_sig farqi -> Boss/Sklad klaviaturasi avtomatik yangilanadi

    def test_other_roles_rejected_everywhere(self):
        svc, ws = service()
        before = [list(r) for r in ws.cells]
        for role in (Role.MASTER, Role.WORKER):
            m = Msg(T["btn_workers"])
            run(wk.open_menu(m, T, user(role), fsm(), attendance=svc, settings=settings(), lang="uz"))
            self.assertEqual(m.answers[-1].text, T["wk_denied"])
            for handler in (wk.start_add, wk.start_remove):
                cb = Cb()
                kw = {"attendance": svc, "settings": settings()} if handler is wk.start_remove else {}
                run(handler(cb, T, user(role), fsm(), **kw))
                self.assertEqual(cb.alerts[-1], T["wk_denied"])
            st = fsm()
            run(st.update_data(wk_name="X", wk_salary=1000000))
            run(st.set_state(wk.WkSt.confirm))
            cb = Cb()
            run(wk.do_add(cb, T, user(role), st, attendance=svc, settings=settings()))
            self.assertEqual(cb.alerts[-1], T["wk_denied"])
        self.assertEqual(ws.cells, before)            # jadvalga hech narsa yozilmadi

    def test_ai_tool_gated(self):
        a = AA.AIAgent(api_key="", model="fake", tz=TZ, warehouse=SimpleNamespace(), client=SimpleNamespace())
        for role in (Role.BOSS, Role.ADMIN, Role.STOREKEEPER):
            self.assertIn("draft_worker", {t.name for t in a.tools_for(role)}, role)
        for role in (Role.MASTER, Role.WORKER):
            self.assertNotIn("draft_worker", {t.name for t in a.tools_for(role)}, role)
        self.assertEqual(ai_confirm.KIND_PERMISSION["worker_add"], Permission.MANAGE_WORKERS)


# ============================== 2. qo'shish ==============================
class AddWorker(unittest.TestCase):
    def test_insert_only_into_current_month_after_last_worker(self):
        svc, ws = service()
        nov_before = ws.snapshot(1, 8)
        res = run(svc.add_worker(TODAY, "Olim", 1800000))
        self.assertEqual((res.row, res.month, res.year, res.salary), (14, 12, 2026, 1800000))
        self.assertEqual(ws.snapshot(1, 8), nov_before)              # noyabr bloki o'zgarmadi
        self.assertEqual([ws.cells[r][0] for r in range(10, 15)], ["Ali", "Бехруз", "Санжар", "Olim", "Жами"])
        row = ws.cells[13]
        self.assertEqual(row[SAL], 1800000)
        self.assertEqual(row[PAY], '=AG14-AG14/26*COUNTIF(B14:AF14,"-")')    # formula siljitildi
        self.assertTrue(all(v == "" for v in row[1:32]))                     # kunlar 1..31 bo'sh
        self.assertEqual(ws.fmt[13][5], "weekend")                           # shanba/yakshanba rangi ko'chdi
        self.assertEqual(ws.fmt[13][1], "border")
        self.assertEqual(ws.fmt[13][SAL], '#,##0" uzs"')
        self.assertEqual(ws.cells[14][0], "Жами")                            # jami qatori ustiga yozilmadi,
        self.assertEqual(ws.cells[14][PAY], "=SUM(AH11:AH14)")              # oralig'i yangi ishchigacha kengaydi
        self.assertEqual(ws.cells[12][PAY], '=AG13-AG13/26*COUNTIF(B13:AF13,"-")')   # qo'shni qator butun
        names = run(svc.roster(TODAY)).names
        self.assertEqual(names, ["Ali", "Бехруз", "Санжар", "Olim"])
        self.assertEqual(ws.cells[5][PAY], "=SUM(AH3:AH5)")                 # noyabr jami — o'zgarmadi

    def test_month_is_dynamic_not_hardcoded(self):
        svc, ws = service()
        res = run(svc.add_worker(date(2026, 11, 20), "Olim", 1800000))   # bugun noyabr bo'lsa — noyabr bloki
        self.assertEqual(res.row, 6)
        self.assertEqual(ws.cells[5][0], "Olim")
        self.assertEqual(ws.cells[5][PAY], '=AG6-AG6/26*COUNTIF(B6:AF6,"-")')
        self.assertEqual([ws.cells[r][0] for r in range(11, 14)], ["Ali", "Бехруз", "Санжар"])   # surildi, o'zgarmadi
        self.assertEqual(ws.cells[11][PAY], '=AG12-AG12/26*COUNTIF(B12:AF12,"-")')

    def test_default_salary_and_shift_helper(self):
        svc, _ = service()
        self.assertEqual(run(svc.roster(TODAY)).default_salary, 2000000)
        self.assertEqual(suggest_salary([2500000, None, 2000000, 2000000]), 2000000)
        self.assertEqual(shift_formula('=A$5+B5&"C5"', 2), '=A$5+B7&"C5"')
        from app.services.workers import extend_range_end
        self.assertEqual(extend_range_end("=SUM(AH11:AH13)+SUM(B12:B13)", 11, 13, 14), "=SUM(AH11:AH14)+SUM(B12:B13)")

    def test_full_button_flow(self):
        svc, ws = service()
        boss, st = user(Role.BOSS), fsm()
        m = Msg(T["btn_workers"])
        run(wk.open_menu(m, T, boss, st, attendance=svc, settings=settings(), lang="uz"))
        self.assertIn("Бехруз", m.answers[-1].text)
        labels = [b.text for b in buttons(m.answers[-1].kb)]
        self.assertEqual(labels[:2], [T["wk_btn_add"], T["wk_btn_remove"]])
        with FixedToday():
            cb = Cb()
            run(wk.start_add(cb, T, boss, st))
            self.assertEqual(cb.message.answers[-1].text, T["wk_ask_name"])
            m = Msg("Olim")
            run(wk.take_name(m, T, boss, st, attendance=svc, settings=settings()))
            self.assertIn("2,000,000 uzs", m.answers[-1].text)                  # odatiy oylik taklif qilinadi
            self.assertEqual(run(st.get_state()), wk.WkSt.salary.state)
            m = Msg("2 200 000")
            run(wk.take_salary(m, T, boss, st, settings=settings(), lang="uz"))
            card = m.answers[-1].text
            for part in ("Olim", "2,200,000 uzs", "Dekabr 2026"):
                self.assertIn(part, card)
            self.assertEqual([b.text for b in buttons(m.answers[-1].kb)], [T["wk_btn_confirm_add"], T["wk_btn_cancel"]])
            cb = Cb()
            run(wk.do_add(cb, T, boss, st, attendance=svc, settings=settings(), lang="uz"))
            done = cb.message.answers[-1].text
        for part in ("Olim", "Dekabr 2026", "<b>14</b>", "2,200,000 uzs"):
            self.assertIn(part, done)
        self.assertEqual(ws.cells[13][0], "Olim")
        self.assertIsNone(run(st.get_state()))

    def test_small_salary_is_not_scaled(self):
        st = fsm()
        run(st.update_data(wk_name="Olim"))
        run(st.set_state(wk.WkSt.salary))
        m = Msg("2000")
        run(wk.take_salary(m, T, user(Role.STOREKEEPER), st, settings=settings(), lang="uz"))
        self.assertIn("2,000 uzs", m.answers[-1].text)                           # aynan yozilgani, ×1000 yo'q
        self.assertEqual(run(st.get_state()), wk.WkSt.confirm.state)


# ============================== 3. o'xshash ism ==============================
class Similar(unittest.TestCase):
    def test_helper_matches(self):
        names = ["Ali", "Бехруз", "Санжар"]
        self.assertEqual(similar_workers("Behruz", names), ["Бехруз"])
        self.assertEqual(similar_workers("  behruz ", names), ["Бехруз"])
        self.assertEqual(similar_workers("Sanjar", names), ["Санжар"])
        self.assertEqual(similar_workers("АЛИ", names), ["Ali"])
        self.assertEqual(similar_workers("Olim", names), [])

    def test_handler_asks_confirmation(self):
        svc, ws = service()
        boss = user(Role.STOREKEEPER)
        for raw, existing in (("Behruz", "Бехруз"), ("ali", "Ali"), ("Sanjar", "Санжар")):
            st = fsm()
            run(st.set_state(wk.WkSt.name))
            m = Msg(raw)
            run(wk.take_name(m, T, boss, st, attendance=svc, settings=settings()))
            self.assertEqual(m.answers[-1].text, T["wk_similar"].format(existing_name=existing))
            self.assertEqual([b.text for b in buttons(m.answers[-1].kb)],
                             [T["wk_btn_same"], T["wk_btn_force"], T["wk_btn_cancel"]])
            self.assertEqual(run(st.get_state()), wk.WkSt.similar.state)
        cb = Cb()                                                    # ✅ Ha, bu eski ishchi — bekor
        run(wk.same_worker(cb, T, st))
        self.assertIsNone(run(st.get_state()))
        st = fsm()
        run(st.set_state(wk.WkSt.name))
        run(wk.take_name(Msg("Behruz"), T, boss, st, attendance=svc, settings=settings()))
        cb = Cb()                                                    # ➕ baribir — maosh bosqichiga
        run(wk.force_new(cb, T, boss, st))
        self.assertEqual(run(st.get_state()), wk.WkSt.salary.state)
        self.assertEqual(len(ws.cells), 14)                          # hali hech narsa yozilmadi

    def test_ai_similar_requires_force(self):
        svc, _ = service()
        a = AA.AIAgent(api_key="", model="fake", tz=TZ, warehouse=SimpleNamespace(), client=SimpleNamespace(),
                       attendance=svc)
        a.drafts, a.today = DraftStore(), lambda: TODAY
        c = AA.Ctx(user_id=1, role=Role.BOSS, lang="uz", name="Boss")
        res = run(a._w_worker(c, action="add", name="Behruz", salary="2 mln"))
        self.assertEqual(res["existing"], "Бехруз")
        res = run(a._w_worker(c, action="add", name="Behruz", salary="2 mln", force="yes"))
        self.assertEqual(res["status"], "awaiting_user_confirmation")
        self.assertEqual(c.drafts[-1].payload["salary"], 2000000)


# ============================== 4. o'chirish ==============================
class RemoveWorker(unittest.TestCase):
    def test_deletes_only_target_row_in_current_month(self):
        svc, ws = service()
        nov_before = ws.snapshot(1, 8)
        ali, sanjar = ws.snapshot(11, 11)[0], ws.snapshot(13, 13)[0]
        res = run(svc.remove_worker(TODAY, 12, "Бехруз"))
        self.assertEqual(res.row, 12)
        self.assertEqual(ws.snapshot(1, 8), nov_before)                      # noyabrda Behruz qoldi
        self.assertEqual(run(svc.worker_names(2026, 11))[:3], ["Ali", "Behruz", "Sanjar"])
        self.assertEqual([ws.cells[r][0] for r in range(10, 13)], ["Ali", "Санжар", "Жами"])
        self.assertEqual(ws.snapshot(11, 11)[0], ali)                       # qo'shni qatorlar butun
        self.assertEqual(ws.cells[11][PAY], '=AG12-AG12/26*COUNTIF(B12:AF12,"-")')
        self.assertEqual(ws.cells[11][SAL], sanjar[0][SAL])
        self.assertEqual(len(ws.cells), 13)

    def test_not_found_and_last_worker(self):
        svc, ws = service()
        with self.assertRaises(WorkerError) as e:
            run(svc.remove_worker(TODAY, 4, "Behruz"))                      # noyabr bloki qatori — tegilmaydi
        self.assertEqual(e.exception.code, "moved")
        run(svc.remove_worker(TODAY, 11, "Ali"))
        run(svc.remove_worker(TODAY, 11, "Бехруз"))
        with self.assertRaises(WorkerError) as e:
            run(svc.remove_worker(TODAY, 11, "Санжар"))
        self.assertEqual(e.exception.code, "last")

    def test_button_flow(self):
        svc, ws = service()
        boss, st = user(Role.BOSS), fsm()
        with FixedToday():
            cb = Cb()
            run(wk.start_remove(cb, T, boss, st, attendance=svc, settings=settings(), lang="uz"))
            names = [b.text for b in buttons(cb.message.answers[-1].kb)]
            self.assertEqual(names, ["👤 Ali · 2,000,000 uzs (11-qator)", "👤 Бехруз · 2,000,000 uzs (12-qator)",
                                     "👤 Санжар · 2,500,000 uzs (13-qator)", T["wk_btn_cancel"]])
            cb = Cb()
            run(wk.pick_remove(cb, wk.WkCb(a="rmpick", i=12), T, boss, st))
            self.assertEqual(cb.message.answers[-1].text, T["wk_remove_confirm"].format(
                worker_name="Бехруз · 2,000,000 uzs (12-qator)"))
            self.assertEqual([b.text for b in buttons(cb.message.answers[-1].kb)],
                             [T["wk_btn_confirm_remove"], T["wk_btn_cancel"]])
            cb = Cb()
            run(wk.do_remove(cb, wk.WkCb(a="rmok", i=12), T, boss, st, attendance=svc, settings=settings()))
        self.assertEqual(cb.message.answers[-1].text, 
                         "✅ «Бехруз · 2,000,000 uzs (12-qator)» joriy oy ro'yxatidan o'chirildi.")
        self.assertEqual([ws.cells[r][0] for r in range(10, 12)], ["Ali", "Санжар"])


# ============================== 5. kelajak sana ==============================
def agent(**kw):
    a = AA.AIAgent(api_key="", model="fake", tz=TZ, warehouse=SimpleNamespace(), client=SimpleNamespace(), **kw)
    a.drafts, a.today = DraftStore(), lambda: TODAY
    return a


def actx(role=Role.ADMIN):
    return AA.Ctx(user_id=1, role=role, lang="uz", name="Admin")


WARN = "⚠️ Bu sana hali kirib kelmagan: 19.12.2026\nBugungi sana: 18.12.2026. Kelajakdagi sanaga ma'lumot kiritib bo'lmaydi."
TODAY_BTN = "📅 Bugungi sana (18.12.2026) bilan kiritish"


class Recorder:
    """Har qanday yozuvni qayd qiladi (Sheets / SQLite o'rnida)."""

    def __init__(self):
        self.calls = []

    def __getattr__(self, name):
        async def rec(*a, **kw):
            self.calls.append((name, a))
            return None
        return rec


class FutureDates(unittest.TestCase):
    def setUp(self):
        clock = FixedToday()
        clock.__enter__()
        self.addCleanup(clock.__exit__)

    def test_validator(self):
        self.assertEqual(validate_not_future_date(TODAY, TODAY), (True, None))
        self.assertEqual(validate_not_future_date(date(2026, 12, 1), TODAY), (True, None))
        ok, msg = validate_not_future_date(TOMORROW, TODAY)
        self.assertFalse(ok)
        self.assertEqual(msg, WARN)
        ok, msg = validate_not_future_date(TOMORROW, TODAY, lang="ru")
        self.assertIn("19.12.2026", msg)
        kb = future_date_kb(T, TODAY, "x:today", "x:no")
        self.assertEqual([b.text for b in buttons(kb)], [TODAY_BTN, "❌ Bekor qilish"])

    def _assert_blocked(self, res, ctx):
        self.assertEqual(res["status"], "blocked_future_date", res)
        d = ctx.drafts[-1]
        self.assertTrue(d.card.startswith(WARN), d.card)
        kb = ai_confirm.draft_kb(T, d)
        self.assertEqual([b.text for b in buttons(kb)], [TODAY_BTN, "❌ Bekor qilish"])
        self.assertEqual([AiCb.unpack(b.callback_data).a for b in buttons(kb)], ["td", "no"])
        return d

    def test_ai_expense_food_income_debt_blocked(self):
        shop = SimpleNamespace(get_day=lambda d: _async(None), food_sync=None)
        cases = [
            ("other", lambda a, c: a._w_other(c, amount="50000", category="transport",
                                              description="taksi uchun yo'l haqi", date="2026-12-19")),
            ("shop", lambda a, c: a._w_shop(c, amount="120000", date="19.12.2026")),
        ]
        for kind, call in cases:
            a, c = agent(shop=shop), actx()
            d = self._assert_blocked(run(call(a, c)), c)
            self.assertEqual(d.kind, kind)
            self.assertEqual(d.payload["iso"], "2026-12-18")          # tugma bosilsa — faqat bugungi sana

    def test_ai_warehouse_inflow_outflow_blocked(self):
        from app.services.warehouse import Product, WarehouseService
        p = Product(name="Petlya", category="", unit="dona", pack=1, stock=100, avg_price=1000, min_stock=0,
                    status="", row=2)

        class WH:
            async def resolve_name(self, kind, name):
                return name, []

            async def top_names(self, kind, n=5):
                return ["Ali usta", "Мобах"]

            async def last_supplier(self, name):
                return "Мобах"

            async def last_price(self, name):
                return 1000.0

            def today(self):
                return TODAY
        for tool, kwargs in (("_w_inflow", {"quantity": 5, "price_per_unit": 1000, "supplier": "Мобах"}),
                             ("_w_outflow", {"quantity": 3, "recipient": "Ali usta", "purpose": "shkaf"})):
            a, c = agent(), actx()
            a._wh = WH()
            a._resolve = lambda q: _async((p, []))
            res = run(getattr(a, tool)(c, product="Petlya", date="2026-12-19", **kwargs))
            d = self._assert_blocked(res, c)
            self.assertIsNone(d.payload["iso"])                       # None = bugungi sana (tugma bosilgandagina)
        # ombor qatlami: kelajak sana hech qachon yozilmaydi
        svc = WarehouseService.__new__(WarehouseService)
        svc.today = lambda: TODAY
        with self.assertRaises(ValueError):
            svc._past(TOMORROW)
        self.assertIsNone(svc._past(TODAY))

    def test_ai_attendance_blocked(self):
        svc, ws = service()
        a, c = agent(attendance=svc), actx(Role.STOREKEEPER)
        d = self._assert_blocked(run(a._w_attendance(c, date="2026-12-19", everyone_present="yes")), c)
        self.assertEqual(d.payload["iso"], "2026-12-18")
        self.assertEqual(ws.cells[10][18], "")                           # 18-dekabr katagi hali bo'sh

    def test_confirm_gate_blocks_writes_until_today_button(self):
        rec = Recorder()
        a, c = agent(), actx()
        a._debts = rec
        rec.balance = lambda store: _async(SimpleNamespace(debt=0.0))
        rec.stores = lambda: _async(["Мобах"])
        a._store_arg = lambda *x, **k: _async(("Мобах", None))
        res = run(a._w_debt_purchase(c, store="Мобах", amount="3 200 000", date="2026-12-19"))
        d = self._assert_blocked(res, c)
        # «✅ Hammasini tasdiqlash» yoki to'g'ridan-to'g'ri bajarish — DraftFailed, hech narsa yozilmaydi
        ok, text = run(ai_confirm.run_confirmed(d, T, user(Role.ADMIN), debts=rec, settings=settings()))
        self.assertFalse(ok)
        self.assertIn("19.12.2026", text)
        self.assertFalse([x for x in rec.calls if x[0] in ("add_purchase", "purchase", "add")])
        # payload["iso"] kelajak bo'lsa ham (masalan menyu qoralamasi) — himoya
        d2 = ai_confirm.Draft(id="x", user_id=1, kind="other", payload={"iso": "2026-12-19", "category": "t",
                                                                         "description": "d", "amount": 1}, card="c")
        ok, text = run(ai_confirm.run_confirmed(d2, T, user(Role.ADMIN), settings=settings()))
        self.assertFalse(ok)
        self.assertIn("Kelajakdagi sanaga", text)

    def test_today_button_saves_with_today(self):
        saved = []

        class Other:
            tab = "Прочие расходы"

            async def add(self, day, cat, desc, amount, who):
                saved.append(day)
        a, c = agent(), actx()
        run(a._w_other(c, amount="50000", category="transport", description="taksi uchun yo'l haqi",
                       date="2026-12-19"))
        d = c.drafts[-1]
        cb = Cb()
        wh = SimpleNamespace(other=Other(), invalidate=lambda: None, today=lambda: TODAY)
        run(ai_confirm.on_draft(cb, AiCb(a="td", d=d.id), T, user(Role.ADMIN), warehouse=wh, settings=settings(),
                                ai_agent=a))
        self.assertEqual(saved, [TODAY])
        self.assertNotIn("kirib kelmagan", cb.message.answers[-1].text)
        # ❌ bekor — hech narsa yozilmaydi
        run(a._w_other(c, amount="50000", category="transport", description="taksi uchun yo'l haqi",
                       date="2026-12-19"))
        cb = Cb()
        run(ai_confirm.on_draft(cb, AiCb(a="no", d=c.drafts[-1].id), T, user(Role.ADMIN), warehouse=wh,
                                settings=settings(), ai_agent=a))
        self.assertEqual(saved, [TODAY])

    def test_attendance_calendar_future_day(self):
        svc, ws = service()
        calls = []
        svc.load_day = svc.peek_day = lambda d: calls.append(d)
        with FixedToday():
            cb = Cb()
            run(att_h.open_chosen_day(cb, AttCb(action="day", idx=20261219), T, user(Role.STOREKEEPER),
                                      SimpleNamespace(set_draft=lambda *a: None), svc, settings(), None))
        out = cb.message.answers[-1]
        self.assertEqual(out.text, WARN)
        self.assertEqual([b.text for b in buttons(out.kb)], [TODAY_BTN, "❌ Bekor qilish"])
        self.assertEqual([AttCb.unpack(b.callback_data).action for b in buttons(out.kb)], ["open", "menu"])
        self.assertEqual(calls, [])

    def test_attendance_persist_refuses_future(self):
        from app.models import AttendanceDraft
        rec = Recorder()
        draft = AttendanceDraft(day=TOMORROW, names=["Ali"], marks=[None], existing=False)
        cb = Cb()
        with FixedToday():
            ok = run(att_h._persist(cb, T, user(Role.STOREKEEPER), draft, {0: "+"}, rec, rec, settings()))
        self.assertFalse(ok)
        self.assertEqual(rec.calls, [])                                # na Sheets, na SQLite
        self.assertEqual(cb.alerts[-1], WARN)

    def test_food_calendar_and_amount_future_day(self):
        rec = Recorder()
        store = SimpleNamespace(clear_awaiting=lambda uid: None)
        with FixedToday():
            cb = Cb()
            run(shop_h.choose_day(cb, ShopCb(action="day", idx=20261219), T, user(Role.BOSS), store, rec,
                                  settings()))
            out = cb.message.answers[-1]
            self.assertEqual(out.text, WARN)
            self.assertEqual([ShopCb.unpack(b.callback_data).action for b in buttons(out.kb)], ["open", "cancel"])
            m = Msg("120000")
            run(shop_h._save_amount(m, T, user(Role.BOSS), store, rec, rec, settings(), 20261219, 120000))
        self.assertEqual(m.answers[-1].text, WARN)
        self.assertEqual(rec.calls, [])

    def test_dashboard_entry_service_rejects_future(self):
        import inspect
        from app.services import web_server
        self.assertIn('EntryError("future_date")', inspect.getsource(web_server.EntryService))


async def _async_value(v):
    return v


def _async(v):
    return _async_value(v)


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]], verbosity=2)
