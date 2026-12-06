"""Tests for the DESNZ and EIA Brent loader. No network and no BigQuery: both are faked."""

import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "collector"))
import cloud_job as cj  # noqa: E402
import fuel_finder_snapshot as ff  # noqa: E402
import reference_data as rd  # noqa: E402

HEADER = [
    "Date",
    "ULSP (Ultra low sulphur unleaded petrol) Pump price in pence/litre",
    "ULSD (Ultra low sulphur diesel) Pump price in pence/litre",
    "ULSP (Ultra low sulphur unleaded petrol) Duty rate in pence/litre",
    "ULSD (Ultra low sulphur diesel) Duty rate in pence/litre",
    "ULSP (Ultra low sulphur unleaded petrol) VAT percentage rate",
    "ULSD (Ultra low sulphur diesel) VAT percentage rate",
]
TODAY = date(2026, 12, 6)


def desnz_file(weeks, end, sep="\t", bom=True):
    lines = [sep.join(HEADER)]
    for i in range(weeks):
        d = end - timedelta(weeks=weeks - 1 - i)
        lines.append(sep.join([d.strftime("%d/%m/%Y"), "157.47", "190.02", "52.95", "52.95", "20", "20"]))
    return ("﻿" if bom else "") + "\n".join(lines) + "\n"


def brent_page(start, n, total):
    return {
        "response": {
            "total": total,
            "data": [
                {"period": (start + timedelta(days=i)).isoformat(), "series": "RBRTE", "value": 72.5, "units": "$/BBL"}
                for i in range(n)
            ],
        }
    }


class Resp:
    def __init__(self, status, body=None, text="", encoding="utf-8-sig"):
        self.status_code = status
        self._body = body
        self.content = text.encode(encoding)
        self.text = self.content.decode("latin-1")  # what requests guesses with no charset
        self.headers = {}

    def json(self):
        return self._body


class FakeSession:
    def __init__(self, desnz_end=TODAY - timedelta(days=6), brent_end=TODAY - timedelta(days=5), brent_total=9_200):
        self.desnz_end = desnz_end
        self.brent_end = brent_end
        self.brent_total = brent_total
        self.eia_calls = []

    def get(self, url, params=None, timeout=None):
        if url == rd.GOVUK_CONTENT_API:
            return Resp(200, {"details": {"attachments": [  # GOV.UK lists the newer file first
                {"content_type": "text/csv", "url": "https://x/new.csv"},
                {"content_type": "text/csv", "url": "https://x/old.csv"},
                {"content_type": "application/xml", "url": "https://x/data.xml"},
            ]}})
        if url == "https://x/old.csv":
            return Resp(200, text=desnz_file(700, self.desnz_end - timedelta(weeks=470), sep=","))
        if url == "https://x/new.csv":
            return Resp(200, text=desnz_file(470, self.desnz_end), encoding="utf-16")
        if url == rd.EIA_BRENT_URL:
            self.eia_calls.append(params)
            offset = params["offset"]
            start = self.brent_end - timedelta(days=self.brent_total - 1)
            n = min(rd.EIA_PAGE_SIZE, self.brent_total - offset)
            return Resp(200, brent_page(start + timedelta(days=offset), n, self.brent_total))
        raise AssertionError(url)


class FakeStore:
    def __init__(self):
        self.replaced = {}

    def replace(self, table, schema, rows):
        names = {n for n, _, _ in schema}
        for row in rows:
            assert set(row) <= names, set(row) - names
        self.replaced[table] = rows

    def ref_table_id(self, table):
        return f"p.raw_reference.{table}"


@pytest.fixture(autouse=True)
def setup(monkeypatch):
    monkeypatch.setattr(rd.time, "sleep", lambda s: None)
    monkeypatch.setattr(ff, "load_dotenv_if_present", lambda: None)
    monkeypatch.setenv("EIA_API_KEY", "test-key")


def test_parse_desnz_handles_tabs_commas_and_bom():
    for sep, bom in (("\t", True), (",", False)):
        rows = rd.parse_desnz(desnz_file(3, TODAY, sep=sep, bom=bom))
        assert len(rows) == 3
        assert rows[-1]["week_date"] == TODAY.strftime("%d/%m/%Y")
        assert rows[-1]["petrol_pump_ppl"] == "157.47"
        assert rows[-1]["diesel_vat_pct"] == "20"


def test_parse_desnz_fails_loudly_if_a_column_disappears():
    text = desnz_file(3, TODAY).replace("Duty rate", "Tax")
    with pytest.raises(ff.CollectorError, match="no column"):
        rd.parse_desnz(text)


def test_run_reference_loads_both_tables_with_paging():
    store, session = FakeStore(), FakeSession()
    counts = rd.run_reference(store, session=session, today=TODAY)
    assert len(store.replaced[rd.DESNZ_TABLE]) == 1_170
    assert len(store.replaced[rd.BRENT_TABLE]) == 9_200
    assert [c["offset"] for c in session.eia_calls] == [0, 5_000]
    assert counts["rows"] == 10_370
    assert store.replaced[rd.BRENT_TABLE][0]["value"] == "72.5"  # kept as text


def test_stale_desnz_loads_nothing():
    store = FakeStore()
    with pytest.raises(ff.CollectorError, match="DESNZ: newest row"):
        rd.run_reference(store, session=FakeSession(desnz_end=TODAY - timedelta(days=40)), today=TODAY)
    assert store.replaced == {}


def test_too_few_brent_rows_loads_nothing():
    store = FakeStore()
    with pytest.raises(ff.CollectorError, match="Brent rows"):
        rd.run_reference(store, session=FakeSession(brent_total=100), today=TODAY)
    assert store.replaced == {}


def test_eia_error_never_shows_the_key(monkeypatch):
    class Bad(FakeSession):
        def get(self, url, params=None, timeout=None):
            if url == rd.EIA_BRENT_URL:
                return Resp(403, text="API_KEY_INVALID")
            return super().get(url, params, timeout)

    with pytest.raises(ff.CollectorError) as error:
        rd.run_reference(FakeStore(), session=Bad(), today=TODAY)
    assert "test-key" not in str(error.value)


def test_missing_eia_key_fails_clearly(monkeypatch):
    monkeypatch.delenv("EIA_API_KEY")
    with pytest.raises(ff.CollectorError, match="EIA_API_KEY"):
        rd.run_reference(FakeStore(), session=FakeSession(), today=TODAY)


def test_cloud_job_runs_modes_in_turn_and_fails_if_any_failed(monkeypatch):
    ran = []

    def fake_run(mode, store, max_batches, session=None):
        ran.append(mode)
        if mode == "snapshot":
            raise ff.CollectorError("boom")
        return {}

    monkeypatch.setattr(cj, "run", fake_run)
    assert cj.main(["snapshot", "reference", "--no-bigquery"]) == 1
    assert ran == ["snapshot", "reference"]  # reference still ran after snapshot failed


def test_decode_reads_utf8_and_utf16_with_byte_order_marks():
    assert rd.decode("Date,ULSP\n".encode("utf-8-sig")).startswith("Date")
    assert rd.decode("Date\tULSP\n".encode("utf-16")).startswith("Date")
    assert rd.decode("Date,\xa3\n".encode("cp1252")) == "Date,\xa3\n"
