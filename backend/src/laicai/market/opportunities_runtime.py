"""Owned daily collection and passive quote observation; public GET never writes.

The immutable runtime configuration is explicitly bound by a deployment. Daily
attempts are durable before network IO. A restart cannot repeat an unknown
attempt, and cancellation waits for the original bounded operation to drain.
"""

import asyncio
import hashlib
import logging
import os
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo

from laicai.market import opportunities_service as service
from laicai.market import opportunities_store as store
from laicai.market.opportunities_contract import canonical, decode, instant, now_utc

CONTRACT = "opportunities-runtime-config/v1"
SOURCE_ID = "baostock-stock-opportunities-v1"
CONFIG_KEYS = {
    "contract",
    "root",
    "source_id",
    "review_id",
    "universe",
    "collect_after_local",
    "collection_enabled",
}
ZONE = ZoneInfo("Asia/Shanghai")
POLL_SECONDS = 60


def directory(path):
    path = store.regular(path)
    if not path.is_dir():
        raise ValueError("Existing opportunity directory required")
    return path


def load_configuration(root, expected_sha256):
    """Read an explicit frozen configuration and independently admit its store."""
    import re

    root = directory(Path(root))
    config_path = store.regular(root / "runtime.json")
    with config_path.open("rb") as stream:
        raw = stream.read(32769)
    if len(raw) > 32768 or hashlib.sha256(raw).hexdigest() != expected_sha256:
        raise ValueError("Opportunity runtime configuration changed")
    value = decode(raw)
    if (
        type(value) is not dict
        or set(value) != CONFIG_KEYS
        or value["contract"] != CONTRACT
        or value["root"] != str(root)
        or value["source_id"] != SOURCE_ID
        or value["universe"] != "sse50"
        or value["collect_after_local"] != "18:30"
        or type(value["collection_enabled"]) is not bool
        or type(value["review_id"]) is not str
        or re.fullmatch(r"[0-9a-f]{64}", value["review_id"]) is None
    ):
        raise ValueError("Opportunity runtime configuration invalid")
    with service.transaction(root) as connection:
        if connection.execute("SELECT test FROM meta WHERE id=1").fetchone()[0] != 0:
            raise ValueError("A managed real runtime requires a real store")
        review = service._review(connection, value["review_id"])
        if review.source_id != SOURCE_ID:
            raise ValueError("Opportunity runtime source differs")
    return value


def _write_new(path, value):
    raw = canonical(value).encode("ascii")
    with path.open("xb") as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())


def refresh_selection(root):
    """Publish only the latest admitted analysis identity, never prices or a new lifetime."""
    root = directory(Path(root))
    with service.transaction(root) as connection:
        row = connection.execute("SELECT * FROM analyses ORDER BY seq DESC LIMIT 1").fetchone()
        if row is None:
            return None
        record = service._record(connection, row)
        review = service._effective_review(
            connection, service._review(connection, record["review_id"])
        )
        result = record["result"]
    analysis = result["analysis"]
    symbols = ["1.600519", "1.510300"]
    if review.decision == "approved" and review.local_analysis:
        for candidate in result["candidates"]:
            identity = candidate["instrument_id"]
            if not identity.startswith("STOCK:SH."):
                raise ValueError("SSE50 selection must contain only Shanghai stocks")
            symbol = "1." + identity.split(".")[1]
            if symbol not in symbols:
                symbols.append(symbol)
    value = {
        "contract": "opportunities-quote-selection/v1",
        "analysis_id": analysis["id"],
        "created_at": analysis["created_at"],
        "valid_until": analysis["valid_until"],
        "symbols": symbols,
    }
    raw = canonical(value).encode("ascii")
    target = store.regular(root / "quote-selection.json")
    if target.exists() and target.read_bytes() == raw:
        return value
    temporary = root / (".quote-selection-" + uuid4().hex + ".tmp")
    _write_new(temporary, value)
    os.replace(temporary, target)
    return value


def admitted_quote_ids(root):
    """Bound quote publication to current and immediately preceding checked screens.

    The preceding membership covers the one five-minute turnover window. It does
    not extend a candidate's validity or admit its stale price as an entry signal.
    """
    ids = {"STOCK:SH.600519", "ETF:SH.510300"}
    with service.transaction(root) as connection:
        if connection.execute("SELECT test FROM meta WHERE id=1").fetchone()[0] != 0:
            return ids
        rows = connection.execute("SELECT * FROM analyses ORDER BY seq DESC LIMIT 2").fetchall()
        for row in rows:
            record = service._record(connection, row)
            review = service._effective_review(
                connection, service._review(connection, record["review_id"])
            )
            if (
                record["result"]["analysis"]["public_eligible"] is True
                and review.decision == "approved"
                and review.public_display
            ):
                ids.update(x["instrument_id"] for x in record["result"]["candidates"])
    return ids


def daily_slot(root, *, now):
    """One initial fill and one after-close attempt per Shanghai calendar day."""
    at = instant(now)
    local = at.astimezone(ZONE)
    with service.transaction(root) as connection:
        row = connection.execute("SELECT * FROM analyses ORDER BY seq DESC LIMIT 1").fetchone()
        current = None if row is None else service._record(connection, row)["result"]["analysis"]
    if current is None:
        prefix = "daily-" if (local.hour, local.minute) >= (18, 30) else "bootstrap-"
        return prefix + local.date().isoformat()
    # The next verified close avoids downloading the same Friday bars on weekends.
    if instant(current["valid_until"]) > at:
        return None
    if (local.hour, local.minute) < (18, 30):
        return None
    return "daily-" + local.date().isoformat()


def collect_daily(configuration, *, now=None, collector=None):
    """A failed or interrupted original attempt is retained, never retried on boot."""
    if configuration["collection_enabled"] is not True:
        return {"status": "disabled"}
    at = now_utc() if now is None else instant(now)
    root = directory(Path(configuration["root"]))
    with service.transaction(root) as connection:
        original = service._review(connection, configuration["review_id"])
        effective = service._effective_review(connection, original)
        if effective != original or original.decision != "approved" or not original.local_analysis:
            return {"status": "restricted"}
    slot = daily_slot(root, now=at)
    if slot is None:
        return {"status": "not_due"}
    attempts = root / "daily-attempts"
    attempts.mkdir(exist_ok=True)
    directory(attempts)
    output = attempts / slot
    try:
        output.mkdir()
    except FileExistsError:
        directory(output)
        return {"status": "already_attempted", "slot": slot}
    request_id = str(uuid4())
    intent = {
        "contract": "opportunities-daily-attempt/v1",
        "slot": slot,
        "request_id": request_id,
        "started_at": at.isoformat(),
        "review_id": configuration["review_id"],
        "status": "unconfirmed",
    }
    _write_new(output / "intent.json", intent)
    try:
        if collector is None:
            from laicai.market.opportunities_baostock import collect as collector
        receipt = collector(output / "source", configuration["review_id"], now=at)
        snapshot = store.regular(Path(receipt["snapshot_path"]))
        if not snapshot.is_relative_to(output / "source"):
            raise ValueError("Collected input must belong to this original attempt")
        raw = snapshot.read_bytes()
        result = service.import_snapshot(root, raw, request_id=request_id)
        refresh_selection(root)
        _write_new(
            output / "result.json",
            {
                "contract": "opportunities-daily-result/v1",
                "slot": slot,
                "request_id": request_id,
                "status": "confirmed",
                "analysis_id": result["analysis_id"],
                "completed_at": now_utc().isoformat(),
            },
        )
        return {"status": "confirmed", "analysis_id": result["analysis_id"], "slot": slot}
    except Exception:
        _write_new(
            output / "result.json",
            {
                "contract": "opportunities-daily-result/v1",
                "slot": slot,
                "request_id": request_id,
                "status": "unconfirmed",
                "reason_code": "OPPORTUNITIES_DAILY_UNCONFIRMED",
                "completed_at": now_utc().isoformat(),
            },
        )
        return {"status": "unconfirmed", "slot": slot}


def observe(root, reader):
    refresh_selection(root)
    try:
        value = reader()
    except Exception:
        value = None
    return service.record_monitor(root, value, original_bytes=canonical(value).encode("ascii"))


async def _drained_call(function, *args):
    running = asyncio.create_task(asyncio.to_thread(function, *args))
    cancelled = False
    while True:
        try:
            result = await asyncio.shield(running)
            break
        except asyncio.CancelledError:
            cancelled = True
            if running.done():
                result = running.result()
                break
    if cancelled:
        raise asyncio.CancelledError
    return result


async def _loop(function, *args):
    while True:
        try:
            await _drained_call(function, *args)
        except asyncio.CancelledError:
            raise
        except Exception:
            if asyncio.current_task().cancelling():
                raise
            logging.getLogger(__name__).warning("Opportunity runtime operation unavailable")
        await asyncio.sleep(POLL_SECONDS)


async def run_runtime(root, configuration_sha256, reader):
    configuration = load_configuration(root, configuration_sha256)
    tasks = [asyncio.create_task(_loop(observe, root, reader))]
    if configuration["collection_enabled"]:
        tasks.append(asyncio.create_task(_loop(collect_daily, configuration)))
    try:
        await asyncio.gather(*tasks)
    finally:
        for task in tasks:
            task.cancel()
        outcomes = await asyncio.gather(*tasks, return_exceptions=True)
        if any(x is not None and not isinstance(x, asyncio.CancelledError) for x in outcomes):
            raise RuntimeError("OPPORTUNITIES_SHUTDOWN_UNCONFIRMED") from None
