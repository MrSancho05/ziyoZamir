"""🧸 Oddiy menyular: ⚙️ Qo'shimcha / 🛠 Boshqaruv / 📈 Hisobot va AI maslahat / ⬅️ Asosiy menyu,
📊 Jonli Dashboard, 💳 Do'konlar qarzi (+ 📄 hisob varaqasi PDF), 💰 Mening hisobim, 📅 Yangi yilga o'tish."""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from app.services.textfix import drop_zero_skipped
from app.services.textfix import esc as escape
from typing import Dict, Optional

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.filters.callback_data import CallbackData
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import BufferedInputFile, CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from app.core.permissions import Permission, Role, has_permission
from app.keyboards.reply import main_menu_kb, ops_menu_kb, second_menu_kb
from app.locales.texts import all_texts
from app.models import User

logger = logging.getLogger(__name__)
router = Router(name="menus")


class MnCb(CallbackData, prefix="mn"):
    """a = st (do'kon hisoboti) | sp (PDF hisob varaqasi) | ov (umumiy) | ro (yangi yil) | rok (tasdiq);
    i — do'kon indeksi; y — yil."""
    a: str
    i: int = 0
    y: int = 0


class SpCb(CallbackData, prefix="spr"):
    """📈 Do'kon bo'yicha davrli xarajat hisoboti (🥗 Oziq-ovqat UX). s — faol do'kon indeksi (-1 — barcha);
    a = m (davr menyusi) | tf (davr) | go (mavsum tanlandi) | nav (oldingi / keyingi) | tog (Batafsil <-> Qisqacha);
    o — offset (0 joriy, -1 oldingi ...); md — b (qisqacha) | d (batafsil); y — hisobot sanasi (YYYYMMDD)."""
    s: int = -1
    a: str = "m"
    tf: str = ""
    se: int = 0
    o: int = 0
    md: str = "b"
    y: int = 0


async def _report_list(debts):
    """💳 Hisobot ro'yxatlari (Do'konlar qarzi, do'kon hisoboti, PDF): faqat FAOL do'konlar — 0 uzs (hali
    xaridi / to'lovi yo'q) do'konlar ko'rsatilmaydi (ular tanlov tugmalarida qoladi)."""
    fn = getattr(debts, "active_balances", None)
    if fn is not None:
        return await fn()
    return await debts.balances(include_closed=True)


def _n(x) -> str:
    return f"{round(float(x or 0)):,}".replace(",", " ")


def _d(iso: str) -> str:
    return f"{iso[8:10]}.{iso[5:7]}.{iso[:4]}" if iso and len(iso) >= 10 else (iso or "—")


@router.message(F.text.in_(all_texts("btn_more") | all_texts("btn_manage")))
async def open_second(message: Message, t: Dict[str, str], user: User, state: FSMContext) -> None:
    await state.clear()
    key = "menu_manage_title" if user.role == Role.ADMIN else "menu_more_title"
    await message.answer(t[key], reply_markup=second_menu_kb(t, user.role, user.real_role))
    from app.services import test_mode
    if test_mode.is_on() and user.role == Role.ADMIN and has_permission(user.role, Permission.MANAGE_USERS):
        text, kb = test_mode_card(t)                 # jonli rejimda hech qachon ko'rinmaydi (go_live)
        await message.answer(text, reply_markup=kb)


# ---------------- ichki sinov kartasi (router ga ulanmagan — foydalanuvchi ocha olmaydi) ----------------
def test_mode_card(t: Dict[str, str]):
    from app.services import test_mode
    on = test_mode.is_on()
    text = t["test_mode_status_on"] if on else t["test_mode_status_off"]
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
        text=t["test_mode_btn_on"] if on else t["test_mode_btn_off"], callback_data=MnCb(a="tm").pack())]])
    return text, kb


async def test_mode_cmd(message: Message, t: Dict[str, str], user: User) -> None:
    if not has_permission(user.role, Permission.MANAGE_USERS):
        await message.answer(t["no_permission"])
        return
    text, kb = test_mode_card(t)
    await message.answer(text, reply_markup=kb)


async def test_mode_toggle(callback: CallbackQuery, t: Dict[str, str], user: User) -> None:
    from app.services import test_mode
    if not has_permission(user.role, Permission.MANAGE_USERS):
        await callback.answer(t["no_permission"], show_alert=True)
        return
    on = await test_mode.set_on(not test_mode.is_on())
    await callback.answer(t["test_mode_now_on"] if on else t["test_mode_now_off"])
    text, kb = test_mode_card(t)
    try:
        await callback.message.edit_text(text, reply_markup=kb)
    except Exception:
        await callback.message.answer(text, reply_markup=kb)


@router.message(F.text.in_(all_texts("btn_ops")))
async def open_ops(message: Message, t: Dict[str, str], user: User, state: FSMContext) -> None:
    """⚙️ Operatsiyalar (Boss): 📥 Kirim / 📤 Chiqim / 🍽 Oziq-ovqat xarajatlari — har biri o'z bo'limiga olib boradi."""
    await state.clear()
    kb = ops_menu_kb(t, user.role)
    if kb is None:                                   # boshqa rol: eski klaviatura / qo'lda yozilgan matn
        await message.answer(t["no_permission"], reply_markup=main_menu_kb(t, user.role, user.real_role))
        return
    await message.answer(t["menu_ops_title"], reply_markup=kb)


@router.message(F.text.in_(all_texts("btn_main_back") | all_texts("btn_ops_back")))
async def back_main(message: Message, t: Dict[str, str], user: User, state: FSMContext) -> None:
    await state.clear()
    await message.answer(t["menu_main_title"], reply_markup=main_menu_kb(t, user.role, user.real_role))


# ---------------- 📈 Hisobot (Admin) / 📈 Hisobot va AI maslahat (Boss) ----------------
@router.message(F.text.in_(all_texts("btn_report_ai") | all_texts("btn_report")))
async def report_ai(message: Message, t: Dict[str, str], user: User, state: FSMContext, warehouse=None,
                    flows=None, shop=None, debts=None, settings=None) -> None:
    if not has_permission(user.role, Permission.VIEW_EXPENSES):          # 📈 moliyaviy maslahat: Admin va Boss
        await message.answer(t["no_permission"])
        return
    await state.clear()
    from app.services.advisor import advice_text, snapshot
    advice = user.role == Role.BOSS                  # 🤖 maslahatlar — faqat Boss; Admin — ko'rsatkichlar
    tz = getattr(settings, "timezone", None)
    today = datetime.now(tz).date() if tz else datetime.now().date()
    try:
        snap = await snapshot(warehouse, flows, shop, debts, today)
        text = advice_text(t, snap, tips=advice)
    except Exception:
        logger.exception("Biznes maslahat tayyorlanmadi")
        text = t["error"]
    await message.answer(text + "\n\n" + t["adv_more" if advice else "rep_state_more"], reply_markup=second_menu_kb(t, user.role, user.real_role))


# ---------------- 💳 Do'konlar qarzi ----------------
@router.message(F.text.in_(all_texts("btn_debts")))
async def debts_menu(message: Message, t: Dict[str, str], user: User, debts=None) -> None:
    if not has_permission(user.role, Permission.VIEW_DEBTS) or debts is None:
        await message.answer(t["no_permission"])
        return
    bals = await _report_list(debts)
    if not bals:
        manage = _manage_rows(t, user)         # 🏪 birinchi do'konni tugma bilan qo'shish mumkin
        await message.answer(t["debts_menu_empty"], reply_markup=InlineKeyboardMarkup(inline_keyboard=manage) if manage else None)
        return
    total = sum(b.debt for b in bals if b.debt > 0)
    lines = [t["debts_menu_title"].format(total=_n(total), n=sum(1 for b in bals if b.debt > 0)), ""]
    for b in bals[:30]:
        if b.debt > 0.009:
            lines.append(t["debts_menu_line"].format(store=escape(b.store), debt=_n(b.debt),
                                                     paid=_n(b.cycle_paid), bought=_n(b.cycle_purchased)))
        else:
            lines.append(t["debts_menu_closed"].format(store=escape(b.store), date=_d(b.last_closed)))
    rows = [[InlineKeyboardButton(text=f"📄 {b.store}"[:60], callback_data=MnCb(a="st", i=i).pack())]
            for i, b in enumerate(bals[:30])]
    overall = [[InlineKeyboardButton(text=t["btn_overall_report"], callback_data=MnCb(a="ov").pack())],
               [InlineKeyboardButton(text=t["btn_all_period"], callback_data=SpCb(s=-1, a="m").pack())]]
    await message.answer("\n".join(lines) + "\n\n" + t["debts_menu_hint"],
                         reply_markup=InlineKeyboardMarkup(inline_keyboard=_debt_ops_row(t, user) + overall
                                                           + _manage_rows(t, user) + rows))


# ---------------- 🏪 Do'kon qarzi / ✅ Qarz yopish (tugmalar: Boss, Admin, Sklad) ----------------
class DebtSt(StatesGroup):
    amount = State()


def _manage_rows(t: Dict[str, str], user: User) -> list:
    from app.handlers.debt_manage import entry_points
    return entry_points(t, user)


def _debt_ops_row(t: Dict[str, str], user: User) -> list:
    row = []
    if has_permission(user.role, Permission.RECORD_OPS):
        row.append(InlineKeyboardButton(text=t["dm_btn_buy"], callback_data=MnCb(a="dp").pack()))
    if has_permission(user.role, Permission.MANAGE_DEBTS):
        row.append(InlineKeyboardButton(text=t["dm_btn_close"], callback_data=MnCb(a="dc").pack()))
    return [row] if row else []


async def _send_drafts(message: Message, t: Dict[str, str], user: User, ai_agent, tool: str, args: dict) -> None:
    """Qoralama kartasi (✅ Tasdiqlash / ❌ Bekor) — AI bilan bir xil vosita, Gemini chaqirilmaydi."""
    from app.handlers.ai_confirm import card_text, draft_kb
    from app.services.ai_agent import Ctx
    if ai_agent is None:
        await message.answer(t["error"])
        return
    ctx = Ctx(user.id, user.role, t.get("lang_code", "uz"), user.full_name)
    res = await ai_agent.run_tool(tool, args, ctx, trusted=True)
    if not ctx.drafts:
        msg = res.get("message") if isinstance(res, dict) else None
        await message.answer(escape(str(msg)) if msg else t["ai_fail_generic"])
        return
    for d in ctx.drafts:
        await message.answer(card_text(t, d), reply_markup=draft_kb(t, d))


@router.callback_query(MnCb.filter(F.a.in_({"dp", "dc"})))
async def debt_ops_pick(callback: CallbackQuery, callback_data: MnCb, t: Dict[str, str], user: User,
                        debts=None) -> None:
    perm = Permission.RECORD_OPS if callback_data.a == "dp" else Permission.MANAGE_DEBTS
    if not has_permission(user.role, perm) or debts is None:
        await callback.answer(t["no_permission"], show_alert=True)
        return
    await callback.answer()
    bals = await _pick_list(debts, callback_data.a)
    if not bals:
        await callback.message.answer(t["dm_none_open"])
        return
    rows = [[InlineKeyboardButton(text=(f"🏪 {b.store} — {_n(b.debt)}" if b.debt > 0.009 else f"🏪 {b.store}")[:60],
                                  callback_data=MnCb(a=callback_data.a + "s", i=i).pack())]
            for i, b in enumerate(bals[:40])]
    await callback.message.answer(t["dm_pick_store"], reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


async def _pick_list(debts, action: str):
    """🏪 Tugmalar ro'yxati: «dp» (Do'kon qarzi) — kanonik reyestr tartibida (6 ta standart -> oxirgi ishlatilgan ->
    alifbo), yangi qo'shilgan do'kon ham darhol ko'rinadi; «dc» (Qarz yopish) — faqat qarzi borlar."""
    bals = await debts.balances(include_closed=True)
    if action in ("dc", "dcs"):
        return [b for b in bals if b.debt > 0.009]
    from app.services.supplier_debts import StoreBalance, _key
    by_key = {_key(b.store): b for b in bals}
    order = await debts.ordered_stores() if hasattr(debts, "ordered_stores") else [b.store for b in bals]
    out = [by_key.get(_key(n)) or StoreBalance(n, 0.0, 0.0, "") for n in order]
    seen = {_key(b.store) for b in out}
    return out + [b for b in bals if _key(b.store) not in seen]


@router.callback_query(MnCb.filter(F.a.in_({"dps", "dcs"})))
async def debt_ops_store(callback: CallbackQuery, callback_data: MnCb, t: Dict[str, str], user: User,
                         state: FSMContext, debts=None, ai_agent=None) -> None:
    perm = Permission.RECORD_OPS if callback_data.a == "dps" else Permission.MANAGE_DEBTS
    if not has_permission(user.role, perm) or debts is None:
        await callback.answer(t["no_permission"], show_alert=True)
        return
    bals = await _pick_list(debts, callback_data.a)
    if callback_data.i >= len(bals):
        await callback.answer(t["wh_expired"], show_alert=True)
        return
    store = bals[callback_data.i].store
    await callback.answer()
    if callback_data.a == "dcs":                      # ✅ butun qarz yopiladi (karta: oylar va aniq summa)
        await _send_drafts(callback.message, t, user, ai_agent, "draft_close_debt", {"store": store, "mode": "all"})
        return
    await state.clear()
    await state.set_state(DebtSt.amount)
    await state.update_data(dm_store=store)
    await callback.message.answer(t["dm_amount_prompt"].format(store=escape(store)))


@router.message(DebtSt.amount, F.text)
async def debt_ops_amount(message: Message, t: Dict[str, str], user: User, state: FSMContext,
                          ai_agent=None) -> None:
    from app.locales.texts import menu_texts
    from app.services import money_input
    if message.text in menu_texts() or message.text.startswith("/"):
        await state.clear()
        from aiogram.dispatcher.event.bases import SkipHandler
        raise SkipHandler()
    num, desc = split_amount(message.text)
    p = money_input.parse_uzs(num)
    await _debt_buy_save(message, t, user, state, ai_agent, p.amount if p.status == money_input.OK else None, desc)


_AMOUNT_WORDS = {"k", "к", "ming", "минг", "тыс", "тысяч", "mln", "млн", "million", "миллион", "mlrd", "млрд",
                 "uzs", "сум", "сўм", "so'm", "som", "сумов"}


def split_amount(text: str):
    """«3 200 000 furnitura» -> («3 200 000», «furnitura»); «450 ming non» -> («450 ming», «non»)."""
    import re as _re
    toks = str(text or "").split()
    i = 0
    while i < len(toks) and (_re.fullmatch(r"[\d.,]+", toks[i]) or toks[i].lower() in _AMOUNT_WORDS):
        i += 1
    return (" ".join(toks[:i]) or str(text or "")), " ".join(toks[i:])


async def _debt_buy_save(message: Message, t: Dict[str, str], user: User, state: FSMContext, ai_agent,
                         amount, desc: str = "") -> None:
    store = (await state.get_data()).get("dm_store")
    if not store:
        await state.clear()
        await message.answer(t["wh_expired"])
        return
    if not amount or float(amount) <= 0:
        await message.answer(t["dm_amount_bad"])
        return
    await state.clear()
    await _send_drafts(message, t, user, ai_agent, "draft_store_purchase",
                       {"store": store, "amount": str(int(amount)),
                        "description": (desc or "").strip()[:120] or t["dm_desc_default"]})


@router.callback_query(MnCb.filter(F.a == "st"))
async def store_report(callback: CallbackQuery, callback_data: MnCb, t: Dict[str, str], user: User, debts=None,
                       settings=None) -> None:
    """🏪 Do'kon hisoboti (matn): jami olingan, to'langan, qolgan qarz, oxirgi operatsiya / yopilish, tarix."""
    from app.services.store_debt_report import format_store, store_summary
    if not has_permission(user.role, Permission.VIEW_DEBTS) or debts is None:
        await callback.answer(t["no_permission"], show_alert=True)
        return
    bals = await _report_list(debts)
    if callback_data.i >= len(bals):
        await callback.answer(t["wh_expired"], show_alert=True)
        return
    await callback.answer()
    rep = await store_summary(debts, bals[callback_data.i].store)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=t["btn_store_period"], callback_data=SpCb(s=callback_data.i, a="m").pack())],
        [InlineKeyboardButton(text=t["btn_store_pdf"], callback_data=MnCb(a="sp", i=callback_data.i).pack()),
         InlineKeyboardButton(text=t["btn_overall_report"], callback_data=MnCb(a="ov").pack())]])
    await callback.message.answer(format_store(t, rep), reply_markup=kb)


@router.callback_query(MnCb.filter(F.a == "ov"))
async def overall_report(callback: CallbackQuery, t: Dict[str, str], user: User, debts=None) -> None:
    """📊 Barcha do'konlar: jami olingan / to'langan / qolgan qarz + har bir do'kon va oxirgi sanasi."""
    from app.services.store_debt_report import format_overall, overall_summary
    if not has_permission(user.role, Permission.VIEW_DEBTS) or debts is None:
        await callback.answer(t["no_permission"], show_alert=True)
        return
    await callback.answer()
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
        text=t["btn_all_period"], callback_data=SpCb(s=-1, a="m").pack())]])
    await callback.message.answer(format_overall(t, await overall_summary(debts)), reply_markup=kb)


@router.callback_query(MnCb.filter(F.a == "sp"))
async def statement(callback: CallbackQuery, callback_data: MnCb, t: Dict[str, str], user: User, debts=None,
                    settings=None) -> None:
    if not has_permission(user.role, Permission.VIEW_DEBTS) or debts is None:
        await callback.answer(t["no_permission"], show_alert=True)
        return
    bals = await _report_list(debts)
    if callback_data.i >= len(bals):
        await callback.answer(t["wh_expired"], show_alert=True)
        return
    await callback.answer("⏳")
    data, name, caption = await store_statement(t, debts, bals[callback_data.i].store, getattr(settings, "timezone", None))
    await callback.message.answer_document(BufferedInputFile(data, filename=name), caption=caption)


async def store_statement(t: Dict[str, str], debts, store: str, tz=None):
    """(pdf, fayl nomi, izoh): faqat oxirgi yopilishdan keyingi yozuvlar."""
    from app.services.reports.table_pdf import debt_statement_pdf
    entries = await debts.open_entries(store)
    last = await debts.last_closed(store)
    data = await asyncio.to_thread(debt_statement_pdf, t, store, entries, last, tz)
    bal = await debts.balance(store)
    caption = t["st_caption"].format(store=escape(store), debt=_n(bal.debt), n=len(entries),
                                     date=_d(last) if last else "—")
    safe = "".join(ch if ch.isalnum() else "_" for ch in store)[:40]
    return data, f"{t['st_file']}_{safe}.pdf", caption


# ---------------- 💰 Mening hisobim (ishchi) ----------------
@router.message(F.text.in_(all_texts("btn_my_pay")))
async def my_pay(message: Message, t: Dict[str, str], lang: str, user: User, attendance=None, settings=None) -> None:
    from app.handlers.my_attendance import build_pay_text
    tz = getattr(settings, "timezone", None)
    today = datetime.now(tz).date() if tz else datetime.now().date()
    try:
        text = await build_pay_text(t, lang, user, attendance, today)
    except Exception:
        logger.exception("Ishchi hisobi")
        text = t["error"]
    await message.answer(text)


# ---------------- 🔄 Qarzlarni sinxronlash (Admin): SQLite <-> Google Sheets ----------------
async def debt_sync_card(t: Dict[str, str], debts):
    """(karta matni, o'zgarish bormi). Avval sinov (dry run) — nima o'chishi / qo'shilishi ko'rsatiladi."""
    from app.services.supplier_debts import DebtSyncError
    try:
        res = await debts.reconcile_debts_with_sheets(dry_run=True)
    except DebtSyncError:
        return t["debt_sync_failed"], False
    except Exception:
        logger.exception("Qarz solishtirish (sinov)")
        return t["error"], False
    changes = bool(res.get("orphans") or res.get("added"))
    text = (t["debt_sync_card"].format(orphans=res["orphans"], added=res["added"], matched=res.get("matched", 0))
            if changes else t["debt_sync_clean"].format(matched=res.get("matched", 0)))
    for title, n in res.get("guarded") or []:
        text += "\n" + t["debt_sync_guarded"].format(tab=escape(title), n=n)
    return text, changes


@router.message(F.text.in_(all_texts("btn_debt_sync")))
async def debt_sync_menu(message: Message, t: Dict[str, str], user: User, debts=None) -> None:
    """🔄 Menyudan olib tashlangan (qarz har yozuvda va har ishga tushishda o'zi sinxronlanadi); eski klaviaturada
    qolgan tugma va 🎙 «qarzlarni sinxronla» uchun saqlanadi."""
    if not has_permission(user.role, Permission.MANAGE_USERS) or debts is None:
        await message.answer(t["no_permission"])
        return
    text, changes = await debt_sync_card(t, debts)
    if not changes:
        await message.answer(text)
        return
    from app.handlers.ai_confirm import card_text, draft_kb
    from app.services.drafts import DRAFTS
    d = DRAFTS.add(user.id, "debt_sync", {}, text, source="menu")
    await message.answer(card_text(t, d), reply_markup=draft_kb(t, d))


# ---------------- 📅 Yangi yilga o'tish (Admin) ----------------
@router.message(F.text.in_(all_texts("btn_rollover")))
async def rollover_menu(message: Message, t: Dict[str, str], user: User, warehouse=None, settings=None) -> None:
    if not has_permission(user.role, Permission.MANAGE_USERS) or warehouse is None:
        await message.answer(t["no_permission"])
        return
    tz = getattr(settings, "timezone", None)
    year = (datetime.now(tz) if tz else datetime.now()).year
    text, ok = await rollover_card(t, warehouse, year)
    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text=t["ro_btn_ok"], callback_data=MnCb(a="rok", y=year).pack()),
        InlineKeyboardButton(text=t["wh_btn_cancel"], callback_data=MnCb(a="rno").pack())]]) if ok else None
    await message.answer(text, reply_markup=kb)


async def rollover_card(t: Dict[str, str], warehouse, year: int):
    """(karta matni, bajarish mumkinmi). Faqat joriy yil uchun (1-yanvardan keyin) va hali bajarilmagan bo'lsa."""
    from app.services.rollover import plan
    try:
        p = await plan(warehouse, year)
    except Exception:
        logger.exception("Yangi yil rejasi")
        return t["error"], False
    if p.done:
        return t["ro_already"].format(year=year), False
    if p.nothing:
        return t["ro_nothing"].format(year=year, old=year - 1), False
    names = ", ".join(n for n, *_x in p.carried[:5])
    return drop_zero_skipped(t["ro_confirm"], len(p.skipped_no_price)).format(year=year, old=year - 1, n=len(p.carried), value=_n(p.carried_value),
                                  names=escape(names) or "—", skipped=len(p.skipped_no_price),
                                  rows_in=p.old_rows.get(warehouse.inflow_tab, 0),
                                  rows_out=p.old_rows.get(warehouse.outflow_tab, 0)), True


@router.callback_query(MnCb.filter(F.a.in_({"rok", "rno"})))
async def rollover_go(callback: CallbackQuery, callback_data: MnCb, t: Dict[str, str], user: User,
                      warehouse=None, bot=None, repo=None, flows=None, shop=None) -> None:
    if callback_data.a == "rno":
        await callback.answer()
        await callback.message.edit_reply_markup(reply_markup=None)
        return
    if not has_permission(user.role, Permission.MANAGE_USERS) or warehouse is None:
        await callback.answer(t["no_permission"], show_alert=True)
        return
    await callback.answer("⏳")
    await callback.message.edit_reply_markup(reply_markup=None)
    from app.services import cache_bus
    from app.services.rollover import rollover_new_year
    try:
        res = await rollover_new_year(warehouse, callback_data.y, bot=bot, repo=repo, flows=flows, shop=shop)
    except Exception:
        logger.exception("Yangi yilga o'tib bo'lmadi")
        await callback.message.answer(t["error"])
        return
    cache_bus.invalidate_all()
    await callback.message.answer(drop_zero_skipped(t["ro_done"], len(res.skipped_no_price)).format(year=callback_data.y, n=len(res.carried),
                                                      value=_n(res.carried_value), skipped=len(res.skipped_no_price),
                                                      old=callback_data.y - 1))


# ---------------- 📈 do'kon bo'yicha davrli xarajat hisoboti (Kunlik ... Yillik, ◀️ / ▶️) ----------------
def _spr_tf_kb(t: Dict[str, str], s_idx: int) -> InlineKeyboardMarkup:
    from app.utils.periods import TF_DAILY, TF_MONTHLY, TF_SEASONAL, TF_WEEKLY, TF_YEARLY
    btns = [InlineKeyboardButton(text=t[k], callback_data=SpCb(s=s_idx, a="tf", tf=tf).pack())
            for k, tf in (("an_tf_daily", TF_DAILY), ("an_tf_weekly", TF_WEEKLY), ("an_tf_monthly", TF_MONTHLY),
                          ("an_tf_seasonal", TF_SEASONAL), ("an_tf_yearly", TF_YEARLY))]
    return InlineKeyboardMarkup(inline_keyboard=[btns[i:i + 2] for i in range(0, len(btns), 2)])


def _spr_season_kb(t: Dict[str, str], s_idx: int) -> InlineKeyboardMarkup:
    from app.utils.periods import AUTUMN, SPRING, SUMMER, WINTER
    def b(key, se):
        return InlineKeyboardButton(text=t[key], callback_data=SpCb(s=s_idx, a="go", tf="s", se=se).pack())
    return InlineKeyboardMarkup(inline_keyboard=[
        [b("an_season_winter", WINTER), b("an_season_spring", SPRING)],
        [b("an_season_summer", SUMMER), b("an_season_autumn", AUTUMN)],
        [InlineKeyboardButton(text=t["back"], callback_data=SpCb(s=s_idx, a="m").pack())]])


def spr_result_kb(t: Dict[str, str], cb: "SpCb", showing: str) -> InlineKeyboardMarkup:
    """◀️ Oldingi · Keyingi ▶️ (faqat o'tgan davrda) / Batafsil <-> Qisqacha / 📈 Davrlar / 📊 Dashboard."""
    from app.keyboards.webapp import dashboard_rows
    base = dict(s=cb.s, tf=cb.tf, se=cb.se, y=cb.y)
    nav = [InlineKeyboardButton(text=t["spr_prev"], callback_data=SpCb(a="nav", o=cb.o - 1, md="b", **base).pack())]
    if cb.o < 0:
        nav.append(InlineKeyboardButton(text=t["spr_next"],
                                        callback_data=SpCb(a="nav", o=cb.o + 1, md="b", **base).pack()))
    target, label = ("d", t["an_detail"]) if showing == "b" else ("b", t["an_brief"])
    return InlineKeyboardMarkup(inline_keyboard=[
        nav, [InlineKeyboardButton(text=label, callback_data=SpCb(a="tog", o=cb.o, md=target, **base).pack())],
        [InlineKeyboardButton(text=t["spr_periods"], callback_data=SpCb(s=cb.s, a="m").pack())]] + dashboard_rows(t))


async def _spr_store(debts, s_idx: int):
    """(do'kon nomi yoki None = barcha, xato kaliti)."""
    if s_idx < 0:
        return None, None
    bals = await _report_list(debts)
    if s_idx >= len(bals):
        return None, "wh_expired"
    return bals[s_idx].store, None


async def spr_render(debts, t: Dict[str, str], lang: str, store: Optional[str], cb: "SpCb", tz=None):
    """(Rendered, Range) — bot, testlar va boshqa joylar uchun bitta yo'l."""
    from datetime import date as _date
    from app.services.store_period_report import period_report, render
    today = None
    if cb.y:
        try:
            today = _date(cb.y // 10000, cb.y // 100 % 100, cb.y % 100)
        except ValueError:
            today = None
    today = today or (datetime.now(tz).date() if tz else datetime.now().date())
    rng, rep = await period_report(debts, store, cb.tf, today, cb.se, cb.o, lang)
    return render(t, lang, rng, rep), rng


@router.callback_query(SpCb.filter())
async def store_period(callback: CallbackQuery, callback_data: SpCb, t: Dict[str, str], user: User, debts=None,
                       settings=None) -> None:
    """📈 Do'kon (yoki barcha do'konlar) — davr menyusi, natija (yangi xabar), ◀️ / ▶️ va Batafsil (shu xabar)."""
    from aiogram.exceptions import TelegramBadRequest
    from app.utils.periods import TIMEFRAMES
    cb = callback_data
    if not has_permission(user.role, Permission.VIEW_DEBTS) or debts is None:
        await callback.answer(t["no_permission"], show_alert=True)
        return
    store, err = await _spr_store(debts, cb.s)
    if err:
        await callback.answer(t[err], show_alert=True)
        return
    from app.services.store_debt_report import _label
    name = escape(_label(t, store)) if store else ""
    if cb.a == "m":
        await callback.answer()
        await callback.message.answer(t["spr_menu"].format(store=name) if store else t["spr_menu_all"],
                                      reply_markup=_spr_tf_kb(t, cb.s))
        return
    if cb.tf not in TIMEFRAMES:
        await callback.answer(t["no_data"], show_alert=True)
        return
    if cb.a == "tf" and cb.tf == "s":
        await callback.answer()
        try:
            await callback.message.edit_text(t["an_season_prompt"], reply_markup=_spr_season_kb(t, cb.s))
        except TelegramBadRequest:
            await callback.message.answer(t["an_season_prompt"], reply_markup=_spr_season_kb(t, cb.s))
        return
    await callback.answer()
    tz = getattr(settings, "timezone", None) or getattr(debts, "_tz", None)
    if not cb.y:
        now = datetime.now(tz).date() if tz else datetime.now().date()
        cb = SpCb(s=cb.s, a=cb.a, tf=cb.tf, se=cb.se, o=cb.o, md=cb.md, y=int(now.strftime("%Y%m%d")))
    try:
        rendered, _rng = await spr_render(debts, t, t.get("lang_code", "uz"), store, cb, tz)
    except Exception:
        logger.exception("📈 Davrli do'kon hisoboti: %s %s", store, cb.tf)
        await callback.message.answer(t["error"])
        return
    showing = "d" if (cb.a == "tog" and cb.md == "d") else "b"
    text = rendered.empty if rendered.empty is not None else (rendered.detail if showing == "d" else rendered.brief)
    kb = spr_result_kb(t, cb, showing)
    if cb.a in ("tf", "go"):
        await callback.message.answer(text, reply_markup=kb)            # birinchi natija — yangi xabar
        return
    try:
        await callback.message.edit_text(text, reply_markup=kb)        # ◀️ / ▶️ / Batafsil — shu xabar
    except TelegramBadRequest as exc:
        if "not modified" not in str(exc).lower():
            await callback.message.answer(text, reply_markup=kb)
