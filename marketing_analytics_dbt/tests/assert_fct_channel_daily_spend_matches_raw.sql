{# Every paid dollar in raw_digital.paid_daily lands in fct_channel_daily exactly once, per day. #}
with raw_spend as (
    select report_date as date_day, sum(spend) as spend
    from {{ source('raw_digital', 'paid_daily') }}
    where report_date >= cast('{{ var("ga4_start_date") }}' as date)
    group by 1
),

fact_spend as (
    select date_day, sum(spend) as spend
    from {{ ref('fct_channel_daily') }}
    group by 1
)

select
    coalesce(raw_spend.date_day, fact_spend.date_day) as date_day,
    raw_spend.spend as raw_spend,
    fact_spend.spend as fact_spend
from raw_spend
full outer join fact_spend on raw_spend.date_day = fact_spend.date_day
where abs(coalesce(raw_spend.spend, 0) - coalesce(fact_spend.spend, 0)) > 0.005
