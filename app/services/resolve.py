"""🔗 Kanonik nomni topish: usta (Мастера), do'kon (Поставщики / Баланс магазинов), o'lchov birligi (Ед. изм.).

Har qanday yozishdan oldin aytilgan / yozilgan nom Справочник dagi mavjud nomga moslanadi — tasodifiy dublikatlar
(«Samad» va «Самад Уста») paydo bo'lmaydi:
1. kirill / lotin farqisiz aniq moslik (`search.normalize`);
2. o'zbekcha qo'shimchalar va yordamchi so'zlar olib tashlanadi («Samadga», «Samat ustaga», «Akfa do'konidan»);
3. so'z boshi (prefiks) mosligi: «Samad» -> «Самад Уста»;
4. Levenshtein o'xshashligi >= 0.72: «Samat» -> «Самад».
Hech biri mos kelmasa — None (yangi nom faqat foydalanuvchi aniq tasdiqlasa qo'shiladi)."""
from __future__ import annotations

import re
from typing import Iterable, List, Optional, Sequence, Tuple

from app.services.search import normalize

THRESHOLD = 0.72
MASTER_THRESHOLD = 0.68              # ustalar: talaffuz (fonetik) o'xshashligi

# 📦 tizim yozuvlari (⚖️ qoldiqni to'g'rilash) — usta EMAS: ro'yxatlar, moslash va Dashboard dan chiqariladi
SYSTEM_ADJUSTMENT_RECIPIENTS = frozenset({"Корректировка остатка (-)", "Корректировка остатка (+)",
                                          "Корректировка остатка"})


def is_system_adjustment(name: str) -> bool:
    s = " ".join(str(name or "").split()).casefold()
    return bool(s) and (s in {x.casefold() for x in SYSTEM_ADJUSTMENT_RECIPIENTS} or s.startswith("корректировка остатка"))


# 🥗 Oziq-ovqat: «Прочие расходы» kategoriyasi va qarz jurnalidagi alohida hisob (do'kon nomi)
FOOD_STORE = "Озиқ-овқат"
FOOD_CATEGORY = "Озиқ-овқат"
FOOD_WORDS = ("oziq", "ovqat", "tushlik", "tushlig", "nonushta", "bozorlik", "oshxona", "ozuq", "озиқ", "овқат", "тушлик",
              "нонушта", "бозорлик", "ошхона", "тушлиг", "продукт", "питани", "обед", "завтрак", "ужин", "столов",
              "groceries", "food")


# 🥗 Eski / muqobil nomlar — hammasi bitta «Озиқ-овқат» hisobi (kategoriya ham, qarz do'koni ham)
FOOD_ALIASES = frozenset({
    "do'kon xarajati", "dokon xarajati", "do'kon xarajatlari", "докон харажати", "дўкон харажати",
    "дукон харажати", "дўкон харажатлари", "bozorlik", "bozorcha", "бозорлик", "бозорча", "озиқ-овқат",
    "озик-овкат", "oziq-ovqat", "oziq ovqat", "oziqovqat", "озиқ овқат", "питание", "питание (озиқ-овқат)",
    "питание (oziq-ovqat)"})


def food_label_key(text: str) -> str:
    import re
    s = str(text or "").replace("‘", "'").replace("’", "'").replace("ʻ", "'").replace("ʼ", "'").replace("`", "'")
    s = re.sub(r"^[^\w(]+", "", s.strip())                 # boshidagi emoji / belgilar («🥗 Oziq-ovqat»)
    return " ".join(s.split()).casefold()


def is_food_label(text: str) -> bool:
    """Kategoriya / do'kon nomi aynan oziq-ovqat hisobimi: «Do'kon xarajati», «Bozorlik», «🥗 Oziq-ovqat» -> True."""
    return food_label_key(text) in FOOD_ALIASES


def is_food(text: str) -> bool:
    """«Oziq-ovqatga 250 ming», «ustalar tushligi», «продукты питания» -> True."""
    low = str(text or "").lower().replace("‘", "'").replace("’", "'").replace("ʻ", "'")
    return any(w in low for w in FOOD_WORDS)

# yordamchi so'zlar (normalize dan keyin, lotin): usta, aka, do'kon, magazin...
_FILLER = {"usta", "ustasi", "ustaga", "ustadan", "ustani", "aka", "akaga", "opa", "dokon", "dokoni", "dokonidan",
           "dokondan", "dokoniga", "dokonga", "magazin", "magazina", "magazinu", "magazine", "master", "mastera",
           "masteru", "u", "v", "iz", "dlya", "ot", "ga", "dan", "uchun"}
_SUFFIXES = ("laridan", "lariga", "larga", "ning", "idan", "dagi", "iga", "dan", "ga", "ka", "qa", "ni", "da",
             "u", "ym", "om", "a")


def levenshtein(a: str, b: str) -> int:
    if a == b:
        return 0
    if not a or not b:
        return max(len(a), len(b))
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def similarity(a: str, b: str) -> float:
    """0..1 (1 — bir xil). Kirill / lotin farqisiz."""
    a, b = normalize(a).replace(" ", ""), normalize(b).replace(" ", "")
    if not a or not b:
        return 0.0
    return 1.0 - levenshtein(a, b) / max(len(a), len(b))


def _strip(word: str) -> str:
    for suf in _SUFFIXES:
        if word.endswith(suf) and len(word) - len(suf) >= 3:
            return word[: -len(suf)]
    return word


def core_words(text: str) -> List[str]:
    """Muhim so'zlar: qo'shimchalarsiz, yordamchi so'zlarsiz («Samat ustaga» -> ["samat"])."""
    words = [w for w in normalize(text).split() if w]
    out = [_strip(w) for w in words if w not in _FILLER]
    out = [w for w in out if w not in _FILLER]
    return out or [_strip(w) for w in words]


def _score(query: str, cand: str) -> float:
    q_words, c_words = core_words(query), core_words(cand)
    if not q_words or not c_words:
        return 0.0
    q, c = "".join(q_words), "".join(c_words)
    if q == c:
        return 1.0
    best = similarity(q, c)
    # bitta so'z bilan aytilgan nom: nomzodning istalgan so'ziga (yoki boshiga) solishtiriladi
    for qw in q_words:
        for cw in c_words:
            short, long_ = sorted((qw, cw), key=len)
            if len(short) >= 4 and len(short) / len(long_) >= 0.5 and long_.startswith(short):
                best = max(best, 0.9 if len(q_words) == 1 or len(c_words) == 1 else 0.85)
            best = max(best, similarity(qw, cw) * (0.98 if len(q_words) == 1 else 0.9))
    if c.startswith(q) and len(q) >= 4 and len(q) / len(c) >= 0.5:
        best = max(best, 0.92)
    return best


def resolve(query: str, candidates: Iterable[str], threshold: float = THRESHOLD) -> Tuple[Optional[str], List[str]]:
    """(kanonik nom yoki None, o'xshash nomlar ro'yxati — kamayish tartibida).

    Aniq moslik yoki yagona eng yaxshi nomzod >= threshold bo'lsa — o'sha. Ikki nomzod deyarli teng bo'lsa — None
    (foydalanuvchidan so'raladi)."""
    query = " ".join(str(query or "").split())
    cands = [c for c in dict.fromkeys(str(x).strip() for x in candidates) if c]
    if not query or not cands:
        return None, []
    qn = normalize(query).replace(" ", "")
    for c in cands:
        if normalize(c).replace(" ", "") == qn:
            return c, [c]
    scored = sorted(((_score(query, c), c) for c in cands), key=lambda x: -x[0])
    good = [(s, c) for s, c in scored if s >= threshold]
    if not good:
        return None, [c for s, c in scored[:3] if s >= threshold - 0.15]
    if len(good) > 1 and good[0][0] - good[1][0] < 0.03 and good[0][0] < 0.99:
        return None, [c for _s, c in good[:5]]                  # noaniq: «Samad Uста» va «Samandar»
    return good[0][1], [c for _s, c in good[:5]]


# ---------------- 📏 o'lchov birliklari ----------------
_UNIT_SYNONYMS = {
    "шт": ("dona", "дона", "ta", "та", "sht", "shtuk", "shtuka", "штук", "штука", "шт", "шт.", "pcs", "pc", "дан"),
    "кг": ("kg", "кг", "kilo", "kilogramm", "kilogram", "килограмм", "кило",
           "kram", "крам"),   # «kram» — ovozdan noto'g'ri eshitilgan «kg»
    "рулон": ("rulon", "рулон", "o'ram", "oram", "ўрам", "орам", "roll"),
    "м": ("metr", "метр", "m", "м", "metre", "meter"),
    "л": ("litr", "литр", "l", "л", "liter", "litre"),
    "комплект": ("komplekt", "комплект", "компл", "to'plam", "toplam", "тўплам", "топлам", "set", "kompl"),
    "пачка": ("pachka", "пачка", "quti", "қути", "кути", "karobka", "korobka", "коробка", "каробка", "упак",
              "упаковка", "qadoq", "қадоқ", "pack", "box"),
    "лист": ("list", "лист", "varaq", "варақ", "варак"),
    "кв. м": ("kv m", "kv.m", "kvm", "кв м", "кв. м", "кв.м", "m2", "м2", "kvadrat", "квадрат"),
    "пара": ("para", "пара", "juft", "жуфт"),
    "баллон": ("ballon", "баллон", "balon"),
    "банка": ("banka", "банка"),
    "мешок": ("meshok", "мешок", "qop", "қоп", "коп"),
    "ведро": ("vedro", "ведро", "chelak", "челак"),
}
_UNIT_INDEX = {normalize(s).replace(" ", ""): canon for canon, syns in _UNIT_SYNONYMS.items() for s in syns + (canon,)}


def canonical_unit(text: str, units: Sequence[str]) -> Optional[str]:
    """Aytilgan birlik -> Справочник «Ед. изм.» dagi aynan o'sha birlik («dona» / «ta» -> «шт»).
    Справочник da sinonim guruhidan boshqa yozuv bo'lsa («компл», «упак») — o'sha qaytadi. Topilmasa None."""
    raw = str(text or "").strip()
    if not raw:
        return None
    key = normalize(raw.rstrip(".")).replace(" ", "")
    group = _UNIT_INDEX.get(key)
    units = [u for u in units if str(u).strip()]
    for u in units:                                          # 1) aynan Справочник dagi yozuv
        if normalize(u).replace(" ", "") == key:
            return u
    if group:
        for u in units:                                      # 2) shu sinonim guruhidagi Справочник yozuvi
            if _UNIT_INDEX.get(normalize(u.rstrip(".")).replace(" ", "")) == group:
                return u
        return group                                         # 3) kanonik (Справочник da hali yo'q)
    hit, _ = resolve(raw, units, threshold=0.8)
    return hit


def is_known_unit(text: str) -> bool:
    return normalize(str(text or "").rstrip(".")).replace(" ", "") in _UNIT_INDEX


# ---------------- 👷 ustalar: fonetik moslash ----------------
_MASTER_TITLES = {"usta", "ustasi", "ustaga", "ustadan", "ustani", "ustam", "aka", "akaga", "aga", "master", "mastera",
                  "masteru", "bratan", "brat"}
# o'zbek / rus yozilishidagi tez-tez almashadigan tovushlar (lotin, normalize dan keyin)
_FOLD = (("sh", "s"), ("ch", "c"), ("ts", "c"), ("x", "h"), ("q", "k"), ("g", "k"), ("o", "a"), ("u", "a"),
         ("e", "i"), ("y", "i"), ("d", "t"), ("b", "p"), ("z", "s"), ("v", "f"), ("w", "f"), ("j", "c"))


def phonetic(word: str) -> str:
    """«Somad», «Samat», «Самад» -> «samat»; «Bekzod», «Бегзод» -> «pikset»; ь / ъ / ' olib tashlanadi."""
    w = normalize(word).replace(" ", "")
    for a, b in _FOLD:
        w = w.replace(a, b)
    return re.sub(r"(.)\1+", r"\1", w)


def master_core(name: str) -> List[str]:
    """«Samat ustaga», «Самат уста», «Somadga» -> ["samat"] / ["somad"] (unvon va qo'shimchalarsiz)."""
    words = [w for w in normalize(name).split() if w and w not in _MASTER_TITLES]
    return [_strip(w) for w in words if _strip(w) not in _MASTER_TITLES] or [_strip(w) for w in normalize(name).split()]


def _master_score(query: str, cand: str) -> float:
    qw, cw = master_core(query), master_core(cand)
    if not qw or not cw:
        return 0.0
    best = 0.0
    q_all, c_all = phonetic("".join(qw)), phonetic("".join(cw))
    if q_all and q_all == c_all:
        return 1.0
    best = max(best, 1.0 - levenshtein(q_all, c_all) / max(len(q_all), len(c_all), 1))
    for a in qw:
        pa = phonetic(a)
        for b in cw:
            pb = phonetic(b)
            if not pa or not pb:
                continue
            sim = 1.0 - levenshtein(pa, pb) / max(len(pa), len(pb))
            if len(pa) >= 4 and len(pb) >= 4 and (pb.startswith(pa) or pa.startswith(pb)) \
                    and min(len(pa), len(pb)) / max(len(pa), len(pb)) >= 0.5:
                sim = max(sim, 0.9)                      # «Samadjon» -> «Самат уста»
            best = max(best, sim * (1.0 if len(qw) == 1 or len(cw) == 1 else 0.95))
    return best


def resolve_master_name(query: str, masters: Iterable[str],
                        threshold: float = MASTER_THRESHOLD) -> Tuple[Optional[str], List[str]]:
    """👷 Aytilgan ism -> Справочник «Мастера» dagi aniq nom («Samadga», «Somadga» -> «Самат уста»).
    Tizim yozuvlari («Корректировка остатка …») hech qachon nomzod bo'lmaydi. Ikki nomzod deyarli teng bo'lsa —
    None (foydalanuvchidan so'raladi). Mos kelmasa — None: yangi usta faqat tasdiq bilan qo'shiladi."""
    query = " ".join(str(query or "").split())
    cands = [c for c in dict.fromkeys(str(x).strip() for x in masters) if c and not is_system_adjustment(c)]
    if not query or not cands or is_system_adjustment(query):
        return None, []
    qn = normalize(query).replace(" ", "")
    for c in cands:
        if normalize(c).replace(" ", "") == qn:
            return c, [c]
    scored = sorted(((_master_score(query, c), c) for c in cands), key=lambda x: -x[0])
    good = [(s, c) for s, c in scored if s >= threshold]
    if not good:
        return None, [c for s, c in scored[:3] if s >= threshold - 0.15]
    top = [c for s, c in good if good[0][0] - s < 0.03]
    if len(top) > 1:
        # bir xil odam ikki marta yozilgan («Дилмурод» va «Дилмурод уста») — Справочник dagi birinchisi
        keys = {phonetic("".join(master_core(c))) for c in top}
        if len(keys) == 1:
            return min(top, key=cands.index), [c for _s, c in good[:5]]
        if good[0][0] < 0.99:
            return None, [c for _s, c in good[:5]]
    return good[0][1], [c for _s, c in good[:5]]


_SPLIT = re.compile(r"\s*[,;]\s*")
