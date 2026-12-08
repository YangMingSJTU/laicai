"""No live calls: exercise bounded child processes, locks and a fake SDK."""

import json
import subprocess
import sys
import sysconfig
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

from laicai.market.providers import _baostock_bootstrap as bootstrap
from laicai.market.providers import _baostock_child as child
from laicai.market.providers import baostock_transport as transport

START, END = date(2026, 1, 1), date(2026, 12, 31)


@pytest.fixture
def process(monkeypatch):
    events = []
    captured = {}

    class Process:
        output = b'{"rows":[]}'
        exitcode = 0
        timeout = False
        interrupt = False

        def __init__(self, command, **options):
            captured.update(command=command, **options)
            options["stdout"].write(self.output)
            options["stdout"].flush()
            self.returncode = None

        @property
        def stdout(self):
            raise AssertionError("PIPE_READER_FORBIDDEN")

        def __enter__(self):
            events.append("child_enter")
            return self

        def __exit__(self, *_):
            events.append("child_exit")

        def wait(self, timeout=None):
            events.append("wait")
            if self.timeout and self.returncode is None:
                raise subprocess.TimeoutExpired("SECRET", 0)
            if self.interrupt and self.returncode is None:
                raise KeyboardInterrupt
            if self.returncode is None:
                self.returncode = self.exitcode
            return self.returncode

        def poll(self):
            return self.returncode

        def kill(self):
            events.append("kill")
            self.returncode = -9

    @contextmanager
    def lock():
        events.append("lock")
        try:
            yield
        finally:
            events.append("unlock")

    monkeypatch.setattr(transport.subprocess, "Popen", Process)
    monkeypatch.setattr(transport, "_network_lock", lock)
    return SimpleNamespace(cls=Process, captured=captured, events=events)


def test_child_isolated_hidden_and_does_not_inherit_credentials(process, monkeypatch):
    monkeypatch.setenv("LAICAI_DATABASE_URL", "SECRET_DB")
    monkeypatch.setenv("BAOSTOCK_API_KEY", "SECRET_KEY")
    monkeypatch.setenv("OPENAI_API_KEY", "SECRET_OPENAI")
    monkeypatch.setenv("PYTHONPATH", "UNTRUSTED_IMPORT")
    monkeypatch.setenv("HTTPS_PROXY", "SECRET_PROXY")
    assert transport.fetch_rows(START, END) == []
    options = process.captured
    assert options["command"][:5] == [sys._base_executable, "-I", "-S", "-X", "utf8"]
    assert Path(options["command"][5]).is_absolute()
    assert Path(options["command"][5]).name == "_baostock_bootstrap.py"
    assert Path(options["command"][6]) == Path(sysconfig.get_path("purelib")).resolve()
    assert options["command"][7:] == ["bars", "2026-01-01", "2026-12-31"]
    assert not any("SECRET" in value or "UNTRUSTED" in value for value in options["env"].values())
    assert {key.lower() for key in options["env"]} <= transport._ENV_KEYS
    assert options["stdin"] == options["stderr"] == subprocess.DEVNULL
    assert options["stdout"] is not subprocess.PIPE and options["stdout"].closed
    assert options["creationflags"] == (
        subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    )
    assert process.events[0] == "lock" and process.events[-1] == "unlock"


def test_timeout_kills_and_reaps_child_before_releasing_source_lock(process):
    process.cls.timeout = True
    with pytest.raises(transport.BaoStockTransportError, match="^BAOSTOCK_TIMEOUT$") as error:
        transport.fetch_rows(START, END, timeout_seconds=0.01)
    assert "SECRET" not in str(error.value)
    kill = process.events.index("kill")
    assert process.events.index("wait", kill) < process.events.index("unlock")
    assert process.captured["stdout"].closed


def test_cancellation_kills_and_reaps_the_owned_child_without_reading_a_pipe(process):
    process.cls.interrupt = True
    with pytest.raises(KeyboardInterrupt):
        transport.fetch_rows(START, END)
    kill = process.events.index("kill")
    assert process.events.index("wait", kill) < process.events.index("unlock")
    assert process.captured["stdout"].closed


@pytest.mark.parametrize("output", [b"SECRET", b"null", b"[]", b'{"secret":"PRIVATE"}'])
def test_malformed_or_unexpected_child_output_is_sanitized(process, output):
    process.cls.output = output
    with pytest.raises(transport.BaoStockTransportError, match="^BAOSTOCK_RESPONSE_INVALID$"):
        transport.fetch_rows(START, END)


def test_excess_finished_child_output_rejects_and_closes_private_ipc(process, monkeypatch):
    monkeypatch.setattr(transport, "MAX_OUTPUT_BYTES", 64)
    process.cls.output = b"SECRET" * 100
    with pytest.raises(transport.BaoStockTransportError, match="^BAOSTOCK_RESPONSE_INVALID$"):
        transport.fetch_rows(START, END)
    assert process.captured["stdout"].closed
    assert "kill" not in process.events


@pytest.mark.parametrize("extra", [0, 1])
def test_exact_output_budget_and_overrun_are_checked_before_any_parent_read(
    process, monkeypatch, extra
):
    monkeypatch.setattr(transport, "MAX_OUTPUT_BYTES", 64)
    reads = []
    temporary_file = transport.tempfile.TemporaryFile

    class Output:
        def __init__(self):
            self.file = temporary_file(mode="w+b")

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return self.file.__exit__(*args)

        def __getattr__(self, name):
            return getattr(self.file, name)

        def read(self, maximum):
            reads.append(maximum)
            return self.file.read(maximum)

    monkeypatch.setattr(transport.tempfile, "TemporaryFile", lambda **_options: Output())
    process.cls.output = b'{"rows":[]}' + b" " * (64 - len(b'{"rows":[]}') + extra)
    if extra:
        with pytest.raises(transport.BaoStockTransportError, match="^BAOSTOCK_RESPONSE_INVALID$"):
            transport.fetch_rows(START, END)
        assert reads == []
    else:
        assert transport.fetch_rows(START, END) == []
        assert reads == [65]
    assert process.captured["stdout"].closed


def test_popen_failure_closes_private_ipc_and_releases_lock_without_source_details(
    process, monkeypatch
):
    captured = {}

    def rejected(*_args, **kwargs):
        captured.update(kwargs)
        raise OSError("SECRET PRIVATE SOURCE DETAIL")

    monkeypatch.setattr(transport.subprocess, "Popen", rejected)
    with pytest.raises(transport.BaoStockTransportError, match="^BAOSTOCK_UNAVAILABLE$"):
        transport.fetch_rows(START, END)
    assert captured["stdout"].closed and process.events == ["lock", "unlock"]


def test_failed_child_never_exposes_source_message(process):
    process.cls.exitcode, process.cls.output = 2, b"SECRET SERVER MESSAGE"
    with pytest.raises(transport.BaoStockTransportError, match="^BAOSTOCK_UNAVAILABLE$"):
        transport.fetch_rows(START, END)


def test_metadata_has_only_two_fixed_collections(process):
    process.cls.output = b'{"basic":[],"calendar":[]}'
    assert transport.fetch_metadata(START, END) == {"basic": [], "calendar": []}
    assert process.captured["command"][7] == "metadata"


@pytest.mark.parametrize("ensure_ascii", [False, True])
def test_chinese_security_name_survives_child_protocol(process, ensure_ascii):
    basic = dict(
        zip(
            transport.BASIC_FIELDS,
            [
                "sh.510300",
                "华泰柏瑞沪深300ETF",
                "2012-05-28",
                "",
                "5",
                "1",
            ],
            strict=True,
        )
    )
    process.cls.output = json.dumps(
        {"basic": [basic], "calendar": []}, ensure_ascii=ensure_ascii
    ).encode("utf-8")
    assert transport.fetch_metadata(START, END)["basic"] == [basic]


@pytest.mark.parametrize(
    "payload",
    [
        {"rows": [{}]},
        {"rows": "not-rows"},
        {"rows": [{name: 1 for name in transport.BAR_FIELDS}]},
        {"rows": [{name: "a" * 129 for name in transport.BAR_FIELDS}]},
    ],
)
def test_response_shape_string_types_and_sizes_are_checked(process, payload):
    process.cls.output = json.dumps(payload).encode()
    with pytest.raises(transport.BaoStockTransportError, match="^BAOSTOCK_RESPONSE_INVALID$"):
        transport.fetch_rows(START, END)


@pytest.mark.parametrize(
    "call",
    [
        lambda: transport.fetch_rows(END, START),
        lambda: transport.fetch_rows("2026-01-01", END),
        lambda: transport.fetch_rows(START, END, timeout_seconds=61),
        lambda: transport.fetch_metadata(date(2026, 1, 2), END),
        lambda: transport.fetch_metadata(START, date(2027, 12, 31)),
    ],
)
def test_bad_request_never_launches_child(process, call):
    with pytest.raises(ValueError, match="^BAOSTOCK_REQUEST_INVALID$"):
        call()
    assert process.events == []


class Result:
    def __init__(self, fields, rows, *, error_code="0", trailing_error=False):
        self.fields = list(fields)
        self.rows = iter(rows)
        self.error_code = error_code
        self.trailing_error = trailing_error

    def next(self):
        self.current = next(self.rows, None)
        if self.current is None and self.trailing_error:
            self.error_code = "SECRET ERROR"
        return self.current is not None

    def get_row_data(self):
        return self.current


def test_child_and_parent_protocol_fields_match():
    assert child.BAR_FIELDS == transport.BAR_FIELDS
    assert child.BASIC_FIELDS == transport.BASIC_FIELDS
    assert child.CALENDAR_FIELDS == transport.CALENDAR_FIELDS
    assert child.MAX_OUTPUT_BYTES == transport.MAX_OUTPUT_BYTES


def test_sdk_calls_are_fixed_anonymous_unadjusted_and_sequential():
    calls = []

    class SDK:
        def login(self, **kwargs):
            calls.append(("login", kwargs))
            return SimpleNamespace(error_code="0")

        def query_stock_basic(self, **kwargs):
            calls.append(("basic", kwargs))
            return Result(child.BASIC_FIELDS, [["sh.510300", "test", "", "", "5", "1"]])

        def query_trade_dates(self, **kwargs):
            calls.append(("calendar", kwargs))
            return Result(child.CALENDAR_FIELDS, [["2026-01-01", "0"]])

        def query_history_k_data_plus(self, *args, **kwargs):
            calls.append(("bars", args, kwargs))
            return Result(child.BAR_FIELDS, [])

    sdk = SDK()
    metadata = child.collect(sdk, "metadata", START, END)
    assert list(metadata) == ["basic", "calendar"]
    assert [item[0] for item in calls] == ["login", "basic", "calendar"]
    assert calls[0][1] == {"user_id": "anonymous", "password": "123456"}
    assert calls[1][1] == {"code": "sh.510300"}
    calls.clear()
    assert child.collect(sdk, "bars", START, END) == {"rows": []}
    assert calls[1][1] == ("sh.510300", ",".join(child.BAR_FIELDS))
    assert calls[1][2] == {
        "start_date": "2026-01-01",
        "end_date": "2026-12-31",
        "frequency": "d",
        "adjustflag": "3",
    }


@pytest.mark.parametrize(
    "result,maximum",
    [
        (Result(child.BAR_FIELDS, [], error_code="SECRET"), 1),
        (Result(("unexpected",), []), 1),
        (Result(child.BAR_FIELDS, [["1"]]), 1),
        (Result(child.BAR_FIELDS, [[1] * 9]), 1),
        (Result(child.BAR_FIELDS, [["1"] * 9] * 2), 1),
        (Result(child.BAR_FIELDS, [], trailing_error=True), 1),
    ],
)
def test_sdk_error_bad_fields_or_page_overflow_never_looks_successful(result, maximum):
    with pytest.raises(ValueError, match="^source failed$"):
        child.read_rows(result, child.BAR_FIELDS, maximum)


def test_source_lock_is_cross_process_and_can_be_reused(tmp_path, monkeypatch):
    lock_path = tmp_path / "source.lock"
    monkeypatch.setattr(transport, "_lock_path", lambda: lock_path)
    code = (
        "import importlib.util,pathlib;"
        f"s=importlib.util.spec_from_file_location('transport',{str(Path(transport.__file__))!r});"
        "m=importlib.util.module_from_spec(s);s.loader.exec_module(m);"
        f"m._lock_path=lambda:pathlib.Path({str(lock_path)!r});"
        "\ntry:\n with m._network_lock(0.15): print('acquired')"
        "\nexcept m.BaoStockTransportError as error: print(str(error))"
    )
    options = dict(
        capture_output=True,
        text=True,
        timeout=5,
        env=transport._child_environment(),
        creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
    )
    with transport._network_lock():
        blocked = subprocess.run([sys.executable, "-I", "-c", code], **options)
    assert blocked.returncode == 0 and blocked.stdout.strip() == "BAOSTOCK_CONNECTION_BUSY"
    available = subprocess.run([sys.executable, "-I", "-c", code], **options)
    assert available.returncode == 0 and available.stdout.strip() == "acquired"


@pytest.mark.parametrize("kind", ["absent", "extra", "relative", "wrong_name", "missing"])
def test_bootstrap_rejects_uncontrolled_dependency_paths_before_import(kind, tmp_path, monkeypatch):
    arguments = ["bars", "2026-01-01", "2026-12-31"]
    cases = {
        "absent": ["bootstrap.py"],
        "extra": ["bootstrap.py", str(tmp_path), *arguments, "extra"],
        "relative": ["bootstrap.py", "site-packages", *arguments],
        "wrong_name": ["bootstrap.py", str(tmp_path), *arguments],
        "missing": ["bootstrap.py", str(tmp_path / "site-packages"), *arguments],
    }
    monkeypatch.setattr(bootstrap.sys, "argv", cases[kind])
    monkeypatch.setattr(bootstrap.site, "addsitedir", lambda _path: pytest.fail("MUST_NOT_IMPORT"))
    assert bootstrap.main() == 2


@pytest.mark.parametrize("operation", ["bars", "metadata"])
def test_bootstrap_loads_only_selected_environment_and_preserves_child_arguments(
    operation, tmp_path, monkeypatch
):
    packages = tmp_path / "site-packages"
    packages.mkdir()
    arguments = [operation, "2026-01-01", "2026-12-31"]
    events = []
    monkeypatch.setattr(bootstrap.sys, "argv", ["bootstrap.py", str(packages), *arguments])
    monkeypatch.setattr(bootstrap.site, "addsitedir", lambda path: events.append(path))

    def read():
        assert Path(sys.argv[0]).name == "_baostock_child.py"
        assert sys.argv[1:] == arguments
        events.append("read")
        return 0

    monkeypatch.setattr(child, "main", read)
    assert bootstrap.main() == 0 and events == [str(packages), "read"]


@pytest.mark.parametrize("failure", [RuntimeError, SystemExit])
def test_bootstrap_suppresses_dependency_error_output(failure, tmp_path, monkeypatch, capsys):
    packages = tmp_path / "site-packages"
    packages.mkdir()
    monkeypatch.setattr(
        bootstrap.sys,
        "argv",
        ["bootstrap.py", str(packages), "bars", "2026-01-01", "2026-12-31"],
    )

    def rejected(_path):
        print("PRIVATE_BOOTSTRAP_DETAIL")
        print("PRIVATE_BOOTSTRAP_DETAIL", file=sys.stderr)
        raise failure("PRIVATE_BOOTSTRAP_DETAIL")

    monkeypatch.setattr(bootstrap.site, "addsitedir", rejected)
    assert bootstrap.main() == 2
    captured = capsys.readouterr()
    assert captured.out == captured.err == ""


@pytest.mark.parametrize("mode", ["bars", "metadata", "failure", "timeout"])
def test_real_direct_child_uses_actual_parent_purelib_without_network_or_launcher(
    mode, tmp_path, monkeypatch
):
    """Run the real transport/bootstrap/child with an in-child SDK double only.

    The normal parent interpreter supplies its real purelib, not PYTHONPATH or
    a made-up dependency tree. The wrapper injects no network/database clients;
    it changes only the SDK object used inside the disposable owned process.
    """
    ready = tmp_path / "owned-child.json"
    wrapper = tmp_path / "sdk-double.py"
    wrapper.write_text(
        f"""import json, os, runpy, socket, sys, time, types
from pathlib import Path
packages = sys.argv[1]
def forbidden(*args, **kwargs):
    raise AssertionError('NETWORK_FORBIDDEN')
socket.socket = forbidden
context = types.ModuleType('baostock.common.context')
common = types.ModuleType('baostock.common')
common.context = context
sdk = types.ModuleType('baostock')
sdk.__path__ = []
def login(**kwargs):
    assert kwargs == dict(user_id='anonymous', password='123456')
    assert context.apiKey == '0'
    Path({str(ready)!r}).write_text(json.dumps(dict(
        pid=os.getpid(),
        purelib_loaded=str(Path(packages).resolve()) in sys.path,
        secret_inherited=any(name in os.environ for name in (
            'LAICAI_DATABASE_URL', 'BAOSTOCK_API_KEY', 'PYTHONPATH', 'HTTPS_PROXY'
        )),
    )), encoding='utf-8')
    if {mode!r} == 'timeout':
        time.sleep(30)
    if {mode!r} == 'failure':
        print('PRIVATE_SDK_DOUBLE_DETAIL')
        raise RuntimeError('PRIVATE_SDK_DOUBLE_DETAIL')
    return types.SimpleNamespace(error_code='0')
def result(fields):
    return types.SimpleNamespace(error_code='0', fields=fields, next=lambda: False)
sdk.login = login
sdk.query_history_k_data_plus = lambda *a, **kw: result({transport.BAR_FIELDS!r})
sdk.query_stock_basic = lambda **kw: result({transport.BASIC_FIELDS!r})
sdk.query_trade_dates = lambda **kw: result({transport.CALENDAR_FIELDS!r})
sys.modules.update({{'baostock': sdk, 'baostock.common': common}})
runpy.run_path({str(Path(bootstrap.__file__).resolve())!r}, run_name='__main__')
""",
        encoding="utf-8",
    )
    captured = {}
    popen = transport.subprocess.Popen

    def start(command, **options):
        captured["command"] = command[:]
        command = command[:]
        command[5] = str(wrapper)
        process = popen(command, **options)
        captured["process"] = process
        captured["output"] = options["stdout"]
        return process

    for name in ("LAICAI_DATABASE_URL", "BAOSTOCK_API_KEY", "PYTHONPATH", "HTTPS_PROXY"):
        monkeypatch.setenv(name, "PRIVATE_PARENT_DETAIL")
    monkeypatch.setattr(transport.subprocess, "Popen", start)
    monkeypatch.setattr(transport, "_lock_path", lambda: tmp_path / "source.lock")
    operation = "metadata" if mode == "metadata" else "bars"
    if mode in {"failure", "timeout"}:
        expected = "BAOSTOCK_TIMEOUT" if mode == "timeout" else "BAOSTOCK_UNAVAILABLE"
        with pytest.raises(transport.BaoStockTransportError, match=f"^{expected}$"):
            transport._run_child(operation, START, END, 3 if mode == "timeout" else 5)
    else:
        expected = {"basic": [], "calendar": []} if mode == "metadata" else {"rows": []}
        assert transport._run_child(operation, START, END, 5) == expected
    proof = json.loads(ready.read_text(encoding="utf-8"))
    assert proof == {
        "pid": captured["process"].pid,
        "purelib_loaded": True,
        "secret_inherited": False,
    }
    assert captured["process"].poll() is not None and captured["output"].closed
    assert captured["command"][:5] == [sys._base_executable, "-I", "-S", "-X", "utf8"]
    assert captured["command"][6] == str(Path(sysconfig.get_path("purelib")).resolve())
    # The same parent lock is usable after success, source rejection or timeout.
    with transport._network_lock(timeout_seconds=0.1):
        pass
