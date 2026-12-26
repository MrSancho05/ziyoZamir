"""💾 Kunlik zaxira: SQLite ning izchil nusxasi (`.backup`) -> gzip -> Admin(lar)ga hujjat; lokal papkada oxirgi N ta."""
from __future__ import annotations

import asyncio
import gzip
import logging
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

logger = logging.getLogger(__name__)

KEEP = 10
MAX_SEND = 49 * 1024 * 1024                 # Telegram bot hujjati chegarasi


def create(db: Any, folder: Path, now: datetime, keep: int = KEEP) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    raw = folder / f".{now:%Y%m%d_%H%M%S}.db"
    out = folder / f"ziyozamir_{now:%Y%m%d_%H%M%S}.db.gz"
    try:
        db.snapshot(raw)
        with open(raw, "rb") as src, gzip.open(out, "wb", compresslevel=6) as dst:
            shutil.copyfileobj(src, dst)
        out.chmod(0o600)                    # ichida shaxsiy ma'lumot bor
    finally:
        raw.unlink(missing_ok=True)
    for old in sorted(folder.glob("ziyozamir_*.db.gz"))[:-max(1, keep)]:
        old.unlink(missing_ok=True)
    return out


async def run(bot: Any, db: Any, chat_ids: Iterable[int], folder: Path, now: datetime, keep: int = KEEP) -> int:
    """Nusxa oladi va FAQAT Admin chatiga yuboradi. Qaytaradi: yetkazilganlar soni."""
    from aiogram.types import FSInputFile
    path = await asyncio.to_thread(create, db, folder, now, keep)
    size = path.stat().st_size
    if size > MAX_SEND:
        logger.warning("💾 Zaxira %d MB — Telegram ga sig'maydi, faqat serverda saqlandi", size // 1024 // 1024)
        return 0
    sent = 0
    for chat in chat_ids:
        try:
            await bot.send_document(chat, FSInputFile(path), caption=f"💾 Zaxira nusxa — {now:%d.%m.%Y %H:%M}",
                                    disable_notification=True)
            sent += 1
        except Exception:
            logger.warning("💾 Zaxirani %s ga yuborib bo'lmadi", chat, exc_info=True)
    return sent
