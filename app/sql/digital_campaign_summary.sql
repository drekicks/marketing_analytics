select *
from {{analytics_schema}}.digital_campaign_summary
order by period, channel_group, campaign_key;
