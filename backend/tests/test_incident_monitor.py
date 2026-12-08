"""Real asyncio/executor lifecycle with no database or server process."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from threading import Event
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from laicai import main
from laicai.platform import incident_monitor as monitor
from laicai.platform.config import Settings
from laicai.platform.incident_monitor_schemas import PublicationResult


@pytest.fixture(autouse=True)
def no_delivery_database_in_executor_unit_tests(monkeypatch):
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


def busy():
    return PublicationResult(
        contract="platform-incident-publication/v2",
        status="busy",
        database_context=None,
        source_checked_at=None,
        recorded_at=None,
        scope_results={},
        delivery_results={},
        observations=0,
    ).model_dump()


def test_later_scoped_snapshot_not_aggregate_backlog_owns_delivery_projection(monkeypatch):
    events = []
    sample = PublicationResult(
        contract="platform-incident-publication/v2",
        status="recorded",
        database_context="a" * 64,
        source_checked_at=datetime(2026, 10, 19, tzinfo=UTC),
        recorded_at=datetime(2026, 10, 19, tzinfo=UTC),
        scope_results={"real": "sampled", "fixture": "sampled"},
        delivery_results={"real": "no_pending", "fixture": "pending"},
        observations=2,
    ).model_dump()

    def consume(*_):
        events.append("delivery")
        return {"status": "recorded", "observations": 3, "has_more": True}

    def publish(*_):
        events.append("sampling")
        return sample

    monkeypatch.setattr(monitor, "_consume", consume)
    monkeypatch.setattr(monitor, "publish_once", publish)
    result = monitor._publish(object(), object(), Runtime(), 1)
    assert events == ["delivery", "sampling"]
    assert result["observations"] == 5
    assert result["scope_results"] == {"real": "sampled", "fixture": "sampled"}
    assert result["delivery_results"] == {"real": "no_pending", "fixture": "pending"}


def test_busy_or_failed_delivery_does_not_run_sampling(monkeypatch):
    sample = Mock(side_effect=AssertionError("sampling must not run"))
    monkeypatch.setattr(monitor, "publish_once", sample)
    monkeypatch.setattr(monitor, "_consume", lambda *_: {"status": "busy"})
    assert monitor._publish(object(), object(), Runtime(), 1) == busy()
    monkeypatch.setattr(monitor, "_consume", Mock(side_effect=RuntimeError("static failure")))
    with pytest.raises(RuntimeError, match="static failure"):
        monitor._publish(object(), object(), Runtime(), 1)
    sample.assert_not_called()


class Runtime:
    def __init__(self):
        self.events = []
        self.cycle = 0
        self.allow_entry = self.allow_finish = True

    def queue(self):
        self.cycle += 1
        self.events.append(("queued", self.cycle))
        return self.cycle

    def enter(self, cycle):
        self.events.append(("entered", cycle))
        return self.allow_entry

    def finish(self, cycle, result):
        self.events.append(("finished", cycle, result))
        return self.allow_finish

    def fail(self, cycle):
        self.events.append(("failed", cycle))

    def stopping(self):
        self.events.append(("stopping",))

    def stopped(self):
        self.events.append(("stopped",))


def test_cancel_retains_inflight_thread_until_it_really_finishes(monkeypatch):
    started, release, finished = Event(), Event(), Event()
    runtime = Runtime()

    def publish(engine, settings):
        started.set()
        assert release.wait(2), "test must release its own thread"
        finished.set()
        return busy()

    monkeypatch.setattr(monitor, "publish_once", publish)

    async def scenario():
        task = asyncio.create_task(monitor.run_monitor(object(), object(), runtime))
        try:
            assert await asyncio.to_thread(started.wait, 1)
            task.cancel()
            await asyncio.sleep(0.01)
            assert not task.done() and not finished.is_set()
            assert ("stopping",) in runtime.events and ("stopped",) not in runtime.events
            task.cancel()  # Repeated shutdown cancellation must not release early.
            await asyncio.sleep(0.01)
            assert not task.done()
        finally:
            release.set()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(task, 2)
        assert finished.is_set()
        assert runtime.events[-1] == ("stopped",)
        assert [event[0] for event in runtime.events].count("finished") == 1
        assert runtime.events.index(("finished", 1, busy())) < runtime.events.index(("stopped",))

    asyncio.run(scenario())


def test_source_exception_is_static_and_next_cycle_is_finite(monkeypatch, caplog):
    calls = []
    runtime = Runtime()

    def fail(*_):
        calls.append("publish")
        raise RuntimeError("SECRET_PASSWORD https://private-host/source")

    async def sleep(seconds):
        assert seconds == 60
        calls.append("sleep")
        raise asyncio.CancelledError

    monkeypatch.setattr(monitor, "publish_once", fail)
    monkeypatch.setattr(monitor.asyncio, "sleep", sleep)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(monitor.run_monitor(object(), object(), runtime))
    assert calls == ["publish", "sleep"]
    assert "SECRET_PASSWORD" not in caplog.text and "private-host" not in caplog.text
    assert ("failed", 1) in runtime.events
    assert all(event[0] != "finished" for event in runtime.events)
    assert runtime.events[-1] == ("stopped",)


@pytest.mark.parametrize("enabled", [False, True])
def test_api_monitor_is_opt_in_and_stops_before_engine_disposal(monkeypatch, enabled):
    events = []
    entered = Event()

    class Engine:
        def dispose(self):
            events.append("dispose")

    engine = Engine()
    monkeypatch.setattr(main, "create_database_engine", lambda _: engine)
    # This lifecycle double has no SQLAlchemy event dispatch; assert the new integration seam.
    install_actor = Mock()
    monkeypatch.setattr(main, "install_actor_context", install_actor)

    async def run(received, settings, runtime):
        assert received is engine and settings.incident_monitor_enabled is True
        assert runtime is not None
        events.append("monitor_start")
        entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            events.append("monitor_stop")

    monkeypatch.setattr(monitor, "run_monitor", run)
    config = Settings(
        database_url=SecretStr("postgresql+psycopg://laicai@127.0.0.1/laicai_test_monitor"),
        incident_monitor_enabled=enabled,
    )
    with TestClient(main.create_app(config)):
        if enabled:
            assert entered.wait(1)
        else:
            assert not entered.is_set()
    install_actor.assert_called_once_with(engine)
    assert events == (["monitor_start", "monitor_stop", "dispose"] if enabled else ["dispose"])


def test_only_actual_executor_entry_can_publish_and_finish(monkeypatch):
    runtime = Runtime()
    returned = busy()

    def publish(*_):
        assert runtime.events == [("queued", 1), ("entered", 1)]
        return returned

    async def sleep(seconds):
        assert seconds == 60
        assert runtime.events[-1] == ("finished", 1, returned)
        raise asyncio.CancelledError

    monkeypatch.setattr(monitor, "publish_once", publish)
    monkeypatch.setattr(monitor.asyncio, "sleep", sleep)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(monitor.run_monitor(object(), object(), runtime))
    assert runtime.events == [
        ("queued", 1),
        ("entered", 1),
        ("finished", 1, returned),
        ("stopping",),
        ("stopped",),
    ]


def test_rejected_entry_never_calls_publication(monkeypatch):
    runtime = Runtime()
    runtime.allow_entry = False
    publish = Mock(side_effect=AssertionError("No rejected-cycle publication"))

    async def sleep(_):
        raise asyncio.CancelledError

    monkeypatch.setattr(monitor, "publish_once", publish)
    monkeypatch.setattr(monitor.asyncio, "sleep", sleep)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(monitor.run_monitor(object(), object(), runtime))
    publish.assert_not_called()
    assert ("failed", 1) in runtime.events
    assert all(event[0] != "finished" for event in runtime.events)


def test_executor_submission_failure_is_not_fabricated_entry(monkeypatch, caplog):
    runtime = Runtime()

    async def sleep(_):
        raise asyncio.CancelledError

    async def scenario():
        loop = asyncio.get_running_loop()
        monkeypatch.setattr(
            loop, "run_in_executor", Mock(side_effect=RuntimeError("PRIVATE_EXECUTOR"))
        )
        await monitor.run_monitor(object(), object(), runtime)

    monkeypatch.setattr(monitor.asyncio, "sleep", sleep)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(scenario())
    assert runtime.events == [("queued", 1), ("failed", 1), ("stopping",), ("stopped",)]
    assert "PRIVATE_EXECUTOR" not in caplog.text


def test_queued_cancel_drains_its_future_actual_entry_before_stopped(monkeypatch):
    runtime = Runtime()
    occupied, release, published = Event(), Event(), Event()

    def occupy():
        occupied.set()
        assert release.wait(2)

    def publish(*_):
        published.set()
        return busy()

    async def scenario():
        pool = ThreadPoolExecutor(max_workers=1)
        loop = asyncio.get_running_loop()
        loop.set_default_executor(pool)
        blocking = loop.run_in_executor(None, occupy)
        assert occupied.wait(1)
        task = asyncio.create_task(monitor.run_monitor(object(), object(), runtime))
        try:
            await asyncio.sleep(0.01)
            assert runtime.events == [("queued", 1)]
            task.cancel()
            await asyncio.sleep(0.01)
            assert ("stopping",) in runtime.events and ("stopped",) not in runtime.events
            assert not published.is_set() and not task.done()
        finally:
            release.set()
            await blocking
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(task, 2)
        assert published.is_set()
        assert runtime.events.index(("entered", 1)) > runtime.events.index(("stopping",))
        assert runtime.events[-1] == ("stopped",)

    monkeypatch.setattr(monitor, "publish_once", publish)
    asyncio.run(scenario())


def test_rejected_finish_is_failed_not_a_successful_current_cycle(monkeypatch):
    runtime = Runtime()
    runtime.allow_finish = False

    async def sleep(_):
        raise asyncio.CancelledError

    monkeypatch.setattr(monitor, "publish_once", lambda *_: busy())
    monkeypatch.setattr(monitor.asyncio, "sleep", sleep)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(monitor.run_monitor(object(), object(), runtime))
    assert runtime.events.index(("failed", 1)) > runtime.events.index(("finished", 1, busy()))
    assert runtime.events[-1] == ("stopped",)


@pytest.mark.parametrize("outcome", ["sampled", "unavailable"])
def test_actual_runtime_keeps_scope_result_even_after_cancelled_controller_drains(
    monkeypatch, outcome
):
    from laicai.platform.incident_monitor_state import MonitorRuntime

    now = datetime(2026, 10, 16, 8, tzinfo=UTC)
    database = "a" * 64
    runtime = MonitorRuntime(object(), enabled=True, clock=lambda: now, monotonic=lambda: 1.0)
    receipt = PublicationResult(
        contract="platform-incident-publication/v2",
        status="recorded",
        database_context=database,
        source_checked_at=now,
        recorded_at=now,
        scope_results={"real": "sampled", "fixture": outcome},
        delivery_results={"real": "no_pending", "fixture": "no_pending"},
        observations=0,
    ).model_dump()

    async def sleep(_):
        raise asyncio.CancelledError

    monkeypatch.setattr(monitor, "publish_once", lambda *_: receipt)
    monkeypatch.setattr(monitor.asyncio, "sleep", sleep)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(monitor.run_monitor(runtime.engine, object(), runtime))
    status = runtime.read(scope="fixture", database=database)
    assert status.state == "stopped"
    assert status.attempt.outcome == ("recorded" if outcome == "sampled" else "source_unavailable")
    assert status.last_commit.source_outcome == outcome
    assert status.last_commit.confirmed_at == now


def test_next_cycle_is_never_enqueued_before_the_previous_return_is_recorded(monkeypatch):
    runtime = Runtime()
    sleeps = []

    async def sleep(seconds):
        assert seconds == 60
        sleeps.append(runtime.cycle)
        assert runtime.events[-1] == ("finished", runtime.cycle, busy())
        if len(sleeps) == 2:
            raise asyncio.CancelledError

    monkeypatch.setattr(monitor, "publish_once", lambda *_: busy())
    monkeypatch.setattr(monitor.asyncio, "sleep", sleep)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(monitor.run_monitor(object(), object(), runtime))
    assert sleeps == [1, 2]
    assert runtime.events.index(("finished", 1, busy())) < runtime.events.index(("queued", 2))
