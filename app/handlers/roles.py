"""❓ /help — faol rolga ruxsat etilgan amallar."""
from __future__ import annotations

from typing import Dict, Optional

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import Message

from app.core.permissions import Permission, Role, has_permission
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


# ---------------- 🎤 Ovozli buyruqlar (/voice_help) ----------------
VOICE_LINES = (                     # (matn kaliti, kerakli ruxsatlardan bittasi) — `Tool.allow` bilan bir xil
    ("vh_find", (Permission.MAKE_OUTFLOW,)),
    ("vh_in", (Permission.MANAGE_WAREHOUSE, Permission.RECORD_OPS)),
    ("vh_debt", (Permission.MANAGE_WAREHOUSE, Permission.RECORD_OPS)),
    ("vh_out", (Permission.MAKE_OUTFLOW,)),
    ("vh_sal_get", (Permission.VIEW_ATTENDANCE,)),
    ("vh_sal_set", (Permission.MANAGE_WORKERS,)),
    ("vh_att", (Permission.MARK_ATTENDANCE,)),
    ("vh_hol", (Permission.MARK_ATTENDANCE,)),
)


def voice_help_text(t: Dict[str, str], role: Optional[Role], ai_on: bool = True) -> str:
    """Faqat shu rol bajara oladigan buyruqlar: so'z tartibi (nusxa olish mumkin) + bitta misol."""
    lines = [t[k] for k, perms in VOICE_LINES if any(has_permission(role, p) for p in perms)]
    tail = [t["vh_tail"]]
    if any(has_permission(role, p) for p in (Permission.MANAGE_WAREHOUSE, Permission.RECORD_OPS)):
        tail.append(t["vh_tail_store"])
    if not ai_on:
        tail.append(t["vh_off"])
    return "\n\n".join([t["vh_title"], "\n".join(lines), "\n".join(tail)])


@router.message(Command("voice_help"))
@router.message(F.text.in_(all_texts("btn_voice_help")))
async def voice_help(message: Message, t: Dict[str, str], user: User, state: Optional[FSMContext] = None,
                     ai_agent=None) -> None:
    from app.services.ai_agent import ai_allowed
    if not ai_allowed(user.role):
        await message.answer(t["no_permission"])
        return
    if state is not None:
        await state.clear()
    await message.answer(voice_help_text(t, user.role, bool(getattr(ai_agent, "enabled", False))),
                         reply_markup=main_menu_kb(t, user.role, real_role=user.real_role))
