"""Offline audit of the new normal migration and closed journal/delivery branches."""

import importlib.util
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateTable

from laicai.platform.confirmation_source_contract import CONTRACT, ConfirmationContext
from laicai.platform.confirmation_source_models import PlatformConfirmationSourceCapture
from laicai.platform.incident_models import PlatformIncidentEvent  # noqa: F401
from laicai.platform.task_source_delivery_models import PlatformTaskSourceDelivery
from laicai.platform.task_source_models import (
    ALL_SOURCE_RELATIONS,
    COMPARISON_SOURCE_RELATIONS,
    CONFIRMATION_SOURCE_RELATIONS,
    CORPORATE_SOURCE_RELATIONS,
    DECISION_SOURCE_RELATIONS,
    SOURCE_RELATIONS,
    VALUATION_SOURCE_RELATIONS,
    PlatformTaskSourceEvent,
)

VERSIONS = Path(__file__).resolve().parents[1] / "migrations" / "versions"


def migration(name):
    spec = importlib.util.spec_from_file_location(name, VERSIONS / f"{name}.py")
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


@pytest.fixture
def current():
    return migration("0035_confirmation_source_events")


def function(sql, name):
    match = re.search(
        rf"CREATE (?:OR REPLACE )?FUNCTION {name}\(.*?END \$\$;",
        sql,
        re.DOTALL,
    )
    assert match, name
    return match[0]


def table_sql(model):
    return str(CreateTable(model.__table__).compile(dialect=postgresql.dialect()))


def test_head_is_normal_0034_child_and_upgrade_is_static(current, monkeypatch):
    assert current.revision == "0035_confirmation_source_events"
    assert current.down_revision == "0034_stock_distribution_queries"
    assert current.branch_labels is None and current.depends_on is None
    statements = []
    monkeypatch.setattr(current, "op", SimpleNamespace(execute=statements.append))
    current.upgrade()
    current.downgrade()
    assert statements == [current.UPGRADE_SQL, current.DOWNGRADE_SQL]


def test_independent_installation_has_no_backfill_or_financial_writes(current):
    sql = current.UPGRADE_SQL
    assert sql.count("CREATE TABLE ") == 1
    assert sql.count("CREATE TRIGGER ") == 4
    assert "CREATE TABLE platform_confirmation_source_capture" in sql
    assert "INSERT INTO platform_confirmation_source_capture(singleton) VALUES(true)" in sql
    assert "INSERT INTO platform_task_source_capture" not in sql
    inserts = re.findall(r"INSERT INTO platform_task_source_events[^;]+;", sql, re.DOTALL)
    assert len(inserts) == 1 and "VALUES(" in inserts[0] and "SELECT" not in inserts[0]
    assert not re.search(r"(?:UPDATE|DELETE FROM|INSERT INTO)\s+(?:simulation_|confirmation_)", sql)
    assert "DISABLE TRIGGER" not in sql and "TRUNCATE TABLE" not in sql
    assert "CREATE OR REPLACE FUNCTION platform_task_source_validate_identity" not in sql
    assert "CREATE OR REPLACE FUNCTION platform_task_source_project" not in sql
    assert "CREATE OR REPLACE FUNCTION capture_platform_task_source" not in sql


def test_schema_model_closes_contract_relation_and_context_matrix():
    assert SOURCE_RELATIONS == (
        "research_runs",
        "research_attempts",
        "backtest_runs",
        "backtest_attempts",
    )
    assert CONFIRMATION_SOURCE_RELATIONS == ("confirmation_runs", "confirmation_attempts")
    assert ALL_SOURCE_RELATIONS == (
        *SOURCE_RELATIONS,
        *CONFIRMATION_SOURCE_RELATIONS,
        *VALUATION_SOURCE_RELATIONS,
        *CORPORATE_SOURCE_RELATIONS,
        *COMPARISON_SOURCE_RELATIONS,
        *DECISION_SOURCE_RELATIONS,
    )
    assert COMPARISON_SOURCE_RELATIONS == ("comparison_jobs",)
    assert DECISION_SOURCE_RELATIONS == ("decision_windows",)
    assert PlatformTaskSourceEvent.__table__.c.run_id.type.length == 64
    source = table_sql(PlatformTaskSourceEvent)
    assert "contract = 'platform-task-source/v1' AND source_relation" in source
    assert f"contract = '{CONTRACT}' AND source_relation" in source
    assert (
        "contract = 'platform-comparison-source/v1' AND source_relation = 'comparison_jobs'"
        in source
    )
    assert source.count("context IS NOT NULL AND jsonb_typeof(context) = 'object'") == 6
    assert "GENERATED ALWAYS AS IDENTITY" in source
    assert "9007199254740991" in source
    marker = table_sql(PlatformConfirmationSourceCapture)
    assert "CHECK (singleton IS TRUE)" in marker
    assert "CHECK (contract = 'platform-confirmation-source/v1')" in marker
    assert CONTRACT in marker and "clock_timestamp()" in marker
    delivery = table_sql(PlatformTaskSourceDelivery)
    assert (
        "contract IN ('platform-task-delivery/v1','platform-task-delivery/v2',"
        "'platform-task-delivery/v3','platform-task-delivery/v4','platform-task-delivery/v5',"
        "'platform-task-delivery/v6')"
    ) in delivery
    assert "FOREIGN KEY(source_event_id)" in delivery
    guard = re.sub(r"\s+", " ", migration("0039_decision_source_events").SOURCE_GUARD)
    assert (
        "IF NEW.contract IN ('platform-comparison-source/v1','platform-decision-source/v1') THEN "
        "PERFORM platform_task_source_identifier(to_jsonb(NEW.run_id),'hash',false); ELSE "
        "PERFORM platform_task_source_identifier(to_jsonb(NEW.run_id),'uuid',false); END IF;"
    ) in guard


def test_capture_preserves_only_own_sql_row_and_private_evidence(current):
    projection = function(current.UPGRADE_SQL, "platform_confirmation_source_project")
    for field in ("last_evidence_id", "evidence_id", "lease_until", "next_attempt_at"):
        assert (
            f"'{field}',r->'{field}'" in projection
            or f"'{field}',platform_task_source_utc" in projection
        )
    assert "token" not in projection
    assert "payload" not in projection and "cash" not in projection
    assert "platform_task_source_enum" in projection
    capture = function(current.UPGRADE_SQL, "capture_platform_confirmation_source")
    assert "TG_OP = 'UPDATE'" in capture and "old_projection :=" in capture
    assert "old_projection IS NOT DISTINCT FROM new_projection THEN" in capture
    assert "RETURN NEW; END IF;" in capture
    for field in ("id", "account_id", "order_id", "submit_fact_id", "due_at", "created_at"):
        assert f"OLD.{field} IS DISTINCT FROM NEW.{field}" in capture
    for field in ("run_id", "number", "queued_at"):
        assert f"OLD.{field} IS DISTINCT FROM NEW.{field}" in capture
    assert "platform-confirmation-source/v1" in capture
    assert "pg_advisory" not in capture


def test_context_is_plain_same_transaction_identity_reads_not_business_logic(current):
    sql = function(current.UPGRADE_SQL, "platform_confirmation_source_context")
    # VOLATILE reads the newly inserted run in its own AFTER trigger. It does not write.
    assert "LANGUAGE plpgsql VOLATILE" in sql
    assert "FOR UPDATE" not in sql and "pg_advisory" not in sql
    assert not re.search(
        r"\b(?:INSERT|UPDATE|DELETE|PERFORM)\s+(?:simulation|register|confirm)", sql
    )
    for relation in (
        "confirmation_runs",
        "simulation_accounts",
        "simulation_facts",
        "simulation_benchmark_pairs",
        "instruments",
    ):
        assert relation in sql
    assert "current_database() !~ '(^|_)test(_|$)'" in sql
    assert "account.data_mode IS DISTINCT FROM 'fixture'" in sql
    assert "account.instrument_id NOT LIKE 'TEST:%'" in sql
    assert "fact.operation != 'submit'" in sql
    assert "fact.account_id IS DISTINCT FROM account.id" in sql
    assert "fact.payload->'request'->>'order_id' IS DISTINCT FROM parent->>'order_id'" in sql
    assert "WITH ORDINALITY" in sql and "ORDER BY s.n LIMIT 1" in sql
    assert "(opening->>'closes_at')::timestamptz IS DISTINCT FROM due" in sql
    assert "visible.role != 'strategy'" in sql
    assert "visible := account" in sql
    for field in ConfirmationContext.model_fields:
        assert f"'{field}'" in sql


def test_insert_guard_keeps_legacy_validator_closed_and_dispatches_new_contract(current):
    sql = function(current.UPGRADE_SQL, "guard_platform_task_source_insert")
    assert "pg_trigger_depth() < 2" in sql
    assert "IF NEW.contract = 'platform-task-source/v1' THEN" in sql
    assert "ELSIF NEW.contract = 'platform-confirmation-source/v1' THEN" in sql
    compact = re.sub(r"\s+", " ", sql)
    assert "platform_task_source_validate_identity( NEW.source_relation" in compact
    assert "platform_confirmation_source_validate_identity( NEW.source_relation" in compact
    assert "ELSE RAISE EXCEPTION 'task source contract invalid'" in sql
    validation = function(current.UPGRADE_SQL, "platform_confirmation_source_validate_identity")
    assert "platform_task_source_counter(r->'attempt',0)" in validation
    assert "platform_task_source_counter(r->'number',1)" in validation
    assert "ARRAY(SELECT jsonb_object_keys(context) ORDER BY 1)" in validation
    assert "context IS DISTINCT FROM expected" in validation


def test_capture_clock_does_not_relabel_or_block_fixture_business_clocks(current):
    # Historical financial mechanism tests intentionally use future business
    # clocks. Capture preserves these rows without asserting they are deliverable:
    # private DTO/consumer separately reject an occurrence after actual capture.
    guard = function(current.UPGRADE_SQL, "guard_platform_task_source_insert")
    validation = function(current.UPGRADE_SQL, "platform_confirmation_source_validate_identity")
    capture = function(current.UPGRADE_SQL, "capture_platform_confirmation_source")
    assert "clock_timestamp()" not in validation
    assert "NEW.captured_at <" not in guard
    assert "captured_at" not in capture  # The shared journal's DB default remains authoritative.
    assert "created > updated OR created > due" in validation
    assert "queued < due OR started < queued OR finished < coalesce(started,queued)" in validation


def test_aliases_exactly_cover_current_corporate_waits_without_prefix_guessing(current):
    from laicai.execution.confirmation_jobs import CORPORATE_EVIDENCE_WAIT_CODES

    assert {
        key for key, value in current.REASON_ALIASES.items() if value == "CORPORATE_EVIDENCE_WAIT"
    } == CORPORATE_EVIDENCE_WAIT_CODES
    assert (
        current.REASON_ALIASES["CONFIRMATION_TRANSIENT_FAILURE"] == "SOURCE_TEMPORARILY_UNAVAILABLE"
    )
    assert current.REASON_ALIASES["CONFIRMATION_LEASE_EXPIRED"] == "LEASE_EXPIRED"
    assert current.REASON_ALIASES["INVALID_CONFIRMATION_INPUT"] == "INVALID_FROZEN_INPUT"
    assert "LIKE 'CONFIRMATION_%'" not in current.UPGRADE_SQL
    assert "ELSE platform_task_source_reason(value) END" in current.UPGRADE_SQL


def test_delivery_is_atomic_cross_family_closed_and_uses_public_projection_id(current):
    sql = function(current.UPGRADE_SQL, "validate_platform_task_source_delivery")
    assert "require_platform_incident_lock()" in sql
    assert (
        "NEW.contract='platform-task-delivery/v1' AND source.contract='platform-task-source/v1'"
        in sql
    )
    assert (
        "NEW.contract='platform-task-delivery/v2' AND "
        "source.contract='platform-confirmation-source/v1'"
    ) in re.sub(r"\s+", " ", sql)
    assert "event.snapshot->'task_transition'->'source'->>'id'" in sql
    assert "event.snapshot->'confirmation_transition'->'source_projection'->>'id'" in sql
    assert "event.snapshot->'confirmation_transition'->'source'" not in sql
    assert "platform-confirmation-transition/v1" in sql
    assert "event.event_type != 'observed'" in sql
    assert "NEW.recorded_at < source.captured_at" in sql
    assert "IS DISTINCT FROM NEW.source_fingerprint" in sql


def test_downgrade_refuses_only_new_history_then_restores_exact_old_guards(current):
    sql = current.DOWNGRADE_SQL
    guard = sql.index("cannot discard immutable confirmation source history")
    assert guard < sql.index("DROP TRIGGER") < sql.index("DROP TABLE")
    assert "WHERE contract='platform-confirmation-source/v1'" in sql
    assert "WHERE contract='platform-task-delivery/v2'" in sql
    assert "DROP TABLE platform_task_source_events" not in sql
    assert "DROP TABLE platform_task_source_deliveries" not in sql
    for name, old_name in (
        ("guard_platform_task_source_insert", "0030_task_source_events"),
        ("validate_platform_task_source_delivery", "0031_task_source_deliveries"),
    ):
        old = function(migration(old_name).UPGRADE_SQL, name).replace(
            "CREATE FUNCTION", "CREATE OR REPLACE FUNCTION"
        )
        assert re.sub(r"\s+", " ", function(sql, name)) == re.sub(r"\s+", " ", old)
