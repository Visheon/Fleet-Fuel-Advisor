"""Tests for the Cloud Run job. No network and no BigQuery: both are faked."""

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "collector"))
import cloud_job as cj  # noqa: E402
import fuel_finder_snapshot as ff  # noqa: E402


class FakeResponse:
    def __init__(self, status_code, body=None, headers=None, text=""):
        self.status_code = status_code
        self._body = body
        self.headers = headers or {}
        self.text = text

    def json(self):
        return self._body


def station(node_id, prices):
    return {
        "node_id": node_id,
        "trading_name": f"Station {node_id}",
        "fuel_prices": [
            {
                "fuel_type": fuel,
                "price": price,
                "price_last_updated": "2026-12-05T10:00:00Z",
                "price_change_effective_timestamp": "2026-12-05T09:30:00Z",
            }
            for fuel, price in prices
        ],
    }


class FakeSession:
    """Serves a token, then the given batches from any URL, then 404."""

    def __init__(self, batches, status=200):
        self.batches = batches
        self.status = status
        self.calls = []
        self.headers = {}

    def post(self, url, json, timeout):
        return FakeResponse(200, {"data": {"access_token": "t"}})

    def get(self, url, params, headers, timeout):
        self.calls.append((url, dict(params)))
        if self.status != 200:
            return FakeResponse(self.status, text="nope")
        n = params["batch-number"]
        if n > len(self.batches):
            return FakeResponse(404)
        return FakeResponse(200, self.batches[n - 1])


class FakeStore:
    def __init__(self, last_start=None, fail_on=None):
        self.last_start = last_start
        self.fail_on = fail_on
        self.loads = {}

    def table_id(self, table):
        return f"p.raw_fuel_finder.{table}"

    def last_good_start(self):
        return self.last_start

    def load(self, table, rows):
        if table == self.fail_on:
            raise RuntimeError("load failed")
        self.loads.setdefault(table, []).extend(rows)


@pytest.fixture(autouse=True)
def no_sleep_and_keys(monkeypatch):
    monkeypatch.setattr(ff.time, "sleep", lambda s: None)
    monkeypatch.setattr(cj.time, "sleep", lambda s: None)
    monkeypatch.setattr(ff, "load_dotenv_if_present", lambda: None)
    monkeypatch.setenv("FUEL_FINDER_CLIENT_ID", "id")
    monkeypatch.setenv("FUEL_FINDER_CLIENT_SECRET", "secret")


def test_changes_asks_since_last_good_run_minus_overlap():
    last = datetime(2026, 12, 5, 9, 0, 0, tzinfo=timezone.utc)
    store = FakeStore(last_start=last)
    session = FakeSession([[station(1, [("E10", 142.9)])]])
    log = cj.run("changes", store, None, session=session)
    url, params = session.calls[0]
    assert url == ff.PRICES_URL
    assert params["effective-start-timestamp"] == "2026-12-05 08:45:00"
    assert log["status"] == "ok" and log["rows_loaded"] == 1
    row = store.loads["fuel_prices"][0]
    assert row["pull_type"] == "changes"
    assert row["price"] == "142.9"  # kept as published, as text
    assert row["node_id"] == "1"
    assert store.loads["collector_runs"][0]["status"] == "ok"


def test_changes_with_no_run_log_looks_back_one_day():
    store = FakeStore(last_start=None)
    session = FakeSession([])
    log = cj.run("changes", store, None, session=session)
    since = datetime.strptime(log["since_utc"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    started = datetime.strptime(log["started_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    assert started - since == cj.FALLBACK_SINCE
    assert log["status"] == "ok" and log["rows_loaded"] == 0
    assert not store.loads.get("fuel_prices")


def test_snapshot_has_no_timestamp_filter_and_checks_row_count():
    store = FakeStore()
    session = FakeSession([[station(1, [("E10", 142.9), ("B7", 150.9)])]])
    with pytest.raises(ff.CollectorError, match="looks broken"):
        cj.run("snapshot", store, None, session=session)
    assert "effective-start-timestamp" not in session.calls[0][1]
    assert "fuel_prices" not in store.loads
    failed = store.loads["collector_runs"][0]
    assert failed["status"] == "failed" and "looks broken" in failed["error"]


def test_stations_keeps_raw_json():
    store = FakeStore()
    raw = {"node_id": "abc", "brand_name": "X", "location": {"postcode": "LE11 3TU"}}
    session = FakeSession([[raw]])
    cj.run("stations", store, 1, session=session)
    assert session.calls[0][0] == ff.STATIONS_URL
    row = store.loads["stations"][0]
    assert json.loads(row["raw_json"]) == raw
    assert row["node_id"] == "abc"


def test_access_refused_is_logged_as_failed_run():
    store = FakeStore()
    with pytest.raises(ff.CollectorError, match="403"):
        cj.run("snapshot", store, None, session=FakeSession([], status=403))
    assert store.loads["collector_runs"][0]["status"] == "failed"


def test_bigquery_load_failure_is_logged_then_raised():
    store = FakeStore(fail_on="fuel_prices")
    with pytest.raises(RuntimeError):
        cj.run("changes", store, None, session=FakeSession([[station(1, [("E10", 1)])]]))
    log = store.loads["collector_runs"][0]
    assert log["status"] == "failed" and "load failed" in log["error"]


def test_no_bigquery_mode_loads_nothing(capsys):
    log = cj.run("changes", None, 1, session=FakeSession([[station(1, [("E10", 1)])]]))
    assert log["status"] == "ok" and log["rows_loaded"] == 0
    assert "loaded nothing" in capsys.readouterr().out
