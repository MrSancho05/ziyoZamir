"""🎤 Rolga xos ovozli buyruqlar qo'llanmasi va 🤔 «tushunmadim» yo'riqnomasi (sof mantiq, Telegram siz).

* `core_text` — ixcham bosh karta: 1 qator kirish + shu rolning 3–4 ta asosiy misoli;
* `category_text` — tugma bilan ochiladigan bo'lim (📦 Ombor, 💰 Qarzlar ...): qolip + misollar;
* `hint_text` — FAQAT buyruq tushunilmaganda: foydalanuvchi nima demoqchi bo'lganini kalit so'zlardan topib,
  o'sha buyruqni qanday aytishni 2–3 qatorda, tanlangan tilida ko'rsatadi;
* `phrasings` — AI tizim ko'rsatmasi uchun shu rolning qoliplari (yo'riqnoma bir xil bo'lsin).

Har bir band shu rolga ochiq AI vositasiga mos (test tekshiradi). Ishchida ovozli buyruqlar yo'q."""
from __future__ import annotations

import re
from typing import Dict, List, NamedTuple, Optional, Sequence, Tuple

from app.core.permissions import Role
from app.services.textfix import esc


class Guide(NamedTuple):
    core: Tuple[str, ...]                                  # bosh kartadagi 3–4 misol
    cats: Tuple[Tuple[str, Tuple[str, ...]], ...] = ()     # (bo'lim, bandlar)


GUIDES: Dict[Role, Guide] = {
    Role.BOSS: Guide(("report", "debts", "find", "sal_get"), (
        ("rep", ("report", "advice")),
        ("debt", ("debts", "debt_store", "pay")),
        ("wk", ("sal_get", "att_rep", "sal_set")),
        ("wh", ("find", "low", "value")),
        ("ops", ("in", "out", "credit", "food")))),
    Role.ADMIN: Guide(("in", "out", "credit", "att"), (
        ("wh", ("in", "out", "find", "low")),
        ("debt", ("credit", "debts", "debt_store", "pay")),
        ("wk", ("att", "att_all", "sal_get", "sal_set", "hol")),
        ("rep", ("report",)))),
    Role.STOREKEEPER: Guide(("find", "in", "out", "att_all"), (
        ("wh", ("find", "low", "in", "out")),
        ("debt", ("credit",)),
        ("wk", ("att", "att_all", "hol")))),
    Role.MASTER: Guide(("m_take", "find", "m_mine")),
}

# «Nima demoqchi edi?» — tartib muhim (birinchi mos kelgani). Bandlardan rolga ochiq birinchisi tanlanadi.
_TOPICS: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    (r"oylik|oylig|maosh|ish\s*haq|ойлик|ойлиг|маош|иш\s*ҳақ|оклад|зарплат", ("sal_get",)),
    (r"\bdam\b|dam\s*(?:ol|kun)|bayram|ishlamaymiz|\bдам\b|байрам|ишламаймиз|выходн|праздник", ("hol",)),
    (r"olganlarim|олганларим|мои\s+взят|я\s+взял", ("m_mine",)),
    (r"hamma\s+kel|ҳамма\s+кел|хамма\s+кел|все\s+приш", ("att_all", "att_rep")),
    (r"kelmadi|kelmagan|davomat|yo'?qlama|келмади|келмаган|давомат|йўқлама|не\s+приш|посещаем", ("att", "att_rep")),
    (r"oziq|ovqat|bozorlik|tushlik|озиқ|овқат|бозорлик|тушлик|питани|продукты", ("food",)),
    (r"to'?la(?:n|d|sh|y)|yopil|yopish|тўла|ёпил|ёпиш|оплат|погас|закры", ("pay", "debts", "credit")),
    (r"qarz|nasiya|қарз|насия|долг", ("debts", "credit")),
    (r"ketdi|ketgan|chiqim|berdim|berildi|oldim|ishlatdi|кетди|кетган|чиқим|бердим|берилди|олдим|ишлатди|"
     r"расход|уш[её]л|ушл[оаи]|выда[йтл]|взял", ("m_take", "out")),
    (r"keldi|kelgan|kirim|keltir|келди|келган|кирим|келтир|приход|приш[её]л|пришл[оаи]|привез", ("in",)),
    (r"tanqis|kam\s+qol|танқис|кам\s+қол|дефицит|заканчива", ("low", "find")),
    (r"qoldi|nechta|bormi|bor\s+mi|қолди|нечта|борми|остат|остал|сколько", ("find",)),
    (r"hisobot|foyda|xarajat|statistika|ҳисобот|хисобот|фойда|харажат|статистика|отч[её]т|прибыл", ("report",)),
)
_COMPILED = tuple((re.compile(rx, re.IGNORECASE), ids) for rx, ids in _TOPICS)
_SAL_SET = re.compile(r"\d")


def guide_for(role: Optional[Role]) -> Optional[Guide]:
    return GUIDES.get(role) if role is not None else None


def role_items(role: Optional[Role]) -> List[str]:
    """Shu rolning barcha bandlari (takrorsiz)."""
    g = guide_for(role)
    if g is None:
        return []
    return list(dict.fromkeys(g.core + tuple(i for _c, items in g.cats for i in items)))


def _item(t: Dict[str, str], key: str) -> Tuple[str, str, List[str]]:
    """(belgi + nom, qolip, misollar). Matn: «nom|qolip|misol|misol» (qolip bo'sh bo'lishi mumkin)."""
    label, pattern, *examples = t["vg_" + key].split("|")
    return label, pattern, examples


def core_text(t: Dict[str, str], role: Optional[Role], ai_on: bool = True) -> str:
    g = guide_for(role)
    if g is None:
        return ""
    lines = [t["vg_title"], ""]
    for key in g.core:
        label, _pattern, examples = _item(t, key)
        lines.append(f"{label}: <i>{esc(examples[0])}</i>")
    if not ai_on:
        lines += ["", t["vh_off"]]
    return "\n".join(lines)


def categories(role: Optional[Role]) -> List[str]:
    g = guide_for(role)
    return [c for c, _items in g.cats] if g is not None else []


def category_text(t: Dict[str, str], role: Optional[Role], cat: str) -> str:
    """Bitta bo'lim: har band — nomi, qolipi va misoli. Rolda bunday bo'lim yo'q bo'lsa — bo'sh matn."""
    g = guide_for(role)
    items = dict(g.cats).get(cat) if g is not None else None
    if not items:
        return ""
    blocks = [f"<b>{t['vg_cat_' + cat]}</b>"]
    for key in items:
        label, pattern, examples = _item(t, key)
        head = f"{label} — <code>{esc(pattern)}</code>" if pattern else label
        blocks.append(head + "".join(f"\n   <i>{esc(x)}</i>" for x in examples))
    tip = {"wh": "in", "debt": "credit"}.get(cat)
    if tip in items:
        blocks.append(t["vg_tip_" + cat])
    return "\n\n".join(blocks)


def detect_topic(text: str) -> Tuple[str, ...]:
    """Matndagi kalit so'zlar bo'yicha niyat -> nomzod bandlar. Topilmasa — bo'sh."""
    s = str(text or "").translate(str.maketrans({"‘": "'", "’": "'", "`": "'", "ʻ": "'", "ʼ": "'"}))
    for rx, ids in _COMPILED:
        if rx.search(s):
            return ("sal_set",) + ids if ids == ("sal_get",) and _SAL_SET.search(s) else ids
    return ()


def hint_text(t: Dict[str, str], role: Optional[Role], text: str = "", ai_on: bool = True) -> str:
    """🤔 2–3 qatorli yo'riqnoma: aynan foydalanuvchi aytmoqchi bo'lgan buyruq qolipi + 1–2 misol."""
    mine = role_items(role)
    if not mine:
        return ""
    wanted = detect_topic(text)
    key = next((i for i in wanted if i in mine), None)
    if key is not None:
        label, pattern, examples = _item(t, key)
        shown = " · ".join(f"<i>{esc(x)}</i>" for x in examples[:2])
        lines = [t["hint_topic"].format(label=f"<b>{label}</b>")]
        if pattern:
            lines.append(f"<code>{esc(pattern)}</code>")
        lines.append(shown)
    else:
        core = guide_for(role).core
        shown = " · ".join(f"<i>{esc(_item(t, i)[2][0])}</i>" for i in core[:2])
        lines = [t["hint_role" if wanted else "hint_none"], shown]
    if not ai_on:
        lines.append(t["vh_off"])
    return "\n".join(lines)


def phrasings(t: Dict[str, str], role: Optional[Role]) -> str:
    """AI uchun: «📥 Kirim: [mahsulot] [soni] [narx] keldi (Petlya 10 ta 5000 keldi)»; ..."""
    out = []
    for key in role_items(role):
        label, pattern, examples = _item(t, key)
        out.append(f"{label}: {pattern + ' — ' if pattern else ''}«{examples[0]}»")
    return "; ".join(out)


# ---------------- til nazorati ----------------
_LAT, _CYR = re.compile(r"[A-Za-z]"), re.compile(r"[А-Яа-яЁёЎўҚқҒғҲҳ]")


def wrong_script(text: str, lang: str) -> bool:
    """Javob tanlangan til yozuvida emas (uz — lotin; cyrl / ru — kirill). Teg va kodlar hisobga olinmaydi."""
    s = re.sub(r"<[^>]+>", " ", str(text or ""))
    lat, cyr = len(_LAT.findall(s)), len(_CYR.findall(s))
    if lat + cyr < 8:
        return False
    share = cyr / (lat + cyr)
    return share > 0.6 if lang == "uz" else share < 0.4


def needs_structured(answer: str, lang: str, topic: Sequence[str]) -> bool:
    """AI yo'riqnomasi bo'sh, boshqa tilda yoki (aniq buyruqqa) juda uzun — tayyor qisqa yo'riqnoma ishlatiladi."""
    a = str(answer or "").strip()
    return not a or a == "…" or wrong_script(a, lang) or (bool(topic) and len(a) > 600)
