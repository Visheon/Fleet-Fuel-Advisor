"""Take one full snapshot of UK fuel prices from the GOV.UK Fuel Finder API.

Fuel Finder only serves today's prices, so every day we don't save is lost.
This script saves one snapshot as a gzipped CSV, one row per station and fuel.

Run it on your own computer (reads keys from .env):
    python collector/fuel_finder_snapshot.py --max-batches 1 --out-dir data/raw

Keys come from environment variables, never from code:
    FUEL_FINDER_CLIENT_ID, FUEL_FINDER_CLIENT_SECRET

Data: Fuel Finder, Open Government Licence v3.0. The API terms say not to
redistribute the raw data, so snapshots go to a private place, never to a
public repository.
"""

from __future__ import annotations

import argparse
import csv
import gzip
import os
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

BASE_URL = "https://www.fuel-finder.service.gov.uk/api/v1"
TOKEN_URL = f"{BASE_URL}/oauth/generate_access_token"
PRICES_URL = f"{BASE_URL}/pfs/fuel-prices"
STATIONS_URL = f"{BASE_URL}/pfs"

# The live API allows 100 requests a minute and 1 request at a time.
# We wait 1 second between batches, so we use at most 60 a minute.
PAUSE_SECONDS = 1.0
MAX_RETRIES = 4
TIMEOUT_SECONDS = 60
# The UK has about 7,500 forecourts in batches of 500, so about 15 batches.
# Stop at 40 so a bug can never loop forever.
HARD_BATCH_LIMIT = 40
# A full snapshot with fewer rows than this is treated as a failed run.
MIN_ROWS_FULL_SNAPSHOT = 5_000
# The Fuel Finder firewall answers 403 to requests without a clear User-Agent,
# so every request says which app it comes from.
USER_AGENT = "FleetFuelAdvisor/0.1 (student project; python-requests)"

COLUMNS = [
    "collected_at_utc",
    "node_id",
    "trading_name",
    "fuel_type",
    "price",
    "price_last_updated",
    "price_change_effective_timestamp",
]


class CollectorError(RuntimeError):
    """Something went wrong that should fail the run loudly."""


def load_dotenv_if_present() -> None:
    """Read .env on a laptop. On Cloud Run the keys come from Secret Manager."""
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    load_dotenv()


def short_body(response: requests.Response) -> str:
    """First 200 characters of an error reply, on one line. Never holds our keys."""
    text = getattr(response, "text", "") or ""
    return " ".join(text.split())[:200] or "(empty body)"


def make_session() -> requests.Session:
    session = requests.Session()
    session.headers.update({"User-Agent": USER_AGENT, "Accept": "application/json"})
    return session


def get_access_token(session: requests.Session, client_id: str, client_secret: str) -> str:
    response = session.post(
        TOKEN_URL,
        json={"client_id": client_id, "client_secret": client_secret},
        timeout=TIMEOUT_SECONDS,
    )
    if response.status_code == 401:
        raise CollectorError("Fuel Finder said the client ID or secret is wrong (401).")
    if response.status_code != 200:
        raise CollectorError(
            f"Token request failed with status {response.status_code}. "
            f"Server said: {short_body(response)}"
        )
    body = response.json()
    data = body.get("data", body)
    token = data.get("access_token")
    if not token:
        raise CollectorError("Token response had no access_token.")
    return token


def fetch_batch(
    session: requests.Session,
    token: str,
    batch_number: int,
    url: str = PRICES_URL,
    extra_params: dict | None = None,
) -> list[dict] | None:
    """Return one batch of stations, or None when there are no more batches.

    url and extra_params let the Cloud Run job reuse this for the station
    details endpoint and for change-only price pulls.
    """
    for attempt in range(1, MAX_RETRIES + 1):
        response = session.get(
            url,
            params={"batch-number": batch_number, **(extra_params or {})},
            headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
            timeout=TIMEOUT_SECONDS,
        )
        if response.status_code == 404:
            return None  # The API's way of saying "no more batches".
        if response.status_code == 200:
            body = response.json()
            stations = body.get("data", body) if isinstance(body, dict) else body
            if not isinstance(stations, list):
                raise CollectorError(f"Batch {batch_number}: expected a list of stations.")
            return stations
        if response.status_code in (401, 403):
            raise CollectorError(
                f"Batch {batch_number}: access refused ({response.status_code}). "
                "Check the keys, and that the Fuel Finder account is approved. "
                f"Server said: {short_body(response)}"
            )
        if response.status_code == 429 or response.status_code >= 500:
            wait = int(response.headers.get("Retry-After", 0)) or 2**attempt
            print(f"Batch {batch_number}: status {response.status_code}, retrying in {wait}s")
            time.sleep(wait)
            continue
        raise CollectorError(f"Batch {batch_number}: unexpected status {response.status_code}.")
    raise CollectorError(f"Batch {batch_number}: still failing after {MAX_RETRIES} tries.")


def flatten(stations: list[dict], collected_at: str) -> list[dict]:
    """One row per station and fuel. Values are kept exactly as published."""
    rows = []
    for station in stations:
        for fuel in station.get("fuel_prices") or []:
            rows.append(
                {
                    "collected_at_utc": collected_at,
                    "node_id": station.get("node_id"),
                    "trading_name": station.get("trading_name"),
                    "fuel_type": fuel.get("fuel_type"),
                    "price": fuel.get("price"),
                    "price_last_updated": fuel.get("price_last_updated"),
                    "price_change_effective_timestamp": fuel.get("price_change_effective_timestamp"),
                }
            )
    return rows


def write_csv_gz(rows: list[dict], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wt", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(rows)


def summarise(rows: list[dict], stations_seen: int, batches: int) -> str:
    lines = [f"Batches: {batches}", f"Stations: {stations_seen}", f"Price rows: {len(rows)}"]
    by_fuel: dict[str, list[float]] = {}
    for row in rows:
        try:
            by_fuel.setdefault(str(row["fuel_type"]), []).append(float(row["price"]))
        except (TypeError, ValueError):
            continue
    for fuel, prices in sorted(by_fuel.items()):
        lines.append(
            f"  {fuel}: {len(prices)} stations, min {min(prices):.1f}, "
            f"median {statistics.median(prices):.1f}, max {max(prices):.1f}"
        )
    return "\n".join(lines)


def run(out_dir: Path, max_batches: int | None) -> Path:
    load_dotenv_if_present()
    client_id = os.environ.get("FUEL_FINDER_CLIENT_ID")
    client_secret = os.environ.get("FUEL_FINDER_CLIENT_SECRET")
    if not client_id or not client_secret:
        raise CollectorError(
            "FUEL_FINDER_CLIENT_ID and FUEL_FINDER_CLIENT_SECRET are not set. "
            "Put them in .env on your laptop, or in Secret Manager for the Cloud Run job."
        )

    now_utc = datetime.now(timezone.utc)
    collected_at = now_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
    uk_date = now_utc.astimezone(ZoneInfo("Europe/London")).date()

    session = make_session()
    token = get_access_token(session, client_id, client_secret)

    rows: list[dict] = []
    stations_seen = 0
    batch_number = 0
    limit = min(max_batches or HARD_BATCH_LIMIT, HARD_BATCH_LIMIT)
    while batch_number < limit:
        batch_number += 1
        stations = fetch_batch(session, token, batch_number)
        if not stations:
            batch_number -= 1
            break
        stations_seen += len(stations)
        rows.extend(flatten(stations, collected_at))
        time.sleep(PAUSE_SECONDS)

    full_run = max_batches is None
    if full_run and len(rows) < MIN_ROWS_FULL_SNAPSHOT:
        raise CollectorError(
            f"Only {len(rows)} price rows, expected at least {MIN_ROWS_FULL_SNAPSHOT}. "
            "Not saving a snapshot that looks broken."
        )

    suffix = "" if full_run else "-partial"
    path = out_dir / "prices" / f"{uk_date:%Y}" / f"{uk_date:%Y-%m-%d}{suffix}.csv.gz"
    write_csv_gz(rows, path)
    print(summarise(rows, stations_seen, batch_number))
    print(f"Saved {path} ({path.stat().st_size / 1024:.0f} KB)")
    return path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out-dir", type=Path, default=Path("data/raw/fuel_finder"))
    parser.add_argument(
        "--max-batches",
        type=int,
        default=None,
        help="Only fetch this many batches of 500 stations (for a quick test).",
    )
    args = parser.parse_args()
    try:
        run(args.out_dir, args.max_batches)
    except (CollectorError, requests.RequestException) as error:
        print(f"FAILED: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
