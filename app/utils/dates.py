"""📅 Kelajak sanaga yozuv kiritishdan himoya (barcha kiritish oqimlari uchun yagona tekshiruv).

`validate_not_future_date(target_date)` — Asia/Tashkent bo'yicha bugungi sana bilan solishtiradi:
  • sana <= bugun  -> (True, None)   — odatdagidek saqlanadi;
  • sana  > bugun  -> (False, matn)  — HECH NARSA yozilmaydi (Sheets ham, SQLite ham), foydalanuvchiga
    «⚠️ Bu sana hali kirib kelmagan» xabari va [📅 Bugungi sana (...) bilan kiritish] / [❌ Bekor qilish]
    tugmalari ko'rsatiladi. Bugungi sana bilan faqat tugma aniq bosilgandan keyin saqlanadi.
"""
from __future__ import annotations

from datetime import date, datetime, tzinfo
from typing import Any, Dict, Optional, Tuple
from zoneinfo import ZoneInfo

TASHKENT = ZoneInfo("Asia/Tashkent")

_FALLBACK = {
    "future_date_block": ("⚠️ Bu sana hali kirib kelmagan: {target}\n"
                          "Bugungi sana: {today}. Kelajakdagi sanaga ma'lumot kiritib bo'lmaydi."),
    "future_btn_today": "📅 Bugungi sana ({today}) bilan kiritish",
    "future_btn_cancel": "❌ Bekor qilish",
}


def today_tashkent(tz: Optional[tzinfo] = None) -> date:
    return datetime.now(tz or TASHKENT).date()


def ddmmyyyy(d: date) -> str:
    return d.strftime("%d.%m.%Y")


def _texts(t: Optional[Dict[str, str]] = None, lang: str = "uz") -> Dict[str, str]:
    if t is None:
        try:
            from app.locales.texts import get_texts
            t = get_texts(lang)
        except Exception:
            t = {}
    return {k: (t.get(k) if t and t.get(k) else v) for k, v in _FALLBACK.items()}


def future_date_text(target_date: date, today: date, t: Optional[Dict[str, str]] = None, lang: str = "uz") -> str:
    return _texts(t, lang)["future_date_block"].format(target=ddmmyyyy(target_date), today=ddmmyyyy(today))


def is_future(target_date: Optional[date], today: Optional[date] = None, tz: Optional[tzinfo] = None) -> bool:
    return target_date is not None and target_date > (today or today_tashkent(tz))


def validate_not_future_date(target_date: date, today: Optional[date] = None, tz: Optional[tzinfo] = None,
                             t: Optional[Dict[str, str]] = None, lang: str = "uz") -> Tuple[bool, Optional[str]]:
    """(True, None) — sana bugun yoki o'tgan kun; (False, ogohlantirish matni) — kelajak sana."""
    today = today or today_tashkent(tz)
    if isinstance(target_date, datetime):
        target_date = target_date.date()
    if target_date > today:
        return False, future_date_text(target_date, today, t, lang)
    return True, None


def future_date_kb(t: Optional[Dict[str, str]], today: date, today_cb: str, cancel_cb: str, lang: str = "uz") -> Any:
    """[📅 Bugungi sana (dd.mm.yyyy) bilan kiritish] / [❌ Bekor qilish] — callback_data har oqimning o'zi."""
    from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
    tx = _texts(t, lang)
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=tx["future_btn_today"].format(today=ddmmyyyy(today)), callback_data=today_cb)],
        [InlineKeyboardButton(text=tx["future_btn_cancel"], callback_data=cancel_cb)]])
