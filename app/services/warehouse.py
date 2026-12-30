"""Sklad: Приход / Расход / Остатки и Расходы / Справочник varaqlari bilan ishlash.

Ustunlar sarlavha nomi bo'yicha topiladi (tartibi o'zgarsa ham ishlaydi):
- Приход:  Дата | Наименование товара | Ед. изм. | Количество | Цена за ед. (сум) | Общая сумма (сум) | Поставщик / Примечание
- Расход:  Дата | Наименование товара | Количество расхода | Заказ / Цех / На какое изделие | Ответственный |
           Сумма расхода (сум)  <- varaq formulasi, bot HECH QACHON yozmaydi
- Остатки и Расходы: Наименование товара | Категория | Ед. изм. | В упаковке (шт) | ... formulalar ... | Мин. остаток | Статус
- Справочник: "Поставщики" va "Ответственные" ustunlari (ro'yxat ko'rinishida)

Barcha sinxron funksiyalar SheetsClient.run() orqali, bitta qulf ostida bajariladi: o'qish + yozish
bir-biriga aralashib ketmaydi.

Yangi qator qo'shilganda (Table1/Table2/Table3 ichida qolishi uchun):
- sana ISO (YYYY-MM-DD) ko'rinishida USER_ENTERED bilan yoziladi — varaq uni 2-qator kabi formatlaydi;
- 2-qatorning formati va ochiladigan ro'yxatlari (PASTE_FORMAT, PASTE_DATA_VALIDATION) va formulalari ko'chiriladi;
- Google Sheets jadvali (Table) chegarasi `updateTable` orqali yangi qatorgacha kengaytiriladi.
Ustunlar hech qachon o'rtaga qo'shilmaydi: yetishmagan ustun jadval OXIRIGA qo'shiladi (migrate_schema).
"""
from __future__ import annotations

import json
import asyncio
import logging
import re
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from gspread.exceptions import WorksheetNotFound
from gspread.utils import ValueInputOption, ValueRenderOption, rowcol_to_a1

from app.services import cache_bus, sheet_rows
from app.services.resolve import is_system_adjustment
from app.services.categories import default_of as default_category
from app.services import undo
from app.services.categories import group_key as cat_key
from app.services.categories import merge as merge_categories
from app.services.flows_grid import parse_cell_date
from app.services.kromka import CATEGORY as KROMKA_CATEGORY
from app.services.kromka import is_kromka
from app.services.sheets import SheetsClient

logger = logging.getLogger(__name__)

CACHE_TTL = 10.0          # soniya: Google Sheets da qo'lda qilingan o'zgarish botda ~10 s ichida ko'rinadi
SERIAL_EPOCH = date(1899, 12, 30)       # Google Sheets sana seriya raqamining boshlanishi
YELLOW = {"red": 1.0, "green": 0.95, "blue": 0.6}      # "Narxi keyin kiritiladi" qatorlari
UNITS = ("шт", "кг", "м", "рулон", "упак")
# Справочник ustunlari (4 ta) va standart o'lchov birliklari
UNIT_KIND, MASTER, PRODUCT, RESPONSIBLE = "unit", "master", "product", "responsible"
DIR_PRODUCT_HEADER = "Наименование товара (RU)"
DIR_HEADERS = ("Ед. изм.", "Мастера", "Ответственные", DIR_PRODUCT_HEADER)
DIR_NEEDLES = {UNIT_KIND: ("Ед. изм.", "ед. изм", "ед.изм"), MASTER: ("Мастера", "мастер"),
               PRODUCT: (DIR_PRODUCT_HEADER, "Наименование товара", "наименование"),
               RESPONSIBLE: ("Ответственные", "ответствен")}
# Справочник: mahsulot nomining o'zbekcha ustunlari (Table4 o'ng tomonida). «Наименование товара» (rus, kanonik)
# o'zgarmaydi — Приход / Расход / Остатки и Расходы dagi SUMIFS formulalari buzilmaydi.
DIR_SUPPLIER_HEADER = "Поставщики"            # 🏪 do'konlar ro'yxati (Справочник o'ng tomonida)
DIR_UZ_HEADER = "Наименование (UZ Lotin)"
DIR_CYRL_HEADER = "Наименование (UZ Кирилл)"
DEFAULT_UNITS = ("шт", "кг", "м", "литр", "компл", "пачка", "рулон", "лист", "кв. м", "баллон", "банка", "мешок",
                 "ведро", "пара", "каробка")
RESET_FLAG = ".spravochnik_cleaned_v1"
RESET_MARKER = "zz_spravochnik_cleaned_v1"      # jadval darajasidagi ko'rinmas belgi (developerMetadata)

SUPPLIER = "supplier"
DEBT_TAG = " · Долг #"           # Приход «Поставщик / Примечание»: «Mobaks · Долг #75» — qarzga xariddan avtomatik


CASH_TAG = " · Naqd"             # «Mobaks · Naqd» — naqd / to'langan: qarzga yozilmaydi
KARTA_TAG = " · Karta"           # «Mobaks · Karta · Асил» — karta bilan to'langan: qarzga yozilmaydi
_PAID_ALONE = ("naqd", "нақд", "наличные", "karta", "карта")     # do'konsiz to'langan kirim: «Naqd · Асил»


def party_store(party: Any) -> str:
    """«Mobaks · Долг #75» / «Mobaks · Naqd · Асил» -> «Mobaks»; do'konsiz «Karta · Асил» -> «Karta»."""
    s = str(party or "").split(DEBT_TAG)[0].split(CASH_TAG)[0].split(KARTA_TAG)[0].strip()
    head = s.split(" · ")[0].strip()
    return head if head != s and head.casefold() in _PAID_ALONE else s


def paid_party(store: str, method: str = "", payer: str = "") -> str:
    """To'langan kirim uchun «Поставщик / Примечание»: do'kon, to'lov usuli, kim to'lagani."""
    karta = method == "karta"
    head = f"{store}{KARTA_TAG if karta else CASH_TAG}" if store and not is_no_store(store) \
        else ("Karta" if karta else NO_STORE)
    return f"{head} · {payer}" if payer else head


NO_STORE = "Naqd"                # 💵 do'konsiz, naqd kirim: Приход «Поставщик» ustunida shu so'z turadi


def is_no_store(party: Any) -> bool:
    """«Naqd» — do'kon nomi emas (qarz daftari va tavsiyalarga kirmaydi)."""
    return _key(party_store(party)) in {_key(x) for x in _PAID_ALONE}


def party_is_cash(party: Any) -> bool:
    return CASH_TAG in str(party or "") or KARTA_TAG in str(party or "") or is_no_store(party)


def party_debt_id(party: Any) -> Optional[int]:
    """«Mobaks · Долг #75» -> 75; oddiy do'kon nomi -> None."""
    tail = str(party or "").partition(DEBT_TAG)[2].strip()
    return int(tail) if tail.isdigit() else None


RECIPIENT = "recipient"
# ⚖️ Qoldiqni to'g'rilash (inventarizatsiya) qatorlari: do'kon / oluvchi tavsiyalariga kirmaydi
ADJ_IN_NOTE = "Корректировка остатка (+)"
ADJ_OUT_NOTE = "Корректировка остатка (-)"
ROUND_MARK = "=ROUND("
KROMKA_MARKER = "zz_kromka_category_v1"
# Google Sheets da qo'lda kiritishni ham cheklash (Data Validation, strict)
STOCK_DV_MSG = "Ошибка! Остаток на складе не может быть отрицательным (меньше 0)!"
OUTFLOW_DV_MSG = "Ошибка! Недостаточно товара на складе — остаток не может уйти в минус (меньше 0)!"
INFLOW_DV_MSG = "Ошибка! Нельзя уменьшить приход — остаток на складе не может уйти в минус (меньше 0)!"


# ---------------- yordamchilar ----------------
def parse_number(value: Any) -> Optional[float]:
    """'700 000' -> 700000, '1,5' -> 1.5, '1,500,000' -> 1500000. Raqam bo'lmasa None."""
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    s = str(value).replace("\xa0", "").replace(" ", "").strip()
    s = re.sub(r"[^\d,.\-]", "", s)
    if not re.search(r"\d", s):
        return None
    if "," in s and "." not in s:
        s = s.replace(",", "") if re.fullmatch(r"-?\d{1,3}(,\d{3})+", s) else s.replace(",", ".")
    else:
        s = s.replace(",", "")
    try:
        return float(s)
    except ValueError:
        return None


def clean_text(value: str, limit: int = 120) -> str:
    """Foydalanuvchi matni: formulaga aylanib ketmasligi uchun boshidagi = + - @ olib tashlanadi."""
    s = re.sub(r"\s+", " ", str(value)).strip()
    s = s.lstrip("=+@").strip()
    return s[:limit]


def num_out(x: float) -> Any:
    """Jadvalga yoziladigan son: butun bo'lsa int."""
    r = round(float(x), 4)
    return int(r) if r == int(r) else r


def _key(s: Any) -> str:
    return re.sub(r"\s+", " ", str(s)).strip().casefold()


def _find_col(header: Sequence[Any], *needles: str) -> Optional[int]:
    """Sarlavhada `needles` dan biri bor birinchi ustun (0 dan boshlab)."""
    low = [_key(h) for h in header]
    for nd in needles:
        nd = nd.casefold()
        for i, h in enumerate(low):
            if h == nd:
                return i
    for nd in needles:
        nd = nd.casefold()
        for i, h in enumerate(low):
            if nd in h:
                return i
    return None


def masters_from_directory(values: Sequence[Sequence[Any]]) -> List[str]:
    """👷 Ustalar ro'yxati — FAQAT Справочник «Мастера» ustunidan (sheet tartibida, takrorlarsiz).
    «Ответственные» (Admin / Sklad: «MISHKAT ADMIN», «XON JANOBLARI» ...) va boshqa ustunlar hech qachon
    qo'shilmaydi; «Корректировка остатка (-)/(+)» tizim qatorlari va bo'sh kataklar tashlanadi."""
    if not values:
        return []
    h = _header_index([list(r) for r in values], *DIR_NEEDLES[MASTER])
    col = _find_col(values[h], *DIR_NEEDLES[MASTER])
    if col is None:
        return []
    out: List[str] = []
    seen = set()
    for row in values[h + 1:]:
        v = " ".join(str(_cell(row, col)).split())
        if not v or is_system_adjustment(v) or _key(v) in seen:
            continue
        seen.add(_key(v))
        out.append(v)
    return out


def _header_index(values: List[List[Any]], *needles: str) -> int:
    """Dastlabki 5 qator ichida sarlavha qatori (topilmasa 0)."""
    for i, row in enumerate(values[:5]):
        if _find_col(row, *needles) is not None:
            return i
    return 0


def _cell(row: Sequence[Any], i: Optional[int]) -> Any:
    return row[i] if i is not None and i < len(row) else ""


def to_date(value: Any, default_year: int) -> Optional[date]:
    """Jadval katagidagi sana: seriya raqami (46350), '2026-11-24', '24.11.2026' yoki 'Nov 24, 2026'."""
    if isinstance(value, bool) or value in (None, ""):
        return None
    if isinstance(value, (int, float)):
        if 20000 < value < 80000:
            return SERIAL_EPOCH + timedelta(days=int(value))
        return None
    return parse_cell_date(value, default_year)


def _col_letter(i: int) -> str:
    """0 -> A, 25 -> Z, 26 -> AA."""
    out = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        out = chr(65 + r) + out
    return out


def _width(header: Sequence[Any]) -> int:
    """Sarlavhadagi oxirgi to'ldirilgan ustungacha bo'lgan kenglik."""
    w = 0
    for i, v in enumerate(header):
        if str(v).strip():
            w = i + 1
    return w


# ---------------- ma'lumot turlari ----------------
@dataclass
class Product:
    name: str
    category: str
    unit: str
    pack: float
    stock: float
    avg_price: float
    min_stock: float
    status: str
    row: int                     # jadvaldagi qator raqami (1 dan)
    value: float = 0.0           # Сумма остатка (сум)

    @property
    def is_low(self) -> bool:
        return self.min_stock > 0 and self.stock <= self.min_stock


@dataclass
class InflowItem:
    name: str
    unit: str
    qty: float                   # asosiy birlikda
    price: Optional[float]       # 1 asosiy birlik narxi; None — "narxi keyin kiritiladi"
    supplier: str
    boxes: float = 0.0           # karobka bilan kiritilgan bo'lsa (faqat ko'rsatish uchun)
    pack: float = 1.0

    @property
    def total(self) -> float:
        return self.qty * (self.price or 0.0)


@dataclass
class UnpricedRow:
    """Приход dagi narxi kiritilmagan (bo'sh yoki 0) qator."""
    row: int
    day: Optional[date]
    name: str
    unit: str
    qty: float
    supplier: str


@dataclass
class OutflowItem:
    name: str
    unit: str
    qty: float
    purpose: str
    recipient: str
    stock_before: Optional[float] = None


@dataclass
class LastInflow:
    """Tovarning eng oxirgi narxli kirimi."""
    price: float
    day: Optional[date]
    store: str = ""


@dataclass
class FlowEntry:
    """«Приход» (kind=in) yoki «Расход» (kind=out) dagi bitta qator."""
    kind: str
    row: int
    day: Optional[date]
    name: str
    unit: str
    qty: float
    price: Optional[float] = None
    total: Optional[float] = None
    party: str = ""              # do'kon (Приход) / oluvchi usta (Расход)
    purpose: str = ""

    def expect(self) -> Dict[str, Any]:
        """Tasdiqlashgacha qator siljigan bo'lsa ham aynan shu yozuvni topish uchun."""
        return {"kind": self.kind, "row": self.row, "iso": self.day.isoformat() if self.day else "",
                "name": self.name, "qty": self.qty}


@dataclass
class _FlowsCache:
    ts: float = 0.0
    last_price: Dict[str, float] = field(default_factory=dict)
    last_supplier: Dict[str, str] = field(default_factory=dict)     # 🎙 «Petlya 50 kirim» — oxirgi do'kon
    counts: Dict[str, Counter] = field(default_factory=dict)
    used: Dict[str, List[str]] = field(default_factory=dict)        # "in" | "out" -> tovarlar (jadval tartibida)


class DuplicateError(Exception):
    pass


class NotFoundError(Exception):
    pass


def dir_rows(values: List[List[Any]]) -> List[Tuple[int, str, str, str]]:
    """Справочник qiymatlari -> [(qator 1 dan, RU, UZ Lotin, UZ Кирилл)] (bo'sh RU qatorlarsiz)."""
    if not values:
        return []
    h = _header_index(values, "Наименование товара", "Мастера", "Ед. изм.", "Ответственные")
    header = values[h]
    pcol = _find_col(header, *DIR_NEEDLES[PRODUCT])
    uzc, cyc = _find_col(header, DIR_UZ_HEADER), _find_col(header, DIR_CYRL_HEADER)
    out = []
    for ri, row in enumerate(values[h + 1:], start=h + 2):
        ru = str(_cell(row, pcol)).strip() if pcol is not None else ""
        if ru:
            out.append((ri, ru, str(_cell(row, uzc)).strip() if uzc is not None else "",
                        str(_cell(row, cyc)).strip() if cyc is not None else ""))
    return out


class LanguageLockError(Exception):
    """🌐 Boshqa tildagi nom ustunini (yoki boshqa yozuvdagi nomni) o'zgartirishga urinish."""

    def __init__(self, lang: str, value: str = "") -> None:
        super().__init__(lang, value)
        self.lang, self.value = lang, value


class NegativeStockError(Exception):
    """⚖️ To'g'rilashdan keyin qoldiq manfiy bo'lib qolardi."""

    def __init__(self, product: "Product", qty: float) -> None:
        super().__init__(product.name)
        self.product, self.qty = product, qty


class LastProductError(Exception):
    """Formulalar namunasi (2-qator) yo'qolmasligi uchun oxirgi mahsulotni o'chirib bo'lmaydi."""


# ---------------- servis ----------------
class WarehouseService:
    def __init__(self, sheets: SheetsClient, inventory_tab: str, inflow_tab: str, outflow_tab: str,
                 directory_tab: str, tz) -> None:
        self._sheets = sheets
        # asosiy nomlar; haqiqiy varaq — joriy yil: «Приход 2026» (yo'q bo'lsa — eski «Приход»)
        self.inventory_base, self.inflow_base, self.outflow_base = inventory_tab, inflow_tab, outflow_tab
        self.directory_tab = directory_tab                 # Справочник — barcha yillar uchun umumiy
        self._tz = tz
        self._catalog: List[Product] = []
        self._catalog_ts = 0.0
        self._flows = _FlowsCache()
        self._directory: Dict[str, List[str]] = {}
        self._directory_ts = 0.0
        self.cat_store = None          # storage.categories.CategoryStore (main.py da beriladi)
        self.norm_store = None         # storage.norms.NormMemory: oxirgi kiritilgan Мин. остаток (main.py)
        self._price_memory: Dict[str, float] = {}     # kirimi yo'q mahsulot uchun belgilangan narx (tavsiya)
        self.product_log = None        # storage.tracking.ProductLog: 🆕 yangi qo'shilgan mahsulotlar
        self.usage = None              # storage.usage.UsageStore: ⚡ shaxsiy tezkor tanlov (user_product_stats)
        self.unpriced_store = None     # storage.tracking.UnpricedStore: narxsiz kirimlar nazorati
        self.other = None              # services.other_expenses.OtherExpensesService: 🧾 Boshqa xarajatlar

    # ---------- 📅 yil varaqlari ----------
    def year_title(self, base: str, year: Optional[int] = None) -> str:
        fn = getattr(self._sheets, "year_title", None)
        year = year or getattr(self, "_year_override", None)         # 📅 yangi yilga o'tish paytida
        return fn(base, year) if fn is not None else base

    @property
    def inventory_tab(self) -> str:
        return self.year_title(self.inventory_base)

    @inventory_tab.setter
    def inventory_tab(self, value: str) -> None:
        self.inventory_base = value

    @property
    def inflow_tab(self) -> str:
        return self.year_title(self.inflow_base)

    @inflow_tab.setter
    def inflow_tab(self, value: str) -> None:
        self.inflow_base = value

    @property
    def outflow_tab(self) -> str:
        return self.year_title(self.outflow_base)

    @outflow_tab.setter
    def outflow_tab(self, value: str) -> None:
        self.outflow_base = value

    async def catalog_for_year(self, year: int) -> List[Product]:
        """📅 Arxiv yil katalogi (Dashboard yil tanlovi): «Остатки и Расходы {yil}» varag'i; bo'lmasa — joriy."""
        title = self.year_title(self.inventory_base, year)
        if title != f"{self.inventory_base} {year}" or title == self.inventory_tab:
            return await self.catalog()                  # shu yil varag'i yo'q yoki joriy yil
        return await self._sheets.run(self._read_catalog, title)

    def has_year_tab(self, year: int) -> bool:
        return self.year_title(self.inventory_base, year) == f"{self.inventory_base} {year}"             and f"{self.inventory_base} {year}" != self.inventory_tab

    # ---------- umumiy ----------
    def _ws(self, title: str):
        return self._sheets.spreadsheet.worksheet(title)

    def today(self) -> date:
        return datetime.now(self._tz).date()

    def today_str(self) -> str:
        """ISO sana: USER_ENTERED bilan yozilganda Google Sheets uni haqiqiy sana sifatida (2-qator formatida) oladi."""
        return self.today().isoformat()

    def _lock(self, key: str) -> asyncio.Lock:
        locks = self.__dict__.setdefault("_read_locks", {})
        if key not in locks:
            locks[key] = asyncio.Lock()
        return locks[key]

    def reset_caches(self) -> None:
        self._gen = getattr(self, "_gen", 0) + 1       # yozuvdan oldin boshlangan o'qish «yangi» hisoblanmaydi
        self._catalog_ts = 0.0
        self._flows.ts = 0.0
        self._directory_ts = 0.0

    def invalidate(self) -> None:
        """Ombor keshi + qolgan barcha keshlar (Dashboard, «Прочие расходы») — cache_bus orqali."""
        self.reset_caches()
        cache_bus.invalidate_all()

    @staticmethod
    def _values(ws) -> List[List[Any]]:
        return ws.get_all_values(value_render_option=ValueRenderOption.unformatted)

    # ---------- katalog (Остатки и Расходы) ----------
    @staticmethod
    def _inv_cols(header: Sequence[Any]) -> Dict[str, Optional[int]]:
        return {
            "name": _find_col(header, "Наименование товара", "наименование", "товар"),
            "category": _find_col(header, "Категория"),
            "unit": _find_col(header, "Ед. изм.", "ед. изм", "ед.изм", "единиц"),
            "pack": _find_col(header, "В упаковке (шт)", "в упаковке", "упаковк"),
            "stock": _find_col(header, "Остаток на складе", "остаток на складе"),
            "avg": _find_col(header, "Средняя цена (сум)", "средняя цена"),
            "min": _find_col(header, "Мин. остаток", "мин. норматив", "мин."),
            "status": _find_col(header, "Статус"),
            "value": _find_col(header, "Сумма остатка (сум)", "сумма остатка"),
        }

    def _read_catalog(self, title: Optional[str] = None) -> List[Product]:
        values = self._values(self._ws(title or self.inventory_tab))
        h = _header_index(values, "Наименование товара", "наименование")
        if not values:
            return []
        cols = self._inv_cols(values[h])
        out: List[Product] = []
        for i, row in enumerate(values[h + 1:], start=h + 2):
            name = str(_cell(row, cols["name"])).strip()
            if not name:
                continue
            pack = parse_number(_cell(row, cols["pack"])) or 1.0
            out.append(Product(
                name=name,
                category=str(_cell(row, cols["category"])).strip(),
                unit=str(_cell(row, cols["unit"])).strip() or "шт",
                pack=pack if pack > 0 else 1.0,
                stock=parse_number(_cell(row, cols["stock"])) or 0.0,
                avg_price=parse_number(_cell(row, cols["avg"])) or 0.0,
                min_stock=parse_number(_cell(row, cols["min"])) or 0.0,
                status=str(_cell(row, cols["status"])).strip(),
                row=i,
                value=parse_number(_cell(row, cols["value"])) or 0.0,
            ))
        return out

    async def catalog(self, force: bool = False, since: Optional[float] = None) -> List[Product]:
        """force — har doim jadvaldan; since — shu paytdan (time.monotonic) KEYIN boshlangan o'qish yaraydi (AI:
        so'rov boshida parallel o'qilgan nusxa); standart — CACHE_TTL. Bir vaqtdagi so'rovlar bitta o'qishni kutadi."""
        def fresh() -> bool:
            if not self._catalog or self._catalog_ts <= 0:
                return False
            if since is not None:
                return getattr(self, "_catalog_read_at", 0.0) >= since
            return time.monotonic() - self._catalog_ts <= CACHE_TTL
        from app.services import sheet_sync
        await sheet_sync.ensure_fresh()                  # 🔄 qo'lda tahrir (5 s TTL) — keshlar tozalanadi
        if not force and fresh():
            return self._catalog
        async with self._lock("catalog"):
            if not force and fresh():
                return self._catalog
            gen = getattr(self, "_gen", 0)
            self._catalog_read_at = time.monotonic()
            self._catalog = await self._sheets.run(self._read_catalog)
            self._catalog_ts = time.monotonic() if gen == getattr(self, "_gen", 0) else 0.0
            tracker = getattr(self, "deficit_tracker", None)
            if tracker is not None:
                tracker.observe(self._catalog)          # ⚠️ tanqisga YANGI kirganlar -> sklad nazoratchisiga PDF
        return self._catalog

    async def warm(self, since: Optional[float] = None) -> None:
        """⚡ Katalog, Приход / Расход va Справочник keshlarini oldindan yangilash (AI model javobi bilan parallel)."""
        try:
            await self.catalog(since=since)
            await self._flow_cache()
            await self.directory(MASTER)
        except Exception:
            logger.debug("Snapshotni yangilab bo'lmadi", exc_info=True)

    async def product(self, name: str, force: bool = False) -> Optional[Product]:
        k = _key(name)
        return next((p for p in await self.catalog(force) if _key(p.name) == k), None)

    async def categories(self) -> List[str]:
        seen: Dict[str, str] = {}
        for p in await self.catalog():
            if p.category and _key(p.category) not in seen:
                seen[_key(p.category)] = p.category
        return sorted(seen.values(), key=str.casefold)

    async def products_in(self, category: str) -> List[Product]:
        k = cat_key(category)                     # «Kromka PVX» va «Кромка ПВХ» — bitta bo'lim
        return sorted((p for p in await self.catalog() if p.category and cat_key(p.category) == k),
                      key=lambda p: p.name.casefold())

    # ---------- Приход / Расход: oxirgi narx va chastota ----------
    def _read_flows(self) -> _FlowsCache:
        cache = _FlowsCache(ts=time.monotonic(), counts={SUPPLIER: Counter(), RECIPIENT: Counter()},
                            used={"in": [], "out": []})
        try:
            values = self._values(self._ws(self.inflow_tab))
            h = _header_index(values, "Наименование товара", "наименование")
            header = values[h] if values else []
            c_name = _find_col(header, "Наименование товара", "наименование")
            c_price = _find_col(header, "Цена за ед. (сум)", "цена за ед", "цена")
            c_sup = _find_col(header, "Поставщик / Примечание", "поставщик")
            for row in values[h + 1:]:
                name = str(_cell(row, c_name)).strip()
                if not name:
                    continue
                price = parse_number(_cell(row, c_price))
                if price:
                    cache.last_price[_key(name)] = price        # pastdagi qator = eng oxirgi
                sup = party_store(_cell(row, c_sup))
                if not is_system_adjustment(sup):
                    cache.used["in"].append(_key(name))
                if sup and not is_system_adjustment(sup) and not is_no_store(sup):
                    cache.counts[SUPPLIER][sup] += 1
                    cache.last_supplier[_key(name)] = sup        # pastdagi qator = eng oxirgi
        except WorksheetNotFound:
            logger.warning("'%s' varag'i topilmadi", self.inflow_tab)
        try:
            values = self._values(self._ws(self.outflow_tab))
            h = _header_index(values, "Наименование товара", "наименование")
            header = values[h] if values else []
            c_who = _find_col(header, "Ответственный", "ответствен")
            c_name = _find_col(header, "Наименование товара", "наименование")
            for row in values[h + 1:]:
                who = str(_cell(row, c_who)).strip()
                name = str(_cell(row, c_name)).strip()
                if name and not is_system_adjustment(who):
                    cache.used["out"].append(_key(name))
                if who and not is_system_adjustment(who):
                    cache.counts[RECIPIENT][who] += 1
        except WorksheetNotFound:
            logger.warning("'%s' varag'i topilmadi", self.outflow_tab)
        return cache

    async def _flow_cache(self) -> _FlowsCache:
        if time.monotonic() - self._flows.ts > CACHE_TTL:
            async with self._lock("flows"):
                if time.monotonic() - self._flows.ts > CACHE_TTL:
                    gen = getattr(self, "_gen", 0)
                    flows = await self._sheets.run(self._read_flows)
                    if gen != getattr(self, "_gen", 0):
                        flows.ts = 0.0
                    self._flows = flows
        return self._flows

    async def last_price(self, name: str) -> Optional[float]:
        """Приход dagi oxirgi narx; kirim hali bo'lmasa — 💰 Narxni belgilash orqali eslab qolingan narx."""
        return (await self._flow_cache()).last_price.get(_key(name)) or self._price_memory.get(_key(name))

    async def last_inflow(self, name: str) -> Optional["LastInflow"]:
        """«Oxirgi narx»: shu (aniq) tovarning eng yangi narxli «Приход» qatori (sana, keyin qator raqami) —
        SQLite nusxasidan; joriy yilda bo'lmasa o'tgan yil. Qoldiq tuzatishlari sanalmaydi."""
        key = _key(name)
        year = self.today().year
        for title in dict.fromkeys((self.year_title(self.inflow_base, year),
                                    self.year_title(self.inflow_base, year - 1))):
            found = [e for e in await self._sheets.run(self._entries_sync, "in", title)
                     if _key(e.name) == key and (e.price or 0) > 0 and e.party != ADJ_IN_NOTE]
            if found:
                e = max(found, key=lambda x: (x.day or date.min, x.row))
                store = "" if is_no_store(e.party) else party_store(e.party)
                return LastInflow(float(e.price), e.day, store)
        return None

    async def top_products(self, flow: str, limit: int = 6, user_id: Optional[int] = None) -> List[Product]:
        """⚡ Tezkor tanlov: avval shu foydalanuvchining oxirgi 14 kundagi eng ko'p ishlatganlari, keyin umumiy — shu oqimda (in / out) eng ko'p va eng oxirgi ishlatilgan tovarlar. Tarix yetmasa —
        boshqa oqimdan, keyin katalogdan to'ldiriladi. out — faqat omborda bori."""
        catalog = [p for p in await self.catalog() if flow != "out" or p.stock > 0]
        by_key = {_key(p.name): p for p in catalog}
        try:
            used = (await self._flow_cache()).used
        except Exception:
            logger.warning("Tezkor tanlov: tarixni o'qib bo'lmadi", exc_info=True)
            used = {}
        out: List[Product] = []
        if user_id is not None and self.usage is not None:
            out = [by_key[k] for k in await self.usage.top(user_id, flow, self.today()) if k in by_key]
        for kind in (flow, "in" if flow == "out" else "out"):
            rows = [k for k in used.get(kind, [])[-400:] if k in by_key]
            score: Dict[str, float] = {}
            for i, k in enumerate(rows, start=1):           # yangi qatorlar og'irroq
                score[k] = score.get(k, 0.0) + i / len(rows)
            out += [by_key[k] for k in sorted(score, key=lambda k: -score[k])]
        out += sorted(catalog, key=lambda p: p.name.casefold())
        return list({_key(p.name): p for p in out}.values())[:limit]

    async def last_supplier(self, name: str) -> Optional[str]:
        """🎙 Qisqa buyruq («Petlya 50 kirim»): shu tovar oxirgi marta qaysi do'kondan kirim qilingan (Приход)."""
        return (await self._flow_cache()).last_supplier.get(_key(name))

    # ---------- Справочник: 4 ustunli asosiy ma'lumotnoma ----------
    # Ед. изм. | Мастера | Наименование товара | Ответственные — hammasi botdan boshqariladi (Table4 ichida).
    @staticmethod
    def _dir_header_index(values: List[List[Any]]) -> int:
        return _header_index(values, "Наименование товара", "Мастера", "Ед. изм.", "Ответственные")

    @staticmethod
    def _dir_kind_col(header: Sequence[Any], kind: str) -> Optional[int]:
        needles = DIR_NEEDLES.get(kind)
        return _find_col(header, *needles) if needles else None

    def _read_directory(self) -> Dict[str, List[str]]:
        out: Dict[str, List[str]] = {k: [] for k in (*DIR_NEEDLES, SUPPLIER, RECIPIENT)}
        try:
            values = self._ws(self.directory_tab).get_all_values()
        except WorksheetNotFound:
            logger.warning("'%s' varag'i topilmadi", self.directory_tab)
            return out
        if not values:
            return out
        h = self._dir_header_index(values)
        for kind in DIR_NEEDLES:
            col = self._dir_kind_col(values[h], kind)
            if col is None:
                continue
            seen = set()
            for row in values[h + 1:]:
                v = str(_cell(row, col)).strip()
                if v and _key(v) not in seen:
                    seen.add(_key(v))
                    out[kind].append(v)
        # 📤 Chiqim oluvchilari: FAQAT «Мастера» ustuni («Ответственные» — Admin / Sklad, oluvchi emas)
        out[MASTER] = masters_from_directory(values)
        out[RECIPIENT] = list(out[MASTER])
        # 🌐 uz / кирилл nomlar — har bir foydalanuvchiga o'z yozuvida ko'rsatiladi
        pcol = self._dir_kind_col(values[h], PRODUCT)
        uzc, cyc = _find_col(values[h], DIR_UZ_HEADER), _find_col(values[h], DIR_CYRL_HEADER)
        if pcol is not None and (uzc is not None or cyc is not None):
            from app.services.i18n_names import set_name_overrides
            mapping: Dict[str, Dict[str, str]] = {}
            for row in values[h + 1:]:
                name = str(_cell(row, pcol)).strip()
                if not name:
                    continue
                uz, cy = str(_cell(row, uzc)).strip(), str(_cell(row, cyc)).strip()
                if uz or cy:
                    mapping[name] = {k: v for k, v in (("uz", uz), ("cyrl", cy)) if v}
            set_name_overrides(mapping)
        return out

    # ---------- 🌐 Справочник: Наименование (UZ Lotin) / (UZ Кирилл) ----------
    def _dir_lang_cols_sync(self, ws, values: List[List[Any]]) -> Tuple[int, int, int, int]:
        """(sarlavha qatori, mahsulot ustuni, uz ustuni, кирилл ustuni). Ustunlar yo'q bo'lsa jadval o'ng tomoniga
        qo'shiladi va Table4 kengaytiriladi."""
        h = self._dir_header_index(values)
        header = list(values[h]) if values else list(DIR_HEADERS)
        pcol = self._dir_kind_col(header, PRODUCT)
        if pcol is None:
            raise NotFoundError("Наименование товара")
        uzc, cyc = _find_col(header, DIR_UZ_HEADER), _find_col(header, DIR_CYRL_HEADER)
        if uzc is None or cyc is None:
            width = len(header)
            while width > 0 and not str(header[width - 1]).strip():
                width -= 1
            add = []
            if uzc is None:
                uzc = width + len(add)
                add.append(DIR_UZ_HEADER)
            if cyc is None:
                cyc = width + len(add)
                add.append(DIR_CYRL_HEADER)
            if ws.col_count < width + len(add):
                ws.add_cols(width + len(add) - ws.col_count)
            ws.update([add], rowcol_to_a1(h + 1, width + 1), value_input_option=ValueInputOption.raw)
            self._expand_table(ws, h, max(len(values), h + 1), width=width + len(add))
        return h, pcol, uzc, cyc

    def _dir_lang_sync(self) -> int:
        """Bir martalik / idempotent: ustunlar yaratiladi, BO'SH kataklar avtomatik nom bilan to'ldiriladi
        (qo'lda tahrirlangan nomlarga tegilmaydi). Natija: to'ldirilgan kataklar soni."""
        from app.services.i18n_names import auto_names
        try:
            ws = self._ws(self.directory_tab)
        except WorksheetNotFound:
            return 0
        values = ws.get_all_values()
        if not values:
            return 0
        h, pcol, uzc, cyc = self._dir_lang_cols_sync(ws, values)
        data = []
        last = h + 1
        for ri, row in enumerate(values[h + 1:], start=h + 1):
            name = str(_cell(row, pcol)).strip()
            if not name:
                continue
            last = ri + 1
            uz, cy = auto_names(name)
            if not str(_cell(row, uzc)).strip():
                data.append({"range": rowcol_to_a1(ri + 1, uzc + 1), "values": [[uz]]})
            if not str(_cell(row, cyc)).strip():
                data.append({"range": rowcol_to_a1(ri + 1, cyc + 1), "values": [[cy]]})
        if data:
            ws.batch_update(data, value_input_option=ValueInputOption.raw)
            self._expand_table(ws, h, last)
        return len(data)

    def _dir_set_names_sync(self, name: str, uz: Optional[str] = None, cyrl: Optional[str] = None,
                            auto: bool = True) -> bool:
        """Справочник dagi shu mahsulot qatoriga uz / кирилл nom yoziladi. auto=True — berilmagani avtomatik."""
        from app.services.i18n_names import auto_names
        ws = self._ws(self.directory_tab)
        values = ws.get_all_values()
        h, pcol, uzc, cyc = self._dir_lang_cols_sync(ws, values)
        row_i = next((ri for ri, row in enumerate(values) if ri > h and _key(_cell(row, pcol)) == _key(name)), None)
        if row_i is None:
            # mahsulot Справочник da yo'q (masalan, import qilingan): avval «Наименование товара» ga qo'shiladi
            if not self._dir_append_sync(PRODUCT, name):
                return False
            values = ws.get_all_values()
            h, pcol, uzc, cyc = self._dir_lang_cols_sync(ws, values)
            row_i = next((ri for ri, row in enumerate(values) if ri > h and _key(_cell(row, pcol)) == _key(name)), None)
            if row_i is None:
                return False
        a_uz, a_cy = auto_names(name) if auto else (None, None)
        data = []
        for col, val in ((uzc, uz if uz is not None else a_uz), (cyc, cyrl if cyrl is not None else a_cy)):
            if val is not None:
                data.append({"range": rowcol_to_a1(row_i + 1, col + 1), "values": [[val]]})
        if data:
            ws.batch_update(data, value_input_option=ValueInputOption.raw)
        return bool(data)

    # ---------- 🗂 Справочник ustunlari tartibi ----------
    def _dir_reorder_sync(self) -> bool:
        """Bir martalik / idempotent: «Ответственные» nom ustunlaridan OLDIN, keyin uch til ketma-ket:
        Ответственные | Наименование товара (RU) | Наименование (UZ Lotin) | Наименование (UZ Кирилл).
        Qolgan ustunlar (Ед. изм., Мастера, Поставщики) o'z tartibida. Barcha kataklar saqlanadi."""
        try:
            ws = self._ws(self.directory_tab)
        except WorksheetNotFound:
            return False
        values = ws.get_all_values(value_render_option=ValueRenderOption.formula)
        if not values:
            return False
        h = self._dir_header_index(values)
        header = list(values[h])
        group = [self._dir_kind_col(header, RESPONSIBLE), self._dir_kind_col(header, PRODUCT),
                 _find_col(header, DIR_UZ_HEADER), _find_col(header, DIR_CYRL_HEADER)]
        group = [c for c in group if c is not None]
        width = max(len(r) for r in values)
        order: List[int] = []
        for c in range(width):
            if c in group:
                if group[0] not in order:
                    order += group
                continue
            order.append(c)
        pcol = self._dir_kind_col(header, PRODUCT)
        renamed = pcol is not None and str(header[pcol]).strip() != DIR_PRODUCT_HEADER
        if order == list(range(width)) and not renamed:
            return False
        out = []
        for i, row in enumerate(values):
            row = list(row) + [""] * (width - len(row))
            new = [row[c] for c in order]
            if i == h and pcol is not None:
                new[order.index(pcol)] = DIR_PRODUCT_HEADER
            out.append(new)
        ws.update(out, f"A1:{rowcol_to_a1(len(out), width)}", value_input_option=ValueInputOption.user_entered)
        self._directory_ts = 0.0
        logger.info("Справочник ustunlari qayta tartiblandi: %s", out[h])
        return True

    # ---------- 👥 Справочник «Ответственные» = faol Admin va Sklad nazoratchilari ----------
    def _responsible_sync(self, names: List[str]) -> int:
        try:
            ws = self._ws(self.directory_tab)
        except WorksheetNotFound:
            return 0
        values = ws.get_all_values()
        if not values:
            return 0
        h = self._dir_header_index(values)
        col = self._dir_kind_col(values[h], RESPONSIBLE)
        if col is None:
            return 0
        cur = [str(_cell(r, col)).strip() for r in values[h + 1:]]
        filled = [c for c in cur if c]
        want = list(dict.fromkeys(n.strip() for n in names if n and n.strip()))
        if [x.casefold() for x in filled] == [x.casefold() for x in want]:
            return 0
        n = max(len(cur), len(want))
        data = [{"range": rowcol_to_a1(h + 2 + i, col + 1), "values": [[want[i] if i < len(want) else ""]]}
                for i in range(n) if (want[i] if i < len(want) else "") != (cur[i] if i < len(cur) else "")]
        if h + 1 + len(want) > ws.row_count:
            ws.add_rows(h + 1 + len(want) - ws.row_count + 20)
        if data:
            ws.batch_update(data, value_input_option=ValueInputOption.raw)
            self._expand_table(ws, h, h + 1 + len(want))
        return len(data)

    async def sync_responsible(self, names: List[str]) -> int:
        n = await self._sheets.run(self._responsible_sync, names)
        self._directory_ts = 0.0
        return n

    # ---------- 🏪 Справочник «Поставщики» ----------
    def _supplier_col_sync(self, ws, values: List[List[Any]], create: bool) -> Tuple[int, Optional[int]]:
        h = self._dir_header_index(values)
        header = list(values[h]) if values else []
        col = _find_col(header, DIR_SUPPLIER_HEADER)
        if col is None and create:
            width = len(header)
            while width > 0 and not str(header[width - 1]).strip():
                width -= 1
            col = width
            if ws.col_count < width + 1:
                ws.add_cols(width + 1 - ws.col_count)
            ws.update([[DIR_SUPPLIER_HEADER]], rowcol_to_a1(h + 1, col + 1), value_input_option=ValueInputOption.raw)
            self._expand_table(ws, h, max(len(values), h + 1), width=width + 1)
        return h, col

    def _supplier_add_sync(self, name: str) -> bool:
        try:
            ws = self._ws(self.directory_tab)
        except WorksheetNotFound:
            return False
        values = ws.get_all_values()
        h, col = self._supplier_col_sync(ws, values, True)
        last = h
        for i, row in enumerate(values[h + 1:], start=h + 1):
            v = str(_cell(row, col)).strip()
            if v:
                if _key(v) == _key(name):
                    return False
                last = i
        target = last + 2
        if ws.row_count < target:
            ws.add_rows(target - ws.row_count + 50)
        ws.update([[name]], rowcol_to_a1(target, col + 1), value_input_option=ValueInputOption.raw)
        self._expand_table(ws, h, target)
        return True

    def _supplier_remove_sync(self, name: str) -> int:
        try:
            ws = self._ws(self.directory_tab)
        except WorksheetNotFound:
            return 0
        values = ws.get_all_values()
        h, col = self._supplier_col_sync(ws, values, False)
        if col is None:
            return 0
        return self._compact_dir_cols(ws, values, h, col, [col], name)

    def _supplier_rename_sync(self, old: str, new: str) -> Dict[str, int]:
        """Справочник «Поставщики» + Приход «Поставщик / Примечание» (aynan shu do'kon yozilgan kataklar)."""
        out = {"directory": 0, "inflow": 0}
        try:
            ws = self._ws(self.directory_tab)
            values = ws.get_all_values()
            h, col = self._supplier_col_sync(ws, values, True)
            data = [{"range": rowcol_to_a1(i + 1, col + 1), "values": [[new]]}
                    for i, row in enumerate(values) if i > h and str(_cell(row, col)).strip() and cat_key(_cell(row, col)) == cat_key(old)]
            if data:
                ws.batch_update(data, value_input_option=ValueInputOption.raw)
            out["directory"] = len(data)
        except WorksheetNotFound:
            pass
        if not out["directory"]:
            self._supplier_add_sync(new)
        try:
            ws = self._ws(self.inflow_tab)
            values = ws.get_all_values()
            h = _header_index(values, "Наименование товара", "наименование")
            col = self._inflow_cols(values[h] if values else [])["sup"]
            if col is not None:
                data = [{"range": rowcol_to_a1(i + 1, col + 1),
                         "values": [[new + str(_cell(row, col))[len(party_store(_cell(row, col))):]]]}
                        for i, row in enumerate(values) if i > h and _key(party_store(_cell(row, col))) == _key(old)]
                if data:
                    ws.batch_update(data, value_input_option=ValueInputOption.raw)
                out["inflow"] = len(data)
        except WorksheetNotFound:
            pass
        return out

    async def add_supplier_dir(self, name: str) -> bool:
        ok = await self._sheets.run(self._supplier_add_sync, name)
        self._directory_ts = 0.0
        return ok

    async def remove_supplier_dir(self, name: str) -> int:
        n = await self._sheets.run(self._supplier_remove_sync, name)
        self._directory_ts = 0.0
        return n

    async def rename_supplier(self, old: str, new: str) -> Dict[str, int]:
        res = await self._sheets.run(self._supplier_rename_sync, old, new)
        self.invalidate()
        return res

    async def set_localized_name(self, name: str, lang: str, value: str) -> None:
        """✏️ Bitta tildagi nomni alohida o'zgartirish. ru — kanonik nom (barcha varaqlarda, rename_product);
        uz / cyrl — faqat Справочник dagi o'z ustuni."""
        from app.services.i18n_names import script_conflict
        if lang not in ("uz", "cyrl", "ru") or script_conflict(value, lang):
            raise LanguageLockError(lang, value)          # 🌐 faqat o'z tilidagi ustun va yozuv
        if lang == "ru":
            await self.rename_product(name, value, lang="ru")
            return
        ok = await self._sheets.run(self._dir_set_names_sync, name,
                                    value if lang == "uz" else None, value if lang == "cyrl" else None, False)
        if not ok:
            raise NotFoundError(name)
        registry = getattr(self, "registry", None)
        if registry is not None:
            await registry.set_local(name, value if lang == "uz" else None, value if lang == "cyrl" else None)
        self._directory_ts = 0.0
        await self.directory(PRODUCT)                       # nomlar xaritasi darhol yangilanadi
        self.invalidate()                                   # Dashboard / AI / hisobot keshlari

    async def directory(self, kind: str) -> List[str]:
        from app.services import sheet_sync
        await sheet_sync.ensure_fresh()                  # 🔄 Справочник dagi qo'lda tahrir (3 s; ichki chaqiruvda — jim)
        if time.monotonic() - self._directory_ts > CACHE_TTL:
            async with self._lock("directory"):
                if time.monotonic() - self._directory_ts > CACHE_TTL:
                    gen = getattr(self, "_gen", 0)
                    self._directory = await self._sheets.run(self._read_directory)
                    self._directory_ts = time.monotonic() if gen == getattr(self, "_gen", 0) else 0.0
        return self._directory.get(kind, [])

    async def known_names(self, kind: str) -> List[str]:
        """🔗 Mavjud nomlar: RECIPIENT — Мастера + Ответственные; SUPPLIER — Справочник «Поставщики»,
        «Баланс магазинов» va Приход tarixidagi do'konlar."""
        if kind == SUPPLIER:
            names: List[str] = []
            try:
                names += await self._sheets.run(self._supplier_list_sync)
            except Exception:
                logger.debug("«Поставщики» ni o'qib bo'lmadi", exc_info=True)
            debts = getattr(self, "debts", None)
            if debts is not None:
                try:
                    names += await debts.stores()
                except Exception:
                    logger.debug("Do'konlar ro'yxatini o'qib bo'lmadi", exc_info=True)
            names += list((await self._flow_cache()).counts.get(SUPPLIER, Counter()).keys())
            from app.services.resolve import FOOD_STORE              # 🥗 qarz hisobi — Приход do'koni emas
            return [n for n in dict.fromkeys(str(x).strip() for x in names)
                    if n and not is_system_adjustment(n) and _key(n) != _key(FOOD_STORE)]
        if kind == RECIPIENT:
            return await self.masters()
        return await self.directory(kind)

    async def masters(self) -> List[str]:
        """👷 Ustalar — faqat Справочник «Мастера» ustuni (tizim qatorlari va «Ответственные» siz)."""
        return [n for n in await self.directory(MASTER) if n and not is_system_adjustment(n)]

    async def resolve_name(self, kind: str, name: str):
        """(kanonik nom yoki None, o'xshashlar). Usta: fonetik («Somadga» -> «Самат уста», >= 0.68);
        do'kon: «Akfa do'konidan» -> «Akfa Plust» (>= 0.72)."""
        from app.services.resolve import resolve, resolve_master_name
        if kind == RECIPIENT:
            return resolve_master_name(name, await self.known_names(kind))
        return resolve(name, await self.known_names(kind))

    async def canonical_unit(self, unit: str) -> Optional[str]:
        """«dona» / «ta» / «шт.» -> Справочник dagi «шт» (yangi birlik yaratilmaydi)."""
        from app.services.resolve import canonical_unit
        return canonical_unit(unit, await self.units())

    def _supplier_list_sync(self) -> List[str]:
        try:
            ws = self._ws(self.directory_tab)
        except WorksheetNotFound:
            return []
        values = ws.get_all_values()
        if not values:
            return []
        h = self._dir_header_index(values)
        col = _find_col(values[h], DIR_SUPPLIER_HEADER)
        if col is None:
            return []
        return [str(_cell(r, col)).strip() for r in values[h + 1:] if str(_cell(r, col)).strip()]

    async def units(self) -> List[str]:
        """➕ Yangi mahsulot uchun o'lchov birliklari: Справочник «Ед. изм.» ustuni (bo'sh bo'lsa — standart)."""
        return await self.directory(UNIT_KIND) or list(DEFAULT_UNITS)

    async def top_names(self, kind: str, limit: int = 6) -> List[str]:
        """Справочник dagi nomlar (Мастера), Приход/Расход da eng ko'p ishlatilgani birinchi.
        Do'konlar (SUPPLIER) — Приход tarixidan."""
        if kind == RECIPIENT:                     # 👷 tugmalar: faqat «Мастера», sheet tartibida (tarixdan emas)
            return (await self.masters())[:limit]
        names = [n for n in await self.directory(kind) if not is_system_adjustment(n)]
        counts = (await self._flow_cache()).counts.get(kind, Counter())
        by_key = {_key(k): v for k, v in counts.items()}
        if not names:
            names = [n for n, _ in counts.most_common(limit + 3) if not is_system_adjustment(n)][:limit]
        order = {n: i for i, n in enumerate(names)}
        ranked = sorted(names, key=lambda n: (-by_key.get(_key(n), 0), order[n]))
        return ranked[:limit]

    def _dir_append_sync(self, kind: str, value: str) -> bool:
        """Qiymat Справочник ning tegishli ustuni oxiriga (Table4 ichida) yoziladi. False — allaqachon bor yoki
        ustun yo'q (ustunlar o'zboshimchalik bilan qo'shilmaydi: varaq 4 ustunli)."""
        try:
            ws = self._ws(self.directory_tab)
        except WorksheetNotFound:
            return False
        values = ws.get_all_values()
        h = self._dir_header_index(values)
        col = self._dir_kind_col(values[h], kind) if values else None
        if col is None:
            return False
        last = h
        for i, row in enumerate(values[h + 1:], start=h + 1):
            v = str(_cell(row, col)).strip()
            if v:
                if _key(v) == _key(value):
                    return False
                last = i
        target = last + 2
        if ws.row_count < target:
            ws.add_rows(target - ws.row_count + 50)
        ws.update([[value]], rowcol_to_a1(target, col + 1), value_input_option=ValueInputOption.raw)
        self._expand_table(ws, h, target)
        return True

    def _dir_remove_sync(self, kind: str, value: str) -> int:
        """Faqat shu ustundagi katak o'chiriladi va ustun yuqoriga suriladi (boshqa ustunlar joyida qoladi)."""
        try:
            ws = self._ws(self.directory_tab)
        except WorksheetNotFound:
            return 0
        values = ws.get_all_values()
        if not values:
            return 0
        h = self._dir_header_index(values)
        col = self._dir_kind_col(values[h], kind)
        if col is None:
            return 0
        cols = [col]
        if kind == PRODUCT:                         # 🌐 uz / кирилл nom ham shu qator bilan birga suriladi
            cols += [c for c in (_find_col(values[h], DIR_UZ_HEADER), _find_col(values[h], DIR_CYRL_HEADER))
                     if c is not None]
        return self._compact_dir_cols(ws, values, h, col, cols, value)

    @staticmethod
    def _compact_dir_cols(ws, values: List[List[Any]], h: int, key_col: int, cols: List[int], value: str) -> int:
        """🗑 Справочник ustunidan qiymatni o'chirish: qolgan nomlar yuqoriga suriladi, oraliqda bo'sh katak qolmaydi.
        `deleteRange` (katakni surish) Google Sheets Table ichida rad etiladi — shuning uchun ustun(lar)ning
        qiymatlari qayta yoziladi (Table chegarasi, formatlar va Расход ochiladigan ro'yxati o'zgarmaydi)."""
        body = values[h + 1:]
        drop = {i for i, row in enumerate(body) if _key(_cell(row, key_col)) == _key(value)}
        if not drop:
            return 0
        n = len(body)
        data = []
        for c in cols:
            kept = [str(_cell(r, c)) for i, r in enumerate(body) if i not in drop]
            kept += [""] * (n - len(kept))
            letter = _col_letter(c)
            data.append({"range": f"{letter}{h + 2}:{letter}{h + 1 + n}", "values": [[v] for v in kept]})
        if key_col == cols[0] and len(cols) == 1:
            # bitta ustun (Мастера / Ед. изм. / Поставщики): ichidagi bo'sh kataklar ham yopiladi
            filled = [v[0] for v in data[0]["values"] if str(v[0]).strip()]
            data[0]["values"] = [[v] for v in filled + [""] * (n - len(filled))]
        ws.batch_update(data, value_input_option=ValueInputOption.raw)
        return len(drop)

    async def add_directory_value(self, kind: str, value: str) -> bool:
        ok = await self._sheets.run(self._dir_append_sync, kind, value)
        self._directory_ts = 0.0
        return ok

    async def delete_directory_value(self, kind: str, value: str) -> int:
        """🗑 Справочник dan o'chirish (👷 usta, birlik, ...). Topilmasa — NotFoundError."""
        n = await self._sheets.run(self._dir_remove_sync, kind, value)
        self.invalidate()                                   # ombor, Dashboard, AI konteksti
        if not n:
            raise NotFoundError(value)
        return n

    async def remember_name(self, kind: str, name: str) -> None:
        """📤 Chiqim da yozilgan yangi oluvchi «Мастера» ga qo'shiladi (keyingi safar tugma bo'lib chiqadi).
        Do'konlar Справочник ga yozilmaydi (varaq 4 ustunli); ular Приход tarixidan taklif qilinadi."""
        if kind != RECIPIENT or not name or any(_key(n) == _key(name) for n in await self.directory(kind)):
            return
        try:
            await self.add_directory_value(MASTER, name)
        except Exception:
            logger.exception("Справочник ga yozib bo'lmadi")

    # ---------- bir martalik: Справочник ni tozalash va avto-import qilingan tovarlarni olib tashlash ----------
    def _reset_marker_exists(self) -> bool:
        meta = self._sheets.spreadsheet.fetch_sheet_metadata(
            params={"fields": "developerMetadata(metadataKey)"})
        return any(m.get("metadataKey") == RESET_MARKER for m in meta.get("developerMetadata", []) or [])

    def _reset_marker_write(self, stamp: str) -> None:
        self._sheets.spreadsheet.batch_update({"requests": [{"createDeveloperMetadata": {"developerMetadata": {
            "metadataKey": RESET_MARKER, "metadataValue": stamp, "location": {"spreadsheet": True},
            "visibility": "DOCUMENT"}}}]})

    def _reset_plan_sync(self) -> Dict[str, Any]:
        """Hech narsa yozmaydi: zaxira nusxa uchun hozirgi holat va o'chiriladigan qatorlar."""
        try:
            dvalues = self._ws(self.directory_tab).get_all_values()
        except WorksheetNotFound:
            dvalues = []
        history = set()
        for title in (self.inflow_tab, self.outflow_tab):
            try:
                values = self._ws(title).get_all_values()
            except WorksheetNotFound:
                continue
            if not values:
                continue
            hh = _header_index(values, "Наименование товара", "наименование")
            col = _find_col(values[hh], "Наименование товара", "наименование")
            history |= {_key(_cell(r, col)) for r in values[hh + 1:] if str(_cell(r, col)).strip()}
        inv = self._ws(self.inventory_tab).get_all_values()
        h = _header_index(inv, "Наименование товара", "наименование") if inv else 0
        name_col = self._inv_cols(inv[h] if inv else [])["name"]
        data_rows = [i for i, r in enumerate(inv) if i > h and str(_cell(r, name_col)).strip()]
        drop = [i for i in data_rows if _key(_cell(inv[i], name_col)) not in history]
        if drop and len(drop) == len(data_rows):
            drop = drop[1:]                     # formulalar namunasi (2-qator) yo'qolmasin
        return {"directory": dvalues, "inventory_header": inv[h] if inv else [],
                "inventory_dropped": [inv[i] for i in drop], "drop_rows": drop,
                "kept": [str(_cell(inv[i], name_col)) for i in data_rows if i not in drop]}

    def _reset_apply_sync(self, plan: Dict[str, Any], units: Sequence[str]) -> None:
        try:
            ws = self._ws(self.directory_tab)
        except WorksheetNotFound:
            ws = self._sheets.spreadsheet.add_worksheet(self.directory_tab, rows=200, cols=6)
        ws.batch_clear([f"A1:Z{max(ws.row_count, 2)}"])
        ws.update([list(DIR_HEADERS)], "A1:D1", value_input_option=ValueInputOption.raw)
        ws.update([[u] for u in units], f"A2:A{1 + len(units)}", value_input_option=ValueInputOption.raw)
        requests = []
        for tb in self._tables(ws.id):
            rng = tb.get("range") or {}
            if rng.get("startRowIndex", 0) == 0:
                requests.append({"updateTable": {"table": {"tableId": tb["tableId"], "range": {
                    "sheetId": ws.id, "startRowIndex": 0, "endRowIndex": 1 + len(units),
                    "startColumnIndex": 0, "endColumnIndex": len(DIR_HEADERS)}}, "fields": "range"}})
        if requests:
            try:
                self._sheets.spreadsheet.batch_update({"requests": requests})
            except Exception:
                logger.warning("Table4 chegarasini yangilab bo'lmadi", exc_info=True)
        if plan["drop_rows"]:
            inv = self._ws(self.inventory_tab)
            self._sheets.spreadsheet.batch_update({"requests": [
                {"deleteDimension": {"range": {"sheetId": inv.id, "dimension": "ROWS",
                                               "startIndex": i, "endIndex": i + 1}}}
                for i in sorted(plan["drop_rows"], reverse=True)]})

    async def reset_directory_once(self, data_dir: Path) -> Optional[Dict[str, Any]]:
        """Bir martalik tozalash (`data/.spravochnik_cleaned_v1` belgisi bilan):
        1) avval `data/spravochnik_backup_*.json` ga to'liq zaxira nusxa;
        2) Справочник: 4 ustunli sarlavha, faqat standart o'lchov birliklari, Table4 = A1:D16;
        3) Остатки и Расходы: Приход/Расход da hech qanday harakati yo'q (avtomatik import qilingan) qatorlar
           o'chiriladi — haqiqiy harakati borlari qoladi.
        Belgi muvaffaqiyatdan keyingina yoziladi: xato bo'lsa, keyingi ishga tushishda qayta urinadi."""
        flag = data_dir / RESET_FLAG
        if flag.exists():
            return None
        # jadvalning o'zidagi ko'rinmas belgi: bot boshqa kompyuterda ishga tushsa ham tozalash QAYTARILMAYDI
        if await self._sheets.run(self._reset_marker_exists):
            data_dir.mkdir(parents=True, exist_ok=True)
            flag.write_text("marker found in spreadsheet", encoding="utf-8")
            return None
        plan = await self._sheets.run(self._reset_plan_sync)
        data_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(self._tz).strftime("%Y%m%d_%H%M%S")
        backup = data_dir / f"spravochnik_backup_{stamp}.json"
        backup.write_text(json.dumps({k: v for k, v in plan.items() if k != "drop_rows"}, ensure_ascii=False,
                                     indent=1), encoding="utf-8")
        await self._sheets.run(self._reset_apply_sync, plan, DEFAULT_UNITS)
        try:
            await self._sheets.run(self._reset_marker_write, stamp)
        except Exception:
            logger.warning("Jadvalga tozalash belgisini yozib bo'lmadi (mahalliy belgi yoziladi)", exc_info=True)
        flag.write_text(datetime.now(self._tz).isoformat(), encoding="utf-8")
        self.invalidate()
        logger.warning("Справочник tozalandi; Остатки dan %d ta harakatsiz tovar olib tashlandi (zaxira: %s)",
                       len(plan["drop_rows"]), backup.name)
        return {"dropped": len(plan["drop_rows"]), "kept": plan["kept"], "backup": backup.name}

    # ---------- qator qo'shish (formulalar bilan) ----------
    # ---------- Google Sheets jadvallari (Table1 / Table2 / Table3) ----------
    def _tables(self, sheet_id: int) -> List[Dict[str, Any]]:
        try:
            meta = self._sheets.spreadsheet.fetch_sheet_metadata(
                params={"fields": "sheets(properties(sheetId),tables(tableId,name,range))"})
        except Exception:
            logger.warning("Jadval (Table) ma'lumotini o'qib bo'lmadi", exc_info=True)
            return []
        for sh in meta.get("sheets", []):
            if sh.get("properties", {}).get("sheetId") == sheet_id:
                return sh.get("tables", []) or []
        return []

    def _expand_table(self, ws, header_row0: int, last_row: int, width: Optional[int] = None) -> None:
        """Sarlavhasi `header_row0` (0 dan) qatorda turgan jadvalni `last_row` (1 dan) qatorgacha va kerak bo'lsa
        `width` ustungacha kengaytiradi. Yangi qatorlar yashil chegara ichida qoladi."""
        requests = []
        for tb in self._tables(ws.id):
            rng = dict(tb.get("range") or {})
            if rng.get("startRowIndex", 0) != header_row0:
                continue
            old = dict(rng, sheetId=ws.id)
            new = dict(old)
            new["endRowIndex"] = max(rng.get("endRowIndex", 0), last_row)
            if width is not None:
                new["endColumnIndex"] = max(rng.get("endColumnIndex", 0), width)
            if new != old:
                requests.append({"updateTable": {"table": {"tableId": tb["tableId"], "range": new},
                                                 "fields": "range"}})
        if not requests:
            return
        try:
            self._sheets.spreadsheet.batch_update({"requests": requests})
        except Exception:
            logger.warning("Jadval (Table) chegarasini kengaytirib bo'lmadi", exc_info=True)

    @staticmethod
    def _bg_request(ws, row: int, width: int, color: Optional[Dict[str, float]]) -> Dict[str, Any]:
        """Qator fon rangi. color=None: qo'lda berilgan fon olib tashlanadi (jadval ranglari qoladi)."""
        cell = {"userEnteredFormat": {"backgroundColor": color}} if color else {}
        return {"repeatCell": {
            "range": {"sheetId": ws.id, "startRowIndex": row - 1, "endRowIndex": row,
                      "startColumnIndex": 0, "endColumnIndex": width},
            "cell": cell, "fields": "userEnteredFormat.backgroundColor"}}

    def _append(self, title: str, key_needles: Tuple[str, ...], items: List[Dict[int, Any]],
                formula_cols: Sequence[int], never_write: Sequence[int] = (),
                highlight: Sequence[int] = (), insert_day: Optional[date] = None) -> List[int]:
        """`items`: har biri {ustun_indeksi: qiymat}. Kalit ustundagi oxirgi to'ldirilgan qatordan keyin yoziladi.
        `formula_cols` dagi ustunlar 2-qatordagi (namuna) formula bilan to'ldiriladi (copyPaste PASTE_FORMULA).
        `never_write` ustunlariga qiymat yozilmaydi. Qaytaradi: yozilgan qator raqamlari (1 dan)."""
        ws = self._ws(title)
        values = ws.get_all_values()
        h = _header_index(values, *key_needles)
        header = values[h] if values else []
        key_col = _find_col(header, *key_needles)
        if key_col is None:
            key_col = 0
        n = len(items)
        width = max(_width(header), max((c + 1 for it in items for c in it), default=0))
        template_row = h + 2                                     # birinchi ma'lumot qatori (odatda 2)
        # 📅 xronologik joy (sheet_rows): o'tgan sana — yangiroq qatorlar USTIGA, aks holda oxiriga; oxirida «Итого»
        # bo'lsa — uning ustiga. Table1 / Table2 va boshqa varaqlardagi SUMIFS diapazonlari o'zi suriladi.
        # Qoldiq varag'ida (insert_day=None) sana yo'q — har doim oxiriga.
        date_col = _find_col(header, "Дата")
        year = (insert_day or self.today()).year
        slot = sheet_rows.find_slot(values, 0 if date_col is None else date_col, insert_day, h + 1,
                                    read=lambda v: to_date(v, year) or sheet_rows.to_date(v),   # formatsiz «46371» ham
                                    filled=lambda row: bool(str(_cell(row, key_col)).strip()),
                                    totals_row=date_col is not None)
        first, inserted = slot.row, slot.opened
        if inserted:
            sheet_rows.open_rows(ws, slot, max([width] + [len(r) for r in values]), n, self._sheets.spreadsheet, h + 1)
            if template_row >= first and slot.has_data:
                template_row += n                                # namuna qatori pastga surildi
            values = values[:first - 1] + [[] for _ in range(n)] + values[first - 1:]
        else:
            if ws.row_count < first + n - 1:
                ws.add_rows(first + n - 1 - ws.row_count + 20)
            self._expand_table(ws, h, first + n - 1)             # yangi qatorlar jadval ichida bo'lsin

        data = []
        for k, item in enumerate(items):
            r = first + k
            for c, v in item.items():
                if c in never_write:
                    continue
                data.append({"range": rowcol_to_a1(r, c + 1), "values": [[v]]})
        if data:
            ws.batch_update(data, value_input_option=ValueInputOption.user_entered)

        requests: List[Dict[str, Any]] = []
        # nusxa olinadigan qatorlar: namuna qatorining o'ziga yozilsa (bo'sh varaq) — undan keyingilari
        dst_first, dst_n = (first + 1, n - 1) if first == template_row else (first, n)
        if dst_n > 0 and width:
            # 2-qatorning formati (sana ko'rinishi, raqam formati) va ochiladigan ro'yxatlari
            for paste in ("PASTE_FORMAT", "PASTE_DATA_VALIDATION"):
                requests.append({"copyPaste": {
                    "source": {"sheetId": ws.id, "startRowIndex": template_row - 1, "endRowIndex": template_row,
                               "startColumnIndex": 0, "endColumnIndex": width},
                    "destination": {"sheetId": ws.id, "startRowIndex": dst_first - 1, "endRowIndex": dst_first - 1 + dst_n,
                                    "startColumnIndex": 0, "endColumnIndex": width},
                    "pasteType": paste}})
        if width:
            for k in range(n):
                # namunadagi sariq fon ko'chib o'tmasin; "narxi keyin" qatorlari sariq bo'yaladi
                requests.append(self._bg_request(ws, first + k, width, YELLOW if k in highlight else None))
        if formula_cols and dst_n > 0:
            tpl = ws.get(f"{template_row}:{template_row}", value_render_option=ValueRenderOption.formula)
            tpl_row = tpl[0] if tpl else []
            for c in formula_cols:
                f = _cell(tpl_row, c)
                if not (isinstance(f, str) and f.startswith("=")) or f.upper().startswith("=ARRAYFORMULA"):
                    continue
                # oldindan to'ldirilgan formulani buzmaslik uchun: bo'sh kataklargagina qo'yiladi
                if not inserted and any(str(_cell(values[r - 1], c)).strip()
                                        for r in range(dst_first, dst_first + dst_n) if r - 1 < len(values)):
                    continue
                requests.append({"copyPaste": {
                    "source": {"sheetId": ws.id, "startRowIndex": template_row - 1, "endRowIndex": template_row,
                               "startColumnIndex": c, "endColumnIndex": c + 1},
                    "destination": {"sheetId": ws.id, "startRowIndex": dst_first - 1, "endRowIndex": dst_first - 1 + dst_n,
                                    "startColumnIndex": c, "endColumnIndex": c + 1},
                    "pasteType": "PASTE_FORMULA",
                }})
        date_col = _find_col(header, "Дата")
        if date_col is not None and title in (self.inflow_tab, self.outflow_tab):
            # 📅 «Дата» — har doim DATE «dd.MM.yyyy» (qo'shni pul ustunidan «46,372 uzs» meros qilinmaydi)
            from app.services.sheet_dates import date_format_request
            requests.append(date_format_request(ws.id, date_col, first - 1, first - 1 + n))
        if title == self.inventory_tab:
            # 💵 Остатки: Средняя цена / Сумма остатка / Сумма расхода — har yozuvda «500,000 uzs» (shu batch ichida)
            from app.services.sheet_format import inventory_requests
            requests += inventory_requests(ws.id, values[:max(h + 1, 1)])
        if requests:
            self._sheets.spreadsheet.batch_update({"requests": requests})
        return list(range(first, first + n))

    def _inflow_sync(self, items: List[InflowItem], day: str, past: Optional[date] = None) -> List[int]:
        ws = self._ws(self.inflow_tab)
        top = ws.get_values("A1:Z5")
        hidx = _header_index(top, "Наименование товара", "наименование")
        header = top[hidx] if top else []
        c = {
            "date": _find_col(header, "Дата"),
            "name": _find_col(header, "Наименование товара", "наименование"),
            "unit": _find_col(header, "Ед. изм.", "ед. изм", "ед.изм"),
            "qty": _find_col(header, "Количество", "кол"),
            "price": _find_col(header, "Цена за ед. (сум)", "цена за ед", "цена"),
            "total": _find_col(header, "Общая сумма (сум)", "общая сумма", "сумма"),
            "sup": _find_col(header, "Поставщик / Примечание", "поставщик", "примечание"),
        }
        defaults = {"date": 0, "name": 1, "unit": 2, "qty": 3, "price": 4, "total": 5, "sup": 6}
        c = {k: (v if v is not None else defaults[k]) for k, v in c.items()}
        rows = []
        later = []                                   # "narxi keyin kiritiladi": sariq bo'yaladi
        for k, it in enumerate(items):
            unpriced = not it.price
            if unpriced:
                later.append(k)
            rows.append({c["date"]: day, c["name"]: it.name, c["unit"]: it.unit, c["qty"]: num_out(it.qty),
                         c["price"]: "" if unpriced else num_out(round(it.price, 2)),
                         c["total"]: "" if unpriced else num_out(round(it.total, 2)),
                         c["sup"]: it.supplier})
        tpl = ws.get("{0}:{0}".format(hidx + 2), value_render_option=ValueRenderOption.formula)
        tpl_total = _cell(tpl[0] if tpl else [], c["total"])
        if isinstance(tpl_total, str) and tpl_total.startswith("="):
            # "Общая сумма" varaqda formula bilan hisoblanadi: qiymat emas, formula ko'chiriladi
            return self._append(self.inflow_tab, ("Наименование товара", "наименование"), rows,
                                formula_cols=[c["total"]], never_write=[c["total"]], highlight=later,
                                insert_day=past)
        return self._append(self.inflow_tab, ("Наименование товара", "наименование"), rows, formula_cols=[],
                            highlight=later, insert_day=past)

    def _outflow_sync(self, items: List[OutflowItem], day: str, past: Optional[date] = None) -> List[int]:
        top = self._ws(self.outflow_tab).get_values("A1:Z5")
        header = top[_header_index(top, "Наименование товара", "наименование")] if top else []
        c = {
            "date": _find_col(header, "Дата"),
            "name": _find_col(header, "Наименование товара", "наименование"),
            "qty": _find_col(header, "Количество расхода", "количество", "кол"),
            "purpose": _find_col(header, "Заказ / Цех / На какое изделие", "заказ", "цех", "изделие"),
            "who": _find_col(header, "Ответственный", "ответствен"),
        }
        defaults = {"date": 0, "name": 1, "qty": 2, "purpose": 3, "who": 4}
        c = {k: (v if v is not None else defaults[k]) for k, v in c.items()}
        sum_col = _find_col(header, "Сумма расхода (сум)", "сумма расхода", "сумма")
        sum_col = 5 if sum_col is None else sum_col
        rows = [{c["date"]: day, c["name"]: it.name, c["qty"]: num_out(it.qty), c["purpose"]: it.purpose,
                 c["who"]: it.recipient} for it in items]
        # "Сумма расхода" — varaq formulasi: hech qachon qiymat yozilmaydi, faqat formula ko'chiriladi
        return self._append(self.outflow_tab, ("Наименование товара", "наименование"), rows,
                            formula_cols=[sum_col], never_write=[sum_col], insert_day=past)

    def _past(self, day: Optional[date]) -> Optional[date]:
        """O'tgan sana (bugundan oldin) — xronologik joyga; kelajak sana qabul qilinmaydi."""
        if day is None:
            return None
        if day > self.today():
            raise ValueError("future date")
        return day if day < self.today() else None

    async def save_inflow(self, items: List[InflowItem], day: Optional[date] = None) -> List[int]:
        past = self._past(day)
        iso = (past or self.today()).isoformat()
        await undo.suppression_note([i.name for i in items])
        rows = await self._sheets.run(self._inflow_sync, items, iso, past)
        self.invalidate()
        await self._saved("in", items, rows, iso, [i.supplier for i in items])
        await self._paid_log([iso], [[iso, i.name, float(i.qty)] for i in items if party_is_cash(i.supplier)])
        from app.services import audit_trail
        await audit_trail.log("inflow", ", ".join(i.name for i in items)[:200], {"date": iso, "items": [
            {"name": i.name, "qty": i.qty, "unit": i.unit, "price": i.price, "supplier": i.supplier} for i in items]})
        return rows

    async def _paid_log(self, days: Sequence[Any], fresh: Sequence[Sequence[Any]] = ()) -> None:
        """🟢 «Долги магазинам» dagi to'langan xaridlar izi «Приход» ga moslanadi (qarz va balans o'zgarmaydi).
        Xato kirimni bekor qilmaydi."""
        debts = getattr(self, "debts", None)
        if debts is None or not hasattr(debts, "sync_paid"):
            return
        from app.services.pay_report import payment_of
        from app.services.supplier_debts import paid_desc
        base = getattr(self, "inflow_base", None)
        for year in sorted({int(str(d)[:4]) for d in days if d} or {self.today().year}):
            try:
                title = self.year_title(base, year) if base else None
                entries = await self._sheets.run(self._entries_sync, "in", title)
                live = []
                for e in entries:
                    paid = payment_of(e.party)
                    if paid is None or e.day is None or e.day.year != year:
                        continue
                    method, payer, store = paid
                    store = "" if is_no_store(store) else store
                    label = "Karta" if method == "karta" else "Naqd"
                    amount = round(float(e.total or (e.qty or 0) * (e.price or 0)), 2)
                    live.append([e.day.isoformat(), store, paid_desc(e.name, e.qty, e.unit), amount,
                                 f"{label} · {payer}" if payer else label, e.name, float(e.qty or 0)])
                await debts.sync_paid(year, live, [list(f) for f in fresh if int(str(f[0])[:4]) == year])
            except Exception:
                logger.warning("🟢 To'langan xaridlar jurnalini yangilab bo'lmadi (%s)", year, exc_info=True)

    async def save_outflow(self, items: List[OutflowItem], day: Optional[date] = None) -> List[int]:
        past = self._past(day)
        iso = (past or self.today()).isoformat()
        await undo.suppression_note([i.name for i in items])
        rows = await self._sheets.run(self._outflow_sync, items, iso, past)
        self.invalidate()
        await self._saved("out", items, rows, iso, [i.recipient for i in items])
        from app.services import audit_trail
        await audit_trail.log("outflow", ", ".join(i.name for i in items)[:200], {"date": iso, "items": [
            {"name": i.name, "qty": i.qty, "unit": i.unit, "recipient": i.recipient, "purpose": i.purpose}
            for i in items]})
        return rows

    async def _saved(self, kind: str, items: Sequence[Any], rows: Sequence[int], iso: str, party: Sequence[str]) -> None:
        """Yozuvdan keyin: ↩️ teskari qadam va ⚡ shaxsiy tezkor tanlov hisobi."""
        rows = list(rows or [])
        for i, it in enumerate(items):
            undo.note(k="entry", e={"kind": kind, "row": rows[i] if i < len(rows) else 0, "iso": iso, "name": it.name,
                                    "qty": it.qty})
        if self.usage is not None and not any(p in (ADJ_IN_NOTE, ADJ_OUT_NOTE) for p in party):
            await self.usage.bump([_key(i.name) for i in items], kind, self.today())

    async def low_stock(self, names: Sequence[str]) -> List[Product]:
        """Saqlangandan keyin: qoldig'i Мин. остаток ga teng yoki undan kam bo'lib qolganlari."""
        keys = {_key(n) for n in names}
        return [p for p in await self.catalog(force=True) if _key(p.name) in keys and p.is_low]

    # ---------- mahsulotlar katalogi ----------
    # ---------- 💰 narxi yo'q tovarlar ----------
    @staticmethod
    def _inflow_cols(header: Sequence[Any]) -> Dict[str, Optional[int]]:
        return {
            "date": _find_col(header, "Дата"),
            "name": _find_col(header, "Наименование товара", "наименование"),
            "unit": _find_col(header, "Ед. изм.", "ед. изм", "ед.изм"),
            "qty": _find_col(header, "Количество", "кол"),
            "price": _find_col(header, "Цена за ед. (сум)", "цена за ед", "цена"),
            "total": _find_col(header, "Общая сумма (сум)", "общая сумма", "сумма"),
            "sup": _find_col(header, "Поставщик / Примечание", "поставщик", "примечание"),
        }

    def _unpriced_sync(self) -> List[UnpricedRow]:
        try:
            values = self._values(self._ws(self.inflow_tab))
        except WorksheetNotFound:
            return []
        if not values:
            return []
        h = _header_index(values, "Наименование товара", "наименование")
        c = self._inflow_cols(values[h])
        if c["name"] is None or c["price"] is None:
            return []
        year = self.today().year
        out = []
        for i, row in enumerate(values[h + 1:], start=h + 2):
            name = str(_cell(row, c["name"])).strip()
            qty = parse_number(_cell(row, c["qty"])) or 0.0
            if not name or qty <= 0 or parse_number(_cell(row, c["price"])):
                continue
            out.append(UnpricedRow(row=i, day=to_date(_cell(row, c["date"]), year), name=name,
                                   unit=str(_cell(row, c["unit"])).strip() or "шт", qty=qty,
                                   supplier=str(_cell(row, c["sup"])).strip()))
        return out

    async def unpriced(self) -> List[UnpricedRow]:
        """Приход dagi narxi bo'sh yoki 0 bo'lgan qatorlar (eng eskisi birinchi)."""
        return await self._sheets.run(self._unpriced_sync)

    def _set_price_sync(self, row: int, name: str, price: float) -> float:
        ws = self._ws(self.inflow_tab)
        values = self._values(ws)
        h = _header_index(values, "Наименование товара", "наименование")
        header = values[h] if values else []
        c = self._inflow_cols(header)
        if c["price"] is None or row - 1 >= len(values) or row - 1 <= h \
                or _key(_cell(values[row - 1], c["name"])) != _key(name):
            raise NotFoundError(name)                 # qator surilgan yoki o'chirilgan
        qty = parse_number(_cell(values[row - 1], c["qty"])) or 0.0
        data = [{"range": rowcol_to_a1(row, c["price"] + 1), "values": [[num_out(round(price, 2))]]}]
        requests = [self._bg_request(ws, row, max(_width(header), 1), None)]      # sariq fon olib tashlanadi
        if c["total"] is not None:
            tpl = ws.get("{0}:{0}".format(h + 2), value_render_option=ValueRenderOption.formula)
            cur = ws.get("{0}:{0}".format(row), value_render_option=ValueRenderOption.formula)
            tpl_total = _cell(tpl[0] if tpl else [], c["total"])
            cur_total = _cell(cur[0] if cur else [], c["total"])
            if isinstance(cur_total, str) and cur_total.startswith("="):
                pass                                   # jami summa formulasi o'zi qayta hisoblaydi
            elif isinstance(tpl_total, str) and tpl_total.startswith("=") and row != h + 2:
                requests.append({"copyPaste": {        # formula 2-qatordan ko'chiriladi
                    "source": {"sheetId": ws.id, "startRowIndex": h + 1, "endRowIndex": h + 2,
                               "startColumnIndex": c["total"], "endColumnIndex": c["total"] + 1},
                    "destination": {"sheetId": ws.id, "startRowIndex": row - 1, "endRowIndex": row,
                                    "startColumnIndex": c["total"], "endColumnIndex": c["total"] + 1},
                    "pasteType": "PASTE_FORMULA"}})
            else:
                data.append({"range": rowcol_to_a1(row, c["total"] + 1),
                             "values": [[num_out(round(qty * price, 2))]]})
        ws.batch_update(data, value_input_option=ValueInputOption.user_entered)
        self._sheets.spreadsheet.batch_update({"requests": requests})
        return qty * price

    async def set_price(self, row: int, name: str, price: float) -> float:
        """Narxi keyin kiritilgan qatorga narx yoziladi, jami summa yangilanadi, sariq belgi olinadi."""
        total = await self._sheets.run(self._set_price_sync, row, name, price)
        self.invalidate()
        await self._paid_log([self.today()])
        return total

    # ---------- kun bo'yicha yozuvlar ----------
    def _day_counts_sync(self, day: date) -> Tuple[int, int]:
        counts = []
        for title in (self.inflow_tab, self.outflow_tab):
            try:
                values = self._values(self._ws(title))
            except WorksheetNotFound:
                counts.append(0)
                continue
            if not values:
                counts.append(0)
                continue
            h = _header_index(values, "Наименование товара", "наименование")
            c_date = _find_col(values[h], "Дата")
            c_name = _find_col(values[h], "Наименование товара", "наименование")
            counts.append(sum(1 for row in values[h + 1:]
                              if str(_cell(row, c_name)).strip() and to_date(_cell(row, c_date), day.year) == day))
        return counts[0], counts[1]

    async def day_counts(self, day: date) -> Tuple[int, int]:
        """(Приход qatorlari, Расход qatorlari) soni — `day` sanasi bilan."""
        return await self._sheets.run(self._day_counts_sync, day)

    async def stock_value(self, fresh: bool = True) -> float:
        """Ombordagi jami qoldiq qiymati (Сумма остатка, bo'lmasa qoldiq × o'rtacha narx).
        fresh=False: 60 soniyalik katalog keshidan (Dashboard)."""
        return sum(p.value or p.stock * p.avg_price for p in await self.catalog(force=fresh))

    async def category_values(self, out_rows: Sequence[Any]) -> Dict[str, Tuple[float, float]]:
        """Kategoriya -> (ombordagi qoldiq qiymati, davrdagi sarf qiymati).
        `out_rows`: flows_store dagi Расход yozuvlari (label, qty, amount). Сумма расхода bo'lmasa —
        miqdor × o'rtacha narx."""
        catalog = await self.catalog()
        by_name = {_key(p.name): p for p in catalog}
        out: Dict[str, List[float]] = {}
        for p in catalog:
            agg = out.setdefault(p.category or "", [0.0, 0.0])
            agg[0] += p.value or p.stock * p.avg_price
        for r in out_rows:
            p = by_name.get(_key(getattr(r, "label", "")))
            amount = float(getattr(r, "amount", 0) or 0)       # «Сумма расхода» = miqdor × narx (tayyor)
            value = amount if amount else float(getattr(r, "qty", 0) or 0) * (p.avg_price if p else 0.0)
            agg = out.setdefault(p.category if p and p.category else "", [0.0, 0.0])
            agg[1] += value
        return {k: (v[0], v[1]) for k, v in sorted(out.items(), key=lambda kv: -kv[1][0])}

    async def low_items(self) -> List[Product]:
        return [p for p in await self.catalog() if p.is_low]

    # ---------- kategoriyalar ----------
    async def sheet_categories(self) -> List[str]:
        """`Категория` ustunida uchraydigan nomlar (katalogdagi kabi yozilishida)."""
        return await self.categories()

    async def all_categories(self) -> List[str]:
        """Umumiy ro'yxat (saqlangan tartibda) + jadvalda uchragan, lekin ro'yxatda yo'q kategoriyalar."""
        stored = await self.cat_store.names() if self.cat_store is not None else []
        return merge_categories(stored, await self.categories())

    async def add_category(self, name: str) -> bool:
        if self.cat_store is None:
            return False
        if any(cat_key(c) == cat_key(name) for c in await self.cat_store.names()):
            return False                          # boshqa yozuvda (lotin / kirill) allaqachon bor
        return await self.cat_store.add(name)

    async def delete_category(self, name: str) -> None:
        if self.cat_store is not None:
            for c in await self.cat_store.names():
                if cat_key(c) == cat_key(name):
                    await self.cat_store.delete(c)

    async def category_counts(self) -> Dict[str, int]:
        """kategoriya (casefold) -> shu bo'limdagi mahsulotlar soni (lotin / kirill yozilishlari birga)."""
        groups: Dict[str, int] = {}
        names = set()
        for p in await self.catalog(force=True):
            if p.category:
                names.add(p.category)
                groups[cat_key(p.category)] = groups.get(cat_key(p.category), 0) + 1
        names |= {d.name for d in map(default_category, names) if d is not None}
        names |= set(await self.cat_store.names()) if self.cat_store is not None else set()
        return {_key(n): groups[cat_key(n)] for n in names if cat_key(n) in groups}

    def _rename_category_sync(self, old: str, new: str) -> int:
        ws = self._ws(self.inventory_tab)
        values = ws.get_all_values()
        if not values:
            return 0
        h = _header_index(values, "Наименование товара", "наименование")
        col = self._inv_cols(values[h])["category"]
        if col is None:
            return 0
        data = [{"range": rowcol_to_a1(i + 1, col + 1), "values": [[new]]}
                for i, row in enumerate(values) if i > h and _key(_cell(row, col)) == _key(old)]
        if data:
            ws.batch_update(data, value_input_option=ValueInputOption.raw)
        return len(data)

    async def rename_category(self, old: str, new: str) -> int:
        """Ro'yxatda va `Категория` ustunidagi barcha mos kataklarda yangi nom. O'zgargan kataklar soni."""
        n = await self._sheets.run(self._rename_category_sync, old, new)
        if self.cat_store is not None:
            same = [c for c in await self.cat_store.names() if cat_key(c) == cat_key(old)] or [old]
            await self.cat_store.rename(same[0], new)
            for c in same[1:]:                     # boshqa yozuvdagi takrori ro'yxatdan chiqadi
                if _key(c) != _key(new):
                    await self.cat_store.delete(c)
        self.invalidate()
        return n

    # ---------- ustunlar migratsiyasi (ishlab turgan jadvalni buzmasdan) ----------
    def _add_columns(self, ws, values: List[List[Any]], h: int, names: Sequence[str]) -> List[int]:
        """Yetishmagan ustunlarni jadval OXIRIGA qo'shadi (o'rtaga hech qachon). Qo'shilgan ustun indekslari."""
        if not names:
            return []
        header = values[h] if values else []
        width = _width(header)
        added = [width + k for k in range(len(names))]
        if ws.col_count < width + len(names):
            ws.add_cols(width + len(names) - ws.col_count)
        ws.batch_update([{"range": rowcol_to_a1(h + 1, col + 1), "values": [[name]]}
                         for col, name in zip(added, names)], value_input_option=ValueInputOption.raw)
        last = max([h + 1] + [i + 1 for i, r in enumerate(values) if any(str(v).strip() for v in r)])
        self._expand_table(ws, h, last, width + len(names))
        return added

    def _migrate_sync(self) -> List[str]:
        done: List[str] = []
        # --- Остатки и Расходы ---
        inv = self._ws(self.inventory_tab)
        values = inv.get_all_values()
        if not values:
            return done
        h = _header_index(values, "Наименование товара", "наименование")
        header = list(values[h])
        if _find_col(header, "Мин. остаток") is None:
            for i, v in enumerate(header):
                if _key(v).startswith("мин. норматив"):
                    inv.update_cell(h + 1, i + 1, "Мин. остаток")              # joyida qayta nomlanadi
                    header[i] = "Мин. остаток"
                    done.append(f"{self.inventory_tab}: Мин. остаток")
                    break
        wanted = (("Категория", ("Категория",)),
                  ("В упаковке (шт)", ("В упаковке (шт)", "в упаковке")),
                  ("Сумма расхода (сум)", ("Сумма расхода (сум)", "сумма расхода")))
        missing = [name for name, needles in wanted if _find_col(header, *needles) is None]
        added = self._add_columns(inv, values, h, missing)
        cols = self._inv_cols(header)
        out_qty = _find_col(header, "Всего Расход (Кол-во)", "всего расход")
        data_rows = [i + 1 for i, r in enumerate(values) if i > h and str(_cell(r, cols["name"])).strip()]
        for name, col in zip(missing, added):
            done.append(f"{self.inventory_tab}: {name}")
            if name == "Сумма расхода (сум)" and out_qty is not None and cols["avg"] is not None and data_rows:
                q, a = _col_letter(out_qty), _col_letter(cols["avg"])
                inv.batch_update([{"range": rowcol_to_a1(r, col + 1), "values": [[f"=IFERROR({q}{r}*{a}{r}, 0)"]]}
                                  for r in data_rows], value_input_option=ValueInputOption.user_entered)

        # --- Расход: Сумма расхода (сум) = miqdor × o'rtacha narx (Остатки и Расходы dan) ---
        try:
            out = self._ws(self.outflow_tab)
        except WorksheetNotFound:
            return done
        ovalues = out.get_all_values()
        if not ovalues:
            return done
        oh = _header_index(ovalues, "Наименование товара", "наименование")
        oheader = ovalues[oh]
        if _find_col(oheader, "Сумма расхода (сум)", "сумма расхода") is None:
            col = self._add_columns(out, ovalues, oh, ["Сумма расхода (сум)"])[0]
            done.append(f"{self.outflow_tab}: Сумма расхода (сум)")
            c_name = _find_col(oheader, "Наименование товара", "наименование")
            c_qty = _find_col(oheader, "Количество расхода", "количество", "кол")
            if None not in (c_name, c_qty, cols["name"], cols["avg"]):
                n, q = _col_letter(c_name), _col_letter(c_qty)
                inv_name, inv_avg = _col_letter(cols["name"]), _col_letter(cols["avg"])
                tab = self.inventory_tab.replace("'", "''")
                rows = [i + 1 for i, r in enumerate(ovalues) if i > oh and str(_cell(r, c_name)).strip()] or [oh + 2]
                formula = "=IFERROR({q}{r}*INDEX('{tab}'!{avg}:{avg}, MATCH({n}{r}, '{tab}'!{nm}:{nm}, 0)), 0)"
                out.batch_update([{"range": rowcol_to_a1(r, col + 1),
                                   "values": [[formula.format(q=q, n=n, r=r, tab=tab, avg=inv_avg, nm=inv_name)]]}
                                  for r in rows], value_input_option=ValueInputOption.user_entered)
        return done

    # ---------- summalar: butun songacha yaxlitlash (ROUND(..., 0)) ----------
    def _round_column_sync(self, title: str, needles: Tuple[str, ...]) -> int:
        """Ustundagi har bir formula `=ROUND(<formula>, 0)` ga o'raladi (allaqachon o'ralganlariga tegilmaydi).
        2-qator ham o'raladi — yangi qatorlar shu namunadan ko'chirilgani uchun ular ham yaxlit bo'ladi."""
        try:
            ws = self._ws(title)
        except WorksheetNotFound:
            return 0
        values = ws.get_all_values(value_render_option=ValueRenderOption.formula)
        if not values:
            return 0
        h = _header_index(values, "Наименование товара", "наименование")
        col = _find_col(values[h], *needles)
        if col is None:
            return 0
        data = []
        for r, row in enumerate(values[h + 1:], start=h + 2):
            f = _cell(row, col)
            if isinstance(f, str) and f.startswith("=") and not f.upper().startswith(ROUND_MARK):
                data.append({"range": rowcol_to_a1(r, col + 1), "values": [[f"=ROUND({f[1:]}, 0)"]]})
        if data:
            ws.batch_update(data, value_input_option=ValueInputOption.user_entered)
        return len(data)

    def _round_sync(self) -> List[str]:
        done = []
        for title, needles in ((self.inventory_tab, ("Сумма расхода (сум)", "сумма расхода")),
                               (self.inventory_tab, ("Сумма остатка (сум)", "сумма остатка")),
                               (self.inventory_tab, ("Сумма прихода (сум)", "сумма прихода")),
                               (self.outflow_tab, ("Сумма расхода (сум)", "сумма расхода"))):
            n = self._round_column_sync(title, needles)
            if n:
                done.append(f"{title}: {needles[0]} ROUND ({n})")
        return done

    # ---------- ❌ qoldiq manfiy bo'lmasin: Google Sheets ning o'zida (qo'lda tahrirlash ham rad etiladi) ----------
    @staticmethod
    def _dv_rule(formula: str, message: str) -> Dict[str, Any]:
        return {"condition": {"type": "CUSTOM_FORMULA", "values": [{"userEnteredValue": formula}]},
                "inputMessage": message, "strict": True, "showCustomUi": True}

    def _protect_sync(self) -> List[str]:
        """«Остатки и Расходы» → Остаток на складе: =E2>=0; «Расход» → Количество: >0 va jami qoldiq >= 0.
        Har ishga tushganda qayta qo'yiladi (idempotent). Bot yozuvlari o'zining keshsiz tekshiruvidan o'tadi."""
        done: List[str] = []
        ss = self._sheets.spreadsheet
        inv = self._ws(self.inventory_tab)
        top = inv.get_values("A1:Z5")
        h = _header_index(top, "Наименование товара", "наименование")
        cols = self._inv_cols(top[h] if top else [])
        if cols["stock"] is not None:
            c = cols["stock"]
            letter = _col_letter(c)
            req = {"setDataValidation": {
                "range": {"sheetId": inv.id, "startRowIndex": h + 1, "endRowIndex": max(inv.row_count, h + 2),
                          "startColumnIndex": c, "endColumnIndex": c + 1},
                "rule": self._dv_rule(f"={letter}{h + 2}>=0", STOCK_DV_MSG)}}
            try:
                ss.batch_update({"requests": [req]})
                done.append(f"{self.inventory_tab}: {letter} >= 0")
            except Exception as e:
                if "typed column" not in str(e):
                    logger.warning("«%s» qoldiq ustuniga Data Validation qo'yib bo'lmadi", self.inventory_tab,
                                   exc_info=True)
                else:
                    # Table3 da «Остаток на складе» — turli (DOUBLE) ustun: Google validatsiyaga ruxsat bermaydi.
                    # Formulali ustun: qo'lda o'zgartirishda ogohlantiruvchi himoya (warningOnly) qo'yiladi
                    done += self._protect_formula_col(inv, h, c, STOCK_DV_MSG)
        try:
            out, inf = self._ws(self.outflow_tab), self._ws(self.inflow_tab)
        except WorksheetNotFound:
            return done
        otop, itop = out.get_values("A1:Z5"), inf.get_values("A1:Z5")
        oh = _header_index(otop, "Наименование товара", "наименование")
        ih = _header_index(itop, "Наименование товара", "наименование")
        oc = self._entry_cols("out", otop[oh] if otop else [])
        ic = self._inflow_cols(itop[ih] if itop else [])
        if None in (oc["qty"], oc["name"], ic["qty"], ic["name"]):
            return done
        q, n = _col_letter(oc["qty"]), _col_letter(oc["name"])
        iq, ib = _col_letter(ic["qty"]), _col_letter(ic["name"])
        r = oh + 2
        it, ot = self.inflow_tab.replace("'", "''"), self.outflow_tab.replace("'", "''")
        formula = (f"=AND(ISNUMBER({q}{r}), {q}{r}>0, SUMIFS('{it}'!${iq}:${iq},'{it}'!${ib}:${ib},{n}{r})"
                   f"-SUMIFS('{ot}'!${q}:${q},'{ot}'!${n}:${n},{n}{r})>=0)")
        req = {"setDataValidation": {
            "range": {"sheetId": out.id, "startRowIndex": oh + 1, "endRowIndex": max(out.row_count, oh + 2),
                      "startColumnIndex": oc["qty"], "endColumnIndex": oc["qty"] + 1},
            "rule": self._dv_rule(formula, OUTFLOW_DV_MSG)}}
        try:
            ss.batch_update({"requests": [req]})
            done.append(f"{self.outflow_tab}: {q} (qoldiq >= 0)")
        except Exception:
            logger.warning("«%s» miqdor ustuniga Data Validation qo'yib bo'lmadi", self.outflow_tab, exc_info=True)
        # «Приход» miqdori: kirimni qo'lda kamaytirish ham qoldiqni manfiy qilmasin
        ri = ih + 2
        iformula = (f"=AND(ISNUMBER({iq}{ri}), {iq}{ri}>0, SUMIFS('{it}'!${iq}:${iq},'{it}'!${ib}:${ib},{ib}{ri})"
                    f"-SUMIFS('{ot}'!${q}:${q},'{ot}'!${n}:${n},{ib}{ri})>=0)")
        req = {"setDataValidation": {
            "range": {"sheetId": inf.id, "startRowIndex": ih + 1, "endRowIndex": max(inf.row_count, ih + 2),
                      "startColumnIndex": ic["qty"], "endColumnIndex": ic["qty"] + 1},
            "rule": self._dv_rule(iformula, INFLOW_DV_MSG)}}
        try:
            ss.batch_update({"requests": [req]})
            done.append(f"{self.inflow_tab}: {iq} (qoldiq >= 0)")
        except Exception:
            logger.warning("«%s» miqdor ustuniga Data Validation qo'yib bo'lmadi", self.inflow_tab, exc_info=True)
        return done

    def _protect_formula_col(self, ws, h: int, col: int, message: str) -> List[str]:
        """Bir marta: ustunga ogohlantiruvchi himoya (description bo'yicha takrorlanmaydi)."""
        ss = self._sheets.spreadsheet
        try:
            meta = ss.fetch_sheet_metadata(params={"fields": "sheets(properties(sheetId),protectedRanges(description))"})
            for sh in meta.get("sheets", []):
                if sh.get("properties", {}).get("sheetId") == ws.id and any(
                        p.get("description") == message for p in sh.get("protectedRanges", []) or []):
                    return []
            ss.batch_update({"requests": [{"addProtectedRange": {"protectedRange": {
                "range": {"sheetId": ws.id, "startRowIndex": h + 1, "startColumnIndex": col, "endColumnIndex": col + 1},
                "description": message, "warningOnly": True}}}]})
            return [f"{ws.title}: {_col_letter(col)} (ogohlantiruvchi himoya)"]
        except Exception:
            logger.warning("«%s» ustuniga himoya qo'yib bo'lmadi", ws.title, exc_info=True)
            return []

    # ---------- 🎞 Кромка ПВХ: mavjud «Кромка ...» mahsulotlari yangi kategoriyaga (bir marta) ----------
    def _kromka_migrate_sync(self) -> int:
        meta = self._sheets.spreadsheet.fetch_sheet_metadata(params={"fields": "developerMetadata(metadataKey)"})
        if any(m.get("metadataKey") == KROMKA_MARKER for m in meta.get("developerMetadata", []) or []):
            return 0
        ws = self._ws(self.inventory_tab)
        values = ws.get_all_values()
        n = 0
        if values:
            h = _header_index(values, "Наименование товара", "наименование")
            cols = self._inv_cols(values[h])
            if cols["name"] is not None and cols["category"] is not None:
                data = []
                for r, row in enumerate(values[h + 1:], start=h + 2):
                    name = str(_cell(row, cols["name"])).strip()
                    if is_kromka(name) and str(_cell(row, cols["category"])).strip() != KROMKA_CATEGORY:
                        data.append({"range": rowcol_to_a1(r, cols["category"] + 1), "values": [[KROMKA_CATEGORY]]})
                if data:
                    ws.batch_update(data, value_input_option=ValueInputOption.raw)
                n = len(data)
        self._sheets.spreadsheet.batch_update({"requests": [{"createDeveloperMetadata": {"developerMetadata": {
            "metadataKey": KROMKA_MARKER, "metadataValue": self.today_str(), "location": {"spreadsheet": True},
            "visibility": "DOCUMENT"}}}]})
        return n

    async def migrate_schema(self) -> List[str]:
        """Ishga tushganda: yetishmagan ustunlar jadval oxiriga qo'shiladi. Qayta chaqirish xavfsiz (idempotent)."""
        done = await self._sheets.run(self._migrate_sync)
        try:
            done += await self._sheets.run(self._round_sync)
        except Exception:
            logger.warning("Summalarni ROUND ga o'rab bo'lmadi", exc_info=True)
        try:
            protected = await self._sheets.run(self._protect_sync)          # har safar (idempotent) — faqat log
            if protected:
                logger.info("Manfiy qoldiq himoyasi (Data Validation): %s", "; ".join(protected))
        except Exception:
            logger.warning("Manfiy qoldiq himoyasini qo'yib bo'lmadi", exc_info=True)
        try:
            if await self._sheets.run(self._dir_reorder_sync):            # 🗂 Ответственные | RU | UZ | Кирилл
                logger.info("Справочник: ustunlar tartibi yangilandi")
        except Exception:
            logger.warning("Справочник ustunlarini qayta tartiblab bo'lmadi", exc_info=True)
        try:
            filled = await self._sheets.run(self._dir_lang_sync)          # 🌐 Справочник uz / кирилл ustunlari
            if filled:
                logger.info("Справочник: %s ta uz / кирилл nom to'ldirildi", filled)
        except Exception:
            logger.warning("Справочник uz / кирилл ustunlarini yaratib bo'lmadi", exc_info=True)
        try:
            moved = await self._sheets.run(self._kromka_migrate_sync)
            if moved:
                done.append(f"{self.inventory_tab}: {moved} ta kromka -> {KROMKA_CATEGORY}")
        except Exception:
            logger.warning("Kromka kategoriyasini yangilab bo'lmadi", exc_info=True)
        try:                                     # 💵 Остатки и Расходы: pul ustunlari «500,000 uzs» (idempotent)
            from app.services import sheet_format
            await sheet_format.retrofit(self, [self.inventory_tab], convert=True)
        except Exception:
            logger.warning("Остатки pul formatini qo'llab bo'lmadi", exc_info=True)
        if done:
            logger.info("Jadval ustunlari yangilandi: %s", "; ".join(done))
        self.invalidate()
        return done

    def _add_products_rows(self, header: Sequence[Any],
                           products: Sequence[Tuple[str, str, str, float, float]]) -> List[int]:
        """Остатки и Расходы ga bir nechta mahsulot: (nom, kategoriya, birlik, qadoqda, min. qoldiq).
        Kiritilmagan ustunlar (Всего Приход, Остаток, Статус ...) 2-qatordagi formulalar bilan to'ldiriladi,
        format / ochiladigan ro'yxatlar ko'chiriladi va Table3 chegarasi kengaytiriladi. Boshlang'ich qoldiq = 0."""
        cols = self._inv_cols(header)
        items: List[Dict[int, Any]] = []
        for name, category, unit, pack, min_stock in products:
            item: Dict[int, Any] = {}
            for key, val in (("name", name), ("category", category), ("unit", unit),
                             ("pack", num_out(pack)), ("min", num_out(min_stock))):
                if cols[key] is not None:
                    item[cols[key]] = val
            if cols["name"] is None:
                item[0] = name
            items.append(item)
        input_cols = set(items[0]) if items else set()
        formula_cols = [i for i in range(len(header)) if i not in input_cols]
        return self._append(self.inventory_tab, ("Наименование товара", "наименование"), items,
                            formula_cols=formula_cols)

    def _add_product_sync(self, name: str, category: str, unit: str, pack: float, min_stock: float) -> int:
        ws = self._ws(self.inventory_tab)
        values = ws.get_all_values()
        h = _header_index(values, "Наименование товара", "наименование")
        header = values[h] if values else []
        cols = self._inv_cols(header)
        for row in values[h + 1:]:
            if _key(_cell(row, cols["name"])) == _key(name):
                raise DuplicateError(name)
        row = self._add_products_rows(header, [(name, category, unit, pack, min_stock)])[0]
        try:
            self._dir_append_sync(PRODUCT, name)   # Справочник «Наименование товара» ga ham (Table4 ichida)
            self._dir_set_names_sync(name)         # + «Наименование (UZ Lotin)» / «(UZ Кирилл)» avtomatik
        except Exception:
            logger.warning("Yangi mahsulotni Справочник ga yozib bo'lmadi", exc_info=True)
        return row

    # ---------- 💰 mahsulot narxini belgilash / o'zgartirish ----------
    def _price_target_sync(self, name: str) -> Optional[Dict[str, Any]]:
        """Приход dagi shu mahsulotning qaysi qatoriga narx yoziladi: eng oxirgi NARXSIZ qator, bo'lmasa eng
        oxirgi qator. Qator yo'q bo'lsa None."""
        values = self._values(self._ws(self.inflow_tab))
        if not values:
            return None
        h = _header_index(values, "Наименование товара", "наименование")
        c = self._inflow_cols(values[h])
        rows = [(i, r) for i, r in enumerate(values[h + 1:], start=h + 2) if _key(_cell(r, c["name"])) == _key(name)]
        if not rows:
            return None
        unpriced = [(i, r) for i, r in rows if not parse_number(_cell(r, c["price"]))]
        row, r = (unpriced or rows)[-1]
        return {"row": row, "name": str(_cell(r, c["name"])).strip(), "qty": parse_number(_cell(r, c["qty"])) or 0.0,
                "old_price": parse_number(_cell(r, c["price"])), "unit": str(_cell(r, c["unit"])).strip(),
                "day": to_date(_cell(r, c["date"]), self.today().year), "was_unpriced": bool(unpriced),
                "count": len(rows)}

    async def set_product_price(self, name: str, price: float) -> Dict[str, Any]:
        """Mahsulot narxi Приход orqali yangilanadi — «Остатки и Расходы» formulalari (SUMIFS, Средняя цена,
        Сумма остатка) o'zgartirilmaydi. Eng oxirgi narxsiz (bo'lmasa eng oxirgi) kirim qatoriga narx yoziladi.
        Kirim umuman bo'lmasa — hech narsa yozilmaydi ("no_history"): 0 miqdorli qator o'rtacha narxga ta'sir
        qilmaydi, narx esa keyingi Kirim da tavsiya sifatida eslab qolinadi."""
        target = await self._sheets.run(self._price_target_sync, name)
        if target is None:
            self._price_memory[_key(name)] = price
            return {"no_history": True, "price": price}
        await self._sheets.run(self._set_price_sync, target["row"], target["name"], price)
        self.invalidate()
        product = await self.product(name, force=True)
        target.update(price=price, avg=product.avg_price if product else None, no_history=False)
        return target

    # ---------- ✏️ mahsulot ma'lumotlarini tahrirlash ----------
    def _update_fields_sync(self, name: str, fields: Dict[str, Any]) -> None:
        """Остатки и Расходы dagi mahsulot qatori: unit / category / min (ustunlar sarlavha bo'yicha topiladi)."""
        ws = self._ws(self.inventory_tab)
        values = ws.get_all_values()
        h = _header_index(values, "Наименование товара", "наименование")
        cols = self._inv_cols(values[h] if values else [])
        row = next((i + 1 for i, r in enumerate(values) if i > h and _key(_cell(r, cols["name"])) == _key(name)), None)
        if row is None:
            raise NotFoundError(name)
        data = []
        for key, value in fields.items():
            if value is None or cols.get(key) is None:
                continue
            data.append({"range": rowcol_to_a1(row, cols[key] + 1),
                         "values": [[num_out(value) if key in ("min", "pack") else value]]})
        if data:
            ws.batch_update(data, value_input_option=ValueInputOption.user_entered)

    async def update_product(self, name: str, unit: Optional[str] = None, category: Optional[str] = None,
                             min_stock: Optional[float] = None, pack: Optional[float] = None) -> None:
        """Birlik, kategoriya, Мин. остаток yoki «В упаковке (шт)». Yangi birlik Справочник «Ед. изм.» ga ham."""
        await self._sheets.run(self._update_fields_sync, name,
                               {"unit": unit, "category": category, "min": min_stock, "pack": pack})
        if unit:
            try:
                await self.add_directory_value(UNIT_KIND, unit)      # bor bo'lsa — hech narsa qilinmaydi
            except Exception:
                logger.warning("Birlikni Справочник ga yozib bo'lmadi", exc_info=True)
        self.invalidate()

    async def add_product(self, name: str, category: str, unit: str, pack: float, min_stock: float,
                          by: str = "") -> int:
        row = await self._sheets.run(self._add_product_sync, name, category, unit, pack, min_stock)
        self.invalidate()
        undo.note(k="product", name=name)
        listener = getattr(self, "on_new_product", None)
        if listener is not None:                        # 🆕 sklad nazoratchisiga yangi_mahsulotlar.pdf
            try:
                catalog = await self.catalog(force=True)
                product = next((p for p in catalog if _key(p.name) == _key(name)), None)
                if product is not None:
                    asyncio.get_running_loop().create_task(listener(product, catalog, by))
            except Exception:
                logger.warning("Yangi mahsulot xabarini tayyorlab bo'lmadi", exc_info=True)
        return row

    def _rename_sync(self, old: str, new: str, manual: bool = False) -> Dict[str, int]:
        """Nom BARCHA varaqlarda bir vaqtda almashtiriladi (SUMIFS formulalari buzilmaydi)."""
        return self._rename_many_sync({old: new}, manual)

    def _rename_many_sync(self, mapping: Dict[str, str], manual: bool = False) -> Dict[str, int]:
        """Bir nechta nom bir vaqtda: Остатки / Приход / Расход / Справочник / Долги magazinam — har varaq bitta
        o'qish + bitta batch_update. Faqat matni haqiqatan farq qiladigan kataklar yoziladi (bo'shliqlar ham)."""
        ren = {_key(o): n for o, n in mapping.items() if str(o).strip() and str(n).strip()}
        changed: Dict[str, int] = {}
        if not ren:
            return changed
        inv = self._ws(self.inventory_tab)
        inv_values = inv.get_all_values()
        h = _header_index(inv_values, "Наименование товара", "наименование")
        name_col = self._inv_cols(inv_values[h] if inv_values else [])["name"]
        if not manual:
            for ok, new in ren.items():
                nk = _key(new)
                if nk != ok and any(_key(_cell(r, name_col)) == nk for r in inv_values[h + 1:]):
                    raise DuplicateError(new)
        targets = [(self.inventory_tab, True), (self.inflow_tab, True), (self.outflow_tab, True),
                   (self.directory_tab, False)]
        debts = getattr(self, "debts", None)                 # 💳 «Долги магазинам {yil}»: aynan shu nom yozilgan kataklar
        if debts is not None and getattr(debts, "ledger_tab", None):
            targets.append((debts.ledger_tab, False))
        for title, product_col_only in targets:
            try:
                ws = inv if title == self.inventory_tab else self._ws(title)
            except WorksheetNotFound:
                continue
            values = inv_values if title == self.inventory_tab else ws.get_all_values()
            hh = _header_index(values, "Наименование товара", "наименование")
            col = _find_col(values[hh], "Наименование товара", "наименование") if (values and product_col_only) else None
            data = []
            for ri, row in enumerate(values):
                if product_col_only and ri <= hh:
                    continue
                for ci, v in enumerate(row):
                    if product_col_only and col is not None and ci != col:
                        continue
                    new = ren.get(_key(v)) if v else None
                    if new is not None and str(v) != new:
                        data.append({"range": rowcol_to_a1(ri + 1, ci + 1), "values": [[new]]})
            if data:
                ws.batch_update(data, value_input_option=ValueInputOption.raw)
            changed[title] = len(data)
        return changed

    async def adjust_stock(self, name: str, delta: Optional[float] = None,
                           target: Optional[float] = None) -> Tuple[Product, float, float]:
        """⚖️ Qoldiqni to'g'rilash / aniq qiymatga o'rnatish. «Остатки и Расходы» = SUMIFS(Приход) − SUMIFS(Расход),
        shuning uchun qoldiq katagiga yozilmaydi: keshsiz o'qilgan joriy qoldiqdan `delta = target − stock` olinib,
        Приход ga «Корректировка остатка (+)» yoki Расход ga «Корректировка остатка (-)» qatori yoziladi. Keyin
        barcha keshlar tozalanadi va formula yangi qiymatni ko'rsatguncha (≤ ~4 s) qayta o'qiladi.
        Natija: (oldingi mahsulot, qo'llangan delta, yangi qoldiq)."""
        product = await self.product(name, force=True)
        if product is None:
            raise NotFoundError(name)
        if target is not None:
            delta = round(float(target) - product.stock, 4)
        delta = float(delta or 0)
        if abs(delta) < 1e-9:
            return product, 0.0, product.stock
        if product.stock + delta < -1e-9:
            raise NegativeStockError(product, -delta)
        if delta > 0:
            # o'rtacha narx bilan: «Средняя цена» o'zgarmaydi, «Сумма остатка» to'g'ri qoladi
            await self.save_inflow([InflowItem(name=product.name, unit=product.unit, qty=delta,
                                               price=product.avg_price or None, supplier=ADJ_IN_NOTE)])
        else:
            await self.save_outflow([OutflowItem(name=product.name, unit=product.unit, qty=-delta, purpose="",
                                                 recipient=ADJ_OUT_NOTE, stock_before=product.stock)])
        self.invalidate()
        expected = product.stock + delta
        after = None
        for i in range(4):
            after = await self.product(product.name, force=True)
            if after is None or abs(after.stock - expected) < 1e-6:
                break
            await asyncio.sleep(0.5 * (i + 1))           # formula qayta hisoblanishini kutish
        self.invalidate()
        return product, delta, (after.stock if after is not None else expected)

    async def rename_product(self, old: str, new: str, manual: bool = False,
                             lang: Optional[str] = None) -> Dict[str, int]:
        """✏️ Nom BARCHA varaqlarda (Остатки / Приход / Расход / Справочник / Долги магазинам) va SQLite qarz
        izohlarida. manual=True — nom jadvalda qo'lda o'zgartirilgan (sheet_sync): dublikat tekshiruvi yo'q.
        lang — bot foydalanuvchisining tili: kanonik (RU) nomni faqat «ru» tilidagi foydalanuvchi o'zgartiradi."""
        if lang is not None:
            from app.services.i18n_names import script_conflict
            if lang != "ru" or script_conflict(new, "ru"):
                raise LanguageLockError(lang, new)
        res = await self._sheets.run(self._rename_sync, old, new, manual)
        registry = getattr(self, "registry", None)            # 🗄 barqaror ID + nomli SQLite jadvallari
        if registry is not None:
            try:
                res.update({f"sqlite_{k}": v for k, v in (await registry.rename(old, new)).items()})
            except Exception:
                logger.warning("SQLite mahsulot reyestrida nomni yangilab bo'lmadi", exc_info=True)
        muted = getattr(self, "suppressions", None)           # 🔇 yashirish yangi nomga o'tadi
        if muted is not None:
            try:
                await muted.rename(old, new)
            except Exception:
                logger.warning("Yashirilgan mahsulot nomini yangilab bo'lmadi", exc_info=True)
        log = getattr(self, "product_log", None)
        if log is not None and not manual:
            try:
                await log.rename(old, new)
            except Exception:
                logger.warning("new_products dagi nomni yangilab bo'lmadi", exc_info=True)
        debts = getattr(self, "debts", None)
        if debts is not None and hasattr(debts, "rename_description"):
            try:
                res["sqlite_debts"] = await debts.rename_description(old, new)
            except Exception:
                logger.warning("Qarz izohlaridagi nomni yangilab bo'lmadi", exc_info=True)
        try:
            await self._sheets.run(self._dir_set_names_sync, new)     # 🌐 yangi nomning uz / кирилл ko'rinishi
        except Exception:
            logger.warning("Справочник uz / кирилл nomini yangilab bo'lmadi", exc_info=True)
        self.invalidate()
        return res

    def _dir_rows_sync(self) -> List[Tuple[int, str, str, str]]:
        """Справочник: [(qator, RU, UZ Lotin, UZ Кирилл)] — mahsulot reyestri uchun."""
        try:
            values = self._ws(self.directory_tab).get_all_values()
        except WorksheetNotFound:
            return []
        return dir_rows(values)

    def _names_sync(self, title: str, product_col_only: bool = True) -> List[str]:
        try:
            values = self._ws(title).get_all_values()
        except WorksheetNotFound:
            return []
        if not values:
            return []
        h = _header_index(values, "Наименование товара", "наименование")
        col = _find_col(values[h], "Наименование товара", "наименование")
        return [str(_cell(r, col)) for r in values[h + 1:] if col is not None and str(_cell(r, col)).strip()]

    def _canon_migrate_sync(self, canon) -> Dict[str, Any]:
        """📦 Kanonik 66 mahsulot: eski / xato yozilgan nomlar -> kanonik RU (barcha operatsion varaqlar, bitta
        batch_update har varaqqa), Справочник uz / кирилл ustunlari, yo'q mahsulotlar Справочник ga qo'shiladi.
        Ombor (Остатки) da bitta kanonik nomga tushadigan ikki qator birlashtirilmaydi — `conflicts`."""
        from app.services.product_catalog import _key as ckey, match_canon, plan_renames
        inv_names = self._names_sync(self.inventory_tab)
        dir_names = [ru for _r, ru, _u, _c in self._dir_rows_sync()]
        names = inv_names + dir_names + self._names_sync(self.inflow_tab) + self._names_sync(self.outflow_tab)
        mapping, conflicts, unmatched = plan_renames(names, inv_names)
        renamed_cells = self._rename_many_sync(mapping, manual=True) if mapping else {}
        ws = self._ws(self.directory_tab)
        values = ws.get_all_values()
        h, pcol, uzc, cyc = self._dir_lang_cols_sync(ws, values)
        values = ws.get_all_values()
        data, seen = [], set()
        for ri, row in enumerate(values[h + 1:], start=h + 1):
            i = match_canon(str(_cell(row, pcol)))
            if i is None or str(_cell(row, pcol)).strip() != canon[i][0]:
                continue
            seen.add(i)
            for col, want in ((uzc, canon[i][1]), (cyc, canon[i][2])):
                if str(_cell(row, col)) != want:
                    data.append({"range": rowcol_to_a1(ri + 1, col + 1), "values": [[want]]})
        if data:
            ws.batch_update(data, value_input_option=ValueInputOption.raw)
        added = []
        for i, (ru, uz, cy) in enumerate(canon):
            if i not in seen and not any(ckey(n) == ckey(ru) for n in dir_names + inv_names):
                if self._dir_set_names_sync(ru, uz, cy, auto=False):
                    added.append(ru)
        self._directory_ts = 0.0
        return {"renamed": mapping, "cells": renamed_cells, "conflicts": conflicts, "unmatched": unmatched,
                "localized": len(data), "added": added, "directory": self._dir_rows_sync()}

    def _delete_sync(self, name: str) -> int:
        ws = self._ws(self.inventory_tab)
        values = ws.get_all_values()
        h = _header_index(values, "Наименование товара", "наименование")
        col = self._inv_cols(values[h] if values else [])["name"]
        rows = [i + 1 for i, r in enumerate(values) if i > h and _key(_cell(r, col)) == _key(name)]
        if not rows:
            raise NotFoundError(name)
        data_rows = [i for i, r in enumerate(values) if i > h and str(_cell(r, col)).strip()]
        if len(data_rows) <= 1:
            raise LastProductError(name)
        row = rows[0]
        self._sheets.spreadsheet.batch_update({"requests": [{"deleteDimension": {"range": {
            "sheetId": ws.id, "dimension": "ROWS", "startIndex": row - 1, "endIndex": row}}}]})
        try:
            self._dir_remove_sync(PRODUCT, name)    # Справочник dan ham
        except Exception:
            logger.warning("Mahsulotni Справочник dan o'chirib bo'lmadi", exc_info=True)
        return row

    # ---------- 🗂 Приход / Расход yozuvlari: topish, tahrirlash, o'chirish (bugungi va o'tgan kunlar) ----------
    def _entry_tab(self, kind: str) -> str:
        return self.inflow_tab if kind == "in" else self.outflow_tab

    @staticmethod
    def _entry_cols(kind: str, header: Sequence[Any]) -> Dict[str, Optional[int]]:
        if kind == "in":
            return WarehouseService._inflow_cols(header)
        return {"date": _find_col(header, "Дата"), "name": _find_col(header, "Наименование товара", "наименование"),
                "qty": _find_col(header, "Количество расхода", "количество", "кол"),
                "purpose": _find_col(header, "Заказ / Цех / На какое изделие", "заказ", "цех", "изделие"),
                "who": _find_col(header, "Ответственный", "ответствен"),
                "sum": _find_col(header, "Сумма расхода (сум)", "сумма расхода", "сумма")}

    def _parse_entries(self, kind: str, values: List[List[Any]]) -> Tuple[int, Dict[str, Optional[int]],
                                                                          List[FlowEntry]]:
        h = _header_index(values, "Наименование товара", "наименование")
        c = self._entry_cols(kind, values[h] if values else [])
        year = self.today().year
        out: List[FlowEntry] = []
        for i, row in enumerate(values[h + 1:], start=h + 2):
            name = str(_cell(row, c["name"])).strip()
            if not name:
                continue
            qty = parse_number(_cell(row, c["qty"])) or 0.0
            if kind == "in":
                out.append(FlowEntry("in", i, to_date(_cell(row, c["date"]), year), name,
                                     str(_cell(row, c["unit"])).strip(), qty, parse_number(_cell(row, c["price"])),
                                     parse_number(_cell(row, c["total"])), str(_cell(row, c["sup"])).strip()))
            else:
                out.append(FlowEntry("out", i, to_date(_cell(row, c["date"]), year), name, "", qty, None,
                                     parse_number(_cell(row, c["sum"])), str(_cell(row, c["who"])).strip(),
                                     str(_cell(row, c["purpose"])).strip()))
        return h, c, out

    def _entries_sync(self, kind: str, title: Optional[str] = None) -> List[FlowEntry]:
        try:
            values = self._values(self._ws(title or self._entry_tab(kind)))
        except WorksheetNotFound:
            return []
        return self._parse_entries(kind, values)[2] if values else []

    async def all_entries(self, kind: str) -> List[FlowEntry]:
        """📊 Dashboard: Приход / Расход ning barcha qatorlari (usta bo'yicha sarf uchun)."""
        from app.services import sheet_sync
        await sheet_sync.ensure_fresh()                  # 🔄 varaqdagi qo'lda nom tahriri (3 s)
        return await self._sheets.run(self._entries_sync, kind)

    async def flow_entries(self, kind: str, name: str = "", day: Optional[date] = None,
                           limit: int = 15) -> List[FlowEntry]:
        """Mahsulot (kirill/lotin, xato yozilgan ham) va sana bo'yicha; eng yangisi birinchi."""
        from app.services import sheet_sync, sheets_reconcile
        await sheets_reconcile.reconcile_from_sheets(ttl=sheets_reconcile.TTL)   # 🔄 Sheets da qo'lda o'chirilgan
        await sheet_sync.ensure_fresh()
        from app.services.search import normalize, search_products
        entries = await self._sheets.run(self._entries_sync, kind)
        if day is not None:
            entries = [e for e in entries if e.day == day]
        if name:
            from app.services import product_clean as PQ
            names = sorted({e.name for e in entries})
            exact = PQ.exact(name, names)
            name = PQ.clean(name)
            if exact:
                keep = {exact}
            else:
                q = normalize(name).replace(" ", "")
                keep = {n for n in names if q and q in normalize(n).replace(" ", "")} or                     set(search_products(name, names, limit=3))
            entries = [e for e in entries if e.name in keep]
        entries.sort(key=lambda e: (e.day or date.min, e.row), reverse=True)
        return entries[:limit]

    @staticmethod
    def _locate(entries: List[FlowEntry], expect: Dict[str, Any]) -> FlowEntry:
        """Kutilgan qator (raqami siljigan bo'lsa ham: sana + nom + miqdor bo'yicha)."""
        def same(e: FlowEntry) -> bool:
            return (_key(e.name) == _key(expect.get("name", "")) and abs(e.qty - float(expect.get("qty") or 0)) < 1e-6
                    and (e.day.isoformat() if e.day else "") == (expect.get("iso") or ""))
        by_row = next((e for e in entries if e.row == int(expect.get("row") or 0)), None)
        if by_row is not None and same(by_row):
            return by_row
        matches = [e for e in entries if same(e)]
        if len(matches) == 1:
            return matches[0]
        raise NotFoundError(expect.get("name", ""))

    def _delete_entry_sync(self, expect: Dict[str, Any]) -> FlowEntry:
        kind = expect["kind"]
        ws = self._ws(self._entry_tab(kind))
        values = self._values(ws)
        h, c, entries = self._parse_entries(kind, values)
        e = self._locate(entries, expect)
        if len(entries) <= 1:
            # oxirgi qator — formulalar namunasi (2-qator) yo'qolmasin: faqat kiritilgan qiymatlar tozalanadi
            keys = ("date", "name", "unit", "qty", "price", "sup") if kind == "in" else \
                ("date", "name", "qty", "purpose", "who")
            ws.batch_update([{"range": rowcol_to_a1(e.row, c[k] + 1), "values": [[""]]} for k in keys
                             if c.get(k) is not None], value_input_option=ValueInputOption.raw)
        else:
            # qator butunlay o'chiriladi: Table1/Table2 ichida bo'sh qator qolmaydi, SUMIFS o'zi qayta hisoblaydi
            self._sheets.spreadsheet.batch_update({"requests": [{"deleteDimension": {"range": {
                "sheetId": ws.id, "dimension": "ROWS", "startIndex": e.row - 1, "endIndex": e.row}}}]})
        return e

    async def delete_entry(self, expect: Dict[str, Any]) -> FlowEntry:
        e = await self._sheets.run(self._delete_entry_sync, expect)
        self.invalidate()
        from app.services import audit_trail
        await audit_trail.log(f"del_{e.kind}", e.name, {"date": e.day, "qty": e.qty, "party": e.party})
        if e.kind == "in" and party_is_cash(e.party):
            await self._paid_log([e.day])
        return e

    def _update_entry_sync(self, expect: Dict[str, Any], fields: Dict[str, Any]) -> FlowEntry:
        """fields: qty, price (None = narxsiz), party, purpose, iso (sana)."""
        kind = expect["kind"]
        ws = self._ws(self._entry_tab(kind))
        values = self._values(ws)
        h, c, entries = self._parse_entries(kind, values)
        e = self._locate(entries, expect)
        party_col = c["sup"] if kind == "in" else c["who"]
        data = []
        if "qty" in fields and c["qty"] is not None:
            data.append((c["qty"], num_out(float(fields["qty"]))))
        if "iso" in fields and c["date"] is not None:
            data.append((c["date"], fields["iso"]))
        if "party" in fields and party_col is not None:
            data.append((party_col, clean_text(fields["party"], 60)))
        if kind == "out" and "purpose" in fields and c["purpose"] is not None:
            data.append((c["purpose"], clean_text(fields["purpose"], 100)))
        if kind == "in" and "price" in fields and c["price"] is not None:
            price = fields["price"]
            data.append((c["price"], num_out(round(float(price), 2)) if price else ""))
            total_f = ws.get(f"{e.row}:{e.row}", value_render_option=ValueRenderOption.formula)
            tf = _cell(total_f[0] if total_f else [], c["total"]) if c["total"] is not None else None
            if c["total"] is not None and not (isinstance(tf, str) and tf.startswith("=")):
                qty = float(fields.get("qty", e.qty))
                data.append((c["total"], num_out(round(qty * float(price), 2)) if price else ""))
        if data:
            ws.batch_update([{"range": rowcol_to_a1(e.row, col + 1), "values": [[v]]} for col, v in data],
                            value_input_option=ValueInputOption.user_entered)
        if kind == "in" and "price" in fields:
            width = _width(values[h])
            self._sheets.spreadsheet.batch_update({"requests": [
                self._bg_request(ws, e.row, width, None if fields["price"] else YELLOW)]})
        return e

    async def update_entry(self, expect: Dict[str, Any], fields: Dict[str, Any]) -> FlowEntry:
        e = await self._sheets.run(self._update_entry_sync, expect, fields)
        self.invalidate()
        from app.services import audit_trail
        await audit_trail.log(f"edit_{e.kind}", e.name, {"date": e.day, "old_qty": e.qty, "fields": fields})
        party = fields.get("party", e.party)
        if e.kind == "in" and (party_is_cash(e.party) or party_is_cash(party)):
            iso = str(fields.get("iso") or (e.day.isoformat() if e.day else ""))
            moved = [[iso, e.name, float(fields.get("qty", e.qty))]] if iso else []
            await self._paid_log([e.day, iso], moved)
        return e

    def _settle_cash_sync(self, debt_id: int) -> List[FlowEntry]:
        """💵 «Mobaks · Долг #75» -> «Mobaks · Naqd»: qatorning boshqa hech qaysi katagi o'zgarmaydi."""
        ws = self._ws(self._entry_tab("in"))
        values = self._values(ws)
        _h, c, entries = self._parse_entries("in", values)
        hits = [e for e in entries if party_debt_id(e.party) == int(debt_id)]
        if hits and c["sup"] is not None:
            ws.batch_update([{"range": rowcol_to_a1(e.row, c["sup"] + 1), "values": [[party_store(e.party) + CASH_TAG]]}
                             for e in hits], value_input_option=ValueInputOption.user_entered)
        return hits

    async def settle_cash(self, debt_id: int) -> List[FlowEntry]:
        """Qarzga yozilgan kirim aslida naqd bo'lgan: «Приход» qatori qoladi, faqat qarz belgisi almashadi."""
        hits = await self._sheets.run(self._settle_cash_sync, debt_id)
        self.invalidate()
        await self._paid_log([e.day for e in hits],
                             [[e.day.isoformat(), e.name, float(e.qty)] for e in hits if e.day])
        return hits

    async def delete_product(self, name: str) -> int:
        row = await self._sheets.run(self._delete_sync, name)
        self.invalidate()
        return row



async def sync_responsible(warehouse: "WarehouseService", repo) -> int:
    """👥 «Ответственные» ustuni = faol Admin va Sklad nazoratchilari (ishga tushganda va rol o'zgarganda).
    «Мастера» ustuniga tegilmaydi — 📤 Chiqim va Dashboard ustalar sarfi shundan."""
    from app.core.permissions import Role
    names: List[str] = []
    for role in (Role.ADMIN, Role.STOREKEEPER):
        names += [u.full_name for u in await repo.list_by_role(role) if getattr(u, "is_active", True) and u.full_name]
    try:
        return await warehouse.sync_responsible(names)
    except Exception:
        logger.warning("«Ответственные» ni yangilab bo'lmadi", exc_info=True)
        return 0
