"""Stdlib-only inherited lifetime guard, not an execution or recovery approval.

Import performs no OS discovery. Tokens are permanent: neither rejection nor
close deletes them. A child must admit its inherited handle before importing
source/runtime code and keep that handle until process exit. Never explicitly
unlock a Linux flock: inherited descriptors share its open file description.
The boundary is trusted local storage/processes, not a malicious administrator
or protection against deliberate replacement of the guard root/host identity.
"""

import hashlib
import json
import os
import re
import secrets
import stat
import sys
import threading
from contextlib import contextmanager
from enum import StrEnum
from pathlib import Path
from uuid import UUID

VERSION = "fund-cash-process-guard/v1"
_FIELDS = {"version", "attempt_id", "host_fingerprint", "device", "file_id", "content_sha256"}
_HEX = re.compile(r"[0-9a-f]+\Z")
_MAX_CONTENT = 512
_RETAINED = []  # Parent-local unknown closes; never retry possibly-reused raw handles.


class GuardCode(StrEnum):
    INVALID_ATTEMPT = "FUND_CASH_GUARD_INVALID_ATTEMPT"
    INVALID_ANCHOR = "FUND_CASH_GUARD_INVALID_ANCHOR"
    INVALID_ROOT = "FUND_CASH_GUARD_INVALID_ROOT"
    INVALID_HANDLE = "FUND_CASH_GUARD_INVALID_HANDLE"
    UNSUPPORTED = "FUND_CASH_GUARD_UNSUPPORTED"
    HOST_MISMATCH = "FUND_CASH_GUARD_HOST_MISMATCH"
    NOT_FOUND = "FUND_CASH_GUARD_NOT_FOUND"
    EXISTS = "FUND_CASH_GUARD_EXISTS"
    IN_USE = "FUND_CASH_GUARD_IN_USE"
    UNSAFE_FILE = "FUND_CASH_GUARD_UNSAFE_FILE"
    IDENTITY_MISMATCH = "FUND_CASH_GUARD_IDENTITY_MISMATCH"
    CONTENT_MISMATCH = "FUND_CASH_GUARD_CONTENT_MISMATCH"
    IO_ERROR = "FUND_CASH_GUARD_IO_ERROR"
    CLOSED = "FUND_CASH_GUARD_CLOSED"
    CLEANUP_UNCONFIRMED = "FUND_CASH_GUARD_CLEANUP_UNCONFIRMED"
    PROBE_ONLY = "FUND_CASH_GUARD_PROBE_ONLY"


class GuardRejected(ValueError):
    def __init__(self, code=GuardCode.IO_ERROR):
        self.code = code if type(code) is GuardCode else GuardCode.IO_ERROR
        super().__init__(self.code.value)


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode(
        "ascii"
    )


def _hex(value, size):
    return type(value) is str and len(value) == size and _HEX.fullmatch(value) is not None


def _attempt(value):
    if not _hex(value, 32) or UUID(hex=value).hex != value:
        raise GuardRejected(GuardCode.INVALID_ATTEMPT)
    return value


def _pairs(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise GuardRejected(GuardCode.INVALID_ANCHOR)
        value[key] = item
    return value


def _anchor(value):
    if (
        type(value) is not dict
        or set(value) != _FIELDS
        or value["version"] != VERSION
        or not _hex(value["attempt_id"], 32)
        or not _hex(value["host_fingerprint"], 64)
        or not _hex(value["device"], 16)
        or not _hex(value["file_id"], 32)
        or not _hex(value["content_sha256"], 64)
    ):
        raise GuardRejected(GuardCode.INVALID_ANCHOR)
    return value.copy()


def _root(value):
    if not isinstance(value, Path) or not value.is_absolute() or ".." in value.parts:
        raise GuardRejected(GuardCode.INVALID_ROOT)
    return value


def _host_fingerprint():
    try:
        if sys.platform == "win32":
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"SOFTWARE\Microsoft\Cryptography",
                0,
                winreg.KEY_READ | winreg.KEY_WOW64_64KEY,
            ) as key:
                value, kind = winreg.QueryValueEx(key, "MachineGuid")
            if kind != winreg.REG_SZ or type(value) is not str or len(value) > 64:
                raise ValueError
            identity = UUID(value).hex
        elif sys.platform.startswith("linux"):
            with open("/etc/machine-id", "rb") as stream:
                value = stream.read(65)
            identity = value.decode("ascii").removesuffix("\n")
            if not _hex(identity, 32):
                raise ValueError
        else:
            raise ValueError
        return hashlib.sha256(
            (VERSION + "\0" + sys.platform + "\0" + identity).encode()
        ).hexdigest()
    except (OSError, ValueError, TypeError, ImportError):
        raise GuardRejected(GuardCode.UNSUPPORTED) from None


def _checked(backend, handle, anchor):
    identity = backend.validate(handle, anchor["attempt_id"] + ".guard")
    if identity != (anchor["device"], anchor["file_id"]):
        raise GuardRejected(GuardCode.IDENTITY_MISMATCH)
    raw = backend.read(handle)
    if type(raw) is not bytes or not 0 < len(raw) <= _MAX_CONTENT:
        raise GuardRejected(GuardCode.CONTENT_MISMATCH)
    try:
        body = json.loads(raw.decode("ascii"), object_pairs_hook=_pairs)
        if (
            type(body) is not dict
            or set(body) != {"version", "attempt_id", "host_fingerprint", "token"}
            or body["version"] != VERSION
            or body["attempt_id"] != anchor["attempt_id"]
            or body["host_fingerprint"] != anchor["host_fingerprint"]
            or not _hex(body["token"], 64)
            or _json(body) != raw
            or hashlib.sha256(raw).hexdigest() != anchor["content_sha256"]
        ):
            raise ValueError
    except (ValueError, TypeError, UnicodeError):
        raise GuardRejected(GuardCode.CONTENT_MISMATCH) from None


def _close_preserving(backend, handle, anchor=None):
    """Retain unknown local references; a primary rejection still takes precedence."""
    active = sys.exception()
    try:
        backend.close(handle)
        return True
    except BaseException:
        error = GuardRejected(GuardCode.CLEANUP_UNCONFIRMED)
        _RETAINED.append((backend, handle, anchor.copy() if anchor else None, error))
        if active is None:
            raise error from None
        return error


class Guard:
    """Own one local reference; copies inherited by a child are independent.

    anchor() is a copy of admitted metadata, not a new liveness check. Only a
    successful fresh probe proves exclusive admission at that instant.
    """

    def __init__(self, backend, handle, anchor, *, can_inherit=False):
        self._backend, self._handle, self._anchor = backend, handle, anchor.copy()
        self._lock = threading.RLock()
        self._close_error = None
        self._can_inherit = can_inherit

    def anchor(self):
        return self._anchor.copy()

    def close(self):
        """Close only this local reference; never unlock, unlink or rebuild."""
        with self._lock:
            if self._close_error is not None:
                if sys.exception() is None:
                    raise self._close_error
                return False
            if self._handle is not None:
                try:
                    confirmed = _close_preserving(self._backend, self._handle, self._anchor)
                except GuardRejected as error:
                    self._close_error = error
                    raise
                if confirmed is not True:
                    self._close_error = confirmed
                    return False
                self._handle = None
            return True

    @contextmanager
    def inheritance(self):
        """Yield Popen options/argv for one duplicate, retained through spawn.

        The caller must use close_fds and exactly this explicit handle list;
        never put a guard in a broad inheritable-handle spawn.
        """
        with self._lock:
            if self._close_error is not None:
                raise self._close_error
            if self._handle is None:
                raise GuardRejected(GuardCode.CLOSED)
            if not self._can_inherit:
                raise GuardRejected(GuardCode.PROBE_ONLY)
            handle = self._backend.duplicate(self._handle)
            try:
                yield {
                    "popen_options": self._backend.options(handle),
                    "arguments": [str(handle), _json(self._anchor).decode("ascii")],
                }
            finally:
                try:
                    confirmed = _close_preserving(self._backend, handle, self._anchor)
                except GuardRejected as error:
                    self._close_error = error
                    raise
                if confirmed is not True:
                    self._close_error = confirmed


def create_guard(root: Path, attempt_id: str) -> Guard:
    """Create a new token exclusively. Existing/partial tokens are never replaced."""
    attempt_id, root = _attempt(attempt_id), _root(root)
    host, backend = _host_fingerprint(), _backend()
    handle = backend.open(root, attempt_id + ".guard", create=True)
    try:
        raw = _json(
            {
                "version": VERSION,
                "attempt_id": attempt_id,
                "host_fingerprint": host,
                "token": secrets.token_hex(32),
            }
        )
        backend.write(handle, raw)
        device, file_id = backend.validate(handle, attempt_id + ".guard")
        anchor = {
            "version": VERSION,
            "attempt_id": attempt_id,
            "host_fingerprint": host,
            "device": device,
            "file_id": file_id,
            "content_sha256": hashlib.sha256(raw).hexdigest(),
        }
        _anchor(anchor)
        _checked(backend, handle, anchor)
        return Guard(backend, handle, anchor, can_inherit=True)
    except BaseException:
        _close_preserving(backend, handle)
        raise


def probe_guard(root: Path, anchor: dict) -> Guard:
    """Acquire a fresh exclusive reference and recheck host, inode/ID and token.

    Missing, busy or replaced guards fail closed, never create a replacement.
    This is process-liveness evidence only, not original DB outcome resolution.
    """
    anchor, root = _anchor(anchor), _root(root)
    if _host_fingerprint() != anchor["host_fingerprint"]:
        raise GuardRejected(GuardCode.HOST_MISMATCH)
    backend = _backend()
    handle = backend.open(root, anchor["attempt_id"] + ".guard", create=False)
    try:
        _checked(backend, handle, anchor)
        return Guard(backend, handle, anchor)
    except BaseException:
        _close_preserving(backend, handle, anchor)
        raise


def admit_inherited(raw_handle: str, anchor_json: str) -> int:
    """Validate BEFORE runtime imports, then prevent onward inheritance/close.

    Never close this inherited reference, even on validation failure. Its owner
    is the child process lifetime, not a with block or Python file object.
    """
    if (
        type(raw_handle) is not str
        or not raw_handle.isascii()
        or not raw_handle.isdecimal()
        or len(raw_handle) > 19
        or str(int(raw_handle)) != raw_handle
        or not 0 <= int(raw_handle) < 2**63
    ):
        raise GuardRejected(GuardCode.INVALID_HANDLE)
    handle = int(raw_handle)
    try:
        if type(anchor_json) is not str or len(anchor_json) > 1024:
            raise ValueError
        anchor = _anchor(json.loads(anchor_json, object_pairs_hook=_pairs))
        if _json(anchor).decode("ascii") != anchor_json:
            raise ValueError
    except (ValueError, TypeError, UnicodeError):
        raise GuardRejected(GuardCode.INVALID_ANCHOR) from None
    if _host_fingerprint() != anchor["host_fingerprint"]:
        raise GuardRejected(GuardCode.HOST_MISMATCH)
    backend = _backend()
    _checked(backend, handle, anchor)
    backend.admit(handle)
    return handle


def _backend():
    if sys.platform == "win32":
        return _Windows()
    if sys.platform.startswith("linux"):
        return _Linux()
    raise GuardRejected(GuardCode.UNSUPPORTED)


def _os_error(error):
    import errno

    code = GuardCode.IO_ERROR
    if isinstance(error, FileExistsError) or getattr(error, "winerror", None) in (80, 183):
        code = GuardCode.EXISTS
    elif isinstance(error, FileNotFoundError):
        code = GuardCode.NOT_FOUND
    elif getattr(error, "winerror", None) in (32, 33) or error.errno in (
        errno.EAGAIN,
        errno.EACCES,
    ):
        code = GuardCode.IN_USE
    elif error.errno in (errno.ELOOP, errno.ENOTDIR):
        code = GuardCode.UNSAFE_FILE
    raise GuardRejected(code) from None


def _linux_mount(path, device, raw):
    """Use the kernel's longest covering mount, never filesystem-name guesses."""
    try:
        if type(raw) is not bytes or not 0 < len(raw) <= 2 * 1024 * 1024:
            raise ValueError
        matches = []
        for line in raw.decode("utf-8").splitlines():
            before, after = line.split(" - ", 1)
            fields, tail = before.split(), after.split()
            mount = re.sub(r"\\([0-7]{3})", lambda item: chr(int(item[1], 8)), fields[4])
            mount = Path(mount)
            if path == mount or mount in path.parents:
                matches.append((len(mount.parts), fields[2], tail[0]))
        _, mounted_device, kind = max(matches)
        if mounted_device != device or kind not in {"ext4", "xfs", "btrfs", "tmpfs", "overlay"}:
            raise ValueError
    except (ValueError, IndexError, UnicodeError):
        raise GuardRejected(GuardCode.UNSUPPORTED) from None


class _Linux:
    def _directory(self, root):
        handle = None
        try:
            flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
            handle = os.open("/", flags)
            for part in root.parts[1:]:
                following = os.open(part, flags, dir_fd=handle)
                previous, handle = handle, following
                _close_preserving(self, previous)
            info = os.fstat(handle)
            with open("/proc/self/mountinfo", "rb") as stream:
                mounts = stream.read(2 * 1024 * 1024 + 1)
            _linux_mount(root, f"{os.major(info.st_dev)}:{os.minor(info.st_dev)}", mounts)
            return handle
        except BaseException:
            if handle is not None:
                _close_preserving(self, handle)
            raise

    def open(self, root, name, *, create):
        import fcntl

        directory = handle = None
        try:
            directory = self._directory(root)
            flags = os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK
            if create:
                flags |= os.O_CREAT | os.O_EXCL
            handle = os.open(name, flags, 0o600, dir_fd=directory)
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            previous, directory = directory, None
            _close_preserving(self, previous)
            return handle
        except BaseException as error:
            if handle is not None:
                _close_preserving(self, handle)
            if isinstance(error, OSError):
                _os_error(error)
            raise
        finally:
            if directory is not None:
                _close_preserving(self, directory)

    def validate(self, handle, name):
        try:
            info = os.fstat(handle)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise GuardRejected(GuardCode.UNSAFE_FILE)
            location = Path(os.readlink(f"/proc/self/fd/{handle}"))
            if not location.is_absolute() or location.name != name:
                raise GuardRejected(GuardCode.UNSAFE_FILE)
            directory = self._directory(location.parent)
            try:
                named = os.stat(name, dir_fd=directory, follow_symlinks=False)
                if not stat.S_ISREG(named.st_mode) or (named.st_dev, named.st_ino) != (
                    info.st_dev,
                    info.st_ino,
                ):
                    raise GuardRejected(GuardCode.IDENTITY_MISMATCH)
            finally:
                _close_preserving(self, directory)
            return f"{info.st_dev:016x}", f"{info.st_ino:032x}"
        except OSError as error:
            _os_error(error)

    @staticmethod
    def read(handle):
        try:
            return os.pread(handle, _MAX_CONTENT + 1, 0)
        except OSError as error:
            _os_error(error)

    @staticmethod
    def write(handle, raw):
        try:
            offset = 0
            while offset < len(raw):
                count = os.write(handle, raw[offset:])
                if count <= 0:
                    raise GuardRejected(GuardCode.IO_ERROR)
                offset += count
            os.fsync(handle)
        except OSError as error:
            _os_error(error)

    @staticmethod
    def close(handle):
        os.close(handle)  # LOCK_UN here would incorrectly release the child's OFD lock.

    @staticmethod
    def duplicate(handle):
        try:
            return os.dup(handle)  # noninheritable until Popen pass_fds in its child
        except OSError as error:
            _os_error(error)

    @staticmethod
    def options(handle):
        return {"pass_fds": (handle,), "close_fds": True}

    @staticmethod
    def admit(handle):
        import fcntl

        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            os.set_inheritable(handle, False)
        except OSError as error:
            _os_error(error)


class _Windows:
    """Windows NTFS share=0 open-file object; duplicates retain the same share lock."""

    def __init__(self):
        import ctypes
        from ctypes import wintypes as wt

        class Information(ctypes.Structure):
            _fields_ = [
                ("attributes", wt.DWORD),
                ("created", wt.FILETIME),
                ("accessed", wt.FILETIME),
                ("written", wt.FILETIME),
                ("volume", wt.DWORD),
                ("size_high", wt.DWORD),
                ("size_low", wt.DWORD),
                ("links", wt.DWORD),
                ("index_high", wt.DWORD),
                ("index_low", wt.DWORD),
            ]

        self.ct, self.wt, self.Information = ctypes, wt, Information
        self.api = ctypes.WinDLL("kernel32", use_last_error=True)
        signatures = {
            "CreateFileW": (
                [wt.LPCWSTR, wt.DWORD, wt.DWORD, wt.LPVOID, wt.DWORD, wt.DWORD, wt.HANDLE],
                wt.HANDLE,
            ),
            "CloseHandle": ([wt.HANDLE], wt.BOOL),
            "GetFileInformationByHandle": ([wt.HANDLE, ctypes.POINTER(Information)], wt.BOOL),
            "GetFinalPathNameByHandleW": ([wt.HANDLE, wt.LPWSTR, wt.DWORD, wt.DWORD], wt.DWORD),
            "GetDriveTypeW": ([wt.LPCWSTR], wt.UINT),
            "GetVolumeInformationW": (
                [
                    wt.LPCWSTR,
                    wt.LPWSTR,
                    wt.DWORD,
                    wt.LPDWORD,
                    wt.LPDWORD,
                    wt.LPDWORD,
                    wt.LPWSTR,
                    wt.DWORD,
                ],
                wt.BOOL,
            ),
            "GetFileType": ([wt.HANDLE], wt.DWORD),
            "SetFilePointerEx": (
                [wt.HANDLE, ctypes.c_longlong, ctypes.c_void_p, wt.DWORD],
                wt.BOOL,
            ),
            "ReadFile": ([wt.HANDLE, wt.LPVOID, wt.DWORD, wt.LPDWORD, wt.LPVOID], wt.BOOL),
            "WriteFile": ([wt.HANDLE, wt.LPCVOID, wt.DWORD, wt.LPDWORD, wt.LPVOID], wt.BOOL),
            "FlushFileBuffers": ([wt.HANDLE], wt.BOOL),
            "GetCurrentProcess": ([], wt.HANDLE),
            "DuplicateHandle": (
                [
                    wt.HANDLE,
                    wt.HANDLE,
                    wt.HANDLE,
                    ctypes.POINTER(wt.HANDLE),
                    wt.DWORD,
                    wt.BOOL,
                    wt.DWORD,
                ],
                wt.BOOL,
            ),
            "SetHandleInformation": ([wt.HANDLE, wt.DWORD, wt.DWORD], wt.BOOL),
        }
        for name, (arguments, result) in signatures.items():
            function = getattr(self.api, name)
            function.argtypes, function.restype = arguments, result

    def _ok(self, result):
        if not result:
            _os_error(self.ct.WinError(self.ct.get_last_error()))
        return result

    def _open(self, path, *, directory=False, create=False):
        handle = self.api.CreateFileW(
            str(path),
            0x80 if directory else 0xC0000000,
            3 if directory else 0,
            None,
            1 if create else 3,
            0x00200000 | (0x02000000 if directory else 0x80),
            None,
        )
        if handle == self.ct.c_void_p(-1).value:
            _os_error(self.ct.WinError(self.ct.get_last_error()))
        return handle

    def _info(self, handle):
        value = self.Information()
        self._ok(self.api.GetFileInformationByHandle(handle, self.ct.byref(value)))
        if value.attributes & 0x400:  # Every reparse tag, not just symbolic links.
            raise GuardRejected(GuardCode.UNSAFE_FILE)
        return value

    def _volume(self, root):
        if not re.fullmatch(r"[A-Za-z]:\\", root.anchor):
            raise GuardRejected(GuardCode.UNSUPPORTED)
        if self.api.GetDriveTypeW(root.anchor) != 3:
            raise GuardRejected(GuardCode.UNSUPPORTED)
        filesystem = self.ct.create_unicode_buffer(32)
        self._ok(
            self.api.GetVolumeInformationW(
                root.anchor, None, 0, None, None, None, filesystem, len(filesystem)
            )
        )
        if filesystem.value != "NTFS":
            raise GuardRejected(GuardCode.UNSUPPORTED)

    @contextmanager
    def _directories(self, root):
        self._volume(root)
        handles = []
        try:
            # No FILE_SHARE_DELETE: ancestors cannot be swapped while opening.
            for path in [*reversed(root.parents), root]:
                handle = self._open(path, directory=True)
                handles.append(handle)
                if not self._info(handle).attributes & 0x10:
                    raise GuardRejected(GuardCode.UNSAFE_FILE)
            yield
        finally:
            for handle in reversed(handles):
                _close_preserving(self, handle)

    def open(self, root, name, *, create):
        with self._directories(root):
            return self._open(root / name, create=create)

    def validate(self, handle, name):
        info = self._info(handle)
        if info.attributes & 0x10 or info.links != 1 or self.api.GetFileType(handle) != 1:
            raise GuardRejected(GuardCode.UNSAFE_FILE)
        buffer = self.ct.create_unicode_buffer(32768)
        length = self._ok(self.api.GetFinalPathNameByHandleW(handle, buffer, len(buffer), 0))
        if length >= len(buffer) or not buffer.value.startswith("\\\\?\\"):
            raise GuardRejected(GuardCode.UNSAFE_FILE)
        path = Path(buffer.value[4:])
        if path.name != name:
            raise GuardRejected(GuardCode.UNSAFE_FILE)
        with self._directories(path.parent):
            pass
        return f"{info.volume:016x}", f"{(info.index_high << 32) | info.index_low:032x}"

    def read(self, handle):
        self._ok(self.api.SetFilePointerEx(handle, 0, None, 0))
        output, count = self.ct.create_string_buffer(_MAX_CONTENT + 1), self.wt.DWORD()
        self._ok(self.api.ReadFile(handle, output, len(output), self.ct.byref(count), None))
        return output.raw[: count.value]

    def write(self, handle, raw):
        count = self.wt.DWORD()
        self._ok(self.api.WriteFile(handle, raw, len(raw), self.ct.byref(count), None))
        if count.value != len(raw):
            raise GuardRejected(GuardCode.IO_ERROR)
        self._ok(self.api.FlushFileBuffers(handle))

    def close(self, handle):
        self._ok(self.api.CloseHandle(handle))

    def duplicate(self, handle):
        output = self.wt.HANDLE()
        process = self.api.GetCurrentProcess()
        self._ok(
            self.api.DuplicateHandle(process, handle, process, self.ct.byref(output), 0, True, 2)
        )
        return output.value

    @staticmethod
    def options(handle):
        import subprocess

        startup = subprocess.STARTUPINFO()
        startup.lpAttributeList = {"handle_list": [handle]}
        return {"startupinfo": startup, "close_fds": True}

    def admit(self, handle):
        # Clear inheritance and set PROTECT_FROM_CLOSE only in the child. The
        # parent's references remain normally closable; process exit reaps all.
        self._ok(self.api.SetHandleInformation(handle, 3, 2))
