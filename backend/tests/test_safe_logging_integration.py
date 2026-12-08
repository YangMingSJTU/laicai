"""Actual installed Uvicorn/ASGI/logging composition, with no bound sockets or DB."""

import asyncio
import json
import logging
import signal
import sys
from contextlib import asynccontextmanager

import h11
import pytest
import uvicorn
from safe_logging_support import safe_logs as _safe_logs
from starlette.responses import JSONResponse
from test_http_safety import Transport, protected_app, scope
from uvicorn import Config
from uvicorn.lifespan.on import LifespanOn
from uvicorn.protocols.http.flow_control import FlowControl
from uvicorn.protocols.http.h11_impl import RequestResponseCycle

from laicai.platform.http_safety import HttpSafetyMiddleware
from laicai.platform.safe_logging import safe_asyncio_exception_handler

safe_logs = _safe_logs
CANARY = "PRIVATE_COMPOSED_postgresql://username:password@host/database?token=SECRET"


def rows(stream):
    return [json.loads(line) for line in stream.getvalue().splitlines()]


def assert_closed_output(stream):
    output = stream.getvalue()
    assert CANARY not in output
    assert "PRIVATE_" not in output and "Traceback" not in output
    for row in rows(stream):
        assert set(row) <= {"time", "level", "event", "method", "status", "request_id"}


def test_actual_uvicorn_config_access_last_resort_red_green(monkeypatch, safe_logs, capsys):
    # This actual Config disables propagation after the safe root was installed.
    Config(lambda: None, log_config=None, access_log=False)
    access = logging.getLogger("uvicorn.access")
    assert not access.handlers and access.propagate is False
    # Reproduce the former hole with Python's original fallback, then restore
    # the installed production fallback before the positive assertion.
    with monkeypatch.context() as patch:
        patch.setattr(logging, "lastResort", logging._StderrHandler())
        access.error(CANARY)
        assert CANARY in capsys.readouterr().err
    access.error(CANARY)
    assert capsys.readouterr() == ("", "")
    assert rows(safe_logs)[-1]["event"] == "process_diagnostic"
    assert_closed_output(safe_logs)


def test_logger_created_after_configuration_with_no_propagation_uses_safe_fallback(
    safe_logs, capsys
):
    isolated = logging.getLogger("isolated.after.bootstrap")
    isolated.handlers.clear()
    isolated.propagate = False
    isolated.error(CANARY, exc_info=(RuntimeError, RuntimeError(CANARY), None))
    assert capsys.readouterr() == ("", "")
    assert rows(safe_logs)[-1] == {
        **rows(safe_logs)[-1],
        "event": "process_diagnostic",
        "level": "ERROR",
    }
    assert_closed_output(safe_logs)


@pytest.mark.parametrize("phase", ["success", "before_headers", "partial_body"])
def test_real_h11_cycle_and_real_safe_sink_never_output_raw_request_or_original_exception(
    safe_logs, phase
):
    async def app(request_scope, receive, send):
        if phase == "before_headers":
            raise RuntimeError(CANARY)
        if phase == "success":
            await JSONResponse({"safe": True})(request_scope, receive, send)
            return
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"part", "more_body": True})
        raise RuntimeError(CANARY)

    async def scenario():
        config = Config(
            HttpSafetyMiddleware(app),
            log_config=None,
            access_log=False,
            proxy_headers=False,
            ws="none",
            http="h11",
        )
        config.load()
        connection = h11.Connection(h11.SERVER)
        connection.receive_data(
            b"GET /PRIVATE_PATH_SENTINEL?token=PRIVATE_QUERY_SENTINEL HTTP/1.1\r\n"
            b"Host: testserver\r\n\r\n"
        )
        assert isinstance(connection.next_event(), h11.Request)
        assert isinstance(connection.next_event(), h11.EndOfMessage)
        transport = Transport()
        cycle = RequestResponseCycle(
            scope=scope(),
            conn=connection,
            transport=transport,
            flow=FlowControl(transport),
            logger=logging.getLogger("uvicorn.error"),
            access_logger=logging.getLogger("uvicorn.access"),
            access_log=logging.getLogger("uvicorn.access").hasHandlers(),
            default_headers=[],
            message_event=asyncio.Event(),
            on_response=lambda: None,
        )
        cycle.more_body = False
        cycle.message_event.set()
        await cycle.run_asgi(config.loaded_app)
        return cycle, transport

    cycle, transport = asyncio.run(scenario())
    assert b"PRIVATE_" not in transport.data
    if phase == "partial_body":
        assert transport.closed and not cycle.response_complete
        assert [row["event"] for row in rows(safe_logs)] == ["http_aborted", "process_diagnostic"]
    else:
        assert cycle.response_complete
        assert rows(safe_logs)[-1]["event"] == (
            "http_completed" if phase == "success" else "http_failed"
        )
    assert_closed_output(safe_logs)


@pytest.mark.parametrize("phase", ["startup", "shutdown"])
def test_actual_starlette_uvicorn_lifespan_failed_state_and_output_are_both_safe(safe_logs, phase):
    @asynccontextmanager
    async def lifespan(_app):
        if phase == "startup":
            raise RuntimeError(CANARY)
        yield
        raise RuntimeError(CANARY)

    async def scenario():
        config = Config(
            protected_app(lifespan=lifespan),
            log_config=None,
            access_log=False,
            lifespan="on",
            ws="none",
        )
        lifecycle = LifespanOn(config)
        await lifecycle.startup()
        if phase == "shutdown":
            await lifecycle.shutdown()
        await asyncio.sleep(0)
        return lifecycle

    lifecycle = asyncio.run(scenario())
    assert lifecycle.should_exit
    assert lifecycle.startup_failed is (phase == "startup")
    assert lifecycle.shutdown_failed is (phase == "shutdown")
    assert any(row["event"] == "lifespan_failed" for row in rows(safe_logs))
    assert_closed_output(safe_logs)


def test_actual_asyncio_unretrieved_task_uses_static_handler_without_error_repr(safe_logs):
    class PrivateError(RuntimeError):
        def __repr__(self):
            raise AssertionError("asyncio must not repr the original exception")

        def __str__(self):
            raise AssertionError("asyncio must not stringify the original exception")

    async def scenario():
        loop = asyncio.get_running_loop()
        loop.set_exception_handler(safe_asyncio_exception_handler)

        async def fail():
            raise PrivateError(CANARY)

        task = asyncio.create_task(fail(), name=CANARY)
        await asyncio.sleep(0)
        # Dropping the completed task invokes loop.call_exception_handler with
        # the real exception/task context, not a synthetic logging record.
        del task
        await asyncio.sleep(0)

    asyncio.run(scenario())
    assert [row["event"] for row in rows(safe_logs)] == ["process_diagnostic"]
    assert_closed_output(safe_logs)


def test_launcher_treats_actual_uvicorn_shutdown_lifespan_failure_as_nonzero_exit(
    monkeypatch, safe_logs, capsys
):
    from laicai import server

    @asynccontextmanager
    async def lifespan(_app):
        yield
        raise RuntimeError(CANARY)

    def no_listener_run(instance):
        async def scenario():
            instance.config.app = protected_app(lifespan=lifespan)
            instance.config.load()
            instance.lifespan = LifespanOn(instance.config)
            await instance.lifespan.startup()
            instance.started = True
            instance.servers = []
            # Use the real shutdown method, not a mock of its failure flags.
            await uvicorn.Server.shutdown(instance)
            assert instance.lifespan.shutdown_failed and instance.lifespan.should_exit

        asyncio.run(scenario())

    monkeypatch.setattr(uvicorn.Server, "run", no_listener_run)
    monkeypatch.setattr(server, "configure_safe_logging", lambda: None)
    monkeypatch.setattr(sys, "argv", ["laicai.server"])
    with pytest.raises(SystemExit) as caught:
        server.main()
    assert caught.value.code == 1
    assert "server_failed" in [row["event"] for row in rows(safe_logs)]
    assert "server_stopped" not in [row["event"] for row in rows(safe_logs)]
    assert capsys.readouterr() == ("", "")
    assert_closed_output(safe_logs)


def test_sigint_after_actual_failed_shutdown_must_not_override_failure_as_clean_stop(
    monkeypatch, safe_logs, capsys
):
    from laicai import server

    @asynccontextmanager
    async def lifespan(_app):
        yield
        raise RuntimeError(CANARY)

    async def no_listener_startup(instance, sockets=None):
        await instance.lifespan.startup()
        instance.started = True
        instance.servers = []
        # Simulate Uvicorn's received signal state, never send an OS signal.
        instance._captured_signals.append(signal.SIGINT)
        instance.should_exit = True

    def simulated_signal(sig):
        assert sig == signal.SIGINT
        raise KeyboardInterrupt

    monkeypatch.setattr(Config, "load_app", lambda _config: protected_app(lifespan=lifespan))
    monkeypatch.setattr(uvicorn.Server, "startup", no_listener_startup)
    monkeypatch.setattr(signal, "raise_signal", simulated_signal)
    monkeypatch.setattr(server, "configure_safe_logging", lambda: None)
    monkeypatch.setattr(sys, "argv", ["laicai.server"])
    # Actual Server.run -> serve -> _serve -> shutdown -> capture_signals path;
    # startup is the only stub, and no listener is created.
    with pytest.raises(SystemExit) as caught:
        server.main()
    assert caught.value.code == 1
    assert "lifespan_failed" in [row["event"] for row in rows(safe_logs)]
    assert "server_failed" in [row["event"] for row in rows(safe_logs)]
    assert "server_stopped" not in [row["event"] for row in rows(safe_logs)]
    assert capsys.readouterr() == ("", "")
    assert_closed_output(safe_logs)
