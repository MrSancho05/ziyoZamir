"""🔕 Test rejimi (`silent_test_mode`): sinov paytida Bossga real vaqtdagi operatsion xabarlar yuborilmaydi.

* Saqlanadi: SQLite `app_settings` (key / value) — bot qayta ishga tushsa ham holat o'zgarmaydi.
  Birinchi ishga tushishda (yozuv yo'q) — YOQILGAN (`DEFAULT = True`).
* YOQILGAN: kirim, chiqim, oziq-ovqat, boshqa xarajat, qarz, mahsulot / do'kon tahriri, o'chirishlar tasdiqlanganda
  Boss (va Admin nusxasi, sklad / admin ogohlantirishlari) real vaqtda HECH NARSA olmaydi —
  `notify.boss_muted()` shu yerdan o'qiydi. Rejalashtirilgan kunlik hisobotlar (`OpsScheduler`, `ReportScheduler`
  — `notify.scheduled_task()` belgisi bilan) va ataylab «📤 Bossga yuborish» tugmalari odatdagidek ishlaydi.
* O'CHIRILGAN: hamma real vaqt xabarlari darhol qaytadi (kod o'zgartirilmaydi).
Boshqarish: Admin «🛠 Boshqaruv» dagi tugma yoki /test_mode buyrug'i."""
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
