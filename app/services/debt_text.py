"""🧽 «Товар / Описание» — odam o'qiydigan matn: `#A1B2C3` xeshlari va texnik yorliqlarsiz.

Yozuv qayerdan kelgani (Магазин kun summasi / Прочие расходы) ko'rinadigan matnda emas, SQLite
`supplier_debts.source` ustunida saqlanadi ("shop" / "other"); tranzaksiya raqami — `tx_id` ustunida."""
from __future__ import annotations

import re
from typing import Any, Tuple

# Ichki chaqiruvlar manbani shu qo'shimcha bilan bildiradi; saqlashda `split_description` uni ajratib oladi.
SHOP_TAG = " · Магазин"
MIRROR_TAG = " · Прочие расходы"
_TAGS = ((SHOP_TAG.strip(), "shop"), (MIRROR_TAG.strip(), "other"))
FOOD_LABEL = "Oziq-ovqat"

_HEX = re.compile(r"(?:^|(?<=\s))#[0-9A-Fa-f]{6}(?!\w)")
_APOSTROPHES = str.maketrans({c: "'" for c in "‘’ʻʼ`´"})
_TECHNICAL = {"магазин varag'idan", "kun summasi (menyu)", "avvalgi yozuv"}
_AUTO_DAY = re.compile(r"(?:озиқ-овқат|oziq-ovqat)(?: \d{2}\.\d{2}\.\d{4})?")     # shop_description(day)


def split_description(raw: Any) -> Tuple[str, str]:
    """(toza matn, manba). Toza matn qayta berilsa o'zgarmaydi."""
    before = " ".join(str(raw or "").split())
    text, source = before, ""
    while True:
        hit = next(((tag, src) for tag, src in _TAGS if text.endswith(tag)), None)
        if hit is None:
            break
        text, source = text[:-len(hit[0])].rstrip(), source or hit[1]
    text = " ".join(_HEX.sub("", text).split()).rstrip(" ·")
    key = text.translate(_APOSTROPHES).casefold()
    if key in _TECHNICAL or (source and (not key or _AUTO_DAY.fullmatch(key))):
        text = FOOD_LABEL
    elif text != before and text[:1].islower():
        text = text[0].upper() + text[1:]
    return text, source


def clean_description(raw: Any) -> str:
    return split_description(raw)[0]


def is_shop_entry(e: Any) -> bool:
    """«Магазин {yil}» kun summasidan kelgan qarz yozuvi (Dashboard kunlik summani alohida sanaydi)."""
    return getattr(e, "source", "") == "shop" or str(e.description or "").endswith(SHOP_TAG)


def is_other_entry(e: Any) -> bool:
    """«Прочие расходы» dan ko'chirilgan qarz yozuvi."""
    return getattr(e, "source", "") == "other" or str(e.description or "").endswith(MIRROR_TAG)


def is_mirror_entry(e: Any) -> bool:
    return is_shop_entry(e) or is_other_entry(e)
