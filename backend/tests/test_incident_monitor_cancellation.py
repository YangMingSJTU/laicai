"""Finite monitor cancellation regressions; no database, socket or server process."""

import asyncio
from datetime import UTC, datetime
from threading import Event
from types import SimpleNamespace

import pytest

from laicai.platform import incident_monitor as monitor
from laicai.platform.incident_monitor_schemas import PublicationResult
from laicai.platform.incident_monitor_state import MonitorRuntime

NOW = datetime(2026, 10, 19, 8, tzinfo=UTC)
DATABASE = "a" * 64
CANARY = "PRIVATE_MONITOR_EXCEPTION"


@pytest.fixture(autouse=True)
def no_database_delivery_in_cancellation_unit_tests(monkeypatch):
    monkeypatch.setattr(
        monitor,
        "_consume",
        lambda *_: {
            "status": "recorded",
            "consumed": 0,
            "observations": 0,
            "ignored": 0,
            "has_more": False,
        },
    )


def runtime():
    return MonitorRuntime(object(), enabled=True, clock=lambda: NOW, monotonic=lambda: 1.0)


def receipt():
    return PublicationResult(
        contract="platform-incident-publication/v2",
        status="recorded",
        database_context=DATABASE,
        source_checked_at=NOW,
        recorded_at=NOW,
        scope_results={"real": "sampled", "fixture": "sampled"},
        delivery_results={"real": "no_pending", "fixture": "no_pending"},
        observations=0,
    ).model_dump()


def bounded_asyncio(*, loop=None, cancel_first=False):
    """A regression must fail after finite shields, not monopolize the event loop."""
    calls = []

    def shield(running):
        calls.append(running)
        if len(calls) > 8:
            # pytest's failure is outside Exception, so the production retry
            # branch cannot turn this test safeguard into a 60-second sleep.
            pytest.fail("TERMINAL_MONITOR_EXECUTOR_WAS_BUSY_LOOPED")
        if cancel_first and len(calls) == 1:
            raise asyncio.CancelledError
        return asyncio.shield(running)

    namespace = SimpleNamespace(**{**vars(asyncio), "shield": shield})
    if loop is not None:
        namespace.get_running_loop = lambda: loop
    return namespace, calls


@pytest.mark.parametrize("kind", ["cancelled_future", "cancelled_producer"])
def test_terminal_executor_cancellation_stops_once_without_claiming_publication(monkeypatch, kind):
    async def scenario():
        state = runtime()
        future = asyncio.get_running_loop().create_future()
        if kind == "cancelled_future":
            # No OS thread exists in this double. Cancelling a private Future
            # is not used as proof that a separately running thread has ended.
            future.cancel()
        else:
            future.set_exception(asyncio.CancelledError())
            assert not future.cancelled()

        def submit(_executor, _function, _engine, _settings, received, cycle):
            assert received is state and cycle == 1
            if kind == "cancelled_producer":
                assert state.enter(cycle)
            return future

        namespace, calls = bounded_asyncio(loop=SimpleNamespace(run_in_executor=submit))
        monkeypatch.setattr(monitor, "asyncio", namespace)
        with pytest.raises(asyncio.CancelledError):
            await monitor.run_monitor(state.engine, object(), state)
        assert len(calls) == 1
        status = state.read(scope="fixture", database=DATABASE)
        assert status.state == "stopped" and status.attempt.outcome == "failed"
        assert status.attempt.finished_at == NOW and status.last_commit is None
        assert (status.attempt.started_at is None) == (kind == "cancelled_future")

    asyncio.run(scenario())


def test_actual_executor_producer_cancel_propagates_without_terminal_busy_loop(monkeypatch):
    state = runtime()
    finished = Event()

    def publish(*_):
        finished.set()
        raise asyncio.CancelledError

    namespace, calls = bounded_asyncio()
    monkeypatch.setattr(monitor, "asyncio", namespace)
    monkeypatch.setattr(monitor, "publish_once", publish)

    async def scenario():
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(monitor.run_monitor(state.engine, object(), state), timeout=2)
        assert finished.is_set() and len(calls) == 1
        status = state.read(scope="fixture", database=DATABASE)
        assert status.state == "stopped" and status.attempt.outcome == "failed"
        assert status.attempt.started_at == status.attempt.finished_at == NOW
        assert status.last_commit is None

    asyncio.run(scenario())


@pytest.mark.parametrize("outcome", ["recorded", "failed"])
def test_done_result_racing_external_cancel_keeps_actual_result_and_still_stops(
    monkeypatch, outcome, caplog
):
    async def scenario():
        state = runtime()
        future = asyncio.get_running_loop().create_future()
        if outcome == "recorded":
            future.set_result(receipt())
        else:
            future.set_exception(RuntimeError(CANARY))

        def submit(_executor, _function, _engine, _settings, received, cycle):
            assert received is state and state.enter(cycle)
            return future

        namespace, calls = bounded_asyncio(
            loop=SimpleNamespace(run_in_executor=submit), cancel_first=True
        )
        monkeypatch.setattr(monitor, "asyncio", namespace)
        with pytest.raises(asyncio.CancelledError):
            await monitor.run_monitor(state.engine, object(), state)
        assert len(calls) == 2
        status = state.read(scope="fixture", database=DATABASE)
        assert status.state == "stopped" and status.attempt.outcome == outcome
        assert (status.last_commit is not None) == (outcome == "recorded")
        assert CANARY not in caplog.text

    asyncio.run(scenario())


@pytest.mark.parametrize("outcome", ["recorded", "failed", "cancelled"])
def test_repeated_external_cancel_drains_real_thread_before_stopped(monkeypatch, outcome, caplog):
    state = runtime()
    started, release, finished = Event(), Event(), Event()

    def publish(*_):
        started.set()
        try:
            assert release.wait(3), "test must release its own finite executor thread"
            assert state.read(scope="fixture", database=DATABASE).state == "stopping"
            if outcome == "failed":
                raise RuntimeError(CANARY)
            if outcome == "cancelled":
                raise asyncio.CancelledError
            return receipt()
        finally:
            finished.set()

    namespace, _calls = bounded_asyncio()
    monkeypatch.setattr(monitor, "asyncio", namespace)
    monkeypatch.setattr(monitor, "publish_once", publish)

    async def scenario():
        task = asyncio.create_task(monitor.run_monitor(state.engine, object(), state))
        try:
            assert await asyncio.to_thread(started.wait, 1)
            for _ in range(2):
                task.cancel()
                await asyncio.sleep(0)
                status = state.read(scope="fixture", database=DATABASE)
                assert status.state == "stopping" and status.attempt.outcome == "running"
                assert not task.done() and not finished.is_set()
                assert status.attempt.finished_at is None and status.last_commit is None
        finally:
            release.set()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(task, 2)
        assert finished.is_set() and task.cancelled()
        status = state.read(scope="fixture", database=DATABASE)
        assert status.state == "stopped"
        assert status.attempt.outcome == ("recorded" if outcome == "recorded" else "failed")
        assert status.attempt.started_at == status.attempt.finished_at == NOW
        assert (status.last_commit is not None) == (outcome == "recorded")
        assert CANARY not in caplog.text

    asyncio.run(scenario())
