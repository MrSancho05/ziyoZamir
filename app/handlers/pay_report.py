"""📊 To'lov hisoboti ekrani: bitta xabar, filtrlar — tugmalar (davr, to'lov turi, kim), 📄 PDF."""
from __future__ import annotations

import asyncio
import logging
import re
from datetime import date, datetime
from typing import Any, Dict, Optional
from zoneinfo import ZoneInfo

from aiogram import F, Router
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import BufferedInputFile, CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from app.core.permissions import Permission, has_permission
from app.keyboards import hubs as H
from app.keyboards.callbacks import RpCb
from app.locales.texts import get_texts, menu_texts
from app.models import User
from app.services import pay_report as PR

logger = logging.getLogger(__name__)
router = Router(name="pay_report")


class RepSt(StatesGroup):
    range = State()                                          # 📅 «01.12.2026 - 28.12.2026» yozilmoqda


def _today(settings: Any = None) -> date:
    return datetime.now(getattr(settings, "timezone", None) or ZoneInfo("Asia/Tashkent")).date()


def _cb(f: Dict[str, str], a: str = "v", **change: str) -> str:
    f = {**f, **change}
    custom = f["p"] == "r"
    return RpCb(a=a, p=f["p"], m=f["m"], k=f["a"][:16],
                s=date.fromisoformat(f["s"]).toordinal() if custom else 0,
                e=date.fromisoformat(f["e"]).toordinal() if custom else 0).pack()


def filters_of(data: RpCb, today: date) -> Dict[str, str]:
    start, end = PR.period_bounds(data.p, today, date.fromordinal(data.s) if data.s else None,
                                  date.fromordinal(data.e) if data.e else None)
    return {"p": data.p, "s": start.isoformat(), "e": end.isoformat(), "m": data.m, "a": data.k}


def default_filters(today: date) -> Dict[str, str]:
    start, end = PR.period_bounds("m", today)
    return {"p": "m", "s": start.isoformat(), "e": end.isoformat(), "m": "all", "a": ""}


def keyboard(t: Dict[str, str], f: Dict[str, str], actors, role) -> InlineKeyboardMarkup:
    def b(label: str, on: bool, data: str) -> InlineKeyboardButton:
        return InlineKeyboardButton(text=(f"✅ {label}" if on else label)[:40], callback_data=data)

    def period(code: str) -> InlineKeyboardButton:
        return b(t[f"pr_p_{code}"], f["p"] == code, _cb(f, p=code))

    seasonal = f["p"][:1] in ("q", "s")
    rows = [[period("d"), period("m"), period("l")],
            [b(t["pr_p_q"], seasonal, _cb(f, "q")), period("y"), b(t["pr_p_r"], f["p"] == "r", _cb(f, "r"))],
            [b(t["pr_all"] if m == "all" else t[f"pr_m_{m}"], f["m"] == m, _cb(f, m=m)) for m in PR.METHODS]]
    people = [b(t["pr_anyone"], not f["a"], _cb({**f, "a": ""}))]
    people += [b(n, f["a"][:16] == PR.actor_key(n)[:16], _cb({**f, "a": PR.actor_key(n)})) for n in actors[:11]]
    rows += [people[i:i + 3] for i in range(0, len(people), 3)]
    rows.append([InlineKeyboardButton(text=t["pr_pdf"], callback_data=_cb(f, "pdf"))])
    if H.hub_of(role, "payrep"):
        rows.append([H.up(t, "payrep")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def _build(f: Dict[str, str], debts: Any, warehouse: Any, actors) -> PR.Report:
    # tugmadagi kalit 16 belgigacha qisqartirilgan — to'liq kalit ro'yxatdan tiklanadi
    key = next((PR.actor_key(n) for n in actors if f["a"] and PR.actor_key(n).startswith(f["a"])), f["a"])
    return await PR.collect(debts, warehouse, date.fromisoformat(f["s"]), date.fromisoformat(f["e"]), f["m"], key,
                            actors, text=f.get("q", ""), store=f.get("st", ""),
                            unmarked=bool(f.get("u")))


async def show(message: Any, t: Dict[str, str], user: User, f: Dict[str, str], debts: Any, warehouse: Any,
               edit: bool = False) -> None:
    actors = await PR.actor_names(debts)
    rep = await _build(f, debts, warehouse, actors)
    text = PR.render(t, rep)[:4000]
    kb = None if f["m"] == "chiqim" else keyboard(t, f, actors, user.role)    # ➖ chiqimda to'lov filtri yo'q
    if edit:
        try:
            await message.edit_text(text, reply_markup=kb)
            return
        except TelegramBadRequest as exc:
            if "not modified" in str(exc):
                return
    await message.answer(text, reply_markup=kb)


async def open_screen(message: Any, t: Dict[str, str], user: User, debts: Any = None, warehouse: Any = None,
                      settings: Any = None) -> None:
    await show(message, t, user, default_filters(_today(settings)), debts, warehouse, edit=True)


@router.callback_query(RpCb.filter())
async def on_report(callback: CallbackQuery, callback_data: RpCb, t: Dict[str, str], user: User,
                    state: FSMContext, debts=None, warehouse=None, settings=None) -> None:
    if not has_permission(user.role, Permission.RECORD_OPS) or debts is None:
        await callback.answer(t["no_permission"], show_alert=True)
        return
    if await state.get_state() == RepSt.range.state:
        await state.clear()
    f = filters_of(callback_data, _today(settings))
    a = callback_data.a
    if a == "q":                                             # chorak / mavsum tanlovi
        await callback.answer()
        rows = [[InlineKeyboardButton(text=t[f"pr_p_{c}{i}"], callback_data=_cb(f, p=f"{c}{i}")) for i in nums]
                for c, nums in (("q", (1, 2, 3, 4)), ("s", (0, 1, 2, 3)))]
        rows.append([InlineKeyboardButton(text=t["pc_btn_back"], callback_data=_cb(f))])
        await callback.message.edit_text(t["pr_pick_q"], reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
        return
    if a == "r":
        await callback.answer()
        await state.set_state(RepSt.range)
        await state.set_data({"pr": f})
        await callback.message.edit_text(t["pr_ask_range"], reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[[InlineKeyboardButton(text=t["pc_btn_back"], callback_data=_cb(f))]]))
        return
    if a == "pdf":
        await callback.answer(t["pr_pdf_wait"])
        actors = await PR.actor_names(debts)
        rep = await _build(f, debts, warehouse, actors)
        data = await asyncio.to_thread(PR.build_pdf, t, rep, getattr(settings, "timezone", None))
        name = f"Tolov_hisoboti_{rep.start:%d.%m.%Y}-{rep.end:%d.%m.%Y}.pdf"
        await callback.message.answer_document(BufferedInputFile(data, filename=name),
                                               caption=t["pr_caption"].format(period=PR.period_text(rep)))
        return
    await callback.answer()
    await show(callback.message, t, user, f, debts, warehouse, edit=True)


@router.message(RepSt.range, F.text)
async def range_text(message: Message, t: Dict[str, str], user: User, state: FSMContext, debts=None,
                     warehouse=None, settings=None) -> None:
    text = message.text.strip()
    if text.startswith("/") or text in menu_texts() or debts is None \
            or not has_permission(user.role, Permission.RECORD_OPS):
        await state.clear()
        raise SkipHandler
    from app.services.period_query import parse_period
    today = _today(settings)
    period = parse_period(text, today)
    if period is None or not re.search(r"\d", text):
        await message.answer(t["pr_bad_range"])
        return
    f = dict((await state.get_data()).get("pr") or default_filters(today))
    f.update(p="r", s=period.start.isoformat(), e=period.end.isoformat())
    await state.clear()
    await show(message, t, user, f, debts, warehouse)
