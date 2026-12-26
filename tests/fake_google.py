"""Soxta Google Sheets: lokal kitob dvigateli + tarmoq xatolari (javob yo'qolishi, 429) va chaqiruvlar hisobi."""
from app.services.formulas import Unsupported
from app.services.local_book import LocalBook, Tab


class ApiError(Exception):
    def __init__(self, code):
        super().__init__(f"HTTP {code}")
        self.code = code


class FakeGoogle(LocalBook):
    is_local = False

    def __init__(self):
        super().__init__()
        self.reads = self.writes = 0
        self.fail = []                      # [("before" | "after", kod)] — keyingi yozuvlar uchun navbat
        self.down = False

    # ---- urug' ----
    def seed(self, title, rows, table=None, total=1000):
        sid = 100 + len(self.tabs)
        t = self.tabs[sid] = Tab(self, sid, title, total, max(26, max(len(r) for r in rows)))
        for r, row in enumerate(rows):
            for c, v in enumerate(row):
                t.put(r, c, v)
        if table:
            t.tables = [{"tableId": f"t{sid}", "name": table, "range": {
                "startRowIndex": 0, "endRowIndex": len(rows), "startColumnIndex": 0, "endColumnIndex": len(rows[0])}}]
        self.engine.reset()
        return t

    def rows(self, title, mode="UNFORMATTED"):
        return self.sheet(title).rect(0, None, 0, None, mode)

    # ---- tarmoq ----
    def _read(self):
        if self.down:
            raise ConnectionError("network is unreachable")
        self.reads += 1

    def _write(self, fn, body):
        if self.down:
            raise ConnectionError("network is unreachable")
        when, code = self.fail.pop(0) if self.fail else (None, 0)
        if when == "before":
            raise ApiError(code)
        self.writes += 1
        self.calls = []
        out = fn(body)
        if when == "after":                  # Google bajardi, lekin javob yo'lda yo'qoldi
            raise ConnectionError("response lost")
        return out

    def fetch_sheet_metadata(self, params=None):
        self._read()
        return super().fetch_sheet_metadata(params)

    def values_batch_get(self, ranges, params=None):
        self._read()
        return super().values_batch_get(ranges, params)

    def values_batch_update(self, body):
        return self._write(super().values_batch_update, body)

    def values_batch_clear(self, body):
        return self._write(super().values_batch_clear, body)

    def batch_update(self, body):
        return self._write(super().batch_update, body)

    def _rq_deleteDeveloperMetadata(self, b):
        key = b["dataFilter"]["developerMetadataLookup"]["metadataKey"]
        self.metadata = [m for m in self.metadata if m.get("metadataKey") != key]

    def _rq_updateSheetProperties(self, b):
        try:
            super()._rq_updateSheetProperties(b)
        except Unsupported:
            t = self.tabs[b["properties"]["sheetId"]]
            old, t.title = t.title, b["properties"]["title"]
            for x in self.tabs.values():
                x.grid = [[v.replace(f"'{old}'!", f"'{t.title}'!") if isinstance(v, str) and v.startswith("=") else v
                           for v in r] for r in x.grid]
        self.engine.reset()
