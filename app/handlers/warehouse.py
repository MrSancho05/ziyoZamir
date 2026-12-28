"""➕ Kirim / ➖ Chiqim (bitta savol — bitta ekran) va 📋 Mahsulotlar katalogi.

Kirim:  mahsulot (nomi yoziladi / ⚡ tezkor tugma) -> miqdor -> do'kon -> narx (ixtiyoriy) -> karta -> ✅
Chiqim: mahsulot (qoldig'i bilan) -> miqdor -> kimga -> karta -> ✅
Ma'lum bo'lgan qadam so'ralmaydi: «Samadga 2 pachka skoba» — darhol karta (`_next`).
Karta:  ✅ Saqlash | ✏️ O'zgartirish | ➕ Yana mahsulot | 📅 sana | ❌  -> bitta so'rov bilan jadvalga yoziladi.
Narx:   haqiqiy narx, 1 bosishda "💰 Oxirgi narx" yoki o'tkazib yuborish (jadvalda sariq qator, keyin
        📋 Mahsulotlar -> 💰 Narxi yo'q tovarlar orqali 1 bosishda to'ldiriladi).
Katalogda yo'q tovar (Kirim): faqat o'lchovi so'raladi — saqlashda katalogga qo'shiladi va kirim yoziladi.
"""
from __future__ import annotations

import logging
import math
import re
from datetime import date, datetime, timedelta
from app.services.textfix import esc as escape
from typing import Any, Dict, List, Optional

from aiogram import Bot, F, Router
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import BaseFilter, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from app.config import Settings
from app.core.permissions import Permission, Role, has_permission
from app.filters.permission import HasPermission
from app.keyboards.hubs import do
from app.keyboards import warehouse as kb
from app.keyboards.callbacks import WhCb
from app.locales.texts import all_texts, get_texts, menu_texts
from app.models import User
from app.services import kromka, money_input, undo
from app.services.flows import FlowsService
from app.services.i18n_names import names as loc_names
from app.services.i18n_names import script_conflict
from app.services.i18n_names import (localize_product_name, localize_unit,
                                     pn, pu)
from app.services.categories import examples as cat_examples
from app.services.categories import group_key as cat_group
from app.services.categories import label as cat_label
from app.services.categories import suggest as suggest_category
from app.keyboards import pay as PAY
from app.services import payment_actors as PA
from app.services import product_clean as PQ
from app.services.resolve import is_food
from app.services.search import exact_match, normalize
from app.services.warehouse import (
    ADJ_IN_NOTE,
    ADJ_OUT_NOTE,
    MASTER,
    NO_STORE,
    RECIPIENT,
    UNIT_KIND,
    SUPPLIER,
    UNITS,
    DuplicateError,
    InflowItem,
    LanguageLockError,
    LastProductError,
    NotFoundError,
    OutflowItem,
    Product,
    WarehouseService,
    clean_text,
    is_no_store,
    parse_number,
)
from app.storage.memory import UserStore
from app.storage.users import UserRepository

logger = logging.getLogger(__name__)
router = Router(name="warehouse")

FLOW_IN, FLOW_OUT = "in", "out"
# 👷 Usta faqat ➖ Chiqim bosqichlarini bosa oladi (yangi mahsulot, Kirim, tahrirlash, narx — yo'q)
MASTER_ACTIONS = {"cat", "cats", "pg", "p", "more", "rm", "dl", "cart", "save", "cancel", "back", "who", "whonew",
                  "skip", "pur", "qall", "qre", "srch", "noop", "krm", "krs", "krc", "krl", "sec", "all", "q", "mode",
                  "ch", "chi", "chf", "day", "dy"}


class WarehouseAccess(BaseFilter):
    """Admin va sklad nazoratchisi — hammasi. Usta (MAKE_OUTFLOW) — faqat ochiq ➖ Chiqim jarayoni."""

    async def __call__(self, event, user: Optional[User] = None, state: Optional[FSMContext] = None) -> bool:
        role = user.role if user is not None else None
        if has_permission(role, Permission.MANAGE_WAREHOUSE):
            return True
        if has_permission(role, Permission.RECORD_OPS):
            # 👔 Boss: ➕ Kirim / ➖ Chiqim tugmalari va shu ochiq jarayonning barcha bosqichlari
            if isinstance(event, CallbackQuery) and str(event.data or "").startswith("wh:go:"):
                return True                       # «➕ Yana kirim» / «➖ Yana chiqim»
            if isinstance(event, Message) and event.text in (all_texts("btn_inflow") | all_texts("btn_outflow")):
                return True
            return state is not None and (await state.get_data()).get("flow") in (FLOW_IN, FLOW_OUT)
        if not has_permission(role, Permission.MAKE_OUTFLOW):
            return False
        if isinstance(event, Message) and event.text in all_texts("btn_outflow"):
            return True
        if state is None or (await state.get_data()).get("flow") != FLOW_OUT:
            return False
        if isinstance(event, CallbackQuery):
            try:
                return WhCb.unpack(event.data or "").a in MASTER_ACTIONS
            except Exception:
                return False
        return await state.get_state() is not None


router.message.filter(WarehouseAccess())
router.callback_query.filter(WarehouseAccess())

PAGE_SIZE = 10
FLOW_IN, FLOW_OUT, FLOW_REN, FLOW_DEL = "in", "out", "ren", "del"
FLOW_ADJ, FLOW_CARD = "adj", "card"          # 🔄 qoldiqni to'g'rilash, 🔎 mahsulot kartasi


class WhSt(StatesGroup):
    search = State()
    payname = State()                   # ➕ yangi «qarz kimga» / «pulni kim berdi» nomi
    qty = State()
    new_unit = State()       # 🆕 katalogda yo'q tovar: o'lchovi tanlanmoqda
    day = State()            # 📅 boshqa sana
    price = State()
    who = State()
    purpose = State()
    np_name = State()
    np_cat = State()
    np_unit = State()
    np_pack = State()
    np_min = State()
    np_confirm = State()
    rn_name = State()
    confirm = State()
    unp_price = State()      # 💰 narxi yo'q tovar: narx kutilmoqda
    cat_name = State()       # 🏷 yangi kategoriya nomi
    cat_rn = State()         # 🏷 kategoriyaning yangi nomi
    dir_add = State()        # 👷 usta / 📏 o'lchov birligi: yangi qiymat kutilmoqda
    ed_card = State()        # ✏️ mahsulot ma'lumotlari kartasi
    ed_unit = State()        # ✏️ yangi birlik tanlanmoqda
    ed_cat = State()         # ✏️ yangi kategoriya tanlanmoqda
    ed_min = State()         # ✏️ yangi Мин. норматив kutilmoqda
    over = State()           # 📤 qoldiqdan ko'p chiqim: tanlov kutilmoqda
    seq_price = State()      # 💰 narxlarni birma-bir kiritish
    kir_pack = State()       # ➕ Kirim davomida karobkadagi miqdorni o'zgartirish
    ed_pack = State()        # ✏️ karobkadagi miqdor (В упаковке)
    ed_price = State()       # ✏️ 💰 narxni belgilash / o'zgartirish
    ed_adj = State()         # ⚖️ qoldiqni to'g'rilash: +N / -N kutilmoqda
    krm_size = State()       # 🎞 Кромка ПВХ: o'lcham tanlanmoqda
    krm_color = State()      # 🎞 Кромка ПВХ: mavjud rang (faqat tugma)
    krm_new = State()        # 🎞 ➕ yangi kromka: rang nomi kutilmoqda


# ---------------- yordamchilar ----------------
def _n(x: Optional[float]) -> str:
    """12500 -> '12 500', 2.5 -> '2.5'."""
    if x is None:
        return "—"
    from app.utils.formatting import format_qty
    return format_qty(x, " ", 2)


def _lang(t: Dict[str, str]) -> str:
    return t.get("lang_code", "uz")


def _price_text(t: Dict[str, str], price: Optional[float]) -> str:
    return _n(price) if price else t["wh_price_later_mark"]


async def _show(target: Message, text: str, markup: Optional[InlineKeyboardMarkup], edit: bool) -> None:
    if edit:
        try:
            await target.edit_text(text, reply_markup=markup)
            return
        except TelegramBadRequest as e:
            if "not modified" in str(e):
                return
    await target.answer(text, reply_markup=markup)


def _title(t: Dict[str, str], flow: str) -> str:
    return {FLOW_IN: t["wh_title_in"], FLOW_OUT: t["wh_title_out"],
            FLOW_REN: t["wh_pm_pick_rename"], FLOW_DEL: t["wh_pm_pick_delete"],
            FLOW_ADJ: t["wh_title_adj"], FLOW_CARD: t["wh_title_card"]}.get(flow, "")


def _today(warehouse: Any) -> date:
    fn = getattr(warehouse, "today", None)
    return fn() if fn is not None else date.today()


def _day(data: Dict[str, Any], today: date) -> date:
    """📅 Karta sanasi: tanlanmagan bo'lsa — bugun."""
    return date.fromisoformat(data["day"]) if data.get("day") else today


def _who_kind(flow: str) -> str:
    return SUPPLIER if flow == FLOW_IN else RECIPIENT


def _who_text(t: Dict[str, str], flow: str, who: str) -> str:
    if flow == FLOW_IN and (not who or is_no_store(who)):
        return t["wh_store_cash" if who else "wh_store_later"]
    return escape(who)


def _day_text(t: Dict[str, str], day: Optional[date], today: Optional[date]) -> str:
    if day is None or today is None:
        return ""
    shown = day.strftime("%d.%m.%Y")
    key = {0: "wh_card_today", 1: "wh_card_yest"}.get((today - day).days)
    return t["wh_card_date"].format(date=t[key].format(date=shown) if key else shown)


def _cart_text(t: Dict[str, str], flow: str, cart: List[Dict[str, Any]], pay: str = "", day: Optional[date] = None,
               today: Optional[date] = None) -> str:
    """Tasdiqlash kartasi. pay — ➕ Kirim: 'credit' (💳 qarzga ham) | 'cash' (💵 naqd) | '' (kuzatilmaydi)."""
    if not cart:
        return t["wh_cart_empty"]
    one = len(cart) == 1
    lines = [_title(t, flow), ""] + ([] if one else [t["wh_cart_title"].format(count=len(cart))])
    total = 0.0
    used: Dict[str, float] = {}
    for i, it in enumerate(cart, start=1):
        name, unit = pn(t, it["name"]), pu(t, it["unit"])
        head = "📦" if one else f"{i}."
        box = f" ({_n(it['boxes'])} {t['wh_unit_box']})" if it.get("boxes") else ""
        new = f" · {t['wh_card_new']}" if it.get("new") else ""
        who = _who_text(t, flow, it.get("who") or "")
        if flow == FLOW_IN:
            if it.get("price"):
                amount = it["qty"] * it["price"]
                total += amount
                cost = f" × {_n(it['price'])} = <b>{_n(amount)}</b>"
            else:
                cost = f" · {t['wh_price_later_mark']}"
            lines.append(f"{head} <b>{name}</b> — {_n(it['qty'])} {unit}{box}{cost}{new}\n    🏪 {who}")
        else:
            key = it["name"].casefold()
            used[key] = used.get(key, 0.0) + it["qty"]
            warn = ""
            if it.get("stock") is not None and used[key] > it["stock"]:
                warn = f" {t['wh_over_stock']}"
            purpose = f" · 🛠 {escape(it['purpose'])}" if it.get("purpose") else ""
            lines.append(f"{head} <b>{name}</b> — {_n(it['qty'])} {unit}{box}{warn}\n    👷 {who}{purpose}")
    if day is not None:
        lines.append(_day_text(t, day, today))
    if flow == FLOW_IN:
        if total:
            lines += ["", t["wh_cart_total"].format(total=_n(total))]
        later = sum(1 for it in cart if not it.get("price"))
        if later:
            lines.append(t["wh_cart_unpriced"].format(count=later))
        if pay:
            lines.append(pay)
    return "\n".join(lines)


async def _show_cart(target: Message, t: Dict[str, str], state: FSMContext, edit: bool,
                     warehouse=None, pay: Optional[Dict[str, Any]] = None) -> None:
    data = await state.get_data()
    cart = data.get("cart", [])
    # savat ko'rinib turganda keyingi mahsulot nomini darhol yozish mumkin
    await state.set_state(WhSt.search)
    pay = pay or {}                                           # savat o'zgarsa to'lov savoli boshidan
    await state.update_data(view="cart", cur=None, fix_i=None, op=data.get("op") or undo.new_id(),   # 🔁 amal kaliti
                            pay=pay, choice=None)
    flow = data.get("flow", FLOW_IN)
    step, rows = pay.get("step", ""), None
    if flow == FLOW_IN and cart:
        rows = PAY.step_rows(t, step, lambda a, i=0: WhCb(a="pay", i=i, k=a).pack(), pay.get("actors") or ())
    today = _today(warehouse)
    day = _day(data, today)
    text = _cart_text(t, flow, cart, "", day, today)
    if step:
        text += "\n\n" + t[PAY.ASK[step]]
    await _show(target, text, kb.cart_kb(t, bool(cart), rows, step, ago=(today - day).days), edit)


@router.callback_query(StateFilter(WhSt), WhCb.filter(F.a == "crd"))
async def toggle_credit(callback: CallbackQuery, t: Dict[str, str], state: FSMContext, warehouse=None) -> None:
    """Eski «💳 Qarzga / 💵 Naqd» tugmasi (telefonda qolgan karta): yangi tugmalar bilan qayta chiziladi."""
    if (await state.get_data()).get("flow") != FLOW_IN:
        await callback.answer(t["wh_expired"], show_alert=True)
        return
    await callback.answer()
    await _show_cart(callback.message, t, state, edit=True, warehouse=warehouse)


class _Typed:
    """Yozilgan nom bilan davom etish: `save_cart` ga tugma o'rniga (xabar — bot yuborgan savat)."""

    def __init__(self, message: Message):
        self.message = message

    async def answer(self, *_a, **_kw) -> None:
        return None


@router.callback_query(StateFilter(WhSt), WhCb.filter(F.a == "pay"))
async def pay_step(callback: CallbackQuery, callback_data: WhCb, t: Dict[str, str], user: User, state: FSMContext,
                   warehouse: WarehouseService, flows: FlowsService, repo: UserRepository, settings: Settings,
                   bot: Bot) -> None:
    """➕ Kirim: 💳 Qarzga (kimga) yoki ✅ To'langan (karta / naqd -> kim berdi), so'ng saqlanadi."""
    data = await state.get_data()
    cart = data.get("cart", [])
    if data.get("flow") != FLOW_IN or not cart:
        await callback.answer(t["wh_expired"], show_alert=True)
        return
    pay, a = dict(data.get("pay") or {}), callback_data.k
    if a == "credit":                                  # qarz do'konsiz yozilmaydi — avval do'kon so'raladi
        missing = next((i for i, it in enumerate(cart) if not it.get("who") or is_no_store(it["who"])), None)
        if missing is not None:
            await callback.answer(re.sub(r"<[^>]+>", "", t["pc_ask_store"]), show_alert=True)
            cur = {k: v for k, v in cart[missing].items() if k != "who"}
            await state.update_data(cur=cur, fix_i=missing, view="item")
            await _next(callback.message, t, state, warehouse, edit=True)
            return
    db = getattr(getattr(warehouse, "debts", None), "_db", None)
    if a == "new":
        if pay.get("step") not in ("debtor", "payer"):
            await callback.answer()
            return
        await state.set_state(WhSt.payname)
        await callback.answer()
        await callback.message.answer(t["pay_type_debtor" if pay["step"] == "debtor" else "pay_type_payer"],
                                      reply_markup=kb.cancel_kb(t))
        return
    chosen = await PAY.next_step(pay, a, callback_data.i, db)
    if chosen is None:
        await callback.answer()
        await _show_cart(callback.message, t, state, edit=True, warehouse=warehouse, pay=pay)
        return
    await state.update_data(choice=list(chosen))
    await save_cart(callback, t, user, state, warehouse, flows, repo, settings, bot)


@router.message(WhSt.payname, F.text)
async def pay_name(message: Message, t: Dict[str, str], user: User, state: FSMContext, warehouse: WarehouseService,
                   flows: FlowsService, repo: UserRepository, settings: Settings, bot: Bot) -> None:
    data = await state.get_data()
    pay = data.get("pay") or {}
    if not PA.clean_name(message.text):
        await message.answer(t["pay_bad_name"], reply_markup=kb.cancel_kb(t))
        return
    debtor = pay.get("step") == "debtor"
    db = getattr(getattr(warehouse, "debts", None), "_db", None)
    name = await PA.add(db, PA.DEBTOR if debtor else PA.PAYER, message.text)
    await state.set_state(WhSt.search)
    await state.update_data(choice=["credit" if debtor else "paid", name, pay.get("method", "")])
    day = _day(data, _today(warehouse))
    target = await message.answer(_cart_text(t, FLOW_IN, data.get("cart", []), "", day, _today(warehouse)))
    await save_cart(_Typed(target), t, user, state, warehouse, flows, repo, settings, bot)


async def _labels(t: Dict[str, str], warehouse: WarehouseService, data: Dict[str, Any], names: List[str]) -> List[str]:
    """Mahsulot tugmalari; ➖ Chiqimda — hozirgi qoldig'i bilan: «Skoba F15 (12)»."""
    shown = loc_names(t, names)
    if data.get("flow") != FLOW_OUT:
        return shown
    stock = {p.name: p.stock for p in await warehouse.catalog()}
    return [f"{kb.short(lbl, 22)} ({_n(max(_available(data, {'name': n, 'stock': stock.get(n, 0)}), 0))})"
            for lbl, n in zip(shown, names)]


async def _show_start(target: Message, t: Dict[str, str], state: FSMContext, warehouse: WarehouseService,
                      edit: bool) -> None:
    """1-qadam: nomini yozing / ayting + ⚡ eng ko'p ishlatiladigan tovarlar (bo'lim tanlash shart emas)."""
    data = await state.get_data()
    flow = data.get("flow", FLOW_IN)
    try:
        from app.services.actor import current
        names = [p.name for p in await warehouse.top_products(FLOW_OUT if flow == FLOW_OUT else FLOW_IN,
                                                              user_id=current().user_id)]
        labels = await _labels(t, warehouse, data, names)
    except Exception:
        logger.exception("Katalogni o'qib bo'lmadi")
        await target.answer(t["error"])
        return
    await state.set_state(WhSt.search)
    await state.update_data(opts=names, view="pick", cur=None, fix_i=None, alt_new=None)
    ask = t[{FLOW_IN: "wh_ask_in", FLOW_OUT: "wh_ask_out"}.get(flow, "wh_ask_other")]
    await _show(target, f"{_title(t, flow)}\n\n{ask}", kb.start_kb(t, labels, len(data.get("cart", []))), edit)


async def _show_sections(target: Message, t: Dict[str, str], state: FSMContext, warehouse: WarehouseService,
                         edit: bool) -> None:
    """📂 Bo'limlar (ixtiyoriy): lotin / kirill takrorlari bitta tugma."""
    data = await state.get_data()
    try:
        cats = await warehouse.all_categories()
    except Exception:
        logger.exception("Kategoriyalarni o'qib bo'lmadi")
        await target.answer(t["error"])
        return
    await state.set_state(WhSt.search)
    await state.update_data(cats=cats, view="pick")
    text = f"{_title(t, data.get('flow', FLOW_IN))}\n\n{t['wh_cats_title'] if cats else t['wh_no_cats']}"
    await _show(target, text, kb.categories_kb(t, [cat_label(c, _lang(t)) for c in cats]), edit)


async def _show_products_page(target: Message, t: Dict[str, str], state: FSMContext, warehouse: WarehouseService,
                              page: int) -> None:
    data = await state.get_data()
    opts: List[str] = data.get("opts", [])
    pages = max(1, math.ceil(len(opts) / PAGE_SIZE))
    page = min(max(page, 0), pages - 1)
    chunk = opts[page * PAGE_SIZE:(page + 1) * PAGE_SIZE]
    if data.get("cat") is None:                              # 📋 hamma mahsulotlar
        text = t["wh_all_title"].format(n=len(opts)) + " · " + t["wh_page"].format(page=page + 1, pages=pages)
    else:
        cats = data.get("cats", [])
        cat = cats[data["cat"]] if data["cat"] < len(cats) else ""
        text = t["wh_pick_cat"].format(cat=escape(cat_label(cat, _lang(t))), page=page + 1, pages=pages)
    text = f"{_title(t, data.get('flow', FLOW_IN))}\n\n{text}"
    await _show(target, text, kb.products_kb(t, await _labels(t, warehouse, data, chunk), page, pages,
                                             offset=page * PAGE_SIZE,
                                             back="cats" if data.get("cat") is None else "sec"), True)


# ---------------- menyu tugmasi bosilganda: ochiq jarayon to'xtatiladi ----------------
@router.message(StateFilter(WhSt), F.text.in_(menu_texts()) | F.text.startswith("/"))
async def leave_on_menu(message: Message, state: FSMContext) -> None:
    await state.clear()
    raise SkipHandler()


# ---------------- kirish nuqtalari ----------------
async def _open_flow(message: Message, t: Dict[str, str], user: User, state: FSMContext, store: UserStore,
                     warehouse: WarehouseService, flow: str, edit: bool = False,
                     pre: Optional[Dict[str, Any]] = None) -> None:
    """pre — oldindan ma'lum javoblar ({"who": do'kon}): shu qadamlar so'ralmaydi."""
    await state.clear()
    if store is not None:
        store.clear_awaiting(user.id)      # do'kon xarajati summasi kutilayotgan bo'lsa bekor qilinadi
    # 👷 usta: «➕ yangi mahsulot», «➕ Kirimga o'tish», «➕ yangi kromka» tugmalari ko'rinmaydi
    lite = not (has_permission(user.role, Permission.MANAGE_WAREHOUSE)
                or has_permission(user.role, Permission.RECORD_OPS))
    await state.update_data(flow=flow, cart=[], lite=lite, pre=dict(pre or {}))
    await _show_start(message, t, state, warehouse, edit=edit)


@router.message(F.text.in_(all_texts("btn_inflow")))
async def open_inflow(message: Message, t: Dict[str, str], user: User, state: FSMContext, store: UserStore,
                      warehouse: WarehouseService) -> None:
    await _open_flow(message, t, user, state, store, warehouse, FLOW_IN)


@router.message(F.text.in_(all_texts("btn_outflow")))
async def open_outflow(message: Message, t: Dict[str, str], user: User, state: FSMContext, store: UserStore,
                       warehouse: WarehouseService) -> None:
    await _open_flow(message, t, user, state, store, warehouse, FLOW_OUT)


@router.message(F.text.in_(all_texts("btn_products")))
async def open_products(message: Message, t: Dict[str, str], user: User, state: FSMContext,
                        store: UserStore) -> None:
    await state.clear()
    if store is not None:
        store.clear_awaiting(user.id)
    await message.answer(t["wh_pm_title"], reply_markup=kb.pm_menu_kb(t))


@router.callback_query(WhCb.filter(F.a == "noop"))
async def noop(callback: CallbackQuery) -> None:
    await callback.answer()


@router.callback_query(WhCb.filter(F.a == "pm"))
async def pm_action(callback: CallbackQuery, callback_data: WhCb, t: Dict[str, str], state: FSMContext,
                    warehouse: WarehouseService) -> None:
    await state.clear()
    if callback_data.k == "add":
        await state.update_data(np={"ret": None}, cart=[])
        await state.set_state(WhSt.np_name)
        await _show(callback.message, t["wh_np_name"], kb.cancel_kb(t), True)
    else:
        await state.update_data(flow=FLOW_REN if callback_data.k == "ren" else FLOW_DEL, cart=[])
        await _show_start(callback.message, t, state, warehouse, edit=True)
    await callback.answer()


# ---------------- mahsulot tanlash: kategoriya / sahifa / qidiruv ----------------
@router.callback_query(StateFilter(WhSt), WhCb.filter(F.a == "cats"))
async def back_to_categories(callback: CallbackQuery, t: Dict[str, str], state: FSMContext,
                             warehouse: WarehouseService) -> None:
    await _show_start(callback.message, t, state, warehouse, edit=True)
    await callback.answer()


@router.callback_query(StateFilter(WhSt), WhCb.filter(F.a == "more"))
async def add_more(callback: CallbackQuery, t: Dict[str, str], state: FSMContext,
                   warehouse: WarehouseService) -> None:
    await _show_start(callback.message, t, state, warehouse, edit=True)
    await callback.answer()


@router.callback_query(StateFilter(WhSt), WhCb.filter(F.a == "sec"))
async def open_sections(callback: CallbackQuery, t: Dict[str, str], state: FSMContext,
                        warehouse: WarehouseService) -> None:
    await callback.answer()
    await _show_sections(callback.message, t, state, warehouse, edit=True)


@router.callback_query(StateFilter(WhSt), WhCb.filter(F.a == "all"))
async def all_products(callback: CallbackQuery, t: Dict[str, str], state: FSMContext,
                       warehouse: WarehouseService) -> None:
    """📋 Hamma mahsulotlar: alifbo tartibida, takrorsiz."""
    try:
        names = {normalize(p.name): p.name for p in await warehouse.catalog()}
    except Exception:
        logger.exception("Katalogni o'qib bo'lmadi")
        await callback.answer(t["error"], show_alert=True)
        return
    ordered = sorted(names.values(), key=lambda n: localize_product_name(n, _lang(t)).casefold())
    await state.set_state(WhSt.search)
    await state.update_data(opts=ordered, cat=None, view="pick")
    await callback.answer()
    await _show_products_page(callback.message, t, state, warehouse, 0)


@router.callback_query(StateFilter(WhSt), WhCb.filter(F.a == "cat"))
async def pick_category(callback: CallbackQuery, callback_data: WhCb, t: Dict[str, str], state: FSMContext,
                        warehouse: WarehouseService) -> None:
    data = await state.get_data()
    cats = data.get("cats", [])
    if callback_data.i >= len(cats):
        await callback.answer(t["wh_expired"], show_alert=True)
        return
    if cats[callback_data.i] == kromka.CATEGORY and data.get("flow") in (FLOW_IN, FLOW_OUT):
        await callback.answer()
        await _krm_sizes(callback.message, t, state, edit=True, warehouse=warehouse)
        return
    try:
        names = [p.name for p in await warehouse.products_in(cats[callback_data.i])]
    except Exception:
        logger.exception("Katalogni o'qib bo'lmadi")
        await callback.answer(t["error"], show_alert=True)
        return
    await state.update_data(opts=names, cat=callback_data.i, view="pick")
    await callback.answer()
    if not names:                     # yangi (bo'sh) kategoriya: mahsulot qo'shish taklif qilinadi
        flow = (await state.get_data()).get("flow", FLOW_IN)
        await state.update_data(q="", np_cat_hint=cats[callback_data.i])
        await _show(callback.message, t["wh_cat_empty"].format(cat=escape(cat_label(cats[callback_data.i], _lang(t)))),
                    kb.search_kb(t, [], flow in (FLOW_IN, FLOW_OUT) and not data.get("lite")), True)
        return
    await _show_products_page(callback.message, t, state, warehouse, 0)


@router.callback_query(StateFilter(WhSt), WhCb.filter(F.a == "pg"))
async def products_page(callback: CallbackQuery, callback_data: WhCb, t: Dict[str, str], state: FSMContext,
                        warehouse: WarehouseService) -> None:
    await _show_products_page(callback.message, t, state, warehouse, callback_data.i)
    await callback.answer()


@router.message(WhSt.search, F.text)
async def search_text(message: Message, t: Dict[str, str], state: FSMContext,
                      warehouse: WarehouseService) -> None:
    query = clean_text(message.text, 60)
    if not query:
        return
    data = await state.get_data()
    flow = data.get("flow", FLOW_IN)
    if len(query.replace(" ", "")) < 2:                     # 1 harf — qidirib bo'lmaydi: qanday qidirishni tushuntiramiz
        await message.answer(t["wh_search_short"], reply_markup=kb.short_search_kb(t))
        return
    if flow in (FLOW_IN, FLOW_OUT) and kromka.is_kromka(query):
        # kromka faqat o'lcham -> mavjud rang tugmalari orqali (erkin nom bilan kiritilmaydi)
        await state.update_data(q=query, view="pick", np_cat_hint=None)
        await _krm_route(message, t, state, warehouse, query, edit=False)
        return
    try:
        names = [p.name for p in await warehouse.catalog()]
    except Exception:
        logger.exception("Katalogni o'qib bo'lmadi")
        await message.answer(t["error"])
        return
    await state.update_data(q=query, view="pick", np_cat_hint=None)

    # uch yozuvda: kanonik (rus), o'zbek lotin va kirill ko'rinishi — kanonik nomga qaytadi
    exact, hits = PQ.lookup(query, names)            # 🧹 «Mix mahsuloti», «Salaska 50dan», «16 lik»
    allow_new = flow in (FLOW_IN, FLOW_OUT) and not data.get("lite")
    if not exact and not hits and flow in (FLOW_IN, FLOW_OUT):
        found = await _phrase(warehouse, flow, query, names)          # «Samadga 2 pachka skoba»
        if found is not None:
            exact, hits, query, known = found
            await state.update_data(q=query, pre={**(data.get("pre") or {}), **known})
            if flow != FLOW_IN and not exact and not hits:
                hits = PQ.similar(query, names, limit=3)
    from app.services.credit_inflow import is_exact
    if exact or (len(hits) == 1 and (flow != FLOW_IN or is_exact(query, hits[0]))):   # aniq mos — to'g'ri miqdorga
        name = exact or hits[0]
        await state.update_data(opts=[name], alt_new=None if exact or flow != FLOW_IN else PQ.new_name(query) or query)
        await _pick(message, t, state, warehouse, name, edit=False)
        return
    if hits:
        hits = hits[:8]
        text = t["wh_results"].format(query=escape(query))
    else:
        hits = PQ.similar(query, names, limit=3)
        query = PQ.new_name(query) or query              # ➕ yangi mahsulot toza nom bilan
        await state.update_data(q=query)
        if not hits and flow == FLOW_IN and allow_new:
            await _start_new(message, t, state, warehouse, query, edit=False)      # 🆕 bir qadamda qo'shib kirim
            return
        if not hits and allow_new:
            # hech narsa topilmadi: shu nom bilan darhol yangi mahsulot qo'shishni taklif qilamiz
            await state.update_data(opts=[])
            await message.answer(t["wh_nf_add"].format(query=escape(query)), reply_markup=kb.not_found_kb(t, query))
            return
        text = (t["wh_did_you_mean"] if hits else t["wh_not_found"]).format(query=escape(query))
    await state.update_data(opts=hits)
    await message.answer(text, reply_markup=kb.search_kb(t, await _labels(t, warehouse, data, hits), allow_new and (flow == FLOW_IN or not hits), query))


# ---------------- bitta gapda: «Samadga 2 pachka skoba», «Mobaksdan 5 ta petlya» ----------------
BOX_WORDS = ("pachka", "karobka", "quti", "upakovka", "пачка", "пачки", "пачек", "коробка", "коробки", "каробка", "қути",
             "упаковка", "упаковки", "уп", "blok", "блок")
_UNIT_WORDS = BOX_WORDS + ("ta", "dona", "донa", "дона", "та", "шт", "штук", "штуки", "kg", "кг", "kilo", "кило", "metr",
                           "метр", "метров", "m", "м", "litr", "литр", "л", "l", "rulon", "рулон", "qop", "қоп", "list",
                           "лист", "juft", "пара")
_DONE_WORDS = re.compile(r"\b(berdim|berildi|berdik|chiqdi|chiqim|oldi|olib\s+ketdi|ketdi|kirim|keldi|oldik|oldim|olindi|"
                         r"бердим|берилди|чиқим|олди|кирим|келди|олдик|приход|расход|пришло|выдал\w*|взял\w*)\b", re.I)
_NUM_WORD = re.compile(r"\d+(?:[.,]\d+)?")
_TO, _FROM = ("ga", "ka", "qa", "га", "ка", "қа"), ("dan", "дан")


_PRICE_TAIL = re.compile(r"\s+(\d{3,}(?:[ .,]\d{3})*)\s*(?:so.?m\w*|сўм\w*|сум\w*|uzs)?(?:\s*(?:dan|дан))?\s*$", re.I)


async def _phrase(warehouse: WarehouseService, flow: str, text: str, names: List[str]):
    """`_phrase_core` + ➕ Kirimda oxiridagi 1 birlik narxi: «Mobaksdan 10 ta petlya 5000» (aynan yozilgan summa).
    Avval to'liq matn sinaladi — raqami bor tovar nomi narx deb olinmaydi."""
    found = await _phrase_core(warehouse, flow, text, names)
    m = _PRICE_TAIL.search(text) if flow == FLOW_IN and not (found and (found[0] or found[1])) else None
    p = money_input.parse_uzs(m.group(1)) if m else None
    if p is None or p.status != money_input.OK:
        return found
    cut = await _phrase_core(warehouse, flow, text[:m.start()], names)
    if cut is None or not cut[3].get("qty"):
        return found
    return cut[0], cut[1], cut[2], {**cut[3], "price": float(p.amount)}


async def _phrase_core(warehouse: WarehouseService, flow: str, text: str, names: List[str]):
    """(aniq mos nom, nomzodlar, tovar so'zi, {qty, unit, who}) yoki None — matnda miqdor ham, ism ham yo'q."""
    words = _DONE_WORDS.sub(" ", text).split()
    known: Dict[str, Any] = {}
    ends = _TO if flow == FLOW_OUT else _FROM
    shop = 2 if len(words) > 2 and re.match(r"(do.?kon|дўкон|докон|магазин)", words[1], re.I) else 1
    if len(words) > shop and words[shop - 1].casefold().endswith(ends):
        try:
            from app.services.arrival_debt import tracked_store
            who = await tracked_store(getattr(warehouse, "debts", None), re.sub(r"(dan|дан)$", "", words[0], flags=re.I)) \
                if flow == FLOW_IN else ""
            if not who:
                who, _similar = await warehouse.resolve_name(_who_kind(flow), " ".join(words[:shop]))
        except Exception:
            logger.exception("Ismni aniqlab bo'lmadi")
            who = None
        if who:
            known["who"], words = who, words[shop:]
    spots = [i for i, w in enumerate(words) if _NUM_WORD.fullmatch(w) and parse_number(w)]

    def unit_at(i: int) -> str:
        w = words[i + 1].strip(".,").casefold() if i + 1 < len(words) else ""
        return w if w in _UNIT_WORDS else ""
    spots.sort(key=lambda i: (not unit_at(i), i))               # «2 pachka» — «F 15» dan oldin
    best = None
    for i in spots or [None]:
        unit = unit_at(i) if i is not None else ""
        rest = " ".join(words if i is None else words[:i] + words[i + (2 if unit else 1):])
        if len(rest.replace(" ", "")) < 2:
            continue
        found = {**known, **({"qty": parse_number(words[i]), "unit": unit} if i is not None else {})}
        exact, hits = PQ.lookup(rest, names)
        if exact or hits:
            return exact, hits, rest, found
        best = best or (None, [], rest, found)
    return best if best and best[3] else None


# ---------------- 🆕 katalogda yo'q tovar: bir qadamda qo'shish + kirim ----------------
async def _start_new(target: Message, t: Dict[str, str], state: FSMContext, warehouse: WarehouseService, name: str,
                     edit: bool) -> None:
    name = clean_text(name, 100)
    name = name[:1].upper() + name[1:]                       # «zanjir» -> «Zanjir»
    pre = dict((await state.get_data()).get("pre") or {})
    cur = {"name": name, "unit": "", "pack": 1.0, "stock": 0.0, "mode": "unit", "new": True, "purpose": ""}
    if pre.get("unit"):
        try:
            cur["unit"] = await warehouse.canonical_unit(pre["unit"]) or ""       # «5 kg qum» — o'lchov aytilgan
        except Exception:
            logger.exception("Birlikni aniqlab bo'lmadi")
    if pre.get("qty"):
        cur["qty_in"] = float(pre["qty"])
        _fill_qty(cur)
    pre.pop("qty", None)
    pre.pop("unit", None)
    await state.update_data(cur=cur, pre=pre, view="item", fix_i=None, alt_new=None)
    await _next(target, t, state, warehouse, edit)


async def _ask_new_unit(target: Message, t: Dict[str, str], state: FSMContext, warehouse: WarehouseService,
                        edit: bool) -> None:
    try:
        units = await warehouse.units()
    except Exception:
        logger.exception("O'lchov birliklarini o'qib bo'lmadi")
        units = list(UNITS)
    await state.update_data(nu_opts=units[:12])
    await state.set_state(WhSt.new_unit)
    name = (await state.get_data())["cur"]["name"]
    await _show(target, t["wh_new_unit"].format(name=escape(name)),
                kb.new_unit_kb(t, [localize_unit(u, _lang(t)) for u in units[:12]]), edit)


async def _set_new_unit(target: Message, t: Dict[str, str], state: FSMContext, warehouse: WarehouseService, unit: str,
                        edit: bool) -> None:
    cur = dict((await state.get_data()).get("cur") or {})
    cur["unit"] = unit
    await state.update_data(cur=cur)
    await _next(target, t, state, warehouse, edit)


@router.callback_query(WhSt.new_unit, WhCb.filter(F.a == "nu"))
async def new_unit_pick(callback: CallbackQuery, callback_data: WhCb, t: Dict[str, str], state: FSMContext,
                        warehouse: WarehouseService) -> None:
    units = (await state.get_data()).get("nu_opts") or []
    if callback_data.i >= len(units):
        await callback.answer(t["wh_expired"], show_alert=True)
        return
    await callback.answer()
    await _set_new_unit(callback.message, t, state, warehouse, units[callback_data.i], edit=True)


@router.message(WhSt.new_unit, F.text)
async def new_unit_text(message: Message, t: Dict[str, str], state: FSMContext, warehouse: WarehouseService) -> None:
    unit = clean_text(message.text, 15)
    if not unit or parse_number(unit) is not None:
        await _ask_new_unit(message, t, state, warehouse, edit=False)
        return
    await _set_new_unit(message, t, state, warehouse, await warehouse.canonical_unit(unit) or unit, edit=False)


@router.callback_query(StateFilter(WhSt), WhCb.filter(F.a == "p"))
async def pick_product(callback: CallbackQuery, callback_data: WhCb, t: Dict[str, str], state: FSMContext,
                       warehouse: WarehouseService) -> None:
    opts = (await state.get_data()).get("opts", [])
    if callback_data.i >= len(opts):
        await callback.answer(t["wh_expired"], show_alert=True)
        return
    await callback.answer()
    await _pick(callback.message, t, state, warehouse, opts[callback_data.i], edit=True)


async def _pick(target: Message, t: Dict[str, str], state: FSMContext, warehouse: WarehouseService,
                name: str, edit: bool) -> None:
    try:
        product = await warehouse.product(name)
    except Exception:
        logger.exception("Katalogni o'qib bo'lmadi")
        await target.answer(t["error"])
        return
    if product is None:
        await target.answer(t["wh_not_in_catalog"])
        return
    data = await state.get_data()
    flow = data.get("flow", FLOW_IN)
    if flow == FLOW_REN:
        await _show_edit_card(target, t, state, warehouse, product.name, edit)
    elif flow == FLOW_DEL:
        await state.update_data(act={"kind": "del", "name": product.name}, view="item")
        await state.set_state(WhSt.confirm)
        await _show(target, t["wh_del_confirm2"].format(name=pn(t, product.name)),
                    kb.confirm_kb(t, t["wh_btn_yes_delete"]), edit)
    elif flow == FLOW_ADJ:
        await _ask_adj(target, t, state, await warehouse.product(product.name, force=True) or product, edit)
    elif flow == FLOW_CARD:
        await state.update_data(lookup=[product.name], view="item")
        await _show(target, card_text(t, product), kb.lookup_kb(t, 0), edit)
    else:
        await _start_item(target, t, state, warehouse, product, edit)


def card_text(t: Dict[str, str], p: Product) -> str:
    """📦 Mahsulot kartasi (qoldiq, norma, o'rtacha narx)."""
    return t["wh_lookup_card"].format(
        name=pn(t, p.name), cat=escape(cat_label(p.category, _lang(t)) if p.category else "—"), stock=_n(p.stock),
        unit=pu(t, p.unit), min=_n(p.min_stock), price=_n(p.avg_price), low=" ⚠️" if p.is_low else "")


async def _start_item(target: Message, t: Dict[str, str], state: FSMContext, warehouse: WarehouseService,
                      product: Product, edit: bool) -> None:
    data = await state.get_data()
    pre = dict(data.get("pre") or {})
    qty, unit = pre.pop("qty", None), pre.pop("unit", "")
    cur = {"name": product.name, "unit": product.unit, "pack": product.pack, "stock": product.stock,
           "mode": "unit", "purpose": ""}
    if qty and unit in BOX_WORDS and product.pack > 1:
        cur["mode"] = "pack"                                 # «2 pachka skoba»: katalogda pachkada nechta — ma'lum
    await state.update_data(cur=cur, view="item", pre=pre, fix_i=None)
    if data.get("flow") == FLOW_OUT and _available(data, cur) <= 0:
        await _zero_stock(target, t, state, cur, edit)
        return
    if qty:
        await _qty_value(target, t, state, warehouse, float(qty), edit)
        return
    await _next(target, t, state, warehouse, edit)


async def _zero_stock(target: Message, t: Dict[str, str], state: FSMContext, cur: Dict[str, Any], edit: bool) -> None:
    await state.set_state(WhSt.search)
    await state.update_data(view="pick")
    data = await state.get_data()
    await _show(target, t["wh_out_zero"].format(name=pn(t, cur["name"]), unit=pu(t, cur["unit"]), stock=_n(0)),
                kb.zero_stock_kb(t, to_inflow=not data.get("lite")), edit)


async def _next(target: Message, t: Dict[str, str], state: FSMContext, warehouse: WarehouseService,
                edit: bool) -> None:
    """Keyingi NOMA'LUM savol; hammasi ma'lum bo'lsa — tasdiqlash kartasi."""
    data = await state.get_data()
    cur = dict(data["cur"])
    if cur.get("new") and not cur.get("unit"):
        await _ask_new_unit(target, t, state, warehouse, edit)
        return
    if not cur.get("qty"):
        await _ask_qty(target, t, state, edit)
        return
    if "who" not in cur:
        known = (data.get("pre") or {}).get("who") if data.get("fix_i") is None else None
        if not known:
            await _ask_who(target, t, state, warehouse, edit)
            return
        cur["who"] = known
        await state.update_data(cur=cur)
    said = (data.get("pre") or {}).get("price") if data.get("fix_i") is None and cur.get("mode") != "pack" else None
    if said and data.get("flow", FLOW_IN) == FLOW_IN and "price" not in cur:
        cur["price"] = said
        await state.update_data(cur=cur, pre={k: v for k, v in data["pre"].items() if k != "price"})
    if data.get("flow", FLOW_IN) == FLOW_IN and "price" not in cur:
        await _ask_price(target, t, state, warehouse, edit)
        return
    await _add_to_cart(target, t, state, edit, warehouse)


def _fill_qty(cur: Dict[str, Any]) -> None:
    """Karobka -> asosiy birlik: Количество = karobka × pack."""
    pack = float(cur.get("pack") or 1) if cur.get("mode") == "pack" else 1.0
    cur["qty"] = cur["qty_in"] * pack
    cur["boxes"] = cur["qty_in"] if cur.get("mode") == "pack" else None


def _chips(cur: Dict[str, Any], limit: Optional[float]) -> List[float]:
    """Miqdor uchun tayyor sonlar: mayda (dona / kg / metr) yoki yirik (pachka, rulon ...) birlikka qarab."""
    unit = normalize(str(cur.get("unit") or "")).strip(" .")
    small = cur.get("mode") != "pack" and unit in {normalize(u) for u in ("шт", "dona", "штук", "кг", "kg", "м", "метр",
                                                                           "metr", "пог.м", "гр")}
    base = (5, 10, 25, 50, 100) if small else (1, 2, 5, 10, 20, 50)
    if limit is None:
        return [float(x) for x in base]
    fit = [float(x) for x in base if x <= limit + 1e-9]
    return fit or [float(x) for x in (1, 2, 3) if x <= limit + 1e-9]


async def _ask_qty(target: Message, t: Dict[str, str], state: FSMContext, edit: bool) -> None:
    data = await state.get_data()
    cur = data["cur"]
    out, boxed = data.get("flow") == FLOW_OUT, cur.get("mode") == "pack"
    unit, pack = t["wh_unit_box"] if boxed else cur["unit"], float(cur.get("pack") or 1)
    await state.set_state(WhSt.qty)
    left = _available(data, cur) if out else float(cur.get("stock") or 0)   # kartada oldin olingani ham hisobda
    key = "wh_qty_new" if cur.get("new") else "wh_qty_prompt_out" if out else "wh_qty_prompt_in"
    text = f"{_title(t, data.get('flow', FLOW_IN))}\n\n" + t[key].format(
        name=pn(t, cur["name"]), stock=_n(left), unit=pu(t, unit), base_unit=pu(t, cur["unit"]))
    chips = _chips(cur, (left / pack if boxed else left) if out else None)
    lang_unit = localize_unit(cur["unit"], _lang(t))
    toggle = None
    if pack > 1:
        toggle = (t["wh_btn_to_unit"].format(unit=lang_unit), "unit") if boxed else \
                 (t["wh_btn_to_box"].format(pack=_n(pack), unit=lang_unit), "pack")
    await _show(target, text, kb.qty_kb(t, [_n(c) for c in chips], toggle,
                                        change_pack=None if out or cur.get("new") else _n(pack),
                                        add_new=data.get("alt_new") or ""), edit)


@router.callback_query(WhSt.qty, WhCb.filter(F.a == "mode"))
async def choose_mode(callback: CallbackQuery, callback_data: WhCb, t: Dict[str, str],
                      state: FSMContext) -> None:
    """📦 Karobkalab <-> 🔹 Donalab: shu ekranning o'zida."""
    data = await state.get_data()
    cur = dict(data.get("cur") or {})
    if not cur:
        await callback.answer(t["wh_expired"], show_alert=True)
        return
    cur["mode"] = "pack" if callback_data.k == "pack" else "unit"
    await state.update_data(cur=cur)
    await _ask_qty(callback.message, t, state, edit=True)
    await callback.answer()


@router.callback_query(WhSt.qty, WhCb.filter(F.a == "q"))
async def qty_chip(callback: CallbackQuery, callback_data: WhCb, t: Dict[str, str], state: FSMContext,
                   warehouse: WarehouseService) -> None:
    if not (await state.get_data()).get("cur") or callback_data.i <= 0:
        await callback.answer(t["wh_expired"], show_alert=True)
        return
    await callback.answer()
    await _qty_value(callback.message, t, state, warehouse, float(callback_data.i), edit=True)


@router.message(WhSt.qty, F.text)
async def enter_qty(message: Message, t: Dict[str, str], state: FSMContext,
                    warehouse: WarehouseService) -> None:
    value = parse_number(message.text)
    cur = (await state.get_data())["cur"]
    error = _number_error(t, message.text, value, "qty", unit=cur.get("unit", ""))
    if error:
        await message.answer(error, reply_markup=kb.cancel_kb(t))
        return
    await _qty_value(message, t, state, warehouse, value, edit=False)


async def _qty_value(target: Message, t: Dict[str, str], state: FSMContext, warehouse: WarehouseService,
                     value: float, edit: bool) -> None:
    data = await state.get_data()
    cur = dict(data["cur"])
    cur["qty_in"] = value
    _fill_qty(cur)
    if data.get("flow") == FLOW_OUT:
        avail = _available(data, cur)
        if cur["qty"] > avail + 1e-9:
            # omborda bunchalik yo'q: "borini chiqim qilish" yoki "boshqa son"
            qty = cur.pop("qty")
            await state.update_data(cur=cur)
            await state.set_state(WhSt.over)
            if avail <= 0:
                await _zero_stock(target, t, state, cur, edit)
                return
            await _show(target, t["wh_out_over"].format(avail=_n(avail), qty=_n(qty), unit=pu(t, cur["unit"]),
                                                        name=pn(t, cur["name"])),
                        kb.over_stock_kb(t, _n(avail), cur["unit"]), edit)
            return
    await state.update_data(cur=cur)
    await _next(target, t, state, warehouse, edit)


async def _ask_price(target: Message, t: Dict[str, str], state: FSMContext, warehouse: WarehouseService,
                     edit: bool) -> None:
    cur = dict((await state.get_data())["cur"])
    try:
        last = await warehouse.last_price(cur["name"])
    except Exception:
        logger.exception("Oxirgi narxni o'qib bo'lmadi")
        last = None
    if last and cur.get("mode") == "pack":
        last = last * cur["pack"]
    cur["last_price"] = last
    await state.update_data(cur=cur)
    await state.set_state(WhSt.price)
    unit = t["wh_unit_box"] if cur.get("mode") == "pack" else cur["unit"]
    await _show(target, f"{_title(t, FLOW_IN)}\n📦 {pn(t, cur['name'])} — {_n(cur['qty'])} {pu(t, cur['unit'])}\n\n"
                + t["wh_price_prompt"].format(unit=pu(t, unit)),
                kb.price_kb(t, _n(last) if last else None), edit)


async def _set_price(target: Message, t: Dict[str, str], state: FSMContext, warehouse: WarehouseService,
                     price_in: Optional[float], edit: bool) -> None:
    """price_in=None: narxsiz (jadvalda narx bo'sh, qator sariq). Karobka narxi — 1 birlik narxiga aylantiriladi."""
    cur = dict((await state.get_data())["cur"])
    pack = cur["pack"] if cur.get("mode") == "pack" else 1
    cur["price"] = price_in / pack if price_in else None
    await state.update_data(cur=cur)
    await _next(target, t, state, warehouse, edit)


@router.message(WhSt.price, F.text)
async def enter_price(message: Message, t: Dict[str, str], state: FSMContext,
                      warehouse: WarehouseService) -> None:
    await _price_in_value(message, t, state, warehouse, money_input.parse_uzs(message.text))


async def _price_in_value(message: Message, t: Dict[str, str], state: FSMContext, warehouse: WarehouseService,
                          p: "money_input.MoneyParse") -> None:
    value = money_input.legacy_value(p)
    error = _number_error(t, p.raw, value, "price")
    if error:
        await message.answer(error, reply_markup=kb.cancel_kb(t))
        return
    await _set_price(message, t, state, warehouse, value, edit=False)


@router.callback_query(WhSt.price, WhCb.filter(F.a == "pl"))
async def price_later(callback: CallbackQuery, t: Dict[str, str], state: FSMContext,
                      warehouse: WarehouseService) -> None:
    if not (await state.get_data()).get("cur"):
        await callback.answer(t["wh_expired"], show_alert=True)
        return
    await callback.answer(t["wh_price_later_toast"])
    await _set_price(callback.message, t, state, warehouse, None, edit=True)


@router.callback_query(WhSt.price, WhCb.filter(F.a == "lp"))
async def last_price(callback: CallbackQuery, t: Dict[str, str], state: FSMContext,
                     warehouse: WarehouseService) -> None:
    cur = (await state.get_data()).get("cur") or {}
    if not cur.get("last_price"):
        await callback.answer(t["wh_expired"], show_alert=True)
        return
    await callback.answer()
    await _set_price(callback.message, t, state, warehouse, float(cur["last_price"]), edit=True)


async def _ask_who(target: Message, t: Dict[str, str], state: FSMContext, warehouse: WarehouseService,
                   edit: bool) -> None:
    data = await state.get_data()
    flow = data.get("flow", FLOW_IN)
    kind = _who_kind(flow)
    limit = 6 if kind == SUPPLIER else 12
    cur = data.get("cur") or {}
    if data.get("new_store"):
        await state.update_data(new_store=False)
    try:
        top = await warehouse.top_names(kind, limit=limit)
        last = await warehouse.last_supplier(cur.get("name", "")) if kind == SUPPLIER else None
    except Exception:
        logger.exception("Справочник ni o'qib bo'lmadi")
        top, last = [], None
    if kind == SUPPLIER:                                     # qarz daftaridagi do'konlar ham 1 bosishda
        try:
            debts = getattr(warehouse, "debts", None)
            known = await (debts.ordered_stores() if hasattr(debts, "ordered_stores") else debts.stores())
            top = top[:4] + [s for s in known if not is_food(s)]
        except Exception:
            logger.debug("Do'konlar ro'yxatini o'qib bo'lmadi", exc_info=True)
        limit = 24                                           # hamma do'kon — yangi qo'shilgani ham 1 bosishda
    # shu kartada oxirgi tanlangani, so'ng shu tovar oxirgi marta kelgan do'kon birinchi turadi
    recent = [it["who"] for it in reversed(data.get("cart", [])) if it.get("who") and not is_no_store(it["who"])]
    names = list({n.casefold(): n for n in reversed(recent + ([last] if last else []) + top)}.values())[::-1][:limit]
    await state.update_data(who_opts=names)
    await state.set_state(WhSt.who)
    prompt = t["wh_supplier_prompt"] if kind == SUPPLIER else t["wh_recipient_prompt"]
    new_label = t["wh_btn_new_supplier"] if kind == SUPPLIER else t["wh_btn_new_recipient"]
    head = f"{_title(t, flow)}\n📦 {pn(t, cur['name'])} — {_n(cur.get('qty'))} {pu(t, cur['unit'])}\n\n" if cur else ""
    await _show(target, head + prompt, kb.who_kb(t, names, new_label, stores=kind == SUPPLIER), edit)


@router.callback_query(WhSt.who, WhCb.filter(F.a.in_({"nostore", "wholater"})))
async def no_store(callback: CallbackQuery, callback_data: WhCb, t: Dict[str, str], state: FSMContext,
                   warehouse: WarehouseService) -> None:
    """💵 Naqd (do'konsiz) — qarz ochilmaydi; ⏭ Keyinroq — do'kon ustuni bo'sh qoladi."""
    data = await state.get_data()
    if data.get("flow") != FLOW_IN or not data.get("cur"):
        await callback.answer(t["wh_expired"], show_alert=True)
        return
    await callback.answer()
    await _set_who(callback.message, t, state, warehouse, NO_STORE if callback_data.a == "nostore" else "", edit=True)


@router.callback_query(WhSt.who, WhCb.filter(F.a == "whonew"))
async def who_new(callback: CallbackQuery, t: Dict[str, str], state: FSMContext) -> None:
    flow = (await state.get_data()).get("flow", FLOW_IN)
    if _who_kind(flow) == SUPPLIER:
        await state.update_data(new_store=True)
        markup = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text=t["pc_btn_back"], callback_data=WhCb(a="whoback").pack()),
            InlineKeyboardButton(text=t["wh_btn_cancel"], callback_data=WhCb(a="cancel").pack())]])
        await _show(callback.message, t["st_new_prompt"], markup, True)
    else:
        await _show(callback.message, t["wh_who_text_recipient"], kb.cancel_kb(t), True)
    await callback.answer()


@router.callback_query(WhSt.who, WhCb.filter(F.a == "whoback"))
async def who_back(callback: CallbackQuery, t: Dict[str, str], state: FSMContext,
                   warehouse: WarehouseService) -> None:
    await callback.answer()
    await _ask_who(callback.message, t, state, warehouse, edit=True)


@router.callback_query(WhSt.who, WhCb.filter(F.a == "who"))
async def who_pick(callback: CallbackQuery, callback_data: WhCb, t: Dict[str, str], state: FSMContext,
                   warehouse: WarehouseService) -> None:
    names = (await state.get_data()).get("who_opts", [])
    if callback_data.i >= len(names):
        await callback.answer(t["wh_expired"], show_alert=True)
        return
    await callback.answer()
    await _set_who(callback.message, t, state, warehouse, names[callback_data.i], edit=True)


@router.message(WhSt.who, F.text)
async def who_text(message: Message, t: Dict[str, str], state: FSMContext,
                   warehouse: WarehouseService) -> None:
    name = clean_text(message.text, 60)
    if not name:
        return
    data = await state.get_data()
    flow = data.get("flow", FLOW_IN)
    if flow == FLOW_IN and is_no_store(name):
        await _set_who(message, t, state, warehouse, NO_STORE, edit=False)
        return
    debts = getattr(warehouse, "debts", None)
    if data.get("new_store") and hasattr(debts, "create_store"):      # «➕ Yangi do'kon» dan keyin
        name, existed = await debts.create_store(message.text)
        if not name:
            await message.answer(t["st_new_bad"])
            return
        await state.update_data(new_store=False)
        if existed:
            await message.answer(t["st_new_exists"].format(store=escape(name)))
        await _set_who(message, t, state, warehouse, name, edit=False)
        return
    try:
        from app.services.arrival_debt import tracked_store
        known = await tracked_store(getattr(warehouse, "debts", None), name) if flow == FLOW_IN else ""   # «Mobaks»
        canon, similar = (known, []) if known else \
            await warehouse.resolve_name(_who_kind(flow), name)                  # «Samadga» -> «Самад Уста»
    except Exception:
        logger.exception("Nomni Справочник bilan solishtirib bo'lmadi")
        canon, similar = None, []
    if canon:
        await _set_who(message, t, state, warehouse, canon, edit=False)
        return
    # mos nom yo'q: o'xshashlar tugma bo'lib chiqadi + «🆕 yangi» faqat aniq tasdiq bilan
    await state.update_data(who_opts=similar[:5] + [name], who_new=name)
    await _show(message, t["wh_who_confirm_new"].format(name=escape(name)),
                kb.who_confirm_kb(t, similar[:5], name), False)


async def _set_who(target: Message, t: Dict[str, str], state: FSMContext, warehouse: WarehouseService,
                   name: str, edit: bool) -> None:
    data = await state.get_data()
    flow = data.get("flow", FLOW_IN)
    cur = dict(data["cur"])
    cur["who"] = name
    await state.update_data(cur=cur)
    if name and not is_no_store(name):
        await warehouse.remember_name(_who_kind(flow), name)      # yangi bo'lsa Справочник ga qo'shiladi
    await _next(target, t, state, warehouse, edit)


async def _ask_purpose(target: Message, t: Dict[str, str], state: FSMContext, edit: bool) -> None:
    data = await state.get_data()
    recent: List[str] = []
    for it in reversed(data.get("cart", [])):
        p = it.get("purpose")
        if p and p not in recent:
            recent.append(p)
    await state.update_data(pur_opts=recent[:4])
    await state.set_state(WhSt.purpose)
    await _show(target, t["wh_purpose_prompt"], kb.purpose_kb(t, recent[:4]), edit)


@router.message(WhSt.purpose, F.text)
async def purpose_text(message: Message, t: Dict[str, str], state: FSMContext, warehouse=None) -> None:
    await _set_purpose(message, t, state, clean_text(message.text, 120), edit=False, warehouse=warehouse)


@router.callback_query(WhSt.purpose, WhCb.filter(F.a.in_({"skip", "pur"})))
async def purpose_button(callback: CallbackQuery, callback_data: WhCb, t: Dict[str, str],
                         state: FSMContext, warehouse=None) -> None:
    value = ""
    if callback_data.a == "pur":
        opts = (await state.get_data()).get("pur_opts", [])
        value = opts[callback_data.i] if callback_data.i < len(opts) else ""
    await callback.answer()
    await _set_purpose(callback.message, t, state, value, edit=True, warehouse=warehouse)


async def _set_purpose(target: Message, t: Dict[str, str], state: FSMContext, value: str, edit: bool,
                       warehouse=None) -> None:
    cur = dict((await state.get_data())["cur"])
    cur["purpose"] = value
    await state.update_data(cur=cur)
    await _add_to_cart(target, t, state, edit, warehouse)


async def _add_to_cart(target: Message, t: Dict[str, str], state: FSMContext, edit: bool, warehouse=None) -> None:
    data = await state.get_data()
    cur = data.get("cur")
    cart = list(data.get("cart", []))
    fix = data.get("fix_i")
    if cur and fix is not None and fix < len(cart):
        cart[fix] = cur                                      # ✏️ o'zgartirish: joyida almashadi
    elif cur:
        cart.append(cur)
    await state.update_data(cart=cart, cur=None, fix_i=None, alt_new=None)
    await _show_cart(target, t, state, edit, warehouse)


# ---------------- karta: ✏️ o'zgartirish va 📅 sana ----------------
@router.callback_query(StateFilter(WhSt), WhCb.filter(F.a.in_({"ch", "chi"})))
async def change_menu(callback: CallbackQuery, callback_data: WhCb, t: Dict[str, str], state: FSMContext) -> None:
    data = await state.get_data()
    cart = data.get("cart", [])
    if not cart or callback_data.i >= len(cart):
        await callback.answer(t["wh_expired"], show_alert=True)
        return
    await callback.answer()
    if callback_data.a == "ch" and len(cart) > 1:
        await _show(callback.message, t["wh_change_pick"], kb.change_pick_kb(t, loc_names(t, [it["name"] for it in cart])), True)
        return
    i = callback_data.i
    await _show(callback.message, t["wh_change_what"].format(name=pn(t, cart[i]["name"])),
                kb.change_kb(t, i, inflow=data.get("flow") == FLOW_IN), True)


@router.callback_query(StateFilter(WhSt), WhCb.filter(F.a == "chf"))
async def change_field(callback: CallbackQuery, callback_data: WhCb, t: Dict[str, str], state: FSMContext,
                       warehouse: WarehouseService) -> None:
    """Faqat tanlangan savol qayta so'raladi; qolgan javoblar saqlanadi."""
    cart = (await state.get_data()).get("cart", [])
    if callback_data.i >= len(cart):
        await callback.answer(t["wh_expired"], show_alert=True)
        return
    await callback.answer()
    cur = dict(cart[callback_data.i])
    for key in {"qty": ("qty", "qty_in", "boxes"), "who": ("who",), "price": ("price",)}.get(callback_data.k, ()):
        cur.pop(key, None)
    await state.update_data(cur=cur, fix_i=callback_data.i, view="item")
    if callback_data.k == "pur":
        await _ask_purpose(callback.message, t, state, edit=True)
        return
    await _next(callback.message, t, state, warehouse, edit=True)


@router.callback_query(StateFilter(WhSt), WhCb.filter(F.a == "dy"))
async def set_day(callback: CallbackQuery, callback_data: WhCb, t: Dict[str, str], state: FSMContext,
                  warehouse: WarehouseService) -> None:
    day = _today(warehouse) - timedelta(days=max(0, callback_data.i))
    await state.update_data(day=day.isoformat() if callback_data.i > 0 else None)
    await callback.answer()
    await _show_cart(callback.message, t, state, edit=True, warehouse=warehouse)


@router.callback_query(StateFilter(WhSt), WhCb.filter(F.a == "day"))
async def ask_day(callback: CallbackQuery, t: Dict[str, str], state: FSMContext, warehouse: WarehouseService) -> None:
    today = _today(warehouse)
    await state.set_state(WhSt.day)
    await state.update_data(view="item")
    await callback.answer()
    await _show(callback.message, t["wh_day_prompt"],
                kb.day_kb(t, [(n, (today - timedelta(days=n)).strftime("%d.%m")) for n in range(1, 8)]), True)


@router.message(WhSt.day, F.text)
async def day_text(message: Message, t: Dict[str, str], state: FSMContext, warehouse: WarehouseService) -> None:
    from app.utils.date_text import parse_day
    today = _today(warehouse)
    day = parse_day(message.text, today, entry=True)
    if day is None or day > today:
        await message.answer(t["wh_day_bad"], reply_markup=kb.cancel_kb(t))
        return
    await state.update_data(day=day.isoformat() if day != today else None)
    await _show_cart(message, t, state, edit=False, warehouse=warehouse)


# ---------------- savat ----------------
@router.callback_query(StateFilter(WhSt), WhCb.filter(F.a == "cart"))
async def back_to_cart(callback: CallbackQuery, t: Dict[str, str], state: FSMContext, warehouse=None) -> None:
    await _show_cart(callback.message, t, state, edit=True, warehouse=warehouse)
    await callback.answer()


@router.callback_query(StateFilter(WhSt), WhCb.filter(F.a == "rm"))
async def remove_menu(callback: CallbackQuery, t: Dict[str, str], state: FSMContext) -> None:
    cart = (await state.get_data()).get("cart", [])
    if not cart:
        await callback.answer(t["wh_cart_empty"], show_alert=True)
        return
    await _show(callback.message, t["wh_remove_prompt"], kb.remove_kb(t, [it["name"] for it in cart]), True)
    await callback.answer()


@router.callback_query(StateFilter(WhSt), WhCb.filter(F.a == "dl"))
async def remove_item(callback: CallbackQuery, callback_data: WhCb, t: Dict[str, str],
                      state: FSMContext, warehouse=None) -> None:
    cart = list((await state.get_data()).get("cart", []))
    if callback_data.i < len(cart):
        cart.pop(callback_data.i)
    await state.update_data(cart=cart)
    await _show_cart(callback.message, t, state, edit=True, warehouse=warehouse)
    await callback.answer()


async def _save_flow(data: Dict[str, Any], cart: List[Dict[str, Any]], flow: str, day: date, today: date, user: User,
                     warehouse: WarehouseService, callback: CallbackQuery) -> Any:
    """Savatni yozadi — bitta `operation_id` ostida (ikki marta bosilsa yozilmaydi, ↩️ bekor qilinadi)."""
    arrival = None
    async with undo.operation(data.get("op") or undo.new_id(), flow, user.id) as op:
        if flow == FLOW_IN:
            for it in cart:
                if it.get("new"):                        # 🆕 bir qadamda: avval katalogga, keyin kirim
                    from app.handlers.ai_confirm import _ensure_product
                    await _ensure_product(warehouse, it["name"], it["unit"], user)
            items = [InflowItem(name=it["name"], unit=it["unit"], qty=it["qty"], price=it.get("price"),
                                supplier=it.get("who") or "", boxes=it.get("boxes") or 0.0, pack=it["pack"])
                     for it in cart]
            from app.services import arrival_debt as AD
            kind, name, method = data["choice"]
            paid = kind == "paid"
            arrival = await AD.save(getattr(warehouse, "debts", None), warehouse, items,
                                    day, user.full_name,
                                    f"cart:{op.id}", cash=paid, force_credit=not paid,
                                    method=method if paid else "", payer=name if paid else "",
                                    party="" if paid else name)
            tab = warehouse.inflow_tab
            await _track_inflow(warehouse, arrival.items, arrival.rows)
        else:
            items = [OutflowItem(name=it["name"], unit=it["unit"], qty=it["qty"], purpose=it.get("purpose", ""),
                                 recipient=it["who"], stock_before=it.get("stock")) for it in cart]
            await (warehouse.save_outflow(items, day) if day != today else warehouse.save_outflow(items))
            tab = warehouse.outflow_tab
        op.result = (arrival, tab)
    return op


@router.callback_query(StateFilter(WhSt), WhCb.filter(F.a == "save"))
async def save_cart(callback: CallbackQuery, t: Dict[str, str], user: User, state: FSMContext,
                    warehouse: WarehouseService, flows: FlowsService, repo: UserRepository,
                    settings: Settings, bot: Bot) -> None:
    data = await state.get_data()
    cart = data.get("cart", [])
    flow = data.get("flow", FLOW_IN)
    if not cart or flow not in (FLOW_IN, FLOW_OUT):
        await callback.answer(t["wh_cart_empty"], show_alert=True)
        return
    if data.get("saving"):
        await callback.answer()
        return
    choice = data.get("choice")
    if flow == FLOW_IN and not choice:                    # «✅ Saqlash» eski kartadan: avval to'lov turi
        await callback.answer(t["pay_ask_status"], show_alert=True)
        await _show_cart(callback.message, t, state, edit=True, warehouse=warehouse)
        return
    if flow == FLOW_OUT:
        # ❌ yozishdan oldin YANGI (keshsiz) qoldiq: Sheets da qo'lda o'zgargan bo'lsa ham manfiy bo'lmasin
        try:
            fresh = {p.name: p for p in await warehouse.catalog(force=True)}
        except Exception:
            logger.exception("Katalogni o'qib bo'lmadi")
            await callback.answer(t["error"], show_alert=True)
            return
        need: Dict[str, float] = {}
        for it in cart:
            need[it["name"]] = need.get(it["name"], 0.0) + float(it["qty"])
        for name, qty in need.items():
            prod = fresh.get(name)
            if prod is not None and qty > prod.stock + 1e-9:
                await callback.answer()
                await callback.message.answer(t["neg_stock_block"].format(
                    product=pn(t, name), stock=_n(max(prod.stock, 0)), unit=pu(t, prod.unit), qty=_n(qty)),
                    reply_markup=kb.cart_kb(t, True))
                return
    arrival = None
    today = datetime.now(settings.timezone).date()
    day = min(_day(data, today), today)
    await state.update_data(saving=True)            # ikki marta bosilsa ikki marta yozilmasin
    await callback.answer("⏳")
    op = None
    try:
        op = await _save_flow(data, cart, flow, day, today, user, warehouse, callback)
        arrival, tab = op.result
    except undo.Duplicate:                               # 🔁 tugma ikki marta bosildi
        return
    except Exception:
        logger.exception("Savatni jadvalga yozib bo'lmadi")
        await state.update_data(saving=False)
        await callback.message.answer(t["wh_save_error"])
        return

    paid_line = ""
    if flow == FLOW_IN:
        kind, name, method = choice
        paid_line = PAY.paid_line(t, method, name) if kind == "paid" else PAY.credit_line(t, name)
    summary = _cart_text(t, flow, cart, paid_line, day, today)
    low = 0
    if flow == FLOW_OUT:
        try:
            low = len(await warehouse.low_stock([it["name"] for it in cart]))
        except Exception:
            logger.exception("Tanqisni tekshirib bo'lmadi")
    await state.clear()
    await state.update_data(ed_name=cart[-1]["name"])        # ✏️ Normani belgilash (yangi mahsulot)
    links = kb.saved_kb(t, flow, debt=bool(arrival is not None and arrival.debts) and has_permission(
        user.role, Permission.VIEW_DEBTS), low=low, norm=bool(cart[-1].get("new")) and has_permission(
        user.role, Permission.MANAGE_WAREHOUSE))
    await _show(callback.message, f"{t['wh_saved'].format(count=len(cart), tab=escape(tab))}\n\n{summary}",
                undo.with_undo(t, op, links), True)
    if arrival is not None:
        await _credit_result(callback.message, t, user, arrival, settings, bot, repo, day)

    # kunlik kirim/chiqim hisobi (flows_store) yangilanadi: shu kunning qatorlari qayta yoziladi
    try:
        if day != today:                                     # o'tgan kun: qatorlar surildi, qarz / hisob o'sha kunga
            from app.handlers.ai_confirm import _sync_days
            if flow == FLOW_IN:
                await _reconcile_unpriced(warehouse, await warehouse.unpriced())
            await _sync_days([day], flows, settings)
        else:
            await flows.commit(today)
    except Exception:
        logger.exception("flows_store ni yangilab bo'lmadi")

    if flow == FLOW_OUT:                                     # faqat qoldiq kamayganda (➖ Расход)
        await _send_low_alert(bot, repo, user, [it["name"] for it in cart], warehouse)


async def _credit_result(target: Message, t: Dict[str, str], user: User, arrival, settings: Settings, bot: Bot,
                         repo: UserRepository, day: Optional[date] = None) -> None:
    """💳 Kirim bilan birga yozilgan qarzlar: Boss xabari + javob va [💵 Naqd edi (qarz emas)] tugmasi."""
    from app.handlers.ai_confirm import arrival_report, was_cash_kb
    lines = await arrival_report(t, user, bot, repo, day or datetime.now(settings.timezone).date(), arrival)
    if lines:
        await target.answer("\n".join(lines),
                            reply_markup=was_cash_kb(t, [{"id": d.entry_id, "store": d.store} for d in arrival.debts]))
    if arrival.unpriced:
        await target.answer(t["wh_credit_unpriced"])


async def _send_low_alert(bot: Bot, repo: UserRepository, user: User, names: List[str], warehouse,
                          consumed: bool = True) -> None:
    """🚨 Qoldiq kamaygandan keyin DARHOL: skladchiga PDF, Admin ga tasdiq (xato bo'lsa ham chiqim saqlanadi)."""
    from app.services.stock_alerts import StockAlerts
    alerts = getattr(warehouse, "stock_alerts", None) or StockAlerts(bot, repo, None, warehouse=warehouse)
    await alerts.immediate(names, user, consumed=consumed)


# ---------------- bekor qilish ----------------
@router.callback_query(WhCb.filter(F.a == "cancel"))
async def cancel(callback: CallbackQuery, t: Dict[str, str], state: FSMContext, warehouse=None) -> None:
    data = await state.get_data()
    np = data.get("np") or {}
    ret = np.get("ret") if await state.get_state() in _NP_STATES else None
    if ret:
        # savatdan "Yangi mahsulot" ga o'tilgan edi: savatga qaytamiz
        await state.update_data(flow=ret, np=None)
    if data.get("cart") and data.get("view") != "cart":
        await _show_cart(callback.message, t, state, edit=True, warehouse=warehouse)
    else:
        await state.clear()
        await _show(callback.message, t["wh_cancelled"], None, True)
    await callback.answer()


# ---------------- 📦 yangi mahsulot ----------------
_NP_STATES = {WhSt.np_name.state, WhSt.np_cat.state, WhSt.np_unit.state, WhSt.np_pack.state,
              WhSt.np_min.state, WhSt.np_confirm.state}


@router.callback_query(StateFilter(WhSt), WhCb.filter(F.a == "new"))
async def new_from_search(callback: CallbackQuery, t: Dict[str, str], state: FSMContext,
                          warehouse: WarehouseService) -> None:
    data = await state.get_data()
    query = data.get("alt_new") or data.get("q") or ""
    if data.get("flow") == FLOW_IN and query and not kromka.is_kromka(query):
        await callback.answer()
        await _start_new(callback.message, t, state, warehouse, query, edit=True)
        return
    await state.update_data(np={"ret": data.get("flow")}, view="item")
    await callback.answer()
    if query:
        await _np_set_name(callback.message, t, state, warehouse, query, edit=True)
    else:
        await state.set_state(WhSt.np_name)
        await _show(callback.message, t["wh_np_name"], kb.cancel_kb(t), True)


@router.message(WhSt.np_name, F.text)
async def np_name(message: Message, t: Dict[str, str], state: FSMContext, warehouse: WarehouseService) -> None:
    await _np_set_name(message, t, state, warehouse, clean_text(message.text, 100), edit=False)


async def _np_update(state: FSMContext, **fields: Any) -> Dict[str, Any]:
    np = dict((await state.get_data()).get("np") or {})
    np.update(fields)
    await state.update_data(np=np)
    return np


async def _np_set_name(target: Message, t: Dict[str, str], state: FSMContext, warehouse: WarehouseService,
                       name: str, edit: bool) -> None:
    if not name:
        return
    np0 = (await state.get_data()).get("np") or {}
    if np0.get("ret") in (FLOW_IN, FLOW_OUT) and kromka.is_kromka(name) and not np0.get("krm"):
        await state.update_data(flow=np0["ret"], np=None)
        await _krm_route(target, t, state, warehouse, name, edit)
        return
    try:
        catalog = await warehouse.catalog(force=True)
        cats = await warehouse.all_categories()
    except Exception:
        logger.exception("Katalogni o'qib bo'lmadi")
        await target.answer(t["error"])
        return
    dup = exact_match(name, [p.name for p in catalog])
    if dup:
        await state.set_state(WhSt.np_name)
        await _show(target, t["wh_np_dup"].format(name=escape(dup)), kb.cancel_kb(t), edit)
        return
    await _np_update(state, name=name)
    try:
        units = await warehouse.units()                 # Справочник «Ед. изм.» (📏 O'lchov birliklari)
    except Exception:
        logger.exception("O'lchov birliklarini o'qib bo'lmadi")
        units = list(UNITS)
    await state.update_data(np_cats=cats, np_units=units)
    await state.set_state(WhSt.np_cat)
    # 🤖 aqlli tavsiya: avval katalogdagi o'xshash mahsulotlar, keyin kalit so'zlar lug'ati
    hint = (await state.get_data()).get("np_cat_hint")
    sug = hint or suggest_category(name, [(p.name, p.category) for p in catalog])
    if sug:
        sug = next((c for c in cats if cat_group(c) == cat_group(sug)), sug)
        await _np_update(state, sug=sug)
        await _show(target, t["wh_np_suggest"].format(name=escape(name), cat=escape(cat_label(sug, _lang(t)))),
                    kb.suggest_kb(t), edit)
        return
    await _np_ask_category(target, t, state, cats, edit)


async def _np_ask_category(target: Message, t: Dict[str, str], state: FSMContext, cats: List[str],
                           edit: bool) -> None:
    lang = _lang(t)
    hint = cat_examples(cats, lang)
    text = t["wh_np_cat_pick"] + (f"\n\n{hint}" if hint else "")
    await state.set_state(WhSt.np_cat)
    await _show(target, text, kb.np_category_kb(t, [cat_label(c, lang) for c in cats]), edit)


@router.callback_query(WhSt.np_cat, WhCb.filter(F.a == "sg"))
async def np_suggest_answer(callback: CallbackQuery, callback_data: WhCb, t: Dict[str, str],
                            state: FSMContext) -> None:
    data = await state.get_data()
    np = data.get("np") or {}
    await callback.answer()
    if callback_data.k == "yes" and np.get("sug"):
        await _np_update(state, cat=np["sug"])
        await _np_ask_unit(callback.message, t, state, edit=True)
        return
    await _np_ask_category(callback.message, t, state, data.get("np_cats", []), edit=True)


async def _np_ask_unit(target: Message, t: Dict[str, str], state: FSMContext, edit: bool) -> None:
    if ((await state.get_data()).get("np") or {}).get("cat") == kromka.CATEGORY:
        await _np_ask_pack(target, t, state, kromka.UNIT, edit)        # kromka — doim «рулон»
        return
    units = (await state.get_data()).get("np_units") or list(UNITS)
    await state.set_state(WhSt.np_unit)
    await _show(target, t["wh_np_unit"], kb.np_unit_kb(t, units), edit)


@router.callback_query(WhSt.np_cat, WhCb.filter(F.a == "ncat"))
async def np_cat_pick(callback: CallbackQuery, callback_data: WhCb, t: Dict[str, str], state: FSMContext) -> None:
    cats = (await state.get_data()).get("np_cats", [])
    if callback_data.i >= len(cats):
        await callback.answer(t["wh_expired"], show_alert=True)
        return
    await _np_update(state, cat=cats[callback_data.i])
    await _np_ask_unit(callback.message, t, state, edit=True)
    await callback.answer()


@router.message(WhSt.np_cat, F.text)
async def np_cat_text(message: Message, t: Dict[str, str], state: FSMContext,
                      warehouse: WarehouseService) -> None:
    cat = clean_text(message.text, 60)
    if not cat:
        return
    cats = (await state.get_data()).get("np_cats", [])
    lang = _lang(t)
    known = next((c for c in cats if c.casefold() == cat.casefold() or cat_label(c, lang).casefold() == cat.casefold()),
                 None)
    if known is None:
        await warehouse.add_category(cat)          # yozilgan yangi kategoriya umumiy ro'yxatga qo'shiladi
        known = cat
    await _np_update(state, cat=known)
    await _np_ask_unit(message, t, state, edit=False)


async def _np_ask_pack(target: Message, t: Dict[str, str], state: FSMContext, unit: str, edit: bool) -> None:
    await _np_update(state, unit=unit)
    await state.set_state(WhSt.np_pack)
    await _show(target, _pack_prompt(t, unit), kb.pack_kb(t, "pkv"), edit)


@router.callback_query(WhSt.np_unit, WhCb.filter(F.a == "unit"))
async def np_unit_pick(callback: CallbackQuery, callback_data: WhCb, t: Dict[str, str],
                       state: FSMContext) -> None:
    units = (await state.get_data()).get("np_units") or list(UNITS)
    unit = units[callback_data.i] if callback_data.i < len(units) else units[0]
    await _np_ask_pack(callback.message, t, state, unit, edit=True)
    await callback.answer()


@router.message(WhSt.np_unit, F.text)
async def np_unit_text(message: Message, t: Dict[str, str], state: FSMContext) -> None:
    unit = clean_text(message.text, 15)
    if unit:
        await _np_ask_pack(message, t, state, unit, edit=False)


async def _np_ask_min(target: Message, t: Dict[str, str], state: FSMContext, pack: float, edit: bool,
                      warehouse: Optional[WarehouseService] = None) -> None:
    np = await _np_update(state, pack=pack)
    await state.set_state(WhSt.np_min)
    sug = await _norm_suggestion(state, warehouse, np.get("unit", ""), np.get("cat", ""))
    await _show(target, _norm_prompt(t, np.get("name", ""), np.get("unit", "")),
                kb.norm_kb(t, _n(sug) if sug else None, np.get("unit", "")), edit)


@router.callback_query(WhSt.np_pack, WhCb.filter(F.a == "pk1"))
async def np_pack_default(callback: CallbackQuery, t: Dict[str, str], state: FSMContext,
                          warehouse: WarehouseService) -> None:
    await _np_ask_min(callback.message, t, state, 1.0, edit=True, warehouse=warehouse)
    await callback.answer()


@router.message(WhSt.np_pack, F.text)
async def np_pack_text(message: Message, t: Dict[str, str], state: FSMContext,
                       warehouse: WarehouseService) -> None:
    value = parse_number(message.text)
    error = _pack_error(t, message.text, value)
    if error:
        await message.answer(error, reply_markup=kb.pack_kb(t, "pkv"))
        return
    await _np_ask_min(message, t, state, value, edit=False, warehouse=warehouse)


async def _np_confirm(target: Message, t: Dict[str, str], state: FSMContext, min_stock: float,
                      edit: bool) -> None:
    np = await _np_update(state, min=min_stock)
    await state.set_state(WhSt.np_confirm)
    text = t["wh_np_confirm"].format(name=escape(np["name"]), cat=escape(cat_label(np.get("cat", ""), _lang(t))),
                                     unit=escape(np.get("unit", "")), pack=_n(np.get("pack", 1)),
                                     min=_n(min_stock))
    await _show(target, text, kb.confirm_kb(t, t["wh_btn_yes"]), edit)


@router.callback_query(WhSt.np_min, WhCb.filter(F.a == "mn0"))
async def np_min_default(callback: CallbackQuery, t: Dict[str, str], state: FSMContext) -> None:
    """Eski xabardagi "0" tugmasi: endi normativ majburiy — tushuntiriladi."""
    await callback.answer(t["wh_min_required_alert"], show_alert=True)


@router.message(WhSt.np_min, F.text)
async def np_min_text(message: Message, t: Dict[str, str], state: FSMContext) -> None:
    value = parse_number(message.text)
    error = _number_error(t, message.text, value, "min_req")
    if error:
        np = (await state.get_data()).get("np") or {}
        sug = (await state.get_data()).get("norm_sug")
        await message.answer(error, reply_markup=kb.norm_kb(t, _n(sug) if sug else None, np.get("unit", "")))
        return
    await _np_confirm(message, t, state, value, edit=False)


@router.callback_query(WhSt.np_confirm, WhCb.filter(F.a == "ok"))
async def np_save(callback: CallbackQuery, t: Dict[str, str], state: FSMContext,
                  warehouse: WarehouseService, user: Optional[User] = None) -> None:
    np = (await state.get_data()).get("np") or {}
    if not np.get("name"):
        await callback.answer(t["wh_expired"], show_alert=True)
        return
    if float(np.get("min", 0) or 0) <= 0:                   # Мин. норматив majburiy
        await callback.answer(t["wh_min_required_alert"], show_alert=True)
        await _np_ask_min(callback.message, t, state, float(np.get("pack", 1)), edit=True, warehouse=warehouse)
        return
    await callback.answer("⏳")
    try:
        row = await warehouse.add_product(np["name"], np.get("cat", ""), np.get("unit", "шт"),
                                          float(np.get("pack", 1)), float(np.get("min", 0)), by=getattr(user, "full_name", ""))
    except DuplicateError:
        await state.set_state(WhSt.np_name)
        await _show(callback.message, t["wh_np_dup"].format(name=escape(np["name"])), kb.cancel_kb(t), True)
        return
    except Exception:
        logger.exception("Mahsulotni qo'shib bo'lmadi")
        await callback.message.answer(t["error"])
        return
    await _remember_norm(warehouse, float(np.get("min", 0)), np.get("unit", ""), np.get("cat", ""))
    if warehouse.product_log is not None:                   # 🆕 Boss hisobotlari uchun
        try:
            await warehouse.product_log.add(warehouse.today(), user.id if user else None,
                                            user.full_name if user else "", np["name"], np.get("cat", ""),
                                            np.get("unit", ""), float(np.get("min", 0)))
        except Exception:
            logger.exception("Yangi mahsulot jurnaliga yozib bo'lmadi")
    ret = np.get("ret")
    flow = ret if ret in (FLOW_IN, FLOW_OUT) else FLOW_IN
    data = await state.get_data()
    # karta: "📥 Shu mahsulotga Kirim kiritish" (yoki Chiqim) + "✏️ Mahsulot ma'lumotlarini tahrirlash".
    # Savat (agar Kirim/Chiqim davomida qo'shilgan bo'lsa) saqlanib qoladi.
    await state.set_state(None)
    await state.update_data(np=None, last_np=np["name"], cont_flow=flow, ed_name=np["name"],
                            cart=data.get("cart", []) if ret else [], flow=flow)
    card = t["wh_np_done"].format(name=escape(np["name"]), row=row,
                                  cat=escape(cat_label(np.get("cat", ""), _lang(t))), unit=escape(np.get("unit", "")),
                                  min=_n(float(np.get("min", 0))))
    await _show(callback.message, card, kb.created_kb(t, flow), True)


# ---------------- ✏️ nomini o'zgartirish / 🗑 o'chirish ----------------
@router.message(WhSt.rn_name, F.text)
async def rename_text(message: Message, t: Dict[str, str], state: FSMContext,
                      warehouse: WarehouseService) -> None:
    new = clean_text(message.text, 100)
    if not new:
        return
    if script_conflict(new, t.get("lang_code", "uz")):       # 🌐 til qulfi: boshqa tildagi / yozuvdagi nom
        await message.answer(t["ai_rename_lang_lock"], reply_markup=kb.cancel_kb(t))
        return
    old = ((await state.get_data()).get("rn") or {}).get("old")
    if not old:
        await message.answer(t["wh_expired"])
        return
    try:
        names = [p.name for p in await warehouse.catalog(force=True) if p.name != old]
    except Exception:
        logger.exception("Katalogni o'qib bo'lmadi")
        await message.answer(t["error"])
        return
    dup = exact_match(new, names)
    if dup:
        await message.answer(t["wh_np_dup"].format(name=escape(dup)), reply_markup=kb.cancel_kb(t))
        return
    await state.update_data(act={"kind": "ren", "old": old, "new": new})
    await state.set_state(WhSt.confirm)
    await message.answer(t["wh_rn_confirm"].format(old=escape(old), new=escape(new)),
                         reply_markup=kb.confirm_kb(t, t["wh_btn_yes"]))


@router.callback_query(WhSt.confirm, WhCb.filter(F.a == "ok"))
async def confirm_action(callback: CallbackQuery, t: Dict[str, str], state: FSMContext,
                         warehouse: WarehouseService) -> None:
    act = (await state.get_data()).get("act") or {}
    await callback.answer("⏳")
    try:
        if act.get("kind") == "ren" and t.get("lang_code", "uz") in ("uz", "cyrl"):
            # 🌐 o'zbekcha (lotin / кирилл) foydalanuvchi — faqat o'z ustuni (Справочник), asosiy rus nomi o'zgarmaydi
            await warehouse.set_localized_name(act["old"], t.get("lang_code", "uz"), act["new"])
            text = t["wh_rn_done"].format(new=escape(act["new"]), count=1)
            if (await state.get_data()).get("ed_name") == act["old"]:          # kanonik nom o'zgarmadi
                await callback.message.answer(text)
                await _show_edit_card(callback.message, t, state, warehouse, act["old"], edit=True)
                return
        elif act.get("kind") == "ren":
            changed = await warehouse.rename_product(act["old"], act["new"], lang=t.get("lang_code", "ru"))
            if warehouse.product_log is not None:
                await warehouse.product_log.rename(act["old"], act["new"])
            text = t["wh_rn_done"].format(new=escape(act["new"]), count=sum(changed.values()))
            data = await state.get_data()
            if data.get("ed_name") == act["old"]:                  # tahrirlash kartasidan kelingan
                upd = {"ed_name": act["new"]}
                if data.get("last_np") == act["old"]:
                    upd["last_np"] = act["new"]
                await state.update_data(**upd)
                await callback.message.answer(text)
                await _show_edit_card(callback.message, t, state, warehouse, act["new"], edit=True)
                return
        elif act.get("kind") == "del":
            await warehouse.delete_product(act["name"])
            text = t["wh_del_done2"].format(name=escape(act["name"]))
        elif act.get("kind") == "ddel":
            try:
                await warehouse.delete_directory_value(act["dk"], act["name"])
                await callback.message.answer(t["wh_dir_deleted"].format(name=escape(act["name"])))
            except NotFoundError:
                await callback.message.answer(t["ai_fail_dir_missing"].format(name=escape(act["name"])))
            await _show_dir_menu(callback.message, t, state, warehouse, act["dk"], edit=True)
            return
        elif act.get("kind") == "cdel":
            count = (await warehouse.category_counts()).get(act["name"].casefold(), 0)
            if count:
                text = t["wh_cat_has_products"].format(count=count)
            else:
                await warehouse.delete_category(act["name"])
                text = t["wh_cat_deleted"].format(name=escape(cat_label(act["name"], _lang(t))))
        else:
            await _show(callback.message, t["wh_expired"], None, True)
            await state.clear()
            return
    except DuplicateError as e:
        await callback.message.answer(t["wh_np_dup"].format(name=escape(str(e))))
        return
    except NotFoundError:
        text = t["wh_not_in_catalog"]
    except LastProductError:
        text = t["wh_del_last"]
    except LanguageLockError:
        text = t["ai_rename_lang_lock"]
    except Exception:
        logger.exception("Katalog amalini bajarib bo'lmadi")
        await callback.message.answer(t["error"])
        return
    await state.clear()
    await _show(callback.message, text, None, True)


# ---------------- 17:30 eslatmasidagi tugmalar: ➕ Kirim / ➖ Chiqim kiritish ----------------
@router.callback_query(WhCb.filter(F.a == "go"))
async def go_from_reminder(callback: CallbackQuery, callback_data: WhCb, t: Dict[str, str], user: User,
                           state: FSMContext, store: UserStore, warehouse: WarehouseService) -> None:
    await callback.answer()
    await _open_flow(callback.message, t, user, state, store, warehouse,
                     FLOW_OUT if callback_data.k == "out" else FLOW_IN)


# ---------------- 💰 narxi yo'q tovarlar ----------------
async def _show_unpriced(target: Message, t: Dict[str, str], state: FSMContext, warehouse: WarehouseService,
                         edit: bool) -> None:
    try:
        rows = await warehouse.unpriced()
    except Exception:
        logger.exception("Narxi yo'q tovarlarni o'qib bo'lmadi")
        await target.answer(t["error"])
        return
    await state.clear()
    await _reconcile_unpriced(warehouse, rows)
    if not rows:
        await _show(target, t["wh_unpriced_none"], InlineKeyboardMarkup(inline_keyboard=[[do(t["back"], "products")]]), edit)
        return
    items = _unpriced_queue(warehouse, rows)
    await state.update_data(unp=items, view="unp")
    text = unpriced_list_text(t, items, warehouse.today())
    labels = [f"{it['name']} · {_n(it['qty'])} {it['unit']}" for it in items[:20]]
    await _show(target, text, kb.unpriced_kb(t, labels, len(items)), edit)


@router.callback_query(WhCb.filter(F.a == "unp"))
async def open_unpriced(callback: CallbackQuery, t: Dict[str, str], state: FSMContext,
                        warehouse: WarehouseService) -> None:
    await callback.answer()
    await _show_unpriced(callback.message, t, state, warehouse, edit=True)


@router.callback_query(WhCb.filter(F.a == "up"))
async def pick_unpriced(callback: CallbackQuery, callback_data: WhCb, t: Dict[str, str], state: FSMContext,
                        warehouse: WarehouseService) -> None:
    rows = (await state.get_data()).get("unp") or []
    if callback_data.i >= len(rows):
        await callback.answer(t["wh_expired"], show_alert=True)
        return
    r = rows[callback_data.i]
    try:
        last = await warehouse.last_price(r["name"])
    except Exception:
        last = None
    await state.update_data(unp_cur=r, unp_last=last)
    await state.set_state(WhSt.unp_price)
    await callback.answer()
    await _show(callback.message, t["wh_unpriced_prompt"].format(
        name=pn(t, r["name"]), date=r["day"], qty=_n(r["qty"]), unit=pu(t, r["unit"]),
        supplier=escape(r["sup"] or "—")), kb.unpriced_price_kb(t, _n(last) if last else None), True)


async def _save_unpriced(target: Message, t: Dict[str, str], state: FSMContext, warehouse: WarehouseService,
                         price: float) -> None:
    r = (await state.get_data()).get("unp_cur")
    if not r:
        await target.answer(t["wh_expired"])
        return
    try:
        total = await warehouse.set_price(r["row"], r["name"], price)
    except NotFoundError:
        await target.answer(t["wh_unpriced_moved"])
        await _show_unpriced(target, t, state, warehouse, edit=False)
        return
    except Exception:
        logger.exception("Narxni jadvalga yozib bo'lmadi")
        await target.answer(t["wh_save_error"])
        return
    await _resolve_unpriced(warehouse, r)
    await target.answer(t["wh_unpriced_saved"].format(name=pn(t, r["name"]), price=_n(price), qty=_n(r["qty"]),
                                                      total=_n(total)))
    await _show_unpriced(target, t, state, warehouse, edit=False)


@router.message(WhSt.unp_price, F.text)
async def unpriced_price_text(message: Message, t: Dict[str, str], state: FSMContext,
                              warehouse: WarehouseService) -> None:
    await _unpriced_value(message, t, state, warehouse, money_input.parse_uzs(message.text))


async def _unpriced_value(message: Message, t: Dict[str, str], state: FSMContext, warehouse: WarehouseService,
                          p: "money_input.MoneyParse") -> None:
    value = money_input.legacy_value(p)
    error = _number_error(t, p.raw, value, "price")
    if error:
        await message.answer(error, reply_markup=kb.cancel_kb(t))
        return
    await _save_unpriced(message, t, state, warehouse, value)


@router.callback_query(WhSt.unp_price, WhCb.filter(F.a == "ulp"))
async def unpriced_last_price(callback: CallbackQuery, t: Dict[str, str], state: FSMContext,
                              warehouse: WarehouseService) -> None:
    last = (await state.get_data()).get("unp_last")
    if not last:
        await callback.answer(t["wh_expired"], show_alert=True)
        return
    await callback.answer("⏳")
    await _save_unpriced(callback.message, t, state, warehouse, float(last))


# ---------------- 🏷 Kategoriyalar (umumiy, butun katalog uchun) ----------------
async def _show_cat_menu(target: Message, t: Dict[str, str], state: FSMContext, warehouse: WarehouseService,
                         edit: bool) -> None:
    try:
        cats = await warehouse.all_categories()
        counts = await warehouse.category_counts()
    except Exception:
        logger.exception("Kategoriyalarni o'qib bo'lmadi")
        await target.answer(t["error"])
        return
    await state.clear()
    await state.update_data(cm_cats=cats)
    lang = _lang(t)
    lines = [f"• {escape(cat_label(c, lang))} — {counts.get(c.casefold(), 0)}" for c in cats]
    await _show(target, t["wh_cat_menu"].format(count=len(cats), list="\n".join(lines) or "—"),
                kb.cat_menu_kb(t), edit)


@router.callback_query(WhCb.filter(F.a == "cm"))
async def open_cat_menu(callback: CallbackQuery, t: Dict[str, str], state: FSMContext,
                        warehouse: WarehouseService) -> None:
    await callback.answer()
    await _show_cat_menu(callback.message, t, state, warehouse, edit=True)


@router.callback_query(WhCb.filter(F.a == "cmk"))
async def cat_menu_action(callback: CallbackQuery, callback_data: WhCb, t: Dict[str, str], state: FSMContext,
                          warehouse: WarehouseService) -> None:
    await callback.answer()
    if callback_data.k == "add":
        await state.set_state(WhSt.cat_name)
        await _show(callback.message, t["wh_cat_add_prompt"], kb.cancel_kb(t), True)
        return
    cats = (await state.get_data()).get("cm_cats") or await warehouse.all_categories()
    await state.update_data(cm_cats=cats, cm_act=callback_data.k)
    prompt = t["wh_cat_pick_rename"] if callback_data.k == "ren" else t["wh_cat_pick_delete"]
    await _show(callback.message, prompt, kb.cat_pick_kb(t, [cat_label(c, _lang(t)) for c in cats]), True)


@router.callback_query(WhCb.filter(F.a == "cpk"))
async def cat_pick(callback: CallbackQuery, callback_data: WhCb, t: Dict[str, str], state: FSMContext,
                   warehouse: WarehouseService) -> None:
    data = await state.get_data()
    cats = data.get("cm_cats") or []
    if callback_data.i >= len(cats):
        await callback.answer(t["wh_expired"], show_alert=True)
        return
    name = cats[callback_data.i]
    shown = escape(cat_label(name, _lang(t)))
    if data.get("cm_act") == "ren":
        await state.update_data(cm_old=name)
        await state.set_state(WhSt.cat_rn)
        await callback.answer()
        await _show(callback.message, t["wh_cat_rn_prompt"].format(name=shown), kb.cancel_kb(t), True)
        return
    try:
        count = (await warehouse.category_counts()).get(name.casefold(), 0)
    except Exception:
        logger.exception("Katalogni o'qib bo'lmadi")
        await callback.answer(t["error"], show_alert=True)
        return
    if count:
        await callback.answer(t["wh_cat_has_products"].format(count=count), show_alert=True)
        return
    await callback.answer()
    await state.update_data(act={"kind": "cdel", "name": name})
    await state.set_state(WhSt.confirm)
    await _show(callback.message, t["wh_cat_del_confirm"].format(name=shown),
                kb.confirm_kb(t, t["wh_btn_yes_delete"]), True)


def _cat_exists(name: str, cats: List[str], lang: str, skip: Optional[str] = None) -> Optional[str]:
    for c in cats:
        if c == skip:
            continue
        if cat_group(c) == cat_group(name) or cat_label(c, lang).casefold() == name.casefold():
            return c
    return None


@router.message(WhSt.cat_name, F.text)
async def cat_add_text(message: Message, t: Dict[str, str], state: FSMContext,
                       warehouse: WarehouseService) -> None:
    name = clean_text(message.text, 60)
    if not name:
        return
    try:
        cats = await warehouse.all_categories()
    except Exception:
        logger.exception("Kategoriyalarni o'qib bo'lmadi")
        await message.answer(t["error"])
        return
    dup = _cat_exists(name, cats, _lang(t))
    if dup:
        await message.answer(t["wh_cat_dup"].format(name=escape(cat_label(dup, _lang(t)))),
                             reply_markup=kb.cancel_kb(t))
        return
    await warehouse.add_category(name)
    await state.clear()
    await message.answer(t["wh_cat_added"].format(name=escape(name)))
    await _show_cat_menu(message, t, state, warehouse, edit=False)


@router.message(WhSt.cat_rn, F.text)
async def cat_rename_text(message: Message, t: Dict[str, str], state: FSMContext,
                          warehouse: WarehouseService) -> None:
    new = clean_text(message.text, 60)
    old = (await state.get_data()).get("cm_old")
    if not new:
        return
    if not old:
        await message.answer(t["wh_expired"])
        return
    try:
        cats = await warehouse.all_categories()
    except Exception:
        logger.exception("Kategoriyalarni o'qib bo'lmadi")
        await message.answer(t["error"])
        return
    dup = _cat_exists(new, cats, _lang(t), skip=old)
    if dup:
        await message.answer(t["wh_cat_dup"].format(name=escape(cat_label(dup, _lang(t)))),
                             reply_markup=kb.cancel_kb(t))
        return
    await message.answer("⏳")
    try:
        count = await warehouse.rename_category(old, new)       # jadvaldagi barcha mos kataklar + ro'yxat
    except Exception:
        logger.exception("Kategoriyani qayta nomlab bo'lmadi")
        await message.answer(t["wh_save_error"])
        return
    await state.clear()
    await message.answer(t["wh_cat_renamed"].format(old=escape(cat_label(old, _lang(t))), new=escape(new),
                                                    count=count))
    await _show_cat_menu(message, t, state, warehouse, edit=False)


# ---------------- 👷 Ustalar / 📏 O'lchov birliklari (Справочник ustunlari) ----------------
_DIR_KINDS = (MASTER, UNIT_KIND)


async def _show_dir_menu(target: Message, t: Dict[str, str], state: FSMContext, warehouse: WarehouseService,
                         kind: str, edit: bool) -> None:
    kind = kind if kind in _DIR_KINDS else MASTER
    try:
        values = await warehouse.directory(kind)
    except Exception:
        logger.exception("Справочник ni o'qib bo'lmadi")
        await target.answer(t["error"])
        return
    await state.clear()
    await state.update_data(dm_kind=kind, dm_vals=values)
    title = t["wh_dir_title_master" if kind == MASTER else "wh_dir_title_unit"].format(n=len(values))
    body = "\n".join(f"{i}. {escape(v)}" for i, v in enumerate(values, start=1)) or t["wh_dir_empty"]
    await _show(target, f"{title}\n\n{body}", kb.dir_menu_kb(t, kind, bool(values)), edit)


@router.callback_query(WhCb.filter(F.a == "pmm"))
async def back_to_pm_menu(callback: CallbackQuery, t: Dict[str, str], state: FSMContext) -> None:
    await state.clear()
    await callback.answer()
    await _show(callback.message, t["wh_pm_title"], kb.pm_menu_kb(t), True)


@router.callback_query(WhCb.filter(F.a == "dm"))
async def open_dir_menu(callback: CallbackQuery, callback_data: WhCb, t: Dict[str, str], state: FSMContext,
                        warehouse: WarehouseService) -> None:
    await callback.answer()
    await _show_dir_menu(callback.message, t, state, warehouse, callback_data.k, edit=True)


@router.callback_query(WhCb.filter(F.a == "dma"))
async def dir_add_prompt(callback: CallbackQuery, callback_data: WhCb, t: Dict[str, str],
                         state: FSMContext) -> None:
    kind = callback_data.k if callback_data.k in _DIR_KINDS else MASTER
    await state.update_data(dm_kind=kind)
    await state.set_state(WhSt.dir_add)
    await callback.answer()
    await _show(callback.message, t["wh_dir_add_master" if kind == MASTER else "wh_dir_add_unit"],
                kb.cancel_kb(t), True)


@router.message(WhSt.dir_add, F.text)
async def dir_add_text(message: Message, t: Dict[str, str], state: FSMContext,
                       warehouse: WarehouseService) -> None:
    value = clean_text(message.text, 40 if (await state.get_data()).get("dm_kind") == UNIT_KIND else 60)
    if not value:
        return
    kind = (await state.get_data()).get("dm_kind", MASTER)
    try:
        added = await warehouse.add_directory_value(kind, value)
    except Exception:
        logger.exception("Справочник ga yozib bo'lmadi")
        await message.answer(t["wh_save_error"])
        return
    if not added:
        await message.answer(t["wh_dir_dup"].format(name=escape(value)), reply_markup=kb.cancel_kb(t))
        return
    await message.answer(t["wh_dir_added"].format(name=escape(value)))
    await _show_dir_menu(message, t, state, warehouse, kind, edit=False)


@router.callback_query(WhCb.filter(F.a == "dmd"))
async def dir_delete_pick(callback: CallbackQuery, callback_data: WhCb, t: Dict[str, str], state: FSMContext,
                          warehouse: WarehouseService) -> None:
    kind = callback_data.k if callback_data.k in _DIR_KINDS else MASTER
    values = await warehouse.directory(kind)
    await state.update_data(dm_kind=kind, dm_vals=values)
    await callback.answer()
    await _show(callback.message, t["wh_dir_pick_del"], kb.dir_pick_kb(t, kind, values), True)


@router.callback_query(WhCb.filter(F.a == "dmx"))
async def dir_delete_confirm(callback: CallbackQuery, callback_data: WhCb, t: Dict[str, str],
                             state: FSMContext) -> None:
    data = await state.get_data()
    values = data.get("dm_vals") or []
    if callback_data.i >= len(values):
        await callback.answer(t["wh_expired"], show_alert=True)
        return
    name = values[callback_data.i]
    await state.update_data(act={"kind": "ddel", "dk": data.get("dm_kind", MASTER), "name": name})
    await state.set_state(WhSt.confirm)
    await callback.answer()
    await _show(callback.message, t["wh_dir_del_confirm"].format(name=escape(name)),
                kb.confirm_kb(t, t["wh_btn_yes_delete"]), True)


# ---------------- ⬅️ Orqaga: har bir qadamda bitta qadam ortga ----------------
@router.callback_query(StateFilter(WhSt), WhCb.filter(F.a == "back"))
async def step_back(callback: CallbackQuery, t: Dict[str, str], state: FSMContext,
                    warehouse: WarehouseService) -> None:
    await callback.answer()
    st = await state.get_state()
    data = await state.get_data()
    flow = data.get("flow", FLOW_IN)
    cur = data.get("cur") or {}
    msg = callback.message

    # --- Kirim / Chiqim ---
    if data.get("fix_i") is not None and st in (WhSt.qty.state, WhSt.price.state, WhSt.who.state, WhSt.purpose.state):
        await _show_cart(msg, t, state, edit=True, warehouse=warehouse)       # ✏️ o'zgartirishdan voz kechildi
    elif st == WhSt.new_unit.state:
        await _show_start(msg, t, state, warehouse, edit=True)
    elif st == WhSt.qty.state:
        if cur.get("new"):
            await _ask_new_unit(msg, t, state, warehouse, edit=True)
        else:
            await _show_start(msg, t, state, warehouse, edit=True)
    elif st == WhSt.who.state:
        await state.update_data(cur={k: v for k, v in cur.items() if k not in ("qty", "qty_in", "boxes")})
        await _ask_qty(msg, t, state, edit=True)
    elif st == WhSt.price.state:
        await state.update_data(cur={k: v for k, v in cur.items() if k != "who"})
        await _ask_who(msg, t, state, warehouse, edit=True)
    elif st == WhSt.purpose.state:
        await _show_cart(msg, t, state, edit=True, warehouse=warehouse)
    elif st == WhSt.day.state:
        await _show_cart(msg, t, state, edit=True, warehouse=warehouse)
    elif st == WhSt.search.state and data.get("view") == "cart" and data.get("cart"):
        # karta: oxirgi qo'shilgan tovarning oxirgi savoli qayta ochiladi
        cart = list(data["cart"])
        last = cart.pop()
        last.pop("price" if flow == FLOW_IN else "who", None)
        await state.update_data(cart=cart, cur=last, view="item")
        if flow == FLOW_IN:
            await _ask_price(msg, t, state, warehouse, edit=True)
        else:
            await _ask_who(msg, t, state, warehouse, edit=True)

    # --- ➕ Yangi mahsulot ---
    elif st == WhSt.np_name.state:
        ret = (data.get("np") or {}).get("ret")
        if ret in (FLOW_IN, FLOW_OUT):
            await state.update_data(flow=ret, np=None)
            await _show_start(msg, t, state, warehouse, edit=True)
        else:
            await state.clear()
            await _show(msg, t["wh_pm_title"], kb.pm_menu_kb(t), True)
    elif st == WhSt.np_cat.state:
        await state.set_state(WhSt.np_name)
        await _show(msg, t["wh_np_name"], kb.cancel_kb(t), True)
    elif st == WhSt.np_unit.state:
        await _np_ask_category(msg, t, state, data.get("np_cats", []), edit=True)
    elif st == WhSt.np_pack.state:
        if (data.get("np") or {}).get("cat") == kromka.CATEGORY:
            await _np_ask_category(msg, t, state, data.get("np_cats", []), edit=True)
        else:
            await _np_ask_unit(msg, t, state, edit=True)
    elif st == WhSt.np_min.state and (data.get("np") or {}).get("krm"):
        await _krm_new_prompt(msg, t, state, warehouse, edit=True)
    elif st == WhSt.np_min.state:
        await _np_ask_pack(msg, t, state, (data.get("np") or {}).get("unit", "шт"), edit=True)
    elif st == WhSt.np_confirm.state:
        await _np_ask_min(msg, t, state, float((data.get("np") or {}).get("pack", 1)), edit=True,
                          warehouse=warehouse)

    # --- tahrirlash / o'chirish / kategoriyalar / narxlar ---
    elif st == WhSt.rn_name.state:
        if data.get("ed_name"):
            await _show_edit_card(msg, t, state, warehouse, data["ed_name"], edit=True)
        else:
            await _show_start(msg, t, state, warehouse, edit=True)
    elif st == WhSt.kir_pack.state:
        await _ask_qty(msg, t, state, edit=True)
    elif st == WhSt.krm_size.state:
        await _show_start(msg, t, state, warehouse, edit=True)
    elif st == WhSt.krm_color.state:
        await _krm_sizes(msg, t, state, edit=True, warehouse=warehouse)
    elif st == WhSt.krm_new.state:
        await _krm_colors(msg, t, state, warehouse, data.get("krm_size") or kromka.SIZES[0], edit=True)
    elif st in (WhSt.ed_unit.state, WhSt.ed_cat.state, WhSt.ed_min.state, WhSt.ed_pack.state,
                WhSt.ed_price.state, WhSt.ed_adj.state):
        await _show_edit_card(msg, t, state, warehouse, data.get("ed_name", ""), edit=True)
    elif st == WhSt.ed_card.state:
        await state.clear()
        await _show(msg, t["wh_pm_title"], kb.pm_menu_kb(t), True)
    elif st == WhSt.over.state:
        await _ask_qty(msg, t, state, edit=True)
    elif st == WhSt.confirm.state:
        kind = (data.get("act") or {}).get("kind")
        if kind == "ren" and data.get("ed_name"):
            await _show_edit_card(msg, t, state, warehouse, data["ed_name"], edit=True)
        elif kind == "ren":
            await state.set_state(WhSt.rn_name)
            await _show(msg, t["wh_rn_prompt"].format(name=escape(data["act"]["old"])), kb.cancel_kb(t), True)
        elif kind == "cdel":
            await _show_cat_menu(msg, t, state, warehouse, edit=True)
        elif kind == "ddel":
            await _show_dir_menu(msg, t, state, warehouse, data["act"]["dk"], edit=True)
        else:
            await _show_start(msg, t, state, warehouse, edit=True)
    elif st == WhSt.dir_add.state:
        await _show_dir_menu(msg, t, state, warehouse, data.get("dm_kind", MASTER), edit=True)
    elif st in (WhSt.cat_name.state, WhSt.cat_rn.state):
        await _show_cat_menu(msg, t, state, warehouse, edit=True)
    elif st == WhSt.unp_price.state:
        await _show_unpriced(msg, t, state, warehouse, edit=True)
    elif st == WhSt.seq_price.state:
        i = int(data.get("seq_i", 0))
        if i <= 0:
            await _show_unpriced(msg, t, state, warehouse, edit=True)
        else:
            await _seq_show(msg, t, state, warehouse, i - 1, edit=True)
    else:
        await _show_start(msg, t, state, warehouse, edit=True)


# ---------------- 🛡 aqlli yo'riqnoma: tushunarli xatolar ----------------
def _available(data: Dict[str, Any], cur: Dict[str, Any]) -> float:
    """➖ Chiqim uchun mavjud qoldiq: jadvaldagi qoldiq − shu kartada oldin olingani (✏️ o'zgartirilayotgani — yo'q)."""
    taken = sum(it["qty"] for i, it in enumerate(data.get("cart", []))
                if it["name"] == cur.get("name") and i != data.get("fix_i"))
    return float(cur.get("stock") or 0) - taken


def _number_error(t: Dict[str, str], raw: str, value: Optional[float], field: str, unit: str = "") -> Optional[str]:
    """Son kutilganda: nima xato bo'lgani va nima qilish kerakligi (aniq misollar bilan). Xato yo'q — None.
    field: qty | price | pack | min (min uchun 0 ham mumkin)."""
    example = t[f"wh_ex_{field}"].format(unit=pu(t, unit) or "")
    if value is None:
        return t["wh_err_not_number"].format(raw=escape(str(raw)[:30]), example=example)
    if field == "min_req" and value <= 0:
        # har bir ombor tovarida kuzatuv chegarasi bo'lishi shart
        return t["wh_err_min_required"].format(example=example)
    if value < 0 or (value == 0 and field != "min"):
        return t["wh_err_positive" if field != "min" else "wh_err_negative"].format(example=example)
    limit = {"qty": 10**9, "price": 10**13, "pack": 10**6, "min": 10**9, "min_req": 10**9}[field]
    if value > limit:
        return t["wh_err_too_big"].format(example=example)
    return None


@router.callback_query(WhCb.filter(F.a == "srch"))
async def search_again(callback: CallbackQuery, t: Dict[str, str], state: FSMContext) -> None:
    await state.set_state(WhSt.search)
    await state.update_data(view="pick")
    await callback.answer()
    await _show(callback.message, t["wh_search_again"], kb.short_search_kb(t), True)


@router.callback_query(WhCb.filter(F.a == "tokir"))
async def zero_stock_to_inflow(callback: CallbackQuery, t: Dict[str, str], state: FSMContext,
                               warehouse: WarehouseService) -> None:
    """Qoldiq 0: shu mahsulot uchun ➕ Kirim ga o'tish (Chiqim savati bo'sh bo'lsa)."""
    data = await state.get_data()
    cur = data.get("cur") or {}
    if data.get("cart"):
        await callback.answer(t["wh_cart_switch_warn"], show_alert=True)
        return
    try:
        product = await warehouse.product(cur.get("name", ""))
    except Exception:
        product = None
    await callback.answer()
    await state.update_data(flow=FLOW_IN, cart=[])
    if product is None:
        await _show_start(callback.message, t, state, warehouse, edit=True)
        return
    await _start_item(callback.message, t, state, warehouse, product, edit=True)


@router.callback_query(WhSt.over, WhCb.filter(F.a == "qall"))
async def take_all(callback: CallbackQuery, t: Dict[str, str], state: FSMContext,
                   warehouse: WarehouseService) -> None:
    data = await state.get_data()
    cur = dict(data.get("cur") or {})
    avail = _available(data, cur)
    if not cur or avail <= 0:
        await callback.answer(t["wh_expired"], show_alert=True)
        return
    cur.update(qty_in=avail, mode="unit")
    _fill_qty(cur)
    await state.update_data(cur=cur)
    await callback.answer()
    await _next(callback.message, t, state, warehouse, edit=True)


@router.callback_query(WhSt.over, WhCb.filter(F.a == "qre"))
async def other_qty(callback: CallbackQuery, t: Dict[str, str], state: FSMContext) -> None:
    await callback.answer()
    await _ask_qty(callback.message, t, state, edit=True)


@router.message(WhSt.over, F.text)
async def over_text(message: Message, t: Dict[str, str], state: FSMContext, warehouse: WarehouseService) -> None:
    """Tugma o'rniga yangi son yozilsa — oddiy miqdor kiritish kabi."""
    await state.set_state(WhSt.qty)
    await enter_qty(message, t, state, warehouse)


# ---------------- ➕ yangi mahsulotdan keyin: davom etish ----------------
@router.callback_query(WhCb.filter(F.a == "cont"))
async def continue_with_new(callback: CallbackQuery, t: Dict[str, str], state: FSMContext,
                            warehouse: WarehouseService) -> None:
    data = await state.get_data()
    name = data.get("last_np") or data.get("ed_name")
    try:
        product = await warehouse.product(name or "", force=True)
    except Exception:
        product = None
    if product is None:
        await callback.answer(t["wh_expired"], show_alert=True)
        return
    await callback.answer()
    await state.update_data(flow=data.get("cont_flow", FLOW_IN), cart=data.get("cart", []))
    await _start_item(callback.message, t, state, warehouse, product, edit=True)


# ---------------- ✏️ mahsulot ma'lumotlarini tahrirlash (nom, birlik, kategoriya, Мин. норматив) ----------------
async def _show_edit_card(target: Message, t: Dict[str, str], state: FSMContext, warehouse: WarehouseService,
                          name: str, edit: bool) -> None:
    try:
        product = await warehouse.product(name, force=True)
    except Exception:
        logger.exception("Katalogni o'qib bo'lmadi")
        await target.answer(t["error"])
        return
    if product is None:
        await _show(target, t["wh_not_in_catalog"], None, edit)
        return
    data = await state.get_data()
    await state.set_state(WhSt.ed_card)
    await state.update_data(ed_name=product.name, rn={"old": product.name}, view="item")
    price = _n(product.avg_price) if product.avg_price else "—"
    shown = pn(t, product.name)
    if shown != escape(product.name):
        shown += f" <i>({escape(product.name)})</i>"          # jadvaldagi asl (kanonik) nom
    text = t["wh_ed_card"].format(name=shown, unit=pu(t, product.unit),
                                  cat=escape(cat_label(product.category, _lang(t)) if product.category else "—"),
                                  min=_n(product.min_stock), stock=_n(product.stock), pack=_n(product.pack),
                                  price=price)
    can_continue = data.get("cont_flow") if data.get("last_np") == product.name else None
    await _show(target, text, kb.edit_kb(t, can_continue, pack=_n(product.pack), unit=localize_unit(product.unit, _lang(t)), price=price,
                                         stock=_n(product.stock)), edit)


@router.callback_query(WhCb.filter(F.a == "ed"))
async def open_edit_card(callback: CallbackQuery, t: Dict[str, str], state: FSMContext,
                         warehouse: WarehouseService) -> None:
    name = (await state.get_data()).get("ed_name")
    if not name:
        await callback.answer(t["wh_expired"], show_alert=True)
        return
    await callback.answer()
    await _show_edit_card(callback.message, t, state, warehouse, name, edit=True)


@router.callback_query(WhCb.filter(F.a == "ef"))
async def edit_field(callback: CallbackQuery, callback_data: WhCb, t: Dict[str, str], state: FSMContext,
                     warehouse: WarehouseService) -> None:
    data = await state.get_data()
    name = data.get("ed_name")
    if not name:
        await callback.answer(t["wh_expired"], show_alert=True)
        return
    await callback.answer()
    product = await warehouse.product(name)
    if product is None:
        await _show(callback.message, t["wh_not_in_catalog"], None, True)
        return
    if callback_data.k == "pack":
        await state.set_state(WhSt.ed_pack)
        await _show(callback.message, _pack_prompt(t, product.unit) + "\n\n" + t["wh_pack_now"].format(
            pack=_n(product.pack), unit=pu(t, product.unit)), kb.pack_kb(t, "epk"), True)
        return
    if callback_data.k == "price":
        await _ask_edit_price(callback.message, t, state, product, edit=True, warehouse=warehouse)
        return
    if callback_data.k == "adj":
        await _ask_adj(callback.message, t, state, await warehouse.product(name, force=True) or product, edit=True)
        return
    if callback_data.k == "name":
        await state.update_data(rn={"old": name})
        await state.set_state(WhSt.rn_name)
        await _show(callback.message, t["wh_rn_prompt"].format(name=escape(name)), kb.cancel_kb(t), True)
    elif callback_data.k == "unit":
        units = await warehouse.units()
        await state.update_data(ed_units=units)
        await state.set_state(WhSt.ed_unit)
        await _show(callback.message, t["wh_ed_unit_prompt"].format(name=escape(name), unit=pu(t, product.unit)),
                    kb.pick_kb(t, units, "eu", current=product.unit), True)
    elif callback_data.k == "cat":
        cats = await warehouse.all_categories()
        labels = [cat_label(c, _lang(t)) for c in cats]
        await state.update_data(ed_cats=cats)
        await state.set_state(WhSt.ed_cat)
        current = cat_label(product.category, _lang(t)) if product.category else ""
        await _show(callback.message, t["wh_ed_cat_prompt"].format(name=escape(name), examples=cat_examples(cats, _lang(t))),
                    kb.pick_kb(t, labels, "ec", current=current), True)
    else:
        await _ask_min(callback.message, t, state, warehouse, product, edit=True)


async def _ask_min(target: Message, t: Dict[str, str], state: FSMContext, warehouse: WarehouseService,
                   product: Product, edit: bool) -> None:
    await state.set_state(WhSt.ed_min)
    sug = await _norm_suggestion(state, warehouse, product.unit, product.category)
    prompt = _norm_prompt(t, product.name, product.unit) + "\n\n" + t["wh_ed_min_current"].format(
        min=_n(product.min_stock), unit=pu(t, product.unit))
    await _show(target, prompt, kb.norm_kb(t, _n(sug) if sug else None, product.unit), edit)


async def _apply_edit(target: Message, t: Dict[str, str], state: FSMContext, warehouse: WarehouseService,
                      **fields: Any) -> None:
    name = (await state.get_data()).get("ed_name", "")
    try:
        await warehouse.update_product(name, **fields)
    except NotFoundError:
        await _show(target, t["wh_not_in_catalog"], None, True)
        return
    except Exception:
        logger.exception("Mahsulot ma'lumotini yozib bo'lmadi")
        await target.answer(t["wh_save_error"])
        return
    await target.answer(t["wh_ed_saved"])
    await _show_edit_card(target, t, state, warehouse, name, edit=False)


@router.callback_query(WhSt.ed_unit, WhCb.filter(F.a == "eu"))
async def edit_unit_pick(callback: CallbackQuery, callback_data: WhCb, t: Dict[str, str], state: FSMContext,
                         warehouse: WarehouseService) -> None:
    units = (await state.get_data()).get("ed_units") or []
    if callback_data.i >= len(units):
        await callback.answer(t["wh_expired"], show_alert=True)
        return
    await callback.answer("⏳")
    await _apply_edit(callback.message, t, state, warehouse, unit=units[callback_data.i])


@router.message(WhSt.ed_unit, F.text)
async def edit_unit_text(message: Message, t: Dict[str, str], state: FSMContext,
                         warehouse: WarehouseService) -> None:
    unit = clean_text(message.text, 20)
    if unit:
        await _apply_edit(message, t, state, warehouse, unit=unit)


@router.callback_query(WhSt.ed_cat, WhCb.filter(F.a == "ec"))
async def edit_cat_pick(callback: CallbackQuery, callback_data: WhCb, t: Dict[str, str], state: FSMContext,
                        warehouse: WarehouseService) -> None:
    cats = (await state.get_data()).get("ed_cats") or []
    if callback_data.i >= len(cats):
        await callback.answer(t["wh_expired"], show_alert=True)
        return
    await callback.answer("⏳")
    await _apply_edit(callback.message, t, state, warehouse, category=cats[callback_data.i])


async def _edit_min(target: Message, t: Dict[str, str], state: FSMContext, warehouse: WarehouseService,
                    value: float) -> None:
    name = (await state.get_data()).get("ed_name", "")
    product = await warehouse.product(name)
    await _remember_norm(warehouse, value, product.unit if product else "", product.category if product else "")
    await _apply_edit(target, t, state, warehouse, min_stock=value)


@router.message(WhSt.ed_min, F.text)
async def edit_min_text(message: Message, t: Dict[str, str], state: FSMContext,
                        warehouse: WarehouseService) -> None:
    value = parse_number(message.text)
    error = _number_error(t, message.text, value, "min_req")
    if error:
        sug = (await state.get_data()).get("norm_sug")
        await message.answer(error, reply_markup=kb.norm_kb(t, _n(sug) if sug else None, ""))
        return
    await _edit_min(message, t, state, warehouse, value)


@router.callback_query(WhSt.ed_min, WhCb.filter(F.a.in_({"mns", "mn0"})))
async def edit_min_button(callback: CallbackQuery, callback_data: WhCb, t: Dict[str, str], state: FSMContext,
                          warehouse: WarehouseService) -> None:
    if callback_data.a == "mn0":
        await callback.answer(t["wh_min_required_alert"], show_alert=True)
        return
    sug = (await state.get_data()).get("norm_sug")
    if not sug:
        await callback.answer(t["wh_expired"], show_alert=True)
        return
    await callback.answer("⏳")
    await _edit_min(callback.message, t, state, warehouse, float(sug))


@router.callback_query(WhSt.np_min, WhCb.filter(F.a == "mns"))
async def np_min_suggested(callback: CallbackQuery, t: Dict[str, str], state: FSMContext) -> None:
    sug = (await state.get_data()).get("norm_sug")
    if not sug:
        await callback.answer(t["wh_expired"], show_alert=True)
        return
    await callback.answer()
    await _np_confirm(callback.message, t, state, float(sug), edit=True)


# ---------------- Мин. норматив: tushuntirish va eslab qolish ----------------
def _norm_prompt(t: Dict[str, str], name: str, unit: str) -> str:
    return t["wh_norm_prompt"].format(name=escape(name), unit=pu(t, unit)) + "\n\n" + t["wh_norm_why"]


async def _norm_suggestion(state: FSMContext, warehouse: Optional[WarehouseService], unit: str,
                           category: str) -> Optional[float]:
    sug = None
    store = getattr(warehouse, "norm_store", None) if warehouse is not None else None
    if store is not None:
        try:
            sug = await store.suggest(unit, category)
        except Exception:
            logger.exception("Normativ tavsiyasini o'qib bo'lmadi")
    await state.update_data(norm_sug=sug)
    return sug


async def _remember_norm(warehouse: WarehouseService, value: float, unit: str, category: str) -> None:
    store = getattr(warehouse, "norm_store", None)
    if store is None:
        return
    try:
        await store.remember(value, unit, category)
    except Exception:
        logger.exception("Normativni eslab qolib bo'lmadi")


# ---------------- 💰 narxsiz kirimlar: nazorat jadvali (SQLite) bilan moslash ----------------
def _unpriced_queue(warehouse: WarehouseService, rows: List[Any]) -> List[Dict[str, Any]]:
    """O'tgan kunlardan qolganlar (eng eskisi) birinchi, keyin bugungilar."""
    today = warehouse.today()
    items = [{"row": r.row, "name": r.name, "unit": r.unit, "qty": r.qty, "iso": r.day.isoformat() if r.day else "",
              "day": r.day.strftime("%d.%m.%Y") if r.day else "—", "sup": r.supplier,
              "late": (today - r.day).days if r.day and r.day < today else 0} for r in rows]
    return sorted(items, key=lambda it: (-it["late"], it["row"]))


def unpriced_list_text(t: Dict[str, str], items: List[Dict[str, Any]], today, limit: int = 25) -> str:
    """Bugungi va «📅 O'tgan kunlardan qolib ketganlar» (sana va necha kun o'tgani bilan) alohida."""
    late = [it for it in items if it["late"] > 0]
    fresh = [it for it in items if it["late"] == 0]
    lines = [t["wh_unpriced_title2"].format(count=len(items))]
    if fresh:
        lines += ["", t["wh_unp_today"].format(n=len(fresh))]
        lines += [f"• {pn(t, it['name'])} — {_n(it['qty'])} {pu(t, it['unit'])}" for it in fresh[:limit]]
    if late:
        lines += ["", t["wh_unp_late"].format(n=len(late))]
        lines += [t["wh_unp_late_line"].format(name=pn(t, it["name"]), qty=_n(it["qty"]), unit=pu(t, it["unit"]),
                                               date=it["day"], days=it["late"]) for it in late[:limit]]
    lines += ["", t["wh_unp_hint"]]
    return "\n".join(lines)


async def _reconcile_unpriced(warehouse: WarehouseService, rows: List[Any]) -> None:
    store = warehouse.unpriced_store
    if store is None:
        return
    try:
        today = warehouse.today().isoformat()
        await store.reconcile([(r.row, r.name, r.qty, r.unit, r.day.isoformat() if r.day else today) for r in rows])
    except Exception:
        logger.exception("Narxsiz kirimlar jadvalini moslab bo'lmadi")


async def _resolve_unpriced(warehouse: WarehouseService, it: Dict[str, Any]) -> None:
    if warehouse.unpriced_store is None:
        return
    try:
        await warehouse.unpriced_store.resolve(it["name"], it.get("iso") or warehouse.today().isoformat(), it["qty"])
    except Exception:
        logger.exception("Narxsiz kirimni hal bo'lgan deb belgilab bo'lmadi")


async def _track_inflow(warehouse: WarehouseService, items: List[InflowItem], rows: List[int]) -> None:
    """Kirim saqlangach: narxsiz qatorlar nazoratga olinadi; yangi mahsulotning birinchi kirimi yoziladi."""
    today = warehouse.today().isoformat()
    for it, row in zip(items, rows):
        try:
            if not it.price and warehouse.unpriced_store is not None:
                await warehouse.unpriced_store.add(row, it.name, it.qty, it.unit, today)
            if warehouse.product_log is not None:
                await warehouse.product_log.note_first_inflow(it.name, it.qty, it.price)
        except Exception:
            logger.exception("Kirim nazorat yozuvlarini saqlab bo'lmadi")


# ---------------- 💰 narxlarni birma-bir kiritish ----------------
async def _seq_show(target: Message, t: Dict[str, str], state: FSMContext, warehouse: WarehouseService,
                    i: int, edit: bool) -> None:
    items = (await state.get_data()).get("unp") or []
    if i >= len(items):
        await state.clear()
        try:
            left = len(await warehouse.unpriced())
        except Exception:
            left = 0
        await _show(target, t["wh_seq_done"] if not left else t["wh_seq_done_left"].format(n=left), None, edit)
        return
    it = items[i]
    try:
        last = await warehouse.last_price(it["name"])
    except Exception:
        last = None
    await state.set_state(WhSt.seq_price)
    await state.update_data(seq_i=i, unp_cur=it, unp_last=last)
    late = t["wh_seq_late"].format(days=it["late"]) if it.get("late") else ""
    text = t["wh_seq_prompt"].format(i=i + 1, n=len(items), name=pn(t, it["name"]), qty=_n(it["qty"]),
                                     unit=pu(t, it["unit"]), date=it["day"], late=late)
    await _show(target, text, kb.seq_kb(t, _n(last) if last else None), edit)


@router.callback_query(WhCb.filter(F.a == "seq"))
async def seq_start(callback: CallbackQuery, t: Dict[str, str], state: FSMContext,
                    warehouse: WarehouseService) -> None:
    data = await state.get_data()
    if not data.get("unp"):                                  # eslatma xabaridan bosilgan: ro'yxat yangidan
        try:
            rows = await warehouse.unpriced()
        except Exception:
            logger.exception("Narxi yo'q tovarlarni o'qib bo'lmadi")
            await callback.answer(t["error"], show_alert=True)
            return
        await _reconcile_unpriced(warehouse, rows)
        if not rows:
            await callback.answer(t["wh_unpriced_none"], show_alert=True)
            return
        await state.clear()
        await state.update_data(unp=_unpriced_queue(warehouse, rows))
    await callback.answer()
    await _seq_show(callback.message, t, state, warehouse, 0, edit=True)


async def _seq_save(target: Message, t: Dict[str, str], state: FSMContext, warehouse: WarehouseService,
                    price: float) -> None:
    data = await state.get_data()
    it, i = data.get("unp_cur"), int(data.get("seq_i", 0))
    if not it:
        await target.answer(t["wh_expired"])
        return
    try:
        total = await warehouse.set_price(it["row"], it["name"], price)
    except NotFoundError:
        await target.answer(t["wh_unpriced_moved"])
        await _seq_show(target, t, state, warehouse, i + 1, edit=False)
        return
    except Exception:
        logger.exception("Narxni jadvalga yozib bo'lmadi")
        await target.answer(t["wh_save_error"])
        return
    await _resolve_unpriced(warehouse, it)
    await target.answer(t["wh_unpriced_saved"].format(name=pn(t, it["name"]), price=_n(price), qty=_n(it["qty"]),
                                                      total=_n(total)))
    await _seq_show(target, t, state, warehouse, i + 1, edit=False)


@router.message(WhSt.seq_price, F.text)
async def seq_price_text(message: Message, t: Dict[str, str], state: FSMContext,
                         warehouse: WarehouseService) -> None:
    await _seq_value(message, t, state, warehouse, money_input.parse_uzs(message.text))


async def _seq_value(message: Message, t: Dict[str, str], state: FSMContext, warehouse: WarehouseService,
                     p: "money_input.MoneyParse") -> None:
    value = money_input.legacy_value(p)
    error = _number_error(t, p.raw, value, "price")
    if error:
        last = (await state.get_data()).get("unp_last")
        await message.answer(error, reply_markup=kb.seq_kb(t, _n(last) if last else None))
        return
    await _seq_save(message, t, state, warehouse, value)


@router.callback_query(WhSt.seq_price, WhCb.filter(F.a == "sqlp"))
async def seq_last_price(callback: CallbackQuery, t: Dict[str, str], state: FSMContext,
                         warehouse: WarehouseService) -> None:
    last = (await state.get_data()).get("unp_last")
    if not last:
        await callback.answer(t["wh_expired"], show_alert=True)
        return
    await callback.answer("⏳")
    await _seq_save(callback.message, t, state, warehouse, float(last))


@router.callback_query(WhSt.seq_price, WhCb.filter(F.a == "sqs"))
async def seq_skip(callback: CallbackQuery, t: Dict[str, str], state: FSMContext,
                   warehouse: WarehouseService) -> None:
    await callback.answer()
    await _seq_show(callback.message, t, state, warehouse, int((await state.get_data()).get("seq_i", 0)) + 1,
                    edit=True)


# ---------------- 🔎 erkin matn bilan topilgan mahsulot: tezkor tugmalar ----------------
@router.callback_query(WhCb.filter(F.a == "lk"))
async def lookup_action(callback: CallbackQuery, callback_data: WhCb, t: Dict[str, str], user: User,
                        state: FSMContext, store: UserStore, warehouse: WarehouseService) -> None:
    names = (await state.get_data()).get("lookup") or []
    if callback_data.i >= len(names):
        await callback.answer(t["wh_expired"], show_alert=True)
        return
    try:
        product = await warehouse.product(names[callback_data.i], force=True)
    except Exception:
        product = None
    if product is None:
        await callback.answer(t["wh_not_in_catalog"], show_alert=True)
        return
    await callback.answer()
    await state.clear()
    store.clear_awaiting(user.id)
    if callback_data.k == "ed":
        await _show_edit_card(callback.message, t, state, warehouse, product.name, edit=False)
        return
    if callback_data.k == "pr":
        await state.update_data(ed_name=product.name)
        await _ask_edit_price(callback.message, t, state, product, edit=False, warehouse=warehouse)
        return
    if callback_data.k == "adj":
        await _ask_adj(callback.message, t, state, product, edit=False)
        return
    if callback_data.k == "nm":
        await state.update_data(ed_name=product.name)
        await _ask_min(callback.message, t, state, warehouse, product, edit=False)
        return
    await state.update_data(flow=FLOW_OUT if callback_data.k == "out" else FLOW_IN, cart=[])
    await _start_item(callback.message, t, state, warehouse, product, edit=False)


@router.callback_query(WhCb.filter(F.a == "lkadd"))
async def lookup_add(callback: CallbackQuery, t: Dict[str, str], state: FSMContext,
                     warehouse: WarehouseService) -> None:
    query = (await state.get_data()).get("lookup_q")
    if not query:
        await callback.answer(t["wh_expired"], show_alert=True)
        return
    await callback.answer()
    await state.clear()
    await state.update_data(np={"ret": None}, cart=[])
    await _np_set_name(callback.message, t, state, warehouse, query, edit=False)


# ---------------- 📦 karobkadagi miqdor (В упаковке) ----------------
def _pack_prompt(t: Dict[str, str], unit: str) -> str:
    return t["wh_pack_prompt"].format(unit=escape(unit or "шт")) + "\n\n" + t["wh_pack_why"]


def _pack_error(t: Dict[str, str], raw: str, value: Optional[float]) -> Optional[str]:
    """Karobkadagi miqdor: butun son, 0 dan katta."""
    error = _number_error(t, raw, value, "pack")
    if error:
        return error
    if not float(value).is_integer():
        return t["wh_err_pack_int"]
    return None


@router.callback_query(WhSt.np_pack, WhCb.filter(F.a == "pkv"))
async def np_pack_preset(callback: CallbackQuery, callback_data: WhCb, t: Dict[str, str], state: FSMContext,
                         warehouse: WarehouseService) -> None:
    await callback.answer()
    await _np_ask_min(callback.message, t, state, float(max(1, callback_data.i)), edit=True, warehouse=warehouse)


# ---- ✏️ tahrirlash: karobkadagi miqdor ----
async def _apply_pack(target: Message, t: Dict[str, str], state: FSMContext, warehouse: WarehouseService,
                      value: float) -> None:
    await _apply_edit(target, t, state, warehouse, pack=value)


@router.callback_query(WhSt.ed_pack, WhCb.filter(F.a == "epk"))
async def edit_pack_preset(callback: CallbackQuery, callback_data: WhCb, t: Dict[str, str], state: FSMContext,
                           warehouse: WarehouseService) -> None:
    await callback.answer("⏳")
    await _apply_pack(callback.message, t, state, warehouse, float(max(1, callback_data.i)))


@router.message(WhSt.ed_pack, F.text)
async def edit_pack_text(message: Message, t: Dict[str, str], state: FSMContext,
                         warehouse: WarehouseService) -> None:
    value = parse_number(message.text)
    error = _pack_error(t, message.text, value)
    if error:
        await message.answer(error, reply_markup=kb.pack_kb(t, "epk"))
        return
    await _apply_pack(message, t, state, warehouse, value)


# ---- ➕ Kirim davomida: karobkadagi miqdorni shu yerning o'zida o'zgartirish ----
@router.callback_query(WhSt.qty, WhCb.filter(F.a == "chpk"))
async def kirim_change_pack(callback: CallbackQuery, t: Dict[str, str], state: FSMContext) -> None:
    data = await state.get_data()
    cur = data.get("cur") or {}
    if not cur or data.get("flow") != FLOW_IN:
        await callback.answer(t["wh_expired"], show_alert=True)
        return
    await callback.answer()
    await state.set_state(WhSt.kir_pack)
    await state.update_data(kp_val=None)
    await _show(callback.message, t["wh_kp_prompt"].format(name=pn(t, cur["name"]), pack=_n(cur.get("pack") or 1),
                                                           unit=pu(t, cur["unit"])) + "\n\n" + t["wh_pack_why"],
                kb.pack_kb(t, "kpk"), True)


async def _kirim_pack_scope(target: Message, t: Dict[str, str], state: FSMContext, value: float,
                            edit: bool) -> None:
    cur = (await state.get_data()).get("cur") or {}
    await state.update_data(kp_val=value)
    await _show(target, t["wh_kp_scope"].format(name=pn(t, cur.get("name", "")), pack=_n(value),
                                                unit=pu(t, cur.get("unit", ""))), kb.pack_scope_kb(t), edit)


@router.callback_query(WhSt.kir_pack, WhCb.filter(F.a == "kpk"))
async def kirim_pack_preset(callback: CallbackQuery, callback_data: WhCb, t: Dict[str, str],
                            state: FSMContext) -> None:
    await callback.answer()
    await _kirim_pack_scope(callback.message, t, state, float(max(1, callback_data.i)), edit=True)


@router.message(WhSt.kir_pack, F.text)
async def kirim_pack_text(message: Message, t: Dict[str, str], state: FSMContext) -> None:
    value = parse_number(message.text)
    error = _pack_error(t, message.text, value)
    if error:
        await message.answer(error, reply_markup=kb.pack_kb(t, "kpk"))
        return
    await _kirim_pack_scope(message, t, state, value, edit=False)


@router.callback_query(WhSt.kir_pack, WhCb.filter(F.a == "kps"))
async def kirim_pack_apply(callback: CallbackQuery, callback_data: WhCb, t: Dict[str, str], state: FSMContext,
                           warehouse: WarehouseService) -> None:
    data = await state.get_data()
    cur, value = dict(data.get("cur") or {}), data.get("kp_val")
    if not cur or not value:
        await callback.answer(t["wh_expired"], show_alert=True)
        return
    if callback_data.k == "save":
        try:
            await warehouse.update_product(cur["name"], pack=value)     # mahsulotning standart qiymati ham
        except Exception:
            logger.exception("Karobkadagi miqdorni saqlab bo'lmadi")
            await callback.answer(t["wh_save_error"], show_alert=True)
            return
    await callback.answer(t["wh_kp_saved"] if callback_data.k == "save" else t["wh_kp_once"])
    cur["pack"] = value
    cur["mode"] = "unit" if value <= 1 else cur.get("mode", "unit")
    await state.update_data(cur=cur, kp_val=None)
    await _ask_qty(callback.message, t, state, edit=True)              # karobka / dona — shu ekrandagi tugmada


# ---------------- 💰 narxni belgilash / o'zgartirish ----------------
async def _ask_edit_price(target: Message, t: Dict[str, str], state: FSMContext, product: Product,
                          edit: bool, warehouse: Optional[WarehouseService] = None) -> None:
    await state.set_state(WhSt.ed_price)
    await state.update_data(ed_name=product.name)
    current = _n(product.avg_price) if product.avg_price else "—"
    last = None
    if warehouse is not None:
        try:
            warehouse.invalidate()                         # «Приход» qayta o'qiladi: eng pastdagi (oxirgi) narx
            last = await warehouse.last_price(product.name)
        except Exception:
            logger.warning("Oxirgi narxni o'qib bo'lmadi", exc_info=True)
    await _show(target, t["wh_setprice_prompt"].format(name=pn(t, product.name), unit=pu(t, product.unit),
                                                       price=current, last=_n(last) if last else "—"),
                kb.cancel_kb(t), edit)


@router.message(WhSt.ed_price, F.text)
async def edit_price_text(message: Message, t: Dict[str, str], state: FSMContext,
                          warehouse: WarehouseService) -> None:
    await _edprice_value(message, t, state, warehouse, money_input.parse_uzs(message.text))


async def _edprice_value(message: Message, t: Dict[str, str], state: FSMContext, warehouse: WarehouseService,
                         p: "money_input.MoneyParse") -> None:
    value = money_input.legacy_value(p)
    error = _number_error(t, p.raw, value, "price")
    if error:
        await message.answer(error, reply_markup=kb.cancel_kb(t))
        return
    name = (await state.get_data()).get("ed_name", "")
    try:
        res = await warehouse.set_product_price(name, value)
    except NotFoundError:
        await message.answer(t["wh_not_in_catalog"])
        return
    except Exception:
        logger.exception("Narxni yozib bo'lmadi")
        await message.answer(t["wh_save_error"])
        return
    if res.get("no_history"):
        await message.answer(t["wh_setprice_nohist"].format(name=escape(name), price=_n(value)))
    else:
        if res.get("was_unpriced"):
            await _resolve_unpriced(warehouse, {"name": res["name"], "qty": res["qty"],
                                                "iso": res["day"].isoformat() if res.get("day") else ""})
        await message.answer(t["wh_setprice_done"].format(
            name=escape(name), price=_n(value), date=res["day"].strftime("%d.%m.%Y") if res.get("day") else "—",
            qty=_n(res["qty"]), unit=escape(res.get("unit") or ""),
            old=_n(res["old_price"]) if res.get("old_price") else "—",
            avg=_n(res["avg"]) if res.get("avg") is not None else "—", count=res.get("count", 1)))
    await _show_edit_card(message, t, state, warehouse, name, edit=False)


# ---------------- ⚖️ qoldiqni to'g'rilash (inventarizatsiya) ----------------
async def _ask_adj(target: Message, t: Dict[str, str], state: FSMContext, product: Product, edit: bool) -> None:
    await state.set_state(WhSt.ed_adj)
    await state.update_data(ed_name=product.name)
    await _show(target, t["wh_adj_prompt"].format(name=pn(t, product.name), stock=_n(product.stock),
                                                  unit=pu(t, product.unit)), kb.cancel_kb(t), edit)


@router.message(WhSt.ed_adj, F.text)
async def adjust_text(message: Message, t: Dict[str, str], state: FSMContext,
                      warehouse: WarehouseService, bot: Optional[Bot] = None,
                      repo: Optional[UserRepository] = None, user: Optional[User] = None) -> None:
    """+N — «Приход» ga tuzatish qatori, -N — «Расход» ga (qoldiq manfiy bo'lib qolmaydi)."""
    raw = (message.text or "").strip()
    value = parse_number(raw)
    if value is None:
        await message.answer(t["wh_adj_nan"].format(raw=escape(raw[:30])), reply_markup=kb.cancel_kb(t))
        return
    if abs(value) < 1e-9:
        await message.answer(t["wh_adj_zero"], reply_markup=kb.cancel_kb(t))
        return
    if abs(value) > 10**9:
        await message.answer(t["wh_adj_big"], reply_markup=kb.cancel_kb(t))
        return
    name = (await state.get_data()).get("ed_name", "")
    try:
        product = await warehouse.product(name, force=True)          # Google Sheets dagi eng so'nggi qoldiq
    except Exception:
        logger.exception("Katalogni o'qib bo'lmadi")
        await message.answer(t["error"])
        return
    if product is None:
        await message.answer(t["wh_not_in_catalog"])
        return
    if product.stock + value < -1e-9:
        await message.answer(t["neg_stock_block"].format(product=pn(t, product.name), stock=_n(max(product.stock, 0)),
                                                         unit=pu(t, product.unit), qty=_n(abs(value))),
                             reply_markup=kb.cancel_kb(t))
        return
    try:
        # Приход / Расход ga tuzatish qatori, keshlar tozalanadi, formula yangi qiymatni ko'rsatguncha qayta o'qiladi
        async with undo.operation(undo.tap_id("j", message), "adjust", user.id if user else None) as op:
            _old, _d, new_stock = await warehouse.adjust_stock(product.name, delta=value)
        sheet, note = (warehouse.inflow_tab, ADJ_IN_NOTE) if value > 0 else (warehouse.outflow_tab, ADJ_OUT_NOTE)
    except undo.Duplicate:
        return
    except Exception:
        logger.exception("Qoldiqni to'g'rilab bo'lmadi")
        await message.answer(t["wh_save_error"])
        return
    if value < 0:                                            # ⚖️ manfiy tuzatish — qoldiq kamaydi
        await _send_low_alert(bot, repo, user, [product.name], warehouse)
    delta = ("+" if value > 0 else "−") + _n(abs(value))
    await message.answer(t["wh_adj_done"].format(name=pn(t, product.name), old=_n(product.stock), new=_n(new_stock),
                                                 unit=pu(t, product.unit), delta=delta, sheet=escape(sheet),
                                                 note=escape(note)), reply_markup=undo.with_undo(t, op))
    await _show_edit_card(message, t, state, warehouse, product.name, edit=False)


# ---------------- 🎞 Кромка ПВХ: o'lcham -> mavjud rang (faqat tugma) -> ➕ yangi kromka ----------------
async def _krm_products(warehouse: WarehouseService, size: str, force: bool = False) -> List[Product]:
    items = [p for p in await warehouse.catalog(force) if kromka.matches_size(p.name, size)]
    return sorted(items, key=lambda p: kromka.color_of(p.name).casefold())


def _krm_labels(t: Dict[str, str], items: List[Product], size: str) -> List[str]:
    lang = _lang(t)
    return [t["wh_krm_color_btn"].format(color=localize_product_name(kromka.color_of(p.name), lang) or "—", size=size,
                                         stock=_n(p.stock), unit=localize_unit(p.unit, lang)) for p in items]


async def _krm_sizes(target: Message, t: Dict[str, str], state: FSMContext, edit: bool, warehouse=None) -> None:
    total = 0
    if warehouse is not None:
        try:
            total = len(await warehouse.products_in(kromka.CATEGORY))
        except Exception:
            logger.exception("Kromkalarni o'qib bo'lmadi")
    await state.set_state(WhSt.krm_size)
    await state.update_data(view="pick")
    await _show(target, t["wh_krm_size"], kb.kromka_size_kb(t, kromka.SIZES, total), edit)


@router.callback_query(WhSt.krm_size, WhCb.filter(F.a == "krl"))
async def kromka_all(callback: CallbackQuery, t: Dict[str, str], state: FSMContext, warehouse: WarehouseService) -> None:
    """📋 Bo'limdagi hamma kromka («Kromka PVX» va «Кромка ПВХ» birga, o'lchamidan qat'i nazar)."""
    names = [p.name for p in await warehouse.products_in(kromka.CATEGORY)]
    await callback.answer()
    await state.set_state(WhSt.search)
    await state.update_data(opts=names, cats=[kromka.CATEGORY], cat=0, view="pick")
    await _show_products_page(callback.message, t, state, warehouse, 0)


async def _krm_colors(target: Message, t: Dict[str, str], state: FSMContext, warehouse: WarehouseService,
                      size: str, edit: bool) -> None:
    try:
        items = await _krm_products(warehouse, size)
    except Exception:
        logger.exception("Katalogni o'qib bo'lmadi")
        await target.answer(t["error"])
        return
    names = [p.name for p in items]
    await state.set_state(WhSt.krm_color)
    await state.update_data(krm_size=size, krm_opts=names, opts=names, view="pick")
    text = t["wh_krm_colors" if items else "wh_krm_colors_empty"].format(size=size)
    lite = bool((await state.get_data()).get("lite"))
    await _show(target, text, kb.kromka_colors_kb(t, _krm_labels(t, items, size), size, allow_new=not lite), edit)


async def _krm_new_prompt(target: Message, t: Dict[str, str], state: FSMContext, warehouse: WarehouseService,
                          edit: bool) -> None:
    size = (await state.get_data()).get("krm_size") or kromka.SIZES[0]
    try:
        items = await _krm_products(warehouse, size)
    except Exception:
        items = []
    await state.set_state(WhSt.krm_new)
    await state.update_data(krm_opts=[p.name for p in items])
    text = t["wh_krm_new_prompt"].format(size=size) + (t["wh_krm_new_ref"] if items else "")
    await _show(target, text, kb.kromka_ref_kb(t, _krm_labels(t, items, size)), edit)


async def _krm_route(target: Message, t: Dict[str, str], state: FSMContext, warehouse: WarehouseService,
                     text: str, edit: bool) -> None:
    """Matnda o'lcham bo'lsa — darhol ranglar, bo'lmasa — o'lcham tanlovi."""
    size = kromka.parse_size(text)
    if size:
        await _krm_colors(target, t, state, warehouse, size, edit)
    else:
        await _krm_sizes(target, t, state, edit, warehouse)


@router.callback_query(StateFilter(WhSt), WhCb.filter(F.a == "krm"))
async def kromka_open(callback: CallbackQuery, t: Dict[str, str], state: FSMContext, warehouse=None) -> None:
    if (await state.get_data()).get("flow") not in (FLOW_IN, FLOW_OUT):
        await callback.answer(t["wh_expired"], show_alert=True)
        return
    await callback.answer()
    await _krm_sizes(callback.message, t, state, edit=True, warehouse=warehouse)


@router.callback_query(WhSt.krm_size, WhCb.filter(F.a == "krs"))
async def kromka_size(callback: CallbackQuery, callback_data: WhCb, t: Dict[str, str], state: FSMContext,
                      warehouse: WarehouseService) -> None:
    if callback_data.i >= len(kromka.SIZES):
        await callback.answer(t["wh_expired"], show_alert=True)
        return
    await callback.answer()
    await _krm_colors(callback.message, t, state, warehouse, kromka.SIZES[callback_data.i], edit=True)


@router.message(WhSt.krm_size, F.text)
async def kromka_size_text(message: Message, t: Dict[str, str], state: FSMContext,
                           warehouse: WarehouseService) -> None:
    size = kromka.parse_size(message.text)
    if size:
        await _krm_colors(message, t, state, warehouse, size, edit=False)
        return
    await message.answer(t["wh_krm_size_hint"], reply_markup=kb.kromka_size_kb(t, kromka.SIZES))


@router.callback_query(StateFilter(WhSt.krm_color, WhSt.krm_new), WhCb.filter(F.a == "krc"))
async def kromka_pick(callback: CallbackQuery, callback_data: WhCb, t: Dict[str, str], state: FSMContext,
                      warehouse: WarehouseService) -> None:
    opts = (await state.get_data()).get("krm_opts") or []
    if callback_data.i >= len(opts):
        await callback.answer(t["wh_expired"], show_alert=True)
        return
    await callback.answer()
    await state.update_data(opts=opts)
    await _pick(callback.message, t, state, warehouse, opts[callback_data.i], edit=True)


@router.message(WhSt.krm_color, F.text)
async def kromka_color_text(message: Message, t: Dict[str, str], state: FSMContext,
                            warehouse: WarehouseService) -> None:
    """Rangni yozib bo'lmaydi: faqat mavjud rang tugmasi yoki «➕ Yangi kromka qo'shish»."""
    size = (await state.get_data()).get("krm_size") or kromka.SIZES[0]
    await message.answer(t["wh_krm_strict"])
    await _krm_colors(message, t, state, warehouse, size, edit=False)


@router.callback_query(WhSt.krm_color, WhCb.filter(F.a == "krn"))
async def kromka_new(callback: CallbackQuery, t: Dict[str, str], state: FSMContext,
                     warehouse: WarehouseService) -> None:
    await callback.answer()
    await _krm_new_prompt(callback.message, t, state, warehouse, edit=True)


@router.message(WhSt.krm_new, F.text)
async def kromka_new_name(message: Message, t: Dict[str, str], state: FSMContext,
                          warehouse: WarehouseService) -> None:
    data = await state.get_data()
    size = data.get("krm_size") or kromka.SIZES[0]
    color = kromka.clean_color(clean_text(message.text, 60))
    try:
        catalog = await warehouse.catalog(force=True)
    except Exception:
        logger.exception("Katalogni o'qib bo'lmadi")
        await message.answer(t["error"])
        return
    items = sorted((p for p in catalog if kromka.matches_size(p.name, size)),
                   key=lambda p: kromka.color_of(p.name).casefold())
    await state.update_data(krm_opts=[p.name for p in items])
    ref = kb.kromka_ref_kb(t, _krm_labels(t, items, size))
    if not color:
        await message.answer(t["wh_krm_bad_name"], reply_markup=ref)
        return
    name = kromka.build_name(color, size)
    dup = exact_match(name, [p.name for p in catalog]) or next(
        (p.name for p in items if normalize(kromka.color_of(p.name)) == normalize(color)), None)
    if dup:
        await message.answer(t["wh_krm_dup"].format(name=escape(dup)), reply_markup=ref)
        return
    try:
        await warehouse.add_category(kromka.CATEGORY)
    except Exception:
        logger.warning("Kategoriyani qo'shib bo'lmadi", exc_info=True)
    flow = data.get("flow")
    # kategoriya / birlik / karobka avtomatik: faqat Мин. норматив so'raladi, keyin tasdiqlash
    await state.update_data(np={"ret": flow if flow in (FLOW_IN, FLOW_OUT) else None, "name": name,
                                "cat": kromka.CATEGORY, "unit": kromka.UNIT, "pack": 1.0, "krm": size})
    await _np_ask_min(message, t, state, 1.0, edit=False, warehouse=warehouse)


# ---------------- eskirgan tugmalar ----------------
@router.callback_query(WhCb.filter())
async def expired(callback: CallbackQuery, t: Dict[str, str]) -> None:
    await callback.answer(t["wh_expired"], show_alert=True)
