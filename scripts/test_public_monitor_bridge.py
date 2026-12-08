"""Pure guards plus actual owned loopback TCP with closed DTOs, never a live source."""

import contextlib
import hashlib
import http.client
import http.server
import importlib.util
import json
import os
import socket
import sys
import threading
import urllib.error
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

SPEC = importlib.util.spec_from_file_location(
    "public_bridge_under_test", Path(__file__).with_name("public_monitor_bridge.py")
)
bridge = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = bridge
SPEC.loader.exec_module(bridge)
ORIGIN = "https://example.github.io"


def empty():
    # Freeze the original v2 fixture; new backend defaults must not silently
    # upgrade this legacy bridge compatibility check.
    return {
        "contract": "intraday-monitor/v2",
        "checked_at": datetime.now(UTC).isoformat(),
        "quote_status": "unconfigured",
        "fresh_until": None,
        "poll_interval_seconds": 60,
        "source_id": None,
        "last_error_code": None,
        "instruments": [],
        "rules": [],
        "alerts": [],
        "alert_limit": 50,
        "has_more_alerts": False,
        "collection_interval_seconds": 300,
        "time_policy": "five-minute-snapshot/v1",
        "last_success_at": None,
        "next_expected_check_at": None,
        "snapshot_expires_at": None,
        "availability": "unconfigured",
    }


def clock_skew_empty():
    return dict(
        empty(),
        contract="intraday-monitor/v3",
        time_policy="five-minute-snapshot-skew60/v1",
        max_future_skew_seconds=60,
    )


@contextlib.contextmanager
def serving(reader):
    server = bridge.BoundedServer(("127.0.0.1", 0), reader, ORIGIN)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
    thread.start()
    try:
        yield server.server_port
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        assert not thread.is_alive()


def request(port, path="/api/v1/monitor", *, method="GET", headers=None, body=None):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        connection.request(method, path, body=body, headers=headers or {})
        response = connection.getresponse()
        return response.status, dict(response.getheaders()), response.read()
    finally:
        connection.close()


class Reader:
    def __init__(self, value=None, fail=False):
        self.calls, self.fail = 0, fail
        self.body = bridge.encode(empty() if value is None else value)

    def read(self):
        self.calls += 1
        if self.fail:
            raise ValueError("private postgresql://credential and upstream runtime")
        return self.body


def assert_headers(headers):
    assert headers["Cache-Control"] == "no-store"
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert headers["Referrer-Policy"] == "no-referrer"
    assert headers["Content-Security-Policy"] == "default-src 'none'; frame-ancestors 'none'"
    assert "Server" not in headers and "Set-Cookie" not in headers
    assert "Access-Control-Allow-Credentials" not in headers


def test_actual_closed_loopback_shared_read_has_exact_body_and_cors_without_auth():
    reader = Reader()
    with serving(reader) as port:
        code, headers, body = request(port, headers={"Origin": ORIGIN})
        assert code == 200 and body == reader.body
        assert headers["Access-Control-Allow-Origin"] == ORIGIN
        assert_headers(headers)
        assert request(port)[0] == 200
        code, headers, body = request(port, "/health")
        assert json.loads(body) == {
            "contract": "public-monitor-health/v1",
            "status": "alive",
            "read_only": True,
        }
        assert code == 200 and reader.calls == 2


@pytest.mark.parametrize(
    "method,path,status",
    [
        ("POST", "/api/v1/monitor", 405),
        ("HEAD", "/health", 405),
        ("PURGE", "/api/v1/monitor", 405),
        ("PUT", "/api/v1/monitor", 405),
        ("GET", "/api/v1/monitor/rules", 404),
        ("POST", "/api/v1/monitor/rules", 404),
        ("GET", "/api/v1/runtime", 404),
        ("GET", "/api/v1/accounts", 404),
        ("GET", "/api/v1/monitor?private=x", 422),
        ("GET", "/api/v1/%6donitor", 404),
    ],
)
def test_actual_tcp_write_private_path_query_and_unknown_verb_never_reads(method, path, status):
    reader = Reader()
    with serving(reader) as port:
        code, headers, body = request(port, path, method=method)
        assert code == status and reader.calls == 0
        assert_headers(headers)
        if method != "HEAD":
            assert set(json.loads(body)) == {"detail"} and b"Python" not in body


@pytest.mark.parametrize(
    "origin", ["null", "https://evil.example", ORIGIN + "/", "http://example.github.io"]
)
def test_wrong_origin_denied_without_source_or_private_read(origin):
    reader = Reader()
    with serving(reader) as port:
        code, headers, _ = request(port, headers={"Origin": origin})
        assert code == 403 and reader.calls == 0
        assert "Access-Control-Allow-Origin" not in headers


def test_duplicate_origin_and_bad_http_have_static_json_not_html():
    reader = Reader()
    with serving(reader) as port:
        for packet in (
            b"GET /api/v1/monitor HTTP/1.1\r\nHost: localhost\r\n"
            b"Origin: https://example.github.io\r\nOrigin: https://example.github.io\r\n\r\n",
            b"GET /api/v1/monitor HTTP/9.9\r\nHost: localhost\r\n\r\n",
        ):
            with socket.create_connection(("127.0.0.1", port), timeout=5) as client:
                client.sendall(packet)
                response = b""
                while block := client.recv(8192):
                    response += block
            head, body = response.split(b"\r\n\r\n", 1)
            assert b"Server:" not in head and b"no-store" in head and b"nosniff" in head
            assert set(json.loads(body)) == {"detail"} and b"Python" not in body
        assert reader.calls == 0


def test_only_exact_get_preflight_and_no_cached_success_after_failure():
    reader = Reader()
    with serving(reader) as port:
        code, headers, body = request(
            port,
            method="OPTIONS",
            headers={"Origin": ORIGIN, "Access-Control-Request-Method": "GET"},
        )
        assert code == 204 and body == b"" and headers["Access-Control-Allow-Methods"] == "GET"
        assert (
            request(
                port,
                method="OPTIONS",
                headers={"Origin": ORIGIN, "Access-Control-Request-Method": "POST"},
            )[0]
            == 405
        )
        assert request(port)[0] == 200
        reader.fail = True
        code, headers, body = request(port)
        assert code == 503 and b"private" not in body and b"postgresql" not in body
        assert "instruments" not in json.loads(body)
        assert_headers(headers)


def test_bounded_tcp_concurrency_returns_static_busy_and_drains_original_requests():
    entered, release = threading.Barrier(5), threading.Event()

    class Blocking(Reader):
        def read(self):
            entered.wait(timeout=5)
            assert release.wait(timeout=5)
            return self.body

    with serving(Blocking()) as port:
        results = []
        threads = [threading.Thread(target=lambda: results.append(request(port))) for _ in range(4)]
        for t in threads:
            t.start()
        entered.wait(timeout=5)
        try:
            code, headers, body = request(port, "/health")
            assert code == 503 and json.loads(body)["detail"]["code"] == "PUBLIC_BRIDGE_BUSY"
            assert_headers(headers)
        finally:
            release.set()
            for t in threads:
                t.join(timeout=5)
        assert len(results) == 4 and all(v[0] == 200 for v in results)


@pytest.mark.parametrize(
    "bad",
    [b'{"a":1,"a":2}', b'{"a":NaN}', b"", b"[]" * bridge.CAP],
    ids=["duplicate", "constant", "empty", "oversized"],
)
def test_strict_json_boundary(bad):
    with pytest.raises(ValueError):
        bridge.strict_json(bad)


def test_deadline_is_never_renewed_and_expired_history_without_price_is_allowed():
    at = datetime.now(UTC)
    value = {
        "checked_at": (at - timedelta(seconds=1)).isoformat(),
        "collection_interval_seconds": 300,
        "poll_interval_seconds": 60,
    }
    admission = {"earliest_active_until": None, "earliest_snapshot_expires_at": None}
    bridge.deadlines(value, admission, at)
    for key in admission:
        bad = dict(admission, **{key: at.isoformat()})
        with pytest.raises(bridge.Rejected):
            bridge.deadlines(value, bad, at)
    with pytest.raises(bridge.Rejected):
        bridge.deadlines(
            dict(value, checked_at=(at + timedelta(seconds=1)).isoformat()), admission, at
        )
    with pytest.raises(bridge.Rejected):
        bridge.deadlines(
            dict(value, checked_at=(at - timedelta(seconds=11)).isoformat()), admission, at
        )


def runtime_value(config):
    return {
        "contract": "local-runtime/v2",
        "scope": "api_process",
        "schema_revision": "0051_intraday_monitor",
        **{
            k: config[k]
            for k in (
                "source_fingerprint",
                "database_target_fingerprint",
                "access_policy_fingerprint",
            )
        },
        "api_instance_id": str(uuid4()),
        "started_at": (datetime.now(UTC) - timedelta(seconds=2)).isoformat().replace("+00:00", "Z"),
    }


@pytest.fixture
def pipeline(monkeypatch):
    config = {
        "upstream_binding_sha256": "d" * 64,
        "upstream_port": 9999,
        "source_id": "tencent-local-monitor-v1",
        "instrument_ids": ["ETF:SH.510300", "STOCK:SH.600519"],
        "source_fingerprint": "a" * 64,
        "database_target_fingerprint": "b" * 64,
        "access_policy_fingerprint": "c" * 64,
    }
    holder = SimpleNamespace(
        expected={
            "host_created_at": (datetime.now(UTC) - timedelta(seconds=4)).isoformat(),
            "roles": {"host": {"pid": 123}},
        },
        current=runtime_value(config),
        calls=[],
        closed=[],
    )
    monkeypatch.setattr(
        bridge,
        "upstream_binding",
        lambda _: SimpleNamespace(root=Path("D:/owned"), effective_document={}),
    )
    monkeypatch.setattr(bridge, "upstream_seal", lambda *_: config["upstream_binding_sha256"])
    monkeypatch.setattr(
        bridge.host,
        "read_run",
        lambda _: [None, None, None, {"supervision_id": "sup", "generation_id": "gen"}],
    )
    monkeypatch.setattr(bridge.stability, "identity", lambda *_: deepcopy(holder.expected))
    monkeypatch.setattr(bridge.stability, "native_snapshot", lambda *_: None)

    class Native:
        def __init__(self, pid):
            self.cleanup_confirmed = False

        def __enter__(self):
            return self

        def __exit__(self, *_):
            self.cleanup_confirmed = True
            holder.closed.append(True)

    monkeypatch.setattr(bridge.control, "NativeProcess", Native)

    def read(port, path):
        holder.calls.append((port, path))
        return bridge.encode(holder.current if path.endswith("runtime") else empty())

    monkeypatch.setattr(bridge, "http_get", read)
    reader = bridge.Reader.__new__(bridge.Reader)
    reader.binding = bridge.Binding(Path("D:/owned-bridge"), config, "seal")
    reader.validator = SimpleNamespace(
        validate=lambda _: {"earliest_active_until": None, "earliest_snapshot_expires_at": None}
    )
    return reader, holder


def test_fixed_pipeline_checks_runtime_before_and_after_and_accepts_next_legal_generation(pipeline):
    reader, holder = pipeline
    first = reader.read()
    old = holder.current["api_instance_id"]
    holder.current = runtime_value(reader.binding.config)
    assert holder.current["api_instance_id"] != old
    assert (
        json.loads(reader.read())["contract"]
        == json.loads(first)["contract"]
        == "intraday-monitor/v2"
    )
    assert [path for _, path in holder.calls] == [
        "/api/v1/runtime",
        "/api/v1/monitor",
        "/api/v1/runtime",
    ] * 2
    assert holder.closed == [True, True]


@pytest.mark.parametrize(
    "bad",
    ["instance", "source", "target", "access", "extra", "generation", "historical_instrument"],
)
def test_midread_instance_or_foreign_identity_never_becomes_shared_fresh(
    pipeline, monkeypatch, bad
):
    reader, holder = pipeline
    original = bridge.http_get

    def read(port, path):
        result = original(port, path)
        if len(holder.calls) == 2:
            if bad == "instance":
                holder.current["api_instance_id"] = str(uuid4())
            elif bad == "source":
                holder.current["source_fingerprint"] = "e" * 64
            elif bad == "target":
                holder.current["database_target_fingerprint"] = "e" * 64
            elif bad == "access":
                holder.current["access_policy_fingerprint"] = "e" * 64
            elif bad == "extra":
                holder.current["private"] = "leak"
            elif bad == "generation":
                holder.expected["changed"] = True
            else:
                value = empty()
                value["rules"] = [{"instrument_id": "STOCK:SH.OTHER"}]
                result = bridge.encode(value)
        return result

    monkeypatch.setattr(bridge, "http_get", read)
    with pytest.raises(ValueError):
        reader.read()
    assert holder.closed == [True]


@pytest.fixture
def historical_scope(tmp_path):
    """Owned empty SQLite permission fixture; no real source or stock facts."""
    from laicai.market import opportunities_runtime as runtime
    from laicai.market import opportunities_service as service
    from laicai.market import opportunities_store as store

    root = tmp_path / "owned-TEST-history-policy"
    store.initialize(root)
    document = b"TEST publication decision only, not an actual provider licence."
    permission = {
        "contract": "opportunities-use-review/v1",
        "source_id": runtime.SOURCE_ID,
        "decision": "approved",
        "local_analysis": True,
        "public_display": True,
        "reviewed_at": (datetime.now(UTC) - timedelta(minutes=5)).isoformat(),
        "reviewer": "TEST operator",
        "scope": "stock_daily_screening",
        "note": "Pure permission test; no provider permissions or real data are asserted.",
        "documents": [
            {
                "name": "test.txt",
                "source_uri": "https://example.invalid/test",
                "sha256": hashlib.sha256(document).hexdigest(),
                "bytes": len(document),
            }
        ],
    }

    def register(**changes):
        value = permission | changes
        return service.register_review(root, value, {"test.txt": document}, operator_approved=True)

    receipt = register()
    configuration = {
        "contract": runtime.CONTRACT,
        "root": str(root),
        "source_id": runtime.SOURCE_ID,
        "review_id": receipt["review_id"],
        "universe": "sse50",
        "collect_after_local": "18:30",
        "collection_enabled": False,
    }
    raw = bridge.encode(configuration)
    (root / "runtime.json").write_bytes(raw)
    reference = {"root": str(root), "config_sha256": hashlib.sha256(raw).hexdigest()}
    upstream = SimpleNamespace(
        effective_document={
            "opportunities": reference,
            "relay": {
                "contract": "monitor-local-quote-relay-config/v4",
                "provider": "tencent",
                "candidate_selection": reference,
            },
        }
    )
    config = {
        "source_id": "tencent-local-monitor-v1",
        "instrument_ids": ["STOCK:SH.600519", "ETF:SH.510300"],
    }
    return SimpleNamespace(upstream=upstream, config=config, register=register, root=root)


def historical_monitor():
    at = datetime.now(UTC)
    triggered = at - timedelta(minutes=10)
    rule = {
        "id": str(uuid4()),
        "version": 1,
        "instrument_id": "STOCK:SH.601288",
        "side": "buy",
        "direction": "cross_above",
        "threshold": "5.10",
        "enabled": True,
        "created_at": (triggered - timedelta(minutes=5)).isoformat(),
        "updated_at": (triggered - timedelta(minutes=5)).isoformat(),
    }
    alert = {
        "id": "a" * 64,
        "rule_id": rule["id"],
        "instrument_id": rule["instrument_id"],
        "name": "TEST historical stock",
        "side": "buy",
        "direction": "cross_above",
        "threshold": "5.10",
        "price": "5.11",
        "triggered_at": triggered.isoformat(),
        "quote_at": triggered.isoformat(),
        "valid_until": (triggered + timedelta(seconds=180)).isoformat(),
        "source_id": "tencent-local-monitor-v1",
        "quote_id": "b" * 64,
        "previous_quote_id": "c" * 64,
        "rule_version": 1,
        "active": False,
        "time_policy": "five-minute-snapshot-skew60/v1",
    }
    value = clock_skew_empty()
    value.update(rules=[rule], alerts=[alert])
    return value


def base_closed_monitor_with_history():
    """A closed DTO fixture, not an observed market session or real price."""
    value = historical_monitor()
    at = datetime.now(UTC)
    quoted = at - timedelta(seconds=1)
    value.update(
        checked_at=at.isoformat(),
        quote_status="ready",
        source_id="tencent-local-monitor-v1",
        last_success_at=at.isoformat(),
        next_expected_check_at=(at + timedelta(seconds=300)).isoformat(),
        snapshot_expires_at=(at + timedelta(seconds=330)).isoformat(),
        availability="scheduled",
        instruments=[
            {
                "instrument_id": instrument,
                "name": "TEST original instrument",
                "last_price": None,
                "previous_close": None,
                "quote_at": quoted.isoformat(),
                "received_at": at.isoformat(),
                "fresh_until": (quoted + timedelta(seconds=180)).isoformat(),
                "snapshot_expires_at": (at + timedelta(seconds=330)).isoformat(),
                "availability": "closed",
                "reason": "INTRADAY_MARKET_CLOSED",
                "clock_policy": "source-clock-skew-60s/v1",
                "last_known_quote": None,
            }
            for instrument in ("STOCK:SH.600519", "ETF:SH.510300")
        ],
    )
    return value


def test_dynamic_pool_exit_preserves_original_history_without_granting_current_quote_membership(
    historical_scope,
):
    scope = historical_scope
    value = base_closed_monitor_with_history()
    original = bridge.encode(value)
    quote_ids = set(scope.config["instrument_ids"])
    bridge.validate_monitor_history(value, scope.config, scope.upstream, quote_ids)
    assert bridge.encode(value) == original
    assert value["alerts"][0]["instrument_id"] not in quote_ids
    assert value["alerts"][0]["active"] is False


@pytest.mark.parametrize(
    "identity",
    [
        "STOCK:SZ.000001",
        "ETF:SH.510500",
        "TEST:SH.601288",
        "STOCK:SH.000001",
        "STOCK:SH.60128X",
    ],
)
def test_dynamic_historical_scope_never_expands_to_test_etf_shenzhen_or_unknown_asset(
    historical_scope, identity
):
    scope = historical_scope
    value = historical_monitor()
    value["rules"][0]["instrument_id"] = identity
    with pytest.raises(bridge.Rejected):
        bridge.validate_monitor_history(
            value, scope.config, scope.upstream, set(scope.config["instrument_ids"])
        )


@pytest.mark.parametrize(
    "change",
    ["source", "active_without_quote", "legacy_config", "review_denied", "review_local_only"],
)
def test_historical_membership_does_not_bypass_source_current_binding_or_public_review(
    historical_scope, change
):
    scope = historical_scope
    value = historical_monitor()
    if change == "source":
        value["alerts"][0]["source_id"] = "efinance-eastmoney-local-v1"
    elif change == "active_without_quote":
        value["alerts"][0]["active"] = True
    elif change == "legacy_config":
        scope.upstream.effective_document["relay"]["contract"] = (
            "monitor-local-quote-relay-config/v3"
        )
    elif change == "review_denied":
        scope.register(decision="denied", local_analysis=False, public_display=False)
    else:
        scope.register(public_display=False)
    with pytest.raises(bridge.Rejected):
        bridge.validate_monitor_history(
            value, scope.config, scope.upstream, set(scope.config["instrument_ids"])
        )


def test_dynamic_history_permission_is_metadata_only_and_current_quote_members_stay_narrow(
    historical_scope, monkeypatch
):
    from laicai.market import opportunities_service as service

    scope = historical_scope
    monkeypatch.setattr(
        service, "_record", lambda *_: pytest.fail("History scope must not replay daily bars")
    )
    assert bridge.historical_publication_enabled(scope.config, scope.upstream) is True
    scope.register(public_display=False)
    assert bridge.historical_publication_enabled(scope.config, scope.upstream) is False


def test_reader_retains_pool_exit_history_but_rejects_its_return_as_a_current_instrument(
    pipeline, historical_scope, monkeypatch
):
    reader, holder = pipeline
    scope = historical_scope
    scope.upstream.root = Path("D:/owned")
    monkeypatch.setattr(bridge, "upstream_binding", lambda _: scope.upstream)
    original = bridge.http_get
    value = base_closed_monitor_with_history()

    def read(port, path):
        raw = original(port, path)
        return bridge.encode(value) if path == "/api/v1/monitor" else raw

    monkeypatch.setattr(bridge, "http_get", read)
    body = reader.read()
    assert body == bridge.encode(value)
    with serving(reader) as port:
        status, headers, actual = request(port, headers={"Origin": ORIGIN})
    assert status == 200 and actual == body
    assert headers["Access-Control-Allow-Origin"] == ORIGIN
    value["instruments"] = [{"instrument_id": value["rules"][0]["instrument_id"]}]
    with pytest.raises(bridge.Rejected):
        reader.read()


def test_public_review_withdrawn_midread_cannot_use_the_earlier_history_permission(
    pipeline, historical_scope, monkeypatch
):
    reader, holder = pipeline
    scope = historical_scope
    scope.upstream.root = Path("D:/owned")
    monkeypatch.setattr(bridge, "upstream_binding", lambda _: scope.upstream)
    original = bridge.http_get
    value = base_closed_monitor_with_history()

    def read(port, path):
        raw = original(port, path)
        if len(holder.calls) == 3:
            scope.register(public_display=False)
        return bridge.encode(value) if path == "/api/v1/monitor" else raw

    monkeypatch.setattr(bridge, "http_get", read)
    with pytest.raises(bridge.Rejected):
        reader.read()
    assert holder.closed == [True]


def test_desired_stopped_returns_before_current_source_or_upstream_admission(monkeypatch, tmp_path):
    calls = []
    binding = bridge.Binding(tmp_path, {}, "seal")

    def load(root, *, current=True):
        calls.append(current)
        assert current is False
        return binding

    monkeypatch.setattr(bridge, "load", load)
    monkeypatch.setattr(bridge, "desired", lambda _: "stopped")
    monkeypatch.setattr(bridge, "upstream_binding", lambda *_: pytest.fail("upstream"))
    assert bridge.run(tmp_path) == {"status": "desired_stopped"}
    assert calls == [False]


@pytest.mark.parametrize("version", [2, 3])
def test_actual_node_parser_is_closed_and_does_not_need_any_source_or_database(
    monkeypatch, version
):
    import shutil

    node = shutil.which("node")
    assert node
    monkeypatch.setenv("NODE_OPTIONS", "--require BRIDGE_MUST_NOT_INHERIT_NODE_OPTIONS")
    monkeypatch.setenv("NODE_PATH", "BRIDGE_MUST_NOT_INHERIT_NODE_PATH")
    parser = bridge.REPO / "frontend/src/monitor/monitor-contract.ts"
    package = json.loads(
        (bridge.REPO / "frontend/node_modules/typescript/package.json").read_bytes()
    )
    config = {
        "node": node,
        "dependency_seals": {str(parser): bridge.file_sha(parser)},
        "typescript_version": package["version"],
    }
    if version == 3:
        config.update(
            contract="public-monitor-bridge-config/v2",
            schema_revision="0052_intraday_clock_skew",
            monitor_contract="intraday-monitor/v3",
        )
    validator = bridge.Validator(config)
    try:
        result = validator.validate(bridge.encode(empty() if version == 2 else clock_skew_empty()))
        assert (
            result["monitor_contract"] == f"intraday-monitor/v{version}"
            and result["quote_status"] == "unconfigured"
        )
        if version == 3:
            admitted = validator.validate(bridge.encode(base_closed_monitor_with_history()))
            assert admitted["quote_status"] == "ready"
        with pytest.raises(bridge.Rejected):
            validator.validate(bridge.encode(clock_skew_empty() if version == 2 else empty()))
        with pytest.raises(bridge.Rejected):
            validator.validate(b'{"contract":"TEST:forbidden"}')
    finally:
        validator.drain()


def test_schema_is_bound_to_the_explicit_bridge_version_not_current_backend_default():
    old = {
        "contract": "public-monitor-bridge-config/v1",
        "source_fingerprint": "a" * 64,
        "database_target_fingerprint": "b" * 64,
        "access_policy_fingerprint": "c" * 64,
    }
    new = dict(
        old,
        contract="public-monitor-bridge-config/v2",
        schema_revision="0052_intraday_clock_skew",
        monitor_contract="intraday-monitor/v3",
    )
    created = (datetime.now(UTC) - timedelta(seconds=4)).isoformat()
    original = runtime_value(old)
    upgraded = dict(original, schema_revision="0052_intraday_clock_skew")
    assert bridge.runtime(original, old, created) == original
    assert bridge.runtime(upgraded, new, created) == upgraded
    for value, config in [(original, new), (upgraded, old)]:
        with pytest.raises(bridge.Rejected):
            bridge.runtime(value, config, created)
    for bad in [
        dict(new, schema_revision="0051_intraday_monitor"),
        dict(new, monitor_contract="intraday-monitor/v2"),
        dict(old, schema_revision="0052_intraday_clock_skew"),
        dict(new, schema_revision="0053_unapproved"),
    ]:
        with pytest.raises(bridge.Rejected):
            bridge.configured_versions(bad)


@pytest.mark.parametrize(
    "contract,kind,schema,accepted",
    [
        ("monitor-deployment/v4", "stock-opportunities", "0052_intraday_clock_skew", True),
        ("monitor-deployment/v4", "schema-relay-upgrade", "0052_intraday_clock_skew", False),
        ("monitor-deployment/v3", "stock-opportunities", "0052_intraday_clock_skew", False),
        ("monitor-deployment/v4", "stock-opportunities", "0051_intraday_monitor", False),
        ("monitor-deployment/v5", "stock-opportunities", "0052_intraday_clock_skew", False),
        ("monitor-deployment/v1", None, "0051_intraday_monitor", True),
        ("monitor-deployment/v2", "static-assets", "0051_intraday_monitor", True),
        ("monitor-deployment/v3", "schema-relay-upgrade", "0052_intraday_clock_skew", True),
        ("monitor-deployment/v2", "static-assets", "0052_intraday_clock_skew", False),
        ("monitor-deployment/v3", "static-assets", "0052_intraday_clock_skew", False),
        ("monitor-deployment/v3", "schema-relay-upgrade", "0053_unapproved", False),
    ],
)
def test_approved_schema_never_infers_schema_upgrade_from_source(contract, kind, schema, accepted):
    binding = SimpleNamespace(
        deployment_document={
            "contract": contract,
            "kind": kind,
            "approved": {"schema_revision": schema},
        }
    )
    if accepted:
        assert bridge.approved_schema(binding) == schema
    else:
        with pytest.raises(bridge.Rejected):
            bridge.approved_schema(binding)


def test_current_empty_tcp_checker_requires_v3_and_cannot_admit_quotes_or_legacy_shape():
    spec = importlib.util.spec_from_file_location(
        "empty_monitor_http_checker", Path(__file__).with_name("verify_public_monitor_http.py")
    )
    checker = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(checker)
    checker.assert_empty_snapshot(clock_skew_empty())
    for bad in [
        empty(),
        dict(clock_skew_empty(), max_future_skew_seconds=61),
        dict(clock_skew_empty(), instruments=[{"last_price": "4.012"}]),
        dict(clock_skew_empty(), source_id="tencent-local-monitor-v1"),
    ]:
        with pytest.raises(AssertionError):
            checker.assert_empty_snapshot(bad)


def test_help_in_new_process_is_inert():
    import subprocess

    result = subprocess.run(
        [sys.executable, "-I", "-B", str(bridge.SCRIPT), "--help"],
        cwd=bridge.REPO,
        capture_output=True,
        check=False,
        timeout=10,
    )
    assert result.returncode == 0 and b"prepare" in result.stdout and not result.stderr


def test_file_seal_rejects_hardlinks_and_keeps_exact_content(tmp_path):
    path = tmp_path / "code.py"
    path.write_bytes(b"original")
    assert bridge.file_sha(path) == bridge.digest(b"original")
    os.link(path, tmp_path / "alias.py")
    with pytest.raises(bridge.Rejected):
        bridge.file_sha(path)


def test_actual_fixed_loopback_upstream_ignores_proxy_and_never_follows_redirect(monkeypatch):
    calls = []

    class Upstream(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            calls.append((self.path, dict(self.headers)))
            if self.path == "/api/v1/runtime":
                self.send_response_only(302)
                self.send_header("Location", "/never-follow")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            body = bridge.encode(empty())
            self.send_response_only(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = http.server.HTTPServer(("127.0.0.1", 0), Upstream)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
    thread.start()
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
    monkeypatch.setenv("NO_PROXY", "")
    try:
        assert (
            json.loads(bridge.http_get(server.server_port, "/api/v1/monitor"))["quote_status"]
            == "unconfigured"
        )
        with pytest.raises(urllib.error.HTTPError):
            bridge.http_get(server.server_port, "/api/v1/runtime")
        assert [p for p, _ in calls] == ["/api/v1/monitor", "/api/v1/runtime"]
        assert all(
            "Origin" not in headers and "Authorization" not in headers and "Cookie" not in headers
            for _, headers in calls
        )
        with pytest.raises(bridge.Rejected):
            bridge.http_get(server.server_port, "/api/v1/accounts")
        assert len(calls) == 2
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
