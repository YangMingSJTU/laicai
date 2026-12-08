"""Closed guard observations, not attacker identification or HTTP-delivery proof.

No arbitrary request content, exceptions, headers, URLs, IPs or persistence belong
in these contracts. UTC normalization is application precision, not a source clock.
"""

import hashlib
import json
import re
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StrictInt,
    field_serializer,
    model_validator,
)

MAX_SAFE = 2**53 - 1
EVENT_CONTRACT = "platform-security-audit-event/v1"
RECORD_CONTRACT = "platform-security-audit-record/v1"
_UTC_TEXT = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]{1,6})?(?:Z|\+00:00)\Z"
)
_HASH = re.compile(r"[0-9a-f]{64}\Z")


class SecurityAuditRejected(ValueError):
    def __init__(self):
        self.code = "SECURITY_AUDIT_INVALID"
        super().__init__(self.code)


def utc_clock(value) -> datetime:
    """Admit exact UTC datetimes or explicit ISO UTC text, never dates/epochs."""
    try:
        if type(value) is str:
            if _UTC_TEXT.fullmatch(value) is None:
                raise ValueError
            value = datetime.fromisoformat(value)
        if type(value) is not datetime or value.utcoffset() != timedelta(0):
            raise ValueError
        return value.astimezone(UTC)
    except (ValueError, TypeError, OverflowError):
        raise SecurityAuditRejected() from None


def utc_text(value) -> str:
    """Canonical application UTC spelling: +00:00, zero or six fraction digits."""
    return utc_clock(value).isoformat()


Hash = Annotated[str, Field(strict=True, min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$")]
Occurrence = Annotated[
    str, Field(strict=True, min_length=32, max_length=32, pattern=r"^[0-9a-f]{32}$")
]
Moment = Annotated[datetime, BeforeValidator(utc_clock)]
Reason = Literal["WRITE_HOST_REJECTED", "CROSS_SITE_WRITE_REJECTED", "WRITE_ORIGIN_REJECTED"]


class _Frozen(BaseModel):
    model_config = ConfigDict(
        strict=True,
        frozen=True,
        extra="forbid",
        revalidate_instances="always",
        validate_default=True,
        hide_input_in_errors=True,
    )

    @model_validator(mode="before")
    @classmethod
    def admit_instance(cls, value):
        if isinstance(value, BaseModel):
            # model_copy/construct may bypass validation or hide unknown keys
            # from model_dump; re-admit the actual attributes instead.
            return {**value.__dict__, **(value.__pydantic_extra__ or {})}
        return value


class Event(_Frozen):
    contract: Literal["platform-security-audit-event/v1"]
    occurrence_id: Occurrence
    actor: Literal["unidentified_request"]
    action: Literal["write_rejected"]
    object_kind: Literal["local_write_boundary"]
    object_id: None
    before_version: None
    after_version: None
    reason: Reason
    occurred_at: Moment

    @field_serializer("occurred_at", when_used="json")
    def serialize_clock(self, value):
        return utc_text(value)


class Record(_Frozen):
    contract: Literal["platform-security-audit-record/v1"]
    id: Hash
    ordinal: Annotated[StrictInt, Field(ge=1, le=MAX_SAFE)]
    previous_id: Hash | None
    event: Event
    recorded_at: Moment

    @field_serializer("recorded_at", when_used="json")
    def serialize_clock(self, value):
        return utc_text(value)

    @model_validator(mode="after")
    def admit_identity(self):
        if self.id != record_id(self.ordinal, self.previous_id, self.event, self.recorded_at):
            raise SecurityAuditRejected()
        return self


def _json_value(value):
    if isinstance(value, Event):
        return Event.model_validate(value).model_dump(mode="json")
    if isinstance(value, Record):
        return Record.model_validate(value).model_dump(mode="json")
    if type(value) is datetime:
        return utc_text(value)
    if value is None or type(value) in (str, bool):
        return value
    if type(value) is int and -MAX_SAFE <= value <= MAX_SAFE:
        return value
    if type(value) in (list, tuple):
        return [_json_value(item) for item in value]
    if type(value) is dict and all(type(key) is str for key in value):
        return {key: _json_value(item) for key, item in value.items()}
    raise SecurityAuditRejected()


def canonical(value) -> str:
    """Canonical closed JSON tree/model; floats and arbitrary objects are rejected."""
    try:
        result = json.dumps(
            _json_value(value),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
        result.encode("utf-8")
        return result
    except (ValueError, TypeError, OverflowError, RecursionError):
        raise SecurityAuditRejected() from None


def digest(value) -> str:
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def record_id(ordinal, previous_id, event, recorded_at) -> str:
    """Bind sequence, predecessor, admitted event and registration, excluding id."""
    if (
        type(ordinal) is not int
        or not 1 <= ordinal <= MAX_SAFE
        or (ordinal == 1) != (previous_id is None)
        or (
            previous_id is not None
            and (type(previous_id) is not str or _HASH.fullmatch(previous_id) is None)
        )
    ):
        raise SecurityAuditRejected()
    event = Event.model_validate(event)
    recorded_at = utc_clock(recorded_at)
    if recorded_at < event.occurred_at:
        raise SecurityAuditRejected()
    return digest(
        {
            "contract": RECORD_CONTRACT,
            "ordinal": ordinal,
            "previous_id": previous_id,
            "event": event.model_dump(mode="json"),
            "recorded_at": utc_text(recorded_at),
        }
    )
