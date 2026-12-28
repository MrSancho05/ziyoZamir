"""⚡ SQLite-first + write-behind: bot faqat SQLite nusxasi bilan ishlaydi, Google Sheets fonda yangilanadi.

Yozuv yo'li (`run_local`):
  1. Xizmat funksiyasi lokal nusxada (`LocalBook`) bajariladi — qoldiq / balans formulalari darhol qayta hisoblanadi;
  2. o'zgargan varaqlar, nomli ko'zgu jadvallar va `sync_queue` qatori BITTA SQLite tranzaksiyasida saqlanadi;
  3. foydalanuvchi javobni shu zahoti oladi.

Fon ishchisi (`_process`): navbatdagi amal (xizmat metodi + argumentlari) Google Sheets ning HOZIRGI holatida qayta
bajariladi, shuning uchun xronologik `insertDimension`, `row_index` va formulalar qoidasi o'sha kodning o'zi.
Avval reja (aniq API chaqiruvlari) tuziladi va saqlanadi, keyin qadam-baqadam yuboriladi. Qator qo'shadigan /
o'chiradigan har bir qadamga `operation_id` belgisi (developer metadata) SHU so'rovning o'zida qo'yiladi: javob
yo'lda yo'qolsa ham qayta urinish qator bajarilganini ko'radi va ikkinchi marta yozmaydi.

Qo'lda tahrir (`pull`): Google holati asos, unga hali yuborilmagan amallar qayta qo'llanadi (git rebase kabi) —
navbatdagi yozuv hech qachon ustidan yozilmaydi."""
from __future__ import annotations

import asyncio
import contextlib
import contextvars
import dataclasses
import hashlib
import importlib
import json
import logging
import threading
import time
import uuid
from collections import Counter
from datetime import date, datetime
from typing import Any, Awaitable, Callable, Dict, List, Optional, Sequence, Set, Tuple

from app.services import local_book as LB
from app.services.formulas import Unsupported

logger = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS sync_queue (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    operation_id  TEXT NOT NULL UNIQUE,
    group_id      TEXT NOT NULL DEFAULT '',        -- bitta foydalanuvchi amali (kirim + qarz + balans)
    entity_type   TEXT NOT NULL,
    action        TEXT NOT NULL,
    payload_json  TEXT NOT NULL,
    plan_json     TEXT,                            -- aniq API chaqiruvlari (birinchi urinishda tuziladi)
    step          INTEGER NOT NULL DEFAULT 0,      -- bajarilgan qadamlar soni
    inflight      INTEGER NOT NULL DEFAULT -1,     -- yuborilgan, lekin javobi kelmagan qadam
    status        TEXT NOT NULL DEFAULT 'pending',  -- pending | processing | done | failed | cancelled
    attempts      INTEGER NOT NULL DEFAULT 0,
    next_retry_at REAL NOT NULL DEFAULT 0,
    last_error    TEXT,
    created_at    REAL NOT NULL,
    updated_at    REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sync_open ON sync_queue (status, id);
CREATE INDEX IF NOT EXISTS idx_sync_group ON sync_queue (group_id);
CREATE TABLE IF NOT EXISTS sheet_mirror (
    sheet_id   INTEGER PRIMARY KEY,
    title      TEXT NOT NULL,
    data       TEXT NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS operations (
    operation_id TEXT PRIMARY KEY,
    kind         TEXT NOT NULL,
    user_id      INTEGER,
    created_at   REAL NOT NULL,
    undo_json    TEXT,
    undone_at    REAL
);
"""
OPEN = ("pending", "processing", "failed")
MARK = "zz_sync"
MAX_ATTEMPTS = 12
BACKOFF = (3, 6, 12, 25, 50, 100, 200, 300)
PULL_EVERY = 15.0
FULL_EVERY = 900.0
KEEP_DONE = 7 * 86400

_GROUP: contextvars.ContextVar[str] = contextvars.ContextVar("sync_group", default="")
_ACTIVE: contextvars.ContextVar[Any] = contextvars.ContextVar("sync_active_book", default=None)
_DIRECT: contextvars.ContextVar[bool] = contextvars.ContextVar("sync_direct", default=False)

# Tuzilma / migratsiya ishlari: Google Sheets ning o'zida (haqiqiy metadata, himoya, formatlar) bajariladi
DIRECT_MODULES = {"app.services.rollover", "app.services.data_fix", "app.services.sheet_format"}
DIRECT_METHODS = {"_migrate_sync", "_round_sync", "_protect_sync", "_dir_reorder_sync", "_dir_lang_sync",
                  "_kromka_migrate_sync", "_canon_migrate_sync", "_reset_marker_exists", "_reset_plan_sync",
                  "_reset_apply_sync", "_reset_marker_write", "_ensure_sheets_sync", "_repair_dates_sync"}


def active_book() -> Any:
    return _ACTIVE.get()


def is_direct_context() -> bool:
    return _DIRECT.get()


def current_group() -> str:
    return _GROUP.get()


def new_operation() -> str:
    return uuid.uuid4().hex[:16]


@contextlib.contextmanager
def group(operation_id: str):
    """Blok ichidagi barcha jadval yozuvlari — bitta foydalanuvchi amali (Undo va idempotentlik uchun)."""
    token = _GROUP.set(operation_id or "")
    try:
        yield operation_id
    finally:
        _GROUP.reset(token)


# ---------------- payload kodlash ----------------
class Unencodable(Exception):
    pass


def encode(v: Any, services: Dict[int, str]) -> Any:
    if v is None or isinstance(v, (bool, int, float, str)):
        return v
    if id(v) in services:
        return {"$svc": services[id(v)]}
    if isinstance(v, datetime):
        return {"$dt": v.isoformat()}
    if isinstance(v, date):
        return {"$date": v.isoformat()}
    if isinstance(v, list):
        return [encode(x, services) for x in v]
    if isinstance(v, (tuple, set, frozenset)):
        kind = "$tuple" if isinstance(v, tuple) else "$set"
        if hasattr(v, "_fields"):
            return {"$obj": _path(type(v)), "$kw": {k: encode(getattr(v, k), services) for k in v._fields}}
        return {kind: [encode(x, services) for x in v]}
    if isinstance(v, dict):
        return {"$dict": [[encode(k, services), encode(x, services)] for k, x in v.items()]}
    if dataclasses.is_dataclass(v) and type(v).__module__.startswith("app."):
        return {"$obj": _path(type(v)), "$kw": {f.name: encode(getattr(v, f.name), services)
                                                for f in dataclasses.fields(v) if f.init}}
    raise Unencodable(type(v).__name__)


def _path(cls: type) -> str:
    return f"{cls.__module__}:{cls.__qualname__}"


def _resolve(path: str) -> Any:
    mod, name = path.split(":")
    if not mod.startswith("app.") or "." in name or "<" in name:
        raise ValueError(path)
    return getattr(importlib.import_module(mod), name)


def decode(v: Any, services: Dict[str, Any]) -> Any:
    if isinstance(v, list):
        return [decode(x, services) for x in v]
    if not isinstance(v, dict):
        return v
    if "$svc" in v:
        return services[v["$svc"]]
    if "$dt" in v:
        return datetime.fromisoformat(v["$dt"])
    if "$date" in v:
        return date.fromisoformat(v["$date"])
    if "$tuple" in v:
        return tuple(decode(x, services) for x in v["$tuple"])
    if "$set" in v:
        return {decode(x, services) for x in v["$set"]}
    if "$dict" in v:
        return {decode(k, services): decode(x, services) for k, x in v["$dict"]}
    return _resolve(v["$obj"])(**{k: decode(x, services) for k, x in v["$kw"].items()})


def transient(exc: BaseException) -> bool:
    """Tarmoq / 408 / 429 / 5xx — keyin o'zi o'tadi; qolgani — qayta urinish foydasiz."""
    code = getattr(exc, "code", None) or getattr(getattr(exc, "response", None), "status_code", None)
    if isinstance(code, int):
        return code in (408, 429) or code >= 500
    if isinstance(exc, (ConnectionError, TimeoutError, OSError)):
        return True
    return type(exc).__module__.split(".")[0] in ("requests", "urllib3", "google", "http")


def _format_only(call: Sequence[Any]) -> bool:
    if call[0] != "batch":
        return False
    for req in call[1].get("requests", []):
        k, b = next(iter(req.items()))
        ok = k in LB.FORMAT_ONLY or k == "updateTable" or (k == "copyPaste" and b.get("pasteType") in (
            "PASTE_FORMAT", "PASTE_DATA_VALIDATION")) or (k == "updateCells" and b.get("fields") == "note")
        if not ok:
            return False
    return True


def _structural(call: Sequence[Any]) -> bool:
    return call[0] == "batch" and any(next(iter(r)) in LB.STRUCTURAL for r in call[1].get("requests", []))


class Mirror:
    """SQLite nusxasi + navbat. `client` — `SheetsClient` (Google ga boradigan yagona yo'l)."""

    def __init__(self, client: Any, db: Any) -> None:
        self.client, self.db = client, db
        self.book = LB.LocalBook()
        self.active = False
        self.version = 0                                   # nusxa har o'zgarganda +1 (o'z yozuvimiz yoki Google)
        self.services: Dict[str, Any] = {}
        self.on_failure: Optional[Callable[[str], Awaitable[None]]] = None
        self.on_change: Optional[Callable[[], None]] = None
        self.project: Optional[Callable[[Any, Set[str], str], None]] = None      # nomli ko'zgu jadvallar
        self._local = threading.RLock()                    # lokal nusxa (qisqa)
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._wake: Optional[asyncio.Event] = None
        self._remote: Optional[LB.LocalBook] = None        # Google holati (oxirgi o'qish + o'z yozuvlarimiz)
        self._hash = ""
        self._full_at = 0.0
        self._meta: Dict[str, Any] = {}
        self._alert_at = 0.0
        self.online = True
        self._paused = False
        self.unapplied = 0                                  # Google holati ustiga qo'yilmagan navbatdagi amallar
        self.pulled_at = 0.0                                # oxirgi muvaffaqiyatli Google -> SQLite o'qishi
        db.transaction(lambda c: [c.execute(s) for s in SCHEMA.split(";\n") if s.strip()])
        db.transaction(lambda c: c.execute("UPDATE sync_queue SET status = 'pending' WHERE status = 'processing' "
                                           "AND plan_json IS NULL"))

    def register(self, **services: Any) -> None:
        self.services.update({k: v for k, v in services.items() if v is not None})

    @property
    def _ids(self) -> Dict[int, str]:
        return {id(v): k for k, v in self.services.items()}

    # =================================================================== ishga tushirish
    def restore(self) -> bool:
        """Oxirgi saqlangan nusxa (Google javob bermasa ham bot ishlaydi)."""
        rows = self.db.query("SELECT data FROM sheet_mirror")
        if not rows:
            return False
        book = LB.LocalBook()
        for r in rows:
            t = LB.Tab.load(book, json.loads(r["data"]))
            book.tabs[t.id] = t
        with self._local:
            self.book.adopt(book)
        return True

    async def start(self) -> bool:
        """Google dan to'liq o'qiydi (bo'lmasa — saqlangan nusxa) va botni SQLite rejimiga o'tkazadi."""
        try:
            await asyncio.to_thread(self.pull_sync, True)
            self.active = True
        except Exception:
            logger.warning("🔄 Google Sheets javob bermadi — saqlangan nusxa bilan ishga tushamiz", exc_info=True)
            self.active = await asyncio.to_thread(self.restore)
        logger.info("⚡ SQLite rejimi: %s, varaqlar: %d", self.active, len(self.book.tabs))
        return self.active

    async def run_forever(self) -> None:
        self._loop, self._wake = asyncio.get_running_loop(), asyncio.Event()
        last_pull = time.monotonic()
        while True:
            try:
                if not self.active:
                    await self.start()
                wait = await self.drain_once()
                if time.monotonic() - last_pull >= PULL_EVERY:
                    last_pull = time.monotonic()
                    await self.pull()
                    wait = min(wait, PULL_EVERY)
                self._wake.clear()
                if not self._due():
                    with contextlib.suppress(asyncio.TimeoutError):
                        await asyncio.wait_for(self._wake.wait(), max(0.2, min(wait, PULL_EVERY)))
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("🔄 Sinxronlash aylanishida xatolik")
                await asyncio.sleep(5)

    def _poke(self) -> None:
        if self._loop is not None and self._wake is not None and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(self._wake.set)

    # =================================================================== lokal bajarish
    @staticmethod
    def is_direct(fn: Any) -> bool:
        from app.services.sheets import SheetSchemaEngine
        owner = getattr(fn, "__self__", None)
        return (_DIRECT.get() or isinstance(owner, SheetSchemaEngine) or getattr(fn, "__module__", "") in DIRECT_MODULES
                or getattr(fn, "__name__", "") in DIRECT_METHODS)

    def _payload(self, fn: Any, args: tuple, kwargs: dict) -> Optional[str]:
        ids, owner = self._ids, getattr(fn, "__self__", None)
        if owner is not None:
            if id(owner) not in ids:
                return None
            target = {"svc": ids[id(owner)], "fn": fn.__name__}
        else:
            if "<" in fn.__qualname__ or not fn.__module__.startswith("app."):
                return None
            target = {"mod": f"{fn.__module__}:{fn.__qualname__}"}
        try:
            return json.dumps({**target, "args": [encode(a, ids) for a in args],
                               "kw": {k: encode(v, ids) for k, v in kwargs.items()}}, ensure_ascii=False)
        except Unencodable:
            return None

    def _swap(self, args: tuple, book: Any) -> tuple:
        mine = (self.client.remote, self.book)
        return tuple(book if any(a is m for m in mine) else a for a in args)

    def run_local(self, fn: Callable[..., Any], args: tuple, kwargs: dict) -> Any:
        payload = self._payload(fn, args, kwargs)              # funksiya argumentlarni o'zgartirishidan OLDIN
        with self._local:
            token = _ACTIVE.set(self.book)
            self.book.begin()
            try:
                out = fn(*self._swap(args, self.book), **kwargs)
                calls, changed = self.book.calls, self.book.commit_ids()
                if calls and payload is None:
                    raise Unsupported("payload")               # qayta bajarib bo'lmaydigan funksiya — to'g'ridan-to'g'ri
                if calls:
                    self._save(changed, fn, payload)
                self.book.commit()
            except BaseException:
                self.book.rollback()
                raise
            finally:
                _ACTIVE.reset(token)
        if calls:
            self.version += 1
            self._poke()
        return out

    def _save(self, changed: Set[int], fn: Any, payload: str) -> None:
        now = time.time()
        gid = _GROUP.get()
        owner = getattr(fn, "__self__", None)
        entity = self._ids.get(id(owner)) or getattr(fn, "__module__", "app").rsplit(".", 1)[-1]

        def tx(c: Any) -> None:
            self._store(c, changed, now)
            c.execute("INSERT INTO sync_queue (operation_id, group_id, entity_type, action, payload_json, created_at, "
                      "updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                      (f"{gid or 'x'}-{uuid.uuid4().hex[:12]}", gid, entity, getattr(fn, "__name__", "call").strip("_"),
                       payload, now, now))
        self.db.transaction(tx)

    def _store(self, c: Any, changed: Set[int], now: float) -> None:
        titles = set()
        for i in changed:
            t = self.book.tabs.get(i)
            if t is None:
                c.execute("DELETE FROM sheet_mirror WHERE sheet_id = ?", (i,))
                continue
            titles.add(t.title)
            c.execute("INSERT OR REPLACE INTO sheet_mirror (sheet_id, title, data, updated_at) VALUES (?, ?, ?, ?)",
                      (i, t.title, json.dumps(t.dump(), ensure_ascii=False), now))
        if self.project is not None and titles:
            token = _ACTIVE.set(self.book)
            try:
                self.project(c, titles, _GROUP.get())
            except Exception:
                logger.warning("🗄 Ko'zgu jadvallarni yangilab bo'lmadi", exc_info=True)
            finally:
                _ACTIVE.reset(token)

    async def run(self, fn: Callable[..., Any], args: tuple, kwargs: dict) -> Any:
        if self.is_direct(fn):
            return await self.run_direct(fn, args, kwargs)
        try:
            return await asyncio.to_thread(self.run_local, fn, args, kwargs)
        except Unsupported as exc:
            logger.warning("⚡ %s lokal bajarilmadi (%s) — to'g'ridan-to'g'ri Google Sheets da", fn, exc)
            return await self.run_direct(fn, args, kwargs)

    async def run_direct(self, fn: Callable[..., Any], args: tuple, kwargs: dict) -> Any:
        """Tuzilma ishlari: avval navbat bo'shatiladi, keyin Google da bajariladi, keyin nusxa yangilanadi."""
        if self.pending() and not _DIRECT.get():
            await self.drain(60)

        def work() -> Any:
            token = _ACTIVE.set(self.client.remote)
            try:
                return self.client.locked(fn, self._swap(args, self.client.remote), kwargs)
            finally:
                _ACTIVE.reset(token)
        out = await asyncio.to_thread(work)
        self._remote = None
        if not _DIRECT.get():
            await self.pull(full=True)
        return out

    @contextlib.asynccontextmanager
    async def direct(self):
        """Bir nechta tuzilma ishi (yangi yilga o'tish): hammasi Google da, oxirida bitta to'liq o'qish."""
        await self.drain(120)
        token = _DIRECT.set(True)
        self._paused = True                                    # navbat yarim tayyor varaqlarga yozmasin
        try:
            yield
        finally:
            _DIRECT.reset(token)
            self._paused = False
            await self.pull(full=True)

    # =================================================================== navbat
    def pending(self) -> int:
        return self.db.query("SELECT COUNT(*) AS n FROM sync_queue WHERE status IN ('pending', 'processing')")[0]["n"]

    def health(self) -> Dict[str, Any]:
        rows = {r["status"]: r["n"] for r in self.db.query(
            "SELECT status, COUNT(*) AS n FROM sync_queue WHERE status IN ('pending', 'processing', 'failed') GROUP BY status")}
        last = self.db.query("SELECT MAX(updated_at) AS t FROM sync_queue WHERE status = 'done'")[0]["t"]
        err = self.db.query("SELECT last_error FROM sync_queue WHERE status = 'failed' ORDER BY id DESC LIMIT 1")
        return {"pending": rows.get("pending", 0) + rows.get("processing", 0), "failed": rows.get("failed", 0),
                "last_done": last, "error": err[0]["last_error"] if err else "", "online": self.online}

    def retry_failed(self) -> int:
        n = len(self.db.query("SELECT id FROM sync_queue WHERE status = 'failed'"))
        self.db.transaction(lambda c: c.execute(
            "UPDATE sync_queue SET status = CASE WHEN plan_json IS NULL THEN 'pending' ELSE 'processing' END, attempts = 0, "
            "next_retry_at = 0, updated_at = ? WHERE status = 'failed'", (time.time(),)))
        self.db.transaction(lambda c: c.execute("UPDATE sync_queue SET next_retry_at = 0 WHERE status IN ('pending', "
                                                "'processing')"))
        self._poke()
        return n

    def cancel_pair(self, group_id: str, inverse_id: str) -> bool:
        """↩️ Undo: amalning HECH QAYSI qismi hali Google ga yuborilmagan bo'lsa — o'zi ham, teskarisi ham navbatdan
        olinadi. Aks holda teskari yozuv navbatda qoladi va Google dagi qatorni tiklaydi."""
        def tx(c: Any) -> bool:
            rows = c.execute("SELECT status, plan_json FROM sync_queue WHERE group_id = ?", (group_id,)).fetchall()
            if not group_id or not rows or any(r["status"] != "pending" or r["plan_json"] for r in rows):
                return False
            c.execute("UPDATE sync_queue SET status = 'cancelled', updated_at = ? WHERE group_id IN (?, ?)",
                      (time.time(), group_id, inverse_id))
            return True
        done = self.db.transaction(tx)
        if done:
            self._hash = ""                                    # keyingi o'qishda nusxa Google bilan aynan tenglashadi
        return done

    def _head(self) -> Any:
        rows = self.db.query("SELECT * FROM sync_queue WHERE status IN ('pending', 'processing') ORDER BY id LIMIT 1")
        return rows[0] if rows else None

    def _due(self) -> bool:
        h = self._head()
        return h is not None and h["next_retry_at"] <= time.time()

    async def drain_once(self) -> float:
        """Navbat boshidan (FIFO) yuboradi. Qaytaradi: keyingi urinishgacha soniya."""
        while True:
            h = self._head()
            if h is None or self._paused:
                return PULL_EVERY
            wait = h["next_retry_at"] - time.time()
            if wait > 0:
                return wait
            err = await asyncio.to_thread(self._process, h)
            if err:
                await self._alert(err)

    async def drain(self, timeout: float = 60) -> bool:
        end = time.monotonic() + timeout
        while self.pending() and not self._paused:
            if time.monotonic() > end:
                return False
            await self.drain_once()
            if self.pending():
                await asyncio.sleep(0.5)
        return True

    async def _alert(self, text: str) -> None:
        if self.on_failure is None or time.monotonic() - self._alert_at < 600 and self._alert_at:
            return
        self._alert_at = time.monotonic()
        try:
            await self.on_failure(text)
        except Exception:
            logger.warning("Admin ogohlantirishini yuborib bo'lmadi", exc_info=True)

    def _set(self, item_id: int, **cols: Any) -> None:
        cols["updated_at"] = time.time()
        self.db.transaction(lambda c: c.execute(
            f"UPDATE sync_queue SET {', '.join(f'{k} = ?' for k in cols)} WHERE id = ?", (*cols.values(), item_id)))

    def _claim(self, item_id: int) -> bool:
        """pending -> processing (Undo bilan poyga: bekor qilingan amal boshlanmaydi)."""
        return self.db.transaction(lambda c: c.execute(
            "UPDATE sync_queue SET status = 'processing', updated_at = ? WHERE id = ? AND status IN ('pending', 'processing')",
            (time.time(), item_id)).rowcount) == 1

    def _process(self, item: Any) -> Optional[str]:
        """Bitta amal. Qaytaradi: Admin uchun xabar (faqat terminal xatoda)."""
        with self.client.remote_lock:
            if not self._claim(item["id"]):
                return None
            try:
                self._send(item)
                # Google endi o'zgardi: eski «barmoq izi» bilan solishtirilmaydi — aks holda yozuvimiz brauzerda
                # darhol o'chirilsa, varaq oldingi holatiga qaytib, o'chirish sezilmay qolardi («arvoh» qator)
                self._hash = ""
                self._set(item["id"], status="done", last_error=None, inflight=-1)
                self.online = True
                self._cleanup()
                return None
            except Exception as exc:
                self._remote = None
                net = transient(exc)
                self.online = not net
                n = item["attempts"] + 1
                msg = f"{type(exc).__name__}: {exc}"[:400]
                final = n >= (MAX_ATTEMPTS if net else 3)
                logger.warning("🔄 %s/%s yuborilmadi (%d-urinish): %s", item["entity_type"], item["action"], n, msg)
                self._set(item["id"], attempts=n, last_error=("net:" if net else "") + msg,
                          status="failed" if final else "processing" if self._planned(item["id"]) else "pending",
                          next_retry_at=time.time() + BACKOFF[min(n - 1, len(BACKOFF) - 1)])
                return f"{item['entity_type']} / {item['action']}: {msg}" if final else None

    def _planned(self, item_id: int) -> bool:
        return bool(self.db.query("SELECT plan_json FROM sync_queue WHERE id = ?", (item_id,))[0]["plan_json"])

    def _apply(self, book: LB.LocalBook, payload: Dict[str, Any]) -> None:
        """Amalni berilgan nusxada bajaradi (reja yoki rebase uchun)."""
        if "svc" in payload:
            name = payload["fn"]
            fn = getattr(self.services[payload["svc"]], name)
        else:
            fn = _resolve(payload["mod"])
        args = decode(payload["args"], self.services)
        kwargs = decode_kw(payload["kw"], self.services)
        token = _ACTIVE.set(book)
        try:
            fn(*args, **kwargs)
        finally:
            _ACTIVE.reset(token)

    @staticmethod
    def _call(ss: Any, kind: str, body: Dict[str, Any]) -> None:
        if kind == "values":
            ss.values_batch_update(body)
        elif kind == "clear":
            ss.values_batch_clear(body)
        else:
            ss.batch_update(body)

    def _send(self, item: Any) -> None:
        remote = self.client.remote
        if item["plan_json"]:
            plan, step = json.loads(item["plan_json"]), item["step"]
            maybe = item["inflight"]
            self._remote = None                                # yarim yuborilgan reja: Google qayta o'qiladi
        else:
            book = self._fresh()
            book.begin()
            try:
                self._apply(book, json.loads(item["payload_json"]))
            except BaseException:
                book.rollback()
                raise
            plan, step, maybe = [list(c) for c in book.calls], 0, -1
            book.commit()
            self._set(item["id"], plan_json=json.dumps(plan, ensure_ascii=False), step=0, inflight=-1)
        for i in range(step, len(plan)):
            call = plan[i]
            mark = f"{item['operation_id']}:{i}"
            if _structural(call):
                if i == maybe and self._marked(mark):
                    self._set(item["id"], step=i + 1, inflight=-1)
                    continue
                call = [call[0], {**call[1], "requests": list(call[1]["requests"]) + [{"createDeveloperMetadata": {
                    "developerMetadata": {"metadataKey": MARK, "metadataValue": mark, "visibility": "DOCUMENT",
                                          "location": {"spreadsheet": True}}}}]}]
            self._set(item["id"], inflight=i)
            try:
                self._call(remote, call[0], call[1])
            except Exception as exc:
                if not _format_only(plan[i]) or transient(exc):
                    raise
                logger.warning("🎨 Format so'rovi rad etildi (yozuv saqlangan): %s", exc)
            self._set(item["id"], step=i + 1, inflight=-1)
        self.client.after_write()                              # 🛡 format / Table / sana tekshiruvi

    def _marked(self, mark: str) -> bool:
        meta = self.client.remote.fetch_sheet_metadata(params={"fields": "developerMetadata(metadataKey,metadataValue)"})
        return any(m.get("metadataKey") == MARK and m.get("metadataValue") == mark
                   for m in (meta or {}).get("developerMetadata", []) or [])

    def _cleanup(self) -> None:
        """Navbat bo'shaganda: Google dagi belgilar va eski «done» yozuvlar o'chiriladi."""
        if self.pending():
            return
        self.db.transaction(lambda c: c.execute("DELETE FROM sync_queue WHERE status IN ('done', 'cancelled') "
                                                "AND updated_at < ?", (time.time() - KEEP_DONE,)))
        if time.monotonic() - getattr(self, "_swept", 0.0) < 600:
            return
        self._swept = time.monotonic()
        try:
            self.client.remote.batch_update({"requests": [{"deleteDeveloperMetadata": {"dataFilter": {
                "developerMetadataLookup": {"metadataKey": MARK}}}}]})
        except Exception:
            logger.debug("Sinxron belgilarini tozalab bo'lmadi", exc_info=True)

    # =================================================================== Google -> SQLite
    def _fetch(self, full: bool) -> Tuple[Dict[str, Any], Dict[str, Any], Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
        ss = self.client.remote
        if full or not self._meta or self._remote is None:
            self._meta = ss.fetch_sheet_metadata(params={"fields": (
                "sheets(properties(sheetId,title,hidden,gridProperties(rowCount,columnCount)),tables(tableId,name,range)),"
                "developerMetadata(metadataKey,metadataValue)")})
        titles = [s["properties"]["title"] for s in self._meta.get("sheets", [])]

        def read(mode: str) -> Dict[str, Any]:
            res = ss.values_batch_get([LB.quoted(t) for t in titles], params={"valueRenderOption": mode})
            return {t: vr.get("values", []) or [] for t, vr in zip(titles, res.get("valueRanges", []))}
        grids = read("FORMULA")
        return (self._meta, grids, read("UNFORMATTED_VALUE"), read("FORMATTED_VALUE")) if full else (self._meta, grids, None, None)

    def _fresh(self, full: bool = False) -> LB.LocalBook:
        """Google ning hozirgi holati (bitta yengil o'qish; tuzilma o'zgarmagan bo'lsa metadata qayta so'ralmaydi)."""
        meta, grids, seen, shown = self._fetch(full)
        prev = self._remote or self.book
        book = LB.build(meta, grids, seen, shown, prev)
        if not full and self._remote is not None:              # o'z yozuvlarimiz: qator soni va Table chegarasi
            for i, t in book.tabs.items():
                old = self._remote.tabs.get(i)
                if old is not None:
                    t.rows, t.cols, t.tables = old.rows, old.cols, old.tables
            for i, t in self._remote.tabs.items():
                if i not in book.tabs:                         # endi yaratilgan varaq: metadata yangilanadi
                    self._remote = None
                    return self._fresh(full)
        if not full and self._remote is not None and any(
                i in self._remote.tabs and t.last_row() < self._remote.tabs[i].last_row() for i, t in book.tabs.items()):
            self._remote, self._meta = None, {}                # qator kamaygan: Table chegaralari qayta o'qiladi
            return self._fresh(full)
        self._remote = book
        return book

    def _verify(self, book: LB.LocalBook) -> None:
        """To'liq o'qishda: bizning hisob Google nikidan farq qilgan ustun — bundan keyin Google qiymati."""
        book.distrust = set()
        for t in book.tabs.values():
            for r, row in enumerate(t.grid):
                for c, f in enumerate(row):
                    if not (isinstance(f, str) and f.startswith("=")) or (t.id, c) in book.distrust:
                        continue
                    a, b = t.cached(r, c), book.engine.value(t, r, c)
                    same = (abs(a - b) <= 1e-6 * max(1.0, abs(a)) if isinstance(a, (int, float)) and isinstance(b, (int, float))
                            else str(a) == str(b))
                    if not same:
                        logger.warning("🧮 %s!%s%d: Google %r, lokal %r — Google qiymati ishlatiladi", t.title,
                                       LB_col(c), r + 1, a, b)
                        book.distrust.add((t.id, c))
        book.engine.reset()

    def pull_sync(self, full: bool = False) -> bool:
        """Google dagi holat + yuborilmagan amallar = yangi nusxa. True — nusxa o'zgardi."""
        with self.client.remote_lock:
            full = full or time.monotonic() - self._full_at > FULL_EVERY
            remote = self._fresh(full)
            if full:
                self._verify(remote)
                self._full_at = time.monotonic()
            digest = hashlib.sha1(json.dumps([[t.title, t.grid] for t in remote.tabs.values()],
                                             ensure_ascii=False, default=str).encode()).hexdigest()
            with self._local:
                items = self.db.query("SELECT * FROM sync_queue WHERE status IN ('pending', 'processing', 'failed') ORDER BY id")
                if digest == self._hash and not full:
                    return False
                fresh = remote.clone()
                self.unapplied = sum(not self._rebase(fresh, it) for it in items)
                _log_manual(self.book, fresh)
                changed = {i for i, t in fresh.tabs.items() if i not in self.book.tabs or _differs(self.book.tabs[i], t)}
                changed |= set(self.book.tabs) - set(fresh.tabs)
                self.book.adopt(fresh)
                self._hash = digest
                if changed or full:
                    self.db.transaction(lambda c: self._store(c, changed if not full else changed | set(fresh.tabs), time.time()))
                if changed:
                    self.version += 1
            return bool(changed)

    def _rebase(self, book: LB.LocalBook, item: Any) -> bool:
        """Hali yuborilmagan amal Google holati ustiga qayta qo'yiladi. Qo'yilmasa — amal navbatda qoladi."""
        book.begin()
        try:
            if item["plan_json"]:
                for kind, body in json.loads(item["plan_json"])[item["step"]:]:
                    self._call(book, kind, body)
            else:
                self._apply(book, json.loads(item["payload_json"]))
            book.commit()
            return True
        except Exception:
            book.rollback()
            logger.warning("🔄 #%s (%s) yangi holat ustiga qo'yilmadi — navbatda saqlanadi", item["id"], item["action"],
                           exc_info=True)
            return False

    async def pull(self, full: bool = False) -> bool:
        try:
            changed = await asyncio.to_thread(self.pull_sync, full)
            self.pulled_at = time.monotonic()
        except Exception as exc:
            self.online = not transient(exc)
            logger.warning("🔄 Google Sheets dan yangilab bo'lmadi: %s", exc)
            return False
        if not self.online or self.db.query("SELECT 1 FROM sync_queue WHERE status = 'failed' AND last_error LIKE 'net:%' LIMIT 1"):
            self.online = True                                 # aloqa tiklandi — tarmoq sabab to'xtaganlar davom etadi
            self.db.transaction(lambda c: c.execute(
                "UPDATE sync_queue SET status = CASE WHEN plan_json IS NULL THEN 'pending' ELSE 'processing' END, attempts = 0, "
                "next_retry_at = 0 WHERE status = 'failed' AND last_error LIKE 'net:%'"))
        if changed and self.on_change is not None:
            self.on_change()
        return changed


def decode_kw(kw: Dict[str, Any], services: Dict[str, Any]) -> Dict[str, Any]:
    return {k: decode(v, services) for k, v in kw.items()}


LEDGER_PREFIXES = ("Приход", "Расход", "Долги магазинам", "Прочие расходы")


def _log_manual(old: LB.LocalBook, new: LB.LocalBook) -> None:
    """Jurnal varaqlarida Google Sheets ning o'zida qilingan o'chirish / tahrir — logda bitta qisqa qator.
    (Botning o'z yozuvlari `old` nusxada allaqachon bor, shuning uchun farqqa kirmaydi.)"""
    def rows(t: LB.Tab) -> Counter:
        return Counter(k for k in (tuple(str(v) for v in r if v not in ("", None)
                                         and not str(v).startswith("=")) for r in t.grid) if k)
    for i, t in new.tabs.items():
        before = old.tabs.get(i)
        if before is None or not t.title.startswith(LEDGER_PREFIXES):
            continue
        a, b = rows(before), rows(t)
        gone, came = sum((a - b).values()), sum((b - a).values())
        if gone or came:
            logger.info("🔄 Google Sheets da qo'lda o'zgarish: «%s» — %d qator o'chirildi/eskirdi, %d yangi/tahrirlandi",
                        t.title, gone, came)


def _differs(a: LB.Tab, b: LB.Tab) -> bool:
    def norm(t: LB.Tab) -> List[List[Any]]:
        out = []
        for row in t.grid[:t.last_row()]:
            row = list(row)
            while row and row[-1] in ("", None):
                row.pop()
            out.append(row)
        return out
    return a.title != b.title or norm(a) != norm(b)


def LB_col(c: int) -> str:
    from app.services.formulas import col_name
    return col_name(c)
