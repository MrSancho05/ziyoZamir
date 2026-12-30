"""📄 AI ro'yxatlari: [⬅️] [1/3] [➡️] sahifalash va [📄 PDF] [📊 CSV] eksport; 📄 Batafsil.

FAQAT O'QISH: tasdiqlash qoralamalari (bir martalik, 10 daqiqa) bilan aloqasi yo'q — sahifalar va PDF / CSV istalgan
vaqtda, istalgancha. Ro'yxat `app/services/ai_lists.py` da kalit bo'yicha (muddatsiz); bot qayta ishga tushgan bo'lsa
— SQLite retseptidan jim qayta tuziladi. Yangi xabar yaratilmaydi — o'sha xabar tahrirlanadi."""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from typing import Dict, Optional

from aiogram import F, Router
from aiogram.types import BufferedInputFile, CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup

from app.keyboards.callbacks import AiPg, TpCb
from app.models import User
from app.services import ai_lists, pages

logger = logging.getLogger(__name__)
router = Router(name="ai_lists")


def more_kb(t: Dict[str, str], dashboard: bool, key: str = "") -> Optional[InlineKeyboardMarkup]:
    """Tahliliy javob ostidagi tugmalar: [📊 Jonli Dashboard] [📄 Batafsil]."""
    from app.keyboards.webapp import dashboard_rows
    rows = dashboard_rows(t) if dashboard else []
    row = [InlineKeyboardButton(text=t["ai_btn_more"], callback_data=AiPg(a="more", p=0, k=key).pack())]
    if rows:
        rows[0] = rows[0] + row
    else:
        rows = [row]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def dashboard_kb(t: Dict[str, str]) -> Optional[InlineKeyboardMarkup]:
    from aiogram.types import WebAppInfo
    from app.keyboards.webapp import dashboard_url, webapp_enabled
    if not webapp_enabled():
        return None
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
        text=t["ai_btn_dashboard"], web_app=WebAppInfo(url=dashboard_url(t.get("lang_code", "uz"))))]])


@router.callback_query(AiPg.filter())
async def on_page(callback: CallbackQuery, callback_data: AiPg, t: Dict[str, str], user: User,
                  settings=None, ai_agent=None) -> None:
    lst = ai_lists.get(user.id, callback_data.k)
    if lst is None:                                   # bot qayta ishga tushgan: hozirgi ma'lumot bilan qayta tuziladi
        try:
            lst = await ai_lists.recall(user, callback_data.k, ai_agent, t.get("lang_code", "uz"))
        except Exception:
            logger.exception("Ro'yxatni qayta tuzib bo'lmadi")
            lst = None
    if lst is None:
        await callback.answer(t["ai_list_gone"], show_alert=True)
        return
    if callback_data.a == "noop":
        await callback.answer()
        return
    if callback_data.a in ("pdf", "csv"):
        await callback.answer("⏳")
        tz = getattr(settings, "timezone", None)
        data = await (asyncio.to_thread(ai_lists.to_csv, lst) if callback_data.a == "csv" else asyncio.to_thread(ai_lists.to_pdf, lst, tz, t))
        stamp = datetime.now(tz).strftime("%Y-%m-%d") if tz else datetime.now().strftime("%Y-%m-%d")
        name = f"{lst.filename}_{stamp}.{callback_data.a}"
        await callback.message.answer_document(BufferedInputFile(data, filename=name),
                                               caption=t["ai_file_caption"].format(name=name))
        return
    await callback.answer()
    page = callback_data.p
    text = ai_lists.page_text(lst, page)
    kb = ai_lists.pager_kb(t, lst, page)
    if callback_data.a == "more":                      # 📄 Batafsil — yangi xabar
        await callback.message.answer(text, reply_markup=kb)
        return
    from app.utils.pagination import safe_edit
    await safe_edit(callback.message, text, kb)          # DOIM joyida tahrir — dublikat xabar yo'q


@router.callback_query(TpCb.filter())
async def on_text_page(callback: CallbackQuery, callback_data: TpCb, t: Dict[str, str], user: User) -> None:
    """📑 Uzun javob: sahifa o'sha xabarning o'zida almashadi."""
    found = await pages.get(user.id, callback_data.k)
    if not found:
        await callback.answer(t["ai_list_gone"], show_alert=True)
        return
    await callback.answer()
    page = min(max(callback_data.p, 0), len(found) - 1)
    from app.utils.pagination import safe_edit
    await safe_edit(callback.message, found[page],
                    pages.keyboard_for(callback_data.k, page, len(found), callback.message.reply_markup))
