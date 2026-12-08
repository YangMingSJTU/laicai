"""Pure local-backup admission and selection, not archive or restore verification.

No filesystem, database, settings, process or audit-ledger access belongs here.
The manifest's ``toc_only`` evidence never claims a successful data restore.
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
    StrictStr,
    ValidationError,
    field_serializer,
    model_validator,
)

MAX_FILE_BYTES = 512 * 1024 * 1024
MAX_SAFE = 2**53 - 1
RETENTION_DAYS = 30
ROOT_CONTRACT = "local-backup-root/v1"
BACKUP_CONTRACT = "local-backup/v1"
SCHEMA_REVISION = "0052_intraday_clock_skew"
_UTC_TEXT = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]{1,6})?(?:Z|\+00:00)\Z"
)
_REVISION = re.compile(r"[0-9]{4}_[a-z][a-z0-9_]{0,80}\Z")


class LocalBackupRejected(ValueError):
    def __init__(self):
        self.code = "LOCAL_BACKUP_CONTRACT_INVALID"
        super().__init__(self.code)


def utc_clock(value) -> datetime:
    """Admit exact UTC clocks without epoch coercion or submicrosecond truncation."""
    try:
        if type(value) is str:
            if _UTC_TEXT.fullmatch(value) is None:
                raise ValueError
            value = datetime.fromisoformat(value)
        if type(value) is not datetime or value.utcoffset() != timedelta(0):
            raise ValueError
        return value.astimezone(UTC)
    except (ValueError, TypeError, OverflowError):
        raise LocalBackupRejected() from None


def utc_text(value) -> str:
    """Canonical UTC spelling: +00:00, no fraction or all six microsecond digits."""
    return utc_clock(value).isoformat()


Hash = Annotated[str, Field(strict=True, min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$")]
Identity = Annotated[
    str, Field(strict=True, min_length=32, max_length=32, pattern=r"^[0-9a-f]{32}$")
]
Moment = Annotated[datetime, BeforeValidator(utc_clock)]


def _revision(value):
    if type(value) is not str or _REVISION.fullmatch(value) is None:
        raise LocalBackupRejected()
    return value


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
            # model_copy/model_construct can hide extra or invalid actual attributes.
            return {**value.__dict__, **(value.__pydantic_extra__ or {})}
        return value


class RootDescriptor(_Frozen):
    contract: Literal["local-backup-root/v1"] = ROOT_CONTRACT
    root_id: Identity
    created_at: Moment

    @field_serializer("created_at", when_used="json")
    def serialize_clock(self, value):
        return utc_text(value)


class FileInfo(_Frozen):
    bytes: Annotated[StrictInt, Field(gt=0, le=MAX_FILE_BYTES)]
    sha256: Hash


class SourceInfo(_Frozen):
    database_identity: Hash
    role_identity: Hash
    # Metadata can name a prior archive version; only current write/restore
    # entry points (outside this pure module) may admit an executable version.
    schema_revision: Annotated[
        StrictStr, Field(pattern=r"^[0-9]{4}_[a-z][a-z0-9_]{0,80}$"), BeforeValidator(_revision)
    ]
    pg_server_version: Annotated[StrictInt, Field(ge=170000, le=179999)]


class ReleaseInfo(_Frozen):
    manifest_sha256: Hash
    backend_fingerprint: Hash
    locks_fingerprint: Hash
    frontend_fingerprint: Hash | None


class BackupFiles(_Frozen):
    database: FileInfo
    application: FileInfo
    configuration: FileInfo
    logical: FileInfo


class BackupManifest(_Frozen):
    contract: Literal["local-backup/v1"] = BACKUP_CONTRACT
    backup_id: Identity
    root_id: Identity
    reason: Literal["daily", "manual", "pre_upgrade"]
    started_at: Moment
    completed_at: Moment
    source: SourceInfo
    files: BackupFiles
    release: ReleaseInfo
    archive_verification: Literal["toc_only"]

    @field_serializer("started_at", "completed_at", when_used="json")
    def serialize_clock(self, value):
        return utc_text(value)

    @model_validator(mode="after")
    def admit_clocks(self):
        if self.completed_at < self.started_at:
            raise LocalBackupRejected()
        return self


_MODELS = (RootDescriptor, FileInfo, SourceInfo, ReleaseInfo, BackupFiles, BackupManifest)


def _json_value(value):
    for model in _MODELS:
        if isinstance(value, model):
            return model.model_validate(value).model_dump(mode="json")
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
    raise LocalBackupRejected()


def canonical(value) -> bytes:
    """Sorted compact UTF-8 JSON; re-admit our models and reject lossy JSON inputs."""
    try:
        return json.dumps(
            _json_value(value),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    except (ValueError, TypeError, OverflowError, RecursionError):
        raise LocalBackupRejected() from None


def digest(value) -> str:
    return hashlib.sha256(canonical(value)).hexdigest()


def next_due(now) -> datetime:
    """Strictly next 19:00 UTC, the next 03:00 Asia/Shanghai schedule boundary."""
    now = utc_clock(now)
    boundary = now.replace(hour=19, minute=0, second=0, microsecond=0)
    try:
        return boundary if now < boundary else boundary + timedelta(days=1)
    except OverflowError:
        raise LocalBackupRejected() from None


def _manifests(manifests, now) -> tuple[tuple[BackupManifest, ...], datetime]:
    now = utc_clock(now)
    if type(manifests) not in (list, tuple):
        raise LocalBackupRejected()
    try:
        admitted = tuple(BackupManifest.model_validate(value) for value in manifests)
    except (ValidationError, ValueError, TypeError, OverflowError):
        raise LocalBackupRejected() from None
    ids = {value.backup_id for value in admitted}
    roots = {value.root_id for value in admitted}
    databases = {value.source.database_identity for value in admitted}
    if (
        len(ids) != len(admitted)
        or len(roots) > 1
        or len(databases) > 1
        or any(value.completed_at > now for value in admitted)
    ):
        raise LocalBackupRejected()
    return tuple(sorted(admitted, key=lambda value: (value.completed_at, value.backup_id))), now


def daily_due(manifests, now) -> bool:
    """A verified full manifest after the latest 03:00 Beijing boundary satisfies today."""
    manifests, now = _manifests(manifests, now)
    if not manifests:
        return True
    boundary = now.replace(hour=19, minute=0, second=0, microsecond=0)
    # Integer ordinal clocks also cover the earliest datetime's prior boundary,
    # without inventing a representable year-zero datetime or shifting timezones.
    day = boundary.toordinal() - (now < boundary)
    completed = manifests[-1].completed_at
    return (
        completed.toordinal(),
        completed.hour,
        completed.minute,
        completed.second,
        completed.microsecond,
    ) < (day, 19, 0, 0, 0)


def retention_candidates(manifests, now) -> tuple[str, ...]:
    """Select complete, strictly older-than-30-day entries; always spare the latest."""
    manifests, now = _manifests(manifests, now)
    return tuple(
        value.backup_id
        for value in manifests[:-1]
        if now - value.completed_at > timedelta(days=RETENTION_DAYS)
    )
