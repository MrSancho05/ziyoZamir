"""🎯 Katalog bo'yicha so'zma-so'z moslashtirish (lotin / kirill / rus, so'z tartibi va qo'shimchalardan qat'i nazar).

«petlya polugarbatiy», «полугорбатый», «polu gorbati», «pryamoy petlya» -> aynan kerakli petlya; bitta «petlya» ->
HAMMA petlyalar. «polu…» qo'shimchasi — alohida mahsulot belgisi: «polugarbati» hech qachon «garbati» emas va aksincha."""
from __future__ import annotations

import difflib
import re
from functools import lru_cache
from typing import List, Optional, Sequence, Tuple

from app.services import i18n_names as N
from app.services.search import normalize

LIMIT = 10
_TOKEN = re.compile(r"\d+(?:[.,]\d+)?|[^\W\d_]+(?:['‘’ʻʼ`][^\W\d_]*)*")
# nomning bir qismi emas: sanoq / o'lchov so'zlari, kelishik qo'shimchalari, umumiy so'zlar
_NOISE = {"dan", "ni", "ga", "da", "ta", "dona", "sht", "stuk", "stuka", "stuki", "kg", "kilo", "sm", "mm", "lik",
          "li", "uchun", "dla", "maxsulot", "maxsuloti", "maxsulotidan", "masulot", "masuloti", "tovar", "tovari",
          "tovaridan", "material", "materiali"}
_SUFFIXES = ("laridan", "larini", "lariga", "lardan", "larni", "larga", "ning", "dan", "ni", "ga")
_COUNTED = re.compile(r"(?<![\w.,])\d+\s*-?\s*(?:ta|та|dona|дона|шт|штук[аи]?)(?!\w)", re.I)    # «8 ta» — miqdor
_POLU = re.compile(r"^pal[au]?(?=(?:garbat|karbat))")


def _fold(word: str) -> str:
    """Bitta so'zning qiyoslash shakli: o/a farqisiz va sifat / kelishik unlilarisiz
    («polugorbatiy», «полугорбатая», «polugarbati» -> «palugarbat»)."""
    w = normalize(word).replace(" ", "").replace("o", "a")
    while len(w) > 4 and w[-1] in "aeiu":
        w = w[:-1]
    return w


def _tokens(text: str, strip_case: bool = False) -> Tuple[str, ...]:
    out: List[str] = []
    for raw in _TOKEN.findall(str(text or "")):
        if raw[0].isdigit():
            out.append(raw.replace(",", "."))
            continue
        word = normalize(raw).replace(" ", "")
        if not word or word in _NOISE:
            continue
        if strip_case:
            for suffix in _SUFFIXES:
                if word.endswith(suffix) and len(word) - len(suffix) >= 4:
                    word = word[:-len(suffix)]
                    break
        out.append(_fold(word))
    merged: List[str] = []
    for tok in out:                                   # «polu garbati», «пол горбатая» -> bitta so'z
        if merged and merged[-1] in ("palu", "pal") and tok.startswith(("garbat", "karbat")):
            merged[-1] = "palu" + tok
        else:
            merged.append(tok)
    return tuple(_POLU.sub("palu", tok) for tok in merged)


@lru_cache(maxsize=4096)
def _cached(text: str) -> Tuple[str, ...]:
    return _tokens(text)


def _forms(name: str) -> List[Tuple[str, ...]]:
    """Mahsulot nomining hamma yozilishi: katalog (ru), uz lotin, uz kirill."""
    seen = {name, N.localize_product_name(name, "uz"), N.localize_product_name(name, "cyrl")}
    return [f for f in (_cached(s) for s in sorted(seen)) if f]


def _token_score(q: str, p: str) -> float:
    if q == p:
        return 1.0
    if q[0].isdigit() or p[0].isdigit() or q.startswith("palu") != p.startswith("palu"):
        return 0.0
    if len(q) < 4 or len(p) < 3:
        return 0.0
    if p.startswith(q):
        return 0.9
    ratio = difflib.SequenceMatcher(None, q, p).ratio()
    return ratio * 0.9 if ratio >= 0.8 else 0.0


def _cover(query: Sequence[str], form: Sequence[str]) -> float:
    """So'rovdagi HAR BIR so'z nomning alohida so'ziga mos kelsa — o'rtacha ball, aks holda 0."""
    free, total = list(form), 0.0
    for q in query:
        best = max(range(len(free)), key=lambda i: _token_score(q, free[i]), default=None)
        score = _token_score(q, free[best]) if best is not None else 0.0
        if not score:
            return 0.0
        total += score
        free.pop(best)
    return total / len(query)


def match(query: str, names: Sequence[str]) -> Tuple[Optional[str], List[str]]:
    """(aniq bitta mahsulot, []) yoki (None, hamma mos variantlar) yoki (None, [])."""
    for q in dict.fromkeys((_tokens(query), _tokens(query, strip_case=True))):
        if not q:
            continue
        same, covered = [], []
        for name in names:
            forms = _forms(name)
            if any(sorted(f) == sorted(q) for f in forms):
                same.append(name)
            score = max((_cover(q, f) for f in forms), default=0.0)
            if score:
                covered.append((score, name))
        if len(same) == 1:
            return same[0], []
        if covered:
            best = max(s for s, _n in covered)
            top = [n for s, n in sorted(covered, key=lambda x: (-x[0], len(x[1]))) if s >= best - 0.08]
            return (top[0], []) if len(top) == 1 else (None, top[:LIMIT])
    return None, []


def uncounted(query: str) -> str:
    """AI yuborgan nomdagi ortiqcha miqdor olib tashlanadi («petlya pryamoy 8 ta» -> «petlya pryamoy»).
    Menyu gaplarida ishlatilmaydi: u yerda miqdor alohida o'qiladi."""
    return " ".join(_COUNTED.sub(" ", str(query or "")).split()) or str(query or "")


def same_name(query: str, name: str) -> bool:
    """Faqat yozilishi farq qiladi («polugarbatiy» = «polugarbati», so'z tartibi) — ortiqcha / kam so'z yo'q."""
    q = _tokens(query)
    return bool(q) and len(q) >= len(_TOKEN.findall(str(query))) and any(sorted(f) == sorted(q) for f in _forms(name))


def family(query: str, names: Sequence[str]) -> List[str]:
    """«petlya <tushunarsiz so'z>» — nomi shu so'z bilan boshlanadigan oilaning HAMMA mahsuloti."""
    forms = {n: _forms(n) for n in names}
    heads: dict = {}
    for name, fs in forms.items():
        for head in {f[0] for f in fs}:
            heads.setdefault(head, set()).add(name)
    words = _tokens(query, strip_case=True)
    if len(words) > 3 or any(w[0].isdigit() for w in words):         # butun gap — mahsulot nomi emas
        return []
    for q in words:
        if len(q) >= 4 and len(heads.get(q, ())) >= 2:
            return [n for n in names if any(q in f for f in forms[n])][:LIMIT]
    return []
