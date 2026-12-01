"""Tests for the GA4 BigQuery -> Neon extract (no network, no database)."""

import re
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

from tools.digital import extract_ga4 as ex

DAY = date(2026, 11, 24)
SETUP_SQL = Path(__file__).resolve().parents[1] / "tools" / "digital" / "sql" / "raw_ga4_setup.sql"


def test_extract_query_keeps_params_as_json_and_never_unnests():
    query = ex.build_extract_query(ex.source_table("clarimotive-ga4-demo", "ga4_synth", DAY))
    assert "unnest" not in query.lower()
    assert "to_json_string(event_params) as event_params" in query
    assert query.rstrip().endswith("from `clarimotive-ga4-demo.ga4_synth.events_20261124`")


def test_session_campaign_comes_from_cross_channel_campaign():
    """#24: the only field that carries the campaign for every channel."""
    expressions = dict((column, expression) for expression, column in ex.COLUMNS)
    assert expressions["session_campaign"].endswith("cross_channel_campaign.campaign_name")


@pytest.mark.parametrize("project, dataset", [
    ("bad`project", "ga4_synth"),
    ("clarimotive-ga4-demo", "ga4_synth`; drop table x; --"),
    ("clarimotive-ga4-demo", "ga4.synth"),
])
def test_source_table_rejects_unsafe_names(project, dataset):
    with pytest.raises(ValueError):
        ex.source_table(project, dataset, DAY)


def test_copy_columns_match_the_raw_table_ddl():
    ddl = SETUP_SQL.read_text(encoding="utf-8")
    body = re.search(r"create table if not exists raw_ga4\.events \((.*?)\n\);", ddl, re.S).group(1)
    ddl_columns = [
        line.split()[0] for line in body.splitlines()
        if line.strip() and not line.strip().startswith("--")
    ]
    loaded = [column for _, column in ex.COLUMNS]
    assert set(loaded) | {"event_row_id", "_loaded_at"} == set(ddl_columns)
    assert len(loaded) == len(set(loaded))


def test_setup_sql_gives_the_loader_only_select_insert_delete():
    ddl = SETUP_SQL.read_text(encoding="utf-8").lower()
    grants = re.findall(r"grant (.+?) on (?:all tables|tables)", ddl)
    assert grants and all(g == "select, insert, delete" for g in grants)
    assert "primary key" in ddl and "on raw_ga4.events (event_date)" in ddl


def test_reconciliation_passes_on_equal_counts_and_fails_otherwise():
    ex.check_reconciliation(DAY, 6943, 6943)
    with pytest.raises(ex.ReconciliationError, match="rolled back"):
        ex.check_reconciliation(DAY, 6943, 6942)


class FakeClient:
    """Answers the count query, then the extract query."""

    def __init__(self, count, rows=None, missing=False):
        self.count, self.rows, self.missing, self.queries = count, rows or [], missing, []

    def query(self, sql):
        self.queries.append(sql)
        if self.missing:
            from google.api_core.exceptions import NotFound
            raise NotFound("events table")
        if sql.startswith("select count(*)"):
            result = [SimpleNamespace(row_count=self.count)]
        else:
            result = [SimpleNamespace(values=lambda row=row: row) for row in self.rows]
        return SimpleNamespace(result=lambda: result)


@pytest.fixture
def bigquery(monkeypatch):
    module = pytest.importorskip("google.cloud.bigquery", reason="pip install -r requirements-digital.txt")
    holder = {}
    monkeypatch.setattr(module, "Client", lambda project: holder["client"])
    return holder


def test_main_returns_3_when_the_day_is_missing(bigquery):
    bigquery["client"] = FakeClient(0, missing=True)
    assert ex.main(["--date", "2026-11-24", "--project", "clarimotive-ga4-demo"]) == ex.SOURCE_TABLE_MISSING


def test_dry_run_reads_bigquery_and_writes_nothing(bigquery, monkeypatch):
    bigquery["client"] = FakeClient(2, rows=[("a",), ("b",)])
    monkeypatch.setattr(ex, "load_day", lambda *args: pytest.fail("dry run must not load"))
    assert ex.main(["--date", "2026-11-24", "--project", "clarimotive-ga4-demo", "--dry-run"]) == 0


def test_main_fails_when_extract_and_count_disagree(bigquery):
    bigquery["client"] = FakeClient(3, rows=[("a",), ("b",)])
    with pytest.raises(ex.ReconciliationError):
        ex.main(["--date", "2026-11-24", "--project", "clarimotive-ga4-demo", "--dry-run"])


def test_main_requires_a_project(monkeypatch):
    monkeypatch.delenv("GCP_PROJECT", raising=False)
    with pytest.raises(SystemExit) as exit_info:
        ex.main(["--date", "2026-11-24"])
    assert exit_info.value.code == 2
