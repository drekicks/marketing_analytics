{# One row per digital campaign, from the calendar seed, with its channel group from utm_channel_rules. #}
with calendar as (
    select * from {{ ref('digital_campaign_calendar') }}
),

channel_match as (
    select
        calendar.campaign_key,
        rules.channel_group,
        row_number() over (partition by calendar.campaign_key order by rules.rule_order) as rule_rank
    from calendar
    inner join {{ ref('utm_channel_rules') }} as rules
        on (rules.utm_source = '*' or rules.utm_source = lower(trim(calendar.utm_source)))
        and (rules.utm_medium = '*' or rules.utm_medium = lower(trim(calendar.utm_medium)))
)

select
    calendar.campaign_key,
    calendar.display_name,
    calendar.channel,
    channel_match.channel_group,
    lower(trim(calendar.utm_source)) as utm_source,
    lower(trim(calendar.utm_medium)) as utm_medium,
    calendar.utm_campaign,
    calendar.start_date,
    calendar.end_date,
    calendar.daily_budget
from calendar
inner join channel_match
    on calendar.campaign_key = channel_match.campaign_key
    and channel_match.rule_rank = 1
