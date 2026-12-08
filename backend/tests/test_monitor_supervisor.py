"""Supervisor boundaries with closed TEST controls; no process, SQL or source IO."""

import hashlib
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from laicai.market import monitor_runtime_host as host
from laicai.market import monitor_supervisor as supervisor
from laicai.platform import local_control as control

SID = "S-1-5-21-100-200-300-1001"
REJECTED = (ValueError, control.NotReady)


def native(pid, parent):
    return {
        "pid": pid,
        "parent_pid": parent,
        "created_at_ticks": 134410800000000000 + pid,
        "image": str(Path(sys.executable).absolute()),
    }


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = control.encode(value)
    with path.open("xb") as stream:
        stream.write(raw)
    return hashlib.sha256(raw).hexdigest()


def replace(path, value):
    path.write_bytes(control.encode(value))


@pytest.fixture
def case(tmp_path, monkeypatch):
    root = tmp_path / "owned-test-supervisor"
    root.mkdir()
    (root / "data").mkdir()

    def private(path, *, create=False):
        path = Path(path)
        if create:
            path.mkdir()
        assert path.is_dir()
        return path

    class Lease:
        def __init__(self, path):
            self.path = path

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

    monkeypatch.setattr(control, "_private", private)
    monkeypatch.setattr(control, "_write", write)
    monkeypatch.setattr(supervisor.profile, "private_root", lambda path: Path(path))
    monkeypatch.setattr(supervisor.profile.windows, "current_sid", lambda: SID)
    monkeypatch.setattr(supervisor, "StoreLease", Lease)
    monkeypatch.setattr(control, "_listeners", lambda port: set())
    monkeypatch.setattr(host, "_process_ids", set)
    monkeypatch.setattr(
        host,
        "_observe_native",
        lambda identity, pids: {
            "expected": identity,
            "state": "absent" if identity else "not_applicable",
            "actual": None,
            "exit_code": None,
        },
    )
    binding = SimpleNamespace(
        root=root,
        deployment_id="a" * 32,
        deployment_seal="b" * 64,
        base_seal="5" * 64,
        effective_document={
            "python": str(Path(sys.executable).absolute()),
            "relay": {"port": 19004},
        },
        bootstrap={
            "data_dir": str(root / "data"),
            "local_port": 19001,
            "public_port": 19002,
            "pg_port": 19003,
            "identity": {"database": "laicai_test_monitor_" + "c" * 12},
        },
    )
    return SimpleNamespace(root=root, binding=binding)


def supervision_controls(case):
    root, binding = case.root, case.binding
    directory = root / "supervisions" / ("d" * 32)
    directory.mkdir(parents=True)
    value = {
        "contract": supervisor.SUPERVISION,
        "root": str(root),
        "supervision_id": directory.name,
        "deployment_id": binding.deployment_id,
        "deployment_sha256": binding.deployment_seal,
        "host": native(21000, 20999),
        "launcher": native(20999, 20000),
        "host_wmi": None,
        "launcher_wmi": None,
        "nonce": "e" * 64,
        "created_at": control.now(),
        "ports": [19001, 19002, 19003, 19004],
    }
    seal = write(directory / "launch.json", value)
    write(
        root / "supervisor-active.json",
        {
            "contract": "monitor-supervisor-active/v1",
            "supervision_id": directory.name,
            "launch_sha256": seal,
        },
    )
    return directory, value, seal


def test_original_supervision_stop_reader_never_loads_current_profile(case, monkeypatch):
    directory, launch, seal = supervision_controls(case)
    monkeypatch.setattr(supervisor.deployment, "load", lambda *a, **k: pytest.fail("revision read"))
    monkeypatch.setattr(supervisor.profile, "load_profile", lambda *a, **k: pytest.fail("profile"))
    monkeypatch.setattr(supervisor.profile, "load_secret", lambda *a, **k: pytest.fail("secret"))
    observed = supervisor.read_supervision(case.root)
    assert observed[1] == directory and observed[3] == launch and observed[4] == seal
    assert observed[5].ports == [19001, 19002, 19003, 19004]


def test_desired_stopped_is_persistent_and_binds_original_command(case):
    assert supervisor.desired(case.binding) == "stopped"
    record = supervisor.set_desired(case.binding, "stopped")
    assert supervisor.desired(case.binding) == "stopped"
    saved, _ = control._read(
        case.root / "supervisor-control/commands" / (record["command_id"] + ".json")
    )
    assert saved == record


def test_running_request_for_another_revision_cannot_disrupt_active_supervisor(case):
    supervision_controls(case)
    other = SimpleNamespace(**vars(case.binding))
    other.deployment_id, other.deployment_seal = "f" * 32, "0" * 64
    with pytest.raises(REJECTED):
        supervisor.set_desired(other, "running")
    assert not (case.root / "supervisor-control/desired.json").exists()


def completed_supervision(case):
    directory, launch, launch_sha = supervision_controls(case)
    index, _ = control._read(case.root / "supervisor-active.json")
    write(case.root / "supervisor-last.json", index)
    (case.root / "supervisor-active.json").unlink()
    command = supervisor.set_desired(case.binding, "stopped")
    result = {
        "contract": "monitor-supervision-stopped/v1",
        "launch_sha256": launch_sha,
        "desired": "stopped",
        "host": launch["host"],
        "launcher": launch["launcher"],
        "recorded_at": control.now(),
    }
    result_sha = write(directory / "result.json", result)
    completed = {
        "contract": "monitor-supervision-completed/v1",
        "result_sha256": result_sha,
        "desired_command_id": command["command_id"],
        "host_exit_code": 0,
        "launcher_exit_code": 0,
        "handles_closed": True,
        "ports_released": True,
    }
    write(directory / "completed.json", completed)
    activation = case.root / "deployments" / case.binding.deployment_id / "activation.json"
    write(
        activation,
        {
            "contract": "monitor-deployment-activation-admission/v1",
            "deployment_id": case.binding.deployment_id,
            "deployment_sha256": case.binding.deployment_seal,
            "base_profile_sha256": case.binding.base_seal,
            "observed_at": control.now(),
            "original": {},
            "task_activation_performed": False,
        },
    )
    return directory, result, completed, activation


def test_explicit_resume_uses_complete_original_normal_stop_receipt(case):
    completed_supervision(case)
    supervisor._activation(case.binding)


@pytest.mark.parametrize(
    "change",
    [
        "boolean_exit",
        "launcher_exit",
        "ports",
        "command",
        "result_native",
        "result_extra",
        "activation_extra",
    ],
)
def test_bad_normal_receipt_cannot_authorize_new_generation(case, change):
    directory, result, completed, activation = completed_supervision(case)
    if change == "boolean_exit":
        completed["host_exit_code"] = False
    elif change == "launcher_exit":
        completed["launcher_exit_code"] = 3
    elif change == "ports":
        completed["ports_released"] = False
    elif change == "command":
        completed["desired_command_id"] = "f" * 32
    elif change == "activation_extra":
        value, _ = control._read(activation)
        replace(activation, {**value, "extra": True})
    else:
        if change == "result_native":
            result["host"]["created_at_ticks"] += 1
        else:
            result["extra"] = True
        replace(directory / "result.json", result)
        completed["result_sha256"] = hashlib.sha256(
            (directory / "result.json").read_bytes()
        ).hexdigest()
    replace(directory / "completed.json", completed)
    with pytest.raises(REJECTED):
        supervisor._activation(case.binding)


def legacy_summary(case):
    relay = {"provider": "tencent"}
    case.binding.base_document = {"relay": relay}
    case.binding.deployment_document = {"admission": {"kind": "live-base", "run_id": "2" * 32}}
    clock = control.now()
    value = {
        "contract": "monitor-relay-summary/v1",
        "run_id": "2" * 32,
        "config_sha256": supervisor.profile.digest(relay),
        "provider": "tencent",
        "attempts": 1,
        "successes": 1,
        "failures": 0,
        "last_attempt_at": clock,
        "last_received_at": clock,
        "last_success_at": clock,
        "last_error_code": None,
        "last_http_status": 200,
        "blocked": False,
        "retry_at": None,
        "failure_layers": [],
        "failure_category": None,
    }
    path = case.root / "runs" / ("2" * 32) / "relay/summary.json"
    write(path, value)
    return path, value


def test_legacy_summary_is_sealed_and_never_removes_first_epoch_wait(case):
    path, value = legacy_summary(case)
    result = supervisor.legacy_source_admission(case.binding)
    assert result["summary"] == value
    assert result["summary_sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert result["new_epoch_minimum_wait_seconds"] == 300


@pytest.mark.parametrize(
    "change",
    [
        "missing",
        "blocked",
        "denied",
        "http403",
        "retry",
        "run",
        "config",
        "provider",
        "counts",
        "bool_count",
        "zero_attempts",
        "future",
        "extra",
    ],
)
def test_legacy_source_restriction_or_bad_summary_blocks_rollout(case, change):
    path, value = legacy_summary(case)
    if change == "missing":
        path.unlink()
    else:
        if change == "blocked":
            value["blocked"] = True
        elif change == "denied":
            value["last_error_code"] = "SOURCE_DENIED"
        elif change == "http403":
            value["last_http_status"] = 403
        elif change == "retry":
            value["retry_at"] = "2099-01-01T00:00:00+00:00"
        elif change == "run":
            value["run_id"] = "f" * 32
        elif change == "config":
            value["config_sha256"] = "0" * 64
        elif change == "provider":
            value["provider"] = "efinance"
        elif change == "counts":
            value["successes"] = 2
        elif change == "bool_count":
            value["attempts"] = True
        elif change == "zero_attempts":
            value.update(attempts=0, successes=0, failures=0)
        elif change == "future":
            value["last_attempt_at"] = "2099-01-01T00:00:00+00:00"
        else:
            value["extra"] = True
        replace(path, value)
    with pytest.raises(REJECTED):
        supervisor.legacy_source_admission(case.binding)


def test_fresh_test_does_not_read_or_adopt_any_legacy_source_summary(case):
    case.binding.deployment_document = {"admission": {"kind": "fresh-test"}}
    assert supervisor.legacy_source_admission(case.binding) is None


def test_passive_observer_receives_60s_and_original_300s_cooldown(case, monkeypatch):
    from laicai.market import monitor_stability
    from laicai.market.intraday_time import COLLECTION_INTERVAL_SECONDS

    calls, stored = [], []
    cooldown = "2026-12-07T05:05:00.123456+00:00"
    result = {"status": "TEST passive observation only"}

    def observe(*args, **kwargs):
        calls.append((args, kwargs))
        return result

    monkeypatch.setattr(monitor_stability, "observe", observe)
    monkeypatch.setattr(supervisor, "atomic", lambda path, value: stored.append((path, value)))
    directory = case.root / "supervisions" / ("d" * 32)
    generation = directory / "generations" / ("1" * 32)
    supervisor.passive_observation(case.binding, directory, generation, cooldown)
    assert calls == [
        (
            (case.binding, directory.name, generation.name),
            {"interval_seconds": 60, "recovery_cooldown_until": cooldown},
        )
    ]
    assert stored == [(directory / "observer-status.json", result)]
    assert COLLECTION_INTERVAL_SECONDS == 300


def pair(identity):
    return {
        "contract": "monitor-wmi-pair/v1",
        "native": identity,
        "pid": identity["pid"],
        "parent_pid": identity["parent_pid"],
        "name": Path(identity["image"]).name,
        "creation_dmtf": "20261207110000.123456+480",
        "creation_utc_micro": "2026-12-07T03:00:00.123456+00:00",
    }


def protected(monkeypatch, identity):
    monkeypatch.setattr(
        host,
        "_observe_native",
        lambda *a: {
            "expected": identity,
            "state": "unconfirmed",
            "actual": None,
            "exit_code": None,
        },
    )
    monkeypatch.setattr(host, "_process_ids", lambda: {identity["pid"]})
    observed = {k: v for k, v in pair(identity).items() if k != "native"}
    observed.update(
        contract="monitor-wmi-observation/v1",
        creation_dmtf="20261207120000.123456+480",
        creation_utc_micro="2026-12-07T04:00:00.123456+00:00",
    )
    monkeypatch.setattr(supervisor, "read_wmi", lambda pid: observed)


@pytest.mark.parametrize("change", ["missing", "raw", "utc", "parent", "name", "extra"])
def test_bad_paired_wmi_cannot_turn_denied_into_reused(case, monkeypatch, change):
    identity = native(21000, 20999)
    protected(monkeypatch, identity)
    original = pair(identity)
    if change == "missing":
        del original["creation_dmtf"]
    elif change == "raw":
        original["creation_dmtf"] = "20261207110000.******+480"
    elif change == "utc":
        original["creation_utc_micro"] = "garbage"
    elif change == "parent":
        original["parent_pid"] += 1
    elif change == "name":
        original["name"] = "foreign.exe"
    else:
        original["extra"] = True
    with pytest.raises(REJECTED):
        supervisor.gone(identity, original)


def test_legacy_denied_without_pair_is_not_absence(case, monkeypatch):
    identity = native(21000, 20999)
    protected(monkeypatch, identity)
    with pytest.raises(REJECTED):
        supervisor.gone(identity)


def test_paired_wmi_compares_only_its_own_original_microsecond_clock(case, monkeypatch):
    identity = native(21000, 20999)
    protected(monkeypatch, identity)
    result = supervisor.gone(identity, pair(identity))
    assert result["state"] == "paired_wmi_reused"
    assert result["original_exit_code"] is None


def archive_controls(case):
    directory, _, supervision_sha = supervision_controls(case)
    generation = directory / "generations" / ("1" * 32)
    generation.mkdir(parents=True)
    run = case.root / "runs" / ("2" * 32)
    run.mkdir(parents=True)
    launcher, process = native(22000, 21000), native(22001, 22000)
    postgres, relay_launcher, relay_server = (
        native(22002, 22001),
        native(22003, 22001),
        native(22004, 22003),
    )
    relay = {
        "contract": "monitor-local-quote-relay-config/v2",
        "provider": "tencent",
        "port": 19004,
        "python": str(Path(sys.executable).absolute()),
        "script": str(case.root / "relay.py"),
        "script_sha256": "3" * 64,
        "environment_manifest": str(case.root / "manifest.json"),
        "environment_manifest_sha256": "4" * 64,
        "symbols": ["STOCK:SH.600519", "ETF:SH.510300"],
        "outbound_proxy": None,
    }
    relay_sha = supervisor.profile.digest(relay)
    launch = {
        "contract": host.LAUNCH_V3,
        "run_id": run.name,
        "root": str(case.root),
        "owner_sid": SID,
        "profile_sha256": "5" * 64,
        "created_at": control.now(),
        "nonce": "6" * 64,
        "host": process,
        "launcher": launcher,
        "ports": [19001, 19002, 19003, 19004],
        "relay_config_sha256": relay_sha,
        "deployment_id": case.binding.deployment_id,
        "deployment_sha256": case.binding.deployment_seal,
        "supervision_id": directory.name,
        "generation_id": generation.name,
    }
    launch_sha = write(run / "launch.json", launch)
    relay_ready_sha = write(
        run / "relay/ready.json",
        {
            "contract": host.RELAY_READY,
            "run_id": run.name,
            "nonce": launch["nonce"],
            "config_sha256": relay_sha,
            "pid": relay_server["pid"],
        },
    )
    write(
        run / "relay/config.json",
        {
            "contract": host.RELAY_LAUNCH,
            "run_id": run.name,
            "nonce": launch["nonce"],
            "host": process,
            "relay": relay,
            "config_sha256": relay_sha,
        },
    )
    ready = {
        "contract": host.READY_V2,
        "run_id": run.name,
        "launch_sha256": launch_sha,
        "host": process,
        "postgres": postgres,
        "relay": {
            "port": 19004,
            "config_sha256": relay_sha,
            "ready_sha256": relay_ready_sha,
            "server": relay_server,
            "launcher": relay_launcher,
        },
    }
    ready_sha = write(run / "ready.json", ready)
    active_sha = write(
        case.root / "active.json",
        {"contract": host.ACTIVE, "run_id": run.name, "launch_sha256": launch_sha},
    )
    (case.root / "running.lock").mkdir()
    ticket = {
        "run_id": run.name,
        "active_sha256": active_sha,
        "launch_sha256": launch_sha,
        "ready_sha256": ready_sha,
    }
    pid_raw = (
        f"{postgres['pid']}\n{case.binding.bootstrap['data_dir']}\n1796612400\n19003\n"
        "\n127.0.0.1\n0 0\nready\n"
    ).encode()
    (case.root / "data/postmaster.pid").write_bytes(pid_raw)
    write(
        generation / "launch.json",
        {
            "contract": supervisor.GENERATION,
            "generation_id": generation.name,
            "supervision_sha256": supervision_sha,
            "deployment_sha256": case.binding.deployment_seal,
            "launcher": launcher,
            "job_atomic": True,
            "created_at": control.now(),
        },
    )
    write(
        generation / "ready.json",
        {
            "contract": "monitor-generation-ready/v1",
            "deployment_sha256": case.binding.deployment_seal,
            "ticket": ticket,
            "wmi": {
                name: None
                for name in ("host", "host_launcher", "postgres", "relay_server", "relay_launcher")
            },
            "postmaster_sha256": hashlib.sha256(pid_raw).hexdigest(),
            "recorded_at": control.now(),
        },
    )
    return directory, generation


@pytest.mark.parametrize("change", ["contract", "job_atomic", "generation_id", "extra"])
def test_bad_generation_metadata_cannot_authorize_marker_archival(case, change):
    directory, generation = archive_controls(case)
    path = generation / "launch.json"
    record, _ = control._read(path)
    if change == "contract":
        record["contract"] = "foreign"
    elif change == "job_atomic":
        record["job_atomic"] = False
    elif change == "generation_id":
        record["generation_id"] = "f" * 32
    else:
        record["extra"] = True
    replace(path, record)
    with pytest.raises(REJECTED):
        supervisor.archive_generation(case.binding, directory, generation, reason="host_exited")
    assert (case.root / "active.json").exists() and (case.root / "running.lock").exists()


def test_different_postmaster_file_with_same_pid_cannot_be_archived(case):
    directory, generation = archive_controls(case)
    path = case.root / "data/postmaster.pid"
    raw = path.read_bytes()
    path.write_bytes(raw.replace(b"1796612400", b"1796629999"))
    with pytest.raises(REJECTED):
        supervisor.archive_generation(case.binding, directory, generation, reason="host_exited")
    assert (case.root / "active.json").exists() and path.exists()


def test_recovery_resumes_after_first_marker_move_without_rewriting_unknown(case, monkeypatch):
    directory, generation = archive_controls(case)
    original = supervisor._move_inside
    calls = []

    def interrupted(*args, **kwargs):
        original(*args, **kwargs)
        calls.append(True)
        if len(calls) == 1:
            raise RuntimeError("TEST interruption after first atomic move")

    monkeypatch.setattr(supervisor, "_move_inside", interrupted)
    with pytest.raises(RuntimeError):
        supervisor.archive_generation(case.binding, directory, generation, reason="host_exited")
    assert not (generation / "recovery/completed.json").exists()
    monkeypatch.setattr(supervisor, "_move_inside", original)
    supervisor.archive_generation(case.binding, directory, generation, reason="host_exited")
    assert not (case.root / "active.json").exists() and not (case.root / "running.lock").exists()
    assert (generation / "recovery/original-active.json").exists()
    completed, _ = control._read(generation / "recovery/completed.json")
    assert completed["original_run_outcome"] == "unknown"
    assert not (case.root / "runs" / ("2" * 32) / "completed.json").exists()


def test_bad_recovery_journal_cannot_move_arbitrary_store_data(case, monkeypatch):
    directory, generation = archive_controls(case)
    original = supervisor._move_inside

    def interrupted(*args, **kwargs):
        raise RuntimeError("TEST interruption before first move")

    monkeypatch.setattr(supervisor, "_move_inside", interrupted)
    with pytest.raises(RuntimeError):
        supervisor.archive_generation(case.binding, directory, generation, reason="host_exited")
    path = case.root / "data/TEST-immutable-fact"
    path.write_bytes(b"TEST must remain unchanged")
    journal = generation / "recovery/plan.json"
    plan, _ = control._read(journal)
    plan["moves"] = [
        {
            "source": str(path),
            "name": "arbitrary-data",
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "directory": False,
        }
    ]
    replace(journal, plan)
    monkeypatch.setattr(supervisor, "_move_inside", original)
    with pytest.raises(REJECTED):
        supervisor.archive_generation(case.binding, directory, generation, reason="host_exited")
    assert path.read_bytes() == b"TEST must remain unchanged"


@pytest.mark.parametrize("failure", ["wait_empty", "close_handles"])
def test_normal_stop_job_failure_cannot_become_supervisor_completed(case, monkeypatch, failure):
    state = SimpleNamespace(process=None, ready=False, sleeps=0)

    class HarnessStopped(BaseException):
        pass

    def bounded_observation(seconds):
        assert seconds == 0.2
        state.sleeps += 1
        if state.sleeps == 2:
            raise HarnessStopped("TEST observed two blocked iterations; no live resources")

    class Native:
        def __init__(self, pid):
            self.identity = native(pid, 1)
            self.cleanup_confirmed = False

        def __enter__(self):
            return self

        def __exit__(self, *_):
            self.cleanup_confirmed = True

    class Process:
        cleanup_confirmed = False

        def __init__(self, *args, **kwargs):
            self.identity, self.code = native(23000, os.getpid()), None
            state.process = self

        def poll(self):
            return self.code

        def wait(self, timeout):
            return self.code

        def wait_empty(self, timeout):
            if failure == "wait_empty":
                raise subprocess.TimeoutExpired("TEST normal owned Job", timeout)
            return True

        def close_handles(self):
            raise ValueError("TEST unknown handle close")

        def contain_abnormal(self, **kwargs):
            pytest.fail("Normal STOP cleanup failure must not authorize abnormal containment")

    def ready(*args):
        state.ready = True
        ticket = (case.root, case.root / "runs" / ("2" * 32), "0" * 64, {}, "1" * 64, {}, "2" * 64)
        return ticket, {}

    def stopped(root):
        state.process.code = 0
        return {"contract": "TEST original normal STOP completed"}

    monkeypatch.setattr(supervisor.deployment, "load", lambda *a, **k: case.binding)
    monkeypatch.setattr(supervisor, "_activation", lambda *a: None)
    monkeypatch.setattr(control, "NativeProcess", Native)
    monkeypatch.setattr(supervisor, "_paired", lambda identity: None)
    monkeypatch.setattr(supervisor, "JobProcess", Process)
    monkeypatch.setattr(supervisor, "_record_ready", ready)
    monkeypatch.setattr(supervisor, "_fault", lambda *a: None)
    monkeypatch.setattr(supervisor, "desired", lambda b: "stopped" if state.ready else "running")
    monkeypatch.setattr(host, "stop", stopped)
    monkeypatch.setattr(supervisor.time, "sleep", bounded_observation)
    with pytest.raises(HarnessStopped):
        supervisor.supervise(case.root, case.binding.deployment_id)
    assert state.sleeps == 2
    assert not list((case.root / "supervisions").glob("*/result.json"))


@pytest.mark.parametrize(
    "failure", ["generation_launch", "desired", "blocked_write", "constructor"]
)
def test_controlled_exception_keeps_original_live_job_and_lease(case, monkeypatch, failure):
    state = SimpleNamespace(process=None, observations=0, lease_held=False)

    class HarnessStopped(BaseException):
        pass

    class Lease:
        def __init__(self, path):
            self.path = path

        def __enter__(self):
            state.lease_held = True
            return self

        def __exit__(self, *_):
            state.lease_held = False

    class Native:
        def __init__(self, pid):
            self.identity, self.cleanup_confirmed = native(pid, 1), False

        def __enter__(self):
            return self

        def __exit__(self, *_):
            self.cleanup_confirmed = True

    class Process:
        cleanup_confirmed = False

        def __init__(self, *args, **kwargs):
            self.identity = native(23000, os.getpid())
            state.process = self

        def poll(self):
            return None

        def contain_abnormal(self, **kwargs):
            pytest.fail("A live original primary must not be contained")

        def close_handles(self):
            pytest.fail("A live Job must not be closed")

    def create(*args, **kwargs):
        process = Process()
        if failure == "constructor":
            error = ValueError("TEST post-creation metadata error")
            error.monitor_windows_process = process
            raise error
        return process

    def desired(binding):
        if state.process is not None and failure == "desired":
            raise ValueError("TEST unknown desired pointer")
        return "running"

    def output(path, value):
        if state.process is not None:
            if failure == "generation_launch" and path.name == "launch.json":
                raise OSError("TEST generation metadata write unavailable")
            if failure == "blocked_write" and path.name == "blocked.json":
                raise OSError("TEST diagnostic write unavailable")
        return write(path, value)

    def ready(*args):
        if failure == "desired":
            return (
                case.root,
                case.root / "runs" / ("2" * 32),
                "0" * 64,
                {},
                "1" * 64,
                {},
                "2" * 64,
            ), {}
        raise ValueError("TEST readiness unavailable; not process death")

    def observe(*args):
        assert state.lease_held is True and state.process.poll() is None
        state.observations += 1
        if state.observations == 2:
            raise HarnessStopped("TEST two retained-live observations; no native handles exist")

    monkeypatch.setattr(supervisor.deployment, "load", lambda *a, **k: case.binding)
    monkeypatch.setattr(supervisor, "_activation", lambda *a: None)
    monkeypatch.setattr(supervisor, "StoreLease", Lease)
    monkeypatch.setattr(control, "NativeProcess", Native)
    monkeypatch.setattr(control, "_write", output)
    monkeypatch.setattr(supervisor, "_paired", lambda identity: None)
    monkeypatch.setattr(supervisor, "JobProcess", create)
    monkeypatch.setattr(supervisor, "_record_ready", ready)
    monkeypatch.setattr(supervisor, "desired", desired)
    monkeypatch.setattr(supervisor.time, "sleep", observe)
    with pytest.raises(HarnessStopped):
        supervisor.supervise(case.root, case.binding.deployment_id)
    assert state.observations == 2
    assert not list((case.root / "supervisions").glob("*/result.json"))
