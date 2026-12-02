import asyncio
import threading
import time
from datetime import datetime
from typing import Any, Callable, Dict, Optional, Tuple

import gspread

from app.config import Settings


WORKSHEET_TTL = 120.0        # soniya: jadvalda qo'lda o'chirilgan / qayta nomlangan varaq shu vaqtda seziladi
# shu amallardan keyin keshdagi Worksheet obyektlari (qator soni, varaqlar ro'yxati) eskiradi
_STRUCTURAL = ("batch_update", "add_worksheet", "del_worksheet", "duplicate_sheet", "reorder_worksheets")


class BackOffClient(gspread.http_client.BackOffHTTPClient):
    """429 / 408 / 5xx: 2, 4, 8 … 64 s kutib qayta (jami ~2 daqiqa); undan keyin xato qaytadi."""
    _MAX_BACKOFF = 64


class CachedSpreadsheet:
    """gspread `Spreadsheet.worksheet(title)` har chaqiruvda metadata so'raydi (~0.4 s). Bu o'ram Worksheet
    obyektini eslab qoladi; tuzilmani o'zgartiradigan amallardan keyin kesh tozalanadi."""

    def __init__(self, spreadsheet: Any) -> None:
        self._ss = spreadsheet
        self._cache: Dict[str, Tuple[float, Any]] = {}

    def worksheet(self, title: str) -> Any:
        hit = self._cache.get(title)
        if hit is not None and time.monotonic() - hit[0] < WORKSHEET_TTL:
            return hit[1]
        ws = self._ss.worksheet(title)
        self._cache[title] = (time.monotonic(), ws)
        return ws

    def forget(self) -> None:
        self._cache.clear()

    def __getattr__(self, name: str) -> Any:
        attr = getattr(self._ss, name)
        if name not in _STRUCTURAL:
            return attr

        def structural(*args: Any, **kwargs: Any) -> Any:
            try:
                return attr(*args, **kwargs)
            finally:
                self._cache.clear()
        return structural


class SheetsClient:
    """Google Sheets bilan ishlaydi. gspread sinxron, shuning uchun barcha
    chaqiruvlar alohida oqimda, bitta qulf (lock) ostida bajariladi."""

    def __init__(self, settings: Settings) -> None:
        # ⏳ Google Sheets: daqiqasiga 60 o'qish chegarasi (429) — so'rov darajasida kutib qayta yuboriladi
        # (butun amal qayta bajarilmaydi, yozuvlar ikki marta tushmaydi)
        gc = gspread.service_account(filename=str(settings.credentials_file), http_client=BackOffClient)
        self._spreadsheet = CachedSpreadsheet(gc.open(settings.spreadsheet_name))
        self._tz = settings.timezone
        self._titles: Dict[str, Tuple[float, bool]] = {}
        self._inventory_base = settings.worksheet_name
        self._lock = threading.Lock()

    @property
    def spreadsheet(self):
        return self._spreadsheet

    def _locked(self, fn: Callable[..., Any], args: tuple, kwargs: dict) -> Any:
        with self._lock:
            try:
                return fn(*args, **kwargs)
            except Exception:
                forget = getattr(self._spreadsheet, "forget", None)   # keshdagi varaq eskirgan bo'lishi mumkin
                if forget is not None:
                    forget()
                raise

    async def run(self, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        return await asyncio.to_thread(self._locked, fn, args, kwargs)

    # ---------- 📅 yil qo'shimchali varaqlar: «Приход 2026», «Расход 2026», ... ----------
    def _exists(self, title: str) -> bool:
        hit = self._titles.get(title)
        if hit is not None and time.monotonic() - hit[0] < WORKSHEET_TTL:
            return hit[1]
        try:
            self._spreadsheet.worksheet(title)
            ok = True
        except gspread.exceptions.WorksheetNotFound:
            ok = False
        self._titles[title] = (time.monotonic(), ok)
        return ok

    def year_title(self, base: str, year: Optional[int] = None) -> str:
        """`{base} {year}` bor bo'lsa — o'sha; bo'lmasa eng yaqin oldingi yil varag'i (yangi yil varag'i hali
        yaratilmagan bo'lsa ham bot ishlayveradi); hech biri bo'lmasa — yilsiz eski nom (orqaga moslik)."""
        y = year or datetime.now(self._tz).year
        for yy in (y, y - 1, y - 2):
            title = f"{base} {yy}"
            if self._exists(title):
                return title
        return base

    def forget_titles(self) -> None:
        self._titles.clear()
        forget = getattr(self._spreadsheet, "forget", None)
        if forget is not None:
            forget()

    async def get_records(self) -> list[dict[str, Any]]:
        title = self.year_title(self._inventory_base)
        return await self.run(lambda: self._spreadsheet.worksheet(title).get_all_records())
