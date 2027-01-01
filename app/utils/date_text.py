"""📅 Erkin matndagi sana / sana oralig'i: «21-dekabr», «21.12.2026», «kecha», «o'tgan juma», «3 kun oldin»,
«28-dekabrdan 31-dekabrgacha», «28–31 dekabr», «28.12.2026 - 02.01.2027». Yil aytilmasa — bugunga eng yaqin yil. Tushunilmasa — None
(hech qachon jimgina bugungi sana olinmaydi)."""
from __future__ import annotations

import re
from datetime import date, timedelta
from typing import List, Optional, Tuple

from app.services.attendance_grid import month_from_text

_REL = {"today": 0, "yesterday": -1, "tomorrow": 1,
        "bugun": 0, "бугун": 0, "сегодня": 0, "kecha": -1, "кеча": -1, "вчера": -1, "ertaga": 1, "эртага": 1,
        "завтра": 1, "indinga": 2, "индинга": 2, "послезавтра": 2}
# «kechagi», «bugungi», «kechadan», «вчерашний»
_REL_STEM = re.compile(r"(bugun|kecha|бугун|кеча)(?:gi|gina|dan|ga|da|гина|ги|дан|га|да)|(вчера|сегодня)шн\w+")
_WEEKDAYS = (("dushanba", "душанба", "понедельник"), ("seshanba", "сешанба", "вторник"),
             ("chorshanba", "чоршанба", "сред"), ("payshanba", "пайшанба", "четверг"), ("juma", "жума", "пятниц"),
             ("shanba", "шанба", "суббот"), ("yakshanba", "якшанба", "воскресень"))
_LAST = r"(?:o'?tgan|ўтган|утган|прошл\w+)"
_WEEK = r"(?:\s+(?:hafta|ҳафта|хафта|недел)\w*)?"
_WD = r"(dushanba|seshanba|chorshanba|payshanba|juma|shanba|yakshanba|душанба|сешанба|чоршанба|пайшанба|жума|шанба|" \
      r"якшанба|понедельник|вторник|сред|четверг|пятниц|суббот|воскресень)[a-zа-яёўқғҳ]*(?:\s+(?:kun|кун)\w*)?"
_LAST_WD = re.compile(rf"(?:\b(?:в|во)\s+)?\b{_LAST}{_WEEK}\s+{_WD}")
_BEFORE = re.compile(r"\bпозавчера\w*|\b(?:kechadan|кечадан)\s+(?:oldingi|avvalgi|олдинги|аввалги)\s+(?:kun|кун)\w*|"
                     rf"\b(?:avvalgi|аввалги|{_LAST})\s+(?:kun|кун)(?:i|и)?\b")
_AGO = re.compile(r"\b(\d{1,3})\s*(?:kun|кун|дн\w+|день)\s+(?:oldin|avval|burun|muqaddam|олдин|аввал|бурун|назад)\w*")
# «dekabrning 20-sida», «dekabr oyining 20 sanasida»
_MONTH_FIRST = re.compile(r"\b([a-zа-яё]{3,9})(?:ning|нинг)?\s+(?:oyi(?:ning)?\s+|ойи(?:нинг)?\s+)?(\d{1,2})\s*[-–]?\s*"
                          r"(?:si|sida|siga|sanasi\w*|chi\w*|си|сида|сига|санаси\w*|числ\w*)\b")
_APOS = str.maketrans({"‘": "'", "’": "'", "`": "'", "ʻ": "'", "ʼ": "'"})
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


def _phrases(text: str, today: date) -> str:
    """«o'tgan juma», «3 kun oldin», «позавчера», «dekabrning 20-sida» -> ISO sana (keyin oddiy tahlil)."""
    def weekday(m) -> str:
        i = next(k for k, names in enumerate(_WEEKDAYS) if any(m.group(1) == n for n in names))
        if re.search(r"hafta|ҳафта|хафта|недел", m.group(0)):          # «o'tgan hafta juma» — o'tgan haftaniki
            d = today - timedelta(days=today.weekday() + 7 - i)
        else:                                                          # «o'tgan juma» — bugundan oldingi eng yaqini
            d = today - timedelta(days=(today.weekday() - i) % 7 or 7)
        return f" {d.isoformat()} "

    def month_first(m) -> str:
        month = month_from_text(m.group(1))
        return f" {m.group(2)} {m.group(1)} " if month else m.group(0)
    s = _LAST_WD.sub(weekday, text)
    s = _BEFORE.sub(f" {(today - timedelta(days=2)).isoformat()} ", s)
    s = _AGO.sub(lambda m: f" {(today - timedelta(days=int(m.group(1)))).isoformat()} ", s)
    s = _REL_STEM.sub(lambda m: m.group(1) or m.group(2), s)
    return _MONTH_FIRST.sub(month_first, s)


def _norm(text: str, today: date) -> str:
    return _phrases(" ".join(str(text or "").translate(_APOS).strip().lower().split()), today)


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
    s = _norm(text, today)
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


# ---------------- 📅 dam olish oralig'i: «gacha» / «dan ish» — o'sha kun ISH kuni ----------------
_UNTIL = re.compile(r"(?:gacha|гача)$|^\s*-?\s*(?:gacha|гача)\b")
_BEFORE_UNTIL = re.compile(r"\bдо\s+$")
_INCLUSIVE = re.compile(r"\b(?:shu\s+(?:kun\w*\s+)?jumladan|шу\s+(?:кун\w*\s+)?жумладан|ham|ҳам|qo'shib|қўшиб)\b|"
                        r"включительно")
_RESUME_AFTER = re.compile(r"^\s*(?:-?\s*(?:dan|дан|da|да)\b)?\s*(?:boshlab\s+|бошлаб\s+)?(?:ishga|ишга|ishlay|ишлай|"
                           r"(?:ish|иш)\b)(?!\s*(?:kuni\s+emas|куни\s+эмас|bo'lma|бўлма|yo'q|йўқ|emas|эмас))")
_RESUME_BEFORE = re.compile(r"(?:ishga\s+(?:chiq\w*|qayt\w*)|ишга\s+(?:чиқ\w*|қайт\w*)|на\s+работу|выходим)"
                            r"(?:\s+(?:kuni|sanasi|куни|санаси))?\s*[:—–-]?\s*$")


def parse_holiday_range(text: str, today: date) -> Optional[Tuple[date, date]]:
    """Dam olish kunlari: (birinchi dam kuni, OXIRGI dam kuni). «31-dekabrdan 4-yanvargacha» va «4-yanvardan ish» —
    4-yanvar ish kuni (oxirgi dam 3-yanvar); «3-yanvargacha (shu jumladan)», «28–31 dekabr», «по 3 января» —
    oxirgi sana ham dam. Bitta sana «...gacha» bilan bo'lsa, bugundan boshlanadi."""
    r = parse_range(text, today)
    if r is None:
        return None
    s = _norm(text, today)
    found = [m for m in _ONE.finditer(s) if _dates(m.group(0), today)]
    if not found:
        return r
    last = found[-1]
    head, tail = s[:last.start()], s[last.end():]
    resume = _RESUME_AFTER.match(tail) or _RESUME_BEFORE.search(head)
    until = (_UNTIL.search(last.group(0)) or _UNTIL.match(tail) or _BEFORE_UNTIL.search(head)) \
        and not _INCLUSIVE.search(s)
    start, end = r
    if not (resume or until):
        return r
    if start == end and len(found) == 1:
        start = today
    end -= timedelta(days=1)
    return (start, end) if start <= end else None


def parse_day(text: str, today: date, entry: bool = False) -> Optional[date]:
    """entry=True — yozuv sanasi: yilsiz «5-may» dekabrda aytilsa — kelasi emas, O'TGAN may (bo'lib o'tgan ish)."""
    r = parse_range(text, today)
    if not r or r[0] != r[1]:
        return None
    return _entry_day(r[0], _dates(_norm(text, today), today)[0][1], today) if entry else r[0]


def _entry_day(d: date, explicit_year: bool, today: date) -> date:
    return _shift_year(d, -1) if not explicit_year and d > today + timedelta(days=45) else d


_UNIT_AFTER = re.compile(r"\s*(?:mln|ming|млн|минг|тыс|million|миллион|uzs|so'm|сум|сўм|kg|кг|m\b|м\b|metr|метр|"
                         r"dona|дона|ta\b|та\b|шт|litr|литр|l\b|л\b|%)")


_MONTH_WORD = re.compile(r"(?:yanvar|fevral|mart|aprel|may|iyun|iyul|avgust|sent(?:ya|a)br|okt(?:ya|a)br|noyabr|dekabr|январ|феврал|"
                         r"март|апрел|ма|июн|июл|август|сент[яа]бр|окт[яа]бр|ноябр|декабр)"
                         r"(?:ga|da|dan|ning|gi|ni|dagi|га|да|дан|нинг|ги|ни|даги|ь|я|й|е|а|ю)*")


def _token_ok(m, tail: str) -> bool:
    """Shubhali son / so'z sana deb olinmasin: «2.5 mln», «10.12 kg», «10 martaba», «5 mayka»."""
    if m["d"] and not m["y"]:
        return len(m["m"]) == 2 and not _UNIT_AFTER.match(tail)
    return not m["d2"] or _MONTH_WORD.fullmatch(m["w"]) is not None


def mentioned_day(text: str, today: date) -> Optional[date]:
    """Erkin gapda AYNAN BITTA aniq sana aytilgan bo'lsa — o'sha sana («Petlya 10 dona 20-dekabrda keldi»).
    Sana yo'q, bir nechta har xil sana yoki shubhali son («2.5 mln», «10.12 kg») — None.
    «15-dekabrdagi qarz» kabi aniqlovchilar amalning sanasi emas — hisobga olinmaydi."""
    s = _norm(text, today)
    found = set()
    for m in _ONE.finditer(s):
        if not _token_ok(m, s[m.end():]):
            continue
        if m["d2"] and re.search(r"(?:dagi|даги)$", m.group(0)):
            continue
        hits = _dates(m.group(0), today)
        if m["d2"] and not hits and month_from_text(m["w"]):
            return None                                      # 32-dekabr — aniqlashtirilsin
        found.update(_entry_day(d, y, today) for d, y in hits)
    return found.pop() if len(found) == 1 else None


def strip_day(text: str, today: date) -> str:
    """Matndan sana iborasi olib tashlanadi («Petlya 10 20-dekabrda keldi» -> «petlya 10 keldi»)."""
    s = _norm(text, today)
    if mentioned_day(text, today) is None:
        return s
    keep = []
    last = 0
    for m in _ONE.finditer(s):
        if not _token_ok(m, s[m.end():]) or not _dates(m.group(0), today):
            continue
        keep.append(s[last:m.start()])
        last = m.end()
    keep.append(s[last:])
    out = re.sub(r"\s+(?:kuni|sanasi\w*|sanada|куни|санаси\w*|числа|-?(?:da|ga|dan|да|га|дан))\b", " ", " ".join(keep))
    return " ".join(out.split())


def _shift_year(d: date, delta: int) -> date:
    try:
        return d.replace(year=d.year + delta)
    except ValueError:
        return d.replace(year=d.year + delta, day=28)
