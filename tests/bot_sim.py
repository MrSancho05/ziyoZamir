"""Botni telefondagidek boshqarish: haqiqiy router daraxti + soxta Telegram. Tugma YOZUVI bo'yicha bosiladi."""
import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace

import app.handlers
from aiogram import Bot
from aiogram.dispatcher.event.bases import UNHANDLED
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import CallbackQuery, Chat, InlineKeyboardMarkup, Message, User

from app.locales.texts import get_texts
from app.storage.memory import UserStore

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc)


def _loop_run(coro):
    try:
        loop = asyncio.get_event_loop_policy().get_event_loop()
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
    return loop.run_until_complete(coro)


class SimBot(Bot):
    """Har bir Telegram metodi yozib olinadi; xabarlar ekrandagidek saqlanadi (tahrirlash — o'sha xabarda)."""

    def __init__(self):
        super().__init__(token="42:TEST")
        self.calls, self.msgs, self.next_id = [], {}, 100

    async def __call__(self, method, request_timeout=None):
        name = type(method).__name__
        self.calls.append((name, method))
        if name in ("SendMessage", "SendDocument"):
            self.next_id += 1
            m = SimpleNamespace(id=self.next_id, chat=method.chat_id, text=getattr(method, "text", None) or method.caption or "",
                                kb=method.reply_markup)
            self.msgs[m.id] = m
            return self.wrap(m)
        if name in ("EditMessageText", "EditMessageReplyMarkup"):
            m = self.msgs[method.message_id]
            m.text, m.kb = getattr(method, "text", m.text), method.reply_markup
            return self.wrap(m)
        if name == "DeleteMessage":
            self.msgs.pop(method.message_id, None)
        return True

    def wrap(self, m):
        kb = m.kb if isinstance(m.kb, InlineKeyboardMarkup) else None
        return Message(message_id=m.id, date=NOW, chat=Chat(id=m.chat, type="private"), text=m.text or "-",
                       reply_markup=kb).as_(self)


class Phone:
    """Bitta foydalanuvchining telefoni."""

    def __init__(self, user, run=None, **deps):
        self.user, self.deps, self.run = user, deps, run or _loop_run
        self.bot, self.t = SimBot(), get_texts(user.lang)
        self.store = deps.pop("store", None) or UserStore()
        self.state = FSMContext(storage=MemoryStorage(), key=StorageKey(bot_id=42, chat_id=user.id, user_id=user.id))
        self.alerts = []

    # ---- ekran ----
    @property
    def mine(self):
        return [m for m in self.bot.msgs.values() if m.chat == self.user.id]

    @property
    def last(self):
        return max(self.mine, key=lambda m: m.id)

    @property
    def text(self):
        return self.last.text

    def labels(self, m=None):
        kb = (m or self.last).kb
        return [b.text for r in kb.inline_keyboard for b in r] if isinstance(kb, InlineKeyboardMarkup) else []

    # ---- harakat ----
    async def _feed(self, kind, event):
        data = dict(self.deps, bot=self.bot, user=self.user, t=self.t, lang=self.user.lang, store=self.store,
                    state=self.state, raw_state=await self.state.get_state(), event_from_user=event.from_user)
        return await app.handlers.router.propagate_event(kind, event, **data)

    def _who(self):
        return User(id=self.user.id, is_bot=False, first_name="T")

    def say(self, text):
        msg = Message(message_id=1, date=NOW, chat=Chat(id=self.user.id, type="private"), from_user=self._who(),
                      text=text).as_(self.bot)
        if self.run(self._feed("message", msg)) is UNHANDLED:
            raise AssertionError(f"xabarga javob yo'q: {text!r}")
        return self

    def tap(self, label, msg=None):
        for m in ([msg] if msg else sorted(self.mine, key=lambda m: -m.id)):
            kb = m.kb
            for b in ([b for r in kb.inline_keyboard for b in r] if isinstance(kb, InlineKeyboardMarkup) else []):
                if b.text == label or (label.endswith("*") and b.text.startswith(label[:-1])):
                    return self.press(b.callback_data, m)
        raise AssertionError(f"tugma yo'q: {label!r}; ekranda: {self.labels()} — {self.text[:200]}")

    def press(self, data, m=None):
        n = len(self.bot.calls)
        cb = CallbackQuery(id="1", from_user=self._who(), chat_instance="1", data=data,
                           message=self.bot.wrap(m or self.last)).as_(self.bot)
        if self.run(self._feed("callback_query", cb)) is UNHANDLED:
            raise AssertionError(f"tugma ishlamadi: {data!r}")
        self.alerts = [c.text for name, c in self.bot.calls[n:] if name == "AnswerCallbackQuery" and c.text]
        return self
