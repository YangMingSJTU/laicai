"""Owned TEST files only: scheduling, unknown attempts and cooperative shutdown."""

import asyncio
import hashlib
import threading
from datetime import timedelta
from uuid import uuid4

import pytest
from test_opportunities import DOCUMENT, NOW, review, source

from laicai.market import opportunities_runtime as runtime
from laicai.market import opportunities_service as service
from laicai.market import opportunities_store as store
from laicai.market.opportunities_contract import canonical


def initialized(tmp_path, *, populated=False):
    root = tmp_path / "test-opportunities"
    store.initialize(root, test=True)
    permission = review()
    receipt = service.register_review(
        root, permission, {"test.txt": DOCUMENT}, operator_approved=True, now=NOW
    )
    if populated:
        service.import_snapshot(
            root, canonical(source()).encode(), request_id=str(uuid4()), now=NOW
        )
    return root, {
        "contract": runtime.CONTRACT,
        "root": str(root),
        "source_id": runtime.SOURCE_ID,
        "review_id": receipt["review_id"],
        "universe": "sse50",
        "collect_after_local": "18:30",
        "collection_enabled": True,
    }


def test_unknown_daily_attempt_is_durable_and_restart_does_not_retry(tmp_path):
    root, config = initialized(tmp_path)
    calls = []

    def failed(*args, **kwargs):
        calls.append(args)
        raise ValueError("private source detail must not be persisted")

    first = runtime.collect_daily(config, now=NOW, collector=failed)
    assert first["status"] == "unconfirmed"
    assert runtime.collect_daily(config, now=NOW, collector=failed)["status"] == "already_attempted"
    assert len(calls) == 1
    originals = list((root / "daily-attempts").rglob("*.json"))
    assert len(originals) == 2
    assert not any("private source detail" in file.read_text() for file in originals)


def test_attempt_created_before_a_crash_also_blocks_duplicate_source_requests(tmp_path):
    root, config = initialized(tmp_path)
    slot = runtime.daily_slot(root, now=NOW)
    (root / "daily-attempts" / slot).mkdir(parents=True)
    assert (
        runtime.collect_daily(config, now=NOW, collector=lambda *_: pytest.fail())["status"]
        == "already_attempted"
    )


def test_failed_morning_bootstrap_does_not_block_after_close_data_period(tmp_path):
    root, _ = initialized(tmp_path)
    assert runtime.daily_slot(root, now=NOW).startswith("bootstrap-")
    assert runtime.daily_slot(root, now=NOW.replace(hour=10, minute=30)).startswith("daily-")


def test_test_store_cannot_expand_public_quote_membership(tmp_path):
    root, _ = initialized(tmp_path, populated=True)
    assert runtime.admitted_quote_ids(root) == {"STOCK:SH.600519", "ETF:SH.510300"}


def test_disabled_configuration_never_touches_a_store_or_source():
    assert runtime.collect_daily({"collection_enabled": False}) == {"status": "disabled"}


def test_screen_controls_calendar_wait_without_guessing_weekdays(tmp_path):
    root, _ = initialized(tmp_path, populated=True)
    assert runtime.daily_slot(root, now=NOW) is None
    # 07:00 UTC is the explicitly supplied TEST session close, no collection yet.
    assert runtime.daily_slot(root, now=NOW.replace(hour=7)) is None
    assert runtime.daily_slot(root, now=NOW.replace(hour=10, minute=30)).startswith("daily-")


def test_test_store_is_not_an_admitted_real_runtime(tmp_path):
    root, config = initialized(tmp_path)
    raw = canonical(config).encode()
    (root / "runtime.json").write_bytes(raw)
    with pytest.raises(ValueError, match="real store"):
        runtime.load_configuration(root, hashlib.sha256(raw).hexdigest())


def test_configuration_hash_change_rejected_before_store_read(tmp_path, monkeypatch):
    root, config = initialized(tmp_path)
    (root / "runtime.json").write_bytes(canonical(config).encode())
    monkeypatch.setattr(service, "transaction", lambda *_: pytest.fail("Must reject hash first"))
    with pytest.raises(ValueError, match="changed"):
        runtime.load_configuration(root, "0" * 64)


def test_test_instruments_never_become_real_quote_selection(tmp_path):
    root, _ = initialized(tmp_path, populated=True)
    with pytest.raises(ValueError, match="Shanghai stocks"):
        runtime.refresh_selection(root)
    assert not (root / "quote-selection.json").exists()


def test_observation_failure_withdraws_and_does_not_read_the_source(tmp_path, monkeypatch):
    root, _ = initialized(tmp_path, populated=True)
    monkeypatch.setattr(runtime, "refresh_selection", lambda *_: None)
    monkeypatch.setattr(service, "_time", lambda _now: NOW + timedelta(seconds=1))
    receipt = runtime.observe(root, lambda: (_ for _ in ()).throw(ValueError("unavailable")))
    assert receipt["status"] == "confirmed"
    current = service.read_snapshot(root, public=False, now=NOW + timedelta(seconds=2))
    assert current["candidates"][0]["state"] == "waiting_quote"


def test_cancellation_waits_for_the_original_collection_thread():
    entered, released, finished = threading.Event(), threading.Event(), threading.Event()

    def operation():
        entered.set()
        assert released.wait(5)
        finished.set()

    async def scenario():
        task = asyncio.create_task(runtime._drained_call(operation))
        assert await asyncio.to_thread(entered.wait, 5)
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done() and not finished.is_set()
        released.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert finished.is_set()

    asyncio.run(scenario())


def test_cancelled_loop_terminates_when_original_thread_fails_after_drain():
    entered, released, finished = threading.Event(), threading.Event(), threading.Event()

    def operation():
        entered.set()
        assert released.wait(5)
        finished.set()
        raise ValueError("Original operation failed")

    async def scenario():
        task = asyncio.create_task(runtime._loop(operation))
        assert await asyncio.to_thread(entered.wait, 5)
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done()
        released.set()
        with pytest.raises(ValueError, match="Original operation failed"):
            await asyncio.wait_for(task, 5)
        assert finished.is_set()

    asyncio.run(scenario())
