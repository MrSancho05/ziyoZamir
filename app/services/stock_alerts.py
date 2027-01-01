"""📦 Sklad nazoratchisiga darhol PDF xabarlar (+ Admin nusxasi):

0. 🚨 Chiqimdan keyin DARHOL (`immediate`): qoldiqni kamaytirgan har qanday amaldan so'ng ta'sirlangan
   mahsulotlardan bittasi ham `qoldiq ≤ Мин. остаток` yoki `≤ 0` bo'lsa — barcha tanqislar PDF i FAQAT faol
   sklad nazoratchilariga, Admin(lar)ga qisqa tasdiq (yetib bormasa — sabab + zaxira PDF).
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
import time
from datetime import datetime
from app.services.textfix import esc as escape
from typing import Dict, List, Optional, Sequence

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.types import BufferedInputFile, InlineKeyboardButton, InlineKeyboardMarkup

from app.core.permissions import Role
from app.keyboards.callbacks import SmCb
from app.locales.texts import get_texts
from app.models import DeficitItem
from app.services.i18n_names import localize_product_name, localize_unit
from app.services.notify import boss_muted
from app.services.workdays import quiet_today

logger = logging.getLogger(__name__)


def _items(products) -> List[DeficitItem]:
    return [DeficitItem(name=p.name, stock=max(float(p.stock or 0), 0.0), norm=max(float(p.min_stock or 0), 0.0),
                        is_deficit=bool(p.is_low)) for p in products]


def _pdf(products, catalog, t: Dict[str, str], lang: str, title: str, tz) -> bytes:
    from app.services.reports.deficit_report import build_pdf, build_rows
    return build_pdf(build_rows(_items(products), catalog, lang), t, title, tz)


def _key(name: str) -> str:
    return " ".join(str(name).split()).casefold()


def is_critical(p) -> bool:
    """Tugagan (qoldiq ≤ 0) yoki tanqis (qoldiq ≤ Мин. остаток)."""
    return float(p.stock or 0) <= 0 or bool(p.is_low)


def critical_sorted(catalog: Sequence, affected: set) -> List:
    """Hozirgina tushganlar -> tugaganlar -> qoldiq/norma nisbati eng pastlari."""
    def order(p):
        stock, norm = float(p.stock or 0), float(p.min_stock or 0)
        return (_key(p.name) not in affected, stock > 0, stock / norm if norm > 0 else 0.0, stock, p.name.casefold())
    return sorted([p for p in catalog if is_critical(p)], key=order)


def critical_pdf(products: Sequence, affected: set, t: Dict[str, str], lang: str, tz, hidden: int = 0) -> bytes:
    """📄 «Tanqis mahsulotlar»: № | nomi | qoldiq | min. norma | yetishmaydi | holati; hozirgina tushganlar ajratilgan."""
    from app.services.reports.executive import Pill, build_exec_pdf
    rows, colors_, red = [], {}, []
    out_n = 0
    for i, p in enumerate(products):
        stock, norm = max(float(p.stock or 0), 0.0), max(float(p.min_stock or 0), 0.0)
        unit = localize_unit(p.unit, lang)
        kind = "out" if stock <= 0 else "low"
        out_n += kind == "out"
        name = localize_product_name(p.name, lang)
        if _key(p.name) in affected:
            colors_[i] = "#FFE08A"
            red.append((i, 1))
            name = f"» {name} ({t['cr_just']})"
        rows.append([str(i + 1), name, f"{format_qty(stock)} {unit}", f"{format_qty(norm)} {unit}",
                     f"{format_qty(max(0.0, norm - stock))} {unit}",
                     Pill(kind, t["cr_out" if kind == "out" else "cr_low"])])
    return build_exec_pdf(
        t["cr_title"], t["cr_summary"].format(n=len(rows), out=out_n),
        sections=[{"headers": ["№", t["cr_col_name"], t["cr_col_stock"], t["cr_col_min"], t["cr_col_short"],
                               t["cr_col_status"]], "rows": rows, "widths": [24, 207, 76, 76, 76, 80],
                   "right_cols": (2, 3, 4), "row_colors": colors_, "red_cells": red}],
        tz=tz, page_fmt=t.get("pdf_page", "Sahifa {n} / {total}"),
        footer_note=t["cr_legend"] + (" " + t["sm_hidden_note"].format(n=hidden) if hidden else ""))


def manage_kb(t: Dict[str, str]) -> InlineKeyboardMarkup:
    """⚙️ Tanqislarni boshqarish — tanqis PDF / tasdiq xabari ostidagi tugma (ruxsat handlerda tekshiriladi)."""
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
        text=t["sm_btn_manage"], callback_data=SmCb(a="list").pack())]])


async def suppressed_keys(warehouse) -> set:
    """🔇 Hozir yashirilgan (mute yoki muddati o'tmagan snooze) mahsulot kalitlari. Xato bo'lsa — hech narsa
    yashirilmaydi: ogohlantirish yo'qolgandan ko'ra ortiqchasi yaxshi."""
    store = getattr(warehouse, "suppressions", None)
    if store is None:
        return set()
    try:
        return {s.product_key for s in await store.list_active_suppressions()}
    except Exception:
        logger.exception("Yashirilgan mahsulotlarni o'qib bo'lmadi")
        return set()


DEBOUNCE = 180.0                       # ketma-ket chiqimlar: 3 daqiqa ichidagilar bitta PDF bo'lib boradi


class StockAlerts:
    def __init__(self, bot: Bot, repo, tz, warehouse=None, debounce: float = DEBOUNCE, admin_ids=()) -> None:
        self._bot, self._repo, self._tz = bot, repo, tz
        self._admin_ids = tuple(sorted(admin_ids or ()))
        self._alerted: Dict[str, float] = {}           # darhol PDF ketganlar — 3 daqiqalik PDF takrorlamasin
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
        recent = time.monotonic() - max(self._debounce * 2, 600.0)
        still = [p for p, _m in items if _key(p.name) in low and self._alerted.get(_key(p.name), -1e18) < recent]
        if not still or await quiet_today():       # 📅 dam kuni: tanqislar keyingi ish kuni hisobotida ko'rinadi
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

    async def _send(self, build, manage: bool = False) -> int:
        sent = 0
        for u in await self._recipients():
            t = get_texts(u.lang)
            try:
                data, filename, caption = await asyncio.to_thread(build, t, u.lang)
                extra = {"reply_markup": manage_kb(t)} if manage else {}
                await self._bot.send_document(u.id, BufferedInputFile(data, filename=filename), caption=caption,
                                              **extra)
                sent += 1
            except Exception:
                logger.warning("PDF xabarni %s ga yuborib bo'lmadi", u.id, exc_info=True)
        return sent

    async def _active(self, role: Role) -> Dict[int, object]:
        try:
            return {u.id: u for u in await self._repo.list_by_role(role) if getattr(u, "is_active", True)}
        except Exception:
            logger.exception("Qabul qiluvchilarni o'qib bo'lmadi: %s", role)
            return {}

    async def immediate(self, names: Sequence[str], actor=None, consumed: bool = True) -> int:
        """🚨 Chiqimdan keyin darhol. `names` — qoldig'i kamaygan mahsulotlar. Qaytaradi: PDF olgan skladchilar.
        `consumed` — haqiqiy sarf (📤 Расход / manfiy tuzatish): yashirilgan mahsulot qayta «uyg'onadi». Yozuvni
        tuzatish (kirimni o'chirish va h.k.) yashirishni bekor qilmaydi.
        Hech qachon xato otmaydi: chiqim yozilgan, xabar muammosi uni buzmaydi."""
        try:
            return await self._immediate(names, actor, consumed)
        except Exception:
            logger.exception("🚨 Tanqis mahsulot PDF xabarini yuborib bo'lmadi")
            return 0

    async def _immediate(self, names: Sequence[str], actor, consumed: bool) -> int:
        from app.services.notify import test_muted
        if self._wh is None or self._bot is None or self._repo is None:
            return 0
        wanted = {_key(n) for n in names}
        store = getattr(self._wh, "suppressions", None)
        if consumed and store is not None:                  # 🔊 sarflanyapti — yana kerak
            for key in wanted:
                try:
                    await store.clear_suppression(key)
                except Exception:
                    logger.exception("Yashirishni bekor qilib bo'lmadi: %s", key)
        catalog = await self._wh.catalog(force=True)
        hidden = await suppressed_keys(self._wh)
        hidden_n = sum(1 for p in catalog if is_critical(p) and _key(p.name) in hidden)
        catalog = [p for p in catalog if _key(p.name) not in hidden]
        affected = [p for p in catalog if _key(p.name) in wanted and is_critical(p)]
        if not affected or test_muted() or await quiet_today():     # 📅 dam kuni: PDF yuborilmaydi
            return 0
        now = time.monotonic()
        for p in affected:
            self._alerted[_key(p.name)] = now
        keys = {_key(p.name) for p in affected}
        critical = critical_sorted(catalog, keys)
        out_n = sum(1 for p in critical if float(p.stock or 0) <= 0)
        first = next(p for p in critical if _key(p.name) in keys)
        files: Dict[str, bytes] = {}

        async def send_pdf(uid: int, lang: str, caption: str) -> None:
            t = get_texts(lang)
            if lang not in files:
                files[lang] = await asyncio.to_thread(critical_pdf, critical, keys, t, lang, self._tz, hidden_n)
            await self._bot.send_document(uid, BufferedInputFile(files[lang], filename=t["sa_deficit_file"]),
                                          caption=caption[:1024], reply_markup=manage_kb(t))

        def caption_for(t, lang) -> str:
            unit = escape(localize_unit(first.unit, lang), quote=False)
            return t["cr_caption"].format(name=escape(localize_product_name(first.name, lang), quote=False),
                                          stock=format_qty(max(float(first.stock or 0), 0)), unit=unit,
                                          min=format_qty(first.min_stock or 0))

        keepers = await self._active(Role.STOREKEEPER)
        sent: set = set()
        failed: List[str] = []
        for uid, u in keepers.items():
            try:
                await send_pdf(uid, u.lang, caption_for(get_texts(u.lang), u.lang))
                sent.add(uid)
            except TelegramAPIError as exc:
                failed.append(f"{getattr(u, 'full_name', uid)}: {exc}")
                logger.warning("Tanqis PDF skladchi %s ga yetmadi: %s", uid, exc)
            except Exception as exc:
                failed.append(f"{getattr(u, 'full_name', uid)}: {type(exc).__name__}")
                logger.exception("Tanqis PDF skladchi %s ga yuborilmadi", uid)

        admins = await self._active(Role.ADMIN)
        admin_ids = self._admin_ids or tuple(admins)
        for uid in admin_ids:
            user = admins.get(uid) or keepers.get(uid)
            lang = getattr(user, "lang", "uz")
            t = get_texts(lang)
            summary = t["cr_admin_summary"].format(
                name=", ".join(escape(localize_product_name(p.name, lang), quote=False) for p in affected)[:600],
                n=len(critical), out=out_n)
            if hidden_n:
                summary += "\n" + t["sm_hidden_note"].format(n=hidden_n)
            try:
                if sent and not failed:
                    if uid not in sent:
                        await self._bot.send_message(uid, f"{t['cr_admin_ok']}\n{summary}",
                                                     reply_markup=manage_kb(t))
                    continue
                reason = t["cr_no_keeper"] if not keepers else t["cr_failed"].format(
                    reason=escape("; ".join(failed), quote=False)[:600])
                if uid in sent:
                    await self._bot.send_message(uid, f"{reason}\n{summary}")
                else:
                    try:
                        await send_pdf(uid, lang, f"{reason}\n{summary}")
                    except Exception:
                        logger.warning("Zaxira PDF %s ga yetmadi", uid, exc_info=True)
                        await self._bot.send_message(uid, f"{reason}\n{summary}")
            except Exception:
                logger.warning("Admin %s ga xabar yetmadi", uid, exc_info=True)

        # amalni bajargan odam (usta / boss) PDF ham, tasdiq ham olmasa — qisqa matnli ogohlantirish
        if actor is not None and actor.id not in sent and actor.id not in admin_ids and actor.id not in keepers:
            t = get_texts(actor.lang)
            lines = [t["wh_low_title"], ""] + [t["wh_low_line"].format(
                name=escape(localize_product_name(p.name, actor.lang), quote=False),
                stock=format_qty(max(float(p.stock or 0), 0)),
                unit=escape(localize_unit(p.unit, actor.lang), quote=False), min=format_qty(p.min_stock or 0))
                for p in affected]
            try:
                await self._bot.send_message(actor.id, "\n".join(lines))
            except Exception:
                logger.warning("Kam qoldiq xabarini %s ga yuborib bo'lmadi", actor.id)
        return len(sent)

    async def on_deficit(self, new: Sequence, catalog: Sequence) -> int:
        """⚠️ `new` — tanqisga YANGI kirgan mahsulotlar; PDF — hozirgi barcha tanqislar."""
        hidden = await suppressed_keys(self._wh)
        new = [p for p in new if _key(p.name) not in hidden]
        if not new:
            return 0
        deficit = [p for p in catalog if p.is_low and _key(p.name) not in hidden]
        hidden_n = sum(1 for p in catalog if p.is_low and _key(p.name) in hidden)
        tz = self._tz

        def build(t, lang):
            names = ", ".join(localize_product_name(p.name, lang) for p in new)
            caption = t["sa_deficit_caption"].format(names=escape(names, quote=False), n=len(deficit))[:900]
            if hidden_n:
                caption += "\n" + t["sm_hidden_note"].format(n=hidden_n)
            return _pdf(deficit, catalog, t, lang, t["rep_title_def"], tz), t["sa_deficit_file"], caption
        n = await self._send(build, manage=True)
        logger.info("⚠️ Yangi tanqis (%s) PDF: %d ta qabul qiluvchi", ", ".join(p.name for p in new), n)
        return n

    async def on_new_product(self, product, catalog: Sequence, by: str = "") -> int:
        """🆕 Yangi mahsulot katalogga qo'shildi."""
        tz = self._tz
        stamp = datetime.now(tz).strftime("%d.%m.%Y %H:%M") if tz else ""

        def build(t, lang):
            from app.services.categories import label as cat_label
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

    def known(self, keys: Sequence[str]) -> None:
        """↩️ Bekor qilindi: bu mahsulotlar oldin ham tanqis edi — «yangi tanqis» xabari ketmaydi."""
        if self._low is not None:
            self._low |= set(keys)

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
