"""
Framework-free helpers for the Chainlit app (chainlit_app.py).

Kept separate from Chainlit so they can be unit-tested without its runtime.
The business-mode helpers (labels, examples, freshness line) are shared with
streamlit_app.py so both UIs say the same thing.
"""

from dataclasses import dataclass
from pathlib import Path

import pandas as pd
import sqlglot
from sqlglot.errors import ParseError

from app.config.router import CRM_MODE, DIGITAL_MODE
from app.services.analyst_service import AnalystResult

# CRM-mode examples, shown in the Chainlit welcome and the Streamlit sidebar.
EXAMPLE_QUESTIONS = (
    "Which segment performed best?",
    "Compare to CMP-2026-003",
    "What are the key takeaways?",
    "Chart revenue by segment",
    "Which countries had the most converters?",
    "Define customer segments",
    "Explain lapsed customers",
)

# Digital-mode examples (plan section 5). Attribution and trend questions are answered
# honestly ("not available yet" / "needs more days") until #33 and #36-#38 add that data.
DIGITAL_EXAMPLE_QUESTIONS = (
    "Which channel drove the most pipeline per dollar?",
    "Did email clickers convert on site?",
    "How does LinkedIn look under last-click vs. linear?",
    "What's our CPA trend for paid search over the last 4 weeks?",
    "Which campaign is wasting spend?",
)

# How each business mode is named in both UIs.
MODE_LABELS = {
    CRM_MODE: "CRM campaigns",
    DIGITAL_MODE: "Digital marketing (B2B demo)",
}
DIGITAL_LABEL = MODE_LABELS[DIGITAL_MODE]

# Chat-profile name of the digital client in the Chainlit header menu. Campaign
# profiles are named by campaign ID (CMP-...), so this can never collide.
DIGITAL_PROFILE_NAME = "digital-b2b-demo"
DIGITAL_PROFILE_DESCRIPTION = (
    "B2B lead generation: GA4 website data, paid search, LinkedIn and email. "
    "Synthetic demo data."
)


def examples_for(business_mode: str) -> tuple[str, ...]:
    return DIGITAL_EXAMPLE_QUESTIONS if business_mode == DIGITAL_MODE else EXAMPLE_QUESTIONS


def digital_freshness_line(freshness: pd.DataFrame, data_source: str) -> str:
    """
    "Digital data through 2026-11-24 · refreshed 2026-12-01 18:50 UTC" from digital_data_freshness.

    In CSV mode the data is a static snapshot, so the line says so instead of a refresh time.
    "Through" is the latest day every source (GA4, email, paid) has.
    """
    if freshness is None or freshness.empty:
        return "Digital data freshness unknown"
    through = min(freshness["last_data_date"])
    if data_source == "csv":
        return f"Demo snapshot (static) · digital data through {through}"
    refreshed = max(freshness["marts_built_at"])
    return f"Digital data through {through} · refreshed {refreshed:%Y-%m-%d %H:%M} UTC"

# Name of the side panel holding the SQL; Chainlit links to a side element
# when its name appears in the message text.
SQL_ELEMENT_NAME = "SQL used"

# Button kept in the message box (a Chainlit "command"); runs the same path as
# typing "Generate executive summary".
SUMMARY_COMMAND = "Generate Executive Summary"
SUMMARY_QUESTION = "Generate executive summary"


@dataclass(frozen=True)
class ReplyParts:
    content: str
    chart_path: str | None = None
    sql: str | None = None


def campaign_options(unique_campaigns: pd.DataFrame) -> list[tuple[str, str]]:
    """Return (campaign_id, "ID — name") pairs in the data's order, without duplicates."""
    options: list[tuple[str, str]] = []
    seen: set[str] = set()

    for row in unique_campaigns.itertuples(index=False):
        campaign_id = str(row.campaign_id).strip()
        if not campaign_id or campaign_id in seen:
            continue
        seen.add(campaign_id)
        options.append((campaign_id, f"{campaign_id} — {row.campaign_name}"))

    return options


@dataclass(frozen=True)
class CampaignProfile:
    """One entry of the campaign menu in the Chainlit header."""

    campaign_id: str
    label: str
    description: str
    default: bool = False


def campaign_profiles(unique_campaigns: pd.DataFrame) -> list[CampaignProfile]:
    """Campaign menu entries (same order and labels as campaign_options); the first is the default."""
    details = {}
    for row in unique_campaigns.to_dict("records"):
        campaign_id = str(row.get("campaign_id", "")).strip()
        parts = []
        if row.get("channel"):
            parts.append(f"Channel: {row['channel']}")
        if row.get("campaign_start_date"):
            parts.append(f"Starts: {row['campaign_start_date']}")
        details.setdefault(campaign_id, " · ".join(parts))

    return [
        CampaignProfile(
            campaign_id=campaign_id,
            label=label,
            description=details.get(campaign_id) or label,
            default=index == 0,
        )
        for index, (campaign_id, label) in enumerate(campaign_options(unique_campaigns))
    ]


def campaign_label(options: list[tuple[str, str]], campaign_id: str) -> str:
    """Display label for a campaign id (the id itself if it isn't listed)."""
    return dict(options).get(campaign_id, campaign_id)


# Matches [UI].name in .chainlit/config.toml (Chainlit only shows that in the tab title).
ASSISTANT_NAME = "AI Marketing Analytics Assistant"


def welcome_text(label: str) -> str:
    return (
        f"## {ASSISTANT_NAME}\n\n"
        f"**Active campaign:** {label}\n\n"
        "Ask a question about campaign performance, segments, customers, "
        "comparisons or definitions, or pick one of the examples below. "
        "Change the campaign with the campaign menu at the top left. "
        "The Generate Executive Summary button is in the message box."
    )


def digital_profile() -> CampaignProfile:
    """The digital client's entry in the header menu (listed first, not the default)."""
    return CampaignProfile(
        campaign_id=DIGITAL_PROFILE_NAME,
        label=DIGITAL_LABEL,
        description=DIGITAL_PROFILE_DESCRIPTION,
    )


def menu_profiles(unique_campaigns: pd.DataFrame) -> list[CampaignProfile]:
    """Header menu: the digital client first, then one entry per CRM campaign (the first is the default)."""
    return [digital_profile(), *campaign_profiles(unique_campaigns)]


def mode_for_profile(profile_name: str | None) -> str:
    return DIGITAL_MODE if profile_name == DIGITAL_PROFILE_NAME else CRM_MODE


def digital_welcome_text(freshness_line: str) -> str:
    return (
        f"## {ASSISTANT_NAME}\n\n"
        f"**Business:** {DIGITAL_LABEL}\n\n"
        f"_{freshness_line}_\n\n"
        "Ask about channels, paid campaigns, email engagement, leads and pipeline, "
        "or pick one of the examples below. All figures are synthetic demo data. "
        "Switch back to a CRM campaign with the menu at the top left. "
        "The Generate Executive Summary button is in the message box."
    )


def digital_answer_label(freshness_line: str) -> str:
    """Small line at the top of each digital answer: the business and how fresh the data is."""
    return f"_{DIGITAL_LABEL} · {freshness_line}_"


def answer_label(labels: list[str], all_campaigns: bool = False) -> str:
    """Small line at the top of each answer naming the campaign(s) it is about."""
    if all_campaigns:
        return "_Campaigns: all_"
    if len(labels) > 1:
        return f"_Campaigns: {' vs '.join(labels)}_"
    return f"_Campaign: {labels[0]}_"


def campaign_switch_note(options: list[tuple[str, str]], before: str | None, after: str | None) -> str | None:
    """Highlighted line shown once when the active campaign changes (e.g. after a comparison)."""
    if not after or after == before:
        return None
    return f"**Active campaign is now {campaign_label(options, after)}.**"


def added_campaigns(
    old_options: list[tuple[str, str]], new_options: list[tuple[str, str]]
) -> list[tuple[str, str]]:
    """Campaigns in the new list that the chat didn't know about (removed ones are ignored)."""
    known = {campaign_id for campaign_id, _ in old_options or []}
    return [(campaign_id, label) for campaign_id, label in new_options if campaign_id not in known]


def new_campaigns_note(added: list[tuple[str, str]]) -> str | None:
    if not added:
        return None
    labels = ", ".join(label for _, label in added)
    noun = "New campaign" if len(added) == 1 else "New campaigns"
    return (
        f"{noun} available: {labels}. Choose it in the campaign menu at the top left "
        "(this starts a new chat)."
    )


def format_sql_for_display(sql: str) -> str:
    """Pretty-print SQL over several lines (whitespace only; the query is unchanged)."""
    try:
        return sqlglot.parse_one(sql, read="postgres").sql(dialect="postgres", pretty=True)
    except (ParseError, ValueError):
        return sql


def reply_parts(result: AnalystResult) -> ReplyParts:
    """What to show for one answer: text, an optional chart and optional SQL."""
    chart_path = None
    if result.chart_path and Path(result.chart_path).exists():
        chart_path = str(result.chart_path)

    content = result.answer
    if result.sql:
        content = f"{content}\n\nQuery: {SQL_ELEMENT_NAME}"

    sql = format_sql_for_display(result.sql) if result.sql else None

    return ReplyParts(content=content, chart_path=chart_path, sql=sql)
