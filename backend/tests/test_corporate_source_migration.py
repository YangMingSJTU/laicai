"""Offline DDL audit of the corporate-only 0037 normal migration."""

import importlib.util
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateTable

from laicai.platform.corporate_source_contract import CORPORATE_REASON_CODES, CorporateContext
from laicai.platform.corporate_source_models import PlatformCorporateSourceCapture
from laicai.platform.incident_models import PlatformIncidentEvent  # noqa: F401
from laicai.platform.task_source_delivery_models import PlatformTaskSourceDelivery
from laicai.platform.task_source_models import (
    ALL_SOURCE_RELATIONS,
    SOURCE_RELATIONS,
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
    return migration("0037_corporate_source_events")


def function(sql, name):
    found = re.search(rf"CREATE (?:OR REPLACE )?FUNCTION {name}\(.*?\$\$;", sql, re.DOTALL)
    assert found, name
    return found[0]


def compact(sql):
    return re.sub(r"\s+", " ", sql)


def test_normal_parent_and_exact_static_entrypoints(current, monkeypatch):
    assert current.revision == "0037_corporate_source_events"
    assert current.down_revision == "0036_valuation_source_events"
    assert current.branch_labels is None and current.depends_on is None
    calls = []
    monkeypatch.setattr(current, "op", SimpleNamespace(execute=calls.append))
    current.upgrade()
    current.downgrade()
    assert calls == [current.UPGRADE_SQL, current.DOWNGRADE_SQL]


def test_only_one_new_marker_three_triggers_and_no_backfill(current):
    sql = current.UPGRADE_SQL
    assert sql.count("CREATE TABLE ") == 1 and sql.count("CREATE TRIGGER ") == 3
    assert "CREATE TABLE platform_corporate_source_capture" in sql
    assert "INSERT INTO platform_corporate_source_capture(singleton) VALUES(true)" in sql
    assert "GENERATED" not in sql and "CREATE SEQUENCE" not in sql
    inserts = re.findall(r"INSERT INTO platform_task_source_events[^;]+;", sql, re.DOTALL)
    assert len(inserts) == 1 and "VALUES(" in inserts[0] and "SELECT" not in inserts[0]
    assert not re.search(
        r"(?:UPDATE|DELETE FROM|INSERT INTO)\s+"
        r"(?:simulation_|action_jobs|valuation_jobs|account_valuations)",
        sql,
    )
    assert "DISABLE TRIGGER" not in sql
    assert "CREATE OR REPLACE FUNCTION platform_confirmation_source" not in sql
    assert "CREATE OR REPLACE FUNCTION platform_task_source_project" not in sql


def test_closed_four_way_model_matrix_does_not_repurpose_run_id():
    assert len(SOURCE_RELATIONS) == 4 and len(ALL_SOURCE_RELATIONS) == 10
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
    assert "source_relation = 'action_jobs'" in table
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
        CreateTable(PlatformCorporateSourceCapture.__table__).compile(dialect=postgresql.dialect())
    )
    assert "CHECK (singleton IS TRUE)" in marker and "platform-corporate-source/v1" in marker


def test_actual_0036_constraint_names_and_ddl_lock_order(current):
    sql = current.UPGRADE_SQL
    assert sql.index("pg_advisory_xact_lock") < sql.index("LOCK TABLE action_jobs")
    assert sql.index("LOCK TABLE action_jobs") < sql.index("LOCK TABLE platform_task_source_events")
    for name in (
        "task_source_contract",
        "task_source_relation",
        "task_source_context",
        "delivery_contract",
    ):
        assert f"DROP CONSTRAINT {name}" in sql
    assert "DROP CONSTRAINT platform_task_source_events_contract_check" not in sql


def test_capture_projects_exact_own_columns_without_derived_report_status(current):
    sql = function(current.UPGRADE_SQL, "platform_corporate_source_project")
    for name in (
        "account_id",
        "status",
        "reason_code",
        "last_seen_revision",
        "last_input_hash",
        "last_checked_at",
        "next_check_at",
    ):
        assert f"'{name}'" in sql
    for forbidden in ("recorded_at", "payload", "token", "current_revision", "head_state_hash"):
        assert forbidden not in sql
    capture = function(current.UPGRADE_SQL, "capture_platform_corporate_source")
    assert "OLD.account_id IS DISTINCT FROM NEW.account_id" in capture
    assert "old_projection IS NOT DISTINCT FROM new_projection THEN RETURN NEW" in compact(capture)
    assert (
        "OLD.last_checked_at" in capture
        and "NEW.last_seen_revision<OLD.last_seen_revision" in capture
    )
    assert "platform-corporate-source/v1','action_jobs',NEW.account_id" in capture
    assert "pg_advisory" not in capture and "captured_at" not in capture


def test_context_reads_exact_actual_head_without_account_job_or_platform_lock(current):
    sql = function(current.UPGRADE_SQL, "platform_corporate_source_context")
    assert "LANGUAGE plpgsql VOLATILE" in sql
    assert "FOR UPDATE" not in sql and "pg_advisory" not in sql
    assert "action_jobs" not in sql
    assert "max(sequence)" in sql and "maximum IS DISTINCT FROM account.revision::bigint" in sql
    assert "head.result_hash IS DISTINCT FROM account.state_hash" in sql
    assert "current_database() !~ '(^|_)test(_|$)'" in sql
    assert "account.instrument_id NOT LIKE 'TEST:%'" in sql
    assert "identity.verification_status IS DISTINCT FROM 'fixture'" in sql
    assert "identity.venue IS DISTINCT FROM 'TEST'" in sql
    assert "pg_timezone_names z WHERE z.name=identity.timezone" in sql
    assert "visible.role!='strategy'" in sql
    assert "CASE WHEN account.role='benchmark' THEN pair.id END" in sql
    for name in CorporateContext.model_fields:
        assert f"'{name}'" in sql
    assert not re.search(r"\b(?:INSERT|UPDATE|DELETE)\b", sql)


def test_old_progress_may_precede_new_context_but_after_check_is_current(current):
    sql = function(current.UPGRADE_SQL, "platform_corporate_source_validate_identity")
    assert "(r->>'last_seen_revision')::bigint > (context->>'head_revision')::bigint" in sql
    assert "after_row AND checked IS NOT NULL" in sql
    assert "r->'last_seen_revision' IS DISTINCT FROM context->'head_revision'" in sql
    assert "IF checked IS NULL THEN" in sql
    for name in ("last_seen_revision", "last_input_hash"):
        assert f"r->'{name}' IS DISTINCT FROM 'null'::jsonb" in sql
    assert "clock_timestamp()" not in sql  # Future synthetic business clocks do not block writers.
    assert "last_fact_id" not in sql and "account_revision" not in sql


def test_reason_vocabulary_frozen_and_all_runtime_literal_corporate_exceptions_known(current):
    assert frozenset(current.REASONS) == CORPORATE_REASON_CODES
    assert "ELSE 'CORPORATE_REASON_UNRECOGNIZED' END" in current.UPGRADE_SQL
    execution = Path(__file__).resolve().parents[1] / "src" / "laicai" / "execution"
    codes = set()
    for name in (
        "corporate_actions.py",
        "corporate_sources.py",
        "corporate_service.py",
        "corporate_jobs.py",
    ):
        codes.update(
            re.findall(
                r'"((?:ACTION|CORPORATE)_[A-Z0-9_]+)"',
                (execution / name).read_text(encoding="utf-8"),
            )
        )
    assert codes <= CORPORATE_REASON_CODES
    assert "LIKE 'CORPORATE_%'" not in current.UPGRADE_SQL


def test_source_insert_dispatch_preserves_previous_branches_and_checks_both_rows(current):
    old = current.PREVIOUS_SOURCE_GUARD
    new = current.SOURCE_GUARD
    start = new.index("    ELSIF NEW.contract = 'platform-corporate-source/v1' THEN")
    end = new.index("    ELSE RAISE EXCEPTION 'task source contract invalid'; END IF;", start)
    branch = new[start:end]
    assert compact(new.replace(branch, "")) == compact(old)
    assert "NEW.source_relation != 'action_jobs'" in new
    assert "NEW.run_id IS DISTINCT FROM NEW.\"after\"->>'account_id'" in new
    assert 'platform_corporate_source_validate_identity(NEW."after",NEW.context,true)' in new
    assert 'platform_corporate_source_validate_identity(NEW."before",NEW.context,false)' in new
    assert "pg_trigger_depth() < 2" in new


def test_receipt_four_way_closure_and_public_projection_reference(current):
    sql = current.DELIVERY_GUARD
    assert "require_platform_incident_lock()" in sql
    for version, source in ((1, "task"), (2, "confirmation"), (3, "valuation"), (4, "corporate")):
        fragment = f"NEW.contract='platform-task-delivery/v{version}' AND "
        assert fragment + f"source.contract='platform-{source}-source/v1'" in compact(sql)
    assert "platform-corporate-transition/v1" in sql
    assert "event.snapshot->'corporate_transition'->'source_projection'->>'id'" in sql
    assert "event.snapshot->'corporate_transition'->>'source_fingerprint'" in sql
    assert "event.snapshot->'corporate_transition'->'source'" not in sql
    assert "NEW.recorded_at < source.captured_at" in sql
    assert "event.event_type != 'observed'" in sql


def test_downgrade_refuses_history_before_drop_and_restores_exact_0036_guards(current):
    sql = current.DOWNGRADE_SQL
    assert sql.index("cannot discard immutable corporate source history") < sql.index(
        "DROP TRIGGER"
    )
    assert "WHERE contract='platform-corporate-source/v1'" in sql
    assert "WHERE contract='platform-task-delivery/v4'" in sql
    assert "DROP TABLE platform_task_source_events" not in sql
    assert "DROP TABLE platform_task_source_deliveries" not in sql
    previous = migration("0036_valuation_source_events").UPGRADE_SQL
    for name in ("guard_platform_task_source_insert", "validate_platform_task_source_delivery"):
        assert compact(function(sql, name)) == compact(function(previous, name))


def test_previous_guard_literals_are_exact_0036_not_reinterpreted_at_migration_time(current):
    previous = migration("0036_valuation_source_events")
    assert current.PREVIOUS_SOURCE_GUARD == previous.SOURCE_GUARD
    assert current.PREVIOUS_DELIVERY_GUARD == previous.DELIVERY_GUARD
    assert "importlib" not in (VERSIONS / "0037_corporate_source_events.py").read_text(
        encoding="utf-8"
    )


def test_reason_set_covers_frozen_shared_action_gate_and_provider_errors(current):
    import ast

    execution = Path(__file__).resolve().parents[1] / "src/laicai/execution"
    tree = ast.parse((execution / "readiness.py").read_text(encoding="utf-8"))
    codes = {
        item.value
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name in {"_common", "_actions"}
        for item in ast.walk(node)
        if isinstance(item, ast.Constant)
        and isinstance(item.value, str)
        and re.fullmatch(r"[A-Z][A-Z0-9_]*_[A-Z0-9_]+", item.value)
    }
    assert codes <= set(current.REASONS)
    for code in (
        "RESUME_PROVIDER_UNAVAILABLE",
        "RESUME_PROVIDER_STORAGE_UNAVAILABLE",
        "CORPORATE_PROVIDER_UNAVAILABLE",
    ):
        assert code in current.REASONS
    assert "LIKE 'ACTION_%'" not in current.UPGRADE_SQL


def test_captured_instrument_scope_is_immutable_proof_input_not_todays_lookup(current):
    sql = function(current.UPGRADE_SQL, "platform_corporate_source_context")
    assert sql.count("SELECT * INTO identity FROM instruments WHERE id=account.instrument_id") == 1
    assert "'venue',identity.venue,'timezone',identity.timezone" in sql
    fields = CorporateContext.model_fields
    assert len(fields) == 13 and {"venue", "timezone"} <= fields.keys()
    validation = function(current.UPGRADE_SQL, "platform_corporate_source_validate_identity")
    assert "'pair_id','timezone','venue','visible_account_id'" in validation
    assert "FOR SHARE" not in sql and "FOR KEY SHARE" not in sql


def test_nullable_input_and_phase_waiting_do_not_invent_completion_or_block_normal_writers(current):
    project = function(current.UPGRADE_SQL, "platform_corporate_source_project")
    validation = function(current.UPGRADE_SQL, "platform_corporate_source_validate_identity")
    assert "last_report_id" not in project and "receipt_id" not in project
    assert "'waiting','ready','blocked'" in project
    assert "platform_task_source_identifier(r->'last_input_hash','hash',true)" in validation
    assert "status' IN ('ready'" not in validation
    assert "checked>=planned" in validation
    assert "clock_timestamp" not in validation
    service = (
        Path(__file__).resolve().parents[1] / "src/laicai/execution/corporate_service.py"
    ).read_text(encoding="utf-8")
    assert service.index("response = accounts._append(") < service.index("# Lock waits")
    assert 'status="waiting" if more else "ready"' in service
    assert "minutes=1 if more_due else 15" in service


def test_alembic_registers_new_marker_without_touching_frozen_financial_modules():
    import ast

    backend = Path(__file__).resolve().parents[1]
    tree = ast.parse((backend / "migrations/env.py").read_text(encoding="utf-8"))
    assert any(
        isinstance(node, ast.ImportFrom)
        and node.module == "laicai.platform"
        and any(alias.name == "corporate_source_models" for alias in node.names)
        for node in ast.walk(tree)
    )
