from dataclasses import dataclass
import re

@dataclass(frozen=True)
class VisualizationRequest:
    subject: str
    metric: str
    chart_type: str = "bar"

@dataclass(frozen=True)
class RouteResult:
    context_type: str
    analysis_type: str
    campaign_ids:list[str]
    visualization_request: VisualizationRequest | None = None

def extract_campaign_ids(question: str) -> list[str]:
    # Matches CMP-2026-004 and legacy C001/c123 formats.
    matches = re.findall(
        r"\bCMP-\d+(?:-\d+)*\b",
        question,
        flags=re.IGNORECASE,
    )
    return [match.upper() for match in matches]

# Words that widen a question to the whole portfolio ("Overall, which ...").
# Single source of truth: also used by analyst_chat and analyst_service.
SCOPE_TERMS = (
    "overall",
    "across all",
    "across campaigns",
    "across segments",
    "portfolio-wide",
    "big picture",
    "holistically",
)

VS_PATTERN = re.compile(r"\bvs\b\.?")

# "Generate executive summary", "exec summary for CMP-2026-003", ...
EXECUTIVE_SUMMARY_PATTERN = re.compile(r"\bexec(?:utive)?\.?\s+summar(?:y|ies)\b")


def is_executive_summary_request(question: str) -> bool:
    """True when the user asks for the executive summary (same output as the summary button)."""
    return bool(EXECUTIVE_SUMMARY_PATTERN.search(question.lower()))


def is_scope_request(question: str) -> bool:
    """True when the question asks about all campaigns rather than one."""
    normalized = question.lower()
    return any(term in normalized for term in SCOPE_TERMS)


# --- business modes -----------------------------------------------------------
# The app serves two separate businesses. The mode is chosen in the UI and decides
# which data a question is answered from; the two are never blended.
CRM_MODE = "crm_campaigns"   # DVD-rental CRM offer tests (test/control, incrementality)
DIGITAL_MODE = "digital"     # B2B lead-gen demo client (GA4 + email + paid, attribution)
BUSINESS_MODES = (CRM_MODE, DIGITAL_MODE)

# Words that only make sense for the digital client. In CRM mode they get a
# "switch to Digital mode" hint instead of an answer from the wrong data.
DIGITAL_ONLY_PATTERN = re.compile(
    r"\b(ga4|google analytics|utm|sessions?|roas|cpc|ctr|cpa|cost per (?:click|lead|acquisition)"
    r"|click[- ]through|impressions?|pipeline|attribution|attributed|last[- ]click|first[- ]click"
    r"|multi[- ]touch|linear model|linkedin|paid search|paid social|organic search|landing page"
    r"|open rate|click[- ]to[- ]open|ctor|unsubscribes?|lead gen(?:eration)?)\b"
)
# Not "lead"/"leads" on their own: CRM users say "which segment leads on conversion rate?".

DIGITAL_MODE_HINT = (
    "That sounds like a question about the digital marketing data (GA4 sessions, paid media, "
    "email engagement, pipeline or attribution). Those numbers belong to the Digital marketing "
    "(B2B demo) client, not to these CRM campaigns. Switch to Digital mode and ask again."
)

# Digital questions that ask what a term means rather than for its value go to RAG.
# Strong words ("How is pipeline per dollar calculated?") mean a definition unless the
# question is clearly about our own numbers ("How is our CPA calculated for LinkedIn?").
_DIGITAL_DEFINITION_WORDS = re.compile(
    r"\b(define|defined|definition|formula|calculated|calculate|measured|meaning|means?|stand for"
    r"|data quality|grain|where does the data come from|data source)\b"
)
_DIGITAL_OWN_DATA_SIGNALS = re.compile(
    r"\b(our|we|my|which|best|worst|top|most|least|highest|lowest|this|trend|how much|how many)\b"
)
# A plain "What is X?" is a definition only when nothing points at the data.
_DIGITAL_DEFINITION_START = re.compile(r"^\s*(what is|what's|what are|what does|tell me about)\b")
_DIGITAL_DATA_SIGNALS = re.compile(
    r"\b(our|we|my|which|best|worst|top|most|least|highest|lowest|last|this|trend|how much"
    r"|how many|by channel|by campaign|paid search|paid social|email campaigns?|newsletter"
    r"|organic|linkedin|google|direct|referral|campaigns?|channels?|wasting|doing|performing"
    r"|takeaways?|insights?|stand out|stands out|happened|recommend\w*|should we|unusual)\b"
)

_DIGITAL_ANALYSIS_TYPES = (
    ("freshness", re.compile(
        r"\b(data as of|how (?:fresh|recent|current)|up to date|latest data|last (?:updated|refresh)"
        r"|freshness|when was the data)\b")),
    ("attribution", re.compile(
        r"\b(attribution|attributed|last[- ]click|first[- ]click|linear|multi[- ]touch|credit)\b")),
    ("email_funnel", re.compile(
        r"\b(email|emails|newsletter|open rate|opens|click[- ]to[- ]open|ctor|unsubscribes?"
        r"|clickers|click[- ]to[- ]visit)\b")),
    ("campaign", re.compile(
        r"\b(campaigns?|wasting|waste|budget|pacing|overspend|underspend|ad groups?)\b")),
)


def is_digital_only_question(question: str) -> bool:
    """True when a CRM-mode question uses terms that only the digital client has."""
    return bool(DIGITAL_ONLY_PATTERN.search(question.lower()))


def route_digital_question(question: str) -> RouteResult:
    """
    Route a question asked in Digital mode. Everything is answered from the digital marts,
    except definitions (RAG) and the executive summary. Customer text-to-SQL is never used:
    digital tables are not exposed to model-written SQL.
    """
    normalized = question.lower()

    if is_executive_summary_request(question):
        return RouteResult(context_type="executive_summary", analysis_type="digital", campaign_ids=[])

    strong_definition = bool(_DIGITAL_DEFINITION_WORDS.search(normalized)) and not (
        _DIGITAL_OWN_DATA_SIGNALS.search(normalized)
    )
    plain_definition = bool(_DIGITAL_DEFINITION_START.search(normalized)) and not (
        _DIGITAL_DATA_SIGNALS.search(normalized)
    )
    if strong_definition or plain_definition:
        return RouteResult(context_type="knowledge", analysis_type="summary", campaign_ids=[])

    for analysis_type, pattern in _DIGITAL_ANALYSIS_TYPES:
        if pattern.search(normalized):
            return RouteResult(context_type="digital", analysis_type=analysis_type, campaign_ids=[])

    return RouteResult(context_type="digital", analysis_type="channel", campaign_ids=[])


def route_question(question: str, business_mode: str = CRM_MODE) -> RouteResult:
    """Route one question. business_mode is CRM_MODE (default) or DIGITAL_MODE."""
    if business_mode not in BUSINESS_MODES:
        raise ValueError(f"Unknown business mode {business_mode!r}. Use one of {BUSINESS_MODES}.")
    if business_mode == DIGITAL_MODE:
        return route_digital_question(question)
    if is_digital_only_question(question) and not is_executive_summary_request(question):
        return RouteResult(context_type="mode_hint", analysis_type="switch_to_digital", campaign_ids=[])
    return _route_crm_question(question)


def _route_crm_question(question: str) -> RouteResult:
    normalized = question.lower()
    campaign_ids = extract_campaign_ids(question)

    comparison_terms = (
        "compare",
        "versus",
        "difference",
        "better",
    )

    comparison_reference_terms = (
        "compare to",
        "compare with",
        "compared to",
        "versus",
    )

    customer_terms = (
        "customer",
        "customers",
        "customer id",
        "who responded",
        "who did not respond",
    )

    segment_terms = (
        "segment",
        "segments",
        "customer segment",
        "audience segment",
        "audience",
        "group",
        "groups",
    )

    insight_terms = (
        "what stands out",
        "key insights",
        "important insights",
        "what should we know",
        "what happened",
        "anything unusual",
        "anything unexpected",
        "opportunities",
        "recommendations",
        "what should we do",
        "takeaways",
    )

    evaluation_terms = (
        "best",
        "worst",
        "highest",
        "lowest",
        "most",
        "least",
        "scale",
        "efficiency",
        "opportunity",
        "recommend",
        "prioritize",
        "delivered",
        "generated",
    )

    visual_terms = (
        "chart",
        "plot",
        "graph",
        "visualize",
        "visualization",
        "diagram",
    )

    revenue_terms = (
        "revenue",
        "sales",
    )

    conversion_rate_terms = (
        "conversion rate",
        "conversion rates",
    )
    # demo mode doesn't have conversions...will add later
    # conversion_terms = (
    #     "conversions",
    #     "conversion volume",
    # )

    pie_terms = (
        "pie",
        "pie chart",
        "pie plot",
        "pie diagram",
    )

    scatter_terms = (
        "scatter",
        "scatter plot",
        "scatter diagram",
    )

    line_term = (
        "line",
        "line chart",
        "line plot",
        "line diagram",
    )

    knowledge_terms = (
        "what is",
        "what does",
        "how is",
        "how are",
        "calculated",
        "data product",
        "available in",
        "what are",
        "tell me",
        "what's",
        "what's the",
    )

    performance_terms = (
        "perform",
        "performance",
        "performing",
        "breakdown",
        "trend",
    )

    strong_knowledge_terms = (
        "quality check",
        "quality checks",
        "data quality",
        "business rule",
        "business rules",
        "formula",
        "calculated",
        "definition",
        "define",
        "grain",
        "explain",
    )

    # Attributes that only exist at customer grain (customer_analytic_layer),
    # so these questions are answered with guarded text-to-SQL.
    customer_attribute_terms = (
        "country",
        "countries",
        "high value",
        "medium value",
        "low value",
        "customer tier",
        "tier",
        "recency",
        "lapsed",
        "favorite",
        "favourite",
        "film category",
        "genre",
        "category engagement",
        "converters",
        "win-back vip",
        "win-back growth",
        "win-back reactivation",
        "upsell",
        "engagement growth",
        "customer id",
    )

    # "How many ... customers", "which customers", "top 10 customers", ...
    customer_question_pattern = re.compile(
        r"\b(how many|which|top \d+|list|show)\b.*\bcustomers?\b"
    )

    # Customer behaviour without the word "customer": "Who spent the most?",
    # "biggest spenders", "spend per customer".
    customer_activity_pattern = re.compile(
        r"\bwho\b.*\b(spent|spend|spends|bought|buys|purchased|converted|convert)\b"
        r"|\bspenders?\b"
        r"|\bspend per customer\b"
    )

    # A specific customer: "customer 7470", "customer ID 7470", "customer #7470".
    customer_reference_pattern = re.compile(r"\bcustomer\s*(?:id\s*)?#?\s*\d+\b")

    # Asking for the value of a campaign metric ("What is the audience size?") is a
    # data question, not a definition, even though it starts with "what is".
    metric_value_pattern = re.compile(
        r"\b(what is the|what's the|what was|what were|how much|how many)\b"
    )
    campaign_metric_terms = (
        "audience size",
        "audience",
        "revenue",
        "cost",
        "conversions",
        "conversion rate",
        "lift",
        "incremental",
        "roi",
        "return on investment",
        "budget",
    )

    def is_metric_value_question(question: str) -> bool:
        q = question.lower()
        if any(term in q for term in strong_knowledge_terms) or re.search(r"\bmeans?\b", q):
            return False
        return bool(metric_value_pattern.search(q)) and any(term in q for term in campaign_metric_terms)

    def is_knowledge_question(question: str) -> bool:
        q = question.lower()

        strong_knowledge_match = any(term in q for term in strong_knowledge_terms)

        if strong_knowledge_match:
            return True

        knowledge_match = any(term in q for term in knowledge_terms)
        performance_match = any(term in q for term in performance_terms)
        evaluation_match = any(term in q for term in evaluation_terms)

        return knowledge_match and not performance_match and not evaluation_match

    has_multiple_campaigns = len(campaign_ids) > 1

    # "vs" only as a whole word, so words such as "canvas" don't count.
    has_vs = bool(VS_PATTERN.search(normalized))

    has_comparison_term = has_vs or any(
        term in normalized
        for term in comparison_terms
    )

    has_comparison_reference_term = has_vs or any(
        term in normalized
        for term in comparison_reference_terms
    )

    has_customer_term = any(
        term in normalized
        for term in customer_terms
    )

    has_visualization_term = any(
        term in normalized
        for term in visual_terms
    )

    has_segment_term = any(
        term in normalized
        for term in segment_terms
    )

    has_evaluation_term = any(
        term in normalized
        for term in evaluation_terms
    )

    has_scope_term = is_scope_request(question)

    has_explicit_insight_term = any(
        term in normalized
        for term in insight_terms
    )

    is_broad_insight = (
            has_scope_term
            or has_explicit_insight_term
    )

    has_revenue_term = any(
        term in normalized for term in revenue_terms
    )

    has_conversion_rate_term = any(
        term in normalized for term in conversion_rate_terms
    )

# demo mode doesn't have conversions...will add later
#     has_conversion_term = any(
#         term in normalized for term in conversion_terms
#     )

    has_pie_term = any(
        term in normalized for term in pie_terms
    )

    has_scatter_term = any(
        term in normalized for term in scatter_terms
    )

    has_line_term = any(
        term in normalized for term in line_term
    )

    # Typed request for the executive summary: same prompt and model as the button.
    if is_executive_summary_request(question):
        return RouteResult(
            analysis_type="summary",
            context_type="executive_summary",
            campaign_ids=campaign_ids,
        )

    # Explicit multi-campaign comparison
    if has_multiple_campaigns and has_comparison_term:
        return RouteResult(
            analysis_type="comparison",
            context_type="campaign",
            campaign_ids=campaign_ids,
        )

    # Conversational comparison containing one campaign ID.
    # The comparison resolver will combine it with the active campaign.
    if (
            len(campaign_ids) == 1
            and has_comparison_reference_term
    ):
        return RouteResult(
            analysis_type="comparison",
            context_type="campaign",
            campaign_ids=campaign_ids,
        )

    # Visualization request
    # setting default chart type to bar as it is only one supported in v1
    chart_type = "bar"

    if has_pie_term:
        chart_type = "pie"

    if has_line_term:
        chart_type = "line"

    if has_scatter_term:
        chart_type = "scatter"

    if has_visualization_term:
        subject = "segment" if has_segment_term else "campaign"

        if has_revenue_term:
            metric = "revenue"
        elif has_conversion_rate_term:
            metric = "conversion_rate"
        # elif has_conversion_term:
        #     metric = "conversions"
        else:
            raise ValueError(
                "Available charts are campaign or segment revenue "
                "and conversion rate."
            )

        if chart_type != "bar":
            raise ValueError(
                f"{chart_type} is not currently supported. "
                "Available charts are campaign or segment revenue "
                "and conversion rate bar charts."
            )

        return RouteResult(
            analysis_type="visualization",
            context_type=subject,
            campaign_ids=campaign_ids,
            visualization_request=VisualizationRequest(
                subject=subject,
                metric=metric,
                chart_type="bar"
            ),
        )

    # Customer-grain questions win over broad insight: "Across all campaigns, how much
    # has customer 7470 spent?" needs customer rows, which the insight context lacks.
    has_customer_grain_signal = (
        any(term in normalized for term in customer_attribute_terms)
        or bool(customer_question_pattern.search(normalized))
        or bool(customer_activity_pattern.search(normalized))
    )
    if customer_reference_pattern.search(normalized) or (
        has_scope_term and not has_explicit_insight_term and has_customer_grain_signal
    ):
        return RouteResult(
            analysis_type="detail",
            context_type="customer_campaign",
            campaign_ids=campaign_ids,
        )

    # Broad synthesis request
    if is_broad_insight:
        return RouteResult(
            analysis_type="insight",
            context_type="insight",
            campaign_ids=campaign_ids,
        )

    # The value of a campaign metric: answered from the campaign (or segment) data.
    if is_metric_value_question(question):
        return RouteResult(
            analysis_type="summary",
            context_type="segment" if re.search(r"\bsegments?\b", normalized) else "campaign",
            campaign_ids=campaign_ids,
        )

    # RAG questions
    if is_knowledge_question(question):
        return RouteResult(
            context_type="knowledge",
            analysis_type="summary",
            campaign_ids=[],
            visualization_request=None,
        )

    # Customer-level question: needs customer-grain attributes or counts.
    # Checked before segments because words such as "group" ("test group")
    # would otherwise send these to the segment summary.
    has_customer_attribute_term = any(
        term in normalized
        for term in customer_attribute_terms
    )

    if (
        has_customer_attribute_term
        or customer_question_pattern.search(normalized)
        or customer_activity_pattern.search(normalized)
    ):
        return RouteResult(
            analysis_type="detail",
            context_type="customer_campaign",
            campaign_ids=campaign_ids,
        )

    # Explicit segment subject.
    if has_segment_term:
        return RouteResult(
            analysis_type=(
                "evaluation"
                if has_evaluation_term
                else "summary"
            ),
            context_type="segment",
            campaign_ids=campaign_ids,
        )

    # Explicit customer subject.
    if has_customer_term:
        return RouteResult(
            analysis_type="detail",
            context_type="customer_campaign",
            campaign_ids=campaign_ids,
        )

    # Campaign-level evaluation
    if has_evaluation_term:
        return RouteResult(
            analysis_type="campaign",
            context_type="campaign",
            campaign_ids=campaign_ids,
        )

    if campaign_ids:
        return RouteResult(
            analysis_type="comparison",
            context_type="campaign",
            campaign_ids=campaign_ids,
        )

    return RouteResult(
        analysis_type="summary",
        context_type="campaign",
        campaign_ids=campaign_ids,
    )