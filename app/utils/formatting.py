def format_qty(value, thousands: str = "", decimals: int = 3) -> str:
    """📦 Yagona miqdor formati (pul emas): 300.0 -> '300', 1.0 -> '1', 1.5 -> '1.5', 2.25 -> '2.25'.
    Butun son — hech qachon «.0» yoki oxirida «.» yo'q; kasr — faqat oxirgi nollar olib tashlanadi.
    `thousands` — minglik ajratgich ('' | ' ' | ','): format_qty(1348, ',') -> '1,348'. Son bo'lmasa — matn o'zi."""
    if value is None or value == "":
        return "0"
    if isinstance(value, bool):
        return str(value)
    try:
        v = float(str(value).replace(",", ".").replace("\xa0", "").replace(" ", "")
                  if isinstance(value, str) else value)
    except (TypeError, ValueError):
        return str(value)
    if v != v or v in (float("inf"), float("-inf")):
        return str(value)
    v = round(v, decimals)
    if v.is_integer():
        s = f"{int(v):,}"
    else:
        s = f"{v:,.{decimals}f}".rstrip("0").rstrip(".")
    if s in ("-0",):
        s = "0"
    return s.replace(",", thousands) if thousands != "," else s


def to_sheet_qty(value):
    """Google Sheets ga yoziladigan miqdor: butun bo'lsa int (300.0 -> 300), aks holda float (1.5)."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return value
    return int(v) if v.is_integer() else round(v, 6)


def fmt_num(value: float | None) -> str:
    """5.0 -> '5', 2.5 -> '2.5', None -> '0'."""
    return format_qty(value)


def format_uzs(amount: float | int | None) -> str:
    """Yagona pul formati: 500000 -> '500,000 uzs', 0 -> '0 uzs', -1250000 -> '-1,250,000 uzs'."""
    try:
        n = int(round(float(amount or 0)))
    except (TypeError, ValueError):
        n = 0
    return f"{n:,} uzs"


# ---- «{amount:uzs}» shablon belgisi: qiymat son yoki allaqachon formatlangan matn ('1 250 000', '500,000 uzs') ----
import re as _re
import string as _string


def to_amount(value) -> float | None:
    """Son yoki '1 250 000' / '1,250,000 uzs' / '12 500.5' matni -> son. Aks holda None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    s = _re.sub(r"[\s\u00a0]|uzs|so'?m|сум|сўм", "", str(value or ""), flags=_re.I)
    if _re.fullmatch(r"-?\d{1,3}(,\d{3})+(\.\d+)?", s):
        s = s.replace(",", "")
    if _re.fullmatch(r"-?\d+(\.\d+)?", s):
        return float(s)
    return None


class _UzsFormatter(_string.Formatter):
    def format_field(self, value, format_spec):
        if format_spec == "uzs":
            n = to_amount(value)
            return format_uzs(n) if n is not None else str(value)
        return super().format_field(value, format_spec)


_FORMATTER = _UzsFormatter()


class UzsText(str):
    """`{amount:uzs}` bilan shablon: `.format(...)` summani '500,000 uzs' ko'rinishida chiqaradi."""

    def format(self, *args, **kwargs):          # noqa: A003
        return _FORMATTER.vformat(str(self), args, kwargs)
