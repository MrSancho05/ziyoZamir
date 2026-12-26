"""v46: toza «✅ Bajarildi» (0 ta hisoblagichlarsiz) va «faqat Ziyo Zamir» — faqat aniq begona savolga.
Haqiqiy Telegram / Google Sheets ishlatilmaydi. Run: `python tests/test_v46_clean_results_offtopic.py .`"""
import re
import sys
import unittest
from pathlib import Path
from zoneinfo import ZoneInfo

REPO = sys.argv[1] if len(sys.argv) > 1 and __import__("os").path.isdir(sys.argv[1] + "/app") else "."
sys.path.insert(0, REPO)
sys.path.insert(0, str(Path(__file__).resolve().parent))
import app.handlers  # noqa: E402,F401
import test_v42_workers_holidays_credit as V42  # noqa: E402
import test_v45_menus_guide_linking as V45  # noqa: E402

from app.core.permissions import Role  # noqa: E402
from app.handlers import ai_confirm  # noqa: E402
from app.locales.texts import TEXTS, get_texts  # noqa: E402
from app.services import ai_agent as AA, voice_guide as VG  # noqa: E402
from app.services.drafts import Draft  # noqa: E402
from app.services.textfix import drop_zero_skipped  # noqa: E402

run, LANGS = V45.run, V45.LANGS
ZERO = re.compile(r"(?<![\d.,])0 (ta|та)\b|xato:|хато:|ошибок|oldin hal|олдин ҳал|уже обработ|⏭")
EXAMPLE = re.compile(r"<i>([^<]+)</i>")


class Results(unittest.TestCase):
    def test_success_text_is_clean_in_all_languages(self):
        for lang in LANGS:
            done = get_texts(lang)["ai_batch_done"]
            self.assertTrue(done.startswith("✅"))
            self.assertFalse(ZERO.search(done) or "❌" in done or "{" in done, done)
        self.assertEqual(get_texts("uz")["ai_batch_done"], "✅ <b>Bajarildi!</b>")
        self.assertEqual(get_texts("cyrl")["ai_batch_done"], "✅ <b>Бажарилди!</b>")

    def test_problem_line_names_item_and_reason(self):
        d = Draft("d1", 1, "outflow", {}, "📤 <b>Chiqim</b>\nPetlya — 5 ta\nSana: bugun")
        line = ai_confirm._problem(d, "⚠️ Bajarilmadi: qoldiq o‘zgargan — hozir 2 ta.")
        self.assertEqual(line, "• 📤 Chiqim · Petlya — 5 ta — qoldiq o‘zgargan — hozir 2 ta.")

    def test_rollover_hides_zero_skipped(self):
        for lang in LANGS:
            for key in ("ro_done", "ro_confirm"):
                t = get_texts(lang)[key]
                self.assertNotIn("⛔", drop_zero_skipped(t, 0))
                self.assertIn("{skipped}", drop_zero_skipped(t, 2))


class Refusal(V42.Base):
    ask = V45.T3Hints.ask

    def reply(self, text, lang="uz", role=Role.BOSS):
        t = get_texts(lang)
        return t, self.ask(text, t["ai_offtopic"], lang=lang, role=role)    # model xato rad etdi

    def test_work_messages_are_never_refused(self):
        cases = {"uz": ["hisobot anaqa", "Behruz avans", "Mobaks haligi", "petlya shunaqa", "12 500 bugun", "asdf"],
                 "cyrl": ["ҳисобот анақа", "Беҳруз ойлик"], "ru": ["отчет это", "Бехруз зарплата"]}
        for lang, texts in cases.items():
            for said in texts:
                t, r = self.reply(said, lang)
                self.assertNotEqual(r.text, t["ai_offtopic"], said)
                self.assertFalse(VG.is_refusal(r.text), said)
                self.assertTrue(r.unclear and r.text, said)
                self.assertFalse(VG.wrong_script(r.text, lang), (said, r.text))

    def test_examples_match_the_topic(self):
        cases = {"hisobot anaqa": {"rep"}, "Oylik hisobot haligi": {"rep"}, "Behruz avto": {"sal"},
                 "davomat anaqa": {"att"}, "Mobaks haligi": {"debt", "wh"}, "petlya shunaqa": {"wh"},
                 "xarajat anaqa": {"food"}}
        for said, want in cases.items():
            _t, r = self.reply(said, role=Role.BOSS)
            examples = EXAMPLE.findall(r.text)
            self.assertTrue(examples, (said, r.text))
            for x in examples:
                got = VG._domains(x)
                self.assertTrue(not got or got & want, (said, x, got))

    def test_unrelated_examples_from_model_are_replaced(self):
        r = self.ask("hisobot anaqa", "Shunday ayting: «Oziq-ovqat 450 ming».", role=Role.BOSS)
        self.assertNotIn("Oziq", r.text)
        good = "Qaysi davr? Masalan: «Shu oy hisoboti»."
        self.assertEqual(self.ask("hisobot anaqa", good, role=Role.BOSS).text, good)

    def test_off_topic_keeps_the_scope_message(self):
        for lang, said in (("uz", "Bugun ob-havo qanday"), ("uz", "hazil aytib ber"), ("ru", "Расскажи анекдот"),
                           ("cyrl", "палов рецепти"), ("uz", "write python code")):
            t, r = self.reply(said, lang)
            self.assertEqual((r.text, r.unclear), (t["ai_offtopic"], False), said)

    def test_voice_is_never_refused(self):
        t = get_texts("uz")
        agent = AA.AIAgent("", "fake", ZoneInfo("Asia/Tashkent"), client=V45.Gem(t["ai_offtopic"]))
        AA.COOLDOWN = 0
        r = run(agent.ask(1, Role.BOSS, "uz", audio=b"x", voice=True))
        self.assertFalse(VG.is_refusal(r.text))
        self.assertTrue(r.unclear)

    def test_prompt_prefers_unclear(self):
        s = AA.AIAgent("", "", ZoneInfo("Asia/Tashkent"))._system(Role.BOSS, "uz")
        self.assertIn("unclear_work is the DEFAULT", s)
        self.assertIn(TEXTS["uz"]["ai_offtopic"], s)





if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]], verbosity=1)
