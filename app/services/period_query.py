"""📅 Boss davr so'rovlari: matn / ovozdan aniq sana oralig'i (Asia/Tashkent bugungi kuni bilan).

Qo'llab-quvvatlanadi (uz lotin / кирилл / рус):
* kun — «bugun», «kecha», «o'tgan kuni», «03.12.2026», «3-dekabr», «сегодня», «вчера»;
* hafta — «shu hafta», «o'tgan hafta», «эта неделя», «прошлая неделя»;
* oy — «shu oy», «o'tgan oy», «noyabr oyi», «ноябрь 2026», «11-oy»;
* mavsum — «kuzgi mavsum», «qish», «bahor», «yoz», «осень», «зима», «весна», «лето»;
* chorak — «4-chorak», «IV chorak», «4 квартал», «Q4»;
* yil — «2026 yil», «shu yil», «o'tgan yil», «2026 год»;
* oraliq — «15.11.2026 dan 04.12.2026 gacha», «с 15.11.2026 по 04.12.2026», «oxirgi 10 kun», «последние 7 дней».

`parse_period(text, today)` -> `Period(start, end, kind)` yoki None. Kelajakdagi qism bugungi kungacha qisqartiriladi."""
from __future__ import annotations

import calendar
import re
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Optional

from app.services.month_words import find_month, month_in


@dataclass(frozen=True)
class Period:
    start: date
    end: date
    kind: str              # day | week | month | season | quarter | year | range

    def iso(self) -> list:
        return [self.start.isoformat(), self.end.isoformat()]


def _norm(text: str) -> str:
    s = str(text or "").casefold().replace("ё", "е")
    for ch in "‘’ʻʼ`´":
        s = s.replace(ch, "'")
    return " ".join(s.split())


def _clip(start: date, end: date, today: date, kind: str) -> Period:
    if start > end:
        start, end = end, start
    if start <= today < end:
        end = today                                 # kelajak qismi hali yo'q
    return Period(start, end, kind)


def _month_bounds(y: int, m: int) -> tuple:
    return date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1])


_DATE = re.compile(r"\b(\d{1,2})[./-](\d{1,2})(?:[./-](\d{2,4}))?\b")
_ISO = re.compile(r"\b(20\d{2})-(\d{1,2})-(\d{1,2})\b")
_DAY_MONTH = re.compile(r"\b(\d{1,2})\s*-?\s*([a-zа-яўқғҳ']{3,})")
_YEAR = re.compile(r"\b(20\d{2})\b")
_QUARTER = re.compile(r"\b(?:(\d)|(iv|iii|ii|i))\s*-?\s*(?:chorak|чорак|квартал|kvartal|кв\b)|\bq\s*([1-4])\b")
_QUARTER_WORD = re.compile(r"\b(chorak|чорак|квартал|kvartal|quarter)")
_LAST_N = re.compile(r"(?:oxirgi|so'nggi|охирги|сўнгги|последн\w*|за\s+последн\w*)\s+(\d{1,3})\s*"
                     r"(kun|кун|дн|день|hafta|ҳафта|недел|oy|ой|месяц)")
_ROMAN = {"i": 1, "ii": 2, "iii": 3, "iv": 4}

# mavsum so'zlari (to'liq shakllar: «yozuv», «лет» kabi so'zlar bilan adashmasin)
_SEASONS = (
    (r"\b(kuz|kuzgi|kuzda|куз|кузги|кузда|осен\w*|осень)\b", (9, 11)),
    (r"\b(qish|qishki|qishda|қиш|қишки|қишда|зим\w*)\b", (12, 2)),
    (r"\b(bahor|bahorgi|bahorda|баҳор\w*|бахор\w*|весн\w*)\b", (3, 5)),
    (r"\b(yoz|yozgi|yozda|ёз|ёзги|ёзда|лето|летн\w*|летом)\b", (6, 8)),
)
_W_TODAY = ("bugun", "бугун", "сегодня", "today")
_W_YESTERDAY = ("kecha", "кеча", "вчера", "yesterday")
_W_BEFORE_Y = ("o'tgan kuni", "ўтган куни", "позавчера", "otgan kuni")
_W_THIS = ("shu ", "bu ", "joriy", "шу ", "бу ", "жорий", "этот", "эта ", "это ", "текущ", "this ")
_W_LAST = ("o'tgan", "otgan", "ўтган", "прошл", "last ", "previous")


def _to_date(d: str, m: str, y: Optional[str], today: date) -> Optional[date]:
    try:
        if y:
            yy = int(y) + (2000 if len(y) == 2 else 0)
            return date(yy, int(m), int(d))
        cand = date(today.year, int(m), int(d))
        return cand if cand <= today else date(today.year - 1, int(m), int(d))
    except ValueError:
        return None


def _dates_in(s: str, today: date) -> list:
    out = []
    for m in _ISO.finditer(s):
        try:
            out.append((m.start(), date(int(m[1]), int(m[2]), int(m[3]))))
        except ValueError:
            pass
    taken = [(m.start(), m.end()) for m in _ISO.finditer(s)]
    for m in _DATE.finditer(s):
        if any(a <= m.start() < b for a, b in taken):
            continue
        d = _to_date(m[1], m[2], m[3], today)
        if d:
            out.append((m.start(), d))
    for m in _DAY_MONTH.finditer(s):
        mo = month_in(m[2])
        if mo and 1 <= int(m[1]) <= 31:
            ym = _YEAR.search(s[m.end():m.end() + 12])
            d = _to_date(m[1], str(mo), ym[1] if ym else None, today)
            if d:
                out.append((m.start(), d))
    return [d for _p, d in sorted(out, key=lambda x: x[0])]


def parse_period(text: str, today: date) -> Optional[Period]:
    s = _norm(text)
    if not s:
        return None
    # --- aniq oraliq: ikki sana ---
    days = _dates_in(s, today)
    if len(days) >= 2:
        return _clip(days[0], days[1], today, "range")
    m = _LAST_N.search(s)
    if m:
        n, unit = int(m[1]), m[2]
        span = n * (7 if unit.startswith(("hafta", "ҳафта", "недел")) else 30 if unit.startswith(("oy", "ой", "месяц"))
                    else 1)
        return Period(today - timedelta(days=max(span, 1) - 1), today, "range")
    if len(days) == 1:
        return Period(days[0], days[0], "day")
    # --- kun ---
    if any(w in s for w in _W_BEFORE_Y):
        d = today - timedelta(days=2)
        return Period(d, d, "day")
    if any(re.search(rf"\b{w}", s) for w in _W_YESTERDAY):
        d = today - timedelta(days=1)
        return Period(d, d, "day")
    if any(re.search(rf"\b{w}", s) for w in _W_TODAY):
        return Period(today, today, "day")
    last = any(w in s for w in _W_LAST)
    # --- chorak ---
    m = _QUARTER.search(s)
    if m:
        q = int(m[1] or m[3] or 0) or _ROMAN.get(m[2] or "", 0)
        if 1 <= q <= 4:
            ym = _YEAR.search(s)
            y = int(ym[1]) if ym else (today.year if (q - 1) * 3 + 1 <= today.month else today.year - 1)
            start = date(y, (q - 1) * 3 + 1, 1)
            end = _month_bounds(y, q * 3)[1]
            return _clip(start, end, today, "quarter")
    if _QUARTER_WORD.search(s):                        # «shu chorak» / «o'tgan chorak»
        q, y = (today.month - 1) // 3 + 1, today.year
        if last:
            q, y = (4, y - 1) if q == 1 else (q - 1, y)
        return _clip(date(y, (q - 1) * 3 + 1, 1), _month_bounds(y, q * 3)[1], today, "quarter")
    # --- mavsum ---
    for rx, (m1, m2) in _SEASONS:
        if re.search(rx, s):
            ym = _YEAR.search(s)
            y = int(ym[1]) if ym else today.year
            if m1 > m2:                                 # qish: dekabr -> fevral (keyingi yil)
                if not ym and today.month <= m2:
                    y -= 1                              # yanvar-fevralda «qish» — o'tgan dekabrdan
                start, end = date(y, m1, 1), _month_bounds(y + 1, m2)[1]
            else:
                if not ym and today.month < m1:
                    y -= 1                              # mavsum hali boshlanmagan — o'tgan yilniki
                start, end = date(y, m1, 1), _month_bounds(y, m2)[1]
            if last and not ym:
                start, end = date(start.year - 1, start.month, 1), _month_bounds(end.year - 1, end.month)[1]
            return _clip(start, end, today, "season")
    # --- hafta ---
    if re.search(r"\b(hafta|ҳафта|недел|week)", s):
        monday = today - timedelta(days=today.weekday())
        if last:
            return Period(monday - timedelta(days=7), monday - timedelta(days=1), "week")
        return Period(monday, today, "week")
    # --- oy (nomi bilan) ---
    if month_in(s) or re.search(r"\b\d{1,2}\s*-?\s*(oy|ой|месяц)\b", s):
        ym = find_month(s, today)
        if ym:
            a, b = _month_bounds(*ym)
            return _clip(a, b, today, "month")
    if re.search(r"\b(oy|ой|месяц|month)", s):
        y, mo = today.year, today.month
        if last:
            y, mo = (y - 1, 12) if mo == 1 else (y, mo - 1)
        a, b = _month_bounds(y, mo)
        return _clip(a, b, today, "month")
    # --- yil ---
    ym = _YEAR.search(s)
    if ym or re.search(r"\b(yil|йил|год|year)", s):
        y = int(ym[1]) if ym else (today.year - 1 if last else today.year)
        return _clip(date(y, 1, 1), date(y, 12, 31), today, "year")
    return None


def wants_history(text: str) -> bool:
    """«qachon qancha to'langan», «to'lovlar tarixi», «когда сколько платили» — faqat aniq so'ralganda."""
    s = _norm(text)
    return bool(re.search(r"(qachon|қачон|когда).{0,40}(to'la|тўла|tola|плат|оплат|yopil|ёпил|закры)"
                          r"|(to'lov|тўлов|tolov|оплат|платеж)\w*\s+(tarix|тарих|истори)"
                          r"|(tarix|тарих|истори)\w*\s+(to'lov|тўлов|оплат|платеж)", s))
