"""DDL/model inventory only; actual PostgreSQL execution requires a separate TEST run."""

import importlib.util
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import ForeignKeyConstraint, UniqueConstraint
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateTable

from laicai.platform.sensitive_access_models import SensitiveAccessEvent

PATH = Path(__file__).resolve().parents[1] / "migrations/versions/0050_sensitive_access.py"


def migration():
    spec = importlib.util.spec_from_file_location("sensitive_access_migration", PATH)
    value = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(value)
    return value


def test_normal_successor_is_inert_until_explicit_migration(monkeypatch):
    value = migration()
    assert (
        value.revision == "0050_sensitive_access" and value.down_revision == "0049_operation_audit"
    )
    assert value.branch_labels is value.depends_on is None
    calls = []
    monkeypatch.setattr(value, "op", SimpleNamespace(execute=calls.append))
    value.upgrade()
    value.downgrade()
    assert calls == [value.UPGRADE_SQL, value.DOWNGRADE_SQL]


def test_one_table_three_triggers_one_identity_without_command_FKs_or_global_chain():
    sql = migration().UPGRADE_SQL
    assert re.findall(r"CREATE TABLE ([a-z_]+)", sql) == ["platform_sensitive_access_events"]
    assert len(re.findall(r"CREATE TRIGGER ", sql)) == 3
    assert sql.count("GENERATED ALWAYS AS IDENTITY") == 1
    assert "BEFORE UPDATE OR DELETE" in sql and "BEFORE TRUNCATE" in sql
    assert "BEFORE INSERT" in sql and "NEW.recorded_at := clock_timestamp()" in sql
    for forbidden in [
        "advisory",
        "previous_id",
        "REFERENCES",
        "GRANT ",
        "DISABLE TRIGGER",
        "CASCADE",
        "UPDATE strategy",
        "INSERT INTO simulation",
    ]:
        assert forbidden.casefold() not in sql.casefold()
    assert "occurred_at <= recorded_at" not in sql


def test_model_and_DDL_exact_constraints_identity_and_generated_returning_columns():
    table = SensitiveAccessEvent.__table__
    sql = migration().UPGRADE_SQL
    compiled = str(CreateTable(table).compile(dialect=postgresql.dialect()))
    assert table.c.ordinal.identity.always is True
    assert table.c.ordinal.identity.maxvalue == 9_007_199_254_740_991
    assert "GENERATED ALWAYS AS IDENTITY" in compiled
    assert table.c.id.server_default is not None and table.c.recorded_at.server_default is not None
    assert set(table.c.keys()) == {
        "id",
        "ordinal",
        "occurrence_id",
        "source_kind",
        "occurred_at",
        "recorded_at",
        "payload",
    }
    for constraint in table.constraints:
        assert constraint.name and len(constraint.name.encode()) <= 63
        assert f"CONSTRAINT {constraint.name}" in sql
    assert {
        tuple(column.name for column in c.columns)
        for c in table.constraints
        if isinstance(c, UniqueConstraint)
    } == {("ordinal",), ("occurrence_id",)}
    assert not any(isinstance(c, ForeignKeyConstraint) for c in table.constraints)


def test_event_actor_reason_context_and_null_versions_are_closed_before_sealing():
    sql = migration().UPGRADE_SQL
    for marker in [
        "ARRAY['action','actor','after_version','before_version','context'",
        "ARRAY['channel','kind']",
        "ARRAY['id','kind']",
        "'api_instance'",
        "'server_access_decision'",
        "'access_policy_fingerprint'",
        "'ACCESS_SESSION_CREATED'",
        "'ACCESS_LOGIN_UNAVAILABLE'",
        "'ACCESS_CSRF_REJECTED'",
        "operation_audit_canonical",
        "operation_audit_utc",
        "NEW.occurrence_id IS DISTINCT FROM",
        "NEW.source_kind IS DISTINCT FROM",
        "NEW.occurred_at IS DISTINCT FROM",
    ]:
        assert marker in sql
    assert "configuration_fingerprint" not in sql and "password" not in sql
    assert "e->'before_version' IS DISTINCT FROM 'null'::jsonb" in sql
    assert "e->'after_version' IS DISTINCT FROM 'null'::jsonb" in sql


def test_downgrade_refuses_existing_immutable_records_and_does_not_touch_other_ledgers():
    sql = migration().DOWNGRADE_SQL
    assert sql.index("IF EXISTS") < sql.index("DROP TABLE")
    assert "LOCK TABLE platform_sensitive_access_events IN ACCESS EXCLUSIVE MODE" in sql
    assert re.findall(r"DROP TABLE ([a-z_]+)", sql) == ["platform_sensitive_access_events"]
    assert "CASCADE" not in sql and "platform_security_audit_events" not in sql


def test_case_then_is_inside_parentheses_before_plpgsql_if_terminates():
    # Actual first PG compilation failed at this CASE's inner THEN (position5299).
    # PL/pgSQL reads IF's expression to the first top-level THEN; SQL CASE needs
    # parentheses here. This lexical check is not a substitute for actual PG.
    expression = migration().UPGRADE_SQL.split("IF e#>>'{actor,kind}'", 1)[1]
    depth, case_complete = 0, False
    for token in re.findall(r"'(?:[^']|'')*'|\(|\)|[A-Za-z_][A-Za-z_0-9]*", expression):
        if token.startswith("'"):
            continue
        if token == "(":
            depth += 1
        elif token == ")":
            depth -= 1
        elif token == "END":
            case_complete = True
        elif token == "THEN" and depth == 0:
            assert case_complete
            return
    pytest.fail("missing outer IF terminator")
