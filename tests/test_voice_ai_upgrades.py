"""v32 🎙 Ovozli agent yangilanishlari — 6 ta guruh + rol bo'yicha «tugma -> ovoz» qamrovi.

1) 🎙 Ovoz TO'G'RIDAN-TO'G'RI Gemini ga (bitta chaqiruv, «Eshitdim» yo'q); xotirada ixcham niyat (vosita + argumentlar).
2) 🔓 Ovoz ochiq FSM jarayonini bekor qilib agentga boradi; 🎵 audio fayllar; ⏱ 1 s / 35 s; xato — darhol qayta.
3) ⚡ 1–4 so'zli buyruqlar: deterministik [HINT], oxirgi do'kon, 👆 oluvchi tanlash, og'zaki summalar «000?».
4) 📦 «✅ Hammasini tasdiqlash (N ta)» — ketma-ket, KIND_PERMISSION bilan, ikki marta yozilmaydi.
5) 👔 Boss do'kon / qarz CRUD vositalari (MANAGE_DEBTS) va 🔕 ovozdagi «bossga yuborma» kodda majburiy.
6) 📦 mahsulot ma'lumotlari, 🏷 kategoriya, 👥 xodimlar (faqat Admin) — qoralama + bajarish.
7) 📊 Har bir rol (Ishchidan tashqari) tugmalarining 100% ovoz qamrovi.

Tarmoq yo'q: Gemini — skriptli soxta klient, Telegram — soxta xabar / bot. `python tests/test_voice_ai_upgrades.py .`"""
import asyncio
import logging
import sys
import unittest
from datetime import date
from types import SimpleNamespace
from zoneinfo import ZoneInfo

REPO = sys.argv[1] if len(sys.argv) > 1 and __import__("os").path.isdir(sys.argv[1] + "/app") else "."
sys.path.insert(0, REPO)
import app.handlers  # noqa: E402,F401
from aiogram.dispatcher.event.bases import SkipHandler  # noqa: E402
from google.genai import types  # noqa: E402

from app.core.permissions import Role  # noqa: E402
from app.handlers import ai_confirm, fallback, master, voice  # noqa: E402
from app.keyboards.callbacks import AiBatchCb, AiCb, AiPickCb  # noqa: E402
from app.keyboards.reply import all_menu_keys  # noqa: E402
from app.locales.texts import get_texts  # noqa: E402
from app.models import STATUS_PENDING  # noqa: E402
from app.services import ai_agent as AA  # noqa: E402
from app.services import money_input  # noqa: E402
from app.services.drafts import DraftStore  # noqa: E402
from app.services.warehouse import Product  # noqa: E402

logging.disable(logging.CRITICAL)
TZ = ZoneInfo("Asia/Tashkent")
T = get_texts("uz")
MASTER_NAME = "Самад Уста"


def run(coro):
    return asyncio.get_event_loop().run_until_complete(coro)


# ============================== soxta servislar ==============================
def product(name, stock=40.0, unit="шт", cat="Фурнитура", mn=10.0, pack=1.0):
    return Product(name=name, category=cat, unit=unit, pack=pack, stock=stock, avg_price=5000.0, min_stock=mn,
                   status="", row=2, value=stock * 5000.0)


class FakeWarehouse:
    KNOWN = {"supplier": ["Akfa Plust", "Ideal Furnitura"], "recipient": [MASTER_NAME, "Самад Ака", "Олим Уста"]}

    def __init__(self):
        self.items = [product("Петля Blum"), product("Кромка ПВХ 22мм", unit="рулон"), product("Винт 4x16")]
        self.cats = ["Фурнитура", "Кромка ПВХ", "Бўёқ"]
        self.calls = []

    def today(self):
        return date.today()

    async def catalog(self, force=False, since=None):
        return list(self.items)

    async def product(self, name, force=False):
        return next((p for p in self.items if p.name.casefold() == str(name).casefold()), None)

    async def resolve_name(self, kind, name):
        known = self.KNOWN[kind]
        exact = next((k for k in known if k.casefold() == str(name).casefold()), None)
        return exact, ([] if exact else [k for k in known if str(name).casefold()[:3] in k.casefold()])

    async def top_names(self, kind, n=8):
        return self.KNOWN[kind][:n]

    async def last_price(self, name):
        return 5000.0

    async def last_supplier(self, name):
        return {"Петля Blum": "Akfa Plust"}.get(name)

    async def canonical_unit(self, unit):
        return {"kg": "кг", "кг": "кг", "dona": "шт"}.get(str(unit).lower())

    async def all_categories(self):
        return list(self.cats)

    async def category_counts(self):
        out = {}
        for p in self.items:
            out[p.category.casefold()] = out.get(p.category.casefold(), 0) + 1
        return out

    async def update_product(self, name, unit=None, category=None, min_stock=None, pack=None):
        self.calls.append(("update_product", name, unit, category, min_stock, pack))

    async def rename_category(self, old, new):
        self.calls.append(("rename_category", old, new))
        return 1

    async def delete_category(self, name):
        self.calls.append(("delete_category", name))

    async def add_category(self, name):
        self.calls.append(("add_category", name))
        return True

    async def directory(self, kind):
        return [MASTER_NAME, "Олим Уста"] if kind == "master" else []


class FakeRepo:
    def __init__(self):
        mk = lambda uid, name, role, status="active", username="": SimpleNamespace(  # noqa: E731
            id=uid, full_name=name, username=username, role=role, status=status, lang="uz", phone="",
            worker_name=None, master_name=None, is_active=status == "active")
        self.users = {1: mk(1, "Admin Akbar", Role.ADMIN), 2: mk(2, "Ali Valiyev", Role.STOREKEEPER),
                      3: mk(3, "Sardor Karimov", Role.WORKER), 4: mk(4, "Nodir Yangi", None, STATUS_PENDING, "nodir")}
        self.log = []

    async def get(self, uid):
        return self.users.get(uid)

    async def all_users(self):
        return list(self.users.values())

    async def list_pending(self):
        return [u for u in self.users.values() if u.status == STATUS_PENDING]

    async def activate(self, uid, role):
        self.users[uid].role, self.users[uid].status, self.users[uid].is_active = role, "active", True
        self.log.append(("activate", uid, role))

    async def set_role(self, uid, role):
        self.users[uid].role = role
        self.log.append(("set_role", uid, role))

    async def set_master_name(self, uid, name):
        self.users[uid].master_name = name
        self.log.append(("master", uid, name))

    async def set_worker_name(self, uid, name):
        self.users[uid].worker_name = name

    async def set_phone(self, uid, phone):
        self.users[uid].phone = phone
        self.log.append(("phone", uid, phone))

    async def delete(self, uid):
        self.users.pop(uid, None)
        self.log.append(("delete", uid))


class FakeBot:
    def __init__(self):
        self.sent, self.edits = [], []

    async def download(self, media, destination):
        destination.write(b"OggS-fake-audio")

    async def send_chat_action(self, *a, **kw):
        return True

    async def send_message(self, chat_id, text, **kw):
        self.sent.append((chat_id, text))

    async def edit_message_text(self, text, chat_id=None, message_id=None, **kw):
        self.edits.append((chat_id, message_id, text))

    async def set_chat_menu_button(self, **kw):
        return True


class Sent:
    _n = 100

    def __init__(self, text, markup=None, chat=7):
        Sent._n += 1
        self.text, self.reply_markup, self.message_id = text, markup, Sent._n
        self.chat = SimpleNamespace(id=chat)

    async def edit_text(self, text, reply_markup=None, **kw):
        self.text, self.reply_markup = text, reply_markup

    async def edit_reply_markup(self, reply_markup=None, **kw):
        self.reply_markup = reply_markup

    async def delete(self):
        return True

    async def answer(self, text, reply_markup=None, **kw):      # callback.message.answer(...)
        m = Sent(text, reply_markup, self.chat.id)
        self.answers = getattr(self, "answers", []) + [m]
        return m


class Msg:
    def __init__(self, text=None, uid=7, voice=False, audio=False, bot=None):
        self.text, self.caption, self.photo = text, None, None
        self.voice = SimpleNamespace(file_size=2000, mime_type="audio/ogg") if voice else None
        self.audio = SimpleNamespace(file_size=4000, mime_type="audio/mpeg") if audio else None
        self.chat = SimpleNamespace(id=uid)
        self.bot = bot or FakeBot()
        self.answers = []

    async def answer(self, text, reply_markup=None, **kw):
        m = Sent(text, reply_markup, self.chat.id)
        self.answers.append(m)
        return m

    async def answer_document(self, doc, caption=None, **kw):
        self.answers.append(Sent(f"[doc] {doc.filename}"))

    def texts(self):
        return [a.text for a in self.answers]


class State:
    def __init__(self, active=None):
        self.state, self.data = active, {}

    async def get_state(self):
        return self.state

    async def clear(self):
        self.state, self.data = None, {}

    async def update_data(self, **kw):
        self.data.update(kw)

    async def get_data(self):
        return dict(self.data)


class Cb:
    def __init__(self, bot=None):
        self.alerts = []
        self.message = Sent("card")
        self.bot = bot or FakeBot()

    async def answer(self, text=None, show_alert=False, **kw):
        self.alerts.append(text)


def user(role, uid=7, lang="uz"):
    return SimpleNamespace(id=uid, full_name=f"{role.value.title()} {uid}", username="", phone="+998901234567",
                           role=role, real_role=role, lang=lang, is_active=True,
                           master_name=MASTER_NAME if role == Role.MASTER else "", worker_name=None)


# ============================== skriptli Gemini ==============================
class FakeGemini:
    """Ovoz: audio baytlari bilan kelgan so'rovda Gemini «eshitadigan» gap — `speech`; matn -> `script` dagi vosita.
    Alohida «Transcribe» chaqiruvi bo'lsa — test yiqiladi. Har bir so'rov `seen` da (xotira va [HINT] uchun)."""

    def __init__(self, speech="Petlya 50 kirim", script=None, fail_first=False):
        self.speech, self.script, self.fail_first = speech, script or {}, fail_first
        self.seen, self.mimes, self.calls, self.audio_calls = [], [], 0, 0
        self.aio = SimpleNamespace(models=SimpleNamespace(generate_content=self._gen))

    async def _gen(self, model, contents, config=None):
        self.calls += 1
        if self.fail_first and self.calls == 1:
            raise RuntimeError("network")
        last = contents[-1]
        blobs = [p for p in last.parts if getattr(p, "inline_data", None)]
        texts = " ".join(p.text for p in last.parts if getattr(p, "text", None))
        if blobs:
            assert "Transcribe" not in texts, "alohida transkripsiya chaqiruvi bo'lmasligi kerak"
            self.mimes.append(blobs[0].inline_data.mime_type)
            self.audio_calls += 1
            texts = self.speech                     # Gemini audioni o'zi tushunadi
        self.seen.append(contents)
        if any(getattr(p, "function_response", None) for p in last.parts or []):
            return SimpleNamespace(function_calls=None, text="Tayyor.", candidates=[])
        hit = next((v for k, v in self.script.items() if k in texts.lower()), None)
        if hit is None:
            return SimpleNamespace(function_calls=None, text="Tushunarli.", candidates=[])
        calls = hit if isinstance(hit, list) else [hit]
        parts = [types.Part.from_function_call(name=n, args=dict(a)) for n, a in calls]
        return SimpleNamespace(function_calls=[SimpleNamespace(name=n, args=dict(a)) for n, a in calls], text=None,
                               candidates=[SimpleNamespace(content=types.Content(role="model", parts=parts))])


def make_agent(gem=None, wh=None, repo=None, shop=None):
    agent = AA.AIAgent(api_key="", model="fake", tz=TZ, warehouse=wh or FakeWarehouse(), client=gem or FakeGemini(),
                       repo=repo, shop=shop)
    agent.drafts = DraftStore()
    return agent


INFLOW = ("draft_inflow", {"product": "Петля Blum", "quantity": 50})


# ============================== 1) 🎙 aks-sado + xotira ==============================
def no_echo(msg):
    """Chatda hech qanday «🎙 Eshitdim / Услышал» yoki transkript aks-sadosi yo'q."""
    return not any(("Eshitdim" in (a.text or "") or "Услышал" in (a.text or "") or "Эшитдим" in (a.text or ""))
                   for a in msg.answers)


class T1DirectAudio(unittest.TestCase):
    def test_no_echo_single_call_for_every_ai_role(self):
        for role in (Role.BOSS, Role.ADMIN, Role.STOREKEEPER):
            gem = FakeGemini(script={"kirim": INFLOW})
            agent = make_agent(gem)
            msg = Msg(voice=True)
            run(fallback._ask_ai(msg, T, user(role), State(), agent))
            self.assertTrue(no_echo(msg), role)
            self.assertEqual(gem.audio_calls, 1, role)                       # audio — bitta chaqiruvda
            self.assertTrue(any((a.text or "").startswith(T["pc_ask_store"]) for a in msg.answers), role)  # karta darhol
        gem = FakeGemini(speech="Petlya qancha qoldi", script={"qoldi": ("search_products", {"query": "Петля"})})
        msg = Msg(voice=True)
        run(master.voice(msg, T, State(), FakeWarehouse(), ai_agent=make_agent(gem), user=user(Role.MASTER)))
        self.assertTrue(no_echo(msg))
        self.assertEqual(gem.audio_calls, 1)

    def test_heard_texts_removed(self):
        for lang in ("uz", "ru", "cyrl"):
            self.assertNotIn("ai_heard", get_texts(lang))
            self.assertNotIn("m_heard", get_texts(lang))
        self.assertFalse(hasattr(AA.AIAgent, "transcribe"))
        self.assertFalse(hasattr(fallback, "hear"))

    def test_history_keeps_intent_and_follow_up_sees_it(self):
        gem = FakeGemini(speech="Samadga 10 petlya", script={
            "samadga": ("draft_outflow", {"product": "Петля Blum", "quantity": 10, "recipient": "Самад Уста"})})
        agent = make_agent(gem)
        u = user(Role.ADMIN)
        run(fallback._ask_ai(Msg(voice=True), T, u, State(), agent))
        hist = agent._history_for(u.id)
        said = " ".join(p.text for c in hist for p in c.parts if getattr(p, "text", None))
        self.assertIn("[🎙 voice] draft_outflow(", said)                   # ixcham niyat, transkript emas
        self.assertIn("Самад Уста", said)
        agent._last.clear()
        run(fallback._ask_ai(Msg("Ha, o'shani"), T, u, State(), agent))
        follow_up = gem.seen[-1]
        joined = " ".join(p.text for c in follow_up for p in c.parts if getattr(p, "text", None))
        self.assertIn("draft_outflow(", joined)                             # oldingi ovozli buyruq kontekstda
        self.assertIn("Ha, o'shani", joined)
        self.assertNotIn("Samadga 10 petlya", joined)


# ============================== 2) 🔓 FSM, audio, vaqtlar ==============================
class T2FlowEscapeAndAudio(unittest.TestCase):
    def test_voice_router_is_first(self):
        self.assertIs(app.handlers.router.sub_routers[0], voice.router)

    def test_voice_clears_active_flow_and_reaches_agent(self):
        gem = FakeGemini(script={"kirim": INFLOW})
        agent = make_agent(gem)
        st = State(active="WhSt:qty")
        msg = Msg(voice=True)
        run(voice.voice_to_agent(msg, T, user(Role.STOREKEEPER), st, agent))
        self.assertIsNone(st.state)
        self.assertEqual(msg.answers[0].text, T["ai_flow_reset"])
        self.assertTrue(no_echo(msg))
        self.assertEqual(len(agent.drafts._items), 1)

    def test_master_voice_through_router(self):
        gem = FakeGemini(speech="2 ta petlya oldim",
                         script={"oldim": ("draft_outflow", {"product": "Петля Blum", "quantity": 2})})
        agent = make_agent(gem)
        msg = Msg(voice=True)
        st = State(active="MSt:qty")
        run(voice.voice_to_agent(msg, T, user(Role.MASTER), st, agent, FakeWarehouse()))
        self.assertIsNone(st.state)
        d = next(iter(agent.drafts._items.values()))
        self.assertEqual((d.kind, d.payload["recipient"]), ("outflow", MASTER_NAME))

    def test_audio_file_and_mime(self):
        gem = FakeGemini(script={"kirim": INFLOW})
        msg = Msg(audio=True)
        run(voice.voice_to_agent(msg, T, user(Role.ADMIN), State(), make_agent(gem)))
        self.assertEqual(gem.mimes, ["audio/mpeg"])
        self.assertTrue(no_echo(msg))

    def test_big_audio_rejected(self):
        msg = Msg(audio=True)
        msg.audio.file_size = 20 * 1024 * 1024
        run(voice.voice_to_agent(msg, T, user(Role.ADMIN), State(), make_agent()))
        self.assertEqual(msg.texts(), [T["ai_media_big"]])

    def test_worker_and_disabled_ai_skip(self):
        with self.assertRaises(SkipHandler):
            run(voice.voice_to_agent(Msg(voice=True), T, user(Role.WORKER), State(), make_agent()))
        with self.assertRaises(SkipHandler):
            run(voice.voice_to_agent(Msg(voice=True), T, user(Role.ADMIN), State(), None))
        self.assertFalse(AA.ai_allowed(Role.WORKER))

    def test_cooldown_and_timeout_values(self):
        self.assertEqual(AA.COOLDOWN, 1.0)
        self.assertEqual(AA.TIMEOUT_MEDIA, 35.0)

    def test_failed_call_does_not_block_retry(self):
        gem = FakeGemini(fail_first=True)
        agent = make_agent(gem)
        with self.assertRaises(RuntimeError):
            run(agent.ask(5, Role.ADMIN, "uz", text="Qoldiqlar qanday?"))
        reply = run(agent.ask(5, Role.ADMIN, "uz", text="Qoldiqlar qanday?"))      # darhol, AgentCooldown yo'q
        self.assertEqual(reply.text, "Tushunarli.")
        with self.assertRaises(AA.AgentCooldown):                                   # muvaffaqiyatlidan keyin 1 s
            run(agent.ask(5, Role.ADMIN, "uz", text="Yana"))


# ============================== 3) ⚡ qisqa buyruqlar ==============================
class T3ShortCommands(unittest.TestCase):
    CASES = {
        "Petlya 50 kirim": ("draft_inflow", {"product": "petlya", "quantity": 50.0}),
        "Kirim petlya 50": ("draft_inflow", {"product": "petlya", "quantity": 50.0}),
        "Samadga 10 petlya": ("draft_outflow", {"recipient": "Samad", "product": "petlya", "quantity": 10.0}),
        "Petlya 10 Samadga": ("draft_outflow", {"recipient": "Samad", "product": "petlya", "quantity": 10.0}),
        "Petlya 10 chiqim": ("draft_outflow", {"product": "petlya", "quantity": 10.0}),
        "Oziq-ovqat 450": ("draft_shop_expense", {"amount": "450", "mode": "add"}),
        "Akfa yopildi": ("draft_close_debt", {"store": "Akfa", "mode": "all"}),
        "Akfaga 2 mln": ("draft_store_payment", {"store": "Akfa", "amount": "2 mln"}),
        "Akfadan 3 mln qarz": ("draft_store_purchase", {"store": "Akfa", "amount": "3 mln"}),
        "Hamma keldi": ("draft_attendance", {"everyone_present": "yes"}),
        "Hamma keldi, Sardor yo'q": ("draft_attendance", {"everyone_present": "yes", "absent": "Sardor"}),
        "Petlya qoldiq": ("search_products", {"query": "petlya"}),
        "Tanqislar": ("low_stock_products", {}),
        "Qarzlar": ("get_supplier_debts", {}),
        "Dashboard": ("open_live_dashboard", {}),
        "Benzin 200": ("draft_other_expense", {"amount": "200", "description": "Benzin"}),
        "Петля 50 приход": ("draft_inflow", {"product": "петля", "quantity": 50.0}),
    }

    def test_parse_short(self):
        for text, want in self.CASES.items():
            self.assertEqual(AA.parse_short(text), want, text)
        for text in ("Noyabr qarzi yopildi", "Bugun nima bo'ldi va qancha sarflandi umuman olganda", ""):
            self.assertIsNone(AA.parse_short(text), text)

    def test_hint_injected_only_for_allowed_role(self):
        gem = FakeGemini()
        agent = make_agent(gem)
        run(agent.ask(11, Role.ADMIN, "uz", text="Petlya 50 kirim"))
        prompt = " ".join(p.text for p in gem.seen[-1][-1].parts if getattr(p, "text", None))
        self.assertIn("[HINT] draft_inflow(product='petlya', quantity=50.0)", prompt)
        agent._last.clear()
        run(agent.ask(11, Role.ADMIN, "uz", audio=b"OggS", voice=True))      # 🎙 audio — Gemini o'zi tushunadi
        parts = gem.seen[-1][-1].parts
        self.assertTrue(any(getattr(p, "inline_data", None) for p in parts))
        prompt = " ".join(p.text for p in parts if getattr(p, "text", None))
        self.assertIn("[🎙 VOICE MESSAGE]", prompt)
        self.assertNotIn("Transcribe", prompt)
        run(agent.ask(12, Role.MASTER, "uz", text="Petlya 50 kirim"))
        prompt = " ".join(p.text for p in gem.seen[-1][-1].parts if getattr(p, "text", None))
        self.assertNotIn("[HINT]", prompt)                                  # Usta kirim qila olmaydi

    def test_dashboard_single_word(self):
        self.assertTrue(fallback.dashboard_intent("Dashboard"))
        self.assertTrue(fallback.dashboard_intent("Dashboardni och"))
        self.assertFalse(fallback.dashboard_intent("dashboard qachon yangilanadi tushuntir"))

    def test_inflow_without_store_asks_with_buttons(self):
        agent = make_agent()
        ctx = AA.Ctx(1, Role.ADMIN, "uz")
        res = run(agent.run_tool("draft_inflow", {"product": "Петля Blum", "quantity": 50}, ctx))
        self.assertEqual(res["status"], "awaiting_user_choice")
        self.assertEqual((ctx.drafts[0].payload["supplier"], ctx.drafts[0].payload["qty"]), ("", 50.0))
        self.assertEqual(ctx.drafts[0].store_opts[0]["name"], "Akfa Plust")          # shu tovarning oxirgi do'koni birinchi
        self.assertIn(T["pc_ask_store"], ctx.drafts[0].card)
        ctx2 = AA.Ctx(1, Role.ADMIN, "uz")
        res = run(agent.run_tool("draft_inflow", {"product": "Винт 4x16", "quantity": 5}, ctx2))
        self.assertEqual(res["status"], "awaiting_user_choice")           # hech qachon kirim qilinmagan
        self.assertIn("Akfa Plust", [o["name"] for o in ctx2.drafts[0].store_opts])

    def test_outflow_recipient_picker_one_tap(self):
        gem = FakeGemini(script={"chiqim": ("draft_outflow", {"product": "Петля Blum", "quantity": 10})})
        agent = make_agent(gem)
        u = user(Role.STOREKEEPER, uid=31)
        msg = Msg("Petlya 10 chiqim", uid=31)
        run(fallback._ask_ai(msg, T, u, State(), agent))
        self.assertEqual(agent.drafts._items, {})
        pick_msg = msg.answers[-1]
        self.assertIn("kimga", pick_msg.text)
        rows = pick_msg.reply_markup.inline_keyboard
        labels = [b.text for r in rows for b in r]
        self.assertIn(f"👷 {MASTER_NAME}", labels)
        key = AiPickCb.unpack(rows[0][0].callback_data).k
        cb = Cb()
        run(ai_confirm.on_pick(cb, AiPickCb(k=key, i=0), T, u, ai_agent=agent))
        d = next(iter(agent.drafts._items.values()))
        self.assertEqual((d.kind, d.payload["recipient"], d.payload["qty"]), ("outflow", MASTER_NAME, 10.0))
        self.assertIn("Chiqim", cb.message.answers[-1].text)                # karta darhol
        self.assertEqual(gem.calls, 1)                                      # 2-ovozli xabar / model chaqiruvi yo'q

    def test_spoken_money(self):
        cases = {"3 mln 200 ming": 3_200_000, "yarim million": 500_000, "bir yarim mln": 1_500_000,
                 "uch yuz ellik ming": 350_000, "ikki mln 500": 2_500_000, "полтора миллиона": 1_500_000,
                 "2 миллиона": 2_000_000, "450 ming": 450_000}
        for raw, want in cases.items():
            p = money_input.parse_uzs(raw)
            self.assertEqual((p.status, p.amount), (money_input.OK, want), raw)
        p = money_input.parse_uzs("450")                                   # aynan 450 — ko'paytirilmaydi
        self.assertEqual((p.status, p.amount), (money_input.OK, 450))

    def test_voice_amounts_are_exact(self):
        for raw, want in (("450", 450), ("150", 150), ("50 ming", 50_000), ("3 mln 200 ming", 3_200_000)):
            args = {"amount": raw}
            AA.AIAgent._money_args("draft_shop_expense", args)
            self.assertEqual(args["amount"], want)


# ============================== 4) 📦 Hammasini tasdiqlash ==============================
class T4BatchConfirm(unittest.TestCase):
    def setUp(self):
        self.wh = FakeWarehouse()
        self.agent = make_agent(wh=self.wh)
        self.u = user(Role.ADMIN, uid=41)
        self.store = self.agent.drafts

    def _drafts(self, n=3, kind="category_add"):
        return [self.store.add(self.u.id, kind, {"name": f"Kat {i}"}, f"🏷 Kat {i}") for i in range(n)]

    def _send(self, drafts):
        msg = Msg(uid=self.u.id)
        bid = run(ai_confirm.send_drafts(msg, T, drafts))
        return msg, bid

    def _batch(self, a, bid, who=None, bot=None):
        cb = Cb(bot)
        run(ai_confirm.on_batch(cb, AiBatchCb(a=a, b=bid), T, who or self.u, warehouse=self.wh,
                                settings=SimpleNamespace(timezone=TZ), bot=cb.bot, ai_agent=self.agent))
        return cb

    def test_batch_keyboard_and_confirm_all(self):
        msg, bid = self._send(self._drafts(3))
        self.assertEqual(len(msg.answers), 4)
        kb = msg.answers[-1].reply_markup.inline_keyboard
        self.assertEqual(kb[0][0].text, T["ai_batch_ok"].format(n=3))
        self.assertEqual(kb[1][0].text, T["ai_batch_no"])
        self.assertIsNotNone(msg.answers[0].reply_markup)                 # alohida tugmalar ham bor
        cb = self._batch("ok", bid)
        self.assertEqual([c for c in self.wh.calls if c[0] == "add_category"],
                         [("add_category", "Kat 0"), ("add_category", "Kat 1"), ("add_category", "Kat 2")])
        self.assertEqual(len(cb.bot.edits), 3)
        self.assertEqual(cb.message.text, "✅ <b>Bajarildi!</b>")
        self.assertEqual(self.store._items, {})
        again = self._batch("ok", bid)                                       # ikkinchi bosish — hech narsa
        self.assertEqual(again.alerts, [T["ai_draft_expired"]])
        self.assertEqual(len([c for c in self.wh.calls if c[0] == "add_category"]), 3)

    def test_single_card_then_batch_skips_it(self):
        drafts = self._drafts(2)
        _, bid = self._send(drafts)
        cb = Cb()
        run(ai_confirm.on_draft(cb, AiCb(a="ok", d=drafts[0].id), T, self.u, warehouse=self.wh,
                                settings=SimpleNamespace(timezone=TZ), ai_agent=self.agent))
        res = self._batch("ok", bid)
        self.assertEqual(res.message.text, "✅ <b>Bajarildi!</b>")
        self.assertEqual(len([c for c in self.wh.calls if c[0] == "add_category"]), 2)

    def test_permission_checked_per_card(self):
        sk = user(Role.STOREKEEPER, uid=42)
        drafts = [self.store.add(sk.id, "category_add", {"name": "Ok"}, "ok"),
                  self.store.add(sk.id, "user_remove", {"uid": 3, "action": "remove"}, "rm")]
        msg = Msg(uid=sk.id)
        bid = run(ai_confirm.send_drafts(msg, T, drafts))
        res = self._batch("ok", bid, who=sk)
        self.assertEqual(res.message.text, "\n".join(
            [T["ai_batch_partial"], "• rm — Hozirgi rolingiz bu amalni bajara olmaydi.", T["ai_batch_rest_ok"]]))

    def test_cancel_all_and_foreign_user(self):
        _, bid = self._send(self._drafts(2))
        other = self._batch("ok", bid, who=user(Role.ADMIN, uid=99))
        self.assertEqual(other.alerts, [T["ai_draft_foreign"]])
        res = self._batch("no", bid)
        self.assertEqual(res.message.text, T["ai_batch_cancelled"].format(n=2))
        self.assertEqual(self.store._items, {})
        self.assertEqual(self.wh.calls, [])

    def test_single_draft_has_no_batch_bar(self):
        msg, bid = self._send(self._drafts(1))
        self.assertIsNone(bid)
        self.assertEqual(len(msg.answers), 1)

    def test_multi_item_voice_note_gets_batch_bar(self):
        gem = FakeGemini(speech="Akfadan petlya 50 ta, kromka 10 rulon va vint 100 ta kirim", script={
            "kirim": [("draft_inflow", {"product": "Петля Blum", "quantity": 50, "supplier": "Akfa Plust"}),
                      ("draft_inflow", {"product": "Кромка ПВХ 22мм", "quantity": 10, "supplier": "Akfa Plust"}),
                      ("draft_inflow", {"product": "Винт 4x16", "quantity": 100, "supplier": "Akfa Plust"})]})
        agent = make_agent(gem, wh=self.wh)
        msg = Msg(voice=True, uid=self.u.id)
        run(fallback._ask_ai(msg, T, self.u, State(), agent))
        self.assertEqual(len(agent.drafts._items), 0)                 # alohida kartalar yo'q
        card = msg.answers[-1]                                        # v54: BITTA paket kartasi
        self.assertIn("KIRIM", card.text)
        self.assertEqual(card.text.count("✅"), 3)
        self.assertEqual([b.text for b in card.reply_markup.inline_keyboard[0]],
                         [T["pay_btn_credit"], T["pay_btn_paid"]])            # avval to'lov turi


# ============================== 5) 👔 Boss qarz CRUD + 🔕 ovoz ==============================
class T5BossGateAndQuiet(unittest.TestCase):
    CRUD = ("create_supplier_store", "rename_supplier_store", "delete_supplier_store", "edit_supplier_debt_entry",
            "delete_supplier_debt_entry")

    def test_boss_has_store_debt_tools(self):
        agent = make_agent()
        boss = {t.name for t in agent.tools_for(Role.BOSS)}
        admin = {t.name for t in agent.tools_for(Role.ADMIN)}
        sk = {t.name for t in agent.tools_for(Role.STOREKEEPER)}
        for name in self.CRUD:
            self.assertIn(name, boss)
            self.assertIn(name, admin)
            self.assertNotIn(name, sk)                    # Sklad — qarz tugmalari yo'q, ovozda ham yo'q

    def test_boss_can_confirm_store_debt_kinds(self):
        boss, sk = user(Role.BOSS), user(Role.STOREKEEPER)
        for kind in ("store_add", "store_rename", "store_del", "debt_edit", "debt_del"):
            d = SimpleNamespace(kind=kind)
            self.assertTrue(ai_confirm.allowed(boss, d), kind)
            self.assertFalse(ai_confirm.allowed(sk, d), kind)

    def test_wants_quiet_phrases(self):
        for s in ("bossga yuborma", "bossga jo'natma", "xabar yuborma", "rahbarga xabar berma", "xabarsiz",
                  "не отправляй боссу", "без уведомления", "боссга юборма"):
            self.assertTrue(AA.wants_quiet(s), s)
        self.assertFalse(AA.wants_quiet("Petlya 50 kirim"))

    def test_voice_quiet(self):
        # 🎙 audio Gemini ga to'g'ridan-to'g'ri: «bossga jo'natma» ni Gemini notify_boss=false bilan uzatadi
        # (VOICE_PROMPT talabi); kod uni majburan qo'llaydi — kartada ham, kechki daftarda ham jim
        self.assertIn("notify_boss=false", AA.VOICE_PROMPT)
        gem = FakeGemini(speech="Petlya 50 kirim, bossga jo'natma",
                         script={"kirim": ("draft_inflow", {**INFLOW[1], "notify_boss": "false"})})
        agent = make_agent(gem)
        u = user(Role.ADMIN, uid=51)
        run(fallback._ask_ai(Msg(voice=True, uid=51), T, u, State(), agent))
        d = next(iter(agent.drafts._items.values()))
        self.assertIs(d.payload["notify_boss"], False)
        self.assertIs(d.payload["deferred"], False)


# ============================== 6) 📦 / 🏷 / 👥 yangi vositalar ==============================
class T6NewTools(unittest.TestCase):
    def setUp(self):
        self.wh, self.repo = FakeWarehouse(), FakeRepo()
        self.agent = make_agent(wh=self.wh, repo=self.repo)

    def tool(self, name, args, role=Role.ADMIN, uid=1):
        ctx = AA.Ctx(uid, role, "uz")
        return run(self.agent.run_tool(name, args, ctx)), ctx

    def execute(self, d, who):
        return run(ai_confirm.execute(d, T, who, self.wh, None, None, None, SimpleNamespace(timezone=TZ), FakeBot(),
                                      self.repo))

    def test_permissions(self):
        sk = {t.name for t in self.agent.tools_for(Role.STOREKEEPER)}
        boss = {t.name for t in self.agent.tools_for(Role.BOSS)}
        admin = {t.name for t in self.agent.tools_for(Role.ADMIN)}
        for n in ("draft_edit_product_details", "draft_manage_category"):
            self.assertIn(n, sk)
            self.assertIn(n, admin)
            self.assertNotIn(n, boss)
        self.assertIn("draft_manage_user", admin)
        self.assertNotIn("draft_manage_user", sk | boss)
        self.assertEqual(self.agent.tools_for(Role.WORKER), [])

    def test_product_details(self):
        res, ctx = self.tool("draft_edit_product_details",
                             {"product": "Петля Blum", "unit": "kg", "min_stock": 20, "pack": 10, "category": "Кромка ПВХ"})
        d = ctx.drafts[0]
        self.assertEqual(d.kind, "product_edit")
        self.assertEqual((d.payload["unit"], d.payload["min"], d.payload["pack"], d.payload["category"]),
                         ("кг", 20.0, 10.0, "Кромка ПВХ"))
        self.execute(d, user(Role.ADMIN, 1))
        self.assertEqual(self.wh.calls[-1], ("update_product", "Петля Blum", "кг", "Кромка ПВХ", 20.0, 10.0))
        res, _ = self.tool("draft_edit_product_details", {"product": "Петля Blum", "min_stock": 0})
        self.assertIn("error", res)
        res, _ = self.tool("draft_edit_product_details", {"product": "Петля Blum"})
        self.assertIn("nothing to change", res["error"])

    def test_category_rename_and_delete_guard(self):
        res, ctx = self.tool("draft_manage_category", {"action": "rename", "category": "Кромка ПВХ",
                                                       "new_name": "Кромка PVX"})
        self.execute(ctx.drafts[0], user(Role.ADMIN, 1))
        self.assertEqual(self.wh.calls[-1], ("rename_category", "Кромка ПВХ", "Кромка PVX"))
        res, _ = self.tool("draft_manage_category", {"action": "delete", "category": "Фурнитура"})
        self.assertEqual(res["error"], "category_in_use")                   # mahsulotlar bor — o'chirilmaydi
        res, ctx = self.tool("draft_manage_category", {"action": "delete", "category": "Бўёқ"})
        self.execute(ctx.drafts[0], user(Role.ADMIN, 1))
        self.assertEqual(self.wh.calls[-1], ("delete_category", "Бўёқ"))

    def test_user_management(self):
        admin = user(Role.ADMIN, 1)
        res, ctx = self.tool("draft_manage_user", {"action": "approve", "role": "sklad"})   # yagona kutayotgan
        d = ctx.drafts[0]
        self.assertEqual((d.kind, d.payload["uid"], d.payload["role"]), ("user_approve", 4, "storekeeper"))
        self.execute(d, admin)
        self.assertEqual(self.repo.users[4].role, Role.STOREKEEPER)
        res, ctx = self.tool("draft_manage_user", {"action": "set_role", "user": "Ali", "role": "usta"})
        self.execute(ctx.drafts[0], admin)
        self.assertEqual(self.repo.users[2].role, Role.MASTER)
        res, ctx = self.tool("draft_manage_user", {"action": "link_master", "user": "Ali", "name": "Олим Уста"})
        self.execute(ctx.drafts[0], admin)
        self.assertEqual(self.repo.users[2].master_name, "Олим Уста")
        res, ctx = self.tool("draft_manage_user", {"action": "phone", "user": "Sardor", "phone": "90 123 45 67"})
        self.execute(ctx.drafts[0], admin)
        self.assertTrue(self.repo.users[3].phone.endswith("901234567"))
        res, ctx = self.tool("draft_manage_user", {"action": "remove", "user": "Sardor"})
        self.execute(ctx.drafts[0], admin)
        self.assertNotIn(3, self.repo.users)
        res, _ = self.tool("draft_manage_user", {"action": "set_role", "user": "Admin Akbar", "role": "boss"})
        self.assertIn("yourself", res["error"])
        res, _ = self.tool("draft_manage_user", {"action": "set_role", "user": "Ali", "role": "boss"},
                           role=Role.STOREKEEPER)
        self.assertEqual(res["error"], "tool not allowed for this role")

    def test_send_shop_report_to_boss(self):
        from app.services import boss_ledger, boss_reports

        class Shop:
            async def get_day(self, day):
                return True, 450_000

            async def month_total_until(self, day):
                return 3_000_000

        class Pending:
            sent = set()

            async def is_sent(self, kind, key):
                return key in self.sent

            async def mark_sent(self, kind, key, ts):
                self.sent.add(key)

        shop, pending, delivered = Shop(), Pending(), []

        async def fake_send(bot, repo, build, dedup_key=None, via=None):
            delivered.append(dedup_key)
            return 1

        async def never(key):
            return False

        orig = (boss_reports.send_to_bosses, boss_ledger.was_sent)
        boss_reports.send_to_bosses, boss_ledger.was_sent = fake_send, never
        try:
            agent = make_agent(wh=self.wh, repo=self.repo, shop=shop)
            agent._pending = pending
            ctx = AA.Ctx(2, Role.STOREKEEPER, "uz")
            run(agent.run_tool("draft_send_shop_report", {}, ctx))
            d = ctx.drafts[0]
            self.assertEqual(d.kind, "shop_send")
            self.assertTrue(ai_confirm.allowed(user(Role.STOREKEEPER), d))
            out = run(ai_confirm.execute(d, T, user(Role.STOREKEEPER, 2), self.wh, None, shop, pending,
                                         SimpleNamespace(timezone=TZ), FakeBot(), self.repo))
            self.assertIn("bossga yuborildi", out)
            self.assertEqual(delivered, [f"shop:{d.payload['iso']}"])
            res = run(agent.run_tool("draft_send_shop_report", {}, AA.Ctx(2, Role.STOREKEEPER, "uz")))
            self.assertIn("already sent", res["error"])                   # kuniga 1 marta
        finally:
            boss_reports.send_to_bosses, boss_ledger.was_sent = orig

    def test_new_kinds_permissioned(self):
        sk, admin, boss = user(Role.STOREKEEPER), user(Role.ADMIN), user(Role.BOSS)
        for kind in ("product_edit", "category_rename", "category_del"):
            self.assertTrue(ai_confirm.allowed(sk, SimpleNamespace(kind=kind)))
            self.assertFalse(ai_confirm.allowed(boss, SimpleNamespace(kind=kind)))
        for kind in ("user_approve", "user_set_role", "user_remove", "user_phone"):
            self.assertTrue(ai_confirm.allowed(admin, SimpleNamespace(kind=kind)))
            self.assertFalse(ai_confirm.allowed(sk, SimpleNamespace(kind=kind)))


# ============================== 7) 📊 tugma -> ovoz qamrovi ==============================
# Har bir tugma (asosiy + ichki inline) -> shu amalni bajaradigan AI vositalari (kamida bittasi rolga ruxsatli)
BUTTON_TOOLS = {
    "btn_inflow": ["draft_inflow"],
    "btn_workers": ["draft_worker"],
    "btn_outflow": ["draft_outflow"],
    "btn_shop": ["draft_shop_expense"],
    "btn_ops_food": ["draft_shop_expense"],
    "shop_btn_past": ["draft_shop_expense"],
    "shop_btn_adjust_today": ["draft_food_entry_change", "draft_shop_expense"],
    "shop_btn_send": ["draft_send_shop_report"],
    "btn_debts": ["get_supplier_debts", "get_store_statement"],
    "dm_btn_buy": ["draft_store_purchase"],
    "dm_btn_close": ["draft_close_debt", "draft_store_payment"],
    "dg_store_add": ["create_supplier_store"],
    "dg_store_rename": ["rename_supplier_store"],
    "dg_store_delete": ["delete_supplier_store"],
    "dg_entry_amount": ["edit_supplier_debt_entry"],
    "dg_entry_note": ["edit_supplier_debt_entry"],
    "dg_entry_settle": ["draft_store_payment", "draft_close_debt"],
    "dg_entry_delete": ["delete_supplier_debt_entry"],
    "btn_report_ai": ["get_business_advice", "period_report"],
    "btn_check": ["attendance_summary"],
    "btn_shop_check": ["shop_expenses", "other_expenses"],
    "btn_deficit": ["low_stock_products", "search_products"],
    "deficit_download": ["export_file"],
    "dashboard": ["open_live_dashboard"],
    "wh_pm_add": ["draft_new_product"],
    "wh_pm_rename": ["draft_rename_product"],
    "wh_ef_unit_cat_min_pack": ["draft_edit_product_details"],
    "wh_pm_delete": ["draft_delete_product"],
    "wh_cat_add": ["create_product_category"],
    "wh_cat_rename_delete": ["draft_manage_category"],
    "wh_pm_unpriced": ["unpriced_inflows", "draft_set_price"],
    "wh_pm_masters_units": ["draft_directory"],
    "wh_pm_history": ["find_entries", "draft_edit_entry", "draft_delete_entry"],
    "lookup_adjust": ["draft_stock_adjustment"],
    "btn_other_exp": ["draft_other_expense"],
    "hb_payrep": ["payment_report"],
    "ox_btn_food_pdf": ["send_month_debt_report"],
    "btn_attendance": ["draft_attendance"],
    "btn_users": ["draft_manage_user"],
    "btn_rollover": ["draft_year_rollover"],
    "btn_report": ["period_report", "get_business_advice"],
    "hb_low": ["low_stock_products"],
    "sm_btn_manage": ["low_stock_products"],
    "sm_btn_hidden_view": ["low_stock_products"],
    "hb_adj": ["draft_stock_adjustment"],
    "hb_mark": ["draft_worker_mark"],
    "hb_hol": ["draft_holidays"],
    "hb_masters": ["draft_directory"],
    "btn_ai": ["get_business_advice"],
    "btn_m_take": ["draft_outflow"],
    "btn_m_stock": ["search_products"],
}
# Rol -> ichki (inline) tugmalar, asosiy menyudagilarga qo'shimcha
INLINE = {
    Role.BOSS: ["shop_btn_past", "shop_btn_adjust_today", "shop_btn_send", "dm_btn_buy", "dm_btn_close",
                "dg_store_add", "dg_store_rename", "dg_store_delete", "dg_entry_amount", "dg_entry_note",
                "dg_entry_settle", "dg_entry_delete", "deficit_download", "dashboard"],
    Role.ADMIN: ["shop_btn_past", "shop_btn_adjust_today", "shop_btn_send", "dm_btn_buy", "dm_btn_close",
                 "dg_store_add", "dg_store_rename", "dg_store_delete", "dg_entry_amount", "dg_entry_note",
                 "dg_entry_settle", "dg_entry_delete", "deficit_download", "dashboard", "wh_pm_add", "wh_pm_rename",
                 "wh_ef_unit_cat_min_pack", "wh_pm_delete", "wh_cat_add", "wh_cat_rename_delete", "wh_pm_unpriced",
                 "wh_pm_masters_units", "wh_pm_history", "lookup_adjust", "ox_btn_food_pdf"],
    Role.STOREKEEPER: ["shop_btn_past", "shop_btn_adjust_today", "shop_btn_send", "deficit_download", "wh_pm_add",
                       "wh_pm_rename", "wh_ef_unit_cat_min_pack", "wh_pm_delete", "wh_cat_add",
                       "wh_cat_rename_delete", "wh_pm_unpriced", "wh_pm_masters_units", "wh_pm_history",
                       "lookup_adjust"],
    Role.MASTER: [],
}
OPENERS = {"btn_more", "btn_manage", "btn_products", "btn_voice_help", "btn_ops", "btn_lang", "btn_h_wh", "btn_h_fin",
           "btn_h_wk", "btn_h_more", "hb_sync"}          # faqat menyu ochadi (ichidagilar alohida sanaladi)


def coverage(role):
    agent = make_agent()
    allowed = {t.name for t in agent.tools_for(role)}
    buttons = [k for k in all_menu_keys(role) if k not in OPENERS] + INLINE[role]
    covered = [b for b in buttons if any(tool in allowed for tool in BUTTON_TOOLS[b])]
    missing = [b for b in buttons if b not in covered]
    return len(buttons), len(covered), missing


class T7Coverage(unittest.TestCase):
    def test_every_ai_role_is_100_percent(self):
        rows = []
        for role in (Role.BOSS, Role.ADMIN, Role.STOREKEEPER, Role.MASTER):
            total, ok, missing = coverage(role)
            rows.append((role.value, total, ok, missing))
            self.assertEqual(missing, [], role)
        print("\n📊 Tugma -> 🎙 ovoz qamrovi")
        for name, total, ok, _ in rows:
            print(f"  {name:12} {ok:>2}/{total:<2} = {100 * ok // total}%")

    def test_worker_stays_non_ai(self):
        self.assertFalse(AA.ai_allowed(Role.WORKER))
        self.assertEqual(make_agent().tools_for(Role.WORKER), [])


if __name__ == "__main__":
    asyncio.set_event_loop(asyncio.new_event_loop())
    unittest.main(argv=[sys.argv[0]], verbosity=1)
