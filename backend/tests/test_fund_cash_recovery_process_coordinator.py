"""Pure process coordinator checks; no native process, database or source IO."""

import json
import subprocess
import time
from types import SimpleNamespace

import pytest
import test_fund_cash_recovery_process_pg as process


@pytest.fixture
def child(monkeypatch):
    state = SimpleNamespace(
        raw=b'{"status":"preview"}',
        stderr=b"",
        code=0,
        waits=[],
        killed=False,
        timeout=False,
        calls=[],
    )

    class Child:
        pid = 12345

        def wait(self, timeout):
            state.waits.append(timeout)
            if state.timeout and not state.killed:
                raise subprocess.TimeoutExpired("closed", timeout)
            return state.code

        def poll(self):
            return None if state.timeout and not state.killed else state.code

        def kill(self):
            state.killed = True

    def spawn(command, **kwargs):
        state.calls.append((command, kwargs))
        kwargs["stdout"].write(state.raw)
        kwargs["stderr"].write(state.stderr)
        return Child()

    monkeypatch.setattr(process.subprocess, "Popen", spawn)
    monkeypatch.setattr(process, "_RETAINED", [])
    return state


def call(tmp_path, *, expected=0, collection=False):
    return process._cli(
        tmp_path,
        {},
        "actual",
        ["--once"] if collection else ["preview"],
        time.monotonic() + 15,
        expected=expected,
        collection=collection,
    )


def test_strict_original_stdout_and_exit_are_saved_before_semantics(tmp_path, child):
    value, evidence = call(tmp_path)
    assert value == {"status": "preview"}
    assert evidence["exit_code"] == 0 and evidence["exit_confirmed"] is True
    assert evidence["stdout_sha256"] == process.files.digest_bytes(child.raw)
    assert (tmp_path / "actual.stdout").read_bytes() == child.raw
    assert json.loads((tmp_path / "actual-process.json").read_bytes()) == evidence
    assert child.calls[0][0][1:] == ["-m", "laicai.market.fund_cash_recovery_cli", "preview"]
    assert child.calls[0][0][0] == str(process.PYTHON)
    assert child.calls[0][1]["stdin"] is subprocess.DEVNULL
    assert child.calls[0][1]["close_fds"] is True
    assert child.waits[0] <= 12


def test_known_guard_rejection_has_its_original_nonzero_exit(tmp_path, child):
    child.code = 2
    child.raw = b'{"status":"rejected","reason_code":"FUND_CASH_RECOVERY_REJECTED"}'
    value, evidence = call(tmp_path, expected=2)
    assert value["status"] == "rejected" and evidence["exit_code"] == 2
    assert child.killed is False


@pytest.mark.parametrize(
    "raw", [b"not-json", b"{}\n{}", b"null", b"[]", b'{"status":1,"status":2}']
)
def test_bad_stdout_remains_unknown_without_a_fallback(tmp_path, child, raw):
    child.raw = raw
    with pytest.raises(process.normal.OutcomeUnconfirmed):
        call(tmp_path)
    assert (tmp_path / "actual.stdout").read_bytes() == raw
    assert (tmp_path / "actual-process.json").is_file()


@pytest.mark.parametrize("code", [1, 2, 3, 23])
def test_unexpected_cli_exit_never_becomes_a_known_operation_result(tmp_path, child, code):
    child.code = code
    with pytest.raises(process.normal.OutcomeUnconfirmed):
        call(tmp_path)
    assert json.loads((tmp_path / "actual-process.json").read_bytes())["exit_code"] == code


@pytest.mark.parametrize(
    "field,raw",
    [("raw", b"x" * 16385), ("stderr", b"x" * 65537)],
    ids=["stdout-over-cap", "stderr-over-cap"],
)
def test_output_limits_preserve_original_bytes_and_fail_closed(tmp_path, child, field, raw):
    setattr(child, field, raw)
    with pytest.raises(process.normal.OutcomeUnconfirmed):
        call(tmp_path)
    assert len(
        (tmp_path / ("actual.stdout" if field == "raw" else "actual.stderr")).read_bytes()
    ) == len(raw)


def test_timeout_kills_only_the_new_exact_handle_and_never_claims_a_result(tmp_path, child):
    child.timeout = True
    with pytest.raises(process.normal.OutcomeUnconfirmed):
        call(tmp_path)
    assert child.killed is True and child.waits[-1] == 5
    assert not (tmp_path / "actual-process.json").exists()


def test_collection_command_is_the_original_shared_due_entrypoint(tmp_path, child):
    child.raw = b'{"status":"not_due"}'
    assert call(tmp_path, collection=True)[0] == {"status": "not_due"}
    assert child.calls[0][0][1:] == ["-m", "laicai.market.fund_cash_collection", "--once"]


@pytest.mark.parametrize("name", ["parent-exit", "child-release"])
def test_control_publication_is_exact_and_cannot_overwrite(tmp_path, name):
    process._control(tmp_path, name, "a" * 32)
    assert (tmp_path / name).read_bytes() == b"a" * 32 + b"\n"
    assert not (tmp_path / (name + ".pending")).exists()
    with pytest.raises(AssertionError):
        process._control(tmp_path, name, "b" * 32)
    assert (tmp_path / name).read_bytes() == b"a" * 32 + b"\n"


@pytest.mark.parametrize("nonce", ["", "A" * 32, "a" * 31, "a" * 32 + "\n"])
def test_invalid_control_identity_is_rejected_before_writing(tmp_path, nonce):
    with pytest.raises(AssertionError):
        process._control(tmp_path, "parent-exit", nonce)
    assert list(tmp_path.iterdir()) == []


def test_expired_deadline_is_not_an_increased_test_budget():
    with pytest.raises(process.normal.OutcomeUnconfirmed):
        process._left(time.monotonic() - 1, 12)
