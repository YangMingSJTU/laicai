"""Frozen/admission/storage guards offline: no PostgreSQL or source access."""

from copy import deepcopy
from datetime import timedelta

import pytest
from stock_distribution_query_storage_support import MemorySession, query_batch, receipt, snapshot

from laicai.market import stock_distribution_queries as storage
from laicai.market.stock_distribution_query_contract import (
    StockDistributionQueryRejected,
    admit,
    validate_frozen,
)


def test_frozen_split_preserves_hashes_but_never_widens_new_admission():
    batch = query_batch()
    assert validate_frozen(batch) == batch
    assert validate_frozen(batch.model_dump(mode="json")) == batch
    assert admit(batch, now=batch.completed_at + timedelta(seconds=120)) == batch
    with pytest.raises(StockDistributionQueryRejected):
        admit(batch, now=batch.completed_at + timedelta(seconds=120, microseconds=1))
    assert validate_frozen(batch).model_dump(mode="json") == batch.model_dump(mode="json")
    with pytest.raises(StockDistributionQueryRejected):
        validate_frozen(batch.model_copy(update={"receipt_digest": "a" * 64}))


def test_empty_and_historical_read_are_select_only_even_after_admission_expired():
    session, batch = MemorySession(), query_batch()
    now = batch.completed_at + timedelta(days=365)
    assert storage.load_query(session, batch.instrument_id, now=now) is None
    session.add_history(batch)
    result = storage.load_query(session, batch.instrument_id, now=now)
    assert result["batch"] == result["original_batch"] == batch
    assert result["snapshot"]["id"] == batch.semantic_digest
    assert result["receipt"]["id"] == batch.receipt_digest
    assert all(operation[0] in {"get", "select"} for operation in session.operations)
    assert all("FOR UPDATE" not in str(operation) for operation in session.operations)


@pytest.mark.parametrize("kind", ["snapshot", "receipt"])
@pytest.mark.parametrize(
    "change",
    [
        {"id": "a" * 64},
        {"instrument_id": "XSHG:510300"},
        {"started_at": None},
        {"completed_at": None},
        {"recorded_at": None},
        {"payload": {}},
    ],
)
def test_full_original_payload_and_mapped_metadata_must_agree(kind, change):
    batch = query_batch()
    row = snapshot(batch) if kind == "snapshot" else receipt(batch)
    vars(row).update(deepcopy(change))
    check = storage._snapshot_batch if kind == "snapshot" else storage._receipt_batch
    with pytest.raises(storage.StockDistributionQueryStorageRejected, match="MISMATCH"):
        check(row, now=batch.completed_at + timedelta(days=1))


@pytest.mark.parametrize("ordinal", [True, 0, -1, 2**63, "1"])
def test_receipt_ordinal_is_strict_and_bounded(ordinal):
    batch = query_batch()
    row = receipt(batch, ordinal=ordinal)
    with pytest.raises(storage.StockDistributionQueryStorageRejected, match="RECEIPT_MISMATCH"):
        storage._receipt_batch(row, now=batch.completed_at + timedelta(seconds=2))


@pytest.mark.parametrize("seconds", [-1, 121])
def test_original_registration_must_have_passed_real_original_admission(seconds):
    batch = query_batch()
    row = receipt(batch, recorded_at=batch.completed_at + timedelta(seconds=seconds))
    with pytest.raises(storage.StockDistributionQueryStorageRejected, match="RECEIPT_MISMATCH"):
        storage._receipt_batch(row, now=batch.completed_at + timedelta(days=1))


def test_future_registration_never_becomes_current_history():
    batch = query_batch()
    with pytest.raises(storage.StockDistributionQueryStorageRejected, match="SNAPSHOT_MISMATCH"):
        storage._snapshot_batch(snapshot(batch), now=batch.completed_at)


@pytest.mark.parametrize("part", ["snapshot", "first", "first_time", "first_payload"])
def test_snapshot_requires_its_exact_original_first_receipt(part):
    batch, later, session = query_batch(), query_batch(seconds=60), MemorySession()
    session.add_history(batch)
    session.add_history(later, ordinal=2)
    if part == "snapshot":
        session.rows.pop((storage.StockDistributionQuerySnapshot, batch.semantic_digest))
    elif part == "first":
        session.rows.pop((storage.StockDistributionQueryReceipt, batch.receipt_digest))
    elif part == "first_time":
        session.rows[
            (storage.StockDistributionQueryReceipt, batch.receipt_digest)
        ].recorded_at += timedelta(microseconds=1)
    else:
        session.rows[
            (storage.StockDistributionQuerySnapshot, batch.semantic_digest)
        ].payload = later.model_dump(mode="json")
    with pytest.raises(storage.StockDistributionQueryStorageRejected, match="MISMATCH"):
        storage.load_query(session, batch.instrument_id, now=later.completed_at + timedelta(days=1))


def test_append_exact_retry_and_a_b_a_keep_original_snapshot_and_receipt_times(monkeypatch):
    session, a = MemorySession(), query_batch()
    old_identity = deepcopy(vars(session.identity))
    times = [a.completed_at + timedelta(seconds=1)]
    monkeypatch.setattr(storage, "utc_now", lambda: times[0])
    first = storage.publish(session, a)
    saved = session.get(storage.StockDistributionQuerySnapshot, a.semantic_digest)
    original = {
        column.name: deepcopy(getattr(saved, column.name)) for column in saved.__table__.columns
    }
    for batch, expected_created in (
        (query_batch(seconds=60, changed=True), True),
        (query_batch(seconds=120), False),
    ):
        times[0] = batch.completed_at + timedelta(seconds=1)
        result = storage.publish(session, batch)
        assert result["snapshot_created"] is expected_created
        assert result["receipt_created"] is True
    assert {
        column.name: getattr(saved, column.name) for column in saved.__table__.columns
    } == original
    assert vars(session.identity) == old_identity
    before = len([operation for operation in session.operations if operation[0] == "insert"])
    times[0] += timedelta(days=365)
    assert storage.publish(session, a) == {
        **first,
        "snapshot_created": False,
        "receipt_created": False,
    }
    assert (
        len([operation for operation in session.operations if operation[0] == "insert"]) == before
    )
    current = storage.load_query(session, a.instrument_id, now=times[0])
    assert current["receipt"]["ordinal"] == 3
    fixed = storage.load_query(
        session,
        a.instrument_id,
        snapshot_id=a.semantic_digest,
        receipt_id=a.receipt_digest,
        now=times[0],
    )
    assert fixed["receipt"]["ordinal"] == 1 and fixed["original_batch"] == a


def test_bad_latest_blocks_head_and_exact_retry_but_not_explicit_good_history(monkeypatch):
    session, batch = MemorySession(), query_batch()
    session.add_history(batch)
    newer = query_batch(seconds=60)
    session.add_history(newer, ordinal=2)
    session.rows[(storage.StockDistributionQueryReceipt, newer.receipt_digest)].payload = {}
    now = newer.completed_at + timedelta(seconds=1)
    monkeypatch.setattr(storage, "utc_now", lambda: now)
    with pytest.raises(storage.StockDistributionQueryStorageRejected, match="RECEIPT_MISMATCH"):
        storage.load_query(session, batch.instrument_id, now=now)
    with pytest.raises(storage.StockDistributionQueryStorageRejected, match="RECEIPT_MISMATCH"):
        storage.publish(session, batch)
    assert (
        storage.load_query(
            session,
            batch.instrument_id,
            snapshot_id=batch.semantic_digest,
            receipt_id=batch.receipt_digest,
            now=now,
        )["batch"]
        == batch
    )


@pytest.mark.parametrize("seconds", [0, 1, 5])
def test_new_receipt_cannot_reuse_or_overlap_previous_page_receipts(monkeypatch, seconds):
    session, batch = MemorySession(), query_batch()
    session.add_history(batch)
    attempted = query_batch(seconds=seconds, changed=True)
    monkeypatch.setattr(storage, "utc_now", lambda: attempted.completed_at + timedelta(seconds=2))
    with pytest.raises(
        storage.StockDistributionQueryStorageRejected, match="RECEIPT_ORDER_INVALID"
    ):
        storage.publish(session, attempted)
    assert not any(operation[0] == "insert" for operation in session.operations)


def test_lock_wait_does_not_borrow_an_earlier_admission_clock(monkeypatch):
    session, batch = MemorySession(), query_batch()
    clocks = iter((batch.completed_at, batch.completed_at + timedelta(seconds=121)))
    monkeypatch.setattr(storage, "utc_now", lambda: next(clocks))
    with pytest.raises(storage.StockDistributionQueryStorageRejected, match="PAYLOAD_INVALID"):
        storage.publish(session, batch)
    assert "FOR UPDATE" in str(session.operations[1])
    assert not any(operation[0] == "insert" for operation in session.operations)


@pytest.mark.parametrize(
    "anchors",
    [
        {"snapshot_id": "a" * 64},
        {"receipt_id": "b" * 64},
        {"snapshot_id": True, "receipt_id": "b" * 64},
        {"snapshot_id": "A" * 64, "receipt_id": "b" * 64},
    ],
)
def test_anchor_pair_is_strict_before_database_access(anchors):
    session, batch = MemorySession(), query_batch()
    with pytest.raises(storage.StockDistributionQueryStorageRejected, match="ANCHOR_INVALID"):
        storage.load_query(session, batch.instrument_id, now=batch.completed_at, **anchors)
    assert session.operations == []


def test_missing_or_wrong_double_anchor_is_not_empty_or_latest():
    session, batch = MemorySession(), query_batch()
    session.add_history(batch)
    for snapshot_id, receipt_id in (
        ("a" * 64, batch.receipt_digest),
        (batch.semantic_digest, "b" * 64),
    ):
        with pytest.raises(storage.StockDistributionQueryStorageRejected, match="ANCHOR_NOT_FOUND"):
            storage.load_query(
                session,
                batch.instrument_id,
                snapshot_id=snapshot_id,
                receipt_id=receipt_id,
                now=batch.completed_at + timedelta(seconds=2),
            )


def test_profile_withdrawal_blocks_display_without_granting_financial_distributions(monkeypatch):
    session, batch = MemorySession(), query_batch()
    assert session.identity.capabilities["distributions"]["status"] == "disabled"
    assert storage._identity(session.identity).asset_type == "stock"
    session.identity.capabilities["profile"]["status"] = "disabled"
    monkeypatch.setattr(storage, "utc_now", lambda: batch.completed_at)
    for action in (
        lambda: storage.publish(session, batch),
        lambda: storage.load_query(session, batch.instrument_id, now=batch.completed_at),
    ):
        with pytest.raises(storage.StockDistributionQueryStorageRejected, match="QUERY_DISABLED"):
            action()


def test_detached_snapshot_is_not_empty_or_repaired_by_new_publication(monkeypatch):
    session, batch = MemorySession(), query_batch()
    session.rows[(storage.StockDistributionQuerySnapshot, batch.semantic_digest)] = snapshot(batch)
    now = batch.completed_at + timedelta(seconds=1)
    monkeypatch.setattr(storage, "utc_now", lambda: now)
    for action in (
        lambda: storage.load_query(session, batch.instrument_id, now=now),
        lambda: storage.publish(session, query_batch(changed=True)),
    ):
        with pytest.raises(storage.StockDistributionQueryStorageRejected, match="RECEIPT_MISMATCH"):
            action()
    assert not any(operation[0] == "insert" for operation in session.operations)


@pytest.mark.parametrize(
    "mutation", ["gap", "previous_payload", "original_recorded", "recorded_order"]
)
def test_bounded_previous_receipt_link_validates_ordinal_and_time_chain(mutation):
    session, batch, later = MemorySession(), query_batch(), query_batch(seconds=60)
    session.add_history(batch)
    session.add_history(later, ordinal=2)
    first = session.get(storage.StockDistributionQueryReceipt, batch.receipt_digest)
    latest = session.get(storage.StockDistributionQueryReceipt, later.receipt_digest)
    if mutation == "gap":
        latest.ordinal = 3
    elif mutation == "previous_payload":
        first.payload = {}
    elif mutation == "original_recorded":
        session.get(
            storage.StockDistributionQuerySnapshot, batch.semantic_digest
        ).recorded_at += timedelta(microseconds=1)
    else:
        # Correctly hashed source receipts, but a later collection purportedly
        # registered no later than the prior receipt: impossible serial append.
        first.recorded_at = batch.completed_at + timedelta(seconds=120)
        session.get(
            storage.StockDistributionQuerySnapshot, batch.semantic_digest
        ).recorded_at = first.recorded_at
    with pytest.raises(storage.StockDistributionQueryStorageRejected, match="RECEIPT_MISMATCH"):
        storage.load_query(session, batch.instrument_id, now=later.completed_at + timedelta(days=1))


@pytest.mark.parametrize(
    "field,value",
    [
        ("asset_type", "etf"),
        ("symbol", "600518"),
        ("currency", "USD"),
        ("verification_status", "fixture"),
    ],
)
def test_identity_gate_never_borrows_another_product_or_test_source(field, value):
    session, batch = MemorySession(), query_batch()
    setattr(session.identity, field, value)
    with pytest.raises(storage.StockDistributionQueryStorageRejected, match="IDENTITY_MISMATCH"):
        storage.load_query(session, batch.instrument_id, now=batch.completed_at)


def test_database_identity_mismatch_rejects_before_any_history_lookup():
    session = MemorySession()
    session.scalar = lambda _: "laicai_local_20261020"
    with pytest.raises(
        storage.StockDistributionQueryStorageRejected, match="DATABASE_IDENTITY_MISMATCH"
    ):
        storage._database(session)
