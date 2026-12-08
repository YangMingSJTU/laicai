"""Offline 0039 DDL/guard inspection; never connects, migrates or runs a Worker."""

import ast
import re
import runpy
from pathlib import Path

import pytest
from pydantic import ValidationError
from sqlalchemy import CheckConstraint
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateTable
from test_decision_source_contract import row as decision_row

from laicai.platform.decision_source_contract import (
    DECISION_REASON_CODES,
    STABLE_CONTEXT_FIELDS,
    DecisionContext,
    DecisionWindowState,
)
from laicai.platform.decision_source_models import PlatformDecisionSourceCapture
from laicai.platform.task_source_delivery_models import PlatformTaskSourceDelivery
from laicai.platform.task_source_models import (
    ALL_SOURCE_RELATIONS,
    COMPARISON_SOURCE_RELATIONS,
    DECISION_SOURCE_RELATIONS,
    SOURCE_RELATIONS,
    PlatformTaskSourceEvent,
)

ROOT = Path(__file__).resolve().parents[2]
VERSIONS = ROOT / "backend" / "migrations" / "versions"


def migration():
    return runpy.run_path(str(VERSIONS / "0039_decision_source_events.py"))


def function(sql, name):
    match = re.search(r"CREATE (?:OR REPLACE )?FUNCTION " + name + r"\([\s\S]*?\$\$;", sql)
    assert match is not None, name
    return match.group()


def test_normal_revision_and_entrypoints_emit_only_frozen_sql(monkeypatch):
    module = migration()
    assert module["revision"] == "0039_decision_source_events"
    assert module["down_revision"] == "0038_comparison_source_events"
    assert module["branch_labels"] is module["depends_on"] is None
    statements = []
    monkeypatch.setattr(module["op"], "execute", statements.append)
    module["upgrade"]()
    module["downgrade"]()
    assert statements == [module["UPGRADE_SQL"], module["DOWNGRADE_SQL"]]


def test_previous_five_family_guards_remain_frozen_and_downgrade_restores_them():
    module = migration()
    parent = runpy.run_path(str(VERSIONS / "0038_comparison_source_events.py"))
    for name in ("SOURCE_GUARD", "DELIVERY_GUARD"):
        assert module["PREVIOUS_" + name] == parent[name]
        assert parent[name] in module["DOWNGRADE_SQL"]
    source = parent["SOURCE_GUARD"]
    old_body = source[
        source.index("    IF NEW.contract = 'platform-task-source/v1'") : source.index(
            "    ELSE RAISE EXCEPTION 'task source contract invalid'"
        )
    ]
    assert old_body in module["SOURCE_GUARD"]


def test_marker_and_three_triggers_do_not_modify_financial_or_decision_history():
    sql = migration()["UPGRADE_SQL"]
    assert sql.count("CREATE TABLE ") == 1
    assert "CREATE TABLE platform_decision_source_capture" in sql
    assert sql.count("CREATE TRIGGER ") == 3
    assert "decision_source_capture AFTER INSERT OR UPDATE ON decision_windows" in sql
    assert "immutable_history BEFORE UPDATE OR DELETE ON platform_decision_source_capture" in sql
    assert "immutable_truncate BEFORE TRUNCATE ON platform_decision_source_capture" in sql
    assert "INSERT INTO platform_decision_source_capture(singleton) VALUES(true)" in sql
    assert "INSERT INTO platform_task_source_events(" in sql
    assert "FROM decision_windows WHERE" in sql
    assert not re.search(
        r"(?:UPDATE|DELETE FROM|ALTER TABLE|INSERT INTO) "
        r"(?:decision_windows|decision_receipts|simulation_accounts|simulation_facts|"
        r"simulation_commands|account_valuations|account_comparisons)\b",
        sql,
    )
    assert "CREATE EXTENSION" not in sql and "DISABLE TRIGGER" not in sql


def test_runtime_functions_have_no_platform_or_account_locks_and_no_source_io():
    sql = migration()["UPGRADE_SQL"]
    for name in (
        "platform_decision_source_context",
        "platform_decision_source_validate_identity",
        "platform_decision_source_validate_edge",
        "capture_platform_decision_source",
    ):
        body = function(sql, name)
        assert "FOR UPDATE" not in body
        assert "FOR SHARE" not in body
        assert "pg_advisory" not in body
        assert "require_platform_incident_lock" not in body
        assert "procrastinate" not in body
        assert "http" not in body
    assert "LOCK TABLE decision_windows IN SHARE ROW EXCLUSIVE MODE" in sql
    assert sql.count("pg_advisory_xact_lock") == 1


def test_row_projection_is_exact_seven_controlled_fields_not_calendar_or_private_input():
    body = function(migration()["UPGRADE_SQL"], "platform_decision_source_project")
    fields = set(re.findall(r"'([a-z_]+)',(?:r->|platform_|CASE)", body))
    assert fields == set(DecisionWindowState.model_fields)
    assert (
        not {"calendar", "account_id", "resume_fact_id", "payload", "command_key", "token"} & fields
    )
    assert "platform_decision_source_reason" in body
    assert "platform_task_source_utc(r->>'last_checked_at')" in body
    assert "platform_task_source_utc(r->>'next_check_at')" in body


def test_context_is_original_window_binding_plus_registered_prefix_and_narrow_receipt():
    body = function(migration()["UPGRADE_SQL"], "platform_decision_source_context")
    assert len(STABLE_CONTEXT_FIELDS) == 19
    assert len(DecisionContext.model_fields) == 23
    for field in DecisionContext.model_fields:
        assert "'" + field + "'" in body
    assert "resume.payload->'proof'->'calendar' IS DISTINCT FROM decision.calendar" in body
    assert "resume.processed_at>decision.created_at" in body
    assert "account.release_id IS DISTINCT FROM decision.release_id" in body
    assert "account.role IS DISTINCT FROM 'strategy'" in body
    assert "current_database() !~ '(^|_)test(_|$)'" in body
    assert body.index("'instrument',false") < body.index("SELECT * INTO identity FROM instruments")
    assert "identity.verification_status IS DISTINCT FROM 'fixture'" in body
    assert "identity.venue IS DISTINCT FROM 'TEST'" in body
    assert "pg_timezone_names" in body
    assert "'calendar',decision.calendar" not in body
    assert "'binding',account.binding" not in body


def test_pending_resume_is_only_exact_one_fact_case_and_never_demands_current_command():
    body = function(migration()["UPGRADE_SQL"], "platform_decision_source_context")
    assert "ORDER BY sequence DESC LIMIT 1" in body
    assert "prefix.sequence=account.revision AND prefix.result_hash=account.state_hash" in body
    assert "prefix.sequence=account.revision+1 AND prefix.id=resume.id" in body
    assert "prefix.operation='resume' AND prefix.previous_hash=account.state_hash" in body
    assert "prefix.sequence<resume.sequence" in body
    assert "FROM simulation_commands" not in body
    assert "10000" not in body
    assert "'head_revision'" not in body
    assert "'head_state_hash'" not in body
    assert "'prefix_revision',prefix.sequence" in body


def test_no_trade_anchor_binds_original_receipt_scope_prefix_and_consumption_not_later_check():
    body = function(migration()["UPGRADE_SQL"], "platform_decision_source_context")
    assert "IF decision.status='no_trade' THEN" in body
    assert "FROM decision_receipts WHERE window_id=decision.id" in body
    for guard in (
        "receipt.account_id IS DISTINCT FROM account.id",
        "receipt.resume_fact_id IS DISTINCT FROM resume.id",
        "receipt.release_id IS DISTINCT FROM decision.release_id",
        "receipt.decision_close IS DISTINCT FROM decision.decision_close",
        "receipt.account_revision<resume.sequence OR receipt.account_revision>prefix.sequence",
        "receipt.consumed_at<decision.window_start OR receipt.consumed_at>=decision.window_end",
        "receipt.consumed_at>decision.last_checked_at",
        "f.sequence=receipt.account_revision AND f.result_hash=receipt.state_hash",
    ):
        assert guard in body
    assert "'consumed_at',platform_task_source_utc(receipt.consumed_at::text)" in body
    assert "'payload',receipt.payload" not in body


def test_no_wall_clock_guard_blocks_synthetic_writer_or_confuses_check_with_consumption():
    body = function(migration()["UPGRADE_SQL"], "platform_decision_source_validate_identity")
    assert "clock_timestamp()" not in body
    assert "CURRENT_TIMESTAMP" not in body and "now()" not in body
    assert "checked>=end_at" in body  # active-only branch
    assert "status IN ('submitted','no_trade') AND checked<start_at" in body
    assert "status IN ('submitted','no_trade') AND checked>=end_at" not in body
    assert "('WINDOW_EXPIRED','DECISION_WINDOW_EXPIRED') AND checked<end_at" in body
    assert "REGISTERED_VALIDITY_EXPIRED" in body
    assert "checked<created" in body
    assert "after_row AND ((status='no_trade')" in body


def test_terminal_same_clock_successor_edge_is_allowed_but_no_recovery_or_clock_regression():
    body = function(migration()["UPGRADE_SQL"], "platform_decision_source_validate_edge")
    assert "new_row->'last_checked_at' IS DISTINCT FROM old_row->'last_checked_at'" in body
    assert "(new_row->>'last_checked_at')::timestamptz<" in body
    assert "(new_row->>'last_checked_at')::timestamptz<=" not in body
    assert "new_row->'status' IS DISTINCT FROM old_row->'status'" in body
    assert "new_row->'reason_code' IS DISTINCT FROM old_row->'reason_code'" in body
    assert "new_row->'order_id' IS DISTINCT FROM old_row->'order_id'" in body
    assert "old_row->'successor_reason_code' IS DISTINCT FROM 'null'::jsonb" in body
    capture = function(migration()["UPGRADE_SQL"], "capture_platform_decision_source")
    assert "old_projection IS NOT DISTINCT FROM new_projection THEN RETURN NEW" in capture
    assert (
        "platform_decision_source_validate_identity(old_projection,observed_context,false)"
        in capture
    )


def test_reason_sql_is_exact_closed_inventory_and_unknown_never_echoes_raw_text():
    module = migration()
    assert frozenset(module["REASONS"]) == DECISION_REASON_CODES
    assert len(module["REASONS"]) == len(set(module["REASONS"]))
    function_sql = function(module["UPGRADE_SQL"], "platform_decision_source_reason")
    assert "ELSE 'DECISION_REASON_UNRECOGNIZED'" in function_sql
    assert "LIKE" not in function_sql and "regexp" not in function_sql
    assert "REASONS_PLACEHOLDER" not in function_sql
    # Audit actual literal exceptions, not an uncontrolled runtime prefix allowlist.
    names = {"AccountConflict", "DecisionRejected", "ResumeRejected", "SignalRejected"}
    # 0039's immutable vocabulary predates current creation/name validation.
    # These exact new shared/factory errors intentionally project to its fixed
    # unrecognized alias; they are not additional public decision reason labels.
    unprojected = {
        "accounts.py": {
            "account_gate": {"ACCOUNT_SCOPE_MISMATCH"},
            "_create_account": {
                "INVALID_INITIAL_STATE",
                "INVALID_ACCOUNT_NAME",
                "CREATION_SUBJECT_MISMATCH",
            },
        },
        "decision_jobs.py": {"formal_for_window": {"DECISION_FORMAL_IDENTITY_INVALID"}},
    }
    audited_unprojected = set()
    for filename in ("accounts.py", "decision_jobs.py", "resume_gate.py", "signals.py"):
        tree = ast.parse(
            (ROOT / "backend/src/laicai/execution" / filename).read_text(encoding="utf-8")
        )
        for owner in tree.body:
            if not isinstance(owner, ast.FunctionDef):
                continue
            raised = {
                node.args[0].value
                for node in ast.walk(owner)
                if isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id in names
                and node.args
                and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[0].value, str)
            }
            fixed_aliases = unprojected.get(filename, {}).get(owner.name, set())
            assert fixed_aliases <= raised
            assert not fixed_aliases & DECISION_REASON_CODES
            assert raised <= DECISION_REASON_CODES | fixed_aliases
            audited_unprojected |= raised & fixed_aliases
    assert audited_unprojected == set().union(
        *(codes for owners in unprojected.values() for codes in owners.values())
    )

    # Signals and order guards propagate these native closed errors rather than
    # wrapping every one in a SIGNAL_/RESUME_ prefix. Freeze exact words only.
    base = ROOT / "backend/src/laicai"
    paths = (
        "execution/corporate_actions.py",
        "execution/corporate_sources.py",
        "execution/corporate_service.py",
        "research/strategies/registry.py",
    )
    nodes = [ast.parse((base / path).read_text(encoding="utf-8")) for path in paths]
    readiness = ast.parse((base / "execution/readiness.py").read_text(encoding="utf-8"))
    nodes.extend(
        node
        for node in readiness.body
        if isinstance(node, ast.FunctionDef) and node.name in {"_common", "_actions"}
    )
    native = {
        node.value
        for tree in nodes
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and re.fullmatch(r"[A-Z][A-Z0-9]*_[A-Z0-9_]+", node.value)
    }
    # Corporate refresh's created-account early return is a not_started result,
    # not a decision-window error and not a public 0039 vocabulary extension.
    assert native - DECISION_REASON_CODES == {"SIMULATION_NOT_ACTIVATED"}


@pytest.mark.parametrize(
    "raw",
    [
        "ACCOUNT_SCOPE_MISMATCH",
        "INVALID_INITIAL_STATE",
        "INVALID_ACCOUNT_NAME",
        "CREATION_SUBJECT_MISMATCH",
        "SIMULATION_NOT_ACTIVATED",
        "DECISION_FORMAL_IDENTITY_INVALID",
        "SERVER_SECRET_UNKNOWN",
        "DECISION_FAKE_PREFIX",
    ],
)
def test_current_unrecognized_errors_stay_a_fixed_alias_not_new_public_labels(raw):
    module = migration()
    assert raw not in module["REASONS"] and raw not in DECISION_REASON_CODES
    sql = function(module["UPGRADE_SQL"], "platform_decision_source_reason")
    assert "ELSE 'DECISION_REASON_UNRECOGNIZED'" in sql
    assert "ELSE value" not in sql and "LIKE" not in sql
    assert raw not in sql
    with pytest.raises(ValidationError):
        DecisionWindowState.model_validate(decision_row(reason=raw))
    projected = DecisionWindowState.model_validate(
        decision_row(reason="DECISION_REASON_UNRECOGNIZED")
    )
    assert projected.reason_code == "DECISION_REASON_UNRECOGNIZED"


@pytest.mark.parametrize(
    "version,source,path",
    (
        ("v1", "platform-task-source/v1", "task_transition"),
        ("v2", "platform-confirmation-source/v1", "confirmation_transition"),
        ("v3", "platform-valuation-source/v1", "valuation_transition"),
        ("v4", "platform-corporate-source/v1", "corporate_transition"),
        ("v5", "platform-comparison-source/v1", "comparison_transition"),
        ("v6", "platform-decision-source/v1", "decision_transition"),
    ),
)
def test_delivery_contracts_pair_exactly_and_link_original_source_id_fingerprint(
    version, source, path
):
    body = migration()["DELIVERY_GUARD"]
    assert f"NEW.contract='platform-task-delivery/{version}'" in body
    assert f"source.contract='{source}'" in body
    assert f"event.snapshot->'{path}'->>'source_fingerprint'" in body
    field = "source" if version == "v1" else "source_projection"
    assert f"event.snapshot->'{path}'->'{field}'->>'id'" in body
    assert "NEW.source_event_id::text" in body
    assert "require_platform_incident_lock" in body


def test_hash_key_branch_only_expands_for_comparison_and_decision_families():
    guard = migration()["SOURCE_GUARD"]
    assert (
        "NEW.contract IN ('platform-comparison-source/v1','platform-decision-source/v1')" in guard
    )
    assert "to_jsonb(NEW.run_id),'hash',false" in guard
    assert (
        "ELSE\n        PERFORM platform_task_source_identifier(to_jsonb(NEW.run_id),'uuid',false)"
        in guard
    )
    assert "NEW.run_id IS DISTINCT FROM NEW.\"after\"->>'id'" in guard
    assert 'platform_decision_source_validate_edge(NEW."before",NEW."after")' in guard
    assert "pg_trigger_depth() < 2" in guard


def test_current_model_matrix_is_ten_relations_without_repurposing_old_families():
    constraints = {
        value.name.removeprefix("ck_platform_task_source_events_"): str(value.sqltext)
        for value in PlatformTaskSourceEvent.__table__.constraints
        if isinstance(value, CheckConstraint)
    }
    assert len(ALL_SOURCE_RELATIONS) == 10
    assert len(SOURCE_RELATIONS) == 4
    assert COMPARISON_SOURCE_RELATIONS == ("comparison_jobs",)
    assert DECISION_SOURCE_RELATIONS == ("decision_windows",)
    assert "platform-task-source/v1" in constraints["task_source_contract"]
    assert "platform-decision-source/v1" in constraints["task_source_contract"]
    assert (
        "'research_runs','backtest_runs') AND context IS NULL" in constraints["task_source_context"]
    )
    assert "source_relation = 'decision_windows'" in constraints["task_source_context"]
    assert PlatformTaskSourceEvent.__table__.c.run_id.type.length == 64
    delivery = " ".join(
        str(value.sqltext)
        for value in PlatformTaskSourceDelivery.__table__.constraints
        if isinstance(value, CheckConstraint)
    )
    assert "'platform-task-delivery/v6'" in delivery
    assert "'platform-task-delivery/v1'" in delivery


def test_marker_model_matches_sql_and_downgrade_refuses_new_history_without_shrinking_hash_keys():
    ddl = str(
        CreateTable(PlatformDecisionSourceCapture.__table__).compile(dialect=postgresql.dialect())
    )
    assert "platform_decision_source_capture" in ddl
    assert "decision_capture_singleton" in ddl
    assert "decision_capture_contract" in ddl
    assert "platform-decision-source/v1" in ddl
    down = migration()["DOWNGRADE_SQL"]
    assert "WHERE contract='platform-decision-source/v1'" in down
    assert "WHERE contract='platform-task-delivery/v6'" in down
    assert down.index("cannot discard immutable decision source history") < down.index(
        "DROP TRIGGER"
    )
    assert "ALTER COLUMN run_id" not in down
    assert "platform-comparison-source/v1" in down
    assert "'comparison_jobs'" in down
    assert "DROP TABLE decision_windows" not in down
    assert "DROP TABLE decision_receipts" not in down
