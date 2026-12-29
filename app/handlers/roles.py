"""❓ /help — faol rolga ruxsat etilgan amallar; 🎤 /voice_help — rolga xos ovozli buyruqlar."""
from __future__ import annotations

import logging
from typing import Dict, Optional

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from app.core.permissions import Role
from app.keyboards.callbacks import VgCb
from app.keyboards.hubs import up
from app.keyboards.reply import main_menu_kb
from app.locales.texts import all_texts
from app.models import User
from app.services import voice_guide

logger = logging.getLogger(__name__)
router = Router(name="roles")


def role_help_text(t: Dict[str, str], role: Optional[Role]) -> str:
    """Faqat faol rolga ruxsat etilgan amallar (yuqori rollarning yashirin imkoniyatlari aytilmaydi)."""
    role = role or Role.WORKER
    text = t[f"caps_{role.value}"]
    from app.services.ai_agent import ai_allowed
    if ai_allowed(role):                            # 🤖 AI yordamchi: USE_AI (Admin, Boss, Sklad, Usta)
        text += "\n\n" + t["caps_ai_tail"]
    return text


# Eski ❓ Yordam tugmasi telefonda qolib ketgan bo'lsa ham ishlaydi (menyu yangilanadi)
@router.message(Command("help"))
@router.message(F.text.in_(all_texts("btn_help")))
async def show_help(message: Message, t: Dict[str, str], user: User) -> None:
    text = role_help_text(t, user.role)
    await message.answer(text, reply_markup=main_menu_kb(t, user.role, real_role=user.real_role))


# ---------------- 🎤 Ovozli buyruqlar (/voice_help): rolga xos, ixcham ----------------
def voice_help_kb(t: Dict[str, str], role: Optional[Role], opened: str = "") -> Optional[InlineKeyboardMarkup]:
    """Bo'lim tugmalari (➕ Kirim, ➖ Chiqim ...); bo'lim ochiq bo'lsa — faqat ⬅️ Kategoriyalar."""
    if opened:
        return InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text=t["vg_back_cats"], callback_data=VgCb().pack())]])
    buttons = [InlineKeyboardButton(text=t["vg_cat_" + c], callback_data=VgCb(c=c).pack())
               for c in voice_guide.categories(role)]
    if not buttons:
        return None
    return InlineKeyboardMarkup(inline_keyboard=[buttons[i:i + 2] for i in range(0, len(buttons), 2)]
                                + [[up(t, "voice")]])


async def send_guide(message: Message, t: Dict[str, str], role: Optional[Role], ai_agent=None) -> None:
    """🎤 Qo'llanmaning bosh oynasi (tugma, /voice_help, «Nima deya olaman?», AI)."""
    await message.answer(voice_guide.overview_text(t, role, bool(getattr(ai_agent, "enabled", False))),
                         reply_markup=voice_help_kb(t, role))


@router.message(Command("voice_help"))
@router.message(F.text.in_(all_texts("btn_voice_help")))
async def voice_help(message: Message, t: Dict[str, str], user: User, state: Optional[FSMContext] = None,
                     ai_agent=None) -> None:
    if state is not None:
        await state.clear()
    if voice_guide.guide_for(user.role) is None:            # Ishchi: ovozli buyruqlar yo'q
        await message.answer(t["no_permission"], reply_markup=main_menu_kb(t, user.role, real_role=user.real_role))
        return
    await send_guide(message, t, user.role, ai_agent)


@router.callback_query(VgCb.filter())
async def voice_help_category(callback: CallbackQuery, callback_data: VgCb, t: Dict[str, str], user: User,
                              ai_agent=None) -> None:
    """Bo'lim o'sha xabar ichida ochiladi. Rol o'zgargan bo'lsa — yangi rolning bosh oynasi ko'rsatiladi."""
    if voice_guide.guide_for(user.role) is None:
        await callback.answer(t["no_permission"], show_alert=True)
        return
    await callback.answer()
    text = voice_guide.category_text(t, user.role, callback_data.c) if callback_data.c else ""
    kb = voice_help_kb(t, user.role, opened=callback_data.c if text else "")
    try:
        await callback.message.edit_text(
            text or voice_guide.overview_text(t, user.role, bool(getattr(ai_agent, "enabled", False))),
            reply_markup=kb)
    except Exception:
        logger.debug("Qo'llanma kartasini almashtirib bo'lmadi", exc_info=True)
