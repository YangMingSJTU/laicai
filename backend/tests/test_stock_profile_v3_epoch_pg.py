"""Opt-in current PG transition checks with explicit synthetic seven-source input.

Only the normal owned empty TEST fixture is used. No daily database, provider,
listening API or Worker is started. Old rows/metadata are inserted as labelled
historical fixture inputs, never relabelled as a new collection.
"""

import os
from copy import deepcopy
from datetime import timedelta

import pytest
from accept_account_matrix import fingerprint
from sqlalchemy import select
from sqlalchemy.orm import Session
from stock_profile_semantics_support import NOW, versioned_batch
from test_stock_profile_contract import parse
from test_stock_profile_read_contract import later_batch
from test_stock_profile_refresh_pg import batch_at
from test_stock_profile_semantics_pg import append_legacy_fixture
from test_stock_profiles_pg import FLAGS, _read, _rows, _write
from test_stock_profiles_pg import stock_env as stock_env
from test_task_source_capture_pg import _safe_pg

from laicai.market import stock_profile_refresh as refresh
from laicai.market import stock_profile_refresh_v1_contract as previous
from laicai.market import stock_profiles as storage
from laicai.market.providers.stock_profile_transport import StockProfileTransportError
from laicai.market.stock_profile_facts import receipt_id, semantic_digest
from laicai.market.stock_profile_models import StockProfileReceipt, StockProfileSnapshot
from laicai.market.stock_profile_read_contract import evidence_items
from laicai.market.stock_profile_refresh_contract import RefreshInvalid, decode_record
from laicai.platform.models import PlatformMetadata

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(flag) != "1" for flag in FLAGS),
        reason="Explicit stock profile acceptance and owned TEST isolation required",
    ),
]


def prepare_old(env, *, pending=False):
    batch = versioned_batch(2)
    append_legacy_fixture(env, batch, ordinal=1)
    finished = NOW + timedelta(seconds=1)
    attempt = (
        NOW
        if pending
        else min(item.received_at for item in evidence_items(batch)) - timedelta(seconds=1)
    )
    record = previous.RefreshRecord(
        attempt,
        None if pending else finished,
        None if pending else finished,
        attempt + previous.retry_interval(1) if pending else finished + previous.SUCCESS_INTERVAL,
        0,
        "in_progress" if pending else "published",
        "STOCK_PROFILE_REFRESH_IN_PROGRESS" if pending else "STOCK_PROFILE_REFRESH_PUBLISHED",
        None if pending else semantic_digest(batch),
        None if pending else receipt_id(batch),
    )
    encoded = previous.encode_record(record)
    with Session(env.engine) as session, session.begin():
        for key, value in encoded.items():
            session.add(PlatformMetadata(key=key, value=value))
    return encoded


def old_rows(env):
    with Session(env.engine) as session:
        return dict(
            session.execute(
                select(PlatformMetadata.key, PlatformMetadata.value).where(
                    PlatformMetadata.key.in_(previous.KEYS)
                )
            ).all()
        )


def collect_current(env, monkeypatch):
    clock = NOW + timedelta(minutes=2)
    batch = batch_at(clock)
    monkeypatch.setattr(refresh, "utc_now", lambda: clock)
    monkeypatch.setattr(storage, "utc_now", lambda: clock)
    monkeypatch.setattr(refresh, "collect", lambda: batch)
    return clock


@_safe_pg()
def test_old_future_due_does_not_delay_v3_first_collection_and_old_bytes_stay_exact(
    stock_env, monkeypatch
):
    old = prepare_old(stock_env)
    snapshots, receipts = (
        _rows(stock_env, StockProfileSnapshot),
        _rows(stock_env, StockProfileReceipt),
    )
    assert _read(stock_env)["profile"] is None
    clock = collect_current(stock_env, monkeypatch)
    assert clock < previous.decode_record(old).next_attempt
    result = refresh.sweep(stock_env.engine, now=clock - timedelta(seconds=1))
    assert result["status"] == "published"
    assert _read(stock_env)["profile"]["source_contract"] == "stock-profile/v3"
    assert old_rows(stock_env) == old
    assert [
        row for row in _rows(stock_env, StockProfileSnapshot) if row["id"] == snapshots[0]["id"]
    ] == snapshots
    assert [
        row for row in _rows(stock_env, StockProfileReceipt) if row["id"] == receipts[0]["id"]
    ] == receipts
    with Session(stock_env.engine) as session:
        assert list(
            session.scalars(
                select(StockProfileReceipt.ordinal).order_by(StockProfileReceipt.ordinal)
            )
        ) == [1, 2]
        current = decode_record(refresh._values(session))
        assert current.receipt_id == result["receipt_id"]


@_safe_pg()
@pytest.mark.parametrize("age", [60, 86400])
def test_old_unknown_blocks_current_collection_without_metadata_or_history_write(
    stock_env, monkeypatch, age
):
    prepare_old(stock_env, pending=True)
    monkeypatch.setattr(refresh, "collect", lambda: pytest.fail("old unknown must not collect"))
    before = fingerprint(stock_env.engine)
    with pytest.raises(RefreshInvalid, match="PREVIOUS_UNCONFIRMED"):
        refresh.sweep(stock_env.engine, now=NOW + timedelta(seconds=age))
    assert fingerprint(stock_env.engine) == before


@_safe_pg()
def test_v2_without_old_control_terminal_keeps_get_empty_but_blocks_sweep(stock_env, monkeypatch):
    append_legacy_fixture(stock_env, versioned_batch(2), ordinal=1)
    before = fingerprint(stock_env.engine)
    assert _read(stock_env)["profile"] is None
    monkeypatch.setattr(
        refresh, "collect", lambda: pytest.fail("unconfirmed epoch must not collect")
    )
    with pytest.raises(RefreshInvalid, match="PREVIOUS_UNCONFIRMED"):
        refresh.sweep(stock_env.engine, now=NOW + timedelta(seconds=2))
    assert fingerprint(stock_env.engine) == before


@_safe_pg()
def test_first_current_confirmed_failure_keeps_empty_projection_and_old_namespace(
    stock_env, monkeypatch
):
    old = prepare_old(stock_env)
    clock = collect_current(stock_env, monkeypatch)

    def failed():
        raise StockProfileTransportError("STOCK_PROFILE_SOURCE_UNAVAILABLE")

    monkeypatch.setattr(refresh, "collect", failed)
    result = refresh.sweep(stock_env.engine, now=clock - timedelta(seconds=1))
    assert result["status"] == "failed"
    empty = _read(stock_env)
    assert empty["current_source_contract"] == "stock-profile/v3" and empty["profile"] is None
    assert old_rows(stock_env) == old
    with Session(stock_env.engine) as session:
        record = decode_record(refresh._values(session))
        assert record.outcome == "failed" and record.receipt_id is record.snapshot_id is None


@_safe_pg()
def test_old_writer_after_current_epoch_is_rejected_without_fallback_or_new_writes(stock_env):
    prepare_old(stock_env)
    _write(stock_env, later_batch(parse()))
    append_legacy_fixture(stock_env, versioned_batch(2, minutes=2), ordinal=3)
    before = deepcopy(fingerprint(stock_env.engine))
    with pytest.raises(storage.StockProfileStorageRejected, match="RECEIPT_MISMATCH"):
        _read(stock_env)
    with pytest.raises(storage.StockProfileStorageRejected, match="RECEIPT_MISMATCH"):
        _write(stock_env, later_batch(parse(), minutes=3))
    assert fingerprint(stock_env.engine) == before
