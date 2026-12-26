"""⚡ Inline tugma darhol «yengil» bo'ladi: handler 0.3 s ichida javob bermasa — bot o'zi `answerCallbackQuery` yuboradi.

Keyin handler ogohlantirish (show_alert) bermoqchi bo'lsa, Telegram ikkinchi javobni ko'rsatmaydi — shuning uchun u
oddiy xabar bo'lib yuboriladi (hech narsa yo'qolmaydi)."""
from __future__ import annotations

import asyncio
import logging
from collections import OrderedDict
from typing import Any, Awaitable, Callable, Dict

from aiogram import BaseMiddleware
from aiogram.client.session.middlewares.base import BaseRequestMiddleware
from aiogram.methods import AnswerCallbackQuery, SendMessage
from aiogram.types import CallbackQuery, TelegramObject

logger = logging.getLogger(__name__)

DELAY = 0.3


class EarlyAnswer(BaseMiddleware):
    def __init__(self, delay: float = DELAY) -> None:
        self.delay = delay
        self.auto: "OrderedDict[str, int]" = OrderedDict()        # avtomatik javob berilganlar: id -> chat
        self.answered: "OrderedDict[str, bool]" = OrderedDict()

    async def __call__(self, handler: Callable[[TelegramObject, Dict[str, Any]], Awaitable[Any]],
                       event: TelegramObject, data: Dict[str, Any]) -> Any:
        if not isinstance(event, CallbackQuery):
            return await handler(event, data)
        task = asyncio.create_task(self._later(event))
        try:
            return await handler(event, data)
        finally:
            task.cancel()

    async def _later(self, event: CallbackQuery) -> None:
        await asyncio.sleep(self.delay)
        if event.id in self.answered:
            return
        self._put(self.auto, event.id, event.message.chat.id if event.message else event.from_user.id)
        try:
            await event.answer()
        except Exception:
            logger.debug("Tugmaga avtomatik javob bo'lmadi", exc_info=True)

    @staticmethod
    def _put(box: "OrderedDict[str, Any]", key: str, value: Any) -> None:
        box[key] = value
        while len(box) > 500:
            box.popitem(last=False)


class AnswerGuard(BaseRequestMiddleware):
    """`bot.session.middleware(AnswerGuard(early))`."""

    def __init__(self, early: EarlyAnswer) -> None:
        self._e = early

    async def __call__(self, make_request: Any, bot: Any, method: Any) -> Any:
        if isinstance(method, AnswerCallbackQuery):
            qid = method.callback_query_id
            again = qid in self._e.answered
            self._e._put(self._e.answered, qid, True)
            if again and qid in self._e.auto:
                if method.text and method.show_alert:
                    await make_request(bot, SendMessage(chat_id=self._e.auto[qid], text=method.text, parse_mode=None))
                return True
        return await make_request(bot, method)
