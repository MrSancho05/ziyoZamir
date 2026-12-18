"""👷 Ishchilar (qo'shish / o'chirish): FAQAT Boss, Admin va Sklad nazoratchisi (Permission.MANAGE_WORKERS).

Barcha o'zgarishlar yo'qlama jadvalining JORIY oy blokiga (Asia/Tashkent bugungi sana) yoziladi; eski oylar
bloklari o'zgarmaydi. Keyingi oy bloki oxirgi blokdan nusxa olingani uchun yangi ro'yxatni meros qiladi.

Qo'shish: ism -> o'xshash ism tekshiruvi (kirill/lotin, katta-kichik harf) -> Oylik maosh (odatiy summa tugmasi
yoki «000 qo'shilsinmi?» bilan qo'lda) -> tasdiqlash kartasi -> jadvalga qator.
O'chirish: joriy oy ro'yxati (jadvaldan jonli) -> tasdiqlash -> faqat shu oy blokidagi qator o'chiriladi."""
from __future__ import annotations

import logging
from datetime import date, datetime
from typing import Any, Dict, List, Optional

from aiogram import F, Router
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.filters import StateFilter
from aiogram.filters.callback_data import CallbackData
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from app.core.permissions import Permission, has_permission
from app.locales.texts import all_texts, menu_texts, month_name
from app.models import User
from app.services import cache_bus, money_input
from app.services.attendance import LayoutError, TemplateMissingError
from app.services.textfix import esc as escape
from app.services.workers import WorkerError, clean_worker_name, similar_workers, suggest_salary
from app.utils.formatting import format_uzs

logger = logging.getLogger(__name__)
router = Router(name="workers")

MAX_SALARY = 10**12


class WkCb(CallbackData, prefix="wk"):
    a: str        # add | rm | rmpick | rmok | same | force | def | ok | cancel
    i: int = 0


class WkSt(StatesGroup):
    name = State()
    similar = State()
    salary = State()
    confirm = State()
    remove = State()


def can_manage(user: Optional[User]) -> bool:
    return user is not None and has_permission(user.role, Permission.MANAGE_WORKERS)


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


async def _deny(event: Any, t: Dict[str, str]) -> None:
    if isinstance(event, CallbackQuery):
        await event.answer(t["wk_denied"], show_alert=True)
    else:
        await event.answer(t["wk_denied"])


async def _error(target: Message, t: Dict[str, str], exc: Exception) -> None:
    if isinstance(exc, WorkerError):
        key = {"last": "wk_err_last", "not_found": "wk_err_not_found"}.get(exc.code, "wk_salary_bad")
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
    lines = "\n".join(f"{i}. {escape(n)}" for i, n in enumerate(roster.names, 1)) or t["wk_empty"]
    text = t["wk_menu"].format(month=month_name(_lang(t, lang), roster.month), year=roster.year,
                               n=len(roster.names), list=lines)
    await message.answer(text, reply_markup=_kb([_b(t["wk_btn_add"], "add")], [_b(t["wk_btn_remove"], "rm")],
                                                _cancel_row(t)))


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
    handled, p = await money_input.take(message, t, state, "wk_salary")
    if handled:
        return                                       # «000 qo'shilsinmi?» — javobdan keyin davom etadi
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


async def _resume_salary(message: Message, t: Dict[str, str], state: FSMContext, amount: int, user=None,
                         settings=None, lang=None, **kw) -> None:
    if not 0 < int(amount) < MAX_SALARY:
        await message.answer(t["wk_salary_bad"])
        return
    await _confirm(message, t, user, state, int(amount), settings, lang, edit=False)


money_input.register("wk_salary", _resume_salary)


# ---------------- 🗑 o'chirish ----------------
@router.callback_query(WkCb.filter(F.a == "rm"))
async def start_remove(callback: CallbackQuery, t: Dict[str, str], user: User, state: FSMContext,
                       attendance: Any = None, settings: Any = None, lang: Optional[str] = None) -> None:
    if not can_manage(user):
        await _deny(callback, t)
        return
    await callback.answer()
    roster = await _roster(callback.message, t, attendance, settings)
    if roster is None:
        return
    names = [n for n in roster.names if str(n).strip()]
    if not names:
        await _show(callback.message, t["wk_empty"], None, True)
        return
    await state.clear()
    await state.set_state(WkSt.remove)
    await state.update_data(wk_rm=names)
    rows = [[_b(f"👤 {n}"[:60], "rmpick", i)] for i, n in enumerate(names)]
    await _show(callback.message, t["wk_remove_title"].format(month=month_name(_lang(t, lang), roster.month),
                                                               year=roster.year),
                _kb(*rows, _cancel_row(t)), True)


async def _picked(callback: CallbackQuery, t: Dict[str, str], state: FSMContext, idx: int) -> Optional[str]:
    names = (await state.get_data()).get("wk_rm") or []
    if not 0 <= idx < len(names):
        await callback.answer(t["wk_expired"], show_alert=True)
        return None
    return names[idx]


@router.callback_query(WkSt.remove, WkCb.filter(F.a == "rmpick"))
async def pick_remove(callback: CallbackQuery, callback_data: WkCb, t: Dict[str, str], user: User,
                      state: FSMContext) -> None:
    if not can_manage(user):
        await _deny(callback, t)
        return
    name = await _picked(callback, t, state, callback_data.i)
    if name is None:
        return
    await callback.answer()
    await _show(callback.message, t["wk_remove_confirm"].format(worker_name=escape(name)),
                _kb([_b(t["wk_btn_confirm_remove"], "rmok", callback_data.i), _b(t["wk_btn_cancel"], "cancel")]),
                True)


@router.callback_query(WkSt.remove, WkCb.filter(F.a == "rmok"))
async def do_remove(callback: CallbackQuery, callback_data: WkCb, t: Dict[str, str], user: User,
                    state: FSMContext, attendance: Any = None, settings: Any = None) -> None:
    if not can_manage(user):
        await _deny(callback, t)
        return
    name = await _picked(callback, t, state, callback_data.i)
    if name is None:
        return
    await state.clear()
    await callback.answer("⏳")
    try:
        await callback.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass
    try:
        await attendance.remove_worker(_today(settings), name)
    except Exception as exc:
        await _error(callback.message, t, exc)
        return
    cache_bus.invalidate_all()
    await callback.message.answer(t["wk_removed"].format(worker_name=escape(name)))


@router.callback_query(WkCb.filter())
async def expired(callback: CallbackQuery, t: Dict[str, str], user: User) -> None:
    if not can_manage(user):
        await _deny(callback, t)
        return
    await callback.answer(t["wk_expired"], show_alert=True)


__all__ = ["router", "WkCb", "WkSt", "can_manage", "suggest_salary"]
