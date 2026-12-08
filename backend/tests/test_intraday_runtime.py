"""Actual child-thread drain, default-off and independent sixty-second scheduling."""

import asyncio
import threading
from types import SimpleNamespace

import pytest

from laicai.market import intraday_collector as collector


def settings(enabled=True):
    return SimpleNamespace(
        intraday_monitor_enabled=enabled,
        intraday_source_url="http://127.0.0.1:8080/quotes" if enabled else None,
    )


def test_default_off_has_no_http_or_database_activity(monkeypatch):
    monkeypatch.setattr(
        collector, "collect_once", lambda *_: pytest.fail("disabled monitor must not collect")
    )
    asyncio.run(collector.run_collector(None, settings(False)))


def test_cancel_waits_for_actual_thread_and_transaction_exit(monkeypatch):
    entered, release, finished = threading.Event(), threading.Event(), threading.Event()

    def collect(*_):
        entered.set()
        assert release.wait(3)
        finished.set()

    monkeypatch.setattr(collector, "collect_once", collect)

    async def scenario():
        task = asyncio.create_task(collector.run_collector(object(), settings()))
        try:
            assert await asyncio.to_thread(entered.wait, 1)
            task.cancel()
            await asyncio.sleep(0)
            task.cancel()
            await asyncio.sleep(0)
            assert not task.done()
            assert not finished.is_set()
        finally:
            release.set()
            with pytest.raises(asyncio.CancelledError):
                await task
        assert finished.is_set()

    asyncio.run(scenario())


def test_normal_cycle_uses_full_five_minute_sleep(monkeypatch):
    calls, waits = [], []
    monkeypatch.setattr(collector, "collect_once", lambda *_: calls.append("collected"))

    async def stop_at_sleep(seconds):
        waits.append(seconds)
        raise asyncio.CancelledError

    monkeypatch.setattr(collector.asyncio, "sleep", stop_at_sleep)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(collector.run_collector(object(), settings()))
    assert calls == ["collected"]
    assert waits == [300]
