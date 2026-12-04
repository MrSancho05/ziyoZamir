"""💵 «000 qo'shilsinmi?» tugmalari (✅ ×1000 / 🔹 o'zi / ⬅️ Orqaga / ❌ Bekor): barcha oqimlar uchun yagona."""
from __future__ import annotations

import logging
from typing import Dict

from aiogram import Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from app.keyboards.callbacks import MoneyCb
from app.services import money_input
from app.utils.formatting import format_uzs

logger = logging.getLogger(__name__)
router = Router(name="money")


async def _pending(callback: CallbackQuery, state: FSMContext, kw: dict):
    data = (await state.get_data()).get(money_input.PENDING_KEY)
    if data:
        await state.update_data(**{money_input.PENDING_KEY: None})
        return data
    store = kw.get("store")
    if store is not None:
        data = store.pop_money(callback.from_user.id)
        if data:
            return data
    return money_input.pop_mem(callback.from_user.id)


@router.callback_query(MoneyCb.filter())
async def on_money(callback: CallbackQuery, callback_data: MoneyCb, t: Dict[str, str], state: FSMContext,
                   **kw) -> None:
    pend = await _pending(callback, state, kw)
    lang = t.get("lang_code", "uz")
    if not pend:
        await callback.answer(money_input._TXT[money_input._lang(lang)]["gone"], show_alert=True)
        return
    act = callback_data.a
    x = money_input._TXT[money_input._lang(lang)]
    if act == "c":                                     # ❌ bekor: jarayon yopiladi
        await state.clear()
        await callback.answer()
        await callback.message.edit_text(t.get("wh_cancelled", "❌"), reply_markup=None)
        return
    if act == "b":                                     # ⬅️ qayta kiritish: holat o'zgarmaydi
        await callback.answer()
        await callback.message.edit_text(x["retry"], reply_markup=None)
        return
    amount = int(pend["amount"]) * (1000 if act == "y" else 1)
    fn = money_input.resume_for(pend["flow"])
    if fn is None:
        await callback.answer(x["gone"], show_alert=True)
        return
    await callback.answer("⏳")
    try:
        await callback.message.edit_text(f"💵 <b>{format_uzs(amount)}</b>", reply_markup=None)
    except Exception:
        pass
    user = kw.get("user")
    try:
        await fn(callback.message, t, state, amount, extra=pend.get("extra") or {}, **{k: v for k, v in kw.items()
                                                                                       if k != "extra"})
    except Exception:
        logger.exception("«000?» dan keyin oqimni davom ettirib bo'lmadi: %s", pend.get("flow"))
        await callback.message.answer(t.get("error", "⚠️"))
