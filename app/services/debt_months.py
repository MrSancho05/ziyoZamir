"""📅 Qarz siklini oylar bo'yicha taqsimlash (sof funksiyalar — Sheets / SQLite ga bog'liq emas).

Joriy (yopilmagan) sikl yozuvlari bo'yicha:
* «Noyabr 2026 uchun to'lov» (eski: «Оплата за MM.YYYY») izohli to'lov — avval O'SHA oy xaridlariga (FIFO), ortig'i umumiy hovuzga;
* qolgan to'lovlar — eng eski xariddan boshlab (FIFO).
Natija: har xarid qancha qoplangani, har oyning qolgan qarzi. Ranglar, oy bo'yicha yopish va oylik PDF shu
taqsimotdan foydalanadi."""
from __future__ import annotations

import re
from typing import Dict, Iterable, List, Optional, Tuple

EPS = 0.009

Month = Tuple[int, int]                              # (yil, oy)

# 🌐 Oy nomlari (bosh kelishik): «Noyabr 2026 uchun to'lov» / «Ноябрь 2026 учун тўлов» / «Оплата за ноябрь 2026»
PAY_MONTHS = {
    "uz": ("Yanvar", "Fevral", "Mart", "Aprel", "May", "Iyun", "Iyul", "Avgust", "Sentabr", "Oktabr", "Noyabr",
           "Dekabr"),
    "cyrl": ("Январь", "Февраль", "Март", "Апрель", "Май", "Июнь", "Июль", "Август", "Сентябрь", "Октябрь", "Ноябрь",
             "Декабрь"),
    "ru": ("январь", "февраль", "март", "апрель", "май", "июнь", "июль", "август", "сентябрь", "октябрь", "ноябрь",
           "декабрь"),
}
_PAY_FORMS = {"uz": "{month} {year} uchun to'lov", "cyrl": "{month} {year} учун тўлов", "ru": "Оплата за {month} {year}"}
# Taniladigan barcha shakllar: eski «Оплата за 11.2026» (varaqdagi tarix) + uchala tildagi yangi shakllar
_PAY_RES = (
    (re.compile(r"Оплата\s+за\s+(\d{1,2})\.(\d{4})", re.IGNORECASE), "num"),
    (re.compile(r"Оплата\s+за\s+([а-яё]+)\s+(\d{4})", re.IGNORECASE), "word"),
    (re.compile(r"([A-Za-zʻʼ'’`]+)\s+(\d{4})\s+uchun\s+to['ʻʼ‘’`]?lov", re.IGNORECASE), "word"),
    (re.compile(r"([А-Яа-яЁёЎўҚқҒғҲҳ]+)\s+(\d{4})\s+учун\s+тўлов", re.IGNORECASE), "word"),
)


def pay_note(year: int, month: int, lang: str = "uz") -> str:
    """To'lov izohi faol tilda (standart — o'zbek lotin). Rus tilidagi qattiq «Оплата за MM.YYYY» endi yozilmaydi."""
    lang = lang if lang in _PAY_FORMS else "uz"
    return _PAY_FORMS[lang].format(month=PAY_MONTHS[lang][month - 1], year=year)


def _find_pay(description: str):
    s = str(description or "")
    for rx, mode in _PAY_RES:
        m = rx.search(s)
        if not m:
            continue
        yy = int(m.group(2))
        if mode == "num":
            mm = int(m.group(1))
        else:
            from app.services.month_words import month_in
            mm = month_in(m.group(1)) or 0
        if 1 <= mm <= 12:
            return m, (yy, mm)
    return None, None


def pay_month(description: str) -> Optional[Month]:
    return _find_pay(description)[1]


_PAY_WORD = {"uz": "To'lov", "cyrl": "Тўлов", "ru": "Оплата"}
_PAY_WORDS = {"оплата", "to'lov", "toʻlov", "to‘lov", "тўлов", "payment"}


def localize_pay_desc(description: str, lang: str) -> str:
    """API / Dashboard / PDF: «Оплата за 11.2026» (yoki boshqa tildagi shakl) -> faol tildagi oy nomi bilan;
    yolg'iz «Оплата» / «To'lov» -> faol tildagi so'z."""
    s = str(description or "")
    if s.strip().casefold() in _PAY_WORDS:
        return _PAY_WORD.get(lang, _PAY_WORD["uz"])
    m, ym = _find_pay(s)
    if m is None:
        return s
    return s[:m.start()] + pay_note(ym[0], ym[1], lang) + s[m.end():]


def month_of(iso: str) -> Month:
    return int(str(iso)[:4]), int(str(iso)[5:7])


def allocate(entries: Iterable) -> Dict[int, float]:
    """{xarid id: qoplangan summa}. `entries` — DebtEntry o'xshash (id, day, description, purchase, paid)."""
    items = sorted(entries, key=lambda e: (str(e.day), int(e.id)))
    purchases = [e for e in items if e.purchase > EPS]
    covered: Dict[int, float] = {e.id: 0.0 for e in purchases}

    def apply(amount: float, pool: List) -> float:
        for p in pool:
            if amount <= EPS:
                break
            room = p.purchase - covered[p.id]
            if room > EPS:
                take = min(room, amount)
                covered[p.id] += take
                amount -= take
        return amount

    general = 0.0
    for e in items:                                    # 1) oyga atalgan to'lovlar
        if e.paid > EPS:
            target = pay_month(e.description)
            if target is None:
                general += e.paid
            else:
                general += apply(e.paid, [p for p in purchases if month_of(p.day) == target])
    apply(general, purchases)                          # 2) qolgani — FIFO
    return covered


def month_outstanding(entries: Iterable) -> Dict[Month, float]:
    """{(yil, oy): qolgan qarz} — faqat qarzi bor oylar, xronologik tartibda."""
    entries = list(entries)
    covered = allocate(entries)
    out: Dict[Month, float] = {}
    for e in sorted(entries, key=lambda e: (str(e.day), int(e.id))):
        if e.purchase > EPS:
            rest = e.purchase - covered.get(e.id, 0.0)
            if rest > EPS:
                k = month_of(e.day)
                out[k] = out.get(k, 0.0) + rest
    return {k: round(v, 2) for k, v in sorted(out.items())}


def purchase_status(e, covered: Dict[int, float]) -> str:
    """'paid' | 'partial' | 'open' | 'payment'."""
    if e.purchase <= EPS:
        return "payment"
    c = covered.get(e.id, 0.0)
    if c >= e.purchase - EPS:
        return "paid"
    return "partial" if c > EPS else "open"
