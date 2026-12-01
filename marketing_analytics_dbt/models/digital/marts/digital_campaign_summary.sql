{#
  The app's context source for digital questions (plan 3b): one row per period x channel group x
  campaign, for the last 28 days and all time. Periods end at the latest date with data, not today,
  so a static demo snapshot stays meaningful.

  Base counts are kept next to the ratios so the app can sum counts to channel level and recompute
  ratios (ratios themselves must never be summed or averaged). '(not set)' = traffic without a
  campaign (organic, direct, referral). Leads and pipeline are credited to the lead's own session;
  pipeline is lead value, not revenue.
#}
with fact as (
    select * from {{ ref('fct_channel_daily') }}
),

bounds as (
    select min(date_day) as first_day, max(date_day) as last_day from fact
),

periods as (
    select
        'last_28_days' as period,
        {# never before the first day of data, so the stated range matches the data #}
        greatest(first_day, cast({{ dbt.dateadd('day', -27, 'last_day') }} as date)) as period_start,
        last_day as period_end
    from bounds
    union all
    select 'all_time' as period, first_day as period_start, last_day as period_end
    from bounds
),

totals as (
    select
        periods.period,
        periods.period_start,
        periods.period_end,
        fact.channel_group,
        fact.campaign_key,
        {# counts as integers: Postgres sums bigints into numeric #}
        count(distinct fact.date_day) as days_with_data,
        sum(fact.daily_budget) as budget,
        sum(fact.spend) as spend,
        cast(sum(fact.impressions) as {{ dbt.type_bigint() }}) as impressions,
        cast(sum(fact.platform_clicks) as {{ dbt.type_bigint() }}) as platform_clicks,
        cast(sum(fact.platform_conversions) as {{ dbt.type_bigint() }}) as platform_conversions,
        cast(sum(fact.email_sends) as {{ dbt.type_bigint() }}) as email_sends,
        cast(sum(fact.email_delivered) as {{ dbt.type_bigint() }}) as email_delivered,
        cast(sum(fact.email_unique_opens) as {{ dbt.type_bigint() }}) as email_unique_opens,
        cast(sum(fact.email_unique_clicks) as {{ dbt.type_bigint() }}) as email_unique_clicks,
        cast(sum(fact.email_unsubscribes) as {{ dbt.type_bigint() }}) as email_unsubscribes,
        cast(sum(fact.sessions) as {{ dbt.type_bigint() }}) as sessions,
        cast(sum(fact.engaged_sessions) as {{ dbt.type_bigint() }}) as engaged_sessions,
        cast(sum(fact.form_starts) as {{ dbt.type_bigint() }}) as form_starts,
        cast(sum(fact.form_submits) as {{ dbt.type_bigint() }}) as form_submits,
        cast(sum(fact.leads) as {{ dbt.type_bigint() }}) as leads,
        sum(fact.pipeline_value) as pipeline_value
    from fact
    inner join periods on fact.date_day between periods.period_start and periods.period_end
    group by 1, 2, 3, 4, 5
),

lead_value_sources as (
    select
        periods.period,
        sessions.channel_group,
        coalesce(sessions.campaign_key, '(not set)') as campaign_key,
        case
            when min(sessions.lead_value_source) = max(sessions.lead_value_source)
                then min(sessions.lead_value_source)
            else 'mixed'
        end as lead_value_source
    from {{ ref('int_ga4__sessions') }} as sessions
    inner join periods on sessions.session_date between periods.period_start and periods.period_end
    where sessions.leads > 0
    group by 1, 2, 3
),

campaigns as (
    select * from {{ ref('dim_digital_campaign') }}
)

select
    totals.period,
    totals.period_start,
    totals.period_end,
    totals.channel_group,
    totals.campaign_key,
    coalesce(campaigns.display_name, '(no campaign)') as campaign_name,
    campaigns.channel,
    totals.days_with_data,
    totals.budget,
    totals.spend,
    totals.impressions,
    totals.platform_clicks,
    totals.platform_conversions,
    totals.email_sends,
    totals.email_delivered,
    totals.email_unique_opens,
    totals.email_unique_clicks,
    totals.email_unsubscribes,
    totals.sessions,
    totals.engaged_sessions,
    totals.form_starts,
    totals.form_submits,
    totals.leads,
    totals.pipeline_value,
    lead_value_sources.lead_value_source,
    {{ ratio('totals.platform_clicks', 'totals.impressions') }} as ctr,
    {# cost ratios only where money was spent: organic leads have no CPA, not a CPA of 0 #}
    case when totals.spend > 0 then {{ ratio('totals.spend', 'totals.platform_clicks') }} end as cpc,
    case when totals.spend > 0 then {{ ratio('totals.spend', 'totals.leads') }} end as cpa,
    {{ ratio('totals.pipeline_value', 'totals.spend') }} as pipeline_roas,
    {{ ratio('totals.spend', 'totals.budget') }} as budget_pacing,
    {{ ratio('totals.email_unique_opens', 'totals.email_delivered') }} as open_rate,
    {{ ratio('totals.email_unique_clicks', 'totals.email_unique_opens') }} as click_to_open_rate,
    {{ ratio('totals.email_unsubscribes', 'totals.email_delivered') }} as unsubscribe_rate,
    {{ ratio('totals.sessions', 'totals.platform_clicks + totals.email_unique_clicks') }} as click_to_visit_rate,
    {{ ratio('totals.engaged_sessions', 'totals.sessions') }} as engagement_rate,
    {{ ratio('totals.leads', 'totals.sessions') }} as lead_rate
from totals
left join campaigns on totals.campaign_key = campaigns.campaign_key
left join lead_value_sources
    on totals.period = lead_value_sources.period
    and totals.channel_group = lead_value_sources.channel_group
    and totals.campaign_key = lead_value_sources.campaign_key
