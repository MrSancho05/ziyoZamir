"""✅ Yangi versiya ishga tushganda Admin / Boss ga bitta xabar (GitHub Actions deploy -> systemd restart).

Joriy commit (`git rev-parse --short HEAD`, `git log -1 --pretty=%s`) SQLite `kv` dagi `last_notified_commit` bilan
solishtiriladi: farq bo'lsa — har bir Admin / Boss ga bitta qisqa xabar, so'ng darhol yangi SHA yoziladi. O'sha
commit bilan oddiy qayta ishga tushish hech kimga xabar yubormaydi. Ishchilarga xabar yuborilmaydi."""
from __future__ import annotations

import logging
import os
import subprocess
from dataclasses import dataclass
from datetime import datetime
from html import escape
from pathlib import Path
from typing import Iterable, List, Optional

logger = logging.getLogger(__name__)

KV_KEY = "last_notified_commit"
TEMPLATE = ("✅ <b>Bot muvaffaqiyatli yangilandi!</b>\n"
            "🔖 Versiya: <code>{sha}</code>\n"
            "📝 O'zgarish: {subject}\n"
            "🕒 Vaqt: {time}")


@dataclass(frozen=True)
class Version:
    sha: str            # qisqa SHA ("" — aniqlab bo'lmadi)
    subject: str


def _git(repo: Path, *args: str) -> str:
    # systemd xizmati boshqa foydalanuvchi bo'lsa «dubious ownership» xatosi bo'lmasin (safe.directory — buyruq qatori)
    cmd = ["git", "-c", f"safe.directory={repo}", "-C", str(repo), *args]
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=5, check=True)
    return out.stdout.strip()


def _head_from_files(repo: Path) -> str:
    """git yo'q bo'lsa: .git/HEAD -> ref fayli / packed-refs."""
    git = repo / ".git"
    head = (git / "HEAD").read_text(encoding="utf-8").strip()
    if not head.startswith("ref:"):
        return head
    ref = head.split(":", 1)[1].strip()
    p = git / ref
    if p.exists():
        return p.read_text(encoding="utf-8").strip()
    for line in (git / "packed-refs").read_text(encoding="utf-8").splitlines():
        if line.endswith(" " + ref):
            return line.split(" ", 1)[0]
    return ""


def current_version(repo: Optional[Path] = None) -> Version:
    """Joriy versiya. Tartib: git -> .git fayllari -> GIT_SHA / GIT_SUBJECT muhit o'zgaruvchilari -> ("", "")."""
    if repo is None:
        from app.config import BASE_DIR
        repo = BASE_DIR
    sha = subject = ""
    try:
        sha = _git(repo, "rev-parse", "--short", "HEAD")
        subject = _git(repo, "log", "-1", "--pretty=%s")
    except Exception:
        try:
            sha = _head_from_files(repo)[:7]
        except Exception:
            sha = ""
    sha = sha or os.getenv("GIT_SHA", "")[:7]
    subject = subject or os.getenv("GIT_SUBJECT", "")
    return Version(sha.strip(), " ".join(subject.split())[:200])


async def _recipients(settings, repo) -> List[int]:
    from app.core.permissions import Role
    ids: List[int] = list(getattr(settings, "admin_ids", ()) or ())
    if repo is not None:
        try:
            for u in await repo.list_active():
                if u.role in (Role.ADMIN, Role.BOSS):
                    ids.append(u.id)
        except Exception:
            logger.debug("Admin / Boss ro'yxatini o'qib bo'lmadi", exc_info=True)
    return list(dict.fromkeys(int(i) for i in ids))


async def notify_admins_of_update(bot, db, settings, repo=None, version: Optional[Version] = None,
                                  now: Optional[datetime] = None) -> int:
    """Yangi commit bo'lsa — Admin / Boss larga bitta xabar. Yuborilganlar soni (o'zgarmagan bo'lsa 0)."""
    v = version or current_version()
    if not v.sha:
        logger.info("✅ Versiyani aniqlab bo'lmadi (git yo'q) — yangilanish xabari o'tkazib yuborildi")
        return 0
    row = await db.fetchone("SELECT value FROM kv WHERE key = ?", (KV_KEY,))
    if row is not None and str(row["value"]) == v.sha:
        return 0
    tz = getattr(settings, "timezone", None)
    stamp = (now or datetime.now(tz)).strftime("%d.%m.%Y %H:%M")
    text = TEMPLATE.format(sha=escape(v.sha), subject=escape(v.subject or "—"), time=stamp)
    ids = await _recipients(settings, repo)
    sent = 0
    for uid in ids:
        try:
            await bot.send_message(uid, text)
            sent += 1
        except Exception as exc:                 # bloklagan / hali yozmagan / tarmoq — boshqalarga xalaqit bermaydi
            logger.warning("✅ Yangilanish xabarini %s ga yuborib bo'lmadi: %s", uid, exc)
    if sent or not ids:
        await db.execute("INSERT OR REPLACE INTO kv (key, value) VALUES (?, ?)", (KV_KEY, v.sha))
    logger.info("✅ Versiya %s: yangilanish xabari %d / %d Admin / Boss ga yuborildi", v.sha, sent, len(ids))
    return sent
