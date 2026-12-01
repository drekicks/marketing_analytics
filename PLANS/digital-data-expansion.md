# Plan: Digital marketing data expansion (GA4 + email + paid, daily refresh)

## Context

The assistant only knows CRM offer tests for the DVD-rental business. That data is customer × campaign rows in `public.campaign_results` with TEST/CONTROL groups, one `channel` per campaign (Email / Paid Media / Outbound / SMS) and a weekly synthetic load. It has no email engagement, paid media or web-behavior data, so the answers feel generic.

The goal is to add a second, B2B lead-gen "demo client" with GA4 web behavior, email and paid search/social data, refreshed daily. The assistant should then be able to answer real marketing-team questions such as pipeline per dollar by channel, email click → on-site conversion, and last-click vs. multi-touch credit.

The work serves your portfolio and Clarimotive demos, so choices favor explainable over clever.

**Decisions you made:**
- The two businesses sit side by side; the DVD rental data stays as it is.
- GA4 comes from running the generator yourself into your own BigQuery project.
- Both UIs get the change.
- The board is set up from a local Claude Code session.

**Pre-flight findings:**
- The current branch is `claude/practical-brown-2spqjx`, not `main`, so no switch was made. This cloud session can only push that branch.
- `gh` has an invalid token here, so the project scope couldn't be checked. Run `gh auth refresh -s project` locally.
- GitHub Projects v2 needs GraphQL, which this session blocks. That is why the delivery phase runs locally.

---

## 1. Data sources

### 1a. GA4: run the generator yourself (recommended over the public dataset)

The generator (`superformlabs/GA4-BigQuery-export-data-generator`, package `ga4synth`, Python 3.12) sets UTMs in `config/lead-generation/property.yaml` under `channels:`. Each channel has a source and medium (for example `email: newsletter/email`, `paid_search: google/cpc`, `paid_social: linkedin/paid_social`) and a `campaigns:` map. The calendar campaigns are in `mixer.yaml`.

| | (a) Subscribe to the public daily dataset | (b) Run it yourself (chosen) |
|---|---|---|
| UTM control | Theirs. Email and paid must copy their campaign names. | Yours. One campaign calendar drives all three sources. |
| Availability | Could not confirm `ga4dataform-demo-public` exists or how often it refreshes | Deterministic (seeded), so any day can be regenerated, which makes backfills trivial |
| Effort | Lowest | One extra step (`ga4synth publish --date D --days 1`) |
| Story for employers | "I queried a public dataset" | "I own the export → warehouse → transform pipeline" |

- **Licensing:** the code is GPL-3.0 and the data is CC0. Install it as a pinned tool (`pip install git+…@<tag>`) and don't vendor the source. Keep only the edited config YAML in the repo.
- **Lead-gen template facts:**
  - Funnel: `form_start` → `form_submit` (`/demo`) → `generate_lead` (`/demo/thank-you`, `value: 150`).
  - Other events: `newsletter_signup`, `pricing_calculator_use`.
  - About 500 new visitors per day.
  - `user_id_share: 0`, so there is no user_id, and only `user_pseudo_id` links a visitor's sessions.

**Lead value varies (your decision).** Pipeline value per lead must not be a flat $150. The Sprint 1 spike picks the first option that works:
1. **Generator-native:** use it if `property.yaml` supports a value distribution or a value per form or lead source.
2. **dbt seed `lead_value_tiers.csv`** (the default fallback):
   - Maps the `team_size` band from the same visitor's `pricing_calculator_use` event to an expected deal value, for example 1–10 → $80, 11–50 → $150, 51–200 → $400, 200+ → $900.
   - Leads with no calculator use get the median tier.
   - It is computed in `int_ga4__sessions`, so the rule stays visible and editable, which suits a B2B story ("bigger companies are bigger pipeline").
3. **Last resort:** tiers by `lead_source` (website vs webinar).

In every case, `lead_value_source` is recorded so the AI can say how pipeline was estimated.

### 1b. Email and paid: new synthetic generator

`tools/synthetic_data_creation/digital_generation.py --date D` produces one day of data. It reads the campaign calendar seed and the GA4 sessions already loaded for that day (per `utm_campaign`), so the numbers stay coherent:

- **Paid:** platform clicks ≈ GA4 paid sessions ÷ a landing rate drawn from 0.80–0.95. Impressions = clicks ÷ CTR, with CTR drawn per platform. Spend = clicks × CPC. Platform conversions come from GA4 leads × a jittered 0.9–1.3 over-report, because platforms over-claim.
- **Email:** on campaign send days only, sends to the list size, then bounces, delivered, unique opens, unique clicks and unsubscribes. Unique clicks are at least GA4 email sessions ÷ 0.9.
- **Load:** delete-then-insert by date into `raw_digital.email_daily` and `raw_digital.paid_daily`.

The Python stays plain: dataclasses, `random.Random(seed)`, no pandas magic. It follows the pattern of `campaign_generation.py`.

### 1c. How the existing campaign data relates: keep it separate, don't re-align

- **Different business.** The DVD rental data is B2C with known customers. The new data is a B2B anonymous-visitor lead-gen site.
- **Different grain.** The existing data is customer × campaign; the new data is session, day and campaign.
- **Different measurement.** The existing data measures *incrementality* with TEST/CONTROL holdouts; digital measures *attribution*. This contrast is a strong portfolio talking point: "holdout tests answer *did it cause* conversions; attribution answers *who gets credit*."
- **Nothing in the existing code changes.** New models live in `models/digital/…` and new schemas. The CRM `Paid Media` / `Email` channel labels stay in their own world.
- The router keys off the selected mode (below), so the AI never blends the two.

---

## 2. Load design (BigQuery → Neon)

- **Extract** (`tools/digital/extract_ga4.py --date D`):
  - Selects one `events_YYYYMMDD` table, about a few MB scanned.
  - Keeps `event_params` as JSON (`TO_JSON_STRING`), so the extract does **no UNNEST** and flattening stays in dbt staging.
  - Reads only the needed top-level fields: event_date/timestamp/name, user_pseudo_id, `collected_traffic_source`, `session_traffic_source_last_click`, device category, geo country, page fields.
- **Neon table** `raw_ga4.events`:
  - Columns: those flat fields plus `event_params jsonb` and `_loaded_at`.
  - Primary key on a surrogate `event_row_id`, which matters for logical replication (see risks).
  - Index on `event_date`.
- **Idempotency:** each date is reloaded in one transaction (`delete where event_date = D; insert …`). Reruns are safe.
- **Reconciliation:** the BigQuery `count(*)` for the day must equal the Neon rows for that day, or the script exits non-zero.
- **Roles:** a new `pipeline_loader` role with INSERT/DELETE/SELECT on `raw_ga4` and `raw_digital` only. `app_readonly` is unchanged.

---

## 3. dbt data model (`marketing_analytics_dbt/models/digital/`)

### 3a. Portability rules

- **vars** in `dbt_project.yml`:
  - `ga4_source: neon_raw | bigquery_export`
  - `ga4_project`, `ga4_dataset`
  - `ga4_lookback_days: 3`
  - `attribution_lookback_days: 30`
  - `ga4_start_date`
- **Sources** (`digital_sources.yml`): the database and schema come from vars. In BigQuery mode the identifier is `events_*`.
- **Warehouse-specific SQL lives in one macro**, `ga4_param(key, type)`, via `adapter.dispatch`, and only staging calls it.
  - `bigquery__ga4_param` → `(select value.string_value from unnest(event_params) where key = '…')`
  - `postgres__ga4_param` → a `jsonb_path_query_first` over the `event_params` array
  - A `snowflake__` version can be added later.
- **Everywhere else:** only dbt cross-database macros (`dbt.dateadd`, `dbt.datediff`, `dbt.date_trunc`, `dbt.safe_cast`, `dbt.type_string`), CTE chains, and no `FILTER`, which matches the repo convention.
- **Add `packages.yml`** with `dbt_utils`, for `unique_combination_of_columns`, `accepted_range` and `expression_is_true`.
- **Seeds** replace hard-coding:
  - `digital_campaign_calendar.csv`: campaign_key, display_name, channel, utm_source, utm_medium, utm_campaign, start_date, end_date, daily_budget. This is the single source of truth: a pytest asserts that the generator YAML campaigns match this seed.
  - `ga4_event_map.csv`: event_name, funnel_step, is_conversion, conversion_type.
  - `utm_channel_rules.csv`: source/medium match → channel_group, normalized source. Matching is lowercase and trimmed, with rules like `(none)` → null and `linkedin.com` → `linkedin`.

**To run directly in a client's BigQuery:**
1. Switch the target to `dbt-bigquery` and set `ga4_source=bigquery_export` plus the client's `ga4_project`/`ga4_dataset`.
2. In the BigQuery branch of staging, filter `_table_suffix` between the lookback dates for cost.
3. Map the client's email and paid connector tables (Fivetran, Supermetrics, etc.) to the same staging column contract in their own `stg_` models.
4. Replace the calendar seed with the client's campaign taxonomy.

Intermediate and mart SQL stays unchanged.

### 3b. Models and grain

| Layer | Model | Grain | Notes |
|---|---|---|---|
| staging (view) | `stg_ga4__events` | 1 event | Flattens params (`ga_session_id`, `page_location`, `value`). `session_key = user_pseudo_id \|\| ga_session_id`. Uses UTMs from `collected_traffic_source`, falling back to `session_traffic_source_last_click`. |
| staging | `stg_email__daily_campaign` | date × email campaign | sends, delivered, bounces, unique_opens, unique_clicks, unsubscribes, utm_* |
| staging | `stg_paid__daily_campaign` | date × platform × campaign × ad_group | impressions, clicks, spend, platform_conversions, utm_* |
| intermediate (incremental, delete+insert on `session_date`, lookback window) | `int_ga4__sessions` | 1 session | Landing page, source/medium/campaign normalized through the rules seed, channel_group, engaged flag, form_starts, form_submits, leads, lead_value |
| intermediate | `int_ga4__lead_touchpoints` | lead × prior session (same `user_pseudo_id`, within 30 days) | Feeds attribution |
| mart (dim) | `dim_digital_campaign` | campaign_key | From the seed |
| mart (fact) | **`fct_channel_daily`** | date × channel_group × campaign_key | **The channel-level fact.** spend, impressions, platform clicks, email sends/delivered/opens/clicks/unsubs, GA4 sessions/engaged sessions, leads and pipeline (last-click and linear). Built as a calendar spine × campaign, left-joined to each source on **(date, campaign_key)**, so a spend-with-no-sessions day still shows. |
| mart | `fct_lead_attribution` | lead × touchpoint | `last_click_credit`, `linear_credit` |
| mart | `digital_campaign_summary` | campaign_key (last 28 days and all-time) | CTR, CPC, CPA, pipeline ROAS, open rate, CTOR, click-to-visit, lead rate. This is the app's context source. |
| mart | `digital_data_freshness` | source | max data date and last loaded_at, for "data as of" |

**Join key:** `campaign_key = lower(trim(utm_campaign))` validated against the calendar seed, plus `date`. Source and medium map to `channel_group` through the rules seed.

**Metric definitions:**
- CTR = clicks / impressions
- CPC = spend / clicks
- CPA = spend / leads
- Pipeline ROAS = pipeline value / spend
- Open rate = unique opens / delivered
- CTOR = unique clicks / unique opens

These go in a new `knowledge/digital_metrics.md` with the caveats: Apple Mail privacy inflates opens, and pipeline is lead value, not revenue.

### 3c. Attribution

- **Last-click (GA4-style "last non-direct click"):** the lead's session source. If that is direct, use the user's most recent non-direct session within 30 days.
  - Pros: matches GA4 reports, easy to explain.
  - Cons: over-credits bottom-funnel channels (brand search, retargeting).
- **Linear multi-touch:** equal credit to every non-direct session of that `user_pseudo_id` in the 30-day window.
  - Pros: simplest fair alternative; one sentence explains it.
  - Cons: treats an awareness touch the same as the converting touch.
  - Position-based (40/20/40) is a possible later variant.
- **Shared limits of both** (stated in the prompt and docs):
  - `user_pseudo_id` is a cookie/device ID, so cross-device and consent-denied journeys break.
  - No view-through credit.
  - Platform-reported conversions differ from GA4, and both are shown side by side.
- **"Did email clickers convert on site?"** is answered at campaign level in v1 (your decision): ESP unique clicks → GA4 email sessions (click-to-visit) → leads and pipeline. The prompt states that this is an aggregate funnel, not person-level matching. Person-level linkage via a hashed user_id is in the backlog as a future idea and is not planned.

### 3d. New dbt tests

**Email:**
- `delivered <= sends`
- `bounces = sends - delivered`
- `unique_opens <= delivered`
- `unique_clicks <= unique_opens`
- `unsubscribes <= delivered`
- all counts ≥ 0 (`expression_is_true` / `accepted_range`)

**Paid:**
- `spend >= 0`
- `clicks <= impressions`
- `platform_conversions <= clicks`
- CPC between $0.20 and $50 (severity **warn**)

**GA4:**
- `session_key` not null; unique in `int_ga4__sessions`
- `event_name` relationships to `ga4_event_map` (warn, so new events surface without failing)
- leads only come from `generate_lead`

**Cross-source:**
- every email/paid `campaign_key` exists in the calendar seed (relationships, error)
- every GA4 session with paid/email medium has a calendar campaign (warn)
- GA4 email sessions / email unique clicks is between 0.5 and 1.05 (warn)
- GA4 paid sessions ≤ platform clicks × 1.05

**Grain:**
- `unique_combination_of_columns(date, channel_group, campaign_key)` on `fct_channel_daily`

**Attribution:**
- credits per lead sum to 1 for both models
- attributed leads = total leads
- last-click credit is 0 or 1

**Freshness:**
- `loaded_at_field: _loaded_at` on all three raw sources: warn after 26h, error after 50h
- singular test: max `event_date` ≥ current_date − 2

**Stop bad data reaching the app:**
- The data checks sit on **staging and intermediate models** (views and the session model). When one fails, `dbt build` skips every downstream mart, so the app's tables keep yesterday's good data.
- Mart-level tests are grain and sum checks only.
- The run log's "data as of" only advances on success.
- A full write-audit-publish (build to a candidate schema, then swap) is a stretch story.

---

## 4. Daily refresh

**Orchestration: use GitHub Actions** (`.github/workflows/daily_digital.yml`).
- It is already used here for the weekly load, its secrets are set up, and its run history is visible to reviewers.
- A Render cron is paid and ties data jobs to the app host, with weaker logs.
- Airflow is overkill for one daily DAG. Name it in the README as what you'd use at scale.

**Flow** (06:23 UTC, plus 2 backup slots, like the weekly workflow; date D = yesterday in the property timezone, America/Chicago):
1. `ga4synth publish` for D into your BigQuery dataset.
2. `extract_ga4` for D, D−1, D−2 (3-day lookback). This is idempotent and handles late or revised GA4 days. If `events_D` is missing, the job exits with a "waiting" status and a backup slot retries.
3. `digital_generation` for the same dates.
4. `dbt source freshness` → `dbt build --select +digital` (`--fail-fast`).
5. On success, write `ops.pipeline_runs` (run_id, data_date, status, rows per source, finished_at).

Any failed step stops the job.

**Concurrency and backfill:**
- The daily and weekly workflows share one `concurrency: neon-dbt` group so dbt builds never overlap.
- **Backfill:** `workflow_dispatch` inputs `start_date`/`end_date` loop over the same idempotent steps. The generator is deterministic, so a backfill reproduces the original data.

**Size on Neon:**
- **Estimate:** about 5–8k events/day at about 1 KB each with JSONB, roughly 6 MB/day or 180 MB/month for raw events. Sessions and marts are small.
- **Retention:** a step deletes `raw_ga4.events` older than 45 days. Sessions and marts keep full history, because the session model is incremental.
- **If space is still tight:** lower `new_visitors_per_day` to 250 in the generator config.

**Limits and cost (verify current pricing in Sprint 1):**

| Service | Limit that matters | Expected use | Monthly cost |
|---|---|---|---|
| BigQuery free tier (billing enabled, so not the sandbox) | 10 GB storage and 1 TB queries free each month; no forced table expiry; DML allowed | <0.5 GB, <1 GB scanned | $0 expected; a $5 budget alert is set as a guard |
| Neon (current plan) | Branch logical size limit 1 GB (checked: project `ai_analytics_app`, database currently 112 MB) | ~0.3 GB added at steady state with retention; daily job about 5 min of compute | $0 extra |
| GitHub Actions | Free and unlimited on public repos (this repo is public); schedules pause after 60 days without repo activity | ~5–8 min/day ≈ 200 min/month | $0 |
| Render | Existing Chainlit starter service | unchanged | unchanged (~$7) |
| OpenAI | Only the app; slightly larger context in digital mode | small increase | ~cents to a few $ |

**Secrets:**
- In GitHub repo secrets:
  - `DB_*` for the owner role (dbt), plus `PIPELINE_DB_USER/PASSWORD` (loader role).
- **Google Cloud is keyless, through Workload Identity Federation** (the org blocks key creation; see Appendix A).
  - Repository *variables* hold `GCP_PROJECT`, `GA4_DATASET`, `GCP_WIF_PROVIDER` and `GCP_SERVICE_ACCOUNT`. None of them are secrets.
  - The service account `ga4-pipeline` has BigQuery Job User plus Data Editor on **one** dataset.
  - Only workflows from this repo can use it, enforced by the provider's attribute condition.
- OpenAI is not needed in the pipeline. App secrets stay in Render and `.env`.

**Alerts:**
- GitHub emails on failure by default.
- An `if: failure()` step also opens or comments on a GitHub issue labelled `pipeline-failure` (REST, `GITHUB_TOKEN`), so failures are visible on the board.

**"Data as of" in the app:**
- New `app/sql/data_freshness.sql` reads `digital_data_freshness` and `ops.pipeline_runs`.
- `get_data_freshness()` in `data_loader.py` uses the same cache as the campaign data.
- Each UI shows one line, for example: "Digital data through Nov 29, 2026 · refreshed 06:31 UTC". CRM mode shows "Latest campaign loaded …".
- CSV mode shows "Demo snapshot (static)".

---

## 5. AI layer changes

- **Mode:** a new app-level `business_mode` ("crm_campaigns" | "digital").
  - Chainlit: a "Digital marketing (B2B demo)" chat profile at the top of the profile list.
  - Streamlit: a sidebar radio above the campaign selectbox.
  - It is passed into `process_analyst_question`.
- **Router** (`app/config/router.py`): new `context_type="digital"` with analysis types `channel`, `campaign`, `attribution`, `email_funnel`, `freshness`.
  - In digital mode, all questions route here. Knowledge questions still go to RAG, and executive summary uses a digital summary.
  - In CRM mode, unambiguous digital terms (GA4, sessions, ROAS, CPC, CTR, pipeline, attribution, last-click) return a short "switch to Digital mode" hint instead of a wrong answer.
  - Cases go in `tests/test_router.py`.
- **Data:** `get_digital_data()` → `DigitalData(channel_daily, campaign_summary, attribution_summary, freshness)`, using new `app/sql/digital_*.sql` files and the same cache.
  - Demo CSVs go in `data/demo/digital_*.csv`.
  - Extend `test_demo_csv_columns_match_dbt_marts`.
- **Context:** `app/ai/digital_context_builder.py` covers the last 28 days by default. It builds:
  - a channel table and a campaign table
  - last-click vs. linear side by side
  - an email funnel
  - the freshness line
- **Pre-computed rankings:** `app/ai/digital_signals.py` mirrors `insight_signals.py`: best and worst pipeline per $ by channel under each model, best CPA, biggest last-click/linear disagreement, and email click-to-visit.
- **Prompts:**
  - `prompts/digital_analyst_guidelines.md`: a schema dictionary block, metric definitions, attribution caveats, "say which model you used", and "synthetic demo data" disclosure.
  - `prompts/digital_executive_summary.md`.
- **Example questions** for digital mode:
  - "Which channel drove the most pipeline per dollar?"
  - "Did email clickers convert on site?"
  - "How does LinkedIn look under last-click vs. linear?"
  - "What's our CPA trend for paid search over the last 4 weeks?"
  - "Which campaign is wasting spend?"
- **RAG:** add `knowledge/digital_metrics.md`, `knowledge/attribution.md`, `knowledge/ga4_data.md`, then rerun `python -m app.utils.knowledge_ingestion`.
- **Customer text-to-SQL is unchanged** and stays scoped to `customer_analytic_layer`. Digital tables are not exposed to model-written SQL, which keeps the security surface the same.

## 6. UI changes (both, kept thin)

- **Chainlit:** the digital profile; a welcome message and example-question actions per mode (`chainlit_support.py`); the freshness line in the welcome message and under the answer label.
- **Streamlit:** the mode radio; `st.caption` with the freshness line; per-mode example list; Refresh Data also clears the digital cache.
- **Optional (Sprint 4):** one chart, a "pipeline per $ by channel" bar in `app/visualization/chart_dispatcher.py`.

---

## 7. Backlog: epics, sprints and stories (to review before anything is created)

Effort: S ≤ ½ day, M = 1–2 days, L = 3–4 days. Each story is one issue with checkbox acceptance criteria (ACs).

**Sprint 1: one static day, raw → marts** (smallest end-to-end data slice)
1. *epic:ga4-ingestion*, **M**. As the analyst, I want the lead-gen generator running with my campaigns, so GA4 UTMs match my email and paid data.
   - ACs: config committed; one day loaded to BigQuery; `utm_campaign` values in `events_D` match the calendar seed (pytest); daily row count and size recorded in the README; lead-value option chosen (generator-native vs team_size seed) and the `team_size` coverage on leads recorded.
2. *epic:data-model*, **S**. As the analyst, I want a campaign calendar seed and UTM/event mapping seeds, so no rules are hard-coded.
   - ACs: 4 seeds load (calendar, event map, UTM rules, `lead_value_tiers`); `dbt seed` passes; pytest checks seed against generator YAML; test that tiers don't overlap and every value is > 0.
3. *epic:ga4-ingestion*, **M**. As the analyst, I want one GA4 day extracted from BigQuery into `raw_ga4.events` idempotently.
   - ACs: reconciliation count matches; a rerun leaves the row count unchanged; `pipeline_loader` role created.
4. *epic:email-paid*, **M**. As the analyst, I want that day's email and paid data generated consistently with GA4.
   - ACs: rows exist for every active calendar campaign; email and paid staging tests pass; a rerun is idempotent.
5. *epic:data-model*, **L**. As the analyst, I want staging, `int_ga4__sessions` and `fct_channel_daily` built and tested on Neon.
   - ACs: all section 3d tests (except attribution) pass; the grain test passes; spend in the fact equals spend in raw (singular test).
   - **Flag for your review:** session/UTM logic and the fact join.

**Sprint 2: the app answers on that day**
6. *epic:ai-layer*, **M**. `digital_campaign_summary` + `digital_data_freshness` marts, `get_digital_data()`, and demo CSVs.
   - ACs: column-match test extended; data loader tests pass in CSV mode.
7. *epic:ai-layer*, **L**. Digital router route, context builder, signals, prompts and RAG docs.
   - ACs: router tests for 10+ digital questions; context tests; "pipeline per dollar" answered correctly from demo CSVs.
8. *epic:ai-layer*, **M**. Digital mode, example questions and "data as of" in both UIs.
   - ACs: `test_chainlit_support` cases added; manual check of both UIs.

**Sprint 3: daily automation**
9. *epic:daily-refresh*, **M**. As the demo owner, I want a daily GitHub Actions workflow that stops on any failure, so bad data never reaches the app.
   - ACs: a scheduled run is green; a deliberately broken row fails the job and leaves marts unchanged (row-count check).
10. *epic:daily-refresh*, **M**. 3-day lookback, missing-day "waiting" status, backfill inputs, and the `ops.pipeline_runs` log.
    - ACs: a 7-day backfill gives the same counts as two runs; a missing day exits cleanly.
11. *epic:daily-refresh*, **S**. Failure alert issue, least-privilege secrets, and documented secret setup.
    - ACs: Workload Identity Federation pool, provider and service-account binding created (Appendix A step 9); the workflow authenticates with no stored key; a run from a fork or another repo cannot obtain a token; a forced failure opens or comments on the `pipeline-failure` issue; the monthly keepalive step re-enables the workflow (checked with a manual dispatch); no secret or row data appears in a sample run log.
12. *epic:daily-refresh*, **S**. 45-day raw retention plus a size check step.
    - ACs: the step logs table sizes; the database stays under 0.4 GB.

**Sprint 4: attribution**
13. *epic:attribution*, **M**. Last non-direct click lead attribution.
    - ACs: credit-sum tests pass; matches GA4-style session source on a hand-checked sample of 10 leads.
    - **Flag for your review.**
14. *epic:attribution*, **M**. Linear multi-touch plus the comparison in `fct_channel_daily` and summary.
    - ACs: credit-sum and total-leads tests pass.
    - **Flag for your review.**
15. *epic:ai-layer*, **M**. Attribution context, `attribution.md` doc, model-comparison answers and the optional chart.
    - ACs: an attribution question names the model and its caveat (prompt test).

**Sprint 5 (optional): portability proof and portfolio polish**
16. *epic:data-model*, **M**. Run staging and intermediate on a BigQuery target against the generator dataset.
    - ACs: `dbt build --target bigquery --select digital` is green; the row counts match Neon.
17. *epic:data-model*, **S**. README/ARCHITECTURE section with a pipeline diagram and the "swap to a client export" guide.

**Total:** about 4 sprints of part-time work, roughly 15–20 working days.

**Working rules, run from a local Claude Code session:**
- Board columns: Backlog, Ready, In Progress, In Review, Done.
- One branch per issue; commits reference `#N`; the PR closes the issue; status moves on the board.
- SQL, join and attribution PRs are flagged for your review.
- A sprint-end summary covers what was done, what slipped and what changed in the plan.

---

## 8. Risks and open questions

1. **Generator details still unverified** (Sprint 1 spike):
   - whether `mixer.yaml` campaigns accept start and end dates
   - which field carries the UTMs (`collected_traffic_source` vs `session_traffic_source_last_click`)
   - the actual daily volume
   - whether returning visitors give enough multi-session paths for multi-touch to differ from last-click
2. **Resolved: lead value varies.** It uses generator config if supported, otherwise the `lead_value_tiers` seed by team_size (§1a). Remaining risk: the generator may not emit `team_size` for enough converting visitors. The spike checks coverage, and if it is under ~30%, the lead_source tiers are used instead.
3. **Resolved: the campaign-level email funnel is enough for v1.**
4. **Checked 2026-11-30: logical replication.** The Neon project `ai_analytics_app` has publication `fivetran_pub` with `FOR ALL TABLES` (insert/update/delete), so **every new table is published automatically**. Postgres then rejects UPDATE/DELETE on any table without a replica identity. Required:
   - **Raw tables** (`raw_ga4.events`, `raw_digital.*`, `ops.pipeline_runs`): a primary key (planned). That covers the idempotent delete+insert and the 45-day retention delete.
   - **dbt incremental models with delete+insert** (`int_ga4__sessions`, and any later incremental model): reuse the existing pattern in `models/marts/customer_analytic_layer.sql`, a `pre_hook`/`post_hook` that runs `alter table {{ this }} replica identity full` on Postgres. Put it in a small macro so each model doesn't copy it.
   - **Table and view materializations** need nothing.
   - **Fivetran is no longer used (confirmed 2026-11-30).** Dropping `fivetran_pub` would remove this constraint for the whole repo, including the weekly generator's insert-only workaround. It is **not dropped yet**. That needs your explicit go-ahead, and first a check that no replication slot still uses it (`select slot_name, active from pg_replication_slots`).
   - **Keep the primary keys and hooks either way.** They cost nothing, and they keep the models safe on any Postgres that has a publication.
5. **dbt mart tables are rebuilt before their own tests run.** The design puts data checks upstream; full write-audit-publish is a stretch.
6. **Resolved: billing is enabled, so this is the free tier, not the sandbox.** There is no forced 60-day expiry. The dataset uses a 90-day default table expiration to keep storage small; Neon holds history and regeneration is deterministic. A $5 budget alert warns about any unexpected spend. Budgets alert but don't cap spending.
7. **Neon free storage (0.5 GB):** retention plus volume tuning should hold. If you'd rather keep all raw events, budget for a paid Neon tier.
8. **Resolved: the repo is public.** GitHub Actions minutes are free, which keeps the monthly cost at $0 plus the existing Render service. Being public also brings three consequences that the plan covers:
   - **GitHub turns off scheduled workflows in public repos after 60 days with no repository activity.** A data-only pipeline doesn't commit, so it could quietly stop. Mitigation (story 11):
     - Add a monthly keepalive step that re-enables the workflow through the REST API (`PUT /repos/{owner}/{repo}/actions/workflows/{id}/enable`, using `GITHUB_TOKEN` with `actions: write`).
     - The "data as of" line in the app makes a stall visible within a day.
   - **Workflow logs and alert issues are public.** Scripts log only counts and dates, never connection strings or row samples. Secrets come only from repo secrets, which GitHub masks in logs. Alert issues contain only the failed step name and a link to the run.
   - **Pull requests from forks never receive secrets.** The daily workflow runs only on `schedule` and `workflow_dispatch`, never on `pull_request`.
9. **Weekly and daily dbt builds overlap:** shared concurrency group (planned).
10. **Timezones:** GA4 dates are in the property's timezone (Chicago) and the job runs in UTC. D = yesterday in Chicago.

## Appendix A: Google Cloud setup (web console, before Sprint 1 story 1)

1. **Project.** In console.cloud.google.com, open the project picker, choose **New project**, name it (for example `clarimotive-ga4-demo`) and note the generated **Project ID**. Then link it to your billing account: **Billing → Link a billing account**.
2. **BigQuery API.** In **APIs & Services → Library**, search "BigQuery API" and check that it shows **Enabled**. New projects usually have it on.
3. **Budget alert.** In **Billing → Budgets & alerts → Create budget**:
   - scope: this project only
   - amount: $5
   - alert thresholds: 50%, 90% and 100%, emailed to you
4. **Dataset.** In **BigQuery Studio**, open the ⋮ menu next to the project ID and choose **Create dataset**:
   - ID: `ga4_synth`
   - location: **Multi-region US**
   - default table expiration: **enabled, 90 days**

   The generator never creates the dataset itself.
5. **Service account.** In **IAM & Admin → Service accounts → Create service account**:
   - name: `ga4-pipeline`
   - project role: **BigQuery Job User** only
   - then **Done**
6. **Dataset-only write access.** In BigQuery, open `ga4_synth` and choose **Sharing → Permissions → Add principal**. Enter the service account email (`ga4-pipeline@<project-id>.iam.gserviceaccount.com`) with the role **BigQuery Data Editor**. This scope is narrower than a project-wide grant.
7. **No key file (decided).** The organization enforces `iam.managed.disableServiceAccountKeyCreation` (Secure by Default), so the pipeline is **keyless**. You act as the service account through impersonation:
   - **Enable the API:** in **APIs & Services → Library**, enable **IAM Service Account Credentials API**.
   - **Let yourself impersonate:** in **IAM & Admin → Service accounts → ga4-pipeline → Permissions → Grant access**, add your own Google account with the role **Service Account Token Creator**.
8. **Local login and smoke test** (Git Bash; install the SDK once with `winget install Google.CloudSDK`, then restart PyCharm):
   ```bash
   gcloud auth login
   gcloud config set project <project-id>
   gcloud auth application-default login --impersonate-service-account=ga4-pipeline@<project-id>.iam.gserviceaccount.com
   pip install google-cloud-bigquery
   python -c "from google.cloud import bigquery as b; c=b.Client(project='<project-id>'); print(c.get_dataset('ga4_synth').full_dataset_id); print(list(c.query('select 1 as ok').result()))"
   ```
   - Expected output: `<project-id>:ga4_synth`, then a row containing 1.
   - `ga4synth` and the extract script use these same Application Default Credentials, so nothing else changes locally.
   - Do not set `GOOGLE_APPLICATION_CREDENTIALS`.
9. **GitHub Actions: Workload Identity Federation** (done in Sprint 3, story 11). GitHub's OIDC token is exchanged for short-lived Google credentials, so there is no stored key.
   - **Pool:** in **IAM & Admin → Workload Identity Federation → Create pool**, create pool `github` with an OIDC provider `github-actions`.
     - Issuer: `https://token.actions.githubusercontent.com`.
     - Attribute mapping: `google.subject=assertion.sub` and `attribute.repository=assertion.repository`.
     - Attribute condition: `assertion.repository == 'drekicks/marketing_analytics'`.
   - **Service account access:** on `ga4-pipeline`, grant **Workload Identity User** to `principalSet://iam.googleapis.com/projects/<project-number>/locations/global/workloadIdentityPools/github/attribute.repository/drekicks/marketing_analytics`.
   - **Workflow:** set `permissions: id-token: write` and `contents: read`, then add the step `google-github-actions/auth@v2` with `workload_identity_provider` and `service_account`.
10. **Record for later:**
    - Project ID
    - project number
    - dataset `ga4_synth`
    - the service account email
    - the WIF provider resource name (`projects/<number>/locations/global/workloadIdentityPools/github/providers/github-actions`)

    None of these are secrets. They go in GitHub **repository variables**, not secrets.

## 9. Verification (per sprint)

- **Sprint 1:**
  - `python -m tools.digital.extract_ga4 --date D` run twice gives the same row count.
  - `dbt seed && dbt build --target neon --select +digital` is green.
  - Spot-check SQL: spend reconciles raw → fact; email funnel is monotonic.
- **Sprint 2:**
  - `pytest` passes, CSV mode, no network.
  - `chainlit run chainlit_app.py` and `streamlit run streamlit_app.py`: ask the five example questions; confirm the freshness line.
- **Sprint 3:**
  - `workflow_dispatch` with a 3-day backfill succeeds.
  - Inject a bad email row (opens > delivered) and confirm the job fails, marts are unchanged and an alert issue appears.
- **Sprint 4:**
  - Credit-sum tests pass.
  - Hand-trace 10 leads' journeys against both models.
