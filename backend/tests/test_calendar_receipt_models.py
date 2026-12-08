"""Static metadata checks; no database, migration execution or source access."""

from sqlalchemy import CheckConstraint
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateTable

from laicai.market.calendar_receipt_models import (
    MAX_PAYLOAD_BYTES,
    MarketCalendarCollectionReceipt,
)


def test_only_independent_capture_identity_parent_and_registration_are_stored():
    table = MarketCalendarCollectionReceipt.__table__
    assert table.name == "market_calendar_collection_receipts"
    assert set(table.columns.keys()) == {"id", "calendar_snapshot_id", "registered_at", "payload"}
    assert {column.name for column in table.primary_key} == {"id"}
    assert all(not column.nullable for column in table.columns)
    assert all(column.default is column.identity is None for column in table.columns)
    assert table.c.id.type.length == table.c.calendar_snapshot_id.type.length == 64
    assert str(table.c.payload.type) == "JSONB"
    assert table.c.registered_at.type.timezone is True
    assert str(table.c.registered_at.server_default.arg) == "clock_timestamp()"
    assert all(
        table.c[name].server_default is None for name in ("id", "calendar_snapshot_id", "payload")
    )
    assert MAX_PAYLOAD_BYTES == 4194304


def test_receipt_references_original_calendar_without_updating_its_seal():
    table = MarketCalendarCollectionReceipt.__table__
    (foreign,) = table.foreign_keys
    assert foreign.parent.name == "calendar_snapshot_id"
    assert foreign.target_fullname == "calendar_snapshots.id"
    assert foreign.ondelete == "RESTRICT" and foreign.onupdate is None
    assert foreign.constraint.name == "fk_market_calendar_receipt_snapshot"
    (index,) = table.indexes
    assert tuple(column.name for column in index.columns) == (
        "calendar_snapshot_id",
        "registered_at",
        "id",
    )
    assert index.unique is False


def test_payload_and_clock_shape_checks_are_database_enforced():
    table = MarketCalendarCollectionReceipt.__table__
    checks = {str(item.sqltext) for item in table.constraints if isinstance(item, CheckConstraint)}
    assert checks == {
        "id ~ '^[0-9a-f]{64}$'",
        "calendar_snapshot_id ~ '^[0-9a-f]{64}$'",
        "isfinite(registered_at)",
        "jsonb_typeof(payload) = 'object'",
        "octet_length(payload::text) <= 4194304",
    }
    assert all(item.name and len(item.name.encode()) <= 63 for item in table.constraints)
    sql = str(CreateTable(table).compile(dialect=postgresql.dialect()))
    assert "DEFAULT clock_timestamp()" in sql and "ON DELETE RESTRICT" in sql
