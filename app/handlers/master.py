"""🧰 Usta (Master) roli — juda sodda: ➖ Chiqim, 📊 Qoldiqlar, ⚙️ Qo'shimcha.

* Usta faqat qoldiqni ko'radi (narxsiz) va FAQAT o'z chiqimini yozadi: oluvchi — Admin bog'lagan
  Справочник «Мастера» dagi ism (avtomatik, dublikatsiz). Kirim, narxlar, sozlamalar, boshqa ustalar — yopiq.
* Erkin matn / ovoz: «2 ta petlya oldim» -> karta «📦 Petlya — 2 dona» + ✅ Tasdiqlash / ❌ Bekor qilish.
Bu router boshqa bo'limlardan OLDIN ulanadi: ustaning har qanday xabari shu yerda qoladi (/buyruqlardan tashqari)."""
from __future__ import annotations

import logging
import re
from datetime import datetime
from app.services import pages
from app.services.textfix import esc as escape
from typing import Any, Dict, List, Optional, Tuple

from aiogram import Bot, F, Router
from aiogram.filters import BaseFilter, StateFilter
from aiogram.filters.callback_data import CallbackData
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message, TelegramObject

from app.config import Settings
from app.core.permissions import Role
from app.handlers.roles import send_guide
from app.keyboards.hubs import go
from app.keyboards.reply import main_menu_kb
from app.locales.texts import all_texts
from app.models import User
from app.services import undo, voice_guide

logger = logging.getLogger(__name__)
router = Router(name="master")

MAX_HITS = 8
TOP = 6                       # ⚡ shaxsiy tezkor tanlov
PURPOSE = "Взял мастер (бот)"


class IsMaster(BaseFilter):
    async def __call__(self, event: TelegramObject, user: User | None = None) -> bool:
        return user is not None and user.role == Role.MASTER


router.message.filter(IsMaster())
router.callback_query.filter(IsMaster())


class MCb(CallbackData, prefix="mst"):
    a: str                     # p (tanlash) | ok | no
    i: int = 0


class MasterFlow(StatesGroup):
    take = State()             # mahsulot nomi (olish)
    qty = State()              # miqdor
    stock = State()            # mahsulot nomi (qoldiq)


# ---------------- matnni tushunish ----------------
_NUM = re.compile(r"(\d+(?:[.,]\d+)?)")
_UNITS = r"(?:ta|tа|dona|донa|дона|шт\.?|штук[аи]?|та|kg|кг|metr|метр|m|м|pachka|пачка|qop|қоп|karobka|коробка)"
_UNIT_AFTER = re.compile(rf"\s*{_UNITS}(?!\w)", re.IGNORECASE)
_SIZE = re.compile(r"\s*-?\s*(?:lik|li|лик|ли)(?!\w)", re.IGNORECASE)
_CODE = re.compile(r"(?<!\w)(?:ef|эф|f|ф|ji|джи|g|г|jey|джей|j|ж)[\s-]*(?:\d{1,2}[\s-]*)?$", re.IGNORECASE)
_VERBS = re.compile(r"\b(oldim|oldik|olindi|oldi|olaman|olay|kerak|bering|beringlar|berasizmi|olib\s+ketdim|"
                    r"ishlatildi|ishlatdim|ishlatdik|ishlataman|sarfladim|sarflandi|sarfladik|qo'ydim|qoydim|"
                    r"o'rnatdim|ornatdim|ketdi|kerakli|ишлатилди|ишлатдим|сарфладим|қўйдим|ўрнатдим|"
                    r"использовал|использовали|израсходовал|поставил|установил|ушло|"
                    r"олдим|олдик|олинди|керак|беринг|взял|взяла|взяли|возьму|нужно|нужен|нужна|дайте|"
                    r"iltimos|илтимос|пожалуйста|mana|мана)\b", re.IGNORECASE)


_STOCK_WORDS = re.compile(r"\b(qoldi\w*|nechta|qancha|bormi|qolgan|қолди\w*|нечта|қанча|борми|қолган|остат\w*|"
                          r"остал\w*|сколько|есть\s+ли)\b|\?", re.IGNORECASE)


def parse_take(text: str) -> Optional[Tuple[float, str]]:
    """«2 ta petlya oldim» / «petlya 2 dona» / «взял 3 шт петли» -> (2.0, «petlya»). Son bo'lmasa None."""
    s = " ".join(str(text or "").split())
    nums = [m for m in _NUM.finditer(s) if not _SIZE.match(s, m.end()) and not _CODE.search(s[:m.start()])]
    if not nums:
        return None                                      # «16 lik ruchka», «ef 15 skoba» — o'lcham / kod, miqdor emas
    m = next((x for x in nums if _UNIT_AFTER.match(s, x.end())), nums[0])       # «ruchka 128 dan 2 ta» — 2
    qty = float(m.group(1).replace(",", "."))
    if qty <= 0:
        return None
    rest = (s[:m.start()] + " " + s[m.end():]).strip()
    rest = re.sub(rf"^\s*{_UNITS}\b", " ", rest, flags=re.IGNORECASE)
    rest = re.sub(rf"(^|\s){_UNITS}(\s|$)", " ", rest, flags=re.IGNORECASE)
    rest = _VERBS.sub(" ", rest)
    rest = " ".join(rest.strip(" .,!?:;-").split())
    return (qty, rest) if len(rest.replace(" ", "")) >= 2 else None


def _lang(t: Dict[str, str]) -> str:
    return t.get("lang_code", "uz")


def _qty(x: float) -> str:
    from app.utils.formatting import format_qty
    return format_qty(x)


def _pn(t: Dict[str, str], name: str) -> str:
    from app.services.i18n_names import localize_product_name
    return localize_product_name(name, _lang(t))


def _pu(t: Dict[str, str], unit: str) -> str:
    from app.services.i18n_names import localize_unit
    return localize_unit(unit, _lang(t))


async def _find(warehouse, query: str) -> List[Any]:
    """Katalogdan: aniq (uz / кирилл / рус) -> qism-so'z -> o'xshash. Product ro'yxati."""
    from app.services import product_clean as PQ
    catalog = await warehouse.catalog()
    by = {p.name: p for p in catalog}
    names = list(by)
    exact, hits = PQ.lookup(query, names)
    if exact:
        return [by[exact]]
    hits = hits[:MAX_HITS] or PQ.similar(query, names, limit=3)
    return [by[n] for n in hits if n in by]


async def _is_name(warehouse, text: str, number: float) -> bool:
    """Aytilgan raqam topilgan mahsulot nomida bormi."""
    try:
        hits = await _find(warehouse, text)
    except Exception:
        return False
    return len(hits) == 1 and _qty(number) in re.findall(r"\d+(?:[.,]\d+)?", hits[0].name)


def _kb(rows: List[List[InlineKeyboardButton]]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _card_kb(t: Dict[str, str]) -> InlineKeyboardMarkup:
    return _kb([[InlineKeyboardButton(text=t["m_btn_ok"], callback_data=MCb(a="ok").pack()),
                 InlineKeyboardButton(text=t["m_btn_no"], callback_data=MCb(a="no").pack())]])


def _qty_kb(t: Dict[str, str], stock: float) -> InlineKeyboardMarkup:
    cells = [InlineKeyboardButton(text=str(n), callback_data=MCb(a="q", i=n).pack())
             for n in (1, 2, 5, 10, 20, 50) if n <= float(stock or 0) + 1e-9]
    return _kb([r for r in (cells[:3], cells[3:]) if r]
               + [[InlineKeyboardButton(text=t["m_btn_no"], callback_data=MCb(a="no").pack())]])


def card_text(t: Dict[str, str], name: str, qty: float, unit: str) -> str:
    """Ultra-sodda karta: ism ham, narx ham yo'q."""
    return t["m_card"].format(product=escape(_pn(t, name)), qty=_qty(qty), unit=escape(_pu(t, unit)))


async def _offer(message: Message, t: Dict[str, str], state: FSMContext, warehouse, query: str,
                 qty: Optional[float]) -> None:
    """Mahsulotni topadi: bitta — miqdor so'raladi yoki karta; bir nechta — tanlash tugmalari."""
    try:
        hits = await _find(warehouse, query)
    except Exception:
        logger.exception("Usta: katalogni o'qib bo'lmadi")
        await message.answer(t["wh_save_error"])
        return
    if not hits:
        await state.set_state(MasterFlow.take)
        await message.answer(t["m_not_found"].format(query=escape(query)))
        return
    if len(hits) > 1:
        await state.set_state(MasterFlow.take)
        await state.update_data(cands=[p.name for p in hits], qty=qty)
        rows = [[InlineKeyboardButton(text=f"{_pn(t, p.name)} ({_qty(max(p.stock, 0))} {_pu(t, p.unit)})"[:60],
                                      callback_data=MCb(a="p", i=i).pack())] for i, p in enumerate(hits)]
        rows.append([InlineKeyboardButton(text=t["m_btn_no"], callback_data=MCb(a="no").pack())])
        await message.answer(t["m_pick"], reply_markup=_kb(rows))
        return
    await _chosen(message, t, state, hits[0], qty)


async def _chosen(message: Message, t: Dict[str, str], state: FSMContext, p, qty: Optional[float],
                  edit: bool = False) -> None:
    show = message.edit_text if edit else message.answer            # tugma bosildi — shu xabarda davom etadi
    await state.update_data(name=p.name, unit=p.unit, stock=p.stock, cands=None, op=undo.new_id())
    if qty is None:
        await state.set_state(MasterFlow.qty)
        await show(t["m_ask_qty"].format(product=escape(_pn(t, p.name)), stock=_qty(max(p.stock, 0)),
                                                   unit=escape(_pu(t, p.unit))),
                             reply_markup=_qty_kb(t, p.stock))
        return
    await state.set_state(None)
    await state.update_data(qty=qty)
    await show(card_text(t, p.name, qty, p.unit), reply_markup=_card_kb(t))


# ---------------- 3 ta tugma ----------------
@router.message(F.text.in_(all_texts("btn_m_take") | all_texts("btn_outflow")))
async def take_start(message: Message, t: Dict[str, str], state: FSMContext, warehouse=None,
                     user: Optional[User] = None) -> None:
    """➖ Chiqim: nomi yoziladi / aytiladi yoki ⚡ eng ko'p olinadigan tovar 1 bosishda (qoldig'i bilan)."""
    await state.clear()
    await state.set_state(MasterFlow.take)
    top: List[Any] = []
    if warehouse is not None and hasattr(warehouse, "top_products"):
        try:
            top = await warehouse.top_products("out", limit=TOP, user_id=user.id if user is not None else None)
        except Exception:
            logger.exception("Usta: tezkor tanlovni o'qib bo'lmadi")
    await state.update_data(cands=[p.name for p in top], qty=None)
    cells = [InlineKeyboardButton(text=f"{_pn(t, p.name)[:22]} ({_qty(p.stock)})", callback_data=MCb(a="p", i=i).pack())
             for i, p in enumerate(top)]
    rows = [cells[i:i + 2] for i in range(0, len(cells), 2)]
    rows.append([InlineKeyboardButton(text=t["m_btn_no"], callback_data=MCb(a="no").pack())])
    await message.answer(t["m_take_prompt"], reply_markup=_kb(rows))


@router.message(F.text.in_(all_texts("btn_m_stock") | all_texts("btn_deficit")))
async def stock_start(message: Message, t: Dict[str, str], state: FSMContext) -> None:
    await state.clear()
    await state.set_state(MasterFlow.stock)
    await message.answer(t["m_stock_prompt"])


@router.message(F.text.in_(all_texts("btn_old_mine")))
async def old_button(message: Message, t: Dict[str, str], user: User, state: FSMContext) -> None:
    """Telefonda qolgan eski tugma (bo'lim olib tashlangan): yangi klaviatura va qisqa yo'riqnoma."""
    await state.clear()
    await message.answer(t["m_help"], reply_markup=main_menu_kb(t, user.role, user.real_role))


# ---------------- holatlar ----------------
@router.message(StateFilter(MasterFlow.stock), F.text, ~F.text.startswith("/"))
async def stock_query(message: Message, t: Dict[str, str], state: FSMContext, warehouse) -> None:
    await _show_stock(message, t, warehouse, message.text or "")


async def _show_stock(message: Message, t: Dict[str, str], warehouse, query: str) -> None:
    query = " ".join(query.split())[:60]
    try:
        hits = await _find(warehouse, query)
    except Exception:
        logger.exception("Usta: katalogni o'qib bo'lmadi")
        await message.answer(t["wh_save_error"])
        return
    if not hits:
        await message.answer(t["m_not_found"].format(query=escape(query)))
        return
    lines = [t["m_stock_title"]]
    for p in hits:                                      # 💰 narx ko'rsatilmaydi
        lines.append(f"📦 {escape(_pn(t, p.name))} — <b>{_qty(max(p.stock, 0))}</b> {escape(_pu(t, p.unit))}")
    await message.answer("\n".join(lines))


@router.message(StateFilter(MasterFlow.take), F.text, ~F.text.startswith("/"))
async def take_query(message: Message, t: Dict[str, str], state: FSMContext, warehouse) -> None:
    text = " ".join((message.text or "").split())
    parsed = parse_take(text)
    if parsed and not _UNIT_AFTER.search(text) and await _is_name(warehouse, text, parsed[0]):
        parsed = None                                    # «Salaska 50» — 50 nomning o'zi, miqdor so'raladi
    query, qty = (parsed[1], parsed[0]) if parsed else (text[:60], None)
    await _offer(message, t, state, warehouse, query, qty)


@router.message(StateFilter(MasterFlow.qty), F.text, ~F.text.startswith("/"))
async def take_qty(message: Message, t: Dict[str, str], state: FSMContext) -> None:
    m = _NUM.search(message.text or "")
    qty = float(m.group(1).replace(",", ".")) if m else 0
    if qty <= 0:
        await message.answer(t["m_bad_qty"])
        return
    data = await state.get_data()
    if not data.get("name"):
        await state.clear()
        await message.answer(t["m_take_prompt"])
        return
    await state.set_state(None)
    await state.update_data(qty=qty)
    await message.answer(card_text(t, data["name"], qty, data["unit"]), reply_markup=_card_kb(t))


# ---------------- tugmalar ----------------
@router.callback_query(MCb.filter(F.a == "p"))
async def pick(callback: CallbackQuery, callback_data: MCb, t: Dict[str, str], state: FSMContext, warehouse) -> None:
    data = await state.get_data()
    cands = data.get("cands") or []
    if callback_data.i >= len(cands):
        await callback.answer(t["wh_expired"], show_alert=True)
        return
    p = await warehouse.product(cands[callback_data.i])
    if p is None:
        await callback.answer(t["wh_expired"], show_alert=True)
        return
    await callback.answer()
    await _chosen(callback.message, t, state, p, data.get("qty"), edit=True)


@router.callback_query(StateFilter(MasterFlow.qty), MCb.filter(F.a == "q"))
async def qty_chip(callback: CallbackQuery, callback_data: MCb, t: Dict[str, str], state: FSMContext) -> None:
    data = await state.get_data()
    if not data.get("name") or callback_data.i <= 0:
        await callback.answer(t["wh_expired"], show_alert=True)
        return
    await callback.answer()
    await state.set_state(None)
    await state.update_data(qty=float(callback_data.i))
    await callback.message.edit_text(card_text(t, data["name"], float(callback_data.i), data["unit"]),
                                     reply_markup=_card_kb(t))


@router.callback_query(MCb.filter(F.a == "no"))
async def cancel(callback: CallbackQuery, t: Dict[str, str], state: FSMContext) -> None:
    await state.clear()
    await callback.answer()
    await callback.message.edit_text(t["m_cancelled"])


@router.callback_query(MCb.filter(F.a == "ok"))
async def confirm(callback: CallbackQuery, t: Dict[str, str], user: User, state: FSMContext, warehouse,
                  settings: Settings, bot: Bot, repo=None, flows=None) -> None:
    from app.services.warehouse import OutflowItem
    data = await state.get_data()
    name, qty = data.get("name"), float(data.get("qty") or 0)
    if not name or qty <= 0:
        await callback.answer(t["wh_expired"], show_alert=True)
        return
    if not user.master_name:
        await callback.answer(t["m_not_linked"], show_alert=True)
        return
    if data.get("saving"):
        await callback.answer()
        return
    await state.update_data(saving=True)
    op = None
    try:
        p = await warehouse.product(name, force=True)
        if p is None:
            raise LookupError(name)
        if qty > p.stock + 1e-9:                                      # qoldiq manfiy bo'lmaydi
            await state.update_data(saving=False)
            await callback.answer()
            await callback.message.answer(t["m_no_stock"].format(product=escape(_pn(t, p.name)),
                                                                 stock=_qty(max(p.stock, 0)), unit=escape(_pu(t, p.unit))))
            return
        async with undo.operation(data.get("op") or undo.new_id(), "outflow", user.id) as op:
            await warehouse.save_outflow([OutflowItem(name=p.name, unit=p.unit, qty=qty, purpose=PURPOSE,
                                                      recipient=user.master_name, stock_before=p.stock)])
    except undo.Duplicate:
        await callback.answer()
        return
    except Exception:
        logger.exception("Usta chiqimini yozib bo'lmadi")
        await state.update_data(saving=False)
        await callback.answer()
        await callback.message.answer(t["wh_save_error"])
        return
    await state.clear()
    await callback.answer()
    await callback.message.edit_text(card_text(t, p.name, qty, p.unit) + "\n\n" + t["m_saved"],
                                     reply_markup=undo.with_undo(t, op, _kb([[go(t["wh_again_out"], "out"), go(t["wh_go_stock"], "stock")]])))
    if flows is not None:
        try:
            await flows.commit(datetime.now(settings.timezone).date())
        except Exception:
            logger.exception("flows_store ni yangilab bo'lmadi")
    try:
        if repo is not None:
            from app.handlers.warehouse import _send_low_alert
            await _send_low_alert(bot, repo, user, [p.name], warehouse)
    except Exception:
        logger.exception("Usta: qoldiq ogohlantirishini yuborib bo'lmadi")


# ---------------- erkin matn / ovoz ----------------
def _ai_on(ai_agent, user: Optional[User]) -> bool:
    """🤖 Usta uchun AI (USE_AI): faqat 📤 o'z chiqimi va 📦 qoldiq (narxsiz)."""
    from app.services.ai_agent import ai_allowed
    return bool(ai_agent is not None and getattr(ai_agent, "enabled", False) and user is not None
                and ai_allowed(user.role))


async def _ask_ai(message: Message, t: Dict[str, str], user: User, state: FSMContext, ai_agent, repo=None,
                  text: Optional[str] = None, audio: Optional[bytes] = None, voice: bool = False) -> bool:
    """AI javobi (kartalar ✅ bilan tasdiqlanadi). False — AI ishlamadi, oddiy tahlilchiga qaytiladi."""
    from app.handlers.fallback import Thinking, media_mime
    from app.handlers.ai_confirm import send_drafts, send_picks
    from app.services.ai_agent import AgentCooldown
    try:
        async with Thinking(message, t) as thinking:
            reply = await ai_agent.ask(user.id, user.role, t.get("lang_code", "uz"),
                                       text=text if text is not None else (message.text or ""),
                                       audio=audio, name=user.full_name, on_wait=thinking.waiting,
                                       master_name=user.master_name or "", audio_mime=media_mime(message),
                                       voice=voice)
    except AgentCooldown:
        await message.answer(t["ai_wait"])
        return True
    except Exception:
        logger.exception("Usta: AI javob bermadi — oddiy tahlilchi ishlatiladi")
        return False
    await state.clear()
    if getattr(reply, "guide", False):              # 🎤 ovozda «Nima deya olaman?»
        await send_guide(message, t, user.role, ai_agent)
    elif getattr(reply, "card", ""):                # 📦 mahsulot kartasi (Usta — narxsiz)
        from app.handlers.product_info import send_card
        await send_card(message, t, user, reply.card, ai_agent._wh)
    elif reply.text and reply.text != "…":
        body, markup = await pages.fit(user.id, reply.text)
        await message.answer(body, reply_markup=markup)
    if getattr(reply, "batch", None) is not None:  # 📦 2+ mahsulot — BITTA karta
        from app.handlers.move_batch import send_batch
        await send_batch(message, t, reply.batch, ai_agent._wh)
    if reply.drafts:                               # ✍️ yozish faqat ✅ Tasdiqlash dan keyin (2+ — 📦 hammasini)
        await send_drafts(message, t, reply.drafts)
    if reply.picks:
        await send_picks(message, t, user.id, reply.picks)
    return True


@router.message(F.voice | F.audio)
async def voice(message: Message, t: Dict[str, str], state: FSMContext, warehouse, ai_agent=None,
                user: Optional[User] = None, repo=None) -> None:
    """🎙 Usta: ovoz / audio baytlari TO'G'RIDAN-TO'G'RI AI ga (alohida transkripsiya va «Eshitdim» yo'q)."""
    if not _ai_on(ai_agent, user):
        await message.answer(t["m_voice_fail"])
        return
    from app.handlers.fallback import fetch_audio
    data = await fetch_audio(message, t)
    if data is None:
        return
    if not await _ask_ai(message, t, user, state, ai_agent, repo, text="", audio=data, voice=True):
        await message.answer(t["m_voice_fail"])


@router.message(F.text, ~F.text.startswith("/"))
async def free_text(message: Message, t: Dict[str, str], state: FSMContext, warehouse, ai_agent=None,
                    user: Optional[User] = None, repo=None) -> None:
    from app.services.ai_agent import is_trivial
    text = message.text or ""
    if voice_guide.is_guide_request(text) and user is not None:      # 🎤 «Nima deya olaman?» — API siz
        await state.clear()
        await send_guide(message, t, user.role, ai_agent)
        return
    if (_ai_on(ai_agent, user) and not is_trivial(text) and parse_take(text) is None
            and await _ask_ai(message, t, user, state, ai_agent, repo)):
        return                                   # 🤖 savol / buyruq — AI; «2 ta petlya oldim» — darhol karta (0 token)
    await _free_text(message, t, state, warehouse, text)


async def _free_text(message: Message, t: Dict[str, str], state: FSMContext, warehouse, text: str) -> None:
    await state.clear()
    parsed = parse_take(text)
    if parsed is not None:                       # «2 ta petlya oldim» -> karta
        await _offer(message, t, state, warehouse, parsed[1], parsed[0])
        return
    query = " ".join(_VERBS.sub(" ", _STOCK_WORDS.sub(" ", text)).split())[:60]
    topic = voice_guide.detect_topic(text)
    if len(query.replace(" ", "")) >= 2 and (not topic or "find" in topic):      # son yo'q — qoldiq so'ralgan
        await _show_stock(message, t, warehouse, query)
        return
    # 🤔 «petlya oldim» (nechta?) yoki ustaga tegishli bo'lmagan buyruq — qanday aytish kerakligi (2–3 qator).
    # AI o'chiq bo'lsa ham bu qoliplar ustaga ishlaydi, shuning uchun «AI o'chiq» ogohlantirishi qo'shilmaydi
    await message.answer(voice_guide.hint_text(t, Role.MASTER, text) or t["m_help"])


@router.message(~F.text)
async def other(message: Message, t: Dict[str, str], user: User) -> None:
    await message.answer(t["m_help"], reply_markup=main_menu_kb(t, user.role, user.real_role))
