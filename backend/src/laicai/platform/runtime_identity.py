"""Startup source/configuration identity, not authentication or database proof.

Import is inert. Expected identity never creates an engine or imports the app.
GET reads the frozen API-lifespan value, never recomputes a moving fingerprint.
"""

import hashlib
import json
import os
import stat
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.engine import make_url

from laicai.platform.access_control import access_policy_fingerprint
from laicai.platform.config import Settings
from laicai.platform.health import SCHEMA_REVISION

HASH = r"^[0-9a-f]{64}$"
MAX_FILES, MAX_FILE_BYTES, MAX_TOTAL_BYTES = 1024, 2 * 1024 * 1024, 16 * 1024 * 1024


class IdentityUnavailable(ValueError):
    def __init__(self):
        super().__init__("RUNTIME_IDENTITY_UNAVAILABLE")


class ExpectedIdentity(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    contract: Literal["local-runtime-expected/v2"] = "local-runtime-expected/v2"
    schema_revision: str = SCHEMA_REVISION
    source_fingerprint: str = Field(pattern=HASH)
    database_target_fingerprint: str = Field(pattern=HASH)
    access_policy_fingerprint: str = Field(pattern=HASH)


class RuntimeIdentity(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    contract: Literal["local-runtime/v2"] = "local-runtime/v2"
    scope: Literal["api_process"] = "api_process"
    schema_revision: str = SCHEMA_REVISION
    source_fingerprint: str = Field(pattern=HASH)
    database_target_fingerprint: str = Field(pattern=HASH)
    access_policy_fingerprint: str = Field(pattern=HASH)
    api_instance_id: str
    started_at: datetime


def _unlinked(path):
    if any(part.is_symlink() or part.is_junction() for part in (path, *path.parents)):
        raise IdentityUnavailable()


def _file_identity(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _walk_failed(_error):
    raise IdentityUnavailable()


def _source_catalog(root):
    root = Path(root).absolute()
    _unlinked(root)
    package = root / "src/laicai"
    if not package.is_dir():
        raise IdentityUnavailable()
    paths = [root / "pyproject.toml", root / "uv.lock"]
    for parent, directories, files in os.walk(package, followlinks=False, onerror=_walk_failed):
        for leaf in directories:
            _unlinked(Path(parent) / leaf)
        directories[:] = [leaf for leaf in directories if leaf != "__pycache__"]
        paths.extend(Path(parent) / leaf for leaf in files if leaf.endswith(".py"))
    if not 2 < len(paths) <= MAX_FILES:
        raise IdentityUnavailable()
    catalog, total = [], 0
    for path in sorted(paths, key=lambda path: path.relative_to(root).as_posix()):
        _unlinked(path)
        before = path.stat()
        if (
            not stat.S_ISREG(before.st_mode)
            or before.st_nlink != 1
            or not 0 <= before.st_size <= MAX_FILE_BYTES
        ):
            raise IdentityUnavailable()
        with path.open("rb") as stream:
            raw = stream.read(MAX_FILE_BYTES + 1)
            opened = os.fstat(stream.fileno())
        after = path.stat()
        total += len(raw)
        if (
            _file_identity(before) != _file_identity(opened)
            or _file_identity(before) != _file_identity(after)
            or len(raw) != before.st_size
            or len(raw) > MAX_FILE_BYTES
            or total > MAX_TOTAL_BYTES
        ):
            raise IdentityUnavailable()
        catalog.append(
            (path.relative_to(root).as_posix(), len(raw), hashlib.sha256(raw).hexdigest())
        )
    return catalog


def source_fingerprint(*, backend_root=None):
    try:
        root = backend_root if backend_root is not None else Path(__file__).absolute().parents[3]
        first = _source_catalog(root)
        if first != _source_catalog(root):
            raise IdentityUnavailable()
        # Two stable scans are not an atomic deployment or loaded-bytecode proof.
        raw = json.dumps(first, ensure_ascii=True, separators=(",", ":")).encode()
        return hashlib.sha256(b"laicai-backend-startup-source/v1\0" + raw).hexdigest()
    except Exception:
        raise IdentityUnavailable() from None


def database_target_fingerprint(settings):
    try:
        if any(key.upper().startswith("PG") for key in os.environ):
            raise IdentityUnavailable()
        url = make_url(settings.require_database_url())
        if (
            url.drivername != "postgresql+psycopg"
            or not all(
                type(value) is str and value for value in (url.host, url.username, url.database)
            )
            or type(url.port) is not int
            or not 1 <= url.port <= 65535
            or not url.password
            or url.query
        ):
            raise IdentityUnavailable()
        raw = json.dumps(
            [url.drivername, url.host, url.port, url.username, url.database],
            ensure_ascii=True,
            separators=(",", ":"),
        ).encode()
        return hashlib.sha256(b"laicai-configured-database-target/v1\0" + raw).hexdigest()
    except Exception:
        raise IdentityUnavailable() from None


def expected_identity(settings, *, backend_root=None):
    target = database_target_fingerprint(settings)
    return ExpectedIdentity(
        source_fingerprint=source_fingerprint(backend_root=backend_root),
        database_target_fingerprint=target,
        access_policy_fingerprint=access_policy_fingerprint(settings),
    )


def freeze_identity(settings):
    try:
        expected = expected_identity(settings)
        return RuntimeIdentity(
            source_fingerprint=expected.source_fingerprint,
            database_target_fingerprint=expected.database_target_fingerprint,
            access_policy_fingerprint=expected.access_policy_fingerprint,
            api_instance_id=str(uuid4()),
            started_at=datetime.now(UTC),
        )
    except IdentityUnavailable:
        # An unavailable diagnostic must not silently pretend to be a match.
        return None


def main(argv=None):
    try:
        if (sys.argv[1:] if argv is None else argv) != ["--expected"]:
            raise IdentityUnavailable()
        result = expected_identity(Settings())
        print(result.model_dump_json())
        return 0
    except Exception:
        # No exception, Settings representation, URL, path or arbitrary argv.
        print("RUNTIME_IDENTITY_UNAVAILABLE", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
