# Digital pipeline tools

Tools for the B2B lead-gen "demo client" (GA4 + email + paid). The plan is
[`PLANS/digital-data-expansion.md`](../../PLANS/digital-data-expansion.md).

## GA4 generator (`ga4synth`)

The GA4 BigQuery export is synthetic, written by
[`superformlabs/GA4-BigQuery-export-data-generator`](https://github.com/superformlabs/GA4-BigQuery-export-data-generator)
(package `ga4synth`). The code is GPL-3.0 and is installed as a pinned tool, never vendored. The data
it writes is CC0. The repo keeps only our edited config in [`ga4_config/`](ga4_config/).

```bash
pip install -r requirements-digital.txt      # pinned to a commit: the upstream repo has no tags or PyPI release
G="ga4synth --property tools/digital/ga4_config/property.yaml --mixer tools/digital/ga4_config/mixer.yaml"
$G verify --date 2026-11-24                   # schema + 16 invariants, local only
$G summary --date 2026-11-24                  # shape of the day, local only
$G publish --dataset clarimotive-ga4-demo:ga4_synth --date 2026-11-24 --days 1 --location US --dry-run
```

`publish` without `--dry-run` writes `events_YYYYMMDD` with `WRITE_TRUNCATE`, using Application Default
Credentials (impersonating `ga4-pipeline`, see the plan's Appendix A). It never creates the dataset.
`--scenario` only works inside a clone of the generator, so always pass `--property` and `--mixer`.

### What we changed from the upstream `lead-generation` config

- **Lead value varies** (plan §1a, option 1, generator-native): `leads.value` is
  `{choice: {80: 45, 150: 33, 400: 15, 900: 7}}` instead of a flat 150. `lead_value_source` for dbt is
  therefore `generator`.
- **Flighted campaigns run once**, on the calendar seed's dates: `year-end-planning` 2026-11-01 to
  2026-11-30 (paid search) and `spring-webinar` 2027-03-10 to 2027-03-24 (paid social). Upstream
  repeats them every year (`MM-DD`); the generator also accepts `YYYY-MM-DD`, which happens once.
- Everything else, including the brand (GA4Dataform, a made-up version of the real site), is upstream.

The campaign list must match [`digital_campaign_calendar.csv`](../../marketing_analytics_dbt/seeds/digital_campaign_calendar.csv).
`tests/test_digital_campaign_calendar.py` checks the YAML against the seed and, when `ga4synth` is
installed, generates a day and compares its distinct campaigns with the seed.

### Spike findings (issue #24, measured 2026-11-30)

| Question | Answer |
|---|---|
| Rows and size per day | 2026-11-24 (Tue): **6,943 rows, 5.3 MB** in BigQuery (38 MB as JSON). Over 30 generated days: min 4,833, median 6,311, max 7,749 rows/day. About 0.5 GB per 90 days in BigQuery. |
| Which field carries UTMs | **`session_traffic_source_last_click.cross_channel_campaign`** (`source`, `medium`, `campaign_name`). It is on every consented event and covers every channel. `collected_traffic_source` is only on landing events (`first_visit`, `session_start`, first `page_view`) and misses gclid-only paid search (25% of paid search, 100 of 1,681 sessions that day). `manual_campaign` never has paid search; that goes to `google_ads_campaign`. **Staging (#28) should use `cross_channel_campaign`**, not the collected → manual fallback the plan describes. |
| Lead value option | **Generator-native** works: `leads.value` accepts `choice`, `int_range` or `float_range`. The `team_size` seed was not needed. |
| `team_size` coverage on leads | **13%** of leads had a `pricing_calculator_use` from the same visitor on or before the lead (30-day window; 9% same day). Below the plan's 30% threshold, so the team-size tiers would not have worked. The bands are only 1-10, 11-50, 51-200 (no 200+). |
| Campaign start/end dates | Yes, through `mixer.yaml` `calendar:` events: `MM-DD` repeats yearly, `YYYY-MM-DD` runs once. Always-on campaigns in `property.yaml` have no dates. |
| Visitors with 2+ sessions | 16.5% within one day; **47.5% of visitors and 78% of lead visitors** over 30 days. Multi-touch will differ from last-click. |
| Consent | About 16% of rows are consent-denied with no `user_pseudo_id`; **14% of leads** (165 of 1,165) have no `user_pseudo_id`, so they cannot be attributed beyond their own session (#36). |
| Python | `requires-python >= 3.10`; works on 3.14. Upstream tests with 3.12. |

## GA4 extract: BigQuery → Neon `raw_ga4.events` (issue #26)

```bash
python -m tools.digital.extract_ga4 --date 2026-11-24 --project clarimotive-ga4-demo [--dataset ga4_synth] [--dry-run]
```

- **Reads** one `events_YYYYMMDD` table (about 5 MB scanned). `event_params` stays a JSON string
  (`TO_JSON_STRING`), and struct fields such as traffic source, device and geo are flattened. There is no UNNEST;
  dbt staging flattens the params.
- **Writes** as role `pipeline_loader` (`PIPELINE_DB_USER` / `PIPELINE_DB_PASSWORD`). Delete, `COPY` and
  count all run in **one transaction**. If the Neon count for the day differs from BigQuery's `count(*)`,
  the transaction rolls back, nothing changes, and the script exits 1. A rerun replaces the day, so the
  row count stays the same.
- **Exit codes:** 0 loaded (or dry run), 1 failure, 3 the day's table isn't in BigQuery yet. The daily
  workflow (#33) treats 3 as "waiting".
- **Columns:** see [`sql/raw_ga4_setup.sql`](sql/raw_ga4_setup.sql). `session_*` come from
  `session_traffic_source_last_click.cross_channel_campaign` (the #24 finding); `collected_*` is the
  landing-hit UTM; `first_user_*` is the user's first touch.

### One-time Neon setup

Run [`sql/raw_ga4_setup.sql`](sql/raw_ga4_setup.sql) as the owner. It is safe to re-run. It creates `raw_ga4`
and `raw_digital`, `raw_ga4.events` (primary key `event_row_id`, index on `event_date`) and the role
`pipeline_loader`, with no password. Then set its password and put it in `.env` (and, for Actions, in
repository secrets).

| `pipeline_loader` can | It cannot |
|---|---|
| SELECT, INSERT and DELETE in `raw_ga4` and `raw_digital` (including future tables, through default privileges) | UPDATE, TRUNCATE, create tables, or read any other schema (marts, `public`) |

The statement timeout is 60s. Checked on 2026-12-01: Neon has no logical-replication publications, so
deletes work. The primary key keeps the table safe if a publication is ever added.

## GA4 extract (BigQuery → Neon `raw_ga4.events`)

```bash
python -m tools.digital.extract_ga4 --date 2026-11-24 --project clarimotive-ga4-demo [--dry-run]
```

- Reads `events_YYYYMMDD` once (about 5 MB billed at the 10 MB minimum): struct fields flattened, `event_params`
  kept as JSON (`to_json_string`), **no UNNEST**. The session campaign comes from
  `session_traffic_source_last_click.cross_channel_campaign`.
- In one Neon transaction as `pipeline_loader`: delete the day, `COPY` the rows, count them. If the count differs
  from BigQuery's `count(*)` the transaction rolls back and the script exits 1. Reruns replace the day.
- Exit codes: `0` loaded, `1` failure or count mismatch, `3` the day's table does not exist yet.
- One-time setup as the owner: [`sql/raw_ga4_setup.sql`](sql/raw_ga4_setup.sql) creates `raw_ga4` / `raw_digital`,
  the table (surrogate primary key `event_row_id`, index on `event_date`) and the `pipeline_loader` role with
  SELECT/INSERT/DELETE only (default privileges cover tables added later in both schemas). Set its password
  separately; the app's `.env` holds it as `PIPELINE_DB_USER` / `PIPELINE_DB_PASSWORD`.
- Checked 2026-12-01 before creating the tables: Neon has no publications and only its own physical
  replication slots, so DELETE works; the primary key is kept anyway.
- Verified 2026-12-01: 2026-11-24 loaded 6,943 rows (counts match); a rerun left 6,943; a missing day exited 3.
  As `pipeline_loader`, UPDATE, TRUNCATE, CREATE TABLE and reading the marts or `public` are all refused.

## Email and paid generator → Neon `raw_digital` (issue #27)

```bash
python -m tools.synthetic_data_creation.digital_generation --date 2026-11-24 [--dry-run]
```

Run it after the GA4 day is in `raw_ga4.events`; it exits 3 if it isn't. It reads the calendar seed and
that day's GA4 sessions and leads per campaign, then works backwards so the three sources reconcile:

| Table (grain) | How the numbers are made |
|---|---|
| `raw_digital.paid_daily` (date × platform × campaign × ad group) | clicks = GA4 sessions ÷ landing rate 0.80–0.95; impressions = clicks ÷ CTR (brand 12–20%, other Google 3–7%, LinkedIn 0.4–0.8%); spend = clicks × CPC per campaign; platform conversions = GA4 leads × 0.9–1.3 (platforms over-claim), capped at clicks. Ad groups come from GA4 (`session_google_ads_ad_group`) or the GA4 config (LinkedIn creative). |
| `raw_digital.email_daily` (date × campaign) | unique clicks = GA4 email sessions ÷ 0.70–0.90 (always ≥ sessions ÷ 0.9); then opens (click-to-open 10–20%), delivered (open rate 25–45%), sends (bounce 0.5–2%) and unsubscribes (0.1–0.3% of delivered). |

- **Every campaign active that day gets a row**, even with no GA4 traffic, and the script checks this.
  On 2026-11-24 that's 3 email rows and 7 paid rows.
- **Draws are seeded from the date and campaign**, so a rerun writes the same rows and totals.
- **Writes happen in one transaction as `pipeline_loader`:** the day is deleted and re-inserted in both
  tables, and the row counts are checked before commit.
- **Email sends happen every day** (drip and triggered programs), not only on a weekly send day. GA4 shows
  email sessions every day, and each daily row must keep clicks ≤ opens ≤ delivered ≤ sends.
- **Paid `daily_budget` in the calendar seed** is set to typical weekday spend, so pacing is about 100% on
  weekdays and lower at weekends.

One-time table setup: [`sql/raw_digital_setup.sql`](sql/raw_digital_setup.sql) (run as owner after
`raw_ga4_setup.sql`).

## dbt models (issue #28)

```bash
cd marketing_analytics_dbt && dbt build --target neon --select +digital
```

| Layer | Model | Grain |
|---|---|---|
| staging (view, `*_staging`) | `stg_ga4__events` | 1 event. Params flattened with the `ga4_param()` macro (the only warehouse-specific SQL; postgres + bigquery). `session_key` = user_pseudo_id-ga_session_id. |
| | `stg_email__daily_campaign`, `stg_paid__daily_campaign` | date × campaign (× platform × ad group) |
| intermediate (incremental, `*_intermediate`) | `int_ga4__sessions` | 1 consented session: landing page, channel group from `utm_channel_rules`, engagement, form steps, leads and lead value |
| marts (table, `*_analytics`) | `dim_digital_campaign` | campaign |
| | `fct_channel_daily` | date × channel group × campaign (`(not set)` = no campaign) |

- **Source, medium and campaign come as one set**, from `session_traffic_source_last_click.cross_channel_campaign`.
  The landing-hit `collected_*` set is used only when the session fields are missing. Mixing the two
  produced "Organic Search / demo-retargeting" rows, so the warn test
  `assert_ga4_session_channel_matches_campaign` now guards against it.
- **`int_ga4__sessions` reprocesses the last `ga4_lookback_days` (3) each run.** A session that started the
  day before the window is rebuilt from all its events, so it is never replaced by a partial copy.
- **Leads and pipeline in `fct_channel_daily` are credited to the lead's own session.** Last-click and
  linear attribution come in #36 and #37.
- **Data checks run on staging and the session model**, so a failure skips the marts. Mart tests cover
  grain, spend reconciliation with raw, budget counted once, and paid sessions ≤ platform clicks × 1.05.
- **Vars** (`dbt_project.yml`): `ga4_source`, `ga4_project`, `ga4_dataset`, `ga4_lookback_days`,
  `attribution_lookback_days`, `ga4_start_date`. Raw sources have freshness checks: warn after 26h,
  error after 50h (`dbt source freshness`).
