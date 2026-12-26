"""🔄 Google Sheets ↔ SQLite ↔ bot ↔ Jonli Dashboard: qo'lda qilingan tahrirlarni sezish (har 5 s + har bir
o'qishdan oldin: katalog, AI so'rovi, Dashboard — oxirgi tekshiruv 5 s dan eski bo'lsa).

Bitta `values:batchGet` so'rovi (daqiqasiga 4 ta o'qish) bilan Остатки / Справочник / Приход / Расход /
Прочие расходы / Долги магазинам varaqlarining barmoq izi (hash) olinadi. O'zgargan bo'lsa — barcha keshlar
(`cache_bus`: ombor, Dashboard, AI konteksti) tozalanadi, ya'ni keyingi o'qish yangi raqamlarni ko'radi.

✏️ Справочник «Наименование товара (RU)» yoki Остатки «Наименование товара» katagida mahsulot nomi QO'LDA
o'zgartirilsa (qatorlar soni o'zgarmagan, 1–3 ta katak), yangi nom Приход / Расход / Остатки / Справочник /
Долги магазинам ga tarqatiladi — SUMIFS formulalari buzilmaydi. Mahsulot o'ziga xosligi — Справочник QATORI:
eski va yangi holat qator-baqator solishtiriladi (eski matn kaliti emas).

🌐 «Наименование (UZ Lotin)» / «(UZ Кирилл)» ustunlari o'zgarsa — nomlar xaritasi darhol qayta o'qiladi
(bot, AI va Dashboard yangi o'zbekcha nomni ko'radi)."""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
from typing import Any, Dict, List, Optional, Tuple

from app.services import cache_bus

logger = logging.getLogger(__name__)

INTERVAL = 3.0
FORMAT_EVERY = 600.0          # yangi varaq (yil) paydo bo'lishini ushlash uchun
FRESH_TTL = 3.0              # o'qishdan oldingi tekshiruv: oxirgisi shundan eski bo'lsa
UZ_HEADERS = ("Наименование (UZ Lotin)",)
CYRL_HEADERS = ("Наименование (UZ Кирилл)",)

_current: Optional["SheetSync"] = None


def install(sync: Optional["SheetSync"]) -> None:
    global _current
    _current = sync


def invalidate() -> None:
    """cache_bus: har qanday yozishdan keyin keyingi o'qish (Dashboard / AI) Sheets ni darhol qayta tekshiradi."""
    if _current is not None:
        _current._last = 0.0


async def ensure_fresh() -> None:
    """Har bir o'qish / AI so'rovi / Dashboard so'rovidan oldin (5 s TTL). Xato — jim (o'qish to'xtamaydi)."""
    if _current is not None:
        await _current.ensure_fresh()
MAX_RENAMES = 3              # bir vaqtda ko'p katak o'zgarsa — bu qayta tartiblash, nom almashtirish emas


def _key(s: Any) -> str:
    return " ".join(str(s or "").split()).casefold()


def _fp(values: List[List[Any]]) -> str:
    return hashlib.sha1(json.dumps(values, ensure_ascii=False).encode("utf-8")).hexdigest()


def _column(values: List[List[Any]], needles: Tuple[str, ...]) -> Optional[List[str]]:
    """Sarlavha (dastlabki 5 qator) bo'yicha ustun qiymatlari (sarlavhadan keyingi qatorlar)."""
    for h, row in enumerate(values[:5]):
        low = [_key(c) for c in row]
        col = next((i for nd in needles for i, c in enumerate(low) if c == nd.casefold()), None)
        if col is None:
            col = next((i for nd in needles for i, c in enumerate(low) if nd.casefold() in c), None)
        if col is not None:
            return [str(r[col]).strip() if col < len(r) else "" for r in values[h + 1:]]
    return None


def detect_renames(old: Optional[List[str]], new: Optional[List[str]], known: List[str]) -> List[Tuple[str, str]]:
    """Qator-baqator solishtirish: (eski, yangi) juftlari. Faqat qatorlar soni bir xil, 1..3 katak o'zgargan,
    eski nom hali boshqa varaqlarda bor (`known`) va yangi nom ularda yo'q bo'lsa."""
    if not old or not new or len(old) != len(new):
        return []
    pairs = [(a, b) for a, b in zip(old, new) if a and b and _key(a) != _key(b)]
    if not pairs or len(pairs) > MAX_RENAMES:
        return []
    k = {_key(x) for x in known}
    return [(a, b) for a, b in pairs if _key(a) in k and _key(b) not in k]


class SheetSync:
    def __init__(self, warehouse, interval: float = INTERVAL) -> None:
        self._wh = warehouse
        self._interval = interval
        self._fps: Dict[str, str] = {}
        self._dir_names: Optional[List[str]] = None
        self._inv_names: Optional[List[str]] = None
        self._loc_fp: Optional[str] = None
        self._last = 0.0
        self._lock = asyncio.Lock()
        self.renamed: List[Tuple[str, str]] = []
        self._rows: Dict[str, int] = {}
        self._fmt_at = time.monotonic()
        self._fmt_busy = False
        self._seen_version = -1
        self.auto_format = True                  # 💵 yangi qator / yangi varaq -> pul formati qayta qo'llanadi

    async def ensure_fresh(self, ttl: float = FRESH_TTL) -> None:
        if time.monotonic() - self._last < ttl or self._lock.locked():
            return                       # yaqinda tekshirilgan yoki hozir tekshirilmoqda (ichki chaqiruv ham)
        async with self._lock:
            if time.monotonic() - self._last < ttl:
                return
            try:
                await self._check()
            except Exception:
                logger.warning("Sheets sinxron tekshiruvi (o'qishdan oldin) bajarilmadi", exc_info=True)

    def _tabs(self) -> Dict[str, str]:
        wh = self._wh
        tabs = {"inv": wh.inventory_tab, "dir": wh.directory_tab, "in": wh.inflow_tab, "out": wh.outflow_tab}
        other = getattr(wh, "other", None)
        if other is not None and getattr(other, "tab", None):
            tabs["other"] = other.tab
        debts = getattr(wh, "debts", None)
        if debts is not None and getattr(debts, "ledger_tab", None):
            tabs["debts"] = debts.ledger_tab
        return tabs

    def _read_sync(self, tabs: Dict[str, str]) -> Dict[str, List[List[Any]]]:
        ss = self._wh._sheets.spreadsheet
        keys = list(tabs)
        res = ss.values_batch_get([f"'{tabs[k]}'" for k in keys])
        out = {}
        for k, vr in zip(keys, res.get("valueRanges", [])):
            out[k] = vr.get("values", [])
        return out

    async def check(self) -> bool:
        """Bitta tekshiruv. True — nimadir o'zgardi (keshlar tozalandi)."""
        async with self._lock:
            return await self._check()

    async def _check(self) -> bool:
        self._last = time.monotonic()
        mirror = getattr(self._wh._sheets, "mirror", None) if getattr(self._wh._sheets, "is_local", False) else None
        if mirror is not None:                       # ⚡ SQLite rejimi: nusxa o'zgarmagan bo'lsa — tekshirishga hojat yo'q
            self.auto_format = False                 # formatlarni har yozuvdan keyin fon ishchisi qo'yadi
            if mirror.version == self._seen_version and self._fps:
                return False
            self._seen_version = mirror.version
        tabs = self._tabs()
        data = await self._wh._sheets.run(self._read_sync, tabs)
        fps = {k: _fp(v) for k, v in data.items()}
        first = not self._fps
        changed = [k for k in fps if self._fps.get(k) != fps[k]]
        self._fps = fps
        rows = {k: len(v) for k, v in data.items()}
        grew = bool(self._rows) and any(rows.get(k, 0) > self._rows.get(k, 0) for k in rows)
        self._rows = rows
        if self.auto_format and not first and (grew or time.monotonic() - self._fmt_at > FORMAT_EVERY):
            self._schedule_format()
        dir_names = _column(data.get("dir", []), ("Наименование товара (RU)", "Наименование товара"))
        inv_names = _column(data.get("inv", []), ("Наименование товара", "наименование"))
        reg_renames: List[Tuple[str, str]] = []
        registry = getattr(self._wh, "registry", None)       # 🗄 barqaror ID: Справочник qatori -> mahsulot
        if registry is not None and (first or "dir" in changed):
            try:
                from app.services.warehouse import dir_rows
                reg_renames = await registry.sync_directory(dir_rows(data.get("dir", [])))
            except Exception:
                logger.warning("Mahsulot reyestrini Справочник bilan sinxronlab bo'lmadi", exc_info=True)
        if not first:
            renames = detect_renames(self._dir_names, dir_names, inv_names or []) + \
                detect_renames(self._inv_names, inv_names, dir_names or [])
            known = {_key(x) for x in inv_names or []}
            seen = {_key(o) for o, _n in renames}
            renames += [(o, n) for o, n in reg_renames               # ID bo'yicha (ko'p katak birdan ham)
                        if _key(o) not in seen and _key(o) in known and _key(n) not in known]
            for old, new in renames:
                try:
                    await self._wh.rename_product(old, new, manual=True)
                    if registry is not None:            # varaqda allaqachon yangi nom — SQLite / reyestr ham
                        await registry.rename(old, new)
                    log = getattr(self._wh, "product_log", None)
                    if log is not None:
                        await log.rename(old, new)
                    self.renamed.append((old, new))
                    logger.info("✏️ Qo'lda o'zgartirilgan nom tarqatildi: %s -> %s", old, new)
                    changed.append("rename")
                except Exception:
                    logger.exception("Qo'lda o'zgartirilgan nomni tarqatib bo'lmadi: %s -> %s", old, new)
            if renames:                          # tarqatishdan KEYINGI holat darhol yangi asos bo'ladi — oraliqdagi
                data = await self._wh._sheets.run(self._read_sync, tabs)    # boshqa qo'lda tahrir yo'qolmaydi
                self._fps = {k: _fp(v) for k, v in data.items()}
                dir_names = _column(data.get("dir", []), ("Наименование товара (RU)", "Наименование товара"))
                inv_names = _column(data.get("inv", []), ("Наименование товара", "наименование"))
                if registry is not None:
                    try:
                        from app.services.warehouse import dir_rows
                        await registry.sync_directory(dir_rows(data.get("dir", [])))
                    except Exception:
                        logger.warning("Mahsulot reyestrini yangilab bo'lmadi", exc_info=True)
        self._dir_names, self._inv_names = dir_names, inv_names
        loc = _fp([_column(data.get("dir", []), UZ_HEADERS) or [], _column(data.get("dir", []), CYRL_HEADERS) or []])
        loc_changed = self._loc_fp is not None and loc != self._loc_fp
        self._loc_fp = loc
        if changed and not first:
            self._wh.reset_caches()
            cache_bus.invalidate_all()
            if loc_changed or "dir" in changed:
                try:                             # 🌐 uz / кирилл nomlar xaritasi darhol yangilanadi
                    from app.services.warehouse import PRODUCT
                    await self._wh.directory(PRODUCT)
                except Exception:
                    logger.warning("Справочник nomlarini qayta o'qib bo'lmadi", exc_info=True)
            return True
        return False

    def _schedule_format(self) -> None:
        """💵 Yangi qatorlar / yangi yil varaqlari: pul formati (`#,##0" uzs"`) fonda qayta qo'llanadi (idempotent)."""
        if self._fmt_busy:
            return
        self._fmt_busy = True
        self._fmt_at = time.monotonic()

        async def job() -> None:
            try:
                from app.services import sheet_format
                await sheet_format.retrofit(self._wh, convert=False)
            finally:
                self._fmt_busy = False
        try:
            asyncio.get_running_loop().create_task(job())
        except RuntimeError:
            self._fmt_busy = False

    async def run(self) -> None:
        install(self)
        try:
            while True:
                wait = self._interval - (time.monotonic() - self._last)
                if wait > 0.05:                  # o'qishdan oldingi tekshiruv yaqinda bo'lgan — takrorlamaymiz
                    await asyncio.sleep(wait)
                    continue
                try:
                    await self.check()
                except asyncio.CancelledError:
                    raise
                except Exception:
                    logger.warning("Sheets sinxronlash tekshiruvi bajarilmadi", exc_info=True)
                await asyncio.sleep(self._interval)
        finally:
            install(None)
