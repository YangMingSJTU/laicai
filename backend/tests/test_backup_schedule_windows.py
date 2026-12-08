"""Pure Windows API/COM transport seams; never register an OS task or use real DPAPI."""

import base64
import ctypes
import importlib
import io
import json
import re
import subprocess
from copy import deepcopy
from xml.etree import ElementTree as ET

import pytest

from laicai.platform import backup_schedule_windows as native

PLAN = "a" * 32
NAME = "\\LaicaiBackup_" + PLAN
SID = "S-1-5-21-123-456-789-1001"
PYTHON = r"C:\Laicai workspace\backend\.venv\Scripts\python.exe"
WORKSPACE = r"C:\Laicai workspace"
ROOT = "C:\\Users\\Local\\Backup & plans\\" + PLAN
START = "2026-10-26T03:00:00+08:00"


@pytest.fixture
def xml():
    return native.task_xml(PLAN, SID, PYTHON, WORKSPACE, ROOT, START)


def element(xml, path):
    root = ET.fromstring(xml)
    result = root.find("/".join("{" + native.NS + "}" + part for part in path.split("/")))
    assert result is not None
    return root, result


def serialized(root):
    return ET.tostring(root, encoding="unicode")


@pytest.mark.parametrize("state", ["disabled", "configured", "unconfirmed"])
def test_explicit_journal_binding_roundtrips_two_canonical_windows_path_tokens(state):
    plan = r"C:\中文 & plan --host-journal-mode configured\owned"
    journal = r"C:\日志 --host-journal-root other & 汉字\journal"
    binding = {"state": state, "root": journal if state == "configured" else None}
    source = native.task_xml(
        PLAN, SID, PYTHON, WORKSPACE, plan, START, host_journal_binding=binding
    )
    actual = native.normalize_task_xml(source)
    assert actual["plan_root"] == plan and actual["host_journal_binding"] == binding
    _, action = element(source, "Actions/Exec/Arguments")
    arguments = [
        "-I",
        "-B",
        "-m",
        "laicai.platform.backup_schedule_cli",
        "run",
        "--plan-root",
        plan,
        "--host-journal-mode",
        state,
    ]
    if state == "configured":
        arguments += ["--host-journal-root", journal]
    assert action.text == subprocess.list2cmdline(arguments)


@pytest.mark.parametrize("prefix", ["-m", "-I -m"])
def test_task_requires_isolated_python_and_disabled_bytecode(xml, prefix):
    root, target = element(xml, "Actions/Exec/Arguments")
    assert target.text.startswith("-I -B -m ")
    target.text = prefix + target.text[len("-I -B -m") :]
    with pytest.raises(native.BackupScheduleWindowsError):
        native.normalize_task_xml(serialized(root))


@pytest.mark.parametrize(
    "arguments",
    [
        "-m laicai.platform.backup_schedule_cli run --plan-root C:\\owned",
        (
            "-m laicai.platform.backup_schedule_cli run --plan-root C:\\owned "
            "--host-journal-mode invalid"
        ),
        (
            "-m laicai.platform.backup_schedule_cli run --plan-root C:\\owned "
            "--host-journal-mode configured"
        ),
        (
            "-m laicai.platform.backup_schedule_cli run --plan-root C:\\owned "
            "--host-journal-mode disabled --host-journal-root C:\\journal"
        ),
        (
            "-m laicai.platform.backup_schedule_cli run --plan-root C:\\owned "
            "--host-journal-mode disabled --host-journal-mode configured"
        ),
        (
            '-m laicai.platform.backup_schedule_cli run --plan-root "C:\\owned" '
            "--host-journal-mode disabled"
        ),
    ],
)
def test_no_legacy_or_noncanonical_task_argument_shape_is_admitted(xml, arguments):
    root, target = element(xml, "Actions/Exec/Arguments")
    target.text = arguments
    with pytest.raises(native.BackupScheduleWindowsError):
        native.normalize_task_xml(serialized(root))


def test_import_is_lazy_and_does_not_call_native_or_spawn(monkeypatch):
    def forbidden(*_args, **_kwargs):
        raise AssertionError("Native resource must not start on import")

    monkeypatch.setattr(ctypes, "WinDLL", forbidden, raising=False)
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    importlib.reload(native)
    assert native._DPAPI is None and native._RETAINED == []


def test_definition_has_only_fixed_nonsecret_python_action_and_daily_current_user(xml):
    assert xml == native.task_xml(PLAN, SID, PYTHON, WORKSPACE, ROOT, START)
    value = native.normalize_task_xml(xml)
    assert value["sid"] == SID and value["plan_id"] == PLAN
    assert value["python_path"] == PYTHON and value["workspace"] == WORKSPACE
    assert value["plan_root"] == ROOT and value["start_boundary"] == START
    assert value["settings"] == {
        key: native._bool(value) if value in {"true", "false"} else value
        for key, value in native._SETTINGS.items()
    }
    assert "--plan-root" in xml and "backup_schedule_cli run" in xml
    assert "Password" not in xml and "RestartOnFailure" not in xml
    assert "&amp;" in xml


def test_windowless_venv_python_action_is_explicit_and_pinned():
    python = PYTHON.replace("python.exe", "pythonw.exe")
    value = native.task_xml(PLAN, SID, python, WORKSPACE, ROOT, START)
    assert native.normalize_task_xml(value)["python_path"] == python
    assert not native.matching_task(
        value, native.task_xml(PLAN, SID, PYTHON, WORKSPACE, ROOT, START)
    )


def test_disabled_task_setting_remains_visible_and_different_from_enabled_plan(xml):
    root, enabled = element(xml, "Settings/Enabled")
    enabled.text = "false"
    disabled = serialized(root)
    assert native.normalize_task_xml(disabled)["settings"]["Enabled"] is False
    assert native.normalize_task_xml(xml)["settings"]["Enabled"] is True
    assert not native.matching_task(disabled, xml)
    assert native.matching_task(disabled, disabled)


def test_disabled_task_setting_does_not_admit_disabled_or_extra_trigger(xml):
    root, enabled = element(xml, "Settings/Enabled")
    enabled.text = "false"
    disabled = serialized(root)
    root, trigger_enabled = element(disabled, "Triggers/CalendarTrigger/Enabled")
    trigger_enabled.text = "false"
    assert not native.matching_task(serialized(root), disabled)


def test_known_os_defaults_boolean_and_namespace_normalization_are_semantic(xml):
    root = ET.fromstring(xml)
    root.set("version", "1.4")
    settings = root.find("{" + native.NS + "}Settings")
    for child in settings:
        if child.text in {"true", "false"}:
            child.text = "1" if child.text == "true" else "0"
    for key, value in native._EXTRA_DEFAULTS.items():
        ET.SubElement(settings, "{" + native.NS + "}" + key).text = value
    idle = settings.find("{" + native.NS + "}IdleSettings")
    for key, value in (("Duration", "PT10M"), ("WaitTimeout", "PT1H")):
        ET.SubElement(idle, "{" + native.NS + "}" + key).text = value
    principal = root.find("{" + native.NS + "}Principals/{" + native.NS + "}Principal")
    ET.SubElement(principal, "{" + native.NS + "}ProcessTokenSidType").text = "Default"
    registration = root.find("{" + native.NS + "}RegistrationInfo")
    ET.SubElement(registration, "{" + native.NS + "}Date").text = "2026-10-25T12:00:00+08:00"
    trigger = root.find("{" + native.NS + "}Triggers/{" + native.NS + "}CalendarTrigger")
    ET.SubElement(trigger, "{" + native.NS + "}RandomDelay").text = "PT0S"
    assert native.matching_task(serialized(root), xml)


@pytest.mark.parametrize("key", list(native._DEFAULTS))
def test_only_documented_equivalent_omitted_defaults_are_accepted(xml, key):
    root, settings = element(xml, "Settings")
    settings.remove(settings.find("{" + native.NS + "}" + key))
    assert native.matching_task(serialized(root), xml)


def test_registered_os_xml_can_omit_the_default_least_privilege_run_level(xml):
    root, principal = element(xml, "Principals/Principal")
    principal.remove(principal.find("{" + native.NS + "}RunLevel"))
    settings = root.find("{" + native.NS + "}Settings")
    for key in native._DEFAULTS:
        settings.remove(settings.find("{" + native.NS + "}" + key))
    trigger = root.find("{" + native.NS + "}Triggers/{" + native.NS + "}CalendarTrigger")
    trigger.remove(trigger.find("{" + native.NS + "}Enabled"))
    assert native.matching_task(serialized(root), xml)


@pytest.mark.parametrize(
    ("container", "name", "value"),
    [
        ("Principals/Principal", "RunLevel", "HighestAvailable"),
        ("Principals/Principal", "RequiredPrivileges", ""),
        ("Principals/Principal", "GroupId", "S-1-5-32-544"),
        ("Principals", "Principal", ""),
        ("Triggers", "CalendarTrigger", ""),
        ("Actions", "Exec", ""),
    ],
)
def test_omitted_run_level_never_skips_privilege_action_or_trigger_validation(
    xml, container, name, value
):
    root, principal = element(xml, "Principals/Principal")
    principal.remove(principal.find("{" + native.NS + "}RunLevel"))
    owner = root.find("/".join("{" + native.NS + "}" + part for part in container.split("/")))
    extra = ET.SubElement(owner, "{" + native.NS + "}" + name)
    extra.text = value
    if name == "RequiredPrivileges":
        ET.SubElement(extra, "{" + native.NS + "}Privilege").text = "SeCreateTokenPrivilege"
    assert not native.matching_task(serialized(root), xml)


@pytest.mark.parametrize(
    ("path", "value"),
    [
        ("Principals/Principal/UserId", "S-1-5-18"),
        ("Principals/Principal/LogonType", "S4U"),
        ("Principals/Principal/RunLevel", "HighestAvailable"),
        ("Settings/MultipleInstancesPolicy", "StopExisting"),
        ("Settings/AllowHardTerminate", "true"),
        ("Settings/ExecutionTimeLimit", "PT72H"),
        ("Settings/StartWhenAvailable", "false"),
        ("Settings/StopIfGoingOnBatteries", "true"),
        ("Settings/DisallowStartIfOnBatteries", "true"),
        ("Settings/IdleSettings/StopOnIdleEnd", "true"),
        ("Triggers/CalendarTrigger/StartBoundary", "2026-10-26T04:00:00+08:00"),
        ("Triggers/CalendarTrigger/ScheduleByDay/DaysInterval", "2"),
        ("Actions/Exec/Command", r"C:\Windows\System32\cmd.exe"),
        (
            "Actions/Exec/Arguments",
            "-m laicai.platform.backup_schedule_cli run --plan-root C:\\x --force",
        ),
        ("Actions/Exec/WorkingDirectory", r"C:\different"),
    ],
)
def test_changed_security_schedule_or_action_cannot_match(xml, path, value):
    root, child = element(xml, path)
    child.text = value
    assert not native.matching_task(serialized(root), xml)


@pytest.mark.parametrize(
    ("container", "child"),
    [("Actions", "Exec"), ("Triggers", "CalendarTrigger"), ("Principals", "Principal")],
)
def test_extra_actions_triggers_and_principals_are_not_ignored(xml, container, child):
    root, node = element(xml, container)
    node.append(deepcopy(node.find("{" + native.NS + "}" + child)))
    assert not native.matching_task(serialized(root), xml)


@pytest.mark.parametrize(
    ("container", "child"),
    [
        ("Settings", "RestartOnFailure"),
        ("Triggers/CalendarTrigger", "Repetition"),
        ("Triggers/CalendarTrigger", "EndBoundary"),
        ("Principals/Principal", "GroupId"),
        ("Actions", "ComHandler"),
    ],
)
def test_unknown_or_active_extra_nodes_are_rejected(xml, container, child):
    root, node = element(xml, container)
    ET.SubElement(node, "{" + native.NS + "}" + child).text = "unexpected"
    assert not native.matching_task(serialized(root), xml)


@pytest.mark.parametrize(
    "start", ["2026-10-26T03:00:00", "2026-10-26T03:00:00Z", "2026-10-26T03:00:01+08:00"]
)
def test_generated_boundary_requires_explicit_beijing_three_am(start):
    with pytest.raises(native.BackupScheduleWindowsError):
        native.task_xml(PLAN, SID, PYTHON, WORKSPACE, ROOT, start)


def test_same_fixed_offset_instant_can_be_normalized_from_os_utc(xml):
    root, node = element(xml, "Triggers/CalendarTrigger/StartBoundary")
    node.text = "2026-10-25T19:00:00Z"
    assert native.matching_task(serialized(root), xml)


@pytest.mark.parametrize(
    "path",
    [
        r"\\server\share\python.exe",
        r"C:\x\..\python.exe",
        r"C:\%USERPROFILE%\python.exe",
        'C:\\x"bad\\python.exe',
        "C:\\bad\n\\python.exe",
    ],
)
def test_paths_never_become_command_or_environment_expansion(path):
    with pytest.raises(native.BackupScheduleWindowsError):
        native.task_xml(PLAN, SID, path, WORKSPACE, ROOT, START)


class Function:
    def __init__(self, call):
        self.call = call

    def __call__(self, *args):
        return self.call(*args)


@pytest.fixture
def dpapi(monkeypatch):
    state = {"calls": [], "buffers": [], "free": [], "fail": False, "free_fail": False}

    def transform(*args):
        source, description, entropy, reserved, prompt, flags, destination = args
        source, destination = source._obj, destination._obj
        plain = ctypes.string_at(source.data, source.length)
        state["calls"].append((description, entropy, reserved, prompt, flags, plain))
        state["source"] = source
        output = b"native-output-only"
        buffer = ctypes.create_string_buffer(output)
        state["buffers"].append(buffer)
        destination.length = len(output)
        destination.data = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte))
        return not state["fail"]

    def free(pointer):
        state["free"].append(ctypes.string_at(pointer, len(b"native-output-only")))
        source = state["source"]
        assert ctypes.string_at(source.data, source.length) == bytes(source.length)
        return 1 if state["free_fail"] else None

    class Library:
        pass

    crypt, kernel = Library(), Library()
    crypt.CryptProtectData = Function(transform)
    crypt.CryptUnprotectData = Function(transform)
    kernel.LocalFree = Function(free)
    monkeypatch.setattr(native, "_require_windows", lambda: None)
    monkeypatch.setattr(
        ctypes,
        "WinDLL",
        lambda name, **_kwargs: crypt if name == "crypt32" else kernel,
        raising=False,
    )
    monkeypatch.setattr(native, "_DPAPI", native._Crypto())
    return state, crypt, kernel


@pytest.mark.parametrize("method", ["protect", "unprotect"])
def test_real_ctypes_blob_calls_use_current_user_ui_forbidden_and_localfree(dpapi, method):
    state, crypt, kernel = dpapi
    result = getattr(native, method)(b"private-input-not-an-error")
    assert result == b"native-output-only"
    assert state["calls"] == [(None, None, None, None, 1, b"private-input-not-an-error")]
    assert state["free"] == [bytes(len(result))]
    assert len(crypt.CryptProtectData.argtypes) == len(crypt.CryptUnprotectData.argtypes) == 7
    assert kernel.LocalFree.restype is ctypes.c_void_p


@pytest.mark.parametrize("method", ["protect", "unprotect"])
def test_dpapi_failure_stays_static_and_still_clears_and_frees_native_output(dpapi, method):
    state, _crypt, _kernel = dpapi
    state["fail"] = True
    with pytest.raises(native.BackupScheduleWindowsError) as caught:
        getattr(native, method)(b"private-secret")
    assert caught.value.code == "LOCAL_BACKUP_SCHEDULE_WINDOWS_UNCONFIRMED"
    assert str(caught.value) == caught.value.code and caught.value.__context__ is None
    assert state["free"] == [bytes(len(b"native-output-only"))]


def test_dpapi_localfree_unknown_cannot_return_plaintext_as_confirmed(dpapi):
    dpapi[0]["free_fail"] = True
    with pytest.raises(native.BackupScheduleWindowsError):
        native.unprotect(b"private-ciphertext")


@pytest.mark.parametrize(
    "value",
    [b"", "private-secret", bytearray(b"x"), b"x" * (native.MAX_CIPHERTEXT + 1)],
    ids=["empty", "text", "mutable", "oversize"],
)
@pytest.mark.parametrize("method", ["protect", "unprotect"])
def test_dpapi_rejects_invalid_inputs_before_native(monkeypatch, value, method):
    monkeypatch.setattr(native, "_crypto", lambda: pytest.fail("Unexpected native call"))
    with pytest.raises(native.BackupScheduleWindowsError):
        getattr(native, method)(value)


def test_current_sid_reuses_owned_backup_native_identity(monkeypatch):
    from laicai.platform import local_backup_files

    class Windows:
        sid = SID

    monkeypatch.setattr(native, "_require_windows", lambda: None)
    monkeypatch.setattr(local_backup_files, "_windows", lambda: Windows())
    assert native.current_sid() == SID


@pytest.fixture
def run_seam(monkeypatch):
    calls = []
    response = {"status": "installed"}

    def run(request):
        calls.append(request)
        return deepcopy(response)

    monkeypatch.setattr(native, "_run", run)
    monkeypatch.setattr(native, "current_sid", lambda: SID)
    return calls, response


def test_install_is_explicit_create_only_with_no_secret_or_script_interpolation(xml, run_seam):
    calls, _response = run_seam
    assert native.install(xml, NAME) is None
    assert calls == [{"op": "install", "task_name": NAME, "xml": xml, "sid": SID}]
    assert re.search(r"\.RegisterTask\(\s*\$request.task_name, \$request.xml, 2,", native._SCRIPT)
    assert "$null, 3, $null)" in native._SCRIPT
    assert "Stop(" not in native._SCRIPT and "DeleteTask($request.task_name, 0)" in native._SCRIPT
    assert "-2147024894" in native._SCRIPT and "8004130F" not in native._SCRIPT


@pytest.mark.parametrize(
    "name", ["\\Other", "LaicaiBackup_" + PLAN, NAME + "\n", "\\LaicaiBackup_" + "A" * 32]
)
def test_invalid_task_names_are_rejected_before_transport(run_seam, name):
    with pytest.raises(native.BackupScheduleWindowsError):
        native.query(name)
    assert run_seam[0] == []


def test_install_cannot_overwrite_a_task_or_register_foreign_principal(xml, run_seam, monkeypatch):
    calls, response = run_seam
    response.update(status="exists")
    with pytest.raises(native.BackupScheduleWindowsError) as caught:
        native.install(xml, NAME)
    assert caught.value.code.endswith("TASK_EXISTS") and len(calls) == 1
    monkeypatch.setattr(native, "current_sid", lambda: "S-1-5-18")
    with pytest.raises(native.BackupScheduleWindowsError):
        native.install(xml, NAME)
    assert len(calls) == 1


@pytest.mark.parametrize("state", ["ready", "running", "disabled", "queued"])
def test_query_is_read_only_and_returns_closed_state_and_utc(xml, run_seam, state):
    calls, response = run_seam
    response.update(status="found", xml=xml, state=state, next_run_at="2026-10-25T19:00:00.000000Z")
    assert native.query(NAME) == {
        "xml": xml,
        "state": state,
        "next_run_at": "2026-10-25T19:00:00.000000Z",
    }
    assert calls == [{"op": "query", "task_name": NAME}]


def test_only_exact_not_found_can_be_none_and_running_is_never_removed(run_seam):
    calls, response = run_seam
    response.update(status="not_found")
    assert native.query(NAME) is None and native.remove(NAME) is False
    response.update(status="running")
    with pytest.raises(native.BackupScheduleWindowsError) as caught:
        native.remove(NAME)
    assert caught.value.code.endswith("TASK_RUNNING")
    assert calls[-1] == {"op": "remove", "task_name": NAME}


@pytest.mark.parametrize(
    "response",
    [
        {"status": "denied"},
        {"status": "not_found", "error": "SECRET"},
        {"status": "found", "xml": "x", "state": "unknown", "next_run_at": None},
        {
            "status": "found",
            "xml": "x",
            "state": "ready",
            "next_run_at": "2026-10-25T03:00:00+08:00",
        },
    ],
)
def test_unknown_scheduler_outputs_fail_closed_without_arbitrary_error_text(monkeypatch, response):
    monkeypatch.setattr(native, "_run", lambda _request: response)
    with pytest.raises(native.BackupScheduleWindowsError) as caught:
        native.query(NAME)
    assert "SECRET" not in str(caught.value) and caught.value.code.endswith("UNCONFIRMED")


class Input(io.BytesIO):
    def close(self):
        self.original = self.getvalue()
        super().close()


class Child:
    def __init__(self, stdout=b'{"status":"not_found"}', stderr=b"", code=0, failure=None):
        self.stdin, self.stdout, self.stderr = Input(), io.BytesIO(stdout), io.BytesIO(stderr)
        self.code, self.failure = code, failure

    def wait(self, *, timeout):
        assert 0 <= timeout <= native.SECONDS
        if self.failure:
            raise self.failure
        return self.code

    def poll(self):
        return self.code

    def kill(self):
        pytest.fail("No scheduler helper kill")

    terminate = kill


@pytest.fixture
def child_seam(monkeypatch):
    child = Child()
    calls = []

    def popen(arguments, **options):
        calls.append((arguments, options))
        return child

    monkeypatch.setattr(
        native, "_powershell", lambda: r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"
    )
    monkeypatch.setattr(subprocess, "Popen", popen)
    monkeypatch.setattr(native, "_RETAINED", [])
    return child, calls


def test_fixed_script_transport_uses_bounded_structured_stdin_without_shell_or_policy_bypass(
    child_seam,
):
    child, calls = child_seam
    assert native.query(NAME) is None
    arguments, options = calls[0]
    assert arguments[1:5] == ["-NoLogo", "-NoProfile", "-NonInteractive", "-EncodedCommand"]
    assert base64.b64decode(arguments[5]).decode("utf-16-le") == native._SCRIPT
    assert options["shell"] is False and "ExecutionPolicy" not in arguments
    assert json.loads(child.stdin.original) == {"op": "query", "task_name": NAME}
    assert child.stdout.closed and child.stderr.closed and child.stdin.closed


@pytest.mark.parametrize(
    "payload",
    [
        b'{"status":"not_found","status":"found"}',
        b'{"status":NaN}',
        b"not-json",
        b"x" * (native.MAX_OUTPUT + 1),
    ],
    ids=["duplicate", "nonfinite", "invalid", "oversize"],
)
def test_protocol_stdout_is_closed_and_bounded_even_when_helper_exit_is_zero(child_seam, payload):
    child_seam[0].stdout = io.BytesIO(payload)
    with pytest.raises(native.BackupScheduleWindowsError):
        native.query(NAME)


def test_child_stderr_and_unknown_exit_never_leak_the_original_message(child_seam):
    child_seam[0].stderr = io.BytesIO(b"PRIVATE-URL-SECRET")
    with pytest.raises(native.BackupScheduleWindowsError) as caught:
        native.query(NAME)
    assert "PRIVATE" not in str(caught.value) and caught.value.__context__ is None


def test_timeout_keeps_helper_unknown_without_kill_or_fake_not_found(child_seam):
    child = child_seam[0]
    child.code = None
    child.failure = subprocess.TimeoutExpired("closed-script", native.SECONDS)
    with pytest.raises(native.BackupScheduleWindowsError) as caught:
        native.query(NAME)
    assert caught.value.code.endswith("UNCONFIRMED")
    assert native._RETAINED[0][0] is child


def test_original_interrupt_crosses_transport_without_secondary_exception_replacement(child_seam):
    original = KeyboardInterrupt("interrupt-only")
    child_seam[0].failure = original
    child_seam[0].code = None
    with pytest.raises(KeyboardInterrupt) as caught:
        native.query(NAME)
    assert caught.value is original and native._RETAINED[0][0] is child_seam[0]
