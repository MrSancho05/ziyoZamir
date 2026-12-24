from __future__ import annotations

from typing import Dict, List, Optional, Sequence, Tuple

from aiogram.types import KeyboardButton, ReplyKeyboardMarkup
from aiogram.utils.keyboard import ReplyKeyboardBuilder

from app.core.permissions import Permission, Role, has_permission

# ---------------- 🧸 oddiy menyular: har bir rol uchun faqat asosiy tugmalar ----------------
# Asosiy ekran (rol -> tugma kalitlari): TEPADA rolning har kungi asosiy ishi, pastda kam ishlatiladigan bo'limlar.
# Qolganlari ⚙️ Qo'shimcha / 🛠 Boshqaruv / 📈 / ⚙️ Operatsiyalar ichida. 📊 Dashboard bu yerda yo'q (faqat Boss /
# Admin chat «Menu» tugmasi); 🎤 Ovozli buyruqlar — faqat AI ishlata oladigan rollarda (Ishchida yo'q).
_MAIN: Dict[Role, Tuple[str, ...]] = {
    Role.STOREKEEPER: ("btn_inflow", "btn_outflow", "btn_attendance", "btn_shop", "btn_workers", "btn_more", "btn_voice_help"),   # 📝 Yo'qlama — 1 bosishda; 📊 Qoldiqlar -> ⚙️ Qo'shimcha
    # 👤 Admin: ombor kirim / chiqimi -> qarzlar va davomat -> qoldiq va oziq-ovqat -> boshqaruv
    Role.ADMIN: ("btn_inflow", "btn_outflow", "btn_debts", "btn_attendance", "btn_deficit", "btn_shop", "btn_manage",
                 "btn_voice_help"),
    # 👔 Boss: hisobot, qarzlar, qoldiqlar, ishchilar tepada; yozish amallari bitta «⚙️ Operatsiyalar» ichida
    Role.BOSS: ("btn_report_ai", "btn_debts", "btn_deficit", "btn_workers", "btn_ops", "btn_voice_help"),
    Role.WORKER: ("btn_my", "btn_my_pay"),
    Role.MASTER: ("btn_m_take", "btn_m_stock", "btn_m_mine", "btn_voice_help"),     # 🧰 Usta: faqat o'z chiqimi
}
# ⚙️ Operatsiyalar (faqat Boss): kundalik yozuvlar bitta ichki menyuda
_OPS: Dict[Role, Tuple[str, ...]] = {Role.BOSS: ("btn_inflow", "btn_outflow", "btn_ops_food")}
# Ikkinchi ekran (⚙️ Qo'shimcha / 🛠 Boshqaruv / 📈 Hisobot): (ruxsat, kalit) — faqat ruxsati borlari
_SECOND: Tuple[Tuple[Optional[Permission], str], ...] = (
    (Permission.MANAGE_WAREHOUSE, "btn_products"),
    (Permission.MANAGE_WAREHOUSE, "btn_other_exp"),
    (Permission.MARK_ATTENDANCE, "btn_attendance"),
    (Permission.MANAGE_WORKERS, "btn_workers"),      # 👷 Ishchilar (Admin: 🛠 Boshqaruv ichida)
    (Permission.VIEW_DEBTS, "btn_debts"),
    (Permission.VIEW_ANALYTICS, "btn_check"),
    (Permission.VIEW_ANALYTICS, "btn_shop_check"),
    (Permission.VIEW_DEFICIT, "btn_deficit"),
    (Permission.MANAGE_USERS, "btn_report"),         # 📈 Hisobot: Admin (AI maslahat — faqat Boss asosiy menyusida)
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
    return out


def _fallback_main(role: Optional[Role]) -> Tuple[str, ...]:
    """Noma'lum rol: eski ruxsat asosidagi ro'yxat (kamida bitta tugma)."""
    keys = [k for p, k in _SECOND if p is not None and has_permission(role, p)]
    if has_permission(role, Permission.VIEW_OWN_ATTENDANCE):
        keys.insert(0, "btn_my")
    return tuple(keys[:4])


def main_menu_kb(t: Dict[str, str], role: Optional[Role], real_role: Optional[Role] = None) -> ReplyKeyboardMarkup:
    """Asosiy menyu — rolga qarab 2-7 ta katta tugma. `real_role` = ADMIN va `role` boshqa bo'lsa: admin 🎭 rolni
    sinayapti — «🔙 Adminga qaytish» chiqadi."""
    kb = ReplyKeyboardBuilder()
    keys = _MAIN.get(role) if role is not None else None
    for key in keys or _fallback_main(role):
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


def second_menu_kb(t: Dict[str, str], role: Optional[Role], real_role: Optional[Role] = None) -> ReplyKeyboardMarkup:
    """⚙️ Qo'shimcha (sklad) / 🛠 Boshqaruv (admin) / 📈 Hisobot (boss): qolgan bo'limlar + ⬅️ Asosiy menyu."""
    kb = ReplyKeyboardBuilder()
    main = _MAIN.get(role, ()) if role is not None else ()
    for key in _second_keys(role, main):
        kb.add(KeyboardButton(text=t[key]))
    kb.adjust(2)
    kb.row(KeyboardButton(text=t["btn_main_back"]))
    return kb.as_markup(resize_keyboard=True)


def ops_menu_kb(t: Dict[str, str], role: Optional[Role]) -> Optional[ReplyKeyboardMarkup]:
    """⚙️ Operatsiyalar: 📥 Kirim, 📤 Chiqim, 🍽 Oziq-ovqat xarajatlari + ⬅️ Orqaga. Bunday bo'limi yo'q rol — None."""
    keys = _OPS.get(role) if role is not None else None
    if not keys:
        return None
    kb = ReplyKeyboardBuilder()
    for key in keys:
        kb.add(KeyboardButton(text=t[key]))
    kb.adjust(2)
    kb.row(KeyboardButton(text=t["btn_ops_back"]))
    return kb.as_markup(resize_keyboard=True)


def all_menu_keys(role: Optional[Role]) -> List[str]:
    """Shu rolga ko'rinadigan barcha tugmalar (test va yordam uchun)."""
    main = list(_MAIN.get(role, ()) if role is not None else _fallback_main(role))
    ops = list(_OPS.get(role, ())) if role is not None else []
    return main + ops + [k for k in _second_keys(role, main) if k not in main + ops]
