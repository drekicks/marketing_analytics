from datetime import datetime
from pathlib import Path

import streamlit as st

from app.ui.errors import user_message

st.set_page_config(page_title="AI Marketing Analytics Assistant",
                   page_icon="📊",
                   layout="wide")

# -------------------------------------------------------------------
# START-UP
#
# Importing the app validates settings; campaign data (from Neon in postgres
# mode) is loaded on every rerun through a short-lived cache, so new weekly
# campaigns appear without restarting the app. Show a readable message
# instead of a traceback if either fails; reloading the page retries,
# because failed loads aren't cached.
# -------------------------------------------------------------------

try:
    from app.config.router import CRM_MODE, DIGITAL_MODE
    from app.utils.data_loader import (
        DATA_SOURCE,
        clear_campaign_data_cache,
        get_campaign_data,
        get_digital_data,
    )
    from app.services.summary_service import (
        generate_digital_executive_summary,
        generate_executive_summary,
    )
    from app.config.settings import SessionState
    from app.services.analyst_service import process_analyst_question
    from app.ui.chainlit_support import MODE_LABELS, digital_freshness_line, examples_for

    campaign_data = get_campaign_data()
except Exception as startup_error:
    st.title("AI Marketing Analytics Assistant")
    st.error(f"The app couldn't start. {user_message(startup_error)}")
    st.stop()

summary_df = campaign_data.summary
campaign_goals_df = campaign_data.goals
unique_campaigns_df = campaign_data.unique_campaigns

# -------------------------------------------------------------------
# SESSION-STATE INITIALIZATION
#
# Streamlit reruns this entire file whenever a user interacts with
# the page. Session state preserves values between those reruns.
# -------------------------------------------------------------------

if "analytics_session" not in st.session_state:
    # Reuse the application's existing session-state model so the
    # Streamlit interface follows the same campaign-context rules
    # as the CLI application.
    st.session_state.analytics_session = SessionState()

if "business_mode" not in st.session_state:
    # Which business the questions are about: the CRM campaigns or the
    # digital lead-gen client. Set by the radio at the top of the sidebar.
    st.session_state.business_mode = CRM_MODE

if "executive_summary" not in st.session_state:
    # None means no summary has been generated for the active campaign.
    st.session_state.executive_summary = None

if "messages" not in st.session_state:
    # Stores the visible Ask Analyst conversation.
    st.session_state.messages = []

if "analyst_history" not in st.session_state:
    # Ask Analyst format: completed question/answer exchanges.
    st.session_state.analyst_history = []


analytics_session = st.session_state.analytics_session
business_mode = st.session_state.business_mode
is_digital = business_mode == DIGITAL_MODE


def show_markdown(text: str) -> None:
    """Render model text literally: Streamlit reads text between two "$" as LaTeX, which drops dollar amounts."""
    st.markdown(text.replace("$", r"\$"))


def clear_outputs() -> None:
    """Drop the summary and conversation: they belong to the previous campaign or mode."""
    st.session_state.executive_summary = None
    st.session_state.messages = []
    st.session_state.analyst_history = []


def handle_mode_change() -> None:
    """Switching between the CRM campaigns and the digital client starts a new analysis."""
    clear_outputs()
    st.session_state.analytics_session.last_route = None


def handle_campaign_change() -> None:
    """
    Update the active analytics campaign only when the user manually
    changes the Streamlit campaign selector.

    Manual campaign changes start a new analysis session, so outputs
    associated with the previous campaign are cleared.
    """

    selected_display = st.session_state.campaign_selector

    selected_row = campaign_options.loc[
        campaign_options["display_name"] == selected_display
    ].iloc[0]

    new_campaign_id = str(
        selected_row["campaign_id"]
    ).strip()

    # Synchronize the application's reusable session object with
    # the campaign manually selected in the UI.
    st.session_state.analytics_session.active_campaign_id = (
        new_campaign_id
    )

    # Clear content created for the previously selected campaign.
    clear_outputs()


# -------------------------------------------------------------------
# DIGITAL FRESHNESS
#
# "Digital data through <date> · refreshed <time> UTC" (CSV mode: the static
# demo snapshot). Only loaded in digital mode, so a digital data problem
# never stops the CRM view.
# -------------------------------------------------------------------

freshness_line = None
if is_digital:
    try:
        freshness_line = digital_freshness_line(get_digital_data().freshness, DATA_SOURCE)
    except Exception as error:
        st.title("AI Marketing Analytics Assistant")
        st.error(f"The digital data couldn't load. {user_message(error)}")
        st.stop()

# -------------------------------------------------------------------
# PAGE HEADER
# -------------------------------------------------------------------

st.title("AI Marketing Analytics Assistant")

if is_digital:
    st.write(
        "Explore a B2B company's digital marketing: paid search, LinkedIn, "
        "email and website behavior, leads and pipeline."
    )
    st.caption(f":material/schedule: {freshness_line}")
else:
    st.write(
        "Explore campaign performance, compare audiences, "
        "and generate AI-assisted insights."
    )

# -------------------------------------------------------------------
# CAMPAIGN OPTIONS
#
# Create a user-friendly label that combines the campaign ID and name.
# This DataFrame is used by both the selector and its change callback.
# -------------------------------------------------------------------

campaign_options = unique_campaigns_df[["campaign_id", "campaign_name"]].copy()

campaign_options['display_name'] = (
        campaign_options['campaign_id'].astype(str)
        + ' - '
        + campaign_options['campaign_name'].astype(str)
)

# Tell the user when campaigns were added since their last interaction
# (the data loader checks Neon for new campaigns about once a minute).
current_campaign_ids = campaign_options["campaign_id"].astype(str).tolist()
known_campaign_ids = st.session_state.get("known_campaign_ids")
if known_campaign_ids is not None and not is_digital:
    for row in campaign_options.itertuples(index=False):
        if str(row.campaign_id) not in known_campaign_ids:
            st.toast(f"New campaign available: {row.display_name}")
st.session_state.known_campaign_ids = set(current_campaign_ids)

# -------------------------------------------------------------------
# ACTIVE CAMPAIGN INITIALIZATION
#
# Set the first available campaign as the default only when the
# analytics session does not already have an active campaign.
# -------------------------------------------------------------------

if analytics_session.active_campaign_id is None:
    first_campaign_id = str(
        campaign_options.iloc[0]["campaign_id"]
    ).strip()

    analytics_session.active_campaign_id = first_campaign_id


# -------------------------------------------------------------------
# SELECTOR INITIALIZATION
#
# Streamlit uses the value stored under "campaign_selector" to decide
# which option appears in the dropdown when the page reruns.
# -------------------------------------------------------------------

if "campaign_selector" not in st.session_state:
    active_campaign_row = campaign_options.loc[
        campaign_options["campaign_id"]
        .astype(str)
        .str.strip()
        == str(analytics_session.active_campaign_id).strip()
    ]

    if active_campaign_row.empty:
        st.session_state.campaign_selector = (
            campaign_options.iloc[0]["display_name"]
        )
    else:
        st.session_state.campaign_selector = (
            active_campaign_row.iloc[0]["display_name"]
        )

selected_campaign_id = analytics_session.active_campaign_id
# -------------------------------------------------------------------
# SIDEBAR — BUSINESS MODE AND CAMPAIGN CONTROLS
# -------------------------------------------------------------------

with st.sidebar:
    st.radio(
        "Business",
        options=[CRM_MODE, DIGITAL_MODE],
        format_func=MODE_LABELS.get,
        key="business_mode",
        on_change=handle_mode_change,
        help="CRM campaigns: offer tests with test and control groups. "
             "Digital marketing: GA4, paid media and email for a B2B demo client.",
    )

    if is_digital:
        st.header("Digital marketing")
        st.success("Digital marketing (B2B demo)")
        st.caption(freshness_line)
    else:
        st.header("Campaign")

        st.selectbox(
            "Select a campaign",
            options=campaign_options["display_name"].to_list(),
            key="campaign_selector",
            on_change=handle_campaign_change,
        )

        st.caption("Active campaign")

        active_row = campaign_options.loc[
            campaign_options["campaign_id"]
            .astype(str)
            .str.strip()
            == str(analytics_session.active_campaign_id).strip()
            ].iloc[0]

        st.success(
            f"{active_row['campaign_id']} — "
            f"{active_row['campaign_name']}"
        )

    st.divider()

    if st.button(
            "Clear conversation",
            width="stretch",
    ):
        st.session_state.messages = []
        st.session_state.analyst_history = []
        st.rerun()

    if st.button(
            "Refresh data",
            width="stretch",
            help="Reload campaigns and digital data from the database "
                 "(e.g. after the weekly campaign run or the daily digital refresh).",
    ):
        # Clears both the CRM and the digital cache.
        clear_campaign_data_cache()
        st.rerun()

    st.divider()

    st.subheader("Example questions")

    st.markdown("\n".join(f"- {question}" for question in examples_for(business_mode)))

    st.divider()

    st.caption(
        "Portfolio demonstration using synthetic digital marketing data"
        if is_digital
        else "Portfolio demonstration using synthetic campaign data"
    )

# -------------------------------------------------------------------
# EXECUTIVE SUMMARY
# -------------------------------------------------------------------

if st.button("Generate executive summary"):
    with st.spinner("Generating executive summary..."):
        try:
            # Same summary as typing "Generate executive summary" in the chat.
            analysis = (
                generate_digital_executive_summary()
                if is_digital
                else generate_executive_summary(selected_campaign_id)
            )

            # Save the result so it remains visible after Streamlit reruns.
            st.session_state.executive_summary = analysis

        except Exception as error:
            # Business/data errors show their own message; AI, database and
            # unexpected errors get a friendly message (details are logged).
            st.error(f"Analyst: {user_message(error)}")

st.header("Executive summary")

# Display the saved summary, or instructions when no summary exists.
if st.session_state.executive_summary:
    show_markdown(st.session_state.executive_summary)

# -------------------------------------------------------------------
# ASK ANALYST
# -------------------------------------------------------------------

st.divider()
st.header("Ask analyst")

st.write(
    "Ask about channels, paid campaigns, email engagement, leads, pipeline, "
    "or metric definitions."
    if is_digital
    else "Ask about campaign performance, segments, comparisons, "
         "portfolio insights, or visualizations."
)

# Rebuild the visible conversation from saved session-state messages.
for message in st.session_state.messages:
    with st.chat_message(message["role"]):
        show_markdown(message["content"])

        # Re-display charts from earlier answers; otherwise they disappear
        # on every rerun. User messages have no chart_path key.
        chart_path = message.get("chart_path")

        if chart_path and Path(chart_path).exists():
            st.image(chart_path)

        # Customer-level answers come from model-written SQL; show it.
        if message.get("sql"):
            with st.expander("SQL used"):
                st.code(message["sql"], language="sql")

question = st.chat_input(
    "Ask a business question about digital marketing..."
    if is_digital
    else "Ask a business question about campaign performance..."
)

if question:
    # Save and immediately display the user's submitted question.
    user_chat_message = {
        "role": "user",
        "content": question,
    }

    st.session_state.messages.append(user_chat_message)

    with st.chat_message("user"):
        show_markdown(question)

    valid_campaign_ids = {
        str(campaign).strip()
        for campaign in unique_campaigns_df["campaign_id"].dropna().tolist()
    }

    try:
        with st.spinner("Analysing..."):
            result = process_analyst_question(
                question=question,
                session_state=analytics_session,
                default_campaign_id=selected_campaign_id,
                valid_campaign_ids=valid_campaign_ids,
                conversation_history=st.session_state.analyst_history,
                business_mode=business_mode,
            )

        # Save the completed exchange in the format expected by ask_analyst().
        st.session_state.analyst_history.append(
            {
                "question": question,
                "answer": result.answer,
                "timestamp": datetime.now().strftime(
                    "%Y-%m-%d %H:%M:%S"
                ),
            }
        )

        assistant_message = {
            "role": "assistant",
            "content": result.answer,
            "chart_path": (
                str(result.chart_path)
                if result.chart_path else None
            ),
            "sql": result.sql,
        }

    except Exception as error:
        assistant_message = {
            "role": "assistant",
            "content": f"Analyst: {user_message(error)}",
            "chart_path": None,
            "sql": None,
        }

    st.session_state.messages.append(assistant_message)

    with st.chat_message("assistant"):
        show_markdown(assistant_message["content"])

        if assistant_message["chart_path"]:
            st.image(assistant_message["chart_path"])

        if assistant_message["sql"]:
            with st.expander("SQL used"):
                st.code(assistant_message["sql"], language="sql")
