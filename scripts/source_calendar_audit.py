"""Read-only 2025/2026 calendar audit, not a production calendar provider.

Three bounded GET requests: Sina's encoded calendar and two SSE annual notices.
No prices, credentials, registration, output files, or production enablement.
The format-139 decoder follows AKShare's documented hk_js_decode calendar path;
it never evaluates downloaded JavaScript or imports downloaded Python code.
Reference: https://github.com/akfamily/akshare/blob/main/akshare/stock/cons.py
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import time
from datetime import UTC, date, datetime, timedelta
from html.parser import HTMLParser
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

MAX_BYTES = 1_048_576
SINA_URL = "https://finance.sina.com.cn/realstock/company/klc_td_sh.txt"
SSE_URLS = {
    2025: "https://www.sse.com.cn/disclosure/announcement/general/c/c_20241223_10767108.shtml",
    2026: "https://www.sse.com.cn/disclosure/announcement/general/c/c_20251222_10802507.shtml",
}
HOLIDAY_NAMES = {
    2025: ("元旦", "春节", "清明节", "劳动节", "端午节", "国庆节、中秋节"),
    2026: ("元旦", "春节", "清明节", "劳动节", "端午节", "中秋节", "国庆节"),
}


class Bits:
    def __init__(self, encoded: str):
        alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
        if not encoded or any(char not in alphabet for char in encoded):
            raise ValueError("invalid_calendar_alphabet")
        self.values = [alphabet.index(char) for char in encoded]
        self.position = 0

    def read(self, width: int) -> int:
        if not 0 <= width <= 30 or self.position + width > len(self.values) * 6:
            raise ValueError("truncated_or_invalid_bit_width")
        value = 0
        for shift in range(width):
            index, offset = divmod(self.position, 6)
            value |= ((self.values[index] >> offset) & 1) << shift
            self.position += 1
        return value

    def signed_run(self) -> int:
        sign = self.read(1) * 2 - 1
        magnitude = 1
        while self.read(1):
            magnitude += 1
            if magnitude > 10:
                raise ValueError("invalid_run_length")
        return sign * magnitude


def decode_calendar(payload: bytes) -> list[date]:
    """Accept only a scalar encoded calendar; never execute upstream code."""
    text = payload.decode("ascii").strip()
    match = re.fullmatch(
        r'(?:var\s+)?([A-Za-z_]\w*)\s*=\s*"([A-Za-z0-9+/]+)"\s*;?'
        r"(?:\s*var\s+KLC_TD_SH\s*=\s*\1\s*;)?",
        text,
    )
    if not match:
        raise ValueError("unexpected_calendar_wrapper")
    bits = Bits(match.group(2))
    if bits.read(12) != 139 or (63 ^ bits.read(6)) > 1:
        raise ValueError("unsupported_calendar_format")
    day_index = bits.read(18) - 1
    final_index = bits.read(18)
    if not 0 < final_index - day_index <= 40_000:
        raise ValueError("invalid_calendar_span")
    base = date(1970, 1, 1) + timedelta(days=7657)
    result: list[date] = []
    width_units = 0
    remaining = -1
    while day_index < final_index:
        day_index += 1
        weekday_offset = day_index % 7
        if weekday_offset in (3, 4):
            day_index += 5 - weekday_offset
        current = base + timedelta(days=day_index)
        if remaining <= 0:
            if bits.read(1):
                width_units += bits.signed_run()
            remaining = bits.read(3 * width_units) + 1
            if not result:
                result.append(current)
                remaining -= 1
        else:
            result.append(current)
        remaining -= 1
    # Match the historical correction in AKShare, not a current-date inference.
    missing_historical_day = date(1992, 5, 4)
    if result and result[0] <= missing_historical_day <= result[-1]:
        if missing_historical_day not in result:
            result.append(missing_historical_day)
            result.sort()
    if not result or result != sorted(set(result)):
        raise ValueError("empty_or_duplicate_calendar")
    return result


class TextOnly(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def parse_sse_notices(payload: bytes, year: int) -> set[date]:
    """Require every named holiday and an explicit resumption day; fail closed."""
    if year not in HOLIDAY_NAMES:
        raise ValueError("unverified_year")
    parser = TextOnly()
    parser.feed(payload.decode("utf-8"))
    text = re.sub(r"\s+", "", "".join(parser.parts))
    if f"上海证券交易所{year}年部分节假日休市安排" not in text:
        raise ValueError("wrong_notice_year_or_title")
    rows = re.findall(r"（[一二三四五六七八九十]+）([^：]+)：(.*?起照常开市。)", text)
    if tuple(name for name, _ in rows) != HOLIDAY_NAMES[year]:
        raise ValueError("unexpected_holiday_sections")
    closed: set[date] = set()
    for _, paragraph in rows:
        match = re.fullmatch(
            r"(\d+)月(\d+)日（星期[一二三四五六日天]）"
            r"(?:至(\d+)月(\d+)日（星期[一二三四五六日天]）)?休市，"
            r"(\d+)月(\d+)日（星期[一二三四五六日天]）起照常开市。",
            paragraph,
        )
        if not match:
            raise ValueError("unrecognized_holiday_range")
        sm, sd, em, ed, rm, rd = match.groups()
        start = date(year, int(sm), int(sd))
        end = date(year, int(em or sm), int(ed or sd))
        resume = date(year, int(rm), int(rd))
        if not start <= end < resume or (resume - end).days > 3:
            raise ValueError("invalid_holiday_range")
        for offset in range((resume - start).days):
            day = start + timedelta(days=offset)
            if day > end and day.weekday() < 5:
                raise ValueError("unexplained_resumption_gap")
            closed.add(day)
    return closed


def compare_year(dates: list[date], year: int, closed: set[date]) -> dict:
    start, end = date(year, 1, 1), date(year, 12, 31)
    expected = {
        day
        for offset in range((end - start).days + 1)
        if (day := start + timedelta(days=offset)).weekday() < 5 and day not in closed
    }
    actual = {day for day in dates if day.year == year}
    missing = sorted(expected - actual)
    unexpected = sorted(actual - expected)
    return {
        "year": year,
        "expected_sessions": len(expected),
        "actual_sessions": len(actual),
        "expected_first": min(expected).isoformat(),
        "expected_last": max(expected).isoformat(),
        "missing_session_count": len(missing),
        "unexpected_session_count": len(unexpected),
        "missing_samples": [item.isoformat() for item in missing[:10]],
        "unexpected_samples": [item.isoformat() for item in unexpected[:10]],
        "matches_annual_notice": not missing and not unexpected,
    }


def fetch(url: str) -> tuple[bytes, dict]:
    request = Request(url, headers={"User-Agent": "laicai-calendar-audit/0.1"})
    with urlopen(request, timeout=5) as response:
        payload = response.read(MAX_BYTES + 1)
        if len(payload) > MAX_BYTES:
            raise ValueError("response_size_limit_exceeded")
        metadata = {
            "url": url,
            "http_status": response.status,
            "bytes": len(payload),
            "sha256": hashlib.sha256(payload).hexdigest(),
        }
    return payload, metadata


def audit() -> dict:
    result: dict = {
        "observed_at_utc": datetime.now(UTC).isoformat(),
        "status": "failed",
        "prices_requested": False,
        "files_written": False,
        "data_use_authorization": "not_established",
        "production_ready": False,
        "sources": [],
    }
    started = time.monotonic()
    try:
        payload, metadata = fetch(SINA_URL)
        result["sources"].append(metadata)
        dates = decode_calendar(payload)
        result["calendar_rows"] = len(dates)
        result["calendar_first"] = dates[0].isoformat()
        result["calendar_last"] = dates[-1].isoformat()
        result["years"] = []
        for year, url in SSE_URLS.items():
            payload, metadata = fetch(url)
            result["sources"].append(metadata)
            closed = parse_sse_notices(payload, year)
            result["years"].append(compare_year(dates, year, closed))
        result["status"] = (
            "calendar_matches_annual_notices_only"
            if all(item["matches_annual_notice"] for item in result["years"])
            else "calendar_coverage_mismatch"
        )
    except HTTPError as exc:
        result["http_status"] = exc.code
        result["error_type"] = type(exc).__name__
    except URLError as exc:
        result["error_type"] = type(exc).__name__
        result["reason_type"] = type(exc.reason).__name__
    except (TimeoutError, OSError, ValueError) as exc:
        result["error_type"] = type(exc).__name__
    result["elapsed_seconds"] = round(time.monotonic() - started, 3)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deadline", type=int, choices=range(6, 31), default=20)
    parser.add_argument("--_worker", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args._worker:
        result = audit()
        print(json.dumps(result, indent=2))
        return 0 if result["status"] == "calendar_matches_annual_notices_only" else 1
    try:
        completed = subprocess.run(
            [sys.executable, str(Path(__file__).resolve()), "--_worker"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=args.deadline,
            check=False,
        )
    except subprocess.TimeoutExpired:
        print(json.dumps({"status": "failed", "error_type": "HardDeadlineExceeded"}))
        return 1
    print(completed.stdout or '{"status":"failed","error_type":"AuditWorkerFailed"}', end="")
    return completed.returncode


if __name__ == "__main__":
    raise SystemExit(main())
