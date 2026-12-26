"""📱 Telefon raqamini bir martalik tasdiqlash (request_contact) va Admin tomonidan telefonni tahrirlash."""
from __future__ import annotations

import re
from app.services.textfix import esc as escape

from aiogram import F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import Message

from app.core.permissions import Permission, has_permission
from app.keyboards.reply import main_menu_kb
from app.models import User
from app.services.actor import current, set_actor
from app.storage.users import UserRepository

router = Router(name="profile")


class PhoneEdit(StatesGroup):
    waiting = State()                     # Admin: tanlangan foydalanuvchining yangi raqami


def normalize_phone(raw: str) -> str | None:
    """«+998 90 123-45-67», «901234567», «998901234567» -> «+998901234567»; noto'g'ri bo'lsa None."""
    digits = re.sub(r"\D", "", str(raw or ""))
    if len(digits) == 9:
        digits = "998" + digits
    if not 9 <= len(digits) <= 15:
        return None
    return "+" + digits


@router.message(F.contact)
async def got_contact(message: Message, t: dict[str, str], user: User, repo: UserRepository) -> None:
    c = message.contact
    if c is None or (c.user_id is not None and c.user_id != message.from_user.id):
        await message.answer(t["phone_not_own"])
        return
    phone = normalize_phone(c.phone_number)
    if phone is None:
        await message.answer(t["phone_bad"])
        return
    await repo.set_phone(user.id, phone)
    a = current()
    set_actor(user.id, a.name or user.full_name, a.username or (user.username or ""), phone)  # menyu tugmasiz
    await message.answer(t["phone_saved"].format(phone=escape(phone)),
                         reply_markup=main_menu_kb(t, user.role, user.real_role))
    if hasattr(repo, "set_kb_sig"):                       # tugma shu xabar bilan yo'qoldi — ortiqcha yangilash yo'q
        from app.services.keyboard_refresh import _current_url, user_signature
        fresh = await repo.get(user.id)
        if fresh is not None and user.real_role in (None, user.role):
            await repo.set_kb_sig(user.id, user_signature(_current_url(), fresh))


@router.message(StateFilter(PhoneEdit.waiting), F.text)
async def admin_phone_text(message: Message, t: dict[str, str], user: User, repo: UserRepository,
                           state: FSMContext) -> None:
    if not has_permission(user.real_role or user.role, Permission.MANAGE_USERS):
        await state.clear()
        return
    data = await state.get_data()
    target = await repo.get(int(data.get("uid", 0)))
    await state.clear()
    if target is None:
        await message.answer(t["already_processed"])
        return
    raw = (message.text or "").strip()
    if raw in ("-", "—", "0"):
        phone = None
    else:
        phone = normalize_phone(raw)
        if phone is None:
            await message.answer(t["phone_bad"])
            return
    await repo.set_phone(target.id, phone)
    from app.handlers.admin import _card_text
    from app.keyboards.inline import user_card_kb
    updated = await repo.get(target.id)
    await message.answer(t["phone_admin_saved"].format(name=escape(target.full_name), phone=escape(phone or "—")))
    await message.answer(_card_text(t, updated), reply_markup=user_card_kb(t, updated, is_self=target.id == user.id))
