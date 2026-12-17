"""📈 Do'kon bo'yicha DAVRLI xarajat hisoboti — 🥗 «Oziq-ovqat xarajatlari» bilan bir xil UX (Kunlik / Haftalik /
Oylik / Mavsumiy / Yillik + offset: joriy, oldingi, undan oldingi ...).

Bitta manba (🔘 bot tugmalari, 📊 Live Dashboard `/api/store_report`, 🤖 AI `get_supplier_debts(period=...)`):
• bitta do'kon (faol: xaridi yoki to'lovi bor) yoki «📊 Barcha do'konlar»;
• davrda olingan (Всего куплено), to'langan (Всего оплачено), operatsiyalar soni;
• davr oxiridagi qolgan qarz, hozirgi qolgan qarz, oxirgi operatsiya / yopilish sanasi (DD.MM.YYYY);
• oldingi teng davr bilan taqqoslash (olinganlar bo'yicha);
• barcha do'konlar: har bir faol do'kon qatori (0 uzs — faolsiz do'konlar ko'rsatilmaydi);
• batafsil: xronologik yozuvlar ro'yxati.
Raqamlar SQLite `supplier_debts` dan (Google Sheets «Баланс магазинов» SUMIFS bilan aynan bir xil)."""
from __future__ import annotations

from datetime import date
from html import escape
from typing import Any, Dict, List, Optional, Tuple

from app.utils.periods import TF_DAILY, TF_SEASONAL, TIMEFRAMES, WINTER, Range, shifted_range

EPS = 0.009
ALL = "__all__"
ALL_WORDS = ("all", ALL, "barcha", "hammasi", "все", "всё", "все магазины", "barcha do'konlar", "📊 barcha do'konlar",
             "барча", "барча дўконлар")


def season_of(day: date) -> int:
    """Kun qaysi mavsumda: dekabr–fevral qish (0), mart–may bahor (1), iyun–avgust yoz (2), sentabr–noyabr kuz (3)."""
    return 0 if day.month in (12, 1, 2) else 1 if day.month <= 5 else 2 if day.month <= 8 else 3
_TF_WORDS = {
    "d": "d", "day": "d", "daily": "d", "kun": "d", "kunlik": "d", "bugun": "d", "день": "d", "сегодня": "d",
    "w": "w", "week": "w", "weekly": "w", "hafta": "w", "haftalik": "w", "неделя": "w",
    "m": "m", "month": "m", "monthly": "m", "oy": "m", "oylik": "m", "месяц": "m",
    "s": "s", "season": "s", "seasonal": "s", "mavsum": "s", "mavsumiy": "s", "сезон": "s",
    "y": "y", "year": "y", "yearly": "y", "yil": "y", "yillik": "y", "год": "y",
}


def norm_tf(tf: Any, default: str = "m") -> str:
    """«haftalik» / «week» / «w» -> «w». Noma'lum — `default`."""
    k = str(tf or "").strip().casefold()
    return k if k in TIMEFRAMES else _TF_WORDS.get(k, default)


def _r(v: float) -> float:
    return round(float(v or 0), 2)


def _ru(d: Any) -> str:
    from app.services.store_debt_report import ru_date
    return ru_date(d.isoformat() if isinstance(d, date) else d)


async def _entries(debts, store_key: Optional[str]) -> List[Any]:
    from app.services.supplier_debts import _key
    await debts.ensure()
    rows = await debts._db.fetchall("SELECT * FROM supplier_debts ORDER BY day, id")
    out = [debts._entry(r) for r in rows]
    return [e for e in out if store_key is None or _key(e.store) == store_key]


async def resolve_store(debts, store: Optional[str]) -> Optional[str]:
    """«Mobaks» -> «Мобах»; «barcha» / «all» / bo'sh — None (barcha do'konlar)."""
    raw = str(store or "").strip()
    if not raw or raw.casefold() in ALL_WORDS:
        return None
    from app.services.store_debt_report import resolve
    return await resolve(debts, raw) or raw


async def collect(debts, store: Optional[str], rng: Range, lang: str = "uz") -> Dict[str, Any]:
    """`store=None` — barcha faol do'konlar. Qaytaradi: JSON (Dashboard / AI) va bot matni uchun bitta lug'at."""
    from app.services.food_report import plain_description
    from app.services.supplier_debts import _key
    k = _key(store) if store else None
    entries = await _entries(debts, k)
    s, e = rng.start.isoformat(), rng.end.isoformat()
    ps, pe = rng.prev_start.isoformat(), rng.prev_end.isoformat()
    cur = [x for x in entries if s <= x.day <= e]
    prev = [x for x in entries if ps <= x.day <= pe]
    upto = [x for x in entries if x.day <= e]
    active = await debts.active_balances()
    by_key = {_key(b.store): b for b in active}
    names = {_key(x.store): x.store for x in entries}
    names.update({kk: b.store for kk, b in by_key.items()})

    items = [{"date": _ru(x.day), "iso": x.day, "store": names.get(_key(x.store), x.store),
              "description": plain_description(x.description, lang) or "—", "type": x.kind,
              "purchase": _r(x.purchase), "paid": _r(x.paid), "amount": _r(x.amount), "entry_id": x.id}
             for x in cur]
    per: Dict[str, Dict[str, Any]] = {}
    for kk, b in by_key.items():
        if k is not None and kk != k:
            continue
        per[kk] = {"store": b.store, "purchased": 0.0, "paid": 0.0, "operations": 0,
                   "debt": max(0.0, _r(b.debt)), "debt_at_end": 0.0,
                   "last_operation": _ru(b.last_day), "last_closed": _ru(b.last_closed) if b.debt <= EPS else ""}
    for x in cur:
        row = per.setdefault(_key(x.store), {"store": names.get(_key(x.store), x.store), "purchased": 0.0,
                                             "paid": 0.0, "operations": 0, "debt": 0.0, "debt_at_end": 0.0,
                                             "last_operation": "", "last_closed": ""})
        row["purchased"] = _r(row["purchased"] + x.purchase)
        row["paid"] = _r(row["paid"] + x.paid)
        row["operations"] += 1
    for x in upto:
        row = per.get(_key(x.store))
        if row is not None:
            row["debt_at_end"] = _r(row["debt_at_end"] + x.purchase - x.paid)
    for row in per.values():
        row["debt_at_end"] = max(0.0, row["debt_at_end"])
    # 0 uzs qatorlar ko'rsatilmaydi: faqat shu davrda amali bor yoki davr oxirida qarzi qolgan do'konlar
    stores = sorted((r for r in per.values() if r["operations"] or r["debt_at_end"] > EPS),
                    key=lambda r: (-r["purchased"], -r["debt"], r["store"].casefold()))

    total = active if k is None else [b for b in active if _key(b.store) == k]
    purchased_all = _r(sum(b.purchased for b in total))
    paid_all = _r(sum(b.paid for b in total))
    debt_now = _r(sum(max(0.0, b.debt) for b in total))
    last_iso = max((b.last_day for b in total if b.last_day), default="")
    closed = ""
    if k is not None and total and total[0].debt <= EPS:
        closed = _ru(total[0].last_closed)
    label = store
    if k is not None and total:
        label = total[0].store
    elif k is not None and entries:
        label = entries[0].store
    return {
        "store": label if k is not None else None, "scope": "store" if k is not None else "all",
        "tf": rng.tf, "season": rng.season, "start": _ru(rng.start), "end": _ru(rng.end),
        "start_iso": s, "end_iso": e, "prev_start": _ru(rng.prev_start), "prev_end": _ru(rng.prev_end),
        "purchased": _r(sum(x.purchase for x in cur)), "paid": _r(sum(x.paid for x in cur)),
        "operations": len(cur),
        "prev_purchased": _r(sum(x.purchase for x in prev)), "prev_paid": _r(sum(x.paid for x in prev)),
        "prev_operations": len(prev),
        "debt_at_end": max(0.0, _r(sum(x.purchase - x.paid for x in upto))),
        "debt": debt_now, "total_purchased": purchased_all, "total_paid": paid_all,
        "last_operation": _ru(last_iso), "last_closed": closed,
        "status": "Долг" if debt_now > EPS else "Закрыт",
        "active": bool(total) or bool(entries),
        "stores": stores if k is None else [], "items": items,
    }


async def period_report(debts, store: Optional[str], tf: str, today: date, season: int = WINTER, offset: int = 0,
                        lang: str = "uz") -> Tuple[Range, Dict[str, Any]]:
    """Davr (tf + offset) -> (Range, hisobot). `store` — foydalanuvchi yozgan nom ham bo'lishi mumkin."""
    tf = norm_tf(tf)
    rng = shifted_range(tf, today, season, min(0, int(offset or 0)))
    name = await resolve_store(debts, store)
    rep = await collect(debts, name, rng, lang)
    rep["offset"] = min(0, int(offset or 0))
    return rng, rep


# ---------------- 🔘 bot matni ----------------
def _label(t: Dict[str, str], store: str) -> str:
    from app.services.store_debt_report import _label as lbl
    return lbl(t, store)


def _title(t: Dict[str, str], lang: str, rng: Range, rep: Dict[str, Any]) -> str:
    from app.services.inspect_reports import period_label
    period = period_label(t, lang, rng)
    if rep["scope"] == "all":
        return t["spr_title_all"].format(period=period)
    return t["spr_title"].format(store=escape(_label(t, rep["store"] or "")), period=period)


def _totals(t: Dict[str, str], rep: Dict[str, Any]) -> List[str]:
    lines = [t["spr_bought"].format(v=rep["purchased"]), t["spr_paid"].format(v=rep["paid"]),
             t["spr_ops"].format(n=rep["operations"])]
    lines.append((t["spr_debt_end"] if rep["debt_at_end"] > EPS else t["spr_debt_end_zero"]).format(
        v=rep["debt_at_end"], date=rep["end"]))
    if rep.get("offset"):
        lines.append((t["spr_debt_now"] if rep["debt"] > EPS else t["spr_debt_now_zero"]).format(v=rep["debt"]))
    lines.append(t["sr_last_op"].format(date=rep["last_operation"] or "—"))
    if rep.get("last_closed"):
        lines.append(t["sr_last_closed"].format(date=rep["last_closed"]))
    return lines


def _compare(t: Dict[str, str], rng: Range, rep: Dict[str, Any]) -> List[str]:
    from app.services.inspect_reports import span
    lines = [t["an_cmp_title"], t["an_cmp_vs"].format(what=t[f"an_prev_{rng.tf}"], span=span(rng.prev_start,
                                                                                           rng.prev_end))]
    cur, prev = rep["purchased"], rep["prev_purchased"]
    if not rep["prev_operations"]:
        lines.append(t["an_cmp_noprev"])
        return lines
    lines.append(t["spr_prev_total"].format(v=prev, paid=rep["prev_paid"]))
    diff = cur - prev
    if prev <= EPS:
        lines.append(t["an_cmp_prevzero"].format(diff=diff))
    elif diff > EPS:
        lines.append(t["an_cmp_up"].format(diff=diff, pct=int(diff * 100 / prev + 0.5)))
    elif diff < -EPS:
        lines.append(t["an_cmp_down"].format(diff=-diff, pct=int(-diff * 100 / prev + 0.5)))
    else:
        lines.append(t["an_cmp_same"])
    return lines


def render(t: Dict[str, str], lang: str, rng: Range, rep: Dict[str, Any], max_items: int = 40):
    """-> inspect_reports.Rendered (qisqacha / batafsil; operatsiya yo'q bo'lsa — `empty`)."""
    from app.services.debt_months import localize_pay_desc
    from app.services.inspect_reports import Rendered, fit_message
    title = _title(t, lang, rng, rep)
    if not rep["operations"]:
        lines = [title, "", t["spr_empty"]]
        lines += [(t["spr_debt_now"] if rep["debt"] > EPS else t["spr_debt_now_zero"]).format(v=rep["debt"]),
                  t["sr_last_op"].format(date=rep["last_operation"] or "—")]
        return Rendered(empty="\n".join(lines))
    brief = [title, "", *_totals(t, rep)]
    if rep["scope"] == "all":
        brief += ["", t["spr_stores_title"]]
        for s in rep["stores"][:12]:
            if s["operations"] or s["debt"] > EPS:
                brief.append(t["spr_store_line"].format(icon="🔴" if s["debt"] > EPS else "✅",
                                                        store=escape(_label(t, s["store"])), bought=s["purchased"],
                                                        paid=s["paid"], debt=s["debt"]))
    detail = [title, "", *_totals(t, rep), "", *_compare(t, rng, rep)]
    if rep["scope"] == "all":
        detail += ["", t["spr_stores_title"]]
        for s in rep["stores"]:
            if s["operations"] or s["debt"] > EPS:
                detail.append(t["spr_store_line"].format(icon="🔴" if s["debt"] > EPS else "✅",
                                                         store=escape(_label(t, s["store"])), bought=s["purchased"],
                                                         paid=s["paid"], debt=s["debt"]))
    detail += ["", t["spr_items_title"].format(n=rep["operations"])]
    items = rep["items"]
    if len(items) > max_items:
        detail.append(t["sr_more"].format(n=len(items) - max_items))
        items = items[-max_items:]
    for h in items:
        desc = escape(localize_pay_desc(h["description"], lang) or "—")[:50]
        who = f"{escape(_label(t, h['store']))} · " if rep["scope"] == "all" else ""
        key = "spr_line_buy" if h["type"] == "purchase" else "spr_line_pay"
        detail.append(t[key].format(date=h["date"], who=who, desc=desc, amount=h["amount"]))
    return Rendered(brief="\n".join(brief), detail=fit_message("\n".join(detail), t["an_truncated"]))


def is_daily_sunday(rng: Range) -> bool:
    return rng.tf == TF_DAILY and rng.start.weekday() == 6


__all__ = ["ALL", "collect", "norm_tf", "period_report", "render", "resolve_store", "TF_SEASONAL"]
