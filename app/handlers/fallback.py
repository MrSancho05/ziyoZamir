import asyncio
import logging
import re
from app.services.textfix import esc as escape
from io import BytesIO
from typing import List, Optional

from aiogram import Router
from aiogram.enums import ChatAction
from aiogram.fsm.context import FSMContext
from aiogram.types import BufferedInputFile, CallbackQuery, Message

from app.core.permissions import Role
from app.keyboards import warehouse as wkb
from app.keyboards.reply import main_menu_kb
from app.handlers.ai_confirm import purchase_reply, send_drafts, send_picks
from app.handlers.ai_lists import dashboard_kb, more_kb
from app.handlers.roles import send_guide
from app.services import ai_lists, voice_guide
from app.models import User
from app.locales.texts import get_texts
from app.services.ai_agent import AgentBusy, AgentCooldown, AgentDenied, ai_allowed, is_trivial
from app.services.lang_switch import detect as detect_language_switch
from app.services.categories import label as cat_label
from app.services.i18n_names import pn, pu
from app.services import product_clean as PQ

logger = logging.getLogger(__name__)
router = Router(name="fallback")

LOOKUP_ROLES = (Role.STOREKEEPER, Role.ADMIN, Role.BOSS)
ACTION_ROLES = (Role.STOREKEEPER, Role.ADMIN)          # 📥 / 📤 / ✏️ tugmalari faqat shularga
MAX_SHOWN = 5
MAX_MEDIA = 15 * 1024 * 1024                          # Gemini ga inline yuboriladigan fayl chegarasi
_QUESTION_WORDS = {"qancha", "nechta", "qaysi", "qanday", "nima", "nimaga", "qachon", "kim", "qayerda", "nega",
                   "yordam", "help", "помощь", "помоги", "ishlataman",
                   "сколько", "какие", "какой", "какая", "как", "почему", "когда", "что", "кто", "где"}


# 📊 «Jonli dashboardni och», «Dashboard ochilsin», «Grafiklarni ko'rsat», «Открой дашборд» — API siz, darhol
_DASH_WORD = re.compile(r"(dashboard|dashbord|дашборд|дэшборд|grafik|график|jonli\s+panel)", re.IGNORECASE)
_DASH_VERB = re.compile(r"(och|ko['‘’`ʻ]?rsat|chiqar|ber\b|kerak|оч|кўрсат|открой|открыть|покажи|показать|запусти|open|show)",
                        re.IGNORECASE)


def dashboard_intent(text: str) -> bool:
    """«Dashboardni och», «Grafiklarni ko'rsat», «Открой дашборд» va 1–2 so'zli «Dashboard» / «Jonli panel»."""
    s = str(text or "").strip()
    if not s or len(s.split()) > 7 or not _DASH_WORD.search(s):
        return False
    return len(s.split()) <= 2 or bool(_DASH_VERB.search(s))


async def launch_dashboard(message: Message, t: dict[str, str], user: User) -> bool:
    """Bitta ixcham xabar + [📊 Jonli Dashboardni ochish] (WebApp) va chat «Menu» tugmasi ham Dashboard.
    Telegram Mini App ni bot o'zi ocha olmaydi — 1 ta bosish kerak."""
    from app.keyboards.webapp import webapp_enabled
    from app.services.webapp_menu import menu_button_for
    if not ai_dashboard_allowed(getattr(user, "role", None)):      # 🔒 Dashboard — faqat Boss va Admin
        await message.answer(t["no_permission"])
        return False
    if not webapp_enabled():
        await message.answer(t["ai_dash_off"])
        return False
    try:                                   # 🔄 har safar JORIY manzil bilan (eski tunnel URL qolib ketmasin)
        await message.bot.set_chat_menu_button(chat_id=message.chat.id, menu_button=menu_button_for(
            getattr(user, "role", None), t.get("lang_code", "uz")))
    except Exception:
        logger.debug("Menu tugmasini o'rnatib bo'lmadi", exc_info=True)
    await message.answer(t["ai_dash_card"], reply_markup=dashboard_kb(t))
    return True


class Thinking:
    """🧠 «Tahlil qilyapman...» pufagi: har 2.5 soniyada bosqich almashadi (🔍 -> ⚙️ -> ✍️) va «yozmoqda…»
    holati yangilanadi. Navbatda kutilsa — «⏳ Murakkab so'rov chuqur tahlil qilinmoqda...». Javob kelganda
    o'chiriladi. Hech qachon limit / tarif haqida yozilmaydi."""
    STAGES = ("ai_think_1", "ai_think_2", "ai_think_3", "ai_think_4")
    TICK = 2.5

    def __init__(self, message: Message, t: dict[str, str]) -> None:
        self._m, self._t = message, t
        self._bubble: Optional[Message] = None
        self._task: Optional[asyncio.Task] = None
        self._stage = 0
        self._waiting = False

    async def __aenter__(self) -> "Thinking":
        try:
            self._bubble = await self._m.answer(self._t[self.STAGES[0]])
        except Exception:
            self._bubble = None
        self._task = asyncio.create_task(self._loop())
        return self

    async def _edit(self, key: str) -> None:
        if self._bubble is None:
            return
        try:
            await self._bubble.edit_text(self._t[key])
        except Exception:
            pass

    async def _loop(self) -> None:
        while True:
            try:
                await self._m.bot.send_chat_action(self._m.chat.id, ChatAction.TYPING)
            except Exception:
                pass
            await asyncio.sleep(self.TICK)
            if self._waiting:
                continue
            if self._stage < len(self.STAGES) - 1:
                self._stage += 1
                await self._edit(self.STAGES[self._stage])

    async def waiting(self, attempt: int = 0) -> None:
        """AI navbatda (ikkala model ham vaqtincha band)."""
        if not self._waiting:
            self._waiting = True
            await self._edit("ai_think_queue")

    async def __aexit__(self, *exc) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except BaseException:
                pass
        if self._bubble is not None:
            try:
                await self._bubble.delete()
            except Exception:
                pass


def _n(x: float) -> str:
    from app.utils.formatting import format_qty
    return format_qty(x or 0, " ", 2)


@router.callback_query()
async def denied(callback: CallbackQuery, t: dict[str, str]) -> None:
    """Hech bir handler olmagan (odatda ruxsat yetmagan) tugma bosilsa."""
    await callback.answer(t["no_permission"], show_alert=True)


def _looks_like_question(text: str) -> bool:
    """Savol yoki gap (mahsulot nomi emas): AI yordamchiga."""
    words = re.findall(r"\w+", text.casefold())
    return "?" in text or len(words) >= 5 or any(w in _QUESTION_WORDS for w in words)


async def _lookup(message: Message, t: dict[str, str], user: User, state: FSMContext, warehouse) -> str:
    """🔎 AI o'chiq bo'lganda erkin matn: FAQAT aniq mahsulot nomi (uz / кирилл / рус) — kartasi ko'rsatiladi.
    Qism-so'z / o'xshash qidiruv faqat mahsulot tanlash jarayonida (📥 / 📤 → 🔎 Qidirish) ishlaydi — umumiy
    gaplar mahsulot ro'yxatiga aylanib ketmaydi. Natija: "shown" — javob berildi; "" — mos nom yo'q."""
    query = " ".join((message.text or "").split())[:60]
    if len(query.replace(" ", "")) < 2 or query.startswith("/") or _looks_like_question(query):
        return ""
    try:
        catalog = await warehouse.catalog()
    except Exception:
        logger.exception("Erkin qidiruv: katalogni o'qib bo'lmadi")
        return ""
    names = [p.name for p in catalog]
    exact = PQ.exact(query, names)                                     # uz / кирилл / рус, «-dan», «mahsuloti»
    if not exact:
        return ""
    hits: List[str] = [exact]
    actions = user.role in ACTION_ROLES
    by_name = {p.name: p for p in catalog}
    lang = t.get("lang_code", "uz")
    cards = []
    for name in hits:
        p = by_name[name]
        low = " ⚠️" if p.is_low else ""
        cards.append(t["wh_lookup_card"].format(
            name=pn(t, p.name), cat=escape(cat_label(p.category, lang) if p.category else "—"),
            stock=_n(p.stock), unit=pu(t, p.unit), min=_n(p.min_stock), price=_n(p.avg_price), low=low))
    head = t["wh_lookup_found"].format(text=escape(query), n=len(hits))
    if not actions:                                    # boss: bitta xabar, tugmasiz
        await message.answer(head + "\n\n" + "\n\n".join(cards))
        return "shown"
    await state.clear()
    await state.update_data(lookup=hits)
    if len(cards) == 1:
        await message.answer(head + "\n\n" + cards[0], reply_markup=wkb.lookup_kb(t, 0))
        return "shown"
    # bir nechta mahsulot: har bir karta alohida xabar — tugmalari qaysi tovarga tegishli aniq
    await message.answer(head)
    for i, card in enumerate(cards):
        await message.answer(card, reply_markup=wkb.lookup_kb(t, i))
    return "shown"


def _media(message: Message):
    """🎙 ovoz (o'zi yozgan yoki forward qilingan), 🎵 audio fayl yoki 🖼 rasm."""
    return (message.voice or getattr(message, "audio", None)
            or (message.photo[-1] if getattr(message, "photo", None) else None))


def media_mime(message: Message) -> str:
    audio = getattr(message, "audio", None)
    if message.voice is None and audio is not None:
        return getattr(audio, "mime_type", None) or "audio/mpeg"
    return getattr(message.voice, "mime_type", None) or "audio/ogg"


def is_audio(message: Message) -> bool:
    return bool(message.voice or getattr(message, "audio", None))


async def _download(message: Message) -> Optional[bytes]:
    media = _media(message)
    if media is None or (getattr(media, "file_size", 0) or 0) > MAX_MEDIA:
        return None
    buf = BytesIO()
    await message.bot.download(media, destination=buf)
    return buf.getvalue()


async def fetch_audio(message: Message, t: dict[str, str]) -> Optional[bytes]:
    """🎙 Ovoz / audio baytlari (Gemini ga to'g'ridan-to'g'ri). Hech qanday «Eshitdim» xabari yo'q.
    Fayl juda katta bo'lsa — None va «ai_media_big»."""
    data = await _download(message)
    if data is None:
        await message.answer(t["ai_media_big"])
    return data


async def _switch_language(message: Message, user: User, code: str, repo) -> None:
    """🌐 Til darhol almashtiriladi (SQLite) va menyu yangi tilda yuboriladi."""
    if repo is not None:
        await repo.set_lang(user.id, code)
    nt = get_texts(code)
    await message.answer(nt["lang_changed"], reply_markup=main_menu_kb(nt, user.role, user.real_role))


async def _ask_ai(message: Message, t: dict[str, str], user: User, state: Optional[FSMContext], ai_agent,
                  repo=None) -> None:
    """🤖 AI yordamchi: matn / ovoz / rasm. Javob kelguncha 🧠 jonli «tahlil» pufagi ko'rsatiladi."""
    audio = image = None
    try:
        if is_audio(message):                      # 🎙 baytlar to'g'ridan-to'g'ri Gemini ga (bitta chaqiruv)
            audio = await fetch_audio(message, t)
            if audio is None:
                return
        elif message.photo:
            image = await _download(message)
            if image is None:
                await message.answer(t["ai_media_big"])
                return
        async with Thinking(message, t) as thinking:
            reply = await ai_agent.ask(user.id, user.role, t.get("lang_code", "uz"),
                                       text=message.text or message.caption or "", audio=audio,
                                       image=image, name=user.full_name, on_wait=thinking.waiting,
                                       audio_mime=media_mime(message), voice=audio is not None)
    except AgentDenied:
        await message.answer(t["unknown_command"], reply_markup=main_menu_kb(t, user.role, user.real_role))
        return
    except AgentCooldown:
        await message.answer(t["ai_wait"])
        return
    except AgentBusy:
        await message.answer(t["ai_busy"])
        return
    except Exception:
        logger.exception("AI yordamchi xatosi")
        await message.answer(t["ai_error"])
        return
    if getattr(reply, "report", None):             # 📊 to'lov hisoboti — filtr tugmalari bilan karta
        from app.handlers import pay_report
        await pay_report.show(message, t, user, reply.report, ai_agent._debts, ai_agent._wh)
        if not reply.drafts and getattr(reply, "batch", None) is None:
            return
    if getattr(reply, "guide", False):             # 🎤 ovozda «Nima deya olaman?»
        await send_guide(message, t, user.role, ai_agent)
        if not reply.drafts and getattr(reply, "batch", None) is None:
            return
        reply.text = ""
    markup = None
    missing = getattr(reply, "missing_product", "")
    if missing and user.role in ACTION_ROLES and state is not None:
        # 📦 FAQAT ombor so'rovi (qoldiq / kirim / chiqim) bo'lib, tovar katalogda yo'q bo'lsa. Ishchi, maosh,
        # davomat, dam kuni, hisobot va umumiy savollarda bu tugma hech qachon chiqmaydi
        await state.update_data(lookup_q=missing)
        markup = wkb.lookup_add_kb(t, missing)
    if reply.new_lang and reply.new_lang != t.get("lang_code"):
        await _switch_language(message, user, reply.new_lang, repo)          # 🎙 «Tilni rus tiliga o'zgartir»
        t = get_texts(reply.new_lang)
        if not reply.drafts and getattr(reply, "batch", None) is None:
            return
    elif reply.dashboard and not reply.drafts and not reply.files and reply.list is None:
        await launch_dashboard(message, t, user)       # 📊 faqat bitta ixcham xabar + tugma
        return
    else:
        if markup is None and reply.analytic and not reply.list_paged:
            # 📊 Jonli Dashboard + 📄 Batafsil (to'liq ro'yxat bo'lsa)
            if reply.list is not None:
                key = await ai_lists.remember(user.id, reply.list, t.get("lang_code", "uz"))
                markup = more_kb(t, dashboard=ai_dashboard_allowed(user.role), key=key)
            elif ai_dashboard_allowed(user.role):
                markup = dashboard_kb(t)
        if reply.text or markup is not None:       # karta tayyor bo'lsa — ortiqcha matn yo'q
            await message.answer(reply.text or t["ai_draft_hint"], reply_markup=markup)
    if reply.list is not None and reply.list_paged:
        await ai_lists.remember(user.id, reply.list, t.get("lang_code", "uz"))   # sahifalab + PDF / CSV
        await message.answer(ai_lists.page_text(reply.list, 0), reply_markup=ai_lists.pager_kb(t, reply.list, 0))
    for data, name in reply.files:                 # 📄 PDF / 📊 CSV — darhol fayl
        await message.answer_document(BufferedInputFile(data, filename=name),
                                      caption=t["ai_file_caption"].format(name=name))
    if reply.dashboard:
        await launch_dashboard(message, t, user)
    if getattr(reply, "batch", None) is not None:  # 📦 2+ mahsulot — BITTA karta
        from app.handlers.move_batch import send_batch
        await send_batch(message, t, reply.batch, ai_agent._wh)
    if reply.drafts:                               # ✍️ yozish faqat tasdiqlangandan keyin (2+ — 📦 hammasini)
        await send_drafts(message, t, reply.drafts)
    if getattr(reply, "picks", None):              # 👆 «Petlya 10 chiqim» — kimga? (1 bosish)
        await send_picks(message, t, user.id, reply.picks)


def ai_dashboard_allowed(role) -> bool:
    from app.services.webapp_menu import DASHBOARD_ROLES
    return role in DASHBOARD_ROLES


@router.message()
async def unknown_message(message: Message, t: dict[str, str], user: User | None = None,
                          state: Optional[FSMContext] = None, warehouse=None, ai_agent=None, repo=None,
                          debts=None) -> None:
    """Hech bir handler mos kelmasa.

    Faol jarayon (FSM holati) bo'lmasa:
    - mahsulot nomi (aniq / qism-so'z) — sklad / admin / boss uchun darhol mahsulot kartasi;
    - savol, gap, xato yozilgan nom, ovozli xabar, rasm — 🤖 AI yordamchi (USE_AI: Admin, Boss, Sklad, Usta — GEMINI_API_KEY bo'lsa).
    Qolganlarga: tushuntirib, menyuni hozirgi rolga moslab yangilaymiz."""
    if user is None:
        return
    in_flow = state is not None and await state.get_state() is not None
    if message.text and not in_flow:
        code = detect_language_switch(message.text)        # «Tilni rus tiliga o'zgartir» — API siz, hamma uchun
        if code:
            await _switch_language(message, user, code, repo)
            return
        if voice_guide.is_guide_request(message.text) and voice_guide.guide_for(user.role) is not None:
            await send_guide(message, t, user.role, ai_agent)    # 🎤 «Nima deya olaman?» — API siz
            return
        # 🏪 / 💵 ochiq kirim / xarid kartasiga javob («Mobaksga o'zgartir», «naqdga olingan», do'kon nomi) — 0 token
        if not message.text.startswith("/") and await purchase_reply(message, t, user, ai_agent, debts, warehouse):
            return
    # 🤖 FAQAT faol roli Admin bo'lganda (🎭 boshqa rolni sinayotgan admin va boshqa rollar — 0 token)
    ai_on = bool(ai_agent is not None and getattr(ai_agent, "enabled", False) and not in_flow
                 and ai_allowed(user.role))
    if ai_on and (is_audio(message) or message.photo):
        await _ask_ai(message, t, user, state, ai_agent, repo)
        return
    if ai_on and message.text and is_trivial(message.text):
        ai_on = False                              # «+», «.», «ok», emoji — API chaqirilmaydi
    if (message.text and not in_flow and ai_dashboard_allowed(user.role)
            and dashboard_intent(message.text)):
        await launch_dashboard(message, t, user)        # 📊 «Dashboard ochilsin» — 0 token, darhol
        return
    if message.text and not message.text.startswith("/"):
        if ai_on:
            # 🤖 HAR QANDAY erkin matn — avval AI: niyat aniqlanadi (hisobot, qarz, to'lovlar tarixi, kirim /
            # chiqim, savol). Mahsulot ro'yxati to'kilmaydi — AI faqat eng mos 3–5 tasini ko'rsatadi.
            await _ask_ai(message, t, user, state, ai_agent, repo)
            return
        if user.role in LOOKUP_ROLES and warehouse is not None and state is not None:
            if await _lookup(message, t, user, state, warehouse) == "shown":       # AI siz: faqat aniq nom
                return
    hint = ""
    if message.text and not in_flow and not message.text.startswith("/"):
        # 🤔 tushunilmadi: rolga xos, tanlangan tildagi 2–3 qatorli yo'riqnoma (Ishchida ovozli buyruqlar yo'q)
        hint = voice_guide.hint_text(t, user.role, message.text, bool(getattr(ai_agent, "enabled", False)))
    logger.info("Handler topilmadi: user_id=%s role=%s text=%r",
                user.id, user.role.value if user.role else None, message.text)
    await message.answer(hint or t["unknown_command"], reply_markup=main_menu_kb(t, user.role, user.real_role))
