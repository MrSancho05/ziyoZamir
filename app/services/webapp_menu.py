"""Telegram chap pastki "Menu" tugmasi: FAQAT Boss va Admin uchun 📊 Dashboard (Mini App); Sklad nazoratchisi, Usta
va Ishchiga oddiy buyruqlar menyusi.

❗ Ularga `MenuButtonDefault` EMAS, aynan `MenuButtonCommands` qo'yiladi: «default» botning UMUMIY tugmasiga
qaytaradi va u Dashboard qilib qo'yilgan bo'lsa (tunnel skripti ilgari shunday qilgan), Ishchi va Skladchi ham
Dashboard ko'rardi. Umumiy tugma ham ishga tushishda buyruqlar menyusiga qaytariladi (`reset_default_button`).

Tugma har bir chat uchun alohida o'rnatiladi (chat_id bilan): umumiy (hamma uchun) tugma qo'yilsa, Ishchi ham
ko'rib, ochganda "ruxsat yo'q" xabarini olardi. Rol yoki til o'zgarganda qayta moslanadi."""
from __future__ import annotations

import asyncio
import logging

from aiogram import Bot
from aiogram.types import MenuButtonCommands, MenuButtonWebApp, WebAppInfo

from app.core.permissions import Role
from app.keyboards.webapp import dashboard_url, webapp_enabled
from app.models import User
from app.storage.users import UserRepository

logger = logging.getLogger(__name__)

DASHBOARD_ROLES = (Role.BOSS, Role.ADMIN)        # qolgan rollarda 📊 Dashboard umuman yo'q


def menu_button_for(role, lang: str, active: bool = True):
    """Rolga mos tugma: Boss / Admin — 📊 WebApp tugmasi (chat ro'yxati + yozish maydoni yonida), qolganlar — oddiy."""
    from app.locales.texts import get_texts
    if active and role in DASHBOARD_ROLES and webapp_enabled():
        return MenuButtonWebApp(text=get_texts(lang)["menu_btn_dashboard"],
                                web_app=WebAppInfo(url=dashboard_url(lang)))
    return MenuButtonCommands()


async def reset_default_button(bot: Bot) -> bool:
    """🔒 Botning umumiy (hamma uchun) Menu tugmasi hech qachon Dashboard bo'lmaydi."""
    try:
        await bot.set_chat_menu_button(menu_button=MenuButtonCommands())
        return True
    except Exception as exc:
        logger.warning("Umumiy Menu tugmasini tiklab bo'lmadi: %s", exc)
        return False


async def sync_user_menu_button(bot: Bot, user_id: int, role, lang: str = "uz") -> bool:
    """🔘 Bitta foydalanuvchining chat menyusi (`set_chat_menu_button(chat_id=user_id)`): Boss / Admin — rolga mos
    nomli «Dashboard» WebApp tugmasi; Sklad / Usta / Ishchi / ruxsatsiz — `MenuButtonCommands` (Dashboard yo'q).
    `role` — Role yoki uning qiymati («boss»). Xato bo'lsa (bot bloklangan / hali yozmagan) False qaytadi."""
    try:
        role = Role(role) if role is not None and not isinstance(role, Role) else role
    except ValueError:
        role = None
    if role in DASHBOARD_ROLES and not webapp_enabled():
        return False                         # manzil hali yo'q — tayyor bo'lganda watcher o'rnatadi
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
    await reset_default_button(bot)
    users = await repo.list_active()
    for user in users:
        await sync_menu_button(bot, user)
        await asyncio.sleep(0.05)            # Telegram limitlariga tegmaslik uchun
    count = sum(1 for u in users if u.role in DASHBOARD_ROLES) if webapp_enabled() else 0
    logger.info("📊 Dashboard Menu tugmasi o'rnatildi: %d ta Boss/Admin", count)
    return count


async def watch_webapp_url(bot: Bot, repo: UserRepository, interval: float = 30.0) -> None:
    """🔄 Ishga tushganda va Dashboard manzili o'zgarganda (data/webapp_url.txt / .env — Cloudflare tunnel yangilandi)
    barcha Boss / Admin chat «Menu» tugmalarini yangi manzil bilan qayta o'rnatadi (`set_chat_menu_button`).
    Bot qayta ishga tushirilmasa ham eski (ERR_NAME_NOT_RESOLVED) manzil qolib ketmaydi."""
    from app.keyboards.webapp import current_url
    last = None
    while True:
        try:
            url = current_url()
            if url != last:
                if url:
                    if last:
                        logger.info("🔄 Dashboard manzili o'zgardi: %s -> %s", last, url)
                else:
                    logger.warning("📊 Dashboard manzili sozlanmagan (WEBAPP_URL / data/webapp_url.txt): "
                                   "tugmalar ko'rsatilmaydi, foydalanuvchiga ogohlantirish chiqadi")
                await sync_all_menu_buttons(bot, repo)     # manzilsiz ham: boshqa rollardan Dashboard olib tashlanadi
                last = url
                # 🔄 pastki klaviatura: imzo o'zgargan foydalanuvchilarga bitta jim xabar (o'zgarmasa — hech narsa)
                from app.services.keyboard_refresh import refresh_keyboards
                await refresh_keyboards(bot, repo, url)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.warning("Dashboard manzilini tekshirib bo'lmadi", exc_info=True)
        await asyncio.sleep(interval)
