"""Offline regressions only: no sockets, threads, processes or PG are started."""

import hashlib
import json
from contextlib import contextmanager, nullcontext
from copy import deepcopy
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import Mock

import current_incident_timeline_pg as support
import pytest
from test_incident_pages import NOW
from test_incident_timeline_pages import DATABASE, entries

from laicai.platform import incident_timeline_pages as paging
from laicai.platform.incident_contract import semantic_signature, validate_finding


def test_synthetic_seed_has_one_shared_identity_and_real_supplied_clocks_not_financial():
    at = datetime.now(UTC)
    values = [support.finding(index, at) for index in range(1, 203)]
    assert len({value.binding for value in values}) == 1
    assert values[0].binding.source_scope == "shared"
    assert values[0].binding.instrument_id is None
    for ordinal, value in enumerate(values, 1):
        validate_finding(value, detected_at=at)
        assert value.state == ("open" if ordinal % 2 else "recovered")
        assert value.source_occurred_at == value.snapshot.scan.cycle_started_at == at
        assert value.snapshot.scan.item.started_at == value.snapshot.scan.item.last_scan == at
        assert value.snapshot.task is value.snapshot.monitor is None
    assert semantic_signature(values[0]) != semantic_signature(values[1])
    assert semantic_signature(values[0]) == semantic_signature(values[2])


@pytest.mark.parametrize("ordinal", [False, 0, -1, 203, "1", 1.0])
def test_seed_bound_is_exact(ordinal):
    with pytest.raises(support.Rejected):
        support.finding(ordinal, NOW)


@pytest.mark.parametrize(
    "path",
    [
        "https://example.com",
        "/api/v1/system/alerts",
        support.LIST + "&cursor=x",
        "/api/v1/ready?x=1",
        "/api/v1/system/incidents/" + "a" * 64 + "/events?scope=real",
    ],
)
def test_http_path_allowlist_rejects_unknown_before_socket(monkeypatch, tmp_path, path):
    monkeypatch.setattr(support.transport, "HTTPConnection", lambda *a, **k: pytest.fail("socket"))
    with pytest.raises(support.Rejected):
        support.http(tmp_path, "unused", 1, path, 100)


@pytest.fixture
def wire(monkeypatch):
    state = SimpleNamespace(
        raw=b'{"actual":true}', status=200, close_error=False, read_error=False, calls=[]
    )

    class Connection:
        def __init__(self, host, port, *, timeout):
            state.calls.append((host, port, timeout))

        def connect(self):
            state.calls.append("connect")

        def request(self, method, path, **kwargs):
            state.calls.append((method, path, kwargs))

        def getresponse(self):
            return self

        @property
        def status(self):
            return state.status

        def getheaders(self):
            return [("Cache-Control", "no-store"), ("Content-Type", "application/json")]

        def read(self, size):
            assert size == support.MAX_HTTP + 1
            if state.read_error:
                raise TimeoutError("PRIVATE")
            return state.raw

        def close(self):
            state.calls.append("close")
            if state.close_error:
                raise OSError("PRIVATE")

    monkeypatch.setattr(support.transport, "HTTPConnection", Connection)
    monkeypatch.setattr(support.time, "monotonic", lambda: 10)
    return state


def test_http_saves_original_complete_bytes_and_header_before_validating(wire, tmp_path):
    value, proof = support.http(tmp_path, "sample", 12345, support.LIST, 12)
    assert value == {"actual": True}
    assert proof["sha256"] == hashlib.sha256(wire.raw).hexdigest()
    assert proof["bytes"] == len(wire.raw)
    assert (tmp_path / proof["body_file"]).read_bytes() == wire.raw
    assert wire.calls[0] == ("127.0.0.1", 12345, 2)
    assert wire.calls[-1] == "close"
    assert proof["seconds"] >= 0


@pytest.mark.parametrize("label", ["sample-first-00", "memory-first"])
def test_native_tuple_headers_proof_matches_original_json_before_owned_cleanup(
    wire, tmp_path, label
):
    # Connection.getheaders above intentionally uses the real http.client
    # list[tuple[str,str]] interface, not pre-normalized JSON fixture headers.
    _, proof = support.http(tmp_path, label, 12345, support.LIST, 12)
    original = json.loads((tmp_path / (label + ".http.json")).read_bytes())
    assert proof == original
    receipt = {
        "performance": {"groups": {"first": {"requests": [proof]}}, "memory": {"requests": [proof]}}
    }
    assert receipt == json.loads(json.dumps(receipt))


def test_non_success_body_is_actual_not_a_planned_hash(wire, tmp_path):
    wire.status = 409
    wire.raw = b'{"detail":{"code":"INCIDENT_HEAD_CHANGED","message":"actual"}}'
    body, proof = support.http(
        tmp_path, "conflict", 12345, support.LIST, 12, status=409, code="INCIDENT_HEAD_CHANGED"
    )
    assert body["detail"]["message"] == "actual"
    assert proof["status"] == 409 and proof["body_collected"] is True


def test_read_failure_is_sealed_without_inventing_body(wire, tmp_path):
    wire.read_error = True
    with pytest.raises(TimeoutError):
        support.http(tmp_path, "failed", 12345, support.LIST, 12)
    proof = json.loads((tmp_path / "failed.http.json").read_bytes())
    assert proof["body_collected"] is False and "sha256" not in proof
    assert not (tmp_path / "failed.body.json").exists()


def test_close_unknown_is_not_success_even_after_complete_body(wire, tmp_path):
    wire.close_error = True
    with pytest.raises(support.Unconfirmed):
        support.http(tmp_path, "closed", 12345, support.LIST, 12)
    assert json.loads((tmp_path / "closed.http.json").read_bytes())["body_collected"] is True


def test_original_budget_is_checked_before_socket(wire, tmp_path):
    with pytest.raises(support.Rejected):
        support.http(tmp_path, "late", 12345, support.LIST, 10)
    assert wire.calls == []


def chain(total=201):
    values = entries(total)
    cursor, pages = None, []
    for _ in range(11):
        page = paging.build_page(
            values,
            scope="fixture",
            incident_id=values[0].record.incident_id,
            head_event_id=values[0].record.event_id,
            watermark=1000,
            limit=20,
            now=NOW,
            database=DATABASE,
            cursor=cursor,
        )
        pages.append(page.model_dump(mode="json"))
        if page.next_cursor is None:
            break
        cursor = paging.decode_cursor(
            page.next_cursor,
            scope="fixture",
            incident_id=values[0].record.incident_id,
            head_event_id=values[0].record.event_id,
            watermark=1000,
            limit=20,
            now=NOW,
            database=DATABASE,
        )
    return values[0].record.model_dump(mode="json"), pages


def test_independent_reader_reaches_all_eleven_pages_without_old_four_page_cap(
    monkeypatch, tmp_path
):
    row, pages = chain()
    calls = []

    def http(*args, **kwargs):
        calls.append(args[3])
        return pages[len(calls) - 1], {}

    monkeypatch.setattr(support, "http", http)
    actual, paths = support.read_chain(tmp_path, "test", 1, row, 1000, 100)
    assert actual == pages and len(paths) == 11
    assert [len(page["items"]) for page in actual] == [20] * 10 + [1]


def test_incomplete_eleven_page_chain_rejects(monkeypatch, tmp_path):
    row, pages = chain()
    bad = deepcopy(pages)
    bad[-1]["next_cursor"] = "unfinished"
    calls = []
    monkeypatch.setattr(
        support, "http", lambda *a, **k: (calls.append(a) or bad[len(calls) - 1], {})
    )
    with pytest.raises(support.Rejected):
        support.read_chain(tmp_path, "test", 1, row, 1000, 100)


def test_lifespan_requires_real_normal_flags_and_cleared_identity():
    server = SimpleNamespace(
        started=True,
        force_exit=False,
        lifespan=SimpleNamespace(startup_failed=False, shutdown_failed=False, error_occurred=False),
    )
    app = SimpleNamespace(state=SimpleNamespace(engine=object(), local_runtime_identity=None))
    support.lifespan_valid(server, app)
    server.lifespan.shutdown_failed = True
    with pytest.raises(support.Rejected):
        support.lifespan_valid(server, app)
    server.lifespan.shutdown_failed = False
    app.state.local_runtime_identity = {"still": "live"}
    with pytest.raises(support.Rejected):
        support.lifespan_valid(server, app)


def test_sequence_runtime_is_part_of_get_only_immutability(monkeypatch, tmp_path):
    snapshots = iter(
        [
            {"catalog": "same", "sequence_runtime": [1, True]},
            {"catalog": "same", "sequence_runtime": [2, True]},
        ]
    )
    monkeypatch.setattr(support, "snapshot", lambda _: next(snapshots))
    with pytest.raises(support.Rejected):
        support.unchanged(None, tmp_path, "changed", lambda: 1)


@pytest.mark.parametrize("change", [{"count": 19}, {"p95_rank": 20}])
def test_statistics_use_original_twenty_samples_and_rank_nineteen(change):
    statistics = support.market.statistics([float(x) for x in range(20)])
    assert statistics["p95_seconds"] == 18 and statistics["p95_rank"] == 19
    assert {**statistics, **change} != statistics


def test_settings_are_inert_without_new_opt_in(monkeypatch):
    for key in support.FLAGS:
        monkeypatch.delenv(key, raising=False)
    with pytest.raises(support.Rejected):
        support.settings()


def test_append_uses_original_writer_and_clocks_not_sql_fixture_events(monkeypatch):
    from laicai.platform import incident_store

    calls = []
    session = SimpleNamespace(begin=lambda: nullcontext(), execute=lambda *a: None)
    monkeypatch.setattr(support, "Session", lambda *a, **k: nullcontext(session))
    monkeypatch.setattr(
        incident_store,
        "append_finding",
        lambda session, value, **kw: (
            calls.append((value, kw)) or SimpleNamespace(ordinal=len(calls), incident_id="a" * 64)
        ),
    )
    assert support.append(None, range(1, 202), support.time.monotonic() + 10) == "a" * 64
    assert len(calls) == 201
    for value, clocks in calls:
        assert value.source_occurred_at == clocks["detected_at"] == clocks["recorded_at"]


def test_tracing_is_only_on_separate_memory_requests_not_timing_samples(monkeypatch, tmp_path):
    paths = ["page-" + str(i) for i in range(11)]
    _, pages = chain()
    state = SimpleNamespace(tracing=False, calls=[])
    monkeypatch.setattr(support.tracemalloc, "is_tracing", lambda: state.tracing)
    monkeypatch.setattr(support.tracemalloc, "start", lambda: setattr(state, "tracing", True))
    monkeypatch.setattr(support.tracemalloc, "stop", lambda: setattr(state, "tracing", False))
    monkeypatch.setattr(support.tracemalloc, "get_traced_memory", lambda: (100, 200))

    def http(output, label, port, path, deadline):
        assert state.tracing == label.startswith("memory-")
        state.calls.append(label)
        return pages[int(path.removeprefix("page-"))], {
            "seconds": 0.01,
            "started_at": NOW.isoformat(),
            "received_at": NOW.isoformat(),
        }

    monkeypatch.setattr(support, "http", http)
    result = support.measure(tmp_path, 1, paths, pages, 100)
    assert len(state.calls) == 72
    assert state.calls[-3:] == ["memory-first", "memory-middle", "memory-tail"]
    assert state.tracing is False
    assert all(group["count"] == 20 for group in result["groups"].values())


@pytest.mark.parametrize(
    "change",
    [
        {"checked_at": "arbitrary"},
        {"next_cursor": "arbitrary"},
        {"checked_at": "2099-01-01T00:00:00Z"},
        {"next_cursor": None},
    ],
)
def test_new_first_sample_check_and_cursor_stay_typed_bound_and_inside_actual_read(change):
    _, pages = chain()
    original = pages[0]
    proof = {"started_at": NOW.isoformat(), "received_at": NOW.isoformat()}
    support.validate_sample(original, original, first=True, proof=proof)
    with pytest.raises((ValueError, support.previous.Rejected)):
        support.validate_sample({**original, **change}, original, first=True, proof=proof)


@pytest.mark.parametrize("sequence", [1, 2, False])
def test_original_event_hash_and_exact_new_stream_sequence_are_independent(sequence):
    value = support.finding(1, NOW)
    row = dict(
        incident_id="a" * 64,
        ordinal=1,
        previous_event_id=None,
        event_type="observed",
        state="open",
        snapshot=value.snapshot.model_dump(mode="json"),
        source_occurred_at=NOW,
        detected_at=NOW,
        recorded_at=NOW,
        signature=semantic_signature(value),
        request_id=None,
        request_scope=None,
        acknowledged_event_id=None,
        sequence=sequence,
    )
    row["id"] = support.event_id(SimpleNamespace(**row))
    for key in ("source_occurred_at", "detected_at", "recorded_at"):
        row[key] = NOW.isoformat()
    originals = {
        "platform_task_source_events": {},
        "platform_task_source_deliveries": {},
        "platform_incident_events": {row["id"]: row},
    }
    if sequence == 1 and type(sequence) is int:
        support.validate_original_events(originals, 1, "a" * 64)
    else:
        with pytest.raises(support.Rejected):
            support.validate_original_events(originals, 1, "a" * 64)


def test_dynamic_loopback_origin_matches_normal_acknowledgement_guard(wire, tmp_path):
    from starlette.requests import Request

    from laicai.platform.incident_routes import require_local_acknowledgement

    command = {
        "scope": "fixture",
        "expected_event_id": "a" * 64,
        "request_id": "12345678-1234-4234-8234-123456789012",
    }
    path = "/api/v1/system/incidents/" + "b" * 64 + "/acknowledgements"
    support.http(tmp_path, "origin", 12345, path, 12, command=command)
    request_headers = next(
        c[2]["headers"] for c in wire.calls if isinstance(c, tuple) and c[0] == "POST"
    )
    assert request_headers["Origin"] == "http://127.0.0.1:12345"
    scope = {
        "type": "http",
        "method": "POST",
        "scheme": "http",
        "path": path,
        "query_string": b"",
        "server": ("127.0.0.1", 12345),
        "client": ("127.0.0.1", 40000),
        "headers": [
            (b"host", b"127.0.0.1:12345"),
            (b"origin", request_headers["Origin"].encode()),
            (b"content-type", b"application/json"),
        ],
    }
    require_local_acknowledgement(Request(scope))


def test_normal_application_lifespan_matches_shutdown_validator_without_pg_or_socket(monkeypatch):
    from fastapi.testclient import TestClient
    from pydantic import SecretStr

    from laicai import main
    from laicai.platform.config import Settings

    calls = []
    engine = SimpleNamespace(dispose=lambda: calls.append("dispose"))
    monkeypatch.setattr(main, "create_database_engine", lambda _: engine)
    install_actor = Mock()
    monkeypatch.setattr(main, "install_actor_context", install_actor)
    config = Settings(
        database_url=SecretStr(
            "postgresql+psycopg://laicai:synthetic@127.0.0.1:15432/laicai_test_process_" + "a" * 32
        ),
        static_dir=None,
        auth_enabled=False,
        **dict.fromkeys(support.GATES, False),
    )
    app = main.create_app(config)
    with TestClient(app):
        assert app.state.engine is engine and app.state.local_runtime_identity is not None
    install_actor.assert_called_once_with(engine)
    server = SimpleNamespace(
        started=True,
        force_exit=False,
        lifespan=SimpleNamespace(startup_failed=False, shutdown_failed=False, error_occurred=False),
    )
    support.lifespan_valid(server, app)
    assert calls == ["dispose"]


def test_original_evidence_failure_precedes_owned_lease_exit_and_retains_unknown(
    monkeypatch, tmp_path
):
    import test_current_incident_timeline_pg as live

    (tmp_path / "artifacts").mkdir()
    monkeypatch.setattr(support, "ROOT", tmp_path)
    monkeypatch.setattr(support, "settings", lambda: object())
    order = []

    @contextmanager
    def lease(*args, **kwargs):
        assert kwargs["preserve_on_error_codes"] == frozenset({support.UNKNOWN})
        order.append("enter")
        try:
            yield object()
        except support.Unconfirmed as error:
            assert vars(error)["code"] == support.UNKNOWN
            order.append("retain")
            raise
        else:
            order.append("drop")

    monkeypatch.setattr(live, "isolated_process_database", lease)
    monkeypatch.setattr(support, "exercise", lambda *a: order.append("exercise"))

    def validate(output, receipt):
        assert receipt["status"] == "unknown" and receipt["cleanup_confirmed"] is False
        order.append("original-evidence")
        raise support.Rejected()

    monkeypatch.setattr(support, "validate_evidence", validate)
    monkeypatch.setattr(support, "revalidate", lambda *a: pytest.fail("post-cleanup validation"))
    with pytest.raises(pytest.fail.Exception):
        live.test_owned_201_event_normal_tcp_timeline_prefix_ack_and_performance(lambda *a: None)
    assert order == ["enter", "exercise", "original-evidence", "retain"]
