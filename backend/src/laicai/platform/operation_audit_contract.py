"""Closed stage-one operation receipts; neither permissions nor HTTP acknowledgements."""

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

MAX_SAFE = 9_007_199_254_740_991
RECORD_CONTRACT = "operation-audit-record/v1"
_UTC = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]{1,6})?(?:Z|\+00:00)\Z",
    re.ASCII,
)


class OperationAuditRejected(ValueError):
    def __init__(self):
        self.code = "OPERATION_AUDIT_INVALID"
        super().__init__(self.code)


def require(value):
    if not value:
        raise OperationAuditRejected()


def utc_clock(value):
    try:
        if type(value) is str:
            require(_UTC.fullmatch(value) is not None)
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        require(type(value) is datetime and value.utcoffset() == timedelta(0))
        return value.astimezone(UTC)
    except (ValueError, TypeError, OverflowError):
        raise OperationAuditRejected() from None


def utc_text(value):
    return utc_clock(value).isoformat(timespec="microseconds")


Hash = Annotated[str, Field(strict=True, pattern=r"^[0-9a-f]{64}$", min_length=64, max_length=64)]
ObjectID = Annotated[
    str,
    Field(
        strict=True,
        min_length=36,
        max_length=36,
        pattern=r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    ),
]
Number = Annotated[StrictInt, Field(ge=0, le=MAX_SAFE)]
Moment = Annotated[datetime, BeforeValidator(utc_clock)]
Scope = Literal["real", "fixture"]
Action = Literal[
    "strategy.create",
    "strategy.update",
    "strategy.validate",
    "strategy.publish",
    "strategy.copy",
    "strategy.instance",
    "strategy.visibility",
    "account.open",
    "account.submit",
    "account.cancel",
    "account.state",
    "account.archive",
    "account.confirm",
    "account.resume",
    "account.action",
]
ObjectKind = Literal["draft", "release", "instance", "release_visibility", "account", "benchmark"]
VersionKind = Literal[
    "draft_revision",
    "release_version",
    "instance_revision",
    "visibility_revision",
    "account_revision",
    "benchmark_revision",
]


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
    def admit_model(cls, value):
        if isinstance(value, BaseModel):
            require(type(value) is cls and value.__pydantic_private__ is None)
            return {**value.__dict__, **(value.__pydantic_extra__ or {})}
        return value


class Actor(_Frozen):
    kind: Literal["authenticated_single_user", "unauthenticated_request", "local_program"]
    channel: Literal["http", "local_program"]

    @model_validator(mode="after")
    def pair(self):
        require((self.kind == "local_program") == (self.channel == "local_program"))
        return self


class AuditObject(_Frozen):
    kind: ObjectKind
    id: ObjectID


class VersionRef(_Frozen):
    kind: VersionKind
    object_id: ObjectID
    value: Number

    @model_validator(mode="after")
    def non_account_versions_start_at_one(self):
        require(self.kind in {"account_revision", "benchmark_revision"} or self.value > 0)
        return self


def _json_value(value):
    if isinstance(value, _Frozen):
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
    raise OperationAuditRejected()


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
        raise OperationAuditRejected() from None


def digest(value):
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def record_id(payload):
    """Hash the complete public payload, excluding its own id."""
    require(type(payload) is dict and "id" not in payload)
    return digest(payload)


class Record(_Frozen):
    contract: Literal["operation-audit-record/v1"]
    id: Hash
    ordinal: Annotated[StrictInt, Field(ge=1, le=MAX_SAFE)]
    scope: Scope
    actor: Actor
    action: Action
    object: AuditObject
    before_version: VersionRef | None
    after_version: VersionRef
    reason: Literal["command_recorded", "validation_result_saved"]
    occurred_at: Moment
    recorded_at: Moment
    result: Literal["recorded"]
    source_ref: Hash

    @field_serializer("occurred_at", "recorded_at", when_used="json")
    def serialize_clock(self, value):
        return utc_text(value)

    @model_validator(mode="after")
    def coherent(self):
        action, obj, before, after = (
            self.action,
            self.object,
            self.before_version,
            self.after_version,
        )
        kinds = {
            "strategy.create": ("draft", "draft_revision"),
            "strategy.update": ("draft", "draft_revision"),
            "strategy.validate": ("draft", "draft_revision"),
            "strategy.publish": ("release", "release_version"),
            "strategy.copy": ("draft", "draft_revision"),
            "strategy.instance": ("instance", "instance_revision"),
            "strategy.visibility": ("release_visibility", "visibility_revision"),
        }
        if action.startswith("account."):
            require(obj.kind in {"account", "benchmark"})
            version_kind = "account_revision" if obj.kind == "account" else "benchmark_revision"
        else:
            object_kind, version_kind = kinds[action]
            require(obj.kind == object_kind)
        require(after.kind == version_kind and after.object_id == obj.id)
        require((self.reason == "validation_result_saved") == (action == "strategy.validate"))
        if action in {
            "strategy.create",
            "strategy.instance",
            "strategy.visibility",
            "account.open",
        }:
            require(before is None)
        elif action == "strategy.publish":
            require(before is not None and before.kind == "draft_revision")
        elif action == "strategy.copy":
            require(before is not None and before.kind == "release_version")
        else:
            # The source response records the result revision, not the previous
            # revision. Subtracting one would manufacture an unrecorded reference.
            require(before is None)
        if action in {"strategy.create", "strategy.copy"}:
            require(after.value == 1)
        if action == "account.open":
            require(after.value == 0)
        # The business application clock and database capture clock are separate.
        # Neither is rewritten or ordered by pretending they share one clock.
        payload = self.model_dump(mode="json", exclude={"id"})
        require(self.id == record_id(payload))
        return self
