"""🔔 Boss / Admin uchun qisqa, aniq xabarlar (3–5 qator): faqat haqiqiy biznes fakti, ichki atamalarsiz.

Har bir xabar Bossning O'Z tilida quriladi (qoralama kartasidan emas), barcha qiymatlar `esc()` orqali —
`&#x27;` hech qachon chiqmaydi. Masalan:

    🥗 Oziq-ovqat xarajati (03.12.2026)
    💵 Summa: 361 000 so'm (Qarzga yozildi)
    👤 Kiritdi: Sanjarbek Bahrombekov
"""
from __future__ import annotations

import re
from datetime import date
from typing import Any, Dict, Optional

from app.services.textfix import esc, plain
from app.utils.formatting import format_uzs


def money(x: Any) -> str:
    return format_uzs(x)


def qty(x: Any) -> str:
    """Miqdor (pul emas): 10 -> '10', 2.5 -> '2.5', 1200 -> '1,200'."""
    from app.utils.formatting import format_qty
    return format_qty(x or 0, ",")


def ru_date(iso: Any) -> str:
    s = str(iso or "")
    if re.match(r"^\d{4}-\d{2}-\d{2}", s):
        return f"{s[8:10]}.{s[5:7]}.{s[:4]}"
    return s or date.today().strftime("%d.%m.%Y")


def _is_food(category: Any) -> bool:
    from app.services.food_report import is_food_category
    return is_food_category(str(category or ""))


def _pn(lang: str, name: Any) -> str:
    from app.services.i18n_names import localize_product_name
    return esc(localize_product_name(str(name or ""), lang))


def _pu(lang: str, unit: Any) -> str:
    from app.services.i18n_names import localize_unit
    return esc(localize_unit(str(unit or ""), lang))


def food_added(t: Dict[str, str], iso: Any, amount: Any, who: str, desc: str = "") -> str:
    out = t["nt_food_add"].format(date=ru_date(iso), amount=money(amount), who=esc(who))
    return out + (t["nt_desc"].format(desc=esc(desc)) if desc else "")


def food_removed(t: Dict[str, str], iso: Any, amount: Any, who: str) -> str:
    return t["nt_food_del"].format(date=ru_date(iso), amount=money(amount), who=esc(who))


def build(t: Dict[str, str], lang: str, kind: str, p: Dict[str, Any], who: str,
          card: str = "") -> Optional[str]:
    """Qoralama turi + payload -> qisqa xabar. None — Bossga yuborilmaydi."""
    w = esc(who)
    e = p.get("expect") or {}
    f = p.get("fields") or {}
    if kind == "inflow":
        total = (p.get("price") or 0) * (p.get("qty") or 0)
        return t["nt_inflow"].format(date=ru_date(p.get("iso")), product=_pn(lang, p.get("name")),
                                     qty=qty(p.get("qty")), unit=_pu(lang, p.get("unit")),
                                     total=money(total) if total else "—", supplier=esc(p.get("supplier") or "—"), who=w)
    if kind == "outflow":
        return t["nt_outflow"].format(date=ru_date(p.get("iso")), product=_pn(lang, p.get("name")),
                                      qty=qty(p.get("qty")), unit=_pu(lang, p.get("unit")),
                                      recipient=esc(p.get("recipient") or "—"), who=w)
    if kind == "other":
        if _is_food(p.get("category")):
            return food_added(t, p.get("iso"), p.get("amount"), who)
        from app.services.other_expenses import category_label
        return t["nt_other"].format(date=ru_date(p.get("iso")), cat=esc(plain(category_label(p.get("category"), lang))),
                                    desc=esc(p.get("description")), amount=money(p.get("amount")), who=w)
    if kind == "del_other":
        if _is_food(e.get("category")):
            return food_removed(t, e.get("iso"), e.get("amount"), who)
        return t["nt_other_del"].format(date=ru_date(e.get("iso")), desc=esc(e.get("description")),
                                        amount=money(e.get("amount")), who=w)
    if kind == "edit_other":
        new = f.get("amount", e.get("amount"))
        return t["nt_other_edit"].format(date=ru_date(f.get("iso") or e.get("iso")), desc=esc(e.get("description")),
                                         old=money(e.get("amount")), new=money(new), who=w)
    if kind in ("del_in", "del_out"):
        return t["nt_del_in" if kind == "del_in" else "nt_del_out"].format(
            date=ru_date(e.get("iso")), product=_pn(lang, p.get("name") or e.get("name")), qty=qty(e.get("qty")), who=w)
    if kind in ("edit_in", "edit_out"):
        parts = []
        if "qty" in f:
            parts.append(f"{qty(e.get('qty'))} → {qty(f['qty'])}")
        if "price" in f:
            parts.append(t["nt_price_word"].format(price=money(f["price"]) if f["price"] else "—"))
        if "iso" in f:
            parts.append(ru_date(f["iso"]))
        if "party" in f:
            parts.append(esc(f["party"]))
        return t["nt_edit_in" if kind == "edit_in" else "nt_edit_out"].format(
            date=ru_date(e.get("iso")), product=_pn(lang, p.get("name") or e.get("name")),
            change=" · ".join(parts) or "—", who=w)
    if kind == "adjust":
        d = float(p.get("delta") or 0)
        return t["nt_adjust"].format(product=_pn(lang, p.get("name")), delta=("+" if d > 0 else "−") + qty(abs(d)),
                                     unit=_pu(lang, p.get("unit")), who=w)
    if kind == "price":
        return t["nt_price"].format(product=_pn(lang, p.get("name")), price=money(p.get("price")),
                                    date=ru_date(p.get("iso")), who=w)
    if kind == "rename":
        return t["nt_rename"].format(old=esc(p.get("old")), new=esc(p.get("new")), who=w)
    if kind == "product":
        return t["nt_product"].format(product=esc(p.get("name")), unit=_pu(lang, p.get("unit")), who=w)
    if kind == "del_product":
        return t["nt_del_product"].format(product=_pn(lang, p.get("name")), who=w)
    if kind == "store_add":
        return t["nt_store_add"].format(store=esc(p.get("name")), who=w)
    if kind == "store_rename":
        return t["nt_store_rename"].format(old=esc(p.get("old")), new=esc(p.get("new")), who=w)
    if kind == "store_del":
        return t["nt_store_del"].format(store=esc(p.get("name")), who=w)
    if kind in ("debt_edit", "debt_del"):
        ex = p.get("expect") or ["", 0, 0]
        amount = ex[1] or ex[2] if len(ex) > 2 else 0
        if kind == "debt_del":
            from app.services.resolve import FOOD_STORE
            if str(ex[0]) == FOOD_STORE and ex[1]:
                return food_removed(t, p.get("iso") or "", amount, who)
            return t["nt_debt_del"].format(store=esc(ex[0]), amount=money(amount), who=w)
        return t["nt_debt_edit"].format(store=esc(ex[0]), old=money(amount),
                                        new=money(p.get("amount")) if p.get("amount") is not None else money(amount),
                                        who=w)
    if kind == "to_cash":
        return t["nt_to_cash"].format(date=ru_date(p.get("iso")), store=esc(p.get("store")),
                                      amount=money(p.get("amount")), who=w)
    if kind == "worker_salary":
        return t["nt_worker_salary"].format(name=esc(p.get("name")), old=money(p.get("old") or 0),
                                            new=money(p.get("salary")), who=w)
    if kind == "category_add":
        return t["nt_category"].format(name=esc(p.get("name")), who=w)
    if kind == "dir_del":
        return t["nt_dir_del"].format(value=esc(p.get("value")), who=w)
    # noma'lum tur: kartaning birinchi qatori (teglarsiz, «— tasdiqlang» siz) + kim
    first = next((ln for ln in re.sub(r"<[^>]+>", "", card or "").splitlines() if ln.strip()), "")
    first = re.sub(r"\s*[—-]\s*(tasdiqlang|тасдиқланг|подтвердите)\s*$", "", plain(first), flags=re.I)
    return f"{esc(first)}\n👤 {w}" if first else None
