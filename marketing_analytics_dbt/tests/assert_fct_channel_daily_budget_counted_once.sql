{# A campaign's daily_budget sits on at most one fact row per day (its own channel group). #}
select date_day, campaign_key, count(*) as rows_with_budget
from {{ ref('fct_channel_daily') }}
where daily_budget is not null
group by date_day, campaign_key
having count(*) > 1
