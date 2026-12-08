"""Pure lifecycle regressions for the opt-in startup test, not live evidence."""

import subprocess

import pytest
import test_runtime_startup_pg as startup


def test_unknown_cleanup_code_is_on_the_exception_instance_for_owned_database_retention():
    error = startup.CleanupUnconfirmed()
    assert vars(error)["code"] == "RUNTIME_TEST_CLEANUP_UNCONFIRMED"
    assert str(error) == "RUNTIME_TEST_CLEANUP_UNCONFIRMED"


def test_shell_waits_parent_with_file_backed_output_not_descendant_pipe_eof(monkeypatch):
    calls = []
    monkeypatch.setattr(startup.shutil, "which", lambda _: "fixed-pwsh")

    def run(command, **kwargs):
        calls.append(command)
        assert kwargs["stdin"] == subprocess.DEVNULL
        assert kwargs["stdout"] != subprocess.PIPE and kwargs["stderr"] != subprocess.PIPE
        assert "capture_output" not in kwargs
        assert kwargs["timeout"] == 12
        kwargs["stdout"].write(b'{"test":"parent returned"}\n')
        kwargs["stderr"].write(b"")
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(startup.subprocess, "run", run)
    result = startup._powershell("controlled script", {}, timeout=12)
    assert result.returncode == 0 and result.stdout == '{"test":"parent returned"}\n'
    assert len(calls) == 1


def test_shell_generated_output_still_has_a_small_bound(monkeypatch):
    monkeypatch.setattr(startup.shutil, "which", lambda _: "fixed-pwsh")

    def run(command, **kwargs):
        kwargs["stdout"].write(b"X" * 32769)
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(startup.subprocess, "run", run)
    with pytest.raises(RuntimeError, match="^RUNTIME_TEST_OUTPUT_LIMIT$"):
        startup._powershell("controlled script", {})


def test_shell_timeout_is_not_replaced_with_an_unbounded_pipe_drain(monkeypatch):
    monkeypatch.setattr(startup.shutil, "which", lambda _: "fixed-pwsh")

    def run(command, **kwargs):
        assert kwargs["stdout"] != subprocess.PIPE
        raise subprocess.TimeoutExpired(command, kwargs["timeout"])

    monkeypatch.setattr(startup.subprocess, "run", run)
    with pytest.raises(subprocess.TimeoutExpired):
        startup._powershell("controlled script", {}, timeout=1)


def test_unselected_browser_does_not_inspect_files_or_start_anything(monkeypatch):
    monkeypatch.delenv("LAICAI_RUNTIME_LIVE_E2E", raising=False)
    assert startup._browser(None, None, None) == {"status": "not_run"}
