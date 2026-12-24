"""🔗 Foydalanuvchini jadvaldagi ism bilan bog'lash — BITTA umumiy tanlagich, hamma kirish nuqtalari uchun:

* yangi so'rovni tasdiqlash (admin.approve), rolni almashtirish (admin.change_role);
* 🎙 AI kartasi orqali tasdiqlash / rol berish (ai_confirm);
* foydalanuvchi kartasidagi «🔗 Ismni bog'lash».

🧰 Usta — FAQAT Справочник «Мастера» (warehouse.masters: takrorsiz, «Корректировка остатка» siz).
👷 Ishchi — FAQAT yo'qlama jadvalining joriy oy bloki (attendance.roster), kaliti — jadval QATORI: «Санжар» va
«Sanjar» alohida tugma. Ro'yxat hech qachon qisqartirilmaydi — sahifalanadi. Bosilganda ro'yxat qayta o'qiladi va
ism nazorat kodi bilan solishtiriladi: jadval o'zgargan bo'lsa, boshqa odamga bog'lanib qolmaydi.
➕ Yangi usta / ishchi shu yerning o'zida yaratiladi va darhol bog'lanadi."""
from __future__ import annotations

import logging
import zlib
from collections import Counter
from typing import Any, Dict, List, NamedTuple, Optional, Tuple

from aiogram import F, Router
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from app.core.permissions import Permission, Role
from app.filters.permission import HasPermission
from app.keyboards.callbacks import AccessCb, LnCb
from app.locales.texts import menu_texts
from app.models import User
from app.services import cache_bus, money_input
from app.services.textfix import esc as escape
from app.services.workers import clean_worker_name, similar_workers, worker_key
from app.utils.formatting import format_uzs

logger = logging.getLogger(__name__)
router = Router(name="linking")
router.message.filter(HasPermission(Permission.MANAGE_USERS))
router.callback_query.filter(HasPermission(Permission.MANAGE_USERS))

MASTER, WORKER = "m", "w"
KIND_OF_ROLE = {Role.MASTER: MASTER, Role.WORKER: WORKER}
PAGE_SIZE = 16
MAX_NAME = 60
MAX_SALARY = 10**12


class LinkSt(StatesGroup):
    name = State()
    similar = State()
    salary = State()


class Entry(NamedTuple):
    name: str
    row: int = 0             # 👷 jadval qatori; 🧰 usta — 0


class Source(NamedTuple):
    """Ro'yxat manbalari (handlerlarga keladigan servislar)."""
    warehouse: Any = None
    attendance: Any = None
    settings: Any = None


def _check(name: str) -> str:
    return f"{zlib.crc32(name.encode('utf-8')):08x}"


def _today(settings: Any):
    from app.utils.dates import today_tashkent
    return today_tashkent(getattr(settings, "timezone", None))


async def entries(kind: str, src: Source) -> List[Entry]:
    """Manbadagi TO'LIQ ro'yxat. O'qib bo'lmasa — xato ko'tariladi (bo'sh ro'yxat deb ko'rsatilmaydi)."""
    if kind == MASTER:
        return [Entry(n) for n in await src.warehouse.masters()]
    roster = await src.attendance.roster(_today(src.settings))
    return [Entry(n, r) for n, r in zip(roster.names, roster.rows)]


def labels(t: Dict[str, str], items: List[Entry]) -> List[str]:
    """Bir xil / faqat yozuvi farq qiladigan ismlar («Санжар», «Sanjar») qator raqami bilan ajratiladi."""
    same = Counter(worker_key(e.name) for e in items)
    return [t["lk_row"].format(name=e.name, row=e.row) if e.row and same[worker_key(e.name)] > 1 else e.name
            for e in items]


def _b(text: str, **cb: Any) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=LnCb(**cb).pack())


def _back(t: Dict[str, str], uid: int) -> List[InlineKeyboardButton]:
    return [InlineKeyboardButton(text=t["back"], callback_data=AccessCb(action="open", uid=uid).pack())]


def picker_kb(t: Dict[str, str], kind: str, target: User, items: List[Entry], page: int = 0) -> InlineKeyboardMarkup:
    pages = max(1, -(-len(items) // PAGE_SIZE))
    page = min(max(page, 0), pages - 1)
    current = target.master_name if kind == MASTER else target.worker_name
    buttons = []
    for e, label in list(zip(items, labels(t, items)))[page * PAGE_SIZE:(page + 1) * PAGE_SIZE]:
        buttons.append(_b(("✅ " if current == e.name else "") + label, a="set", uid=target.id, k=kind, p=page,
                          r=e.row, h=_check(e.name)))
    cols = 1 if any(len(b.text) > 20 for b in buttons) else 2          # uzun ismlar kesilib qolmasin
    rows = [buttons[i:i + cols] for i in range(0, len(buttons), cols)]
    if pages > 1:
        def nav(text: str, p: int) -> InlineKeyboardButton:
            return _b(text, a="ls", uid=target.id, k=kind, p=p)
        rows.append([nav("⬅️", (page - 1) % pages), nav(f"{page + 1}/{pages}", page), nav("➡️", (page + 1) % pages)])
    rows.append([_b(t["lk_new_" + kind], a="new", uid=target.id, k=kind)])
    rows.append(_back(t, target.id))
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def picker_view(t: Dict[str, str], kind: str, target: User, src: Source, page: int = 0,
                      head: str = "") -> Tuple[str, InlineKeyboardMarkup]:
    """(matn, tugmalar). `head` — tepadagi qator (masalan «✅ ... tasdiqlandi»)."""
    ask = (head + "\n\n" if head else "") + t["lk_ask_" + kind].format(name=escape(target.full_name))
    try:
        items = await entries(kind, src)
    except Exception:
        logger.exception("Bog'lash ro'yxatini o'qib bo'lmadi (%s)", kind)
        return f"{ask}\n\n{t['lk_error']}", InlineKeyboardMarkup(inline_keyboard=[
            [_b(t["lk_btn_retry"], a="ls", uid=target.id, k=kind, p=page)], _back(t, target.id)])
    pages = max(1, -(-len(items) // PAGE_SIZE))
    if not items:
        info = t["lk_empty_" + kind]
    elif pages > 1:
        info = t["lk_page"].format(n=len(items), page=min(max(page, 0), pages - 1) + 1, pages=pages)
    else:
        info = t["lk_total"].format(n=len(items))
    return f"{ask}\n{info}", picker_kb(t, kind, target, items, page)


async def _show(message: Message, text: str, kb: Optional[InlineKeyboardMarkup], edit: bool) -> None:
    if edit:
        try:
            await message.edit_text(text, reply_markup=kb)
            return
        except Exception as exc:
            if "not modified" in str(exc):
                return
            logger.debug("Tanlagichni joyida almashtirib bo'lmadi", exc_info=True)
    await message.answer(text, reply_markup=kb)


async def open_picker(message: Message, t: Dict[str, str], target: Optional[User], src: Source, head: str = "",
                      edit: bool = True) -> bool:
    """Rol berilgandan keyin DARHOL chaqiriladi. False — bu rolda bog'lanadigan ism yo'q (Boss, Admin, Skladchi)."""
    kind = KIND_OF_ROLE.get(target.role) if target is not None else None
    if kind is None:
        return False
    text, kb = await picker_view(t, kind, target, src, head=head)
    await _show(message, text, kb, edit)
    return True


async def _target(callback: CallbackQuery, t: Dict[str, str], repo, uid: int, kind: str) -> Optional[User]:
    """Foydalanuvchi hali bor va roli shu ro'yxatga mos (Ishchi — faqat ishchilar, Ishchi emas — faqat ustalar)."""
    target = await repo.get(uid)
    if target is None or not target.is_active:
        await callback.answer(t["already_processed"], show_alert=True)
        return None
    if (target.role == Role.WORKER) != (kind == WORKER):
        await callback.answer(t["lk_wrong_role"], show_alert=True)
        return None
    return target


async def _card(message: Message, t: Dict[str, str], repo, uid: int, me: Optional[User], head: str = "",
                edit: bool = True) -> None:
    from app.handlers.admin import _card_text
    from app.keyboards.inline import user_card_kb
    u = await repo.get(uid)
    text = (head + "\n\n" if head else "") + _card_text(t, u)
    await _show(message, text, user_card_kb(t, u, is_self=me is not None and u.id == me.id), edit)


async def _save(repo, uid: int, kind: str, name: str) -> None:
    await (repo.set_master_name if kind == MASTER else repo.set_worker_name)(uid, name)


# ---------------- ro'yxat ----------------
@router.callback_query(AccessCb.filter(F.action.in_({"link", "mlink", "linkset", "mset"})))
async def open_from_card(callback: CallbackQuery, callback_data: AccessCb, t: Dict[str, str], repo, state: FSMContext,
                         warehouse=None, attendance=None, settings=None) -> None:
    """🔗 Ismni bog'lash (karta). Eski xabarlardagi indeksli tugmalar (linkset / mset) ham yangi ro'yxatni ochadi."""
    target = await repo.get(callback_data.uid)
    if target is None or not target.is_active:
        await callback.answer(t["already_processed"], show_alert=True)
        return
    await callback.answer()
    await state.clear()
    kind = WORKER if target.role == Role.WORKER else MASTER
    text, kb = await picker_view(t, kind, target, Source(warehouse, attendance, settings))
    await _show(callback.message, text, kb, True)


@router.callback_query(LnCb.filter(F.a == "ls"))
async def show_page(callback: CallbackQuery, callback_data: LnCb, t: Dict[str, str], repo, state: FSMContext,
                    warehouse=None, attendance=None, settings=None) -> None:
    target = await _target(callback, t, repo, callback_data.uid, callback_data.k)
    if target is None:
        return
    await callback.answer()
    await state.clear()
    text, kb = await picker_view(t, callback_data.k, target, Source(warehouse, attendance, settings), callback_data.p)
    await _show(callback.message, text, kb, True)


@router.callback_query(LnCb.filter(F.a == "set"))
async def set_link(callback: CallbackQuery, callback_data: LnCb, t: Dict[str, str], user: User, repo,
                   state: FSMContext, warehouse=None, attendance=None, settings=None) -> None:
    kind = callback_data.k
    target = await _target(callback, t, repo, callback_data.uid, kind)
    if target is None:
        return
    src = Source(warehouse, attendance, settings)
    try:
        items = await entries(kind, src)
    except Exception:
        logger.exception("Bog'lash ro'yxatini o'qib bo'lmadi (%s)", kind)
        await callback.answer(t["lk_error"], show_alert=True)
        return
    hit = next((e for e in items if e.row == callback_data.r and _check(e.name) == callback_data.h), None)
    if hit is None:                                  # jadval shu orada o'zgargan — taxmin qilinmaydi
        await callback.answer(t["lk_changed"], show_alert=True)
        text, kb = await picker_view(t, kind, target, src, callback_data.p)
        await _show(callback.message, text, kb, True)
        return
    twins = sum(1 for e in items if e.name == hit.name)
    if twins > 1:                                    # bog'lanish ism bo'yicha saqlanadi: aynan bir xil ism ajralmaydi
        await callback.answer(t["lk_same_name"].format(target=hit.name, n=twins)[:200], show_alert=True)
        return
    await state.clear()
    await _save(repo, target.id, kind, hit.name)
    await callback.answer(t["lk_done"].format(name=target.full_name, target=hit.name)[:200])
    await _card(callback.message, t, repo, target.id, user)


# ---------------- ➕ yangi usta / ishchi: ism -> (o'xshash?) -> [ishchi: oylik] -> yaratish + bog'lash ----------------
def _cancel_kb(t: Dict[str, str], data: Dict[str, Any], *rows: List[InlineKeyboardButton]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[*rows, [
        _b(t["btn_cancel"], a="ls", uid=data["ln_uid"], k=data["ln_kind"])]])


@router.message(StateFilter(LinkSt), F.text.in_(menu_texts()) | F.text.startswith("/"))
async def leave_on_menu(message: Message, state: FSMContext) -> None:
    await state.clear()
    raise SkipHandler()


@router.callback_query(LnCb.filter(F.a == "new"))
async def start_new(callback: CallbackQuery, callback_data: LnCb, t: Dict[str, str], repo, state: FSMContext) -> None:
    target = await _target(callback, t, repo, callback_data.uid, callback_data.k)
    if target is None:
        return
    await callback.answer()
    await state.clear()
    data = {"ln_uid": target.id, "ln_kind": callback_data.k}
    await state.set_state(LinkSt.name)
    await state.update_data(**data)
    await _show(callback.message, t["lk_name_m" if callback_data.k == MASTER else "wk_ask_name"], _cancel_kb(t, data), True)


def _new_name(kind: str, raw: Any) -> str:
    """Tozalangan ism yoki bo'sh (yaroqsiz: juda qisqa / uzun, formula, tizim qatori nomi, jami qatori)."""
    from app.services.resolve import is_system_adjustment
    from app.services.warehouse import clean_text
    from app.services.workers import is_summary_name
    s = clean_text(clean_worker_name(raw), MAX_NAME + 1)
    if not 2 <= len(s) <= MAX_NAME or not any(ch.isalpha() for ch in s):
        return ""
    return "" if is_system_adjustment(s) or (kind == WORKER and is_summary_name(s)) else s


@router.message(LinkSt.name, F.text)
async def take_name(message: Message, t: Dict[str, str], user: User, repo, state: FSMContext, warehouse=None,
                    attendance=None, settings=None) -> None:
    data = await state.get_data()
    kind, src = data["ln_kind"], Source(warehouse, attendance, settings)
    name = _new_name(kind, message.text if len(" ".join(message.text.split())) <= MAX_NAME else "")
    if not name:
        await message.answer(t["lk_name_bad"], reply_markup=_cancel_kb(t, data))
        return
    try:
        items = await entries(kind, src)
    except Exception:
        logger.exception("Bog'lash ro'yxatini o'qib bo'lmadi (%s)", kind)
        await message.answer(t["lk_error"], reply_markup=_cancel_kb(t, data))
        return
    await state.update_data(ln_name=name)
    near = similar_workers(name, [e.name for e in items])
    if near:                                         # shu odam allaqachon bormi? — dublikat yaratilmasin
        hit = next(e for e in items if e.name == near[0])
        await state.set_state(LinkSt.similar)
        rows = [[_b(t["lk_btn_same"].format(existing=hit.name), a="set", uid=data["ln_uid"], k=kind, r=hit.row,
                    h=_check(hit.name))]]
        if all(e.name.casefold() != name.casefold() for e in items):
            rows.append([_b(t["lk_btn_force"].format(name=name), a="force", uid=data["ln_uid"], k=kind)])
        await message.answer(t["lk_similar"].format(existing=escape(hit.name)), reply_markup=_cancel_kb(t, data, *rows))
        return
    await _next_step(message, t, user, repo, state, src, edit=False)


@router.callback_query(LinkSt.similar, LnCb.filter(F.a == "force"))
async def force_new(callback: CallbackQuery, t: Dict[str, str], user: User, repo, state: FSMContext, warehouse=None,
                    attendance=None, settings=None) -> None:
    await callback.answer()
    await _next_step(callback.message, t, user, repo, state, Source(warehouse, attendance, settings), edit=True)


async def _next_step(message: Message, t: Dict[str, str], user: User, repo, state: FSMContext, src: Source,
                     edit: bool) -> None:
    """🧰 Usta — darhol yaratiladi; 👷 ishchi — avval oylik maosh (jadval qatori usiz ochilmaydi)."""
    data = await state.get_data()
    if data["ln_kind"] == MASTER:
        await _create_master(message, t, user, repo, state, src)
        return
    try:
        default = (await src.attendance.roster(_today(src.settings))).default_salary
    except Exception:
        default = None
    await state.set_state(LinkSt.salary)
    await state.update_data(ln_default=default)
    name = escape(data["ln_name"])
    if default:
        text = t["wk_ask_salary_default"].format(name=name, salary=format_uzs(default))
        kb = _cancel_kb(t, data, [_b(t["wk_btn_default"].format(salary=format_uzs(default)), a="def",
                                     uid=data["ln_uid"], k=WORKER)])
    else:
        text, kb = t["wk_ask_salary"].format(name=name), _cancel_kb(t, data)
    await _show(message, text, kb, edit)


async def _still_ok(message: Message, t: Dict[str, str], repo, data: Dict[str, Any]) -> Optional[User]:
    """Yozishdan oldin: foydalanuvchi o'chirilmagan va roli o'zgarmagan (aks holda jadvalga hech narsa yozilmaydi)."""
    target = await repo.get(data["ln_uid"])
    if target is None or not target.is_active or (target.role == Role.WORKER) != (data["ln_kind"] == WORKER):
        await message.answer(t["lk_wrong_role"])
        return None
    return target


async def _create_master(message: Message, t: Dict[str, str], user: User, repo, state: FSMContext, src: Source) -> None:
    from app.services.warehouse import MASTER as DIR_MASTER
    data = await state.get_data()
    await state.clear()                              # ikkinchi bosish qayta yozmaydi
    target = await _still_ok(message, t, repo, data)
    if target is None:
        return
    name = data["ln_name"]
    try:
        added = await src.warehouse.add_directory_value(DIR_MASTER, name)
        if not added:                                # allaqachon bor yoki ustun yo'q — jadvaldagi yozuvi bilan bog'lanadi
            name = next((n for n in await src.warehouse.masters() if n.casefold() == name.casefold()), "")
            if not name:
                raise LookupError("«Мастера» ustuni topilmadi")
    except Exception:
        logger.exception("Yangi ustani «Мастера» ga yozib bo'lmadi")
        await message.answer(t["lk_save_error"], reply_markup=_cancel_kb(t, data))
        return
    cache_bus.invalidate_all()
    await _save(repo, target.id, MASTER, name)
    await _card(message, t, repo, target.id, user, edit=False, head=(
        t["lk_created_m"].format(target=escape(name), name=escape(target.full_name)) if added
        else t["lk_done"].format(target=escape(name), name=escape(target.full_name))))


@router.message(LinkSt.salary, F.text)
async def take_salary(message: Message, t: Dict[str, str], user: User, repo, state: FSMContext, warehouse=None,
                      attendance=None, settings=None) -> None:
    p = money_input.parse_uzs(message.text)
    value = p.amount if p.status == money_input.OK else None
    if not value or not 0 < value < MAX_SALARY:
        await message.answer(t["wk_salary_bad"], reply_markup=_cancel_kb(t, await state.get_data()))
        return
    await _create_worker(message, t, user, repo, state, Source(warehouse, attendance, settings), int(value))


@router.callback_query(LinkSt.salary, LnCb.filter(F.a == "def"))
async def default_salary(callback: CallbackQuery, t: Dict[str, str], user: User, repo, state: FSMContext,
                         warehouse=None, attendance=None, settings=None) -> None:
    default = (await state.get_data()).get("ln_default")
    if not default:
        await callback.answer(t["wk_expired"], show_alert=True)
        return
    await callback.answer("⏳")
    try:
        await callback.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass
    await _create_worker(callback.message, t, user, repo, state, Source(warehouse, attendance, settings), int(default))


async def _create_worker(message: Message, t: Dict[str, str], user: User, repo, state: FSMContext, src: Source,
                         salary: int) -> None:
    from app.handlers.workers import _error
    data = await state.get_data()
    await state.clear()
    target = await _still_ok(message, t, repo, data)
    if target is None:
        return
    name = data["ln_name"]
    try:
        if any(e.name.casefold() == name.casefold() for e in await entries(WORKER, src)):       # shu orada qo'shilgan
            await message.answer(t["lk_exists"].format(name=escape(name)), reply_markup=_cancel_kb(t, data))
            return
        res = await src.attendance.add_worker(_today(src.settings), name, salary)
    except Exception as exc:
        await _error(message, t, exc)
        return
    cache_bus.invalidate_all()
    await _save(repo, target.id, WORKER, res.name)
    await _card(message, t, repo, target.id, user, edit=False, head=t["lk_created_w"].format(
        target=escape(res.name), name=escape(target.full_name), row=res.row, salary=format_uzs(res.salary)))
