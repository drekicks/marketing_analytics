{# The all_time period adds up to the whole fact table (nothing dropped or double-counted). #}
with summary as (
    select sum(spend) as spend, sum(sessions) as sessions, sum(leads) as leads,
           sum(pipeline_value) as pipeline_value, sum(email_unique_clicks) as email_unique_clicks
    from {{ ref('digital_campaign_summary') }}
    where period = 'all_time'
),

fact as (
    select sum(spend) as spend, sum(sessions) as sessions, sum(leads) as leads,
           sum(pipeline_value) as pipeline_value, sum(email_unique_clicks) as email_unique_clicks
    from {{ ref('fct_channel_daily') }}
)

select summary.*, fact.spend as fact_spend
from summary
cross join fact
where abs(coalesce(summary.spend, 0) - coalesce(fact.spend, 0)) > 0.005
   or coalesce(summary.sessions, 0) <> coalesce(fact.sessions, 0)
   or coalesce(summary.leads, 0) <> coalesce(fact.leads, 0)
   or abs(coalesce(summary.pipeline_value, 0) - coalesce(fact.pipeline_value, 0)) > 0.005
   or coalesce(summary.email_unique_clicks, 0) <> coalesce(fact.email_unique_clicks, 0)
