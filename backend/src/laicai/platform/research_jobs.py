"""Persistent research windows; the queue is delivery, not the source of business truth.

Every enqueue shares the caller's psycopg transaction. A lease/token fences late
workers. Source I/O and MA preparation happen outside transactions; publication and
the successful run transition commit together. No provider is approved by default.
"""

import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Literal, Protocol
from uuid import uuid4

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from laicai.market import source_policy
from laicai.platform.models import ResearchAttempt, ResearchRun
from laicai.research.pipeline import (
    ObservationBatch,
    PipelineRejected,
    PreparedObservation,
    commit_observation,
    digest,
    prepare_batch,
)

RETRY_INTERVAL = timedelta(minutes=15)
LEASE = timedelta(minutes=10)
MAX_ATTEMPTS = 24
ACTIVE = ("queued", "running", "retry_wait")


def utc_now() -> datetime:
    return datetime.now(UTC)


class WindowSpec(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    instrument_id: str = Field(min_length=1, max_length=64)
    source_id: str = Field(min_length=1, max_length=128)
    source_evidence_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    calendar_id: str = Field(min_length=1, max_length=128)
    calendar_evidence_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    decision_date: date
    session_close: AwareDatetime
    window_start: AwareDatetime
    window_end: AwareDatetime
    data_mode: Literal["real", "fixture"] = "real"
    kind: Literal["formal", "initialization", "backfill", "revision"] = "formal"
    # Explicit research reruns have separate keys, never impersonate a formal daily run.
    request_key: str = Field(default="scheduled", min_length=1, max_length=128)

    @model_validator(mode="after")
    def validate_window(self):
        if self.window_start > self.window_end:
            raise ValueError("invalid task window")
        if self.kind == "formal" and (
            self.window_start != self.session_close + timedelta(minutes=30)
            or self.window_end != self.session_close + timedelta(hours=6)
            or self.request_key != "scheduled"
        ):
            raise ValueError("formal windows are fixed at close +30 minutes to +6 hours")
        if self.data_mode == "fixture" and not self.instrument_id.startswith("TEST:"):
            raise ValueError("fixture jobs require an isolated TEST identity")
        return self

    def identity(self) -> str:
        # Approval revisions cannot create another formal run for the same strategy/day.
        return digest(
            [
                self.instrument_id,
                "ma-5-20/v1",
                self.decision_date.isoformat(),
                self.kind,
                self.request_key,
            ]
        )


@dataclass(frozen=True)
class Ticket:
    run_id: str
    attempt: int
    token: str
    spec: WindowSpec
    claimed_at: datetime


class Provider(Protocol):
    source_id: str

    def windows(self, now: datetime) -> Iterable[WindowSpec]:
        """Return windows derived from an explicitly covered/approved session calendar."""
        ...

    def fetch(self, ticket: Ticket) -> ObservationBatch:
        """Bounded I/O, no DB transaction; return source completion and receipt evidence."""
        ...


# Populated in code only after source audit, never from HTTP input or env bypasses.
PROVIDERS: dict[str, Provider] = {}


class JobRejected(ValueError):
    pass


def gate_reason(spec: WindowSpec, session: Session, providers: dict[str, Provider]) -> str | None:
    if spec.data_mode == "fixture":
        database = session.get_bind().url.database or ""
        if "test" not in database.lower().split("_") or not spec.instrument_id.startswith("TEST:"):
            return "FIXTURE_DATABASE_REQUIRED"
    else:
        if source_policy.REAL_SOURCE_APPROVALS.get(spec.source_id) != spec.source_evidence_hash:
            return "SOURCE_NOT_VERIFIED"
        if (
            source_policy.REAL_CALENDAR_APPROVALS.get(spec.calendar_id)
            != spec.calendar_evidence_hash
        ):
            return "CALENDAR_NOT_APPROVED"
    if spec.source_id not in providers or providers[spec.source_id].source_id != spec.source_id:
        return "PROVIDER_NOT_REGISTERED"
    return None


def queue_attempt(session: Session, run: ResearchRun, task, now: datetime) -> None:
    """No independent connection or commit: rollback removes both business and queue rows."""
    run.attempt += 1
    run.attempt_token = str(uuid4())
    run.status = "queued"
    run.reason_code = None
    run.next_attempt_at = None
    run.lease_until = now + LEASE
    run.updated_at = now
    session.flush()
    driver = session.connection().connection.driver_connection
    job_id = task.configure(connection=driver).defer(
        run_id=run.id, attempt=run.attempt, token=run.attempt_token
    )
    session.add(
        ResearchAttempt(
            run_id=run.id,
            number=run.attempt,
            token=run.attempt_token,
            queued_at=now,
            status="queued",
            queue_job_id=job_id,
        )
    )
    session.flush()


def create_run(
    session: Session,
    spec: WindowSpec,
    task,
    *,
    now: datetime,
    providers: dict[str, Provider] | None = None,
) -> ResearchRun:
    """Caller owns transaction. Duplicate requests return the original immutable request."""
    # Internal providers can use model_copy(), which deliberately skips Pydantic validation.
    spec = WindowSpec.model_validate(spec.model_dump(mode="python"))
    registry = PROVIDERS if providers is None else providers
    reason = gate_reason(spec, session, registry)
    run_id = str(uuid4())
    status = "blocked" if reason else ("missed" if now > spec.window_end else "retry_wait")
    if status == "missed":
        reason = "WINDOW_EXPIRED"
    inserted = session.execute(
        insert(ResearchRun)
        .values(
            id=run_id,
            idempotency_key=spec.identity(),
            instrument_id=spec.instrument_id,
            source_id=spec.source_id,
            decision_date=spec.decision_date,
            kind=spec.kind,
            data_mode=spec.data_mode,
            request=spec.model_dump(mode="json"),
            window_start=spec.window_start,
            window_end=spec.window_end,
            created_at=now,
            updated_at=now,
            next_attempt_at=spec.window_start,
            status=status,
            reason_code=reason,
            attempt=0,
        )
        .on_conflict_do_nothing(index_elements=[ResearchRun.idempotency_key])
        .returning(ResearchRun.id)
    )
    fresh = inserted.scalar_one_or_none()
    run = session.scalar(
        select(ResearchRun).where(ResearchRun.idempotency_key == spec.identity()).with_for_update()
    )
    if run.request != spec.model_dump(mode="json"):
        raise JobRejected("IDEMPOTENCY_CONFLICT")
    if fresh and status == "retry_wait" and now >= spec.window_start:
        queue_attempt(session, run, task, now)
    return run


def locked_ticket(session: Session, ticket: Ticket) -> ResearchRun | None:
    run = session.scalar(
        select(ResearchRun).where(ResearchRun.id == ticket.run_id).with_for_update()
    )
    if (
        run is None
        or run.status != "running"
        or run.attempt != ticket.attempt
        or run.attempt_token != ticket.token
    ):
        return None
    return run


def end_attempt(session: Session, run: ResearchRun, now: datetime, status: str, reason: str | None):
    attempt = session.get(ResearchAttempt, (run.id, run.attempt))
    if attempt is not None:
        attempt.status, attempt.reason_code, attempt.finished_at = status, reason, now
    run.status, run.reason_code, run.updated_at = status, reason, now
    run.lease_until = None
    run.next_attempt_at = None


def retry_or_finish(
    session: Session, run: ResearchRun, now: datetime, reason: str, *, recovery: bool = False
) -> None:
    # Align retries to persisted exchange windows, not to process restarts or browser clicks.
    elapsed = max(timedelta(0), now - run.window_start)
    slot = elapsed // RETRY_INTERVAL
    if not recovery or elapsed % RETRY_INTERVAL:
        slot += 1
    next_at = run.window_start + slot * RETRY_INTERVAL
    if now > run.window_end or next_at > run.window_end:
        end_attempt(session, run, now, "missed", "WINDOW_EXPIRED")
    elif run.attempt >= MAX_ATTEMPTS:
        end_attempt(session, run, now, "failed", "ATTEMPTS_EXHAUSTED")
    else:
        end_attempt(session, run, now, "retry_wait", reason)
        run.next_attempt_at = next_at


def claim(
    engine: Engine,
    run_id: str,
    attempt: int,
    token: str,
    *,
    now: datetime,
    providers: dict[str, Provider] | None = None,
) -> Ticket | None:
    registry = PROVIDERS if providers is None else providers
    with Session(engine) as session, session.begin():
        run = session.scalar(select(ResearchRun).where(ResearchRun.id == run_id).with_for_update())
        if (
            run is None
            or run.status != "queued"
            or run.attempt != attempt
            or run.attempt_token != token
        ):
            return None
        if now > run.window_end or now > run.lease_until:
            retry_or_finish(session, run, now, "DELIVERY_LEASE_EXPIRED", recovery=True)
            return None
        spec = WindowSpec.model_validate(run.request)
        reason = gate_reason(spec, session, registry)
        if reason:
            end_attempt(session, run, now, "blocked", reason)
            return None
        if now < run.window_start:
            return None
        run.status, run.updated_at, run.lease_until = "running", now, now + LEASE
        receipt = session.get(ResearchAttempt, (run.id, run.attempt))
        receipt.status, receipt.started_at = "running", now
        return Ticket(run.id, run.attempt, token, spec, now)


def publish(
    engine: Engine, ticket: Ticket, prepared: PreparedObservation, *, now: datetime
) -> bool:
    batch, spec = prepared.batch, ticket.spec
    if (
        batch.instrument_id != spec.instrument_id
        or batch.decision_date != spec.decision_date
        or batch.kind != spec.kind
        or batch.data_mode != spec.data_mode
        or batch.source.source_id != spec.source_id
        or batch.source.evidence_hash != spec.source_evidence_hash
        or batch.calendar.calendar_id != spec.calendar_id
        or batch.calendar.evidence_hash != spec.calendar_evidence_hash
        or batch.cutoff > now
        or batch.cutoff < ticket.claimed_at
        or not any(
            s.trading_date == spec.decision_date and s.close_at == spec.session_close
            for s in batch.calendar.sessions
        )
    ):
        raise JobRejected("BATCH_RUN_CONTEXT_MISMATCH")
    with Session(engine) as session, session.begin():
        run = locked_ticket(session, ticket)
        if run is None:
            return False
        if now > run.window_end or now > run.lease_until:
            retry_or_finish(session, run, now, "PROCESSING_LEASE_EXPIRED")
            return False
        result = commit_observation(
            session, prepared, run_id=run.id, attempt=run.attempt, observed_at=now
        )
        run.observation_id, run.snapshot_id = result.observation_id, result.snapshot_id
        end_attempt(session, run, now, "succeeded", None)
        return True


def fail_attempt(engine: Engine, ticket: Ticket, *, now: datetime, code: str, retryable: bool):
    with Session(engine) as session, session.begin():
        run = locked_ticket(session, ticket)
        if run is None:
            return
        if retryable:
            retry_or_finish(session, run, now, code)
        else:
            end_attempt(session, run, now, "failed", code)


def execute_run(
    engine: Engine,
    run_id: str,
    attempt: int,
    token: str,
    *,
    providers: dict[str, Provider] | None = None,
    clock: Callable[[], datetime] = utc_now,
) -> None:
    registry = PROVIDERS if providers is None else providers
    ticket = claim(engine, run_id, attempt, token, now=clock(), providers=registry)
    if ticket is None:
        return
    try:
        # Neither HTTP nor CPU work holds a database transaction open.
        prepared = prepare_batch(registry[ticket.spec.source_id].fetch(ticket))
        publish(engine, ticket, prepared, now=clock())
    except (TimeoutError, ConnectionError):
        fail_attempt(
            engine, ticket, now=clock(), code="SOURCE_TEMPORARILY_UNAVAILABLE", retryable=True
        )
    except PipelineRejected as error:
        transient = error.code in {"INCOMPLETE_BAR", "TRADING_DAY_GAP", "FUTURE_INPUT"}
        fail_attempt(engine, ticket, now=clock(), code=error.code, retryable=transient)
    except JobRejected:
        fail_attempt(
            engine, ticket, now=clock(), code="BATCH_RUN_CONTEXT_MISMATCH", retryable=False
        )
    except Exception:
        # Driver/provider exception strings can contain URLs or credentials. Never persist them.
        fail_attempt(engine, ticket, now=clock(), code="PROCESSING_FAILED", retryable=True)


def scan_windows(
    engine: Engine,
    task,
    *,
    now: datetime,
    providers: dict[str, Provider] | None = None,
    report: bool = False,
) -> int | dict[str, int]:
    """Recover work and report controlled discovery/registration errors when requested.

    The operational observer counts caught errors, not business successes. No
    provider exception, input or source identity is included in the report.
    """
    if type(report) is not bool:
        raise ValueError("SCAN_REPORT_FLAG_INVALID")
    registry = PROVIDERS if providers is None else providers
    # Maintain persisted work first. Discovery failures must not prevent lease recovery.
    count = 0
    discovery_failed, registration_failed = 0, 0
    with Session(engine) as session, session.begin():
        runs = session.scalars(
            select(ResearchRun)
            .where(
                ResearchRun.status.in_(ACTIVE),
                ResearchRun.request["job_type"].astext.is_(None),
            )
            .order_by(ResearchRun.created_at)
            .with_for_update(skip_locked=True)
        ).all()
        for run in runs:
            if now > run.window_end:
                end_attempt(session, run, now, "missed", "WINDOW_EXPIRED")
                continue
            if run.status in ("queued", "running") and run.lease_until < now:
                retry_or_finish(session, run, now, "WORKER_LEASE_EXPIRED", recovery=True)
            if run.status == "retry_wait" and run.next_attempt_at <= now:
                reason = gate_reason(WindowSpec.model_validate(run.request), session, registry)
                if reason:
                    end_attempt(session, run, now, "blocked", reason)
                else:
                    queue_attempt(session, run, task, now)
                    count += 1
    # Calendar adapters are local snapshots; perform their work outside DB transactions.
    # Isolate providers AND windows, including an immutable-request conflict after a source
    # revision. Such a conflict cannot silently rewrite an already scheduled input context.
    for provider in registry.values():
        try:
            windows = list(provider.windows(now))
        except Exception:
            discovery_failed += 1
            logging.getLogger(__name__).warning("Provider window discovery failed")
            continue
        for spec in windows:
            try:
                with Session(engine) as session, session.begin():
                    create_run(session, spec, task, now=now, providers=registry)
            except Exception:
                registration_failed += 1
                logging.getLogger(__name__).warning(
                    "Window registration failed; original run retained"
                )
    return (
        {
            "requeued": count,
            "discovery_failed": discovery_failed,
            "registration_failed": registration_failed,
        }
        if report
        else count
    )
