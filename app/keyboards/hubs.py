"""🧸 Rol bo'yicha bo'limlar (hub): bitta jadvaldan tugmalar, sarlavha tavsifi va ⬅️ Orqaga hosil bo'ladi.

* `ACTS`  — amal -> (matn kaliti, ruxsat, faqat shu rollar);
* `HUBS`  — rol -> bo'lim -> tugma qatorlari. Pastki klaviaturada faqat bo'lim nomlari turadi (`reply._MAIN`);
* ruxsati yo'q amal tugma ham bo'lmaydi, bajarilmaydi ham (`can`);
* sarlavhadagi tavsif AYNAN ko'rinib turgan tugmalardan yig'iladi — matn va tugma hech qachon farq qilmaydi."""
from __future__ import annotations

import re
from typing import Dict, List, NamedTuple, Optional, Tuple

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from app.core.permissions import Permission as P
from app.core.permissions import Role, has_permission
from app.keyboards.callbacks import HubCb
from app.services.textfix import esc


class Act(NamedTuple):
    key: str
    perm: Optional[P] = None
    roles: Tuple[Role, ...] = ()              # bo'sh — faqat ruxsat tekshiriladi


_ALERT = (Role.STOREKEEPER, Role.ADMIN, Role.BOSS)
ACTS: Dict[str, Act] = {
    "in": Act("btn_inflow", P.RECORD_OPS),
    "out": Act("btn_outflow", P.MAKE_OUTFLOW),
    "stock": Act("btn_deficit", P.VIEW_DEFICIT),
    "low": Act("hb_low", P.VIEW_DEFICIT),
    "manage": Act("sm_btn_manage", P.VIEW_DEFICIT, _ALERT),
    "hidden": Act("sm_btn_hidden_view", P.VIEW_DEFICIT, _ALERT),
    "products": Act("btn_products", P.MANAGE_WAREHOUSE),
    "adj": Act("hb_adj", P.MANAGE_WAREHOUSE),
    "card": Act("wh_btn_card", P.MANAGE_WAREHOUSE),
    "debts": Act("btn_debts", P.VIEW_DEBTS),
    "food": Act("btn_shop", P.MARK_EXPENSES),
    "other": Act("btn_other_exp", P.MANAGE_WAREHOUSE),
    "report": Act("btn_report", P.VIEW_EXPENSES, (Role.ADMIN, Role.BOSS)),
    "payrep": Act("hb_payrep", P.RECORD_OPS, (Role.STOREKEEPER,)),       # 📊 naqd / karta / qarz hisoboti
    "shopcheck": Act("btn_shop_check", P.VIEW_ANALYTICS),
    "att": Act("btn_attendance", P.MARK_ATTENDANCE),
    "mark": Act("hb_mark", P.MARK_ATTENDANCE),
    "workers": Act("btn_workers", P.MANAGE_WORKERS),
    "hol": Act("hb_hol", P.MARK_ATTENDANCE),
    "masters": Act("hb_masters", P.MANAGE_WAREHOUSE),
    "check": Act("btn_check", P.VIEW_ANALYTICS),
    "users": Act("btn_users", P.MANAGE_USERS),
    "ai": Act("btn_ai", P.USE_AI, (Role.BOSS,)),                      # 🤖 FAQAT Boss
    "voice": Act("btn_voice_help", P.USE_AI),                         # Ishchida yo'q
    "roll": Act("btn_rollover", P.MANAGE_USERS),
    "lang": Act("btn_lang"),
    "sync": Act("hb_sync", P.MANAGE_USERS, (Role.ADMIN,)),            # 🔄 Google Sheets navbati
    "my": Act("btn_my", P.VIEW_OWN_ATTENDANCE),
    "mypay": Act("btn_my_pay", P.VIEW_OWN_ATTENDANCE),
    "myprev": Act("hb_prev", P.VIEW_OWN_ATTENDANCE),
    "help": Act("hb_help"),
}

Rows = Tuple[Tuple[str, ...], ...]
_OFFICE: Dict[str, Rows] = {
    "wh": (("in", "out"), ("stock", "low"), ("products", "adj")),
    "fin": (("debts",), ("food",), ("other",), ("shopcheck",), ("report",)),
    "wk": (("att", "hol"), ("mark",), ("workers",), ("masters", "check")),
    "mng": (("users",), ("ai",), ("voice",), ("roll",), ("sync",), ("lang",)),
}
HUBS: Dict[Role, Dict[str, Rows]] = {
    Role.ADMIN: _OFFICE,
    Role.BOSS: _OFFICE,
    Role.STOREKEEPER: {
        "wh": (("in", "out"), ("stock", "low"), ("manage", "hidden"), ("products", "adj")),
        "more": (("payrep",), ("workers",), ("other",), ("voice",), ("lang",)),
    },
    Role.MASTER: {"more": (("voice",), ("lang",))},
    Role.WORKER: {"me": (("my",), ("mypay",)), "info": (("myprev", "stock"), ("lang", "help"))},
}
TITLES = {"wh": "btn_h_wh", "fin": "btn_h_fin", "wk": "btn_h_wk", "mng": "btn_manage", "more": "btn_h_more",
          "me": "btn_h_me", "info": "btn_h_info"}
# bo'limda alohida tugmasi yo'q amal: qaysi amal ichidan ochiladi
_INSIDE = {"manage": "low", "hidden": "low", "mark": "workers", "hol": "workers", "masters": "products",
           "card": "stock"}


def can(role: Optional[Role], act: str) -> bool:
    a = ACTS.get(act)
    if a is None or role is None:
        return False
    return (not a.roles or role in a.roles) and (a.perm is None or has_permission(role, a.perm))


def hub_rows(role: Optional[Role], hub: str) -> List[List[str]]:
    rows = [[a for a in row if can(role, a)] for row in HUBS.get(role, {}).get(hub, ())]
    return [r for r in rows if r]


def hub_acts(role: Optional[Role]) -> List[str]:
    """Rolning barcha bo'limlaridagi amallar (tartib bilan, takrorsiz)."""
    return list(dict.fromkeys(a for h in HUBS.get(role, {}) for row in hub_rows(role, h) for a in row))


def hub_of(role: Optional[Role], act: str) -> Optional[str]:
    """Amal turgan bo'lim (⬅️ Orqaga shu yerga qaytaradi)."""
    seen = set()
    while act and act not in seen:
        seen.add(act)
        for h in HUBS.get(role, {}):
            if any(act in row for row in hub_rows(role, h)):
                return h
        act = _INSIDE.get(act, "")
    return None


def bare(label: str) -> str:
    """«📦 Ombor» -> «Ombor»."""
    return re.sub(r"^[^\w]+", "", str(label)).strip().rstrip("?")


def act_label(t: Dict[str, str], act: str, low: Optional[int] = None) -> str:
    return t["hb_low_n"].format(n=low) if act == "low" and low is not None else t[ACTS[act].key]


def hub_text(t: Dict[str, str], role: Optional[Role], hub: str) -> str:
    items = ", ".join(bare(act_label(t, a)) for row in hub_rows(role, hub) for a in row)
    return f"<b>{esc(t[TITLES[hub]], quote=False)}</b>\n\n" + t["hb_inside"].format(items=esc(items, quote=False))


def crumb(t: Dict[str, str], role: Optional[Role], act: str) -> str:
    h = hub_of(role, act)
    return f"{esc(t[TITLES[h]], quote=False)} › <b>{esc(bare(act_label(t, act)), quote=False)}</b>" if h else ""


def do(text: str, act: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=HubCb(h="do", a=act).pack())


def go(text: str, act: str) -> InlineKeyboardButton:
    """Yangi xabarda ochiladi (saqlangan natija xabari joyida qoladi)."""
    return InlineKeyboardButton(text=text, callback_data=HubCb(h="go", a=act).pack())


def up(t: Dict[str, str], act: str) -> InlineKeyboardButton:
    """⬅️ Orqaga: shu amal turgan bo'limga (rol bosilganda aniqlanadi)."""
    return InlineKeyboardButton(text=t["back"], callback_data=HubCb(h="up", a=act).pack())


def hub_kb(t: Dict[str, str], role: Optional[Role], hub: str, low: Optional[int] = None) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[do(act_label(t, a, low), a) for a in row]
                                                 for row in hub_rows(role, hub)])
