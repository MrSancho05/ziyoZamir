"""📦 Kanonik mahsulot katalogi (66 ta, 3 tilda) + SQLite reyestri (barqaror ID) + bir martalik migratsiya.

* `CANON` — RU | UZ Lotin | UZ Кирилл (Справочник «Наименование товара (RU)» / «(UZ Lotin)» / «(UZ Кирилл)»).
* `match_canon(name)` — eski / xato yozilgan nomni kanonik mahsulotga moslash (aniq -> yozuvdan qat'i nazar ->
  ehtiyotkor fuzzy: raqamlar bir xil, yagona g'olib). Shubhali bo'lsa — None (hech narsa o'zgartirilmaydi).
* `ProductRegistry` — SQLite `products` jadvali: har mahsulotning BARQAROR `id` si (nom o'zgarsa ham o'zgarmaydi),
  Справочник qatori va uch tildagi nomi. Nom o'zgarganda nomni saqlovchi barcha SQLite jadvallari (flow_rows,
  flow_snapshots, new_products, unpriced_items) bitta joydan yangilanadi, eskirgan hisobot keshi o'chiriladi.
* `migrate_catalog()` — bir marta (kv bayrog'i): Справочник + Остатки / Приход / Расход / Долги magazinam dagi
  eski yozuvlar kanonik nomlarga (har varaqqa bitta batch_update, SUMIFS buzilmaydi), uz / кирилл ustunlari."""
from __future__ import annotations

import json
import logging
import re
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)
MIGRATION_KEY = "catalog66_v2"

# fmt: off
CANON: Tuple[Tuple[str, str, str], ...] = (
    ("Салязка 40", "Salyazka 40", "Салязка 40"),
    ("Крючок", "Kruchok", "Крючок"),
    ("Ручка пятак", "Ruchka Pyatak", "Ручка Пятак"),
    ("Ручка 128 мм", "Ruchka 128 mm", "Ручка 128 мм"),
    ("Ручка 160 мм", "Ruchka 160 mm", "Ручка 160 мм"),
    ("Ручка 192 мм", "Ruchka 192 mm", "Ручка 192 мм"),
    ("Салазки 35 см", "Salazka 35 sm", "Салазка 35 см"),
    ("Салазки 40 см", "Salazka 40 sm", "Салазка 40 см"),
    ("Салазки 45 см", "Salazka 45 sm", "Салазка 45 см"),
    ("Салазки 50 см", "Salazka 50 sm", "Салазка 50 см"),
    ("Саморез 19 мм", "Samorez 19 mm", "Саморез 19 мм"),
    ("Саморез 20 мм", "Samorez 20 mm", "Саморез 20 мм"),
    ("Саморез 30 мм", "Samorez 30 mm", "Саморез 30 мм"),
    ("Скоба F15", "Skoba F15", "Скоба F15"),
    ("Скоба F25", "Skoba F25", "Скоба F25"),
    ("Скоба F30", "Skoba F30", "Скоба F30"),
    ("Скоба J10 (0.6)", "Skoba J10 (0.6)", "Скоба J10 (0.6)"),
    ("Скоба J10 (0.8)", "Skoba J10 (0.8)", "Скоба J10 (0.8)"),
    ("Скоба J10 (10)", "Skoba J10 (10)", "Скоба J10 (10)"),
    ("Скоба невидимка", "Skoba nevidimka", "Скоба невидимка"),
    ("Простой скотч", "Oddiy skotch", "Простой скотч"),
    ("Скотч малярный", "Malyarniy skotch", "Малярный скотч"),
    ("Двусторонний скотч", "Ikki tomonlama skotch", "Икки томонлама скотч"),
    ("Клей ПВА (850 гр)", "Kley PVA (850 gr)", "Клей PVA (850 гр)"),
    ("Клей Акфикс (Akfix)", "Kley Akfiks (Akfix)", "Клей Акфикс (Akfix)"),
    ("Клей для кромки", "Kromka kleyi", "Кромка клейи"),
    ("Герметик силиконовый", "Silikon germetik", "Силикон герметик"),
    ("Пена монтажная «Титан»", "Montaj pena «Titan»", "Монтаж пена «Титан»"),
    ("Маска защитная", "Himoya niqobi", "Ҳимоя ниқоби"),
    ("Перчатки", "Qo'lqop", "Қўлқоп"),
    ("Шкурка сеточная P220", "Shkurka to'rli P220", "Шкурка тўрли P220"),
    ("Шкурка сеточная P400", "Shkurka to'rli P400", "Шкурка тўрли P400"),
    ("Шкурка круглая P320", "Shkurka dumaloq P320", "Думалоқ шкурка P320"),
    ("Кромка 1×19", "Kromka 1×19", "Кромка 1×19"),
    ("Кромка 2×19", "Kromka 2×19", "Кромка 2×19"),
    ("Кромка 1×35", "Kromka 1×35", "Кромка 1×35"),
    ("Кромка 2×35", "Kromka 2×35", "Кромка 2×35"),
    ("Соединитель мебельный", "Mebel soyedinitel", "Мебел соединител"),     # spec: lotin «c» -> kirill «с»
    ("Евростяжка", "Yevrostyajka", "Евростяжка"),
    ("Барный механизм", "Barniy mexanizm", "Барний механизм"),
    ("Купе механизм", "Kupe mexanizm", "Купе механизм"),
    ("Трубодержатель 25мм", "Truboderjatel 25mm", "Трубодержател 25мм"),
    ("Труба 25 мм", "Truba 25 mm", "Труба 25 мм"),
    ("Луза", "Luza", "Луза"),
    ("Замок мебельный длинный", "Mebel zamok uzun", "Мебел замок узун"),
    ("Замок мебельный короткий", "Mebel zamok qisqa", "Мебел замок қисқа"),
    ("Замок центральный", "Sentr Zamok", "Центр замок"),
    ("ПВХ угольник", "PVX ugolnik", "ПВХ уголник"),
    ("Уголок металлический", "Temr ugolnik", "Темр уголник"),
    ("Гвозди", "Mix", "Мих"),
    ("Ножка «Бинго»", "Nojka «Bingo»", "Ножка «Бинго»"),
    ("Ножка мебельная 6 см", "Nojka 6 sm", "Ножка 6 см"),
    ("Ножка мебельная 8 см", "Nojka 8 sm", "Ножка 8 см"),
    ("Ножка мебельная 10 см", "Nojka 10 sm", "Ножка 10 см"),   # spec: «10 см» (kirill) -> «10 sm»
    ("Ролик с тормозом", "Rolik tormozli", "Ролик тормозли"),
    ("Ролик без тормоза", "Rolik tormozsiz", "Ролик тормозсиз"),
    ("Петля горбатая", "Petlya garbati", "Петля горбатая"),
    ("Петля полугорбатая", "Petlya polugarbati", "Петля полгорбатая"),
    ("Петля прямая", "Petlya pryamoy", "Петля прямая"),
    ("Пистолет продувочный воздушный", "Havo puflash pistoleti", "Ҳаво пуфлаш пистолети"),
    ("Подпятник", "Podpyatnik", "Подпятник"),
    ("Полкодержатель", "Polka derjatel", "Полкодержатель"),
    ("Шпингалет", "Shpingalet", "Шпингалет"),
    ("Саморез 16 мм", "Samorez 16 mm", "Саморез 16 мм"),
    ("Петля для стекла", "Oyna uchun petlya", "Ойна учун петля"),
    ("Пилка", "Pilka", "Пилка"),
)
# fmt: on


def _key(s: Any) -> str:
    return " ".join(str(s or "").split()).casefold().replace("ё", "е")


def _compact(s: Any) -> str:
    from app.services.search import normalize
    t = re.sub(r"(\d)\s*[×xXхХ*]\s*(\d)", r"\1x\2", str(s or ""))
    t = t.replace("«", "").replace("»", "").replace('"', "")
    return normalize(t).replace(" ", "")


def _digits(s: Any) -> Tuple[str, ...]:
    return tuple(re.findall(r"\d+(?:[.,]\d+)?", str(s or "")))


_EXACT: Dict[str, int] = {}
_COMPACT: Dict[str, set] = {}
for _i, _names in enumerate(CANON):
    for _n in _names:
        _EXACT.setdefault(_key(_n), _i)
        _COMPACT.setdefault(_compact(_n), set()).add(_i)


# Eski (legacy) rus nomlari -> mavjud kanonik mahsulot (katalog 66 ta bo'lib qoladi)
ALIASES: Dict[str, str] = {
    "Гвозди строительные": "Гвозди",
    "Шпингалет мебельный": "Шпингалет",
    "Мебельный шпингалет": "Шпингалет",
    "Кромка ПВХ 1×19": "Кромка 1×19",
    "Кромка ПВХ 1×35": "Кромка 1×35",
    "Кромка ПВХ 2×19": "Кромка 2×19",
    "Кромка ПВХ 2×35": "Кромка 2×35",
    "Маска защитная KN95": "Маска защитная",
    "Подпятник мебельный": "Подпятник",
    "Ролик мебельный без тормоза": "Ролик без тормоза",
    "Ролик мебельный с тормозом": "Ролик с тормозом",
    "Уголок мебельный пластиковый": "ПВХ угольник",
}
_ALIAS_IDX: Dict[str, int] = {}
_ru_idx = {_key(n[0]): i for i, n in enumerate(CANON)}
for _a, _t in ALIASES.items():
    assert _key(_t) in _ru_idx, _t
    _ALIAS_IDX[_key(_a)] = _ru_idx[_key(_t)]
    _ALIAS_IDX[_compact(_a)] = _ru_idx[_key(_t)]


def match_canon(name: str, threshold: float = 0.88, margin: float = 0.04) -> Optional[int]:
    """Kanonik mahsulot indeksi (0..65) yoki None. «Салазки 40» kabi ikki mahsulotga o'xshash nom — None."""
    if not str(name or "").strip():
        return None
    hit = _EXACT.get(_key(name))
    if hit is not None:
        return hit
    c = _compact(name)
    hit = _ALIAS_IDX.get(_key(name), _ALIAS_IDX.get(c))
    if hit is not None:
        return hit
    ids = _COMPACT.get(c)
    if ids and len(ids) == 1:
        return next(iter(ids))
    if ids:
        return None
    import difflib
    digits = _digits(name)
    scored = []
    for i, names in enumerate(CANON):
        if _digits(names[0]) != digits:
            continue                                 # «Ручка 128» hech qachon «Ручка 160» ga aylanmaydi
        scored.append((max(difflib.SequenceMatcher(None, c, _compact(n)).ratio() for n in names), i))
    scored.sort(reverse=True)
    if not scored or scored[0][0] < threshold:
        return None
    if len(scored) > 1 and scored[0][0] - scored[1][0] < margin:
        return None
    return scored[0][1]


def canon_ru(name: str) -> Optional[str]:
    i = match_canon(name)
    return CANON[i][0] if i is not None else None


# ---------------- 🗄 SQLite reyestri (barqaror ID) ----------------
SCHEMA = """
CREATE TABLE IF NOT EXISTS products (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ru          TEXT NOT NULL,
    uz          TEXT,
    cyrl        TEXT,
    dir_row     INTEGER,
    updated_at  INTEGER NOT NULL
)"""


class ProductRegistry:
    """Mahsulot = barqaror `id`. Nom faqat atribut: o'zgarsa `id` saqlanadi, nomli SQLite jadvallari yangilanadi."""

    def __init__(self, db) -> None:
        self._db = db
        self._ready = False

    async def ensure(self) -> None:
        if not self._ready:
            await self._db.execute(SCHEMA)
            self._ready = True

    async def all(self) -> List[Dict[str, Any]]:
        await self.ensure()
        return [dict(r) for r in await self._db.fetchall("SELECT * FROM products ORDER BY id")]

    async def get(self, name: str) -> Optional[Dict[str, Any]]:
        k = _key(name)
        return next((r for r in await self.all() if k in (_key(r["ru"]), _key(r["uz"]), _key(r["cyrl"]))), None)

    async def sync_directory(self, rows: Sequence[Tuple[int, str, str, str]]) -> List[Tuple[str, str]]:
        """Справочник holati [(qator, ru, uz, кирилл)] -> reyestr. Nom bo'yicha topilmagan, lekin QATORI bir xil
        va eski nomi endi Справочник da yo'q yozuv — o'sha mahsulot (id saqlanadi). Qaytaradi: [(eski, yangi)]."""
        await self.ensure()
        now = int(time.time())
        reg = await self.all()
        by_name = {_key(r["ru"]): r for r in reg}
        by_row = {r["dir_row"]: r for r in reg if r["dir_row"]}
        present = {_key(ru) for _row, ru, _uz, _cy in rows if ru}
        renames: List[Tuple[str, str]] = []
        for row, ru, uz, cy in rows:
            if not ru:
                continue
            r = by_name.get(_key(ru))
            if r is None:
                old = by_row.get(row)
                if old is not None and _key(old["ru"]) not in present:
                    renames.append((old["ru"], ru))
                    r = old
            if r is None:
                await self._db.execute("INSERT INTO products (ru, uz, cyrl, dir_row, updated_at) VALUES (?,?,?,?,?)",
                                       (ru, uz or None, cy or None, row, now))
                continue
            if (r["ru"], r["uz"] or "", r["cyrl"] or "", r["dir_row"]) != (ru, uz or "", cy or "", row):
                await self._db.execute("UPDATE products SET ru = ?, uz = ?, cyrl = ?, dir_row = ?, updated_at = ? "
                                       "WHERE id = ?", (ru, uz or None, cy or None, row, now, r["id"]))
        return renames

    async def rename(self, old: str, new: str) -> Dict[str, int]:
        """Nomni saqlovchi BARCHA SQLite jadvallari — bitta joydan. Hisobot keshi (eski nomli matn) o'chiriladi."""
        await self.ensure()
        ok = _key(old)
        out: Dict[str, int] = {}
        reg = [r for r in await self.all() if _key(r["ru"]) == ok]
        target = await self.get(new)
        for r in reg:
            if target is not None and target["id"] != r["id"]:
                await self._db.execute("DELETE FROM products WHERE id = ?", (r["id"],))   # bir xil mahsulot
            else:
                await self._db.execute("UPDATE products SET ru = ?, updated_at = ? WHERE id = ?",
                                       (new, int(time.time()), r["id"]))
        if not reg and target is None:
            await self._db.execute("INSERT INTO products (ru, updated_at) VALUES (?, ?)", (new, int(time.time())))
        out["products"] = len(reg)
        for table, col in (("flow_rows", "label"), ("new_products", "name"), ("unpriced_items", "product_name")):
            ids = [r["id"] for r in await self._db.fetchall(f"SELECT id, {col} FROM {table}") if _key(r[col]) == ok]
            for i in ids:
                await self._db.execute(f"UPDATE {table} SET {col} = ? WHERE id = ?", (new, i))
            out[table] = len(ids)
        n = 0
        for r in await self._db.fetchall("SELECT sheet, rows_json FROM flow_snapshots"):
            try:
                rows = json.loads(r["rows_json"])
            except Exception:
                continue
            hit = False
            for row in rows if isinstance(rows, list) else []:     # xom varaq qatorlari: nom istalgan ustunda
                for ci, v in enumerate(row if isinstance(row, list) else []):
                    if isinstance(v, str) and v and _key(v) == ok:
                        row[ci], hit = new, True
            if hit:
                n += 1
                await self._db.execute("UPDATE flow_snapshots SET rows_json = ? WHERE sheet = ?",
                                       (json.dumps(rows, ensure_ascii=False), r["sheet"]))
        out["flow_snapshots"] = n
        await self._db.execute("DELETE FROM report_cache")          # eski nomli tayyor hisobot matnlari
        return out

    async def set_local(self, ru: str, uz: Optional[str] = None, cyrl: Optional[str] = None) -> None:
        await self.ensure()
        r = await self.get(ru)
        if r is None:
            await self._db.execute("INSERT INTO products (ru, uz, cyrl, updated_at) VALUES (?,?,?,?)",
                                   (ru, uz, cyrl, int(time.time())))
            return
        await self._db.execute("UPDATE products SET uz = COALESCE(?, uz), cyrl = COALESCE(?, cyrl), updated_at = ? "
                               "WHERE id = ?", (uz, cyrl, int(time.time()), r["id"]))


class KV:
    def __init__(self, db) -> None:
        self._db = db

    async def get(self, key: str) -> Optional[str]:
        r = await self._db.fetchone("SELECT value FROM kv WHERE key = ?", (key,))
        return r["value"] if r else None

    async def set(self, key: str, value: str) -> None:
        await self._db.execute("INSERT OR REPLACE INTO kv (key, value) VALUES (?, ?)", (key, value))


# ---------------- 🔁 bir martalik migratsiya ----------------
def plan_renames(names: Sequence[str], inventory: Sequence[str]) -> Tuple[Dict[str, str], List[str], List[str]]:
    """(xarita eski -> kanonik RU, to'qnashuvlar, moslanmaganlar). Ombor (Остатки) da ikki xil qator bitta kanonik
    nomga tushsa — birlashtirilmaydi (qoldiq ikki marta sanalmasin), to'qnashuv sifatida qaytadi."""
    mapping: Dict[str, str] = {}
    unmatched: List[str] = []
    for n in dict.fromkeys(str(x) for x in names if str(x).strip()):
        ru = canon_ru(n)
        if ru is None:
            unmatched.append(n.strip())
        elif n != ru:
            mapping[n] = ru
    groups: Dict[str, set] = {}
    for n in inventory:
        if str(n).strip():
            ru = mapping.get(n) or canon_ru(n)
            if ru:
                groups.setdefault(ru, set()).add(_key(n))
    conflicts = sorted(ru for ru, keys in groups.items() if len(keys) > 1)
    bad = set(conflicts)
    mapping = {o: n for o, n in mapping.items() if n not in bad}
    return mapping, conflicts, sorted(set(unmatched), key=str.casefold)


async def migrate_catalog(warehouse, registry, kv=None, force: bool = False) -> Dict[str, Any]:
    """Bir marta: kanonik nomlar + uz / кирилл. `kv` (get/set) bo'lsa — bajarilgani eslab qolinadi (keyingi
    ishga tushishlarda foydalanuvchining keyingi qo'lda tahrirlari qayta yozilmaydi)."""
    if kv is not None and not force and await kv.get(MIGRATION_KEY):
        return {"skipped": True}
    from app.services import cache_bus
    res = await warehouse._sheets.run(warehouse._canon_migrate_sync, CANON)
    for old, new in res.get("renamed", {}).items():
        await registry.rename(old, new)
        debts = getattr(warehouse, "debts", None)
        if debts is not None and hasattr(debts, "rename_description"):
            await debts.rename_description(old, new)
    await registry.sync_directory(res.get("directory", []))
    warehouse.invalidate()
    cache_bus.invalidate_all()
    if kv is not None:
        await kv.set(MIGRATION_KEY, json.dumps({k: (len(v) if isinstance(v, (dict, list)) else v)
                                                for k, v in res.items() if k != "directory"}, ensure_ascii=False))
    logger.info("📦 Kanonik katalog: %d nom almashtirildi, %d uz/кирилл katak, to'qnashuv: %s, moslanmagan: %s",
                len(res.get("renamed", {})), res.get("localized", 0), res.get("conflicts"), res.get("unmatched"))
    return res
