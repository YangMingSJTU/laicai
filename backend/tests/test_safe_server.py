import asyncio
import json
import sys
from types import SimpleNamespace

import pytest
import uvicorn
from safe_logging_support import safe_logs as _safe_logs

from laicai import server
from laicai.platform.safe_logging import safe_asyncio_exception_handler

safe_logs = _safe_logs


@pytest.fixture
def launch(monkeypatch, safe_logs):
    monkeypatch.setattr(server, "configure_safe_logging", lambda: None)
    monkeypatch.setattr(sys, "argv", ["private-path-is-not-prog"])
    return lambda: [json.loads(line) for line in safe_logs.getvalue().splitlines()]


def test_default_launcher_succeeds_with_loopback_only(monkeypatch, launch):
    calls = []
    monkeypatch.setattr(server, "_run", lambda host, port: calls.append((host, port)) or True)
    server.main()
    assert calls == [("127.0.0.1", 8000)]
    assert [row["event"] for row in launch()] == ["server_stopped"]


@pytest.mark.parametrize(
    "args",
    [
        ["--port", "PRIVATE_SECRET"],
        ["--port", "65536"],
        ["--port", "0"],
        ["--host", "PRIVATE_SECRET"],
        ["--unknown", "PRIVATE_SECRET"],
        ["--reload"],
        ["--log-level", "trace"],
        ["--port"],
    ],
)
def test_parameter_failure_does_not_echo_arguments(monkeypatch, launch, capsys, args):
    monkeypatch.setattr(sys, "argv", ["PRIVATE_PROG", *args])
    monkeypatch.setattr(server, "_run", lambda *_: pytest.fail("must not start"))
    with pytest.raises(SystemExit) as error:
        server.main()
    assert error.value.code == 2
    assert capsys.readouterr() == ("", "")
    assert [row["event"] for row in launch()] == ["server_failed"]


def test_help_uses_static_program_name(monkeypatch, launch, capsys):
    monkeypatch.setattr(sys, "argv", ["PRIVATE_PROG", "--help"])
    with pytest.raises(SystemExit) as error:
        server.main()
    assert error.value.code == 0
    output = capsys.readouterr()
    assert "laicai.server" in output.out
    assert "PRIVATE_PROG" not in output.out + output.err
    assert launch() == []


@pytest.mark.parametrize("failure", [RuntimeError("PRIVATE_SECRET"), SystemExit("PRIVATE_SECRET")])
def test_import_settings_startup_or_runtime_failure_is_static(monkeypatch, launch, failure, capsys):
    def fail(*_):
        raise failure

    monkeypatch.setattr(server, "_run", fail)
    with pytest.raises(SystemExit) as error:
        server.main()
    assert error.value.code == 1
    assert capsys.readouterr() == ("", "")
    assert [row["event"] for row in launch()] == ["server_failed"]


def test_no_started_server_is_not_a_success(monkeypatch, launch):
    monkeypatch.setattr(server, "_run", lambda *_: False)
    with pytest.raises(SystemExit) as error:
        server.main()
    assert error.value.code == 1
    assert [row["event"] for row in launch()] == ["server_failed"]


def test_keyboard_interrupt_is_a_clean_stop(monkeypatch, launch):
    def interrupt(*_):
        raise KeyboardInterrupt

    monkeypatch.setattr(server, "_run", interrupt)
    server.main()
    assert [row["event"] for row in launch()] == ["server_stopped"]


@pytest.mark.parametrize("failure_point", ["configure_safe_logging", "emit_event"])
def test_logging_failure_exits_without_routing_through_unsafe_output(
    monkeypatch, launch, capsys, failure_point
):
    def broken(*args, **kwargs):
        raise RuntimeError("PRIVATE_SECRET")

    monkeypatch.setattr(server, failure_point, broken)
    monkeypatch.setattr(server, "_run", lambda *_: False)
    with pytest.raises(SystemExit) as error:
        server.main()
    assert error.value.code == "SERVER_LOGGING_UNAVAILABLE"
    assert error.value.__suppress_context__ is True
    assert capsys.readouterr() == ("", "")


def test_real_uvicorn_config_is_closed_and_does_not_bind(monkeypatch, safe_logs):
    configurations = []

    def run(instance):
        configurations.append(instance.config)
        instance.started = True
        instance.lifespan = SimpleNamespace()

    monkeypatch.setattr(uvicorn.Server, "run", run)
    assert server._run("127.0.0.1", 8037) is True
    config = configurations[0]
    assert config.app == "laicai.main:app"
    assert config.host == "127.0.0.1" and config.port == 8037
    assert config.log_config is None and config.log_level is None
    assert config.access_log is False and config.proxy_headers is False
    assert config.lifespan == "on" and config.ws == "none"
    assert config.reload is False and config.workers == 1


def test_startup_installs_asyncio_handler_and_reports_started_state(monkeypatch, safe_logs):
    async def startup(instance, sockets=None):
        assert asyncio.get_running_loop().get_exception_handler() is safe_asyncio_exception_handler
        instance.started = True
        instance.lifespan = SimpleNamespace()

    async def serve(instance, sockets=None):
        await instance.startup(sockets=sockets)

    def run(instance):
        asyncio.run(instance.serve())

    monkeypatch.setattr(uvicorn.Server, "serve", serve)
    monkeypatch.setattr(uvicorn.Server, "startup", startup)
    monkeypatch.setattr(uvicorn.Server, "run", run)
    assert server._run("127.0.0.1", 8000) is True
    assert [json.loads(line)["event"] for line in safe_logs.getvalue().splitlines()] == [
        "server_started"
    ]
