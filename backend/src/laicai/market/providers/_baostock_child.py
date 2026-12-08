"""Standalone anonymous SDK process. Keep imports independent of the application."""

import contextlib
import json
import os
import socket
import sys
from datetime import date

BAR_FIELDS = ("date", "code", "open", "high", "low", "close", "volume", "amount", "adjustflag")
BASIC_FIELDS = ("code", "code_name", "ipoDate", "outDate", "type", "status")
CALENDAR_FIELDS = ("calendar_date", "is_trading_day")
MAX_OUTPUT_BYTES = 2 * 1024 * 1024


def read_rows(result, fields, maximum):
    if result is None or result.error_code != "0" or tuple(result.fields) != fields:
        raise ValueError("source failed")
    rows = []
    while result.next():
        if result.error_code != "0" or len(rows) >= maximum:
            raise ValueError("source failed")
        row = result.get_row_data()
        if (
            not isinstance(row, list)
            or len(row) != len(fields)
            or any(not isinstance(value, str) or len(value) > 128 for value in row)
        ):
            raise ValueError("source failed")
        rows.append(dict(zip(fields, row, strict=True)))
    if result.error_code != "0":
        raise ValueError("source failed")
    return rows


def collect(sdk, operation: str, start: date, end: date) -> dict:
    if sdk.login(user_id="anonymous", password="123456").error_code != "0":
        raise ValueError("source failed")
    if operation == "bars":
        result = sdk.query_history_k_data_plus(
            "sh.510300",
            ",".join(BAR_FIELDS),
            start_date=start.isoformat(),
            end_date=end.isoformat(),
            frequency="d",
            adjustflag="3",
        )
        return {"rows": read_rows(result, BAR_FIELDS, 5000)}
    # Both queries share the same source session and run sequentially.
    basic = read_rows(sdk.query_stock_basic(code="sh.510300"), BASIC_FIELDS, 1)
    calendar = read_rows(
        sdk.query_trade_dates(start_date=start.isoformat(), end_date=end.isoformat()),
        CALENDAR_FIELDS,
        366,
    )
    return {"basic": basic, "calendar": calendar}


def main() -> int:
    try:
        if len(sys.argv) != 4 or sys.argv[1] not in {"bars", "metadata"}:
            return 2
        operation, start_text, end_text = sys.argv[1:]
        start, end = date.fromisoformat(start_text), date.fromisoformat(end_text)
        if start.isoformat() != start_text or end.isoformat() != end_text or start > end:
            return 2
        if (end - start).days > 3660:
            return 2
        if operation == "metadata" and (
            start != date(start.year, 1, 1) or end != date(start.year, 12, 31)
        ):
            return 2
        # This global timeout is restricted to this disposable child process.
        socket.setdefaulttimeout(8)
        with open(os.devnull, "w", encoding="utf-8") as quiet:
            with contextlib.redirect_stdout(quiet), contextlib.redirect_stderr(quiet):
                import baostock
                from baostock.common import context

                # Never use persisted SDK state or the optional premium API-key path.
                context.apiKey = "0"
                try:
                    result = collect(baostock, operation, start, end)
                finally:
                    # Close locally; logout would perform another blocking network request.
                    source_socket = getattr(context, "default_socket", None)
                    if source_socket is not None:
                        source_socket.close()
        output = json.dumps(result, ensure_ascii=True, separators=(",", ":")).encode("ascii")
        if len(output) > MAX_OUTPUT_BYTES:
            return 2
        sys.stdout.buffer.write(output)
        sys.stdout.buffer.flush()
        return 0
    except Exception:
        # Neither server text nor exception traces are part of the parent protocol.
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
