"""↩️ Bekor qilish (Undo), 🕕 kechki savol (Sklad nazoratchisi) va 🔄 Sinxron holati (Admin)."""
from __future__ import annotations

import logging
from typing import Any, Dict

from aiogram import F, Router
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from app.core.permissions import Role
from app.keyboards.callbacks import CkCb, SyCb
from app.keyboards.hubs import go
from app.models import User
from app.services import sync_health, undo
from app.services.i18n_names import pn, pu
from app.utils.formatting import format_qty

logger = logging.getLogger(__name__)
router = Router(name="quick")


# ---------------- ↩️ Undo ----------------
@router.callback_query(undo.UndoCb.filter())
async def on_undo(callback: CallbackQuery, callback_data: undo.UndoCb, t: Dict[str, str], user: User) -> None:
    try:
        res = await undo.revert(callback_data.o, user.id)
    except undo.NegativeUndo as e:                          # keltirilgan tovar allaqachon sarflangan
        p = e.product
        await callback.answer(t["un_negative"].format(name=pn(t, p.name), stock=format_qty(max(p.stock, 0)),
                                                      unit=pu(t, p.unit))[:200], show_alert=True)
        return
    if res == undo.OK:
        await callback.answer()
        await callback.message.edit_text(t["un_done"], reply_markup=None)
        return
    if res == undo.FAILED:
        await callback.answer(t["un_failed"], show_alert=True)
        return
    if res == undo.DONE:
        await callback.answer()
        return
    await callback.answer(t["no_permission"] if res == undo.FOREIGN else t["un_late"], show_alert=True)
    if res == undo.EXPIRED:
        try:
            await callback.message.edit_reply_markup(reply_markup=undo.without_undo(callback.message.reply_markup))
        except Exception:
            logger.debug("↩️ tugmasini olib tashlab bo'lmadi", exc_info=True)


# ---------------- 🕕 kechki savol ----------------
def checkin_text(t: Dict[str, str], n: int) -> str:
    return t["ck_more"].format(n=n) if n else t["ck_ask"]


def checkin_kb(t: Dict[str, str]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[go(t["btn_inflow"], "in"), go(t["btn_outflow"], "out")],
                                                 [InlineKeyboardButton(text=t["ck_none"], callback_data=CkCb(a="none").pack())]])


@router.callback_query(CkCb.filter())
async def on_none(callback: CallbackQuery, t: Dict[str, str]) -> None:
    await callback.answer()
    try:
        await callback.message.edit_text(t["ck_thanks"], reply_markup=None)
    except Exception:
        logger.debug("Kechki savolni yopib bo'lmadi", exc_info=True)


# ---------------- 🔄 sinxron holati ----------------
def _health(sheets: Any) -> Dict[str, Any]:
    m = getattr(sheets, "mirror", None)
    return m.health() if m is not None else {"pending": 0, "failed": 0, "last_done": None, "error": "", "online": True}


async def sync_screen(message: Message, t: Dict[str, str], user: User, sheets: Any = None, settings: Any = None) -> None:
    if user.role != Role.ADMIN:
        await message.answer(t["no_permission"])
        return
    h = _health(sheets)
    await message.answer(sync_health.text(t, h, getattr(settings, "timezone", None)), reply_markup=sync_health.kb(t, h))


@router.callback_query(SyCb.filter())
async def on_sync(callback: CallbackQuery, callback_data: SyCb, t: Dict[str, str], user: User, sheets: Any = None,
                  settings: Any = None) -> None:
    if user.role != Role.ADMIN:
        await callback.answer(t["no_permission"], show_alert=True)
        return
    await callback.answer()
    if callback_data.a == "retry" and getattr(sheets, "mirror", None) is not None:
        sheets.mirror.retry_failed()
    h = _health(sheets)
    from app.keyboards.hubs import up
    kb = sync_health.kb(t, h)
    kb.inline_keyboard.append([up(t, "sync")])
    try:
        await callback.message.edit_text(sync_health.text(t, h, getattr(settings, "timezone", None)), reply_markup=kb)
    except Exception:                                       # «message is not modified» — holat o'zgarmagan
        logger.debug("Sinxron holati o'zgarmadi", exc_info=True)
