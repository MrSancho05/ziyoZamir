"""📥 Qarzga xarid («Долги магазинам») -> ombor «Приход» (mahsulot katalogda bo'lsa).

«Petlya pryamoy 10 dona» — nom katalogdagi mahsulotga (uz / кирилл / рус, transliteratsiya) aniq mos kelsa, qarz
yozuvi bilan birga «Приход» qatori ham yoziladi: qarz sanasi, katalogdagi nom, miqdor, narx = summa / miqdor,
izoh «Mobaks · Долг #75» (75 — qarz yozuvining o'zgarmas raqami). Mos kelmasa — faqat qarz yoziladi.

🔁 Bitta qarz yozuvi -> ko'pi bilan bitta «Приход»: `debt_inflows` (SQLite) da oldindan band qilinadi, jadvalda esa
«Долг #N» belgisi tekshiriladi. Shu kuni shu do'kondan aynan shu kirim qo'lda kiritilgan bo'lsa — takrorlanmaydi."""
from __future__ import annotations

import difflib
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Dict, List, Optional, Sequence

from app.services import product_clean as PQ
from app.services.product_query import is_staple_query, normalize_query, spoken_alias, staple_code
from app.services.i18n_names import localize_product_name, pn, pu
from app.services.resolve import canonical_unit, is_known_unit
from app.services.search import exact_match, normalize
from app.services.textfix import esc
from app.services.warehouse import CASH_TAG, DEBT_TAG, InflowItem, party_debt_id, party_store
from app.utils.formatting import format_qty, format_uzs

logger = logging.getLogger(__name__)
FUZZY_MIN = 0.8                 # o'xshashlik past bo'lsa — begona tovar omborga yozilib qolmasin

SCHEMA = """
CREATE TABLE IF NOT EXISTS debt_inflows (
    debt_id    INTEGER PRIMARY KEY,
    created_at INTEGER NOT NULL
);
"""


@dataclass
class Line:
    """Tavsifdagi bitta tovar bo'lagi va unga mos katalog mahsuloti."""
    query: str
    qty: Optional[float]
    unit: str = ""
    price: Optional[float] = None
    product: Any = None
    base_qty: float = 0.0                # mahsulotning asosiy birligida


@dataclass
class Result:
    status: str                          # added | exists | none | failed
    items: List[InflowItem] = field(default_factory=list)
    lines: List[Line] = field(default_factory=list)
    rows: List[int] = field(default_factory=list)


_NUM = r"\d+(?:[.,]\d+)?"
_WORD = r"[a-zA-Zа-яА-ЯёЁўқғҳЎҚҒҲ'’ʻ.]+"
_NAME_QTY = re.compile(rf"^(?P<name>.+?)\s*[-–—:]?\s+(?P<q>{_NUM})\s*(?P<u>{_WORD})?(?:\s*[×xх*]\s*(?P<p>\d[\d ]*(?:[.,]\d+)?))?$")
_QTY_NAME = re.compile(rf"^(?P<q>{_NUM})\s*(?P<u>{_WORD})\s+(?P<name>.+)$")
_NOISE = re.compile(r"\b(keldi|kelgan|oldik|olindi|olingan|oldim|qarzga|nasiyaga|kirim|келди|келган|олдик|олинди|"
                    r"олинган|қарзга|насияга|кирим|пришло|пришла|пришел|пришёл|купили|взяли|в долг)\b", re.IGNORECASE)
_SUM = re.compile(r"\d[\d ]*(?:[.,]\d+)?\s*(?:ming|mln|минг|млн|тыс)?\s*(?:so['’ʻ`]?m|сўм|сум|uzs)\w*", re.IGNORECASE)


def _f(text: Any) -> float:
    return float(str(text).replace(" ", "").replace(",", "."))


def parse_lines(description: str, store: str = "") -> List[Line]:
    """«Petlya pryamoy 10 dona, 5 kg shurup» -> bo'laklar. Miqdor tushunilmasa qty=None (Приход yozilmaydi)."""
    out: List[Line] = []
    keys = [w for w in (normalize(x) for x in party_store(store).split()) if len(w) >= 3]
    for part in re.split(r",(?!\d)|[;\n+]| va | и | ва ", str(description or "")):
        s = _NOISE.sub(" ", _SUM.sub(" ", part))
        s = " ".join(w for w in s.split() if not any(normalize(w).startswith(k) for k in keys)).strip(" -–—.:")
        if not s:
            continue
        m = _NAME_QTY.match(s)
        if m and (not m["u"] or is_known_unit(m["u"])):
            out.append(Line(m["name"].strip(), _f(m["q"]), m["u"] or "", _f(m["p"]) if m["p"] else None))
            continue
        m = _QTY_NAME.match(s)
        if m and is_known_unit(m["u"]):
            out.append(Line(m["name"].strip(), _f(m["q"]), m["u"]))
            continue
        out.append(Line(s, None))
    return out


def match(query: str, catalog: Sequence[Any]) -> Any:
    """`_match`, topilmasa — og'zaki nomning katalogdagi ko'rinishi («Salaska» -> «Salazka») bilan yana bir marta."""
    p = _match(query, catalog)
    return p if p is not None or not spoken_alias(query) else _match(spoken_alias(query), catalog)


def _match(query: str, catalog: Sequence[Any]) -> Any:
    """Katalogdagi YAGONA ishonchli mos mahsulot yoki None (noaniq bo'lsa ham None)."""
    names = [p.name for p in catalog]
    by = {p.name: p for p in catalog}
    query = normalize_query(query)
    if is_staple_query(query) and staple_code(query):
        code = staple_code(query)
        same = [n for n in names if is_staple_query(n) and staple_code(n) == code]
        return by[same[0]] if len(same) == 1 else None
    hit = PQ.exact(query, names)
    if hit:
        return by[hit]
    query = PQ.clean(query)
    if len(normalize(query)) < 3:
        return None
    hits = PQ.partial(query, names)
    if len(hits) == 1:
        return by[hits[0]]
    if hits:
        return None
    q = normalize(query).replace(" ", "")

    def score(name: str) -> float:
        keys = {normalize(name).replace(" ", ""), normalize(localize_product_name(name, "uz")).replace(" ", "")}
        if not any(re.findall(r"\d+", k) == re.findall(r"\d+", q) for k in keys):
            return 0.0                                        # «Profil 20» != «Profil 30»
        return max(difflib.SequenceMatcher(None, q, k).ratio() for k in keys)
    good = [n for n in PQ.similar(query, names, limit=3) if score(n) >= FUZZY_MIN]
    return by[good[0]] if len(good) == 1 else None


def resolve_lines(lines: Sequence[Line], catalog: Sequence[Any]) -> List[Line]:
    """Mahsulot + miqdor (qadoq bo'lsa asosiy birlikka). Mos kelmaganlarida product=None qoladi."""
    names = [p.name for p in catalog]
    out = []
    for ln in lines:
        whole = f"{ln.query} {format_qty(ln.qty)}" if ln.qty and not ln.unit else ""
        if whole and exact_match(whole, names):               # «Kromka 22» — 22 miqdor emas, nomning o'zi
            ln = Line(whole, None)
        p = match(ln.query, catalog) if ln.qty and ln.qty > 0 else None
        if p is not None:
            if not ln.unit or canonical_unit(ln.unit, [p.unit]) == p.unit:
                ln.product, ln.base_qty = p, ln.qty
            elif canonical_unit(ln.unit, ["пачка"]) == "пачка" and (p.pack or 0) > 1:
                ln.product, ln.base_qty = p, ln.qty * p.pack
            # boshqa birlik (kg ↔ dona) — aylantirib bo'lmaydi: Приход yozilmaydi
        out.append(ln)
    return out


def _items(lines: Sequence[Line], total: float, supplier: str) -> List[InflowItem]:
    out = []
    for ln in lines:
        if ln.product is None or ln.base_qty <= 0:
            continue
        if len(lines) == 1:
            price = total / ln.base_qty                       # 50 000 / 10 = 5 000
        else:
            price = ln.price * ln.qty / ln.base_qty if ln.price else None      # umumiy summa taxminiy bo'linmaydi
        if price is not None:
            price = int(price) if float(price).is_integer() else round(price, 2)
        out.append(InflowItem(name=ln.product.name, unit=ln.product.unit, qty=ln.base_qty, price=price,
                              supplier=supplier))
    return out


async def preview(warehouse, description: str, store: str, amount: float) -> List[InflowItem]:
    """Tasdiqlash kartasi uchun: «Приход» ga nima yozilishi (hech narsa yozilmaydi)."""
    if warehouse is None:
        return []
    try:
        return _items(resolve_lines(parse_lines(description, store), await warehouse.catalog()), amount, store)
    except Exception:
        logger.exception("Qarzga xarid: katalog bilan solishtirib bo'lmadi")
        return []


async def cash_items(warehouse, description: str, store: str, amount: float) -> "tuple[List[InflowItem], List[str]]":
    """💵 Naqd xarid: «Приход» qatorlari (izoh «Mobaks · Naqd») + omborda topilmagan nomlar."""
    lines = resolve_lines(parse_lines(description, store), await warehouse.catalog(force=True))
    return (_items(lines, amount, f"{store}{CASH_TAG}"), [ln.query for ln in lines if ln.product is None])


async def claim(db, debt_id: int) -> bool:
    """Qarz yozuvi uchun «Приход» ni band qiladi: True — birinchi marta (yozish mumkin)."""
    await db.execute(SCHEMA)
    return await db.execute_count("INSERT OR IGNORE INTO debt_inflows (debt_id, created_at) VALUES (?, ?)",
                                  (int(debt_id), int(time.time()))) == 1


async def release(db, debt_id: int) -> None:
    await db.execute("DELETE FROM debt_inflows WHERE debt_id = ?", (int(debt_id),))


async def _existing(warehouse, day: date, debt_id: int, store: str, items: Sequence[InflowItem]) -> str:
    """'tag' — shu qarz raqami bilan yozilgan; 'manual' — barcha tovarlar shu do'kondan qo'lda kiritilgan; ''."""
    manual = 0
    for it in items:
        rows = [e for e in await warehouse.flow_entries("in", it.name, day, limit=500) if e.name == it.name]
        if any(party_debt_id(e.party) == debt_id for e in rows):
            return "tag"
        if any(party_debt_id(e.party) is None and normalize(e.party) == normalize(store)
               and abs(e.qty - it.qty) < 1e-6 for e in rows):
            manual += 1
    return "manual" if manual == len(items) else ""


async def record(db, warehouse, debt_id: int, day: date, store: str, description: str, amount: float) -> Result:
    """Qarz yozuvi (`debt_id`) uchun «Приход» — bir marta. Xato qarz yozuvini buzmaydi (status='failed')."""
    lines: List[Line] = []
    claimed = False
    items: List[InflowItem] = []
    try:
        lines = resolve_lines(parse_lines(description, store), await warehouse.catalog(force=True))
        items = _items(lines, amount, f"{store}{DEBT_TAG}{debt_id}")
        if not items:
            return Result("none", lines=lines)
        claimed = await claim(db, debt_id)
        if not claimed or await _existing(warehouse, day, debt_id, store, items):
            return Result("exists", items, lines)
        rows = await warehouse.save_inflow(items, day)
        return Result("added", items, lines, list(rows or []))
    except Exception:
        logger.exception("Qarzga xarid #%s: Приход ga yozib bo'lmadi", debt_id)
        if claimed:
            try:                                              # javob kelmay qolgan, lekin qator yozilgan bo'lishi mumkin
                if await _existing(warehouse, day, debt_id, store, items) == "tag":
                    return Result("added", items, lines)
                await release(db, debt_id)
            except Exception:
                logger.exception("Qarzga xarid #%s: holatni tekshirib bo'lmadi", debt_id)
        return Result("failed", items, lines)


def items_text(t: Dict[str, str], items: Sequence[InflowItem]) -> str:
    return ", ".join(f"{pn(t, i.name)} — {format_qty(i.qty, ' ')} {pu(t, i.unit)}"
                     + (f" × {format_uzs(i.price)}" if i.price else "") for i in items)


def result_text(t: Dict[str, str], r: Result) -> str:
    """Javobga qo'shiladigan qator(lar): Приход ga yozildimi yoki nega yozilmadi."""
    if r.status == "added":
        out = t["ci_added"].format(items=items_text(t, r.items))
        left = [ln.query for ln in r.lines if ln.product is None]
        return out + ("\n" + t["ci_skipped"].format(names=esc(", ".join(left))) if left else "")
    if r.status == "exists":
        return t["ci_exists"].format(items=items_text(t, r.items))
    if r.status == "failed":
        return t["ci_failed"]
    if r.lines and any(ln.qty for ln in r.lines):
        return t["ci_unknown"].format(names=esc(", ".join(ln.query for ln in r.lines)))
    return t["ci_no_qty"]
