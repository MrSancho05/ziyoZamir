"""🧸 Bo'limlar (hub): pastki tugma bitta inline xabar ochadi, qolgan hamma narsa SHU xabar ichida almashadi.

Bo'lim tugmasi mavjud ekranni (o'sha handler funksiyasini) chaqiradi — biznes mantiq takrorlanmaydi. `InPlace` o'sha
ekranning birinchi javobini yangi xabar o'rniga shu xabarga yozadi, tepasiga «📦 Ombor › Qoldiqlar» yo'lini va
pastiga ⬅️ Orqaga tugmasini qo'shadi."""
from __future__ import annotations

import asyncio
import inspect
import logging
from typing import Any, Callable, Dict, Optional

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from app.core.permissions import Role
from app.keyboards import hubs as H
from app.keyboards.callbacks import AttCb, HubCb, MyCb, ProductCb, ShopCb, SmCb, VgCb, WkCb
from app.locales.texts import all_texts
from app.models import User

logger = logging.getLogger(__name__)
router = Router(name="hubs")

MAX_TEXT = 4096
LOW_TIMEOUT = 4.0                      # ⚠️ Tanqislar (N): jadval sekin bo'lsa bo'lim sonsiz ochiladi


class InPlace:
    """Xabar o'rovchisi: birinchi javob — shu xabarning o'zida (yo'l + ⬅️ Orqaga bilan), qolganlari odatdagidek."""

    def __init__(self, message: Any, crumb: str, back=None, new: bool = False) -> None:
        self._m, self._crumb, self._back, self._used, self._new = message, crumb, back, False, new

    def __getattr__(self, name: str) -> Any:
        return getattr(self._m, name)

    def _dress(self, text: str, kb: Optional[InlineKeyboardMarkup]):
        rows = [list(r) for r in kb.inline_keyboard] if kb is not None else []
        if self._back is not None and not any(b.text == self._back.text for r in rows for b in r):
            rows.append([self._back])
        if self._crumb and len(text) + len(self._crumb) + 2 <= MAX_TEXT:
            text = f"{self._crumb}\n\n{text}"
        return text, InlineKeyboardMarkup(inline_keyboard=rows)

    async def edit_text(self, text: str, reply_markup: Any = None, **kw: Any) -> Any:
        first, self._used = not self._used, True
        if reply_markup is None or isinstance(reply_markup, InlineKeyboardMarkup):
            text, reply_markup = self._dress(text, reply_markup)
            if self._new and first:
                self._m = await self._m.answer(text, reply_markup=reply_markup, **kw) or self._m
                return self._m
        try:
            return await self._m.edit_text(text, reply_markup=reply_markup, **kw)
        except TelegramBadRequest as exc:
            if "not modified" in str(exc):
                return self._m
            return await self._m.answer(text, reply_markup=reply_markup, **kw)

    async def answer(self, text: str, reply_markup: Any = None, **kw: Any) -> Any:
        if self._used or not (reply_markup is None or isinstance(reply_markup, InlineKeyboardMarkup)):
            return await self._m.answer(text, reply_markup=reply_markup, **kw)
        await self.edit_text(text, reply_markup=reply_markup, **kw)
        return self                                        # «⏳» -> natija: keyingi edit_text ham shu xabarda


class InPlaceCb:
    """CallbackQuery o'rovchisi: `.message` — InPlace; `.answer()` chaqirilganini eslab qoladi."""

    def __init__(self, callback: Any, message: InPlace) -> None:
        self._c, self.message, self.answered = callback, message, False

    def __getattr__(self, name: str) -> Any:
        return getattr(self._c, name)

    async def answer(self, *args: Any, **kw: Any) -> Any:
        self.answered = True
        return await self._c.answer(*args, **kw)


async def _call(fn: Callable, event: Any, data: Dict[str, Any], **extra: Any) -> Any:
    """Handler funksiyasini aiogram kabi chaqiradi: faqat imzosida bor argumentlar uzatiladi."""
    kw = {**data, **extra}
    params = inspect.signature(fn).parameters
    return await fn(event, **{k: v for k, v in kw.items() if k in params})


async def low_count(warehouse: Any) -> Optional[int]:
    if warehouse is None or not hasattr(warehouse, "low_items"):
        return None
    try:
        return len(await asyncio.wait_for(asyncio.shield(warehouse.low_items()), LOW_TIMEOUT))
    except Exception:
        logger.info("⚠️ Tanqislar sonini o'qib bo'lmadi", exc_info=True)
        return None


async def show_hub(target: Any, t: Dict[str, str], role: Role, hub: str, warehouse: Any = None,
                   edit: bool = False) -> None:
    low = await low_count(warehouse) if any("low" in r for r in H.hub_rows(role, hub)) else None
    text, kb = H.hub_text(t, role, hub), H.hub_kb(t, role, hub, low)
    if edit:
        try:
            await target.edit_text(text, reply_markup=kb)
            return
        except TelegramBadRequest as exc:                  # hujjat (PDF) ostidagi tugma — yangi xabar
            if "not modified" in str(exc):
                return
    await target.answer(text, reply_markup=kb)


async def _reset(state: Optional[FSMContext], store: Any, user: User) -> None:
    if state is not None:
        await state.clear()
    if store is not None:
        store.clear_awaiting(user.id)                      # 🥗 summa kutilayotgan bo'lsa


HUB_BY_KEY = {key: hub for hub, key in H.TITLES.items() if key != "btn_manage"}
_HUB_TEXTS = {text: hub for key, hub in HUB_BY_KEY.items() for text in all_texts(key)}
_HUB_TEXTS.update({text: "wh" for text in all_texts("btn_h_stock")})       # eski «📊 Qoldiq & Tanqis» -> 📦 Ombor
_OLD_HUBS = {"stock": "wh", "help": "more"}                                # eski xabarlardagi tugmalar


@router.message(F.text.in_(set(_HUB_TEXTS)))
async def open_by_button(message: Message, t: Dict[str, str], user: User, state: FSMContext, store: Any = None,
                         warehouse: Any = None) -> None:
    await open_named(message, t, user, state, _HUB_TEXTS[message.text], store, warehouse)


async def open_named(message: Any, t: Dict[str, str], user: User, state: Optional[FSMContext], hub: str,
                     store: Any = None, warehouse: Any = None) -> bool:
    await _reset(state, store, user)
    if hub == "more" and user.role in (Role.ADMIN, Role.BOSS):
        hub = "mng"                                        # eski ⚙️ Qo'shimcha -> 🛠 Boshqaruv
    if not H.hub_rows(user.role, hub):                     # boshqa rolning eski klaviaturasi
        from app.keyboards.reply import main_menu_kb
        await message.answer(t["no_permission"], reply_markup=main_menu_kb(t, user.role, user.real_role))
        return False
    await show_hub(message, t, user.role, hub, warehouse)
    return True


# ---------------- amallar: mavjud ekranlar ----------------
async def _run(act: str, cb: InPlaceCb, d: Dict[str, Any]) -> None:
    from app.handlers import (admin, analytics, attendance, deficit, language, master, menus, my_attendance,
                              other_expenses, pay_report, roles, shop, stock_manage, warehouse, workers)
    m, user = cb.message, d["user"]
    usta = user.role == Role.MASTER

    async def flow(kind: str) -> None:
        await warehouse._open_flow(m, d["t"], user, d["state"], d.get("store"), d["warehouse"], kind, edit=True)
    if act == "in":
        await flow(warehouse.FLOW_IN)
    elif act == "out":
        await (_call(master.take_start, m, d) if usta else flow(warehouse.FLOW_OUT))
    elif act == "adj":
        await flow(warehouse.FLOW_ADJ)
    elif act == "card":
        await flow(warehouse.FLOW_CARD)
    elif act == "stock":
        await _call(master.stock_start if usta else deficit.show_inspect_menu, m, d)
    elif act == "low":
        await _call(deficit.show_products, cb, d, callback_data=ProductCb(kind=deficit.KIND_DEFICIT))
    elif act in ("manage", "hidden"):
        await _call(stock_manage.open_screen, cb, d, callback_data=SmCb(a="list" if act == "manage" else "hid"))
    elif act == "products":
        await _call(warehouse.open_products, m, d)
    elif act == "masters":
        await warehouse._show_dir_menu(m, d["t"], d["state"], d["warehouse"], warehouse.MASTER, edit=True)
    elif act == "debts":
        await _call(menus.debts_menu, m, d)
    elif act == "payrep":
        await _call(pay_report.open_screen, m, d)
    elif act == "food":
        await _call(shop.back_to_menu, cb, d, callback_data=ShopCb(action="menu"))
    elif act == "other":
        await _call(other_expenses.open_menu, m, d)
    elif act in ("report", "ai"):
        await _call(menus.report_ai, m, d, advice=act == "ai")
    elif act == "shopcheck":
        await _call(analytics.open_expenses_menu, m, d)
    elif act == "check":
        await _call(analytics.open_attendance_menu, m, d)
    elif act == "att":
        await _call(attendance.back_to_menu, cb, d, callback_data=AttCb(action="menu"))
    elif act == "workers":
        await _call(workers.open_menu, m, d)
    elif act == "mark":
        await _call(workers.start_mark, cb, d, callback_data=WkCb(a="mk"))
    elif act == "hol":
        await _call(workers.holidays_menu, cb, d, callback_data=WkCb(a="hol"))
    elif act == "users":
        await _call(admin.users_menu, m, d)
    elif act == "voice":
        await _call(roles.voice_help_category, cb, d, callback_data=VgCb())
    elif act == "roll":
        await _call(menus.rollover_menu, m, d)
    elif act == "lang":
        await _call(language.ask_language, m, d)
    elif act == "help":
        await m.answer(roles.role_help_text(d["t"], user.role))
    elif act == "sync":
        from app.handlers import quick
        await _call(quick.sync_screen, m, d)
    elif act == "my":
        await _call(my_attendance.my_attendance, m, d)
    elif act == "myprev":
        await _call(my_attendance.my_attendance_switch, cb, d, callback_data=MyCb(action="prev"))
    elif act == "mypay":
        await _call(menus.my_pay, m, d)


@router.callback_query(HubCb.filter())
async def hub_tap(callback: CallbackQuery, callback_data: HubCb, t: Dict[str, str], user: User,
                  state: FSMContext, **data: Any) -> None:
    h, act = callback_data.h, callback_data.a
    if h in ("do", "go"):
        if not H.can(user.role, act):
            await callback.answer(t["no_permission"], show_alert=True)
            return
        await _reset(state, data.get("store"), user)
        cb = InPlaceCb(callback, InPlace(callback.message, H.crumb(t, user.role, act), H.up(t, act) if H.hub_of(user.role, act) else None, new=h == "go"))
        await _run(act, cb, {**data, "t": t, "user": user, "state": state,
                             "lang": data.get("lang") or t.get("lang_code", "uz")})
        if not cb.answered:
            await callback.answer()
        return
    hub = H.hub_of(user.role, act) if h == "up" else _OLD_HUBS.get(h, h)
    if hub is None and act in ("att", "food"):             # Sklad: pastki tugmadan ochilgan ekran — yopiladi
        await _reset(state, data.get("store"), user)
        await callback.answer()
        await callback.message.delete()
        return
    if hub is None and h == "up":                          # Usta: ➖ Chiqim / 📊 Qoldiqlar — pastki tugmalar
        hub = next(iter(H.HUBS.get(user.role, {})), None)
    if hub is None or not H.hub_rows(user.role, hub):
        await callback.answer(t["no_permission"], show_alert=True)
        return
    await _reset(state, data.get("store"), user)
    await callback.answer()
    await show_hub(callback.message, t, user.role, hub, data.get("warehouse"), edit=True)
