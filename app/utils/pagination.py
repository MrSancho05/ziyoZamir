import math
from typing import Sequence, TypeVar

T = TypeVar("T")


def paginate(items: Sequence[T], page: int, size: int) -> tuple[Sequence[T], int, int]:
    """(sahifadagi elementlar, to'g'rilangan sahifa raqami, jami sahifalar) qaytaradi."""
    total_pages = max(1, math.ceil(len(items) / size))
    page = min(max(page, 0), total_pages - 1)
    start = page * size
    return items[start:start + size], page, total_pages


async def safe_edit(message, text: str, reply_markup=None) -> None:
    """Sahifalash: DOIM o'sha xabar tahrirlanadi (yangi xabar yuborilmaydi).
    Bir xil sahifa qayta bosilsa (⏩ oxirgi sahifada) Telegram «message is not modified» qaytaradi — e'tiborsiz."""
    from aiogram.exceptions import TelegramBadRequest
    try:
        await message.edit_text(text, reply_markup=reply_markup)
    except TelegramBadRequest as e:
        if "not modified" not in str(e).lower():
            raise
