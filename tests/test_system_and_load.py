"""v30 tizim + yuklama testi (Phase 4).

1) 🎭 Rollar: Admin / Boss / Sklad / Usta / Ishchi — haqiqiy handlerlar (fallback.unknown_message, master.free_text)
   va haqiqiy AIAgent.ask (Gemini o'rniga skriptli soxta klient) orqali; vosita ruxsatlari, narx yashirish.
2) 🔁 Boss dedup + 🌙 AI yozuvi -> «Bossga yuborilmadi» -> kechki yagona hisobot (OpsScheduler._exec_summary).
3) 💳 Oylar kesimida qarz hisobi, holat belgilari, kesh tozalash, 📨 PDF/CSV -> Telegram chat.
4) ⚡ Yuklama: 5 / 10 / 20 / 50 bir vaqtdagi foydalanuvchi — AI niyatlari, /api/dashboard o'qish, ombor/xarajat
   yozish, PDF eksport va aralash oqim. Muvaffaqiyat %, o'rtacha ms, p95 ms, RSS cho'qqisi, SQLite qulf raqobati.

Tashqi tarmoq yo'q: Google Sheets — SQLite + kechikish simulyatsiyasi, Gemini — skriptli klient, Telegram — soxta bot.
unittest; `python tests/test_system_and_load.py <repo>` (jadval stdout ga chiqadi)."""
import asyncio
import atexit
import logging
import os
import resource
import shutil
import statistics
import sys
import tempfile
import threading
import time
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

REPO = sys.argv[1] if len(sys.argv) > 1 and __import__("os").path.isdir(sys.argv[1] + "/app") else "."
sys.path.insert(0, REPO)
import app.handlers  # noqa: E402,F401
from aiohttp.test_utils import TestClient, TestServer  # noqa: E402
from google.genai import types  # noqa: E402

from app.core.permissions import Role  # noqa: E402
from app.handlers import ai_confirm, fallback, master  # noqa: E402
from app.keyboards.callbacks import AiCb, AiPayCb  # noqa: E402
from app.locales.texts import get_texts  # noqa: E402
from app.services import ai_agent as AA  # noqa: E402
from app.services import boss_ledger, boss_reports, cache_bus  # noqa: E402
from app.services import purchase_card as PC  # noqa: E402
from app.services import web_server as WS  # noqa: E402
from app.services.debt_months import localize_pay_desc, pay_note  # noqa: E402
from app.services.digest import ExecDay, render_exec_summary  # noqa: E402
from app.services.drafts import DraftStore  # noqa: E402
from app.services.jobs import OpsScheduler  # noqa: E402
from app.services.warehouse import Product  # noqa: E402
from app.services.reports.pdf import register_fonts  # noqa: E402
from app.storage.database import Database  # noqa: E402
from app.utils.periods import Range  # noqa: E402

logging.disable(logging.CRITICAL)
register_fonts(Path(REPO) / "assets" / "fonts")                 # main.py dagi kabi (bir marta)
TZ = ZoneInfo("Asia/Tashkent")
SHEETS_LATENCY = 0.004          # bitta Google Sheets o'qish/yozish (simulyatsiya)
GEMINI_LATENCY = 0.03           # bitta Gemini javobi (simulyatsiya)
LOAD_LEVELS = (5, 10, 20, 50)
SEED_STOCK = 1_000_000.0        # yuklamada qoldiq tugab qolmasin (yaxlitlik alohida tekshiriladi)
MASTER_NAME = "Самад Уста"


def run(coro):
    return asyncio.run(coro)


def today() -> date:
    return datetime.now(TZ).date()


# ============================== 🔒 SQLite qulf raqobati ==============================
class LockProbe:
    """Database._lock o'rniga: necha marta olindi, necha marta kutishga to'g'ri keldi, jami / eng uzun kutish."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._meta = threading.Lock()
        self.reset()

    def reset(self) -> None:
        self.acquires = self.contended = 0
        self.wait_total = self.wait_max = 0.0

    def __enter__(self):
        if self._lock.acquire(blocking=False):
            waited = 0.0
            contended = False
        else:
            t0 = time.perf_counter()
            self._lock.acquire()
            waited = time.perf_counter() - t0
            contended = True
        with self._meta:
            self.acquires += 1
            if contended:
                self.contended += 1
                self.wait_total += waited
                self.wait_max = max(self.wait_max, waited)
        return self

    def __exit__(self, *exc) -> None:
        self._lock.release()


def make_db() -> Database:
    tmp = tempfile.mkdtemp(prefix="zz_load_")
    atexit.register(shutil.rmtree, tmp, True)                  # vaqtinchalik bazalar test oxirida o'chiriladi
    db = Database(Path(tmp) / "t.db")
    db._lock = LockProbe()
    boss_ledger.install(db)
    db._conn.executescript("""
        CREATE TABLE IF NOT EXISTS t_stock (name TEXT PRIMARY KEY, category TEXT, unit TEXT, stock REAL,
                                            avg_price REAL, min_stock REAL, row INTEGER);
        CREATE TABLE IF NOT EXISTS t_moves (id INTEGER PRIMARY KEY AUTOINCREMENT, day TEXT, kind TEXT, name TEXT,
                                            qty REAL, amount REAL, who TEXT);
        CREATE TABLE IF NOT EXISTS t_other (id INTEGER PRIMARY KEY AUTOINCREMENT, day TEXT, category TEXT,
                                            description TEXT, amount REAL, who TEXT);
    """)
    rows = []
    for i in range(66):                                    # 66 ta mahsulot, 32 tasida zaxira bor
        name = "Петля Blum" if i == 0 else f"Mahsulot {i:02d}"
        stock = (SEED_STOCK if i == 0 else 40.0) if i < 32 else 0.0
        rows.append((name, "🔩 Furnitura" if i % 2 else "🪵 Plita", "dona", stock, 48000.0 + i * 500, 10.0, i + 2))
    db._conn.executemany("INSERT INTO t_stock VALUES (?,?,?,?,?,?,?)", rows)
    db._conn.commit()
    return db


# ============================== 🗄 Soxta servislar (Sheets = SQLite) ==============================
class FakeOther:
    def __init__(self, db) -> None:
        self.db = db

    async def add(self, day, category, description, amount, who) -> None:
        await asyncio.sleep(SHEETS_LATENCY)
        await self.db.execute("INSERT INTO t_other (day, category, description, amount, who) VALUES (?,?,?,?,?)",
                              (day.isoformat(), category, description, float(amount), who))


class FakeWarehouse:
    inflow_tab, outflow_tab = "Приход", "Расход"
    unpriced_store = product_log = None
    KNOWN = {"supplier": ["Akfa Plust"], "recipient": [MASTER_NAME, "Самад Ака"]}

    def __init__(self, db) -> None:
        self.db = db
        self.other = FakeOther(db)

    def today(self) -> date:
        return today()

    async def catalog(self, force: bool = False, since=None):
        await asyncio.sleep(SHEETS_LATENCY)
        rows = await self.db.fetchall("SELECT * FROM t_stock ORDER BY row")
        return [Product(name=r["name"], category=r["category"], unit=r["unit"], pack=1.0, stock=r["stock"],
                        avg_price=r["avg_price"], min_stock=r["min_stock"], status="", row=r["row"],
                        value=r["stock"] * r["avg_price"]) for r in rows]

    async def product(self, name: str, force: bool = False):
        k = str(name or "").casefold()
        return next((p for p in await self.catalog(force) if p.name.casefold() == k), None)

    async def resolve_name(self, kind, name):
        known = self.KNOWN[kind]
        exact = next((k for k in known if k.casefold() == str(name).casefold()), None)
        return exact, ([] if exact else [k for k in known if str(name).casefold()[:3] in k.casefold()])

    async def top_names(self, kind, n=8):
        return self.KNOWN[kind][:n]

    async def last_price(self, name):
        return 48000.0

    async def _move(self, kind: str, items, day, sign: float, who_attr: str):
        await asyncio.sleep(SHEETS_LATENCY)
        rows = []
        for it in items:
            await self.db.execute("UPDATE t_stock SET stock = stock + ? WHERE name = ?", (sign * it.qty, it.name))
            await self.db.execute("INSERT INTO t_moves (day, kind, name, qty, amount, who) VALUES (?,?,?,?,?,?)",
                                  (day.isoformat(), kind, it.name, it.qty, it.qty * float(getattr(it, "price", 0)
                                                                                          or 48000.0),
                                   getattr(it, who_attr, "")))
            r = await self.db.fetchone("SELECT max(id) AS m FROM t_moves")
            rows.append(int(r["m"]))
        return rows

    async def save_inflow(self, items, day):
        return await self._move("in", items, day, +1.0, "supplier")

    async def save_outflow(self, items, day):
        return await self._move("out", items, day, -1.0, "recipient")

    async def remember_name(self, kind, name) -> None:
        return None

    async def low_stock(self, names):
        return []

    async def low_items(self):
        return [p for p in await self.catalog() if p.is_low]

    async def unpriced(self):
        return []

    async def stock_value(self):
        return sum(p.value for p in await self.catalog())


class FakeBot:
    """Telegram: matnlar va hujjatlar yoziladi; `fail_docs` — yuborish xatosi simulyatsiyasi."""

    def __init__(self) -> None:
        self.texts, self.docs, self.fail_docs = [], [], False

    async def send_document(self, chat_id, document, caption=None, **kw):
        if self.fail_docs:
            raise RuntimeError("telegram down")
        await asyncio.sleep(0.002)
        self.docs.append((chat_id, document.filename, document.data, caption or ""))

    async def send_chat_action(self, *a, **kw):
        return True


BOSS = SimpleNamespace(id=900, lang="uz")
ADMIN_MIRROR = SimpleNamespace(id=901, lang="ru")
BOSS_INBOX = []


async def _circle(_repo):
    return [BOSS], [ADMIN_MIRROR]


async def _parts(_bot, chat_id, text, markup=None):
    await asyncio.sleep(0.001)
    BOSS_INBOX.append((chat_id, text, markup))
    return True


boss_reports.boss_circle = _circle                # Boss + Admin nusxasi (UserRepository o'rniga)
boss_reports._send_parts = _parts


# ============================== 🤖 Gemini o'rniga skriptli klient ==============================
INTENTS = {
    "kirim": ("draft_inflow", {"product": "Петля Blum", "quantity": 10, "price_per_unit": 48000,
                               "supplier": "Akfa Plust"}),
    "chiqim": ("draft_outflow", {"product": "Петля Blum", "quantity": 2, "recipient": MASTER_NAME,
                                 "purpose": "Shkaf"}),
    "benzin": ("draft_other_expense", {"amount": 200000, "category": "Yoqilg'i",
                                       "description": "benzin firma mashinasi uchun"}),
    "qoldiq": ("search_products", {"query": "Blum"}),
    "qiymat": ("stock_value", {}),
}


def _intent(text: str):
    low = text.lower()
    return next((v for k, v in INTENTS.items() if k in low), None)


class FakeGemini:
    def __init__(self, latency: float = GEMINI_LATENCY) -> None:
        self.latency, self.calls = latency, 0
        self.aio = SimpleNamespace(models=SimpleNamespace(generate_content=self._gen))

    async def _gen(self, model, contents, config):
        self.calls += 1
        await asyncio.sleep(self.latency)
        last = contents[-1]
        if any(getattr(p, "function_response", None) for p in last.parts or []):
            return SimpleNamespace(function_calls=None, text="✅ Tayyor: natija yuqorida.", candidates=[])
        text = " ".join(p.text for p in last.parts if getattr(p, "text", None))
        hit = _intent(text)
        if hit is None:
            return SimpleNamespace(function_calls=None, text="Savolingizni aniqlashtiring.", candidates=[])
        name, args = hit
        part = types.Part.from_function_call(name=name, args=dict(args))
        return SimpleNamespace(function_calls=[SimpleNamespace(name=name, args=dict(args))], text=None,
                               candidates=[SimpleNamespace(content=types.Content(role="model", parts=[part]))])


def make_agent(wh, gem=None) -> AA.AIAgent:
    agent = AA.AIAgent(api_key="", model="fake-primary", tz=TZ, warehouse=wh, client=gem or FakeGemini())
    agent.drafts = DraftStore()
    return agent


# ============================== 💬 Telegram soxta xabar / callback ==============================
class FakeSent:
    def __init__(self, text, markup=None) -> None:
        self.text, self.reply_markup = text, markup

    async def edit_text(self, text, reply_markup=None, **kw):
        self.text = text

    async def edit_reply_markup(self, reply_markup=None, **kw):
        self.reply_markup = reply_markup

    async def delete(self):
        return True


class FakeMessage:
    def __init__(self, text: str, uid: int) -> None:
        self.text, self.caption, self.voice, self.photo = text, None, None, None
        self.chat = SimpleNamespace(id=uid)
        self.bot = FakeBot()
        self.answers = []

    async def answer(self, text, reply_markup=None, **kw):
        m = FakeSent(text, reply_markup)
        self.answers.append(m)
        return m

    async def answer_document(self, doc, caption=None, **kw):
        self.answers.append(FakeSent(f"[doc] {doc.filename}"))


class FakeState:
    def __init__(self) -> None:
        self.data = {}

    async def get_state(self):
        return None

    async def clear(self):
        self.data.clear()

    async def update_data(self, **kw):
        self.data.update(kw)


class FakeCallback:
    def __init__(self) -> None:
        self.alerts = []
        self.message = FakeSent("card")

    async def answer(self, text=None, show_alert=False, **kw):
        self.alerts.append(text)


def mk_user(role: Role, uid: int, lang: str = "uz"):
    return SimpleNamespace(id=uid, full_name=f"{role.value.title()} {uid}", username="", phone="+998901234567",
                           role=role, real_role=role, lang=lang, is_active=True,
                           master_name=MASTER_NAME if role == Role.MASTER else "")


SETTINGS = SimpleNamespace(timezone=TZ)


async def confirm(agent, wh, user, draft, bot=None):
    """✅ Tasdiqlash tugmasi (haqiqiy ai_confirm.on_draft). Kirim / xaridda: 💳 Qarzga -> birinchi nom (Асил)."""
    cb = FakeCallback()
    if PC.needs_pay(draft):
        for a in ("credit", "debtor"):
            await ai_confirm.on_pay(cb, AiPayCb(a=a, d=draft.id), get_texts(user.lang), user, warehouse=wh,
                                    settings=SETTINGS, bot=bot or FakeBot(), repo=object(), ai_agent=agent)
        return cb
    await ai_confirm.on_draft(cb, AiCb(a="ok", d=draft.id), get_texts(user.lang), user, warehouse=wh,
                              settings=SETTINGS, bot=bot or FakeBot(), repo=object(), ai_agent=agent)
    return cb


# ============================== 1) 🎭 Rollar (handlerlar + AI) ==============================
class T1Roles(unittest.TestCase):
    def setUp(self):
        self.db = make_db()
        self.wh = FakeWarehouse(self.db)
        AA.COOLDOWN = 0
        BOSS_INBOX.clear()

    def ask_handler(self, role: Role, text: str, uid: int):
        async def go():
            gem = FakeGemini(latency=0)
            agent = make_agent(self.wh, gem)
            user, msg = mk_user(role, uid), FakeMessage(text, uid)
            t = get_texts("uz")
            if role == Role.MASTER:
                await master.free_text(msg, t, FakeState(), self.wh, ai_agent=agent, user=user)
            else:
                await fallback.unknown_message(msg, t, user=user, state=FakeState(), warehouse=self.wh,
                                               ai_agent=agent, repo=None)
            drafts = [d for d in agent.drafts._items.values()] if hasattr(agent.drafts, "_items") else []
            return msg, gem, agent, user, drafts
        return run(go())

    def test_ai_allowed_matrix(self):
        self.assertEqual([AA.ai_allowed(r) for r in (Role.ADMIN, Role.BOSS, Role.STOREKEEPER, Role.MASTER,
                                                      Role.WORKER)], [True, True, True, True, False])

    def test_tool_gating_per_role(self):
        agent = make_agent(self.wh)
        names = {r: {t.name for t in agent.tools_for(r)} for r in (Role.ADMIN, Role.BOSS, Role.STOREKEEPER,
                                                                     Role.MASTER)}
        self.assertIn("audit_who_entered", names[Role.ADMIN])
        self.assertIn("draft_outflow", names[Role.STOREKEEPER])
        self.assertIn("draft_outflow", names[Role.MASTER])
        self.assertNotIn("my_outflows", names[Role.MASTER])         # v52: «Mening olganlarim» olib tashlangan
        for banned in ("stock_value", "draft_inflow", "get_supplier_debts", "audit_who_entered", "draft_set_price"):
            self.assertNotIn(banned, names[Role.MASTER], banned)        # 🧰 Usta: narx / qarz / audit yo'q
        self.assertNotIn("audit_who_entered", names[Role.STOREKEEPER])
        self.assertEqual(agent.tools_for(Role.WORKER), [])

    def test_every_role_through_handlers(self):
        for i, role in enumerate((Role.ADMIN, Role.BOSS, Role.STOREKEEPER)):
            msg, gem, *_ = self.ask_handler(role, "Blum petlya qoldiq qancha?", 100 + i)
            self.assertEqual(gem.calls, 2, role)                          # vosita + yakuniy javob
            self.assertTrue(any("Tayyor" in a.text for a in msg.answers), role)
        msg, gem, *_ = self.ask_handler(Role.WORKER, "Blum petlya qoldiq qancha?", 199)
        self.assertEqual(gem.calls, 0)                                    # 👷 Ishchi: 0 token
        self.assertEqual(msg.answers[-1].text, get_texts("uz")["unknown_command"])

    def test_storekeeper_ai_outflow_end_to_end(self):
        async def go():
            agent = make_agent(self.wh, FakeGemini(latency=0))
            user = mk_user(Role.STOREKEEPER, 120)
            reply = await agent.ask(user.id, user.role, "uz", text="Samadga chiqim qil 2 ta Blum")
            self.assertEqual(len(reply.drafts), 1)
            d = reply.drafts[0]
            self.assertEqual((d.kind, d.source, d.payload["notify_boss"], d.payload["deferred"]),
                             ("outflow", "ai", False, True))
            self.assertEqual(ai_confirm.card_text(get_texts("uz"), d).count("\n"), 4)       # ixcham karta: 5 qator
            cb = await confirm(agent, self.wh, user, d)
            return cb
        cb = run(go())
        self.assertIn(get_texts("uz")["ai_deferred_done"], cb.message.text)
        r = run(self.db.fetchone("SELECT stock FROM t_stock WHERE name='Петля Blum'"))
        self.assertEqual(r["stock"], SEED_STOCK - 2)
        self.assertEqual(BOSS_INBOX, [])                                  # 🌙 darhol Bossga emas

    def test_master_forced_self_and_no_prices(self):
        async def go():
            agent = make_agent(self.wh, FakeGemini(latency=0))
            ctx = AA.Ctx(130, Role.MASTER, "uz", master_name=MASTER_NAME)
            res = await agent.run_tool("draft_outflow", {"product": "Петля Blum", "quantity": 1,
                                                         "recipient": "Boshqa Usta"}, ctx)
            found = await agent.run_tool("search_products", {"query": "Blum"}, ctx)
            unlinked = await agent.run_tool("draft_outflow", {"product": "Петля Blum", "quantity": 1},
                                            AA.Ctx(131, Role.MASTER, "uz"))
            price = await agent.run_tool("stock_value", {}, ctx)
            return res, ctx, found, unlinked, price
        res, ctx, found, unlinked, price = run(go())
        self.assertEqual(res["status"], "awaiting_user_confirmation")
        self.assertEqual(ctx.drafts[0].payload["recipient"], MASTER_NAME)  # 🧰 faqat o'zi uchun
        self.assertNotIn("avg_price_sum", str(found))
        self.assertEqual(unlinked["error"], "master_not_linked")
        self.assertEqual(price, {"error": "tool not allowed for this role"})

    def test_master_handler_routes_to_ai(self):
        msg, gem, agent, user, _ = self.ask_handler(Role.MASTER, "Blum petlyadan chiqim qilib bering", 140)
        self.assertEqual(gem.calls, 1)                                    # karta tayyor — modelga qaytilmaydi
        cards = [a for a in msg.answers if a.reply_markup is not None]
        self.assertEqual(len(cards), 1)
        self.assertIn(MASTER_NAME.split()[0], cards[0].text)

    def test_permission_check_on_confirm(self):
        async def go():
            agent = make_agent(self.wh, FakeGemini(latency=0))
            d = agent.drafts.add(150, "inflow", {"name": "Петля Blum", "unit": "dona", "qty": 1, "price": 1,
                                                 "supplier": "Akfa Plust", "iso": None}, "card")
            return await confirm(agent, self.wh, mk_user(Role.MASTER, 150), d)
        cb = run(go())
        self.assertIn(get_texts("uz")["ai_draft_denied"], cb.alerts)       # 🧰 Usta kirim qila olmaydi


# ============================== 2) 🔁 Dedup + 🌙 kechki hisobot ==============================
class FakeCache:
    def __init__(self) -> None:
        self.saved = {}

    async def save(self, kind, key, lang, sections):
        self.saved[(kind, key, lang)] = sections


def make_scheduler(wh) -> OpsScheduler:
    s = OpsScheduler.__new__(OpsScheduler)
    s._bot, s._repo, s._cache, s._wh, s._tz = FakeBot(), object(), FakeCache(), wh, TZ
    s._shop = s._attendance = s._flows = None
    s._retry_at, s._summary_at = {}, None

    async def daily(kind, now, start, job, end=None):
        s.last_result = await job()
    s._daily = daily
    return s


class T2DedupEvening(unittest.TestCase):
    def setUp(self):
        from app.services import test_mode
        run(test_mode.set_on(False))         # 🔔 jonli rejim: Boss xabarlari (🔕 Test rejimi — alohida testda)
        self.db = make_db()
        self.wh = FakeWarehouse(self.db)
        AA.COOLDOWN = 0
        BOSS_INBOX.clear()

    def test_button_ai_scheduler_send_once(self):
        async def go():
            key = f"shop:{today().isoformat()}"
            res = await asyncio.gather(*[boss_reports.send_to_bosses(None, None, lambda t, l: "🥗 450,000 uzs",
                                                                     dedup_key=key, via=via)
                                         for via in ("button", "ai", "scheduler") * 5])
            again = await boss_reports.send_to_bosses(None, None, lambda t, l: "x", dedup_key=key)
            return res, again
        res, again = run(go())
        self.assertEqual(sum(res), 1)                                     # 15 urinish -> 1 yetkazish
        self.assertEqual(again, 0)
        self.assertEqual([c for c, *_ in BOSS_INBOX], [BOSS.id, ADMIN_MIRROR.id])   # Boss + Admin nusxasi

    def test_failed_delivery_releases_key(self):
        async def go():
            async def down(*a, **k):
                return False
            boss_reports._send_parts = down
            try:
                first = await boss_reports.send_to_bosses(None, None, lambda t, l: "x", dedup_key="k:1")
            finally:
                boss_reports._send_parts = _parts
            second = await boss_reports.send_to_bosses(None, None, lambda t, l: "x", dedup_key="k:1")
            return first, second
        self.assertEqual(run(go()), (0, 1))                               # yetmagan xabar qayta yuboriladi

    def test_ai_entries_pending_then_evening_report(self):
        async def go():
            agent = make_agent(self.wh, FakeGemini(latency=0))
            admin = mk_user(Role.ADMIN, 210)
            for text in ("Akfa dan kirim 10 ta Blum", "Samadga chiqim 2 ta", "benzin 200 ming"):
                reply = await agent.ask(admin.id, admin.role, "uz", text=text)
                for d in reply.drafts:
                    await confirm(agent, self.wh, admin, d)
            day = today().isoformat()
            pending = await boss_ledger.pending(day)
            inbox_after_entries = len(BOSS_INBOX)
            sched = make_scheduler(self.wh)
            await sched._exec_summary(datetime.now(TZ))
            first = sched.last_result
            msgs = list(BOSS_INBOX)
            statuses = {e["status"] for e in await boss_ledger.entries(day)}
            await sched._exec_summary(datetime.now(TZ))                    # takroriy ishga tushish
            return pending, inbox_after_entries, first, msgs, statuses, len(BOSS_INBOX), sched
        pending, inbox0, first, msgs, statuses, inbox2, sched = run(go())
        self.assertEqual(len(pending), 3)
        self.assertTrue(all(e["status"] == boss_ledger.STATUS_PENDING for e in pending))
        self.assertEqual(inbox0, 0)                                       # kun davomida Bossga 0 xabar
        self.assertTrue(first)
        self.assertEqual([c for c, *_ in msgs], [BOSS.id, ADMIN_MIRROR.id])  # 1 ta yagona hisobot (+ nusxa)
        text = msgs[0][1]
        self.assertIn("KECHKI KUNLIK HISOBOT", text)
        self.assertIsNotNone(msgs[0][2])                                  # interaktiv tugmalar
        self.assertEqual(statuses, {boss_ledger.STATUS_SENT})
        self.assertEqual(inbox2, len(msgs))                               # 🔁 ikkinchi marta yuborilmadi
        sections = sched._cache.saved[("es", today().isoformat(), "uz")]
        self.assertEqual(str(sections["count"]), "3")
        self.assertIn("200,000", sections["entries"])                     # 💵 500,000 uzs formati

    def test_quiet_entry_excluded_from_evening(self):
        async def go():
            agent = make_agent(self.wh, FakeGemini(latency=0))
            admin = mk_user(Role.ADMIN, 220)
            reply = await agent.ask(admin.id, admin.role, "uz", text="benzin 200 ming, bossga yuborma")
            for d in reply.drafts:
                await confirm(agent, self.wh, admin, d)
            return await boss_ledger.entries(today().isoformat()), await boss_ledger.pending(today().isoformat())
        entries, pending = run(go())
        self.assertEqual([e["status"] for e in entries], ["Bossga yuborilmasin"])
        self.assertEqual(pending, [])

    def test_menu_entry_notifies_boss_once(self):
        async def go():
            agent = make_agent(self.wh, FakeGemini(latency=0))
            admin = mk_user(Role.ADMIN, 230)
            ctx = AA.Ctx(admin.id, admin.role, "uz")
            await agent.run_tool("draft_other_expense", {"amount": 150000, "category": "Yoqilg'i",
                                                         "description": "benzin uchun to'lov naqd"}, ctx, trusted=True)
            d = ctx.drafts[0]
            await confirm(agent, self.wh, admin, d)
            again = await ai_confirm._boss_notice(FakeBot(), object(), admin, d)   # qayta urinish — dedup
            return d, again, await boss_ledger.entries(today().isoformat())
        d, again, entries = run(go())
        self.assertEqual(d.source, "menu")
        self.assertEqual([c for c, *_ in BOSS_INBOX], [BOSS.id, ADMIN_MIRROR.id])
        self.assertEqual(again, 0)
        self.assertEqual(entries[0]["status"], boss_ledger.STATUS_SENT)


# ============================== 3) 💳 Qarz hisobi, kesh, 📨 PDF/CSV ==============================
def debt_entry(i, day, purchase=0.0, paid=0.0, desc="", closed_on=None):
    return SimpleNamespace(id=i, day=day, purchase=purchase, paid=paid, description=desc, closed_on=closed_on)


class T3DebtCacheExport(unittest.TestCase):
    def test_monthly_debt_math_and_badges(self):
        entries = [debt_entry(1, "2026-10-05", 6_000_000, closed_on="2026-10-31"),
                   debt_entry(2, "2026-10-20", 5_452_000, closed_on="2026-10-31"),
                   debt_entry(3, "2026-10-31", paid=11_452_000, closed_on="2026-10-31"),
                   debt_entry(4, "2026-11-10", 8_000_000),
                   debt_entry(5, "2026-12-02", 2_800_000),
                   debt_entry(6, "2026-12-05", paid=3_000_000, desc=pay_note(2026, 11, "uz"))]
        debt = WS.food_month_debt(entries)
        items = [{"date": "2026-10-05", "amount": 6_000_000}, {"date": "2026-10-20", "amount": 5_452_000},
                 {"date": "2026-10-31", "amount": -11_452_000, "payment": True},
                 {"date": "2026-11-10", "amount": 8_000_000}, {"date": "2026-12-02", "amount": 2_800_000},
                 {"date": "2026-12-05", "amount": -3_000_000, "payment": True}]
        rng = Range("y", date(2026, 1, 1), date(2026, 12, 31), date(2025, 1, 1), date(2025, 12, 31))
        months = {m["ym"]: m for m in WS.build_food_months(items, debt, rng)}
        self.assertEqual(months["2026-10"], {"ym": "2026-10", "total": 11_452_000, "paid": 11_452_000,
                                             "outstanding": 0, "status": "settled"})
        self.assertEqual((months["2026-11"]["total"], months["2026-11"]["paid"], months["2026-11"]["outstanding"],
                          months["2026-11"]["status"]), (8_000_000, 3_000_000, 5_000_000, "partial"))
        self.assertEqual((months["2026-12"]["outstanding"], months["2026-12"]["status"]), (2_800_000, "unpaid"))
        self.assertEqual(sum(m["outstanding"] for m in months.values()), 7_800_000)   # to'lovlar qarzga qo'shilmaydi

    def test_localized_payment_descriptions(self):
        note = pay_note(2026, 11, "uz")
        self.assertEqual(note, "Noyabr 2026 uchun to'lov")
        self.assertEqual(localize_pay_desc(note, "cyrl"), "Ноябрь 2026 учун тўлов")
        self.assertEqual(localize_pay_desc(note, "ru"), "Оплата за ноябрь 2026")

    def test_cache_bus_clears_dashboard_and_sheet_sync(self):
        from app.services import sheet_sync
        svc = WS.DashboardService(None, None, None, None, TZ)
        cache_bus.register(svc.clear)
        cache_bus.register(sheet_sync.invalidate)
        svc._cache[("k",)] = WS.RawData(rng=None)
        fake_sync = SimpleNamespace(_last=123.0)
        sheet_sync.install(fake_sync)
        try:
            cache_bus.invalidate_all()
        finally:
            sheet_sync.install(None)
        self.assertEqual(svc._cache, {})
        self.assertEqual(fake_sync._last, 0.0)

    def test_pdf_csv_delivered_to_chat(self):
        async def go():
            env = await LoadEnv.create()
            try:
                h = env.hdr(Role.BOSS, 300)
                r1 = await env.client.post("/api/export", json={"kind": "stock", "fmt": "pdf"}, headers=h)
                j1 = await r1.json()
                r2 = await env.client.post("/api/export", json={"kind": "deficit", "fmt": "csv", "lang": "ru"},
                                           headers=h)
                j2 = await r2.json()
                env.bot.fail_docs = True
                r3 = await env.client.post("/api/export", json={"kind": "stock", "fmt": "pdf"}, headers=h)
                j3 = await r3.json()
                env.bot.fail_docs = False
                r4 = await env.client.post("/api/export", json={"kind": "stock", "fmt": "pdf"},
                                           headers=env.hdr(Role.MASTER, 301))
                return (r1.status, j1), (r2.status, j2), (r3.status, j3), r4.status, list(env.bot.docs)
            finally:
                await env.close()
        (s1, j1), (s2, j2), (s3, j3), s4, docs = run(go())
        self.assertEqual((s1, j1["ok"], j1["format"]), (200, True, "pdf"))
        self.assertIn(j1["sent"], j1["message"])                         # ✅ aniq javob
        self.assertEqual((s2, j2["ok"], j2["format"]), (200, True, "csv"))
        self.assertEqual((docs[0][0], docs[0][2][:5]), (300, b"%PDF-"))    # foydalanuvchining shaxsiy chatiga
        self.assertTrue(docs[0][3])                                      # izoh (caption)
        self.assertTrue(docs[1][2].startswith(b"\xef\xbb\xbf"))           # UTF-8 BOM CSV
        self.assertEqual((s3, j3["error"]), (502, "send_failed"))          # ❌ xato ham aniq qaytadi
        self.assertEqual(s4, 403)                                        # 🧰 Usta — hisobot yo'q
        self.assertEqual(len(docs), 2)


# ============================== 4) ⚡ Yuklama muhiti ==============================
class LoadDashboard(WS.DashboardService):
    """Haqiqiy raw() (kesh + bir xil so'rovlarni birlashtirish) va render(); manba — SQLite + Sheets kechikishi."""

    def __init__(self, db, wh) -> None:
        super().__init__(None, None, None, wh, TZ)
        self.db, self.builds = db, 0

    def years(self):
        return [today().year - 1, today().year]

    async def _build(self, rng):
        self.builds += 1
        await asyncio.sleep(SHEETS_LATENCY * 3)                      # 3 ta varaq o'qiladi
        d = WS.RawData(rng=rng)
        d.years = self.years()
        d.catalog = await self._wh.catalog()
        d.stock_value = sum(p.value for p in d.catalog)
        d.low = [{"name": p.name, "stock": p.stock, "min": p.min_stock, "unit": p.unit} for p in d.catalog if p.is_low]
        s, e = rng.start.isoformat(), rng.end.isoformat()
        for r in await self.db.fetchall("SELECT day, kind, name, qty, amount FROM t_moves WHERE day BETWEEN ? AND ?",
                                        (s, e)):
            day = date.fromisoformat(r["day"])
            if r["kind"] == "out":
                d.out_rows.append((day, r["name"], r["qty"], r["amount"]))
            else:
                d.in_rows.append((day, r["amount"]))
                d.in_total += r["amount"]
        d.other_rows = [(date.fromisoformat(r["day"]), r["category"], r["amount"]) for r in
                        await self.db.fetchall("SELECT day, category, amount FROM t_other WHERE day BETWEEN ? AND ?",
                                               (s, e))]
        return d


class LoadEnv:
    @classmethod
    async def create(cls) -> "LoadEnv":
        self = cls()
        self.db = make_db()
        self.wh = FakeWarehouse(self.db)
        self.bot = FakeBot()
        self.dash = LoadDashboard(self.db, self.wh)
        self.dash.ops = WS.EntryService(warehouse=self.wh, settings=SETTINGS, bot=self.bot, repo=object())
        cache_bus._listeners.clear()
        cache_bus.register(self.dash.clear)
        self.users = {}

        async def authorize(req):
            raw = req.headers.get("X-Test-User", "")
            if not raw:
                return "unauthorized"
            role, uid = raw.split(":")
            req["user"] = self.users.setdefault(raw, mk_user(Role(role), int(uid)))
            req["user_lang"] = "uz"
            return None
        self.client = TestClient(TestServer(WS.create_app(self.dash, authorize)))
        await self.client.start_server()
        self.agent = make_agent(self.wh)
        return self

    @staticmethod
    def hdr(role: Role, uid: int):
        return {"X-Test-User": f"{role.value}:{uid}"}

    async def close(self) -> None:
        await self.client.close()
        self.db.close()


class RssSampler:
    """Jarayon RSS (MB) cho'qqisi: /proc/self/statm har 5 ms (tracemalloc kabi sekinlashtirmaydi)."""

    def __init__(self) -> None:
        self.page = os.sysconf("SC_PAGE_SIZE")
        self.peak = self.base = self.now()
        self._task = None

    def now(self) -> float:
        try:
            with open("/proc/self/statm") as f:
                return int(f.read().split()[1]) * self.page / 1048576
        except OSError:
            return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024

    async def _loop(self):
        while True:
            self.peak = max(self.peak, self.now())
            await asyncio.sleep(0.005)

    def __enter__(self):
        self.base = self.peak = self.now()
        self._task = asyncio.get_running_loop().create_task(self._loop())
        return self

    def __exit__(self, *exc):
        self._task.cancel()
        self.peak = max(self.peak, self.now())


def pct(values, q):
    if not values:
        return 0.0
    s = sorted(values)
    return s[min(len(s) - 1, max(0, int(round(q * len(s) + 0.5)) - 1))]


async def _timed(coro_fn):
    t0 = time.perf_counter()
    try:
        ok = bool(await coro_fn())
    except Exception:
        ok = False
    return ok, (time.perf_counter() - t0) * 1000


TFS = ("d", "w", "m", "y", "s")


async def op_ai(env, uid):
    """🤖 AI niyati: matn -> Gemini (skript) -> vosita -> qoralama/javob; har 3-chi qoralama ✅ tasdiqlanadi."""
    role = (Role.ADMIN, Role.BOSS, Role.STOREKEEPER, Role.MASTER)[uid % 4]
    text = ("Blum qoldiq qancha?", "Akfa dan kirim 10 ta", "Samadga chiqim 2 ta", "benzin 200 ming",
            "ombor qiymati qancha")[uid % 5]
    if role == Role.MASTER:
        text = "Blum chiqim qiling" if uid % 2 else "Blum qoldiq qancha?"
    user = mk_user(role, 10_000 + uid)
    reply = await env.agent.ask(user.id, role, "uz", text=text, master_name=user.master_name)
    for d in reply.drafts:
        if uid % 3 == 0 and ai_confirm.allowed(user, d):
            cb = await confirm(env.agent, env.wh, user, d, env.bot)
            if get_texts("uz")["ai_fail_generic"] in cb.message.text:
                return False
    return bool(reply.text or reply.drafts)          # karta tayyor — ortiqcha matnsiz


async def op_dash(env, uid):
    role = (Role.BOSS, Role.ADMIN, Role.STOREKEEPER)[uid % 3]
    r = await env.client.get(f"/api/dashboard?tf={TFS[uid % len(TFS)]}", headers=env.hdr(role, 20_000 + uid))
    j = await r.json()
    return r.status == 200 and j.get("ok") is True and "kpi" in j


async def op_write(env, uid):
    kind = ("inflow", "outflow", "other")[uid % 3]
    body = {"inflow": {"kind": "inflow", "product": "Петля Blum", "qty": "5", "price": "48 000",
                       "party": "Akfa Plust"},
            "outflow": {"kind": "outflow", "product": "Петля Blum", "qty": "3", "party": MASTER_NAME},
            "other": {"kind": "other", "category": "Транспорт / Грузы", "amount": "150 000",
                      "note": f"Yuk tashish #{uid}"}}[kind]
    r = await env.client.post("/api/entry", json=body, headers=env.hdr(Role.ADMIN, 30_000 + uid))
    j = await r.json()
    if r.status == 200 and j.get("ok"):
        env.moves[kind] = env.moves.get(kind, 0) + 1
    return r.status == 200 and j.get("ok") is True


async def op_pdf(env, uid):
    fmt = "pdf" if uid % 4 else "csv"
    kind = "stock" if uid % 2 else "deficit"
    r = await env.client.post("/api/export", json={"kind": kind, "fmt": fmt}, headers=env.hdr(Role.BOSS, 40_000 + uid))
    j = await r.json()
    return r.status == 200 and j.get("ok") is True


async def op_mixed(env, uid):
    return await (op_ai, op_dash, op_write, op_pdf, op_dash, op_write)[uid % 6](env, uid)


SCENARIOS = (("AI intents", op_ai), ("/api/dashboard", op_dash), ("stock/expense writes", op_write),
             ("PDF/CSV export", op_pdf), ("mixed (all)", op_mixed))


async def load_round(name, fn, n, rounds=3):
    """n foydalanuvchi bir vaqtda; har biri `rounds` marta (to'lqinlar orasida kesh bo'shatiladi)."""
    env = await LoadEnv.create()
    env.moves = {}
    try:
        await op_dash(env, 0)                                         # isitish (import / birinchi render)
        env.db._lock.reset()
        lat, oks = [], []
        t0 = time.perf_counter()
        with RssSampler() as rss:
            for r in range(rounds):
                cache_bus.invalidate_all()
                res = await asyncio.gather(*[_timed(lambda u=u: fn(env, r * 1000 + u)) for u in range(n)])
                oks += [ok for ok, _ in res]
                lat += [ms for _, ms in res]
        wall = time.perf_counter() - t0
        stock = (await env.db.fetchone("SELECT stock FROM t_stock WHERE name='Петля Blum'"))["stock"]
        j = await env.db.fetchone("SELECT coalesce(sum(CASE WHEN kind='in' THEN qty ELSE -qty END), 0) AS net, "
                                  "count(*) AS n FROM t_moves WHERE name='Петля Blum'")
        lock = env.db._lock
        return {"scenario": name, "users": n, "requests": len(lat), "success": 100.0 * sum(oks) / len(oks),
                "avg": statistics.fmean(lat), "p95": pct(lat, .95), "max": max(lat), "rps": len(lat) / wall,
                "rss_peak": rss.peak, "rss_delta": rss.peak - rss.base, "lock_acq": lock.acquires,
                "lock_cont": lock.contended, "lock_wait_max": lock.wait_max * 1000, "stock": stock,
                "journal_net": j["net"], "journal_rows": j["n"],
                "moves": dict(env.moves), "builds": env.dash.builds, "docs": len(env.bot.docs)}
    finally:
        await env.close()


RESULTS = []


class T4Load(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        AA.COOLDOWN = 0
        BOSS_INBOX.clear()

        async def all_rounds():
            out = []
            for name, fn in SCENARIOS:
                for n in LOAD_LEVELS:
                    out.append(await load_round(name, fn, n))
            return out
        RESULTS[:] = run(all_rounds())

    def test_all_requests_succeed(self):
        bad = [(r["scenario"], r["users"], round(r["success"], 1)) for r in RESULTS if r["success"] < 100.0]
        self.assertEqual(bad, [])

    def test_latency_budget(self):
        for r in RESULTS:                                            # 50 ta bir vaqtdagi foydalanuvchida ham
            self.assertLess(r["p95"], 15_000, (r["scenario"], r["users"]))

    def test_stock_integrity_under_concurrent_writes(self):
        for r in RESULTS:                                            # yo'qolgan yangilanish yo'q: qoldiq == jurnal
            self.assertAlmostEqual(r["stock"], SEED_STOCK + r["journal_net"], places=6,
                                   msg=(r["scenario"], r["users"]))
            if r["scenario"].startswith("stock"):
                m = r["moves"]
                self.assertEqual(r["journal_rows"], m.get("inflow", 0) + m.get("outflow", 0))
                self.assertAlmostEqual(r["journal_net"], 5 * m.get("inflow", 0) - 3 * m.get("outflow", 0))

    def test_dashboard_coalesces_identical_reads(self):
        for r in RESULTS:
            if r["scenario"] == "/api/dashboard":
                self.assertLessEqual(r["builds"], 3 * len(TFS) + 1)   # 50 so'rov -> har tf uchun bitta qurish

    def test_every_export_delivered(self):
        for r in RESULTS:
            if r["scenario"] == "PDF/CSV export":
                self.assertEqual(r["docs"], 3 * r["users"])


def print_table() -> None:
    if not RESULTS:
        return
    head = ("Scenario", "Users", "Req", "Success", "Avg ms", "p95 ms", "Max ms", "Req/s", "RSS MB (Δ)",
            "Lock wait/acq", "Max wait ms")
    rows = [(r["scenario"], str(r["users"]), str(r["requests"]), f"{r['success']:.1f}%", f"{r['avg']:.1f}",
             f"{r['p95']:.1f}", f"{r['max']:.1f}", f"{r['rps']:.1f}", f"{r['rss_peak']:.0f} (+{r['rss_delta']:.1f})",
             f"{r['lock_cont']}/{r['lock_acq']}", f"{r['lock_wait_max']:.2f}") for r in RESULTS]
    w = [max(len(h), *(len(x[i]) for x in rows)) for i, h in enumerate(head)]
    line = "| " + " | ".join(h.ljust(w[i]) for i, h in enumerate(head)) + " |"
    print("\n⚡ Load test (simulated Sheets {:.0f} ms, Gemini {:.0f} ms, AI semaphore = 2)".format(
        SHEETS_LATENCY * 1000, GEMINI_LATENCY * 1000))
    print(line)
    print("|" + "|".join("-" * (x + 2) for x in w) + "|")
    for x in rows:
        print("| " + " | ".join(c.ljust(w[i]) for i, c in enumerate(x)) + " |")
    print(f"Process peak RSS: {resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024:.0f} MB")


if __name__ == "__main__":
    prog = unittest.main(argv=[sys.argv[0], "-v"], exit=False)
    print_table()
    sys.exit(0 if prog.result.wasSuccessful() else 1)
