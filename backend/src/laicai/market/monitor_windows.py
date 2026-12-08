"""Windows-only ownership primitives; importing this module performs no IO.

Jobs contain only a freshly created process and its descendants. Closing a live
job is abnormal containment, never a cooperative shutdown or a successful run.
See Microsoft Learn: job-objects, UpdateProcThreadAttribute (JOB_LIST), and
Win32_Process/CIM_DATETIME. No process-name lookup, external Kill or UAC exists.
"""

import ctypes
import math
import os
import re
import stat
import subprocess
import time
from ctypes import wintypes as w
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

from laicai.platform import local_control as control

_INVALID = ctypes.c_void_p(-1).value
_RETAINED = []
_PID_CAP = 65536


class WindowsOwnershipError(ValueError):
    def __init__(self):
        super().__init__("MONITOR_WINDOWS_OWNERSHIP_UNCONFIRMED")


class LeaseBusy(WindowsOwnershipError):
    """The same store's kernel file lease is already held."""


def _require(value):
    if not value:
        raise WindowsOwnershipError()


class _Security(ctypes.Structure):
    _fields_ = [("length", w.DWORD), ("descriptor", ctypes.c_void_p), ("inherit", w.BOOL)]


class _Startup(ctypes.Structure):
    _fields_ = [
        ("cb", w.DWORD),
        ("reserved", w.LPWSTR),
        ("desktop", w.LPWSTR),
        ("title", w.LPWSTR),
        ("x", w.DWORD),
        ("y", w.DWORD),
        ("xsize", w.DWORD),
        ("ysize", w.DWORD),
        ("xchars", w.DWORD),
        ("ychars", w.DWORD),
        ("fill", w.DWORD),
        ("flags", w.DWORD),
        ("show", w.WORD),
        ("reserved_size", w.WORD),
        ("reserved_bytes", ctypes.POINTER(w.BYTE)),
        ("stdin", w.HANDLE),
        ("stdout", w.HANDLE),
        ("stderr", w.HANDLE),
    ]


class _StartupEx(ctypes.Structure):
    _fields_ = [("startup", _Startup), ("attributes", ctypes.c_void_p)]


class _ProcessInfo(ctypes.Structure):
    _fields_ = [
        ("process", w.HANDLE),
        ("thread", w.HANDLE),
        ("pid", w.DWORD),
        ("tid", w.DWORD),
    ]


class _BasicLimits(ctypes.Structure):
    _fields_ = [
        ("process_time", ctypes.c_int64),
        ("job_time", ctypes.c_int64),
        ("flags", w.DWORD),
        ("minimum_working_set", ctypes.c_size_t),
        ("maximum_working_set", ctypes.c_size_t),
        ("active_limit", w.DWORD),
        ("affinity", ctypes.c_size_t),
        ("priority", w.DWORD),
        ("scheduling", w.DWORD),
    ]


class _IOCounters(ctypes.Structure):
    _fields_ = [
        (name, ctypes.c_uint64)
        for name in (
            "read_operations",
            "write_operations",
            "other_operations",
            "read_bytes",
            "write_bytes",
            "other_bytes",
        )
    ]


class _ExtendedLimits(ctypes.Structure):
    _fields_ = [
        ("basic", _BasicLimits),
        ("io", _IOCounters),
        ("process_memory", ctypes.c_size_t),
        ("job_memory", ctypes.c_size_t),
        ("peak_process_memory", ctypes.c_size_t),
        ("peak_job_memory", ctypes.c_size_t),
    ]


class _FileInformation(ctypes.Structure):
    _fields_ = [
        ("attributes", w.DWORD),
        ("created", w.FILETIME),
        ("accessed", w.FILETIME),
        ("written", w.FILETIME),
        ("volume", w.DWORD),
        ("size_high", w.DWORD),
        ("size_low", w.DWORD),
        ("links", w.DWORD),
        ("index_high", w.DWORD),
        ("index_low", w.DWORD),
    ]


def _api():
    _require(os.name == "nt")
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    definitions = {
        "CloseHandle": ([w.HANDLE], w.BOOL),
        "GetCurrentProcess": ([], w.HANDLE),
        "GetHandleInformation": ([w.HANDLE, ctypes.POINTER(w.DWORD)], w.BOOL),
        "CreateFileW": (
            [w.LPCWSTR, w.DWORD, w.DWORD, ctypes.POINTER(_Security), w.DWORD, w.DWORD, w.HANDLE],
            w.HANDLE,
        ),
        "GetFileType": ([w.HANDLE], w.DWORD),
        "GetFileInformationByHandle": ([w.HANDLE, ctypes.POINTER(_FileInformation)], w.BOOL),
        "GetFinalPathNameByHandleW": ([w.HANDLE, w.LPWSTR, w.DWORD, w.DWORD], w.DWORD),
        "CreateJobObjectW": ([ctypes.POINTER(_Security), w.LPCWSTR], w.HANDLE),
        "SetInformationJobObject": ([w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD], w.BOOL),
        "QueryInformationJobObject": (
            [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD, ctypes.POINTER(w.DWORD)],
            w.BOOL,
        ),
        "TerminateJobObject": ([w.HANDLE, w.UINT], w.BOOL),
        "DuplicateHandle": (
            [w.HANDLE, w.HANDLE, w.HANDLE, ctypes.POINTER(w.HANDLE), w.DWORD, w.BOOL, w.DWORD],
            w.BOOL,
        ),
        "InitializeProcThreadAttributeList": (
            [ctypes.c_void_p, w.DWORD, w.DWORD, ctypes.POINTER(ctypes.c_size_t)],
            w.BOOL,
        ),
        "UpdateProcThreadAttribute": (
            [
                ctypes.c_void_p,
                w.DWORD,
                ctypes.c_size_t,
                ctypes.c_void_p,
                ctypes.c_size_t,
                ctypes.c_void_p,
                ctypes.c_void_p,
            ],
            w.BOOL,
        ),
        "DeleteProcThreadAttributeList": ([ctypes.c_void_p], None),
        "CreateProcessW": (
            [
                w.LPCWSTR,
                w.LPWSTR,
                ctypes.c_void_p,
                ctypes.c_void_p,
                w.BOOL,
                w.DWORD,
                ctypes.c_void_p,
                w.LPCWSTR,
                ctypes.POINTER(_StartupEx),
                ctypes.POINTER(_ProcessInfo),
            ],
            w.BOOL,
        ),
        "WaitForSingleObject": ([w.HANDLE, w.DWORD], w.DWORD),
        "GetExitCodeProcess": ([w.HANDLE, ctypes.POINTER(w.DWORD)], w.BOOL),
    }
    for name, (args, result) in definitions.items():
        function = getattr(kernel, name)
        function.argtypes, function.restype = args, result
    return kernel


def _valid_handle(value):
    return value not in (None, 0, _INVALID)


def _close(kernel, value):
    _require(_valid_handle(value) and kernel.CloseHandle(value))


def _not_inherited(kernel, value):
    flags = w.DWORD()
    _require(kernel.GetHandleInformation(value, ctypes.byref(flags)) and not flags.value & 1)


def _lease_file(kernel, handle, path):
    info = _FileInformation()
    _require(kernel.GetFileInformationByHandle(handle, ctypes.byref(info)))
    _require(kernel.GetFileType(handle) == 1 and info.links == 1)
    _require(not info.attributes & (0x10 | 0x400))  # No directory or reparse point.
    name = ctypes.create_unicode_buffer(32768)
    count = kernel.GetFinalPathNameByHandleW(handle, name, len(name), 0)
    _require(0 < count < len(name))
    _require(os.path.normcase(name.value.removeprefix("\\\\?\\")) == os.path.normcase(str(path)))
    api = ctypes.WinDLL("advapi32", use_last_error=True)
    api.GetSecurityInfo.argtypes = [
        w.HANDLE,
        ctypes.c_int,
        w.DWORD,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_void_p),
    ]
    api.GetSecurityInfo.restype = w.DWORD
    descriptor = ctypes.c_void_p()
    kernel.LocalFree.argtypes, kernel.LocalFree.restype = [ctypes.c_void_p], ctypes.c_void_p
    _require(
        api.GetSecurityInfo(handle, 1, 5, None, None, None, None, ctypes.byref(descriptor)) == 0
    )
    try:
        with control._descriptor() as expected:
            _require(control._descriptor_text(descriptor) == control._descriptor_text(expected))
    finally:
        kernel.LocalFree(descriptor)
    _not_inherited(kernel, handle)


class StoreLease:
    """Cross-session exclusive kernel file handle; the private file is never removed."""

    def __init__(self, root):
        self.root = Path(root)
        self.path = self.root / "store.lease"
        self.handle = None
        self.close_attempted = False
        self.cleanup_confirmed = True

    @property
    def held(self):
        return self.handle is not None and not self.close_attempted

    def acquire(self):
        _require(self.handle is None and not self.close_attempted)
        root = control._private(self.root)
        path = control._unlinked(root / "store.lease")
        if path.exists():
            info = path.lstat()
            _require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
        self.kernel = _api()
        with control._descriptor() as descriptor:
            security = _Security(ctypes.sizeof(_Security), descriptor, False)
            handle = self.kernel.CreateFileW(
                str(path),
                0x80000000 | 0x40000000 | 0x20000,
                0,
                ctypes.byref(security),
                4,
                0x00200000,
                None,
            )
        if not _valid_handle(handle):
            if ctypes.get_last_error() in (32, 33):
                raise LeaseBusy()
            raise WindowsOwnershipError()
        self.handle, self.cleanup_confirmed = handle, False
        try:
            _lease_file(self.kernel, handle, path)
            control._private(root)
        except BaseException:
            self.close()
            raise
        return self

    def close(self):
        if self.handle is not None:
            _require(not self.close_attempted)
            self.close_attempted = True
            _close(self.kernel, self.handle)
            self.handle, self.cleanup_confirmed = None, True

    def __enter__(self):
        return self.acquire()

    def __exit__(self, *_):
        self.close()


def _launch_inputs(args, cwd, env):
    _require(type(args) in (list, tuple) and bool(args))
    _require(all(type(value) is str and value and "\0" not in value for value in args))
    executable, directory = control._unlinked(Path(args[0])), control._unlinked(Path(cwd))
    info = executable.stat()
    _require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and directory.is_dir())
    _require(type(env) is dict and bool(env))
    _require(
        all(
            type(k) is str
            and k
            and "=" not in k
            and "\0" not in k
            and type(v) is str
            and "\0" not in v
            for k, v in env.items()
        )
    )
    _require(len({key.casefold() for key in env}) == len(env))
    command = subprocess.list2cmdline(args)
    environment = "\0".join(f"{key}={env[key]}" for key in sorted(env, key=str.casefold)) + "\0\0"
    _require(len(command) < 32767 and len(environment) < 32767)
    return executable, directory, command, environment


def _deadline(timeout):
    _require(
        timeout is None or type(timeout) in (int, float) and math.isfinite(timeout) and timeout >= 0
    )
    return None if timeout is None else time.monotonic() + timeout


def _milliseconds(deadline):
    if deadline is None:
        return 0xFFFFFFFF
    return min(0xFFFFFFFE, max(0, math.ceil((deadline - time.monotonic()) * 1000)))


class JobProcess:
    """Create one fresh process atomically inside a private, non-breakaway Job.

    Caller persists its launch intent first. Constructor failure after creation
    retains ``error.monitor_windows_process`` for explicit recorded containment.
    No context-manager/finalizer silently terminates a live process tree.
    """

    def __init__(self, args, *, cwd, env, stdout):
        executable, directory, command, environment = _launch_inputs(args, cwd, env)
        self.args = tuple(args)
        self.kernel = _api()
        self.job = self.process = None
        self.pid = self.identity = None
        self.returncode = None
        self.job_close_attempted = False
        self.containment_requested = False
        self.empty_confirmed = False
        self.auxiliary_cleanup_confirmed = True
        self.cleanup_confirmed = False
        try:
            with control._descriptor() as descriptor:
                security = _Security(ctypes.sizeof(_Security), descriptor, False)
                self.job = self.kernel.CreateJobObjectW(ctypes.byref(security), None)
            _require(_valid_handle(self.job))
            _not_inherited(self.kernel, self.job)
            limits = _ExtendedLimits()
            limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE only.
            _require(
                self.kernel.SetInformationJobObject(
                    self.job, 9, ctypes.byref(limits), ctypes.sizeof(limits)
                )
            )
            self._spawn(executable, directory, command, environment, stdout)
            with control.NativeProcess(self.pid) as native:
                self.identity = dict(native.identity)
            _require(native.cleanup_confirmed is True)
            _require(
                control._same_path(self.identity["image"], executable)
                and self.identity["parent_pid"] == os.getpid()
            )
        except BaseException as error:
            if self.process is not None:
                _RETAINED.append(self)
                error.monitor_windows_process = self
            else:
                self._close_unused()
            raise

    def _spawn(self, executable, directory, command, environment, stdout):
        import msvcrt

        output, null = w.HANDLE(), None
        attributes, initialized = None, False
        try:
            current = self.kernel.GetCurrentProcess()
            _require(
                self.kernel.DuplicateHandle(
                    current,
                    msvcrt.get_osfhandle(stdout.fileno()),
                    current,
                    ctypes.byref(output),
                    0,
                    True,
                    2,
                )
            )
            security = _Security(ctypes.sizeof(_Security), None, True)
            null = self.kernel.CreateFileW("NUL", 0x80000000, 3, ctypes.byref(security), 3, 0, None)
            _require(_valid_handle(null))
            size = ctypes.c_size_t()
            _require(
                not self.kernel.InitializeProcThreadAttributeList(None, 2, 0, ctypes.byref(size))
            )
            _require(ctypes.get_last_error() == 122 and 0 < size.value <= 65536)
            attributes = ctypes.create_string_buffer(size.value)
            _require(
                self.kernel.InitializeProcThreadAttributeList(attributes, 2, 0, ctypes.byref(size))
            )
            initialized = True
            handles, jobs = (w.HANDLE * 2)(null, output.value), (w.HANDLE * 1)(self.job)
            for key, values in ((0x20002, handles), (0x2000D, jobs)):
                _require(
                    self.kernel.UpdateProcThreadAttribute(
                        attributes, 0, key, values, ctypes.sizeof(values), None, None
                    )
                )
            startup = _StartupEx()
            startup.startup.cb, startup.startup.flags = ctypes.sizeof(startup), 0x100
            startup.startup.stdin, startup.startup.stdout = null, output.value
            startup.startup.stderr, startup.attributes = output.value, ctypes.addressof(attributes)
            info = _ProcessInfo()
            _require(
                self.kernel.CreateProcessW(
                    str(executable),
                    ctypes.create_unicode_buffer(command),
                    None,
                    None,
                    True,
                    0x80000 | 0x400 | 0x08000000,
                    ctypes.create_unicode_buffer(environment),
                    str(directory),
                    ctypes.byref(startup),
                    ctypes.byref(info),
                )
            )
            self.process, self.pid = info.process, info.pid
            try:
                _close(self.kernel, info.thread)
            except BaseException:
                self.auxiliary_cleanup_confirmed = False
                raise
            _not_inherited(self.kernel, self.process)
        finally:
            if initialized:
                self.kernel.DeleteProcThreadAttributeList(attributes)
            try:
                if _valid_handle(null):
                    _close(self.kernel, null)
                if _valid_handle(output.value):
                    _close(self.kernel, output.value)
            except BaseException:
                self.auxiliary_cleanup_confirmed = False
                raise

    def poll(self):
        _require(self.process is not None)
        state = self.kernel.WaitForSingleObject(self.process, 0)
        _require(state in (0, 258))
        if state == 258:
            return None
        code = w.DWORD()
        _require(self.kernel.GetExitCodeProcess(self.process, ctypes.byref(code)))
        self.returncode = code.value
        return code.value

    def wait(self, timeout=None):
        deadline = _deadline(timeout)
        _require(self.process is not None)
        while True:
            state = self.kernel.WaitForSingleObject(self.process, _milliseconds(deadline))
            _require(state in (0, 258))
            if state == 0:
                return self.poll()
            if deadline is not None and time.monotonic() >= deadline:
                raise subprocess.TimeoutExpired(self.args, timeout)

    def members(self):
        _require(self.job is not None and not self.job_close_attempted)
        capacity = 16
        while capacity <= _PID_CAP:
            buffer = ctypes.create_string_buffer(8 + ctypes.sizeof(ctypes.c_size_t) * capacity)
            returned = w.DWORD()
            ok = self.kernel.QueryInformationJobObject(
                self.job, 3, buffer, len(buffer), ctypes.byref(returned)
            )
            assigned, count = (w.DWORD * 2).from_buffer(buffer)
            if not ok:
                _require(ctypes.get_last_error() == 234 and assigned <= _PID_CAP)
                capacity = max(capacity * 2, assigned)
                continue
            _require(assigned == count <= capacity)
            values = tuple((ctypes.c_size_t * count).from_buffer(buffer, 8))
            _require(len(set(values)) == count and all(0 < pid < 2**32 for pid in values))
            return tuple(sorted(values))
        raise WindowsOwnershipError()

    def wait_empty(self, timeout=None):
        deadline = _deadline(timeout)
        _require(self.job is not None and not self.job_close_attempted)
        while True:
            if not self.members():
                self.empty_confirmed = True
                return True
            if deadline is not None and time.monotonic() >= deadline:
                raise subprocess.TimeoutExpired(self.args, timeout)
            time.sleep(0.02 if deadline is None else min(0.02, max(0, deadline - time.monotonic())))

    def contain_abnormal(self, *, exit_code):
        """Only after recorded unexpected ORIGINAL primary exit; never graceful.

        Caller checks absence of normal STOP and persists immutable abnormal
        intent BEFORE calling. Source/HTTP errors, hangs or missing controls do
        not grant authority. Keep the Job handle until wait_empty verifies zero.
        Kill-on-close separately contains a hard crash of the supervisor itself.
        """
        _require(self.job is not None and not self.job_close_attempted)
        _require(type(exit_code) is int and 0 <= exit_code < 2**32 and exit_code != 259)
        _require(self.poll() == exit_code)
        _require(not self.containment_requested)
        self.containment_requested = True
        _require(self.kernel.TerminateJobObject(self.job, 0xE04C4149))

    def close_handles(self):
        _require(self.poll() is not None)
        if self.job is not None:
            _require(not self.members())
            self.empty_confirmed = True
            self.job_close_attempted = True
            _close(self.kernel, self.job)
            self.job = None
        _require(self.empty_confirmed)
        self._close_unused()
        self.cleanup_confirmed = self.auxiliary_cleanup_confirmed is True
        _require(self.cleanup_confirmed)

    def _close_unused(self):
        # Only called without a created child, or after verified empty/exited.
        for name in ("process", "job"):
            value = getattr(self, name)
            if value is not None:
                setattr(self, name, None)  # Never retry an unknown CloseHandle.
                _close(self.kernel, value)


def _wmi_process(pid):
    system_root = os.environ.get("SystemRoot") or os.environ.get("SYSTEMROOT")
    _require(type(system_root) is str)
    executable = control._unlinked(
        Path(system_root) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    )
    script = (
        "$ErrorActionPreference='Stop';[Console]::OutputEncoding="
        "[Text.UTF8Encoding]::new($false);"
        "$locator=New-Object -ComObject WbemScripting.SWbemLocator;"
        "$service=$locator.ConnectServer('.','root\\cimv2');"
        f"$p=$service.Get(\"Win32_Process.Handle='{pid}'\");"
        "@{pid=[uint32]$p.Properties_.Item('ProcessId').Value;"
        "parent_pid=[uint32]$p.Properties_.Item('ParentProcessId').Value;"
        "name=[string]$p.Properties_.Item('Name').Value;"
        "creation_dmtf=[string]$p.Properties_.Item('CreationDate').Value}|ConvertTo-Json -Compress"
    )
    environment = {
        key: value
        for key, value in os.environ.items()
        if key.upper() in {"SYSTEMROOT", "WINDIR", "TEMP", "TMP", "LOCALAPPDATA"}
    }
    process = subprocess.Popen(
        [str(executable), "-NoProfile", "-NonInteractive", "-Command", script],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=environment,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    try:
        stdout, stderr = process.communicate(timeout=15)
    except subprocess.TimeoutExpired:
        # Keep the original read-only helper and pipes. No implicit subprocess
        # run(timeout=...) Kill, retry, absence claim or successful cleanup.
        _RETAINED.append(process)
        raise WindowsOwnershipError() from None
    _require(process.returncode == 0 and not stderr and 0 < len(stdout) <= 4096)
    return control.decode(stdout)


def _parse_wmi(value, pid):
    _require(type(value) is dict and set(value) == {"pid", "parent_pid", "name", "creation_dmtf"})
    _require(type(value["pid"]) is int and value["pid"] == pid)
    _require(type(value["parent_pid"]) is int and 0 <= value["parent_pid"] < 2**32)
    _require(
        type(value["name"]) is str
        and 0 < len(value["name"]) <= 256
        and not any(ord(c) < 32 or c in "/\\:" for c in value["name"])
    )
    raw = value["creation_dmtf"]
    _require(type(raw) is str and re.fullmatch(r"[0-9]{14}\.[0-9]{6}[+-][0-9]{3}", raw))
    offset = int(raw[22:25]) * (1 if raw[21] == "+" else -1)
    _require(abs(offset) < 24 * 60)
    clock = (
        datetime.strptime(raw[:21], "%Y%m%d%H%M%S.%f")
        .replace(tzinfo=timezone(timedelta(minutes=offset)))
        .astimezone(UTC)
    )
    return {**value, "creation_utc_micro": clock.isoformat(timespec="microseconds")}


def _wmi_value(value, identity):
    parsed = _parse_wmi(value, identity["pid"])
    _require(parsed["parent_pid"] == identity["parent_pid"])
    _require(parsed["name"].casefold() == Path(identity["image"]).name.casefold())
    return parsed


def read_wmi(pid):
    """Raw local read only: no native handle, process adoption or absence inference."""
    _require(type(pid) is int and 0 < pid < 2**32)
    return {"contract": "monitor-wmi-observation/v1", **_parse_wmi(_wmi_process(pid), pid)}


def capture_wmi(native_identity):
    """Pair current WMI with the SAME held live native identity, without time tolerance.

    WMI's six decimal fields do not claim GetProcessTimes 100ns equivalence.
    This supplemental witness never authorizes killing or legacy PID adoption.
    """
    identity = dict(control._native(native_identity))
    with control.NativeProcess(identity["pid"]) as native:
        _require(native.identity == identity and native.exit_code() == 259)
        value = read_wmi(identity["pid"])
        _require(value["parent_pid"] == identity["parent_pid"])
        _require(value["name"].casefold() == Path(identity["image"]).name.casefold())
        with control.NativeProcess(identity["pid"]) as later:
            _require(later.identity == native.identity == identity)
            _require(native.exit_code() == later.exit_code() == 259)
        _require(later.cleanup_confirmed is True)
    _require(native.cleanup_confirmed is True)
    return {**value, "contract": "monitor-wmi-pair/v1", "native": identity}
