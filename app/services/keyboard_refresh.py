"""🔄 Pastki klaviatura (ReplyKeyboardMarkup)ni /start siz yangilash.

Telegram pastki klaviaturani faqat yangi xabar bilan almashtiradi. Bot yangilanganda (tugma nomi / tartibi yoki
Dashboard manzili o'zgarganda) foydalanuvchilar eski tugmalar bilan qolmasligi uchun:

• `compute_keyboard_signature(url, ...)` — faol WEBAPP_URL + pastki klaviatura tugmalari
  (matn, tartib) dan qisqa SHA-256 imzo;
• `refresh_keyboards(bot, repo, url)` — ishga tushishda va URL o'zgarganda: imzosi farq qiladigan faol Admin
  foydalanuvchiga (boshqa rollarga emas) BITTA jim xabar (`disable_notification=True`) rolga mos klaviatura bilan yuboriladi va imzo
  darhol SQLite (`users.last_kb_sig`) ga yoziladi — o'zgarishsiz qayta ishga tushishlar hech kimga xabar yubormaydi;
• `KeyboardRefreshMiddleware` — jim xabarni o'tkazib yuborgan foydalanuvchi keyingi bosishida (FSM oqimi
  bo'lmaganda) shu yangilanishni oladi."""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from typing import Any, Awaitable, Callable, Dict, Iterable, List, Optional

from aiogram import BaseMiddleware
from aiogram.types import Message, ReplyKeyboardMarkup, TelegramObject

from app.core.permissions import Role
from app.locales.texts import get_texts
from app.services.workdays import quiet_today

logger = logging.getLogger(__name__)

SIG_LEN = 16
SEND_DELAY = 0.05                     # Telegram limitlari: ~20 xabar / s
LANGS = ("uz", "cyrl", "ru")


def keyboard_layout(kb: ReplyKeyboardMarkup) -> List[List[List[Any]]]:
    """[[["➕ Kirim", None], ...], ...] — matn va web_app manzili qator-qator. 📱 bir martalik «Telefon» tugmasi
    imzoga kirmaydi (u o'z oqimida yo'qoladi; aks holda telefon yuborilgach ortiqcha xabar ketardi)."""
    out = []
    for row in kb.keyboard:
        cells = [[b.text, getattr(getattr(b, "web_app", None), "url", None)]
                 for b in row if not getattr(b, "request_contact", False)]
        if cells:
            out.append(cells)
    return out


def user_keyboard(user, t: Optional[Dict[str, str]] = None) -> ReplyKeyboardMarkup:
    """Foydalanuvchining hozirgi asosiy menyusi (📱 telefon tugmasi — shu foydalanuvchining holati bo'yicha)."""
    from app.keyboards.reply import main_menu_kb
    from app.services.actor import reset_actor, set_actor
    t = t or get_texts(getattr(user, "lang", None) or "uz")
    token = set_actor(user.id, getattr(user, "full_name", "") or "", getattr(user, "username", "") or "",
                      getattr(user, "phone", "") or "")
    try:
        return main_menu_kb(t, user.role)
    finally:
        reset_actor(token)


def compute_keyboard_signature(webapp_url: str, keyboards: Optional[Iterable[ReplyKeyboardMarkup]] = None) -> str:
    """Qisqa SHA-256 (16 hex): normallashtirilgan Dashboard manzili + klaviatura(lar) tartibi va matnlari.
    `keyboards` berilmasa — barcha rollar × barcha tillar menyulari (umumiy imzo)."""
    from app.config import normalize_webapp_url
    if keyboards is None:
        from app.keyboards.reply import main_menu_kb
        keyboards = [main_menu_kb(get_texts(lang), role) for role in Role for lang in LANGS]
    payload = {"url": normalize_webapp_url(webapp_url) or "", "kb": [keyboard_layout(k) for k in keyboards if k is not None]}
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:SIG_LEN]


def user_signature(webapp_url: str, user, kb: Optional[ReplyKeyboardMarkup] = None) -> str:
    """Foydalanuvchining pastki klaviaturasi imzosi (bo'limlar inline — ular eskirmaydi)."""
    kb = kb or user_keyboard(user)
    sig = compute_keyboard_signature(webapp_url, [kb])
    # 📱 «Telefon» qatori ko'rinib turibdi: raqam tasdiqlansa (o'zi yoki Admin) — keyingi bosishda jim olib tashlanadi
    phone = any(getattr(b, "request_contact", False) for row in kb.keyboard for b in row)
    return f"{sig}+" if phone else sig


def _current_url() -> str:
    from app.keyboards.webapp import current_url
    return current_url()


async def refresh_keyboards(bot, repo, webapp_url: Optional[str] = None) -> int:
    """Imzosi eskirgan har bir faol foydalanuvchiga bitta jim xabar. Yuborilganlar soni qaytariladi.
    Bloklagan / yetib bo'lmaydigan foydalanuvchi sikl to'xtatmaydi (imzo yozilmaydi — keyingi safar urinadi)."""
    if not hasattr(repo, "set_kb_sig") or await quiet_today():
        return 0                  # 📅 dam kuni: o'zidan xabar yo'q — keyingi bosishida (middleware) yangilanadi
    url = _current_url() if webapp_url is None else webapp_url
    sent = 0
    for user in await repo.list_active():
        try:
            if not user.is_active or user.role != Role.ADMIN:
                continue          # boshqa rollarga o'z-o'zidan xabar yo'q — keyingi bosishida (middleware)
            kb = user_keyboard(user)
            sig = user_signature(url, user, kb)
            if sig == getattr(user, "last_kb_sig", None):
                continue
            t = get_texts(user.lang or "uz")
            await bot.send_message(user.id, t["kb_refreshed"], reply_markup=kb, disable_notification=True)
            await repo.set_kb_sig(user.id, sig)
            sent += 1
            await asyncio.sleep(SEND_DELAY)
        except asyncio.CancelledError:
            raise
        except Exception as exc:          # TelegramForbiddenError (bloklagan), chat topilmadi, tarmoq ...
            logger.info("🔄 Klaviaturani %s ga yuborib bo'lmadi: %s", getattr(user, "id", "?"), exc)
    if sent:
        logger.info("🔄 Pastki klaviatura yangilandi: %d ta foydalanuvchi (jim xabar)", sent)
    return sent


class KeyboardRefreshMiddleware(BaseMiddleware):
    """Oddiy xabar (FSM oqimi tashqarisida) kelganda: foydalanuvchining imzosi eskirgan bo'lsa, javobdan OLDIN jim
    yangilash xabari yuboriladi — /start bosish shart emas. AccessMiddleware dan KEYIN ro'yxatdan o'tadi."""

    def __init__(self, repo) -> None:
        self._repo = repo

    async def __call__(self, handler: Callable[[TelegramObject, Dict[str, Any]], Awaitable[Any]],
                       event: TelegramObject, data: Dict[str, Any]) -> Any:
        user = data.get("user")
        if isinstance(event, Message) and user is not None and getattr(user, "is_active", False):
            try:
                await self._maybe_refresh(event, data, user)
            except Exception:
                logger.debug("🔄 Klaviaturani tekshirib bo'lmadi", exc_info=True)
        return await handler(event, data)

    async def _maybe_refresh(self, event: Message, data: Dict[str, Any], user) -> None:
        if getattr(user, "real_role", None) not in (None, user.role):
            return                                       # 🎭 admin rolni sinayapti — tegilmaydi
        state = data.get("state")
        if state is not None and await state.get_state() is not None:
            return                                       # oqim ichida o'z klaviaturasi bor
        if event.contact is not None:
            return                                       # 📱 telefon oqimi o'z menyusini yuboradi
        t = data.get("t") or get_texts(user.lang or "uz")
        kb = user_keyboard(user, t)
        sig = user_signature(_current_url(), user, kb)
        if sig == getattr(user, "last_kb_sig", None):
            return
        if (event.text or "").startswith("/start"):
            await self._repo.set_kb_sig(user.id, sig)   # /start o'zi yangi menyuni yuboradi — ikkinchi xabar yo'q
            return
        await event.answer(t["kb_refreshed" if user.role == Role.ADMIN else "kb_quiet"], reply_markup=kb, disable_notification=True)
        await self._repo.set_kb_sig(user.id, sig)
