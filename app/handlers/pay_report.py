"""📊 To'lov hisoboti ekrani: bitta xabar, 5 tadan sahifa; [🔎 Filtr] [📄 PDF].

🔎 Filtr — o'sha xabarda davr / to'lov turi / kim tanlanadi, ✅ Ko'rsatish toza hisobotga qaytaradi."""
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
from app.keyboards.callbacks import RpCb
from app.locales.texts import get_texts, menu_texts
from app.models import User
from app.services import pages
from app.services import pay_report as PR

logger = logging.getLogger(__name__)
router = Router(name="pay_report")


class RepSt(StatesGroup):
    range = State()                                          # 📅 «01.12.2026 - 28.12.2026» yozilmoqda


def _today(settings: Any = None) -> date:
    return datetime.now(getattr(settings, "timezone", None) or ZoneInfo("Asia/Tashkent")).date()


_EXTRA = ("q", "st", "u", "x", "o")     # tugmaga sig'maydigan filtr: tovar, do'kon, belgisiz, aniq tovar, «orqaga»


def _cb(f: Dict[str, str], act: str = "v", g: int = 0, **change: str) -> str:
    f = {**f, **change}
    custom = f["p"] == "r"
    return RpCb(a=act, p=f["p"], m=f["m"], k=f["a"][:16],
                s=date.fromisoformat(f["s"]).toordinal() if custom else 0,
                e=date.fromisoformat(f["e"]).toordinal() if custom else 0, h=f.get("h", ""), g=g).pack()


def filters_of(data: RpCb, today: date) -> Dict[str, str]:
    start, end = PR.period_bounds(data.p, today, date.fromordinal(data.s) if data.s else None,
                                  date.fromordinal(data.e) if data.e else None)
    return {"p": data.p, "s": start.isoformat(), "e": end.isoformat(), "m": data.m, "a": data.k, "h": data.h}


def default_filters(today: date) -> Dict[str, str]:
    start, end = PR.period_bounds("m", today)
    return {"p": "m", "s": start.isoformat(), "e": end.isoformat(), "m": "all", "a": ""}


async def _sealed(f: Dict[str, str]) -> Dict[str, str]:
    """Qo'shimcha filtr saqlanadi va kaliti `h` ga yoziladi (sahifa / PDF da yo'qolmasin)."""
    return {**f, "h": await pages.keep_extra({k: f.get(k, "") for k in _EXTRA})}


def keyboard(t: Dict[str, str], f: Dict[str, str], page: int, total: int) -> InlineKeyboardMarkup:
    """Ixcham pastki qism: (sahifalar) + [🔎 Filtr] [📄 PDF]."""
    def b(label: str, data: str) -> InlineKeyboardButton:
        return InlineKeyboardButton(text=label, callback_data=data)

    rows = []
    if total > 1:
        rows.append([b("⬅️", _cb(f, g=max(page - 1, 0))), b(f"{page + 1}/{total}", _cb(f, g=page)),
                     b("➡️", _cb(f, g=min(page + 1, total - 1)))])
    rows.append([b(t["pr_filter"], _cb(f, "f")), b(t["pr_pdf"], _cb(f, "pdf"))])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _period_label(t: Dict[str, str], f: Dict[str, str]) -> str:
    if f["p"] != "r":
        return t[f"pr_p_{f['p']}"]
    start, end = date.fromisoformat(f["s"]), date.fromisoformat(f["e"])
    return f"{start:%d.%m.%Y}" if start == end else f"{start:%d.%m} – {end:%d.%m.%Y}"


def _actor_name(t: Dict[str, str], f: Dict[str, str], actors) -> str:
    if not f["a"]:
        return t["pr_all"]
    return next((n for n in actors if PR.actor_key(n).startswith(f["a"][:16])), f["a"])


def picker(t: Dict[str, str], f: Dict[str, str], actors, what: str = "") -> InlineKeyboardMarkup:
    """🔎 Filtr oynasi (what='') yoki bitta filtr tanlovi: fd davr, fm to'lov turi, fa kim, q chorak / mavsum."""
    def b(label: str, data: str, on: bool = False) -> InlineKeyboardButton:
        return InlineKeyboardButton(text=(f"✅ {label}" if on else label)[:40], callback_data=data)

    def period(code: str) -> InlineKeyboardButton:
        return b(t[f"pr_p_{code}"], _cb(f, "n", p=code), f["p"] == code)

    back = [b(t["pc_btn_back"], _cb(f, "n"))]
    if what == "fd":
        rows = [[period("d"), period("m"), period("l")],
                [b(t["pr_p_q"], _cb(f, "q"), f["p"][:1] in ("q", "s")), period("y")],
                [b(t["pr_p_r"], _cb(f, "r"), f["p"] == "r")], back]
    elif what == "q":
        rows = [[period(f"q{i}") for i in (1, 2, 3, 4)], [period(f"s{i}") for i in (0, 1, 2, 3)],
                [b(t["pc_btn_back"], _cb(f, "fd"))]]
    elif what == "fm":
        opts = [b(t["pr_all"] if m == "all" else t[f"pr_m_{m}"], _cb(f, "n", m=m), f["m"] == m)
                for m in PR.METHODS]
        rows = [opts[:2], opts[2:], back]
    elif what == "fa":
        people = [b(t["pr_anyone"], _cb(f, "n", a=""), not f["a"])]
        people += [b(n, _cb(f, "n", a=PR.actor_key(n)), f["a"][:16] == PR.actor_key(n)[:16]) for n in actors[:11]]
        rows = [people[i:i + 2] for i in range(0, len(people), 2)] + [back]
    else:
        rows = [[b(t["pr_f_period"].format(v=_period_label(t, f)), _cb(f, "fd"))]]
        if f["m"] != "chiqim":                               # ➖ chiqimda to'lov turi va shaxs yo'q
            method = t["pr_all"] if f["m"] == "all" else t[f"pr_m_{f['m']}"]
            rows += [[b(t["pr_f_method"].format(v=method), _cb(f, "fm"))],
                     [b(t["pr_f_actor"].format(v=_actor_name(t, f, actors)), _cb(f, "fa"))]]
        rows.append([b(t["pc_btn_back"], _cb(f, "x")), b(t["pr_show"], _cb(f, "ok"))])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _original(f: Dict[str, str], today: date) -> Dict[str, str]:
    """«⬅️ Orqaga»: filtr oynasi ochilishidan oldingi holat."""
    try:
        p, m, a, s, e = f.get("o", "").split("|")
    except ValueError:
        return f
    return {**f, "p": p, "m": m, "a": a, "s": s, "e": e}


async def _build(f: Dict[str, str], debts: Any, warehouse: Any, actors) -> PR.Report:
    # tugmadagi kalit 16 belgigacha qisqartirilgan — to'liq kalit ro'yxatdan tiklanadi
    key = next((PR.actor_key(n) for n in actors if f["a"] and PR.actor_key(n).startswith(f["a"])), f["a"])
    return await PR.collect(debts, warehouse, date.fromisoformat(f["s"]), date.fromisoformat(f["e"]), f["m"], key,
                            actors, text=f.get("q", ""), store=f.get("st", ""),
                            unmarked=bool(f.get("u")), strict=bool(f.get("x")))


async def _put(message: Any, text: str, kb: InlineKeyboardMarkup, edit: bool) -> None:
    if edit:
        try:
            await message.edit_text(text, reply_markup=kb)
            return
        except TelegramBadRequest as exc:
            if "not modified" in str(exc):
                return
    await message.answer(text, reply_markup=kb)


async def show(message: Any, t: Dict[str, str], user: User, f: Dict[str, str], debts: Any, warehouse: Any,
               edit: bool = False, page: int = 0) -> None:
    f = await _sealed({**f, "o": ""})
    actors = await PR.actor_names(debts)
    found = PR.pages(t, await _build(f, debts, warehouse, actors))
    page = min(max(page, 0), len(found) - 1)
    if len(found) > 1 and getattr(message, "_back", None) is not None:
        message._back = None                             # sahifalar bor: pastda ko'pi bilan 2 qator
    await _put(message, found[page][:4000], keyboard(t, f, page, len(found)), edit)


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
    today = _today(settings)
    f = filters_of(callback_data, today)
    more = await pages.extra(f["h"])
    if more is None:                                         # juda eski xabar: tovar filtri saqlanmagan
        await callback.answer(t["rp_expired"], show_alert=True)
        return
    f.update(more)
    a = callback_data.a
    if a in ("v", "ok"):
        await callback.answer()
        await show(callback.message, t, user, f, debts, warehouse, edit=True,
                   page=callback_data.g if a == "v" else 0)
        return
    if a == "x":                                             # ⬅️ filtr o'zgarmagan holda hisobotga
        await callback.answer()
        await show(callback.message, t, user, _original(f, today), debts, warehouse, edit=True)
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
    if a == "f":                                             # filtr oynasi: joriy holat «orqaga» uchun eslanadi
        f = await _sealed({**f, "o": "|".join(f[k] for k in ("p", "m", "a", "s", "e"))})
    if a == "r":
        await state.set_state(RepSt.range)
        await state.set_data({"pr": f})
        await _put(callback.message, t["pr_ask_range"], InlineKeyboardMarkup(
            inline_keyboard=[[InlineKeyboardButton(text=t["pc_btn_back"], callback_data=_cb(f, "fd"))]]), True)
        return
    what = a if a in ("fd", "fm", "fa", "q") else ""
    title = t["pr_pick_q"] if a == "q" else t["pr_filter_title"]
    await _put(callback.message, title, picker(t, f, await PR.actor_names(debts), what), True)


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
