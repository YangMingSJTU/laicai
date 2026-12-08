"""Offline DDL capture only; never migrate or connect to a database."""

import re
import runpy
from pathlib import Path

import pytest
from sqlalchemy import CheckConstraint
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateTable

from laicai.platform.comparison_source_contract import COMPARISON_REASON_CODES
from laicai.platform.comparison_source_models import PlatformComparisonSourceCapture
from laicai.platform.task_source_delivery_models import PlatformTaskSourceDelivery
from laicai.platform.task_source_models import ALL_SOURCE_RELATIONS, PlatformTaskSourceEvent

VERSIONS = Path(__file__).resolve().parents[1] / "migrations" / "versions"


def migration():
    return runpy.run_path(str(VERSIONS / "0038_comparison_source_events.py"))


def function(sql, name):
    match = re.search(r"CREATE (?:OR REPLACE )?FUNCTION " + name + r"\([\s\S]*?\$\$;", sql)
    assert match is not None
    return match.group()


def test_revision_is_normal_and_both_entrypoints_only_emit_frozen_sql(monkeypatch):
    module = migration()
    assert module["revision"] == "0038_comparison_source_events"
    assert module["down_revision"] == "0037_corporate_source_events"
    assert module["branch_labels"] is module["depends_on"] is None
    statements = []
    monkeypatch.setattr(module["op"], "execute", statements.append)
    module["upgrade"]()
    module["downgrade"]()
    assert statements == [module["UPGRADE_SQL"], module["DOWNGRADE_SQL"]]


def test_previous_four_family_guard_bytes_are_frozen_and_restored_exactly():
    current = migration()
    parent = runpy.run_path(str(VERSIONS / "0037_corporate_source_events.py"))
    assert current["PREVIOUS_SOURCE_GUARD"] == parent["SOURCE_GUARD"]
    assert current["PREVIOUS_DELIVERY_GUARD"] == parent["DELIVERY_GUARD"]
    assert current["PREVIOUS_SOURCE_GUARD"] in current["DOWNGRADE_SQL"]
    assert current["PREVIOUS_DELIVERY_GUARD"] in current["DOWNGRADE_SQL"]
    old = parent["SOURCE_GUARD"]
    new = current["SOURCE_GUARD"]
    old_cases = old[
        old.index("    IF NEW.contract = 'platform-task-source/v1'") : old.index(
            "    ELSE RAISE EXCEPTION 'task source contract invalid'"
        )
    ]
    assert old_cases in new


def test_exact_new_marker_and_three_triggers_leave_financial_tables_untouched():
    sql = migration()["UPGRADE_SQL"]
    assert sql.count("CREATE TABLE ") == 1
    assert "CREATE TABLE platform_comparison_source_capture" in sql
    assert sql.count("CREATE TRIGGER ") == 3
    assert "comparison_source_capture AFTER INSERT OR UPDATE ON comparison_jobs" in sql
    assert "immutable_history BEFORE UPDATE OR DELETE ON platform_comparison_source_capture" in sql
    assert "immutable_truncate BEFORE TRUNCATE ON platform_comparison_source_capture" in sql
    assert "INSERT INTO platform_comparison_source_capture(singleton) VALUES(true)" in sql
    assert "WHERE last_checked_at" not in sql
    assert not re.search(
        r"(?:UPDATE|DELETE FROM|ALTER TABLE|INSERT INTO) "
        r"(?:simulation_accounts|simulation_facts|account_valuations|"
        r"account_comparisons|comparison_jobs)\b",
        sql,
    )
    assert "CREATE EXTENSION" not in sql and "DISABLE TRIGGER" not in sql


def test_shared_pair_key_expands_without_uuid_relaxation_for_old_families():
    module = migration()
    assert "ALTER COLUMN run_id TYPE varchar(64)" in module["UPGRADE_SQL"]
    guard = module["SOURCE_GUARD"]
    assert (
        "IF NEW.contract='platform-comparison-source/v1' THEN\n"
        "        PERFORM platform_task_source_identifier(to_jsonb(NEW.run_id),'hash',false);\n"
        "    ELSE\n"
        "        PERFORM platform_task_source_identifier(to_jsonb(NEW.run_id),'uuid',false);\n"
        "    END IF;" in guard
    )
    assert "NEW.run_id IS DISTINCT FROM NEW.\"after\"->>'pair_id'" in guard
    assert "NEW.run_id IS DISTINCT FROM NEW.\"before\"->>'pair_id'" in guard
    assert "pg_trigger_depth() < 2" in guard
    assert PlatformTaskSourceEvent.__table__.c.run_id.type.length == 64


@pytest.mark.parametrize(
    "version,source,path",
    (
        ("v1", "platform-task-source/v1", "task_transition"),
        ("v2", "platform-confirmation-source/v1", "confirmation_transition"),
        ("v3", "platform-valuation-source/v1", "valuation_transition"),
        ("v4", "platform-corporate-source/v1", "corporate_transition"),
        ("v5", "platform-comparison-source/v1", "comparison_transition"),
    ),
)
def test_delivery_families_remain_exactly_paired_and_snapshot_references_bound(
    version, source, path
):
    guard = migration()["DELIVERY_GUARD"]
    assert f"NEW.contract='platform-task-delivery/{version}'" in guard
    assert f"source.contract='{source}'" in guard
    assert f"event.snapshot->'{path}'->>'source_fingerprint'" in guard
    field = "source" if version == "v1" else "source_projection"
    assert f"event.snapshot->'{path}'->'{field}'->>'id'" in guard
    assert "require_platform_incident_lock()" in guard
    assert "event.event_type != 'observed'" in guard
    assert "NEW.recorded_at < source.captured_at" in guard


def test_pair_scope_captures_normal_original_accounts_binding_policy_and_identity():
    context = function(migration()["UPGRADE_SQL"], "platform_comparison_source_context")
    for text in (
        "current_database() !~ '(^|_)test(_|$)'",
        "strategy.id=benchmark.id",
        "strategy.role IS DISTINCT FROM 'strategy'",
        "benchmark.role IS DISTINCT FROM 'benchmark'",
        "strategy.data_mode IS DISTINCT FROM 'fixture'",
        "benchmark.data_mode IS DISTINCT FROM 'fixture'",
        "strategy.binding->>'pair_id'",
        "benchmark.binding->>'pair_id'",
        "strategy.binding_hash",
        "platform_task_source_identifier(to_jsonb(strategy.instrument_id),'instrument',false)",
        "benchmark.binding_hash",
        "pair.policy_hash",
        "strategy.initial_cash IS DISTINCT FROM benchmark.initial_cash",
        "strategy.created_at IS DISTINCT FROM pair.created_at",
        "strategy.release_id IS DISTINCT FROM benchmark.release_id",
        "benchmark.binding->'benchmark'->'strategy_decision'",
        "pg_timezone_names",
        "identity.verification_status IS DISTINCT FROM 'fixture'",
        "identity.venue IS DISTINCT FROM 'TEST'",
        "platform_task_source_utc(pair.created_at::text)",
    ):
        assert text in context


def test_both_head_and_each_accounts_global_watermark_are_selected_not_approximated():
    side = function(migration()["UPGRADE_SQL"], "platform_comparison_source_side")
    for text in (
        "coalesce(max(sequence),0)",
        "WHERE simulation_facts.account_id=account.id",
        "maximum IS DISTINCT FROM account.revision",
        "head.result_hash IS DISTINCT FROM account.state_hash",
        "WHERE account_valuations.account_id=account.id",
        "AND sequence=watermark",
        "report.account_revision>account.revision",
        "report.known_at<=report.recorded_at",
        "report.input_hash",
        "report.manifest_hash",
        "report.payload_hash",
    ):
        assert text in side
    assert "WHERE sequence=watermark" not in side
    assert "report.status='complete'" not in side
    valuation_select = side[side.index("SELECT coalesce(max(sequence),0) INTO watermark") :]
    assert "sequence=account.revision" not in valuation_select
    assert "CASE WHEN watermark>0 THEN report.id END" in side


def test_dynamic_blockers_match_original_shape_not_full_jobs_or_healthy_rows():
    side = function(migration()["UPGRADE_SQL"], "platform_comparison_source_side")
    assert "IF FOUND AND source.status='blocked' THEN" in side
    assert "platform_valuation_source_reason(source.reason_code)" in side
    assert "'last_checked_at',platform_task_source_utc(source.last_checked_at::text)" in side
    assert (
        "'last_seen_revision',source.last_seen_revision,'last_report_id',source.last_report_id"
        in side
    )
    assert "'next_check_at',source.next_check_at" not in side
    assert "ELSE block" not in side


def test_capture_has_no_new_lock_io_or_fact_mutation_and_no_future_business_wall_gate():
    sql = migration()["UPGRADE_SQL"]
    for name in (
        "platform_comparison_source_project",
        "platform_comparison_source_side",
        "platform_comparison_source_context",
        "platform_comparison_source_validate_identity",
        "capture_platform_comparison_source",
    ):
        body = function(sql, name)
        assert "FOR UPDATE" not in body and "pg_advisory" not in body and "LOCK TABLE" not in body
        assert "require_platform_incident_lock" not in body
        assert "clock_timestamp()" not in body and "CURRENT_TIMESTAMP" not in body
        assert "INSERT INTO simulation_" not in body
    capture = function(sql, "capture_platform_comparison_source")
    assert "old_projection IS NOT DISTINCT FROM new_projection THEN RETURN NEW" in " ".join(
        capture.split()
    )
    assert "NEW.last_strategy_valuation_sequence<OLD.last_strategy_valuation_sequence" in capture
    assert "NEW.last_benchmark_revision<OLD.last_benchmark_revision" in capture
    assert capture.index("platform_comparison_source_validate_identity") < capture.index(
        "INSERT INTO platform_task_source_events"
    )
    assert "observed_context,old_projection,new_projection" in capture


def test_reason_enumeration_is_frozen_complete_and_no_incomplete_fault_relabel():
    module = migration()
    assert set(module["REASONS"]) == COMPARISON_REASON_CODES
    assert len(module["REASONS"]) == len(set(module["REASONS"]))
    reason = function(module["UPGRADE_SQL"], "platform_comparison_source_reason")
    assert "ELSE 'COMPARISON_REASON_UNRECOGNIZED'" in reason
    assert "LIKE" not in reason and "~" not in reason
    assert "'COMPARISON_INCOMPLETE'" in reason
    assert "'status',platform_task_source_enum" in module["UPGRADE_SQL"]


def test_downgrade_refuses_new_history_and_long_keys_before_any_discard_or_shrink():
    sql = migration()["DOWNGRADE_SQL"]
    refusal = sql.index("RAISE EXCEPTION 'cannot discard immutable comparison source history'")
    assert "WHERE contract='platform-comparison-source/v1'" in sql[:refusal]
    assert "WHERE contract='platform-task-delivery/v5'" in sql[:refusal]
    assert "WHERE length(run_id)>36" in sql[:refusal]
    assert refusal < sql.index("DROP TRIGGER comparison_source_capture")
    assert refusal < sql.index("ALTER COLUMN run_id TYPE varchar(36)")
    assert "DELETE FROM platform_task_source_events" not in sql
    assert "UPDATE platform_task_source_events" not in sql


def test_models_close_ten_relations_six_receipts_and_original_defaults():
    assert ALL_SOURCE_RELATIONS == (
        "research_runs",
        "research_attempts",
        "backtest_runs",
        "backtest_attempts",
        "confirmation_runs",
        "confirmation_attempts",
        "valuation_jobs",
        "action_jobs",
        "comparison_jobs",
        "decision_windows",
    )
    marker = PlatformComparisonSourceCapture.__table__
    assert set(marker.c.keys()) == {"singleton", "contract", "started_at"}
    compiled = str(CreateTable(marker).compile(dialect=postgresql.dialect()))
    assert "CHECK (singleton IS TRUE)" in compiled
    assert any(
        item.name.endswith("comparison_capture_singleton")
        for item in marker.constraints
        if isinstance(item, CheckConstraint)
    )
    assert any(
        item.name.endswith("comparison_capture_contract")
        for item in marker.constraints
        if isinstance(item, CheckConstraint)
    )
    assert "platform-comparison-source/v1" in compiled
    for model, name in (
        (PlatformTaskSourceEvent, "task_source_contract"),
        (PlatformTaskSourceDelivery, "delivery_contract"),
    ):
        check = next(
            str(item.sqltext)
            for item in model.__table__.constraints
            if isinstance(item, CheckConstraint) and item.name.endswith(name)
        )
        assert (
            "comparison" in check and "decision" in check
            if name == "task_source_contract"
            else "platform-task-delivery/v5" in check and "platform-task-delivery/v6" in check
        )
    assert (
        PlatformTaskSourceEvent.__table__.c.contract.server_default.arg == "platform-task-source/v1"
    )
    assert (
        PlatformTaskSourceDelivery.__table__.c.contract.server_default.arg
        == "platform-task-delivery/v1"
    )
