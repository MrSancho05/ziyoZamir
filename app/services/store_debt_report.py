"""💳 Do'kon bo'yicha va umumiy qarz hisobotlari — 🔘 bot tugmalari («Do'konlar qarzi») va 🤖 AI agent uchun BITTA manba.

Har bir do'kon (nomi qanday yozilmasin — `resolve_store_name` orqali kanonik nomga):
  Do'kon nomi · Jami olingan (Всего куплено) · To'langan qismi (Всего оплачено) ·
  Qolgan joriy qarz (Текущий долг = max(0, куплено − оплачено)) · Oxirgi operatsiya (Последняя операция, DD.MM.YYYY) ·
  Oxirgi yopilgan sana (qarz yopilgan bo'lsa) · xronologik operatsiyalar tarixi (yig'ma qoldiq bilan).
Umumiy: barcha do'konlar bo'yicha jami olingan / to'langan / qolgan qarz + har bir do'kon qatori va oxirgi sanasi.
Raqamlar SQLite `supplier_debts` dan (Google Sheets «Баланс магазинов» SUMIFS formulalari bilan aynan bir xil)."""
from __future__ import annotations

from html import escape
from typing import Any, Dict, List, Optional

EPS = 0.009


def ru_date(iso: Any) -> str:
    """«2026-12-16» -> «16.12.2026» (bo'sh — «—» emas, «»)."""
    from app.services.sheet_dates import parse_sheet_date
    return parse_sheet_date(iso) if iso else ""


async def resolve(debts, store: str) -> Optional[str]:
    """Foydalanuvchi yozgan nom -> saqlangan do'kon nomi (EXACT / HIGH; o'rta moslik — None)."""
    from app.services.resolve import FOOD_STORE, is_food
    if is_food(store):
        return FOOD_STORE
    m = await debts.match_store(store)
    if m.is_known:
        return m.canonical
    exact, _similar = await debts.find_store(store)
    return exact


async def store_summary(debts, store: str, history_limit: int = 0) -> Dict[str, Any]:
    """Bitta do'kon: jami, to'langan, qolgan qarz, oxirgi operatsiya / yopilish va xronologik tarix."""
    from app.services.supplier_debts import _key
    await debts.ensure()
    rows = await debts._db.fetchall("SELECT * FROM supplier_debts ORDER BY day, id")
    entries = [debts._entry(r) for r in rows if _key(r["store"]) == _key(store)]
    bal = await debts.balance(store)
    history: List[Dict[str, Any]] = []
    run = 0.0
    for e in entries:
        run = round(run + e.purchase - e.paid, 2)
        history.append({"entry_id": e.id, "date": ru_date(e.day), "iso": e.day, "description": e.description,
                        "type": e.kind, "purchase": round(e.purchase, 2), "paid": round(e.paid, 2),
                        "amount": round(e.amount, 2), "balance": max(0.0, run), "closed_on": ru_date(e.closed_on)})
    purchased = round(sum(e.purchase for e in entries), 2)
    paid = round(sum(e.paid for e in entries), 2)
    debt = max(0.0, round(purchased - paid, 2))
    last_iso = max((e.day for e in entries), default="")
    last_closed = bal.last_closed or ""
    known = next((s for s in await debts.stores() if _key(s) == _key(store)), None)
    out = {"store": known or (entries[0].store if entries else store),
           "purchased": purchased, "paid": paid, "debt": debt,
           "last_operation": ru_date(last_iso), "last_operation_iso": last_iso,
           "last_closed": ru_date(last_closed) if debt <= EPS and last_closed else "",
           "status": "Долг" if debt > EPS else "Закрыт", "operations": len(history),
           "history": history[-history_limit:] if history_limit else history}
    return out


async def overall_summary(debts) -> Dict[str, Any]:
    """Barcha do'konlar: jami olingan / to'langan / qolgan qarz + har bir do'kon (qarz bo'yicha kamayish tartibida)."""
    await debts.ensure()
    stores: List[Dict[str, Any]] = []
    for b in await debts.balances(include_closed=True):
        debt = max(0.0, round(b.purchased - b.paid, 2))
        stores.append({"store": b.store, "purchased": round(b.purchased, 2), "paid": round(b.paid, 2), "debt": debt,
                       "last_operation": ru_date(b.last_day), "last_closed": ru_date(b.last_closed) if debt <= EPS
                       and b.last_closed else "", "status": "Долг" if debt > EPS else "Закрыт"})
    stores.sort(key=lambda x: (-x["debt"], -x["purchased"], x["store"].casefold()))
    return {"total_purchased": round(sum(s["purchased"] for s in stores), 2),
            "total_paid": round(sum(s["paid"] for s in stores), 2),
            "total_debt": round(sum(s["debt"] for s in stores), 2),
            "stores_with_debt": sum(1 for s in stores if s["debt"] > EPS), "stores": stores}


def _label(t: Dict[str, str], store: str) -> str:
    from app.services.other_expenses import category_label
    from app.services.resolve import FOOD_STORE
    if store.casefold() == FOOD_STORE.casefold():
        return category_label(FOOD_STORE, t.get("lang_code", "uz"))
    return store


def format_store(t: Dict[str, str], rep: Dict[str, Any], max_lines: int = 25) -> str:
    """Bot xabari (HTML): do'kon kartasi + oxirgi `max_lines` ta operatsiya (eng eskisi yuqorida)."""
    from app.services.debt_months import localize_pay_desc
    lang = t.get("lang_code", "uz")
    lines = [t["sr_title"].format(store=escape(_label(t, rep["store"]))), "",
             t["sr_bought"].format(v=rep["purchased"]), t["sr_paid"].format(v=rep["paid"]),
             (t["sr_debt"] if rep["debt"] > EPS else t["sr_debt_zero"]).format(v=rep["debt"]),
             t["sr_last_op"].format(date=rep["last_operation"] or "—")]
    if rep.get("last_closed"):
        lines.append(t["sr_last_closed"].format(date=rep["last_closed"]))
    lines += ["", t["sr_history"].format(n=rep["operations"])]
    hist = rep["history"]
    if not hist:
        lines.append(t["sr_empty"])
    else:
        if len(hist) > max_lines:
            lines.append(t["sr_more"].format(n=len(hist) - max_lines))
            hist = hist[-max_lines:]
        for h in hist:
            desc = escape(localize_pay_desc(h["description"], lang) or "—")[:60]
            key = "sr_line_buy" if h["type"] == "purchase" else "sr_line_pay"
            lines.append(t[key].format(date=h["date"], desc=desc, amount=h["amount"], bal=h["balance"]))
    return "\n".join(lines)


def format_overall(t: Dict[str, str], rep: Dict[str, Any], max_lines: int = 40) -> str:
    lines = [t["or_title"], "", t["or_totals"].format(bought=rep["total_purchased"], paid=rep["total_paid"],
                                                       debt=rep["total_debt"]), ""]
    if not rep["stores"]:
        lines.append(t["or_none"])
    for s in rep["stores"][:max_lines]:
        lines.append(t["or_line"].format(icon="🔴" if s["debt"] > EPS else "✅", store=escape(_label(t, s["store"])),
                                         bought=s["purchased"], paid=s["paid"], debt=s["debt"],
                                         date=s["last_operation"] or "—"))
    return "\n".join(lines)
