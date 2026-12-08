"""Original Worker stop publication with private tmp files and fake native handles."""

import copy
from types import SimpleNamespace

import pytest
from test_local_worker_control import protocol as _protocol

from laicai.platform import worker_control as control

protocol = _protocol
NativeProcess = control.leaf.NativeProcess


@pytest.fixture
def stop_handles(protocol, monkeypatch):
    events = []
    failures = {}
    primary = []
    replacement = []
    replacement_phase = ["result"]
    owned = []
    write = control.leaf._write
    index = control._index(protocol.actor.launch["expected"]["database_target_fingerprint"])

    class Native(NativeProcess):
        def __init__(self, pid):
            self.pid = pid
            self.identity = copy.deepcopy(protocol.identities[pid])
            self.handle = pid
            self.close_attempted = False
            self.cleanup_confirmed = False
            self.kernel = SimpleNamespace(CloseHandle=self._close_handle)
            owned.append(self)

        def _close_handle(self, handle):
            assert handle == self.pid
            events.append(("close", self.pid))
            if replacement and replacement_phase[0] == "close" and self.pid == 400:
                index.write_bytes(control.encode(replacement[0]))
            error = failures.get(self.pid)
            if isinstance(error, BaseException):
                raise error
            return error is not False

        def exit_code(self):
            return protocol.codes[self.pid]

        def wait(self, _deadline):
            if primary:
                raise primary[0]
            protocol.finish()
            return self.exit_code()

    def observe_write(path, value):
        if path.name == "completed.json":
            events.append(("completed", tuple(handle.handle for handle in owned)))
        written = write(path, value)
        if (
            replacement
            and replacement_phase[0] == "completed_write"
            and path.name == "completed.json"
        ):
            index.write_bytes(control.encode(replacement[0]))
        return written

    result = control._result

    def observe_result(*args):
        found = result(*args)
        if replacement and replacement_phase[0] == "result":
            index.write_bytes(control.encode(replacement[0]))
        return found

    monkeypatch.setattr(control.leaf, "NativeProcess", Native)
    monkeypatch.setattr(control.leaf, "_write", observe_write)
    monkeypatch.setattr(control, "_result", observe_result)
    return SimpleNamespace(
        events=events,
        failures=failures,
        primary=primary,
        replacement=replacement,
        replacement_phase=replacement_phase,
        owned=owned,
        index=index,
    )


def assert_not_published(protocol, handles):
    assert not (protocol.path / "completed.json").exists()
    assert handles.index.exists()
    assert [item for item in handles.events if item[0] == "completed"] == []


def test_completion_and_index_removal_follow_both_confirmed_native_closes(protocol, stop_handles):
    result = control.stop(directory=protocol.path)
    assert result["worker_exit_code"] == result["launcher_exit_code"] == 0
    assert stop_handles.events == [("close", 400), ("close", 500), ("completed", (None, None))]
    assert not stop_handles.index.exists()


@pytest.mark.parametrize("pid", [400, 500])
@pytest.mark.parametrize("failure", [False, RuntimeError("private-close-diagnostic")])
def test_close_unknown_keeps_original_stop_result_and_index_without_completion(
    protocol, stop_handles, pid, failure
):
    stop_handles.failures[pid] = failure
    with pytest.raises((control.leaf.ControlError, RuntimeError)):
        control.stop(directory=protocol.path)
    assert_not_published(protocol, stop_handles)
    assert (protocol.path / "STOP").exists()
    assert (protocol.path / "result.json").exists()
    assert [item for item in stop_handles.events if item[0] == "close"] == [
        ("close", 400),
        ("close", 500),
    ]
    assert next(handle for handle in stop_handles.owned if handle.pid == pid).handle == pid


@pytest.mark.parametrize("primary_type", [RuntimeError, KeyboardInterrupt, SystemExit])
@pytest.mark.parametrize("failure", [False, RuntimeError("secondary-private-close")])
def test_original_primary_survives_both_close_attempts_without_publication(
    protocol, stop_handles, primary_type, failure
):
    primary = primary_type("original-private-primary")
    stop_handles.primary.append(primary)
    stop_handles.failures.update({400: failure, 500: failure})
    with pytest.raises(primary_type) as found:
        control.stop(directory=protocol.path)
    assert found.value is primary
    assert_not_published(protocol, stop_handles)
    assert stop_handles.events == [("close", 400), ("close", 500)]


@pytest.mark.parametrize("primary_type", [KeyboardInterrupt, SystemExit])
def test_close_interrupt_cannot_publish_a_completion(protocol, stop_handles, primary_type):
    error = primary_type("private-close-interrupt")
    stop_handles.failures[400] = error
    with pytest.raises(primary_type) as found:
        control.stop(directory=protocol.path)
    assert found.value is error
    assert_not_published(protocol, stop_handles)
    assert stop_handles.events == [("close", 400), ("close", 500)]


@pytest.mark.parametrize("phase", ["result", "close", "completed_write"])
def test_replaced_index_is_not_removed_after_native_closes(protocol, stop_handles, phase):
    replacement = {"contract": "foreign-owned-index", "launch_id": "f" * 32}
    stop_handles.replacement.append(replacement)
    stop_handles.replacement_phase[0] = phase
    with pytest.raises(control.leaf.ControlError):
        control.stop(directory=protocol.path)
    assert control.leaf._read(stop_handles.index)[0] == replacement
    assert [("close", 400), ("close", 500)] == [
        event for event in stop_handles.events if event[0] == "close"
    ]
    if phase == "completed_write":
        assert (protocol.path / "completed.json").exists()
    else:
        assert_not_published(protocol, stop_handles)


@pytest.mark.parametrize("index_kind", ["absent", "original", "replaced"])
def test_completed_replay_does_not_open_processes_or_rewrite_stop(
    protocol, stop_handles, monkeypatch, index_kind
):
    completion = control.stop(directory=protocol.path)
    before = {
        name: (protocol.path / name).read_bytes()
        for name in ("STOP", "result.json", "completed.json")
    }
    monkeypatch.setattr(
        control.leaf, "NativeProcess", lambda *_args: pytest.fail("native open on replay")
    )
    if index_kind != "absent":
        value = (
            control._index_value(protocol.path, protocol.actor.launch, protocol.actor.digest)
            if index_kind == "original"
            else {"contract": "foreign-owned-index", "launch_id": "f" * 32}
        )
        stop_handles.index.write_bytes(control.encode(value))
    assert control.stop(directory=protocol.path) == completion
    assert before == {name: (protocol.path / name).read_bytes() for name in before}
    if index_kind == "replaced":
        assert control.leaf._read(stop_handles.index)[0] == value
    else:
        assert not stop_handles.index.exists()


def test_completion_write_failure_after_closes_does_not_remove_index(
    protocol, stop_handles, monkeypatch
):
    error = OSError("private-completion-write")
    original = control.leaf._write

    def failed_write(path, value):
        if path.name == "completed.json":
            assert all(handle.cleanup_confirmed for handle in stop_handles.owned)
            raise error
        return original(path, value)

    monkeypatch.setattr(control.leaf, "_write", failed_write)
    with pytest.raises(OSError) as found:
        control.stop(directory=protocol.path)
    assert found.value is error
    assert_not_published(protocol, stop_handles)
    assert stop_handles.events == [("close", 400), ("close", 500)]
