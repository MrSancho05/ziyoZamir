"""🔎 Mahsulot so'rovini va katalog nomlarini normallashtirish (sof funksiyalar, Sheets / Telegram siz).

* `rename_uz / rename_cyrl / rename_ru` — «mebel oyog'i» -> «nojka», «mebel shpingaleti» -> «shpingalet»;
* `normalize_query` — ovoz / matndagi tutqich o'lchamlari («12.8 lik ruchka» -> «ruchka 128») va stepler skobasi
  kodlari («ef 15 skoba» -> «skoba F15»); boshqa raqamlarga (miqdor, narx) tegilmaydi;
* `staple_code` — katalog nomi / so'rovdagi skoba kodi («Скоба J10 (10)» -> «J1010»)."""
from __future__ import annotations

import re
from typing import Any, Optional

_APOS = str.maketrans({"‘": "'", "’": "'", "`": "'", "ʻ": "'", "ʼ": "'"})

_LEG_UZ = re.compile(r"\bmebel\s+oyo(?:g'?i?|qi?)(?![\w'])", re.I)
_LEG_CYR = re.compile(r"\bмебел[ьъ]?\s+оё[ғг]и?(?!\w)", re.I)
_LEG_RU = re.compile(r"\bножк([аи])\s+мебел(?:и|ьн\w*)", re.I)
_SHP_UZ = re.compile(r"shpingalet", re.I)
_SHP_CYR = re.compile(r"шпингалет", re.I)
_MEBEL_UZ = re.compile(r"(?<!\w)mebel(?:niy|iy)?(?!\w)", re.I)
_MEBEL_CYR = re.compile(r"(?<!\w)мебел(?:ь|ьный|ный)?(?!\w)", re.I)


def _cap(text: str, like: str) -> str:
    return text[:1].upper() + text[1:] if like[:1].isupper() else text


def _squash(s: str) -> str:
    return " ".join(s.split()).strip(" ,-")


def _legs(name: str, pattern: re.Pattern, word: str) -> Optional[str]:
    if not pattern.search(name):
        return None
    rest = _squash(pattern.sub(" ", name))
    return _cap(_squash(f"{word} {rest}"), name.strip())


def rename_uz(name: str) -> str:
    s = str(name or "").translate(_APOS)
    legs = _legs(s, _LEG_UZ, "nojka")
    if legs is not None:
        return legs
    if _SHP_UZ.search(s) and _MEBEL_UZ.search(s):
        out = re.sub(r"shpingaleti(?!\w)", "shpingalet", _squash(_MEBEL_UZ.sub(" ", s)), flags=re.I)
        return _cap(out, s.strip())
    return str(name or "")


def rename_cyrl(name: str) -> str:
    s = str(name or "")
    legs = _legs(s, _LEG_CYR, "ножка")
    if legs is not None:
        return legs
    if _SHP_CYR.search(s) and _MEBEL_CYR.search(s):
        out = re.sub(r"шпингалети(?!\w)", "шпингалет", _squash(_MEBEL_CYR.sub(" ", s)), flags=re.I)
        return _cap(out, s.strip())
    return str(name or "")


def rename_ru(name: str) -> str:
    """Faqat shpingalet; oyoqlarning ruscha nomi («Ножка мебельная») o'zgarmaydi."""
    s = str(name or "")
    if _SHP_CYR.search(s) and _MEBEL_CYR.search(s):
        return _cap(_squash(_MEBEL_CYR.sub(" ", s)), s.strip())
    return s


# ---------------- tutqich o'lchamlari ----------------
_HANDLE = re.compile(r"ruch|ручк|ruchk", re.I)
_SIZES = {"6.4": "64", "9.6": "96", "12.8": "128", "16": "160", "19": "192", "19.2": "192", "22.4": "224",
          "25.6": "256", "32": "320"}
_NOT_SIZE = (r"(?!\s\d{3}(?!\d))(?!\s*(?:ta|та|dona|дона|шт|штук\w*|pachka|пачка|пачек|korobka|коробк\w*|quti|қути|komplekt|компл\w*|"
             r"so'?m|sum|сум|сўм|uzs|ming|минг|тыс\w*|mln|млн|dan|дан)(?!\w))")
_SIZE = re.compile(r"(?<![\w.,])(\d{1,2}(?:[.,]\d)?)(?![\d.,]\d)(?![\d])(?:\s*-?\s*(?:lik|li|лик|ли|mm|мм|sm|см)(?!\w))?"
                   + _NOT_SIZE, re.I)


def _handle(s: str) -> str:
    size = []

    def sub(m: "re.Match[str]") -> str:
        hit = _SIZES.get(m.group(1).replace(",", "."))
        if hit is None:
            return m.group(0)
        size.append(hit)
        return hit
    out = _SIZE.sub(sub, s)
    if size:
        out = _squash(out)
        m = re.match(r"^(\d{2,3})\s+(.+)$", out)          # «128 ruchka» -> «ruchka 128»
        if m and m.group(1) == size[0]:
            out = f"{m.group(2)} {m.group(1)}"
    return out


# ---------------- stepler skobalari ----------------
_STAPLE = re.compile(r"skoba|скоба|скобы", re.I)
_LETTERS = {"ef": "F", "эф": "F", "f": "F", "ф": "F", "ji": "G", "джи": "G", "g": "G", "г": "G", "jey": "J",
            "джей": "J", "j": "J", "ж": "J"}
_CODE = re.compile(r"(?<!\w)(ef|эф|jey|джей|джи|ji|f|ф|g|г|j|ж)[\s\-]*(\d{1,2})(?:[\s\-]*(\d{2}))?(?![\w.,]\d)(?!\w)",
                   re.I)


def _code_sub(m: "re.Match[str]") -> str:
    return _LETTERS[m.group(1).lower()] + m.group(2) + (m.group(3) or "")


def is_staple_query(text: Any) -> bool:
    s = str(text or "").strip()
    return bool(_STAPLE.search(s) or _CODE.fullmatch(s))


def staple_code(text: Any) -> str:
    """Skoba kodi («F15», «G1010»); katalog nomidagi qavs ham qo'shiladi: «J10 (0.6)» -> «J1006»."""
    s = re.sub(r"[().,]", " ", str(text or ""))
    s = re.sub(r"(?<!\d)0 (\d)(?!\d)", r"0\1", s)
    m = _CODE.search(s)
    return _code_sub(m) if m else ""


# ---------------- so'zlashuvdagi nomlar ----------------
_SLIDE = re.compile(r"(?<!\w)(?:sala[sz]k[aiy]|sal[ao]zk[aiy]|саласк[аиы]|сал[ао]зка)", re.I)     # «Salaska 50dan» -> «salazka 50dan»
_EDGE = re.compile(r"kromka|кромк", re.I)
_PVC = re.compile(r"(?<!\w)(?:pvx|pvc|пвх)(?!\w)", re.I)
_BARE = re.compile(r"^\s*(9[.,]6|12[.,]8|16|19(?:[.,]2)?|22[.,]4|25[.,]6)\s*-?\s*(?:lik|li|лик|ли)\s*$", re.I)    # «16 lik» — tutqich


def spoken_alias(text: Any) -> str:
    """Aynan topilmasa — og'zaki nomning katalogdagi ko'rinishi; o'zgarmasa bo'sh satr."""
    s = str(text or "")
    out = _SLIDE.sub("salazka", s)
    return out if out != s else ""


def normalize_query(text: Any) -> str:
    s = str(text or "").translate(_APOS).strip()
    if _BARE.match(s):
        s = f"ruchka {s}"
    if _EDGE.search(s):                                       # «Kromka PVX 1x35» — katalogda «Кромка 1×35»
        s = _squash(_PVC.sub(" ", s))
        s = re.sub(r"(\d)\s*[xXхХ*]\s*(\d)", r"\1×\2", s)
    s = _LEG_RU.sub(lambda m: "ножк" + m.group(1), s)
    s = rename_uz(s)
    s = rename_cyrl(s)
    s = rename_ru(s)
    if _HANDLE.search(s):
        return _handle(s)
    if is_staple_query(s):
        s = _CODE.sub(_code_sub, s)
        s = re.sub(r"(?<![\w.,])10[\s\-]+10(?![\w.,])", "1010", s)
    return s
