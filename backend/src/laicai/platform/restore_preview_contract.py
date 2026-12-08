"""Closed fresh-restore identity; no database access or source permission."""

import hashlib
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, StrictInt, StrictStr, model_validator

from laicai.platform.local_backup_contract import SCHEMA_REVISION

CONTRACT = "restore-preview-descriptor/v1"
CAP = 32768
HEX32 = re.compile(r"[0-9a-f]{32}\Z")
HEX64 = re.compile(r"[0-9a-f]{64}\Z")
READ_SCOPE = ("market", "fixed_release", "fixed_experiment_report")
WORKSPACE = Path(__file__).absolute().parents[4]


class PreviewRejected(ValueError):
    def __init__(self, code="RESTORE_PREVIEW_REJECTED", *, operation_id=None):
        self.operation_id = (
            operation_id if type(operation_id) is str and HEX32.fullmatch(operation_id) else None
        )
        self.code = (
            code
            if code
            in {
                "RESTORE_PREVIEW_REJECTED",
                "RESTORE_PREVIEW_TARGET_CHANGED",
                "RESTORE_PREVIEW_CONFIGURATION_INVALID",
                "RESTORE_PREVIEW_UNCONFIRMED",
            }
            else "RESTORE_PREVIEW_UNCONFIRMED"
        )
        super().__init__(self.code)


def clock(value):
    if type(value) is not str or not re.fullmatch(
        r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?(?:Z|\+00:00)", value
    ):
        raise PreviewRejected()
    return datetime.fromisoformat(value).astimezone(UTC)


class Closed(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class TargetIdentity(Closed):
    database: StrictStr
    oid: StrictInt
    owner: StrictStr
    owner_oid: StrictInt
    marker: StrictStr
    system_identifier: StrictStr

    @model_validator(mode="after")
    def admitted(self):
        if (
            not re.fullmatch(r"laicai_(?:test_restore|restored)_[0-9a-f]{32}", self.database)
            or not 0 < self.oid < 2**32
            or not 0 < self.owner_oid < 2**32
            or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,62}", self.owner)
            or not re.fullmatch(r"[1-9][0-9]{0,19}", self.system_identifier)
            or int(self.system_identifier) >= 2**64
            or self.marker != "laicai-local-backup-restore:" + self.database.rsplit("_", 1)[1]
        ):
            raise PreviewRejected()
        return self


class PreviewDescriptor(Closed):
    contract: StrictStr
    preview_id: StrictStr
    restore_id: StrictStr
    backup_id: StrictStr
    schema_revision: StrictStr
    created_at: StrictStr
    archive_completed_at: StrictStr
    origin: StrictStr
    identity: TargetIdentity
    source_fingerprint: StrictStr
    backend_fingerprint: StrictStr
    frontend_fingerprint: StrictStr

    @model_validator(mode="after")
    def admitted(self):
        target = urlsplit(self.origin)
        try:
            port = target.port
        except ValueError:
            raise PreviewRejected() from None
        if (
            self.contract != CONTRACT
            or self.schema_revision != SCHEMA_REVISION
            or any(
                not HEX32.fullmatch(v) for v in (self.preview_id, self.restore_id, self.backup_id)
            )
            or not self.identity.database.endswith("_" + self.restore_id)
            or target.scheme != "http"
            or target.hostname != "127.0.0.1"
            or type(port) is not int
            or not 1024 <= port <= 65535
            or self.origin != f"http://127.0.0.1:{port}"
            or any(
                not HEX64.fullmatch(v)
                for v in (
                    self.source_fingerprint,
                    self.backend_fingerprint,
                    self.frontend_fingerprint,
                )
            )
            or clock(self.archive_completed_at) > clock(self.created_at)
        ):
            raise PreviewRejected()
        return self


def admit_descriptor(value, *, now=None):
    # A copied Pydantic outer model must not discard newly attached fields.
    if isinstance(value, BaseModel):
        value = dict(vars(value)) | (value.__pydantic_extra__ or {})
    if type(value) is dict:
        value = dict(value)
        if isinstance(value.get("identity"), BaseModel):
            item = value["identity"]
            value["identity"] = dict(vars(item)) | (item.__pydantic_extra__ or {})
    try:
        result = PreviewDescriptor.model_validate(value)
        checked = datetime.now(UTC) if now is None else now
        if checked.utcoffset() is None or clock(result.created_at) > checked:
            raise PreviewRejected()
        return result
    except Exception:
        raise PreviewRejected() from None


def canonical(value):
    value = admit_descriptor(value).model_dump(mode="json")
    raw = json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode()
    if not 0 < len(raw) <= CAP:
        raise PreviewRejected()
    return raw


def descriptor_digest(value):
    return hashlib.sha256(b"laicai-restore-preview-policy/v1\0" + canonical(value)).hexdigest()


def load_descriptor(path):
    from laicai.platform import local_backup_files as files

    if (
        type(path) is not type(Path())
        or not path.is_absolute()
        or path.name != "descriptor.json"
        or path.parent.name[:16] != "restore-preview-"
        or path.parent.parent != WORKSPACE / ".local"
    ):
        raise PreviewRejected()
    identifier = path.parent.name.removeprefix("restore-preview-")
    if not HEX32.fullmatch(identifier):
        raise PreviewRejected()
    try:
        files._inspect(path.parent, directory=True, protected=True)
        raw = files._read(path, maximum=CAP)
        value = json.loads(raw, object_pairs_hook=files._pairs, parse_constant=_invalid_constant)
        result = admit_descriptor(value)
        if result.preview_id != identifier or canonical(result) != raw:
            raise PreviewRejected()
        return result
    except Exception:
        raise PreviewRejected() from None


def _invalid_constant(_):
    raise PreviewRejected()


def public_status(descriptor, *, started_at, checked_at=None):
    descriptor = admit_descriptor(descriptor)
    checked = datetime.now(UTC) if checked_at is None else checked_at
    if not clock(descriptor.created_at) <= clock(started_at) <= checked:
        raise PreviewRejected()
    return {
        "contract": "restore-preview-status/v1",
        "application_mode": "restore_preview",
        "preview_id": descriptor.preview_id,
        "restore_id": descriptor.restore_id,
        "backup_id": descriptor.backup_id,
        "schema_revision": descriptor.schema_revision,
        "archive_completed_at": descriptor.archive_completed_at,
        "started_at": started_at,
        "checked_at": checked.astimezone(UTC).isoformat(),
        "origin": descriptor.origin,
        "target_fingerprint": hashlib.sha256(canonical(descriptor)).hexdigest(),
        "read_scope": list(READ_SCOPE),
        "read_only": True,
        "worker_started": False,
    }
