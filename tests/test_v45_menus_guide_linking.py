"""v45: rolga xos menyu / ovozli qo'llanma, «tushunmadim» yo'riqnomasi va rol -> ismga bog'lash zanjiri.

1. 📊 Dashboard Ishchi va Skladchida yo'q (tugma, matn, AI, API); 🎤 Ishchida yo'q, qolganlarda har xil.
2. Boss: ⚙️ Operatsiyalar ichida Kirim / Chiqim / Oziq-ovqat; asosiy vositalar tepada.
3. Aniq buyruq — ortiqcha matnsiz; noaniq — tanlangan tilda qisqa yo'riqnoma.
4–6. Usta -> faqat ustalar, Ishchi -> faqat ishchilar (qator bo'yicha), to'liq ro'yxat, ➕ yaratish; «🔗 Ismni
bog'lash» ham aynan shu tanlagich. Haqiqiy Telegram / Google Sheets ishlatilmaydi.
Run: `python tests/test_v45_menus_guide_linking.py .`"""
import re
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

REPO = sys.argv[1] if len(sys.argv) > 1 and __import__("os").path.isdir(sys.argv[1] + "/app") else "."
sys.path.insert(0, REPO)
sys.path.insert(0, str(Path(__file__).resolve().parent))
import app.handlers  # noqa: E402,F401
import test_v42_workers_holidays_credit as V42  # noqa: E402
from google.genai import types  # noqa: E402

from app.core.permissions import Role  # noqa: E402
from app.handlers import admin, ai_confirm, fallback, linking, master, menus, roles  # noqa: E402
from app.keyboards.callbacks import AccessCb, LnCb, VgCb  # noqa: E402
from app.keyboards.inline import user_card_kb  # noqa: E402
from app.keyboards.reply import all_menu_keys, main_menu_kb, ops_menu_kb, second_menu_kb  # noqa: E402
from app.keyboards.webapp import set_webapp_url  # noqa: E402
from app.locales.texts import TEXTS, all_texts, get_texts  # noqa: E402
from app.services import ai_agent as AA, keyboard_refresh as KR, voice_guide as VG, web_server, webapp_menu  # noqa: E402
from app.services.drafts import Draft  # noqa: E402
from app.services.warehouse import masters_from_directory  # noqa: E402
from app.storage.users import UserRepository  # noqa: E402

run, Msg, Cb, user, fsm, settings, buttons = V42.run, V42.Msg, V42.Cb, V42.user, V42.fsm, V42.settings, V42.buttons
T = get_texts("uz")
LANGS = ("uz", "cyrl", "ru")
VOICE_ROLES = (Role.BOSS, Role.ADMIN, Role.STOREKEEPER, Role.MASTER)
NO_DASH = (Role.STOREKEEPER, Role.MASTER, Role.WORKER)


def labels(*kbs):
    return [b.text for kb in kbs if kb is not None for row in kb.keyboard for b in row]


def plain(s):
    return re.sub(r"<[^>]+>", "", s)


# ============================== 1) Dashboard va 🎤 ==============================
class MenuBot:
    def __init__(self):
        self.calls, self.sent = [], []

    async def set_chat_menu_button(self, chat_id=None, menu_button=None):
        self.calls.append((chat_id, menu_button.type))

    async def send_message(self, uid, text, **kw):
        self.sent.append((uid, text, kw.get("reply_markup")))
        return SimpleNamespace(message_id=1)


class T1DashboardAndVoice(unittest.TestCase):
    def setUp(self):
        set_webapp_url("https://zz.example.com/dashboard")
        self.addCleanup(set_webapp_url, "")

    def test_no_dashboard_on_keyboards(self):
        for lang in LANGS:
            for role in NO_DASH:
                got = labels(main_menu_kb(get_texts(lang), role), second_menu_kb(get_texts(lang), role))
                self.assertFalse([x for x in got if re.search("dashboard|дашборд", x, re.I)], role)

    def test_menu_button_is_explicit_and_global_default_is_reset(self):
        users = [SimpleNamespace(id=i, role=r, lang="uz", is_active=True) for i, r in enumerate(Role, 1)]
        by = {u.id: u.role for u in users}

        async def active():
            return users
        for url in ("https://zz.example.com/dashboard", ""):          # manzil bo'lmasa ham eski tugma olib tashlanadi
            set_webapp_url(url)
            bot = MenuBot()
            run(webapp_menu.sync_all_menu_buttons(bot, SimpleNamespace(list_active=active)))
            self.assertEqual(bot.calls[0], (None, "commands"))
            got = {by[c]: k for c, k in bot.calls[1:]}
            for role in NO_DASH:
                self.assertEqual(got[role], "commands", role)            # «default» emas: u umumiy tugmaga qaytaradi
            for role in (Role.BOSS, Role.ADMIN):
                self.assertEqual(got.get(role), "web_app" if url else None)

    def test_direct_access_is_refused(self):
        self.assertEqual(set(web_server.ALLOWED_ROLES), {Role.BOSS, Role.ADMIN})
        agent = AA.AIAgent("", "", ZoneInfo("Asia/Tashkent"))
        for role in NO_DASH:
            m = Msg("Dashboard")
            m.bot, m.chat = MenuBot(), SimpleNamespace(id=1)
            self.assertFalse(run(fallback.launch_dashboard(m, T, user(role))))
            self.assertEqual([a.text for a in m.answers], [T["no_permission"]])
            self.assertEqual(m.bot.calls, [])
            self.assertNotIn("open_live_dashboard", {x.name for x in agent.tools_for(role)})
            self.assertNotIn("open_live_dashboard", agent._system(role, "uz"))
        for role in (Role.BOSS, Role.ADMIN):
            self.assertIn("open_live_dashboard", {x.name for x in agent.tools_for(role)})

    def test_api_returns_forbidden(self):
        import json
        db_user = user(Role.STOREKEEPER)
        repo = SimpleNamespace(get=lambda uid: V42.W.asyncio.sleep(0, result=db_user))
        orig = web_server.verify_init_data
        web_server.verify_init_data = lambda raw, token: {"id": 1}
        self.addCleanup(setattr, web_server, "verify_init_data", orig)

        class Req(dict):
            headers, query = {}, {}
        auth = web_server.make_authorizer("x", repo)
        self.assertEqual(run(auth(Req())), "forbidden")
        db_user.role = Role.BOSS
        self.assertIsNone(run(auth(Req())))
        self.assertTrue(json)

    def test_voice_button_and_text_per_role(self):
        for lang in LANGS:
            t = get_texts(lang)
            seen = {}
            for role in VOICE_ROLES:
                self.assertIn(t["btn_voice_help"], labels(main_menu_kb(t, role)))
                m = Msg("/voice_help")
                run(roles.voice_help(m, t, user(role), fsm(), SimpleNamespace(enabled=True)))
                a = m.answers[-1]
                seen[role] = a.text
                self.assertIn(a.text.count("<i>"), (3, 4))                # 3–4 ta asosiy misol
                self.assertLess(len(plain(a.text)), 300)
                self.assertLessEqual(len(a.text.splitlines()), 7)
                self.assertEqual([b.text for b in buttons(a.kb)] if a.kb else [],
                                 [t["vg_cat_" + c] for c in VG.categories(role)])
            self.assertEqual(len(set(seen.values())), 4)                   # hamma rolga bitta matn emas
            self.assertNotIn(t["btn_voice_help"], labels(main_menu_kb(t, Role.WORKER), second_menu_kb(t, Role.WORKER)))
        self.assertNotIn("btn_voice_help", all_menu_keys(Role.WORKER))
        m, cb = Msg("/voice_help"), Cb()
        run(roles.voice_help(m, T, user(Role.WORKER), fsm()))
        self.assertEqual(m.answers[-1].text, T["no_permission"])
        run(roles.voice_help_category(cb, VgCb(c="wh"), T, user(Role.WORKER)))
        self.assertEqual((cb.alerts, cb.message.answers), ([T["no_permission"]], []))

    def test_role_content(self):
        core = {r: VG.guide_for(r).core for r in VOICE_ROLES}
        self.assertEqual(core[Role.BOSS][:2], ("report", "debts"))
        self.assertEqual(VG.categories(Role.BOSS)[-1], "ops")              # operatsiyalar — eng pastda
        self.assertTrue({"in", "out", "credit", "att", "sal_set", "hol", "report"} <= set(VG.role_items(Role.ADMIN)))
        self.assertTrue({"find", "in", "out", "credit", "att", "att_all", "hol"} <= set(VG.role_items(Role.STOREKEEPER)))
        self.assertFalse({"debts", "pay", "sal_get", "sal_set", "report"} & set(VG.role_items(Role.STOREKEEPER)))
        self.assertEqual(set(VG.role_items(Role.MASTER)), {"m_take", "find", "m_mine"})

    def test_every_item_is_backed_by_an_allowed_tool(self):
        tools = {"find": "search_products", "low": "low_stock_products", "value": "stock_value", "in": "draft_inflow",
                 "out": "draft_outflow", "credit": "draft_store_purchase", "food": "draft_shop_expense",
                 "report": "period_report", "advice": "get_business_advice", "debts": "get_supplier_debts",
                 "debt_store": "get_supplier_debts", "pay": "draft_store_payment", "sal_get": "payroll_summary",
                 "sal_set": "draft_worker_salary", "att_rep": "attendance_summary", "att": "draft_worker_mark",
                 "att_all": "draft_attendance", "hol": "draft_holidays", "m_take": "draft_outflow", "m_mine": "my_outflows"}
        agent = AA.AIAgent("", "", ZoneInfo("Asia/Tashkent"))
        for role in VOICE_ROLES:
            allowed = {x.name for x in agent.tools_for(role)}
            for item in VG.role_items(role):
                self.assertIn(tools[item], allowed, (role, item))

    def test_examples_parse(self):
        """Qo'llanmadagi misol — haqiqatan ishlaydigan buyruq (0 token tahlilchi yoki usta tahlilchisi)."""
        want = {"in": "draft_inflow", "out": "draft_outflow", "credit": "draft_store_purchase", "sal_get": "payroll_summary",
                "sal_set": "draft_worker_salary", "att": "draft_worker_mark", "hol": "draft_holidays",
                "debts": "get_supplier_debts", "find": "search_products", "food": "draft_shop_expense"}
        for lang in LANGS:
            for item, tool in want.items():
                for ex in get_texts(lang)["vg_" + item].split("|")[2:]:
                    got = AA.parse_short(ex, V42.TODAY, ["Мобах"])
                    self.assertEqual(got and got[0], tool, (lang, ex))
            for ex in get_texts(lang)["vg_m_take"].split("|")[2:]:
                self.assertIsNotNone(master.parse_take(ex), (lang, ex))

    def test_categories_open_in_place(self):
        for lang in LANGS:
            t = get_texts(lang)
            for role in VOICE_ROLES:
                for cat in VG.categories(role):
                    cb = Cb()
                    run(roles.voice_help_category(cb, VgCb(c=cat), t, user(role)))
                    a = cb.message.answers[-1]
                    self.assertIn(t["vg_cat_" + cat], a.text)
                    self.assertLess(len(plain(a.text)), 700)
                    for tag in ("b", "i", "code"):
                        self.assertEqual(a.text.count(f"<{tag}>"), a.text.count(f"</{tag}>"))
                    self.assertEqual([b.text for b in buttons(a.kb)], [t["back"]])
        cb = Cb()                                                          # begona bo'lim -> o'z bosh kartasi
        run(roles.voice_help_category(cb, VgCb(c="ops"), T, user(Role.STOREKEEPER)))
        self.assertTrue(cb.message.answers[-1].text.startswith(T["vg_title"]))


# ============================== 2) klaviaturalar ==============================
class T2Keyboards(unittest.TestCase):
    def test_boss_groups_operations(self):
        for lang in LANGS:
            t = get_texts(lang)
            main = labels(main_menu_kb(t, Role.BOSS))
            for k in ("btn_inflow", "btn_outflow", "btn_shop", "btn_ops_food"):
                self.assertNotIn(t[k], main)
            self.assertEqual(main[:4], [t[k] for k in ("btn_report_ai", "btn_debts", "btn_deficit", "btn_workers")])
            self.assertEqual(main[4:6], [t["btn_ops"], t["btn_voice_help"]])
            self.assertEqual(labels(ops_menu_kb(t, Role.BOSS)),
                             [t[k] for k in ("btn_inflow", "btn_outflow", "btn_ops_food", "btn_ops_back")])
        self.assertEqual(labels(ops_menu_kb(T, Role.BOSS)),
                         ["📥 Kirim", "📤 Chiqim", "🍽 Oziq-ovqat xarajatlari", "⬅️ Orqaga"])

    def test_ops_handler_and_labels_routed(self):
        m = Msg(T["btn_ops"])
        run(menus.open_ops(m, T, user(Role.BOSS), fsm()))
        self.assertIn("🍽 Oziq-ovqat xarajatlari", labels(m.answers[-1].kb))
        for role in (Role.ADMIN, Role.STOREKEEPER, Role.MASTER, Role.WORKER):
            self.assertIsNone(ops_menu_kb(T, role))
            m = Msg(T["btn_ops"])
            run(menus.open_ops(m, T, user(role), fsm()))
            self.assertEqual(m.answers[-1].text, T["no_permission"])
        for lang in LANGS:                                                  # 🍽 nomi 🥗 bo'limini ochadi, eski nom ham
            self.assertIn(get_texts(lang)["btn_ops_food"], all_texts("btn_shop"))
            self.assertIn(get_texts(lang)["btn_shop"], all_texts("btn_shop"))

    def test_priorities(self):
        keys = {r: all_menu_keys(r) for r in Role}
        self.assertEqual(keys[Role.ADMIN][:4], ["btn_inflow", "btn_outflow", "btn_debts", "btn_attendance"])
        self.assertEqual(keys[Role.STOREKEEPER][:3], ["btn_inflow", "btn_outflow", "btn_attendance"])
        self.assertEqual(keys[Role.MASTER][0], "btn_m_take")
        self.assertEqual(keys[Role.WORKER][0], "btn_my")
        for role in VOICE_ROLES:
            self.assertEqual(labels(main_menu_kb(T, role))[-1], T["btn_voice_help"])   # yordam — eng pastda

    def test_ops_change_alters_boss_signature_only(self):
        from app.keyboards import reply
        boss, sk = user(Role.BOSS), user(Role.STOREKEEPER)
        a = KR.user_signature("https://x.example/a", boss), KR.user_signature("https://x.example/a", sk)
        orig = dict(reply._OPS)
        try:
            reply._OPS[Role.BOSS] = ("btn_inflow",)
            b = KR.user_signature("https://x.example/a", boss), KR.user_signature("https://x.example/a", sk)
        finally:
            reply._OPS.update(orig)
        self.assertNotEqual(a[0], b[0])
        self.assertEqual(a[1], b[1])

    def test_non_admins_get_no_broadcast(self):
        users = [SimpleNamespace(id=i, role=r, lang="uz", is_active=True, phone="1", last_kb_sig="old")
                 for i, r in enumerate(Role, 1)]
        sigs = {}

        async def active():
            return users

        async def set_sig(uid, sig):
            sigs[uid] = sig
        bot = MenuBot()
        run(KR.refresh_keyboards(bot, SimpleNamespace(list_active=active, set_kb_sig=set_sig), "https://x.example/a"))
        self.assertEqual([u for u, _t, _k in bot.sent], [u.id for u in users if u.role == Role.ADMIN])

    def test_cyrillic_yo_apostrophe(self):
        self.assertEqual(TEXTS["cyrl"]["btn_attendance"], "📝 Йўқлама")
        self.assertIn("📝 Ёъқлама", all_texts("btn_attendance"))            # telefonda qolgan eski tugma ishlaydi
        self.assertFalse([k for k, v in TEXTS["cyrl"].items() if "ёъ" in str(v).lower()])


# ============================== 3) yo'riqnoma ==============================
class Gem:
    """Skriptli model: har bir chaqiruvga navbatdagi javob — (vosita, argumentlar) yoki matn."""

    def __init__(self, *steps):
        self.steps = list(steps)
        self.aio = SimpleNamespace(models=SimpleNamespace(generate_content=self._gen))

    async def _gen(self, model, contents, config):
        s = self.steps.pop(0)
        if isinstance(s, str) or s is None:
            return SimpleNamespace(function_calls=None, text=s, candidates=[])
        name, args = s
        part = types.Part.from_function_call(name=name, args=args)
        return SimpleNamespace(function_calls=[SimpleNamespace(name=name, args=args)], text=None, candidates=[
            SimpleNamespace(content=types.Content(role="model", parts=[part]))])


class T3Hints(V42.Base):
    def ask(self, text, *steps, role=Role.ADMIN, lang="uz"):
        agent = AA.AIAgent("", "fake", ZoneInfo("Asia/Tashkent"), client=Gem(*steps), attendance=self.svc)
        AA.COOLDOWN = 0
        return run(agent.ask(1, role, lang, text=text))

    def test_clear_command_has_no_coaching(self):
        r = self.ask("Behruz oyligi 3 mln", ("draft_worker_salary", {"worker": "Behruz", "new_salary": "3 mln"}))
        self.assertEqual((len(r.drafts), r.text, r.unclear), (1, "", False))
        m = Msg("Behruz oyligi 3 mln")
        m.voice = m.audio = m.photo = m.caption = None
        m.bot, m.chat = SimpleNamespace(), SimpleNamespace(id=1)

        class Agent:
            enabled = True

            async def ask(self, *a, **kw):
                return r
        orig = fallback.Thinking
        fallback.Thinking = _NoThinking
        self.addCleanup(setattr, fallback, "Thinking", orig)
        run(fallback._ask_ai(m, T, user(Role.ADMIN), fsm(), Agent()))
        self.assertEqual(len(m.answers), 1)                                 # faqat karta
        self.assertIn("Behruz", m.answers[0].text)
        self.assertNotIn("🤔", m.answers[0].text)

    def test_clear_answer_is_left_alone(self):
        r = self.ask("Behruz oyligi", ("payroll_summary", {"worker": "Behruz"}), "Behruz: **2,000,000 uzs**")
        self.assertEqual((r.text, r.unclear), ("Behruz: <b>2,000,000 uzs</b>", False))

    def test_unclear_uses_model_hint_or_structured_fallback(self):
        ok = "Nechta kelganini tushunmadim. Shunday ayting: «Petlya 10 ta 5000 keldi»."
        r = self.ask("petlya keldi anaqa", ok)
        self.assertEqual((r.text, r.unclear), (ok, True))
        for lang, bad in (("uz", "Не понял команду, повторите пожалуйста"), ("cyrl", "Tushunmadim, qaytadan ayting"),
                          ("ru", "Tushunmadim, qaytadan ayting"), ("uz", None), ("ru", "x" * 700)):
            r = self.ask("petlya keldi anaqa", bad, lang=lang)
            t = get_texts(lang)
            self.assertEqual(r.text, VG.hint_text(t, Role.ADMIN, "petlya keldi anaqa"), (lang, bad))
            self.assertIn("10", r.text)
            self.assertFalse(VG.wrong_script(r.text, lang))

    def test_failed_tool_gives_hint(self):
        r = self.ask("davomat anaqa", ("draft_worker_mark", {"worker": "", "status": "?"}), None)
        self.assertTrue(r.unclear)
        self.assertEqual(r.text, VG.hint_text(T, Role.ADMIN, "davomat anaqa"))

    def test_hint_is_short_role_aware_and_in_language(self):
        texts = {"uz": "petlya keldi", "cyrl": "петля келди", "ru": "петля пришла"}
        for lang, said in texts.items():
            t = get_texts(lang)
            h = VG.hint_text(t, Role.STOREKEEPER, said)
            self.assertLessEqual(len(h.splitlines()), 3)
            self.assertLess(len(plain(h)), 220)
            self.assertIn(t["vg_in"].split("|")[2], h)
            self.assertFalse(VG.wrong_script(h, lang))
            denied = VG.hint_text(t, Role.MASTER, said)                      # usta kirim qila olmaydi
            self.assertEqual(denied, t["hint_role_only"])          # boshqa mavzu misoli yo'q
        self.assertEqual(VG.hint_text(T, Role.WORKER, "petlya keldi"), "")
        self.assertTrue(VG.hint_text(T, Role.BOSS, "asdf qwer").startswith(T["hint_none"]))
        self.assertIn("Behruz oyligi 3 mln", VG.hint_text(T, Role.ADMIN, "behruz oyligi 3 qil"))
        self.assertIn("Hamma keldi", VG.hint_text(T, Role.STOREKEEPER, "hamma keldimi yo'qmi"))

    def test_fallback_without_ai(self):
        for lang, said in (("uz", "petlya keldi"), ("cyrl", "петля келди"), ("ru", "петля пришла")):
            t = get_texts(lang)
            m = Msg(said)
            m.voice = m.audio = m.photo = None
            run(fallback.unknown_message(m, t, user(Role.ADMIN), fsm()))
            self.assertEqual(m.answers[-1].text, VG.hint_text(t, Role.ADMIN, said, ai_on=False))
            self.assertIn(t["vh_off"], m.answers[-1].text)
        m = Msg("salom")
        m.voice = m.audio = m.photo = None
        run(fallback.unknown_message(m, T, user(Role.WORKER), fsm()))
        self.assertEqual(m.answers[-1].text, T["unknown_command"])

    def test_master_missing_quantity(self):
        m = Msg("petlya oldim")
        run(master.free_text(m, T, fsm(), None, None, user(Role.MASTER)))
        self.assertIn("2 ta petlya oldim", m.answers[-1].text)

    def test_system_prompt_rules(self):
        agent = AA.AIAgent("", "", ZoneInfo("Asia/Tashkent"))
        for lang, name in (("uz", "Uzbek in LATIN"), ("cyrl", "Uzbek in CYRILLIC"), ("ru", "Russian")):
            for role in VOICE_ROLES:
                s = agent._system(role, lang)
                self.assertIn("NO COACHING", s)
                self.assertIn(f"ALWAYS reply in {name}", s)
                self.assertIn(VG.phrasings(get_texts(lang), role), s)


class _NoThinking:
    def __init__(self, *a):
        self.waiting = None

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


# ============================== 4–6) rol -> ismga bog'lash ==============================
MASTERS = [f"Usta {i}" for i in range(1, 41)] + ["Самад уста"]


class Wh:
    """Справочник: «Мастера» + «Ответственные» ustunlari (haqiqiy `masters_from_directory` bilan o'qiladi)."""

    def __init__(self, names=MASTERS):
        self.rows = [["Мастера", "Ответственные"]] + [[n, ""] for n in names]
        self.rows += [["самад  УСТА", "MISHKAT ADMIN"], ["Корректировка остатка (-)", "XON"], ["", "Behruz"]]
        self.fail = False

    async def masters(self):
        if self.fail:
            raise RuntimeError("sheets down")
        return masters_from_directory(self.rows)

    directory = None

    async def add_directory_value(self, kind, value):
        assert kind == "master"
        if value.casefold() in [m.casefold() for m in await self.masters()]:
            return False
        self.rows.append([value, ""])
        return True

    async def sync_responsible(self, names):
        return 0


class Linking(V42.Base):
    def setUp(self):
        super().setUp()
        self.repo = UserRepository(self.db)
        self.wh, self.bot, self.me = Wh(), MenuBot(), user(Role.ADMIN, 1)
        self.kw = dict(warehouse=self.wh, attendance=self.svc, settings=settings())
        self.state = fsm()

    def person(self, uid=50, role=None):
        run(self.repo.create_pending(uid, "Ali <Valiyev>", None, "ru"))
        if role is not None:
            run(self.repo.activate(uid, role))
        return uid

    def approve(self, role, uid=50):
        cb = Cb()
        run(admin.approve(cb, AccessCb(action="approve", uid=self.person(uid), role=role.value), T, self.repo, self.bot,
                          **self.kw))
        return cb

    def change(self, role, uid=50, old=Role.BOSS):
        cb = Cb()
        run(admin.change_role(cb, AccessCb(action="set", uid=self.person(uid, old), role=role.value), T, self.me,
                              self.repo, self.bot, **self.kw))
        return cb

    def pages(self, kb, kind, uid=50):
        """Barcha sahifalardagi bog'lash tugmalari: [(matn, LnCb)]."""
        out, page = [], 0
        while True:
            items = [(b.text, LnCb.unpack(b.callback_data)) for b in buttons(kb) if b.callback_data.startswith("ln:")]
            out += [(x, c) for x, c in items if c.a == "set"]
            self.assertIn(T["lk_new_" + kind], [x for x, _c in items])
            nav = [c.p for x, c in items if c.a == "ls" and x == "➡️"]
            if not nav or nav[0] == 0:
                return out
            page = nav[0]
            cb = Cb()
            run(linking.show_page(cb, LnCb(a="ls", uid=uid, k=kind, p=page), T, self.repo, self.state, **self.kw))
            kb = cb.message.answers[-1].kb

    def press(self, c, handler=None, **extra):
        cb = Cb()
        run((handler or linking.set_link)(cb, c, T, self.me, self.repo, self.state, **self.kw, **extra))
        return cb

    def assert_masters_only(self, a, uid=50):
        self.assertIn("Qaysi ustaga biriktirmoqchisiz?", a.text)
        got = self.pages(a.kb, "m", uid)
        self.assertEqual([x for x, _c in got], MASTERS)                    # to'liq, takrorsiz, tizim qatorisiz
        self.assertFalse({"Behruz", "MISHKAT ADMIN", "Санжар"} & {x for x, _c in got})
        return got

    def assert_workers_only(self, a, uid=50):
        self.assertIn("Qaysi ishchiga biriktirmoqchisiz?", a.text)
        got = self.pages(a.kb, "w", uid)
        self.assertEqual([c.r for _x, c in got], list(range(32, 39)))
        self.assertEqual([x for x, _c in got], ["Ali", "Behruz", "Furqat", "Санжар · 35-qator", "Olmosh", "Komil",
                                                 "Sanjar · 38-qator"])
        self.assertFalse(set(MASTERS) & {x for x, _c in got})
        return got

    def test_master_picker_opens_on_approve_and_role_change(self):
        for flow, uid in ((self.approve, 50), (self.change, 51)):
            cb = flow(Role.MASTER, uid)
            a = cb.message.answers[-1]
            self.assertIn("Ali &lt;Valiyev&gt;", a.text)
            got = self.assert_masters_only(a, uid)
            self.press(got[-1][1])
            self.assertEqual(run(self.repo.get(uid)).master_name, "Самад уста")
        self.assertEqual([x[0] for x in self.bot.sent], [50, 51])           # foydalanuvchiga rol xabari ham boradi

    def test_worker_picker_opens_on_approve_and_role_change(self):
        for flow, uid, row, name in ((self.approve, 50, 38, "Sanjar"), (self.change, 51, 35, "Санжар")):
            got = self.assert_workers_only(flow(Role.WORKER, uid).message.answers[-1], uid)
            self.press(next(c for _x, c in got if c.r == row))
            self.assertEqual(run(self.repo.get(uid)).worker_name, name)

    def test_long_worker_list_is_paginated(self):
        dec = V42.W._block("Декабрь", 31, [(f"Ishchi {i:02d}", 2000000) for i in range(1, 38)], 1)
        self.kw["attendance"] = self.svc = self.service(V42.Ws("Davomat 2026", dec))
        got = self.pages(self.approve(Role.WORKER).message.answers[-1].kb, "w")
        self.assertEqual([x for x, _c in got], [f"Ishchi {i:02d}" for i in range(1, 38)])
        self.assertTrue(all(len(c.pack().encode()) <= 64 for _x, c in got))

    def test_other_roles_do_not_open_picker(self):
        for i, role in enumerate((Role.BOSS, Role.STOREKEEPER)):
            a = self.approve(role, 60 + i).message.answers[-1]
            self.assertEqual(a.text, T["approved_text"].format(name="Ali &lt;Valiyev&gt;", role=T["role_" + role.value]))
            self.assertIsNone(a.kb)

    def test_ai_confirmed_role_change_chains_too(self):
        self.person(50)
        self.person(51, Role.BOSS)
        for uid, kind, role, check in ((50, "user_approve", Role.MASTER, self.assert_masters_only),
                                       (51, "user_set_role", Role.WORKER, self.assert_workers_only)):
            d = Draft("d%d" % uid, 1, kind, {"uid": uid, "role": role.value}, "karta")
            ok, _res = run(ai_confirm.run_confirmed(d, T, self.me, bot=self.bot, repo=self.repo, **self.kw))
            self.assertTrue(ok)
            m = Msg()
            run(ai_confirm._chain_linking(m, T, d, self.repo, self.wh, self.svc, settings()))
            check(m.answers[-1], uid)

    def test_standalone_button_reuses_picker(self):
        for uid, role, check in ((50, Role.MASTER, self.assert_masters_only), (51, Role.WORKER, self.assert_workers_only)):
            target = run(self.repo.get(self.person(uid, role)))
            btn = next(b for b in buttons(user_card_kb(T, target, is_self=False)) if b.text == T["btn_link"])
            cb = Cb()
            run(linking.open_from_card(cb, AccessCb.unpack(btn.callback_data), T, self.repo, self.state, **self.kw))
            a = cb.message.answers[-1]
            got = check(a, uid)
            self.press(got[0][1])
            cb = Cb()                                                        # qayta ochilganda joriy bog'lanish belgilanadi
            run(linking.open_from_card(cb, AccessCb.unpack(btn.callback_data), T, self.repo, self.state, **self.kw))
            self.assertIn("✅ " + got[0][0], [b.text for b in buttons(cb.message.answers[-1].kb)])

    def test_create_master_inline(self):
        self.approve(Role.MASTER)
        self.press_new("m")
        m = Msg("Olimjon")
        run(linking.take_name(m, T, self.me, self.repo, self.state, **self.kw))
        self.assertIn("Olimjon", run(self.wh.masters()))
        self.assertEqual(run(self.repo.get(50)).master_name, "Olimjon")
        self.assertIn("Olimjon", m.answers[-1].text)
        self.assertIsNone(run(self.state.get_state()))

    def press_new(self, kind):
        cb = Cb()
        run(linking.start_new(cb, LnCb(a="new", uid=50, k=kind), T, self.repo, self.state))
        self.assertEqual(run(self.state.get_state()), linking.LinkSt.name.state)
        return cb

    def test_similar_master_offers_link_first(self):
        self.approve(Role.MASTER)
        self.press_new("m")
        m = Msg("Samad usta")                                               # «Самад уста» bor — dublikat yaratilmaydi
        run(linking.take_name(m, T, self.me, self.repo, self.state, **self.kw))
        self.assertIsNone(run(self.repo.get(50)).master_name)
        same = LnCb.unpack(buttons(m.answers[-1].kb)[0].callback_data)
        n = len(self.wh.rows)
        self.press(same)
        self.assertEqual(run(self.repo.get(50)).master_name, "Самад уста")
        self.assertEqual(len(self.wh.rows), n)

    def test_create_worker_inline(self):
        self.approve(Role.WORKER)
        self.press_new("w")
        m = Msg("Nodir")
        run(linking.take_name(m, T, self.me, self.repo, self.state, **self.kw))
        self.assertIn("2,000,000 uzs", m.answers[-1].text)
        m = Msg("2.5 mln")
        run(linking.take_salary(m, T, self.me, self.repo, self.state, **self.kw))
        roster = run(self.svc.roster(V42.TODAY))
        self.assertEqual((roster.names[-1], roster.salaries[-1], roster.rows[-1]), ("Nodir", 2500000, 39))
        self.assertEqual(run(self.repo.get(50)).worker_name, "Nodir")

    def test_exact_duplicate_worker_is_not_created(self):
        self.approve(Role.WORKER)
        self.press_new("w")
        m = Msg("behruz")
        run(linking.take_name(m, T, self.me, self.repo, self.state, **self.kw))
        acts = [LnCb.unpack(b.callback_data).a for b in buttons(m.answers[-1].kb)]
        self.assertNotIn("force", acts)
        self.assertEqual(len(run(self.svc.roster(V42.TODAY)).names), 7)

    def test_bad_names_and_menu_escape(self):
        self.approve(Role.MASTER)
        self.press_new("m")
        for bad in ("A", "=1", "123", "x" * 61, "Корректировка остатка (-)"):
            m = Msg(bad)
            run(linking.take_name(m, T, self.me, self.repo, self.state, **self.kw))
            self.assertEqual(m.answers[-1].text, T["lk_name_bad"], bad)
        from aiogram.dispatcher.event.bases import SkipHandler
        with self.assertRaises(SkipHandler):
            run(linking.leave_on_menu(Msg(T["btn_inflow"]), self.state))
        self.assertIsNone(run(self.state.get_state()))

    def test_stale_button_never_links_wrong_person(self):
        got = self.assert_workers_only(self.approve(Role.WORKER).message.answers[-1])
        furqat = next(c for x, c in got if x == "Furqat")
        run(self.svc.remove_worker(V42.TODAY, 33, "Behruz"))                 # qatorlar surildi: 34 — endi «Санжар»
        cb = self.press(furqat)
        self.assertIsNone(run(self.repo.get(50)).worker_name)
        self.assertEqual(cb.alerts[0], T["lk_changed"])

    def test_wrong_role_and_identical_names(self):
        got = self.assert_workers_only(self.approve(Role.WORKER).message.answers[-1])
        self.assertEqual(self.press(LnCb(a="set", uid=50, k="m", h="0")).alerts, [T["lk_wrong_role"]])
        self.row(35)[0] = "Sanjar"                                           # ikki qator aynan bir xil yozilgan
        cb = self.press(next(c for _x, c in got if c.r == 38))
        self.assertIsNone(run(self.repo.get(50)).worker_name)
        self.assertIn("2 ta qatorda", cb.alerts[0])

    def test_read_error_is_not_shown_as_empty(self):
        self.wh.fail = True
        a = self.approve(Role.MASTER).message.answers[-1]
        self.assertIn(T["lk_error"], a.text)
        self.assertIn(T["lk_btn_retry"], [b.text for b in buttons(a.kb)])
        self.assertEqual(run(self.repo.get(50)).role, Role.MASTER)            # rol baribir saqlangan

    def test_texts_in_all_languages(self):
        for lang in LANGS:
            t = get_texts(lang)
            for k in [k for k in TEXTS["uz"] if k.startswith(("lk_", "vg_", "hint_"))]:
                self.assertTrue(t[k], (lang, k))
                self.assertEqual(sorted(re.findall(r"\{(\w+)", t[k])), sorted(re.findall(r"\{(\w+)", T[k])), (lang, k))


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]], verbosity=1)
