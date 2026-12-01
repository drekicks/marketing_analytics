{#
  One row per GA4 event, params flattened. The only model that knows GA4's export shape:
  ga4_param() is the single warehouse-specific piece (plan 3a).

  Traffic source: session_* is GA4's session_traffic_source_last_click.cross_channel_campaign, the
  only field that carries source/medium/campaign for every channel on every consented event
  (including gclid-only paid search; #24 finding). collected_* (landing hit UTMs) is the fallback,
  used as a whole set only when the session fields are missing.
  Consent-denied events have no user_pseudo_id and no ga_session_id, so session_key is null.
#}
with events as (
    select * from {{ source('raw_ga4', 'events') }}
    where event_date >= cast('{{ var("ga4_start_date") }}' as date)
),

flattened as (
    select
        event_row_id,
        event_date,
        event_timestamp,
        event_name,
        user_pseudo_id,
        {{ ga4_param('ga_session_id', 'int') }} as ga_session_id,
        {{ ga4_param('ga_session_number', 'int') }} as ga_session_number,
        {{ ga4_param('page_location') }} as page_location,
        {{ ga4_param('session_engaged') }} as session_engaged,
        {{ ga4_param('engagement_time_msec', 'int') }} as engagement_time_msec,
        {{ ga4_param('value', 'number') }} as event_value,
        {{ ga4_param('lead_source') }} as lead_source,
        {{ ga4_param('team_size') }} as team_size,
        {# source, medium and campaign are taken as one set from one field, never mixed #}
        case when session_source is not null then session_source else collected_source end as source,
        case when session_source is not null then session_medium else collected_medium end as medium,
        case when session_source is not null then session_campaign else collected_campaign end as campaign,
        session_channel_group as ga4_default_channel_group,
        session_google_ads_ad_group as google_ads_ad_group,
        device_category,
        geo_country,
        analytics_storage,
        _loaded_at
    from events
)

select
    *,
    case
        when user_pseudo_id is not null and ga_session_id is not null
            then {{ dbt.concat(['user_pseudo_id', "'-'", dbt.safe_cast('ga_session_id', dbt.type_string())]) }}
    end as session_key
from flattened
