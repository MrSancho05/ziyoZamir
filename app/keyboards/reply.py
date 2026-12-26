from __future__ import annotations

from typing import Dict, List, Optional, Tuple

from aiogram.types import KeyboardButton, ReplyKeyboardMarkup
from aiogram.utils.keyboard import ReplyKeyboardBuilder

from app.core.permissions import Role

# ---------------- 🧸 pastki klaviatura: har bir rolga qat'iy, o'zgarmas 2–4 ta tugma ----------------
# Bo'limlar bosilganda pastki klaviatura ALMASHMAYDI — bitta inline xabar (hub) ochiladi (`keyboards/hubs.py`).
# 📊 Dashboard bu yerda yo'q (faqat Boss / Admin chat «Menu» tugmasi).
_OFFICE = ("btn_h_wh", "btn_h_fin", "btn_h_wk", "btn_manage")
_MAIN: Dict[Role, Tuple[str, ...]] = {
    Role.ADMIN: _OFFICE,
    Role.BOSS: _OFFICE,
    Role.STOREKEEPER: ("btn_inflow", "btn_outflow", "btn_h_stock", "btn_h_help"),
    Role.MASTER: ("btn_outflow", "btn_deficit", "btn_h_help"),
    Role.WORKER: ("btn_h_me", "btn_h_info"),
}


def main_menu_kb(t: Dict[str, str], role: Optional[Role], real_role: Optional[Role] = None) -> ReplyKeyboardMarkup:
    """Rolning yagona pastki klaviaturasi (2 ustun)."""
    kb = ReplyKeyboardBuilder()
    for key in _MAIN.get(role, ()):
        kb.add(KeyboardButton(text=t[key]))
    kb.adjust(2)
    if needs_phone():
        kb.row(KeyboardButton(text=t["btn_share_phone"], request_contact=True))   # 📱 bir martalik
    return kb.as_markup(resize_keyboard=True)


def needs_phone() -> bool:
    """Joriy foydalanuvchining telefoni hali tasdiqlanmagan (📱 tugma asosiy menyuda turadi)."""
    from app.services.actor import current
    a = current()
    return a.user_id is not None and not a.phone


def all_menu_keys(role: Optional[Role]) -> List[str]:
    """Shu rolga ko'rinadigan barcha tugmalar: pastki klaviatura + bo'limlar ichidagi amallar."""
    from app.keyboards.hubs import ACTS, hub_acts
    return list(dict.fromkeys([*_MAIN.get(role, ()), *(ACTS[a].key for a in hub_acts(role))]))
