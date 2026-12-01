# Digital Marketing Metrics

These metrics describe the digital marketing demo client, a fictional B2B software company that generates
leads (demo requests) through paid search, paid social (LinkedIn), email and organic channels. They are
available in `digital_campaign_summary` (period x channel group x campaign) and `fct_channel_daily`
(date x channel group x campaign). All digital data is synthetic demo data.

## Pipeline

**Definition:**
The expected deal value of the leads (demo requests) a channel or campaign produced. It is not closed
revenue: no deal has been won when a lead arrives.

**How it is valued:**
Each GA4 `generate_lead` event carries a `value`, the expected deal value set by the lead's deal-size tier
(Small $80, Mid-market $150, Large $400, Enterprise $900). A lead without a value is priced at the default
tier (Mid-market). `lead_value_source` records which rule applied.

**Credit:**
Each lead is credited to the GA4 session it happened in (that session's source, medium and campaign).
Last-click and linear attribution models are planned but not yet available.

## Pipeline Per Dollar (Pipeline ROAS)

**Definition:**
Pipeline generated per $1 of media spend.

**Formula:**
`pipeline_value / spend`

**Notes:**
Only channels and campaigns with spend (paid search, paid social) have a value. Organic, direct, referral
and email have no media spend, so they have no pipeline per dollar. A value above $1 means the campaign
produced more expected deal value than it cost.

## CPA (Cost Per Acquisition)

**Definition:**
Media spend per lead.

**Formula:**
`spend / leads`

**Notes:**
Only defined where there is spend. A campaign with spend and no leads has no CPA; it is reported as
"spend with no leads" instead.

## CTR (Click-Through Rate)

**Definition:**
Share of ad impressions that were clicked, as reported by the ad platform.

**Formula:**
`platform_clicks / impressions`

## CPC (Cost Per Click)

**Definition:**
Media spend per platform-reported click.

**Formula:**
`spend / platform_clicks`

**Data quality rule:**
A CPC outside $0.20 to $50 raises a warning in the dbt tests.

## Budget Pacing

**Definition:**
Spend as a share of the planned budget (the sum of each active day's `daily_budget` from the campaign
calendar).

**Formula:**
`spend / budget`

## Email Open Rate

**Definition:**
Share of delivered emails that were opened at least once.

**Formula:**
`unique_opens / delivered`

**Caveat:**
Apple Mail Privacy Protection opens emails automatically, which inflates open rates. Treat open rate as
directional and prefer clicks.

## Email Click-To-Open Rate (CTOR)

**Definition:**
Share of openers who clicked.

**Formula:**
`unique_clicks / unique_opens`

## Click-To-Visit Rate

**Definition:**
GA4 sessions per click. For email it is GA4 email sessions per ESP unique click; for paid media it is GA4
sessions per platform click.

**Formula:**
`sessions / (platform_clicks + email_unique_clicks)`

**Notes:**
It is below 100% because some clicks never load the page and GA4 only records visitors who accept
analytics cookies. "Did email clickers convert on site?" is answered at campaign level: unique clicks,
then GA4 email sessions (click-to-visit), then leads and pipeline. Individual clickers are not matched to
website visitors.

## Lead Rate

**Definition:**
Leads per GA4 session.

**Formula:**
`leads / sessions`

## Engagement Rate

**Definition:**
Share of GA4 sessions that were engaged (GA4's `session_engaged` flag: 10+ seconds, 2+ page views, or a
conversion).

**Formula:**
`engaged_sessions / sessions`

## Platform Conversions

**Definition:**
Conversions as reported by the ad platforms (Google Ads, LinkedIn Ads).

**Notes:**
Platforms over-claim compared with GA4 leads, because each platform credits itself for conversions that
other channels also touched. Prefer GA4 leads for decisions and show both side by side.
