"""Load the two history sources the forecaster and volatility index need.

    DESNZ weekly road fuel prices  UK average petrol and diesel, weekly, 2003 onwards
                                   (Open Government Licence v3.0)
    EIA Brent spot price           Europe Brent, US dollars a barrel, daily, 1987 onwards
                                   (public domain; source: U.S. Energy Information Administration)

Both publishers send their whole history every time, so each run replaces the
table with a fresh full copy. Values are loaded as published, as text; dbt
turns them into numbers and dates later.

Run it on your own computer without touching BigQuery (EIA key from .env):
    python collector/reference_data.py --no-bigquery
"""

from __future__ import annotations

import argparse
import csv
import io
import os
import sys
import time
from datetime import date, datetime, timezone

import requests

import fuel_finder_snapshot as ff

GOVUK_CONTENT_API = "https://www.gov.uk/api/content/government/statistics/weekly-road-fuel-prices"
EIA_BRENT_URL = "https://api.eia.gov/v2/petroleum/pri/spt/data/"
EIA_BRENT_SERIES = "RBRTE"
EIA_PAGE_SIZE = 5000  # the most rows the EIA API returns in one call
TIMEOUT_SECONDS = 60

# Sanity checks: a run that fails these is treated as broken and loads nothing.
MIN_DESNZ_ROWS = 1_100  # about 52 a week since June 2003
MIN_BRENT_ROWS = 9_000  # about 250 trading days a year since 1987
MAX_DESNZ_AGE_DAYS = 21  # DESNZ publishes every Monday or Tuesday
MAX_BRENT_AGE_DAYS = 14  # EIA publishes weekly, a few days behind

DESNZ_TABLE = "desnz_weekly_prices"
BRENT_TABLE = "eia_brent_daily"

# DESNZ column headings, matched by their start, mapped to our column names.
DESNZ_COLUMNS = [
    ("Date", "week_date"),
    ("ULSP (Ultra low sulphur unleaded petrol) Pump price", "petrol_pump_ppl"),
    ("ULSD (Ultra low sulphur diesel) Pump price", "diesel_pump_ppl"),
    ("ULSP (Ultra low sulphur unleaded petrol) Duty rate", "petrol_duty_ppl"),
    ("ULSD (Ultra low sulphur diesel) Duty rate", "diesel_duty_ppl"),
    ("ULSP (Ultra low sulphur unleaded petrol) VAT", "petrol_vat_pct"),
    ("ULSD (Ultra low sulphur diesel) VAT", "diesel_vat_pct"),
]

DESNZ_SCHEMA = [
    ("collected_at", "TIMESTAMP", "REQUIRED"),
    ("run_id", "STRING", "REQUIRED"),
    ("source_url", "STRING", "REQUIRED"),
] + [(name, "STRING", "NULLABLE") for _, name in DESNZ_COLUMNS]

BRENT_SCHEMA = [
    ("collected_at", "TIMESTAMP", "REQUIRED"),
    ("run_id", "STRING", "REQUIRED"),
    ("period", "STRING", "REQUIRED"),
    ("value", "STRING", "NULLABLE"),
    ("units", "STRING", "NULLABLE"),
    ("series", "STRING", "NULLABLE"),
]


def get(session, url, params=None, what="request"):
    response = session.get(url, params=params, timeout=TIMEOUT_SECONDS)
    if response.status_code != 200:
        raise ff.CollectorError(
            f"{what} failed with status {response.status_code}. "
            f"Server said: {ff.short_body(response)}"
        )
    return response


def desnz_csv_urls(session) -> list[str]:
    """The current CSV links. The 2018-onwards file gets a new link every week,
    so we look them up on GOV.UK each run instead of hard-coding them."""
    body = get(session, GOVUK_CONTENT_API, what="GOV.UK content lookup").json()
    urls = [
        a["url"]
        for a in body.get("details", {}).get("attachments", [])
        if a.get("content_type") == "text/csv" and a.get("url")
    ]
    if len(urls) < 2:
        raise ff.CollectorError(f"Expected 2 DESNZ CSV files on GOV.UK, found {len(urls)}.")
    return urls


def decode(content: bytes) -> str:
    """GOV.UK sends these files without saying how the text is encoded, and they
    start with an invisible byte-order mark. Read the mark instead of guessing."""
    if content.startswith((b"\xff\xfe", b"\xfe\xff")):
        return content.decode("utf-16")
    try:
        return content.decode("utf-8-sig")
    except UnicodeDecodeError:
        return content.decode("cp1252")


def parse_desnz(text: str) -> list[dict]:
    """Read one DESNZ file. They are labelled CSV but are sometimes tab-separated."""
    text = text.lstrip("﻿")
    first_line = text.splitlines()[0] if text else ""
    delimiter = "\t" if first_line.count("\t") > first_line.count(",") else ","
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    header = [h.strip().lstrip("\ufeff").strip('"').strip() for h in next(reader, [])]
    index = {}
    for prefix, name in DESNZ_COLUMNS:
        match = [i for i, h in enumerate(header) if h.startswith(prefix)]
        if not match:
            raise ff.CollectorError(
                    f"DESNZ file has no column starting {prefix!r}. First heading was {header[:1]!r}."
                )
        index[name] = match[0]
    rows = []
    for cells in reader:
        if not cells or not cells[0].strip():
            continue
        rows.append({name: (cells[i].strip() if i < len(cells) else None) for name, i in index.items()})
    return rows


def fetch_desnz(session) -> list[dict]:
    rows = []
    for url in desnz_csv_urls(session):
        for row in parse_desnz(decode(get(session, url, what="DESNZ download").content)):
            row["source_url"] = url
            rows.append(row)
    return rows


def fetch_brent(session, api_key: str) -> list[dict]:
    rows: list[dict] = []
    offset = 0
    while True:
        params = {
            "api_key": api_key,
            "frequency": "daily",
            "data[0]": "value",
            "facets[series][]": EIA_BRENT_SERIES,
            "sort[0][column]": "period",
            "sort[0][direction]": "asc",
            "offset": offset,
            "length": EIA_PAGE_SIZE,
        }
        response = session.get(EIA_BRENT_URL, params=params, timeout=TIMEOUT_SECONDS)
        if response.status_code != 200:
            # Never print the URL: it contains the API key.
            raise ff.CollectorError(
                f"EIA request failed with status {response.status_code}. "
                f"Server said: {ff.short_body(response)}"
            )
        body = response.json().get("response", {})
        page = body.get("data") or []
        rows.extend(page)
        total = int(body.get("total") or 0)
        offset += len(page)
        if not page or offset >= total:
            return rows
        time.sleep(1)  # EIA asks for no more than 5 requests a second


def latest(values: list[str | None], parse) -> date | None:
    parsed = []
    for value in values:
        try:
            parsed.append(parse(value))
        except (TypeError, ValueError):
            continue
    return max(parsed) if parsed else None


def check_fresh(name: str, newest: date | None, max_age_days: int, today: date) -> None:
    if newest is None or (today - newest).days > max_age_days:
        raise ff.CollectorError(
            f"{name}: newest row is {newest}, more than {max_age_days} days old. "
            "The source may have changed format or stopped updating."
        )


def run_reference(store, session=None, today: date | None = None) -> dict:
    """Fetch both sources, check them, and replace the two tables.
    Returns counts for the run log. Raises CollectorError if anything looks wrong."""
    ff.load_dotenv_if_present()
    api_key = os.environ.get("EIA_API_KEY")
    if not api_key:
        raise ff.CollectorError(
            "EIA_API_KEY is not set. Put it in .env on your laptop, or in Secret Manager for Cloud Run."
        )
    session = session or ff.make_session()
    today = today or datetime.now(timezone.utc).date()
    collected_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    run_id = f"{collected_at.replace('-', '').replace(':', '')}-reference"

    desnz = fetch_desnz(session)
    if len(desnz) < MIN_DESNZ_ROWS:
        raise ff.CollectorError(f"Only {len(desnz)} DESNZ rows, expected at least {MIN_DESNZ_ROWS}.")
    newest_week = latest([r["week_date"] for r in desnz], lambda v: datetime.strptime(v, "%d/%m/%Y").date())
    check_fresh("DESNZ", newest_week, MAX_DESNZ_AGE_DAYS, today)

    brent_raw = fetch_brent(session, api_key)
    if len(brent_raw) < MIN_BRENT_ROWS:
        raise ff.CollectorError(f"Only {len(brent_raw)} Brent rows, expected at least {MIN_BRENT_ROWS}.")
    check_fresh(
        "EIA Brent",
        latest([r.get("period") for r in brent_raw], date.fromisoformat),
        MAX_BRENT_AGE_DAYS,
        today,
    )

    desnz_rows = [{"collected_at": collected_at, "run_id": run_id, **r} for r in desnz]
    brent_rows = [
        {
            "collected_at": collected_at,
            "run_id": run_id,
            "period": str(r.get("period")),
            "value": None if r.get("value") is None else str(r.get("value")),
            "units": r.get("units"),
            "series": r.get("series"),
        }
        for r in brent_raw
    ]
    print(f"DESNZ: {len(desnz_rows)} weeks, newest {newest_week}")
    print(f"EIA Brent: {len(brent_rows)} days, newest {brent_rows[-1]['period']} = {brent_rows[-1]['value']} $/bbl")

    if store:
        store.replace(DESNZ_TABLE, DESNZ_SCHEMA, desnz_rows)
        store.replace(BRENT_TABLE, BRENT_SCHEMA, brent_rows)
        print(f"Replaced {store.ref_table_id(DESNZ_TABLE)} and {store.ref_table_id(BRENT_TABLE)}")
    else:
        print("--no-bigquery: fetched and checked, loaded nothing")
    return {"rows": len(desnz_rows) + len(brent_rows)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Load DESNZ weekly prices and EIA Brent.")
    parser.add_argument("--no-bigquery", action="store_true", help="Fetch and check only.")
    args = parser.parse_args(argv)
    try:
        if args.no_bigquery:
            run_reference(None)
        else:
            import cloud_job

            return cloud_job.main(["reference"])
    except (ff.CollectorError, requests.RequestException) as error:
        print(f"FAILED: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
