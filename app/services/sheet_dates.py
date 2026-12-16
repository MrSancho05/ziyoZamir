"""📅 Google Sheets sanalari: «46,372 uzs» -> «16.12.2026».

Muammo: «Баланс магазинов» → «Последняя операция» (E) — `MAXIFS` formulasi sana SERIYA RAQAMINI (46372) qaytaradi;
ustun qo'shni pul ustunlari (B:D) dan `#,##0" uzs"` formatini meros qilsa, katakda «46,372 uzs» ko'rinadi.
«Дата последнего закрытия» (G) ham ISO sana (USER_ENTERED) bilan yoziladi — xuddi shu xavf.

Yechim (shu modul):
• `parse_sheet_date(v)` — «DD.MM.YYYY», «YYYY-MM-DD», «DD/MM/YYYY», seriya raqami (35000..70000, masalan 46372) va
  tasodifiy «uzs» / «сум» qo'shimchali matn («46,372 uzs») -> «16.12.2026» (yoki «» — sana emas);
• `date_format_request(...)` — `repeatCell` → `userEnteredFormat.numberFormat = DATE "dd.MM.yyyy"` (sana ustunlari
  hech qachon pul formatini meros qilmaydi);
• `plan_date_repairs(values, cols)` — formula bo'lmagan buzilgan kataklar uchun qiymat tuzatishlari (ISO, USER_ENTERED)."""
from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any, Dict, List, Optional, Sequence

EPOCH = date(1899, 12, 30)                  # Google Sheets seriya raqami boshlanishi
SERIAL_MIN, SERIAL_MAX = 35000, 70000       # 1995-10-28 .. 2091-08-26 — bundan tashqari son sana emas
DATE_PATTERN = "dd.MM.yyyy"
DATE_FORMAT = {"type": "DATE", "pattern": DATE_PATTERN}
_SUFFIX = re.compile(r"\s*(?:uzs|so'?m|сум|сўм)\.?\s*$", re.I)


def serial_to_date(n: float) -> Optional[date]:
    try:
        v = float(n)
    except (TypeError, ValueError):
        return None
    if not (SERIAL_MIN <= v <= SERIAL_MAX):
        return None
    return EPOCH + timedelta(days=int(v))


def to_date(value: Any) -> Optional[date]:
    """Katak qiymati -> date (yoki None)."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, date):
        return value
    if isinstance(value, (int, float)):
        return serial_to_date(value)
    s = _SUFFIX.sub("", str(value).strip().replace(" ", " ")).strip()
    if not s:
        return None
    m = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})(?:[ T].*)?", s)
    if m:
        y, mo, d = int(m[1]), int(m[2]), int(m[3])
    else:
        m = re.fullmatch(r"(\d{1,2})[./-](\d{1,2})[./-](\d{4})(?:\s.*)?", s)
        if m:
            y, mo, d = int(m[3]), int(m[2]), int(m[1])
        else:
            digits = s.replace(",", "").replace(" ", "")
            if re.fullmatch(r"\d{5}(?:\.\d+)?", digits):          # «46,372» / «46 372» / «46372.0»
                return serial_to_date(float(digits))
            return None
    try:
        return date(y, mo, d)
    except ValueError:
        return None


def parse_sheet_date(value: Any) -> str:
    """Har qanday katak qiymati -> «DD.MM.YYYY» (sana bo'lmasa — «»). 46372 / «46,372 uzs» -> «16.12.2026»."""
    d = to_date(value)
    return d.strftime("%d.%m.%Y") if d else ""


def to_iso(value: Any) -> str:
    """-> «YYYY-MM-DD» (sana bo'lmasa — «»)."""
    d = to_date(value)
    return d.isoformat() if d else ""


def is_broken(value: Any) -> bool:
    """Katak sana bo'lishi kerak, lekin noto'g'ri ko'rinishda: «46,372 uzs», «46372», 46372.0 (pul / son formati)."""
    if isinstance(value, bool) or value in (None, ""):
        return False
    if isinstance(value, (int, float)):
        return serial_to_date(value) is not None
    s = str(value).strip()
    if s.startswith("="):
        return False
    if re.fullmatch(r"\d{1,2}\.\d{1,2}\.\d{4}", s):
        return False                                         # allaqachon toza «16.12.2026»
    return bool(re.search(r"\d", s)) and to_date(s) is not None and (
        bool(_SUFFIX.search(s)) or bool(re.fullmatch(r"[\d,\s .]+", s)))


def date_format_request(sheet_id: int, col: int, start_row: int = 1, end_row: Optional[int] = None) -> Dict[str, Any]:
    """`repeatCell`: ustun (0 dan) `start_row` dan (0 dan; 1 = sarlavhadan keyin) — DATE «dd.MM.yyyy»."""
    rng: Dict[str, Any] = {"sheetId": sheet_id, "startRowIndex": start_row, "startColumnIndex": col,
                           "endColumnIndex": col + 1}
    if end_row is not None:
        rng["endRowIndex"] = end_row
    return {"repeatCell": {"range": rng, "cell": {"userEnteredFormat": {"numberFormat": dict(DATE_FORMAT)}},
                           "fields": "userEnteredFormat.numberFormat"}}


def _a1(row: int, col: int) -> str:
    letters = ""
    n = col + 1
    while n:
        n, rem = divmod(n - 1, 26)
        letters = chr(65 + rem) + letters
    return f"{letters}{row + 1}"


def plan_date_repairs(values: Sequence[Sequence[Any]], cols: Sequence[int], header_rows: int = 1,
                      tab: str = "", include_numbers: bool = False) -> List[Dict[str, Any]]:
    """Formula bo'lmagan buzilgan sana kataklari -> [{"range": "E5", "values": [["2026-12-16"]]}] (USER_ENTERED:
    Sheets haqiqiy sana sifatida saqlaydi, DATE formati bilan «16.12.2026» ko'rinadi).

    `values` — FORMULA render (formulalar «=...», sonlar son). Formulalar va (standart holda) sonli seriya kataklari
    tegilmaydi: ular faqat ustun formatini DATE ga tuzatish bilan «16.12.2026» ko'rinadi — shuning uchun takror
    ishga tushirish hech narsa yozmaydi (idempotent). Faqat MATN sifatida saqlangan «46,372 uzs» qayta yoziladi."""
    out: List[Dict[str, Any]] = []
    prefix = f"'{tab}'!" if tab else ""
    for r in range(header_rows, len(values)):
        row = values[r]
        for c in cols:
            v = row[c] if c < len(row) else ""
            if isinstance(v, (int, float)) and not include_numbers:
                continue
            if is_broken(v):
                iso = to_iso(v)
                if iso:
                    out.append({"range": prefix + _a1(r, c), "values": [[iso]]})
    return out
