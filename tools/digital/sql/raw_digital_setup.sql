-- Raw email and paid tables for the digital demo client (issue #27).
-- Run once as the database owner after raw_ga4_setup.sql; every statement is safe to re-run.
-- pipeline_loader gets SELECT/INSERT/DELETE on these through the default privileges that
-- raw_ga4_setup.sql set on schema raw_digital.

-- One row per report date and email campaign, shaped like an ESP's daily campaign report.
create table if not exists raw_digital.email_daily (
    email_row_id   bigint generated always as identity primary key,
    report_date    date not null,
    esp_name       text not null,
    campaign_name  text not null,
    utm_source     text not null,
    utm_medium     text not null,
    utm_campaign   text not null,
    sends          integer not null,
    delivered      integer not null,
    bounces        integer not null,
    unique_opens   integer not null,
    unique_clicks  integer not null,
    unsubscribes   integer not null,
    _loaded_at     timestamptz not null default now(),
    constraint email_daily_grain unique (report_date, utm_campaign)
);

-- One row per report date, ad platform, campaign and ad group, shaped like an ads platform export.
create table if not exists raw_digital.paid_daily (
    paid_row_id          bigint generated always as identity primary key,
    report_date          date not null,
    platform             text not null,
    campaign_name        text not null,
    ad_group_name        text not null,
    utm_source           text not null,
    utm_medium           text not null,
    utm_campaign         text not null,
    impressions          integer not null,
    clicks               integer not null,
    spend                numeric(12, 2) not null,
    currency             text not null default 'USD',
    platform_conversions integer not null,
    _loaded_at           timestamptz not null default now(),
    constraint paid_daily_grain unique (report_date, platform, utm_campaign, ad_group_name)
);

-- The grain constraints' indexes lead with report_date, so the date deletes use them.
