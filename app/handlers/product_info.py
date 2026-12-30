"""📦 AI / matnli so'rov natijasidagi mahsulot kartasi (tugma kartasi bilan bir xil)."""
from __future__ import annotations

from typing import Any, Dict, Optional

from aiogram.fsm.context import FSMContext
from aiogram.types import Message

from app.core.permissions import Role
from app.keyboards import warehouse as wkb
from app.models import User
from app.services import product_card
from app.services.ai_agent import sees_prices


async def send_card(message: Message, t: Dict[str, str], user: User, name: str, warehouse: Any,
                    state: Optional[FSMContext] = None) -> None:
    product = await warehouse.product(name)
    if product is None:
        await message.answer(t["wh_not_in_catalog"])
        return
    markup = None
    if state is not None and user.role in (Role.STOREKEEPER, Role.ADMIN):      # 📥 / 📤 / ✏️ tugmalari
        await state.clear()
        await state.update_data(lookup=[product.name], view="item")
        markup = wkb.lookup_kb(t, 0)
    text = await product_card.build(t, product, warehouse, prices=sees_prices(user.role))
    await message.answer(text, reply_markup=markup)
