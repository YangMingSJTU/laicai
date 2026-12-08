"""Closed inputs and short owned Windows processes; no PG, service, source or Task."""

import ctypes
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from laicai.market import monitor_windows as win
from laicai.platform import local_control as control

IDENTITY = {
    "pid": 123,
    "parent_pid": 100,
    "created_at_ticks": 134410842825347662,
    "image": str(Path(sys.executable).absolute()),
}
WMI = {
    "pid": 123,
    "parent_pid": 100,
    "name": Path(sys.executable).name,
    "creation_dmtf": "20261207113122.123456+480",
}
windows = pytest.mark.skipif(os.name != "nt", reason="Requires actual Windows kernel APIs")


@pytest.mark.parametrize("raw", [None, True, -1, float("inf"), float("nan"), "1"])
def test_timeout_is_closed(raw):
    if raw is None:
        assert win._deadline(raw) is None
    else:
        with pytest.raises(win.WindowsOwnershipError):
            win._deadline(raw)


def test_dmtf_preserves_raw_and_converts_offset_without_native_tolerance():
    value = win._wmi_value(WMI, IDENTITY)
    assert value["creation_dmtf"] == WMI["creation_dmtf"]
    assert value["creation_utc_micro"] == "2026-12-07T03:31:22.123456+00:00"
    # No claim of equality, rounding or +/- tolerance against FILETIME ticks.
    assert "created_at_ticks" not in value


@pytest.mark.parametrize(
    "patch",
    [
        {"pid": True},
        {"pid": 124},
        {"parent_pid": 99},
        {"name": "foreign.exe"},
        {"creation_dmtf": "20261207113122.12345+480"},
        {"creation_dmtf": "20261207113122.******+480"},
        {"creation_dmtf": "20261207113122.123456+***"},
        {"creation_dmtf": "20261207113122.123456+9999"},
        {"creation_dmtf": "20261307113122.123456+480"},
        {"extra": "untrusted"},
    ],
)
def test_dmtf_or_identity_mismatch_is_closed(patch):
    with pytest.raises(ValueError):
        win._wmi_value({**WMI, **patch}, IDENTITY)


def test_capture_wmi_binds_both_native_observations(monkeypatch):
    instances = []

    class Native:
        def __init__(self, pid):
            assert pid == IDENTITY["pid"]
            self.identity = dict(IDENTITY)
            self.cleanup_confirmed = False
            instances.append(self)

        def __enter__(self):
            return self

        def __exit__(self, *_):
            self.cleanup_confirmed = True

        def exit_code(self):
            return 259

    monkeypatch.setattr(control, "NativeProcess", Native)
    monkeypatch.setattr(win, "_wmi_process", lambda pid: dict(WMI))
    value = win.capture_wmi(IDENTITY)
    assert value == {
        "contract": "monitor-wmi-pair/v1",
        "native": IDENTITY,
        **WMI,
        "creation_utc_micro": "2026-12-07T03:31:22.123456+00:00",
    }
    assert len(instances) == 2 and all(x.cleanup_confirmed for x in instances)


def test_capture_wmi_never_treats_denied_as_absent(monkeypatch):
    def denied(pid):
        raise PermissionError("TEST denied")

    monkeypatch.setattr(control, "NativeProcess", denied)
    monkeypatch.setattr(win, "_wmi_process", lambda pid: pytest.fail("No fallback for denied"))
    with pytest.raises(PermissionError):
        win.capture_wmi(IDENTITY)


def test_read_wmi_does_not_open_native_handle(monkeypatch):
    monkeypatch.setattr(control, "NativeProcess", lambda pid: pytest.fail("Read-only WMI only"))
    monkeypatch.setattr(win, "_wmi_process", lambda pid: dict(WMI))
    value = win.read_wmi(123)
    assert value["contract"] == "monitor-wmi-observation/v1"
    assert value["creation_utc_micro"] == "2026-12-07T03:31:22.123456+00:00"


@pytest.mark.parametrize("claimed,actual", [(True, 1), (259, 259), (1, None), (1, 2)])
def test_abnormal_containment_rejects_running_or_wrong_primary(claimed, actual):
    child = win.JobProcess.__new__(win.JobProcess)
    child.job, child.job_close_attempted, child.containment_requested = 123, False, False
    child.poll = lambda: actual
    with pytest.raises(win.WindowsOwnershipError):
        child.contain_abnormal(exit_code=claimed)
    assert child.containment_requested is False


@pytest.mark.parametrize(
    "env",
    [{}, {"PATH": "a", "Path": "b"}, {"X=Y": "z"}, {"X": "bad\0data"}, {"X": 1}, {True: "yes"}],
)
def test_environment_is_explicit_and_closed(tmp_path, env):
    with pytest.raises(win.WindowsOwnershipError):
        win._launch_inputs([str(Path(sys.executable).absolute())], str(tmp_path), env)


def test_launch_inputs_do_not_merge_ambient_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("TEST_UNRELATED_SECRET", "must-not-inherit")
    _, _, command, env = win._launch_inputs(
        [str(Path(sys.executable).absolute()), "argument with space"], tmp_path, {"X": "one"}
    )
    assert '"argument with space"' in command
    assert env == "X=one\0\0" and "SECRET" not in env


def test_members_retries_incomplete_buffer_and_returns_complete_list(monkeypatch):
    class Kernel:
        calls = 0

        def QueryInformationJobObject(self, job, kind, buffer, size, returned):
            assert job == 123 and kind == 3
            self.calls += 1
            header = (win.w.DWORD * 2).from_buffer(buffer)
            header[0] = 21
            if self.calls == 1:
                header[1] = 16
                return False
            header[1] = 21
            values = (ctypes.c_size_t * 21).from_buffer(buffer, 8)
            for i in range(21):
                values[i] = i + 1
            return True

    child = win.JobProcess.__new__(win.JobProcess)
    child.job, child.job_close_attempted, child.kernel = 123, False, Kernel()
    monkeypatch.setattr(ctypes, "get_last_error", lambda: 234, raising=False)
    assert child.members() == tuple(range(1, 22))
    assert child.kernel.calls == 2


def test_unknown_auxiliary_close_cannot_become_cleanup_success():
    class Kernel:
        def CloseHandle(self, handle):
            return True

    child = win.JobProcess.__new__(win.JobProcess)
    child.job, child.process, child.kernel = 123, 456, Kernel()
    child.job_close_attempted, child.empty_confirmed = False, False
    child.cleanup_confirmed, child.auxiliary_cleanup_confirmed = False, False
    child.poll, child.members = lambda: 0, lambda: ()
    with pytest.raises(win.WindowsOwnershipError):
        child.close_handles()
    assert child.cleanup_confirmed is False and child.process is child.job is None


@pytest.mark.parametrize("pid", [True, 0, -1, 2**32, "123;exit", None])
def test_read_wmi_pid_is_closed_before_process_launch(monkeypatch, pid):
    monkeypatch.setattr(win, "_wmi_process", lambda pid: pytest.fail("Invalid PID must not launch"))
    with pytest.raises(win.WindowsOwnershipError):
        win.read_wmi(pid)


def test_wmi_helper_timeout_keeps_original_without_kill(monkeypatch):
    class Process:
        def communicate(self, timeout):
            assert timeout == 15
            raise subprocess.TimeoutExpired("TEST read-only WMI helper", timeout)

        def kill(self):
            pytest.fail("No timeout Kill fallback")

    process = Process()
    monkeypatch.setenv("SystemRoot", str(Path(sys.executable).parent))
    monkeypatch.setattr(subprocess, "Popen", lambda *args, **kwargs: process)
    before = len(win._RETAINED)
    with pytest.raises(win.WindowsOwnershipError):
        win.read_wmi(123)
    assert len(win._RETAINED) == before + 1 and win._RETAINED[-1] is process
    win._RETAINED.pop()


@pytest.fixture
def private_root(tmp_path):
    if os.name != "nt":
        pytest.skip("Requires Windows private directory ACL")
    return control._private(tmp_path / "owned-windows-test", create=True)


def _env():
    return {
        key: value
        for key, value in os.environ.items()
        if key.upper() in {"SYSTEMROOT", "WINDIR", "TEMP", "TMP", "LOCALAPPDATA"}
    }


def _wait_file(path, process=None, timeout=8):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if path.exists():
            return
        if process is not None and process.poll() is not None:
            raise AssertionError("Owned TEST process exited before its witness")
        time.sleep(0.02)
    raise AssertionError("Owned TEST witness was not received")


@windows
def test_actual_lease_exclusive_releases_and_preserves_file(private_root):
    with win.StoreLease(private_root) as first:
        assert first.held
        with pytest.raises(win.LeaseBusy):
            win.StoreLease(private_root).acquire()
    assert first.cleanup_confirmed and first.path.exists()
    first.path.write_bytes(b"TEST preserved lease file")
    with win.StoreLease(private_root) as second:
        assert second.held
    assert first.path.read_bytes() == b"TEST preserved lease file"


@windows
def test_actual_lease_rejects_hardlinked_file(private_root):
    path = private_root / "store.lease"
    with win.StoreLease(private_root):
        pass
    os.link(path, private_root / "owned-hardlink")
    with pytest.raises(win.WindowsOwnershipError):
        win.StoreLease(private_root).acquire()


@windows
def test_actual_job_normal_exit_and_timeout_never_kills(private_root):
    with (private_root / "normal.log").open("xb") as log:
        child = win.JobProcess(
            [sys.executable, "-I", "-B", "-c", "import time;time.sleep(.4);print('TEST normal')"],
            cwd=private_root,
            env=_env(),
            stdout=log,
        )
        assert child.identity["pid"] == child.pid and child.pid in child.members()
        with pytest.raises(subprocess.TimeoutExpired):
            child.wait(timeout=0)
        assert child.poll() is None
        assert child.wait(timeout=5) == 0
        assert child.wait_empty(timeout=3)
        child.close_handles()
    assert child.cleanup_confirmed and not child.containment_requested
    assert (private_root / "normal.log").read_text().strip() == "TEST normal"


@windows
def test_actual_owned_descendants_are_contained_after_record(private_root):
    witness = private_root / "descendant.json"
    code = (
        "import json,os,subprocess,sys;from pathlib import Path;"
        "p=subprocess.Popen([sys.executable,'-I','-B','-c','import time;time.sleep(20)']);"
        f"Path({str(witness)!r}).write_text(json.dumps({{'pid':p.pid}}));os._exit(29)"
    )
    with (private_root / "contain.log").open("xb") as log:
        child = win.JobProcess(
            [sys.executable, "-I", "-B", "-c", code], cwd=private_root, env=_env(), stdout=log
        )
        try:
            _wait_file(witness)
            descendant = json.loads(witness.read_bytes())["pid"]
            assert child.wait(timeout=5) == 29
            assert descendant in child.members()
            with control.NativeProcess(descendant) as native:
                assert native.exit_code() == 259
                (private_root / "containment-intent.json").write_text(
                    '{"scope":"TEST owned Job only","original_run_outcome":"unknown"}'
                )
                child.contain_abnormal(exit_code=29)
                assert child.wait(timeout=5) == 29
                assert native.wait(time.monotonic() + 5) != 259
                assert child.wait_empty(timeout=5)
            assert native.cleanup_confirmed
            child.close_handles()
        finally:
            if child.job is not None and not child.containment_requested:
                (private_root / "TEST-failure-containment-intent").write_text("unknown")
                child.contain_abnormal(exit_code=child.wait(timeout=5))
                child.wait_empty(timeout=5)
                child.close_handles()
    assert child.cleanup_confirmed and child.containment_requested


@windows
def test_actual_supervisor_crash_closes_job_and_releases_lease(private_root):
    witness, trigger = private_root / "ready.json", private_root / "TEST-crash"
    code = f"""
import json,os,sys,time
from pathlib import Path
from laicai.market.monitor_windows import JobProcess,StoreLease
root=Path({str(private_root)!r})
lease=StoreLease(root).acquire()
log=(root/'crash-child.log').open('xb')
child=JobProcess([sys.executable,'-I','-B','-c','import time;time.sleep(20)'],
                 cwd=root,env={{k:v for k,v in os.environ.items() if k.upper() in
                 {{'SYSTEMROOT','WINDIR','TEMP','TMP','LOCALAPPDATA'}}}},stdout=log)
(root/'ready.json').write_text(json.dumps(child.identity))
end=time.monotonic()+20
while not (root/'TEST-crash').exists() and time.monotonic()<end:time.sleep(.02)
os._exit(23)
"""
    with (private_root / "crash-supervisor.log").open("xb") as log:
        supervisor = subprocess.Popen(
            [sys.executable, "-I", "-B", "-c", code],
            cwd=private_root,
            env=_env(),
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        try:
            _wait_file(witness, supervisor)
            identity = json.loads(witness.read_bytes())
            with control.NativeProcess(identity["pid"]) as native:
                assert native.identity == identity
                with pytest.raises(win.LeaseBusy):
                    win.StoreLease(private_root).acquire()
                trigger.write_text("TEST authorized os._exit, no Kill")
                assert supervisor.wait(timeout=8) == 23
                assert native.wait(time.monotonic() + 5) != 259
            assert native.cleanup_confirmed
            with win.StoreLease(private_root) as next_lease:
                assert next_lease.held
        finally:
            if supervisor.poll() is None:
                trigger.write_text("TEST owned crash cleanup")
                supervisor.wait(timeout=8)


@windows
def test_actual_wmi_pair_for_owned_live_child(private_root):
    with (private_root / "wmi.log").open("xb") as log:
        child = win.JobProcess(
            [sys.executable, "-I", "-B", "-c", "import time;time.sleep(5)"],
            cwd=private_root,
            env=_env(),
            stdout=log,
        )
        pair = win.capture_wmi(child.identity)
        assert pair["native"] == child.identity and pair["pid"] == child.pid
        assert len(pair["creation_dmtf"]) == 25
        assert child.wait(timeout=8) == 0
        child.wait_empty(timeout=3)
        child.close_handles()
    assert child.cleanup_confirmed
