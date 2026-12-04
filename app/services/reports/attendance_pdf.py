"""📅 Davomat PDF — Executive Premium dizayn (DejaVu Sans, `html.unescape`).

Avvalgi «0 | 1 | 0» (emoji sarlavhalar shriftda yo'q edi -> ustunlar nomsiz qolardi) o'rniga:
* sarlavha bandi: ZIYO ZAMIR MCHJ · Davomat hisoboti · davr · yaratilgan vaqt;
* KPI kartalari: Jami xodimlar · Kelganlar · Kelmaganlar · Umumiy davomat %;
* jadval: № · Xodim F.I.Sh · Kelgan · Kelmagan · Davomat % · Bugungi holat (Kelgan / Kelmagan / Belgilanmagan);
* zebra qatorlar, raqamlar o'ngda, qalin «JAMI / ИТОГО» yakuniy qatori."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence

CAME, ABSENT, EXCUSED, NONE = "came", "absent", "excused", "none"


@dataclass(frozen=True)
class WorkerRow:
    name: str
    came: int
    absent: int
    excused: int = 0

    @property
    def missed(self) -> int:
        return self.absent + self.excused

    @property
    def pct(self) -> Optional[float]:
        days = self.came + self.missed
        return round(100.0 * self.came / days, 1) if days else None


def status_from_mark(mark: Optional[str]) -> str:
    """Jadval belgisi -> holat: «+» keldi, «-» kelmadi, «S» / «С» sababli, bo'sh — belgilanmagan."""
    from app.services.attendance_grid import EXCUSED as S, MINUS, PLUS
    m = str(mark or "").strip().upper()
    if m == PLUS:
        return CAME
    if m == MINUS:
        return ABSENT
    if m in (S, "С"):
        return EXCUSED
    return NONE


def _pct(x: Optional[float]) -> str:
    return "—" if x is None else (f"{x:.1f}".rstrip("0").rstrip(".") + "%")


def summary(workers: Sequence[WorkerRow], today: Optional[Dict[str, str]] = None) -> Dict[str, object]:
    """KPI: bugungi holat bo'lsa — bugun kelgan / kelmaganlar soni; aks holda davr bo'yicha kishi-kunlar."""
    came = sum(w.came for w in workers)
    missed = sum(w.missed for w in workers)
    total_pct = round(100.0 * came / (came + missed), 1) if came + missed else None
    if today:
        k_came = sum(1 for w in workers if today.get(w.name) == CAME)
        k_abs = sum(1 for w in workers if today.get(w.name) in (ABSENT, EXCUSED))
    else:
        k_came, k_abs = came, missed
    return {"workers": len(workers), "came": k_came, "absent": k_abs, "pct": total_pct,
            "came_days": came, "missed_days": missed}


def build_attendance_pdf(t: Dict[str, str], workers: Sequence[WorkerRow], period_label: str,
                         today: Optional[Dict[str, str]] = None, tz=None) -> bytes:
    from app.services.reports.executive import TOTAL_LABEL, Pill, build_exec_pdf
    s = summary(workers, today)
    kpis = [(t["att_kpi_total"], str(s["workers"])),
            (t["att_kpi_came_today"] if today else t["att_kpi_came"], str(s["came"])),
            (t["att_kpi_absent_today"] if today else t["att_kpi_absent"], str(s["absent"])),
            (t["att_kpi_pct"], _pct(s["pct"]))]
    badge = {CAME: ("ok", t["att_st_came"]), ABSENT: ("out", t["att_st_absent"]),
             EXCUSED: ("low", t["att_st_excused"]), NONE: ("none", t["att_st_none"])}
    rows: List[List[object]] = []
    for i, w in enumerate(sorted(workers, key=lambda w: w.name.casefold()), 1):
        kind, label = badge[(today or {}).get(w.name, NONE)]
        rows.append([str(i), w.name, str(w.came), str(w.missed), _pct(w.pct), Pill(kind, label)])
    total = ["", TOTAL_LABEL, str(s["came_days"]), str(s["missed_days"]), _pct(s["pct"]), ""]
    headers = ["№", t["att_col_name"], t["att_col_came"], t["att_col_absent"], t["att_col_pct"], t["att_col_today"]]
    widths = [28, 199, 66, 70, 76, 100]
    return build_exec_pdf(t["att_pdf_title"], "", kpis,
                          [{"headers": headers, "rows": rows, "widths": widths, "right_cols": (0, 2, 3, 4),
                            "total": total}],
                          tz=tz, page_fmt=t.get("pdf_page", "Sahifa {n} / {total}"),
                          period=t["att_pdf_period"].format(period=period_label),
                          footer_note=t["att_pdf_note"])
