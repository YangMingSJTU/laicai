"""Static migration/metadata checks only; these do not prove PostgreSQL behavior."""

import importlib.util
import re
from pathlib import Path
from unittest.mock import Mock

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateTable

from laicai.platform import alerts
from laicai.platform.task_source_models import (
    CONTRACT,
    SOURCE_RELATIONS,
    PlatformTaskSourceCapture,
    PlatformTaskSourceEvent,
)

PATH = Path(__file__).resolve().parents[1] / "migrations/versions/0030_task_source_events.py"
# Historical SQL stays independent of subsequent read-only projection fixes.
FROZEN_0030_REASON_ALIASES = {
    "DELIVERY_LEASE_EXPIRED": "LEASE_EXPIRED",
    "PROCESSING_LEASE_EXPIRED": "LEASE_EXPIRED",
    "WORKER_LEASE_EXPIRED": "LEASE_EXPIRED",
    "CALENDAR_NOT_APPROVED": "SOURCE_NOT_VERIFIED",
    "PROVIDER_NOT_REGISTERED": "SOURCE_NOT_VERIFIED",
    "EXECUTION_DATA_NOT_APPROVED": "SOURCE_NOT_VERIFIED",
    "SOURCE_NOT_VERIFIED": "SOURCE_NOT_VERIFIED",
    "FORMAL_SNAPSHOT_REQUIRED": "INPUT_NOT_READY",
    "SNAPSHOT_NOT_SEALED": "INPUT_NOT_READY",
    "INCOMPLETE_BAR": "INPUT_NOT_READY",
    "TRADING_DAY_GAP": "INPUT_NOT_READY",
    "STRATEGY_NOT_RUNNING": "INSTANCE_REVISION_CHANGED",
    "FROZEN_STRATEGY_UNAVAILABLE": "FROZEN_ENVIRONMENT_UNAVAILABLE",
    "FROZEN_STRATEGY_MISMATCH": "FROZEN_ENVIRONMENT_UNAVAILABLE",
    "CALCULATION_FAILED": "PROCESSING_FAILED",
    **{
        code: "INVALID_FROZEN_INPUT"
        for code in (
            "FUTURE_INPUT",
            "SEALED_INPUT_MISMATCH",
            "SNAPSHOT_MEMBERSHIP_MISMATCH",
            "REGISTERED_REQUEST_INVALID",
            "REGISTERED_RELEASE_INVALID",
            "REGISTERED_CALENDAR_INVALID",
            "REGISTERED_CONFIG_INVALID",
            "REGISTERED_WINDOW_INVALID",
            "REGISTERED_WINDOW_MISMATCH",
            "REGISTERED_CONTEXT_MISMATCH",
            "REGISTERED_VALIDITY_EXPIRED",
            "DAY_ALREADY_EFFECTIVE",
            "BATCH_RUN_CONTEXT_MISMATCH",
            "REPORT_CONTEXT_MISMATCH",
            "DATASET_TIMING_MISMATCH",
            "DATASET_INTERVAL_MISMATCH",
            "CALENDAR_COVERAGE_EXPIRED",
        )
    },
}
CURRENT_READER_ALIAS_EXTENSIONS = {
    "CONFIRMATION_TRANSIENT_FAILURE": "SOURCE_TEMPORARILY_UNAVAILABLE",
}


@pytest.fixture
def migration():
    spec = importlib.util.spec_from_file_location("task_source_migration_test", PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def function(sql, name):
    return re.search(rf"CREATE FUNCTION {name}\(.*?\$\$(.*?)\$\$;", sql, re.S).group(1)


def json_object_keys(sql):
    """Read explicit jsonb_build_object arguments, not JSON/SQL runtime results."""
    result = []
    for match in re.finditer(r"jsonb_build_object\(", sql):
        depth, brackets, quoted, start, arguments = 1, 0, False, match.end(), []
        index = start
        while index < len(sql):
            char = sql[index]
            if char == "'":
                if quoted and index + 1 < len(sql) and sql[index + 1] == "'":
                    index += 2
                    continue
                quoted = not quoted
            elif not quoted:
                depth += (char == "(") - (char == ")")
                brackets += (char == "[") - (char == "]")
                if depth == 0:
                    arguments.append(sql[start:index].strip())
                    break
                if char == "," and depth == 1 and brackets == 0:
                    arguments.append(sql[start:index].strip())
                    start = index + 1
            index += 1
        assert len(arguments) % 2 == 0
        keys = []
        for argument in arguments[::2]:
            assert re.fullmatch(r"'[a-z_]+'", argument)
            keys.append(argument[1:-1])
        assert len(keys) == len(set(keys))
        result.append(set(keys))
    return result


def test_normal_single_head_migration_and_sql_execution(migration, monkeypatch):
    assert migration.revision == "0030_task_source_events"
    assert migration.down_revision == "0029_alert_ledger"
    assert migration.branch_labels is migration.depends_on is None
    execute = Mock()
    monkeypatch.setattr(migration.op, "execute", execute)
    migration.upgrade()
    execute.assert_called_once_with(migration.UPGRADE_SQL)
    assert migration.UPGRADE_SQL.lstrip().startswith("CREATE TABLE platform_task_source_capture")


def test_schema_closes_contract_identity_operation_and_context(migration):
    sql = migration.UPGRADE_SQL
    assert sql.count("DEFAULT 'platform-task-source/v1'") == 2
    assert sql.count("CHECK(contract = 'platform-task-source/v1')") == 2
    assert "bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY" in sql
    assert "CHECK(id BETWEEN 1 AND 9007199254740991)" in sql
    assert "CHECK(operation IN ('insert','update'))" in sql
    assert "operation = 'insert' AND \"before\" IS NULL" in sql
    assert "operation = 'update' AND \"before\" IS NOT NULL" in sql
    assert "'research_runs','backtest_runs') AND context IS NULL" in sql
    assert "'research_attempts','backtest_attempts') AND context IS NOT NULL" in sql
    for relation in SOURCE_RELATIONS:
        assert f"AFTER INSERT OR UPDATE ON {relation}" in sql


def test_exact_row_fields_never_persist_whole_rows_or_parent_state(migration):
    project = function(migration.UPGRADE_SQL, "platform_task_source_project")
    attempt, common, research, dataset, backtest = json_object_keys(project)
    assert attempt == {
        "run_id",
        "number",
        "status",
        "reason_code",
        "queued_at",
        "started_at",
        "finished_at",
    }
    assert common | research == {
        "id",
        "status",
        "reason_code",
        "attempt",
        "created_at",
        "updated_at",
        "next_attempt_at",
        "lease_until",
        "observation_id",
        "snapshot_id",
        "instrument_id",
        "data_mode",
        "kind",
        "decision_date",
        "window_start",
        "window_end",
        "job_type",
        "release_id",
        "instance_revision",
    }
    assert len(common | research) == 19
    assert common | dataset | backtest == {
        "id",
        "status",
        "reason_code",
        "attempt",
        "created_at",
        "updated_at",
        "next_attempt_at",
        "lease_until",
        "report_id",
        "release_id",
        "dataset_id",
        "instrument_id",
        "data_mode",
    }
    assert len(common | dataset | backtest) == 13
    assert not set.union(attempt, common, research, dataset, backtest) & {
        "request",
        "environment",
        "token",
        "attempt_token",
        "queue_job_id",
        "parent",
    }
    assert "RETURN r;" not in project
    context = function(migration.UPGRADE_SQL, "platform_task_source_context")
    research_context, backtest_context = json_object_keys(context)
    assert research_context == {
        "job_type",
        "instrument_id",
        "data_mode",
        "kind",
        "decision_date",
        "window_start",
        "window_end",
        "release_id",
        "instance_revision",
    }
    assert backtest_context == {"release_id", "dataset_id", "instrument_id", "data_mode"}
    assert not (research_context | backtest_context) & {
        "status",
        "reason_code",
        "attempt",
        "created_at",
        "updated_at",
        "token",
    }
    assert "p.status" not in context and "p.attempt" not in context


def test_controlled_reason_vocabulary_is_exact_not_regex_approval(migration):
    assert set(migration.PUBLIC_REASONS) == alerts.REASON_CODES
    assert len(FROZEN_0030_REASON_ALIASES) == 32
    assert migration.REASON_ALIASES == FROZEN_0030_REASON_ALIASES
    assert alerts._ALIASES == FROZEN_0030_REASON_ALIASES | CURRENT_READER_ALIAS_EXTENSIONS
    assert set(migration.NON_FAILURE_REASONS) == {
        "INSUFFICIENT_SAMPLES",
        "OBSERVATION_ALREADY_EFFECTIVE",
        "USER_CANCELLED",
    }
    reason = function(migration.UPGRADE_SQL, "platform_task_source_reason")
    assert "WHEN value IS NULL THEN NULL" in reason
    assert "ELSE 'TASK_REASON_UNRECOGNIZED'" in reason
    assert "~" not in reason and "LIKE" not in reason
    for alias, canonical in migration.REASON_ALIASES.items():
        assert f"WHEN value = '{alias}' THEN '{canonical}'" in reason
    for alias in CURRENT_READER_ALIAS_EXTENSIONS:
        assert alias not in migration.REASON_ALIASES
        assert f"WHEN value = '{alias}'" not in reason


def test_unknown_enum_and_json_request_values_are_not_copied(migration):
    sql = migration.UPGRADE_SQL
    enum = function(sql, "platform_task_source_enum")
    assert "value = ANY(choices)" in enum and "ELSE 'unknown'" in enum
    job = function(sql, "platform_task_source_job_type")
    assert "jsonb_typeof(request->'job_type') = 'string'" in job
    assert "THEN 'registered_strategy_observation/v1' ELSE 'market_research'" in job
    release = function(sql, "platform_task_source_release")
    assert "jsonb_typeof(request->'release_id') = 'string'" in release
    assert "^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$" in release
    revision = function(sql, "platform_task_source_revision")
    assert "jsonb_typeof(request->'instance_revision') = 'number'" in revision
    assert "^[1-9][0-9]{0,15}$" in revision and "<= 9007199254740991" in revision


def test_identity_validation_closes_required_nullable_and_integer_boundaries(migration):
    sql = migration.UPGRADE_SQL
    identifier = function(sql, "platform_task_source_identifier")
    assert "value IS NULL OR value = 'null'::jsonb" in identifier
    assert "IF nullable THEN RETURN" in identifier
    assert "jsonb_typeof(value) IS DISTINCT FROM 'string'" in identifier
    assert "length(identifier) != 36" in identifier
    assert "length(identifier) != 64" in identifier
    assert "length(identifier) > 64" in identifier
    assert "^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$" in identifier
    assert "^[0-9a-f]{64}$" in identifier
    assert "^[A-Z][A-Z0-9_]{0,15}:[A-Za-z0-9._-]{1,47}$" in identifier
    assert "chr(10)" in identifier and "chr(13)" in identifier
    counter = function(sql, "platform_task_source_counter")
    assert "jsonb_typeof(value) IS DISTINCT FROM 'number'" in counter
    assert "^(0|[1-9][0-9]{0,15})$" in counter
    assert "< minimum" in counter and "> 9007199254740991" in counter
    validate = function(sql, "platform_task_source_validate_identity")
    for field, kind, nullable in (
        ("id", "uuid", "false"),
        ("run_id", "uuid", "false"),
        ("instrument_id", "instrument", "false"),
        ("dataset_id", "hash", "false"),
        ("release_id", "uuid", "false"),
        ("release_id", "uuid", "true"),
        ("observation_id", "hash", "true"),
        ("snapshot_id", "hash", "true"),
        ("report_id", "hash", "true"),
    ):
        assert f"r->'{field}','{kind}',{nullable}" in validate
    assert "parent->'instrument_id','instrument',false" in validate
    assert "parent->'release_id','uuid',false" in validate
    assert "parent->'release_id','uuid',true" in validate
    assert "parent->'dataset_id','hash',false" in validate
    assert "platform_task_source_counter(r->'number',1)" in validate
    assert "platform_task_source_counter(r->'attempt',0)" in validate
    for helper in (identifier, counter, validate):
        assert set(re.findall(r"RAISE EXCEPTION '([^']*)'", helper)) == {
            "task source identity invalid"
        }
        assert "RAISE EXCEPTION 'task source identity invalid'," not in helper
        assert "SELECT" not in helper and "FOR UPDATE" not in helper


def test_old_new_and_capture_time_context_validate_before_noop_or_sink_insert(migration):
    sql = migration.UPGRADE_SQL
    capture = function(sql, "capture_platform_task_source")
    context = capture.index("observed_context := platform_task_source_context")
    old = re.search(
        r"platform_task_source_validate_identity\(\s*"
        r"TG_TABLE_NAME,old_projection,observed_context\)",
        capture,
    ).start()
    new = capture.index(
        "platform_task_source_validate_identity(TG_TABLE_NAME,new_projection,observed_context)"
    )
    noop = capture.index("old_projection IS NOT DISTINCT FROM new_projection THEN RETURN NEW")
    assert context < old < noop and context < new < noop
    assert noop < capture.index("INSERT INTO platform_task_source_events")
    sink = function(sql, "guard_platform_task_source_insert")
    assert "platform_task_source_identifier(to_jsonb(NEW.run_id),'uuid',false)" in sink
    assert (
        'platform_task_source_validate_identity(NEW.source_relation,NEW."after",NEW.context)'
        in sink
    )
    assert re.search(
        r"platform_task_source_validate_identity\(\s*"
        r'NEW.source_relation,NEW\."before",NEW.context\)',
        sink,
    )
    assert sink.index("pg_trigger_depth() < 2") < sink.index("platform_task_source_identifier")


def test_utc_clocks_and_installation_marker_do_not_relabel_source_time(migration):
    sql = migration.UPGRADE_SQL
    utc = function(sql, "platform_task_source_utc")
    assert "AT TIME ZONE 'UTC'" in utc
    assert 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"' in utc
    assert sql.count("DEFAULT clock_timestamp()") == 2
    assert "SET LOCAL" not in sql and "CURRENT_TIMESTAMP" not in sql
    assert sql.index("INSERT INTO platform_task_source_capture") > sql.rindex(
        "CREATE TRIGGER task_source_capture"
    )
    assert not re.search(r"INSERT INTO platform_task_source_events\b.*?\bSELECT\b", sql, re.S)


def test_capture_skips_normalized_noops_rejects_key_changes_and_takes_no_new_locks(migration):
    sql = migration.UPGRADE_SQL
    capture = function(sql, "capture_platform_task_source")
    assert "old_projection IS NOT DISTINCT FROM new_projection THEN RETURN NEW" in capture
    assert "OLD.id IS DISTINCT FROM NEW.id" in capture
    assert (
        "OLD.run_id IS DISTINCT FROM NEW.run_id OR OLD.number IS DISTINCT FROM NEW.number"
        in capture
    )
    assert "to_jsonb(OLD)" in capture and "to_jsonb(NEW)" in capture
    assert "observed_context,old_projection,new_projection)" in capture
    for forbidden in ("pg_advisory", "FOR UPDATE", "FOR SHARE", "LOCK TABLE", "SET LOCAL"):
        assert forbidden not in sql


def test_direct_inserts_rewrites_and_truncates_are_closed(migration):
    sql = migration.UPGRADE_SQL
    guard = function(sql, "guard_platform_task_source_insert")
    assert "pg_trigger_depth() < 2" in guard
    assert "pg_trigger_depth() != 2" not in guard
    assert "BEFORE INSERT ON platform_task_source_events" in sql
    for table in ("platform_task_source_capture", "platform_task_source_events"):
        assert f"BEFORE UPDATE OR DELETE ON {table}" in sql
        assert f"BEFORE TRUNCATE ON {table}" in sql
    assert "SECURITY DEFINER" not in sql


def test_downgrade_quiesces_capture_then_refuses_any_history_before_drop(migration, monkeypatch):
    sql = migration.DOWNGRADE_SQL
    assert sql.index("LOCK TABLE research_runs,research_attempts") < sql.index("IF EXISTS")
    assert sql.index("LOCK TABLE platform_task_source_events") < sql.index("IF EXISTS")
    assert sql.index("cannot discard immutable task source history") < sql.index("DROP TRIGGER")
    assert set(re.findall(r"DROP TABLE ([a-z_]+)", sql)) == {
        "platform_task_source_events",
        "platform_task_source_capture",
    }
    assert "DELETE FROM" not in sql and "TRUNCATE" not in sql
    execute = Mock()
    monkeypatch.setattr(migration.op, "execute", execute)
    migration.downgrade()
    execute.assert_called_once_with(sql)


def test_orm_metadata_has_the_same_closed_schema_without_database_access():
    capture = PlatformTaskSourceCapture.__table__
    event = PlatformTaskSourceEvent.__table__
    assert set(capture.c.keys()) == {"singleton", "contract", "started_at"}
    assert set(event.c.keys()) == {
        "id",
        "contract",
        "source_relation",
        "run_id",
        "captured_at",
        "operation",
        "context",
        "before",
        "after",
    }
    assert CONTRACT == "platform-task-source/v1"
    assert event.c.id.identity.always and event.c.id.primary_key
    assert event.c.before.nullable and event.c.context.nullable and not event.c.after.nullable
    for table, clock in ((capture, "started_at"), (event, "captured_at")):
        assert table.c[clock].type.timezone
        assert str(table.c[clock].server_default.arg) == "clock_timestamp()"
    ddl = str(CreateTable(event).compile(dialect=postgresql.dialect()))
    assert "GENERATED ALWAYS AS IDENTITY" in ddl
    assert "9007199254740991" in ddl and CONTRACT in ddl
