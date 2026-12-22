"""📈 Biznes maslahatchi: jonli ko'rsatkichlar + aniq raqamlarga tayangan amaliy tavsiyalar (AI siz, 0 token).

Ko'rsatkichlar (oxirgi 30 / 60 kun, Asia/Tashkent):
- 💤 «O'lik» zaxira: qoldig'i bor, lekin 60 kunda bir marta ham chiqim qilinmagan tovarlar (muzlagan pul);
- 💳 Do'konlarga qarz: jami, eng katta qarzdor do'kon, 30 kunda qarzga olingan va to'langan (qarz o'syaptimi);
- 🧾 Xarajat drayverlari: do'kon xarajati, boshqa xarajatlar (eng katta kategoriya), material sarfi (eng qimmat);
- ⚠️ Tanqislar va narxi kiritilmagan kirimlar.
AI vositasi `get_business_advice` shu ma'lumotni qaytaradi — model uni oddiy tilda tushuntiradi."""
from __future__ import annotations

import logging
from datetime import date, timedelta
from typing import Any, Dict, List

logger = logging.getLogger(__name__)

DEAD_DAYS = 60
WINDOW = 30


def _n(x: float) -> str:
    return f"{round(float(x or 0)):,}".replace(",", " ")


async def snapshot(warehouse, flows, shop, debts, today: date) -> Dict[str, Any]:
    out: Dict[str, Any] = {"date": today.isoformat(), "window_days": WINDOW}
    start = today - timedelta(days=WINDOW - 1)
    catalog = []
    try:
        catalog = await warehouse.catalog()
        out["stock_value"] = round(sum(p.value or p.stock * p.avg_price for p in catalog if p.stock > 0))
        low = [p for p in catalog if p.is_low]
        out["deficit_count"] = len(low)
        out["deficit_top"] = [p.name for p in sorted(low, key=lambda p: p.stock / (p.min_stock or 1))[:5]]
    except Exception:
        logger.exception("Maslahatchi: katalog")
    # 🔧 material sarfi va 💤 harakatsiz zaxira
    try:
        if flows is not None:
            moved = {str(r.label).strip().casefold() for r in await flows.rows(
                "outflow", today - timedelta(days=DEAD_DAYS - 1), today)}
            cons: Dict[str, float] = {}
            for r in await flows.rows("outflow", start, today):
                cons[str(r.label).strip()] = cons.get(str(r.label).strip(), 0.0) + float(r.amount or 0)
            out["consumption_30d"] = round(sum(cons.values()))
            out["top_consumed"] = [{"name": k, "value": round(v)} for k, v in
                                   sorted(cons.items(), key=lambda kv: -kv[1])[:5] if v > 0]
            inflow = sum(float(r.amount or 0) for r in await flows.rows("inflow", start, today))
            out["purchases_30d"] = round(inflow)
            dead = [p for p in catalog if p.stock > 0 and p.name.strip().casefold() not in moved]
            dead_val = [(p, p.value or p.stock * p.avg_price) for p in dead]
            out["dead_stock_value"] = round(sum(v for _p, v in dead_val))
            out["dead_stock_count"] = len(dead)
            out["dead_stock_top"] = [{"name": p.name, "value": round(v), "stock": p.stock, "unit": p.unit}
                                     for p, v in sorted(dead_val, key=lambda x: -x[1])[:5] if v > 0]
    except Exception:
        logger.exception("Maslahatchi: kirim / chiqim")
    # 🏪 do'kon va 🧾 boshqa xarajatlar
    try:
        if shop is not None:
            st = await shop.period_stats(start, today)
            out["shop_30d"] = st.total or 0
    except Exception:
        logger.exception("Maslahatchi: do'kon xarajati")
    other = getattr(warehouse, "other", None)
    try:
        if other is not None:
            s = await other.summary(start, today)
            cats: Dict[str, float] = {}
            for r in s.rows:
                cats[r.category or "—"] = cats.get(r.category or "—", 0.0) + r.amount
            out["other_30d"] = round(s.total or 0)
            out["other_top"] = [{"category": k, "value": round(v)} for k, v in
                                sorted(cats.items(), key=lambda kv: -kv[1])[:3]]
    except Exception:
        logger.exception("Maslahatchi: boshqa xarajatlar")
    # 💳 qarzlar
    try:
        if debts is not None:
            total, stores = await debts.total_debt()
            credit, paid = await debts.period_totals(start, today)
            bals = await debts.balances()
            out.update(debt_total=round(total), debt_stores=stores, debt_credit_30d=round(credit),
                       debt_paid_30d=round(paid),
                       debt_top=[{"store": b.store, "debt": round(b.debt)} for b in bals[:3]])
    except Exception:
        logger.exception("Maslahatchi: qarzlar")
    try:
        out["unpriced_count"] = len(await warehouse.unpriced())
    except Exception:
        pass
    return out


def recommendations(t: Dict[str, str], s: Dict[str, Any]) -> List[str]:
    """Aniq raqamlar bilan qisqa amaliy tavsiyalar (eng muhimi birinchi)."""
    from app.services.i18n_names import localize_product_name
    lang = t.get("lang_code", "uz")

    def ln(name: str) -> str:
        return localize_product_name(name, lang)
    tips: List[str] = []
    stock = s.get("stock_value") or 0
    dead = s.get("dead_stock_value") or 0
    if dead > 0 and (not stock or dead / stock >= 0.1):
        names = ", ".join(ln(x["name"]) for x in s.get("dead_stock_top", [])[:3])
        tips.append(t["adv_dead"].format(value=_n(dead), n=s.get("dead_stock_count", 0), days=DEAD_DAYS,
                                         pct=round(dead * 100 / stock) if stock else 0, names=names))
    if s.get("debt_total"):
        grow = (s.get("debt_credit_30d") or 0) - (s.get("debt_paid_30d") or 0)
        top = (s.get("debt_top") or [{}])[0]
        key = "adv_debt_up" if grow > 0 else "adv_debt"
        tips.append(t[key].format(total=_n(s["debt_total"]), grow=_n(abs(grow)), store=top.get("store", "—"),
                                  debt=_n(top.get("debt", 0))))
    if s.get("deficit_count"):
        tips.append(t["adv_deficit"].format(n=s["deficit_count"], names=", ".join(ln(x) for x in s.get("deficit_top", [])[:3])))
    tc = s.get("top_consumed") or []
    if tc and s.get("consumption_30d"):
        share = round(tc[0]["value"] * 100 / s["consumption_30d"]) if s["consumption_30d"] else 0
        if share >= 20:
            tips.append(t["adv_consume"].format(name=ln(tc[0]["name"]), value=_n(tc[0]["value"]), pct=share))
    ot = s.get("other_top") or []
    if ot and ot[0]["value"] > 0:
        tips.append(t["adv_other"].format(cat=ot[0]["category"], value=_n(ot[0]["value"]),
                                          total=_n(s.get("other_30d", 0))))
    if s.get("purchases_30d") and s.get("consumption_30d") and s["purchases_30d"] > s["consumption_30d"] * 1.5:
        tips.append(t["adv_overbuy"].format(buy=_n(s["purchases_30d"]), use=_n(s["consumption_30d"])))
    if s.get("unpriced_count"):
        tips.append(t["adv_unpriced"].format(n=s["unpriced_count"]))
    return tips or [t["adv_ok"]]


def advice_text(t: Dict[str, str], s: Dict[str, Any], tips: bool = True) -> str:
    """📈 Ko'rsatkichlar + (Boss) maslahatlar. tips=False — Admin «📈 Hisobot»: faqat ko'rsatkichlar."""
    if not tips:
        return "\n".join([t["rep_state_title"], "",
                          t["adv_kpis"].format(stock=_n(s.get("stock_value", 0)), cons=_n(s.get("consumption_30d", 0)),
                                               shop=_n(s.get("shop_30d", 0)), other=_n(s.get("other_30d", 0)),
                                               debt=_n(s.get("debt_total", 0)))])
    lines = [t["adv_title"], "",
             t["adv_kpis"].format(stock=_n(s.get("stock_value", 0)), cons=_n(s.get("consumption_30d", 0)),
                                  shop=_n(s.get("shop_30d", 0)), other=_n(s.get("other_30d", 0)),
                                  debt=_n(s.get("debt_total", 0))), "", t["adv_tips"]]
    lines += [f"{i}. {tip}" for i, tip in enumerate(recommendations(t, s)[:6], 1)]
    return "\n".join(lines)
