"""🧮 Google Sheets formulalarini lokal hisoblash (jadvalda haqiqatan ishlatiladigan funksiyalar).

Qoldiq, o'rtacha narx, do'kon balansi varaqda formula bilan hisoblanadi. Yozuv SQLite nusxasiga tushishi bilan
ular shu yerda qayta hisoblanadi — Google javobini kutmasdan. Notanish funksiya — `Unsupported`: chaqiruvchi
Google oxirgi marta ko'rsatgan qiymatni qaytaradi (hech qachon taxmin qilinmaydi)."""
from __future__ import annotations

import re
from bisect import bisect_left, bisect_right
from functools import lru_cache
from typing import Any, Callable, Dict, List, Optional, Tuple


class Unsupported(Exception):
    """Formula yoki so'rov lokal bajarilmaydi."""


class Err(str):
    """#DIV/0!, #N/A, #REF! ..."""


NA, DIV, REF, VAL = Err("#N/A"), Err("#DIV/0!"), Err("#REF!"), Err("#VALUE!")

_SHEET = r"(?:'(?:[^']|'')+'|[\w.]+)!"
_TOKEN = re.compile(
    r'(?P<str>"(?:[^"]|"")*")'
    r"|(?P<tref>[^\W\d]\w*\[[^\]]*\])"
    rf"|(?P<range>(?:{_SHEET})?\$?[A-Z]{{1,3}}(?:\$?\d+)?:\$?[A-Z]{{1,3}}(?:\$?\d+)?(?![\w(]))"
    rf"|(?P<cell>(?:{_SHEET})?\$?[A-Z]{{1,3}}\$?\d+(?![\w(]))"
    r"|(?P<err>#(?:REF!|N/A|DIV/0!|VALUE!))"
    r"|(?P<num>\d+(?:\.\d+)?(?:[eE][+-]?\d+)?|\.\d+)"
    r"|(?P<name>[^\W\d][\w.]*)"
    r"|(?P<op><>|<=|>=|[-+*/^&=<>%(),;])"
    r"|(?P<ws>\s+)")
_CORNER = re.compile(r"(\$?)([A-Z]{1,3})(?:(\$?)(\d+))?$")


@lru_cache(maxsize=20000)
def tokens(formula: str) -> Tuple[Tuple[str, str], ...]:
    out, i, src = [], 1, formula
    while i < len(src):
        m = _TOKEN.match(src, i)
        if m is None:
            raise Unsupported(formula)
        out.append((m.lastgroup, m.group(0)))
        i = m.end()
    return tuple(out)


def col_index(letters: str) -> int:
    n = 0
    for ch in letters:
        n = n * 26 + ord(ch) - 64
    return n - 1


def col_name(c: int) -> str:
    out, n = "", c + 1
    while n:
        n, rem = divmod(n - 1, 26)
        out = chr(65 + rem) + out
    return out


def split_ref(text: str) -> Tuple[Optional[str], str, List[Tuple[str, str, str, Optional[int]]]]:
    """«'Приход 2026'!$D$2:D» -> (varaq nomi, xom prefiks, burchaklar [($, ustun, $, qator)])."""
    raw, body = "", text
    if "!" in text and not text.startswith("#"):
        k = text.rindex("!") + 1
        raw, body = text[:k], text[k:]
    title = raw[:-1] or None
    if title and title.startswith("'"):
        title = title[1:-1].replace("''", "'")
    parts = []
    for p in body.split(":"):
        m = _CORNER.match(p)
        parts.append((m[1], m[2], m[3] or "", int(m[4]) if m[4] else None))
    return title, raw, parts


def _join(raw: str, parts) -> str:
    return raw + ":".join(f"{a}{c}{b}{'' if r is None else r}" for a, c, b, r in parts)


def _rewrite(formula: str, fn: Callable[[str, str], str]) -> str:
    try:
        toks = tokens(formula)
    except Unsupported:
        return formula
    return "=" + "".join(fn(k, v) if k in ("cell", "range") else v for k, v in toks)


def moved(formula: str, dr: int, dc: int) -> str:
    """Nusxa-qo'yish qoidasi: nisbiy havolalar siljiydi, `$` li qismlar joyida."""
    def fn(_k: str, v: str) -> str:
        _t, raw, parts = split_ref(v)
        out = []
        for a, c, b, r in parts:
            if not a:
                n = col_index(c) + dc
                if n < 0:
                    return "#REF!"
                c = col_name(n)
            if r is not None and not b:
                r += dr
                if r < 1:
                    return "#REF!"
            out.append((a, c, b, r))
        return _join(raw, out)
    return _rewrite(formula, fn)


def shifted(formula: str, own: str, target: str, start: int, delta: int) -> str:
    """`target` varag'ida `start` (0 dan) joyiga qator qo'shildi (delta > 0) yoki o'chirildi (delta < 0)."""
    def fn(_k: str, v: str) -> str:
        t, raw, parts = split_ref(v)
        if (t or own).casefold() != target.casefold():
            return v
        if delta > 0:
            return _join(raw, [(a, c, b, r + delta if r is not None and r > start else r) for a, c, b, r in parts])
        n = -delta
        rows = [r for *_x, r in parts]

        def drop(r: Optional[int], end: bool) -> Optional[int]:
            if r is None or r <= start:
                return r
            if r > start + n:
                return r - n
            return start if end else start + 1
        if len(parts) == 1:
            if rows[0] is not None and start < rows[0] <= start + n:
                return "#REF!"
            new = [drop(rows[0], False)]
        else:
            new = [drop(rows[0], False), drop(rows[1], True)]
            if None not in new and new[0] > new[1]:
                return "#REF!"
        return _join(raw, [(a, c, b, r) for (a, c, b, _r), r in zip(parts, new)])
    return _rewrite(formula, fn)


# ---------------- sintaktik tahlil ----------------
@lru_cache(maxsize=20000)
def parse(formula: str):
    toks = [t for t in tokens(formula) if t[0] != "ws"]
    pos = 0

    def peek() -> Tuple[str, str]:
        return toks[pos] if pos < len(toks) else ("end", "")

    def take(v: Optional[str] = None) -> Tuple[str, str]:
        nonlocal pos
        t = peek()
        if v is not None and t[1] != v:
            raise Unsupported(formula)
        pos += 1
        return t

    def binary(ops, lower):
        def go():
            left = lower()
            while peek()[0] == "op" and peek()[1] in ops:
                op = take()[1]
                left = ("bin", op, left, lower())
            return left
        return go

    def atom():
        k, v = take()
        if k == "op" and v in "+-":
            node = unary_operand()
            return node if v == "+" else ("neg", node)
        if k == "op" and v == "(":
            node = compare()
            take(")")
            return node
        if k == "num":
            f = float(v)
            return ("lit", int(f) if f.is_integer() else f)
        if k == "str":
            return ("lit", v[1:-1].replace('""', '"'))
        if k == "err":
            return ("lit", Err(v))
        if k in ("cell", "range"):
            title, _raw, parts = split_ref(v)
            (_a, c0, _b, r0), (_a2, c1, _b2, r1) = parts[0], parts[-1]
            if k == "cell":
                return ("rng", title, r0 - 1, r0, col_index(c0), col_index(c0) + 1)
            return ("rng", title, (r0 or 1) - 1, r1, col_index(c0), col_index(c1) + 1)
        if k == "tref":
            name, col = v.split("[", 1)
            return ("tref", name, col[:-1])
        if k == "name":
            up = v.upper()
            if up in ("TRUE", "FALSE") and peek()[1] != "(":
                return ("lit", up == "TRUE")
            if up not in FUNCS or peek()[1] != "(":
                raise Unsupported(v)
            take("(")
            args: List[Any] = []
            if peek()[1] != ")":
                while True:
                    args.append(("lit", "") if peek()[1] in (",", ";", ")") else compare())
                    if peek()[1] not in (",", ";"):
                        break
                    take()
            take(")")
            return ("fn", up, args)
        raise Unsupported(formula)

    def unary_operand():
        return power()

    def postfix():
        node = atom()
        while peek()[1] == "%":
            take()
            node = ("bin", "/", node, ("lit", 100))
        return node

    power = binary(("^",), postfix)
    term = binary(("*", "/"), power)
    summ = binary(("+", "-"), term)
    concat = binary(("&",), summ)
    compare = binary(("=", "<>", "<", ">", "<=", ">="), concat)
    node = compare()
    if pos != len(toks):
        raise Unsupported(formula)
    return node


# ---------------- hisoblash ----------------
class Rng:
    __slots__ = ("tab", "r0", "r1", "c0", "c1")

    def __init__(self, tab, r0, r1, c0, c1):
        self.tab, self.r0, self.r1, self.c0, self.c1 = tab, r0, r1, c0, c1


def num(v: Any) -> Any:
    if isinstance(v, Err):
        return v
    if v is None or v == "":
        return 0
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, (int, float)):
        return v
    try:
        return float(str(v).replace(",", ""))
    except ValueError:
        return VAL


def _crit_key(v: Any) -> Any:
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return round(float(v), 9)
    s = str(v or "")
    try:
        return round(float(s), 9) if s and s[0] in "-.0123456789" else s.casefold()
    except ValueError:
        return s.casefold()


def _matcher(crit: Any) -> Tuple[str, Any]:
    """Shart: ("eq", kalit) | ("fn", funksiya)."""
    if isinstance(crit, str):
        m = re.match(r"(<>|<=|>=|=|<|>)(.*)$", crit, re.S)
        if m:
            op, rest = m[1], _crit_key(m[2])
            if op == "=":
                return "eq", rest
            if op == "<>":
                return "fn", lambda k: k != rest
            tests = {"<": lambda k: k < rest, ">": lambda k: k > rest, "<=": lambda k: k <= rest, ">=": lambda k: k >= rest}
            return "fn", lambda k: type(k) is type(rest) and tests[op](k)
        if "*" in crit or "?" in crit:
            rx, i, low = "", 0, crit.casefold()
            while i < len(low):
                ch = low[i]
                if ch == "~" and i + 1 < len(low):
                    i += 1
                    rx += re.escape(low[i])
                else:
                    rx += ".*" if ch == "*" else "." if ch == "?" else re.escape(ch)
                i += 1
            pat = re.compile(rx, re.S)
            return "fn", lambda k: isinstance(k, str) and pat.fullmatch(k) is not None
    return "eq", _crit_key(crit)


class Engine:
    """`book` — `LocalBook`: `sheet(title)`, `cell(tab, r, c)`, `table(name)`."""

    def __init__(self, book) -> None:
        self.book = book
        self.reset()

    def reset(self) -> None:
        self.memo: Dict[Tuple[int, int, int], Any] = {}
        self._index: Dict[Tuple[int, int], Dict[Any, List[int]]] = {}
        self._sums: Dict[Tuple[int, int, int], Dict[Any, Tuple[List[int], List[float]]]] = {}
        self._busy: set = set()

    def value(self, tab, r: int, c: int) -> Any:
        """Katakning hozirgi (formatlanmagan) qiymati."""
        f = tab.raw(r, c)
        if not (isinstance(f, str) and f.startswith("=")):
            return f
        key = (tab.id, r, c)
        if key in self.memo:
            return self.memo[key]
        if key in self._busy:
            return REF                                   # aylanma havola
        self._busy.add(key)
        try:
            if (tab.id, c) in self.book.distrust:
                raise Unsupported(f)
            v = self.scalar(self.ev(parse(f), tab, r), r)
            if isinstance(v, float) and v.is_integer() and abs(v) < 1e15:
                v = int(v)
        except Unsupported:
            v = tab.cached(r, c)
        except RecursionError:
            v = tab.cached(r, c)
        finally:
            self._busy.discard(key)
        self.memo[key] = v
        return v

    def scalar(self, v: Any, row: int) -> Any:
        if isinstance(v, Rng):
            if v.c1 - v.c0 != 1:
                return VAL
            if v.r1 is not None and v.r1 - v.r0 == 1:
                return self.value(v.tab, v.r0, v.c0)
            if row < v.r0 or (v.r1 is not None and row >= v.r1):
                return VAL
            return self.value(v.tab, row, v.c0)            # yashirin kesishma: shu qatordagi katak
        return "" if v is None else v

    def ev(self, n, tab, row: int) -> Any:
        k = n[0]
        if k == "lit":
            return n[1]
        if k == "rng":
            t = tab if n[1] is None else self.book.sheet(n[1])
            return REF if t is None else Rng(t, n[2], n[3], n[4], n[5])
        if k == "tref":
            hit = self.book.table_column(n[1], n[2])
            if hit is None:
                raise Unsupported(n[1])
            t, r0, r1, c = hit
            return Rng(t, r0, max(r1, row + 1) if t is tab else r1, c, c + 1)
        if k == "neg":
            v = num(self.scalar(self.ev(n[1], tab, row), row))
            return v if isinstance(v, Err) else -v
        if k == "bin":
            return self.binary(n[1], self.scalar(self.ev(n[2], tab, row), row), self.scalar(self.ev(n[3], tab, row), row))
        return FUNCS[n[1]](self, n[2], tab, row)

    def binary(self, op: str, a: Any, b: Any) -> Any:
        for x in (a, b):
            if isinstance(x, Err):
                return x
        if op == "&":
            return _text(a) + _text(b)
        if op in ("=", "<>", "<", ">", "<=", ">="):
            if a == "" and isinstance(b, (int, float)):
                a = 0
            if b == "" and isinstance(a, (int, float)):
                b = 0
            rank = lambda v: 2 if isinstance(v, bool) else 1 if isinstance(v, str) else 0  # noqa: E731
            x, y = ((rank(v), v.casefold() if isinstance(v, str) else v) for v in (a, b))
            return {"=": x == y, "<>": x != y, "<": x < y, ">": x > y, "<=": x <= y, ">=": x >= y}[op]
        a, b = num(a), num(b)
        for x in (a, b):
            if isinstance(x, Err):
                return x
        if op == "+":
            return a + b
        if op == "-":
            return a - b
        if op == "*":
            return a * b
        if op == "/":
            return DIV if b == 0 else a / b
        return a ** b

    # ---- oraliqlar ----
    def cells(self, g: Rng):
        end = len(g.tab.grid) if g.r1 is None else min(g.r1, len(g.tab.grid))
        for r in range(g.r0, end):
            for c in range(g.c0, g.c1):
                yield self.value(g.tab, r, c)

    def index(self, tab, c: int) -> Dict[Any, List[int]]:
        key = (tab.id, c)
        if key not in self._index:
            idx: Dict[Any, List[int]] = {}
            for r in range(len(tab.grid)):
                v = self.value(tab, r, c)
                if v not in ("", None):
                    idx.setdefault(_crit_key(v), []).append(r)
            self._index[key] = idx
        return self._index[key]

    def running(self, tab, sc: int, kc: int) -> Dict[Any, Tuple[List[int], List[float]]]:
        """Kalit bo'yicha to'plangan yig'indi: SUMIFS har qatorda butun ustunni qayta yurmaydi."""
        key = (tab.id, sc, kc)
        if key not in self._sums:
            out = {}
            for k, rows in self.index(tab, kc).items():
                acc, total = [0.0], 0.0
                for r in rows:
                    v = self.value(tab, r, sc)
                    if isinstance(v, (int, float)) and not isinstance(v, bool):
                        total += v
                    acc.append(total)
                out[k] = (rows, acc)
            self._sums[key] = out
        return self._sums[key]

    def rows_where(self, pairs: List[Tuple[Rng, Any]]) -> List[int]:
        hit: Optional[set] = None
        for g, crit in pairs:
            if not isinstance(g, Rng) or g.c1 - g.c0 != 1:
                raise Unsupported("criteria")
            kind, m = _matcher(crit)
            idx = self.index(g.tab, g.c0)
            rows = idx.get(m, []) if kind == "eq" else [r for k, rr in idx.items() if m(k) for r in rr]
            end = len(g.tab.grid) if g.r1 is None else g.r1
            got = {r - g.r0 for r in rows if g.r0 <= r < end}
            hit = got if hit is None else hit & got
        return sorted(hit or ())


def _text(v: Any) -> str:
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return "" if v is None else str(v)


def _truth(v: Any) -> Any:
    if isinstance(v, (Err, bool)):
        return v
    if v in ("", None):
        return False
    return v != 0 if isinstance(v, (int, float)) else VAL


def _pairs(e: Engine, args, tab, row):
    out = []
    for i in range(0, len(args) - 1, 2):
        crit = e.scalar(e.ev(args[i + 1], tab, row), row)
        out.append((e.ev(args[i], tab, row), crit))
    return out


def _sumifs(e: Engine, args, tab, row):
    g = e.ev(args[0], tab, row)
    pairs = _pairs(e, args[1:], tab, row)
    if not isinstance(g, Rng) or g.c1 - g.c0 != 1:
        raise Unsupported("SUMIFS")
    if len(pairs) == 1 and isinstance(pairs[0][0], Rng):
        k, m = _matcher(pairs[0][1])
        kg = pairs[0][0]
        if k == "eq" and kg.tab is g.tab and kg.r0 == g.r0 and kg.c1 - kg.c0 == 1:
            hit = e.running(g.tab, g.c0, kg.c0).get(m)
            if hit is None:
                return 0
            rows, acc = hit
            hi = len(rows) if g.r1 is None else bisect_right(rows, g.r1 - 1)
            return acc[hi] - acc[bisect_left(rows, g.r0)]
    return sum(v for v in _picked(e, g, pairs) if isinstance(v, (int, float)) and not isinstance(v, bool))


def _picked(e: Engine, g: Rng, pairs):
    return [e.value(g.tab, g.r0 + i, g.c0) for i in e.rows_where(pairs)]


def _numeric(e: Engine, args, tab, row) -> Any:
    out = []
    for a in args:
        v = e.ev(a, tab, row)
        if isinstance(v, Rng):
            for x in e.cells(v):
                if isinstance(x, Err):
                    return x
                if isinstance(x, (int, float)) and not isinstance(x, bool):
                    out.append(x)
        else:
            x = num(v)
            if isinstance(x, Err):
                return x
            out.append(x)
    return out


def _agg(fn):
    def go(e, args, tab, row):
        vals = _numeric(e, args, tab, row)
        return vals if isinstance(vals, Err) else fn(vals)
    return go


def _extreme(fn):
    def go(e, args, tab, row):
        g = e.ev(args[0], tab, row)
        if not isinstance(g, Rng):
            raise Unsupported("MAXIFS")
        vals = [v for v in _picked(e, g, _pairs(e, args[1:], tab, row))
                if isinstance(v, (int, float)) and not isinstance(v, bool)]
        return fn(vals) if vals else 0
    return go


def _if(e, args, tab, row):
    c = _truth(e.scalar(e.ev(args[0], tab, row), row))
    if isinstance(c, Err):
        return c
    if c:
        return e.scalar(e.ev(args[1], tab, row), row)
    return e.scalar(e.ev(args[2], tab, row), row) if len(args) > 2 else False


def _iferror(e, args, tab, row):
    v = e.scalar(e.ev(args[0], tab, row), row)
    if isinstance(v, Err):
        return e.scalar(e.ev(args[1], tab, row), row) if len(args) > 1 else ""
    return v


def _round(e, args, tab, row):
    v = num(e.scalar(e.ev(args[0], tab, row), row))
    d = num(e.scalar(e.ev(args[1], tab, row), row)) if len(args) > 1 else 0
    if isinstance(v, Err) or isinstance(d, Err):
        return v if isinstance(v, Err) else d
    q = 10 ** int(d)
    x = abs(v) * q
    n = int(x + 0.5 + 1e-9 * max(1.0, x) * 1e-3)            # yarmi — noldan uzoqqa (Sheets qoidasi)
    out = n / q if d > 0 else n / q if d < 0 else n
    return -out if v < 0 else out


def _match(e, args, tab, row):
    want = e.scalar(e.ev(args[0], tab, row), row)
    g = e.ev(args[1], tab, row)
    mode = num(e.scalar(e.ev(args[2], tab, row), row)) if len(args) > 2 else 1
    if mode != 0 or not isinstance(g, Rng) or g.c1 - g.c0 != 1:
        raise Unsupported("MATCH")
    if isinstance(want, Err):
        return want
    if want == "":
        return NA
    rows = e.rows_where([(g, want)])
    return rows[0] + 1 if rows else NA


def _index(e, args, tab, row):
    g = e.ev(args[0], tab, row)
    r = num(e.scalar(e.ev(args[1], tab, row), row))
    c = num(e.scalar(e.ev(args[2], tab, row), row)) if len(args) > 2 else 1
    for x in (g, r, c):
        if isinstance(x, Err):
            return x
    if not isinstance(g, Rng) or r < 1 or c < 1:
        raise Unsupported("INDEX")
    return e.value(g.tab, g.r0 + int(r) - 1, g.c0 + int(c) - 1)


def _vlookup(e, args, tab, row):
    want = e.scalar(e.ev(args[0], tab, row), row)
    g = e.ev(args[1], tab, row)
    c = num(e.scalar(e.ev(args[2], tab, row), row))
    exact = _truth(e.scalar(e.ev(args[3], tab, row), row)) if len(args) > 3 else True
    if exact or not isinstance(g, Rng):
        raise Unsupported("VLOOKUP")
    rows = e.rows_where([(Rng(g.tab, g.r0, g.r1, g.c0, g.c0 + 1), want)])
    return e.value(g.tab, g.r0 + rows[0], g.c0 + int(c) - 1) if rows else NA


def _logic(all_: bool):
    def go(e, args, tab, row):
        vals = [_truth(e.scalar(e.ev(a, tab, row), row)) for a in args]
        bad = next((v for v in vals if isinstance(v, Err)), None)
        return bad if bad is not None else (all(vals) if all_ else any(vals))
    return go


def _one(fn):
    return lambda e, args, tab, row: fn(e.scalar(e.ev(args[0], tab, row), row))


def _abs(v):
    n = num(v)
    return n if isinstance(n, Err) else abs(n)


def _not(v):
    t = _truth(v)
    return t if isinstance(t, Err) else not t


def _counta(e, args, tab, row):
    n = 0
    for a in args:
        v = e.ev(a, tab, row)
        n += sum(1 for x in e.cells(v) if x not in ("", None)) if isinstance(v, Rng) else 1
    return n


def _sumif(e, args, tab, row):
    return _sumifs(e, [args[2] if len(args) > 2 else args[0], args[0], args[1]], tab, row)


FUNCS: Dict[str, Callable[..., Any]] = {
    "SUM": _agg(sum), "MAX": _agg(lambda v: max(v) if v else 0), "MIN": _agg(lambda v: min(v) if v else 0),
    "COUNT": _agg(len), "AVERAGE": _agg(lambda v: sum(v) / len(v) if v else DIV), "COUNTA": _counta,
    "SUMIFS": _sumifs, "SUMIF": _sumif, "MAXIFS": _extreme(max), "MINIFS": _extreme(min),
    "COUNTIFS": lambda e, a, t, r: len(e.rows_where(_pairs(e, a, t, r))),
    "COUNTIF": lambda e, a, t, r: len(e.rows_where(_pairs(e, a, t, r))),
    "IF": _if, "IFERROR": _iferror, "ROUND": _round, "MATCH": _match, "INDEX": _index, "VLOOKUP": _vlookup,
    "AND": _logic(True), "OR": _logic(False), "NOT": _one(_not), "ABS": _one(_abs),
    "ISNUMBER": _one(lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)),
    "ISBLANK": _one(lambda v: v == ""),
}
