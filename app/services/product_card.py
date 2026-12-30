"""📦 Mahsulot kartasi — bitta quruvchi (tugma, nom bilan qidiruv, 🎙 / matnli «... haqida ma'lumot»).

«Oxirgi narx» (eng yangi narxli «Приход»: narx, sana, do'kon) «O'rtacha narx» dan YUQORIDA turadi.
🧰 Usta narx ko'rmaydi (`prices=False`)."""
from __future__ import annotations

import re
from typing import Any, Dict

from app.services.categories import label as cat_label
from app.services.i18n_names import localize_product_name, localize_unit
from app.services.pay_report import last_price_text
from app.services.textfix import esc as escape
from app.utils.formatting import format_qty, format_uzs

_INFO = r"(?:haqida|ҳақида|bo'yicha|бўйича|to'g'risida|тўғрисида)"
_DATA = r"(?:ma'lumot|malumot|маълумот|info)\w*"
_GIVE = r"(?:\s+(?:ber\w*|ko'rsat\w*|кўрсат\w*|бер\w*|ayt\w*|айт\w*|kerak|керак))*"
_OF = r"(?:ning|нинг)?"
_ASK = r"(?:\s+(?:qancha|қанча|nechi|неча|qanday|қандай|nechpul|necha\s+pul))?(?:\s+(?:edi|ekan|эди|экан|turadi|туради))?"
_PATTERNS = [re.compile(p) for p in (
    rf"^(?P<p>.+?){_OF}\s+{_INFO}\s+(?:to'liq\s+|тўлиқ\s+)?{_DATA}{_GIVE}$",
    rf"^(?P<p>.+?){_OF}\s+(?:haqida|ҳақида){_GIVE}$",
    rf"^(?P<p>.+?){_OF}\s+(?:oxirgi|охирги|so'nggi|сўнгги)\s+(?:kirim\s+)?narx\w*{_ASK}{_GIVE}$",
    rf"^(?P<p>.+?){_OF}\s+(?:narxi|нархи)\s+(?:qancha|қанча|nechi|necha\s+pul|nechpul){_GIVE}$",
    r"^(?:(?:дай|покажи)\s+)?(?:информац\w*|инфо|карточк\w*)\s+(?:о|об|по)\s+(?P<p>.+)$",
    r"^(?:какая\s+)?последняя\s+цена\s+(?:на\s+|у\s+|по\s+)?(?P<p>.+)$",
)]


def asked_product(text: str) -> str:
    """«Petlya pryamoy haqida ma'lumot», «... oxirgi narxi qancha?» -> «petlya pryamoy»; boshqa gap — ''."""
    s = " ".join(str(text or "").casefold().replace("ё", "е").split())
    for ch in "‘’ʻʼ`´":
        s = s.replace(ch, "'")
    s = s.strip(" ?!.,«»\"")
    if not s or len(s.split()) > 10:
        return ""
    for rx in _PATTERNS:
        m = rx.match(s)
        if m:
            return m.group("p").strip(" ,.«»\"")
    return ""


async def build(t: Dict[str, str], p: Any, warehouse: Any, prices: bool = True) -> str:
    """Kartaning HTML matni."""
    lang = t.get("lang_code", "uz")
    lines = [f"📦 <b>{escape(localize_product_name(p.name, lang))}</b>{' ⚠️' if p.is_low else ''}", "",
             t["card_cat"].format(v=escape(cat_label(p.category, lang) if p.category else "—")),
             t["card_stock"].format(v=f"{format_qty(p.stock or 0, ' ', 2)} {localize_unit(p.unit, lang)}")]
    if prices:
        last = await warehouse.last_inflow(p.name)
        lines.append(t["card_last"].format(value=last_price_text(t, last)))
        lines.append(t["card_avg"].format(v=format_uzs(p.avg_price) if p.avg_price else "—"))
    lines.append(t["card_min"].format(v=f"{format_qty(p.min_stock or 0, ' ', 2)} {localize_unit(p.unit, lang)}"))
    return "\n".join(lines)
