{# A session's leads are exactly its generate_lead events (checked for sessions still in raw). #}
with lead_events as (
    select
        session_key,
        sum(case when event_name = 'generate_lead' then 1 else 0 end) as generate_lead_events
    from {{ ref('stg_ga4__events') }}
    where session_key is not null
    group by session_key
)

select
    sessions.session_key,
    sessions.leads,
    lead_events.generate_lead_events
from {{ ref('int_ga4__sessions') }} as sessions
inner join lead_events on sessions.session_key = lead_events.session_key
where sessions.leads <> lead_events.generate_lead_events
