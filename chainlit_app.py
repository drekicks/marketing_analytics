"""
Chainlit chat UI for the AI Marketing Analytics Assistant.

Run:  chainlit run chainlit_app.py
A thin UI over the same back end as streamlit_app.py and the CLI:
process_analyst_question() answers questions, get_campaign_data() and
get_digital_data() supply the data, and user_message() turns errors into
readable text.

The header menu (Chainlit's chat profiles) picks what a chat is about: the
"Digital marketing (B2B demo)" client, listed first, or one CRM campaign.
Each choice starts a new chat in that business mode.
"""

import logging
import sys
from datetime import datetime

import chainlit as cl

from app.ui.errors import user_message

logger = logging.getLogger(__name__)

# Chainlit's CLI applies nest_asyncio, which breaks asyncio task detection on Python 3.14:
# static files (favicon, logo) then fail with anyio.NoEventLoopError. Render uses 3.12.
if sys.version_info >= (3, 14):
    logger.warning(
        "Chainlit doesn't run correctly on Python %d.%d (nest_asyncio). "
        "Use a Python 3.12 or 3.13 environment for the Chainlit app.",
        *sys.version_info[:2],
    )

# Importing the app validates settings (OpenAI key and model). Keep the
# error so every chat can show it instead of crashing the server.
startup_error: Exception | None = None

try:
    from app.config.router import (
        CRM_MODE,
        DIGITAL_MODE,
        is_executive_summary_request,
        is_scope_request,
    )
    from app.config.settings import SessionState
    from app.services.analyst_service import process_analyst_question
    from app.ui.chainlit_support import (
        DIGITAL_LABEL,
        SQL_ELEMENT_NAME,
        SUMMARY_COMMAND,
        SUMMARY_QUESTION,
        added_campaigns,
        answer_label,
        campaign_label,
        campaign_options,
        campaign_switch_note,
        digital_answer_label,
        digital_freshness_line,
        digital_welcome_text,
        examples_for,
        menu_profiles,
        mode_for_profile,
        new_campaigns_note,
        reply_parts,
        welcome_text,
    )
    from app.utils.data_loader import (
        DATA_SOURCE,
        clear_campaign_data_cache,
        get_campaign_data,
        get_digital_data,
    )
except Exception as error:  # noqa: BLE001 - shown to the user in the chat
    startup_error = error
    logger.exception("Start-up failed")
else:
    # Warm up at process start so the first visitor doesn't wait for the
    # database to wake and the data to load.
    for loader in (get_campaign_data, get_digital_data):
        try:
            loader()
        except Exception:  # noqa: BLE001 - retried on the first chat
            logger.exception("Initial %s failed; will retry per chat", loader.__name__)


# -------------------------------------------------------------------
# Helpers
# -------------------------------------------------------------------

async def _send_error(prefix: str, error: Exception) -> None:
    await cl.Message(content=f"{prefix}{user_message(error)}").send()


def _business_mode() -> str:
    return cl.user_session.get("business_mode") or CRM_MODE


def _freshness_line() -> str:
    """The digital "data through" line, read from the (cached) freshness mart."""
    return digital_freshness_line(get_digital_data().freshness, DATA_SOURCE)


def _welcome_actions(business_mode: str) -> list[cl.Action]:
    # The executive summary is a button in the message box (see _show_summary_button).
    actions = [
        cl.Action(name="refresh_data", payload={}, label="Refresh data", icon="refresh-cw"),
    ]
    actions += [
        cl.Action(name="example_question", payload={"question": question}, label=question)
        for question in examples_for(business_mode)
    ]
    return actions


async def _show_summary_button(business_mode: str) -> None:
    """Generate Executive Summary as a button that stays in the message box."""
    about = "the digital marketing client" if business_mode == DIGITAL_MODE else "the active campaign"
    await cl.context.emitter.set_commands(
        [
            {"id": SUMMARY_COMMAND, "description": f"Write the executive summary for {about}",
             "icon": "file-text", "button": True, "persistent": False},
        ]
    )


async def _send_welcome() -> None:
    business_mode = _business_mode()
    if business_mode == DIGITAL_MODE:
        content = digital_welcome_text(await cl.make_async(_freshness_line)())
    else:
        options = cl.user_session.get("campaign_options")
        session = cl.user_session.get("analytics_session")
        content = welcome_text(campaign_label(options, session.active_campaign_id))
    await cl.Message(content=content, actions=_welcome_actions(business_mode)).send()


def _answer_question(question: str):
    """Run one question through the shared back end (blocking; called off the event loop)."""
    session = cl.user_session.get("analytics_session")
    history = cl.user_session.get("analyst_history")
    business_mode = _business_mode()

    if business_mode == DIGITAL_MODE:
        valid_ids: set[str] = set()
    else:
        data = get_campaign_data()
        valid_ids = {
            str(campaign_id).strip()
            for campaign_id in data.unique_campaigns["campaign_id"].dropna()
        }

    return process_analyst_question(
        question=question,
        session_state=session,
        default_campaign_id=session.active_campaign_id,
        valid_campaign_ids=valid_ids,
        conversation_history=history,
        business_mode=business_mode,
    )


async def _sync_campaign_list() -> None:
    """Tell an open chat about campaigns added since it started (e.g. by the weekly job)."""
    try:
        data = await cl.make_async(get_campaign_data)()
    except Exception:  # noqa: BLE001 - the answer itself reports database problems
        return
    current = cl.user_session.get("campaign_options") or []
    latest = campaign_options(data.unique_campaigns)
    note = new_campaigns_note(added_campaigns(current, latest))
    cl.user_session.set("campaign_options", latest)
    if note:
        await cl.Message(content=note).send()


def _crm_answer_content(question: str, result, campaign_before: str | None, is_summary: bool, content: str) -> str:
    session = cl.user_session.get("analytics_session")
    options = cl.user_session.get("campaign_options")

    if is_summary:
        return f"## Executive summary: {campaign_label(options, result.campaign_id)}\n\n{content}"

    # Which campaign the answer is about, then (only when it changed, e.g. after a
    # comparison) a highlighted note: the header menu keeps the chat's starting campaign.
    route = session.last_route
    if route is not None and route.analysis_type == "comparison":
        # "Compare CMP-A vs CMP-B" names both; "Compare to CMP-B" is relative to the active one.
        about = list(dict.fromkeys(route.campaign_ids if len(route.campaign_ids) > 1
                                   else [campaign_before, result.campaign_id]))
    else:
        about = [result.campaign_id]
    label = answer_label(
        [campaign_label(options, campaign_id) for campaign_id in about],
        all_campaigns=is_scope_request(question) and route is not None
        and route.context_type in ("insight", "customer_campaign"),
    )
    content = f"{label}\n\n{content}"
    note = campaign_switch_note(options, campaign_before, session.active_campaign_id)
    return f"{content}\n\n{note}" if note else content


async def _answer(question: str) -> None:
    if cl.user_session.get("analytics_session") is None:
        await cl.Message(content="The app couldn't start. Please reload the page.").send()
        return

    business_mode = _business_mode()
    if business_mode == CRM_MODE:
        await _sync_campaign_list()

    session = cl.user_session.get("analytics_session")
    campaign_before = session.active_campaign_id
    is_summary = is_executive_summary_request(question)

    async with cl.Step(name="Writing executive summary" if is_summary else "Analysing", type="run") as step:
        step.input = question
        try:
            result = await cl.make_async(_answer_question)(question)
        except Exception as error:  # noqa: BLE001 - shown to the user
            step.output = "Failed"
            await _send_error("Analyst: ", error)
            return
        step.output = "Done"

    cl.user_session.get("analyst_history").append(
        {
            "question": question,
            "answer": result.answer,
            "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
    )

    parts = reply_parts(result)
    elements = []
    if parts.chart_path:
        elements.append(cl.Image(name="chart", path=parts.chart_path, display="inline", size="large"))
    if parts.sql:
        elements.append(
            cl.Text(name=SQL_ELEMENT_NAME, content=parts.sql, language="sql", display="side")
        )

    if business_mode == DIGITAL_MODE:
        # Digital answers are about the whole client, never one CRM campaign.
        try:
            label = digital_answer_label(await cl.make_async(_freshness_line)())
        except Exception:  # noqa: BLE001 - the answer is still worth showing
            label = f"_{DIGITAL_LABEL}_"
        content = f"## Executive summary: {DIGITAL_LABEL}\n\n{parts.content}" if is_summary \
            else f"{label}\n\n{parts.content}"
    else:
        content = _crm_answer_content(question, result, campaign_before, is_summary, parts.content)

    await cl.Message(content=content, elements=elements).send()


# -------------------------------------------------------------------
# Chat lifecycle
# -------------------------------------------------------------------

@cl.on_chat_start
async def on_chat_start() -> None:
    if startup_error is not None:
        await _send_error("The app couldn't start. ", startup_error)
        return

    # The header menu is Chainlit's chat profile selector; picking an entry starts
    # a new chat about the digital client or about one CRM campaign.
    chosen = cl.user_session.get("chat_profile")
    business_mode = mode_for_profile(chosen)
    cl.user_session.set("business_mode", business_mode)
    cl.user_session.set("analyst_history", [])

    if business_mode == DIGITAL_MODE:
        try:
            await cl.make_async(get_digital_data)()
        except Exception as error:  # noqa: BLE001 - shown to the user
            await _send_error("The app couldn't start. ", error)
            return
        cl.user_session.set("campaign_options", [])
        cl.user_session.set("analytics_session", SessionState())
    else:
        try:
            data = get_campaign_data()
        except Exception as error:  # noqa: BLE001 - shown to the user
            await _send_error("The app couldn't start. ", error)
            return

        options = campaign_options(data.unique_campaigns)
        if not options:
            await cl.Message(content="No campaigns were found in the data.").send()
            return

        valid_ids = {campaign_id for campaign_id, _ in options}
        active = chosen if chosen in valid_ids else options[0][0]
        cl.user_session.set("campaign_options", options)
        cl.user_session.set("analytics_session", SessionState(active_campaign_id=active))

    await _show_summary_button(business_mode)
    await _send_welcome()


@cl.set_chat_profiles
async def chat_profiles(current_user=None, language=None) -> list[cl.ChatProfile]:
    """The digital client first, then one entry per campaign; read on each page load so new campaigns appear."""
    if startup_error is not None:
        return []
    try:
        data = await cl.make_async(get_campaign_data)()
    except Exception:  # noqa: BLE001 - on_chat_start shows the error
        logger.exception("Couldn't load campaigns for the campaign menu")
        return []

    return [
        cl.ChatProfile(
            name=profile.campaign_id,
            display_name=profile.label,
            markdown_description=profile.description,
            default=profile.default,
        )
        for profile in menu_profiles(data.unique_campaigns)
    ]


@cl.on_message
async def on_message(message: cl.Message) -> None:
    if message.command == SUMMARY_COMMAND:
        # Same path as typing "Generate executive summary".
        await _answer(SUMMARY_QUESTION)
    if message.content.strip():
        await _answer(message.content)


# -------------------------------------------------------------------
# Buttons
# -------------------------------------------------------------------

@cl.action_callback("example_question")
async def on_example_question(action: cl.Action) -> None:
    question = action.payload.get("question", "")
    await cl.Message(content=question, type="user_message").send()
    await _answer(question)


@cl.action_callback("refresh_data")
async def on_refresh_data(action: cl.Action) -> None:
    session = cl.user_session.get("analytics_session")
    if session is None:
        await cl.Message(content="The app couldn't start. Please reload the page.").send()
        return

    # Clears both the CRM and the digital cache.
    clear_campaign_data_cache()

    if _business_mode() == DIGITAL_MODE:
        try:
            line = await cl.make_async(_freshness_line)()
        except Exception as error:  # noqa: BLE001 - shown to the user
            await _send_error("Analyst: ", error)
            return
        await cl.Message(content=f"Data refreshed. {line}.").send()
        return

    try:
        data = await cl.make_async(get_campaign_data)()
    except Exception as error:  # noqa: BLE001 - shown to the user
        await _send_error("Analyst: ", error)
        return

    options = campaign_options(data.unique_campaigns)
    cl.user_session.set("campaign_options", options)
    await cl.Message(
        content=(
            f"Data refreshed: {len(options)} campaigns available. "
            "Reload the page to see new campaigns in the campaign menu."
        )
    ).send()
