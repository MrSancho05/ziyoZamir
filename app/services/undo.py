"""↩️ Bekor qilish (Undo) va 🔁 ikki marta bosishdan himoya.

`operation(op_id, ...)` — bitta foydalanuvchi amali: op_id SQLite `operations` da BIR marta band qilinadi (ikkinchi
bosish -> `Duplicate`), ichidagi barcha jadval yozuvlari `sync_queue` da shu guruhga tushadi, xizmatlar esa
teskari qadamni `note()` bilan qoldiradi. `revert()` qadamlarni teskari tartibda bajaradi; amal hali Google ga
ketmagan bo'lsa — navbatdan ikkalasi ham olib tashlanadi, ketgan bo'lsa — teskari yozuv navbatga qo'shiladi."""
from __future__ import annotations

import json
import logging
import time
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Dict, List, Optional

from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from app.services import write_behind

logger = logging.getLogger(__name__)

SECONDS = 30                         # tugma shu vaqt ishlaydi (config.undo_seconds)
KEEP = 30 * 86400

OK, EXPIRED, DONE, FOREIGN, NEGATIVE, FAILED = "ok", "expired", "done", "foreign", "negative", "failed"


class UndoCb(CallbackData, prefix="un"):
    o: str


class Duplicate(Exception):
    """Shu amal allaqachon bajarilgan / bajarilmoqda (tugma ikki marta bosildi)."""


class NegativeUndo(Exception):
    def __init__(self, product: Any) -> None:
        super().__init__(product.name)
        self.product = product


@dataclass
class Op:
    id: str
    steps: List[Dict[str, Any]] = field(default_factory=list)
    result: Any = None


_db: Any = None
_svc: Dict[str, Any] = {}
_CUR: ContextVar[Optional[Op]] = ContextVar("undo_op", default=None)


def install(db: Any, seconds: int = SECONDS, **services: Any) -> None:
    """main.py: bir marta (warehouse, debts, shop, attendance, att_store, ledger, sheets, flows, settings)."""
    global _db, _svc, SECONDS
    _db, _svc, SECONDS = db, services, seconds
    db.transaction(lambda c: c.execute(
        "CREATE TABLE IF NOT EXISTS operations (operation_id TEXT PRIMARY KEY, kind TEXT NOT NULL, user_id INTEGER, "
        "created_at REAL NOT NULL, undo_json TEXT, undone_at REAL)"))
    db.transaction(lambda c: c.execute("DELETE FROM operations WHERE created_at < ?", (time.time() - KEEP,)))


def uninstall() -> None:
    global _db, _svc
    _db, _svc = None, {}


@asynccontextmanager
async def operation(op_id: str, kind: str, user_id: Optional[int]):
    """Xato bo'lsa op_id bo'shatiladi (qayta urinish mumkin)."""
    op = Op(str(op_id)[:40])
    if _db is None:
        yield op
        return
    n = _db.transaction(lambda c: c.execute(
        "INSERT OR IGNORE INTO operations (operation_id, kind, user_id, created_at) VALUES (?, ?, ?, ?)",
        (op.id, kind, user_id, time.time())).rowcount)
    if n != 1:
        raise Duplicate(op.id)
    token = _CUR.set(op)
    try:
        with write_behind.group(op.id):
            yield op
    except BaseException:
        # qisman yozilgan bo'lsa — qadamlar saqlanadi, lekin op_id qayta urinish uchun ochiladi
        await _db.execute("DELETE FROM operations WHERE operation_id = ?", (op.id,))
        raise
    finally:
        _CUR.reset(token)
    if op.steps:
        await _db.execute("UPDATE operations SET undo_json = ?, created_at = ? WHERE operation_id = ?",
                          (json.dumps(op.steps, ensure_ascii=False, default=str), time.time(), op.id))


def note(**step: Any) -> None:
    """Xizmatlar: yozuv muvaffaqiyatli bo'ldi — uning teskari qadami."""
    op = _CUR.get()
    if op is not None:
        op.steps.append(step)


@contextmanager
def nested():
    """Ichki (ko'zgu) yozuvlar qayd etilmaydi: tashqi amalning teskarisi ularni o'zi qaytaradi."""
    token = _CUR.set(None)
    try:
        yield
    finally:
        _CUR.reset(token)


async def suppression_note(names: List[str]) -> None:
    """🔇 Yashirish holati amaldan OLDIN eslab qolinadi (chiqim uni «uyg'otadi»)."""
    if _CUR.get() is None or getattr(_svc.get("warehouse"), "suppressions", None) is None:
        return
    keys = [_key(n) for n in names]
    try:
        rows = await _db.fetchall("SELECT * FROM low_stock_suppressions")
    except Exception:
        return
    note(k="supp", keys=keys, rows=[dict(r) for r in rows if r["product_key"] in keys])


def _key(s: Any) -> str:
    return " ".join(str(s or "").split()).casefold()


def new_id() -> str:
    return write_behind.new_operation()


def tap_id(prefix: str, m: Any) -> str:
    """Kiritilgan matn uchun barqaror amal kaliti (xabar ID si): Telegram qayta yetkazsa ham bir marta yoziladi.
    Tugmali kartalarda ishlatilmaydi — bitta xabar ichida ketma-ket bir nechta amal bo'ladi (kalit FSM / qoralamada)."""
    chat, mid = getattr(getattr(m, "chat", None), "id", None), getattr(m, "message_id", None)
    if not isinstance(mid, int):
        return f"{prefix}-{write_behind.new_operation()}"
    return f"{prefix}-{chat}-{mid}"


# ---------------- tugma ----------------
def button(t: Dict[str, str], op: Optional[Op]) -> Optional[InlineKeyboardButton]:
    if _db is None or op is None or not [s for s in op.steps if s["k"] != "supp"]:
        return None
    return InlineKeyboardButton(text=t["un_btn"], callback_data=UndoCb(o=op.id).pack())


def with_undo(t: Dict[str, str], op: Optional[Op], kb: Optional[InlineKeyboardMarkup] = None) -> Optional[InlineKeyboardMarkup]:
    """Saqlandi xabari klaviaturasi tepasiga ↩️ qo'shadi."""
    b = button(t, op)
    if b is None:
        return kb
    return InlineKeyboardMarkup(inline_keyboard=[[b]] + (kb.inline_keyboard if kb is not None else []))


def without_undo(kb: Optional[InlineKeyboardMarkup]) -> Optional[InlineKeyboardMarkup]:
    rows = [[b for b in r if not str(b.callback_data or "").startswith("un:")] for r in (kb.inline_keyboard if kb else [])]
    rows = [r for r in rows if r]
    return InlineKeyboardMarkup(inline_keyboard=rows) if rows else None


# ---------------- qaytarish ----------------
async def revert(op_id: str, user_id: int, now: Optional[float] = None) -> str:
    if _db is None:
        return EXPIRED
    r = await _db.fetchone("SELECT * FROM operations WHERE operation_id = ?", (op_id,))
    now = time.time() if now is None else now
    if r is None or not r["undo_json"]:
        return EXPIRED
    if r["user_id"] != user_id:
        return FOREIGN
    if r["undone_at"]:
        return DONE
    if now - r["created_at"] > SECONDS:
        return EXPIRED
    steps = json.loads(r["undo_json"])
    await _guard_negative(steps)
    if _db.transaction(lambda c: c.execute("UPDATE operations SET undone_at = ? WHERE operation_id = ? AND undone_at IS NULL",
                                           (now, op_id)).rowcount) != 1:
        return DONE                                             # ↩️ ikki marta bosildi
    days = set()
    try:
        with write_behind.group(f"u-{op_id}"):
            while steps:
                await _undo_step(steps[-1], days)
                steps.pop()
    except Exception:
        logger.exception("↩️ %s bekor qilinmadi", op_id)
        await _db.execute("UPDATE operations SET undone_at = NULL, undo_json = ? WHERE operation_id = ?",
                          (json.dumps(steps, ensure_ascii=False, default=str), op_id))
        return FAILED
    mirror = getattr(_svc.get("sheets"), "mirror", None)
    if mirror is not None and mirror.active:
        mirror.cancel_pair(op_id, f"u-{op_id}")
    await _after(op_id, days)
    return OK


async def rollback(op: Op) -> None:
    """Paket yozuvi yarmida yiqildi: yozilgan qadamlar shu zahoti qaytariladi — «yo hammasi, yo hech narsa»."""
    days: set = set()
    with nested(), write_behind.group(f"r-{op.id}"):
        while op.steps:
            await _undo_step(op.steps[-1], days)
            op.steps.pop()
    mirror = getattr(_svc.get("sheets"), "mirror", None)
    if mirror is not None and mirror.active:
        mirror.cancel_pair(op.id, f"r-{op.id}")
    await _after(op.id, days)


async def _guard_negative(steps: List[Dict[str, Any]]) -> None:
    """Kirim bekor qilinsa qoldiq manfiy bo'lib qolmasin (tovar shu orada sarflangan bo'lishi mumkin)."""
    wh, need = _svc.get("warehouse"), {}
    for s in steps:
        if s["k"] == "entry":
            sign = 1 if s["e"]["kind"] == "in" else -1
            need[s["e"]["name"]] = need.get(s["e"]["name"], 0.0) + sign * float(s["e"]["qty"])
    for name, qty in need.items():
        p = await wh.product(name, force=True) if qty > 0 else None
        if p is not None and qty > p.stock + 1e-9:
            raise NegativeUndo(p)


async def _undo_step(s: Dict[str, Any], days: set) -> None:
    from app.services import audit_trail
    k = s["k"]
    if k == "entry":
        e = await _svc["warehouse"].delete_entry(s["e"])
        if e.day is not None:
            days.add(e.day)
    elif k == "debt":
        try:
            await _svc["debts"].delete_entry(int(s["id"]))
        except LookupError:
            logger.info("↩️ qarz #%s allaqachon yo'q", s["id"])
        await _release(s["id"])
    elif k == "claim":
        await _release(s["id"])
    elif k == "other":
        await _svc["warehouse"].other.delete(s["e"])
    elif k == "food":
        await _svc["ledger"].delete(s["tx"])
    elif k == "shop":
        day = date.fromisoformat(s["day"])
        if s["old"] is None:
            await _svc["shop"].clear_day(day)
        else:
            await _svc["shop"].set_day(day, int(s["old"]), False)
    elif k == "mark":
        day = date.fromisoformat(s["day"])
        await _svc["attendance"].set_mark(day, int(s["row"]), s["name"], s["old"])
        if _svc.get("att_store") is not None:
            await _svc["att_store"].record_marks(day, [(s["name"], s["old"])], None, int(time.time()))
    elif k == "product":
        await _svc["warehouse"].delete_product(s["name"])
        tracker = getattr(_svc["warehouse"], "product_log", None)
        if tracker is not None:
            await tracker.delete(s["name"])
    elif k == "supp":
        def restore(c: Any) -> None:
            for key in s["keys"]:
                c.execute("DELETE FROM low_stock_suppressions WHERE product_key = ?", (key,))
            for r in s["rows"]:
                c.execute(f"INSERT INTO low_stock_suppressions ({', '.join(r)}) VALUES ({', '.join('?' * len(r))})",
                          tuple(r.values()))
        _db.transaction(restore)
        tracker = getattr(_svc["warehouse"], "deficit_tracker", None)
        if tracker is not None:                                 # eski holatga qaytish — «yangi tanqis» emas
            tracker.known(s["keys"])
    await audit_trail.log("undo", k, {x: y for x, y in s.items() if x != "rows"})


async def _release(debt_id: int) -> None:
    from app.services import credit_inflow
    try:
        await credit_inflow.release(_svc["debts"]._db, int(debt_id))
    except Exception:
        logger.debug("↩️ qarz-kirim bog'lanishi yo'q", exc_info=True)


async def _after(op_id: str, days: set) -> None:
    from app.services import cache_bus
    wh, flows, settings = _svc.get("warehouse"), _svc.get("flows"), _svc.get("settings")
    if wh is not None:
        wh.invalidate()
        await wh.catalog(force=True)
    cache_bus.invalidate_all()
    try:
        if days and flows is not None and settings is not None:
            from app.handlers.ai_confirm import _sync_days
            await _sync_days(list(days), flows, settings)
        if days and getattr(wh, "unpriced_store", None) is not None:
            from app.handlers.warehouse import _reconcile_unpriced
            await _reconcile_unpriced(wh, await wh.unpriced())
        await _db.execute("DELETE FROM boss_ledger WHERE tx_key LIKE ? OR tx_key LIKE ?",
                          (f"%:{op_id}", f"%:{op_id}.%"))            # paket qatorlari: «<op>.<n>»
    except Exception:
        logger.debug("↩️ kunlik hisobni yangilab bo'lmadi", exc_info=True)
