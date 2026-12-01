"""
Export the digital marts to the demo snapshot (data/demo/digital_*.csv) used in CSV mode.

Run from the repo root after `dbt build --target neon --select +digital`:
    python -m app.extracts.digital_extract

It overwrites the demo CSVs, so it checks the marts first and writes nothing if a check fails.
"""

import pandas as pd

from app.utils.data_loader import DIGITAL_MARTS
from app.utils.file_utils import file_export, load_sql_extracts

EXPECTED_PERIODS = {"last_28_days", "all_time"}
EXPECTED_SOURCES = {"ga4", "email", "paid"}


def validate_digital_extracts(summary: pd.DataFrame, freshness: pd.DataFrame) -> list[str]:
    """Problems that would make the snapshot misleading; empty when it is fine to export."""
    problems = []
    if summary.empty:
        problems.append("digital_campaign_summary is empty")
    elif set(summary["period"]) != EXPECTED_PERIODS:
        problems.append(f"digital_campaign_summary periods are {sorted(set(summary['period']))}")
    if set(freshness["source"]) != EXPECTED_SOURCES:
        problems.append(f"digital_data_freshness sources are {sorted(set(freshness['source']))}")
    if not summary.empty and summary.duplicated(["period", "channel_group", "campaign_key"]).any():
        problems.append("digital_campaign_summary has duplicate period/channel/campaign rows")
    return problems


def export_digital_results() -> bool:
    extracts = load_sql_extracts(list(DIGITAL_MARTS.values()))
    summary = extracts[DIGITAL_MARTS["summary"]]
    freshness = extracts[DIGITAL_MARTS["freshness"]]

    problems = validate_digital_extracts(summary, freshness)
    if problems:
        print("Digital export stopped:\n  " + "\n  ".join(problems))
        return False

    for mart, frame in extracts.items():
        file_export(frame, f"{mart}.csv")
    print("Digital demo snapshot exported.")
    return True


if __name__ == "__main__":
    raise SystemExit(0 if export_digital_results() else 1)
