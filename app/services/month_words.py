"""📅 Matndan oy: «noyabr», «Noyabr oyidagi», «ноябрь», «ноября», «Ноябр», «11.2026», «2026-11», «11-oy»."""
from __future__ import annotations

import re
from datetime import date
from typing import Optional, Tuple

_STEMS = {
    1: ("yanvar", "январ"), 2: ("fevral", "феврал"), 3: ("mart", "март"), 4: ("aprel", "апрел"),
    5: ("may", "май", "мая"), 6: ("iyun", "июн", "ийун"), 7: ("iyul", "июл", "ийул"), 8: ("avgust", "август"),
    9: ("sentabr", "sentyabr", "сентабр", "сентябр"), 10: ("oktabr", "oktyabr", "октабр", "октябр"),
    11: ("noyabr", "ноябр"), 12: ("dekabr", "декабр"),
}
_WORD = re.compile(r"[a-zа-яёўқғҳʻʼ'’`]+", re.IGNORECASE)
_NUM = (re.compile(r"\b(\d{4})[-./](\d{1,2})\b"), re.compile(r"\b(\d{1,2})[-./](\d{4})\b"))
_YEAR = re.compile(r"\b(20\d{2})\b")
_NTH = re.compile(r"\b(\d{1,2})\s*-?\s*(?:oy|ой|месяц)", re.IGNORECASE)


def month_in(text: str) -> Optional[int]:
    for w in _WORD.findall(str(text or "").casefold()):
        for m, stems in _STEMS.items():
            if any(w.startswith(s) for s in stems) and not (m == 5 and w.startswith("mayd")):
                return m
    return None


def find_month(text: str, today: date) -> Optional[Tuple[int, int]]:
    """(yil, oy). Yil aytilmasa — bugungi kundan oldingi eng yaqin shu oy (dekabrda «noyabr» -> shu yil)."""
    s = str(text or "")
    for i, rx in enumerate(_NUM):
        m = rx.search(s)
        if m:
            y, mo = (int(m.group(1)), int(m.group(2))) if i == 0 else (int(m.group(2)), int(m.group(1)))
            if 1 <= mo <= 12:
                return y, mo
    mo = month_in(s)
    if mo is None:
        m = _NTH.search(s)
        mo = int(m.group(1)) if m and 1 <= int(m.group(1)) <= 12 else None
    if mo is None:
        return None
    ym = _YEAR.search(s)
    if ym:
        return int(ym.group(1)), mo
    return (today.year if mo <= today.month else today.year - 1), mo
