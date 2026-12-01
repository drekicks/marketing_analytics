"""Tests for the synthetic email and paid generator (no database)."""

import math
import random
from dataclasses import replace
from datetime import date, timedelta

import pytest

from tools.synthetic_data_creation import digital_generation as dg

DAY = date(2026, 11, 24)

# Sessions and leads per (utm_campaign, Google Ads ad group), shaped like raw_ga4.events on 2026-11-24.
TRAFFIC = {
    ("brand-core", "brand-exact"): dg.Traffic(43, 3),
    ("nonbrand-export", "bigquery-export-phrase"): dg.Traffic(49, 1),
    ("year-end-planning", "year-end-planning"): dg.Traffic(220, 10),
    ("data-leaders-awareness", None): dg.Traffic(51, 2),
    ("product-update", None): dg.Traffic(83, 3),
    ("nurture-sequence", None): dg.Traffic(53, 2),
}


@pytest.fixture(scope="module")
def calendar():
    return dg.load_calendar()


@pytest.fixture(scope="module")
def ad_groups():
    return dg.default_ad_groups()


def generate(day, calendar, ad_groups, traffic=TRAFFIC):
    return dg.generate_email(day, calendar, traffic), dg.generate_paid(day, calendar, traffic, ad_groups)


def test_every_active_campaign_gets_a_row_even_without_traffic(calendar, ad_groups):
    email, paid = generate(DAY, calendar, ad_groups)
    dg.check_coverage(DAY, calendar, email, paid)
    active = {c.utm_campaign for c in calendar if c.active_on(DAY)}
    assert len(active) == 10 and "spring-webinar" not in active
    assert {r.utm_campaign for r in email} == {"product-update", "nurture-sequence", "webinar-invite"}


def test_rerun_gives_identical_rows(calendar, ad_groups):
    assert generate(DAY, calendar, ad_groups) == generate(DAY, calendar, ad_groups)
    assert generate(DAY, calendar, ad_groups) != generate(DAY + timedelta(days=1), calendar, ad_groups)


def test_funnel_invariants_hold_over_many_days_and_traffic_levels(calendar, ad_groups):
    rng = random.Random(7)
    for offset in range(60):
        day = date(2026, 11, 1) + timedelta(days=offset)
        traffic = {key: dg.Traffic(rng.choice([0, 1, 5, 40, 400]), rng.randint(0, 12)) for key in TRAFFIC}
        email, paid = generate(day, calendar, ad_groups, traffic)
        dg.check_invariants(email, paid)
        dg.check_coverage(day, calendar, email, paid)


def test_email_clicks_cover_ga4_sessions(calendar, ad_groups):
    email, _ = generate(DAY, calendar, ad_groups)
    for row in email:
        sessions = sum(t.sessions for (name, _), t in TRAFFIC.items() if name == row.utm_campaign)
        assert row.unique_clicks >= math.ceil(sessions / 0.9)


def test_paid_clicks_exceed_sessions_and_conversions_track_leads(calendar, ad_groups):
    _, paid = generate(DAY, calendar, ad_groups)
    rows = {(r.utm_campaign, r.ad_group_name): r for r in paid}
    brand = rows[("brand-core", "brand-exact")]
    assert 43 / 0.95 <= brand.clicks <= 43 / 0.80 + 1
    assert round(3 * 0.9) <= brand.platform_conversions <= round(3 * 1.3)
    assert brand.platform == "google_ads" and brand.spend > 0


def test_ad_groups_come_from_ga4_or_the_config(calendar, ad_groups):
    _, paid = generate(DAY, calendar, ad_groups)
    groups = {r.utm_campaign: r.ad_group_name for r in paid}
    assert groups["data-leaders-awareness"] == "data-leaders-awareness-video-30s"
    assert groups["sessions-model"] == "sessions-model-broad"  # no GA4 traffic: configured ad group
    assert {r.platform for r in paid if r.utm_source == "linkedin"} == {"linkedin_ads"}


def test_ungrouped_paid_traffic_joins_the_default_ad_group(calendar, ad_groups):
    traffic = {("brand-core", "brand-exact"): dg.Traffic(40, 1), ("brand-core", None): dg.Traffic(10, 1)}
    _, paid = generate(DAY, calendar, ad_groups, traffic)
    brand = [r for r in paid if r.utm_campaign == "brand-core"]
    assert len(brand) == 1 and brand[0].clicks >= 50


@pytest.mark.parametrize("change", [
    {"unique_opens": 10**6},                 # opens > delivered
    {"unique_clicks": 10**6},                # clicks > opens
    {"bounces": 0, "sends": 10**7},          # bounces != sends - delivered
])
def test_check_invariants_rejects_broken_email_rows(calendar, ad_groups, change):
    email, paid = generate(DAY, calendar, ad_groups)
    with pytest.raises(ValueError, match="email"):
        dg.check_invariants([replace(email[0], **change)], paid)


@pytest.mark.parametrize("change", [{"clicks": 10**7}, {"spend": -1.0}, {"platform_conversions": 10**6}])
def test_check_invariants_rejects_broken_paid_rows(calendar, ad_groups, change):
    email, paid = generate(DAY, calendar, ad_groups)
    with pytest.raises(ValueError, match="paid"):
        dg.check_invariants(email, [replace(paid[0], **change)])


def test_check_coverage_reports_missing_campaigns(calendar, ad_groups):
    email, paid = generate(DAY, calendar, ad_groups)
    with pytest.raises(ValueError, match="webinar-invite"):
        dg.check_coverage(DAY, calendar, [r for r in email if r.utm_campaign != "webinar-invite"], paid)
