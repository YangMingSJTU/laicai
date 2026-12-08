"""Fenced registered-strategy jobs over already sealed market inputs.

No provider or network access belongs here. Business requests and queue deliveries
share a transaction; the release -> instance -> run lock order also fences pause
and resume races. Fixed MA publications remain a separate input contract.
"""

import logging
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Literal
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)
from sqlalchemy import and_, or_, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from laicai.market import source_policy
from laicai.market.capabilities import research_disabled
from laicai.market.models import (
    BarRevision,
    CalendarSnapshot,
    DataSnapshot,
    Instrument,
    Observation,
    SnapshotBar,
    StrategyVersion,
)
from laicai.platform.models import PlatformMetadata, ResearchAttempt, ResearchRun
from laicai.platform.research_jobs import (
    ACTIVE,
    LEASE,
    end_attempt,
    queue_attempt,
    retry_or_finish,
)
from laicai.research.pipeline import STRATEGY_ID, CalendarInput, digest, utc_string
from laicai.research.strategies import registry
from laicai.research.strategies.models import StrategyInstance, StrategyRelease
from laicai.research.strategies.schemas import StrategyConfig

JOB_TYPE = "registered_strategy_observation/v1"
logger = logging.getLogger(__name__)
HASH = r"^[0-9a-f]{64}$"


class RegisteredObservationRejected(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def utc_now() -> datetime:
    return datetime.now(UTC)


def _clock(value: datetime) -> datetime:
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise RegisteredObservationRejected("REGISTERED_CLOCK_INVALID")
    return value


def metadata_keys(release_id: str) -> dict[str, str]:
    try:
        canonical = str(UUID(release_id))
    except (TypeError, ValueError, AttributeError):
        raise RegisteredObservationRejected("REGISTERED_RELEASE_INVALID") from None
    if canonical != release_id:
        raise RegisteredObservationRejected("REGISTERED_RELEASE_INVALID")
    return {
        name: f"strategy-observe:{release_id}:{name}"
        for name in ("scan", "revision", "reason", "retry", "run")
    }


def _calendar(calendar: CalendarInput, now: datetime) -> CalendarInput:
    _clock(now)
    try:
        calendar = CalendarInput.model_validate(calendar.model_dump())
        zone = ZoneInfo(calendar.timezone)
    except (ValidationError, ValueError, TypeError, KeyError):
        raise RegisteredObservationRejected("REGISTERED_CALENDAR_INVALID") from None
    if not calendar.verified or calendar.as_of > now:
        raise RegisteredObservationRejected("REGISTERED_CALENDAR_INVALID")
    if not calendar.covered_start <= now.astimezone(zone).date() <= calendar.covered_end:
        raise RegisteredObservationRejected("CALENDAR_COVERAGE_EXPIRED")
    days = [item.trading_date for item in calendar.sessions]
    if days != sorted(set(days)) or not days:
        raise RegisteredObservationRejected("REGISTERED_CALENDAR_INVALID")
    for item in calendar.sessions:
        if (
            not calendar.covered_start <= item.trading_date <= calendar.covered_end
            or item.close_at.astimezone(zone).date() != item.trading_date
        ):
            raise RegisteredObservationRejected("REGISTERED_CALENDAR_INVALID")
    return calendar


def next_window(config: StrategyConfig, calendar: CalendarInput, *, now: datetime) -> dict | None:
    """Return the current/next configured formal window without inspecting sources."""
    calendar = _calendar(calendar, now)
    try:
        config = StrategyConfig.model_validate(config.model_dump())
    except (ValidationError, AttributeError):
        raise RegisteredObservationRejected("REGISTERED_CONFIG_INVALID") from None
    if config.timing.delay_minutes >= config.timing.deadline_minutes:
        raise RegisteredObservationRejected("REGISTERED_WINDOW_INVALID")
    for item in calendar.sessions:
        start = item.close_at + timedelta(minutes=config.timing.delay_minutes)
        end = item.close_at + timedelta(minutes=config.timing.deadline_minutes)
        if end >= now:
            return {
                "kind": "formal",
                "decision_date": item.trading_date.isoformat(),
                "session_close": utc_string(item.close_at),
                "window_start": utc_string(start),
                "window_end": utc_string(end),
            }
    return None


def _latest_window(config: StrategyConfig, calendar: CalendarInput, now: datetime) -> dict | None:
    calendar = _calendar(calendar, now)
    closed = [item for item in calendar.sessions if item.close_at <= now]
    if not closed:
        return None
    latest = closed[-1]
    start = latest.close_at + timedelta(minutes=config.timing.delay_minutes)
    end = latest.close_at + timedelta(minutes=config.timing.deadline_minutes)
    kind = "formal"
    if now > end:
        kind, start = "initialization", end + timedelta(microseconds=1)
        following = next(
            (item for item in calendar.sessions if item.trading_date > latest.trading_date), None
        )
        end = (
            following.close_at - timedelta(microseconds=1)
            if following
            else datetime.combine(calendar.covered_end, time.max, ZoneInfo(calendar.timezone))
        )
    return {
        "kind": kind,
        "decision_date": latest.trading_date,
        "session_close": latest.close_at,
        "window_start": start,
        "window_end": end,
    }


class RegisteredObservationRequest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    job_type: Literal["registered_strategy_observation/v1"] = JOB_TYPE
    release_id: str
    strategy_version_id: str = Field(min_length=1, max_length=64)
    config_hash: str = Field(pattern=HASH)
    code_hash: str = Field(pattern=HASH)
    instance_revision: int = Field(strict=True, ge=1)
    instrument_id: str = Field(min_length=1, max_length=64)
    data_mode: Literal["real", "fixture"]
    snapshot_id: str = Field(pattern=HASH)
    source_observation_id: str = Field(pattern=HASH)
    calendar_snapshot_id: str = Field(pattern=HASH)
    calendar_id: str = Field(min_length=1, max_length=128)
    calendar_evidence_hash: str = Field(pattern=HASH)
    source_id: str = Field(min_length=1, max_length=128)
    source_evidence_hash: str = Field(pattern=HASH)
    decision_date: date
    session_close: AwareDatetime
    window_start: AwareDatetime
    window_end: AwareDatetime
    kind: Literal["formal", "initialization"]
    request_key: Literal["scheduled", "latest-initialization"]

    @field_validator("release_id")
    @classmethod
    def canonical_release(cls, value: str) -> str:
        if str(UUID(value)) != value:
            raise ValueError("Canonical release UUID required")
        return value

    @model_validator(mode="after")
    def frozen_window(self):
        if self.window_start > self.window_end or self.window_start <= self.session_close:
            raise ValueError("A post-close ordered window is required")
        if (self.data_mode == "fixture") != self.instrument_id.startswith("TEST:"):
            raise ValueError("Input mode must match its explicit identity")
        expected = "scheduled" if self.kind == "formal" else "latest-initialization"
        if self.request_key != expected:
            raise ValueError("Initialization cannot impersonate a formal daily request")
        return self

    def identity(self) -> str:
        return digest(
            [
                self.job_type,
                self.release_id,
                self.strategy_version_id,
                self.instrument_id,
                self.data_mode,
                self.decision_date.isoformat(),
                self.kind,
                self.request_key,
                self.instance_revision,
            ]
        )


@dataclass(frozen=True)
class Ticket:
    run_id: str
    attempt: int
    token: str
    request: RegisteredObservationRequest
    claimed_at: datetime


def _mode_gate(session: Session, mode: str) -> None:
    if mode not in ("real", "fixture"):
        raise RegisteredObservationRejected("REGISTERED_MODE_INVALID")
    if mode == "fixture":
        binding = session.get_bind()
        configured = getattr(binding, "engine", binding).url.database or ""
        connected = session.scalar(text("SELECT current_database()"))
        if connected != configured or "test" not in configured.lower().split("_"):
            raise RegisteredObservationRejected("FIXTURE_TEST_DATABASE_REQUIRED")


def _lock_binding(session: Session, request: RegisteredObservationRequest, now: datetime):
    release = session.scalar(
        select(StrategyRelease)
        .where(StrategyRelease.id == request.release_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    instance = session.scalar(
        select(StrategyInstance)
        .where(StrategyInstance.release_id == request.release_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if release is None or instance is None:
        raise RegisteredObservationRejected("STRATEGY_STORAGE_INVALID")
    if instance.desired_state != "running":
        raise RegisteredObservationRejected("STRATEGY_NOT_RUNNING")
    if instance.revision != request.instance_revision:
        raise RegisteredObservationRejected("INSTANCE_REVISION_CHANGED")
    if release.published_at > now or instance.updated_at > now:
        raise RegisteredObservationRejected("FUTURE_INPUT")
    config = StrategyConfig.model_validate(release.config)
    version = session.get(StrategyVersion, release.strategy_version_id)
    if (
        release.strategy_version_id != request.strategy_version_id
        or release.config_hash != request.config_hash
        or digest(release.config) != request.config_hash
        or release.code_hash != request.code_hash
        or release.code_hash != registry.CODE_HASH
        or config.instrument_ids != (request.instrument_id,)
        or (request.instrument_id.startswith("TEST:")) != (request.data_mode == "fixture")
        or version is None
        or version.code_hash != release.code_hash
        or version.parameters != config.parameters
        or version.output_type != config.output_type
    ):
        raise RegisteredObservationRejected("FROZEN_STRATEGY_MISMATCH")
    _research_gate(session, request.instrument_id)
    _mode_gate(session, request.data_mode)
    return release, instance, config


def _research_gate(session: Session, instrument_id: str) -> None:
    # Refresh cached ORM identities, and serialize a capability update with publication.
    instrument = session.get(
        Instrument, instrument_id, populate_existing=True, with_for_update={"read": True}
    )
    if research_disabled(instrument):
        raise RegisteredObservationRejected("RESEARCH_DISABLED")


def _load_inputs(session: Session, request: RegisteredObservationRequest):
    snapshot = session.get(DataSnapshot, request.snapshot_id)
    source = session.get(Observation, request.source_observation_id)
    calendar = session.get(CalendarSnapshot, request.calendar_snapshot_id)
    members = list(
        session.execute(
            select(SnapshotBar.position, BarRevision)
            .join(BarRevision, BarRevision.id == SnapshotBar.bar_id)
            .where(SnapshotBar.snapshot_id == request.snapshot_id)
            .order_by(SnapshotBar.position)
        )
    )
    if snapshot is None or source is None or calendar is None:
        raise RegisteredObservationRejected("SNAPSHOT_NOT_SEALED")
    bars = tuple(row[1] for row in members)
    if (
        source.snapshot_id != snapshot.id
        or source.strategy_version_id != STRATEGY_ID
        or source.instrument_id != request.instrument_id
        or source.decision_date != request.decision_date
        or source.input_hash != snapshot.input_hash
        or source.status not in ("bullish", "neutral")
        or source.kind not in ("formal", "initialization")
        or (request.kind == "formal" and source.kind != "formal")
        or snapshot.instrument_id != request.instrument_id
        or snapshot.decision_date != request.decision_date
        or snapshot.data_mode != request.data_mode
        or snapshot.calendar_id != calendar.id
        or calendar.evidence.get("calendar_id") != request.calendar_id
        or calendar.evidence.get("evidence_hash") != request.calendar_evidence_hash
        or snapshot.quality.get("status") != "valid"
        or type(snapshot.quality.get("sample_count")) is not int
        or snapshot.quality["sample_count"] != len(bars)
        or [row[0] for row in members] != list(range(len(bars)))
        or not bars
        or len({bar.id for bar in bars}) != len(bars)
        or any(
            bar.source_id != request.source_id
            or bar.source_evidence.get("evidence_hash") != request.source_evidence_hash
            for bar in bars
        )
    ):
        raise RegisteredObservationRejected("SNAPSHOT_MEMBERSHIP_MISMATCH")
    if request.data_mode == "real":
        if (
            source_policy.REAL_SOURCE_APPROVALS.get(request.source_id)
            != request.source_evidence_hash
        ):
            raise RegisteredObservationRejected("SOURCE_NOT_VERIFIED")
        if (
            source_policy.REAL_CALENDAR_APPROVALS.get(request.calendar_id)
            != request.calendar_evidence_hash
        ):
            raise RegisteredObservationRejected("CALENDAR_NOT_APPROVED")
    return snapshot, source, calendar, bars


def _window_gate(request, config, calendar, now):
    parsed = CalendarInput.model_validate({**calendar.evidence, "sessions": calendar.sessions})
    expected = _latest_window(config, parsed, now)
    if expected is None or any(getattr(request, name) != value for name, value in expected.items()):
        raise RegisteredObservationRejected("REGISTERED_WINDOW_MISMATCH")


def create_run(session: Session, request: RegisteredObservationRequest, task, *, now: datetime):
    """Caller owns the transaction; a conflicting frozen request never gets rewritten."""
    _clock(now)
    request = RegisteredObservationRequest.model_validate(request.model_dump())
    _, _, config = _lock_binding(session, request, now)
    _, _, calendar, _ = _load_inputs(session, request)
    _window_gate(request, config, calendar, now)
    status = "missed" if now > request.window_end else "retry_wait"
    fresh = session.scalar(
        insert(ResearchRun)
        .values(
            id=str(uuid4()),
            idempotency_key=request.identity(),
            instrument_id=request.instrument_id,
            source_id=request.source_id,
            decision_date=request.decision_date,
            kind=request.kind,
            data_mode=request.data_mode,
            request=request.model_dump(mode="json"),
            window_start=request.window_start,
            window_end=request.window_end,
            created_at=now,
            updated_at=now,
            next_attempt_at=request.window_start if status == "retry_wait" else None,
            status=status,
            reason_code="WINDOW_EXPIRED" if status == "missed" else None,
            attempt=0,
        )
        .on_conflict_do_nothing(index_elements=[ResearchRun.idempotency_key])
        .returning(ResearchRun.id)
    )
    run = session.scalar(
        select(ResearchRun)
        .where(ResearchRun.idempotency_key == request.identity())
        .with_for_update()
    )
    if run.request != request.model_dump(mode="json"):
        raise RegisteredObservationRejected("IDEMPOTENCY_CONFLICT")
    if fresh and status == "retry_wait" and now >= request.window_start:
        queue_attempt(session, run, task, now)
    return run


def claim(
    engine, run_id: str, attempt: int, token: str, *, now: datetime, clock=None
) -> Ticket | None:
    _clock(now)
    with Session(engine) as session, session.begin():
        row = session.get(ResearchRun, run_id)
        if row is None:
            return None
        if not isinstance(row.request, dict) or row.request.get("job_type") != JOB_TYPE:
            return None
        try:
            request = RegisteredObservationRequest.model_validate(row.request)
        except ValidationError:
            run = session.scalar(
                select(ResearchRun)
                .where(ResearchRun.id == run_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
            if run.status == "queued" and run.attempt == attempt and run.attempt_token == token:
                end_attempt(session, run, now, "failed", "REGISTERED_REQUEST_INVALID")
            return None
        reason = None
        try:
            _, _, config = _lock_binding(session, request, now)
        except RegisteredObservationRejected as error:
            reason = error.code
        run = session.scalar(
            select(ResearchRun)
            .where(ResearchRun.id == run_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        now = _clock(clock() if clock else now)
        if run.status != "queued" or run.attempt != attempt or run.attempt_token != token:
            return None
        if reason:
            end_attempt(session, run, now, "blocked", reason)
            return None
        if now > run.window_end or run.lease_until is None or now > run.lease_until:
            retry_or_finish(session, run, now, "DELIVERY_LEASE_EXPIRED", recovery=True)
            return None
        if now < run.window_start:
            return None
        try:
            _, _, calendar, _ = _load_inputs(session, request)
            _window_gate(request, config, calendar, now)
        except RegisteredObservationRejected as error:
            end_attempt(session, run, now, "blocked", error.code)
            return None
        run.status, run.updated_at, run.lease_until = "running", now, now + LEASE
        receipt = session.get(ResearchAttempt, (run.id, run.attempt))
        receipt.status, receipt.started_at = "running", now
        return Ticket(run.id, attempt, token, request, now)


def publish(engine, ticket: Ticket, prepared, *, now: datetime, clock=None) -> bool:
    from laicai.research.strategies import observation_contract
    from laicai.research.strategies.observation_models import StrategyObservation

    _clock(now)
    values, request = prepared.values(), ticket.request
    fields = (
        "release_id",
        "strategy_version_id",
        "snapshot_id",
        "source_observation_id",
        "decision_date",
        "kind",
        "data_mode",
        "config_hash",
        "code_hash",
    )
    if (
        any(values[name] != getattr(request, name) for name in fields)
        or not ticket.claimed_at <= values["generated_at"] <= now
        or values["contract_hash"] != observation_contract.CONTRACT_HASH
    ):
        raise RegisteredObservationRejected("REGISTERED_CONTEXT_MISMATCH")
    with Session(engine) as session, session.begin():
        reason = None
        try:
            _, _, config = _lock_binding(session, request, now)
        except RegisteredObservationRejected as error:
            reason = error.code
        run = session.scalar(
            select(ResearchRun).where(ResearchRun.id == ticket.run_id).with_for_update()
        )
        now = _clock(clock() if clock else now)
        if (
            run is None
            or run.status != "running"
            or run.attempt != ticket.attempt
            or run.attempt_token != ticket.token
        ):
            return False
        if reason:
            end_attempt(session, run, now, "blocked", reason)
            return False
        if now > run.window_end or run.lease_until is None or now > run.lease_until:
            retry_or_finish(session, run, now, "PROCESSING_LEASE_EXPIRED")
            return False
        try:
            _, _, calendar, bars = _load_inputs(session, request)
            _window_gate(request, config, calendar, now)
            if values["input_refs"].get("bar_ids") != [bar.id for bar in bars]:
                raise RegisteredObservationRejected("REGISTERED_CONTEXT_MISMATCH")
            if values["valid_until"] <= now:
                raise RegisteredObservationRejected("REGISTERED_VALIDITY_EXPIRED")
        except RegisteredObservationRejected as error:
            end_attempt(session, run, now, "blocked", error.code)
            return False
        effective = session.scalar(
            select(StrategyObservation).where(
                StrategyObservation.release_id == request.release_id,
                StrategyObservation.decision_date == request.decision_date,
                StrategyObservation.status == "valid",
            )
        )
        if effective is not None:
            code = "OBSERVATION_ALREADY_EFFECTIVE"
            if any(
                getattr(effective, key) != values[key]
                for key in ("input_hash", "config_hash", "code_hash", "contract_hash")
            ):
                end_attempt(session, run, now, "blocked", "DAY_ALREADY_EFFECTIVE")
                return False
            run.snapshot_id = effective.snapshot_id
        else:
            code = values.get("reason_code") if values["status"] == "insufficient" else None
            session.add(
                StrategyObservation(
                    id=digest({"run": run.id, "input": values["input_hash"]}),
                    run_id=run.id,
                    attempt=ticket.attempt,
                    instance_revision=request.instance_revision,
                    recorded_at=now,
                    **values,
                )
            )
            session.flush()
            run.snapshot_id = request.snapshot_id
        end_attempt(session, run, now, "succeeded", code)
        return True


def fail_attempt(engine, ticket: Ticket, *, now: datetime, code: str, retryable: bool) -> None:
    with Session(engine) as session, session.begin():
        try:
            _lock_binding(session, ticket.request, now)
        except RegisteredObservationRejected as error:
            code, retryable = error.code, False
        run = session.scalar(
            select(ResearchRun).where(ResearchRun.id == ticket.run_id).with_for_update()
        )
        if (
            run is None
            or run.status != "running"
            or run.attempt != ticket.attempt
            or run.attempt_token != ticket.token
        ):
            return
        if retryable:
            retry_or_finish(session, run, now, code)
        else:
            end_attempt(session, run, now, "failed", code)


def execute_run(engine, run_id: str, attempt: int, token: str, *, clock=utc_now) -> None:
    from laicai.research.strategies import observation_contract

    ticket = claim(engine, run_id, attempt, token, now=clock(), clock=clock)
    if ticket is None:
        return
    try:
        with Session(engine) as session:
            release = session.get(StrategyRelease, ticket.request.release_id)
            snapshot, source, calendar, bars = _load_inputs(session, ticket.request)
        prepared = observation_contract.prepare_observation(
            release,
            snapshot,
            source,
            calendar,
            bars,
            kind=ticket.request.kind,
            generated_at=clock(),
        )
        publish(engine, ticket, prepared, now=clock(), clock=clock)
    except RegisteredObservationRejected as error:
        fail_attempt(engine, ticket, now=clock(), code=error.code, retryable=False)
    except Exception as error:
        # Only our reviewed contract exceptions may expose fixed codes, never raw errors.
        expected = getattr(observation_contract, "ObservationRejected", ())
        code = error.code if expected and isinstance(error, expected) else "PROCESSING_FAILED"
        fail_attempt(engine, ticket, now=clock(), code=code, retryable=code == "PROCESSING_FAILED")


def _metadata(session, release_id, revision, now, *, reason="OK", retry=None, run_id=None):
    keys = metadata_keys(release_id)
    values = {
        "scan": utc_string(now),
        "revision": str(revision),
        "reason": reason,
        "retry": utc_string(retry) if retry else "",
        "run": run_id or "",
    }
    for name, value in values.items():
        statement = insert(PlatformMetadata).values(key=keys[name], value=value)
        session.execute(
            statement.on_conflict_do_update(
                index_elements=[PlatformMetadata.key], set_={"value": value}
            )
        )


def _request_for(session, release, instance, config, now):
    source = session.scalar(
        select(Observation)
        .join(DataSnapshot, DataSnapshot.id == Observation.snapshot_id)
        .where(
            Observation.instrument_id == config.instrument_ids[0],
            Observation.strategy_version_id == STRATEGY_ID,
            Observation.kind.in_(("formal", "initialization")),
            Observation.status.in_(("bullish", "neutral")),
            DataSnapshot.data_mode
            == ("fixture" if config.instrument_ids[0].startswith("TEST:") else "real"),
        )
        .order_by(Observation.decision_date.desc(), Observation.sequence.desc())
        .limit(1)
    )
    if source is None:
        return None, "INPUT_NOT_READY"
    snapshot = session.get(DataSnapshot, source.snapshot_id)
    calendar = session.get(CalendarSnapshot, snapshot.calendar_id)
    if snapshot.cutoff > now:
        raise RegisteredObservationRejected("FUTURE_INPUT")
    parsed = CalendarInput.model_validate({**calendar.evidence, "sessions": calendar.sessions})
    window = _latest_window(config, parsed, now)
    if window is None or window["decision_date"] != snapshot.decision_date:
        return None, "INPUT_NOT_READY"
    if window["kind"] == "formal" and source.kind != "formal":
        return None, "FORMAL_SNAPSHOT_REQUIRED"
    bar = session.scalar(
        select(BarRevision)
        .join(SnapshotBar, SnapshotBar.bar_id == BarRevision.id)
        .where(SnapshotBar.snapshot_id == snapshot.id)
        .order_by(SnapshotBar.position)
        .limit(1)
    )
    if bar is None:
        raise RegisteredObservationRejected("SNAPSHOT_MEMBERSHIP_MISMATCH")
    return RegisteredObservationRequest(
        release_id=release.id,
        strategy_version_id=release.strategy_version_id,
        config_hash=release.config_hash,
        code_hash=release.code_hash,
        instance_revision=instance.revision,
        instrument_id=config.instrument_ids[0],
        data_mode=snapshot.data_mode,
        snapshot_id=snapshot.id,
        source_observation_id=source.id,
        calendar_snapshot_id=calendar.id,
        calendar_id=parsed.calendar_id,
        calendar_evidence_hash=parsed.evidence_hash,
        source_id=bar.source_id,
        source_evidence_hash=bar.source_evidence["evidence_hash"],
        request_key="scheduled" if window["kind"] == "formal" else "latest-initialization",
        **window,
    ), None


def _recover(engine, task, *, mode, now, limit):
    # Apply the bound after eligibility: healthy old leases must not starve due deliveries.
    with Session(engine) as session:
        pending = list(
            session.scalars(
                select(ResearchRun.id)
                .where(
                    ResearchRun.status.in_(ACTIVE),
                    ResearchRun.data_mode == mode,
                    ResearchRun.request["job_type"].astext == JOB_TYPE,
                    or_(
                        ResearchRun.window_end < now,
                        and_(
                            ResearchRun.status == "retry_wait",
                            ResearchRun.next_attempt_at <= now,
                        ),
                        and_(
                            ResearchRun.status.in_(("queued", "running")),
                            or_(ResearchRun.lease_until.is_(None), ResearchRun.lease_until < now),
                        ),
                    ),
                )
                .order_by(ResearchRun.window_end, ResearchRun.created_at, ResearchRun.id)
                .limit(limit)
            )
        )
    count = 0
    for run_id in pending:
        with Session(engine) as session, session.begin():
            prior = session.get(ResearchRun, run_id)
            try:
                request = RegisteredObservationRequest.model_validate(prior.request)
            except ValidationError:
                run = session.scalar(
                    select(ResearchRun)
                    .where(ResearchRun.id == run_id)
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
                if run.status in ACTIVE:
                    end_attempt(session, run, now, "failed", "REGISTERED_REQUEST_INVALID")
                continue
            reason = None
            try:
                _lock_binding(session, request, now)
            except RegisteredObservationRejected as error:
                reason = error.code
            run = session.scalar(
                select(ResearchRun)
                .where(ResearchRun.id == run_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
            if run.status not in ACTIVE:
                continue
            if reason:
                end_attempt(session, run, now, "blocked", reason)
            elif now > run.window_end:
                end_attempt(session, run, now, "missed", "WINDOW_EXPIRED")
            else:
                if run.status in ("queued", "running") and (
                    run.lease_until is None or run.lease_until < now
                ):
                    retry_or_finish(session, run, now, "WORKER_LEASE_EXPIRED", recovery=True)
                if run.status == "retry_wait" and run.next_attempt_at <= now:
                    queue_attempt(session, run, task, now)
                    count += 1
    return count


def scan(
    engine, task, *, mode: str = "real", now: datetime | None = None, limit: int = 100
) -> dict:
    """Register bounded release work and recover deliveries, never fetch market data."""
    now = _clock(now or utc_now())
    if type(limit) is not int or not 1 <= limit <= 500:
        raise ValueError("A sweep limit between 1 and 500 is required")
    with Session(engine) as session:
        _mode_gate(session, mode)
    counts = {
        "registered": 0,
        "recovered": _recover(engine, task, mode=mode, now=now, limit=limit),
        "blocked": 0,
        "visited": 0,
    }
    cursor_key = f"registered_observation_cursor.{mode}"
    with Session(engine) as session, session.begin():
        session.execute(
            insert(PlatformMetadata).values(key=cursor_key, value="").on_conflict_do_nothing()
        )
        cursor = session.scalar(
            select(PlatformMetadata).where(PlatformMetadata.key == cursor_key).with_for_update()
        )
        query = (
            select(StrategyRelease.id)
            .join(StrategyInstance)
            .where(StrategyInstance.desired_state == "running")
        )
        fixture = StrategyRelease.config["instrument_ids"][0].astext.startswith("TEST:")
        query = query.where(fixture if mode == "fixture" else ~fixture).order_by(StrategyRelease.id)
        selected = list(
            session.scalars(query.where(StrategyRelease.id > cursor.value).limit(limit))
        )
        # Complete the circular page in the same sweep, without visiting an ID twice.
        if len(selected) < limit and cursor.value:
            selected.extend(
                session.scalars(
                    query.where(StrategyRelease.id <= cursor.value).limit(limit - len(selected))
                )
            )
        cursor.value = selected[-1] if selected else ""
    for release_id in selected:
        counts["visited"] += 1
        try:
            with Session(engine) as session, session.begin():
                release = session.scalar(
                    select(StrategyRelease)
                    .where(StrategyRelease.id == release_id)
                    .with_for_update()
                )
                instance = session.scalar(
                    select(StrategyInstance)
                    .where(StrategyInstance.release_id == release_id)
                    .with_for_update()
                )
                if instance.desired_state != "running":
                    continue
                config = StrategyConfig.model_validate(release.config)
                _research_gate(session, config.instrument_ids[0])
                request, reason = _request_for(session, release, instance, config, now)
                if request is None:
                    _metadata(
                        session,
                        release_id,
                        instance.revision,
                        now,
                        reason=reason,
                        retry=now + timedelta(minutes=1),
                    )
                    counts["blocked"] += 1
                    continue
                run = create_run(session, request, task, now=now)
                counts["registered"] += 1
                reason = run.reason_code or (
                    "WAITING_WINDOW" if run.status == "retry_wait" else "OK"
                )
                _metadata(
                    session,
                    release_id,
                    instance.revision,
                    now,
                    reason=reason,
                    retry=run.next_attempt_at,
                    run_id=run.id,
                )
        except Exception as error:
            code = error.code if isinstance(error, RegisteredObservationRejected) else "SCAN_FAILED"
            with Session(engine) as session, session.begin():
                instance = session.get(StrategyInstance, release_id)
                if instance is not None:
                    _metadata(
                        session,
                        release_id,
                        instance.revision,
                        now,
                        reason=code,
                        retry=now + timedelta(minutes=1),
                    )
            counts["blocked"] += 1
            logger.warning("Registered observation discovery retained a gated release")
    with Session(engine) as session, session.begin():
        statement = insert(PlatformMetadata).values(
            key=f"registered_observation_scan.{mode}", value=utc_string(now)
        )
        session.execute(
            statement.on_conflict_do_update(
                index_elements=[PlatformMetadata.key], set_={"value": utc_string(now)}
            )
        )
    return counts
