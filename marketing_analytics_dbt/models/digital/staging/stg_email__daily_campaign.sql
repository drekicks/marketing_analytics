{# One row per report date and email campaign. campaign_key is the join key with GA4 and the calendar. #}
select
    report_date,
    lower(trim(utm_campaign)) as campaign_key,
    esp_name,
    campaign_name,
    lower(trim(utm_source)) as utm_source,
    lower(trim(utm_medium)) as utm_medium,
    sends,
    delivered,
    bounces,
    unique_opens,
    unique_clicks,
    unsubscribes,
    _loaded_at
from {{ source('raw_digital', 'email_daily') }}
where report_date >= cast('{{ var("ga4_start_date") }}' as date)
