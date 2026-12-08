"""Boundaries for the owned relay; fake SDK/network, no services or GitHub writes."""

import builtins
import hashlib
import importlib.util
import io
import json
import os
import subprocess
import time
import urllib.error
from datetime import UTC, datetime, timedelta
from email.message import Message
from pathlib import Path
from types import SimpleNamespace

import pytest

SPEC = importlib.util.spec_from_file_location(
    "efinance_monitor_relay", Path(__file__).with_name("efinance_monitor_relay.py")
)
relay = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(relay)
NOW = datetime(2026, 11, 26, 12, 30, tzinfo=UTC)


def source_body(quote=None, day=20261126):
    quote = quote or datetime(2026, 11, 26, 7, 0, tzinfo=UTC)
    rows = []
    for code, name, price in [("600519", "贵州茅台", 1400.12), ("510300", "沪深300ETF", 4.127)]:
        rows.append(
            {
                "f13": 1,
                "f12": code,
                "f14": name,
                "f2": price,
                "f18": 4.108 if code == "510300" else 1401.2,
                "f124": int(quote.timestamp()),
                "f297": day,
            }
        )
    return relay.encode({"rc": 0, "data": {"diff": rows}})


class Captures:
    def __init__(self):
        self.started = 0
        self.saved = []

    def begin(self):
        self.started += 1
        return "test-capture"

    def finish(self, target, observation, body):
        self.saved.append((target, observation, body))


class Response(io.BytesIO):
    def __init__(self, raw=None, status=200, headers=None):
        super().__init__(source_body() if raw is None else raw)
        self.status = status
        self.headers = Message()
        for key, value in (headers or {"Content-Type": "application/json"}).items():
            self.headers[key] = value


class Opener:
    def __init__(self, response=None, error=None):
        self.response, self.error, self.calls = response, error, []

    def open(self, request, timeout):
        self.calls.append((request, timeout))
        if self.error:
            raise self.error
        return self.response


def transport(response=None, error=None, clock=NOW):
    opener = Opener(response or Response(), error)
    captures = Captures()
    value = relay.BoundedSDKTransport(
        None,
        captures,
        opener=opener,
        clock=lambda: clock,
        monotonic=lambda: 1234,
        read_timeout=lambda response, remaining: None,
    )
    return value, opener, captures


def sdk_call(value):
    params = (
        ("OSVersion", "14.3"),
        ("appVersion", "6.3.8"),
        ("fields", relay.FIELDS),
        ("fltt", "2"),
        ("plat", "Iphone"),
        ("product", "EFund"),
        ("secids", ",".join(relay.SYMBOLS)),
        ("serverVersion", "6.3.6"),
        ("version", "6.3.8"),
    )
    return value.get(relay.UPSTREAM, headers={"User-Agent": "original-sdk-header"}, params=params)


def test_raw_decimal_clock_and_identity_survive_without_receipt_clock_substitution():
    body = source_body().replace(b"4.127", b"4.12700001")
    batch = relay.admit_body(body, NOW)
    assert batch["source_id"] == "efinance-eastmoney-local-v1"
    assert batch["quotes"][1]["price"] == "4.12700001"
    assert batch["quotes"][1]["previous_close"] == "4.108"
    assert batch["quotes"][0]["quote_at"] == "2026-11-26T07:00:00+00:00"
    assert all(q["market_status"] == "closed" for q in batch["quotes"])
    assert {q["instrument_id"] for q in batch["quotes"]} == set(relay.IDENTITIES.values())


@pytest.mark.parametrize(
    "mutate",
    [
        lambda value: value["data"]["diff"].pop(),
        lambda value: value["data"]["diff"].append(value["data"]["diff"][0]),
        lambda value: value["data"]["diff"][1].update(f12="600519"),
        lambda value: value["data"]["diff"][1].update(f13=0),
        lambda value: value["data"]["diff"][1].update(f2=True),
        lambda value: value["data"]["diff"][1].update(f2="4.127"),
        lambda value: value["data"]["diff"][1].update(f18="-"),
        lambda value: value["data"]["diff"][1].update(f2=0.000000001),
        lambda value: value["data"]["diff"][1].update(f124=True),
        lambda value: value["data"]["diff"][1].update(f124=int(NOW.timestamp()) + 61),
        lambda value: value["data"]["diff"][1].update(f297=20261125),
        lambda value: value["data"]["diff"][1].update(f14="bad\nname"),
        lambda value: value.update(rc=False),
    ],
)
def test_incomplete_or_ambiguous_source_fails_whole_batch(mutate):
    value = json.loads(source_body())
    mutate(value)
    with pytest.raises((relay.RelayRejected, ValueError)):
        relay.admit_body(relay.encode(value), NOW)


def test_duplicate_json_keys_and_nonfinite_prices_are_rejected():
    for body in [b'{"rc":0,"rc":0}', b'{"price":NaN}', b'{"price":Infinity}']:
        with pytest.raises(relay.RelayRejected):
            relay.strict_json(body, decimals=True)


@pytest.mark.parametrize(
    "minute, expected",
    [
        (9 * 60 + 14, "closed"),
        (9 * 60 + 15, None),
        (9 * 60 + 29, None),
        (9 * 60 + 30, "trading"),
        (11 * 60 + 29, "trading"),
        (11 * 60 + 30, None),
        (12 * 60, None),
        (13 * 60, "trading"),
        (14 * 60 + 56, "trading"),
        (14 * 60 + 57, None),
        (15 * 60, "closed"),
    ],
)
def test_standard_session_boundaries_do_not_guess_auction_or_lunch(minute, expected):
    now = datetime(2026, 11, 26, minute // 60, minute % 60, tzinfo=relay.CHINA)
    if expected is None:
        with pytest.raises(relay.RelayRejected):
            relay.market_status(now, 20261126, now)
    else:
        assert relay.market_status(now, 20261126, now) == expected


def test_stale_prior_day_future_and_cross_lunch_source_clocks_cannot_be_trading():
    now = datetime(2026, 11, 26, 13, 0, tzinfo=relay.CHINA)
    for quote, day in [
        (now - timedelta(seconds=181), 20261126),
        (now - timedelta(days=1), 20261125),
        (now + timedelta(seconds=60, microseconds=1), 20261126),
        (now.replace(hour=11, minute=29), 20261126),
    ]:
        with pytest.raises(relay.RelayRejected):
            relay.market_status(quote, day, now)


def test_exact_one_sdk_request_preserves_original_headers_and_raw_body():
    value, opener, captures = transport()
    value.begin_batch()
    sdk_call(value)
    batch = relay.admit_body(value.raw, value.received_at)
    value.finish_batch(batch, None)
    request, timeout = opener.calls[0]
    assert request.get_header("User-agent") == "original-sdk-header"
    assert request.full_url.startswith(relay.UPSTREAM + "?")
    assert "secids=1.600519%2C1.510300" in request.full_url
    assert timeout == 1.8 and len(opener.calls) == 1
    assert captures.saved[0][1]["body_complete"] is True
    assert captures.saved[0][2] == source_body()
    with pytest.raises(relay.RelayRejected):
        sdk_call(value)
    assert len(opener.calls) == 1


@pytest.mark.parametrize("status", [401, 403, 407, 451])
def test_upstream_denial_latches_original_run_and_preserves_actual_response(status):
    value, opener, captures = transport(Response(b"actual refusal", status))
    value.begin_batch()
    with pytest.raises(relay.RelayRejected, match="UPSTREAM_DENIED"):
        sdk_call(value)
    value.finish_batch(None, "EFINANCE_UPSTREAM_DENIED")
    assert value.blocked and len(opener.calls) == 1
    assert captures.saved[0][1]["http_status"] == status
    assert captures.saved[0][2] == b"actual refusal"
    value.monotonic = lambda: 9999
    with pytest.raises(relay.RelayRejected, match="UPSTREAM_DENIED"):
        value.begin_batch()
    assert len(opener.calls) == 1


def test_network_failure_is_not_relabelled_http_denial_and_retry_waits_300_seconds():
    value, opener, captures = transport(error=OSError("PRIVATE_EXCEPTION_CANARY"))
    value.begin_batch()
    with pytest.raises(relay.RelayRejected, match="NETWORK_UNAVAILABLE") as exc:
        sdk_call(value)
    value.finish_batch(None, "EFINANCE_NETWORK_UNAVAILABLE")
    assert "PRIVATE" not in str(exc.value) and not value.blocked
    assert captures.saved[0][1]["http_status"] is None
    assert captures.saved[0][2] is None
    value.monotonic = lambda: 1533.999
    with pytest.raises(relay.RelayRejected, match="SAMPLING_WAIT"):
        value.begin_batch()
    value.monotonic = lambda: 1534
    value.begin_batch()
    assert len(opener.calls) == 1


def test_body_cap_and_redirects_are_not_followed():
    value, opener, _ = transport(Response(b"x" * (relay.CAP + 1)))
    value.begin_batch()
    with pytest.raises(relay.RelayRejected, match="BODY_REJECTED"):
        sdk_call(value)
    assert len(value.raw) == relay.CAP and value.received_at is None
    assert relay.NoRedirect().redirect_request(None, None, 302, "", {}, "https://other") is None


def test_explicit_proxy_handler_never_discovers_ambient_proxy(monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", "http://private-canary.invalid:1234")
    for proxy in (None, "http://127.0.0.1:7890"):
        captured = []
        original = relay.urllib.request.ProxyHandler

        class RecordingHandler(original):
            def __init__(self, value=None, captured=captured):
                captured.append(value)
                super().__init__(value)

        with monkeypatch.context() as context:
            context.setattr(relay.urllib.request, "ProxyHandler", RecordingHandler)
            relay.make_opener(proxy)
        assert captured == ([{}] if proxy is None else [{"http": proxy, "https": proxy}])


def test_capture_store_has_four_attempt_bound_and_creates_new_originals(tmp_path):
    calls = []

    def private(path, *, create=False):
        calls.append((path.name, create))
        if create:
            path.mkdir()  # Match the real helper: existing is a rejection.
        assert path.is_dir()
        return path

    control = SimpleNamespace(_private=private)
    store = relay.CaptureStore(control, tmp_path)
    for _ in range(9):
        target = store.begin()
        store.finish(target, {"http_status": 200}, b"original")
    captures = list((tmp_path / "captures").iterdir())
    assert len(captures) == 4
    assert all((path / "response-body.bin").read_bytes() == b"original" for path in captures)
    assert [created for name, created in calls if name == "captures"] == [True, False, False, False]


def test_stop_binds_original_nonce_config_and_ready_bytes():
    control = SimpleNamespace(encode=relay.encode)
    launch = {"run_id": "a" * 32, "nonce": "b" * 64, "config_sha256": "c" * 64}
    stop = dict(launch, contract="monitor-relay-stop/v1", ready_sha256="d" * 64)
    relay.admit_stop(control, stop, launch, "d" * 64)
    for field in ["run_id", "nonce", "config_sha256", "ready_sha256"]:
        with pytest.raises(relay.RelayRejected):
            relay.admit_stop(control, dict(stop, **{field: "foreign"}), launch, "d" * 64)
    with pytest.raises(relay.RelayRejected):
        relay.admit_stop(control, dict(stop, unexpected=True), launch, "d" * 64)


def test_cli_suppresses_arbitrary_sdk_diagnostics_and_exception_text(monkeypatch, capsys):
    monkeypatch.setattr(relay, "load_control", lambda: object())
    monkeypatch.setattr(
        relay, "admit_config", lambda *args: (Path("TEST"), {"relay": {"outbound_proxy": None}})
    )

    def fail(*args):
        print("PRIVATE_SDK_STDOUT")
        print("PRIVATE_SDK_STDERR", file=relay.sys.stderr)
        raise RuntimeError("PRIVATE_EXCEPTION")

    monkeypatch.setattr(relay, "warm_provider", fail)
    assert relay.main(["--control-dir", "TEST", "--config", "TEST"]) == 3
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "EFINANCE_RELAY_UNCONFIRMED\n"


def test_cli_invalid_arguments_are_static(capsys):
    assert relay.main(["--SECRET-ARG-CANARY"]) == 3
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err == "EFINANCE_RELAY_UNCONFIRMED\n"


@pytest.mark.parametrize(
    "path,headers",
    [
        ("/api/v1/quotes?secret=1", {}),
        ("/api/v1/%71uotes", {}),
        ("/api/v1/monitor", {}),
        ("/api/v1/quotes", {"Origin": "https://external.invalid"}),
        ("/api/v1/quotes", {"Content-Length": "1"}),
        ("/api/v1/quotes", {"Transfer-Encoding": "chunked"}),
    ],
)
def test_noncollector_http_paths_never_trigger_provider(path, headers):
    provider = SimpleNamespace(fetch=lambda: pytest.fail("must not fetch"))
    handler = object.__new__(relay.handler_for(provider))
    handler.path = path
    handler.headers = Message()
    for key, value in headers.items():
        handler.headers[key] = value
    responses = []
    handler.reply = lambda status, value: responses.append((status, value))
    handler.do_GET()
    assert responses[0][0] == 404


def test_provider_failure_and_wrong_http_method_have_static_closed_responses():
    def fail():
        raise RuntimeError("SECRET_EXCEPTION")

    handler = object.__new__(relay.handler_for(SimpleNamespace(fetch=fail)))
    handler.path, handler.headers = "/api/v1/quotes", Message()
    responses = []
    handler.reply = lambda status, value: responses.append((status, value))
    handler.do_GET()
    handler.do_POST()
    assert responses == [
        (503, {"detail": {"code": "INTRADAY_SOURCE_UNAVAILABLE"}}),
        (405, {"detail": {"code": "INTRADAY_SOURCE_INVALID"}}),
    ]


def test_provider_admits_raw_decimal_only_after_sdk_identity_crosscheck():
    value, _, captures = transport()
    frame = SimpleNamespace()

    class Frame:
        def __len__(self):
            return 2

        def __getitem__(self, key):
            assert key == "行情ID"
            return SimpleNamespace(tolist=lambda: list(relay.SYMBOLS))

    def latest(symbols, **kwargs):
        assert symbols == relay.SYMBOLS and kwargs == {"quote_id_mode": True}
        sdk_call(value)
        return Frame()

    sdk = SimpleNamespace(stock=SimpleNamespace(get_latest_quote=latest))
    provider = relay.Provider(value, sdk, frame)
    assert frame.session is value
    batch = provider.fetch()
    assert batch["quotes"][1]["price"] == "4.127"
    assert captures.saved[0][1]["batch"] == batch
    assert captures.saved[0][1]["error_code"] is None


def test_error_layers_keep_only_closed_kinds_and_os_numbers():
    error = urllib.error.URLError(ConnectionRefusedError(10061, "SECRET_PATH_OR_PROXY"))
    layers = relay.failure_layers(error)
    assert layers == [{"kind": "URLError"}, {"kind": "ConnectionRefusedError", "errno": 10061}]
    assert "SECRET" not in json.dumps(layers)


def test_http_error_refusal_body_is_captured_without_another_open():
    headers = Message()
    error = urllib.error.HTTPError(
        relay.UPSTREAM, 429, "PRIVATE_REASON", headers, io.BytesIO(b"real refusal")
    )
    value, opener, captures = transport(error=error)
    value.begin_batch()
    with pytest.raises(relay.RelayRejected):
        sdk_call(value)
    value.finish_batch(None, "INTRADAY_SOURCE_RATE_LIMITED")
    assert not value.blocked and value.next_attempt == 1534 and len(opener.calls) == 1
    assert captures.saved[0][2] == b"real refusal"


def test_weekday_never_creates_a_closed_state_for_an_unknown_current_source_day():
    saturday = datetime(2026, 11, 28, 10, tzinfo=relay.CHINA)
    friday = saturday - timedelta(days=1)
    with pytest.raises(relay.RelayRejected):
        relay.market_status(friday, 20261127, saturday)


def test_trickle_body_is_cut_at_original_deadline_not_each_chunk_timeout():
    ticks = [100.0]

    class Trickle(Response):
        def read1(self, size):
            ticks[0] += 0.7
            return b"x"

    value, opener, _ = transport(Trickle())
    value.monotonic = lambda: ticks[0]
    timeouts = []
    value.read_timeout = lambda response, remaining: timeouts.append(remaining)
    value.begin_batch()
    with pytest.raises(relay.RelayRejected, match="REQUEST_TIMEOUT"):
        sdk_call(value)
    assert len(opener.calls) == 1 and len(timeouts) == 3
    assert timeouts == pytest.approx([2, 1.3, 0.6])
    assert value.received_at is None


def test_delayed_headers_consume_the_same_body_budget():
    value, opener, _ = transport()
    ticks = [100.0]
    value.monotonic = lambda: ticks[0]
    original = opener.open

    def slow_open(*args, **kwargs):
        ticks[0] += 2.1
        return original(*args, **kwargs)

    opener.open = slow_open
    value.begin_batch()
    with pytest.raises(relay.RelayRejected, match="REQUEST_TIMEOUT"):
        sdk_call(value)
    assert value.raw is None and value.received_at is None


def test_socket_budget_reaches_http_error_nested_connection(monkeypatch):
    calls = []

    class FakeSocket:
        def settimeout(self, value):
            calls.append(value)

    sock = FakeSocket()
    monkeypatch.setattr(relay.socket, "socket", FakeSocket)
    wrapped = SimpleNamespace(
        fp=SimpleNamespace(fp=SimpleNamespace(raw=SimpleNamespace(_sock=sock)))
    )
    relay.socket_read_timeout(wrapped, 0.4)
    assert calls == [0.4]


def config_fixture(tmp_path, monkeypatch):
    control = relay.load_control()
    monkeypatch.setattr(control, "_private", lambda path: path)
    directory = tmp_path / ("a" * 32) / "relay"
    directory.mkdir(parents=True)
    manifest = tmp_path / "manifest.json"
    manifest.write_text("{}")
    config = {
        "contract": "monitor-relay-launch/v1",
        "run_id": "a" * 32,
        "nonce": "b" * 64,
        "host": {
            "pid": 123,
            "parent_pid": 45,
            "created_at_ticks": 100,
            "image": str(Path(relay.sys.executable).absolute()),
        },
        "relay": {
            "contract": "monitor-efinance-relay-config/v1",
            "port": 8064,
            "python": relay.sys.executable,
            "script": str(Path(relay.__file__).absolute()),
            "script_sha256": hashlib.sha256(Path(relay.__file__).read_bytes()).hexdigest(),
            "environment_manifest": str(manifest),
            "environment_manifest_sha256": "e" * 64,
            "symbols": list(relay.SYMBOLS),
            "outbound_proxy": None,
        },
    }
    config["config_sha256"] = hashlib.sha256(control.encode(config["relay"])).hexdigest()
    return control, directory, config


def test_launch_admits_exact_original_config_without_loading_business_modules(
    tmp_path, monkeypatch
):
    control, directory, config = config_fixture(tmp_path, monkeypatch)
    (directory / "config.json").write_bytes(control.encode(config))
    actual_dir, actual = relay.admit_config(control, directory, directory / "config.json")
    assert actual_dir == directory and actual == config


@pytest.mark.parametrize(
    "mutate",
    [
        lambda value: value.update(unexpected=True),
        lambda value: value.update(run_id="c" * 32),
        lambda value: value.update(nonce="short"),
        lambda value: value.update(config_sha256="f" * 64),
        lambda value: value["relay"].update(port=True),
        lambda value: value["relay"].update(symbols=["1.600519"]),
        lambda value: value["relay"].update(script_sha256="0" * 64),
        lambda value: value["relay"].update(outbound_proxy="http://user:secret@127.0.0.1:7890"),
        lambda value: value["relay"].update(outbound_proxy="http://127.0.0.1:7890/?secret"),
        lambda value: value["relay"].update(outbound_proxy="http://remote.invalid:7890"),
    ],
)
def test_launch_rejects_mutation_before_warm_import(tmp_path, monkeypatch, mutate):
    control, directory, config = config_fixture(tmp_path, monkeypatch)
    mutate(config)
    # Recompute digest for proxy/schema-specific negative cases as an attacker
    # who could supply an internally consistent but invalid document might do.
    if config["config_sha256"] != "f" * 64:
        config["config_sha256"] = hashlib.sha256(control.encode(config["relay"])).hexdigest()
    (directory / "config.json").write_bytes(control.encode(config))
    with pytest.raises((relay.RelayRejected, control.ControlError)):
        relay.admit_config(control, directory, directory / "config.json")


@pytest.mark.parametrize("bad_stop,close_failure", [(False, False), (True, False), (False, True)])
def test_server_drains_current_request_closes_original_handle_then_publishes_result(
    tmp_path, monkeypatch, bad_stop, close_failure
):
    events = []
    launch = {
        "run_id": "a" * 32,
        "nonce": "b" * 64,
        "config_sha256": "c" * 64,
        "host": {"pid": 123},
        "relay": {"port": 8064},
    }

    class Native:
        identity = launch["host"]
        close_attempted = False

        def __init__(self, pid):
            assert pid == 123

        def exit_code(self):
            return 259

        def close(self):
            self.close_attempted = True
            events.append("native-close")
            if close_failure:
                raise RuntimeError("private-close-failure")

    def write(path, value):
        with path.open("xb") as stream:
            stream.write(relay.encode(value))
        events.append(path.name)
        return hashlib.sha256(path.read_bytes()).hexdigest()

    class Server:
        def __init__(self, *args, **kw):
            self.socket = SimpleNamespace(setsockopt=lambda *args: None)

        def server_bind(self):
            events.append("bind")

        def server_activate(self):
            events.append("listen")

        def handle_request(self):
            assert not (tmp_path / "result.json").exists()
            events.append("request-start")
            stop = {key: launch[key] for key in ("run_id", "nonce", "config_sha256")}
            ready_sha = hashlib.sha256((tmp_path / "ready.json").read_bytes()).hexdigest()
            stop.update(contract="monitor-relay-stop/v1", ready_sha256=ready_sha)
            if bad_stop:
                stop["nonce"] = "foreign"
            write(tmp_path / "STOP", stop)
            events.append("request-drained")

        def server_close(self):
            events.append("listener-closed")

    control = SimpleNamespace(
        NativeProcess=Native,
        encode=relay.encode,
        _write=write,
        _read=lambda path: (
            json.loads(path.read_bytes()),
            hashlib.sha256(path.read_bytes()).hexdigest(),
        ),
    )
    monkeypatch.setattr(relay, "QuietServer", Server)
    if bad_stop or close_failure:
        with pytest.raises((relay.RelayRejected, RuntimeError)):
            relay.serve(control, tmp_path, launch, object())
        assert not (tmp_path / "result.json").exists()
    else:
        relay.serve(control, tmp_path, launch, object())
        result = json.loads((tmp_path / "result.json").read_bytes())
        assert result["inflight_drained"] is True and result["status"] == "stopped"
        assert events == [
            "bind",
            "listen",
            "ready.json",
            "request-start",
            "STOP",
            "request-drained",
            "listener-closed",
            "native-close",
            "result.json",
        ]


TENCENT_NOW = datetime(2026, 12, 3, 10, 1, 52, tzinfo=UTC)


def tencent_rows():
    result = []
    for symbol, name, price, previous, clock in [
        ("sh600519", "贵州茅台", "1485.00", "1481.78", "20261203161433"),
        ("sh510300", "沪深300ETF华泰柏瑞", "4.129", "4.151", "20261203161437"),
    ]:
        fields = [""] * 88
        fields[0:5] = ["1", name, symbol[2:], price, previous]
        fields[30] = clock
        result.append([symbol, fields])
    return result


def tencent_body(rows=None):
    rows = tencent_rows() if rows is None else rows
    return (
        "\n".join(f'v_{symbol}="' + "~".join(fields) + '";' for symbol, fields in rows) + "\n"
    ).encode("gb18030")


def test_tencent_preserves_source_decimal_strings_and_original_china_clock():
    batch = relay.admit_tencent_body(tencent_body(), TENCENT_NOW)
    assert batch["source_id"] == "tencent-local-monitor-v1"
    assert [row["instrument_id"] for row in batch["quotes"]] == ["STOCK:SH.600519", "ETF:SH.510300"]
    assert [(row["price"], row["previous_close"]) for row in batch["quotes"]] == [
        ("1485.00", "1481.78"),
        ("4.129", "4.151"),
    ]
    assert batch["quotes"][0]["quote_at"] == "2026-12-03T08:14:33+00:00"
    assert all(row["market_status"] == "closed" for row in batch["quotes"])
    assert batch["quotes"][0]["quote_at"] != TENCENT_NOW.isoformat()


@pytest.mark.parametrize(
    "mutate",
    [
        lambda rows: rows.pop(),
        lambda rows: rows.append(rows[0]),
        lambda rows: rows[1].__setitem__(0, "sh600519"),
        lambda rows: rows[1].__setitem__(0, "sz510300"),
        lambda rows: rows[1].__setitem__(0, "sh600000"),
        lambda rows: rows[1][1].pop(),
        lambda rows: rows[1][1].__setitem__(0, "0"),
        lambda rows: rows[1][1].__setitem__(2, "600519"),
        lambda rows: rows[1][1].__setitem__(87, "extra"),
        lambda rows: rows[1][1].__setitem__(1, "\x00name"),
        lambda rows: rows[1][1].__setitem__(1, "bad\\name"),
    ],
)
def test_tencent_missing_extra_duplicate_or_drifted_shape_withdraws_whole_batch(mutate):
    rows = tencent_rows()
    mutate(rows)
    with pytest.raises(relay.RelayRejected):
        relay.admit_tencent_body(tencent_body(rows), TENCENT_NOW)


@pytest.mark.parametrize(
    "value", ["-", "NaN", "Infinity", "1e3", "0", "001", " 4.129", "4.123456789"]
)
def test_tencent_rejects_noncanonical_or_unavailable_price_without_float_fallback(value):
    rows = tencent_rows()
    rows[1][1][3] = value
    with pytest.raises(relay.RelayRejected):
        relay.admit_tencent_body(tencent_body(rows), TENCENT_NOW)


@pytest.mark.parametrize(
    "clock",
    [
        "",
        "2026120316143",
        "202612031614330",
        "20261203180253",
        "20260230161433",
        "20261203000099",
    ],
)
def test_tencent_source_day_missing_bad_or_future_clock_has_clock_reason(clock):
    rows = tencent_rows()
    rows[0][1][30] = clock
    with pytest.raises(relay.RelayRejected, match="INTRADAY_SOURCE_CLOCK_INVALID"):
        relay.admit_tencent_body(tencent_body(rows), TENCENT_NOW)


@pytest.mark.parametrize("provider", ["tencent", "efinance"])
@pytest.mark.parametrize("lead_us", [0, 4_400_000, 59_999_999, 60_000_000, 60_000_001])
def test_source_clock_tolerance_preserves_raw_clock_with_exact_sixty_second_boundary(
    provider, lead_us
):
    quote_at = datetime(2026, 12, 8, 2, 0, tzinfo=UTC)
    received_at = quote_at - timedelta(microseconds=lead_us)
    if provider == "tencent":
        rows = tencent_rows()
        for _, fields in rows:
            fields[30] = "20261208100000"
        raw = tencent_body(rows)
        read = relay.admit_tencent_body
    else:
        raw = source_body(quote_at, day=20261208)
        read = relay.admit_body
    if lead_us > 60_000_000:
        with pytest.raises(relay.RelayRejected, match="INTRADAY_SOURCE_CLOCK_INVALID"):
            read(raw, received_at)
        return
    batch = read(raw, received_at)
    assert set(batch) == {"contract", "clock_policy", "source_id", "quotes"}
    assert batch["contract"] == "intraday-quotes/v2"
    assert batch["clock_policy"] == "source-clock-skew-60s/v1"
    assert all(quote["quote_at"] == quote_at.isoformat() for quote in batch["quotes"])
    assert all(quote["market_status"] == "trading" for quote in batch["quotes"])
    assert received_at == quote_at - timedelta(microseconds=lead_us)


@pytest.mark.parametrize(
    "received_at,quote_at",
    [
        ("2026-12-08T09:29:40+08:00", "2026-12-08T09:30:00+08:00"),
        ("2026-12-08T11:29:30+08:00", "2026-12-08T11:30:00+08:00"),
        ("2026-12-08T12:59:45+08:00", "2026-12-08T13:00:00+08:00"),
        ("2026-12-08T23:59:30+08:00", "2026-12-09T00:00:00+08:00"),
    ],
)
def test_clock_tolerance_does_not_expand_sessions_or_cross_source_dates(received_at, quote_at):
    quote, received = datetime.fromisoformat(quote_at), datetime.fromisoformat(received_at)
    with pytest.raises(relay.RelayRejected, match="INTRADAY_SOURCE_CLOCK_INVALID"):
        relay.market_status(quote, int(quote.strftime("%Y%m%d")), received)


def test_tencent_gb18030_decoder_and_literal_assignments_are_strict():
    for body in [
        b"\x81",
        b"",
        tencent_body().replace(b"v_sh", b"var v_sh", 1),
        tencent_body() + b"\n",
    ]:
        with pytest.raises(relay.RelayRejected):
            relay.admit_tencent_body(body, TENCENT_NOW)


def test_tencent_closed_prior_day_uses_same_seven_day_policy_as_efinance():
    previous = datetime(2026, 12, 4, 0, 14, tzinfo=UTC)  # next China day, 08:14
    batch = relay.admit_tencent_body(tencent_body(), previous)
    assert all(row["market_status"] == "closed" for row in batch["quotes"])
    assert batch["quotes"][0]["quote_at"] == "2026-12-03T08:14:33+00:00"
    with pytest.raises(relay.RelayRejected, match="CLOCK_INVALID"):
        relay.admit_tencent_body(tencent_body(), previous.replace(hour=2))
    with pytest.raises(relay.RelayRejected, match="SOURCE_STALE"):
        relay.admit_tencent_body(tencent_body(), TENCENT_NOW + timedelta(days=8))


def test_actual_tencent_response_replay_when_explicitly_selected():
    selected = os.environ.get("LAICAI_TENCENT_REPLAY_BODY")
    if not selected:
        pytest.skip("Set LAICAI_TENCENT_REPLAY_BODY to a retained original, no network performed")
    path = Path(selected)
    raw = path.read_bytes()
    receipt = json.loads(path.with_name("result.json").read_bytes())
    assert receipt["body_complete"] is True and receipt["http_status"] == 200
    assert hashlib.sha256(raw).hexdigest() == receipt["body_sha256"]
    received = datetime.fromisoformat(receipt["received_at"])
    batch = relay.admit_tencent_body(raw, received)
    assert batch["source_id"] == relay.TENCENT_SOURCE_ID
    for quote, original in zip(batch["quotes"], receipt["rows"], strict=True):
        assert quote["price"] == original["price"]
        assert quote["previous_close"] == original["previous_close"]
        assert quote["quote_at"] == original["quote_at"]
        assert quote["market_status"] == "closed"


def test_tencent_warm_import_never_imports_efinance_requests_or_pandas(monkeypatch):
    original = builtins.__import__

    def guard(name, *args, **kwargs):
        assert name.split(".")[0] not in {"efinance", "requests", "pandas"}
        return original(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", guard)
    value = relay.warm_provider(None, Captures(), "tencent")
    assert isinstance(value, relay.TencentProvider)
    assert value.transport.provider == "tencent"


def test_tencent_single_request_uses_exact_fixed_https_and_no_fallback():
    value, opener, captures = transport(Response(tencent_body()), clock=TENCENT_NOW)
    provider = relay.TencentProvider(value)
    batch = provider.fetch()
    request, timeout = opener.calls[0]
    assert request.full_url == "https://qt.gtimg.cn/q=sh600519,sh510300"
    assert timeout == 1.8 and len(opener.calls) == 1
    assert batch["source_id"] == relay.TENCENT_SOURCE_ID
    assert captures.saved[0][2] == tencent_body()
    with pytest.raises(relay.RelayRejected, match="SAMPLING_WAIT"):
        provider.fetch()
    assert len(opener.calls) == 1


EXPANDED_SYMBOLS = [*relay.SYMBOLS, "1.600000", "1.601398", "1.603259", "1.688001", "0.000001"]


def expanded_tencent_rows():
    rows = tencent_rows()
    for secid in EXPANDED_SYMBOLS[2:]:
        wire = ("sh" if secid.startswith("1.") else "sz") + secid[2:]
        fields = [""] * 88
        fields[:5] = [
            "1" if wire.startswith("sh") else "51",
            "TEST stock",
            secid[2:],
            "12.3400",
            "12.30",
        ]
        fields[30] = "20261203161437"
        rows.append([wire, fields])
    return rows


def test_explicit_seven_symbol_batch_preserves_identities_exact_prices_and_configured_order():
    rows = expanded_tencent_rows()
    batch = relay.admit_tencent_body(
        tencent_body(list(reversed(rows))), TENCENT_NOW, EXPANDED_SYMBOLS
    )
    assert [q["instrument_id"] for q in batch["quotes"]] == [
        "STOCK:SH.600519",
        "ETF:SH.510300",
        "STOCK:SH.600000",
        "STOCK:SH.601398",
        "STOCK:SH.603259",
        "STOCK:SH.688001",
        "STOCK:SZ.000001",
    ]
    assert all(q["price"] == "12.3400" for q in batch["quotes"][2:])
    assert all(q["market_status"] == "closed" for q in batch["quotes"])
    assert batch["source_id"] == relay.TENCENT_SOURCE_ID
    assert relay.tencent_url(EXPANDED_SYMBOLS) == (
        "https://qt.gtimg.cn/q=sh600519,sh510300,sh600000,sh601398,sh603259,sh688001,sz000001"
    )


@pytest.mark.parametrize(
    "symbols",
    [
        [],
        ["1.600519"],
        list(reversed(relay.SYMBOLS)),
        [*relay.SYMBOLS, "1.600519"],
        [*EXPANDED_SYMBOLS, "0.000002"],
        [*relay.SYMBOLS, "0.399001"],
        [*relay.SYMBOLS, "0.159915"],
        [*relay.SYMBOLS, "1.510500"],
        [*relay.SYMBOLS, "1.900901"],
        [*relay.SYMBOLS, "1.000001"],
        [*relay.SYMBOLS, "0.600000"],
        [*relay.SYMBOLS, "sh600000"],
        [*relay.SYMBOLS, "1.600000?x=1"],
        [*relay.SYMBOLS, "1.60000\n"],
        [*relay.SYMBOLS, True],
        tuple(relay.SYMBOLS),
    ],
)
def test_expanded_selection_rejects_missing_originals_extra_assets_market_mismatch_or_url_data(
    symbols,
):
    with pytest.raises(relay.RelayRejected):
        relay.admit_symbols(symbols, expanded=True)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda rows: rows.pop(),
        lambda rows: rows.append(rows[-1]),
        lambda rows: rows[2].__setitem__(0, "sh600519"),
        lambda rows: rows[2].__setitem__(0, "sh600001"),
        lambda rows: rows[-1][1].__setitem__(0, "1"),
        lambda rows: rows[-1][1].__setitem__(2, "000002"),
        lambda rows: rows[-1][1].__setitem__(3, "NaN"),
        lambda rows: rows[-1][1].__setitem__(30, "20261204161437"),
    ],
)
def test_one_bad_expanded_row_withdraws_whole_batch_without_keeping_original_two(mutate):
    rows = expanded_tencent_rows()
    mutate(rows)
    with pytest.raises(relay.RelayRejected):
        relay.admit_tencent_body(tencent_body(rows), TENCENT_NOW, EXPANDED_SYMBOLS)


def test_expanded_provider_still_makes_only_one_explicit_fixed_host_request():
    opener = Opener(Response(tencent_body(expanded_tencent_rows())))
    captures = Captures()
    transport = relay.BoundedTransport(
        None,
        captures,
        opener=opener,
        clock=lambda: TENCENT_NOW,
        monotonic=lambda: 1234,
        read_timeout=lambda *_: None,
        symbols=EXPANDED_SYMBOLS,
    )
    value = relay.TencentProvider(transport)
    assert len(value.fetch()["quotes"]) == 7
    assert len(opener.calls) == 1 and opener.calls[0][0].full_url == relay.tencent_url(
        EXPANDED_SYMBOLS
    )
    with pytest.raises(relay.RelayRejected, match="SAMPLING_WAIT"):
        value.fetch()
    assert len(opener.calls) == 1


def test_v3_config_expands_only_tencent_and_old_contracts_do_not_change(tmp_path, monkeypatch):
    control, directory, config = config_fixture(tmp_path, monkeypatch)
    config["relay"].update(
        contract=relay.EXPANDED_CONFIG, provider="tencent", symbols=EXPANDED_SYMBOLS
    )
    config["config_sha256"] = hashlib.sha256(control.encode(config["relay"])).hexdigest()
    (directory / "config.json").write_bytes(control.encode(config))
    assert relay.admit_config(control, directory, directory / "config.json")[1] == config
    for contract, provider in [
        (relay.EXPANDED_CONFIG, "efinance"),
        ("monitor-local-quote-relay-config/v2", "tencent"),
        ("monitor-local-quote-relay-config/v2", "efinance"),
    ]:
        config["relay"].update(contract=contract, provider=provider)
        config["config_sha256"] = hashlib.sha256(control.encode(config["relay"])).hexdigest()
        (directory / "config.json").write_bytes(control.encode(config))
        with pytest.raises(relay.RelayRejected):
            relay.admit_config(control, directory, directory / "config.json")


def test_expansion_never_warms_efinance_sdk_or_changes_original_default(monkeypatch):
    original = builtins.__import__

    def guard(name, *args, **kwargs):
        assert name.split(".")[0] not in {"efinance", "requests", "pandas"}
        return original(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", guard)
    value = relay.warm_provider(None, Captures(), "tencent", symbols=EXPANDED_SYMBOLS)
    assert value.transport.symbols == EXPANDED_SYMBOLS
    assert relay.SYMBOLS == ["1.600519", "1.510300"]
    with pytest.raises(relay.RelayRejected):
        relay.warm_provider(None, Captures(), "efinance", symbols=EXPANDED_SYMBOLS)


@pytest.fixture
def candidate_case(tmp_path):
    root = tmp_path / "TEST-sse50-selection"
    root.mkdir()
    configuration = {
        "contract": "opportunities-runtime-config/v1",
        "root": str(root),
        "source_id": "baostock-stock-opportunities-v1",
        "review_id": "a" * 64,
        "universe": "sse50",
        "collect_after_local": "18:30",
        "collection_enabled": True,
    }
    raw = relay.encode(configuration)
    (root / "runtime.json").write_bytes(raw)
    reference = {"root": str(root), "config_sha256": hashlib.sha256(raw).hexdigest()}

    def unlinked(path):
        assert not Path(path).is_symlink()
        return Path(path)

    control = SimpleNamespace(_private=lambda path: unlinked(path), _unlinked=unlinked)

    def manifest(*, symbols=None, at=TENCENT_NOW, **changes):
        value = {
            "contract": "opportunities-quote-selection/v1",
            "analysis_id": "b" * 64,
            "created_at": (at - timedelta(minutes=5)).isoformat(),
            "valid_until": (at + timedelta(days=1)).isoformat(),
            "symbols": [*relay.SYMBOLS, "1.600000"] if symbols is None else symbols,
            **changes,
        }
        path = root / "quote-selection.json"
        path.write_bytes(relay.encode(value))
        return value

    return SimpleNamespace(
        root=root, config=configuration, reference=reference, control=control, manifest=manifest
    )


def test_dynamic_selection_reads_approved_sse50_configuration_and_never_renews_analysis_clock(
    candidate_case,
):
    case = candidate_case
    original = case.manifest()
    selector = relay.CandidateSelection(case.control, case.reference, clock=lambda: TENCENT_NOW)
    assert selector.read() == original["symbols"]
    assert selector.evidence["status"] == "current"
    assert (
        relay.strict_json(selector.evidence["manifest_original"])["created_at"]
        == original["created_at"]
    )
    assert (case.root / "quote-selection.json").read_bytes() == relay.encode(original)
    next_analysis = case.manifest(symbols=[*relay.SYMBOLS, "1.601398"], analysis_id="c" * 64)
    assert selector.read() == next_analysis["symbols"]


def test_only_missing_or_valid_expired_selection_falls_back_to_original_two(candidate_case):
    case = candidate_case
    selector = relay.CandidateSelection(case.control, case.reference, clock=lambda: TENCENT_NOW)
    assert selector.read() == relay.SYMBOLS and selector.evidence["status"] == "missing"
    case.manifest(valid_until=TENCENT_NOW.isoformat())
    assert selector.read() == relay.SYMBOLS and selector.evidence["status"] == "expired"
    value = case.manifest(valid_until=TENCENT_NOW.isoformat(), symbols=[*relay.SYMBOLS, "0.000001"])
    with pytest.raises(relay.RelayRejected):
        selector.read()  # Expiry is not permission to ignore malformed/out-of-scope data.
    assert selector.evidence is None
    value["valid_until"] = (TENCENT_NOW + timedelta(days=1)).isoformat()


@pytest.mark.parametrize(
    "change",
    [
        {"contract": "other"},
        {"analysis_id": "TEST:SH.600000"},
        {"analysis_id": True},
        {"created_at": (TENCENT_NOW + timedelta(microseconds=1)).isoformat()},
        {"created_at": "2026-12-03T16:30:00+08:00"},
        {"valid_until": (TENCENT_NOW - timedelta(days=2)).isoformat()},
        {"symbols": [*relay.SYMBOLS, "0.000001"]},
        {"symbols": [*relay.SYMBOLS, "1.600000", "1.600000"]},
        {"symbols": [*relay.SYMBOLS, "1.510500"]},
        {"unexpected": "ignored?"},
    ],
)
def test_dynamic_manifest_illegal_future_or_outside_approved_universe_fails_closed(
    candidate_case, change
):
    case = candidate_case
    case.manifest(**change)
    selector = relay.CandidateSelection(case.control, case.reference, clock=lambda: TENCENT_NOW)
    with pytest.raises(relay.RelayRejected):
        selector.read()
    assert selector.evidence is None


def test_dynamic_selection_configuration_and_original_manifest_reads_are_bounded(
    candidate_case, monkeypatch
):
    case = candidate_case
    case.manifest()
    selector = relay.CandidateSelection(case.control, case.reference, clock=lambda: TENCENT_NOW)
    assert selector.read()
    (case.root / "runtime.json").write_bytes(
        relay.encode(case.config | {"collection_enabled": False})
    )
    with pytest.raises(relay.RelayRejected):
        selector.read()
    (case.root / "runtime.json").write_bytes(relay.encode(case.config))
    (case.root / "quote-selection.json").write_bytes(b" " * 32769)
    with pytest.raises(relay.RelayRejected):
        selector.read()
    (case.root / "quote-selection.json").write_bytes(b'{"contract":"a","contract":"b"}')
    with pytest.raises(relay.RelayRejected):
        selector.read()
    case.manifest()
    original = Path.lstat

    def linked(path):
        info = original(path)
        if path.name == "quote-selection.json":
            return SimpleNamespace(st_mode=info.st_mode, st_nlink=2)
        return info

    monkeypatch.setattr(Path, "lstat", linked)
    with pytest.raises(relay.RelayRejected):
        selector.read()


def test_v4_config_binds_exact_candidate_reference_and_keeps_default_quota_anchor(
    tmp_path, monkeypatch, candidate_case
):
    control, directory, config = config_fixture(tmp_path, monkeypatch)
    config["relay"].update(
        contract=relay.DYNAMIC_CONFIG,
        provider="tencent",
        candidate_selection=candidate_case.reference,
    )

    def admit():
        config["config_sha256"] = hashlib.sha256(control.encode(config["relay"])).hexdigest()
        (directory / "config.json").write_bytes(control.encode(config))
        return relay.admit_config(control, directory, directory / "config.json")

    assert admit()[1]["relay"]["symbols"] == relay.SYMBOLS
    config["relay"]["symbols"] = [*relay.SYMBOLS, "1.600000"]
    with pytest.raises(relay.RelayRejected):
        admit()
    config["relay"]["symbols"] = list(relay.SYMBOLS)
    config["relay"]["candidate_selection"]["url"] = "http://remote.invalid/"
    with pytest.raises(relay.RelayRejected):
        admit()


@pytest.mark.parametrize("provider", ["efinance", "tencent"])
def test_v2_config_is_closed_and_binds_explicit_provider(tmp_path, monkeypatch, provider):
    control, directory, config = config_fixture(tmp_path, monkeypatch)
    config["relay"].update(contract="monitor-local-quote-relay-config/v2", provider=provider)
    config["config_sha256"] = hashlib.sha256(control.encode(config["relay"])).hexdigest()
    (directory / "config.json").write_bytes(control.encode(config))
    _, actual = relay.admit_config(control, directory, directory / "config.json")
    assert actual["relay"]["provider"] == provider


@pytest.mark.parametrize(
    "contract,provider,extra",
    [
        ("monitor-efinance-relay-config/v1", "tencent", False),
        ("monitor-local-quote-relay-config/v2", None, False),
        ("monitor-local-quote-relay-config/v2", "other", False),
        ("monitor-local-quote-relay-config/v2", True, False),
        ("monitor-local-quote-relay-config/v2", "tencent", True),
    ],
)
def test_provider_is_never_defaulted_for_v2_or_injected_into_v1(
    tmp_path, monkeypatch, contract, provider, extra
):
    control, directory, config = config_fixture(tmp_path, monkeypatch)
    config["relay"]["contract"] = contract
    if provider is not None:
        config["relay"]["provider"] = provider
    if extra:
        config["relay"]["endpoint"] = "https://another.invalid/"
    config["config_sha256"] = hashlib.sha256(control.encode(config["relay"])).hexdigest()
    (directory / "config.json").write_bytes(control.encode(config))
    with pytest.raises((relay.RelayRejected, control.ControlError)):
        relay.admit_config(control, directory, directory / "config.json")


@pytest.mark.parametrize(
    "retry,seconds",
    [
        (None, 300),
        ("bad", 300),
        ("0", 300),
        ("20", 300),
        (" 900 ", 900),
        ("Thu, 26 Nov 2026 12:45:00 GMT", 900),
        ("Thu, 26 Nov 2026 12:00:00 GMT", 300),
    ],
)
def test_429_respects_retry_after_without_permanent_denial_or_internal_retry(retry, seconds):
    headers = {} if retry is None else {"Retry-After": retry}
    value, opener, captures = transport(Response(b"actual limit", 429, headers))
    ticks = [1234.0]
    value.monotonic = lambda: ticks[0]
    value.begin_batch()
    with pytest.raises(relay.RelayRejected, match="RATE_LIMITED"):
        sdk_call(value)
    value.finish_batch(None, "INTRADAY_SOURCE_RATE_LIMITED")
    assert not value.blocked and value.next_attempt == 1234 + seconds
    assert value.retry_at == (NOW + timedelta(seconds=seconds)).isoformat()
    ticks[0] += seconds - 0.001
    with pytest.raises(relay.RelayRejected, match="RATE_LIMITED"):
        value.begin_batch()
    assert len(opener.calls) == 1
    ticks[0] += 0.002
    value.begin_batch()
    assert value.retry_at is None and len(opener.calls) == 1
    assert captures.saved[0][1]["failure_category"] == "http"


def test_nonzero_provider_rc_and_bad_json_are_invalid_not_network_or_permanent_denial():
    for body in [b'{"rc":1}', b"<html>bad json</html>"]:
        value, opener, captures = transport(Response(body))
        value.begin_batch()
        with pytest.raises(relay.RelayRejected, match="BODY_REJECTED"):
            sdk_call(value)
        value.finish_batch(None, "EFINANCE_BODY_REJECTED")
        assert not value.blocked and len(opener.calls) == 1
        assert captures.saved[0][1]["failure_category"] == "body"
        assert relay.public_error("EFINANCE_BODY_REJECTED") == "INTRADAY_SOURCE_INVALID"


@pytest.mark.parametrize(
    "code,expected",
    [
        ("EFINANCE_NETWORK_UNAVAILABLE", "INTRADAY_SOURCE_UNAVAILABLE"),
        ("EFINANCE_HTTP_UNAVAILABLE", "INTRADAY_SOURCE_UNAVAILABLE"),
        ("EFINANCE_BODY_REJECTED", "INTRADAY_SOURCE_INVALID"),
        ("INTRADAY_SOURCE_CLOCK_INVALID", "INTRADAY_SOURCE_CLOCK_INVALID"),
        ("INTRADAY_SOURCE_STALE", "INTRADAY_SOURCE_STALE"),
        ("EFINANCE_UPSTREAM_DENIED", "INTRADAY_SOURCE_DENIED"),
        ("INTRADAY_SOURCE_RATE_LIMITED", "INTRADAY_SOURCE_RATE_LIMITED"),
        ("ARBITRARY_PRIVATE_CANARY", "INTRADAY_SOURCE_INVALID"),
    ],
)
def test_http_exposes_only_closed_backend_reasons(code, expected):
    def fail():
        raise relay.RelayRejected(code)

    handler = object.__new__(relay.handler_for(SimpleNamespace(fetch=fail)))
    handler.path, handler.headers = "/api/v1/quotes", Message()
    replies = []
    handler.reply = lambda status, body: replies.append((status, body))
    handler.do_GET()
    assert replies == [(503, {"detail": {"code": expected}})]


def test_latest_summary_is_bounded_private_metadata_and_original_captures_stay_immutable(
    tmp_path, monkeypatch
):
    control = relay.load_control()

    def private(path, *, create=False):
        if create:
            path.mkdir()
        assert path.is_dir()
        return path

    monkeypatch.setattr(control, "_private", private)
    captures = relay.CaptureStore(
        control, tmp_path, {"run_id": "a" * 32, "config_sha256": "b" * 64}
    )
    value = relay.BoundedSDKTransport(
        None,
        captures,
        opener=Opener(error=OSError("SECRET_CANARY")),
        clock=lambda: NOW,
        monotonic=lambda: 0,
        read_timeout=lambda *args: None,
    )
    originals = None
    for number in range(6):
        value.monotonic = lambda number=number: float(number * 300)
        value.clock = lambda number=number: NOW + timedelta(seconds=number * 300)
        value.begin_batch()
        with pytest.raises(relay.RelayRejected):
            sdk_call(value)
        value.finish_batch(None, "EFINANCE_NETWORK_UNAVAILABLE")
        files = {
            str(path.relative_to(tmp_path)): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in (tmp_path / "captures").glob("*/observation.json")
        }
        if number == 3:
            originals = files
        if number > 3:
            assert files == originals
    raw = (tmp_path / "summary.json").read_bytes()
    summary = json.loads(raw)
    assert summary["attempts"] == summary["failures"] == 6 and summary["successes"] == 0
    assert summary["last_error_code"] == "INTRADAY_SOURCE_UNAVAILABLE"
    assert summary["failure_category"] == "network"
    assert summary["last_attempt_at"] == (NOW + timedelta(seconds=1500)).isoformat()
    assert summary["last_success_at"] is summary["last_received_at"] is None
    assert b"SECRET" not in raw and b"quotes" not in raw and b"price" not in raw
    assert len(raw) < 4096 and len(list((tmp_path / "captures").iterdir())) == 4
    assert not list(tmp_path.glob("*.pending"))
    with pytest.raises(relay.RelayRejected):
        captures.summary(dict(summary, raw_quote="SECRET"))
    assert (tmp_path / "summary.json").read_bytes() == raw


def test_summary_keeps_original_last_success_after_a_later_bad_source_response(
    tmp_path, monkeypatch
):
    control = relay.load_control()

    def private(path, *, create=False):
        if create:
            path.mkdir()
        return path

    monkeypatch.setattr(control, "_private", private)
    store = relay.CaptureStore(control, tmp_path)
    value, opener, _ = transport(Response(tencent_body()), clock=TENCENT_NOW)
    value.captures = store
    provider = relay.TencentProvider(value)
    provider.fetch()
    first = json.loads((tmp_path / "summary.json").read_bytes())
    assert first["successes"] == 1 and first["last_success_at"] == TENCENT_NOW.isoformat()
    value.monotonic = lambda: 1534
    value.clock = lambda: TENCENT_NOW + timedelta(seconds=300)
    opener.response = Response(b"bad encoding: \x81")
    with pytest.raises(relay.RelayRejected, match="SOURCE_INVALID"):
        provider.fetch()
    second = json.loads((tmp_path / "summary.json").read_bytes())
    assert second["last_success_at"] == first["last_success_at"]
    assert second["last_received_at"] == (TENCENT_NOW + timedelta(seconds=300)).isoformat()
    assert second["successes"] == second["failures"] == 1
    assert second["failure_category"] == "body"
    assert second["last_error_code"] == "INTRADAY_SOURCE_INVALID"
    assert "1485" not in json.dumps(second) and "4.129" not in json.dumps(second)


def test_failed_summary_replace_preserves_old_bytes_and_one_pending_original(tmp_path, monkeypatch):
    control = relay.load_control()
    monkeypatch.setattr(control, "_private", lambda path, **kwargs: path)
    store = relay.CaptureStore(control, tmp_path)
    value = {
        "provider": "tencent",
        "attempts": 1,
        "successes": 0,
        "failures": 1,
        "last_attempt_at": TENCENT_NOW.isoformat(),
        "last_received_at": None,
        "last_success_at": None,
        "last_error_code": "INTRADAY_SOURCE_UNAVAILABLE",
        "last_http_status": None,
        "blocked": False,
        "retry_at": None,
        "failure_layers": [],
        "failure_category": "network",
    }
    store.summary(value)
    original = (tmp_path / "summary.json").read_bytes()

    def fail(*args):
        raise PermissionError("PRIVATE_SHARING_CANARY")

    monkeypatch.setattr(relay.os, "replace", fail)
    with pytest.raises(PermissionError):
        store.summary(dict(value, attempts=2, failures=2))
    with pytest.raises(FileExistsError):
        store.summary(dict(value, attempts=3, failures=3))
    assert (tmp_path / "summary.json").read_bytes() == original
    assert len(list(tmp_path.glob("*.pending"))) == 1
    assert "PRIVATE" not in (tmp_path / "summary.pending").read_text(encoding="utf8")


def test_sdk_frame_exception_still_classifies_original_invalid_source_clock():
    body = source_body(day=20261125)
    value, _, captures = transport(Response(body))

    def latest(*args, **kwargs):
        sdk_call(value)
        raise ValueError("PRIVATE_PANDAS_ERROR")

    provider = relay.Provider(
        value, SimpleNamespace(stock=SimpleNamespace(get_latest_quote=latest)), SimpleNamespace()
    )
    with pytest.raises(relay.RelayRejected, match="CLOCK_INVALID"):
        provider.fetch()
    assert captures.saved[0][1]["failure_category"] == "clock"
    assert captures.saved[0][1]["error_code"] == "INTRADAY_SOURCE_CLOCK_INVALID"


@pytest.fixture
def cadence_case(tmp_path):
    """Synthetic clocks/files only; no SDK, socket, service or retained profile."""
    root = tmp_path / "TEST-profile"
    actual_control = relay.load_control() if os.name == "nt" else None
    if actual_control is not None:
        actual_control._private(root, create=True)
    else:
        root.mkdir()
    current = SimpleNamespace(wall=NOW, mono=10**12)
    held, stores = set(), []

    def private(path, *, create=False):
        path = Path(path)
        if create:
            path.mkdir()
        assert path.is_dir() and not path.is_symlink()
        return path

    def unlinked(path):
        assert not Path(path).is_symlink()
        return path

    control = actual_control or SimpleNamespace(
        _private=private,
        _unlinked=unlinked,
        _same_path=lambda a, b: Path(a).absolute() == Path(b).absolute(),
    )

    class Lease:
        def __init__(self, _control, path):
            relay.require(path not in held)
            held.add(path)
            self.path = path

        def close(self):
            held.remove(self.path)

    def open_store(**options):
        store = relay.CadenceStore(
            control,
            options.pop("directory", root / "source-cadence"),
            profile_root=root,
            provider=options.pop("provider", "tencent"),
            clock=lambda: current.wall,
            monotonic_ns=lambda: current.mono,
            lease_factory=Lease,
            **options,
        )
        stores.append(store)
        return store

    def advance(seconds, *, wall=True, mono=True):
        delta = timedelta(seconds=seconds)
        if wall:
            current.wall += delta
        if mono:
            current.mono += relay.CadenceStore._duration_ns(delta)

    yield SimpleNamespace(
        root=root,
        directory=root / "source-cadence",
        current=current,
        open=open_store,
        advance=advance,
        control=control,
        held=held,
    )
    for store in stores:
        if store.lease is not None:
            store.close()


def cadence_transport(case, store, *, response=None, error=None):
    opener = Opener(response=response or Response(tencent_body()), error=error)
    transport = relay.BoundedTransport(
        None,
        Captures(),
        opener=opener,
        clock=lambda: case.current.wall,
        monotonic=lambda: case.current.mono / 10**9,
        read_timeout=lambda *_args: None,
        cadence=store,
    )
    return relay.TencentProvider(transport), opener


def test_cadence_first_activation_waits_full_300_and_never_imports_a_quote(cadence_case):
    case = cadence_case
    store = case.open()
    provider, opener = cadence_transport(case, store)
    for seconds in (0, 299):
        case.advance(seconds)
        with pytest.raises(relay.RelayRejected, match="SAMPLING_WAIT"):
            provider.fetch()
    assert not opener.calls
    assert provider.transport.raw is provider.transport.received_at is None
    assert provider.transport.last_success_at is None
    case.advance(1)
    store.check("tencent")
    raw = store.journal_path.read_bytes()
    assert b"quote_at" not in raw and b"price" not in raw and b"received_at" not in raw


def test_cadence_restart_has_new_epoch_and_inherits_budget_without_comparing_old_mono(cadence_case):
    case = cadence_case
    first = case.open()
    case.advance(300)
    identity, _ = first.reserve("tencent")
    first.finish(identity, 200)
    original = first.journal_path.read_bytes()
    epoch = first.epoch
    first.close()
    case.advance(10)
    case.current.mono = 0  # A new OS/activation epoch must not compare old QPC values.
    second = case.open()
    assert second.epoch != epoch
    with pytest.raises(relay.RelayRejected, match="SAMPLING_WAIT"):
        second.check("tencent")
    case.advance(299)
    with pytest.raises(relay.RelayRejected, match="SAMPLING_WAIT"):
        second.check("tencent")
    case.advance(1)
    second.check("tencent")
    assert second.journal_path.read_bytes().startswith(original)


def test_cadence_timeout_is_settled_but_next_generation_still_waits_300(cadence_case):
    case = cadence_case
    store = case.open()
    case.advance(300)
    provider, opener = cadence_transport(case, store, error=TimeoutError("PRIVATE"))
    with pytest.raises(relay.RelayRejected, match="NETWORK_UNAVAILABLE"):
        provider.fetch()
    assert len(opener.calls) == 1 and store.pending is None and store.count == 3
    store.close()
    restarted = case.open()
    provider, opener = cadence_transport(case, restarted)
    with pytest.raises(relay.RelayRejected, match="SAMPLING_WAIT"):
        provider.fetch()
    assert not opener.calls
    case.advance(300)
    restarted.check("tencent")


@pytest.mark.parametrize("status", [401, 403, 407, 451])
def test_cadence_denied_latch_survives_generation_and_does_not_call_source(cadence_case, status):
    case = cadence_case
    store = case.open()
    case.advance(300)
    provider, opener = cadence_transport(case, store, response=Response(b"refused", status))
    with pytest.raises(relay.RelayRejected, match="UPSTREAM_DENIED"):
        provider.fetch()
    assert len(opener.calls) == 1 and store.blocked and store.pending is None
    store.close()
    case.advance(3600)
    second = case.open()
    provider, opener = cadence_transport(case, second)
    with pytest.raises(relay.RelayRejected, match="UPSTREAM_DENIED"):
        provider.fetch()
    assert not opener.calls


@pytest.mark.parametrize("retry,seconds", [("900", 900), (None, 300)])
def test_cadence_429_inherits_absolute_retry_and_monotonic_budget(cadence_case, retry, seconds):
    case = cadence_case
    store = case.open()
    case.advance(300)
    headers = {} if retry is None else {"Retry-After": retry}
    provider, _ = cadence_transport(case, store, response=Response(b"limited", 429, headers))
    with pytest.raises(relay.RelayRejected, match="RATE_LIMITED"):
        provider.fetch()
    cutoff = case.current.wall + timedelta(seconds=seconds)
    assert store.retry_at == cutoff.isoformat()
    store.close()
    second = case.open()
    assert second.retry_at == cutoff.isoformat()
    case.advance(seconds, mono=False)  # A forward wall-clock step cannot spend elapsed budget.
    with pytest.raises(relay.RelayRejected, match="SAMPLING_WAIT"):
        second.check("tencent")
    case.advance(seconds, wall=False)
    second.check("tencent")


@pytest.mark.parametrize("clock", ["wall", "mono"])
def test_cadence_same_epoch_clock_backwards_latches_halt_across_restart(cadence_case, clock):
    case = cadence_case
    store = case.open()
    case.advance(10)
    with pytest.raises(relay.RelayRejected, match="SAMPLING_WAIT"):
        store.check("tencent")
    if clock == "wall":
        case.current.wall -= timedelta(seconds=1)
    else:
        case.current.mono -= 1
    with pytest.raises(relay.RelayRejected, match="CADENCE_UNCONFIRMED"):
        store.check("tencent")
    store.close()
    case.advance(1000)
    second = case.open()
    with pytest.raises(relay.RelayRejected, match="CADENCE_UNCONFIRMED"):
        second.check("tencent")


def test_cadence_unsettled_attempt_cannot_be_cleared_by_restart(cadence_case):
    case = cadence_case
    store = case.open()
    case.advance(300)
    store.reserve("tencent")  # Crash after durable intent, with unknown response/restrictions.
    store.close()
    case.advance(3600)
    second = case.open()
    provider, opener = cadence_transport(case, second)
    with pytest.raises(relay.RelayRejected, match="CADENCE_UNCONFIRMED"):
        provider.fetch()
    assert not opener.calls


def test_cadence_intent_write_failure_never_requests_or_retries_unknown_append(
    cadence_case, monkeypatch
):
    case = cadence_case
    store = case.open()
    case.advance(300)
    original = (store.directory / "head.json").read_bytes()
    replace = relay.os.replace
    monkeypatch.setattr(
        relay.os, "replace", lambda *_args: (_ for _ in ()).throw(OSError("PRIVATE"))
    )
    provider, opener = cadence_transport(case, store)
    with pytest.raises(relay.RelayRejected, match="CADENCE_UNCONFIRMED"):
        provider.fetch()
    assert not opener.calls and (store.directory / "head.json").read_bytes() == original
    journal = store.journal_path.read_bytes()
    with pytest.raises(relay.RelayRejected, match="CADENCE_UNCONFIRMED"):
        provider.fetch()
    assert store.journal_path.read_bytes() == journal
    store.close()
    monkeypatch.setattr(relay.os, "replace", replace)
    with pytest.raises(relay.RelayRejected, match="CADENCE_UNCONFIRMED"):
        case.open()


def test_cadence_unknown_restriction_write_cannot_clear_a_received_denial(
    cadence_case, monkeypatch
):
    case = cadence_case
    store = case.open()
    case.advance(300)
    replace = relay.os.replace
    publications = []

    def fail_restriction(source, target):
        publications.append(source)
        if len(publications) == 2:
            raise OSError("TEST restriction checkpoint unknown")
        return replace(source, target)

    monkeypatch.setattr(relay.os, "replace", fail_restriction)
    provider, opener = cadence_transport(case, store, response=Response(b"refused", 403))
    with pytest.raises(relay.RelayRejected, match="CADENCE_UNCONFIRMED"):
        provider.fetch()
    assert len(opener.calls) == 1 and provider.transport.blocked and store.failed
    journal = store.journal_path.read_bytes()
    assert b'"restriction":"denied"' in journal
    store.close()
    monkeypatch.setattr(relay.os, "replace", replace)
    with pytest.raises(relay.RelayRejected, match="CADENCE_UNCONFIRMED"):
        case.open()
    assert store.journal_path.read_bytes() == journal


@pytest.mark.parametrize(
    "damage", ["head", "tail", "gap", "pending", "oversize", "duplicate", "torn", "extra_tail"]
)
def test_cadence_bounded_replay_rejects_unknown_history_without_repair(cadence_case, damage):
    case = cadence_case
    store = case.open()
    case.advance(300)
    token, _ = store.reserve("tencent")
    store.finish(token, 200)
    store.close()
    journal = case.directory / "journal.jsonl"
    lines = journal.read_bytes().splitlines(keepends=True)
    if damage == "head":
        (case.directory / "head.json").write_bytes(b"{}")
    elif damage == "tail":
        journal.write_bytes(b"".join(lines[:-1]))
    elif damage == "gap":
        journal.write_bytes(lines[0] + lines[2])
    elif damage == "pending":
        (case.directory / "record.pending").write_bytes(b"UNKNOWN")
    elif damage == "oversize":
        (case.directory / "head.json").write_bytes(b"x" * (relay.CADENCE_CAP + 1))
    elif damage == "duplicate":
        (case.directory / "head.json").write_bytes(b'{"contract":"a","contract":"b"}')
    elif damage == "torn":
        journal.write_bytes(b"".join(lines)[:-1])
    else:
        journal.write_bytes(b"".join(lines) + b"UNKNOWN\n")
    originals = {str(p): p.read_bytes() for p in case.directory.rglob("*") if p.is_file()}
    with pytest.raises(relay.RelayRejected, match="CADENCE_UNCONFIRMED"):
        case.open()
    assert originals == {str(p): p.read_bytes() for p in case.directory.rglob("*") if p.is_file()}


def test_cadence_fixed_profile_provider_and_symbols_cannot_be_retargeted(cadence_case):
    case = cadence_case
    store = case.open()
    with pytest.raises(relay.RelayRejected):
        case.open()  # An existing OS producer lease must not be adopted.
    store.close()
    for options in (
        {"provider": "efinance"},
        {"symbols": ["1.600519"]},
        {"directory": case.root / "other"},
    ):
        with pytest.raises(relay.RelayRejected):
            case.open(**options)


def test_expanded_activation_preserves_original_quota_binding_and_complete_journal_prefix(
    cadence_case,
):
    case = cadence_case
    first = case.open()
    old_epoch = first.epoch
    original_binding = (case.directory / "binding.json").read_bytes()
    original_key = first.source_key
    prefix = first.journal_path.read_bytes()
    first.close()
    case.advance(100)
    expanded = case.open(symbols=EXPANDED_SYMBOLS, selection_version=2)
    assert (case.directory / "binding.json").read_bytes() == original_binding
    assert expanded.source_key == original_key and expanded.epoch != old_epoch
    raw = expanded.journal_path.read_bytes()
    assert raw[: len(prefix)] == prefix
    activation = json.loads(raw.splitlines()[-1])
    assert activation["contract"] == "monitor-source-cadence-record/v2"
    assert activation["requested_symbols"] == EXPANDED_SYMBOLS
    assert activation["not_before"] == (case.current.wall + timedelta(seconds=300)).isoformat()
    with pytest.raises(relay.RelayRejected, match="SAMPLING_WAIT"):
        expanded.check("tencent")
    case.advance(299)
    with pytest.raises(relay.RelayRejected, match="SAMPLING_WAIT"):
        expanded.check("tencent")
    case.advance(1)
    expanded.check("tencent")
    assert b'"kind":"attempt"' not in raw
    with pytest.raises(relay.RelayRejected):
        case.open(symbols=EXPANDED_SYMBOLS, selection_version=2)
    expanded.close()
    # Reverting the requested selection still replays v2 under the same quota,
    # then starts a new full cooldown; it does not overwrite its past selection.
    narrowed = case.open()
    assert narrowed.source_key == original_key
    assert narrowed.journal_path.read_bytes().startswith(raw)
    assert narrowed.active_symbols == relay.SYMBOLS
    with pytest.raises(relay.RelayRejected, match="SAMPLING_WAIT"):
        narrowed.check("tencent")


@pytest.mark.parametrize(
    "restriction,status,delay",
    [("denied", 403, 0), ("rate_limited", 429, 900), ("pending", None, 0)],
)
def test_expanding_symbols_never_clears_durable_denial_retry_or_unknown_attempt(
    cadence_case, restriction, status, delay
):
    case = cadence_case
    old = case.open()
    case.advance(300)
    attempt, _ = old.reserve("tencent")
    if restriction != "pending":
        old.restrict(
            attempt,
            status,
            retry_at=(case.current.wall + timedelta(seconds=delay)).isoformat() if delay else None,
        )
    old_prefix = old.journal_path.read_bytes()
    old.close()
    expanded = case.open(symbols=EXPANDED_SYMBOLS, selection_version=2)
    assert expanded.journal_path.read_bytes().startswith(old_prefix)
    case.advance(300)
    with pytest.raises(
        relay.RelayRejected, match="UPSTREAM_DENIED|RATE_LIMITED|CADENCE_UNCONFIRMED"
    ):
        expanded.check("tencent")
    if restriction == "rate_limited":
        assert expanded.retry_at == (NOW + timedelta(seconds=1200)).isoformat()
        case.advance(600)
        expanded.check("tencent")


def test_expanded_transport_must_match_the_activated_selection_before_any_http(cadence_case):
    case = cadence_case
    store = case.open(symbols=EXPANDED_SYMBOLS, selection_version=2)
    transport = relay.BoundedTransport(None, Captures(), cadence=store)
    with pytest.raises(relay.RelayRejected):
        relay.TencentProvider(transport)
    assert transport.attempts == 0


def test_dynamic_candidates_change_only_at_natural_budgeted_attempts_without_new_epoch(
    cadence_case, candidate_case
):
    case, selection = cadence_case, candidate_case
    old = case.open()
    prefix = old.journal_path.read_bytes()
    binding = (case.directory / "binding.json").read_bytes()
    old.close()
    store = case.open(selection_version=2, dynamic_selection=True)
    epoch = store.epoch
    selector = relay.CandidateSelection(
        selection.control, selection.reference, clock=lambda: case.current.wall
    )
    opener = Opener()
    transport = relay.BoundedTransport(
        None,
        Captures(),
        opener=opener,
        cadence=store,
        clock=lambda: case.current.wall,
        monotonic=lambda: case.current.mono / 10**9,
        read_timeout=lambda *_: None,
    )
    provider = relay.TencentProvider(transport, selection=selector)
    first = [*relay.SYMBOLS, "1.600000"]
    second = [*relay.SYMBOLS, "1.601398"]

    def response_for(symbols):
        rows = [
            row for row in expanded_tencent_rows() if row[0] in relay.tencent_selection(symbols)[1]
        ]
        for _, fields in rows:
            fields[30] = case.current.wall.astimezone(relay.CHINA).strftime("%Y%m%d%H%M%S")
        return Response(tencent_body(rows))

    selection.manifest(symbols=first, at=case.current.wall)
    with pytest.raises(relay.RelayRejected, match="SAMPLING_WAIT"):
        provider.fetch()
    assert not opener.calls
    for index, symbols in enumerate((first, second, relay.SYMBOLS)):
        case.advance(300)
        selection.manifest(
            symbols=symbols,
            at=case.current.wall,
            analysis_id=f"{index + 10:064x}",
            **({"valid_until": case.current.wall.isoformat()} if index == 2 else {}),
        )
        opener.response = response_for(symbols)
        assert len(provider.fetch()["quotes"]) == len(symbols)
        assert opener.calls[-1][0].full_url == relay.tencent_url(symbols)
        with pytest.raises(relay.RelayRejected, match="SAMPLING_WAIT"):
            provider.fetch()
    assert store.epoch == epoch and len(opener.calls) == 3
    assert store.journal_path.read_bytes().startswith(prefix)
    assert (case.directory / "binding.json").read_bytes() == binding
    records = [json.loads(line) for line in store.journal_path.read_bytes().splitlines()]
    attempts = [r for r in records if r["kind"] == "attempt"]
    assert [r["requested_symbols"] for r in attempts] == [first, second, relay.SYMBOLS]
    assert all(r["contract"] == "monitor-source-cadence-record/v2" for r in attempts)
    assert all(
        int(b["monotonic_ns"]) - int(a["monotonic_ns"]) >= 300 * 10**9
        for a, b in zip(attempts[:-1], attempts[1:], strict=True)
    )
    assert transport.captures.saved[0][1]["candidate_selection"]["status"] == "current"
    assert transport.captures.saved[-1][1]["candidate_selection"]["status"] == "expired"
    store.close()
    restarted = case.open(selection_version=2, dynamic_selection=True)
    assert restarted.source_key == store.source_key and restarted.epoch != epoch
    with pytest.raises(relay.RelayRejected, match="SAMPLING_WAIT"):
        restarted.check("tencent")


def test_bad_dynamic_manifest_never_reserves_attempt_or_calls_network(cadence_case, candidate_case):
    case, selection = cadence_case, candidate_case
    store = case.open(selection_version=2, dynamic_selection=True)
    case.advance(300)
    selection.manifest(at=case.current.wall, symbols=[*relay.SYMBOLS, "0.000001"])
    selector = relay.CandidateSelection(
        selection.control, selection.reference, clock=lambda: case.current.wall
    )
    opener = Opener()
    transport = relay.BoundedTransport(None, Captures(), cadence=store, opener=opener)
    provider = relay.TencentProvider(transport, selection=selector)
    prefix = store.journal_path.read_bytes()
    with pytest.raises(relay.RelayRejected):
        provider.fetch()
    assert not opener.calls and transport.attempts == 0
    assert store.journal_path.read_bytes() == prefix


@pytest.mark.parametrize(
    "mutate",
    [
        lambda r: r.update(contract="monitor-source-cadence-record/v1"),
        lambda r: r.update(requested_symbols=["1.600519"]),
        lambda r: r.update(provider="tencent"),
        lambda r: r.update(kind="attempt"),
    ],
)
def test_v2_activation_schema_and_selection_are_closed(cadence_case, mutate):
    case = cadence_case
    store = case.open(symbols=EXPANDED_SYMBOLS, selection_version=2)
    value = json.loads(store.journal_path.read_bytes().splitlines()[0])
    # Use a fresh pure replay object at the original start, without rewriting
    # the original file or publishing a new checkpoint.
    state = relay.CadenceStore.__new__(relay.CadenceStore)
    state.binding, state.source_key = store.binding, store.source_key
    state.count, state.tail, state.epoch = 0, None, None
    state.not_before = state.last_wall = state.last_mono = None
    state.blocked, state.pending, state.halt = False, None, None
    mutate(value)
    with pytest.raises(relay.RelayRejected):
        state._apply(value)


def test_cadence_head_tamper_and_capacity_never_overwrite_old_history(cadence_case, monkeypatch):
    case = cadence_case
    store = case.open()
    case.advance(300)
    monkeypatch.setattr(relay, "CADENCE_BYTES", store.total)
    provider, opener = cadence_transport(case, store)
    original = (store.directory / "head.json").read_bytes()
    with pytest.raises(relay.RelayRejected, match="CADENCE_UNCONFIRMED"):
        provider.fetch()
    assert not opener.calls and (store.directory / "head.json").read_bytes() == original


def test_cadence_changed_head_fails_before_io_and_is_not_replaced(cadence_case):
    case = cadence_case
    store = case.open()
    case.advance(300)
    path = store.directory / "head.json"
    changed = b'{"changed":"TEST"}'
    path.write_bytes(changed)
    provider, opener = cadence_transport(case, store)
    with pytest.raises(relay.RelayRejected, match="CADENCE_UNCONFIRMED"):
        provider.fetch()
    assert not opener.calls and path.read_bytes() == changed


def test_cadence_denial_survives_a_refusal_body_timeout(cadence_case):
    case = cadence_case
    store = case.open()
    case.advance(300)

    class Refusal(Response):
        def read1(self, _size):
            raise TimeoutError("TEST body did not arrive")

    provider, opener = cadence_transport(case, store, response=Refusal(b"body", 403))
    with pytest.raises(relay.RelayRejected, match="UPSTREAM_DENIED"):
        provider.fetch()
    assert len(opener.calls) == 1 and store.blocked and store.pending is None
    store.close()
    case.advance(3600)
    with pytest.raises(relay.RelayRejected, match="UPSTREAM_DENIED"):
        case.open().check("tencent")


def test_cadence_cli_is_opt_in_and_never_passes_unknown_directory_to_warm_import(
    tmp_path, monkeypatch, capsys
):
    directory = tmp_path / "TEST-profile/runs" / ("a" * 32) / "relay"
    directory.mkdir(parents=True)
    monkeypatch.setattr(relay, "load_control", lambda: object())
    monkeypatch.setattr(
        relay,
        "admit_config",
        lambda *_args: (directory, {"relay": {"outbound_proxy": None, "provider": "tencent"}}),
    )
    seen = []
    monkeypatch.setattr(
        relay, "warm_provider", lambda *args, **kwargs: seen.append(kwargs) or object()
    )
    monkeypatch.setattr(relay, "serve", lambda *_args: None)
    assert relay.main(["--control-dir", "TEST", "--config", "TEST"]) == 0
    assert seen == [{}]
    assert (
        relay.main(
            [
                "--control-dir",
                "TEST",
                "--config",
                "TEST",
                "--cadence-dir",
                str(tmp_path / "other"),
            ]
        )
        == 3
    )
    assert seen == [{}]
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err == "EFINANCE_RELAY_UNCONFIRMED\n"


def test_v4_cli_requires_original_cadence_and_passes_explicit_dynamic_binding(
    tmp_path, monkeypatch, capsys
):
    directory = tmp_path / "TEST-profile/runs" / ("a" * 32) / "relay"
    directory.mkdir(parents=True)
    reference = {"root": str(tmp_path / "TEST-opportunities"), "config_sha256": "a" * 64}
    config = {
        "contract": relay.DYNAMIC_CONFIG,
        "provider": "tencent",
        "outbound_proxy": None,
        "symbols": list(relay.SYMBOLS),
        "candidate_selection": reference,
    }
    seen = []
    control = object()
    monkeypatch.setattr(relay, "load_control", lambda: control)
    monkeypatch.setattr(relay, "admit_config", lambda *_: (directory, {"relay": config}))

    class Store:
        def __init__(self, actual, path, **options):
            assert actual is control
            assert Path(path) == directory.parent.parent.parent / "source-cadence"
            assert options["provider"] == "tencent" and options["symbols"] == relay.SYMBOLS
            assert options["selection_version"] == 2 and options["dynamic_selection"] is True
            self.closed = False

        def __enter__(self):
            return self

        def __exit__(self, *_):
            self.closed = True

    class Selector:
        def __init__(self, actual, binding):
            assert actual is control and binding == reference

    def warm(proxy, captures, provider, **options):
        assert proxy is None and provider == "tencent"
        assert isinstance(options["selection"], Selector)
        assert isinstance(options["cadence"], Store) and not options["cadence"].closed
        assert options["symbols"] == relay.SYMBOLS
        seen.append(options["cadence"])
        return object()

    monkeypatch.setattr(relay, "CadenceStore", Store)
    monkeypatch.setattr(relay, "CandidateSelection", Selector)
    monkeypatch.setattr(relay, "warm_provider", warm)
    monkeypatch.setattr(relay, "serve", lambda *_: None)
    assert relay.main(["--control-dir", "TEST", "--config", "TEST"]) == 3
    assert not seen
    assert (
        relay.main(
            [
                "--control-dir",
                "TEST",
                "--config",
                "TEST",
                "--cadence-dir",
                str(directory.parent.parent.parent / "source-cadence"),
            ]
        )
        == 0
    )
    assert len(seen) == 1 and seen[0].closed
    assert capsys.readouterr().err == "EFINANCE_RELAY_UNCONFIRMED\n"


@pytest.mark.skipif(os.name != "nt", reason="Actual private Windows cadence lease CLI wiring")
def test_cadence_cli_explicit_enable_keeps_lease_until_normal_serve_return(
    cadence_case, monkeypatch, capsys
):
    case = cadence_case
    directory = case.root / "runs" / ("a" * 32) / "relay"
    directory.mkdir(parents=True)
    monkeypatch.setattr(relay, "load_control", lambda: case.control)
    monkeypatch.setattr(
        relay,
        "admit_config",
        lambda *_args: (directory, {"relay": {"outbound_proxy": None, "provider": "tencent"}}),
    )
    seen = []

    def warm(_proxy, _captures, provider, *, cadence):
        assert provider == "tencent" and cadence.lease.handle is not None
        with pytest.raises(relay.RelayRejected, match="SAMPLING_WAIT"):
            cadence.check("tencent")
        seen.append(cadence)
        return SimpleNamespace(transport=SimpleNamespace(cadence=cadence))

    def serve(_control, _directory, _launch, provider):
        assert provider.transport.cadence is seen[0]
        assert not seen[0].journal.closed

    monkeypatch.setattr(relay, "warm_provider", warm)
    monkeypatch.setattr(relay, "serve", serve)
    assert (
        relay.main(
            [
                "--control-dir",
                "TEST",
                "--config",
                "TEST",
                "--cadence-dir",
                str(case.directory),
            ]
        )
        == 0
    )
    assert len(seen) == 1 and seen[0].lease is seen[0].journal is None
    captured = capsys.readouterr()
    assert captured.out == captured.err == ""


def synthetic_cadence_history(store, *, attempts, padded=False):
    """Independent TEST journal bytes, not a real attempt or a production writer."""
    first = json.loads(store.journal_path.read_bytes().splitlines()[0])
    store.close()
    parts, previous, total, tail_offset = [], None, 0, 0

    def add(value):
        nonlocal previous, total, tail_offset
        value = dict(value, sequence=len(parts), previous_sha256=previous)
        raw = relay.encode(value)
        if padded:
            assert len(raw) <= 2047
            raw = raw.ljust(2047, b" ")
        line = raw + b"\n"
        parts.append(line)
        previous = hashlib.sha256(raw).hexdigest()
        tail_offset, total = total, total + len(line)

    add(first)
    for attempt in range(attempts):
        wall = NOW + timedelta(seconds=(attempt + 1) * 300)
        mono = 10**12 + (attempt + 1) * 300 * 10**9
        for offset, kind in enumerate(("attempt", "restriction")):
            value = {
                "contract": "monitor-source-cadence-record/v1",
                "source_key": first["source_key"],
                "kind": kind,
                "epoch": first["epoch"],
                "recorded_at": wall.isoformat(),
                "monotonic_ns": str(mono),
                "attempt_id": f"{attempt:032x}",
                "not_before": (wall + timedelta(seconds=300)).isoformat() if offset == 0 else None,
            }
            if offset:
                value.update(restriction="none", http_status=200)
            add(value)
    latest = NOW + timedelta(seconds=attempts * 300)
    if padded:
        latest += timedelta(seconds=300)
        add(
            {
                "contract": "monitor-source-cadence-record/v1",
                "source_key": first["source_key"],
                "kind": "activation",
                "epoch": "f" * 32,
                "recorded_at": latest.isoformat(),
                "monotonic_ns": "0",
                "not_before": (latest + timedelta(seconds=300)).isoformat(),
            }
        )
    store.journal_path.write_bytes(b"".join(parts))
    (store.directory / "head.json").write_bytes(
        relay.encode(
            {
                "contract": "monitor-source-cadence-head/v1",
                "source_key": first["source_key"],
                "sequence": len(parts) - 1,
                "record_sha256": previous,
                "journal_bytes": total,
                "tail_offset": tail_offset,
            }
        )
    )
    return latest, total, len(parts)


def test_cadence_three_day_journal_startup_and_constant_request_reads(cadence_case, monkeypatch):
    case = cadence_case
    store = case.open()
    latest, _, records = synthetic_cadence_history(store, attempts=900)
    case.current.wall = latest
    case.current.mono = 0
    started = time.perf_counter()
    current = case.open()
    elapsed = time.perf_counter() - started
    assert elapsed < 30 and records == 1801 and current.count == 1802
    print(f"TEST three-day journal: original_records={records}, startup_seconds={elapsed:.6f}")
    case.advance(300)
    original_read, reads = current._read, []

    def record_read(path):
        reads.append(path)
        return original_read(path)

    monkeypatch.setattr(current, "_read", record_read)
    journal, journal_reads = current.journal, []

    class CountingJournal:
        def __getattr__(self, name):
            return getattr(journal, name)

        def read(self, size):
            assert 0 < size <= relay.CADENCE_CAP + 1
            journal_reads.append(size)
            return journal.read(size)

        def readline(self, _size):
            pytest.fail("A request must not replay the historical journal")

    monkeypatch.setattr(current, "journal", CountingJournal())
    token, _ = current.reserve("tencent")
    current.finish(token, 200)
    assert len(reads) <= 6 and len(journal_reads) <= 4
    assert all(path.name in {"binding.json", "head.json"} for path in reads)


def test_cadence_full_64mib_journal_validates_under_30s_and_blocks_without_rewrite(
    cadence_case, monkeypatch
):
    case = cadence_case
    store = case.open()
    latest, total, records = synthetic_cadence_history(store, attempts=16383, padded=True)
    assert total == 64 * 1024 * 1024 == relay.CADENCE_BYTES and records == 32768
    original = hashlib.sha256(store.journal_path.read_bytes()).hexdigest()
    head = (store.directory / "head.json").read_bytes()
    case.current.wall, case.current.mono = latest, 0
    actual_load, admitted = relay.CadenceStore._load, []

    def observe_load(current):
        actual_load(current)
        admitted.append((current.count, current.total))

    monkeypatch.setattr(relay.CadenceStore, "_load", observe_load)
    started = time.perf_counter()
    with pytest.raises(relay.RelayRejected, match="CADENCE_UNCONFIRMED"):
        case.open()
    elapsed = time.perf_counter() - started
    assert elapsed < 30
    assert admitted == [(32768, relay.CADENCE_BYTES)]
    assert hashlib.sha256(store.journal_path.read_bytes()).hexdigest() == original
    assert (store.directory / "head.json").read_bytes() == head
    assert not (store.directory / "record.pending").exists()
    print(
        f"TEST full journal: bytes={total}, original_records={records}, "
        f"startup_seconds={elapsed:.6f}"
    )


@pytest.mark.skipif(os.name != "nt", reason="Actual Windows exclusive source-state handle")
def test_cadence_native_lease_blocks_another_process_and_releases_normally(tmp_path):
    control = relay.load_control()
    path = tmp_path / "TEST-source.lock"
    script = (
        "import importlib.util,sys;"
        "s=importlib.util.spec_from_file_location('relay', "
        f"{str(Path(relay.__file__).absolute())!r});"
        "m=importlib.util.module_from_spec(s);s.loader.exec_module(m);"
        "c=m.load_control();"
        "\ntry:\n l=m.CadenceLease(c,m.Path(sys.argv[1]))\nexcept m.RelayRejected:\n sys.exit(7)\n"
        "l.close()\n"
    )
    lease = relay.CadenceLease(control, path)
    try:
        denied = subprocess.run(
            [relay.sys.executable, "-I", "-B", "-c", script, str(path)],
            capture_output=True,
            timeout=10,
        )
        assert denied.returncode == 7 and denied.stdout == denied.stderr == b""
    finally:
        lease.close()
    allowed = subprocess.run(
        [relay.sys.executable, "-I", "-B", "-c", script, str(path)], capture_output=True, timeout=10
    )
    assert allowed.returncode == 0 and allowed.stdout == allowed.stderr == b""
