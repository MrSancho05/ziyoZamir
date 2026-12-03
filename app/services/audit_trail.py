"""🧾 Audit trail: har bir operatsion yozuv (kirim, chiqim, oziq-ovqat, boshqa xarajat, qarz) — kim kiritgani bilan.

Servislar yozuvdan keyin `await log(action, target, details)` chaqiradi; kim — `actor.current()` (middleware
o'rnatadi): Telegram ID, ism, @username, tasdiqlangan telefon. AI qoralamasi tasdiqlanganda ai_confirm o'zi
bitta yozuv qoldiradi — shu vaqtda servis yozuvlari takrorlanmaydi (`quiet()`).

So'rovlar: «Bu ma'lumotni kim kiritdi?» — `who_entered(matn)`, «Falonchi nimalar kiritgan?» — `by_user(matn)`."""
from __future__ import annotations

import json
import logging
import time
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Dict, List, Optional

from app.services import actor

logger = logging.getLogger(__name__)

_db = None
_quiet: ContextVar[bool] = ContextVar("zz_audit_quiet", default=False)


def install(db) -> None:
    global _db
    _db = db


@contextmanager
def quiet():
    token = _quiet.set(True)
    try:
        yield
    finally:
        _quiet.reset(token)


async def log(action: str, target: str, details: Optional[Dict[str, Any]] = None, source: str = "menu") -> None:
    """Xato — jim (yozuvning o'zi saqlangan)."""
    if _db is None or _quiet.get():
        return
    a = actor.current()
    if a.user_id is None:
        return                                   # fon vazifalari (bot o'zi) — audit emas
    try:
        await _db.execute(
            "INSERT INTO audit_log (created_at, user_id, user_name, source, action, target, details, "
            "created_by_user_id, created_by_name, created_by_username, created_by_phone) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (int(time.time()), a.user_id, a.name, source, action, str(target or "")[:200],
             json.dumps(details or {}, ensure_ascii=False, default=str), a.user_id, a.name, a.username or None,
             a.phone or None))
    except Exception:
        logger.warning("Audit jurnaliga yozib bo'lmadi: %s", action, exc_info=True)


def _row(r) -> Dict[str, Any]:
    d = dict(r)
    try:
        d["details"] = json.loads(d.get("details") or "{}")
    except ValueError:
        d["details"] = {}
    return d


async def _enrich(db, rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Eski yozuvlarda username / telefon bo'lmasa — users jadvalidan (joriy qiymat)."""
    ids = {r.get("created_by_user_id") or r.get("user_id") for r in rows} - {None}
    users: Dict[int, Any] = {}
    for uid in ids:
        u = await db.fetchone("SELECT * FROM users WHERE id = ?", (uid,))
        if u is not None:
            users[uid] = u
    for r in rows:
        uid = r.get("created_by_user_id") or r.get("user_id")
        u = users.get(uid)
        if u is not None:
            keys = u.keys()
            r["created_by_name"] = r.get("created_by_name") or r.get("user_name") or u["full_name"]
            r["created_by_username"] = r.get("created_by_username") or u["username"]
            r["created_by_phone"] = r.get("created_by_phone") or (u["phone"] if "phone" in keys else None)
        r.setdefault("created_by_name", r.get("user_name"))
    return rows


def _norm(s: Any) -> str:
    return " ".join(str(s or "").split()).casefold()


async def who_entered(query: str, limit: int = 20) -> List[Dict[str, Any]]:
    """Maqsad (mahsulot / do'kon / sana) yoki tafsilotlarida `query` bo'lgan yozuvlar — eng yangisi birinchi."""
    if _db is None:
        return []
    q = _norm(query)
    rows = [_row(r) for r in await _db.fetchall("SELECT * FROM audit_log ORDER BY id DESC LIMIT 5000")]
    hits = [r for r in rows if not q or q in _norm(r.get("target")) or q in _norm(json.dumps(r["details"],
                                                                                         ensure_ascii=False))]
    return await _enrich(_db, hits[:limit])


async def by_user(query: str, limit: int = 30) -> List[Dict[str, Any]]:
    """Ism, @username, telefon yoki Telegram ID bo'yicha foydalanuvchi kiritgan yozuvlar."""
    if _db is None:
        return []
    q = _norm(query).lstrip("@")
    digits = "".join(ch for ch in q if ch.isdigit())
    ids = set()
    for u in await _db.fetchall("SELECT * FROM users"):
        keys = u.keys()
        phone = "".join(ch for ch in str(u["phone"] if "phone" in keys else "") if ch.isdigit())
        if (q and (q in _norm(u["full_name"]) or q == _norm(u["username"]) or q == str(u["id"])
                   or (len(digits) >= 7 and phone.endswith(digits[-9:])))):
            ids.add(int(u["id"]))
    rows = [_row(r) for r in await _db.fetchall("SELECT * FROM audit_log ORDER BY id DESC LIMIT 5000")]
    hits = [r for r in rows if (r.get("created_by_user_id") or r.get("user_id")) in ids
            or (q and q in _norm(r.get("created_by_name") or r.get("user_name")))]
    return await _enrich(_db, hits[:limit])
