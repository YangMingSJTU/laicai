"""Mocked SDK processes only; no network, database or real-source positive."""

import json
import subprocess
import sys
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from laicai.market import calendar_receipt_contract as contract
from laicai.market.providers import baostock_transport as transport

START, END = date(2026, 1, 1), date(2026, 12, 31)


def raw_metadata():
    value = {
        "basic": [
            {
                "code": "sh.510300",
                "code_name": "仅测试",
                "ipoDate": "2012-05-28",
                "outDate": "",
                "type": "5",
                "status": "1",
            }
        ],
        "calendar": [
            {"calendar_date": (START + timedelta(days=i)).isoformat(), "is_trading_day": "0"}
            for i in range(365)
        ],
    }
    return json.dumps(value, ensure_ascii=False, indent=1).encode("utf-8")


@pytest.fixture
def source(monkeypatch):
    events, captured = [], {}
    started = datetime(2026, 10, 10, 8, 0, tzinfo=UTC)
    options = SimpleNamespace(
        raw=raw_metadata(),
        exit_code=0,
        wait_error=None,
        context_error=None,
        kill_error=None,
        clocks=[started, started + timedelta(seconds=1)],
    )
    actual_temporary = transport.tempfile.TemporaryFile

    class Output:
        def __init__(self):
            self.file = actual_temporary(mode="w+b")

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return self.file.__exit__(*args)

        def __getattr__(self, name):
            return getattr(self.file, name)

        def read(self, maximum):
            events.append("read")
            return self.file.read(maximum)

    class Process:
        def __init__(self, argv, **kwargs):
            events.append("popen")
            captured.update(argv=argv, **kwargs)
            kwargs["stdout"].write(options.raw)
            kwargs["stdout"].flush()
            self.returncode = None

        def __enter__(self):
            events.append("child-enter")
            return self

        def __exit__(self, *args):
            events.append("child-exit")
            if options.context_error is not None:
                raise options.context_error

        def wait(self, timeout=None):
            events.append("wait")
            if self.returncode is None:
                if options.wait_error is not None:
                    raise options.wait_error
                self.returncode = options.exit_code
            return self.returncode

        def poll(self):
            return self.returncode

        def kill(self):
            events.append("kill")
            if options.kill_error is not None:
                raise options.kill_error
            self.returncode = -9

    @contextmanager
    def lock():
        events.append("lock")
        try:
            yield
        finally:
            events.append("unlock")

    def clock():
        events.append("clock")
        return options.clocks.pop(0)

    monkeypatch.setattr(transport, "_network_lock", lock)
    monkeypatch.setattr(transport.tempfile, "TemporaryFile", lambda **_kwargs: Output())
    monkeypatch.setattr(transport.subprocess, "Popen", Process)
    monkeypatch.setattr(transport, "utc_now", clock)
    return SimpleNamespace(options=options, events=events, captured=captured)


def test_actual_parent_clock_boundaries_keep_original_bytes_before_parsing(source, monkeypatch):
    original = contract.admit_capture

    def admit(value):
        source.events.append("parse")
        return original(value)

    monkeypatch.setattr(contract, "admit_capture", admit)
    value = transport.fetch_metadata_capture(START, END)
    assert value.stdout == source.options.raw
    assert value.received_at - value.request_started_at == timedelta(seconds=1)
    assert source.events == [
        "lock",
        "clock",
        "popen",
        "child-enter",
        "wait",
        "read",
        "clock",
        "child-exit",
        "unlock",
        "parse",
    ]
    assert source.captured["stdout"].closed
    assert source.captured["argv"][-3:] == ["metadata", "2026-01-01", "2026-12-31"]


@pytest.mark.parametrize(
    "clock",
    [
        None,
        datetime(2026, 1, 1),
        True,
        datetime(2026, 1, 1, tzinfo=UTC).astimezone(timezone(timedelta(hours=8))),
    ],
)
def test_invalid_start_clock_rejects_after_lock_before_any_child(source, clock):
    source.options.clocks[0] = clock
    with pytest.raises(transport.BaoStockTransportError, match="^BAOSTOCK_RESPONSE_INVALID$"):
        transport.fetch_metadata_capture(START, END)
    assert source.events == ["lock", "clock", "unlock"]
    assert "popen" not in source.events


def test_received_clock_never_moves_back_or_uses_request_start_as_receipt(source):
    source.options.clocks[1] = source.options.clocks[0] - timedelta(microseconds=1)
    with pytest.raises(transport.BaoStockTransportError, match="^BAOSTOCK_RESPONSE_INVALID$"):
        transport.fetch_metadata_capture(START, END)
    assert source.events.index("read") < len(source.events) - 2
    assert source.captured["stdout"].closed


@pytest.mark.parametrize(
    "raw",
    [
        b'{"basic":NaN,"calendar":[]}',
        b'{"basic":[],"basic":[],"calendar":[]}',
        b'{"basic":[{"code":"x","code":"y"}],"calendar":[]}',
        b"PRIVATE",
        b"\xff",
    ],
)
def test_ambiguous_or_invalid_sdk_stdout_never_becomes_a_capture(source, raw):
    source.options.raw = raw
    with pytest.raises(
        transport.BaoStockTransportError, match="^BAOSTOCK_RESPONSE_INVALID$"
    ) as raised:
        transport.fetch_metadata_capture(START, END)
    assert "PRIVATE" not in str(raised.value)
    assert source.captured["stdout"].closed


def test_nonzero_child_never_reads_or_stamps_a_successful_receipt(source):
    source.options.exit_code = 2
    source.options.raw = b"PRIVATE SERVER DETAIL"
    with pytest.raises(transport.BaoStockTransportError, match="^BAOSTOCK_UNAVAILABLE$"):
        transport.fetch_metadata_capture(START, END)
    assert source.events.count("clock") == 1 and "read" not in source.events


def test_oversize_rejects_before_read_and_does_not_raise_the_transport_limit(source, monkeypatch):
    monkeypatch.setattr(transport, "MAX_OUTPUT_BYTES", 64)
    with pytest.raises(transport.BaoStockTransportError, match="^BAOSTOCK_RESPONSE_INVALID$"):
        transport.fetch_metadata_capture(START, END)
    assert "read" not in source.events and source.events.count("clock") == 1
    assert source.captured["stdout"].closed


def test_timeout_reaps_owned_sdk_child_and_preserves_first_reason_over_context_exit(source):
    source.options.wait_error = subprocess.TimeoutExpired("PRIVATE", 25)
    source.options.context_error = OSError("SECONDARY PRIVATE")
    with pytest.raises(transport.BaoStockTransportError, match="^BAOSTOCK_TIMEOUT$"):
        transport.fetch_metadata_capture(START, END)
    kill = source.events.index("kill")
    assert source.events[kill + 1] == "wait"
    assert source.events.index("unlock") > kill


def test_cancellation_is_not_replaced_by_failed_owned_child_reaping(source):
    first = KeyboardInterrupt()
    source.options.wait_error = first
    source.options.kill_error = OSError("SECONDARY PRIVATE")
    with pytest.raises(KeyboardInterrupt) as raised:
        transport.fetch_metadata_capture(START, END)
    assert raised.value is first
    assert source.events.count("clock") == 1 and source.captured["stdout"].closed


def test_successful_read_with_unconfirmed_context_cleanup_cannot_return_capture(source):
    source.options.context_error = OSError("PRIVATE CLEANUP")
    with pytest.raises(transport.BaoStockTransportError, match="^BAOSTOCK_UNAVAILABLE$"):
        transport.fetch_metadata_capture(START, END)
    assert source.events.count("clock") == 2 and source.captured["stdout"].closed


def test_legacy_dict_entry_uses_no_new_receipt_clocks(source):
    source.options.raw = b'{"basic":[],"calendar":[]}'
    assert transport.fetch_metadata(START, END) == {"basic": [], "calendar": []}
    assert "clock" not in source.events


@pytest.mark.parametrize(
    "start,end,seconds",
    [
        (date(2026, 1, 2), END, 25),
        (START, date(2027, 12, 31), 25),
        (START, END, 61),
        ("2026-01-01", END, 25),
    ],
)
def test_bad_capture_requests_have_no_source_or_lock_io(source, start, end, seconds):
    with pytest.raises(ValueError, match="^BAOSTOCK_REQUEST_INVALID$"):
        transport.fetch_metadata_capture(start, end, timeout_seconds=seconds)
    assert source.events == []


def test_short_parent_read_is_not_a_complete_original_frame(source, monkeypatch):
    source.options.raw += b" "
    real_file = transport.tempfile.TemporaryFile

    class ShortRead:
        def __init__(self):
            self.file = real_file()

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return self.file.__exit__(*args)

        def __getattr__(self, name):
            return getattr(self.file, name)

        def read(self, maximum):
            return self.file.read(maximum)[:-1]

    monkeypatch.setattr(transport.tempfile, "TemporaryFile", lambda **_kwargs: ShortRead())
    with pytest.raises(transport.BaoStockTransportError, match="^BAOSTOCK_RESPONSE_INVALID$"):
        transport.fetch_metadata_capture(START, END)
    assert source.events.count("clock") == 1


def test_real_direct_capture_child_uses_parent_utc_and_original_ipc_with_network_forbidden(
    tmp_path, monkeypatch
):
    """Actual process/IPC clocks, with synthetic SDK rows; not a real source receipt."""
    from laicai.market.providers import _baostock_bootstrap as bootstrap

    wrapper = tmp_path / "owned-sdk-double.py"
    wrapper.write_text(
        "import runpy,socket,sys,types\n"
        "from datetime import date,timedelta\n"
        "def forbidden(*a,**k): raise AssertionError('NETWORK_FORBIDDEN')\n"
        "socket.socket=forbidden\n"
        "context=types.ModuleType('baostock.common.context')\n"
        "common=types.ModuleType('baostock.common');common.context=context\n"
        "sdk=types.ModuleType('baostock');sdk.__path__=[]\n"
        "sdk.login=lambda **k:types.SimpleNamespace(error_code='0')\n"
        "class Result:\n"
        " def __init__(self,fields,rows):\n"
        "  self.fields=fields;self.rows=iter(rows);self.error_code='0'\n"
        " def next(self):\n"
        "  self.row=next(self.rows,None);return self.row is not None\n"
        " def get_row_data(self):return self.row\n"
        f"basic_fields={transport.BASIC_FIELDS!r}\n"
        f"calendar_fields={transport.CALENDAR_FIELDS!r}\n"
        "sdk.query_stock_basic=lambda **k:Result(basic_fields,"
        "[['sh.510300','synthetic SDK','2012-05-28','','5','1']])\n"
        "sdk.query_trade_dates=lambda **k:Result(calendar_fields,"
        "[[(date(2026,1,1)+timedelta(days=i)).isoformat(),'0'] for i in range(365)])\n"
        "sys.modules.update({'baostock':sdk,'baostock.common':common})\n"
        f"runpy.run_path({str(Path(bootstrap.__file__).resolve())!r},run_name='__main__')\n",
        encoding="utf-8",
    )
    original = transport.subprocess.Popen
    observed = {}

    def popen(command, **kwargs):
        observed["original_command"] = command[:]
        command = command[:]
        command[5] = str(wrapper)
        process = original(command, **kwargs)
        observed["process"], observed["output"] = process, kwargs["stdout"]
        return process

    monkeypatch.setattr(transport.subprocess, "Popen", popen)
    # Retain real UTC samples and the standard parent purelib/bootstrap path.
    before = datetime.now(UTC)
    value = transport.fetch_metadata_capture(START, END)
    after = datetime.now(UTC)
    assert before <= value.request_started_at <= value.received_at <= after
    assert observed["original_command"][:5] == [sys._base_executable, "-I", "-S", "-X", "utf8"]
    assert observed["process"].returncode == 0
    assert observed["output"].closed
    assert contract.capture_metadata(value)["basic"][0]["code_name"] == "synthetic SDK"
    assert contract.capture_from_payload(contract.capture_payload(value)) == value
