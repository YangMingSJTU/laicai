"""Closed retry/prefix oracle controls, no running database or Worker."""

from copy import deepcopy
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import current_worker_alert_checks as checks
import pytest

from laicai.execution.models import SimulationConfirmationAttempt, SimulationConfirmationRun

NOW = datetime(2026, 10, 24, 0, tzinfo=UTC)


def test_pure_rows_use_actual_current_model_columns():
    run, attempts, _ = rows()
    assert set(run) <= set(SimulationConfirmationRun.__table__.columns.keys())
    assert all(
        set(attempt) <= set(SimulationConfirmationAttempt.__table__.columns.keys())
        for attempt in attempts
    )


def stamp(seconds):
    return (NOW + timedelta(seconds=seconds)).isoformat()


def rows(role="strategy"):
    chain = {
        "strategy_account_id": str(uuid4()),
        "benchmark_account_id": str(uuid4()),
        "strategy_order_id": "a" * 64,
        "benchmark_order_id": "b" * 64,
        "evidence_id": "c" * 64,
        "synthetic_times": {"opens_at": stamp(-7200), "execution_close": stamp(-3600)},
    }
    run = {
        "id": str(uuid4()),
        "account_id": chain[f"{role}_account_id"],
        "order_id": chain[f"{role}_order_id"],
        "status": "succeeded",
        "attempt": 2 if role == "strategy" else 1,
        "last_evidence_id": chain["evidence_id"],
        "lease_until": None,
        "next_attempt_at": None,
        "reason_code": None,
        "due_at": stamp(-3600),
    }
    attempts = []
    for number in range(1, run["attempt"] + 1):
        failed = role == "strategy" and number == 1
        offset = 0 if number == 1 else 64
        attempts.append(
            {
                "run_id": run["id"],
                "number": number,
                "token": str(uuid4()),
                "status": "failed" if failed else "succeeded",
                "reason_code": "CONFIRMATION_TRANSIENT_FAILURE" if failed else None,
                "evidence_id": None if failed else chain["evidence_id"],
                "queued_at": stamp(offset),
                "started_at": stamp(offset + 1),
                "finished_at": stamp(offset + 3),
            }
        )
    run.update(token=attempts[-1]["token"], updated_at=attempts[-1]["finished_at"])
    return run, attempts, chain


def validate(run, attempts, chain, role="strategy"):
    return checks.confirmation(
        run, attempts, chain, role, started_at=NOW, observed_at=NOW + timedelta(minutes=3)
    )


@pytest.mark.parametrize("role", ["strategy", "benchmark"])
def test_original_attempts_and_exact_command(role):
    run, attempts, chain = rows(role)
    original = deepcopy((run, attempts, chain))
    assert validate(run, attempts, chain, role) == f"confirm:{run['id']}:{run['attempt']}"
    assert (run, attempts, chain) == original


def test_opening_time_cannot_replace_execution_close():
    run, attempts, chain = rows()
    run["due_at"] = chain["synthetic_times"]["opens_at"]
    with pytest.raises(checks.CheckRejected):
        validate(run, attempts, chain)


@pytest.mark.parametrize(
    "kind",
    [
        "wrong-account",
        "wrong-order",
        "wrong-receipt",
        "wrong-due",
        "lease",
        "next-attempt",
        "wrong-run-status",
        "wrong-run-count",
        "bool-count",
        "missing-failure",
        "duplicate-token",
        "empty-token",
        "wrong-run-id",
        "wrong-number",
        "bool-number",
        "bool-token",
        "wrong-failure",
        "unknown-reason",
        "fake-failed-evidence",
        "bad-time",
        "future-time",
        "backward-time",
        "early-retry",
        "wrong-last-token",
        "wrong-finished",
        "extra-attempt",
        "missing-key",
        "bad-shape",
    ],
)
def test_no_shortened_retry_or_relabelled_failure(kind):
    run, attempts, chain = rows()
    if kind.startswith("wrong-") and kind in {
        "wrong-account",
        "wrong-order",
        "wrong-receipt",
        "wrong-due",
        "wrong-run-status",
        "wrong-run-count",
        "wrong-last-token",
        "wrong-finished",
    }:
        key, value = {
            "wrong-account": ("account_id", str(uuid4())),
            "wrong-order": ("order_id", "d" * 64),
            "wrong-receipt": ("last_evidence_id", "d" * 64),
            "wrong-due": ("due_at", stamp(-3599)),
            "wrong-run-status": ("status", "retry_wait"),
            "wrong-run-count": ("attempt", 1),
            "wrong-last-token": ("token", str(uuid4())),
            "wrong-finished": ("updated_at", stamp(68)),
        }[kind]
        run[key] = value
    elif kind == "lease":
        run["lease_until"] = stamp(80)
    elif kind == "next-attempt":
        run["next_attempt_at"] = stamp(80)
    elif kind == "bool-count":
        run["attempt"] = True
    elif kind == "missing-failure":
        attempts = attempts[1:]
    elif kind == "duplicate-token":
        attempts[1]["token"] = attempts[0]["token"]
    elif kind == "empty-token":
        attempts[1]["token"] = ""
    elif kind == "wrong-run-id":
        attempts[0]["run_id"] = str(uuid4())
    elif kind in {"wrong-number", "bool-number", "bool-token"}:
        key = "token" if kind == "bool-token" else "number"
        attempts[0][key] = 2 if kind == "wrong-number" else True
    elif kind == "wrong-failure":
        attempts[0]["status"] = "succeeded"
    elif kind == "unknown-reason":
        attempts[0]["reason_code"] = "PRIVATE_UNKNOWN"
    elif kind == "fake-failed-evidence":
        attempts[0]["evidence_id"] = chain["evidence_id"]
    elif kind == "bad-time":
        attempts[0]["started_at"] = "2026-10-24T00:00:01"
    elif kind == "future-time":
        attempts[1]["finished_at"] = stamp(181)
        run["updated_at"] = stamp(181)
    elif kind == "backward-time":
        attempts[0]["finished_at"] = stamp(0)
    elif kind == "early-retry":
        attempts[1]["queued_at"] = stamp(62)
    elif kind == "extra-attempt":
        attempts.append(deepcopy(attempts[-1]))
    elif kind == "missing-key":
        del attempts[0]["queued_at"]
    elif kind == "bad-shape":
        attempts[0] = []
    else:
        raise AssertionError("negative control was not changed")
    with pytest.raises(checks.CheckRejected):
        validate(run, attempts, chain)


def test_missing_evidence_is_not_the_transient_fault_profile():
    run, attempts, chain = rows()
    attempts[0].update(status="waiting_evidence", reason_code="OPEN_EVIDENCE_MISSING")
    with pytest.raises(checks.CheckRejected):
        validate(run, attempts, chain)
