"""📅 Erkin matndagi sana / sana oralig'i: «21-dekabr», «21.12.2026», «kecha», «28-dekabrdan 31-dekabrgacha»,
«28–31 dekabr», «28.12.2026 - 02.01.2027». Yil aytilmasa — bugunga eng yaqin yil. Tushunilmasa — None
(hech qachon jimgina bugungi sana olinmaydi)."""
from __future__ import annotations

import re
from datetime import date, timedelta
from typing import List, Optional, Tuple

from app.services.attendance_grid import month_from_text

_REL = {"bugun": 0, "бугун": 0, "сегодня": 0, "kecha": -1, "кеча": -1, "вчера": -1, "ertaga": 1, "эртага": 1,
        "завтра": 1, "indinga": 2, "индинга": 2, "послезавтра": 2}
_MONTH = r"(?P<{0}>[a-zа-яёўқғҳ]{{3,20}})"
_SEP = r"\s*(?:dan|дан|с)?\s*(?:[-–—]|dan|дан|по|до)\s*"
# «28-31 dekabr», «28 dan 31 dekabrgacha», «28–31.12.2026»
_DAY_DAY = re.compile(r"(?<![\d.])(\d{1,2})" + _SEP + r"(\d{1,2})(?=\s*-?\s*[a-zа-яё]{3}|[./]\d)")
_ONE = re.compile(
    r"(?P<iso>\d{4}-\d{1,2}-\d{1,2})"
    r"|(?<!\d)(?P<d>\d{1,2})[./](?P<m>\d{1,2})(?:[./](?P<y>\d{4}|\d{2}))?(?!\d)"
    r"|(?<!\d)(?P<d2>\d{1,2})\s*[-–]?\s*(?:chi\s*|чи\s*|го\s*)?" + _MONTH.format("w") + r"(?:\s*,?\s*(?P<y2>20\d{2}))?"
    r"|(?P<rel>[a-zа-яёғқўҳ]+)")


def _year_near(day: int, month: int, today: date) -> Optional[date]:
    best = None
    for y in (today.year - 1, today.year, today.year + 1):
        try:
            d = date(y, month, day)
        except ValueError:
            continue
        if best is None or abs((d - today).days) < abs((best - today).days):
            best = d
    return best


def _dates(text: str, today: date) -> List[Tuple[date, bool]]:
    """[(sana, yil aniq aytilganmi)]"""
    out: List[Tuple[date, bool]] = []
    for m in _ONE.finditer(text):
        try:
            if m["iso"]:
                out.append((date.fromisoformat("-".join(f"{int(x):02d}" for x in m["iso"].split("-"))), True))
            elif m["d"]:
                y = m["y"]
                d = (date(int(y) + (2000 if len(y) == 2 else 0), int(m["m"]), int(m["d"])) if y
                     else _year_near(int(m["d"]), int(m["m"]), today))
                if d is None:
                    return []
                out.append((d, bool(y)))
            elif m["d2"]:
                month = month_from_text(m["w"])
                if month is None:
                    continue
                d = date(int(m["y2"]), month, int(m["d2"])) if m["y2"] else _year_near(int(m["d2"]), month, today)
                if d is None:
                    return []
                out.append((d, bool(m["y2"])))
            elif m["rel"] in _REL:
                out.append((today + timedelta(days=_REL[m["rel"]]), True))
        except ValueError:
            return []                                        # 32-dekabr, 31.02 — noto'g'ri sana
    return out


def parse_range(text: str, today: date) -> Optional[Tuple[date, date]]:
    """Bitta sana -> (d, d); oraliq -> (boshi, oxiri). Tushunilmasa / teskari oraliq — None."""
    s = " ".join(str(text or "").strip().lower().split())
    m = _DAY_DAY.search(s)
    if m and not re.search(r"\d{4}-\d", s):
        tail = s[m.start(2):]
        last = _dates(tail, today)
        if len(last) == 1:
            end, a = last[0][0], int(m.group(1))
            try:
                start = end.replace(day=a)
            except ValueError:
                return None
            return (start, end) if start <= end else None
    found = _dates(s, today)
    if len(found) == 1:
        return found[0][0], found[0][0]
    if len(found) != 2:
        return None
    (start, sy), (end, ey) = found
    if end < start and not ey:                               # «30-dekabrdan 2-yanvargacha»
        end = _shift_year(end, 1)
    elif end < start and not sy:
        start = _shift_year(start, -1)
    return (start, end) if start <= end else None


def parse_day(text: str, today: date) -> Optional[date]:
    r = parse_range(text, today)
    return r[0] if r and r[0] == r[1] else None


def _shift_year(d: date, delta: int) -> date:
    try:
        return d.replace(year=d.year + delta)
    except ValueError:
        return d.replace(year=d.year + delta, day=28)
