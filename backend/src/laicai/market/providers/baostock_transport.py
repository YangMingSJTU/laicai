"""Bounded, anonymous BaoStock subprocess calls, serialized across local processes.

The SDK keeps a global blocking socket. No application/database credentials or
SDK state enter its short-lived process; the parent owns timeout and output caps.
"""

import json
import os
import subprocess
import sys
import sysconfig
import tempfile
import time
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from laicai.market import calendar_receipt_contract as receipt

MAX_OUTPUT_BYTES = 2 * 1024 * 1024
MAX_ROWS = 5000
MAX_FIELD_LENGTH = 128
BAR_FIELDS = ("date", "code", "open", "high", "low", "close", "volume", "amount", "adjustflag")
BASIC_FIELDS = ("code", "code_name", "ipoDate", "outDate", "type", "status")
CALENDAR_FIELDS = ("calendar_date", "is_trading_day")
_ENV_KEYS = frozenset({"systemroot", "windir", "temp", "tmp", "lang", "lc_all", "tz"})


class BaoStockTransportError(ConnectionError):
    """Only a fixed safe error leaves the transport, never SDK/server output."""


def _lock_path() -> Path:
    return Path(tempfile.gettempdir()) / "laicai-baostock-public.lock"


@contextmanager
def _network_lock(timeout_seconds: float = 5):
    """Serialize this anonymous source, including different API/worker processes."""
    deadline = time.monotonic() + timeout_seconds
    with _lock_path().open("a+b") as lock:
        if lock.seek(0, os.SEEK_END) == 0:
            lock.write(b"0")
            lock.flush()
        while True:
            try:
                lock.seek(0)
                if os.name == "nt":
                    import msvcrt

                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise BaoStockTransportError("BAOSTOCK_CONNECTION_BUSY") from None
                time.sleep(min(0.05, max(0, deadline - time.monotonic())))
        try:
            yield
        finally:
            lock.seek(0)
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def _child_environment() -> dict[str, str]:
    return {name: value for name, value in os.environ.items() if name.lower() in _ENV_KEYS}


def utc_now() -> datetime:
    return datetime.now(UTC)


def _capture_clock() -> datetime:
    try:
        value = utc_now()
        if type(value) is not datetime or value.utcoffset() != timedelta(0):
            raise ValueError
        return value
    except Exception:
        raise BaoStockTransportError("BAOSTOCK_RESPONSE_INVALID") from None


def _run_child_bytes(
    operation: str, start: date, end: date, timeout_seconds: float, *, capture_times=False
) -> tuple[bytes, datetime | None, datetime | None]:
    command = [
        sys._base_executable,
        "-I",
        "-S",
        "-X",
        "utf8",
        str(Path(__file__).with_name("_baostock_bootstrap.py")),
        str(Path(sysconfig.get_path("purelib")).resolve()),
        operation,
        start.isoformat(),
        end.isoformat(),
    ]
    primary = None
    started = received = None
    try:
        # Own the SDK interpreter itself, not a Windows venv launcher. A private
        # file needs no pipe-reader thread or unbounded join after termination.
        # The controlled child caps output before writing; verify its actual
        # size before admitting any bytes into parent memory.
        with _network_lock(), tempfile.TemporaryFile(mode="w+b") as output:
            # Waiting for another source session is not acquisition time. This
            # sample follows lock acquisition and precedes the actual Popen.
            started = _capture_clock() if capture_times else None
            with subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=subprocess.DEVNULL,
                env=_child_environment(),
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            ) as process:
                try:
                    failure = None
                    try:
                        process.wait(timeout=timeout_seconds)
                    except subprocess.TimeoutExpired:
                        failure = BaoStockTransportError("BAOSTOCK_TIMEOUT")
                    except BaseException as error:
                        failure = error
                    finally:
                        try:
                            if process.poll() is None:
                                # Only the owned, disposable SDK/socket process.
                                # Preserve the original timeout/cancellation even
                                # if its local reaping later becomes unconfirmed.
                                process.kill()
                                process.wait()
                        except BaseException as error:
                            if failure is None:
                                failure = error
                    if failure is not None:
                        raise failure from None
                    original_size = os.fstat(output.fileno()).st_size
                    if original_size > MAX_OUTPUT_BYTES:
                        raise BaoStockTransportError("BAOSTOCK_RESPONSE_INVALID")
                    if process.returncode != 0:
                        raise BaoStockTransportError("BAOSTOCK_UNAVAILABLE")
                    output.seek(0)
                    raw = output.read(MAX_OUTPUT_BYTES + 1)
                    if (
                        len(raw) > MAX_OUTPUT_BYTES
                        or len(raw) != original_size
                        or os.fstat(output.fileno()).st_size != original_size
                    ):
                        raise BaoStockTransportError("BAOSTOCK_RESPONSE_INVALID")
                    # The original bytes are now completely received. Parsing
                    # has not begun. No child/query/upstream clock is inferred.
                    received = _capture_clock() if capture_times else None
                    if capture_times and received < started:
                        raise BaoStockTransportError("BAOSTOCK_RESPONSE_INVALID")
                except BaseException as error:
                    primary = error
                    raise
    except BaseException as error:
        original = primary if primary is not None else error
        if isinstance(original, BaoStockTransportError):
            raise original from None
        if isinstance(original, OSError):
            raise BaoStockTransportError("BAOSTOCK_UNAVAILABLE") from None
        raise original from None
    return raw, started, received


def _run_child(operation: str, start: date, end: date, timeout_seconds: float) -> dict:
    raw, _, _ = _run_child_bytes(operation, start, end, timeout_seconds)
    try:
        result = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        raise BaoStockTransportError("BAOSTOCK_RESPONSE_INVALID") from None
    if not isinstance(result, dict):
        raise BaoStockTransportError("BAOSTOCK_RESPONSE_INVALID")
    return result


def _validate_rows(rows, fields: tuple[str, ...], maximum: int) -> list[dict[str, str]]:
    if not isinstance(rows, list) or len(rows) > maximum:
        raise BaoStockTransportError("BAOSTOCK_RESPONSE_INVALID")
    for row in rows:
        if (
            not isinstance(row, dict)
            or set(row) != set(fields)
            or any(
                not isinstance(value, str) or len(value) > MAX_FIELD_LENGTH
                for value in row.values()
            )
        ):
            raise BaoStockTransportError("BAOSTOCK_RESPONSE_INVALID")
    return rows


def fetch_rows(start: date, end: date, *, timeout_seconds: float = 25) -> list[dict[str, str]]:
    if (
        type(start) is not date
        or type(end) is not date
        or start > end
        or (end - start).days > 3660
        or not 0 < timeout_seconds <= 60
    ):
        raise ValueError("BAOSTOCK_REQUEST_INVALID")
    result = _run_child("bars", start, end, timeout_seconds)
    if set(result) != {"rows"}:
        raise BaoStockTransportError("BAOSTOCK_RESPONSE_INVALID")
    return _validate_rows(result["rows"], BAR_FIELDS, MAX_ROWS)


def fetch_metadata(
    start: date, end: date, *, timeout_seconds: float = 25
) -> dict[str, list[dict[str, str]]]:
    """Fetch this fixed ETF's identity and a full calendar year in one session."""
    if (
        type(start) is not date
        or type(end) is not date
        or not 1990 <= start.year <= 2100
        or start != date(start.year, 1, 1)
        or end != date(start.year, 12, 31)
        or not 0 < timeout_seconds <= 60
    ):
        raise ValueError("BAOSTOCK_REQUEST_INVALID")
    result = _run_child("metadata", start, end, timeout_seconds)
    if set(result) != {"basic", "calendar"}:
        raise BaoStockTransportError("BAOSTOCK_RESPONSE_INVALID")
    return {
        "basic": _validate_rows(result["basic"], BASIC_FIELDS, 1),
        "calendar": _validate_rows(result["calendar"], CALENDAR_FIELDS, 366),
    }


def fetch_metadata_capture(
    start: date, end: date, *, timeout_seconds: float = 25
) -> receipt.MetadataCapture:
    """Return original SDK-decoded stdout and actual parent receipt clocks.

    This source frame is not an upstream wire response or publication timestamp.
    The legacy dict-returning functions do not establish receipt provenance.
    """
    if (
        type(start) is not date
        or type(end) is not date
        or not 1990 <= start.year <= 2100
        or start != date(start.year, 1, 1)
        or end != date(start.year, 12, 31)
        or not 0 < timeout_seconds <= 60
    ):
        raise ValueError("BAOSTOCK_REQUEST_INVALID")
    raw, started, received = _run_child_bytes(
        "metadata", start, end, timeout_seconds, capture_times=True
    )
    try:
        return receipt.admit_capture(receipt.MetadataCapture(start, end, started, received, raw))
    except (ValueError, TypeError, AttributeError, ArithmeticError):
        raise BaoStockTransportError("BAOSTOCK_RESPONSE_INVALID") from None
