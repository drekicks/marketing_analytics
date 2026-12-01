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
