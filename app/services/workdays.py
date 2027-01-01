"""📅 Dam olish kuni — YAGONA tekshiruv: yakshanba yoki SQLite dagi rasmiy dam kuni (Asia/Tashkent sanasi).

Dam olish kuni bot O'ZI hech kimga xabar yubormaydi (Admin, Boss, Sklad, Usta, Ishchi): eslatma, muddat,
«kiritilmadi», kunlik / haftalik / oylik hisobot, tanqis PDF. Foydalanuvchi o'zi so'raganlari odatdagidek ishlaydi.

Fon xizmatlari `quiet_today()` dan foydalanadi — u faqat `install()` qilingandan keyin ishlaydi (main.py)."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any, Collection, Optional

_calendar: Any = None               # is_holiday(day) bor obyekt (AttendanceService)
_tz: Any = None


def install(calendar: Any, tz: Any) -> None:
    global _calendar, _tz
    _calendar, _tz = calendar, tz


def uninstall() -> None:
    install(None, None)


async def is_non_working_day(day: date, calendar: Any = None) -> bool:
    if day.weekday() == 6:                                  # yakshanba
        return True
    is_holiday = getattr(calendar if calendar is not None else _calendar, "is_holiday", None)
    return is_holiday is not None and bool(await is_holiday(day))


async def quiet_today(today: Optional[date] = None) -> bool:
    """Bugun fon xabarlari yuborilmaydimi?"""
    if _calendar is None:
        return False
    return await is_non_working_day(today or datetime.now(_tz).date())


def return_day(last_off: date, holidays: Collection[date] = ()) -> date:
    """Dam olishdan keyingi birinchi ish kuni."""
    day = last_off + timedelta(days=1)
    while day.weekday() == 6 or day in holidays:
        day += timedelta(days=1)
    return day
