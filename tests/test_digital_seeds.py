"""The digital dbt seeds cover everything the GA4 generator config can emit.

utm_channel_rules must put every generator source/medium in the same channel group
GA4 itself reports (property.yaml `channel_group`), and ga4_event_map must list every
event the generator tracks. If a config change adds a source or an event, these fail
before dbt silently files it under Unassigned or drops it from the funnel.
"""

import csv
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
PROPERTY_YAML = ROOT / "tools" / "digital" / "ga4_config" / "property.yaml"
SEEDS = ROOT / "marketing_analytics_dbt" / "seeds"

# Events GA4 records on its own, whatever the property's tracking settings say.
AUTOMATIC_EVENTS = {"session_start", "first_visit", "page_view", "user_engagement"}


def _seed(name: str) -> list[dict[str, str]]:
    with (SEEDS / f"{name}.csv").open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def _property() -> dict:
    return yaml.safe_load(PROPERTY_YAML.read_text(encoding="utf-8"))


def classify(source: str | None, medium: str | None) -> tuple[str, str]:
    """Apply utm_channel_rules the way staging will: lower/trim, lowest rule_order wins."""
    source = (source or "").strip().lower()
    medium = (medium or "").strip().lower()
    rules = sorted(_seed("utm_channel_rules"), key=lambda rule: int(rule["rule_order"]))
    for rule in rules:
        if rule["utm_source"] in ("*", source) and rule["utm_medium"] in ("*", medium):
            return rule["channel_group"], rule["normalized_source"] or source
    raise AssertionError("utm_channel_rules has no catch-all rule")


def _generator_sources() -> list[tuple[str, str, str]]:
    """(source, medium, GA4 channel_group) for every source a generator channel can send."""
    combos = []
    for channel in _property()["channels"].values():
        combos.append((channel["source"], channel["medium"], channel["channel_group"]))
        for source, other in (channel.get("other_sources") or {}).items():
            combos.append((source, other["medium"], channel["channel_group"]))
    return combos


def test_every_generator_source_maps_to_its_ga4_channel_group():
    for source, medium, channel_group in _generator_sources():
        assert classify(source, medium)[0] == channel_group, (source, medium)


def test_channel_rules_normalize_and_fall_back():
    assert classify(" LinkedIn.com ", "Paid_Social") == ("Paid Social", "linkedin")
    assert classify("facebook", "paid_social") == ("Paid Social", "facebook")
    assert classify("somewhere", "banner") == ("Unassigned", "somewhere")
    assert classify(None, None)[0] == "Unassigned"


def test_event_map_covers_every_generator_event():
    tracking = _property()["tracking"]
    tracked = {name for name, enabled in tracking["events"].items() if enabled}
    custom = {event["name"] for event in tracking.get("custom_events") or []}
    mapped = {row["event_name"] for row in _seed("ga4_event_map")}
    assert AUTOMATIC_EVENTS | tracked | custom <= mapped


def test_lead_funnel_is_ordered_and_generate_lead_is_the_only_lead():
    rows = {row["event_name"]: row for row in _seed("ga4_event_map")}
    funnel = sorted((int(row["funnel_step"]), name) for name, row in rows.items() if row["funnel_step"])
    assert [name for _, name in funnel] == ["session_start", "form_start", "form_submit", "generate_lead"]
    assert [name for name, row in rows.items() if row["conversion_type"] == "lead"] == ["generate_lead"]


def test_every_generator_lead_value_falls_in_exactly_one_tier():
    tiers = _seed("lead_value_tiers")
    values = _property()["leads"]["value"]["choice"]
    for value in map(float, values):
        matches = [t for t in tiers if float(t["min_value"]) <= value < float(t["max_value"])]
        assert len(matches) == 1, value
        assert float(matches[0]["expected_value"]) == value
