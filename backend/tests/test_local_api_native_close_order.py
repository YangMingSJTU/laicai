"""Actual API stop with private tmp tickets and fake native calls; no services/DB."""

import copy
from types import SimpleNamespace

import pytest
from test_local_api_control import protocol as _protocol

from laicai.platform import config
from laicai.platform import local_control as control

protocol = _protocol
NativeProcess = control.NativeProcess


def native_handles(protocol, monkeypatch, *, failures=None, on_close=None):
    failures = failures or {}
    opened, closed = [], []

    class Native(NativeProcess):
        def __init__(self, pid):
            self.pid = self.handle = pid
            self.identity = copy.deepcopy(protocol.identities[pid])
            self.close_attempted = self.cleanup_confirmed = False
            self.kernel = SimpleNamespace(CloseHandle=self.close_handle)
            opened.append(self)

        def close_handle(self, handle):
            assert handle == self.pid
            closed.append(self.pid)
            if on_close:
                on_close(self.pid)
            result = failures.get(self.pid, 1)
            if isinstance(result, BaseException):
                raise result
            return result

        def exit_code(self):
            return protocol.codes[self.pid]

        def wait(self, deadline):
            assert deadline > 0
            protocol.on_wait()
            control.require(self.exit_code() != 259)
            return self.exit_code()

    monkeypatch.setattr(control, "NativeProcess", Native)
    return opened, closed


@pytest.mark.parametrize("pid", [500, 400])
@pytest.mark.parametrize("failure", [0, RuntimeError("close"), KeyboardInterrupt(), SystemExit(3)])
def test_api_unknown_close_retains_stop_result_and_index_without_completion(
    protocol, monkeypatch, pid, failure
):
    opened, closed = native_handles(protocol, monkeypatch, failures={pid: failure})
    protocol.on_wait = protocol.complete
    expected = type(failure) if isinstance(failure, BaseException) else control.ControlError
    with pytest.raises(expected) as raised:
        control.stop(port=8049)
    if isinstance(failure, BaseException):
        assert raised.value is failure
    assert closed == [400, 500]
    assert len(opened) == 2
    assert (protocol.directory / "STOP").is_file()
    assert (protocol.directory / "result.json").is_file()
    assert control._index(8049).is_file()
    assert not (protocol.directory / "completed.json").exists()
    assert next(item for item in opened if item.pid == pid).cleanup_confirmed is False


def test_api_completion_publishes_only_after_both_confirmed_closes(protocol, monkeypatch):
    observed = []

    def check(pid):
        assert not (protocol.directory / "completed.json").exists()
        assert control._index(8049).exists()
        observed.append(pid)

    opened, closed = native_handles(protocol, monkeypatch, on_close=check)
    protocol.on_wait = protocol.complete
    result = control.stop(port=8049)
    assert observed == closed == [400, 500]
    assert all(item.cleanup_confirmed is True for item in opened)
    assert (protocol.directory / "completed.json").is_file()
    assert not control._index(8049).exists()
    assert result["server_exit_code"] == result["launcher_exit_code"] == 0
    assert control.stop(directory=protocol.directory) == result
    assert len(opened) == 2  # Historical completion does not make a new close observation.


def test_api_rechecks_locator_after_close_before_publishing_completion(protocol, monkeypatch):
    original, _ = control._read(control._index(8049))
    replacement = dict(original, launch_id="f" * 32)

    def replace(pid):
        if pid == 500:
            control._index(8049).write_bytes(control.encode(replacement))

    opened, closed = native_handles(protocol, monkeypatch, on_close=replace)
    protocol.on_wait = protocol.complete
    with pytest.raises(control.ControlError):
        control.stop(port=8049)
    assert closed == [400, 500] and all(item.cleanup_confirmed for item in opened)
    assert control._read(control._index(8049))[0] == replacement
    assert not (protocol.directory / "completed.json").exists()


def test_api_rechecks_locator_after_completed_write_before_unlink(protocol, monkeypatch):
    original, _ = control._read(control._index(8049))
    replacement = dict(original, launch_id="f" * 32)
    write = control._write

    def replace(path, value):
        digest = write(path, value)
        if path.name == "completed.json":
            control._index(8049).write_bytes(control.encode(replacement))
        return digest

    monkeypatch.setattr(control, "_write", replace)
    opened, closed = native_handles(protocol, monkeypatch)
    protocol.on_wait = protocol.complete
    with pytest.raises(control.ControlError):
        control.stop(port=8049)
    assert closed == [400, 500] and all(item.cleanup_confirmed for item in opened)
    assert control._read(control._index(8049))[0] == replacement
    assert (protocol.directory / "completed.json").exists()


@pytest.mark.parametrize("failure", [0, RuntimeError("close")])
def test_ready_never_returns_success_after_temporary_close_is_unknown(
    protocol, monkeypatch, failure
):
    opened, closed = native_handles(protocol, monkeypatch, failures={400: failure})
    expected = type(failure) if isinstance(failure, BaseException) else control.ControlError
    with pytest.raises(expected):
        control.ready(protocol.directory)
    assert closed == [400, 500] and len(opened) == 2
    assert (protocol.directory / "ready.json").exists()
    assert not (protocol.directory / "completed.json").exists()


def test_started_retains_partial_ready_but_does_not_return_success_on_close_failure(
    protocol, monkeypatch
):
    path = protocol.directory / "ready.json"
    path.unlink()
    protocol.app.state.access_runtime = type(protocol.app.state.access_runtime)(config.Settings())
    opened, closed = native_handles(protocol, monkeypatch, failures={400: 0})
    with monkeypatch.context() as patch:
        patch.setattr(control.os, "getpid", lambda: 500)
        with pytest.raises(control.ControlError):
            protocol.controller.started(protocol.app)
    assert path.exists() and len(opened) == 2 and closed == [400, 500]
    assert not (protocol.directory / "completed.json").exists()


def test_api_body_primary_survives_two_failed_closes(protocol, monkeypatch):
    primary = KeyboardInterrupt()
    opened, closed = native_handles(protocol, monkeypatch, failures={400: SystemExit(2), 500: 0})

    def interrupted():
        raise primary

    protocol.on_wait = interrupted
    with pytest.raises(BaseException) as raised:
        control.stop(port=8049)
    assert raised.value is primary
    assert closed == [400, 500] and all(item.cleanup_confirmed is False for item in opened)
    assert (protocol.directory / "STOP").exists()
    assert not (protocol.directory / "completed.json").exists()
    assert control._index(8049).exists()
