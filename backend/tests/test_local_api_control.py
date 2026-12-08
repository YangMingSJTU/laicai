"""Fake Windows handles/ACLs only: no native process, API or database is started."""

import copy
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from laicai.platform import config, runtime_identity
from laicai.platform import local_control as control
from laicai.platform.access_control import AccessRuntime


@pytest.fixture
def protocol(tmp_path, monkeypatch):
    root = tmp_path / "private"
    root.mkdir()

    def private(path, *, create=False):
        if create:
            path.mkdir()
        assert path.is_dir()
        return path

    monkeypatch.setattr(control, "_root", lambda **_k: root)
    monkeypatch.setattr(control, "_private", private)
    expected = runtime_identity.ExpectedIdentity(
        source_fingerprint="a" * 64,
        database_target_fingerprint="b" * 64,
        access_policy_fingerprint=AccessRuntime(config.Settings()).policy_fingerprint,
    )
    settings = config.Settings()
    monkeypatch.setattr(config, "Settings", lambda: settings)
    monkeypatch.setattr(runtime_identity, "expected_identity", lambda _s: expected)

    # The portable test fake mirrors exclusive publication without claiming ACL/Win32 proof.
    def write(path, value):
        body = control.encode(value)
        with path.open("xb") as stream:
            stream.write(body)
        return control._sha(body)

    monkeypatch.setattr(control, "_write", write)
    prepared = control.prepare(host="127.0.0.1", port=8049)
    directory = Path(prepared["control_directory"])
    base = 134373000000000000
    identities = {
        500: {
            "pid": 500,
            "parent_pid": 400,
            "created_at_ticks": base + 100,
            "image": str(Path(sys._base_executable).absolute()),
        },
        400: {
            "pid": 400,
            "parent_pid": 300,
            "created_at_ticks": base,
            "image": str(control.REPO / "backend/.venv/Scripts/python.exe"),
        },
    }
    environment = SimpleNamespace(
        prepared=prepared,
        directory=directory,
        identities=identities,
        handles=[],
        codes={500: 259, 400: 259},
        owners={500},
        on_wait=lambda: None,
        expected=expected,
    )

    class Process:
        def __init__(self, pid):
            self.pid = pid
            self.identity = copy.deepcopy(identities[pid])
            self.closed = False
            environment.handles.append(self)

        def exit_code(self):
            return environment.codes[self.pid]

        def wait(self, deadline):
            environment.on_wait()
            assert deadline > 0
            control.require(self.exit_code() != 259)
            return self.exit_code()

        def __enter__(self):
            return self

        def __exit__(self, *_):
            self.closed = True

    monkeypatch.setattr(control, "NativeProcess", Process)
    monkeypatch.setattr(control, "_listeners", lambda _p: environment.owners)
    runtime = runtime_identity.RuntimeIdentity(
        **expected.model_dump(exclude={"contract"}),
        api_instance_id=str(uuid4()),
        started_at=control.now(),
    )
    app = SimpleNamespace(
        state=SimpleNamespace(
            local_runtime_identity=runtime,
            local_shutdown_state={"monitor_drained": True, "engine_cleanup_confirmed": True},
            access_runtime=AccessRuntime(settings),
        )
    )
    controller = control.ServerControl(directory, host="127.0.0.1", port=8049)
    with monkeypatch.context() as patch:
        patch.setattr(control.os, "getpid", lambda: 500)
        controller.started(app)
    server = SimpleNamespace(
        started=True,
        force_exit=False,
        lifespan=SimpleNamespace(startup_failed=False, shutdown_failed=False, error_occurred=False),
        server_state=SimpleNamespace(connections=set(), tasks=set()),
        servers=[SimpleNamespace(is_serving=lambda: False)],
    )
    environment.app, environment.controller, environment.server = app, controller, server

    def complete():
        if environment.codes[500] == 0:
            return
        assert controller.poll() is True
        app.state.local_runtime_identity = None
        controller.finish(server, app)
        environment.codes = {500: 0, 400: 0}
        environment.owners = set()

    environment.complete = complete
    return environment


def test_normal_stop_binds_original_ticket_and_two_handles_without_current_config(
    protocol, monkeypatch
):
    monkeypatch.setattr(
        runtime_identity, "expected_identity", lambda *_: pytest.fail("current source")
    )
    monkeypatch.setattr(config, "Settings", lambda: pytest.fail("current settings"))
    monkeypatch.setattr(control.sys, "_base_executable", "C:/another-installed-python/python.exe")
    protocol.on_wait = protocol.complete
    result = control.stop(port=8049)
    assert result["server_exit_code"] == result["launcher_exit_code"] == 0
    assert not control._index(8049).exists()
    assert (protocol.directory / "completed.json").exists()
    assert all(handle.closed for handle in protocol.handles)
    # Reopening confirmed completion does not pretend to hold a new native handle.
    count = len(protocol.handles)
    assert control.stop(directory=protocol.directory) == result
    assert len(protocol.handles) == count


def test_timeout_retains_original_index_then_repeated_stop_can_wait_after_listener_closed(protocol):
    with pytest.raises(control.ControlError):
        control.stop(port=8049, timeout=1)
    original = (protocol.directory / "STOP").read_bytes()
    assert control._index(8049).exists() and not (protocol.directory / "completed.json").exists()
    assert all(handle.closed for handle in protocol.handles)
    assert protocol.codes == {500: 259, 400: 259}
    protocol.owners = set()  # Uvicorn has stopped accepting while its request drains.
    protocol.on_wait = protocol.complete
    control.stop(port=8049)
    assert (protocol.directory / "STOP").read_bytes() == original


def test_completed_old_locator_never_reports_a_foreign_port_occupant_stopped(protocol):
    original_index = control._index(8049).read_bytes()
    protocol.on_wait = protocol.complete
    completed = control.stop(port=8049)
    # Model completion publication followed by a failed locator unlink.
    control._index(8049).write_bytes(original_index)
    protocol.owners = {600}
    with pytest.raises(control.ControlError):
        control.stop(port=8049)
    assert control._index(8049).read_bytes() == original_index
    assert control.stop(directory=protocol.directory) == completed
    assert protocol.owners == {600}
    protocol.owners = set()
    assert control.stop(port=8049) == completed
    assert not control._index(8049).exists()


@pytest.mark.parametrize("kind", ["birth", "image", "parent", "foreign-listener", "nonzero"])
def test_unverified_original_or_foreign_occupant_is_never_stopped(protocol, kind):
    if kind == "birth":
        protocol.identities[500]["created_at_ticks"] += 1
    elif kind == "image":
        protocol.identities[400]["image"] = str(Path(sys._base_executable).absolute())
    elif kind == "parent":
        protocol.identities[500]["parent_pid"] = 123
    elif kind == "foreign-listener":
        protocol.owners = {600}
    else:
        protocol.codes[500] = 1
    with pytest.raises(control.ControlError):
        control.stop(port=8049)
    assert not (protocol.directory / "STOP").exists()
    assert control._index(8049).exists()


@pytest.mark.parametrize("field", ["nonce", "launch_id", "ready_sha256", "server", "extra"])
def test_wrong_or_stale_stop_has_no_authority_to_stop_the_running_server(protocol, field):
    with pytest.raises(control.ControlError):
        control.stop(port=8049, timeout=1)
    path = protocol.directory / "STOP"
    value = json.loads(path.read_bytes())
    if field == "server":
        value[field]["created_at_ticks"] += 1
    else:
        value[field] = "f" * 64
    path.write_bytes(control.encode(value))
    assert protocol.controller.poll() is False
    assert protocol.controller.poll() is False
    assert protocol.controller.control_rejected is True
    assert protocol.codes == {500: 259, 400: 259}
    assert not (protocol.directory / "result.json").exists()
    with pytest.raises(control.ControlError):
        control.stop(port=8049)


@pytest.mark.parametrize("kind", ["lifespan", "force", "monitor", "engine", "identity", "tasks"])
def test_server_result_requires_positive_cleanup_not_started_or_a_stopped_log(protocol, kind):
    def incomplete():
        assert protocol.controller.poll()
        protocol.app.state.local_runtime_identity = None
        if kind == "lifespan":
            protocol.server.lifespan.shutdown_failed = True
        elif kind == "force":
            protocol.server.force_exit = True
        elif kind in {"monitor", "engine"}:
            key = "monitor_drained" if kind == "monitor" else "engine_cleanup_confirmed"
            protocol.app.state.local_shutdown_state[key] = False
        elif kind == "identity":
            protocol.app.state.local_runtime_identity = object()
        else:
            protocol.server.server_state.tasks.add(object())
        protocol.controller.finish(protocol.server, protocol.app)

    protocol.on_wait = incomplete
    with pytest.raises(control.ControlError):
        control.stop(port=8049)
    assert not (protocol.directory / "completed.json").exists()
    assert control._index(8049).exists()


def test_absent_original_without_completion_never_infers_exit_zero_from_result(protocol):
    with pytest.raises(control.ControlError):
        control.stop(port=8049, timeout=1)
    protocol.complete()
    assert (protocol.directory / "result.json").exists()
    with pytest.raises(control.ControlError):
        control.stop(port=8049)
    assert not (protocol.directory / "completed.json").exists()
    assert control._index(8049).exists()


@pytest.mark.parametrize("raw", [b'{"x":1,"x":2}', b'{"x":NaN}', b'{"x":1.5}', b""])
def test_private_wire_rejects_duplicate_nonfinite_float_or_empty_json(raw):
    with pytest.raises((control.ControlError, ValueError)):
        control.decode(raw)


def test_existing_locator_cannot_be_overwritten_or_adopted(protocol):
    original = control._index(8049).read_bytes()
    with pytest.raises(control.ControlError):
        control.prepare(host="127.0.0.1", port=8049)
    assert control._index(8049).read_bytes() == original


def test_no_ready_ticket_cannot_issue_a_stop_even_when_a_process_is_present(protocol):
    (protocol.directory / "ready.json").unlink()
    with pytest.raises(control.NotReady):
        control.stop(port=8049)
    assert not (protocol.directory / "STOP").exists()
    assert protocol.codes == {500: 259, 400: 259}
