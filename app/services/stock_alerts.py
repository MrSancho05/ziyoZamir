"""📦 Sklad nazoratchisiga darhol PDF xabarlar (+ Admin nusxasi):

1. ⚠️ Yangi tanqis mahsulot — biror mahsulot `Мин. норматив` dan pastga tushib, tanqislar ro'yxatiga YANGI kirsa
   (📤 Расход, ⚖️ manfiy tuzatish, Мин. норматив o'zgarishi yoki jadvalda qo'lda tahrir — katalog qayta
   o'qilganda aniqlanadi). Butun tanqis ro'yxati `tanqis_mahsulotlar.pdf` bo'lib yuboriladi, izohda — yangilari.
2. 🆕 Yangi mahsulot — katalogga yangi mahsulot qo'shilsa `yangi_mahsulotlar.pdf`.

PDF — menyudagi «📄 PDF» tugmasi bilan bir xil generator (DejaVu, `deficit_report.build_pdf`), nomlar har bir
qabul qiluvchining o'z yozuvida (uz / кирилл / рус).

🔕 «Bossga yuborilmasin» (`notify.boss_muted()`) bo'lsa — Admin nusxasi yuborilmaydi, sklad nazoratchisi baribir oladi."""
from __future__ import annotations

from app.utils.formatting import format_qty
import asyncio
import logging
from datetime import datetime
from app.services.textfix import esc as escape
from typing import Dict, List, Optional, Sequence

from aiogram import Bot
from aiogram.types import BufferedInputFile

from app.core.permissions import Role
from app.locales.texts import get_texts
from app.models import DeficitItem
from app.services.i18n_names import localize_product_name
from app.services.notify import boss_muted

logger = logging.getLogger(__name__)


def _items(products) -> List[DeficitItem]:
    return [DeficitItem(name=p.name, stock=max(float(p.stock or 0), 0.0), norm=max(float(p.min_stock or 0), 0.0),
                        is_deficit=bool(p.is_low)) for p in products]


def _pdf(products, catalog, t: Dict[str, str], lang: str, title: str, tz) -> bytes:
    from app.services.reports.deficit_report import build_pdf, build_rows
    return build_pdf(build_rows(_items(products), catalog, lang), t, title, tz)


DEBOUNCE = 180.0                       # ketma-ket chiqimlar: 3 daqiqa ichidagilar bitta PDF bo'lib boradi


class StockAlerts:
    def __init__(self, bot: Bot, repo, tz, warehouse=None, debounce: float = DEBOUNCE) -> None:
        self._bot, self._repo, self._tz = bot, repo, tz
        self._wh = warehouse
        self._debounce = debounce
        self._queued: Dict[str, tuple] = {}
        self._timer: Optional[asyncio.Task] = None
        self._last_catalog: Sequence = []

    async def queue_deficit(self, new: Sequence, catalog: Sequence) -> None:
        """Avtomatik (katalog o'qilganda) — 3 daqiqa yig'iladi, keyin bitta yangilangan PDF. To'g'ridan-to'g'ri
        so'rovlar (AI / menyu) bu yerdan o'tmaydi — darhol yuboriladi."""
        muted = boss_muted()
        for p in new:
            key = " ".join(p.name.split()).casefold()
            old = self._queued.get(key)
            self._queued[key] = (p, muted and (old[1] if old else True))
        self._last_catalog = catalog
        if self._timer is None or self._timer.done():
            self._timer = asyncio.get_running_loop().create_task(self._flush_later())

    async def _flush_later(self) -> None:
        await asyncio.sleep(self._debounce)
        items, self._queued = list(self._queued.values()), {}
        self._timer = None
        catalog = self._last_catalog
        if self._wh is not None:
            try:
                catalog = await self._wh.catalog()
            except Exception:
                logger.warning("Katalogni yangilab bo'lmadi — oxirgi nusxa bilan", exc_info=True)
        low = {" ".join(p.name.split()).casefold() for p in catalog if p.is_low}
        still = [p for p, _m in items if " ".join(p.name.split()).casefold() in low]
        if not still:
            return
        from app.services.notify import mute_boss
        with mute_boss(all(m for _p, m in items)):
            await self.on_deficit(still, catalog)

    async def _recipients(self) -> List:
        """Sklad nazoratchilari + (🔕 bo'lmasa) Admin nusxasi; bir odam ikki marta olmaydi."""
        out: Dict[int, object] = {}
        from app.services.notify import test_muted
        if test_muted():                         # 🔕 Test rejimi: passiv qabul qiluvchilarga real vaqt xabari yo'q
            return []
        roles = [Role.STOREKEEPER] + ([] if boss_muted() else [Role.ADMIN])
        for role in roles:
            try:
                for u in await self._repo.list_by_role(role):
                    if getattr(u, "is_active", True):
                        out.setdefault(u.id, u)
            except Exception:
                logger.exception("Qabul qiluvchilarni o'qib bo'lmadi: %s", role)
        return list(out.values())

    async def _send(self, build) -> int:
        sent = 0
        for u in await self._recipients():
            t = get_texts(u.lang)
            try:
                data, filename, caption = await asyncio.to_thread(build, t, u.lang)
                await self._bot.send_document(u.id, BufferedInputFile(data, filename=filename), caption=caption)
                sent += 1
            except Exception:
                logger.warning("PDF xabarni %s ga yuborib bo'lmadi", u.id, exc_info=True)
        return sent

    async def on_deficit(self, new: Sequence, catalog: Sequence) -> int:
        """⚠️ `new` — tanqisga YANGI kirgan mahsulotlar; PDF — hozirgi barcha tanqislar."""
        if not new:
            return 0
        deficit = [p for p in catalog if p.is_low]
        tz = self._tz

        def build(t, lang):
            names = ", ".join(localize_product_name(p.name, lang) for p in new)
            caption = t["sa_deficit_caption"].format(names=escape(names, quote=False), n=len(deficit))[:1000]
            return _pdf(deficit, catalog, t, lang, t["rep_title_def"], tz), t["sa_deficit_file"], caption
        n = await self._send(build)
        logger.info("⚠️ Yangi tanqis (%s) PDF: %d ta qabul qiluvchi", ", ".join(p.name for p in new), n)
        return n

    async def on_new_product(self, product, catalog: Sequence, by: str = "") -> int:
        """🆕 Yangi mahsulot katalogga qo'shildi."""
        tz = self._tz
        stamp = datetime.now(tz).strftime("%d.%m.%Y %H:%M") if tz else ""

        def build(t, lang):
            from app.services.categories import label as cat_label
            from app.services.i18n_names import localize_unit
            caption = t["sa_new_caption"].format(
                name=escape(localize_product_name(product.name, lang), quote=False),
                cat=escape(cat_label(product.category, lang) if product.category else "—", quote=False),
                unit=escape(localize_unit(product.unit, lang), quote=False),
                min=format_qty(product.min_stock or 0), who=escape(by or "—", quote=False), time=stamp)[:1000]
            return _pdf([product], catalog, t, lang, t["sa_new_title"], tz), t["sa_new_file"], caption
        return await self._send(build)


class DeficitTracker:
    """Katalog har safar o'qilganda tanqislar to'plamini avvalgisi bilan solishtiradi. Birinchi o'qish — faqat
    eslab qolinadi (ishga tushganda xabar yo'q). Avval katalogda bo'lmagan (yangi / qayta nomlangan) mahsulotlar
    hisobga olinmaydi — ular uchun 🆕 alohida xabar bor."""

    def __init__(self) -> None:
        self._low: Optional[set] = None
        self._names: set = set()
        self.listener = None                       # async (new_products, catalog) -> Any

    @staticmethod
    def _key(name: str) -> str:
        return " ".join(str(name).split()).casefold()

    def observe(self, catalog: Sequence) -> List:
        low = {self._key(p.name) for p in catalog if p.is_low}
        names = {self._key(p.name) for p in catalog}
        new: List = []
        if self._low is not None:
            new = [p for p in catalog if p.is_low and self._key(p.name) not in self._low
                   and self._key(p.name) in self._names]
        self._low, self._names = low, names
        if new and self.listener is not None:
            try:
                asyncio.get_running_loop().create_task(self.listener(new, list(catalog)))
            except RuntimeError:
                pass
        return new
