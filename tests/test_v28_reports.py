"""v28 Phase 3: Executive Premium PDF (davomat va boshqalar), Excel-tayyor CSV, ixcham xabarlar.
unittest; `python tests/test_v28_reports.py <repo>`."""
import csv
import io
import sys
import unittest
from datetime import date
from pathlib import Path

REPO = sys.argv[1] if len(sys.argv) > 1 and __import__("os").path.isdir(sys.argv[1] + "/app") else "."
sys.path.insert(0, REPO)
from app.locales.texts import get_texts  # noqa: E402
from app.services import ai_lists  # noqa: E402
from app.services.reports import attendance_pdf as ap  # noqa: E402
from app.services.reports.pdf import register_fonts  # noqa: E402

register_fonts(Path(REPO) / "assets" / "fonts")


def pdf_text(data: bytes) -> str:
    try:
        from pypdf import PdfReader
    except ImportError:
        return ""
    return "\n".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(data)).pages)


WORKERS = [ap.WorkerRow("Ali Valiyev", 20, 1, 1), ap.WorkerRow("Sardor Karimov", 18, 4, 0),
           ap.WorkerRow("Bobur O&#x27;ktamov", 0, 0, 0)]
TODAY = {"Ali Valiyev": ap.CAME, "Sardor Karimov": ap.ABSENT}


class T1Attendance(unittest.TestCase):
    def test_status_from_mark(self):
        self.assertEqual([ap.status_from_mark(m) for m in ("+", "-", "S", "С", None, "")],
                         [ap.CAME, ap.ABSENT, ap.EXCUSED, ap.EXCUSED, ap.NONE, ap.NONE])

    def test_summary(self):
        s = ap.summary(WORKERS, TODAY)
        self.assertEqual((s["workers"], s["came"], s["absent"]), (3, 1, 1))
        self.assertEqual((s["came_days"], s["missed_days"]), (38, 6))
        self.assertAlmostEqual(s["pct"], 86.4)
        self.assertEqual(ap.summary(WORKERS)["came"], 38)            # bugun yo'q — kishi-kunlar
        self.assertIsNone(WORKERS[2].pct)

    def test_pdf_has_labels_kpis_and_total(self):
        for lang in ("uz", "ru", "cyrl"):
            t = get_texts(lang)
            data = ap.build_attendance_pdf(t, WORKERS, "01.12.2026 — 04.12.2026", TODAY)
            self.assertTrue(data.startswith(b"%PDF"))
            text = pdf_text(data)
            if not text:
                continue                                              # pypdf yo'q — faqat yaratilishi tekshirildi
            for key in ("att_col_name", "att_col_came", "att_col_pct", "att_kpi_total", "att_kpi_pct", "att_st_none"):
                self.assertIn(t[key].split()[0], text, (lang, key))
            self.assertIn("ZIYO", text.replace(" ", ""))   # sarlavha harflari oraliq bilan chiziladi
            self.assertIn("JAMI / ИТОГО", text)
            self.assertIn("86.4%", text)
            self.assertIn("O'ktamov", text)                          # html.unescape
            self.assertNotIn("&#x27;", text)


class T2Lists(unittest.TestCase):
    def lst(self):
        lst = ai_lists.from_rows("Boshqa xarajatlar", ["Sana", "Izoh", "Summa"],
                                 [["2026-12-01", "Benzin", 500000], ["2026-12-02", "Taksi", 1250000]],
                                 lambda r: str(r), "boshqa")
        lst.period = "01.12.2026 — 04.12.2026"
        return lst

    def test_csv_excel_ready(self):
        raw = ai_lists.to_csv(self.lst())
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))                 # utf-8-sig
        rows = list(csv.reader(io.StringIO(raw.decode("utf-8-sig"))))
        self.assertEqual(rows[2], ["№", "Sana", "Izoh", "Summa"])
        self.assertEqual(rows[3][3], "500,000 uzs")
        self.assertEqual(rows[-1][0], "JAMI")
        self.assertEqual(rows[-1][3], "1,750,000 uzs")

    def test_csv_emoji_headers_not_empty(self):
        lst = ai_lists.from_rows("x", ["✅", "Ism"], [[1, "a"]], str, "x")
        rows = list(csv.reader(io.StringIO(ai_lists.to_csv(lst).decode("utf-8-sig"))))
        self.assertTrue(all(h for h in rows[2]))

    def test_pdf_total_row(self):
        data = ai_lists.to_pdf(self.lst(), None, get_texts("uz"))
        self.assertTrue(data.startswith(b"%PDF"))
        text = pdf_text(data)
        if text:
            self.assertIn("JAMI / ИТОГО", text)
            self.assertIn("1,750,000 uzs", text)
            self.assertIn("01.12.2026", text)

    def test_attendance_list_uses_premium_pdf(self):
        from zoneinfo import ZoneInfo
        from app.services.ai_agent import AIAgent
        agent = AIAgent("", "", ZoneInfo("Asia/Tashkent"))
        res = {"period": ["2026-12-01", "2026-12-04"], "today_status": TODAY,
               "workers": [{"name": w.name, "came": w.came, "absent": w.absent, "excused": w.excused} for w in WORKERS]}
        lst = agent._list_for("attendance_summary", res, "uz")
        t = get_texts("uz")
        self.assertEqual(lst.columns, [t["att_col_name"], t["att_col_came"], t["att_col_absent"], t["att_col_pct"]])
        self.assertIsNotNone(lst.pdf)
        self.assertEqual(lst.period, "01.12.2026 — 04.12.2026")
        self.assertTrue(ai_lists.to_pdf(lst, None, t).startswith(b"%PDF"))


class T3Csv(unittest.TestCase):
    def test_deficit_csv_jami(self):
        from app.models import DeficitItem
        from app.services.reports.csv_report import build_all_products_csv
        items = [DeficitItem(name="Петля", stock=1, norm=5, is_deficit=True),
                 DeficitItem(name="Шуруп", stock=9, norm=5, is_deficit=False)]
        raw = build_all_products_csv(items, get_texts("uz"), "uz")
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))
        last = list(csv.reader(io.StringIO(raw.decode("utf-8-sig"))))[-1]
        self.assertEqual(last[:2], ["JAMI", "2"])


class T4Notices(unittest.TestCase):
    def test_flows_daily_is_short(self):
        from types import SimpleNamespace
        from app.services.boss_reports import format_flows_daily
        from app.services.flows_grid import FlowRow
        rows = [FlowRow(label=f"Tovar {i}", qty=1, price=500000, amount=500000, text="") for i in range(25)]
        d = SimpleNamespace(sheet_found=True, new_rows=rows, cols_found=True)
        text = format_flows_daily(get_texts("uz"), date(2026, 12, 4), {"inflow": d, "outflow": d},
                                  {"inflow": "Приход", "outflow": "Расход"})
        self.assertLessEqual(len([x for x in text.splitlines() if x.strip()]), 13)
        self.assertIn("500,000 uzs", text)
        self.assertIn("12,500,000 uzs", text)

    def test_alert_templates_short(self):
        for lang in ("uz", "ru", "cyrl"):
            t = get_texts(lang)
            for key in ("debt_alert_purchase", "debt_alert_paid", "ox_food_saved", "nt_debt_del"):
                if key in t:
                    self.assertLessEqual(len(str(t[key]).splitlines()), 6, (lang, key))


if __name__ == "__main__":
    res = unittest.main(argv=[sys.argv[0], "-v"], exit=False).result
    print(f"test_v28_reports {'OK' if res.wasSuccessful() else 'FAIL'} ({res.testsRun} tests, "
          f"{len(res.failures)} failures, {len(res.errors)} errors)")
    sys.exit(0 if res.wasSuccessful() else 1)
