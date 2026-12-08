"""Pure recovery intent; callers must independently prove OS/DB ownership under lease."""

import hashlib
import json
import re
from datetime import datetime, timedelta
from functools import wraps
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StrictInt, model_validator

from laicai.market.fund_cash_refresh_contract import EPOCH, encode_record, next_check_at


class RecoveryRejected(ValueError):
    def __init__(self):
        self.code = "FUND_CASH_RECOVERY_REJECTED"
        super().__init__(self.code)


def _closed(function):
    @wraps(function)
    def checked(*args, **kwargs):
        try:
            return function(*args, **kwargs)
        except (ValueError, TypeError, OverflowError, AttributeError, KeyError, RecursionError):
            raise RecoveryRejected() from None

    return checked


def _clock(value):
    if type(value) is not datetime or value.utcoffset() != timedelta(0) or value < EPOCH:
        raise RecoveryRejected()
    return value


def _moment(value):
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|\+00:00)", value):
        raise RecoveryRejected()
    return _clock(datetime.fromisoformat(value))


def _stamp(value):
    _moment(value)
    return value


def _database(value):
    if len(value.encode("utf-8")) > 63 or value != value.strip():
        raise RecoveryRejected()
    return value


Hash = Annotated[str, Field(strict=True, pattern=r"^[0-9a-f]{64}$", min_length=64, max_length=64)]
Uuid = Annotated[str, Field(strict=True, pattern=r"^[0-9a-f]{32}$", min_length=32, max_length=32)]
Moment = Annotated[str, Field(strict=True, max_length=32), AfterValidator(_stamp)]
Database = Annotated[
    str, Field(strict=True, pattern=r"^[^\x00-\x1f\x7f]{1,63}$"), AfterValidator(_database)
]


class Frozen(BaseModel):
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
        # model_copy/construct may contain unknown keys that model_dump would silently omit.
        if isinstance(value, BaseModel):
            return {**value.__dict__, **(value.__pydantic_extra__ or {})}
        return value


class SourceHead(Frozen):
    snapshot_id: Hash
    receipt_id: Hash
    ordinal: Annotated[StrictInt, Field(ge=1, le=2**63 - 1)]


class GuardAnchor(Frozen):
    version: Literal["fund-cash-process-guard/v1"]
    attempt_id: Uuid
    host_fingerprint: Hash
    device: Annotated[
        str, Field(strict=True, pattern=r"^[0-9a-f]{16}$", min_length=16, max_length=16)
    ]
    file_id: Annotated[
        str, Field(strict=True, pattern=r"^[0-9a-f]{32}$", min_length=32, max_length=32)
    ]
    content_sha256: Hash


class Started(Frozen):
    contract: Literal["fund-cash-recovery-started/v1"]
    attempt_id: Uuid
    database_name: Database
    database_oid: Annotated[StrictInt, Field(ge=1, le=2**32 - 1)]
    attempt_at: Moment
    original_pending_digest: Hash
    source_head: SourceHead | None
    guard: GuardAnchor

    @model_validator(mode="after")
    def matching_guard(self):
        if self.attempt_id != self.guard.attempt_id:
            raise RecoveryRejected()
        return self


class Preview(Frozen):
    contract: Literal["fund-cash-recovery-preview/v1"]
    created_at: Moment
    expires_at: Moment
    next_attempt_at: Moment
    token: Annotated[str, Field(strict=True, max_length=90)]


class Rearm(Frozen):
    contract: Literal["fund-cash-recovery-rearm/v1"]
    request_id: Uuid
    attempt_id: Uuid
    started_digest: Hash
    approved_at: Moment
    next_attempt_at: Moment
    original_pending_digest: Hash
    guard_proof_digest: Hash

    @model_validator(mode="after")
    def future_daily(self):
        if _moment(self.next_attempt_at) != next_check_at(_moment(self.approved_at)):
            raise RecoveryRejected()
        return self


class Consumed(Frozen):
    contract: Literal["fund-cash-recovery-consumed/v1"]
    request_id: Uuid
    attempt_id: Uuid
    rearm_digest: Hash
    new_attempt_id: Uuid
    new_started_digest: Hash
    consumed_at: Moment


def _hash(value):
    raw = json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
    )
    return hashlib.sha256(raw.encode("ascii")).hexdigest()


def _pending(record):
    raw = encode_record(record)
    if record.outcome != "in_progress":
        raise RecoveryRejected()
    return raw


@_closed
def pending_digest(record):
    return _hash({"contract": "fund-cash-recovery-pending/v1", "values": _pending(record)})


def _pairs(items):
    value = {}
    for key, item in items:
        if key in value:
            raise RecoveryRejected()
        value[key] = item
    return value


@_closed
def admit_event(value):
    """Re-admit immutable events, including strict JSON duplicates and nested fields."""
    if type(value) is str:
        if len(value.encode("utf-8")) > 8192:
            raise RecoveryRejected()
        value = json.loads(value, object_pairs_hook=_pairs)
    contract = value.contract if isinstance(value, BaseModel) else value["contract"]
    model = {
        "fund-cash-recovery-started/v1": Started,
        "fund-cash-recovery-rearm/v1": Rearm,
        "fund-cash-recovery-consumed/v1": Consumed,
    }[contract]
    return model.model_validate(value)


@_closed
def event_digest(value):
    """Re-admit every immutable event before hashing; this digest is not authorization."""
    return _hash(admit_event(value).model_dump(mode="json"))


def _head(record, source_head):
    head = None if source_head is None else SourceHead.model_validate(source_head)
    # Standalone source publication may precede the first schedule or advance
    # after its old success. The schedule's own success receipt is independently
    # validated by refresh._validated_state; recovery binds the actual head here.
    if record.success is not None and head is None:
        raise RecoveryRejected()
    return head


@_closed
def build_started(record, *, attempt_id, database_name, database_oid, source_head, guard):
    digest = pending_digest(record)
    return Started(
        contract="fund-cash-recovery-started/v1",
        attempt_id=attempt_id,
        database_name=database_name,
        database_oid=database_oid,
        attempt_at=record.attempt.isoformat(),
        original_pending_digest=digest,
        source_head=_head(record, source_head),
        guard=guard,
    )


def _bound(
    record,
    started,
    *,
    database_name,
    database_oid,
    source_head,
    guard,
    guard_confirmed_exclusive,
    now,
    has_rearm=False,
    has_consumed=False,
):
    now = _clock(now)
    started = Started.model_validate(started)
    current = build_started(
        record,
        attempt_id=started.attempt_id,
        database_name=database_name,
        database_oid=database_oid,
        source_head=source_head,
        guard=guard,
    )
    if (
        guard_confirmed_exclusive is not True
        or has_rearm is not False
        or has_consumed is not False
        or current != started
        or now < record.attempt
    ):
        raise RecoveryRejected()
    return started


def _guard_proof(started):
    return _hash(
        {
            "contract": "fund-cash-recovery-caller-proof/v1",
            "started_digest": event_digest(started),
            "guard_confirmed_exclusive": True,
        }
    )


@_closed
def validate_rearm(started, rearm):
    """Validate a stored association without inventing the original pending record."""
    started = Started.model_validate(started)
    rearm = Rearm.model_validate(rearm)
    if (
        rearm.attempt_id != started.attempt_id
        or rearm.started_digest != event_digest(started)
        or rearm.original_pending_digest != started.original_pending_digest
        or rearm.guard_proof_digest != _guard_proof(started)
        or _moment(rearm.approved_at) < _moment(started.attempt_at)
    ):
        raise RecoveryRejected()
    return rearm


@_closed
def build_consumed(started, rearm, new_started, *, now):
    """Bind one due permit to its exact replacement attempt; no writes or OS proof."""
    started = Started.model_validate(started)
    rearm = validate_rearm(started, rearm)
    new_started = Started.model_validate(new_started)
    now = _clock(now)
    if (
        now < _moment(rearm.next_attempt_at)
        or _moment(new_started.attempt_at) != now
        or new_started.attempt_id == started.attempt_id
        or new_started.database_name != started.database_name
        or new_started.database_oid != started.database_oid
        or new_started.source_head != started.source_head
        or new_started.original_pending_digest == started.original_pending_digest
        or new_started.guard.host_fingerprint != started.guard.host_fingerprint
        or (new_started.guard.device, new_started.guard.file_id)
        == (started.guard.device, started.guard.file_id)
    ):
        raise RecoveryRejected()
    return Consumed(
        contract="fund-cash-recovery-consumed/v1",
        request_id=rearm.request_id,
        attempt_id=started.attempt_id,
        rearm_digest=event_digest(rearm),
        new_attempt_id=new_started.attempt_id,
        new_started_digest=event_digest(new_started),
        consumed_at=now.isoformat(),
    )


@_closed
def validate_consumed(started, rearm, consumed, new_started):
    consumed = Consumed.model_validate(consumed)
    if consumed != build_consumed(started, rearm, new_started, now=_moment(consumed.consumed_at)):
        raise RecoveryRejected()
    return consumed


@_closed
def preview(record, started, **state):
    started = _bound(record, started, **state)
    now = _clock(state["now"])
    next_at = next_check_at(now)
    expires = min(now + timedelta(seconds=60), next_at)
    delta = now - EPOCH
    micros = (delta.days * 86400 + delta.seconds) * 1_000_000 + delta.microseconds
    digest = _hash(
        {
            "contract": "fund-cash-recovery-preview/v1",
            "started": started.model_dump(mode="json"),
            "pending": _pending(record),
            "created_at": now.isoformat(),
            "expires_at": expires.isoformat(),
            "next_attempt_at": next_at.isoformat(),
        }
    )
    return Preview(
        contract="fund-cash-recovery-preview/v1",
        created_at=now.isoformat(),
        expires_at=expires.isoformat(),
        next_attempt_at=next_at.isoformat(),
        token=f"v1:{micros}:{digest}",
    )


@_closed
def apply(token, record, started, *, request_id, **state):
    now = _clock(state["now"])
    if type(token) is not str or not re.fullmatch(r"v1:(0|[1-9][0-9]{0,17}):[0-9a-f]{64}", token):
        raise RecoveryRejected()
    created = EPOCH + timedelta(microseconds=int(token.split(":")[1]))
    view = preview(record, started, **{**state, "now": created})
    if token != view.token or not created <= now < _moment(view.expires_at):
        raise RecoveryRejected()
    started = _bound(record, started, **state)
    return Rearm(
        contract="fund-cash-recovery-rearm/v1",
        request_id=request_id,
        attempt_id=started.attempt_id,
        started_digest=event_digest(started),
        approved_at=now.isoformat(),
        next_attempt_at=view.next_attempt_at,
        original_pending_digest=pending_digest(record),
        guard_proof_digest=_guard_proof(started),
    )


@_closed
def consume_gate(record, started, rearm, *, parent_quarantined, has_rearm=True, **state):
    """No writes; caller must hold its lease and fresh physical guard through transaction."""
    if parent_quarantined is not False:
        raise RecoveryRejected()
    if has_rearm is not True:
        raise RecoveryRejected()
    started = _bound(record, started, **state)
    rearm = Rearm.model_validate(rearm)
    if (
        rearm.attempt_id != started.attempt_id
        or rearm.started_digest != event_digest(started)
        or rearm.original_pending_digest != pending_digest(record)
        or rearm.guard_proof_digest != _guard_proof(started)
        or _moment(rearm.approved_at) < record.attempt
        or _clock(state["now"]) < _moment(rearm.approved_at)
    ):
        raise RecoveryRejected()
    return _clock(state["now"]) >= _moment(rearm.next_attempt_at)
