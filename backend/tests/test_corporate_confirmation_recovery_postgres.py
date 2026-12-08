"""Worker evidence recovery preserves the original order, opening and frozen cash."""

from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from corporate_fixtures import install
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_confirmation_jobs_postgres import job_env, read, receipt
from test_execution_accounts_postgres import counts, database

from laicai.execution import accounts, corporate_jobs, corporate_service, corporate_sources, kernel
from laicai.execution import confirmation_jobs as jobs
from laicai.execution.models import SimulationConfirmationAttempt, SimulationConfirmationRun

pytestmark = pytest.mark.integration
__all__ = ["database", "job_env"]

WAIT_CODES = (
    "CORPORATE_EVIDENCE_MISSING",
    "CORPORATE_PROVIDER_UNAVAILABLE",
    "RESUME_PROVIDER_UNAVAILABLE",
    "RESUME_PROVIDER_STORAGE_UNAVAILABLE",
    "CORPORATE_APPROVAL_EXPIRED",
    "ACTION_FINALIZATION_APPROVAL_EXPIRED",
    "ACTION_FINALIZATION_NOT_APPROVED",
    "SOURCE_NOT_APPROVED",
    "APPROVAL_NOT_YET_AVAILABLE",
    "APPROVAL_WINDOW_INCOMPLETE",
    "EVIDENCE_STALE",
    "COVERAGE_UNPROVEN",
    "COVERAGE_INCOMPLETE",
    "ACTION_ORDER_UNSETTLED",
)


def enqueue_owned(job_env):
    """Use real enqueue/attempt transactions without scanning unrelated old fixtures."""
    engine, task, item = job_env
    with Session(engine) as session, session.begin():
        run = session.get(SimulationConfirmationRun, item.run_id, with_for_update=True)
        assert run.status in ("waiting", "waiting_evidence", "retry_wait")
        assert run.due_at <= item.clock.now and run.next_attempt_at <= item.clock.now
        jobs._enqueue(session, run, task, item.clock.now)
        return run.id, run.attempt, run.token


@pytest.mark.parametrize("code", WAIT_CODES)
def test_execute_routes_only_explicit_recoverable_corporate_codes_to_evidence_wait(
    monkeypatch, code
):
    calls = []

    def rejected(*_):
        raise accounts.AccountConflict(code)

    monkeypatch.setattr(jobs, "claim", rejected)
    monkeypatch.setattr(jobs, "wait_for_evidence", lambda *args: calls.append(("wait", args)))
    monkeypatch.setattr(jobs, "fail_attempt", lambda *args: calls.append(("fail", args)))
    jobs.execute(None, "run", 1, "token")
    assert calls == [("wait", (None, "run", 1, "token", code))]
    assert jobs.CORPORATE_EVIDENCE_WAIT_CODES == frozenset(WAIT_CODES)


@pytest.mark.parametrize(
    "code",
    [
        "ACTION_TERMS_CONFLICT",
        "ACTION_HISTORY_OMITTED",
        "ACTION_SPLIT_ORDERING_CONFLICT",
        "ACTION_PRICE_UNIT_MISMATCH",
        "ACTION_INPUT_INVALID",
        "APPROVED_PAYLOAD_MISMATCH",
        "IDENTITY_CURRENCY_OR_MODE_MISMATCH",
        "AMBIGUOUS_APPROVAL",
        "LOADED_ARTIFACT_MISMATCH",
        "FROZEN_BINDING_MISMATCH",
        "UNKNOWN_FAILURE",
    ],
)
def test_execute_keeps_conflicts_invalid_inputs_and_frozen_versions_terminal(monkeypatch, code):
    calls = []

    def rejected(*_):
        raise accounts.AccountConflict(code)

    monkeypatch.setattr(jobs, "claim", rejected)
    monkeypatch.setattr(jobs, "wait_for_evidence", lambda *args: calls.append(("wait", args)))
    monkeypatch.setattr(jobs, "fail_attempt", lambda *args: calls.append(("fail", args)))
    jobs.execute(None, "run", 1, "token")
    assert calls == [("fail", (None, "run", 1, "token", code))]


def test_wait_rejects_unknown_code_before_accessing_storage():
    with pytest.raises(jobs.ConfirmationRejected, match="CONFIRMATION_WAIT_REASON_INVALID"):
        jobs.wait_for_evidence(None, "run", 1, "token", "UNKNOWN_FAILURE")


def install_dividend(item, monkeypatch):
    now = item.clock.now
    item.actions = (
        kernel.Dividend(
            "worker-dividend",
            item.instrument_id,
            "CNY",
            now - timedelta(minutes=40),
            now - timedelta(minutes=30),
            now - timedelta(minutes=20),
            now - timedelta(days=1),
            Decimal("1"),
            Decimal("0.1"),
            Decimal("0.01"),
        ),
    )
    monkeypatch.setattr(corporate_service, "utc_now", lambda: item.clock.now)
    monkeypatch.setattr(corporate_jobs, "utc_now", lambda: item.clock.now)
    install(item, monkeypatch)


def test_worker_pending_then_expired_action_proof_recovers_same_original_open(job_env, monkeypatch):
    engine, _, item = job_env
    # The production worker first records missing original-open evidence.
    jobs.execute(engine, *enqueue_owned(job_env))
    initial_run, initial = read(job_env)
    assert initial_run.status == "waiting_evidence"
    assert initial["orders"][0]["status"] == "pending"
    assert initial["frozen_cash"] == "90000"
    binding = (
        initial_run.account_id,
        initial_run.order_id,
        initial_run.submit_fact_id,
        initial_run.due_at,
    )
    install_dividend(item, monkeypatch)
    assert corporate_jobs.dispatch(engine, item.account_id)
    monkeypatch.setattr(
        corporate_sources,
        "FINALIZATION_APPROVALS",
        tuple(
            replace(value, valid_through=item.clock.now) for value in item.corporate_final_approvals
        ),
    )
    with Session(engine) as session:
        before = counts(session, item.account_id)
    for _ in range(4):
        item.clock.now = read(job_env)[0].next_attempt_at
        jobs.execute(engine, *enqueue_owned(job_env))
        run, result = read(job_env)
        assert run.status == "waiting_evidence"
        assert run.reason_code == "ACTION_FINALIZATION_APPROVAL_EXPIRED"
        assert run.next_attempt_at == item.clock.now + jobs.EVIDENCE_RETRY
        assert result == initial
        assert (run.account_id, run.order_id, run.submit_fact_id, run.due_at) == binding
        with Session(engine) as session:
            assert counts(session, item.account_id) == before
            assert jobs._failures(session, run.id) == 0
            assert (
                session.get(SimulationConfirmationAttempt, (run.id, run.attempt)).status
                == "waiting_evidence"
            )

    item.clock.now = read(job_env)[0].next_attempt_at
    install(item, monkeypatch)
    proof = receipt(job_env)
    final_ticket = enqueue_owned(job_env)
    jobs.execute(engine, *final_ticket)
    run, done = read(job_env)
    assert run.status == "succeeded" and run.last_evidence_id == proof
    assert done["orders"][0]["id"] == initial["orders"][0]["id"]
    assert done["orders"][0]["opens_at"] == initial["orders"][0]["opens_at"]
    assert done["orders"][0]["status"] == "partial_cancelled"
    assert done["orders"][0]["filled_quantity"] == "200"
    assert done["cash"] == "79980" and done["frozen_cash"] == "0"
    assert done["revision"] == initial["revision"] + 1
    jobs.execute(engine, *final_ticket)
    assert read(job_env)[1] == done
    # The original earlier fill now permits record-date entitlement accounting.
    assert corporate_jobs.dispatch(engine, item.account_id)
    assert read(job_env)[1]["cash"] == "80160"


@pytest.mark.parametrize("fence", ["token", "attempt", "expired", "failed"])
def test_corporate_wait_cannot_overwrite_stale_attempt_or_revive_failed_run(job_env, fence):
    engine, _, item = job_env
    ticket = enqueue_owned(job_env)
    assert jobs.claim(engine, *ticket)
    if fence == "token":
        ticket = (*ticket[:2], str(uuid4()))
    elif fence == "attempt":
        ticket = (ticket[0], ticket[1] + 1, ticket[2])
    elif fence == "expired":
        item.clock.now += jobs.LEASE
    else:
        jobs.fail_attempt(engine, *ticket, "ACTION_TERMS_CONFLICT")
    before, account = read(job_env)
    marker = (before.status, before.reason_code, before.next_attempt_at, before.lease_until)
    jobs.wait_for_evidence(engine, *ticket, "ACTION_ORDER_UNSETTLED")
    after, actual = read(job_env)
    assert (after.status, after.reason_code, after.next_attempt_at, after.lease_until) == marker
    assert actual == account


def test_unsettled_split_wait_keeps_original_units_and_never_spends_transport_budget(
    job_env, monkeypatch
):
    from datetime import datetime

    from laicai.execution.readiness import SplitEvent

    engine, _, item = job_env
    item.actions = (
        SplitEvent(
            "late-split",
            item.instrument_id,
            "CNY",
            datetime.fromisoformat(item.order["opens_at"]),
            item.clock.now - timedelta(days=1),
            Decimal("2"),
        ),
    )
    install(item, monkeypatch)
    receipt(job_env, price="50")
    with Session(engine) as session:
        before = counts(session, item.account_id)
    for _ in range(4):
        jobs.execute(engine, *enqueue_owned(job_env))
        run, account = read(job_env)
        assert run.status == "waiting_evidence" and run.reason_code == "ACTION_ORDER_UNSETTLED"
        assert account["cash"] == "100000" and account["frozen_cash"] == "90000"
        assert account["orders"][0]["opens_at"] == item.order["opens_at"]
        assert account["orders"][0]["quantity"] == item.order["quantity"]
        with Session(engine) as session:
            assert counts(session, item.account_id) == before
            assert jobs._failures(session, run.id) == 0
            assert (
                session.scalar(
                    select(SimulationConfirmationRun.order_id).where(
                        SimulationConfirmationRun.id == item.run_id
                    )
                )
                == item.order["id"]
            )
        item.clock.now = run.next_attempt_at
