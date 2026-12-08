"""Closed observations of server access decisions, never credential or delivery proof."""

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

from laicai.platform.operation_audit_contract import MAX_SAFE, Actor

_UTC = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:Z|\+00:00)\Z"
)


class SensitiveAccessRejected(ValueError):
    def __init__(self):
        self.code = "SENSITIVE_ACCESS_INVALID"
        super().__init__(self.code)


def require(value):
    if not value:
        raise SensitiveAccessRejected()


def utc_clock(value):
    try:
        if type(value) is str:
            require(_UTC.fullmatch(value) is not None)
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        require(type(value) is datetime and value.utcoffset() == timedelta(0))
        return value.astimezone(UTC)
    except (TypeError, ValueError, OverflowError):
        raise SensitiveAccessRejected() from None


def utc_text(value):
    return utc_clock(value).isoformat(timespec="microseconds")


Hash = Annotated[str, Field(strict=True, pattern=r"^[0-9a-f]{64}$", min_length=64, max_length=64)]
Occurrence = Annotated[
    str, Field(strict=True, pattern=r"^[0-9a-f]{32}$", min_length=32, max_length=32)
]
UUID = Annotated[
    str,
    Field(
        strict=True,
        pattern=r"^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$",
        min_length=36,
        max_length=36,
    ),
]
Clock = Annotated[datetime, BeforeValidator(utc_clock)]
Action = Literal["access.login", "access.logout"]
Reason = Literal[
    "ACCESS_SESSION_CREATED",
    "ACCESS_LOGOUT_PROCESSED",
    "ACCESS_LOGIN_UNAVAILABLE",
    "ACCESS_RUNTIME_UNAVAILABLE",
    "ACCESS_DISABLED",
    "ACCESS_REQUEST_REJECTED",
    "ACCESS_REQUEST_TIMED_OUT",
    "ACCESS_ORIGIN_REJECTED",
    "ACCESS_AUTHENTICATION_REQUIRED",
    "ACCESS_LOGIN_REJECTED",
    "ACCESS_LOGIN_THROTTLED",
    "ACCESS_CSRF_REJECTED",
]
COMMON_REJECTED = frozenset(
    {
        "ACCESS_DISABLED",
        "ACCESS_REQUEST_REJECTED",
        "ACCESS_REQUEST_TIMED_OUT",
        "ACCESS_ORIGIN_REJECTED",
        "ACCESS_AUTHENTICATION_REQUIRED",
    }
)


class _Closed(BaseModel):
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
    def actual_model_fields(cls, value):
        if isinstance(value, BaseModel):
            require(type(value) is cls and value.__pydantic_private__ is None)
            require(set(value.__dict__) == set(cls.model_fields))
            return {**value.__dict__, **(value.__pydantic_extra__ or {})}
        return value


class AccessObject(_Closed):
    kind: Literal["api_instance"]
    id: UUID


class Context(_Closed):
    schema_revision: Annotated[
        str, Field(strict=True, min_length=6, max_length=128, pattern=r"^[0-9]{4}_[a-z][a-z0-9_]*$")
    ]
    source_fingerprint: Hash
    access_policy_fingerprint: Hash


class Event(_Closed):
    contract: Literal["sensitive-access-event/v1"]
    occurrence_id: Occurrence
    source_kind: Literal["server_access_decision"]
    actor: Actor
    action: Action
    object: AccessObject
    before_version: None
    after_version: None
    outcome: Literal["session_created", "logout_processed", "rejected", "unavailable"]
    reason: Reason
    occurred_at: Clock
    context: Context

    @field_serializer("occurred_at", when_used="json")
    def serialize_clock(self, value):
        return utc_text(value)

    @model_validator(mode="after")
    def actual_decision(self):
        require(self.actor.channel == "http")
        successful = self.outcome in {"session_created", "logout_processed"}
        require(
            self.actor.kind
            == ("authenticated_single_user" if successful else "unauthenticated_request")
        )
        if self.outcome == "session_created":
            require(self.action == "access.login" and self.reason == "ACCESS_SESSION_CREATED")
        elif self.outcome == "logout_processed":
            require(self.action == "access.logout" and self.reason == "ACCESS_LOGOUT_PROCESSED")
        elif self.outcome == "unavailable":
            require(
                self.reason == "ACCESS_RUNTIME_UNAVAILABLE"
                or (self.action == "access.login" and self.reason == "ACCESS_LOGIN_UNAVAILABLE")
            )
        else:
            reasons = COMMON_REJECTED | (
                {"ACCESS_LOGIN_REJECTED", "ACCESS_LOGIN_THROTTLED"}
                if self.action == "access.login"
                else {"ACCESS_CSRF_REJECTED"}
            )
            require(self.reason in reasons)
        return self


def _json_value(value):
    if isinstance(value, (_Closed, Actor)):
        return _json_value(type(value).model_validate(value).model_dump(mode="json"))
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
    raise SensitiveAccessRejected()


def canonical(value):
    try:
        result = json.dumps(
            _json_value(value),
            sort_keys=True,
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        )
        result.encode("utf-8")
        return result
    except (TypeError, ValueError, OverflowError, RecursionError):
        raise SensitiveAccessRejected() from None


def digest(value):
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def record_id(ordinal, event, recorded_at):
    require(type(ordinal) is int and 1 <= ordinal <= MAX_SAFE)
    return digest(
        {
            "contract": "sensitive-access-record/v1",
            "ordinal": ordinal,
            "event": Event.model_validate(event).model_dump(mode="json"),
            "recorded_at": utc_text(recorded_at),
        }
    )


class Record(_Closed):
    contract: Literal["sensitive-access-record/v1"]
    id: Hash
    ordinal: Annotated[StrictInt, Field(ge=1, le=MAX_SAFE)]
    event: Event
    recorded_at: Clock

    @field_serializer("recorded_at", when_used="json")
    def serialize_clock(self, value):
        return utc_text(value)

    @model_validator(mode="after")
    def sealed(self):
        require(self.id == record_id(self.ordinal, self.event, self.recorded_at))
        return self
