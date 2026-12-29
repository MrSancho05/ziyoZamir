"""v57: 🎤 «Ovozli buyruqlar» — rolga xos bo'limlar, 3 qatorli kartalar, sizib chiqishsiz va eskirmasin."""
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
from app.services import ai_agent as AA, voice_guide as VG  # noqa: E402

run = V43.run
LANGS = ("uz", "cyrl", "ru")
VOICE_ROLES = (Role.ADMIN, Role.BOSS, Role.STOREKEEPER, Role.MASTER)


def agent():
    return AA.AIAgent("", "", ZoneInfo("Asia/Tashkent"))


def plain(text):
    return html.unescape(re.sub(r"<[^>]+>", "", text))


def section(t, role):
    return "\n".join(VG.category_text(t, role, c) for c in VG.categories(role))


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
                self.assertNotIn(t["vc_" + item].split("§")[2], section(t, Role.STOREKEEPER))


class Cards(unittest.TestCase):
    def test_every_card_has_when_sample_and_result(self):
        for lang in LANGS:
            t = get_texts(lang)
            for role in VOICE_ROLES:
                for item in VG.card_items(role):
                    parts = t["vc_" + item].split("§")
                    self.assertEqual(len(parts), 4, (lang, item))
                    self.assertTrue(all(p.strip() for p in parts), (lang, item))
                    self.assertIn("«", parts[2], (lang, item))
                    card = VG.card_text(t, item)
                    for label in ("vg_when", "vg_sample", "vg_then"):
                        self.assertIn(t[label], card)
                    self.assertNotRegex(card, r"[{}]", (lang, item))

    def test_messages_fit_and_render_in_all_languages(self):
        for lang in LANGS:
            t = get_texts(lang)
            for role in VOICE_ROLES:
                self.assertLess(len(plain(VG.overview_text(t, role))), 900)
                for cat in VG.categories(role):
                    text = VG.category_text(t, role, cat)
                    self.assertLessEqual(len(plain(text).encode("utf-16-le")) // 2, 4000, (lang, role, cat))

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
        self.assertIn("umuman bormaydi", VG.overview_text(t, Role.STOREKEEPER))

    def test_parsed_examples(self):
        """Gemini'siz ishlaydigan namunalar haqiqatan tanilsin."""
        from app.services import lang_switch, pay_report
        sample = lambda item: get_texts("uz")["vc_" + item].split("§")[2].strip("«»")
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
        self.assertIn(t["vg_role_" + role.value], phone.last.text)
        self.assertEqual(phone.labels(phone.last)[:len(VG.categories(role))],
                         [t["vg_cat_" + c] for c in VG.categories(role)])

    def test_typed_question_opens_the_guide_without_gemini(self):
        self.agent._client = None
        for role in VOICE_ROLES:
            p = self.phone(role)
            p.say("Nima deya olaman?")
            self.opened(p, role)
        w = self.phone(Role.WORKER)
        w.say("Nima deya olaman?")
        self.assertNotIn(get_texts("uz")["vg_title"], w.text)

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
