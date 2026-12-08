"""Offline DDL audit of the valuation-only 0036 normal migration."""

import importlib.util
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateTable

from laicai.platform.incident_models import PlatformIncidentEvent  # noqa: F401
from laicai.platform.task_source_delivery_models import PlatformTaskSourceDelivery
from laicai.platform.task_source_models import (
    ALL_SOURCE_RELATIONS,
    SOURCE_RELATIONS,
    PlatformTaskSourceEvent,
)
from laicai.platform.valuation_source_contract import VALUATION_REASON_CODES, ValuationContext
from laicai.platform.valuation_source_models import PlatformValuationSourceCapture

VERSIONS = Path(__file__).resolve().parents[1] / "migrations" / "versions"


def migration(name):
    spec = importlib.util.spec_from_file_location(name, VERSIONS / f"{name}.py")
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


@pytest.fixture
def current():
    return migration("0036_valuation_source_events")


def function(sql, name):
    found = re.search(rf"CREATE (?:OR REPLACE )?FUNCTION {name}\(.*?\$\$;", sql, re.DOTALL)
    assert found, name
    return found[0]


def compact(sql):
    return re.sub(r"\s+", " ", sql)


def test_normal_parent_and_exact_static_entrypoints(current, monkeypatch):
    assert current.revision == "0036_valuation_source_events"
    assert current.down_revision == "0035_confirmation_source_events"
    assert current.branch_labels is None and current.depends_on is None
    calls = []
    monkeypatch.setattr(current, "op", SimpleNamespace(execute=calls.append))
    current.upgrade()
    current.downgrade()
    assert calls == [current.UPGRADE_SQL, current.DOWNGRADE_SQL]


def test_only_one_new_marker_three_triggers_and_no_backfill(current):
    sql = current.UPGRADE_SQL
    assert sql.count("CREATE TABLE ") == 1 and sql.count("CREATE TRIGGER ") == 3
    assert "CREATE TABLE platform_valuation_source_capture" in sql
    assert "INSERT INTO platform_valuation_source_capture(singleton) VALUES(true)" in sql
    assert "GENERATED" not in sql and "CREATE SEQUENCE" not in sql
    inserts = re.findall(r"INSERT INTO platform_task_source_events[^;]+;", sql, re.DOTALL)
    assert len(inserts) == 1 and "VALUES(" in inserts[0] and "SELECT" not in inserts[0]
    assert not re.search(
        r"(?:UPDATE|DELETE FROM|INSERT INTO)\s+(?:simulation_|valuation_jobs|account_valuations)",
        sql,
    )
    assert "DISABLE TRIGGER" not in sql
    assert "CREATE OR REPLACE FUNCTION platform_confirmation_source" not in sql
    assert "CREATE OR REPLACE FUNCTION platform_task_source_project" not in sql


def test_closed_current_model_matrix_does_not_repurpose_run_id():
    assert len(SOURCE_RELATIONS) == 4 and len(ALL_SOURCE_RELATIONS) == 10
    assert "valuation_jobs" in ALL_SOURCE_RELATIONS
    assert ALL_SOURCE_RELATIONS[-3:] == ("action_jobs", "comparison_jobs", "decision_windows")
    assert PlatformTaskSourceEvent.__table__.c.run_id.type.length == 64
    table = str(
        CreateTable(PlatformTaskSourceEvent.__table__).compile(dialect=postgresql.dialect())
    )
    for value in (
        "platform-task-source/v1",
        "platform-confirmation-source/v1",
        "platform-valuation-source/v1",
        "platform-corporate-source/v1",
        "platform-comparison-source/v1",
        "platform-decision-source/v1",
    ):
        assert value in table
    assert "source_relation = 'valuation_jobs'" in table
    assert "source_relation = 'comparison_jobs'" in table
    assert "source_relation = 'decision_windows'" in table
    delivery = str(
        CreateTable(PlatformTaskSourceDelivery.__table__).compile(dialect=postgresql.dialect())
    )
    assert (
        "'platform-task-delivery/v1','platform-task-delivery/v2',"
        "'platform-task-delivery/v3','platform-task-delivery/v4','platform-task-delivery/v5',"
        "'platform-task-delivery/v6'" in delivery
    )
    guard = compact(migration("0039_decision_source_events").SOURCE_GUARD)
    assert (
        "IF NEW.contract IN ('platform-comparison-source/v1','platform-decision-source/v1') THEN "
        "PERFORM platform_task_source_identifier(to_jsonb(NEW.run_id),'hash',false); ELSE "
        "PERFORM platform_task_source_identifier(to_jsonb(NEW.run_id),'uuid',false); END IF;"
    ) in guard
    marker = str(
        CreateTable(PlatformValuationSourceCapture.__table__).compile(dialect=postgresql.dialect())
    )
    assert "CHECK (singleton IS TRUE)" in marker and "platform-valuation-source/v1" in marker


def test_actual_0035_constraint_names_and_ddl_lock_order(current):
    sql = current.UPGRADE_SQL
    assert sql.index("pg_advisory_xact_lock") < sql.index("LOCK TABLE valuation_jobs")
    assert sql.index("LOCK TABLE valuation_jobs") < sql.index(
        "LOCK TABLE platform_task_source_events"
    )
    for name in (
        "task_source_contract",
        "task_source_relation",
        "task_source_context",
        "delivery_contract",
    ):
        assert f"DROP CONSTRAINT {name}" in sql
    assert "DROP CONSTRAINT platform_task_source_events_contract_check" not in sql


def test_capture_projects_exact_own_columns_without_derived_report_status(current):
    sql = function(current.UPGRADE_SQL, "platform_valuation_source_project")
    for name in (
        "account_id",
        "status",
        "reason_code",
        "last_seen_revision",
        "last_input_hash",
        "last_report_id",
        "last_checked_at",
        "next_check_at",
    ):
        assert f"'{name}'" in sql
    for forbidden in ("recorded_at", "payload", "token", "current_revision", "head_state_hash"):
        assert forbidden not in sql
    capture = function(current.UPGRADE_SQL, "capture_platform_valuation_source")
    assert "OLD.account_id IS DISTINCT FROM NEW.account_id" in capture
    assert "old_projection IS NOT DISTINCT FROM new_projection THEN RETURN NEW" in compact(capture)
    assert (
        "OLD.last_checked_at" in capture
        and "NEW.last_seen_revision<OLD.last_seen_revision" in capture
    )
    assert "platform-valuation-source/v1','valuation_jobs',NEW.account_id" in capture
    assert "pg_advisory" not in capture and "captured_at" not in capture


def test_context_reads_exact_actual_head_without_account_job_or_platform_lock(current):
    sql = function(current.UPGRADE_SQL, "platform_valuation_source_context")
    assert "LANGUAGE plpgsql VOLATILE" in sql
    assert "FOR UPDATE" not in sql and "pg_advisory" not in sql
    assert "valuation_jobs" not in sql
    assert "max(sequence)" in sql and "maximum IS DISTINCT FROM account.revision::bigint" in sql
    assert "head.result_hash IS DISTINCT FROM account.state_hash" in sql
    assert "current_database() !~ '(^|_)test(_|$)'" in sql
    assert "account.instrument_id NOT LIKE 'TEST:%'" in sql
    assert "i.verification_status='fixture'" in sql
    assert "visible.role!='strategy'" in sql
    assert "CASE WHEN account.role='benchmark' THEN pair.id END" in sql
    for name in ValuationContext.model_fields:
        assert f"'{name}'" in sql
    assert not re.search(r"\b(?:INSERT|UPDATE|DELETE)\b", sql)


def test_old_progress_may_precede_new_context_but_after_check_is_current(current):
    sql = function(current.UPGRADE_SQL, "platform_valuation_source_validate_identity")
    assert "(r->>'last_seen_revision')::bigint > (context->>'head_revision')::bigint" in sql
    assert "after_row AND checked IS NOT NULL" in sql
    assert "r->'last_seen_revision' IS DISTINCT FROM context->'head_revision'" in sql
    assert "IF checked IS NULL THEN" in sql
    for name in ("last_seen_revision", "last_input_hash", "last_report_id"):
        assert f"r->'{name}' IS DISTINCT FROM 'null'::jsonb" in sql
    assert "clock_timestamp()" not in sql  # Future synthetic business clocks do not block writers.
    assert "last_fact_id" not in sql and "account_revision" not in sql


def test_reason_vocabulary_frozen_and_all_runtime_literal_valuation_exceptions_known(current):
    assert frozenset(current.REASONS) == VALUATION_REASON_CODES
    assert "ELSE 'VALUATION_REASON_UNRECOGNIZED' END" in current.UPGRADE_SQL
    execution = Path(__file__).resolve().parents[1] / "src" / "laicai" / "execution"
    codes = set()
    for name in (
        "valuation.py",
        "valuation_sources.py",
        "valuation_service.py",
        "valuation_jobs.py",
    ):
        codes.update(
            re.findall(r'"(VALUATION_[A-Z0-9_]+)"', (execution / name).read_text(encoding="utf-8"))
        )
    assert codes <= VALUATION_REASON_CODES
    assert "LIKE 'VALUATION_%'" not in current.UPGRADE_SQL


def test_source_insert_dispatch_preserves_previous_branches_and_checks_both_rows(current):
    old = current.PREVIOUS_SOURCE_GUARD
    new = current.SOURCE_GUARD
    assert current._SOURCE_BRANCH in new
    assert new.replace(current._SOURCE_BRANCH, "") == old
    assert "NEW.source_relation != 'valuation_jobs'" in new
    assert "NEW.run_id IS DISTINCT FROM NEW.\"after\"->>'account_id'" in new
    assert 'platform_valuation_source_validate_identity(NEW."after",NEW.context,true)' in new
    assert 'platform_valuation_source_validate_identity(NEW."before",NEW.context,false)' in new
    assert "pg_trigger_depth() < 2" in new


def test_receipt_three_way_closure_and_public_projection_reference(current):
    sql = current.DELIVERY_GUARD
    assert "require_platform_incident_lock()" in sql
    for version, source in ((1, "task"), (2, "confirmation"), (3, "valuation")):
        fragment = f"NEW.contract='platform-task-delivery/v{version}' AND "
        assert fragment + f"source.contract='platform-{source}-source/v1'" in compact(sql)
    assert "platform-valuation-transition/v1" in sql
    assert "event.snapshot->'valuation_transition'->'source_projection'->>'id'" in sql
    assert "event.snapshot->'valuation_transition'->>'source_fingerprint'" in sql
    assert "event.snapshot->'valuation_transition'->'source'" not in sql
    assert "NEW.recorded_at < source.captured_at" in sql
    assert "event.event_type != 'observed'" in sql


def test_downgrade_refuses_history_before_drop_and_restores_exact_0035_guards(current):
    sql = current.DOWNGRADE_SQL
    assert sql.index("cannot discard immutable valuation source history") < sql.index(
        "DROP TRIGGER"
    )
    assert "WHERE contract='platform-valuation-source/v1'" in sql
    assert "WHERE contract='platform-task-delivery/v3'" in sql
    assert "DROP TABLE platform_task_source_events" not in sql
    assert "DROP TABLE platform_task_source_deliveries" not in sql
    previous = migration("0035_confirmation_source_events").UPGRADE_SQL
    for name in ("guard_platform_task_source_insert", "validate_platform_task_source_delivery"):
        assert compact(function(sql, name)) == compact(function(previous, name))
