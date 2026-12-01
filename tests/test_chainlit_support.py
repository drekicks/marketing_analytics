"""Chainlit UI helpers (no Chainlit runtime needed)."""

import pandas as pd

from app.services.analyst_service import AnalystResult
from app.ui.chainlit_support import (
    EXAMPLE_QUESTIONS,
    SQL_ELEMENT_NAME,
    campaign_label,
    campaign_options,
    added_campaigns,
    answer_label,
    campaign_profiles,
    campaign_switch_note,
    new_campaigns_note,
    format_sql_for_display,
    reply_parts,
    welcome_text,
)
from app.utils.data_loader import get_campaign_data


def test_campaign_options_from_demo_data():
    options = campaign_options(get_campaign_data().unique_campaigns)

    assert options, "demo data should list campaigns"
    campaign_id, label = options[0]
    assert campaign_id.startswith("CMP-")
    assert label.startswith(f"{campaign_id} — ")


def test_campaign_options_strip_and_dedupe_keeping_order():
    frame = pd.DataFrame(
        {
            "campaign_id": [" CMP-2026-004 ", "CMP-2025-002", "CMP-2026-004", ""],
            "campaign_name": ["Spring", "Summer", "Spring again", "Blank"],
        }
    )

    assert campaign_options(frame) == [
        ("CMP-2026-004", "CMP-2026-004 — Spring"),
        ("CMP-2025-002", "CMP-2025-002 — Summer"),
    ]


def test_campaign_label_falls_back_to_id():
    options = [("CMP-2026-004", "CMP-2026-004 — Spring")]

    assert campaign_label(options, "CMP-2026-004") == "CMP-2026-004 — Spring"
    assert campaign_label(options, "CMP-2099-001") == "CMP-2099-001"


def test_welcome_text_names_the_campaign():
    assert "CMP-2026-004 — Spring" in welcome_text("CMP-2026-004 — Spring")


def test_reply_parts_plain_answer():
    parts = reply_parts(AnalystResult(answer="Growth led on lift."))

    assert parts.content == "Growth led on lift."
    assert parts.chart_path is None and parts.sql is None


def test_reply_parts_with_chart_and_sql(tmp_path):
    chart = tmp_path / "chart.png"
    chart.write_bytes(b"png")

    parts = reply_parts(
        AnalystResult(answer="India leads.", chart_path=chart, sql="SELECT 1 FROM cal")
    )

    assert parts.chart_path == str(chart)
    assert parts.sql == "SELECT\n  1\nFROM cal"
    # The side panel only links when its name appears in the message text.
    assert SQL_ELEMENT_NAME in parts.content


def test_reply_parts_skips_missing_chart_file(tmp_path):
    parts = reply_parts(AnalystResult(answer="x", chart_path=tmp_path / "gone.png"))

    assert parts.chart_path is None


def test_streamlit_sidebar_uses_the_shared_examples_and_mode_labels():
    """Both UIs list the same examples per mode: Streamlit reads them from chainlit_support."""
    sidebar = open("streamlit_app.py", encoding="utf-8").read()

    assert "examples_for(business_mode)" in sidebar
    assert "MODE_LABELS" in sidebar
    assert "digital_freshness_line(" in sidebar


def test_format_sql_for_display_only_changes_whitespace():
    raw = "SELECT country, COUNT(*) AS n FROM cal GROUP BY 1 ORDER BY 2 DESC LIMIT 3"

    pretty = format_sql_for_display(raw)

    assert "\n" in pretty
    assert pretty.split() == format_sql_for_display(pretty).split()
    assert " ".join(pretty.split()) == raw


def test_format_sql_for_display_returns_unparseable_text_unchanged():
    assert format_sql_for_display("not sql (((") == "not sql ((("


def test_campaign_profiles_from_demo_data():
    data = get_campaign_data()
    profiles = campaign_profiles(data.unique_campaigns)
    options = campaign_options(data.unique_campaigns)

    assert [(p.campaign_id, p.label) for p in profiles] == options
    assert [p.default for p in profiles] == [True] + [False] * (len(profiles) - 1)
    assert all("Channel:" in p.description for p in profiles)


def test_campaign_profiles_dedupe_and_tolerate_missing_details():
    frame = pd.DataFrame(
        {
            "campaign_id": ["CMP-2026-004", "CMP-2026-004", "CMP-2025-002"],
            "campaign_name": ["Spring", "Spring again", "Summer"],
        }
    )

    profiles = campaign_profiles(frame)

    assert [p.campaign_id for p in profiles] == ["CMP-2026-004", "CMP-2025-002"]
    assert profiles[0].description == "CMP-2026-004 — Spring"


def test_welcome_text_points_to_the_campaign_menu():
    assert "campaign menu at the top left" in welcome_text("CMP-2026-004 — Spring")


def test_welcome_text_shows_the_assistant_name():
    assert welcome_text("CMP-2026-004 — Spring").startswith("## AI Marketing Analytics Assistant\n")


def test_answer_label():
    assert answer_label(["CMP-2026-004 — Spring"]) == "_Campaign: CMP-2026-004 — Spring_"
    assert answer_label(["A", "B"]) == "_Campaigns: A vs B_"
    assert answer_label(["A"], all_campaigns=True) == "_Campaigns: all_"


def test_campaign_switch_note_is_highlighted_and_only_on_change():
    options = [("CMP-2025-002", "CMP-2025-002 — Summer"), ("CMP-2026-004", "CMP-2026-004 — Spring")]

    assert campaign_switch_note(options, "CMP-2025-002", "CMP-2026-004") == (
        "**Active campaign is now CMP-2026-004 — Spring.**"
    )
    assert campaign_switch_note(options, "CMP-2026-004", "CMP-2026-004") is None


def test_new_campaigns_since_the_chat_started():
    old = [("CMP-2026-004", "CMP-2026-004 — Spring")]
    new = old + [("CMP-2026-006", "CMP-2026-006 — Winter")]

    assert added_campaigns(old, new) == [("CMP-2026-006", "CMP-2026-006 — Winter")]
    assert added_campaigns(new, old) == []
    assert new_campaigns_note([]) is None
    assert new_campaigns_note(added_campaigns(old, new)).startswith(
        "New campaign available: CMP-2026-006 — Winter. Choose it in the campaign menu at the top left"
    )


def test_welcome_text_mentions_the_summary_button():
    assert "Generate Executive Summary button is in the message box" in welcome_text("CMP-2026-004 — Spring")


# --- business modes (CRM campaigns / Digital marketing) ----------------------------------

from datetime import date, datetime, timezone  # noqa: E402

from app.config.router import CRM_MODE, DIGITAL_MODE  # noqa: E402
from app.ui.chainlit_support import (  # noqa: E402
    DIGITAL_EXAMPLE_QUESTIONS,
    DIGITAL_LABEL,
    DIGITAL_PROFILE_NAME,
    MODE_LABELS,
    digital_answer_label,
    digital_freshness_line,
    digital_welcome_text,
    examples_for,
    menu_profiles,
    mode_for_profile,
)
from app.utils.data_loader import get_digital_data  # noqa: E402


def _freshness(last_days, built="2026-12-01 18:50"):
    return pd.DataFrame({
        "source": ["email", "ga4", "paid"][: len(last_days)],
        "last_data_date": last_days,
        "marts_built_at": [pd.Timestamp(built, tz="UTC")] * len(last_days),
    })


def test_digital_profile_is_first_in_the_menu_but_not_the_default():
    profiles = menu_profiles(get_campaign_data().unique_campaigns)

    assert profiles[0].campaign_id == DIGITAL_PROFILE_NAME
    assert profiles[0].label == "Digital marketing (B2B demo)" == DIGITAL_LABEL
    assert profiles[0].default is False
    assert [p.default for p in profiles].count(True) == 1 and profiles[1].default is True


def test_profile_picks_the_business_mode():
    assert mode_for_profile(DIGITAL_PROFILE_NAME) == DIGITAL_MODE
    assert mode_for_profile("CMP-2026-004") == CRM_MODE
    assert mode_for_profile(None) == CRM_MODE


def test_each_mode_has_its_own_examples():
    assert examples_for(CRM_MODE) == EXAMPLE_QUESTIONS
    assert examples_for(DIGITAL_MODE) == DIGITAL_EXAMPLE_QUESTIONS
    assert len(DIGITAL_EXAMPLE_QUESTIONS) == 5
    assert "Which channel drove the most pipeline per dollar?" in DIGITAL_EXAMPLE_QUESTIONS
    assert set(MODE_LABELS) == {CRM_MODE, DIGITAL_MODE}


def test_freshness_line_in_postgres_mode():
    line = digital_freshness_line(_freshness([date(2026, 11, 24), date(2026, 11, 23)]), "postgres")

    # "Through" is the last day every source has.
    assert line == "Digital data through 2026-11-23 · refreshed 2026-12-01 18:50 UTC"


def test_freshness_line_in_csv_mode_says_static_snapshot():
    line = digital_freshness_line(_freshness([date(2026, 11, 24)]), "csv")

    assert line == "Demo snapshot (static) · digital data through 2026-11-24"


def test_freshness_line_from_the_demo_snapshot():
    line = digital_freshness_line(get_digital_data().freshness, "csv")

    assert line.startswith("Demo snapshot (static) · digital data through 20")


def test_freshness_line_tolerates_missing_data():
    assert digital_freshness_line(pd.DataFrame(), "postgres") == "Digital data freshness unknown"


def test_digital_welcome_and_answer_label_show_business_and_freshness():
    line = "Digital data through 2026-11-24 · refreshed 2026-12-01 18:50 UTC"
    welcome = digital_welcome_text(line)

    assert welcome.startswith("## AI Marketing Analytics Assistant\n")
    assert f"**Business:** {DIGITAL_LABEL}" in welcome
    assert line in welcome and "synthetic demo data" in welcome
    assert "Generate Executive Summary button is in the message box" in welcome
    assert digital_answer_label(line) == f"_{DIGITAL_LABEL} · {line}_"


def test_streamlit_escapes_dollar_signs_in_model_text(monkeypatch):
    """Streamlit renders text between two "$" as LaTeX, which drops dollar amounts ("$1.38 ... $1")."""
    sidebar = open("streamlit_app.py", encoding="utf-8").read()

    assert r'st.markdown(text.replace("$", r"\$"))' in sidebar
    for rendered in ('show_markdown(st.session_state.executive_summary)',
                     'show_markdown(message["content"])',
                     'show_markdown(assistant_message["content"])'):
        assert rendered in sidebar
