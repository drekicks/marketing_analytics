-- Raw landing schemas for the digital pipeline and the pipeline_loader role (issue #26).
-- Run once as the database owner (neondb_owner); every statement is safe to re-run.
--
--   psql "$DATABASE_URL" -f tools/digital/sql/raw_ga4_setup.sql   (or paste into the Neon SQL editor)
--
-- The role is created without a password. Set one separately (Neon console -> Roles ->
-- Reset password, or ALTER ROLE pipeline_loader PASSWORD '...') and put it in
-- PIPELINE_DB_USER / PIPELINE_DB_PASSWORD (.env locally, repository secrets in Actions).

-- 1. Schemas. raw_digital is filled by issue #27; it is created here so the grants exist.
create schema if not exists raw_ga4;
create schema if not exists raw_digital;

-- 2. One row per GA4 export event. event_params stays JSON (flattened in dbt staging);
--    struct fields are flattened in the extract, which needs no UNNEST.
create table if not exists raw_ga4.events (
    event_row_id                bigint generated always as identity primary key,
    event_date                  date not null,
    event_timestamp             bigint not null,
    event_name                  text not null,
    user_pseudo_id              text,
    event_params                jsonb,
    event_value_in_usd          double precision,
    -- collected_traffic_source: the UTMs on the landing hit only
    collected_source            text,
    collected_medium            text,
    collected_campaign          text,
    collected_term              text,
    collected_content           text,
    collected_gclid             text,
    -- session_traffic_source_last_click: on every consented event, all channels (#24 finding)
    session_source              text,
    session_medium              text,
    session_campaign            text,
    session_channel_group       text,
    session_google_ads_campaign text,
    session_google_ads_ad_group text,
    -- traffic_source: the user's first touch
    first_user_source           text,
    first_user_medium           text,
    first_user_campaign         text,
    device_category             text,
    geo_country                 text,
    analytics_storage           text,
    _loaded_at                  timestamptz not null default now()
);

create index if not exists events_event_date_idx on raw_ga4.events (event_date);

-- 3. Loader role: read, insert and delete raw rows, nothing else.
do $$
begin
    if not exists (select from pg_roles where rolname = 'pipeline_loader') then
        create role pipeline_loader login;
    end if;
end
$$;

revoke all on schema raw_ga4, raw_digital from public;
grant usage on schema raw_ga4, raw_digital to pipeline_loader;
grant select, insert, delete on all tables in schema raw_ga4, raw_digital to pipeline_loader;

-- Tables the owner creates later in these schemas (raw_digital.* in #27) get the same grants.
alter default privileges in schema raw_ga4 grant select, insert, delete on tables to pipeline_loader;
alter default privileges in schema raw_digital grant select, insert, delete on tables to pipeline_loader;

-- A runaway load should not hold locks for long.
alter role pipeline_loader set statement_timeout = '60s';
