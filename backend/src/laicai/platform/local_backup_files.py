"""Private owned backup packages; no database, process, scheduler or IO on import.

The boundary is a trusted local account, not a malicious owner/administrator.
Failed/unknown directories are retained. No operation repairs existing ACLs.
"""

import ctypes
import hashlib
import json
import os
import re
import stat
import sys
import threading
from contextlib import contextmanager
from dataclasses import dataclass, field
from functools import wraps
from pathlib import Path
from uuid import uuid4

from laicai.platform.local_backup_contract import (
    MAX_FILE_BYTES,
    BackupManifest,
    RootDescriptor,
    canonical,
    utc_clock,
    utc_text,
)

FILES = {
    "database": "database.dump",
    "application": "application.zip",
    "configuration": "configuration.json",
    "logical": "logical.json",
}
MAX_ENTRIES = 2000
_ID = re.compile(r"[0-9a-f]{32}\Z", re.ASCII)
_REASONS = {"daily", "manual", "pre_upgrade"}
_CODES = frozenset(
    "LOCAL_BACKUP_" + suffix
    for suffix in (
        "FILES_INVALID",
        "ROOT_INVALID",
        "PATH_INVALID",
        "PRIVATE_REQUIRED",
        "BUSY",
        "LOCK_REQUIRED",
        "LOCK_UNCONFIRMED",
        "FILES_UNCONFIRMED",
        "PACKAGE_INVALID",
        "STAGE_FAILED",
        "OUTCOME_UNCONFIRMED",
    )
)
_RETAINED = []
_WINDOWS = None


class LocalBackupFilesError(ValueError):
    def __init__(self, code="LOCAL_BACKUP_FILES_INVALID"):
        self.code = code if type(code) is str and code in _CODES else "LOCAL_BACKUP_FILES_INVALID"
        super().__init__(self.code)


def _reject(suffix):
    failure = LocalBackupFilesError("LOCAL_BACKUP_" + suffix)
    try:
        raise failure from None
    finally:
        failure.__context__ = None


def _closed(function):
    @wraps(function)
    def checked(*args, **kwargs):
        try:
            return function(*args, **kwargs)
        except LocalBackupFilesError:
            raise
        except Exception:
            _reject("FILES_INVALID")

    return checked


def _cleanup(function, retained):
    active = sys.exception()
    try:
        function()
    except BaseException:
        _RETAINED.append(retained)
        if active is None:
            _reject("FILES_UNCONFIRMED")


@contextmanager
def _stream(value):
    try:
        yield value
    finally:
        _cleanup(value.close, value)


class _Windows:
    """Security and file identity are read from the same no-follow native handle."""

    def __init__(self):
        from ctypes import wintypes as w

        self.k = ctypes.WinDLL("kernel32", use_last_error=True)
        self.a = ctypes.WinDLL("advapi32", use_last_error=True)
        p = ctypes.c_void_p
        signatures = (
            (self.k, "GetCurrentProcess", [], p),
            (self.k, "CloseHandle", [p], w.BOOL),
            (self.k, "LocalFree", [p], p),
            (self.k, "CreateDirectoryW", [w.LPCWSTR, p], w.BOOL),
            (self.k, "CreateFileW", [w.LPCWSTR, w.DWORD, w.DWORD, p, w.DWORD, w.DWORD, p], p),
            (self.k, "GetFileInformationByHandle", [p, p], w.BOOL),
            (self.k, "GetFileInformationByHandleEx", [p, ctypes.c_int, p, w.DWORD], w.BOOL),
            (self.k, "MoveFileExW", [w.LPCWSTR, w.LPCWSTR, w.DWORD], w.BOOL),
            (self.a, "OpenProcessToken", [p, w.DWORD, p], w.BOOL),
            (self.a, "GetTokenInformation", [p, ctypes.c_int, p, w.DWORD, p], w.BOOL),
            (self.a, "ConvertSidToStringSidW", [p, p], w.BOOL),
            (
                self.a,
                "ConvertStringSecurityDescriptorToSecurityDescriptorW",
                [w.LPCWSTR, w.DWORD, p, p],
                w.BOOL,
            ),
            (self.a, "GetSecurityInfo", [p, ctypes.c_int, w.DWORD, p, p, p, p, p], w.DWORD),
            (self.a, "GetSecurityDescriptorControl", [p, p, p], w.BOOL),
            (self.a, "GetAclInformation", [p, p, w.DWORD, ctypes.c_int], w.BOOL),
            (self.a, "GetAce", [p, w.DWORD, p], w.BOOL),
        )
        for library, name, arguments, result in signatures:
            function = getattr(library, name)
            function.argtypes, function.restype = arguments, result
        token, length = p(), w.DWORD()
        if not self.a.OpenProcessToken(self.k.GetCurrentProcess(), 8, ctypes.byref(token)):
            _reject("PRIVATE_REQUIRED")
        try:
            self.a.GetTokenInformation(token, 1, None, 0, ctypes.byref(length))
            buffer = ctypes.create_string_buffer(length.value)
            if not self.a.GetTokenInformation(token, 1, buffer, length.value, ctypes.byref(length)):
                _reject("PRIVATE_REQUIRED")
            self.sid = self.sid_text(ctypes.cast(buffer, ctypes.POINTER(p))[0])
        finally:
            _cleanup(lambda: self.close(token), token)

    def close(self, handle):
        if not self.k.CloseHandle(handle):
            _reject("FILES_UNCONFIRMED")

    def free(self, pointer):
        if self.k.LocalFree(pointer):
            _reject("FILES_UNCONFIRMED")

    def sid_text(self, pointer):
        result = ctypes.c_void_p()
        if not pointer or not self.a.ConvertSidToStringSidW(pointer, ctypes.byref(result)):
            _reject("PRIVATE_REQUIRED")
        try:
            return ctypes.wstring_at(result)
        finally:
            _cleanup(lambda: self.free(result), result)

    def mkdir(self, path):
        class Attributes(ctypes.Structure):
            _fields_ = [
                ("length", ctypes.c_uint32),
                ("descriptor", ctypes.c_void_p),
                ("inherit", ctypes.c_int),
            ]

        descriptor = ctypes.c_void_p()
        text = f"O:{self.sid}D:P(A;OICI;FA;;;{self.sid})"
        if not self.a.ConvertStringSecurityDescriptorToSecurityDescriptorW(
            text, 1, ctypes.byref(descriptor), None
        ):
            _reject("PRIVATE_REQUIRED")
        try:
            attributes = Attributes(ctypes.sizeof(Attributes), descriptor, False)
            if not self.k.CreateDirectoryW(str(path), ctypes.byref(attributes)):
                _reject("PATH_INVALID")
        finally:
            _cleanup(lambda: self.free(descriptor), descriptor)

    def inspect(self, handle, *, directory, protected=False):
        class Information(ctypes.Structure):
            _fields_ = [
                ("attributes", ctypes.c_uint32),
                ("times", ctypes.c_uint32 * 6),
                ("volume", ctypes.c_uint32),
                ("size", ctypes.c_uint32 * 2),
                ("links", ctypes.c_uint32),
                ("index", ctypes.c_uint32 * 2),
            ]

        class Identity(ctypes.Structure):
            _fields_ = [("volume", ctypes.c_uint64), ("id", ctypes.c_ubyte * 16)]

        info, identity = Information(), Identity()
        if not self.k.GetFileInformationByHandle(
            handle, ctypes.byref(info)
        ) or not self.k.GetFileInformationByHandleEx(
            handle, 18, ctypes.byref(identity), ctypes.sizeof(identity)
        ):
            _reject("PRIVATE_REQUIRED")
        if (
            info.attributes & 0x400
            or bool(info.attributes & 0x10) != directory
            or (not directory and info.links != 1)
        ):
            _reject("PATH_INVALID")
        owner, acl, descriptor = (ctypes.c_void_p() for _ in range(3))
        if self.a.GetSecurityInfo(
            handle,
            1,
            5,
            ctypes.byref(owner),
            None,
            ctypes.byref(acl),
            None,
            ctypes.byref(descriptor),
        ):
            _reject("PRIVATE_REQUIRED")
        try:
            control, revision = ctypes.c_uint16(), ctypes.c_uint32()
            size = (ctypes.c_uint32 * 3)()
            if (
                self.sid_text(owner) != self.sid
                or not acl
                or not self.a.GetSecurityDescriptorControl(
                    descriptor, ctypes.byref(control), ctypes.byref(revision)
                )
                or not control.value & 4
                or (protected and not control.value & 0x1000)
                or not self.a.GetAclInformation(acl, size, ctypes.sizeof(size), 2)
                or size[0] != 1
            ):
                _reject("PRIVATE_REQUIRED")
            ace = ctypes.c_void_p()
            if not self.a.GetAce(acl, 0, ctypes.byref(ace)):
                _reject("PRIVATE_REQUIRED")
            header = ctypes.string_at(ace, 8)
            flags = header[1]
            if (
                header[0] != 0
                or flags & ~0x13
                or flags & 8
                or (directory and flags & 3 != 3)
                or int.from_bytes(header[4:8], "little") != 0x1F01FF
                or self.sid_text(ace.value + 8) != self.sid
            ):
                _reject("PRIVATE_REQUIRED")
        finally:
            _cleanup(lambda: self.free(descriptor), descriptor)
        return identity.volume, bytes(identity.id).hex()

    def path_identity(self, path, directory, protected):
        handle = self.k.CreateFileW(str(path), 0x20080, 7, None, 3, 0x2200000, None)
        if handle == ctypes.c_void_p(-1).value:
            _reject("PATH_INVALID")
        try:
            return self.inspect(handle, directory=directory, protected=protected)
        finally:
            _cleanup(lambda: self.close(handle), handle)


def _windows():
    global _WINDOWS
    if _WINDOWS is None:
        _WINDOWS = _Windows()
    return _WINDOWS


def _path(path):
    if (
        not isinstance(path, Path)
        or not path.is_absolute()
        or ".." in path.parts
        or str(path).startswith(("\\\\", "//"))
        or path.is_reserved()
        or any(":" in item for item in path.parts[1:])
    ):
        _reject("PATH_INVALID")
    for item in (path, *path.parents):
        if (
            item.is_symlink()
            or item.is_junction()
            or (item.exists() and getattr(item.lstat(), "st_file_attributes", 0) & 0x400)
        ):
            _reject("PATH_INVALID")
    return path


def _inspect(path, *, directory=False, protected=False):
    _path(path)
    if os.name == "nt":
        return _windows().path_identity(path, directory, protected)
    info = path.lstat()
    if (
        (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)) is not True
        or info.st_uid != os.getuid()
        or stat.S_IMODE(info.st_mode) != (0o700 if directory else 0o600)
        or (not directory and info.st_nlink != 1)
    ):
        _reject("PRIVATE_REQUIRED")
    return info.st_dev, info.st_ino


def _mkdir(path):
    _path(path)
    if not path.parent.is_dir() or path.exists():
        _reject("PATH_INVALID")
    if os.name == "nt":
        _windows().mkdir(path)
    else:
        path.mkdir(mode=0o700)
    return _inspect(path, directory=True, protected=True)


def _sync(path):
    if os.name != "nt":
        descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(descriptor)
        finally:
            _cleanup(lambda: os.close(descriptor), descriptor)


def _rename(source, target):
    if target.exists():
        _reject("PATH_INVALID")
    if os.name == "nt":
        if not _windows().k.MoveFileExW(str(source), str(target), 8):
            _reject("FILES_UNCONFIRMED")
    else:
        library = ctypes.CDLL(None, use_errno=True)
        function = library.renameat2
        function.argtypes = [
            ctypes.c_int,
            ctypes.c_char_p,
            ctypes.c_int,
            ctypes.c_char_p,
            ctypes.c_uint,
        ]
        function.restype = ctypes.c_int
        if function(-100, os.fsencode(source), -100, os.fsencode(target), 1):
            _reject("FILES_UNCONFIRMED")
    _sync(target.parent)


def _write(path, value):
    pending = path.with_name(path.name + ".pending")
    raw = canonical(value)
    descriptor = os.open(pending, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with _stream(os.fdopen(descriptor, "wb")) as stream:
            if stream.write(raw) != len(raw):
                _reject("FILES_UNCONFIRMED")
            stream.flush()
            os.fsync(stream.fileno())
        _inspect(pending)
        _rename(pending, path)
    except Exception:
        # Never erase partial evidence or imply that an uncertain write rolled back.
        _reject("FILES_UNCONFIRMED")


def _opened_identity(descriptor):
    if os.name == "nt":
        import msvcrt

        return _windows().inspect(msvcrt.get_osfhandle(descriptor), directory=False)
    info = os.fstat(descriptor)
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != os.getuid()
        or stat.S_IMODE(info.st_mode) != 0o600
        or info.st_nlink != 1
    ):
        _reject("PRIVATE_REQUIRED")
    return info.st_dev, info.st_ino


def _read(path, *, maximum=32768, hashed=False):
    identity = _inspect(path)
    digest, raw, count = hashlib.sha256(), bytearray(), 0
    with _stream(path.open("rb")) as stream:
        if _opened_identity(stream.fileno()) != identity:
            _reject("PACKAGE_INVALID")
        while True:
            block = stream.read(min(65536, maximum - count + 1))
            if not block:
                break
            count += len(block)
            if count > maximum:
                _reject("PACKAGE_INVALID")
            digest.update(block)
            if not hashed:
                raw.extend(block)
    if _inspect(path) != identity:
        _reject("PACKAGE_INVALID")
    return (count, digest.hexdigest()) if hashed else bytes(raw)


def _pairs(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            _reject("PACKAGE_INVALID")
        value[key] = item
    return value


def _json(path):
    raw = _read(path)
    value = json.loads(
        raw, object_pairs_hook=_pairs, parse_constant=lambda _: _reject("PACKAGE_INVALID")
    )
    if canonical(value) != raw:
        _reject("PACKAGE_INVALID")
    return value


def _id(value):
    if type(value) is not str or _ID.fullmatch(value) is None:
        _reject("PATH_INVALID")
    return value


@dataclass
class BackupRoot:
    path: Path
    descriptor: RootDescriptor
    anchor: tuple
    _owner: int | None = field(default=None, init=False, repr=False)
    _poisoned: bool = field(default=False, init=False, repr=False)


@_closed
def open_root(path: Path, *, create=False, now):
    now = utc_clock(now)
    _path(path)
    if (
        type(create) is not bool
        or path == Path(path.anchor)
        or path == Path(__file__).resolve().parents[4]
    ):
        _reject("ROOT_INVALID")
    if create:
        _mkdir(path)
        descriptor = RootDescriptor(root_id=uuid4().hex, created_at=now)
        _write(path / "root.json", descriptor)
        lock = os.open(path / ".lock", os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with _stream(os.fdopen(lock, "wb")) as stream:
            stream.write(b"0")
            stream.flush()
            os.fsync(stream.fileno())
        _sync(path)
    descriptor = RootDescriptor.model_validate(_json(path / "root.json"))
    if descriptor.created_at > now:
        _reject("ROOT_INVALID")
    root = BackupRoot(
        path,
        descriptor,
        (
            _inspect(path, directory=True, protected=True),
            _inspect(path / "root.json"),
            _inspect(path / ".lock"),
            hashlib.sha256(_read(path / "root.json")).hexdigest(),
        ),
    )
    check_root(root)
    return root


@_closed
def check_root(root):
    if type(root) is not BackupRoot or root._poisoned:
        _reject("ROOT_INVALID")
    descriptor = RootDescriptor.model_validate(root.descriptor)
    if (
        (descriptor != RootDescriptor.model_validate(_json(root.path / "root.json")))
        or root.anchor
        != (
            _inspect(root.path, directory=True, protected=True),
            _inspect(root.path / "root.json"),
            _inspect(root.path / ".lock"),
            hashlib.sha256(_read(root.path / "root.json")).hexdigest(),
        )
        or (root.path / ".lock").stat().st_size != 1
    ):
        _reject("ROOT_INVALID")
    return None


@contextmanager
def locked(root):
    check_root(root)
    if root._owner is not None:
        _reject("BUSY")
    try:
        descriptor = os.open(root.path / ".lock", os.O_RDWR)
    except Exception:
        _reject("FILES_UNCONFIRMED")
    try:
        if _opened_identity(descriptor) != root.anchor[2]:
            _reject("ROOT_INVALID")
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            _reject("BUSY")
        check_root(root)
        root._owner = threading.get_ident()
        yield root
    finally:
        active = sys.exception()
        try:
            os.close(descriptor)
            root._owner = None
        except BaseException:
            root._poisoned = True
            _RETAINED.append(descriptor)
            if active is None:
                _reject("LOCK_UNCONFIRMED")


def _writable(root):
    check_root(root)
    if root._owner != threading.get_ident():
        _reject("LOCK_REQUIRED")


def _started(root, path, prefix):
    if not isinstance(path, Path) or path.parent != root.path or not path.name.startswith(prefix):
        _reject("PATH_INVALID")
    identity = _id(path.name.removeprefix(prefix))
    _inspect(path, directory=True, protected=True)
    value = _json(path / "started.json")
    restore = prefix == ".restore-"
    keys = {"contract", "root_id", "backup_id", "started_at", "restore_id" if restore else "reason"}
    if (
        type(value) is not dict
        or set(value) != keys
        or value["root_id"] != root.descriptor.root_id
        or value["contract"]
        != ("local-backup-restore-start/v1" if restore else "local-backup-start/v1")
        or _id(value["backup_id"]) != (value["backup_id"] if restore else identity)
        or (restore and _id(value["restore_id"]) != identity)
        or (not restore and value["reason"] not in _REASONS)
    ):
        _reject("PACKAGE_INVALID")
    utc_clock(value["started_at"])
    return value


def _stage(root, path, prefix):
    _writable(root)
    return _started(root, path, prefix)


@_closed
def begin(root, backup_id, *, reason, now):
    _writable(root)
    _id(backup_id)
    started_at = utc_text(now)
    if type(reason) is not str or reason not in _REASONS or (root.path / backup_id).exists():
        _reject("PACKAGE_INVALID")
    stage = root.path / (".partial-" + backup_id)
    _mkdir(stage)
    _write(
        stage / "started.json",
        dict(
            contract="local-backup-start/v1",
            root_id=root.descriptor.root_id,
            backup_id=backup_id,
            reason=reason,
            started_at=started_at,
        ),
    )
    return stage


def _package(root, path, *, manifest=None, partial=False):
    _inspect(path, directory=True, protected=True)
    if manifest is None:
        manifest = BackupManifest.model_validate(_json(path / "manifest.json"))
    else:
        manifest = BackupManifest.model_validate(manifest)
    if (
        manifest.root_id != root.descriptor.root_id
        or path.name != (".partial-" if partial else "") + manifest.backup_id
    ):
        _reject("PACKAGE_INVALID")
    expected = set(FILES.values()) | {"started.json"} | (set() if partial else {"manifest.json"})
    if {item.name for item in path.iterdir()} != expected:
        _reject("PACKAGE_INVALID")
    started = _json(path / "started.json")
    if started != dict(
        contract="local-backup-start/v1",
        root_id=manifest.root_id,
        backup_id=manifest.backup_id,
        reason=manifest.reason,
        started_at=utc_text(manifest.started_at),
    ):
        _reject("PACKAGE_INVALID")
    for key, name in FILES.items():
        info = getattr(manifest.files, key)
        if _read(path / name, maximum=MAX_FILE_BYTES, hashed=True) != (info.bytes, info.sha256):
            _reject("PACKAGE_INVALID")
    return manifest


@_closed
def publish(root, stage, manifest):
    _stage(root, stage, ".partial-")
    manifest = _package(root, stage, manifest=manifest, partial=True)
    target = root.path / manifest.backup_id
    _write(stage / "manifest.json", manifest)
    _sync(stage)
    _rename(stage, target)
    _package(root, target)
    check_root(root)
    return target


@_closed
def list_archives(root):
    check_root(root)
    values = []
    for path in _entries(root):
        if path.name in {"root.json", ".lock"}:
            continue
        if path.name.startswith((".partial-", ".restore-")):
            prefix = ".partial-" if path.name.startswith(".partial-") else ".restore-"
            _id(path.name.removeprefix(prefix))
            _inspect(path, directory=True, protected=True)
            continue
        _id(path.name)
        values.append(_package(root, path))
    check_root(root)
    return tuple(sorted(values, key=lambda value: (value.completed_at, value.backup_id)))


def _entries(root):
    with os.scandir(root.path) as entries:
        for count, entry in enumerate(entries, 1):
            if count > MAX_ENTRIES:
                _reject("PACKAGE_INVALID")
            yield root.path / entry.name


@_closed
def read_archive(root, backup_id):
    check_root(root)
    path = root.path / _id(backup_id)
    _package(root, path)
    check_root(root)
    return path


@_closed
def fail_stage(root, stage, *, code, confirmed):
    started = _stage(root, stage, ".partial-")
    if (
        code not in {"LOCAL_BACKUP_STAGE_FAILED", "LOCAL_BACKUP_OUTCOME_UNCONFIRMED"}
        or type(confirmed) is not bool
        or confirmed != (code == "LOCAL_BACKUP_STAGE_FAILED")
    ):
        _reject("PACKAGE_INVALID")
    _write(
        stage / "failure.json",
        dict(
            contract="local-backup-failure/v1",
            root_id=started["root_id"],
            backup_id=started["backup_id"],
            code=code,
            confirmed=confirmed,
        ),
    )


@_closed
def has_unconfirmed(root):
    check_root(root)
    for path in _entries(root):
        if not path.name.startswith(".partial-"):
            continue
        try:
            # Only this read helper may inspect a retained stage without holding the writer lock.
            started, failure = _started(root, path, ".partial-"), _json(path / "failure.json")
            if not {item.name for item in path.iterdir()} <= set(FILES.values()) | {
                "started.json",
                "failure.json",
                "manifest.json",
            }:
                return True
            for item in path.iterdir():
                _inspect(item)
            if (
                type(failure) is not dict
                or set(failure) != {"contract", "root_id", "backup_id", "code", "confirmed"}
                or type(failure["confirmed"]) is not bool
                or failure
                != dict(
                    contract="local-backup-failure/v1",
                    root_id=root.descriptor.root_id,
                    backup_id=path.name.removeprefix(".partial-"),
                    code="LOCAL_BACKUP_STAGE_FAILED",
                    confirmed=True,
                )
                or started["backup_id"] != failure["backup_id"]
            ):
                return True
        except Exception:
            return True
    check_root(root)
    return False


@_closed
def prune(root, candidates):
    _writable(root)
    if (
        type(candidates) is not tuple
        or len(candidates) > 2000
        or len(set(candidates)) != len(candidates)
    ):
        _reject("PACKAGE_INVALID")
    for value in candidates:
        _package(root, root.path / _id(value))
    removed = []
    for value in candidates:
        check_root(root)
        path = root.path / value
        _package(root, path)
        try:
            for name in (*FILES.values(), "started.json", "manifest.json"):
                _inspect(path / name)
                (path / name).unlink()
            path.rmdir()
            _sync(root.path)
        except Exception:
            _reject("FILES_UNCONFIRMED")
        removed.append(value)
    return tuple(removed)


@_closed
def begin_restore(root, restore_id, *, backup_id, now):
    _writable(root)
    started_at = utc_text(now)
    path = root.path / (".restore-" + _id(restore_id))
    _package(root, root.path / _id(backup_id))
    _mkdir(path)
    _write(
        path / "started.json",
        dict(
            contract="local-backup-restore-start/v1",
            root_id=root.descriptor.root_id,
            restore_id=restore_id,
            backup_id=backup_id,
            started_at=started_at,
        ),
    )
    return path


@_closed
def finish_restore(root, path, receipt):
    started = _stage(root, path, ".restore-")
    if (
        type(receipt) is not dict
        or any(receipt.get(key) != started[key] for key in ("root_id", "restore_id", "backup_id"))
        or {item.name for item in path.iterdir()} != {"started.json"}
        or len(canonical(receipt)) > 32768
    ):
        _reject("PACKAGE_INVALID")
    _write(path / "result.json", receipt)
