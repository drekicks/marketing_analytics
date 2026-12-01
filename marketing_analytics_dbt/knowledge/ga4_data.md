# Digital Marketing Data

## Digital Data Sources

The digital marketing demo client uses three synthetic sources, joined on date and campaign:

- **GA4 (website behavior):** a GA4 BigQuery export written by an open-source simulator (`ga4synth`,
  lead-generation scenario) into BigQuery, then extracted daily into Neon `raw_ga4.events`.
- **Email:** an ESP-style daily campaign report (sends, delivered, bounces, unique opens, unique clicks,
  unsubscribes) in `raw_digital.email_daily`.
- **Paid media:** Google Ads and LinkedIn Ads daily exports (impressions, clicks, spend, platform
  conversions by campaign and ad group) in `raw_digital.paid_daily`.

Email and paid numbers are generated from the GA4 sessions and leads of the same day, so the three sources
reconcile. None of the data describes a real company or real people.

## Digital Data Products

- **`fct_channel_daily`:** one row per date, channel group and campaign: spend, impressions, platform
  clicks and conversions, email sends to unsubscribes, GA4 sessions, engaged sessions, form starts and
  submits, leads and pipeline. Traffic without a campaign (organic, direct, referral) has campaign key
  `(not set)`.
- **`digital_campaign_summary`:** the same measures for the last 28 days and all time, per channel group
  and campaign, with ratios (CTR, CPC, CPA, pipeline per dollar, budget pacing, open rate, click-to-open,
  click-to-visit, engagement rate, lead rate).
- **`digital_data_freshness`:** the first and last data day and last load time per source.
- **`int_ga4__sessions`:** one row per consented GA4 session.

## GA4 Sessions

A session is one visit, identified by `user_pseudo_id` plus `ga_session_id`. Each session takes its source,
medium and campaign as one set from GA4's `session_traffic_source_last_click.cross_channel_campaign`, the
only field that carries the campaign for every channel, including paid search clicks that arrive with only
a gclid. The channel group comes from the `utm_channel_rules` seed (for example google / cpc is Paid Search,
linkedin / paid_social is Paid Social, newsletter / email is Email).

## Consent And Missing Visitors

About 15% of GA4 events come from visitors who declined analytics cookies. Those events have no
`user_pseudo_id` or session ID, so they are not counted as sessions, and leads from those visitors are not
in GA4 lead counts. This is why GA4 sessions are lower than platform clicks, and why platform conversions
can exceed GA4 leads.

## Campaign Calendar

The `digital_campaign_calendar` seed is the single source of truth for digital campaigns: campaign key,
display name, channel, UTM source, medium and campaign, start and end date, and daily budget. GA4 UTMs,
email and paid data all use these keys. Paid search campaigns include brand-core, nonbrand-export,
sessions-model, competitor-terms and year-end-planning (November 2026). Paid social runs
data-leaders-awareness and demo-retargeting on LinkedIn. Email runs product-update, nurture-sequence and
webinar-invite.

## Digital Data Refresh

GA4 data is generated, extracted and modelled per day. Each load replaces its day in one transaction and
checks the row count against BigQuery, so reruns never duplicate rows. Data checks run on the staging and
session models; if one fails, the marts keep the previous good data. The app shows "data through" the last
loaded day.

## Digital Data Quality Rules

- Email: delivered <= sends, bounces = sends - delivered, opens <= delivered, clicks <= opens,
  unsubscribes <= delivered, all counts >= 0.
- Paid: spend >= 0, clicks <= impressions, platform conversions <= clicks; CPC outside $0.20 to $50 warns.
- GA4: session keys are unique, leads only come from `generate_lead`, every event name is in the event map
  (warns otherwise).
- Cross-source: every email and paid campaign exists in the calendar; paid GA4 sessions never exceed
  platform clicks by more than 5%; email click-to-visit outside 50-105% warns.
- Spend in `fct_channel_daily` equals spend in the raw paid data, and each campaign's budget is counted once.
