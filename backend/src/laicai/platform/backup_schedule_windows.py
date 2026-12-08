"""Current-user DPAPI and a closed Windows Task Scheduler adapter.

Importing performs no IO. Scheduler commands are a fixed COM script with bounded
JSON stdin/stdout, never interpolated script or shell text. Timeout is unknown:
the helper and possible registered task are retained, never killed or replaced.
"""

import base64
import ctypes
import json
import os
import re
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime, timedelta, timezone
from functools import wraps
from pathlib import PurePath, PureWindowsPath
from xml.etree import ElementTree as ET

NS = "http://schemas.microsoft.com/windows/2004/02/mit/task"
MAX_SECRET = 1024 * 1024
MAX_CIPHERTEXT = MAX_SECRET + 4096
MAX_XML = 65536
MAX_OUTPUT = 256 * 1024
SECONDS = 10.0
CHINA = timezone(timedelta(hours=8))
_CODES = frozenset(
    "LOCAL_BACKUP_SCHEDULE_WINDOWS_" + suffix
    for suffix in ("INVALID", "UNAVAILABLE", "UNCONFIRMED", "TASK_EXISTS", "TASK_RUNNING")
)
_DPAPI = None
_RETAINED = []
_NAME = re.compile(r"\\LaicaiBackup_([0-9a-f]{32})\Z", re.ASCII)


class BackupScheduleWindowsError(ValueError):
    def __init__(self, code="LOCAL_BACKUP_SCHEDULE_WINDOWS_UNCONFIRMED"):
        self.code = (
            code
            if type(code) is str and code in _CODES
            else next(value for value in _CODES if value.endswith("_UNCONFIRMED"))
        )
        super().__init__(self.code)


def _reject(suffix="INVALID"):
    failure = BackupScheduleWindowsError("LOCAL_BACKUP_SCHEDULE_WINDOWS_" + suffix)
    try:
        raise failure from None
    finally:
        failure.__context__ = None


def _closed(function):
    @wraps(function)
    def call(*args, **kwargs):
        try:
            return function(*args, **kwargs)
        except BackupScheduleWindowsError:
            raise
        except Exception:
            _reject("UNCONFIRMED")

    return call


def _require(value):
    if not value:
        _reject()


def _sid(value):
    _require(type(value) is str and len(value) <= 184)
    _require(re.fullmatch(r"S-1-(?:0|[1-9][0-9]{0,14})(?:-(?:0|[1-9][0-9]{0,9})){1,15}", value))
    parts = [int(item) for item in value.split("-")[2:]]
    _require(parts[0] < 2**48 and all(item < 2**32 for item in parts[1:]))
    return value


def _require_windows():
    if os.name != "nt":
        _reject("UNAVAILABLE")


@_closed
def current_sid():
    _require_windows()
    from laicai.platform.local_backup_files import _windows

    return _sid(_windows().sid)


class _Blob(ctypes.Structure):
    _fields_ = [("length", ctypes.c_uint32), ("data", ctypes.POINTER(ctypes.c_ubyte))]


class _Crypto:
    def __init__(self):
        _require_windows()
        from ctypes import wintypes as w

        self.c = ctypes.WinDLL("crypt32", use_last_error=True)
        self.k = ctypes.WinDLL("kernel32", use_last_error=True)
        pointer = ctypes.c_void_p
        self.c.CryptProtectData.argtypes = [
            ctypes.POINTER(_Blob),
            w.LPCWSTR,
            pointer,
            pointer,
            pointer,
            w.DWORD,
            ctypes.POINTER(_Blob),
        ]
        self.c.CryptProtectData.restype = w.BOOL
        self.c.CryptUnprotectData.argtypes = [
            ctypes.POINTER(_Blob),
            pointer,
            pointer,
            pointer,
            pointer,
            w.DWORD,
            ctypes.POINTER(_Blob),
        ]
        self.c.CryptUnprotectData.restype = w.BOOL
        self.k.LocalFree.argtypes = [pointer]
        self.k.LocalFree.restype = pointer

    def transform(self, value, *, decrypt):
        buffer = ctypes.create_string_buffer(value, len(value))
        source = _Blob(len(value), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)))
        output = _Blob()
        try:
            function = self.c.CryptUnprotectData if decrypt else self.c.CryptProtectData
            # CurrentUser is the default. Never CRYPTPROTECT_LOCAL_MACHINE (4).
            if not function(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(output)):
                _reject("UNCONFIRMED")
            limit = MAX_SECRET if decrypt else MAX_CIPHERTEXT
            if not output.data or not 0 < output.length <= limit:
                _reject("UNCONFIRMED")
            return ctypes.string_at(output.data, output.length)
        finally:
            active = sys.exception()
            failed = False
            try:
                ctypes.memset(buffer, 0, len(value))
                if output.data:
                    if output.length <= MAX_CIPHERTEXT:
                        ctypes.memset(output.data, 0, output.length)
                    if self.k.LocalFree(ctypes.cast(output.data, ctypes.c_void_p)):
                        failed = True
            except BaseException:
                failed = True
            if failed and active is None:
                _reject("UNCONFIRMED")


def _crypto():
    global _DPAPI
    if _DPAPI is None:
        _DPAPI = _Crypto()
    return _DPAPI


@_closed
def protect(payload):
    _require(type(payload) is bytes and 0 < len(payload) <= MAX_SECRET)
    return _crypto().transform(payload, decrypt=False)


@_closed
def unprotect(ciphertext):
    _require(type(ciphertext) is bytes and 0 < len(ciphertext) <= MAX_CIPHERTEXT)
    return _crypto().transform(ciphertext, decrypt=True)


def _path(value):
    _require(isinstance(value, (str, PurePath)))
    text = str(value)
    path = PureWindowsPath(text)
    _require(
        len(text) <= 2048
        and path.is_absolute()
        and re.fullmatch(r"[A-Za-z]:", path.drive)
        and len(path.parts) > 1
        and str(path) == text
        and all(ord(c) >= 32 and c not in '"<>|%?*' for c in text)
        and all(
            part not in {".", ".."} and not part.endswith((".", " ")) and ":" not in part
            for part in path.parts[1:]
        )
    )
    return text


def _name(value):
    _require(type(value) is str and _NAME.fullmatch(value))
    return value


def _boundary(value, *, generated=False):
    _require(type(value) is str and len(value) <= 40)
    if generated:
        _require(re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T03:00:00\+08:00", value))
    _require(
        re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:Z|[+-][0-9]{2}:[0-9]{2})",
            value,
        )
    )
    clock = datetime.fromisoformat(value).astimezone(CHINA)
    _require(clock.year >= 2000 and (clock.hour, clock.minute, clock.second) == (3, 0, 0))
    return clock.isoformat(timespec="seconds")


def _journal_binding(value):
    _require(type(value) is dict and set(value) == {"state", "root"})
    _require(
        type(value["state"]) is str and value["state"] in {"disabled", "configured", "unconfirmed"}
    )
    if value["state"] == "configured":
        root = _path(value["root"])
    else:
        _require(value["root"] is None)
        root = None
    return {"state": value["state"], "root": root}


def _arguments(plan_root, host_journal_binding):
    binding = _journal_binding(host_journal_binding)
    arguments = [
        "-I",
        "-B",
        "-m",
        "laicai.platform.backup_schedule_cli",
        "run",
        "--plan-root",
        _path(plan_root),
        "--host-journal-mode",
        binding["state"],
    ]
    if binding["state"] == "configured":
        arguments += ["--host-journal-root", binding["root"]]
    return subprocess.list2cmdline(arguments)


def _argument_binding(arguments):
    # Paths cannot contain quotes or a trailing slash. Windows list2cmdline
    # therefore has exactly two canonical token forms, without shell parsing.
    token = r'(?:"[^"\r\n]*"|[^" \t\r\n]+)'
    match = re.fullmatch(
        r"-I -B -m laicai\.platform\.backup_schedule_cli run --plan-root (?P<plan>"
        + token
        + r") --host-journal-mode (?P<mode>disabled|configured|unconfirmed)"
        + r"(?: --host-journal-root (?P<root>"
        + token
        + r"))?",
        arguments,
    )
    _require(match is not None)

    def path(value):
        return _path(value[1:-1] if value.startswith('"') else value)

    plan_root = path(match["plan"])
    binding = _journal_binding(
        {"state": match["mode"], "root": path(match["root"]) if match["root"] is not None else None}
    )
    _require(arguments == _arguments(plan_root, binding))
    return plan_root, binding


def _text(parent, name, value):
    ET.SubElement(parent, name).text = value


@_closed
def task_xml(
    plan_id, sid, python_path, workspace, plan_root, start_boundary, *, host_journal_binding=None
):
    _require(type(plan_id) is str and re.fullmatch(r"[0-9a-f]{32}", plan_id))
    sid, python_path, workspace = _sid(sid), _path(python_path), _path(workspace)
    _require(PureWindowsPath(python_path).name.lower() in {"python.exe", "pythonw.exe"})
    boundary = _boundary(start_boundary, generated=True)
    root = ET.Element("Task", {"xmlns": NS, "version": "1.2"})
    registration = ET.SubElement(root, "RegistrationInfo")
    _text(registration, "Author", sid)
    _text(registration, "Description", "Laicai local backup schedule " + plan_id)
    _text(registration, "URI", "\\LaicaiBackup_" + plan_id)
    trigger = ET.SubElement(ET.SubElement(root, "Triggers"), "CalendarTrigger")
    _text(trigger, "Enabled", "true")
    _text(trigger, "StartBoundary", boundary)
    _text(ET.SubElement(trigger, "ScheduleByDay"), "DaysInterval", "1")
    principal = ET.SubElement(ET.SubElement(root, "Principals"), "Principal", {"id": "Backup"})
    for key, value in (
        ("UserId", sid),
        ("LogonType", "InteractiveToken"),
        ("RunLevel", "LeastPrivilege"),
    ):
        _text(principal, key, value)
    settings = ET.SubElement(root, "Settings")
    for key, value in _SETTINGS.items():
        _text(settings, key, value)
    idle = ET.SubElement(settings, "IdleSettings")
    _text(idle, "StopOnIdleEnd", "false")
    _text(idle, "RestartOnIdle", "false")
    action = ET.SubElement(ET.SubElement(root, "Actions", {"Context": "Backup"}), "Exec")
    _text(action, "Command", python_path)
    binding = (
        {"state": "disabled", "root": None}
        if host_journal_binding is None
        else host_journal_binding
    )
    _text(action, "Arguments", _arguments(plan_root, binding))
    _text(action, "WorkingDirectory", workspace)
    value = ET.tostring(root, encoding="unicode", short_empty_elements=True)
    normalize_task_xml(value)
    return value


_SETTINGS = {
    "MultipleInstancesPolicy": "IgnoreNew",
    "DisallowStartIfOnBatteries": "false",
    "StopIfGoingOnBatteries": "false",
    "AllowHardTerminate": "false",
    "StartWhenAvailable": "true",
    "RunOnlyIfNetworkAvailable": "false",
    "AllowStartOnDemand": "true",
    "Enabled": "true",
    "Hidden": "false",
    "RunOnlyIfIdle": "false",
    "WakeToRun": "false",
    "ExecutionTimeLimit": "PT0S",
    "Priority": "7",
}
_DEFAULTS = {
    "MultipleInstancesPolicy": "IgnoreNew",
    "RunOnlyIfNetworkAvailable": "false",
    "AllowStartOnDemand": "true",
    "Enabled": "true",
    "Hidden": "false",
    "RunOnlyIfIdle": "false",
    "WakeToRun": "false",
    "Priority": "7",
}
_EXTRA_DEFAULTS = {
    "DeleteExpiredTaskAfter": "PT0S",
    "UseUnifiedSchedulingEngine": "false",
    "DisallowStartOnRemoteAppSession": "false",
    "Volatile": "false",
}


def _children(element, allowed, required=()):
    result = {}
    for node in element:
        _require(type(node.tag) is str and node.tag.startswith("{" + NS + "}"))
        name = node.tag[len(NS) + 2 :]
        _require(name in allowed and name not in result and not (node.tail or "").strip())
        result[name] = node
    _require(set(required) <= set(result) and not (element.text or "").strip())
    return result


def _leaf(element):
    _require(not element.attrib and not list(element))
    return element.text or ""


def _bool(value):
    _require(value in {"true", "false", "1", "0"})
    return value in {"true", "1"}


@_closed
def normalize_task_xml(xml):
    _require(type(xml) is str and 0 < len(xml.encode("utf-8")) <= MAX_XML)
    _require("<!" not in xml and "\x00" not in xml)
    root = ET.fromstring(xml)
    _require(root.tag == "{" + NS + "}Task")
    _require(set(root.attrib) == {"version"} and root.attrib["version"] in {"1.2", "1.3", "1.4"})
    nodes = _children(
        root,
        {"RegistrationInfo", "Triggers", "Principals", "Settings", "Actions"},
        {"RegistrationInfo", "Triggers", "Principals", "Settings", "Actions"},
    )
    for name in ("RegistrationInfo", "Triggers", "Principals", "Settings"):
        _require(not nodes[name].attrib)
    registration = _children(
        nodes["RegistrationInfo"],
        {"Author", "Description", "URI", "Date"},
        {"Author", "Description", "URI"},
    )
    uri = _name(_leaf(registration["URI"]))
    plan_id = _NAME.fullmatch(uri)[1]
    author = _sid(_leaf(registration["Author"]))
    _require(_leaf(registration["Description"]) == "Laicai local backup schedule " + plan_id)
    if "Date" in registration:
        _require(len(_leaf(registration["Date"])) <= 40)
        datetime.fromisoformat(_leaf(registration["Date"]))
    trigger = _children(nodes["Triggers"], {"CalendarTrigger"}, {"CalendarTrigger"})[
        "CalendarTrigger"
    ]
    _require(set(trigger.attrib) <= {"id"})
    trigger_values = _children(
        trigger,
        {"Enabled", "StartBoundary", "ScheduleByDay", "RandomDelay"},
        {"StartBoundary", "ScheduleByDay"},
    )
    _require("Enabled" not in trigger_values or _bool(_leaf(trigger_values["Enabled"])))
    _require("RandomDelay" not in trigger_values or _leaf(trigger_values["RandomDelay"]) == "PT0S")
    start = _boundary(_leaf(trigger_values["StartBoundary"]))
    daily = trigger_values["ScheduleByDay"]
    _require(not daily.attrib)
    days = _children(daily, {"DaysInterval"}, {"DaysInterval"})
    _require(_leaf(days["DaysInterval"]) == "1")
    principal = _children(nodes["Principals"], {"Principal"}, {"Principal"})["Principal"]
    _require(
        set(principal.attrib) == {"id"}
        and re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,63}", principal.attrib["id"])
    )
    principal_values = _children(
        principal,
        {"UserId", "LogonType", "RunLevel", "ProcessTokenSidType"},
        {"UserId", "LogonType"},
    )
    _require(_sid(_leaf(principal_values["UserId"])) == author)
    _require(_leaf(principal_values["LogonType"]) == "InteractiveToken")
    # Windows exports the default LUA principal without a RunLevel element.
    _require(
        "RunLevel" not in principal_values
        or _leaf(principal_values["RunLevel"]) == "LeastPrivilege"
    )
    _require(
        "ProcessTokenSidType" not in principal_values
        or _leaf(principal_values["ProcessTokenSidType"]) == "Default"
    )
    settings = _children(
        nodes["Settings"],
        set(_SETTINGS) | set(_EXTRA_DEFAULTS) | {"IdleSettings"},
        (set(_SETTINGS) - set(_DEFAULTS)) | {"IdleSettings"},
    )
    normalized_settings = {}
    for key in _SETTINGS:
        text = _leaf(settings[key]) if key in settings else _DEFAULTS[key]
        normalized_settings[key] = _bool(text) if _SETTINGS[key] in {"true", "false"} else text
    for key, value in _EXTRA_DEFAULTS.items():
        if key in settings:
            text = _leaf(settings[key])
            _require(_bool(text) is False if value == "false" else text == value)
    idle = settings["IdleSettings"]
    _require(not idle.attrib)
    idle_values = _children(
        idle, {"StopOnIdleEnd", "RestartOnIdle", "Duration", "WaitTimeout"}, {"StopOnIdleEnd"}
    )
    _require(not _bool(_leaf(idle_values["StopOnIdleEnd"])))
    _require("RestartOnIdle" not in idle_values or not _bool(_leaf(idle_values["RestartOnIdle"])))
    for key, value in (("Duration", "PT10M"), ("WaitTimeout", "PT1H")):
        _require(key not in idle_values or _leaf(idle_values[key]) == value)
    actions = nodes["Actions"]
    _require(not actions.attrib or actions.attrib == {"Context": principal.attrib["id"]})
    execute = _children(actions, {"Exec"}, {"Exec"})["Exec"]
    _require(not execute.attrib)
    action = _children(
        execute,
        {"Command", "Arguments", "WorkingDirectory"},
        {"Command", "Arguments", "WorkingDirectory"},
    )
    python = _path(_leaf(action["Command"]))
    _require(PureWindowsPath(python).name.lower() in {"python.exe", "pythonw.exe"})
    arguments = _leaf(action["Arguments"])
    plan_root, binding = _argument_binding(arguments)
    return {
        "plan_id": plan_id,
        "sid": author,
        "python_path": python,
        "workspace": _path(_leaf(action["WorkingDirectory"])),
        "plan_root": plan_root,
        "host_journal_binding": binding,
        "start_boundary": start,
        "settings": normalized_settings,
    }


def matching_task(xml, expected):
    try:
        return normalize_task_xml(xml) == normalize_task_xml(expected)
    except BackupScheduleWindowsError:
        return False


# This constant contains no interpolated caller text. JSON is read as data only.
_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Console]::InputEncoding = [Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$service = $folder = $task = $null
$result = $null
$failed = $false
function Find-ExactTask($folder, $name) {
  try { return $folder.GetTask($name) }
  catch {
    $e = $_.Exception
    for ($i = 0; $i -lt 8 -and $null -ne $e.InnerException; $i++) { $e = $e.InnerException }
    if ($e.HResult -eq -2147024894) { return $null }
    throw
  }
}
try {
  $request = [Console]::In.ReadToEnd() | ConvertFrom-Json
  $keys = @($request.PSObject.Properties.Name | Sort-Object)
  $wanted = if ($request.op -eq 'install') {
    @('op','sid','task_name','xml')
  } else { @('op','task_name') }
  if (($keys -join ',') -cne (($wanted | Sort-Object) -join ',') -or
      $request.op -cnotin @('install','query','remove') -or
      $request.task_name -cnotmatch '^\\LaicaiBackup_[0-9a-f]{32}$') { throw 'invalid' }
  $service = New-Object -ComObject 'Schedule.Service'
  $service.Connect()
  $folder = $service.GetFolder('\')
  $task = Find-ExactTask $folder $request.task_name
  if ($request.op -eq 'install') {
    if ($null -ne $task) { $result = @{status='exists'} }
    else {
      $task = $folder.RegisterTask(
        $request.task_name, $request.xml, 2, $request.sid, $null, 3, $null)
      $result = @{status='installed'}
    }
  } elseif ($null -eq $task) { $result = @{status='not_found'} }
  elseif ($request.op -eq 'remove') {
    if ([int]$task.State -in @(2,4)) { $result = @{status='running'} }
    else {
      if ([int]$task.State -notin @(1,3)) { throw 'invalid' }
      $folder.DeleteTask($request.task_name, 0)
      $result = @{status='removed'}
    }
  } else {
    $states = @{1='disabled';2='queued';3='ready';4='running'}
    if (-not $states.ContainsKey([int]$task.State)) { throw 'invalid' }
    $next = [DateTime]$task.NextRunTime
    $stamp = $null
    if ($next.Year -gt 1900) {
      $stamp = $next.ToUniversalTime().ToString(
        "yyyy-MM-dd'T'HH:mm:ss.ffffff'Z'", [Globalization.CultureInfo]::InvariantCulture)
    }
    $result = @{
      status='found';xml=[string]$task.Xml;state=$states[[int]$task.State];next_run_at=$stamp
    }
  }
} catch { $failed = $true }
finally {
  foreach ($item in @($task,$folder,$service)) {
    if ($null -ne $item) {
      try { [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($item) }
      catch { $failed = $true }
    }
  }
}
if ($failed -or $null -eq $result) {
  [Console]::Error.WriteLine('LOCAL_BACKUP_SCHEDULE_WINDOWS_UNCONFIRMED')
  exit 1
}
[Console]::Out.WriteLine(($result | ConvertTo-Json -Depth 4 -Compress))
exit 0
"""


def _powershell():
    _require_windows()
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    function = kernel.GetSystemDirectoryW
    function.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32]
    function.restype = ctypes.c_uint32
    buffer = ctypes.create_unicode_buffer(32768)
    count = function(buffer, len(buffer))
    if not 0 < count < len(buffer):
        _reject("UNAVAILABLE")
    return str(PureWindowsPath(buffer.value) / "WindowsPowerShell/v1.0/powershell.exe")


def _run(request):
    """Bound both pipes and stdin; never kill a potentially mutating helper."""
    payload = json.dumps(request, ensure_ascii=True, allow_nan=False).encode("ascii")
    _require(len(payload) <= 128 * 1024)
    deadline = time.monotonic() + SECONDS
    child = subprocess.Popen(
        [
            _powershell(),
            "-NoLogo",
            "-NoProfile",
            "-NonInteractive",
            "-EncodedCommand",
            base64.b64encode(_SCRIPT.encode("utf-16-le")).decode("ascii"),
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        shell=False,
        close_fds=True,
        bufsize=0,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    )
    outputs = [bytearray(), bytearray()]
    failed = threading.Event()

    def read(stream, result, limit):
        try:
            while True:
                chunk = stream.read(min(65536, limit - len(result) + 1))
                if type(chunk) is not bytes:
                    raise ValueError
                if not chunk:
                    break
                if len(result) + len(chunk) > limit:
                    failed.set()
                    break
                result.extend(chunk)
        except BaseException:
            failed.set()
        finally:
            try:
                stream.close()
            except BaseException:
                failed.set()

    def write():
        try:
            offset = 0
            while offset < len(payload):
                written = child.stdin.write(payload[offset:])
                if type(written) is not int or not 0 < written <= len(payload) - offset:
                    raise ValueError
                offset += written
            child.stdin.close()
        except BaseException:
            failed.set()

    threads = []
    try:
        for target, arguments in (
            (read, (child.stdout, outputs[0], MAX_OUTPUT)),
            (read, (child.stderr, outputs[1], 4096)),
            (write, ()),
        ):
            thread = threading.Thread(target=target, args=arguments, daemon=True)
            threads.append(thread)
            thread.start()
        code = child.wait(timeout=max(0.0, deadline - time.monotonic()))
        for thread in threads:
            thread.join(timeout=max(0.0, deadline - time.monotonic()))
        if any(thread.is_alive() for thread in threads) or failed.is_set():
            _reject("UNCONFIRMED")
        if type(code) is not int or code != 0 or outputs[1]:
            _reject("UNCONFIRMED")
        raw = bytes(outputs[0])
        if not 0 < len(raw) <= MAX_OUTPUT:
            _reject("UNCONFIRMED")

        def pairs(items):
            result = {}
            for key, value in items:
                if key in result:
                    _reject("UNCONFIRMED")
                result[key] = value
            return result

        value = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=pairs,
            parse_constant=lambda _text: _reject("UNCONFIRMED"),
        )
        if type(value) is not dict:
            _reject("UNCONFIRMED")
        return value
    except BaseException:
        try:
            unknown = (
                any(thread.is_alive() for thread in threads)
                or child.poll() is None
                or not all(stream.closed for stream in (child.stdin, child.stdout, child.stderr))
            )
        except BaseException:
            unknown = True
        if unknown:
            _RETAINED.append((child, threads, outputs))
        raise


@_closed
def install(xml, task_name):
    task_name = _name(task_name)
    definition = normalize_task_xml(xml)
    _require(task_name == "\\LaicaiBackup_" + definition["plan_id"])
    _require(definition["sid"] == current_sid())
    expected_settings = {
        key: (_bool(value) if value in {"true", "false"} else value)
        for key, value in _SETTINGS.items()
    }
    _require(definition["settings"] == expected_settings)
    result = _run({"op": "install", "task_name": task_name, "xml": xml, "sid": definition["sid"]})
    if result == {"status": "exists"}:
        _reject("TASK_EXISTS")
    if result != {"status": "installed"}:
        _reject("UNCONFIRMED")


@_closed
def query(task_name):
    result = _run({"op": "query", "task_name": _name(task_name)})
    if result == {"status": "not_found"}:
        return None
    if set(result) != {"status", "xml", "state", "next_run_at"} or result["status"] != "found":
        _reject("UNCONFIRMED")
    if result["state"] not in {"ready", "running", "disabled", "queued"}:
        _reject("UNCONFIRMED")
    if type(result["xml"]) is not str or not 0 < len(result["xml"].encode("utf-8")) <= MAX_XML:
        _reject("UNCONFIRMED")
    stamp = result["next_run_at"]
    if stamp is not None:
        if type(stamp) is not str or not re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?Z", stamp
        ):
            _reject("UNCONFIRMED")
        if datetime.fromisoformat(stamp).utcoffset() != UTC.utcoffset(None):
            _reject("UNCONFIRMED")
    return {key: result[key] for key in ("xml", "state", "next_run_at")}


@_closed
def remove(task_name):
    result = _run({"op": "remove", "task_name": _name(task_name)})
    if result == {"status": "running"}:
        _reject("TASK_RUNNING")
    if result == {"status": "not_found"}:
        return False
    if result != {"status": "removed"}:
        _reject("UNCONFIRMED")
    return True
