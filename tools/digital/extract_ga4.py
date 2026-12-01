"""
Extract one GA4 export day from BigQuery into Neon raw_ga4.events.

Run from the repo root (needs `pip install -r requirements-digital.txt`):
    python -m tools.digital.extract_ga4 --date 2026-11-24 [--dry-run]

Each run:
1. Counts the rows of `<GCP_PROJECT>.<GA4_DATASET>.events_YYYYMMDD` in BigQuery.
2. Reads that table: top-level fields, struct fields flattened, and event_params
   kept as a JSON string (TO_JSON_STRING). There is no UNNEST; flattening the
   params belongs in dbt staging. About 5 MB scanned per day.
3. In one Neon transaction, as role pipeline_loader: deletes the day's rows,
   COPYs the new ones, and counts them. If the Neon count differs from the
   BigQuery count the transaction rolls back, so a rerun never duplicates rows
   and a partial load never commits.

BigQuery uses Application Default Credentials (locally: gcloud impersonating
ga4-pipeline; in Actions: Workload Identity Federation). Neon uses
PIPELINE_DB_USER / PIPELINE_DB_PASSWORD with the DB_HOST / DB_NAME / DB_PORT /
DB_SSLMODE settings. The script prints counts only, never row data.

Exit codes: 0 loaded (or dry run), 1 failure (including a count mismatch),
3 the day's table does not exist in BigQuery yet.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from datetime import date

SOURCE_TABLE_MISSING = 3

# BigQuery expression -> raw_ga4.events column, in COPY order.
COLUMNS: list[tuple[str, str]] = [
    ("parse_date('%Y%m%d', event_date)", "event_date"),
    ("event_timestamp", "event_timestamp"),
    ("event_name", "event_name"),
    ("user_pseudo_id", "user_pseudo_id"),
    ("to_json_string(event_params)", "event_params"),
    ("event_value_in_usd", "event_value_in_usd"),
    ("collected_traffic_source.manual_source", "collected_source"),
    ("collected_traffic_source.manual_medium", "collected_medium"),
    ("collected_traffic_source.manual_campaign_name", "collected_campaign"),
    ("collected_traffic_source.manual_term", "collected_term"),
    ("collected_traffic_source.manual_content", "collected_content"),
    ("collected_traffic_source.gclid", "collected_gclid"),
    ("session_traffic_source_last_click.cross_channel_campaign.source", "session_source"),
    ("session_traffic_source_last_click.cross_channel_campaign.medium", "session_medium"),
    ("session_traffic_source_last_click.cross_channel_campaign.campaign_name", "session_campaign"),
    ("session_traffic_source_last_click.cross_channel_campaign.default_channel_group", "session_channel_group"),
    ("session_traffic_source_last_click.google_ads_campaign.campaign_name", "session_google_ads_campaign"),
    ("session_traffic_source_last_click.google_ads_campaign.ad_group_name", "session_google_ads_ad_group"),
    ("traffic_source.source", "first_user_source"),
    ("traffic_source.medium", "first_user_medium"),
    ("traffic_source.name", "first_user_campaign"),
    ("device.category", "device_category"),
    ("geo.country", "geo_country"),
    ("privacy_info.analytics_storage", "analytics_storage"),
]

TARGET_TABLE = "raw_ga4.events"
# GCP project IDs and BigQuery dataset names; both are inserted into SQL text.
_PROJECT_PATTERN = re.compile(r"^[a-z][a-z0-9-]{4,28}[a-z0-9]$")
_DATASET_PATTERN = re.compile(r"^[A-Za-z0-9_]{1,1024}$")


class ReconciliationError(RuntimeError):
    """The Neon row count for the day does not match BigQuery."""


def source_table(project: str, dataset: str, day: date) -> str:
    """The fully qualified, validated events_YYYYMMDD table name."""
    if not _PROJECT_PATTERN.match(project):
        raise ValueError(f"Invalid GCP project id {project!r}.")
    if not _DATASET_PATTERN.match(dataset):
        raise ValueError(f"Invalid BigQuery dataset name {dataset!r}.")
    return f"`{project}.{dataset}.events_{day:%Y%m%d}`"


def build_extract_query(table: str) -> str:
    select_list = ",\n    ".join(f"{expression} as {column}" for expression, column in COLUMNS)
    return f"select\n    {select_list}\nfrom {table}"


def build_count_query(table: str) -> str:
    return f"select count(*) as row_count from {table}"


def check_reconciliation(day: date, bigquery_count: int, neon_count: int) -> None:
    if bigquery_count != neon_count:
        raise ReconciliationError(
            f"{day}: BigQuery has {bigquery_count:,} rows but Neon would have {neon_count:,}; "
            "rolled back, nothing changed."
        )


def fetch_day(client, project: str, dataset: str, day: date) -> tuple[int, list[tuple]]:
    """BigQuery count(*) for the day and the extracted rows, in COLUMNS order."""
    table = source_table(project, dataset, day)
    bigquery_count = next(iter(client.query(build_count_query(table)).result())).row_count
    rows = [tuple(row.values()) for row in client.query(build_extract_query(table)).result()]
    return bigquery_count, rows


def load_day(engine, day: date, rows: list[tuple], bigquery_count: int) -> int:
    """Replace the day in raw_ga4.events in one transaction; return the Neon row count."""
    from sqlalchemy import text

    column_list = ", ".join(column for _, column in COLUMNS)
    with engine.begin() as connection:
        connection.execute(text(f"delete from {TARGET_TABLE} where event_date = :day"), {"day": day})
        with connection.connection.cursor() as cursor:
            with cursor.copy(f"copy {TARGET_TABLE} ({column_list}) from stdin") as copy:
                for row in rows:
                    copy.write_row(row)
        neon_count = connection.execute(
            text(f"select count(*) from {TARGET_TABLE} where event_date = :day"), {"day": day}
        ).scalar_one()
        # Raising here rolls the whole transaction back, delete included.
        check_reconciliation(day, bigquery_count, neon_count)
    return neon_count


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--date", type=date.fromisoformat, required=True,
                        help="Export day to load (YYYY-MM-DD, property timezone).")
    parser.add_argument("--project", default=os.getenv("GCP_PROJECT"),
                        help="GCP project (default: $GCP_PROJECT).")
    parser.add_argument("--dataset", default=os.getenv("GA4_DATASET", "ga4_synth"),
                        help="BigQuery dataset (default: $GA4_DATASET or ga4_synth).")
    parser.add_argument("--dry-run", action="store_true", help="Read BigQuery only; write nothing.")
    args = parser.parse_args(argv)

    if not args.project:
        parser.error("set --project or GCP_PROJECT")

    from google.api_core.exceptions import NotFound
    from google.cloud import bigquery

    client = bigquery.Client(project=args.project)
    try:
        bigquery_count, rows = fetch_day(client, args.project, args.dataset, args.date)
    except NotFound:
        print(f"{args.date}: events_{args.date:%Y%m%d} not found in {args.project}.{args.dataset}; nothing loaded.")
        return SOURCE_TABLE_MISSING

    if len(rows) != bigquery_count:
        raise ReconciliationError(
            f"{args.date}: BigQuery count(*) is {bigquery_count:,} but the extract returned {len(rows):,} rows."
        )
    print(f"{args.date}: {bigquery_count:,} rows in BigQuery.")

    if args.dry_run:
        print("Dry run: nothing written.")
        return 0

    from app.utils.database import get_pipeline_engine

    neon_count = load_day(get_pipeline_engine(), args.date, rows, bigquery_count)
    print(f"{args.date}: loaded {neon_count:,} rows into {TARGET_TABLE}; counts match.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except ReconciliationError as error:
        print(f"Reconciliation failed: {error}", file=sys.stderr)
        sys.exit(1)
