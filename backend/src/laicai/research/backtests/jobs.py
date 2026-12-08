"""Fenced historical calculations; commit report and success in one transaction."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import or_, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from laicai.research.backtests.models import (
    BacktestAttempt,
    BacktestDataset,
    BacktestReportRecord,
    BacktestRun,
)

LEASE = timedelta(minutes=5)
MAX_ATTEMPTS = 3
ACTIVE = ("queued", "running", "retry_wait")


def utc_now() -> datetime:
    return datetime.now(UTC)


def enqueue(session: Session, run: BacktestRun, task, now: datetime) -> None:
    run.attempt += 1
    run.token = str(uuid4())
    run.status = "queued"
    run.reason_code = None
    run.updated_at = now
    run.lease_until = now + LEASE
    run.next_attempt_at = None
    session.flush()
    task.configure(connection=session.connection().connection.driver_connection).defer(
        run_id=run.id, attempt=run.attempt, token=run.token
    )
    session.add(
        BacktestAttempt(
            run_id=run.id, number=run.attempt, token=run.token, status="queued", queued_at=now
        )
    )
    session.flush()


def matches(run, attempt: int, token: str, now: datetime) -> bool:
    return bool(
        run
        and run.status in ("queued", "running")
        and run.attempt == attempt
        and run.token == token
        and run.lease_until
        and now < run.lease_until
    )


def claim(engine: Engine, run_id: str, attempt: int, token: str, *, now=None) -> dict | None:
    from laicai.research.backtests.service import BacktestConflict, check_dataset, check_research

    now = now or utc_now()
    with Session(engine) as session, session.begin():
        run = session.get(BacktestRun, run_id, with_for_update=True)
        if not matches(run, attempt, token, now) or run.status != "queued":
            return None
        try:
            check_research(session, run.request["input"]["instrument_id"], lock=True)
            check_dataset(session, session.get(BacktestDataset, run.dataset_id))
        except BacktestConflict as error:
            run.status, run.reason_code, run.updated_at = "failed", error.code, now
            run.lease_until = None
            record = session.get(BacktestAttempt, (run_id, attempt))
            record.status, record.reason_code, record.finished_at = "failed", error.code, now
            return None
        run.status, run.updated_at = "running", now
        run.lease_until = now + LEASE
        record = session.get(BacktestAttempt, (run_id, attempt))
        record.status, record.started_at = "running", now
        return {
            "request": run.request,
            "environment": run.environment,
            "dataset_id": run.dataset_id,
            "release_id": run.release_id,
        }


def cancel(session: Session, run_id: str, *, now=None) -> BacktestRun | None:
    now = now or utc_now()
    run = session.get(BacktestRun, run_id, with_for_update=True)
    if run is None or run.status not in ACTIVE:
        return run
    run.status, run.reason_code, run.updated_at = "cancelled", "USER_CANCELLED", now
    run.lease_until = run.next_attempt_at = None
    record = session.get(BacktestAttempt, (run_id, run.attempt))
    if record is not None:
        record.status, record.reason_code, record.finished_at = "cancelled", "USER_CANCELLED", now
    return run


def fail_attempt(engine, run_id, attempt, token, code, *, retryable=False, now=None) -> None:
    now = now or utc_now()
    with Session(engine) as session, session.begin():
        run = session.get(BacktestRun, run_id, with_for_update=True)
        if not matches(run, attempt, token, now):
            return
        run.status = "retry_wait" if retryable and attempt < MAX_ATTEMPTS else "failed"
        run.reason_code, run.updated_at = code, now
        run.lease_until = None
        run.next_attempt_at = now + timedelta(minutes=1) if run.status == "retry_wait" else None
        record = session.get(BacktestAttempt, (run_id, attempt))
        record.status, record.reason_code, record.finished_at = "failed", code, now


def publish(engine, run_id, attempt, token, payload: dict, *, now=None) -> bool:
    from laicai.research.backtests.service import (
        BacktestConflict,
        check_dataset,
        check_research,
        digest,
    )

    now = now or utc_now()
    with Session(engine) as session, session.begin():
        run = session.get(BacktestRun, run_id, with_for_update=True)
        if not matches(run, attempt, token, now) or run.status != "running":
            return False
        check_research(session, run.request["input"]["instrument_id"], lock=True)
        check_dataset(session, session.get(BacktestDataset, run.dataset_id))
        if (
            payload.get("kind") != "historical_backtest"
            or payload.get("release_id") != run.release_id
            or payload.get("dataset_id") != run.dataset_id
            or payload.get("data_mode") != run.request["data_mode"]
            or payload.get("strategy_config") != run.request["strategy_config"]
            or payload.get("environment") != run.environment
            or payload.get("dataset_basis") != run.request.get("dataset_basis")
            or payload.get("result", {}).get("manifest", {}).get("input") != run.request["input"]
            or payload.get("result", {}).get("status") == "cancelled"
        ):
            raise BacktestConflict("REPORT_CONTEXT_MISMATCH")
        report_id = digest({"run_id": run_id, "payload": payload})
        session.add(
            BacktestReportRecord(id=report_id, run_id=run_id, payload=payload, created_at=now)
        )
        session.flush()
        run.report_id, run.status, run.updated_at = report_id, "succeeded", now
        run.lease_until = run.next_attempt_at = None
        record = session.get(BacktestAttempt, (run_id, attempt))
        record.status, record.finished_at = "succeeded", now
    return True


def recover(engine: Engine, task, *, now=None) -> int:
    """Recover expired delivery/compute leases without accepting the old worker's result."""
    now = now or utc_now()
    count = 0
    with Session(engine) as session, session.begin():
        runs = session.scalars(
            select(BacktestRun)
            .where(
                BacktestRun.status.in_(ACTIVE),
                or_(BacktestRun.lease_until <= now, BacktestRun.next_attempt_at <= now),
            )
            .order_by(BacktestRun.created_at)
            .limit(50)
            .with_for_update(skip_locked=True)
        ).all()
        for run in runs:
            record = session.get(BacktestAttempt, (run.id, run.attempt))
            if record is not None and record.finished_at is None:
                record.status, record.reason_code = "expired", "LEASE_EXPIRED"
                record.finished_at = now
            if run.attempt >= MAX_ATTEMPTS:
                run.status, run.reason_code, run.updated_at = "failed", "ATTEMPTS_EXHAUSTED", now
                run.lease_until = run.next_attempt_at = None
            else:
                enqueue(session, run, task, now)
                count += 1
    return count


def execute(engine: Engine, run_id: str, attempt: int, token: str) -> None:
    from laicai.research.backtest.engine import report_to_dict, run_backtest
    from laicai.research.backtest.types import input_from_dict
    from laicai.research.backtests.service import BacktestConflict, environment_manifest

    ticket = claim(engine, run_id, attempt, token)
    if ticket is None:
        return
    try:
        environment_matches = ticket["environment"] == environment_manifest()
    except (OSError, ValueError):
        environment_matches = False
    if not environment_matches:
        fail_attempt(engine, run_id, attempt, token, "FROZEN_ENVIRONMENT_UNAVAILABLE")
        return
    # Poll cancellation at most every 250ms; computation has a hard wall-clock bound.
    import time

    next_poll, started, stopped = 0.0, time.monotonic(), False

    def cancelled():
        nonlocal next_poll, stopped
        tick = time.monotonic()
        if tick - started > 240:
            stopped = True
        if tick >= next_poll and not stopped:
            with Session(engine) as session:
                current = session.get(BacktestRun, run_id)
                stopped = not matches(current, attempt, token, utc_now())
            next_poll = tick + 0.25
        return stopped

    try:
        spec = input_from_dict(ticket["request"]["input"])
        result = report_to_dict(run_backtest(spec, cancelled=cancelled))
        if stopped:
            fail_attempt(engine, run_id, attempt, token, "COMPUTE_TIME_LIMIT")
            return
        payload = {
            "kind": "historical_backtest",
            "data_mode": ticket["request"]["data_mode"],
            "release_id": ticket["release_id"],
            "dataset_id": ticket["dataset_id"],
            "environment": ticket["environment"],
            "strategy_config": ticket["request"]["strategy_config"],
            "result": result,
            "replaces_report_id": ticket["request"].get("replaces_report_id"),
            "revision_reason": ticket["request"].get("revision_reason"),
            "dataset_basis": ticket["request"].get("dataset_basis"),
        }
        publish(engine, run_id, attempt, token, payload)
    except BacktestConflict as error:
        fail_attempt(engine, run_id, attempt, token, error.code)
    except ValueError:
        fail_attempt(engine, run_id, attempt, token, "INVALID_FROZEN_INPUT")
    except Exception:
        # No arbitrary exception text or source payloads leak into persistent diagnostics.
        fail_attempt(engine, run_id, attempt, token, "CALCULATION_FAILED", retryable=True)
