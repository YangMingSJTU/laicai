"""Disposable anonymous SDK interpreter. Standalone, closed output; no store or API."""

import contextlib
import importlib.metadata
import json
import os
import site
import socket
import sys
import time
import types
import zlib
from datetime import UTC, date, datetime, timedelta
from datetime import time as clock_time
from pathlib import Path
from zoneinfo import ZoneInfo

SOURCE = "baostock-stock-opportunities-v1"
CAP = 16 * 1024 * 1024
FRAME_CAP = 4 * 1024 * 1024
CALENDAR = ["calendar_date", "is_trading_day"]
POOL = ["updateDate", "code", "code_name"]
BASIC = ["code", "code_name", "ipoDate", "outDate", "type", "status"]
STATUS = ["code", "tradeStatus", "code_name"]
BARS = ["date", "code", "close", "amount", "adjustflag", "tradestatus", "isST"]


def now():
    return datetime.now(UTC).isoformat()


def save(path, value):
    raw = json.dumps(
        value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode()
    if len(raw) > CAP:
        raise ValueError("BAOSTOCK_CAPACITY")
    with path.open("xb") as stream:
        stream.write(raw)


class Budget:
    def __init__(self):
        self.end, self.query_end, self.bytes = time.monotonic() + 180, 0, 0

    def begin(self):
        self.query_end, self.bytes = min(self.end, time.monotonic() + 30), 0

    def remaining(self):
        remaining = self.query_end - time.monotonic()
        if remaining <= 0:
            raise ValueError("BAOSTOCK_TIMEOUT")
        return min(5, remaining)


def bounded_decompress(raw):
    decoder = zlib.decompressobj()
    result = decoder.decompress(raw, FRAME_CAP + 1)
    if len(result) > FRAME_CAP or not decoder.eof or decoder.unused_data or decoder.unconsumed_tail:
        raise ValueError("BAOSTOCK_CAPACITY")
    return result


def install_transport(module, budget):
    class SourceSocket(socket.socket):
        def connect(self, address):
            self.settimeout(budget.remaining())
            return super().connect(address)

        def send(self, data, flags=0):
            self.settimeout(budget.remaining())
            super().sendall(data, flags)
            return len(data)

        def recv(self, amount, flags=0):
            self.settimeout(budget.remaining())
            result = super().recv(min(amount, 8192), flags)
            if not result:
                raise ConnectionError("BAOSTOCK_CONNECTION_CLOSED")
            budget.bytes += len(result)
            if budget.bytes > FRAME_CAP:
                raise ValueError("BAOSTOCK_CAPACITY")
            return result

    module.socket = types.SimpleNamespace(
        socket=SourceSocket, AF_INET=socket.AF_INET, SOCK_STREAM=socket.SOCK_STREAM
    )
    module.zlib = types.SimpleNamespace(decompress=bounded_decompress)


def collect(sdk, output, request):
    from baostock.common import context
    from baostock.util import socketutil

    budget = Budget()
    install_transport(socketutil, budget)
    context.apiKey = "0"
    queries = []

    def query(operation, parameters, fields, maximum, call):
        budget.begin()
        started = now()
        result = call()
        rows = []
        if result.error_code == "0" and result.fields == fields:
            while result.next():
                budget.remaining()
                if result.error_code != "0" or len(rows) >= maximum:
                    raise ValueError("BAOSTOCK_INVALID")
                row = result.get_row_data()
                if (
                    type(row) is not list
                    or len(row) != len(fields)
                    or any(type(x) is not str or len(x) > 128 for x in row)
                ):
                    raise ValueError("BAOSTOCK_INVALID")
                rows.append(row)
        record = {
            "operation": operation,
            "parameters": parameters,
            "started_at": started,
            "received_at": now(),
            "error_code": result.error_code,
            "fields": result.fields,
            "rows": rows,
        }
        save(output / f"query-{len(queries):03d}.json", record)
        queries.append(record)
        if result.error_code != "0" or result.fields != fields:
            raise ValueError("BAOSTOCK_UNAVAILABLE")
        if sum(p.stat().st_size for p in output.iterdir() if p.is_file()) > CAP:
            raise ValueError("BAOSTOCK_CAPACITY")
        time.sleep(1)  # Once-daily, sequential low-rate source requests, never quote polling.
        budget.remaining()
        return rows

    try:
        budget.begin()
        login = sdk.login(user_id="anonymous", password="123456")
        save(output / "login.json", {"error_code": login.error_code, "received_at": now()})
        if login.error_code != "0":
            raise ValueError("BAOSTOCK_UNAVAILABLE")
        requested = datetime.fromisoformat(request["requested_at"])
        zone = ZoneInfo("Asia/Shanghai")
        local = requested.astimezone(zone).date()
        start, end = local - timedelta(days=240), local + timedelta(days=14)
        calendar = query(
            "calendar",
            {"start_date": str(start), "end_date": str(end)},
            CALENDAR,
            301,
            lambda: sdk.query_trade_dates(start_date=str(start), end_date=str(end)),
        )

        def closing(day):
            return datetime.combine(day, clock_time(15), zone).astimezone(UTC)

        traded = [date.fromisoformat(row[0]) for row in calendar if row[1] == "1"]
        past = [day for day in traded if closing(day) <= requested]
        if len(past) < 61 or not any(closing(day) > requested for day in traded):
            raise ValueError("BAOSTOCK_CALENDAR_INVALID")
        as_of = past[-1]
        if requested < datetime.combine(as_of, clock_time(17, 30), zone).astimezone(UTC):
            raise ValueError("BAOSTOCK_PUBLICATION_PENDING")
        pool = query(
            "pool", {"date": str(as_of)}, POOL, 50, lambda: sdk.query_sz50_stocks(date=str(as_of))
        )
        if len(pool) != 50 or len({row[1] for row in pool}) != 50:
            raise ValueError("BAOSTOCK_POOL_INVALID")
        query(
            "status",
            {"day": str(as_of)},
            STATUS,
            15000,
            lambda: sdk.query_all_stock(day=str(as_of)),
        )
        first = past[-61]
        for _, code, _ in sorted(pool, key=lambda x: x[1]):
            query(
                "basic:" + code,
                {"code": code, "code_name": ""},
                BASIC,
                1,
                lambda selected=code: sdk.query_stock_basic(code=selected),
            )
            parameters = {
                "code": code,
                "fields": ",".join(BARS),
                "start_date": str(first),
                "end_date": str(as_of),
                "frequency": "d",
                "adjustflag": "3",
            }
            query(
                "daily:" + code,
                parameters,
                BARS,
                100,
                lambda values=parameters: sdk.query_history_k_data_plus(**values),
            )
        raw = {
            "contract": "opportunities-baostock-raw/v1",
            "source_id": SOURCE,
            "started_at": request["requested_at"],
            "finished_at": now(),
            "sdk_version": importlib.metadata.version("baostock"),
            "queries": queries,
        }
        save(output / "raw.json", raw)
    finally:
        original_socket = getattr(context, "default_socket", None)
        if original_socket is not None:
            original_socket.close()  # Local close; logout would be another source request.


def main():
    if len(sys.argv) != 3:
        return 2
    packages, output = map(Path, sys.argv[1:])
    if not packages.is_absolute() or packages.name != "site-packages" or not output.is_absolute():
        return 2
    try:
        request = json.loads((output / "request.json").read_bytes())
        if (
            set(request) != {"contract", "source_id", "requested_at", "review_id"}
            or request["source_id"] != SOURCE
        ):
            return 2
        with (
            open(os.devnull, "w", encoding="utf-8") as quiet,
            contextlib.redirect_stdout(quiet),
            contextlib.redirect_stderr(quiet),
        ):
            site.addsitedir(str(packages))
            import baostock

            if importlib.metadata.version("baostock") != "0.9.4":
                raise ValueError("BAOSTOCK_VERSION_INVALID")
            collect(baostock, output, request)
        return 0
    except Exception as error:
        known = {
            "BAOSTOCK_TIMEOUT",
            "BAOSTOCK_CAPACITY",
            "BAOSTOCK_UNAVAILABLE",
            "BAOSTOCK_INVALID",
            "BAOSTOCK_POOL_INVALID",
            "BAOSTOCK_CALENDAR_INVALID",
            "BAOSTOCK_PUBLICATION_PENDING",
        }
        code = str(error)
        save(
            output / "failure.json",
            {
                "status": "unavailable",
                "reason_code": code if code in known else "BAOSTOCK_UNAVAILABLE",
                "finished_at": now(),
            },
        )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
