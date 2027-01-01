"""👷 Ishchilar (qo'shish / o'chirish): FAQAT Boss, Admin va Sklad nazoratchisi (Permission.MANAGE_WORKERS).

Barcha o'zgarishlar yo'qlama jadvalining JORIY oy blokiga (Asia/Tashkent bugungi sana) yoziladi; eski oylar
bloklari o'zgarmaydi. Keyingi oy bloki oxirgi blokdan nusxa olingani uchun yangi ro'yxatni meros qiladi.

Qo'shish: ism -> o'xshash ism tekshiruvi (kirill/lotin, katta-kichik harf) -> Oylik maosh (odatiy summa tugmasi
yoki qo'lda) -> tasdiqlash kartasi -> jadvalga qator.
O'chirish / 💰 oylik: joriy oy ro'yxati (jadvaldan jonli), har bir tugma — jadval QATORI («ism · oylik (N-qator)»),
shuning uchun bir xil / o'xshash ismlar («Санжар», «Sanjar») aralashmaydi; yozishdan oldin qator qayta tekshiriladi.
✏️ Bitta ishchi davomati va 📅 Dam kunlari — faqat Admin va Sklad nazoratchisi (Permission.MARK_ATTENDANCE)."""
from __future__ import annotations

import logging
from datetime import date, timedelta
from typing import Any, Dict, List, Optional

from aiogram import F, Router
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from app.core.permissions import Permission, has_permission
from app.keyboards.callbacks import WkCb
from app.keyboards.hubs import up
from app.locales.texts import all_texts, menu_texts, month_name
from app.models import User
from app.services import cache_bus, money_input
from app.services import worker_ops as ops
from app.services.attendance import LayoutError, TemplateMissingError
from app.services.attendance_grid import MINUS, PLUS, is_markable_day
from app.services.textfix import esc as escape
from app.services.workers import Roster, WorkerError, clean_worker_name, similar_workers, suggest_salary
from app.utils.date_text import parse_day, parse_holiday_range
from app.utils.dates import validate_not_future_date
from app.utils.formatting import format_uzs

logger = logging.getLogger(__name__)
router = Router(name="workers")

MAX_SALARY = 10**12


class WkSt(StatesGroup):
    card = State()             # 👤 ishchi kartasi
    name = State()
    similar = State()
    salary = State()
    confirm = State()
    remove = State()
    salary_pick = State()
    salary_new = State()
    mark_pick = State()
    mark_day = State()
    mark_set = State()
    holiday = State()


def can_manage(user: Optional[User]) -> bool:
    return user is not None and has_permission(user.role, Permission.MANAGE_WORKERS)


def can_mark(user: Optional[User]) -> bool:
    """✏️ Davomat va 📅 dam kunlari: faqat Admin va Sklad nazoratchisi (Boss — yo'q)."""
    return user is not None and has_permission(user.role, Permission.MARK_ATTENDANCE)


def _today(settings: Any) -> date:
    from app.utils.dates import today_tashkent
    return today_tashkent(getattr(settings, "timezone", None))


def _lang(t: Dict[str, str], lang: Optional[str]) -> str:
    return lang or t.get("lang_code", "uz")


def _b(text: str, a: str, i: int = 0) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=WkCb(a=a, i=i).pack())


def _kb(*rows: List[InlineKeyboardButton]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[list(r) for r in rows if r])


def _cancel_row(t: Dict[str, str]) -> List[InlineKeyboardButton]:
    return [_b(t["wk_btn_cancel"], "cancel")]


async def _show(target: Message, text: str, markup: Optional[InlineKeyboardMarkup], edit: bool) -> None:
    if edit:
        try:
            await target.edit_text(text, reply_markup=markup)
            return
        except Exception:
            pass
    await target.answer(text, reply_markup=markup)


async def _deny(event: Any, t: Dict[str, str], key: str = "wk_denied") -> None:
    if isinstance(event, CallbackQuery):
        await event.answer(t[key], show_alert=True)
    else:
        await event.answer(t[key])


def _ymd(value: int) -> Optional[date]:
    try:
        return date(value // 10000, value // 100 % 100, value % 100)
    except ValueError:
        return None


def worker_label(t: Dict[str, str], w: Dict[str, Any]) -> str:
    return t["wk_row_label"].format(name=w["name"], salary=ops.money(w["old"]), row=w["row"])


async def day_problem(t: Dict[str, str], attendance: Any, day: date, today: date) -> Optional[str]:
    """Shu kunga belgi qo'yib bo'lmasligi sababi: kelajak sana, yakshanba yoki rasmiy dam kuni."""
    ok, warning = validate_not_future_date(day, today, t=t)
    if not ok:
        return warning
    if not is_markable_day(day):
        return t["wk_day_sunday"].format(date=ops.dmy(day))
    if await attendance.is_holiday(day):
        return t["wk_day_holiday"].format(date=ops.dmy(day))
    return None


async def _error(target: Message, t: Dict[str, str], exc: Exception) -> None:
    if isinstance(exc, WorkerError):
        key = {"last": "wk_err_last", "not_found": "wk_err_not_found", "moved": "wk_err_moved"}.get(exc.code, "wk_salary_bad")
        await target.answer(t[key].format(name=escape(exc.name)))
    elif isinstance(exc, TemplateMissingError):
        await target.answer(t["wk_err_template"].format(tab=escape(exc.tab)))
    elif isinstance(exc, LayoutError):
        await target.answer(t["wk_err_layout"])
    else:
        logger.error("Ishchilar ro'yxati xatosi", exc_info=exc)
        await target.answer(t["error"])


async def _roster(target: Message, t: Dict[str, str], attendance: Any, settings: Any):
    try:
        return await attendance.roster(_today(settings))
    except Exception as exc:
        await _error(target, t, exc)
        return None


# ---------------- menyu ----------------
@router.message(StateFilter(WkSt), F.text.in_(menu_texts()) | F.text.startswith("/"))
async def leave_on_menu(message: Message, state: FSMContext) -> None:
    await state.clear()
    raise SkipHandler()


@router.message(F.text.in_(all_texts("btn_workers")))
async def open_menu(message: Message, t: Dict[str, str], user: User, state: FSMContext, attendance: Any = None,
                    settings: Any = None, lang: Optional[str] = None) -> None:
    await state.clear()
    if not can_manage(user):
        await _deny(message, t)
        return
    roster = await _roster(message, t, attendance, settings)
    if roster is None:
        return
    lines = "\n".join(f"{i + 1}. {escape(roster.label(t, i))}" for i in range(len(roster.names))) or t["wk_empty"]
    text = t["wk_menu"].format(month=month_name(_lang(t, lang), roster.month), year=roster.year,
                               n=len(roster.names), list=lines)
    marks = [[_b(t["wk_btn_card"], "cd")]] if roster.names else []
    marks += [[_b(t["wk_btn_mark"], "mk")], [_b(t["wk_btn_holidays"], "hol")]] if can_mark(user) else []
    await message.answer(text, reply_markup=_kb([_b(t["wk_btn_add"], "add")], [_b(t["wk_btn_remove"], "rm")],
                                                [_b(t["wk_btn_salary"], "sal")], *marks, [up(t, "workers")]))


@router.callback_query(WkCb.filter(F.a == "cancel"))
async def cancel(callback: CallbackQuery, t: Dict[str, str], state: FSMContext) -> None:
    await state.clear()
    await callback.answer()
    await _show(callback.message, t["wk_cancelled"], None, True)


# ---------------- ➕ qo'shish ----------------
@router.callback_query(WkCb.filter(F.a == "add"))
async def start_add(callback: CallbackQuery, t: Dict[str, str], user: User, state: FSMContext) -> None:
    if not can_manage(user):
        await _deny(callback, t)
        return
    await callback.answer()
    await state.clear()
    await state.set_state(WkSt.name)
    await _show(callback.message, t["wk_ask_name"], _kb(_cancel_row(t)), True)


@router.message(WkSt.name, F.text)
async def take_name(message: Message, t: Dict[str, str], user: User, state: FSMContext, attendance: Any = None,
                    settings: Any = None) -> None:
    if not can_manage(user):
        await state.clear()
        await _deny(message, t)
        return
    name = clean_worker_name(message.text)
    if len(name) < 2:
        await message.answer(t["wk_name_bad"], reply_markup=_kb(_cancel_row(t)))
        return
    roster = await _roster(message, t, attendance, settings)
    if roster is None:
        await state.clear()
        return
    await state.update_data(wk_name=name, wk_default=roster.default_salary)
    similar = similar_workers(name, roster.names)
    if similar:
        await state.update_data(wk_existing=similar[0])
        await state.set_state(WkSt.similar)
        await message.answer(t["wk_similar"].format(existing_name=escape(similar[0])),
                             reply_markup=_kb([_b(t["wk_btn_same"], "same")], [_b(t["wk_btn_force"], "force")],
                                              _cancel_row(t)))
        return
    await _ask_salary(message, t, state, edit=False)


@router.callback_query(WkSt.similar, WkCb.filter(F.a == "same"))
async def same_worker(callback: CallbackQuery, t: Dict[str, str], state: FSMContext) -> None:
    data = await state.get_data()
    await state.clear()
    await callback.answer()
    await _show(callback.message, t["wk_same_done"].format(name=escape(data.get("wk_existing") or "")), None, True)


@router.callback_query(WkSt.similar, WkCb.filter(F.a == "force"))
async def force_new(callback: CallbackQuery, t: Dict[str, str], user: User, state: FSMContext) -> None:
    if not can_manage(user):
        await _deny(callback, t)
        return
    await callback.answer()
    await _ask_salary(callback.message, t, state, edit=True)


async def _ask_salary(target: Message, t: Dict[str, str], state: FSMContext, edit: bool) -> None:
    data = await state.get_data()
    await state.set_state(WkSt.salary)
    name, default = escape(data.get("wk_name") or ""), data.get("wk_default")
    if default:
        text = t["wk_ask_salary_default"].format(name=name, salary=format_uzs(default))
        kb = _kb([_b(t["wk_btn_default"].format(salary=format_uzs(default)), "def")], _cancel_row(t))
    else:
        text, kb = t["wk_ask_salary"].format(name=name), _kb(_cancel_row(t))
    await _show(target, text, kb, edit)


@router.message(WkSt.salary, F.text)
async def take_salary(message: Message, t: Dict[str, str], user: User, state: FSMContext,
                      settings: Any = None, lang: Optional[str] = None) -> None:
    p = money_input.parse_uzs(message.text)
    value = p.amount if p.status == money_input.OK else None
    if not value or not 0 < value < MAX_SALARY:
        await message.answer(t["wk_salary_bad"], reply_markup=_kb(_cancel_row(t)))
        return
    await _confirm(message, t, user, state, int(value), settings, lang, edit=False)


@router.callback_query(WkSt.salary, WkCb.filter(F.a == "def"))
async def default_salary(callback: CallbackQuery, t: Dict[str, str], user: User, state: FSMContext,
                         settings: Any = None, lang: Optional[str] = None) -> None:
    default = (await state.get_data()).get("wk_default")
    if not default:
        await callback.answer(t["wk_expired"], show_alert=True)
        return
    await callback.answer()
    await _confirm(callback.message, t, user, state, int(default), settings, lang, edit=True)


async def _confirm(target: Message, t: Dict[str, str], user: Optional[User], state: FSMContext, salary: int,
                   settings: Any, lang: Optional[str], edit: bool) -> None:
    if not can_manage(user):
        await state.clear()
        await target.answer(t["wk_denied"])
        return
    data = await state.get_data()
    if not data.get("wk_name"):
        await state.clear()
        await target.answer(t["wk_expired"])
        return
    await state.update_data(wk_salary=salary)
    await state.set_state(WkSt.confirm)
    today = _today(settings)
    text = t["wk_confirm"].format(name=escape(data["wk_name"]), salary=format_uzs(salary),
                                  month=month_name(_lang(t, lang), today.month), year=today.year)
    await _show(target, text, _kb([_b(t["wk_btn_confirm_add"], "ok"), _b(t["wk_btn_cancel"], "cancel")]), edit)


@router.callback_query(WkSt.confirm, WkCb.filter(F.a == "ok"))
async def do_add(callback: CallbackQuery, t: Dict[str, str], user: User, state: FSMContext, attendance: Any = None,
                 settings: Any = None, lang: Optional[str] = None) -> None:
    if not can_manage(user):
        await _deny(callback, t)
        return
    data = await state.get_data()
    await state.clear()
    name, salary = data.get("wk_name"), data.get("wk_salary")
    if not name or not salary:
        await callback.answer(t["wk_expired"], show_alert=True)
        return
    await callback.answer("⏳")
    try:
        await callback.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass
    try:
        res = await attendance.add_worker(_today(settings), name, int(salary))
    except Exception as exc:
        await _error(callback.message, t, exc)
        return
    cache_bus.invalidate_all()                       # ishchilar / maosh / Dashboard keshlari
    await callback.message.answer(t["wk_added"].format(
        name=escape(res.name), month=month_name(_lang(t, lang), res.month), year=res.year, row=res.row,
        salary=format_uzs(res.salary)))


# ---------------- ishchini tanlash (qator raqami bo'yicha) ----------------
def _worker_rows(t: Dict[str, str], roster: Roster, action: str) -> List[List[InlineKeyboardButton]]:
    """Har bir QATOR — alohida tugma: «Санжар · 2,000,000 uzs (35-qator)»; callback da qator raqami."""
    return [[_b(f"👤 {roster.label(t, i)}"[:64], action, row)] for i, row in enumerate(roster.rows)]


async def _pick_list(callback: CallbackQuery, t: Dict[str, str], state: FSMContext, attendance: Any, settings: Any,
                     lang: Optional[str], step: State, action: str, title: str) -> None:
    await callback.answer()
    roster = await _roster(callback.message, t, attendance, settings)
    if roster is None:
        return
    if not roster.rows:
        await _show(callback.message, t["wk_empty"], None, True)
        return
    await state.clear()
    await state.set_state(step)
    await _remember(state, roster)
    await _show(callback.message, t[title].format(month=month_name(_lang(t, lang), roster.month), year=roster.year),
                _kb(*_worker_rows(t, roster, action), _cancel_row(t)), True)


async def _remember(state: FSMContext, roster: Roster) -> None:
    """Tugmalar ko'rsatilgan paytdagi (qator -> ism, oylik): yozishdan oldin jadval shu ism bilan solishtiriladi."""
    await state.update_data(wk_rows={str(r): [n, s] for r, n, s in zip(roster.rows, roster.names, roster.salaries)},
                            wk_ym=[roster.year, roster.month])


async def _picked(callback: CallbackQuery, t: Dict[str, str], state: FSMContext, row: int,
                  settings: Any = None) -> Optional[Dict[str, Any]]:
    data = await state.get_data()
    hit = (data.get("wk_rows") or {}).get(str(row))
    ym = data.get("wk_ym") or []
    today = _today(settings)
    if not hit or ym != [today.year, today.month]:
        await callback.answer(t["wk_expired"], show_alert=True)
        return None
    return {"row": row, "name": hit[0], "old": hit[1], "year": ym[0], "month": ym[1]}


async def _strip_kb(message: Message) -> None:
    try:
        await message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass


async def _send_draft(target: Message, t: Dict[str, str], user: User, kind: str, payload: Dict[str, Any],
                      card: str) -> None:
    """Tasdiqlash kartasi — 🎙 AI bilan bir xil (ai_confirm: ruxsat, audit, keshlar)."""
    from app.handlers.ai_confirm import card_text, draft_kb
    from app.services.drafts import DRAFTS
    d = DRAFTS.add(user.id, kind, payload, card, source="menu")
    await target.answer(card_text(t, d), reply_markup=draft_kb(t, d))


# ---------------- 🗑 o'chirish ----------------
@router.callback_query(WkCb.filter(F.a == "rm"))
async def start_remove(callback: CallbackQuery, t: Dict[str, str], user: User, state: FSMContext,
                       attendance: Any = None, settings: Any = None, lang: Optional[str] = None) -> None:
    if not can_manage(user):
        await _deny(callback, t)
        return
    await _pick_list(callback, t, state, attendance, settings, lang, WkSt.remove, "rmpick", "wk_remove_title")


@router.callback_query(WkSt.remove, WkCb.filter(F.a == "rmpick"))
async def pick_remove(callback: CallbackQuery, callback_data: WkCb, t: Dict[str, str], user: User,
                      state: FSMContext, settings: Any = None) -> None:
    if not can_manage(user):
        await _deny(callback, t)
        return
    w = await _picked(callback, t, state, callback_data.i, settings)
    if w is None:
        return
    await callback.answer()
    await _show(callback.message, t["wk_remove_confirm"].format(worker_name=escape(worker_label(t, w))),
                _kb([_b(t["wk_btn_confirm_remove"], "rmok", callback_data.i), _b(t["wk_btn_cancel"], "cancel")]),
                True)


@router.callback_query(WkSt.remove, WkCb.filter(F.a == "rmok"))
async def do_remove(callback: CallbackQuery, callback_data: WkCb, t: Dict[str, str], user: User,
                    state: FSMContext, attendance: Any = None, settings: Any = None) -> None:
    if not can_manage(user):
        await _deny(callback, t)
        return
    w = await _picked(callback, t, state, callback_data.i, settings)
    if w is None:
        return
    await state.clear()
    await callback.answer("⏳")
    await _strip_kb(callback.message)
    try:
        await attendance.remove_worker(_today(settings), w["row"], w["name"])
    except Exception as exc:
        await _error(callback.message, t, exc)
        return
    cache_bus.invalidate_all()
    await callback.message.answer(t["wk_removed"].format(worker_name=escape(worker_label(t, w))))


# ---------------- 👤 ishchi kartasi: 📝 davomat <-> 💰 oylik ----------------
@router.callback_query(WkCb.filter(F.a == "cd"))
async def start_card(callback: CallbackQuery, t: Dict[str, str], user: User, state: FSMContext,
                     attendance: Any = None, settings: Any = None, lang: Optional[str] = None) -> None:
    if not can_manage(user):
        await _deny(callback, t)
        return
    await _pick_list(callback, t, state, attendance, settings, lang, WkSt.card, "cdp", "wk_card_pick")


@router.callback_query(StateFilter(WkSt.card, WkSt.mark_day, WkSt.salary_new), WkCb.filter(F.a == "cdp"))
async def pick_card(callback: CallbackQuery, callback_data: WkCb, t: Dict[str, str], user: User,
                    state: FSMContext, settings: Any = None) -> None:
    if not can_manage(user):
        await _deny(callback, t)
        return
    w = await _picked(callback, t, state, callback_data.i, settings)
    if w is None:
        return
    await callback.answer()
    await state.set_state(WkSt.card)
    links = [_b(t["wk_go_mark"], "cdm", callback_data.i)] if can_mark(user) else []
    links.append(_b(t["wk_go_salary"], "cds", callback_data.i))
    await _show(callback.message, t["wk_card"].format(name=escape(worker_label(t, w)), salary=ops.money(w["old"])),
                _kb(links, [_b(t["back"], "cd")], _cancel_row(t)), True)


@router.callback_query(StateFilter(WkSt.card, WkSt.mark_day, WkSt.salary_new), WkCb.filter(F.a.in_({"cdm", "cds"})))
async def card_action(callback: CallbackQuery, callback_data: WkCb, t: Dict[str, str], user: User, state: FSMContext,
                      attendance: Any = None, settings: Any = None) -> None:
    if callback_data.a == "cdm":
        await state.set_state(WkSt.mark_pick)
        await pick_mark(callback, callback_data, t, user, state, attendance, settings)
    else:
        await state.set_state(WkSt.salary_pick)
        await pick_salary(callback, callback_data, t, user, state, settings)


# ---------------- 💰 oylikni o'zgartirish ----------------
@router.callback_query(WkCb.filter(F.a == "sal"))
async def start_salary(callback: CallbackQuery, t: Dict[str, str], user: User, state: FSMContext,
                       attendance: Any = None, settings: Any = None, lang: Optional[str] = None) -> None:
    if not can_manage(user):
        await _deny(callback, t)
        return
    await _pick_list(callback, t, state, attendance, settings, lang, WkSt.salary_pick, "salp", "wk_sal_pick")


@router.callback_query(WkSt.salary_pick, WkCb.filter(F.a == "salp"))
async def pick_salary(callback: CallbackQuery, callback_data: WkCb, t: Dict[str, str], user: User,
                      state: FSMContext, settings: Any = None) -> None:
    if not can_manage(user):
        await _deny(callback, t)
        return
    w = await _picked(callback, t, state, callback_data.i, settings)
    if w is None:
        return
    await callback.answer()
    await state.update_data(wk_sel=w)
    await state.set_state(WkSt.salary_new)
    await _show(callback.message, t["wk_sal_ask"].format(name=escape(w["name"]), row=w["row"], old=ops.money(w["old"])),
                _kb([_b(t["wk_go_mark"], "cdm", w["row"])] if can_mark(user) else [], _cancel_row(t)), True)


@router.message(WkSt.salary_new, F.text)
async def take_new_salary(message: Message, t: Dict[str, str], user: User, state: FSMContext) -> None:
    if not can_manage(user):
        await state.clear()
        await _deny(message, t)
        return
    p = money_input.parse_uzs(message.text)
    value = p.amount if p.status == money_input.OK else None
    if not value or not 0 < value < MAX_SALARY:
        await message.answer(t["wk_salary_bad"], reply_markup=_kb(_cancel_row(t)))
        return
    w = (await state.get_data()).get("wk_sel")
    await state.clear()
    if not w:
        await message.answer(t["wk_expired"])
        return
    if w["old"] == int(value):
        await message.answer(t["wk_sal_same"].format(name=escape(w["name"]), salary=format_uzs(int(value))))
        return
    payload = dict(w, salary=int(value))
    await _send_draft(message, t, user, "worker_salary", payload, ops.salary_card(t, payload))


# ---------------- ✏️ bitta ishchi davomati (faqat Admin va Sklad) ----------------
RECENT_DAYS = 14


@router.callback_query(WkCb.filter(F.a == "mk"))
async def start_mark(callback: CallbackQuery, t: Dict[str, str], user: User, state: FSMContext,
                     attendance: Any = None, settings: Any = None, lang: Optional[str] = None) -> None:
    if not can_mark(user):
        await _deny(callback, t, "wk_att_denied")
        return
    await _pick_list(callback, t, state, attendance, settings, lang, WkSt.mark_pick, "mkp", "wk_mark_pick")


@router.callback_query(StateFilter(WkSt.mark_pick, WkSt.mark_day), WkCb.filter(F.a == "mkp"))
async def pick_mark(callback: CallbackQuery, callback_data: WkCb, t: Dict[str, str], user: User, state: FSMContext,
                    attendance: Any = None, settings: Any = None) -> None:
    if not can_mark(user):
        await _deny(callback, t, "wk_att_denied")
        return
    data = await state.get_data()
    hit = (data.get("wk_rows") or {}).get(str(callback_data.i))
    if not hit:
        await callback.answer(t["wk_expired"], show_alert=True)
        return
    w = {"row": callback_data.i, "name": hit[0], "ym": data.get("wk_ym")}
    await state.update_data(wk_sel=w)
    await state.set_state(WkSt.mark_day)
    if data.get("wk_day"):                           # sana oldin tanlangan (boshqa oy, bir xil ismlar)
        await callback.answer()
        await _ask_mark(callback.message, t, state, attendance, date.fromisoformat(data["wk_day"]), _today(settings),
                        edit=True)
        return
    await callback.answer()
    today = _today(settings)
    off = set(await attendance.holidays())
    days = [d for d in (today - timedelta(days=i) for i in range(RECENT_DAYS)) if is_markable_day(d) and d not in off]
    cells = [_b(d.strftime("%d.%m"), "mkd", int(d.strftime("%Y%m%d"))) for d in days]
    rows = [cells[i:i + 4] for i in range(0, len(cells), 4)]
    await _show(callback.message, t["wk_mark_day"].format(name=escape(w["name"]), row=w["row"]),
                _kb(*rows, [_b(t["wk_go_salary"], "cds", w["row"])] if can_manage(user) else [], _cancel_row(t)), True)


@router.callback_query(WkSt.mark_day, WkCb.filter(F.a == "mkd"))
async def pick_mark_day(callback: CallbackQuery, callback_data: WkCb, t: Dict[str, str], user: User,
                        state: FSMContext, attendance: Any = None, settings: Any = None) -> None:
    if not can_mark(user):
        await _deny(callback, t, "wk_att_denied")
        return
    day = _ymd(callback_data.i)
    if day is None:
        await callback.answer(t["wk_expired"], show_alert=True)
        return
    await callback.answer()
    await _ask_mark(callback.message, t, state, attendance, day, _today(settings), edit=True)


@router.message(WkSt.mark_day, F.text)
async def type_mark_day(message: Message, t: Dict[str, str], user: User, state: FSMContext, attendance: Any = None,
                        settings: Any = None) -> None:
    if not can_mark(user):
        await state.clear()
        await _deny(message, t, "wk_att_denied")
        return
    today = _today(settings)
    day = parse_day(message.text, today)
    if day is None:
        await message.answer(t["wk_day_bad"], reply_markup=_kb(_cancel_row(t)))
        return
    await _ask_mark(message, t, state, attendance, day, today, edit=False)


async def _ask_mark(target: Message, t: Dict[str, str], state: FSMContext, attendance: Any, day: date, today: date,
                    edit: bool) -> None:
    """Kun tekshiruvi (kelajak / yakshanba / dam kuni) -> shu oydagi aynan o'sha ishchi qatori -> [✅ (+)] [❌ (-)]."""
    w = (await state.get_data()).get("wk_sel")
    if not w:
        await state.clear()
        await target.answer(t["wk_expired"])
        return
    problem = await day_problem(t, attendance, day, today)
    if problem:
        await target.answer(problem, reply_markup=_kb(_cancel_row(t)))
        return
    try:
        roster = await attendance.month_roster(day)
    except Exception as exc:
        await _error(target, t, exc)
        return
    if roster is None:
        await target.answer(t["wk_day_noblock"].format(date=ops.dmy(day)), reply_markup=_kb(_cancel_row(t)))
        return
    if w["ym"] != [day.year, day.month]:             # boshqa oy bloki: qator raqamlari boshqa — ism bo'yicha topiladi
        same = [i for i, n in enumerate(roster.names) if n == w["name"]]
        if len(same) != 1:                           # topilmadi yoki 2 ta bir xil ism — foydalanuvchi o'zi tanlaydi
            await _remember(state, roster)
            await state.update_data(wk_day=day.isoformat())
            await _show(target, t["wk_pick_worker"].format(name=escape(w["name"])),
                        _kb(*_worker_rows(t, roster, "mkp"), _cancel_row(t)), edit)
            return
        w = {"row": roster.rows[same[0]], "name": w["name"], "ym": [day.year, day.month]}
    marks = await attendance.day_marks(day) or []
    cur = next((m for m in marks if m.row == w["row"] and m.name == w["name"]), None)
    if cur is None:
        await state.clear()
        await _error(target, t, WorkerError("moved", w["name"]))
        return
    await state.update_data(wk_sel=w, wk_day=day.isoformat())
    await state.set_state(WkSt.mark_set)
    await _show(target, t["wk_mark_status"].format(name=escape(w["name"]), row=w["row"], date=ops.dmy(day),
                                                   status=ops.status_word(t, cur.mark)),
                _kb([_b(t["wk_btn_came"], "mkon"), _b(t["wk_btn_absent"], "mkoff")], _cancel_row(t)), edit)


@router.callback_query(WkSt.mark_set, WkCb.filter(F.a.in_({"mkon", "mkoff"})))
async def do_mark(callback: CallbackQuery, callback_data: WkCb, t: Dict[str, str], user: User, state: FSMContext,
                  attendance: Any = None, settings: Any = None, att_store: Any = None, bot: Any = None,
                  repo: Any = None) -> None:
    if not can_mark(user):
        await _deny(callback, t, "wk_att_denied")
        return
    data = await state.get_data()
    w, iso = data.get("wk_sel"), data.get("wk_day")
    await state.clear()
    if not w or not iso:
        await callback.answer(t["wk_expired"], show_alert=True)
        return
    day = date.fromisoformat(iso)
    await callback.answer("⏳")
    await _strip_kb(callback.message)
    problem = await day_problem(t, attendance, day, _today(settings))
    if problem:
        await callback.message.answer(problem)
        return
    try:
        text = await ops.apply_mark(t, attendance, att_store, day, w["row"], w["name"],
                                    PLUS if callback_data.a == "mkon" else MINUS, user.id, bot, repo)
    except Exception as exc:
        await _error(callback.message, t, exc)
        return
    cache_bus.invalidate_all()
    await callback.message.answer(text)


# ---------------- 📅 dam kunlari (faqat Admin va Sklad) ----------------
@router.callback_query(WkCb.filter(F.a == "hol"))
async def holidays_menu(callback: CallbackQuery, t: Dict[str, str], user: User, state: FSMContext,
                        attendance: Any = None) -> None:
    if not can_mark(user):
        await _deny(callback, t, "wk_att_denied")
        return
    await callback.answer()
    await state.clear()
    off = await attendance.holidays()
    groups = ops.group_days(off)[-10:]
    lines = ops.holiday_lines(t, off)
    rows = [[_b(f"🗑 {ops.range_text(g[0], g[-1])}", "holx", int(g[0].strftime("%Y%m%d")))] for g in groups]
    await _show(callback.message, t["wk_hol_menu"].format(list=lines),
                _kb([_b(t["wk_btn_hol_add"], "holadd")], *rows, [up(t, "hol")]), True)


@router.callback_query(WkCb.filter(F.a == "holadd"))
async def ask_holiday(callback: CallbackQuery, t: Dict[str, str], user: User, state: FSMContext) -> None:
    if not can_mark(user):
        await _deny(callback, t, "wk_att_denied")
        return
    await callback.answer()
    await state.clear()
    await state.set_state(WkSt.holiday)
    await _show(callback.message, t["wk_hol_ask"], _kb(_cancel_row(t)), True)


@router.message(WkSt.holiday, F.text)
async def take_holiday(message: Message, t: Dict[str, str], user: User, state: FSMContext,
                       settings: Any = None, attendance: Any = None) -> None:
    if not can_mark(user):
        await state.clear()
        await _deny(message, t, "wk_att_denied")
        return
    r = parse_holiday_range(message.text, _today(settings))
    problem = ops.holiday_problem(t, r)
    if problem:
        await message.answer(problem, reply_markup=_kb(_cancel_row(t)))
        return
    await state.clear()
    start, end = r
    known = await attendance.holidays() if attendance is not None else []
    await _send_draft(message, t, user, "holidays", {"start": start.isoformat(), "end": end.isoformat()},
                      ops.holiday_card(t, start, end, known=known))


@router.callback_query(WkCb.filter(F.a == "holx"))
async def drop_holiday(callback: CallbackQuery, callback_data: WkCb, t: Dict[str, str], user: User,
                       attendance: Any = None) -> None:
    if not can_mark(user):
        await _deny(callback, t, "wk_att_denied")
        return
    first = _ymd(callback_data.i)
    group = next((g for g in ops.group_days(await attendance.holidays()) if g[0] == first), None)
    if group is None:
        await callback.answer(t["wk_expired"], show_alert=True)
        return
    await callback.answer()
    await _send_draft(callback.message, t, user, "holidays",
                      {"start": group[0].isoformat(), "end": group[-1].isoformat(), "remove": True},
                      ops.holiday_card(t, group[0], group[-1], remove=True))


@router.callback_query(WkCb.filter())
async def expired(callback: CallbackQuery, t: Dict[str, str], user: User) -> None:
    if not can_manage(user):
        await _deny(callback, t)
        return
    await callback.answer(t["wk_expired"], show_alert=True)


__all__ = ["router", "WkCb", "WkSt", "can_manage", "suggest_salary"]
