"""💳 Qarzlar va 🏪 do'konlar — to'liq TUGMALI boshqaruv (Boss, Admin). Gemini / ovozli AI ishlamasa ham ishlaydi.

Qoralama (Draft) → ✅ Tasdiqlash — AI bilan BIR XIL yo'l (`ai_confirm.execute`): Google Sheets («Долги магазинам»,
«Баланс магазинов», «Магазин»), SQLite, tx_id kaskadli o'chirish va keshlarni tozalash shu yerda. Bu modul faqat
tugmalar, ro'yxatlar va summa kiritish («000 qo'shilsinmi?» — `money_input`) bilan shug'ullanadi."""
from __future__ import annotations

import logging
from typing import Dict, List, Optional

from aiogram import F, Router
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from app.core.permissions import Permission, has_permission
from app.keyboards.callbacks import DmCb
from app.locales.texts import menu_texts
from app.models import User
from app.services import money_input
from app.services.drafts import DRAFTS
from app.services.textfix import esc as escape
from app.utils.formatting import format_uzs

logger = logging.getLogger(__name__)
router = Router(name="debt_manage")

PAGE = 8


class DgSt(StatesGroup):
    new_store = State()
    rename = State()
    amount = State()
    note = State()
    pay = State()


def _kb(rows: List[List[InlineKeyboardButton]]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _b(text: str, **cb) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text[:64], callback_data=DmCb(**cb).pack())


def entry_points(t: Dict[str, str], user: User) -> List[List[InlineKeyboardButton]]:
    """💳 menyusiga qo'shiladigan 2 ta tugma (faqat MANAGE_DEBTS: Boss va Admin)."""
    if not has_permission(user.role, Permission.MANAGE_DEBTS):
        return []
    return [[_b(t["dg_btn_stores"], a="sm")], [_b(t["dg_btn_debts"], a="em")]]


async def _guard(event, t: Dict[str, str], user: Optional[User], debts) -> bool:
    ok = user is not None and has_permission(user.role, Permission.MANAGE_DEBTS) and debts is not None
    if not ok:
        msg = t["no_permission"]
        if isinstance(event, CallbackQuery):
            await event.answer(msg, show_alert=True)
        else:
            await event.answer(msg)
    return ok


async def _stores(debts):
    """🏪 Do'konlarni boshqarish ro'yxati: reyestrdagi barcha do'konlar (hali yozuvi yo'qlari ham)."""
    try:
        return await debts.balances(include_closed=True, include_idle=True)
    except TypeError:                                   # eski soxta obyektlar (testlar)
        return await debts.balances(include_closed=True)


async def _draft(message: Message, t: Dict[str, str], user: User, kind: str, payload: dict, card: str) -> None:
    from app.handlers.ai_confirm import card_text, draft_kb
    d = DRAFTS.add(user.id, kind, payload, card, source="menu")
    await message.answer(card_text(t, d), reply_markup=draft_kb(t, d))


def _skip_if_menu(message: Message) -> None:
    """Menyu tugmasi / buyruq bosilsa — kutilayotgan kiritish bekor, xabar boshqa handlerga o'tadi."""
    if message.text in menu_texts() or (message.text or "").startswith("/"):
        raise SkipHandler()


# ============================ 🏪 Do'konlar boshqaruvi ============================
async def _stores_menu(target: Message, t: Dict[str, str], debts, edit: bool = False) -> None:
    bals = await _stores(debts)
    total = sum(b.debt for b in bals if b.debt > 0)
    lines = [t["dg_stores_title"].format(total=total, n=len(bals)), ""]
    lines += [t["dg_store_line"].format(store=escape(b.store), debt=b.debt) for b in bals[:40]] or [t["dg_stores_empty"]]
    kb = _kb([[_b(t["dg_btn_add"], a="sa")], [_b(t["dg_btn_rename"], a="sr")], [_b(t["dg_btn_delete"], a="sd")]])
    text = "\n".join(lines)
    if edit:
        try:
            await target.edit_text(text, reply_markup=kb)
            return
        except Exception:
            pass
    await target.answer(text, reply_markup=kb)


@router.callback_query(DmCb.filter(F.a == "sm"))
async def stores_menu(callback: CallbackQuery, t: Dict[str, str], user: User, state: FSMContext, debts=None) -> None:
    if not await _guard(callback, t, user, debts):
        return
    await state.clear()
    await callback.answer()
    await _stores_menu(callback.message, t, debts)


def _store_pick(t: Dict[str, str], bals, action: str) -> InlineKeyboardMarkup:
    rows = [[_b(f"🏪 {b.store} — {format_uzs(b.debt)}" if b.debt > 0.009 else f"🏪 {b.store}", a=action, i=i)]
            for i, b in enumerate(bals[:40])]
    rows.append([_b(t["dg_btn_back"], a="sm")])
    return _kb(rows)


@router.callback_query(DmCb.filter(F.a == "sa"))
async def store_add_ask(callback: CallbackQuery, t: Dict[str, str], user: User, state: FSMContext, debts=None) -> None:
    if not await _guard(callback, t, user, debts):
        return
    await state.clear()
    await state.set_state(DgSt.new_store)
    await callback.answer()
    await callback.message.answer(t["dg_add_prompt"], reply_markup=_kb([[_b(t["dg_btn_cancel"], a="sm")]]))


@router.message(DgSt.new_store, F.text)
async def store_add_name(message: Message, t: Dict[str, str], user: User, state: FSMContext, debts=None) -> None:
    _skip_if_menu(message)
    if not await _guard(message, t, user, debts):
        return
    name = " ".join(message.text.split())[:60]
    if len(name) < 2:
        await message.answer(t["dg_name_bad"])
        return
    matcher = getattr(debts, "match_store", None)
    m = await matcher(name) if matcher else None       # 🔍 «Mobaks» -> «Мобах» (dublikat yaratilmaydi)
    if m is not None and m.is_known:
        await message.answer(t["dg_name_exists"].format(name=escape(m.canonical)))
        return
    if m is not None and m.needs_confirm:
        await state.update_data(dg_new_name=name, dg_near=m.canonical)
        await message.answer(t["store_near_q"].format(raw=escape(name), canonical=escape(m.canonical)),
                             reply_markup=_kb([[_b(t["store_near_yes"].format(canonical=m.canonical), a="nsy")],
                                               [_b(t["store_near_new"], a="nsn")],
                                               [_b(t["dg_btn_cancel"], a="sm")]]))
        return
    exact, _similar = await debts.find_store(name)
    if exact:
        await message.answer(t["dg_name_exists"].format(name=escape(exact)))
        return
    await state.clear()
    await _draft(message, t, user, "store_add", {"name": name}, t["ai_d_store_add"].format(store=escape(name)))


@router.callback_query(DmCb.filter(F.a.in_({"nsy", "nsn"})))
async def store_add_near(callback: CallbackQuery, callback_data: DmCb, t: Dict[str, str], user: User,
                         state: FSMContext, debts=None) -> None:
    """✅ Ha, «Мобах» — mavjud do'kon ishlatiladi | ➕ Yangi do'kon sifatida qo'shish (o'xshash nomga bog'lanmaydi)."""
    if not await _guard(callback, t, user, debts):
        return
    data = await state.get_data()
    name, near = data.get("dg_new_name"), data.get("dg_near")
    await state.clear()
    await callback.answer()
    if not name:
        await callback.message.answer(t["wh_expired"])
        return
    if callback_data.a == "nsy":
        await callback.message.answer(t["dg_name_exists"].format(name=escape(near or name)))
        return
    await _draft(callback.message, t, user, "store_add", {"name": name, "force": True},
                 t["ai_d_store_add"].format(store=escape(name)))


@router.callback_query(DmCb.filter(F.a.in_({"sr", "sd"})))
async def store_pick(callback: CallbackQuery, callback_data: DmCb, t: Dict[str, str], user: User, state: FSMContext,
                     debts=None) -> None:
    if not await _guard(callback, t, user, debts):
        return
    await state.clear()
    bals = await _stores(debts)
    await callback.answer()
    if not bals:
        await callback.message.answer(t["dg_stores_empty"])
        return
    renaming = callback_data.a == "sr"
    await callback.message.answer(t["dg_rename_pick" if renaming else "dg_delete_pick"],
                                  reply_markup=_store_pick(t, bals, "sri" if renaming else "sdi"))


@router.callback_query(DmCb.filter(F.a == "sri"))
async def store_rename_ask(callback: CallbackQuery, callback_data: DmCb, t: Dict[str, str], user: User,
                           state: FSMContext, debts=None) -> None:
    if not await _guard(callback, t, user, debts):
        return
    bals = await _stores(debts)
    if not 0 <= callback_data.i < len(bals):
        await callback.answer(t["dg_expired"], show_alert=True)
        return
    store = bals[callback_data.i].store
    await state.clear()
    await state.set_state(DgSt.rename)
    await state.update_data(dg_store=store)
    await callback.answer()
    await callback.message.answer(t["dg_rename_prompt"].format(store=escape(store)),
                                  reply_markup=_kb([[_b(t["dg_btn_cancel"], a="sm")]]))


@router.message(DgSt.rename, F.text)
async def store_rename_name(message: Message, t: Dict[str, str], user: User, state: FSMContext, debts=None) -> None:
    _skip_if_menu(message)
    if not await _guard(message, t, user, debts):
        return
    old = (await state.get_data()).get("dg_store")
    if not old:
        await state.clear()
        await message.answer(t["dg_expired"])
        return
    new = " ".join(message.text.split())[:60]
    if len(new) < 2:
        await message.answer(t["dg_name_bad"])
        return
    dup, _s = await debts.find_store(new)
    if dup and dup.casefold() != old.casefold():
        await message.answer(t["dg_name_exists"].format(name=escape(dup)))
        return
    await state.clear()
    n = len(await debts.entries(old, limit=100000))
    await _draft(message, t, user, "store_rename", {"old": old, "new": new},
                 t["ai_d_store_rename"].format(old=escape(old), new=escape(new), n=n))


@router.callback_query(DmCb.filter(F.a == "sdi"))
async def store_delete_card(callback: CallbackQuery, callback_data: DmCb, t: Dict[str, str], user: User,
                            debts=None) -> None:
    if not await _guard(callback, t, user, debts):
        return
    bals = await _stores(debts)
    if not 0 <= callback_data.i < len(bals):
        await callback.answer(t["dg_expired"], show_alert=True)
        return
    store = bals[callback_data.i].store
    bal = await debts.balance(store)
    n = len(await debts.entries(store, limit=100000))
    warn = "\n\n" + t["ai_store_debt_warn"].format(debt=bal.debt) if bal.debt > 0.009 else ""   # ⚠️ qarz bor — ogohlantirish
    await callback.answer()
    await _draft(callback.message, t, user, "store_del", {"name": store, "debt": bal.debt},
                 t["ai_d_store_del"].format(store=escape(store), n=n, warn=warn))


# ============================ 💳 Qarzlarni tahrirlash ============================
@router.callback_query(DmCb.filter(F.a == "em"))
async def debts_pick_store(callback: CallbackQuery, t: Dict[str, str], user: User, state: FSMContext, debts=None) -> None:
    if not await _guard(callback, t, user, debts):
        return
    await state.clear()
    bals = await _stores(debts)
    await callback.answer()
    rows = [[_b(t["dg_btn_recent"], a="el", i=-1)]]
    rows += [[_b(f"🏪 {b.store} — {format_uzs(b.debt)}" if b.debt > 0.009 else f"🏪 {b.store}", a="el", i=i)]
             for i, b in enumerate(bals[:40])]
    await callback.message.answer(t["dg_debts_pick"], reply_markup=_kb(rows))


def _short(text: str, n: int) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= n else text[: n - 1] + "…"


@router.callback_query(DmCb.filter(F.a == "el"))
async def entries_list(callback: CallbackQuery, callback_data: DmCb, t: Dict[str, str], user: User, debts=None) -> None:
    if not await _guard(callback, t, user, debts):
        return
    store = ""
    if callback_data.i >= 0:
        bals = await _stores(debts)
        if callback_data.i >= len(bals):
            await callback.answer(t["dg_expired"], show_alert=True)
            return
        store = bals[callback_data.i].store
    rows_all = await debts.entries(store, limit=100000)
    pages = max(1, -(-len(rows_all) // PAGE))
    page = max(0, min(callback_data.p, pages - 1))
    chunk = rows_all[page * PAGE:(page + 1) * PAGE]
    await callback.answer()
    buttons = [[_b(f"{e.day[8:10]}.{e.day[5:7]} · {_short(e.store, 14)} · {_short(e.description or '—', 16)} · "
                   f"{'' if e.kind == 'purchase' else '✅ '}{format_uzs(e.amount)}", a="ec", e=e.id, i=callback_data.i,
                   p=page)] for e in chunk]
    nav = []
    if page > 0:
        nav.append(_b(t["dg_btn_prev"], a="el", i=callback_data.i, p=page - 1))
    if page < pages - 1:
        nav.append(_b(t["dg_btn_next"], a="el", i=callback_data.i, p=page + 1))
    buttons += ([nav] if nav else []) + [[_b(t["dg_btn_back"], a="em")]]
    what = escape(store) if store else t["dg_list_all"]
    text = (t["dg_list_title"].format(what=what, n=len(rows_all), page=page + 1, pages=pages)
            if rows_all else t["dg_list_empty"])
    try:
        await callback.message.edit_text(text, reply_markup=_kb(buttons))
    except Exception:
        await callback.message.answer(text, reply_markup=_kb(buttons))


async def _entry_or_expire(callback: CallbackQuery, t: Dict[str, str], debts, entry_id: int):
    e = await debts.entry(entry_id)
    if e is None:
        await callback.answer(t["ai_fail_debt_moved"], show_alert=True)
    return e


@router.callback_query(DmCb.filter(F.a == "ec"))
async def entry_card(callback: CallbackQuery, callback_data: DmCb, t: Dict[str, str], user: User, state: FSMContext,
                     debts=None) -> None:
    if not await _guard(callback, t, user, debts):
        return
    e = await _entry_or_expire(callback, t, debts, callback_data.e)
    if e is None:
        return
    await state.clear()
    bal = await debts.balance(e.store)
    await callback.answer()
    cb = dict(i=callback_data.i, p=callback_data.p, e=e.id)
    kb = _kb([[_b(t["dg_btn_amount"], a="ea", **cb)], [_b(t["dg_btn_note"], a="en", **cb)],
              [_b(t["dg_btn_settle"], a="ep", **cb)], [_b(t["dg_btn_del"], a="ed", **cb)],
              [_b(t["dg_btn_back"], a="el", i=callback_data.i, p=callback_data.p)]])
    await callback.message.answer(
        t["dg_entry_card"].format(id=e.id, date=_ru(e.day), store=escape(e.store), type=t["ai_debt_t_" + e.kind],
                                  amount=e.amount, desc=escape(e.description or "—"), debt=bal.debt), reply_markup=kb)


def _ru(iso: str) -> str:
    return f"{iso[8:10]}.{iso[5:7]}.{iso[:4]}" if iso and len(iso) >= 10 else (iso or "—")


async def _edit_draft(message: Message, t: Dict[str, str], user: User, debts, e, amount: Optional[float] = None,
                      desc: Optional[str] = None) -> bool:
    """debt_edit qoralamasi (AI vositasi bilan bir xil karta va tekshiruvlar). False — qoralama yaratilmadi."""
    bal = await debts.balance(e.store)
    delta = 0.0 if amount is None else (amount - e.amount) * (1 if e.kind == "purchase" else -1)
    if bal.debt + delta < -0.01:
        await message.answer(t["dg_negative"].format(debt=bal.debt))
        return False
    lines = []
    if amount is not None:
        lines.append(f"💵 {format_uzs(e.amount)} → <b>{format_uzs(amount)}</b>")
    if desc is not None:
        lines.append(f"📦 {escape(e.description or '—')} → <b>{escape(desc)}</b>")
    card = t["ai_d_debt_edit"].format(id=e.id, date=_ru(e.day), store=escape(e.store), type=t["ai_debt_t_" + e.kind],
                                      changes="\n".join(lines), old=bal.debt, new=bal.debt + delta)
    await _draft(message, t, user, "debt_edit",
                 {"id": e.id, "amount": amount, "description": desc, "iso": None,
                  "expect": [e.store, e.purchase, e.paid]}, card)
    return True


# ---- ✏️ summa ----
@router.callback_query(DmCb.filter(F.a == "ea"))
async def amount_ask(callback: CallbackQuery, callback_data: DmCb, t: Dict[str, str], user: User, state: FSMContext,
                     debts=None) -> None:
    if not await _guard(callback, t, user, debts):
        return
    e = await _entry_or_expire(callback, t, debts, callback_data.e)
    if e is None:
        return
    await state.clear()
    await state.set_state(DgSt.amount)
    await state.update_data(dg_eid=e.id)
    await callback.answer()
    await callback.message.answer(t["dg_amount_prompt"].format(id=e.id, amount=e.amount))


async def _apply_amount(message: Message, t, user: User, state: FSMContext, debts, eid: int, amount) -> None:
    e = await debts.entry(eid) if eid else None
    if e is None:
        await state.clear()
        await message.answer(t["ai_fail_debt_moved"])
        return
    if not amount or float(amount) <= 0:
        await message.answer(t["dg_amount_bad"])
        return
    if abs(float(amount) - e.amount) < 0.5:
        await message.answer(t["dg_no_change"])
        return
    if await _edit_draft(message, t, user, debts, e, amount=float(amount)):
        await state.clear()


@router.message(DgSt.amount, F.text)
async def amount_take(message: Message, t: Dict[str, str], user: User, state: FSMContext, debts=None) -> None:
    _skip_if_menu(message)
    if not await _guard(message, t, user, debts):
        return
    eid = (await state.get_data()).get("dg_eid", 0)
    handled, p = await money_input.take(message, t, state, "dg_amount", extra={"eid": eid})   # «000 qo'shilsinmi?»
    if handled:
        return
    await _apply_amount(message, t, user, state, debts, eid, p.amount if p.status == money_input.OK else None)


async def _resume_amount(message, t, state, amount, user=None, debts=None, extra=None, **kw):
    await _apply_amount(message, t, user, state, debts, (extra or {}).get("eid", 0), amount)


# ---- 📝 izoh ----
@router.callback_query(DmCb.filter(F.a == "en"))
async def note_ask(callback: CallbackQuery, callback_data: DmCb, t: Dict[str, str], user: User, state: FSMContext,
                   debts=None) -> None:
    if not await _guard(callback, t, user, debts):
        return
    e = await _entry_or_expire(callback, t, debts, callback_data.e)
    if e is None:
        return
    await state.clear()
    await state.set_state(DgSt.note)
    await state.update_data(dg_eid=e.id)
    await callback.answer()
    await callback.message.answer(t["dg_note_prompt"].format(id=e.id, desc=escape(e.description or "—")))


@router.message(DgSt.note, F.text)
async def note_take(message: Message, t: Dict[str, str], user: User, state: FSMContext, debts=None) -> None:
    _skip_if_menu(message)
    if not await _guard(message, t, user, debts):
        return
    desc = " ".join(message.text.split())[:200]
    if not desc:
        await message.answer(t["dg_note_bad"])
        return
    e = await debts.entry((await state.get_data()).get("dg_eid", 0))
    if e is None:
        await state.clear()
        await message.answer(t["ai_fail_debt_moved"])
        return
    if desc == (e.description or ""):
        await message.answer(t["dg_no_change"])
        return
    await state.clear()
    await _edit_draft(message, t, user, debts, e, desc=desc)


# ---- ✅ qarzni yopish (to'liq / qisman) ----
@router.callback_query(DmCb.filter(F.a == "ep"))
async def settle_choose(callback: CallbackQuery, callback_data: DmCb, t: Dict[str, str], user: User, state: FSMContext,
                        debts=None) -> None:
    if not await _guard(callback, t, user, debts):
        return
    e = await _entry_or_expire(callback, t, debts, callback_data.e)
    if e is None:
        return
    bal = await debts.balance(e.store)
    if bal.debt <= 0.5:
        await callback.answer(t["dg_pay_none"], show_alert=True)
        return
    await state.clear()
    await callback.answer()
    cb = dict(i=callback_data.i, p=callback_data.p, e=e.id)
    await callback.message.answer(
        t["dg_pay_choose"].format(store=escape(e.store), debt=bal.debt),
        reply_markup=_kb([[_b(t["dg_btn_full"].format(amount=bal.debt), a="epf", **cb)],
                          [_b(t["dg_btn_partial"], a="epp", **cb)],
                          [_b(t["dg_btn_back"], a="ec", **cb)]]))


async def _pay_draft(message: Message, t, user: User, debts, store: str, amount: Optional[float], settings=None) -> bool:
    from datetime import datetime
    cur = await debts.balance(store)
    if cur.debt <= 0.5:
        await message.answer(t["dg_pay_none"])
        return True
    value = cur.debt if amount is None else float(amount)
    if value <= 0:
        await message.answer(t["dg_amount_bad"])
        return False
    if value > cur.debt + 0.01:
        await message.answer(t["dg_pay_over"].format(debt=cur.debt))
        return False
    from zoneinfo import ZoneInfo
    day = datetime.now(getattr(settings, "timezone", None) or ZoneInfo("Asia/Tashkent")).date()
    card = t["ai_d_debt_pay"].format(store=escape(store), amount=value, old=cur.debt, new=cur.debt - value,
                                     date=day.strftime("%d.%m.%Y"))
    await _draft(message, t, user, "debt_pay", {"store": store, "amount": value, "iso": day.isoformat()}, card)
    return True


@router.callback_query(DmCb.filter(F.a == "epf"))
async def settle_full(callback: CallbackQuery, callback_data: DmCb, t: Dict[str, str], user: User, debts=None,
                      settings=None) -> None:
    if not await _guard(callback, t, user, debts):
        return
    e = await _entry_or_expire(callback, t, debts, callback_data.e)
    if e is None:
        return
    await callback.answer()
    await _pay_draft(callback.message, t, user, debts, e.store, None, settings)


@router.callback_query(DmCb.filter(F.a == "epp"))
async def settle_partial_ask(callback: CallbackQuery, callback_data: DmCb, t: Dict[str, str], user: User,
                             state: FSMContext, debts=None) -> None:
    if not await _guard(callback, t, user, debts):
        return
    e = await _entry_or_expire(callback, t, debts, callback_data.e)
    if e is None:
        return
    bal = await debts.balance(e.store)
    await state.clear()
    await state.set_state(DgSt.pay)
    await state.update_data(dg_store=e.store)
    await callback.answer()
    await callback.message.answer(t["dg_pay_prompt"].format(store=escape(e.store), debt=bal.debt))


async def _apply_pay(message: Message, t, user: User, state: FSMContext, debts, amount, settings=None) -> None:
    store = (await state.get_data()).get("dg_store")
    if not store:
        await state.clear()
        await message.answer(t["dg_expired"])
        return
    if await _pay_draft(message, t, user, debts, store, float(amount) if amount else 0.0, settings):
        await state.clear()


@router.message(DgSt.pay, F.text)
async def settle_partial_take(message: Message, t: Dict[str, str], user: User, state: FSMContext, debts=None,
                              settings=None) -> None:
    _skip_if_menu(message)
    if not await _guard(message, t, user, debts):
        return
    handled, p = await money_input.take(message, t, state, "dg_pay")
    if handled:
        return
    await _apply_pay(message, t, user, state, debts, p.amount if p.status == money_input.OK else None, settings)


async def _resume_pay(message, t, state, amount, user=None, debts=None, extra=None, settings=None, **kw):
    await _apply_pay(message, t, user, state, debts, amount, settings)


# ---- 🗑 o'chirish (kaskad: Google Sheets 3 varaq + SQLite + keshlar — `ai_confirm.execute` → cascade) ----
@router.callback_query(DmCb.filter(F.a == "ed"))
async def entry_delete(callback: CallbackQuery, callback_data: DmCb, t: Dict[str, str], user: User, debts=None) -> None:
    if not await _guard(callback, t, user, debts):
        return
    e = await _entry_or_expire(callback, t, debts, callback_data.e)
    if e is None:
        return
    bal = await debts.balance(e.store)
    delta = -e.purchase + e.paid
    card = t["ai_d_debt_del"].format(id=e.id, date=_ru(e.day), store=escape(e.store), type=t["ai_debt_t_" + e.kind],
                                     amount=e.amount, desc=escape(e.description or "—"), old=bal.debt,
                                     new=bal.debt + delta)
    await callback.answer()
    await _draft(callback.message, t, user, "debt_del", {"id": e.id, "expect": [e.store, e.purchase, e.paid]}, card)


money_input.register("dg_amount", _resume_amount)
money_input.register("dg_pay", _resume_pay)
