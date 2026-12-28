"""🔔 Boss xabarlari daftari: takrorsiz yetkazish (dedup) + «Bossga yuborilmadi» yozuvlari.

1. **Dedup** (`claim`): har bir Boss xabari barqaror kalitga ega (`draft:<id>:notice`, `shop:2026-12-08`,
   `attendance:2026-12-08`, `evening:2026-12-08` ...). Kalit `boss_sent` jadvaliga atomar yoziladi
   (INSERT OR IGNORE): qo'lda tugma, AI agent va rejalashtiruvchi bir vaqtda yuborsa ham, Bossga faqat BIR nusxa
   boradi. Yetkazilmasa (`release`) — kalit bo'shatiladi va keyinroq qayta uriniladi.
   Bir amal (tasdiqlangan qoralama) ichida kalit berilmagan xabarlar uchun — `tx_scope` + matn xeshi.
2. **«Bossga yuborilmadi»** (`record`): ovoz / matn AI orqali kiritilgan operatsion yozuvlar (kirim, chiqim,
   oziq-ovqat, boshqa xarajat, qarzga xarid ...) Bossga darhol yuborilmaydi — shu daftarga
   `Bossga yuborilmadi` holati bilan yoziladi va 20:00 dagi yagona kechki hisobotda (`Kechki kunlik hisobot`)
   jamlanib, `Bossga yuborildi` ga o'tkaziladi.

Modul darajasidagi o'rnatish (`install(db)`) — audit_trail kabi: handlerlar, web server va jobs bir xil daftardan
foydalanadi. O'rnatilmagan bo'lsa (testlar) — dedup o'chiq, hammasi avvalgidek ishlaydi."""
from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Dict, Iterator, List, Optional

logger = logging.getLogger(__name__)

STATUS_PENDING = "Bossga yuborilmadi"
STATUS_SENT = "Bossga yuborildi"
STATUS_TEST = "🔕 Test rejimi (Bossga yuborilmadi)"     # sinov: real vaqt xabari o'chirilgan

# 🎙 AI (ovoz / matn) orqali kiritilganda Bossga darhol emas — kechki hisobotga yig'iladigan operatsion turlar
DEFERRED_KINDS = frozenset({
    "inflow", "outflow", "other", "shop", "food_tx", "debt_purchase", "debt_pay", "debt_close_months",
    "debt_settle_all", "adjust", "price", "del_in", "del_out", "edit_in", "edit_out", "del_other", "edit_other",
    "debt_edit", "debt_del", "to_cash",
})

SCHEMA = """
CREATE TABLE IF NOT EXISTS boss_sent (
    tx_key  TEXT PRIMARY KEY,
    sent_at INTEGER NOT NULL,
    via     TEXT
);
CREATE TABLE IF NOT EXISTS boss_ledger (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    tx_key     TEXT NOT NULL UNIQUE,
    day        TEXT NOT NULL,
    kind       TEXT NOT NULL,
    source     TEXT NOT NULL DEFAULT 'ai',
    user_id    INTEGER,
    who        TEXT,
    role       TEXT,
    payload    TEXT,
    card       TEXT,
    amount     REAL NOT NULL DEFAULT 0,
    status     TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    sent_at    INTEGER,
    sent_via   TEXT
);
CREATE INDEX IF NOT EXISTS idx_boss_ledger_day ON boss_ledger (day, status);
"""

_db = None
_TX: ContextVar[Optional[str]] = ContextVar("zz_boss_tx", default=None)


def install(db) -> None:
    """main.py: bir marta. Jadval yo'q bo'lsa yaratiladi (sinxron — start vaqtida)."""
    global _db
    _db = db
    conn = getattr(db, "_conn", None)
    lock = getattr(db, "_lock", None)
    if conn is not None and lock is not None:
        with lock:
            conn.executescript(SCHEMA)
            conn.commit()


def uninstall() -> None:
    global _db
    _db = None


def installed() -> bool:
    return _db is not None


@contextmanager
def tx_scope(key: Optional[str]) -> Iterator[None]:
    """Bitta amal (qoralama) davomida yuborilgan xabarlar shu kalit + matn xeshi bilan dedup qilinadi."""
    token = _TX.set(key)
    try:
        yield
    finally:
        _TX.reset(token)


def current_tx() -> Optional[str]:
    return _TX.get()


def scoped_key(text: str) -> Optional[str]:
    tx = _TX.get()
    if not tx:
        return None
    digest = hashlib.sha1(re.sub(r"\s+", " ", str(text or "")).encode("utf-8")).hexdigest()[:12]
    return f"{tx}:{digest}"


# ---------------- dedup ----------------
async def claim(key: Optional[str], via: str = "") -> bool:
    """True — shu kalit birinchi marta (yuborish mumkin); False — allaqachon yuborilgan / yuborilmoqda."""
    if not key or _db is None:
        return True
    try:
        n = await _db.execute_count("INSERT OR IGNORE INTO boss_sent (tx_key, sent_at, via) VALUES (?, ?, ?)",
                                    (key, int(time.time()), via or ""))
        return n == 1
    except Exception:
        logger.warning("Boss dedup kalitini yozib bo'lmadi: %s", key, exc_info=True)
        return True


async def release(key: Optional[str]) -> None:
    """Yetkazilmadi — kalit bo'shatiladi (keyingi urinish yubora oladi)."""
    if not key or _db is None:
        return
    try:
        await _db.execute("DELETE FROM boss_sent WHERE tx_key = ?", (key,))
    except Exception:
        logger.warning("Boss dedup kalitini bo'shatib bo'lmadi: %s", key, exc_info=True)


async def was_sent(key: str) -> bool:
    if not key or _db is None:
        return False
    row = await _db.fetchone("SELECT 1 FROM boss_sent WHERE tx_key = ?", (key,))
    return row is not None


# ---------------- «Bossga yuborilmadi» yozuvlari ----------------
def amount_of(kind: str, payload: Dict[str, Any]) -> float:
    p = payload or {}
    for k in ("amount", "add"):
        try:
            if p.get(k) not in (None, ""):
                return float(p[k])
        except (TypeError, ValueError):
            pass
    try:
        if kind == "inflow" and p.get("price") and p.get("qty"):
            return float(p["price"]) * float(p["qty"])
    except (TypeError, ValueError):
        pass
    return 0.0


async def record(key: str, day: str, kind: str, payload: Dict[str, Any], *, source: str = "ai",
                 user_id: Optional[int] = None, who: str = "", role: str = "", card: str = "",
                 status: str = STATUS_PENDING) -> bool:
    """Yozuvni daftarga qo'shadi (kalit bo'yicha takrorsiz). True — yangi yozuv."""
    if _db is None or not key:
        return False
    try:
        n = await _db.execute_count(
            "INSERT OR IGNORE INTO boss_ledger (tx_key, day, kind, source, user_id, who, role, payload, card, "
            "amount, status, created_at, sent_at, sent_via) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (key, day, kind, source, user_id, who, role, json.dumps(payload or {}, ensure_ascii=False, default=str),
             card or "", amount_of(kind, payload), status, int(time.time()),
             int(time.time()) if status == STATUS_SENT else None, "instant" if status == STATUS_SENT else None))
        return n == 1
    except Exception:
        logger.warning("Boss daftariga yozib bo'lmadi: %s", key, exc_info=True)
        return False


async def mark_sent(key: str, via: str) -> None:
    if _db is None or not key:
        return
    await _db.execute("UPDATE boss_ledger SET status = ?, sent_at = ?, sent_via = ? WHERE tx_key = ? AND status != ?",
                      (STATUS_SENT, int(time.time()), via, key, STATUS_SENT))


def _row(r) -> Dict[str, Any]:
    d = dict(r)
    try:
        d["payload"] = json.loads(d.get("payload") or "{}")
    except ValueError:
        d["payload"] = {}
    return d


async def entries(day: str, status: Optional[str] = None) -> List[Dict[str, Any]]:
    if _db is None:
        return []
    if status:
        rows = await _db.fetchall("SELECT * FROM boss_ledger WHERE day = ? AND status = ? ORDER BY id", (day, status))
    else:
        rows = await _db.fetchall("SELECT * FROM boss_ledger WHERE day = ? ORDER BY id", (day,))
    return [_row(r) for r in rows]


async def pending(day: str) -> List[Dict[str, Any]]:
    return await entries(day, STATUS_PENDING)


async def close_day(day: str, via: str = "evening") -> int:
    """Kechki hisobot yetkazildi: kunning barcha «Bossga yuborilmadi» yozuvlari -> «Bossga yuborildi»."""
    if _db is None:
        return 0
    rows = await pending(day)
    now = int(time.time())
    for r in rows:
        await _db.execute("UPDATE boss_ledger SET status = ?, sent_at = ?, sent_via = ? WHERE id = ? AND status = ?",
                          (STATUS_SENT, now, via, r["id"], STATUS_PENDING))
        await claim(f"{r['tx_key']}:notice", via)     # keyinroq hech qanday yo'l bilan alohida yuborilmaydi
    return len(rows)


# ---------------- kechki hisobot uchun matn ----------------
KIND_GROUP = {
    "inflow": "in", "del_in": "in", "edit_in": "in", "price": "in",
    "outflow": "out", "del_out": "out", "edit_out": "out", "adjust": "out",
    "shop": "food", "food_tx": "food",
    "other": "other", "del_other": "other", "edit_other": "other",
    "debt_purchase": "debt", "debt_pay": "debt", "debt_close_months": "debt", "debt_settle_all": "debt",
    "debt_edit": "debt", "debt_del": "debt", "to_cash": "debt",
}
GROUP_ORDER = ("in", "out", "food", "other", "debt")


def group_of(e: Dict[str, Any]) -> str:
    """To'langan (naqd / karta) xarid — qarz emas, kirim bo'limida."""
    if e.get("kind") == "debt_purchase" and (e.get("payload") or {}).get("cash"):
        return "in"
    return KIND_GROUP.get(e.get("kind", ""), "other")


def entry_line(t: Dict[str, str], lang: str, e: Dict[str, Any]) -> str:
    """Bitta yozuv — bitta qator (Bossning tilida, «500,000 uzs»)."""
    from app.services import notices
    from app.services.textfix import esc, plain
    kind, p, who = e.get("kind", ""), e.get("payload") or {}, e.get("who") or ""
    text: Optional[str] = None
    try:
        if kind == "shop" and (p.get("add") or p.get("amount")):
            text = notices.food_added(t, p.get("iso"), p.get("add") or p.get("amount"), who, p.get("description") or "")
        elif kind == "debt_purchase":
            text = (f"🏪 {esc(p.get('store') or '')}: {esc(p.get('description') or '')} — "
                    f"{notices.money(p.get('amount'))}\n👤 {esc(who)}")
            if p.get("cash"):
                paid = " · ".join(x for x in ("Karta" if p.get("method") == "karta" else "Naqd", p.get("payer")) if x)
                text += f"\n✅ {esc(paid)}"
        elif kind == "debt_pay":
            text = f"✅ {esc(p.get('store') or '')}: −{notices.money(p.get('amount'))}\n👤 {esc(who)}"
        else:
            text = notices.build(t, lang, kind, p, who, e.get("card") or "")
    except Exception:
        logger.debug("Kechki hisobot qatori qurilmadi: %s", kind, exc_info=True)
    if not text:
        first = next((ln for ln in re.sub(r"<[^>]+>", "", e.get("card") or "").splitlines() if ln.strip()), kind)
        text = f"{esc(plain(first))}\n👤 {esc(who)}"
    parts = [ln.strip() for ln in text.splitlines() if ln.strip()]
    return "• " + " · ".join(parts)
