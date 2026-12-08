"""Fund cash source schedule; unfinished attempts durably block automatic retries."""

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from typing import Annotated, Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    model_validator,
)

from laicai.market.fund_cash_sources import INSTRUMENT_ID

SCHEDULE_KEY = "fund_cash_refresh.v1.schedule"
RESULT_KEY = "fund_cash_refresh.v1.result"
RECEIPT_KEY = "fund_cash_refresh.v1.receipt"
KEYS = (SCHEDULE_KEY, RESULT_KEY, RECEIPT_KEY)
MAX_FAILURES = 6
PENDING_SECONDS = 90
DAILY_CHECK_TIME = time(16, 5, tzinfo=UTC)
OUTCOMES = ("in_progress", "published", "unchanged", "failed")
REASONS = (
    "FUND_CASH_REFRESH_IN_PROGRESS",
    "FUND_CASH_REFRESH_PUBLISHED",
    "FUND_CASH_REFRESH_UNCHANGED",
    "FUND_CASH_REFRESH_SOURCE_REJECTED",
    "FUND_CASH_REFRESH_ACCESS_WITHDRAWN",
    "FUND_CASH_REFRESH_FAILED",
)
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
HASH = re.compile(r"[0-9a-f]{64}\Z")


class RefreshInvalid(ValueError):
    def __init__(self, code="FUND_CASH_REFRESH_STATE_INVALID"):
        self.code = code
        super().__init__(code)


def utc_time(value):
    if not isinstance(value, datetime) or value.utcoffset() != timedelta(0) or value < EPOCH:
        raise RefreshInvalid("FUND_CASH_REFRESH_CLOCK_INVALID")
    return value


def next_check_at(finished):
    """Strictly next daily 16:05 UTC (Beijing 00:05), including weekends; not a collection SLA."""
    finished = utc_time(finished)
    try:
        candidate = datetime.combine(finished.date(), DAILY_CHECK_TIME)
        return candidate if candidate > finished else candidate + timedelta(days=1)
    except (OverflowError, ValueError):
        raise RefreshInvalid("FUND_CASH_REFRESH_CLOCK_INVALID") from None


def retry_interval(failures):
    if type(failures) is not int or not 1 <= failures <= MAX_FAILURES:
        raise RefreshInvalid()
    return timedelta(minutes=min(15 * 2 ** (failures - 1), 360))


@dataclass(frozen=True)
class RefreshRecord:
    attempt: datetime
    finished: datetime | None
    success: datetime | None
    next_attempt: datetime | None
    failures: int
    outcome: str
    reason: str
    snapshot_id: str | None
    receipt_id: str | None


def validate_record(value):
    try:
        if type(value) is not RefreshRecord:
            raise RefreshInvalid()
        for moment in (value.attempt, value.finished, value.success, value.next_attempt):
            if moment is not None:
                utc_time(moment)
        if (
            value.attempt is None
            or type(value.failures) is not int
            or not 0 <= value.failures <= MAX_FAILURES
            or value.outcome not in OUTCOMES
            or value.reason not in REASONS
            or (value.success is None) != (value.snapshot_id is None)
            or (value.success is None) != (value.receipt_id is None)
            or any(
                item is not None and HASH.fullmatch(item) is None
                for item in (value.snapshot_id, value.receipt_id)
            )
            or (value.finished is not None and value.finished < value.attempt)
        ):
            raise RefreshInvalid()
        if value.outcome in {"published", "unchanged"}:
            if (
                value.finished is None
                or value.success != value.finished
                or value.failures != 0
                or value.snapshot_id is None
                or value.reason != "FUND_CASH_REFRESH_" + value.outcome.upper()
                or value.next_attempt != next_check_at(value.finished)
            ):
                raise RefreshInvalid()
        else:
            if (
                (value.success is not None and value.success > value.attempt)
                or (value.outcome == "in_progress") != (value.finished is None)
                or (value.outcome == "in_progress") != (value.reason == REASONS[0])
            ):
                raise RefreshInvalid()
            if value.outcome == "in_progress":
                if value.next_attempt is not None:
                    raise RefreshInvalid()
            elif (
                value.failures == 0
                or value.reason not in REASONS[3:]
                or value.next_attempt != value.finished + retry_interval(value.failures)
            ):
                raise RefreshInvalid()
        return value
    except (TypeError, ValueError, OverflowError, AttributeError):
        raise RefreshInvalid() from None


def _micros(value):
    if value is None:
        return None
    delta = utc_time(value) - EPOCH
    return (delta.days * 86400 + delta.seconds) * 1_000_000 + delta.microseconds


def _moment(value):
    if value is None:
        return None
    if type(value) is not int or value < 0:
        raise RefreshInvalid()
    return EPOCH + timedelta(microseconds=value)


def _dump(value):
    encoded = json.dumps(value, separators=(",", ":"), allow_nan=False)
    if len(encoded) > 128:
        raise RefreshInvalid()
    return encoded


def encode_record(value):
    value = validate_record(value)
    return {
        SCHEDULE_KEY: _dump(
            [
                1,
                _micros(value.attempt),
                _micros(value.finished),
                _micros(value.next_attempt),
                value.failures,
            ]
        ),
        RESULT_KEY: _dump(
            [
                1,
                _micros(value.success),
                OUTCOMES.index(value.outcome),
                REASONS.index(value.reason),
                value.snapshot_id,
            ]
        ),
        RECEIPT_KEY: _dump([1, value.receipt_id]),
    }


def decode_record(values):
    if type(values) is not dict or set(values) not in (set(), set(KEYS)):
        raise RefreshInvalid()
    if not values:
        return None
    try:
        parts = []
        for key, length in zip(KEYS, (5, 5, 2), strict=True):
            raw = values[key]
            if type(raw) is not str or not 1 <= len(raw) <= 128:
                raise RefreshInvalid()
            part = json.loads(raw)
            if (
                type(part) is not list
                or len(part) != length
                or type(part[0]) is not int
                or part[0] != 1
                or _dump(part) != raw
            ):
                raise RefreshInvalid()
            parts.append(part)
        schedule, result, receipt = parts
        if (
            type(result[2]) is not int
            or not 0 <= result[2] < len(OUTCOMES)
            or type(result[3]) is not int
            or not 0 <= result[3] < len(REASONS)
        ):
            raise RefreshInvalid()
        return validate_record(
            RefreshRecord(
                _moment(schedule[1]),
                _moment(schedule[2]),
                _moment(result[1]),
                _moment(schedule[3]),
                schedule[4],
                OUTCOMES[result[2]],
                REASONS[result[3]],
                result[4],
                receipt[1],
            )
        )
    except (TypeError, ValueError, OverflowError, RecursionError):
        raise RefreshInvalid() from None


def project_record(record, *, checked_at, enabled):
    utc_time(checked_at)
    if type(enabled) is not bool:
        raise RefreshInvalid()
    expires = checked_at + timedelta(seconds=60)
    if record is not None:
        validate_record(record)
        if any(
            moment is not None and moment > checked_at
            for moment in (record.attempt, record.finished, record.success)
        ):
            raise RefreshInvalid()
    if not enabled:
        state = "disabled"
    elif record is None:
        state = "not_recorded"
    elif record.outcome == "in_progress" and checked_at < record.attempt + timedelta(
        seconds=PENDING_SECONDS
    ):
        state = "in_progress"
        expires = min(expires, record.attempt + timedelta(seconds=PENDING_SECONDS))
    elif record.outcome == "in_progress":
        state = "unconfirmed"
    elif checked_at >= record.next_attempt:
        state = "overdue"
    else:
        state = "retry_wait" if record.outcome == "failed" else "scheduled"
    if (
        enabled
        and record is not None
        and record.next_attempt is not None
        and record.next_attempt > checked_at
    ):
        expires = min(expires, record.next_attempt)
    return {
        "contract": "fund-cash-refresh/v1",
        "instrument_id": INSTRUMENT_ID,
        "checked_at": checked_at,
        "expires_at": expires,
        "collection_enabled": enabled,
        "state": state,
        "last_attempt_at": record.attempt if record else None,
        "last_finished_at": record.finished if record else None,
        "last_success_at": record.success if record else None,
        "next_attempt_at": record.next_attempt if record else None,
        "consecutive_failures": record.failures if record else 0,
        "outcome": record.outcome if record else None,
        "reason_code": record.reason if record else None,
        "snapshot_id": record.snapshot_id if record else None,
        "receipt_id": record.receipt_id if record else None,
    }


class RefreshStatus(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)
    contract: Literal["fund-cash-refresh/v1"]
    instrument_id: Literal["XSHG:510300"]
    checked_at: AwareDatetime
    expires_at: AwareDatetime
    collection_enabled: StrictBool
    state: Literal[
        "disabled",
        "not_recorded",
        "in_progress",
        "unconfirmed",
        "scheduled",
        "retry_wait",
        "overdue",
    ]
    last_attempt_at: AwareDatetime | None
    last_finished_at: AwareDatetime | None
    last_success_at: AwareDatetime | None
    next_attempt_at: AwareDatetime | None
    consecutive_failures: StrictInt
    outcome: Literal["in_progress", "published", "unchanged", "failed"] | None
    reason_code: (
        Literal[
            "FUND_CASH_REFRESH_IN_PROGRESS",
            "FUND_CASH_REFRESH_PUBLISHED",
            "FUND_CASH_REFRESH_UNCHANGED",
            "FUND_CASH_REFRESH_SOURCE_REJECTED",
            "FUND_CASH_REFRESH_ACCESS_WITHDRAWN",
            "FUND_CASH_REFRESH_FAILED",
        ]
        | None
    )
    snapshot_id: str | None
    receipt_id: str | None

    @model_validator(mode="after")
    def coherent(self):
        record = (
            None
            if self.last_attempt_at is None
            else RefreshRecord(
                self.last_attempt_at,
                self.last_finished_at,
                self.last_success_at,
                self.next_attempt_at,
                self.consecutive_failures,
                self.outcome,
                self.reason_code,
                self.snapshot_id,
                self.receipt_id,
            )
        )
        if self.model_dump() != project_record(
            record, checked_at=self.checked_at, enabled=self.collection_enabled
        ):
            raise ValueError("FUND_CASH_REFRESH_STATE_INVALID")
        return self


def _status_time(value):
    if type(value) is str:
        if (
            re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|\+00:00)", value)
            is None
        ):
            raise RefreshInvalid()
        value = datetime.fromisoformat(value)
    if type(value) is not datetime:
        raise RefreshInvalid()
    return utc_time(value)


StatusTime = Annotated[datetime, BeforeValidator(_status_time)]
AttemptId = Annotated[
    str, Field(strict=True, pattern=r"^[0-9a-f]{32}$", min_length=32, max_length=32)
]
StatusHash = Annotated[
    str, Field(strict=True, pattern=r"^[0-9a-f]{64}$", min_length=64, max_length=64)
]


class _ClosedStatus(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        strict=True,
        revalidate_instances="always",
        hide_input_in_errors=True,
    )

    @model_validator(mode="before")
    @classmethod
    def raw_instance(cls, value):
        if isinstance(value, BaseModel):
            return {**value.__dict__, **(value.__pydantic_extra__ or {})}
        return value


class RecoveryStatus(_ClosedStatus):
    """Registered intent and consumption facts, never present OS/Worker readiness."""

    contract: Literal["fund-cash-recovery-status/v1"]
    state: Literal["scheduled", "due", "consumed"]
    request_id: AttemptId
    original_attempt_id: AttemptId
    original_attempt_at: StatusTime
    approved_at: StatusTime
    next_attempt_at: StatusTime
    consumed_at: StatusTime | None
    new_attempt_id: AttemptId | None

    @model_validator(mode="after")
    def coherent(self):
        if (
            self.original_attempt_at > self.approved_at
            or self.next_attempt_at != next_check_at(self.approved_at)
            or (
                self.state != "consumed"
                and (self.consumed_at is not None or self.new_attempt_id is not None)
            )
            or (
                self.state == "consumed"
                and (
                    self.consumed_at is None
                    or self.consumed_at < self.next_attempt_at
                    or self.new_attempt_id is None
                    or self.new_attempt_id == self.original_attempt_id
                )
            )
        ):
            raise RefreshInvalid()
        return self


def _v2_fields(record, *, checked_at, enabled, current_attempt_id, recovery):
    base = project_record(record, checked_at=checked_at, enabled=enabled)
    expires = base["expires_at"]
    if (
        recovery is not None
        and recovery.state != "consumed"
        and recovery.next_attempt_at > checked_at
    ):
        expires = min(expires, recovery.next_attempt_at)
    return {
        **base,
        "contract": "fund-cash-refresh/v2",
        "expires_at": expires,
        "current_attempt_id": current_attempt_id,
        "recovery": None if recovery is None else recovery.model_dump(),
    }


class RefreshStatusV2(_ClosedStatus):
    contract: Literal["fund-cash-refresh/v2"]
    instrument_id: Literal["XSHG:510300"]
    checked_at: StatusTime
    expires_at: StatusTime
    collection_enabled: StrictBool
    state: Literal[
        "disabled",
        "not_recorded",
        "in_progress",
        "unconfirmed",
        "scheduled",
        "retry_wait",
        "overdue",
    ]
    last_attempt_at: StatusTime | None
    last_finished_at: StatusTime | None
    last_success_at: StatusTime | None
    next_attempt_at: StatusTime | None
    consecutive_failures: StrictInt
    outcome: Literal["in_progress", "published", "unchanged", "failed"] | None
    reason_code: (
        Literal[
            "FUND_CASH_REFRESH_IN_PROGRESS",
            "FUND_CASH_REFRESH_PUBLISHED",
            "FUND_CASH_REFRESH_UNCHANGED",
            "FUND_CASH_REFRESH_SOURCE_REJECTED",
            "FUND_CASH_REFRESH_ACCESS_WITHDRAWN",
            "FUND_CASH_REFRESH_FAILED",
        ]
        | None
    )
    snapshot_id: StatusHash | None
    receipt_id: StatusHash | None
    current_attempt_id: AttemptId | None
    recovery: RecoveryStatus | None

    @model_validator(mode="after")
    def coherent(self):
        record = (
            None
            if self.last_attempt_at is None
            else RefreshRecord(
                self.last_attempt_at,
                self.last_finished_at,
                self.last_success_at,
                self.next_attempt_at,
                self.consecutive_failures,
                self.outcome,
                self.reason_code,
                self.snapshot_id,
                self.receipt_id,
            )
        )
        if self.current_attempt_id is not None and record is None:
            raise RefreshInvalid()
        intent = self.recovery
        if intent is not None:
            if (
                self.current_attempt_id is None
                or record is None
                or intent.approved_at > self.checked_at
            ):
                raise RefreshInvalid()
            if intent.state != "consumed":
                expected = "scheduled" if self.checked_at < intent.next_attempt_at else "due"
                if (
                    intent.state != expected
                    or self.current_attempt_id != intent.original_attempt_id
                    or record.attempt != intent.original_attempt_at
                    or record.outcome != "in_progress"
                ):
                    raise RefreshInvalid()
            elif (
                intent.consumed_at > self.checked_at
                or record.attempt < intent.consumed_at
                or (
                    record.attempt == intent.consumed_at
                    and self.current_attempt_id != intent.new_attempt_id
                )
                or (
                    record.attempt > intent.consumed_at
                    and self.current_attempt_id
                    in {intent.original_attempt_id, intent.new_attempt_id}
                )
            ):
                raise RefreshInvalid()
        if self.model_dump() != _v2_fields(
            record,
            checked_at=self.checked_at,
            enabled=self.collection_enabled,
            current_attempt_id=self.current_attempt_id,
            recovery=intent,
        ):
            raise RefreshInvalid()
        return self


def project_status_v2(record, *, checked_at, enabled, current_started, last_request):
    """Pure composition of re-admitted events; never proof of current guard readiness."""
    # The recovery event contract uses the original refresh key encoder. Import
    # locally to keep that pure dependency acyclic without importing the store.
    from laicai.market import fund_cash_recovery_contract as recovery

    try:
        project_record(record, checked_at=checked_at, enabled=enabled)
        current = (
            None if current_started is None else recovery.Started.model_validate(current_started)
        )
        if current is not None and (
            record is None
            or recovery._moment(current.attempt_at) != record.attempt
            or (
                record.outcome == "in_progress"
                and current.original_pending_digest != recovery.pending_digest(record)
            )
        ):
            raise RefreshInvalid()
        intent = None
        if last_request is not None:
            if set(vars(last_request)) != {"rearm", "consumed", "new_started", "original_started"}:
                raise RefreshInvalid()
            original = recovery.Started.model_validate(last_request.original_started)
            permit = recovery.validate_rearm(original, last_request.rearm)
            if last_request.consumed is None:
                if last_request.new_started is not None or current != original:
                    raise RefreshInvalid()
                consumed = None
            else:
                consumed = recovery.validate_consumed(
                    original, permit, last_request.consumed, last_request.new_started
                )
                replacement = recovery.Started.model_validate(last_request.new_started)
                if current is None or (
                    (current.database_name, current.database_oid)
                    != (original.database_name, original.database_oid)
                    or (
                        recovery._moment(current.attempt_at)
                        == recovery._moment(replacement.attempt_at)
                        and current != replacement
                    )
                ):
                    raise RefreshInvalid()
            intent = RecoveryStatus(
                contract="fund-cash-recovery-status/v1",
                state="consumed"
                if consumed is not None
                else "scheduled"
                if checked_at < recovery._moment(permit.next_attempt_at)
                else "due",
                request_id=permit.request_id,
                original_attempt_id=original.attempt_id,
                original_attempt_at=recovery._moment(original.attempt_at),
                approved_at=recovery._moment(permit.approved_at),
                next_attempt_at=recovery._moment(permit.next_attempt_at),
                consumed_at=None if consumed is None else recovery._moment(consumed.consumed_at),
                new_attempt_id=None if consumed is None else consumed.new_attempt_id,
            )
        return RefreshStatusV2.model_validate(
            _v2_fields(
                record,
                checked_at=checked_at,
                enabled=enabled,
                current_attempt_id=None if current is None else current.attempt_id,
                recovery=intent,
            )
        ).model_dump()
    except (ValueError, TypeError, OverflowError, AttributeError, KeyError, RecursionError):
        raise RefreshInvalid() from None
