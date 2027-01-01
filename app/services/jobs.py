import asyncio
import functools
import logging
from datetime import date, datetime, time, timedelta
from typing import Any, Awaitable, Callable
from zoneinfo import ZoneInfo

from aiogram import Bot
from aiogram.types import BufferedInputFile

from app.services.textfix import drop_zero_skipped
from app.core.permissions import Role
from app.keyboards.inline import attendance_start_kb, digest_kb, report_toggle_kb, shop_enter_kb
from app.keyboards.warehouse import flows_reminder_kb, unpriced_reminder_kb
from app.locales.texts import TEXTS, get_texts, month_name
from app.services.access import safe_send
from app.services.attendance import AttendanceService
from app.services.boss_reports import (
    attendance_day_text,
    format_flows_daily,
    format_flows_period,
    format_shop_daily,
    format_shop_period,
    send_to_bosses,
)
from app.services.attendance_grid import EXCUSED, MINUS, PLUS
from app.services.digest import (
    MONTHLY,
    WEEKLY,
    DigestData,
    ExecDay,
    pdf_lines,
    render_digest,
    render_exec_summary,
    render_flows_daily,
    unpriced_boss_text,
    unpriced_caption,
    unpriced_pdf,
    unpriced_reminder_text,
)
from app.services.flows import FlowDelta, FlowsService
from app.services.stock_alerts import suppressed_keys
from app.storage.suppressions import product_key
from app.services.notify import deliver_once, staff_recipients
from app.services.reports.pdf import build_text_pdf
from app.services.shop import ShopService
from app.services.warehouse import WarehouseService
from app.services.workdays import is_non_working_day
from app.services.worker_notify import notify_workers
from app.storage.attendance_store import AttendanceStore
from app.storage.pending import PendingReport, PendingReports
from app.storage.report_cache import ReportCache
from app.storage.report_log import ReportLog
from app.storage.users import UserRepository
from app.utils.schedule import Period, last_month_end_due, last_saturday_due, periods

logger = logging.getLogger(__name__)

FOOD_REPORT_AT = time(21, 0)          # 🥗 oylik oziq-ovqat PDF (oy oxirgi kuni, Asia/Tashkent)
RETRY_AFTER = timedelta(minutes=10)
_CMP_LABEL = {"weekly": "cmp_label_week", "monthly": "cmp_label_month", "yearly": "cmp_label_year"}


def workdays_only(job):
    """📅 Dam olish kuni (yakshanba yoki rasmiy dam) vazifa umuman ishlamaydi: hech kimga xabar ketmaydi."""
    @functools.wraps(job)
    async def guarded(self, now: datetime) -> None:
        if await is_non_working_day(now.date(), self._attendance):
            return
        await job(self, now)
    return guarded


class OpsScheduler:
    """Kundalik nazorat va avtomatik hisobotlar:

    - 30 daqiqalik qoida: tayyor do'kon xarajati hisoboti bossga yuborilmasa, o'zi yuboradi;
    - yo'qlama: belgilangan vaqtgacha (`attendance_send_at`) bossga yuborilmagan bo'lsa, bot uni kuniga
      BIR marta yuboradi. Yuborilgandan keyingi o'zgarishlar qayta yuborilmaydi;
    - do'kon xarajati: 10:00 eslatma, 11:30 gacha kiritilmasa bossga ogohlantirish (yakshanba dam olish);
    - yo'qlama 14:30 gacha olinmasa bossga ogohlantirish (dushanba-juma);
    - hamma eslatma va muddat o'tgani haqidagi xabarlar BARCHA admin va sklad nazoratchilariga boradi
      (har bir qabul qiluvchi uchun alohida hisobda: yetib bormaganiga qayta uriniladi);
    - bossga boradigan HAR BIR xabarning nusxasi adminga ham yuboriladi (`send_to_bosses`);
    - 17:30: kirim/chiqim kiritilmagan yoki narxi yo'q tovar bo'lsa — sklad xodimlariga eslatma (tugmalar bilan);
    - 18:30: kunlik kirim/chiqim hisoboti (📄 Batafsil) yoki "🚨 bugun hech narsa kiritilmadi" ogohlantirishi;
    - 19:00: kun yopiladi (flows_store);
    - 20:00 (dushanba–shanba): kunlik ijroiya xulosasi — do'kon + davomat + ombor (📄 Batafsil, 📊 Dashboard);
    - shanba 20:30: BITTA haftalik yig'ma hisobot (do'kon + ombor + davomat), oy oxiri 20:30: oylik (+ PDF);
    - yillik hisobotlar (do'kon xarajati, kirim/chiqim) oldingi yil bilan taqqoslanadi;
    - yakshanba va 📅 rasmiy dam kunlari: HECH KIMGA hech qanday avtomatik xabar yuborilmaydi (`workdays_only`);
      haftalik / oylik hisobot va yillik xabar birinchi ish kunida boradi.

    Har daqiqa tekshiradi. Bajarilganlar bazada (ReportLog) belgilanadi: qayta ishga tushirishda
    ikki marta yuborilmaydi, kechikkan vazifa ish vaqti ichida keyinroq bajariladi."""

    def __init__(self, *, bot: Bot, repo: UserRepository, log: ReportLog, pending: PendingReports,
                 attendance: AttendanceService, shop: ShopService, flows: FlowsService, tz: ZoneInfo,
                 report_hour: int, shop_reminder_at: time, shop_deadline_at: time,
                 attendance_deadline_at: time, attendance_send_at: time, flows_report_at: time,
                 activity_check_at: time, auto_send_minutes: int, flow_tabs: dict[str, str],
                 att_store: AttendanceStore, warehouse: WarehouseService, report_cache: ReportCache,
                 flows_reminder_at: time, digest_at: time, summary_at: time = time(20, 0),
                 unpriced_first_minutes: int = 60, unpriced_warn_at: time = time(11, 0),
                 unpriced_deadline_at: time = time(12, 0), checkin_at: time | None = None,
                 backup_at: time | None = None, backup: Callable[[datetime], Awaitable[Any]] | None = None) -> None:
        self._checkin_at, self._backup_at, self._backup_job = checkin_at, backup_at, backup
        self._bot, self._repo, self._log, self._pending = bot, repo, log, pending
        self._attendance, self._shop, self._flows = attendance, shop, flows
        self._tz, self._hour = tz, report_hour
        self._shop_reminder_at, self._shop_deadline_at = shop_reminder_at, shop_deadline_at
        self._att_deadline_at, self._flows_at, self._activity_at = attendance_deadline_at, flows_report_at, activity_check_at
        self._att_send_at = attendance_send_at
        self._att_store = att_store
        self._auto_minutes = auto_send_minutes
        self._tabs = flow_tabs
        self._wh = warehouse
        self._cache = report_cache
        self._flows_rem_at = flows_reminder_at
        self._digest_at = digest_at
        self._summary_at = summary_at
        self._unp_first = timedelta(minutes=unpriced_first_minutes)
        self._unp_warn_at, self._unp_deadline_at = unpriced_warn_at, unpriced_deadline_at
        self._unp_synced: datetime | None = None
        self._retry_at: dict[str, datetime] = {}

    async def run(self) -> None:
        logger.info("Nazorat rejalashtiruvchisi ishga tushdi (%s)", self._tz.key)
        from app.services.notify import scheduled_task
        scheduled_task()                     # ⏰ kunlik hisobotlar 🔕 Test rejimida ham yuboriladi
        while True:
            await self._tick()
            await asyncio.sleep(60)

    async def _tick(self, now: datetime | None = None) -> None:
        now = now or datetime.now(self._tz)
        # Eslatma va muddat xabarlari birinchi turadi: keyingi (sekin) Google Sheets vazifalari ularni kechiktirmasin
        for job in (self._shop_reminder, self._shop_deadline, self._attendance_deadline,
                    self._auto_send, self._attendance_auto_send, self._flows_reminder, self._unpriced_watch,
                    self._flows_daily, self._activity_check, self._exec_summary, self._digests,
                    self._shop_reports,
                    self._flows_reports, self._year_rollover, self._food_monthly,
                    self._evening_checkin, self._backup):
            try:
                await job(now)
            except Exception:
                logger.exception("Vazifa bajarilmadi: %s", job.__name__)

    # ---------------- umumiy yordamchilar ----------------
    async def _daily(self, kind: str, now: datetime, start: time, job: Callable[[], Awaitable[Any]],
                     end: time | None = None) -> None:
        """Vazifa kuniga bir marta: `start` dan keyin (va `end` gacha). job False qaytarsa, qayta uriniladi."""
        clock = now.time()
        if clock < start or (end is not None and clock >= end):
            return
        key = now.date().isoformat()
        if await self._log.was_sent(kind, key) or now < self._retry_at.get(kind, now):
            return
        try:
            done = await job()
        except Exception:
            logger.exception("%s bajarilmadi, 10 daqiqadan keyin qayta uriniladi", kind)
            self._retry_at[kind] = now + RETRY_AFTER
            return
        if done is not False:
            await self._log.mark_sent(kind, key)

    @workdays_only
    async def _evening_checkin(self, now: datetime) -> None:
        """🕕 18:00: FAQAT sklad nazoratchilariga bitta savol (yakshanba va 📅 dam kunlarida — yo'q)."""
        if self._checkin_at is None:
            return

        async def job() -> bool:
            today = now.date()
            from app.handlers.quick import checkin_kb, checkin_text
            n = sum(await self._wh.day_counts(today))
            keepers = [u for u in await self._repo.list_by_role(Role.STOREKEEPER) if getattr(u, "is_active", True)]
            return await deliver_once(self._bot, self._log, keepers, "sklad_checkin", today.isoformat(),
                                      build=lambda t, lang: checkin_text(t, n), markup=checkin_kb)
        await self._daily("sklad_checkin", now, self._checkin_at, job, end=time(21, 0))

    async def _backup(self, now: datetime) -> None:
        """💾 03:30: SQLite nusxasi (gzip) — Admin ga."""
        if self._backup_at is None or self._backup_job is None:
            return
        await self._daily("db_backup", now, self._backup_at, lambda: self._backup_job(now))

    async def _staff(self) -> list:
        """Mas'ul xodimlar: barcha admin va barcha sklad nazoratchilari."""
        return await staff_recipients(self._repo)

    async def _alert_bosses(self, key: str, day: date) -> int:
        return await send_to_bosses(self._bot, self._repo,
                                    lambda t, lang: t[key].format(date=day.strftime("%d.%m.%Y")))

    # ---------------- 30 daqiqalik avto-yuborish ----------------
    @workdays_only
    async def _auto_send(self, now: datetime) -> None:
        cutoff = int(now.timestamp()) - self._auto_minutes * 60
        for item in await self._pending.due(cutoff, kinds=("shop",)):
            try:
                delivered = await self._send_pending(item)
            except Exception:
                logger.exception("Avto-yuborish xatosi: %s %s", item.kind, item.key)
                continue
            if not delivered:
                logger.warning("Avto-yuborish: %s %s hech kimga yetib bormadi", item.kind, item.key)
            await self._pending.mark_sent(item.kind, item.key, int(now.timestamp()), auto=True)
            if delivered:
                await self._notify_auto_sent(item)

    async def _send_pending(self, item: PendingReport) -> int:
        day = date.fromisoformat(item.key)
        if item.kind == "shop":
            found = await self._shop.get_day(day)
            if not found or not found[0] or found[1] is None:
                return 0
            amount, total = found[1], await self._shop.month_total_until(day)
            return await send_to_bosses(self._bot, self._repo,
                                        lambda t, lang: format_shop_daily(t, day, amount, total),
                                        dedup_key=f"shop:{item.key}", via="auto")
        return 0

    async def _notify_auto_sent(self, item: PendingReport) -> None:
        """Avto-yuborilgani haqida xabar: saqlagan xodimga va barcha mas'ul xodimlarga (sklad nazoratchisi
        ham xabardor bo'ladi). Takrorlanmaydi."""
        users = list(await self._staff())
        saver = await self._repo.get(item.user_id) if item.user_id else None
        if saver is not None and saver.is_active and all(u.id != saver.id for u in users):
            users.append(saver)
        day = date.fromisoformat(item.key).strftime("%d.%m.%Y")
        for user in users:
            t = get_texts(user.lang)
            await safe_send(self._bot, user.id,
                            t["auto_sent_notice"].format(minutes=self._auto_minutes, what=t["auto_what_shop"],
                                                         date=day))

    # ---------------- yo'qlama: belgilangan vaqtda BIR martalik avto-yuborish ----------------
    @workdays_only
    async def _attendance_auto_send(self, now: datetime) -> None:
        """Mas'ul xodim yo'qlamani bossga yubormagan bo'lsa, belgilangan vaqtda kuniga bir marta yuboradi.
        Qo'lda yoki avtomatik yuborilgan bo'lsa, qayta yubormaydi. Keyingi tahrirlar ham yuborilmaydi."""
        async def job() -> bool:
            day = now.date()
            data = await self._attendance.peek_day(day)
            if data is None or all(m is None for m in data[1]):
                return True                                     # yo'qlama olinmagan: 14:30 ogohlantirishi bor
            names, marks = data
            async with self._att_store.send_lock:
                if await self._att_store.is_sent(day):
                    return True
                delivered = await send_to_bosses(
                    self._bot, self._repo, lambda t, lang: attendance_day_text(t, day, names, marks, None),
                    dedup_key=f"attendance:{day.isoformat()}", via="auto")
                if delivered == 0:
                    logger.warning("Yo'qlama avto-yuborish: hech bir bossga yetib bormadi, qayta uriniladi")
                    self._retry_at["att_auto_send"] = now + RETRY_AFTER
                    return False
                await self._att_store.mark_sent(day, int(now.timestamp()), auto=True)
            logger.info("Yo'qlama avtomatik yuborildi (%s), bosslar: %d", day.isoformat(), delivered)

            for user in await self._staff():
                t = get_texts(user.lang)
                await safe_send(self._bot, user.id, t["att_auto_sent_notice"].format(
                    date=day.strftime("%d.%m.%Y"), time=self._att_send_at.strftime("%H:%M")))
            await notify_workers(self._bot, self._repo, self._att_store, day, names, marks)
            return True
        await self._daily("att_auto_send", now, self._att_send_at, job)

    # ---------------- do'kon xarajati: eslatma va ogohlantirish ----------------
    @workdays_only
    async def _shop_reminder(self, now: datetime) -> None:
        async def job() -> bool:
            today = now.date()
            if await self._shop.is_entered(today):
                return True
            return await deliver_once(
                self._bot, self._log, await self._staff(), "shop_reminder_to", today.isoformat(),
                build=lambda t, lang: t["shop_reminder"].format(
                    date=today.strftime("%d.%m.%Y"), deadline=self._shop_deadline_at.strftime("%H:%M")),
                markup=shop_enter_kb)
        await self._daily("shop_reminder", now, self._shop_reminder_at, job, end=self._shop_deadline_at)

    @workdays_only
    async def _shop_deadline(self, now: datetime) -> None:
        async def job() -> bool:
            today = now.date()
            if await self._shop.is_entered(today):
                return True
            key = today.isoformat()
            if not await self._log.was_sent("shop_deadline_boss", key):
                await self._alert_bosses("alert_shop_missing", today)
                await self._log.mark_sent("shop_deadline_boss", key)       # qayta urinishda bossga takror bormasin
            return await deliver_once(
                self._bot, self._log, await self._staff(), "shop_overdue_to", key,
                build=lambda t, lang: t["staff_shop_overdue"].format(
                    date=today.strftime("%d.%m.%Y"), deadline=self._shop_deadline_at.strftime("%H:%M")),
                markup=shop_enter_kb)
        await self._daily("shop_deadline", now, self._shop_deadline_at, job)

    # ---------------- yo'qlama: 14:30 ogohlantirish ----------------
    @workdays_only
    async def _attendance_deadline(self, now: datetime) -> None:
        async def job() -> bool:
            today = now.date()
            if today.weekday() == 5 or await self._attendance.is_day_recorded(today):    # shanba ixtiyoriy
                return True
            key = today.isoformat()
            if not await self._log.was_sent("att_deadline_boss", key):
                await self._alert_bosses("alert_att_missing", today)
                await self._log.mark_sent("att_deadline_boss", key)        # qayta urinishda bossga takror bormasin
            return await deliver_once(
                self._bot, self._log, await self._staff(), "att_overdue_to", key,
                build=lambda t, lang: t["staff_att_overdue"].format(
                    date=today.strftime("%d.%m.%Y"), deadline=self._att_deadline_at.strftime("%H:%M")),
                markup=attendance_start_kb)
        await self._daily("att_deadline", now, self._att_deadline_at, job)

    # ---------------- kirim / chiqim ----------------
    @workdays_only
    async def _flows_reminder(self, now: datetime) -> None:
        """17:30 (ish kunlari): bugun kirim/chiqim yo'q YOKI narxi kiritilmagan tovar bo'lsa — eslatma.
        Hammasi joyida bo'lsa, ortiqcha xabar yuborilmaydi."""
        async def job() -> bool:
            today = now.date()
            n_in, n_out = await self._wh.day_counts(today)
            unpriced = len(await self._wh.unpriced())
            if n_in + n_out > 0 and unpriced == 0:
                return True
            deadline = self._flows_at.strftime("%H:%M")

            def build(t: dict[str, str], lang: str) -> str:
                text = t["flows_reminder"].format(deadline=deadline)
                if unpriced:
                    text += t["flows_reminder_unpriced"].format(count=unpriced)
                return text
            return await deliver_once(self._bot, self._log, await self._staff(), "flows_reminder_to",
                                      today.isoformat(), build=build,
                                      markup=lambda t: flows_reminder_kb(t, unpriced))
        await self._daily("flows_reminder", now, self._flows_rem_at, job, end=self._flows_at)

    async def _send_flows_daily(self, day: date, deltas: dict[str, FlowDelta]) -> int:
        """Kunlik kirim/chiqim: qisqacha + 📄 Batafsil (bitta xabar, joyida almashtiriladi)."""
        try:
            unpriced = [r for r in await self._wh.unpriced() if r.day == day]
        except Exception:
            logger.exception("Narxi yo'q tovarlarni o'qib bo'lmadi")
            unpriced = []
        key = day.isoformat()
        sections = {}
        for lang in TEXTS:
            t = get_texts(lang)
            sections[lang] = render_flows_daily(t, day, deltas, format_flows_daily(t, day, deltas, self._tabs),
                                                unpriced)
            await self._cache.save("fd", key, lang, sections[lang])
        return await send_to_bosses(self._bot, self._repo, lambda t, lang: sections[lang]["brief"],
                                    markup=lambda t, lang: report_toggle_kb(t, "fd", key),
                                    dedup_key=f"flows_daily:{key}", via="scheduler")

    @workdays_only
    async def _flows_daily(self, now: datetime) -> None:
        async def job() -> bool:
            today = now.date()
            deltas = await self._flows.preview(today)
            await self._warn_missing_sheets(deltas)
            found = [d for d in deltas.values() if d.sheet_found]
            if not found or not any(d.baseline for d in found):
                return True                       # birinchi ishga tushish: nusxa 19:00 da olinadi
            has_rows = any(d.new_rows for d in found)
            if not has_rows:
                try:
                    has_rows = sum(await self._wh.day_counts(today)) > 0
                except Exception:
                    logger.exception("Kunlik yozuvlarni sanab bo'lmadi")
            if has_rows:
                await self._send_flows_daily(today, deltas)
                return True
            key = today.isoformat()
            if not await self._log.was_sent("flows_none_alert", key):
                at = self._flows_at.strftime("%H:%M")
                await send_to_bosses(self._bot, self._repo, lambda t, lang: t["fd_none_alert"].format(
                    time=at, date=today.strftime("%d.%m.%Y")))
                await self._log.mark_sent("flows_none_alert", key)       # 19:00 da takrorlanmasin
            return True
        await self._daily("flows_daily", now, self._flows_at, job, end=self._activity_at)

    @workdays_only
    async def _activity_check(self, now: datetime) -> None:
        async def job() -> bool:
            today = now.date()
            deltas = await self._flows.commit(today)           # kunni yopadi
            found = [d for d in deltas.values() if d.sheet_found]
            if not found or not any(d.baseline for d in found):
                return True
            key = today.isoformat()
            if not any(d.changed for d in found):
                if not await self._log.was_sent("flows_none_alert", key):      # 18:30 da yuborilmagan bo'lsa
                    await self._alert_bosses("alert_flows_none", today)
                    await self._log.mark_sent("flows_none_alert", key)
            elif (not await self._log.was_sent("flows_daily", key)
                  and any(d.new_rows for d in found)):
                # 18:30 hisoboti yuborilmagan bo'lsa (bot o'chiq bo'lgan), hozir yuboriladi
                await self._send_flows_daily(today, deltas)
                await self._log.mark_sent("flows_daily", key)
            return True
        await self._daily("activity", now, self._activity_at, job)

    async def _warn_missing_sheets(self, deltas: dict[str, FlowDelta]) -> None:
        missing = [self._tabs[k] for k, d in deltas.items() if not d.sheet_found]
        if not missing:
            return
        for admin in await self._repo.list_by_role(Role.ADMIN):
            t = get_texts(admin.lang)
            await safe_send(self._bot, admin.id, t["alert_flows_columns"].format(
                problem=t["rep_flow_sheet_missing"].format(tab=", ".join(missing))))

    # ---------------- davriy hisobotlar ----------------
    async def _once_period(self, kind: str, key: str, now: datetime, fetch: Callable[[], Awaitable[Any]],
                           render: Callable[[dict[str, str], str, Any], str]) -> None:
        if await self._log.was_sent(kind, key):
            return
        if not await self._log.has_any(kind):
            await self._log.mark_sent(kind, key)               # birinchi ishga tushish: eski hisobotni yubormaymiz
            logger.info("%s: boshlang'ich belgi qo'yildi (%s)", kind, key)
            return
        if now < self._retry_at.get(kind, now):
            return
        try:
            data = await fetch()
        except Exception:
            logger.exception("%s hisobot ma'lumotini o'qib bo'lmadi, 10 daqiqadan keyin qayta uriniladi", kind)
            self._retry_at[kind] = now + RETRY_AFTER
            return
        delivered = await send_to_bosses(self._bot, self._repo, lambda t, lang: render(t, lang, data))
        await self._log.mark_sent(kind, key)
        logger.info("%s hisobot yuborildi (%s), bosslar: %d", kind, key, delivered)

    @staticmethod
    def _title(t: dict[str, str], lang: str, p: Period, prefix: str) -> str:
        if p.kind == "weekly":
            return t[f"{prefix}_weekly_title"].format(start=p.start.strftime("%d.%m"), end=p.end.strftime("%d.%m.%Y"))
        if p.kind == "monthly":
            return t[f"{prefix}_monthly_title"].format(month=month_name(lang, p.end.month), year=p.end.year)
        return t[f"{prefix}_yearly_title"].format(year=p.end.year)

    async def _off_days_before(self, day: date) -> list[date]:
        """`day` dan oldingi ketma-ket dam kunlari (eskisi birinchi)."""
        out: list[date] = []
        prev = day - timedelta(days=1)
        while len(out) < 62 and await is_non_working_day(prev, self._attendance):
            out.append(prev)
            prev -= timedelta(days=1)
        return out[::-1]

    # ---------------- 🥗 oy oxirgi kuni 21:00 — oylik oziq-ovqat qarzi PDF Bossga ----------------
    @workdays_only
    async def _food_monthly(self, now: datetime) -> None:
        from app.services.food_report import is_last_day
        from app.services.store_report import send_month_report
        debts = getattr(self._wh, "debts", None)
        if debts is None:
            return
        today = now.date()
        due = today if is_last_day(today) else today.replace(day=1) - timedelta(days=1)
        if due != today and ((today - due).days > 15 or await self._log.was_sent("food_month", due.isoformat())
                             or not await is_non_working_day(due, self._attendance)):
            return                               # faqat oy oxiri dam kuniga to'g'ri kelgan hisobot kechiktiriladi

        async def job() -> bool:                 # 📑 har bir do'kon + 🥗 Oziq-ovqat — bitta PDF
            await send_month_report(self._bot, self._repo, debts, due.year, due.month, self._tz)
            if due != today:
                await self._log.mark_sent("food_month", due.isoformat())
            return True
        await self._daily("food_month" if due == today else "food_month_late", now, FOOD_REPORT_AT, job)

    # ---------------- 📋 20:00 kunlik ijroiya xulosasi (dushanba–shanba) ----------------
    @workdays_only
    async def _exec_summary(self, now: datetime) -> None:
        async def job() -> bool:
            from app.keyboards.inline import exec_report_kb
            from app.services import boss_ledger
            today = now.date()
            key = today.isoformat()
            data = await self._collect_exec_day(today)
            if len(data.errors) >= 3 and not data.ledger:
                raise RuntimeError("ijroiya xulosasi: hech bir bo'limni o'qib bo'lmadi")   # 10 daqiqadan keyin qayta
            sections = {}
            for lang in TEXTS:
                sections[lang] = render_exec_summary(get_texts(lang), lang, data)
                await self._cache.save("es", key, lang, sections[lang])
            n = len(data.ledger)
            # 🌙 Kechki kunlik hisobot: kunning HAMMA yozuvlari bitta interaktiv xabarda (🔁 kuniga bir marta)
            delivered = await send_to_bosses(self._bot, self._repo, lambda t, lang: sections[lang]["brief"],
                                             markup=lambda t, lang: exec_report_kb(t, key, "brief", n),
                                             dedup_key=f"evening:{key}", via="scheduler")
            if delivered:
                closed = await boss_ledger.close_day(key, via="evening")
                for off in await self._off_days_before(today):
                    closed += await boss_ledger.close_day(off.isoformat(), via="evening")
                logger.info("Kechki hisobot yuborildi (%s), bosslar: %d, yozuvlar: %d (yangi: %d)",
                            key, delivered, n, closed)
            elif await boss_ledger.was_sent(f"evening:{key}"):
                return True                                 # boshqa yo'l bilan allaqachon yuborilgan
            else:
                self._retry_at["exec_summary"] = now + RETRY_AFTER
                return False                                # bossga yetmadi — 10 daqiqadan keyin qayta
            return True
        await self._daily("exec_summary", now, self._summary_at, job, end=time(23, 0))

    async def _collect_exec_day(self, day: date) -> ExecDay:
        d = ExecDay(day=day)
        try:
            found = await self._shop.get_day(day)
            d.shop_entered = bool(found and found[0] and found[1] is not None)
            d.shop_amount = found[1] if d.shop_entered else None
            d.shop_month = await self._shop.month_total_until(day)
        except Exception:
            logger.exception("Ijroiya xulosasi: do'kon xarajatini o'qib bo'lmadi")
            d.errors.append("shop")
        try:
            peek = await self._attendance.peek_day(day)
            names, marks = peek if peek else ([], [])
            d.att_recorded = any(m is not None for m in marks)
            for name, mark in zip(names, marks):
                if mark == PLUS:
                    d.came.append(name)
                elif mark == MINUS:
                    d.absent.append(name)
                elif mark == EXCUSED:
                    d.excused.append(name)
                else:
                    d.unmarked += 1
        except Exception:
            logger.exception("Ijroiya xulosasi: davomatni o'qib bo'lmadi")
            d.errors.append("att")
        try:
            d.deltas = await self._flows.preview(day)
        except Exception:
            logger.exception("Ijroiya xulosasi: kirim/chiqimni o'qib bo'lmadi")
            d.errors.append("flows")
        try:
            unpriced = await self._wh.unpriced()
            d.unpriced_total = len(unpriced)
            d.unpriced_today = [r for r in unpriced if r.day == day]
            d.stock_value = await self._wh.stock_value()
            hidden = await suppressed_keys(self._wh)
            d.low = [p for p in await self._wh.low_items() if product_key(p.name) not in hidden]
        except Exception:
            logger.exception("Ijroiya xulosasi: ombor qoldig'ini o'qib bo'lmadi")
            d.errors.append("stock")
        await self._collect_extras(d, day, day)
        try:                                               # 📒 bot yozuvlari (🔕 «Bossga yuborilmasin» — chiqmaydi)
            from app.services import boss_ledger
            d.ledger = [e for off in await self._off_days_before(day)      # dam kunlari yozilib, yuborilmaganlari
                        for e in await boss_ledger.pending(off.isoformat())]
            d.ledger += [e for e in await boss_ledger.entries(day.isoformat())
                         if e.get("status") in (boss_ledger.STATUS_PENDING, boss_ledger.STATUS_SENT)]
        except Exception:
            logger.exception("Kechki hisobot: yozuvlar daftarini o'qib bo'lmadi")
        return d

    # ---------------- 🧾 / 🆕 / 📦 kategoriya / ⚠️ narxsiz — hisobotlar uchun qo'shimcha ma'lumot ----------------
    async def _collect_extras(self, d: Any, start: date, end: date, pstart: date | None = None,
                              pend: date | None = None) -> None:
        """Kunlik xulosa (ExecDay) va yig'ma hisobot (DigestData) uchun umumiy bo'limlar. Har biri alohida:
        bittasi o'qilmasa, qolganlari baribir chiqadi."""
        other = getattr(self._wh, "other", None)
        if other is not None:
            try:
                d.other = await other.summary(start, end)
                if pstart is not None:
                    d.other_prev = await other.summary(pstart, pend)
            except Exception:
                logger.exception("Hisobot: «Прочие расходы» ni o'qib bo'lmadi")
        log = getattr(self._wh, "product_log", None)
        if log is not None:
            try:
                d.new_products = await log.between(start, end)
            except Exception:
                logger.exception("Hisobot: yangi mahsulotlar jurnalini o'qib bo'lmadi")
        try:
            d.cat_values = await self._wh.category_values(await self._flows.rows("outflow", start, end))
        except Exception:
            logger.exception("Hisobot: kategoriyalar bo'yicha qiymatni hisoblab bo'lmadi")
        store = getattr(self._wh, "unpriced_store", None)
        if store is not None:
            try:
                today = datetime.now(self._tz).date().isoformat()
                # Boss nazorati: o'tgan kunlardan qolgan (12:00 muddati o'tgan) narxsiz kirimlar
                d.unpriced_ctl = [it for it in await store.open_items() if it.entry_date < today]
            except Exception:
                logger.exception("Hisobot: narxsiz kirimlar nazoratini o'qib bo'lmadi")

    # ---------------- 💰 narxsiz kirimlar: 1-eslatma, 11:00 ogohlantirish, 12:00 Boss nazorati ----------------
    @workdays_only
    async def _unpriced_watch(self, now: datetime) -> None:
        store = getattr(self._wh, "unpriced_store", None)
        if store is None:
            return
        if self._unp_synced is None or now - self._unp_synced >= timedelta(minutes=10):
            # haqiqiy manba — Приход varag'i (qo'lda yozilgan narxlar ham hisobga olinadi)
            try:
                rows = await self._wh.unpriced()
                today = now.date().isoformat()
                await store.reconcile([(r.row, r.name, r.qty, r.unit, r.day.isoformat() if r.day else today)
                                       for r in rows], int(now.timestamp()))
                self._unp_synced = now
            except Exception:
                logger.exception("Narxsiz kirimlarni Приход bilan moslab bo'lmadi")
                return
        items = await store.open_items()
        if not items:
            return
        today = now.date()
        ts = int(now.timestamp())
        if time(8, 0) <= now.time() < time(20, 0):
            due = [it for it in items if it.first_reminded is None and ts - it.created_at >= self._unp_first.total_seconds()]
            if due:
                await self._send_unpriced(items, today, "unp_first")
                await store.mark([it.id for it in due], "first_reminded", ts)
        key = today.isoformat()
        if self._unp_warn_at <= now.time() < self._unp_deadline_at and not await self._log.was_sent("unp_warn", key):
            late = [it for it in items if it.entry_date < key or it.first_reminded is not None]
            if late:
                await self._send_unpriced(items, today, "unp_warn")
                await store.mark([it.id for it in late], "second_reminded", ts)
            await self._log.mark_sent("unp_warn", key)
        if now.time() >= self._unp_deadline_at and not await self._log.was_sent("unp_escalate", key):
            overdue = [it for it in items if it.entry_date < key]
            if overdue:
                await store.mark([it.id for it in overdue if it.escalated_at is None], "escalated_at", ts)
                await send_to_bosses(self._bot, self._repo,
                                     lambda t, lang: t["unp_boss_head"].format(n=len(overdue)),
                                     document=lambda t, lang: (unpriced_pdf(t, overdue, today, self._tz),
                                                               t["unp_pdf_file"], ""))
            await self._log.mark_sent("unp_escalate", key)

    async def _send_unpriced(self, items: list, today: date, kind: str) -> None:
        """Sklad nazoratchilariga (bo'lmasa — adminlarga): 1 ta ixcham PDF (narxi_yoq_tovarlar.pdf) + qisqa izoh va
        [💰 Birma-bir] tugmasi — uzun matn yuborilmaydi."""
        users = await self._repo.list_by_role(Role.STOREKEEPER) or await self._repo.list_by_role(Role.ADMIN)
        for user in users:
            t = get_texts(user.lang)
            caption = unpriced_caption(t, items, today, strict=kind == "unp_warn", deadline=self._unp_deadline_at)
            try:
                data = await asyncio.to_thread(unpriced_pdf, t, items, today, self._tz)
                await self._bot.send_document(user.id, BufferedInputFile(data, filename=t["unp_pdf_file"]),
                                              caption=caption, reply_markup=unpriced_reminder_kb(t, len(items)))
            except Exception:
                logger.warning("Narxsiz PDF yuborilmadi (%s) — matn bilan", user.id, exc_info=True)
                await safe_send(self._bot, user.id, unpriced_reminder_text(t, items, today, strict=kind == "unp_warn",
                                                                          deadline=self._unp_deadline_at),
                                reply_markup=unpriced_reminder_kb(t, len(items)))

    # ---------------- 📅 yangi yilga o'tish: 1-yanvar 00:05 ----------------
    async def _year_rollover(self, now: datetime) -> None:
        """Varaqlar dam kunida ham almashadi (jim); hisobot va Admin xabari birinchi ish kunida boradi."""
        if now.month != 1 or now.time() < time(0, 5):
            return
        key = str(now.year)
        quiet = await is_non_working_day(now.date(), self._attendance)
        if now < self._retry_at.get("year_rollover", now):
            return
        from app.services import rollover
        if not await self._log.was_sent("year_books", key):           # «Davomat» va «Магазин»
            if await rollover.ensure_year_books(self._attendance, self._shop, now.year):
                await self._log.mark_sent("year_books", key)
            else:
                self._retry_at["year_rollover"] = now + timedelta(minutes=30)
        if not await self._log.was_sent("year_rollover", key):
            if now.day > 20:
                return
            try:
                res = await rollover.rollover_new_year(
                    self._wh, now.year, bot=None if quiet else self._bot, repo=self._repo, flows=self._flows,
                    shop=self._shop)
            except Exception:
                logger.exception("Yangi yilga o'tib bo'lmadi — 30 daqiqadan keyin qayta uriniladi")
                self._retry_at["year_rollover"] = now + timedelta(minutes=30)
                return
            await self._log.mark_sent("year_rollover", key)
            if res.nothing:
                return
            for lang in TEXTS:
                text = drop_zero_skipped(get_texts(lang)["ro_done"], len(res.skipped_no_price)).format(
                    year=now.year, n=len(res.carried), value=f"{round(res.carried_value):,}".replace(",", " "),
                    skipped=len(res.skipped_no_price), old=now.year - 1)
                await self._cache.save("ro", key, lang, {"text": text})
        if quiet or now.day > 20 or await self._log.was_sent("year_notice", key):
            return
        saved = {lang: await self._cache.get("ro", key, lang) for lang in TEXTS}
        if not any(saved.values()):
            return
        await rollover.send_annual_report(self._wh, now.year, self._bot, self._repo, flows=self._flows,
                                          shop=self._shop)          # dam kunida o'tilgan bo'lsa — endi yuboriladi
        for user in await self._repo.list_by_role(Role.ADMIN):
            cached = saved.get(user.lang) or next(v for v in saved.values() if v)
            await safe_send(self._bot, user.id, cached["text"])
        await self._log.mark_sent("year_notice", key)


    # ---------------- 📊 yig'ma hisobotlar: shanba 20:30 va oy oxiri 20:30 ----------------
    @workdays_only
    async def _digests(self, now: datetime) -> None:
        w_due = last_saturday_due(now, self._digest_at).date()           # shanba
        w_start = w_due - timedelta(days=5)                                # dushanba
        m_due = last_month_end_due(now, self._digest_at).date()          # oyning oxirgi kuni
        m_start = m_due.replace(day=1)
        m_prev_end = m_start - timedelta(days=1)
        for kind, key, start, end, pstart, pend in (
                (WEEKLY, w_due.isoformat(), w_start, w_due, w_start - timedelta(days=7), w_due - timedelta(days=7)),
                (MONTHLY, f"{m_due.year}-{m_due.month:02d}", m_start, m_due, m_prev_end.replace(day=1), m_prev_end)):
            log_kind = f"digest_{kind}"
            if await self._log.was_sent(log_kind, key):
                continue
            if not await self._log.has_any(log_kind):
                await self._log.mark_sent(log_kind, key)       # birinchi ishga tushish: eski davr yuborilmaydi
                logger.info("%s: boshlang'ich belgi qo'yildi (%s)", log_kind, key)
                continue
            if now < self._retry_at.get(log_kind, now):
                continue
            data = await self._collect_digest(kind, start, end, pstart, pend)
            if len(data.errors) == 3:
                logger.warning("%s: hech bir bo'limni o'qib bo'lmadi, 10 daqiqadan keyin qayta uriniladi", log_kind)
                self._retry_at[log_kind] = now + RETRY_AFTER
                continue
            await self._send_digest(kind, key, data)
            await self._log.mark_sent(log_kind, key)

    async def _collect_digest(self, kind: str, start: date, end: date, pstart: date, pend: date) -> DigestData:
        d = DigestData(kind=kind, start=start, end=end, prev_start=pstart, prev_end=pend)
        try:
            d.shop = await self._shop.period_stats(start, end)
            d.shop_prev = await self._shop.period_stats(pstart, pend)
        except Exception:
            logger.exception("Yig'ma hisobot: do'kon xarajatini o'qib bo'lmadi")
            d.errors.append("shop")
        try:
            d.flows = await self._flows.summary(start, end)
            d.stock_value = await self._wh.stock_value()
            hidden = await suppressed_keys(self._wh)
            low = await self._wh.low_items()
            d.low = [p for p in low if product_key(p.name) not in hidden]
            d.hidden_low = len(low) - len(d.low)
        except Exception:
            logger.exception("Yig'ma hisobot: ombor ma'lumotini o'qib bo'lmadi")
            d.errors.append("wh")
        try:
            d.att = await self._attendance.period_stats(start, end)
        except Exception:
            logger.exception("Yig'ma hisobot: davomatni o'qib bo'lmadi")
            d.errors.append("att")
        await self._collect_extras(d, start, end, pstart, pend)
        return d

    async def _send_digest(self, kind: str, key: str, data: DigestData) -> int:
        sections = {}
        for lang in TEXTS:
            sections[lang] = render_digest(get_texts(lang), lang, data)
            await self._cache.save(kind, key, lang, sections[lang])

        def monthly_pdf(t: dict[str, str], lang: str):
            title = t["dg_pdf_title"].format(month=month_name(lang, data.end.month), year=data.end.year)
            try:
                pdf = build_text_pdf(title, pdf_lines(t, lang, data), self._tz, t.get("pdf_page", "Sahifa {n} / {total}"))
            except Exception:
                logger.exception("Oylik PDF ni yasab bo'lmadi")
                return None
            return pdf, f"hisobot_{key}.pdf", title

        document = monthly_pdf if kind == MONTHLY else None
        delivered = await send_to_bosses(self._bot, self._repo, lambda t, lang: sections[lang]["brief"],
                                         markup=lambda t, lang: digest_kb(t, kind, key), document=document)
        logger.info("Yig'ma hisobot yuborildi (%s %s), bosslar: %d", kind, key, delivered)
        return delivered

    @workdays_only
    async def _shop_reports(self, now: datetime) -> None:
        # haftalik va oylik — yig'ma hisobot ichida; alohida faqat yillik
        for p in [x for x in periods(now, self._hour) if x.kind == "yearly"]:
            async def fetch(p: Period = p):
                return (await self._shop.period_stats(p.start, p.end),
                        await self._shop.period_stats(p.prev_start, p.prev_end))

            def render(t: dict[str, str], lang: str, data: Any, p: Period = p) -> str:
                return format_shop_period(t, lang, self._title(t, lang, p, "rep_shop"), data[0], data[1], p.kind)

            await self._once_period(f"shop_{p.kind}", p.key, now, fetch, render)

    @workdays_only
    async def _flows_reports(self, now: datetime) -> None:
        for p in [x for x in periods(now, self._hour) if x.kind == "yearly"]:
            async def fetch(p: Period = p):
                return (await self._flows.summary(p.start, p.end),
                        await self._flows.summary(p.prev_start, p.prev_end))

            def render(t: dict[str, str], lang: str, data: Any, p: Period = p) -> str:
                return format_flows_period(t, lang, self._title(t, lang, p, "rep_flow"), data[0], data[1],
                                           _CMP_LABEL[p.kind])

            await self._once_period(f"flows_{p.kind}", p.key, now, fetch, render)
