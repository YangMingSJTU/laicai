"""Mock-only API lifecycle checks; no API, sockets, DB, threads or child process."""

import copy
import io
import json
import subprocess
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import current_api_monitor_process as support
import pytest
from process_database_support import ProcessDatabaseLease, RedactedEnvironment
from pydantic import SecretStr

from laicai.platform.config import Settings
from laicai.platform.incident_monitor_state import MonitorRuntime

NAME = "laicai_test_process_" + "a" * 32
PRIVATE = "mock-private-api-secret-not-for-diagnostics"


@pytest.fixture(autouse=True)
def no_resources(monkeypatch):
    monkeypatch.setattr(support.subprocess, "Popen", Mock(side_effect=AssertionError("Popen")))
    monkeypatch.setattr(support.socket, "socket", Mock(side_effect=AssertionError("socket")))


@pytest.fixture
def opted(monkeypatch):
    for flag in support.FLAGS:
        monkeypatch.setenv(flag, "1")


@pytest.fixture
def lease():
    settings = Settings(
        database_url=SecretStr(f"postgresql+psycopg://laicai:{PRIVATE}@127.0.0.1:15432/{NAME}"),
        static_dir=None,
        **dict.fromkeys(support.SETTING_GATES, False),
    )
    environment = RedactedEnvironment(
        LAICAI_DATABASE_URL=settings.require_database_url(),
        LAICAI_TEST_DATABASE_URL=settings.require_database_url(),
        **dict.fromkeys((*support.EXTERNAL_GATES, "LAICAI_INCIDENT_MONITOR_ENABLED"), "0"),
    )
    return ProcessDatabaseLease(NAME, settings, environment)


@pytest.fixture
def manifest(tmp_path):
    value = {
        "contract": support.CONTRACT,
        "identity": {
            "database": NAME,
            "oid": 123,
            "owner": "laicai",
            "marker": "laicai-process-smoke-owner:" + "b" * 32,
            "schema_revision": support.HEAD,
            "table_count": 72,
            "trigger_count": 112,
            "trigger_hash": "c" * 64,
        },
        "api_id": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
        "stop_nonce": "d" * 64,
        "startup_catalog": {"mock": "shape-only-not-real-PG"},
        "static_catalog": {"index.html": "e" * 64},
        "created_at": (datetime.now(UTC) - timedelta(seconds=2)).isoformat(),
    }
    path = tmp_path / "api-manifest.json"

    def save(raw=None):
        path.write_bytes(support.json_bytes(value) if raw is None else raw)
        return support.digest_bytes(path.read_bytes())

    save()
    return SimpleNamespace(path=path, value=value, save=save)


@pytest.fixture
def interpreter(monkeypatch, tmp_path):
    root = tmp_path / "backend"
    prefix = root / ".venv"
    packages = prefix / (
        "Lib/site-packages" if support.sys.platform == "win32" else "lib/python3.12/site-packages"
    )
    packages.mkdir(parents=True)
    for part in ("src", "tests"):
        (root / part).mkdir()
    base_root = tmp_path / "base"
    base_root.mkdir()
    base = base_root / "python.exe"
    base.write_bytes(b"not executable")
    executable = prefix / "python.exe"
    executable.write_bytes(b"not executable")
    monkeypatch.setattr(support, "BACKEND_ROOT", root)
    for key, value in {
        "prefix": prefix,
        "base_prefix": base_root,
        "executable": executable,
        "_base_executable": base,
    }.items():
        monkeypatch.setattr(support.sys, key, str(value))
    monkeypatch.setattr(support.sysconfig, "get_path", lambda _: str(packages))
    return SimpleNamespace(base=base, packages=packages, root=root)


def stopped_checkpoint(manifest, manifest_hash, pid, stop_hash):
    runtime = MonitorRuntime(object(), enabled=True)
    runtime.stopped()
    requested = datetime.now(UTC)
    returned = datetime.now(UTC)
    monitor = runtime.read(scope="fixture", database="1" * 64)
    return {
        "contract": "current-api-monitor-shutdown/v1",
        "api_id": manifest["api_id"],
        "pid": pid,
        "manifest_sha256": manifest_hash,
        "stop_nonce": manifest["stop_nonce"],
        "stop_sha256": stop_hash,
        "stop_requested_at": requested.isoformat(),
        "serve_returned_at": returned.isoformat(),
        "recorded_at": datetime.now(UTC).isoformat(),
        "server_started": True,
        "force_exit": False,
        "lifespan": dict.fromkeys(("startup_failed", "shutdown_failed", "error_occurred"), False),
        "monitor": monitor.model_dump(mode="json"),
    }


@pytest.fixture
def child(monkeypatch, opted, manifest, interpreter):
    handle = SimpleNamespace(pid=24680, returncode=None, stdout=io.BytesIO(b"safe static event\n"))
    handle.poll = Mock(side_effect=lambda: handle.returncode)

    def wait(*, timeout):
        assert 0 <= timeout <= support.GRACEFUL_SECONDS
        stop = manifest.path.with_name("STOP")
        if handle.returncode is None:
            assert stop.is_file()
            digest = support.digest_bytes(manifest.path.read_bytes())
            value = stopped_checkpoint(
                manifest.value, digest, handle.pid, support.digest_bytes(stop.read_bytes())
            )
            manifest.path.with_name("shutdown-checkpoint.json").write_bytes(
                support.json_bytes(value)
            )
            handle.returncode = 0
        return handle.returncode

    handle.wait = Mock(side_effect=wait)
    handle.terminate = Mock(side_effect=lambda: setattr(handle, "returncode", -15))
    handle.kill = Mock(side_effect=lambda: setattr(handle, "returncode", -9))
    popen = Mock(return_value=handle)
    monkeypatch.setattr(support.subprocess, "Popen", popen)
    probe = MagicMock()
    probe.__enter__.return_value = probe
    monkeypatch.setattr(support.socket, "socket", Mock(return_value=probe))
    threads = []

    class Thread:
        def __init__(self, *, target, daemon):
            self.target, self.daemon, self.alive, self.started = target, daemon, False, False
            self.join = Mock()
            threads.append(self)

        def start(self):
            self.started = True
            if self.target.__name__ == "_read_log":
                self.target()

        def is_alive(self):
            return self.alive

    monkeypatch.setattr(support.threading, "Thread", Thread)
    return SimpleNamespace(process=handle, popen=popen, probe=probe, threads=threads)


@pytest.mark.parametrize("flag", support.FLAGS)
def test_opt_in_before_any_resource(monkeypatch, lease, manifest, flag):
    for key in support.FLAGS:
        monkeypatch.setenv(key, "1")
    monkeypatch.delenv(flag)
    with pytest.raises(support.ApiProcessError, match="OPT_IN_REQUIRED"):
        with support.owned_api(lease, manifest.path):
            pytest.fail("entered")
    support.subprocess.Popen.assert_not_called()
    support.socket.socket.assert_not_called()


def test_manifest_and_environment_are_closed(opted, lease, manifest):
    value, digest = support.load_manifest(manifest.path, database=NAME)
    assert value == manifest.value
    environment = support.checked_child_environment(lease, manifest.path)
    assert environment[support.MANIFEST_HASH] == digest
    assert all(environment[key] == "0" for key in support.EXTERNAL_GATES)
    assert environment["LAICAI_INCIDENT_MONITOR_ENABLED"] == "1"
    assert set(environment) == set(support.EXTERNAL_GATES) | set(support.FLAGS) | {
        "LAICAI_DATABASE_URL",
        "LAICAI_TEST_DATABASE_URL",
        "LAICAI_INCIDENT_MONITOR_ENABLED",
        "LAICAI_STOCK_DISTRIBUTION_QUERIES_ENABLED",
        "LAICAI_DB_CONNECT_TIMEOUT",
        "PYTHONUNBUFFERED",
        "PYTHONIOENCODING",
        support.MANIFEST_HASH,
    }
    assert PRIVATE not in repr(environment)


@pytest.mark.parametrize(
    "key,value",
    [
        ("contract", "current-worker-ui/v1"),
        ("api_id", "not-uuid"),
        ("stop_nonce", "x" * 64),
        ("created_at", "2026-01-01T00:00:00"),
        ("startup_catalog", []),
        ("static_catalog", {}),
        ("static_catalog", {"../index.html": "f" * 64}),
        ("static_catalog", {"index.html": "f" * 63}),
    ],
)
def test_bad_manifest_envelope(manifest, key, value):
    manifest.value[key] = value
    manifest.save()
    with pytest.raises(support.ApiProcessError, match="MANIFEST_INVALID"):
        support.load_manifest(manifest.path)


@pytest.mark.parametrize(
    "key,value",
    [
        ("database", "laicai_local_20261020"),
        ("oid", True),
        ("oid", 0),
        ("owner", "other"),
        ("marker", "unowned"),
        ("schema_revision", "0034_stock_distribution_queries"),
        ("table_count", 59),
        ("trigger_count", True),
        ("trigger_count", 86),
        ("trigger_hash", "x"),
    ],
)
def test_identity_rejects_old_or_unowned(manifest, key, value):
    manifest.value["identity"][key] = value
    manifest.save()
    with pytest.raises(support.ApiProcessError, match="MANIFEST_INVALID"):
        support.load_manifest(manifest.path)


@pytest.mark.parametrize(
    "raw", [b'{"contract":1,"contract":2}', b'{"x":NaN}', b"[]", b"\xff", b"{"]
)
def test_strict_manifest_json(manifest, raw):
    manifest.save(raw)
    with pytest.raises(support.ApiProcessError, match="MANIFEST_INVALID"):
        support.load_manifest(manifest.path)


def test_manifest_closed_keys_hash_and_bounds(manifest, monkeypatch):
    manifest.value["port"] = 8000
    manifest.save()
    with pytest.raises(support.ApiProcessError):
        support.load_manifest(manifest.path)
    del manifest.value["port"]
    manifest.save()
    with pytest.raises(support.ApiProcessError):
        support.load_manifest(manifest.path, expected_hash="0" * 64)
    monkeypatch.setattr(support, "MAX_MANIFEST_BYTES", 10)
    with pytest.raises(support.ApiProcessError):
        support.load_manifest(manifest.path)


@pytest.mark.parametrize(
    "key", ["HTTPS_PROXY", "PGSERVICE", "PYTHONPATH", "PYTHONHOME", "LAICAI_STATIC_DIR"]
)
def test_unsafe_inherited_environment_rejected(opted, lease, manifest, key):
    lease.environment[key] = PRIVATE
    with pytest.raises(support.ApiProcessError, match="ENVIRONMENT_INVALID") as error:
        support.checked_child_environment(lease, manifest.path)
    assert PRIVATE not in str(error.value) and error.value.__context__ is None


@pytest.mark.parametrize("key", (*support.EXTERNAL_GATES, "LAICAI_INCIDENT_MONITOR_ENABLED"))
def test_existing_enablement_not_adopted(opted, lease, manifest, key):
    lease.environment[key] = "1"
    with pytest.raises(support.ApiProcessError, match="ENVIRONMENT_INVALID"):
        support.checked_child_environment(lease, manifest.path)


def test_exact_lease_class_and_database_binding(opted, lease, manifest):
    fake = SimpleNamespace(**vars(lease))
    with pytest.raises(support.ApiProcessError, match="ENVIRONMENT_INVALID"):
        support.checked_child_environment(fake, manifest.path)
    other = replace(
        lease, settings=lease.settings.model_copy(update={"incident_monitor_enabled": True})
    )
    with pytest.raises(support.ApiProcessError, match="ENVIRONMENT_INVALID"):
        support.checked_child_environment(other, manifest.path)
    lease.environment["LAICAI_DATABASE_URL"] += "?sslmode=require"
    with pytest.raises(support.ApiProcessError, match="ENVIRONMENT_INVALID"):
        support.checked_child_environment(lease, manifest.path)


def test_fixed_base_interpreter_and_literal_module(manifest, interpreter):
    command = support.direct_python_command(manifest.path)
    assert command[:7] == [str(interpreter.base), "-I", "-S", "-X", "utf8", "-c", support.BOOTSTRAP]
    assert command[7:] == [
        str(interpreter.packages),
        str(interpreter.root / "src"),
        str(interpreter.root / "tests"),
        str(manifest.path),
    ]
    assert "runpy.run_module('current_api_monitor_child'" in support.BOOTSTRAP
    assert "--manifest" in support.BOOTSTRAP
    assert "current_worker_ui_preview" not in support.BOOTSTRAP


@pytest.mark.parametrize("timeout", [0, -1, True, 301, float("nan"), float("inf"), "300"])
def test_bad_timeouts_precede_launch(opted, lease, manifest, timeout):
    with pytest.raises(support.ApiProcessError, match="TIMEOUT_INVALID"):
        with support.owned_api(lease, manifest.path, timeout=timeout):
            pass
    support.subprocess.Popen.assert_not_called()


def test_success_requires_actual_stop_wait_checkpoint_port_and_join(lease, manifest, child):
    with support.owned_api(lease, manifest.path) as api:
        assert api.pid == child.process.pid
        assert PRIVATE not in repr(api)
        assert api.shutdown_checkpoint is None
        api.check()
    assert api.shutdown_checkpoint["monitor"]["state"] == "stopped"
    assert support.strict_json(manifest.path.with_name("STOP").read_bytes())["pid"] == api.pid
    assert child.process.wait.call_args.kwargs["timeout"] <= 20
    child.process.terminate.assert_not_called()
    child.process.kill.assert_not_called()
    assert child.probe.bind.call_args_list[0].args == ((support.HOST, 8044),)
    assert child.probe.bind.call_count == 2
    assert all(thread.join.call_count == 1 for thread in child.threads)
    first = api.shutdown_checkpoint
    first["pid"] = 1
    assert api.shutdown_checkpoint["pid"] == child.process.pid
    api.stop()
    assert child.process.wait.call_count == 1
    kwargs = child.popen.call_args.kwargs
    assert kwargs["stdin"] == subprocess.DEVNULL and kwargs["stderr"] == subprocess.STDOUT
    assert kwargs["env"]["LAICAI_INCIDENT_MONITOR_ENABLED"] == "1"


def test_body_failure_redacted_after_graceful_cleanup(lease, manifest, child):
    with pytest.raises(support.ApiProcessError, match="BODY_FAILED") as error:
        with support.owned_api(lease, manifest.path):
            raise RuntimeError(PRIVATE)
    assert PRIVATE not in str(error.value) and error.value.__context__ is None
    assert manifest.path.with_name("shutdown-checkpoint.json").is_file()


@pytest.mark.parametrize("name", ["STOP", "STOP.pending", "shutdown-checkpoint.json", "api.log"])
def test_preexisting_output_rejected(opted, lease, manifest, name):
    manifest.path.with_name(name).write_bytes(b"old proof")
    with pytest.raises(support.ApiProcessError, match="PATH_INVALID"):
        with support.owned_api(lease, manifest.path):
            pass
    support.subprocess.Popen.assert_not_called()


def test_busy_port_never_adopted(lease, manifest, child):
    child.probe.bind.side_effect = OSError(PRIVATE)
    with pytest.raises(support.ApiProcessError, match="PORT_NOT_FREE") as error:
        with support.owned_api(lease, manifest.path):
            pass
    assert PRIVATE not in str(error.value)
    child.popen.assert_not_called()
    child.process.terminate.assert_not_called()


@pytest.mark.parametrize("confirmed", [True, False])
def test_graceful_timeout_emergency_is_never_success(lease, manifest, child, confirmed):
    calls = []

    def wait(*, timeout):
        calls.append(timeout)
        if len(calls) == 1 or not confirmed:
            raise subprocess.TimeoutExpired(PRIVATE, 20)
        return -15

    child.process.wait.side_effect = wait
    child.process.poll.return_value = None
    child.process.poll.side_effect = None
    code = "GRACEFUL_UNCONFIRMED" if confirmed else "EXIT_UNCONFIRMED"
    with pytest.raises(support.ApiProcessError, match=code) as error:
        with support.owned_api(lease, manifest.path):
            pass
    assert PRIVATE not in str(error.value)
    assert child.process.terminate.call_count == 1
    assert all(0 <= value <= 5 for value in calls[1:])


def test_early_exit_or_emergency_cannot_mint_stop_checkpoint(lease, manifest, child):
    with pytest.raises(support.ApiProcessError, match="GRACEFUL_UNCONFIRMED"):
        with support.owned_api(lease, manifest.path):
            child.process.returncode = 0
    assert not manifest.path.with_name("STOP").exists()


def test_unknown_poll_failure_is_preserved(lease, manifest, child):
    child.process.poll.side_effect = RuntimeError(PRIVATE)
    with pytest.raises(support.ApiProcessError, match="EXIT_UNCONFIRMED") as error:
        with support.owned_api(lease, manifest.path):
            pass
    assert error.value.__context__ is None and PRIVATE not in str(error.value)


def test_missing_checkpoint_and_unjoined_reader_retain_database(lease, manifest, child):
    original = child.process.wait.side_effect

    def wait(**kwargs):
        result = original(**kwargs)
        manifest.path.with_name("shutdown-checkpoint.json").unlink(missing_ok=True)
        return result

    child.process.wait.side_effect = wait
    with pytest.raises(support.ApiProcessError, match="GRACEFUL_UNCONFIRMED"):
        with support.owned_api(lease, manifest.path):
            pass


@pytest.mark.parametrize(
    "key,value",
    [
        ("pid", True),
        ("api_id", "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"),
        ("manifest_sha256", "0" * 64),
        ("stop_nonce", "0" * 64),
        ("stop_sha256", "0" * 64),
        ("server_started", 1),
        ("force_exit", 0),
        ("lifespan", {"startup_failed": False}),
    ],
)
def test_checkpoint_closed_anchors(manifest, key, value):
    digest = manifest.save()
    checkpoint = stopped_checkpoint(manifest.value, digest, 123, "a" * 64)
    checkpoint[key] = value
    path = manifest.path.with_name("shutdown-checkpoint.json")
    path.write_bytes(support.json_bytes(checkpoint))
    with pytest.raises(support.ApiProcessError, match="CHECKPOINT_INVALID"):
        support.validate_checkpoint(path, manifest.value, digest, 123, "a" * 64)


def test_checkpoint_rejects_unstopped_runtime_and_future_clock(manifest):
    digest = manifest.save()
    checkpoint = stopped_checkpoint(manifest.value, digest, 123, "a" * 64)
    path = manifest.path.with_name("shutdown-checkpoint.json")
    for mutation in (
        lambda doc: doc["monitor"].update(state="starting"),
        lambda doc: doc.update(recorded_at=(datetime.now(UTC) + timedelta(days=1)).isoformat()),
    ):
        value = copy.deepcopy(checkpoint)
        mutation(value)
        path.write_bytes(json.dumps(value).encode())
        with pytest.raises(support.ApiProcessError, match="CHECKPOINT_INVALID"):
            support.validate_checkpoint(path, manifest.value, digest, 123, "a" * 64)


def test_log_cap_and_reader_failure_are_static(lease, manifest, child, monkeypatch):
    monkeypatch.setattr(support, "MAX_LOG_BYTES", 4)
    with pytest.raises(support.ApiProcessError):
        with support.owned_api(lease, manifest.path):
            pass
    assert manifest.path.with_name("api.log").stat().st_size == 4


def test_exit_unconfirmed_is_a_preservation_code():
    assert support.PRESERVE_ERRORS == {
        "CURRENT_API_MONITOR_EXIT_UNCONFIRMED",
        "CURRENT_API_MONITOR_GRACEFUL_UNCONFIRMED",
    }
    assert support.ApiProcessError(PRIVATE).code == "CURRENT_API_MONITOR_BODY_FAILED"


def test_stop_is_published_from_complete_pending_bytes(manifest, monkeypatch):
    path = manifest.path.with_name("STOP")
    value = support.control_value(manifest.value, manifest.save(), 123)
    original_rename = support.os.rename
    calls = []

    def rename(source, target):
        assert source.name == "STOP.pending" and target == path
        assert source.read_bytes() == support.json_bytes(value)
        assert not target.exists()
        calls.append((source, target))
        return original_rename(source, target)

    monkeypatch.setattr(support.os, "rename", rename)
    result = support.publish_stop(path, value)
    assert result == support.digest_bytes(path.read_bytes())
    assert not path.with_name("STOP.pending").exists()
    assert len(calls) == (1 if support.sys.platform == "win32" else 0)
    with pytest.raises(ValueError):
        support.publish_stop(path, value)
    assert path.read_bytes() == support.json_bytes(value)


def test_partial_or_failed_stop_publication_is_not_graceful(lease, manifest, child, monkeypatch):
    monkeypatch.setattr(support.os, "rename", Mock(side_effect=OSError(PRIVATE)))
    if support.sys.platform != "win32":
        monkeypatch.setattr(support, "publish_stop", Mock(side_effect=OSError(PRIVATE)))
    with pytest.raises(support.ApiProcessError, match="GRACEFUL_UNCONFIRMED"):
        with support.owned_api(lease, manifest.path):
            pass
    assert not manifest.path.with_name("shutdown-checkpoint.json").exists()


def test_unjoined_thread_is_exit_unknown_even_with_valid_checkpoint(lease, manifest, child):
    with pytest.raises(support.ApiProcessError, match="EXIT_UNCONFIRMED"):
        with support.owned_api(lease, manifest.path):
            child.threads[0].alive = True


def test_check_timeout_watchdog_fault_cannot_later_be_graceful(lease, manifest, child, monkeypatch):
    with pytest.raises(support.ApiProcessError, match="GRACEFUL_UNCONFIRMED"):
        with support.owned_api(lease, manifest.path) as api:
            api._deadline = 0
            monkeypatch.setattr(api._wake, "wait", lambda _: False)
            api._watch()
    child.process.terminate.assert_called_once()
    assert not manifest.path.with_name("STOP").exists()


def test_log_reader_exception_closes_both_handles_and_is_static(lease, manifest, child):
    child.process.stdout = Mock()
    child.process.stdout.read1.side_effect = RuntimeError(PRIVATE)
    with pytest.raises(support.ApiProcessError, match="GRACEFUL_UNCONFIRMED") as error:
        with support.owned_api(lease, manifest.path):
            pass
    assert PRIVATE not in str(error.value)
    child.process.stdout.close.assert_called_once()


def test_emergency_reap_wait_is_bounded_when_kill_fails(child):
    child.process.poll.side_effect = None
    child.process.poll.return_value = None
    child.process.terminate.side_effect = OSError(PRIVATE)
    child.process.kill.side_effect = OSError(PRIVATE)
    assert support._emergency_reap(child.process) is False
    child.process.wait.assert_not_called()


def test_manifest_hardlink_is_rejected(manifest):
    duplicate = manifest.path.with_name("hardlink.json")
    support.os.link(manifest.path, duplicate)
    with pytest.raises(support.ApiProcessError, match="MANIFEST_INVALID"):
        support.load_manifest(manifest.path)


def test_manifest_wrong_leaf_and_relative_paths_are_rejected(manifest):
    for path in (Path("api-manifest.json"), manifest.path.with_name("other.json")):
        with pytest.raises(support.ApiProcessError, match="MANIFEST_INVALID"):
            support.load_manifest(path)


def test_checkpoint_error_flags_and_unknown_fields(manifest):
    digest = manifest.save()
    path = manifest.path.with_name("shutdown-checkpoint.json")
    original = stopped_checkpoint(manifest.value, digest, 123, "a" * 64)
    for mutation in (
        lambda value: value.update(extra="untrusted"),
        lambda value: value["lifespan"].update(shutdown_failed=True),
        lambda value: value["lifespan"].update(startup_failed=0),
        lambda value: value["monitor"].update(enabled=1),
    ):
        value = copy.deepcopy(original)
        mutation(value)
        path.write_bytes(support.json_bytes(value))
        with pytest.raises(support.ApiProcessError, match="CHECKPOINT_INVALID"):
            support.validate_checkpoint(path, manifest.value, digest, 123, "a" * 64)
