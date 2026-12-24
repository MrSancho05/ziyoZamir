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
_STORES = r"do'?kon|mobaks|mobax|alkan|дўкон|магазин|мобах|мобакс|алкан|фурнимакс|корасарой|фарход|рустам\s+д"
_TOPICS: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    # aniq maosh so'zlari -> hisobot so'zlari («oylik hisobot» — hisobot) -> qolganlari
    (r"oylig|maosh|avans|ish\s*haq|ойлиг|маош|аванс|иш\s*ҳақ|оклад|зарплат", ("sal_get",)),
    (r"hisob[ao]t|[hx]isobot|otch[yo]?[oe]?t|svodka|ҳисобот|хисобот|отч[её]т|сводк|foyda|фойда|прибыл|statistika|статистик",
     ("report", "att_rep")),
    (r"oylik|ойлик|\bavto\b|\bавто\b", ("sal_get",)),
    (r"\bdam\b|dam\s*(?:ol|kun)|bayram|ishlamaymiz|\bдам\b|байрам|ишламаймиз|выходн|праздник", ("hol",)),
    (r"olganlarim|олганларим|мои\s+взят|я\s+взял", ("m_mine",)),
    (r"hamma\s+kel|ҳамма\s+кел|хамма\s+кел|все\s+приш", ("att_all", "att_rep")),
    (r"necha\s+kun|неча\s+кун|сколько\s+дней|kelmadi|kelmagan|davomat|yo'?qlama|келмади|келмаган|давомат|йўқлама|не\s+приш|посещаем", ("att", "att_rep")),
    (r"oziq|ovqat|bozorlik|tushlik|obed|xarajat|харажат|озиқ|овқат|бозорлик|тушлик|обед|питани|продукты|расходы",
     ("food",)),
    (r"to'?la(?:n|d|sh|y)|yopil|yopish|тўла|ёпил|ёпиш|оплат|погас|закры", ("pay", "debts", "credit")),
    (r"qarz|nasiya|dolg|қарз|насия|долг", ("debts", "credit")),
    (r"(?=.*(?:kel|кел|приш)).*(?:" + _STORES + ")", ("credit",)),
    (_STORES, ("debt_store", "debts", "credit")),
    (r"ketdi|ketgan|chiqim|berdim|berildi|oldim|ishlatdi|кетди|кетган|чиқим|бердим|берилди|олдим|ишлатди|"
     r"расход|уш[её]л|ушл[оаи]|выда[йтл]|взял", ("m_take", "out")),
    (r"keldi|kelgan|kirim|keltir|келди|келган|кирим|келтир|приход|приш[её]л|пришл[оаи]|привез", ("in",)),
    (r"tanqis|kam\s+qol|танқис|кам\s+қол|дефицит|заканчива", ("low", "find")),
    (r"qoldi|qoldig|nechta|bormi|bor\s+mi|ombor|sklad|petlya|shurup|samorez|mdf|kromka|қолди|қолдиғ|нечта|борми|омбор|"
     r"склад|остат|остал|сколько|петл|шуруп|саморез|мдф|кромк", ("find", "in", "out")),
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
        lines = [t["hint_role_only"]] if wanted else [t["hint_none"], shown]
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


# ---------------- ⛔ «faqat Ziyo Zamir» — FAQAT aniq mavzudan tashqari savolga ----------------
_OFF = re.compile(
    r"ob[\s-]?havo|об[\s-]?ҳаво|об[\s-]?хаво|погод|weather|hazil|latifa|anekdot|ҳазил|латифа|анекдот|шутк|joke|"
    r"retsept|рецепт|recipe|\bkino|\bfilm|кино|фильм|movie|siyosat|saylov|сиёсат|сайлов|политик|выборы|"
    r"python|javascript|kod\s+yoz|код\s+ёз|напиши\s+код|futbol|футбол|poytaxt|пойтахт|столиц|"
    r"she'r|шеър|стих|qo'shiq|қўшиқ|песн|tarjima|таржима|переведи", re.IGNORECASE)
_REFUSAL = re.compile(r"faqat\s+ziyo|фақат\s+(?:ziyo|зиё)|ziyo\s+zamir\s+masala|только\s+на\s+рабочие|"
                      r"ziyo\s+zamir.{0,90}savollar", re.IGNORECASE | re.DOTALL)
_APOS = str.maketrans({"‘": "'", "’": "'", "`": "'", "ʻ": "'", "ʼ": "'"})


def is_off_topic(text: str) -> bool:
    """Qat'iy: aniq begona mavzu va hech qanday ish kalit so'zi yo'q. Ovoz (matn yo'q) — hech qachon."""
    s = str(text or "").translate(_APOS)
    return bool(_OFF.search(s)) and not detect_topic(s)


def is_refusal(answer: str) -> bool:
    return bool(_REFUSAL.search(str(answer or "").translate(_APOS)))


_DOMAIN = {"report": "rep", "advice": "rep", "sal_get": "sal", "sal_set": "sal", "att": "att", "att_all": "att",
           "att_rep": "att", "hol": "att", "debts": "debt", "debt_store": "debt", "pay": "debt", "credit": "debt",
           "food": "food", "in": "wh", "out": "wh", "find": "wh", "low": "wh", "value": "wh", "m_take": "wh",
           "m_mine": "wh"}
_EXAMPLE = re.compile(r"«([^»]+)»|\"([^\"]+)\"|<i>([^<]+)</i>|<code>([^<]+)</code>")


def _domains(text: str) -> set:
    return {_DOMAIN[i] for i in detect_topic(text) if i in _DOMAIN}


def off_domain_examples(answer: str, topic: Sequence[str]) -> bool:
    """AI javobidagi misollar foydalanuvchi mavzusiga aloqasiz bo'limdan."""
    want = {_DOMAIN[i] for i in topic if i in _DOMAIN}
    if "debt" in want:
        want.add("wh")                                     # qarzga xarid misolida «keldi» bo'ladi
    if not want:
        return False
    for groups in _EXAMPLE.findall(str(answer or "")):
        found = _domains(next(g for g in groups if g))
        if found and not found & want:
            return True
    return False
