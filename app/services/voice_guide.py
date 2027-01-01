"""🎤 Rolga xos ovozli buyruqlar qo'llanmasi va 🤔 «tushunmadim» yo'riqnomasi (sof mantiq, Telegram siz).

* `overview_text` — bosh oyna: faqat sarlavha va 1 qator (bo'limlar — tugmalarda);
* `category_text` — bo'lim sahifasi: ko'pi bilan PER_PAGE ta karta «Nomi / Namuna / Natija», orasi bo'sh qator;
* `hint_text` — FAQAT buyruq tushunilmaganda: foydalanuvchi nima demoqchi bo'lganini kalit so'zlardan topib,
  o'sha buyruqni qanday aytishni 2–3 qatorda, tanlangan tilida ko'rsatadi (GUIDES);
* `phrasings` — AI tizim ko'rsatmasi uchun shu rolning qoliplari (yo'riqnoma bir xil bo'lsin).

Har bir karta shu rolga ochiq AI vositasiga mos va rolning har bir vositasi kamida bitta kartada bor (test
tekshiradi — CLAUDE.md qoidasi). Ishchida ovozli buyruqlar yo'q."""
from __future__ import annotations

import re
from typing import Dict, List, NamedTuple, Optional, Sequence, Tuple

from app.core.permissions import Role
from app.services.textfix import esc


class Guide(NamedTuple):
    """«Tushunmadim» yo'riqnomasi va AI qoliplari uchun (karta bo'limlari — CARDS)."""
    core: Tuple[str, ...]                                  # mavzu topilmaganda ko'rsatiladigan misollar
    more: Tuple[str, ...] = ()


GUIDES: Dict[Role, Guide] = {
    Role.BOSS: Guide(("report", "debts", "find", "sal_get"),
                     ("advice", "debt_store", "pay", "att_rep", "sal_set", "low", "value", "in", "out", "credit",
                      "food")),
    Role.ADMIN: Guide(("in", "out", "credit", "att"),
                      ("find", "low", "debts", "debt_store", "pay", "att_all", "sal_get", "sal_set", "hol", "report",
                       "food")),
    Role.STOREKEEPER: Guide(("find", "in", "out", "att_all"), ("low", "credit", "att", "hol", "food")),
    Role.MASTER: Guide(("m_take", "find")),
}

# ---------------- kartalar: rol -> (bo'lim, amallar) ----------------
_IN = ("in", "in_credit", "in_paid", "in_new_store", "in_many", "credit", "mark_cash", "change_store")
_OUT = ("out", "out_many")
_STOCK = ("find", "info", "last_price", "prod_hist", "low", "low_pdf", "all_pdf", "cat_list", "value", "unpriced", "moves", "my_out", "new_log")
_PRODUCTS = ("new_product", "rename", "details", "price", "adjust", "del_product", "category", "category_edit",
             "directory")
_DEBT = ("debts", "debt_store", "statement", "pay", "pay_this", "close_all", "close_month", "close_except",
         "settle_all", "month_report", "store_add", "store_rename", "store_del")
_PAY = ("day_in", "day_qarz", "day_ask", "pay_naqd", "pay_karta", "pay_qarz", "pay_actor")
_REP = ("report",) + _PAY + ("compare", "advice", "audit", "audit_user", "dash")

CARDS: Dict[Role, Tuple[Tuple[str, Tuple[str, ...]], ...]] = {
    Role.ADMIN: (
        ("in", _IN), ("out", _OUT), ("stock", _STOCK), ("products", _PRODUCTS),
        ("food", ("food", "food_list", "food_change", "food_send", "other")), ("debt", _DEBT), ("rep", _REP),
        ("att", ("att_all", "att", "hol", "hol_list", "hol_del", "worker_add", "worker_del", "sal_set", "payroll")),
        ("edit", ("edit_entry", "del_entry", "debt_edit", "debt_del")),
        ("ops", ("lang", "guide", "users", "year", "sync"))),
    Role.BOSS: (
        ("rep", _REP), ("debt", _DEBT), ("stock", _STOCK),
        ("food", ("food", "food_list", "food_change", "food_send", "food_period", "other_period")),
        ("att", ("att_view", "hol_list", "payroll", "worker_add", "worker_del", "sal_set")),
        ("in", _IN), ("out", _OUT), ("edit", ("debt_edit", "debt_del")), ("ops", ("lang", "guide"))),
    Role.STOREKEEPER: (
        ("in", _IN), ("out", _OUT), ("stock", _STOCK), ("products", _PRODUCTS),
        ("food", ("food", "food_list", "food_change", "food_send", "other", "food_period", "other_period")),
        ("rep", _PAY), ("att", ("att_all", "att", "hol", "hol_list", "hol_del", "worker_add", "worker_del", "sal_set")),
        ("edit", ("edit_entry", "del_entry")), ("ops", ("lang", "guide"))),
    Role.MASTER: (
        ("out", ("m_take", "m_many")), ("stock", ("find", "low", "cat_list")), ("ops", ("lang", "guide"))),
}

PER_PAGE = 3                                   # bitta ekranda ko'pi bilan shuncha karta

# karta -> uni bajaradigan AI vositalari
CARD_TOOLS: Dict[str, Tuple[str, ...]] = {
    **{k: ("draft_inflow",) for k in ("in", "in_credit", "in_paid", "in_new_store", "in_many")},
    **{k: ("draft_outflow",) for k in ("out", "out_many", "m_take", "m_many")},
    **{k: ("payment_report",) for k in _PAY},
    **{k: ("draft_close_debt",) for k in ("close_all", "close_month", "close_except")},
    **{k: ("export_file",) for k in ("low_pdf", "all_pdf")},
    "credit": ("draft_store_purchase",), "mark_cash": ("draft_mark_cash",), "change_store": ("change_draft_store",),
    "find": ("search_products",), "info": ("product_info",), "last_price": ("product_info",),
    "prod_hist": ("payment_report",), "low": ("low_stock_products",), "cat_list": ("products_in_category",),
    "value": ("stock_value",), "unpriced": ("unpriced_inflows",), "moves": ("warehouse_movements",),
    "my_out": ("my_outflows",), "new_log": ("new_products_log",), "new_product": ("draft_new_product",),
    "rename": ("draft_rename_product",), "details": ("draft_edit_product_details",), "price": ("draft_set_price",),
    "adjust": ("draft_stock_adjustment",), "del_product": ("draft_delete_product",),
    "category": ("create_product_category",), "category_edit": ("draft_manage_category",),
    "directory": ("draft_directory",), "food": ("draft_shop_expense",), "food_list": ("food_entries",),
    "food_change": ("draft_food_entry_change",), "food_send": ("draft_send_shop_report",),
    "other": ("draft_other_expense",), "food_period": ("shop_expenses",), "other_period": ("other_expenses",),
    "report": ("period_report",), "compare": ("compare_years",), "advice": ("get_business_advice",),
    "audit": ("audit_who_entered",), "audit_user": ("audit_user_entries",), "dash": ("open_live_dashboard",),
    "debts": ("get_supplier_debts",), "debt_store": ("get_supplier_debts",), "statement": ("get_store_statement",),
    "pay": ("draft_store_payment",), "pay_this": ("draft_store_payment",), "settle_all": ("draft_settle_all_debts",),
    "month_report": ("send_month_debt_report",), "store_add": ("create_supplier_store",),
    "store_rename": ("rename_supplier_store",), "store_del": ("delete_supplier_store",),
    "edit_entry": ("find_entries", "draft_edit_entry"), "del_entry": ("find_entries", "draft_delete_entry"),
    "debt_edit": ("search_supplier_debt_entries", "edit_supplier_debt_entry"),
    "debt_del": ("search_supplier_debt_entries", "delete_supplier_debt_entry"),
    "att_all": ("draft_attendance",), "att": ("draft_worker_mark",), "att_view": ("attendance_summary",),
    "hol": ("draft_holidays",), "hol_list": ("list_holidays",), "hol_del": ("draft_holidays",),
    "worker_add": ("draft_worker",), "worker_del": ("draft_worker",),
    "sal_set": ("draft_worker_salary",), "payroll": ("payroll_summary",), "lang": ("change_language",),
    "guide": ("show_voice_guide",), "users": ("draft_manage_user",), "year": ("draft_year_rollover",),
    "sync": ("draft_debt_sync",),
}

# karta matnidagi {o'rinbosar} -> botdagi haqiqiy tugma matni kaliti
BUTTONS: Dict[str, str] = {
    "ok": "ai_btn_ok", "undo": "un_btn", "credit": "pay_btn_credit", "paid": "pay_btn_paid",
    "karta": "pay_btn_karta", "naqd": "pay_btn_naqd", "new_debtor": "pay_btn_new_debtor",
    "new_payer": "pay_btn_new_payer", "new_store": "wh_btn_new_supplier", "new_product": "pick_new",
    "save_all": "mv_save", "pdf": "pr_pdf", "filter": "pr_filter", "send_now": "ai_btn_unmute", "att_btn": "btn_attendance", "change_store": "pc_btn_store",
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
    """Shu rolning yo'riqnoma bandlari (takrorsiz)."""
    g = guide_for(role)
    return list(dict.fromkeys(g.core + g.more)) if g is not None else []


def _item(t: Dict[str, str], key: str) -> Tuple[str, str, List[str]]:
    """(belgi + nom, qolip, misollar). Matn: «nom|qolip|misol|misol» (qolip bo'sh bo'lishi mumkin)."""
    label, pattern, *examples = t["vg_" + key].split("|")
    return label, pattern, examples


def _fill(t: Dict[str, str], text: str) -> str:
    return text.format(**{name: t[key] for name, key in BUTTONS.items()})


def categories(role: Optional[Role]) -> List[str]:
    return [c for c, _items in CARDS.get(role, ())]


def card_items(role: Optional[Role]) -> List[str]:
    """Shu rol ko'radigan barcha kartalar."""
    return [i for _c, items in CARDS.get(role, ()) for i in items]


def overview_text(t: Dict[str, str], role: Optional[Role], ai_on: bool = True) -> str:
    """Bosh oyna: ro'yxat yo'q — sarlavha va bitta qisqa qator."""
    if role not in CARDS:
        return ""
    lines = [t["vg_title"], "", t["vg_hint"]]
    if not ai_on:
        lines += ["", t["vh_off"]]
    return "\n".join(lines)


def notes(role: Optional[Role]) -> List[str]:
    """«💡 Eslatmalar» — rolga tegishli qisqa qoidalar (buyruq emas)."""
    if role not in CARDS:
        return []
    out = ["speak", "confirm", "undo", "menu"]
    if role in (Role.ADMIN, Role.STOREKEEPER):
        out += ["boss", "mute", "many"]
    if role == Role.MASTER:
        out += ["price"]
    else:
        out += ["money", "date", "stock"]
    if role in (Role.ADMIN, Role.BOSS):
        out += ["this"]
    if role in (Role.ADMIN, Role.STOREKEEPER):
        out += ["att"]
    if role != Role.MASTER:
        out += ["sheets"]
    return out


def _entries(role: Optional[Role], cat: str) -> Sequence[str]:
    return notes(role) if cat == "info" else dict(CARDS.get(role, ())).get(cat, ())


def pages(role: Optional[Role], cat: str) -> int:
    return -(-len(_entries(role, cat)) // PER_PAGE)


def card_text(t: Dict[str, str], item: str, number: int) -> str:
    name, sample, result = _fill(t, t["vc_" + item]).split("§")
    return (f"<b>{number}. {name}</b>\n<i>{t['vg_sample']}:</i> {sample}\n"
            f"<i>{t['vg_then']}:</i> {result}")


def category_text(t: Dict[str, str], role: Optional[Role], cat: str, page: int = 0) -> str:
    """Bo'limning bitta sahifasi. Rolda bunday bo'lim yo'q bo'lsa — bo'sh matn."""
    entries = _entries(role, cat)
    if not entries:
        return ""
    page = min(max(page, 0), pages(role, cat) - 1)
    first = page * PER_PAGE
    chunk = entries[first:first + PER_PAGE]
    if cat == "info":
        blocks = [_fill(t, t["vg_n_" + n]) for n in chunk]
    else:
        blocks = [card_text(t, i, first + k) for k, i in enumerate(chunk, 1)]
    return "\n\n".join([f"<b>{t['vg_cat_' + cat]}</b>"] + blocks)


# «Nima deya olaman?» / «Ovozli buyruqlar» — qo'llanma ochiladi (butun gap shu bo'lsa)
_GUIDE_ASK = re.compile(
    r"(?:(?:men|мен)\s+)?(?:nima(?:lar)?|нима(?:лар)?)\s+"
    r"(?:deya|deyishim|deb|ayta|aytishim|qila|qilishim|дея|дейишим|деб|айта|айтишим|қила|қилишим)\s*"
    r"(?:olaman|mumkin|kerak|оламан|мумкин|керак)"
    r"|ovozli\s+(?:buyruq|komanda)(?:lar)?(?:i)?|овозли\s+(?:буйруқ|команда)(?:лар)?(?:и)?"
    r"|голосовые\s+команды|что\s+(?:я\s+)?(?:могу|можно)\s+(?:сказать|говорить|сделать)", re.IGNORECASE)


def is_guide_request(text: str) -> bool:
    s = " ".join(re.sub(r"[^\w\s]+", " ", str(text or "")).split())
    return bool(s) and _GUIDE_ASK.fullmatch(s) is not None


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
           "food": "food", "in": "wh", "out": "wh", "find": "wh", "low": "wh", "value": "wh", "m_take": "wh"}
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
