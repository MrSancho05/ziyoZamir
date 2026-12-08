from app.services.textfix import esc as escape

from aiogram import Bot, Router
from aiogram.filters import CommandStart
from aiogram.types import Message

from app.core.permissions import Permission, Role, has_permission
from app.keyboards.inline import review_kb
from app.keyboards.reply import main_menu_kb
from app.models import User
from app.services.webapp_menu import sync_user_menu_button
from app.storage.users import UserRepository

router = Router(name="start")


@router.message(CommandStart())
async def cmd_start(message: Message, t: dict[str, str], user: User, repo: UserRepository, bot: Bot) -> None:
    text = t["welcome"].format(name=escape(user.full_name), role=t[f"role_{user.role.value}"])
    if user.role in (Role.WORKER, None):
        text += "\n\n" + t["caps_worker"]                 # ishchi: 2 qatorli qisqa yo'riqnoma
    elif has_permission(user.role, Permission.USE_AI):
        text += "\n\n" + t["caps_ai_tail"]                # 🤖 AI yordamchi: Admin va Boss
    await message.answer(text, reply_markup=main_menu_kb(t, user.role, user.real_role))
    await sync_user_menu_button(bot, user.id, user.role, user.lang)     # 🔘 Boss / Admin — chatda Dashboard tugmasi

    # Admin botga kirganda kutayotgan so'rovlar haqida eslatiladi
    if has_permission(user.role, Permission.MANAGE_USERS):
        pending = await repo.list_pending()
        if pending:
            await message.answer(
                t["pending_notice"].format(count=len(pending)),
                reply_markup=review_kb(t),
            )
