"""🧹 Jonli jadvaldagi ma'lumotlarni tuzatish (bot ishga tushganda; idempotent).

1. `fix_status_columns_sync` — «Баланс магазинов» / «Долги magazinam» dagi «Статус» ustuni raqam turida bo'lsa
   (Google Sheets Table), tur va tekshiruv olib tashlanadi: formula matni («Долг») qizil uchburchaksiz ko'rinadi.
   TEXT turi ataylab qo'yilmaydi — matn formatidagi katakka qayta yozilgan formula matnga aylanib qoladi.
2. `run_cleanup` — bir marta (kv bayrog'i): Ulug'bek / Sardor ustalarini olib tashlash (Приход / Расход dagi
   yozuvlar 4 ta asosiy ustaga tasodifiy taqsimlanadi), «mebel oyog'i» -> «nojka», «mebel shpingaleti» ->
   «shpingalet»."""
from __future__ import annotations

import json
import logging
import random
import re
from typing import Any, Dict, List

from app.services import cache_bus
from app.services.product_query import rename_cyrl, rename_ru, rename_uz

logger = logging.getLogger(__name__)
CLEANUP_KEY = "v47_data_cleanup"
STATUS_BASES = ("Баланс магазинов", "Долги магазинам")
_OK_TYPES = (None, "", "TEXT", "DROPDOWN", "COLUMN_TYPE_UNSPECIFIED")
REMOVED = re.compile(r"^\s*(?:ulug'?bek|улу[гғ]бек|sardor|сардор)(?:\s+(?:usta|уста))?\s*$", re.I)
KEPT = re.compile(r"^\s*(?:самат|самад|samad|samat|шавкат|shavkat|дилмурод|dilmurod|бегзод|бекзод|begzod|bekzod)"
                  r"(?!\w)", re.I)
_PERSON_HEADERS = ("получатель", "ответственный", "мастер")
_APOS = str.maketrans({"‘": "'", "’": "'", "`": "'", "ʻ": "'", "ʼ": "'"})


def is_removed_master(name: Any) -> bool:
    return bool(REMOVED.match(str(name or "").translate(_APOS)))


def fix_status_columns_sync(spreadsheet: Any) -> int:
    meta = spreadsheet.fetch_sheet_metadata(
        params={"fields": "sheets(properties(sheetId,title),tables(tableId,range,columnProperties))"})
    requests: List[Dict[str, Any]] = []
    fixed = 0
    for sh in meta.get("sheets", []):
        props = sh.get("properties", {})
        if not str(props.get("title", "")).startswith(STATUS_BASES):
            continue
        for tb in sh.get("tables", []) or []:
            cols = [dict(c) for c in tb.get("columnProperties", [])]
            bad = [c for c in cols if str(c.get("columnName", "")).strip() == "Статус"
                   and c.get("columnType") not in _OK_TYPES]
            if not bad:
                continue
            rng = tb.get("range", {})
            for c in bad:
                c.pop("columnType", None)
                c.pop("dataValidationRule", None)
                col = rng.get("startColumnIndex", 0) + c.get("columnIndex", 0)
                body = {"sheetId": props.get("sheetId", 0), "startRowIndex": rng.get("startRowIndex", 0) + 1,
                        "startColumnIndex": col, "endColumnIndex": col + 1}
                requests.append({"setDataValidation": {"range": body}})
                requests.append({"repeatCell": {"range": body, "cell": {"userEnteredFormat": {}},
                                                "fields": "userEnteredFormat.numberFormat"}})
                fixed += 1
            requests.insert(0, {"updateTable": {"table": {"tableId": tb["tableId"], "columnProperties": cols},
                                                "fields": "columnProperties"}})
    if requests:
        spreadsheet.batch_update({"requests": requests})
        logger.info("🧹 «Статус» ustunining noto'g'ri turi olib tashlandi: %d ta jadval", fixed)
    return fixed


def fix_balance_format_sync(spreadsheet: Any) -> int:
    """💵 «Баланс магазинов»: Table ustun turi (DOUBLE / DATE) katak formatini bosib ketib, summalar «10716000»,
    sanalar «12/28/2026» bo'lib ko'rinardi. Tur olib tashlanadi, so'ng B:D — `#,##0" uzs"`, E va G — dd.MM.yyyy
    (qiymat va formulalar o'zgarmaydi, F «Статус» ga tegilmaydi). Idempotent; o'zgargan jadvallar soni."""
    from app.services.sheet_dates import date_format_request
    from app.services.supplier_debts import SUMMARY_TAB, money_format_request
    meta = spreadsheet.fetch_sheet_metadata(
        params={"fields": "sheets(properties(sheetId,title,gridProperties(rowCount)),"
                          "tables(tableId,range,columnProperties))"})
    requests: List[Dict[str, Any]] = []
    fixed = 0
    for sh in meta.get("sheets", []):
        props = sh.get("properties", {})
        if not str(props.get("title", "")).startswith(SUMMARY_TAB):
            continue
        for tb in sh.get("tables", []) or []:
            cols = [dict(c) for c in tb.get("columnProperties", [])]
            start = (tb.get("range") or {}).get("startColumnIndex", 0)
            bad = [c for c in cols if start + c.get("columnIndex", 0) in (1, 2, 3, 4, 6)
                   and c.get("columnType") not in (None, "", "COLUMN_TYPE_UNSPECIFIED")]
            if not bad:
                continue
            for c in bad:
                c.pop("columnType", None)
            requests.append({"updateTable": {"table": {"tableId": tb["tableId"], "columnProperties": cols},
                                             "fields": "columnProperties"}})
            fixed += 1
        sid = props.get("sheetId", 0)
        requests.append(money_format_request(sid))
        requests += [date_format_request(sid, col) for col in (4, 6)]
    if requests:
        spreadsheet.batch_update({"requests": requests})
        logger.info("💵 «Баланс магазинов» formati yangilandi (ustun turi olib tashlangan jadvallar: %d)", fixed)
    return fixed


def _reassign_sync(spreadsheet: Any, canon: List[str], rng: random.Random) -> Dict[str, Dict[str, int]]:
    """Приход / Расход (barcha yillar, arxiv ham) odam ustunlaridagi o'chirilgan ustalar -> asosiy ustalar."""
    from gspread.utils import ValueInputOption, rowcol_to_a1
    report: Dict[str, Dict[str, int]] = {}
    for ws in spreadsheet.worksheets():
        if not ws.title.startswith(("Приход", "Расход")):
            continue
        values = ws.get_all_values()
        cols, data, counts = [], [], {}
        for ri, row in enumerate(values):
            if not cols:
                cols = [i for i, h in enumerate(row) if any(x in str(h).lower() for x in _PERSON_HEADERS)]
                continue
            for c in cols:
                if c < len(row) and is_removed_master(row[c]):
                    new = rng.choice(canon)
                    data.append({"range": rowcol_to_a1(ri + 1, c + 1), "values": [[new]]})
                    key = f"{str(row[c]).strip()} -> {new}"
                    counts[key] = counts.get(key, 0) + 1
        if data:
            ws.batch_update(data, value_input_option=ValueInputOption.raw)
            report[ws.title] = counts
    return report


async def _remove_masters(warehouse, db, rng: random.Random) -> Dict[str, Any]:
    from app.services.warehouse import MASTER
    masters = await warehouse.masters()
    canon = [m for m in masters if KEPT.match(m)]
    out: Dict[str, Any] = {"rows": {}, "removed": []}
    if not canon:
        raise RuntimeError("Asosiy ustalar (Samad / Shavkat / Dilmurod / Bekzod) Справочник da topilmadi")
    out["rows"] = await warehouse._sheets.run(_reassign_sync, warehouse._sheets.spreadsheet, canon, rng)
    for name in [m for m in masters if is_removed_master(m)]:
        await warehouse.delete_directory_value(MASTER, name)
        out["removed"].append(name)
    if db is not None:
        for row in await db.fetchall("SELECT id, master_name FROM users WHERE master_name IS NOT NULL"):
            if is_removed_master(row["master_name"]):
                await db.execute("UPDATE users SET master_name = NULL WHERE id = ?", (row["id"],))
    return out


async def _rename_products(warehouse) -> Dict[str, int]:
    from gspread.utils import ValueInputOption, rowcol_to_a1

    from app.services.warehouse import DuplicateError
    renamed = local = 0
    for _row, ru, _uz, _cy in await warehouse._sheets.run(warehouse._dir_rows_sync):
        new = rename_ru(ru)
        if not ru or new == ru:
            continue
        try:
            await warehouse.rename_product(ru, new)      # barcha varaqlar + SQLite reyestr / qarz izohlari
        except DuplicateError:
            logger.warning("🧹 «%s» -> «%s»: bunday nom allaqachon bor — o'zgartirilmadi", ru, new)
            continue
        renamed += 1

    def localize() -> int:
        ws = warehouse._ws(warehouse.directory_tab)
        values = ws.get_all_values()
        h, pcol, uzc, cyc = warehouse._dir_lang_cols_sync(ws, values)
        values = ws.get_all_values()
        data, rows = [], set()
        for ri, row in enumerate(values[h + 1:], start=h + 1):
            for col, fn in ((uzc, rename_uz), (cyc, rename_cyrl)):
                old = str(row[col]) if col < len(row) else ""
                if old and fn(old) != old:
                    data.append({"range": rowcol_to_a1(ri + 1, col + 1), "values": [[fn(old)]]})
                    rows.add(ri)
        if data:
            ws.batch_update(data, value_input_option=ValueInputOption.raw)
        return len(rows)
    local = await warehouse._sheets.run(localize)
    return {"ru": renamed, "uz_cyrl": local}


async def run_cleanup(warehouse, kv=None, db=None, rng: random.Random | None = None) -> Dict[str, Any]:
    if kv is not None and await kv.get(CLEANUP_KEY):
        return {"skipped": True}
    res: Dict[str, Any] = {"masters": await _remove_masters(warehouse, db, rng or random.Random()),
                           "products": await _rename_products(warehouse)}
    warehouse.invalidate()
    cache_bus.invalidate_all()
    registry = getattr(warehouse, "registry", None)
    if registry is not None:
        await registry.sync_directory(await warehouse._sheets.run(warehouse._dir_rows_sync))
    if kv is not None:
        await kv.set(CLEANUP_KEY, json.dumps(res, ensure_ascii=False))
    logger.info("🧹 Ustalar: olib tashlandi %s; qayta yozilgan qatorlar %s", res["masters"]["removed"],
                res["masters"]["rows"])
    logger.info("🧹 Справочник: nomi o'zgargan qatorlar — %s", res["products"])
    return res
