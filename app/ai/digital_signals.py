"""
Pre-computed rankings for the digital client, mirroring insight_signals.py.

The model is told not to calculate, so every comparison it may need is worked out here
from digital_campaign_summary: channel totals (counts summed, ratios recomputed, never
averaged), pipeline per dollar, CPA, spend without leads, budget pacing and email
click-to-visit. Attribution-model comparisons arrive with #36-#38.
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

DEFAULT_PERIOD = "last_28_days"
PAID_CHANNELS = ("Paid Search", "Paid Social")
NO_CAMPAIGN = "(not set)"

# Base counts that may be summed across rows; ratios are recomputed from them.
COUNT_COLUMNS = [
    "budget", "spend", "impressions", "platform_clicks", "platform_conversions", "email_sends",
    "email_delivered", "email_unique_opens", "email_unique_clicks", "email_unsubscribes",
    "sessions", "engaged_sessions", "form_starts", "form_submits", "leads", "pipeline_value",
]

# Budget pacing outside this band is worth calling out.
PACING_LOW, PACING_HIGH = 0.85, 1.10


@dataclass(frozen=True)
class Ranked:
    name: str
    value: float


@dataclass(frozen=True)
class DigitalSignals:
    period: str
    channels: pd.DataFrame
    campaigns: pd.DataFrame
    best_pipeline_per_dollar_channel: Ranked | None
    worst_pipeline_per_dollar_channel: Ranked | None
    best_pipeline_per_dollar_campaign: Ranked | None
    worst_pipeline_per_dollar_campaign: Ranked | None
    lowest_cpa_campaign: Ranked | None
    highest_cpa_campaign: Ranked | None
    spend_without_leads: list[Ranked]
    over_budget: list[Ranked]
    under_budget: list[Ranked]
    email_click_to_visit: list[Ranked]
    total_spend: float
    total_leads: int
    total_pipeline: float


def _safe_ratio(numerator: pd.Series, denominator: pd.Series) -> pd.Series:
    return numerator.astype(float) / denominator.astype(float).where(denominator != 0)


def add_ratios(frame: pd.DataFrame) -> pd.DataFrame:
    """Recompute every ratio from the base counts (after summing rows)."""
    frame = frame.copy()
    paid = frame["spend"] > 0
    frame["ctr"] = _safe_ratio(frame["platform_clicks"], frame["impressions"])
    frame["cpc"] = _safe_ratio(frame["spend"], frame["platform_clicks"]).where(paid)
    frame["cpa"] = _safe_ratio(frame["spend"], frame["leads"]).where(paid)
    frame["pipeline_roas"] = _safe_ratio(frame["pipeline_value"], frame["spend"])
    frame["budget_pacing"] = _safe_ratio(frame["spend"], frame["budget"])
    frame["open_rate"] = _safe_ratio(frame["email_unique_opens"], frame["email_delivered"])
    frame["click_to_open_rate"] = _safe_ratio(frame["email_unique_clicks"], frame["email_unique_opens"])
    frame["click_to_visit_rate"] = _safe_ratio(
        frame["sessions"], frame["platform_clicks"] + frame["email_unique_clicks"]
    )
    frame["engagement_rate"] = _safe_ratio(frame["engaged_sessions"], frame["sessions"])
    frame["lead_rate"] = _safe_ratio(frame["leads"], frame["sessions"])
    return frame


def period_rows(summary: pd.DataFrame, period: str = DEFAULT_PERIOD) -> pd.DataFrame:
    rows = summary[summary["period"] == period]
    if rows.empty:
        raise ValueError(f"No digital data for period {period!r}.")
    return rows


def channel_totals(summary: pd.DataFrame, period: str = DEFAULT_PERIOD) -> pd.DataFrame:
    """One row per channel group: counts summed across campaigns, ratios recomputed."""
    rows = period_rows(summary, period)
    totals = rows.groupby("channel_group", as_index=False)[COUNT_COLUMNS].sum(min_count=1)
    totals[COUNT_COLUMNS] = totals[COUNT_COLUMNS].fillna(0)
    return add_ratios(totals).sort_values("pipeline_value", ascending=False, ignore_index=True)


def campaign_rows(summary: pd.DataFrame, period: str = DEFAULT_PERIOD) -> pd.DataFrame:
    """Calendar campaigns only (rows with a campaign key), ratios as in the mart."""
    rows = period_rows(summary, period)
    rows = rows[rows["campaign_key"] != NO_CAMPAIGN].copy()
    rows[COUNT_COLUMNS] = rows[COUNT_COLUMNS].fillna(0)
    return add_ratios(rows).sort_values(["channel_group", "campaign_key"], ignore_index=True)


def _ranked(frame: pd.DataFrame, name_column: str, value_column: str, best: str) -> tuple[Ranked | None, Ranked | None]:
    ranked = frame.dropna(subset=[value_column])
    if ranked.empty:
        return None, None
    ranked = ranked.sort_values(value_column, ascending=(best == "low"), kind="stable")
    first, last = ranked.iloc[0], ranked.iloc[-1]
    best_item = Ranked(str(first[name_column]), float(first[value_column]))
    worst_item = Ranked(str(last[name_column]), float(last[value_column])) if len(ranked) > 1 else None
    return best_item, worst_item


def calculate_digital_signals(summary: pd.DataFrame, period: str = DEFAULT_PERIOD) -> DigitalSignals:
    channels = channel_totals(summary, period)
    campaigns = campaign_rows(summary, period)

    paid_channels = channels[channels["channel_group"].isin(PAID_CHANNELS) & (channels["spend"] > 0)]
    paid_campaigns = campaigns[campaigns["spend"] > 0]

    best_channel, worst_channel = _ranked(paid_channels, "channel_group", "pipeline_roas", best="high")
    best_campaign, worst_campaign = _ranked(paid_campaigns, "campaign_key", "pipeline_roas", best="high")
    lowest_cpa, highest_cpa = _ranked(
        paid_campaigns[paid_campaigns["leads"] > 0], "campaign_key", "cpa", best="low"
    )

    no_leads = paid_campaigns[paid_campaigns["leads"] == 0].sort_values("spend", ascending=False)
    pacing = paid_campaigns.dropna(subset=["budget_pacing"])
    email = campaigns[(campaigns["channel_group"] == "Email") & (campaigns["email_unique_clicks"] > 0)]

    return DigitalSignals(
        period=period,
        channels=channels,
        campaigns=campaigns,
        best_pipeline_per_dollar_channel=best_channel,
        worst_pipeline_per_dollar_channel=worst_channel,
        best_pipeline_per_dollar_campaign=best_campaign,
        worst_pipeline_per_dollar_campaign=worst_campaign,
        lowest_cpa_campaign=lowest_cpa,
        highest_cpa_campaign=highest_cpa,
        spend_without_leads=[Ranked(r.campaign_key, float(r.spend)) for r in no_leads.itertuples()],
        over_budget=[Ranked(r.campaign_key, float(r.budget_pacing))
                     for r in pacing[pacing["budget_pacing"] > PACING_HIGH].itertuples()],
        under_budget=[Ranked(r.campaign_key, float(r.budget_pacing))
                      for r in pacing[pacing["budget_pacing"] < PACING_LOW].itertuples()],
        email_click_to_visit=[
            Ranked(r.campaign_key, float(r.click_to_visit_rate))
            for r in email.sort_values("click_to_visit_rate", ascending=False).itertuples()
        ],
        total_spend=float(channels["spend"].sum()),
        total_leads=int(channels["leads"].sum()),
        total_pipeline=float(channels["pipeline_value"].sum()),
    )


def _money(value: float) -> str:
    return f"${value:,.2f}"


def format_digital_signals(signals: DigitalSignals) -> str:
    """The DERIVED DIGITAL SIGNALS block: verified rankings the model should use, not recalculate."""
    lines = ["DERIVED DIGITAL SIGNALS (calculated by the application; use, do not recalculate)"]

    def add(label: str, item: Ranked | None, fmt) -> None:
        lines.append(f"{label}: {item.name} ({fmt(item.value)})" if item else f"{label}: not available")

    per_dollar = lambda v: f"{_money(v)} pipeline per $1 spent"  # noqa: E731
    add("Highest pipeline per dollar, paid channel", signals.best_pipeline_per_dollar_channel, per_dollar)
    add("Lowest pipeline per dollar, paid channel", signals.worst_pipeline_per_dollar_channel, per_dollar)
    add("Highest pipeline per dollar, paid campaign", signals.best_pipeline_per_dollar_campaign, per_dollar)
    add("Lowest pipeline per dollar, paid campaign", signals.worst_pipeline_per_dollar_campaign, per_dollar)
    add("Lowest CPA, paid campaign with leads", signals.lowest_cpa_campaign, lambda v: f"CPA {_money(v)}")
    add("Highest CPA, paid campaign with leads", signals.highest_cpa_campaign, lambda v: f"CPA {_money(v)}")

    if signals.spend_without_leads:
        lines.append("Paid campaigns with spend but no leads: " + "; ".join(
            f"{item.name} ({_money(item.value)} spent)" for item in signals.spend_without_leads))
    else:
        lines.append("Paid campaigns with spend but no leads: none")

    pacing = [f"{i.name} at {i.value:.0%} of budget (over)" for i in signals.over_budget]
    pacing += [f"{i.name} at {i.value:.0%} of budget (under)" for i in signals.under_budget]
    lines.append("Budget pacing outside 85-110%: " + ("; ".join(pacing) if pacing else "none"))

    if signals.email_click_to_visit:
        lines.append("Email click-to-visit (GA4 sessions per ESP unique click), highest first: " + "; ".join(
            f"{item.name} {item.value:.0%}" for item in signals.email_click_to_visit))

    lines.append(
        f"Totals: {_money(signals.total_spend)} spend, {signals.total_leads:,} leads, "
        f"{_money(signals.total_pipeline)} pipeline"
    )
    lines.append("Attribution comparison (last-click vs linear): not available yet; leads are credited "
                 "to the session they happened in.")
    return "\n".join(lines)
