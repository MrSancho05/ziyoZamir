"""🧹 Gapdagi mahsulot nomini tozalash va katalogdan topish (sof funksiyalar).

«Mix mahsuloti», «Mix kram», «Salaska 50dan», «Petlyadan» -> katalogdagi «Mix», «Salaska 50», «Petlya».

Tartib: asl matn → umumiy so'zlarsiz (mahsulot / tovar / material ...) → o'lchov so'zlarisiz → kelishik
qo'shimchasisiz. Har bosqich faqat KATALOGGA mos kelsa ishlatiladi, shuning uchun nomining o'zi «-ka», «-ga»
bilan tugaydigan yoki «mm» bor mahsulotlar buzilmaydi."""
from __future__ import annotations

import re
from typing import List, Optional, Sequence, Tuple

from app.services.i18n_names import aliases, contains_any, exact_any, fuzzy_any, localize_product_name
from app.services.search import exact_match, normalize

_FILLER = re.compile(
    r"(?<![\w'])(?:ma[hx]sulot|ма[ҳх]сулот|махсулод|tovar|товар|material|материал|produkt|продукт|"
    r"x?omashyo|hom\s?ashyo|хомаш[её]|narsa|нарса)[\w']*", re.I)
# «salaska moli» — faqat oxirida va oldida boshqa so'z bo'lsa
_MOL = re.compile(r"(?<=\S)\s+(?:mol|мол)(?:i|ni|idan|ini|iga|dan|lari\w*|и|ни|идан)?\s*$", re.I)
_CASE = r"(?:dan|ni|ga|da|ning|lar|lari|дан|ни|га|да|нинг|лар|лари)"
_LOOSE = re.compile(rf"(?<![\w'])-?{_CASE}(?![\w'])", re.I)          # alohida qolgan «dan», «ni»
_TAIL = r"(?:dan|da|ga|ni|ning|lab)?"

_COUNT_UNITS = (r"(?:kg|кг|kilo(?:gram{1,2})?|кило(?:грам{1,2})?|k?ram{1,2}|к?рам{1,2}|gram{1,2}|грам{1,2}|gr|гр|"
                r"dona|дона|sht|shtuk[ai]?|шт|штук[аи]?|pachka|пачк[аи]|пачек|[kq]arobka|korobka|коробк[аи]|"
                r"quti|қути|metr|метр(?:а|ов)?|litr|литр(?:а|ов)?)")
_SIZE_UNITS = r"(?:sm|см|mm|мм|l|л|m|м)"
_NUM = r"\d+(?:[.,]\d+)?"
_QTY_UNIT = re.compile(rf"(?<![\w.,]){_NUM}\s*{_COUNT_UNITS}{_TAIL}\.?(?![\w'])", re.I)   # «48 kg»
_UNIT = re.compile(rf"(?<![\w'])(?<!\d\s)(?<!\d){_COUNT_UNITS}{_TAIL}\.?(?![\w'])", re.I)  # «Mix kram»
# oxirida sonsiz qolgan sanoq so'zi: «kromka 1.19 dona» / «… ta» (1.19 — o'lcham, miqdor emas)
_TRAIL_COUNT = re.compile(r"(?<=\S)\s+(?:ta|dona|та|дона|шт)\.?$", re.I)
_LONE_SIZE = re.compile(rf"(?<![\w'])(?<!\d\s)(?<!\d){_SIZE_UNITS}\.?(?![\w'])", re.I)

# uzunidan qisqasiga
_SUFFIXES = sorted(("laridan", "larini", "lariga", "larning", "lardan", "larni", "larga", "lari", "lar", "ning",
                    "dagi", "dan", "ni", "ga", "qa", "ka", "da",
                    "ларидан", "ларини", "ларига", "ларнинг", "лардан", "ларни", "ларга", "лари", "лар", "нинг",
                    "даги", "дан", "ни", "га", "қа", "ка", "да"), key=len, reverse=True)


def _squash(s: str) -> str:
    return " ".join(s.split()).strip(" ,.:;-–—")


def _sub(pattern: re.Pattern, text: str) -> str:
    """Olib tashlaydi; hech narsa qolmasa — matn o'zgarmaydi."""
    return _squash(pattern.sub(" ", text)) or text


def strip_filler(text: str) -> str:
    s = _squash(str(text or ""))
    out = _sub(_MOL, _sub(_FILLER, s))
    return _sub(_LOOSE, out) if out != s else out


def clean(text: str) -> str:
    """Umumiy so'zlar va o'lchov so'zlarisiz nom («Mix kram mahsuloti» -> «Mix»)."""
    s = _sub(_LOOSE, strip_filler(text))
    return _sub(_LONE_SIZE, _sub(_UNIT, _sub(_QTY_UNIT, s)))


def _stem(token: str) -> str:
    """Bitta so'zdan kelishik qo'shimchasini kesadi («50dan» -> «50», «Petlyadan» -> «Petlya»)."""
    low = token.casefold()
    for suffix in _SUFFIXES:
        if low.endswith(suffix):
            stem = token[:-len(suffix)].rstrip("-'’")
            if stem.isdigit() or (len(stem) >= 3 and stem[-1].isalnum()):
                return stem
    return token


def stems(text: str) -> List[str]:
    """Qo'shimchasiz variantlar: faqat oxirgi so'z / barcha so'zlar."""
    words = clean(text).split()
    if not words:
        return []
    out = []
    for cand in (words[:-1] + [_stem(words[-1])], [_stem(w) for w in words]):
        s = " ".join(cand)
        if cand != words and s not in out:
            out.append(s)
    return out


def _variants(query: str) -> List[str]:
    out: List[str] = []
    for v in (query, strip_filler(query), _TRAIL_COUNT.sub("", _squash(str(query or ""))), clean(query), *stems(query)):
        if v and v not in out:
            out.append(v)
    return out


def exact(query: str, names: Sequence[str]) -> Optional[str]:
    for v in _variants(query):
        hit = exact_match(v, names) or exact_any(v, names)          # uz / кирилл / рус
        if hit:
            return hit
    return None


def _word_hits(query: str, names: Sequence[str]) -> List[str]:
    """Kesilgan o'zak faqat butun so'z(lar) bo'yicha mos keladi («Dumka» -> «Dum…» ichidan qidirilmaydi)."""
    words = [normalize(w) for w in query.split() if normalize(w)]
    if not words:
        return []

    def has(name: str) -> bool:
        forms = {normalize(name), normalize(localize_product_name(name, "uz"))} | {normalize(a) for a in aliases(name)}
        tokens = {t for f in forms for t in f.split()}
        return all(w in tokens for w in words)
    return [n for n in names if has(n)]


def partial(query: str, names: Sequence[str]) -> List[str]:
    """Nomning bir qismi aytilgan («petlya mahsulotidan» -> barcha petlyalar)."""
    hits = contains_any(clean(query), names)
    for s in ([] if hits else stems(query)):
        hits = _word_hits(s, names)
        if hits:
            break
    return sorted(hits, key=lambda n: (len(n), n.casefold()))


def similar(query: str, names: Sequence[str], limit: int = 3) -> List[str]:
    for v in [clean(query), *stems(query)]:
        hits = fuzzy_any(v, names, limit=limit)
        if hits:
            return hits
    return []


def same_numbers(query: str, name: str) -> bool:
    """«Salaska 60» hech qachon «Salaska 50» ning o'zi deb olinmaydi."""
    nums = set(re.findall(r"\d+", clean(query)))
    return nums <= set(re.findall(r"\d+", name))


def find(query: str, names: Sequence[str], limit: int = 3) -> Tuple[Optional[str], List[str]]:
    """(yagona mos nom, []) yoki (None, nomzodlar); ikkalasi bo'sh — katalogda umuman yo'q."""
    hit = exact(query, names)
    if hit:
        return hit, []
    hits = partial(query, names)
    if not hits:
        hits = similar(query, names, limit)
        if len(hits) == 1 and not same_numbers(query, hits[0]):
            return None, hits                                        # faqat so'raladi
    if len(hits) == 1:
        return hits[0], []
    return None, hits


_SIZED = re.compile(r"\d\s*-?\s*(?:lik|li|лик|ли)(?!\w)|\d[.,]\d", re.I)


def lookup(query: str, names: Sequence[str]) -> Tuple[Optional[str], List[str]]:
    """Tugmali oynalar uchun: (aniq nom, qism mosliklar) — ovozdagi bilan bir xil qoidalar («16 lik» — tutqich 160,
    «ef 15 skoba» — F15, «Salaska 50dan» — Салазки 50, «kromka pvx»). «ruchka 16» dagi 16 — miqdor bo'lishi mumkin."""
    from app.services import product_query as Q
    hit = exact(query, names)
    if hit:
        return hit, []
    handle = Q._HANDLE.search(str(query))
    q = Q.normalize_query(query) if not handle or _SIZED.search(str(query)) else str(query)
    hit = exact(q, names) if q != query else None
    code = Q.staple_code(q) if not hit and Q.is_staple_query(q) else ""
    if code:
        staples = [n for n in names if Q.is_staple_query(n)]
        same = [n for n in staples if Q.staple_code(n) == code]
        return (same[0], []) if len(same) == 1 else (None, [n for n in staples if Q.staple_code(n).startswith(code)] or staples)
    if hit:
        return hit, []
    from app.services import name_match as NM
    hit, variants = NM.match(q, names)                  # 🎯 «polugarbatiy», so'z tartibi
    if hit:
        return hit, []
    alias = Q.spoken_alias(q)
    if alias:
        hit = exact(alias, names)
        hits = [] if hit else partial(alias, names)
        if hit or hits:
            return hit, hits
    return None, list(dict.fromkeys([*partial(q, names), *variants]))


# ---------------- yangi mahsulot nomi ----------------
_VOWELS = "aeiouаеёиоуэюяў"


def new_name(text: str) -> str:
    """➕ Yangi mahsulot shu toza nom bilan saqlanadi. Qo'shimchalardan faqat xavfsizlari (-dan, -ni, -ning,
    -dagi) kesiladi: «Falga», «Ruchka», «Voda» o'zgarmaydi."""
    s = clean(text)
    words = s.split()
    if not words:
        return ""
    last = words[-1]
    m = re.fullmatch(r"(\d+)-?(?:dan|ni|ning|dagi|дан|ни|нинг|даги|ga|га)", last, re.I)
    if m:
        words[-1] = m.group(1)
    else:
        m = re.fullmatch(r"([^\W\d_]{4,}?)-?(dan|ning|dagi|ni|дан|нинг|даги|ни)", last, re.I)
        # «Televizor kronshteyni» — bu kronshteyn + i: so'z birikmasida «ni» kesilmaydi
        accusative = m and m.group(2).casefold() in ("ni", "ни")
        if m and (not accusative or (len(words) == 1 and (m.group(2).casefold() == "ni"
                                                         or m.group(1)[-1].casefold() in _VOWELS))):
            words[-1] = m.group(1)
    return " ".join(words)
