"""Shutdown-only witnesses and safe CLI tests. No API, process or database starts."""

import asyncio
import json
import logging
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from sqlalchemy import event
from sqlalchemy.engine import Engine

from laicai import local_control as cli
from laicai import main
from laicai.platform import incident_monitor, runtime_identity, safe_logging
from laicai.platform import local_control as control
from laicai.platform.config import Settings


@pytest.mark.parametrize("failed", [False, True])
def test_monitor_non_cancel_failure_cannot_be_hidden_by_lifespan_cleanup(monkeypatch, failed):
    events = []
    engine = SimpleNamespace()
    monkeypatch.setattr(main, "create_database_engine", lambda _s: engine)
    install_actor = Mock()
    monkeypatch.setattr(main, "install_actor_context", install_actor)
    monkeypatch.setattr(runtime_identity, "freeze_identity", lambda _s: object())

    def dispose(value):
        assert value is engine
        events.append("dispose")
        return True

    monkeypatch.setattr(control, "dispose_checked", dispose)

    async def monitor(*_args):
        try:
            if failed:
                raise RuntimeError("private-monitor-message")
            await asyncio.Future()
        finally:
            events.append("monitor-ended")

    monkeypatch.setattr(incident_monitor, "run_monitor", monitor)
    settings = Settings(
        database_url="postgresql+psycopg://laicai:private@127.0.0.1:15432/laicai_test_pure",
        incident_monitor_enabled=True,
        auth_enabled=False,
        static_dir=None,
    )
    application = main.create_app(settings)

    async def exercise():
        async with application.router.lifespan_context(application):
            await asyncio.sleep(0)

    if failed:
        with pytest.raises(RuntimeError, match="^API_SHUTDOWN_UNCONFIRMED$"):
            asyncio.run(exercise())
    else:
        asyncio.run(exercise())
    install_actor.assert_called_once_with(engine)
    assert events == ["monitor-ended", "dispose"]
    assert application.state.local_runtime_identity is None
    assert application.state.local_shutdown_state == {
        "monitor_drained": not failed,
        "engine_cleanup_confirmed": True,
    }


@pytest.mark.parametrize(
    "kind", ["normal", "prior-error", "dispose-error", "logged-error", "checked-out"]
)
def test_pool_witness_is_scoped_to_original_dispose_and_does_not_retain_messages(monkeypatch, kind):
    engine = Mock(spec=Engine)
    logger = logging.getLogger("test.local-control.private-pool")
    engine.pool = SimpleNamespace(
        checkedout=lambda: 1 if kind == "checked-out" else 0, logger=logger
    )
    callbacks = []
    monkeypatch.setattr(event, "listen", lambda target, key, callback: callbacks.append(callback))
    monkeypatch.setattr(event, "remove", lambda target, key, callback: callbacks.remove(callback))
    if kind == "prior-error":
        logger.error("ordinary prior request failure")

    def dispose():
        if kind == "dispose-error":
            raise RuntimeError("private-pool-password")
        if kind == "logged-error":
            logger.error("private-pool-password")
        for callback in callbacks:
            callback(engine)

    engine.dispose = Mock(side_effect=dispose)
    old_handlers = list(logger.handlers)
    if kind in {"normal", "prior-error"}:
        assert control.dispose_checked(engine) is True
    else:
        with pytest.raises((control.ControlError, RuntimeError)):
            control.dispose_checked(engine)
    assert logger.handlers == old_handlers and callbacks == []
    assert engine.dispose.call_count == 1


@pytest.fixture
def safe_cli(monkeypatch):
    calls = []
    monkeypatch.setattr(safe_logging, "configure_safe_logging", lambda: calls.append("logging"))
    return calls


def test_cli_logging_precedes_runtime_and_stdout_stays_one_ascii_json(
    safe_cli, monkeypatch, capsys
):
    def prepare(**kwargs):
        assert safe_cli == ["logging"]
        assert kwargs == {"host": "127.0.0.1", "port": 8049}
        print("private-runtime-stdout")
        import sys

        print("private-runtime-stderr", file=sys.stderr)
        return {
            "contract": control.PREPARED,
            "control_directory": "C:/用户/private",
            "launch_id": "a" * 32,
            "launch_sha256": "b" * 64,
        }

    monkeypatch.setattr(control, "prepare", prepare)
    assert cli.main(["prepare", "--host", "127.0.0.1", "--port", "8049"]) == 0
    captured = capsys.readouterr()
    assert captured.err == "" and captured.out.isascii()
    assert json.loads(captured.out)["control_directory"] == "C:/用户/private"
    assert "private-runtime" not in captured.out


@pytest.mark.parametrize("kind,code", [("not-ready", 3), ("failure", 1)])
def test_cli_failures_are_fixed_without_private_paths_or_exception_text(
    safe_cli, monkeypatch, capsys, kind, code
):
    def ready(_path):
        raise control.NotReady() if kind == "not-ready" else RuntimeError("private-password")

    monkeypatch.setattr(control, "ready", ready)
    assert cli.main(["ready", "--control-directory", "C:/private-sensitive-path"]) == code
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == (
        "LOCAL_API_CONTROL_NOT_READY\n" if code == 3 else "LOCAL_API_CONTROL_UNCONFIRMED\n"
    )


@pytest.mark.parametrize(
    "argv",
    [
        ["prepare", "--host", "0.0.0.0", "--port", "8049"],
        ["prepare", "--host", "127.0.0.1", "--port", "8049", "--port", "8050"],
        ["stop", "--port", "8049", "--timeout-seconds", "nan"],
        ["stop", "--port", "8049", "--timeout-seconds", "31"],
        ["stop", "--port", "8049", "--control-directory", "private"],
        ["stop", "--port", "1"],
        ["stop", "--unknown-private-secret"],
    ],
)
def test_cli_bad_arguments_never_reach_runtime(safe_cli, monkeypatch, capsys, argv):
    monkeypatch.setattr(control, "stop", lambda **_kwargs: pytest.fail("runtime called"))
    monkeypatch.setattr(control, "prepare", lambda **_kwargs: pytest.fail("runtime called"))
    assert cli.main(argv) == 2
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err == "LOCAL_API_CONTROL_INVALID\n"


@pytest.mark.parametrize("command", [[], ["prepare"], ["stop"]])
def test_help_is_bounded_static_and_never_prepares_a_ticket(safe_cli, monkeypatch, capsys, command):
    monkeypatch.setattr(control, "prepare", lambda **_k: pytest.fail("prepare during help"))
    assert cli.main([*command, "--help"]) == 0
    output = capsys.readouterr()
    assert output.err == "" and 0 < len(output.out.encode()) < 2048
    assert "laicai.local_control" in output.out
