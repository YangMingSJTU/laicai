"""Anonymous, bounded SSE disclosure collection for local display only.

No arbitrary URL, code, date range, cookies, proxy or financial permissions.
An incomplete/changed listing or unsupported document rejects the entire batch.
"""

import hashlib
import json
import math
import os
import re
import subprocess
import sys
import time
import unicodedata
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from pydantic import ValidationError

from laicai.market.distribution_contract import (
    DOCUMENT_PATTERN,
    ZONE,
    DistributionBatch,
    DistributionRecord,
    digest,
)

LIST_URL = "https://query.sse.com.cn/commonQuery.do"
REFERER = "https://www.sse.com.cn/disclosure/fund/announcement/index.shtml"
SQL_ID = "COMMON_PL_JJXX_JJGG_NEW_L"
MAX_BYTES = 2 * 1024 * 1024
PAGE_SIZE = 25
MAX_PAGES = 20
MAX_DOCUMENTS = 8
TOTAL_SECONDS = 60
START = date(2026, 1, 5)
TITLE = "华泰柏瑞沪深300交易型开放式指数证券投资基金分红公告"


class DisclosureRejected(ValueError):
    pass


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise DisclosureRejected("DISCLOSURE_REDIRECT_REJECTED")


def _remaining(deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise DisclosureRejected("DISCLOSURE_TIMEOUT")
    return min(10, remaining)


def download(url, *, deadline):
    if not (url.startswith(LIST_URL + "?") or DOCUMENT_PATTERN.fullmatch(url)):
        raise DisclosureRejected("DISCLOSURE_URL_REJECTED")
    request = Request(
        url,
        headers={"Referer": REFERER, "User-Agent": "laicai-local-research/0.1"},
    )
    try:
        with build_opener(ProxyHandler({}), _NoRedirect()).open(
            request, timeout=_remaining(deadline)
        ) as response:
            if response.status != 200 or response.geturl() != url:
                raise DisclosureRejected("DISCLOSURE_RESPONSE_REJECTED")
            chunks, size = [], 0
            while True:
                _remaining(deadline)
                chunk = response.read(65_536)
                if not chunk:
                    break
                size += len(chunk)
                if size > MAX_BYTES:
                    raise DisclosureRejected("DISCLOSURE_RESPONSE_TOO_LARGE")
                chunks.append(chunk)
            return b"".join(chunks)
    except (URLError, OSError, TimeoutError):
        raise DisclosureRejected("DISCLOSURE_NETWORK_UNAVAILABLE") from None


def listing_url(start, end, page):
    return (
        LIST_URL
        + "?"
        + urlencode(
            {
                "isPagination": "true",
                "pageHelp.pageSize": PAGE_SIZE,
                "pageHelp.pageNo": page,
                "pageHelp.beginPage": page,
                "pageHelp.endPage": page,
                "pageHelp.cacheSize": 1,
                "type": "inParams",
                "sqlId": SQL_ID,
                "SECURITY_CODE": "510300",
                "TITLE": "",
                "START_DATE": start.isoformat(),
                "END_DATE": end.isoformat(),
                "DATE_DESC": "1",
                "BULLETIN_TYPE": "",
            }
        )
    )


def parse_listing(raw, *, start, end, page, expected_total=None):
    try:
        value = json.loads(raw)
        paging = value["pageHelp"]
        rows = value["result"]
        total, pages = paging["total"], paging["pageCount"]
        if (
            not isinstance(rows, list)
            or type(total) is not int
            or not 0 <= total <= PAGE_SIZE * MAX_PAGES
            or type(pages) is not int
            or value.get("sqlId") != SQL_ID
            or type(paging["pageNo"]) is not int
            or type(paging["pageSize"]) is not int
            or pages != max(1, math.ceil(total / PAGE_SIZE))
            or paging["pageNo"] != page
            or paging["pageSize"] != PAGE_SIZE
            or rows != paging["data"]
            or (expected_total is not None and total != expected_total)
            or len(rows) != max(0, min(PAGE_SIZE, total - (page - 1) * PAGE_SIZE))
            or any(value.get(name) for name in ("actionErrors", "fieldErrors", "actionMessages"))
        ):
            raise ValueError
        for offset, row in enumerate(rows, start=(page - 1) * PAGE_SIZE + 1):
            published = date.fromisoformat(row["SSEDATE"])
            if (
                row["SECURITY_CODE"] != "510300"
                or row["NUM"] != str(offset)
                or published.isoformat() != row["SSEDATE"]
                or not start <= published <= end
                or not isinstance(row["TITLE"], str)
                or not 1 <= len(row["TITLE"]) <= 300
                or not isinstance(row["ORG_BULLETIN_TYPE_DESC"], str)
                or not isinstance(row["URL"], str)
                or len(row["URL"]) > 256
            ):
                raise ValueError
        return rows, total, pages
    except (KeyError, TypeError, ValueError, UnicodeError):
        raise DisclosureRejected("DISCLOSURE_LISTING_INVALID") from None


def extract_pdf(raw, *, timeout=10):
    if not raw.startswith(b"%PDF-") or len(raw) > MAX_BYTES:
        raise DisclosureRejected("DISCLOSURE_PDF_INVALID")
    env = {
        key: value
        for key, value in os.environ.items()
        if key.lower() in {"systemroot", "windir", "temp", "tmp", "lang", "lc_all"}
    }
    try:
        result = subprocess.run(
            [sys.executable, "-I", str(Path(__file__).with_name("_sse_pdf_child.py"))],
            input=raw,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=timeout,
            env=env,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            check=False,
        )
        if result.returncode != 0 or len(result.stdout) > 384_000:
            raise ValueError
        value = json.loads(result.stdout)
        if set(value) != {"text"} or not isinstance(value["text"], str):
            raise ValueError
        return value["text"]
    except (OSError, subprocess.TimeoutExpired, ValueError, TypeError):
        raise DisclosureRejected("DISCLOSURE_PDF_UNSUPPORTED") from None


def parse_document(text, *, url, document_sha256, announced_on, received_at):
    """Known official cash-distribution template; no heuristic amount guessing."""
    text = re.sub(r"\s+", "", unicodedata.normalize("NFKC", text))

    def one(pattern):
        matches = re.findall(pattern, text)
        if len(matches) != 1:
            raise ValueError
        return matches[0]

    def day(label):
        parts = one(label + r":?(\d{4})年(\d{1,2})月(\d{1,2})日")
        return date(*(int(value) for value in parts))

    try:
        if TITLE not in text or one(r"基金主代码(\d{6})") != "510300":
            raise ValueError
        if "基金收益分配采用现金方式" not in text or day("公告送出日期") != announced_on:
            raise ValueError
        amount = Decimal(
            one(r"本次分红方案\(单位:元/10份基金份额\)(\d+(?:\.\d+)?)有关年度")
        ) / Decimal(10)
        payload = {
            "announced_on": announced_on.isoformat(),
            "record_date": day("权益登记日").isoformat(),
            "ex_date": day("除息日").isoformat(),
            "payment_date": day("现金红利发放日").isoformat(),
            "cash_per_unit": format(amount.normalize(), "f"),
            "currency": "CNY",
            "document_sha256": document_sha256,
            "document_url": url,
        }
        return DistributionRecord(id=digest(payload), received_at=received_at, **payload)
    except (ValueError, ArithmeticError, ValidationError):
        raise DisclosureRejected("DISCLOSURE_TEMPLATE_UNSUPPORTED") from None


def collect(*, clock=lambda: datetime.now(UTC), fetch=download, extractor=extract_pdf):
    """One finite collection; caller persists only a wholly validated batch."""
    started = clock()
    if started.utcoffset() is None or started.astimezone(ZONE).year != 2026:
        raise DisclosureRejected("DISCLOSURE_REVIEW_PERIOD_EXPIRED")
    end = started.astimezone(ZONE).date() - timedelta(days=1)
    if end < START:
        raise DisclosureRejected("DISCLOSURE_RANGE_NOT_AVAILABLE")
    deadline = time.monotonic() + TOTAL_SECONDS
    hashes, rows, total, pages = [], [], None, 1
    first = None
    for page in range(1, MAX_PAGES + 1):
        raw = fetch(listing_url(START, end, page), deadline=deadline)
        portion, total, pages = parse_listing(
            raw, start=START, end=end, page=page, expected_total=total
        )
        if first is None:
            first = portion
        hashes.append(hashlib.sha256(raw).hexdigest())
        rows.extend(portion)
        if page == pages:
            break
    if (
        len(rows) != total
        or len({row["URL"] for row in rows}) != len(rows)
        or [row["SSEDATE"] for row in rows]
        != sorted([row["SSEDATE"] for row in rows], reverse=True)
    ):
        raise DisclosureRejected("DISCLOSURE_LISTING_CHANGED")
    # Recheck the first page after a multi-page fetch; never quietly mix windows.
    if pages > 1:
        raw = fetch(listing_url(START, end, 1), deadline=deadline)
        checked, _, _ = parse_listing(raw, start=START, end=end, page=1, expected_total=total)
        if checked != first:
            raise DisclosureRejected("DISCLOSURE_LISTING_CHANGED")
    selected = [row for row in rows if row["ORG_BULLETIN_TYPE_DESC"] == "收益分配"]
    if len(selected) > MAX_DOCUMENTS:
        raise DisclosureRejected("DISCLOSURE_DOCUMENT_LIMIT")
    records = []
    for row in selected:
        if re.sub(r"\s+", "", row["TITLE"]) != TITLE:
            raise DisclosureRejected("DISCLOSURE_TEMPLATE_UNSUPPORTED")
        url = "https://www.sse.com.cn" + row["URL"]
        if not DOCUMENT_PATTERN.fullmatch(url):
            raise DisclosureRejected("DISCLOSURE_URL_REJECTED")
        raw = fetch(url, deadline=deadline)
        received = clock()
        text = extractor(raw, timeout=_remaining(deadline))
        _remaining(deadline)
        records.append(
            parse_document(
                text,
                url=url,
                document_sha256=hashlib.sha256(raw).hexdigest(),
                announced_on=date.fromisoformat(row["SSEDATE"]),
                received_at=received,
            )
        )
    completed = clock()
    _remaining(deadline)
    if completed < started:
        raise DisclosureRejected("DISCLOSURE_CLOCK_REGRESSED")
    try:
        return DistributionBatch(
            coverage_start=START,
            coverage_end=end,
            received_at=completed,
            listing_sha256=tuple(hashes),
            announcement_count=total,
            records=tuple(
                sorted(records, key=lambda item: (item.announced_on, item.id), reverse=True)
            ),
        )
    except ValidationError:
        raise DisclosureRejected("DISCLOSURE_BATCH_INVALID") from None


def collect_bounded():
    """Hard parent timeout also bounds DNS, headers and slow trickle responses.

    Socket timeouts and read-loop deadlines alone cannot provide this guarantee.
    PDFs decode in this single child, with no descendant processes to orphan.
    """
    env = {
        key: value
        for key, value in os.environ.items()
        if key.lower() in {"systemroot", "windir", "temp", "tmp", "lang", "lc_all"}
    }
    env["PYTHONIOENCODING"] = "utf-8"
    try:
        result = subprocess.run(
            [sys.executable, "-I", str(Path(__file__).with_name("_sse_distributions_child.py"))],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=TOTAL_SECONDS + 5,
            env=env,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            check=False,
        )
        if len(result.stdout) > 384_000:
            raise ValueError
        if result.returncode:
            value = json.loads(result.stdout)
            code = value.get("error") if isinstance(value, dict) else None
            if isinstance(code, str) and re.fullmatch(r"DISCLOSURE_[A-Z_]{1,80}", code):
                raise DisclosureRejected(code)
            raise ValueError
        return DistributionBatch.model_validate_json(result.stdout)
    except subprocess.TimeoutExpired:
        raise DisclosureRejected("DISCLOSURE_TIMEOUT") from None
    except (OSError, ValueError, TypeError, ValidationError) as error:
        if isinstance(error, DisclosureRejected):
            raise
        raise DisclosureRejected("DISCLOSURE_COLLECTION_FAILED") from None
