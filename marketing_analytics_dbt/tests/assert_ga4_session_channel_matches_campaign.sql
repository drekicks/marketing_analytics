{{ config(severity='warn') }}
{#
  A session tagged with a calendar campaign should arrive through that campaign's channel group.
  A mismatch means source/medium and campaign came from different GA4 fields, or the UTMs are
  inconsistent. Warn, so real-world tagging mistakes surface without stopping the build.
#}
select
    sessions.session_key,
    sessions.channel_group,
    campaigns.channel_group as campaign_channel_group,
    sessions.campaign_key
from {{ ref('int_ga4__sessions') }} as sessions
inner join {{ ref('dim_digital_campaign') }} as campaigns
    on sessions.campaign_key = campaigns.campaign_key
where sessions.channel_group <> campaigns.channel_group
