"""One disposable, credential-free public profile reader; no DB or grandchildren."""

import contextlib
import os
import socket
import sys
import threading
import time
from datetime import UTC, date, datetime, timedelta
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from zoneinfo import ZoneInfo

from laicai.market.providers.baostock_transport import BaoStockTransportError, _network_lock
from laicai.market.providers.stock_profile_transport import (
    FAILURE_EXIT_CODES,
    MAX_OUTPUT_BYTES,
    SDK_EXIT_CODES,
    SOURCE_EXIT_CODES,
    TOTAL_SECONDS,
)

BASE_URL = "https://query.sse.com.cn/commonQuery.do"
REFERER = (
    "https://www.sse.com.cn/assortment/stock/list/info/company/index.shtml?COMPANY_CODE=600519"
)
COMPANY_URL = (
    BASE_URL
    + "?sqlId=COMMON_SSE_CP_GPJCTPZ_GPLB_GPGK_GSGK_C&isPagination=false&COMPANY_CODE=600519"
)
SHARES_URL = (
    BASE_URL
    + "?sqlId=COMMON_SSE_CP_GPJCTPZ_GPLB_GPGK_GBJG_C&isPagination=false&COMPANY_CODE=600519"
)
DISTRIBUTIONS_URL = (
    BASE_URL + "?sqlId=COMMON_SSE_CP_GPJCTPZ_GPLB_LRFP_FH_L&isPagination=true&COMPANY_CODE=600519"
    "&IS_STAR=0&CONDITION_ZBA=1&CONDITION_ZBB=&pageHelp.pageSize=5&pageHelp.pageNo=1"
    "&pageHelp.beginPage=1&pageHelp.endPage=1&pageHelp.cacheSize=1"
)
URLS = {"company": COMPANY_URL, "shares": SHARES_URL, "distributions": DISTRIBUTIONS_URL}
MAX_HTTP_BYTES = 256 * 1024
CODE = "sh.600519"
BASIC_FIELDS = ("code", "code_name", "ipoDate", "outDate", "type", "status")
INDUSTRY_FIELDS = ("updateDate", "code", "code_name", "industry", "industryClassification")
QUOTE_FIELDS = (
    "date",
    "code",
    "open",
    "high",
    "low",
    "close",
    "volume",
    "amount",
    "adjustflag",
    "turn",
    "tradestatus",
    "pctChg",
    "peTTM",
    "pbMRQ",
    "psTTM",
    "pcfNcfTTM",
    "isST",
)
PROFIT_FIELDS = (
    "code",
    "pubDate",
    "statDate",
    "roeAvg",
    "npMargin",
    "gpMargin",
    "netProfit",
    "epsTTM",
    "MBRevenue",
    "totalShare",
    "liqaShare",
)
# The installed pinned SDK's own constants, not server messages or a claim that
# one low-level network cause has been identified. Never emit the raw code/msg.
_CLIENT_TRANSPORT_ERRORS = frozenset(f"100020{index:02d}" for index in range(1, 9))


class SdkCollectionRejected(ValueError):
    def __init__(self, stage, kind):
        if (stage, kind) not in SDK_EXIT_CODES:
            raise ValueError("STOCK_PROFILE_SDK_UNAVAILABLE")
        super().__init__("STOCK_PROFILE_SDK_UNAVAILABLE")
        self.exit_code = SDK_EXIT_CODES[(stage, kind)]


class SourceCollectionRejected(ValueError):
    def __init__(self, stage, kind):
        pair = (stage, kind)
        if pair not in SOURCE_EXIT_CODES:
            raise ValueError("STOCK_PROFILE_SOURCE_UNAVAILABLE")
        super().__init__(
            "STOCK_PROFILE_TIMEOUT"
            if pair == ("runtime", "timeout")
            else "STOCK_PROFILE_SOURCE_UNAVAILABLE"
        )
        self.exit_code = SOURCE_EXIT_CODES[pair]


def _sdk_call(stage, operation, *, fields=None):
    try:
        result = operation()
        code = None if result is None else result.error_code
        if code != "0":
            kind = (
                "client_transport_rejected"
                if code is None or code in _CLIENT_TRANSPORT_ERRORS
                else "service_rejected"
            )
            raise SdkCollectionRejected(stage, kind)
        if fields is not None and tuple(result.fields) != fields:
            raise SdkCollectionRejected(stage, "fields_mismatch")
        return result
    except SdkCollectionRejected:
        raise
    except Exception:
        raise SdkCollectionRejected(stage, "call_failed") from None


def utc_now():
    return datetime.now(UTC)


def query_window(started):
    if started.utcoffset() is None:
        raise ValueError("STOCK_PROFILE_REVIEW_PERIOD_EXPIRED")
    local = started.astimezone(ZoneInfo("Asia/Shanghai"))
    if local.year != 2026:
        raise ValueError("STOCK_PROFILE_REVIEW_PERIOD_EXPIRED")
    end = local.date() - timedelta(days=1)
    if end < date(2026, 1, 1):
        raise ValueError("STOCK_PROFILE_RANGE_NOT_AVAILABLE")
    return max(end - timedelta(days=30), date(2026, 1, 1)), end


def remaining(deadline):
    value = deadline - time.monotonic()
    if value <= 0:
        raise SourceCollectionRejected("runtime", "timeout")
    return min(8, value)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError("STOCK_PROFILE_REDIRECT_REJECTED")


def download(url, *, deadline):
    if url not in URLS.values():
        raise ValueError("STOCK_PROFILE_URL_REJECTED")
    try:
        request = Request(
            url, headers={"Referer": REFERER, "User-Agent": "laicai-local-research/0.1"}
        )
        with build_opener(ProxyHandler({}), _NoRedirect()).open(
            request, timeout=remaining(deadline)
        ) as response:
            if response.status != 200 or response.geturl() != url:
                raise ValueError("STOCK_PROFILE_RESPONSE_REJECTED")
            chunks, size = [], 0
            while True:
                remaining(deadline)
                chunk = response.read(min(65_536, MAX_HTTP_BYTES + 1 - size))
                if not chunk:
                    return b"".join(chunks)
                size += len(chunk)
                if size > MAX_HTTP_BYTES:
                    raise ValueError("STOCK_PROFILE_RESPONSE_TOO_LARGE")
                chunks.append(chunk)
    except HTTPError:
        raise ValueError("STOCK_PROFILE_RESPONSE_REJECTED") from None
    except (URLError, OSError, TimeoutError):
        raise ValueError("STOCK_PROFILE_NETWORK_UNAVAILABLE") from None


def read_rows(result, fields, maximum, *, deadline=None):
    if deadline is not None:
        remaining(deadline)
    if result is None or result.error_code != "0" or tuple(result.fields) != fields:
        raise ValueError("STOCK_PROFILE_SDK_UNAVAILABLE")
    rows = []
    while result.next():
        if deadline is not None:
            remaining(deadline)
        if result.error_code != "0" or len(rows) >= maximum:
            raise ValueError("STOCK_PROFILE_SDK_RESPONSE_INVALID")
        row = result.get_row_data()
        if deadline is not None:
            remaining(deadline)
        if (
            not isinstance(row, list)
            or len(row) != len(fields)
            or any(not isinstance(value, str) or len(value) > 128 for value in row)
        ):
            raise ValueError("STOCK_PROFILE_SDK_RESPONSE_INVALID")
        rows.append(row)
    if deadline is not None:
        remaining(deadline)
    if result.error_code != "0":
        raise ValueError("STOCK_PROFILE_SDK_UNAVAILABLE")
    return {"fields": list(fields), "rows": rows}


def sdk_documents(sdk, *, deadline, clock=utc_now):
    started = clock()
    # Conservative previous-day cutoff, not an intraday or realtime source.
    start, end = query_window(started)
    remaining(deadline)
    _sdk_call("login", lambda: sdk.login(user_id="anonymous", password="123456"))
    documents = {}

    def read(name, operation, fields, maximum):
        remaining(deadline)
        result = _sdk_call(name, operation, fields=fields)
        try:
            body = read_rows(result, fields, maximum, deadline=deadline)
        except SourceCollectionRejected:
            raise
        except Exception:
            raise SdkCollectionRejected(name, "rows_invalid") from None
        documents[name] = {"body": body, "received_at": clock()}

    read("basic", lambda: sdk.query_stock_basic(code=CODE), BASIC_FIELDS, 1)
    read("industry", lambda: sdk.query_stock_industry(code=CODE), INDUSTRY_FIELDS, 1)
    read(
        "quote",
        lambda: sdk.query_history_k_data_plus(
            CODE,
            ",".join(QUOTE_FIELDS),
            start_date=start.isoformat(),
            end_date=end.isoformat(),
            frequency="d",
            adjustflag="3",
        ),
        QUOTE_FIELDS,
        32,
    )
    # Explicit reviewed quarter, never a claim that Q2 is the latest published report.
    read("profit", lambda: sdk.query_profit_data(code=CODE, year=2026, quarter=2), PROFIT_FIELDS, 1)
    if clock() < started:
        raise ValueError("STOCK_PROFILE_CLOCK_REGRESSED")
    remaining(deadline)
    return documents


def collect_documents(*, fetch=download, clock=utc_now):
    started = clock()
    query_window(started)
    deadline = time.monotonic() + TOTAL_SECONDS
    documents = {}
    for name, url in URLS.items():
        remaining(deadline)
        try:
            body = fetch(url, deadline=deadline)
        except SourceCollectionRejected:
            raise
        except Exception as error:
            kind = {
                "STOCK_PROFILE_NETWORK_UNAVAILABLE": "network_unavailable",
                "STOCK_PROFILE_RESPONSE_REJECTED": "response_rejected",
                "STOCK_PROFILE_REDIRECT_REJECTED": "response_rejected",
                "STOCK_PROFILE_RESPONSE_TOO_LARGE": "response_too_large",
            }.get(str(error), "call_failed")
            raise SourceCollectionRejected(name, kind) from None
        documents[name] = {
            "body": body,
            "received_at": clock(),
            "request_url": url,
        }
    # Do not hold the SDK's shared socket lock during independent SSE requests.
    try:
        with _network_lock(timeout_seconds=min(5, remaining(deadline))):
            socket.setdefaulttimeout(remaining(deadline))
            import baostock
            from baostock.common import context

            context.apiKey = "0"
            try:
                documents.update(sdk_documents(baostock, deadline=deadline, clock=clock))
            finally:
                source_socket = getattr(context, "default_socket", None)
                if source_socket is not None:
                    try:
                        source_socket.close()
                    except BaseException:
                        # Do not release the source lock with an unknown socket.
                        # This direct interpreter owns both OS resources.
                        os._exit(2)
    except BaoStockTransportError:
        raise SourceCollectionRejected("lock", "busy") from None
    remaining(deadline)
    finished = clock()
    if finished < started:
        raise ValueError("STOCK_PROFILE_CLOCK_REGRESSED")
    return documents, finished


def _deadline_exit():
    os._exit(SOURCE_EXIT_CODES[("runtime", "timeout")])


def main():
    timer = None
    try:
        if len(sys.argv) != 1:
            return 2
        # Bounds source framing, SDK loops and stdout flush as well as ordinary
        # inactivity timeouts. The parent still owns its separate stop reserve.
        deadline = time.monotonic() + TOTAL_SECONDS
        timer = threading.Timer(TOTAL_SECONDS, _deadline_exit)
        timer.daemon = True
        timer.start()
        with open(os.devnull, "w", encoding="utf-8") as quiet:
            with contextlib.redirect_stdout(quiet), contextlib.redirect_stderr(quiet):
                try:
                    from laicai.market.providers.stock_profiles import parse_stock_profile
                except Exception:
                    raise SourceCollectionRejected("bootstrap", "import_failed") from None

                documents, received = collect_documents()
                remaining(deadline)
                try:
                    batch = parse_stock_profile(documents, received_at=received, now=utc_now())
                    output = batch.model_dump_json().encode("utf-8")
                except Exception:
                    raise SourceCollectionRejected("parse", "payload_invalid") from None
        if len(output) > MAX_OUTPUT_BYTES:
            return 2
        remaining(deadline)
        if sys.stdout.buffer.write(output) != len(output):
            return 2
        sys.stdout.buffer.flush()
        remaining(deadline)
        return 0
    except (SdkCollectionRejected, SourceCollectionRejected) as error:
        if error.exit_code not in FAILURE_EXIT_CODES.values():
            return 2
        return error.exit_code
    except (Exception, SystemExit):
        # No server text, traceback, URLs, arguments or SDK repr in the parent protocol.
        return 2
    finally:
        if timer is not None:
            timer.cancel()


if __name__ == "__main__":
    raise SystemExit(main())
