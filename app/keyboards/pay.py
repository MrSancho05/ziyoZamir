"""💳 Kirim to'lovi bosqichlari — AI kartasi, «✅ Hammasi» paketi va ➕ Kirim savati uchun bitta ko'rinish.

Bosqich: '' (Qarzga | To'langan) -> debtor (qarz kimga) yoki method (karta | naqd) -> payer (pulni kim berdi)."""
from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from aiogram.types import InlineKeyboardButton

from app.services import payment_actors as PA

METHODS = ("karta", "naqd")
ASK = {"debtor": "pay_ask_debtor", "method": "pay_ask_method", "payer": "pay_ask_payer"}
PREVIOUS = {"debtor": "", "method": "", "payer": "method"}

Callback = Callable[[str, int], str]        # (amal, tartib raqami) -> callback_data


def step_rows(t: Dict[str, str], step: str, cb: Callback, actors: Sequence[str] = (),
              paid: bool = True) -> List[List[InlineKeyboardButton]]:
    """Shu bosqich tugmalari (❌ va boshqa qatorlarni chaqiruvchi qo'shadi). paid=False — tovarsiz sof qarz."""
    def b(key: str, a: str, i: int = 0) -> InlineKeyboardButton:
        return InlineKeyboardButton(text=t[key], callback_data=cb(a, i))
    if step == "method":
        return [[b("pay_btn_karta", "method", 0), b("pay_btn_naqd", "method", 1)]]
    if step in ("debtor", "payer"):
        buttons = [InlineKeyboardButton(text=name[:40], callback_data=cb(step, i)) for i, name in enumerate(actors)]
        rows = [buttons[i:i + 2] for i in range(0, len(buttons), 2)]
        return rows + [[b("pay_btn_new_debtor" if step == "debtor" else "pay_btn_new_payer", "new")]]
    return [[b("pay_btn_credit", "credit")] + ([b("pay_btn_paid", "paid")] if paid else [])]


async def next_step(state: Dict[str, Any], a: str, i: int, db: Any,
                    goods: bool = True) -> Optional[Tuple[str, str, str]]:
    """Tugma bosildi. `state` = {"step", "method", "actors"} (joyida o'zgaradi).
    Tanlov tugagan bo'lsa ("credit" | "paid", nom, usul) qaytadi; aks holda None."""
    step = state.get("step", "")
    if a == "credit" and step == "":
        state.update(step="debtor", actors=await PA.names(db, PA.DEBTOR))
    elif a == "paid" and step == "" and goods:
        state.update(step="method")
    elif a == "method" and step == "method" and 0 <= i < len(METHODS):
        state.update(step="payer", method=METHODS[i], actors=await PA.names(db, PA.PAYER))
    elif a == "back":
        state.update(step=PREVIOUS.get(step, ""))
    elif a in ("debtor", "payer") and step == a and 0 <= i < len(state.get("actors") or ()):
        return "credit" if a == "debtor" else "paid", state["actors"][i], state.get("method", "")
    return None


def back_button(t: Dict[str, str], cb: Callback) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=t["pc_btn_back"], callback_data=cb("back", 0))


def paid_line(t: Dict[str, str], method: str, payer: str) -> str:
    from app.services.textfix import esc
    return t["pay_line_paid"].format(method=t["pay_btn_karta" if method == "karta" else "pay_btn_naqd"], name=esc(payer))


def credit_line(t: Dict[str, str], party: str) -> str:
    from app.services.textfix import esc
    return t["pay_line_credit"].format(name=esc(party))
