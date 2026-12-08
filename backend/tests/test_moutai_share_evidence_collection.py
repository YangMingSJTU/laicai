"""Injected fixed-source and parent-protocol tests; no HTTP or actual children."""

import base64
import hashlib
import io
import json
import subprocess
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from email.message import Message
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from test_moutai_share_facts import BOARD, REPORT

from laicai.market.providers import moutai_share_evidence_collection as source

NOW = datetime(2026, 10, 26, 14, tzinfo=UTC)


def clock(start=NOW):
    value = start

    def sample():
        nonlocal value
        value += timedelta(microseconds=1)
        return value

    return sample


def inputs(tag="A"):
    calls = []
    pages = {"board": BOARD, "interim": REPORT}

    def fetch(url, *, deadline):
        assert 0 < deadline - source.time.monotonic() <= 50
        kind = source._request_url(url)
        calls.append(url)
        return ("%PDF-synthetic-" + kind + "-" + tag).encode()

    def extract(raw, *, kind):
        assert raw == ("%PDF-synthetic-" + kind + "-" + tag).encode()
        return deepcopy(pages[kind])

    return fetch, extract, calls


def bundle(*, start=NOW, tag="A"):
    fetch, extract, _ = inputs(tag)
    return source.collect(clock=clock(start), fetch=fetch, extractor=extract)


@pytest.fixture(autouse=True)
def no_real_resources(monkeypatch):
    monkeypatch.setattr(source, "_QUARANTINE", None)
    monkeypatch.setattr(source.subprocess, "Popen", Mock(side_effect=AssertionError("child")))
    monkeypatch.setattr(source, "build_opener", Mock(side_effect=AssertionError("HTTP")))


def test_two_fixed_documents_retain_original_receipts_and_parent_reparsed_facts():
    fetch, extract, calls = inputs()
    result = source.collect(clock=clock(), fetch=fetch, extractor=extract)
    assert calls == [source.BOARD_URL, source.REPORT_URL]
    assert tuple(document.kind for document in result.documents) == ("board", "interim")
    assert source.validate_bundle(result) == source.validate_bundle(result.model_dump(mode="json"))
    facts = source.parse_sources(result)
    assert facts.report.period_end_total_shares == "1250081601"
    assert facts.report.cancelled_on is None
    assert facts.holder_conversion_coverage == "unverified"
    assert (source.WORK_SECONDS, source.PARENT_SECONDS, source.CLEANUP_SECONDS) == (50, 55, 5)
    assert (source.MAX_PDF_BYTES, source.MAX_PROTOCOL_BYTES) == (2 * 1024**2, 4 * 1024**2)


@pytest.mark.parametrize("where", ["bundle", "document", "page"])
@pytest.mark.parametrize("pollution", ["extra", "missing-default", "private", "dirty"])
def test_actual_nested_models_do_not_launder_unknown_missing_or_private_fields(where, pollution):
    changed = deepcopy(bundle())
    target = changed if where == "bundle" else changed.documents[0]
    if where == "page":
        target = changed.documents[0].pages[0]
    if pollution == "extra":
        target.__dict__["permission"] = True
    elif pollution == "missing-default":
        del target.__dict__[next(iter(type(target).model_fields))]
    elif pollution == "private":
        object.__setattr__(target, "__pydantic_private__", {})
    else:
        key = (
            "completed_at"
            if where == "bundle"
            else "document_size"
            if where == "document"
            else "text"
        )
        target.__dict__[key] = True
    with pytest.raises(source.CollectionRejected):
        source.validate_bundle(changed)


@pytest.mark.parametrize(
    "change",
    [
        "url",
        "hash",
        "size",
        "pdf",
        "page",
        "kind",
        "order",
        "text",
        "extra",
        "c1",
    ],
)
def test_parent_rechecks_original_byte_identity_and_all_selected_semantics(change):
    raw = bundle().model_dump(mode="json")
    document = raw["documents"][0]
    if change == "url":
        document["document_url"] += "?new=1"
    elif change == "hash":
        document["document_sha256"] = "0" * 64
    elif change == "size":
        document["document_size"] += 1
    elif change == "pdf":
        document["raw_pdf_base64"] = base64.b64encode(b"not PDF").decode()
    elif change == "page":
        document["pages"][0]["number"] = True
    elif change == "kind":
        document["kind"] = "interim"
    elif change == "order":
        raw["documents"].reverse()
    elif change == "text":
        document["pages"][0]["text"] += "unreviewed clause"
    elif change == "c1":
        document["pages"][0]["text"] += "\u0085"
    else:
        document["current_market_cap"] = "100"
    with pytest.raises(source.CollectionRejected):
        source.validate_bundle(raw)


def test_original100ns_order_is_not_replaced_by_datetime_microseconds():
    raw = bundle().model_dump(mode="json")
    stamps = [f"2026-10-26T14:00:00.000000{index}Z" for index in range(1, 5)]
    raw["started_at"], raw["completed_at"] = stamps[0], stamps[3]
    for document, stamp in zip(raw["documents"], stamps[1:3], strict=True):
        document["received_at"] = stamp
    assert source.validate_bundle(raw).model_dump(mode="json") == raw
    raw["documents"][1]["received_at"] = "2026-10-26T14:00:00.0000001Z"
    with pytest.raises(source.CollectionRejected):
        source.validate_bundle(raw)


def test_bundle_work_duration_does_not_expand_the_original50_seconds():
    raw = bundle().model_dump(mode="json")
    raw["completed_at"] = "2026-10-26T14:00:50.0000011Z"
    with pytest.raises(source.CollectionRejected):
        source.validate_bundle(raw)


def test_aggregate_two_originals_and_serialized_protocol_are_separately_bounded(monkeypatch):
    raw = bundle().model_dump(mode="json")
    for document, size in zip(raw["documents"], (1024**2, 1024**2 + 1), strict=True):
        value = b"%PDF-" + b"x" * (size - 5)
        document.update(
            raw_pdf_base64=base64.b64encode(value).decode(),
            document_size=size,
            document_sha256=hashlib.sha256(value).hexdigest(),
        )
    with pytest.raises(source.CollectionRejected):
        source.validate_bundle(raw)
    original = bundle()
    monkeypatch.setattr(source, "MAX_PROTOCOL_BYTES", len(original.model_dump_json().encode()) - 1)
    with pytest.raises(source.CollectionRejected):
        source.validate_bundle(original)


@pytest.mark.parametrize("deadline", [True, float("nan"), float("inf"), -1])
def test_invalid_budget_never_reaches_source_io(deadline):
    fetch = Mock(side_effect=AssertionError("fetch"))
    with pytest.raises(source.CollectionRejected):
        source.collect(fetch=fetch, deadline=deadline)
    fetch.assert_not_called()
    with pytest.raises(source.CollectionRejected):
        source._remaining(deadline)
    with pytest.raises(source.CollectionRejected):
        source._parent_budget(deadline)


def test_parent_reparse_does_not_call_http_or_decode_originals(monkeypatch):
    original = bundle()
    monkeypatch.setattr(source, "download", Mock(side_effect=AssertionError("HTTP")))
    monkeypatch.setattr(source, "extract_pages", Mock(side_effect=AssertionError("decode")))
    assert source.parse_sources(original).report.period_end_total_shares == "1250081601"


@pytest.fixture
def transport(monkeypatch):
    state = SimpleNamespace(
        raw=b"%PDF-synthetic",
        status=200,
        url=source.BOARD_URL,
        calls=[],
        closed=False,
        read_error=None,
    )
    state.headers = Message()
    state.headers["Content-Type"] = "application/pdf"
    state.headers["Content-Length"] = str(len(state.raw))

    class Response:
        @property
        def headers(self):
            return state.headers

        @property
        def status(self):
            return state.status

        def geturl(self):
            return state.url

        def read(self, size):
            if state.read_error is not None:
                raise state.read_error
            result, state.raw = state.raw[:size], state.raw[size:]
            return result

        def __enter__(self):
            return self

        def __exit__(self, *_):
            state.closed = True

    def opener(*handlers):
        state.handlers = handlers

        def open_(request, *, timeout):
            state.calls.append((request, timeout))
            return Response()

        return SimpleNamespace(open=open_)

    monkeypatch.setattr(source, "build_opener", opener)
    return state


def test_normal_request_is_exact_single_proxy_free_complete_and_closed(transport):
    assert (
        source.download(source.BOARD_URL, deadline=source.time.monotonic() + 4) == b"%PDF-synthetic"
    )
    assert transport.closed and len(transport.calls) == 1
    request, timeout = transport.calls[0]
    assert request.full_url == source.BOARD_URL and 0 < timeout <= 4
    assert request.get_header("Accept-encoding") == "identity"
    assert transport.handlers[0].proxies == {}
    assert isinstance(transport.handlers[1], source._NoRedirect)


@pytest.mark.parametrize(
    "change",
    [
        "status",
        "url",
        "type",
        "encoding",
        "duplicate",
        "length",
        "body",
        "network",
        "size",
    ],
)
def test_transport_rejects_unreviewed_incomplete_or_oversized_body(transport, change):
    if change == "status":
        transport.status = 201
    elif change == "url":
        transport.url += "?changed=1"
    elif change == "type":
        transport.headers.replace_header("Content-Type", "text/html")
    elif change == "encoding":
        transport.headers["Content-Encoding"] = "gzip"
    elif change == "duplicate":
        transport.headers["Content-Length"] = "99"
    elif change == "length":
        transport.headers.replace_header("Content-Length", "999")
    elif change == "body":
        transport.raw = b"HTML"
    elif change == "size":
        transport.headers.replace_header("Content-Length", str(1024**2 + 1))
    else:
        transport.read_error = TimeoutError("private source text")
    with pytest.raises(source.CollectionRejected):
        source.download(source.BOARD_URL, deadline=source.time.monotonic() + 5)
    assert transport.closed


@pytest.mark.parametrize(
    "url",
    [
        "http://www.moutaichina.com/a.pdf",
        "https://example.com/a.pdf",
        source.BOARD_URL + "?v=1",
    ],
)
def test_only_the_two_exact_fixed_source_urls_are_fetchable(url):
    with pytest.raises(source.CollectionRejected, match="URL_REJECTED$"):
        source.download(url, deadline=source.time.monotonic() + 2)


def test_parent_uses_one_real_venv_child_original_budget_and_minimal_environment(monkeypatch):
    raw = bundle().model_dump_json().encode()
    output = io.BytesIO()
    output.fileno = lambda: 123
    monkeypatch.setattr(source.tempfile, "TemporaryFile", lambda **kwargs: output)
    monkeypatch.setattr(
        source.os, "fstat", lambda _: SimpleNamespace(st_size=len(output.getvalue()))
    )
    calls = []
    process = SimpleNamespace(
        pid=999,
        returncode=0,
        poll=lambda: 0,
        wait=lambda timeout: calls.append(("wait", timeout)) or 0,
    )

    def start(command, **kwargs):
        calls.append((command, kwargs))
        kwargs["stdout"].write(raw)
        return process

    monkeypatch.setattr(source.subprocess, "Popen", start)
    result, status = source._run_child(
        deadline=source.time.monotonic() + 55, started_at=NOW.isoformat()
    )
    assert result == raw and status == 0
    command, kwargs = calls[0]
    assert command[0] == source.sys.executable
    assert command[1:5] == ["-I", "-S", "-X", "utf8"]
    assert command[5].endswith("_moutai_share_evidence_bootstrap.py")
    assert command[6] == source.sys.prefix
    assert kwargs["stdin"] is subprocess.DEVNULL and kwargs["stderr"] is subprocess.DEVNULL
    assert kwargs["shell"] is False and kwargs["close_fds"] is True
    assert set(key.lower() for key in kwargs["env"]) <= {
        "systemroot",
        "windir",
        "temp",
        "tmp",
        "lang",
        "lc_all",
        "pythonioencoding",
    }
    assert 0 < calls[1][1] <= 50


def test_unknown_original_child_exit_is_quarantined_without_kill(monkeypatch):
    process = SimpleNamespace(
        pid=999,
        poll=lambda: None,
        wait=lambda **kwargs: (_ for _ in ()).throw(TimeoutError("private")),
    )
    with pytest.raises(source.CollectionCleanupUnconfirmed) as caught:
        source._reap(process, deadline=source.time.monotonic() + 1, started_at=NOW.isoformat())
    assert source._QUARANTINE[0] is process
    with pytest.raises(source.CollectionCleanupUnconfirmed) as again:
        source.collect_bounded()
    assert again.value is caught.value
    with pytest.raises(source.CollectionCleanupUnconfirmed) as direct:
        source.collect()
    assert direct.value is caught.value
    with pytest.raises(source.CollectionCleanupUnconfirmed) as raw:
        source.download(source.BOARD_URL, deadline=source.time.monotonic() + 1)
    assert raw.value is caught.value
    assert str(caught.value) == "MOUTAI_SHARE_EVIDENCE_COLLECTION_CLEANUP_UNCONFIRMED"


def test_unknown_exit_during_primary_timeout_cannot_be_downgraded_to_timeout_failure(monkeypatch):
    process = SimpleNamespace(
        pid=999,
        poll=lambda: None,
        wait=lambda **kwargs: (_ for _ in ()).throw(subprocess.TimeoutExpired("owned", 1)),
    )
    monkeypatch.setattr(source.subprocess, "Popen", lambda *args, **kwargs: process)
    with pytest.raises(source.CollectionCleanupUnconfirmed) as caught:
        source._run_child(deadline=source.time.monotonic() + 55, started_at=NOW.isoformat())
    assert source._QUARANTINE[2] is caught.value
    assert caught.value.child_pid == 999
    assert caught.value.child_started_at == NOW.isoformat()


@pytest.mark.parametrize(
    "change",
    [
        "duplicate",
        "float",
        "constant",
        "extra",
        "bad-text",
        "outer-clock",
        "exit124",
        "bad-code",
    ],
)
def test_parent_closed_protocol_never_admits_partial_or_ambiguous_success(monkeypatch, change):
    value = bundle().model_dump(mode="json")
    status = 0
    if change == "extra":
        value["permission"] = True
    elif change == "bad-text":
        value["documents"][0]["pages"][0]["text"] += "unknown"
    elif change == "outer-clock":
        value["completed_at"] = "2026-10-27T14:00:00Z"
    elif change == "exit124":
        status = 124
    elif change == "bad-code":
        status, value = 1, {"error": "PRIVATE"}
    raw = json.dumps(value).encode()
    if change == "duplicate":
        raw = b'{"contract":"x","contract":"x"}'
    elif change == "float":
        raw = b'{"value":1.0}'
    elif change == "constant":
        raw = b'{"value":NaN}'
    stamps = iter((NOW, NOW + timedelta(seconds=1)))
    monkeypatch.setattr(source, "utc_now", lambda: next(stamps))
    monkeypatch.setattr(source, "_run_child", lambda **kwargs: (raw, status))
    with pytest.raises(source.CollectionRejected):
        source.collect_bounded()


def test_parent_accepts_complete_reparsed_bundle_only_inside_original_external_clocks(monkeypatch):
    original = bundle()
    stamps = iter((NOW, NOW + timedelta(seconds=1)))
    monkeypatch.setattr(source, "utc_now", lambda: next(stamps))
    monkeypatch.setattr(
        source, "_run_child", lambda **kwargs: (original.model_dump_json().encode(), 0)
    )
    assert source.collect_bounded() == original
