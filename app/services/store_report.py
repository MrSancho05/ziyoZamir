"""📑 Oy oxiri: HAR BIR do'kon va 🥗 Oziq-ovqat bo'yicha batafsil qarz hisoboti (bitta PDF, Bossga).

Har do'kon bo'limi: kunma-kun yozuvlar (sana, nima, summa, kim kiritgan, holat), oy davomida qarzga olingan,
oy davomida to'langan, oy boshidagi qoldiq va keyingi oyga o'tadigan to'lanmagan qoldiq. 🥗 Oziq-ovqat — birinchi.
Oy oxirgi kuni 21:00 (Asia/Tashkent) avtomatik + Admin tugmasi + AI buyrug'i («oylik qarz hisobotini yubor»)."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Dict, List, Optional

from app.locales.texts import month_name
from app.utils.formatting import format_uzs
from app.services.debt_months import allocate, localize_pay_desc, purchase_status
from app.services.food_report import month_bounds, plain_description
from app.services.resolve import FOOD_CATEGORY, FOOD_STORE

logger = logging.getLogger(__name__)
EPS = 0.009


def _key(s: str) -> str:
    return " ".join(str(s or "").split()).casefold()


@dataclass
class StoreMonth:
    store: str
    food: bool = False
    opening: float = 0.0                     # oy boshidagi qoldiq (oldingi oylardan)
    accrued: float = 0.0                     # oy davomida qarzga olingan
    paid: float = 0.0                        # oy davomida to'langan
    items: List[Dict[str, Any]] = field(default_factory=list)

    @property
    def closing(self) -> float:              # keyingi oyga o'tadigan to'lanmagan qoldiq
        return round(self.opening + self.accrued - self.paid, 2)


@dataclass
class MonthReport:
    year: int
    month: int
    stores: List[StoreMonth] = field(default_factory=list)

    @property
    def accrued(self) -> float:
        return sum(s.accrued for s in self.stores)

    @property
    def paid(self) -> float:
        return sum(s.paid for s in self.stores)

    @property
    def closing(self) -> float:
        return sum(max(0.0, s.closing) for s in self.stores)


def filename(year: int, month: int) -> str:
    return f"Oylik_Qarzlar_Hisoboti_{year}_{month:02d}.pdf"


async def collect(debts, year: int, month: int, only: Optional[str] = None) -> MonthReport:
    start, end = month_bounds(year, month)
    s, e = start.isoformat(), end.isoformat()
    rep = MonthReport(year, month)
    groups: Dict[str, List[Any]] = {}
    names: Dict[str, str] = {}
    for x in await debts.entries(limit=10_000_000):
        k = _key(x.store)
        groups.setdefault(k, []).append(x)
        names.setdefault(k, x.store)
    for name in await debts.stores():
        names.setdefault(_key(name), name)
    names.setdefault(_key(FOOD_STORE), FOOD_STORE)
    for k, name in names.items():
        rows = groups.get(k, [])
        sm = StoreMonth(name, food=k == _key(FOOD_STORE))
        covered = allocate([x for x in rows if not x.closed_on])
        for x in sorted(rows, key=lambda x: (x.day, x.id)):
            if x.day < s:
                sm.opening += x.purchase - x.paid
            elif x.day <= e:
                sm.accrued += x.purchase
                sm.paid += x.paid
                status = "closed" if x.closed_on else purchase_status(x, covered)
                sm.items.append({"date": x.day, "desc": plain_description(x.description), "who": x.who,
                                 "purchase": float(x.purchase), "paid": float(x.paid), "status": status})
        sm.opening = round(sm.opening, 2)
        if only is not None and k != _key(only):
            continue
        if sm.food or sm.items or abs(sm.closing) > EPS:
            rep.stores.append(sm)
    rep.stores.sort(key=lambda m: (not m.food, -max(0.0, m.closing), m.store.casefold()))
    return rep


def _money(v: float) -> str:
    return format_uzs(v)


def _label(t: Dict[str, str], sm: StoreMonth, lang: str) -> str:
    if sm.food:
        from app.services.other_expenses import category_label
        return category_label(FOOD_CATEGORY, lang)
    return f"🏪 {sm.store}"


def caption(t: Dict[str, str], lang: str, rep: MonthReport) -> str:
    return t["sr_caption"].format(month=month_name(lang, rep.month), year=rep.year, n=len(rep.stores),
                                  acc=_money(rep.accrued), paid=_money(rep.paid), left=_money(rep.closing))


def build_pdf(t: Dict[str, str], lang: str, rep: MonthReport, tz=None) -> bytes:
    from app.services.reports.executive import Pill, build_exec_pdf

    cur = t.get("fr_cur", "so'm")
    pills = {"open": ("out", t["sr_st_open"]), "partial": ("low", t["sr_st_partial"]),
             "paid": ("ok", t["sr_st_paid"]), "closed": ("ok", t["sr_st_closed"]),
             "payment": ("ok", t["sr_st_payment"])}
    mname = month_name(lang, rep.month)
    kpis = [(t["sr_kpi_accrued"], f"{_money(rep.accrued)}"), (t["sr_kpi_paid"], f"{_money(rep.paid)}"),
            (t["sr_kpi_left"], f"{_money(rep.closing)}"), (t["sr_kpi_stores"], str(len(rep.stores)))]
    summary_rows = [[n, _label(t, sm, lang), _money(sm.opening), _money(sm.accrued), _money(sm.paid),
                     _money(sm.closing)] for n, sm in enumerate(rep.stores, 1)]
    sections = [{"heading": t["sr_summary"],
                 "headers": [t["fr_col_n"], t["sr_col_store"], t["sr_col_open"], t["sr_col_accrued"],
                             t["sr_col_paid"], t["sr_col_left"]],
                 "rows": summary_rows or [["", t["srm_empty"], "", "", "", ""]],
                 "widths": [24, 175, 80, 80, 80, 100], "right_cols": (2, 3, 4, 5),
                 "total": ["", t["fr_total"], _money(sum(m.opening for m in rep.stores)), _money(rep.accrued),
                           _money(rep.paid), _money(rep.closing)]}]
    for sm in rep.stores:
        rows = []
        for n, i in enumerate(sm.items, 1):
            d = i["date"]
            kind, label = pills.get(i["status"], pills["open"])
            rows.append([n, f"{d[8:10]}.{d[5:7]}.{d[:4]}", localize_pay_desc(i["desc"], t.get("lang_code", "uz")) or "—", i["who"] or "—",
                         _money(i["purchase"]) if i["purchase"] else "—", _money(i["paid"]) if i["paid"] else "—",
                         Pill(kind, label)])
        sections.append({
            "heading": _label(t, sm, lang),
            "note": t["sr_store_note"].format(open=_money(sm.opening), acc=_money(sm.accrued), paid=_money(sm.paid),
                                              left=_money(sm.closing), cur=cur),
            "headers": [t["fr_col_n"], t["fr_col_date"], t["fr_col_desc"], t["fr_col_who"], t["fr_col_purchase"],
                        t["fr_col_paid"], t["fr_col_status"]],
            "rows": rows or [["", "", t["srm_empty"], "", "", "", ""]],
            "widths": [24, 62, 170, 80, 70, 66, 67], "right_cols": (4, 5),
            "total": ["", t["fr_total"], "", "", _money(sm.accrued), _money(sm.paid), ""]})
    return build_exec_pdf(t["srm_title"].format(month=mname, year=rep.year),
                          t["sr_sub"].format(month=mname, year=rep.year), kpis=kpis, sections=sections, tz=tz,
                          page_fmt=t.get("pdf_page", "Sahifa {n} / {total}"),
                          footer_note=t["sr_note"].format(left=_money(rep.closing), cur=cur))


async def send_month_report(bot, repo, debts, year: int, month: int, tz=None, only: Optional[str] = None) -> int:
    """PDF ni Bossga (send_to_bosses — Admin nusxasi bilan). Bossga yetkazilganlar soni.
    `only` — bitta do'kon / «Озиқ-овқат» (masalan «Oziq-ovqatning shu oylik hisobotini ber»)."""
    from app.services.boss_reports import send_to_bosses

    rep = await collect(debts, year, month, only)
    name = filename(year, month)
    from app.services.notify import report_scope
    with report_scope():                            # 📑 hisobot — 🔕 Test rejimida ham yuboriladi
        delivered = await send_to_bosses(
            bot, repo, lambda t, lang: caption(t, lang, rep),
            document=lambda t, lang: (build_pdf(t, lang, rep, tz), name,
                                      t["srm_title"].format(month=month_name(lang, month), year=year)))
    logger.info("📑 Oylik qarzlar hisoboti %s yuborildi (%d do'kon), bosslar: %d", name, len(rep.stores), delivered)
    return delivered


def parse_month(text: str, today: date) -> Optional[tuple]:
    """«2026-11», «11.2026», «noyabr», «ноябрь» -> (yil, oy); topilmasa None."""
    from app.services.month_words import find_month
    return find_month(text, today)
