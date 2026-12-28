"""📦 Bitta xabardagi 2+ mahsulot (kirim / chiqim) — BITTA karta, joyida yangilanadi.

AI agent bir javobda ikki va undan ko'p `draft_outflow` / `draft_inflow` chaqirsa, alohida kartalar va alohida
«Qaysi birini?» savollari o'rniga shu paket yig'iladi: aniq qatorlar ✅, noaniqlari ❓ (tugmalari shu xabarning
o'zida), usta aytilmagan bo'lsa — usta tugmalari, oxirida bitta «✅ Hammasini saqlash». Tugmalar va yozish —
`app/handlers/move_batch.py`."""
from __future__ import annotations

import logging
import secrets
import time
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Dict, List, Optional, Sequence, Tuple

from app.core.permissions import Role
from app.locales.texts import get_texts
from app.services import purchase_card as PC
from app.services.drafts import Draft
from app.services.i18n_names import pn, pu
from app.services.textfix import esc
from app.services.warehouse import RECIPIENT
from app.utils.formatting import format_qty

logger = logging.getLogger(__name__)

MOVES = {"draft_outflow": "out", "draft_inflow": "in"}
TTL = 30 * 60


@dataclass
class Line:
    flow: str                              # "out" | "in"
    said: str                              # aytilgan nom
    args: Dict[str, Any]
    qty: float = 0.0
    name: str = ""                         # chiqim: katalog mahsuloti
    unit: str = ""
    iso: str = ""
    purpose: str = ""
    who: str = ""                          # chiqim: shu qatorning o'z ustasi (aytilganlar har xil bo'lsa)
    future: bool = False
    draft: Optional[Draft] = None          # kirim: draft_inflow qoralamasi (narx, do'kon, to'lov)
    cands: List[str] = field(default_factory=list)
    allow_new: bool = False
    error: str = ""                        # "not_found" | "no_qty" | "dropped" | tayyor matn

    @property
    def pending(self) -> bool:
        """Tovar hali tanlanmagan («❓»)."""
        if self.error:
            return False
        if self.flow == "out":
            return not self.name
        return self.draft is None or PC.pending(self.draft) is not None


@dataclass
class Batch:
    id: str
    user_id: int
    lines: List[Line]
    who: str = ""                          # chiqim: umumiy usta
    who_opts: List[str] = field(default_factory=list)
    who_new: str = ""                      # Справочник da yo'q aytilgan ism («➕ ... (yangi usta)»)
    pay: Dict[str, Any] = field(default_factory=dict)
    paid: bool = False                     # to'lov turi tanlangan
    store_opts: List[Dict[str, Any]] = field(default_factory=list)
    quiet: bool = False                    # 🔕 Bossga yuborilmasin
    shown: List[int] = field(default_factory=list)      # oxirgi ko'rsatilgan «saqlanadigan» qatorlar
    created: float = field(default_factory=time.monotonic)

    def recipient(self, line: Line) -> str:
        return line.who or self.who

    def missing_who(self) -> bool:
        return any(ln.flow == "out" and not ln.error and not self.recipient(ln) for ln in self.lines)

    def store_needed(self) -> List[Draft]:
        return [ln.draft for ln in self.lines if ln.flow == "in" and ln.draft is not None and not ln.error
                and (ln.draft.ask_store or PC.needs_store(ln.draft))]

    def pay_drafts(self) -> List[Draft]:
        return [ln.draft for ln in self.lines if ln.flow == "in" and ln.draft is not None and not ln.error
                and PC.needs_pay(ln.draft) and not ln.draft.payload.get("pay_done")]


BATCHES: Dict[str, Batch] = {}


def get(batch_id: str) -> Optional[Batch]:
    now = time.monotonic()
    for k in [k for k, b in BATCHES.items() if now - b.created > TTL]:
        BATCHES.pop(k, None)
    return BATCHES.get(batch_id)


# ======================= yig'ish =======================
async def build(agent: Any, ctx: Any, calls: Sequence[Tuple[str, Dict[str, Any]]]) -> Optional[Batch]:
    from app.services.ai_agent import _clean, _falsy
    batch = Batch(secrets.token_hex(4), ctx.user_id, [])
    for name, raw in calls:
        if _falsy(raw.get("notify_boss")):
            batch.quiet = True
        args = {k: v for k, v in raw.items() if k in agent._tools[name].params and k != "notify_boss"}
        if ctx.said_cash and name == "draft_inflow":
            args["payment"] = "cash"
        if ctx.said_day:
            args["date"] = ctx.said_day
        said = _clean(args.get("product"), 80)
        line = Line(MOVES[name], said, args)
        if line.flow == "out":
            await _outflow_line(agent, ctx, line)
        elif not await inflow_line(agent, ctx, line):
            continue                                    # qarzga xarid kartasi bu tovarni allaqachon yozadi
        batch.lines.append(line)
    if not batch.lines:
        return None
    await _resolve_recipient(agent, ctx, batch)
    if batch.store_needed():
        await load_stores(batch, getattr(agent, "_debts", None), agent._wh)
    BATCHES[batch.id] = batch
    return batch


async def _outflow_line(agent: Any, ctx: Any, line: Line) -> None:
    from app.services.ai_agent import BadDate, _clean, _num
    line.purpose = _clean(line.args.get("purpose"), 100)
    qty = _num(line.args.get("quantity"))
    if not qty or qty <= 0:
        line.error = "no_qty"
        return
    line.qty = qty
    today = agent.today()
    try:
        day = agent._parse_day(line.args.get("date"), today)
    except BadDate as e:
        line.error = get_texts(ctx.lang)["date_bad"].format(raw=_clean(e, 40))
        return
    line.future = day > today
    line.iso = min(day, today).isoformat()
    product, cands = await agent._resolve(line.said) if line.said else (None, [])
    if product is not None:
        line.name, line.unit = product.name, product.unit
    elif cands:
        line.cands = list(cands)
    else:
        line.error = "not_found"


async def inflow_line(agent: Any, ctx: Any, line: Line) -> bool:
    """Kirim qatori — mavjud `draft_inflow` vositasi orqali (narx, karobka, sana, yangi tovar qoidalari bir xil).
    False — qator kerak emas (shu xabardagi «qarzga xarid» kartasi uni allaqachon «Приход» ga yozadi)."""
    from app.services.ai_agent import NEW_PRODUCT, Ctx, _num
    sub = Ctx(ctx.user_id, ctx.role, ctx.lang, ctx.name, master_name=ctx.master_name, said_cash=ctx.said_cash,
              said_day=ctx.said_day)
    purchases = [d for d in ctx.drafts if d.kind == "debt_purchase"]
    sub.drafts.extend(purchases)
    res = await agent.run_tool("draft_inflow", dict(line.args), sub)
    del sub.drafts[:len(purchases)]
    if isinstance(res, dict) and res.get("status") == "already_included":
        return False
    line.qty = _num(line.args.get("quantity")) or 0.0
    line.cands, line.allow_new, line.error = [], False, ""
    if sub.drafts:
        draft = sub.drafts[0]
        agent.drafts.take(draft.id)                 # paket ichida yashaydi: alohida tasdiqlanmaydi
        line.draft = draft
    elif sub.picks:
        options = sub.picks[0]["options"]
        line.cands = [o for o in options if o != NEW_PRODUCT]
        line.allow_new = NEW_PRODUCT in options
    else:
        error = res.get("error") if isinstance(res, dict) else ""
        message = res.get("message") if isinstance(res, dict) else ""
        line.error = "no_qty" if str(error).startswith("quantity") else esc(str(message)) if message else "not_found"
    return True


async def _resolve_recipient(agent: Any, ctx: Any, batch: Batch) -> None:
    """«Dilmurod akaga» -> «Дилмурод уста». Bir usta aytilsa — hamma chiqim qatoriga; har xil bo'lsa — o'ziga."""
    from app.services.ai_agent import _clean, _yes
    out = [ln for ln in batch.lines if ln.flow == "out"]
    if not out:
        return
    if ctx.role == Role.MASTER:                       # 🧰 Usta faqat o'zi uchun oladi
        batch.who = ctx.master_name
        if not batch.who:
            for ln in out:
                ln.error = get_texts(ctx.lang)["m_not_linked"]
        return
    resolved: Dict[str, str] = {}
    unknown: List[Tuple[str, List[str], bool]] = []
    for ln in out:
        said = _clean(ln.args.get("recipient"), 60)
        if not said or said in resolved or any(said == u[0] for u in unknown):
            continue
        canon, similar = await agent._wh.resolve_name(RECIPIENT, said)
        if canon:
            resolved[said] = canon
        else:
            unknown.append((said, list(similar), _yes(ln.args.get("new_recipient"))))
    names = list(dict.fromkeys(resolved.values()))
    if len(names) == 1 and not unknown:
        batch.who = names[0]
        return
    for ln in out:
        said = _clean(ln.args.get("recipient"), 60)
        ln.who = resolved.get(said, "")
        if not ln.who and any(said == u[0] and u[2] and not u[1] for u in unknown):
            ln.who = said                              # yangi usta — foydalanuvchi o'zi aytgan
    if unknown and not unknown[0][1]:
        batch.who_new = unknown[0][0]
    similar = [n for _s, sim, _new in unknown for n in sim]
    batch.who_opts = list(dict.fromkeys(similar or await agent._wh.top_names(RECIPIENT, 8)))[:8]


async def load_stores(batch: Batch, debts: Any, warehouse: Any) -> None:
    drafts = batch.store_needed()
    if drafts and not batch.store_opts:
        batch.store_opts = drafts[0].store_opts or await PC.store_options(
            debts, warehouse, drafts[0].payload.get("name", ""))


# ======================= qoldiq va ko'rinish =======================
def figures(batch: Batch, products: Dict[str, Any]) -> List[Optional[Tuple[float, float]]]:
    """Har qator uchun (oldin, keyin) — bitta tovar ikki marta aytilsa ketma-ket hisoblanadi. None — noaniq."""
    running: Dict[str, float] = {}
    out: List[Optional[Tuple[float, float]]] = []
    for ln in batch.lines:
        if ln.error or ln.pending:
            out.append(None)
            continue
        name = ln.name if ln.flow == "out" else ln.draft.payload["name"]
        product = products.get(name)
        before = running.get(name, float(product.stock) if product is not None else 0.0)
        qty = ln.qty if ln.flow == "out" else float(ln.draft.payload["qty"])
        after = before - qty if ln.flow == "out" else before + qty
        out.append((before, after))
        if ln.flow == "in" or after >= -1e-9:           # yetmagan qator qoldiqni kamaytirmaydi
            running[name] = after
    return out


def short(line: Line, figure: Optional[Tuple[float, float]]) -> bool:
    return line.flow == "out" and figure is not None and figure[1] < -1e-9


def ready_lines(batch: Batch, products: Dict[str, Any]) -> List[Line]:
    """Saqlanadigan qatorlar: aniq, xatosiz, qoldig'i yetarli."""
    return [ln for ln, f in zip(batch.lines, figures(batch, products))
            if f is not None and not short(ln, f)]


def state(batch: Batch, products: Dict[str, Any]) -> str:
    """item -> who -> store -> pay -> ready (yoki empty)."""
    if any(ln.pending for ln in batch.lines):
        return "item"
    if batch.missing_who():
        return "who"
    if not ready_lines(batch, products):
        return "empty"
    if batch.store_needed():
        return "store"
    return "pay" if batch.pay_drafts() else "ready"


def _day(iso: str) -> str:
    return date.fromisoformat(iso[:10]).strftime("%d.%m.%Y") if iso else ""


def header(t: Dict[str, str], batch: Batch) -> str:
    flows = {ln.flow for ln in batch.lines}
    title = t["mv_t_mix" if len(flows) > 1 else f"mv_t_{flows.pop()}"]
    whos = list(dict.fromkeys(batch.recipient(ln) for ln in batch.lines if ln.flow == "out" and batch.recipient(ln)))
    stores = list(dict.fromkeys(PC.store_of(ln.draft.payload) for ln in batch.lines
                                if ln.draft is not None and PC.store_of(ln.draft.payload)))
    title += f" — {esc(whos[0])}" if len(whos) == 1 else ""
    title += f" — 🏪 {esc(stores[0])}" if len(stores) == 1 and not whos else ""
    days = list(dict.fromkeys(d for d in (ln.iso or (ln.draft.payload.get("iso") if ln.draft else "")
                                          for ln in batch.lines) if d))
    return f"<b>{title}</b>" + (f" · {_day(days[0])}" if len(days) == 1 else "")


def _qty(value: float) -> str:
    return format_qty(value, " ", 2)


def line_text(t: Dict[str, str], batch: Batch, n: int, line: Line, figure: Optional[Tuple[float, float]],
              products: Dict[str, Any]) -> str:
    qty = f"{_qty(line.qty)}" if line.qty else ""
    if line.error:
        why = t.get(f"mv_{line.error}", line.error)
        return f"{n}. ⛔ «{esc(line.said)}»" + (f" — {qty}" if qty else "") + f": {why}"
    if line.pending:
        unit = "" if line.flow == "out" else (line.args.get("unit") or "")
        return f"{n}. ❓ «{esc(line.said)}» — {qty} {esc(str(unit))}".rstrip() + f" {t['mv_pick_hint']}"
    p = line.draft.payload if line.flow == "in" else {}
    name = line.name if line.flow == "out" else p["name"]
    product = products.get(name)
    unit = pu(t, line.unit if line.flow == "out" else p["unit"])
    before, after = figure
    amount = line.qty if line.flow == "out" else float(p["qty"])
    if short(line, figure):
        return (f"{n}. ⛔ {pn(t, name)} — {_qty(amount)} {unit}: "
                + t["mv_short"].format(stock=_qty(max(before, 0)), unit=unit))
    sign = "+" if line.flow == "in" else ""
    text = f"{n}. ✅ {pn(t, name)} — {sign}{_qty(amount)} {unit} ({_qty(before)} → {_qty(after)})"
    if line.flow == "out" and batch.recipient(line) \
            and len({batch.recipient(x) for x in batch.lines if x.flow == "out"}) > 1:
        text += f" · 👷 {esc(batch.recipient(line))}"              # har xil ustalar — har qatorda o'z ismi
    if line.flow == "in" and p.get("price"):
        text += f" · {format_qty(float(p['price']) * amount, ' ', 0)} so'm"
    if line.flow == "in" and (p.get("new_product") or product is None):
        text += f" · {t['mv_new']}"
    return text


def render(t: Dict[str, str], batch: Batch, products: Dict[str, Any], question: bool = True) -> str:
    figs = figures(batch, products)
    body = [line_text(t, batch, n, ln, f, products) for n, (ln, f) in enumerate(zip(batch.lines, figs), 1)]
    text = header(t, batch) + "\n\n" + "\n".join(body)
    if any(ln.future for ln in batch.lines) or any(ln.draft is not None and ln.draft.payload.get("future_iso")
                                                  for ln in batch.lines):
        text += "\n\n" + t["mv_future"]
    if not question:
        return text
    step = state(batch, products)
    if step == "item":
        n, line = next((n, ln) for n, ln in enumerate(batch.lines, 1) if ln.pending)
        text += "\n\n" + t["mv_ask_item"].format(n=n, query=esc(line.said))
    elif step == "who":
        text += "\n\n" + t["mv_ask_who"]
    elif step == "store":
        text += "\n\n" + t["pc_ask_store"]
    elif step == "pay":
        from app.keyboards import pay
        ask = batch.pay.get("step", "")
        text += "\n\n" + t[pay.ASK[ask] if ask else "pay_ask_status"]
    return text
