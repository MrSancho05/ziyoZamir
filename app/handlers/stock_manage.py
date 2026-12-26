"""⚙️ Tanqislarni boshqarish (faqat Skladchi, Admin, Boss): kam ishlatiladigan mahsulot eslatmasini 7 / 30 kunga
yoki umuman yashirish, 🔊 qaytarish va Мин. остаток ni o'zgartirish. Skladchi o'zgartirsa — Admin ga 1 qator xabar."""
from __future__ import annotations

import hashlib
import logging
import math
from datetime import datetime
from typing import Dict, List, Optional

from aiogram import F, Router
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.filters import BaseFilter, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from app.core.permissions import Role
from app.keyboards.hubs import up
from app.keyboards.callbacks import SmCb
from app.locales.texts import get_texts, menu_texts
from app.models import User
from app.services.access import safe_send
from app.services.i18n_names import localize_product_name, localize_unit
from app.services.stock_alerts import critical_sorted, suppressed_keys
from app.services.textfix import esc
from app.services.warehouse import parse_number
from app.storage.suppressions import MUTE, SNOOZE, product_key
from app.utils.formatting import format_qty

logger = logging.getLogger(__name__)
router = Router(name="stock_manage")

ROLES = {Role.STOREKEEPER: "skladchi", Role.ADMIN: "admin", Role.BOSS: "boss"}
PAGE = 8
SNOOZE_DAYS = {"s7": 7, "s30": 30}


class CanManageAlerts(BaseFilter):
    async def __call__(self, event, user: Optional[User] = None) -> bool:
        return user is not None and user.role in ROLES


router.message.filter(CanManageAlerts())
router.callback_query.filter(CanManageAlerts())


class SmSt(StatesGroup):
    norm = State()


def _hash(name: str) -> str:
    """Tugma ma'lumoti 64 baytdan oshmasin — nom o'rniga barqaror qisqa xesh (restartdan keyin ham ishlaydi)."""
    return hashlib.sha1(product_key(name).encode("utf-8")).hexdigest()[:12]


def _lang(t: Dict[str, str]) -> str:
    return t.get("lang_code", "uz")


def _name(t: Dict[str, str], name: str) -> str:
    return localize_product_name(name, _lang(t))


def _btn(text: str, a: str, k: str = "", i: int = 0) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text[:64], callback_data=SmCb(a=a, k=k, i=i).pack())


def _kb(rows: List[List[InlineKeyboardButton]]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def _show(target: Message, text: str, kb: InlineKeyboardMarkup) -> None:
    """Matnli xabar joyida yangilanadi; PDF (hujjat) ostidagi tugmadan — yangi xabar."""
    try:
        await target.edit_text(text, reply_markup=kb)
    except Exception:
        await target.answer(text, reply_markup=kb)


async def list_view(t: Dict[str, str], warehouse, page: int = 0):
    """Hozir eslatiladigan (yashirilmagan) tanqis mahsulotlar."""
    hidden = await suppressed_keys(warehouse)
    catalog = await warehouse.catalog()
    items = [p for p in critical_sorted(catalog, set()) if product_key(p.name) not in hidden]
    n_hidden = len(await warehouse.suppressions.list_active_suppressions())
    pages = max(1, math.ceil(len(items) / PAGE))
    page = min(max(page, 0), pages - 1)
    rows = [[_btn(f"{_name(t, p.name)} — {format_qty(max(float(p.stock or 0), 0))} {localize_unit(p.unit, _lang(t))}",
                  "item", _hash(p.name))] for p in items[page * PAGE:(page + 1) * PAGE]]
    if pages > 1:
        rows.append([_btn("⬅️", "list", i=(page - 1) % pages), _btn(f"{page + 1}/{pages}", "list", i=page),
                     _btn("➡️", "list", i=(page + 1) % pages)])
    rows.append([_btn(t["sm_btn_hidden"].format(n=n_hidden), "hid")])
    rows.append([up(t, "low"), _btn(t["sm_btn_close"], "close")])
    text = t["sm_list_title"].format(n=len(items)) if items else t["sm_list_empty"]
    return text, _kb(rows)


async def hidden_view(t: Dict[str, str], warehouse, tz=None):
    items = await warehouse.suppressions.list_active_suppressions()
    lines = [t["sm_hidden_title"].format(n=len(items)) if items else t["sm_hidden_empty"]]
    rows = []
    for s in items[:40]:                                   # Telegram xabar chegarasi
        who = t.get(f"sm_who_{s.set_by_role}", s.set_by_role)
        name = esc(_name(t, s.product_name), quote=False)
        if s.mode == SNOOZE:
            date = datetime.fromtimestamp(s.until_ts, tz).strftime("%d.%m.%Y %H:%M")
            lines.append("• " + t["sm_hidden_until"].format(name=name, date=date, who=who))
        else:
            lines.append("• " + t["sm_hidden_forever"].format(name=name, who=who))
        rows.append([_btn(t["sm_btn_on"].format(name=_name(t, s.product_name)), "on", _hash(s.product_name))])
    rows.append([_btn(t["sm_btn_back"], "list"), _btn(t["sm_btn_close"], "close")])
    return "\n".join(lines), _kb(rows)


async def _product(warehouse, code: str):
    return next((p for p in await warehouse.catalog() if _hash(p.name) == code), None)


async def _notify_admins(bot, repo, user: User, key: str, name: str, **values) -> None:
    """ℹ️ Faqat Skladchi o'zgartirganda — Admin(lar)ga 1 qator. Xato amalni bekor qilmaydi."""
    if user.role != Role.STOREKEEPER or bot is None or repo is None:
        return
    try:
        for admin in await repo.list_by_role(Role.ADMIN):
            if admin.id == user.id or not getattr(admin, "is_active", True):
                continue
            t = get_texts(admin.lang)
            data = dict(values)
            if "unit" in data:
                data["unit"] = esc(localize_unit(data["unit"], admin.lang), quote=False)
            await safe_send(bot, admin.id, t[key].format(name=esc(localize_product_name(name, admin.lang),
                                                                  quote=False), **data))
    except Exception:
        logger.warning("Admin ga yashirish xabarini yuborib bo'lmadi", exc_info=True)


@router.callback_query(SmCb.filter(F.a.in_({"list", "hid"})))
async def open_screen(callback: CallbackQuery, callback_data: SmCb, t: Dict[str, str], state: FSMContext,
                      warehouse, settings=None) -> None:
    await state.clear()
    try:
        if callback_data.a == "hid":
            text, kb = await hidden_view(t, warehouse, getattr(settings, "timezone", None))
        else:
            text, kb = await list_view(t, warehouse, callback_data.i)
    except Exception:
        logger.exception("Tanqislar ro'yxatini ko'rsatib bo'lmadi")
        await callback.answer(t["error"], show_alert=True)
        return
    await callback.answer()
    await _show(callback.message, text, kb)


@router.callback_query(SmCb.filter(F.a == "close"))
async def close(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await callback.answer()
    try:
        await callback.message.delete()
    except Exception:
        await callback.message.edit_reply_markup(reply_markup=None)


@router.callback_query(SmCb.filter(F.a == "item"))
async def open_item(callback: CallbackQuery, callback_data: SmCb, t: Dict[str, str], state: FSMContext,
                    warehouse) -> None:
    await state.clear()
    p = await _product(warehouse, callback_data.k)
    if p is None:
        await callback.answer(t["sm_gone"], show_alert=True)
        return
    await callback.answer()
    code = callback_data.k
    text = t["sm_item"].format(name=esc(_name(t, p.name), quote=False), stock=format_qty(max(float(p.stock or 0), 0)),
                               unit=esc(localize_unit(p.unit, _lang(t)), quote=False),
                               min=format_qty(p.min_stock or 0))
    await _show(callback.message, text, _kb([[_btn(t["sm_btn_s7"], "s7", code)], [_btn(t["sm_btn_s30"], "s30", code)],
                                             [_btn(t["sm_btn_mute"], "mute", code)],
                                             [_btn(t["sm_btn_norm"], "norm", code)],
                                             [_btn(t["sm_btn_back"], "list")]]))


@router.callback_query(SmCb.filter(F.a.in_({"s7", "s30", "mute"})))
async def suppress(callback: CallbackQuery, callback_data: SmCb, t: Dict[str, str], user: User,
                   state: FSMContext, warehouse, bot=None, repo=None) -> None:
    await state.clear()
    p = await _product(warehouse, callback_data.k)
    if p is None:
        await callback.answer(t["sm_gone"], show_alert=True)
        return
    days = SNOOZE_DAYS.get(callback_data.a)
    await warehouse.suppressions.set_suppression(p.name, SNOOZE if days else MUTE, user.id, ROLES[user.role], days)
    await callback.answer()
    done = t["sm_done_snooze" if days else "sm_done_mute"].format(name=esc(_name(t, p.name), quote=False), days=days)
    text, kb = await list_view(t, warehouse)
    await _show(callback.message, f"{done}\n\n{text}", kb)
    await _notify_admins(bot, repo, user, "sm_note_snooze" if days else "sm_note_mute", p.name,
                         **({"days": days} if days else {}))


@router.callback_query(SmCb.filter(F.a == "on"))
async def restore(callback: CallbackQuery, callback_data: SmCb, t: Dict[str, str], warehouse,
                  settings=None) -> None:
    found = next((s for s in await warehouse.suppressions.list_active_suppressions()
                  if _hash(s.product_name) == callback_data.k), None)
    if found is not None:
        await warehouse.suppressions.clear_suppression(found.product_key)
    await callback.answer(t["sm_done_on"].format(name=_name(t, found.product_name))[:200] if found else None)
    text, kb = await hidden_view(t, warehouse, getattr(settings, "timezone", None))
    await _show(callback.message, text, kb)


@router.callback_query(SmCb.filter(F.a == "norm"))
async def ask_norm(callback: CallbackQuery, callback_data: SmCb, t: Dict[str, str], user: User, state: FSMContext,
                   warehouse, store=None) -> None:
    p = await _product(warehouse, callback_data.k)
    if p is None:
        await callback.answer(t["sm_gone"], show_alert=True)
        return
    if store is not None:
        store.clear_awaiting(user.id)          # kutilayotgan boshqa summa bu sonni olib qo'ymasin
    await state.set_state(SmSt.norm)
    await state.update_data(sm_name=p.name)
    await callback.answer()
    await _show(callback.message, t["sm_norm_ask"].format(name=esc(_name(t, p.name), quote=False),
                                                          min=format_qty(p.min_stock or 0),
                                                          unit=esc(localize_unit(p.unit, _lang(t)), quote=False)),
                _kb([[_btn(t["sm_btn_back"], "item", callback_data.k)]]))


@router.message(StateFilter(SmSt.norm), F.text.in_(menu_texts()) | F.text.startswith("/"))
async def leave_on_menu(message: Message, state: FSMContext) -> None:
    await state.clear()
    raise SkipHandler()


@router.message(StateFilter(SmSt.norm), F.text)
async def take_norm(message: Message, t: Dict[str, str], user: User, state: FSMContext, warehouse, bot=None,
                    repo=None) -> None:
    raw = (message.text or "").strip()
    value = None if raw.startswith("-") else parse_number(raw)
    if value is None or not math.isfinite(value) or not 0 <= value <= 1_000_000:
        await message.answer(t["sm_norm_bad"])
        return
    name = (await state.get_data()).get("sm_name")
    p = await warehouse.product(name, force=True) if name else None
    if p is None:
        await state.clear()
        await message.answer(t["sm_gone"])
        return
    try:
        await warehouse.update_product(p.name, min_stock=value)
    except Exception:
        logger.exception("Мин. остаток ni yozib bo'lmadi: %s", p.name)
        await message.answer(t["wh_save_error"])
        return
    await state.clear()
    shown = esc(_name(t, p.name), quote=False)
    if value == 0:                       # qoldiq 0 bo'lsa ham eslatilmasin (🔇 ro'yxatidan qaytarish mumkin)
        await warehouse.suppressions.set_suppression(p.name, MUTE, user.id, ROLES[user.role])
        done = t["sm_norm_zero"].format(name=shown)
    else:
        await warehouse.suppressions.clear_suppression(p.name)
        done = t["sm_norm_done"].format(name=shown, old=format_qty(p.min_stock or 0), new=format_qty(value),
                                        unit=esc(localize_unit(p.unit, _lang(t)), quote=False))
    text, kb = await list_view(t, warehouse)
    await message.answer(f"{done}\n\n{text}", reply_markup=kb)
    await _notify_admins(bot, repo, user, "sm_note_norm", p.name, old=format_qty(p.min_stock or 0),
                         new=format_qty(value), unit=p.unit)
