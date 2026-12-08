"""No source IO: raw SDK doubles, resource mocks and bounded owned OS children."""

import ast
import io
import json
import os
import subprocess
import sys
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from laicai.market import calendars
from laicai.market import stock_daily_review as review
from laicai.market.providers import _stock_daily_bootstrap as bootstrap
from laicai.market.providers import _stock_daily_child as child
from laicai.market.providers import stock_daily_transport as transport

NOW = datetime(2026, 10, 21, 9, 31, tzinfo=UTC)
PRIVATE = "SYNTHETIC_PRIVATE_SDK_MESSAGE"


def documents():
    calendar, rows = [], []
    for offset in range(365):
        day = date(2026, 1, 1) + timedelta(days=offset)
        trading = day.weekday() < 5 and not any(a <= day <= b for a, b in calendars._CLOSURES)
        calendar.append({"calendar_date": day.isoformat(), "is_trading_day": str(int(trading))})
        if trading and review.START_DATE <= day <= NOW.astimezone(child_zone()).date():
            rows.append(
                dict(
                    date=day.isoformat(),
                    code="sh.600519",
                    open="100.01",
                    high="100.01",
                    low="100.01",
                    close="100.01",
                    preclose="100.01",
                    volume="100",
                    amount="10001",
                    adjustflag="3",
                    tradestatus="1",
                )
            )
    return {
        "metadata": {
            "basic": [
                dict(
                    code="sh.600519",
                    code_name="贵州茅台",
                    ipoDate="2001-08-27",
                    outDate="",
                    type="1",
                    status="1",
                )
            ],
            "calendar": calendar,
        },
        "rows": rows,
    }


def child_zone():
    from zoneinfo import ZoneInfo

    return ZoneInfo("Asia/Shanghai")


def encode(value):
    return json.dumps(value, ensure_ascii=True, separators=(",", ":")).encode()


@pytest.fixture(autouse=True)
def no_source_and_reset(monkeypatch):
    monkeypatch.setattr(transport, "_QUARANTINE", None)
    monkeypatch.setattr(
        child.socket, "create_connection", Mock(side_effect=AssertionError("NO_SOURCE"))
    )
    monkeypatch.setattr(child.socket, "setdefaulttimeout", Mock())


@pytest.fixture
def process(monkeypatch):
    captured, events = {}, []

    class Process:
        output = encode(documents())
        exitcode = 0
        first_error = None
        kill_error = False
        cleanup_error = False

        def __init__(self, command, **options):
            self.pid, self.returncode, self.waits = 12345, None, 0
            captured.update(command=command, **options)
            options["stdout"].write(self.output)
            options["stdout"].flush()

        def wait(self, timeout):
            self.waits += 1
            events.append(("wait", timeout))
            if self.waits == 1 and self.first_error is not None:
                raise self.first_error
            if self.cleanup_error:
                raise subprocess.TimeoutExpired("owned-child", timeout)
            self.returncode = self.exitcode if self.returncode is None else self.returncode
            return self.returncode

        def poll(self):
            return self.returncode

        def kill(self):
            events.append(("kill", self.pid))
            if self.kill_error:
                raise OSError(PRIVATE)
            self.returncode = -9

    monkeypatch.setattr(transport.subprocess, "Popen", Process)
    return Process, captured, events


def run_child():
    return transport._run_child(
        review.START_DATE, date(2026, 10, 21), deadline=transport.monotonic() + 45, started_at=NOW
    )


def test_fixed_direct_launch_minimal_environment_and_tempfile_ipc(process, monkeypatch):
    _, captured, events = process
    monkeypatch.setenv("LAICAI_DATABASE_URL", PRIVATE)
    monkeypatch.setenv("HTTPS_PROXY", PRIVATE)
    monkeypatch.setenv("PGPASSWORD", PRIVATE)
    monkeypatch.setenv("PYTHONPATH", PRIVATE)
    assert transport._decode(run_child()) == documents()
    command = captured["command"]
    assert command[:5] == [sys._base_executable, "-I", "-S", "-X", "utf8"]
    assert Path(command[5]).name == "_stock_daily_bootstrap.py"
    assert Path(command[6]).is_absolute() and Path(command[6]).name == "site-packages"
    assert command[7:] == ["2026-01-05", "2026-10-21"]
    assert PRIVATE not in str(command) and PRIVATE not in str(captured["env"])
    assert captured["stdin"] == subprocess.DEVNULL and captured["stderr"] == subprocess.DEVNULL
    assert (
        captured["stdout"].closed and captured["shell"] is False and captured["close_fds"] is True
    )
    assert captured["creationflags"] == (subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    assert len(events) == 1 and 0 < events[0][1] <= 40


@pytest.mark.parametrize(
    "exitcode,code", [(2, "SOURCE_UNAVAILABLE"), (3, "TIMEOUT"), (4, "SOURCE_BUSY")]
)
def test_closed_child_exit_codes(process, exitcode, code):
    process[0].exitcode = exitcode
    with pytest.raises(transport.StockDailyTransportError) as error:
        run_child()
    assert str(error.value) == "STOCK_DAILY_" + code
    assert PRIVATE not in repr(error.value)


@pytest.mark.parametrize("error", [subprocess.TimeoutExpired("owned", 1), KeyboardInterrupt()])
def test_timeout_and_cancellation_reap_the_exact_child_with_finite_reserve(process, error):
    process[0].first_error = error
    expected = (
        transport.StockDailyTransportError
        if isinstance(error, subprocess.TimeoutExpired)
        else KeyboardInterrupt
    )
    with pytest.raises(expected):
        run_child()
    assert [event[0] for event in process[2]] == ["wait", "kill", "wait"]
    assert 0 < process[2][-1][1] <= 5
    assert transport._QUARANTINE is None


def test_unknown_exit_quarantines_and_refuses_any_second_collect(process, monkeypatch):
    process[0].first_error = subprocess.TimeoutExpired("owned", 1)
    process[0].kill_error = process[0].cleanup_error = True
    with pytest.raises(transport.StockDailyTransportError) as first:
        run_child()
    assert first.value.code == "STOCK_DAILY_CLEANUP_UNCONFIRMED"
    assert first.value.child_pid == 12345 and first.value.child_started_at == NOW
    blocked = Mock(side_effect=AssertionError("NO_SECOND_CHILD"))
    monkeypatch.setattr(transport, "_run_child", blocked)
    with pytest.raises(transport.StockDailyTransportError) as repeated:
        transport.collect_bounded()
    assert repeated.value.code == first.value.code
    blocked.assert_not_called()


@pytest.mark.parametrize("size", [0, transport.MAX_OUTPUT_BYTES + 1])
def test_parent_checks_actual_ipc_size_before_accepting_bytes(process, size):
    process[0].output = b"x" * size
    with pytest.raises(transport.StockDailyTransportError, match="^STOCK_DAILY_RESPONSE_INVALID$"):
        run_child()
    assert process[1]["stdout"].closed


def test_expired_work_budget_never_launches_child(monkeypatch):
    popen = Mock(side_effect=AssertionError("NO_WORK_BUDGET"))
    monkeypatch.setattr(transport.subprocess, "Popen", popen)
    with pytest.raises(transport.StockDailyTransportError, match="^STOCK_DAILY_TIMEOUT$"):
        transport._run_child(
            review.START_DATE,
            date(2026, 10, 21),
            deadline=transport.monotonic() + 4,
            started_at=NOW,
        )
    popen.assert_not_called()


def test_process_construction_failure_never_exposes_exception_or_environment(monkeypatch):
    monkeypatch.setattr(transport.subprocess, "Popen", Mock(side_effect=OSError(PRIVATE)))
    with pytest.raises(transport.StockDailyTransportError) as error:
        run_child()
    assert str(error.value) == "STOCK_DAILY_SOURCE_UNAVAILABLE"
    assert PRIVATE not in repr(error.value)


def test_unknown_error_code_is_not_reflected():
    assert str(transport.StockDailyTransportError(PRIVATE)) == "STOCK_DAILY_RESPONSE_INVALID"


def test_no_unbounded_popen_context_or_wait():
    tree = ast.parse(Path(transport.__file__).read_text(encoding="utf-8"))
    waits = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "wait"
    ]
    assert waits and all(any(key.arg == "timeout" for key in call.keywords) for call in waits)
    for node in ast.walk(tree):
        if isinstance(node, ast.With):
            assert all("Popen" not in ast.unparse(item.context_expr) for item in node.items)


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"[]",
        b"null",
        b"{}",
        b"{",
        b"\xff",
        b'{"metadata":{},"metadata":{},"rows":[]}',
        b'{"metadata":{},"rows":NaN}',
        b"x" * (2 * 1024 * 1024 + 1),
    ],
    ids=["empty", "array", "null", "object", "truncated", "encoding", "duplicate", "nan", "cap"],
)
def test_strict_json_and_output_cap(raw):
    with pytest.raises((ValueError, UnicodeError)):
        transport._decode(raw)


@pytest.mark.parametrize("part", ["basic", "calendar", "rows"])
@pytest.mark.parametrize("mutation", ["extra", "number", "too_long", "too_many", "wrong_container"])
def test_all_raw_shapes_are_closed(part, mutation):
    value = documents()
    parent = value if part == "rows" else value["metadata"]
    rows = parent[part]
    field = next(iter(rows[0]))
    if mutation == "extra":
        rows[0]["extra"] = "unknown"
    if mutation == "number":
        rows[0][field] = 1
    if mutation == "too_long":
        rows[0][field] = "x" * 129
    if mutation == "too_many":
        parent[part] = [rows[0]] * (2 if part == "basic" else 367)
    if mutation == "wrong_container":
        parent[part] = {"items": rows}
    with pytest.raises(ValueError):
        transport._decode(encode(value))


def test_parent_uses_its_actual_utc_times_and_revalidates_full_collection(monkeypatch):
    ticks = iter([NOW, NOW + timedelta(seconds=2), NOW + timedelta(seconds=3)])
    monkeypatch.setattr(transport, "utc_now", lambda: next(ticks))
    raw = Mock(return_value=encode(documents()))
    monkeypatch.setattr(transport, "_run_child", raw)
    value = transport.collect_bounded()
    assert set(value) == {
        "contract",
        "instrument_id",
        "source_id",
        "review_hash",
        "started_at",
        "completed_at",
        "request",
        "metadata",
        "rows",
    }
    assert value["started_at"] == NOW.isoformat().replace("+00:00", "Z")
    assert value["completed_at"] == (NOW + timedelta(seconds=2)).isoformat().replace("+00:00", "Z")
    assert value["request"] == {"start_date": "2026-01-05", "end_date": "2026-10-21"}
    assert raw.call_args.args == (review.START_DATE, date(2026, 10, 21))


def test_parent_absolute_deadline_also_covers_reparse_and_admission(monkeypatch):
    moments = iter([0.0, 46.0])
    monkeypatch.setattr(transport, "monotonic", lambda: next(moments))
    monkeypatch.setattr(transport, "utc_now", lambda: NOW)
    monkeypatch.setattr(transport, "_run_child", lambda *_args, **_kwargs: encode(documents()))
    with pytest.raises(transport.StockDailyTransportError, match="^STOCK_DAILY_TIMEOUT$"):
        transport.collect_bounded()


@pytest.mark.parametrize(
    "change",
    [
        "wrong_code",
        "missing_front",
        "missing_middle",
        "reverse",
        "suspended_bad",
        "bad_basic",
        "bad_calendar",
    ],
)
def test_parent_never_trusts_child_as_semantic_authority(monkeypatch, change):
    value = documents()
    if change == "wrong_code":
        value["rows"][0]["code"] = "sh.510300"
    if change == "missing_front":
        value["rows"].pop(0)
    if change == "missing_middle":
        value["rows"].pop(10)
    if change == "reverse":
        value["rows"].reverse()
    if change == "suspended_bad":
        value["rows"][0]["tradestatus"] = "0"
    if change == "bad_basic":
        value["metadata"]["basic"][0]["type"] = "5"
    if change == "bad_calendar":
        value["metadata"]["calendar"].pop()
    monkeypatch.setattr(transport, "utc_now", lambda: NOW)
    monkeypatch.setattr(transport, "_run_child", lambda *_args, **_kwargs: encode(value))
    with pytest.raises(transport.StockDailyTransportError, match="^STOCK_DAILY_RESPONSE_INVALID$"):
        transport.collect_bounded()


@pytest.mark.parametrize(
    "started", [datetime(2027, 1, 1, tzinfo=UTC), datetime(2026, 1, 3, tzinfo=UTC)]
)
def test_unreviewed_request_never_creates_a_child(monkeypatch, started):
    runner = Mock(side_effect=AssertionError("NO_UNREVIEWED_CHILD"))
    monkeypatch.setattr(transport, "utc_now", lambda: started)
    monkeypatch.setattr(transport, "_run_child", runner)
    with pytest.raises(transport.StockDailyTransportError):
        transport.collect_bounded()
    runner.assert_not_called()


class Result:
    def __init__(self, fields, rows):
        self.fields, self.rows, self.error_code, self.index = fields, rows, "0", -1

    def next(self):
        self.index += 1
        return self.index < len(self.rows)

    def get_row_data(self):
        return self.rows[self.index]


def sdk_double(events):
    payload = documents()

    def result(fields, rows):
        return Result(fields, [[row[key] for key in fields] for row in rows])

    def call(name, fields, rows, *args, **kwargs):
        assert events[0] == "locked" and "unlocked" not in events
        events.append((name, args, kwargs))
        return result(fields, rows)

    return SimpleNamespace(
        login=lambda **kw: events.append(("login", kw)) or SimpleNamespace(error_code="0"),
        query_stock_basic=lambda **kw: call(
            "basic", child.BASIC_FIELDS, payload["metadata"]["basic"], **kw
        ),
        query_trade_dates=lambda **kw: call(
            "calendar", child.CALENDAR_FIELDS, payload["metadata"]["calendar"], **kw
        ),
        query_history_k_data_plus=lambda *args, **kw: call(
            "bars", child.BAR_FIELDS, payload["rows"], *args, **kw
        ),
    )


def test_sdk_calls_hold_shared_lock_and_close_socket_before_unlock(monkeypatch):
    events = []

    @contextmanager
    def lock(*, timeout_seconds):
        assert 0 < timeout_seconds <= 5
        events.append("locked")
        try:
            yield
        finally:
            events.append("unlocked")

    monkeypatch.setattr(child, "_network_lock", lock)
    socket = SimpleNamespace(close=lambda: events.append("socket_closed"))
    result = child.collect_locked(
        sdk_double(events),
        SimpleNamespace(default_socket=socket),
        review.START_DATE,
        date(2026, 10, 21),
        deadline=child.time.monotonic() + 40,
    )
    assert result == documents()
    assert events[-2:] == ["socket_closed", "unlocked"]
    queries = {value[0]: value for value in events if type(value) is tuple}
    assert queries["basic"][2] == {"code": "sh.600519"}
    assert queries["calendar"][2] == {"start_date": "2026-01-01", "end_date": "2026-12-31"}
    assert queries["bars"][1] == ("sh.600519", ",".join(review.BAR_FIELDS))
    assert queries["bars"][2] == {
        "start_date": "2026-01-05",
        "end_date": "2026-10-21",
        "frequency": "d",
        "adjustflag": "3",
    }


def test_lock_wait_consumes_the_same_absolute_child_work_budget(monkeypatch):
    at = {"now": 0.0}
    events = []

    @contextmanager
    def lock(*, timeout_seconds):
        assert timeout_seconds == 5
        at["now"] = 39.9
        events.append("locked")
        try:
            yield
        finally:
            events.append("unlocked")

    monkeypatch.setattr(child, "_network_lock", lock)
    monkeypatch.setattr(child.time, "monotonic", lambda: at["now"])

    def login(**_kwargs):
        at["now"] = 40.1
        return SimpleNamespace(error_code="0")

    sdk = SimpleNamespace(
        login=login, query_stock_basic=Mock(side_effect=AssertionError("PAST_DEADLINE"))
    )
    context = SimpleNamespace(default_socket=SimpleNamespace(close=lambda: events.append("closed")))
    with pytest.raises(child.ChildRejected, match="^TIMEOUT$"):
        child.collect_locked(sdk, context, review.START_DATE, date(2026, 10, 21), deadline=40)
    assert events == ["locked", "closed", "unlocked"]
    sdk.query_stock_basic.assert_not_called()


def test_shared_lock_busy_is_distinct_from_network_failure(monkeypatch):
    @contextmanager
    def lock(**_kwargs):
        raise child.BaoStockTransportError("BAOSTOCK_CONNECTION_BUSY")
        yield

    monkeypatch.setattr(child, "_network_lock", lock)
    with pytest.raises(child.ChildRejected, match="^BUSY$"):
        child.collect_locked(
            None, None, review.START_DATE, date(2026, 10, 21), deadline=child.time.monotonic() + 40
        )


def test_failed_socket_close_uses_process_exit_not_normal_unlock(monkeypatch):
    events = []

    @contextmanager
    def lock(**_kwargs):
        events.append("locked")
        try:
            yield
        finally:
            events.append("unwound_only_because_exit_is_a_test_double")

    class ExitDouble(BaseException):
        pass

    def exit_process(code):
        events.append(("os_exit", code))
        raise ExitDouble

    monkeypatch.setattr(child, "_network_lock", lock)
    monkeypatch.setattr(child.os, "_exit", exit_process)
    socket = SimpleNamespace(close=Mock(side_effect=OSError(PRIVATE)))
    with pytest.raises(ExitDouble):
        child.collect_locked(
            sdk_double(events),
            SimpleNamespace(default_socket=socket),
            review.START_DATE,
            date(2026, 10, 21),
            deadline=child.time.monotonic() + 40,
        )
    assert events[-2] == ("os_exit", 2)


@pytest.mark.parametrize(
    "failure", ["error_code", "wrong_fields", "row_error", "bad_row", "bad_cell", "too_many"]
)
def test_child_sdk_results_are_bounded_and_never_fix_bad_rows(failure):
    result = Result(child.CALENDAR_FIELDS, [["2026-01-01", "0"]])
    if failure == "error_code":
        result.error_code = "SOURCE_FAILED"
    if failure == "wrong_fields":
        result.fields = ("code",)
    if failure == "row_error":
        result.next = lambda: setattr(result, "error_code", "FAILED") or True
    if failure == "bad_row":
        result.rows = [("2026-01-01", "0")]
    if failure == "bad_cell":
        result.rows = [["2026-01-01", 0]]
    if failure == "too_many":
        result.rows *= 2
    with pytest.raises(child.ChildRejected, match="^RESPONSE_INVALID$"):
        child.read_rows(result, child.CALENDAR_FIELDS, 1, deadline=child.time.monotonic() + 40)


@pytest.mark.parametrize("code,expected", [("BUSY", 4), ("TIMEOUT", 3), ("RESPONSE_INVALID", 2)])
def test_main_translates_only_closed_child_codes_and_cancels_watchdog(monkeypatch, code, expected):
    timer = SimpleNamespace(start=Mock(), cancel=Mock(), daemon=False)
    monkeypatch.setattr(child.threading, "Timer", Mock(return_value=timer))
    monkeypatch.setattr(child.sys, "argv", ["child", "2026-01-05", "2026-10-21"])
    context = SimpleNamespace(apiKey="initial")
    monkeypatch.setitem(sys.modules, "baostock", SimpleNamespace())
    monkeypatch.setitem(sys.modules, "baostock.common", SimpleNamespace(context=context))
    monkeypatch.setattr(child, "collect_locked", Mock(side_effect=child.ChildRejected(code)))
    assert child.main() == expected
    assert context.apiKey == "0" and timer.daemon is True
    timer.start.assert_called_once()
    timer.cancel.assert_called_once()


def test_main_flush_stays_inside_deadline_and_watchdog(monkeypatch):
    events = []
    timer = SimpleNamespace(
        start=Mock(), cancel=lambda: events.append("timer_cancelled"), daemon=False
    )
    monkeypatch.setattr(child.threading, "Timer", Mock(return_value=timer))
    monkeypatch.setattr(child.sys, "argv", ["child", "2026-01-05", "2026-10-21"])
    monkeypatch.setitem(sys.modules, "baostock", SimpleNamespace())
    monkeypatch.setitem(sys.modules, "baostock.common", SimpleNamespace(context=SimpleNamespace()))
    monkeypatch.setattr(child, "collect_locked", lambda *_args, **_kw: documents())

    class Output(io.BytesIO):
        def flush(self):
            events.append("flush")

    output = Output()
    monkeypatch.setattr(child.sys, "stdout", SimpleNamespace(buffer=output))
    monkeypatch.setattr(child, "remaining", lambda _deadline: events.append("deadline_checked"))
    assert child.main() == 0
    assert json.loads(output.getvalue()) == documents()
    assert events[-3:] == ["flush", "deadline_checked", "timer_cancelled"]


@pytest.mark.parametrize(
    "args",
    [
        [],
        ["sh.510300"],
        ["2026-01-06", "2026-10-21"],
        ["2026-01-05", "2027-01-01"],
        ["2026-1-5", "2026-10-21"],
        ["2026-01-05", "2026-10-21", "sh.600519"],
    ],
)
def test_child_has_no_arbitrary_symbol_or_url_entry(monkeypatch, args):
    monkeypatch.setattr(child.sys, "argv", ["child", *args])
    assert child.main() == 2


def test_duplicate_constants_do_not_change_the_fixed_query():
    assert child.BAR_FIELDS == review.BAR_FIELDS == transport.BAR_FIELDS
    assert child.CODE == review.SOURCE_CODE == "sh.600519"
    assert child.MAX_OUTPUT_BYTES == transport.MAX_OUTPUT_BYTES == 2 * 1024 * 1024


def test_bootstrap_has_fixed_entry_and_does_not_execute_pth():
    tree = Path(bootstrap.__file__).read_text(encoding="utf-8")
    assert "from laicai.market.providers._stock_daily_child import main" in tree
    assert "site.addsitedir" not in tree and "import site" not in tree
    assert 'packages.name != "site-packages"' in tree


def test_actual_owned_os_timeout_kills_and_reaps_without_network(monkeypatch, tmp_path):
    fake = tmp_path / "sleep.py"
    fake.write_text("import time\ntime.sleep(30)\n", encoding="utf-8")
    popen = subprocess.Popen
    created = []

    def launch(_command, **options):
        value = popen([sys._base_executable, "-I", "-S", "-X", "utf8", str(fake)], **options)
        created.append(value)
        return value

    monkeypatch.setattr(transport.subprocess, "Popen", launch)
    monkeypatch.setattr(transport, "CLEANUP_SECONDS", 0.5)
    with pytest.raises(transport.StockDailyTransportError, match="^STOCK_DAILY_TIMEOUT$"):
        transport._run_child(
            review.START_DATE,
            date(2026, 10, 21),
            deadline=transport.monotonic() + 0.65,
            started_at=NOW,
        )
    assert len(created) == 1 and created[0].poll() is not None
    assert transport._QUARANTINE is None


def test_actual_owned_os_unknown_kill_retains_handle_and_refuses_second_launch(
    monkeypatch, tmp_path
):
    fake = tmp_path / "unknown.py"
    fake.write_text("import time\ntime.sleep(30)\n", encoding="utf-8")
    popen = subprocess.Popen
    created = []

    def launch(_command, **options):
        actual = popen([sys._base_executable, "-I", "-S", "-X", "utf8", str(fake)], **options)
        created.append(actual)

        class Unknown:
            pid = actual.pid

            @property
            def returncode(self):
                return actual.returncode

            def poll(self):
                return actual.poll()

            def wait(self, timeout):
                return actual.wait(timeout=timeout)

            def kill(self):
                raise OSError(PRIVATE)

        return Unknown()

    monkeypatch.setattr(transport.subprocess, "Popen", launch)
    monkeypatch.setattr(transport, "CLEANUP_SECONDS", 0.05)
    try:
        with pytest.raises(transport.StockDailyTransportError) as error:
            transport._run_child(
                review.START_DATE,
                date(2026, 10, 21),
                deadline=transport.monotonic() + 0.15,
                started_at=NOW,
            )
        assert error.value.code == "STOCK_DAILY_CLEANUP_UNCONFIRMED"
        assert error.value.child_pid == created[0].pid and created[0].poll() is None
        with pytest.raises(
            transport.StockDailyTransportError, match="^STOCK_DAILY_CLEANUP_UNCONFIRMED$"
        ):
            transport.collect_bounded()
        assert len(created) == 1
    finally:
        for actual in created:
            actual.kill()
            actual.wait(timeout=5)
