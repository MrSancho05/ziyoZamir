"""🥗 Oziq-ovqat xaridlari — `tx_id` bilan 3 varaq + SQLite atomar sinxroni.

Har bir xarid = bitta tranzaksiya (`food_tx`, tx_id masalan «A1B2C3»):
* «Магазин {yil}» — shu kun katagidagi summa = kunning barcha xaridlari yig'indisi (bir kunda bir nechta xarid —
  QO'SHILADI, ustiga yozilmaydi); katak izohida (Note) har bir xarid: vaqt, summa, izoh, kim, #tx_id;
* «Долги магазинам {yil}» — «Озиқ-овқат» do'koniga alohida qator (SQLite `supplier_debts.tx_id` = tx_id);
* «Баланс магазинов {yil}» — SUMIFS formulalari orqali o'z-o'zidan.
Tahrirlash (summa / o'tgan sana) va o'chirish tx_id bo'yicha uchala joyda bir vaqtda bajariladi.

Menyu orqali kun summasi to'g'ridan-to'g'ri o'zgarsa (`ShopService.set_day/adjust_day/clear_day`) —
`day_changed()` tranzaksiyalarni shu summaga moslaydi (ortsa — yangi xarid, kamaysa — oxirgisidan kamaytiriladi)."""
from __future__ import annotations

import asyncio
import logging
import secrets
import time
from datetime import date, datetime
from typing import Any, Dict, List, Optional

from app.services import actor
from app.utils.formatting import format_uzs
from app.services.debt_text import SHOP_TAG, is_shop_entry
from app.services.food_report import plain_description
from app.services.resolve import FOOD_STORE

logger = logging.getLogger(__name__)
EPS = 0.5
SCHEMA = """
CREATE TABLE IF NOT EXISTS food_tx (
    tx_id               TEXT PRIMARY KEY,
    day                 TEXT NOT NULL,
    amount              REAL NOT NULL,
    description         TEXT,
    who                 TEXT,
    created_at          INTEGER NOT NULL,
    created_by_user_id  INTEGER,
    created_by_name     TEXT,
    created_by_username TEXT,
    created_by_phone    TEXT,
    debt_id             INTEGER
)"""
DEFAULT_DESC = "Oziq-ovqat"
MANUAL_DESC = "Kun summasi (menyu)"
SHEET_DESC = "Магазин varag'idan"
SHEET_WHO = "Магазин"
LEGACY_DESC = "Avvalgi yozuv"


def new_tx_id() -> str:
    return secrets.token_hex(3).upper()


def ledger_description(desc: str, tx_id: str) -> str:
    return f"{(desc or DEFAULT_DESC).strip()[:150]} #{tx_id}{SHOP_TAG}"


def _money(v: float) -> str:
    return format_uzs(v)


class FoodLedger:
    def __init__(self, db, shop, debts, tz=None) -> None:
        self._db, self._shop, self._debts, self._tz = db, shop, debts, tz
        self._lock = asyncio.Lock()
        self._ready = False
        self.bot = None                     # 🔔 main.py: Boss xabarlari uchun
        self.repo = None

    # ---------- SQLite ----------
    async def ensure(self) -> None:
        if not self._ready:
            await self._db.execute(SCHEMA)
            self._ready = True

    async def txs(self, day: date) -> List[Dict[str, Any]]:
        await self.ensure()
        rows = await self._db.fetchall("SELECT * FROM food_tx WHERE day = ? ORDER BY created_at, rowid",
                                       (day.isoformat(),))
        return [dict(r) for r in rows]

    async def tx(self, tx_id: str) -> Optional[Dict[str, Any]]:
        await self.ensure()
        r = await self._db.fetchone("SELECT * FROM food_tx WHERE tx_id = ?", (str(tx_id).upper().lstrip("#"),))
        return dict(r) if r else None

    async def _insert(self, day: date, amount: float, desc: str, who: str, debt_id: Optional[int],
                      tx_id: Optional[str] = None) -> Dict[str, Any]:
        a = actor.current()
        row = {"tx_id": tx_id or new_tx_id(), "day": day.isoformat(), "amount": float(amount),
               "description": desc, "who": who, "created_at": int(time.time()), "created_by_user_id": a.user_id,
               "created_by_name": a.name or who, "created_by_username": a.username or None,
               "created_by_phone": a.phone or None, "debt_id": debt_id}
        await self._db.execute(
            "INSERT INTO food_tx (tx_id, day, amount, description, who, created_at, created_by_user_id, "
            "created_by_name, created_by_username, created_by_phone, debt_id) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            tuple(row.values()))
        return row

    # ---------- qarz qatori ----------
    async def _debt_add(self, day: date, amount: float, desc: str, who: str, tx_id: str) -> Optional[int]:
        await self._debts.ensure_food_store()
        await self._debts.purchase(day, FOOD_STORE, ledger_description(desc, tx_id), float(amount), who, tx_id=tx_id)
        e = await self._debts.entry_by_tx(tx_id)
        return e.id if e else None

    async def _debt_entry(self, t: Dict[str, Any]):
        e = await self._debts.entry_by_tx(t["tx_id"])
        if e is None and t.get("debt_id"):
            e = await self._debts.entry(int(t["debt_id"]))
        return e

    async def _debt_delete(self, t: Dict[str, Any]) -> None:
        e = await self._debt_entry(t)
        if e is not None:
            await self._debts.delete_entry(e.id)

    async def _debt_edit(self, t: Dict[str, Any], amount: float, day: Optional[date] = None,
                         desc: Optional[str] = None) -> None:
        e = await self._debt_entry(t)
        if e is None:
            nid = await self._debt_add(day or date.fromisoformat(t["day"]), amount, desc or t["description"],
                                       t["who"] or "", t["tx_id"])
            await self._db.execute("UPDATE food_tx SET debt_id = ? WHERE tx_id = ?", (nid, t["tx_id"]))
            return
        await self._debts.edit_entry(e.id, amount=float(amount), day=day,
                                     description=ledger_description(desc, t["tx_id"]) if desc is not None else None)

    # ---------- Магазин ----------
    async def _sheet_total(self, day: date) -> float:
        found = await self._shop.get_day(day)
        return float(found[1]) if found and found[0] and found[1] is not None else 0.0

    async def _sheet_set(self, day: date, total: float) -> None:
        from app.services.shop import _FOOD_BUSY
        token = _FOOD_BUSY.set(True)
        try:
            if total > EPS:
                await self._shop.set_day(day, int(round(total)), True)
            elif await self._sheet_total(day) > 0:
                await self._shop.clear_day(day)
        finally:
            _FOOD_BUSY.reset(token)

    async def _write_note(self, day: date) -> None:
        try:
            rows = await self.txs(day)
            lines = []
            for t in rows:
                at = datetime.fromtimestamp(int(t["created_at"]), self._tz).strftime("%d.%m %H:%M")
                lines.append(f"{at} — {_money(t['amount'])} — {t['description'] or DEFAULT_DESC}"
                             f" ({t['who'] or '—'}) #{t['tx_id']}")
            if rows:
                lines.append(f"Итого: {_money(sum(t['amount'] for t in rows))}")
            await self._shop.set_note(day, "\n".join(lines))
        except Exception:
            logger.warning("Магазин katagi izohini yozib bo'lmadi: %s", day, exc_info=True)

    # ---------- moslash ----------
    async def _adopt_legacy(self, day: date) -> None:
        """v23 dagi kunlik «· Магазин» qarz qatorlari (tx_id siz) — tranzaksiya sifatida bog'lanadi."""
        known = {t["tx_id"] for t in await self.txs(day)}
        entries = [e for e in await self._debts.entries(FOOD_STORE, day=day, limit=10_000)
                   if is_shop_entry(e) and e.purchase > 0]
        linked = await self._debts.tx_ids([e.id for e in entries])
        for e in sorted(entries, key=lambda e: e.id):
            if linked.get(e.id) in known:
                continue
            tx_id = linked.get(e.id) or new_tx_id()
            await self._insert(day, e.purchase, plain_description(e.description) or LEGACY_DESC, e.who, e.id, tx_id)
            await self._debts.set_tx(e.id, tx_id)

    async def _reconcile(self, day: date, total: float, who: str, desc: str) -> List[tuple]:
        """Tranzaksiyalar yig'indisi = `total`. Qaytaradi: [(hodisa, summa)] — Boss xabari uchun."""
        await self._adopt_legacy(day)
        rows = await self.txs(day)
        cur = sum(t["amount"] for t in rows)
        events: List[tuple] = []
        if total <= EPS:
            for t in rows:
                await self._debt_delete(t)
                await self._db.execute("DELETE FROM food_tx WHERE tx_id = ?", (t["tx_id"],))
            if cur > EPS:
                events.append(("del", cur))
        elif total > cur + EPS:
            add = total - cur
            tx_id = new_tx_id()
            debt_id = await self._debt_add(day, add, desc, who, tx_id)
            await self._insert(day, add, desc, who, debt_id, tx_id)
            events.append(("add", add))
        elif total < cur - EPS:
            excess = cur - total
            for t in reversed(rows):                         # oxirgi xariddan boshlab kamaytiriladi
                if excess <= EPS:
                    break
                if t["amount"] <= excess + EPS:
                    await self._debt_delete(t)
                    await self._db.execute("DELETE FROM food_tx WHERE tx_id = ?", (t["tx_id"],))
                    excess -= t["amount"]
                else:
                    left = t["amount"] - excess
                    await self._debt_edit(t, left)
                    await self._db.execute("UPDATE food_tx SET amount = ? WHERE tx_id = ?", (left, t["tx_id"]))
                    excess = 0
            events.append(("edit", cur, total))
        return events

    # ---------- ochiq API ----------
    async def add(self, day: date, amount: float, description: str = "", who: str = "",
                  notify: bool = True) -> Dict[str, Any]:
        """➕ Yangi xarid: kun summasiga QO'SHILADI, katak izohiga yoziladi, qarz qatori (tx_id) yaratiladi."""
        from app.services import audit_trail, undo
        await self.ensure()
        who = who or actor.current().label
        desc = " ".join(str(description or "").split())[:150] or DEFAULT_DESC
        async with self._lock:
            with audit_trail.quiet(), undo.nested():
                old = await self._sheet_total(day)
                await self._reconcile(day, old, who, LEGACY_DESC)        # varaqdagi oldingi summa bog'lanadi
                tx_id = new_tx_id()
                debt_id = await self._debt_add(day, amount, desc, who, tx_id)
                row = await self._insert(day, amount, desc, who, debt_id, tx_id)
                total = sum(t["amount"] for t in await self.txs(day))
                await self._sheet_set(day, total)
            await self._write_note(day)
        undo.note(k="food", tx=tx_id)
        await audit_trail.log("food_add", day.isoformat(), {"tx_id": tx_id, "amount": amount, "description": desc,
                                                            "day_total": total})
        if notify:
            await self._notify("add", day, amount, who, desc)
        row["day_total"] = total
        return row

    async def delete(self, tx_id: str, who: str = "", notify: bool = True) -> Optional[Dict[str, Any]]:
        """🗑 Xarid bekor: Магазин summasidan ayiriladi, izoh yangilanadi, qarz qatori o'chiriladi."""
        from app.services import audit_trail
        t = await self.tx(tx_id)
        if t is None:
            return None
        day = date.fromisoformat(t["day"])
        who = who or actor.current().label
        async with self._lock:
            with audit_trail.quiet():
                await self._debt_delete(t)
                await self._db.execute("DELETE FROM food_tx WHERE tx_id = ?", (t["tx_id"],))
                await self._sheet_set(day, sum(x["amount"] for x in await self.txs(day)))
            await self._write_note(day)
        await audit_trail.log("food_del", t["day"], {"tx_id": t["tx_id"], "amount": t["amount"]})
        if notify:
            await self._notify("del", day, t["amount"], who)
        return t

    async def edit(self, tx_id: str, amount: Optional[float] = None, day: Optional[date] = None,
                   description: Optional[str] = None, who: str = "", notify: bool = True) -> Optional[Dict[str, Any]]:
        """✏️ Summa / sana (o'tgan kunga ko'chirish) / izoh — uchala joyda bir vaqtda."""
        from app.services import audit_trail
        t = await self.tx(tx_id)
        if t is None:
            return None
        old_day = date.fromisoformat(t["day"])
        new_day = day or old_day
        new_amount = float(amount) if amount is not None else float(t["amount"])
        desc = description if description is not None else t["description"]
        who = who or actor.current().label
        async with self._lock:
            with audit_trail.quiet():
                if new_day != old_day:
                    await self._reconcile(new_day, await self._sheet_total(new_day), who, LEGACY_DESC)
                await self._debt_edit(t, new_amount, new_day if new_day != old_day else None,
                                      desc if description is not None else None)
                await self._db.execute("UPDATE food_tx SET amount = ?, day = ?, description = ? WHERE tx_id = ?",
                                       (new_amount, new_day.isoformat(), desc, t["tx_id"]))
                for d in {old_day, new_day}:
                    await self._sheet_set(d, sum(x["amount"] for x in await self.txs(d)))
            for d in {old_day, new_day}:
                await self._write_note(d)
        await audit_trail.log("food_edit", new_day.isoformat(), {"tx_id": t["tx_id"], "old": t["amount"],
                                                                 "amount": new_amount, "old_day": t["day"]})
        if notify:
            await self._notify("edit", new_day, new_amount, who, old=t["amount"])
        return await self.tx(t["tx_id"])

    async def day_changed(self, day: date, total) -> list:
        """Menyu / AI kun summasini to'g'ridan-to'g'ri o'zgartirdi — tranzaksiyalar va qarz shunga moslanadi."""
        from app.services import audit_trail
        await self.ensure()
        who = actor.current().label
        async with self._lock:
            with audit_trail.quiet():
                events = await self._reconcile(day, float(total or 0), who, MANUAL_DESC)
            await self._write_note(day)
        # 🔕 menyu kun summasi — o'zining kunlik hisoboti / tuzatish xabari bor; bu yerda Bossga takrorlanmaydi
        return events

    # ---------- 📄 Магазин varag'i — asosiy manba ----------
    async def _ledger_sums(self, start: date, end: date) -> Dict[date, float]:
        """Kun -> tranzaksiyalar yig'indisi + hali bog'lanmagan eski (v23) «· Магазин» qarz qatorlari."""
        await self.ensure()
        out: Dict[date, float] = {}
        for r in await self._db.fetchall("SELECT day, SUM(amount) AS s FROM food_tx WHERE day BETWEEN ? AND ? "
                                         "GROUP BY day", (start.isoformat(), end.isoformat())):
            out[date.fromisoformat(r["day"])] = float(r["s"] or 0)
        s, e = start.isoformat(), end.isoformat()
        mirrors = [x for x in await self._debts.entries(FOOD_STORE, limit=10_000_000)
                   if s <= x.day <= e and x.purchase > 0 and is_shop_entry(x)]
        linked = await self._debts.tx_ids([x.id for x in mirrors]) if mirrors else {}
        for x in mirrors:
            if not linked.get(x.id):
                d = date.fromisoformat(x.day)
                out[d] = out.get(d, 0.0) + float(x.purchase)
        return out

    async def pending(self, per_day: Dict[date, float], start: date, end: date,
                      skip_months=()) -> Dict[date, float]:
        """Varaqdagi kun summasi qarz hisobida hali yo'q (yoki farq qiladi): kun -> (varaq − hisob).
        Dashboard buni darhol qo'shadi; fon sinxroni esa qarz qatorlarini yaratadi."""
        skip = set(skip_months or ())
        led = await self._ledger_sums(start, end)
        out: Dict[date, float] = {}
        for d in set(per_day) | set(led):
            if not (start <= d <= end) or (d.year, d.month) in skip:
                continue
            diff = float(per_day.get(d) or 0) - led.get(d, 0.0)
            if abs(diff) > EPS:
                out[d] = diff
        return out

    async def sync_sheet(self, per_day: Dict[date, float], start: date, end: date, skip_months=(),
                         limit: int = 10) -> List[date]:
        """📄 «Магазин {yil}» — asosiy manba: har bir 0 dan katta katak = 🔴 faol oziq-ovqat qarzi.
        Varaqda qo'lda kiritilgan / o'zgartirilgan / o'chirilgan summalar «Долги магазинам» va «Баланс
        магазинов» ga ko'chiriladi (bir martada `limit` kun — Google kvotasi uchun; eng eski kundan)."""
        from app.services import audit_trail, cache_bus
        todo = sorted(await self.pending(per_day, start, end, skip_months))[:max(0, limit)]
        done: List[date] = []
        for d in todo:
            try:
                async with self._lock:
                    with audit_trail.quiet():
                        await self._reconcile(d, float(per_day.get(d) or 0), SHEET_WHO, SHEET_DESC)
                    await self._write_note(d)
                done.append(d)
            except Exception:
                logger.exception("🥗 Магазин katagini qarzga ko'chirib bo'lmadi: %s", d)
                break                                        # kvota / tarmoq — keyingi aylanishda davom etadi
        if done:
            logger.info("🥗 Магазин -> Долги: %d kun sinxronlandi (%s ... %s)", len(done), done[0], done[-1])
            cache_bus.invalidate_all()
        return done

    # ---------- 🔔 Boss ----------
    async def _notify(self, kind: str, day: date, amount: float, who: str, desc: str = "",
                      old: Optional[float] = None) -> None:
        if self.bot is None or self.repo is None:
            return
        from app.services.notify import boss_muted
        if boss_muted():
            return
        from app.services.workdays import quiet_today
        if not actor.current().user_id and await quiet_today():   # 📅 dam kuni: fonda topilgan o'zgarish — jim
            return
        try:
            from app.core.permissions import Role
            u = await self.repo.get(actor.current().user_id) if actor.current().user_id else None
            if u is not None and u.role == Role.BOSS:
                return                                       # Bossning o'z amali — o'ziga qaytarilmaydi
            from app.services import notices
            from app.services.boss_reports import send_to_bosses

            def build(t: Dict[str, str], lang: str) -> str:
                iso = day.isoformat()
                if kind == "add":
                    return notices.food_added(t, iso, amount, who, desc if desc not in (DEFAULT_DESC, MANUAL_DESC) else "")
                if kind == "del":
                    return notices.food_removed(t, iso, amount, who)
                return t["nt_food_edit"].format(date=notices.ru_date(iso), old=notices.money(old),
                                                new=notices.money(amount), who=notices.esc(who))
            await send_to_bosses(self.bot, self.repo, build)
        except Exception:
            logger.exception("Oziq-ovqat xabarini Bossga yuborib bo'lmadi")
