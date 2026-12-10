"""🎙 Ovoz / audio — har qanday holatda AI agentga (Boss, Admin, Sklad, Usta).

Routerlar ichida ENG BIRINCHI turadi: foydalanuvchi biror jarayon ichida (summa kiritish, savat, tahrirlash
menyusi va h.k.) bo'lsa ham ovozli xabar yo'qolmaydi — ochiq FSM holati tozalanadi («↩️ Ochiq amal bekor
qilindi») va xabar to'g'ridan-to'g'ri agentga yuboriladi. O'zi yozgan va forward qilingan ovozlar hamda 15 MB
gacha audio fayllar (mp3, m4a, ogg ...) bir xil quvurdan o'tadi: 🎙 audio baytlari TO'G'RIDAN-TO'G'RI Gemini ga
(bitta chaqiruv, alohida transkripsiya va «Eshitdim» xabari yo'q) -> vosita / karta.
AI o'chiq yoki rol AI ga ruxsatsiz (Ishchi) bo'lsa — xabar keyingi handlerlarga o'tadi (SkipHandler)."""
from __future__ import annotations

import logging
from typing import Dict, Optional

from aiogram import F, Router
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.fsm.context import FSMContext
from aiogram.types import Message

from app.core.permissions import Role
from app.models import User

logger = logging.getLogger(__name__)
router = Router(name="voice")


def voice_ai_on(ai_agent, user: Optional[User]) -> bool:
    from app.services.ai_agent import ai_allowed
    return bool(user is not None and ai_agent is not None and getattr(ai_agent, "enabled", False)
                and ai_allowed(user.role))


@router.message(F.voice | F.audio)
async def voice_to_agent(message: Message, t: Dict[str, str], user: Optional[User] = None,
                         state: Optional[FSMContext] = None, ai_agent=None, warehouse=None, repo=None) -> None:
    if not voice_ai_on(ai_agent, user):
        raise SkipHandler()
    if state is not None and await state.get_state() is not None:
        await state.clear()                        # 🔓 ochiq jarayon — ovoz uni bekor qiladi (yo'qolib ketmaydi)
        await message.answer(t["ai_flow_reset"])
    if user.role == Role.MASTER:
        from app.handlers.master import voice as master_voice
        await master_voice(message, t, state, warehouse, ai_agent=ai_agent, user=user, repo=repo)
        return
    from app.handlers.fallback import _ask_ai
    await _ask_ai(message, t, user, state, ai_agent, repo)
