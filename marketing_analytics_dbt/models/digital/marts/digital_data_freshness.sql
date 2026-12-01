{#
  One row per digital source: the data range and when it was last loaded, for the app's
  "Digital data through <date> . refreshed <time> UTC" line (#31). marts_built_at is when this
  build ran, so it advances only when the whole build (and its tests upstream) succeeded.
#}
with ga4 as (
    select
        'ga4' as source,
        min(event_date) as first_data_date,
        max(event_date) as last_data_date,
        count(distinct event_date) as days_with_data,
        max(_loaded_at) as last_loaded_at
    from {{ ref('stg_ga4__events') }}
),

email as (
    select
        'email' as source,
        min(report_date) as first_data_date,
        max(report_date) as last_data_date,
        count(distinct report_date) as days_with_data,
        max(_loaded_at) as last_loaded_at
    from {{ ref('stg_email__daily_campaign') }}
),

paid as (
    select
        'paid' as source,
        min(report_date) as first_data_date,
        max(report_date) as last_data_date,
        count(distinct report_date) as days_with_data,
        max(_loaded_at) as last_loaded_at
    from {{ ref('stg_paid__daily_campaign') }}
),

sources as (
    select * from ga4
    union all
    select * from email
    union all
    select * from paid
)

select
    source,
    first_data_date,
    last_data_date,
    days_with_data,
    last_loaded_at,
    {{ dbt.current_timestamp() }} as marts_built_at
from sources
