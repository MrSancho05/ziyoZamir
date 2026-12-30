"""🔄 Google Sheets -> SQLite: qo'lda o'chirilgan / o'zgartirilgan qatorlar botda ham aks etsin.

* Приход / Расход / qoldiqlar — SQLite nusxasi Google holatidan qayta olinadi (`Mirror.pull`): yuborilmagan
  (`sync_queue`) amallar ustiga qayta qo'yiladi, shuning uchun hech qachon yo'qolmaydi; qoldiq formulalari o'zi
  qayta hisoblanadi.
* Qarzlar — manbasi SQLite `supplier_debts`, shuning uchun alohida solishtiriladi (`pull_sheet_changes`).

Qachon: fon ishchisi har 15 s nusxani yangilaydi (o'zgarsa — qarzlar ham darhol), har 5 daqiqada to'liq
solishtirish, va so'rov oldidan (AI so'rovi, tahrir / o'chirish qidiruvi) — oxirgi o'qish 5 s dan eski bo'lsa."""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Dict, Optional

from app.services import write_behind as wb

logger = logging.getLogger(__name__)

PERIOD = 300.0
TTL = 5.0

_sheets: Any = None
_debts: Any = None
_warehouse: Any = None
_lock: Optional[asyncio.Lock] = None
_done_at = 0.0


def install(sheets: Any, debts: Any = None, warehouse: Any = None) -> None:
    global _sheets, _debts, _lock, _done_at, _warehouse
    _sheets, _debts, _lock, _done_at, _warehouse = sheets, debts, None, 0.0, warehouse


def uninstall() -> None:
    install(None, None)


async def reconcile_from_sheets(ttl: float = 0.0) -> Dict[str, int]:
    """Google Sheets dagi holatni SQLite ga oladi. `ttl` — oxirgi solishtirish shundan yangi bo'lsa, hech narsa
    qilinmaydi (tez-tez yozilgan xabarlar Google API ni band qilmaydi). Xato — jim: o'qish to'xtamaydi."""
    global _lock, _done_at
    if _sheets is None:
        return {}
    if _lock is None:
        _lock = asyncio.Lock()
    async with _lock:
        mirror = _sheets.mirror if getattr(_sheets, "is_local", False) else None
        fresh_at = max(_done_at, mirror.pulled_at if mirror is not None else 0.0)
        if ttl and time.monotonic() - fresh_at < ttl:
            return {}
        try:
            if mirror is not None:
                await mirror.pull()
            res = await _pull_debts()
        except Exception:
            logger.warning("🔄 Google Sheets bilan solishtirib bo'lmadi", exc_info=True)
            return {}
        _done_at = time.monotonic()
        return res


async def _pull_debts() -> Dict[str, int]:
    if _debts is None:
        return {}
    with wb.group(""):                      # solishtirish yozuvlari foydalanuvchi amalining ↩️ Undo siga kirmaydi
        res = await _debts.pull_sheet_changes()
        mirror = _sheets.mirror if _sheets is not None and getattr(_sheets, "is_local", False) else None
        if _warehouse is not None and mirror is not None and not mirror.unapplied:
            await _warehouse._paid_log([_warehouse.today()])      # 🟢 «Приход» da qo'lda o'chirilgan to'lov izi
        return res


def changed() -> None:
    """Fon o'qishi Google da o'zgarish topdi — qarzlar ham darhol solishtiriladi."""
    async def job() -> None:
        try:
            await _pull_debts()
        except Exception:
            logger.warning("🔄 Qarzlarni Google Sheets bilan solishtirib bo'lmadi", exc_info=True)
    if _debts is not None:
        try:
            asyncio.get_running_loop().create_task(job())
        except RuntimeError:
            pass


async def run() -> None:
    while True:
        await asyncio.sleep(PERIOD)
        await reconcile_from_sheets()
