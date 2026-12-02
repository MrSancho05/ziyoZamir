"""🔄 Google Sheets ↔ bot ↔ Jonli Dashboard: qo'lda qilingan tahrirlarni sezish (har 15 s).

Bitta `values:batchGet` so'rovi (daqiqasiga 4 ta o'qish) bilan Остатки / Справочник / Приход / Расход /
Прочие расходы / Долги магазинам varaqlarining barmoq izi (hash) olinadi. O'zgargan bo'lsa — barcha keshlar
(`cache_bus`: ombor, Dashboard, AI konteksti) tozalanadi, ya'ni keyingi o'qish yangi raqamlarni ko'radi.

✏️ Справочник «Наименование товара (RU)» yoki Остатки «Наименование товара» katagida mahsulot nomi QO'LDA
o'zgartirilsa (qatorlar soni o'zgarmagan, 1–3 ta katak), yangi nom Приход / Расход / Остатки / Справочник /
Долги магазинам ga tarqatiladi — SUMIFS formulalari buzilmaydi."""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from typing import Any, Dict, List, Optional, Tuple

from app.services import cache_bus

logger = logging.getLogger(__name__)

INTERVAL = 15.0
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
        self.renamed: List[Tuple[str, str]] = []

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
        tabs = self._tabs()
        data = await self._wh._sheets.run(self._read_sync, tabs)
        fps = {k: _fp(v) for k, v in data.items()}
        first = not self._fps
        changed = [k for k in fps if self._fps.get(k) != fps[k]]
        self._fps = fps
        dir_names = _column(data.get("dir", []), ("Наименование товара (RU)", "Наименование товара"))
        inv_names = _column(data.get("inv", []), ("Наименование товара", "наименование"))
        if not first:
            renames = detect_renames(self._dir_names, dir_names, inv_names or []) + \
                detect_renames(self._inv_names, inv_names, dir_names or [])
            for old, new in renames:
                try:
                    await self._wh.rename_product(old, new, manual=True)
                    log = getattr(self._wh, "product_log", None)
                    if log is not None:
                        await log.rename(old, new)
                    self.renamed.append((old, new))
                    logger.info("✏️ Qo'lda o'zgartirilgan nom tarqatildi: %s -> %s", old, new)
                    changed.append("rename")
                except Exception:
                    logger.exception("Qo'lda o'zgartirilgan nomni tarqatib bo'lmadi: %s -> %s", old, new)
            if renames:                          # tarqatishdan keyingi holat — keyingi tekshiruvda qayta olinadi
                self._fps = {}
                dir_names = inv_names = None
        self._dir_names, self._inv_names = dir_names, inv_names
        if changed and not first:
            self._wh.reset_caches()
            cache_bus.invalidate_all()
            return True
        return False

    async def run(self) -> None:
        while True:
            try:
                await self.check()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.warning("Sheets sinxronlash tekshiruvi bajarilmadi", exc_info=True)
            await asyncio.sleep(self._interval)
