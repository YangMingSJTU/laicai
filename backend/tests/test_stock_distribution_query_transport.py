"""Offline HTTP/IPC resource boundaries, including actual owned OS processes."""

import ast
import base64
import hashlib
import io
import json
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.error import HTTPError, URLError

import pytest

from laicai.market.providers import _stock_distribution_query_child as child
from laicai.market.providers import stock_distribution_query_transport as transport

NOW = datetime(2026, 10, 20, 10, tzinfo=UTC)
INVALID = "STOCK_DISTRIBUTION_QUERY_RESPONSE_INVALID"
UNAVAILABLE = "STOCK_DISTRIBUTION_QUERY_SOURCE_UNAVAILABLE"
TIMEOUT = "STOCK_DISTRIBUTION_QUERY_TIMEOUT"


def page_body(page_no=1, *, total=9):
    count = min(5, max(0, total - (page_no - 1) * 5))
    rows = [{"NUM": str((page_no - 1) * 5 + index + 1)} for index in range(count)]
    return {
        "isPagination": "true",
        "pageHelp": {
            "total": total,
            "pageCount": max(1, (total + 4) // 5),
            "pageNo": page_no,
            "pageSize": 5,
            "beginPage": page_no,
            "endPage": page_no,
            "cacheSize": 1,
            "data": rows,
        },
        "result": rows,
    }


def raw_page(page_no=1, *, total=9):
    return json.dumps(page_body(page_no, total=total), separators=(",", ":")).encode()


def ipc_payload(pages=2):
    items = []
    for index, page_no in enumerate(list(range(1, pages + 1)) * 2, 1):
        items.append(
            {
                "request_url": child.request_url(page_no),
                "body_b64": base64.b64encode(raw_page(page_no, total=pages * 5)).decode(),
                "received_at": (NOW - timedelta(seconds=20 - index)).isoformat(),
            }
        )
    return {
        "started_at": (NOW - timedelta(seconds=20)).isoformat(),
        "completed_at": NOW.isoformat(),
        "documents": items,
    }


def encode(payload):
    return json.dumps(payload, separators=(",", ":"), allow_nan=False).encode()


def decode(payload):
    return transport._decode(encode(payload), now=NOW, request_url=child.request_url)


@pytest.fixture
def process(monkeypatch):
    captured, events = {}, []

    class Process:
        output = b"{}"
        exitcode = 0
        fail_wait = None
        fail_poll = False
        fail_kill = False
        cleanup_unconfirmed = False

        def __init__(self, command, **options):
            captured.update(command=command, **options)
            options["stdout"].write(self.output)
            options["stdout"].flush()
            self.returncode = None
            self.pid = 12345

        def __enter__(self):
            raise AssertionError("Popen context manager would allow an unbounded exit wait")

        def __exit__(self, *_):
            raise AssertionError("Popen context manager would allow an unbounded exit wait")

        def wait(self, timeout=None):
            events.append(("wait", timeout))
            if timeout is not None and timeout > 5 and self.fail_wait is not None:
                raise self.fail_wait
            if timeout is not None and timeout <= 5 and self.cleanup_unconfirmed:
                raise subprocess.TimeoutExpired("PRIVATE_SENTINEL", timeout)
            if self.returncode is None:
                self.returncode = self.exitcode
            return self.returncode

        def poll(self):
            if self.fail_poll:
                raise OSError("PRIVATE_SENTINEL")
            return self.returncode

        def kill(self):
            events.append("kill")
            if self.fail_kill:
                raise OSError("PRIVATE_SENTINEL")
            self.returncode = -9

    monkeypatch.setattr(transport.subprocess, "Popen", Process)
    monkeypatch.setattr(transport, "monotonic", lambda: 10)
    return SimpleNamespace(cls=Process, captured=captured, events=events)


def test_parent_direct_base_interpreter_hidden_minimal_env_and_private_ipc(process, monkeypatch):
    for key in (
        "LAICAI_DATABASE_URL",
        "DATABASE_URL",
        "OPENAI_API_KEY",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "ALL_PROXY",
        "NO_PROXY",
        "PYTHONPATH",
        "PYTHONHOME",
        "PYTHONSTARTUP",
        "SSL_CERT_FILE",
        "REQUESTS_CA_BUNDLE",
    ):
        monkeypatch.setenv(key, "PRIVATE_SENTINEL")
    assert transport._run_child() == b"{}"
    options = process.captured
    assert options["command"][:5] == [sys._base_executable, "-I", "-S", "-X", "utf8"]
    assert len(options["command"]) == 6
    assert Path(options["command"][5]) == Path(child.__file__).resolve()
    assert set(key.lower() for key in options["env"]) <= transport._ENV_KEYS
    assert "PRIVATE_SENTINEL" not in json.dumps(options["env"])
    assert options["stdin"] is subprocess.DEVNULL
    assert options["stderr"] is subprocess.DEVNULL
    assert options["stdout"] is not subprocess.PIPE
    assert options["stdout"].closed
    assert options["close_fds"] is True
    assert options["shell"] is False
    assert options["creationflags"] == (
        subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    )
    assert process.events == [("wait", 40)]


@pytest.mark.parametrize(
    "failure,expected",
    [
        (subprocess.TimeoutExpired("PRIVATE_SENTINEL", 45), TIMEOUT),
        (OSError("PRIVATE_SENTINEL"), UNAVAILABLE),
    ],
)
def test_timeout_or_wait_failure_kills_reaps_then_closes_ipc(process, failure, expected):
    process.cls.fail_wait = failure
    with pytest.raises(transport.StockDistributionQueryTransportError, match=f"^{expected}$"):
        transport._run_child()
    assert process.events[-2:] == ["kill", ("wait", 5)]
    assert process.captured["stdout"].closed


@pytest.mark.parametrize("cancel", [KeyboardInterrupt, GeneratorExit])
def test_cancellation_preserves_cancellation_after_kill_and_reap(process, cancel):
    process.cls.fail_wait = cancel()
    with pytest.raises(cancel):
        transport._run_child()
    assert process.events[-2:] == ["kill", ("wait", 5)]
    assert process.captured["stdout"].closed


def test_transient_poll_error_does_not_skip_kill_and_reap(process):
    process.cls.fail_wait = subprocess.TimeoutExpired("PRIVATE_SENTINEL", 45)
    process.cls.fail_poll = True
    with pytest.raises(transport.StockDistributionQueryTransportError, match=f"^{TIMEOUT}$"):
        transport._run_child()
    assert process.events[-2:] == ["kill", ("wait", 5)]


def test_kill_race_still_waits_for_owned_child(process):
    process.cls.fail_wait = subprocess.TimeoutExpired("PRIVATE_SENTINEL", 45)
    process.cls.fail_kill = True
    with pytest.raises(transport.StockDistributionQueryTransportError, match=f"^{TIMEOUT}$"):
        transport._run_child()
    assert process.events[-2:] == ["kill", ("wait", 5)]


@pytest.mark.parametrize(
    "failure", [subprocess.TimeoutExpired("PRIVATE_SENTINEL", 40), KeyboardInterrupt()]
)
def test_failed_kill_and_still_live_child_returns_finite_unconfirmed_cleanup(process, failure):
    process.cls.fail_wait = failure
    process.cls.fail_kill = process.cls.cleanup_unconfirmed = True
    with pytest.raises(
        transport.StockDistributionQueryTransportError,
        match="^STOCK_DISTRIBUTION_QUERY_CLEANUP_UNCONFIRMED$",
    ) as caught:
        transport._run_child()
    assert caught.value.child_pid == 12345
    assert process.events[-2:] == ["kill", ("wait", 5)]
    assert process.captured["stdout"].closed


def test_parent_reserves_remaining_deadline_for_finite_cleanup(process, monkeypatch):
    ticks = iter([10, 12, 52])
    monkeypatch.setattr(transport, "monotonic", lambda: next(ticks))
    process.cls.fail_wait = subprocess.TimeoutExpired("PRIVATE_SENTINEL", 38)
    with pytest.raises(transport.StockDistributionQueryTransportError, match=f"^{TIMEOUT}$"):
        transport._run_child()
    assert process.events == [("wait", 38), "kill", ("wait", 3)]


def test_cleanup_does_not_wait_after_parent_deadline(process, monkeypatch):
    ticks = iter([10, 10, 55])
    monkeypatch.setattr(transport, "monotonic", lambda: next(ticks))
    process.cls.fail_wait = subprocess.TimeoutExpired("PRIVATE_SENTINEL", 40)
    process.cls.fail_kill = True
    with pytest.raises(
        transport.StockDistributionQueryTransportError,
        match="^STOCK_DISTRIBUTION_QUERY_CLEANUP_UNCONFIRMED$",
    ):
        transport._run_child()
    assert process.events == [("wait", 40), "kill"]


@pytest.mark.parametrize("size", [0, transport.MAX_OUTPUT_BYTES + 1])
def test_output_fstat_limit_rejects_before_any_ipc_read(process, monkeypatch, size):
    process.cls.output = b"PRIVATE_SENTINEL"
    original_file = transport.tempfile.TemporaryFile
    read = Mock(side_effect=AssertionError("IPC must not be read before fstat admission"))

    def tracked_file(**options):
        output = original_file(**options)
        output.read = read
        return output

    monkeypatch.setattr(transport.tempfile, "TemporaryFile", tracked_file)
    monkeypatch.setattr(transport.os, "fstat", lambda _: SimpleNamespace(st_size=size))
    with pytest.raises(transport.StockDistributionQueryTransportError, match=f"^{INVALID}$"):
        transport._run_child()
    read.assert_not_called()
    assert process.captured["stdout"].closed


@pytest.mark.parametrize("exitcode,expected", [(2, UNAVAILABLE), (9, UNAVAILABLE), (3, TIMEOUT)])
def test_nonzero_output_and_exception_text_are_never_exposed(process, exitcode, expected):
    process.cls.exitcode, process.cls.output = exitcode, b"PRIVATE_SENTINEL"
    with pytest.raises(transport.StockDistributionQueryTransportError, match=f"^{expected}$"):
        transport._run_child()


def test_spawn_failure_is_static_and_temporary_file_is_closed(monkeypatch):
    captured = []

    def failed(*_, **options):
        captured.append(options["stdout"])
        raise OSError("PRIVATE_SENTINEL")

    monkeypatch.setattr(transport.subprocess, "Popen", failed)
    with pytest.raises(transport.StockDistributionQueryTransportError, match=f"^{UNAVAILABLE}$"):
        transport._run_child()
    assert captured[0].closed


@pytest.mark.parametrize("value", ["PRIVATE_SENTINEL", None, {}, 1])
def test_error_constructor_cannot_echo_arbitrary_values(value):
    assert str(transport.StockDistributionQueryTransportError(value)) == INVALID


def test_stdlib_child_has_no_application_sdk_site_or_subprocess_imports():
    source = Path(child.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    imports = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.extend(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imports.append((node.module or "").split(".")[0])
    assert set(imports) <= {
        "base64",
        "json",
        "os",
        "sys",
        "threading",
        "time",
        "datetime",
        "urllib",
    }
    assert not {"site", "subprocess", "laicai", "baostock", "sqlalchemy"} & set(imports)


def test_child_constants_and_exact_builder_match_contract():
    from laicai.market import stock_distribution_query_contract as contract

    for key in (
        "MAX_PAGES",
        "PAGE_SIZE",
        "MAX_HTTP_BYTES",
        "MAX_TOTAL_BYTES",
        "TOTAL_SECONDS",
        "MAX_OUTPUT_BYTES",
    ):
        assert getattr(child, key) == getattr(transport, key) == getattr(contract, key)
    for page_no in range(1, 9):
        assert child.request_url(page_no) == contract.request_url(page_no)
        assert f"pageHelp.pageNo={page_no}&pageHelp.beginPage={page_no}" in child.request_url(
            page_no
        )
        assert f"pageHelp.endPage={page_no}&pageHelp.cacheSize=1" in child.request_url(page_no)


@pytest.mark.parametrize("page_no", [True, False, 0, -1, 9, 1.0, "1", None, []])
def test_child_builder_rejects_non_integer_or_out_of_range_pages(page_no):
    with pytest.raises(ValueError, match="^QUERY_PAGE_INVALID$"):
        child.request_url(page_no)


@pytest.mark.parametrize("seconds,expected", [(40, 8), (9, 8), (8, 8), (0.5, 0.5)])
def test_socket_timeout_is_bounded_by_absolute_remaining_time(monkeypatch, seconds, expected):
    monkeypatch.setattr(child.time, "monotonic", lambda: 10)
    assert child.remaining(10 + seconds) == expected


@pytest.mark.parametrize("seconds", [0, -1, 41, float("nan"), float("inf")])
def test_invalid_or_elapsed_deadline_fails_closed(monkeypatch, seconds):
    monkeypatch.setattr(child.time, "monotonic", lambda: 10)
    with pytest.raises(ValueError, match="^QUERY_TIMEOUT$"):
        child.remaining(10 + seconds)


class Response:
    def __init__(self, *, chunks=None, status=200, url=None):
        self.status = status
        self.url = child.request_url(1) if url is None else url
        self.chunks = iter([b"{}", b""] if chunks is None else chunks)
        self.socket = SimpleNamespace(settimeout=Mock())
        self.fp = SimpleNamespace(raw=SimpleNamespace(_sock=self.socket))
        self.read_sizes, self.closed = [], False
        self.after_read = lambda: None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.closed = True

    def geturl(self):
        return self.url

    def read1(self, size):
        self.read_sizes.append(size)
        result = next(self.chunks)
        self.after_read()
        return result


@pytest.fixture
def http(monkeypatch):
    state = SimpleNamespace(response=Response(), handlers=None, request=None, timeout=None)
    monkeypatch.setattr(child.time, "monotonic", lambda: 10)

    def build(*handlers):
        state.handlers = handlers

        def open_request(request, timeout):
            state.request, state.timeout = request, timeout
            if isinstance(state.response, BaseException):
                raise state.response
            return state.response

        return SimpleNamespace(open=open_request)

    monkeypatch.setattr(child, "build_opener", build)
    return state


def test_fixed_public_read_ignores_proxies_and_returns_original_bytes(http):
    http.response = Response(chunks=[b'{"a":', b"1}", b""])
    assert child.download(child.request_url(1), deadline=50) == b'{"a":1}'
    assert http.handlers[0].proxies == {}
    assert isinstance(http.handlers[1], child._NoRedirect)
    assert http.request.full_url == child.request_url(1)
    assert http.request.get_method() == "GET"
    assert http.request.get_header("Referer") == child.REFERER
    assert http.request.get_header("Accept-encoding") == "identity"
    assert http.timeout == 8
    assert [call.args[0] for call in http.response.socket.settimeout.call_args_list] == [8] * 3
    assert http.response.closed


def test_eof_with_already_closed_http_fp_is_safe(http):
    http.response = Response(chunks=[b""])
    http.response.fp = None
    assert child.download(child.request_url(1), deadline=50) == b""
    assert http.response.closed


def test_missing_tls_socket_fails_closed_and_closes_response(http):
    http.response.fp = object()
    with pytest.raises(ValueError, match="^QUERY_READ_FAILED$"):
        child.download(child.request_url(1), deadline=50)
    assert http.response.closed
    assert not http.response.read_sizes


@pytest.mark.parametrize(
    "url",
    [
        "http://query.sse.com.cn/commonQuery.do",
        "https://evil.example/PRIVATE_SENTINEL",
        child.request_url(1) + "&COMPANY_CODE=600000",
        child.request_url(1).replace("600519", "600000"),
        child.request_url(1).replace("pageHelp.beginPage=1", "pageHelp.beginPage=2"),
        child.request_url(1) + "#fragment",
        None,
    ],
)
def test_only_exact_closed_url_allowlist_can_open_a_socket(http, url):
    with pytest.raises(ValueError, match="^QUERY_URL_REJECTED$"):
        child.download(url, deadline=50)
    assert http.request is None


@pytest.mark.parametrize(
    "response",
    [
        Response(status=201),
        Response(status=403),
        Response(status=302),
        Response(url="https://evil.example/PRIVATE_SENTINEL"),
        Response(url=child.request_url(2)),
    ],
)
def test_status_and_response_url_cannot_change(http, response):
    http.response = response
    with pytest.raises(ValueError, match="^QUERY_READ_FAILED$"):
        child.download(child.request_url(1), deadline=50)
    assert response.closed and not response.read_sizes


def test_redirect_handler_rejects_without_following_location():
    with pytest.raises(ValueError, match="^QUERY_REDIRECT_REJECTED$"):
        child._NoRedirect().redirect_request(None, None, 302, "PRIVATE_SENTINEL", {}, "secret")


@pytest.mark.parametrize(
    "failure",
    [
        URLError("PRIVATE_SENTINEL"),
        OSError("PRIVATE_SENTINEL"),
        TimeoutError("PRIVATE_SENTINEL"),
        HTTPError("https://private", 403, "PRIVATE_SENTINEL", {}, None),
    ],
)
def test_network_errors_are_static_without_retry(http, failure):
    http.response = failure
    with pytest.raises(ValueError, match="^QUERY_READ_FAILED$"):
        child.download(child.request_url(1), deadline=50)


@pytest.mark.parametrize(
    "chunk", [b"x" * (65_536 + 1), "PRIVATE_SENTINEL"], ids=["over-page-cap", "non-binary"]
)
def test_page_byte_cap_and_binary_type_fail_and_close(http, chunk):
    http.response = Response(chunks=[chunk])
    with pytest.raises(ValueError, match="^QUERY_READ_FAILED$"):
        child.download(child.request_url(1), deadline=50)
    assert http.response.closed


def test_exact_page_cap_needs_bounded_one_byte_eof_check(http):
    http.response = Response(chunks=[b"x" * 65_536, b""])
    assert len(child.download(child.request_url(1), deadline=50)) == 65_536
    assert http.response.read_sizes == [65_536, 1]


def test_partial_remaining_total_budget_limits_the_next_actual_read(http):
    http.response = Response(chunks=[b"xx"])
    with pytest.raises(ValueError, match="^QUERY_READ_FAILED$"):
        child.download(child.request_url(1), deadline=50, byte_budget=1)
    assert http.response.read_sizes == [2]
    assert http.response.closed


@pytest.mark.parametrize("budget", [0, -1, True, 65_537, "5"])
def test_invalid_remaining_budget_cannot_open_a_socket(http, budget):
    with pytest.raises(ValueError, match="^QUERY_BYTE_BUDGET_INVALID$"):
        child.download(child.request_url(1), deadline=50, byte_budget=budget)
    assert http.request is None


def test_read_timeout_is_reduced_and_deadline_checked_after_read(http, monkeypatch):
    ticks = iter([10, 10, 49, 50, 50])
    monkeypatch.setattr(child.time, "monotonic", lambda: next(ticks))
    with pytest.raises(ValueError, match="^QUERY_TIMEOUT$"):
        child.download(child.request_url(1), deadline=50)
    assert http.response.socket.settimeout.call_args.args == (1,)
    assert http.response.closed


@pytest.mark.parametrize("total,pages", [(1, 1), (5, 1), (6, 2), (9, 2), (40, 8)])
def test_child_reads_only_small_strict_pagination(total, pages):
    assert child.pagination(raw_page(total=total), 1) == (total, pages)


@pytest.mark.parametrize(
    "key,value",
    [
        ("total", True),
        ("total", 0),
        ("total", -1),
        ("total", 41),
        ("total", "9"),
        ("pageCount", True),
        ("pageCount", 3),
        ("pageCount", 9),
        ("pageCount", 2.0),
        ("pageNo", True),
        ("pageNo", 2),
        ("pageSize", True),
        ("pageSize", 6),
        ("beginPage", 2),
        ("endPage", 2),
        ("cacheSize", True),
        ("cacheSize", 2),
    ],
)
def test_untrusted_pagination_cannot_expand_or_reshape_the_read(key, value):
    payload = page_body()
    payload["pageHelp"][key] = value
    with pytest.raises(ValueError, match="^QUERY_PAGINATION_INVALID$"):
        child.pagination(encode(payload), 1)


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"PRIVATE_SENTINEL",
        b"null",
        b"[]",
        b"{}",
        b"\xff",
        b'{"pageHelp":{},"pageHelp":{}}',
        b'{"pageHelp":{"total":9,"total":9}}',
        b'{"pageHelp":{"total":NaN}}',
        b"[" * 2000 + b"]" * 2000,
        b" " * (65_536 + 1),
    ],
    ids=lambda value: f"bytes-{len(value)}",
)
def test_child_json_is_strict_and_resource_bounded(raw):
    with pytest.raises(ValueError, match="^QUERY_PAGINATION_INVALID$"):
        child.pagination(raw, 1)


def test_two_rounds_visit_every_page_once_and_preserve_original_bytes(monkeypatch):
    calls = []
    monkeypatch.setattr(child.time, "monotonic", lambda: 10)

    def download(url, *, deadline, byte_budget):
        assert deadline == 50
        assert 0 < byte_budget <= child.MAX_HTTP_BYTES
        page_no = next(page for page in range(1, 9) if child.request_url(page) == url)
        calls.append(page_no)
        return raw_page(page_no)

    clock = iter(NOW + timedelta(microseconds=index) for index in range(6))
    monkeypatch.setattr(child, "download", download)
    payload = child.collect_documents(deadline=50, clock=lambda: next(clock))
    assert calls == [1, 2, 1, 2]
    assert payload["started_at"] == NOW.isoformat()
    assert payload["completed_at"] == (NOW + timedelta(microseconds=5)).isoformat()
    for item, page in zip(payload["documents"], calls, strict=True):
        assert set(item) == {"request_url", "body_b64", "received_at"}
        assert base64.b64decode(item["body_b64"], validate=True) == raw_page(page)


def test_full_eight_page_read_has_exactly_sixteen_documents_no_third_round(monkeypatch):
    calls = []
    monkeypatch.setattr(child.time, "monotonic", lambda: 10)

    def download(url, **_):
        page = next(page for page in range(1, 9) if child.request_url(page) == url)
        calls.append(page)
        return raw_page(page, total=40)

    monkeypatch.setattr(child, "download", download)
    assert len(child.collect_documents(deadline=50, clock=lambda: NOW)["documents"]) == 16
    assert calls == list(range(1, 9)) * 2


def test_changed_second_round_pagination_aborts_without_retry(monkeypatch):
    calls = []
    monkeypatch.setattr(child.time, "monotonic", lambda: 10)

    def download(url, **_):
        page = next(page for page in (1, 2) if child.request_url(page) == url)
        calls.append(page)
        return raw_page(page, total=6 if len(calls) == 3 else 9)

    monkeypatch.setattr(child, "download", download)
    with pytest.raises(ValueError, match="^QUERY_PAGINATION_CHANGED$"):
        child.collect_documents(deadline=50, clock=lambda: NOW)
    assert calls == [1, 2, 1]


def test_total_decoded_source_bytes_are_bounded_across_both_rounds(monkeypatch):
    monkeypatch.setattr(child.time, "monotonic", lambda: 10)
    monkeypatch.setattr(child, "MAX_TOTAL_BYTES", len(raw_page()) + 1)
    monkeypatch.setattr(child, "download", lambda *_args, **_kwargs: raw_page())
    with pytest.raises(ValueError, match="^QUERY_TOTAL_TOO_LARGE$"):
        child.collect_documents(deadline=50, clock=lambda: NOW)


@pytest.fixture
def child_main(monkeypatch):
    timers, output = [], SimpleNamespace(buffer=io.BytesIO())
    output.buffer.write = Mock(wraps=output.buffer.write)
    output.buffer.flush = Mock(wraps=output.buffer.flush)

    class Timer:
        def __init__(self, interval, callback):
            self.interval, self.callback = interval, callback
            self.started = self.cancelled = False
            timers.append(self)

        def start(self):
            self.started = True

        def cancel(self):
            self.cancelled = True

    monkeypatch.setattr(child.threading, "Timer", Timer)
    monkeypatch.setattr(child, "sys", SimpleNamespace(argv=[child.__file__], stdout=output))
    monkeypatch.setattr(child.time, "monotonic", lambda: 10)
    monkeypatch.setattr(child, "collect_documents", lambda **_: ipc_payload())
    return SimpleNamespace(timers=timers, output=output.buffer)


def test_main_has_full_budget_watchdog_and_one_capped_json_write(child_main):
    assert child.main() == 0
    assert json.loads(child_main.output.getvalue()) == ipc_payload()
    timer = child_main.timers[0]
    assert timer.interval == 40 and timer.daemon and timer.started and timer.cancelled
    assert timer.callback is child._deadline_exit
    assert child_main.output.write.call_count == 1
    child_main.output.flush.assert_called_once_with()


@pytest.mark.parametrize(
    "failure,exitcode",
    [
        (ValueError("QUERY_TIMEOUT"), 3),
        (RuntimeError("PRIVATE_SENTINEL"), 2),
        (KeyboardInterrupt(), 2),
    ],
)
def test_main_failures_never_write_private_content_and_cancel_watchdog(
    child_main, monkeypatch, failure, exitcode
):
    def failed(**_):
        raise failure

    monkeypatch.setattr(child, "collect_documents", failed)
    assert child.main() == exitcode
    assert child_main.output.getvalue() == b""
    assert child_main.timers[0].cancelled


def test_main_refuses_arguments_without_starting_reader(child_main, monkeypatch):
    monkeypatch.setattr(child.sys, "argv", [child.__file__, "PRIVATE_SENTINEL"])
    assert child.main() == 2
    assert not child_main.timers
    assert child_main.output.getvalue() == b""


def test_main_rejects_oversize_encoded_payload_without_partial_write(child_main, monkeypatch):
    monkeypatch.setattr(child, "MAX_OUTPUT_BYTES", 10)
    assert child.main() == 2
    assert child_main.output.getvalue() == b""
    assert child_main.timers[0].cancelled


def test_watchdog_remains_armed_until_flush_and_post_flush_deadline_check(child_main, monkeypatch):
    tick = [10]
    monkeypatch.setattr(child.time, "monotonic", lambda: tick[0])

    def flush():
        assert child_main.timers[0].started and not child_main.timers[0].cancelled
        tick[0] = 50

    monkeypatch.setattr(child_main.output, "flush", flush)
    assert child.main() == 3
    assert child_main.timers[0].cancelled


def test_flush_failure_cannot_report_success_or_leak(child_main, monkeypatch):
    def failed_flush():
        assert not child_main.timers[0].cancelled
        raise OSError("PRIVATE_SENTINEL")

    monkeypatch.setattr(child_main.output, "flush", failed_flush)
    assert child.main() == 2
    assert child_main.timers[0].cancelled


def test_incomplete_output_write_cannot_report_success(child_main, monkeypatch):
    monkeypatch.setattr(child_main.output, "write", lambda _: 1)
    assert child.main() == 2
    assert child_main.output.getvalue() == b""
    child_main.output.flush.assert_not_called()


def test_watchdog_exit_is_static_and_does_not_emit_remote_data(monkeypatch):
    exit_now = Mock()
    monkeypatch.setattr(child.os, "_exit", exit_now)
    child._deadline_exit()
    exit_now.assert_called_once_with(3)


def test_ipc_decoding_retains_every_original_byte_and_utc_receipt():
    documents, started, completed = decode(ipc_payload())
    assert started == NOW - timedelta(seconds=20) and completed == NOW
    assert len(documents) == 4
    for index, item in enumerate(documents):
        assert set(item) == {"request_url", "body", "received_at"}
        assert type(item["body"]) is bytes
        assert item["body"] == raw_page((index % 2) + 1, total=10)
        assert item["received_at"].utcoffset() == timedelta(0)


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"PRIVATE_SENTINEL",
        b"null",
        b"[]",
        b"{}",
        b"\xff",
        b'{"started_at":null,"started_at":null}',
        b'{"started_at":NaN}',
        b"[" * 2000 + b"]" * 2000,
        b" " * (transport.MAX_OUTPUT_BYTES + 1),
    ],
    ids=lambda value: f"bytes-{len(value)}",
)
def test_parent_ipc_json_is_strict_and_bounded(raw):
    with pytest.raises((ValueError, RecursionError)):
        transport._decode(raw, now=NOW, request_url=child.request_url)


@pytest.mark.parametrize("key", ["extra", "started_at", "completed_at", "documents"])
def test_parent_rejects_extra_or_missing_envelope_fields(key):
    payload = ipc_payload()
    if key == "extra":
        payload[key] = "PRIVATE_SENTINEL"
    else:
        payload.pop(key)
    with pytest.raises(ValueError):
        decode(payload)


@pytest.mark.parametrize(
    "stamp",
    [
        None,
        1,
        "PRIVATE_SENTINEL",
        "2026-10-20",
        "2026-10-20T10:00:00",
        "2026-10-20T10:00:00+08:00",
        "2026-10-20T10:00:00.1234567Z",
        "2026-13-20T10:00:00Z",
    ],
)
def test_parent_rejects_ambiguous_or_invalid_ipc_timestamp(stamp):
    payload = ipc_payload()
    payload["started_at"] = stamp
    with pytest.raises(ValueError):
        decode(payload)


@pytest.mark.parametrize(
    "case", ["future", "reverse", "over_budget", "early_receipt", "late_receipt", "receipt_reorder"]
)
def test_parent_rejects_untrusted_child_time_claims(case):
    payload = ipc_payload()
    if case == "future":
        payload["completed_at"] = (NOW + timedelta(microseconds=1)).isoformat()
    elif case == "reverse":
        payload["started_at"] = (NOW + timedelta(microseconds=1)).isoformat()
    elif case == "over_budget":
        payload["started_at"] = (NOW - timedelta(seconds=41)).isoformat()
    elif case == "early_receipt":
        payload["documents"][0]["received_at"] = (NOW - timedelta(seconds=21)).isoformat()
    elif case == "late_receipt":
        payload["documents"][-1]["received_at"] = (NOW + timedelta(microseconds=1)).isoformat()
    else:
        payload["documents"][2]["received_at"] = payload["documents"][0]["received_at"]
    with pytest.raises(ValueError):
        decode(payload)


@pytest.mark.parametrize("count", [0, 1, 3, 17, 18])
def test_parent_document_count_requires_two_complete_bounded_rounds(count):
    payload = ipc_payload(8)
    payload["documents"] = (payload["documents"] * 2)[:count]
    with pytest.raises(ValueError):
        decode(payload)


@pytest.mark.parametrize(
    "case",
    [
        "extra",
        "missing",
        "wrong_url",
        "reorder",
        "b64_type",
        "b64_space",
        "b64_unicode",
        "b64_padding",
        "empty_body",
        "oversize_body",
    ],
)
def test_parent_document_shape_base64_order_and_caps_are_closed(case):
    payload = ipc_payload()
    item = payload["documents"][0]
    if case == "extra":
        item["private"] = "PRIVATE_SENTINEL"
    elif case == "missing":
        item.pop("received_at")
    elif case == "wrong_url":
        item["request_url"] = "https://evil.example/PRIVATE_SENTINEL"
    elif case == "reorder":
        payload["documents"][0], payload["documents"][1] = (
            payload["documents"][1],
            payload["documents"][0],
        )
    elif case == "b64_type":
        item["body_b64"] = 1
    elif case == "b64_space":
        item["body_b64"] += "\n"
    elif case == "b64_unicode":
        item["body_b64"] = "非ASCII"
    elif case == "b64_padding":
        item["body_b64"] += "===="
    elif case == "empty_body":
        item["body_b64"] = ""
    else:
        item["body_b64"] = base64.b64encode(b"x" * (65_536 + 1)).decode()
    with pytest.raises(ValueError):
        decode(payload)


def test_parent_duplicate_nested_document_keys_cannot_be_smuggled():
    raw = encode(ipc_payload()).replace(b'"body_b64":', b'"body_b64":"", "body_b64":', 1)
    with pytest.raises(ValueError):
        transport._decode(raw, now=NOW, request_url=child.request_url)


def test_parent_total_decoded_cap_covers_both_rounds(monkeypatch):
    payload = ipc_payload()
    monkeypatch.setattr(transport, "MAX_TOTAL_BYTES", len(raw_page(total=10)) * 4 - 1)
    with pytest.raises(ValueError):
        decode(payload)


def test_parent_reparses_raw_documents_at_actual_utc_then_readmits(monkeypatch):
    from laicai.market import stock_distribution_query_contract as contract
    from laicai.market.providers import stock_distribution_query as provider

    payload = ipc_payload()
    batch, admitted, calls = object(), object(), []
    monkeypatch.setattr(transport, "_run_child", lambda: encode(payload))

    def parse(documents, *, started_at, completed_at, now):
        calls.append(("parse", documents, started_at, completed_at, now))
        assert now.utcoffset() == timedelta(0)
        assert now >= NOW
        assert all(type(item["body"]) is bytes for item in documents)
        return batch

    def admit(value, *, now):
        assert value is batch and now >= calls[0][-1]
        calls.append(("admit", now))
        return admitted

    monkeypatch.setattr(provider, "parse_query", parse)
    monkeypatch.setattr(contract, "admit", admit)
    assert transport.collect_bounded() is admitted
    assert [call[0] for call in calls] == ["parse", "admit"]
    assert calls[0][2] == NOW - timedelta(seconds=20) and calls[0][3] == NOW


@pytest.mark.parametrize("stage", ["parse", "admit"])
def test_parent_parser_and_admission_failures_are_closed(stage, monkeypatch):
    from laicai.market import stock_distribution_query_contract as contract
    from laicai.market.providers import stock_distribution_query as provider

    monkeypatch.setattr(transport, "_run_child", lambda: encode(ipc_payload()))

    def failed(*_, **__):
        raise RuntimeError("PRIVATE_SENTINEL")

    monkeypatch.setattr(provider, "parse_query", failed if stage == "parse" else lambda *_, **__: 1)
    monkeypatch.setattr(contract, "admit", failed)
    with pytest.raises(transport.StockDistributionQueryTransportError, match=f"^{INVALID}$"):
        transport.collect_bounded()


def synthetic_ipc():
    from stock_distribution_query_support import query_documents

    # These are explicitly synthetic parser documents, never captured source
    # success. Move their original test receipt schedule to actual parent UTC
    # so the independent 120-second admission age gate remains exercised.
    parts = query_documents()
    shifted = datetime.now(UTC) - timedelta(seconds=10) - parts["started_at"]
    for key in ("started_at", "completed_at", "now"):
        parts[key] += shifted
    for item in parts["documents"]:
        item["received_at"] += shifted
    return parts


def parts_to_ipc(parts):
    return encode(
        {
            "started_at": parts["started_at"].isoformat(),
            "completed_at": parts["completed_at"].isoformat(),
            "documents": [
                {
                    "request_url": item["request_url"],
                    "body_b64": base64.b64encode(item["body"]).decode("ascii"),
                    "received_at": item["received_at"].isoformat(),
                }
                for item in parts["documents"]
            ],
        }
    )


def test_real_parent_parser_computes_fresh_hashes_from_all_synthetic_original_bytes(monkeypatch):
    from laicai.market.stock_distribution_query_contract import receipt_digest, semantic_digest

    parts = synthetic_ipc()
    monkeypatch.setattr(transport, "_run_child", lambda: parts_to_ipc(parts))
    batch = transport.collect_bounded()
    assert batch.total_reported == 9 and len(batch.records) == 9
    assert batch.semantic_digest == semantic_digest(batch)
    assert batch.receipt_digest == receipt_digest(batch)
    pages = [page for turn in batch.rounds for page in turn.pages]
    for page, document in zip(pages, parts["documents"], strict=True):
        assert page.raw_sha256 == hashlib.sha256(document["body"]).hexdigest()
        assert page.received_at == document["received_at"]
    assert batch.ttm_yield is None and batch.economic_history_complete == "unverified"


@pytest.mark.parametrize("case", ["cash", "other_raw_field", "page_metadata"])
def test_parent_real_parser_rejects_second_page_drift_without_first_page_fallback(
    monkeypatch, case
):
    from stock_distribution_query_support import change_page, change_row

    parts = synthetic_ipc()
    if case == "cash":
        change_row(parts, 3, lambda row: row.update(A_BEFR_TAX_DIV="1.23451"))
    elif case == "other_raw_field":
        change_row(parts, 3, lambda row: row.update(OPEN_PRICE="changed"))
    else:
        change_page(parts, 3, lambda body: body["pageHelp"].update(endDate="2026-10-20"))
    monkeypatch.setattr(transport, "_run_child", lambda: parts_to_ipc(parts))
    with pytest.raises(transport.StockDistributionQueryTransportError, match=f"^{INVALID}$"):
        transport.collect_bounded()


@pytest.mark.parametrize("field", ["semantic_digest", "receipt_digest"])
def test_parent_readmission_rejects_parser_model_copy_hash_bypass(field, monkeypatch):
    from laicai.market.providers import stock_distribution_query as provider

    parts = synthetic_ipc()
    valid = provider.parse_query(**parts)
    tampered = valid.model_copy(update={field: "0" * 64})
    monkeypatch.setattr(transport, "_run_child", lambda: parts_to_ipc(parts))
    monkeypatch.setattr(provider, "parse_query", lambda *_, **__: tampered)
    with pytest.raises(transport.StockDistributionQueryTransportError, match=f"^{INVALID}$"):
        transport.collect_bounded()


@pytest.mark.parametrize("kind", ["timeout", "cancel", "large", "nonzero"])
def test_actual_offline_os_child_is_reaped_and_private_ipc_closed(tmp_path, monkeypatch, kind):
    # Only this test wrapper substitutes an owned TEST script. Production has
    # no selectable command/path/URL. No fake script can make a source request.
    script = tmp_path / "test-owned-stdlib-child.py"
    source = {
        "timeout": "import time\ntime.sleep(20)\n",
        "cancel": "import time\ntime.sleep(20)\n",
        "large": f"import os\nos.write(1, b'x' * {transport.MAX_OUTPUT_BYTES + 1})\n",
        "nonzero": "import sys\nsys.stderr.write('PRIVATE_SENTINEL')\nsys.exit(9)\n",
    }[kind]
    script.write_text(source, encoding="utf-8")
    original_popen, actual, captured = subprocess.Popen, [], []

    def owned_process(command, **options):
        assert command[:5] == [sys._base_executable, "-I", "-S", "-X", "utf8"]
        replacement = [*command[:5], str(script)]
        process = original_popen(replacement, **options)
        actual.append(process)
        captured.append(options["stdout"])
        real_wait = process.wait

        def observed_wait(timeout=None):
            if timeout is not None and kind in {"timeout", "cancel"}:
                assert 0 < timeout <= 40
                try:
                    return real_wait(timeout=0.05)
                except subprocess.TimeoutExpired:
                    if kind == "cancel":
                        assert process.poll() is None
                        raise KeyboardInterrupt from None
                    raise
            return real_wait(timeout=timeout)

        process.wait = observed_wait
        return process

    monkeypatch.setattr(transport.subprocess, "Popen", owned_process)
    if kind == "cancel":
        with pytest.raises(KeyboardInterrupt):
            transport._run_child()
    else:
        expected = {"timeout": TIMEOUT, "large": INVALID, "nonzero": UNAVAILABLE}[kind]
        with pytest.raises(transport.StockDistributionQueryTransportError, match=f"^{expected}$"):
            transport._run_child()
    assert len(actual) == 1
    assert actual[0].poll() is not None and actual[0].returncode is not None
    assert captured[0].closed
    assert actual[0].stdout is None and actual[0].stderr is None
    assert set(tmp_path.iterdir()) == {script}
