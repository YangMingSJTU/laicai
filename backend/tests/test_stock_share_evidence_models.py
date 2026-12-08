"""Pure ORM/DDL structure checks; these do not prove PostgreSQL enforcement."""

import pytest
from sqlalchemy import CheckConstraint, UniqueConstraint
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import AddConstraint, CreateTable

from laicai.market.models import Instrument  # noqa: F401 - resolves the existing FK
from laicai.market.stock_share_evidence_models import (
    MAX_ORDINAL,
    MAX_PAYLOAD_BYTES,
    TIMES_SQL,
    UTC_PATTERN,
    StockShareEvidenceReceipt,
    StockShareEvidenceSnapshot,
)


@pytest.mark.parametrize(
    "model,name,extra",
    [
        (StockShareEvidenceSnapshot, "stock_share_evidence_snapshots", {"first_receipt_id"}),
        (StockShareEvidenceReceipt, "stock_share_evidence_receipts", {"snapshot_id", "ordinal"}),
    ],
)
def test_closed_columns_preserve_original_utc_strings_and_independent_registration(
    model, name, extra
):
    table = model.__table__
    assert table.name == name
    assert set(table.columns.keys()) == {
        "id",
        "instrument_id",
        "started_at",
        "completed_at",
        "recorded_at",
        "payload",
        *extra,
    }
    assert tuple(column.name for column in table.primary_key) == ("id",)
    assert all(not column.nullable for column in table.columns)
    assert all(column.default is column.identity is None for column in table.columns)
    assert table.c.recorded_at.type.timezone is True
    assert str(table.c.recorded_at.server_default.arg) == "clock_timestamp()"
    assert all(
        column.server_default is None for column in table.columns if column.name != "recorded_at"
    )
    assert str(table.c.payload.type) == "JSONB"
    assert table.c.started_at.type.length == table.c.completed_at.type.length == 33
    for key in ("id", "instrument_id", *extra - {"ordinal"}):
        assert table.c[key].type.length == 64
    assert all(item.name and len(item.name.encode()) <= 63 for item in table.constraints)


@pytest.mark.parametrize("model", [StockShareEvidenceSnapshot, StockShareEvidenceReceipt])
def test_checks_keep_exact_display_identity_hashes_payload_and_coarse_clock_guards(model):
    table = model.__table__
    checks = {str(item.sqltext) for item in table.constraints if isinstance(item, CheckConstraint)}
    expected = {
        "id ~ '^[0-9a-f]{64}$'",
        "instrument_id = 'XSHG:600519'",
        "jsonb_typeof(payload) = 'object'",
        "octet_length(payload::text) <= 6291456",
        f"started_at ~ '{UTC_PATTERN}'",
        f"completed_at ~ '{UTC_PATTERN}'",
        "isfinite(recorded_at)",
        TIMES_SQL,
    }
    expected.add(
        "first_receipt_id ~ '^[0-9a-f]{64}$'"
        if model is StockShareEvidenceSnapshot
        else "ordinal BETWEEN 1 AND 9007199254740991"
    )
    assert checks == expected
    assert MAX_PAYLOAD_BYTES == 6 * 1024 * 1024
    assert MAX_ORDINAL == 2**53 - 1
    assert "timestamptz" in TIMES_SQL  # coarse SQL clock guard, not exact100ns proof


def test_first_receipt_fk_binds_same_snapshot_not_only_same_instrument():
    snapshot, receipt = StockShareEvidenceSnapshot.__table__, StockShareEvidenceReceipt.__table__
    first = next(item for item in snapshot.foreign_key_constraints if item.use_alter)
    assert tuple(first.column_keys) == ("first_receipt_id", "instrument_id", "id")
    assert tuple(item.target_fullname for item in first.elements) == (
        "stock_share_evidence_receipts.id",
        "stock_share_evidence_receipts.instrument_id",
        "stock_share_evidence_receipts.snapshot_id",
    )
    assert first.deferrable is True and first.initially == "DEFERRED"
    unique = {
        tuple(column.name for column in item.columns)
        for item in receipt.constraints
        if isinstance(item, UniqueConstraint)
    }
    assert ("id", "instrument_id", "snapshot_id") in unique
    assert ("instrument_id", "ordinal") in unique
    assert ("id", "instrument_id") in unique


def test_metadata_triplet_has_a_counterexample_for_the_old_same_instrument_pair():
    """Pure tuple relation derived from actual FK metadata, not a DB behavior claim."""
    table = StockShareEvidenceSnapshot.__table__
    first = next(item for item in table.foreign_key_constraints if item.use_alter)
    snapshot = {"id": "a" * 64, "instrument_id": "XSHG:600519", "first_receipt_id": "c" * 64}
    correct = {"id": "c" * 64, "instrument_id": "XSHG:600519", "snapshot_id": "a" * 64}
    crossed = {**correct, "snapshot_id": "b" * 64}

    def relation(row):
        return tuple(snapshot[key] for key in first.column_keys) == tuple(
            row[element.column.name] for element in first.elements
        )

    assert relation(correct) is True
    assert relation(crossed) is False
    assert (snapshot["first_receipt_id"], snapshot["instrument_id"]) == (
        crossed["id"],
        crossed["instrument_id"],
    )


def test_receipt_back_reference_is_immediate_and_preserves_instrument_identity():
    snapshot, receipt = StockShareEvidenceSnapshot.__table__, StockShareEvidenceReceipt.__table__
    back = next(
        item
        for item in receipt.foreign_key_constraints
        if item.name == "fk_stock_share_evidence_receipt_snapshot"
    )
    assert tuple(back.column_keys) == ("snapshot_id", "instrument_id")
    assert tuple(item.target_fullname for item in back.elements) == (
        "stock_share_evidence_snapshots.id",
        "stock_share_evidence_snapshots.instrument_id",
    )
    assert back.deferrable is back.initially is None
    assert back.use_alter is False
    assert ("id", "instrument_id") in {
        tuple(column.name for column in item.columns)
        for item in snapshot.constraints
        if isinstance(item, UniqueConstraint)
    }
    for table in (snapshot, receipt):
        direct = [item for item in table.foreign_keys if item.target_fullname == "instruments.id"]
        assert len(direct) == 1
        assert direct[0].onupdate is direct[0].ondelete is None


def test_compiled_ddl_has_no_identity_sequence_or_financial_columns():
    for model in (StockShareEvidenceSnapshot, StockShareEvidenceReceipt):
        table = model.__table__
        compiled = str(CreateTable(table).compile(dialect=postgresql.dialect()))
        compiled += "\n".join(
            str(AddConstraint(item).compile(dialect=postgresql.dialect()))
            for item in table.foreign_key_constraints
            if item.use_alter
        )
        assert "DEFAULT clock_timestamp()" in compiled
        assert "payload JSONB NOT NULL" in compiled
        for forbidden in (
            "SERIAL",
            "IDENTITY",
            "CREATE SEQUENCE",
            "market_cap",
            "cash",
            "simulation",
        ):
            assert forbidden not in compiled
    assert str(StockShareEvidenceReceipt.__table__.c.ordinal.type) == "BIGINT"
