{#
  The channel-level fact: one row per date x channel_group x campaign_key (plan 3b).

  Rows come from the union of (a) every calendar campaign on every date it is active and any
  source has data, and (b) whatever GA4, email and paid actually report. Each source is then
  left-joined on (date, channel_group, campaign_key), so a day with spend but no sessions, or
  sessions but no spend, still shows. Traffic without a campaign (organic, direct, referral) has
  campaign_key '(not set)'.

  leads and pipeline_value credit each lead to its own session's source (GA4 session scope).
  Last-click and linear attribution columns arrive with #36 and #37.
#}
with sessions as (
    select * from {{ ref('int_ga4__sessions') }}
),

campaigns as (
    select * from {{ ref('dim_digital_campaign') }}
),

email as (
    select * from {{ ref('stg_email__daily_campaign') }}
),

paid as (
    select * from {{ ref('stg_paid__daily_campaign') }}
),

data_dates as (
    select session_date as date_day from sessions
    union
    select report_date from email
    union
    select report_date from paid
),

campaign_days as (
    select data_dates.date_day, campaigns.channel_group, campaigns.campaign_key
    from data_dates
    inner join campaigns
        on data_dates.date_day >= campaigns.start_date
        and (campaigns.end_date is null or data_dates.date_day <= campaigns.end_date)
),

ga4_daily as (
    select
        session_date as date_day,
        channel_group,
        coalesce(campaign_key, '(not set)') as campaign_key,
        count(*) as sessions,
        sum(case when is_engaged then 1 else 0 end) as engaged_sessions,
        sum(form_starts) as form_starts,
        sum(form_submits) as form_submits,
        sum(leads) as leads,
        sum(lead_value) as pipeline_value
    from sessions
    group by 1, 2, 3
),

email_daily as (
    select
        email.report_date as date_day,
        coalesce(campaigns.channel_group, 'Email') as channel_group,
        email.campaign_key,
        sum(email.sends) as email_sends,
        sum(email.delivered) as email_delivered,
        sum(email.unique_opens) as email_unique_opens,
        sum(email.unique_clicks) as email_unique_clicks,
        sum(email.unsubscribes) as email_unsubscribes
    from email
    left join campaigns on email.campaign_key = campaigns.campaign_key
    group by 1, 2, 3
),

paid_daily as (
    select
        paid.report_date as date_day,
        coalesce(campaigns.channel_group, 'Unassigned') as channel_group,
        paid.campaign_key,
        sum(paid.impressions) as impressions,
        sum(paid.clicks) as platform_clicks,
        sum(paid.spend) as spend,
        sum(paid.platform_conversions) as platform_conversions
    from paid
    left join campaigns on paid.campaign_key = campaigns.campaign_key
    group by 1, 2, 3
),

row_keys as (
    select date_day, channel_group, campaign_key from campaign_days
    union
    select date_day, channel_group, campaign_key from ga4_daily
    union
    select date_day, channel_group, campaign_key from email_daily
    union
    select date_day, channel_group, campaign_key from paid_daily
)

select
    row_keys.date_day,
    row_keys.channel_group,
    row_keys.campaign_key,
    {# budget only on the campaign's own channel row, so it is never counted twice #}
    case
        when campaigns.channel_group = row_keys.channel_group
            and row_keys.date_day >= campaigns.start_date
            and (campaigns.end_date is null or row_keys.date_day <= campaigns.end_date)
            then campaigns.daily_budget
    end as daily_budget,
    coalesce(paid_daily.impressions, 0) as impressions,
    coalesce(paid_daily.platform_clicks, 0) as platform_clicks,
    coalesce(paid_daily.spend, 0) as spend,
    coalesce(paid_daily.platform_conversions, 0) as platform_conversions,
    coalesce(email_daily.email_sends, 0) as email_sends,
    coalesce(email_daily.email_delivered, 0) as email_delivered,
    coalesce(email_daily.email_unique_opens, 0) as email_unique_opens,
    coalesce(email_daily.email_unique_clicks, 0) as email_unique_clicks,
    coalesce(email_daily.email_unsubscribes, 0) as email_unsubscribes,
    coalesce(ga4_daily.sessions, 0) as sessions,
    coalesce(ga4_daily.engaged_sessions, 0) as engaged_sessions,
    coalesce(ga4_daily.form_starts, 0) as form_starts,
    coalesce(ga4_daily.form_submits, 0) as form_submits,
    coalesce(ga4_daily.leads, 0) as leads,
    coalesce(ga4_daily.pipeline_value, 0) as pipeline_value
from row_keys
left join campaigns on row_keys.campaign_key = campaigns.campaign_key
left join ga4_daily
    on row_keys.date_day = ga4_daily.date_day
    and row_keys.channel_group = ga4_daily.channel_group
    and row_keys.campaign_key = ga4_daily.campaign_key
left join email_daily
    on row_keys.date_day = email_daily.date_day
    and row_keys.channel_group = email_daily.channel_group
    and row_keys.campaign_key = email_daily.campaign_key
left join paid_daily
    on row_keys.date_day = paid_daily.date_day
    and row_keys.channel_group = paid_daily.channel_group
    and row_keys.campaign_key = paid_daily.campaign_key
