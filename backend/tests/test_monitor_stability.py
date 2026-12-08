"""Closed TEST HTTP and private metadata only; never a live multi-day proof."""

import base64
import copy
import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from laicai.market import intraday_views
from laicai.market import monitor_stability as stability

T0 = datetime(2026, 12, 7, 1, 35, tzinfo=UTC)
SUP, GEN = "b" * 32, "c" * 32


@pytest.fixture
def case(tmp_path, monkeypatch):
    root = tmp_path / ("a" * 32)
    if os.name == "nt":
        stability.control._private(root, create=True)
    else:
        root.mkdir()

        def private(path, *, create=False):
            path = Path(path)
            if create:
                path.mkdir()
            assert path.is_dir()
            return path

        monkeypatch.setattr(stability.control, "_private", private)
        monkeypatch.setattr(stability.control, "_unlinked", lambda path: path)
        monkeypatch.setattr(
            stability, "StoreLease", lambda _path: __import__("contextlib").nullcontext()
        )
    binding = SimpleNamespace(
        root=root,
        deployment_id="d" * 32,
        deployment_seal="d" * 64,
        effective_document={"relay": {"provider": "tencent"}},
        effective_source_hash="e" * 64,
        bootstrap={"local_port": 19001},
    )
    clock = SimpleNamespace(value=T0)
    monkeypatch.setattr(stability, "now", lambda: clock.value)
    native = {
        "pid": 123,
        "parent_pid": 45,
        "created_at_ticks": 100,
        "image": str(Path(os.__file__).absolute().with_suffix(".exe")),
    }
    context = {
        "host_created_at": (T0 - timedelta(seconds=2)).isoformat(),
        "roles": {"host": native},
        "ticket": {"run_id": "f" * 32},
    }
    actual_identity = stability.identity
    monkeypatch.setattr(stability, "identity", lambda *_args: copy.deepcopy(context))
    handles = []

    class Native:
        def __init__(self, pid):
            assert pid == native["pid"]
            self.identity = copy.deepcopy(native)
            self.cleanup_confirmed = False
            handles.append(self)

        def exit_code(self):
            return 259

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            self.cleanup_confirmed = True

    monkeypatch.setattr(stability.control, "NativeProcess", Native)
    monkeypatch.setattr(stability.control, "_listeners", lambda _port: {native["pid"]})
    runtime = {
        "contract": "local-runtime/v2",
        "scope": "api_process",
        "schema_revision": stability.host.profile.REVISION,
        "source_fingerprint": binding.effective_source_hash,
        "database_target_fingerprint": "1" * 64,
        "access_policy_fingerprint": "2" * 64,
        "api_instance_id": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
        "started_at": (T0 - timedelta(seconds=1)).isoformat(),
    }

    def monitor():
        checked = clock.value
        quote, received = checked - timedelta(seconds=5), checked - timedelta(seconds=4)
        value = intraday_views.empty(checked)
        value.update(
            quote_status="ready",
            availability="scheduled",
            source_id="tencent-local-monitor-v1",
            fresh_until=(quote + timedelta(seconds=180)).isoformat(),
            last_success_at=received.isoformat(),
            next_expected_check_at=(received + timedelta(seconds=300)).isoformat(),
            snapshot_expires_at=(received + timedelta(seconds=330)).isoformat(),
            instruments=[
                {
                    "instrument_id": "STOCK:SH.600519",
                    "name": "TEST synthetic quote",
                    "last_price": "1524.50",
                    "previous_close": "1513.00",
                    "quote_at": quote.isoformat(),
                    "received_at": received.isoformat(),
                    "fresh_until": (quote + timedelta(seconds=180)).isoformat(),
                    "snapshot_expires_at": (received + timedelta(seconds=330)).isoformat(),
                    "availability": "snapshot",
                    "reason": None,
                    "clock_policy": "strict-source-clock/v1",
                    "last_known_quote": None,
                }
            ],
        )
        return value

    reads, bodies = [], []
    value = SimpleNamespace(
        binding=binding,
        clock=clock,
        context=context,
        runtime=runtime,
        monitor=monitor,
        reads=reads,
        handles=handles,
        bodies=bodies,
        actual_identity=actual_identity,
        actual_http=stability.http_read,
    )

    def response(port, path):
        assert port == binding.bootstrap["local_port"] and path in stability.PATHS
        reads.append(path)
        body = stability.encode(runtime if path == stability.PATHS[0] else value.monitor())
        bodies.append(body)
        return {
            "contract": "monitor-stability-http/v1",
            "method": "GET",
            "path": path,
            "host": "127.0.0.1",
            "port": port,
            "peer": ["127.0.0.1", port],
            "request_headers": [["Accept", "application/json"]],
            "started_at": clock.value.isoformat(),
            "finished_at": clock.value.isoformat(),
            "status": 200,
            "headers": [["Cache-Control", "no-store"], ["Content-Type", "application/json"]],
            "headers_complete": True,
            "body_complete": True,
            "body_base64": base64.b64encode(body).decode("ascii"),
            "body_bytes": len(body),
            "body_sha256": stability.digest(body),
            "error_code": None,
            "connection_close_confirmed": True,
        }

    value.response = response
    monkeypatch.setattr(stability, "http_read", response)
    return value


def observe(case, **options):
    return stability.observe(case.binding, SUP, GEN, **options)


def saved(receipt):
    return json.loads(Path(receipt["receipt_file"]).read_bytes())


def test_observation_keeps_actual_body_bytes_decimal_clocks_and_native_generation(case):
    receipt = observe(case)
    assert receipt["status"] == "observed"
    value = saved(receipt)
    assert case.reads == list(stability.PATHS)
    assert value["native_handles_closed"] is True and all(h.cleanup_confirmed for h in case.handles)
    assert value["native_before"] == value["native_after"]
    for response, raw in zip(value["http"], case.bodies, strict=True):
        assert base64.b64decode(response["body_base64"], validate=True) == raw
        assert response["body_sha256"] == stability.digest(raw)
    assert b'"last_price":"1524.50"' in case.bodies[1]
    assert receipt["assessment"]["classification"] == "fresh_source_sample"
    report = stability.report(case.binding.root, case.binding.deployment_id)
    assert report["status"] == "pending" and not report["violations"]
    assert len(report["observed_days"]) == 1 and report["observed_days"][0]["observations"] == 1


def legacy_monitor(case):
    value = case.monitor()
    value.pop("max_future_skew_seconds")
    value.update(contract="intraday-monitor/v2", time_policy="five-minute-snapshot/v1")
    for row in value["instruments"]:
        row.pop("clock_policy")
        row.pop("last_known_quote")
    return value


def test_original_schema_retains_strict_v2_observation(case):
    value = legacy_monitor(case)
    case.binding.effective_document["schema_revision"] = "0051_intraday_monitor"
    case.runtime["schema_revision"] = "0051_intraday_monitor"
    case.monitor = lambda: value
    assert observe(case)["assessment"]["classification"] == "fresh_source_sample"


@pytest.mark.parametrize(
    "part", ["contract", "policy", "max", "bool_max", "missing", "strict_future", "future61"]
)
def test_v3_requires_exact_approved_clock_policy(case, part):
    value = case.monitor()
    row = value["instruments"][0]
    if part == "contract":
        value["contract"] = "intraday-monitor/v2"
    elif part == "policy":
        value["time_policy"] = "five-minute-snapshot/v1"
    elif part == "max":
        value["max_future_skew_seconds"] = 61
    elif part == "bool_max":
        value["max_future_skew_seconds"] = True
    elif part == "missing":
        value.pop("max_future_skew_seconds")
    else:
        row["quote_at"] = (
            stability.instant(row["received_at"])
            + timedelta(seconds=61 if part == "future61" else 1)
        ).isoformat()
        if part == "future61":
            row["clock_policy"] = "source-clock-skew-60s/v1"
    case.monitor = lambda: value
    assert observe(case)["assessment"]["violations"]


def test_v3_future60_uses_receipt_deadline_not_future_clock(case):
    value = case.monitor()
    row = value["instruments"][0]
    received = stability.instant(row["received_at"])
    row.update(
        quote_at=(received + timedelta(seconds=60)).isoformat(),
        clock_policy="source-clock-skew-60s/v1",
        fresh_until=(received + timedelta(seconds=180)).isoformat(),
    )
    value["fresh_until"] = row["fresh_until"]
    case.monitor = lambda: value
    assert observe(case)["assessment"]["classification"] == "fresh_source_sample"


def test_original_v2_cannot_gain_skew_authority(case):
    value = legacy_monitor(case)
    value["instruments"][0]["quote_at"] = (
        stability.instant(value["instruments"][0]["received_at"]) + timedelta(seconds=1)
    ).isoformat()
    case.binding.effective_document["schema_revision"] = "0051_intraday_monitor"
    case.runtime["schema_revision"] = "0051_intraday_monitor"
    case.monitor = lambda: value
    assert observe(case)["assessment"]["violations"]


def test_three_days_with_both_windows_never_becomes_automatic_green_and_gaps_are_visible(case):
    for day in range(3):
        for hour in (1, 5):
            case.clock.value = T0.replace(hour=hour) + timedelta(days=day)
            assert observe(case)["status"] == "observed"
    report = stability.report(case.binding.root, case.binding.deployment_id)
    assert len(report["observed_days"]) == 3 and report["observations"] == 6
    assert all(
        day["windows"]["morning"] and day["windows"]["afternoon"] for day in report["observed_days"]
    )
    assert report["clockgaps"] and not report["automatic_verification"]
    assert report["status"] == "pending"


def test_get_rechecks_never_renew_old_quote_or_snapshot_deadlines(case):
    original = case.monitor()
    case.monitor = lambda: dict(original, checked_at=case.clock.value.isoformat())
    first = observe(case)
    case.clock.value += timedelta(seconds=240)
    second = observe(case)
    assert (
        first["assessment"]["clocks"]["last_success_at"]
        == second["assessment"]["clocks"]["last_success_at"]
    )
    assert second["assessment"]["classification"] == "historical_snapshot"
    case.clock.value += timedelta(seconds=100)
    third = observe(case)
    assert third["assessment"]["violations"]
    report = stability.report(case.binding.root, case.binding.deployment_id)
    assert report["observed_days"][0]["observations"] == 1 and report["violations"]


def test_closed_prior_day_quotes_are_separate_and_never_add_a_source_day(case):
    value = case.monitor()
    value.update(fresh_until=None, snapshot_expires_at=None)
    row = value["instruments"][0]
    row.update(
        availability="closed",
        last_price=None,
        previous_close=None,
        quote_at=(T0 - timedelta(days=2)).isoformat(),
        fresh_until=(T0 - timedelta(days=2) + timedelta(seconds=180)).isoformat(),
        reason="INTRADAY_CLOSED",
    )
    case.monitor = lambda: value
    receipt = observe(case)
    assert receipt["assessment"]["classification"] == "closed"
    report = stability.report(case.binding.root, case.binding.deployment_id)
    assert len(report["closed_observations"]) == 1 and report["observed_days"] == []


@pytest.mark.parametrize(
    "code",
    [
        "INTRADAY_SOURCE_UNAVAILABLE",
        "INTRADAY_SOURCE_INVALID",
        "INTRADAY_SOURCE_CLOCK_INVALID",
        "INTRADAY_SOURCE_CLOCK_CONFLICT",
        "INTRADAY_RECEIPT_EXPIRED",
        "INTRADAY_SOURCE_STALE",
        "INTRADAY_SOURCE_DENIED",
        "INTRADAY_SOURCE_RATE_LIMITED",
        "INTRADAY_UNAVAILABLE",
    ],
)
def test_source_failures_and_declared_cooldown_do_not_count_as_success(case, code):
    value = intraday_views.empty(T0)
    value.update(
        quote_status="unavailable",
        availability="unavailable",
        last_error_code=code,
        next_expected_check_at=(T0 + timedelta(seconds=300)).isoformat(),
    )
    case.monitor = lambda: value
    receipt = observe(case, recovery_cooldown_until=(T0 + timedelta(seconds=300)).isoformat())
    assert receipt["assessment"]["classification"] == "source_failure"
    report = stability.report(case.binding.root, case.binding.deployment_id)
    assert report["observed_days"] == [] and len(report["sourceerrors"]) == 1
    assert (
        report["recovery_cooldowns"][0]["provenance"]
        == "supervisor_declared_not_independently_proven"
    )


@pytest.mark.parametrize(
    "change", ["source", "zero", "expiry", "future", "runtime", "closed_price"]
)
def test_invalid_or_foreign_data_is_preserved_but_not_counted(case, change):
    value = case.monitor()
    row = value["instruments"][0]
    if change == "source":
        value["source_id"] = "TEST:foreign-source"
    elif change == "zero":
        row["last_price"] = "0"
    elif change == "expiry":
        row["snapshot_expires_at"] = (T0 + timedelta(days=2)).isoformat()
    elif change == "future":
        row["quote_at"] = (T0 + timedelta(seconds=1)).isoformat()
    elif change == "runtime":
        case.runtime["source_fingerprint"] = "f" * 64
    else:
        row["availability"] = "closed"
    case.monitor = lambda: value
    receipt = observe(case)
    assert receipt["status"] == "observed" and receipt["assessment"]["violations"]
    report = stability.report(case.binding.root, case.binding.deployment_id)
    assert report["observed_days"] == [] and report["violations"]


def test_generation_change_preserves_http_originals_and_withdraws_admission(case, monkeypatch):
    response = case.response

    def changed(port, path):
        value = response(port, path)
        if path == stability.PATHS[1]:
            case.context["ticket"]["run_id"] = "9" * 32
        return value

    monkeypatch.setattr(stability, "http_read", changed)
    receipt = observe(case)
    assert receipt["assessment"]["violations"] and len(saved(receipt)["http"]) == 2
    assert all(h.cleanup_confirmed for h in case.handles)


def test_unexpected_second_http_failure_keeps_first_body(case, monkeypatch):
    def failed(port, path):
        if path == stability.PATHS[1]:
            raise TimeoutError("TEST only")
        return case.response(port, path)

    monkeypatch.setattr(stability, "http_read", failed)
    receipt = observe(case)
    value = saved(receipt)
    assert receipt["assessment"]["violations"] and len(value["http"]) == 1
    assert base64.b64decode(value["http"][0]["body_base64"]) == case.bodies[0]


def test_fixed_policy_cannot_be_changed_after_observing(case):
    first = observe(case)
    raw = Path(first["receipt_file"]).read_bytes()
    assert observe(case, interval_seconds=60)["status"] == "observer_unconfirmed"
    assert len(case.reads) == 2 and Path(first["receipt_file"]).read_bytes() == raw


def test_capacity_only_stops_observer_before_any_more_http(case, monkeypatch):
    monkeypatch.setattr(stability, "MAX_RECORDS", 1)
    assert observe(case)["status"] == "observed"
    assert observe(case)["status"] == "observer_stopped_capacity" and len(case.reads) == 2


def test_capacity_reservation_stops_before_request_and_leaves_no_unknown_intent(case, monkeypatch):
    monkeypatch.setattr(stability, "MAX_BYTES", stability.RESERVATION - 1)
    assert observe(case)["status"] == "observer_stopped_capacity" and not case.reads
    assert not list(case.binding.root.rglob("pending.json"))


@pytest.mark.parametrize("damage", ["pending", "body", "missing"])
def test_unknown_or_damaged_prefix_is_retained_and_reported(case, damage):
    receipt = observe(case)
    file = Path(receipt["receipt_file"])
    directory = file.parent.parent
    if damage == "pending":
        (directory / "pending.json").write_bytes(b"TEST UNKNOWN OBSERVATION")
    elif damage == "body":
        value = saved(receipt)
        value["http"][1]["body_base64"] = base64.b64encode(b"TEST changed").decode()
        file.write_bytes(stability.encode(value))
    else:
        file.unlink()
    originals = {str(p): p.read_bytes() for p in directory.rglob("*") if p.is_file()}
    assert stability.report(case.binding.root, case.binding.deployment_id)["violations"]
    assert observe(case)["status"] == "observer_unconfirmed"
    assert originals == {str(p): p.read_bytes() for p in directory.rglob("*") if p.is_file()}
    assert len(case.reads) == 2


def test_missing_report_is_read_only_and_cannot_declare_a_day(case):
    before = list(case.binding.root.iterdir())
    report = stability.report(case.binding.root, case.binding.deployment_id)
    assert report["status"] == "pending" and report["observed_days"] == []
    assert list(case.binding.root.iterdir()) == before


def test_same_generation_runtime_identity_change_is_a_report_violation(case):
    observe(case)
    case.clock.value += timedelta(seconds=300)
    case.runtime["api_instance_id"] = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
    observe(case)
    report = stability.report(case.binding.root, case.binding.deployment_id)
    assert any(x["code"] == "GENERATION_RUNTIME_CHANGED" for x in report["violations"])


@pytest.mark.parametrize("oversize", [False, True])
def test_normal_http_transport_uses_only_fixed_gets_and_retains_actual_partial_bytes(
    case, monkeypatch, oversize
):
    raw = b'{"TEST":"actual closed bytes"}'
    calls = []

    class Response:
        status = 200

        def __init__(self):
            self.position = 0

        def getheaders(self):
            return [("Cache-Control", "no-store"), ("Content-Type", "application/json")]

        def read1(self, size):
            chunk = raw[self.position : self.position + size]
            self.position += len(chunk)
            return chunk

    class Connection:
        def __init__(self, host, port, timeout):
            assert host == "127.0.0.1" and port == 19001 and timeout == 1
            self.sock = SimpleNamespace(getpeername=lambda: (host, port))
            self.headers = []

        def putrequest(self, method, path, **options):
            assert method == "GET" and path == "/api/v1/monitor"
            assert options == {"skip_host": True, "skip_accept_encoding": True}
            calls.append((method, path))

        def putheader(self, key, value):
            self.headers.append((key, value))

        def endheaders(self):
            assert all(key.lower() not in {"cookie", "authorization"} for key, _ in self.headers)

        def getresponse(self):
            return Response()

        def close(self):
            pass

    monkeypatch.setenv("HTTP_PROXY", "http://TEST-ambient.invalid:9999")
    monkeypatch.setattr(stability.http.client, "HTTPConnection", Connection)
    if oversize:
        monkeypatch.setattr(stability, "BODY_CAP", 8)
    result = case.actual_http(19001, "/api/v1/monitor")
    expected = raw[:8] if oversize else raw
    assert base64.b64decode(result["body_base64"]) == expected
    assert result["body_sha256"] == stability.digest(expected)
    assert result["body_complete"] is (not oversize) and result["connection_close_confirmed"]
    assert result["status"] == 200 and calls == [("GET", "/api/v1/monitor")]
    if oversize:
        assert result["error_code"] == "HTTP_READ_UNCONFIRMED"
    with pytest.raises(stability.ObservationRejected):
        case.actual_http(19001, "/api/v1/quotes")
    assert len(calls) == 1


def test_generation_identity_reads_original_metadata_and_rejects_wrong_ready_binding(
    case, monkeypatch
):
    binding = case.binding
    directory = binding.root / "supervisions" / SUP / "generations" / GEN
    directory.mkdir(parents=True)
    native = case.context["roles"]["host"]
    sup = {
        "contract": "monitor-supervision/v1",
        "root": str(binding.root),
        "supervision_id": SUP,
        "deployment_id": binding.deployment_id,
        "deployment_sha256": binding.deployment_seal,
        "host": native,
        "launcher": None,
        "host_wmi": None,
        "launcher_wmi": None,
        "nonce": "0" * 64,
        "created_at": T0.isoformat(),
        "ports": [19001, 19002, 19003, 19004],
    }
    sup_hash, _ = stability.write(directory.parent.parent / "launch.json", sup)
    generation = {
        "contract": "monitor-supervisor-generation/v1",
        "generation_id": GEN,
        "job_atomic": True,
        "supervision_sha256": sup_hash,
        "deployment_sha256": binding.deployment_seal,
        "launcher": native,
        "created_at": T0.isoformat(),
    }
    stability.write(directory / "launch.json", generation)
    launch = {
        "contract": "monitor-runtime-launch/v3",
        "deployment_id": binding.deployment_id,
        "deployment_sha256": binding.deployment_seal,
        "supervision_id": SUP,
        "generation_id": GEN,
        "launcher": None,
        "host": native,
        "created_at": case.context["host_created_at"],
    }
    ready = {"postgres": native, "relay": {"server": native, "launcher": None}}
    run = binding.root / "runs" / ("f" * 32)
    ticket = (binding.root, run, "1" * 64, launch, "2" * 64, ready, "3" * 64)
    signature = {
        "active_sha256": ticket[2],
        "launch_sha256": ticket[4],
        "ready_sha256": ticket[6],
        "run_id": run.name,
    }
    generation_ready = {
        "contract": "monitor-generation-ready/v1",
        "deployment_sha256": binding.deployment_seal,
        "ticket": signature,
        "wmi": {},
        "recorded_at": T0.isoformat(),
        "postmaster_sha256": "5" * 64,
    }
    stability.write(directory / "ready.json", generation_ready)
    monkeypatch.setattr(stability.host, "read_run", lambda _root: ticket)
    monkeypatch.setattr(
        stability.host.profile, "inspect_database", lambda *_args: pytest.fail("No SQL")
    )
    captured = case.actual_identity(binding, SUP, GEN)
    assert captured["ticket"] == signature and not case.reads
    generation_ready["ticket"]["ready_sha256"] = "4" * 64
    (directory / "ready.json").write_bytes(stability.encode(generation_ready))
    with pytest.raises(stability.ObservationRejected):
        case.actual_identity(binding, SUP, GEN)
    assert not case.reads
