"""Offline guards for current pair DDL; PostgreSQL execution is separate."""

import ast
import hashlib
import importlib.util
import io
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text
from sqlalchemy.dialects import postgresql
from test_forward_simulation_migration import migration


def helper():
    path = Path(__file__).parents[1] / "migrations/forward_simulation_pair_triggers.py"
    spec = importlib.util.spec_from_file_location("forward_pair_migration_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def original_function(filename, name):
    path = Path(__file__).parents[1] / "migrations/versions" / filename
    tree = ast.parse(path.read_text(encoding="utf-8"))
    upgrade = next(
        node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "upgrade"
    )
    sql = ast.literal_eval(upgrade.body[0].value.args[0])
    start = sql.index("CREATE FUNCTION " + name + "()")
    end = sql.index("END $$;", start) + len("END $$;")
    return sql[start:end].replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1)


def test_upgrade_replaces_pair_and_comparison_after_current_subject_guards(monkeypatch):
    module = migration()
    statements = []
    monkeypatch.setattr(module.op, "drop_constraint", lambda *args, **kwargs: None)
    monkeypatch.setattr(module.op, "create_check_constraint", lambda *args, **kwargs: None)
    monkeypatch.setattr(module.op, "execute", statements.append)
    monkeypatch.setattr(module.op, "f", lambda value: value)
    module.upgrade()
    assert tuple(statements) == module._contexts().UPGRADE_SQL + helper().UPGRADE_SQL
    assert "platform_forward_account_v8_valid" in statements[0]
    assert "validate_simulation_benchmark_pair" in statements[-2]
    assert "validate_account_comparison" in statements[-1]


def test_pending_policy_is_a_closed_definition_with_no_plan_or_economic_facts():
    sql = helper().UPGRADE_SQL[0]
    branch = sql[sql.index("IF NEW.policy->>'contract' = 'benchmark-pair/v2'") :]
    branch = branch[: branch.index("RETURN NEW;")]
    for guard in (
        "NEW.policy = jsonb_build_object(",
        "strategy.binding->>'initial_state' = 'created'",
        "benchmark.binding->>'initial_state' = 'created'",
        "strategy.binding->'benchmark' = jsonb_build_object(",
        "benchmark.binding->'benchmark' = jsonb_build_object(",
        "'strategy_decision', false, 'plan', NULL",
        "strategy.revision = 0 AND benchmark.revision = 0",
        "NOT EXISTS (SELECT 1 FROM simulation_facts",
        "WHERE account_id IN (strategy.id, benchmark.id))",
    ):
        assert guard in branch
    assert "'definition', definition" in branch
    assert "'plan', plan" not in branch
    assert "RAISE EXCEPTION" in branch


def test_internal_policy_requires_current_complete_plan_and_original_opening_hashes():
    sql = helper().UPGRADE_SQL[0]
    assert "NEW.policy->>'contract' = 'benchmark-pair/v1'" in sql
    assert "NEW.policy->>'strategy_binding_hash' = strategy.binding_hash" in sql
    assert "NEW.policy->>'benchmark_binding_hash' = benchmark.binding_hash" in sql
    assert "plan->>'contract' = 'benchmark-plan/v2'" in sql
    assert "plan->>'contract' = 'benchmark-plan/v1'" not in sql
    # Both required-key and extra-key rejection lists include planned_at.
    assert sql.count("'created_at', 'planned_at', 'rules'") == 2
    assert "jsonb_typeof(plan->'planned_at') = 'string'" in sql
    assert "(plan->>'created_at')::timestamptz = benchmark.created_at" in sql
    assert "(plan->>'planned_at')::timestamptz >= benchmark.created_at" in sql
    assert "plan->'proof'->'inputs'->'request'->>'timezone'" in sql


@pytest.mark.parametrize("index", [0, 1])
def test_both_trigger_paths_bind_actual_mode_and_full_frozen_subject(index):
    sql = helper().UPGRADE_SQL[index]
    assert "NOT platform_forward_account_v8_valid(strategy)" in sql
    assert "NOT platform_forward_account_v8_valid(benchmark)" in sql
    assert "strategy.data_mode IS DISTINCT FROM benchmark.data_mode" in sql
    assert "strategy.binding->'subject' IS DISTINCT FROM benchmark.binding->'subject'" in sql
    assert "strategy.data_mode <> 'fixture'" not in sql
    assert "strategy.instrument_id NOT LIKE 'TEST:%'" not in sql
    for prohibited in ("DISABLE TRIGGER", "DELETE FROM", "UPDATE simulation_", "DROP TRIGGER"):
        assert prohibited not in sql


def test_comparison_economic_and_watermark_checks_are_byte_preserved():
    old = original_function("0017_comparison_reports.py", "validate_account_comparison")
    current = helper().UPGRADE_SQL[1]
    boundary = "            IF (NEW.strategy_watermark > 0"
    assert current[current.index(boundary) :] == old[old.index(boundary) :]
    assert "NOT platform_forward_pair_v8_valid(pair, strategy, benchmark)" in current


def test_downgrade_restores_original_functions_before_dropping_subject_guards(monkeypatch):
    module = migration()
    statements = []
    monkeypatch.setattr(module.op, "execute", statements.append)
    monkeypatch.setattr(module.op, "drop_constraint", lambda *args, **kwargs: None)
    monkeypatch.setattr(module.op, "create_check_constraint", lambda *args, **kwargs: None)
    monkeypatch.setattr(module.op, "f", lambda value: value)
    module.downgrade()
    pair = helper()
    assert pair.DOWNGRADE_SQL == (
        original_function("0016_benchmark_pairs.py", "validate_simulation_benchmark_pair"),
        original_function("0017_comparison_reports.py", "validate_account_comparison"),
    )
    assert statements[2] == pair.DOWNGRADE_GUARD_SQL
    assert tuple(statements[3:5]) == pair.DOWNGRADE_SQL
    assert statements[5] == module._contexts().DOWNGRADE_SQL[0]
    assert "cannot downgrade current immutable benchmark history" in statements[2]
    assert "DELETE" not in statements[2] and "UPDATE" not in statements[2]


def test_original_pair_and_comparison_migrations_keep_their_original_bytes():
    versions = Path(__file__).parents[1] / "migrations/versions"
    for name, digest in helper().HISTORICAL_SHA256.items():
        assert hashlib.sha256((versions / name).read_bytes()).hexdigest() == digest


@pytest.mark.parametrize("index", range(8))
def test_current_upgrade_sql_has_no_implicit_sqlalchemy_parameters(index):
    module = migration()
    sql = (module._contexts().UPGRADE_SQL + helper().UPGRADE_SQL)[index]
    compiled = text(sql).compile(dialect=postgresql.dialect())
    assert compiled.params == {}, "op.execute must not invent an unprovided SQL parameter"


def test_offline_upgrade_retains_definition_boolean_instead_of_binding_null(monkeypatch):
    module = migration()
    output = io.StringIO()
    context = MigrationContext.configure(
        url="postgresql://", opts={"as_sql": True, "output_buffer": output}
    )
    monkeypatch.setattr(module, "op", Operations(context))
    module.upgrade()
    sql = output.getvalue()
    assert "definition jsonb := jsonb_build_object(" in sql
    assert "'same_initial_cash', true" in sql
    assert "'same_initial_cash', NULL" not in sql
    assert '"same_initial_cash"NULL' not in sql
