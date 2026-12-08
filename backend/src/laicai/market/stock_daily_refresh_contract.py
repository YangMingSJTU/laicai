"""Daily display schedule: three bounded keys, independent immutable receipts."""

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, StrictBool, StrictInt, model_validator

from laicai.market.stock_daily_review import INSTRUMENT_ID

SCHEDULE_KEY = "stock_daily_refresh.v1.schedule"
RESULT_KEY = "stock_daily_refresh.v1.result"
RECEIPT_KEY = "stock_daily_refresh.v1.receipt"
KEYS = (SCHEDULE_KEY, RESULT_KEY, RECEIPT_KEY)
MAX_FAILURES = 6
PENDING_SECONDS = 90
DAILY_CHECK_TIME = time(9, 35, tzinfo=UTC)
OUTCOMES = ("in_progress", "published", "unchanged", "failed")
REASONS = (
    "STOCK_DAILY_REFRESH_IN_PROGRESS",
    "STOCK_DAILY_REFRESH_PUBLISHED",
    "STOCK_DAILY_REFRESH_UNCHANGED",
    "STOCK_DAILY_REFRESH_SOURCE_REJECTED",
    "STOCK_DAILY_REFRESH_ACCESS_WITHDRAWN",
    "STOCK_DAILY_REFRESH_FAILED",
)
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
HASH = re.compile(r"[0-9a-f]{64}\Z")


class RefreshInvalid(ValueError):
    def __init__(self, code="STOCK_DAILY_REFRESH_STATE_INVALID"):
        self.code = code
        super().__init__(code)


def utc_time(value):
    if not isinstance(value, datetime) or value.utcoffset() != timedelta(0) or value < EPOCH:
        raise RefreshInvalid("STOCK_DAILY_REFRESH_CLOCK_INVALID")
    return value


def next_check_at(finished):
    """Strictly next daily 09:35 UTC, including weekends; not a collection SLA."""
    finished = utc_time(finished)
    try:
        candidate = datetime.combine(finished.date(), DAILY_CHECK_TIME)
        return candidate if candidate > finished else candidate + timedelta(days=1)
    except (OverflowError, ValueError):
        raise RefreshInvalid("STOCK_DAILY_REFRESH_CLOCK_INVALID") from None


def retry_interval(failures):
    if type(failures) is not int or not 1 <= failures <= MAX_FAILURES:
        raise RefreshInvalid()
    return timedelta(minutes=min(15 * 2 ** (failures - 1), 360))


@dataclass(frozen=True)
class RefreshRecord:
    attempt: datetime
    finished: datetime | None
    success: datetime | None
    next_attempt: datetime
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
            or value.next_attempt is None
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
                or value.reason != "STOCK_DAILY_REFRESH_" + value.outcome.upper()
                or value.next_attempt != next_check_at(value.finished)
            ):
                raise RefreshInvalid()
        elif (
            (value.outcome == "failed" and value.failures == 0)
            or value.next_attempt
            != value.attempt
            + retry_interval(min(value.failures + (value.outcome == "in_progress"), MAX_FAILURES))
            or (value.success is not None and value.success > value.attempt)
            or (value.outcome == "in_progress") != (value.finished is None)
            or (value.outcome == "in_progress") != (value.reason == REASONS[0])
            or (value.outcome == "failed" and value.reason not in REASONS[3:])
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
    elif checked_at >= record.next_attempt:
        state = "overdue"
    elif record.outcome == "in_progress":
        state = "unconfirmed"
    else:
        state = "retry_wait" if record.outcome == "failed" else "scheduled"
    if enabled and record is not None and record.next_attempt > checked_at:
        expires = min(expires, record.next_attempt)
    return {
        "contract": "stock-daily-refresh/v1",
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
    contract: Literal["stock-daily-refresh/v1"]
    instrument_id: Literal["XSHG:600519"]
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
            "STOCK_DAILY_REFRESH_IN_PROGRESS",
            "STOCK_DAILY_REFRESH_PUBLISHED",
            "STOCK_DAILY_REFRESH_UNCHANGED",
            "STOCK_DAILY_REFRESH_SOURCE_REJECTED",
            "STOCK_DAILY_REFRESH_ACCESS_WITHDRAWN",
            "STOCK_DAILY_REFRESH_FAILED",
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
            raise ValueError("STOCK_DAILY_REFRESH_STATE_INVALID")
        return self
