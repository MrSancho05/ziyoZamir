"""📥 «Приход» (kirim) -> «Долги магазинам» (teskari sinxron) va 💵 naqd istisnosi.

Kuzatiladigan do'kondan (qarz daftarida bor: Mobaks, Рустам докон ...) kirim yozilsa — «qarzga» deyilmasa ham, xarid
qarzga ham yoziladi: avval qarz yozuvi (o'zgarmas raqami bilan), so'ng «Приход» qatori «Mobaks · Долг #75» izohi
bilan. Ikkalasi bitta amal: «Приход» ga yozib bo'lmasa — yangi qarz yozuvi qaytarib olinadi.

🔁 Idempotent: `tx_id` (bir karta — bir yozuv) va `debt_inflows`. Shu kuni shu tovar uchun qarz oldin alohida yozilib,
«Приход» ga tushmagan bo'lsa — yangi qarz ochilmaydi, kirim o'sha yozuvga bog'lanadi.
💵 cash=True — faqat «Приход» («Mobaks · Naqd»). `mark_cash` — keyin aniqlansa: «Приход» qoladi, qarz o'chadi."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from typing import Any, Dict, List, Optional, Sequence

from app.services import cache_bus
from app.services import credit_inflow as CI
from app.services.cascade import delete_debt_entry, inflow_piece
from app.services.warehouse import (DEBT_TAG, InflowItem, is_no_store, paid_party, party_debt_id,
                                    party_store)

logger = logging.getLogger(__name__)


@dataclass
class Linked:
    entry_id: int
    store: str
    description: str
    amount: float
    debt: float                          # do'konning yangi umumiy qarzi
    created: bool = True                 # False — oldin yozilgan qarzga bog'landi


@dataclass
class Arrival:
    rows: List[int] = field(default_factory=list)
    debts: List[Linked] = field(default_factory=list)
    unpriced: List[str] = field(default_factory=list)       # narxsiz: qarzga yozilmadi
    items: List[InflowItem] = field(default_factory=list)


async def tracked_store(debts, name: Any) -> str:
    """Qarz daftaridagi do'kon bo'lsa — kanonik nomi («Mobaks» -> «Мобах»), aks holda ''."""
    name = party_store(name)
    if debts is None or not name or is_no_store(name):
        return ""
    from app.services.resolve import is_food
    from app.services.store_resolver import store_key
    if is_food(name):
        return ""
    matcher = getattr(debts, "match_store", None)
    if matcher is not None:
        m = await matcher(name)
        return m.canonical if m is not None and m.is_known else ""
    if not hasattr(debts, "stores"):
        return ""
    return next((s for s in await debts.stores() if store_key(s) == store_key(name)), "")


async def same_day_debt(debts, day: date, store: str, amount: float) -> Optional[Any]:
    """Shu kuni shu do'konga aynan shu summada yozilgan qarz (takror kiritish ogohlantirishi uchun)."""
    try:
        return next((e for e in await debts.entries(store, day=day, kind="purchase", limit=200)
                     if abs(e.purchase - amount) <= 0.5), None)
    except Exception:
        logger.warning("Shu kungi qarz yozuvlarini o'qib bo'lmadi", exc_info=True)
        return None


async def _unlinked(debts, warehouse, day: date, store: str, items: Sequence[InflowItem], amount: float):
    """Oldin alohida yozilgan, lekin «Приход» ga tushmagan aynan shu xarid (bo'lsa — yangi qarz ochilmaydi)."""
    db = getattr(debts, "_db", None)
    if db is None or not hasattr(debts, "entries"):
        return None
    try:
        rows = [e for e in await debts.entries(store, day=day, kind="purchase", limit=200)
                if abs(e.purchase - amount) <= 0.5 and not e.closed_on]
        if not rows:
            return None
        await db.execute(CI.SCHEMA)
        catalog = await warehouse.catalog()
        want = {i.name for i in items}
        for e in rows:
            if await db.fetchone("SELECT 1 FROM debt_inflows WHERE debt_id = ?", (e.id,)) is not None:
                continue
            found = {p.name for p in (CI.match(ln.query, catalog) for ln in CI.parse_lines(e.description, store)) if p}
            if want <= found:
                return e
    except Exception:
        logger.exception("Oldingi qarz yozuvini qidirib bo'lmadi")
    return None


async def _open_debt(debts, warehouse, day: date, store: str, items: Sequence[InflowItem], who: str, tx: str,
                     party: str = "") -> Linked:
    amount = round(sum(i.qty * i.price for i in items), 2)
    desc = ", ".join(inflow_piece(i.name, i.qty, i.unit, i.price) for i in items)[:400]
    entry = await debts.entry_by_tx(tx)                       # shu amal allaqachon yozilgan (qayta urinish)
    created = False
    if entry is None:
        entry = await _unlinked(debts, warehouse, day, store, items, amount)
    extra = {"party": party} if party else {}                 # 👤 «Кому долг»
    if entry is None:
        bal = await debts.purchase(day, store, desc, amount, who, tx_id=tx, **extra)
        entry, created = await debts.entry_by_tx(tx), True
    else:
        if party and hasattr(debts, "set_party"):
            await debts.set_party(entry.id, party)
        bal = await debts.balance(entry.store)
    return Linked(entry.id, bal.store, entry.description, amount, bal.debt, created)


async def save(debts, warehouse, items: Sequence[InflowItem], day: date, who: str, key: str, cash: bool = False,
               force_credit: bool = False, method: str = "", payer: str = "", party: str = "") -> Arrival:
    """«Приход» + (kuzatiladigan do'kon va naqd emas bo'lsa) bog'langan qarz yozuvlari.
    key — amalning barqaror kaliti; force_credit — foydalanuvchi «💳 Qarzga olindi» ni o'zi bosgan (yangi do'kon ham).
    method / payer — «✅ To'langan»: karta yoki naqd, pulni kim bergani; party — «💳 Qarzga»: qarz kimning nomiga."""
    out = Arrival()
    groups: Dict[str, List[int]] = {}
    items = list(items)
    for i, it in enumerate(items):
        store = await tracked_store(debts, it.supplier)
        if cash:
            if store or method or payer:
                items[i] = replace(it, supplier=paid_party(store or it.supplier, method or "naqd", payer))
        elif debts is not None and (store or (force_credit and it.supplier and not is_no_store(it.supplier))):
            if it.price:
                groups.setdefault(store or it.supplier, []).append(i)
            else:
                out.unpriced.append(it.name)
    claimed: List[int] = []
    try:
        for n, (store, idx) in enumerate(groups.items()):
            linked = await _open_debt(debts, warehouse, day, store, [items[i] for i in idx], who, f"{key}:{n}",
                                      party)
            out.debts.append(linked)
            if await CI.claim(debts._db, linked.entry_id):
                claimed.append(linked.entry_id)
            for i in idx:
                items[i] = replace(items[i], supplier=f"{linked.store}{DEBT_TAG}{linked.entry_id}")
        out.items = items
        out.rows = list(await warehouse.save_inflow(items, day) or [])
        from app.services import undo
        for d in out.debts:
            if d.entry_id in claimed and not d.created:      # ↩️ eski qarzga bog'langan kirim: faqat bog'lanish uziladi
                undo.note(k="claim", id=d.entry_id)
    except Exception:
        if out.debts and await _written(warehouse, day, items, {d.entry_id for d in out.debts}):
            return out                                       # javob kelmay qolgan, lekin qatorlar yozilgan
        for d in out.debts:                                  # yarim yozuv qolmasin: yangi qarz qaytarib olinadi
            try:
                if d.entry_id in claimed:
                    await CI.release(debts._db, d.entry_id)
                if d.created:
                    await debts.delete_entry(d.entry_id)
            except Exception:
                logger.exception("Kirim yozilmadi, #%s qarz yozuvini qaytarib bo'lmadi", d.entry_id)
        raise
    return out


async def _written(warehouse, day: date, items: Sequence[InflowItem], ids: set) -> bool:
    try:
        seen = {party_debt_id(e.party) for it in items
                for e in await warehouse.flow_entries("in", it.name, day, limit=500)}
        return ids <= seen
    except Exception:
        return False


@dataclass
class CashResult:
    store: str
    amount: float
    debt: float
    rows: int


class AlreadyPaid(Exception):
    """Qarz allaqachon (qisman) to'langan — o'chirilsa balans manfiy bo'lib qoladi."""

    def __init__(self, debt: float) -> None:
        super().__init__(debt)
        self.debt = debt


async def mark_cash(debts, warehouse, entry_id: int, ledger: Any = None) -> CashResult:
    """💵 «Bu naqd edi»: «Приход» qatori qoladi, faqat bog'langan qarz yozuvi o'chadi va Баланс qayta hisoblanadi."""
    e = await debts.entry(int(entry_id))
    if e is None or e.kind != "purchase":
        raise LookupError(entry_id)
    bal = await debts.balance(e.store)
    if e.closed_on or bal.debt - e.purchase < -0.01:
        raise AlreadyPaid(bal.debt)
    await delete_debt_entry(debts, ledger, e.id)              # xato (DebtSyncError) — hech narsa o'zgarmaydi
    rows: List[Any] = []
    try:
        rows = await warehouse.settle_cash(e.id)
    except Exception:
        logger.exception("#%s: Приход dagi qarz belgisini almashtirib bo'lmadi (qarz o'chirildi)", e.id)
    cache_bus.invalidate_all()
    return CashResult(e.store, e.purchase, (await debts.balance(e.store)).debt, len(rows))


def cash_card(t: Dict[str, str], e: Any) -> "tuple[Dict[str, Any], str]":
    """«💵 Naqd edi — qarzdan olinadi» kartasi: (payload, matn)."""
    from app.services.textfix import esc
    from app.utils.formatting import format_uzs
    iso = str(e.day)[:10]
    card = t["tc_card"].format(store=esc(e.store), desc=esc(e.description or "—"), amount=format_uzs(e.purchase),
                               date=datetime.strptime(iso, "%Y-%m-%d").strftime("%d.%m.%Y"))
    return {"id": e.id, "store": e.store, "amount": e.purchase, "iso": iso, "description": e.description}, card


async def linked_entries(debts, warehouse, product: str = "", store: str = "", day: Optional[date] = None,
                         limit: int = 8) -> List[Dict[str, Any]]:
    """Qarzga bog'langan kirimlar (eng yangisi birinchi): [{debt_id, name, qty, unit, day, store, amount}]."""
    from app.services.store_resolver import store_key
    out: List[Dict[str, Any]] = []
    seen = set()
    for e in await warehouse.flow_entries("in", product, day, limit=2000):
        i = party_debt_id(e.party)
        if i is None or i in seen or (store and store_key(party_store(e.party)) != store_key(store)):
            continue
        d = await debts.entry(i)
        if d is None:
            continue
        seen.add(i)
        out.append({"debt_id": i, "name": e.name, "qty": e.qty, "unit": e.unit, "day": e.day,
                    "store": d.store, "amount": d.purchase, "description": d.description})
        if len(out) >= limit:
            break
    return out
