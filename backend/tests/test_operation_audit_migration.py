"""Inert new DDL inventory; actual SQL execution is a separate opted-in PG case."""

import importlib.util
import re
from pathlib import Path
from types import SimpleNamespace

from sqlalchemy import ForeignKeyConstraint, UniqueConstraint
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateTable

from laicai.execution.models import SimulationCommand
from laicai.platform.operation_audit_models import OperationAuditEvent
from laicai.research.strategies.models import StrategyCommand

PATH = Path(__file__).resolve().parents[1] / "migrations/versions/0049_operation_audit.py"


def migration():
    spec = importlib.util.spec_from_file_location("operation_audit_migration", PATH)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


def test_normal_successor_has_only_explicit_execute_entrypoints(monkeypatch):
    module = migration()
    assert module.revision == "0049_operation_audit"
    assert module.down_revision == "0048_stock_share_evidence"
    assert module.branch_labels is module.depends_on is None
    calls = []
    monkeypatch.setattr(module, "op", SimpleNamespace(execute=calls.append))
    module.upgrade()
    module.downgrade()
    assert calls == [module.UPGRADE_SQL, module.DOWNGRADE_SQL]


def test_one_table_one_identity_eight_triggers_without_global_chain_or_backfill():
    sql = migration().UPGRADE_SQL
    assert re.findall(r"CREATE TABLE ([a-z_]+)", sql) == ["platform_operation_audit_events"]
    assert sql.count("GENERATED ALWAYS AS IDENTITY") == 1
    assert len(re.findall(r"CREATE (?:CONSTRAINT )?TRIGGER ", sql)) == 8
    for forbidden in (
        "advisory",
        "previous_id",
        "CREATE EXTENSION",
        "FOR UPDATE",
        "FOR SHARE",
        "DISABLE TRIGGER",
        "CASCADE",
        "INSERT INTO platform_operation_audit_events SELECT",
    ):
        assert forbidden.casefold() not in sql.casefold()
    assert "DEFERRABLE INITIALLY DEFERRED" in sql
    assert "pg_trigger_depth() != 2" in sql
    assert "clock_timestamp()" in sql and "gen_random_uuid()" in sql


def test_source_pending_null_variants_and_original_metadata_are_protected():
    sql = migration().UPGRADE_SQL
    assert "OLD.response IS NULL OR OLD.response='null'::jsonb" in sql
    assert "NEW.response != 'null'::jsonb" in sql
    for field in ("key", "operation", "request_hash", "created_at"):
        assert f"NEW.{field} IS DISTINCT FROM OLD.{field}" in sql
    assert "strategy command must start pending" in sql
    assert "IF TG_OP='DELETE'" in sql
    assert "operation_audit_strategy_truncate BEFORE TRUNCATE" in sql
    assert "operation_audit_simulation_truncate BEFORE TRUNCATE" in sql


def test_model_and_sql_match_private_source_constraints_and_no_public_key_field():
    assert (StrategyCommand.__tablename__, SimulationCommand.__tablename__) == (
        "strategy_commands",
        "simulation_commands",
    )
    table = OperationAuditEvent.__table__
    sql = migration().UPGRADE_SQL
    compiled = str(CreateTable(table).compile(dialect=postgresql.dialect()))
    assert table.c.ordinal.identity.always is True
    assert table.c.ordinal.identity.maxvalue == 9_007_199_254_740_991
    assert "GENERATED ALWAYS AS IDENTITY" in compiled
    assert "source_digest" in table.c and table.c.source_ref.server_default is not None
    for constraint in table.constraints:
        assert constraint.name and len(constraint.name.encode()) <= 63
        assert f"CONSTRAINT {constraint.name}" in sql
    unique = {
        tuple(column.name for column in item.columns)
        for item in table.constraints
        if isinstance(item, UniqueConstraint)
    }
    assert unique == {
        ("ordinal",),
        ("source_ref",),
        ("strategy_command_key",),
        ("simulation_command_key",),
    }
    foreign = [item for item in table.constraints if isinstance(item, ForeignKeyConstraint)]
    assert {tuple(part.target_fullname for part in item.elements) for item in foreign} == {
        ("strategy_commands.key",),
        ("simulation_commands.key",),
    }


def test_actor_context_is_transaction_only_explicit_and_honest_by_default():
    sql = migration().UPGRADE_SQL
    assert "current_setting('laicai.operation_audit_actor',true)" in sql
    assert "ARRAY['channel','kind']" in sql
    assert "'kind','local_program','channel','local_program'" in sql
    for field in ("request_body", "cookie", "password", "request_headers", "client_ip"):
        assert field not in sql.casefold()


def test_projection_uses_original_commands_facts_pair_and_distinct_version_domains():
    sql = migration().UPGRADE_SQL
    for required in (
        "FROM strategy_commands WHERE key=source_key",
        "FROM simulation_commands WHERE key=source_key",
        "FROM simulation_facts WHERE command_key=source.key",
        "WHERE benchmark_account_id=account.id",
        "identifier := strategy.id",
        "'draft_revision',response->>'draft_id'",
        "'release_version'",
        "'validation_result_saved'",
    ):
        assert required in sql
    assert "number-1" not in sql and "recorded_at >= occurred_at" not in sql
    assert "LANGUAGE plpgsql VOLATILE" in sql  # source reads must see the completing command


def test_downgrade_refuses_retained_history_and_never_discards_source_commands():
    sql = migration().DOWNGRADE_SQL
    assert "IF EXISTS(SELECT 1 FROM platform_operation_audit_events)" in sql
    assert sql.index("IF EXISTS") < sql.index("DROP TABLE")
    assert re.findall(r"DROP TABLE ([a-z_]+)", sql) == ["platform_operation_audit_events"]
    for forbidden in (
        "DROP TABLE strategy_commands",
        "DROP TABLE simulation_commands",
        "CASCADE",
        "TRUNCATE",
        "DELETE FROM",
    ):
        assert forbidden not in sql
