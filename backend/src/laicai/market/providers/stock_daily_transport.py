"""Fixed daily-display transport; no ordinary import/test performs source IO."""

import json
import os
import subprocess
import sys
import sysconfig
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic

from laicai.market.providers.baostock_transport import _child_environment
from laicai.market.stock_daily_review import (
    BAR_FIELDS,
    INSTRUMENT_ID,
    REVIEW_HASH,
    SOURCE_ID,
    START_DATE,
)

MAX_OUTPUT_BYTES = 2 * 1024 * 1024
MAX_ROWS = 366
TOTAL_SECONDS = 45
CLEANUP_SECONDS = 5
BASIC_FIELDS = ("code", "code_name", "ipoDate", "outDate", "type", "status")
CALENDAR_FIELDS = ("calendar_date", "is_trading_day")
ERROR_CODES = frozenset(
    "STOCK_DAILY_" + suffix
    for suffix in (
        "SOURCE_UNAVAILABLE",
        "SOURCE_BUSY",
        "TIMEOUT",
        "RESPONSE_INVALID",
        "CLEANUP_UNCONFIRMED",
    )
)
_QUARANTINE = None


class StockDailyTransportError(ConnectionError):
    """Closed code; PID/time are internal diagnostics, never source error text."""

    def __init__(self, code, *, child_pid=None, child_started_at=None):
        self.code = (
            code if type(code) is str and code in ERROR_CODES else "STOCK_DAILY_RESPONSE_INVALID"
        )
        self.child_pid = child_pid if type(child_pid) is int and child_pid > 0 else None
        self.child_started_at = child_started_at if isinstance(child_started_at, datetime) else None
        super().__init__(self.code)


def utc_now():
    return datetime.now(UTC)


def _reap(process, *, deadline, started_at):
    global _QUARANTINE
    try:
        if type(process.poll()) is int:
            return
    except OSError:
        pass
    try:
        try:
            process.kill()
        except OSError:
            pass
        budget = min(CLEANUP_SECONDS, deadline - monotonic())
        if budget > 0 and type(process.wait(timeout=budget)) is int:
            return
    except BaseException:
        pass
    try:
        if type(process.poll()) is int:
            return
    except OSError:
        pass
    # Keep the exact direct child handle for read-only diagnosis. Its own OS
    # lock persists until its socket-owning process exits; never launch a second
    # child in this parent after an unconfirmed outcome, even if it later exits.
    _QUARANTINE = (process, started_at)
    raise StockDailyTransportError(
        "STOCK_DAILY_CLEANUP_UNCONFIRMED", child_pid=process.pid, child_started_at=started_at
    ) from None


def _run_child(start, end, *, deadline, started_at):
    command = [
        sys._base_executable,
        "-I",
        "-S",
        "-X",
        "utf8",
        str(Path(__file__).with_name("_stock_daily_bootstrap.py")),
        str(Path(sysconfig.get_path("purelib")).resolve()),
        start.isoformat(),
        end.isoformat(),
    ]
    process = None
    try:
        with tempfile.TemporaryFile(mode="w+b") as output:
            budget = deadline - monotonic() - CLEANUP_SECONDS
            if budget <= 0:
                raise StockDailyTransportError("STOCK_DAILY_TIMEOUT")
            process = subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=subprocess.DEVNULL,
                env=_child_environment(),
                close_fds=True,
                shell=False,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
            try:
                budget = deadline - monotonic() - CLEANUP_SECONDS
                if budget <= 0:
                    raise StockDailyTransportError("STOCK_DAILY_TIMEOUT")
                process.wait(timeout=budget)
            except subprocess.TimeoutExpired:
                raise StockDailyTransportError("STOCK_DAILY_TIMEOUT") from None
            finally:
                # Popen's context exit performs an unbounded wait; do not use it.
                _reap(process, deadline=deadline, started_at=started_at)
            if process.returncode != 0:
                raise StockDailyTransportError(
                    {3: "STOCK_DAILY_TIMEOUT", 4: "STOCK_DAILY_SOURCE_BUSY"}.get(
                        process.returncode, "STOCK_DAILY_SOURCE_UNAVAILABLE"
                    )
                )
            if not 0 < os.fstat(output.fileno()).st_size <= MAX_OUTPUT_BYTES:
                raise StockDailyTransportError("STOCK_DAILY_RESPONSE_INVALID")
            output.seek(0)
            raw = output.read(MAX_OUTPUT_BYTES + 1)
            if not 0 < len(raw) <= MAX_OUTPUT_BYTES:
                raise StockDailyTransportError("STOCK_DAILY_RESPONSE_INVALID")
            return raw
    except StockDailyTransportError:
        raise
    except Exception:
        raise StockDailyTransportError("STOCK_DAILY_SOURCE_UNAVAILABLE") from None


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError
        result[key] = value
    return result


def _constant(_):
    raise ValueError


def _rows(rows, fields, maximum):
    if type(rows) is not list or len(rows) > maximum:
        raise ValueError
    for row in rows:
        if (
            type(row) is not dict
            or set(row) != set(fields)
            or any(type(value) is not str or len(value) > 128 for value in row.values())
        ):
            raise ValueError
    return rows


def _decode(raw):
    if type(raw) is not bytes or not 0 < len(raw) <= MAX_OUTPUT_BYTES:
        raise ValueError
    value = json.loads(raw.decode("utf-8"), object_pairs_hook=_object, parse_constant=_constant)
    if type(value) is not dict or set(value) != {"metadata", "rows"}:
        raise ValueError
    metadata = value["metadata"]
    if type(metadata) is not dict or set(metadata) != {"basic", "calendar"}:
        raise ValueError
    _rows(metadata["basic"], BASIC_FIELDS, 1)
    _rows(metadata["calendar"], CALENDAR_FIELDS, MAX_ROWS)
    _rows(value["rows"], BAR_FIELDS, MAX_ROWS)
    return value


def collect_bounded():
    """Return only a re-admitted collection inside actual parent UTC bounds."""
    if _QUARANTINE is not None:
        process, started = _QUARANTINE
        raise StockDailyTransportError(
            "STOCK_DAILY_CLEANUP_UNCONFIRMED", child_pid=process.pid, child_started_at=started
        )
    try:
        from laicai.market.stock_daily_contract import admit, request_end

        started = utc_now()
        deadline = monotonic() + TOTAL_SECONDS
        end = request_end(started)
        value = _decode(_run_child(START_DATE, end, deadline=deadline, started_at=started))
        completed = utc_now()
        collection = {
            "contract": "stock-daily-collection/v1",
            "instrument_id": INSTRUMENT_ID,
            "source_id": SOURCE_ID,
            "review_hash": REVIEW_HASH,
            "started_at": started.isoformat(),
            "completed_at": completed.isoformat(),
            "request": {"start_date": START_DATE.isoformat(), "end_date": end.isoformat()},
            **value,
        }
        result = admit(collection, now=utc_now()).model_dump(mode="json")
        if monotonic() > deadline:
            raise StockDailyTransportError("STOCK_DAILY_TIMEOUT")
        return result
    except StockDailyTransportError:
        raise
    except Exception:
        raise StockDailyTransportError("STOCK_DAILY_RESPONSE_INVALID") from None
