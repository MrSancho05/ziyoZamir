"""v28: Boss amallari, erkin matn -> AI, Boshqa xarajatlarda oziq-ovqat yo'q, kaskadli o'chirish.
unittest; `python tests/test_v28_ops.py <repo>`."""
import asyncio
import sys
import unittest
from dataclasses import dataclass
from datetime import date
from types import SimpleNamespace

REPO = sys.argv[1] if len(sys.argv) > 1 and __import__("os").path.isdir(sys.argv[1] + "/app") else "."
sys.path.insert(0, REPO)
import app.handlers  # noqa: E402,F401
from app.core.permissions import Permission, Role, has_permission  # noqa: E402
from app.keyboards.reply import main_menu_kb, ops_menu_kb  # noqa: E402
from app.locales.texts import get_texts  # noqa: E402
from app.services import cascade  # noqa: E402


def run(coro):
    return asyncio.run(coro)


class T1Boss(unittest.TestCase):
    def test_permissions(self):
        for p in (Permission.RECORD_OPS, Permission.MARK_EXPENSES, Permission.MAKE_OUTFLOW, Permission.MANAGE_DEBTS):
            self.assertTrue(has_permission(Role.BOSS, p), p)
        self.assertFalse(has_permission(Role.BOSS, Permission.MANAGE_WAREHOUSE))
        self.assertFalse(has_permission(Role.MASTER, Permission.RECORD_OPS))

    def test_boss_menu_has_ops(self):
        for lang in ("uz", "ru", "cyrl"):
            t = get_texts(lang)
            texts = [b.text for kb in (main_menu_kb(t, Role.BOSS), ops_menu_kb(t, Role.BOSS))
                     for row in kb.keyboard for b in row]
            for k in ("btn_inflow", "btn_outflow", "btn_ops_food", "btn_debts"):
                self.assertIn(t[k], texts)

    def test_ai_tools_for_boss(self):
        from zoneinfo import ZoneInfo
        from app.services.ai_agent import AIAgent
        agent = AIAgent("", "", ZoneInfo("Asia/Tashkent"))
        names = {x.name for x in agent.tools_for(Role.BOSS)}
        for n in ("draft_inflow", "draft_outflow", "draft_shop_expense", "draft_store_purchase", "draft_close_debt"):
            self.assertIn(n, names)

    def test_confirm_allows_boss(self):
        from app.handlers.ai_confirm import allowed
        user = SimpleNamespace(role=Role.BOSS)
        for kind in ("inflow", "outflow", "shop", "debt_purchase", "debt_close_months", "food_tx"):
            self.assertTrue(allowed(user, SimpleNamespace(kind=kind)), kind)
        self.assertFalse(allowed(user, SimpleNamespace(kind="del_product")))


class T2Routing(unittest.TestCase):
    def test_no_substring_lookup_outside_flow(self):
        import inspect
        from app.handlers import fallback
        src = inspect.getsource(fallback._lookup)
        self.assertNotIn("contains_any(", src)
        self.assertNotIn("fuzzy_any(", src)

    def test_ai_first_for_free_text(self):
        import inspect
        from app.handlers import fallback
        src = inspect.getsource(fallback.unknown_message)
        self.assertLess(src.index("_ask_ai(message"), src.index("_lookup("))

    def test_product_hit_cap(self):
        from app.services.ai_agent import MAX_PRODUCT_HITS
        self.assertTrue(3 <= MAX_PRODUCT_HITS <= 5)

    def test_split_amount(self):
        from app.handlers.menus import split_amount
        self.assertEqual(split_amount("3 200 000 furnitura"), ("3 200 000", "furnitura"))
        self.assertEqual(split_amount("450 ming non"), ("450 ming", "non"))
        self.assertEqual(split_amount("1000000"), ("1000000", ""))


class T3OtherExpenses(unittest.TestCase):
    def test_food_not_in_menu(self):
        from app.handlers.other_expenses import _is_food_input
        from app.services.other_expenses import DEFAULT_CATEGORIES
        shown = [c for c, _u, _r in DEFAULT_CATEGORIES if not _is_food_input(c)]
        self.assertNotIn("Озиқ-овқат", shown)
        self.assertIn("Топливо / Бензин", shown)
        self.assertTrue(_is_food_input("Oziq-ovqat"))
        self.assertTrue(_is_food_input("ustalar tushligi"))
        self.assertFalse(_is_food_input("Damas uchun benzin"))


@dataclass
class E:
    id: int
    day: str
    store: str
    description: str
    purchase: float
    paid: float = 0.0
    closed_on: str = ""
    kind: str = "purchase"


class FakeDebts:
    def __init__(self, entries, tx=None):
        self.rows = {e.id: e for e in entries}
        self.tx = tx or {}
        self.deleted, self.edited = [], []

    async def entry(self, i):
        return self.rows.get(i)

    async def entries(self, store="", day=None, text="", kind="", limit=30):
        return [e for e in self.rows.values() if e.store == store and (day is None or e.day == day.isoformat())]

    async def balance(self, store):
        debt = sum(e.purchase - e.paid for e in self.rows.values() if e.store == store)
        return SimpleNamespace(store=store, debt=debt)

    async def delete_entry(self, i):
        self.deleted.append(i)
        return self.rows.pop(i)

    async def edit_entry(self, i, amount=None, description=None, day=None):
        self.edited.append((i, amount, description))
        self.rows[i].purchase, self.rows[i].description = amount, description

    async def tx_ids(self, ids):
        return {i: self.tx[i] for i in ids if i in self.tx}


class FakeLedger:
    def __init__(self, known):
        self.known, self.deleted = set(known), []

    async def tx(self, tx_id):
        return {"tx_id": tx_id} if tx_id in self.known else None

    async def delete(self, tx_id, who="", notify=True):
        self.deleted.append(tx_id)


class T4Cascade(unittest.TestCase):
    def test_inflow_partial_reverse(self):
        piece = cascade.inflow_piece("Петля", 10, "шт", 12500)
        d = FakeDebts([E(1, "2026-12-03", "Akfa", f"{piece}, Шуруп 5 кг × 20 000", 225000)])
        rid = run(cascade.reverse_inflow_debt(d, date(2026, 12, 3), "Akfa", "Петля", 10, "шт", 12500))
        self.assertEqual(rid, 1)
        self.assertEqual(d.edited, [(1, 100000.0, "Шуруп 5 кг × 20 000")])

    def test_inflow_full_reverse_by_amount_fallback(self):
        d = FakeDebts([E(2, "2026-12-03", "Akfa", "boshqa izoh", 125000)])
        run(cascade.reverse_inflow_debt(d, date(2026, 12, 3), "Akfa", "Петля", 10, "шт", 12500))
        self.assertEqual(d.deleted, [2])

    def test_inflow_no_negative_balance(self):
        d = FakeDebts([E(3, "2026-12-03", "Akfa", "x", 125000, paid=125000)])
        self.assertIsNone(run(cascade.reverse_inflow_debt(d, date(2026, 12, 3), "Akfa", "Петля", 10, "шт", 12500)))
        self.assertEqual(d.deleted, [])

    def test_unpriced_inflow_untouched(self):
        d = FakeDebts([E(4, "2026-12-03", "Akfa", "x", 1)])
        self.assertIsNone(run(cascade.reverse_inflow_debt(d, date(2026, 12, 3), "Akfa", "P", 1, "шт", None)))

    def test_food_debt_goes_through_ledger(self):
        d = FakeDebts([E(5, "2026-12-03", "Озиқ-овқат", "non #ABC123", 50000)], tx={5: "ABC123"})
        led = FakeLedger({"ABC123"})
        run(cascade.delete_debt_entry(d, led, 5))
        self.assertEqual(led.deleted, ["ABC123"])
        self.assertEqual(d.deleted, [])

    def test_plain_debt_deleted_directly(self):
        d = FakeDebts([E(6, "2026-12-03", "Akfa", "x", 1000)])
        run(cascade.delete_debt_entry(d, FakeLedger(set()), 6))
        self.assertEqual(d.deleted, [6])


class T5Texts(unittest.TestCase):
    def test_new_keys(self):
        for lang in ("uz", "ru", "cyrl"):
            t = get_texts(lang)
            for k in ("dm_btn_buy", "dm_btn_close", "dm_amount_prompt", "ox_food_redirect", "ox_food_saved",
                      "cx_debt_reversed"):
                self.assertIn(k, t)


if __name__ == "__main__":
    res = unittest.main(argv=[sys.argv[0], "-v"], exit=False).result
    print(f"test_v28 {'OK' if res.wasSuccessful() else 'FAIL'} ({res.testsRun} tests, "
          f"{len(res.failures)} failures, {len(res.errors)} errors)")
    sys.exit(0 if res.wasSuccessful() else 1)
