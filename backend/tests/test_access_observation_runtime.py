"""A cancelled asyncio waiter is never evidence that its actual offload has stopped."""

import asyncio
import threading
from types import SimpleNamespace

import pytest
from test_access_control import config

from laicai.main import create_app
from laicai.platform.access_observation_runtime import AccessObservationRuntime, run_access_task
from laicai.platform.sensitive_access_capture import CaptureContext


def test_explicit_asyncio_cancel_keeps_original_worker_owned_through_lifespan_exit(monkeypatch):
    started, release = threading.Event(), threading.Event()
    observations = []
    monkeypatch.setattr("laicai.platform.runtime_identity.freeze_identity", lambda *_: None)
    app = create_app(config())

    def actual():
        started.set()
        assert release.wait(2)
        app.state.access_audit_cleanup_confirmed = False
        observations.append("actual_completed")

    async def run():
        lifetime = app.router.lifespan_context(app)
        await lifetime.__aenter__()
        context = CaptureContext(False, None, None, app.state)
        waiter = asyncio.create_task(run_access_task(context, actual))
        assert await asyncio.to_thread(started.wait, 1)
        waiter.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiter
        closing = asyncio.create_task(lifetime.__aexit__(None, None, None))
        # Wait for the closing latch, rather than assume one loop tick runs drain.
        for _ in range(100):
            if app.state.access_observation_runtime._closing:
                break
            await asyncio.sleep(0)
        assert app.state.access_observation_runtime._closing
        assert not closing.done() and observations == []
        assert app.state.local_shutdown_state["engine_cleanup_confirmed"] is False
        release.set()
        await closing
        assert observations == ["actual_completed"]
        assert app.state.local_shutdown_state["engine_cleanup_confirmed"] is False
        with pytest.raises(RuntimeError, match="ACCESS_OBSERVATION_CLOSING"):
            app.state.access_observation_runtime.begin()

    try:
        asyncio.run(run())
    finally:
        release.set()


def test_queued_never_completed_owner_cannot_be_declared_drained(monkeypatch):
    runtime = AccessObservationRuntime()
    token = runtime.begin()
    runtime.close()
    # A closed deterministic clock exercises expiry without sleeping or changing
    # the production 10-second budget.
    clock = iter([100, 110])
    monkeypatch.setattr(
        "laicai.platform.access_observation_runtime.time.monotonic", lambda: next(clock)
    )
    assert runtime.drain() is False
    runtime.finish(token)
    monkeypatch.undo()
    assert runtime.drain() is True


def test_whole_original_callback_failure_releases_only_its_lease():
    runtime = AccessObservationRuntime()
    state = SimpleNamespace(access_observation_runtime=runtime)
    original = ValueError("closed failure")

    def actual():
        raise original

    async def run():
        with pytest.raises(ValueError) as result:
            await run_access_task(CaptureContext(False, None, None, state), actual)
        assert result.value is original
        runtime.close()
        assert runtime.drain() is True

    asyncio.run(run())


def test_primary_auth_failure_survives_secondary_observation_cleanup_failure(monkeypatch):
    runtime = AccessObservationRuntime()
    state = SimpleNamespace(access_observation_runtime=runtime, access_audit_cleanup_confirmed=True)
    original = ValueError("closed original")

    def fail_finish(_token):
        raise RuntimeError("closed secondary")

    monkeypatch.setattr(runtime, "finish", fail_finish)

    def actual():
        raise original

    async def run():
        with pytest.raises(ValueError) as result:
            await run_access_task(CaptureContext(False, None, None, state), actual)
        assert result.value is original
        assert state.access_audit_cleanup_confirmed is False

    asyncio.run(run())


def test_new_lifespan_cannot_adopt_unfinished_old_access_work():
    app = create_app(config())
    old = app.state.access_observation_runtime
    token = old.begin()
    app.state.access_audit_cleanup_confirmed = False

    async def run():
        with pytest.raises(RuntimeError, match="API_PREVIOUS_ACCESS_UNCONFIRMED"):
            async with app.router.lifespan_context(app):
                pytest.fail("old work must not be adopted by a new lifespan")
        assert app.state.access_observation_runtime is old
        assert app.state.access_audit_cleanup_confirmed is False

    try:
        asyncio.run(run())
    finally:
        old.finish(token)
