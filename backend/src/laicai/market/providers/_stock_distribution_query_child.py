"""Standalone stdlib-only reader of two bounded rounds of one public SSE query.

This file is executed directly with ``-I -S``. It deliberately imports no
application, SDK, site-packages, configuration, database or subprocess module.
Only the parent may interpret the returned original bytes as display evidence.
"""

import base64
import json
import os
import sys
import threading
import time
from datetime import UTC, datetime
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

MAX_PAGES = 8
PAGE_SIZE = 5
MAX_HTTP_BYTES = 65_536
MAX_TOTAL_BYTES = 524_288
TOTAL_SECONDS = 40
MAX_OUTPUT_BYTES = 800 * 1024
TIMEOUT_EXIT_CODE = 3
REFERER = (
    "https://www.sse.com.cn/assortment/stock/list/info/company/index.shtml?COMPANY_CODE=600519"
)
_BASE_URL = (
    "https://query.sse.com.cn/commonQuery.do"
    "?sqlId=COMMON_SSE_CP_GPJCTPZ_GPLB_LRFP_FH_L&isPagination=true&COMPANY_CODE=600519"
    "&IS_STAR=0&CONDITION_ZBA=1&CONDITION_ZBB=&pageHelp.pageSize=5"
)


def request_url(page_no):
    """No caller-selected identity, source, ordering, dates or extra parameters."""
    if type(page_no) is not int or not 1 <= page_no <= MAX_PAGES:
        raise ValueError("QUERY_PAGE_INVALID")
    return (
        f"{_BASE_URL}&pageHelp.pageNo={page_no}&pageHelp.beginPage={page_no}"
        f"&pageHelp.endPage={page_no}&pageHelp.cacheSize=1"
    )


_URLS = frozenset(request_url(page) for page in range(1, MAX_PAGES + 1))


def utc_now():
    return datetime.now(UTC)


def remaining(deadline):
    seconds = deadline - time.monotonic()
    if not 0 < seconds <= TOTAL_SECONDS:
        raise ValueError("QUERY_TIMEOUT")
    return min(8, seconds)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError("QUERY_REDIRECT_REJECTED")


def _read_timeout(response, deadline):
    timeout = remaining(deadline)
    # HTTPResponse.read1 performs at most one buffered/raw body read. Tighten
    # the existing TLS socket timeout as the absolute deadline approaches.
    # A completed HTTPResponse has fp=None; its next read1 returns EOF locally.
    if response.fp is not None:
        response.fp.raw._sock.settimeout(timeout)


def download(url, *, deadline, byte_budget=MAX_HTTP_BYTES):
    if not isinstance(url, str) or url not in _URLS:
        raise ValueError("QUERY_URL_REJECTED")
    if type(byte_budget) is not int or not 1 <= byte_budget <= MAX_HTTP_BYTES:
        raise ValueError("QUERY_BYTE_BUDGET_INVALID")
    try:
        request = Request(
            url,
            headers={
                "Referer": REFERER,
                "User-Agent": "laicai-local-source-review/0.1",
                "Accept": "application/json",
                "Accept-Encoding": "identity",
            },
        )
        with build_opener(ProxyHandler({}), _NoRedirect()).open(
            request, timeout=remaining(deadline)
        ) as response:
            remaining(deadline)
            if response.status != 200 or response.geturl() != url:
                raise ValueError("QUERY_RESPONSE_REJECTED")
            chunks, size = [], 0
            while True:
                _read_timeout(response, deadline)
                chunk = response.read1(min(65_536, byte_budget + 1 - size))
                remaining(deadline)
                if not isinstance(chunk, bytes):
                    raise ValueError("QUERY_RESPONSE_REJECTED")
                if not chunk:
                    return b"".join(chunks)
                size += len(chunk)
                if size > byte_budget:
                    raise ValueError("QUERY_RESPONSE_TOO_LARGE")
                chunks.append(chunk)
    except Exception:
        # Neither an HTTP error's body/location nor exception text leaves here.
        remaining(deadline)
        raise ValueError("QUERY_READ_FAILED") from None


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("QUERY_JSON_INVALID")
        result[key] = value
    return result


def _constant(_):
    raise ValueError("QUERY_JSON_INVALID")


def pagination(raw, page_no):
    """Read only strict small pagination metadata to bound subsequent requests."""
    try:
        if type(raw) is not bytes or not 0 < len(raw) <= MAX_HTTP_BYTES:
            raise ValueError
        body = json.loads(raw.decode("utf-8"), object_pairs_hook=_object, parse_constant=_constant)
        page = body["pageHelp"]
        total, pages = page["total"], page["pageCount"]
        if (
            type(body) is not dict
            or type(page) is not dict
            or type(total) is not int
            or not 1 <= total <= MAX_PAGES * PAGE_SIZE
            or type(pages) is not int
            or not 1 <= pages <= MAX_PAGES
            or pages != (total + PAGE_SIZE - 1) // PAGE_SIZE
            or not 1 <= page_no <= pages
            or any(
                type(page.get(key)) is not int or page[key] != value
                for key, value in {
                    "pageNo": page_no,
                    "pageSize": PAGE_SIZE,
                    "beginPage": page_no,
                    "endPage": page_no,
                    "cacheSize": 1,
                }.items()
            )
            or type(body.get("result")) is not list
            or len(body["result"]) != min(PAGE_SIZE, max(0, total - (page_no - 1) * PAGE_SIZE))
        ):
            raise ValueError
        return total, pages
    except Exception:
        raise ValueError("QUERY_PAGINATION_INVALID") from None


def collect_documents(*, deadline, clock=utc_now):
    started = clock()
    documents, total_bytes, expected = [], 0, None
    for _round in range(2):
        page_no = 1
        while expected is None or page_no <= expected[1]:
            remaining(deadline)
            url = request_url(page_no)
            budget = min(MAX_HTTP_BYTES, MAX_TOTAL_BYTES - total_bytes)
            if budget <= 0:
                raise ValueError("QUERY_TOTAL_TOO_LARGE")
            raw = download(url, deadline=deadline, byte_budget=budget)
            remaining(deadline)
            received = clock()
            total_bytes += len(raw)
            if total_bytes > MAX_TOTAL_BYTES:
                raise ValueError("QUERY_TOTAL_TOO_LARGE")
            metadata = pagination(raw, page_no)
            if expected is None:
                expected = metadata
            elif expected != metadata:
                raise ValueError("QUERY_PAGINATION_CHANGED")
            documents.append(
                {
                    "request_url": url,
                    "body_b64": base64.b64encode(raw).decode("ascii"),
                    "received_at": received.isoformat(),
                }
            )
            page_no += 1
    remaining(deadline)
    completed = clock()
    return {
        "started_at": started.isoformat(),
        "completed_at": completed.isoformat(),
        "documents": documents,
    }


def _deadline_exit():
    # A daemon watchdog also bounds slow TLS/header/chunk framing or a blocked
    # stdout write, which socket inactivity timeouts alone cannot bound.
    os._exit(TIMEOUT_EXIT_CODE)


def main():
    if len(sys.argv) != 1:
        return 2
    deadline = time.monotonic() + TOTAL_SECONDS
    timer = threading.Timer(max(0, deadline - time.monotonic()), _deadline_exit)
    timer.daemon = True
    try:
        timer.start()
        payload = collect_documents(deadline=deadline)
        raw = json.dumps(payload, separators=(",", ":"), allow_nan=False).encode("utf-8")
        if len(raw) > MAX_OUTPUT_BYTES:
            raise ValueError("QUERY_OUTPUT_TOO_LARGE")
        remaining(deadline)
        if sys.stdout.buffer.write(raw) != len(raw):
            raise ValueError("QUERY_OUTPUT_INCOMPLETE")
        sys.stdout.buffer.flush()
        remaining(deadline)
        return 0
    except ValueError as error:
        return TIMEOUT_EXIT_CODE if str(error) == "QUERY_TIMEOUT" else 2
    except (Exception, KeyboardInterrupt, SystemExit):
        return 2
    finally:
        timer.cancel()


if __name__ == "__main__":
    raise SystemExit(main())
