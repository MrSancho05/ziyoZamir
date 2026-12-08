"""❓ /help — faol rolga ruxsat etilgan amallar."""
from __future__ import annotations

from typing import Dict, Optional

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import Message

from app.core.permissions import Role
from app.keyboards.reply import main_menu_kb
from app.locales.texts import all_texts
from app.models import User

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
