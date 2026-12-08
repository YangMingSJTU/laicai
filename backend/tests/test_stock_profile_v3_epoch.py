"""Version admission and old control barriers, using no database or source IO."""

from contextlib import nullcontext
from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace

import pytest
from stock_profile_semantics_support import NOW, versioned_batch
from test_stock_profile_contract import parse
from test_stock_profile_storage import receipt, snapshot

from laicai.market import stock_profile_refresh as refresh
from laicai.market import stock_profile_refresh_v1_contract as previous
from laicai.market import stock_profiles as storage
from laicai.market.stock_profile_read_contract import evidence_items
from laicai.market.stock_profile_refresh_contract import (
    KEYS,
    RefreshInvalid,
    RefreshRecord,
    encode_record,
)


def history(monkeypatch, batch=None, *, metadata=None, hidden=None):
    batch = batch or versioned_batch(2)
    saved, latest = snapshot(batch), receipt(batch)
    identity = SimpleNamespace(capabilities={"profile": SimpleNamespace(status="available")})
    trace = []

    class Session:
        no_autoflush = nullcontext()

        def scalar(self, statement):
            trace.append("select")
            table = statement.column_descriptions[0]["entity"]
            return "a" * 64 if table is hidden else None

        def get(self, model, identifier):
            trace.append("get")
            if model is storage.StockProfileSnapshot and identifier == saved.id:
                return saved
            if model is storage.StockProfileReceipt and identifier == latest.id:
                return latest

        def execute(self, statement):
            trace.append("metadata")
            keys = statement.compile().params["key_1"]
            return SimpleNamespace(
                all=lambda: [(key, value) for key, value in (metadata or {}).items() if key in keys]
            )

    monkeypatch.setattr(storage, "utc_now", lambda: NOW + timedelta(days=1))
    monkeypatch.setattr(storage, "_database", lambda _session: None)
    monkeypatch.setattr(storage, "_identity", lambda _identity: identity)
    monkeypatch.setattr(storage, "_latest", lambda _session: latest)
    return Session(), latest, trace


def old_success(batch=None):
    batch = batch or versioned_batch(2)
    finished = NOW + timedelta(seconds=1)
    return previous.RefreshRecord(
        min(item.received_at for item in evidence_items(batch)) - timedelta(seconds=1),
        finished,
        finished,
        finished + previous.SUCCESS_INTERVAL,
        0,
        "published",
        "STOCK_PROFILE_REFRESH_PUBLISHED",
        snapshot(batch).id,
        receipt(batch).id,
    )


def test_v2_only_is_current_empty_without_relabelling_or_writing(monkeypatch):
    session, latest, trace = history(monkeypatch)
    original = deepcopy(vars(latest))
    value = storage.load_profile(session, "XSHG:600519")
    assert value["contract"] == "stock-profile-read/v3"
    assert value["current_source_contract"] == "stock-profile/v3"
    assert value["profile"] is value["latest_receipt"] is None
    assert vars(latest) == original
    assert set(trace) <= {"select", "get"}


@pytest.mark.parametrize("hidden", [storage.StockProfileReceipt, storage.StockProfileSnapshot])
def test_v2_tail_after_v3_receipt_or_detached_snapshot_is_not_empty(monkeypatch, hidden):
    session, _latest, _trace = history(monkeypatch, hidden=hidden)
    with pytest.raises(storage.StockProfileStorageRejected, match="RECEIPT_MISMATCH"):
        storage.load_profile(session, "XSHG:600519")


@pytest.mark.parametrize("contract", [None, "stock-profile/v1", "stock-profile/v4", "bad"])
def test_non_v2_legacy_or_unrecognized_physical_tail_cannot_begin_new_epoch(monkeypatch, contract):
    batch = versioned_batch(1) if contract == "stock-profile/v1" else versioned_batch(2)
    session, latest, _trace = history(monkeypatch, batch)
    if contract != "stock-profile/v1":
        latest.payload["contract"] = contract
    with pytest.raises(storage.StockProfileStorageRejected):
        storage.load_profile(session, "XSHG:600519")


def test_current_tail_keeps_both_new_financial_metrics(monkeypatch):
    session, _latest, _trace = history(monkeypatch, parse())
    value = storage.load_profile(session, "XSHG:600519")
    assert value["profile"]["source_contract"] == "stock-profile/v3"
    assert (
        value["profile"]["financials"]["eps_ttm"]
        == parse().model_dump(mode="json")["financials"]["eps_ttm"]
    )
    assert value["profile"]["financials"]["roe_average_unit"] == "ratio"


def test_old_future_due_does_not_delay_first_current_epoch(monkeypatch):
    old = previous.encode_record(old_success())
    original = deepcopy(old)
    session, _latest, _trace = history(monkeypatch, metadata=old)
    checked = NOW + timedelta(seconds=2)
    assert checked < old_success().next_attempt
    assert refresh._validated_state(session, checked_at=checked) is None
    assert old == original
    status = refresh.load_status(session, checked_at=checked, enabled=True)
    assert status.contract == "stock-profile-refresh/v2"
    assert status.source_contract == "stock-profile/v3" and status.state == "not_recorded"


def test_old_physical_facts_without_control_terminal_only_block_collection(monkeypatch):
    session, _latest, _trace = history(monkeypatch)
    assert refresh._validated_state(session, checked_at=NOW) is None
    assert storage.load_profile(session, "XSHG:600519")["profile"] is None
    with pytest.raises(RefreshInvalid, match="PREVIOUS_UNCONFIRMED"):
        refresh._validated_state(session, checked_at=NOW, preparing=True)


@pytest.mark.parametrize("current", [False, True])
def test_absent_old_controls_do_not_block_a_new_empty_database_or_current_history(
    monkeypatch, current
):
    session, _latest, _trace = history(monkeypatch, parse())
    if not current:
        monkeypatch.setattr(storage, "_latest", lambda _session: None)
    assert refresh._validated_state(session, checked_at=NOW, preparing=True) is None


@pytest.mark.parametrize("age", [0, 90, 901, 86400])
def test_old_pending_or_expired_unknown_is_never_a_new_epoch(monkeypatch, age):
    pending = previous.RefreshRecord(
        NOW,
        None,
        None,
        NOW + previous.retry_interval(1),
        0,
        "in_progress",
        "STOCK_PROFILE_REFRESH_IN_PROGRESS",
        None,
        None,
    )
    old = previous.encode_record(pending)
    session, _latest, trace = history(monkeypatch, metadata=old)
    with pytest.raises(RefreshInvalid, match="PREVIOUS_UNCONFIRMED"):
        refresh._validated_state(session, checked_at=NOW + timedelta(seconds=age))
    assert set(trace) <= {"select", "get", "metadata"}
    assert old == previous.encode_record(pending)


@pytest.mark.parametrize("case", ["partial", "malformed", "future", "wrong_receipt"])
def test_old_terminal_requires_closed_codec_original_reference_and_clock(monkeypatch, case):
    record = old_success()
    values = previous.encode_record(record)
    if case == "partial":
        values.pop(previous.KEYS[0])
    elif case == "malformed":
        values[previous.KEYS[1]] = "[]"
    elif case == "wrong_receipt":
        import dataclasses

        values = previous.encode_record(dataclasses.replace(record, receipt_id="f" * 64))
    session, _latest, _trace = history(monkeypatch, metadata=values)
    checked = NOW if case == "future" else NOW + timedelta(seconds=2)
    with pytest.raises(RefreshInvalid):
        refresh._validated_state(session, checked_at=checked)


def test_current_namespace_cannot_claim_old_receipt_as_new_success(monkeypatch):
    record = old_success()
    current = RefreshRecord(**vars(record))
    values = {**previous.encode_record(record), **encode_record(current)}
    assert set(values) == set(previous.KEYS) | set(KEYS)
    session, _latest, _trace = history(monkeypatch, metadata=values)
    with pytest.raises(RefreshInvalid):
        refresh._validated_state(session, checked_at=NOW + timedelta(seconds=2))
