"""Receipt DDL inspection only: actual trigger behavior needs owned PostgreSQL."""

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from unittest.mock import Mock

from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateTable

from laicai.platform.task_source_delivery_models import PlatformTaskSourceDelivery

PATH = Path(__file__).resolve().parents[1] / "migrations/versions/0031_task_source_deliveries.py"


def test_receipt_schema_and_append_only_guards(monkeypatch):
    spec = spec_from_file_location("task_delivery_migration", PATH)
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)
    assert migration.revision == "0031_task_source_deliveries"
    assert migration.down_revision == "0030_task_source_events"
    execute = Mock()
    monkeypatch.setattr(migration.op, "execute", execute)
    migration.upgrade()
    execute.assert_called_once_with(migration.UPGRADE_SQL)
    sql = migration.UPGRADE_SQL
    assert "require_platform_incident_lock()" in sql
    assert "REFERENCES platform_task_source_events(id)" in sql
    assert "REFERENCES platform_incident_events(incident_id,id)" in sql
    assert "BEFORE UPDATE OR DELETE" in sql and "BEFORE TRUNCATE" in sql
    assert "source_fingerprint ~ '^[0-9a-f]{64}$'" in sql
    assert "event.snapshot->'task_transition'->'source'->>'id'" in sql
    assert migration.DOWNGRADE_SQL.index("LOCK TABLE") < migration.DOWNGRADE_SQL.index("IF EXISTS")
    assert "cannot discard immutable task source deliveries" in migration.DOWNGRADE_SQL
    ddl = str(
        CreateTable(PlatformTaskSourceDelivery.__table__).compile(dialect=postgresql.dialect())
    )
    assert "PRIMARY KEY (source_event_id)" in ddl
    assert "FOREIGN KEY(incident_id, event_id)" in ddl
    assert "UNIQUE (event_id)" in ddl
