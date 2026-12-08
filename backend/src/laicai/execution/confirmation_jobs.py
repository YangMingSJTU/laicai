"""Durable same-mode next-open confirmation with atomic publication and fencing.

The queue delivers attempts; persisted runs own scheduling. Missing evidence keeps
funds reserved and retries at a bounded cadence, independently of transport failure
budgets. The account guard may read approved company-action sources; opening prices
still come only from admitted immutable local receipts.
"""

import re
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import and_, func, or_, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from laicai.execution import kernel, replay
from laicai.execution.models import (
    SimulationAccount,
    SimulationConfirmationAttempt,
    SimulationConfirmationRun,
    SimulationFact,
)

LEASE = timedelta(minutes=5)
EVIDENCE_RETRY = timedelta(minutes=15)
TRANSPORT_RETRY = timedelta(minutes=1)
MAX_FAILURES = 3
SCAN_LIMIT = 50
TERMINAL_ORDERS = ("filled", "partial_cancelled", "cancelled")
# These failures can be resolved by new approved evidence or account action
# settlement. They never authorize a fill, rewrite the original opening, or spend
# the transport retry budget. Conflicting terms, identity/hash/shape errors and
# frozen-runtime failures deliberately remain terminal.
CORPORATE_EVIDENCE_WAIT_CODES = frozenset(
    {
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
    }
)


class ConfirmationRejected(ValueError):
    pass


class StaleAttempt(ConfirmationRejected):
    pass


def utc_now() -> datetime:
    return datetime.now(UTC)


def _time(value=None, *, after=None):
    value = utc_now() if value is None else value
    if (
        not isinstance(value, datetime)
        or value.utcoffset() is None
        or (after is not None and value < after)
    ):
        raise ConfirmationRejected("CONFIRMATION_CLOCK_INVALID")
    return value


def _gate(session, account):
    from laicai.execution import job_subjects

    job_subjects.require_account(session, account)


def _intent(session, account_id, order_id, submit_fact_id, due_at):
    account = session.get(SimulationAccount, account_id)
    if account is None:
        raise ConfirmationRejected("CONFIRMATION_ACCOUNT_INVALID")
    _gate(session, account)
    fact = session.get(SimulationFact, submit_fact_id)
    if fact is None or fact.account_id != account_id or fact.operation != "submit":
        raise ConfirmationRejected("CONFIRMATION_SUBMIT_FACT_INVALID")
    try:
        request = replay.decode_request(fact.payload["request"])
        calendar = replay.decode_calendar(fact.payload["calendar"])
        opening = kernel.next_legal_session(request.decision_at, calendar)
    except (ValueError, KeyError, TypeError):
        raise ConfirmationRejected("CONFIRMATION_SUBMIT_FACT_INVALID") from None
    if (
        request.order_id != order_id
        or request.instrument_id != account.instrument_id
        or opening.closes_at != due_at
    ):
        raise ConfirmationRejected("CONFIRMATION_INTENT_MISMATCH")
    return account, fact, opening


def register_intent(
    session: Session, *, account_id, order_id, submit_fact_id, due_at, now
) -> SimulationConfirmationRun:
    """Called in the original submit transaction, after its immutable fact is flushed."""
    account, fact, _ = _intent(session, account_id, order_id, submit_fact_id, due_at)
    now = _time(now, after=max(account.created_at, fact.processed_at))
    if now > due_at:
        raise ConfirmationRejected("CONFIRMATION_INTENT_ALREADY_DUE")
    session.execute(
        insert(SimulationConfirmationRun)
        .values(
            id=str(uuid4()),
            account_id=account_id,
            order_id=order_id,
            submit_fact_id=submit_fact_id,
            due_at=due_at,
            status="waiting",
            attempt=0,
            next_attempt_at=due_at,
            created_at=now,
            updated_at=now,
        )
        .on_conflict_do_nothing(index_elements=[SimulationConfirmationRun.order_id])
    )
    run = session.scalar(
        select(SimulationConfirmationRun).where(SimulationConfirmationRun.order_id == order_id)
    )
    if (run.account_id, run.submit_fact_id, run.due_at) != (account_id, submit_fact_id, due_at):
        raise ConfirmationRejected("CONFIRMATION_INTENT_CONFLICT")
    return run


def matches(run, attempt: int, token: str, now: datetime) -> bool:
    return bool(
        run
        and run.status in ("queued", "running")
        and run.attempt == attempt
        and run.token == token
        and run.lease_until is not None
        and run.updated_at <= now < run.lease_until
        and run.due_at <= now
    )


def _failures(session, run_id):
    latest = session.scalars(
        select(SimulationConfirmationAttempt.status)
        .where(SimulationConfirmationAttempt.run_id == run_id)
        .order_by(SimulationConfirmationAttempt.number.desc())
        .limit(MAX_FAILURES)
    )
    count = 0
    for status in latest:
        if status not in ("failed", "expired"):
            break
        count += 1
    return count


def _enqueue(session, run, task, now):
    run.attempt += 1
    run.token = str(uuid4())
    run.status, run.updated_at, run.reason_code = "queued", now, None
    run.lease_until, run.next_attempt_at = now + LEASE, None
    session.flush()
    task.configure(connection=session.connection().connection.driver_connection).defer(
        run_id=run.id, attempt=run.attempt, token=run.token
    )
    session.add(
        SimulationConfirmationAttempt(
            run_id=run.id, number=run.attempt, token=run.token, status="queued", queued_at=now
        )
    )
    session.flush()


def scan(engine, task, *, now=None) -> int:
    """At most 50 fair, row-locked deliveries; enqueue and business state commit together."""
    count = 0
    from laicai.execution import job_subjects

    with Session(engine) as session, session.begin():
        configured = session.get_bind().engine.url.database
        connected = session.scalar(text("SELECT current_database()"))
        if not isinstance(configured, str) or configured != connected:
            raise ConfirmationRejected("CONFIRMATION_DATABASE_MISMATCH")
        at = _time(now)
        runs = session.scalars(
            select(SimulationConfirmationRun)
            .join(SimulationAccount, SimulationAccount.id == SimulationConfirmationRun.account_id)
            .where(
                job_subjects.account_clause(session, activated=False),
                SimulationConfirmationRun.due_at <= at,
                or_(
                    and_(
                        SimulationConfirmationRun.status.in_(
                            ("waiting", "waiting_evidence", "retry_wait")
                        ),
                        SimulationConfirmationRun.next_attempt_at <= at,
                    ),
                    and_(
                        SimulationConfirmationRun.status.in_(("queued", "running")),
                        SimulationConfirmationRun.lease_until <= at,
                    ),
                ),
            )
            .order_by(
                func.coalesce(
                    SimulationConfirmationRun.next_attempt_at,
                    SimulationConfirmationRun.lease_until,
                    SimulationConfirmationRun.due_at,
                ),
                SimulationConfirmationRun.id,
            )
            .limit(SCAN_LIMIT)
            .with_for_update(of=SimulationConfirmationRun, skip_locked=True)
        ).all()
        for run in runs:
            if run.updated_at > at:
                continue
            if run.status in ("queued", "running"):
                record = session.get(SimulationConfirmationAttempt, (run.id, run.attempt))
                if record is not None and record.finished_at is None:
                    record.status, record.reason_code, record.finished_at = (
                        "expired",
                        "LEASE_EXPIRED",
                        at,
                    )
                session.flush()
                if _failures(session, run.id) >= MAX_FAILURES:
                    run.status, run.reason_code, run.updated_at = "failed", "ATTEMPTS_EXHAUSTED", at
                    run.lease_until = run.next_attempt_at = None
                    continue
            _enqueue(session, run, task, at)
            count += 1
    return count


def claim(engine, run_id: str, attempt: int, token: str, *, now=None) -> dict | None:
    with Session(engine) as session, session.begin():
        run = session.get(SimulationConfirmationRun, run_id, with_for_update=True)
        at = _time(now)
        if not matches(run, attempt, token, at) or run.status != "queued":
            return None
        account, _, opening = _intent(
            session, run.account_id, run.order_id, run.submit_fact_id, run.due_at
        )
        run.status, run.updated_at, run.lease_until = "running", at, at + LEASE
        record = session.get(SimulationConfirmationAttempt, (run_id, attempt))
        if record is None or record.token != token or record.status != "queued":
            raise ConfirmationRejected("CONFIRMATION_ATTEMPT_INVALID")
        record.status, record.started_at = "running", at
        return {
            "account_id": account.id,
            "order_id": run.order_id,
            "instrument_id": account.instrument_id,
            "data_mode": account.data_mode,
            "opens_at": opening.opens_at,
        }


def fail_attempt(engine, run_id, attempt, token, code, *, retryable=False, now=None):
    code = (
        code
        if isinstance(code, str) and re.fullmatch(r"[A-Z0-9_]{1,64}", code)
        else "CONFIRMATION_FAILED"
    )
    with Session(engine) as session, session.begin():
        run = session.get(SimulationConfirmationRun, run_id, with_for_update=True)
        at = _time(now)
        if not matches(run, attempt, token, at):
            return
        record = session.get(SimulationConfirmationAttempt, (run_id, attempt))
        if record is None or record.token != token:
            return
        record.status, record.reason_code, record.finished_at = "failed", code, at
        session.flush()
        retry = retryable and _failures(session, run_id) < MAX_FAILURES
        run.status, run.reason_code, run.updated_at = "retry_wait" if retry else "failed", code, at
        run.lease_until = None
        run.next_attempt_at = at + TRANSPORT_RETRY if retry else None


def _waiting_evidence(run, record, at, code):
    run.status, run.reason_code, run.updated_at = "waiting_evidence", code, at
    run.lease_until = None
    run.next_attempt_at = at + EVIDENCE_RETRY
    record.status, record.reason_code, record.finished_at = "waiting_evidence", code, at


def wait_for_evidence(engine, run_id, attempt, token, code, *, now=None):
    """Fence a recoverable guard failure without creating any financial fact.

    A failed or superseded run is never revived. In particular an unresolved late
    split may keep waiting indefinitely; this is not permission to fill old units.
    """
    if code not in CORPORATE_EVIDENCE_WAIT_CODES:
        raise ConfirmationRejected("CONFIRMATION_WAIT_REASON_INVALID")
    with Session(engine) as session, session.begin():
        run = session.get(SimulationConfirmationRun, run_id, with_for_update=True)
        at = _time(now)
        if not matches(run, attempt, token, at) or run.status != "running":
            return
        record = session.get(SimulationConfirmationAttempt, (run_id, attempt))
        if record is None or record.token != token or record.status != "running":
            return
        _waiting_evidence(run, record, at, code)


def publish(engine, run_id, attempt, token, evidence_id, *, now=None) -> bool:
    from laicai.execution.accounts import confirm_order

    with Session(engine) as session, session.begin():
        run = session.get(SimulationConfirmationRun, run_id, with_for_update=True)
        at = _time(now)
        if not matches(run, attempt, token, at) or run.status != "running":
            return False
        account = session.get(SimulationAccount, run.account_id)
        _gate(session, account)

        def guard(processed_at):
            if not matches(run, attempt, token, processed_at) or run.status != "running":
                raise StaleAttempt("CONFIRMATION_LEASE_EXPIRED")

        # Account lock is acquired inside confirm_order. Its final server timestamp
        # invokes guard after lock waiting, so an old worker cannot book late money.
        result = confirm_order(
            session,
            run.account_id,
            order_id=run.order_id,
            evidence_id=evidence_id,
            key=f"confirm:{run.id}:{attempt}",
            test_scope=account.data_mode == "fixture",
            guard=guard,
        )
        finished_at = _time(after=at)
        guard(finished_at)
        order = next((item for item in result["orders"] if item["id"] == run.order_id), None)
        if order is None or order["status"] not in (*TERMINAL_ORDERS, "pending"):
            raise ConfirmationRejected("CONFIRMATION_RESULT_INVALID")
        pending = order["status"] == "pending"
        record = session.get(SimulationConfirmationAttempt, (run_id, attempt))
        if record is None or record.token != token:
            raise ConfirmationRejected("CONFIRMATION_ATTEMPT_INVALID")
        if pending:
            _waiting_evidence(run, record, finished_at, "OPEN_EVIDENCE_MISSING")
        else:
            run.status, run.reason_code, run.updated_at = "succeeded", None, finished_at
            run.lease_until = run.next_attempt_at = None
            record.status, record.reason_code, record.finished_at = "succeeded", None, finished_at
        run.last_evidence_id = record.evidence_id = evidence_id
    return True


def execute(engine, run_id: str, attempt: int, token: str) -> None:
    from laicai.execution import evidence
    from laicai.execution.accounts import AccountConflict

    try:
        ticket = claim(engine, run_id, attempt, token)
        if ticket is None:
            return
        with Session(engine) as session:
            receipt = evidence.latest_evidence(
                session,
                instrument_id=ticket["instrument_id"],
                opens_at=ticket["opens_at"],
                now=utc_now(),
                expected_mode=ticket["data_mode"],
            )
            evidence_id = receipt.id if receipt is not None else None
        publish(engine, run_id, attempt, token, evidence_id)
    except StaleAttempt:
        # Recovery owns an expired lease; never overwrite a replacement attempt.
        return
    except AccountConflict as error:
        if error.code in CORPORATE_EVIDENCE_WAIT_CODES:
            wait_for_evidence(engine, run_id, attempt, token, error.code)
        else:
            fail_attempt(engine, run_id, attempt, token, error.code)
    except (ConfirmationRejected, ValueError):
        fail_attempt(engine, run_id, attempt, token, "INVALID_CONFIRMATION_INPUT")
    except Exception:
        # No raw provider payload, credential, exception text or synthetic price is logged.
        fail_attempt(
            engine, run_id, attempt, token, "CONFIRMATION_TRANSIENT_FAILURE", retryable=True
        )
