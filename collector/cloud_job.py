"""Cloud Run job: pull Fuel Finder data and load it into raw BigQuery tables.

Runs as three Cloud Run jobs in London (europe-west2), one per mode, each
started by its own Cloud Scheduler schedule:

    changes   every 3 hours  prices that changed since the last good run
    snapshot  once a day     every station's current prices (a full check)
    stations  once a week    station details (address, brand, opening hours)
    reference once a day     DESNZ weekly UK prices and EIA Brent, full history
                             (runs in the same job as snapshot: no extra schedule)

Rows land in BigQuery unchanged (values kept as published, as text). Cleaning
and de-duplicating happens later in dbt. Every run, good or bad, also writes
one row to the collector_runs table, which is how we spot missed runs.

Run it on your own computer without touching BigQuery (keys from .env):
    python collector/cloud_job.py changes --no-bigquery --max-batches 1

Keys come from environment variables, never from code. On Cloud Run they are
filled in from Secret Manager:
    FUEL_FINDER_CLIENT_ID, FUEL_FINDER_CLIENT_SECRET, EIA_API_KEY

Optional settings (environment variables):
    BQ_PROJECT   Google Cloud project (or GCP_PROJECT_ID; default: the one
                 Cloud Run runs in)
    BQ_DATASET   default raw_fuel_finder
    BQ_LOCATION  default europe-west2
    REF_DATASET  default raw_reference (for the reference mode)

Several modes can run one after another in one job, e.g. "snapshot reference".
Each is logged separately, and the job fails if any of them failed.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone

import requests

import fuel_finder_snapshot as ff
import reference_data

MODES = ("changes", "snapshot", "stations", "reference")

# A changes pull asks for everything since the last good run started, minus
# this overlap, so a price changed during the last run is never missed.
# The overlap creates a few duplicate rows; dbt removes them.
OVERLAP = timedelta(minutes=15)
# If there is no good run in the last 3 days, a changes pull looks back 1 day.
# The daily snapshot fills anything older than that.
LOOKBACK_DAYS = 3
FALLBACK_SINCE = timedelta(days=1)
# A weekly station pull with fewer stations than this is treated as broken.
MIN_STATIONS = 5_000
# Our own small queries (the run log) may never bill more than this.
MAX_BYTES_BILLED = 100 * 1024 * 1024  # 100 MB

PRICES_TABLE = "fuel_prices"
STATIONS_TABLE = "stations"
RUNS_TABLE = "collector_runs"

# (name, type, mode). Raw values stay as text so nothing is changed on the way in.
PRICES_SCHEMA = [
    ("collected_at", "TIMESTAMP", "REQUIRED"),
    ("run_id", "STRING", "REQUIRED"),
    ("pull_type", "STRING", "REQUIRED"),
    ("node_id", "STRING", "NULLABLE"),
    ("trading_name", "STRING", "NULLABLE"),
    ("fuel_type", "STRING", "NULLABLE"),
    ("price", "STRING", "NULLABLE"),
    ("price_last_updated", "STRING", "NULLABLE"),
    ("price_change_effective_timestamp", "STRING", "NULLABLE"),
]
STATIONS_SCHEMA = [
    ("collected_at", "TIMESTAMP", "REQUIRED"),
    ("run_id", "STRING", "REQUIRED"),
    ("node_id", "STRING", "NULLABLE"),
    ("raw_json", "STRING", "REQUIRED"),
]
RUNS_SCHEMA = [
    ("run_id", "STRING", "REQUIRED"),
    ("mode", "STRING", "REQUIRED"),
    ("started_at", "TIMESTAMP", "REQUIRED"),
    ("finished_at", "TIMESTAMP", "REQUIRED"),
    ("status", "STRING", "REQUIRED"),
    ("since_utc", "STRING", "NULLABLE"),
    ("batches", "INT64", "NULLABLE"),
    ("stations", "INT64", "NULLABLE"),
    ("rows_loaded", "INT64", "NULLABLE"),
    ("error", "STRING", "NULLABLE"),
]
SCHEMAS = {PRICES_TABLE: PRICES_SCHEMA, STATIONS_TABLE: STATIONS_SCHEMA, RUNS_TABLE: RUNS_SCHEMA}
# Each table is split into one partition per day on this column, so later
# queries only read the days they need.
PARTITION_COLUMN = {PRICES_TABLE: "collected_at", STATIONS_TABLE: "collected_at", RUNS_TABLE: "started_at"}
CLUSTER_COLUMNS = {PRICES_TABLE: ["node_id", "fuel_type"], STATIONS_TABLE: ["node_id"], RUNS_TABLE: None}


def as_text(value) -> str | None:
    return None if value is None else str(value)


def utc_text(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


class BigQueryStore:
    """Loads rows with free load jobs (never paid streaming inserts)."""

    def __init__(self, project: str | None, dataset: str, location: str, ref_dataset: str = "raw_reference"):
        from google.cloud import bigquery

        self.bq = bigquery
        self.client = bigquery.Client(project=project, location=location)
        self.dataset = f"{self.client.project}.{dataset}"
        self.ref_dataset = f"{self.client.project}.{ref_dataset}"
        self.location = location

    def table_id(self, table: str) -> str:
        return f"{self.dataset}.{table}"

    def ref_table_id(self, table: str) -> str:
        return f"{self.ref_dataset}.{table}"

    def replace(self, table: str, schema: list[tuple], rows: list[dict]) -> None:
        """Swap a reference table for a full fresh copy, in one free load job.
        If the load fails, BigQuery keeps the old table as it was."""
        bq = self.bq
        config = bq.LoadJobConfig(
            schema=[bq.SchemaField(n, t, mode=m) for n, t, m in schema],
            source_format=bq.SourceFormat.NEWLINE_DELIMITED_JSON,
            write_disposition=bq.WriteDisposition.WRITE_TRUNCATE,
            create_disposition=bq.CreateDisposition.CREATE_IF_NEEDED,
        )
        job = self.client.load_table_from_json(rows, self.ref_table_id(table), job_config=config)
        job.result()

    def last_good_start(self) -> datetime | None:
        """When the last good changes or snapshot run started, or None."""
        from google.api_core.exceptions import NotFound

        sql = f"""
            SELECT MAX(started_at) AS last_start
            FROM `{self.table_id(RUNS_TABLE)}`
            WHERE started_at >= TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL {LOOKBACK_DAYS} DAY)
              AND status = 'ok'
              AND mode IN ('changes', 'snapshot')
        """
        try:
            # Dry run first: see what the query would scan before running it.
            dry = self.client.query(
                sql, job_config=self.bq.QueryJobConfig(dry_run=True, use_query_cache=False)
            )
        except NotFound:
            return None  # First ever run: no run log yet.
        if dry.total_bytes_processed > MAX_BYTES_BILLED:
            raise ff.CollectorError(
                f"Run log query would scan {dry.total_bytes_processed} bytes, over the cap."
            )
        job = self.client.query(
            sql, job_config=self.bq.QueryJobConfig(maximum_bytes_billed=MAX_BYTES_BILLED)
        )
        rows = list(job.result())
        return rows[0]["last_start"] if rows else None

    def load(self, table: str, rows: list[dict]) -> None:
        if not rows:
            return
        bq = self.bq
        cluster = CLUSTER_COLUMNS[table]
        config = bq.LoadJobConfig(
            schema=[bq.SchemaField(n, t, mode=m) for n, t, m in SCHEMAS[table]],
            source_format=bq.SourceFormat.NEWLINE_DELIMITED_JSON,
            write_disposition=bq.WriteDisposition.WRITE_APPEND,
            create_disposition=bq.CreateDisposition.CREATE_IF_NEEDED,
            time_partitioning=bq.TimePartitioning(
                type_=bq.TimePartitioningType.DAY, field=PARTITION_COLUMN[table]
            ),
            clustering_fields=cluster,
        )
        job = self.client.load_table_from_json(rows, self.table_id(table), job_config=config)
        job.result()  # Waits, and raises if the load failed.


def fetch_all(session, token, url, extra_params, max_batches):
    """Every batch from one endpoint. Returns (stations, batches fetched)."""
    stations: list[dict] = []
    batches = 0
    limit = min(max_batches or ff.HARD_BATCH_LIMIT, ff.HARD_BATCH_LIMIT)
    while batches < limit:
        batch = ff.fetch_batch(session, token, batches + 1, url=url, extra_params=extra_params)
        if not batch:
            break
        batches += 1
        stations.extend(batch)
        time.sleep(ff.PAUSE_SECONDS)
    return stations, batches


def price_rows(stations, collected_at: str, run_id: str, pull_type: str) -> list[dict]:
    rows = []
    for row in ff.flatten(stations, collected_at):
        rows.append(
            {
                "collected_at": row["collected_at_utc"],
                "run_id": run_id,
                "pull_type": pull_type,
                "node_id": as_text(row["node_id"]),
                "trading_name": as_text(row["trading_name"]),
                "fuel_type": as_text(row["fuel_type"]),
                "price": as_text(row["price"]),
                "price_last_updated": as_text(row["price_last_updated"]),
                "price_change_effective_timestamp": as_text(row["price_change_effective_timestamp"]),
            }
        )
    return rows


def station_rows(stations, collected_at: str, run_id: str) -> list[dict]:
    return [
        {
            "collected_at": collected_at,
            "run_id": run_id,
            "node_id": as_text(s.get("node_id")),
            "raw_json": json.dumps(s, sort_keys=True, ensure_ascii=False),
        }
        for s in stations
    ]


def run(mode: str, store: BigQueryStore | None, max_batches: int | None, session=None) -> dict:
    """Do one pull. Returns the run log row. Raises CollectorError on failure."""
    ff.load_dotenv_if_present()
    started = datetime.now(timezone.utc).replace(microsecond=0)
    run_id = f"{started:%Y%m%dT%H%M%SZ}-{mode}-{uuid.uuid4().hex[:6]}"
    log = {
        "run_id": run_id,
        "mode": mode,
        "started_at": utc_text(started),
        "status": "failed",
        "since_utc": None,
        "batches": 0,
        "stations": 0,
        "rows_loaded": 0,
        "error": None,
    }
    try:
        if mode == "reference":
            counts = reference_data.run_reference(store, session=session)
            log.update(rows_loaded=counts["rows"] if store else 0, status="ok")
            return log

        client_id = os.environ.get("FUEL_FINDER_CLIENT_ID")
        client_secret = os.environ.get("FUEL_FINDER_CLIENT_SECRET")
        if not client_id or not client_secret:
            raise ff.CollectorError(
                "FUEL_FINDER_CLIENT_ID and FUEL_FINDER_CLIENT_SECRET are not set. "
                "Put them in .env on your laptop, or in Secret Manager for Cloud Run."
            )
        session = session or ff.make_session()
        token = ff.get_access_token(session, client_id, client_secret)
        collected_at = utc_text(started)

        if mode == "stations":
            stations, batches = fetch_all(session, token, ff.STATIONS_URL, None, max_batches)
            if max_batches is None and len(stations) < MIN_STATIONS:
                raise ff.CollectorError(
                    f"Only {len(stations)} stations, expected at least {MIN_STATIONS}."
                )
            table, rows = STATIONS_TABLE, station_rows(stations, collected_at, run_id)
        else:
            extra = None
            if mode == "changes":
                last = store.last_good_start() if store else None
                since = (last - OVERLAP) if last else (started - FALLBACK_SINCE)
                # The API wants UTC as "YYYY-MM-DD HH:MM:SS".
                log["since_utc"] = since.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
                extra = {"effective-start-timestamp": log["since_utc"]}
                print(f"Asking for price changes since {log['since_utc']} UTC")
            stations, batches = fetch_all(session, token, ff.PRICES_URL, extra, max_batches)
            rows = price_rows(stations, collected_at, run_id, mode)
            if mode == "snapshot" and max_batches is None and len(rows) < ff.MIN_ROWS_FULL_SNAPSHOT:
                raise ff.CollectorError(
                    f"Only {len(rows)} price rows, expected at least {ff.MIN_ROWS_FULL_SNAPSHOT}. "
                    "Not loading a snapshot that looks broken."
                )
            table = PRICES_TABLE
            print(ff.summarise(ff.flatten(stations, collected_at), len(stations), batches))

        log.update(batches=batches, stations=len(stations))
        if store:
            store.load(table, rows)
            print(f"Loaded {len(rows)} rows into {store.table_id(table)}")
        else:
            print(f"--no-bigquery: fetched {len(rows)} rows, loaded nothing")
        log.update(rows_loaded=len(rows) if store else 0, status="ok")
        return log
    except (ff.CollectorError, requests.RequestException) as error:
        log["error"] = str(error)[:1000]
        raise ff.CollectorError(str(error)) from error
    except Exception as error:  # e.g. a BigQuery load failed: log it, then fail.
        log["error"] = f"{type(error).__name__}: {error}"[:1000]
        raise
    finally:
        log["finished_at"] = utc_text(datetime.now(timezone.utc))
        if store:
            store.load(RUNS_TABLE, [log])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Pull Fuel Finder data into BigQuery.")
    parser.add_argument("modes", nargs="+", choices=MODES, metavar="mode", help=", ".join(MODES))
    parser.add_argument("--max-batches", type=int, default=None, help="For a quick test.")
    parser.add_argument(
        "--no-bigquery", action="store_true", help="Fetch and print a summary only."
    )
    args = parser.parse_args(argv)
    store = None
    if not args.no_bigquery:
        store = BigQueryStore(
            project=os.environ.get("BQ_PROJECT") or os.environ.get("GCP_PROJECT_ID") or None,
            dataset=os.environ.get("BQ_DATASET", "raw_fuel_finder"),
            location=os.environ.get("BQ_LOCATION", "europe-west2"),
            ref_dataset=os.environ.get("REF_DATASET", "raw_reference"),
        )
    failed = []
    for mode in args.modes:
        try:
            run(mode, store, args.max_batches)
        except Exception as error:  # noqa: BLE001  keep going: the next mode is independent
            print(f"FAILED ({mode}): {error}", file=sys.stderr)
            failed.append(mode)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
