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
from app.handlers.ai_confirm import send_drafts, send_picks
from app.services import money_input
from app.handlers.ai_lists import dashboard_kb, more_kb
from app.services import ai_lists
from app.models import User
from app.locales.texts import get_texts
from app.services.ai_agent import AgentBusy, AgentCooldown, AgentDenied, ai_allowed, is_trivial
from app.services.lang_switch import detect as detect_language_switch
from app.services.categories import label as cat_label
from app.services.i18n_names import contains_any, exact_any, fuzzy_any, pn, pu
from app.services.search import exact_match, normalize, search_products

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
    from aiogram.types import MenuButtonWebApp, WebAppInfo
    from app.keyboards.webapp import dashboard_url, webapp_enabled
    from app.services.webapp_menu import MENU_TEXT
    if not webapp_enabled():
        await message.answer(t["ai_dash_off"])
        return False
    url = dashboard_url(t.get("lang_code", "uz"))
    try:
        await message.bot.set_chat_menu_button(chat_id=message.chat.id, menu_button=MenuButtonWebApp(
            text=MENU_TEXT, web_app=WebAppInfo(url=url)))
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
    s = f"{round(float(x or 0), 2):,.2f}".rstrip("0").rstrip(".")
    return s.replace(",", " ")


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
    exact = exact_match(query, names) or exact_any(query, names)       # uz / кирилл / рус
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
    # bir nechta mahsulot: har bir karta alohida xabar — ixcham [📥] [📤] [✏️] [💰] [⚖️] qaysi tovarga tegishli aniq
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


async def hear(message: Message, t: dict[str, str], ai_agent) -> tuple[Optional[bytes], str]:
    """🎙 Yuklab olish + transkript. Transkript darhol «🎙 Eshitdim: «…»» bo'lib chiqadi (hamma AI rollari).
    -> (audio baytlari, transkript). Fayl katta bo'lsa — (None, "") va «ai_media_big»."""
    data = await _download(message)
    if data is None:
        await message.answer(t["ai_media_big"])
        return None, ""
    text = ""
    try:
        text = await ai_agent.transcribe(data, media_mime(message), t.get("lang_code", "uz"))
    except Exception:
        logger.exception("Ovozni matnga o'girib bo'lmadi")
    if text:
        await message.answer(t["ai_heard"].format(text=escape(text)))
    return data, text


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
    transcript = ""
    try:
        if is_audio(message):
            audio, transcript = await hear(message, t, ai_agent)
            if audio is None:
                return
            if transcript:
                audio = None                       # agent aynan ko'rsatilgan matn bo'yicha ishlaydi (xotirada ham)
        elif message.photo:
            image = await _download(message)
            if image is None:
                await message.answer(t["ai_media_big"])
                return
        async with Thinking(message, t) as thinking:
            reply = await ai_agent.ask(user.id, user.role, t.get("lang_code", "uz"),
                                       text=transcript or message.text or message.caption or "", audio=audio,
                                       image=image, name=user.full_name, on_wait=thinking.waiting,
                                       audio_mime=media_mime(message), voice=bool(transcript))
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
    markup = None
    query = " ".join((message.text or "").split())[:60]
    if (user.role in ACTION_ROLES and query and not _looks_like_question(query) and len(query.split()) <= 4
            and state is not None and not reply.drafts):
        # nom kabi qisqa matn katalogda topilmadi: AI javobi + «➕ ... ni omborga qo'shish»
        await state.update_data(lookup_q=query)
        markup = wkb.lookup_add_kb(t, query)
    if reply.new_lang and reply.new_lang != t.get("lang_code"):
        await _switch_language(message, user, reply.new_lang, repo)          # 🎙 «Tilni rus tiliga o'zgartir»
        t = get_texts(reply.new_lang)
        if not reply.drafts:
            return
    elif reply.dashboard and not reply.drafts and not reply.files and reply.list is None:
        await launch_dashboard(message, t, user)       # 📊 faqat bitta ixcham xabar + tugma
        return
    else:
        if markup is None and reply.analytic and not reply.list_paged:
            # 📊 Jonli Dashboard + 📄 Batafsil (to'liq ro'yxat bo'lsa)
            if reply.list is not None:
                ai_lists.store(user.id, reply.list)
                markup = more_kb(t, dashboard=ai_dashboard_allowed(user.role))
            elif ai_dashboard_allowed(user.role):
                markup = dashboard_kb(t)
        await message.answer(reply.text, reply_markup=markup)
    if reply.list is not None and reply.list_paged:
        ai_lists.store(user.id, reply.list)        # uzun ro'yxat: sahifalab + PDF / CSV
        await message.answer(ai_lists.page_text(reply.list, 0), reply_markup=ai_lists.pager_kb(t, reply.list, 0))
    for data, name in reply.files:                 # 📄 PDF / 📊 CSV — darhol fayl
        await message.answer_document(BufferedInputFile(data, filename=name),
                                      caption=t["ai_file_caption"].format(name=name))
    if reply.dashboard:
        await launch_dashboard(message, t, user)
    if reply.drafts:                               # ✍️ yozish faqat tasdiqlangandan keyin (2+ — 📦 hammasini)
        await send_drafts(message, t, reply.drafts)
    if getattr(reply, "picks", None):              # 👆 «Petlya 10 chiqim» — kimga? (1 bosish)
        await send_picks(message, t, user.id, reply.picks)
    for ask in reply.money_asks[:1]:               # 💵 «000 qo'shilsinmi?» (qisqa / noaniq summa)
        await money_input.ask(message, t, None, money_input.MoneyParse(money_input.ASK, ask["amount"], ask["raw"]),
                              "ai_tool", extra=ask, uid=user.id)


def ai_dashboard_allowed(role) -> bool:
    from app.services.webapp_menu import DASHBOARD_ROLES
    return role in DASHBOARD_ROLES


@router.message()
async def unknown_message(message: Message, t: dict[str, str], user: User | None = None,
                          state: Optional[FSMContext] = None, warehouse=None, ai_agent=None, repo=None) -> None:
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
    logger.info("Handler topilmadi: user_id=%s role=%s text=%r",
                user.id, user.role.value if user.role else None, message.text)
    await message.answer(t["unknown_command"], reply_markup=main_menu_kb(t, user.role, user.real_role))


async def _resume_ai_tool(message, t, state, amount, user=None, ai_agent=None, extra=None, **kw):
    """✅/🔹 dan keyin: vosita summa tasdiqlangan holda qayta ishga tushadi va qoralama kartasi yuboriladi."""
    from app.services.ai_agent import Ctx
    ask = extra or {}
    if ai_agent is None or not ask.get("tool"):
        await message.answer(t["ai_error"])
        return
    args = dict(ask["args"])
    args[ask["param"]] = int(amount)
    ctx = Ctx(user.id, user.role, t.get("lang_code", "uz"), user.full_name)
    ctx.money_ok = True
    res = await ai_agent.run_tool(ask["tool"], args, ctx)
    if ctx.drafts:
        await send_drafts(message, t, ctx.drafts)
    elif ctx.picks:
        await send_picks(message, t, user.id, ctx.picks)
    else:
        await message.answer(str(res.get("message") or t["ai_fail_generic"]) if isinstance(res, dict) else t["ai_fail_generic"])


money_input.register("ai_tool", _resume_ai_tool)
