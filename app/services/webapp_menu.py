"""Telegram chap pastki "Menu" tugmasi: FAQAT Boss va Admin uchun 📊 Dashboard (Mini App); Sklad nazoratchisi va
Ishchiga oddiy menyu (MenuButtonDefault — avval o'rnatilgan tugma ham olib tashlanadi).

Tugma har bir chat uchun alohida o'rnatiladi (chat_id bilan): umumiy (hamma uchun) tugma qo'yilsa, Ishchi ham
ko'rib, ochganda "ruxsat yo'q" xabarini olardi. Rol yoki til o'zgarganda qayta moslanadi."""
from __future__ import annotations

import asyncio
import logging

from aiogram import Bot
from aiogram.types import MenuButtonDefault, MenuButtonWebApp, WebAppInfo

from app.core.permissions import Role
from app.keyboards.webapp import dashboard_url, webapp_enabled
from app.models import User
from app.storage.users import UserRepository

logger = logging.getLogger(__name__)

DASHBOARD_ROLES = (Role.BOSS, Role.ADMIN)        # sklad nazoratchisi — oddiy menyu (MenuButtonDefault)


def menu_button_for(role, lang: str, active: bool = True):
    """Rolga mos tugma: Boss / Admin — 📊 WebApp tugmasi (chat ro'yxati + yozish maydoni yonida), qolganlar — oddiy."""
    from app.locales.texts import get_texts
    if active and role in DASHBOARD_ROLES and webapp_enabled():
        return MenuButtonWebApp(text=get_texts(lang)["menu_btn_dashboard"],
                                web_app=WebAppInfo(url=dashboard_url(lang)))
    return MenuButtonDefault()


async def sync_user_menu_button(bot: Bot, user_id: int, role, lang: str = "uz") -> bool:
    """🔘 Bitta foydalanuvchining chat menyusi (`set_chat_menu_button(chat_id=user_id)`): Boss / Admin — rolga mos
    nomli «Dashboard» WebApp tugmasi; Sklad / Usta / Ishchi / ruxsatsiz — `MenuButtonDefault` (tugma ko'rinmaydi).
    `role` — Role yoki uning qiymati («boss»). Xato bo'lsa (bot bloklangan / hali yozmagan) False qaytadi."""
    if not webapp_enabled():
        return False
    try:
        role = Role(role) if role is not None and not isinstance(role, Role) else role
    except ValueError:
        role = None
    try:
        await bot.set_chat_menu_button(chat_id=user_id, menu_button=menu_button_for(role, lang))
        return True
    except Exception as exc:
        logger.debug("Menu tugmasini %s uchun o'rnatib bo'lmadi: %s", user_id, exc)
        return False


async def sync_menu_button(bot: Bot, user: User) -> None:
    """User obyekti uchun qisqa yo'l (admin tomonidan rol berilganda / o'zgartirilganda)."""
    await sync_user_menu_button(bot, user.id, user.role if user.is_active else None, user.lang)


async def sync_all_menu_buttons(bot: Bot, repo: UserRepository) -> int:
    """Ishga tushganda: barcha faol foydalanuvchilar. Boss/Admin soni qaytariladi."""
    if not webapp_enabled():
        return 0
    users = await repo.list_active()
    for user in users:
        await sync_menu_button(bot, user)
        await asyncio.sleep(0.05)            # Telegram limitlariga tegmaslik uchun
    count = sum(1 for u in users if u.role in DASHBOARD_ROLES)
    logger.info("📊 Dashboard Menu tugmasi o'rnatildi: %d ta Boss/Admin", count)
    return count
