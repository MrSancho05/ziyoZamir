"""👷 Bitta ishchi davomati, 📅 dam kunlari va 💰 oylik: 🎙 AI va tugma oqimlari uchun yagona karta / natija matnlari.

Ishchi HAR DOIM jadval qatori (row) + shu qatordagi ism bilan aniqlanadi — hech qachon faqat ism bo'yicha emas."""
from __future__ import annotations

import logging
import time
from datetime import date, timedelta
from typing import Any, Dict, List, Optional, Sequence

from app.locales.texts import month_name
from app.services.attendance_grid import EXCUSED, MINUS, PLUS
from app.services.textfix import esc
from app.services.workdays import return_day
from app.services.workers import HolidayResult, MarkResult, Roster, SalaryResult
from app.utils.formatting import format_uzs

logger = logging.getLogger(__name__)
MAX_HOLIDAY_DAYS = 62


def dmy(d: date) -> str:
    return d.strftime("%d.%m.%Y")


def show_name(t: Dict[str, str], w: Any) -> str:
    """Hisobotdagi ism; bir xil / transliteratsiyada bir xil ismlar bo'lsa — «Санжар (35-qator)»."""
    return t["wk_row_note"].format(name=w.name, row=w.row) if getattr(w, "dup", False) else w.name


async def day_status(t: Dict[str, str], attendance, day: date) -> Optional[Dict[str, str]]:
    """«Bugungi holat»: {ko'rsatiladigan ism (dublikatda qator bilan): holat}. Oy bloki yo'q bo'lsa None."""
    from app.services.reports.attendance_pdf import status_from_mark
    marks = await attendance.day_marks(day)
    return None if marks is None else {show_name(t, m): status_from_mark(m.mark) for m in marks}


def money(v: Optional[int]) -> str:
    return format_uzs(v) if v is not None else "—"


def status_word(t: Dict[str, str], mark: Optional[str]) -> str:
    return t[{PLUS: "wk_st_came", MINUS: "wk_st_absent", EXCUSED: "wk_st_excused"}.get(mark or "", "wk_st_none")]


# ---------------- ✏️ bitta ishchi, bitta kun ----------------
def mark_card(t: Dict[str, str], name: str, row: int, day: date, mark: str) -> str:
    return t["wk_mark_card"].format(name=esc(name), row=row, date=dmy(day), status=status_word(t, mark))


async def apply_mark(t: Dict[str, str], attendance, att_store, day: date, row: int, name: str, mark: str,
                     by: Optional[int], bot=None, repo=None) -> str:
    """Google Sheets dagi bitta katak + SQLite nusxasi; kun Bossga yuborilgan bo'lsa — faqat shu ishchiga xabar."""
    res: MarkResult = await attendance.set_mark(day, row, name, mark)
    if att_store is not None:
        try:
            await att_store.record_marks(day, [(name, res.mark)], by, int(time.time()))
            if bot is not None and repo is not None and await att_store.is_sent(day):
                from app.services.worker_notify import notify_workers
                await notify_workers(bot, repo, att_store, day, [name], [res.mark])
        except Exception:
            logger.exception("Yo'qlamani bazaga yozib bo'lmadi")
    marks = await attendance.day_marks(day) if hasattr(attendance, "day_marks") else None
    me = next((m for m in marks or [] if m.row == row), None)       # qator raqami — faqat bir xil ismlarda
    return t["wk_mark_done"].format(name=esc(show_name(t, me) if me is not None else name), row=row, date=dmy(day), status=status_word(t, mark),
                                    salary=money(res.salary), payable=money(res.payable))


# ---------------- 📅 dam kunlari ----------------
def day_list(start: date, end: date) -> List[date]:
    return [start + timedelta(days=i) for i in range((end - start).days + 1)]


def range_text(start: date, end: date) -> str:
    return dmy(start) if start == end else f"{dmy(start)} – {dmy(end)}"


def group_days(days: Sequence[date]) -> List[List[date]]:
    """Ketma-ket kunlar guruhlari (orada faqat yakshanba bo'lsa ham bitta oraliq)."""
    out: List[List[date]] = []
    for d in sorted(days):
        prev = out[-1][-1] if out else None
        if prev is not None and all(x.weekday() == 6 for x in day_list(prev, d)[1:-1]):
            out[-1].append(d)
        else:
            out.append([d])
    return out


def holiday_problem(t: Dict[str, str], r: Any) -> Optional[str]:
    """Kiritilgan oraliq yaroqsizmi: tushunarsiz, juda uzun yoki faqat yakshanba."""
    if r is None or (r[1] - r[0]).days >= MAX_HOLIDAY_DAYS:
        return t["wk_hol_bad"].format(max=MAX_HOLIDAY_DAYS)
    if all(d.weekday() == 6 for d in day_list(*r)):
        return t["wk_hol_sunday"].format(range=range_text(*r))
    return None


def holiday_card(t: Dict[str, str], start: date, end: date, remove: bool = False,
                 known: Sequence[date] = ()) -> str:
    key = "wk_hol_card_rm" if remove else "wk_hol_card"
    days = day_list(start, end)
    shown = " · ".join(dmy(d) for d in days) if len(days) <= 14 else range_text(start, end)
    return t[key].format(range=range_text(start, end), n=len(days), days=shown,
                         back=dmy(return_day(end, set(known))))


def holiday_lines(t: Dict[str, str], holidays: Sequence[date], since: Optional[date] = None,
                  limit: int = 10) -> str:
    """«🔴 31.12.2026 – 03.01.2027 · ishga: 04.01.2027» — e'lon qilingan oraliqlar (oxirgilari)."""
    off = set(holidays)
    groups = [g for g in group_days(holidays) if since is None or g[-1] >= since][-limit:]
    return "\n".join(t["wk_hol_line"].format(range=range_text(g[0], g[-1]), back=dmy(return_day(g[-1], off)))
                     for g in groups) or t["wk_hol_none"]


async def apply_holidays(t: Dict[str, str], attendance, att_store, start: date, end: date, by: Optional[int],
                         remove: bool = False) -> str:
    days = day_list(start, end)
    if remove:
        done = await attendance.cancel_holidays(days)
        return t["wk_hol_removed"].format(range=range_text(start, end), n=len(done))
    res: HolidayResult = await attendance.declare_holidays(days, by)
    if att_store is not None:
        try:
            await att_store.clear_days(res.days)
        except Exception:
            logger.exception("Dam kunlari belgilarini bazadan tozalab bo'lmadi")
    out = t["wk_hol_done"].format(range=range_text(start, end), cleared=res.cleared,
                                  back=dmy(return_day(end, set(await attendance.holidays()))))
    if res.pending:
        lang = t.get("lang_code", "uz")
        out += "\n" + t["wk_hol_pending"].format(months=", ".join(f"{month_name(lang, m)} {y}" for y, m in res.pending))
    return out


# ---------------- 💰 oylik maosh ----------------
def salary_payload(roster: Roster, i: int, new: int) -> Dict[str, Any]:
    return {"row": roster.rows[i], "name": roster.names[i], "old": roster.salaries[i], "salary": int(new),
            "year": roster.year, "month": roster.month}


def salary_card(t: Dict[str, str], p: Dict[str, Any]) -> str:
    return t["wk_sal_card"].format(name=esc(p["name"]), row=p["row"], old=money(p["old"]), new=money(p["salary"]),
                                   month=month_name(t.get("lang_code", "uz"), p["month"]), year=p["year"])


def salary_done(t: Dict[str, str], res: SalaryResult) -> str:
    return t["wk_sal_done"].format(name=esc(res.name), row=res.row, old=money(res.old), new=money(res.new),
                                   month=month_name(t.get("lang_code", "uz"), res.month), year=res.year,
                                   payable=money(res.payable))
