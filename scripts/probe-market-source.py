"""Bounded, read-only connectivity probe; not an approved market-data adapter.

The endpoint and field order are documented in AKShare's fund_etf_hist_em
implementation. This script prints metadata only and never persists quote rows.
A successful probe does not establish units, finality, calendar coverage, or
permission to collect, retain, display, or redistribute market data.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import time
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

ENDPOINT = "https://push2his.eastmoney.com/api/qt/stock/kline/get"
MAX_BYTES = 1_048_576


def parse_date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("Use an ISO date, for example 2026-09-16") from exc


def inspect_payload(payload: bytes, start: date, end: date) -> dict:
    """Validate shape without returning, normalizing, or storing quote values."""
    parsed = json.loads(payload)
    if not isinstance(parsed, dict) or parsed.get("rc") != 0:
        raise ValueError("unexpected_api_status")
    data = parsed.get("data")
    if not isinstance(data, dict) or str(data.get("code")) != "510300":
        raise ValueError("missing_or_mismatched_instrument")
    rows = data.get("klines")
    if not isinstance(rows, list) or not rows:
        raise ValueError("empty_or_missing_bars")
    dates: list[date] = []
    field_counts: set[int] = set()
    for row in rows:
        if not isinstance(row, str):
            raise ValueError("invalid_bar_shape")
        fields = row.split(",")
        field_counts.add(len(fields))
        if len(fields) != 11:
            raise ValueError("unexpected_field_count")
        trading_date = date.fromisoformat(fields[0])
        if not start <= trading_date <= end:
            raise ValueError("out_of_range_bar")
        numbers = [Decimal(value) for value in fields[1:]]
        if not all(number.is_finite() for number in numbers):
            raise ValueError("nonfinite_value")
        opening, closing, high, low, volume, turnover = numbers[:6]
        if min(opening, closing, high, low) <= 0 or min(volume, turnover) < 0:
            raise ValueError("invalid_price_or_volume")
        if high < max(opening, closing, low) or low > min(opening, closing, high):
            raise ValueError("invalid_ohlc_order")
        dates.append(trading_date)
    if dates != sorted(set(dates)):
        raise ValueError("duplicate_or_unordered_dates")
    return {
        "row_count": len(rows),
        "first_trading_date": dates[0].isoformat(),
        "last_trading_date": dates[-1].isoformat(),
        "field_counts": sorted(field_counts),
        "schema_status": "structurally_valid_only",
    }


def probe(start: date, end: date) -> dict:
    result = {
        "observed_at_utc": datetime.now(UTC).isoformat(),
        "endpoint": ENDPOINT,
        "symbol": "510300",
        "market_id": "1",
        "period": "daily",
        "adjustment": "none",
        "requested_start": start.isoformat(),
        "requested_end": end.isoformat(),
        "quote_rows_written": False,
        "units_verified": False,
        "calendar_verified": False,
        "source_finality_verified": False,
        "data_use_authorization": "not_established",
        "status": "failed",
    }
    params = {
        "fields1": "f1,f2,f3,f4,f5,f6",
        "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61,f116",
        "klt": "101",
        "fqt": "0",
        "beg": start.strftime("%Y%m%d"),
        "end": end.strftime("%Y%m%d"),
        "secid": "1.510300",
    }
    request = Request(
        ENDPOINT + "?" + urlencode(params),
        headers={"User-Agent": "laicai-source-audit/0.1", "Accept": "application/json"},
    )
    started = time.monotonic()
    try:
        with urlopen(request, timeout=5) as response:
            result["http_status"] = response.status
            payload = response.read(MAX_BYTES + 1)
        if len(payload) > MAX_BYTES:
            raise ValueError("response_size_limit_exceeded")
        result["response_bytes"] = len(payload)
        result["response_sha256"] = hashlib.sha256(payload).hexdigest()
        result.update(inspect_payload(payload, start, end))
        result["status"] = "reachable_with_structurally_valid_data"
    except HTTPError as exc:
        result["http_status"] = exc.code
        result["error_type"] = type(exc).__name__
    except URLError as exc:
        result["error_type"] = type(exc).__name__
        # Exception text may contain proxy credentials or machine information.
        result["reason_type"] = type(exc.reason).__name__
    except (TimeoutError, OSError, ValueError, InvalidOperation) as exc:
        result["error_type"] = type(exc).__name__
    result["elapsed_seconds"] = round(time.monotonic() - started, 3)
    return result


def main() -> int:
    shanghai_today = datetime.now(timezone(timedelta(hours=8))).date()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", type=parse_date, default=shanghai_today - timedelta(days=365))
    parser.add_argument("--end", type=parse_date, default=shanghai_today)
    parser.add_argument("--deadline", type=int, choices=range(6, 31), default=15)
    parser.add_argument("--_worker", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.start > args.end or (args.end - args.start).days > 366:
        parser.error("Require start <= end and a range no longer than 366 days")
    if args._worker:
        result = probe(args.start, args.end)
        print(json.dumps(result, ensure_ascii=True, indent=2))
        return 0 if result["status"] == "reachable_with_structurally_valid_data" else 1
    try:
        completed = subprocess.run(
            [
                sys.executable,
                str(Path(__file__).resolve()),
                "--_worker",
                "--start",
                args.start.isoformat(),
                "--end",
                args.end.isoformat(),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=args.deadline,
            check=False,
        )
    except subprocess.TimeoutExpired:
        print(
            json.dumps(
                {
                    "status": "failed",
                    "error_type": "HardDeadlineExceeded",
                    "deadline_seconds": args.deadline,
                    "quote_rows_written": False,
                }
            )
        )
        return 1
    if completed.stdout:
        print(completed.stdout, end="")
    else:
        # Keep tracebacks, environment details, and raw upstream responses private.
        print(json.dumps({"status": "failed", "error_type": "ProbeWorkerFailed"}))
    return completed.returncode


if __name__ == "__main__":
    raise SystemExit(main())
