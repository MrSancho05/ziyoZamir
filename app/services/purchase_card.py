"""🏪 Kirim / qarzga xarid kartasi: 5 qatorli ixcham ko'rinish va joyida o'zgartirish (do'kon, 💵 naqd).

Karta har doim payload dan qayta chiziladi — do'kon yoki to'lov turi almashsa ham mahsulot, miqdor, summa va sana
o'zgarmaydi. Turlari: `inflow` (Приход, do'kon qarz daftarida bo'lsa + Долг) va `debt_purchase` (Долг, tovar
katalogda bo'lsa + Приход). Tabiiy javoblar («yo'q, bu do'kon emas, Mobaks», «Mobaksga o'zgartir», «naqdga
olingan») `parse_switch` / `wants_cash` bilan tushuniladi."""
from __future__ import annotations

import re
from datetime import date
from typing import Any, Dict, List, Optional, Tuple

from app.keyboards import pay
from app.services.i18n_names import pn, pu
from app.services.textfix import esc
from app.utils.formatting import format_qty, format_uzs

KINDS = ("inflow", "debt_purchase")


def is_purchase(draft: Any) -> bool:
    return draft is not None and draft.kind in KINDS


def store_of(p: Dict[str, Any]) -> str:
    return str(p.get("supplier") or p.get("store") or "")


def needs_store(draft: Any) -> bool:
    return is_purchase(draft) and not store_of(draft.payload)


def goes_to_debt(draft: Any) -> bool:
    """Tasdiqlansa «Долги магазинам» ga ham yoziladimi."""
    p = draft.payload
    if p.get("cash"):
        return False
    return draft.kind == "debt_purchase" or bool(p.get("credit") and p.get("price"))


def can_be_cash(draft: Any) -> bool:
    """«💵 Naqd» tugmasi: qarzga ketadigan va «Приход» ga ham tushadigan xarid (yoki allaqachon naqd deb belgilangan)."""
    p = draft.payload
    if p.get("cash"):
        return True
    return bool(p.get("credit") and p.get("price")) if draft.kind == "inflow" else bool(p.get("credit_items"))


def needs_pay(draft: Any) -> bool:
    """💳 Qarzga / ✅ To'langan so'raladigan karta (🥗 oziq-ovqat hisobidan tashqari har bir kirim / xarid)."""
    from app.services.resolve import is_food
    return is_purchase(draft) and not is_food(store_of(draft.payload))


def has_goods(draft: Any) -> bool:
    """«Приход» ga yoziladigan tovar bormi — yo'q bo'lsa (sof qarz) «To'langan» ma'nosiz."""
    p = draft.payload
    if draft.kind == "inflow":
        return True
    if p.get("no_inflow"):
        return False
    return bool(p.get("new_item") or p.get("credit_items") or any(not r.get("skip") for r in p.get("lines") or []))


def pending(draft: Any) -> Optional[Tuple[int, Dict[str, Any]]]:
    """Hali tanlanmagan tovar qatori («Shuni nazarda tutdingizmi?»)."""
    for i, r in enumerate(draft.payload.get("lines") or []):
        if not r.get("name") and not r.get("skip"):
            return i, r
    return None


def pick_text(t: Dict[str, str], row: Dict[str, Any]) -> str:
    qty = f"{format_qty(row['qty'], ' ')} {row.get('unit') or ''}".strip()
    return t["pick_close" if row.get("cands") else "pick_none"].format(query=esc(row["q"]), qty=esc(qty))


def refresh_items(t: Dict[str, str], draft: Any) -> None:
    """Qarzga xarid: tasdiqlangan qatorlardan karta matni, «Приход» ro'yxati va (bitta bo'lsa) naqd nusxasi."""
    p = draft.payload
    if draft.kind != "debt_purchase" or "lines" not in p:
        return
    rows = [r for r in p["lines"] if not r.get("skip")]
    done = [r for r in rows if r.get("name")]
    parts = [f"{pn(t, r['name'])} — {format_qty(r['base'], ' ')} {pu(t, r['punit'])}" if r.get("name")
             else f"❓ {esc(r['q'])} — {format_qty(r['qty'], ' ')} {esc(r.get('unit') or '')}".strip() for r in rows]
    for key in ("credit_items", "single", "items_text"):
        p.pop(key, None)
    if parts:
        p["items_text"] = ", ".join(parts)
    if done:
        p["credit_items"] = [r["name"] for r in done]
    if len(p["lines"]) == 1 and done and not done[0].get("new"):
        r = done[0]
        price = float(p["amount"]) / float(r["base"])
        p["single"] = {"name": r["name"], "unit": r["punit"], "qty": r["base"],
                       "price": int(price) if price.is_integer() else round(price, 2)}


def clean_description(p: Dict[str, Any]) -> str:
    """Qarz daftari va «Последнее описание»: «kromka 1*19 — 2 ta» (katalog nomi bilan). Noaniq qator bo'lsa —
    aytilgan matn o'zgarmaydi."""
    rows = p.get("lines") or []
    if not rows or any(r.get("skip") or not r.get("name") for r in rows):
        return p["description"]
    return ", ".join(f"{r['name']} — {format_qty(r['base'])} "
                     f"{(r.get('unit') if r['base'] == r['qty'] else '') or r['punit']}" for r in rows)


def choose(t: Dict[str, str], draft: Any, i: int, product: Any = None, new: Optional[Dict[str, str]] = None,
           skip: bool = False) -> None:
    """Tanlov qatorga qo'yiladi: katalog mahsuloti, ➕ yangi mahsulot yoki faqat qarz (omborsiz)."""
    from app.services.credit_inflow import base_qty
    p = draft.payload
    row = p["lines"][i]
    if skip:
        row["skip"] = True
    elif new is not None:
        row.update(name=new["name"], punit=new["unit"], base=row["qty"], new=True)
    else:
        row.update(name=product.name, punit=product.unit, base=base_qty(row["qty"], row.get("unit") or "", product))
    if draft.kind == "inflow":                          # bitta tovarli kirim kartasi
        if row.get("name"):
            p.update(name=row["name"], unit=row["punit"], qty=row["base"],
                     pack=getattr(product, "pack", 1.0) or 1.0)
        p.pop("new_product", None)
        if new is not None:
            p["new_product"] = True
        return
    refresh_items(t, draft)


def apply_credit(draft: Any, party: str) -> None:
    """💳 Qarzga: kimning nomiga."""
    if draft.payload.get("cash"):
        toggle_cash(draft, False)
    p = draft.payload
    p.pop("cash", None)
    for key in ("method", "payer"):
        p.pop(key, None)
    p.update(pay_done="credit", party=party)
    if draft.kind == "inflow":
        p["credit"] = True


def apply_paid(draft: Any, method: str, payer: str) -> None:
    """✅ To'langan: faqat «Приход» (qarz daftari va balans o'zgarmaydi)."""
    toggle_cash(draft, True)
    draft.payload.pop("party", None)
    draft.payload.update(cash=True, pay_done="paid", method=method, payer=payer)


def amount_of(p: Dict[str, Any]) -> float:
    if p.get("amount") is not None:
        return float(p["amount"])
    return round(float(p.get("price") or 0) * float(p.get("qty") or 0), 2)


def title(t: Dict[str, str], draft: Any) -> str:
    p = draft.payload
    if p.get("cash"):
        return t["pc_t_cash"]
    if needs_pay(draft) and not p.get("pay_done"):      # tanlanmaguncha «+ Долг» deyilmaydi
        return t["pc_t_in"] if has_goods(draft) else t["pc_t_debt"]
    if draft.kind == "debt_purchase":
        return t["pc_t_both"] if (p.get("credit_items") or p.get("new_item")) and not p.get("no_inflow") else t["pc_t_debt"]
    return t["pc_t_both"] if goes_to_debt(draft) else t["pc_t_in"]


def product_line(t: Dict[str, str], draft: Any) -> str:
    p = draft.payload
    if draft.kind == "inflow":
        boxes = f" ({format_qty(p['boxes'], ' ')} {t['wh_unit_box']} × {format_qty(p.get('pack') or 1, ' ')})" \
            if p.get("boxes") else ""
        return f"{pn(t, p['name'])} — {format_qty(p['qty'], ' ')} {pu(t, p['unit'])}{boxes}"
    return esc(p.get("items_text") or p.get("description") or "—")


def money_line(t: Dict[str, str], draft: Any) -> str:
    p = draft.payload
    total = amount_of(p)
    if draft.kind == "debt_purchase":
        return t["pc_sum"].format(sum=format_uzs(total))
    if not p.get("price"):
        return t["pc_no_price_debt" if p.get("credit") and not p.get("cash") else "pc_no_price"]
    mark = " 🔁" if p.get("last_price") else ""
    return t["pc_sum_unit"].format(sum=format_uzs(total), price=format_uzs(p["price"])) + mark


def day_text(p: Dict[str, Any]) -> str:
    try:
        return date.fromisoformat(str(p.get("iso"))[:10]).strftime("%d.%m.%Y")
    except ValueError:
        from app.utils.dates import ddmmyyyy, today_tashkent
        return ddmmyyyy(today_tashkent())


def render(t: Dict[str, str], draft: Any) -> str:
    """5 qator: tur + to'lov, do'kon, mahsulot — miqdor, summa, sana (+ faqat takror bo'lsa ogohlantirish)."""
    p = draft.payload
    if needs_store(draft):
        return f"{t['pc_ask_store']}\n📦 {product_line(t, draft)}"
    lines = [title(t, draft), f"🏪 {esc(store_of(p))}", f"📦 {product_line(t, draft)}", money_line(t, draft),
             t["pc_day"].format(date=day_text(p))]
    if p.get("new_store"):
        lines[1] += " " + t["pc_new_store"]
    if p.get("dup_id") and goes_to_debt(draft):
        lines.append(t["pc_dup"].format(id=p["dup_id"]))
    name = p["name"] if p.get("new_product") else (p.get("new_item") or {}).get("name")
    if name:
        lines.insert(0, t["np_ask"].format(name=esc(name)))
    if p.get("pay_done") == "credit" and p.get("party"):
        lines.append(pay.credit_line(t, p["party"]))
    elif p.get("pay_done") == "paid":
        lines.append(pay.paid_line(t, p.get("method") or "naqd", p.get("payer") or ""))
    text = "\n".join(lines)
    if p.get("future_iso"):
        from app.utils.dates import future_date_text, today_tashkent
        text = future_date_text(date.fromisoformat(p["future_iso"][:10]), today_tashkent(), t) + "\n\n" + text
    return text


def toggle_cash(draft: Any, cash: Optional[bool] = None) -> bool:
    """💵 / 💳 almashadi. Bitta tovarli qarzga xarid naqd bo'lsa — oddiy kirim qoralamasiga aylanadi (va qaytadi)."""
    p = draft.payload
    cash = (not p.get("cash")) if cash is None else bool(cash)
    if cash == bool(p.get("cash")):
        return cash
    if not cash and p.get("_buy"):
        keep = {k: p[k] for k in ("notify_boss", "deferred") if k in p}
        store = store_of(p)
        draft.kind, draft.payload = "debt_purchase", dict(p["_buy"], store=store, **keep)
        return False
    single = p.get("single")
    if cash and draft.kind == "debt_purchase" and single:
        draft.kind = "inflow"
        draft.payload = dict({k: p[k] for k in ("iso", "future_iso", "notify_boss", "deferred", "dup_id") if k in p},
                             **single, supplier=p["store"], cash=True, credit=True,
                             _buy={k: v for k, v in p.items() if k not in ("notify_boss", "deferred")})
        return True
    p["cash"] = cash
    return cash


# ---------------- erkin matn ----------------
_APOS = str.maketrans({"‘": "'", "’": "'", "`": "'", "ʻ": "'", "ʼ": "'"})
_CASH = re.compile(
    r"\bnaqd\w*|\bнақд\w*|\bнакд\w*|\bналичн\w*|\bналом\b|\bналик\w*|\bза\s+нал\b|"
    r"\b(?:qarz\w*|nasiya\w*|қарз\w*|насия\w*)\s+(?:emas|эмас)|\bне\s+(?:в\s+)?долг\b|"
    r"\bto'lan(?:gan|ib|di)\b|\bto'lab\s+(?:olingan|olindi|qo'yil\w+|yubor\w+)|\bpuli\s+(?:to'lan\w+|berilgan)|"
    r"\bтўлан(?:ган|иб|ди)\b|\bтўлаб\s+\w+|\bпули\s+(?:тўлан\w+|берилган)|\bоплачен\w*|\bуже\s+оплат\w+", re.I)
_CREDIT = re.compile(r"\bnaqd\w*\s+emas|\bнақд\w*\s+эмас|\bне\s+наличн\w*", re.I)
_FILLER = r"(?:iltimos|anaqa|haligi|bu|shu|unda|endi|илтимос|анақа|ҳалиги|бу|шу|пожалуйста|это|этот)"


def _norm(text: Any) -> str:
    s = re.sub(r"[!?.…«»\"“”]+", " ", str(text or "").translate(_APOS)).lower()
    return " ".join(s.split()).strip(" ,-—")


def wants_cash(text: Any) -> bool:
    """«naqdga olingan», «to'langan», «qarzga emas», «оплачено», «не в долг» -> 💵 faqat Приход."""
    s = _norm(text)
    return bool(_CASH.search(s)) and not _CREDIT.search(s)


def said_cash(text: Any) -> bool:
    """Butun xabar bo'yicha naqd belgisi. «to'landi» (qarz to'lovi) va «qarzga ... naqdga» aralash xabar — hisobga olinmaydi."""
    s = re.sub(r"\b(?:to'landi|тўланди)\b", " ", _norm(text))
    if not wants_cash(s):
        return False
    return not re.search(r"\b(?:qarzga|nasiyaga|қарзга|насияга|в\s+долг)\b", _CASH.sub(" ", s))


def strip_cash(text: Any) -> str:
    """«petlya 10 ta naqdga keldi» -> «petlya 10 ta keldi» (to'lov fe'llari — «to'landi» — tegilmaydi)."""
    s = " ".join(str(text or "").translate(_APOS).split())
    out = " ".join(_CASH.sub(lambda m: m.group() if re.match(r"to'landi|тўланди|оплачен", m.group(), re.I) else " ",
                             s).split()).strip(" ,")
    return out or s


def wants_credit(text: Any) -> bool:
    return bool(_CREDIT.search(_norm(text)))


def is_cash_reply(text: Any) -> bool:
    """Ochiq kartaga qisqa javob: «naqdga olingan», «bu qarz emas», «to'langan edi» (tovar / son / savol yo'q)."""
    s = _norm(text)
    if not s or re.search(r"\d", s) or "?" in str(text) or not (wants_cash(s) or wants_credit(s)):
        return False
    rest = _CREDIT.sub(" ", _CASH.sub(" ", s))
    rest = re.sub(rf"\b(?:{_FILLER}|yo'q|ha|edi|ekan|qil\w*|deb|yoz\w*|belgila\w*|olingan|olindi|oldik|bo'lsin|bo'lgan|"
                  r"emas|qarz\w*|йўқ|ҳа|эди|экан|қил\w*|деб|ёз\w*|олинган|олинди|олдик|бўлсин|нет|да|было|куплено|"
                  r"взяли|отметь|как|за|в|долг)\b", " ", rest)
    return not rest.replace(",", " ").split()


_X = r"(?P<x>[^\d,:]{2,40}?)"
_SHOP = r"(?:do'kon|дўкон|докон|dokon|magazin|магазин)"
_NO = r"(?:yo'q|йўқ|нет|no)"
_CHANGE = r"(?:o'zgartir\w*|almashtir\w*|to'g'rila\w*|ўзгартир\w*|алмаштир\w*|тўғрила\w*)"
_END = r"(?:\s+(?:bo'lsin|bo'lishi\s+kerak|qil\w*|deb\s+yoz\w*|edi|бўлсин|қил\w*|деб\s+ёз\w*|эди))?"
_SWITCH: Tuple[Tuple["re.Pattern[str]", bool], ...] = tuple((re.compile(p, re.I), strict) for p, strict in (
    # (andoza, do'kon so'zi aniq aytilganmi — unda yangi nom ham qabul qilinadi)
    (rf"^(?:{_NO}[, ]+)?(?:{_FILLER}\s+)*{_SHOP}\w*\s+(?:emas|noto'g'ri|xato|эмас|нотўғри|хато)[, ]+{_X}{_END}$", True),
    (rf"^(?:{_NO}[, ]+)?(?:это\s+)?не\s+(?:тот|этот)\s+магазин[, ]+(?:а\s+)?{_X}$", True),
    (rf"^(?:{_NO}[, ]+)?(?:{_FILLER}\s+)*{_SHOP}(?:i|ni|ini|и|ни|ини)?[: ]+{_X}(?:ga|ka|qa|га|ка|қа)\s+{_CHANGE}{_END}$", True),
    (rf"^(?:{_NO}[, ]+)?(?:{_FILLER}\s+)*{_X}(?:ga|ka|qa|га|ка|қа)\s+{_CHANGE}{_END}$", False),
    (rf"^(?:{_NO}[, ]+)?(?:измени|поменяй|смени|замени|исправь)\w*\s+(?:магазин\s+)?на\s+{_X}$", False),
    (rf"^(?:{_NO}[, ]+)?(?:{_FILLER}\s+)*{_SHOP}(?:i|и)?[: ]+{_X}{_END}$", True),
    (rf"^(?:{_NO}[, ]+)?[^\d,]{{2,40}}?\s+(?:emas|эмас)[, ]+{_X}{_END}$", False),
    (rf"^(?:{_NO}[, ]+)?не\s+[^\d,]{{2,40}}?[, ]+а\s+{_X}$", False),
    (rf"^{_NO}[, ]+{_X}{_END}$", False),
))
_TAIL = re.compile(r"\s+(?:do'koni\w*|do'kon\w*|дўкон\w*|магазин\w*)$", re.I)


_NOT_STORE = re.compile(r"\b(?:qarz|hisobot|ro'yxat|o'chir|qo'sh|kirim|chiqim|қарз|ҳисобот|рўйхат|ўчир|қўш|долг|отч[её]т|"
                        r"список|удал|добав)", re.I)


def parse_switch(text: Any) -> Optional[Tuple[str, bool]]:
    """Kartadagi do'konni almashtirish: (yangi nom, do'kon deb aniq aytilganmi) yoki None."""
    s = _norm(text)
    if not s or len(s.split()) > 9 or re.search(r"\d", s):
        return None
    for rx, strict in _SWITCH:
        m = rx.match(s)
        if m:
            x = _TAIL.sub("", m.group("x").strip(" ,'-"))
            if len(x) >= 2 and not wants_cash(x) and not _NOT_STORE.search(x):
                return x, strict
    return None


def as_store_name(text: Any) -> str:
    """«🏪 Qaysi do'kondan keldi?» ga javob: «Mobaks», «Mobaksdan», «Akfa do'konidan keldi» -> nom ('' — nom emas)."""
    raw = " ".join(re.sub(r"[!?.…«»\"“”]+", " ", str(text or "").translate(_APOS)).split()).strip(" ,-—")
    if not raw or raw.startswith("/") or "?" in str(text) or re.search(r"\d{3,}", raw) or len(raw) > 60:
        return ""
    raw = re.sub(r"\s+(?:keldi|kelgan|olindi|olingan|oldik|edi|bo'ladi|келди|келган|олинди|олинган|олдик|эди|пришло)$", "",
                 raw, flags=re.I)
    raw = _TAIL.sub("", raw)
    raw = re.sub(r"(?<=\w{3})(?:dan|дан)$", "", raw.strip(), flags=re.I)
    raw = re.sub(r"^(?:из|от|у|с)\s+", "", raw, flags=re.I)
    return raw if 0 < len(raw.split()) <= 4 and not _NOT_STORE.search(raw.lower()) else ""


async def store_options(debts, warehouse, product: str = "", limit: int = 24) -> List[Dict[str, Any]]:
    """Tugmalar: shu tovarning oxirgi do'koni -> oxirgi ishlatilgan / standart do'konlar -> yetkazib beruvchilar."""
    from app.services.store_resolver import store_key
    from app.services.warehouse import SUPPLIER
    names: List[str] = []
    try:
        if product and hasattr(warehouse, "last_supplier"):
            names.append(await warehouse.last_supplier(product) or "")
        if debts is not None and hasattr(debts, "ordered_stores"):
            names += list(await debts.ordered_stores())
        if warehouse is not None and hasattr(warehouse, "top_names"):
            names += list(await warehouse.top_names(SUPPLIER, limit))
    except Exception:
        import logging
        logging.getLogger(__name__).exception("Do'kon tugmalarini tuzib bo'lmadi")
    out, seen = [], set()
    for n in names:
        k = store_key(n)
        if n and k and k not in seen:
            seen.add(k)
            out.append({"name": n})
    return out[:limit]


async def set_store(draft: Any, name: str, debts, new_store: bool = False) -> None:
    """FAQAT do'kon almashadi (kanonik nomga keltirib); mahsulot, miqdor, narx, sana o'zgarmaydi."""
    from app.services.arrival_debt import same_day_debt, tracked_store
    from app.services.store_resolver import store_key
    p = draft.payload
    if debts is not None and hasattr(debts, "canonical_store"):
        name = await (debts.canonical_store(name, new_store=True) if new_store else debts.canonical_store(name))
    p["supplier" if draft.kind == "inflow" else "store"] = name
    if draft.kind == "inflow":
        p["credit"] = bool(await tracked_store(debts, name)) or bool(p.get("_buy"))
    p.pop("new_store", None)
    if draft.kind == "debt_purchase" and hasattr(debts, "match_store") and not any(
            store_key(name) == store_key(s) for s in await debts.stores()):
        p["new_store"] = True
    if p.get("_buy"):
        p["_buy"].pop("new_store", None)
        if hasattr(debts, "stores") and not any(store_key(name) == store_key(s) for s in await debts.stores()):
            p["_buy"]["new_store"] = True
    p.pop("dup_id", None)
    if debts is not None and hasattr(debts, "entries") and (p.get("credit") or draft.kind == "debt_purchase") \
            and amount_of(p) > 0 and p.get("iso"):
        dup = await same_day_debt(debts, date.fromisoformat(p["iso"][:10]), name, amount_of(p))
        if dup is not None:
            p["dup_id"] = dup.id
    draft.ask_store = False
    draft.store_opts = []


async def apply_store_text(draft: Any, raw: str, debts, warehouse, allow_new: bool) -> bool:
    """Aytilgan nom kartaga qo'yiladi. O'rta moslik — «balki ...?» tugmalari. False — bunday do'kon yo'q."""
    from app.services.warehouse import SUPPLIER
    matcher = getattr(debts, "match_store", None)
    m = await matcher(raw) if matcher is not None else None
    if m is not None and m.is_known:
        await set_store(draft, m.canonical, debts)
        return True
    canon, similar = (await warehouse.resolve_name(SUPPLIER, raw)) if hasattr(warehouse, "resolve_name") else (None, [])
    if canon:
        await set_store(draft, canon, debts)
        return True
    near = ([m.canonical] if m is not None and m.needs_confirm else []) + list(similar or [])
    if near:
        draft.store_opts = [{"name": n} for n in dict.fromkeys(near)][:6] + [{"name": raw, "new": True}]
        draft.ask_store = True
        return True
    if not allow_new:
        return False
    await set_store(draft, raw, debts, new_store=True)
    return True
