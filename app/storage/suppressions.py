"""🔇 Tanqis eslatmasidan yashirilgan mahsulotlar (SQLite): `snooze` — muddatli, `mute` — doimiy.

Vaqt — unix soniya (vaqt mintaqasiga bog'liq emas; ekranda Asia/Tashkent bo'yicha ko'rsatiladi). Muddati o'tgan
`snooze` hech qayerda hisobga olinmaydi, ya'ni mahsulot o'z-o'zidan tanqislar ro'yxatiga qaytadi."""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import List, Optional

from app.storage.database import Database

SNOOZE, MUTE = "snooze", "mute"

SCHEMA = """
CREATE TABLE IF NOT EXISTS low_stock_suppressions (
    product_key    TEXT PRIMARY KEY,
    product_name   TEXT NOT NULL,
    mode           TEXT NOT NULL,
    until_ts       INTEGER,
    set_by_user_id INTEGER,
    set_by_role    TEXT NOT NULL,
    created_at     INTEGER NOT NULL,
    updated_at     INTEGER NOT NULL
);
"""


def product_key(name: str) -> str:
    return " ".join(str(name).split()).casefold()


@dataclass(frozen=True)
class Suppression:
    product_key: str
    product_name: str
    mode: str
    until_ts: Optional[int]
    set_by_user_id: Optional[int]
    set_by_role: str


class SuppressionStore:
    def __init__(self, db: Database) -> None:
        self._db = db
        self._ready = False

    async def _ensure(self) -> None:
        if not self._ready:
            await self._db.execute(SCHEMA)
            self._ready = True

    async def list_active_suppressions(self, now: Optional[float] = None) -> List[Suppression]:
        await self._ensure()
        now = time.time() if now is None else now
        rows = await self._db.fetchall(
            "SELECT * FROM low_stock_suppressions WHERE mode = ? OR until_ts > ? ORDER BY product_name",
            (MUTE, int(now)))
        return [Suppression(r["product_key"], r["product_name"], r["mode"], r["until_ts"], r["set_by_user_id"],
                            r["set_by_role"]) for r in rows]

    async def is_product_suppressed(self, key: str, now: Optional[float] = None) -> bool:
        await self._ensure()
        now = time.time() if now is None else now
        row = await self._db.fetchone(
            "SELECT 1 AS x FROM low_stock_suppressions WHERE product_key = ? AND (mode = ? OR until_ts > ?)",
            (product_key(key), MUTE, int(now)))
        return row is not None

    async def set_suppression(self, name: str, mode: str, user_id: Optional[int], role: str,
                              days: Optional[int] = None, now: Optional[float] = None) -> None:
        if mode not in (SNOOZE, MUTE) or (mode == SNOOZE and not days):
            raise ValueError(f"noto'g'ri yashirish turi: {mode} {days}")
        await self._ensure()
        now = int(time.time() if now is None else now)
        until = now + days * 86400 if mode == SNOOZE else None
        await self._db.execute(
            "INSERT INTO low_stock_suppressions (product_key, product_name, mode, until_ts, set_by_user_id, "
            "set_by_role, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(product_key) DO UPDATE SET product_name = excluded.product_name, mode = excluded.mode, "
            "until_ts = excluded.until_ts, set_by_user_id = excluded.set_by_user_id, "
            "set_by_role = excluded.set_by_role, updated_at = excluded.updated_at",
            (product_key(name), name, mode, until, user_id, role, now, now))

    async def clear_suppression(self, key: str) -> None:
        await self._ensure()
        await self._db.execute("DELETE FROM low_stock_suppressions WHERE product_key = ?", (product_key(key),))

    async def rename(self, old: str, new: str) -> None:
        """✏️ Mahsulot nomi o'zgarsa yashirish ham yangi nomga o'tadi."""
        await self._ensure()
        if product_key(old) != product_key(new):
            await self.clear_suppression(new)
        await self._db.execute(
            "UPDATE low_stock_suppressions SET product_key = ?, product_name = ? WHERE product_key = ?",
            (product_key(new), new, product_key(old)))
