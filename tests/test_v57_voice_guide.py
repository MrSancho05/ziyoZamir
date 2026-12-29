"""v57–v58: 🎤 «Ovozli buyruqlar» — rolga xos bo'limlar, sahifada ≤3 karta, sizib chiqishsiz va eskirmasin."""
import html
import re
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import app.handlers  # noqa: E402,F401
import build_voice_doc as DOC  # noqa: E402
import test_v43_sync_voice_dates as V43  # noqa: E402
import test_voice_ai_upgrades as VA  # noqa: E402
from bot_env import World  # noqa: E402

from app.core.permissions import Role  # noqa: E402
from app.locales.texts import TEXTS, get_texts  # noqa: E402
from app.locales.voice_cards import VOICE_RU, VOICE_UZ  # noqa: E402
from app.handlers import roles  # noqa: E402
from app.services import ai_agent as AA, voice_guide as VG  # noqa: E402

run = V43.run
LANGS = ("uz", "cyrl", "ru")
VOICE_ROLES = (Role.ADMIN, Role.BOSS, Role.STOREKEEPER, Role.MASTER)


def agent():
    return AA.AIAgent("", "", ZoneInfo("Asia/Tashkent"))


def plain(text):
    return html.unescape(re.sub(r"<[^>]+>", "", text))


def all_pages(t, role):
    return [(c, p, VG.category_text(t, role, c, p))
            for c in VG.categories(role) + ["info"] for p in range(VG.pages(role, c))]


def section(t, role):
    return "\n\n".join(text for _c, _p, text in all_pages(t, role))


GLUED = (r"[,;:!?»][A-Za-zА-Яа-яЁёЎўҚқҒғҲҳ«]",                    # tinish belgisidan keyin bo'shliq yo'q
         r"[a-zа-яёўқғҳ]\.[A-ZА-ЯЁЎҚҒҲ]",                          # «keladi.Bot»
         r"[\U0001F300-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF]\ufe0f?[A-Za-zА-Яа-яЁёЎў0-9«]",   # «🎙Namuna»
         r"\S{30,}")                                               # uzun yopishgan so'z


def buttons_of(markup):
    return [[b.text for b in row] for row in markup.inline_keyboard]


class Permissions(unittest.TestCase):
    def test_no_card_leaks_to_a_role_without_the_tool(self):
        a = agent()
        for role in VOICE_ROLES:
            allowed = {x.name for x in a.tools_for(role)}
            for item in VG.card_items(role):
                for tool in VG.CARD_TOOLS[item]:
                    self.assertIn(tool, allowed, (role, item))

    def test_every_tool_of_a_role_has_a_card(self):
        """Yangi imkoniyat qo'shilib, qo'llanma unutilsa — shu test yiqiladi."""
        a = agent()
        for role in VOICE_ROLES:
            shown = {tool for item in VG.card_items(role) for tool in VG.CARD_TOOLS[item]}
            self.assertEqual({x.name for x in a.tools_for(role)} - shown, set(), role)

    def test_role_categories(self):
        cats = {r: VG.categories(r) for r in VOICE_ROLES}
        self.assertNotIn("debt", cats[Role.STOREKEEPER])
        self.assertNotIn("products", cats[Role.BOSS])
        self.assertEqual(cats[Role.MASTER], ["out", "stock", "ops"])
        self.assertEqual(VG.categories(Role.WORKER), [])
        self.assertEqual(VG.card_items(Role.MASTER), ["m_take", "m_many", "find", "low", "cat_list", "lang", "guide"])
        for lang in LANGS:
            t = get_texts(lang)
            self.assertEqual(VG.overview_text(t, Role.WORKER), "")
            for item in ("pay", "close_all", "users"):                  # begona misol matnda ham yo'q
                self.assertNotIn(t["vc_" + item].split("§")[1], section(t, Role.STOREKEEPER))


class Cards(unittest.TestCase):
    def test_hub_is_only_a_header_and_category_buttons(self):
        for lang in LANGS:
            t = get_texts(lang)
            for role in VOICE_ROLES:
                text = VG.overview_text(t, role)
                self.assertEqual(text, t["vg_title"] + "\n\n" + t["vg_hint"])
                self.assertLess(len(plain(text)), 100)
                self.assertNotIn("«", text)                                    # buyruqlar ro'yxati yo'q
                rows = roles.voice_help_kb(t, role).inline_keyboard
                self.assertTrue(all(len(row) <= 2 for row in rows))
                self.assertEqual([b.text for row in rows[:-1] for b in row],
                                 [t["vg_cat_" + c] for c in VG.categories(role) + ["info"]])

    def test_pages_are_small_spaced_and_nothing_is_lost(self):
        for lang in LANGS:
            t = get_texts(lang)
            for role in VOICE_ROLES:
                numbers = {}
                for cat, page, text in all_pages(t, role):
                    head, *blocks = text.split("\n\n")
                    self.assertEqual(head, f"<b>{t['vg_cat_' + cat]}</b>")
                    self.assertTrue(1 <= len(blocks) <= 3, (lang, role, cat, page))
                    self.assertLess(len(plain(text).encode("utf-16-le")) // 2, 700, (lang, role, cat, page))
                    self.assertNotRegex(text, r"[{}§]")
                    for tag in ("b", "i"):
                        self.assertEqual(text.count(f"<{tag}>"), text.count(f"</{tag}>"))
                    for rx in GLUED:
                        self.assertNotRegex(plain(text), rx, (lang, role, cat, page))
                    if cat == "info":
                        continue
                    for block in blocks:                                       # aniq 3 qisqa qator
                        lines = block.split("\n")
                        self.assertEqual(len(lines), 3, block)
                        self.assertRegex(lines[0], r"^<b>\d+\. .+</b>$")
                        self.assertTrue(lines[1].startswith(f"<i>{t['vg_sample']}:</i> «"), block)
                        self.assertTrue(lines[2].startswith(f"<i>{t['vg_then']}:</i> "), block)
                        numbers.setdefault(cat, []).append(int(lines[0][3:].split(".")[0]))
                for cat, items in VG.CARDS[role]:                              # raqamlar uzluksiz, hammasi bor
                    self.assertEqual(numbers[cat], list(range(1, len(items) + 1)), (role, cat))
                shown = section(t, role)
                for item in VG.card_items(role):
                    self.assertIn(VG._fill(t, t["vc_" + item]).split("§")[1], shown, (lang, item))

    def test_no_missing_keys(self):
        self.assertEqual(set(VOICE_UZ), set(VOICE_RU))
        for key in VOICE_UZ:
            for lang in ("uz", "cyrl", "ru"):
                self.assertTrue(TEXTS[lang].get(key), (lang, key))
            self.assertEqual(sorted(re.findall(r"\{\w+\}", VOICE_UZ[key])),
                             sorted(re.findall(r"\{\w+\}", VOICE_RU[key])), key)
        for item in VG.CARD_TOOLS:
            self.assertIn("vc_" + item, VOICE_UZ)

    def test_latest_features_are_described(self):
        t = get_texts("uz")
        store, admin = section(t, Role.STOREKEEPER), section(t, Role.ADMIN)
        for want in ("💳 Qarzga", "✅ To'langan", "➕ Yangi do'kon", "✅ Hammasini saqlash", "↩️ Bekor qilish",
                     "📄 PDF yuklab olish", "naqdga olinganlarni ko'rsat", "karta to'lovlari", "Asilga yozilgan",
                     "ZZM", "Oziq-ovqat", "Tanqis mahsulotlar", "kirimini o'chir", "chiqimni o'zgartir",
                     "rus tiliga", "Кириллга ўт", "Lotinga o't", "Bugun hamma keldi"):
            self.assertIn(want, store, want)
        for want in ("Furnimaks qarzi qancha?", "Shuning 500 mingini yop", "noyabr oyi", "tashqari", "Dashboard"):
            self.assertIn(want, admin, want)
        self.assertIn("Bugungi yo'qlamani ko'rsat", section(t, Role.BOSS))
        self.assertIn("umuman bormaydi", store)

    def test_parsed_examples(self):
        """Gemini'siz ishlaydigan namunalar haqiqatan tanilsin."""
        from app.services import lang_switch, pay_report
        sample = lambda item: get_texts("uz")["vc_" + item].split("§")[1].strip("«»")
        for item in ("pay_naqd", "pay_karta", "pay_qarz", "pay_actor"):
            self.assertIsNotNone(pay_report.parse_query(sample(item), V43.date(2026, 12, 29), ["З-З-М", "Асил"]), item)
        self.assertEqual(lang_switch.detect("Tilni rus tiliga o'zgartir"), "ru")
        self.assertTrue(VG.is_guide_request(sample("guide")))


class Document(unittest.TestCase):
    def test_doc_is_built_from_the_cards(self):
        self.assertEqual(DOC.DOC.read_text(encoding="utf-8"), DOC.build(),
                         "python scripts/build_voice_doc.py ni ishga tushiring")

    def test_standing_rule_in_claude_md(self):
        rules = (ROOT / "CLAUDE.md").read_text(encoding="utf-8")
        for want in ("MUST update that role's voice command guide", "docs/AI_VOICE_GUIDE_UZ.md", "same commit",
                     "Never read, print, or inspect `.env`"):
            self.assertIn(want, rules)


class Opening(World):
    ASKS = ("Nima deya olaman?", "Ovozli buyruqlar", "нима дея оламан", "Что я могу сказать?", "Голосовые команды")

    def test_is_guide_request(self):
        for said in self.ASKS:
            self.assertTrue(VG.is_guide_request(said), said)
        for said in ("petlya nima bo'ladi", "nima keldi", "Ovozli buyruqlar bilan 2 ta petlya oldim", ""):
            self.assertFalse(VG.is_guide_request(said), said)

    def opened(self, phone, role):
        t = get_texts("uz")
        self.assertTrue(phone.last.text.startswith(VG.overview_text(t, role)))
        self.assertEqual(phone.labels(phone.last)[:len(VG.categories(role)) + 1],
                         [t["vg_cat_" + c] for c in VG.categories(role) + ["info"]])

    def test_typed_question_opens_the_guide_without_gemini(self):
        self.agent._client = None
        for role in VOICE_ROLES:
            p = self.phone(role)
            p.say("Nima deya olaman?")
            self.opened(p, role)
        w = self.phone(Role.WORKER)
        w.say("Nima deya olaman?")
        self.assertNotIn(get_texts("uz")["vg_title"], w.text)

    def test_pagination_buttons_walk_every_page(self):
        t = get_texts("uz")
        p = self.phone(Role.ADMIN)
        p.say("Nima deya olaman?")
        hub = p.last
        p.tap(t["vg_cat_debt"], hub)
        total = VG.pages(Role.ADMIN, "debt")
        self.assertEqual(total, 5)
        self.assertEqual(buttons_of(hub.kb), [[t["vg_prev"], "1/5", t["vg_next"]], [t["vg_back_cats"]]])
        p.tap(t["vg_next"], hub)
        self.assertEqual(hub.text, VG.category_text(t, Role.ADMIN, "debt", 1))
        p.tap("2/5", hub)                                                  # o'zini qayta ochish — xato emas
        self.assertEqual(hub.text, VG.category_text(t, Role.ADMIN, "debt", 1))
        p.tap(t["vg_prev"], hub)
        p.tap(t["vg_prev"], hub)                                           # boshidan orqaga — oxirgi sahifa
        self.assertEqual(hub.text, VG.category_text(t, Role.ADMIN, "debt", total - 1))
        p.tap(t["vg_back_cats"], hub)
        self.assertEqual(hub.text, VG.overview_text(t, Role.ADMIN, True))
        p.tap(t["vg_cat_out"], hub)                                        # 2 ta karta — sahifalash yo'q
        self.assertEqual(buttons_of(hub.kb), [[t["vg_back_cats"]]])

    def test_not_modified_is_ignored_and_foreign_page_returns_to_hub(self):
        from aiogram.exceptions import TelegramBadRequest
        from app.handlers import roles as R
        from app.keyboards.callbacks import VgCb
        t, edits = get_texts("uz"), []

        async def edit_text(text, **_kw):
            edits.append(text)
            raise TelegramBadRequest(method=None, message="Bad Request: message is not modified")

        async def answer(*_a, **_kw):
            return None
        cb = SimpleNamespace(answer=answer, message=SimpleNamespace(edit_text=edit_text))
        who = SimpleNamespace(role=Role.STOREKEEPER)
        for data in ("in.1", "debt.3", "in.99", "in.x"):
            run(R.voice_help_category(cb, VgCb(c=data), t, who))
        self.assertEqual(edits[1], VG.overview_text(t, Role.STOREKEEPER, False))
        self.assertEqual(edits[2], VG.category_text(t, Role.STOREKEEPER, "in", 2))
        self.assertEqual(edits[3], VG.category_text(t, Role.STOREKEEPER, "in", 0))

    def test_voice_question_opens_the_guide(self):
        AA.COOLDOWN, old = 0.0, AA.COOLDOWN
        self.addCleanup(setattr, AA, "COOLDOWN", old)
        self.agent._client = VA.FakeGemini(speech="Menga nimalar qila olishimni ko'rsat.",
                                           script={"olishimni": [("show_voice_guide", {})]})
        for role in (Role.STOREKEEPER, Role.MASTER):
            p = self.phone(role)
            p.say("Menga nimalar qila olishimni ko'rsat.")
            self.opened(p, role)


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]], verbosity=1)
