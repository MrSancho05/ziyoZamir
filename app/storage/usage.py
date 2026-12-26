"""⚡ Shaxsiy tezkor tanlov (SQLite `user_product_stats`): kim qaysi tovarni nechta marta kirim / chiqim qilgan."""
from __future__ import annotations

import time
from datetime import date, timedelta
from typing import Any, List, Sequence

from app.services import actor
from app.services.mirror_tables import SCHEMA

DAYS = 14


class UsageStore:
    def __init__(self, db: Any) -> None:
        self._db = db
        ddl = next(s for s in SCHEMA.split(";\n") if "user_product_stats" in s)
        db.transaction(lambda c: c.execute(ddl))

    async def bump(self, keys: Sequence[str], direction: str, today: date) -> None:
        uid = actor.current().user_id
        if uid is None:
            return
        for key in keys:
            await self._db.execute(
                "INSERT INTO user_product_stats (user_id, product_key, direction, day, count, last_used_at) "
                "VALUES (?, ?, ?, ?, 1, ?) ON CONFLICT(user_id, product_key, direction, day) DO UPDATE SET "
                "count = count + 1, last_used_at = excluded.last_used_at",
                (uid, key, direction, today.isoformat(), time.time()))

    async def top(self, user_id: int, direction: str, today: date, days: int = DAYS) -> List[str]:
        rows = await self._db.fetchall(
            "SELECT product_key FROM user_product_stats WHERE user_id = ? AND direction = ? AND day > ? "
            "GROUP BY product_key ORDER BY SUM(count) DESC, MAX(last_used_at) DESC",
            (user_id, direction, (today - timedelta(days=days)).isoformat()))
        return [r["product_key"] for r in rows]
