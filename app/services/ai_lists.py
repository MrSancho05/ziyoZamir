"""📄 Uzun ro'yxatlar (AI javoblari): sahifalash va PDF / CSV eksport.

Model hech qachon 10 tadan ortiq qatorni matnga to'kmaydi — to'liq ro'yxat shu yerda saqlanadi va foydalanuvchiga
[⏪] [⬅️] [📄 1 / N] [➡️] [⏩] + [📄 PDF] [📊 CSV] tugmalari bilan ko'rsatiladi. Xotirada (30 daqiqa)."""
from __future__ import annotations

import csv
import io
import math
import time
from dataclasses import dataclass, field
from app.utils.formatting import format_uzs
from app.services.textfix import esc as escape
from typing import Any, Dict, List, Optional, Sequence

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

PAGE = 10
TTL = 1800.0


_MONEY_WORDS = ("сум", "uzs", "summa", "narx", "qarz", "qiymat", "цена", "долг", "баланс", "стоим", "жами", "jami", "итог")


def _is_money_header(h) -> bool:
    low = str(h or "").casefold()
    return any(w in low for w in _MONEY_WORDS) and not any(w in low for w in ("кол", "miqdor", "qty", "дата"))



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
    # faqat emoji — mobil ekranda so'zlar emojini siqib yashirmaydi
    nav: List[InlineKeyboardButton] = [
        InlineKeyboardButton(text="⏪", callback_data=AiPg(a="pg", p=0).pack()),
        InlineKeyboardButton(text="⬅️", callback_data=AiPg(a="pg", p=max(page - 1, 0)).pack()),
        InlineKeyboardButton(text=f"📄 {page + 1}/{n}", callback_data=AiPg(a="noop", p=page).pack()),
        InlineKeyboardButton(text="➡️", callback_data=AiPg(a="pg", p=min(page + 1, n - 1)).pack()),
        InlineKeyboardButton(text="⏩", callback_data=AiPg(a="pg", p=n - 1).pack()),
    ]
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


_STATUS = {"tugagan": "out", "тугаган": "out", "нет": "out", "kam": "low", "кам": "low", "мало": "low",
           "yetarli": "ok", "етарли": "ok", "достаточно": "ok"}


def to_pdf(lst: ListResult, tz=None, t: Optional[Dict[str, str]] = None) -> bytes:
    """📄 Executive jadval: ustunlar sarlavhasi har sahifada, raqamlar o'ngga, holat — rangli belgi.
    HTML entity lar («o&#x27;») ochiladi (executive.clean)."""
    import re
    from app.services.reports.executive import Pill, build_exec_pdf, clean
    page_fmt = (t or {}).get("pdf_page", "Sahifa {n} / {total}")
    cols = list(lst.columns)
    if not cols or not lst.rows:
        plain = [re.sub(r"<[^>]+>", "", f"{i}. {line}") for i, line in enumerate(lst.lines, 1)]
        return build_exec_pdf(lst.title, lines=plain, tz=tz, page_fmt=page_fmt)
    n = len(cols)
    rows = [[str(i)] + [r[c] if c < len(r) else "" for c in range(n)] for i, r in enumerate(lst.rows, 1)]

    def numeric(v: Any) -> bool:
        return isinstance(v, (int, float)) or bool(re.fullmatch(r"[−+-]?[\d\s.,%]+", clean(v) or "x"))
    right = [c + 1 for c in range(n) if all(numeric(r[c + 1]) or r[c + 1] in ("", None) for r in rows)]
    for r in rows:
        for c in range(1, n + 1):
            v = r[c]
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                if _is_money_header(cols[c - 1]):
                    r[c] = format_uzs(v)
                else:
                    r[c] = (f"{v:,.2f}".rstrip("0").rstrip(".")).replace(",", " ")
            else:
                kind = _STATUS.get(clean(v).casefold())
                if kind:
                    r[c] = Pill(kind, clean(v).upper())
    # ustun kengliklari: matn uzunligiga mutanosib (539 pt)
    lens = [max([len(clean(h))] + [len(clean(r[c + 1])) if not isinstance(r[c + 1], Pill) else 9 for r in rows[:200]])
            for c, h in enumerate(cols)]
    lens = [min(max(x, 5), 48) for x in lens]
    avail = 539 - 26
    widths = [26] + [avail * x / sum(lens) for x in lens]
    return build_exec_pdf(lst.title, f"{(t or {}).get('rep_total', 'Jami')}: {len(rows)}", [], [{"headers": ["№"] + cols, "rows": rows,
                                                           "widths": widths, "right_cols": right}],
                          tz=tz, page_fmt=page_fmt)


def from_rows(title: str, columns: Sequence[str], rows: Sequence[Sequence[Any]], fmt, filename: str) -> ListResult:
    """`fmt(row) -> str` — Telegram qatori."""
    rows = [list(r) for r in rows]
    return ListResult(title, list(columns), rows, [fmt(r) for r in rows], filename)
