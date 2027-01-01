"""🧹 HTML entity muammosi (&#x27; &quot; &amp;) — butun bot bo'yicha yagona yechim.

1. `esc()` — Telegram HTML matni uchun: avval `html.unescape` (ikki marta escape bo'lmasin), keyin faqat
   `& < >` escape qilinadi (`'` va `"` o'zgarmaydi — «qo'shish», «so'm» toza ko'rinadi).
2. `EntityFixMiddleware` — Telegramga ketayotgan HAR BIR so'rovda oxirgi himoya: ikki marta escape bo'lgan
   `&amp;#x27;` lar tuzatiladi, parse_mode'siz matn va tugmalar to'liq unescape qilinadi."""
from __future__ import annotations

import html as _html
import re
from typing import Any

_DOUBLE = re.compile(r"&amp;(#x?[0-9a-fA-F]+|quot|apos|amp|lt|gt);")
_APOS = re.compile(r"&(#x27|#39|apos);", re.IGNORECASE)


def esc(value: Any, quote: bool = False) -> str:
    """HTML parse_mode matni uchun xavfsiz va toza (apostrof / qo'shtirnoq escape qilinmaydi)."""
    s = _html.unescape(_html.unescape(str(value if value is not None else "")))
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def plain(value: Any) -> str:
    """Teglarsiz oddiy matn (tugma, alert, PDF): barcha entity'lar belgiga aylanadi."""
    return _html.unescape(_html.unescape(str(value if value is not None else "")))


def fix_html(text: str) -> str:
    """HTML matnda: `&amp;#x27;` -> `'`, `&#x27;` -> `'` (teglar va boshqa escape'lar saqlanadi)."""
    if not text or "&" not in text:
        return text
    prev = None
    while prev != text:                      # &amp;amp;#x27; kabi ko'p qavatli holatlar ham
        prev, text = text, _DOUBLE.sub(r"&\1;", text)
    return _APOS.sub("'", text)


def _fix_markup(markup: Any) -> None:
    rows = getattr(markup, "inline_keyboard", None) or getattr(markup, "keyboard", None) or []
    for row in rows:
        for b in row:
            t = getattr(b, "text", None)
            if isinstance(t, str) and "&" in t:
                try:
                    b.text = plain(t)
                except Exception:
                    pass


def fix_method(method: Any) -> None:
    pm = getattr(method, "parse_mode", "html")
    explicit_none = "parse_mode" in getattr(method, "model_fields_set", set()) and pm is None
    for field in ("text", "caption"):
        v = getattr(method, field, None)
        if isinstance(v, str) and "&" in v:
            try:
                setattr(method, field, plain(v) if explicit_none else fix_html(v))
            except Exception:
                pass
    if type(method).__name__ == "AnswerCallbackQuery":           # alert — HTML emas
        v = getattr(method, "text", None)
        if isinstance(v, str) and "&" in v:
            method.text = plain(v)
    markup = getattr(method, "reply_markup", None)
    if markup is not None:
        _fix_markup(markup)


try:
    from aiogram.client.session.middlewares.base import BaseRequestMiddleware

    class EntityFixMiddleware(BaseRequestMiddleware):
        async def __call__(self, make_request, bot, method):
            try:
                fix_method(method)
            except Exception:
                pass
            return await make_request(bot, method)
except Exception:                                                  # aiogram yo'q (testlar)
    EntityFixMiddleware = None  # type: ignore


def drop_zero_skipped(template: str, skipped: int) -> str:
    """Narxsiz tovar bo'lmasa «⛔ ... 0 ta» qatori umuman chiqmaydi."""
    if skipped:
        return template
    # UzsText saqlanadi — aks holda «{value:uzs}» formatlanmaydi (ValueError)
    return type(template)("\n".join(ln for ln in template.split("\n") if not ln.startswith("⛔")))
