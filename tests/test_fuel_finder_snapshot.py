"""Tests for the Fuel Finder snapshot collector. No network: the API is faked."""

import csv
import gzip
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "collector"))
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
    """Serves a token, then the given batches, then 404 (no more batches)."""

    def __init__(self, batches, fail_first_with=None):
        self.batches = batches
        self.fail_first_with = fail_first_with
        self.get_calls = []
        self.headers = {}

    def post(self, url, json, timeout):
        return FakeResponse(200, {"success": True, "data": {"access_token": "t", "expires_in": 3600}})

    def get(self, url, params, headers, timeout):
        self.get_calls.append(params["batch-number"])
        if self.fail_first_with and len(self.get_calls) == 1:
            return FakeResponse(self.fail_first_with, headers={"Retry-After": "0"})
        n = params["batch-number"]
        if n > len(self.batches):
            return FakeResponse(404)
        return FakeResponse(200, self.batches[n - 1])


@pytest.fixture(autouse=True)
def no_sleep_and_keys(monkeypatch):
    monkeypatch.setattr(ff.time, "sleep", lambda s: None)
    monkeypatch.setattr(ff, "load_dotenv_if_present", lambda: None)
    monkeypatch.setenv("FUEL_FINDER_CLIENT_ID", "id")
    monkeypatch.setenv("FUEL_FINDER_CLIENT_SECRET", "secret")


def read_rows(path):
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def test_flatten_keeps_values_as_published():
    rows = ff.flatten([station("a", [("E10", 139.9), ("B7_STANDARD", 145.9)])], "2026-12-05T12:00:00Z")
    assert len(rows) == 2
    assert rows[0]["price"] == 139.9
    assert rows[0]["price_change_effective_timestamp"] == "2026-12-05T09:30:00Z"


def test_station_with_no_prices_gives_no_rows():
    assert ff.flatten([{"node_id": "x", "fuel_prices": []}], "now") == []


def test_partial_run_pages_and_saves(monkeypatch, tmp_path):
    batches = [[station("a", [("E10", 140.0)])], [station("b", [("E10", 142.0)])]]
    session = FakeSession(batches)
    monkeypatch.setattr(ff.requests, "Session", lambda: session)
    path = ff.run(tmp_path, max_batches=5)
    assert session.headers["User-Agent"].startswith("FleetFuelAdvisor/")
    assert session.get_calls == [1, 2, 3]  # stops at the 404 on batch 3
    assert path.name.endswith("-partial.csv.gz")
    assert [r["node_id"] for r in read_rows(path)] == ["a", "b"]


def test_full_run_with_too_few_rows_fails_loudly(monkeypatch, tmp_path):
    session = FakeSession([[station("a", [("E10", 140.0)])]])
    monkeypatch.setattr(ff.requests, "Session", lambda: session)
    with pytest.raises(ff.CollectorError, match="looks broken"):
        ff.run(tmp_path, max_batches=None)
    assert not list(tmp_path.rglob("*.csv.gz"))


def test_retries_after_rate_limit(monkeypatch, tmp_path):
    session = FakeSession([[station("a", [("E10", 140.0)])]], fail_first_with=429)
    monkeypatch.setattr(ff.requests, "Session", lambda: session)
    ff.run(tmp_path, max_batches=1)
    assert session.get_calls == [1, 1]


def test_missing_keys_fails_with_clear_message(monkeypatch, tmp_path):
    monkeypatch.delenv("FUEL_FINDER_CLIENT_ID")
    with pytest.raises(ff.CollectorError, match="not set"):
        ff.run(tmp_path, max_batches=1)


def test_token_403_shows_server_message(monkeypatch, tmp_path):
    session = FakeSession([])
    session.post = lambda url, json, timeout: FakeResponse(403, text="<html> Request   blocked </html>")
    monkeypatch.setattr(ff.requests, "Session", lambda: session)
    with pytest.raises(ff.CollectorError, match="Server said: <html> Request blocked </html>"):
        ff.run(tmp_path, max_batches=1)
