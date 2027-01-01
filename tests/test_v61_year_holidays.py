"""v61: 2026 → 2027 («Davomat», «Магазин») va 📅 dam kunlarida barcha avtomatik xabarlar jim."""
import sys
import unittest
from unittest import mock
from datetime import date, datetime, time, timedelta
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))

import app.handlers  # noqa: E402,F401
from mirror_env import TZ, MirrorWorld, run  # noqa: E402

from app.core.permissions import Role  # noqa: E402
from app.services import ai_agent as AA, rollover, voice_guide as VG, workdays  # noqa: E402
from app.services.attendance import AttendanceService  # noqa: E402
from app.services.jobs import OpsScheduler  # noqa: E402
from app.services.scheduler import ReportScheduler  # noqa: E402
from app.storage.holidays import HolidayStore  # noqa: E402
from app.storage.report_cache import ReportCache  # noqa: E402
from app.storage.report_log import ReportLog  # noqa: E402
from app.utils.date_text import parse_holiday_range  # noqa: E402

WORKERS = ("Олмос", "Бахром", "Сардор", "Максим", "Фуркат", "Санжар", "Бехруз", "Муххамад юсуф")
PHRASE = "31-dekabrdan 4-yanvargacha dam olish kuni"
OFF = [date(2026, 12, 31), date(2027, 1, 1), date(2027, 1, 2), date(2027, 1, 3)]
PAYABLE = "Oy uchun berilishi kerak bo'lgan maosh"


def _month(title, marks):
    rows = [["", title], ["Исм"] + [str(d) for d in range(1, 32)] + ["Oylik maosh", PAYABLE]]
    for name in WORKERS:
        rows.append([name] + [marks if d < 20 else "" for d in range(1, 32)] + [2000000, 1500000])
    return rows


def _shop_month(title, amount):
    return [[title, ""], ["День", "Цена"]] + [[str(d), amount if d < 5 else ""] for d in range(1, 32)] + \
        [["Итог:", "=SUM(B3:B33)"]]


class Base(MirrorWorld):
    def setUp(self):
        super().setUp()
        sheet = self.g.sheet("Магазин 2026")                      # urug' varag'i to'la dekabr bilan almashtiriladi
        for r, row in enumerate(_shop_month("Декабрь", 500000)):
            for c, v in enumerate(row):
                sheet.put(r, c, v)
        self.g.seed("Davomat 2026", _month("Ноябрь", "+") + [[""], [""]] + _month("Декабрь", "-")
                   )
        self.assertTrue(run(self.m.pull(True)))
        self.holidays = HolidayStore(self.db)
        self.att = AttendanceService(self.client, "Davomat {year}", holidays=self.holidays)
        self.addCleanup(workdays.uninstall)

    def hidden(self, title):
        return bool(getattr(self.g.sheet(title), "hidden", False))

    def grid(self, title):
        return [list(r) for r in self.g.rows(title, "FORMULA")]

    def roll(self):
        self.assertTrue(run(rollover.ensure_year_books(self.att, self.shop, 2027)))


class Rollover(Base):
    def test_old_tabs_hidden_untouched_and_new_tabs_are_clean(self):
        run(self.att.declare_holidays(OFF, 1))
        before = {t: self.grid(t) for t in ("Davomat 2026", "Магазин 2026")}
        self.roll()
        for title, grid in before.items():
            self.assertTrue(self.hidden(title), title)
            self.assertEqual(self.grid(title), grid, title)                  # 2026 ma'lumotiga tegilmagan
        att = self.grid("Davomat 2027")
        self.assertFalse(self.hidden("Davomat 2027"))
        self.assertIn("Январь", [str(v) for v in att[0]])
        rows = [r for r in att[2:] if r and str(r[0]).strip()]
        self.assertEqual([r[0] for r in rows], list(WORKERS))                # faqat faol ishchilar, izohsiz
        for r in rows:
            self.assertEqual([v for v in r[1:32] if str(v).strip()], [])     # 2026 belgilari yo'q
            self.assertEqual(float(r[32]), 2000000)
            self.assertEqual(float(str(r[33]).replace(" ", "").replace(",", "").replace("uzs", "")), 2000000)
        shop = self.grid("Магазин 2027")
        self.assertEqual(shop[1][:2], ["День", "Цена"])
        self.assertIn("Январь", [str(v) for v in shop[0]])
        self.assertEqual([r[1] for r in shop[2:33] if len(r) > 1 and str(r[1]).strip()], [])
        self.assertTrue(str(shop[33][1]).startswith("=SUM("))
        for title in ("Davomat 2027", "Магазин 2027"):
            self.assertNotIn("2026", str(self.grid(title)))

    def test_idempotent_and_respects_manual_unhide(self):
        self.roll()
        titles = sorted(t.title for t in self.g.tabs.values())
        grids = {t: self.grid(t) for t in ("Davomat 2027", "Магазин 2027")}
        self.g.sheet("Davomat 2026").hidden = False                          # Admin qo'lda ochdi
        self.roll()
        self.roll()
        self.assertEqual(sorted(t.title for t in self.g.tabs.values()), titles)
        self.assertEqual({t: self.grid(t) for t in grids}, grids)
        self.assertFalse(self.hidden("Davomat 2026"))
        self.assertFalse([t for t in titles if "tayyorlanmoqda" in t])

    def test_old_tab_is_hidden_even_if_new_one_already_exists(self):
        run(self.att.is_day_recorded(date(2027, 1, 4)))
        run(self.att.declare_holidays(OFF, 1))
        run(self.att.roster(date(2027, 1, 4)))                               # yozuv yo'li varaqni o'zi yaratdi
        self.drain()
        self.roll()
        self.assertTrue(self.hidden("Davomat 2026"))

    def test_google_error_is_reported_and_retried(self):
        self.g.down = True
        with mock.patch.object(rollover.logger, "exception") as logged:      # testlarda logging o'chirilgan
            self.assertFalse(run(rollover.ensure_year_books(self.att, self.shop, 2027)))
        self.assertTrue(logged.called)
        self.g.down = False
        self.roll()
        self.assertTrue(self.hidden("Магазин 2026"))

    def test_bot_writes_go_to_2027(self):
        self.roll()
        old = {t: self.grid(t) for t in ("Davomat 2026", "Магазин 2026")}
        day = date(2027, 1, 4)
        names, _marks = run(self.att.load_day(day))
        self.assertEqual(names, list(WORKERS))
        run(self.att.set_marks(day, names, {i: "+" for i in range(len(names))}))
        run(self.shop.set_day(day, 450000, True))
        self.drain()
        self.assertEqual({t: self.grid(t) for t in old}, old)
        self.assertEqual([r[4] for r in self.grid("Davomat 2027")[2:10]], ["+"] * 8)
        self.assertIn("450", str(self.grid("Магазин 2027")[5][1]))


class Holidays(Base):
    def test_phrase_means_31_to_3_and_survives_restart_and_rollover(self):
        self.assertEqual(parse_holiday_range(PHRASE, date(2026, 12, 29)), (OFF[0], OFF[-1]))
        self.assertEqual(AA.parse_short(PHRASE, date(2026, 12, 29))[1],
                         {"start_date": "2026-12-31", "end_date": "2027-01-03"})
        agent = AA.AIAgent("", "", TZ, attendance=self.att)
        agent.today = lambda: date(2026, 12, 29)
        for kw in ({"start_date": "2026-12-31", "resume_date": "2027-01-04"},
                   {"start_date": "31-dekabrdan 4-yanvargacha"}):
            ctx = AA.Ctx(1, Role.ADMIN, "uz", "A")
            res = run(agent._w_holidays(ctx, **kw))
            self.assertEqual(ctx.drafts[0].payload, {"start": "2026-12-31", "end": "2027-01-03"}, res)
            for part in ("31.12.2026", "01.01.2027", "02.01.2027", "03.01.2027", "04.01.2027"):
                self.assertIn(part, ctx.drafts[0].card)
        run(self.att.declare_holidays(OFF, 1))
        self.roll()
        fresh = AttendanceService(self.client, "Davomat {year}", holidays=HolidayStore(self.db))
        self.assertEqual(run(fresh.holidays()), OFF[:3])            # 03.01 — yakshanba (o'zi dam)
        for day in OFF:
            self.assertTrue(run(workdays.is_non_working_day(day, fresh)), day)
        self.assertTrue(run(workdays.is_non_working_day(date(2027, 1, 10), fresh)))      # yakshanba
        self.assertFalse(run(workdays.is_non_working_day(date(2027, 1, 4), fresh)))

    def test_list_command(self):
        run(self.att.declare_holidays(OFF, 1))
        agent = AA.AIAgent("", "fake", TZ, client=SimpleNamespace(), attendance=self.att)
        agent.today = lambda: date(2027, 1, 1)
        reply = run(agent.ask(1, Role.BOSS, "uz", text="Dam olish kunlari ro'yxati"))
        self.assertIn("31.12.2026", reply.text)
        self.assertIn("ishga: 04.01.2027", reply.text)
        tools = {r: {t.name for t in agent.tools_for(r)} for r in Role}
        self.assertIn("list_holidays", tools[Role.STOREKEEPER])
        for role in (Role.MASTER, Role.WORKER):
            self.assertNotIn("list_holidays", tools[role])
        self.assertNotIn("hol_del", VG.card_items(Role.BOSS))
        self.assertIn("hol_list", VG.card_items(Role.BOSS))
        for role in (Role.MASTER, Role.WORKER):
            self.assertFalse([c for c in VG.card_items(role) if c.startswith("hol")])


class Bot:
    def __init__(self):
        self.sent = []

    async def send_message(self, chat_id, text, **kw):
        self.sent.append((chat_id, text))

    async def send_document(self, chat_id, document, **kw):
        self.sent.append((chat_id, kw.get("caption")))


class Silence(Base):
    """Haqiqiy OpsScheduler._tick: dam kunida hech bir rolga hech narsa; 04.01 da yana ishlaydi."""

    def setUp(self):
        super().setUp()
        for i, role in enumerate((Role.ADMIN, Role.BOSS, Role.STOREKEEPER, Role.MASTER, Role.WORKER), start=501):
            run(self.repo.create_pending(i, role.value, None, "uz"))
            run(self.repo.activate(i, role))
        run(self.att.declare_holidays(OFF, 1))
        self.roll()
        self.bot = Bot()
        from app.storage.attendance_store import AttendanceStore
        from app.storage.pending import PendingReports
        self.ops = OpsScheduler(
            bot=self.bot, repo=self.repo, log=ReportLog(self.db), pending=PendingReports(self.db), attendance=self.att,
            shop=self.shop, flows=self.fl, tz=TZ, report_hour=20, shop_reminder_at=time(10, 0),
            shop_deadline_at=time(11, 30), attendance_deadline_at=time(14, 30), attendance_send_at=time(18, 0),
            flows_report_at=time(18, 30), activity_check_at=time(17, 30), auto_send_minutes=30,
            flow_tabs={"inflow": "Приход", "outflow": "Расход"}, att_store=AttendanceStore(self.db),
            warehouse=self.wh, report_cache=ReportCache(self.db), flows_reminder_at=time(17, 30),
            digest_at=time(20, 30), checkin_at=time(18, 0))
        self.reminders = ReportScheduler(self.bot, self.repo, ReportLog(self.db), self.att, TZ, time(13, 30),
                                         time(14, 30))

    def whole_day(self, day):
        for clock in ("09:59", "10:00", "11:29", "11:31", "13:30", "14:31", "17:31", "18:01", "18:31", "20:01",
                      "20:31", "21:01", "23:59"):
            now = datetime.combine(day, time.fromisoformat(clock), tzinfo=TZ)
            run(self.ops._tick(now))
            run(self.reminders._reminder(now))

    def test_holidays_and_sunday_are_silent_then_work_resumes(self):
        for day in (date(2027, 1, 1), date(2027, 1, 2), date(2027, 1, 3), date(2027, 1, 10)):
            self.whole_day(day)
            self.assertEqual(self.bot.sent, [], day)
        run(self.ops._tick(datetime(2027, 1, 4, 11, 31, tzinfo=TZ)))
        texts = " ".join(str(t) for _c, t in self.bot.sent)
        self.assertIn("04.01.2027", texts)
        self.assertTrue({501, 503} <= {c for c, _t in self.bot.sent})          # Boss yuborishini boshqa testlar almashtiradi

    def test_month_report_moves_to_first_working_day(self):
        run(self.att.declare_holidays([date(2027, 1, 30)], 1))               # 31.01 — yakshanba
        with mock.patch("app.services.store_report.send_month_report", autospec=True) as sent:
            for day in (date(2027, 1, 31), date(2027, 2, 1), date(2027, 2, 2)):
                run(self.ops._food_monthly(datetime.combine(day, time(21, 30), tzinfo=TZ)))
        self.assertEqual([(c.args[3:5], ) for c in sent.call_args_list], [((2027, 1),)])

    def test_background_alerts_wait_for_a_working_day(self):
        from app.services.stock_alerts import StockAlerts
        workdays.install(self.att, TZ)
        alerts = StockAlerts(self.bot, self.repo, TZ, self.wh)

        async def off(today=None):
            return True
        with mock.patch("app.services.stock_alerts.quiet_today", off):
            self.assertEqual(run(alerts.immediate(["Ручка"])), 0)
        self.assertEqual(self.bot.sent, [])


class YearNotice(unittest.TestCase):
    def test_rollover_message_formats_money_when_nothing_was_skipped(self):
        from app.locales.texts import get_texts
        from app.services.textfix import drop_zero_skipped
        for lang in ("uz", "cyrl", "ru"):
            text = drop_zero_skipped(get_texts(lang)["ro_done"], 0).format(year=2027, n=3, value="1 500 000",
                                                                           skipped=0, old=2026)
            self.assertIn("1,500,000 uzs", text)
            self.assertNotIn("⛔", text)


class TabFormat(unittest.TestCase):
    def test_year_written_into_the_setting_still_rolls_over(self):
        from app.config import year_tab_format
        self.assertEqual(year_tab_format("Davomat 2026"), "Davomat {year}")
        self.assertEqual(year_tab_format("Магазин 2026"), "Магазин {year}")
        self.assertEqual(year_tab_format("Davomat {year}"), "Davomat {year}")
        self.assertEqual(year_tab_format("Davomat"), "Davomat")


class Guide(unittest.TestCase):
    def test_cards_explain_holidays_without_leaks(self):
        from app.locales.texts import get_texts
        t = get_texts("uz")
        self.assertIn("31-dekabrdan 4-yanvargacha", t["vc_hol"])
        for role in (Role.ADMIN, Role.STOREKEEPER):
            self.assertTrue({"hol", "hol_list", "hol_del"} <= set(VG.card_items(role)))
            for c in VG.categories(role):
                for page in range(VG.pages(role, c)):
                    self.assertLessEqual(len(VG.category_text(t, role, c, page).split("\n\n")) - 1, 3)
        doc = (Path(__file__).resolve().parents[1] / "docs" / "AI_VOICE_GUIDE_UZ.md").read_text(encoding="utf-8")
        for want in ("31-dekabrdan 4-yanvargacha dam olish kuni", "Dam olish kunlari ro'yxati",
                     "2-yanvar dam kunini bekor qil"):
            self.assertIn(want, doc)


if __name__ == "__main__":
    unittest.main()
