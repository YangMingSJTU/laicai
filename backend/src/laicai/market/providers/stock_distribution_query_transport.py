"""Bounded two-round public query transport; only the parent admits evidence.

There are no arguments, credentials, SDK calls, database reads or retries. IPC
contains original source bytes, not a child-approved product payload.
"""

import base64
import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from time import monotonic

MAX_PAGES = 8
PAGE_SIZE = 5
MAX_HTTP_BYTES = 65_536
MAX_TOTAL_BYTES = 524_288
TOTAL_SECONDS = 40
MAX_OUTPUT_BYTES = 800 * 1024
TIMEOUT_EXIT_CODE = 3
_ENV_KEYS = frozenset({"systemroot", "windir", "temp", "tmp", "lang", "lc_all"})
_STAMP = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|\+00:00)\Z")
_ERRORS = frozenset(
    {
        "STOCK_DISTRIBUTION_QUERY_SOURCE_UNAVAILABLE",
        "STOCK_DISTRIBUTION_QUERY_TIMEOUT",
        "STOCK_DISTRIBUTION_QUERY_RESPONSE_INVALID",
        "STOCK_DISTRIBUTION_QUERY_CLEANUP_UNCONFIRMED",
    }
)


class StockDistributionQueryTransportError(ConnectionError):
    """Only locally generated finite codes are exposed to a caller."""

    def __init__(self, code, *, child_pid=None):
        super().__init__(
            code
            if isinstance(code, str) and code in _ERRORS
            else "STOCK_DISTRIBUTION_QUERY_RESPONSE_INVALID"
        )
        self.child_pid = child_pid if type(child_pid) is int and child_pid > 0 else None


def _child_environment():
    return {name: value for name, value in os.environ.items() if name.lower() in _ENV_KEYS}


def _reap(process, *, deadline):
    try:
        alive = process.poll() is None
    except OSError:
        alive = True
    if not alive:
        return
    try:
        try:
            process.kill()
        except OSError:
            # The child may have exited between poll and kill. wait still owns
            # reaping; never assume a failed observation confirms termination.
            pass
        budget = min(5, deadline - monotonic())
        if budget > 0 and type(process.wait(timeout=budget)) is int:
            return
    except BaseException:
        # A second cancellation or a failed kill/wait cannot turn uncertain
        # liveness into a successful cleanup. Perform one final finite poll.
        pass
    try:
        if process.poll() is not None:
            return
    except OSError:
        pass
    raise StockDistributionQueryTransportError(
        "STOCK_DISTRIBUTION_QUERY_CLEANUP_UNCONFIRMED", child_pid=process.pid
    ) from None


def _run_child():
    deadline = monotonic() + TOTAL_SECONDS + 5
    command = [
        sys._base_executable,
        "-I",
        "-S",
        "-X",
        "utf8",
        str(Path(__file__).with_name("_stock_distribution_query_child.py")),
    ]
    try:
        with tempfile.TemporaryFile(mode="w+b") as output:
            process = subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=subprocess.DEVNULL,
                env=_child_environment(),
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                close_fds=True,
                shell=False,
            )
            try:
                budget = min(TOTAL_SECONDS, deadline - monotonic() - 5)
                if budget <= 0:
                    raise subprocess.TimeoutExpired(command[0], 0)
                process.wait(timeout=budget)
            except subprocess.TimeoutExpired:
                raise StockDistributionQueryTransportError(
                    "STOCK_DISTRIBUTION_QUERY_TIMEOUT"
                ) from None
            finally:
                # Explicit, finite cleanup also covers cancellation. Do not
                # use Popen.__exit__: its fallback wait has no timeout.
                _reap(process, deadline=deadline)
            if process.returncode != 0:
                raise StockDistributionQueryTransportError(
                    "STOCK_DISTRIBUTION_QUERY_TIMEOUT"
                    if process.returncode == TIMEOUT_EXIT_CODE
                    else "STOCK_DISTRIBUTION_QUERY_SOURCE_UNAVAILABLE"
                )
            if not 0 < os.fstat(output.fileno()).st_size <= MAX_OUTPUT_BYTES:
                raise StockDistributionQueryTransportError(
                    "STOCK_DISTRIBUTION_QUERY_RESPONSE_INVALID"
                )
            output.seek(0)
            raw = output.read(MAX_OUTPUT_BYTES + 1)
            if not 0 < len(raw) <= MAX_OUTPUT_BYTES:
                raise StockDistributionQueryTransportError(
                    "STOCK_DISTRIBUTION_QUERY_RESPONSE_INVALID"
                )
            return raw
    except StockDistributionQueryTransportError:
        raise
    except Exception:
        raise StockDistributionQueryTransportError(
            "STOCK_DISTRIBUTION_QUERY_SOURCE_UNAVAILABLE"
        ) from None


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError
        result[key] = value
    return result


def _constant(_):
    raise ValueError


def _timestamp(value):
    if not isinstance(value, str) or _STAMP.fullmatch(value) is None:
        raise ValueError
    parsed = datetime.fromisoformat(value)
    if parsed.utcoffset() != timedelta(0):
        raise ValueError
    return parsed


def _decode(raw, *, now, request_url):
    if type(raw) is not bytes or not 0 < len(raw) <= MAX_OUTPUT_BYTES:
        raise ValueError
    payload = json.loads(raw.decode("utf-8"), object_pairs_hook=_object, parse_constant=_constant)
    if type(payload) is not dict or set(payload) != {"started_at", "completed_at", "documents"}:
        raise ValueError
    started, completed = _timestamp(payload["started_at"]), _timestamp(payload["completed_at"])
    if not started <= completed <= now or completed - started > timedelta(seconds=TOTAL_SECONDS):
        raise ValueError
    items = payload["documents"]
    if type(items) is not list or not 2 <= len(items) <= 2 * MAX_PAGES or len(items) % 2:
        raise ValueError
    pages = len(items) // 2
    expected = [request_url(page) for page in range(1, pages + 1)] * 2
    documents, total_bytes, previous = [], 0, started
    for item, url in zip(items, expected, strict=True):
        if (
            type(item) is not dict
            or set(item) != {"request_url", "body_b64", "received_at"}
            or item["request_url"] != url
            or not isinstance(item["body_b64"], str)
            or not 0 < len(item["body_b64"]) <= ((MAX_HTTP_BYTES + 2) // 3) * 4
        ):
            raise ValueError
        received = _timestamp(item["received_at"])
        if not previous <= received <= completed:
            raise ValueError
        body = base64.b64decode(item["body_b64"], validate=True)
        if (
            not 0 < len(body) <= MAX_HTTP_BYTES
            or base64.b64encode(body).decode("ascii") != item["body_b64"]
        ):
            raise ValueError
        total_bytes += len(body)
        if total_bytes > MAX_TOTAL_BYTES:
            raise ValueError
        documents.append({"request_url": url, "body": body, "received_at": received})
        previous = received
    return documents, started, completed


def collect_bounded():
    """Reparse every original page twice at actual parent UTC, then re-admit."""
    try:
        from laicai.market.providers.stock_distribution_query import parse_query
        from laicai.market.stock_distribution_query_contract import admit, request_url

        raw = _run_child()
        now = datetime.now(UTC)
        documents, started, completed = _decode(raw, now=now, request_url=request_url)
        batch = parse_query(documents, started_at=started, completed_at=completed, now=now)
        return admit(batch, now=datetime.now(UTC))
    except StockDistributionQueryTransportError:
        raise
    except Exception:
        raise StockDistributionQueryTransportError(
            "STOCK_DISTRIBUTION_QUERY_RESPONSE_INVALID"
        ) from None
