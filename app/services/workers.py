"""👷 Ishchilar ro'yxati (yo'qlama jadvali): qo'shish / o'chirish — FAQAT joriy oy blokida.

Joriy oy Asia/Tashkent sanasidan aniqlanadi (hech qachon «Декабрь» qattiq yozilmaydi). Yangi qator joriy oy
blokidagi oxirgi ishchidan keyin qo'yiladi (insertDimension — pastdagi bloklar/jami qatorlari surilib, o'zgarmaydi);
format (chegaralar, tekislash, shanba/yakshanba ranglari) oxirgi ishchi qatoridan ko'chiriladi, formulalar
(«Oy uchun berilishi kerak bo'lgan maosh») qator raqami siljitilgan holda yoziladi, kunlar 1..31 bo'sh qoladi.
O'chirish — faqat shu oy blokidagi bitta qator; eski oylar tarixi saqlanadi. Keyingi oylar bloki oxirgi blokdan
nusxa olinadi (`AttendanceService._append_month_block`), shuning uchun yangi ro'yxat avtomatik meros bo'ladi.
Google Sheets ga bog'liq qismi: `AttendanceService` (attendance.py)."""
from __future__ import annotations

import difflib
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from typing import Dict, Iterable, List, Optional, Sequence

from app.services.search import normalize
from app.utils.formatting import format_uzs

SUMMARY_WORDS = ("итого", "жами", "jami", "всего", "total", "umumiy", "умумий")


class WorkerError(Exception):
    """Ishchilar ro'yxati xatosi (kod — matn kaliti)."""

    def __init__(self, code: str, name: str = "") -> None:
        super().__init__(code)
        self.code = code
        self.name = name


@dataclass(frozen=True, slots=True)
class Roster:
    year: int
    month: int
    names: List[str]
    salaries: List[Optional[int]] = field(default_factory=list)
    rows: List[int] = field(default_factory=list)            # jadval qatori (1 dan) — ishchining yagona kaliti

    def index(self, row: int) -> Optional[int]:
        return self.rows.index(row) if row in self.rows else None

    def label(self, t: Dict[str, str], i: int) -> str:
        """«Санжар · 2,000,000 uzs (35-qator)» — tugmalar va aniqlashtirish uchun."""
        s = self.salaries[i]
        return t["wk_row_label"].format(name=self.names[i], salary=format_uzs(s) if s is not None else "—",
                                        row=self.rows[i])

    @property
    def default_salary(self) -> Optional[int]:
        return suggest_salary(self.salaries)


@dataclass(frozen=True, slots=True)
class AddResult:
    name: str
    row: int
    salary: int
    year: int
    month: int


@dataclass(frozen=True, slots=True)
class RemoveResult:
    name: str
    row: int
    year: int
    month: int


@dataclass(frozen=True, slots=True)
class SalaryResult:
    name: str
    row: int
    old: Optional[int]
    new: int
    payable: Optional[int]       # «Oy uchun berilishi kerak bo'lgan maosh» (yangilangan)
    year: int
    month: int


@dataclass(frozen=True, slots=True)
class MarkResult:
    name: str
    row: int
    mark: Optional[str]          # jadvalga yozilgan belgi (shanba «kelmadi» — bo'sh katak)
    old: Optional[str]
    salary: Optional[int]
    payable: Optional[int]


@dataclass(frozen=True, slots=True)
class DayMark:
    name: str
    row: int
    mark: Optional[str]
    dup: bool = False


@dataclass(frozen=True, slots=True)
class HolidayResult:
    days: List[date]             # rasmiy dam kunlari (yakshanbasiz)
    cleared: int                 # tozalangan +/-/S belgilar
    pending: List[tuple]         # jadvalda hali bloki yo'q (yil, oy) lar — blok ochilganda qizil bo'ladi


def clean_worker_name(raw: str) -> str:
    s = re.sub(r"\s+", " ", str(raw or "")).strip()
    s = re.sub(r"[<>\"\\]", "", s)
    return s[:60]


def is_summary_name(name: str) -> bool:
    """«Жами», «Итого:», «Jami maosh» — jami qatori; «Жамила», «Jamiyat» — ishchi ismi (so'z to'liq mos kelishi kerak)."""
    words = re.findall(r"[^\W\d_]+", str(name or "").lower())
    return bool(words) and words[0] in SUMMARY_WORDS


def worker_key(name: str) -> str:
    """Yozuvdan qat'i nazar solishtirish kaliti: «Behruz» == «Бехруз», «Sanjar» == «Санжар»."""
    return normalize(name).replace(" ", "")


def similar_workers(name: str, names: Iterable[str], threshold: float = 0.84) -> List[str]:
    """Jadvaldagi o'xshash ismlar (eng o'xshashi birinchi): katta-kichik harf, bo'sh joy, kirill/lotin farqi
    hisobga olinmaydi; bir harf xatosi va bir xil ism (birinchi so'z) ham o'xshash hisoblanadi."""
    q = normalize(name)
    qc = q.replace(" ", "")
    if not qc:
        return []
    scored = []
    for n in names:
        k = normalize(n)
        kc = k.replace(" ", "")
        if not kc:
            continue
        if kc == qc:
            score = 1.0
        else:
            score = difflib.SequenceMatcher(None, qc, kc).ratio()
            qf, kf = q.split()[0], k.split()[0]
            if len(qf) >= 3 and qf == kf:
                score = max(score, 0.9)
        if score >= threshold:
            scored.append((score, n))
    scored.sort(key=lambda x: -x[0])
    return [n for _s, n in scored]


_SUFFIXES = ("ningdan", "ning", "dan", "ga", "ni", "нинг", "дан", "га", "ни", "у", "а")


def find_workers(query: str, names: Sequence[str]) -> List[int]:
    """So'ralgan ismga mos BARCHA ishchilar (ro'yxatdagi indekslar). 2 va undan ko'p bo'lsa foydalanuvchi tanlaydi —
    bot hech qachon o'zi bittasini tanlab qo'ymaydi. «Sanjar» — «Санжар» ham, «Sanjar aka» ham; «Sanjar aka» — faqat u."""
    q = normalize(query)
    if not q.replace(" ", ""):
        return []
    keys = [normalize(n) for n in names]

    def match(text: str) -> List[int]:
        c = text.replace(" ", "")
        exact = [i for i, k in enumerate(keys) if k.replace(" ", "") == c]
        if " " in text and exact:
            return exact
        part = [i for i, k in enumerate(keys) if text in k.split(" ")] if " " not in text else []
        return sorted(set(exact) | set(part))
    hits = match(q)
    if not hits:                                    # «Behruzning» -> «Behruz»
        for suf in _SUFFIXES:
            sfx = normalize(suf)
            if sfx and q.endswith(sfx) and len(q) - len(sfx) >= 3:
                hits = match(q[:-len(sfx)].strip())
                if hits:
                    break
    if not hits:
        near = set(similar_workers(query, names, threshold=0.8))
        hits = [i for i, n in enumerate(names) if n in near]
    return hits


def suggest_salary(salaries: Sequence[Optional[int]]) -> Optional[int]:
    """Eng ko'p uchraydigan oylik (teng bo'lsa — kattasi). Masalan 2,000,000."""
    vals = [int(s) for s in salaries if s]
    if not vals:
        return None
    counts = Counter(vals)
    return max(counts, key=lambda v: (counts[v], v))


# A1 manzil: ixtiyoriy varaq nomi, $ belgilar; funksiya nomlari (LOG10( ) va boshqa so'zlar qo'shilmaydi
_REF = re.compile(r"(?<![A-Za-z0-9_.$])(\$?)([A-Z]{1,3})(\$?)(\d+)(?![A-Za-z0-9_(])")


def shift_formula(formula: str, delta: int) -> str:
    """Formulani `delta` qatorga ko'chirilgandagi ko'rinishi (Google Sheets nusxa-qo'yish qoidasi):
    nisbiy qator raqamlari siljiydi, `$5` kabi mutlaq qatorlar va qo'shtirnoq ichidagi matn o'zgarmaydi."""
    if not isinstance(formula, str) or not formula.startswith("="):
        return formula
    parts = formula.split('"')
    for i in range(0, len(parts), 2):               # juft bo'laklar — qo'shtirnoqdan tashqarida
        parts[i] = _REF.sub(lambda m: m.group(0) if m.group(3) else
                            f"{m.group(1)}{m.group(2)}{int(m.group(4)) + delta}", parts[i])
    return '"'.join(parts)


_RANGE = re.compile(r"(?<![A-Za-z0-9_.])(\$?[A-Z]{1,3})(\$?)(\d+):(\$?[A-Z]{1,3})(\$?)(\d+)(?![A-Za-z0-9_(])")


def extend_range_end(formula: str, first_row: int, old_end: int, new_end: int) -> str:
    """`SUM(AH10:AH12)` -> `SUM(AH10:AH13)`: ishchilar oralig'i (boshi <= birinchi ishchi, oxiri = oxirgi ishchi)
    yangi qatorgacha kengaytiriladi; boshqa havolalar va qo'shtirnoq ichidagi matn o'zgarmaydi."""
    if not isinstance(formula, str) or not formula.startswith("="):
        return formula
    parts = formula.split('"')
    for i in range(0, len(parts), 2):
        parts[i] = _RANGE.sub(
            lambda m: (f"{m.group(1)}{m.group(2)}{m.group(3)}:{m.group(4)}{m.group(5)}{new_end}"
                       if int(m.group(3)) <= first_row and int(m.group(6)) == old_end else m.group(0)), parts[i])
    return '"'.join(parts)
