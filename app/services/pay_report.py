"""📊 To'lov hisoboti: davr × to'lov turi (naqd / karta / qarzga) × kim (З-З-М, Асил, o'zi qo'shganlar).

Manba — faqat SQLite (Google ga so'rov yo'q), model raqam va to'lov turini HECH QACHON o'zi aytmaydi:
• 📌 Qarzga — `supplier_debts` xaridlari («Приход» dagi «Долг #N» qatorlari tovar nomini beradi), «kim» = «Кому долг»;
• 💵 Naqdga / 💳 Kartaga — «Приход» nusxasidagi «Do'kon · Naqd · Асил» izohli qatorlar, «kim» = pulni bergan;
• ❔ belgisiz kirim — shu kungi qarzga ham mos kelmasa; ➖ chiqim — «Расход» qatorlari (to'lovsiz);
• 💸 qarz to'lovlari alohida ko'rsatiladi (jamiga qo'shilmaydi — xarid ikki marta sanalmaydi)."""
from __future__ import annotations

import calendar
import re
from dataclasses import dataclass, field
from datetime import date
from html import escape as _escape
from typing import Any, Dict, List, Optional, Sequence, Tuple

from app.services import payment_actors as PA
from app.services.search import normalize
from app.utils.formatting import format_qty, format_uzs
from app.utils.periods import TF_SEASONAL, season_bounds, shifted_range

METHODS = ("all", "naqd", "karta", "qarz")
TOP = 8                                                    # kartadagi yozuvlar / do'konlar soni
FULL = 20                                                  # shuncha yozuvgacha — hammasi ko'rsatiladi
_NAQD = ("naqd", "нақд", "наличные")
_KARTA = ("karta", "карта")
_SUFFIXES = ("", "ga", "ka", "qa", "ni", "dan", "ning", "niki", "da", "gacha")


def escape(value: str) -> str:
    return _escape(value, quote=False)


def actor_key(name: Any) -> str:
    """«З-З-М» == «ZZM» == «ззм»; «Асил» == «Asil»."""
    return re.sub(r"(.)\1+", r"\1", re.sub(r"[^a-z0-9]", "", normalize(str(name or ""))))


# ---------------- davrlar ----------------
def period_bounds(code: str, today: date, start: Optional[date] = None, end: Optional[date] = None
                  ) -> Tuple[date, date]:
    """d bugun, m shu oy, l o'tgan oy, y shu yil, q1..q4 chorak, s0..s3 mavsum, r — berilgan oraliq."""
    if code == "r" and start and end:
        return (start, end) if start <= end else (end, start)
    if code == "d":
        return today, today
    if code == "l":
        y, m = (today.year - 1, 12) if today.month == 1 else (today.year, today.month - 1)
        return date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1])
    if code == "y":
        return date(today.year, 1, 1), today
    if code[:1] == "q" and code[1:] in ("1", "2", "3", "4"):
        first = (int(code[1]) - 1) * 3 + 1
        y = today.year if date(today.year, first, 1) <= today else today.year - 1
        return date(y, first, 1), min(date(y, first + 2, calendar.monthrange(y, first + 2)[1]), today)
    if code[:1] == "s" and code[1:] in ("0", "1", "2", "3"):
        r = shifted_range(TF_SEASONAL, today, int(code[1]))
        return r.start, r.end
    return today.replace(day=1), today                    # "m" va noma'lum


def period_code(start: date, end: date, today: date) -> str:
    """Matndagi davr tayyor tugmaga teng bo'lsa — o'sha tugma belgilanadi."""
    for code in ("d", "m", "l", "y"):
        if period_bounds(code, today) == (start, end):
            return code
    return "r"


# ---------------- matn / ovoz so'rovi ----------------
_M_NAQD = re.compile(r"\b(?:naqd\w*|нақд\w*|наличн\w*|налом)\b")
_M_KARTA = re.compile(r"\b(?:karta(?:ga|dan|da|ni|li|lar\w*)?|карта(?:га|дан|да|ни|лар\w*)?|картой|карте|карту|карты)\b")
_M_QARZ = re.compile(r"\b(?:qarzga|қарзга|nasiya\w*|насия\w*)\b|\bв долг\b")
_DEBT_WORD = re.compile(r"\b(?:qarz\w*|қарз\w*|долг\w*)")
_SHOW = re.compile(r"ko'?rsat|кўрсат|покажи|hisobot|ҳисобот|отч[её]т|ro'?yxat|рўйхат|список")
_ASK = re.compile(r"olinganlar|олинганлар|(?:olingan|olgan)\s+(?:narsa|tovar|mahsulot)|(?:олинган|олган)\s+(?:нарса|товар)"
                  r"|to'lovlar|тўловлар|to'lovi\b|платеж|narsalar|нарсалар|qarzlar|қарзлар|долги|qancha|қанча|сколько"
                  r"|nimalar|нималар|\bjami\b|\bжами\b")
_BOUGHT = re.compile(r"olinganlar|олинганлар|(?:olingan|olgan)\s+(?:narsa|tovar|mahsulot)|(?:олинган|олган)\s+(?:нарса|товар)"
                     r"|to'lovlar|тўловлар|to'lovi\b|xarid\w*|харид\w*|платеж|покупк|оплат")
_OTHER_TOPIC = re.compile(r"maosh|маош|oyligi\b|ойлиги\b|ish\s*haq|иш\s*ҳақ|davomat|давомат|зарплат|оклад|"
                          r"qoldi\b|qoldiq|қолди\b|қолдиқ|остат")          # maosh / davomat / qoldiq — boshqa mavzu
_ENTRY = re.compile(r"\bkeldi\b|келди|to'ladim|тўладим|to'landi|оплатил|yopildi|yopilsin|o'?chir|ўчир|удал|tuzat|"
                    r"o'?zgartir|тузат|ўзгартир|исправ|измени")
_KIRIM = re.compile(r"\b(?:kirim\w*|кирим\w*|keldi|келди|kelgan\w*|келган\w*|olindi|олинди|olingan\w*|олинган\w*|"
                    r"olgan\w*|олган\w*|xarid\w*|харид\w*|sotib|сотиб|приход\w*|пришл\w*|приш[её]л|купл\w*|купил\w*|"
                    r"закуп\w*|поступ\w*)\b")
# «29-dekabr kirim», «приход за 29 декабря» — davr + ot: o'zi savol
_LIST_NOUN = re.compile(r"\b(?:kirim|kirimi|kirimlari|кирим|кирими|киримлари|приход|прихода|chiqim|chiqimi|chiqimlari|"
                        r"чиқим|чиқими|чиқимлари|расход)\b")
_CHIQIM = re.compile(r"\b(?:chiqim\w*|чиқим\w*|расход|расхода)\b")
_YES_NO = re.compile(r"(?:olingan|olgan|to'langan|kelgan|qilingan|yozilgan|bo'lgan|keldi|олинган|олган|тўланган|келган|"
                     r"қилинган|ёзилган|келди)(?:mi|midi|mikan|ми|миди|микан)\b|\bли\b")
_LIST_WORD = re.compile(r"\?|\bnima\w*|\bнима\w*|qaysi|қайси|\bчто\b|\bкакие\b|\bкакой\b|kirimlar|киримлар|"
                        r"chiqimlar|чиқимлар|приходы|xaridlar|харидлар|покупки")
_REFERS_BACK = re.compile(r"\b(?:ular\w*|bular\w*|shular\w*|o'sha\w*|улар\w*|булар\w*|шулар\w*|ўша\w*|они|их)\b")
_EXPENSE = re.compile(r"oziq|ovqat|озиқ|овқат|xarajat|харажат|benzin|бензин|питани|расходы|расходов|затрат|foyda|фойда|"
                      r"tahlil|таҳлил|maslahat|маслаҳат|solishtir|солиштир|nisbatan|нисбатан")
_AMOUNT = re.compile(r"\d[\d ]*\s*(?:mln|млн|million\w*|ming|минг|тыс\w*|so'm|сўм|сум\w*|uzs)\b|\b\d{3} \d{3}\b|"
                     r"\b(?!20\d\d\b)\d{4,}\b")
_QTY = re.compile(r"\b\d+(?:[.,]\d+)?\s*(?:ta|dona|kg|metr|komplekt|juft|rulon|list|litr|та|дона|кг|шт)\b")


def _norm(text: str) -> str:
    s = str(text or "").casefold().replace("ё", "е")
    for ch in "‘’ʻʼ`´":
        s = s.replace(ch, "'")
    return " ".join(s.split())


def find_actor(text: str, actors: Sequence[str]) -> str:
    """Matnda aytilgan shaxs («Asilga», «ZZM») -> ro'yxatdagi nom; yo'q — ''."""
    known = {actor_key(a): a for a in actors if len(actor_key(a)) >= 2}
    tokens = re.findall(r"\w+(?:[-']\w+)*", _norm(text))
    for size in (3, 2, 1):
        for i in range(len(tokens) - size + 1):
            k = actor_key(" ".join(tokens[i:i + size]))
            for key, name in known.items():
                if k.startswith(key) and k[len(key):] in _SUFFIXES:
                    return name
    return ""


def parse_query(text: str, today: date, actors: Sequence[str] = PA.DEFAULTS[PA.PAYER]) -> Optional[Dict[str, str]]:
    """«29-dekabr kirimlarini ko'rsat», «29-dekabr naqdga olinganmi?», «Asilga yozilgan qarzlar» -> {p, s, e, m, a, q};
    hisobot so'rovi emas (yozuv, qarz qoldig'i, xarajat, maosh ...) — None."""
    from app.services.period_query import parse_period
    s = _norm(text)
    if not s or len(s.split()) > 14 or _OTHER_TOPIC.search(s) or _EXPENSE.search(s):
        return None
    show, yes_no = bool(_SHOW.search(s)), bool(_YES_NO.search(s))
    entry = _ENTRY.search(s)
    if entry and not (entry.group(0) in ("keldi", "келди") and (show or yes_no or _LIST_WORD.search(s))):
        return None
    period = parse_period(s, today)
    if period is None and _REFERS_BACK.search(s):
        return None                                          # «ular naqdga olinganmi?» — sanani suhbatdan model oladi
    kirim, chiqim = bool(_KIRIM.search(s)), bool(_CHIQIM.search(s))
    asked = (show or yes_no or bool(_ASK.search(s)) or bool((kirim or chiqim or period) and _LIST_WORD.search(s))
             or bool(period and _LIST_NOUN.search(s)))
    if not asked or (not (show or yes_no) and (_QTY.search(s) or _AMOUNT.search(s))):
        return None                                          # miqdor / summa bor — bu yozuv, hisobot emas
    actor = find_actor(s, actors)
    found = [m for m, rx in (("naqd", _M_NAQD), ("karta", _M_KARTA), ("qarz", _M_QARZ)) if rx.search(s)]
    if not found and actor and _DEBT_WORD.search(s):
        found = ["qarz"]
    if chiqim:
        if kirim or found or period is None:                 # «nima keldi, nima ketdi» — harakat hisoboti (model)
            return None
        method = "chiqim"
    else:
        if not found and not (actor and _BOUGHT.search(s)) and not (period and kirim):
            return None                                      # faqat ism yoki faqat sana — yetarli emas
        method = found[0] if len(found) == 1 else "all"
    start, end = (period.start, period.end) if period else period_bounds("y", today)
    return {"p": period_code(start, end, today), "s": start.isoformat(), "e": end.isoformat(),
            "m": method, "a": actor_key(actor), "q": s, "u": "1"}       # u — belgisiz kirimlar ham ko'rinsin


def mentions_store(text: str, stores: Sequence[str]) -> bool:
    """Matnda aniq do'kon nomi bor — bu do'kon hisoboti (model / do'kon hisob varaqasi)."""
    keys = [k for k in (actor_key(x) for x in stores) if len(k) >= 3]
    tokens = [actor_key(w) for w in re.findall(r"\w+(?:[-']\w+)*", _norm(text))]
    return any(w.startswith(k) and w[len(k):] in _SUFFIXES for w in tokens for k in keys)


# ---------------- ma'lumot ----------------
@dataclass
class Line:
    day: date
    method: str                     # naqd | karta | qarz
    actor: str
    store: str
    item: str
    amount: float
    name: str = ""                  # tovar nom(lar)i — «naqdga emas, QARZGA» javobi uchun
    arrived: float = 0.0            # «Приход» dagi summa qarz jurnalidagidan farq qilsa — ikkalasi ham aytiladi


@dataclass
class Report:
    start: date
    end: date
    method: str
    actor: str                                              # actor_key yoki ''
    actor_name: str = ""
    lines: List[Line] = field(default_factory=list)
    repaid: float = 0.0
    repaid_count: int = 0
    unpriced: int = 0
    others: List[Line] = field(default_factory=list)         # shu davrda BOSHQA to'lov turida olinganlar

    @property
    def total(self) -> float:
        return sum(x.amount for x in self.lines)

    def group(self, attr: str) -> List[Tuple[str, int, float]]:
        out: Dict[str, List[float]] = {}
        for x in self.lines:
            row = out.setdefault(getattr(x, attr), [0, 0.0])
            row[0] += 1
            row[1] += x.amount
        return sorted(((k, int(n), v) for k, (n, v) in out.items()), key=lambda r: -r[2])


def payment_of(party: Any) -> Optional[Tuple[str, str, str]]:
    """«Мобах · Karta · Асил» -> ("karta", "Асил", "Мобах"); qarzga bog'langan / belgisiz qator — None."""
    parts = [p.strip() for p in str(party or "").split(" · ")]
    if any(p.startswith("Долг #") for p in parts):
        return None                                         # supplier_debts da sanaladi
    for i, p in enumerate(parts):
        k = p.casefold()
        method = "naqd" if k in _NAQD else "karta" if k in _KARTA else ""
        if method:
            return method, " · ".join(parts[i + 1:]), " · ".join(parts[:i])
    return None


async def actor_names(debts: Any) -> List[str]:
    """Tugmalardagi shaxslar: standart + saqlangan («➕ Yangi») + qarz daftarida uchraganlar."""
    db = getattr(debts, "_db", None)
    names = await PA.names(db, PA.PAYER) + await PA.names(db, PA.DEBTOR)
    if debts is not None:
        await debts.ensure()
        rows = await db.fetchall("SELECT DISTINCT party FROM supplier_debts WHERE party IS NOT NULL AND party != ''")
        names += sorted(r["party"] for r in rows)
    out: Dict[str, str] = {}
    for n in names:
        out.setdefault(actor_key(n), n)
    out.pop("", None)
    return list(out.values())


async def _flow(warehouse: Any, kind: str, start: date, end: date) -> List[Any]:
    """«Приход» / «Расход» qatorlari — SQLite nusxasidan (solishtirish / Google so'rovisiz)."""
    if warehouse is None:
        return []
    out: List[Any] = []
    base = getattr(warehouse, "inflow_base" if kind == "in" else "outflow_base", None)
    titles = {warehouse.year_title(base, y) for y in range(start.year, end.year + 1)} if base else {None}
    for title in sorted(titles, key=str):
        out += await warehouse._sheets.run(warehouse._entries_sync, kind, title)
    return [x for x in out if x.day is not None and start <= x.day <= end]


def _goods(x: Any) -> str:
    return f"{x.name} — {format_qty(x.qty)} {x.unit or ''}".strip()


def _store_key(value: Any) -> str:
    from app.services.store_resolver import store_key
    return store_key(str(value or ""))


def narrow(lines: List[Line], text: str) -> List[Line]:
    """Matnda tovar nomi aytilgan bo'lsa («salazka ... naqdga olinganmi») — faqat o'sha qatorlar; aks holda hammasi."""
    words = normalize(text or "").split()
    if not words:
        return lines
    hits: List[Tuple[int, Line]] = []
    for x in lines:
        for name in (x.name or x.item).split(", "):
            tokens = normalize(name).split()
            head = next((w for w in tokens if len(w) >= 4 and w.isalpha()), "")
            if head and any(w.startswith(head[:max(4, len(head) - 1)]) for w in words):
                hits.append((sum(w.isdigit() and w in words for w in tokens), x))
                break
    if not hits:
        return lines
    best = max(n for n, _x in hits)                          # «Salazka 50» — 45 emas
    return [x for n, x in hits if n == best]


async def collect(debts: Any, warehouse: Any, start: date, end: date, method: str = "all", actor: str = "",
                  actors: Optional[Sequence[str]] = None, text: str = "", store: str = "",
                  unmarked: bool = False) -> Report:
    from app.services.warehouse import ADJ_IN_NOTE, ADJ_OUT_NOTE, is_no_store, party_debt_id, party_store
    actors = list(actors) if actors is not None else await actor_names(debts)
    names = {actor_key(a): a for a in actors}

    def who(raw: Any) -> str:
        return names.get(actor_key(raw), str(raw or "").strip())

    method = method if method in METHODS or method == "chiqim" else "all"
    rep = Report(start, end, method, actor, names.get(actor, ""))
    if method == "chiqim":
        rep.lines = sorted((Line(x.day, "chiqim", "", x.party or "—", _goods(x), 0.0, x.name)
                            for x in await _flow(warehouse, "out", start, end) if x.party != ADJ_OUT_NOTE),
                           key=lambda r: (r.day, r.store, r.item))
        rep.lines = narrow(rep.lines, text)
        return rep
    inflows = [x for x in await _flow(warehouse, "in", start, end) if x.party != ADJ_IN_NOTE]
    linked: Dict[int, List[Any]] = {}
    for x in inflows:
        if party_debt_id(x.party) is not None:
            linked.setdefault(party_debt_id(x.party), []).append(x)
    found: List[Line] = []
    bought: List[Any] = []
    if debts is not None:
        await debts.ensure()
        rows = await debts._db.fetchall("SELECT * FROM supplier_debts WHERE day BETWEEN ? AND ? ORDER BY day, id",
                                        (start.isoformat(), end.isoformat()))
        for e in (debts._entry(r) for r in rows):
            if e.purchase > 0:
                bought.append(e)
                goods = linked.get(e.id) or []
                totals = [float(x.total or (x.qty or 0) * (x.price or 0)) for x in goods]
                differs = bool(goods) and all(totals) and abs(sum(totals) - e.purchase) > 0.5
                found.append(Line(date.fromisoformat(e.day), "qarz", who(e.party), e.store,
                                  ", ".join(map(_goods, goods)) or e.description, e.purchase,
                                  ", ".join(x.name for x in goods) or str(e.description or "").split(" — ")[0],
                                  sum(totals) if differs else 0.0))
            elif method == "all" and not actor and e.paid > 0:
                rep.repaid += e.paid
                rep.repaid_count += 1
    ids = {e.id for e in bought}
    for x in inflows:
        amount = float(x.total or (x.qty or 0) * (x.price or 0))
        debt_id = party_debt_id(x.party)
        if debt_id is not None:
            if debt_id not in ids:                            # qarz yozuvi boshqa sanada / qo'lda o'chirilgan
                found.append(Line(x.day, "qarz", "", party_store(x.party), _goods(x), amount, x.name))
            continue
        paid = payment_of(x.party)
        if paid is None:                                      # belgisiz: shu kungi shu do'kon qarzi bo'lsa — o'sha
            if not unmarked:                                  # tugmali pul hisobotida belgisiz kirim sanalmaydi
                continue
            shop = "" if is_no_store(x.party) else party_store(x.party)
            if any(e.day == x.day.isoformat() and (normalize(x.name) in normalize(e.description or "")
                   or shop and _store_key(e.store) == _store_key(shop) and abs(e.purchase - amount) <= 0.5)
                   for e in bought):
                continue
            found.append(Line(x.day, "none", "", shop, _goods(x), amount, x.name))
            continue
        found.append(Line(x.day, paid[0], who(paid[1]), "" if is_no_store(paid[2]) else paid[2], _goods(x), amount,
                          x.name))
    if store:
        found = [x for x in found if _store_key(x.store) == _store_key(store)]
    if actor:
        found = [x for x in found if actor_key(x.actor) == actor]
    found = sorted(narrow(found, text), key=lambda r: (r.day, r.method, r.store, r.item))
    if method == "all":
        rep.lines = found
    else:
        rep.lines = [x for x in found if x.method == method]
        rep.others = [x for x in found if x.method != method]
    rep.unpriced = sum(1 for x in rep.lines if not x.amount)
    return rep


# ---------------- ko'rinish ----------------
def _d(day: date) -> str:
    return day.strftime("%d.%m.%Y")


def period_text(rep: Report) -> str:
    return _d(rep.start) if rep.start == rep.end else f"{_d(rep.start)} – {_d(rep.end)}"


def day_text(t: Dict[str, str], day: date, today_year: int) -> str:
    out = t["pr_day"].format(d=day.day, month=t["pr_months"].split("|")[day.month - 1])
    return out if day.year == today_year else f"{out} {day.year}"


def _row(t: Dict[str, str], x: Line) -> str:
    tail = ", ".join(v for v in (x.store, x.actor) if v)
    return (f"• {t[f'pr_tag_{x.method}']} · {x.day.strftime('%d.%m')} · {escape((x.item or '—')[:80])} — "
            f"{format_uzs(x.amount)}" + (f" ({escape(tail)})" if tail else "") + _differs(t, x))


def _differs(t: Dict[str, str], x: Line) -> str:
    return t["pr_differs"].format(amount=format_uzs(x.arrived)) if x.arrived else ""


def answer(t: Dict[str, str], rep: Report) -> List[str]:
    """«Naqdga olinganmi?» — yo'q bo'lsa: «29-dekabr kuni «X» naqdga emas, QARZGA olingan (summa, do'kon).»"""
    if rep.method not in ("naqd", "karta", "qarz") or not rep.others or rep.lines and rep.start != rep.end:
        return []
    if rep.lines:
        out = [t["pr_also"]] + [_row(t, x) for x in rep.others[:8]]
    else:
        out = [t["pr_not_" + ("unknown" if x.method == "none" else "x")].format(
            date=day_text(t, x.day, rep.end.year), item=escape((x.name or x.item or "—")[:80]),
            asked=t[f"pr_as_{rep.method}"], actual=t.get(f"pr_is_{x.method}", ""), amount=format_uzs(x.amount),
            store=escape(f", {x.store}") if x.store else "") + _differs(t, x) for x in rep.others[:10]]
    if len(rep.others) > (8 if rep.lines else 10):
        out.append(t["pr_more_pdf"].format(n=len(rep.others) - (8 if rep.lines else 10)))
    return out


def render_out(t: Dict[str, str], rep: Report) -> str:
    lines = [t["pr_out_title"], t["pr_period"].format(period=period_text(rep)), ""]
    if not rep.lines:
        return "\n".join(lines + [t["pr_out_empty"]])
    for x in rep.lines[:40]:
        lines.append(f"• {x.day.strftime('%d.%m')} · {escape(x.item)} → {escape(x.store)}")
    if len(rep.lines) > 40:
        lines.append(t["pr_more"].format(n=len(rep.lines) - 40))
    return "\n".join(lines)


def filters_text(t: Dict[str, str], rep: Report) -> str:
    return t["pr_filters"].format(method=t[f"pr_m_{rep.method}"],
                                  actor=rep.actor_name or (rep.actor if rep.actor else t["pr_all"]))


def render(t: Dict[str, str], rep: Report) -> str:
    if rep.method == "chiqim":
        return render_out(t, rep)
    lines = [t["pr_title"], t["pr_period"].format(period=period_text(rep)), escape(filters_text(t, rep)), ""]
    if not rep.lines:
        lines += answer(t, rep) or [t["pr_empty"]]
    else:
        lines.append(t["pr_total"].format(n=len(rep.lines), total=format_uzs(rep.total)))
        if rep.method == "all":
            lines += [f"• {t[f'pr_m_{m}']}: {n} — {format_uzs(v)}" for m, n, v in rep.group("method")]
        if not rep.actor:
            lines += ["", t["pr_by_actor"]]
            lines += [f"• {escape(a or t['pr_nobody'])} — {format_uzs(v)}" for a, _n, v in rep.group("actor")[:TOP]]
        stores = rep.group("store")
        lines += ["", t["pr_by_store"]]
        lines += [f"• {escape(s or t['pr_no_store'])} — {format_uzs(v)}" for s, _n, v in stores[:TOP]]
        if len(stores) > TOP:
            lines.append(t["pr_more"].format(n=len(stores) - TOP))
        lines += ["", t["pr_top"]]
        every = len(rep.lines) <= FULL
        for x in (rep.lines if every else sorted(rep.lines, key=lambda r: (-r.amount, r.day))[:TOP]):
            lines.append(_row(t, x))
        if not every:
            lines.append(t["pr_more_pdf"].format(n=len(rep.lines) - TOP))
        if rep.others:
            lines += [""] + answer(t, rep)
    if rep.repaid_count:
        lines += ["", t["pr_repaid"].format(n=rep.repaid_count, total=format_uzs(rep.repaid))]
    if rep.unpriced:
        lines += ["", t["pr_unpriced"].format(n=rep.unpriced)]
    return "\n".join(lines)


def build_pdf(t: Dict[str, str], rep: Report, tz: Any = None) -> bytes:
    """Bossga yuboriladigan PDF (Asia/Tashkent vaqt tamg'asi bilan). Chaqiruvchi `asyncio.to_thread` da ishlatadi."""
    from app.services.reports.executive import TOTAL_LABEL, build_exec_pdf

    def plain(key: str) -> str:
        return re.sub(r"^[^\w(…]+", "", re.sub(r"<[^>]+>", "", t[key])).strip().rstrip(":")

    def section(heading: str, headers: Sequence[str], rows: List[List[str]], widths: Sequence[int],
                right: Sequence[int]) -> Dict[str, Any]:
        return {"heading": plain(heading), "headers": [plain(h) for h in headers], "rows": rows, "widths": widths,
                "right_cols": right}

    money = format_uzs
    name = lambda v: v or plain("pr_nobody")                                             # noqa: E731
    kpis = [(plain("pr_kpi_total"), money(rep.total))]
    kpis += [(plain(f"pr_m_{m}"), money(v)) for m, _n, v in rep.group("method")]
    sections = [
        section("pr_by_actor", ["pr_col_actor", "pr_kpi_count", "pr_col_sum"],
                [[name(a), str(n), money(v)] for a, n, v in rep.group("actor")], [250, 80, 140], (1, 2)),
        section("pr_by_store", ["pr_col_store", "pr_kpi_count", "pr_col_sum"],
                [[s or plain("pr_no_store"), str(n), money(v)] for s, n, v in rep.group("store")], [250, 80, 140],
                (1, 2)),
        section("pr_list", ["pr_col_date", "pr_col_store", "pr_col_item", "pr_col_type", "pr_col_actor", "pr_col_sum"],
                [[_d(x.day), x.store or "—", x.item or "—", plain(f"pr_m_{x.method}"), x.actor or "—",
                  money(x.amount)] for x in rep.lines], [68, 75, 168, 52, 56, 90], (5,)),
    ]
    sections[-1]["total"] = ["", "", "", "", TOTAL_LABEL, money(rep.total)]
    sub = filters_text(t, rep)
    if rep.repaid_count:
        sub += " · " + plain("pr_repaid").format(n=rep.repaid_count, total=money(rep.repaid))
    return build_exec_pdf(plain("pr_title"), sub, kpis, sections, tz=tz, period=period_text(rep),
                          page_fmt=t.get("pdf_page", "Sahifa {n} / {total}"))
