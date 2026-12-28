"""v51: «bobo-buvi» darajasidagi oddiy menyu — pastda 2–4 tugma, ichkarida joyida almashadigan bo'limlar, kategoriyasiz
➕ Kirim / ➖ Chiqim va bir-biriga ulanadigan tugmalar. Haqiqiy router orqali, tugma yozuvi bosib tekshiriladi.

Run: `python tests/test_v51_simple_navigation.py .`"""
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bot_env import L, V, World  # noqa: E402  (REPO yo'lini ham sozlaydi)

from app.core.permissions import Permission, Role, has_permission  # noqa: E402
from app.keyboards import hubs as H  # noqa: E402
from app.keyboards.reply import all_menu_keys, main_menu_kb  # noqa: E402
from app.locales.texts import TEXTS, get_texts  # noqa: E402
from app.services import categories as C  # noqa: E402
from app.services import keyboard_refresh as KR  # noqa: E402

T, run = get_texts("uz"), V.run
LANGS = ("uz", "cyrl", "ru")
MAIN = {
    Role.ADMIN: ["📦 Ombor", "💸 Moliya", "👷 Ishchilar", "🛠 Boshqaruv"],
    Role.BOSS: ["📦 Ombor", "💸 Moliya", "👷 Ishchilar", "🛠 Boshqaruv"],
    Role.STOREKEEPER: ["📦 Ombor", "📝 Yo'qlama", "🥗 Oziq-ovqat", "⚙️ Qo'shimcha"],
    Role.MASTER: ["➖ Chiqim", "📊 Qoldiqlar", "⚙️ Qo'shimcha"],
    Role.WORKER: ["👤 Davomat & Oylik", "📋 Tarix / Ma'lumot"],
}


def labels(kb):
    return [b.text for row in kb.keyboard for b in row]


# ============================== 1. pastki klaviatura ==============================
class BottomBar(unittest.TestCase):
    def test_exact_buttons(self):
        for role, want in MAIN.items():
            kb = main_menu_kb(T, role)
            self.assertEqual(labels(kb), want, role)
            self.assertTrue(all(len(r) <= 2 for r in kb.keyboard), role)
            for lang in LANGS:
                got = labels(main_menu_kb(get_texts(lang), role))
                self.assertEqual(len(got), len(want), (role, lang))
                self.assertFalse([x for x in got if re.search("dashboard|дашборд", x, re.I)], (role, lang))
        self.assertNotIn("btn_voice_help", all_menu_keys(Role.WORKER))

    def test_kirim_and_chiqim_icons_everywhere(self):
        for lang in LANGS:
            t = TEXTS[lang]
            self.assertTrue(t["btn_inflow"].startswith("➕") and t["btn_outflow"].startswith("➖"))
            bad = [k for k, v in t.items() if re.search("📥 *(<b>)?(Kirim|Кирим|Приход)|📤 *(<b>)?(Chiqim|Чиқим|Расход)", str(v))]
            self.assertEqual(bad, [], lang)

    def test_old_buttons_on_phones_still_work(self):
        from app.locales.texts import all_texts
        for key, old in (("btn_inflow", "📥 Kirim"), ("btn_outflow", "📤 Chiqim"), ("btn_report", "📈 Hisobot"),
                         ("btn_workers", "👷 Ishchilar"), ("btn_products", "📦 Mahsulotlar")):
            if old not in MAIN[Role.ADMIN]:                       # «👷 Ishchilar» endi bo'lim nomi
                self.assertIn(old, all_texts(key))


# ============================== 2–3. bo'limlar: hech narsa yo'qolmagan ==============================
FEATURES = {                                     # amal -> eski tugma ruxsati (kimda ruxsat bo'lsa, tugma ham bor)
    "in": Permission.RECORD_OPS, "out": Permission.MAKE_OUTFLOW, "stock": Permission.VIEW_DEFICIT,
    "products": Permission.MANAGE_WAREHOUSE, "debts": Permission.VIEW_DEBTS, "food": Permission.MARK_EXPENSES,
    "other": Permission.MANAGE_WAREHOUSE, "att": Permission.MARK_ATTENDANCE, "workers": Permission.MANAGE_WORKERS,
    "users": Permission.MANAGE_USERS, "roll": Permission.MANAGE_USERS, "check": Permission.VIEW_ANALYTICS,
    "shopcheck": Permission.VIEW_ANALYTICS, "my": Permission.VIEW_OWN_ATTENDANCE,
    "mypay": Permission.VIEW_OWN_ATTENDANCE, "voice": Permission.USE_AI}


class Hubs(World):
    def test_zero_feature_loss(self):
        for role in Role:
            keys = set(all_menu_keys(role))
            for act, perm in FEATURES.items():
                if has_permission(role, perm) and not (role == Role.WORKER and act == "voice"):
                    key = {"out": "btn_m_take", "stock": "btn_m_stock"}.get(act) if role == Role.MASTER else None
                    self.assertTrue({H.ACTS[act].key, key} & keys, (role, act))
        for role in (Role.ADMIN, Role.STOREKEEPER, Role.BOSS):
            for act in ("low", "manage", "hidden"):
                self.assertTrue(H.can(role, act) and H.hub_of(role, act), (role, act))
        self.assertEqual([r for r in Role if H.can(r, "ai")], [Role.BOSS])
        self.assertEqual([r for r in Role if "btn_ai" in all_menu_keys(r)], [Role.BOSS])
        self.assertFalse(H.can(Role.WORKER, "voice"))

    def test_descriptions_match_buttons(self):
        for role in Role:
            for lang in LANGS:
                t = get_texts(lang)
                for hub in H.HUBS.get(role, {}):
                    text = H.hub_text(t, role, hub)
                    kb = H.hub_kb(t, role, hub, 3)
                    listed = re.split(r", |: ", text.split("\n\n")[1].split("\n")[0].rstrip("."))[1:]
                    shown = [H.bare(b.text) for r in kb.inline_keyboard for b in r]
                    self.assertEqual([x.replace("&amp;", "&") for x in listed], [re.sub(r" \(3\)$", "", x) for x in shown])
        self.assertNotIn("sinash", H.hub_text(T, Role.ADMIN, "mng"))

    def test_hidden_actions_are_refused(self):
        from app.keyboards.callbacks import HubCb
        for role, act in ((Role.ADMIN, "ai"), (Role.STOREKEEPER, "debts"), (Role.MASTER, "in"), (Role.WORKER, "voice"),
                          (Role.WORKER, "out"), (Role.BOSS, "users")):
            p = self.phone(role)
            p.say(MAIN[role][-1])
            before = p.text
            p.press(HubCb(h="do", a=act).pack())
            self.assertEqual((p.alerts, p.text), ([T["no_permission"]], before), (role, act))

    def test_every_button_works_in_place(self):
        """Har bir rol: pastki tugma -> bo'lim -> har bir tugma (va uning ichidagilar) ishlaydi, pastki klaviatura
        almashmaydi, yangi xabar yog'ilmaydi va har ekranda ortga yo'l bor."""
        for role in Role:
            for main in MAIN[role]:
                top = self.phone(role).say(main)
                self.assertEqual(len(top.mine), 1, (role, main))
                for first in top.labels():
                    if first.startswith(("❌", "⬅️")):
                        continue
                    p = self.phone(role).say(main).tap(first)
                    where = (role, main, first)
                    self.assertEqual(len(p.mine), 1, where)
                    self.assertFalse(any(getattr(c, "reply_markup", None).__class__.__name__ == "ReplyKeyboardMarkup"
                                         for _n, c in p.bot.calls), where)
                    if not p.alerts:
                        self.assertTrue([x for x in p.labels() if x.startswith(("⬅️", "❌"))], (where, p.labels()))
                    for second in p.labels():
                        if not second.startswith(("❌", "✅", "🗑", "💾", "✖️")):
                            self.phone(role).say(main).tap(first).tap(second)

    def test_back_returns_to_the_same_hub(self):
        for role, main, act in ((Role.ADMIN, "📦 Ombor", "📊 Qoldiqlar"), (Role.ADMIN, "💸 Moliya", "💳 Do'konlar qarzi"),
                                (Role.BOSS, "🛠 Boshqaruv", "🎤 Ovozli buyruqlar"),
                                (Role.STOREKEEPER, "⚙️ Qo'shimcha", "🧾 Boshqa xarajatlar"),
                                (Role.STOREKEEPER, "📦 Ombor", "📊 Qoldiqlar")):
            p = self.phone(role).say(main)
            hub = p.text
            p.tap(act)
            self.assertIn(H.bare(main).replace("&", "&amp;") + " › <b>", p.text)
            p.tap("⬅️ Orqaga")
            self.assertEqual((p.text, len(p.mine)), (hub, 1))


# ============================== 4. kategoriyasiz Kirim / Chiqim ==============================
class Wizard(World):
    def test_first_step_is_the_product(self):
        for main, title, flow in (("➕ Kirim", "🟢 <b>KIRIM (+)</b>", "in"), ("➖ Chiqim", "🔴 <b>CHIQIM (−)</b>", "out")):
            p = self.phone(Role.STOREKEEPER).say(main)
            self.assertIn(title, p.text)
            self.assertIn("Mahsulot nomini yozing", p.text)
            ls = p.labels()
            for must in ("📋 Hamma mahsulotlar", "📂 Bo'limlar", "❌ Bekor qilish"):
                self.assertIn(must, ls)
            self.assertFalse([x for x in ls if "Furnitura" in x])
            self.assertIn("Ruchka (10)" if flow == "out" else "Ruchka", ls)       # ⚡ tez-tez ishlatiladigan

    def test_chiqim_two_taps_and_one_sentence(self):
        p = self.phone(Role.STOREKEEPER).say("➖ Chiqim").tap("Ruchka (10)")
        self.assertIn("Hozir omborda: <b>10 dona</b>", p.text)
        p.tap("5")
        self.assertIn("Kimga berildi?", p.text)
        self.assertNotIn("Ulug", " ".join(p.labels()))
        p.tap(next(x for x in p.labels() if "Самад" in x))
        for must in ("✅ Saqlash", "✏️ O'zgartirish", "📅 Kecha", "📅 Boshqa sana", "❌ Bekor qilish"):
            self.assertIn(must, p.labels())
        p = self.phone(Role.STOREKEEPER).say("➖ Chiqim").say("Samadga 2 ta ruchka")      # bitta gap -> darhol karta
        self.assertIn("✅ Saqlash", p.labels())
        self.assertIn("Самад уста", p.text)

    def test_negative_stock_blocked(self):
        p = self.phone(Role.STOREKEEPER).say("➖ Chiqim").say("ruchka").say("500")
        self.assertIn("faqat <b>10 dona</b>", p.text)
        self.assertNotIn("✅ Saqlash", p.labels())

    def test_kirim_sentence_store_price_yesterday(self):
        p = self.phone(Role.ADMIN).say("📦 Ombor").tap("➕ Kirim").say("Mobaksdan 10 ta ruchka 5000")
        self.assertIn("10 dona × 5 000 = <b>50 000</b>", p.text)
        self.assertIn("Мобах", p.text)
        p.tap("📅 Kecha").tap("💳 Qarzga")
        self.assertEqual(p.labels(), ["Асил", "➕ Yangi nom", "⬅️ Orqaga", "❌ Bekor qilish"])
        p.tap("Асил")
        r, = [x for x in self.arrivals("Ручка") if x.price == 5000]              # «5000» — aynan 5000
        self.assertEqual(r.qty, 10)
        self.assertEqual((r.day - self.wh.today()).days, -1)
        self.assertEqual(self.debt(), 50000)
        saved = next(m for m in p.mine if "Bajarildi" in m.text)
        self.assertEqual(p.labels(saved), ["➕ Yana kirim", "📊 Qoldiq", "💳 Do'kon qarzi"])

    def test_cash_store_makes_no_debt(self):
        p = self.phone(Role.ADMIN).say("📦 Ombor").tap("➕ Kirim").say("ruchka").tap("10").tap("💵 Naqd (do'konsiz)")
        p.say("15 000").tap("✅ To'langan")
        self.assertEqual(p.labels(), ["💳 Karta", "💵 Naqd", "⬅️ Orqaga", "❌ Bekor qilish"])
        p.tap("💵 Naqd")
        self.assertEqual(p.labels(), ["З-З-М", "Асил", "➕ Yangi", "⬅️ Orqaga", "❌ Bekor qilish"])
        p.tap("➕ Yangi").say("Bobur aka")                                  # yozilgan nom saqlanadi
        r, = [x for x in self.arrivals("Ручка") if x.price == 15000]
        self.assertEqual(r.party, "Naqd · Bobur aka")
        again = self.phone(Role.ADMIN).say("📦 Ombor").tap("➕ Kirim").say("ruchka").tap("5").tap("💵 Naqd (do'konsiz)")
        again.say("15 000").tap("✅ To'langan").tap("💳 Karta")
        self.assertIn("Bobur aka", again.labels())                         # keyingi safar — 1 bosishli tugma
        self.assertEqual(self.purchases(), [])
        self.assertEqual(p.labels(), ["➕ Yana kirim", "📊 Qoldiq"])

    def test_unknown_product_in_one_step(self):
        p = self.phone(Role.STOREKEEPER).say("➕ Kirim").say("Mobaksdan 5 ta zanjir").tap("⏭ Narx*")
        self.assertIn("<b>Zanjir</b> — 5 dona", p.text)
        self.assertIn("🆕", p.text)
        self.assertEqual(p.labels()[:2], ["💳 Qarzga", "✅ To'langan"])

    def test_change_one_field(self):
        p = self.phone(Role.STOREKEEPER).say("➖ Chiqim").say("Samadga 2 ta ruchka").tap("✏️ O'zgartirish")
        p.tap("🔢 Miqdor").tap("5")
        self.assertIn("<b>Ruchka</b> — 5 dona", p.text)
        self.assertIn("Самад уста", p.text)


# ============================== 5. bo'limlar birlashdi ==============================
class Sections(World):
    def setUp(self):
        super().setUp()
        self.book.seed("Остатки и Расходы", [V.V.INV_H] + [
            [n, c, "м", 10, 1000, 0, "", 10000] for n, c in (("Кромка 1x19 белый", "Кромка ПВХ"), ("Кромка 2x22 дуб", "Kromka PVX"),
                                                              ("Ручка", "Фурнитура"))])
        run(self.wh.catalog(force=True))

    def test_one_kromka_button_with_both_products(self):
        self.assertEqual(C.group_key("Kromka PVX"), C.group_key("Кромка ПВХ"))
        for main in ("➕ Kirim", "➖ Chiqim"):
            p = self.phone(Role.STOREKEEPER).say(main).tap("📂 Bo'limlar")
            krm = [x for x in p.labels() if re.search("kromka|кромка", x, re.I)]
            self.assertEqual(len(krm), 1, p.labels())
        both = {p.name for p in run(self.wh.products_in("Kromka PVX"))}
        self.assertEqual(both, {"Кромка 1x19 белый", "Кромка 2x22 дуб"})
        self.assertEqual(both, {p.name for p in run(self.wh.products_in("Кромка ПВХ"))})
        raw = {str(r[1]) for r in V.Z.tab(self.book, "Остатки и Расходы").grid[1:]}
        self.assertTrue({"Кромка ПВХ", "Kromka PVX"} <= raw)                     # jadvaldagi yozuv o'zgarmagan


# ============================== 6. ulanadigan tugmalar + 🚨 tanqis PDF ==============================
class CrossLinks(World):
    def test_after_chiqim_and_immediate_low_stock_pdf(self):
        bot = L.Bot()
        self.wh.stock_alerts = L.alerts([L.product("Ручка", 5, 8)], bot)
        orig = self.wh.low_items

        async def low(*a, **kw):
            return await self.wh.stock_alerts._wh.low_items(*a, **kw) if hasattr(self.wh.stock_alerts._wh, "low_items") else \
                await orig(*a, **kw)
        self.wh.low_items = low
        p = self.phone(Role.STOREKEEPER).say("➖ Chiqim").say("Samadga 5 ta ruchka").tap("✅ Saqlash")
        self.assertEqual(len(bot.docs), 1, bot.msgs)                              # Skladchiga PDF darhol
        self.assertTrue([m for uid, m in bot.msgs if uid == 1])                    # Adminga xabar
        saved = next(m for m in p.mine if "Bajarildi" in m.text)
        self.assertEqual(p.labels(saved)[:2], ["➖ Yana chiqim", "📊 Qoldiq"])
        p.tap("➖ Yana chiqim")
        self.assertIn("Mahsulot nomini yozing", p.text)

    def test_store_card(self):
        self.phone(Role.ADMIN).say("📦 Ombor").tap("➕ Kirim").say("Mobaksdan 10 ta ruchka 5000").tap("💳 Qarzga").tap("Асил")
        card = self.phone(Role.ADMIN).say("💸 Moliya").tap("💳 Do'konlar qarzi").tap("📄 Мобах")
        self.assertIn("➕ Shu do'kondan kirim", card.labels())
        card.tap("💵 To'lov kiritish").say("20 000")
        self.assertIn("<b>30,000 uzs</b>", card.text)
        p = self.phone(Role.ADMIN).say("💸 Moliya").tap("💳 Do'konlar qarzi").tap("📄 Мобах").tap("➕ Shu do'kondan kirim")
        p.say("ruchka").tap("5")
        self.assertIn("narxi qancha", p.text)                                      # do'kon qayta so'ralmaydi

    def test_worker_card(self):
        p = self.phone(Role.ADMIN).say("👷 Ishchilar").tap("💰 Ishchilar & Oylik").tap("👤 Ishchi kartasi").tap("👤 Ali*")
        self.assertIn("2,000,000 uzs", p.text)
        p.tap("📝 Davomat*")
        p.tap("💰 Oylik*")
        p.tap("📝 Davomat*")
        self.assertEqual(len(p.mine), 1)

    def test_stock_and_card_links(self):
        p = self.phone(Role.ADMIN).say("📦 Ombor").tap("📊 Qoldiqlar").tap("📦 Barcha mahsulotlar")
        for must in ("➕ Kirim qilish", "➖ Chiqim qilish", "🔎 Mahsulot kartasi"):
            self.assertIn(must, p.labels())
        p.tap("🔎 Mahsulot kartasi").say("ruchka")
        self.assertTrue([x for x in p.labels() if x.startswith("➕ Kirim")])
        self.assertTrue([x for x in p.labels() if x.startswith("➖ Chiqim")])
        self.assertTrue([x for x in p.labels() if "orma" in x], p.labels())
        p = self.phone(Role.WORKER).say("📋 Tarix / Ma'lumot").tap("📊 Qoldiqlar").tap("📦 Barcha mahsulotlar")
        self.assertFalse([x for x in p.labels() if x.startswith(("➕", "➖"))])   # ruxsati yo'q — tugma ham yo'q

    def test_usta_quick_take(self):
        u = self.phone(Role.MASTER)
        u.user.master_name = "Самад уста"
        u.say("➖ Chiqim").tap("Ruchka (10)").tap("2")
        self.assertIn("Ruchka", u.text)
        self.assertTrue([x for x in u.labels() if x.startswith("✅")])

    def test_other_expense(self):
        p = self.phone(Role.ADMIN).say("💸 Moliya").tap("🧾 Boshqa xarajatlar").tap("➕ Xarajat qo'shish")
        p.tap(p.labels()[0]).tap("⏭ Izohsiz")
        self.assertTrue({"⬅️ Orqaga", "❌ Bekor qilish"} <= set(p.labels()))

    def test_monthly_debt_pdf(self):
        """📑 Oylik qarzlar (PDF): matn kaliti boshqa hisobot bilan to'qnashib, PDF chiqmay qolgan edi."""
        p = self.phone(Role.ADMIN).say("💸 Moliya").tap("🧾 Boshqa xarajatlar").tap("📑 Oylik*")
        self.assertIn("SendDocument", [n for n, _c in p.bot.calls])
        self.assertNotIn(T["error"], [m.text for m in p.mine])

    def test_period_reports(self):
        for label in ("📅 Bugun", "🗓 Shu hafta", "📆 Shu oy"):
            p = self.phone(Role.BOSS).say("💸 Moliya").tap("📈 Hisobotlar").tap(label)
            self.assertIn("➕ Kirim", p.text)
            self.assertIn("➖ Chiqim", p.text)


# ============================== 7. jim yangilanish ==============================
class Refresh(unittest.TestCase):
    def test_new_keyboards_reach_everyone_and_only_admin_is_told(self):
        from test_v45_menus_guide_linking import MenuBot
        users = [V.user(r, i) for i, r in enumerate(Role, 1)]
        for u in users:
            u.last_kb_sig = "v50"
        sigs = {}

        async def active():
            return users

        async def save(uid, sig):
            sigs[uid] = sig
        repo = V.SimpleNamespace(list_active=active, set_kb_sig=save)
        bot = MenuBot()
        run(KR.refresh_keyboards(bot, repo, "https://x.example/a"))
        self.assertEqual({u for u, _t, _k in bot.sent}, {u.id for u in users if u.role == Role.ADMIN})
        (_u, _t, kb), = bot.sent
        self.assertEqual(labels(kb), MAIN[Role.ADMIN])


if __name__ == "__main__":
    unittest.main(argv=sys.argv[:1])
