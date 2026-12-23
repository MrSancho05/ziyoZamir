"""🔗 Kaskadli o'chirish: bitta yozuv o'chirilsa — unga bog'langan BARCHA varaqlar va SQLite bir vaqtda.

* 🥗 Oziq-ovqat (tx_id) — «Магазин» kun summasi + katak izohi, «Долги магазинам» («Озиқ-овқат» qatori),
  «Баланс магазинов» (SUMIFS) va SQLite `food_tx` — `FoodLedger.delete`.
* 🏪 Do'kon qarzi yozuvi — tx_id oziq-ovqat xaridiga bog'langan bo'lsa FoodLedger orqali («Магазин» ham
  kamayadi, aks holda fon sinxroni qarzni qayta tiklab qo'yardi); aks holda «Долги» + «Баланс» + SQLite.
* 📥 «Приход» (qarzga kirim) — «Долги магазинам» dagi xarid qatori shu tovar summasiga kamayadi yoki butunlay
  o'chadi. Topish: tavsifdagi «tovar miqdor birlik × narx» bo'lagi, bo'lmasa — sana + do'kon + summa.
* 🧾 «Прочие расходы» (oziq-ovqat) — `OtherExpensesService.delete` ichidagi food_mirror (mavjud).
* 📤 «Расход» — pul varaqlariga bog'lanmagan; faqat qoldiq formulalari va keshlar.

Har amaldan keyin `cache_bus.invalidate_all()` — Dashboard, hisobotlar va AI darhol yangi raqamlarni ko'radi."""
from __future__ import annotations

import logging
from datetime import date
from typing import Any, Optional

from app.services import cache_bus

logger = logging.getLogger(__name__)
EPS = 0.5


def _n(x: Any) -> str:
    """Kirim qarz tavsifidagi son ko'rinishi (handlers/warehouse._n bilan bir xil): 12500 -> '12 500'."""
    from app.utils.formatting import format_qty
    return format_qty(x or 0, " ", 2)


def inflow_piece(name: str, qty: float, unit: str, price: float) -> str:
    """Qarzga kirim tavsifidagi bitta tovar bo'lagi: «Петля 10 шт × 12 500»."""
    return f"{name} {_n(qty)} {unit} × {_n(price)}"


def _drop_piece(description: str, piece: str) -> str:
    parts = [x.strip() for x in str(description or "").split(",")]
    if piece in parts:
        parts.remove(piece)
    return ", ".join(x for x in parts if x) or "—"


async def delete_debt_entry(debts, ledger, entry_id: int):
    """🗑 «Долги магазинам» yozuvi. Oziq-ovqat xaridiga (tx_id) bog'langan bo'lsa — FoodLedger orqali uchala
    varaq + SQLite; aks holda oddiy qarz yozuvi. Qaytaradi: o'chirilgan DebtEntry."""
    e = await debts.entry(entry_id)
    if e is None:
        raise LookupError(entry_id)
    try:
        if ledger is not None and hasattr(ledger, "tx"):
            tx = (await debts.tx_ids([e.id])).get(e.id)
            if tx and await ledger.tx(tx) is not None:
                await ledger.delete(tx, notify=False)
                return e
        await debts.delete_entry(e.id)
        return e
    finally:
        cache_bus.invalidate_all()


async def reverse_inflow_debt(debts, day: Optional[date], store: str, name: str, qty: float, unit: str,
                              price: Optional[float]) -> Optional[int]:
    """📥 Qarzga yozilgan kirim o'chirildi — do'kon qarzidan shu tovar summasi olib tashlanadi.
    Qaytaradi: o'zgargan / o'chgan qarz yozuvi id (topilmasa yoki qaytarib bo'lmasa — None)."""
    if debts is None or day is None or not store or not price or not qty:
        return None
    amount = round(float(qty) * float(price), 2)
    from app.services.warehouse import party_debt_id, party_is_cash, party_store
    if party_is_cash(store):                                       # 💵 naqd kirim — qarzga yozilmagan
        return None
    debt_id, store = party_debt_id(store), party_store(store)      # «Mobaks · Долг #75» — aynan shu qarz yozuvi
    try:
        entries = [e for e in await debts.entries(store, day=day, kind="purchase", limit=500)
                   if not e.closed_on]
    except Exception:
        logger.exception("Kaskad: «%s» qarz yozuvlarini o'qib bo'lmadi", store)
        return None
    piece = inflow_piece(name, qty, unit, price)
    hit = next((e for e in entries if e.id == debt_id), None) if debt_id is not None else None
    if hit is not None and hit.purchase < amount - EPS:
        amount = hit.purchase                           # yaxlitlash / tahrirlangan summa
    if hit is None:
        hit = next((e for e in entries if piece in e.description and e.purchase >= amount - EPS), None)
    if hit is None:                                     # zaxira: sana + do'kon + summa
        hit = next((e for e in entries if abs(e.purchase - amount) <= EPS), None)
    if hit is None:
        return None
    try:
        bal = await debts.balance(hit.store)
        if bal.debt - amount < -0.01:                   # allaqachon to'langan — balans manfiy bo'lmasin
            logger.info("Kaskad: «%s» qarzi %s dan kam — kirim qarzi qaytarilmadi", hit.store, amount)
            return None
        left = round(hit.purchase - amount, 2)
        if left <= EPS:
            await debts.delete_entry(hit.id)
        else:
            await debts.edit_entry(hit.id, amount=left, description=_drop_piece(hit.description, piece))
    except Exception as exc:
        from app.services.supplier_debts import DebtSyncError
        if isinstance(exc, DebtSyncError):              # 🔴 jim emas: chaqiruvchi foydalanuvchiga aytadi
            raise
        logger.exception("Kaskad: kirim qarzini qaytarib bo'lmadi (#%s)", hit.id)
        return None
    finally:
        cache_bus.invalidate_all()
    return hit.id
