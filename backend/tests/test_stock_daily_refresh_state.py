"""Offline schedule transactions and actual immutable-receipt reconstruction.

Prices/clocks and transactions here are explicitly synthetic local doubles.
No engine, provider, subprocess, socket or PostgreSQL resource is started.
"""

from contextlib import nullcontext
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from stock_daily_test_support import STARTED, collection

from laicai.market import stock_daily_refresh as refresh
from laicai.market.catalog import stock_candidate_instrument
from laicai.market.models import Instrument
from laicai.market.providers.stock_daily_transport import StockDailyTransportError
from laicai.market.stock_daily_contract import (
    admit,
    fact_digest,
    fact_payload,
    receipt_digest,
)
from laicai.market.stock_daily_models import StockDailyReceipt, StockDailySnapshot
from laicai.market.stock_daily_refresh_contract import (
    KEYS,
    RefreshInvalid,
    decode_record,
    encode_record,
    next_check_at,
    retry_interval,
)

PRIVATE = "SYNTHETIC_PRIVATE_DAILY_DRIVER_MESSAGE"


class State:
    def __init__(self):
        self.metadata, self.snapshots, self.receipts = {}, {}, {}
        self.identity = SimpleNamespace(**stock_candidate_instrument().model_dump())
        self.clock = STARTED
        self.trace, self.source_calls = [], 0
        self.busy = self.lost = self.close_error = self.commit_lost = False
        self.write_error = False
        self.active = False

    @property
    def record(self):
        return decode_record(self.metadata)

    def checkpoint(self):
        return deepcopy((self.metadata, self.snapshots, self.receipts, self.identity))

    def restore(self, previous):
        self.metadata, self.snapshots, self.receipts, self.identity = previous


class Transaction:
    def __init__(self, state):
        assert not state.active
        self.state, self.baseline, self.is_active = state, state.checkpoint(), True
        state.active = True

    def __enter__(self):
        return self

    def __exit__(self, kind, _value, _traceback):
        if kind is None:
            self.commit()
        else:
            self.rollback()

    def commit(self):
        assert self.is_active
        self.state.active = self.is_active = False
        if self.state.commit_lost and self.state.record.outcome in {"published", "unchanged"}:
            raise RuntimeError(PRIVATE)

    def rollback(self):
        assert self.is_active
        self.state.restore(self.baseline)
        self.state.active = self.is_active = False


def _publish(state, batch):
    """Transaction-double writer; read verification uses actual production hashes."""
    assert state.active
    payload = batch.model_dump(mode="json")
    fact, receipt_id = fact_payload(batch), receipt_digest(batch)
    snapshot_id = fact_digest(fact)
    created = snapshot_id not in state.snapshots
    times = dict(
        started_at=batch.started_at,
        completed_at=batch.completed_at,
        recorded_at=state.clock,
    )
    if created:
        state.snapshots[snapshot_id] = SimpleNamespace(
            id=snapshot_id,
            instrument_id=refresh.INSTRUMENT_ID,
            first_receipt_id=receipt_id,
            payload=fact,
            **times,
        )
    state.receipts[receipt_id] = SimpleNamespace(
        id=receipt_id,
        instrument_id=refresh.INSTRUMENT_ID,
        snapshot_id=snapshot_id,
        ordinal=len(state.receipts) + 1,
        payload=payload,
        **times,
    )
    state.identity.verification_status = "verified"
    state.identity.capabilities["daily_bars"] = {
        "status": "available",
        "reason_code": refresh.storage.AVAILABLE_CODE,
        "reason": "Explicit synthetic unit-test display capability",
    }
    return dict(
        snapshot_id=snapshot_id,
        receipt_id=receipt_id,
        snapshot_created=created,
        receipt_created=True,
    )


@pytest.fixture
def env(monkeypatch, capsys, caplog):
    state = State()
    connection = SimpleNamespace(begin=lambda: Transaction(state))
    engine = SimpleNamespace(
        connect=lambda: nullcontext(connection),
        url=SimpleNamespace(database="laicai_test_stock_daily_refresh_pure"),
    )

    class Session:
        no_autoflush = nullcontext()

        def begin(self):
            return nullcontext()

        def get(self, model, identifier):
            if model is Instrument:
                return state.identity if identifier == refresh.INSTRUMENT_ID else None
            if model is StockDailySnapshot:
                return state.snapshots.get(identifier)
            if model is StockDailyReceipt:
                return state.receipts.get(identifier)
            pytest.fail("UNEXPECTED_MODEL_READ", pytrace=False)

        def scalar(self, statement):
            model = statement.column_descriptions[0]["entity"]
            if model is Instrument:
                return state.identity
            if model is StockDailySnapshot:
                return next(iter(state.snapshots), None)
            if model is StockDailyReceipt:
                ordinal = statement.compile().params["ordinal_1"]
                return next((r for r in state.receipts.values() if r.ordinal == ordinal), None)
            pytest.fail("UNEXPECTED_SCALAR_READ", pytrace=False)

        def execute(self, statement):
            assert str(statement).startswith("SELECT platform_metadata.key")
            return SimpleNamespace(all=lambda: list(state.metadata.items()))

    session = Session()

    class Lease:
        def __init__(self, actual, database):
            assert actual is connection and database == engine.url.database
            self.connection = connection

        def acquire(self):
            state.trace.append("acquire")
            return not state.busy

        def assert_owned(self):
            state.trace.append("owned")
            if state.lost:
                raise RefreshInvalid("STOCK_DAILY_REFRESH_OWNERSHIP_LOST")

        def close(self):
            state.trace.append("close")
            if state.close_error or state.lost:
                raise RefreshInvalid("STOCK_DAILY_REFRESH_CLEANUP_FAILED")

    def latest(_session):
        return max(state.receipts.values(), key=lambda item: item.ordinal, default=None)

    def write(_session, record):
        assert state.active
        state.trace.append(record.outcome)
        encoded = encode_record(record)
        if state.write_error and record.outcome in {"published", "unchanged"}:
            state.metadata[KEYS[0]] = encoded[KEYS[0]]
            raise RuntimeError(PRIVATE)
        state.metadata = encoded

    def collect():
        assert not state.active and state.record.outcome == "in_progress"
        state.source_calls += 1
        state.trace.append("collect")
        raw = collection(started_at=state.record.attempt + timedelta(seconds=1))
        state.clock = state.record.attempt + timedelta(seconds=4)
        return raw

    monkeypatch.setattr(refresh, "database_health", lambda _engine: SimpleNamespace(status="ready"))
    monkeypatch.setattr(refresh, "Session", lambda *_args, **_kwargs: nullcontext(session))
    monkeypatch.setattr(refresh, "_Lease", Lease)
    monkeypatch.setattr(refresh, "_write", write)
    monkeypatch.setattr(refresh, "utc_now", lambda: state.clock)
    monkeypatch.setattr(refresh.storage, "utc_now", lambda: state.clock)
    monkeypatch.setattr(refresh.storage, "_database", lambda _session: None)
    monkeypatch.setattr(refresh.storage, "_latest", latest)
    monkeypatch.setattr(refresh.storage, "publish", lambda _session, batch: _publish(state, batch))
    yield SimpleNamespace(state=state, engine=engine, session=session, collect=collect)
    captured = capsys.readouterr()
    assert PRIVATE not in captured.out + captured.err + caplog.text


def run(env, *, now=None, collect=None):
    now = now if now is not None else env.state.clock
    env.state.clock = now
    return refresh.sweep(env.engine, now=now, collect=collect if collect else env.collect)


def test_first_collection_commits_pending_before_io_then_atomic_new_receipt_and_plan(env):
    result = run(env)
    record = env.state.record
    assert result["status"] == "published" and result["receipt_created"] is True
    assert record.success == record.finished == STARTED + timedelta(seconds=4)
    assert record.next_attempt == next_check_at(record.finished)
    assert record.snapshot_id == result["snapshot_id"] and record.receipt_id == result["receipt_id"]
    assert env.state.trace.index("in_progress") < env.state.trace.index("collect")
    assert env.state.source_calls == 1 and not env.state.active
    assert (
        refresh.load_status(env.session, checked_at=record.success, enabled=True).state
        == "scheduled"
    )


def test_not_due_and_busy_make_no_source_or_schedule_changes(env):
    run(env)
    baseline = env.state.checkpoint()
    assert run(env, now=env.state.record.next_attempt - timedelta(microseconds=1)) == {
        "status": "not_due"
    }
    assert env.state.checkpoint() == baseline and env.state.source_calls == 1
    env.state.busy = True
    assert run(env, now=env.state.record.next_attempt) == {"status": "busy"}
    assert env.state.checkpoint() == baseline and env.state.source_calls == 1


def test_new_same_content_receipt_keeps_original_fact_and_next_cutoff(env):
    # Simulate a valid finite publication predating the first scheduler record.
    # No status is deleted/relabelled, and the subsequent sweep is a real first
    # due check over those explicitly synthetic immutable rows.
    env.state.clock = STARTED + timedelta(seconds=4)
    batch = admit(collection(started_at=STARTED + timedelta(seconds=1)), now=env.state.clock)
    env.state.active = True
    first = _publish(env.state, batch)
    env.state.active = False
    original = deepcopy(env.state.snapshots[first["snapshot_id"]])
    attempt = STARTED + timedelta(minutes=20)
    second = run(env, now=attempt)
    assert second["status"] == "unchanged" and second["snapshot_created"] is False
    assert second["receipt_id"] != first["receipt_id"]
    assert env.state.snapshots[first["snapshot_id"]].__dict__ == original.__dict__
    assert len(env.state.snapshots) == 1 and len(env.state.receipts) == 2
    record = env.state.record
    assert (
        refresh.load_status(env.session, checked_at=record.success, enabled=True).receipt_id
        == second["receipt_id"]
    )


@pytest.mark.parametrize("after_source", [False, True], ids=["before-source", "during-source"])
def test_withdrawal_never_reopens_display_permission(env, after_source):
    def withdraw():
        env.state.identity.capabilities["daily_bars"] = {
            "status": "disabled",
            "reason_code": "OPERATOR_WITHDRAWN",
            "reason": "withdrawn",
        }

    def collect():
        raw = env.collect()
        withdraw()
        return raw

    if not after_source:
        withdraw()
        with pytest.raises(refresh.storage.StockDailyStorageRejected, match="STOCK_DAILY_DISABLED"):
            run(env)
        assert env.state.metadata == {} and env.state.source_calls == 0
    else:
        assert run(env, collect=collect) == {
            "status": "failed",
            "reason_code": "STOCK_DAILY_REFRESH_ACCESS_WITHDRAWN",
        }
        assert env.state.record.outcome == "failed" and env.state.source_calls == 1
    assert env.state.identity.capabilities["daily_bars"]["status"] == "disabled"
    assert not env.state.snapshots and not env.state.receipts


@pytest.mark.parametrize(
    "reason", ["STOCK_DAILY_SOURCE_BUSY", "STOCK_DAILY_TIMEOUT", "STOCK_DAILY_SOURCE_UNAVAILABLE"]
)
def test_confirmed_source_failures_backoff_without_publishing(env, reason):
    def collect():
        assert env.state.record.outcome == "in_progress" and not env.state.active
        env.state.clock += timedelta(seconds=1)
        raise StockDailyTransportError(reason)

    assert run(env, collect=collect) == {
        "status": "failed",
        "reason_code": "STOCK_DAILY_REFRESH_SOURCE_REJECTED",
    }
    record = env.state.record
    assert record.failures == 1 and record.next_attempt == STARTED + retry_interval(1)
    assert record.success is record.snapshot_id is record.receipt_id is None
    assert not env.state.snapshots and not env.state.receipts


@pytest.mark.parametrize("cleanup_fails", [False, True])
def test_source_exit_unknown_keeps_original_error_instance_and_pending(env, cleanup_fails):
    error = StockDailyTransportError("STOCK_DAILY_CLEANUP_UNCONFIRMED", child_pid=123)
    env.state.close_error = cleanup_fails

    def collect():
        raise error

    with pytest.raises(StockDailyTransportError) as caught:
        run(env, collect=collect)
    assert caught.value is error and vars(caught.value)["code"] == "STOCK_DAILY_CLEANUP_UNCONFIRMED"
    assert env.state.record.outcome == "in_progress"
    assert "failed" not in env.state.trace and not env.state.receipts


def test_unknown_success_commit_is_not_overwritten_as_failed(env):
    env.state.commit_lost = True
    with pytest.raises(RuntimeError):
        run(env)
    assert env.state.record.outcome == "published"
    assert len(env.state.snapshots) == len(env.state.receipts) == 1
    assert "failed" not in env.state.trace
    env.state.commit_lost = False
    assert run(env) == {"status": "not_due"}
    assert env.state.source_calls == 1


def test_partial_completion_metadata_write_rolls_back_fact_receipt_and_capability(env):
    baseline = deepcopy(env.state.identity)
    env.state.write_error = True
    assert run(env) == {"status": "failed", "reason_code": "STOCK_DAILY_REFRESH_FAILED"}
    assert env.state.record.outcome == "failed"
    assert env.state.identity.__dict__ == baseline.__dict__
    assert not env.state.snapshots and not env.state.receipts
    assert set(env.state.metadata) == set(KEYS)


def test_lock_loss_after_collection_cannot_publish_or_reconnect(env):
    def collect():
        raw = env.collect()
        env.state.lost = True
        return raw

    with pytest.raises(RefreshInvalid, match="STOCK_DAILY_REFRESH_CLEANUP_FAILED"):
        run(env, collect=collect)
    assert env.state.record.outcome == "in_progress"
    assert not env.state.snapshots and not env.state.receipts
    assert "failed" not in env.state.trace


def test_interrupted_attempt_remains_unconfirmed_until_due_and_counts_as_failure(env):
    def crash():
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        run(env, collect=crash)
    pending = env.state.record
    assert pending.outcome == "in_progress" and pending.failures == 0
    assert (
        refresh.load_status(
            env.session, checked_at=STARTED + timedelta(seconds=100), enabled=True
        ).state
        == "unconfirmed"
    )
    assert run(env, now=pending.next_attempt - timedelta(microseconds=1)) == {"status": "not_due"}

    def fail():
        raise RuntimeError(PRIVATE)

    assert run(env, now=pending.next_attempt, collect=fail)["status"] == "failed"
    assert env.state.record.failures == 2
    assert env.state.record.next_attempt == pending.next_attempt + retry_interval(2)


@pytest.mark.parametrize("outcome", ["published", "unchanged"])
def test_hash_valid_old_receipt_cannot_claim_a_new_success_window(env, outcome):
    run(env)
    previous = env.state.record
    attempt = previous.next_attempt
    env.state.metadata = encode_record(
        replace(
            previous,
            attempt=attempt,
            finished=attempt,
            success=attempt,
            next_attempt=next_check_at(attempt),
            outcome=outcome,
            reason="STOCK_DAILY_REFRESH_" + outcome.upper(),
        )
    )
    row = env.state.receipts[previous.receipt_id]
    # Original immutable rows genuinely reconstruct. Rejection is the refresh
    # claim's later attempt, not a bad payload hash or artificial storage error.
    assert refresh.storage._validated(env.session, row, now=attempt)[
        1
    ].started_at == STARTED + timedelta(seconds=1)
    with pytest.raises(RefreshInvalid):
        refresh.load_status(env.session, checked_at=attempt, enabled=True)
    with pytest.raises(RefreshInvalid):
        run(env, now=attempt)
    assert env.state.source_calls == 1


def test_receipt_sql_offset_normalizes_and_keeps_original_fact_times(env):
    run(env)
    expected = refresh.load_status(env.session, checked_at=env.state.clock, enabled=True)
    offset = timezone(timedelta(hours=8))
    for row in [*env.state.snapshots.values(), *env.state.receipts.values()]:
        for name in ("started_at", "completed_at", "recorded_at"):
            setattr(row, name, getattr(row, name).astimezone(offset))
    assert refresh.load_status(env.session, checked_at=env.state.clock, enabled=True) == expected


@pytest.mark.parametrize("missing", range(3))
def test_partial_status_and_bad_latest_fail_even_when_collection_config_is_off(env, missing):
    run(env)
    env.state.metadata.pop(KEYS[missing])
    with pytest.raises(RefreshInvalid):
        refresh.load_status(env.session, checked_at=env.state.clock, enabled=False)
    assert env.state.source_calls == 1


@pytest.mark.parametrize("delta", [-1, 5], ids=["starts-before-attempt", "future-collection"])
def test_new_success_cannot_use_old_or_future_source_window(env, delta):
    def collect():
        env.state.clock = STARTED + timedelta(seconds=4)
        return collection(started_at=STARTED + timedelta(seconds=delta))

    assert run(env, collect=collect) == {
        "status": "failed",
        "reason_code": "STOCK_DAILY_REFRESH_FAILED",
    }
    assert not env.state.receipts and not env.state.snapshots
    assert env.state.record.success is None


def test_source_own_start_crossing_1730_not_attempt_determines_requested_end(env):
    attempt = datetime(2026, 10, 21, 9, 29, 59, tzinfo=UTC)
    assert run(env, now=attempt)["status"] == "published"
    row = env.state.receipts[env.state.record.receipt_id]
    assert row.payload["started_at"].startswith("2026-10-21T09:30:00")
    assert row.payload["request"]["end_date"] == "2026-10-21"


@pytest.mark.parametrize("outcome", ["failed", "in_progress"])
def test_prior_success_remains_its_own_receipt_when_later_attempt_fails_or_is_interrupted(
    env, outcome
):
    first = run(env)
    previous = env.state.record
    attempt = previous.next_attempt

    def collect():
        if outcome == "in_progress":
            raise KeyboardInterrupt
        raise RuntimeError(PRIVATE)

    if outcome == "in_progress":
        with pytest.raises(KeyboardInterrupt):
            run(env, now=attempt, collect=collect)
    else:
        assert run(env, now=attempt, collect=collect)["status"] == "failed"
    status = refresh.load_status(
        env.session, checked_at=attempt + timedelta(seconds=1), enabled=True
    )
    assert (status.last_success_at, status.snapshot_id, status.receipt_id) == (
        previous.success,
        first["snapshot_id"],
        first["receipt_id"],
    )
    assert status.state == ("in_progress" if outcome == "in_progress" else "retry_wait")
    assert len(env.state.snapshots) == len(env.state.receipts) == 1


def test_initial_disabled_marker_is_not_a_reopen_path_once_receipts_exist(env):
    run(env)
    env.state.identity.capabilities["daily_bars"] = stock_candidate_instrument().model_dump()[
        "capabilities"
    ]["daily_bars"]
    with pytest.raises(refresh.storage.StockDailyStorageRejected, match="STOCK_DAILY_DISABLED"):
        run(env, now=env.state.record.next_attempt)
    assert env.state.source_calls == 1


def test_duplicate_old_receipt_result_cannot_mark_a_new_check_success(env, monkeypatch):
    original = refresh.storage.publish

    def duplicate(session, batch):
        result = original(session, batch)
        return {**result, "receipt_created": False}

    monkeypatch.setattr(refresh.storage, "publish", duplicate)
    assert run(env)["status"] == "failed"
    assert env.state.record.success is None and not env.state.receipts


def test_registration_after_claimed_success_rejects_even_with_valid_source_and_hashes(env):
    run(env)
    record = env.state.record
    later = record.success + timedelta(microseconds=1)
    for row in [*env.state.snapshots.values(), *env.state.receipts.values()]:
        row.recorded_at = later
    row = env.state.receipts[record.receipt_id]
    assert refresh.storage._validated(env.session, row, now=later)[1].started_at < later
    with pytest.raises(
        refresh.storage.StockDailyStorageRejected, match="STOCK_DAILY_RECEIPT_MISMATCH"
    ):
        refresh.load_status(env.session, checked_at=later, enabled=True)
