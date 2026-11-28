"""📄 Uzun ro'yxatlar (AI javoblari): sahifalash va PDF / CSV eksport.

Model hech qachon 10 tadan ortiq qatorni matnga to'kmaydi — to'liq ro'yxat shu yerda saqlanadi va foydalanuvchiga
[⏪] [⬅️] [📄 1 / N] [➡️] [⏩] + [📄 PDF] [📊 CSV] tugmalari bilan ko'rsatiladi. Xotirada (30 daqiqa)."""
from __future__ import annotations

import csv
import io
import math
import time
from dataclasses import dataclass, field
from html import escape
from typing import Any, Dict, List, Optional, Sequence

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

PAGE = 10
TTL = 1800.0


@dataclass
class ListResult:
    title: str
    columns: List[str]
    rows: List[List[Any]]                 # CSV / PDF uchun
    lines: List[str]                      # Telegram (HTML) uchun, har biri bitta qator
    filename: str = "hisobot"
    created: float = field(default_factory=time.monotonic)

    @property
    def pages(self) -> int:
        return max(1, math.ceil(len(self.lines) / PAGE))


_CACHE: Dict[int, ListResult] = {}


def store(user_id: int, lst: ListResult) -> None:
    _CACHE[user_id] = lst


def get(user_id: int) -> Optional[ListResult]:
    lst = _CACHE.get(user_id)
    if lst is None or time.monotonic() - lst.created > TTL:
        _CACHE.pop(user_id, None)
        return None
    return lst


def page_text(lst: ListResult, page: int) -> str:
    page = min(max(page, 0), lst.pages - 1)
    chunk = lst.lines[page * PAGE:(page + 1) * PAGE]
    start = page * PAGE
    body = "\n".join(f"{start + i + 1}. {line}" for i, line in enumerate(chunk))
    return f"📋 <b>{escape(lst.title)}</b> · {len(lst.lines)}\n\n{body}"


def pager_kb(t: Dict[str, str], lst: ListResult, page: int) -> InlineKeyboardMarkup:
    from app.keyboards.callbacks import AiPg
    n = lst.pages
    page = min(max(page, 0), n - 1)
    nav: List[InlineKeyboardButton] = []
    if n > 2:
        nav.append(InlineKeyboardButton(text=t["pg_first"], callback_data=AiPg(a="pg", p=0).pack()))
    nav.append(InlineKeyboardButton(text=t["pg_prev"], callback_data=AiPg(a="pg", p=max(page - 1, 0)).pack()))
    nav.append(InlineKeyboardButton(text=f"📄 {page + 1} / {n}", callback_data=AiPg(a="noop", p=page).pack()))
    nav.append(InlineKeyboardButton(text=t["pg_next"], callback_data=AiPg(a="pg", p=min(page + 1, n - 1)).pack()))
    if n > 2:
        nav.append(InlineKeyboardButton(text=t["pg_last"], callback_data=AiPg(a="pg", p=n - 1).pack()))
    rows = [nav] if n > 1 else []
    rows.append([InlineKeyboardButton(text="📄 PDF", callback_data=AiPg(a="pdf", p=page).pack()),
                 InlineKeyboardButton(text="📊 CSV", callback_data=AiPg(a="csv", p=page).pack())])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def to_csv(lst: ListResult) -> bytes:
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow([lst.title])
    w.writerow([])
    w.writerow(["№"] + list(lst.columns))
    for i, r in enumerate(lst.rows, 1):
        w.writerow([i] + list(r))
    return out.getvalue().encode("utf-8-sig")             # Excel kirill / o'zbek harflarini to'g'ri ochadi


def to_pdf(lst: ListResult, tz=None) -> bytes:
    from app.services.reports.pdf import build_text_pdf
    import re
    plain = [re.sub(r"<[^>]+>", "", f"{i}. {line}") for i, line in enumerate(lst.lines, 1)]
    return build_text_pdf(lst.title, plain, tz)


def from_rows(title: str, columns: Sequence[str], rows: Sequence[Sequence[Any]], fmt, filename: str) -> ListResult:
    """`fmt(row) -> str` — Telegram qatori."""
    rows = [list(r) for r in rows]
    return ListResult(title, list(columns), rows, [fmt(r) for r in rows], filename)
