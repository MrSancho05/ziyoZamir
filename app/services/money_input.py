"""💵 Yagona summa kiritish: BARCHA oqimlar (Приход narxi, Narxni belgilash, Oziq-ovqat, Boshqa xarajatlar,
Qarz yopish, narxsiz tovarlar, AI ovoz/matn) summani faqat shu yerdan o'tkazadi.

Qoidalar (`parse_uzs`):
  • aniq qo'shimcha: `30k`, `30 ming`, `30м` -> 30 000; `3.5 mln`, `3,5млн` -> 3 500 000  -> OK;
  • to'liq summa: abs >= 10 000 va 100 ga bo'linadi (`30000`, `212 500`, `1 250 000`)          -> OK;
  • 0 < abs < 10 000 yoki 100 000 dan kichik, lekin 100 ga bo'linmaydigan son (`8`, `450`, `3480`, `12345`)
    -> ASK: «oxiriga 000 qo'shilsinmi?» (ha = x1000, yo'q = o'zi);
  • 100 000 va undan katta, 100 ga bo'linmaydigan son (`123456`) aniq summa deb olinadi;
  • 0 / son emas / manfiy (signed=False) -> INVALID.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from html import escape
from typing import Any, Awaitable, Callable, Dict, Optional, Tuple

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from app.keyboards.callbacks import MoneyCb
from app.utils.formatting import format_uzs

logger = logging.getLogger(__name__)

OK, ASK, INVALID = "ok", "ask", "invalid"
MIN_FULL = 10_000
_THOUSAND = {"k", "к", "ming", "минг", "минг.", "тыс", "тыс.", "тысяч", "м", "m", "ming'"}
_MILLION = {"mln", "млн", "million", "миллион", "млн."}
_BILLION = {"mlrd", "млрд", "milliard", "миллиард"}
_CUR = r"(?:uzs|сум|сўм|so'?m|som|сумов)?"
_RE = re.compile(r"^(?P<num>\d[\d\s.,]*)\s*(?P<suf>[a-zа-яёўқғҳ'.]*?)\s*" + _CUR + r"$", re.I)


@dataclass(frozen=True)
class MoneyParse:
    status: str                  # ok | ask | invalid
    amount: Optional[int]        # ok: yakuniy; ask: kiritilgan xom son; invalid: None
    raw: str = ""
    reason: str = ""             # invalid sababi: nan | zero | negative | big

    @property
    def options(self) -> Optional[Tuple[int, int]]:
        """ask uchun (x1000, o'zi)."""
        return (self.amount * 1000, self.amount) if self.status == ASK and self.amount else None


def _plain_int(num: str) -> Optional[int]:
    s = re.sub(r"\s+", "", num)
    if not s:
        return None
    if "," in s and "." in s:
        dec = "." if s.rfind(".") > s.rfind(",") else ","
        s = s.replace("," if dec == "." else ".", "").replace(dec, ".")
        return int(float(s) + 0.5)
    if re.fullmatch(r"\d{1,3}([.,]\d{3})+", s):
        return int(re.sub(r"[.,]", "", s))
    if re.fullmatch(r"\d+[.,]\d+", s):
        return int(float(s.replace(",", ".")) + 0.5)
    return int(re.sub(r"[.,]", "", s)) if re.sub(r"[.,]", "", s).isdigit() else None


def _decimal(num: str) -> Optional[float]:
    s = re.sub(r"\s+", "", num).replace(",", ".")
    if s.count(".") > 1:
        s = s.replace(".", "")
    try:
        return float(s)
    except ValueError:
        return None


# 🎙 Og'zaki summalar: «3 mln 200 ming», «yarim million», «bir yarim mln», «uch yuz ellik ming», «полтора млн»
_APOS = str.maketrans({"‘": "'", "’": "'", "`": "'", "ʻ": "'", "ʼ": "'"})
_WORD_NUM = {
    "bir": 1, "ikki": 2, "uch": 3, "to'rt": 4, "tort": 4, "besh": 5, "olti": 6, "yetti": 7, "sakkiz": 8,
    "to'qqiz": 9, "toqqiz": 9, "o'n": 10, "on": 10, "yigirma": 20, "o'ttiz": 30, "ottiz": 30, "qirq": 40,
    "ellik": 50, "oltmish": 60, "yetmish": 70, "sakson": 80, "to'qson": 90, "toqson": 90,
    "бир": 1, "икки": 2, "уч": 3, "тўрт": 4, "беш": 5, "олти": 6, "етти": 7, "саккиз": 8, "тўққиз": 9,
    "ўн": 10, "йигирма": 20, "ўттиз": 30, "қирқ": 40, "эллик": 50, "олтмиш": 60, "етмиш": 70, "саксон": 80,
    "тўқсон": 90,
}
_HUNDRED = {"yuz", "юз", "сто"}
_HALF = {"yarim", "ярим", "пол"}
_UNIT_WORDS = (r"mlrd|млрд|milliard\w*|миллиард\w*|mln|млн|million\w*|миллион\w*|ming|минг|тыс\w*|k|к")
_SEG = re.compile(r"(\d+(?:[.,]\d+)?)\s*(" + _UNIT_WORDS + r")\.?(?=\s|$)", re.I)


def _unit_mult(word: str) -> int:
    w = word.lower().rstrip(".")
    if w.startswith(("mlrd", "млрд", "milliard", "миллиард")):
        return 1_000_000_000
    if w.startswith(("mln", "млн", "million", "миллион")):
        return 1_000_000
    return 1000


def _words_to_digits(s: str) -> str:
    """«uch yuz ellik ming» -> «350 ming»; «bir yarim mln» -> «1.5 mln»; «yarim million» -> «0.5 million»."""
    s = s.lower().translate(_APOS)
    s = re.sub(r"\bполтор\w*", "1.5", s)
    s = re.sub(r"\bпол\s*(миллион\w*|млн)", r"0.5 \1", s)
    out, num, used = [], 0, False
    for tok in s.split():
        if tok in _WORD_NUM:
            num += _WORD_NUM[tok]
            used = True
        elif tok in _HUNDRED:
            num = (num or 1) * 100
            used = True
        else:
            if used:
                out.append(str(num))
                num, used = 0, False
            out.append(tok)
    if used:
        out.append(str(num))
    s = " ".join(out)
    s = re.sub(r"(\d+)\s+(?:yarim|ярим)\b", lambda m: str(int(m.group(1))) + ".5", s)
    s = re.sub(r"(?<![\d.])\b(?:yarim|ярим)\b", "0.5", s)
    return s


def _compound(s: str) -> Optional[int]:
    """Bir nechta «son + birlik» bo'lagi: «3 mln 200 ming» = 3 200 000; «2 mln 500» = 2 500 000."""
    segs = list(_SEG.finditer(s))
    if not segs:
        return None
    total, last_mult = 0.0, 1
    for m in segs:
        v = float(m.group(1).replace(",", "."))
        last_mult = _unit_mult(m.group(2))
        total += v * last_mult
    rest = re.sub(r"(uzs|сум|сўм|so'?m|som|сумов)", "", _SEG.sub(" ", s)).strip(" ,.")
    if rest:
        if not re.fullmatch(r"\d{1,3}", rest) or last_mult < 1000:
            return None
        total += int(rest) * (last_mult // 1000)        # «2 mln 500» -> 500 ming
    return int(round(total)) if total > 0 else None


def parse_uzs(text: Any, signed: bool = False) -> MoneyParse:
    raw = str(text if text is not None else "").strip()
    s = raw.replace("\u2212", "-").replace("\u2013", "-").replace("\u2014", "-").replace("\xa0", " ")
    sign = 1
    if s[:1] in "+-" and s[:1]:
        if not signed:
            return MoneyParse(INVALID, None, raw, "negative" if s[0] == "-" else "nan")
        sign = -1 if s[0] == "-" else 1
        s = s[1:].strip()
    if re.search(r"[^\W\d_]{2,}", s) and not _RE.match(s.lower()):
        spoken = _words_to_digits(s)
        whole = _compound(spoken)
        if whole is not None:
            return MoneyParse(OK, sign * whole, raw) if whole <= 10**13 else MoneyParse(INVALID, None, raw, "big")
        s = spoken
    m = _RE.match(s.lower())
    if not m:
        return MoneyParse(INVALID, None, raw, "nan")
    suf = m.group("suf").strip(".'") if m.group("suf") else ""
    mult = 1
    if suf:
        if suf in _THOUSAND or suf.rstrip(".") in _THOUSAND:
            mult = 1000
        elif suf in _MILLION or suf.rstrip(".") in _MILLION:
            mult = 1_000_000
        elif suf in _BILLION:
            mult = 1_000_000_000
        elif suf in ("uzs", "сум", "сўм", "som", "so'm", "som'", "сумов", "sum"):
            mult = 1
        else:
            whole = _compound(_words_to_digits(s))      # «2 миллиона», «5 mingga»
            if whole is None or whole > 10**13:
                return MoneyParse(INVALID, None, raw, "nan")
            return MoneyParse(OK, sign * whole, raw)
    if mult > 1:
        v = _decimal(m.group("num"))
        if v is None:
            return MoneyParse(INVALID, None, raw, "nan")
        amount = int(round(v * mult))
        if amount <= 0:
            return MoneyParse(INVALID, None, raw, "zero")
        if amount > 10**13:
            return MoneyParse(INVALID, None, raw, "big")
        return MoneyParse(OK, sign * amount, raw)
    n = _plain_int(m.group("num"))
    if n is None:
        return MoneyParse(INVALID, None, raw, "nan")
    if n == 0:
        return MoneyParse(INVALID, None, raw, "zero")
    if n > 10**13:
        return MoneyParse(INVALID, None, raw, "big")
    if n >= MIN_FULL and n % 100 == 0:
        return MoneyParse(OK, sign * n, raw)
    if n < 100_000:
        return MoneyParse(ASK, sign * n, raw)          # 8, 450, 3480, 12345 ...
    return MoneyParse(OK, sign * n, raw)               # 123456 — aniq summa


def normalize_ai_amount(value: Any, signed: bool = False) -> MoneyParse:
    """AI chaqiruvlaridagi son/matn: raqam to'g'ridan-to'g'ri keladi (30000 / '30k' / 8)."""
    if isinstance(value, bool) or value is None:
        return MoneyParse(INVALID, None, str(value or ""), "nan")
    if isinstance(value, (int, float)):
        v = float(value)
        text = str(int(v)) if v.is_integer() else str(v).replace(".", ",")
        return parse_uzs(text, signed=signed)
    return parse_uzs(value, signed=signed)


# ---------------- 🌐 matnlar (uz / cyrl / ru) ----------------
_TXT = {
    "uz": {"q": "💵 Kiritilgan son: <b>{raw}</b> — oxiriga <b>000</b> qo‘shilsinmi?",
           "yes": "✅ Ha, {a}", "no": "🔹 Yo‘q, {a}", "back": "⬅️ Orqaga", "cancel": "❌ Bekor qilish",
           "retry": "✍️ Summani qaytadan kiriting.", "gone": "⌛ So‘rov eskirgan, qaytadan boshlang."},
    "cyrl": {"q": "💵 Киритилган сон: <b>{raw}</b> — охирига <b>000</b> қўшилсинми?",
             "yes": "✅ Ҳа, {a}", "no": "🔹 Йўқ, {a}", "back": "⬅️ Орқага", "cancel": "❌ Бекор қилиш",
             "retry": "✍️ Суммани қайтадан киритинг.", "gone": "⌛ Сўров эскирган, қайтадан бошланг."},
    "ru": {"q": "💵 Введено число: <b>{raw}</b> — добавить <b>000</b> в конец?",
           "yes": "✅ Да, {a}", "no": "🔹 Нет, {a}", "back": "⬅️ Назад", "cancel": "❌ Отмена",
           "retry": "✍️ Введите сумму заново.", "gone": "⌛ Запрос устарел, начните заново."},
}


def _lang(lang: Any) -> str:
    if isinstance(lang, dict):
        lang = lang.get("lang_code", "uz")
    return lang if lang in _TXT else "uz"


def confirm_text(lang: Any, raw: str) -> str:
    return _TXT[_lang(lang)]["q"].format(raw=escape(str(raw)[:30]))


def confirm_kb(lang: Any, amount: int) -> InlineKeyboardMarkup:
    x = _TXT[_lang(lang)]
    b = lambda text, a: InlineKeyboardButton(text=text, callback_data=MoneyCb(a=a).pack())  # noqa: E731
    return InlineKeyboardMarkup(inline_keyboard=[
        [b(x["yes"].format(a=format_uzs(amount * 1000)), "y")],
        [b(x["no"].format(a=format_uzs(amount)), "n")],
        [b(x["back"], "b"), b(x["cancel"], "c")],
    ])


# ---------------- 🔁 oqimni davom ettirish ----------------
Resume = Callable[..., Awaitable[None]]       # (message, t, state, amount, kw)
_RESUME: Dict[str, Resume] = {}
PENDING_KEY = "mi_pending"
_MEM: Dict[int, Dict[str, Any]] = {}


def pop_mem(uid: int) -> Optional[Dict[str, Any]]:
    return _MEM.pop(uid, None)


def register(flow: str, fn: Resume) -> None:
    _RESUME[flow] = fn


def resume_for(flow: str) -> Optional[Resume]:
    return _RESUME.get(flow)


async def ask(message: Any, t: Dict[str, str], state: Any, parsed: MoneyParse, flow: str,
              extra: Optional[Dict[str, Any]] = None, store: Any = None, uid: Optional[int] = None) -> None:
    """«000 qo'shilsinmi?» so'rovi: holat o'zgarmaydi, tanlov `MoneyCb` orqali `flow` ni davom ettiradi.
    FSM (`state`) yoki xotira (`store.set_money(uid, ...)`, do'kon oqimi) da saqlanadi."""
    data = {"flow": flow, "amount": int(parsed.amount or 0), "raw": parsed.raw, "extra": extra or {}}
    if state is not None:
        await state.update_data(**{PENDING_KEY: data})
    elif store is not None and uid is not None:
        store.set_money(uid, data)
    elif uid is not None:
        _MEM[uid] = data                       # AI (ovoz/matn): FSM ham, store ham yo'q
    await message.answer(confirm_text(t, parsed.raw), reply_markup=confirm_kb(t, int(parsed.amount or 0)))


async def take(message: Any, t: Dict[str, str], state: Any, flow: str, signed: bool = False,
               text: Optional[str] = None, extra: Optional[Dict[str, Any]] = None,
               store: Any = None, uid: Optional[int] = None) -> Tuple[bool, MoneyParse]:
    """Handlerning birinchi qatori. `(handled, parsed)`: handled=True — «000?» so'rovi yuborildi, handler
    to'xtaydi. Aks holda `parsed.amount` (ok) yoki None (invalid -> handler o'z xatosini ko'rsatadi)."""
    parsed = parse_uzs(message.text if text is None else text, signed=signed)
    if parsed.status == ASK:
        await ask(message, t, state, parsed, flow, extra, store=store, uid=uid)
        return True, parsed
    return False, parsed


def legacy_value(p: MoneyParse) -> Optional[float]:
    """Eski xato-matn yo'li uchun: ok -> son; manfiy -> -1; nol -> 0; boshqa -> None (son emas)."""
    if p.status == OK:
        return float(p.amount)
    return {"negative": -1.0, "zero": 0.0, "big": float(10**14)}.get(p.reason)
