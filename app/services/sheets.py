import asyncio
import threading
import time
from typing import Any, Callable, Dict, Tuple

import gspread

from app.config import Settings


WORKSHEET_TTL = 120.0        # soniya: jadvalda qo'lda o'chirilgan / qayta nomlangan varaq shu vaqtda seziladi
# shu amallardan keyin keshdagi Worksheet obyektlari (qator soni, varaqlar ro'yxati) eskiradi
_STRUCTURAL = ("batch_update", "add_worksheet", "del_worksheet", "duplicate_sheet", "reorder_worksheets")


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
        gc = gspread.service_account(filename=str(settings.credentials_file))
        self._spreadsheet = CachedSpreadsheet(gc.open(settings.spreadsheet_name))
        self._worksheet = self._spreadsheet.worksheet(settings.worksheet_name)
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

    async def get_records(self) -> list[dict[str, Any]]:
        return await self.run(self._worksheet.get_all_records)
