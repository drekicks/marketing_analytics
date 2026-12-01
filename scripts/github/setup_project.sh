#!/usr/bin/env bash
# Create the GitHub Project board, labels, sprint milestones and story issues for
# the digital data expansion (PLANS/digital-data-expansion.md, section 7).
#
# Run locally from the repo root, after:
#   gh auth refresh -s project
#
#   DRY_RUN=1 bash scripts/github/setup_project.sh   # print what would be created
#   bash scripts/github/setup_project.sh             # create it
#
# Safe to re-run: labels are upserted, and milestones, the project and issues are
# reused when one with the same title already exists.
#
# Needs gh >= 2.40 and jq. Works with macOS's bash 3.2.
#
# One manual step remains: GitHub has no API for project views, so open the
# project once and add a "Board" view grouped by Status (the script prints the URL).

set -euo pipefail

OWNER="${OWNER:-drekicks}"
REPO="${REPO:-drekicks/marketing_analytics}"
PROJECT_TITLE="${PROJECT_TITLE:-Digital Data Expansion}"
DRY_RUN="${DRY_RUN:-0}"
PLAN_LINK="PLANS/digital-data-expansion.md"
PLAN_REF="${PLAN_REF:-main}"   # branch the plan lives on when issues are created

# ---------------------------------------------------------------- helpers

die() { echo "ERROR: $*" >&2; exit 1; }
log() { echo "==> $*"; }

preflight() {
  command -v gh >/dev/null || die "gh is not installed."
  command -v jq >/dev/null || die "jq is not installed."
  [ "$DRY_RUN" = "1" ] && return 0
  gh auth status >/dev/null 2>&1 || die "gh is not logged in. Run: gh auth login"
  if ! gh auth status 2>&1 | grep -q "'project'"; then
    die "gh token lacks the 'project' scope. Run: gh auth refresh -s project"
  fi
  gh api "repos/$REPO" --jq .full_name >/dev/null || die "Cannot read $REPO."
}

# ---------------------------------------------------------------- labels

ensure_label() {  # name color description
  if [ "$DRY_RUN" = "1" ]; then echo "  label: $1"; return; fi
  gh label create "$1" --repo "$REPO" --color "$2" --description "$3" --force >/dev/null
  echo "  label: $1"
}

create_labels() {
  log "Labels"
  ensure_label "epic:ga4-ingestion"   "1D76DB" "GA4 generator, BigQuery extract, raw_ga4 load"
  ensure_label "epic:email-paid"      "0E8A16" "Synthetic email and paid search/social data"
  ensure_label "epic:data-model"      "5319E7" "dbt seeds, staging, intermediate and marts"
  ensure_label "epic:attribution"     "B60205" "Last-click and linear multi-touch attribution"
  ensure_label "epic:ai-layer"        "FBCA04" "Router, context, prompts, RAG docs and UIs"
  ensure_label "epic:daily-refresh"   "006B75" "Daily GitHub Actions pipeline, alerts, retention"
  ensure_label "size:S"               "C2E0C6" "Up to half a day"
  ensure_label "size:M"               "FEF2C0" "1-2 days"
  ensure_label "size:L"               "F9D0C4" "3-4 days"
  ensure_label "needs-sql-review"     "D93F0B" "SQL, join or attribution logic: owner reviews before merge"
  ensure_label "pipeline-failure"     "E11D21" "Opened automatically when the daily pipeline fails"
}

# ---------------------------------------------------------------- milestones

ensure_milestone() {  # title description
  if [ "$DRY_RUN" = "1" ]; then echo "  milestone: $1"; return; fi
  local existing
  existing=$(gh api "repos/$REPO/milestones?state=all&per_page=100" \
    --jq ".[] | select(.title == \"$1\") | .number")
  if [ -z "$existing" ]; then
    gh api "repos/$REPO/milestones" -f title="$1" -f description="$2" >/dev/null
    echo "  milestone: $1 (created)"
  else
    echo "  milestone: $1 (exists)"
  fi
}

create_milestones() {
  log "Milestones"
  ensure_milestone "Sprint 1" "One static day, raw -> marts"
  ensure_milestone "Sprint 2" "The app answers on that day"
  ensure_milestone "Sprint 3" "Daily automation"
  ensure_milestone "Sprint 4" "Attribution"
  ensure_milestone "Sprint 5" "Optional: portability proof and portfolio polish"
}

# ---------------------------------------------------------------- project

PROJECT_NUMBER=""
PROJECT_ID=""
PROJECT_URL=""
STATUS_FIELD_ID=""
STATUS_OPTIONS_JSON=""

ensure_project() {
  log "Project: $PROJECT_TITLE"
  if [ "$DRY_RUN" = "1" ]; then
    echo "  would create project, link it to $REPO, and set Status options:"
    echo "  Backlog, Ready, In Progress, In Review, Done"
    return
  fi

  local found
  found=$(gh project list --owner "$OWNER" --limit 100 --format json \
    --jq ".projects[] | select(.title == \"$PROJECT_TITLE\") | \"\(.number) \(.id) \(.url)\"" | head -n 1)
  if [ -z "$found" ]; then
    found=$(gh project create --owner "$OWNER" --title "$PROJECT_TITLE" --format json \
      --jq '"\(.number) \(.id) \(.url)"')
    echo "  created"
  else
    echo "  exists"
  fi
  PROJECT_NUMBER=$(echo "$found" | cut -d' ' -f1)
  PROJECT_ID=$(echo "$found" | cut -d' ' -f2)
  PROJECT_URL=$(echo "$found" | cut -d' ' -f3)

  # Linking shows the project on the repo's Projects tab. Already-linked is fine.
  gh project link "$PROJECT_NUMBER" --owner "$OWNER" --repo "$REPO" >/dev/null 2>&1 || true

  configure_status_field
}

configure_status_field() {
  local fields wanted current
  fields=$(gh project field-list "$PROJECT_NUMBER" --owner "$OWNER" --format json)
  STATUS_FIELD_ID=$(echo "$fields" | jq -r '.fields[] | select(.name == "Status") | .id' | tr -d '\r')
  [ -n "$STATUS_FIELD_ID" ] || die "Project has no Status field."

  wanted="Backlog|Ready|In Progress|In Review|Done"
  current=$(echo "$fields" | jq -r '[.fields[] | select(.name == "Status") | .options[].name] | join("|")' | tr -d '\r')

  if [ "$current" != "$wanted" ]; then
    # The built-in Status field starts as Todo / In Progress / Done. Replacing the
    # options is only safe on a new board: items on removed options lose their status.
    # shellcheck disable=SC2016
    gh api graphql -f fieldId="$STATUS_FIELD_ID" -f query='
      mutation($fieldId: ID!) {
        updateProjectV2Field(input: {
          fieldId: $fieldId
          singleSelectOptions: [
            {name: "Backlog",     color: GRAY,   description: "Not yet ready to start"}
            {name: "Ready",       color: BLUE,   description: "Refined and ready for the sprint"}
            {name: "In Progress", color: YELLOW, description: "Branch open, work underway"}
            {name: "In Review",   color: PURPLE, description: "PR open, waiting for review"}
            {name: "Done",        color: GREEN,  description: "Merged and acceptance criteria met"}
          ]
        }) { projectV2Field { ... on ProjectV2SingleSelectField { id } } }
      }' >/dev/null
    echo "  Status options set: ${wanted//|/, }"
    fields=$(gh project field-list "$PROJECT_NUMBER" --owner "$OWNER" --format json)
  else
    echo "  Status options already set"
  fi
  STATUS_OPTIONS_JSON=$(echo "$fields" | jq -c '[.fields[] | select(.name == "Status") | .options[]]' | tr -d '\r')
}

status_option_id() {  # option name
  echo "$STATUS_OPTIONS_JSON" | jq -r ".[] | select(.name == \"$1\") | .id" | tr -d '\r'
}

# ---------------------------------------------------------------- issues

# Usage: create_story "title" "milestone" "label1,label2" "status" <<'EOF'
#        body markdown
#        EOF
create_story() {
  local title="$1" milestone="$2" labels="$3" status="$4" body
  body="$(cat)

---
Plan: [\`$PLAN_LINK\`](https://github.com/$REPO/blob/$PLAN_REF/$PLAN_LINK)"

  if [ "$DRY_RUN" = "1" ]; then
    echo "  [$milestone] [$status] $title  ($labels)"
    return
  fi

  local url
  url=$(gh issue list --repo "$REPO" --state all --limit 200 --search "in:title \"$title\"" \
    --json title,url --jq ".[] | select(.title == \"$title\") | .url" | head -n 1)

  if [ -z "$url" ]; then
    local label_args=() IFS=','
    for l in $labels; do label_args+=(--label "$l"); done
    unset IFS
    url=$(printf '%s\n' "$body" | gh issue create --repo "$REPO" --title "$title" \
      --milestone "$milestone" "${label_args[@]}" --body-file -)
    echo "  created: $url"
  else
    echo "  exists:  $url"
  fi

  local item_id option_id
  item_id=$(gh project item-add "$PROJECT_NUMBER" --owner "$OWNER" --url "$url" --format json --jq .id)
  option_id=$(status_option_id "$status")
  [ -n "$option_id" ] || die "No Status option named '$status'."
  gh project item-edit --id "$item_id" --project-id "$PROJECT_ID" \
    --field-id "$STATUS_FIELD_ID" --single-select-option-id "$option_id" >/dev/null
}

create_stories() {
  log "Stories"

  # ------------------------------------------------------------ Sprint 1
  create_story "Run the GA4 lead-gen generator with my own campaigns" \
    "Sprint 1" "epic:ga4-ingestion,size:M" "Ready" <<'EOF'
**As the** analyst, **I want** the Superform GA4 lead-generation generator running with my own campaign calendar, **so that** GA4 UTM values match my email and paid data.

### Acceptance criteria
- [ ] `ga4synth` installed as a pinned tool (not vendored; code is GPL-3.0, data is CC0)
- [ ] Edited `property.yaml` / `mixer.yaml` committed under `tools/digital/ga4_config/`
- [ ] One day (`events_YYYYMMDD`) loaded to my BigQuery dataset
- [ ] pytest: distinct `utm_campaign` values in the generated day match `digital_campaign_calendar.csv`
- [ ] Daily row count and table size recorded in the README
- [ ] Confirmed which field carries UTMs (`collected_traffic_source` vs `session_traffic_source_last_click`)
- [ ] Lead-value option chosen (generator-native vs `team_size` seed) and `team_size` coverage on leads recorded
- [ ] Noted whether campaigns accept start/end dates and how many visitors have 2+ sessions

**Effort:** M
EOF

  create_story "Add campaign calendar, event map, UTM rules and lead value seeds" \
    "Sprint 1" "epic:data-model,size:S" "Ready" <<'EOF'
**As the** analyst, **I want** the campaign calendar, GA4 event map, UTM cleanup rules and lead value tiers in dbt seeds, **so that** no business rules are hard-coded in SQL.

### Acceptance criteria
- [ ] `digital_campaign_calendar.csv`, `ga4_event_map.csv`, `utm_channel_rules.csv`, `lead_value_tiers.csv` added
- [ ] `dbt seed --target neon` passes
- [ ] pytest: generator YAML campaigns == calendar seed campaigns
- [ ] dbt test: lead value tiers do not overlap and every value is > 0
- [ ] `packages.yml` with `dbt_utils` added; `dbt deps` works

**Effort:** S
EOF

  create_story "Extract one GA4 day from BigQuery into raw_ga4.events" \
    "Sprint 1" "epic:ga4-ingestion,size:M" "Ready" <<'EOF'
**As the** analyst, **I want** one GA4 day extracted from BigQuery into Neon `raw_ga4.events` idempotently, **so that** dbt can model it and reruns never duplicate data.

### Acceptance criteria
- [ ] `python -m tools.digital.extract_ga4 --date YYYY-MM-DD` loads one day (event_params kept as JSON; no UNNEST in the extract)
- [ ] Delete-then-insert by `event_date` in one transaction; a rerun leaves the row count unchanged
- [ ] Reconciliation: BigQuery `count(*)` == Neon row count for the day, else non-zero exit
- [ ] `raw_ga4.events` has a primary key and an `event_date` index
- [ ] Checked Neon logical replication publication scope before creating tables
- [ ] `pipeline_loader` role created with INSERT/DELETE/SELECT on `raw_ga4` and `raw_digital` only

**Effort:** M
EOF

  create_story "Generate that day's email and paid data consistent with GA4" \
    "Sprint 1" "epic:email-paid,size:M" "Ready" <<'EOF'
**As the** analyst, **I want** synthetic email and paid search/social data for the same day, driven by the campaign calendar and the GA4 sessions already loaded, **so that** the three sources reconcile.

### Acceptance criteria
- [ ] `python -m tools.synthetic_data_creation.digital_generation --date YYYY-MM-DD` writes `raw_digital.email_daily` and `raw_digital.paid_daily`
- [ ] Email: sends, delivered, bounces, unique opens, unique clicks, unsubscribes
- [ ] Paid: impressions, clicks, spend, platform conversions (by platform, campaign, ad group)
- [ ] A row for every calendar campaign active that day (row-count check)
- [ ] Rerun is idempotent (same row count and totals)
- [ ] Unit tests for the generator's invariants (opens <= delivered, clicks <= impressions, spend >= 0)

**Effort:** M
EOF

  create_story "Build and test digital staging, sessions and fct_channel_daily" \
    "Sprint 1" "epic:data-model,size:L,needs-sql-review" "Ready" <<'EOF'
**As the** analyst, **I want** source-agnostic staging models, `int_ga4__sessions` and the channel-level fact `fct_channel_daily`, **so that** GA4, email and paid can be compared on (date, campaign).

### Acceptance criteria
- [ ] `ga4_param()` macro via `adapter.dispatch` (postgres + bigquery); only staging uses it
- [ ] dbt vars: `ga4_source`, `ga4_project`, `ga4_dataset`, `ga4_lookback_days`, `attribution_lookback_days`, `ga4_start_date`
- [ ] `stg_ga4__events`, `stg_email__daily_campaign`, `stg_paid__daily_campaign`, `int_ga4__sessions` (incremental, lookback), `dim_digital_campaign`, `fct_channel_daily`
- [ ] Email tests: delivered <= sends, bounces = sends - delivered, opens <= delivered, clicks <= opens, unsubscribes <= delivered, counts >= 0
- [ ] Paid tests: spend >= 0, clicks <= impressions, conversions <= clicks, CPC range (warn)
- [ ] GA4 tests: session_key not null/unique, event_name in event map (warn), leads only from generate_lead
- [ ] Cross-source tests: campaign keys exist in calendar; email/paid sessions vs clicks ratios (warn)
- [ ] Grain test: unique (date, channel_group, campaign_key) on `fct_channel_daily`
- [ ] Singular test: spend in fact == spend in raw
- [ ] Source freshness config on the three raw sources (warn 26h, error 50h)
- [ ] `dbt build --target neon --select +digital` is green
- [ ] **Owner review** of session/UTM logic and the fact join before merge

**Effort:** L
EOF

  # ------------------------------------------------------------ Sprint 2
  create_story "Add digital summary and freshness marts plus app data loader" \
    "Sprint 2" "epic:ai-layer,size:M,needs-sql-review" "Backlog" <<'EOF'
**As a** marketing manager using the assistant, **I want** campaign-level digital KPIs and a data-freshness table available to the app, **so that** answers come from tested marts.

### Acceptance criteria
- [ ] `digital_campaign_summary` (CTR, CPC, CPA, pipeline ROAS, open rate, CTOR, click-to-visit, lead rate) and `digital_data_freshness` marts, with tests
- [ ] `app/sql/digital_*.sql` + `get_digital_data()` -> `DigitalData(...)`, same cache as `get_campaign_data()`
- [ ] Demo CSVs in `data/demo/digital_*.csv`
- [ ] `test_demo_csv_columns_match_dbt_marts` covers the digital marts
- [ ] Data loader tests pass in CSV mode (`pytest`)

**Effort:** M
EOF

  create_story "Route and answer digital questions in the AI layer" \
    "Sprint 2" "epic:ai-layer,size:L" "Backlog" <<'EOF'
**As a** marketing manager, **I want** to ask questions like "Which channel drove the most pipeline per dollar?" and "Did email clickers convert on site?", **so that** the assistant answers like a real marketing analyst.

### Acceptance criteria
- [ ] `business_mode` ("crm_campaigns" | "digital") passed into `process_analyst_question`
- [ ] Router: `context_type="digital"`; CRM mode returns a "switch to Digital mode" hint for unambiguous digital terms
- [ ] `tests/test_router.py`: 10+ digital question cases
- [ ] `digital_context_builder.py` and `digital_signals.py` with unit tests
- [ ] `prompts/digital_analyst_guidelines.md` and `prompts/digital_executive_summary.md` (synthetic-data disclosure, metric definitions, aggregate email funnel caveat)
- [ ] RAG docs: `knowledge/digital_metrics.md`, `knowledge/ga4_data.md`; ingestion re-run
- [ ] "Pipeline per dollar" answer matches a hand calculation from the demo CSVs
- [ ] Customer text-to-SQL scope unchanged (`customer_analytic_layer` only)

**Effort:** L
EOF

  create_story "Show digital mode, example questions and data as of in both UIs" \
    "Sprint 2" "epic:ai-layer,size:M" "Backlog" <<'EOF'
**As a** demo viewer, **I want** to switch to the digital demo client, see example questions, and see how fresh the data is, **so that** I trust what the assistant tells me.

### Acceptance criteria
- [ ] Chainlit: "Digital marketing (B2B demo)" chat profile, per-mode welcome text and example questions
- [ ] Streamlit: mode radio above the campaign selector, per-mode example list
- [ ] Both UIs show "Digital data through <date> · refreshed <time> UTC" (CSV mode: "Demo snapshot (static)")
- [ ] Refresh Data also clears the digital cache
- [ ] `tests/test_chainlit_support.py` cases added
- [ ] Manual check of both UIs with the five example questions

**Effort:** M
EOF

  # ------------------------------------------------------------ Sprint 3
  create_story "Daily GitHub Actions pipeline that stops on any failure" \
    "Sprint 3" "epic:daily-refresh,size:M" "Backlog" <<'EOF'
**As the** demo owner, **I want** a daily workflow that generates, extracts, loads and builds with tests, stopping on any failure, **so that** bad data never reaches the app.

### Acceptance criteria
- [ ] `.github/workflows/daily_digital.yml`: schedule (06:23 UTC + 2 backup slots) and `workflow_dispatch` only (never `pull_request`)
- [ ] Steps: ga4synth publish -> extract_ga4 -> digital_generation -> `dbt source freshness` -> `dbt build --select +digital --fail-fast`
- [ ] Shares the `neon-dbt` concurrency group with the weekly workflow
- [ ] A scheduled run is green
- [ ] A deliberately broken row (opens > delivered) fails the job and leaves mart row counts unchanged

**Effort:** M
EOF

  create_story "Lookback, missing-day handling, backfill and run log" \
    "Sprint 3" "epic:daily-refresh,size:M" "Backlog" <<'EOF'
**As the** demo owner, **I want** the pipeline to reload the last 3 days, wait cleanly for missing days, and backfill a date range, **so that** late data and outages self-heal.

### Acceptance criteria
- [ ] Each run reprocesses D, D-1, D-2 idempotently (D = yesterday in America/Chicago)
- [ ] Missing `events_D` exits with a "waiting" status, not a failure; a backup slot retries
- [ ] `workflow_dispatch` inputs `start_date` / `end_date` loop over the same steps
- [ ] `ops.pipeline_runs` row written on success (run_id, data_date, status, rows per source, finished_at)
- [ ] A 7-day backfill run twice gives identical row counts

**Effort:** M
EOF

  create_story "Failure alerts, keepalive and least-privilege secrets" \
    "Sprint 3" "epic:daily-refresh,size:S" "Backlog" <<'EOF'
**As the** demo owner, **I want** to hear about failures, keep the schedule alive, and hold only minimal credentials, **so that** the public pipeline is safe and reliable.

### Acceptance criteria
- [ ] `if: failure()` step opens or comments on a `pipeline-failure` issue (step name + run link only)
- [ ] Monthly keepalive re-enables the workflow via the REST API (public repos pause schedules after 60 days of inactivity)
- [ ] Keyless Google Cloud auth: Workload Identity Federation pool, provider and `ga4-pipeline` binding (plan Appendix A step 9); no stored key
- [ ] Repo variables `GCP_PROJECT`, `GA4_DATASET`, `GCP_WIF_PROVIDER`, `GCP_SERVICE_ACCOUNT`; secrets `DB_*`, `PIPELINE_DB_USER/PASSWORD`; documented in the README
- [ ] A run from a fork or another repo cannot obtain a Google token
- [ ] A sample run log contains no secrets or row data
- [ ] A forced failure produces the alert issue

**Effort:** S
EOF

  create_story "Raw event retention and Neon size check" \
    "Sprint 3" "epic:daily-refresh,size:S" "Backlog" <<'EOF'
**As the** demo owner, **I want** old raw events pruned and table sizes logged, **so that** Neon stays within the free plan.

### Acceptance criteria
- [ ] Step deletes `raw_ga4.events` older than 45 days (sessions and marts keep history)
- [ ] Step logs table sizes (`pg_total_relation_size`) for raw, staging and marts
- [ ] Database stays under 0.4 GB after a 60-day backfill

**Effort:** S
EOF

  # ------------------------------------------------------------ Sprint 4
  create_story "Last non-direct click lead attribution" \
    "Sprint 4" "epic:attribution,size:M,needs-sql-review" "Backlog" <<'EOF'
**As a** marketing manager, **I want** each lead credited to its last non-direct session (GA4 style), **so that** channel results match what GA4 reports.

### Acceptance criteria
- [ ] `int_ga4__lead_touchpoints` (lead x prior session, same `user_pseudo_id`, `attribution_lookback_days` window)
- [ ] `fct_lead_attribution` with `last_click_credit`
- [ ] Tests: credit per lead sums to 1; last-click credit is 0 or 1; attributed leads == total leads
- [ ] Hand-checked sample of 10 leads matches the expected session source
- [ ] **Owner review** of attribution logic before merge

**Effort:** M
EOF

  create_story "Linear multi-touch attribution and model comparison" \
    "Sprint 4" "epic:attribution,size:M,needs-sql-review" "Backlog" <<'EOF'
**As a** marketing manager, **I want** a linear multi-touch view next to last-click, **so that** I can see which channels assist conversions they don't close.

### Acceptance criteria
- [ ] `linear_credit` in `fct_lead_attribution` (equal credit to non-direct sessions in the window)
- [ ] Leads and pipeline under both models in `fct_channel_daily` and `digital_campaign_summary`
- [ ] Tests: credit per lead sums to 1; total leads equal under both models
- [ ] **Owner review** of attribution logic before merge

**Effort:** M
EOF

  create_story "Explain attribution in the assistant" \
    "Sprint 4" "epic:ai-layer,size:M" "Backlog" <<'EOF'
**As a** marketing manager, **I want** the assistant to compare last-click and linear credit and explain the trade-offs, **so that** I don't over-invest in bottom-funnel channels.

### Acceptance criteria
- [ ] Attribution comparison in the digital context and signals (biggest last-click vs linear disagreement)
- [ ] `knowledge/attribution.md` (how each model works, cookie/cross-device limits, platform vs GA4 conversions); ingestion re-run
- [ ] Prompt test: an attribution answer names the model used and its caveat
- [ ] Optional: "pipeline per $ by channel" bar chart in `chart_dispatcher`

**Effort:** M
EOF

  # ------------------------------------------------------------ Sprint 5
  create_story "Prove portability: run digital models on BigQuery" \
    "Sprint 5" "epic:data-model,size:M,needs-sql-review" "Backlog" <<'EOF'
**As a** consulting prospect, **I want** to see the same dbt models run directly on a GA4 BigQuery export, **so that** I know they will work on my data with only a source swap.

### Acceptance criteria
- [ ] `bigquery` target in `profiles.example.yml`; `ga4_source=bigquery_export` reads `events_*` with a `_table_suffix` filter
- [ ] `dbt build --target bigquery --select digital` is green
- [ ] Row counts for one day match Neon

**Effort:** M
EOF

  create_story "Document the pipeline and the client-swap guide" \
    "Sprint 5" "epic:data-model,size:S" "Backlog" <<'EOF'
**As a** hiring manager or prospect, **I want** a clear diagram and guide, **so that** I understand the pipeline and how it adapts to a client.

### Acceptance criteria
- [ ] README / ARCHITECTURE section with a pipeline diagram (generator -> BigQuery -> Neon -> dbt -> app)
- [ ] "Swap to a client export" guide: vars, profile, connector mapping, calendar seed
- [ ] Orchestration rationale (GitHub Actions now; Airflow/Dagster at scale)

**Effort:** S
EOF
}

# ---------------------------------------------------------------- main

preflight
[ "$DRY_RUN" = "1" ] && log "DRY RUN: nothing will be created"
create_labels
create_milestones
ensure_project
create_stories

log "Done."
if [ "$DRY_RUN" != "1" ]; then
  echo "Project: $PROJECT_URL"
  echo "Manual step: open the project, add a Board view, and group it by Status."
fi
