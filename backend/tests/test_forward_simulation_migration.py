"""0046 changes mode admission, not original immutable history or approvals."""

import hashlib
import importlib.util
import io
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations

from laicai.platform.database import Base


def migration():
    path = Path(__file__).parents[1] / "migrations/versions/0046_forward_simulation.py"
    spec = importlib.util.spec_from_file_location("forward_simulation_migration_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_upgrade_only_replaces_the_three_closed_mode_checks(monkeypatch):
    module = migration()
    calls = []
    monkeypatch.setattr(module.op, "f", lambda name: name)
    monkeypatch.setattr(module.op, "drop_constraint", lambda *a, **k: calls.append(("drop", a, k)))
    monkeypatch.setattr(
        module.op, "create_check_constraint", lambda *a, **k: calls.append(("check", a, k))
    )
    statements = []
    monkeypatch.setattr(module.op, "execute", lambda sql: statements.append(sql))
    module.upgrade()
    assert module.revision == "0046_forward_simulation"
    assert module.down_revision == "0045_stock_cash_evidence"
    assert len(calls) == 6
    assert tuple(statements) == module._contexts().UPGRADE_SQL + module._pairs().UPGRADE_SQL
    assert len(statements) == 8 and all("CREATE " in sql for sql in statements)
    assert {call[1][1] for call in calls} == {
        "simulation_accounts",
        "simulation_open_evidence",
        "simulation_action_evidence",
    }
    for kind, args, _kwargs in calls:
        if kind == "check":
            assert args[2] == module.MODE_CHECK
            assert "data_mode = 'real' AND instrument_id NOT LIKE 'TEST:%'" in args[2]
            assert "data_mode = 'fixture' AND instrument_id LIKE 'TEST:%'" in args[2]


def test_downgrade_refuses_real_history_before_reinstating_fixture_constraints(monkeypatch):
    module = migration()
    calls = []
    monkeypatch.setattr(module.op, "f", lambda name: name)
    monkeypatch.setattr(module.op, "execute", lambda sql: calls.append(("sql", str(sql))))
    monkeypatch.setattr(module.op, "drop_constraint", lambda *a, **k: calls.append(("drop", a)))
    monkeypatch.setattr(
        module.op, "create_check_constraint", lambda *a, **k: calls.append(("check", a))
    )
    module.downgrade()
    assert calls[0][0] == calls[1][0] == "sql"
    assert "ACCESS EXCLUSIVE MODE" in calls[0][1]
    assert "cannot downgrade real immutable simulation history" in calls[1][1]
    assert "DELETE" not in calls[1][1] and "UPDATE" not in calls[1][1]
    assert len(calls) == (
        9 + len(module._pairs().DOWNGRADE_SQL) + len(module._contexts().DOWNGRADE_SQL)
    )


def test_real_alembic_naming_keeps_original_raw_constraint_names(monkeypatch):
    module = migration()
    output = io.StringIO()
    context = MigrationContext.configure(
        url="postgresql://",
        opts={
            "as_sql": True,
            "target_metadata": Base.metadata,
            "output_buffer": output,
        },
    )
    monkeypatch.setattr(module, "op", Operations(context))
    module.upgrade()
    sql = output.getvalue()
    assert "DROP CONSTRAINT simulation_fixture_only" in sql
    assert "DROP CONSTRAINT ck_simulation_accounts_simulation_fixture_only" not in sql
    assert "ADD CONSTRAINT ck_simulation_accounts_simulation_mode_identity CHECK" in sql
    assert "DISABLE TRIGGER" not in sql and "UPDATE " not in sql and "DELETE " not in sql
    for name in ("confirmation", "valuation", "corporate", "comparison", "decision"):
        assert f"CREATE OR REPLACE FUNCTION platform_{name}_source_context" in sql
    assert "CREATE FUNCTION platform_forward_account_v8_valid" in sql
    assert "CREATE FUNCTION platform_forward_pair_v8_valid" in sql
    assert "CREATE OR REPLACE FUNCTION validate_simulation_benchmark_pair" in sql
    assert "CREATE OR REPLACE FUNCTION validate_account_comparison" in sql


def test_original_source_context_migrations_are_preserved():
    module = migration()
    versions = Path(module.__file__).parent
    for name, expected in module._contexts().HISTORICAL_SHA256.items():
        assert hashlib.sha256((versions / name).read_bytes()).hexdigest() == expected
