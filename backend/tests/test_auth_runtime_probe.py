"""Current v2 access/control boundaries with fake native and HTTP readers only."""

import copy
import hashlib
import json
from email.message import Message
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr
from test_local_api_control import protocol as protocol

from laicai.platform import access_control as access
from laicai.platform import config, runtime_identity
from laicai.platform import local_control as control

VERIFIER = "scrypt$v1$" + "1" * 32 + "$" + "2" * 128
OTHER_VERIFIER = "scrypt$v1$" + "3" * 32 + "$" + "4" * 128
KEY = "e" * 64


def settings(**values):
    return config.Settings(
        auth_enabled=True,
        auth_origin="http://127.0.0.1:8055",
        auth_password_hash=SecretStr(VERIFIER),
        **values,
    )


def test_public_policy_is_verifier_independent_but_private_binding_changes():
    first = settings()
    second = first.model_copy(update={"auth_password_hash": SecretStr(OTHER_VERIFIER)})
    assert access.access_policy_fingerprint(first) == access.access_policy_fingerprint(second)
    assert access.access_configuration_fingerprint(
        first
    ) != access.access_configuration_fingerprint(second)
    changed = first.model_copy(update={"auth_origin": "http://127.0.0.1:8056"})
    assert access.access_policy_fingerprint(first) != access.access_policy_fingerprint(changed)


def test_disabled_policy_and_private_binding_ignore_unused_invalid_auth_values():
    normal = config.Settings(auth_enabled=False)
    unused = normal.model_copy(
        update={"auth_origin": "not an origin", "auth_password_hash": SecretStr("invalid unused")}
    )
    assert access.access_policy_fingerprint(normal) == access.access_policy_fingerprint(unused)
    assert access.access_configuration_fingerprint(
        normal
    ) == access.access_configuration_fingerprint(unused)


def test_unconfigured_monitor_preserves_original_private_configuration_hash():
    selected = settings()
    legacy = json.dumps(
        [access.access_policy_fingerprint(selected), VERIFIER],
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode()
    expected = hashlib.sha256(b"laicai-private-access-configuration/v1\0" + legacy).hexdigest()
    assert access.access_configuration_fingerprint(selected) == expected


def test_monitor_configuration_binds_private_startup_without_changing_public_access_policy():
    normal = settings()
    configured = settings(intraday_source_url="http://127.0.0.1:9099/quotes")
    enabled = settings(
        intraday_monitor_enabled=True, intraday_source_url="http://127.0.0.1:9099/quotes"
    )
    other_source = settings(
        intraday_monitor_enabled=True, intraday_source_url="http://127.0.0.1:9098/quotes"
    )
    assert (
        len(
            {
                access.access_configuration_fingerprint(value)
                for value in (normal, configured, enabled, other_source)
            }
        )
        == 4
    )
    assert (
        len(
            {
                access.access_policy_fingerprint(value)
                for value in (normal, configured, enabled, other_source)
            }
        )
        == 1
    )
    summary = access.intraday_configuration_summary(enabled)
    assert summary["intraday_monitor_enabled"] is True
    assert len(summary["intraday_source_fingerprint"]) == 64
    assert "9099" not in json.dumps(summary)


@pytest.mark.parametrize(
    "origin",
    [
        "http://localhost:8055",
        "http://127.0.0.1:8056",
        "https://example.com",
        "https://127.0.0.1:8055",
    ],
)
def test_prepare_rejects_unsupported_auth_target_before_source_or_private_resources(
    monkeypatch, origin
):
    selected = settings().model_copy(update={"auth_origin": origin})
    monkeypatch.setattr(config, "Settings", lambda: selected)
    monkeypatch.setattr(
        runtime_identity, "expected_identity", lambda *a: pytest.fail("unnecessary source scan")
    )
    monkeypatch.setattr(control, "_root", lambda **k: pytest.fail("private root allocated"))
    with pytest.raises(control.ControlError):
        control.prepare(host="127.0.0.1", port=8055)


@pytest.fixture
def protected():
    selected = settings()
    runtime = access.AccessRuntime(selected)
    runtime.bind_probe(
        KEY,
        host="127.0.0.1",
        port=8055,
        configuration_fingerprint=runtime.configuration_fingerprint,
    )
    app = FastAPI()
    for path in (
        "/api/v1/runtime",
        "/api/v1/ready",
        "/api/v1/watchlist",
        "/api/v1/auth/session",
        "/api/v1/backtests/reports/x/export",
    ):
        app.add_api_route(path, lambda: {"served": True}, methods=["GET", "POST", "HEAD"])
    app.add_middleware(access.AccessMiddleware, runtime=runtime)
    return app, runtime


def headers(**extra):
    return {"X-Laicai-Local-Probe": KEY, "Origin": "http://127.0.0.1:8055", **extra}


@pytest.mark.parametrize("path", ["/api/v1/runtime", "/api/v1/ready"])
def test_narrow_machine_auth_requires_key_and_preserves_no_store_without_a_browser_session(
    protected, path
):
    app, runtime = protected
    with TestClient(app, base_url="http://127.0.0.1:8055", client=("127.0.0.1", 12345)) as client:
        assert client.get(path).status_code == 401
        response = client.get(path, headers=headers())
        assert response.status_code == 200 and response.json() == {"served": True}
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["x-content-type-options"] == "nosniff"
        assert "set-cookie" not in response.headers and runtime._sessions == {}
        runtime.clear()
        assert client.get(path, headers=headers()).status_code == 401


@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/watchlist",
        "/api/v1/auth/session",
        "/api/v1/backtests/reports/x/export",
        "/api/v1/runtime?x=1",
        "/api/v1/%72untime",
        "/api/v1//runtime",
    ],
)
def test_probe_key_never_authorizes_another_endpoint_or_altered_raw_target(protected, path):
    app, _ = protected
    with TestClient(app, base_url="http://127.0.0.1:8055", client=("127.0.0.1", 12345)) as client:
        assert client.get(path, headers=headers()).status_code == 401


@pytest.mark.parametrize(
    "extra",
    [
        {"Cookie": "laicai-local-session=" + "a" * 64},
        {"Authorization": "Bearer private"},
        {"X-Laicai-CSRF": "a" * 64},
        {"X-Laicai-Request": "same-origin"},
        {"Forwarded": "proto=http;host=127.0.0.1:8055"},
        {"X-Forwarded-Proto": "http"},
        {"X-Forwarded-Host": "127.0.0.1:8055"},
        {"X-Forwarded-For": "127.0.0.1"},
        {"Host": "localhost:8055"},
        {"Origin": "http://localhost:8055"},
        {"Sec-Fetch-Site": "cross-site"},
        {"X-Laicai-Local-Probe": "f" * 64},
        {"Content-Length": "1"},
        {"Transfer-Encoding": "chunked"},
    ],
)
def test_machine_and_browser_auth_or_forwarded_targets_cannot_be_combined(protected, extra):
    app, _ = protected
    with TestClient(app, base_url="http://127.0.0.1:8055", client=("127.0.0.1", 12345)) as client:
        assert client.get("/api/v1/runtime", headers=headers(**extra)).status_code == 401


@pytest.mark.parametrize("method", ["POST", "HEAD", "OPTIONS"])
def test_control_key_is_get_only(protected, method):
    app, _ = protected
    with TestClient(app, base_url="http://127.0.0.1:8055", client=("127.0.0.1", 12345)) as client:
        assert client.request(method, "/api/v1/ready", headers=headers()).status_code == 401


@pytest.mark.parametrize(
    "peer,origin",
    [
        ("192.0.2.1", "http://127.0.0.1:8055"),
        ("::1", "http://127.0.0.1:8055"),
        ("127.0.0.1", "http://localhost:8055"),
        ("127.0.0.1", "https://127.0.0.1:8055"),
    ],
)
def test_forged_host_or_forwarded_loopback_does_not_replace_actual_asgi_target(
    protected, peer, origin
):
    app, _ = protected
    with TestClient(app, base_url=origin, client=(peer, 12345)) as client:
        assert (
            client.get("/api/v1/runtime", headers=headers(Host="127.0.0.1:8055")).status_code == 401
        )


def test_duplicate_probe_header_is_rejected(protected):
    app, _ = protected
    with TestClient(app, base_url="http://127.0.0.1:8055", client=("127.0.0.1", 12345)) as client:
        response = client.get(
            "/api/v1/runtime",
            headers=[
                ("Origin", "http://127.0.0.1:8055"),
                ("X-Laicai-Local-Probe", KEY),
                ("X-Laicai-Local-Probe", KEY),
            ],
        )
        assert response.status_code == 400


@pytest.fixture
def probe_http(protocol, monkeypatch):
    calls = []

    def read(launch, kind, deadline):
        assert launch["probe_key"] != launch["nonce"] and deadline > 0
        calls.append(kind)
        if kind == "runtime":
            return protocol.controller.value["runtime"]
        return {
            "status": "alive",
            "stage": "M0",
            "database": {"status": "ready", "reason_code": None},
            "collection_enabled": False,
            "simulation_enabled": False,
        }

    monkeypatch.setattr(control, "_probe_http", read)
    return protocol, calls


def test_probe_checks_three_real_route_slots_then_returns_only_the_public_ready_dto(probe_http):
    protocol, calls = probe_http
    result = control.probe(port=8049)
    assert result == protocol.controller.value and calls == ["runtime", "ready", "runtime"]
    launch, _ = control._read(protocol.directory / "launch.json")
    encoded = json.dumps(result)
    assert (
        launch["probe_key"] not in encoded
        and launch["access_configuration_fingerprint"] not in encoded
    )
    assert not (protocol.directory / "STOP").exists()
    assert all(handle.closed for handle in protocol.handles)


@pytest.mark.parametrize("stage", ["before", "after"])
@pytest.mark.parametrize("kind", ["source", "policy", "verifier"])
def test_current_source_policy_or_verifier_changes_reject_reuse_without_stop(
    probe_http, monkeypatch, stage, kind
):
    protocol, calls = probe_http
    if kind == "verifier":
        original = access.access_configuration_fingerprint
        monkeypatch.setattr(
            access,
            "access_configuration_fingerprint",
            lambda selected: "f" * 64 if stage == "before" or calls else original(selected),
        )
    else:
        field = "source_fingerprint" if kind == "source" else "access_policy_fingerprint"
        changed = protocol.expected.model_copy(update={field: "f" * 64})
        monkeypatch.setattr(
            runtime_identity,
            "expected_identity",
            lambda selected: changed if stage == "before" or calls else protocol.expected,
        )
    with pytest.raises(control.ControlError):
        control.probe(port=8049)
    assert calls == ([] if stage == "before" else ["runtime", "ready", "runtime"])
    assert not (protocol.directory / "STOP").exists()


@pytest.mark.parametrize(
    "kind", ["foreign-listener", "server-exit", "runtime-instance", "bad-health", "health-extra"]
)
def test_failed_http_or_native_recheck_never_authorizes_adoption(probe_http, monkeypatch, kind):
    protocol, calls = probe_http
    reader = control._probe_http

    def read(launch, slot, deadline):
        value = copy.deepcopy(reader(launch, slot, deadline))
        if slot == "ready":
            if kind == "foreign-listener":
                protocol.owners = {600}
            elif kind == "server-exit":
                protocol.codes[500] = 0
            elif kind == "bad-health":
                value["database"]["status"] = "unreachable"
            elif kind == "health-extra":
                value["private"] = "must_not_escape"
        elif kind == "runtime-instance":
            value["api_instance_id"] = "00000000-0000-4000-8000-000000000001"
        return value

    monkeypatch.setattr(control, "_probe_http", read)
    with pytest.raises((control.ControlError, ValueError)):
        control.probe(port=8049)
    assert not (protocol.directory / "STOP").exists()


def test_uncontrolled_or_wrongly_bound_app_cannot_receive_private_read_capability(protocol):
    launch = protocol.controller.launch
    runtime = access.AccessRuntime(config.Settings())
    with pytest.raises(ValueError):
        runtime.bind_probe(
            launch["probe_key"], host="127.0.0.1", port=8049, configuration_fingerprint="f" * 64
        )
    assert runtime._probe_key is None


@pytest.fixture
def transport(monkeypatch):
    state = SimpleNamespace(
        clock=0.0,
        timeouts=[],
        reads=0,
        sent=bytearray(),
        chunks=[b'{"ok":true}'],
        delta=0.01,
        closed=False,
        header_fragment_size=None,
        send_limit=11,
    )
    response = SimpleNamespace(status=200, headers=Message())
    for name, value in (
        ("Content-Type", "application/json"),
        ("Cache-Control", "no-store"),
        ("X-Content-Type-Options", "nosniff"),
        ("Content-Length", "11"),
    ):
        response.headers[name] = value

    class Socket:
        def __init__(self, family, kind):
            assert family == control.socket.AF_INET and kind == control.socket.SOCK_STREAM
            self.pending = None

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            state.closed = True

        def settimeout(self, value):
            state.timeouts.append(value)

        def connect(self, target):
            assert target == ("127.0.0.1", 8055)

        def send(self, body):
            count = min(len(body), state.send_limit)
            state.sent.extend(body[:count])
            return count

        def recv(self, limit):
            state.reads += 1
            state.clock += state.delta
            if self.pending is None:
                header = (
                    f"HTTP/1.1 {response.status} OK\r\n"
                    + "".join(f"{key}: {value}\r\n" for key, value in response.headers.raw_items())
                    + "\r\n"
                ).encode("ascii")
                size = state.header_fragment_size or len(header)
                self.pending = [header[i : i + size] for i in range(0, len(header), size)] + list(
                    state.chunks
                )
            if not self.pending:
                return b""
            part = self.pending.pop(0)
            if len(part) > limit:
                self.pending.insert(0, part[limit:])
            return part[:limit]

    monkeypatch.setattr(control.socket, "socket", Socket)
    monkeypatch.setattr(control.time, "monotonic", lambda: state.clock)
    state.response = response
    return state


def test_http_probe_uses_actual_bounded_body_and_key_only_in_request_header(transport):
    transport.header_fragment_size = 7
    value = control._probe_http({"port": 8055, "probe_key": KEY}, "runtime", 9)
    assert value == {"ok": True} and transport.closed
    request = bytes(transport.sent)
    assert request.startswith(b"GET /api/v1/runtime HTTP/1.1\r\nHost: 127.0.0.1:8055\r\n")
    assert b"X-Laicai-Local-Probe: " + KEY.encode() + b"\r\n" in request
    assert KEY.encode() not in request.split(b"\r\n", 1)[0]
    assert max(transport.timeouts) <= 3


@pytest.mark.parametrize(
    "kind",
    [
        "redirect",
        "html",
        "duplicate-content-type",
        "cacheable",
        "no-nosniff",
        "over-limit",
        "truncated",
        "float-json",
        "missing-length",
        "duplicate-length",
        "transfer-encoding",
        "encoding",
        "noncanonical-length",
        "folded-header",
    ],
)
def test_http_probe_rejects_invalid_transport_or_body_without_fallback(transport, kind):
    response = transport.response
    if kind == "redirect":
        response.status = 302
    elif kind == "html":
        response.headers.replace_header("Content-Type", "text/html")
    elif kind == "duplicate-content-type":
        response.headers["Content-Type"] = "application/json"
    elif kind == "cacheable":
        response.headers.replace_header("Cache-Control", "public")
    elif kind == "no-nosniff":
        del response.headers["X-Content-Type-Options"]
    elif kind == "over-limit":
        transport.chunks = [b"x" * 16385]
        response.headers.replace_header("Content-Length", "16385")
    elif kind == "truncated":
        response.headers.replace_header("Content-Length", "100")
    elif kind == "float-json":
        transport.chunks = [b'{"ok":1.5}']
        response.headers.replace_header("Content-Length", "10")
    elif kind == "missing-length":
        del response.headers["Content-Length"]
    elif kind == "duplicate-length":
        response.headers["Content-Length"] = "11"
    elif kind == "transfer-encoding":
        response.headers["Transfer-Encoding"] = "chunked"
    elif kind == "encoding":
        response.headers["Content-Encoding"] = "gzip"
    elif kind == "noncanonical-length":
        response.headers.replace_header("Content-Length", "011")
    elif kind == "folded-header":
        response.headers[" bad"] = "value"
    with pytest.raises((control.ControlError, ValueError)):
        control._probe_http({"port": 8055, "probe_key": KEY}, "runtime", 9)
    assert transport.closed


@pytest.mark.parametrize("phase", ["header", "body"])
def test_dribbled_framing_rechecks_each_recv_against_the_original_three_second_request_budget(
    transport, phase
):
    transport.delta = 0.5
    if phase == "header":
        transport.header_fragment_size = 1
    else:
        transport.chunks = [bytes([v]) for v in b'{"ok":true}']
    with pytest.raises(control.ControlError):
        control._probe_http({"port": 8055, "probe_key": KEY}, "runtime", 9)
    assert transport.reads == 6 and transport.timeouts[-1] == 0.5
    assert transport.closed
