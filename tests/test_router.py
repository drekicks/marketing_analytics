import pytest

from app.config.router import VS_PATTERN, route_question


@pytest.mark.parametrize(
    "question",
    [
        "How many High Value customers converted in the test group?",
        "Which countries had the most converters?",
        "Which customers responded to the campaign?",
        "How many customers in Canada converted?",
        "What share of lapsed customers converted in the test group vs control?",
        "Which favorite film category had the highest conversion rate?",
        "How many champion customers spent more than $10?",
        "Top 10 customers by campaign revenue",
        "How many customers did we contact?",
        "Compare conversion rate by customer tier",
        "Across all campaigns, how much has customer ID 7470 spent?",
        "How much has customer 7470 spent?",
        "What did customer #7470 buy across campaigns?",
        "Across all campaigns, which countries had the most converters?",
        "Overall, how many customers converted?",
        "Which customers spent the most across all campaigns?",
        "Who spent the most across all campaigns?",
        "Who are our biggest spenders overall?",
        "Across all campaigns, what is the average spend per customer?",
        "Who converted in the test group?",
        "Top spenders this campaign",
    ],
)
def test_customer_level_questions_route_to_customer_sql(question):
    route = route_question(question)

    assert route.context_type == "customer_campaign"


@pytest.mark.parametrize(
    ("question", "context_type", "analysis_type"),
    [
        ("Which segment performed best?", "segment", "evaluation"),
        ("Which segment had the highest conversion rate?", "segment", "evaluation"),
        ("Overall, which segment had the highest revenue?", "insight", "insight"),
        ("What are the key takeaways?", "insight", "insight"),
        ("What are the key takeaways across all campaigns?", "insight", "insight"),
        ("Across all campaigns, which segment converted best?", "insight", "insight"),
        ("How much did we spend on the campaign?", "campaign", "summary"),
        ("Chart revenue by segment", "segment", "visualization"),
        ("Plot campaign conversion rate", "campaign", "visualization"),
        ("What does Churn Watchlist mean?", "knowledge", "summary"),
        ("Explain lapsed customers", "knowledge", "summary"),
        ("How are customer tiers defined?", "knowledge", "summary"),
        ("Compare to CMP-2026-003", "campaign", "comparison"),
        ("How did the campaign perform?", "campaign", "summary"),
        ("Should this campaign be scaled?", "campaign", "campaign"),
    ],
)
def test_existing_question_types_keep_their_route(question, context_type, analysis_type):
    route = route_question(question)

    assert (route.context_type, route.analysis_type) == (context_type, analysis_type)


@pytest.mark.parametrize(
    ("text", "matches"),
    [
        ("cmp-2026-003 vs cmp-2026-004", True),
        ("how did we do vs. last month", True),
        ("canvas campaign", False),
        ("revsion", False),
    ],
)
def test_vs_matches_only_as_a_whole_word(text, matches):
    assert bool(VS_PATTERN.search(text)) is matches


@pytest.mark.parametrize(
    "question",
    [
        "CMP-2026-003 vs CMP-2026-004",
        "How did we do vs. CMP-2026-003?",
    ],
)
def test_vs_as_a_word_is_still_a_comparison(question):
    route = route_question(question)

    assert route.analysis_type == "comparison"


@pytest.mark.parametrize(
    "question",
    [
        "Generate executive summary",
        "Generate Executive Summary",
        "Can I get the exec summary?",
        "Executive summary for CMP-2026-003",
    ],
)
def test_executive_summary_requests_use_the_summary_route(question):
    route = route_question(question)

    assert route.context_type == "executive_summary"


def test_summary_of_segments_is_not_the_executive_summary():
    assert route_question("Give me a summary of segment performance").context_type != "executive_summary"


@pytest.mark.parametrize(
    ("question", "context_type"),
    [
        ("What is the audience size?", "campaign"),
        ("What is the total revenue?", "campaign"),
        ("What is the campaign cost?", "campaign"),
        ("What is the marketing ROI for this campaign?", "campaign"),
        ("What is the incremental revenue?", "campaign"),
        ("What was the audience size?", "campaign"),
        ("What's the conversion rate?", "campaign"),
        ("How much revenue did the campaign generate?", "campaign"),
        ("What is the audience size by segment?", "segment"),
    ],
)
def test_metric_value_questions_use_campaign_data(question, context_type):
    # "What is the <metric>?" asks for a number from the data, not a definition.
    assert route_question(question).context_type == context_type


@pytest.mark.parametrize(
    "question",
    [
        "What is absolute lift?",
        "What is a lapsed customer?",
        "How is conversion rate calculated?",
        "What does absolute lift mean?",
        "What does Churn Watchlist mean?",
        "Define audience size",
        "Explain incremental revenue",
    ],
)
def test_definition_questions_still_use_the_documentation(question):
    assert route_question(question).context_type == "knowledge"


# --- digital mode (business_mode="digital") ------------------------------------------

from app.config.router import CRM_MODE, DIGITAL_MODE, DIGITAL_MODE_HINT  # noqa: E402


@pytest.mark.parametrize(
    ("question", "analysis_type"),
    [
        ("Which channel drove the most pipeline per dollar?", "channel"),
        ("How did paid search do?", "channel"),
        ("Where should we put more budget, Google or LinkedIn?", "campaign"),
        ("Which campaign is wasting spend?", "campaign"),
        ("Which campaigns are over budget?", "campaign"),
        ("What is our CPA?", "channel"),
        ("What's the CPA for paid search?", "channel"),
        ("Did email clickers convert on site?", "email_funnel"),
        ("How is the newsletter's open rate?", "email_funnel"),
        ("What is our email click-to-visit rate?", "email_funnel"),
        ("How does LinkedIn look under last-click vs. linear?", "attribution"),
        ("Which channel gets the most credit for leads?", "attribution"),
        ("How fresh is the data?", "freshness"),
        ("What are the key takeaways?", "channel"),
        ("Which customers converted?", "channel"),  # never customer SQL in digital mode
        ("Compare CMP-2026-003 and CMP-2026-004", "channel"),
    ],
)
def test_digital_mode_answers_from_the_digital_marts(question, analysis_type):
    route = route_question(question, DIGITAL_MODE)

    assert (route.context_type, route.analysis_type) == ("digital", analysis_type)


@pytest.mark.parametrize(
    "question",
    [
        "What is CPA?",
        "What is pipeline?",
        "What is pipeline per dollar?",
        "What does click-to-visit mean?",
        "How is pipeline per dollar calculated?",
        "Define open rate",
        "Where does the data come from?",
    ],
)
def test_digital_definitions_use_the_documentation(question):
    assert route_question(question, DIGITAL_MODE).context_type == "knowledge"


def test_digital_executive_summary_has_its_own_route():
    route = route_question("Generate executive summary", DIGITAL_MODE)

    assert (route.context_type, route.analysis_type) == ("executive_summary", "digital")


@pytest.mark.parametrize(
    "question",
    [
        "Which channel drove the most pipeline per dollar?",
        "What is our ROAS?",
        "How many GA4 sessions did we get?",
        "What is the CPC on paid search?",
        "How does LinkedIn look under last-click attribution?",
        "What's the open rate of the newsletter?",
        "Cost per lead for Google?",
    ],
)
def test_crm_mode_hints_to_switch_for_digital_only_terms(question):
    route = route_question(question, CRM_MODE)

    assert (route.context_type, route.analysis_type) == ("mode_hint", "switch_to_digital")
    assert "Digital mode" in DIGITAL_MODE_HINT


@pytest.mark.parametrize(
    "question",
    [
        "Which segment leads on conversion rate?",   # "leads" as a verb is not a digital term
        "Which segment performed best?",
        "How much did we spend on the campaign?",
        "Generate executive summary",
    ],
)
def test_crm_mode_keeps_crm_questions(question):
    assert route_question(question, CRM_MODE).context_type != "mode_hint"


def test_crm_is_the_default_mode_and_unknown_modes_fail():
    assert route_question("Which segment performed best?") == route_question(
        "Which segment performed best?", CRM_MODE
    )
    with pytest.raises(ValueError, match="Unknown business mode"):
        route_question("Which segment performed best?", "digitl")
