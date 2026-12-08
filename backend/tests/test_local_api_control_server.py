"""Exercise the normal SafeServer hooks with fake Uvicorn lifecycle, no listener."""

import asyncio
from types import SimpleNamespace

import pytest
import uvicorn

from laicai import main, server
from laicai.platform import local_control as control


@pytest.mark.parametrize("attach_failure", [False, True])
def test_controlled_startup_never_takes_uvicorn_early_return_before_shutdown(
    monkeypatch, attach_failure
):
    events = []
    application = object()
    monkeypatch.setattr(main, "app", application)
    monkeypatch.setattr(server, "_event", lambda event: events.append(event))

    class Controller:
        failure = None

        def __init__(self, path, *, host, port):
            assert (path, host, port) == ("private-directory", "127.0.0.1", 8049)

        def started(self, app):
            assert app is application
            events.append("control-ready")
            if attach_failure:
                raise control.ControlError()

        def poll(self):
            events.append("control-poll")
            return True

        def finish(self, instance, app):
            assert app is application and instance.finished is True
            assert instance.config.timeout_graceful_shutdown is None
            assert events.index("lifespan-finished") < len(events)
            if self.failure is not None:
                raise control.ControlError()
            events.append("checkpoint")

    async def startup(instance, sockets=None):
        instance.started = True
        instance.lifespan = SimpleNamespace(
            startup_failed=False, shutdown_failed=False, error_occurred=False
        )

    async def tick(instance, counter):
        assert counter == 0
        return instance.should_exit

    def run(instance):
        async def exercise():
            await instance.startup()
            assert instance.should_exit is False  # Real Uvicorn checks this here.
            assert await instance.on_tick(0) is True
            events.append("lifespan-finished")
            instance.finished = True

        asyncio.run(exercise())

    monkeypatch.setattr(control, "ServerControl", Controller)
    monkeypatch.setattr(uvicorn.Server, "startup", startup)
    monkeypatch.setattr(uvicorn.Server, "on_tick", tick)
    monkeypatch.setattr(uvicorn.Server, "run", run)
    assert server._run("127.0.0.1", 8049, "private-directory") is not attach_failure
    assert events[:3] == ["control-ready", "server_started", "control-poll"]
    assert ("checkpoint" in events) is not attach_failure
