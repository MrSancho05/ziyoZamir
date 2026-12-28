"""📦 Bitta xabardagi 2+ mahsulot: bitta karta (joyida), bitta «✅ Hammasini saqlash», bitta chek va bitta ↩️.

Hamma qator bitta `operation_id` ostida yoziladi: kirim — bitta `arrival_debt.save`, chiqim — bitta `save_outflow`.
Yarmida xato bo'lsa yozilgani qaytariladi («yo hammasi, yo hech narsa»). Model va ko'rinish — `services/move_batch.py`."""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import date, datetime
from typing import Any, Dict, List, Optional, Tuple

from aiogram import Bot, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from app.config import Settings
from app.core.permissions import Permission, Role, has_permission
from app.handlers.ai_confirm import (WR, PaySt, StoreSt, _ensure_product, _low_alert, _msg_of, _no_tags, _sync_days,
                                     after_inflow, allowed, arrival_report, record_ledger, tx_key, was_cash_kb)
from app.keyboards import pay as PAY
from app.keyboards.callbacks import MvCb
from app.locales.texts import get_texts
from app.models import User
from app.services import cache_bus, move_batch as MB, payment_actors as PA, purchase_card as PC, undo
from app.services.drafts import Draft
from app.services.i18n_names import localize_product_name, localize_unit, pn, pu
from app.services.notify import mute_boss, test_muted
from app.services.textfix import esc
from app.services.warehouse import DEBT_TAG, RECIPIENT, InflowItem, OutflowItem, is_no_store
from app.storage.users import UserRepository
from app.utils.formatting import format_qty

logger = logging.getLogger(__name__)
router = Router(name="move_batch")
_LOCKS: Dict[str, asyncio.Lock] = {}


async def _products(warehouse, force: bool = False) -> Dict[str, Any]:
    return {p.name: p for p in await warehouse.catalog(force=force)}


def _cands(line: MB.Line) -> List[str]:
    if line.draft is not None:
        found = PC.pending(line.draft)
        return list(found[1].get("cands") or []) if found else []
    return line.cands


def keyboard(t: Dict[str, str], batch: MB.Batch, products: Dict[str, Any]) -> InlineKeyboardMarkup:
    lang = t.get("lang_code", "uz")

    def btn(text: str, a: str, i: int = 0) -> InlineKeyboardButton:
        return InlineKeyboardButton(text=text[:60], callback_data=MvCb(b=batch.id, a=a, i=i).pack())

    def grid(buttons: List[InlineKeyboardButton]) -> List[List[InlineKeyboardButton]]:
        return [buttons[i:i + 2] for i in range(0, len(buttons), 2)]
    cancel = btn(t["ai_btn_no"], "no")
    step = MB.state(batch, products)
    rows: List[List[InlineKeyboardButton]] = []
    if step == "item":
        line = next(ln for ln in batch.lines if ln.pending)
        for i, name in enumerate(_cands(line)):
            p = products.get(name)
            label = f"📦 {localize_product_name(name, lang)}"
            if p is not None:
                label += f" ({format_qty(p.stock, ' ', 2)} {localize_unit(p.unit, lang)})"
            rows.append([btn(label, "pick", i)])
        if line.flow == "in" and (line.allow_new or line.draft is not None):
            rows.append([btn(t["pick_new"], "newp")])
        rows.append([btn(t["mv_skip"], "drop"), cancel])
        return InlineKeyboardMarkup(inline_keyboard=rows)
    if step == "who":
        rows = grid([btn(f"👷 {name}", "who", i) for i, name in enumerate(batch.who_opts)])
        if batch.who_new:
            rows.append([btn(t["mv_new_who"].format(name=batch.who_new), "newwho")])
    elif step == "store":
        rows = grid([btn(("➕ " if o.get("new") else "") + str(o["name"]), "store", i)
                     for i, o in enumerate(batch.store_opts)])
        rows.append([btn(t["wh_btn_new_supplier"], "storenew")])
    elif step == "pay":
        def cb(action: str, i: int = 0) -> str:
            return MvCb(b=batch.id, a=f"p{action}", i=i).pack()
        ask = batch.pay.get("step", "")
        rows = PAY.step_rows(t, ask, cb, batch.pay.get("actors") or ())
        if ask:
            return InlineKeyboardMarkup(inline_keyboard=rows + [[PAY.back_button(t, cb), cancel]])
    elif step == "ready":
        ready = len(MB.ready_lines(batch, products))
        future = any(ln.future or (ln.draft is not None and ln.draft.payload.get("future_iso")) for ln in batch.lines)
        label = t["mv_save_today"] if future else t["mv_save"] if ready == len(batch.lines) else \
            t["mv_save_n"].format(n=ready)
        return InlineKeyboardMarkup(inline_keyboard=[[btn(label, "ok"), cancel]])
    return InlineKeyboardMarkup(inline_keyboard=rows + [[cancel]])


def _view(t: Dict[str, str], batch: MB.Batch, products: Dict[str, Any]) -> Tuple[str, InlineKeyboardMarkup]:
    batch.shown = [id(ln) for ln in MB.ready_lines(batch, products)]
    return MB.render(t, batch, products), keyboard(t, batch, products)


async def send_batch(message: Message, t: Dict[str, str], batch: MB.Batch, warehouse) -> None:
    text, kb = _view(t, batch, await _products(warehouse))
    await message.answer(text, reply_markup=kb)


async def _redraw(target: Message, t: Dict[str, str], batch: MB.Batch, warehouse, note: str = "") -> None:
    text, kb = _view(t, batch, await _products(warehouse))
    try:
        await target.edit_text(text + (f"\n\n{note}" if note else ""), reply_markup=kb)
    except Exception:
        logger.debug("Paket kartasini yangilab bo'lmadi", exc_info=True)


def _ctx(t: Dict[str, str], user: User):
    from app.services.ai_agent import Ctx
    return Ctx(user.id, user.role, t.get("lang_code", "uz"), user.full_name,
               master_name=getattr(user, "master_name", None) or "")


async def _choose(t: Dict[str, str], user: User, batch: MB.Batch, a: str, i: int, warehouse, ai_agent) -> bool:
    """❓ qatorga tanlov: 📦 mahsulot / ➕ yangi / ⏭ tashlab ketish. False — tugma eskirgan."""
    line = next((ln for ln in batch.lines if ln.pending), None)
    if line is None:
        return False
    if a == "drop":
        line.error = "dropped"
        return True
    cands = _cands(line)
    if a == "pick" and not 0 <= i < len(cands):
        return False
    if line.flow == "out":
        if a != "pick":
            return False
        product = await warehouse.product(cands[i], force=True)
        if product is None:
            return False
        line.name, line.unit, line.cands = product.name, product.unit, []
        return True
    if line.draft is None:                                  # tool «qaysi biri?» degan qator — qayta yuritiladi
        line.args = dict(line.args, **({"product": cands[i]} if a == "pick" else {"new_product": "yes"}))
        await MB.inflow_line(ai_agent, _ctx(t, user), line)
        return True
    idx, row = PC.pending(line.draft)                       # yaqin moslik: kartadagi qator tanlanadi
    product = new = None
    if a == "pick":
        product = await warehouse.product(cands[i], force=True)
        if product is None:
            return False
    else:
        from app.services.ai_agent import _new_name, _new_unit
        new = {"name": _new_name(row["q"]) or row["q"], "unit": _new_unit(row.get("unit"))}
    PC.choose(t, line.draft, idx, product=product, new=new)
    p = line.draft.payload
    if p.get("last_price"):                                 # oxirgi narx tanlangan mahsulotniki
        last = await warehouse.last_price(p["name"]) if new is None else None
        p["price"] = last
        if not last:
            p.pop("last_price", None)
    return True


@router.callback_query(MvCb.filter())
async def on_move(callback: CallbackQuery, callback_data: MvCb, t: Dict[str, str], user: User,
                  state: Optional[FSMContext] = None, warehouse=None, flows=None, settings: Optional[Settings] = None,
                  bot: Optional[Bot] = None, repo: Optional[UserRepository] = None, ai_agent=None, audit=None,
                  debts=None) -> None:
    batch = MB.get(callback_data.b)
    if batch is None:
        await callback.answer(t["ai_draft_expired"], show_alert=True)
        try:
            await callback.message.edit_reply_markup(reply_markup=None)
        except Exception:
            pass
        return
    if batch.user_id != user.id:
        await callback.answer(t["ai_draft_foreign"], show_alert=True)
        return
    lock = _LOCKS.setdefault(batch.id, asyncio.Lock())
    if lock.locked():
        await callback.answer("⏳")
        return
    deps = dict(warehouse=warehouse, flows=flows, settings=settings, bot=bot, repo=repo, audit=audit, debts=debts)
    a, i = callback_data.a, callback_data.i
    async with lock:
        for key in [k for k in _LOCKS if k != batch.id and k not in MB.BATCHES and not _LOCKS[k].locked()]:
            _LOCKS.pop(key, None)
        if a == "no":
            MB.BATCHES.pop(batch.id, None)
            await callback.answer()
            text = MB.render(t, batch, await _products(warehouse), question=False)
            await callback.message.edit_text(f"{text}\n\n{t['ai_cancelled']}")
            return
        products = await _products(warehouse)
        step = MB.state(batch, products)
        if a == "ok":
            if step != "ready":
                await callback.answer()
                await _redraw(callback.message, t, batch, warehouse)
                return
            await callback.answer("⏳")
            await save(callback.message, t, user, batch, **deps)
            return
        if a in ("pick", "newp", "drop"):
            if not await _choose(t, user, batch, a, i, warehouse, ai_agent):
                await callback.answer(t["ai_draft_expired"], show_alert=True)
                return
            await MB.load_stores(batch, debts, warehouse)
        elif a == "who" and step == "who" and 0 <= i < len(batch.who_opts):
            batch.who = batch.who_opts[i]
        elif a == "newwho" and step == "who" and batch.who_new:
            batch.who = batch.who_new
        elif a == "storenew" and step == "store" and state is not None:
            await state.set_state(StoreSt.name)
            await state.set_data({"store": {"b": batch.id, "msg": _msg_of(callback.message)}})
            await callback.answer()
            kb = InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text=t["pc_btn_back"], callback_data=MvCb(b=batch.id, a="storeback").pack()),
                InlineKeyboardButton(text=t["ai_btn_no"], callback_data=MvCb(b=batch.id, a="no").pack())]])
            await callback.message.edit_text(t["st_new_prompt"], reply_markup=kb)
            return
        elif a == "store" and step == "store" and 0 <= i < len(batch.store_opts):
            option = batch.store_opts[i]
            for draft in batch.store_needed():
                await PC.set_store(draft, option["name"], debts, new_store=bool(option.get("new")))
            batch.store_opts = []
        elif a.startswith("p") and step == "pay":
            action = a[1:]
            if action == "new":
                kind = batch.pay.get("step")
                if state is None or kind not in ("debtor", "payer"):
                    await callback.answer()
                    return
                await state.set_state(PaySt.name)
                await state.set_data({"pay": {"d": batch.id, "b": 2, "kind": kind,
                                              "method": batch.pay.get("method", "")},
                                      "msg": _msg_of(callback.message)})
                await callback.answer()
                await callback.message.answer(t["pay_type_debtor" if kind == "debtor" else "pay_type_payer"])
                return
            no_store = [d for d in batch.pay_drafts() if is_no_store(PC.store_of(d.payload))]
            if action == "credit" and no_store:             # «Naqd» do'koniga qarz yozilmaydi — avval do'kon
                for draft in no_store:
                    draft.ask_store = True
                await MB.load_stores(batch, debts, warehouse)
            else:
                chosen = await PAY.next_step(batch.pay, action, i, getattr(debts, "_db", None), True)
                if chosen is not None:
                    await callback.answer("⏳")
                    _apply(batch, chosen)
                    await save(callback.message, t, user, batch, **deps)
                    return
        else:
            await callback.answer()
            await _redraw(callback.message, t, batch, warehouse)
            return
        batch.created = time.monotonic()
        await callback.answer()
        await _redraw(callback.message, t, batch, warehouse)


def _apply(batch: MB.Batch, chosen: Tuple[str, str, str]) -> None:
    kind, name, method = chosen
    for draft in batch.pay_drafts():
        if kind == "credit":
            PC.apply_credit(draft, name)
        else:
            PC.apply_paid(draft, method, name)


async def typed_store(message: Message, t: Dict[str, str], user: User, batch_id: str, name: str, warehouse=None,
                      debts=None) -> None:
    """➕ Yangi do'kon yozildi: paketdagi do'konsiz qatorlarga qo'yiladi, karta davom etadi."""
    batch = MB.get(batch_id)
    if batch is None or batch.user_id != user.id:
        await message.answer(t["ai_draft_expired"])
        return
    for draft in batch.store_needed():
        await PC.set_store(draft, name, debts)
    batch.store_opts = []
    await send_batch(message, t, batch, warehouse)


async def typed_name(message: Message, t: Dict[str, str], user: User, info: Dict[str, Any], name: str,
                     **deps: Any) -> None:
    """➕ Yangi «qarz kimga» / «pulni kim berdi» nomi yozildi — paket shu nom bilan saqlanadi."""
    batch = MB.get(str(info.get("d")))
    if batch is None or batch.user_id != user.id:
        await message.answer(t["ai_draft_expired"])
        return
    _apply(batch, ("credit" if info.get("kind") == "debtor" else "paid", name, info.get("method", "")))
    text = MB.render(t, batch, await _products(deps["warehouse"]), question=False)
    target = await message.answer(text)
    await save(target, t, user, batch, **deps)


def _drafts(t: Dict[str, str], user: User, batch: MB.Batch, products: Dict[str, Any]) -> List[Draft]:
    out: List[Draft] = []
    figures = dict(zip(map(id, batch.lines), MB.figures(batch, products)))
    for n, line in enumerate(MB.ready_lines(batch, products)):
        if line.flow == "out":
            before, after = figures[id(line)]
            who = batch.recipient(line)
            card = t["ai_d_outflow"].format(
                name=pn(t, line.name), qty=format_qty(line.qty, " ", 2), unit=pu(t, line.unit),
                stock=format_qty(before, " ", 2), after=format_qty(after, " ", 2), who=esc(who),
                purpose=f" · 🛠 {esc(line.purpose)}" if line.purpose else "",
                date=date.fromisoformat(line.iso).strftime("%d.%m.%Y"))
            draft = Draft(f"{batch.id}.{n}", user.id, "outflow",
                          {"name": line.name, "unit": line.unit, "qty": line.qty, "recipient": who,
                           "purpose": line.purpose, "iso": line.iso, "stock": before}, card)
        else:
            draft = line.draft
            draft.id = f"{batch.id}.{n}"
            draft.payload.pop("future_iso", None)           # «bugungi sana bilan» aniq bosildi
            draft.card = PC.render(t, draft)
        if batch.quiet:
            draft.payload["notify_boss"] = False
        out.append(draft)
    return out


async def _write(batch_id: str, drafts: List[Draft], user: User, warehouse, flows, settings: Settings, bot, repo,
                 debts) -> List[Tuple[date, Any]]:
    """Jadvalga yozish: kirim guruhlari (bir xil sana va to'lov) — `arrival_debt.save`, chiqim — `save_outflow`."""
    from app.services import arrival_debt as AD
    today = datetime.now(settings.timezone).date()

    def day_of(p: Dict[str, Any]) -> date:
        return date.fromisoformat(p["iso"][:10]) if p.get("iso") else today
    arrivals: List[Tuple[date, Any]] = []
    groups: Dict[Tuple, List[Draft]] = {}
    for d in (d for d in drafts if d.kind == "inflow"):
        p = d.payload
        if p.get("new_product"):
            await _ensure_product(warehouse, p["name"], p["unit"], user)
        key = (day_of(p), bool(p.get("cash")), p.get("pay_done") == "credit", p.get("method") or "",
               p.get("payer") or "", p.get("party") or "")
        groups.setdefault(key, []).append(d)
    for n, ((day, cash, credit, method, payer, party), group) in enumerate(groups.items()):
        items = [InflowItem(name=d.payload["name"], unit=d.payload["unit"], qty=d.payload["qty"],
                            price=d.payload.get("price"), supplier=d.payload.get("supplier") or "",
                            boxes=d.payload.get("boxes") or 0.0, pack=d.payload.get("pack") or 1.0) for d in group]
        res = await AD.save(debts, warehouse, items, day, user.full_name, f"batch:{batch_id}:{n}", cash=cash,
                            force_credit=credit, method=method, payer=payer, party=party)
        stores = {x.entry_id: x.store for x in res.debts}
        for d, item in zip(group, res.items):
            d.links = [{"id": e, "store": s} for e, s in stores.items() if str(item.supplier).endswith(f"{DEBT_TAG}{e}")]
        await after_inflow(warehouse, flows, settings, res.items, res.rows, day, bot, repo, user)
        arrivals.append((day, res))
    days: Dict[date, List[OutflowItem]] = {}
    for d in (d for d in drafts if d.kind == "outflow"):
        p = d.payload
        days.setdefault(day_of(p), []).append(OutflowItem(
            name=p["name"], unit=p["unit"], qty=p["qty"], purpose=p.get("purpose", ""), recipient=p["recipient"],
            stock_before=p.get("stock")))
    for day, items in days.items():
        await warehouse.save_outflow(items, day)
        await _sync_days([day], flows, settings)
        for who in dict.fromkeys(i.recipient for i in items):
            await warehouse.remember_name(RECIPIENT, who)
    return arrivals


async def save(target: Message, t: Dict[str, str], user: User, batch: MB.Batch, warehouse=None, flows=None,
               settings: Optional[Settings] = None, bot: Optional[Bot] = None,
               repo: Optional[UserRepository] = None, audit=None, debts=None) -> None:
    from app.services import audit_trail, boss_ledger
    bot = bot or getattr(target, "bot", None)
    products = await _products(warehouse, force=True)       # ❌ yozishdan oldin YANGI qoldiq
    ready = MB.ready_lines(batch, products)
    if not ready or [id(ln) for ln in ready] != batch.shown:
        await _redraw(target, t, batch, warehouse)          # qoldiq o'zgargan — yangi holat ko'rsatiladi
        return
    receipt = MB.render(t, batch, products, question=False)
    drafts = _drafts(t, user, batch, products)
    if not all(allowed(user, d) for d in drafts):
        await _redraw(target, t, batch, warehouse, t["ai_draft_denied"])
        return
    MB.BATCHES.pop(batch.id, None)                          # ikki marta yozilmaydi
    quiet = any(d.payload.get("notify_boss", True) is False for d in drafts)
    testing = test_muted() and not quiet                    # 🔕 Test rejimi: real vaqt xabari yuborilmaydi
    try:
        with mute_boss(quiet), audit_trail.quiet(), boss_ledger.tx_scope(f"ai:{batch.id}"):
            async with undo.operation(batch.id, "batch", user.id) as op:
                try:
                    arrivals = await _write(batch.id, drafts, user, warehouse, flows, settings, bot, repo, debts)
                except Exception:
                    await undo.rollback(op)                 # yo hammasi, yo hech narsa
                    raise
    except undo.Duplicate:
        return
    except Exception:
        logger.exception("Paketni yozib bo'lmadi")
        MB.BATCHES[batch.id] = batch                        # qayta urinish mumkin
        await _redraw(target, t, batch, warehouse, t["mv_failed"])
        return
    finally:
        cache_bus.invalidate_all()
    lines = [t["mv_done"].format(n=len(drafts)), "", receipt]
    paid = [d.payload for d in drafts if d.payload.get("pay_done")]
    extra = [PAY.paid_line(t, p.get("method") or "naqd", p.get("payer") or "") if p["pay_done"] == "paid"
             else PAY.credit_line(t, p["party"]) for p in paid if p["pay_done"] == "paid" or p.get("party")]
    with mute_boss(quiet), boss_ledger.tx_scope(f"ai:{batch.id}"):
        for day, res in arrivals:
            extra += await arrival_report(t, user, bot, repo, day, res)
    lines += [""] + list(dict.fromkeys(extra)) if extra else []
    if not quiet:
        sent = await _boss_notice(bot, repo, user, batch.id, drafts)
        if sent:
            lines.append(t["ai_boss_notified"].format(count=sent))
    status = boss_ledger.STATUS_TEST if testing else boss_ledger.STATUS_SENT if not quiet else "Bossga yuborilmasin"
    if testing:
        lines.append(t["test_mode_card"])
    for d in drafts:
        try:
            await record_ledger(user, d, settings, status)
        except Exception:
            logger.exception("Boss daftariga yozib bo'lmadi")
    links = [x for d in drafts for x in d.links]
    kb = was_cash_kb(t, links) if links and any(has_permission(user.role, x) for x in WR) else None
    await target.edit_text("\n".join(lines), reply_markup=undo.with_undo(t, op, kb))
    out = [d.payload["name"] for d in drafts if d.kind == "outflow"]
    if out:                                                  # ⚠️ Tanqis PDF — paket uchun bir marta
        await _low_alert(out, warehouse, bot, repo, user)
    if audit is not None:
        try:
            await audit.add(user.id, user.full_name, "batch", str(len(drafts)),
                            {"lines": [dict(d.payload, kind=d.kind) for d in drafts]}, source="ai")
        except Exception:
            logger.exception("Audit jurnaliga yozib bo'lmadi")


async def _boss_notice(bot, repo, user: User, batch_id: str, drafts: List[Draft]) -> int:
    """🔔 Bossga BITTA xabar (qarzga ketgan qatorlar alohida «Qarzga xarid» xabarida)."""
    from app.services import notices
    from app.services.boss_reports import send_to_bosses
    todo = [d for d in drafts if not d.links]
    if bot is None or repo is None or user.role == Role.BOSS or not todo:
        return 0

    def build(bt: Dict[str, str], lang: str) -> str:
        return "\n\n".join(x for x in (notices.build(bt, lang, d.kind, d.payload, user.full_name, d.card)
                                       for d in todo) if x)
    if not build(get_texts("uz"), "uz"):
        return 0
    try:
        return await send_to_bosses(bot, repo, build, dedup_key=f"ai:{batch_id}:notice", via="ai")
    except Exception:
        logger.exception("Bossga paket xabarini yuborib bo'lmadi")
        return 0
