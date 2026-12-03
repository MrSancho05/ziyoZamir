"""👤 Joriy foydalanuvchi (kim kiritdi) — so'rov davomida ContextVar orqali har qanday servisga yetib boradi.

AccessMiddleware har bir Telegram update uchun `set_actor(...)` chaqiradi; servislar yozuv paytida `current()`
orqali ID / ism / @username / telefonni oladi (audit trail). Fon vazifalarida — bo'sh (Bot)."""
from __future__ import annotations

from contextvars import ContextVar
from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class Actor:
    user_id: Optional[int] = None
    name: str = ""
    username: str = ""
    phone: str = ""

    @property
    def label(self) -> str:
        return self.name or (f"@{self.username}" if self.username else "") or "Bot"


_EMPTY = Actor()
_actor: ContextVar[Actor] = ContextVar("zz_actor", default=_EMPTY)


def set_actor(user_id: Optional[int], name: str = "", username: str = "", phone: str = ""):
    return _actor.set(Actor(user_id, str(name or ""), str(username or "").lstrip("@"), str(phone or "")))


def reset_actor(token) -> None:
    try:
        _actor.reset(token)
    except (ValueError, LookupError):
        _actor.set(_EMPTY)


def current() -> Actor:
    return _actor.get()
