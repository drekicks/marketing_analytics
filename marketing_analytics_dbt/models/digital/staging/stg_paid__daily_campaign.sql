{# One row per report date, ad platform, campaign and ad group. #}
select
    report_date,
    platform,
    lower(trim(utm_campaign)) as campaign_key,
    campaign_name,
    ad_group_name,
    lower(trim(utm_source)) as utm_source,
    lower(trim(utm_medium)) as utm_medium,
    impressions,
    clicks,
    spend,
    currency,
    platform_conversions,
    _loaded_at
from {{ source('raw_digital', 'paid_daily') }}
where report_date >= cast('{{ var("ga4_start_date") }}' as date)
