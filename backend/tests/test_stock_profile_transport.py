"""Offline isolation, deadline, fixed-request and public-probe tests."""

import io
import json
import subprocess
import sys
import sysconfig
import time
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.error import URLError

import pytest

from laicai.market import stock_profile_probe as probe
from laicai.market.providers import _stock_profiles_bootstrap as bootstrap
from laicai.market.providers import _stock_profiles_child as child
from laicai.market.providers import stock_profile_transport as transport

NOW = datetime(2026, 10, 20, 6, 42, tzinfo=UTC)
FIXTURES = Path(__file__).with_name("fixtures") / "stock-profiles"


@pytest.fixture(autouse=True)
def reset_quarantine(monkeypatch):
    monkeypatch.setattr(transport, "_QUARANTINE", None)


@pytest.fixture
def source_documents():
    mapping = {
        "company": "sse-company",
        "shares": "sse-shares",
        "distributions": "sse-dividends",
        "basic": "baostock-basic",
        "quote": "baostock-quote",
        "profit": "baostock-profit-q2",
        "industry": "baostock-industry",
    }
    documents = {}
    for key, prefix in mapping.items():
        value = json.loads((FIXTURES / f"{prefix}-20261020.json").read_bytes())
        body = value["body"]
        if key in child.URLS:
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        documents[key] = {"body": body, "received_at": value["received_at"]}
        if key in child.URLS:
            documents[key]["request_url"] = value["source_url"]
    return documents


@pytest.fixture
def valid_batch(source_documents):
    from laicai.market.providers.stock_profiles import parse_stock_profile

    return parse_stock_profile(source_documents, received_at=NOW, now=NOW)


@pytest.fixture
def process(monkeypatch):
    captured, events = {}, []

    class Process:
        output = b"{}"
        exitcode = 0
        timeout = False
        interrupt = False
        kill_error = False
        cleanup_error = False

        def __init__(self, command, **options):
            captured.update(command=command, **options)
            self.stdout, self.pid, self.waits = None, 12345, 0
            options["stdout"].write(self.output)
            options["stdout"].flush()
            self.returncode = None

        def wait(self, timeout):
            assert timeout is not None and timeout > 0
            self.waits += 1
            events.append(("wait", timeout))
            if self.waits == 1 and self.timeout:
                raise subprocess.TimeoutExpired("PRIVATE_SENTINEL", 0)
            if self.waits == 1 and self.interrupt:
                raise KeyboardInterrupt
            if self.cleanup_error:
                raise subprocess.TimeoutExpired("PRIVATE_SENTINEL", timeout)
            if self.returncode is None:
                self.returncode = self.exitcode
            return self.returncode

        def poll(self):
            return self.returncode

        def kill(self):
            events.append("kill")
            if self.kill_error:
                raise OSError("PRIVATE_SENTINEL")
            self.returncode = -9

    monkeypatch.setattr(transport.subprocess, "Popen", Process)
    return SimpleNamespace(cls=Process, captured=captured, events=events)


def test_child_has_fixed_isolated_hidden_invocation_and_no_secrets(process, monkeypatch):
    for name in (
        "LAICAI_DATABASE_URL",
        "BAOSTOCK_API_KEY",
        "OPENAI_API_KEY",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "ALL_PROXY",
        "PYTHONPATH",
        "PYTHONSTARTUP",
    ):
        monkeypatch.setenv(name, "PRIVATE_SENTINEL")
    assert transport._run_child() == b"{}"
    options = process.captured
    assert options["command"][:5] == [sys._base_executable, "-I", "-S", "-X", "utf8"]
    assert Path(options["command"][5]).is_absolute()
    assert Path(options["command"][5]).name == "_stock_profiles_bootstrap.py"
    assert Path(options["command"][6]) == Path(sysconfig.get_path("purelib")).resolve()
    assert len(options["command"]) == 7
    assert set(k.lower() for k in options["env"]) <= transport._ENV_KEYS | {"pythonioencoding"}
    assert options["env"]["PYTHONIOENCODING"] == "utf-8"
    assert "PRIVATE_SENTINEL" not in json.dumps(options["env"])
    assert options["stdin"] is subprocess.DEVNULL
    assert options["stderr"] is subprocess.DEVNULL
    assert options["stdout"] is not subprocess.PIPE
    assert options["stdout"].closed
    assert options["shell"] is False and options["close_fds"] is True
    assert options["creationflags"] == (
        subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    )


def test_timeout_and_cancellation_kill_reap_before_return(process):
    process.cls.timeout = True
    with pytest.raises(transport.StockProfileTransportError, match="^STOCK_PROFILE_TIMEOUT$"):
        transport._run_child()
    assert "kill" in process.events
    killed = process.events.index("kill")
    assert process.events[killed + 1][0] == "wait"
    assert 0 < process.events[killed + 1][1] <= transport.CLEANUP_SECONDS
    process.cls.timeout, process.cls.interrupt = False, True
    with pytest.raises(KeyboardInterrupt):
        transport._run_child()
    assert process.events[-2] == "kill"
    assert process.events[-1][0] == "wait" and 0 < process.events[-1][1] <= 5


def test_kill_failure_preserves_exact_unknown_error_and_blocks_second_launch(process, monkeypatch):
    process.cls.timeout = process.cls.kill_error = process.cls.cleanup_error = True
    with pytest.raises(transport.StockProfileTransportError) as first:
        transport._run_child(started_at=NOW)
    assert first.value.code == "STOCK_PROFILE_CLEANUP_UNCONFIRMED"
    assert first.value.child_pid == 12345 and first.value.child_started_at == NOW
    assert 0 < process.events[-1][1] <= transport.CLEANUP_SECONDS
    blocked = Mock(side_effect=AssertionError("NO_SECOND_CHILD"))
    monkeypatch.setattr(transport, "_run_child", blocked)
    with pytest.raises(transport.StockProfileTransportError) as repeated:
        transport.collect_bounded()
    assert repeated.value is first.value
    blocked.assert_not_called()
    assert process.captured["stdout"].closed


@pytest.mark.parametrize(
    "secondary",
    [
        OSError("PRIVATE_SENTINEL"),
        KeyboardInterrupt(),
        SystemExit(1),
        RuntimeError("PRIVATE_SENTINEL"),
    ],
    ids=["ipc-oserror", "ipc-cancel", "ipc-system-exit", "ipc-unknown-error"],
)
def test_ipc_close_failure_never_replaces_original_quarantined_unknown(
    process, monkeypatch, secondary
):
    original = transport.tempfile.TemporaryFile

    class Output:
        def __init__(self, *args, **kwargs):
            self.file = original(*args, **kwargs)

        def __enter__(self):
            return self.file

        def __exit__(self, *_args):
            self.file.close()
            raise secondary

    monkeypatch.setattr(transport.tempfile, "TemporaryFile", Output)
    process.cls.timeout = process.cls.kill_error = process.cls.cleanup_error = True
    with pytest.raises(transport.StockProfileTransportError) as caught:
        transport._run_child(started_at=NOW)
    assert caught.value is transport._QUARANTINE[2]
    assert caught.value.code == "STOCK_PROFILE_CLEANUP_UNCONFIRMED"
    assert caught.value.child_pid == 12345 and caught.value.child_started_at == NOW
    assert "PRIVATE_SENTINEL" not in str(caught.value)
    assert process.captured["stdout"].closed


def test_expired_work_budget_never_launches_and_cleanup_has_no_unbounded_wait(monkeypatch):
    import ast

    popen = Mock(side_effect=AssertionError("NO_PROCESS"))
    monkeypatch.setattr(transport.subprocess, "Popen", popen)
    with pytest.raises(transport.StockProfileTransportError, match="STOCK_PROFILE_TIMEOUT"):
        transport._run_child(deadline=transport.monotonic() + 4)
    popen.assert_not_called()
    tree = ast.parse(Path(transport.__file__).read_text(encoding="utf-8"))
    waits = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "wait"
    ]
    assert waits and all(any(item.arg == "timeout" for item in node.keywords) for node in waits)
    assert all(
        "Popen" not in ast.unparse(item.context_expr)
        for node in ast.walk(tree)
        if isinstance(node, ast.With)
        for item in node.items
    )


def test_parse_and_admission_share_original_parent_deadline(valid_batch, monkeypatch):
    from laicai.market import stock_profile_v3_contract as contract

    clock, calls = {"now": 0}, []
    monkeypatch.setattr(transport, "monotonic", lambda: clock["now"])
    monkeypatch.setattr(transport, "utc_now", lambda: NOW)

    def run(**kwargs):
        calls.append(kwargs)
        clock["now"] = 49
        return valid_batch.model_dump_json().encode()

    original = contract.admit

    def admit(*args, **kwargs):
        result = original(*args, **kwargs)
        clock["now"] = 56
        return result

    monkeypatch.setattr(transport, "_run_child", run)
    monkeypatch.setattr(contract, "admit", admit)
    with pytest.raises(transport.StockProfileTransportError, match="STOCK_PROFILE_TIMEOUT"):
        transport.collect_bounded()
    assert calls == [{"deadline": 55, "started_at": NOW}]


def test_launch_time_uses_work_budget_and_leaves_only_original_cleanup_reserve(
    process, monkeypatch
):
    clock = {"now": 0}
    original = transport.subprocess.Popen

    def spawn(*args, **kwargs):
        result = original(*args, **kwargs)
        clock["now"] = 51
        return result

    monkeypatch.setattr(transport, "monotonic", lambda: clock["now"])
    monkeypatch.setattr(transport.subprocess, "Popen", spawn)
    with pytest.raises(transport.StockProfileTransportError, match="STOCK_PROFILE_TIMEOUT"):
        transport._run_child(deadline=55, started_at=NOW)
    assert process.events == ["kill", ("wait", 4)]


def test_child_output_cap_rejects_before_unbounded_read_and_closes_ipc(process, monkeypatch):
    monkeypatch.setattr(transport, "MAX_OUTPUT_BYTES", 16)
    process.cls.output = b"PRIVATE_SENTINEL" * 100
    with pytest.raises(
        transport.StockProfileTransportError, match="^STOCK_PROFILE_RESPONSE_INVALID$"
    ):
        transport._run_child()
    assert process.captured["stdout"].closed
    assert len(process.events) == 1


def test_nonzero_source_output_is_not_exposed(process):
    process.cls.exitcode, process.cls.output = 2, b"PRIVATE_SENTINEL"
    with pytest.raises(
        transport.StockProfileTransportError, match="^STOCK_PROFILE_SOURCE_UNAVAILABLE$"
    ):
        transport._run_child()


def test_popen_failure_is_static(monkeypatch):
    def failed(*_, **__):
        raise OSError("PRIVATE_SENTINEL")

    monkeypatch.setattr(transport.subprocess, "Popen", failed)
    with pytest.raises(
        transport.StockProfileTransportError, match="^STOCK_PROFILE_SOURCE_UNAVAILABLE$"
    ):
        transport._run_child()


@pytest.mark.parametrize(
    "raw", [b"PRIVATE_SENTINEL", b"null", b"[]", b"{}", b'{"private":"secret"}']
)
def test_untrusted_child_payload_is_validated_and_sanitized(raw, monkeypatch):
    monkeypatch.setattr(transport, "_run_child", lambda **_kwargs: raw)
    with pytest.raises(
        transport.StockProfileTransportError, match="^STOCK_PROFILE_RESPONSE_INVALID$"
    ):
        transport.collect_bounded()


def test_child_valid_payload_is_readmitted(valid_batch, monkeypatch):
    monkeypatch.setattr(
        transport, "_run_child", lambda **_kwargs: valid_batch.model_dump_json().encode()
    )
    assert transport.collect_bounded() == valid_batch


class Result:
    def __init__(self, fields, rows, *, code="0", trailing_error=False):
        self.fields, self.rows, self.error_code = fields, rows, code
        self.index, self.trailing_error = -1, trailing_error

    def next(self):
        self.index += 1
        if self.index >= len(self.rows) and self.trailing_error:
            self.error_code = "PRIVATE_SENTINEL"
        return self.index < len(self.rows)

    def get_row_data(self):
        return self.rows[self.index]


@pytest.mark.parametrize(
    "result,maximum",
    [
        (None, 1),
        (Result(child.BASIC_FIELDS, [], code="PRIVATE_SENTINEL"), 1),
        (Result(("code",), []), 1),
        (Result(child.BASIC_FIELDS, [["1"]]), 1),
        (Result(child.BASIC_FIELDS, [[1] * 6]), 1),
        (Result(child.BASIC_FIELDS, [["X" * 129] * 6]), 1),
        (Result(child.BASIC_FIELDS, [["X"] * 6] * 2), 1),
        (Result(child.BASIC_FIELDS, [], trailing_error=True), 1),
    ],
)
def test_sdk_response_shape_and_error_is_closed(result, maximum):
    with pytest.raises(ValueError) as error:
        child.read_rows(result, child.BASIC_FIELDS, maximum)
    assert "PRIVATE_SENTINEL" not in str(error.value)


def test_fixed_sdk_requests_are_serial_and_preserve_empty_quarter(source_documents):
    calls = []

    def result(key):
        body = source_documents[key]["body"]
        return Result(tuple(body["fields"]), body["rows"] if key != "profit" else [])

    class SDK:
        def login(self, **kw):
            calls.append(("login", kw))
            return SimpleNamespace(error_code="0")

        def query_stock_basic(self, **kw):
            calls.append(("basic", kw))
            return result("basic")

        def query_stock_industry(self, **kw):
            calls.append(("industry", kw))
            return result("industry")

        def query_history_k_data_plus(self, *args, **kw):
            calls.append(("quote", args, kw))
            return result("quote")

        def query_profit_data(self, **kw):
            calls.append(("profit", kw))
            return result("profit")

    documents = child.sdk_documents(SDK(), deadline=time.monotonic() + 20, clock=lambda: NOW)
    assert [item[0] for item in calls] == ["login", "basic", "industry", "quote", "profit"]
    assert calls[1][1] == calls[2][1] == {"code": "sh.600519"}
    assert calls[3][1] == ("sh.600519", ",".join(child.QUOTE_FIELDS))
    assert calls[3][2] == {
        "start_date": "2026-09-19",
        "end_date": "2026-10-19",
        "frequency": "d",
        "adjustflag": "3",
    }
    assert calls[4][1] == {"code": "sh.600519", "year": 2026, "quarter": 2}
    assert documents["profit"]["body"]["rows"] == []
    assert set(documents) == {"basic", "industry", "quote", "profit"}
    assert all(part["received_at"] == NOW for part in documents.values())


@pytest.mark.parametrize(
    "clock", [lambda: datetime(2027, 1, 1, tzinfo=UTC), lambda: datetime(2026, 1, 1)]
)
def test_unreviewed_year_or_naive_clock_prevents_any_network(clock):
    def forbidden(*_, **__):
        pytest.fail("source call should not happen")

    with pytest.raises(ValueError, match="^STOCK_PROFILE_REVIEW_PERIOD_EXPIRED$"):
        child.collect_documents(fetch=forbidden, clock=clock)


def test_expired_deadline_and_unapproved_url_fail_before_open(monkeypatch):
    def forbidden(*_, **__):
        pytest.fail("source call should not happen")

    monkeypatch.setattr(child, "build_opener", forbidden)
    with pytest.raises(ValueError, match="^STOCK_PROFILE_TIMEOUT$"):
        child.remaining(time.monotonic() - 1)
    with pytest.raises(ValueError, match="^STOCK_PROFILE_URL_REJECTED$"):
        child.download("https://example.test/PRIVATE_SENTINEL", deadline=time.monotonic() + 1)


@pytest.mark.parametrize(
    "case", ["over_cap", "redirect", "http_error", "network", "http_exception"]
)
def test_http_caps_redirects_and_errors_are_closed(case, monkeypatch):
    class Response:
        status = 503 if case == "http_error" else 200

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def geturl(self):
            return (
                "https://example.test/PRIVATE_SENTINEL" if case == "redirect" else child.COMPANY_URL
            )

        def read(self, maximum):
            return b"X" * maximum

    class Opener:
        def open(self, request, **options):
            assert request.get_full_url() == child.COMPANY_URL
            assert options["timeout"] <= 8
            if case == "network":
                raise URLError("PRIVATE_SENTINEL")
            if case == "http_exception":
                raise child.HTTPError(child.COMPANY_URL, 403, "PRIVATE_SENTINEL", {}, None)
            return Response()

    monkeypatch.setattr(child, "build_opener", lambda *args: Opener())
    monkeypatch.setattr(child, "MAX_HTTP_BYTES", 32)
    with pytest.raises(ValueError) as error:
        child.download(child.COMPANY_URL, deadline=time.monotonic() + 20)
    assert "PRIVATE_SENTINEL" not in str(error.value)


def test_redirect_handler_never_follows_external_destination():
    with pytest.raises(ValueError, match="^STOCK_PROFILE_REDIRECT_REJECTED$"):
        child._NoRedirect().redirect_request(None, None, 302, None, {}, "https://example.test")


def test_child_refuses_arguments_without_source_io(monkeypatch):
    monkeypatch.setattr(child.sys, "argv", ["reader.py", "--arbitrary"])
    assert child.main() == 2


@pytest.mark.parametrize("args", [[], ["--once", "--url", "https://example.test"], ["--help"]])
def test_probe_non_collection_arguments_never_read_sources(args, monkeypatch, capsys):
    def forbidden():
        pytest.fail("source call should not happen")

    monkeypatch.setattr(probe, "configure_safe_logging", lambda: None)
    monkeypatch.setattr(transport, "collect_bounded", forbidden)
    assert probe.main(args) == (0 if args == ["--help"] else 2)
    assert "PRIVATE_SENTINEL" not in capsys.readouterr().out


def test_probe_receipt_is_closed_and_explicitly_not_published(valid_batch, monkeypatch, capsys):
    monkeypatch.setattr(probe, "configure_safe_logging", lambda: None)
    monkeypatch.setattr(transport, "collect_bounded", lambda: valid_batch)
    assert probe.main(["--once"]) == 0
    value = json.loads(capsys.readouterr().out)
    assert set(value) == {
        "status",
        "contract",
        "instrument_id",
        "received_at",
        "evidence_digest",
        "source_documents",
        "published",
    }
    assert value["status"] == "collected" and value["published"] is False
    assert value["source_documents"] == 7 and value["instrument_id"] == "XSHG:600519"


def test_probe_failure_cannot_echo_sdk_or_exception(monkeypatch, capsys):
    def failed():
        raise RuntimeError("PRIVATE_SENTINEL")

    monkeypatch.setattr(probe, "configure_safe_logging", lambda: None)
    monkeypatch.setattr(transport, "collect_bounded", failed)
    assert probe.main(["--once"]) == 1
    assert json.loads(capsys.readouterr().out) == {
        "status": "failed",
        "reason_code": "STOCK_PROFILE_PROBE_UNAVAILABLE",
    }


def test_sdk_and_parser_fields_match():
    from laicai.market.providers.stock_profiles import SDK_FIELDS

    assert child.BASIC_FIELDS == SDK_FIELDS["basic"]
    assert child.INDUSTRY_FIELDS == SDK_FIELDS["industry"]
    assert child.QUOTE_FIELDS == SDK_FIELDS["quote"]
    assert child.PROFIT_FIELDS == SDK_FIELDS["profit"]


def test_exact_sse_requests_match_the_admitted_source_context():
    from laicai.market.stock_profile_v3_contract import SSE_REQUEST_URLS

    assert child.URLS == SSE_REQUEST_URLS


@pytest.mark.parametrize("failed", [False, True])
def test_sse_does_not_hold_sdk_lock_and_sdk_socket_is_closed(failed, monkeypatch):
    events = []
    context = SimpleNamespace(
        apiKey="PRIVATE_SENTINEL",
        default_socket=SimpleNamespace(close=lambda: events.append("close")),
    )

    @contextmanager
    def lock(**kw):
        events.append("lock")
        try:
            yield
        finally:
            events.append("unlock")

    def fetch(url, **kw):
        events.append(url)
        return b"{}"

    def sdk(*_, **kw):
        events.append("sdk")
        assert context.apiKey == "0"
        if failed:
            raise ValueError("STOCK_PROFILE_SDK_UNAVAILABLE")
        return {
            key: {"body": {}, "received_at": NOW}
            for key in ("basic", "quote", "profit", "industry")
        }

    monkeypatch.setattr(child, "_network_lock", lock)
    monkeypatch.setattr(child.socket, "setdefaulttimeout", lambda _: None)
    monkeypatch.setitem(sys.modules, "baostock", SimpleNamespace())
    monkeypatch.setitem(sys.modules, "baostock.common", SimpleNamespace(context=context))
    monkeypatch.setattr(child, "sdk_documents", sdk)
    if failed:
        with pytest.raises(ValueError, match="^STOCK_PROFILE_SDK_UNAVAILABLE$"):
            child.collect_documents(fetch=fetch, clock=lambda: NOW)
    else:
        documents, received = child.collect_documents(fetch=fetch, clock=lambda: NOW)
        assert received == NOW
        assert set(documents) == set(child.URLS) | {"basic", "quote", "profit", "industry"}
        assert all(documents[key]["request_url"] == url for key, url in child.URLS.items())
    assert events == [*child.URLS.values(), "lock", "sdk", "close", "unlock"]


def test_socket_close_failure_exits_inside_source_lock_instead_of_normal_unlock(monkeypatch):
    events = []

    class ExitDouble(BaseException):
        pass

    @contextmanager
    def lock(**_kwargs):
        events.append("lock")
        try:
            yield
        finally:
            events.append("unwind_only_because_os_exit_is_test_double")

    def exit_process(code):
        events.append(("os_exit_while_locked", code))
        raise ExitDouble

    context = SimpleNamespace(default_socket=SimpleNamespace(close=Mock(side_effect=OSError())))
    monkeypatch.setattr(child, "_network_lock", lock)
    monkeypatch.setattr(child.socket, "setdefaulttimeout", Mock())
    monkeypatch.setattr(child.os, "_exit", exit_process)
    monkeypatch.setitem(sys.modules, "baostock", SimpleNamespace())
    monkeypatch.setitem(sys.modules, "baostock.common", SimpleNamespace(context=context))
    monkeypatch.setattr(child, "sdk_documents", lambda *_a, **_kw: {})
    with pytest.raises(ExitDouble):
        child.collect_documents(fetch=lambda *_a, **_kw: b"{}", clock=lambda: NOW)
    assert events == [
        "lock",
        ("os_exit_while_locked", 2),
        "unwind_only_because_os_exit_is_test_double",
    ]


def test_source_lock_busy_has_its_own_closed_diagnostic(monkeypatch):
    @contextmanager
    def lock(**_kwargs):
        raise child.BaoStockTransportError("PRIVATE_SENTINEL")
        yield

    monkeypatch.setattr(child, "_network_lock", lock)
    with pytest.raises(child.SourceCollectionRejected) as caught:
        child.collect_documents(fetch=lambda *_a, **_kw: b"{}", clock=lambda: NOW)
    assert caught.value.exit_code == transport.SOURCE_EXIT_CODES[("lock", "busy")]


def test_source_lock_wait_and_sdk_success_share_child_deadline(monkeypatch):
    clock, events = {"now": 0}, []

    @contextmanager
    def lock(**kwargs):
        assert kwargs["timeout_seconds"] == 5
        clock["now"] = 49
        yield

    def login(**_kwargs):
        clock["now"] = 51
        return SimpleNamespace(error_code="0")

    sdk = SimpleNamespace(
        login=login, query_stock_basic=Mock(side_effect=AssertionError("TOO_LATE"))
    )
    context = SimpleNamespace(default_socket=SimpleNamespace(close=lambda: events.append("closed")))
    monkeypatch.setattr(child, "_network_lock", lock)
    monkeypatch.setattr(child.time, "monotonic", lambda: clock["now"])
    monkeypatch.setattr(child.socket, "setdefaulttimeout", Mock())
    monkeypatch.setitem(sys.modules, "baostock", sdk)
    monkeypatch.setitem(sys.modules, "baostock.common", SimpleNamespace(context=context))
    with pytest.raises(child.SourceCollectionRejected) as caught:
        child.collect_documents(fetch=lambda *_a, **_kw: b"{}", clock=lambda: NOW)
    assert caught.value.exit_code == transport.SOURCE_EXIT_CODES[("runtime", "timeout")]
    sdk.query_stock_basic.assert_not_called()
    assert events == ["closed"]


def test_child_suppresses_source_prints_and_exceptions(monkeypatch, capsys):
    def failed():
        print("PRIVATE_SENTINEL")
        print("PRIVATE_SENTINEL", file=sys.stderr)
        raise RuntimeError("PRIVATE_SENTINEL")

    monkeypatch.setattr(child.sys, "argv", ["reader.py"])
    monkeypatch.setattr(child, "collect_documents", failed)
    assert child.main() == 2
    captured = capsys.readouterr()
    assert captured.out == captured.err == ""


def test_child_success_is_only_a_validated_batch(source_documents, monkeypatch):
    output = io.BytesIO()
    monkeypatch.setattr(
        child, "sys", SimpleNamespace(argv=["reader.py"], stdout=SimpleNamespace(buffer=output))
    )
    monkeypatch.setattr(child, "collect_documents", lambda: (source_documents, NOW))
    assert child.main() == 0
    from laicai.market.stock_profile_v3_contract import StockProfileBatch

    assert StockProfileBatch.model_validate_json(output.getvalue()).instrument_id == "XSHG:600519"


def test_probe_logging_failure_prevents_source_io(monkeypatch, capsys):
    def failed():
        raise RuntimeError("PRIVATE_SENTINEL")

    monkeypatch.setattr(probe, "configure_safe_logging", failed)
    assert probe.main(["--once"]) == 1
    assert json.loads(capsys.readouterr().out) == {
        "status": "failed",
        "reason_code": "STOCK_PROFILE_LOGGING_UNAVAILABLE",
    }


def test_stock_child_uses_the_same_crossprocess_source_lock(tmp_path, monkeypatch):
    from laicai.market.providers import baostock_transport

    code = (
        "from laicai.market.providers._stock_profiles_child import _network_lock;"
        "from laicai.market.providers.baostock_transport import BaoStockTransportError;"
        "import sys\n"
        "try:\n"
        "    with _network_lock(timeout_seconds=0.1): pass\n"
        "except BaoStockTransportError:\n"
        "    sys.exit(23)\n"
    )
    environment = transport._child_environment()
    environment.update(TEMP=str(tmp_path), TMP=str(tmp_path))
    monkeypatch.setattr(
        baostock_transport, "_lock_path", lambda: tmp_path / "laicai-baostock-public.lock"
    )

    def run():
        return subprocess.run(
            [sys.executable, "-I", "-c", code],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=environment,
            timeout=5,
            check=False,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )

    with baostock_transport._network_lock():
        assert run().returncode == 23
    assert run().returncode == 0


@pytest.mark.parametrize(
    "section,key,reason",
    [
        ("quote", "close", "coverage_unverified"),
        ("quote", "pe_ttm", "tax_treatment_varies"),
        ("quote", "pb_mrq", "coverage_unverified"),
        ("quote", "volume", "tax_treatment_varies"),
        ("quote", "turnover", "coverage_unverified"),
        ("financials", "revenue", "tax_treatment_varies"),
        ("financials", "net_profit", "coverage_unverified"),
        ("shares", "reported_total", "coverage_unverified"),
    ],
)
def test_unrelated_unknown_reasons_cannot_cross_metric_boundaries(
    valid_batch, section, key, reason
):
    from laicai.market.stock_profile_v3_contract import StockProfileRejected, admit

    value = valid_batch.model_dump(mode="json")
    value[section][key] = {"value": None, "unknown_reason": reason}
    with pytest.raises(StockProfileRejected):
        admit(value, now=NOW)


def test_first_reviewed_day_cannot_request_previous_unreviewed_year():
    def forbidden(*_, **__):
        pytest.fail("source call should not happen before reviewed completed-day range exists")

    with pytest.raises(ValueError, match="^STOCK_PROFILE_RANGE_NOT_AVAILABLE$"):
        child.collect_documents(fetch=forbidden, clock=lambda: datetime(2026, 1, 1, 6, tzinfo=UTC))


@pytest.mark.parametrize("kind", ["absent", "extra", "relative", "wrong_name", "missing"])
def test_bootstrap_rejects_uncontrolled_dependency_paths(kind, tmp_path, monkeypatch):
    cases = {
        "absent": ["bootstrap.py"],
        "extra": ["bootstrap.py", str(tmp_path), "extra"],
        "relative": ["bootstrap.py", "site-packages"],
        "wrong_name": ["bootstrap.py", str(tmp_path)],
        "missing": ["bootstrap.py", str(tmp_path / "site-packages")],
    }
    monkeypatch.setattr(bootstrap.sys, "argv", cases[kind])
    original = list(sys.path)
    monkeypatch.setattr(bootstrap.sys, "path", original.copy())
    assert bootstrap.main() == 2
    assert sys.path == original


def test_bootstrap_loads_only_selected_environment_then_removes_internal_argument(
    tmp_path, monkeypatch
):
    packages = tmp_path / "site-packages"
    packages.mkdir()
    events = []
    monkeypatch.setattr(bootstrap.sys, "argv", ["bootstrap.py", str(packages)])
    monkeypatch.setattr(bootstrap.sys, "path", sys.path.copy())

    def read():
        events.append("read")
        assert len(sys.argv) == 1
        assert Path(sys.argv[0]).name == "_stock_profiles_child.py"
        return 0

    monkeypatch.setattr(child, "main", read)
    assert bootstrap.main() == 0
    assert events == ["read"]
    assert sys.path[:2] == [str(Path(bootstrap.__file__).resolve().parents[3]), str(packages)]


def test_bootstrap_never_executes_pth_and_pins_this_checkout(tmp_path, monkeypatch):
    import builtins

    packages = tmp_path / "site-packages"
    packages.mkdir()
    (packages / "untrusted.pth").write_text(
        "import builtins; builtins.stock_profile_pth_ran = True\n", encoding="utf-8"
    )
    monkeypatch.delattr(builtins, "stock_profile_pth_ran", raising=False)
    monkeypatch.setattr(bootstrap.sys, "argv", ["bootstrap.py", str(packages)])
    monkeypatch.setattr(bootstrap.sys, "path", sys.path.copy())
    monkeypatch.setattr(child, "main", lambda: 0)
    assert bootstrap.main() == 0
    assert not hasattr(builtins, "stock_profile_pth_ran")
    assert sys.path[0] == str(Path(child.__file__).resolve().parents[3])


def test_bootstrap_hides_dependency_import_error_and_prints(tmp_path, monkeypatch, capsys):
    packages = tmp_path / "site-packages"
    packages.mkdir()
    monkeypatch.setattr(bootstrap.sys, "argv", ["bootstrap.py", str(packages)])
    monkeypatch.setattr(bootstrap.sys, "path", sys.path.copy())
    import builtins

    original = builtins.__import__

    def failed(name, *args, **kwargs):
        if name == "laicai.market.providers._stock_profiles_child":
            print("PRIVATE_SENTINEL")
            raise RuntimeError("PRIVATE_SENTINEL")
        return original(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", failed)
    assert bootstrap.main() == transport.SOURCE_EXIT_CODES[("bootstrap", "import_failed")]
    assert capsys.readouterr().out == ""


def test_base_interpreter_pid_is_the_owned_direct_child_not_a_venv_launcher():
    # Real, network-free OS proof: the process handle we kill must own the
    # interpreter, not a Windows venv launcher waiting on another interpreter.
    with subprocess.Popen(
        [sys._base_executable, "-I", "-S", "-c", "import os; print(os.getpid())"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        env=transport._child_environment(),
        creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
    ) as process:
        try:
            output, _ = process.communicate(timeout=5)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
        assert process.returncode == 0
        assert int(output.strip()) == process.pid
