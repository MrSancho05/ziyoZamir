import sqlite3

from app.core.permissions import Role
from app.models import STATUS_ACTIVE, STATUS_PENDING, User
from app.storage.database import Database

_ORDER = (
    "ORDER BY CASE role WHEN 'admin' THEN 0 WHEN 'boss' THEN 1 "
    "WHEN 'storekeeper' THEN 2 ELSE 3 END, full_name"
)


def _to_user(row: sqlite3.Row) -> User:
    return User(
        id=row["id"],
        full_name=row["full_name"],
        username=row["username"],
        role=Role(row["role"]) if row["role"] else None,
        lang=row["lang"],
        status=row["status"],
        worker_name=row["worker_name"],
        phone=row["phone"] if "phone" in row.keys() else None,
        master_name=row["master_name"] if "master_name" in row.keys() else None,
        last_kb_sig=row["last_kb_sig"] if "last_kb_sig" in row.keys() else None,
    )


class UserRepository:
    def __init__(self, db: Database) -> None:
        self._db = db
        self._roles: dict[Role, tuple[int, list[User]]] = {}

    async def get(self, user_id: int) -> User | None:
        row = await self._db.fetchone("SELECT * FROM users WHERE id = ?", (user_id,))
        return _to_user(row) if row else None

    async def create_pending(self, user_id: int, full_name: str,
                             username: str | None, lang: str) -> bool:
        """Yangi so'rov yaratadi. Foydalanuvchi allaqachon bor bo'lsa False qaytaradi."""
        if await self.get(user_id):
            return False
        await self._db.execute(
            "INSERT OR IGNORE INTO users (id, full_name, username, role, lang, status) "
            "VALUES (?, ?, ?, NULL, ?, ?)",
            (user_id, full_name, username, lang, STATUS_PENDING),
        )
        return True

    async def activate(self, user_id: int, role: Role) -> None:
        await self._db.execute(
            "UPDATE users SET role = ?, status = ? WHERE id = ?",
            (role.value, STATUS_ACTIVE, user_id),
        )

    async def set_role(self, user_id: int, role: Role) -> None:
        await self._db.execute("UPDATE users SET role = ? WHERE id = ?", (role.value, user_id))

    async def set_lang(self, user_id: int, lang: str) -> None:
        await self._db.execute("UPDATE users SET lang = ? WHERE id = ?", (lang, user_id))

    async def update_profile(self, user_id: int, full_name: str, username: str | None) -> None:
        await self._db.execute(
            "UPDATE users SET full_name = ?, username = ? WHERE id = ?",
            (full_name, username, user_id),
        )

    async def set_worker_name(self, user_id: int, name: str | None) -> None:
        await self._db.execute("UPDATE users SET worker_name = ? WHERE id = ?", (name, user_id))

    async def set_phone(self, user_id: int, phone: str | None) -> None:
        await self._db.execute("UPDATE users SET phone = ? WHERE id = ?", (phone or None, user_id))

    async def set_master_name(self, user_id: int, name: str | None) -> None:
        await self._db.execute("UPDATE users SET master_name = ? WHERE id = ?", (name or None, user_id))

    async def set_kb_sig(self, user_id: int, sig: str | None) -> None:
        """🔄 Pastki klaviatura shu imzo bilan yuborildi (qayta ishga tushishda takror yuborilmaydi)."""
        await self._db.execute("UPDATE users SET last_kb_sig = ? WHERE id = ?", (sig, user_id))

    async def all_users(self) -> list[User]:
        return [_to_user(r) for r in await self._db.fetchall(f"SELECT * FROM users {_ORDER}")]

    async def delete(self, user_id: int) -> None:
        await self._db.execute("DELETE FROM users WHERE id = ?", (user_id,))

    async def list_pending(self) -> list[User]:
        rows = await self._db.fetchall(
            "SELECT * FROM users WHERE status = ? ORDER BY created_at", (STATUS_PENDING,)
        )
        return [_to_user(r) for r in rows]

    async def list_active(self) -> list[User]:
        rows = await self._db.fetchall(
            f"SELECT * FROM users WHERE status = ? {_ORDER}", (STATUS_ACTIVE,)
        )
        return [_to_user(r) for r in rows]

    async def list_by_role(self, role: Role) -> list[User]:
        """⚡ RAM keshi: `users` jadvaliga har qanday yozuvda (Database.versions) darhol tozalanadi."""
        v = getattr(self._db, "versions", {}).get("users", 0)
        hit = self._roles.get(role)
        if hit is not None and hit[0] == v:
            return list(hit[1])
        rows = await self._db.fetchall(
            "SELECT * FROM users WHERE role = ? AND status = ?", (role.value, STATUS_ACTIVE)
        )
        out = [_to_user(r) for r in rows]
        self._roles[role] = (v, out)
        return list(out)

    async def ensure_admins(self, admin_ids: frozenset[int]) -> None:
        """.env dagi ADMIN_IDS har ishga tushganda admin qilib tiklanadi."""
        for uid in admin_ids:
            await self._db.execute(
                "INSERT INTO users (id, full_name, username, role, lang, status) "
                "VALUES (?, 'Admin', NULL, 'admin', 'uz', 'active') "
                "ON CONFLICT(id) DO UPDATE SET role = 'admin', status = 'active'",
                (uid,),
            )
