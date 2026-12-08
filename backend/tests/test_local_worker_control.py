"""Independent Worker protocol and real async/thread drain, without PG/process IO."""

import asyncio
import copy
import json
import sys
import threading
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from safe_logging_support import safe_logs as _safe_logs
from test_worker_presence import setup as _presence_setup
from test_worker_safety import runtime as _runtime

from laicai import worker
from laicai import worker_control as cli
from laicai.platform import config, health, runtime_identity, safe_logging
from laicai.platform import worker_control as control
from laicai.platform.worker_guard import WorkerRejected
from laicai.platform.worker_presence import WorkerPresence

presence_setup = _presence_setup
runtime = _runtime
safe_logs = _safe_logs


@pytest.fixture
def protocol(tmp_path, monkeypatch):
    root = tmp_path / "worker-private"
    root.mkdir()
    monkeypatch.setattr(control, "_root", lambda **_kw: root)

    def private(path, *, create=False):
        if create:
            path.mkdir()
        return path

    monkeypatch.setattr(control.leaf, "_private", private)

    def write(path, value):
        body = control.encode(value)
        with path.open("xb") as stream:
            stream.write(body)
        return control.leaf._sha(body)

    monkeypatch.setattr(control.leaf, "_write", write)
    settings = SimpleNamespace(
        require_database_url=lambda: (
            "postgresql+psycopg://laicai:unit@127.0.0.1:15432/laicai_test_worker"
        )
    )
    monkeypatch.setattr(config, "Settings", lambda: settings)
    monkeypatch.setattr(runtime_identity, "source_fingerprint", lambda: "a" * 64)
    monkeypatch.setattr(runtime_identity, "database_target_fingerprint", lambda _s: "b" * 64)
    prepared = control.prepare(research_only=True)
    path = Path(prepared["control_directory"])
    actor = control.WorkerControl(path, settings, research_only=True)
    identities = {
        500: {
            "pid": 500,
            "created_at_ticks": 101,
            "parent_pid": 400,
            "image": str(Path(sys._base_executable).absolute()),
        },
        400: {
            "pid": 400,
            "created_at_ticks": 100,
            "parent_pid": 300,
            "image": str(control.REPO / "backend/.venv/Scripts/python.exe"),
        },
    }
    env = SimpleNamespace(
        path=path,
        prepared=prepared,
        actor=actor,
        codes={500: 259, 400: 259},
        on_wait=lambda: None,
        handles=[],
        identities=identities,
    )

    class Native:
        def __init__(self, pid):
            self.pid = pid
            self.identity = copy.deepcopy(identities[pid])
            self.closed = False
            env.handles.append(self)

        def exit_code(self):
            return env.codes[self.pid]

        def wait(self, _deadline):
            env.on_wait()
            control.require(self.exit_code() != 259)
            return self.exit_code()

        def __enter__(self):
            return self

        def __exit__(self, *_):
            self.closed = True

    monkeypatch.setattr(control.leaf, "NativeProcess", Native)
    presence = SimpleNamespace(
        instance_id=str(uuid4()),
        database="laicai_test_worker",
        backend_pid=222,
        assert_owned=lambda: None,
    )
    consumer = SimpleNamespace(
        worker_id=1,
        shutdown_graceful_timeout=None,
        _running_jobs={},
        queues=["platform", "research"],
        concurrency=1,
        wait=True,
    )
    consumer.stop = lambda: None
    with monkeypatch.context() as patch:
        patch.setattr(control.os, "getpid", lambda: 500)
        actor.publish_ready(presence, consumer)
    env.presence, env.consumer = presence, consumer

    def finish():
        if env.codes[500] == 0:
            return
        assert actor.poll()
        actor.request_stop(consumer)
        consumer.worker_id = None
        actor.consumer_returned(consumer)
        actor.finish(control.CLEANUP.copy())
        env.codes = {500: 0, 400: 0}

    env.finish = finish
    return env


def test_independent_worker_ready_and_original_stop_do_not_use_api_or_current_config(
    protocol, monkeypatch
):
    ready = control.ready(protocol.path)
    assert ready["identity"]["contract"] == "local-worker-identity/v1"
    assert ready["presence"]["instance_id"] == ready["identity"]["worker_instance_id"]
    monkeypatch.setattr(config, "Settings", lambda: pytest.fail("current settings on stop"))
    monkeypatch.setattr(
        runtime_identity, "source_fingerprint", lambda: pytest.fail("current source on stop")
    )
    protocol.on_wait = protocol.finish
    result = control.stop(directory=protocol.path)
    assert result["worker_exit_code"] == result["launcher_exit_code"] == 0
    assert control.stop(directory=protocol.path) == result
    assert all(handle.closed for handle in protocol.handles)


@pytest.mark.parametrize("kind", ["source", "target", "head"])
def test_startup_ready_rechecks_current_identity_but_stop_uses_original_ticket(
    protocol, monkeypatch, kind
):
    if kind == "source":
        monkeypatch.setattr(runtime_identity, "source_fingerprint", lambda: "c" * 64)
    elif kind == "target":
        monkeypatch.setattr(runtime_identity, "database_target_fingerprint", lambda _s: "c" * 64)
    else:
        monkeypatch.setattr(health, "SCHEMA_REVISION", "future_revision")
    with pytest.raises(control.leaf.ControlError):
        control.ready(protocol.path)
    protocol.on_wait = protocol.finish
    assert control.stop(directory=protocol.path)["worker_exit_code"] == 0


def test_same_target_different_mode_cannot_double_prepare(protocol):
    with pytest.raises(control.leaf.ControlError):
        control.prepare(research_only=False)


def test_timeout_is_unknown_then_same_stop_can_be_waited_without_replacement(protocol):
    with pytest.raises(control.leaf.ControlError):
        control.stop(directory=protocol.path, timeout=0.25)
    original = (protocol.path / "STOP").read_bytes()
    assert not (protocol.path / "completed.json").exists()
    assert protocol.codes == {500: 259, 400: 259}
    protocol.on_wait = protocol.finish
    control.stop(directory=protocol.path)
    assert (protocol.path / "STOP").read_bytes() == original


@pytest.mark.parametrize("field", ["nonce", "worker_instance_id", "consumer_id", "extra"])
def test_wrong_stale_or_api_control_has_no_stop_authority(protocol, field):
    with pytest.raises(control.leaf.ControlError):
        control.stop(directory=protocol.path, timeout=0.25)
    path = protocol.path / "STOP"
    value = json.loads(path.read_bytes())
    value[field] = "wrong"
    path.write_bytes(control.encode(value))
    assert protocol.actor.poll() is False and protocol.actor.stop_calls == 0
    with pytest.raises(control.leaf.ControlError):
        control.stop(directory=protocol.path)


def test_presence_strict_release_physically_closes_original_session(presence_setup):
    presence = WorkerPresence(presence_setup.engine).__enter__()
    presence.close_confirmed()
    assert presence.release_confirmed is True
    assert (
        presence_setup.driver.closed
        and presence_setup.raw.invalidated
        and presence_setup.raw.closed
    )


@pytest.mark.parametrize("kind", ["unlock", "driver", "raw"])
def test_presence_cleanup_refusal_is_not_a_warning_success(presence_setup, monkeypatch, kind):
    presence = WorkerPresence(presence_setup.engine).__enter__()
    if kind == "unlock":
        presence_setup.driver.unlocked = (False,)
    else:
        obj = presence_setup.driver if kind == "driver" else presence_setup.raw
        monkeypatch.setattr(
            obj, "close", lambda: (_ for _ in ()).throw(RuntimeError("private-password"))
        )
    with pytest.raises(WorkerRejected, match="^WORKER_PRESENCE_CLEANUP_UNCONFIRMED$"):
        presence.close_confirmed()
    assert presence.release_confirmed is False


def test_real_async_job_and_thread_are_drained_without_cancel_or_second_stop(monkeypatch):
    monkeypatch.setattr(control, "_registered", lambda *_a, **_k: None)
    entered, release = threading.Event(), threading.Event()

    async def exercise():
        job_release = asyncio.Event()
        stop_event = asyncio.Event()
        stopping = asyncio.Event()
        queue = SimpleNamespace(worker_id=1, _running_jobs={1: True}, stop_calls=0)

        def stop():
            queue.stop_calls += 1
            stop_event.set()

        queue.stop = stop

        async def consume():
            await stop_event.wait()
            await job_release.wait()
            queue.worker_id = None
            queue._running_jobs = {}

        def scan():
            entered.set()
            release.wait(2)

        consumer = asyncio.create_task(consume())
        scanner = asyncio.create_task(asyncio.to_thread(scan))
        actor = SimpleNamespace(value={"consumer": {"worker_id": 1}}, poll=lambda: True)
        actor.request_stop = lambda actual: actual.stop()
        actor.consumer_returned = lambda actual: control.require(actual.worker_id is None)
        lifecycle = {}
        owner = asyncio.create_task(
            control.run_controlled_consumer(
                actor,
                queue,
                consumer,
                scanner,
                None,
                stopping,
                None,
                lifecycle,
                settle=worker._settle,
            )
        )
        await asyncio.to_thread(entered.wait, 1)
        await asyncio.sleep(0.02)
        assert stopping.is_set() and queue.stop_calls == 1 and not owner.done()
        assert not consumer.cancelled() and not scanner.cancelled()
        job_release.set()
        release.set()
        await owner
        assert lifecycle == {
            "scanner_drained": True,
            "consumer_returned": True,
            "consumer_unregistered": True,
        }
        assert queue.stop_calls == 1

    try:
        asyncio.run(exercise())
    finally:
        release.set()


@pytest.mark.parametrize("command", [[], ["prepare"], ["ready"], ["stop"]])
def test_worker_control_help_is_static_bounded_and_safe(monkeypatch, capsys, command):
    monkeypatch.setattr(safe_logging, "configure_safe_logging", lambda: None)
    monkeypatch.setattr(control, "prepare", lambda **_k: pytest.fail("prepare during help"))
    assert cli.main([*command, "--help"]) == 0
    out = capsys.readouterr()
    assert out.err == "" and len(out.out.encode()) < 2048


@pytest.mark.parametrize(
    "argv",
    [
        ["prepare"],
        ["prepare", "--full", "--research-only"],
        ["stop", "--timeout-seconds", "1"],
        ["stop", "--control-directory", "private", "--timeout-seconds", "31"],
    ],
)
def test_worker_control_arguments_are_closed_without_runtime(monkeypatch, capsys, argv):
    monkeypatch.setattr(safe_logging, "configure_safe_logging", lambda: None)
    assert cli.main(argv) == 2
    out = capsys.readouterr()
    assert out.out == "" and out.err == "LOCAL_WORKER_CONTROL_INVALID\n"


@pytest.mark.parametrize("point", ["import", "factory", "configuration"])
def test_controlled_factory_failure_never_starts_a_scanner_before_presence_cleanup(
    runtime, monkeypatch, point
):
    instance = str(uuid4())
    controller = SimpleNamespace(stop_calls=0)
    monkeypatch.setattr(control, "WorkerControl", lambda *_a, **_k: controller)

    class Presence:
        instance_id = instance
        release_confirmed = False

        def __init__(self, _engine):
            pass

        def __enter__(self):
            runtime.events.append("presence_enter")

        def assert_owned(self):
            pass

        def close(self):
            self.close_confirmed()

        def close_confirmed(self):
            runtime.events.append("presence_close")
            self.release_confirmed = True

    monkeypatch.setattr(worker, "WorkerPresence", Presence)

    def imports():
        if point == "import":
            raise RuntimeError("factory-marker")

    def factory(**_options):
        if point == "factory":
            raise RuntimeError("factory-marker")
        return SimpleNamespace(shutdown_graceful_timeout=1)

    monkeypatch.setattr(runtime.app, "perform_import_paths", imports, raising=False)
    monkeypatch.setattr(runtime.app, "_worker", factory, raising=False)
    args = SimpleNamespace(
        research_only=True, once=False, enqueue_check=False, control_directory="private"
    )
    with pytest.raises(RuntimeError, match="factory-marker|WORKER_CONTROL_INVALID"):
        worker._run(args, lambda *_: None, lambda *_: None)
    assert "scan" not in runtime.events
    assert (
        runtime.events.index("app_close")
        < runtime.events.index("presence_close")
        < runtime.events.index("dispose")
    )


def test_unexpected_control_failure_drains_real_scan_thread_before_releasing_presence(
    runtime, monkeypatch
):
    entered, release, ended = threading.Event(), threading.Event(), threading.Event()
    controller = SimpleNamespace(stop_calls=0)
    monkeypatch.setattr(control, "WorkerControl", lambda *_a, **_k: controller)

    class Presence:
        instance_id = str(uuid4())
        release_confirmed = False

        def __init__(self, _engine):
            pass

        def __enter__(self):
            pass

        def assert_owned(self):
            pass

        def close(self):
            self.close_confirmed()

        def close_confirmed(self):
            assert ended.is_set()
            self.release_confirmed = True

    class Scans:
        def __init__(self, _engine, presence, **options):
            assert options["run_id"] == UUID(presence.instance_id).hex

        def run_cycle(self, _producers):
            entered.set()
            release.wait(2)
            ended.set()

    class Consumer:
        shutdown_graceful_timeout = None

        def __init__(self):
            self.stopped = asyncio.Event()

        def stop(self):
            self.stopped.set()

        async def run(self):
            await self.stopped.wait()

    async def failed_control(*_args, **_kwargs):
        assert await asyncio.to_thread(entered.wait, 1)
        asyncio.get_running_loop().call_later(0.03, release.set)
        raise RuntimeError("control-primary")

    monkeypatch.setattr(worker, "WorkerPresence", Presence)
    monkeypatch.setattr(worker, "WorkerScans", Scans)
    monkeypatch.setattr(control, "run_controlled_consumer", failed_control)
    monkeypatch.setattr(runtime.app, "perform_import_paths", lambda: None, raising=False)
    monkeypatch.setattr(runtime.app, "_worker", lambda **_: Consumer(), raising=False)
    args = SimpleNamespace(
        research_only=True, once=False, enqueue_check=False, control_directory="private"
    )
    try:
        with pytest.raises(RuntimeError, match="control-primary"):
            worker._run(args, lambda *_: None, lambda *_: None)
        assert ended.is_set()
    finally:
        release.set()
