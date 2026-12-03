"""📊 Jonli Dashboard — Telegram Mini App uchun kichik aiohttp server (bot polling bilan bir jarayonda).

Marshrutlar:
    GET /, GET /dashboard     -> app/webapp/dashboard.html (ma'lumotsiz statik sahifa)
    GET /api/dashboard        -> KPI, grafiklar, tanqis tovarlar (JSON)
    GET /healthz              -> "ok"

Xavfsizlik: /api/dashboard faqat Telegram imzolagan `initData` bilan ishlaydi (X-Telegram-Init-Data sarlavhasi,
bot tokeni bilan HMAC-SHA256 tekshiriladi) va faqat bazadagi faol BOSS yoki ADMIN uchun. Sahifaning o'zida
hech qanday maxfiy ma'lumot yo'q.

Tezlik / kvota: har bir (davr, mavsum, siljish) uchun xom ma'lumot TTL keshda saqlanadi (standart 60 s) va bir
vaqtdagi bir xil so'rovlar bitta o'qishga birlashtiriladi. Til faqat yorliqlarni o'zgartiradi, ma'lumot qayta
o'qilmaydi — qayta bosishlar Google Sheets ga umuman murojaat qilmaydi.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple
from urllib.parse import parse_qsl

from aiohttp import web

from app.core.permissions import Role
from app.locales.texts import get_texts, month_name, weekday_short
from app.services.categories import label as cat_label
from app.services.inspect_reports import period_label
from app.services.other_expenses import category_label as other_label
from app.services.food_report import is_mirror, plain_description
from app.services.resolve import FOOD_CATEGORY, FOOD_STORE, is_system_adjustment
from app.utils.periods import SEASONS, TIMEFRAMES, TF_SEASONAL, TF_YEARLY, WINTER, Range, shifted_range

logger = logging.getLogger(__name__)


def outflow_value(amount, qty, unit_price: float) -> float:
    """Расход qatorining qiymati: «Сумма расхода (сум)» (= miqdor × narx) bevosita olinadi; u bo'sh bo'lsagina
    miqdor × birlik narxi. Tayyor summa hech qachon miqdorga qayta ko'paytirilmaydi."""
    if amount:
        return float(amount)
    return float(qty or 0) * float(unit_price or 0)

HTML_PATH = Path(__file__).resolve().parent.parent / "webapp" / "dashboard.html"
CACHE_TTL = 20.0                    # yozuvlardan keyin cache_bus darhol tozalaydi; bu — qo'lda tahrir uchun
INIT_DATA_MAX_AGE = 24 * 3600
MAX_BACK = 60                       # orqaga eng ko'p 60 davr
ALLOWED_ROLES = (Role.BOSS, Role.ADMIN)


# ---------------- Telegram initData tekshiruvi ----------------
def verify_init_data(init_data: str, bot_token: str, max_age: int = INIT_DATA_MAX_AGE,
                     now: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """Telegram WebApp initData imzosini tekshiradi. To'g'ri bo'lsa `user` obyektini, aks holda None qaytaradi.
    https://core.telegram.org/bots/webapps#validating-data-received-via-the-mini-app"""
    if not init_data or not bot_token:
        return None
    try:
        pairs = dict(parse_qsl(init_data, keep_blank_values=True, strict_parsing=True))
    except ValueError:
        return None
    received = pairs.pop("hash", "")
    if not received:
        return None
    check = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
    secret = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    expected = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, received):
        return None
    try:
        auth_date = int(pairs.get("auth_date", "0"))
        user = json.loads(pairs.get("user", "{}"))
    except (ValueError, TypeError):
        return None
    if max_age and (now or time.time()) - auth_date > max_age:
        return None
    return user if isinstance(user, dict) and user.get("id") else None


# ---------------- ma'lumot yig'ish ----------------
@dataclass
class RawData:
    rng: Range
    shop_days: Dict[date, int] = field(default_factory=dict)
    shop_total: Optional[int] = None
    shop_prev: Optional[int] = None
    out_rows: List[Tuple[date, str, float, float]] = field(default_factory=list)   # (kun, tovar, miqdor, qiymat)
    out_prev: float = 0.0
    in_total: float = 0.0
    stock_value: Optional[float] = None
    debt_total: Optional[float] = None                 # 💳 do'konlarga jami qarz
    debt_stores: int = 0
    debt_list: List[Dict[str, Any]] = field(default_factory=list)          # 💳 har bir do'kon
    debt_history: Dict[str, List[Dict[str, Any]]] = field(default_factory=dict)
    debt_credit: float = 0.0                           # davrda qarzga olingan
    debt_paid: float = 0.0                             # davrda to'langan
    in_rows: List[Tuple[date, float]] = field(default_factory=list)         # 📦 ombor xaridlari (kun, summa)
    masters: Dict[str, List[float]] = field(default_factory=dict)          # 👷 usta -> [qiymat, amallar]
    low: List[Dict[str, Any]] = field(default_factory=list)
    units: Dict[str, str] = field(default_factory=dict)
    cats: Dict[str, str] = field(default_factory=dict)          # tovar (casefold) -> kategoriya
    att: Optional[Dict[str, int]] = None
    other_rows: List[Tuple[date, str, float]] = field(default_factory=list)    # 🧾 (kun, kategoriya, summa)
    other_prev: Optional[float] = None
    catalog: List[Any] = field(default_factory=list)            # 🗄 ombor jadvali (qidiruv / tanqis filtri)
    archived: bool = False                                      # 📅 o'tgan yil varag'idan
    today_in: Optional[float] = None                            # 📥 bugungi kirim (so'm)
    today_out: Optional[float] = None                           # 📤 bugungi chiqim (so'm)
    years: List[int] = field(default_factory=list)
    food_credit: float = 0.0                                    # 🥗 davrda qarzga olingan oziq-ovqat
    food_paid: float = 0.0                                      # 🥗 davrda «Озиқ-овқат» ga to'langan
    food_debt: Optional[float] = None                           # 🥗 «Озиқ-овқат» joriy qarzi
    food_entries: List[Dict[str, Any]] = field(default_factory=list)
    food_pending: float = 0.0                                   # 🥗 «Магазин» da bor, qarz jurnalida hali yo'q
    food_today: Optional[float] = None                          # 🥗 bugungi oziq-ovqat xarajati
    out_detail: List[Dict[str, Any]] = field(default_factory=list)   # 📤 sana, tovar, miqdor, usta, summa
    in_detail: List[Dict[str, Any]] = field(default_factory=list)    # 📥 sana, tovar, miqdor, do'kon, summa
    errors: List[str] = field(default_factory=list)
    built_at: float = 0.0


def _n(x: float) -> float:
    return int(x) if float(x).is_integer() else round(x, 2)


class DashboardService:
    def __init__(self, shop, flows, attendance, warehouse, tz, ttl: float = CACHE_TTL) -> None:
        self._shop, self._flows, self._att, self._wh = shop, flows, attendance, warehouse
        self._tz = tz
        self._ttl = ttl
        self._cache: Dict[Tuple, RawData] = {}
        self.debts = None                                  # 💳 SupplierDebtService (main.py)
        self.food = None                                   # 🥗 FoodLedger (main.py)
        self._locks: Dict[Tuple, asyncio.Lock] = {}

    def clear(self) -> None:
        """Har qanday yozishdan keyin (cache_bus): keyingi /dashboard so'rovi yangi raqamlarni hisoblaydi."""
        self._cache.clear()

    def today(self) -> date:
        return datetime.now(self._tz).date()

    def last_days(self, days: int) -> Range:
        """📈 Oxirgi 14 / 30 kun (bugungacha) va undan oldingi xuddi shuncha kun."""
        end = self.today()
        start = end - timedelta(days=days - 1)
        return Range(tf=f"last{days}", start=start, end=end, prev_start=start - timedelta(days=days),
                     prev_end=start - timedelta(days=1))

    def years(self) -> List[int]:
        """Dashboard yil tanlovi: yil varag'i bor yillar + joriy yil."""
        cur = self.today().year
        out = []
        base = getattr(self._wh, "inventory_base", None)
        for y in range(cur - 5, cur):
            try:
                if base and self._wh.year_title(base, y) == f"{base} {y}":
                    out.append(y)
            except Exception:
                pass
        return out + [cur]

    async def raw(self, tf: str, season: int, offset: int, days: int = 0) -> RawData:
        key = (self.today(), tf, season if tf == TF_SEASONAL else 0, offset, days)
        hit = self._cache.get(key)
        if hit is not None and time.monotonic() - hit.built_at < self._ttl:
            return hit
        lock = self._locks.setdefault(key, asyncio.Lock())
        async with lock:                                   # bir vaqtdagi bir xil so'rovlar — bitta o'qish
            hit = self._cache.get(key)
            if hit is not None and time.monotonic() - hit.built_at < self._ttl:
                return hit
            rng = self.last_days(days) if days in (14, 30) else shifted_range(tf, self.today(), season, offset)
            data = await self._build(rng)
            data.built_at = time.monotonic()
            if len(self._cache) > 200:
                self._cache.clear()
            self._cache[key] = data
            return data

    async def _build(self, rng: Range) -> RawData:
        d = RawData(rng=rng)
        catalog = []
        today = self.today()
        d.years = self.years()
        past_year = rng.end.year < today.year and bool(getattr(self._wh, "has_year_tab", lambda y: False)(rng.end.year))
        year_shop: Dict[date, float] = {}
        if not past_year:                                               # 🥗 «Магазин {yil}» — asosiy manba
            try:
                ys = date(today.year, 1, 1)
                st = await self._shop.period_stats(ys, today)
                year_shop = {k: float(v) for k, v in st.per_day.items()}
                if self.food is not None and hasattr(self.food, "pending"):
                    d.food_pending = sum((await self.food.pending(year_shop, ys, today, st.months_missing)).values())
            except Exception:
                logger.warning("Dashboard: «Магазин» kataklarini qarz bilan solishtirib bo'lmadi", exc_info=True)
        try:
            if past_year:                                               # 📅 arxiv yil (yashirin varaqlar)
                catalog = await self._wh.catalog_for_year(rng.end.year)
                d.archived = True
                d.stock_value = sum(p.value or p.stock * p.avg_price for p in catalog)
            else:
                catalog = await self._wh.catalog()                      # 10 s katalog keshi
                d.stock_value = await self._wh.stock_value(fresh=False)
            d.catalog = list(catalog)
            if self.debts is not None:
                try:
                    d.debt_total, d.debt_stores = await self.debts.total_debt()
                    d.debt_list = [{"name": b.store, "debt": round(b.debt), "purchased": round(b.purchased),
                                    "paid": round(b.paid), "last": b.last_day, "last_closed": b.last_closed,
                                    "cycle_purchased": round(b.cycle_purchased), "cycle_paid": round(b.cycle_paid)}
                                   for b in await self.debts.balances(include_closed=True)]
                    d.debt_history = await self.debts.history()
                    d.debt_credit, d.debt_paid = await self.debts.period_totals(rng.start, rng.end)
                    # 🥗 «Озиқ-овқат» — doimiy karta (qarz 0 bo'lsa ham)
                    fk = FOOD_STORE.casefold()
                    food = next((x for x in d.debt_list if x["name"].casefold() == fk), None)
                    if food is None:
                        food = {"name": FOOD_STORE, "debt": 0, "purchased": 0, "paid": 0, "last": "",
                                "last_closed": "", "cycle_purchased": 0, "cycle_paid": 0}
                        d.debt_list.append(food)
                    for x in d.debt_list:
                        x["food"] = x["name"].casefold() == fk
                    if abs(d.food_pending) > 0.5:          # 🥗 varaqdagi hali ko'chirilmagan kataklar — darhol
                        food["debt"] = round(food["debt"] + d.food_pending)
                        food["purchased"] = round(food["purchased"] + d.food_pending)
                        d.debt_total = (d.debt_total or 0) + d.food_pending
                        if food["debt"] > 0.5 and d.food_pending > 0 and food["debt"] - d.food_pending <= 0.5:
                            d.debt_stores = (d.debt_stores or 0) + 1
                    d.food_debt = float(food["debt"])
                    s, e = rng.start.isoformat(), rng.end.isoformat()
                    for en in await self.debts.entries(FOOD_STORE, limit=100000):
                        if (en.day == today.isoformat() and en.purchase > 0 and not is_mirror(en.description)
                                and not past_year):        # 🥗 bugun to'g'ridan-to'g'ri qarzga olingan
                            d.food_today = (d.food_today or 0.0) + en.purchase
                        if s <= en.day <= e:
                            d.food_paid += en.paid
                            if en.purchase > 0 and is_mirror(en.description):
                                continue                # «Прочие расходы» qatori allaqachon sanalgan
                            d.food_credit += en.purchase
                            d.food_entries.append({"date": en.day, "kind": "debt", "desc": en.description,
                                                   "amount": round(en.purchase or -en.paid), "who": en.who})
                except Exception:
                    logger.exception("Dashboard: qarzlarni o'qib bo'lmadi")
                    d.errors.append("debts")
            d.units = {p.name.casefold(): p.unit for p in catalog}
            d.cats = {p.name.casefold(): p.category for p in catalog}
            d.low = [{"name": p.name, "stock": _n(p.stock), "min": _n(p.min_stock), "unit": p.unit,
                      "pct": max(0, min(100, round(p.stock * 100 / p.min_stock))) if p.min_stock else 0}
                     for p in sorted((p for p in catalog if p.is_low), key=lambda p: p.stock / (p.min_stock or 1))]
        except Exception:
            logger.exception("Dashboard: katalogni o'qib bo'lmadi")
            d.errors.append("stock")
        avg = {p.name.casefold(): p.avg_price for p in catalog}

        try:
            cur = await self._shop.period_stats(rng.start, rng.end)
            prev = await self._shop.period_stats(rng.prev_start, rng.prev_end)
            d.shop_days, d.shop_total = dict(cur.per_day), cur.total
            d.shop_prev = prev.total if prev.per_day else None
        except Exception:
            logger.exception("Dashboard: do'kon xarajatini o'qib bo'lmadi")
            d.errors.append("shop")

        def value(r) -> float:
            """MATERIAL SARFI: qatorning «Сумма расхода» si (u allaqachon miqdor × narx) — qayta ko'paytirilmaydi.
            Faqat summa bo'sh bo'lsa: miqdor × o'rtacha narx."""
            return outflow_value(r.amount, r.qty, avg.get(r.label.strip().casefold(), 0.0))

        try:
            for r in await self._flows.rows("outflow", rng.start, rng.end):
                d.out_rows.append((date.fromisoformat(r.day), r.label.strip() or "—", float(r.qty or 0), value(r)))
            d.out_prev = sum(value(r) for r in await self._flows.rows("outflow", rng.prev_start, rng.prev_end))
            for r in await self._flows.rows("inflow", rng.start, rng.end):
                d.in_rows.append((date.fromisoformat(r.day), float(r.amount or 0)))
            d.in_total = sum(a for _d, a in d.in_rows)
        except Exception:
            logger.exception("Dashboard: kirim/chiqim tarixini o'qib bo'lmadi")
            d.errors.append("flows")

        try:
            if rng.start == rng.end and rng.start.weekday() == 6:
                d.att = None                                         # yakshanba
            else:
                st = await self._att.period_stats(rng.start, rng.end)
                came = sum(w.came for w in st.workers)
                excused = sum(w.excused for w in st.workers)
                absent = sum(w.absent for w in st.workers)
                total = came + excused + absent
                d.att = {"rate": round(came * 100 / total) if total else 0, "came": came, "excused": excused,
                         "absent": absent, "recorded": st.recorded_days, "work": st.work_days,
                         "workers": len(st.workers)}
        except Exception:
            logger.exception("Dashboard: davomatni o'qib bo'lmadi")
            d.errors.append("att")

        if not past_year and self._flows is not None:            # 📥 / 📤 bugun (kun yopilishidan oldin ham)
            try:
                deltas = await self._flows.preview(today)
                stored = await self._flows.summary(today, today)
                for key, attr in (("inflow", "today_in"), ("outflow", "today_out")):
                    dl, st = deltas.get(key), stored.get(key)
                    live = sum(float(r.amount or 0) for r in (dl.new_rows if dl else []))
                    setattr(d, attr, max(live, float(st.amount) if st else 0.0))
            except Exception:
                logger.warning("Dashboard: bugungi kirim / chiqimni o'qib bo'lmadi", exc_info=True)
        try:                                                  # 👷 ustalar bo'yicha material sarfi
            entries = (await self._wh._sheets.run(self._wh._entries_sync, "out",
                                                  self._wh.year_title(self._wh.outflow_base, rng.end.year))
                       if past_year and hasattr(self._wh, "outflow_base") else await self._wh.all_entries("out"))
            for e in entries:
                if e.day is None or not (rng.start <= e.day <= rng.end):
                    continue
                who = (e.party or "").strip() or "—"
                if is_system_adjustment(who):
                    continue                            # ⚖️ qoldiqni to'g'rilash — usta emas
                v = float(e.total) if e.total else float(e.qty or 0) * avg.get(e.name.strip().casefold(), 0.0)
                d.out_detail.append({"date": e.day.isoformat(), "name": e.name, "qty": _n(e.qty), "who": who,
                                     "amount": round(v), "purpose": e.purpose})
                agg = d.masters.setdefault(who, [0.0, 0.0])
                agg[0] += v
                agg[1] += 1
        except Exception:
            logger.exception("Dashboard: ustalar sarfini o'qib bo'lmadi")
            d.errors.append("masters")
        try:                                                  # 📥 kirim qatorlari (drill-down)
            entries = (await self._wh._sheets.run(self._wh._entries_sync, "in",
                                                  self._wh.year_title(self._wh.inflow_base, rng.end.year))
                       if past_year and hasattr(self._wh, "inflow_base") else await self._wh.all_entries("in"))
            for e in entries:
                if e.day is None or not (rng.start <= e.day <= rng.end):
                    continue
                d.in_detail.append({"date": e.day.isoformat(), "name": e.name, "qty": _n(e.qty),
                                    "who": (e.party or "").strip() or "—",
                                    "amount": round(e.total if e.total else (e.qty or 0) * (e.price or 0))})
        except Exception:
            logger.warning("Dashboard: kirim qatorlarini o'qib bo'lmadi", exc_info=True)
        d.out_detail.sort(key=lambda x: x["date"], reverse=True)
        d.in_detail.sort(key=lambda x: x["date"], reverse=True)

        other = getattr(self._wh, "other", None)              # 🧾 Boshqa xarajatlar («Прочие расходы»)
        if other is not None:
            try:
                cur = await other.summary(rng.start, rng.end)
                d.other_rows = [(r.day, r.category, r.amount) for r in cur.rows]
                d.other_prev = (await other.summary(rng.prev_start, rng.prev_end)).total
            except Exception:
                logger.exception("Dashboard: boshqa xarajatlarni o'qib bo'lmadi")
                d.errors.append("other")
        if not past_year:                       # 🥗 BUGUN: «Магазин» katagi + «Прочие расходы» oziq-ovqat + qarz
            try:
                from app.services.food_report import is_food_category
                today_other = 0.0
                if other is not None:
                    today_other = sum(r.amount for r in (await other.summary(today, today)).rows
                                      if is_food_category(r.category))
                d.food_today = year_shop.get(today, 0.0) + today_other + (d.food_today or 0.0)
            except Exception:
                logger.warning("Dashboard: bugungi oziq-ovqat xarajatini hisoblab bo'lmadi", exc_info=True)
        return d

    # ---------------- JSON (tilga qarab yorliqlar) ----------------
    def render(self, d: RawData, lang: str, offset: int) -> Dict[str, Any]:
        t = get_texts(lang)
        rng = d.rng
        label = re.sub(r"<[^>]+>", "", period_label(t, lang, rng))

        # vaqt qatori: d / w / m — kunlar, s / y — oylar
        by_month = rng.tf in (TF_SEASONAL, TF_YEARLY)
        buckets: Dict[Any, List[float]] = {}
        order: List[Any] = []
        day = rng.start
        while day <= rng.end:
            k = (day.year, day.month) if by_month else day
            if k not in buckets:
                buckets[k] = [0.0, 0.0, 0.0, 0.0]
                order.append(k)
            day += timedelta(days=1)
        for day, amount in d.shop_days.items():
            k = (day.year, day.month) if by_month else day
            if k in buckets:
                buckets[k][0] += amount
        for day, _cat, amount in d.other_rows:
            k = (day.year, day.month) if by_month else day
            if k in buckets:
                buckets[k][2] += amount
        for day, _name, _q, v in d.out_rows:
            k = (day.year, day.month) if by_month else day
            if k in buckets:
                buckets[k][1] += v
        for day, amount in d.in_rows:                    # 📦 ombor xaridlari
            k = (day.year, day.month) if by_month else day
            if k in buckets:
                buckets[k][3] += amount
        if by_month:
            labels = [month_name(lang, m)[:3] for _y, m in order]
        else:
            labels = [f"{k.day:02d}.{k.month:02d} {weekday_short(lang, k.weekday())}" for k in order]

        # kategoriya va eng ko'p sarflangan tovarlar
        other = "Прочее" if lang == "ru" else ("Бошқа" if lang == "cyrl" else "Boshqa")
        cats: Dict[str, float] = {}
        items: Dict[str, List[float]] = {}
        names: Dict[str, str] = {}
        for _day, name, qty, v in d.out_rows:
            key = name.casefold()
            cat = d.cats.get(key) or ""
            cats[cat_label(cat, lang) if cat else other] = cats.get(cat_label(cat, lang) if cat else other, 0.0) + v
            agg = items.setdefault(key, [0.0, 0.0])
            agg[0] += qty
            agg[1] += v
            names.setdefault(key, name)
        consumption = sum(v for *_x, v in d.out_rows)

        def delta(cur: Optional[float], prev: Optional[float]) -> Optional[float]:
            if cur is None or not prev:
                return None
            return round((cur - prev) * 100 / prev, 1)

        top = sorted(items.items(), key=lambda kv: (-kv[1][1], -kv[1][0]))[:7]
        other_cats: Dict[str, float] = {}
        for _day, cat, amount in d.other_rows:
            other_cats[cat or "—"] = other_cats.get(cat or "—", 0.0) + amount
        other_total = sum(a for *_x, a in d.other_rows) if "other" not in d.errors and getattr(
            self._wh, "other", None) is not None else None
        from app.services.i18n_names import localize_product_name, localize_unit
        cap: Dict[str, float] = {}
        warehouse = []
        for p in d.catalog:
            value = p.value or p.stock * p.avg_price
            label_c = cat_label(p.category, lang) if p.category else other
            if value > 0:
                cap[label_c] = cap.get(label_c, 0.0) + value
            warehouse.append({"name": localize_product_name(p.name, lang), "cat": label_c,
                              "unit": localize_unit(p.unit, lang), "stock": _n(p.stock), "min": _n(p.min_stock),
                              "price": round(p.avg_price or 0), "value": round(value), "low": bool(p.is_low)})
        warehouse.sort(key=lambda x: (not x["low"], -x["value"]))
        # 🥗 Oziq-ovqat xarajati = kundalik (do'kon) xarajat + «Прочие расходы» oziq-ovqat + qarzga olingan oziq-ovqat
        fcat = FOOD_CATEGORY.casefold()
        from app.services.food_report import is_food_category
        food_other = [(dy, a) for dy, c, a in d.other_rows if is_food_category(c or "")]
        food_items = [dict(x, kind_label=t.get("dash_food_debt", "💳"), desc=plain_description(x["desc"]))
                      for x in d.food_entries]
        food_items += [{"date": dy.isoformat(), "kind": "other", "kind_label": t.get("dash_food_other", "🧾"),
                        "desc": other_label(FOOD_CATEGORY, lang), "amount": round(a), "who": ""} for dy, a in food_other]
        food_items += [{"date": dy.isoformat(), "kind": "shop", "kind_label": t.get("dash_food_daily", "🏪"),
                        "desc": "", "amount": round(a), "who": ""} for dy, a in d.shop_days.items() if a]
        food_items.sort(key=lambda x: x["date"], reverse=True)
        food_total = (d.shop_total or 0) + sum(a for _d, a in food_other) + d.food_credit
        food_series = [round(buckets[k][0]) for k in order]
        for dy, a in food_other:
            k = (dy.year, dy.month) if by_month else dy
            if k in buckets:
                food_series[order.index(k)] += round(a)
        for x in d.food_entries:
            dy = date.fromisoformat(x["date"])
            k = (dy.year, dy.month) if by_month else dy
            if k in buckets and x["amount"] > 0:
                food_series[order.index(k)] += x["amount"]

        def detail(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
            return [dict(r, name=localize_product_name(r["name"], lang),
                         unit=localize_unit(d.units.get(r["name"].casefold(), ""), lang)) for r in rows[:500]]
        if rng.tf.startswith("last"):
            label = t["dash_last_days"].format(n=(rng.end - rng.start).days + 1)
        return {
            "ok": True,
            "tf": rng.tf, "season": rng.season if rng.season is not None else WINTER, "offset": offset,
            "can_next": offset < 0, "can_prev": offset > -MAX_BACK,
            "label": label,
            "range": {"start": rng.start.isoformat(), "end": rng.end.isoformat(),
                      "prev_start": rng.prev_start.isoformat(), "prev_end": rng.prev_end.isoformat()},
            "kpi": {
                "shop": {"value": d.shop_total, "prev": d.shop_prev, "delta": delta(d.shop_total, d.shop_prev)},
                # 🥗 asosiy qiymat — to'lanmagan (🔴 Активный долг) oziq-ovqat qarzi; spent — davr xarajati
                "food": {"value": round(d.food_debt or 0), "spent": round(food_total), "paid": round(d.food_paid),
                         "daily": d.shop_total or 0,
                         "today": round(d.food_today) if d.food_today is not None else None,
                         "pending": round(d.food_pending),
                         "other": round(sum(a for _d, a in food_other)), "credit": round(d.food_credit),
                         "debt": round(d.food_debt) if d.food_debt is not None else None,
                         "delta": delta(d.shop_total, d.shop_prev)},
                "stock_value": round(d.stock_value) if d.stock_value is not None else None,
                "consumption": {"value": round(consumption), "prev": round(d.out_prev),
                                "delta": delta(consumption, d.out_prev)},
                "inflow": round(d.in_total),
                "other": {"value": round(other_total) if other_total is not None else None,
                          "prev": round(d.other_prev) if d.other_prev is not None else None,
                          "delta": delta(other_total, d.other_prev), "count": len(d.other_rows)},
                "attendance": d.att,
                "debt": {"value": round(d.debt_total) if d.debt_total is not None else None,
                         "stores": d.debt_stores},
            },
            "series": {"labels": labels, "shop": [round(b[0]) for b in (buckets[k] for k in order)],
                       "outflow": [round(b[1]) for b in (buckets[k] for k in order)],
                       "other": [round(b[2]) for b in (buckets[k] for k in order)],
                       "inflow": [round(b[3]) for b in (buckets[k] for k in order)], "food": food_series},
            "food_items": food_items[:400],
            "out_detail": detail(d.out_detail),
            "in_detail": detail(d.in_detail),
            # 💳 Do'konlar qarzi (har bir do'kon + drill-down tarixi)
            "debts": {"total": round(d.debt_total) if d.debt_total is not None else None,
                      "stores_count": d.debt_stores, "period_credit": round(d.debt_credit),
                      "period_paid": round(d.debt_paid),
                      "stores": [dict(x, label=other_label(FOOD_CATEGORY, lang) if x.get("food") else x["name"])
                                 for x in d.debt_list],
                      "history": {k: [dict(r, purchase=round(r["purchase"]), paid=round(r["paid"]),
                                           desc=plain_description(r.get("desc", ""))) for r in v]
                                  for k, v in d.debt_history.items()}},
            # 💰 Biznes balansi: sof ombor kapitali = ombor qiymati − do'konlar qarzi
            "capital": {"stock_value": round(d.stock_value) if d.stock_value is not None else None,
                        "debt": round(d.debt_total or 0),
                        "net": round(d.stock_value - (d.debt_total or 0)) if d.stock_value is not None else None,
                        "outflow_total": round((d.shop_total or 0) + (other_total or 0) + d.in_total)},
            "top5": [{"name": names[k], "qty": _n(q), "unit": d.units.get(k, ""), "value": round(v)}
                     for k, (q, v) in top[:5]],
            "top5_qty": [{"name": names[k], "qty": _n(q), "unit": d.units.get(k, ""), "value": round(v)}
                         for k, (q, v) in sorted(items.items(), key=lambda kv: (-kv[1][0], -kv[1][1]))[:5]],
            "masters": [{"name": k, "value": round(v), "count": int(c)}
                        for k, (v, c) in sorted(d.masters.items(), key=lambda kv: -kv[1][0])[:15] if v > 0 or c],
            "categories": [{"name": k, "value": round(v)} for k, v in sorted(cats.items(), key=lambda kv: -kv[1])
                           if v > 0],
            "top": [{"name": names[k], "qty": _n(q), "unit": d.units.get(k, ""), "value": round(v)}
                    for k, (q, v) in top],
            "low": d.low[:30],
            "low_count": len(d.low),
            "other_categories": [{"name": other_label(c, lang), "value": round(v)} for c, v in
                                 sorted(other_cats.items(), key=lambda kv: -kv[1]) if v > 0],
            "warehouse": warehouse[:400],
            "warehouse_count": len(warehouse),
            "capital_categories": [{"name": k, "value": round(v)} for k, v in sorted(cap.items(), key=lambda kv: -kv[1])],
            "today": {"inflow": round(d.today_in) if d.today_in is not None else None,
                      "outflow": round(d.today_out) if d.today_out is not None else None},
            "year": rng.end.year, "years": d.years, "archived": d.archived, "days": (
                (rng.end - rng.start).days + 1 if rng.tf.startswith("last") else 0),
            "errors": d.errors,
            "generated_at": datetime.now(self._tz).strftime("%H:%M"),
        }


# ---------------- aiohttp ilovasi ----------------
LANGS = ("uz", "cyrl", "ru")


def pick_lang(query_lang: Optional[str], user_lang: Optional[str]) -> str:
    """?lang= (Dashboard tilini almashtirish tugmasi) > botdagi til (SQLite) > uz."""
    for v in (query_lang, user_lang):
        if v in LANGS:
            return v
    return "uz"


Authorizer = Callable[[web.Request], Awaitable[Optional[str]]]     # None — ruxsat; aks holda xato kodi


def make_authorizer(bot_token: str, repo) -> Authorizer:
    async def authorize(request: web.Request) -> Optional[str]:
        user = verify_init_data(request.headers.get("X-Telegram-Init-Data", ""), bot_token)
        if user is None:
            return "unauthorized"
        db_user = await repo.get(int(user["id"]))
        if db_user is None or not db_user.is_active or db_user.role not in ALLOWED_ROLES:
            return "forbidden"
        request["user_lang"] = db_user.lang          # 🌐 Dashboard tili = botdagi til (SQLite)
        return None
    return authorize


def create_app(service: DashboardService, authorize: Authorizer) -> web.Application:
    async def page(_request: web.Request) -> web.StreamResponse:
        return web.FileResponse(HTML_PATH, headers={"Cache-Control": "no-cache"})

    async def api(request: web.Request) -> web.Response:
        error = await authorize(request)
        if error:
            return web.json_response({"ok": False, "error": error}, status=401 if error == "unauthorized" else 403)
        q = request.query
        tf = q.get("tf", "w")
        tf = tf if tf in TIMEFRAMES else "w"
        try:
            season = int(q.get("season", WINTER))
            offset = int(q.get("offset", "0"))
            days = int(q.get("days", "0") or 0)
        except ValueError:
            return web.json_response({"ok": False, "error": "bad_request"}, status=400)
        season = season if season in SEASONS else WINTER
        offset = max(-MAX_BACK, min(0, offset))
        lang = pick_lang(q.get("lang"), request.get("user_lang"))
        started = time.perf_counter()
        from app.services import sheet_sync
        await sheet_sync.ensure_fresh()                  # 🔄 Dashboard so'rovidan oldin (5 s TTL)
        data = await service.raw(tf, season, offset, days if days in (14, 30) else 0)
        payload = service.render(data, lang, offset)
        payload["lang"] = lang
        payload["ms"] = round((time.perf_counter() - started) * 1000, 1)
        return web.json_response(payload, headers={"Cache-Control": "no-store"})

    async def health(_request: web.Request) -> web.Response:
        return web.Response(text="ok")

    app = web.Application()
    app.router.add_get("/", page)
    app.router.add_get("/dashboard", page)
    app.router.add_get("/api/dashboard", api)
    app.router.add_get("/healthz", health)
    return app


class WebServer:
    """main.py: polling bilan birga ishga tushadi va to'xtatilganda toza yopiladi."""

    def __init__(self, app: web.Application, host: str, port: int) -> None:
        self._app, self._host, self._port = app, host, port
        self._runner: Optional[web.AppRunner] = None

    async def start(self) -> None:
        self._runner = web.AppRunner(self._app, access_log=None)
        await self._runner.setup()
        await web.TCPSite(self._runner, self._host, self._port).start()
        logger.info("Jonli Dashboard serveri ishga tushdi: http://%s:%d/dashboard", self._host, self._port)

    async def stop(self) -> None:
        if self._runner is not None:
            await self._runner.cleanup()
            self._runner = None
            logger.info("Jonli Dashboard serveri to'xtatildi")
