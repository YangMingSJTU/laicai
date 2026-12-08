"""Pure preparation followed by one caller-owned PostgreSQL publication transaction.

No network access, commit, queue mutation or task-state mutation happens here. The
worker must lock its run/attempt before calling commit_observation. Instrument locks
serialize publication across different runs while DB constraints defend invariants.
"""

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError, field_validator
from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from laicai.market import source_policy
from laicai.market.models import (
    BarRevision,
    CalendarSnapshot,
    DataSnapshot,
    Instrument,
    Observation,
    SnapshotBar,
    StrategyVersion,
)
from laicai.research import moving_average
from laicai.research.moving_average import DailyClose, TrendResult, observe_trend

STRATEGY_ID = "ma-5-20/v1"
STRATEGY_PARAMETERS = {"fast_period": 5, "slow_period": 20, "price_basis": "unadjusted"}
STRATEGY_CODE_HASH = hashlib.sha256(
    Path(moving_average.__file__).read_text(encoding="utf-8").encode()
).hexdigest()


class PipelineRejected(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
    ).hexdigest()


def utc_string(value: datetime) -> str:
    return value.astimezone(UTC).isoformat()


class FrozenInput(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class SourceEvidence(FrozenInput):
    source_id: str = Field(min_length=1, max_length=128)
    evidence_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    identity_verified: bool = False
    usage_verified: bool = False
    units_verified: bool = False
    completion_verified: bool = False
    reviewed_at: AwareDatetime
    covered_start: date
    covered_end: date
    normalization_version: str = Field(min_length=1, max_length=64)
    price_basis: Literal["unadjusted"] = "unadjusted"
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    volume_unit: Literal["share"] = "share"
    # References are public audit identifiers, never credentials or raw responses.
    evidence_refs: tuple[str, ...] = Field(min_length=1)


class CalendarSession(FrozenInput):
    trading_date: date
    close_at: AwareDatetime


class CalendarInput(FrozenInput):
    calendar_id: str = Field(min_length=1, max_length=128)
    evidence_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    venue: str = Field(min_length=1, max_length=16)
    timezone: str = "Asia/Shanghai"
    covered_start: date
    covered_end: date
    as_of: AwareDatetime
    verified: bool = False
    sessions: tuple[CalendarSession, ...]
    evidence_refs: tuple[str, ...] = Field(min_length=1)


class BarInput(FrozenInput):
    trading_date: date
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal
    turnover: Decimal
    completed_at: AwareDatetime
    received_at: AwareDatetime
    source_published_at: AwareDatetime | None = None
    is_complete: bool = True
    raw_hash: str = Field(pattern=r"^[0-9a-f]{64}$")

    @field_validator("open", "high", "low", "close", "volume", "turnover", mode="before")
    @classmethod
    def reject_float(cls, value):
        if isinstance(value, float) or isinstance(value, bool):
            raise ValueError("financial values must be decimal strings or Decimal, never floats")
        return value

    @field_validator("open", "high", "low", "close", "volume", "turnover")
    @classmethod
    def exact_database_decimal(cls, value: Decimal) -> Decimal:
        if not value.is_finite() or abs(value) >= Decimal("1e18"):
            raise ValueError("finite decimal below 10^18 required")
        if value != value.quantize(Decimal("0.0000000001")):
            raise ValueError("more than 10 decimal places would be rounded in storage")
        return value


class ObservationBatch(FrozenInput):
    instrument_id: str = Field(min_length=1, max_length=64)
    data_mode: Literal["real", "fixture"]
    decision_date: date
    cutoff: AwareDatetime
    kind: Literal["formal", "initialization", "backfill", "revision"] = "formal"
    source: SourceEvidence
    calendar: CalendarInput
    bars: tuple[BarInput, ...] = Field(min_length=1, max_length=5000)


@dataclass(frozen=True)
class PreparedObservation:
    batch: ObservationBatch
    result: TrendResult
    calendar_hash: str
    bar_hashes: tuple[str, ...]


@dataclass(frozen=True)
class PublishedObservation:
    observation_id: str
    snapshot_id: str
    status: str
    reused: bool
    kind: str


def source_gate(batch: ObservationBatch) -> None:
    if batch.data_mode == "fixture":
        if not batch.instrument_id.startswith("TEST:") or batch.calendar.venue != "TEST":
            raise PipelineRejected("FIXTURE_IDENTITY_REQUIRED")
    else:
        if batch.instrument_id.startswith("TEST:"):
            raise PipelineRejected("REAL_IDENTITY_REQUIRED")
        source = batch.source
        if not all(
            (
                source.identity_verified,
                source.usage_verified,
                source.units_verified,
                source.completion_verified,
                source_policy.REAL_SOURCE_APPROVALS.get(source.source_id) == source.evidence_hash,
            )
        ):
            raise PipelineRejected("SOURCE_NOT_VERIFIED")
        if (
            source_policy.REAL_CALENDAR_APPROVALS.get(batch.calendar.calendar_id)
            != batch.calendar.evidence_hash
        ):
            raise PipelineRejected("CALENDAR_NOT_APPROVED")


def prepare_batch(batch: ObservationBatch) -> PreparedObservation:
    # frozen models still permit model_copy(update=...) without field validation.
    # Adapters are internal, but this boundary must also validate their copied values.
    try:
        batch = ObservationBatch.model_validate(batch.model_dump())
    except ValidationError:
        raise PipelineRejected("INVALID_BATCH") from None
    source_gate(batch)
    source, calendar = batch.source, batch.calendar
    zone = ZoneInfo(calendar.timezone)
    if not calendar.verified:
        raise PipelineRejected("CALENDAR_UNVERIFIED")
    if source.reviewed_at > batch.cutoff or calendar.as_of > batch.cutoff:
        raise PipelineRejected("EVIDENCE_NOT_YET_AVAILABLE")
    if (
        source.covered_start > batch.bars[0].trading_date
        or source.covered_end < batch.decision_date
    ):
        raise PipelineRejected("SOURCE_COVERAGE_INCOMPLETE")
    if (
        calendar.covered_start > batch.bars[0].trading_date
        or calendar.covered_end < batch.cutoff.astimezone(zone).date()
        or calendar.covered_end < batch.decision_date
    ):
        raise PipelineRejected("CALENDAR_COVERAGE_INCOMPLETE")
    days = [item.trading_date for item in calendar.sessions]
    if days != sorted(set(days)):
        raise PipelineRejected("INVALID_CALENDAR_ORDER")
    closes = {item.trading_date: item.close_at for item in calendar.sessions}
    for item in calendar.sessions:
        if not calendar.covered_start <= item.trading_date <= calendar.covered_end:
            raise PipelineRejected("SESSION_OUTSIDE_COVERAGE")
        if item.close_at.astimezone(zone).date() != item.trading_date:
            raise PipelineRejected("INVALID_SESSION_CLOSE")
    if batch.decision_date not in closes:
        raise PipelineRejected("DECISION_NOT_TRADING_DAY")
    if batch.cutoff < closes[batch.decision_date]:
        raise PipelineRejected("BEFORE_SESSION_CLOSE")
    dates = [bar.trading_date for bar in batch.bars]
    if dates != sorted(set(dates)):
        raise PipelineRejected("UNORDERED_OR_DUPLICATE_INPUT")
    if dates[-1] != batch.decision_date:
        raise PipelineRejected("DECISION_INPUT_MISMATCH")
    expected = [day for day in days if dates[0] <= day <= batch.decision_date]
    if dates != expected:
        raise PipelineRejected("TRADING_DAY_GAP")
    for bar in batch.bars:
        if not bar.is_complete:
            raise PipelineRejected("INCOMPLETE_BAR")
        if bar.completed_at < closes[bar.trading_date]:
            raise PipelineRejected("BEFORE_SESSION_CLOSE")
        if bar.received_at < bar.completed_at:
            raise PipelineRejected("INVALID_RECEIPT_TIME")
        if bar.received_at > batch.cutoff or bar.completed_at > batch.cutoff:
            raise PipelineRejected("FUTURE_INPUT")
        if bar.source_published_at is not None and bar.source_published_at > bar.received_at:
            raise PipelineRejected("INVALID_PUBLICATION_TIME")
        if (
            bar.source_published_at is not None
            and bar.source_published_at < closes[bar.trading_date]
        ):
            raise PipelineRejected("INVALID_PUBLICATION_TIME")
        if not (
            0 < bar.low <= bar.open <= bar.high
            and bar.low <= bar.close <= bar.high
            and bar.volume >= 0
            and bar.turnover >= 0
        ):
            raise PipelineRejected("INVALID_OHLCV")
    eligible = [day for day, close in closes.items() if close <= batch.cutoff]
    if batch.kind in ("formal", "initialization") and batch.decision_date != max(eligible):
        raise PipelineRejected("HISTORICAL_REQUIRES_BACKFILL")
    if batch.kind == "formal" and not (
        closes[batch.decision_date] + timedelta(minutes=30)
        <= batch.cutoff
        <= closes[batch.decision_date] + timedelta(hours=6)
    ):
        raise PipelineRejected("OUTSIDE_FORMAL_WINDOW")
    result = observe_trend(
        [
            DailyClose(b.trading_date, b.close, b.completed_at, b.received_at, b.is_complete)
            for b in batch.bars
        ],
        expected_trading_dates=expected,
        decision_date=batch.decision_date,
        cutoff=batch.cutoff,
        calendar_verified=True,
        market_timezone=calendar.timezone,
        session_close_by_date=closes,
    )
    calendar_hash = digest({"mode": batch.data_mode, **calendar.model_dump(mode="json")})
    hashes = tuple(
        digest(
            {
                "instrument_id": batch.instrument_id,
                "data_mode": batch.data_mode,
                "source_id": source.source_id,
                "evidence_hash": source.evidence_hash,
                "normalization_version": source.normalization_version,
                "currency": source.currency,
                "volume_unit": source.volume_unit,
                "price_basis": source.price_basis,
                "trading_date": bar.trading_date.isoformat(),
                **{
                    key: str(getattr(bar, key).normalize())
                    for key in ("open", "high", "low", "close", "volume", "turnover")
                },
                "completed_at": utc_string(bar.completed_at),
            }
        )
        for bar in batch.bars
    )
    return PreparedObservation(batch, result, calendar_hash, hashes)


def commit_observation(
    session: Session,
    prepared: PreparedObservation,
    *,
    run_id: str,
    attempt: int,
    observed_at: datetime,
) -> PublishedObservation:
    """Caller owns the transaction, run-state lock and commit/rollback boundaries."""
    batch = prepared.batch
    # PreparedObservation is an internal service contract, never a public write API.
    # Recheck authorization at commit, but keep strategy calculation outside the transaction.
    source_gate(batch)
    if observed_at.utcoffset() is None or observed_at < batch.cutoff:
        raise PipelineRejected("INVALID_OBSERVATION_TIME")
    if not run_id or len(run_id) > 64 or attempt < 1:
        raise PipelineRejected("INVALID_RUN_ATTEMPT")
    if batch.kind in ("formal", "initialization") and prepared.result.status == "unavailable":
        # An incomplete attempt must not consume the day's only effective publication slot.
        raise PipelineRejected(prepared.result.reason_code or "INPUT_NOT_READY")
    if batch.kind == "formal":
        close = next(
            item.close_at
            for item in batch.calendar.sessions
            if item.trading_date == batch.decision_date
        )
        if observed_at > close + timedelta(hours=6):
            raise PipelineRejected("OUTSIDE_FORMAL_WINDOW")
    if batch.kind == "initialization":
        local_date = observed_at.astimezone(ZoneInfo(batch.calendar.timezone)).date()
        if batch.calendar.covered_end < local_date or any(
            item.trading_date > batch.decision_date and item.close_at <= observed_at
            for item in batch.calendar.sessions
        ):
            raise PipelineRejected("HISTORICAL_REQUIRES_BACKFILL")
    if batch.data_mode == "fixture":
        database = session.scalar(text("SELECT current_database()"))
        if "test" not in database.lower().split("_"):
            raise PipelineRejected("FIXTURE_TEST_DATABASE_REQUIRED")
    identity = session.scalar(
        select(Instrument).where(Instrument.id == batch.instrument_id).with_for_update()
    )
    if identity is None:
        raise PipelineRejected("INSTRUMENT_NOT_REGISTERED")
    if identity.venue != batch.calendar.venue or identity.timezone != batch.calendar.timezone:
        raise PipelineRejected("INSTRUMENT_CALENDAR_MISMATCH")
    if identity.currency != batch.source.currency:
        raise PipelineRejected("INSTRUMENT_CURRENCY_MISMATCH")
    if batch.data_mode == "real" and identity.verification_status != "verified":
        raise PipelineRejected("IDENTITY_NOT_VERIFIED")

    calendar = batch.calendar
    calendar_values = {
        "id": prepared.calendar_hash,
        "venue": calendar.venue,
        "timezone": calendar.timezone,
        "data_mode": batch.data_mode,
        "covered_start": calendar.covered_start,
        "covered_end": calendar.covered_end,
        "as_of": calendar.as_of,
        "verified": calendar.verified,
        "sessions": [item.model_dump(mode="json") for item in calendar.sessions],
        "evidence": calendar.model_dump(mode="json", exclude={"sessions"}),
    }
    session.execute(insert(CalendarSnapshot).values(**calendar_values).on_conflict_do_nothing())
    session.execute(
        insert(StrategyVersion)
        .values(
            id=STRATEGY_ID,
            code_hash=STRATEGY_CODE_HASH,
            parameters=STRATEGY_PARAMETERS,
            output_type="trend_observation",
        )
        .on_conflict_do_nothing()
    )
    version = session.get(StrategyVersion, STRATEGY_ID)
    if version.code_hash != STRATEGY_CODE_HASH or version.parameters != STRATEGY_PARAMETERS:
        raise PipelineRejected("STRATEGY_VERSION_MISMATCH")
    bar_ids = []
    for bar, bar_hash in zip(batch.bars, prepared.bar_hashes, strict=True):
        bar_id = digest({"instrument": batch.instrument_id, "bar": bar_hash})
        existing = session.get(BarRevision, bar_id)
        if existing is not None:
            if existing.received_at > batch.cutoff:
                raise PipelineRejected("REVISION_NOT_YET_KNOWN")
        else:
            prior = session.scalar(
                select(BarRevision)
                .where(
                    BarRevision.instrument_id == batch.instrument_id,
                    BarRevision.trading_date == bar.trading_date,
                )
                .order_by(BarRevision.received_at.desc(), BarRevision.id.desc())
                .limit(1)
            )
            session.add(
                BarRevision(
                    id=bar_id,
                    instrument_id=batch.instrument_id,
                    data_mode=batch.data_mode,
                    **bar.model_dump(exclude={"is_complete"}),
                    content_hash=bar_hash,
                    source_id=batch.source.source_id,
                    source_evidence=batch.source.model_dump(mode="json"),
                    normalization_version=batch.source.normalization_version,
                    price_basis=batch.source.price_basis,
                    currency=batch.source.currency,
                    volume_unit=batch.source.volume_unit,
                    revises_id=prior.id if prior else None,
                )
            )
            session.flush()
        bar_ids.append(bar_id)
    input_hash = digest(
        {
            "bars": bar_ids,
            "calendar": prepared.calendar_hash,
            "strategy": STRATEGY_ID,
            "strategy_code": STRATEGY_CODE_HASH,
            "decision_date": batch.decision_date.isoformat(),
        }
    )
    effective = session.scalar(
        select(Observation).where(
            Observation.instrument_id == batch.instrument_id,
            Observation.strategy_version_id == STRATEGY_ID,
            Observation.decision_date == batch.decision_date,
            Observation.kind.in_(("formal", "initialization")),
        )
    )
    if effective is not None and effective.input_hash == input_hash:
        return PublishedObservation(
            effective.id, effective.snapshot_id, effective.status, True, effective.kind
        )
    kind = "revision" if effective is not None else batch.kind
    observation_id = digest(
        {
            "input_hash": input_hash,
            "instrument": batch.instrument_id,
            "kind": kind,
        }
    )
    existing_observation = session.get(Observation, observation_id)
    if existing_observation is not None:
        return PublishedObservation(
            existing_observation.id,
            existing_observation.snapshot_id,
            existing_observation.status,
            True,
            existing_observation.kind,
        )
    snapshot_id = digest({"input_hash": input_hash, "cutoff": utc_string(batch.cutoff)})
    if session.get(DataSnapshot, snapshot_id) is None:
        session.add(
            DataSnapshot(
                id=snapshot_id,
                instrument_id=batch.instrument_id,
                calendar_id=prepared.calendar_hash,
                data_mode=batch.data_mode,
                decision_date=batch.decision_date,
                cutoff=batch.cutoff,
                input_hash=input_hash,
                quality={
                    "status": "valid",
                    "sample_count": len(bar_ids),
                    "price_basis": "unadjusted",
                },
            )
        )
        session.flush()
        session.add_all(
            [
                SnapshotBar(snapshot_id=snapshot_id, position=i, bar_id=bar_id)
                for i, bar_id in enumerate(bar_ids)
            ]
        )
        # Publication seals membership in PostgreSQL. Flush members before inserting
        # the observation; no direct ORM dependency otherwise orders these two tables.
        session.flush()
    result = prepared.result
    session.add(
        Observation(
            id=observation_id,
            instrument_id=batch.instrument_id,
            strategy_version_id=STRATEGY_ID,
            snapshot_id=snapshot_id,
            input_hash=input_hash,
            decision_date=batch.decision_date,
            observed_at=observed_at,
            kind=kind,
            status=result.status,
            reason_code=result.reason_code,
            ma5=result.ma5,
            ma20=result.ma20,
            run_id=run_id,
            attempt=attempt,
            revises_id=effective.id if effective else None,
        )
    )
    session.flush()
    return PublishedObservation(observation_id, snapshot_id, result.status, False, kind)
