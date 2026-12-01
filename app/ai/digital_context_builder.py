"""
DigitalData -> labelled text for the LLM (the digital counterpart of context_builder.py).

The context covers one period (last 28 days by default) and holds, in order: the
synthetic-data and freshness lines, a channel table, a campaign table, the email funnel
and the DERIVED DIGITAL SIGNALS. Every number is formatted here, so the model copies
values instead of calculating them.
"""

from __future__ import annotations

import pandas as pd

from app.ai.digital_signals import (
    DEFAULT_PERIOD,
    calculate_digital_signals,
    format_digital_signals,
)
from app.utils.data_loader import DigitalData

PERIOD_LABELS = {"last_28_days": "last 28 days", "all_time": "all time"}
SOURCE_LABELS = {"ga4": "GA4", "email": "email", "paid": "paid media"}


def _money(value) -> str:
    return "n/a" if pd.isna(value) else f"${float(value):,.2f}"


def _count(value) -> str:
    return "n/a" if pd.isna(value) else f"{int(round(float(value))):,}"


def _pct(value) -> str:
    return "n/a" if pd.isna(value) else f"{float(value):.1%}"


def _per_dollar(value) -> str:
    return "n/a" if pd.isna(value) else f"${float(value):,.2f}"


def _table(headers: list[str], rows: list[list[str]]) -> list[str]:
    lines = [" | ".join(headers), " | ".join("---" for _ in headers)]
    lines += [" | ".join(row) for row in rows]
    return lines


def build_freshness_line(freshness: pd.DataFrame) -> str:
    """'Data through 2026-11-24 (GA4, email, paid media) . refreshed 2026-12-01 18:50 UTC'."""
    if freshness.empty:
        return "Data freshness: unknown"
    through = min(freshness["last_data_date"])
    sources = ", ".join(SOURCE_LABELS.get(s, s) for s in freshness["source"])
    built = max(freshness["marts_built_at"])
    return f"Data through {through} ({sources}) · refreshed {built:%Y-%m-%d %H:%M} UTC"


def _freshness_detail(freshness: pd.DataFrame) -> list[str]:
    rows = [
        [SOURCE_LABELS.get(r.source, r.source), str(r.first_data_date), str(r.last_data_date),
         _count(r.days_with_data), f"{r.last_loaded_at:%Y-%m-%d %H:%M} UTC"]
        for r in freshness.itertuples()
    ]
    return _table(["Source", "First day", "Last day", "Days with data", "Last loaded"], rows)


def _channel_table(channels: pd.DataFrame) -> list[str]:
    rows = [
        [r.channel_group, _money(r.spend), _count(r.platform_clicks), _pct(r.ctr), _money(r.cpc),
         _count(r.sessions), _pct(r.engagement_rate), _count(r.leads), _pct(r.lead_rate),
         _money(r.cpa), _money(r.pipeline_value), _per_dollar(r.pipeline_roas)]
        for r in channels.itertuples()
    ]
    return _table(
        ["Channel", "Spend", "Platform clicks", "CTR", "CPC", "GA4 sessions", "Engagement rate",
         "Leads", "Lead rate", "CPA", "Pipeline", "Pipeline per $1"],
        rows,
    )


def _campaign_table(campaigns: pd.DataFrame) -> list[str]:
    paid = campaigns[campaigns["channel_group"].isin(["Paid Search", "Paid Social"])]
    rows = [
        [r.campaign_key, r.campaign_name, r.channel_group, _money(r.spend), _money(r.budget),
         _pct(r.budget_pacing), _count(r.platform_clicks), _count(r.sessions), _count(r.leads),
         _money(r.cpa), _money(r.pipeline_value), _per_dollar(r.pipeline_roas)]
        for r in paid.itertuples()
    ]
    return _table(
        ["Campaign key", "Campaign", "Channel", "Spend", "Budget", "Budget pacing", "Platform clicks",
         "GA4 sessions", "Leads", "CPA", "Pipeline", "Pipeline per $1"],
        rows,
    )


def _email_funnel(campaigns: pd.DataFrame) -> list[str]:
    email = campaigns[campaigns["channel_group"] == "Email"]
    if email.empty:
        return ["No email campaigns in this period."]
    rows = [
        [r.campaign_key, _count(r.email_sends), _count(r.email_delivered), _pct(r.open_rate),
         _pct(r.click_to_open_rate), _count(r.email_unique_clicks), _count(r.sessions),
         _pct(r.click_to_visit_rate), _count(r.leads), _money(r.pipeline_value)]
        for r in email.itertuples()
    ]
    total = email.sum(numeric_only=True)
    rows.append([
        "All email", _count(total["email_sends"]), _count(total["email_delivered"]),
        _pct(total["email_unique_opens"] / total["email_delivered"] if total["email_delivered"] else None),
        _pct(total["email_unique_clicks"] / total["email_unique_opens"] if total["email_unique_opens"] else None),
        _count(total["email_unique_clicks"]), _count(total["sessions"]),
        _pct(total["sessions"] / total["email_unique_clicks"] if total["email_unique_clicks"] else None),
        _count(total["leads"]), _money(total["pipeline_value"]),
    ])
    return _table(
        ["Email campaign", "Sends", "Delivered", "Open rate", "Click-to-open", "Unique clicks",
         "GA4 sessions", "Click-to-visit", "Leads", "Pipeline"],
        rows,
    ) + [
        "Caveat: this is an aggregate, campaign-level funnel (ESP clicks -> GA4 email sessions -> leads). "
        "Individual email clickers are not matched to site visitors."
    ]


def build_digital_context(data: DigitalData, analysis_type: str = "channel", period: str = DEFAULT_PERIOD) -> str:
    """The full digital context for one question. analysis_type only adds detail (freshness)."""
    signals = calculate_digital_signals(data.summary, period)
    rows = data.summary[data.summary["period"] == period]
    start, end = rows["period_start"].min(), rows["period_end"].max()

    lines = [
        "DIGITAL MARKETING DATA",
        "Business: a fictional B2B software company (lead generation: demo requests). "
        "All figures are synthetic demo data.",
        f"Period: {PERIOD_LABELS.get(period, period)} ({start} to {end})",
        build_freshness_line(data.freshness),
        "",
        "CHANNEL PERFORMANCE (counts summed across campaigns; ratios recomputed from those sums)",
        *_channel_table(signals.channels),
        "",
        "PAID CAMPAIGNS",
        *_campaign_table(signals.campaigns),
        "",
        "EMAIL FUNNEL",
        *_email_funnel(signals.campaigns),
        "",
        format_digital_signals(signals),
        "",
        "DEFINITIONS AND LIMITS",
        "- Pipeline = expected deal value of leads (demo requests), not closed revenue.",
        "- Leads and pipeline are credited to the GA4 session the lead happened in (its traffic source).",
        "- GA4 sessions only include visitors who accepted analytics cookies, so sessions are lower than "
        "platform clicks; leads from consent-denied visitors are not in GA4.",
        "- Platform conversions are what the ad platforms report; they over-claim compared with GA4 leads.",
        "- Channels without spend (organic, direct, referral, email) have no CPC, CPA or pipeline per $1.",
    ]

    if analysis_type == "freshness":
        lines += ["", "DATA FRESHNESS BY SOURCE", *_freshness_detail(data.freshness)]

    return "\n".join(lines)
