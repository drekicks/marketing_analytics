"""Digital mode in the AI layer: signals, context, prompts and the service flow (no LLM, no network)."""

import pandas as pd
import pytest

import app.services.analyst_service as analyst_service
from app.ai.analyst_chat import DIGITAL_RESPONSE_FORMAT, _get_response_format_instructions
from app.ai.digital_context_builder import build_digital_context, build_freshness_line
from app.ai.digital_signals import calculate_digital_signals, channel_totals
from app.ai.prompt_builder import build_prompt
from app.ai.prompt_loader import load_prompt
from app.config.paths import DEMO_DATA_DIR
from app.config.router import CRM_MODE, DIGITAL_MODE, DIGITAL_MODE_HINT
from app.config.settings import SessionState
from app.utils.data_loader import get_digital_data

PAID = ["Paid Search", "Paid Social"]


@pytest.fixture(scope="module")
def data():
    return get_digital_data()


@pytest.fixture(scope="module")
def hand_calculated():
    """Pipeline per dollar by paid channel, worked out straight from the demo CSV."""
    csv = pd.read_csv(DEMO_DATA_DIR / "digital_campaign_summary.csv")
    rows = csv[(csv["period"] == "last_28_days") & csv["channel_group"].isin(PAID)]
    totals = rows.groupby("channel_group")[["pipeline_value", "spend"]].sum()
    return (totals["pipeline_value"] / totals["spend"]).to_dict()


# --- signals -----------------------------------------------------------------------------


def test_pipeline_per_dollar_matches_a_hand_calculation(data, hand_calculated):
    signals = calculate_digital_signals(data.summary)
    best, worst = signals.best_pipeline_per_dollar_channel, signals.worst_pipeline_per_dollar_channel

    expected_best = max(hand_calculated, key=hand_calculated.get)
    assert best.name == expected_best
    assert best.value == pytest.approx(hand_calculated[expected_best])
    assert worst.value == pytest.approx(min(hand_calculated.values()))


def test_channel_ratios_are_recomputed_from_summed_counts(data):
    channels = channel_totals(data.summary).set_index("channel_group")
    paid_search = data.summary[(data.summary["period"] == "last_28_days")
                               & (data.summary["channel_group"] == "Paid Search")]

    assert channels.loc["Paid Search", "spend"] == pytest.approx(paid_search["spend"].sum())
    assert channels.loc["Paid Search", "cpa"] == pytest.approx(
        paid_search["spend"].sum() / paid_search["leads"].sum())
    # Channels without spend have no cost ratios, not a cost of zero.
    assert pd.isna(channels.loc["Organic Search", "cpa"])
    assert pd.isna(channels.loc["Organic Search", "pipeline_roas"])


def test_signals_flag_spend_without_leads_and_rank_cpa(data):
    signals = calculate_digital_signals(data.summary)
    campaigns = signals.campaigns
    paid = campaigns[(campaigns["spend"] > 0)]

    assert {item.name for item in signals.spend_without_leads} == set(paid.loc[paid["leads"] == 0, "campaign_key"])
    with_leads = paid[paid["leads"] > 0]
    assert signals.lowest_cpa_campaign.value == pytest.approx(with_leads["cpa"].min())
    assert signals.total_spend == pytest.approx(campaigns["spend"].sum())


def test_signals_reject_a_missing_period(data):
    with pytest.raises(ValueError, match="No digital data"):
        calculate_digital_signals(data.summary, period="last_90_days")


# --- context ----------------------------------------------------------------------------


def test_context_discloses_synthetic_data_freshness_and_caveats(data):
    context = build_digital_context(data)

    assert "synthetic demo data" in context
    assert build_freshness_line(data.freshness) in context
    assert "DERIVED DIGITAL SIGNALS" in context
    assert "aggregate, campaign-level funnel" in context
    assert "not closed revenue" in context
    for channel in channel_totals(data.summary)["channel_group"]:
        assert f"\n{channel} | " in context


def test_freshness_detail_only_for_freshness_questions(data):
    assert "DATA FRESHNESS BY SOURCE" in build_digital_context(data, "freshness")
    assert "DATA FRESHNESS BY SOURCE" not in build_digital_context(data, "channel")


def test_freshness_line_names_the_last_data_day(data):
    line = build_freshness_line(data.freshness)
    assert line.startswith(f"Data through {data.freshness['last_data_date'].min()}")
    assert line.endswith("UTC")


# --- prompts ----------------------------------------------------------------------------


def test_digital_prompts_fill_every_placeholder(data):
    context = build_digital_context(data)
    analyst = build_prompt(load_prompt("digital_analyst_guidelines"), {
        "response_format_instructions": DIGITAL_RESPONSE_FORMAT,
        "campaign_context": context,
        "conversation_history": "",
        "question": "Which channel drove the most pipeline per dollar?",
    })
    summary = build_prompt(load_prompt("digital_executive_summary"), {"digital_context": context})

    for prompt in (analyst, summary):
        assert "synthetic demo data" in prompt
        assert "Pipeline" in prompt and "not closed revenue" in prompt
    assert "aggregate funnel" in analyst
    assert "CPA = spend / leads" in analyst


def test_digital_answers_use_the_digital_response_format():
    assert _get_response_format_instructions("digital", "Which channel is best?") == DIGITAL_RESPONSE_FORMAT


# --- service flow -----------------------------------------------------------------------


@pytest.fixture
def llm(monkeypatch):
    """Record every model-backed call instead of making it."""
    calls = {"ask_analyst": [], "rag": [], "summary": [], "customer_sql": []}

    def fake_ask_analyst(**kwargs):
        calls["ask_analyst"].append(kwargs)
        return "digital answer"

    monkeypatch.setattr(analyst_service, "ask_analyst", fake_ask_analyst)
    monkeypatch.setattr(analyst_service, "answer_with_rag", lambda q: calls["rag"].append(q) or "rag answer")
    monkeypatch.setattr(analyst_service, "generate_digital_executive_summary",
                        lambda: calls["summary"].append(1) or "digital summary")
    monkeypatch.setattr(analyst_service, "run_customer_query",
                        lambda **kw: calls["customer_sql"].append(kw) or pytest.fail("customer SQL used"))
    return calls


def _ask(question, mode):
    return analyst_service.process_analyst_question(
        question=question,
        session_state=SessionState(active_campaign_id="CMP-2026-004"),
        default_campaign_id="CMP-2026-004",
        valid_campaign_ids=["CMP-2026-004"],
        conversation_history=[],
        business_mode=mode,
    )


def test_digital_question_gets_the_digital_prompt_and_context(llm):
    result = _ask("Which channel drove the most pipeline per dollar?", DIGITAL_MODE)

    call = llm["ask_analyst"][0]
    assert result.answer == "digital answer" and result.campaign_id is None
    assert call["route"].context_type == "digital"
    assert call["prompt_template"] == load_prompt("digital_analyst_guidelines")
    assert call["context"].startswith("DIGITAL MARKETING DATA")


def test_digital_definitions_and_summary_skip_the_analyst_prompt(llm):
    assert _ask("What is CPA?", DIGITAL_MODE).answer == "rag answer"
    assert _ask("Generate executive summary", DIGITAL_MODE).answer == "digital summary"
    assert llm["ask_analyst"] == []


def test_customer_questions_in_digital_mode_never_reach_customer_sql(llm):
    _ask("Which customers converted?", DIGITAL_MODE)
    _ask("Across all campaigns, how much has customer ID 7470 spent?", DIGITAL_MODE)

    assert llm["customer_sql"] == []
    assert all(call["route"].context_type == "digital" for call in llm["ask_analyst"])


def test_crm_mode_hints_instead_of_answering_digital_questions(llm):
    result = _ask("What is our ROAS by channel?", CRM_MODE)

    assert result.answer == DIGITAL_MODE_HINT
    assert llm == {"ask_analyst": [], "rag": [], "summary": [], "customer_sql": []}


@pytest.mark.parametrize("table", [
    "dbt_dev_analytics.digital_campaign_summary",
    "dbt_dev_analytics.fct_channel_daily",
    "dbt_dev_intermediate.int_ga4__sessions",
    "raw_ga4.events",
    "raw_digital.paid_daily",
])
def test_customer_sql_scope_is_unchanged(table):
    """Model-written SQL may still only read `cal` (customer_analytic_layer); digital tables are rejected."""
    from app.services.customer_sql_service import SOURCE_TABLE, validate_sql

    assert SOURCE_TABLE == "customer_analytic_layer"
    with pytest.raises(ValueError):
        validate_sql(f"select * from {table}")
    for digital_table in ("digital_campaign_summary", "fct_channel_daily", "raw_ga4", "raw_digital"):
        assert digital_table not in load_prompt("customer_sql")
