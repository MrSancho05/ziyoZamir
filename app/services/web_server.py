"""📊 Jonli Dashboard — Telegram Mini App uchun kichik aiohttp server (bot polling bilan bir jarayonda).

Marshrutlar:
    GET  /, GET /dashboard    -> app/webapp/dashboard.html (ma'lumotsiz statik sahifa)
    GET  /api/dashboard       -> KPI, grafiklar, ombor, qarzlar, davomat (JSON; rolga qarab qisqartiriladi)
    GET  /api/options         -> ➕ tezkor kiritish uchun ro'yxatlar (mahsulotlar, do'konlar, ustalar, kategoriyalar)
    POST /api/entry           -> ➕ 📥 Kirim / 📤 Chiqim / 🥗 Oziq-ovqat / 🏪 Do'kon qarzi / 💸 Boshqa / ✅ Qarz yopish
    GET  /api/report          -> 📊 Premium PDF / Excel CSV (fayl yoki botdan chatga)
    GET  /api/store_report    -> 🏪 do'kon (yoki barcha faol do'konlar) bo'yicha davrli xarajat hisoboti (d/w/m/s/y)
    GET  /healthz             -> {"status": "ok", "service": "ziyo_dashboard"} (autentifikatsiyasiz, tunnel nazorati)

Xavfsizlik: /api/* faqat Telegram imzolagan `initData` bilan ishlaydi (X-Telegram-Init-Data sarlavhasi yoki
fayl yuklash uchun `?auth=`; bot tokeni bilan HMAC-SHA256 tekshiriladi) va faqat bazadagi faol BOSS, ADMIN yoki
SKLAD nazoratchisi uchun. Sklad qarz / xarajat raqamlarini ko'rmaydi (VIEW_DEBTS / VIEW_EXPENSES). Yozuvlar
botdagi «✅ Tasdiqlash» bilan AYNAN bir xil yo'ldan o'tadi (`ai_confirm.execute`): ruxsatlar, Sheets chegaralari,
kunlik hisob, Boss xabari, audit va keshlar. Sahifaning o'zida hech qanday maxfiy ma'lumot yo'q.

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
FRESH_WAIT = 3.0                    # Dashboard javobi Sheets sinxron tekshiruvini ko'pi bilan shuncha kutadi
_BG_TASKS: set = set()


async def _fresh_bounded(wait: float = None) -> None:
    """`sheet_sync.ensure_fresh()` — sekin Google Sheets o'qishi Dashboard javobini to'xtatmasin: `wait` soniyadan
    keyin javob qaytadi, tekshiruv fonda tugaydi (natijasi keyingi so'rovda ko'rinadi). Xato — jim."""
    from app.services import sheet_sync
    task = asyncio.ensure_future(sheet_sync.ensure_fresh())
    _BG_TASKS.add(task)
    task.add_done_callback(_BG_TASKS.discard)
    try:
        await asyncio.wait_for(asyncio.shield(task), timeout=FRESH_WAIT if wait is None else wait)
    except asyncio.TimeoutError:
        pass
    except Exception:
        logger.warning("Sheets sinxron tekshiruvi bajarilmadi", exc_info=True)


OTHER_KEY = "_other"                # 🍩 «Boshqa»: kategoriyasi aniqlanmagan qatorlar (barchasi drill-down da)
CACHE_TTL = 20.0                    # yozuvlardan keyin cache_bus darhol tozalaydi; bu — qo'lda tahrir uchun
INIT_DATA_MAX_AGE = 24 * 3600
MAX_BACK = 60                       # orqaga eng ko'p 60 davr
ALLOWED_ROLES = (Role.BOSS, Role.ADMIN, Role.STOREKEEPER)
ENTRY_KINDS = ("inflow", "outflow", "food", "debt_purchase", "other", "debt_pay")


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
    food_month_debt: Dict[str, List[float]] = field(default_factory=dict)   # 🥗 "YYYY-MM" -> [xarid, qoplangan]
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


def food_month_debt(entries, pending: float = 0.0, today: Optional[date] = None) -> Dict[str, List[float]]:
    """🥗 «Озиқ-овқат» qarz jurnali -> {"YYYY-MM": [xarid, qoplangan]}. Yopilgan sikl xaridlari — to'liq qoplangan;
    joriy sikl — debt_months.allocate (oyga atalgan to'lov avval o'sha oyga, qolgani FIFO). To'lov qatorlari
    hech qachon xarajat / qarz summasiga qo'shilmaydi. `pending` — varaqda hali ko'chirilmagan kataklar (bu oy)."""
    from app.services.debt_months import allocate
    entries = list(entries)
    covered = allocate([e for e in entries if not e.closed_on])
    out: Dict[str, List[float]] = {}
    for e in entries:
        if e.purchase > 0:
            m = out.setdefault(str(e.day)[:7], [0.0, 0.0])
            m[0] += e.purchase
            m[1] += e.purchase if e.closed_on else min(e.purchase, covered.get(e.id, 0.0))
    if abs(pending) > 0.5 and today is not None:
        m = out.setdefault(today.isoformat()[:7], [0.0, 0.0])
        m[0] += pending
    return out


def build_food_months(items: List[Dict[str, Any]], debt: Dict[str, List[float]], rng: Range) -> List[Dict[str, Any]]:
    """📅 Oylar kesimida: har oy uchun Jami xarajat, To'langan, Qolgan aktiv qarz va holat.
    status: settled (✅ To'langan, Yopilgan) | partial (⏳ Qisman) | unpaid (🔴 To'lanmagan, Faol qarz).
    To'lov qatorlari (manfiy summa) jami xarajatga ham, qarzga ham QO'SHILMAYDI."""
    spent: Dict[str, float] = {}
    for x in items:
        if x.get("payment") or (x.get("amount") or 0) <= 0:
            continue
        spent[str(x["date"])[:7]] = spent.get(str(x["date"])[:7], 0.0) + float(x["amount"])
    lo, hi = rng.start.isoformat()[:7], rng.end.isoformat()[:7]
    keys = set(spent) | {k for k in debt if lo <= k <= hi}
    out = []
    for k in sorted(keys, reverse=True):
        purchased, covered = debt.get(k, [0.0, 0.0])
        total = max(spent.get(k, 0.0), purchased)
        outstanding = min(max(0.0, purchased - covered), total)
        paid = max(0.0, total - outstanding)
        if total <= 0.5:
            continue
        status = "settled" if outstanding <= 0.5 else ("partial" if paid > 0.5 else "unpaid")
        out.append({"ym": k, "total": round(total), "paid": round(paid), "outstanding": round(outstanding),
                    "status": status})
    return out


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
        self.ops: Optional["EntryService"] = None          # ➕ Dashboard ichidan kiritish (main.py)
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
        if hit is not None and lock.locked():
            return hit                                     # ⚡ boshqa so'rov qayta qurmoqda — eski nusxa darhol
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
                    food_all = await self.debts.entries(FOOD_STORE, limit=100000)
                    d.food_month_debt = food_month_debt(food_all, d.food_pending, today)
                    for en in food_all:
                        if (en.day == today.isoformat() and en.purchase > 0 and not is_mirror(en.description)
                                and not past_year):        # 🥗 bugun to'g'ridan-to'g'ri qarzga olingan
                            d.food_today = (d.food_today or 0.0) + en.purchase
                        if s <= en.day <= e:
                            d.food_paid += en.paid
                            if en.purchase > 0 and is_mirror(en.description):
                                continue                # «Прочие расходы» qatori allaqachon sanalgan
                            d.food_credit += en.purchase
                            d.food_entries.append({"date": en.day, "kind": "debt", "desc": en.description,
                                                   "amount": round(en.purchase or -en.paid), "who": en.who,
                                                   "payment": en.purchase <= 0})   # ✅ to'lov — qarzga QO'SHILMAYDI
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
    def outflow_breakdown(self, d: RawData, lang: str) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        """🍩 «Sarf tuzilmasi» ning YAGONA manbasi: (har bir chiqim qatori, kategoriyalar).

        Grafik segmenti ham, uni bosgandagi ro'yxat ham shu qatorlardan olinadi: har bir segment summasi =
        uning qatorlari `amount` yig'indisi (butun so'mlarda), qatorlar soni = `count`. Kategoriya aniqlash:
        1) katalogdagi «Категория» (nom aynan / yozuvdan qat'i nazar), 2) avto-kategoriya (o'xshash mahsulotlar va
        kalit so'zlar — mahsulotlar menyusidagi bilan bir xil), 3) faqat qolganlari — «Boshqa»."""
        from app.services.categories import suggest
        from app.utils.formatting import format_qty
        from app.services.i18n_names import localize_product_name, localize_unit
        from app.services.search import normalize
        other = "Прочее" if lang == "ru" else ("Бошқа" if lang == "cyrl" else "Boshqa")
        by_norm: Dict[str, str] = {}
        pairs = []
        for p in d.catalog:
            cat = (p.category or "").strip()
            if cat:
                by_norm.setdefault(normalize(p.name).replace(" ", ""), cat)
                pairs.append((p.name, cat))
        resolved: Dict[str, str] = {}

        def category(name: str) -> str:
            key = name.strip().casefold()
            if key not in resolved:
                cat = (d.cats.get(key) or "").strip() or by_norm.get(normalize(name).replace(" ", ""), "")
                resolved[key] = cat or (suggest(name, pairs) or "")
            return resolved[key]
        who: Dict[Tuple[str, str], List[str]] = {}
        for r in d.out_detail:                       # 👷 usta / maqsad — «Расход» varag'idagi qatorlardan
            names = who.setdefault((r["date"], r["name"].strip().casefold()), [])
            if r.get("who") and r["who"] != "—" and r["who"] not in names:
                names.append(r["who"])
        source = str(getattr(self._wh, "outflow_tab", "") or "Расход")
        items: List[Dict[str, Any]] = []
        totals: Dict[str, List[Any]] = {}
        for day, name, qty, v in d.out_rows:
            cat = category(name)
            ckey = cat or OTHER_KEY
            label_ = cat_label(cat, lang) if cat else other
            amount = int(round(v))
            iso = day.isoformat()
            items.append({"date": iso, "name": localize_product_name(name, lang), "raw": name, "qty": format_qty(qty),
                          "unit": localize_unit(d.units.get(name.strip().casefold(), ""), lang),
                          "amount": amount, "cat": ckey, "cat_label": label_, "source": source,
                          "who": ", ".join(who.get((iso, name.strip().casefold()), []))})
            agg = totals.setdefault(ckey, [label_, 0, 0])
            agg[1] += amount
            agg[2] += 1
        items.sort(key=lambda x: (x["date"], x["amount"]), reverse=True)
        cats = [{"key": k, "name": lbl, "value": v, "count": n}
                for k, (lbl, v, n) in sorted(totals.items(), key=lambda kv: -kv[1][1]) if v > 0]
        return items, cats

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
        items: Dict[str, List[float]] = {}
        names: Dict[str, str] = {}
        _out_items, out_cats = self.outflow_breakdown(d, lang)     # 🍩 grafik va drill-down — bitta manba
        for _day, name, qty, v in d.out_rows:
            key = name.casefold()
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
            warehouse.append({"key": p.name, "name": localize_product_name(p.name, lang), "cat": label_c,
                              "unit": localize_unit(p.unit, lang), "stock": _n(p.stock), "min": _n(p.min_stock),
                              "price": round(p.avg_price or 0), "value": round(value), "low": bool(p.is_low)})
        warehouse.sort(key=lambda x: (not x["low"], -x["value"]))
        # 🥗 Oziq-ovqat xarajati = kundalik (do'kon) xarajat + «Прочие расходы» oziq-ovqat + qarzga olingan oziq-ovqat
        fcat = FOOD_CATEGORY.casefold()
        from app.services.food_report import is_food_category
        food_other = [(dy, a) for dy, c, a in d.other_rows if is_food_category(c or "")]
        food_items = [dict(x, kind_label=t.get("dash_food_debt", "💳"), desc=plain_description(x["desc"], lang))
                      for x in d.food_entries]
        food_items += [{"date": dy.isoformat(), "kind": "other", "kind_label": t.get("dash_food_other", "🧾"),
                        "desc": other_label(FOOD_CATEGORY, lang), "amount": round(a), "who": ""} for dy, a in food_other]
        food_items += [{"date": dy.isoformat(), "kind": "shop", "kind_label": t.get("dash_food_daily", "🏪"),
                        "desc": "", "amount": round(a), "who": ""} for dy, a in d.shop_days.items() if a]
        food_items.sort(key=lambda x: x["date"], reverse=True)
        food_months = build_food_months(food_items, d.food_month_debt, d.rng)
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
            "food_months": food_months,
            "out_detail": detail(d.out_detail),
            "in_detail": detail(d.in_detail),
            # 💳 Do'konlar qarzi (har bir do'kon + drill-down tarixi)
            "debts": {"total": round(d.debt_total) if d.debt_total is not None else None,
                      "stores_count": d.debt_stores, "period_credit": round(d.debt_credit),
                      "period_paid": round(d.debt_paid),
                      "stores": [dict(x, label=other_label(FOOD_CATEGORY, lang) if x.get("food") else x["name"])
                                 for x in d.debt_list],
                      "history": {k: [dict(r, purchase=round(r["purchase"]), paid=round(r["paid"]),
                                           desc=plain_description(r.get("desc", ""), lang)) for r in v]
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
            "categories": out_cats,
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
        raw = request.headers.get("X-Telegram-Init-Data", "") or request.query.get("auth", "")
        user = verify_init_data(raw, bot_token)
        if user is None:
            return "unauthorized"
        db_user = await repo.get(int(user["id"]))
        if db_user is None or not db_user.is_active or db_user.role not in ALLOWED_ROLES:
            return "forbidden"
        request["user_lang"] = db_user.lang          # 🌐 Dashboard tili = botdagi til (SQLite)
        request["user"] = db_user                    # 👤 rol (qisqartirish) va ➕ yozuvlar uchun
        return None
    return authorize


# ---------------- 🎭 rolga qarab: imkoniyatlar va qisqartirish ----------------
def _has(role, perm_name: str) -> bool:
    from app.core.permissions import Permission, has_permission
    return role is not None and has_permission(role, Permission(perm_name))


def capabilities(user) -> Dict[str, Any]:
    """Frontend: qaysi bo'lim / tezkor amal ko'rinadi. Haqiqiy tekshiruv baribir serverda (`ai_confirm.allowed`)."""
    role = getattr(user, "role", None)
    if role is None:                     # testlar / eski authorizer: to'liq ko'rinish (Boss / Admin)
        role = Role.BOSS
    from app.handlers.ai_confirm import KIND_PERMISSION
    from app.core.permissions import has_permission

    def can(kind: str) -> bool:
        perm = KIND_PERMISSION.get(kind)
        perms = perm if isinstance(perm, tuple) else (perm,)
        return perm is not None and any(has_permission(role, p) for p in perms)
    return {"role": role.value, "name": getattr(user, "full_name", "") or "",
            "can": {"inflow": can("inflow"), "outflow": can("outflow"), "food": can("shop"),
                    "debt_purchase": can("debt_purchase"), "other": can("other"), "debt_pay": can("debt_pay"),
                    "debts": _has(role, "view_debts"), "expenses": _has(role, "view_expenses"),
                    "attendance": _has(role, "view_attendance") or _has(role, "mark_attendance"),
                    "reports": _has(role, "download_reports")}}


def redact(payload: Dict[str, Any], caps: Dict[str, Any]) -> Dict[str, Any]:
    """🔒 Sklad nazoratchisi: qarzlar va xarajat summalari umuman yuborilmaydi (faqat yashirish emas)."""
    can = caps.get("can", {})
    kpi = payload.get("kpi", {})
    if not can.get("debts"):
        payload["debts"] = {"total": None, "stores_count": 0, "period_credit": 0, "period_paid": 0,
                            "stores": [], "history": {}}
        kpi["debt"] = {"value": None, "stores": 0}
        cap = payload.get("capital") or {}
        payload["capital"] = {"stock_value": cap.get("stock_value"), "debt": None, "net": None, "outflow_total": None}
    if not can.get("expenses"):
        kpi["food"] = {}
        kpi["shop"] = {}
        kpi["other"] = {"value": None, "prev": None, "delta": None, "count": 0}
        payload["food_items"] = []
        payload["food_months"] = []
        payload["other_categories"] = []
        series = payload.get("series") or {}
        for k in ("shop", "food", "other"):
            if k in series:
                series[k] = [0] * len(series[k])
        if payload.get("capital"):
            payload["capital"]["outflow_total"] = None
    if not can.get("attendance"):
        kpi["attendance"] = None
    return payload


# ---------------- ➕ tezkor kiritish (Dashboard ichidan) ----------------
class EntryError(Exception):
    def __init__(self, code: str, **extra: Any) -> None:
        super().__init__(code)
        self.code, self.extra = code, extra


def _clean(value: Any, limit: int = 120) -> str:
    return " ".join(str(value or "").split())[:limit]


def _plain_html(text: str) -> str:
    import html as _html
    return _html.unescape(re.sub(r"<[^>]+>", "", str(text or ""))).strip()


def parse_amount(value: Any, confirmed: bool = False) -> int:
    """💵 Botdagi yagona qoida (`money_input.parse_uzs`): «8» / «450» -> «000 qo'shilsinmi?» chipi."""
    from app.services.money_input import ASK, OK, parse_uzs
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        value = str(int(value)) if float(value).is_integer() else str(value)
    p = parse_uzs(value)
    if p.status == OK and p.amount and p.amount > 0:
        return int(p.amount)
    if p.status == ASK and p.amount and p.amount > 0:
        if confirmed:
            return int(p.amount)
        raise EntryError("ask000", options=[int(p.amount) * 1000, int(p.amount)])
    raise EntryError("bad_amount")


def _qty(value: Any) -> float:
    try:
        q = float(str(value).replace(",", ".").replace(" ", ""))
    except (TypeError, ValueError):
        raise EntryError("bad_qty")
    if not q > 0 or q > 10**9:
        raise EntryError("bad_qty")
    return q


class EntryService:
    """➕ Dashboard formasi -> qoralama (Draft) -> `ai_confirm.execute` (botdagi ✅ Tasdiqlash bilan bir xil)."""

    def __init__(self, warehouse=None, flows=None, shop=None, pending=None, settings=None, bot=None, repo=None,
                 debts=None, attendance=None, att_store=None, audit=None) -> None:
        self.warehouse, self.flows, self.shop, self.pending = warehouse, flows, shop, pending
        self.settings, self.bot, self.repo, self.debts = settings, bot, repo, debts
        self.attendance, self.att_store, self.audit = attendance, att_store, audit

    def today(self) -> date:
        return datetime.now(self.settings.timezone).date()

    def _day(self, iso: Any) -> date:
        today = self.today()
        if not iso:
            return today
        try:
            day = date.fromisoformat(str(iso)[:10])
        except ValueError:
            raise EntryError("bad_date")
        if day > today:
            raise EntryError("future_date")
        if day.year < today.year - 1:
            raise EntryError("bad_date")
        return day

    async def options(self, lang: str, caps: Dict[str, Any]) -> Dict[str, Any]:
        from app.services.i18n_names import localize_product_name, localize_unit
        from app.services.other_expenses import DEFAULT_CATEGORIES, category_label
        from app.services.resolve import is_food_label
        out: Dict[str, Any] = {"ok": True, "today": self.today().isoformat(), "me": caps}
        wh = self.warehouse
        catalog = await wh.catalog() if wh is not None else []
        out["products"] = [{"key": p.name, "name": localize_product_name(p.name, lang),
                            "unit": localize_unit(p.unit, lang), "stock": _n(p.stock),
                            "price": round(p.avg_price or 0)}
                           for p in sorted(catalog, key=lambda p: localize_product_name(p.name, lang).casefold())]
        from app.services.warehouse import RECIPIENT, SUPPLIER
        for key, kind in (("suppliers", SUPPLIER), ("recipients", RECIPIENT)):
            try:
                out[key] = list(dict.fromkeys(await wh.directory(kind)))[:300] if wh is not None else []
            except Exception:
                logger.warning("Dashboard: Справочник (%s) o'qilmadi", kind, exc_info=True)
                out[key] = []
        out["stores"], out["open_debts"], out["store_chips"] = [], [], []
        if self.debts is not None and any(caps["can"].get(k) for k in ("debts", "debt_purchase", "debt_pay", "inflow")):
            try:                                     # ⚡ tezkor tanlov: 6 ta standart -> oxirgi ishlatilgan -> alifbo
                out["store_chips"] = (await self.debts.ordered_stores())[:40]
            except Exception:
                logger.warning("Dashboard: do'kon chiplari o'qilmadi", exc_info=True)
        if self.debts is not None and (caps["can"].get("debts") or caps["can"].get("debt_purchase")):
            try:
                out["stores"] = list(out["store_chips"])
                if caps["can"].get("debt_pay"):
                    out["open_debts"] = [{"store": b.store, "debt": round(b.debt),
                                          "label": category_label(FOOD_STORE, lang)
                                          if b.store.casefold() == FOOD_STORE.casefold() else b.store}
                                         for b in await self.debts.balances() if b.debt > 0.5]
            except Exception:
                logger.warning("Dashboard: do'konlar ro'yxati o'qilmadi", exc_info=True)
        out["categories"] = [{"key": c, "label": category_label(c, lang)} for c, _uz, _ru in DEFAULT_CATEGORIES
                             if not is_food_label(c)]
        return out

    async def _store_match(self, name: str):
        if self.debts is None or not str(name or "").strip():
            return None
        matcher = getattr(self.debts, "match_store", None)
        if matcher is None:
            return None
        try:
            return await matcher(name)
        except Exception:
            logger.warning("Dashboard: do'kon nomini solishtirib bo'lmadi", exc_info=True)
            return None

    async def store_match(self, name: str) -> Dict[str, Any]:
        """⚡ Jonli maslahat (yozayotganda): {level: exact|high|medium|new, canonical, score}."""
        m = await self._store_match(name)
        if m is None:
            return {"ok": True, "level": "new", "canonical": None, "score": 0}
        return {"ok": True, "level": m.level, "canonical": m.canonical, "score": round(m.score, 3)}

    async def build(self, user, body: Dict[str, Any], t: Dict[str, str]):
        """Forma -> Draft. Xato — EntryError(kod)."""
        from app.services.drafts import Draft
        kind = str(body.get("kind") or "")
        if kind not in ENTRY_KINDS:
            raise EntryError("bad_kind")
        day = self._day(body.get("date"))
        confirmed = bool(body.get("confirmed_000"))
        wh = self.warehouse

        def draft(k: str, payload: Dict[str, Any]):
            payload["notify_boss"] = body.get("notify_boss", True) is not False
            import secrets
            return Draft(id=secrets.token_hex(5), user_id=user.id, kind=k, payload=payload, card="", source="webapp")

        if kind in ("inflow", "outflow"):
            p = await wh.product(str(body.get("product") or ""), force=True)
            if p is None:
                raise EntryError("no_product")
            qty = _qty(body.get("qty"))
            if kind == "inflow":
                from app.services.warehouse import SUPPLIER
                supplier = _clean(body.get("party"), 60)
                if not supplier:
                    raise EntryError("need_supplier")
                near = await self._store_match(supplier)          # 🏪 «Mobaks» -> «Мобах» (kanonik reyestr)
                if near is not None and near.is_known:
                    supplier = near.canonical
                elif near is not None and near.needs_confirm and not body.get("new_party"):
                    raise EntryError("near_store", canonical=near.canonical, raw=supplier)
                canon, similar = await wh.resolve_name(SUPPLIER, supplier)
                if canon:
                    supplier = canon
                elif similar and not body.get("new_party"):
                    raise EntryError("ambiguous_party", candidates=list(similar)[:6])
                price = None
                if str(body.get("price") or "").strip():
                    price = float(parse_amount(body.get("price"), confirmed))
                return draft("inflow", {"name": p.name, "unit": p.unit, "qty": qty, "price": price,
                                        "supplier": supplier, "boxes": 0.0, "pack": p.pack or 1.0,
                                        "iso": day.isoformat()})
            from app.services.warehouse import RECIPIENT
            if qty > p.stock + 1e-9:
                raise EntryError("no_stock", stock=_n(max(p.stock, 0)), unit=p.unit)
            who = _clean(body.get("party"), 60)
            if not who:
                raise EntryError("need_recipient")
            canon, similar = await wh.resolve_name(RECIPIENT, who)
            if canon:
                who = canon
            elif not body.get("new_party"):
                raise EntryError("new_party" if not similar else "ambiguous_party",
                                 candidates=list(similar or [])[:6])
            return draft("outflow", {"name": p.name, "unit": p.unit, "qty": qty, "recipient": who,
                                     "purpose": _clean(body.get("note"), 100), "iso": day.isoformat()})

        amount_raw = body.get("amount")
        desc = _clean(body.get("note"), 200)
        from app.services.resolve import is_food, is_food_label

        async def food(add: int, description: str):
            old = None
            try:
                found = await self.shop.get_day(day)
                old = found[1] if found and found[0] and found[1] is not None else None
            except Exception:
                logger.warning("Dashboard: «Магазин» kuni o'qilmadi", exc_info=True)
            return draft("shop", {"iso": day.isoformat(), "amount": int(old or 0) + add, "old": old or 0,
                                  "audit": False, "reason": "", "add": add, "description": description[:150]})

        if kind == "food":
            return await food(parse_amount(amount_raw, confirmed), desc)
        if kind == "other":
            from app.services.other_expenses import DEFAULT_CATEGORIES
            cat = str(body.get("category") or "")
            if cat not in [c for c, _u, _r in DEFAULT_CATEGORIES]:
                raise EntryError("bad_category")
            value = parse_amount(amount_raw, confirmed)
            if is_food_label(cat):
                return await food(value, desc)
            if not desc:
                raise EntryError("need_note")
            return draft("other", {"iso": day.isoformat(), "category": cat, "description": desc, "amount": value})
        if self.debts is None:
            raise EntryError("not_configured")
        store = _clean(body.get("store"), 60)
        if not store:
            raise EntryError("need_store")
        if kind == "debt_purchase":
            value = parse_amount(amount_raw, confirmed)
            if is_food(store) and self.shop is not None:
                return await food(value, desc)
            fresh = bool(body.get("new_party"))
            if not fresh and not is_food(store):
                near = await self._store_match(store)            # 🔍 o'rta moslik — avval so'raladi
                if near is not None and near.needs_confirm:
                    raise EntryError("near_store", canonical=near.canonical, raw=store)
            canon = (await self.debts.canonical_store(store, new_store=True) if fresh
                     else await self.debts.canonical_store(store))
            payload = {"store": canon, "amount": value, "description": desc or t["ai_debt_default_desc"],
                       "iso": day.isoformat()}
            from app.services.store_resolver import store_key
            if hasattr(self.debts, "match_store") and not any(store_key(x) == store_key(canon)
                                                              for x in await self.debts.stores()):
                payload["new_store"] = True                     # 🆕 reyestr + Справочник + Баланс магазинов
            return draft("debt_purchase", payload)
        canon = await self.debts.canonical_store(store)        # ✅ Qarz yopish
        cur = await self.debts.balance(canon)
        if cur.debt <= 0.5:
            raise EntryError("no_debt")
        raw = str(amount_raw or "").strip().lower()
        value = float(cur.debt) if raw in ("", "full", "all") else float(parse_amount(amount_raw, confirmed))
        if value > cur.debt + 0.01:
            raise EntryError("over_debt", debt=round(cur.debt))
        return draft("debt_pay", {"store": canon, "amount": value, "iso": day.isoformat()})

    async def submit(self, user, body: Dict[str, Any], lang: str) -> Dict[str, Any]:
        from app.handlers import ai_confirm
        from app.services import audit_trail, cache_bus
        from app.services.actor import reset_actor, set_actor
        from app.services.notify import mute_boss
        t = get_texts(lang)
        token = set_actor(user.id, user.full_name, user.username or "", user.phone or "")   # 👤 kim kiritdi
        try:
            d = await self.build(user, body, t)
            if not ai_confirm.allowed(user, d):
                raise EntryError("denied")
            quiet = d.payload.get("notify_boss", True) is False
            from app.services import boss_ledger
            try:
                with mute_boss(quiet), audit_trail.quiet(), boss_ledger.tx_scope(ai_confirm.tx_key(d)):
                    detail = await ai_confirm.execute(d, t, user, self.warehouse, self.flows, self.shop,
                                                      self.pending, self.settings, self.bot, self.repo,
                                                      attendance=self.attendance, att_store=self.att_store,
                                                      debts=self.debts)
            except ai_confirm.DraftFailed as e:
                raise EntryError("failed", message=_plain_html(e.text))
            finally:
                cache_bus.invalidate_all()               # ombor, «Прочие расходы», Dashboard — darhol yangi
            notified = 0
            from app.services.notify import test_muted
            testing = test_muted() and not quiet        # 🔕 Test rejimi: real vaqt xabari yuborilmaydi
            if not quiet:
                notified = await ai_confirm._boss_notice(self.bot, self.repo, user, d)
            try:                                         # 📒 kechki yagona hisobot uchun kunlik daftar
                await ai_confirm.record_ledger(user, d, self.settings, boss_ledger.STATUS_TEST if testing
                                               else boss_ledger.STATUS_SENT if not quiet else "Bossga yuborilmasin")
            except Exception:
                logger.exception("Boss daftariga yozib bo'lmadi (webapp)")
            if self.audit is not None:
                try:
                    await self.audit.add(user.id, user.full_name, d.kind, str(d.payload.get("name") or
                                         d.payload.get("store") or d.payload.get("iso") or ""), d.payload,
                                         source="webapp")
                except Exception:
                    logger.exception("Audit jurnaliga yozib bo'lmadi (webapp)")
            if testing:
                detail += "\n" + t["test_mode_card"]
            return {"ok": True, "kind": d.kind, "message": _plain_html(detail), "notified": notified,
                    "test_mode": testing}
        finally:
            reset_actor(token)

    # ---------------- 📊 hisobotlar ----------------
    async def report(self, user, kind: str, fmt: str, lang: str, rng: Range) -> Tuple[bytes, str, str]:
        """(bayt, fayl nomi, content-type). kind: attendance | stock | deficit."""
        import csv
        import io
        t = get_texts(lang)
        stamp = self.today().strftime("%Y-%m-%d")
        ctype = "application/pdf" if fmt == "pdf" else "text/csv; charset=utf-8"
        if kind == "attendance":
            from app.services.reports.attendance_pdf import WorkerRow, build_attendance_pdf, status_from_mark
            st = await self.attendance.period_stats(rng.start, rng.end)
            workers = [WorkerRow(w.name, int(w.came), int(w.absent), int(w.excused or 0)) for w in st.workers]
            today = None
            if rng.start <= self.today() <= rng.end:
                try:
                    peek = await self.attendance.peek_day(self.today())
                    if peek is not None:
                        today = {n: status_from_mark(m) for n, m in zip(*peek)}
                except Exception:
                    logger.warning("Dashboard: bugungi davomat o'qilmadi", exc_info=True)
            period = (rng.start.strftime("%d.%m.%Y") if rng.start == rng.end else
                      f"{rng.start.strftime('%d.%m.%Y')} — {rng.end.strftime('%d.%m.%Y')}")
            if fmt == "pdf":
                data = await asyncio.to_thread(build_attendance_pdf, t, workers, period, today,
                                               self.settings.timezone)
            else:
                out = io.StringIO()
                w = csv.writer(out)
                w.writerow([t["att_col_name"], period])
                w.writerow([])
                w.writerow(["№", t["att_col_name"], t["att_col_came"], t["att_col_absent"], t["att_col_pct"],
                            t["att_col_today"]])
                labels = {"came": t["att_st_came"], "absent": t["att_st_absent"], "excused": t["att_st_excused"],
                          "none": t["att_st_none"]}
                for i, x in enumerate(sorted(workers, key=lambda x: x.name.casefold()), 1):
                    w.writerow([i, x.name, x.came, x.missed, "" if x.pct is None else f"{x.pct:g}",
                                labels[(today or {}).get(x.name, "none")]])
                came, missed = sum(x.came for x in workers), sum(x.missed for x in workers)
                w.writerow(["", "JAMI / ИТОГО", came, missed,
                            f"{round(100.0 * came / (came + missed), 1):g}" if came + missed else "", ""])
                data = out.getvalue().encode("utf-8-sig")
            return data, f"davomat_{rng.start.isoformat()}_{rng.end.isoformat()}.{fmt}", ctype
        from app.models import DeficitItem
        from app.services.reports.csv_report import build_all_products_csv, build_deficit_csv
        from app.services.reports.deficit_report import build_pdf, build_rows
        catalog = await self.warehouse.catalog(force=True)
        items = [DeficitItem(name=p.name, stock=max(float(p.stock or 0), 0.0), norm=max(float(p.min_stock or 0), 0.0),
                             is_deficit=bool(p.is_low)) for p in catalog]
        if kind == "deficit":
            items = [i for i in items if i.is_deficit]
        if fmt == "csv":
            data = (build_deficit_csv if kind == "deficit" else build_all_products_csv)(items, t, lang)
            return data, f"{'tanqis' if kind == 'deficit' else 'ombor'}_{stamp}.csv", ctype
        rows = build_rows(items, catalog, lang)
        title = t["rep_title_def"] if kind == "deficit" else t["rep_title_all"]
        data = await asyncio.to_thread(build_pdf, rows, t, title, self.settings.timezone)
        return data, f"{'tanqis' if kind == 'deficit' else 'ombor'}_{stamp}.pdf", ctype


REPORT_KINDS = {"attendance": ("view_attendance", "mark_attendance"), "stock": ("download_reports",),
                "deficit": ("download_reports",)}


def _range_from_query(service: DashboardService, q) -> Range:
    tf = q.get("tf", "w")
    tf = tf if tf in TIMEFRAMES else "w"
    try:
        season = int(q.get("season", WINTER))
        offset = max(-MAX_BACK, min(0, int(q.get("offset", "0"))))
        days = int(q.get("days", "0") or 0)
    except ValueError:
        raise EntryError("bad_request")
    season = season if season in SEASONS else WINTER
    return service.last_days(days) if days in (14, 30) else shifted_range(tf, service.today(), season, offset)


def create_app(service: DashboardService, authorize: Authorizer) -> web.Application:
    def deny(error: str) -> web.Response:
        return web.json_response({"ok": False, "error": error}, status=401 if error == "unauthorized" else 403)

    async def page(_request: web.Request) -> web.StreamResponse:
        # 🔄 no-store: Telegram WebView / Cloudflare eski sahifani (eski tunnel URL bilan) keshlab qolmasin
        return web.FileResponse(HTML_PATH, headers={"Cache-Control": "no-store, max-age=0", "Pragma": "no-cache"})

    async def api(request: web.Request) -> web.Response:
        error = await authorize(request)
        if error:
            return deny(error)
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
        await _fresh_bounded()                           # 🔄 Sheets tekshiruvi (5 s TTL), lekin javobni ushlab turmaydi
        data = await service.raw(tf, season, offset, days if days in (14, 30) else 0)
        payload = service.render(data, lang, offset)
        caps = capabilities(request.get("user"))
        payload = redact(payload, caps)
        payload["me"] = caps
        payload["lang"] = lang
        payload["ms"] = round((time.perf_counter() - started) * 1000, 1)
        return web.json_response(payload, headers={"Cache-Control": "no-store"})

    async def breakdown(request: web.Request) -> web.Response:
        """🍩 «Sarf tuzilmasi» segmenti tafsiloti: dashboard bilan AYNAN bir xil davr va qatorlar."""
        error = await authorize(request)
        if error:
            return deny(error)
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
        data = await service.raw(tf, season, offset, days if days in (14, 30) else 0)
        items, cats = service.outflow_breakdown(data, lang)
        key = q.get("cat", "")
        rows = [x for x in items if x["cat"] == key] if key else items
        meta = next((c for c in cats if c["key"] == key), None)
        return web.json_response({"ok": True, "cat": key, "name": meta["name"] if meta else key,
                                  "total": sum(x["amount"] for x in rows), "count": len(rows), "items": rows},
                                 headers={"Cache-Control": "no-store"})

    def ops() -> Optional[EntryService]:
        return getattr(service, "ops", None)

    async def options(request: web.Request) -> web.Response:
        error = await authorize(request)
        if error:
            return deny(error)
        if ops() is None:
            return web.json_response({"ok": False, "error": "not_configured"}, status=503)
        lang = pick_lang(request.query.get("lang"), request.get("user_lang"))
        try:
            out = await ops().options(lang, capabilities(request.get("user")))
        except Exception:
            logger.exception("Dashboard: /api/options")
            return web.json_response({"ok": False, "error": "server"}, status=500)
        return web.json_response(out, headers={"Cache-Control": "no-store"})

    async def store_match(request: web.Request) -> web.Response:
        error = await authorize(request)
        if error:
            return deny(error)
        if ops() is None:
            return web.json_response({"ok": False, "error": "not_configured"}, status=503)
        try:
            out = await ops().store_match(_clean(request.query.get("q"), 60))
        except Exception:
            logger.exception("Dashboard: /api/store_match")
            return web.json_response({"ok": False, "error": "server"}, status=500)
        return web.json_response(out, headers={"Cache-Control": "no-store"})

    async def entry(request: web.Request) -> web.Response:
        error = await authorize(request)
        if error:
            return deny(error)
        if ops() is None or request.get("user") is None:
            return web.json_response({"ok": False, "error": "not_configured"}, status=503)
        try:
            body = await request.json()
            if not isinstance(body, dict):
                raise ValueError
        except Exception:
            return web.json_response({"ok": False, "error": "bad_request"}, status=400)
        lang = pick_lang(body.get("lang"), request.get("user_lang"))
        try:
            out = await ops().submit(request["user"], body, lang)
        except EntryError as e:
            return web.json_response({"ok": False, "error": e.code, **e.extra},
                                     status=403 if e.code == "denied" else 422)
        except Exception:
            logger.exception("Dashboard: /api/entry (%s)", body.get("kind"))
            return web.json_response({"ok": False, "error": "server",
                                      "message": _plain_html(get_texts(lang)["ai_fail_generic"])}, status=500)
        return web.json_response(out)

    async def deliver_to_chat(user, kind: str, fmt: str, lang: str, data: bytes, name: str,
                              rng: Range) -> web.Response:
        """📨 Hisobot faylini bot orqali foydalanuvchining shaxsiy Telegram chatiga yuboradi (aniq javob bilan)."""
        bot = ops().bot if ops() is not None else None
        t = get_texts(lang)
        if bot is None or user is None:
            return web.json_response({"ok": False, "error": "not_configured",
                                      "message": _plain_html(t["ai_fail_generic"])}, status=503)
        from aiogram.types import BufferedInputFile
        titles = {"attendance": t.get("att_pdf_title", "Davomat"), "stock": t.get("rep_title_all", "Ombor"),
                  "deficit": t.get("rep_title_def", "Tanqis")}
        period = (rng.start.strftime("%d.%m.%Y") if rng.start == rng.end else
                  f"{rng.start.strftime('%d.%m.%Y')} — {rng.end.strftime('%d.%m.%Y')}")
        tz = getattr(getattr(ops(), "settings", None), "timezone", None)
        stamp = datetime.now(tz).strftime("%d.%m.%Y %H:%M") if tz else datetime.now().strftime("%d.%m.%Y %H:%M")
        caption = t["dash_export_caption"].format(title=_plain_html(str(titles.get(kind, kind))),
                                                  period=period, stamp=stamp)
        try:
            await asyncio.wait_for(bot.send_document(user.id, BufferedInputFile(data, filename=name),
                                                     caption=caption[:1000]), timeout=60)
        except Exception:
            logger.exception("Dashboard: hisobotni chatga yuborib bo'lmadi (%s, %s)", kind, fmt)
            return web.json_response({"ok": False, "error": "send_failed",
                                      "message": _plain_html(t["ai_fail_generic"])}, status=502)
        return web.json_response({"ok": True, "sent": name, "format": fmt, "size": len(data),
                                  "message": _plain_html(t["dash_sent_chat"].format(name=name))})

    async def export(request: web.Request) -> web.Response:
        """📄 POST /api/export {kind, fmt, tf, season, offset, days, lang}: Premium PDF / UTF-8 BOM CSV yaratiladi va
        DOIM bot orqali Telegram chatga yuboriladi (barcha Telegram ilovalarida ishlaydi)."""
        error = await authorize(request)
        if error:
            return deny(error)
        try:
            body = await request.json() if request.can_read_body else {}
            if not isinstance(body, dict):
                raise ValueError
        except Exception:
            body = {}
        q = {**dict(request.query), **{k: str(v) for k, v in body.items() if v is not None}}
        kind, fmt = q.get("kind", ""), q.get("fmt", "pdf")
        if kind not in REPORT_KINDS or fmt not in ("pdf", "csv") or ops() is None:
            return web.json_response({"ok": False, "error": "bad_request"}, status=400)
        user = request.get("user")
        if user is not None and not any(_has(user.role, p) for p in REPORT_KINDS[kind]):
            return deny("forbidden")
        lang = pick_lang(q.get("lang"), request.get("user_lang"))
        try:
            rng = _range_from_query(service, q)
            data, name, _ctype = await asyncio.wait_for(ops().report(user, kind, fmt, lang, rng), timeout=90)
        except EntryError:
            return web.json_response({"ok": False, "error": "bad_request"}, status=400)
        except Exception:
            logger.exception("Dashboard: /api/export (%s, %s)", kind, fmt)
            return web.json_response({"ok": False, "error": "server",
                                      "message": _plain_html(get_texts(lang)["ai_fail_generic"])}, status=500)
        return await deliver_to_chat(user, kind, fmt, lang, data, name, rng)

    async def report(request: web.Request) -> web.StreamResponse:
        error = await authorize(request)
        if error:
            return deny(error)
        q = request.query
        kind, fmt = q.get("kind", ""), q.get("fmt", "pdf")
        if kind not in REPORT_KINDS or fmt not in ("pdf", "csv") or ops() is None:
            return web.json_response({"ok": False, "error": "bad_request"}, status=400)
        user = request.get("user")
        if user is not None and not any(_has(user.role, p) for p in REPORT_KINDS[kind]):
            return deny("forbidden")
        lang = pick_lang(q.get("lang"), request.get("user_lang"))
        try:
            rng = _range_from_query(service, q)
            data, name, ctype = await ops().report(user, kind, fmt, lang, rng)
        except EntryError:
            return web.json_response({"ok": False, "error": "bad_request"}, status=400)
        except Exception:
            logger.exception("Dashboard: /api/report (%s, %s)", kind, fmt)
            return web.json_response({"ok": False, "error": "server"}, status=500)
        if q.get("deliver") == "chat":                   # 📨 botdan shaxsiy chatga — barcha Telegram ilovalarida
            return await deliver_to_chat(user, kind, fmt, lang, data, name, rng)
        return web.Response(body=data, content_type=ctype.split(";")[0], charset="utf-8" if fmt == "csv" else None,
                            headers={"Content-Disposition": f'attachment; filename="{name}"',
                                     "Cache-Control": "no-store"})

    async def health(_request: web.Request) -> web.Response:
        return web.json_response({"status": "ok", "service": "ziyo_dashboard"},
                                 headers={"Cache-Control": "no-store"})

    async def store_report(request: web.Request) -> web.Response:
        """🏪 ?store=Мобах|all &tf=d|w|m|s|y &offset=0..-N &season= &lang= — faqat faol (0 uzs emas) do'konlar."""
        error = await authorize(request)
        if error:
            return deny(error)
        caps = capabilities(request.get("user"))
        if not caps["can"].get("debts"):
            return deny("forbidden")
        debts = getattr(service, "debts", None)
        if debts is None:
            return web.json_response({"ok": False, "error": "not_configured"}, status=503)
        q = request.query
        try:
            season = int(q.get("season", WINTER))
            offset = int(q.get("offset", "0") or 0)
        except ValueError:
            return web.json_response({"ok": False, "error": "bad_request"}, status=400)
        season = season if season in SEASONS else WINTER
        offset = max(-MAX_BACK, min(0, offset))
        lang = pick_lang(q.get("lang"), request.get("user_lang"))
        from app.services.store_period_report import norm_tf, period_report, render, resolve_store
        tf = norm_tf(q.get("tf"), default="m")
        try:
            store = await resolve_store(debts, _clean(q.get("store"), 60))
            today = service.today() if hasattr(service, "today") else date.today()
            rng, rep = await period_report(debts, store, tf, today, season, offset, lang)
            t = get_texts(lang)
            out = dict(rep, ok=True, lang=lang, label=period_label(t, lang, rng),
                       text=_plain_html(render(t, lang, rng, rep).brief))
            fn = getattr(debts, "active_balances", None)
            active = await fn() if fn is not None else await debts.balances(include_closed=True)
            out["active_stores"] = [b.store for b in active]           # 🏪 filtr chiplari: 0 uzs do'konlarsiz
        except Exception:
            logger.exception("Dashboard: /api/store_report")
            return web.json_response({"ok": False, "error": "server"}, status=500)
        return web.json_response(out, headers={"Cache-Control": "no-store"})

    app = web.Application(client_max_size=64 * 1024)
    app.router.add_get("/", page)
    app.router.add_get("/dashboard", page)
    app.router.add_get("/api/dashboard", api)
    app.router.add_get("/api/options", options)
    app.router.add_get("/api/breakdown", breakdown)           # 🍩 Sarf tuzilmasi segmenti -> qatorlar
    app.router.add_get("/api/store_report", store_report)   # 🏪 do'kon bo'yicha Kunlik ... Yillik
    app.router.add_get("/api/store_match", store_match)   # 🔍 «Mobaks» -> «Мобах» jonli maslahat
    app.router.add_post("/api/entry", entry)
    app.router.add_get("/api/report", report)
    app.router.add_post("/api/export", export)          # 📨 PDF / CSV -> Telegram chat (Dashboard tugmalari)
    app.router.add_get("/api/export", export)
    app.router.add_get("/healthz", health)
    return app


class WebServer:
    """main.py: polling bilan birga ishga tushadi va to'xtatilganda toza yopiladi."""

    def __init__(self, app: web.Application, host: str, port: int, sheets: Any = None) -> None:
        self._app, self._host, self._port = app, host, port
        self._runner: Optional[web.AppRunner] = None
        self._sheets = sheets

    async def start(self) -> None:
        if self._sheets is not None:                     # 🛡 formatlar + «46,372 uzs» tiklash (main.py da bo'lgan bo'lsa — o'tkaziladi)
            from app.services.sheets import startup_integrity
            try:
                await startup_integrity(self._sheets)
            except Exception:
                logger.warning("🛡 Sheets yaxlitligini tekshirib bo'lmadi", exc_info=True)
        self._runner = web.AppRunner(self._app, access_log=None)
        await self._runner.setup()
        try:
            await web.TCPSite(self._runner, self._host, self._port).start()
        except OSError as exc:
            logger.error("❌ Jonli Dashboard serveri %s:%d portiga bog'lana olmadi: %s "
                         "(port band yoki ruxsat yo'q — WEBAPP_PORT ni tekshiring)", self._host, self._port, exc)
            await self._runner.cleanup()
            self._runner = None
            raise
        logger.info("✅ Jonli Dashboard serveri ishga tushdi: http://%s:%d/dashboard (healthz: /healthz)",
                    self._host, self._port)

    async def stop(self) -> None:
        if self._runner is not None:
            await self._runner.cleanup()
            self._runner = None
            logger.info("Jonli Dashboard serveri to'xtatildi")
