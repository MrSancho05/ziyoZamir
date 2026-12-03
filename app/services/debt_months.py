"""📅 Qarz siklini oylar bo'yicha taqsimlash (sof funksiyalar — Sheets / SQLite ga bog'liq emas).

Joriy (yopilmagan) sikl yozuvlari bo'yicha:
* «Оплата за MM.YYYY» izohli to'lov — avval O'SHA oy xaridlariga (FIFO), ortig'i umumiy hovuzga;
* qolgan to'lovlar — eng eski xariddan boshlab (FIFO).
Natija: har xarid qancha qoplangani, har oyning qolgan qarzi. Ranglar, oy bo'yicha yopish va oylik PDF shu
taqsimotdan foydalanadi."""
from __future__ import annotations

import re
from typing import Dict, Iterable, List, Optional, Tuple

PAY_FOR = "Оплата за {mm:02d}.{yyyy}"
_PAY_FOR_RE = re.compile(r"Оплата\s+за\s+(\d{1,2})\.(\d{4})", re.IGNORECASE)
EPS = 0.009

Month = Tuple[int, int]                              # (yil, oy)


def pay_note(year: int, month: int) -> str:
    return PAY_FOR.format(mm=month, yyyy=year)


def pay_month(description: str) -> Optional[Month]:
    m = _PAY_FOR_RE.search(str(description or ""))
    if not m:
        return None
    mm, yy = int(m.group(1)), int(m.group(2))
    return (yy, mm) if 1 <= mm <= 12 else None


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
