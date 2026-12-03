"""🥗 Yagona «Озиқ-овқат» hisobi: eski nomlarni birlashtirish + «Магазин {yil}» -> «Долги / Баланс» fon sinxroni.

1) Migratsiya (idempotent, har ishga tushishda): «Do'kon xarajati», «Bozorlik», «Oziq-ovqat», «Дўкон харажати» ...
   * «Прочие расходы {yil}» — «Категория» katagi «Озиқ-овқат» ga yoziladi; avval oziq-ovqat deb sanalmagan
     qatorlar uchun «Долги магазинам» da qarz yozuvi (🔴 Активный долг) yaratiladi;
   * «Долги магазинам» / «Баланс магазинов» / SQLite — do'kon nomi «Озиқ-овқат» ga (bitta karta).
2) «Магазин {yil}» — asosiy manba: har 0 dan katta katak = faol oziq-ovqat qarzi. Varaqda qo'lda kiritilgan
   summalar har `INTERVAL` soniyada qarz jurnaliga ko'chiriladi (tx_id bilan; bir martada `BATCH` kun)."""
from __future__ import annotations

import asyncio
import logging
from datetime import date, datetime
from typing import Dict, List

from app.services.resolve import FOOD_CATEGORY, FOOD_STORE, food_label_key, is_food_label

logger = logging.getLogger(__name__)
INTERVAL = 30.0
BATCH = 10


def _key(s: str) -> str:
    return " ".join(str(s or "").split()).casefold()


# ---------------- 1) nomlarni birlashtirish ----------------
def _other_fix_sync(other) -> List[tuple]:
    """«Прочие расходы» varaqlarida eski oziq-ovqat nomlari -> «Озиқ-овқат». Qaytaradi: [(kun, izoh, summa, kim)]
    — avval oziq-ovqat deb sanalmagan (qarzga ko'chirilmagan) qatorlar."""
    from gspread.exceptions import WorksheetNotFound
    from gspread.utils import ValueInputOption, ValueRenderOption, rowcol_to_a1

    from app.services.other_expenses import _cell, _header_index, parse_number, to_date
    moved: List[tuple] = []
    for title in other._titles():
        try:
            ws = other._sheets.spreadsheet.worksheet(title)
        except WorksheetNotFound:
            continue
        values = ws.get_all_values(value_render_option=ValueRenderOption.unformatted)
        if not values:
            continue
        h = _header_index(values, "Категория", "Сумма")
        c = other._cols(values[h])
        if c["cat"] is None:
            continue
        data = []
        for i, row in enumerate(values[h + 1:], start=h + 2):
            cat = str(_cell(row, c["cat"])).strip()
            if not cat or cat == FOOD_CATEGORY or not is_food_label(cat):
                continue
            data.append({"range": rowcol_to_a1(i, c["cat"] + 1), "values": [[FOOD_CATEGORY]]})
            amount, day = parse_number(_cell(row, c["sum"])), to_date(_cell(row, c["date"]), date.today().year)
            was_food = food_label_key(cat) == food_label_key(FOOD_CATEGORY)
            if amount and day is not None and not was_food:
                moved.append((day, str(_cell(row, c["desc"])).strip(), float(amount),
                              str(_cell(row, c["who"])).strip()))
        if data:
            ws.batch_update(data, value_input_option=ValueInputOption.raw)
            logger.info("🥗 «%s»: %d ta eski oziq-ovqat kategoriyasi «%s» ga o'zgartirildi", title, len(data),
                        FOOD_CATEGORY)
    return moved


async def migrate_labels(other, debts) -> Dict[str, int]:
    """Idempotent: ikkinchi marta ishlatilsa hech narsa o'zgarmaydi."""
    from app.services import audit_trail, cache_bus
    out = {"other": 0, "mirrored": 0, "stores": 0}
    with audit_trail.quiet():
        if debts is not None:
            await debts.ensure_food_store()
            for name in await debts.stores():
                if _key(name) != _key(FOOD_STORE) and is_food_label(name):
                    await debts.rename_store(name, FOOD_STORE)
                    out["stores"] += 1
            if out["stores"]:
                await _dedupe_summary(debts)
        if other is not None:
            moved = await other._sheets.run(_other_fix_sync, other)
            out["other"] = len(moved)
            other.reset_cache()
            mirror = getattr(other, "food_mirror", None)
            for day, desc, amount, who in moved:
                if mirror is not None:
                    await mirror.added(day, desc, amount, who or "—")      # 🔴 Активный долг
                    out["mirrored"] += 1
    if any(out.values()):
        logger.info("🥗 Oziq-ovqat nomlari birlashtirildi: %s", out)
        cache_bus.invalidate_all()
    return out


async def _dedupe_summary(debts) -> None:
    """Ikki do'kon bitta «Озиқ-овқат» bo'ldi: «Баланс магазинов» da ortiqcha qator olib tashlanadi."""
    from app.services.supplier_debts import SUMMARY_HEADERS

    def work() -> int:
        _led, summ = debts._store_rows_sync(FOOD_STORE)
        return debts._delete_rows_sync(debts.summary_tab, SUMMARY_HEADERS, summ[1:]) if len(summ) > 1 else 0
    try:
        await debts._sheets.run(work)
    except Exception:
        logger.warning("«Баланс магазинов» da takroriy «%s» qatorini o'chirib bo'lmadi", FOOD_STORE, exc_info=True)


# ---------------- 2) «Магазин» -> qarz fon sinxroni ----------------
class FoodSheetSync:
    def __init__(self, shop, ledger, other=None, debts=None, tz=None, interval: float = INTERVAL,
                 batch: int = BATCH) -> None:
        self._shop, self._ledger, self._other, self._debts = shop, ledger, other, debts
        self._tz, self._interval, self._batch = tz, interval, batch

    def today(self) -> date:
        return datetime.now(self._tz).date() if self._tz else date.today()

    async def tick(self) -> List[date]:
        today = self.today()
        start = date(today.year, 1, 1)
        st = await self._shop.period_stats(start, today)
        return await self._ledger.sync_sheet(dict(st.per_day), start, today, st.months_missing, self._batch)

    async def run(self) -> None:
        try:
            await migrate_labels(self._other, self._debts)
        except Exception:
            logger.exception("🥗 Oziq-ovqat nomlarini birlashtirib bo'lmadi")
        while True:
            try:
                done = await self.tick()
                await asyncio.sleep(2.0 if len(done) >= self._batch else self._interval)   # navbat bo'lsa — tezroq
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.warning("🥗 Магазин -> Долги sinxroni bajarilmadi", exc_info=True)
                await asyncio.sleep(self._interval * 2)
