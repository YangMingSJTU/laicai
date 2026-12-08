"""Bounded full issuer-directory enumeration, not stock cash coverage or payment.

Normal callers use collect_bounded. Its single child fetches only observed
issuer pagination URLs; the parent re-parses every original UTF-8 frame. There are
no PDF, database, scheduler, API or financial-permission operations here.
"""

import json
import math
import os
import re
import subprocess
import sys
import sysconfig
import tempfile
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Literal
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StrictInt,
    StrictStr,
    model_validator,
)

from laicai.market.providers.moutai_announcement_listing import (
    MAX_HTML_BYTES,
    MAX_PAGES,
    canonical_listing_url,
    parse_listing_page,
    validate_two_rounds,
)
from laicai.market.providers.moutai_announcement_listing import (
    MAX_ROWS as MAX_ROWS,
)
from laicai.market.stock_cash_notice_contract import received_instant

WORK_SECONDS = 50
PARENT_SECONDS = 55
CLEANUP_SECONDS = PARENT_SECONDS - WORK_SECONDS
MAX_LISTING_BYTES = 4 * 1024 * 1024
MAX_PROTOCOL_BYTES = 8 * 1024 * 1024
CONTRACT = "moutai-announcement-collection/v1"
ERROR_CODES = frozenset(
    "MOUTAI_ANNOUNCEMENT_COLLECTION_" + suffix
    for suffix in (
        "URL_REJECTED",
        "NETWORK_UNAVAILABLE",
        "RESPONSE_REJECTED",
        "RESPONSE_TOO_LARGE",
        "TIMEOUT",
        "CLOCK_INVALID",
        "BUNDLE_INVALID",
        "PROTOCOL_INVALID",
        "FAILED",
    )
)
_QUARANTINE = None


class CollectionRejected(ValueError):
    def __init__(self, code="MOUTAI_ANNOUNCEMENT_COLLECTION_FAILED"):
        self.code = (
            code
            if type(code) is str and code in ERROR_CODES
            else "MOUTAI_ANNOUNCEMENT_COLLECTION_FAILED"
        )
        super().__init__(self.code)


class CollectionCleanupUnconfirmed(ConnectionError):
    """Only the parent owns exit proof; retain its same error and native handle."""

    def __init__(self, *, child_pid=None, child_started_at=None):
        self.code = "MOUTAI_ANNOUNCEMENT_COLLECTION_CLEANUP_UNCONFIRMED"
        self.child_pid = child_pid if type(child_pid) is int and child_pid > 0 else None
        try:
            _ticks(child_started_at)
        except (TypeError, ValueError, OverflowError):
            child_started_at = None
        self.child_started_at = child_started_at
        super().__init__(self.code)


def _ticks(value):
    parsed = received_instant(value)
    if parsed < datetime(1970, 1, 1, tzinfo=UTC):
        raise ValueError
    match = re.fullmatch(
        r"([0-9]{4}-[0-9]{2}-[0-9]{2})T([0-9]{2}):([0-9]{2}):([0-9]{2})"
        r"(?:\.([0-9]{1,7}))?(?:Z|\+00:00)",
        value,
    )
    if match is None:
        raise ValueError
    seconds = (
        (parsed.date().toordinal() * 24 + parsed.hour) * 60 + parsed.minute
    ) * 60 + parsed.second
    return seconds * 10_000_000 + int((match[5] or "").ljust(7, "0"))


def _received(value):
    _ticks(value)
    return value


Received = Annotated[StrictStr, Field(min_length=20, max_length=33), BeforeValidator(_received)]


def utc_now():
    return datetime.now(UTC)


def _sample(clock):
    value = clock()
    if type(value) is not datetime or value.tzinfo is None or value.utcoffset() != timedelta(0):
        raise CollectionRejected("MOUTAI_ANNOUNCEMENT_COLLECTION_CLOCK_INVALID")
    result = value.isoformat()
    try:
        _ticks(result)
    except (ValueError, TypeError, OverflowError):
        raise CollectionRejected("MOUTAI_ANNOUNCEMENT_COLLECTION_CLOCK_INVALID") from None
    return result


def listing_url(page):
    if type(page) is not int or not 1 <= page <= MAX_PAGES:
        raise CollectionRejected("MOUTAI_ANNOUNCEMENT_COLLECTION_URL_REJECTED")
    # The issuer declares five static pages, then an exact CMS GET template.
    return canonical_listing_url(page)


def _request_url(url):
    if type(url) is not str or url not in tuple(
        listing_url(page) for page in range(1, MAX_PAGES + 1)
    ):
        raise CollectionRejected("MOUTAI_ANNOUNCEMENT_COLLECTION_URL_REJECTED")
    return url


class FrozenModel(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        strict=True,
        validate_default=True,
        revalidate_instances="always",
    )


class ListingFrame(FrozenModel):
    raw_utf8: Annotated[StrictStr, Field(min_length=1, max_length=MAX_HTML_BYTES)]
    source_url: Annotated[StrictStr, Field(min_length=1, max_length=2048)]
    page: Annotated[StrictInt, Field(ge=1, le=MAX_PAGES)]
    received_at: Received

    @model_validator(mode="after")
    def checked(self):
        raw = self.raw_utf8.encode("utf-8")
        if not 0 < len(raw) <= MAX_HTML_BYTES or self.source_url != listing_url(self.page):
            raise ValueError("MOUTAI_ANNOUNCEMENT_COLLECTION_BUNDLE_INVALID")
        parse_listing_page(
            raw, source_url=self.source_url, expected_page=self.page, received_at=self.received_at
        )
        return self


class CollectionBundle(FrozenModel):
    contract: Literal["moutai-announcement-collection/v1"]
    round_one: Annotated[tuple[ListingFrame, ...], Field(min_length=1, max_length=MAX_PAGES)]
    round_two: Annotated[tuple[ListingFrame, ...], Field(min_length=1, max_length=MAX_PAGES)]
    started_at: Received
    completed_at: Received

    @model_validator(mode="after")
    def checked(self):
        start, end = _ticks(self.started_at), _ticks(self.completed_at)
        if start > end:
            raise ValueError("MOUTAI_ANNOUNCEMENT_COLLECTION_BUNDLE_INVALID")
        rounds, size = [], 0
        for frames in (self.round_one, self.round_two):
            pages = []
            for frame in frames:
                raw = frame.raw_utf8.encode("utf-8")
                size += len(raw)
                if size > MAX_LISTING_BYTES or not start <= _ticks(frame.received_at) <= end:
                    raise ValueError("MOUTAI_ANNOUNCEMENT_COLLECTION_BUNDLE_INVALID")
                pages.append(
                    parse_listing_page(
                        raw,
                        source_url=frame.source_url,
                        expected_page=frame.page,
                        received_at=frame.received_at,
                    )
                )
            rounds.append(tuple(pages))
        validate_two_rounds(*rounds)
        return self


def _remaining(deadline):
    value = deadline - time.monotonic()
    if value <= 0:
        raise CollectionRejected("MOUTAI_ANNOUNCEMENT_COLLECTION_TIMEOUT")
    return min(10, value)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # urllib closes only after this callback returns. Do not read an
        # untrusted redirect body; the child watchdog also bounds close().
        try:
            fp.close()
        finally:
            raise CollectionRejected("MOUTAI_ANNOUNCEMENT_COLLECTION_RESPONSE_REJECTED") from None


def download(url, *, deadline):
    _request_url(url)
    request = Request(
        url,
        headers={
            "Referer": listing_url(1),
            "User-Agent": "laicai-local-research/0.1",
            "Accept": "text/html",
            "Accept-Encoding": "identity",
        },
    )
    try:
        with build_opener(ProxyHandler({}), _NoRedirect()).open(
            request, timeout=_remaining(deadline)
        ) as response:
            get_all = getattr(response.headers, "get_all", None)
            if get_all is not None:
                for name in ("Content-Type", "Content-Encoding", "Content-Length"):
                    values = get_all(name)
                    if values is not None and len(values) != 1:
                        raise CollectionRejected("MOUTAI_ANNOUNCEMENT_COLLECTION_RESPONSE_REJECTED")
            content_type = response.headers.get("Content-Type", "")
            encoding = response.headers.get("Content-Encoding", "").strip().lower()
            length = response.headers.get("Content-Length")
            if (
                type(response.status) is not int
                or response.status != 200
                or response.geturl() != url
                or type(content_type) is not str
                or re.fullmatch(
                    r'text/html(?:\s*;\s*charset\s*=\s*(?:"utf-8"|utf-8))?\s*',
                    content_type.strip(),
                    re.IGNORECASE,
                )
                is None
                or encoding not in {"", "identity"}
            ):
                raise CollectionRejected("MOUTAI_ANNOUNCEMENT_COLLECTION_RESPONSE_REJECTED")
            if length is not None:
                if type(length) is not str or re.fullmatch(r"0|[1-9][0-9]{0,8}", length) is None:
                    raise CollectionRejected("MOUTAI_ANNOUNCEMENT_COLLECTION_RESPONSE_REJECTED")
                if int(length) > MAX_HTML_BYTES:
                    raise CollectionRejected("MOUTAI_ANNOUNCEMENT_COLLECTION_RESPONSE_TOO_LARGE")
            chunks, size = [], 0
            while True:
                _remaining(deadline)
                chunk = response.read(65_536)
                if type(chunk) is not bytes:
                    raise CollectionRejected("MOUTAI_ANNOUNCEMENT_COLLECTION_RESPONSE_REJECTED")
                if not chunk:
                    break
                size += len(chunk)
                if size > MAX_HTML_BYTES:
                    raise CollectionRejected("MOUTAI_ANNOUNCEMENT_COLLECTION_RESPONSE_TOO_LARGE")
                chunks.append(chunk)
            _remaining(deadline)
            if size == 0 or (length is not None and size != int(length)):
                raise CollectionRejected("MOUTAI_ANNOUNCEMENT_COLLECTION_RESPONSE_REJECTED")
            return b"".join(chunks)
    except HTTPError as error:
        try:
            error.close()
        finally:
            raise CollectionRejected("MOUTAI_ANNOUNCEMENT_COLLECTION_RESPONSE_REJECTED") from None
    except (URLError, OSError, TimeoutError):
        raise CollectionRejected("MOUTAI_ANNOUNCEMENT_COLLECTION_NETWORK_UNAVAILABLE") from None
    except CollectionRejected:
        raise
    except Exception:
        raise CollectionRejected("MOUTAI_ANNOUNCEMENT_COLLECTION_RESPONSE_REJECTED") from None


def collect(*, clock=utc_now, fetch=download, deadline=None):
    """Child-only work; ordinary tests inject synthetic HTML and clocks."""
    try:
        now = time.monotonic()
        if deadline is None:
            deadline = now + WORK_SECONDS
        elif (
            type(deadline) not in (int, float)
            or not math.isfinite(deadline)
            or deadline > now + WORK_SECONDS
        ):
            raise CollectionRejected("MOUTAI_ANNOUNCEMENT_COLLECTION_TIMEOUT")
        _remaining(deadline)
        started = _sample(clock)
        size, previous, baseline = 0, started, None

        def received():
            nonlocal previous
            value = _sample(clock)
            if _ticks(value) < _ticks(previous):
                raise CollectionRejected("MOUTAI_ANNOUNCEMENT_COLLECTION_CLOCK_INVALID")
            previous = value
            return value

        def round_():
            nonlocal size, baseline
            frames = []
            for page in range(1, MAX_PAGES + 1):
                _remaining(deadline)
                url = listing_url(page)
                raw = fetch(url, deadline=deadline)
                stamp = received()  # Original complete-body receipt, before parsing.
                _remaining(deadline)
                if type(raw) is not bytes or not 0 < len(raw) <= MAX_HTML_BYTES:
                    raise CollectionRejected("MOUTAI_ANNOUNCEMENT_COLLECTION_RESPONSE_TOO_LARGE")
                size += len(raw)
                if size > MAX_LISTING_BYTES:
                    raise CollectionRejected("MOUTAI_ANNOUNCEMENT_COLLECTION_RESPONSE_TOO_LARGE")
                parsed = parse_listing_page(
                    raw, source_url=url, expected_page=page, received_at=stamp
                )
                metadata = parsed.total_records, parsed.total_pages
                if baseline is None:
                    baseline = metadata
                elif baseline != metadata:
                    raise CollectionRejected("MOUTAI_ANNOUNCEMENT_COLLECTION_BUNDLE_INVALID")
                frames.append(
                    ListingFrame(
                        raw_utf8=raw.decode("utf-8"), source_url=url, page=page, received_at=stamp
                    )
                )
                _remaining(deadline)
                if page == parsed.total_pages:
                    return tuple(frames)
            raise CollectionRejected("MOUTAI_ANNOUNCEMENT_COLLECTION_BUNDLE_INVALID")

        first, second = round_(), round_()
        result = CollectionBundle(
            contract=CONTRACT,
            round_one=first,
            round_two=second,
            started_at=started,
            completed_at=received(),
        )
        _remaining(deadline)
        if len(result.model_dump_json().encode("utf-8")) > MAX_PROTOCOL_BYTES:
            raise CollectionRejected("MOUTAI_ANNOUNCEMENT_COLLECTION_PROTOCOL_INVALID")
        _remaining(deadline)
        return result
    except CollectionRejected:
        raise
    except Exception:
        raise CollectionRejected("MOUTAI_ANNOUNCEMENT_COLLECTION_BUNDLE_INVALID") from None


def _pairs(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError
        result[key] = value
    return result


def _no_number(_value):
    raise ValueError


def _parent_budget(deadline, *, reserve=0):
    value = deadline - time.monotonic() - reserve
    if value <= 0:
        raise CollectionRejected("MOUTAI_ANNOUNCEMENT_COLLECTION_TIMEOUT")
    return value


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


def _run_child(*, deadline, started_at):
    if _QUARANTINE is not None:
        raise _QUARANTINE[2]
    env = {
        key: value
        for key, value in os.environ.items()
        if key.lower() in {"systemroot", "windir", "temp", "tmp", "lang", "lc_all"}
    }
    env["PYTHONIOENCODING"] = "utf-8"
    try:
        with tempfile.TemporaryFile(mode="w+b") as output:
            _parent_budget(deadline, reserve=CLEANUP_SECONDS)
            command = [
                sys._base_executable,
                "-I",
                "-S",
                "-X",
                "utf8",
                str(Path(__file__).with_name("_moutai_announcement_bootstrap.py")),
                str(Path(sysconfig.get_path("purelib")).resolve()),
                str(deadline - CLEANUP_SECONDS),
            ]
            process = None
            try:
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
                )
                process.wait(timeout=_parent_budget(deadline, reserve=CLEANUP_SECONDS))
            except subprocess.TimeoutExpired:
                raise CollectionRejected("MOUTAI_ANNOUNCEMENT_COLLECTION_TIMEOUT") from None
            finally:
                if process is not None:
                    _reap(process, deadline=deadline, started_at=started_at)
            _parent_budget(deadline)
            if process.returncode == 124:
                raise CollectionRejected("MOUTAI_ANNOUNCEMENT_COLLECTION_TIMEOUT")
            if not 0 < os.fstat(output.fileno()).st_size <= MAX_PROTOCOL_BYTES:
                raise CollectionRejected("MOUTAI_ANNOUNCEMENT_COLLECTION_PROTOCOL_INVALID")
            output.seek(0)
            raw = output.read(MAX_PROTOCOL_BYTES + 1)
            if not 0 < len(raw) <= MAX_PROTOCOL_BYTES:
                raise CollectionRejected("MOUTAI_ANNOUNCEMENT_COLLECTION_PROTOCOL_INVALID")
            _parent_budget(deadline)
            return raw, process.returncode
    except BaseException as error:
        if _QUARANTINE is not None:
            raise _QUARANTINE[2] from None
        if isinstance(error, CollectionRejected):
            raise
        if isinstance(error, Exception):
            raise CollectionRejected("MOUTAI_ANNOUNCEMENT_COLLECTION_PROTOCOL_INVALID") from None
        raise


def collect_bounded():
    """One owned child and one total deadline, including parent raw admission.

    A cleanup-unknown result quarantines this parent permanently. It is not
    source failure, restart permission or proof that an old process has exited.
    """
    if _QUARANTINE is not None:
        raise _QUARANTINE[2]
    try:
        started = _sample(utc_now)
        deadline = time.monotonic() + PARENT_SECONDS
        raw, returncode = _run_child(deadline=deadline, started_at=started)
        completed = _sample(utc_now)
        _parent_budget(deadline)
        if type(returncode) is int and returncode == 124:
            raise CollectionRejected("MOUTAI_ANNOUNCEMENT_COLLECTION_TIMEOUT")
        if (
            type(raw) is not bytes
            or not 0 < len(raw) <= MAX_PROTOCOL_BYTES
            or type(returncode) is not int
        ):
            raise ValueError
        value = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=_pairs,
            parse_constant=_no_number,
            parse_float=_no_number,
        )
        if returncode != 0:
            if (
                type(value) is dict
                and set(value) == {"error"}
                and type(value["error"]) is str
                and value["error"] in ERROR_CODES
            ):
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
    except (CollectionCleanupUnconfirmed, CollectionRejected):
        raise
    except Exception:
        raise CollectionRejected("MOUTAI_ANNOUNCEMENT_COLLECTION_PROTOCOL_INVALID") from None
