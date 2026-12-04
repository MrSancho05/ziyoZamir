def fmt_num(value: float | None) -> str:
    """5.0 -> '5', 2.5 -> '2.5', None -> '0'."""
    if value is None:
        return "0"
    return str(int(value)) if float(value).is_integer() else f"{value:g}"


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
