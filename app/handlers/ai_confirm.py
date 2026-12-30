"""✍️ Qoralamalarni tasdiqlash (AI yordamchi va 🗂 menyu): «✅ Tasdiqlash» / «❌ Bekor qilish».

Faqat qoralamani yaratgan foydalanuvchi va faqat kerakli ruxsati bor faol rolda bajariladi:
📤 Chiqim — MAKE_OUTFLOW (Admin, Sklad, Usta); do'kon xarajati — MARK_EXPENSES; qolganlari — MANAGE_WAREHOUSE.
Yozish botning mavjud funksiyalari orqali (Table chegaralari, formulalar). Har bir amaldan keyin:
kunlik kirim/chiqim hisobi (flows_store) shu kun uchun qayta yoziladi, narxsiz kirimlar jadvali (`unpriced_items`)
varaq bilan moslanadi (o'chirilgan qatordan keyingi `sheet_row` lar ham), kam qoldiq ogohlantirishi, audit
jurnali va barcha keshlar (cache_bus: ombor, «Прочие расходы», Jonli Dashboard) tozalanadi."""
from __future__ import annotations

import asyncio
import re
import logging
import secrets
import time
from datetime import date, datetime
from app.services import undo
from app.services.i18n_names import localize_unit, pn, pu
from app.services.textfix import drop_zero_skipped
from app.services.textfix import esc as escape
from typing import Any, Dict, List, Optional, Tuple

from aiogram import Bot, F, Router
from aiogram.filters import StateFilter
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from app.config import Settings
from app.core.permissions import Permission, has_permission
from app.handlers.warehouse import _reconcile_unpriced, _resolve_unpriced, _send_low_alert, _track_inflow
from app.keyboards import pay as PAY
from app.keyboards.callbacks import AiBatchCb, AiCb, AiPayCb, AiPickCb, AiStCb, RowCb
from app.locales.texts import get_texts
from app.models import User
from app.utils.formatting import format_qty, format_uzs
from app.services import cache_bus, payment_actors as PA, purchase_card as PC
from app.services.drafts import DRAFTS, Draft
from app.services.warehouse import (ADJ_IN_NOTE, ADJ_OUT_NOTE, RECIPIENT, DuplicateError, InflowItem,
                                    LanguageLockError, LastProductError, NotFoundError, OutflowItem, is_no_store,
                                    paid_party, party_store)
from app.storage.users import UserRepository

from app.services.notify import boss_muted, explicitly_muted, mute_boss, report_scope

logger = logging.getLogger(__name__)
router = Router(name="ai_confirm")

W, E = Permission.MANAGE_WAREHOUSE, Permission.MARK_EXPENSES
WR = (Permission.MANAGE_WAREHOUSE, Permission.RECORD_OPS)       # 👔 Boss ham: 📥 Kirim, 🏪 Do'kon qarzi
D = Permission.MANAGE_DEBTS        # 👔 Boss + 🛠 Admin: 🏪 Do'kon / 💳 qarz yozuvlari CRUD (tugma va 🎙 ovoz)
U = Permission.MANAGE_USERS        # 🛠 Admin: 👥 xodimlar
KIND_PERMISSION = {
    "inflow": WR, "outflow": Permission.MAKE_OUTFLOW, "product": W, "adjust": W, "price": W, "other": W,
    "del_choose": W,
    "del_in": W, "del_out": W, "edit_in": W, "edit_out": W, "del_other": W, "edit_other": W,
    "rename": W, "del_product": W, "dir_add": W, "dir_del": W, "shop": E, "clear_shop": E,
    "attendance": Permission.MARK_ATTENDANCE, "debt_purchase": WR, "debt_pay": Permission.MANAGE_DEBTS,
    "debt_settle_all": Permission.MANAGE_DEBTS, "category_add": W,
    "debt_close_months": Permission.MANAGE_DEBTS, "store_month_pdf": Permission.MANAGE_DEBTS,
    "food_tx": E,
    "to_cash": WR,                                   # 💵 yozilgan kirim aslida naqd bo'lgan: qarzdan olinadi
    "store_add": D, "store_rename": D, "store_del": D, "debt_edit": D, "debt_del": D,
    "rollover": Permission.MANAGE_USERS, "debt_sync": Permission.MANAGE_USERS,
    "product_edit": W, "category_rename": W, "category_del": W, "shop_send": E,
    "user_approve": U, "user_reject": U, "user_set_role": U, "user_link_worker": U, "user_link_master": U,
    "user_phone": U, "user_remove": U,
    "worker_add": Permission.MANAGE_WORKERS, "worker_remove": Permission.MANAGE_WORKERS,
    "worker_salary": Permission.MANAGE_WORKERS,
    "worker_mark": Permission.MARK_ATTENDANCE, "holidays": Permission.MARK_ATTENDANCE,   # Admin va Sklad
}


def sync_report(t: Dict[str, str], res: Dict[str, Any]) -> str:
    """🔄 Qarz solishtirish natijasi (Admin tugmasi va AI qoralamasi uchun bitta matn)."""
    text = t["debt_sync_done"].format(orphans=res.get("orphans", 0), added=res.get("added", 0),
                                      matched=res.get("matched", 0))
    for title, n in res.get("guarded") or []:
        text += "\n" + t["debt_sync_guarded"].format(tab=escape(title), n=n)
    return text


class DraftFailed(Exception):
    def __init__(self, text: str) -> None:
        super().__init__(text)
        self.text = text


def confirm_kb(t: Dict[str, str], draft_id: str, notify_boss: bool = True,
               ok_key: str = "ai_btn_ok") -> InlineKeyboardMarkup:
    """[✅ Tasdiqlash] [❌ Bekor qilish] + [🔕 Bossga yuborilmasin] / [🔔 Bossga yuborilsin]."""
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=t[ok_key], callback_data=AiCb(a="ok", d=draft_id).pack()),
         InlineKeyboardButton(text=t["ai_btn_no"], callback_data=AiCb(a="no", d=draft_id).pack())],
        [InlineKeyboardButton(text=t["ai_btn_mute"] if notify_boss else t["ai_btn_unmute"],
                              callback_data=AiCb(a="nb", d=draft_id).pack())]])


class PaySt(StatesGroup):
    name = State()                      # ➕ yangi «qarz kimga» / «pulni kim berdi» nomi yozilmoqda


class StoreSt(StatesGroup):
    name = State()                      # ➕ yangi do'kon nomi yozilmoqda (qoralama yoki paket kartasi)


NEW_STORE, STORE_BACK = -2, -3          # AiStCb.i: ➕ yangi do'kon / yozishdan tugmalarga qaytish


def _cb(target: str, batch: int = 0):
    return lambda a, i=0: AiPayCb(a=a, d=target, i=i, b=batch).pack()


def pick_kb_rows(t: Dict[str, str], draft: Draft, row: Dict[str, Any]) -> List[List[InlineKeyboardButton]]:
    """«Shuni nazarda tutdingizmi?»: [📦 yaqin moslik] ... [➕ Yangi mahsulot] (+ qarzga xaridda [faqat qarz])."""
    cb = _cb(draft.id)
    rows = [[InlineKeyboardButton(text=f"📦 {pn(t, name)}"[:60], callback_data=cb("pick", i))]
            for i, name in enumerate(row.get("cands") or [])]
    rows.append([InlineKeyboardButton(text=t["pick_new"], callback_data=cb("newp"))])
    if draft.kind == "debt_purchase":
        rows.append([InlineKeyboardButton(text=t["np_btn_debt_only"], callback_data=cb("skip"))])
    return rows


def pay_kb(t: Dict[str, str], draft: Draft) -> InlineKeyboardMarkup:
    """Kirim / xarid: avval tovar aniqlanadi, so'ng 💳 Qarzga | ✅ To'langan va keyingi savollar."""
    cancel = InlineKeyboardButton(text=t["ai_btn_no"], callback_data=AiCb(a="no", d=draft.id).pack())
    cb = _cb(draft.id)
    found = PC.pending(draft)
    if found is not None:
        return InlineKeyboardMarkup(inline_keyboard=pick_kb_rows(t, draft, found[1]) + [[cancel]])
    step = draft.pay.get("step", "")
    rows = PAY.step_rows(t, step, cb, draft.pay.get("actors") or (), PC.has_goods(draft))
    if step:
        return InlineKeyboardMarkup(inline_keyboard=rows + [[PAY.back_button(t, cb), cancel]])
    rows.append([InlineKeyboardButton(text=t["pc_btn_store"], callback_data=AiCb(a="st", d=draft.id).pack())])
    if draft.payload.get("new_item"):               # ➕ tovarsiz, faqat do'kon qarzi
        rows.append([InlineKeyboardButton(text=t["np_btn_debt_only"],
                                          callback_data=AiCb(a="od", d=draft.id).pack())])
    on = draft.payload.get("notify_boss", True) is not False
    rows.append([cancel])
    rows.append([InlineKeyboardButton(text=t["ai_btn_mute"] if on else t["ai_btn_unmute"],
                                      callback_data=AiCb(a="nb", d=draft.id).pack())])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def purchase_kb(t: Dict[str, str], draft: Draft) -> InlineKeyboardMarkup:
    """🏪 Kirim / xarid. Faqat 🥗 oziq-ovqat hisobi oddiy [✅][❌] bilan qoladi — qolgani `pay_kb`."""
    if PC.needs_pay(draft):
        return pay_kb(t, draft)
    kb = confirm_kb(t, draft.id, draft.payload.get("notify_boss", True) is not False)
    row = [InlineKeyboardButton(text=t["pc_btn_store"], callback_data=AiCb(a="st", d=draft.id).pack())]
    if PC.can_be_cash(draft):
        row.append(InlineKeyboardButton(text=t["pc_btn_credit" if draft.payload.get("cash") else "pc_btn_cash"],
                                        callback_data=AiCb(a="cs", d=draft.id).pack()))
    kb.inline_keyboard.insert(1, row)
    if draft.payload.get("new_product") or draft.payload.get("new_item"):
        kb.inline_keyboard[0][0].text = t["np_btn_ok"]
    if draft.payload.get("new_item"):               # ➕ tovarsiz, faqat do'kon qarzi
        kb.inline_keyboard.insert(1, [InlineKeyboardButton(text=t["np_btn_debt_only"],
                                                           callback_data=AiCb(a="od", d=draft.id).pack())])
    return kb


def store_ask_kb(t: Dict[str, str], draft: Draft) -> InlineKeyboardMarkup:
    """🏪 «Qaysi do'kondan keldi?» — mavjud / oxirgi do'konlar (yangi nomni yozib yoki aytib yuborsa ham bo'ladi)."""
    rows: List[List[InlineKeyboardButton]] = [[]]
    for i, o in enumerate(draft.store_opts):
        label = ("➕ " if o.get("new") else "") + str(o["name"])
        if len(rows[-1]) == 2:
            rows.append([])
        rows[-1].append(InlineKeyboardButton(text=label[:40], callback_data=AiStCb(d=draft.id, i=i).pack()))
    rows.append([InlineKeyboardButton(text=t["wh_btn_new_supplier"],
                                      callback_data=AiStCb(d=draft.id, i=NEW_STORE).pack())])
    last = [InlineKeyboardButton(text=t["ai_btn_no"], callback_data=AiCb(a="no", d=draft.id).pack())]
    if not PC.needs_store(draft):
        last.insert(0, InlineKeyboardButton(text=t["pc_btn_back"], callback_data=AiStCb(d=draft.id, i=-1).pack()))
    return InlineKeyboardMarkup(inline_keyboard=[r for r in rows if r] + [last])


def draft_kb(t: Dict[str, str], draft: Draft) -> InlineKeyboardMarkup:
    if draft.kind == "del_choose":                  # 🗑 qaysi yozuv: sana · miqdor · summa · do'kon
        rows = [[InlineKeyboardButton(text=c["label"][:60], callback_data=RowCb(d=draft.id, i=i).pack())]
                for i, c in enumerate(draft.payload["choices"])]
        rows.append([InlineKeyboardButton(text=t["ai_btn_no"], callback_data=AiCb(a="no", d=draft.id).pack())])
        return InlineKeyboardMarkup(inline_keyboard=rows)
    if draft.ask_store or PC.needs_store(draft):
        return store_ask_kb(t, draft)
    if draft.payload.get("future_iso"):             # 📅 kelajak sana: faqat «bugun bilan» yoki «bekor»
        from app.utils.dates import today_tashkent
        return future_kb(t, draft, today_tashkent())
    if PC.is_purchase(draft):
        return purchase_kb(t, draft)
    return confirm_kb(t, draft.id, draft.payload.get("notify_boss", True) is not False,
                      "debt_all_btn_ok" if draft.kind == "debt_settle_all" else "ai_btn_ok")


def _question(t: Dict[str, str], draft: Draft) -> str:
    """Kartaning ostidagi joriy savol."""
    if draft.ask_store or PC.needs_store(draft) or draft.payload.get("future_iso") or not PC.needs_pay(draft):
        return ""
    found = PC.pending(draft)
    if found is not None:
        return "\n\n" + PC.pick_text(t, found[1])
    step = draft.pay.get("step", "")
    return "\n\n" + t[PAY.ASK[step]] if step else ""     # 1-bosqich: tugmalarning o'zi yetarli (karta 5 qator)


def card_text(t: Dict[str, str], draft: Draft) -> str:
    """Karta + joriy holat: «🔔 Bossga yuboriladi» / «🌙 Bossga yuborilmadi — kechki hisobotga» /
    «🔕 Bossga yuborilmaydi» (tugma bilan almashadi)."""
    if PC.is_purchase(draft):                       # 🏪 ixcham karta: payload dan qayta chiziladi, ortiqcha qatorsiz
        if draft.ask_store and not PC.needs_store(draft):
            return f"{t['pc_ask_store']}\n📦 {PC.product_line(t, draft)}"
        draft.card = PC.render(t, draft)
        return draft.card + _question(t, draft)
    if draft.kind in ("outflow", "del_choose"):
        return draft.card
    from app.services import test_mode
    on = draft.payload.get("notify_boss", True) is not False
    if on and test_mode.is_on():
        state = t["test_mode_card"]                 # 🔕 Test rejimi: Bossga xabar yuborilmaydi
    elif on:
        state = t["ai_nb_state_on"]
    elif draft.payload.get("deferred"):
        state = t["ai_nb_state_deferred"]
    else:
        state = t["ai_nb_state_off"]
    return f"{draft.card}\n\n{state}"


def _no_tags(text: str) -> str:
    import re as _re
    return _re.sub(r"<[^>]+>", "", text)


UNDO_KINDS = {"inflow", "outflow", "adjust", "other", "food_tx", "shop", "debt_pay", "debt_purchase", "worker_mark"}


def tx_key(draft: Draft) -> str:
    """Barqaror amal kaliti (Boss dedup va «Bossga yuborilmadi» daftari)."""
    return f"{draft.source or 'ai'}:{draft.id}"


async def record_ledger(user: User, draft: Draft, settings: Optional[Settings], status: str) -> None:
    """📒 Operatsion yozuv kunlik daftarga: kechki yagona hisobot shu yerdan yig'iladi."""
    from app.services import boss_ledger
    if draft.kind not in boss_ledger.DEFERRED_KINDS:
        return
    tz = getattr(settings, "timezone", None)
    day = datetime.now(tz).date().isoformat() if tz is not None else date.today().isoformat()
    await boss_ledger.record(tx_key(draft), day, draft.kind, draft.payload, source=draft.source or "ai",
                             user_id=user.id, who=user.full_name, role=getattr(user.role, "value", "") or "",
                             card=draft.card, status=status)


# 🔔 tasdiqlangandan keyin Bossga qisqa xabar (o'z xabarini yuboradigan turlardan tashqari)
NOTICE_KINDS = {"inflow", "outflow", "adjust", "price", "other", "del_in", "del_out", "edit_in", "edit_out",
                "del_other", "edit_other", "rename", "del_product", "product", "dir_del", "store_add",
                "store_rename", "store_del", "debt_edit", "debt_del", "category_add", "product_edit",
                "category_rename", "category_del", "worker_salary", "to_cash"}


async def _boss_notice(bot, repo, user: User, draft: Draft) -> int:
    """✅ Tasdiqlangan amal haqida Boss(lar)ga (+ Admin nusxasi) darhol xabar. 🔕 holatida chaqirilmaydi."""
    import re as _re
    from app.services.boss_reports import send_to_bosses
    from app.core.permissions import Role
    if bot is None or repo is None or draft.kind not in NOTICE_KINDS or user.role == Role.BOSS or draft.links:
        return 0                    # Bossning o'z amali — o'ziga qaytarilmaydi; qarzli kirim — «💳 Qarzga xarid» xabari ketgan
    from app.services import notices
    # 🔔 Bossning o'z tilida, 3–5 qator, faqat biznes fakti (karta matni / ichki atamalar emas)
    if notices.build(get_texts("uz"), "uz", draft.kind, draft.payload, user.full_name, draft.card) is None:
        return 0

    def build(bt: Dict[str, str], lang: str) -> str:
        return notices.build(bt, lang, draft.kind, draft.payload, user.full_name, draft.card) or ""
    try:                                          # 🔁 bitta amal — Bossga bitta xabar (tugma / AI / fon)
        return await send_to_bosses(bot, repo, build, dedup_key=f"{tx_key(draft)}:notice", via=draft.source or "ai")
    except Exception:
        logger.exception("Bossga tasdiq xabarini yuborib bo'lmadi")
        return 0


def _n(x: Any) -> str:
    from app.utils.formatting import format_qty
    return format_qty(x or 0, " ", 2)


def _neg(t: Dict[str, str], product, qty: float) -> str:
    from app.services.i18n_names import localize_product_name, localize_unit
    lang = t.get("lang_code", "uz")
    return t["neg_stock_block"].format(product=escape(localize_product_name(product.name, lang)),
                                       stock=_n(max(product.stock, 0)), unit=escape(localize_unit(product.unit, lang)),
                                       qty=_n(qty))


def allowed(user: User, draft: Draft) -> bool:
    perm = KIND_PERMISSION.get(draft.kind)
    perms = perm if isinstance(perm, tuple) else (perm,)
    return perm is not None and any(has_permission(user.role, x) for x in perms)


async def _sync_days(days: List[Optional[date]], flows, settings: Settings) -> None:
    """Saqlangan kunlik hisob (Dashboard, hisobotlar): bugun — commit, o'tgan kunlar — resync_day."""
    if flows is None:
        return
    today = datetime.now(settings.timezone).date()
    for d in {d for d in days if d is not None}:
        try:
            if d == today:
                await flows.commit(today)
            elif d < today:
                await flows.resync_day(d)
        except Exception:
            logger.exception("flows_store ni yangilab bo'lmadi: %s", d)


async def _low_alert(names, warehouse, bot, repo, user, consumed: bool = True) -> None:
    if bot is not None and repo is not None:
        await _send_low_alert(bot, repo, user, list(names), warehouse, consumed)


async def _shop_audit_notice(bot, repo, user: User, day: date, old: int, new: int, reason: str) -> int:
    from app.services.boss_reports import send_to_bosses
    from app.services.shop_audit import format_audit_notice

    def build(bt: Dict[str, str], lang: str) -> str:
        return format_audit_notice(bt, day, old, new, user.full_name, reason)

    try:
        return await send_to_bosses(bot, repo, build)
    except Exception:
        logger.exception("Tuzatish xabarini yuborib bo'lmadi")
        return 0


def _day(iso: str) -> Optional[date]:
    try:
        return date.fromisoformat(iso) if iso else None
    except ValueError:
        return None


async def _debt_alert(bot, repo, key: str, user: User, store: str, desc: str, amount: float, day: date,
                      debt: float) -> None:
    from app.services.boss_reports import send_to_bosses

    def build(bt: Dict[str, str], lang: str) -> str:
        return bt[key].format(store=escape(store), desc=escape(desc), amount=_n(amount), date=day.strftime("%d.%m.%Y"),
                              debt=_n(debt), who=escape(user.full_name))
    if bot is None or repo is None:
        return
    try:
        await send_to_bosses(bot, repo, build)               # Boss + Admin nusxasi
    except Exception:
        logger.exception("Qarz xabarini yuborib bo'lmadi")


async def _debt_all_alert(bot, repo, user: User, done, total: float, day: date) -> None:
    from app.services.boss_reports import send_to_bosses

    def build(bt: Dict[str, str], lang: str) -> str:
        lines = "\n".join(f"🏪 {escape(store)} — {format_uzs(amount)}" for store, amount in done)
        return bt["debt_alert_all"].format(lines=lines, total=_n(total), date=day.strftime("%d.%m.%Y"),
                                           who=escape(user.full_name))
    if bot is None or repo is None:
        return
    try:
        await send_to_bosses(bot, repo, build)
    except Exception:
        logger.exception("Qarz xabarini yuborib bo'lmadi")


async def _ensure_new_lines(warehouse, p: Dict[str, Any], user: User) -> None:
    """➕ Kartada «Yangi mahsulot» tanlangan qatorlar: «Приход» dan oldin katalogga."""
    for r in p.get("lines") or []:
        if r.get("new") and r.get("name"):
            await _ensure_product(warehouse, r["name"], r["punit"], user)


async def _credit_inflow(t: Dict[str, str], user: User, debts, warehouse, flows, settings, bot, repo, tx: str,
                         day: date, store: str, p: Dict[str, Any], draft: Optional[Draft] = None) -> str:
    """📥 Qarzga olingan tovar katalogda bo'lsa — «Приход» ga ham (bir marta). Natija qatori ('' — oziq-ovqat)."""
    from app.services import credit_inflow as CI
    from app.services.resolve import is_food
    if warehouse is None or p.get("no_inflow") or is_food(store) or is_food(p["description"]):
        return ""
    entry = await debts.entry_by_tx(tx) if hasattr(debts, "entry_by_tx") else None
    if entry is None:
        return ""
    res = await CI.record(debts._db, warehouse, entry.id, day, store, p["description"], float(p["amount"]),
                          rows=p.get("lines"))
    if res.status == "added":
        await after_inflow(warehouse, flows, settings, res.items, res.rows, day, bot, repo, user)
        if draft is not None:
            draft.links = [{"id": entry.id, "store": store}]
    return CI.result_text(t, res)


async def after_inflow(warehouse, flows, settings, items, rows, day: date, bot, repo, user) -> None:
    """«Приход» yozilgach: narxsiz nazorat, surilgan qatorlar, kunlik hisob, kam qoldiq."""
    await _track_inflow(warehouse, items, rows)
    if day < datetime.now(settings.timezone).date():         # qatorlar surildi: narxsiz kirimlar qayta moslanadi
        try:
            await _reconcile_unpriced(warehouse, await warehouse.unpriced())
        except Exception:
            logger.exception("Narxsiz kirimlarni moslab bo'lmadi")
    await _sync_days([day], flows, settings)


async def arrival_report(t: Dict[str, str], user: User, bot, repo, day: date, res) -> List[str]:
    """💳 Kirim bilan birga yozilgan qarzlar: Boss xabari + javob qatorlari."""
    lines = []
    for d in res.debts:
        if d.created:
            await _debt_alert(bot, repo, "debt_alert_purchase", user, d.store, d.description, d.amount, day, d.debt)
            lines.append(t["pc_done_debt"].format(store=escape(d.store), amount=d.amount, id=d.entry_id, debt=d.debt))
        else:
            lines.append(t["pc_done_linked"].format(store=escape(d.store), id=d.entry_id))
    return lines


async def _ensure_product(warehouse, name: str, unit: str, user: User) -> None:
    """➕ Yangi tovar (bir marta): Остатки + Справочник (RU / UZ / кирилл). Bor bo'lsa — qayta yaratilmaydi."""
    from app.services import categories
    from app.services.warehouse import DuplicateError
    if warehouse is None or await warehouse.product(name, force=True) is not None:
        return
    catalog = await warehouse.catalog()
    category = categories.suggest(name, [(x.name, x.category) for x in catalog]) or ""
    try:
        await warehouse.add_product(name, category, unit, 1.0, 0.0, by=user.full_name)
    except DuplicateError:
        pass
    warehouse.invalidate()


async def _execute_inflow(draft: Draft, t: Dict[str, str], user: User, warehouse, flows, settings, bot, repo, debts,
                          today: date) -> str:
    """📥 Приход + (kuzatiladigan do'kon, naqd emas) 💳 Долги магазинам + Баланс магазинов."""
    from app.services import arrival_debt as AD
    p = draft.payload
    items = [InflowItem(name=p["name"], unit=p["unit"], qty=p["qty"], price=p.get("price"),
                        supplier=p["supplier"], boxes=p.get("boxes") or 0.0, pack=p.get("pack") or 1.0)]
    day = date.fromisoformat(p["iso"]) if p.get("iso") else today
    credit = p.get("pay_done") == "credit"                    # 💳 Qarzga tanlangan — yangi do'kon ham yoziladi
    res = await AD.save(debts, warehouse, items, day, user.full_name, f"in:{draft.id}", cash=bool(p.get("cash")),
                        force_credit=credit, method=p.get("method") or "", payer=p.get("payer") or "",
                        party=p.get("party") or "")
    draft.links = [{"id": d.entry_id, "store": d.store} for d in res.debts]
    await after_inflow(warehouse, flows, settings, res.items, res.rows, day, bot, repo, user)
    lines = [t["ai_done_inflow"].format(tab=escape(warehouse.inflow_tab), rows=", ".join(map(str, res.rows)))]
    lines += await arrival_report(t, user, bot, repo, day, res)
    if p.get("cash"):
        lines.append(_paid_done(t, p))
    else:
        if res.unpriced:
            lines.append(t["pc_done_unpriced"])
        if credit and p.get("party") and res.debts:
            lines.append(PAY.credit_line(t, p["party"]))
    return "\n".join(lines)


def _paid_done(t: Dict[str, str], p: Dict[str, Any]) -> str:
    if p.get("pay_done") != "paid":
        return t["pc_done_cash"]
    return PAY.paid_line(t, p.get("method") or "naqd", p.get("payer") or "")


async def _execute_cash_purchase(t: Dict[str, str], user: User, warehouse, flows, settings, bot, repo, day: date,
                                 p: Dict[str, Any]) -> str:
    """💵 Bir nechta tovarli xarid naqd: FAQAT «Приход» (qarz va balans o'zgarmaydi)."""
    from app.services import credit_inflow as CI
    if warehouse is None:
        raise DraftFailed(t["pc_cash_no_item"])
    supplier = paid_party(p["store"], p.get("method") or "naqd", p.get("payer") or "")
    items, missing = await CI.cash_items(warehouse, p["description"], p["store"], float(p["amount"]),
                                         supplier=supplier, rows=p.get("lines"))
    if not items:
        raise DraftFailed(t["pc_cash_no_item"])
    rows = await warehouse.save_inflow(items, day)
    await after_inflow(warehouse, flows, settings, items, rows, day, bot, repo, user)
    lines = [t["ci_added"].format(items=CI.items_text(t, items)), _paid_done(t, p)]
    if missing:
        lines.append(t["pc_cash_failed_items"].format(names=escape(", ".join(missing))))
    return "\n".join(lines)


async def _execute_to_cash(draft: Draft, t: Dict[str, str], warehouse, debts, shop) -> str:
    """💵 «Bu naqd edi»: Приход qoladi, qarz yozuvi o'chadi, Баланс qayta hisoblanadi."""
    from app.services import arrival_debt as AD
    if debts is None or warehouse is None:
        raise DraftFailed(t["ai_fail_generic"])
    try:
        r = await AD.mark_cash(debts, warehouse, int(draft.payload["id"]), getattr(shop, "food_sync", None))
    except LookupError:
        raise DraftFailed(t["ai_fail_debt_moved"])
    except AD.AlreadyPaid as e:
        raise DraftFailed(t["ai_fail_debt_negative"].format(debt=_n(e.debt)))
    return t["tc_done"].format(amount=r.amount, store=escape(r.store), debt=r.debt)


async def _execute_attendance(draft: Draft, t: Dict[str, str], user: User, attendance, att_store, settings,
                              bot, repo) -> str:
    """Yo'qlama: Google Sheets + SQLite, yuborilgan kun — ishchilarga xabar; Bossga kuniga faqat 1 marta."""
    from app.services.attendance import HolidayError, SheetChangedError
    from app.services.attendance_grid import is_saturday
    from app.services.boss_reports import attendance_day_text, send_to_bosses
    from app.services.worker_notify import notify_workers
    p = draft.payload
    day = date.fromisoformat(p["iso"])
    data = await attendance.peek_day(day)
    if data is None or list(data[0]) != list(p["names"]):
        raise DraftFailed(t["att_sheet_changed"])
    names, cur = list(data[0]), list(data[1])
    new = list(p["marks"])
    changes = {i: m for i, m in enumerate(new) if m != cur[i]}
    if changes:
        try:
            await attendance.set_marks(day, names, changes)
        except SheetChangedError:
            raise DraftFailed(t["att_sheet_changed"])
        except HolidayError:
            raise DraftFailed(t["wk_day_holiday"].format(date=day.strftime("%d.%m.%Y")))
        if att_store is not None:
            try:
                await att_store.record_marks(day, [(names[i], m) for i, m in changes.items()], user.id,
                                             int(datetime.now(settings.timezone).timestamp()))
            except Exception:
                logger.exception("Yo'qlamani bazaga yozib bo'lmadi")
    out = t["ai_done_attendance"].format(n=len(changes))
    if att_store is None:
        return out
    if await att_store.is_sent(day):
        if changes and bot is not None and repo is not None:
            idx = sorted(changes)
            await notify_workers(bot, repo, att_store, day, [names[i] for i in idx], [new[i] for i in idx])
        return out
    if p.get("send") and explicitly_muted():
        return out
    if p.get("send") and bot is not None and repo is not None:
        async with att_store.send_lock:                     # kuniga faqat BIR marta (qo'lda yoki avtomatik)
            if await att_store.is_sent(day):
                return out
            unmarked = new.count(None)
            if unmarked and not is_saturday(day):
                return out + "\n" + t["ai_att_not_all"].format(count=unmarked)
            with report_scope():                    # 📋 kunlik yo'qlama hisoboti — 🔕 Test rejimida ham
                delivered = await send_to_bosses(bot, repo, lambda bt, lang: attendance_day_text(
                    bt, day, names, new, user.full_name), dedup_key=f"attendance:{day.isoformat()}", via="ai")
            if delivered:
                await att_store.mark_sent(day, int(datetime.now(settings.timezone).timestamp()), auto=False, by=user.id)
                await notify_workers(bot, repo, att_store, day, names, new)
                out += " " + t["ai_done_att_sent"].format(count=delivered)
    return out


def _worker_error(t: Dict[str, str], e) -> str:
    key = {"last": "wk_err_last", "moved": "wk_err_moved", "bad_input": "wk_salary_bad"}.get(e.code, "wk_err_not_found")
    return t[key].format(name=escape(e.name))


async def _execute_day_op(draft: Draft, t: Dict[str, str], user: User, attendance, att_store, bot, repo) -> str:
    """✏️ Bitta ishchi — bitta kun, 📅 rasmiy dam kunlari (e'lon qilish / bekor qilish)."""
    from app.services import worker_ops
    from app.services.attendance import HolidayError, LayoutError
    from app.services.workers import WorkerError
    p = draft.payload
    if attendance is None:
        raise DraftFailed(t["ai_fail_generic"])
    if draft.kind == "holidays":
        return await worker_ops.apply_holidays(t, attendance, att_store, date.fromisoformat(p["start"]),
                                               date.fromisoformat(p["end"]), user.id, remove=bool(p.get("remove")))
    day = date.fromisoformat(p["iso"])
    try:
        return await worker_ops.apply_mark(t, attendance, att_store, day, int(p["row"]), p["name"], p["mark"],
                                           user.id, bot, repo)
    except HolidayError:
        raise DraftFailed(t["wk_day_holiday"].format(date=worker_ops.dmy(day)))
    except WorkerError as e:
        raise DraftFailed(_worker_error(t, e))
    except LayoutError:
        raise DraftFailed(t["wk_err_layout"])


async def _execute_worker(draft: Draft, t: Dict[str, str], attendance, today: date) -> str:
    from app.locales.texts import month_name
    from app.services.attendance import LayoutError, TemplateMissingError
    from app.services.workers import WorkerError
    from app.utils.formatting import format_uzs
    p = draft.payload
    if attendance is None:
        raise DraftFailed(t["ai_fail_generic"])
    if (p.get("year"), p.get("month")) != (today.year, today.month):
        raise DraftFailed(t["wk_expired"])              # oy almashgan — qayta so'rash kerak
    try:
        if draft.kind == "worker_add":
            res = await attendance.add_worker(today, p["name"], int(p["salary"]))
        elif draft.kind == "worker_salary":
            res = await attendance.set_salary(today, int(p["row"]), p["name"], int(p["salary"]))
        else:
            await attendance.remove_worker(today, int(p["row"]), p["name"])
    except WorkerError as e:
        raise DraftFailed(_worker_error(t, e))
    except TemplateMissingError as e:
        raise DraftFailed(t["wk_err_template"].format(tab=escape(e.tab)))
    except LayoutError:
        raise DraftFailed(t["wk_err_layout"])
    cache_bus.invalidate_all()
    if draft.kind == "worker_remove":
        return t["wk_removed"].format(worker_name=escape(t["wk_row_note"].format(name=p["name"], row=p["row"])))
    if draft.kind == "worker_salary":
        from app.services.worker_ops import salary_done
        return salary_done(t, res)
    lang = t.get("lang_code", "uz")
    return t["wk_added"].format(name=escape(res.name), month=month_name(lang, res.month), year=res.year,
                                row=res.row, salary=format_uzs(res.salary))


async def _execute_store_crud(draft: Draft, t: Dict[str, str], debts, shop=None) -> str:
    """🏪 Do'kon va qarz yozuvlari CRUD (Долги магазинам + Баланс магазинов + Справочник + Приход + SQLite)."""
    p, kind = draft.payload, draft.kind
    if kind == "store_add":
        if p.get("force"):                          # ➕ «Yangi do'kon sifatida» — faqat aynan bir xil nom to'xtatadi
            from app.services.store_resolver import store_key
            exact = next((s for s in await debts.stores() if store_key(s) == store_key(p["name"])), None)
        else:
            exact, _sim = await debts.find_store(p["name"])
        if exact:
            raise DraftFailed(t["ai_fail_exists"].format(name=escape(exact)))
        name = await debts.register_store(p["name"])
        return t["ai_done_store_add"].format(store=escape(name))
    if kind == "store_rename":
        exact, _sim = await debts.find_store(p["new"])
        if exact and exact.casefold() != p["old"].casefold():
            raise DraftFailed(t["ai_fail_exists"].format(name=escape(exact)))
        res = await debts.rename_store(p["old"], p["new"])
        return t["ai_done_store_rename"].format(old=escape(p["old"]), new=escape(p["new"]),
                                                n=res.get("sqlite", 0))
    if kind == "store_del":
        res = await debts.delete_store(p["name"])
        return t["ai_done_store_del"].format(store=escape(p["name"]), n=res.get("sqlite", 0))
    e = await debts.entry(p["id"])
    if e is None or [e.store, e.purchase, e.paid] != list(p["expect"]):
        raise DraftFailed(t["ai_fail_debt_moved"])            # yozuv tasdiqlashgacha o'zgargan / o'chirilgan
    if kind == "debt_edit":
        cur = await debts.balance(e.store)
        amount = p.get("amount")
        delta = 0.0 if amount is None else (float(amount) - e.amount) * (1 if e.kind == "purchase" else -1)
        if cur.debt + delta < -0.01:
            raise DraftFailed(t["ai_fail_debt_negative"].format(debt=_n(cur.debt)))
        new = await debts.edit_entry(e.id, None if amount is None else float(amount), p.get("description"),
                                     date.fromisoformat(p["iso"]) if p.get("iso") else None)
        bal = await debts.balance(new.store)
        return t["ai_done_debt_edit"].format(id=e.id, debt=_n(bal.debt))
    from app.services.cascade import delete_debt_entry
    await delete_debt_entry(debts, getattr(shop, "food_sync", None), e.id)   # 🔗 oziq-ovqat — Магазин ham
    bal = await debts.balance(e.store)
    return t["ai_done_debt_del"].format(id=e.id, debt=_n(bal.debt))


async def _execute_user(draft: Draft, t: Dict[str, str], user: User, repo: Optional[UserRepository], bot,
                        warehouse) -> str:
    """👥 Admin: 👥 Xodimlar & Ustalar tugmalari bilan bir xil natija (foydalanuvchiga xabar + menyu tugmasi)."""
    from app.core.permissions import Role
    from app.keyboards.reply import main_menu_kb
    from app.models import STATUS_PENDING
    from app.services.access import safe_send
    from app.services.webapp_menu import sync_menu_button
    p = draft.payload
    if repo is None:
        raise DraftFailed(t["ai_fail_generic"])
    target = await repo.get(int(p["uid"]))
    if target is None:
        raise DraftFailed(t["already_processed"])
    if target.id == user.id and draft.kind != "user_phone":
        raise DraftFailed(t["cannot_self"])
    name = escape(target.full_name)
    ut = get_texts(target.lang)
    kind = draft.kind
    if kind in ("user_approve", "user_reject") and target.status != STATUS_PENDING:
        raise DraftFailed(t["already_processed"])
    if kind == "user_approve":
        role = Role(p["role"])
        await repo.activate(target.id, role)
        if bot is not None:
            await safe_send(bot, target.id, ut["role_assigned_user"].format(role=ut[f"role_{role.value}"]),
                            reply_markup=main_menu_kb(ut, role, phone=bool(getattr(target, "phone", None))))
            await sync_menu_button(bot, await repo.get(target.id))
        return t["approved_text"].format(name=name, role=t[f"role_{role.value}"])
    if kind == "user_reject":
        await repo.delete(target.id)
        return t["rejected_text"].format(name=name)
    if kind == "user_set_role":
        role = Role(p["role"])
        await repo.set_role(target.id, role)
        if warehouse is not None:
            try:
                from app.services.warehouse import sync_responsible
                await sync_responsible(warehouse, repo)
            except Exception:
                logger.exception("«Ответственные» ni yangilab bo'lmadi")
        if bot is not None:
            await safe_send(bot, target.id, ut["role_changed_user"].format(role=ut[f"role_{role.value}"]),
                            reply_markup=main_menu_kb(ut, role, phone=bool(getattr(target, "phone", None))))
            await sync_menu_button(bot, await repo.get(target.id))
        return t["ai_done_user_role"].format(name=name, role=t[f"role_{role.value}"])
    if kind == "user_link_worker":
        await repo.set_worker_name(target.id, p["name"])
        return t["link_done"].format(name=target.full_name, sheet=p["name"])
    if kind == "user_link_master":
        await repo.set_master_name(target.id, p["name"])
        return t["mlink_done"].format(name=target.full_name, master=p["name"])
    if kind == "user_phone":
        await repo.set_phone(target.id, p["phone"])
        return t["phone_admin_saved"].format(name=name, phone=escape(p["phone"]))
    if kind == "user_remove":
        await repo.delete(target.id)
        if bot is not None:
            from aiogram.types import ReplyKeyboardRemove
            await safe_send(bot, target.id, ut["access_revoked_user"], reply_markup=ReplyKeyboardRemove())
        return t["deleted_text"].format(name=name)
    raise DraftFailed(t["ai_fail_generic"])


# 📅 kelajak sanaga yozilmasligi kerak bo'lgan yangi yozuv turlari (payload["iso"])
FUTURE_GUARDED_KINDS = frozenset({"inflow", "outflow", "shop", "other", "attendance", "debt_purchase", "debt_pay",
                                  "worker_mark"})


def _guard_future(draft: Draft, t: Dict[str, str], today: date) -> None:
    """Kelajak sanali qoralama faqat «📅 Bugungi sana bilan kiritish» orqali (future_iso olib tashlanadi) bajariladi."""
    from app.utils.dates import future_date_text
    p = draft.payload
    fut = p.get("future_iso")
    if not fut and draft.kind in FUTURE_GUARDED_KINDS and p.get("iso"):
        try:
            if date.fromisoformat(str(p["iso"])[:10]) > today:
                fut = p["iso"]
        except ValueError:
            pass
    if fut:
        raise DraftFailed(future_date_text(date.fromisoformat(str(fut)[:10]), today, t))


def future_kb(t: Dict[str, str], draft: Draft, today: date) -> InlineKeyboardMarkup:
    """📅 kelajak sana: [📅 Bugungi sana (...) bilan kiritish] / [❌ Bekor qilish]."""
    from app.utils.dates import future_date_kb
    return future_date_kb(t, today, AiCb(a="td", d=draft.id).pack(), AiCb(a="no", d=draft.id).pack())


async def execute(draft: Draft, t: Dict[str, str], user: User, warehouse, flows, shop, pending,
                  settings: Settings, bot: Optional[Bot], repo: Optional[UserRepository], attendance=None,
                  att_store=None, debts=None) -> str:
    """Qoralamani bajaradi; natija matni. Xato — DraftFailed(matn)."""
    p = draft.payload
    kind = draft.kind
    today = datetime.now(settings.timezone).date()
    _guard_future(draft, t, today)                  # 📅 kelajak sana — Sheets ham, SQLite ham yozilmaydi
    if PC.needs_store(draft):                       # 🏪 do'kon hali tanlanmagan — hech narsa yozilmaydi
        raise DraftFailed(t["pc_ask_store"])
    if kind == "to_cash":
        return await _execute_to_cash(draft, t, warehouse, debts, shop)
    if kind == "debt_purchase" and p.get("new_item"):       # qarz yozuvidan oldin: «Приход» tovarni topsin
        await _ensure_product(warehouse, p["new_item"]["name"], p["new_item"]["unit"], user)
    if kind == "debt_purchase":
        await _ensure_new_lines(warehouse, p, user)
        p["description"] = PC.clean_description(p)          # «kromka 1*19 — 2 ta»
    if kind == "debt_purchase" and p.get("cash"):   # 💵 naqd — FAQAT Приход
        return await _execute_cash_purchase(t, user, warehouse, flows, settings, bot, repo,
                                            date.fromisoformat(p["iso"]), p)
    if kind == "attendance":
        if attendance is None:
            raise DraftFailed(t["ai_fail_generic"])
        return await _execute_attendance(draft, t, user, attendance, att_store, settings, bot, repo)
    if kind in ("worker_add", "worker_remove", "worker_salary"):     # 👷 faqat JORIY oy bloki (eski oylar o'zgarmaydi)
        return await _execute_worker(draft, t, attendance, today)
    if kind in ("worker_mark", "holidays"):         # ✏️ bitta katak / 📅 dam kunlari
        return await _execute_day_op(draft, t, user, attendance, att_store, bot, repo)
    if kind == "debt_sync":                         # 🔄 Admin: SQLite <-> Google Sheets qarz solishtirish
        if debts is None:
            raise DraftFailed(t["ai_fail_generic"])
        res = await debts.reconcile_debts_with_sheets()
        return sync_report(t, res)
    if kind == "rollover":
        from app.services.rollover import rollover_new_year
        res = await rollover_new_year(warehouse, int(p["year"]), bot=bot, repo=repo, flows=flows, shop=shop)
        if res.nothing:
            raise DraftFailed(t["ro_nothing"].format(year=p["year"], old=int(p["year"]) - 1))
        return drop_zero_skipped(t["ro_done"], len(res.skipped_no_price)).format(year=p["year"], n=len(res.carried), value=_n(res.carried_value),
                                   skipped=len(res.skipped_no_price), old=int(p["year"]) - 1)
    if kind in ("store_add", "store_rename", "store_del", "debt_edit", "debt_del"):
        if debts is None:
            raise DraftFailed(t["ai_fail_generic"])
        return await _execute_store_crud(draft, t, debts, shop)
    if kind == "food_tx":
        led = getattr(shop, "food_sync", None)
        cur = await led.tx(p["tx_id"]) if led is not None and hasattr(led, "tx") else None
        if cur is None or abs(float(cur["amount"]) - float(p["expect"])) > 0.5:
            raise DraftFailed(t["ai_fail_moved"])
        if p["action"] == "delete":
            await led.delete(p["tx_id"], user.full_name)
            return t["ai_done_food_del"].format(amount=_n(cur["amount"]))
        res = await led.edit(p["tx_id"], amount=p.get("amount"),
                             day=date.fromisoformat(p["iso"]) if p.get("iso") else None, who=user.full_name)
        return t["ai_done_food_edit"].format(amount=_n(res["amount"]))
    if kind == "debt_close_months":
        if debts is None:
            raise DraftFailed(t["ai_fail_generic"])
        from app.services.debt_months import month_outstanding
        months = [tuple(x) for x in p["months"]]
        cur = month_outstanding(await debts.open_entries(p["store"]))
        if abs(sum(cur.get(k, 0.0) for k in months) - float(p["amount"])) > 1:
            raise DraftFailed(t["ai_fail_moved"])            # tasdiqlashgacha qarz o'zgargan
        done = await debts.close_months(p["store"], months, date.fromisoformat(p["iso"]), user.full_name)
        if not done:
            raise DraftFailed(t["ai_fail_moved"])
        paid = sum(a for _k, a in done)
        bal = await debts.balance(p["store"])
        await _debt_alert(bot, repo, "debt_alert_paid", user, bal.store, "", paid, date.fromisoformat(p["iso"]),
                          bal.debt)
        return t["ai_done_close_months"].format(n=len(done), amount=_n(paid), debt=_n(bal.debt))
    if kind == "store_month_pdf":
        if debts is None or bot is None or repo is None:
            raise DraftFailed(t["ai_fail_generic"])
        from app.services.store_report import send_month_report
        n = await send_month_report(bot, repo, debts, int(p["year"]), int(p["month"]), settings.timezone,
                                    only=p.get("store"))
        return t["fr_sent"].format(n=n) if n else t["fr_sent_none"]
    if kind in ("debt_purchase", "debt_pay", "debt_settle_all"):
        if debts is None:
            raise DraftFailed(t["ai_fail_generic"])
        day = date.fromisoformat(p["iso"])
        if kind == "debt_purchase":
            extra = {"new_store": True} if p.get("new_store") else {}     # 🆕 o'xshash nomga bog'lanmaydi
            tx = f"buy:{draft.id}"                                        # aynan shu xaridning qarz yozuvini topish uchun
            if p.get("party"):
                extra["party"] = p["party"]                               # 👤 «Кому долг»
            bal = await debts.purchase(day, p["store"], p["description"], float(p["amount"]), user.full_name,
                                       tx_id=tx, **extra)
            await _debt_alert(bot, repo, "debt_alert_purchase", user, bal.store, p["description"], float(p["amount"]),
                              day, bal.debt)
            out = t["ai_done_debt_purchase"].format(debt=_n(bal.debt))
            if p.get("party"):
                out += "\n" + PAY.credit_line(t, p["party"])
            note = await _credit_inflow(t, user, debts, warehouse, flows, settings, bot, repo, tx, day, bal.store, p,
                                        draft)
            return out + ("\n" + note if note else "")
        if kind == "debt_pay":
            cur = await debts.balance(p["store"])
            amount = min(float(p["amount"]), cur.debt)
            if amount <= 0:
                raise DraftFailed(t["ai_fail_moved"])
            bal = await debts.pay(day, p["store"], amount, user.full_name)
            await _debt_alert(bot, repo, "debt_alert_paid", user, bal.store, "", amount, day, bal.debt)
            return t["ai_done_debt_pay"].format(debt=_n(bal.debt))
        open_ = {b.store.casefold(): b.debt for b in await debts.balances()}
        want = {str(store).casefold(): float(amount) for store, amount in p["stores"]}
        if set(open_) != set(want) or any(abs(open_[k] - v) > 0.5 for k, v in want.items()):
            raise DraftFailed(t["debt_all_moved"])          # kartadan keyin qarz o'zgargan — qaytadan ko'rsatiladi
        done = await debts.close_all(day, user.full_name)
        total = sum(amount for _store, amount in done)
        await _debt_all_alert(bot, repo, user, done, total, day)
        return t["ai_done_debt_all"].format(n=len(done), total=_n(total))
    if kind == "shop_send":                         # 📤 🥗 tugmadagi «Bossga yuborish» bilan bir xil
        from app.services import boss_ledger
        from app.services.boss_reports import format_shop_daily, send_to_bosses
        day = date.fromisoformat(p["iso"])
        key = day.isoformat()
        if pending is not None and await pending.is_sent("shop", key) is True:
            raise DraftFailed(t["shop_already_sent"])
        found = await shop.get_day(day)
        if not found or not found[0] or found[1] is None:
            raise DraftFailed(t["no_data"])
        amount, month_total = found[1], await shop.month_total_until(day)
        now_ts = int(datetime.now(settings.timezone).timestamp())
        if await boss_ledger.was_sent(f"shop:{key}"):
            if pending is not None:
                await pending.mark_sent("shop", key, now_ts)
            raise DraftFailed(t["shop_already_sent"])
        with report_scope():                         # 📤 ataylab yuborilgan kunlik hisobot — 🔕 Test rejimida ham
            delivered = await send_to_bosses(bot, repo, lambda bt, lang: format_shop_daily(bt, day, amount,
                                                                                           month_total),
                                             dedup_key=f"shop:{key}", via="button")
        if delivered == 0:
            raise DraftFailed(t["att_no_boss"])
        if pending is not None:
            await pending.mark_sent("shop", key, now_ts)
        return t["shop_sent"].format(date=day.strftime("%d.%m.%Y"), count=delivered)
    if kind == "product_edit":
        try:
            await warehouse.update_product(p["name"], unit=p.get("unit"), category=p.get("category"),
                                           min_stock=p.get("min"), pack=p.get("pack"))
        except NotFoundError:
            raise DraftFailed(t["wh_not_in_catalog"])
        return t["ai_done_product_edit"]
    if kind == "category_rename":
        n = await warehouse.rename_category(p["old"], p["new"])
        return t["ai_done_cat_rename"].format(count=n)
    if kind == "category_del":
        count = (await warehouse.category_counts()).get(p["name"].casefold(), 0)
        if count:
            raise DraftFailed(t["wh_cat_has_products"].format(count=count))
        await warehouse.delete_category(p["name"])
        return t["ai_done_cat_del"]
    if kind.startswith("user_"):
        return await _execute_user(draft, t, user, repo, bot, warehouse)
    if kind == "category_add":
        if not await warehouse.add_category(p["name"]):
            raise DraftFailed(t["ai_fail_exists"].format(name=escape(p["name"])))
        cache_bus.invalidate_all()
        return t["ai_done_category"]
    if kind == "inflow" and p.get("new_product"):
        await _ensure_product(warehouse, p["name"], p["unit"], user)
    product = None
    if kind in ("inflow", "outflow", "adjust"):
        product = await warehouse.product(p["name"], force=True)
        if product is None:
            raise DraftFailed(t["wh_not_in_catalog"])

    if kind == "inflow":
        return await _execute_inflow(draft, t, user, warehouse, flows, settings, bot, repo, debts, today)

    if kind == "outflow":
        if p["qty"] > product.stock + 1e-9:
            raise DraftFailed(_neg(t, product, abs(float(p.get("qty") or p.get("delta") or 0))))
        day = date.fromisoformat(p["iso"]) if p.get("iso") else today
        await warehouse.save_outflow([OutflowItem(name=p["name"], unit=p["unit"], qty=p["qty"],
                                                  purpose=p.get("purpose", ""), recipient=p["recipient"],
                                                  stock_before=product.stock)], day)
        await warehouse.remember_name(RECIPIENT, p["recipient"])        # yangi usta Справочник ga
        await _sync_days([day], flows, settings)
        await _low_alert([p["name"]], warehouse, bot, repo, user)
        after = await warehouse.product(p["name"], force=True)
        return t["ai_done_outflow"].format(tab=escape(warehouse.outflow_tab),
                                           stock=_n(after.stock if after else product.stock - p["qty"]),
                                           unit=escape(pu(t, product.unit)))

    if kind == "adjust":
        from app.services.warehouse import NegativeStockError
        target = p.get("target")                        # 🎯 «qoldig'ini 50 qil»: farq HOZIRGI qoldiqdan olinadi
        try:
            _old, _delta, new_stock = await warehouse.adjust_stock(
                p["name"], delta=None if target is not None else float(p["delta"]),
                target=float(target) if target is not None else None)
        except NegativeStockError as exc:
            raise DraftFailed(_neg(t, exc.product, exc.qty))
        except NotFoundError:
            raise DraftFailed(t["wh_not_in_catalog"])
        await _sync_days([today], flows, settings)
        if _delta < 0:
            await _low_alert([p["name"]], warehouse, bot, repo, user)
        return t["ai_done_adjust"].format(stock=_n(new_stock), unit=escape(pu(t, product.unit)))

    if kind in ("del_in", "del_out", "edit_in", "edit_out"):
        expect = p["expect"]
        old_day = _day(expect.get("iso", ""))
        if kind in ("del_in", "edit_in"):
            # kirimni o'chirish / kamaytirish: qoldiq 0 dan pastga tushmasin (keshsiz o'qish)
            prod = await warehouse.product(p["name"], force=True)
            old_qty = float(expect.get("qty") or 0)
            fields = p.get("fields") or {}
            if kind == "del_in":
                removed = old_qty                                   # butun kirim olib tashlanadi
            else:
                removed = old_qty - float(fields["qty"]) if "qty" in fields else 0.0
            if prod is not None and removed > 0 and prod.stock - removed < -1e-9:
                raise DraftFailed(_neg(t, prod, removed))
        try:
            if kind.startswith("del"):
                gone = await warehouse.delete_entry(expect)
                detail = t["ai_done_deleted"]
                if kind == "del_in" and gone is not None and debts is not None:
                    # 🔗 qarzga kirim: «Долги магазинам» / «Баланс магазинов» dagi xarid ham qaytariladi
                    from app.services.cascade import reverse_inflow_debt
                    from app.services.supplier_debts import DebtSyncError
                    try:
                        if await reverse_inflow_debt(debts, gone.day, gone.party, gone.name, gone.qty, gone.unit,
                                                     gone.price):
                            detail += "\n" + t["cx_debt_reversed"].format(store=escape(party_store(gone.party)))
                    except DebtSyncError:                # kirim o'chdi, qarz esa yo'q — jim qolmaydi
                        detail += "\n" + t["debt_sync_inflow_failed"].format(store=escape(party_store(gone.party)))
            else:
                fields = dict(p["fields"])
                if kind == "edit_out" and "qty" in fields:
                    prod = await warehouse.product(p["name"], force=True)
                    extra = float(fields["qty"]) - float(expect.get("qty") or 0)
                    if prod is not None and extra > prod.stock + 1e-9:
                        raise DraftFailed(_neg(t, prod, extra))
                await warehouse.update_entry(expect, fields)
                detail = t["ai_done_edited"]
        except NotFoundError:
            raise DraftFailed(t["ai_fail_moved"])
        if kind.endswith("_in"):                     # narxsiz kirimlar: o'chgan / siljigan qatorlar
            try:
                await _reconcile_unpriced(warehouse, await warehouse.unpriced())
            except Exception:
                logger.exception("Narxsiz kirimlarni moslab bo'lmadi")
        new_day = _day((p.get("fields") or {}).get("iso", ""))
        await _sync_days([old_day, new_day], flows, settings)
        fields = p.get("fields") or {}                      # qoldiq kamaydimi: kirim o'chdi / kamaydi, chiqim oshdi
        change = float(fields["qty"]) - float(expect.get("qty") or 0) if "qty" in fields else 0.0
        if kind == "del_in" or (kind == "edit_in" and (change < 0 or "name" in fields)) or (
                kind == "edit_out" and (change > 0 or "name" in fields)):
            # 🔊 faqat chiqim ko'paysa / mahsuloti almashsa — sarf; kirimni tuzatish yashirishni bekor qilmaydi
            await _low_alert([n for n in (p["name"], fields.get("name")) if n], warehouse, bot, repo, user,
                             consumed=kind == "edit_out")
        return detail

    if kind == "product":
        try:
            row = await warehouse.add_product(p["name"], p["category"], p["unit"], float(p["pack"]), float(p["min"]),
                                              by=user.full_name)
        except DuplicateError:
            raise DraftFailed(t["ai_fail_exists"].format(name=escape(p["name"])))
        if warehouse.product_log is not None:
            try:
                await warehouse.product_log.add(warehouse.today(), user.id, user.full_name, p["name"], p["category"],
                                                p["unit"], float(p["min"]))
            except Exception:
                logger.exception("Yangi mahsulot jurnaliga yozib bo'lmadi")
        return t["ai_done_product"].format(row=row)

    if kind == "rename" and p.get("lang") in ("uz", "cyrl"):
        try:
            await warehouse.set_localized_name(p["old"], p["lang"], p["new"])   # faqat Справочник ustuni
        except LanguageLockError:
            raise DraftFailed(t["ai_rename_lang_lock"])
        except NotFoundError:
            raise DraftFailed(t["wh_not_in_catalog"])
        return t["ai_done_rename_lang"].format(name=escape(p["new"]))

    if kind == "rename":
        try:
            await warehouse.rename_product(p["old"], p["new"], lang=p.get("lang", "ru"))   # karta tili
        except LanguageLockError:
            raise DraftFailed(t["ai_rename_lang_lock"])
        except DuplicateError:
            raise DraftFailed(t["ai_fail_exists"].format(name=escape(p["new"])))
        except NotFoundError:
            raise DraftFailed(t["wh_not_in_catalog"])
        if warehouse.product_log is not None:
            await warehouse.product_log.rename(p["old"], p["new"])
        try:
            await _reconcile_unpriced(warehouse, await warehouse.unpriced())
        except Exception:
            logger.exception("Narxsiz kirimlarni moslab bo'lmadi")
        return t["ai_done_rename"]

    if kind == "del_product":
        try:
            await warehouse.delete_product(p["name"])
        except NotFoundError:
            raise DraftFailed(t["wh_not_in_catalog"])
        except LastProductError:
            raise DraftFailed(t["ai_fail_last_product"])
        if warehouse.product_log is not None:
            await warehouse.product_log.delete(p["name"])
        return t["ai_done_del_product"]

    if kind in ("dir_add", "dir_del"):
        if kind == "dir_add":
            await warehouse.add_directory_value(p["dk"], p["value"])
            return t["ai_done_dir"]
        try:
            await warehouse.delete_directory_value(p["dk"], p["value"])
        except NotFoundError:
            raise DraftFailed(t["ai_fail_dir_missing"].format(name=escape(p["value"])))
        return t["ai_done_dir_del"].format(name=escape(p["value"]))

    if kind == "price":
        try:
            total = await warehouse.set_price(int(p["row"]), p["name"], float(p["price"]))
        except NotFoundError:
            raise DraftFailed(t["ai_fail_moved"])
        await _resolve_unpriced(warehouse, {"name": p["name"], "qty": p["qty"], "iso": p.get("iso", "")})
        d = _day(p.get("iso", ""))
        await _sync_days([d], flows, settings)
        return t["ai_done_price"].format(total=_n(total))

    if kind in ("shop", "clear_shop"):
        from app.services.attendance import LayoutError, TemplateMissingError
        from app.services.shop import NoBlockError, NotEnteredError
        day = date.fromisoformat(p["iso"])
        sent = pending is not None and await pending.is_sent("shop", day.isoformat()) is True
        ledger = getattr(shop, "food_sync", None)
        additive = kind == "shop" and bool(p.get("add")) and hasattr(ledger, "add")
        if sent and not p.get("reason") and not additive:
            raise DraftFailed(t["ai_fail_sent"])          # yuborilgandan keyin — faqat sabab bilan
        try:
            if additive:                                  # ➕ yangi xarid: tx_id bilan Магазин + Note + qarz qatori
                row = await ledger.add(day, float(p["add"]), p.get("description") or "", user.full_name)
                new = int(round(row["day_total"]))
                old = new - int(round(float(p["add"])))
                sent = False
            elif kind == "shop":
                await shop.set_day(day, int(p["amount"]), (day.year, day.month) == (today.year, today.month))
                old, new = int(p.get("old") or 0), int(p["amount"])
            else:
                old, new = await shop.clear_day(day), 0
        except TemplateMissingError as exc:
            raise DraftFailed(t["shop_no_template"].format(tab=escape(exc.tab)))
        except LayoutError:
            raise DraftFailed(t["shop_layout_error"])
        except NoBlockError:
            raise DraftFailed(t["shop_no_block"].format(date=day.strftime("%d.%m.%Y")))
        except NotEnteredError:
            raise DraftFailed(t["ai_fail_moved"])
        if sent:
            # hisobot qayta yuborilmaydi — faqat ✏️ tuzatish xabari Boss va Adminga
            count = await _shop_audit_notice(bot, repo, user, day, old, new, p.get("reason", ""))
            return t["ai_done_shop_audit"].format(count=count)
        # ⏰ kunlik avto-hisobot rejalashtiruvchidan boradi — 🔕 Test rejimida ham (faqat qo'lda 🔕 to'xtatadi)
        if kind == "shop" and pending is not None and not explicitly_muted():
            # 🌙 AI orqali (Bossga yuborilmadi) — 30 daqiqalik avto-yuborish yo'q: kechki hisobotda jamlanadi
            await pending.ready("shop", day.isoformat(), user.id, int(datetime.now(settings.timezone).timestamp()))
        if kind == "clear_shop":
            return t["ai_done_shop_clear"]
        return t["ai_done_shop"].format(month=_n(await shop.month_total_until(day)))

    if kind in ("other", "del_other", "edit_other"):
        other = getattr(warehouse, "other", None)
        if other is None:
            raise DraftFailed(t["ai_fail_generic"])
        if kind == "other":
            await other.add(date.fromisoformat(p["iso"]), p["category"], p["description"], float(p["amount"]),
                            user.full_name)
            return t["ai_done_other"]
        try:
            if kind == "del_other":
                await other.delete(p["expect"])
                return t["ai_done_other_del"]
            await other.update(p["expect"], p["fields"])
            return t["ai_done_other_edit"]
        except LookupError:
            raise DraftFailed(t["ai_fail_moved"])
    raise DraftFailed(t["ai_fail_generic"])


async def run_confirmed(draft: Draft, t: Dict[str, str], user: User, warehouse=None, flows=None, shop=None,
                        pending=None, settings: Optional[Settings] = None, bot: Optional[Bot] = None,
                        repo: Optional[UserRepository] = None, audit=None, attendance=None, att_store=None,
                        debts=None) -> Tuple[bool, str]:
    """Bitta (allaqachon `take` qilingan) qoralamani bajaradi: 🔔 Boss xabari, 📒 kunlik daftar, 🧾 audit, keshlar.
    Karta tugmasi ham, 📦 «✅ Hammasini tasdiqlash» ham shu yerdan o'tadi. -> (muvaffaqiyat, natija matni)."""
    ok = False
    from app.services.notify import test_muted
    quiet = draft.payload.get("notify_boss", True) is False
    deferred = quiet and bool(draft.payload.get("deferred"))
    testing = test_muted() and not quiet            # 🔕 Test rejimi: real vaqt xabari yuborilmaydi
    try:
        from app.services import audit_trail, boss_ledger
        with mute_boss(quiet), audit_trail.quiet(), boss_ledger.tx_scope(tx_key(draft)):
            async with undo.operation(draft.id, draft.kind, user.id) as op:
            # 🔕 Boss xabarlari; 🧾 audit — pastda bitta yozuv; 🔁 amal ichidagi xabarlar takrorlanmaydi
                try:
                    detail = await execute(draft, t, user, warehouse, flows, shop, pending, settings, bot, repo,
                                           attendance=attendance, att_store=att_store, debts=debts)
                except BaseException:
                    if draft.kind == "debt_settle_all":
                        await undo.rollback(op)             # yo hamma do'kon yopiladi, yo hech biri
                    raise
            draft.undo = op if draft.kind in UNDO_KINDS else None
        if deferred:
            result = t["ai_done"].format(detail=detail) + f"\n{t['ai_deferred_done']}"
        else:
            result = t["ai_done"].format(detail=detail) + (f"\n{t['ai_quiet_done']}" if quiet else "")
        ok = True
        sent = 0
        if not quiet and draft.user_id is not None:
            sent = await _boss_notice(bot, repo, user, draft)    # 🔔 darhol, tasdiqlash bilan birga
            if sent:
                result += "\n" + t["ai_boss_notified"].format(count=sent)
        if testing:
            result += "\n" + t["test_mode_card"]
        try:                                       # 📒 kechki yagona hisobot uchun kunlik daftar
            await record_ledger(user, draft, settings,
                                boss_ledger.STATUS_PENDING if deferred else boss_ledger.STATUS_TEST if testing
                                else boss_ledger.STATUS_SENT if not quiet else "Bossga yuborilmasin")
        except Exception:
            logger.exception("Boss daftariga yozib bo'lmadi")
    except DraftFailed as e:
        result = e.text
    except undo.Duplicate:
        result = t["ai_draft_expired"]
    except Exception as exc:
        from app.services.supplier_debts import DebtSyncError
        if isinstance(exc, DebtSyncError):          # 🔴 Google Sheets yozilmadi — «✅» EMAS, aniq xabar
            logger.error("Qarz Sheets sinxroni: %s (%s)", exc, draft.kind)
            result = t["debt_sync_failed"]
        else:
            logger.exception("Qoralamani bajarib bo'lmadi: %s", draft.kind)
            result = t["ai_fail_generic"]
    finally:
        cache_bus.invalidate_all()                 # ombor, «Прочие расходы», Dashboard — darhol yangi raqamlar
    if ok and audit is not None:
        try:
            await audit.add(user.id, user.full_name, draft.kind, str(draft.payload.get("name")
                                                                     or draft.payload.get("iso") or ""),
                            draft.payload, source=draft.source)
        except Exception:
            logger.exception("Audit jurnaliga yozib bo'lmadi")
    return ok, result


async def _chain_linking(message: Message, t: Dict[str, str], draft: Draft, repo, warehouse, attendance,
                         settings) -> None:
    """🎙 «Alini usta qil» tasdiqlangach ham darhol «Qaysi ustaga / ishchiga biriktirmoqchisiz?» ochiladi."""
    if draft.kind not in ("user_approve", "user_set_role") or repo is None:
        return
    from app.handlers.linking import Source, open_picker
    try:
        await open_picker(message, t, await repo.get(int(draft.payload["uid"])),
                          Source(warehouse, attendance, settings), edit=False)
    except Exception:
        logger.exception("Bog'lash ro'yxatini ochib bo'lmadi")


def was_cash_kb(t: Dict[str, str], links: List[Dict[str, Any]]) -> Optional[InlineKeyboardMarkup]:
    """Yozilgandan keyin: [💵 Naqd edi (qarz emas)] — Приход qoladi, qarzdan olinadi."""
    if not links:
        return None
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
        text=t["pc_btn_was_cash"] if len(links) == 1 else t["pc_btn_was_cash_store"].format(store=x["store"])[:60],
        callback_data=AiCb(a="ch", d=str(x["id"])).pack())] for x in links[:6]])


async def send_was_cash(target: Message, t: Dict[str, str], user: User, debts, entry_id: int, store=None) -> bool:
    """💵 Tasdiqlash kartasi (`to_cash`). False — yozuv topilmadi / ruxsat yo'q."""
    e = await debts.entry(int(entry_id)) if debts is not None else None
    if e is None or e.kind != "purchase":
        return False
    from app.services.arrival_debt import cash_card
    payload, card = cash_card(t, e)
    d = (store or DRAFTS).add(user.id, "to_cash", payload, card, source="menu")
    if not allowed(user, d):
        (store or DRAFTS).take(d.id)
        return False
    await target.answer(card_text(t, d), reply_markup=draft_kb(t, d))
    return True


@router.callback_query(AiCb.filter(F.a == "ch"))
async def on_was_cash(callback: CallbackQuery, callback_data: AiCb, t: Dict[str, str], user: User, debts=None,
                      ai_agent=None) -> None:
    if not any(has_permission(user.role, x) for x in WR) or not callback_data.d.isdigit():
        await callback.answer(t["ai_draft_denied"], show_alert=True)
        return
    if not await send_was_cash(callback.message, t, user, debts, int(callback_data.d),
                               getattr(ai_agent, "drafts", None)):
        await callback.answer(t["tc_none"].replace("ℹ️ ", ""), show_alert=True)
        return
    await callback.answer()


async def _redraw(callback: CallbackQuery, t: Dict[str, str], draft: Draft) -> None:
    draft.msg = _msg_of(callback.message) or draft.msg
    try:
        await callback.message.edit_text(card_text(t, draft), reply_markup=draft_kb(t, draft))
    except Exception:
        logger.debug("Kartani qayta chizib bo'lmadi", exc_info=True)


def _msg_of(message: Any) -> Optional[Tuple[int, int]]:
    chat, mid = getattr(getattr(message, "chat", None), "id", None), getattr(message, "message_id", None)
    return (chat, mid) if isinstance(chat, int) and isinstance(mid, int) else None


@router.callback_query(RowCb.filter())
async def on_row(callback: CallbackQuery, callback_data: RowCb, t: Dict[str, str], user: User, warehouse=None,
                 ai_agent=None) -> None:
    """🗑 Tanlangan yozuv — endi oddiy «o'chirishni tasdiqlang» kartasi."""
    draft = (getattr(ai_agent, "drafts", None) or DRAFTS).get(callback_data.d)
    if draft is None or draft.kind != "del_choose" or not 0 <= callback_data.i < len(draft.payload["choices"]):
        await callback.answer(t["ai_draft_expired"], show_alert=True)
        return
    if draft.user_id != user.id:
        await callback.answer(t["ai_draft_foreign"], show_alert=True)
        return
    choice = draft.payload["choices"][callback_data.i]
    if choice["kind"] == "del_in" and warehouse is not None:     # o'chirish qoldiqni manfiy qilmasin
        product = await warehouse.product(choice["name"], force=True)
        if product is not None and product.stock - choice["qty"] < -1e-9:
            await callback.answer(t["ai_del_negative"].format(stock=format_qty(product.stock, " ", 2)),
                                  show_alert=True)
            return
    await callback.answer()
    keep = {k: draft.payload[k] for k in ("notify_boss", "deferred") if k in draft.payload}
    draft.kind, draft.card = choice["kind"], choice["card"]
    draft.payload = dict(keep, expect=choice["expect"], name=choice["name"])
    await _redraw(callback, t, draft)


@router.callback_query(AiStCb.filter())
async def on_store(callback: CallbackQuery, callback_data: AiStCb, t: Dict[str, str], user: User, ai_agent=None,
                   debts=None, state: Optional[FSMContext] = None) -> None:
    """🏪 Do'kon tanlandi: FAQAT do'kon almashadi — mahsulot, miqdor, narx, sana saqlanadi."""
    draft = (getattr(ai_agent, "drafts", None) or DRAFTS).get(callback_data.d)
    if draft is None or not PC.is_purchase(draft) or callback_data.i >= len(draft.store_opts):
        await callback.answer(t["ai_draft_expired"], show_alert=True)
        return
    if draft.user_id != user.id:
        await callback.answer(t["ai_draft_foreign"], show_alert=True)
        return
    await callback.answer()
    if state is not None and await state.get_state() == StoreSt.name.state:
        await state.clear()                              # boshqa tugma bosildi — nom endi kutilmaydi
    if callback_data.i == NEW_STORE and state is not None:
        await state.set_state(StoreSt.name)
        await state.set_data({"store": {"d": draft.id, "msg": _msg_of(callback.message)}})
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text=t["pc_btn_back"], callback_data=AiStCb(d=draft.id, i=STORE_BACK).pack()),
            InlineKeyboardButton(text=t["ai_btn_no"], callback_data=AiCb(a="no", d=draft.id).pack())]])
        await callback.message.edit_text(t["st_new_prompt"], reply_markup=kb)
        return
    if callback_data.i == STORE_BACK:
        pass                                             # karta avvalgi holatida qayta chiziladi
    elif callback_data.i < 0:
        draft.ask_store = PC.needs_store(draft)
    else:
        o = draft.store_opts[callback_data.i]
        await PC.set_store(draft, o["name"], debts, new_store=bool(o.get("new")))
    await _redraw(callback, t, draft)


@router.callback_query(AiCb.filter())
async def on_draft(callback: CallbackQuery, callback_data: AiCb, t: Dict[str, str], user: User,
                   warehouse=None, flows=None, shop=None, pending=None, settings: Optional[Settings] = None,
                   bot: Optional[Bot] = None, repo: Optional[UserRepository] = None, ai_agent=None,
                   audit=None, attendance=None, att_store=None, debts=None) -> None:
    store = getattr(ai_agent, "drafts", None) or DRAFTS
    draft = store.get(callback_data.d)
    if draft is None:
        await callback.answer(t["ai_draft_expired"], show_alert=True)
        try:
            await callback.message.edit_reply_markup(reply_markup=None)
        except Exception:
            pass
        return
    if draft.user_id != user.id:
        await callback.answer(t["ai_draft_foreign"], show_alert=True)
        return
    if callback_data.a in ("cs", "st") and PC.is_purchase(draft):      # 💵 naqd / 💳 qarz, 🏪 do'kon — karta joyida
        if callback_data.a == "cs":
            if not PC.can_be_cash(draft):
                await callback.answer(t["pc_cash_no_item"], show_alert=True)
                return
            await callback.answer(t["pc_set_cash" if PC.toggle_cash(draft) else "pc_set_credit"])
        else:
            await callback.answer()
            draft.store_opts = await PC.store_options(debts, warehouse, draft.payload.get("name", ""))
            draft.ask_store = True
        await _redraw(callback, t, draft)
        return
    if callback_data.a == "od" and draft.payload.get("new_item"):      # 💳 faqat qarz — karta joyida
        draft.payload.pop("new_item", None)
        await callback.answer()
        await _redraw(callback, t, draft)
        return
    if callback_data.a == "ok" and PC.needs_store(draft):
        await callback.answer(_no_tags(t["pc_ask_store"]), show_alert=True)
        return
    card = draft.card
    if callback_data.a == "nb":                    # 🔕 / 🔔 — faqat karta tugmasi almashadi
        draft.payload["notify_boss"] = draft.payload.get("notify_boss", True) is False
        on = draft.payload["notify_boss"] is not False
        await callback.answer(t["ai_nb_state_on"] if on else t["ai_nb_state_off"])
        try:
            await callback.message.edit_text(card_text(t, draft), reply_markup=draft_kb(t, draft))
        except Exception:
            pass
        return
    if callback_data.a == "td" and draft.payload.get("future_iso"):
        if not allowed(user, draft):
            await callback.answer(t["ai_draft_denied"], show_alert=True)
            return
        # 📅 aniq bosildi: qoralama allaqachon BUGUNGI sana bilan tuzilgan — ogohlantirish olib tashlanadi
        draft.payload.pop("future_iso", None)
        if PC.is_purchase(draft):
            card_text(t, draft)                      # payload dan qayta chiziladi
        else:
            draft.card = card.split("\n\n", 1)[-1]
        card = draft.card
    elif callback_data.a != "ok":
        store.take(draft.id)
        await callback.answer()
        await callback.message.edit_text(f"{card}\n\n{t['ai_cancelled']}")
        return
    if not allowed(user, draft):                   # 🎭 rol almashtirilgan bo'lsa ham — faol rol bo'yicha
        await callback.answer(t["ai_draft_denied"], show_alert=True)
        return
    if PC.needs_pay(draft) and not draft.payload.get("pay_done"):
        # eski «✅» (yoki 📅) tugmasi: hali yozilmaydi — avval tovar va to'lov turi
        draft.pay = {}
        await callback.answer(_no_tags(t["pick_need" if PC.pending(draft) else "pay_ask_status"]),
                              show_alert=callback_data.a == "ok")
        await _redraw(callback, t, draft)
        return
    if store.take(draft.id) is None:               # ikki marta bosish — ikkinchisi bajarilmaydi
        await callback.answer(t["ai_draft_expired"], show_alert=True)
        return
    await callback.answer("⏳")
    try:
        await callback.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass
    await _finish(callback.message, card, draft, t, user, warehouse=warehouse, flows=flows, shop=shop,
                  pending=pending, settings=settings, bot=bot, repo=repo, audit=audit, attendance=attendance,
                  att_store=att_store, debts=debts)


async def _finish(target: Message, card: str, draft: Draft, t: Dict[str, str], user: User, warehouse=None,
                  flows=None, shop=None, pending=None, settings: Optional[Settings] = None,
                  bot: Optional[Bot] = None, repo: Optional[UserRepository] = None, audit=None, attendance=None,
                  att_store=None, debts=None) -> None:
    """Allaqachon `take` qilingan qoralamani yozadi va kartani natija bilan yangilaydi."""
    ok, result = await run_confirmed(draft, t, user, warehouse=warehouse, flows=flows, shop=shop, pending=pending,
                                    settings=settings, bot=bot, repo=repo, audit=audit, attendance=attendance,
                                    att_store=att_store, debts=debts)
    if ok:
        await _chain_linking(target, t, draft, repo, warehouse, attendance, settings)
    after = was_cash_kb(t, draft.links) if any(has_permission(user.role, x) for x in WR) else None
    after = undo.with_undo(t, draft.undo, after)               # ↩️ 30 soniya
    if after is None:
        await target.edit_text(f"{card}\n\n{result}")
    else:
        await target.edit_text(f"{card}\n\n{result}", reply_markup=after)


# ======================= 💳 Qarzga / ✅ To'langan bosqichlari =======================
def _db(debts) -> Any:
    return getattr(debts, "_db", None)


def _apply(draft: Draft, kind: str, name: str, method: str) -> None:
    if kind == "credit":
        PC.apply_credit(draft, name)
    else:
        PC.apply_paid(draft, method, name)


async def _commit_pay(target: Message, t: Dict[str, str], user: User, drafts, draft: Draft,
                      chosen: Tuple[str, str, str], deps: Dict[str, Any]) -> None:
    """Oxirgi tanlov — yozish: karta `take` qilinadi (ikki marta yozilmaydi)."""
    if drafts.take(draft.id) is None:
        return
    _apply(draft, *chosen)
    card = card_text(t, draft)
    try:
        await target.edit_reply_markup(reply_markup=None)
    except Exception:
        logger.debug("Karta tugmalarini olib bo'lmadi", exc_info=True)
    await _finish(target, card, draft, t, user, **deps)


async def _credit_needs_store(t: Dict[str, str], draft: Draft, debts, warehouse) -> bool:
    """«Qarzga», lekin kartada do'kon o'rnida «Naqd» — avval do'kon tanlanadi."""
    if not is_no_store(PC.store_of(draft.payload)):
        return False
    draft.store_opts = await PC.store_options(debts, warehouse, draft.payload.get("name", ""))
    draft.ask_store = True
    return True


@router.callback_query(AiPayCb.filter(F.b == 0))
async def on_pay(callback: CallbackQuery, callback_data: AiPayCb, t: Dict[str, str], user: User,
                 state: Optional[FSMContext] = None, warehouse=None, flows=None, shop=None, pending=None,
                 settings: Optional[Settings] = None, bot: Optional[Bot] = None,
                 repo: Optional[UserRepository] = None, ai_agent=None, audit=None, attendance=None, att_store=None,
                 debts=None) -> None:
    """Bitta karta: tovarni tasdiqlash (📦 / ➕), 💳 Qarzga | ✅ To'langan va nomlar."""
    drafts = getattr(ai_agent, "drafts", None) or DRAFTS
    draft = drafts.get(callback_data.d)
    if draft is None or not PC.is_purchase(draft):
        await callback.answer(t["ai_draft_expired"], show_alert=True)
        try:
            await callback.message.edit_reply_markup(reply_markup=None)
        except Exception:
            pass
        return
    if draft.user_id != user.id:
        await callback.answer(t["ai_draft_foreign"], show_alert=True)
        return
    if not allowed(user, draft):
        await callback.answer(t["ai_draft_denied"], show_alert=True)
        return
    a, i = callback_data.a, callback_data.i
    if a in ("pick", "newp", "skip"):
        await _pick_product(callback, t, draft, a, i, warehouse)
        return
    if PC.pending(draft) is not None or PC.needs_store(draft) or draft.payload.get("future_iso"):
        await callback.answer(_no_tags(t["pick_need" if PC.pending(draft) else "pc_ask_store"]), show_alert=True)
        await _redraw(callback, t, draft)
        return
    if a == "credit" and await _credit_needs_store(t, draft, debts, warehouse):
        await callback.answer()
        await _redraw(callback, t, draft)
        return
    draft.created = time.monotonic()                        # tanlov davom etmoqda — muddati uzayadi
    if a == "new":
        kind = draft.pay.get("step")
        if state is None or kind not in ("debtor", "payer"):
            await callback.answer()
            return
        await state.set_state(PaySt.name)
        await state.set_data({"pay": {"d": draft.id, "b": 0, "kind": kind, "method": draft.pay.get("method", "")},
                              "msg": _msg_of(callback.message)})
        await callback.answer()
        await callback.message.answer(t["pay_type_debtor" if kind == "debtor" else "pay_type_payer"])
        return
    chosen = await PAY.next_step(draft.pay, a, i, _db(debts), PC.has_goods(draft))
    await callback.answer("⏳" if chosen else None)
    if chosen is None:
        await _redraw(callback, t, draft)
        return
    await _commit_pay(callback.message, t, user, drafts, draft, chosen, dict(
        warehouse=warehouse, flows=flows, shop=shop, pending=pending, settings=settings, bot=bot, repo=repo,
        audit=audit, attendance=attendance, att_store=att_store, debts=debts))


async def _pick_product(callback: CallbackQuery, t: Dict[str, str], draft: Draft, a: str, i: int,
                        warehouse) -> None:
    """📦 yaqin moslik / ➕ yangi mahsulot / faqat qarz — kartadagi birinchi noaniq qatorga."""
    found = PC.pending(draft)
    if found is None or (a == "pick" and not 0 <= i < len(found[1].get("cands") or [])):
        await callback.answer(t["ai_draft_expired"], show_alert=True)
        return
    idx, row = found
    p = draft.payload
    product = new = None
    if a == "pick":
        product = await warehouse.product(row["cands"][i], force=True)
        if product is None:
            await callback.answer(_no_tags(t["wh_not_in_catalog"]), show_alert=True)
            return
    elif a == "newp":
        from app.services.ai_agent import _new_name, _new_unit
        new = {"name": _new_name(row["q"]) or row["q"], "unit": _new_unit(row.get("unit"))}
    elif draft.kind != "debt_purchase":
        await callback.answer()
        return
    await callback.answer()
    PC.choose(t, draft, idx, product=product, new=new, skip=a == "skip")
    if draft.kind == "inflow" and p.get("last_price"):      # oxirgi narx tanlangan mahsulotniki bo'lsin
        last = await warehouse.last_price(p["name"]) if new is None else None
        p["price"] = last
        if not last:
            p.pop("last_price", None)
    draft.created = time.monotonic()
    await _redraw(callback, t, draft)


@router.message(StoreSt.name, F.text)
async def store_name_text(message: Message, t: Dict[str, str], user: User, state: FSMContext, warehouse=None,
                          ai_agent=None, debts=None, bot: Optional[Bot] = None) -> None:
    """➕ Yangi do'kon nomi yozildi: doimiy saqlanadi va boshlangan kirim shu do'kon bilan davom etadi."""
    from app.locales.texts import menu_texts
    info = (await state.get_data()).get("store") or {}
    batch_id = info.get("b")
    draft = None if batch_id else (getattr(ai_agent, "drafts", None) or DRAFTS).get(str(info.get("d")))
    stale = not batch_id and (draft is None or draft.user_id != user.id)
    if message.text.startswith("/") or message.text in menu_texts() or debts is None or stale:
        await state.clear()
        raise SkipHandler
    name, existed = await debts.create_store(message.text)
    if not name:
        await message.answer(t["st_new_bad"])
        return
    await state.clear()
    if info.get("msg"):                                  # eski karta tugmalari olinadi — bitta faol karta
        await _drop_kb(bot or message.bot, tuple(info["msg"]))
    if existed:
        await message.answer(t["st_new_exists"].format(store=escape(name)))
    if batch_id:
        from app.handlers import move_batch
        await move_batch.typed_store(message, t, user, batch_id, name, warehouse=warehouse, debts=debts)
        return
    await PC.set_store(draft, name, debts)
    sent = await message.answer(card_text(t, draft), reply_markup=draft_kb(t, draft))
    draft.msg = _msg_of(sent)


@router.message(PaySt.name, F.text)
async def pay_name_text(message: Message, t: Dict[str, str], user: User, state: FSMContext, warehouse=None,
                        flows=None, shop=None, pending=None, settings: Optional[Settings] = None,
                        bot: Optional[Bot] = None, repo: Optional[UserRepository] = None, ai_agent=None, audit=None,
                        attendance=None, att_store=None, debts=None) -> None:
    """➕ Yangi nom yozildi: SQLite ga saqlanadi (keyingi safar tugma bo'ladi) va yozuv bajariladi."""
    from app.locales.texts import menu_texts
    if message.text.startswith("/") or message.text in menu_texts():
        await state.clear()
        raise SkipHandler
    data = await state.get_data()
    info = data.get("pay") or {}
    if not PA.clean_name(message.text):
        await message.answer(t["pay_bad_name"])
        return
    await state.clear()
    name = await PA.add(_db(debts), PA.DEBTOR if info.get("kind") == "debtor" else PA.PAYER, message.text)
    chosen = ("credit" if info.get("kind") == "debtor" else "paid", name, info.get("method", ""))
    deps = dict(warehouse=warehouse, flows=flows, shop=shop, pending=pending, settings=settings, bot=bot, repo=repo,
                audit=audit, attendance=attendance, att_store=att_store, debts=debts)
    if info.get("b") == 2:                                   # 📦 bitta kartadagi paket
        from app.handlers import move_batch
        await move_batch.typed_name(message, t, user, info, name, warehouse=warehouse, flows=flows,
                                    settings=settings, bot=bot, repo=repo, audit=audit, debts=debts)
        return
    if info.get("b"):
        await _run_batch(message, str(info.get("d")), True, t, user, ai_agent=ai_agent, chosen=chosen, **deps)
        return
    drafts = getattr(ai_agent, "drafts", None) or DRAFTS
    draft = drafts.get(str(info.get("d")))
    if draft is None or draft.user_id != user.id or not allowed(user, draft):
        await message.answer(t["ai_draft_expired"])
        return
    old = data.get("msg")
    if old:
        await _drop_kb(bot or getattr(message, "bot", None), tuple(old))
    target = await message.answer(card_text(t, draft))
    await _commit_pay(target, t, user, drafts, draft, chosen, deps)


# ======================= 📦 bir xabardagi bir nechta karta: ✅ Hammasini tasdiqlash =======================
BATCH_TTL = 30 * 60
BATCHES: Dict[str, Dict[str, Any]] = {}
_BATCH_LOCKS: Dict[int, asyncio.Lock] = {}


def _batch_cleanup() -> None:
    now = time.monotonic()
    for k in [k for k, b in BATCHES.items() if now - b["ts"] > BATCH_TTL]:
        BATCHES.pop(k, None)


def batch_kb(t: Dict[str, str], batch_id: str, n: int, pay: bool = False, goods: bool = True,
             state: Optional[Dict[str, Any]] = None) -> InlineKeyboardMarkup:
    """pay — paketda kirim / xarid bor: «✅ Hammasini tasdiqlash» o'rniga [💳 Hammasi qarzga][✅ Hammasi to'langan]."""
    no = InlineKeyboardButton(text=t["ai_batch_no"], callback_data=AiBatchCb(a="no", b=batch_id).pack())
    if not pay:
        return InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=t["ai_batch_ok"].format(n=n),
                                  callback_data=AiBatchCb(a="ok", b=batch_id).pack())], [no]])
    cb = _cb(batch_id, 1)
    step = (state or {}).get("step", "")
    if not step:
        row = [InlineKeyboardButton(text=t["pay_batch_credit"], callback_data=cb("credit"))]
        if goods:
            row.append(InlineKeyboardButton(text=t["pay_batch_paid"], callback_data=cb("paid")))
        return InlineKeyboardMarkup(inline_keyboard=[row, [no]])
    rows = PAY.step_rows(t, step, cb, (state or {}).get("actors") or ())
    return InlineKeyboardMarkup(inline_keyboard=rows + [[PAY.back_button(t, cb), no]])


async def send_drafts(message: Message, t: Dict[str, str], drafts: List[Draft]) -> Optional[str]:
    """Har bir qoralama — alohida karta (o'z ✅ / ❌ tugmalari bilan). 2 va undan ko'p bo'lsa — ostida bitta
    «✅ Hammasini tasdiqlash (N ta)» / «❌ Hammasini bekor qilish». Batch id qaytadi (bo'lmasa None)."""
    cards: List[Tuple[str, int, int]] = []
    for d in drafts:
        old, d.msg = d.msg, None
        sent = await message.answer(card_text(t, d), reply_markup=draft_kb(t, d))
        d.msg = _msg_of(sent)
        if old:                                     # 🏪 / 💵 joyida o'zgargan karta: eskisining tugmalari olinadi
            await _drop_kb(getattr(message, "bot", None), old)
        chat = getattr(getattr(sent, "chat", None), "id", None)
        cards.append((d.id, chat, getattr(sent, "message_id", None)))
    if len(drafts) < 2:
        return None
    _batch_cleanup()
    batch_id = secrets.token_hex(4)
    paying = [d for d in drafts if PC.needs_pay(d)]
    goods = any(PC.has_goods(d) for d in paying)
    BATCHES[batch_id] = {"uid": drafts[0].user_id, "cards": cards, "ts": time.monotonic(), "pay": {},
                         "paying": bool(paying), "goods": goods, "n": len(drafts)}
    await message.answer(t["ai_batch_title"].format(n=len(drafts)),
                         reply_markup=batch_kb(t, batch_id, len(drafts), bool(paying), goods))
    return batch_id


async def _drop_kb(bot: Optional[Bot], msg: Tuple[int, int]) -> None:
    if bot is None:
        return
    try:
        await bot.edit_message_reply_markup(chat_id=msg[0], message_id=msg[1], reply_markup=None)
    except Exception:
        logger.debug("Eski karta tugmalarini olib bo'lmadi", exc_info=True)


def _problem(draft: Draft, reason: str) -> str:
    """Bajarilmagan karta: qisqa nomi (kartaning birinchi 2 qatori) va aniq sababi."""
    lines = [ln.strip() for ln in re.sub(r"<[^>]+>", "", draft.card or "").splitlines() if ln.strip()]
    name = " · ".join(lines[:2])[:90] or draft.kind
    why = re.sub(r"<[^>]+>", "", reason or "").strip().lstrip("⚠️⛔ ").strip()
    why = re.sub(r"^(Bajarilmadi|Бажарилмади|Не выполнено):\s*", "", why)
    return f"• {name} — {why}"


async def _edit_card(bot: Optional[Bot], chat_id, message_id, text: str, kb: Any = None) -> None:
    if bot is None or chat_id is None or message_id is None:
        return
    try:
        await bot.edit_message_text(text, chat_id=chat_id, message_id=message_id,
                                    **({"reply_markup": kb} if kb is not None else {}))
    except Exception:
        logger.debug("Kartani yangilab bo'lmadi", exc_info=True)


def _own_batch(batch_id: str, user: User) -> Tuple[Optional[Dict[str, Any]], str]:
    batch = BATCHES.get(batch_id)
    if batch is None:
        return None, "ai_draft_expired"
    return (batch, "") if batch["uid"] == user.id else (None, "ai_draft_foreign")


@router.callback_query(AiBatchCb.filter())
async def on_batch(callback: CallbackQuery, callback_data: AiBatchCb, t: Dict[str, str], user: User,
                   warehouse=None, flows=None, shop=None, pending=None, settings: Optional[Settings] = None,
                   bot: Optional[Bot] = None, repo: Optional[UserRepository] = None, ai_agent=None,
                   audit=None, attendance=None, att_store=None, debts=None) -> None:
    """Ketma-ket bajarish: har bir karta uchun KIND_PERMISSION tekshiruvi, `take` (ikki marta yozilmaydi) va
    foydalanuvchi bo'yicha qulf (ikki marta bosish parallel ishlamaydi). Yozuvlar Sheets / SQLite qulflari ostida."""
    batch, why = _own_batch(callback_data.b, user)
    if batch is None:
        await callback.answer(t[why], show_alert=True)
        if why == "ai_draft_expired":
            try:
                await callback.message.edit_reply_markup(reply_markup=None)
            except Exception:
                pass
        return
    if _BATCH_LOCKS.setdefault(user.id, asyncio.Lock()).locked():
        await callback.answer("⏳")
        return
    await callback.answer("⏳")
    try:
        await callback.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass
    await _run_batch(callback.message, callback_data.b, callback_data.a == "ok", t, user, ai_agent=ai_agent,
                     warehouse=warehouse, flows=flows, shop=shop, pending=pending, settings=settings,
                     bot=bot or getattr(callback, "bot", None), repo=repo, audit=audit, attendance=attendance,
                     att_store=att_store, debts=debts)


@router.callback_query(AiPayCb.filter(F.b == 1))
async def on_batch_pay(callback: CallbackQuery, callback_data: AiPayCb, t: Dict[str, str], user: User,
                       state: Optional[FSMContext] = None, warehouse=None, flows=None, shop=None, pending=None,
                       settings: Optional[Settings] = None, bot: Optional[Bot] = None,
                       repo: Optional[UserRepository] = None, ai_agent=None, audit=None, attendance=None,
                       att_store=None, debts=None) -> None:
    """📦 Paket: bitta tanlov hamma kirim / xarid kartalariga."""
    batch, why = _own_batch(callback_data.d, user)
    if batch is None:
        await callback.answer(t[why], show_alert=True)
        return
    step = batch["pay"].get("step")
    batch["ts"] = time.monotonic()
    if callback_data.a == "new":
        if state is None or step not in ("debtor", "payer"):
            await callback.answer()
            return
        await state.set_state(PaySt.name)
        await state.set_data({"pay": {"d": callback_data.d, "b": 1, "kind": step,
                                      "method": batch["pay"].get("method", "")}})
        await callback.answer()
        await callback.message.answer(t["pay_type_debtor" if step == "debtor" else "pay_type_payer"])
        return
    chosen = await PAY.next_step(batch["pay"], callback_data.a, callback_data.i, _db(debts),
                                 batch.get("goods", True))
    await callback.answer("⏳" if chosen else None)
    try:
        if chosen is None:
            ask = batch["pay"].get("step", "")
            title = t["ai_batch_title"].format(n=batch["n"])
            await callback.message.edit_text(
                title + (f"\n\n{t[PAY.ASK[ask]]}" if ask else ""),
                reply_markup=batch_kb(t, callback_data.d, batch["n"], True, batch.get("goods", True), batch["pay"]))
            return
        await callback.message.edit_reply_markup(reply_markup=None)
    except Exception:
        logger.debug("Paket tugmalarini yangilab bo'lmadi", exc_info=True)
    await _run_batch(callback.message, callback_data.d, True, t, user, ai_agent=ai_agent, chosen=chosen,
                     warehouse=warehouse, flows=flows, shop=shop, pending=pending, settings=settings,
                     bot=bot or getattr(callback, "bot", None), repo=repo, audit=audit, attendance=attendance,
                     att_store=att_store, debts=debts)


async def _run_batch(target: Message, batch_id: str, approve: bool, t: Dict[str, str], user: User,
                     chosen: Optional[Tuple[str, str, str]] = None, warehouse=None, flows=None, shop=None,
                     pending=None, settings: Optional[Settings] = None, bot: Optional[Bot] = None,
                     repo: Optional[UserRepository] = None, ai_agent=None, audit=None, attendance=None,
                     att_store=None, debts=None) -> None:
    bot = bot or getattr(target, "bot", None)
    lock = _BATCH_LOCKS.setdefault(user.id, asyncio.Lock())
    async with lock:
        batch = BATCHES.pop(batch_id, None)
        if batch is None or batch["uid"] != user.id:
            await target.answer(t["ai_draft_expired"])
            return
        store = getattr(ai_agent, "drafts", None) or DRAFTS
        done = 0
        problems: List[str] = []                    # faqat bajarilmaganlar: «karta — sabab»
        for draft_id, chat_id, message_id in batch["cards"]:
            draft = store.get(draft_id)
            if draft is None or draft.user_id != user.id:
                continue                           # allaqachon alohida tasdiqlangan / bekor qilingan — aytilmaydi
            if not approve:
                store.take(draft_id)
                await _edit_card(bot, chat_id, message_id, f"{draft.card}\n\n{t['ai_cancelled']}")
                done += 1
                continue
            if draft.kind == "del_choose":                 # 🗑 avval qaysi yozuv ekani o'z kartasida tanlanadi
                problems.append(_problem(draft, t["ai_del_pick_first"]))
                continue
            if draft.payload.get("future_iso") or PC.needs_store(draft):     # 🏪 do'koni tanlanmagan / 📅 kelajak sana — faqat o'z kartasidagi tugma bilan
                why = t["ai_batch_need_store" if PC.needs_store(draft) else "ai_batch_future"]
                problems.append(_problem(draft, why))
                continue
            if not allowed(user, draft):
                problems.append(_problem(draft, t["ai_draft_denied"]))
                await _edit_card(bot, chat_id, message_id, f"{draft.card}\n\n{t['ai_draft_denied']}")
                continue
            if PC.needs_pay(draft):
                if PC.pending(draft) is not None:
                    problems.append(_problem(draft, t["pick_need"]))
                    continue
                if chosen is None or (chosen[0] == "paid" and not PC.has_goods(draft)) \
                        or (chosen[0] == "credit" and is_no_store(PC.store_of(draft.payload))):
                    problems.append(_problem(draft, t["pay_batch_need"]))
                    continue
            if store.take(draft_id) is None:
                continue
            if PC.needs_pay(draft):
                _apply(draft, *chosen)
                card_text(t, draft)                        # karta: to'lov qatori bilan
            ok, result = await run_confirmed(draft, t, user, warehouse=warehouse, flows=flows, shop=shop,
                                             pending=pending, settings=settings, bot=bot, repo=repo, audit=audit,
                                             attendance=attendance, att_store=att_store, debts=debts)
            done += ok
            if not ok:
                problems.append(_problem(draft, result))
            await _edit_card(bot, chat_id, message_id, f"{draft.card}\n\n{result}", undo.with_undo(t, draft.undo))
            if ok:
                await _chain_linking(target, t, draft, repo, warehouse, attendance, settings)
    if not approve:
        text = t["ai_batch_cancelled"].format(n=done)
    elif problems:
        text = "\n".join([t["ai_batch_partial"], *problems] + ([t["ai_batch_rest_ok"]] if done else []))
    else:
        text = t["ai_batch_done"]
    try:
        await target.edit_text(text)
    except Exception:
        await target.answer(text)


# ======================= 👆 1 bosishli tanlov (oluvchi usta va h.k.) =======================
PICK_TTL = 15 * 60
PICKS: Dict[str, Dict[str, Any]] = {}


def store_pick_kb(t: Dict[str, str], key: str, pk: Dict[str, Any]) -> InlineKeyboardMarkup:
    """🔍 «Balki «Мобах»?» — [✅ Ha, Мобах] | [➕ Yangi do'kon sifatida qo'shish] (+ ❌ Bekor)."""
    rows = [[InlineKeyboardButton(text=t["store_near_yes"].format(canonical=pk["canon"])[:60],
                                  callback_data=AiPickCb(k=key, i=0).pack())]]
    if pk.get("new_args"):
        rows.append([InlineKeyboardButton(text=t["store_near_new"], callback_data=AiPickCb(k=key, i=1).pack())])
    rows.append([InlineKeyboardButton(text=t["ai_btn_no"], callback_data=AiPickCb(k=key, i=-1).pack())])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def pick_kb(t: Dict[str, str], key: str, options: List[str], cols: int = 2, icon: str = "👷") -> InlineKeyboardMarkup:
    rows, row = [], []
    for i, opt in enumerate(options):
        row.append(InlineKeyboardButton(text=f"{icon} {opt}"[:40 if cols > 1 else 64],
                                        callback_data=AiPickCb(k=key, i=i).pack()))
        if len(row) == cols:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([InlineKeyboardButton(text=t["ai_btn_no"], callback_data=AiPickCb(k=key, i=-1).pack())])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def send_picks(message: Message, t: Dict[str, str], user_id: int, picks: List[Dict[str, Any]]) -> None:
    now = time.monotonic()
    for k in [k for k, v in PICKS.items() if now - v["ts"] > PICK_TTL]:
        PICKS.pop(k, None)
    for pk in picks[:3]:
        key = secrets.token_hex(4)
        PICKS[key] = dict(pk, uid=user_id, ts=now)
        if pk.get("kind") == "store":
            await message.answer(t["store_near_q"].format(raw=escape(pk["raw"]), canonical=escape(pk["canon"])),
                                 reply_markup=store_pick_kb(t, key, pk))
            continue
        if pk.get("text"):                               # 👷 ishchilar / 📦 mahsulotlar
            await message.answer(pk["text"], reply_markup=pick_kb(t, key, pk.get("labels") or pk["options"], cols=1,
                                                                       icon=pk.get("icon") or "👷"))
            continue
        product = pk["args"].get("product", "")
        await message.answer(t["ai_pick_recipient"].format(product=escape(str(product)),
                                                           qty=_n(pk["args"].get("quantity", ""))),
                             reply_markup=pick_kb(t, key, pk["options"]))


@router.callback_query(AiPickCb.filter())
async def on_pick(callback: CallbackQuery, callback_data: AiPickCb, t: Dict[str, str], user: User,
                  ai_agent=None) -> None:
    pk = PICKS.get(callback_data.k)
    if pk is None or ai_agent is None:
        await callback.answer(t["ai_draft_expired"], show_alert=True)
        return
    if pk["uid"] != user.id:
        await callback.answer(t["ai_draft_foreign"], show_alert=True)
        return
    PICKS.pop(callback_data.k, None)
    await callback.answer()
    if pk.get("kind") == "store" and callback_data.i == 1 and not pk.get("new_args"):
        callback_data = AiPickCb(k=callback_data.k, i=-1)
    if callback_data.i < 0 or callback_data.i >= len(pk["options"]):
        try:
            await callback.message.edit_text(t["ai_cancelled"])
        except Exception:
            pass
        return
    choice = pk["options"][callback_data.i]
    try:
        await callback.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass
    from app.services.ai_agent import Ctx
    ctx = Ctx(user.id, user.role, t.get("lang_code", "uz"), user.full_name,
              master_name=getattr(user, "master_name", None) or "")
    args = dict(pk["args"], **{pk["param"]: choice})
    if pk.get("kind") == "store" and callback_data.i == 1:
        args.update(pk.get("new_args") or {})          # ➕ yangi do'kon: o'xshash nomga bog'lanmaydi
    if choice == "__new__":                            # ➕ yangi tovar: aytilgan nom bilan
        args = dict(pk["args"], new_product="yes")
    res = await ai_agent.run_tool(pk["tool"], args, ctx)
    if ctx.card:                                       # 📦 «... haqida ma'lumot» — tanlangan tovar kartasi
        from app.handlers.product_info import send_card
        await send_card(callback.message, t, user, ctx.card, ai_agent._wh)
    elif ctx.drafts:
        await send_drafts(callback.message, t, ctx.drafts)
    elif ctx.picks:
        await send_picks(callback.message, t, user.id, ctx.picks)
    elif pk["tool"] == "search_products" and isinstance(res, dict) and res.get("matches"):
        await callback.message.answer("\n".join(
            f"📦 <b>{escape(str(m.get('display_name') or m.get('name')))}</b>: {_n(m.get('stock', 0))} "
            f"{escape(localize_unit(str(m.get('unit', '')), t.get('lang_code', 'uz')))}" for m in res["matches"]))
    else:
        msg = res.get("message") if isinstance(res, dict) else None
        await callback.message.answer(escape(str(msg)) if msg else t["ai_fail_generic"])


# ======================= 🏪 / 💵 ochiq kartaga tabiiy javob («yo'q, bu do'kon emas, Mobaks», «naqdga olingan») ====
def _original_case(text: str, low: str) -> str:
    """«mobaks» -> foydalanuvchi yozgan ko'rinishi («Mobaks»)."""
    src = str(text or "").translate(str.maketrans({"‘": "'", "’": "'", "`": "'", "ʻ": "'", "ʼ": "'"}))
    i = src.lower().find(low)
    out = src[i:i + len(low)] if i >= 0 else low
    return out if out != out.lower() else out.title().replace("'S", "'s")


async def _is_product(text: str, warehouse) -> bool:
    """«Petlya» — do'kon so'ralganda ham mahsulot nomi yangi do'kon bo'lib qolmaydi."""
    from app.services.i18n_names import exact_any
    try:
        return bool(exact_any(text.strip(), [p.name for p in await warehouse.catalog()]))
    except Exception:
        return False


async def purchase_reply(message: Message, t: Dict[str, str], user: User, ai_agent=None, debts=None,
                         warehouse=None) -> bool:
    """Erkin matn ochiq kirim / xarid kartasiga tegishlimi? True — bajarildi (AI chaqirilmaydi)."""
    from app.services.ai_agent import parse_short
    text = message.text or ""
    drafts = getattr(ai_agent, "drafts", None) or DRAFTS
    draft = drafts.latest(user.id, PC.KINDS)
    if debts is None or not any(has_permission(user.role, x) for x in WR):
        return False
    if draft is None:                               # 💵 karta yo'q: «bu naqd edi» — oldin yozilgan kirim haqida
        if ai_agent is None or not PC.is_cash_reply(text) or not PC.wants_cash(text):
            return False
        from app.services.ai_agent import Ctx
        ctx = Ctx(user.id, user.role, t.get("lang_code", "uz"), user.full_name)
        res = await ai_agent.run_tool("draft_mark_cash", {}, ctx)
        if ctx.drafts:
            await send_drafts(message, t, ctx.drafts)
        elif ctx.picks:
            await send_picks(message, t, user.id, ctx.picks)
        else:
            await message.answer(escape(str((res or {}).get("message") or t["tc_none"])))
        return True
    if PC.is_cash_reply(text):
        cash = PC.wants_cash(text)
        if cash and not PC.can_be_cash(draft) and draft.kind == "debt_purchase":
            await message.answer(t["pc_cash_no_item"])
            return True
        PC.toggle_cash(draft, cash)
        await send_drafts(message, t, [draft])
        return True
    asking = draft.ask_store or PC.needs_store(draft)
    hit = PC.parse_switch(text)
    if hit is not None:
        raw, allow_new = _original_case(text, hit[0]), hit[1] or asking
    elif asking and parse_short(text) is None:
        if await _is_product(text, warehouse):
            return False
        raw, allow_new = PC.as_store_name(text), True
    else:
        return False
    if not raw or not await PC.apply_store_text(draft, raw, debts, warehouse, allow_new):
        return False
    await send_drafts(message, t, [draft])
    return True
