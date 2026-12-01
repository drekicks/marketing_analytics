"""
Generate one day of synthetic email and paid media data that reconciles with GA4.

Run from the repo root after the GA4 day is in Neon (tools/digital/extract_ga4.py):
    python -m tools.synthetic_data_creation.digital_generation --date 2026-11-24 [--dry-run]

Each run:
1. Reads the campaigns active that day from the calendar seed
   (marketing_analytics_dbt/seeds/digital_campaign_calendar.csv).
2. Reads that day's GA4 sessions and leads per campaign (and Google Ads ad group)
   from raw_ga4.events. Consent-denied rows carry no session, so GA4 sees fewer
   sessions than the platforms report clicks, as in real data.
3. Works backwards from GA4 so the three sources agree:
   - Paid: clicks = sessions / landing rate (0.80-0.95); impressions = clicks / CTR;
     spend = clicks x CPC; platform conversions = GA4 leads x 0.9-1.3 (platforms over-claim).
   - Email: unique clicks = sessions / 0.70-0.90 (always >= sessions / 0.9), then opens,
     delivered, sends, bounces and unsubscribes from typical B2B rates.
   Every active campaign gets a row, even on a day GA4 shows no traffic for it.
4. Replaces the day in raw_digital.email_daily and raw_digital.paid_daily in one
   transaction, as role pipeline_loader, and checks the row counts.

Every random draw is seeded from the date and campaign, so a rerun gives the same
rows and totals. Email campaigns send daily (drip and triggered programs), because
GA4 shows email sessions every day and each daily row must satisfy
clicks <= opens <= delivered <= sends.

Exit codes: 0 loaded (or dry run), 1 failure, 3 the GA4 day is not in raw_ga4.events.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import math
import random
import sys
from collections import defaultdict
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
CALENDAR_SEED = ROOT / "marketing_analytics_dbt" / "seeds" / "digital_campaign_calendar.csv"
PROPERTY_YAML = ROOT / "tools" / "digital" / "ga4_config" / "property.yaml"

GA4_DAY_MISSING = 3
ESP_NAME = "hubspot"
PLATFORMS = {"google": "google_ads", "linkedin": "linkedin_ads"}

# Paid media assumptions. (low, high) ranges, drawn per day and ad group.
LANDING_RATE = (0.80, 0.95)          # GA4 sessions per platform click
PLATFORM_OVER_REPORT = (0.90, 1.30)  # platform conversions per GA4 lead
CTR = {"brand-core": (0.12, 0.20), "google": (0.03, 0.07), "linkedin": (0.004, 0.008)}
CPC = {
    "brand-core": (1.50, 3.00),
    "nonbrand-export": (4.00, 8.00),
    "sessions-model": (3.50, 6.50),
    "competitor-terms": (6.00, 11.00),
    "year-end-planning": (3.50, 6.50),
    "linkedin": (6.00, 11.00),
}

# Email assumptions.
EMAIL_SESSIONS_PER_CLICK = (0.70, 0.90)  # GA4 sessions per ESP unique click
CLICK_TO_OPEN = (0.10, 0.20)
OPEN_RATE = (0.25, 0.45)                 # inflated by Apple Mail privacy, as in real ESPs
BOUNCE_RATE = (0.005, 0.02)
UNSUBSCRIBE_RATE = (0.001, 0.003)        # of delivered


@dataclass(frozen=True)
class Campaign:
    campaign_key: str
    display_name: str
    channel: str
    utm_source: str
    utm_medium: str
    utm_campaign: str
    start_date: date
    end_date: date | None

    def active_on(self, day: date) -> bool:
        return self.start_date <= day and (self.end_date is None or day <= self.end_date)


@dataclass
class Traffic:
    sessions: int = 0
    leads: int = 0


@dataclass
class EmailRow:
    report_date: date
    esp_name: str
    campaign_name: str
    utm_source: str
    utm_medium: str
    utm_campaign: str
    sends: int
    delivered: int
    bounces: int
    unique_opens: int
    unique_clicks: int
    unsubscribes: int


@dataclass
class PaidRow:
    report_date: date
    platform: str
    campaign_name: str
    ad_group_name: str
    utm_source: str
    utm_medium: str
    utm_campaign: str
    impressions: int
    clicks: int
    spend: float
    platform_conversions: int


def load_calendar(path: Path = CALENDAR_SEED) -> list[Campaign]:
    with path.open(newline="", encoding="utf-8") as handle:
        return [
            Campaign(
                campaign_key=row["campaign_key"],
                display_name=row["display_name"],
                channel=row["channel"],
                utm_source=row["utm_source"],
                utm_medium=row["utm_medium"],
                utm_campaign=row["utm_campaign"],
                start_date=date.fromisoformat(row["start_date"]),
                end_date=date.fromisoformat(row["end_date"]) if row["end_date"] else None,
            )
            for row in csv.DictReader(handle)
        ]


def default_ad_groups(path: Path = PROPERTY_YAML) -> dict[str, str]:
    """campaign -> ad group: Google Ads ad groups and LinkedIn creatives from the GA4 config."""
    channels = yaml.safe_load(path.read_text(encoding="utf-8"))["channels"]
    groups = {}
    for name, entry in (channels["paid_search"].get("campaigns") or {}).items():
        groups[name] = entry["ad_group"]
    for name, entry in (channels["paid_social"].get("campaigns") or {}).items():
        groups[name] = f"{name}-{entry['content']}"
    return groups


def rng_for(day: date, *keys: str) -> random.Random:
    """A generator seeded from the date and keys, so reruns repeat every draw."""
    digest = hashlib.sha256("|".join([day.isoformat(), *keys]).encode()).hexdigest()
    return random.Random(int(digest[:16], 16))


def generate_paid(
    day: date,
    campaigns: list[Campaign],
    traffic: dict[tuple[str, str | None], Traffic],
    ad_groups: dict[str, str],
) -> list[PaidRow]:
    rows = []
    for campaign in campaigns:
        if campaign.channel not in ("paid_search", "paid_social") or not campaign.active_on(day):
            continue
        # GA4 knows the ad group only for Google Ads clicks; everything else goes to the
        # campaign's configured ad group (LinkedIn creative, or the campaign name).
        observed = {group: t for (name, group), t in traffic.items() if name == campaign.utm_campaign and group}
        ungrouped = traffic.get((campaign.utm_campaign, None), Traffic())
        default_group = ad_groups.get(campaign.utm_campaign, campaign.utm_campaign)
        if ungrouped.sessions or not observed:
            base = observed.get(default_group, Traffic())
            observed[default_group] = Traffic(base.sessions + ungrouped.sessions, base.leads + ungrouped.leads)
        for ad_group, ga4 in sorted(observed.items()):
            rng = rng_for(day, "paid", campaign.utm_campaign, ad_group)
            clicks = math.ceil(ga4.sessions / rng.uniform(*LANDING_RATE)) if ga4.sessions else rng.randint(0, 3)
            ctr_range = CTR.get(campaign.utm_campaign, CTR[campaign.utm_source])
            impressions = max(clicks, round(clicks / rng.uniform(*ctr_range))) if clicks else rng.randint(40, 400)
            cpc_range = CPC.get(campaign.utm_campaign, CPC.get(campaign.utm_source, (3.0, 6.0)))
            spend = round(clicks * rng.uniform(*cpc_range), 2)
            conversions = min(clicks, round(ga4.leads * rng.uniform(*PLATFORM_OVER_REPORT)))
            rows.append(PaidRow(
                report_date=day,
                platform=PLATFORMS[campaign.utm_source],
                campaign_name=campaign.display_name,
                ad_group_name=ad_group,
                utm_source=campaign.utm_source,
                utm_medium=campaign.utm_medium,
                utm_campaign=campaign.utm_campaign,
                impressions=impressions,
                clicks=clicks,
                spend=spend,
                platform_conversions=conversions,
            ))
    return rows


def generate_email(
    day: date,
    campaigns: list[Campaign],
    traffic: dict[tuple[str, str | None], Traffic],
) -> list[EmailRow]:
    rows = []
    for campaign in campaigns:
        if campaign.channel != "email" or not campaign.active_on(day):
            continue
        sessions = sum(t.sessions for (name, _), t in traffic.items() if name == campaign.utm_campaign)
        rng = rng_for(day, "email", campaign.utm_campaign)
        clicks = math.ceil(sessions / rng.uniform(*EMAIL_SESSIONS_PER_CLICK)) if sessions else rng.randint(0, 3)
        opens = max(clicks, math.ceil(clicks / rng.uniform(*CLICK_TO_OPEN)), rng.randint(20, 60))
        delivered = math.ceil(opens / rng.uniform(*OPEN_RATE))
        sends = math.ceil(delivered / (1 - rng.uniform(*BOUNCE_RATE)))
        rows.append(EmailRow(
            report_date=day,
            esp_name=ESP_NAME,
            campaign_name=campaign.display_name,
            utm_source=campaign.utm_source,
            utm_medium=campaign.utm_medium,
            utm_campaign=campaign.utm_campaign,
            sends=sends,
            delivered=delivered,
            bounces=sends - delivered,
            unique_opens=opens,
            unique_clicks=clicks,
            unsubscribes=round(delivered * rng.uniform(*UNSUBSCRIBE_RATE)),
        ))
    return rows


def check_invariants(email_rows: list[EmailRow], paid_rows: list[PaidRow]) -> None:
    """The funnel rules #28's staging tests enforce; fail before anything is written."""
    problems = []
    for r in email_rows:
        if not (0 <= r.unique_clicks <= r.unique_opens <= r.delivered <= r.sends):
            problems.append(f"email {r.utm_campaign}: clicks <= opens <= delivered <= sends broken")
        if r.bounces != r.sends - r.delivered or not 0 <= r.unsubscribes <= r.delivered:
            problems.append(f"email {r.utm_campaign}: bounces or unsubscribes out of range")
    for r in paid_rows:
        if not (0 <= r.platform_conversions <= r.clicks <= r.impressions) or r.spend < 0:
            problems.append(f"paid {r.utm_campaign}/{r.ad_group_name}: conversions <= clicks <= impressions "
                            "or spend >= 0 broken")
    if problems:
        raise ValueError("Generated rows break the funnel rules:\n" + "\n".join(problems))


def check_coverage(day: date, campaigns: list[Campaign], email_rows, paid_rows) -> None:
    """Every campaign active that day has a row (row-count check)."""
    expected = {c.utm_campaign for c in campaigns if c.active_on(day)}
    generated = {r.utm_campaign for r in email_rows} | {r.utm_campaign for r in paid_rows}
    if generated != expected:
        raise ValueError(f"{day}: campaigns missing {sorted(expected - generated)}, "
                         f"unexpected {sorted(generated - expected)}")


GA4_TRAFFIC_SQL = """
with events as (
    select
        session_campaign,
        session_google_ads_ad_group,
        event_name,
        user_pseudo_id || ':'
            || jsonb_path_query_first(event_params, '$[*] ? (@.key == "ga_session_id").value.int_value')::text
            as session_key
    from raw_ga4.events
    where event_date = :day
      and user_pseudo_id is not null
      and session_medium in ('cpc', 'paid_social', 'email')
)
select
    session_campaign,
    session_google_ads_ad_group,
    count(distinct session_key) as sessions,
    sum(case when event_name = 'generate_lead' then 1 else 0 end) as leads
from events
group by 1, 2
"""


def fetch_ga4_traffic(engine, day: date) -> tuple[int, dict[tuple[str, str | None], Traffic]]:
    """The day's GA4 row count and sessions/leads per (campaign, ad group)."""
    from sqlalchemy import text

    with engine.connect() as connection:
        total = connection.execute(
            text("select count(*) from raw_ga4.events where event_date = :day"), {"day": day}
        ).scalar_one()
        traffic: dict[tuple[str, str | None], Traffic] = defaultdict(Traffic)
        for campaign, ad_group, sessions, leads in connection.execute(text(GA4_TRAFFIC_SQL), {"day": day}):
            traffic[(campaign, ad_group)] = Traffic(int(sessions), int(leads))
    return total, dict(traffic)


def load_day(engine, day: date, email_rows: list[EmailRow], paid_rows: list[PaidRow]) -> tuple[int, int]:
    """Replace the day in both raw tables in one transaction; return the loaded row counts."""
    from sqlalchemy import text

    def insert(connection, table: str, rows: list) -> int:
        connection.execute(text(f"delete from {table} where report_date = :day"), {"day": day})
        if rows:
            columns = list(asdict(rows[0]))
            connection.execute(
                text(f"insert into {table} ({', '.join(columns)}) values ({', '.join(':' + c for c in columns)})"),
                [asdict(row) for row in rows],
            )
        count = connection.execute(
            text(f"select count(*) from {table} where report_date = :day"), {"day": day}
        ).scalar_one()
        if count != len(rows):
            raise ValueError(f"{table}: expected {len(rows)} rows for {day}, found {count}; rolled back.")
        return count

    with engine.begin() as connection:
        return (insert(connection, "raw_digital.email_daily", email_rows),
                insert(connection, "raw_digital.paid_daily", paid_rows))


def summarize(day: date, email_rows: list[EmailRow], paid_rows: list[PaidRow]) -> str:
    sends = sum(r.sends for r in email_rows)
    clicks = sum(r.unique_clicks for r in email_rows)
    spend = sum(r.spend for r in paid_rows)
    paid_clicks = sum(r.clicks for r in paid_rows)
    conversions = sum(r.platform_conversions for r in paid_rows)
    return (f"{day}: email {len(email_rows)} rows, {sends:,} sends, {clicks:,} unique clicks | "
            f"paid {len(paid_rows)} rows, {paid_clicks:,} clicks, ${spend:,.2f} spend, "
            f"{conversions} platform conversions")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--date", type=date.fromisoformat, required=True, help="Day to generate (YYYY-MM-DD).")
    parser.add_argument("--dry-run", action="store_true", help="Generate and print, but write nothing.")
    args = parser.parse_args(argv)

    from app.utils.database import get_pipeline_engine

    engine = get_pipeline_engine()
    ga4_rows, traffic = fetch_ga4_traffic(engine, args.date)
    if ga4_rows == 0:
        print(f"{args.date}: no GA4 rows in raw_ga4.events; run tools.digital.extract_ga4 first. Nothing generated.")
        return GA4_DAY_MISSING

    campaigns = load_calendar()
    email_rows = generate_email(args.date, campaigns, traffic)
    paid_rows = generate_paid(args.date, campaigns, traffic, default_ad_groups())
    check_invariants(email_rows, paid_rows)
    check_coverage(args.date, campaigns, email_rows, paid_rows)
    print(summarize(args.date, email_rows, paid_rows))

    if args.dry_run:
        print("Dry run: nothing written.")
        return 0

    email_count, paid_count = load_day(engine, args.date, email_rows, paid_rows)
    print(f"{args.date}: loaded {email_count} rows into raw_digital.email_daily and "
          f"{paid_count} rows into raw_digital.paid_daily.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
