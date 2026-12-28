"""Sklad klaviaturalari: hammasi 2 ustunli to'r (adjust(2)), pastki navigatsiya alohida to'liq qatorda."""
from __future__ import annotations

from typing import Dict, List, Optional, Sequence

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from app.services.i18n_names import pu
from app.keyboards.callbacks import HiCb, WhCb
from app.keyboards.hubs import go, up

MAX_LABEL = 30


def _short(text: str, limit: int = MAX_LABEL) -> str:
    text = str(text)
    return text if len(text) <= limit else text[: limit - 1] + "…"


short = _short


def _b(text: str, a: str, i: int = 0, k: str = "") -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=WhCb(a=a, i=i, k=k).pack())


def grid(buttons: Sequence[InlineKeyboardButton],
         nav: Sequence[Sequence[InlineKeyboardButton]] = (), cols: int = 2) -> InlineKeyboardMarkup:
    """Asosiy tugmalar `cols` ustunli to'r; `nav` qatorlari (Orqaga / Bekor qilish) pastda alohida."""
    kb = InlineKeyboardBuilder()
    for btn in buttons:
        kb.add(btn)
    kb.adjust(cols)
    for row in nav:
        if row:
            kb.row(*row)
    return kb.as_markup()


def cancel_row(t: Dict[str, str], back: bool = True) -> List[InlineKeyboardButton]:
    """[⬅️ Orqaga] [❌ Bekor qilish]. Orqaga — bitta qadam ortga (holat saqlanadi), bekor — jarayonni yopadi."""
    row = [_b(t["wh_btn_step_back"], "back")] if back else []
    return row + [_b(t["wh_btn_cancel"], "cancel")]


def _cat_label(label: str) -> str:
    """Standart kategoriyalarda emoji bor; foydalanuvchi qo'shganlariga 📂 qo'yiladi."""
    label = str(label)
    return _short(label, 26) if label and not label[0].isalnum() else f"📂 {_short(label, 24)}"


def start_kb(t: Dict[str, str], names: Sequence[str], cart_size: int = 0) -> InlineKeyboardMarkup:
    """1-qadam: ⚡ tezkor tovarlar + 📋 Hamma mahsulotlar + 📂 Bo'limlar (ixtiyoriy) + ❌."""
    nav = [[_b(t["wh_btn_all"], "all"), _b(t["wh_btn_cats"], "sec")]]
    if cart_size:
        nav.append([_b(f"🛒 ({cart_size})", "cart")])
    nav.append(cancel_row(t, back=False))          # birinchi qadam: orqaga yo'q
    return grid([_b(_short(n), "p", i) for i, n in enumerate(names)], nav)


def categories_kb(t: Dict[str, str], cats: Sequence[str]) -> InlineKeyboardMarkup:
    """📂 Bo'limlar: foydalanuvchi tilidagi nomlar (tartibi holatdagi kanonik ro'yxat bilan bir xil)."""
    return grid([_b(_cat_label(c), "cat", i) for i, c in enumerate(cats)],
                [[_b(t["wh_btn_step_back"], "cats"), _b(t["wh_btn_cancel"], "cancel")]])


def products_kb(t: Dict[str, str], names: Sequence[str], page: int, pages: int,
                offset: int = 0, back: str = "cats") -> InlineKeyboardMarkup:
    buttons = [_b(_short(n), "p", offset + i) for i, n in enumerate(names)]
    nav: List[List[InlineKeyboardButton]] = []
    if pages > 1:
        nav.append([
            _b("◀️", "pg", page - 1) if page > 0 else _b("·", "noop"),
            _b(f"{page + 1}/{pages}", "noop"),
            _b("▶️", "pg", page + 1) if page < pages - 1 else _b("·", "noop"),
        ])
    nav.append([_b(t["wh_btn_step_back"], back), _b(t["wh_btn_cancel"], "cancel")])
    return grid(buttons, nav)


def search_kb(t: Dict[str, str], names: Sequence[str], allow_new: bool,
              query: str = "") -> InlineKeyboardMarkup:
    buttons = [_b(_short(n), "p", i) for i, n in enumerate(names)]
    nav: List[List[InlineKeyboardButton]] = []
    if allow_new:
        label = t["wh_btn_add_query"].format(query=_short(query, 22)) if query else t["wh_btn_new_product"]
        nav.append([_b(label, "new")])
    nav.append([_b(t["wh_btn_all"], "all"), _b(t["wh_btn_cats"], "sec")])
    nav.append([_b(t["wh_btn_step_back"], "cats"), _b(t["wh_btn_cancel"], "cancel")])
    return grid(buttons, nav)


PACK_PRESETS = ((1, 10, 20, 50), (100, 200, 500, 1000))


def pack_kb(t: Dict[str, str], action: str) -> InlineKeyboardMarkup:
    """Karobkadagi miqdor: 2 qatorli tezkor tanlov + ⬅️ Orqaga / ❌ Bekor qilish (son yozish ham mumkin)."""
    kb = InlineKeyboardBuilder()
    for row in PACK_PRESETS:
        kb.row(*[_b(t["wh_pack_one"] if v == 1 else str(v), action, v) for v in row])
    kb.row(*cancel_row(t))
    return kb.as_markup()


def qty_kb(t: Dict[str, str], chips: Sequence[str], toggle: Optional[tuple] = None, change_pack: Optional[str] = None,
           add_new: str = "") -> InlineKeyboardMarkup:
    """Miqdor: tayyor sonlar (3 ustun) + 📦 / 🔹 almashtirish + (➕ Kirim) karobkadagi miqdor."""
    nav: List[List[InlineKeyboardButton]] = []
    if toggle:
        nav.append([_b(toggle[0], "mode", k=toggle[1])])
    if change_pack is not None:
        nav.append([_b(t["wh_btn_change_pack"].format(pack=change_pack), "chpk")])
    if add_new:                                  # «mix» — «Mix 4x40» emas, alohida yangi tovar bo'lsa
        nav.append([_b(t["wh_btn_add_query"].format(query=_short(add_new, 22)), "new")])
    return grid([_b(c, "q", int(float(c.replace(" ", "")))) for c in chips], nav + [cancel_row(t)], cols=3)


def new_unit_kb(t: Dict[str, str], units: Sequence[str]) -> InlineKeyboardMarkup:
    """🆕 katalogda yo'q tovar: o'lchovi (yagona qo'shimcha savol)."""
    return grid([_b(u, "nu", i) for i, u in enumerate(units)],
                [[_b(t["wh_btn_search_again"], "srch")], cancel_row(t)], cols=3)


def pack_scope_kb(t: Dict[str, str]) -> InlineKeyboardMarkup:
    return grid([], [[_b(t["wh_btn_pack_once"], "kps", k="once")], [_b(t["wh_btn_pack_save"], "kps", k="save")],
                     cancel_row(t)])


def price_kb(t: Dict[str, str], last_price: Optional[str], allow_later: bool = True) -> InlineKeyboardMarkup:
    buttons = [_b(t["wh_btn_last_price"].format(price=last_price), "lp")] if last_price else []
    if allow_later:
        buttons.append(_b(t["wh_btn_price_later"], "pl"))
    return grid(buttons, [cancel_row(t)], cols=1)


def cancel_kb(t: Dict[str, str]) -> InlineKeyboardMarkup:
    return grid([], [cancel_row(t)])


def who_kb(t: Dict[str, str], names: Sequence[str], new_label: str, stores: bool = False) -> InlineKeyboardMarkup:
    """stores=True (➕ Kirim): + 💵 Naqd (do'konsiz) va ⏭ Keyinroq."""
    buttons = [_b(_short(n, 24), "who", i) for i, n in enumerate(names)]
    extra = [[_b(t["wh_btn_no_store"], "nostore")], [_b(t["wh_btn_store_later"], "wholater")]] if stores else []
    return grid(buttons, [[_b(new_label, "whonew")]] + extra + [cancel_row(t)])      # ➕ — do'konlar ostida


def purpose_kb(t: Dict[str, str], recent: Sequence[str]) -> InlineKeyboardMarkup:
    buttons = [_b(_short(n, 24), "pur", i) for i, n in enumerate(recent)]
    return grid(buttons, [[_b(t["wh_btn_skip"], "skip")], cancel_row(t)])


def cart_kb(t: Dict[str, str], has_items: bool, pay: Optional[list] = None, step: str = "",
            ago: int = 0) -> InlineKeyboardMarkup:
    """Tasdiqlash kartasi. pay — faqat ➕ Kirim: «✅ Saqlash» o'rniga [💳 Qarzga][✅ To'langan] va keyingi bosqich
    tugmalari (step bo'sh bo'lmasa faqat o'sha savol); ago — karta sanasi necha kun oldin."""
    if not has_items:
        return grid([_b(t["wh_btn_more"], "more")], [cancel_row(t, back=False)])
    if pay is not None and step:
        return grid([], pay + [[_b(t["pc_btn_back"], "pay", k="back")] + cancel_row(t, back=False)])
    rows = list(pay) if pay is not None else [[_b(t["wh_btn_save"], "save")]]
    rows.append([_b(t["wh_btn_change"], "ch"), _b(t["wh_btn_more"], "more")])
    rows.append([_b(t["wh_btn_yest"], "dy", 1) if ago == 0 else _b(t["wh_btn_today"], "dy", 0),
                 _b(t["wh_btn_day"], "day")])
    return grid([], rows + [cancel_row(t)])


def change_pick_kb(t: Dict[str, str], names: Sequence[str]) -> InlineKeyboardMarkup:
    return grid([_b(f"{i + 1}. {_short(n, 24)}", "chi", i) for i, n in enumerate(names)],
                [[_b(t["wh_btn_back"], "cart")]], cols=1)


def change_kb(t: Dict[str, str], i: int, inflow: bool) -> InlineKeyboardMarkup:
    """✏️ Bitta tovar: qaysi javob qayta so'ralsin."""
    fields = [("wh_f_qty", "qty"), ("wh_f_store" if inflow else "wh_f_who", "who"),
              ("wh_f_price", "price") if inflow else ("wh_f_pur", "pur")]
    return grid([_b(t[key], "chf", i, k=k) for key, k in fields] + [_b(t["wh_btn_remove"], "dl", i)],
                [[_b(t["wh_btn_back"], "cart")]])


def day_kb(t: Dict[str, str], days: Sequence[tuple]) -> InlineKeyboardMarkup:
    return grid([_b(label, "dy", n) for n, label in days], [cancel_row(t)], cols=4)


def saved_kb(t: Dict[str, str], flow: str, debt: bool = False, low: int = 0, norm: bool = False) -> InlineKeyboardMarkup:
    """Saqlangandan keyin — keyingi ish 1 bosishda (saqlangan karta o'chmaydi, yangi xabar ochiladi)."""
    out = flow == "out"
    rows = [[_b(t["wh_again_out" if out else "wh_again_in"], "go", k=flow), go(t["wh_go_stock"], "stock")]]
    if debt:
        rows.append([go(t["wh_go_debt"], "debts")])
    if low:
        rows.append([go(f"{t['wh_go_low']} ({low})", "low")])
    if norm:
        rows.append([_b(t["wh_set_norm"], "ef", k="min")])
    return grid([], rows)


def remove_kb(t: Dict[str, str], labels: Sequence[str]) -> InlineKeyboardMarkup:
    buttons = [_b(f"🗑 {i + 1}. {_short(n, 22)}", "dl", i) for i, n in enumerate(labels)]
    return grid(buttons, [[_b(t["wh_btn_back"], "cart")]])


# ---------- Mahsulotlar katalogi ----------
def pm_menu_kb(t: Dict[str, str]) -> InlineKeyboardMarkup:
    return grid([_b(t["wh_pm_add"], "pm", k="add"), _b(t["wh_pm_rename"], "pm", k="ren"),
                 _b(t["wh_pm_delete"], "pm", k="del"), _b(t["wh_pm_cats"], "cm"),
                 _b(t["wh_pm_unpriced"], "unp"), _b(t["wh_pm_masters"], "dm", k="master"),
                 _b(t["wh_pm_units"], "dm", k="unit"), InlineKeyboardButton(text=t["wh_pm_history"], callback_data=HiCb(a="menu").pack())],
                [[up(t, "products")]])


def np_category_kb(t: Dict[str, str], cats: Sequence[str]) -> InlineKeyboardMarkup:
    return grid([_b(_cat_label(c), "ncat", i) for i, c in enumerate(cats)], [cancel_row(t)])


def suggest_kb(t: Dict[str, str]) -> InlineKeyboardMarkup:
    return grid([_b(t["wh_btn_yes_short"], "sg", k="yes"), _b(t["wh_btn_other_cat"], "sg", k="no")],
                [cancel_row(t)])


# ---------- 🏷 Kategoriyalar ----------
def cat_menu_kb(t: Dict[str, str]) -> InlineKeyboardMarkup:
    return grid([_b(t["wh_cat_add"], "cmk", k="add"), _b(t["wh_cat_rename"], "cmk", k="ren"),
                 _b(t["wh_cat_delete"], "cmk", k="del")], [cancel_row(t, back=False)])


def cat_pick_kb(t: Dict[str, str], labels: Sequence[str]) -> InlineKeyboardMarkup:
    return grid([_b(_cat_label(c), "cpk", i) for i, c in enumerate(labels)],
                [[_b(t["wh_btn_back"], "cm")], cancel_row(t, back=False)])


# ---------- 👷 Ustalar / 📏 O'lchov birliklari (Справочник) ----------
def dir_menu_kb(t: Dict[str, str], kind: str, has_items: bool) -> InlineKeyboardMarkup:
    buttons = [_b(t["wh_dir_add"], "dma", k=kind)]
    if has_items:
        buttons.append(_b(t["wh_dir_del"], "dmd", k=kind))
    return grid(buttons, [[up(t, "masters") if kind == "master" else _b(t["wh_btn_back"], "pmm")]])


def dir_pick_kb(t: Dict[str, str], kind: str, values: Sequence[str]) -> InlineKeyboardMarkup:
    return grid([_b(f"🗑 {_short(v, 24)}", "dmx", i, k=kind) for i, v in enumerate(values)],
                [[_b(t["wh_btn_back"], "dm", k=kind)], cancel_row(t, back=False)])


# ---------- 💰 Narxi yo'q tovarlar ----------
def unpriced_kb(t: Dict[str, str], labels: Sequence[str], total: int = 0) -> InlineKeyboardMarkup:
    """[💰 Narxlarni birma-bir kiritish (N ta)] + har bir tovar tugmasi."""
    nav = [[_b(t["wh_btn_seq"].format(n=total or len(labels)), "seq")]] if (total or labels) else []
    return grid([], nav + [[_b(f"💰 {_short(n, 30)}", "up", i)] for i, n in enumerate(labels)]
                + [cancel_row(t, back=False)])


def seq_kb(t: Dict[str, str], last_price: Optional[str]) -> InlineKeyboardMarkup:
    buttons = [_b(t["wh_btn_last_price"].format(price=last_price), "sqlp")] if last_price else []
    buttons.append(_b(t["wh_btn_skip_item"], "sqs"))
    return grid(buttons, [cancel_row(t)], cols=1)


def lookup_kb(t: Dict[str, str], index: int) -> InlineKeyboardMarkup:
    """Mahsulot kartasi: shu tovar bilan qilinadigan ishlar."""
    def b(key: str, k: str) -> InlineKeyboardButton:
        return _b(t[key], "lk", index, k=k)
    return grid([], [[b("wh_do_in", "in"), b("wh_do_out", "out")], [b("wh_do_norm", "nm")],
                     [b("wh_do_adj", "adj"), b("wh_do_price", "pr")], [b("wh_do_edit", "ed")]])


def lookup_add_kb(t: Dict[str, str], query: str) -> InlineKeyboardMarkup:
    return grid([], [[_b(t["wh_btn_add_query"].format(query=_short(query, 22)), "lkadd")]])


def unpriced_price_kb(t: Dict[str, str], last_price: Optional[str]) -> InlineKeyboardMarkup:
    buttons = [_b(t["wh_btn_last_price"].format(price=last_price), "ulp")] if last_price else []
    return grid(buttons, [[_b(t["wh_btn_back"], "unp")], cancel_row(t, back=False)], cols=1)


def flows_reminder_kb(t: Dict[str, str], unpriced: int) -> InlineKeyboardMarkup:
    """17:30 eslatmasidagi tezkor tugmalar."""
    buttons = [_b(t["flows_btn_in"], "go", k="in"), _b(t["flows_btn_out"], "go", k="out")]
    nav = [[_b(t["wh_btn_unpriced"].format(count=unpriced), "unp")]] if unpriced else []
    return grid(buttons, nav)               # sklad xodimlariga boradi: 📊 Dashboard tugmasi yo'q


def np_unit_kb(t: Dict[str, str], units: Sequence[str]) -> InlineKeyboardMarkup:
    return grid([_b(u, "unit", i) for i, u in enumerate(units)], [cancel_row(t)])


def quick_value_kb(t: Dict[str, str], action: str, label: str) -> InlineKeyboardMarkup:
    return grid([_b(label, action)], [cancel_row(t)])


def confirm_kb(t: Dict[str, str], yes_label: str) -> InlineKeyboardMarkup:
    return grid([_b(yes_label, "ok")], [cancel_row(t)], cols=1)


# ---------- topilmadi -> yangi mahsulot ----------
def not_found_kb(t: Dict[str, str], query: str) -> InlineKeyboardMarkup:
    """❌ topilmadi: [➕ «query» ni omborga qo'shish] [🔍 Boshqa nom bilan qidirish] [⬅️ Orqaga] [❌]."""
    return grid([], [[_b(t["wh_btn_add_query"].format(query=_short(query, 22)), "new")],
                     [_b(t["wh_btn_search_again"], "srch")],
                     [_b(t["wh_btn_step_back"], "cats"), _b(t["wh_btn_cancel"], "cancel")]])


def short_search_kb(t: Dict[str, str]) -> InlineKeyboardMarkup:
    return grid([], [[_b(t["wh_btn_all"], "all"), _b(t["wh_btn_cats"], "sec")],
                     [_b(t["wh_btn_step_back"], "cats"), _b(t["wh_btn_cancel"], "cancel")]])


def created_kb(t: Dict[str, str], flow: str) -> InlineKeyboardMarkup:
    """Yangi mahsulot saqlangandan keyin: shu mahsulot bilan davom etish yoki ma'lumotlarini tahrirlash."""
    cont = t["wh_btn_cont_out"] if flow == "out" else t["wh_btn_cont_in"]
    return grid([], [[_b(cont, "cont")], [_b(t["wh_btn_edit_product"], "ed")], cancel_row(t, back=False)])


# ---------- ✏️ mahsulot ma'lumotlari ----------
def edit_kb(t: Dict[str, str], can_continue: Optional[str] = None, pack: str = "1", unit: str = "",
            price: str = "—", stock: str = "0") -> InlineKeyboardMarkup:
    nav: List[List[InlineKeyboardButton]] = [
        [_b(t["wh_ef_pack"].format(pack=pack, unit=unit), "ef", k="pack")],
        [_b(t["wh_ef_price"].format(price=price), "ef", k="price")],
        [_b(t["wh_ef_adj"].format(stock=stock, unit=unit), "ef", k="adj")]]
    if can_continue:
        nav.append([_b(t["wh_btn_cont_out"] if can_continue == "out" else t["wh_btn_cont_in"], "cont")])
    nav += [[_b(t["wh_btn_back"], "pmm")], cancel_row(t, back=False)]
    return grid([_b(t["wh_ef_name"], "ef", k="name"), _b(t["wh_ef_unit"], "ef", k="unit"),
                 _b(t["wh_ef_cat"], "ef", k="cat"), _b(t["wh_ef_min"], "ef", k="min")], nav)


def pick_kb(t: Dict[str, str], labels: Sequence[str], action: str, current: str = "") -> InlineKeyboardMarkup:
    return grid([_b(("✅ " if lbl == current else "") + _short(lbl, 24), action, i) for i, lbl in enumerate(labels)],
                [cancel_row(t)])


def norm_kb(t: Dict[str, str], suggestion: Optional[str], unit: str) -> InlineKeyboardMarkup:
    """Мин. норматив: [💡 Tavsiya: N unit (oxirgi kiritilgan)] [0 (kuzatilmasin)] + qo'lda yozish."""
    buttons = [_b(t["wh_btn_norm_suggest"].format(norm=suggestion, unit=unit), "mns")] if suggestion else []
    # "0 (kuzatilmasin)" yo'q: har bir ombor tovarida Мин. норматив majburiy (> 0)
    return grid(buttons, [cancel_row(t)], cols=1)


# ---------- xatolardan tiklanish ----------
def zero_stock_kb(t: Dict[str, str], to_inflow: bool = True) -> InlineKeyboardMarkup:
    nav = [[_b(t["wh_btn_to_inflow"], "tokir")]] if to_inflow else []
    return grid([], nav + [[_b(t["wh_btn_step_back"], "cats"), _b(t["wh_btn_cancel"], "cancel")]])


def over_stock_kb(t: Dict[str, str], avail: str, unit: str) -> InlineKeyboardMarkup:
    return grid([], [[_b(t["wh_btn_take_all"].format(avail=avail, unit=pu(t, unit)), "qall")],
                     [_b(t["wh_btn_other_qty"], "qre")], cancel_row(t)])


def unpriced_reminder_kb(t: Dict[str, str], n: int) -> InlineKeyboardMarkup:
    """Narxsiz kirim eslatmasi: 1 bosishda birma-bir narx kiritish."""
    return grid([], [[_b(t["wh_btn_seq"].format(n=n), "seq")], [_b(t["wh_btn_unp_list"], "unp")]])


# ---------- 🎞 Кромка ПВХ: o'lcham -> mavjud rang (faqat tugma) -> ➕ yangi kromka ----------
def kromka_size_kb(t: Dict[str, str], sizes: Sequence[str], total: int = 0) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.row(*[_b(s, "krs", i) for i, s in enumerate(sizes)])
    if total:
        kb.row(_b(t["wh_btn_krm_all"].format(n=total), "krl"))
    kb.row(*cancel_row(t))
    return kb.as_markup()


def kromka_colors_kb(t: Dict[str, str], labels: Sequence[str], size: str,
                     allow_new: bool = True) -> InlineKeyboardMarkup:
    nav = [[_b(t["wh_btn_krm_new"].format(size=size), "krn")]] if allow_new else []
    return grid([_b(_short(lbl, 40), "krc", i) for i, lbl in enumerate(labels)], nav + [cancel_row(t)], cols=1)


def kromka_ref_kb(t: Dict[str, str], labels: Sequence[str]) -> InlineKeyboardMarkup:
    """Yangi kromka nomini so'rashda: mavjud ranglar (bosilsa — o'sha kromka tanlanadi)."""
    return grid([_b(_short(lbl, 40), "krc", i) for i, lbl in enumerate(labels)], [cancel_row(t)], cols=1)


def who_confirm_kb(t: Dict[str, str], similar: Sequence[str], new: str) -> InlineKeyboardMarkup:
    """Yozilgan nom Справочник da yo'q: o'xshash mavjud nomlar + [🆕 «...» — yangi qo'shish] + [❌ Bekor qilish]."""
    rows = [[_b(f"👤 {n}"[:60], "who", i)] for i, n in enumerate(similar)]
    rows.append([_b(t["wh_btn_who_new_ok"].format(name=new[:40]), "who", len(similar))])
    rows.append([_b(t["wh_btn_cancel"], "cancel")])
    return InlineKeyboardMarkup(inline_keyboard=rows)
