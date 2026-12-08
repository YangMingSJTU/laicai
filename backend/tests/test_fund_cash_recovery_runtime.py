"""Transaction-bound recovery orchestration; synthetic DB/guard, no resource IO."""

from contextlib import nullcontext
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace

import pytest
from test_fund_cash_recovery_contract import GUARD, HEAD, NOW, record, started, state

from laicai.market import fund_cash_recovery as runtime
from laicai.market import fund_cash_recovery_contract as contract
from laicai.market.fund_cash_refresh_contract import encode_record
from laicai.market.providers import sse_fund_cash_collection as source


@pytest.fixture
def env(monkeypatch):
    previous = record()
    first = started(previous)
    view = contract.preview(previous, first, **state())
    rearm = contract.apply(view.token, previous, first, request_id="b" * 32, **state())
    trace = []
    current = SimpleNamespace(head_id="1" * 64, started=first, rearm=rearm, consumed=None)
    value = SimpleNamespace(
        previous=previous,
        first=first,
        rearm=rearm,
        current=current,
        trace=trace,
        head=deepcopy(HEAD),
        database=(first.database_name, first.database_oid),
        guards=[],
        error=None,
    )

    class Guard:
        def __init__(self, anchor, label):
            self.saved, self.label, self.closed = deepcopy(anchor), label, False
            value.guards.append(self)

        def anchor(self):
            assert not self.closed
            return deepcopy(self.saved)

        def close(self):
            self.closed = True
            trace.append(self.label + "-close")

    def probe(_root, anchor):
        trace.append("probe-original")
        assert anchor == first.guard.model_dump(mode="json")
        return Guard(anchor, "original")

    def create(_root, attempt):
        trace.append("create-new")
        return Guard({**GUARD, "attempt_id": attempt}, "new")

    def append(_session, **arguments):
        trace.append("append-consumed" if "new_started" in arguments else "append-started")
        assert arguments["expected_head_id"] == current.head_id
        assert arguments["instrument_id"] == "XSHG:510300"
        value.appended = arguments
        if value.error is not None:
            raise value.error

    monkeypatch.setattr(runtime, "guard_directory", lambda **_kw: object())
    monkeypatch.setattr(runtime, "_database", lambda _s: value.database)
    monkeypatch.setattr(runtime, "_head", lambda _s, _now: value.head)
    monkeypatch.setattr(runtime.store, "load_state", lambda *_a, **_kw: current)
    monkeypatch.setattr(runtime.store, "append_started", append)
    monkeypatch.setattr(runtime.store, "append_consumed", append)
    monkeypatch.setattr(runtime.guards, "probe_guard", probe)
    monkeypatch.setattr(runtime.guards, "create_guard", create)
    monkeypatch.setattr(source, "_QUARANTINE", None)
    return value


def _new(env, at):
    return replace(env.previous, attempt=at)


def test_normal_attempt_appends_started_before_source_and_holds_new_guard(env):
    env.current.started = env.current.rearm = None
    pending = replace(env.previous, success=None, snapshot_id=None, receipt_id=None, failures=0)
    result = runtime.prepare_attempt(object(), None, pending, now=NOW)
    assert result.status is None and not result.guard.closed and result.proof is None
    assert env.trace == ["create-new", "append-started"]
    event = env.appended["started"]
    assert event.original_pending_digest == contract.pending_digest(pending)
    assert event.source_head.model_dump() == HEAD
    result.close()
    assert result.guard.closed


@pytest.mark.parametrize("missing", ["started", "rearm"])
def test_pending_without_a_complete_current_permit_stays_unknown_without_os_io(env, missing):
    setattr(env.current, missing, None)
    result = runtime.prepare_attempt(object(), env.previous, _new(env, NOW), now=NOW)
    assert result.status == "unconfirmed" and env.trace == []
    assert result.guard is result.proof is None


def test_approved_not_due_preserves_all_original_keys_and_creates_no_attempt(env):
    before = encode_record(env.previous)
    result = runtime.prepare_attempt(object(), env.previous, _new(env, NOW), now=NOW)
    assert result.status == "not_due"
    assert env.trace == ["probe-original", "original-close"]
    assert encode_record(env.previous) == before


def test_due_consumes_exact_intent_and_appends_new_started_with_proof_held(env):
    at = contract._moment(env.rearm.next_attempt_at)
    before = encode_record(env.previous)
    result = runtime.prepare_attempt(object(), env.previous, _new(env, at), now=at)
    assert result.status is None and result.proof is not None
    assert env.trace == ["probe-original", "create-new", "append-consumed"]
    assert all(not held.closed for held in env.guards)
    assert encode_record(env.previous) == before
    assert env.appended["new_started"].attempt_at == at.isoformat()
    result.close()
    assert env.trace[-2:] == ["original-close", "new-close"]


def test_quarantined_parent_rethrows_same_original_before_any_read_or_consume(env, monkeypatch):
    original = source.CollectionCleanupUnconfirmed(child_pid=123, child_started_at=NOW)
    monkeypatch.setattr(source, "_QUARANTINE", (object(), NOW, original))
    with pytest.raises(source.CollectionCleanupUnconfirmed) as caught:
        runtime.prepare_attempt(object(), env.previous, _new(env, NOW), now=NOW)
    assert caught.value is original and env.trace == []


def test_same_name_different_actual_database_oid_rejects_before_guard_access(env):
    env.database = (env.first.database_name, env.first.database_oid + 1)
    with pytest.raises(contract.RecoveryRejected):
        runtime.prepare_attempt(object(), env.previous, _new(env, NOW), now=NOW)
    assert env.trace == []


def test_new_source_head_after_rearm_rejects_without_new_token_or_consumption(env):
    env.head = {**HEAD, "ordinal": HEAD["ordinal"] + 1}
    with pytest.raises(contract.RecoveryRejected):
        runtime.prepare_attempt(object(), env.previous, _new(env, NOW), now=NOW)
    assert env.trace == ["probe-original", "original-close"]


def test_missing_three_keys_cannot_start_over_existing_event_history(env):
    with pytest.raises(contract.RecoveryRejected):
        runtime.prepare_attempt(object(), None, _new(env, NOW), now=NOW)
    assert env.trace == []


def test_failed_event_append_closes_both_owned_refs_and_keeps_original_error(env):
    at = contract._moment(env.rearm.next_attempt_at)
    env.error = RuntimeError("SYNTHETIC_EVENT_WRITE_UNCONFIRMED")
    with pytest.raises(RuntimeError) as caught:
        runtime.prepare_attempt(object(), env.previous, _new(env, at), now=at)
    assert caught.value is env.error
    assert env.trace[-2:] == ["original-close", "new-close"]
    assert all(held.closed for held in env.guards)


def test_event_write_unknown_is_not_replaced_by_secondary_guard_rejection(env, monkeypatch):
    env.current.started = env.current.rearm = None
    env.error = RuntimeError("SYNTHETIC_EVENT_WRITE_UNCONFIRMED")

    class BadClose:
        def anchor(self):
            return {**GUARD, "attempt_id": "a" * 32}

        def close(self):
            raise runtime.guards.GuardRejected(runtime.guards.GuardCode.IN_USE)

    monkeypatch.setattr(runtime, "uuid4", lambda: SimpleNamespace(hex="a" * 32))
    monkeypatch.setattr(runtime.guards, "create_guard", lambda *_a: BadClose())
    with pytest.raises(RuntimeError) as caught:
        runtime.prepare_attempt(object(), None, env.previous, now=NOW)
    assert caught.value is env.error


@pytest.fixture
def operation(env, monkeypatch):
    from laicai.market import fund_cash_refresh as refresh

    env.current.rearm = None
    env.commit_error = env.proof_error = env.lease_error = env.connection_error = None
    env.committed = False

    class Transaction:
        def __enter__(self):
            return self

        def __exit__(self, kind, *_args):
            assert all(not guard.closed for guard in env.guards)
            if kind is None:
                env.trace.append("commit")
                env.committed = True
                if env.commit_error is not None:
                    raise env.commit_error

    class Connection:
        def begin(self):
            return Transaction()

        def execute(self, _statement):
            pass

        def close(self):
            env.trace.append("connection-close")
            if env.connection_error:
                raise env.connection_error

    connection = Connection()
    engine = SimpleNamespace(connect=lambda: connection, url=SimpleNamespace(database="test"))

    class Lease:
        def __init__(self, *_args):
            pass

        def acquire(self):
            return True

        def assert_owned(self):
            pass

        def close(self):
            env.trace.append("lease-close")
            if env.lease_error:
                raise env.lease_error

    class Session:
        def begin(self):
            return nullcontext()

    original_probe = runtime.guards.probe_guard

    def probe(*args):
        held = original_probe(*args)
        original_close = held.close

        def close():
            original_close()
            if env.proof_error:
                raise env.proof_error

        held.close = close
        return held

    monkeypatch.setattr(runtime, "database_health", lambda _e: SimpleNamespace(status="ready"))
    monkeypatch.setattr(runtime, "Session", lambda *_a, **_kw: nullcontext(Session()))
    monkeypatch.setattr(runtime, "utc_now", lambda: NOW)
    monkeypatch.setattr(runtime.guards, "probe_guard", probe)
    monkeypatch.setattr(refresh, "_Lease", Lease)
    monkeypatch.setattr(refresh, "_catalog", lambda *_a, **_kw: None)
    monkeypatch.setattr(refresh, "_validated_state", lambda *_a, **_kw: env.previous)
    monkeypatch.setattr(runtime.store, "append_rearm", lambda *_a, **_kw: None)
    env.engine = engine
    return env


def _apply(operation):
    token = contract.preview(operation.previous, operation.first, **state()).token
    return runtime.apply(operation.engine, token=token, request_id="b" * 32, now=NOW)


def test_apply_keeps_original_keys_and_holds_proof_until_commit(operation):
    before = encode_record(operation.previous)
    output = _apply(operation)
    assert output["status"] == "rearmed" and operation.committed
    assert operation.trace == [
        "probe-original",
        "commit",
        "original-close",
        "lease-close",
        "connection-close",
    ]
    assert encode_record(operation.previous) == before


def test_apply_rechecks_real_clock_after_source_head_admission(operation, monkeypatch):
    clock = [NOW]
    original = runtime._context

    def slow_admission(*args, **kwargs):
        context = original(*args, **kwargs)
        clock[0] += timedelta(seconds=60)
        return context

    monkeypatch.setattr(runtime, "utc_now", lambda: clock[0])
    monkeypatch.setattr(runtime, "_context", slow_admission)
    with pytest.raises(contract.RecoveryRejected):
        _apply(operation)
    assert not operation.committed


@pytest.mark.parametrize("phase", ["proof_error", "lease_error", "connection_error"])
def test_apply_unknown_commit_dominates_every_secondary_cleanup_rejection(operation, phase):
    original = RuntimeError("SYNTHETIC_COMMIT_ACK_UNKNOWN")
    operation.commit_error = original
    setattr(operation, phase, runtime.guards.GuardRejected(runtime.guards.GuardCode.IN_USE))
    with pytest.raises(RuntimeError) as caught:
        _apply(operation)
    assert caught.value is original
    assert operation.trace[-2:] == ["lease-close", "connection-close"]


@pytest.mark.parametrize("configured", ["", " ", "relative/state"])
def test_guard_directory_rejects_empty_or_relative_config_without_mkdir(monkeypatch, configured):
    monkeypatch.setenv("LAICAI_FUND_CASH_GUARD_DIR", configured)
    with pytest.raises(contract.RecoveryRejected):
        runtime.guard_directory(create=False)


def test_default_guard_directory_does_not_follow_working_directory_or_create_it(monkeypatch):
    monkeypatch.delenv("LAICAI_FUND_CASH_GUARD_DIR", raising=False)
    original = runtime.guard_directory()
    assert original.is_absolute() and original.name == "fund-cash-guards"
    monkeypatch.setattr(
        runtime.Path, "mkdir", lambda *_a, **_kw: pytest.fail("UNEXPECTED_FS_WRITE")
    )
    assert runtime.guard_directory() == original


def test_new_attempt_clock_cannot_precede_original_approval(env):
    at = contract._moment(env.rearm.approved_at) - timedelta(microseconds=1)
    with pytest.raises(contract.RecoveryRejected):
        runtime.prepare_attempt(object(), env.previous, _new(env, at), now=at)
    assert env.trace == ["probe-original", "original-close"]
