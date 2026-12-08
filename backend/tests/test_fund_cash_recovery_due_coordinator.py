"""Pure controller simulations, never evidence of an actual natural boundary."""

from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
import test_fund_cash_recovery_due_pg as due

from laicai.market.fund_cash_refresh_contract import RefreshRecord, encode_record

TARGET = datetime(2026, 10, 23, 16, 5, tzinfo=UTC)


def test_target_is_the_actual_original_next_boundary_not_an_arbitrary_delay(monkeypatch):
    monkeypatch.setattr(due, "_now", lambda: TARGET - timedelta(seconds=90))
    monkeypatch.setenv(due.TARGET_ENV, TARGET.isoformat())
    assert due._target() == TARGET
    for value in (
        (TARGET + timedelta(days=1)).isoformat(),
        TARGET.isoformat().replace("+00:00", "Z"),
        (TARGET + timedelta(seconds=1)).isoformat(),
    ):
        monkeypatch.setenv(due.TARGET_ENV, value)
        with pytest.raises(AssertionError):
            due._target()


@pytest.mark.parametrize("seconds", [29.999999, 0, -1, 120.000001, 3600])
def test_case_refuses_expired_or_too_early_target_before_resources(monkeypatch, seconds):
    monkeypatch.setattr(due, "_now", lambda: TARGET - timedelta(seconds=seconds))
    monkeypatch.setenv(due.TARGET_ENV, TARGET.isoformat())
    with pytest.raises(AssertionError):
        due._target()


def test_controller_waits_real_clock_without_starting_worker_or_rebasing(monkeypatch):
    moments = iter(
        [
            TARGET - timedelta(seconds=2),
            TARGET - timedelta(seconds=2),
            TARGET - timedelta(seconds=1),
            TARGET,
        ]
    )
    sleeps, deadlines = [], []
    monkeypatch.setattr(due, "_now", lambda: next(moments))
    monkeypatch.setattr(due.time, "sleep", lambda value: sleeps.append(value))
    monkeypatch.setattr(
        due.held, "_left", lambda deadline, cap: deadlines.append((deadline, cap)) or 0.1
    )
    value = due._wait_due(TARGET, 100.0)
    assert value == {
        "started_at": (TARGET - timedelta(seconds=2)).isoformat(),
        "finished_at": TARGET.isoformat(),
        "target_at": TARGET.isoformat(),
    }
    assert sleeps == [0.1, 0.1] and deadlines == [(100.0, 0.1)] * 3


def test_controller_clock_regression_is_not_a_longer_wait(monkeypatch):
    moments = iter(
        [
            TARGET - timedelta(seconds=2),
            TARGET - timedelta(seconds=1),
            TARGET - timedelta(seconds=3),
        ]
    )
    monkeypatch.setattr(due, "_now", lambda: next(moments))
    monkeypatch.setattr(due.time, "sleep", lambda value: None)
    monkeypatch.setattr(due.held, "_left", lambda *args: 0.1)
    with pytest.raises(AssertionError):
        due._wait_due(TARGET, 100.0)


def test_controller_monotonic_expiry_never_turns_into_boundary_success(monkeypatch):
    monkeypatch.setattr(due, "_now", lambda: TARGET - timedelta(seconds=1))
    monkeypatch.setattr(
        due.held, "_left", lambda *args: (_ for _ in ()).throw(due.held.normal.OutcomeUnconfirmed())
    )
    with pytest.raises(due.held.normal.OutcomeUnconfirmed):
        due._wait_due(TARGET, 100.0)


@pytest.mark.parametrize("ordinal,cap", [(1, 65), (2, 20)])
def test_worker_caps_preserve_source_budget_and_separate_restart(monkeypatch, ordinal, cap):
    calls = []
    monkeypatch.setattr(
        due.held, "_left", lambda deadline, maximum: calls.append((deadline, maximum)) or maximum
    )
    assert due._worker_budget(100, ordinal) == cap
    assert calls == [(100, cap)]


@pytest.mark.parametrize("ordinal,remaining", [(1, 64.999), (1, 10), (2, 5), (2, 0)])
def test_insufficient_budget_never_launches_an_underfunded_source_owner(
    monkeypatch, ordinal, remaining
):
    monkeypatch.setattr(due.held, "_left", lambda *args: remaining)
    with pytest.raises(due.held.normal.OutcomeUnconfirmed):
        due._worker_budget(100, ordinal)


@pytest.mark.parametrize("ordinal", [True, False, 0, 3, 1.0, "1", None])
def test_worker_ordinal_is_closed(monkeypatch, ordinal):
    monkeypatch.setattr(due.held, "_left", lambda *args: pytest.fail("budget accessed"))
    with pytest.raises(AssertionError):
        due._worker_budget(100, ordinal)


@pytest.mark.parametrize("close", [False, None, RuntimeError("private close failure")])
def test_guard_close_unconfirmed_cannot_be_hidden_by_successful_probe(monkeypatch, close):
    anchor = {"attempt_id": "a" * 32, "content_sha256": due.held.files.digest_bytes(b"guard")}
    rows = [{"kind": "started", "attempt_id": "a" * 32, "payload": {"guard": anchor}}]

    def finish():
        if isinstance(close, BaseException):
            raise close
        return close

    monkeypatch.setattr(
        due.guards,
        "probe_guard",
        lambda *args: SimpleNamespace(
            anchor=lambda: anchor,
            close=finish,
            _handle=123,
            _backend=SimpleNamespace(read=lambda handle: b"guard"),
        ),
    )
    monkeypatch.setattr(due.held.files, "read_bounded", lambda *args: b"guard")
    with pytest.raises(due.held.normal.OutcomeUnconfirmed):
        due._guard_proofs(due.held.ROOT, rows)


def test_guard_bytes_use_the_admitted_exclusive_native_handle_not_a_path_reopen(monkeypatch):
    rows, calls = [], []
    for index in (1, 2):
        attempt = f"{index:032x}"
        anchor = {"attempt_id": attempt, "content_sha256": due.held.files.digest_bytes(b"guard")}
        rows.append({"kind": "started", "attempt_id": attempt, "payload": {"guard": anchor}})

    def probe(root, anchor):
        handle = object()

        def read(actual):
            assert actual is handle
            calls.append(("read", anchor["attempt_id"]))
            return b"guard"

        return SimpleNamespace(
            anchor=lambda: anchor,
            _handle=handle,
            _backend=SimpleNamespace(read=read),
            close=lambda: calls.append(("close", anchor["attempt_id"])) or True,
        )

    monkeypatch.setattr(due.guards, "probe_guard", probe)
    monkeypatch.setattr(
        due.held.files, "read_bounded", lambda *args: pytest.fail("exclusive file reopened by path")
    )
    proof = due._guard_proofs(due.held.ROOT, rows)
    assert len(proof) == 2 and all(item["exclusive_reopen_confirmed"] for item in proof)
    assert calls == [(action, f"{index:032x}") for index in (1, 2) for action in ("read", "close")]


@pytest.mark.parametrize("row_id,anchor_id", [("a" * 32, "b" * 32), ("a" * 32, "a" * 32)])
def test_guard_anchor_mismatch_or_duplicate_cannot_count_as_two_proofs(
    monkeypatch, row_id, anchor_id
):
    anchor = {"attempt_id": anchor_id, "content_sha256": due.held.files.digest_bytes(b"guard")}
    rows = [{"kind": "started", "attempt_id": row_id, "payload": {"guard": anchor}}] * 2
    calls = []
    monkeypatch.setattr(
        due.guards,
        "probe_guard",
        lambda *args: (
            calls.append(args)
            or SimpleNamespace(
                anchor=lambda: anchor,
                _handle=123,
                _backend=SimpleNamespace(read=lambda handle: b"guard"),
                close=lambda: True,
            )
        ),
    )
    with pytest.raises(AssertionError):
        due._guard_proofs(due.held.ROOT, rows)
    assert len(calls) == (0 if row_id != anchor_id else 1)


def _failed_source_case(monkeypatch):
    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execution_options(self, **kwargs):
            assert kwargs == {"isolation_level": "REPEATABLE READ"}
            return self

        def begin(self):
            return nullcontext()

        def execute(self, *args):
            return None

    record = RefreshRecord(
        TARGET,
        TARGET + timedelta(seconds=1),
        None,
        TARGET + timedelta(minutes=15, seconds=1),
        1,
        "failed",
        "FUND_CASH_REFRESH_SOURCE_REJECTED",
        None,
        None,
    )
    worker = {
        "started_at": (TARGET - timedelta(seconds=1)).isoformat(),
        "finished_at": (TARGET + timedelta(seconds=2)).isoformat(),
    }
    monkeypatch.setattr(
        due, "Session", lambda *a, **kw: nullcontext(SimpleNamespace(scalar=lambda query: 0))
    )
    monkeypatch.setattr(due.storage, "load_source", lambda *a, **kw: None)
    return SimpleNamespace(connect=Connection), encode_record(record), worker


def test_failed_source_proof_retains_exact_reason_and_completion_clocks(monkeypatch):
    engine, metadata, worker = _failed_source_case(monkeypatch)
    proof = due._source_proof(engine, metadata, worker)
    assert proof == {
        "outcome": "failed",
        "source_rows": [0, 0],
        "source_success": False,
        "network_request_proven": False,
        "reason_code": "FUND_CASH_REFRESH_SOURCE_REJECTED",
        "failures": 1,
        "attempt_at": TARGET.isoformat(),
        "finished_at": (TARGET + timedelta(seconds=1)).isoformat(),
        "next_attempt_at": (TARGET + timedelta(minutes=15, seconds=1)).isoformat(),
    }


@pytest.mark.parametrize(
    "field,value",
    [
        ("started_at", TARGET + timedelta(microseconds=1)),
        ("finished_at", TARGET + timedelta(microseconds=1)),
    ],
)
def test_old_or_outside_window_failure_is_not_current_source_evidence(monkeypatch, field, value):
    engine, metadata, worker = _failed_source_case(monkeypatch)
    worker[field] = value.isoformat()
    engine.connect = lambda: pytest.fail("invalid source window reached database")
    with pytest.raises(AssertionError):
        due._source_proof(engine, metadata, worker)


def test_evidence_bound_accounts_for_ascii_escaping_without_changing_source_limit():
    assert due.MAX_PAYLOAD_BYTES == 8 * 1024 * 1024 + 4096
    assert due.SOURCE_PROOF_CAP == 3 * due.MAX_PAYLOAD_BYTES + 16384
