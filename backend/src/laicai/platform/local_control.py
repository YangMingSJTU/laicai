"""Private, instance-bound cooperative API control. Import performs no IO.

Native birth ticks are Windows FILETIME ticks (100ns since 1601), not .NET ticks.
These capabilities control only an explicitly launched local API, never a Worker.
"""

import ctypes
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import socket
import stat
import sys
import time
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

REPO = Path(__file__).absolute().parents[4]
CAP = 32 * 1024
HASH = re.compile(r"[0-9a-f]{64}")
ID = re.compile(r"[0-9a-f]{32}")
NATIVE_FIELDS = {"pid", "created_at_ticks", "image", "parent_pid"}
PREPARED = "local-api-control-prepared/v2"
READY = "local-api-control-ready/v2"
STOP = "local-api-control-stop/v2"
RESULT = "local-api-control-result/v2"
INDEX = "local-api-control-index/v2"
LAUNCH = "local-api-control-launch/v2"


class ControlError(ValueError):
    def __init__(self):
        super().__init__("LOCAL_API_CONTROL_UNCONFIRMED")


class NotReady(ControlError):
    pass


def require(value):
    if not value:
        raise ControlError()


def now():
    return datetime.now(UTC).isoformat()


def clock(value):
    require(
        type(value) is str
        and re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|\+00:00)", value)
    )
    result = datetime.fromisoformat(value)
    require(result.utcoffset().total_seconds() == 0)
    return result


def closed(value, keys):
    require(type(value) is dict and set(value) == set(keys))
    return value


def encode(value):
    raw = json.dumps(
        value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    require(0 < len(raw) <= CAP)
    return raw


def decode(raw):
    require(type(raw) is bytes and 0 < len(raw) <= CAP)

    def pairs(items):
        value = {}
        for key, item in items:
            require(key not in value)
            value[key] = item
        return value

    def invalid(_value):
        raise ControlError()

    return json.loads(raw, object_pairs_hook=pairs, parse_float=invalid, parse_constant=invalid)


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _same_path(left, right):
    return os.path.normcase(os.path.abspath(left)) == os.path.normcase(os.path.abspath(right))


def _unlinked(path):
    path = Path(path)
    require(path.is_absolute() and not str(path).startswith(("\\\\", "//")))
    for item in (path, *path.parents):
        if item.exists():
            require(not item.is_symlink() and not item.is_junction())
    return path


def _read(path):
    path = _unlinked(path)
    if not path.exists():
        raise NotReady()
    before = path.stat()
    require(stat.S_ISREG(before.st_mode) and before.st_nlink == 1 and 0 < before.st_size <= CAP)
    with path.open("rb") as stream:
        raw = stream.read(CAP + 1)
        opened = os.fstat(stream.fileno())
    after = path.stat()

    def identity(info):
        return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns

    require(identity(before) == identity(opened) == identity(after) and len(raw) == before.st_size)
    return decode(raw), _sha(raw)


def _write(path, value):
    """Publish complete bytes once; Windows rename never overwrites an existing name."""
    path = _unlinked(path)
    require(sys.platform == "win32")
    raw = encode(value)
    temporary = path.with_name(path.name + ".pending")
    require(not path.exists() and not temporary.exists())
    with temporary.open("xb") as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
    os.rename(temporary, path)
    require(path.read_bytes() == raw)
    return _sha(raw)


def _windows():
    require(sys.platform == "win32")
    from ctypes import wintypes

    return (
        wintypes,
        ctypes.WinDLL("kernel32", use_last_error=True),
        ctypes.WinDLL("advapi32", use_last_error=True),
    )


def _security():
    """Current user SID and an owner+SYSTEM-only protected directory descriptor."""
    w, kernel, api = _windows()
    kernel.GetCurrentProcess.restype = w.HANDLE
    api.OpenProcessToken.argtypes = [w.HANDLE, w.DWORD, ctypes.POINTER(w.HANDLE)]
    api.GetTokenInformation.argtypes = [
        w.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        w.DWORD,
        ctypes.POINTER(w.DWORD),
    ]
    api.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(w.LPWSTR)]
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.CloseHandle.argtypes = [w.HANDLE]
    token, size, sid_text = w.HANDLE(), w.DWORD(), w.LPWSTR()
    require(api.OpenProcessToken(kernel.GetCurrentProcess(), 8, ctypes.byref(token)))
    try:
        api.GetTokenInformation(token, 1, None, 0, ctypes.byref(size))
        require(0 < size.value <= 65536)
        buffer = ctypes.create_string_buffer(size.value)
        require(api.GetTokenInformation(token, 1, buffer, size, ctypes.byref(size)))
        sid = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_void_p))[0]
        require(api.ConvertSidToStringSidW(sid, ctypes.byref(sid_text)))
        owner = sid_text.value
        require(type(owner) is str and re.fullmatch(r"S-1-[0-9-]+", owner))
        return owner, f"O:{owner}D:P(A;OICI;FA;;;SY)(A;OICI;FA;;;{owner})"
    finally:
        if sid_text:
            kernel.LocalFree(sid_text)
        kernel.CloseHandle(token)


def _descriptor_text(pointer):
    w, kernel, api = _windows()
    text = w.LPWSTR()
    api.ConvertSecurityDescriptorToStringSecurityDescriptorW.argtypes = [
        ctypes.c_void_p,
        w.DWORD,
        w.DWORD,
        ctypes.POINTER(w.LPWSTR),
        ctypes.POINTER(w.DWORD),
    ]
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    require(
        api.ConvertSecurityDescriptorToStringSecurityDescriptorW(
            pointer, 1, 5, ctypes.byref(text), None
        )
    )
    try:
        return text.value
    finally:
        kernel.LocalFree(text)


@contextmanager
def _descriptor():
    w, kernel, api = _windows()
    _, sddl = _security()
    pointer = ctypes.c_void_p()
    api.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
        w.LPCWSTR,
        w.DWORD,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(w.DWORD),
    ]
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    require(
        api.ConvertStringSecurityDescriptorToSecurityDescriptorW(
            sddl, 1, ctypes.byref(pointer), None
        )
    )
    try:
        yield pointer
    finally:
        kernel.LocalFree(pointer)


def _private(path, *, create=False):
    path = _unlinked(path)
    w, kernel, api = _windows()

    class Attributes(ctypes.Structure):
        _fields_ = [("length", w.DWORD), ("descriptor", ctypes.c_void_p), ("inherit", w.BOOL)]

    with _descriptor() as expected:
        if create:
            attributes = Attributes(ctypes.sizeof(Attributes), expected, False)
            kernel.CreateDirectoryW.argtypes = [w.LPCWSTR, ctypes.POINTER(Attributes)]
            require(kernel.CreateDirectoryW(str(path), ctypes.byref(attributes)))
        require(path.is_dir())
        actual = ctypes.c_void_p()
        api.GetNamedSecurityInfoW.argtypes = [
            w.LPWSTR,
            ctypes.c_int,
            w.DWORD,
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_void_p),
        ]
        kernel.LocalFree.argtypes = [ctypes.c_void_p]
        require(
            api.GetNamedSecurityInfoW(str(path), 1, 5, None, None, None, None, ctypes.byref(actual))
            == 0
        )
        try:
            require(_descriptor_text(actual) == _descriptor_text(expected))
        finally:
            kernel.LocalFree(actual)
    return path


def _root(*, create=False):
    value = os.environ.get("LOCALAPPDATA")
    require(type(value) is str and bool(value))
    base = _unlinked(Path(value))
    require(base.is_dir())
    path = base / "LaicaiApiControl"
    if not path.exists():
        if not create:
            raise NotReady()
        return _private(path, create=True)
    return _private(path)


def _directory(value):
    path, root = _unlinked(Path(value)), _root()
    require(path.parent == root and ID.fullmatch(path.name))
    return _private(path)


def _index(port):
    require(type(port) is int and 1024 <= port <= 65535)
    key = _sha(encode([str(REPO), "127.0.0.1", port]))
    return _root() / (key + ".json")


class NativeProcess:
    """Hold the exact original Windows process; never terminate or adopt a reused PID."""

    def __init__(self, pid):
        self.handle = None
        self.close_attempted = False
        self.cleanup_confirmed = True
        w, kernel, _ = _windows()
        kernel.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
        kernel.OpenProcess.restype = w.HANDLE
        kernel.CloseHandle.argtypes = [w.HANDLE]
        kernel.CloseHandle.restype = w.BOOL
        kernel.GetExitCodeProcess.argtypes = [w.HANDLE, ctypes.POINTER(w.DWORD)]
        kernel.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
        kernel.QueryFullProcessImageNameW.argtypes = [
            w.HANDLE,
            w.DWORD,
            w.LPWSTR,
            ctypes.POINTER(w.DWORD),
        ]
        kernel.GetProcessTimes.argtypes = [w.HANDLE] + [ctypes.POINTER(w.FILETIME)] * 4
        self.kernel, self.w = kernel, w
        require(type(pid) is int and 0 < pid < 2**32)
        self.handle = kernel.OpenProcess(0x1000 | 0x0400 | 0x100000, False, pid)
        require(bool(self.handle))
        self.cleanup_confirmed = False
        try:
            created, exited, system, user = [w.FILETIME() for _ in range(4)]
            require(
                kernel.GetProcessTimes(
                    self.handle, *map(ctypes.byref, (created, exited, system, user))
                )
            )
            text, size = ctypes.create_unicode_buffer(32768), w.DWORD(32768)
            require(kernel.QueryFullProcessImageNameW(self.handle, 0, text, ctypes.byref(size)))

            class Basic(ctypes.Structure):
                _fields_ = [
                    ("exit", w.LONG),
                    ("peb", ctypes.c_void_p),
                    ("affinity", ctypes.c_size_t),
                    ("priority", w.LONG),
                    ("pid", ctypes.c_size_t),
                    ("parent", ctypes.c_size_t),
                ]

            query = ctypes.WinDLL("ntdll").NtQueryInformationProcess
            query.argtypes = [w.HANDLE, w.ULONG, ctypes.c_void_p, w.ULONG, ctypes.c_void_p]
            query.restype = w.LONG
            basic = Basic()
            require(query(self.handle, 0, ctypes.byref(basic), ctypes.sizeof(basic), None) == 0)
            require(basic.pid == pid)
            self.identity = {
                "pid": pid,
                "created_at_ticks": (created.dwHighDateTime << 32) + created.dwLowDateTime,
                "image": text.value,
                "parent_pid": basic.parent,
            }
        except BaseException as primary:
            try:
                self.close()
            except BaseException:
                self._retain_cleanup(primary)
            raise

    def _retain_cleanup(self, primary):
        # Private resource ownership only; never render this reference or retry an
        # unknown close, since Windows may already have reused the handle value.
        if self.cleanup_confirmed is not True:
            try:
                retained = getattr(primary, "_native_cleanup_retained", ())
                if type(retained) is not tuple:
                    retained = ()
                if not any(item is self for item in retained):
                    primary._native_cleanup_retained = (*retained, self)
                primary.cleanup_confirmed = False
            except BaseException:
                pass

    def close(self):
        if self.handle:
            try:
                require(not self.close_attempted)
                self.close_attempted = True
                self.cleanup_confirmed = False
                require(self.kernel.CloseHandle(self.handle))
            except BaseException as primary:
                self._retain_cleanup(primary)
                raise
            self.handle = None
            self.cleanup_confirmed = True

    def _usable(self):
        require(bool(self.handle) and not self.close_attempted)

    def exit_code(self):
        self._usable()
        code = self.w.DWORD()
        require(self.kernel.GetExitCodeProcess(self.handle, ctypes.byref(code)))
        return code.value

    def wait(self, deadline):
        self._usable()
        remaining = max(0, int((deadline - time.monotonic()) * 1000))
        require(self.kernel.WaitForSingleObject(self.handle, remaining) == 0)
        return self.exit_code()

    def __enter__(self):
        self._usable()
        return self

    def __exit__(self, _kind, primary, _traceback):
        try:
            self.close()
        except BaseException:
            if primary is None:
                raise
            self._retain_cleanup(primary)
        return False


def _native(value):
    closed(value, NATIVE_FIELDS)
    require(type(value["pid"]) is int and 0 < value["pid"] < 2**32)
    require(type(value["parent_pid"]) is int and 0 < value["parent_pid"] < 2**32)
    require(type(value["created_at_ticks"]) is int and 0 < value["created_at_ticks"] < 2**63)
    require(type(value["image"]) is str and Path(value["image"]).is_absolute())
    return value


def _listeners(port):
    w, _, _ = _windows()
    function = ctypes.WinDLL("iphlpapi", use_last_error=True).GetExtendedTcpTable
    function.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(w.ULONG),
        w.BOOL,
        w.ULONG,
        w.ULONG,
        w.ULONG,
    ]
    function.restype = w.DWORD
    owners = set()
    for family, width, local, state, pid in (
        (socket.AF_INET, 24, 8, 0, 20),
        (socket.AF_INET6, 56, 20, 48, 52),
    ):
        size = w.ULONG()
        require(function(None, ctypes.byref(size), False, family, 5, 0) == 122)
        require(4 <= size.value <= 4 * 1024 * 1024)
        buffer = ctypes.create_string_buffer(size.value)
        require(function(buffer, ctypes.byref(size), False, family, 5, 0) == 0)
        raw = buffer.raw[: size.value]
        count = int.from_bytes(raw[:4], "little")
        require(4 + width * count <= len(raw))
        for index in range(count):
            row = raw[4 + width * index : 4 + width * (index + 1)]
            actual_port = socket.ntohs(int.from_bytes(row[local : local + 4], "little") & 65535)
            if actual_port == port and int.from_bytes(row[state : state + 4], "little") == 2:
                owners.add(int.from_bytes(row[pid : pid + 4], "little"))
    return owners


def _launch(directory, *, indexed=True):
    directory = _directory(directory)
    launch, digest = _read(directory / "launch.json")
    closed(
        launch,
        {
            "contract",
            "launch_id",
            "created_at",
            "repo",
            "host",
            "port",
            "nonce",
            "expected",
            "base_executable",
            "access_configuration_fingerprint",
            "probe_key",
        },
    )
    require(launch["contract"] == LAUNCH and launch["launch_id"] == directory.name)
    require(launch["repo"] == str(REPO) and launch["host"] == "127.0.0.1")
    require(type(launch["port"]) is int and 1024 <= launch["port"] <= 65535)
    require(type(launch["nonce"]) is str and HASH.fullmatch(launch["nonce"]))
    require(type(launch["probe_key"]) is str and HASH.fullmatch(launch["probe_key"]))
    require(not hmac.compare_digest(launch["probe_key"], launch["nonce"]))
    require(
        type(launch["access_configuration_fingerprint"]) is str
        and HASH.fullmatch(launch["access_configuration_fingerprint"])
    )
    require(
        type(launch["base_executable"]) is str and Path(launch["base_executable"]).is_absolute()
    )
    require(clock(launch["created_at"]) <= datetime.now(UTC))
    from laicai.platform.runtime_identity import ExpectedIdentity

    expected = ExpectedIdentity.model_validate(launch["expected"])
    require(expected.model_dump(mode="json") == launch["expected"])
    if indexed:
        index, _ = _read(_index(launch["port"]))
        require(
            encode(index)
            == encode(
                {
                    "contract": INDEX,
                    "repo": str(REPO),
                    "host": launch["host"],
                    "port": launch["port"],
                    "control_directory": str(directory),
                    "launch_id": launch["launch_id"],
                    "launch_sha256": digest,
                }
            )
        )
    return directory, launch, digest


def prepare(*, host, port):
    require(host == "127.0.0.1" and type(port) is int and 1024 <= port <= 65535)
    from laicai.platform.access_control import access_configuration_fingerprint
    from laicai.platform.config import Settings
    from laicai.platform.runtime_identity import expected_identity

    settings = Settings()
    require(not settings.auth_enabled or settings.auth_origin == f"http://127.0.0.1:{port}")
    expected = expected_identity(settings).model_dump(mode="json")
    configuration = access_configuration_fingerprint(settings)
    root = _root(create=True)
    require(not _index(port).exists() and not _index(port).with_suffix(".json.pending").exists())
    identifier = uuid4().hex
    directory = _private(root / identifier, create=True)
    launch = {
        "contract": LAUNCH,
        "launch_id": identifier,
        "created_at": now(),
        "repo": str(REPO),
        "host": host,
        "port": port,
        "nonce": os.urandom(32).hex(),
        "expected": expected,
        "base_executable": str(Path(sys._base_executable).absolute()),
        "access_configuration_fingerprint": configuration,
        "probe_key": secrets.token_hex(32),
    }
    digest = _write(directory / "launch.json", launch)
    _write(
        _index(port),
        {
            "contract": INDEX,
            "repo": str(REPO),
            "host": host,
            "port": port,
            "control_directory": str(directory),
            "launch_id": identifier,
            "launch_sha256": digest,
        },
    )
    return {
        "contract": PREPARED,
        "control_directory": str(directory),
        "launch_id": identifier,
        "launch_sha256": digest,
    }


def _ready(directory, launch, digest):
    value, ready_hash = _read(directory / "ready.json")
    closed(
        value,
        {
            "contract",
            "control_directory",
            "launch_id",
            "launch_sha256",
            "runtime",
            "server",
            "launcher",
        },
    )
    require(value["contract"] == READY and value["control_directory"] == str(directory))
    require(value["launch_id"] == launch["launch_id"] and value["launch_sha256"] == digest)
    from laicai.platform.runtime_identity import RuntimeIdentity

    runtime = RuntimeIdentity.model_validate(value["runtime"])
    require(runtime.model_dump(mode="json") == value["runtime"])
    from uuid import UUID

    require(str(UUID(value["runtime"]["api_instance_id"])) == value["runtime"]["api_instance_id"])
    for key in (
        "schema_revision",
        "source_fingerprint",
        "database_target_fingerprint",
        "access_policy_fingerprint",
    ):
        require(value["runtime"][key] == launch["expected"][key])
    require(
        clock(launch["created_at"]) <= clock(value["runtime"]["started_at"]) <= datetime.now(UTC)
    )
    server, launcher = _native(value["server"]), _native(value["launcher"])
    require(server["parent_pid"] == launcher["pid"] and server["pid"] != launcher["pid"])
    require(launcher["created_at_ticks"] <= server["created_at_ticks"])
    require(_same_path(launcher["image"], REPO / "backend/.venv/Scripts/python.exe"))
    require(_same_path(server["image"], launch["base_executable"]))
    return value, ready_hash


def ready(directory):
    directory, launch, digest = _launch(directory)
    value, _ = _ready(directory, launch, digest)
    with (
        NativeProcess(value["server"]["pid"]) as server,
        NativeProcess(value["launcher"]["pid"]) as launcher,
    ):
        require(server.identity == value["server"] and launcher.identity == value["launcher"])
        require(server.exit_code() == launcher.exit_code() == 259)
        require(_listeners(launch["port"]) == {server.identity["pid"]})
    return value


def _probe_http(launch, kind, deadline):
    require(kind in {"runtime", "ready"})
    port, key = launch["port"], launch["probe_key"]
    require(type(port) is int and 1024 <= port <= 65535)
    require(type(key) is str and HASH.fullmatch(key))
    request_deadline = min(deadline, time.monotonic() + 3)
    origin = f"http://127.0.0.1:{port}"
    request = (
        f"GET /api/v1/{kind} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n"
        f"Origin: {origin}\r\nX-Laicai-Local-Probe: {key}\r\n"
        "Accept: application/json\r\nConnection: close\r\n\r\n"
    ).encode("ascii")
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as connection:

        def remaining():
            value = request_deadline - time.monotonic()
            require(value > 0)
            connection.settimeout(value)

        remaining()
        connection.connect(("127.0.0.1", port))
        remaining()
        sent = 0
        while sent < len(request):
            remaining()
            count = connection.send(request[sent:])
            require(type(count) is int and 0 < count <= len(request) - sent)
            sent += count
        received = bytearray()
        while b"\r\n\r\n" not in received:
            remaining()
            limit = min(4096, 16388 - len(received))
            require(limit > 0)
            piece = connection.recv(limit)
            require(type(piece) is bytes and 0 < len(piece) <= limit)
            received.extend(piece)
            require(len(received) <= 16388)
        header, body = bytes(received).split(b"\r\n\r\n", 1)
        require(len(header) <= 16384)
        lines = header.split(b"\r\n")
        require(lines[0] == b"HTTP/1.1 200 OK")
        headers = {}
        for line in lines[1:]:
            name, separator, raw_value = line.partition(b":")
            require(separator and re.fullmatch(rb"[!#$%&'*+.^_`|~0-9A-Za-z-]+", name))
            name = name.lower()
            require(name not in headers)
            value = raw_value.strip(b" \t")
            require(all(32 <= byte <= 126 or byte == 9 for byte in value))
            headers[name] = value
        for name, expected in (
            (b"content-type", b"application/json"),
            (b"cache-control", b"no-store"),
            (b"x-content-type-options", b"nosniff"),
        ):
            require(headers.get(name) == expected)
        require(b"transfer-encoding" not in headers and b"content-encoding" not in headers)
        length = headers.get(b"content-length")
        require(type(length) is bytes and length.isdigit() and str(int(length)).encode() == length)
        length = int(length)
        require(0 < length <= 16384 and len(body) <= length)
        body = bytearray(body)
        while len(body) < length:
            remaining()
            limit = min(4096, length - len(body))
            piece = connection.recv(limit)
            require(type(piece) is bytes and 0 < len(piece) <= limit)
            body.extend(piece)
        remaining()
    return decode(bytes(body))


def probe(*, port, timeout=9):
    require(type(port) is int and 1024 <= port <= 65535)
    require(type(timeout) in (int, float) and 0 < timeout <= 9)
    deadline = time.monotonic() + timeout
    index, _ = _read(_index(port))
    directory, launch, digest = _launch(index["control_directory"])
    require(launch["port"] == port)
    value, ready_hash = _ready(directory, launch, digest)
    from laicai.platform.access_control import access_configuration_fingerprint
    from laicai.platform.config import Settings
    from laicai.platform.health import HealthResponse
    from laicai.platform.runtime_identity import RuntimeIdentity, expected_identity

    def current():
        settings = Settings()
        require(expected_identity(settings).model_dump(mode="json") == launch["expected"])
        require(
            hmac.compare_digest(
                access_configuration_fingerprint(settings),
                launch["access_configuration_fingerprint"],
            )
        )
        require(time.monotonic() < deadline)

    current()
    with (
        NativeProcess(value["server"]["pid"]) as server,
        NativeProcess(value["launcher"]["pid"]) as launcher,
    ):

        def live():
            require(server.identity == value["server"] and launcher.identity == value["launcher"])
            require(server.exit_code() == launcher.exit_code() == 259)
            require(_listeners(port) == {server.identity["pid"]})

        live()
        before = _probe_http(launch, "runtime", deadline)
        require(
            RuntimeIdentity.model_validate(before).model_dump(mode="json")
            == before
            == value["runtime"]
        )
        health = _probe_http(launch, "ready", deadline)
        closed(health, {"status", "stage", "database", "collection_enabled", "simulation_enabled"})
        closed(health["database"], {"status", "reason_code"})
        parsed = HealthResponse.model_validate(health)
        require(
            encode(parsed.model_dump(mode="json")) == encode(health)
            and parsed.database.status == "ready"
        )
        after = _probe_http(launch, "runtime", deadline)
        require(RuntimeIdentity.model_validate(after).model_dump(mode="json") == after == before)
        current()
        live()
        other_directory, other_launch, other_digest = _launch(directory)
        require(other_directory == directory and other_launch == launch and other_digest == digest)
        other_ready, other_hash = _ready(directory, launch, digest)
        require(other_ready == value and other_hash == ready_hash and time.monotonic() < deadline)
    return value


def _stop_value(value, launch, launch_hash, ready_hash):
    closed(
        value,
        {
            "contract",
            "launch_id",
            "launch_sha256",
            "ready_sha256",
            "nonce",
            "server",
            "launcher",
            "requested_at",
        },
    )
    require(value["contract"] == STOP and value["launch_id"] == launch["launch_id"])
    require(value["launch_sha256"] == launch_hash and value["ready_sha256"] == ready_hash)
    require(type(value["nonce"]) is str and hmac.compare_digest(value["nonce"], launch["nonce"]))
    require(clock(launch["created_at"]) <= clock(value["requested_at"]) <= datetime.now(UTC))
    return value


class ServerControl:
    def __init__(self, directory, *, host, port):
        self.directory, self.launch, self.launch_hash = _launch(directory)
        require((host, port) == (self.launch["host"], self.launch["port"]))
        require(
            not any(
                (self.directory / name).exists() for name in ("ready.json", "STOP", "result.json")
            )
        )
        self.failure = self.value = self.ready_hash = self.stop_hash = self.request = None
        self.control_rejected = False

    def started(self, application):
        runtime = application.state.local_runtime_identity
        require(runtime is not None)
        access = application.state.access_runtime
        require(access.policy_fingerprint == runtime.access_policy_fingerprint)
        access.bind_probe(
            self.launch["probe_key"],
            host=self.launch["host"],
            port=self.launch["port"],
            configuration_fingerprint=self.launch["access_configuration_fingerprint"],
        )
        with (
            NativeProcess(os.getpid()) as server,
            NativeProcess(server.identity["parent_pid"]) as launcher,
        ):
            require(server.exit_code() == launcher.exit_code() == 259)
            value = {
                "contract": READY,
                "control_directory": str(self.directory),
                "launch_id": self.launch["launch_id"],
                "launch_sha256": self.launch_hash,
                "runtime": runtime.model_dump(mode="json"),
                "server": server.identity,
                "launcher": launcher.identity,
            }
            self.value = value
            self.ready_hash = _write(self.directory / "ready.json", value)
            admitted, digest = _ready(self.directory, self.launch, self.launch_hash)
            require(admitted == value and digest == self.ready_hash)
            require(_listeners(self.launch["port"]) == {os.getpid()})

    def poll(self):
        if self.failure is not None:
            return True
        if self.control_rejected:
            return False
        try:
            require(self.value is not None and self.ready_hash is not None)
            if self.request is not None:
                return True
            if not (self.directory / "STOP").exists():
                return False
            value, digest = _read(self.directory / "STOP")
            _stop_value(value, self.launch, self.launch_hash, self.ready_hash)
            require(
                value["server"] == self.value["server"]
                and value["launcher"] == self.value["launcher"]
            )
            self.request, self.stop_hash = value, digest
            return True
        except Exception:
            # A wrong, stale or malformed request has no authority to stop the
            # live service. It cannot be repaired by overwriting that request.
            self.control_rejected = True
            return False

    def finish(self, server, application):
        require(self.failure is None and self.request is not None and self.stop_hash is not None)
        flags = {
            key: getattr(server.lifespan, key, None)
            for key in ("startup_failed", "shutdown_failed", "error_occurred")
        }
        require(server.started is True and server.force_exit is False)
        require(all(value is False for value in flags.values()))
        require(application.state.local_runtime_identity is None)
        cleanup = application.state.local_shutdown_state
        require(
            encode(cleanup) == encode({"monitor_drained": True, "engine_cleanup_confirmed": True})
        )
        require(not server.server_state.connections and not server.server_state.tasks)
        require(all(not listener.is_serving() for listener in server.servers))
        returned = now()
        value = {
            "contract": RESULT,
            "status": "stopped",
            "launch_id": self.launch["launch_id"],
            "launch_sha256": self.launch_hash,
            "ready_sha256": self.ready_hash,
            "stop_sha256": self.stop_hash,
            "runtime": self.value["runtime"],
            "server": self.value["server"],
            "launcher": self.value["launcher"],
            "stop_requested_at": self.request["requested_at"],
            "serve_returned_at": returned,
            "recorded_at": now(),
            "server_started": True,
            "force_exit": False,
            "lifespan": flags,
            "cleanup": cleanup,
        }
        require(clock(value["stop_requested_at"]) <= clock(returned) <= clock(value["recorded_at"]))
        _write(self.directory / "result.json", value)


def stop(*, directory=None, port=None, timeout=30):
    require(type(timeout) in (int, float) and 0 < timeout <= 30)
    deadline = time.monotonic() + timeout
    require((directory is None) != (port is None))
    if directory is None:
        index, _ = _read(_index(port))
        directory = index["control_directory"]
    # A completed receipt is written only by a caller that held both original
    # native handles through exit0. A server result or an absent PID is insufficient.
    completed = Path(directory) / "completed.json"
    directory, launch, digest = _launch(directory, indexed=not completed.exists())
    if port is not None:
        require(port == launch["port"])
    value, ready_hash = _ready(directory, launch, digest)
    if completed.exists():
        result, result_hash = _result(directory, launch, digest, value, ready_hash)
        completion, _ = _read(completed)
        expected = _completed(directory, launch, result_hash, 0, 0)
        require(encode(completion) == encode(expected))
        if port is not None:
            # A historical completed instance cannot describe a new occupant
            # of this port. Only explicit directory reads are historical reads.
            require(not _listeners(port))
            _launch(directory)
            _index(port).unlink()
        return completion
    with (
        NativeProcess(value["server"]["pid"]) as server,
        NativeProcess(value["launcher"]["pid"]) as launcher,
    ):
        require(server.identity == value["server"] and launcher.identity == value["launcher"])
        require(server.exit_code() == launcher.exit_code() == 259)
        control_path = directory / "STOP"
        owners = _listeners(launch["port"])
        require(owners == {server.identity["pid"]} or not owners and control_path.exists())
        if control_path.exists():
            request, stop_hash = _read(control_path)
            _stop_value(request, launch, digest, ready_hash)
            require(
                request["server"] == value["server"] and request["launcher"] == value["launcher"]
            )
        else:
            request = {
                "contract": STOP,
                "launch_id": launch["launch_id"],
                "launch_sha256": digest,
                "ready_sha256": ready_hash,
                "nonce": launch["nonce"],
                "server": value["server"],
                "launcher": value["launcher"],
                "requested_at": now(),
            }
            stop_hash = _write(control_path, request)
        server_code, launcher_code = server.wait(deadline), launcher.wait(deadline)
        require(
            type(server_code) is int
            and type(launcher_code) is int
            and server_code == launcher_code == 0
        )
        _, result_hash = _result(
            directory, launch, digest, value, ready_hash, expected_stop_hash=stop_hash
        )
        require(not _listeners(launch["port"]))
        completion = _completed(directory, launch, result_hash, server_code, launcher_code)
    # Both original native handles must close positively before publication.
    _launch(directory)  # Closing a handle may have coincided with a replaced locator.
    _write(directory / "completed.json", completion)
    _launch(directory)  # Never unlink a replaced or unrelated locator.
    _index(launch["port"]).unlink()
    return completion


def _completed(directory, launch, result_hash, server_code, launcher_code):
    return {
        "contract": "local-api-control-stopped/v2",
        "control_directory": str(directory),
        "launch_id": launch["launch_id"],
        "server_exit_code": server_code,
        "launcher_exit_code": launcher_code,
        "result_sha256": result_hash,
    }


def _result(directory, launch, digest, value, ready_hash, *, expected_stop_hash=None):
    request, stop_hash = _read(directory / "STOP")
    _stop_value(request, launch, digest, ready_hash)
    require(
        encode(request["server"]) == encode(value["server"])
        and encode(request["launcher"]) == encode(value["launcher"])
    )
    if expected_stop_hash is not None:
        require(stop_hash == expected_stop_hash)
    result, result_hash = _read(directory / "result.json")
    closed(
        result,
        {
            "contract",
            "status",
            "launch_id",
            "launch_sha256",
            "ready_sha256",
            "stop_sha256",
            "runtime",
            "server",
            "launcher",
            "stop_requested_at",
            "serve_returned_at",
            "recorded_at",
            "server_started",
            "force_exit",
            "lifespan",
            "cleanup",
        },
    )
    require(
        encode(result)
        == encode(
            {
                "contract": RESULT,
                "status": "stopped",
                "launch_id": launch["launch_id"],
                "launch_sha256": digest,
                "ready_sha256": ready_hash,
                "stop_sha256": stop_hash,
                "runtime": value["runtime"],
                "server": value["server"],
                "launcher": value["launcher"],
                "stop_requested_at": request["requested_at"],
                "serve_returned_at": result["serve_returned_at"],
                "recorded_at": result["recorded_at"],
                "server_started": True,
                "force_exit": False,
                "lifespan": {
                    k: False for k in ("startup_failed", "shutdown_failed", "error_occurred")
                },
                "cleanup": {"monitor_drained": True, "engine_cleanup_confirmed": True},
            }
        )
    )
    require(
        clock(request["requested_at"])
        <= clock(result["serve_returned_at"])
        <= clock(result["recorded_at"])
        <= datetime.now(UTC)
    )
    return result, result_hash


class _PoolCleanup(logging.Handler):
    def __init__(self):
        super().__init__(logging.ERROR)
        self.failed = False

    def emit(self, _record):
        self.failed = True


def dispose_checked(engine):
    """Witness only this disposal window; never retain pool messages or exceptions."""
    from sqlalchemy import event
    from sqlalchemy.engine import Engine

    if not isinstance(engine, Engine):
        engine.dispose()  # Existing injected lifecycle doubles are not resource evidence.
        return False
    pool = engine.pool
    initially_returned = pool.checkedout() == 0
    logger = getattr(pool.logger, "logger", pool.logger)
    witness = _PoolCleanup()
    disposed = []

    def observed(_engine):
        disposed.append(True)

    logging_attached = disposal_attached = False
    try:
        try:
            require(isinstance(logger, logging.Logger))
            logger.addHandler(witness)
            logging_attached = True
            event.listen(engine, "engine_disposed", observed)
            disposal_attached = True
        finally:
            # A missing witness or outstanding borrower still requires a real
            # disposal attempt; neither condition is a successful shutdown proof.
            engine.dispose()
        require(
            initially_returned
            and disposed == [True]
            and not witness.failed
            and pool.checkedout() == 0
        )
    finally:
        if disposal_attached:
            event.remove(engine, "engine_disposed", observed)
        if logging_attached:
            logger.removeHandler(witness)
        witness.close()
    return True
