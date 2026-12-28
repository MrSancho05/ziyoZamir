"""👤 «Qarz kimga yoziladi?» va «Pulni kim berdi?» tugmalaridagi nomlar (SQLite: `payment_actors`).

Standart nomlar doim turadi; foydalanuvchi «➕ Yangi» bilan qo'shgani saqlanadi va keyingi safar 1 bosishda chiqadi."""
from __future__ import annotations

import logging
import time
from typing import Any, List

logger = logging.getLogger(__name__)

DEBTOR, PAYER = "debtor", "payer"
DEFAULTS = {DEBTOR: ("Асил",), PAYER: ("З-З-М", "Асил")}
MAX_SHOWN = 12
SCHEMA = """
CREATE TABLE IF NOT EXISTS payment_actors (
    kind       TEXT NOT NULL,
    key        TEXT NOT NULL,
    name       TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    PRIMARY KEY (kind, key)
)
"""


def _key(name: str) -> str:
    return " ".join(str(name or "").split()).casefold()


def clean_name(text: Any) -> str:
    """Tugma va varaq uchun nom: ortiqcha bo'shliqsiz, «·» (izoh ajratgichi) siz, 30 belgigacha."""
    name = " ".join(str(text or "").replace("·", " ").split()).strip(" .,;:-—=+")[:30]
    return name if any(ch.isalpha() for ch in name) else ""


async def names(db: Any, kind: str) -> List[str]:
    out = list(DEFAULTS[kind])
    if db is None:
        return out
    try:
        await db.execute(SCHEMA)
        rows = await db.fetchall("SELECT name FROM payment_actors WHERE kind = ? ORDER BY created_at, name", (kind,))
    except Exception:
        logger.exception("payment_actors ni o'qib bo'lmadi")
        return out
    have = {_key(n) for n in out}
    out += [r["name"] for r in rows if _key(r["name"]) not in have]
    return out[:MAX_SHOWN]


async def add(db: Any, kind: str, text: Any) -> str:
    """Yangi nom saqlanadi; allaqachon bor bo'lsa — o'sha yozuvi qaytadi ('' — nom yaroqsiz)."""
    name = clean_name(text)
    if not name:
        return ""
    for known in await names(db, kind):
        if _key(known) == _key(name):
            return known
    if db is not None:
        await db.execute("INSERT OR IGNORE INTO payment_actors (kind, key, name, created_at) VALUES (?, ?, ?, ?)",
                         (kind, _key(name), name, int(time.time())))
    return name
