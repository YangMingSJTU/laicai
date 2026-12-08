"""Finite native tools; no database connections, resource creation or IO on import.

These helpers do not prove a target is empty, authenticate an archive or grant
restore permission. The coordinator owns those checks and all DB sessions.
"""

import hashlib
import ipaddress
import json
import os
import platform
import re
import stat
import subprocess
import threading
import time
import zipfile
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.engine import make_url

from laicai.platform.health import SCHEMA_REVISION

TOOL_SECONDS = 60.0
WORK_SECONDS = 55.0
VERSION_SECONDS = 3.0
MAX_OUTPUT = 1024 * 1024
MAX_VERSION = 512
MAX_DUMP = 512 * 1024 * 1024
MAX_FILE = 4 * 1024 * 1024
MAX_RELEASE = 64 * 1024 * 1024
MAX_FILES = 2048
_OS_KEYS = frozenset({"SYSTEMROOT", "WINDIR", "TEMP", "TMP", "LANG", "LC_ALL", "TZ"})
_CODES = frozenset(
    "LOCAL_BACKUP_" + name
    for name in (
        "TOOLCHAIN_INVALID",
        "TOOL_TARGET_INVALID",
        "TOOL_PATH_INVALID",
        "TOOL_ARCHIVE_INVALID",
        "TOOL_START_FAILED",
        "TOOL_FAILED",
        "TOOL_TIMEOUT",
        "TOOL_OUTPUT_LIMIT",
        "TOOL_OUTPUT_FAILED",
        "TOOL_DUMP_LIMIT",
        "TOOL_EXIT_UNCONFIRMED",
        "RELEASE_INVALID",
        "RELEASE_UNSTABLE",
        "RELEASE_LIMIT",
    )
)
TOOL_ERROR_CODES = _CODES
UNKNOWN_CODES = frozenset({"LOCAL_BACKUP_TOOL_EXIT_UNCONFIRMED"})
_QUARANTINE = None


class LocalBackupToolError(ValueError):
    def __init__(self, code):
        self.code = code if type(code) is str and code in _CODES else "LOCAL_BACKUP_TOOL_FAILED"
        self.process = None
        self.child_pid = None
        self.child_exit_confirmed = None
        self.outcome_uncertain = self.code in UNKNOWN_CODES
        self.output_bytes = 0
        self.output_sha256 = hashlib.sha256(b"").hexdigest()
        super().__init__(self.code)


def _reject(code):
    raise LocalBackupToolError("LOCAL_BACKUP_" + code) from None


def _assert_parent():
    if _QUARANTINE is not None:
        raise _QUARANTINE


def _exclusive_private(path):
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        return os.fdopen(descriptor, "wb")
    except BaseException:
        try:
            os.close(descriptor)
        except BaseException:
            pass
        raise


@dataclass(frozen=True)
class ToolResult:
    pid: int
    exit_code: int
    output_bytes: int
    output_sha256: str
    version: str | None = None


@dataclass(frozen=True)
class ReleaseBundle:
    path: Path
    size: int
    sha256: str
    manifest_sha256: str
    backend_fingerprint: str
    locks_fingerprint: str
    frontend_fingerprint: str | None


def _path(value, *, directory=False, missing=False):
    try:
        if not isinstance(value, Path) or not value.is_absolute() or ".." in value.parts:
            raise ValueError
        if str(value).startswith(("\\\\", "//")) or any(":" in p for p in value.parts[1:]):
            raise ValueError
        for item in (value, *value.parents):
            if item.is_symlink() or item.is_junction():
                raise ValueError
        if missing:
            if value.exists() or not value.parent.is_dir():
                raise ValueError
        else:
            info = value.stat()
            if directory:
                if not stat.S_ISDIR(info.st_mode):
                    raise ValueError
            elif not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ValueError
        return value
    except Exception:
        _reject("TOOL_PATH_INVALID")


def _tool(bin_dir, name):
    try:
        _path(bin_dir, directory=True)
        if name not in {"pg_dump", "pg_restore"}:
            raise ValueError
        return _path(bin_dir / (name + (".exe" if os.name == "nt" else "")))
    except LocalBackupToolError:
        _reject("TOOLCHAIN_INVALID")


def _environment(settings=None):
    result = {k.upper(): v for k, v in os.environ.items() if k.upper() in _OS_KEYS}
    if settings is None:
        return result
    try:
        url = make_url(settings.require_database_url())
        name = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,62}\Z", re.ASCII)
        if (
            url.drivername != "postgresql+psycopg"
            or url.query
            or type(url.host) is not str
            or not url.host
            or type(url.port) is not int
            or not 1 <= url.port <= 65535
            or type(url.username) is not str
            or not name.fullmatch(url.username)
            or type(url.database) is not str
            or not name.fullmatch(url.database)
            or type(url.password) is not str
            or not 1 <= len(url.password) <= 1024
            or "\0" in url.password
        ):
            raise ValueError
        try:
            ipaddress.ip_address(url.host)
        except ValueError:
            if not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?", url.host):
                raise ValueError from None
            if ".." in url.host:
                raise ValueError from None
        result.update(
            PGHOST=url.host,
            PGPORT=str(url.port),
            PGUSER=url.username,
            PGPASSWORD=url.password,
            PGDATABASE=url.database,
            PGCONNECT_TIMEOUT="3",
        )
        return result
    except Exception:
        _reject("TOOL_TARGET_INVALID")


class _Output:
    def __init__(self, version):
        self.limit = MAX_VERSION if version else MAX_OUTPUT
        self.capture = version
        self.banner = bytearray()
        self.count = 0
        self.digest = hashlib.sha256()
        self.limited = self.failed = False
        self.close_failed = False
        self.finished = threading.Event()

    def read(self, stream):
        try:
            read = getattr(stream, "read1", stream.read)
            while True:
                block = read(min(65536, self.limit - self.count + 1))
                if type(block) is not bytes:
                    raise ValueError
                if not block:
                    break
                self.count += len(block)
                self.digest.update(block)
                if self.count > self.limit:
                    self.limited = True
                    break
                if self.capture:
                    self.banner.extend(block)
        except BaseException:
            self.failed = True
        finally:
            try:
                stream.close()
            except BaseException:
                self.failed = True
                self.close_failed = True
            self.finished.set()


def _run(executable, arguments, environment, *, version=False, dump_path=None):
    global _QUARANTINE
    _assert_parent()
    started = time.monotonic()
    deadline = started + (VERSION_SECONDS if version else TOOL_SECONDS)
    work = started + (VERSION_SECONDS - 1 if version else WORK_SECONDS)
    output = _Output(version)
    child = reader = None
    primary = None
    confirmed = False
    status = None
    try:
        child = subprocess.Popen(
            [str(executable), *arguments],
            env=environment,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            close_fds=True,
            bufsize=0,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        if type(child.pid) is not int or not 0 < child.pid < 2**32:
            _reject("TOOL_FAILED")
        reader = threading.Thread(target=output.read, args=(child.stdout,), daemon=True)
        reader.start()
        while True:
            if output.limited:
                _reject("TOOL_OUTPUT_LIMIT")
            if output.failed:
                _reject("TOOL_OUTPUT_FAILED")
            if dump_path is not None and dump_path.stat().st_size > MAX_DUMP:
                _reject("TOOL_DUMP_LIMIT")
            status = child.poll()
            if type(status) is int:
                break
            if status is not None:
                _reject("TOOL_FAILED")
            if time.monotonic() >= work:
                _reject("TOOL_TIMEOUT")
            time.sleep(min(0.01, max(0.0, work - time.monotonic())))
    except BaseException as error:
        primary = error
    finally:
        if child is not None:
            cleanup_end = min(deadline, time.monotonic() + (1.0 if version else 5.0))
            alive = True
            try:
                alive = type(child.poll()) is not int
            except BaseException as error:
                if primary is None and not isinstance(error, Exception):
                    primary = error
            if alive:
                try:
                    child.terminate()
                except BaseException as error:
                    if primary is None and not isinstance(error, Exception):
                        primary = error
            try:
                status = child.wait(timeout=max(0.0, cleanup_end - time.monotonic()))
                confirmed = type(status) is int
            except BaseException as error:
                confirmed = False
                if primary is None and not isinstance(error, Exception):
                    primary = error
            if reader is not None and reader.ident is not None:
                try:
                    reader.join(timeout=max(0.0, cleanup_end - time.monotonic()))
                    confirmed = (
                        confirmed
                        and not reader.is_alive()
                        and output.finished.is_set()
                        and not output.close_failed
                    )
                except BaseException as error:
                    confirmed = False
                    if primary is None and not isinstance(error, Exception):
                        primary = error
            else:
                try:
                    child.stdout.close()
                except BaseException as error:
                    confirmed = False
                    if primary is None and not isinstance(error, Exception):
                        primary = error
            if not confirmed:
                unknown = LocalBackupToolError("LOCAL_BACKUP_TOOL_EXIT_UNCONFIRMED")
                unknown.process, unknown.child_pid = child, child.pid
                unknown.child_exit_confirmed = False
                unknown.output_bytes = output.count
                unknown.output_sha256 = output.digest.hexdigest()
                _QUARANTINE = unknown
                if primary is None or isinstance(primary, Exception):
                    primary = unknown
    if primary is not None:
        if not isinstance(primary, Exception):
            raise primary
        failure = (
            primary
            if type(primary) is LocalBackupToolError
            else LocalBackupToolError(
                "LOCAL_BACKUP_TOOL_START_FAILED" if child is None else "LOCAL_BACKUP_TOOL_FAILED"
            )
        )
        failure.process, failure.child_pid = child, child.pid if child is not None else None
        failure.child_exit_confirmed = confirmed if child is not None else None
        failure.output_bytes, failure.output_sha256 = output.count, output.digest.hexdigest()
        raise failure from None
    if output.failed:
        _finished_failure("TOOL_OUTPUT_FAILED", child, output)
    if output.limited:
        _finished_failure("TOOL_OUTPUT_LIMIT", child, output)
    if status != 0:
        _finished_failure("TOOL_FAILED", child, output)
    if time.monotonic() > deadline:
        _finished_failure("TOOL_TIMEOUT", child, output)
    banner = None
    if version:
        try:
            name = executable.stem
            matched = re.fullmatch(
                re.escape(name) + r" \(PostgreSQL\) (17\.[0-9]{1,3})\r?\n?",
                bytes(output.banner).decode("ascii"),
            )
            if matched is None:
                raise ValueError
            banner = matched.group(1)
        except Exception:
            _finished_failure("TOOLCHAIN_INVALID", child, output)
    return ToolResult(child.pid, status, output.count, output.digest.hexdigest(), banner)


def _finished_failure(code, child, output):
    error = LocalBackupToolError("LOCAL_BACKUP_" + code)
    error.process, error.child_pid = child, child.pid
    error.child_exit_confirmed = True
    error.output_bytes, error.output_sha256 = output.count, output.digest.hexdigest()
    raise error from None


def verify_toolchain(bin_dir: Path, *, server_version: int):
    _assert_parent()
    if type(server_version) is not int or not 170000 <= server_version < 180000:
        _reject("TOOLCHAIN_INVALID")
    executables = {name: _tool(bin_dir, name) for name in ("pg_dump", "pg_restore")}
    return {
        name: _run(exe, ["--version"], _environment(), version=True).version
        for name, exe in executables.items()
    }


def _archive(path):
    _path(path)
    try:
        before = path.stat()
        if not 5 <= before.st_size <= MAX_DUMP:
            raise ValueError
        with path.open("rb") as stream:
            if stream.read(5) != b"PGDMP" or _identity(os.fstat(stream.fileno())) != _identity(
                before
            ):
                raise ValueError
        if _identity(path.stat()) != _identity(before):
            raise ValueError
    except Exception:
        _reject("TOOL_ARCHIVE_INVALID")


def dump_database(bin_dir, settings, archive, *, snapshot=None):
    _assert_parent()
    executable, environment = _tool(bin_dir, "pg_dump"), _environment(settings)
    if snapshot is not None and (
        type(snapshot) is not str
        or not re.fullmatch(r"[0-9A-F]{8}-[0-9A-F]{8}-[1-9][0-9]{0,9}", snapshot)
    ):
        _reject("TOOL_TARGET_INVALID")
    _path(archive, missing=True)
    try:
        with _exclusive_private(archive):
            pass
    except Exception:
        _reject("TOOL_PATH_INVALID")
    arguments = [
        "--no-password",
        "--dbname=" + environment["PGDATABASE"],
        "--format=custom",
        "--file=" + str(archive),
    ]
    if snapshot is not None:
        arguments.append("--snapshot=" + snapshot)
    result = _run(executable, arguments, environment, dump_path=archive)
    try:
        _archive(archive)
    except LocalBackupToolError as error:
        error.child_pid, error.child_exit_confirmed = result.pid, True
        error.output_bytes, error.output_sha256 = result.output_bytes, result.output_sha256
        raise
    return result


def inspect_archive(bin_dir, archive):
    _assert_parent()
    executable = _tool(bin_dir, "pg_restore")
    _archive(archive)
    return _run(executable, ["--list", str(archive)], _environment())


def restore_database(bin_dir, settings, archive):
    _assert_parent()
    executable, environment = _tool(bin_dir, "pg_restore"), _environment(settings)
    _archive(archive)
    return _run(
        executable,
        [
            "--no-password",
            "--dbname=" + environment["PGDATABASE"],
            "--no-owner",
            "--single-transaction",
            "--exit-on-error",
            str(archive),
        ],
        environment,
    )


def _identity(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def build_release_bundle(workspace: Path, output_zip: Path):
    """Bundle actual allowlisted files, not Git HEAD or a loaded-code proof.

    Two equal bounded scans and a final recheck reject moving inputs; they are
    not atomic/continuous immutability. No extraction or secret backup occurs.
    A failed write retains its partial output for the caller to quarantine.
    """
    try:
        _path(output_zip, missing=True)
        manifest = _release_manifest(workspace)
        first = manifest["files"]
        raw_manifest = _canonical(manifest)
        with _closing(_exclusive_private(output_zip)) as stream:
            with _closing(zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED)) as bundle:
                _zip_write(bundle, "release.json", raw_manifest)
                for entry in first:
                    raw = _read_file(workspace / entry["path"])
                    if (
                        len(raw) != entry["bytes"]
                        or hashlib.sha256(raw).hexdigest() != entry["sha256"]
                    ):
                        _reject("RELEASE_UNSTABLE")
                    _zip_write(bundle, entry["path"], raw)
                    if stream.tell() > MAX_RELEASE:
                        _reject("RELEASE_LIMIT")
            stream.flush()
            os.fsync(stream.fileno())
        if first != _catalog(workspace):
            _reject("RELEASE_UNSTABLE")
        _path(output_zip)
        if output_zip.stat().st_size > MAX_RELEASE:
            _reject("RELEASE_LIMIT")
        with output_zip.open("rb") as source:
            raw_zip = source.read(MAX_RELEASE + 1)
        if len(raw_zip) != output_zip.stat().st_size or len(raw_zip) > MAX_RELEASE:
            _reject("RELEASE_LIMIT")
        return ReleaseBundle(
            output_zip,
            len(raw_zip),
            hashlib.sha256(raw_zip).hexdigest(),
            hashlib.sha256(raw_manifest).hexdigest(),
            manifest["backend_fingerprint"],
            manifest["locks_fingerprint"],
            manifest["frontend_fingerprint"],
        )
    except LocalBackupToolError as error:
        if error.code.startswith("LOCAL_BACKUP_RELEASE_"):
            raise
        _reject("RELEASE_INVALID")
    except Exception:
        _reject("RELEASE_INVALID")


def describe_release(workspace: Path):
    """Read the current four identity hashes without creating a ZIP or temp path."""
    try:
        manifest = _release_manifest(workspace)
        return {
            "manifest_sha256": hashlib.sha256(_canonical(manifest)).hexdigest(),
            **{
                key: manifest[key]
                for key in ("backend_fingerprint", "locks_fingerprint", "frontend_fingerprint")
            },
        }
    except LocalBackupToolError as error:
        if error.code.startswith("LOCAL_BACKUP_RELEASE_"):
            raise
        _reject("RELEASE_INVALID")
    except Exception:
        _reject("RELEASE_INVALID")


def _release_manifest(workspace):
    _path(workspace, directory=True)
    first = _catalog(workspace)
    if first != _catalog(workspace):
        _reject("RELEASE_UNSTABLE")
    frontend = [v for v in first if v["path"].startswith("frontend/")]
    return {
        "contract": "local-backup-release/v1",
        "schema_revision": SCHEMA_REVISION,
        "python_version": platform.python_version(),
        "platform": platform.platform(),
        "files": first,
        "backend_fingerprint": _catalog_hash(
            [v for v in first if v["path"].endswith(".py") or v["path"] == "backend/alembic.ini"]
        ),
        "locks_fingerprint": _catalog_hash(
            [v for v in first if v["path"] in {"backend/pyproject.toml", "backend/uv.lock"}]
        ),
        "frontend_fingerprint": _catalog_hash(frontend) if frontend else None,
    }


def _canonical(value):
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")


def _catalog_hash(rows):
    return hashlib.sha256(_canonical(rows)).hexdigest()


def _read_file(path):
    _path(path)
    before = path.stat()
    if before.st_size > MAX_FILE:
        _reject("RELEASE_LIMIT")
    with path.open("rb") as stream:
        raw = stream.read(MAX_FILE + 1)
        opened = os.fstat(stream.fileno())
    if (
        len(raw) > MAX_FILE
        or len(raw) != before.st_size
        or _identity(opened) != _identity(before)
        or _identity(path.stat()) != _identity(before)
    ):
        _reject("RELEASE_UNSTABLE")
    return raw


def _runtime_files(directory, *, python_only):
    _path(directory, directory=True)
    result = []
    for parent, directories, files in os.walk(directory, followlinks=False, onerror=_walk_error):
        for leaf in directories:
            _path(Path(parent) / leaf, directory=True)
        directories[:] = [leaf for leaf in directories if leaf != "__pycache__"]
        for leaf in files:
            if python_only and not leaf.endswith(".py"):
                continue
            path = Path(parent) / leaf
            if (
                any(
                    p.lower()
                    in {
                        ".venv",
                        ".tools",
                        "tests",
                        "artifacts",
                        "guard",
                        "guards",
                        "secrets",
                        "node_modules",
                        ".git",
                    }
                    for p in path.relative_to(directory).parts
                )
                or leaf.lower() == ".env"
                or leaf.lower().startswith(".env.")
                or leaf.lower() in {"secrets.json", "secrets.yaml", "credentials.json"}
                or path.suffix.lower() in {".pem", ".key"}
            ):
                _reject("RELEASE_INVALID")
            result.append(path)
            if len(result) > MAX_FILES:
                _reject("RELEASE_LIMIT")
    return result


def _walk_error(_error):
    _reject("RELEASE_INVALID")


def _catalog(workspace):
    sources = _runtime_files(workspace / "backend/src", python_only=True)
    migrations = _runtime_files(workspace / "backend/migrations", python_only=True)
    if not sources or not migrations:
        _reject("RELEASE_INVALID")
    paths = (
        sources
        + migrations
        + [
            workspace / name
            for name in ("backend/pyproject.toml", "backend/uv.lock", "backend/alembic.ini")
        ]
    )
    dist = workspace / "frontend/dist"
    if dist.exists() or dist.is_symlink():
        rows = _runtime_files(dist, python_only=False)
        if dist / "index.html" not in rows:
            _reject("RELEASE_INVALID")
        paths.extend(rows)
    paths.extend(
        workspace / name
        for name in (
            "Dockerfile",
            "compose.yaml",
            ".env.example",
            "README.md",
            "frontend/package.json",
            "frontend/package-lock.json",
        )
        if (workspace / name).exists() or (workspace / name).is_symlink()
    )
    if len(paths) > MAX_FILES:
        _reject("RELEASE_LIMIT")
    result, total = [], 0
    for path in sorted(paths, key=lambda p: p.relative_to(workspace).as_posix()):
        relative = path.relative_to(workspace).as_posix()
        if len(relative) > 512 or any(ord(c) < 32 or 0xD800 <= ord(c) <= 0xDFFF for c in relative):
            _reject("RELEASE_INVALID")
        raw = _read_file(path)
        total += len(raw)
        if total > MAX_RELEASE:
            _reject("RELEASE_LIMIT")
        result.append(
            {"path": relative, "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}
        )
    return result


def _zip_write(bundle, name, raw):
    info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
    info.compress_type = zipfile.ZIP_DEFLATED
    info.external_attr = (stat.S_IFREG | 0o600) << 16
    bundle.writestr(info, raw)


@contextmanager
def _closing(value):
    try:
        yield value
    except BaseException:
        try:
            value.close()
        except BaseException:
            pass
        raise
    else:
        value.close()
