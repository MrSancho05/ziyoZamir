from __future__ import annotations

from typing import Dict, List, Optional, Sequence, Tuple

from aiogram.types import KeyboardButton, ReplyKeyboardMarkup
from aiogram.utils.keyboard import ReplyKeyboardBuilder

from app.core.permissions import Permission, Role, has_permission

# ---------------- 🧸 oddiy menyular: har bir rol uchun faqat asosiy tugmalar ----------------
# Asosiy ekran (rol -> tugma kalitlari). Qolgan bo'limlar ⚙️ Qo'shimcha / 🛠 Boshqaruv / 📈 ichida.
_MAIN: Dict[Role, Tuple[str, ...]] = {
    Role.STOREKEEPER: ("btn_inflow", "btn_outflow", "btn_attendance", "btn_shop", "btn_more"),   # 📝 Yo'qlama — 1 bosishda; 📊 Qoldiqlar -> ⚙️ Qo'shimcha
    Role.ADMIN: ("btn_inflow", "btn_outflow", "btn_deficit", "btn_shop", "btn_manage"),
    # 👔 Boss: 📥 Kirim / 📤 Chiqim / 🥗 Oziq-ovqat — 1 bosishda; 💳 qarzlar (🏪 Do'kon qarzi, ✅ Qarz yopish)
    Role.BOSS: ("btn_inflow", "btn_outflow", "btn_shop", "btn_debts", "btn_dashboard", "btn_report_ai"),
    Role.WORKER: ("btn_my", "btn_my_pay"),
    Role.MASTER: ("btn_m_take", "btn_m_stock", "btn_m_mine"),     # 🧰 Usta: faqat o'z chiqimi
}
# Ikkinchi ekran (⚙️ Qo'shimcha / 🛠 Boshqaruv / 📈 Hisobot): (ruxsat, kalit) — faqat ruxsati borlari
_SECOND: Tuple[Tuple[Optional[Permission], str], ...] = (
    (Permission.MANAGE_WAREHOUSE, "btn_products"),
    (Permission.MANAGE_WAREHOUSE, "btn_other_exp"),
    (Permission.MARK_ATTENDANCE, "btn_attendance"),
    (Permission.VIEW_DEBTS, "btn_debts"),
    (Permission.VIEW_ATTENDANCE, "btn_check"),
    (Permission.VIEW_EXPENSES, "btn_shop_check"),
    (Permission.VIEW_TOP_PRODUCTS, "btn_top_products"),
    (Permission.VIEW_DEFICIT, "btn_deficit"),
    (Permission.VIEW_EXPENSES, "btn_report_ai"),     # 📈 Hisobot va AI maslahat: Admin va Boss
    (Permission.MANAGE_USERS, "btn_users"),
    (Permission.MANAGE_USERS, "btn_rollover"),
)
# Ikkinchi ekranni ochadigan tugma (rol bo'yicha)
SECOND_OPENERS = ("btn_more", "btn_manage", "btn_report_ai")


def _second_keys(role: Optional[Role], main: Sequence[str]) -> List[str]:
    out: List[str] = []
    for perm, key in _SECOND:
        if key in main or key in out:
            continue
        if perm is None or has_permission(role, perm):
            out.append(key)
    if role == Role.ADMIN:
        out.append("btn_role_test")
    if role in (Role.ADMIN, Role.BOSS) and "btn_dashboard" not in main:
        out.insert(0, "btn_dashboard")
    return out


def _fallback_main(role: Optional[Role]) -> Tuple[str, ...]:
    """Noma'lum rol: eski ruxsat asosidagi ro'yxat (kamida bitta tugma)."""
    keys = [k for p, k in _SECOND if p is not None and has_permission(role, p)]
    if has_permission(role, Permission.VIEW_OWN_ATTENDANCE):
        keys.insert(0, "btn_my")
    return tuple(keys[:4])


def main_menu_kb(t: Dict[str, str], role: Optional[Role], real_role: Optional[Role] = None) -> ReplyKeyboardMarkup:
    """Asosiy menyu — rolga qarab 2-5 ta katta tugma. `real_role` = ADMIN va `role` boshqa bo'lsa: admin 🎭 rolni
    sinayapti — «🔙 Adminga qaytish» chiqadi."""
    kb = ReplyKeyboardBuilder()
    keys = _MAIN.get(role) if role is not None else None
    for key in keys or _fallback_main(role):
        kb.add(KeyboardButton(text=t[key]))
    kb.adjust(2)
    if real_role == Role.ADMIN and role != Role.ADMIN:
        kb.row(KeyboardButton(text=t["btn_admin_back"]))    # 1 bosishda admin rejimiga qaytish
    if needs_phone():
        kb.row(KeyboardButton(text=t["btn_share_phone"], request_contact=True))   # 📱 bir martalik
    return kb.as_markup(resize_keyboard=True)


def needs_phone() -> bool:
    """Joriy foydalanuvchining telefoni hali tasdiqlanmagan (📱 tugma asosiy menyuda turadi)."""
    from app.services.actor import current
    a = current()
    return a.user_id is not None and not a.phone


def second_menu_kb(t: Dict[str, str], role: Optional[Role], real_role: Optional[Role] = None) -> ReplyKeyboardMarkup:
    """⚙️ Qo'shimcha (sklad) / 🛠 Boshqaruv (admin) / 📈 Hisobot (boss): qolgan bo'limlar + ⬅️ Asosiy menyu."""
    kb = ReplyKeyboardBuilder()
    main = _MAIN.get(role, ()) if role is not None else ()
    for key in _second_keys(role, main):
        kb.add(KeyboardButton(text=t[key]))
    kb.adjust(2)
    kb.row(KeyboardButton(text=t["btn_main_back"]))
    if real_role == Role.ADMIN and role != Role.ADMIN:
        kb.row(KeyboardButton(text=t["btn_admin_back"]))
    return kb.as_markup(resize_keyboard=True)


def all_menu_keys(role: Optional[Role]) -> List[str]:
    """Shu rolga ko'rinadigan barcha tugmalar (test va yordam uchun)."""
    main = list(_MAIN.get(role, ()) if role is not None else _fallback_main(role))
    return main + [k for k in _second_keys(role, main) if k not in main]
