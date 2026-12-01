"""The GA4 generator config and the campaign calendar seed name the same campaigns.

The calendar seed is the single source of truth for campaign keys (plan section 3a).
Email and paid data are generated from it, so GA4 UTMs must match it exactly or
the (date, campaign_key) join in fct_channel_daily drops rows.
"""

import csv
import datetime as dt
import gzip
import json
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
CONFIG_DIR = ROOT / "tools" / "digital" / "ga4_config"
PROPERTY_YAML = CONFIG_DIR / "property.yaml"
MIXER_YAML = CONFIG_DIR / "mixer.yaml"
CALENDAR_SEED = ROOT / "marketing_analytics_dbt" / "seeds" / "digital_campaign_calendar.csv"

# Generator channels that carry campaigns, and therefore spend or sends.
CAMPAIGN_CHANNELS = ("paid_search", "paid_social", "email")
# A day inside the year-end-planning flight, so a calendar campaign is active.
SAMPLE_DAY = dt.date(2026, 11, 24)


def _load_yaml(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _seed_rows() -> list[dict[str, str]]:
    with CALENDAR_SEED.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def _config_campaigns() -> dict[str, tuple[str, str, str]]:
    """campaign name -> (channel, source, medium), from both generator YAML files."""
    channels = _load_yaml(PROPERTY_YAML)["channels"]
    campaigns: dict[str, tuple[str, str, str]] = {}
    for channel in CAMPAIGN_CHANNELS:
        cfg = channels[channel]
        for name in cfg.get("campaigns") or {}:
            campaigns[name] = (channel, cfg["source"], cfg["medium"])
    for event in _load_yaml(MIXER_YAML).get("calendar") or []:
        for channel, name in (event.get("campaigns") or {}).items():
            cfg = channels[channel]
            campaigns[name] = (channel, cfg["source"], cfg["medium"])
    return campaigns


def _active_on(row: dict[str, str], day: dt.date) -> bool:
    start = dt.date.fromisoformat(row["start_date"])
    end = dt.date.fromisoformat(row["end_date"]) if row["end_date"] else dt.date.max
    return start <= day <= end


def test_seed_campaign_keys_are_unique_and_normalized():
    keys = [row["campaign_key"] for row in _seed_rows()]
    assert len(keys) == len(set(keys))
    for row in _seed_rows():
        assert row["campaign_key"] == row["utm_campaign"].strip().lower()


def test_generator_config_campaigns_match_calendar_seed():
    seed = {
        row["utm_campaign"]: (row["channel"], row["utm_source"], row["utm_medium"])
        for row in _seed_rows()
    }
    assert _config_campaigns() == seed


def test_flighted_campaign_dates_match_calendar_seed():
    """Campaigns that exist only as calendar events run on exactly the seed's dates.

    An event can also boost an always-on campaign (spring-webinar boosts the
    webinar-invite email); those keep their own open-ended seed dates.
    """
    seed = {row["utm_campaign"]: row for row in _seed_rows()}
    channels = _load_yaml(PROPERTY_YAML)["channels"]
    always_on = {name for channel in CAMPAIGN_CHANNELS for name in channels[channel].get("campaigns") or {}}
    for event in _load_yaml(MIXER_YAML).get("calendar") or []:
        for name in set((event.get("campaigns") or {}).values()) - always_on:
            assert (str(event["from"]), str(event["to"])) == (
                seed[name]["start_date"],
                seed[name]["end_date"],
            ), name


def test_generated_day_utm_campaigns_match_calendar_seed(tmp_path):
    """Generate one real day and compare its distinct campaigns with the seed.

    Uses session_traffic_source_last_click.cross_channel_campaign, the only field
    that carries the campaign for every channel, including gclid-only paid search.
    """
    cli = pytest.importorskip("ga4synth.cli", reason="pip install -r requirements-digital.txt")
    exit_code = cli.main([
        "--property", str(PROPERTY_YAML),
        "--mixer", str(MIXER_YAML),
        "generate", "--date", SAMPLE_DAY.isoformat(), "--out", str(tmp_path),
    ])
    assert exit_code == 0

    shard = tmp_path / f"events_{SAMPLE_DAY:%Y%m%d}.json.gz"
    generated = set()
    with gzip.open(shard, "rt", encoding="utf-8") as handle:
        for line in handle:
            row = json.loads(line)
            campaign = (row.get("session_traffic_source_last_click") or {}).get("cross_channel_campaign") or {}
            if campaign.get("medium") in {"cpc", "paid_social", "email"}:
                generated.add(campaign["campaign_name"])

    expected = {row["utm_campaign"] for row in _seed_rows() if _active_on(row, SAMPLE_DAY)}
    assert generated == expected
