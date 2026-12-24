"""🟢 Bot jonli (production) rejimda: `main.py` har ishga tushishda `go_live()` ni chaqiradi.

Eski «jim sinov» holati (`silent_test_mode`) foydalanuvchiga ochiq emas: buyruq va tugma ro'yxatdan o'tkazilmaydi,
serverdagi bazada saqlanib qolgan yoqilgan holat ham majburan o'chiriladi. Modul faqat ichki testlar uchun qoldi."""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

KEY = "silent_test_mode"
DEFAULT = True

_db = None
_on: bool = DEFAULT


async def install(db) -> bool:
    """Jadval + holatni o'qish (yozuv yo'q bo'lsa DEFAULT yoziladi). Qaytaradi: joriy holat."""
    global _db, _on
    _db = db
    await db.execute("CREATE TABLE IF NOT EXISTS app_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    row = await db.fetchone("SELECT value FROM app_settings WHERE key = ?", (KEY,))
    if row is None:
        await db.execute("INSERT OR IGNORE INTO app_settings (key, value) VALUES (?, ?)", (KEY, "1" if DEFAULT else "0"))
        _on = DEFAULT
    else:
        _on = str(row["value"]).strip() in ("1", "true", "True", "on")
    logger.info("🔕 Test rejimi: %s", "YOQILGAN" if _on else "o'chirilgan")
    return _on


async def go_live(db) -> None:
    """Production: saqlangan holatdan qat'i nazar o'chiradi (barcha real vaqt xabarlari yuboriladi)."""
    await install(db)
    await set_on(False)


def is_on() -> bool:
    return _on


async def set_on(on: bool) -> bool:
    """Darhol kuchga kiradi (xotira) va SQLite ga yoziladi."""
    global _on
    _on = bool(on)
    if _db is not None:
        await _db.execute("INSERT OR REPLACE INTO app_settings (key, value) VALUES (?, ?)", (KEY, "1" if _on else "0"))
    logger.info("🔕 Test rejimi -> %s", "YOQILGAN" if _on else "o'chirilgan")
    return _on
