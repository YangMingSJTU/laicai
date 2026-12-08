"""Persisted success anchors cannot turn old source receipts into a new check.

Public fixture facts are unchanged; injected clocks exercise admission only.
Session/lease doubles are local and never create an engine, socket or process.
"""

from contextlib import nullcontext
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace

import pytest
from test_stock_profile_contract import NOW, parse
from test_stock_profile_storage import receipt, snapshot

from laicai.market import stock_profile_refresh as refresh
from laicai.market.providers.stock_profile_transport import StockProfileTransportError
from laicai.market.stock_profile_read_contract import EVIDENCE_PATHS, evidence_items
from laicai.market.stock_profile_refresh_contract import (
    SUCCESS_INTERVAL,
    RefreshInvalid,
    RefreshRecord,
    decode_record,
    encode_record,
    retry_interval,
)
from laicai.market.stock_profile_v3_contract import StockProfileRejected, admit


def batch_at(moment):
    payload = parse().model_dump(mode="json")
    payload["received_at"] = moment
    for section, name in EVIDENCE_PATHS:
        payload[section][name]["received_at"] = moment
    return admit(payload, now=moment)


def success(batch, *, attempt, outcome):
    finished = max(batch.received_at, attempt) + timedelta(seconds=1)
    return RefreshRecord(
        attempt,
        finished,
        finished,
        finished + SUCCESS_INTERVAL,
        0,
        outcome,
        "STOCK_PROFILE_REFRESH_" + outcome.upper(),
        snapshot(batch).id,
        receipt(batch).id,
    )


def install(monkeypatch, batch, record, *, checked_at):
    """Keep actual load/reconstruction/hash/DTO checks; replace only SQL/lease IO."""
    saved, checked = snapshot(batch), receipt(batch)
    identity = SimpleNamespace(capabilities={"profile": SimpleNamespace(status="available")})
    operations = []

    def forbidden(*_args, **_kwargs):
        raise AssertionError("REFRESH_STATE_MUST_NOT_COLLECT_OR_WRITE")

    class Session:
        no_autoflush = nullcontext()

        def begin(self):
            return nullcontext()

        def get(self, model, identifier):
            if model is refresh.storage.StockProfileSnapshot and identifier == saved.id:
                return saved
            if model is refresh.storage.StockProfileReceipt and identifier == checked.id:
                return checked
            return None

        def execute(self, statement):
            assert str(statement).startswith("SELECT platform_metadata.key")
            keys = statement.compile().params["key_1"]
            values = encode_record(record) if tuple(keys) == refresh.KEYS else {}
            return SimpleNamespace(all=lambda: list(values.items()))

    session = Session()
    connection = SimpleNamespace(begin=lambda: nullcontext())
    engine = SimpleNamespace(
        connect=lambda: nullcontext(connection),
        url=SimpleNamespace(database="laicai_test_stock_refresh_state"),
    )

    class Lease:
        def __init__(self, actual, database):
            assert actual is connection and database == engine.url.database
            self.connection = connection

        def acquire(self):
            operations.append("acquire")
            return True

        def assert_owned(self):
            operations.append("owned")

        def close(self):
            operations.append("close")

    monkeypatch.setattr(refresh.storage, "_database", lambda _session: None)
    monkeypatch.setattr(refresh.storage, "_identity", lambda _identity: identity)
    monkeypatch.setattr(refresh.storage, "_latest", lambda _session: checked)
    monkeypatch.setattr(refresh.storage, "utc_now", lambda: checked_at)
    monkeypatch.setattr(refresh, "database_health", lambda _engine: SimpleNamespace(status="ready"))
    monkeypatch.setattr(refresh, "Session", lambda *_args, **_kwargs: nullcontext(session))
    monkeypatch.setattr(refresh, "_Lease", Lease)
    monkeypatch.setattr(refresh, "collect", forbidden)
    monkeypatch.setattr(refresh, "_write", forbidden)
    monkeypatch.setattr(refresh.storage, "publish", forbidden)
    return session, engine, operations


@pytest.mark.parametrize("outcome", ["published", "unchanged"])
@pytest.mark.parametrize("source", [None, *range(7)])
def test_correct_hash_old_receipt_or_any_one_old_source_rejects_read_and_due_sweep(
    monkeypatch, outcome, source
):
    attempt = NOW + timedelta(hours=1)
    batch = batch_at(NOW if source is None else attempt + timedelta(seconds=1))
    if source is not None:
        payload = batch.model_dump(mode="json")
        section, name = EVIDENCE_PATHS[source]
        payload[section][name]["received_at"] = attempt - timedelta(microseconds=1)
        batch = admit(payload, now=batch.received_at)
        assert sum(item.received_at < attempt for item in evidence_items(batch)) == 1
    record = success(batch, attempt=attempt, outcome=outcome)
    checked_at = record.next_attempt + timedelta(seconds=1)
    session, engine, operations = install(monkeypatch, batch, record, checked_at=checked_at)
    # Both immutable rows have actual full-payload hashes and reconstruct. The
    # failure must be the refresh window, not a fake hash or corrupt snapshot.
    assert refresh.storage._validated_receipt(session, receipt(batch), now=checked_at)[2] == batch
    assert refresh.storage.load_profile(session, batch.instrument_id)["profile"] is not None
    with pytest.raises(RefreshInvalid, match="STOCK_PROFILE_REFRESH_STATE_INVALID"):
        refresh.load_status(session, checked_at=checked_at, enabled=True)
    with pytest.raises(RefreshInvalid, match="STOCK_PROFILE_REFRESH_STATE_INVALID"):
        refresh.sweep(engine, now=checked_at)
    assert operations == ["acquire", "owned", "close"]


@pytest.mark.parametrize("outcome", ["published", "unchanged"])
@pytest.mark.parametrize("seconds", [0, 1])
def test_success_window_includes_exact_attempt_and_success_bounds(monkeypatch, outcome, seconds):
    batch = batch_at(NOW + timedelta(seconds=seconds))
    record = success(batch, attempt=NOW, outcome=outcome)
    record = replace(
        record,
        finished=batch.received_at,
        success=batch.received_at,
        next_attempt=batch.received_at + SUCCESS_INTERVAL,
    )
    session, _engine, _operations = install(monkeypatch, batch, record, checked_at=record.success)
    assert (
        refresh.load_status(session, checked_at=record.success, enabled=True).state == "scheduled"
    )


@pytest.mark.parametrize("outcome", ["failed", "in_progress"])
def test_failure_and_pending_keep_valid_old_success_receipt(monkeypatch, outcome):
    batch = batch_at(NOW)
    previous = success(batch, attempt=NOW, outcome="published")
    attempt = previous.next_attempt
    record = RefreshRecord(
        attempt,
        attempt + timedelta(seconds=1) if outcome == "failed" else None,
        previous.success,
        attempt + retry_interval(1),
        1 if outcome == "failed" else 0,
        outcome,
        "STOCK_PROFILE_REFRESH_SOURCE_REJECTED"
        if outcome == "failed"
        else "STOCK_PROFILE_REFRESH_IN_PROGRESS",
        previous.snapshot_id,
        previous.receipt_id,
    )
    checked_at = attempt + timedelta(seconds=2)
    session, _engine, _operations = install(monkeypatch, batch, record, checked_at=checked_at)
    status = refresh.load_status(session, checked_at=checked_at, enabled=True)
    assert status.state == ("retry_wait" if outcome == "failed" else "in_progress")
    assert (status.last_success_at, status.snapshot_id, status.receipt_id) == (
        previous.success,
        previous.snapshot_id,
        previous.receipt_id,
    )


def test_outer_before_attempt_with_all_sources_inside_window_is_not_a_legal_batch():
    batch = batch_at(NOW)
    payload = batch.model_dump(mode="json")
    payload["received_at"] = NOW - timedelta(microseconds=1)
    with pytest.raises(StockProfileRejected):
        admit(payload, now=NOW)


def test_outer_window_has_its_own_defense_after_storage_validation(monkeypatch):
    batch = batch_at(NOW)
    record = success(batch, attempt=NOW, outcome="published")
    checked_at = record.success
    session, engine, operations = install(monkeypatch, batch, record, checked_at=checked_at)
    validated = refresh.storage._validated_receipt
    # Deliberately impossible after today's storage admission: isolate the
    # outer-window guard so a future storage refactor cannot remove this check.
    invalid = batch.model_copy(update={"received_at": NOW - timedelta(microseconds=1)})

    def returned(_session, row, *, now):
        saved, original, _batch = validated(_session, row, now=now)
        return saved, original, invalid

    monkeypatch.setattr(refresh.storage, "load_profile", lambda *_args: None)
    monkeypatch.setattr(refresh.storage, "_validated_receipt", returned)
    with pytest.raises(RefreshInvalid, match="STOCK_PROFILE_REFRESH_STATE_INVALID"):
        refresh.load_status(session, checked_at=checked_at, enabled=True)
    with pytest.raises(RefreshInvalid, match="STOCK_PROFILE_REFRESH_STATE_INVALID"):
        refresh.sweep(engine, now=checked_at)
    assert operations == ["acquire", "owned", "close"]


@pytest.fixture
def writable(monkeypatch):
    """Only local transaction state; no engine, SQL driver or collector is used."""
    state = SimpleNamespace(
        clock=NOW,
        record=None,
        facts=[],
        trace=[],
        active=False,
        cleanup_error=None,
        rollback_error=None,
        rollback_clock=None,
        commit_unknown=False,
        publish_error=None,
    )

    class Transaction:
        def __init__(self):
            assert not state.active
            self.baseline = deepcopy((state.record, state.facts))
            self.is_active = state.active = True

        def __enter__(self):
            return self

        def __exit__(self, kind, _value, _traceback):
            self.commit() if kind is None else self.rollback()

        def commit(self):
            assert self.is_active
            self.is_active = state.active = False
            state.trace.append("commit")
            if state.commit_unknown and state.record.outcome in {"published", "unchanged"}:
                raise RuntimeError("SYNTHETIC_COMMIT_UNCONFIRMED")

        def rollback(self):
            state.trace.append("rollback")
            if state.rollback_error is not None:
                raise state.rollback_error
            assert self.is_active
            state.record, state.facts = deepcopy(self.baseline)
            self.is_active = state.active = False
            if state.rollback_clock is not None:
                state.clock = state.rollback_clock

    connection = SimpleNamespace(begin=Transaction)
    engine = SimpleNamespace(
        connect=lambda: nullcontext(connection),
        url=SimpleNamespace(database="laicai_test_stock_refresh_writable"),
    )

    class Lease:
        def __init__(self, actual, database):
            assert actual is connection and database == engine.url.database
            self.connection = connection

        def acquire(self):
            return True

        def assert_owned(self):
            state.trace.append("owned")

        def close(self):
            state.trace.append("close")
            if state.cleanup_error is not None:
                raise state.cleanup_error

    def write(_session, record):
        assert state.active
        # Exercise the original closed status codec, not a permissive dict.
        state.record = decode_record(encode_record(record))
        state.trace.append(record.outcome)

    def collect():
        assert not state.active and state.record.outcome == "in_progress"
        state.clock = state.record.attempt + timedelta(seconds=2)
        return batch_at(state.record.attempt + timedelta(seconds=1))

    def publish(_session, batch):
        assert state.active
        state.facts.append(batch)
        if state.publish_error is not None:
            state.clock += timedelta(seconds=4)
            raise state.publish_error
        return {
            "snapshot_id": snapshot(batch).id,
            "receipt_id": receipt(batch).id,
            "snapshot_created": True,
            "receipt_created": True,
        }

    session = SimpleNamespace(begin=nullcontext)
    monkeypatch.setattr(refresh, "Session", lambda *_args, **_kwargs: nullcontext(session))
    monkeypatch.setattr(refresh, "_Lease", Lease)
    monkeypatch.setattr(refresh, "database_health", lambda _engine: SimpleNamespace(status="ready"))
    monkeypatch.setattr(refresh, "_validated_state", lambda _session, **_kwargs: state.record)
    monkeypatch.setattr(refresh, "_catalog", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(refresh, "_write", write)
    monkeypatch.setattr(refresh, "utc_now", lambda: state.clock)
    monkeypatch.setattr(refresh, "collect", collect)
    monkeypatch.setattr(refresh.storage, "load_profile", lambda *_args: {"profile": None})
    monkeypatch.setattr(refresh.storage, "publish", publish)
    return SimpleNamespace(state=state, engine=engine)


@pytest.mark.parametrize("previous_success", [False, True])
@pytest.mark.parametrize("cleanup_fails", [False, True])
def test_unknown_source_exit_keeps_pending_and_original_error_not_lease_cleanup(
    writable, monkeypatch, previous_success, cleanup_fails
):
    state = writable.state
    if previous_success:
        old = success(batch_at(NOW), attempt=NOW, outcome="published")
        state.record, state.clock = old, old.next_attempt
    attempt = state.clock
    error = StockProfileTransportError(
        "STOCK_PROFILE_CLEANUP_UNCONFIRMED", child_pid=321, child_started_at=NOW
    )
    # Internal process anchors are not part of any public CLI/status DTO.
    if cleanup_fails:
        state.cleanup_error = RefreshInvalid("STOCK_PROFILE_REFRESH_CLEANUP_FAILED")

    def unknown():
        assert not state.active and state.record.outcome == "in_progress"
        raise error

    monkeypatch.setattr(refresh, "collect", unknown)
    with pytest.raises(StockProfileTransportError) as caught:
        refresh.sweep(writable.engine, now=attempt)
    assert caught.value is error and caught.value.code == "STOCK_PROFILE_CLEANUP_UNCONFIRMED"
    assert state.record.outcome == "in_progress" and state.record.finished is None
    assert "failed" not in state.trace and not state.facts
    assert state.record.attempt == attempt
    assert state.record.success == (old.success if previous_success else None)
    assert state.trace[-1] == "close"


@pytest.mark.parametrize(
    "code",
    ["STOCK_PROFILE_SOURCE_UNAVAILABLE", "STOCK_PROFILE_TIMEOUT", "STOCK_PROFILE_RESPONSE_INVALID"],
)
def test_confirmed_transport_failure_keeps_existing_controlled_backoff(writable, monkeypatch, code):
    state = writable.state

    def rejected():
        state.clock = NOW + timedelta(seconds=3)
        raise StockProfileTransportError(code)

    monkeypatch.setattr(refresh, "collect", rejected)
    assert refresh.sweep(writable.engine, now=NOW) == {
        "status": "failed",
        "reason_code": "STOCK_PROFILE_REFRESH_SOURCE_REJECTED",
    }
    assert state.record.finished == NOW + timedelta(seconds=3)
    assert state.record.next_attempt == NOW + retry_interval(1)
    assert state.record.success is None and not state.facts


def test_confirmed_rollback_samples_failure_completion_after_processing_and_rollback(writable):
    state = writable.state
    state.publish_error = RuntimeError("SYNTHETIC_PRIVATE_PUBLISH_FAILURE")
    state.rollback_clock = NOW + timedelta(seconds=9)
    assert refresh.sweep(writable.engine, now=NOW) == {
        "status": "failed",
        "reason_code": "STOCK_PROFILE_REFRESH_FAILED",
    }
    assert state.record.finished == state.clock == NOW + timedelta(seconds=9)
    assert state.record.next_attempt == NOW + retry_interval(1)
    assert state.record.success is None and not state.facts
    assert state.trace.index("rollback") < state.trace.index("failed")


def test_post_rollback_clock_before_source_finish_leaves_pending_not_invented_failure(writable):
    state = writable.state
    state.publish_error = RuntimeError("SYNTHETIC_PRIVATE_PUBLISH_FAILURE")
    state.rollback_clock = NOW + timedelta(seconds=1)
    with pytest.raises(RefreshInvalid, match="STOCK_PROFILE_REFRESH_CLOCK_INVALID"):
        refresh.sweep(writable.engine, now=NOW)
    assert state.record.outcome == "in_progress" and "failed" not in state.trace
    assert not state.facts


def test_unknown_rollback_never_writes_a_new_failure(writable):
    state = writable.state
    state.publish_error = RuntimeError("SYNTHETIC_PRIVATE_PUBLISH_FAILURE")
    error = RuntimeError("SYNTHETIC_ROLLBACK_UNCONFIRMED")
    state.rollback_error = error
    with pytest.raises(RuntimeError) as caught:
        refresh.sweep(writable.engine, now=NOW)
    assert caught.value is error and "failed" not in state.trace


def test_success_commit_unknown_is_not_caught_as_a_confirmed_rollback(writable):
    state = writable.state
    state.commit_unknown = True
    with pytest.raises(RuntimeError, match="SYNTHETIC_COMMIT_UNCONFIRMED"):
        refresh.sweep(writable.engine, now=NOW)
    assert state.record.outcome == "published" and len(state.facts) == 1
    assert "rollback" not in state.trace and "failed" not in state.trace
