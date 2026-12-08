"""One anonymous, socket-owning SDK process for fixed 600519 display samples."""

import contextlib
import json
import os
import socket
import sys
import threading
import time
from datetime import date

from laicai.market.providers.baostock_transport import BaoStockTransportError, _network_lock

CODE = "sh.600519"
BAR_FIELDS = (
    "date",
    "code",
    "open",
    "high",
    "low",
    "close",
    "preclose",
    "volume",
    "amount",
    "adjustflag",
    "tradestatus",
)
BASIC_FIELDS = ("code", "code_name", "ipoDate", "outDate", "type", "status")
CALENDAR_FIELDS = ("calendar_date", "is_trading_day")
MAX_ROWS = 366
MAX_FIELD_LENGTH = 128
MAX_OUTPUT_BYTES = 2 * 1024 * 1024
WORK_SECONDS = 40
TIMEOUT_EXIT_CODE = 3
BUSY_EXIT_CODE = 4


class ChildRejected(ValueError):
    pass


def remaining(deadline):
    value = deadline - time.monotonic()
    if not 0 < value <= WORK_SECONDS:
        raise ChildRejected("TIMEOUT")
    return value


def read_rows(result, fields, maximum, *, deadline):
    remaining(deadline)
    if result is None or result.error_code != "0" or tuple(result.fields) != fields:
        raise ChildRejected("RESPONSE_INVALID")
    rows = []
    while result.next():
        remaining(deadline)
        if result.error_code != "0" or len(rows) >= maximum:
            raise ChildRejected("RESPONSE_INVALID")
        row = result.get_row_data()
        remaining(deadline)
        if (
            type(row) is not list
            or len(row) != len(fields)
            or any(type(value) is not str or len(value) > MAX_FIELD_LENGTH for value in row)
        ):
            raise ChildRejected("RESPONSE_INVALID")
        rows.append(dict(zip(fields, row, strict=True)))
    remaining(deadline)
    if result.error_code != "0":
        raise ChildRejected("RESPONSE_INVALID")
    return rows


def collect(sdk, start, end, *, deadline):
    """Called only while the shared source lock is held by this interpreter."""
    remaining(deadline)
    if sdk.login(user_id="anonymous", password="123456").error_code != "0":
        raise ChildRejected("SOURCE_UNAVAILABLE")
    remaining(deadline)
    basic = read_rows(sdk.query_stock_basic(code=CODE), BASIC_FIELDS, 1, deadline=deadline)
    remaining(deadline)
    calendar = read_rows(
        sdk.query_trade_dates(start_date="2026-01-01", end_date="2026-12-31"),
        CALENDAR_FIELDS,
        MAX_ROWS,
        deadline=deadline,
    )
    remaining(deadline)
    rows = read_rows(
        sdk.query_history_k_data_plus(
            CODE,
            ",".join(BAR_FIELDS),
            start_date=start.isoformat(),
            end_date=end.isoformat(),
            frequency="d",
            adjustflag="3",
        ),
        BAR_FIELDS,
        MAX_ROWS,
        deadline=deadline,
    )
    return {"metadata": {"basic": basic, "calendar": calendar}, "rows": rows}


def collect_locked(sdk, context, start, end, *, deadline):
    # The socket and lock have the SAME owner. A parent's failed kill cannot
    # release this lock while an anonymous source connection is still alive.
    try:
        with _network_lock(timeout_seconds=min(5, remaining(deadline))):
            remaining(deadline)
            try:
                return collect(sdk, start, end, deadline=deadline)
            finally:
                source_socket = getattr(context, "default_socket", None)
                if source_socket is not None:
                    try:
                        source_socket.close()
                    except BaseException:
                        # Do not unwind/release the lock while socket closure is
                        # unknown. Process exit makes the OS reclaim both owners.
                        os._exit(2)
    except BaoStockTransportError:
        raise ChildRejected("BUSY") from None


def _deadline_exit():
    # Also bounds SDK framing and final stdout flush, not just socket inactivity.
    os._exit(TIMEOUT_EXIT_CODE)


def main():
    if len(sys.argv) != 3:
        return 2
    try:
        start, end = (date.fromisoformat(value) for value in sys.argv[1:])
        if (
            start.isoformat() != sys.argv[1]
            or end.isoformat() != sys.argv[2]
            or start != date(2026, 1, 5)
            or not start <= end <= date(2026, 12, 31)
        ):
            return 2
    except (TypeError, ValueError):
        return 2
    deadline = time.monotonic() + WORK_SECONDS
    timer = threading.Timer(WORK_SECONDS, _deadline_exit)
    timer.daemon = True
    try:
        timer.start()
        socket.setdefaulttimeout(8)
        with open(os.devnull, "w", encoding="utf-8") as quiet:
            with contextlib.redirect_stdout(quiet), contextlib.redirect_stderr(quiet):
                import baostock
                from baostock.common import context

                context.apiKey = "0"
                payload = collect_locked(baostock, context, start, end, deadline=deadline)
        raw = json.dumps(
            payload, ensure_ascii=True, separators=(",", ":"), allow_nan=False
        ).encode()
        if not 0 < len(raw) <= MAX_OUTPUT_BYTES:
            raise ChildRejected("RESPONSE_INVALID")
        remaining(deadline)
        if sys.stdout.buffer.write(raw) != len(raw):
            raise ChildRejected("RESPONSE_INVALID")
        sys.stdout.buffer.flush()
        remaining(deadline)
        return 0
    except ChildRejected as error:
        return {"TIMEOUT": TIMEOUT_EXIT_CODE, "BUSY": BUSY_EXIT_CODE}.get(str(error), 2)
    except (Exception, KeyboardInterrupt, SystemExit):
        return 2
    finally:
        timer.cancel()


if __name__ == "__main__":
    raise SystemExit(main())
