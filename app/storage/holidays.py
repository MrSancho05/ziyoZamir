"""📅 Rasmiy dam kunlari (SQLite): yangi / qayta yaratilgan oy bloklari ham ularni qizil qilib belgilaydi.

`days` — xotiradagi nusxa: Google Sheets bilan ishlaydigan sinxron kod (alohida oqim) shundan o'qiydi."""
from __future__ import annotations

import time
from datetime import date
from typing import Iterable, Optional, Set

from app.storage.database import Database

SCHEMA = """
CREATE TABLE IF NOT EXISTS holidays (
    day        TEXT PRIMARY KEY,
    created_by INTEGER,
    created_at INTEGER NOT NULL
);
"""


class HolidayStore:
    def __init__(self, db: Database) -> None:
        self._db = db
        self._loaded = False
        self.days: Set[date] = set()

    async def load(self) -> Set[date]:
        if not self._loaded:
            await self._db.execute(SCHEMA)
            rows = await self._db.fetchall("SELECT day FROM holidays")
            self.days = {date.fromisoformat(r["day"]) for r in rows}
            self._loaded = True
        return self.days

    async def add(self, days: Iterable[date], by: Optional[int] = None) -> None:
        await self.load()
        for d in days:
            await self._db.execute("INSERT OR IGNORE INTO holidays (day, created_by, created_at) VALUES (?, ?, ?)",
                                   (d.isoformat(), by, int(time.time())))
            self.days = self.days | {d}

    async def remove(self, days: Iterable[date]) -> None:
        await self.load()
        for d in days:
            await self._db.execute("DELETE FROM holidays WHERE day = ?", (d.isoformat(),))
            self.days = self.days - {d}
