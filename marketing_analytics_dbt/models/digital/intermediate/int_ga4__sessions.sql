{#
  One row per GA4 session (consented sessions only: consent-denied events have no session_key).

  Incremental, delete+insert on session_key. Each run reprocesses sessions with any event in the
  last ga4_lookback_days (late or revised GA4 days). A session that started the day before the
  window and continued into it is rebuilt from ALL its events, so it is never replaced by a partial
  copy. Sessions keep their history after raw_ga4.events retention (45 days) drops old events.

  Source/medium/campaign are cleaned (lower, trim, GA4 placeholders to null) and mapped to a
  channel group through the utm_channel_rules seed: the lowest rule_order that matches wins.

  Lead value: the generate_lead `value` param (the GA4 generator varies it, #24). A lead without a
  value is priced at the default tier's expected_value; lead_value_source records which applied.
#}
{{ config(
    materialized='incremental',
    incremental_strategy='delete+insert',
    unique_key='session_key',
    pre_hook="{{ replica_identity_full(incremental_only=true) }}",
    post_hook="{{ replica_identity_full() }}"
) }}

with staged as (
    select * from {{ ref('stg_ga4__events') }}
    where session_key is not null
),

{% if is_incremental() %}
window_start as (
    select {{ dbt.dateadd('day', -var('ga4_lookback_days'), 'max(session_date)') }} as start_date
    from {{ this }}
),

window_sessions as (
    select distinct staged.session_key
    from staged
    cross join window_start
    where staged.event_date >= window_start.start_date
),

events as (
    select staged.*
    from staged
    inner join window_sessions on staged.session_key = window_sessions.session_key
    cross join window_start
    {# sessions span at most midnight, so one extra day covers their first events #}
    where staged.event_date >= {{ dbt.dateadd('day', -1, 'window_start.start_date') }}
),
{% else %}
events as (
    select * from staged
),
{% endif %}

event_map as (
    select event_name, conversion_type from {{ ref('ga4_event_map') }}
),

ordered as (
    select
        events.*,
        row_number() over (partition by session_key order by event_timestamp, event_row_id) as event_order
    from events
),

session_start as (
    select
        session_key,
        user_pseudo_id,
        ga_session_id,
        event_date as session_date,
        event_timestamp as session_start_timestamp,
        lower(trim(source)) as source_clean,
        lower(trim(medium)) as medium_clean,
        case
            when lower(trim(campaign)) in ('', '(not set)', '(none)', '(direct)', '(organic)', '(referral)')
                then null
            else lower(trim(campaign))
        end as campaign_key,
        google_ads_ad_group,
        device_category,
        geo_country
    from ordered
    where event_order = 1
),

landing as (
    select session_key, page_location as landing_page
    from (
        select
            session_key,
            page_location,
            row_number() over (partition by session_key order by event_timestamp, event_row_id) as page_order
        from events
        where event_name = 'page_view'
    ) as page_views
    where page_order = 1
),

metrics as (
    select
        events.session_key,
        max(events.ga_session_number) as ga_session_number,
        sum(case when events.event_name = 'page_view' then 1 else 0 end) as page_views,
        max(case when events.session_engaged = '1' then 1 else 0 end) as engaged_flag,
        sum(case when events.event_name = 'form_start' then 1 else 0 end) as form_starts,
        sum(case when events.event_name = 'form_submit' then 1 else 0 end) as form_submits,
        sum(case when event_map.conversion_type = 'lead' then 1 else 0 end) as leads,
        sum(case when event_map.conversion_type = 'lead' then events.event_value end) as reported_lead_value,
        sum(case when event_map.conversion_type = 'lead' and events.event_value is null then 1 else 0 end)
            as leads_without_value
    from events
    left join event_map on events.event_name = event_map.event_name
    group by events.session_key
),

channel_match as (
    select
        session_start.session_key,
        rules.channel_group,
        rules.normalized_source,
        row_number() over (partition by session_start.session_key order by rules.rule_order) as rule_rank
    from session_start
    inner join {{ ref('utm_channel_rules') }} as rules
        on (rules.utm_source = '*' or rules.utm_source = coalesce(session_start.source_clean, ''))
        and (rules.utm_medium = '*' or rules.utm_medium = coalesce(session_start.medium_clean, ''))
),

default_tier as (
    select expected_value as default_lead_value
    from {{ ref('lead_value_tiers') }}
    where is_default
)

select
    session_start.session_key,
    session_start.user_pseudo_id,
    session_start.ga_session_id,
    metrics.ga_session_number,
    session_start.session_date,
    session_start.session_start_timestamp,
    landing.landing_page,
    coalesce(nullif(channel_match.normalized_source, ''), session_start.source_clean) as source,
    case
        when session_start.medium_clean in ('', '(none)', '(not set)') then null
        else session_start.medium_clean
    end as medium,
    session_start.campaign_key,
    channel_match.channel_group,
    session_start.google_ads_ad_group,
    session_start.device_category,
    session_start.geo_country,
    metrics.page_views,
    metrics.engaged_flag = 1 as is_engaged,
    metrics.form_starts,
    metrics.form_submits,
    metrics.leads,
    coalesce(metrics.reported_lead_value, 0)
        + metrics.leads_without_value * default_tier.default_lead_value as lead_value,
    case
        when metrics.leads = 0 then null
        when metrics.leads_without_value = 0 then 'generator'
        when metrics.leads_without_value = metrics.leads then 'tier_default'
        else 'mixed'
    end as lead_value_source
from session_start
inner join metrics on session_start.session_key = metrics.session_key
left join landing on session_start.session_key = landing.session_key
left join channel_match
    on session_start.session_key = channel_match.session_key
    and channel_match.rule_rank = 1
cross join default_tier
