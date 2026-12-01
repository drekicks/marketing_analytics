import logging
import os
import threading
import time
from dataclasses import dataclass

import pandas as pd
from app.config.paths import DEMO_DATA_DIR
from app.utils.file_utils import load_sql_extracts


DATA_SOURCE = os.getenv("DATA_SOURCE",
                        "csv",
                        ).strip().lower()

logger = logging.getLogger(__name__)

# How long Neon data stays cached at most (a backstop for changes to existing
# campaigns). clear_campaign_data_cache() reloads at once.
POSTGRES_CACHE_TTL_SECONDS = 600

# How often a cached app asks Neon whether campaigns were added (one cheap row).
# New campaigns appear within this window without a full reload in between.
CAMPAIGN_CHECK_SECONDS = float(os.getenv("CAMPAIGN_CHECK_SECONDS", "60"))


@dataclass(frozen=True)
class CampaignData:
    summary: pd.DataFrame
    segment: pd.DataFrame
    goals: pd.DataFrame
    unique_campaigns: pd.DataFrame


@dataclass(frozen=True)
class DigitalData:
    """The digital lead-gen demo client (GA4 + email + paid), separate from the CRM campaigns.

    summary: digital_campaign_summary, one row per period (last_28_days, all_time) x
        channel_group x campaign_key, with base counts and ratios. Sum counts, never ratios.
    freshness: digital_data_freshness, one row per source (ga4, email, paid).
    """

    summary: pd.DataFrame
    freshness: pd.DataFrame


# DigitalData field -> dbt mart (also the SQL extract name and the demo CSV name).
DIGITAL_MARTS = {
    "summary": "digital_campaign_summary",
    "freshness": "digital_data_freshness",
}
_DIGITAL_DATE_COLUMNS = ("period_start", "period_end", "first_data_date", "last_data_date")
_DIGITAL_TIMESTAMP_COLUMNS = ("last_loaded_at", "marts_built_at")


def load_csv_data() -> tuple[
    pd.DataFrame,
    pd.DataFrame,
    pd.DataFrame,
    pd.DataFrame,
]:
    """
       Load the synthetic datasets used by the hosted demo.

       CSV mode allows the application to run without requiring access
       to a locally hosted PostgreSQL database.
       """

    summary = pd.read_csv(
        DEMO_DATA_DIR
        / "campaign_summary.csv"
    )

    segment = pd.read_csv(
        DEMO_DATA_DIR
        / "campaign_segment_summary.csv"
    )

    goals = pd.read_csv(
        DEMO_DATA_DIR
        / "campaign_goals.csv"
    )

    unique_campaigns = pd.read_csv(
        DEMO_DATA_DIR
        / "unique_campaigns.csv"
    )

    return summary, segment, goals, unique_campaigns


def load_postgres_data() -> tuple[
    pd.DataFrame,
    pd.DataFrame,
    pd.DataFrame,
    pd.DataFrame,
]:
    """
    Load application datasets from the dbt marts in PostgreSQL (Neon).

    Every dataset, including campaign goals (a dbt model), comes from the
    schema set by ANALYTICS_SCHEMA. get_campaign_data() caches the result for
    POSTGRES_CACHE_TTL_SECONDS so each question doesn't re-query the database.
    """

    extracts = load_sql_extracts(
        [
            "campaign_segment_summary",
            "campaign_summary",
            "unique_campaigns_list",
            "campaign_goals",
        ]
    )

    unique_campaigns = extracts["unique_campaigns_list"]
    segment = extracts["campaign_segment_summary"]
    summary = extracts["campaign_summary"]
    goals = extracts["campaign_goals"]

    return summary, segment, goals, unique_campaigns


def load_campaign_list_version() -> tuple:
    """A small fingerprint of the campaign list (count, latest ID, latest start date)."""
    row = load_sql_extracts(["campaign_list_version"])["campaign_list_version"].iloc[0]
    return tuple(str(value) for value in row.tolist())


# In-process cache shared by every UI (Streamlit, Chainlit, CLI) and every
# user session in this process. Framework-neutral on purpose: the back end
# must not depend on one UI's caching. Failed loads are never cached.
_cache_lock = threading.Lock()
_EMPTY_CACHE = {"source": None, "data": None, "loaded_at": 0.0, "version": None, "checked_at": 0.0}
_cache: dict = dict(_EMPTY_CACHE)


def _campaign_list_unchanged(now: float) -> bool:
    """Check (at most every CAMPAIGN_CHECK_SECONDS) that no campaign was added since the load."""
    if now - _cache["checked_at"] < CAMPAIGN_CHECK_SECONDS:
        return True
    try:
        version = load_campaign_list_version()
    except Exception:  # noqa: BLE001 - keep serving cached data; retry at the next check
        logger.warning("Campaign list check failed; using cached data", exc_info=True)
        _cache["checked_at"] = now
        return True
    if _cache["version"] is not None and version != _cache["version"]:
        return False
    _cache.update(version=version, checked_at=now)
    return True


def _cache_is_fresh(source: str) -> bool:
    if _cache["data"] is None or _cache["source"] != source:
        return False
    if source == "csv":
        return True
    now = time.monotonic()
    if now - _cache["loaded_at"] >= POSTGRES_CACHE_TTL_SECONDS:
        return False
    return _campaign_list_unchanged(now)


def _version_before_load() -> tuple | None:
    try:
        return load_campaign_list_version()
    except Exception:  # noqa: BLE001 - the next check sets it
        logger.warning("Campaign list check failed before load", exc_info=True)
        return None


def get_campaign_data() -> CampaignData:
    """
    Return the campaign datasets, loading them if the cache is empty or stale.

    Call this where the data is used (per request), not at import time:
    module-level copies would never refresh in a long-running app, so new
    campaigns written to Neon would not appear until a restart.
    """
    source = DATA_SOURCE

    if source not in ("csv", "postgres"):
        raise ValueError(
            f"Unsupported DATA_SOURCE: {source}. "
            "Use 'postgres' or 'csv'."
        )

    with _cache_lock:
        if _cache_is_fresh(source):
            return _cache["data"]

        # Fingerprint first: a campaign added during the load then triggers one
        # extra reload at the next check instead of being missed until the TTL.
        version = _version_before_load() if source == "postgres" else None
        loaded = load_csv_data() if source == "csv" else load_postgres_data()

        summary, segment, goals, unique_campaigns = loaded
        data = CampaignData(
            summary=summary,
            segment=segment,
            goals=goals,
            unique_campaigns=unique_campaigns,
        )
        now = time.monotonic()
        _cache.update(source=source, data=data, loaded_at=now, version=version, checked_at=now)
        return data


def clear_campaign_data_cache() -> None:
    """Drop cached datasets (CRM and digital) so the next get_*_data() call reloads them."""
    with _cache_lock:
        _cache.update(_EMPTY_CACHE)
        _digital_cache.update(_EMPTY_DIGITAL_CACHE)


# --- digital demo client ----------------------------------------------------


def _normalize_digital(frames: dict[str, pd.DataFrame]) -> DigitalData:
    """Give dates and timestamps the same types in CSV and Postgres mode."""
    for frame in frames.values():
        for column in _DIGITAL_DATE_COLUMNS:
            if column in frame.columns:
                frame[column] = pd.to_datetime(frame[column]).dt.date
        for column in _DIGITAL_TIMESTAMP_COLUMNS:
            if column in frame.columns:
                frame[column] = pd.to_datetime(frame[column], utc=True)
    return DigitalData(**frames)


def load_digital_csv_data() -> DigitalData:
    """Read the digital demo snapshot (data/demo/digital_*.csv)."""
    return _normalize_digital({
        field: pd.read_csv(DEMO_DATA_DIR / f"{mart}.csv") for field, mart in DIGITAL_MARTS.items()
    })


def load_digital_postgres_data() -> DigitalData:
    """Read the digital marts from ANALYTICS_SCHEMA (app/sql/digital_*.sql)."""
    extracts = load_sql_extracts(list(DIGITAL_MARTS.values()))
    return _normalize_digital({field: extracts[mart] for field, mart in DIGITAL_MARTS.items()})


# Same lock and TTL as the CRM cache. The digital marts change once a day, so the
# TTL alone keeps them current; clear_campaign_data_cache() also clears this cache.
_EMPTY_DIGITAL_CACHE = {"source": None, "data": None, "loaded_at": 0.0}
_digital_cache: dict = dict(_EMPTY_DIGITAL_CACHE)


def get_digital_data() -> DigitalData:
    """
    Return the digital datasets, loading them if the cache is empty or stale.

    Like get_campaign_data(), call it where the data is used, never at import time.
    """
    source = DATA_SOURCE

    if source not in ("csv", "postgres"):
        raise ValueError(
            f"Unsupported DATA_SOURCE: {source}. "
            "Use 'postgres' or 'csv'."
        )

    with _cache_lock:
        cached = _digital_cache["data"]
        if cached is not None and _digital_cache["source"] == source and (
            source == "csv"
            or time.monotonic() - _digital_cache["loaded_at"] < POSTGRES_CACHE_TTL_SECONDS
        ):
            return cached

        data = load_digital_csv_data() if source == "csv" else load_digital_postgres_data()
        _digital_cache.update(source=source, data=data, loaded_at=time.monotonic())
        return data
