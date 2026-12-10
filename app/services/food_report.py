"""🥗 Oziq-ovqat xarajati — to'lanmagan (🔴 Активный долг) qarz sifatida va oylik ijroiya PDF hisoboti.

Har bir «Oziq-ovqat» yozuvi («Прочие расходы» menyusi yoki AI orqali) «Прочие расходы {yil}» ga yoziladi VA
«Долги магазинам {yil}» / «Баланс магазинов {yil}» ga «Озиқ-овқат» do'koniga xarid (🔴 Активный долг) sifatida
ko'chiriladi. Qisman to'lov / to'liq yopilish (✅ Закрыт) oddiy do'kondagidek ishlaydi.

Oy oxirgi kuni 21:00 (Asia/Tashkent) — `Oylik_Oziq_Ovqat_Xarajati_{YYYY}_{MM}.pdf` Bossga (va Admin nusxasi)."""
from __future__ import annotations

import calendar
import logging
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Dict, List, Optional, Tuple

from app.locales.texts import month_name
from app.utils.formatting import format_uzs
from app.services.resolve import FOOD_CATEGORY, FOOD_STORE

logger = logging.getLogger(__name__)

# «Прочие расходы» dan ko'chirilgan qarz yozuvi izohining oxiri (Dashboard ikki marta sanamasligi uchun)
MIRROR_TAG = " · Прочие расходы"
# «Магазин {yil}» kunlik summasidan ko'chirilgan qarz yozuvi (Dashboard kunlik summani alohida sanaydi)
SHOP_TAG = " · Магазин"
_TAGS = (MIRROR_TAG, SHOP_TAG)


def is_food_category(category: str) -> bool:
    from app.services.resolve import is_food_label
    return is_food_label(category)


def mirror_description(description: str) -> str:
    d = str(description or "").strip() or FOOD_CATEGORY
    return d if d.endswith(MIRROR_TAG) else d + MIRROR_TAG


def shop_description(day: date) -> str:
    return f"{FOOD_CATEGORY} {day.strftime('%d.%m.%Y')}{SHOP_TAG}"


def is_other_mirror(description: str) -> bool:
    return str(description or "").endswith(MIRROR_TAG)


def is_shop_mirror(description: str) -> bool:
    return str(description or "").endswith(SHOP_TAG)


def is_mirror(description: str) -> bool:
    """Boshqa varaqdan ko'chirilgan (Прочие расходы yoki Магазин) — Dashboard ikki marta sanamaydi."""
    return is_other_mirror(description) or is_shop_mirror(description)


def plain_description(description: str, lang: Optional[str] = None) -> str:
    """Texnik yorliqlarsiz izoh. `lang` berilsa — «Оплата за 11.2026» faol tilda («Noyabr 2026 uchun to'lov»)."""
    import re
    d = str(description or "")
    if lang:
        from app.services.debt_months import localize_pay_desc
        d = localize_pay_desc(d, lang)
    for tag in _TAGS:
        if d.endswith(tag):
            d = d[: -len(tag)]
            break
    return re.sub(r"\s#[0-9A-F]{6}$", "", d)                 # 🔗 tx_id yorlig'i (food_tx)


class ShopFoodSync:
    """🥗 «Магазин {yil}» kun summasi <-> «Озиқ-овқат» qarz yozuvi (Долги магазинам + Баланс магазинов).
    Bir kun — bitta yozuv: yangi summa -> xarid; o'zgardi -> tahrir; tozalandi -> o'chirish (ranglar va sikl
    holati supplier_debts tomonidan qayta hisoblanadi)."""

    def __init__(self, debts) -> None:
        self.debts = debts

    async def day_changed(self, day: date, amount) -> None:
        from app.services import actor
        mine = [e for e in await self.debts.entries(FOOD_STORE, day=day, limit=10_000)
                if is_shop_mirror(e.description) and e.purchase > 0]
        amount = float(amount or 0)
        if amount <= 0:
            for e in mine:
                await self.debts.delete_entry(e.id)
            return
        if not mine:
            await self.debts.ensure_food_store()
            await self.debts.purchase(day, FOOD_STORE, shop_description(day), amount, actor.current().label)
            return
        first, extra = mine[0], mine[1:]
        if abs(first.purchase - amount) >= 0.5:
            await self.debts.edit_entry(first.id, amount=amount)
        for e in extra:                                          # dublikat bo'lib qolgan bo'lsa
            await self.debts.delete_entry(e.id)


class FoodMirror:
    """«Прочие расходы» oziq-ovqat yozuvi <-> «Озиқ-овқат» qarz yozuvi (qo'shish / tahrirlash / o'chirish)."""

    def __init__(self, debts) -> None:
        self.debts = debts

    async def _find(self, iso: str, amount: float, description: str = ""):
        found = [e for e in await self.debts.entries(FOOD_STORE, day=date.fromisoformat(iso), limit=10_000)
                 if is_other_mirror(e.description) and abs(e.purchase - float(amount)) < 0.5 and not e.closed_on]
        exact = [e for e in found if plain_description(e.description).strip() == str(description or "").strip()]
        return (exact or found or [None])[0]

    async def added(self, day: date, description: str, amount: float, who: str) -> None:
        await self.debts.ensure_food_store()
        await self.debts.purchase(day, FOOD_STORE, mirror_description(description), float(amount), who)

    async def removed(self, iso: str, amount: float, description: str = "") -> None:
        e = await self._find(iso, amount, description)
        if e is not None:
            await self.debts.delete_entry(e.id)

    async def changed(self, old, new) -> None:
        was, now = is_food_category(old.category), is_food_category(new.category)
        if was and not now:
            await self.removed(old.day.isoformat(), old.amount, old.description)
        elif now and not was:
            await self.added(new.day, new.description, new.amount, new.who)
        elif was and now:
            e = await self._find(old.day.isoformat(), old.amount, old.description)
            if e is None:
                await self.added(new.day, new.description, new.amount, new.who)
            else:
                await self.debts.edit_entry(e.id, amount=float(new.amount),
                                            description=mirror_description(new.description), day=new.day)


def month_bounds(year: int, month: int) -> Tuple[date, date]:
    return date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])


def is_last_day(day: date) -> bool:
    return day.day == calendar.monthrange(day.year, day.month)[1]


def filename(year: int, month: int) -> str:
    return f"Oylik_Oziq_Ovqat_Xarajati_{year}_{month:02d}.pdf"


@dataclass
class FoodMonth:
    year: int
    month: int
    items: List[Dict[str, Any]] = field(default_factory=list)   # date, desc, who, purchase, paid, status
    purchased: float = 0.0
    paid: float = 0.0
    debt: float = 0.0                                            # jami to'lanmagan (joriy) qarz
    last_closed: str = ""


async def collect_month(debts, other, year: int, month: int) -> FoodMonth:
    start, end = month_bounds(year, month)
    s, e = start.isoformat(), end.isoformat()
    fm = FoodMonth(year, month)
    ledger = [x for x in await debts.entries(FOOD_STORE, limit=1_000_000) if s <= x.day <= e]
    seen = set()
    for x in ledger:
        if x.purchase > 0:
            seen.add((x.day, round(x.purchase)))
        status = "closed" if x.closed_on else ("active" if x.purchase > 0 else "payment")
        fm.items.append({"date": x.day, "desc": plain_description(x.description), "who": x.who,
                         "purchase": float(x.purchase), "paid": float(x.paid), "status": status})
    # eski (ko'chirishdan oldingi) «Прочие расходы» oziq-ovqat yozuvlari — ro'yxatda ko'rinadi
    if other is not None:
        try:
            for r in await other.rows(force=True):
                if not (start <= r.day <= end) or not is_food_category(r.category):
                    continue
                if (r.day.isoformat(), round(r.amount)) in seen:
                    continue
                fm.items.append({"date": r.day.isoformat(), "desc": r.description, "who": r.who,
                                 "purchase": float(r.amount), "paid": 0.0, "status": "other"})
        except Exception:
            logger.exception("Oziq-ovqat hisoboti: «Прочие расходы» ni o'qib bo'lmadi")
    fm.items.sort(key=lambda i: (i["date"], -i["purchase"]))
    fm.purchased = sum(i["purchase"] for i in fm.items)
    fm.paid = sum(i["paid"] for i in fm.items)
    bal = await debts.balance(FOOD_STORE)
    fm.debt = max(0.0, float(bal.debt))
    fm.last_closed = bal.last_closed or ""
    return fm


def _money(v: float) -> str:
    return format_uzs(v)


def caption(t: Dict[str, str], lang: str, fm: FoodMonth) -> str:
    return t["fr_caption"].format(month=month_name(lang, fm.month), year=fm.year, n=len(fm.items),
                                  purchased=_money(fm.purchased), paid=_money(fm.paid), debt=_money(fm.debt))


def build_pdf(t: Dict[str, str], lang: str, fm: FoodMonth, tz=None) -> bytes:
    from app.services.reports.executive import Pill, build_exec_pdf

    cur = t.get("fr_cur", "so'm")
    pills = {"active": ("out", t["fr_st_active"]), "closed": ("ok", t["fr_st_closed"]),
             "payment": ("ok", t["fr_st_payment"]), "other": ("low", t["fr_st_other"])}
    rows = []
    for n, i in enumerate(fm.items, 1):
        d = i["date"]
        kind, label = pills.get(i["status"], pills["active"])
        rows.append([n, f"{d[8:10]}.{d[5:7]}.{d[:4]}", i["desc"] or FOOD_CATEGORY, i["who"] or "—",
                     _money(i["purchase"]) if i["purchase"] else "—", _money(i["paid"]) if i["paid"] else "—",
                     Pill(kind, label)])
    total = ["", t["fr_total"], "", "", _money(fm.purchased), _money(fm.paid), ""]
    mname = month_name(lang, fm.month)
    kpis = [(t["fr_kpi_purchased"], f"{_money(fm.purchased)}"), (t["fr_kpi_paid"], f"{_money(fm.paid)}"),
            (t["fr_kpi_debt"], f"{_money(fm.debt)}"), (t["fr_kpi_count"], str(len(fm.items)))]
    sections = [{"heading": t["fr_table"], "headers": [t["fr_col_n"], t["fr_col_date"], t["fr_col_desc"],
                                                       t["fr_col_who"], t["fr_col_purchase"], t["fr_col_paid"],
                                                       t["fr_col_status"]],
                 "rows": rows or [["", "", t["fr_empty"], "", "", "", ""]],
                 "widths": [24, 62, 170, 80, 70, 66, 67], "right_cols": (4, 5), "total": total}]
    note = t["fr_note"].format(debt=_money(fm.debt), cur=cur) + (
        " " + t["fr_last_closed"].format(date=fm.last_closed) if fm.last_closed else "")
    return build_exec_pdf(t["fr_title"].format(month=mname, year=fm.year),
                          t["fr_sub"].format(month=mname, year=fm.year), kpis=kpis, sections=sections, tz=tz,
                          page_fmt=t.get("pdf_page", "Sahifa {n} / {total}"), footer_note=note)


async def send_month_report(bot, repo, debts, other, year: int, month: int, tz=None,
                            extra_chat: Optional[int] = None) -> int:
    """PDF ni Bossga (send_to_bosses — Admin nusxasi bilan) yuboradi; `extra_chat` — tugmani bosgan Admin."""
    from app.services.boss_reports import send_to_bosses

    fm = await collect_month(debts, other, year, month)
    name = filename(year, month)
    from app.services.notify import report_scope
    with report_scope():                            # 📑 hisobot — 🔕 Test rejimida ham yuboriladi
        delivered = await send_to_bosses(
            bot, repo, lambda t, lang: caption(t, lang, fm),
            document=lambda t, lang: (build_pdf(t, lang, fm, tz), name, t["fr_title"].format(
                month=month_name(lang, month), year=year)))
    logger.info("🥗 Oylik oziq-ovqat hisoboti %s yuborildi, bosslar: %d", name, delivered)
    return delivered
