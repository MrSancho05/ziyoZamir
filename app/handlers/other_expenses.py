"""🧾 Boshqa xarajatlar (ombor tovarlariga aloqasiz): benzin, xona/ofis, transport, ta'mirlash ...

Faqat sklad nazoratchisi va admin. Oqim: kategoriya -> izoh -> summa -> «Прочие расходы» varag'iga yoziladi.
Har qadamda ⬅️ Orqaga va ❌ Bekor qilish."""
from __future__ import annotations

import asyncio
import logging
from app.services.textfix import esc as escape
from typing import Dict, List

from aiogram import F, Router
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.filters import StateFilter
from aiogram.filters.callback_data import CallbackData
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import BufferedInputFile, CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

from app.core.permissions import Permission, Role
from app.filters.permission import HasPermission
from app.keyboards.hubs import bare, up
from app.locales.texts import all_texts, menu_texts
from app.models import User
from app.services import undo
from app.services.other_expenses import DEFAULT_CATEGORIES, category_label
from app.services.payroll import fmt_money
from app.services import money_input
from app.services.warehouse import WarehouseService, clean_text

logger = logging.getLogger(__name__)
router = Router(name="other_expenses")
router.message.filter(HasPermission(Permission.MANAGE_WAREHOUSE))
router.callback_query.filter(HasPermission(Permission.MANAGE_WAREHOUSE))


class ExCb(CallbackData, prefix="ox"):
    a: str
    i: int = 0


class ExSt(StatesGroup):
    cat = State()
    desc = State()
    amount = State()


def _b(text: str, a: str, i: int = 0) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=ExCb(a=a, i=i).pack())


def _nav(t: Dict[str, str], back: bool = True) -> List[InlineKeyboardButton]:
    return ([_b(t["wh_btn_step_back"], "back")] if back else []) + [_b(t["wh_btn_cancel"], "cancel")]


def _kb(buttons: List[InlineKeyboardButton], nav: List[List[InlineKeyboardButton]], cols: int = 2) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for b in buttons:
        kb.add(b)
    kb.adjust(cols)
    for row in nav:
        kb.row(*row)
    return kb.as_markup()


async def _show(target: Message, text: str, markup, edit: bool) -> None:
    if edit:
        try:
            await target.edit_text(text, reply_markup=markup)
            return
        except Exception:
            pass
    await target.answer(text, reply_markup=markup)


def _lang(t: Dict[str, str]) -> str:
    return t.get("lang_code", "uz")


@router.message(StateFilter(ExSt), F.text.in_(menu_texts()) | F.text.startswith("/"))
async def leave_on_menu(message: Message, state: FSMContext) -> None:
    await state.clear()
    raise SkipHandler()


async def _menu(target: Message, t: Dict[str, str], state: FSMContext, warehouse: WarehouseService,
                edit: bool, admin: bool = False) -> None:
    await state.clear()
    lines = [t["ox_title"]]
    if warehouse.other is not None:
        try:
            today = warehouse.today()
            s = await warehouse.other.summary(today, today)
            lines += ["", t["ox_today"].format(total=fmt_money(int(round(s.total))), n=s.count)]
            lines += [f"• {escape(category_label(r.category, _lang(t)), quote=False)} — {fmt_money(int(round(r.amount)))} · "
                      f"{escape(r.description)}" for r in s.rows[-10:]]
        except Exception:
            logger.exception("«Прочие расходы» ni o'qib bo'lmadi")
    lines += ["", t["ox_hint"]]
    buttons = [_b(t["ox_btn_add"], "add")]
    if admin:                                       # 📄 🥗 oylik oziq-ovqat PDF — qo'lda Bossga yuborish
        buttons.append(_b(t["ox_btn_food_pdf"], "fpdf"))
    await _show(target, "\n".join(lines), _kb(buttons, [[up(t, "other")]], cols=1), edit)


@router.message(F.text.in_(all_texts("btn_other_exp")))
async def open_menu(message: Message, t: Dict[str, str], state: FSMContext, warehouse: WarehouseService,
                    user: User) -> None:
    await _menu(message, t, state, warehouse, edit=False, admin=user.role == Role.ADMIN)


def _is_food_input(*texts: str) -> bool:
    """🥗 Oziq-ovqat «Boshqa xarajatlar» ga yozilmaydi — faqat 🥗 Oziq-ovqat xarajati / AI orqali."""
    from app.services.resolve import is_food, is_food_label
    return any(x and (is_food_label(x) or is_food(x)) for x in texts)


async def _ask_cat(target: Message, t: Dict[str, str], state: FSMContext, edit: bool) -> None:
    await state.set_state(ExSt.cat)
    lang = _lang(t)
    buttons = [_b(category_label(c, lang), "cat", i) for i, (c, _uz, _ru) in enumerate(DEFAULT_CATEGORIES)
               if not _is_food_input(c)]                  # 🥗 Oziq-ovqat bu menyuda YO'Q
    await _show(target, t["ox_cat_prompt"], _kb(buttons, [_nav(t)]), edit)


async def _redirect_food(message: Message, t: Dict[str, str], user: User, state: FSMContext, shop,
                         warehouse: WarehouseService, desc: str, value: float | None) -> None:
    """🥗 Boshqa xarajatlar ichida oziq-ovqat yozildi: summa bo'lsa — yagona oziq-ovqat hisobiga (Магазин +
    «Озиқ-овқат» qarzi, tx_id) yoziladi; bo'lmasa — 🥗 tugmasiga yo'naltiriladi."""
    await state.clear()
    led = getattr(shop, "food_sync", None)
    if value and led is not None and hasattr(led, "add"):
        try:
            async with undo.operation(undo.tap_id("x", message), "food", user.id) as op:
                await led.add(warehouse.today(), float(value), desc, user.full_name)   # Asia/Tashkent bugun
            await message.answer(t["ox_food_saved"].format(amount=fmt_money(int(round(value))), desc=escape(desc)),
                                 reply_markup=undo.with_undo(t, op))
            return
        except undo.Duplicate:
            return
        except Exception:
            logger.exception("🥗 Oziq-ovqatga yo'naltirib bo'lmadi")
    await message.answer(t["ox_food_redirect"])


@router.callback_query(ExCb.filter(F.a == "add"))
async def start_add(callback: CallbackQuery, t: Dict[str, str], state: FSMContext) -> None:
    await callback.answer()
    await state.update_data(ox={})
    await _ask_cat(callback.message, t, state, edit=True)


async def _ask_desc(target: Message, t: Dict[str, str], state: FSMContext, edit: bool) -> None:
    ox = (await state.get_data()).get("ox") or {}
    await state.set_state(ExSt.desc)
    await _show(target, t["ox_desc_prompt"].format(cat=escape(category_label(ox.get("cat", ""), _lang(t)), quote=False)),
                _kb([_b(t["ox_btn_nodesc"], "nodesc")], [_nav(t)]), edit)


@router.callback_query(ExSt.cat, ExCb.filter(F.a == "cat"))
async def pick_cat(callback: CallbackQuery, callback_data: ExCb, t: Dict[str, str], state: FSMContext) -> None:
    if callback_data.i >= len(DEFAULT_CATEGORIES):
        await callback.answer()
        return
    await callback.answer()
    await state.update_data(ox={"cat": DEFAULT_CATEGORIES[callback_data.i][0]})
    await _ask_desc(callback.message, t, state, edit=True)


@router.message(ExSt.cat, F.text)
async def type_cat(message: Message, t: Dict[str, str], state: FSMContext) -> None:
    cat = clean_text(message.text, 40)
    if cat and _is_food_input(cat):                  # 🥗 qo'lda «Oziq-ovqat» yozildi — 🥗 bo'limiga
        await state.clear()
        await message.answer(t["ox_food_redirect"])
        return
    if cat:
        await state.update_data(ox={"cat": cat})
        await _ask_desc(message, t, state, edit=False)


async def _ask_amount(target: Message, t: Dict[str, str], state: FSMContext, edit: bool) -> None:
    await state.set_state(ExSt.amount)
    await _show(target, t["ox_amount_prompt"], _kb([], [_nav(t)]), edit)


@router.callback_query(ExSt.desc, ExCb.filter(F.a == "nodesc"))
async def skip_desc(callback: CallbackQuery, t: Dict[str, str], state: FSMContext) -> None:
    """⏭ Izohsiz: izoh o'rniga xarajat turi yoziladi (jadvalda bo'sh katak qolmaydi)."""
    await callback.answer()
    ox = dict((await state.get_data()).get("ox") or {})
    ox["desc"] = bare(category_label(ox.get("cat", ""), "uz")) or "—"
    await state.update_data(ox=ox)
    await _ask_amount(callback.message, t, state, edit=True)


@router.message(ExSt.desc, F.text)
async def type_desc(message: Message, t: Dict[str, str], state: FSMContext) -> None:
    desc = clean_text(message.text, 200)
    if len(desc) < 2:
        await message.answer(t["ox_desc_short"], reply_markup=_kb([], [_nav(t)]))
        return
    ox = dict((await state.get_data()).get("ox") or {})
    ox["desc"] = desc
    await state.update_data(ox=ox)
    await _ask_amount(message, t, state, edit=False)


@router.message(ExSt.amount, F.text)
async def type_amount(message: Message, t: Dict[str, str], user: User, state: FSMContext,
                      warehouse: WarehouseService, shop=None) -> None:
    await _save_amount(message, t, user, state, warehouse, money_input.parse_uzs(message.text), shop)


async def _save_amount(message: Message, t: Dict[str, str], user: User, state: FSMContext,
                       warehouse: WarehouseService, p: "money_input.MoneyParse", shop=None) -> None:
    value = float(p.amount) if p.status == money_input.OK else None
    if value is None or value <= 0 or value > 10**12:
        key = "ox_amount_nan" if p.reason in ("nan", "") else "ox_amount_bad"
        await message.answer(t[key].format(raw=escape(p.raw[:30])), reply_markup=_kb([], [_nav(t)]))
        return
    ox = (await state.get_data()).get("ox") or {}
    if not ox.get("cat") or not ox.get("desc") or warehouse.other is None:
        await state.clear()
        await message.answer(t["wh_expired"])
        return
    if _is_food_input(ox["cat"], ox["desc"]):          # 🥗 avto-yo'naltirish: Магазин + «Озиқ-овқат» qarzi
        await _redirect_food(message, t, user, state, shop, warehouse, ox["desc"], value)
        return
    try:
        async with undo.operation(undo.tap_id("x", message), "other", user.id) as op:
            await warehouse.other.add(warehouse.today(), ox["cat"], ox["desc"], value, user.full_name)
    except undo.Duplicate:
        return
    except Exception:
        logger.exception("«Прочие расходы» ga yozib bo'lmadi")
        await message.answer(t["wh_save_error"])
        return
    await state.clear()
    await message.answer(
        t["ox_saved"].format(cat=escape(category_label(ox["cat"], _lang(t)), quote=False), desc=escape(ox["desc"]),
                             amount=fmt_money(int(round(value))), tab=escape(warehouse.other.tab)),
        reply_markup=undo.with_undo(t, op, _kb([_b(t["ox_btn_more"], "add")], [[up(t, "other")]])))


@router.callback_query(StateFilter(ExSt), ExCb.filter(F.a == "back"))
async def step_back(callback: CallbackQuery, t: Dict[str, str], state: FSMContext,
                    warehouse: WarehouseService, user: User) -> None:
    await callback.answer()
    st = await state.get_state()
    if st == ExSt.amount.state:
        await _ask_desc(callback.message, t, state, edit=True)
    elif st == ExSt.desc.state:
        await _ask_cat(callback.message, t, state, edit=True)
    else:
        await _menu(callback.message, t, state, warehouse, edit=True, admin=user.role == Role.ADMIN)


@router.callback_query(ExCb.filter(F.a == "cancel"))
async def cancel(callback: CallbackQuery, t: Dict[str, str], state: FSMContext) -> None:
    await state.clear()
    await callback.answer()
    await _show(callback.message, t["wh_cancelled"], None, True)


@router.callback_query(ExCb.filter(F.a == "fpdf"))
async def food_pdf(callback: CallbackQuery, t: Dict[str, str], user: User, warehouse: WarehouseService,
                   repo=None, debts=None) -> None:
    """📄 🥗 Joriy oy oziq-ovqat xarajati PDF: Bossga (Admin nusxasi bilan) va tugmani bosgan Adminga."""
    if user.role != Role.ADMIN:
        await callback.answer(t["fr_admin_only"], show_alert=True)
        return
    if debts is None or repo is None:
        await callback.answer(t["wh_save_error"], show_alert=True)
        return
    await callback.answer(t["fr_building"])
    from app.services.store_report import build_pdf, collect, filename, send_month_report
    today = warehouse.today()
    tz = getattr(warehouse, "_tz", None)
    try:
        n = await send_month_report(callback.bot, repo, debts, today.year, today.month, tz)
        rep = await collect(debts, today.year, today.month)
        await callback.message.answer_document(
            BufferedInputFile(await asyncio.to_thread(build_pdf, t, _lang(t), rep, tz), filename=filename(today.year, today.month)),
            caption=t["fr_sent"].format(n=n) if n else t["fr_sent_none"])
    except Exception:
        logger.exception("Oylik oziq-ovqat PDF ni yuborib bo'lmadi")
        await callback.message.answer(t["error"])


@router.callback_query(ExCb.filter())
async def expired(callback: CallbackQuery, t: Dict[str, str]) -> None:
    await callback.answer(t["wh_expired"], show_alert=True)
