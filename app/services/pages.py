"""📑 Uzun javoblar — kichik sahifalar: bir ekranda ko'pi bilan 5 ta yozuv, [⬅️] [1/3] [➡️] shu xabarning o'zida.

* `split(text)` — matnni sahifalarga bo'ladi (ro'yxat qatorlari, satr va belgi chegarasi; HTML teglar yopiladi);
* `fit(user_id, text, kb)` — yuborishdan oldin: bir sahifaga sig'sa o'zgarmaydi, aks holda 1-sahifa + tugmalar;
* `keep_extra / extra` — hisobot filtrining tugmaga sig'maydigan qismi (mahsulot, do'kon ...).

Sahifalar xotirada va SQLite da (bot qayta ishga tushsa ham tugmalar ishlaydi)."""
from __future__ import annotations

import hashlib
import json
import logging
import re
import secrets
import time
from collections import OrderedDict
from typing import Any, Dict, List, Optional, Tuple

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

MAX_ITEMS = 5                         # bir sahifadagi yozuvlar
MAX_LINES = 16                        # bo'sh bo'lmagan satrlar (telefon ekrani)
MAX_CHARS = 1000                      # ko'rinadigan belgilar
MAX_CACHE = 500
KEEP_DAYS = 30
logger = logging.getLogger(__name__)

_PAGES: "OrderedDict[str, Tuple[int, List[str]]]" = OrderedDict()
_EXTRA: "OrderedDict[str, Dict[str, str]]" = OrderedDict()
_db = None

_TAG = re.compile(r"<(/?)([a-zA-Z][\w-]*)([^>]*)>")
_BULLET = re.compile(r"^(?:[•▫▪◦–—*-]\s|\d{1,3}[.)]\s)")


async def install(db) -> None:
    global _db
    _db = db
    await db.execute("CREATE TABLE IF NOT EXISTS text_pages (key TEXT PRIMARY KEY, user_id INTEGER NOT NULL, "
                     "data TEXT NOT NULL, created INTEGER NOT NULL)")
    await db.execute("DELETE FROM text_pages WHERE created < ?", (int(time.time()) - KEEP_DAYS * 86400,))


async def _save(key: str, user_id: int, data: Any) -> None:
    if _db is None:
        return
    try:
        await _db.execute("INSERT OR REPLACE INTO text_pages (key, user_id, data, created) VALUES (?, ?, ?, ?)",
                          (key, user_id, json.dumps(data, ensure_ascii=False), int(time.time())))
    except Exception:
        logger.warning("Sahifalarni saqlab bo'lmadi", exc_info=True)


async def _load(key: str, user_id: int) -> Any:
    if _db is None:
        return None
    try:
        row = await _db.fetchone("SELECT data FROM text_pages WHERE key = ? AND user_id = ?", (key, user_id))
        return json.loads(row["data"]) if row is not None else None
    except Exception:
        logger.warning("Sahifalarni o'qib bo'lmadi", exc_info=True)
        return None


def _trim(cache: OrderedDict) -> None:
    while len(cache) > MAX_CACHE:
        cache.popitem(last=False)


# ---------------- hisobot filtri ----------------
async def keep_extra(extra: Dict[str, str]) -> str:
    """Filtrning tugmaga sig'maydigan qismi -> qisqa kalit ('' — qo'shimcha yo'q)."""
    extra = {k: v for k, v in extra.items() if v}
    if not extra:
        return ""
    key = "x" + hashlib.sha1(json.dumps(extra, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:7]
    if key not in _EXTRA:
        _EXTRA[key] = extra
        _trim(_EXTRA)
        await _save(key, 0, extra)
    return key


async def extra(key: str) -> Optional[Dict[str, str]]:
    """'' -> {}; topilmasa (eskirgan) None."""
    if not key:
        return {}
    found = _EXTRA.get(key)
    if found is None:
        found = await _load(key, 0)
    return dict(found) if found is not None else None


# ---------------- matnni bo'lish ----------------
def _plain(line: str) -> str:
    return _TAG.sub("", line)


def _lead(line: str) -> str:
    """Satr boshidagi emoji / belgi (bir xil belgi bilan boshlanuvchi qatorlar — ro'yxat)."""
    s = _plain(line).strip()
    return s[0] if s and ord(s[0]) > 0x2000 else ""


def _long_lines(lines: List[str]) -> List[str]:
    out: List[str] = []
    for line in lines:
        while len(line) > MAX_CHARS:
            cut = max(line.rfind(". ", 200, MAX_CHARS), line.rfind("; ", 200, MAX_CHARS))
            cut = cut + 1 if cut > 0 else line.rfind(" ", 200, MAX_CHARS)
            cut = cut if cut > 0 else MAX_CHARS
            out.append(line[:cut].rstrip())
            line = line[cut:].lstrip()
        out.append(line)
    return out


def _units(lines: List[str]) -> List[Tuple[List[str], bool]]:
    """(satrlar, ro'yxat yozuvimi). Bo'sh satr keyingi birlikka yopishadi; chekingan satr — oldingi yozuvniki."""
    leads = [_lead(x) for x in lines]
    listed = set()
    i = 0
    while i < len(lines):
        j = i
        while j + 1 < len(lines) and leads[i] and leads[j + 1] == leads[i]:
            j += 1
        if j - i >= 2:                                    # 3+ ketma-ket bir xil belgi
            listed.update(range(i, j + 1))
        i = j + 1
    units: List[Tuple[List[str], bool]] = []
    gap: List[str] = []
    for n, line in enumerate(lines):
        text = _plain(line)
        if not text.strip():
            gap.append("")
            continue
        if units and not gap and units[-1][1] and text.startswith("  ") and not _BULLET.match(text.strip()):
            units[-1][0].append(line)
            continue
        item = bool(_BULLET.match(text.strip())) or n in listed
        units.append((gap + [line], item))
        gap = []
    return units


def _heading(unit: Tuple[List[str], bool]) -> bool:
    lines, item = unit
    raw = [x for x in lines if x]
    if item or len(raw) != 1:
        return False
    s = raw[0].strip()
    return _plain(s).rstrip().endswith(":") or (s.startswith("<b>") and s.endswith("</b>"))


def _balance(pages: List[List[str]]) -> List[str]:
    """Sahifa chegarasida ochiq qolgan HTML teglar yopiladi va keyingisida qayta ochiladi."""
    out: List[str] = []
    carry: List[Tuple[str, str]] = []
    for lines in pages:
        body = "\n".join(lines).strip("\n")
        stack = list(carry)
        for close, name, attrs in _TAG.findall(body):
            if close:
                for i in range(len(stack) - 1, -1, -1):
                    if stack[i][0] == name:
                        del stack[i]
                        break
            else:
                stack.append((name, attrs))
        head = "".join(f"<{n}{a}>" for n, a in carry)
        tail = "".join(f"</{n}>" for n, _a in reversed(stack))
        out.append(head + body + tail)
        carry = stack
    return out


def split(text: str) -> List[str]:
    text = str(text or "")
    lines = _long_lines(text.split("\n"))
    title = ""
    if len(lines) > 2 and lines[0].strip() and not lines[1].strip() and len(_plain(lines[0])) <= 60 \
            and not _BULLET.match(_plain(lines[0]).strip()):
        title = lines[0]
    units = _units(lines)
    pages: List[List[Tuple[List[str], bool]]] = [[]]
    items = count = chars = 0
    for unit in units:
        body = [x for x in unit[0] if x]
        size = sum(len(_plain(x)) for x in body)
        if pages[-1] and (items + unit[1] > MAX_ITEMS or count + len(body) > MAX_LINES or chars + size > MAX_CHARS):
            moved = []
            while len(pages[-1]) > 1 and _heading(pages[-1][-1]):      # sarlavha sahifa oxirida qolmasin
                moved.insert(0, pages[-1].pop())
            pages.append(moved)
            items = 0
            count = sum(len([x for x in u[0] if x]) for u in moved)
            chars = sum(len(_plain(x)) for u in moved for x in u[0])
        pages[-1].append(unit)
        items += unit[1]
        count += len(body)
        chars += size
    if len(pages) == 1:
        return [text]
    flat = [[x for u in page for x in u[0]] for page in pages]
    out = _balance(flat)
    if title:
        out = out[:1] + [f"{title}\n\n{p}" for p in out[1:]]
    return out


# ---------------- tugmalar ----------------
def nav_row(key: str, page: int, total: int) -> List[InlineKeyboardButton]:
    from app.keyboards.callbacks import TpCb
    return [InlineKeyboardButton(text="⬅️", callback_data=TpCb(k=key, p=max(page - 1, 0)).pack()),
            InlineKeyboardButton(text=f"{page + 1}/{total}", callback_data=TpCb(k=key, p=page).pack()),
            InlineKeyboardButton(text="➡️", callback_data=TpCb(k=key, p=min(page + 1, total - 1)).pack())]


def _owner(who: Any) -> Optional[int]:
    """Foydalanuvchi ID: son, xabar (shaxsiy chat) yoki tugma bosuvi."""
    if isinstance(who, int):
        return who
    for attr in ("chat", "from_user"):
        found = getattr(getattr(who, attr, None), "id", None)
        if found is not None:
            return found
    return None


async def fit(who: Any, text: str, kb: Any = None) -> Tuple[str, Any]:
    """Yuborishga tayyor (matn, tugmalar). Bir sahifalik matn va inline bo'lmagan klaviatura — o'zgarmaydi."""
    if kb is not None and not isinstance(kb, InlineKeyboardMarkup):
        return text, kb
    pages = split(text)
    user_id = _owner(who) if len(pages) > 1 else None
    if user_id is None:
        return text, kb
    key = secrets.token_hex(4)
    _PAGES[key] = (user_id, pages)
    _trim(_PAGES)
    await _save(key, user_id, pages)
    rows = [nav_row(key, 0, len(pages))] + list(kb.inline_keyboard if kb is not None else [])
    return pages[0], InlineKeyboardMarkup(inline_keyboard=rows)


async def get(user_id: int, key: str) -> Optional[List[str]]:
    found = _PAGES.get(key)
    if found is not None:
        return found[1] if found[0] == user_id else None
    return await _load(key, user_id)


def keyboard_for(key: str, page: int, total: int, current: Any) -> InlineKeyboardMarkup:
    """Sahifa almashganda: yangi raqamli qator + xabardagi boshqa tugmalar o'z joyida."""
    rows = [r for r in (current.inline_keyboard if current is not None else [])
            if not all(str(b.callback_data or "").startswith("tp:") for b in r)]
    return InlineKeyboardMarkup(inline_keyboard=[nav_row(key, page, total)] + rows)
