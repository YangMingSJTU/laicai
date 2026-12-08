"""Injected source/IPC tests only; no HTTP, PDF decode, process or artifacts."""

import base64
import hashlib
import io
import json
import re
import subprocess
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from email.message import Message
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from test_moutai_cash_confirmation import pages as confirmation_pages
from test_moutai_cash_revision import template as revision_template
from test_stock_cash_notice import template as notice_template

from laicai.market.providers import _moutai_cash_evidence_bootstrap as bootstrap
from laicai.market.providers import _moutai_cash_evidence_child as child
from laicai.market.providers import moutai_cash_evidence_collection as source

NOW = datetime(2026, 10, 24, 1, tzinfo=UTC)


def clock(start=NOW):
    at = start

    def sample():
        nonlocal at
        at += timedelta(microseconds=1)
        return at

    return sample


def split_pages(text, count):
    matches = list(re.finditer(r"(?m)^([1-4])\n", text))
    assert len(matches) == count
    return {
        int(match[1]): text[
            match.start() : matches[index + 1].start() if index + 1 < count else len(text)
        ]
        for index, match in enumerate(matches)
    }


def inputs(tag="A"):
    revised, _ = revision_template(
        original_cash="27.993", total=1252270215, excluded=794176, cancelled=2188614
    )
    pages = {
        "interim_notice": split_pages(notice_template(), 4),
        "annual_notice": split_pages(notice_template("annual"), 4),
        "revision": split_pages(revised, 3),
        "annual_report": confirmation_pages.__wrapped__(),
    }
    calls = []

    def fetch(url, *, deadline):
        assert deadline > source.time.monotonic()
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
def isolated(monkeypatch):
    monkeypatch.setattr(source, "_QUARANTINE", None)
    monkeypatch.setattr(
        source.subprocess, "Popen", Mock(side_effect=AssertionError("No actual child"))
    )
    monkeypatch.setattr(source, "build_opener", Mock(side_effect=AssertionError("No actual HTTP")))


def test_fixed_four_document_bundle_original_receipts_and_reparsed_semantics():
    fetch, extract, calls = inputs()
    result = source.collect(clock=clock(), fetch=fetch, extractor=extract)
    assert calls == list(source.DOCUMENT_URLS.values())
    assert [document.kind for document in result.documents] == list(source.KINDS)
    assert source.validate_bundle(result.model_dump(mode="json")) == result
    assert source.validate_bundle(result) == result
    facts = source.parse_sources(result)
    assert facts.interim_notice.gross_cash_per_ex_date_share == "23.957"
    assert facts.confirmation.reported_cash_per_10_shares == "239.57"
    assert facts.confirmation.implementation_status == "reported_completed"
    assert facts.confirmation.document_published_on is None
    assert facts.annual_notice.gross_cash_per_ex_date_share == "28.02423"
    assert (
        facts.annual_notice.implementation_status
        == facts.revision.implementation_status
        == "unverified"
    )
    assert all(
        getattr(facts, key).payment_status == "unverified" for key in type(facts).model_fields
    )
    assert all(
        getattr(facts, key).economic_coverage == "unverified" for key in type(facts).model_fields
    )
    assert result.started_at < result.documents[0].received_at < result.completed_at
    assert (source.WORK_SECONDS, source.PARENT_SECONDS, source.CLEANUP_SECONDS) == (50, 55, 5)
    assert (source.MAX_PDF_BYTES, source.MAX_PROTOCOL_BYTES) == (4 * 1024**2, 8 * 1024**2)


@pytest.mark.parametrize("where", ["bundle", "document", "page"])
def test_model_copy_unknown_fields_are_not_laundered_by_model_dump(where):
    original = bundle()
    if where == "bundle":
        copied = original.model_copy(update={"financial_permission": True})
    elif where == "document":
        document = original.documents[0].model_copy(update={"implemented": True})
        copied = original.model_copy(update={"documents": (document, *original.documents[1:])})
    else:
        document = original.documents[0]
        page = document.pages[0].model_copy(update={"permit": True})
        document = document.model_copy(update={"pages": (page, *document.pages[1:])})
        copied = original.model_copy(update={"documents": (document, *original.documents[1:])})
    with pytest.raises(source.CollectionRejected):
        source.validate_bundle(copied)


@pytest.mark.parametrize(
    "field,value",
    [
        ("instrument_id", "XSHG:510300"),
        ("contract", "old"),
        ("started_at", "2027-01-01T00:00:00Z"),
        ("completed_at", "2020-01-01T00:00:00Z"),
    ],
)
def test_wrong_bundle_identity_or_clocks_reject(field, value):
    raw = bundle().model_dump(mode="json")
    raw[field] = value
    with pytest.raises(source.CollectionRejected):
        source.validate_bundle(raw)


@pytest.mark.parametrize(
    "change", ["url", "sha", "size", "pdf", "page", "kind", "order", "text", "extra"]
)
def test_parent_rechecks_original_metadata_page_identity_and_semantics(change):
    raw = bundle().model_dump(mode="json")
    document = raw["documents"][0]
    if change == "url":
        document["document_url"] += "?other=1"
    elif change == "sha":
        document["document_sha256"] = "0" * 64
    elif change == "size":
        document["document_size"] += 1
    elif change == "pdf":
        document["raw_pdf_base64"] = base64.b64encode(b"not pdf").decode()
    elif change == "page":
        document["pages"][0]["number"] = True
    elif change == "kind":
        document["kind"] = "annual_notice"
    elif change == "order":
        raw["documents"].reverse()
    elif change == "text":
        document["pages"][0]["text"] += "unreviewed amendment"
    else:
        document["implementation_status"] = "verified"
    with pytest.raises(source.CollectionRejected):
        source.validate_bundle(raw)


def test_seven_digit_original_receipts_and_submicrosecond_order_are_preserved():
    raw = bundle().model_dump(mode="json")
    raw["started_at"] = "2026-10-24T01:00:00.0000001Z"
    for index, document in enumerate(raw["documents"], 2):
        document["received_at"] = f"2026-10-24T01:00:00.000000{index}Z"
    raw["completed_at"] = "2026-10-24T01:00:00.0000006Z"
    accepted = source.validate_bundle(raw)
    assert accepted.model_dump(mode="json") == raw
    assert source.parse_sources(accepted).confirmation.received_at.endswith("0000005Z")
    raw["documents"][1]["received_at"] = "2026-10-24T01:00:00.0000001Z"
    with pytest.raises(source.CollectionRejected):
        source.validate_bundle(raw)


def test_aggregate_raw_bytes_and_complete_serialized_protocol_are_both_bounded(monkeypatch):
    original = bundle()
    raw = original.model_dump(mode="json")
    for document in raw["documents"][:2]:
        pdf = b"%PDF-" + b"x" * (2 * 1024**2 - 5)
        document.update(
            raw_pdf_base64=base64.b64encode(pdf).decode(),
            document_sha256=hashlib.sha256(pdf).hexdigest(),
            document_size=len(pdf),
        )
    with pytest.raises(source.CollectionRejected, match="BUNDLE_INVALID$"):
        source.validate_bundle(raw)
    monkeypatch.setattr(source, "MAX_PROTOCOL_BYTES", len(original.model_dump_json().encode()) - 1)
    with pytest.raises(source.CollectionRejected, match="BUNDLE_INVALID$"):
        source.validate_bundle(original)


@pytest.mark.parametrize("malformation", ["keys", "boolean-page", "nontext", "empty", "control"])
def test_child_collection_rejects_bad_decoder_output_without_later_fetch(malformation):
    fetch, _, calls = inputs()
    pages = split_pages(notice_template(), 4)
    if malformation == "keys":
        pages.pop(4)
    elif malformation == "boolean-page":
        pages[True] = pages.pop(1)
    elif malformation == "nontext":
        pages[1] = b"text"
    elif malformation == "empty":
        pages[1] = ""
    else:
        pages[1] += "\x00"
    with pytest.raises(source.CollectionRejected):
        source.collect(clock=clock(), fetch=fetch, extractor=lambda *a, **k: pages)
    assert calls == [source.INTERIM_SOURCE_URL]


@pytest.mark.parametrize("deadline", [True, float("nan"), float("inf"), -1])
def test_bad_deadline_rejects_before_any_fetch(deadline):
    fetch = Mock(side_effect=AssertionError("fetch"))
    with pytest.raises(source.CollectionRejected):
        source.collect(fetch=fetch, deadline=deadline)
    fetch.assert_not_called()


def test_no_source_io_or_decoder_from_parent_reparse(monkeypatch):
    original = bundle()
    monkeypatch.setattr(source, "download", Mock(side_effect=AssertionError("HTTP")))
    monkeypatch.setattr(source, "extract_pages", Mock(side_effect=AssertionError("decode")))
    assert source.parse_sources(original).annual_notice.implementation_status == "unverified"


@pytest.fixture
def transport(monkeypatch):
    state = SimpleNamespace(
        raw=b"%PDF-synthetic",
        status=200,
        url=source.DOCUMENT_URLS["interim_notice"],
        calls=[],
        read_error=None,
        closed=False,
    )
    headers = Message()
    headers["Content-Type"] = "application/pdf"
    headers["Content-Length"] = str(len(state.raw))
    state.headers = headers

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
            raw, state.raw = state.raw[:size], state.raw[size:]
            return raw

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


def test_normal_pdf_request_is_exact_proxy_free_complete_and_closed(transport):
    assert source.download(transport.url, deadline=source.time.monotonic() + 5) == b"%PDF-synthetic"
    assert transport.closed and len(transport.calls) == 1
    assert transport.handlers[0].proxies == {}
    assert isinstance(transport.handlers[1], source._NoRedirect)
    request, timeout = transport.calls[0]
    assert request.full_url == transport.url and 0 < timeout <= 5
    assert request.get_header("Accept-encoding") == "identity"


@pytest.mark.parametrize(
    "change", ["status", "url", "type", "encoding", "duplicate", "length", "body", "network"]
)
def test_transport_rejects_unreviewed_or_incomplete_http(transport, change):
    if change == "status":
        transport.status = 201
    elif change == "url":
        transport.url += "?other=1"
    elif change == "type":
        transport.headers.replace_header("Content-Type", "text/html")
    elif change == "encoding":
        transport.headers["Content-Encoding"] = "gzip"
    elif change == "duplicate":
        transport.headers["Content-Length"] = "9"
    elif change == "length":
        transport.headers.replace_header("Content-Length", "999")
    elif change == "body":
        transport.raw = b"html"
    else:
        transport.read_error = TimeoutError("PRIVATE")
    with pytest.raises(source.CollectionRejected):
        source.download(
            source.DOCUMENT_URLS["interim_notice"], deadline=source.time.monotonic() + 5
        )
    if change != "url":
        assert transport.closed


@pytest.mark.parametrize(
    "url",
    [
        "http://www.moutaichina.com/a.pdf",
        "https://example.com/a.pdf",
        source.INTERIM_SOURCE_URL + "?a=1",
        source.ANNUAL_SOURCE_URLS[0],
    ],
)
def test_only_four_exact_current_urls_are_fetchable_without_alias_rewrite(url):
    with pytest.raises(source.CollectionRejected, match="URL_REJECTED$"):
        source.download(url, deadline=source.time.monotonic() + 5)


def test_child_prints_one_json_and_discards_runtime_diagnostics(monkeypatch, capsys):
    original = bundle()

    def collect(**kwargs):
        print("PRIVATE")
        return original

    monkeypatch.setattr(child, "collect", collect)
    assert child.main(deadline=1) == 0
    output = capsys.readouterr()
    assert output.err == "" and "PRIVATE" not in output.out
    assert source.validate_bundle(json.loads(output.out)) == original


@pytest.mark.parametrize(
    "error",
    [
        RuntimeError("PRIVATE"),
        source.CollectionRejected("PRIVATE"),
        source.CollectionRejected("MOUTAI_CASH_EVIDENCE_COLLECTION_TIMEOUT"),
    ],
)
def test_child_errors_are_closed_no_arbitrary_text(monkeypatch, capsys, error):
    monkeypatch.setattr(child, "collect", lambda **k: (_ for _ in ()).throw(error))
    assert child.main(deadline=1) == 1
    output = capsys.readouterr()
    assert "PRIVATE" not in output.out and output.err == ""
    assert json.loads(output.out)["error"] in source.ERROR_CODES


def test_bootstrap_watchdog_uses_original_absolute_deadline_before_imports(monkeypatch):
    calls = []
    monkeypatch.setattr(bootstrap.time, "monotonic", lambda: 100)
    timer = SimpleNamespace(start=lambda: calls.append("started"), daemon=False)
    monkeypatch.setattr(
        bootstrap.threading,
        "Timer",
        lambda delay, fn, *, args: calls.append((delay, fn, args)) or timer,
    )
    bootstrap._start_watchdog(110)
    assert calls[0][0] == 10 and calls[0][2] == (124,)
    assert timer.daemon is True and calls[-1] == "started"


@pytest.mark.parametrize("deadline", [True, 100, 151, float("nan"), float("inf")])
def test_bootstrap_never_restarts_or_extends_a_deadline(monkeypatch, deadline):
    monkeypatch.setattr(bootstrap.time, "monotonic", lambda: 100)
    with pytest.raises(ValueError):
        bootstrap._start_watchdog(deadline)


def test_bootstrap_installs_watchdog_before_runtime_entry_and_keeps_absolute_deadline(
    monkeypatch,
):
    events = []
    monkeypatch.setattr(bootstrap.sys, "path", list(bootstrap.sys.path))
    monkeypatch.setattr(
        bootstrap.sys,
        "argv",
        [bootstrap.__file__, source.sysconfig.get_path("purelib"), "110"],
    )
    monkeypatch.setattr(
        bootstrap, "_start_watchdog", lambda deadline: events.append(("timer", deadline))
    )

    def runtime(*, deadline):
        assert events == [("timer", 110.0)]
        assert len(bootstrap.sys.argv) == 1
        events.append(("runtime", deadline))
        return 0

    monkeypatch.setattr(child, "main", runtime)
    assert bootstrap.main() == 0
    assert events == [("timer", 110.0), ("runtime", 110.0)]


def test_parent_uses_one_original_direct_child_with_file_stdout_and_safe_environment(monkeypatch):
    original = bundle()
    raw = original.model_dump_json().encode()
    output = io.BytesIO()
    output.fileno = lambda: 123
    monkeypatch.setattr(source.tempfile, "TemporaryFile", lambda **k: output)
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
    result, code = source._run_child(
        deadline=source.time.monotonic() + 55, started_at=NOW.isoformat()
    )
    assert result == raw and code == 0
    command, kwargs = calls[0]
    assert command[0] == source.sys._base_executable
    assert command[1:5] == ["-I", "-S", "-X", "utf8"]
    assert command[5].endswith("_moutai_cash_evidence_bootstrap.py")
    assert kwargs["stdin"] is subprocess.DEVNULL and kwargs["stderr"] is subprocess.DEVNULL
    assert kwargs["shell"] is False and kwargs["close_fds"] is True
    assert all(
        key.lower() in {"systemroot", "windir", "temp", "tmp", "lang", "lc_all", "pythonioencoding"}
        for key in kwargs["env"]
    )
    assert 0 < calls[1][1] <= 50


def test_unconfirmed_original_child_quarantines_same_error_without_kill(monkeypatch):
    process = SimpleNamespace(
        pid=999, poll=lambda: None, wait=lambda **k: (_ for _ in ()).throw(TimeoutError("PRIVATE"))
    )
    with pytest.raises(source.CollectionCleanupUnconfirmed) as caught:
        source._reap(process, deadline=source.time.monotonic() + 1, started_at=NOW.isoformat())
    assert source._QUARANTINE[0] is process
    with pytest.raises(source.CollectionCleanupUnconfirmed) as second:
        source.collect_bounded()
    assert second.value is caught.value and second.value.child_pid == 999
    assert "PRIVATE" not in str(second.value)


def test_parent_reparses_complete_child_bundle_inside_original_external_clock(monkeypatch):
    original = bundle()
    stamps = iter([NOW, NOW + timedelta(seconds=1)])
    monkeypatch.setattr(source, "utc_now", lambda: next(stamps))
    monkeypatch.setattr(source, "_run_child", lambda **k: (original.model_dump_json().encode(), 0))
    assert source.collect_bounded() == original


@pytest.mark.parametrize(
    "kind",
    ["duplicate-key", "float", "unknown-field", "bad-text", "outer-clock", "exit124", "bad-code"],
)
def test_parent_cannot_admit_partial_or_changed_protocol(monkeypatch, kind):
    original = bundle()
    value = original.model_dump(mode="json")
    code = 0
    if kind == "unknown-field":
        value["financial_permission"] = True
    elif kind == "bad-text":
        value["documents"][0]["pages"][0]["text"] += "mismatch"
    elif kind == "outer-clock":
        value["completed_at"] = "2026-10-25T01:00:00Z"
    elif kind == "exit124":
        code = 124
    elif kind == "bad-code":
        code, value = 1, {"error": "PRIVATE"}
    raw = json.dumps(value).encode()
    if kind == "duplicate-key":
        raw = b'{"contract":"x","contract":"x"}'
    elif kind == "float":
        raw = b'{"value":1.0}'
    stamps = iter([NOW, NOW + timedelta(seconds=1)])
    monkeypatch.setattr(source, "utc_now", lambda: next(stamps))
    monkeypatch.setattr(source, "_run_child", lambda **k: (raw, code))
    with pytest.raises(source.CollectionRejected):
        source.collect_bounded()
