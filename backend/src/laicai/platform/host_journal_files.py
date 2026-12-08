"""Private independent create-new originals; no IO or native handles on import."""

import hashlib
import inspect
import os
import re
from contextlib import contextmanager
from dataclasses import dataclass, field
from functools import wraps
from pathlib import Path
from uuid import uuid4

from laicai.platform import local_backup_files as private
from laicai.platform.host_journal_contract import (
    MAX_ENTRIES,
    MAX_FILE_BYTES,
    MAX_OCCURRENCES,
    Finished,
    RootDescriptor,
    Started,
    canonical,
    decode,
    make_record,
    utc_clock,
)

_NAME = re.compile(r"([0-9a-f]{32})\.(started|finished)\.json\Z", re.ASCII)
_CODES = frozenset(
    "HOST_JOURNAL_" + value
    for value in (
        "ROOT_INVALID",
        "FILE_INVALID",
        "CAPACITY_EXCEEDED",
        "COLLISION_UNCONFIRMED",
        "UNCONFIRMED",
    )
)


class HostJournalFilesError(ValueError):
    def __init__(self, code="HOST_JOURNAL_UNCONFIRMED", *, cleanup_confirmed=True):
        self.code = code if type(code) is str and code in _CODES else "HOST_JOURNAL_UNCONFIRMED"
        self.cleanup_confirmed = cleanup_confirmed is True
        self._operation = None
        super().__init__(self.code)


def _require(value, code="HOST_JOURNAL_FILE_INVALID"):
    if not value:
        raise HostJournalFilesError(code)


class _ScopedWindows(private._Windows):
    """Observe our own native closes even when inherited primary cleanup suppresses one."""

    def __init__(self, operation):
        self.operation = operation
        operation.adapter = self  # Retain a partial constructor on an unknown close.
        super().__init__()

    def close(self, handle):
        try:
            super().close(handle)
        except BaseException:
            self.operation.unknown(handle)
            raise

    def free(self, pointer):
        try:
            super().free(pointer)
        except BaseException:
            self.operation.unknown(pointer)
            raise


@dataclass
class _Operation:
    cleanup_confirmed: bool = True
    retained: list = field(default_factory=list)
    adapter: object | None = None

    def unknown(self, resource):
        self.cleanup_confirmed = False
        self.retained.append(resource)

    def windows(self):
        if self.adapter is None:
            _ScopedWindows(self)
        return self.adapter

    def close_fd(self, descriptor):
        try:
            os.close(descriptor)
        except BaseException:
            self.unknown(descriptor)
            raise

    @contextmanager
    def stream(self, value):
        primary = None
        try:
            yield value
        except BaseException as error:
            primary = error
            raise
        finally:
            try:
                value.close()
                _require(getattr(value, "closed", True) is True, "HOST_JOURNAL_UNCONFIRMED")
            except BaseException:
                self.unknown(value)
                if primary is None:
                    raise


def _checked(function):
    @wraps(function)
    def run(*args, **kwargs):
        operation = _Operation()
        try:
            result = function(operation, *args, **kwargs)
            _require(operation.cleanup_confirmed, "HOST_JOURNAL_UNCONFIRMED")
            return result
        except BaseException as primary:
            if isinstance(primary, HostJournalFilesError):
                error = primary
                error.cleanup_confirmed = error.cleanup_confirmed and operation.cleanup_confirmed
            elif isinstance(primary, Exception):
                error = HostJournalFilesError(cleanup_confirmed=operation.cleanup_confirmed)
            else:
                # An interruption remains the original interruption, with a safe
                # operation-local flag for the owning lifecycle coordinator.
                try:
                    primary.cleanup_confirmed = operation.cleanup_confirmed
                    primary._host_journal_operation = operation
                except BaseException:
                    pass
                raise
            error._operation = operation
            try:
                raise error from None
            finally:
                error.__context__ = None

    signature = inspect.signature(function)
    run.__signature__ = signature.replace(parameters=list(signature.parameters.values())[1:])
    return run


def _identity(operation, path, *, directory=False):
    private._path(path)
    if os.name == "nt":
        return operation.windows().path_identity(path, directory, directory)
    return private._inspect(path, directory=directory, protected=directory)


def _opened_identity(operation, descriptor):
    if os.name == "nt":
        import msvcrt

        return operation.windows().inspect(msvcrt.get_osfhandle(descriptor), directory=False)
    return private._opened_identity(descriptor)


def _mkdir(operation, path):
    private._path(path)
    _require(path.parent.is_dir() and not path.exists(), "HOST_JOURNAL_ROOT_INVALID")
    if os.name == "nt":
        operation.windows().mkdir(path)
    else:
        path.mkdir(mode=0o700)
    return _identity(operation, path, directory=True)


def _fd_stream(operation, path, flags, mode):
    descriptor = os.open(
        path, flags | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0), 0o600
    )
    try:
        return os.fdopen(descriptor, mode)
    except BaseException:
        try:
            operation.close_fd(descriptor)
        except BaseException:
            pass
        raise


def _metadata(value):
    # Windows path-stat ctime denotes birth while fd-stat can denote metadata
    # change. Native file IDs and exact bytes provide the identity boundary.
    return value.st_size, value.st_mtime_ns


def _read(operation, path, *, maximum=None):
    maximum = MAX_FILE_BYTES if maximum is None else maximum
    _require(type(maximum) is int and 0 < maximum <= MAX_FILE_BYTES)
    identity = _identity(operation, path)
    before = _metadata(path.stat(follow_symlinks=False))
    _require(0 < before[0] <= maximum)
    with operation.stream(_fd_stream(operation, path, os.O_RDONLY, "rb")) as stream:
        _require(_opened_identity(operation, stream.fileno()) == identity)
        _require(_metadata(os.fstat(stream.fileno())) == before)
        raw = stream.read(maximum + 1)
        _require(len(raw) == before[0] and _metadata(os.fstat(stream.fileno())) == before)
    _require(_identity(operation, path) == identity)
    _require(_metadata(path.stat(follow_symlinks=False)) == before)
    return raw, identity


@_checked
def read_private_file(operation, path, *, maximum=MAX_FILE_BYTES):
    """Bounded original bytes; caller binds its known root, path and typed receipt."""
    _require(isinstance(path, Path) and type(maximum) is int and 0 < maximum <= MAX_FILE_BYTES)
    return _read(operation, path, maximum=maximum)[0]


def _sync_directory(operation, path):
    # Windows file fsync flushes the original file; its directory has no
    # portable fsync. The shared private boundary uses the same platform limit.
    if os.name != "nt":
        descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        primary = None
        try:
            os.fsync(descriptor)
        except BaseException as error:
            primary = error
            raise
        finally:
            try:
                operation.close_fd(descriptor)
            except BaseException:
                if primary is None:
                    raise


def _write_new(operation, path, raw):
    _require(type(raw) is bytes and 0 < len(raw) <= MAX_FILE_BYTES)
    private._path(path)
    try:
        stream = _fd_stream(operation, path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, "wb")
    except FileExistsError:
        raise HostJournalFilesError("HOST_JOURNAL_COLLISION_UNCONFIRMED") from None
    with operation.stream(stream):
        identity = _opened_identity(operation, stream.fileno())
        _require(stream.write(raw) == len(raw), "HOST_JOURNAL_UNCONFIRMED")
        stream.flush()
        os.fsync(stream.fileno())
    _sync_directory(operation, path.parent)
    actual, reopened = _read(operation, path)
    _require(actual == raw and reopened == identity, "HOST_JOURNAL_UNCONFIRMED")


def _model(raw, model):
    try:
        return decode(raw, model)
    except Exception:
        raise HostJournalFilesError("HOST_JOURNAL_FILE_INVALID") from None


@dataclass(frozen=True)
class JournalRoot:
    path: Path
    descriptor: RootDescriptor
    directory_identity: tuple
    descriptor_identity: tuple
    descriptor_sha256: str


def _check_root(operation, root):
    _require(type(root) is JournalRoot, "HOST_JOURNAL_ROOT_INVALID")
    _require(
        _identity(operation, root.path, directory=True) == root.directory_identity,
        "HOST_JOURNAL_ROOT_INVALID",
    )
    raw, identity = _read(operation, root.path / "root.json")
    descriptor = _model(raw, RootDescriptor)
    _require(
        identity == root.descriptor_identity
        and hashlib.sha256(raw).hexdigest() == root.descriptor_sha256,
        "HOST_JOURNAL_ROOT_INVALID",
    )
    _require(
        RootDescriptor.model_validate(root.descriptor) == descriptor, "HOST_JOURNAL_ROOT_INVALID"
    )


@_checked
def open_root(operation, path, *, create=False, now):
    _require(type(create) is bool and isinstance(path, Path), "HOST_JOURNAL_ROOT_INVALID")
    private._path(path)
    _require(path != Path(path.anchor), "HOST_JOURNAL_ROOT_INVALID")
    if create:
        clock = utc_clock(now)
        _mkdir(operation, path)
        descriptor = RootDescriptor(
            contract="host-journal-root/v1", root_id=uuid4().hex, created_at=clock
        )
        _write_new(operation, path / "root.json", canonical(descriptor))
    raw, identity = _read(operation, path / "root.json")
    root = JournalRoot(
        path,
        _model(raw, RootDescriptor),
        _identity(operation, path, directory=True),
        identity,
        hashlib.sha256(raw).hexdigest(),
    )
    _check_root(operation, root)
    return root


@_checked
def check_root(operation, root):
    _check_root(operation, root)


def _names(operation, root):
    names, occurrences = set(), set()
    with operation.stream(os.scandir(root.path)) as entries:
        for entry in entries:
            _require(len(names) < MAX_ENTRIES, "HOST_JOURNAL_CAPACITY_EXCEEDED")
            name = entry.name
            _require(name not in names)
            names.add(name)
            if name == "root.json":
                continue
            match = _NAME.fullmatch(name)
            _require(match is not None)
            occurrences.add(match[1])
            _require(len(occurrences) <= MAX_OCCURRENCES, "HOST_JOURNAL_CAPACITY_EXCEEDED")
    _require("root.json" in names, "HOST_JOURNAL_ROOT_INVALID")
    return names, occurrences


def _bound(root, value, model):
    try:
        value = model.model_validate(value)
        _require(value.root_id == root.descriptor.root_id, "HOST_JOURNAL_ROOT_INVALID")
        _require(re.fullmatch(r"[0-9a-f]{32}", value.occurrence_id) is not None)
        return value, canonical(value)
    except HostJournalFilesError:
        raise
    except Exception:
        raise HostJournalFilesError("HOST_JOURNAL_FILE_INVALID") from None


def _pair(operation, root, finished):
    finished, raw = _bound(root, finished, Finished)
    started_original = _read(operation, root.path / (finished.occurrence_id + ".started.json"))
    started_raw = started_original[0]
    started = _model(started_raw, Started)
    _bound(root, started, Started)
    return (
        make_record(started, finished, started_sha256=hashlib.sha256(started_raw).hexdigest()),
        raw,
        started_original,
    )


@_checked
def append_started(operation, root, value):
    _check_root(operation, root)
    value, raw = _bound(root, value, Started)
    _, occurrences = _names(operation, root)
    _require(value.occurrence_id not in occurrences, "HOST_JOURNAL_COLLISION_UNCONFIRMED")
    _require(len(occurrences) < MAX_OCCURRENCES, "HOST_JOURNAL_CAPACITY_EXCEEDED")
    _write_new(operation, root.path / (value.occurrence_id + ".started.json"), raw)
    _names(operation, root)
    _check_root(operation, root)
    return value


@_checked
def append_finished(operation, root, value):
    _check_root(operation, root)
    record, raw, started_original = _pair(operation, root, value)
    _names(operation, root)
    _write_new(operation, root.path / (record.started.occurrence_id + ".finished.json"), raw)
    _names(operation, root)
    _check_root(operation, root)
    _require(
        _read(operation, root.path / (record.started.occurrence_id + ".started.json"))
        == started_original,
        "HOST_JOURNAL_UNCONFIRMED",
    )
    return record


@_checked
def recheck_started(operation, root, value):
    _check_root(operation, root)
    value, expected = _bound(root, value, Started)
    raw, _ = _read(operation, root.path / (value.occurrence_id + ".started.json"))
    _require(raw == expected)
    _check_root(operation, root)
    return _model(raw, Started)


@_checked
def recheck_finished(operation, root, value):
    _check_root(operation, root)
    record, expected, started_original = _pair(operation, root, value)
    raw, _ = _read(operation, root.path / (record.started.occurrence_id + ".finished.json"))
    _require(raw == expected)
    _check_root(operation, root)
    _require(
        _read(operation, root.path / (record.started.occurrence_id + ".started.json"))
        == started_original,
        "HOST_JOURNAL_UNCONFIRMED",
    )
    return record


@_checked
def read_all(operation, root):
    """Complete two-pass admission; no stored facts, fallback or latest20 truncation."""
    _check_root(operation, root)
    names, occurrences = _names(operation, root)
    originals = {
        name: _read(operation, root.path / name) for name in sorted(names) if name != "root.json"
    }
    records = []
    for occurrence in sorted(occurrences):
        started_name, finished_name = occurrence + ".started.json", occurrence + ".finished.json"
        _require(started_name in originals)
        started_raw = originals[started_name][0]
        started = _model(started_raw, Started)
        _bound(root, started, Started)
        _require(started.occurrence_id == occurrence)
        finished = (
            _model(originals[finished_name][0], Finished) if finished_name in originals else None
        )
        records.append(
            make_record(started, finished, started_sha256=hashlib.sha256(started_raw).hexdigest())
        )
    for name, original in originals.items():
        _require(_read(operation, root.path / name) == original, "HOST_JOURNAL_UNCONFIRMED")
    _require(_names(operation, root) == (names, occurrences), "HOST_JOURNAL_UNCONFIRMED")
    _check_root(operation, root)
    return tuple(records)
