"""Finite source bundle only; no storage, scheduler or economic-coverage admission.

Production calls collect_bounded; its one child alone downloads and decodes PDFs.
The parent re-parses original listing bytes and re-admits every typed report.
"""

import hashlib
import json
import os
import re
import subprocess
import sys
import sysconfig
import tempfile
import time
from contextlib import nullcontext
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Annotated, Literal
from urllib.error import URLError
from urllib.parse import parse_qs, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from zoneinfo import ZoneInfo

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StrictInt,
    StrictStr,
    model_validator,
)

from laicai.market.fund_cash_report_contract import (
    ANNUAL_URL,
    FULL_NAME,
    INTERIM_URL,
    MAX_DOCUMENT_BYTES,
    REVIEWED_REPORTS,
    Day,
    FundCashReport,
)
from laicai.market.providers.sse_distributions import REFERER, listing_url
from laicai.market.providers.sse_fund_cash_listing import (
    parse_listing_page,
    validate_two_rounds,
)
from laicai.market.providers.sse_fund_cash_report import parse_report

WORK_SECONDS = 50
PARENT_SECONDS = 55
CLEANUP_SECONDS = PARENT_SECONDS - WORK_SECONDS
_QUARANTINE = None
MAX_PAGE_BYTES = 512 * 1024
MAX_LISTING_BYTES = 4 * 1024 * 1024
MAX_PROTOCOL_BYTES = 8 * 1024 * 1024
ZONE = ZoneInfo("Asia/Shanghai")
ERROR_CODES = frozenset(
    {
        "FUND_CASH_COLLECTION_REVIEW_PERIOD_EXPIRED",
        "FUND_CASH_COLLECTION_URL_REJECTED",
        "FUND_CASH_COLLECTION_NETWORK_UNAVAILABLE",
        "FUND_CASH_COLLECTION_RESPONSE_REJECTED",
        "FUND_CASH_COLLECTION_RESPONSE_TOO_LARGE",
        "FUND_CASH_COLLECTION_TIMEOUT",
        "FUND_CASH_COLLECTION_CLOCK_INVALID",
        "FUND_CASH_COLLECTION_BUNDLE_INVALID",
        "FUND_CASH_COLLECTION_PROTOCOL_INVALID",
        "FUND_CASH_COLLECTION_FAILED",
    }
)


class CollectionRejected(ValueError):
    def __init__(self, code="FUND_CASH_COLLECTION_FAILED"):
        self.code = (
            code if type(code) is str and code in ERROR_CODES else "FUND_CASH_COLLECTION_FAILED"
        )
        super().__init__(self.code)


class CollectionCleanupUnconfirmed(ConnectionError):
    """Parent-local unknown exit, never a normal source rejection or child code."""

    def __init__(self, *, child_pid=None, child_started_at=None):
        self.code = "FUND_CASH_COLLECTION_CLEANUP_UNCONFIRMED"
        self.child_pid = child_pid if type(child_pid) is int and child_pid > 0 else None
        try:
            _received(child_started_at)
        except (ValueError, TypeError, OverflowError):
            child_started_at = None
        self.child_started_at = child_started_at
        super().__init__(self.code)


def _ticks(value):
    if type(value) is not str:
        raise ValueError
    match = re.fullmatch(
        r"([0-9]{4}-[0-9]{2}-[0-9]{2})T([0-9]{2}):([0-9]{2}):([0-9]{2})"
        r"(?:\.([0-9]{1,7}))?(?:Z|\+00:00)",
        value,
    )
    if match is None:
        raise ValueError
    parsed = datetime.fromisoformat(value)
    seconds = (
        (parsed.date().toordinal() * 24 + parsed.hour) * 60 + parsed.minute
    ) * 60 + parsed.second
    return seconds * 10_000_000 + int((match[5] or "").ljust(7, "0"))


def _received(value):
    _ticks(value)
    return value


def utc_now():
    return datetime.now(UTC)


def _sample(clock):
    value = clock()
    if type(value) is not datetime or value.tzinfo is None or value.utcoffset() != timedelta(0):
        raise CollectionRejected("FUND_CASH_COLLECTION_CLOCK_INVALID")
    return value.isoformat()


def _ranges(started_at):
    current = datetime.fromisoformat(started_at).astimezone(ZONE).date()
    end = current - timedelta(days=1)
    if current.year != 2026 or not date(2026, 8, 29) <= end < date(2027, 1, 1):
        raise CollectionRejected("FUND_CASH_COLLECTION_REVIEW_PERIOD_EXPIRED")
    return ((date(2025, 1, 1), date(2025, 12, 31)), (date(2026, 1, 1), end))


Received = Annotated[StrictStr, Field(min_length=20, max_length=33), BeforeValidator(_received)]


class FrozenModel(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        strict=True,
        validate_default=True,
        revalidate_instances="always",
    )


class ListingFrame(FrozenModel):
    raw_utf8: Annotated[StrictStr, Field(min_length=1, max_length=MAX_PAGE_BYTES)]
    start: Day
    end: Day
    page: Annotated[StrictInt, Field(ge=1, le=20)]
    received_at: Received

    @model_validator(mode="after")
    def checked(self):
        if len(self.raw_utf8.encode("utf-8")) > MAX_PAGE_BYTES:
            raise ValueError("FUND_CASH_COLLECTION_BUNDLE_INVALID")
        return self


def _anchor_reports(pages, reports=None):
    rows = tuple(row for page in pages for row in page.rows)
    if reports is not None and tuple(report.document_url for report in reports) != (
        ANNUAL_URL,
        INTERIM_URL,
    ):
        raise ValueError
    for index, known in enumerate(REVIEWED_REPORTS):
        matches = [row for row in rows if row.document_url == known.url]
        if len(matches) != 1:
            raise ValueError
        row = matches[0]
        fields = dict(row.raw_fields)
        if (
            row.title != FULL_NAME + known.label
            or row.published_on != known.published
            or fields["ORG_BULLETIN_TYPE_DESC"]
            != ("年度报告" if known.kind == "annual" else "中期报告")
            or fields["BULLETIN_TYPE_DESC"] != "定期报告(基金)"
            or (reports is not None and reports[index].published_on != row.published_on)
        ):
            raise ValueError


class CollectionBundle(FrozenModel):
    contract: Literal["sse-fund-cash-collection/v1"] = "sse-fund-cash-collection/v1"
    round_one: Annotated[tuple[ListingFrame, ...], Field(min_length=2, max_length=40)]
    round_two: Annotated[tuple[ListingFrame, ...], Field(min_length=2, max_length=40)]
    reports: Annotated[tuple[FundCashReport, ...], Field(min_length=2, max_length=2)]
    started_at: Received
    completed_at: Received

    @model_validator(mode="after")
    def checked(self):
        ranges = _ranges(self.started_at)
        first, second = [], []
        total_size = 0
        for frames, target in ((self.round_one, first), (self.round_two, second)):
            for frame in frames:
                raw = frame.raw_utf8.encode("utf-8")
                total_size += len(raw)
                if total_size > MAX_LISTING_BYTES or (frame.start, frame.end) not in ranges:
                    raise ValueError("FUND_CASH_COLLECTION_BUNDLE_INVALID")
                target.append(
                    parse_listing_page(
                        raw,
                        start=frame.start,
                        end=frame.end,
                        page=frame.page,
                        received_at=frame.received_at,
                    )
                )
        validate_two_rounds(tuple(first), tuple(second))
        _anchor_reports(first, self.reports)
        times = [self.started_at]
        times += [frame.received_at for frame in self.round_one]
        times += [report.received_at for report in self.reports]
        times += [frame.received_at for frame in self.round_two]
        times += [self.completed_at]
        ticks = list(map(_ticks, times))
        if ticks != sorted(ticks):
            raise ValueError("FUND_CASH_COLLECTION_BUNDLE_INVALID")
        return self


def _remaining(deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise CollectionRejected("FUND_CASH_COLLECTION_TIMEOUT")
    return min(10, remaining)


def _request_limit(url):
    if type(url) is str and url in (ANNUAL_URL, INTERIM_URL):
        return MAX_DOCUMENT_BYTES
    try:
        if type(url) is not str or len(url) > 2048:
            raise ValueError
        parsed = urlsplit(url)
        fields = parse_qs(parsed.query, keep_blank_values=True, strict_parsing=True)
        if any(len(value) != 1 for value in fields.values()):
            raise ValueError
        start, end = (date.fromisoformat(fields[key][0]) for key in ("START_DATE", "END_DATE"))
        page = int(fields["pageHelp.pageNo"][0])
        allowed = (start == date(2025, 1, 1) and end == date(2025, 12, 31)) or (
            start == date(2026, 1, 1) and date(2026, 8, 29) <= end <= date(2026, 12, 30)
        )
        if not allowed or not 1 <= page <= 20 or url != listing_url(start, end, page):
            raise ValueError
        return MAX_PAGE_BYTES
    except (KeyError, ValueError, TypeError):
        raise CollectionRejected("FUND_CASH_COLLECTION_URL_REJECTED") from None


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise CollectionRejected("FUND_CASH_COLLECTION_RESPONSE_REJECTED")


def download(url, *, deadline):
    limit = _request_limit(url)
    request = Request(url, headers={"Referer": REFERER, "User-Agent": "laicai-local-research/0.1"})
    try:
        with build_opener(ProxyHandler({}), _NoRedirect()).open(
            request, timeout=_remaining(deadline)
        ) as response:
            if response.status != 200 or response.geturl() != url:
                raise CollectionRejected("FUND_CASH_COLLECTION_RESPONSE_REJECTED")
            chunks, size = [], 0
            while True:
                _remaining(deadline)
                chunk = response.read(65_536)
                if not chunk:
                    break
                size += len(chunk)
                if size > limit:
                    raise CollectionRejected("FUND_CASH_COLLECTION_RESPONSE_TOO_LARGE")
                chunks.append(chunk)
            _remaining(deadline)
            return b"".join(chunks)
    except (URLError, OSError, TimeoutError):
        raise CollectionRejected("FUND_CASH_COLLECTION_NETWORK_UNAVAILABLE") from None


def extract_pdf(raw):
    # Production reaches this only inside the one hard-time-bounded child.
    from laicai.market.providers.sse_profiles import extract_pdf as extract

    return extract(raw)


def collect(*, clock=utc_now, fetch=download, extractor=extract_pdf):
    """One child work unit; tests may inject byte fetch and pure-text extraction."""
    try:
        started = _sample(clock)
        ranges = _ranges(started)
        deadline = time.monotonic() + WORK_SECONDS
        raw_size, previous = 0, started

        def received():
            nonlocal previous
            stamp = _sample(clock)
            if _ticks(stamp) < _ticks(previous):
                raise CollectionRejected("FUND_CASH_COLLECTION_CLOCK_INVALID")
            previous = stamp
            return stamp

        def round_():
            nonlocal raw_size
            frames, parsed = [], []
            for start, end in ranges:
                total_records = None
                for page in range(1, 21):
                    _remaining(deadline)
                    raw = fetch(listing_url(start, end, page), deadline=deadline)
                    stamp = received()  # The complete body, before parsing or PDF decoding.
                    _remaining(deadline)
                    if type(raw) is not bytes or not 0 < len(raw) <= MAX_PAGE_BYTES:
                        raise CollectionRejected("FUND_CASH_COLLECTION_RESPONSE_TOO_LARGE")
                    raw_size += len(raw)
                    if raw_size > MAX_LISTING_BYTES:
                        raise CollectionRejected("FUND_CASH_COLLECTION_RESPONSE_TOO_LARGE")
                    admitted = parse_listing_page(
                        raw, start=start, end=end, page=page, received_at=stamp
                    )
                    if total_records is not None and admitted.total_records != total_records:
                        raise CollectionRejected("FUND_CASH_COLLECTION_BUNDLE_INVALID")
                    total_records = admitted.total_records
                    frames.append(
                        ListingFrame(
                            raw_utf8=raw.decode("utf-8"),
                            start=start,
                            end=end,
                            page=page,
                            received_at=stamp,
                        )
                    )
                    parsed.append(admitted)
                    _remaining(deadline)
                    if page == admitted.total_pages:
                        break
                else:
                    raise CollectionRejected("FUND_CASH_COLLECTION_BUNDLE_INVALID")
            return tuple(frames), tuple(parsed)

        first_frames, first_pages = round_()
        _anchor_reports(first_pages)
        reports = []
        for known in REVIEWED_REPORTS:
            _remaining(deadline)
            raw = fetch(known.url, deadline=deadline)
            stamp = received()
            _remaining(deadline)
            if (
                type(raw) is not bytes
                or not 0 < len(raw) <= MAX_DOCUMENT_BYTES
                or not raw.startswith(b"%PDF-")
            ):
                raise CollectionRejected("FUND_CASH_COLLECTION_RESPONSE_REJECTED")
            pages = extractor(raw)
            _remaining(deadline)
            reports.append(
                parse_report(
                    pages,
                    url=known.url,
                    document_sha256=hashlib.sha256(raw).hexdigest(),
                    document_size=len(raw),
                    received_at=stamp,
                )
            )
            _remaining(deadline)
        second_frames, second_pages = round_()
        validate_two_rounds(first_pages, second_pages)
        _anchor_reports(first_pages, reports)
        _remaining(deadline)
        result = CollectionBundle(
            round_one=first_frames,
            round_two=second_frames,
            reports=tuple(reports),
            started_at=started,
            completed_at=received(),
        )
        _remaining(deadline)
        if len(result.model_dump_json().encode("utf-8")) > MAX_PROTOCOL_BYTES:
            raise CollectionRejected("FUND_CASH_COLLECTION_PROTOCOL_INVALID")
        _remaining(deadline)
        return result
    except CollectionRejected:
        raise
    except Exception:
        raise CollectionRejected("FUND_CASH_COLLECTION_BUNDLE_INVALID") from None


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError
        result[key] = value
    return result


def _no_number(_value):
    raise ValueError


def _parent_budget(deadline, *, reserve=0):
    budget = deadline - time.monotonic() - reserve
    if budget <= 0:
        raise CollectionRejected("FUND_CASH_COLLECTION_TIMEOUT")
    return budget


def _reap(process, *, deadline, started_at):
    global _QUARANTINE
    try:
        if type(process.poll()) is int:
            return
    except BaseException:
        pass
    try:
        try:
            process.kill()
        except OSError:
            pass
        budget = min(CLEANUP_SECONDS, deadline - time.monotonic())
        if budget > 0 and type(process.wait(timeout=budget)) is int:
            return
    except BaseException:
        pass
    try:
        if type(process.poll()) is int:
            return
    except BaseException:
        pass
    error = CollectionCleanupUnconfirmed(child_pid=process.pid, child_started_at=started_at)
    _QUARANTINE = (process, started_at, error)
    raise error from None


def _run_child(*, deadline, started_at, guard=None):
    if _QUARANTINE is not None:
        raise _QUARANTINE[2]
    env = {
        key: value
        for key, value in os.environ.items()
        if key.lower() in {"systemroot", "windir", "temp", "tmp", "lang", "lc_all"}
    }
    env["PYTHONIOENCODING"] = "utf-8"
    try:
        # No pipe-reader join or Popen context exit may outlive the parent budget.
        with tempfile.TemporaryFile(mode="w+b") as output:
            _parent_budget(deadline, reserve=CLEANUP_SECONDS)
            command = [
                sys._base_executable,
                "-I",
                "-S",
                "-X",
                "utf8",
                str(Path(__file__).with_name("_sse_fund_cash_bootstrap.py")),
                str(Path(sysconfig.get_path("purelib")).resolve()),
            ]
            inheritance = guard.inheritance() if guard is not None else nullcontext(None)
            process = None
            try:
                with inheritance as inherited:
                    options = {}
                    if inherited is not None:
                        options = dict(inherited["popen_options"])
                        if options.pop("close_fds", True) is not True:
                            raise ValueError
                        if set(options) - {"startupinfo", "pass_fds"}:
                            raise ValueError
                        command.extend(inherited["arguments"])
                    _parent_budget(deadline, reserve=CLEANUP_SECONDS)
                    process = subprocess.Popen(
                        command,
                        stdin=subprocess.DEVNULL,
                        stdout=output,
                        stderr=subprocess.DEVNULL,
                        env=env,
                        close_fds=True,
                        shell=False,
                        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                        **options,
                    )
                process.wait(timeout=_parent_budget(deadline, reserve=CLEANUP_SECONDS))
            except subprocess.TimeoutExpired:
                raise CollectionRejected("FUND_CASH_COLLECTION_TIMEOUT") from None
            finally:
                if process is not None:
                    # Handoff-context exit can fail after Popen already created
                    # the child. Its exact handle still needs bounded cleanup.
                    _reap(process, deadline=deadline, started_at=started_at)
            _parent_budget(deadline)
            if not 0 < os.fstat(output.fileno()).st_size <= MAX_PROTOCOL_BYTES:
                raise CollectionRejected("FUND_CASH_COLLECTION_PROTOCOL_INVALID")
            output.seek(0)
            raw = output.read(MAX_PROTOCOL_BYTES + 1)
            if not 0 < len(raw) <= MAX_PROTOCOL_BYTES:
                raise CollectionRejected("FUND_CASH_COLLECTION_PROTOCOL_INVALID")
            _parent_budget(deadline)
            return raw, process.returncode
    except BaseException as error:
        # An unknown direct child can still own the inherited tempfile. Secondary
        # close/cancellation failures cannot replace its exact retained outcome.
        if _QUARANTINE is not None:
            raise _QUARANTINE[2] from None
        if isinstance(error, CollectionRejected):
            raise
        if isinstance(error, Exception):
            raise CollectionRejected("FUND_CASH_COLLECTION_PROTOCOL_INVALID") from None
        raise


def collect_bounded(*, guard=None):
    """One direct child, 50-second work/55-second total including IPC and cleanup.

    Unknown exit quarantines this parent permanently. A different process must
    not infer that the old child ended; the durable caller owns restart policy.
    """
    if _QUARANTINE is not None:
        raise _QUARANTINE[2]
    try:
        started = _sample(utc_now)
        deadline = time.monotonic() + PARENT_SECONDS
        arguments = {"deadline": deadline, "started_at": started}
        if guard is not None:
            arguments["guard"] = guard
        raw, returncode = _run_child(**arguments)
        completed = _sample(utc_now)
        _parent_budget(deadline)
        if (
            type(raw) is not bytes
            or not 0 < len(raw) <= MAX_PROTOCOL_BYTES
            or type(returncode) is not int
        ):
            raise ValueError
        # Validate the JSON grammar separately; admit the ORIGINAL JSON below so
        # strict Pydantic tuple fields retain their JSON-array semantics.
        value = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=_pairs,
            parse_constant=_no_number,
            parse_float=_no_number,
        )
        if returncode != 0:
            if type(value) is dict and set(value) == {"error"} and value["error"] in ERROR_CODES:
                raise CollectionRejected(value["error"])
            raise ValueError
        bundle = CollectionBundle.model_validate_json(raw)
        if (
            not _ticks(started)
            <= _ticks(bundle.started_at)
            <= _ticks(bundle.completed_at)
            <= _ticks(completed)
        ):
            raise ValueError
        _parent_budget(deadline)
        return bundle
    except CollectionCleanupUnconfirmed:
        raise
    except CollectionRejected:
        raise
    except Exception:
        raise CollectionRejected("FUND_CASH_COLLECTION_PROTOCOL_INVALID") from None
