"""🔄 Sinxron holati (faqat Admin): navbat, xatolar, qayta yuborish + terminal xato haqida qisqa ogohlantirish."""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Dict, Iterable

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from app.keyboards.callbacks import SyCb
from app.locales.texts import get_texts
from app.services.textfix import esc

logger = logging.getLogger(__name__)


def text(t: Dict[str, str], h: Dict[str, Any], tz: Any = None) -> str:
    lines = [t["sy_title"]]
    if h["failed"]:
        lines.append(t["sy_failed"].format(n=h["failed"], error=esc(str(h["error"] or "—").removeprefix("net:")[:160], quote=False)))
    if h["pending"]:
        lines.append(t["sy_pending" if h["online"] else "sy_offline"].format(n=h["pending"]))
    if not h["failed"] and not h["pending"]:
        lines.append(t["sy_ok"])
    if h["last_done"]:
        lines.append(t["sy_last"].format(time=datetime.fromtimestamp(h["last_done"], tz).strftime("%d.%m.%Y %H:%M")))
    return "\n".join(lines)


def kb(t: Dict[str, str], h: Dict[str, Any]) -> InlineKeyboardMarkup:
    retry = h["failed"] or h["pending"]
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
        text=t["sy_btn_retry" if retry else "sy_btn_refresh"], callback_data=SyCb(a="retry" if retry else "view").pack())]])


async def alert_admins(bot: Any, repo: Any, admin_ids: Iterable[int], error: str) -> int:
    """🔴 Faqat ADMIN_IDS: yozuv botda saqlangan, lekin Google ga yetmadi."""
    sent = 0
    for uid in admin_ids:
        user = await repo.get(uid)
        t = get_texts(getattr(user, "lang", None) or "uz")
        try:
            await bot.send_message(uid, t["sy_alert"].format(error=esc(error[:200], quote=False)),
                                   reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
                                       text=t["sy_btn_retry"], callback_data=SyCb(a="retry").pack())]]))
            sent += 1
        except Exception:
            logger.warning("Admin %s ga sinxron xatosini yuborib bo'lmadi", uid, exc_info=True)
    return sent
