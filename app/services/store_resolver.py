"""🏪 Kanonik do'konlar reyestri + nol-dublikat nom aniqlovchi (resolve_store_name).

Bitta do'kon har xil yozilishi mumkin: «Mobaks» / «Мобакс» / «Мобах», «Rustam do'kon» / «Рустам докон»,
«Qorasaroy» / «Корасарой». Shu modul ularni deterministik tarzda BITTA saqlangan nomga bog'laydi:

1. normalizatsiya — kirill (rus + o'zbek) -> lotin, apostrof / katta-kichik harf / takror harflar farqisiz
   (`app.services.search.normalize`), so'ng fonetik yig'ish: «ks» -> «x», «ou» -> «u», «ph» -> «f»;
2. o'rnatilgan taxalluslar (`ALIASES`) va transliteratsiya kaliti teng bo'lsa — aniq moslik (1.0);
3. aks holda: `difflib.SequenceMatcher` (to'liq kalit va «do'kon / magazin» kabi yordamchi so'zlarsiz yadro) +
   tokenlar ustma-ustligi (har bir so'z alohida, fuzzy).

Daraja:
• EXACT / HIGH (>= 0.78) — jim, saqlangan nom ishlatiladi (dublikat yaratilmaydi);
• MEDIUM (0.58 .. 0.78) — «🔍 «{raw}» topilmadi. Balki «{canonical}» ...?» (✅ Ha / ➕ Yangi do'kon);
• NEW (< 0.58) — haqiqatan yangi do'kon: tasdiqlangach reyestrga (SQLite `stores`) va Google Sheets ga yoziladi.

Google Sheets / tarmoqqa bog'liq emas (sof funksiyalar) — testlarda bevosita tekshiriladi."""
from __future__ import annotations

import difflib
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from app.services.search import normalize

# ---------------- 6 ta kanonik (standart) do'kon — tartib = ustuvorlik ----------------
CANONICAL_STORES: Tuple[str, ...] = (
    "Рустам докон",
    "Корасарой",
    "Алкан Гроуп",
    "Фурнимакс",
    "Фарход кромка",
    "Мобах",
)

# o'rnatilgan taxalluslar (har xil yozuv / talaffuz) -> kanonik nom
ALIASES: Dict[str, Tuple[str, ...]] = {
    "Рустам докон": ("Rustam do'kon", "Rustam dokon", "Rustam do‘kon", "Rustam magazin", "Рустам дўкон",
                     "Рустам магазин", "Rustam"),
    "Корасарой": ("Qorasaroy", "Korasaroy", "Qora saroy", "Kora saroy", "Қорасарой", "Кора сарой", "Карасарай",
                  "Karasaray"),
    "Алкан Гроуп": ("Alkan Group", "Alkan Grup", "Alkan Groop", "Алкан Груп", "Алкан Групп", "Alkan"),
    "Фурнимакс": ("Furnimax", "Furnimaks", "Furni max", "Фурни макс", "Фурнимакс"),
    "Фарход кромка": ("Farhod kromka", "Farxod kromka", "Farhod kromka do'kon", "Фарҳод кромка", "Farhod"),
    "Мобах": ("Mobaks", "Мобакс", "Mobax", "Mobah", "Mobak", "Мобак"),
}

HIGH = 0.78
MEDIUM = 0.58

EXACT, HIGH_LEVEL, MEDIUM_LEVEL, NEW = "exact", "high", "medium", "new"

# yordamchi so'zlar (normalize + fonetik yig'ishdan keyin): do'kon, magazin, market ...
_FILLER = {"dokon", "dokoni", "dokonidan", "dokondan", "dokoniga", "dokonga", "dokonda", "magazin", "magazina",
           "magazine", "magazinu", "market", "sop", "store", "savdo", "firma", "ooo", "mcj", "mcxj", "ga", "dan",
           "uchun", "da", "ni", "aka", "akaga", "opa", "aga", "brat"}
_SUFFIXES = ("laridan", "lariga", "larga", "ning", "idan", "dagi", "iga", "dan", "ga", "ni", "da")
_FOLD = (("ks", "x"), ("ou", "u"), ("ph", "f"), ("kx", "x"))


def store_key(name: str) -> str:
    """Yozuvdan qat'i nazar solishtirish kaliti (bo'shliqsiz): «Mobaks» == «Мобах» == «mobax»."""
    s = normalize(name)
    for a, b in _FOLD:
        s = s.replace(a, b)
    return s.replace(" ", "")


def _words(name: str) -> List[str]:
    s = normalize(name)
    for a, b in _FOLD:
        s = s.replace(a, b)
    return [w for w in s.split() if w]


def _strip(word: str) -> str:
    for suf in _SUFFIXES:
        if word.endswith(suf) and len(word) - len(suf) >= 4:
            return word[: -len(suf)]
    return word


def core_tokens(name: str) -> List[str]:
    """Muhim so'zlar: «Rustam do'konidan» -> ["rustam"], «Фарход кромка» -> ["farxod", "kromka"]."""
    words = _words(name)
    out = [_strip(w) for w in words if w not in _FILLER]
    out = [w for w in out if w and w not in _FILLER]
    return out or words


_ALIAS_INDEX: Dict[str, str] = {}


def _alias_index() -> Dict[str, str]:
    if not _ALIAS_INDEX:
        for canon, variants in ALIASES.items():
            for v in (canon,) + tuple(variants):
                _ALIAS_INDEX.setdefault(store_key(v), canon)
                core = "".join(core_tokens(v))
                if len(core) >= 4:
                    _ALIAS_INDEX.setdefault("core:" + core, canon)
    return _ALIAS_INDEX


def alias_of(name: str) -> Optional[str]:
    """O'rnatilgan taxallus / transliteratsiya bo'yicha kanonik nom (fuzzy EMAS): «Mobaks» -> «Мобах»."""
    idx = _alias_index()
    k = store_key(name)
    if not k:
        return None
    if k in idx:
        return idx[k]
    core = "".join(core_tokens(name))
    return idx.get("core:" + core) if len(core) >= 4 else None


def _ratio(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    return difflib.SequenceMatcher(None, a, b).ratio()


def similarity(raw: str, cand: str) -> float:
    """0..1: to'liq kalit, yadro (yordamchi so'zlarsiz) va tokenlar ustma-ustligi — eng yuqorisi."""
    ka, kb = store_key(raw), store_key(cand)
    if not ka or not kb:
        return 0.0
    if ka == kb:
        return 1.0
    ta, tb = core_tokens(raw), core_tokens(cand)
    ca, cb = "".join(ta), "".join(tb)
    if ca and ca == cb:
        return 0.97
    best = max(_ratio(ka, kb), _ratio(ca, cb))
    # tokenlar: so'rovdagi har bir muhim so'z nomzodning biror so'ziga fuzzy mos keladimi
    if ta and tb:
        hits, strong, first = 0, 0, False
        for x in ta:
            scores = [(_ratio(x, y), j) for j, y in enumerate(tb)]
            r, j = max(scores)
            pre = [j2 for j2, y in enumerate(tb) if min(len(x), len(y)) >= 4 and (y.startswith(x) or x.startswith(y))]
            if r >= 0.84 or pre:
                hits += 1
                strong += len(x) >= 4
                first = first or (j if r >= 0.84 else pre[0]) == 0
        if hits:
            cover_q = hits / len(ta)                       # so'rov so'zlarining qanchasi topildi
            cover_c = hits / len(tb)                       # nomzod so'zlarining qanchasi qoplandi
            if cover_q == 1.0 and strong and (first or cover_c == 1.0):
                best = max(best, 0.86 + 0.08 * cover_c)    # «Rustam» -> «Рустам докон», «Alkan» -> «Алкан Гроуп»
            elif cover_q == 1.0 and strong:
                best = max(best, 0.70)                     # «Kromka» -> «Фарход кромка»? — umumiy so'z: so'raladi
            else:
                best = max(best, 0.5 * cover_q + 0.3 * cover_c)
    return round(min(best, 1.0), 4)


@dataclass
class StoreMatch:
    raw: str
    canonical: Optional[str]
    score: float
    level: str
    others: List[str] = field(default_factory=list)

    @property
    def is_known(self) -> bool:
        """Jim bog'lanadi (dublikat yaratilmaydi)."""
        return self.level in (EXACT, HIGH_LEVEL)

    @property
    def needs_confirm(self) -> bool:
        return self.level == MEDIUM_LEVEL


def clean_name(raw: str) -> str:
    return " ".join(str(raw or "").replace("‘", "'").replace("’", "'").split())[:60]


def resolve_store_name(raw_name: str, candidates: Optional[Iterable[str]] = None,
                       high: float = HIGH, medium: float = MEDIUM) -> StoreMatch:
    """`raw_name` -> saqlangan kanonik nom. `candidates` — reyestrdagi nomlar (berilmasa — 6 ta standart).

    • kalit teng yoki o'rnatilgan taxallus -> EXACT (kanonik nom reyestrda bo'lsa o'sha yozuv);
    • eng yaxshi o'xshashlik >= high -> HIGH; medium..high -> MEDIUM (so'raladi); aks holda NEW."""
    raw = clean_name(raw_name)
    names = [c for c in dict.fromkeys(clean_name(x) for x in (candidates if candidates is not None
                                                                else CANONICAL_STORES)) if c]
    if not store_key(raw):
        return StoreMatch(raw, None, 0.0, NEW)
    by_key: Dict[str, str] = {}
    for c in names:
        by_key.setdefault(store_key(c), c)
    k = store_key(raw)
    if k in by_key:
        return StoreMatch(raw, by_key[k], 1.0, EXACT)
    alias = alias_of(raw)
    if alias is not None:
        hit = by_key.get(store_key(alias))
        if hit is not None:
            return StoreMatch(raw, hit, 1.0, EXACT)
        if candidates is None:
            return StoreMatch(raw, alias, 1.0, EXACT)
    scored = sorted(((similarity(raw, c), c) for c in names), key=lambda x: (-x[0], x[1]))
    if not scored or scored[0][0] < medium:
        return StoreMatch(raw, None, scored[0][0] if scored else 0.0, NEW,
                          [c for s, c in scored[:3] if s >= medium - 0.12])
    best, canon = scored[0]
    others = [c for s, c in scored[1:4] if s >= medium]
    if best >= high:
        # ikki nomzod deyarli teng («Akfa» va «Akfa Plast») — jim tanlanmaydi, so'raladi
        if len(scored) > 1 and scored[1][0] >= high and best - scored[1][0] < 0.03 and best < 0.99:
            return StoreMatch(raw, canon, best, MEDIUM_LEVEL, others)
        return StoreMatch(raw, canon, best, HIGH_LEVEL, others)
    return StoreMatch(raw, canon, best, MEDIUM_LEVEL, others)


def default_rank(name: str) -> int:
    """Standart do'konlar tartibi (0..5); boshqalar — 100."""
    k = store_key(name)
    for i, c in enumerate(CANONICAL_STORES):
        if store_key(c) == k:
            return i
    return 100


def order_stores(names: Sequence[str], last_used: Optional[Dict[str, int]] = None) -> List[str]:
    """Tezkor tanlov tartibi: 6 ta standart (belgilangan tartibda), so'ng oxirgi ishlatilganlar, so'ng alifbo."""
    last_used = last_used or {}
    uniq: Dict[str, str] = {}
    for n in names:
        n = clean_name(n)
        if n:
            uniq.setdefault(store_key(n), n)
    lu = {store_key(k): v for k, v in last_used.items()}
    return sorted(uniq.values(), key=lambda n: (default_rank(n), -int(lu.get(store_key(n), 0) or 0), n.casefold()))

