"""Synthetic injected directory/IPC checks: no HTTP, child process, PDFs or DB."""

import ast
import builtins
import io
import json
import re
import runpy
import subprocess
import sys
import sysconfig
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta, timezone
from email.message import Message
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.error import HTTPError, URLError

import pytest
from pydantic import ValidationError
from test_moutai_announcement_listing import html, row

from laicai.market.providers import _moutai_announcement_bootstrap as bootstrap
from laicai.market.providers import _moutai_announcement_child as child
from laicai.market.providers import moutai_announcement_collection as source
from laicai.market.providers.moutai_announcement_listing import (
    MAX_HTML_BYTES,
    MAX_PAGES,
    MAX_ROWS,
    ORIGIN,
    parse_listing_page,
    validate_two_rounds,
)

NOW = datetime(2026, 10, 24, 1, tzinfo=UTC)
PREFIX = "MOUTAI_ANNOUNCEMENT_COLLECTION_"


def clock():
    current = NOW

    def sample():
        nonlocal current
        current += timedelta(microseconds=1)
        return current

    return sample


def inputs(total=16, *, change=None):
    calls, seen = [], {}

    def fetch(url, *, deadline):
        assert deadline > source.time.monotonic()
        page = next(page for page in range(1, MAX_PAGES + 1) if source.listing_url(page) == url)
        calls.append(url)
        seen[page] = seen.get(page, 0) + 1
        raw = html(page, total)
        return change(raw, page, seen[page]) if change else raw

    return fetch, calls


def bundle(total=16):
    fetch, _calls = inputs(total)
    return source.collect(clock=clock(), fetch=fetch)


@pytest.fixture(autouse=True)
def isolated_no_resources(monkeypatch):
    monkeypatch.setattr(source, "_QUARANTINE", None, raising=False)
    monkeypatch.setattr(
        source.subprocess,
        "Popen",
        Mock(side_effect=AssertionError("No real process in ordinary tests")),
    )
    monkeypatch.setattr(
        source,
        "build_opener",
        Mock(side_effect=AssertionError("No real HTTP in ordinary tests")),
    )


def test_contract_limits_are_finite_and_separate_from_economic_authority():
    assert (source.WORK_SECONDS, source.PARENT_SECONDS, source.CLEANUP_SECONDS) == (50, 55, 5)
    assert source.MAX_LISTING_BYTES == 4 * 1024 * 1024
    assert source.MAX_PROTOCOL_BYTES == 8 * 1024 * 1024
    assert (MAX_HTML_BYTES, MAX_PAGES, MAX_ROWS) == (128 * 1024, 40, 600)


def test_complete_double_round_collects_original_order_and_raw_frames():
    fetch, calls = inputs()
    result = source.collect(clock=clock(), fetch=fetch)
    urls = [source.listing_url(1), source.listing_url(2)]
    assert calls == urls + urls
    assert result.contract == "moutai-announcement-collection/v1"
    assert [frame.page for frame in result.round_one] == [1, 2]
    assert result.round_one[0].raw_utf8.encode() == html()
    assert result.started_at == (NOW + timedelta(microseconds=1)).isoformat()
    assert result.round_one[0].received_at == (NOW + timedelta(microseconds=2)).isoformat()
    assert source.CollectionBundle.model_validate_json(result.model_dump_json()) == result
    assert not hasattr(result, "economic_complete") and not hasattr(result, "implemented")
    assert not hasattr(result, "reports")


@pytest.mark.parametrize("total", [1, 15, 16, 375, 600])
def test_dynamic_entire_inventory_is_collected_twice_without_a_date_or_title_filter(total):
    fetch, calls = inputs(total)
    result = source.collect(clock=clock(), fetch=fetch)
    count = (total + 14) // 15
    urls = [source.listing_url(page) for page in range(1, count + 1)]
    assert calls == urls + urls and len(calls) == count * 2
    parsed = [
        tuple(
            parse_listing_page(
                frame.raw_utf8.encode(),
                source_url=frame.source_url,
                expected_page=frame.page,
                received_at=frame.received_at,
            )
            for frame in frames
        )
        for frames in (result.round_one, result.round_two)
    ]
    inventory = validate_two_rounds(*parsed)
    assert len(inventory.rows) == total
    assert inventory.total_pages == count
    assert len({record.published_on for record in inventory.rows}) == 1


def test_unreviewed_same_title_new_files_and_same_day_rows_are_all_preserved():
    def unknown(raw, _page, _round):
        return re.sub("合成公告[0-9]+".encode(), "未审核分红修订版本".encode(), raw)

    fetch, calls = inputs(change=unknown)
    result = source.collect(clock=clock(), fetch=fetch)
    assert len(calls) == 4
    assert "未审核分红修订版本" in result.round_one[0].raw_utf8
    assert "未审核分红修订版本" in result.round_two[1].raw_utf8
    parsed = [
        parse_listing_page(
            frame.raw_utf8.encode(),
            source_url=frame.source_url,
            expected_page=frame.page,
            received_at=frame.received_at,
        )
        for frame in result.round_one
    ]
    assert {record.title for page in parsed for record in page.rows} == {"未审核分红修订版本"}
    assert len({record.document_url for page in parsed for record in page.rows}) == 16
    assert not hasattr(result, "payment_status") and not hasattr(result, "yield_ratio")


def test_round_bytes_may_change_in_unrelated_comments_without_rewriting_original_frames():
    fetch, _calls = inputs(
        change=lambda raw, _page, round_: raw.replace(b"<body>", f"<body><!--{round_}-->".encode())
    )
    result = source.collect(clock=clock(), fetch=fetch)
    assert result.round_one[0].raw_utf8 != result.round_two[0].raw_utf8


@pytest.mark.parametrize(
    "case", ["title", "url", "published", "cms-clock", "total", "missing-row", "extra-row"]
)
def test_second_round_change_rejects_whole_collection_not_only_the_changed_page(case):
    def changed(raw, page, round_):
        if page != 2 or round_ != 2:
            return raw
        if case == "title":
            return raw.replace("合成公告16".encode(), "未审修订16".encode())
        if case == "url":
            return raw.replace(f"{16:032x}".encode(), f"{17:032x}".encode())
        if case == "published":
            return raw.replace(b"<span>2026-06-01</span>", b"<span>2026-05-31</span>")
        if case == "cms-clock":
            return raw.replace(b"2026-06-05 17:59:05", b"2026-06-05 17:59:06")
        if case == "total":
            return html(2, 17)
        if case == "missing-row":
            return html(2, 16, rows="")
        return html(2, 16, rows=row(16) + row(17))

    fetch, calls = inputs(change=changed)
    with pytest.raises(source.CollectionRejected):
        source.collect(clock=clock(), fetch=fetch)
    assert len(calls) == 4


@pytest.mark.parametrize("case", ["metadata", "duplicate", "wrong-page", "ascending"])
def test_first_traversal_metadata_page_identity_and_global_order_reject(case):
    def changed(raw, page, _round):
        if page != 2:
            return raw
        if case == "metadata":
            return html(2, 17)
        if case == "duplicate":
            return html(2, 16, rows=row(1))
        if case == "wrong-page":
            return html(1, 16)
        return html(2, 16, rows=row(16, published="2026-06-02"))

    fetch, _calls = inputs(change=changed)
    with pytest.raises(source.CollectionRejected):
        source.collect(clock=clock(), fetch=fetch)


@pytest.mark.parametrize("page", [True, False, 0, -1, 41, 1.0, "1", None])
def test_listing_url_accepts_only_bounded_exact_integer_page(page):
    with pytest.raises(source.CollectionRejected, match="^" + PREFIX + "URL_REJECTED$"):
        source.listing_url(page)


def test_listing_url_uses_the_issuer_declared_static_then_cms_navigation():
    assert source.listing_url(1) == ORIGIN + "/mtgf/tzzgx/gsgg/index.html"
    for page in [2, 5]:
        assert source.listing_url(page) == ORIGIN + f"/mtgf/tzzgx/gsgg/d3f80281-{page}.html"
    for page in [6, 25, 40]:
        assert source.listing_url(page) == (
            ORIGIN + "/eportal/ui?pageId=8a51d0c91f574816b3500fbb636f283a"
            f"&currentPage={page}&moduleId=d3f80281d91e4ca09af0acfdd6fba4f4&staticRequest=yes"
        )


@pytest.mark.parametrize(
    "value",
    [
        NOW.replace(tzinfo=None),
        NOW.astimezone(timezone(timedelta(hours=8))),
        NOW.isoformat(),
        NOW.date(),
        None,
    ],
)
def test_invalid_clock_never_calls_the_injected_source(value):
    fetch = Mock(side_effect=AssertionError("Invalid clock must not read source"))
    with pytest.raises(source.CollectionRejected, match="^" + PREFIX + "CLOCK_INVALID$"):
        source.collect(clock=lambda: value, fetch=fetch)
    fetch.assert_not_called()


def test_body_receipt_is_sampled_only_after_the_complete_fetch_returns():
    marks = []

    def sample():
        marks.append("clock")
        return NOW + timedelta(microseconds=len(marks))

    def fetch(_url, *, deadline):
        assert deadline > source.time.monotonic()
        marks.extend(["fetch-begin", "complete-body"])
        return html(total=1)

    source.collect(clock=sample, fetch=fetch)
    assert marks == [
        "clock",
        "fetch-begin",
        "complete-body",
        "clock",
        "fetch-begin",
        "complete-body",
        "clock",
        "clock",
    ]


def test_clock_regression_is_not_relabelled_as_later_success():
    stamps = iter([NOW, NOW - timedelta(microseconds=1)])
    fetch, calls = inputs()
    with pytest.raises(source.CollectionRejected, match="^" + PREFIX + "CLOCK_INVALID$"):
        source.collect(clock=lambda: next(stamps), fetch=fetch)
    assert len(calls) == 1


@pytest.mark.parametrize(
    "case", ["empty", "type", "utf8", "page-size", "aggregate", "protocol", "timeout"]
)
def test_collect_has_independent_finite_work_and_byte_limits(monkeypatch, case):
    fetch, _calls = inputs()
    if case == "aggregate":
        monkeypatch.setattr(source, "MAX_LISTING_BYTES", len(html()) * 2)
    if case == "protocol":
        monkeypatch.setattr(source, "MAX_PROTOCOL_BYTES", 10)
    if case == "timeout":
        ticks = iter([0.0, 51.0])
        monkeypatch.setattr(source.time, "monotonic", lambda: next(ticks, 51.0))

    def altered(url, **options):
        if case == "empty":
            return b""
        if case == "type":
            return "not bytes"
        if case == "utf8":
            return b"\xff"
        if case == "page-size":
            return b"x" * (MAX_HTML_BYTES + 1)
        return fetch(url, **options)

    with pytest.raises(source.CollectionRejected):
        source.collect(clock=clock(), fetch=altered)


def test_collection_exception_is_redacted_and_is_not_retried():
    fetch = Mock(side_effect=RuntimeError("PRIVATE-URL-and-response"))
    with pytest.raises(source.CollectionRejected) as error:
        source.collect(clock=clock(), fetch=fetch)
    assert "PRIVATE" not in str(error.value) and fetch.call_count == 1


@pytest.mark.parametrize(
    "case", ["field", "url", "alias", "page", "raw", "receipt", "utf8-byte-size"]
)
def test_frame_is_closed_and_replays_its_raw_html_immediately(case):
    original = bundle().round_one[0]
    changes = {}
    if case == "field":
        changes["economic_complete"] = True
    elif case == "url":
        changes["source_url"] = "https://other.invalid/index.html"
    elif case == "alias":
        changes["source_url"] = ORIGIN + "/mtgf/tzzgx/gsgg/d3f80281-1.html"
    elif case == "page":
        changes["page"] = True
    elif case == "raw":
        changes["raw_utf8"] = html(2).decode()
    elif case == "receipt":
        changes["received_at"] = "2026-10-23T01:00:00"
    else:
        changes["raw_utf8"] = "中" * (MAX_HTML_BYTES // 3 + 1)
    with pytest.raises((ValueError, ValidationError)):
        source.ListingFrame.model_validate(original.model_dump() | changes)


@pytest.mark.parametrize(
    "case",
    [
        "extra",
        "missing-contract",
        "contract",
        "list",
        "empty",
        "long",
        "partial",
        "reverse",
        "raw",
        "same-round",
        "early-end",
        "late-start",
        "outside-end",
    ],
)
def test_bundle_requires_closed_original_whole_rounds_and_nested_model_revalidation(case):
    original = bundle()
    if case == "missing-contract":
        data = original.model_dump()
        del data["contract"]
        with pytest.raises((ValueError, ValidationError)):
            source.CollectionBundle.model_validate(data)
        return
    changes = {}
    if case == "extra":
        changes["economic_complete"] = True
    elif case == "contract":
        changes["contract"] = "invented/v2"
    elif case == "list":
        changes["round_one"] = list(original.round_one)
    elif case == "empty":
        changes["round_one"] = ()
    elif case == "long":
        changes["round_one"] = original.round_one * 21
    elif case == "partial":
        changes["round_one"] = original.round_one[:1]
    elif case == "reverse":
        changes["round_one"] = original.round_one[::-1]
    elif case == "raw":
        forged = original.round_two[1].model_copy(update={"raw_utf8": html(2, 17).decode()})
        changes["round_two"] = (original.round_two[0], forged)
    elif case == "same-round":
        changes["round_two"] = original.round_one
    elif case == "early-end":
        changes["completed_at"] = original.started_at
    elif case == "late-start":
        changes["started_at"] = original.completed_at
    else:
        forged = original.round_two[1].model_copy(
            update={"received_at": (NOW + timedelta(seconds=1)).isoformat()}
        )
        changes["round_two"] = (original.round_two[0], forged)
    with pytest.raises((ValueError, ValidationError)):
        source.CollectionBundle.model_validate(original.model_copy(update=changes))


def test_frame_original_seventh_digit_and_utc_spelling_survive_bundle_json():
    original = bundle()
    first = original.round_one[0]
    exact = "2026-10-24T01:00:00.0000027Z"
    frame = source.ListingFrame.model_validate(first.model_dump() | {"received_at": exact})
    result = source.CollectionBundle.model_validate(
        original.model_copy(update={"round_one": (frame, original.round_one[1])})
    )
    restored = source.CollectionBundle.model_validate_json(result.model_dump_json())
    assert restored.round_one[0].received_at == exact
    assert source._ticks(exact) == source._ticks(first.received_at) + 7


def test_round_two_must_start_strictly_after_first_even_across_utc_spellings():
    original = bundle()
    stamp = original.round_one[-1].received_at.replace("+00:00", "Z")
    forged = original.round_two[0].model_copy(update={"received_at": stamp})
    with pytest.raises((ValueError, ValidationError)):
        source.CollectionBundle.model_validate(
            original.model_copy(update={"round_two": (forged, original.round_two[1])})
        )


def test_valid_utf8_frame_byte_limit_is_inclusive_not_a_character_limit():
    base = html(extra="<!---->")
    padding = MAX_HTML_BYTES - len(base)
    comment = "中" * (padding // 3) + "x" * (padding % 3)
    raw = html(extra="<!--" + comment + "-->")
    assert len(raw) == MAX_HTML_BYTES and len(raw.decode()) < MAX_HTML_BYTES
    frame = source.ListingFrame(
        raw_utf8=raw.decode(),
        source_url=source.listing_url(1),
        page=1,
        received_at=NOW.isoformat(),
    )
    assert frame.raw_utf8.encode() == raw
    with pytest.raises((ValueError, ValidationError)):
        source.ListingFrame.model_validate(
            frame.model_copy(update={"raw_utf8": raw.decode() + "x"})
        )


def test_two_round_total_counts_both_original_bodies_and_has_an_inclusive_boundary(monkeypatch):
    original = bundle()
    count = sum(
        len(frame.raw_utf8.encode())
        for frames in (original.round_one, original.round_two)
        for frame in frames
    )
    monkeypatch.setattr(source, "MAX_LISTING_BYTES", count)
    assert bundle() == original
    assert source.CollectionBundle.model_validate(original) == original
    monkeypatch.setattr(source, "MAX_LISTING_BYTES", count - 1)
    with pytest.raises(source.CollectionRejected):
        bundle()
    with pytest.raises((ValueError, ValidationError)):
        source.CollectionBundle.model_validate(original)


def test_whole_serialized_protocol_limit_is_inclusive_and_never_truncated(monkeypatch):
    original = bundle()
    size = len(original.model_dump_json().encode())
    monkeypatch.setattr(source, "MAX_PROTOCOL_BYTES", size)
    assert bundle() == original
    monkeypatch.setattr(source, "MAX_PROTOCOL_BYTES", size - 1)
    with pytest.raises(source.CollectionRejected, match="^" + PREFIX + "PROTOCOL_INVALID$"):
        bundle()


class Response(io.BytesIO):
    def __init__(self, raw, *, status=200, url=None, headers=None):
        super().__init__(raw)
        self.status = status
        self.url = url or ORIGIN + "/mtgf/tzzgx/gsgg/index.html"
        self.headers = Message()
        for key, value in (
            {"Content-Type": "text/html; charset=utf-8"} if headers is None else headers
        ).items():
            self.headers[key] = value

    def geturl(self):
        return self.url


def mock_download(monkeypatch, response, *, ticks=None):
    opened = []

    def opener(*handlers):
        assert handlers[0].proxies == {}
        assert isinstance(handlers[1], source._NoRedirect)

        def open_(request, *, timeout):
            opened.append((request, timeout))
            return response

        return SimpleNamespace(open=open_)

    monkeypatch.setattr(source, "build_opener", opener)
    samples = iter([0.0] if ticks is None else ticks)
    last = 0.0 if ticks is None else ticks[-1]
    monkeypatch.setattr(source.time, "monotonic", lambda: next(samples, last))
    return opened


@pytest.mark.parametrize("encoding", [None, "", "identity"])
@pytest.mark.parametrize("page", [1, 5, 6, 25, 40])
def test_native_transport_preserves_actual_body_and_uses_no_cookie_or_proxy(
    monkeypatch, encoding, page
):
    raw = html()
    url = source.listing_url(page)
    headers = {"Content-Type": "text/html; charset=utf-8", "Content-Length": str(len(raw))}
    if encoding is not None:
        headers["Content-Encoding"] = encoding
    response = Response(raw, url=url, headers=headers)
    opened = mock_download(monkeypatch, response)
    assert source.download(url, deadline=50) == raw
    request, timeout = opened[0]
    assert request.full_url == url
    assert timeout == 10 and not request.has_header("Cookie")
    assert not request.has_header("Authorization")
    assert len(opened) == 1 and response.closed


@pytest.mark.parametrize(
    "url",
    [
        "http://www.moutaichina.com/mtgf/tzzgx/gsgg/index.html",
        "https://other.invalid/mtgf/tzzgx/gsgg/index.html",
        ORIGIN + "/mtgf/tzzgx/gsgg/index.html?x=1",
        ORIGIN + "/mtgf/tzzgx/gsgg/index.html#x",
        ORIGIN + "/mtgf/tzzgx/gsgg/d3f80281-1.html",
        ORIGIN + "/mtgf/tzzgx/gsgg/d3f80281-02.html",
        ORIGIN + "/mtgf/tzzgx/gsgg/d3f80281-41.html",
        ORIGIN + "/mtgf/tzzgx/gsgg/d3f80281-6.html",
        ORIGIN + "/mtgf/tzzgx/gsgg/../index.html",
        ORIGIN + "/mtgf/tzzgx/gsgg/%69ndex.html",
        ORIGIN + "/eportal/ui?pageId=8a51d0c91f574816b3500fbb636f283a&currentPage=2",
        "https://user@www.moutaichina.com/mtgf/tzzgx/gsgg/index.html",
    ],
)
def test_transport_rejects_unobserved_or_noncanonical_targets_before_any_io(monkeypatch, url):
    never = Mock(side_effect=AssertionError("arbitrary target must not open"))
    monkeypatch.setattr(source, "build_opener", never)
    with pytest.raises(source.CollectionRejected, match="^" + PREFIX + "URL_REJECTED$"):
        source.download(url, deadline=50)
    never.assert_not_called()


@pytest.mark.parametrize(
    "case",
    [
        "status",
        "url",
        "empty",
        "size",
        "type",
        "type-missing",
        "charset",
        "encoding",
        "length-negative",
        "length-leading-zero",
        "length-float",
        "length-large",
        "length-short",
        "length-long",
        "timeout",
    ],
)
def test_transport_checks_status_identity_headers_complete_bytes_and_original_deadline(
    monkeypatch, case
):
    raw, status, url = html(), 200, source.listing_url(1)
    headers = {"Content-Type": "text/html; charset=utf-8"}
    if case == "status":
        status = 503
    elif case == "url":
        url = source.listing_url(2)
    elif case == "empty":
        raw = b""
    elif case == "size":
        raw = b"x" * (MAX_HTML_BYTES + 1)
    elif case == "type":
        headers["Content-Type"] = "application/json"
    elif case == "type-missing":
        headers = {}
    elif case == "charset":
        headers["Content-Type"] = "text/html; charset=gbk"
    elif case == "encoding":
        headers["Content-Encoding"] = "gzip"
    elif case.startswith("length"):
        headers["Content-Length"] = {
            "length-negative": "-1",
            "length-leading-zero": "01",
            "length-float": "1.0",
            "length-large": str(MAX_HTML_BYTES + 1),
            "length-short": str(len(raw) - 1),
            "length-long": str(len(raw) + 1),
        }[case]
    response = Response(raw, status=status, url=url, headers=headers)
    mock_download(monkeypatch, response, ticks=[0, 0, 11] if case == "timeout" else None)
    with pytest.raises(source.CollectionRejected):
        source.download(source.listing_url(1), deadline=10)
    assert response.closed


@pytest.mark.parametrize(
    "error", [URLError("PRIVATE source URL"), OSError("PRIVATE"), TimeoutError("PRIVATE")]
)
def test_transport_network_failures_are_static_and_not_retried(monkeypatch, error):
    opened = Mock(side_effect=error)
    monkeypatch.setattr(source, "build_opener", lambda *_handlers: SimpleNamespace(open=opened))
    with pytest.raises(source.CollectionRejected, match="^" + PREFIX + "NETWORK_UNAVAILABLE$"):
        source.download(source.listing_url(1), deadline=source.time.monotonic() + 10)
    assert opened.call_count == 1


def test_transport_redirect_handler_rejects_even_same_origin_redirects():
    body = Mock()
    with pytest.raises(source.CollectionRejected, match="^" + PREFIX + "RESPONSE_REJECTED$"):
        source._NoRedirect().redirect_request(None, body, 302, None, None, source.listing_url(2))
    body.close.assert_called_once_with()


def test_redirect_body_close_error_cannot_replace_static_redirect_rejection():
    body = Mock()
    body.close.side_effect = OSError("PRIVATE close error")
    with pytest.raises(source.CollectionRejected, match="^" + PREFIX + "RESPONSE_REJECTED$"):
        source._NoRedirect().redirect_request(None, body, 302, None, None, source.listing_url(2))
    body.close.assert_called_once_with()


@pytest.mark.parametrize("fail_close", [False, True])
def test_http_error_response_is_closed_without_arbitrary_body_or_close_error_escape(
    monkeypatch, fail_close
):
    class ErrorBody(io.BytesIO):
        close_seen = False

        def close(self):
            super().close()
            prior, self.close_seen = self.close_seen, True
            if fail_close and not prior:
                raise OSError("PRIVATE close error")

    body = ErrorBody(b"PRIVATE unsuccessful source body")
    error = HTTPError(source.listing_url(1), 503, "PRIVATE URL", Message(), body)
    opened = Mock(side_effect=error)
    monkeypatch.setattr(source, "build_opener", lambda *_handlers: SimpleNamespace(open=opened))
    with pytest.raises(source.CollectionRejected, match="^" + PREFIX + "RESPONSE_REJECTED$"):
        source.download(source.listing_url(1), deadline=source.time.monotonic() + 10)
    assert body.closed and body.close_seen and opened.call_count == 1


@pytest.mark.parametrize("value", ["text", bytearray(b"bytes"), None])
def test_transport_requires_original_bytes_for_every_chunk(monkeypatch, value):
    response = Response(html())
    monkeypatch.setattr(response, "read", lambda _size: value)
    mock_download(monkeypatch, response)
    with pytest.raises(source.CollectionRejected, match="^" + PREFIX + "RESPONSE_REJECTED$"):
        source.download(source.listing_url(1), deadline=50)
    assert response.closed


def test_transport_boolean_status_is_not_http_200(monkeypatch):
    response = Response(html(), status=True)
    mock_download(monkeypatch, response)
    with pytest.raises(source.CollectionRejected, match="^" + PREFIX + "RESPONSE_REJECTED$"):
        source.download(source.listing_url(1), deadline=50)


def test_transport_honors_a_shorter_remaining_deadline_without_a_new_ten_seconds(monkeypatch):
    opened = mock_download(monkeypatch, Response(html()))
    assert source.download(source.listing_url(1), deadline=3.5) == html()
    assert opened[0][1] == 3.5


@pytest.mark.parametrize(
    "name,second",
    [("Content-Type", "application/json"), ("Content-Encoding", "gzip"), ("Content-Length", "999")],
)
def test_contradictory_duplicate_response_headers_are_not_silently_selected(
    monkeypatch, name, second
):
    response = Response(
        html(),
        headers={
            "Content-Type": "text/html; charset=utf-8",
            "Content-Encoding": "identity",
            "Content-Length": str(len(html())),
        },
    )
    response.headers[name] = second
    mock_download(monkeypatch, response)
    with pytest.raises(source.CollectionRejected, match="^" + PREFIX + "RESPONSE_REJECTED$"):
        source.download(source.listing_url(1), deadline=50)


@pytest.fixture
def parent_process(monkeypatch):
    captured, events = {}, []
    timer = SimpleNamespace(now=0.0)

    class Process:
        output = b"{}"
        exitcode = 0
        first_error = None
        kill_error = cleanup_error = False

        def __init__(self, command, **options):
            captured.update(command=command, **options)
            self.pid, self.waits, self.returncode = 12345, 0, None
            options["stdout"].write(self.output)
            options["stdout"].flush()

        def wait(self, *, timeout):
            assert 0 < timeout <= 50
            self.waits += 1
            events.append(("wait", timeout))
            if self.waits == 1 and self.first_error is not None:
                raise self.first_error
            if self.cleanup_error:
                raise subprocess.TimeoutExpired("PRIVATE-SOURCE", timeout)
            if self.returncode is None:
                self.returncode = self.exitcode
            return self.returncode

        def kill(self):
            events.append("kill")
            if self.kill_error:
                raise OSError("PRIVATE-SOURCE")
            self.returncode = -9

        def poll(self):
            return self.returncode

    spawn = Mock(side_effect=Process)
    monkeypatch.setattr(source.subprocess, "Popen", spawn)
    monkeypatch.setattr(source.time, "monotonic", lambda: timer.now)
    return SimpleNamespace(cls=Process, captured=captured, events=events, timer=timer, spawn=spawn)


def test_parent_uses_one_base_interpreter_without_editable_startup_or_pipe_reader(
    parent_process, monkeypatch
):
    for key in ["LAICAI_DATABASE_URL", "PGHOST", "HTTPS_PROXY", "HTTP_PROXY", "PYTHONPATH"]:
        monkeypatch.setenv(key, "PRIVATE-do-not-inherit")
    assert source._run_child(deadline=55, started_at=NOW.isoformat()) == (b"{}", 0)
    captured = parent_process.captured
    assert captured["command"][:5] == [sys._base_executable, "-I", "-S", "-X", "utf8"]
    assert Path(captured["command"][5]).name == "_moutai_announcement_bootstrap.py"
    assert Path(captured["command"][6]) == Path(sysconfig.get_path("purelib")).resolve()
    assert len(captured["command"]) == 8 and captured["command"][7] == "50"
    assert captured["stdin"] == captured["stderr"] == subprocess.DEVNULL
    assert captured["stdout"] is not subprocess.PIPE and captured["stdout"].closed
    assert captured["shell"] is False and captured["close_fds"] is True
    assert not {"LAICAI_DATABASE_URL", "PGHOST", "HTTPS_PROXY", "HTTP_PROXY", "PYTHONPATH"} & set(
        captured["env"]
    )
    assert captured["env"]["PYTHONIOENCODING"] == "utf-8"
    assert set(key.lower() for key in captured["env"]) <= {
        "systemroot",
        "windir",
        "temp",
        "tmp",
        "lang",
        "lc_all",
        "pythonioencoding",
    }
    assert parent_process.events == [("wait", 50)]


def test_parent_unconfirmed_original_exit_preserves_one_exception_and_quarantines(parent_process):
    parent_process.cls.first_error = subprocess.TimeoutExpired("PRIVATE-SOURCE", 50)
    parent_process.cls.kill_error = parent_process.cls.cleanup_error = True
    with pytest.raises(source.CollectionCleanupUnconfirmed) as first:
        source._run_child(deadline=55, started_at=NOW.isoformat())
    error = first.value
    assert error.code == PREFIX + "CLEANUP_UNCONFIRMED"
    assert error.child_pid == 12345 and error.child_started_at == NOW.isoformat()
    assert not isinstance(error, source.CollectionRejected)
    assert "PRIVATE" not in str(error)
    assert source._QUARANTINE[0].pid == 12345 and source._QUARANTINE[2] is error
    assert parent_process.events[-1] == ("wait", 5)
    with pytest.raises(source.CollectionCleanupUnconfirmed) as second:
        source.collect_bounded()
    assert second.value is error and parent_process.spawn.call_count == 1


@pytest.mark.parametrize("secondary", [OSError("PRIVATE"), KeyboardInterrupt(), SystemExit(2)])
def test_ipc_close_cannot_replace_original_cleanup_unknown(parent_process, monkeypatch, secondary):
    original_file = source.tempfile.TemporaryFile

    @contextmanager
    def failing_close(*args, **kwargs):
        with original_file(*args, **kwargs) as output:
            try:
                yield output
            finally:
                raise secondary

    monkeypatch.setattr(source.tempfile, "TemporaryFile", failing_close)
    parent_process.cls.first_error = subprocess.TimeoutExpired("PRIVATE-SOURCE", 50)
    parent_process.cls.kill_error = parent_process.cls.cleanup_error = True
    with pytest.raises(source.CollectionCleanupUnconfirmed) as first:
        source._run_child(deadline=55, started_at=NOW.isoformat())
    assert first.value is source._QUARANTINE[2]
    assert parent_process.captured["stdout"].closed


def test_later_handle_exit_does_not_revoke_an_unknown_parent_quarantine(parent_process):
    parent_process.cls.first_error = subprocess.TimeoutExpired("PRIVATE-SOURCE", 50)
    parent_process.cls.kill_error = parent_process.cls.cleanup_error = True
    with pytest.raises(source.CollectionCleanupUnconfirmed) as first:
        source._run_child(deadline=55, started_at=NOW.isoformat())
    source._QUARANTINE[0].returncode = 0
    with pytest.raises(source.CollectionCleanupUnconfirmed) as second:
        source._run_child(deadline=55, started_at=NOW.isoformat())
    assert second.value is first.value and parent_process.spawn.call_count == 1


@pytest.mark.parametrize("error", [KeyboardInterrupt(), SystemExit(2)])
def test_cancellation_reaps_exact_original_handle_before_preserving_primary(parent_process, error):
    parent_process.cls.first_error = error
    with pytest.raises(type(error)) as caught:
        source._run_child(deadline=55, started_at=NOW.isoformat())
    assert caught.value is error
    assert parent_process.events[-2:] == ["kill", ("wait", 5)]
    assert source._QUARANTINE is None


def test_confirmed_timeout_is_distinct_from_cleanup_unknown(parent_process):
    parent_process.cls.first_error = subprocess.TimeoutExpired("PRIVATE-SOURCE", 50)
    with pytest.raises(source.CollectionRejected, match="^" + PREFIX + "TIMEOUT$"):
        source._run_child(deadline=55, started_at=NOW.isoformat())
    assert parent_process.events == [("wait", 50), "kill", ("wait", 5)]
    assert source._QUARANTINE is None


def test_expired_original_work_reserve_never_launches(parent_process):
    with pytest.raises(source.CollectionRejected, match="^" + PREFIX + "TIMEOUT$"):
        source._run_child(deadline=5, started_at=NOW.isoformat())
    parent_process.spawn.assert_not_called()


def test_slow_launch_only_has_the_remaining_four_seconds_to_confirm_cleanup(
    parent_process, monkeypatch
):
    original_spawn = parent_process.spawn

    def slow_spawn(*args, **kwargs):
        process = original_spawn(*args, **kwargs)
        parent_process.timer.now = 51
        return process

    monkeypatch.setattr(source.subprocess, "Popen", slow_spawn)
    with pytest.raises(source.CollectionRejected, match="^" + PREFIX + "TIMEOUT$"):
        source._run_child(deadline=55, started_at=NOW.isoformat())
    assert parent_process.events == ["kill", ("wait", 4)]
    assert source._QUARANTINE is None


@pytest.mark.parametrize("output", [b"", b"x" * (8 * 1024 * 1024 + 1)], ids=["empty", "oversize"])
def test_parent_file_ipc_is_bounded_before_reading_the_payload(parent_process, output):
    parent_process.cls.output = output
    with pytest.raises(source.CollectionRejected, match="^" + PREFIX + "PROTOCOL_INVALID$"):
        source._run_child(deadline=55, started_at=NOW.isoformat())
    assert parent_process.captured["stdout"].closed and source._QUARANTINE is None


def test_no_unbounded_wait_communicate_or_popen_context_is_added():
    tree = ast.parse(Path(source.__file__).read_text(encoding="utf-8"))
    calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)]
    waits = [
        node for node in calls if isinstance(node.func, ast.Attribute) and node.func.attr == "wait"
    ]
    assert waits and all(any(item.arg == "timeout" for item in node.keywords) for node in waits)
    assert not any(
        isinstance(node.func, ast.Attribute) and node.func.attr in {"communicate", "run"}
        for node in calls
    )
    assert all(
        "Popen" not in ast.unparse(item.context_expr)
        for node in ast.walk(tree)
        if isinstance(node, ast.With)
        for item in node.items
    )


def parent_payload(monkeypatch, payload, returncode=0, *, start=NOW, end=None):
    stamps = iter([start, end or start + timedelta(seconds=1)])
    monkeypatch.setattr(source, "utc_now", lambda: next(stamps))
    monkeypatch.setattr(source, "_run_child", lambda **_options: (payload, returncode))


def test_parent_reparses_the_original_raw_bundle_inside_original_outer_clocks(monkeypatch):
    original = bundle()
    parent_payload(monkeypatch, original.model_dump_json().encode())
    assert source.collect_bounded() == original


@pytest.mark.parametrize(
    "case",
    [
        "empty",
        "invalid-json",
        "oversize",
        "extra",
        "missing-contract",
        "raw-error",
        "safe-error",
        "extra-error",
        "forged-cleanup-unknown",
        "duplicate-key",
        "nested-duplicate",
        "float",
        "nan",
        "nonzero-bundle",
        "bool-returncode",
        "not-bytes",
    ],
)
def test_parent_strict_json_cannot_turn_partial_forged_or_failed_payload_into_success(
    monkeypatch, case
):
    expected = bundle()
    raw, returncode = expected.model_dump_json().encode(), 0
    if case == "empty":
        raw = b""
    elif case == "invalid-json":
        raw = b"PRIVATE traceback and source URL"
    elif case == "oversize":
        raw = b"x" * (source.MAX_PROTOCOL_BYTES + 1)
    elif case == "extra":
        raw = json.dumps(json.loads(raw) | {"economic_complete": True}).encode()
    elif case == "missing-contract":
        value = json.loads(raw)
        del value["contract"]
        raw = json.dumps(value).encode()
    elif case in {"raw-error", "safe-error", "extra-error", "forged-cleanup-unknown"}:
        code = (
            "PRIVATE URL"
            if case == "raw-error"
            else PREFIX + ("CLEANUP_UNCONFIRMED" if case == "forged-cleanup-unknown" else "TIMEOUT")
        )
        value = {"error": code}
        if case == "extra-error":
            value["source_url"] = "PRIVATE"
        raw, returncode = json.dumps(value).encode(), 1
    elif case == "duplicate-key":
        raw = b'{"contract":"wrong",' + raw[1:]
    elif case == "nested-duplicate":
        raw = raw.replace(b'"page":1', b'"page":1,"page":1', 1)
    elif case == "float":
        raw = raw.replace(b'"page":1', b'"page":1.0', 1)
    elif case == "nan":
        raw = raw.replace(b'"page":1', b'"page":NaN', 1)
    elif case == "nonzero-bundle":
        returncode = 1
    elif case == "bool-returncode":
        returncode = False
    else:
        raw = raw.decode()
    parent_payload(monkeypatch, raw, returncode)
    with pytest.raises(source.CollectionRejected) as rejected:
        source.collect_bounded()
    assert "PRIVATE" not in str(rejected.value)
    assert source._QUARANTINE is None


@pytest.mark.parametrize(
    "case", ["stale", "after-parent", "one-100ns-after-parent", "one-100ns-before-parent"]
)
def test_outer_parent_admission_keeps_original_precise_time_envelope(monkeypatch, case):
    original = bundle()
    start, end = NOW, NOW + timedelta(seconds=1)
    if case == "stale":
        start = NOW + timedelta(seconds=1)
        end = start + timedelta(seconds=1)
    elif case == "after-parent":
        end = NOW
    elif case == "one-100ns-after-parent":
        original = original.model_copy(update={"completed_at": "2026-10-24T01:00:01.0000001Z"})
    else:
        start = NOW + timedelta(microseconds=1)
        original = original.model_copy(update={"started_at": "2026-10-24T01:00:00.0000009Z"})
    parent_payload(monkeypatch, original.model_dump_json().encode(), start=start, end=end)
    with pytest.raises(source.CollectionRejected):
        source.collect_bounded()


def test_parent_raw_reparse_and_admission_stay_inside_the_original_55_seconds(monkeypatch):
    original = bundle()
    timer, calls = SimpleNamespace(now=0.0), []
    monkeypatch.setattr(source.time, "monotonic", lambda: timer.now)
    stamps = iter([NOW, NOW + timedelta(seconds=1)])
    monkeypatch.setattr(source, "utc_now", lambda: next(stamps))

    def run(**options):
        calls.append(options)
        return original.model_dump_json().encode(), 0

    original_validate = source.CollectionBundle.model_validate_json

    def slow_validate(*args, **kwargs):
        result = original_validate(*args, **kwargs)
        timer.now = 55
        return result

    monkeypatch.setattr(source, "_run_child", run)
    monkeypatch.setattr(source.CollectionBundle, "model_validate_json", slow_validate)
    with pytest.raises(source.CollectionRejected, match="^" + PREFIX + "TIMEOUT$"):
        source.collect_bounded()
    assert calls == [{"deadline": 55, "started_at": NOW.isoformat()}]


def test_confirmed_ipc_close_time_also_counts_in_the_original_parent_budget(
    parent_process, monkeypatch
):
    original_file = source.tempfile.TemporaryFile

    @contextmanager
    def slow_close(*args, **kwargs):
        with original_file(*args, **kwargs) as output:
            yield output
        parent_process.timer.now = 55

    monkeypatch.setattr(source.tempfile, "TemporaryFile", slow_close)
    monkeypatch.setattr(source, "utc_now", lambda: NOW)
    with pytest.raises(source.CollectionRejected, match="^" + PREFIX + "TIMEOUT$"):
        source.collect_bounded()
    assert source._QUARANTINE is None and parent_process.captured["stdout"].closed


def test_child_emits_one_revalidated_success_or_a_closed_static_error(monkeypatch):
    original = bundle()
    monkeypatch.setattr(child, "collect", lambda **_options: original)
    output = io.StringIO()
    monkeypatch.setattr(child.sys, "stdout", output)
    assert child.main(deadline=source.time.monotonic() + 50) == 0
    assert source.CollectionBundle.model_validate_json(output.getvalue()) == original

    def fail(**_options):
        raise RuntimeError("PRIVATE source body")

    monkeypatch.setattr(child, "collect", fail)
    output.seek(0)
    output.truncate(0)
    assert child.main(deadline=source.time.monotonic() + 50) == 1
    assert json.loads(output.getvalue()) == {"error": PREFIX + "FAILED"}


@pytest.mark.parametrize("case", ["forged-instance", "oversize", "mutated-code"])
def test_child_never_serializes_unadmitted_instance_or_arbitrary_diagnostics(monkeypatch, case):
    original = bundle()
    expected_error = PREFIX + "FAILED"
    if case == "forged-instance":
        original = original.model_copy(update={"round_one": ()})
    elif case == "oversize":
        monkeypatch.setattr(child, "MAX_PROTOCOL_BYTES", 1)
        expected_error = PREFIX + "PROTOCOL_INVALID"
    monkeypatch.setattr(child, "collect", lambda **_options: original)
    if case == "mutated-code":
        error = source.CollectionRejected()
        error.code = "PRIVATE source URL"

        def fail(**_options):
            raise error

        monkeypatch.setattr(child, "collect", fail)
    output = io.StringIO()
    monkeypatch.setattr(child.sys, "stdout", output)
    assert child.main(deadline=source.time.monotonic() + 50) == 1
    assert json.loads(output.getvalue()) == {"error": expected_error}
    assert "PRIVATE" not in output.getvalue()


@pytest.mark.parametrize("failure", [False, True], ids=["success", "failure"])
def test_child_discards_business_validation_and_serialization_prints(monkeypatch, failure):
    original = bundle()
    original_validate = child.CollectionBundle.model_validate
    original_dump = child.CollectionBundle.model_dump_json

    def noisy_collect(**_options):
        print("PRIVATE runtime output")
        print("PRIVATE stderr output", file=sys.stderr)
        if failure:
            raise RuntimeError("PRIVATE error")
        return original

    def noisy_validate(*args, **kwargs):
        print("PRIVATE validation output")
        return original_validate(*args, **kwargs)

    def noisy_dump(self, *args, **kwargs):
        print("PRIVATE serialization output")
        return original_dump(self, *args, **kwargs)

    monkeypatch.setattr(child, "collect", noisy_collect)
    monkeypatch.setattr(child.CollectionBundle, "model_validate", noisy_validate)
    monkeypatch.setattr(child.CollectionBundle, "model_dump_json", noisy_dump)
    output = io.StringIO()
    monkeypatch.setattr(child.sys, "stdout", output)
    assert child.main(deadline=source.time.monotonic() + 50) == (1 if failure else 0)
    value = json.loads(output.getvalue())
    assert "PRIVATE" not in output.getvalue()
    assert (
        value == {"error": PREFIX + "FAILED"}
        if failure
        else value["contract"] == "moutai-announcement-collection/v1"
    )


def test_child_runtime_import_noise_is_discarded_without_collection(monkeypatch):
    original_import = builtins.__import__

    def noisy_import(name, *args, **kwargs):
        if name == "laicai.market.providers.moutai_announcement_collection":
            print("PRIVATE import output")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", noisy_import)
    output = io.StringIO()
    monkeypatch.setattr(child.sys, "stdout", output)
    scope = runpy.run_path(child.__file__, run_name="moutai_child_import_only")
    assert callable(scope["main"]) and output.getvalue() == ""


def test_source_and_bootstrap_imports_do_not_collect_or_create_child(monkeypatch, capsys):
    network = Mock(side_effect=AssertionError("Import must not open HTTP"))
    monkeypatch.setattr("urllib.request.build_opener", network)
    source_scope = runpy.run_path(source.__file__, run_name="moutai_collection_import_only")
    bootstrap_scope = runpy.run_path(bootstrap.__file__, run_name="moutai_bootstrap_import_only")
    assert callable(source_scope["collect_bounded"]) and callable(bootstrap_scope["main"])
    source.subprocess.Popen.assert_not_called()
    network.assert_not_called()
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize(
    "deadline", [0, -1, 51, float("inf"), float("-inf"), float("nan"), True, "50"]
)
def test_collect_explicit_deadline_never_creates_a_new_fifty_seconds(monkeypatch, deadline):
    monkeypatch.setattr(source.time, "monotonic", lambda: 0)
    fetch = Mock(side_effect=AssertionError("Invalid deadline must not fetch"))
    with pytest.raises(source.CollectionRejected, match="^" + PREFIX + "TIMEOUT$"):
        source.collect(clock=clock(), fetch=fetch, deadline=deadline)
    fetch.assert_not_called()


def test_explicit_deadline_is_the_original_value_at_every_fetch(monkeypatch):
    timer, deadlines = SimpleNamespace(now=20.0), []
    monkeypatch.setattr(source.time, "monotonic", lambda: timer.now)

    def fetch(_url, *, deadline):
        deadlines.append(deadline)
        timer.now += 1
        return html(total=1)

    result = source.collect(clock=clock(), fetch=fetch, deadline=25.0)
    assert deadlines == [25.0, 25.0]
    assert result.contract == "moutai-announcement-collection/v1"


@pytest.mark.parametrize(
    "output", [b"", b'{"unfinished":', b'{"contract":"moutai-announcement-collection/v1"}']
)
def test_native_watchdog_124_rejects_empty_partial_or_success_shaped_ipc(parent_process, output):
    parent_process.cls.exitcode = 124
    parent_process.cls.output = output
    with pytest.raises(source.CollectionRejected, match="^" + PREFIX + "TIMEOUT$"):
        source._run_child(deadline=55, started_at=NOW.isoformat())
    assert source._QUARANTINE is None and parent_process.captured["stdout"].closed


@pytest.mark.parametrize("valid_body", [False, True])
def test_parent_watchdog_124_cannot_admit_even_a_complete_valid_bundle(monkeypatch, valid_body):
    raw = bundle().model_dump_json().encode() if valid_body else b""
    parent_payload(monkeypatch, raw, 124)
    with pytest.raises(source.CollectionRejected, match="^" + PREFIX + "TIMEOUT$"):
        source.collect_bounded()


@pytest.fixture
def fake_watchdog(monkeypatch):
    timers, events = [], []

    class Timer:
        def __init__(self, interval, callback, *, args):
            self.interval, self.callback, self.args = interval, callback, args
            self.daemon, self.active = False, False
            timers.append(self)

        def start(self):
            self.active = True
            events.append("timer-start")

        def cancel(self):
            self.active = False
            events.append("timer-cancel")

    exit_mock = Mock(side_effect=lambda status: events.append(("native-exit", status)))
    monkeypatch.setattr(bootstrap.threading, "Timer", Timer)
    monkeypatch.setattr(bootstrap.os, "_exit", exit_mock)
    monkeypatch.setattr(bootstrap.time, "monotonic", lambda: 0)
    return SimpleNamespace(timers=timers, events=events, exit=exit_mock)


def test_fake_daemon_watchdog_has_only_the_original_work_remainder(fake_watchdog):
    bootstrap._start_watchdog(40.5)
    assert len(fake_watchdog.timers) == 1
    timer = fake_watchdog.timers[0]
    assert timer.interval == 40.5 and timer.daemon and timer.active
    assert timer.callback is fake_watchdog.exit and timer.args == (124,)
    assert fake_watchdog.events == ["timer-start"]
    timer.callback(*timer.args)
    assert fake_watchdog.events == ["timer-start", ("native-exit", 124)]


@pytest.mark.parametrize(
    "deadline", [0, -1, 50.0000001, float("inf"), float("-inf"), float("nan"), True, "50", None]
)
def test_watchdog_invalid_deadlines_cannot_launch_even_a_fake_thread(fake_watchdog, deadline):
    with pytest.raises(ValueError):
        bootstrap._start_watchdog(deadline)
    assert fake_watchdog.timers == []


def test_bootstrap_arms_before_runtime_import_and_never_cancels_while_returning(monkeypatch):
    events = []
    original_import = builtins.__import__

    def fake_arm(deadline):
        events.append(("armed", deadline))

    def observed_import(name, *args, **kwargs):
        if name == "laicai.market.providers._moutai_announcement_child":
            events.append("runtime-import")
            print("PRIVATE import diagnostic")
        return original_import(name, *args, **kwargs)

    def fake_main(*, deadline):
        events.append(("collect-main", deadline))
        return 0

    monkeypatch.setattr(bootstrap, "_start_watchdog", fake_arm)
    monkeypatch.setattr(builtins, "__import__", observed_import)
    monkeypatch.setattr(child, "main", fake_main)
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.setattr(sys, "argv", [bootstrap.__file__, sysconfig.get_path("purelib"), "50.5"])
    output = io.StringIO()
    monkeypatch.setattr(sys, "stdout", output)
    assert bootstrap.main() == 0
    assert events == [("armed", 50.5), "runtime-import", ("collect-main", 50.5)]
    assert output.getvalue() == ""
    assert sys.argv == [str(Path(bootstrap.__file__).with_name("_moutai_announcement_child.py"))]
    tree = ast.parse(Path(bootstrap.__file__).read_text(encoding="utf-8"))
    assert not any(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "cancel"
        for node in ast.walk(tree)
    )


def test_child_uses_passed_absolute_deadline_and_flushes_its_only_protocol_write(monkeypatch):
    expected = bundle()
    calls, output = [], io.StringIO()

    def collect(*, deadline):
        calls.append(("collect", deadline))
        return expected

    class Output:
        def write(self, value):
            calls.append("write")
            return output.write(value)

        def flush(self):
            calls.append("flush")

    monkeypatch.setattr(child, "collect", collect)
    monkeypatch.setattr(child.sys, "stdout", Output())
    assert child.main(deadline=25.5) == 0
    assert calls == [("collect", 25.5), "write", "flush"]
    assert source.CollectionBundle.model_validate_json(output.getvalue()) == expected


@pytest.mark.parametrize("failure", ["write", "flush"])
def test_protocol_write_or_flush_failure_does_not_cancel_the_active_fake_watchdog(
    monkeypatch, fake_watchdog, failure
):
    expected = bundle()
    original = OSError("PRIVATE output failure")

    class Output(io.StringIO):
        def write(self, value):
            if failure == "write":
                raise original
            return super().write(value)

        def flush(self):
            if failure == "flush":
                raise original

    bootstrap._start_watchdog(50)
    monkeypatch.setattr(child, "collect", lambda **_options: expected)
    monkeypatch.setattr(child.sys, "stdout", Output())
    with pytest.raises(OSError) as rejected:
        child.main(deadline=50)
    assert rejected.value is original
    timer = fake_watchdog.timers[0]
    assert timer.active and fake_watchdog.events == ["timer-start"]
    timer.callback(*timer.args)
    assert fake_watchdog.events[-1] == ("native-exit", 124)


@pytest.mark.parametrize("status", [0, 1])
def test_bootstrap_executable_flushes_then_uses_native_exit_not_interpreter_hooks(status):
    tree = ast.parse(Path(bootstrap.__file__).read_text(encoding="utf-8"))
    entry = [
        node
        for node in tree.body
        if isinstance(node, ast.If) and "__name__" in ast.unparse(node.test)
    ]
    assert len(entry) == 1
    events = []

    class NativeExit(BaseException):
        pass

    def run_main():
        events.append("main")
        return status

    def native_exit(code):
        events.append(("native-exit", code))
        raise NativeExit

    scope = {
        "__name__": "__main__",
        "main": run_main,
        "sys": SimpleNamespace(stdout=SimpleNamespace(flush=lambda: events.append("flush"))),
        "os": SimpleNamespace(_exit=native_exit),
    }
    with pytest.raises(NativeExit):
        exec(compile(ast.Module(body=entry, type_ignores=[]), bootstrap.__file__, "exec"), scope)
    assert events == ["main", "flush", ("native-exit", status)]
