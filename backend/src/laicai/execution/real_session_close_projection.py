"""Pure, unapproved close-time candidate; no provider, clock, IO or approval.

Original rows are supplied as complete closed mappings by a future independently
admitted read adapter. Hash consistency does not authenticate those mappings.
No opens/status/payment/upstream response bytes are invented by this contract.
"""

import json
import re
from datetime import UTC, date, datetime, time
from decimal import Context, Decimal, localcontext
from typing import Annotated, Literal, get_origin
from zoneinfo import ZoneInfo

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from laicai.market import baostock_review
from laicai.market.exchange_schedule_contract import scheduled_dates
from laicai.research.pipeline import BarInput, digest, utc_string

CONTRACT = "real-session-close-projection/v1"
POLICY = "baostock-510300-2026-close1730-candidate/v1"
MAX_BYTES = 16 * 1024 * 1024
_ZONE = ZoneInfo("Asia/Shanghai")
_ISO = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]{1,6})?(?:Z|[+-][0-9]{2}:[0-9]{2})\Z",
    re.ASCII,
)
Hash = Annotated[str, StringConstraints(pattern=r"\A[0-9a-f]{64}\z", strict=True)]
Text = Annotated[str, StringConstraints(min_length=1, max_length=2048, strict=True)]


class ProjectionRejected(ValueError):
    def __init__(self):
        self.code = "REAL_SESSION_CLOSE_PROJECTION_INVALID"
        super().__init__(self.code)


def _clock(value):
    if type(value) is str:
        if not _ISO.fullmatch(value):
            raise ValueError("aware original timestamp required")
        value = datetime.fromisoformat(value)
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("aware original timestamp required")
    return value


Clock = Annotated[datetime, BeforeValidator(_clock)]


class Closed(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    @model_validator(mode="before")
    @classmethod
    def complete(cls, value):
        if type(value) is not dict or set(value) != set(cls.model_fields):
            raise ValueError("complete closed fields required")
        value = dict(value)
        for name, field in cls.model_fields.items():
            if field.annotation == Literal[True] and type(value[name]) is not bool:
                raise ValueError("boolean evidence flag required")
            if field.annotation is date:
                item = value[name]
                if type(item) is str and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", item):
                    item = date.fromisoformat(item)
                if type(item) is not date:
                    raise ValueError("exact original date required")
                value[name] = item
            if get_origin(field.annotation) is tuple:
                if type(value[name]) not in (list, tuple):
                    raise ValueError("ordered array required")
                value[name] = tuple(value[name])
        return value


class Subject(Closed):
    id: Literal["XSHG:510300"]
    venue: Literal["XSHG"]
    currency: Literal["CNY"]
    timezone: Literal["Asia/Shanghai"]
    data_mode: Literal["real"]


class SourceStrategy(Closed):
    id: Annotated[str, StringConstraints(min_length=1, max_length=128, strict=True)]
    code_hash: Hash


class SourceEvidence(Closed):
    source_id: Literal["baostock-etf-daily-v1"]
    evidence_hash: Hash
    identity_verified: Literal[True]
    usage_verified: Literal[True]
    units_verified: Literal[True]
    completion_verified: Literal[True]
    reviewed_at: Clock
    covered_start: date
    covered_end: date
    normalization_version: Literal["baostock-etf-daily/v1"]
    price_basis: Literal["unadjusted"]
    currency: Literal["CNY"]
    volume_unit: Literal["share"]
    evidence_refs: tuple[Text, ...] = Field(min_length=1, max_length=128)


class OriginalBar(Closed):
    id: Hash
    instrument_id: Literal["XSHG:510300"]
    data_mode: Literal["real"]
    trading_date: date
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal
    turnover: Decimal
    source_id: Literal["baostock-etf-daily-v1"]
    source_evidence: SourceEvidence
    normalization_version: Literal["baostock-etf-daily/v1"]
    price_basis: Literal["unadjusted"]
    currency: Literal["CNY"]
    volume_unit: Literal["share"]
    raw_hash: Hash
    content_hash: Hash
    received_at: Clock
    completed_at: Clock
    source_published_at: None
    revises_id: Hash | None

    @field_validator("open", "high", "low", "close", "volume", "turnover", mode="before")
    @classmethod
    def no_numeric_coercion(cls, value):
        if type(value) not in (str, Decimal):
            raise ValueError("exact decimal string required")
        return Decimal(value)

    @field_validator("open", "high", "low", "close", "volume", "turnover")
    @classmethod
    def exact_numeric(cls, value):
        return BarInput.exact_database_decimal(value)


class CalendarSession(Closed):
    trading_date: date
    close_at: Clock


class CalendarEvidence(Closed):
    calendar_id: Literal["baostock-xshg-2026"]
    evidence_hash: Hash
    venue: Literal["XSHG"]
    timezone: Literal["Asia/Shanghai"]
    covered_start: date
    covered_end: date
    as_of: Clock
    verified: Literal[True]
    evidence_refs: tuple[Text, ...] = Field(min_length=1, max_length=128)


class SealedCalendar(Closed):
    id: Hash
    venue: Literal["XSHG"]
    timezone: Literal["Asia/Shanghai"]
    data_mode: Literal["real"]
    covered_start: date
    covered_end: date
    as_of: Clock
    verified: Literal[True]
    sessions: tuple[CalendarSession, ...] = Field(min_length=1, max_length=10000)
    evidence: CalendarEvidence


class Quality(Closed):
    status: Literal["valid"]
    sample_count: int = Field(ge=1, le=5000)
    price_basis: Literal["unadjusted"]


class Snapshot(Closed):
    id: Hash
    instrument_id: Literal["XSHG:510300"]
    calendar_id: Hash
    data_mode: Literal["real"]
    decision_date: date
    cutoff: Clock
    input_hash: Hash
    quality: Quality


class ProjectedRow(Closed):
    position: int = Field(ge=0, le=4999)
    bar: OriginalBar
    receipt_binding_hash: Hash
    session_close_at: Clock
    source_completed_at: Clock
    available_at: Clock
    recorded_at: Clock


class Projection(Closed):
    contract: Literal["real-session-close-projection/v1"]
    purpose: Literal["candidate_only"]
    policy: Literal["baostock-510300-2026-close1730-candidate/v1"]
    subject: Subject
    source_strategy: SourceStrategy
    snapshot: Snapshot
    calendar: SealedCalendar
    rows: tuple[ProjectedRow, ...] = Field(min_length=1, max_length=5000)
    raw_response_state: Literal["not_included"]

    @model_validator(mode="after")
    def exact_originals(self):
        _check(self)
        return self


def _plain(value, depth=0):
    if depth > 32:
        raise ProjectionRejected()
    if isinstance(value, BaseModel):
        # model_dump would silently discard model_copy(update=...) extra fields.
        data = dict(vars(value))
        extra = value.__pydantic_extra__
        if extra:
            if data.keys() & extra.keys():
                raise ProjectionRejected()
            data.update(extra)
        return _plain(data, depth + 1)
    if type(value) is dict:
        if any(type(key) is not str for key in value):
            raise ProjectionRejected()
        return {key: _plain(item, depth + 1) for key, item in value.items()}
    if type(value) in (tuple, list):
        return [_plain(item, depth + 1) for item in value]
    if isinstance(value, datetime):
        return _clock(value).isoformat()
    if type(value) is date:
        return value.isoformat()
    if type(value) is Decimal:
        if not value.is_finite():
            raise ProjectionRejected()
        return str(value)
    if value is None or type(value) in (str, int, bool):
        return value
    raise ProjectionRejected()


def _bytes(value):
    raw = json.dumps(
        _plain(value), sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
    ).encode()
    if len(raw) > MAX_BYTES:
        raise ProjectionRejected()
    return raw


def _admit(model, value):
    with localcontext(Context(prec=40)):
        return model.model_validate_json(_bytes(value))


def original_bar_content_hash(bar):
    """The pipeline's existing normalization hash, never a fabricated raw response."""
    return digest(
        {
            "instrument_id": bar.instrument_id,
            "data_mode": bar.data_mode,
            "source_id": bar.source_id,
            "evidence_hash": bar.source_evidence.evidence_hash,
            "normalization_version": bar.normalization_version,
            "currency": bar.currency,
            "volume_unit": bar.volume_unit,
            "price_basis": bar.price_basis,
            "trading_date": bar.trading_date.isoformat(),
            **{
                key: str(getattr(bar, key).normalize())
                for key in ("open", "high", "low", "close", "volume", "turnover")
            },
            "completed_at": utc_string(bar.completed_at),
        }
    )


def _check(value):
    calendar, snapshot = value.calendar, value.snapshot
    evidence = calendar.evidence
    if (
        any(
            getattr(calendar, key) != getattr(evidence, key)
            for key in ("venue", "timezone", "covered_start", "covered_end", "as_of", "verified")
        )
        or evidence.evidence_hash != baostock_review.CALENDAR_EVIDENCE_HASH
    ):
        raise ValueError("calendar original evidence mismatch")
    if (calendar.covered_start, calendar.covered_end) != (date(2026, 1, 1), date(2026, 12, 31)):
        raise ValueError("only reviewed annual coverage supported")
    if tuple(item.trading_date for item in calendar.sessions) != scheduled_dates():
        raise ValueError("complete reviewed calendar required")
    for item in calendar.sessions:
        expected = datetime.combine(item.trading_date, time(15), _ZONE)
        if item.close_at != expected:
            raise ValueError("original calendar close mismatch")
    calendar_payload = {
        **evidence.model_dump(mode="json"),
        "sessions": [item.model_dump(mode="json") for item in calendar.sessions],
    }
    if calendar.id != digest({"mode": "real", **calendar_payload}):
        raise ValueError("calendar seal mismatch")
    if (
        not calendar.as_of <= snapshot.cutoff
        or not calendar.covered_start
        <= calendar.as_of.astimezone(_ZONE).date()
        <= calendar.covered_end
        or not calendar.covered_start
        <= snapshot.cutoff.astimezone(_ZONE).date()
        <= calendar.covered_end
        or snapshot.calendar_id != calendar.id
    ):
        raise ValueError("calendar receipt or identity mismatch")
    if snapshot.quality.sample_count != len(value.rows):
        raise ValueError("snapshot member count mismatch")
    dates = tuple(row.bar.trading_date for row in value.rows)
    expected_days = tuple(
        day for day in scheduled_dates() if dates[0] <= day <= snapshot.decision_date
    )
    if dates != expected_days or dates[-1] != snapshot.decision_date:
        raise ValueError("complete ordered membership required")
    closes = {item.trading_date: item.close_at for item in calendar.sessions}
    identifiers = []
    for position, row in enumerate(value.rows):
        bar = row.bar
        expected_completed = datetime.combine(bar.trading_date, time(17, 30), _ZONE)
        if (
            row.position != position
            or bar.source_evidence.evidence_hash != baostock_review.SOURCE_EVIDENCE_HASH
            or not bar.source_evidence.reviewed_at <= snapshot.cutoff
            or not bar.received_at <= snapshot.cutoff
            or not bar.source_evidence.covered_start
            <= bar.trading_date
            <= bar.source_evidence.covered_end
            or not 0 < bar.low <= bar.open <= bar.high
            or not bar.low <= bar.close <= bar.high
            or bar.volume < 0
            or bar.turnover < 0
            or bar.completed_at != expected_completed
            or bar.content_hash != original_bar_content_hash(bar)
            or bar.id != digest({"instrument": bar.instrument_id, "bar": bar.content_hash})
            or bar.revises_id == bar.id
            or row.receipt_binding_hash != digest(bar.model_dump(mode="json"))
            or row.session_close_at != closes[bar.trading_date]
            or row.source_completed_at != bar.completed_at
            or row.available_at != bar.received_at
            or row.recorded_at != bar.received_at
            or not row.session_close_at
            <= row.source_completed_at
            <= row.available_at
            <= row.recorded_at
            <= snapshot.cutoff
        ):
            raise ValueError("original row, receipt or projected time mismatch")
        identifiers.append(bar.id)
    input_hash = digest(
        {
            "bars": identifiers,
            "calendar": calendar.id,
            "strategy": value.source_strategy.id,
            "strategy_code": value.source_strategy.code_hash,
            "decision_date": snapshot.decision_date.isoformat(),
        }
    )
    if (
        len(set(identifiers)) != len(identifiers)
        or snapshot.input_hash != input_hash
        or (
            snapshot.id != digest({"input_hash": input_hash, "cutoff": utc_string(snapshot.cutoff)})
        )
    ):
        raise ValueError("snapshot original seal mismatch")


def admit_projection(value) -> Projection:
    """Validate intrinsic consistency only; this is never source authentication."""
    try:
        return _admit(Projection, value)
    except (ValueError, TypeError, ArithmeticError, KeyError, AttributeError, RecursionError):
        raise ProjectionRejected() from None


def build_projection(
    snapshot, ordered_bars, sealed_calendar, *, subject, source_strategy
) -> Projection:
    """Build from exact original snapshot, ordered (position, bar) tuples and calendar."""
    try:
        with localcontext(Context(prec=40)):
            original = _admit(Snapshot, snapshot)
            calendar = _admit(SealedCalendar, sealed_calendar)
            if type(ordered_bars) not in (list, tuple) or not 1 <= len(ordered_bars) <= 5000:
                raise ProjectionRejected()
            closes = {item.trading_date: item.close_at for item in calendar.sessions}
            rows = []
            for expected, member in enumerate(ordered_bars):
                if type(member) not in (list, tuple) or len(member) != 2:
                    raise ProjectionRejected()
                position, supplied = member
                if type(position) is not int or position != expected:
                    raise ProjectionRejected()
                bar = _admit(OriginalBar, supplied)
                rows.append(
                    {
                        "position": position,
                        "bar": bar,
                        "receipt_binding_hash": digest(bar.model_dump(mode="json")),
                        "session_close_at": closes[bar.trading_date].astimezone(UTC),
                        "source_completed_at": bar.completed_at.astimezone(UTC),
                        "available_at": bar.received_at.astimezone(UTC),
                        "recorded_at": bar.received_at.astimezone(UTC),
                    }
                )
            return admit_projection(
                {
                    "contract": CONTRACT,
                    "purpose": "candidate_only",
                    "policy": POLICY,
                    "subject": subject,
                    "source_strategy": source_strategy,
                    "snapshot": original,
                    "calendar": calendar,
                    "rows": rows,
                    "raw_response_state": "not_included",
                }
            )
    except (ValueError, TypeError, ArithmeticError, KeyError, AttributeError, RecursionError):
        raise ProjectionRejected() from None


def canonical_bytes(value) -> bytes:
    return _bytes(admit_projection(value).model_dump(mode="json"))


def projection_id(value) -> str:
    return digest(json.loads(canonical_bytes(value)))


def validate_projection(
    value, *, snapshot, ordered_bars, sealed_calendar, subject, source_strategy
) -> Projection:
    """Rebuild against separately supplied originals; never look up or trust latest."""
    received = admit_projection(value)
    expected = build_projection(
        snapshot, ordered_bars, sealed_calendar, subject=subject, source_strategy=source_strategy
    )
    if canonical_bytes(received) != canonical_bytes(expected):
        raise ProjectionRejected()
    return received


def decode_projection(raw: bytes) -> Projection:
    def closed_pairs(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ProjectionRejected()
            result[key] = value
        return result

    try:
        if type(raw) is not bytes or not 0 < len(raw) <= MAX_BYTES:
            raise ProjectionRejected()
        value = json.loads(
            raw,
            object_pairs_hook=closed_pairs,
            parse_constant=lambda _: (_ for _ in ()).throw(ProjectionRejected()),
        )
        return admit_projection(value)
    except (ValueError, TypeError, UnicodeError, RecursionError):
        raise ProjectionRejected() from None
