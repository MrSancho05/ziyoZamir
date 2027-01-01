"""📅 Yil qo'shimchali varaqlar va yangi yilga o'tish (1-yanvar 00:05 Asia/Tashkent avtomatik yoki Admin buyrug'i).

Ishchi varaqlar har yil uchun alohida: «Приход 2026», «Расход 2026», «Остатки и Расходы 2026», «Прочие расходы
2026», «Долги магазинам 2026», «Баланс магазинов 2026». «Справочник» — umumiy. Kod har doim joriy yil varag'iga
murojaat qiladi (`SheetsClient.year_title`); yil varag'i yo'q bo'lsa — eng yaqin oldingi yil yoki yilsiz eski nom.

`adopt_year_suffix` — bir martalik: yilsiz eski varaqlar «… {yil}» ga qayta nomlanadi (Google Sheets formulalar va
boshqa varaqlardagi havolalarni o'zi yangilaydi; ≥ 0 tekshiruvlari ishga tushganda qayta qo'yiladi).

`rollover_new_year(wh, new_year)`:
1. 📄 O'tgan yil yillik hisoboti (PDF, DejaVu) Boss ga (Admin nusxasi bilan).
2. Har bir varaq «… {old}» -> «… {new}» nusxa: yangisida faqat yangi yil qatorlari qoladi (birinchi qator —
   formulalar namunasi — bo'shatiladi), eskisida faqat eski yil; yangi varaqdagi formulalar «… {new}» varaqlariga
   yo'naltiriladi; ≥ 0 tekshiruvlari yangi varaqlarga qo'yiladi.
3. Boshlang'ich qoldiq: FAQAT qoldig'i > 0 VA o'rtacha narxi > 0 tovarlar — «Начальный остаток {new}» kirimi.
4. Do'kon qarzlari: ochiq qarz «Перенос долга из {old}» qatori bilan yangi jurnalga o'tadi; «Баланс магазинов
   {new}» — har do'kon uchun SUMIFS formulalari va oxirgi yopilish sanasi.
5. «… {old}» varaqlari yashiriladi (o'chirilmaydi) — AI va Dashboard yillarni solishtirishda ulardan foydalanadi.
Har bosqich alohida belgilanadi: uzilib qolsa, qayta ishga tushirish xavfsiz (qoldiq ikki marta yozilmaydi)."""
from __future__ import annotations

from app.utils.formatting import format_qty
import logging
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Sequence, Tuple

from gspread.exceptions import WorksheetNotFound

from app.services.flows_grid import OPENING_MARK

logger = logging.getLogger(__name__)

MARKER = "zz_rollover_v2_{year}"
STEP = "zz_rollover_v2_{year}_{step}"


@dataclass
class RolloverPlan:
    year: int
    carried: List[Tuple[str, str, float, float]] = field(default_factory=list)   # (nom, birlik, qoldiq, narx)
    skipped_no_price: List[str] = field(default_factory=list)
    old_rows: Dict[str, int] = field(default_factory=dict)
    done: bool = False
    nothing: bool = False                    # o'tgan yil varaqlari yo'q — o'tkaziladigan narsa yo'q
    report_sent: int = 0

    @property
    def carried_value(self) -> float:
        return sum(q * p for _n, _u, q, p in self.carried)


# ---------------- yordamchilar ----------------
def _ss(wh):
    return wh._sheets.spreadsheet


def _exists(wh, title: str) -> bool:
    fn = getattr(wh._sheets, "_exists", None)
    if fn is not None:
        return fn(title)
    try:
        _ss(wh).worksheet(title)
        return True
    except WorksheetNotFound:
        return False


def _forget(wh) -> None:
    fn = getattr(wh._sheets, "forget_titles", None)
    if fn is not None:
        fn()


def _meta_keys(wh) -> set:
    meta = _ss(wh).fetch_sheet_metadata(params={"fields": "developerMetadata(metadataKey)"})
    return {m.get("metadataKey") for m in meta.get("developerMetadata", []) or []}


def _mark(wh, key: str) -> None:
    _ss(wh).batch_update({"requests": [{"createDeveloperMetadata": {"developerMetadata": {
        "metadataKey": key, "metadataValue": date.today().isoformat(), "location": {"spreadsheet": True},
        "visibility": "DOCUMENT"}}}]})


def bases(wh) -> List[str]:
    """Yil bo'yicha ajratiladigan varaqlar (asosiy nomlari)."""
    from app.services.supplier_debts import LEDGER_TAB, SUMMARY_TAB
    out = [wh.inventory_base, wh.inflow_base, wh.outflow_base]
    other = getattr(wh, "other", None)
    if other is not None:
        out.append(other.base)
    out += [LEDGER_TAB, SUMMARY_TAB]
    return out


def adopt_year_suffix_sync(wh, year: int) -> List[str]:
    """Bir martalik: yilsiz «Приход» -> «Приход {yil}» (yil varag'i hali bo'lmasa). Qaytaradi: nomi o'zgarganlar."""
    done = []
    for base in bases(wh):
        target = f"{base} {year}"
        if _exists(wh, target):
            continue
        try:
            ws = _ss(wh).worksheet(base)
        except WorksheetNotFound:
            continue
        _ss(wh).batch_update({"requests": [{"updateSheetProperties": {
            "properties": {"sheetId": ws.id, "title": target}, "fields": "title"}}]})
        done.append(f"{base} -> {target}")
    if done:
        _forget(wh)
        logger.info("📅 Varaqlar yil bilan nomlandi: %s", "; ".join(done))
    return done


async def adopt_year_suffix(wh, year: int) -> List[str]:
    return await wh._sheets.run(adopt_year_suffix_sync, wh, year)


def _date_rows(wh, title: str, year: int) -> Tuple[Any, int, List[int], List[int]]:
    """(ws, sarlavha indeksi, `year` dan OLDINGI qatorlar (1 dan), `year` va keyingi qatorlar)."""
    from app.services.warehouse import _cell, _find_col, _header_index, to_date
    ws = _ss(wh).worksheet(title)
    values = ws.get_all_values()
    h = _header_index(values, "Наименование товара", "наименование", "Магазин", "Категория")
    header = values[h] if values else []
    dc = _find_col(header, "Дата")
    dc = 0 if dc is None else dc
    key_cols = [c for c in (_find_col(header, "Наименование товара", "наименование"), _find_col(header, "Магазин"),
                            _find_col(header, "Категория")) if c is not None] or [1]
    old, new = [], []
    current: Optional[date] = None
    for i, row in enumerate(values[h + 1:], start=h + 2):
        if not any(str(_cell(row, c)).strip() for c in key_cols):
            continue
        d = to_date(_cell(row, dc), year - 1)
        current = d or current
        if current is None:
            continue
        (old if current.year < year else new).append(i)
    return ws, h, old, new


def _drop_rows(wh, ws, rows: Sequence[int], keep_template: Optional[int]) -> int:
    """Qatorlar o'chiriladi; `keep_template` qatori o'chirilmaydi — faqat qiymatlari bo'shatiladi (formulalar
    qoladi, keyingi yozuvlar shu namunadan nusxa oladi)."""
    from gspread.utils import ValueInputOption, ValueRenderOption, rowcol_to_a1
    drop = [r for r in rows if r != keep_template]
    if drop:
        _ss(wh).batch_update({"requests": [{"deleteDimension": {"range": {
            "sheetId": ws.id, "dimension": "ROWS", "startIndex": r - 1, "endIndex": r}}}
            for r in sorted(set(drop), reverse=True)]})
    if keep_template is not None and keep_template in rows:
        tpl = ws.get(f"{keep_template}:{keep_template}", value_render_option=ValueRenderOption.formula)
        row = tpl[0] if tpl else []
        data = [{"range": rowcol_to_a1(keep_template, c + 1), "values": [[""]]}
                for c, v in enumerate(row) if not (isinstance(v, str) and v.startswith("="))]
        if data:
            ws.batch_update(data, value_input_option=ValueInputOption.raw)
    return len(rows)


def _duplicate(wh, src_title: str, new_title: str):
    ss = _ss(wh)
    src = ss.worksheet(src_title)
    res = ss.batch_update({"requests": [{"duplicateSheet": {"sourceSheetId": src.id, "newSheetName": new_title,
                                                            "insertSheetIndex": 0}}]})
    _forget(wh)
    try:
        new_id = res["replies"][0]["duplicateSheet"]["properties"]["sheetId"]
    except (KeyError, IndexError, TypeError):
        new_id = ss.worksheet(new_title).id
    return new_id


def _retarget(wh, sheet_id: int, old: int, new: int, names: Sequence[str]) -> None:
    """Yangi varaq formulalarida «'Приход 2026'» -> «'Приход 2027'» (va boshqa yil varaqlari)."""
    reqs = [{"findReplace": {"find": f"{n} {old}", "replacement": f"{n} {new}", "sheetId": sheet_id,
                             "includeFormulas": True, "matchCase": True}} for n in names]
    if reqs:
        _ss(wh).batch_update({"requests": reqs})


def _fix_inflow_total(wh, title: str) -> None:
    """Приход «Общая сумма» namunasi jadval havolasi (Table1[...]) bo'lsa — oddiy =Цена*Количество ga (nusxa
    varaqdagi jadval nomi boshqacha bo'ladi)."""
    from gspread.utils import ValueInputOption, ValueRenderOption, rowcol_to_a1
    from app.services.warehouse import _col_letter, _header_index
    ws = _ss(wh).worksheet(title)
    values = ws.get(value_render_option=ValueRenderOption.formula) or []
    h = _header_index(values, "Наименование товара", "наименование")
    cols = wh._inflow_cols(values[h] if values else [])
    t, p, q = cols["total"], cols["price"], cols["qty"]
    if None in (t, p, q):
        return
    data = []
    for i, row in enumerate(values[h + 1:], start=h + 2):
        v = row[t] if t < len(row) else ""
        if isinstance(v, str) and v.startswith("=") and "[" in v:
            data.append({"range": rowcol_to_a1(i, t + 1), "values": [[f"={_col_letter(p)}{i}*{_col_letter(q)}{i}"]]})
    if data:
        ws.batch_update(data, value_input_option=ValueInputOption.user_entered)


def _hide(wh, title: str) -> None:
    try:
        ws = _ss(wh).worksheet(title)
    except WorksheetNotFound:
        return
    _ss(wh).batch_update({"requests": [{"updateSheetProperties": {
        "properties": {"sheetId": ws.id, "hidden": True}, "fields": "hidden"}}]})


# ---------------- reja (hech narsa yozmaydi) ----------------
def plan_sync(wh, year: int) -> RolloverPlan:
    from app.services.warehouse import _key, parse_number, _find_col, _cell
    p = RolloverPlan(year)
    old = year - 1
    keys = _meta_keys(wh)
    p.done = MARKER.format(year=year) in keys
    src_in = f"{wh.inflow_base} {old}" if _exists(wh, f"{wh.inflow_base} {old}") else (
        wh.inflow_base if _exists(wh, wh.inflow_base) else None)
    if src_in is None:
        p.nothing = True
        return p
    src_out = f"{wh.outflow_base} {old}" if _exists(wh, f"{wh.outflow_base} {old}") else wh.outflow_base
    src_inv = f"{wh.inventory_base} {old}" if _exists(wh, f"{wh.inventory_base} {old}") else wh.inventory_base
    net_new: Dict[str, float] = {}
    for title, sign in ((src_in, 1.0), (src_out, -1.0)):
        ws, h, olds, news = _date_rows(wh, title, year)
        p.old_rows[wh.inflow_base if sign > 0 else wh.outflow_base] = len(olds)
        if sign > 0 and len(olds) <= len(news):
            # 🛡 manba varaqda asosan {year}-yil qatorlari: bu allaqachon joriy yil (masalan, dekabrda yilsiz «Приход»
            # hali qayta nomlanmagan) — noto'g'ri yilga arxivlanmasin
            p.nothing = True
            return p
        values = ws.get_all_values()
        header = values[h] if values else []
        nc = _find_col(header, "Наименование товара", "наименование")
        qc = (_find_col(header, "Количество", "кол") if sign > 0 else
              _find_col(header, "Количество расхода", "количество", "кол"))
        for r in news:                        # yangi yilda allaqachon kiritilganlar eski yil qoldig'iga kirmaydi
            row = values[r - 1]
            net_new[_key(_cell(row, nc))] = net_new.get(_key(_cell(row, nc)), 0.0) + sign * (
                parse_number(_cell(row, qc)) or 0.0)
    for prod in wh._read_catalog(src_inv):
        stock = round(prod.stock - net_new.get(_key(prod.name), 0.0), 4)
        if stock <= 0:
            continue
        if not prod.avg_price or prod.avg_price <= 0:
            p.skipped_no_price.append(prod.name)
            continue
        p.carried.append((prod.name, prod.unit, stock, round(prod.avg_price, 2)))
    return p


async def plan(wh, year: int) -> RolloverPlan:
    return await wh._sheets.run(plan_sync, wh, year)


# ---------------- 📊 yil yakuni (PDF va AI solishtirish uchun) ----------------
async def year_summary(wh, year: int, flows=None, shop=None, debts=None, today: Optional[date] = None) -> Dict[str, Any]:
    """Bir yillik ko'rsatkichlar: kirim / chiqim (SQLite tarixi), ombor qiymati (o'sha yil varag'i), eng ko'p
    sarflangan tovarlar, ustalar reytingi (⚖️ tuzatishlarsiz), do'kon va boshqa xarajatlar, do'kon qarzlari."""
    from app.services.resolve import is_system_adjustment
    today = today or wh.today()
    start, end = date(year, 1, 1), min(date(year, 12, 31), today)
    out: Dict[str, Any] = {"year": year, "start": start.isoformat(), "end": end.isoformat()}
    if flows is not None:
        try:
            s = await flows.summary(start, end)
            for key in ("inflow", "outflow"):
                f = s.get(key)
                out[key] = {"sum": round(f.amount) if f else 0, "rows": f.count if f else 0,
                            "top": [{"name": n, "qty": q, "sum": a} for n, q, a in (f.top if f else [])[:10]]}
        except Exception:
            logger.exception("Yil yakuni: kirim / chiqim")
    try:
        cat = await wh.catalog_for_year(year)
        out["stock_value"] = round(sum(p.value or p.stock * p.avg_price for p in cat if p.stock > 0))
        out["products"] = len(cat)
        out["deficit"] = sum(1 for p in cat if p.is_low)
    except Exception:
        logger.exception("Yil yakuni: katalog")
    try:
        title = wh.year_title(wh.outflow_base, year)
        avg = {p.name.strip().casefold(): p.avg_price for p in await wh.catalog_for_year(year)}
        masters: Dict[str, List[float]] = {}
        for e in await wh._sheets.run(wh._entries_sync, "out", title):
            if e.day is None or not (start <= e.day <= end):
                continue
            who = (e.party or "").strip() or "—"
            if is_system_adjustment(who):
                continue
            v = float(e.total) if e.total else float(e.qty or 0) * avg.get(e.name.strip().casefold(), 0.0)
            agg = masters.setdefault(who, [0.0, 0.0])
            agg[0] += v
            agg[1] += 1
        out["masters"] = [{"name": k, "sum": round(v), "count": int(c)}
                          for k, (v, c) in sorted(masters.items(), key=lambda kv: -kv[1][0])[:10]]
    except Exception:
        logger.exception("Yil yakuni: ustalar")
    if shop is not None:
        try:
            out["shop"] = (await shop.period_stats(start, end)).total or 0
        except Exception:
            logger.exception("Yil yakuni: do'kon")
    other = getattr(wh, "other", None)
    if other is not None:
        try:
            s = await other.summary(start, end)
            out["other"] = {"sum": round(s.total), "by_category": {k: round(v) for k, v in list(s.by_category.items())[:8]}}
        except Exception:
            logger.exception("Yil yakuni: boshqa xarajatlar")
    if debts is not None:
        try:
            credit, paid = await debts.period_totals(start, end)
            total, n = await debts.total_debt()
            out["debts"] = {"credit": round(credit), "paid": round(paid), "open_total": round(total), "open_stores": n,
                            "stores": [{"store": b.store, "debt": round(b.debt)} for b in (await debts.balances())[:10]]}
        except Exception:
            logger.exception("Yil yakuni: qarzlar")
    return out


def annual_pdf(t: Dict[str, str], s: Dict[str, Any], tz=None) -> bytes:
    from app.services.i18n_names import localize_product_name
    from app.services.reports.table_pdf import build_sections_pdf, fmt_money
    lang = t.get("lang_code", "uz")
    inflow, outflow = s.get("inflow") or {}, s.get("outflow") or {}
    kpis = [(t["yr_kpi_in"], fmt_money(inflow.get("sum"))), (t["yr_kpi_out"], fmt_money(outflow.get("sum"))),
            (t["yr_kpi_stock"], fmt_money(s.get("stock_value"))),
            (t["yr_kpi_debt"], fmt_money((s.get("debts") or {}).get("open_total"))),
            (t["yr_kpi_shop"], fmt_money(s.get("shop"))), (t["yr_kpi_other"], fmt_money((s.get("other") or {}).get("sum")))]
    sections = []
    top = outflow.get("top") or []
    if top:
        sections.append((t["yr_sec_top"], [t["st_col_n"], t["col_name"], t["yr_col_qty"], t["yr_col_sum"]],
                         [[str(i + 1), localize_product_name(x["name"], lang), format_qty(x['qty']), fmt_money(x["sum"])]
                          for i, x in enumerate(top)], [24, 290, 90, 110]))
    if s.get("masters"):
        sections.append((t["yr_sec_masters"], [t["st_col_n"], t["yr_col_master"], t["yr_col_ops"], t["yr_col_sum"]],
                         [[str(i + 1), x["name"], str(x["count"]), fmt_money(x["sum"])]
                          for i, x in enumerate(s["masters"])], [24, 290, 90, 110]))
    d = s.get("debts") or {}
    if d.get("stores"):
        sections.append((t["yr_sec_debts"].format(credit=fmt_money(d.get("credit")), paid=fmt_money(d.get("paid"))),
                         [t["st_col_n"], t["ai_col_store"], t["ai_col_debt"]],
                         [[str(i + 1), x["store"], fmt_money(x["debt"])] for i, x in enumerate(d["stores"])],
                         [24, 380, 110]))
    oc = (s.get("other") or {}).get("by_category") or {}
    if oc:
        from app.services.other_expenses import category_label
        sections.append((t["yr_sec_other"], [t["st_col_n"], t["ai_col_cat"], t["yr_col_sum"]],
                         [[str(i + 1), category_label(k, lang).lstrip("🧾 "), fmt_money(v)]
                          for i, (k, v) in enumerate(oc.items())], [24, 380, 110]))
    return build_sections_pdf(t["yr_title"].format(year=s["year"]), t["yr_sub"].format(
        start=s["start"][8:10] + "." + s["start"][5:7] + "." + s["start"][:4],
        end=s["end"][8:10] + "." + s["end"][5:7] + "." + s["end"][:4]), kpis, sections, tz,
        page_fmt=t.get("pdf_page", "Sahifa {n} / {total}"))


# ---------------- 📅 yangi yilga o'tish ----------------
def _apply_sheets_sync(wh, new: int) -> RolloverPlan:
    """2-3-5 bosqichlar (varaqlar). Debts (4) — async qismida."""
    from app.services.warehouse import InflowItem
    old = new - 1
    p = plan_sync(wh, new)
    if p.done or p.nothing:
        return p
    keys = _meta_keys(wh)
    adopt_year_suffix_sync(wh, old)                         # yilsiz eski varaqlar «… {old}» bo'ladi
    other = getattr(wh, "other", None)
    names = [wh.inventory_base, wh.inflow_base, wh.outflow_base]
    created_ids = []
    for base in names:                                       # avval HAMMA yangi varaqlar yaratiladi...
        src, dst = f"{base} {old}", f"{base} {new}"
        if _exists(wh, src) and not _exists(wh, dst):
            created_ids.append(_duplicate(wh, src, dst))
    for new_id in created_ids:                               # ...keyin formulalar ularga yo'naltiriladi (aks holda
        _retarget(wh, new_id, old, new, names)               # hali yo'q varaqqa havola #N/A bo'lib qoladi)
    for base in names:
        src, dst = f"{base} {old}", f"{base} {new}"
        if not _exists(wh, src) or not _exists(wh, dst):
            continue
        if base in (wh.inflow_base, wh.outflow_base):
            ws_new, h, olds, _news = _date_rows(wh, dst, new)
            _drop_rows(wh, ws_new, olds, keep_template=h + 2)            # yangisida — faqat yangi yil
            ws_old, h2, _olds2, news2 = _date_rows(wh, src, new)
            _drop_rows(wh, ws_old, news2, keep_template=None)            # eskisida — faqat eski yil
            if base == wh.inflow_base:
                _fix_inflow_total(wh, dst)
    if other is not None and not _exists(wh, f"{other.base} {new}"):
        if _exists(wh, f"{other.base} {old}") or _exists(wh, other.base):
            other._ws(f"{other.base} {new}")                         # sarlavhalar bilan yangi varaq
    _forget(wh)
    step = STEP.format(year=new, step="stock")
    if p.carried and step not in keys:
        wh._year_override = new
        try:
            items = [InflowItem(name=n, unit=u, qty=q, price=pr, supplier=f"{OPENING_MARK} {new}")
                     for n, u, q, pr in p.carried]
            wh._inflow_sync(items, date(new, 1, 1).isoformat(), date(new, 1, 1))
        finally:
            wh._year_override = None
        _mark(wh, step)
    wh._year_override = new
    try:
        wh._protect_sync()                                   # ≥ 0 tekshiruvlari yangi yil varaqlariga
    except Exception:
        logger.warning("Yangi yil varaqlariga tekshiruv qo'yib bo'lmadi", exc_info=True)
    finally:
        wh._year_override = None
    return p


def _carry_debts_sync(debts, new: int, balances: Sequence[Any]) -> int:
    """4) Yangi yil jurnali: ochiq qarz «Перенос долга из {old}»; «Баланс магазинов {new}» — har do'kon."""
    from app.services.supplier_debts import CARRY_DESC, LEDGER_HEADERS, LEDGER_TAB, SUMMARY_HEADERS, SUMMARY_TAB
    from gspread.utils import ValueInputOption
    old = new - 1
    debts._year_override = new
    try:
        debts._ws(f"{LEDGER_TAB} {new}", LEDGER_HEADERS)
        debts._ws(f"{SUMMARY_TAB} {new}", SUMMARY_HEADERS)
        fn = getattr(debts._sheets, "forget_titles", None)
        if fn is not None:
            fn()
        n = 0
        for b in balances:
            if b.debt > 0.009:
                debts._append_sync(date(new, 1, 1), b.store, f"{CARRY_DESC} {old}", round(b.debt, 2), 0, "Система")
                n += 1
            else:
                continue                        # 🧹 yangi yilda faolligi yo'q do'kon — 0 uzs qator yaratilmaydi
            sr = debts._summary_row_sync(b.store)
            if b.last_closed:
                debts._ws(f"{SUMMARY_TAB} {new}", SUMMARY_HEADERS).update(
                    [[b.last_closed]], f"G{sr}", value_input_option=ValueInputOption.user_entered)
        return n
    finally:
        debts._year_override = None


async def send_annual_report(wh, year: int, bot, repo, flows=None, shop=None) -> int:
    """📄 {year-1} yillik hisoboti Boss ga (Admin nusxasi bilan) — bir marta (varaqdagi belgi)."""
    old, step = year - 1, STEP.format(year=year, step="report")
    if bot is None or repo is None or step in await wh._sheets.run(_meta_keys, wh):
        return 0
    try:
        s = await year_summary(wh, old, flows=flows, shop=shop, debts=getattr(wh, "debts", None),
                               today=date(old, 12, 31))
        from app.services.boss_reports import send_to_bosses
        from app.services.notify import report_scope
        with report_scope():                        # 📄 yillik hisobot — 🔕 Test rejimida ham
            sent = await send_to_bosses(
                bot, repo, lambda t, lang: t["yr_caption"].format(year=old),
                document=lambda t, lang: (annual_pdf(t, s, getattr(wh, "_tz", None)),
                                          t["yr_file"].format(year=old), ""))
        await wh._sheets.run(_mark, wh, step)
        return sent
    except Exception:
        logger.exception("Yillik hisobotni yuborib bo'lmadi")
        return 0


# ---------------- 📅 «Davomat {yil}» va «Магазин {yil}» ----------------
def _find(ss, title: str):
    try:
        return ss.worksheet(title)
    except WorksheetNotFound:
        return None


def _roll_book_sync(book, sheets, year: int) -> None:
    """Bitta kitob (yo'qlama yoki do'kon): yangi yil varag'i yaratiladi (ishchilar / tuzilma saqlanadi, belgilar va
    summalar bo'sh), o'tgan yilniki FAQAT yashiriladi. Takror ishga tushirish xavfsiz: varaq vaqtinchalik nom bilan
    tayyorlanib, oxirida qayta nomlanadi; yashirish bir marta (qo'lda ochib qo'yilsa, qayta yashirilmaydi)."""
    ss = sheets.spreadsheet
    name, old = book.tab_name(year), book.tab_name(year - 1)
    if name == old:
        return                                              # varaq nomida yil yo'q — almashtiriladigan narsa yo'q
    if _find(ss, name) is None:
        if not any(_find(ss, book.tab_name(year - back)) for back in range(1, 6)):
            return
        draft = f"{name} (tayyorlanmoqda)"
        leftover = _find(ss, draft)
        if leftover is not None:                            # oldingi urinishdan qolgan chala nusxa (o'zimizniki)
            ss.batch_update({"requests": [{"deleteSheet": {"sheetId": leftover.id}}]})
            sheets.forget_titles()
        ws = book._create_year_ws(year, 1, title=draft)
        ss.batch_update({"requests": [{"updateSheetProperties": {
            "properties": {"sheetId": ws.id, "title": name, "hidden": False}, "fields": "title,hidden"}}]})
        sheets.forget_titles()
        logger.info("📅 «%s» yaratildi", name)
    marker = f"zz_rollover_books_{year}_{ss.worksheet(name).id}"
    meta = ss.fetch_sheet_metadata(params={"fields": "developerMetadata(metadataKey)"})
    if marker in {m.get("metadataKey") for m in meta.get("developerMetadata", []) or []}:
        return
    previous = _find(ss, old)
    if previous is None:
        return
    ss.batch_update({"requests": [
        {"updateSheetProperties": {"properties": {"sheetId": previous.id, "hidden": True}, "fields": "hidden"}},
        {"createDeveloperMetadata": {"developerMetadata": {
            "metadataKey": marker, "metadataValue": date.today().isoformat(), "location": {"spreadsheet": True},
            "visibility": "DOCUMENT"}}}]})
    sheets.forget_titles()
    logger.info("📅 «%s» yashirildi (ma'lumot saqlandi)", old)


async def ensure_year_books(attendance, shop, year: int) -> bool:
    """Yo'qlama va do'kon varaqlarini {year} yilga o'tkazadi. Xato (Google API) — logga, False (qayta uriniladi)."""
    import contextlib
    books = [b for b in (attendance, shop) if hasattr(b, "_create_year_ws")]
    if not books:
        return True
    sheets = books[0]._sheets
    ok = True
    try:
        async with (sheets.direct() if hasattr(sheets, "direct") else contextlib.nullcontext()):
            for book in books:
                try:
                    run = getattr(book, "_run", None) or book._sheets.run       # yo'qlama: dam kunlari yuklanadi
                    await run(_roll_book_sync, book, book._sheets, year)
                except Exception:
                    ok = False
                    logger.exception("📅 «%s» ni yaratib / eskisini yashirib bo'lmadi", book.tab_name(year))
    except Exception:
        ok = False
        logger.exception("📅 Yangi yil varaqlari: Google Sheets bilan ishlab bo'lmadi")
    from app.services import cache_bus
    cache_bus.invalidate_all()
    return ok


async def rollover_new_year(wh, year: int, bot=None, repo=None, flows=None, shop=None) -> RolloverPlan:
    """Asosiy kirish nuqtasi (jobs.py — 1-yanvar 00:05; Admin — tasdiqlash kartasi orqali). Yangi varaqlar Google
    Sheets ning o'zida ochiladi (SQLite navbati avval bo'shatiladi), oxirida lokal nusxa to'liq yangilanadi."""
    direct = getattr(wh._sheets, "direct", None)
    if direct is None:
        return await _rollover(wh, year, bot, repo, flows, shop)
    async with direct():
        return await _rollover(wh, year, bot, repo, flows, shop)


async def _rollover(wh, year: int, bot=None, repo=None, flows=None, shop=None) -> RolloverPlan:
    from app.services import cache_bus
    new, old = year, year - 1
    p = await plan(wh, new)
    if p.done or p.nothing:
        return p
    keys = await wh._sheets.run(_meta_keys, wh)
    debts = getattr(wh, "debts", None)
    # 1) 📄 yillik hisobot — varaqlar o'zgarishidan OLDIN (eski yil to'liq)
    sent = await send_annual_report(wh, new, bot, repo, flows, shop)
    # 2-3) varaqlar
    p = await wh._sheets.run(_apply_sheets_sync, wh, new)
    p.report_sent = sent
    # 4) qarzlar
    step = STEP.format(year=new, step="debts")
    if debts is not None and step not in keys:
        try:
            await debts.ensure()
            bals = await debts.balances(include_closed=True)
            await debts._sheets.run(_carry_debts_sync, debts, new, bals)
            await wh._sheets.run(_mark, wh, step)
        except Exception:
            logger.exception("Qarzlarni yangi yilga o'tkazib bo'lmadi")
    # 5) eski yil varaqlari yashiriladi
    for base in bases(wh):
        if await wh._sheets.run(_exists, wh, f"{base} {new}"):
            await wh._sheets.run(_hide, wh, f"{base} {old}")
    await wh._sheets.run(_mark, wh, MARKER.format(year=new))
    await wh._sheets.run(_forget, wh)
    try:                                                    # yangi yil nusxasidagi «Статус» ustuni turi
        from app.services import data_fix
        await wh._sheets.run(data_fix.fix_status_columns_sync, wh._sheets.spreadsheet)
        await wh._sheets.run(data_fix.fix_balance_format_sync, wh._sheets.spreadsheet)
    except Exception:
        logger.warning("«Статус» ustuni turini tuzatib bo'lmadi", exc_info=True)
    wh.invalidate()
    cache_bus.invalidate_all()
    p.done = True
    logger.info("📅 Yangi yil %s: %d ta tovar o'tkazildi (%.0f so'm), narxsiz: %d, hisobot: %d", new, len(p.carried),
                p.carried_value, len(p.skipped_no_price), p.report_sent)
    return p
