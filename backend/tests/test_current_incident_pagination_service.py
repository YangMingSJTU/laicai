"""Offline contracts/default resource skip for the normal incident pagination case."""

import hashlib
import os
from copy import deepcopy
from types import SimpleNamespace

import current_incident_pagination_service as subject
import pytest
from test_incident_pages import build as incident_page
from test_incident_pages import row
from test_incident_timeline_pages import build as timeline_page
from test_incident_timeline_pages import decode, entries

from laicai.platform import incident_pages


@pytest.mark.parametrize("audit", [None, {"count": 1, "sha256": "a" * 64}])
def test_current_snapshot_requires_explicit_empty_security_audit(monkeypatch, audit):
    logical = {} if audit is None else {"platform_security_audit_events": audit}
    value = {
        "logical": logical,
        "protection_and_sequences": {
            "schema_revision": subject.HEAD,
            "table_count": 69,
            "triggers": {"count": 106},
            "sequences": {"count": 13},
        },
    }
    monkeypatch.setattr(subject.catalog, "snapshot", lambda _engine: value)
    with pytest.raises(subject.Rejected, match="SCHEMA_INVALID"):
        subject.snapshot(object())
    logical["platform_security_audit_events"] = {
        "count": 0,
        "sha256": hashlib.sha256(b"").hexdigest(),
    }
    for table in ("stock_cash_evidence_snapshots", "stock_cash_evidence_receipts"):
        logical[table] = {"count": 0, "sha256": hashlib.sha256(b"").hexdigest()}
    assert subject.snapshot(object()) is value


@pytest.fixture(autouse=True)
def no_resources(monkeypatch, request):
    if request.node.get_closest_marker("integration") and all(
        os.environ.get(flag) == "1" for flag in subject.FLAGS
    ):
        return

    def forbidden(*_args, **_kwargs):
        raise AssertionError("RESOURCE_FORBIDDEN_IN_OFFLINE_TEST")

    for name in (
        "isolated_process_database",
        "create_database_engine",
        "HTTPConnection",
        "create_task_app",
    ):
        monkeypatch.setattr(subject, name, forbidden)
    for name in ("start", "stop", "get", "require_port_free", "anchor"):
        monkeypatch.setattr(subject.support, name, forbidden)


def lists():
    values = [row(number) for number in range(1, 22)]
    first = incident_page(values)
    context = incident_pages.decode_cursor(
        first.next_cursor, scope="fixture", status="all", limit=20, now=first.checked_at
    )
    last = incident_page(values, cursor=context)
    return [page.model_dump(mode="json") for page in (first, last)]


def timeline():
    values = entries(26)
    first = timeline_page(values)
    last = timeline_page(values, cursor=decode(first.next_cursor, values))
    return [page.model_dump(mode="json") for page in (first, last)], values[0].record.model_dump(
        mode="json"
    )


def test_valid_actual_twenty_plus_tail_contracts():
    pages = lists()
    assert [len(page["items"]) for page in pages] == [20, 1]
    assert len(subject.validate_lists(pages)) == 21
    pages, parent = timeline()
    assert [len(page["items"]) for page in pages] == [20, 6]
    assert len(subject.validate_timeline(pages, parent, 200)) == 26


def test_all_list_counts_are_recomputed_from_complete_rows():
    pages = lists()
    for page in pages:
        page["counts"]["open"], page["counts"]["closed"] = 0, 21
    with pytest.raises(subject.Rejected, match="PREFIX_INVALID"):
        subject.validate_lists(pages)


def test_timeline_cannot_switch_binding_after_page_twenty():
    pages, parent = timeline()
    for entry in pages[1]["items"]:
        entry["record"]["binding"]["source_id"] = "f" * 64
    with pytest.raises(subject.Rejected, match="PREFIX_INVALID"):
        subject.validate_timeline(pages, parent, 200)


@pytest.mark.parametrize(
    "change", ["duplicate", "clock", "watermark", "counts", "terminal", "scope", "numeric"]
)
def test_lists_fail_closed_instead_of_combining_prefixes(change):
    pages = lists()
    if change == "duplicate":
        pages[1]["items"][0] = deepcopy(pages[0]["items"][0])
    elif change == "clock":
        pages[1]["checked_at"] = "2026-10-16T08:00:01Z"
    elif change == "watermark":
        pages[1]["watermark"] += 1
    elif change == "counts":
        pages[1]["counts"]["total"] += 1
    elif change == "terminal":
        pages[0]["next_cursor"] = None
    elif change == "scope":
        pages[1]["scope"] = "real"
    else:
        pages[0]["watermark"] = 100.0
    with pytest.raises(subject.Rejected):
        subject.validate_lists(pages)


@pytest.mark.parametrize("change", ["duplicate", "chain", "head", "clock", "watermark", "terminal"])
def test_timeline_rejects_mixed_heads_and_cross_page_chain_corruption(change):
    pages, parent = timeline()
    if change == "duplicate":
        pages[1]["items"][0] = deepcopy(pages[0]["items"][-1])
    elif change == "chain":
        pages[1]["items"][0]["record"]["event_id"] = "a" * 64
    elif change == "head":
        pages[1]["head_event_id"] = "b" * 64
    elif change == "clock":
        pages[1]["checked_at"] = "2026-10-16T08:00:01Z"
    elif change == "watermark":
        pages[1]["watermark"] = 201
    else:
        pages[0]["next_cursor"] = None
    with pytest.raises(subject.Rejected):
        subject.validate_timeline(pages, parent, 200)


@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/system/incidents?scope=real&status=all&limit=20",
        "/api/v1/system/incidents?scope=fixture&status=all&limit=1",
        "/api/v1/system/incidents?scope=fixture&status=all&limit=20&scope=fixture",
        "/api/v1/system/incidents?scope=fixture&status=all&limit=20&cursor=bad%3Atoken",
        "/api/v1/system/incidents?scope=fixture&status=all&limit=20&unknown=x",
        "http://127.0.0.1:8000/api/v1/system/incidents",
        "/api/v1/ready",
        "/api/v1/system/incidents?broken",
    ],
)
def test_local_http_allowlist_rejects_before_connect(path):
    with pytest.raises(subject.Rejected, match="PATH_INVALID"):
        subject.validate_path(path, "GET")


def test_fixed_builders_keep_raw_opaque_tokens_as_query_values():
    pages, parent = timeline()
    subject.validate_path(subject.list_path("opaque_token-1"), "GET")
    subject.validate_path(subject.timeline_path(parent, 200, pages[0]["next_cursor"]), "GET")
    subject.validate_path(
        subject.LIST_PATH + "/" + parent["incident_id"] + "/acknowledgements", "POST"
    )


def test_browser_environment_does_not_inherit_api_or_private_values(monkeypatch):
    for name in (
        "LAICAI_DATABASE_URL",
        "LAICAI_TEST_DATABASE_URL",
        "PGPASSWORD",
        "HTTP_PROXY",
        "NODE_OPTIONS",
        "DB_MARKER",
    ):
        monkeypatch.setenv(name, "SYNTHETIC_PRIVATE_CANARY")
    environment = subject.browser_environment()
    assert all(
        name not in environment
        for name in (
            "LAICAI_DATABASE_URL",
            "LAICAI_TEST_DATABASE_URL",
            "PGPASSWORD",
            "HTTP_PROXY",
            "NODE_OPTIONS",
            "DB_MARKER",
        )
    )
    assert "SYNTHETIC_PRIVATE_CANARY" not in " ".join(environment.values())
    assert environment[subject.FLAGS[1]] == "1"
    assert environment["LAICAI_INCIDENT_PAGINATION_LIVE_E2E"] == "1"
    assert subject.FLAGS[0] not in environment


@pytest.mark.parametrize("kind", ["cause", "group", "context", "cycle", "list_code"])
def test_unknown_graph_is_top_level_retention_even_after_secondary_cleanup(kind):
    unconfirmed = subject.Rejected("COMMIT_UNCONFIRMED")
    error = RuntimeError("private")
    if kind == "group":
        error = ExceptionGroup("private", [error, unconfirmed])
    elif kind == "cycle":
        error.__cause__ = error
    elif kind == "context":
        error.__context__ = unconfirmed
    else:
        error.__cause__ = unconfirmed
        if kind == "list_code":
            error.code = []
    result = subject.final_failure(error, [KeyboardInterrupt()])
    assert result.code == subject.UNKNOWN
    assert subject.safe_reason(RuntimeError("private")) == "INCIDENT_PAGINATION_FAILED"


def test_no_browser_callback_cannot_claim_full_chain(monkeypatch, tmp_path):
    monkeypatch.setattr(subject, "settings", lambda: SimpleNamespace())
    monkeypatch.setattr(subject.os, "name", "nt")
    monkeypatch.setattr(subject.shutil, "which", lambda _name: "pwsh")
    monkeypatch.setattr(subject, "ROOT", tmp_path)
    (tmp_path / "artifacts").mkdir()

    class Lease:
        def __enter__(self):
            return SimpleNamespace()

        def __exit__(self, *_args):
            return False

    monkeypatch.setattr(subject, "isolated_process_database", lambda *_args, **_kwargs: Lease())
    monkeypatch.setattr(subject, "exercise", lambda _lease, _output, _receipt, _runner: None)
    receipt = subject.run(tmp_path / "artifacts" / "fresh")
    assert receipt["status"] == "backend_verified"
    assert receipt["browser"] == {"status": "not_run"}
    assert receipt["owned_database_cleaned"] is True


@pytest.mark.parametrize("arguments,code", [(["--help"], 0), (["--unknown"], 2), ([], 2)])
def test_cli_help_and_invalid_arguments_do_not_create_resources(arguments, code):
    with pytest.raises(SystemExit) as stopped:
        subject.main(arguments)
    assert stopped.value.code == code


def test_missing_flags_reject_before_settings_or_resource_work(monkeypatch):
    for flag in subject.FLAGS:
        monkeypatch.delenv(flag, raising=False)
    with pytest.raises(subject.Rejected, match="OPT_IN_REQUIRED"):
        subject.settings()


def test_six_attempt_bound_rejects_seventh_without_database():
    with pytest.raises(subject.Rejected, match="WRITER_INVALID"):
        subject.fail_next(None, None, None, None, 7, {})


def test_synthetic_failing_provider_has_no_network_or_success():
    provider = subject.FailingProvider("test-only")
    assert provider.windows(None) == ()
    with pytest.raises(TimeoutError, match="^ISOLATED_TEST_SOURCE_FAILURE$"):
        provider.fetch(None)


def delta():
    value = {
        "protection_and_sequences": {
            "sequences": {
                "items": [
                    {"name": "financial_seq", "owned_by": [{"table": "simulation_facts"}]},
                    {"name": "incident_seq", "owned_by": [{"table": "platform_incident_events"}]},
                ]
            }
        },
        "logical": {
            "simulation_facts": {"count": 0, "sha256": "a"},
            "platform_incident_events": {"count": 1, "sha256": "b"},
            "schema": {
                "trigger_count": 106,
                "sha256": "c",
                "components": {"columns": "d", "sequences": "e"},
            },
        },
    }
    return value, {"financial_seq": [1, False], "incident_seq": [1, True]}


@pytest.mark.parametrize(
    "change", ["finance", "financial_sequence", "sequence_rewind", "definition", "columns"]
)
def test_write_phase_cannot_allow_finance_or_structure_under_ack_exception(change):
    before, previous = delta()
    after, following = deepcopy(before), deepcopy(previous)
    after["logical"]["platform_incident_events"] = {"count": 2, "sha256": "next"}
    following["incident_seq"] = [2, True]
    if change == "finance":
        after["logical"]["simulation_facts"]["count"] = 1
    elif change == "financial_sequence":
        following["financial_seq"] = [1, True]
    elif change == "sequence_rewind":
        following["incident_seq"] = [0, True]
    elif change == "definition":
        after["protection_and_sequences"]["sequences"]["items"][0]["extra"] = True
    else:
        after["logical"]["schema"]["components"]["columns"] = "changed"
    with pytest.raises(subject.Rejected):
        subject.validate_write_delta(
            before, after, previous, following, {"platform_incident_events"}
        )


def test_ack_delta_and_old_original_rows_are_exactly_bounded():
    before, previous = delta()
    after, following = deepcopy(before), deepcopy(previous)
    after["logical"]["platform_incident_events"] = {"count": 2, "sha256": "next"}
    following["incident_seq"] = [2, True]
    subject.validate_write_delta(before, after, previous, following, {"platform_incident_events"})
    subject.validate_original_prefix(
        {"events": {"1": {"value": 1}}}, {"events": {"1": {"value": 1}, "2": {"value": 2}}}
    )
    with pytest.raises(subject.Rejected, match="PREFIX_INVALID"):
        subject.validate_original_prefix(
            {"events": {"1": {"value": 1}}}, {"events": {"1": {"value": True}}}
        )


@pytest.mark.parametrize(
    "change", [None, "redirect", "oversized", "cache", "wrong_status", "duplicate_json"]
)
def test_http_body_and_headers_are_bound_without_network(tmp_path, monkeypatch, change):
    raw = subject.support.files.json_bytes(lists()[0])
    if change == "duplicate_json":
        raw = b'{"items":[],"items":[]}'
    closed = []

    class Response:
        status = 302 if change == "redirect" else 503 if change == "wrong_status" else 200

        def read(self, cap):
            assert cap == subject.MAX_HTTP + 1
            return b"x" * cap if change == "oversized" else raw

        def getheader(self, name, default=None):
            return {
                "cache-control": "public" if change == "cache" else "no-store",
                "content-type": "application/json",
            }.get(name, default)

    class Connection:
        def __init__(self, host, port, timeout):
            assert (host, port, timeout) == ("127.0.0.1", 8046, 3)

        def request(self, method, path, body, headers):
            assert method == "GET" and path == subject.list_path() and body is None

        def getresponse(self):
            return Response()

        def close(self):
            closed.append(True)

    monkeypatch.setattr(subject, "HTTPConnection", Connection)
    if change is None:
        assert subject.http(tmp_path, "raw", subject.list_path()) == lists()[0]
        assert (tmp_path / "raw.json").read_bytes() == raw
    else:
        with pytest.raises((subject.Rejected, ValueError)):
            subject.http(tmp_path, "raw", subject.list_path())
    assert closed == [True]


@pytest.mark.parametrize("seal_error", [None, OSError, KeyboardInterrupt])
def test_unknown_is_bridged_before_owned_lease_exit(monkeypatch, tmp_path, seal_error):
    monkeypatch.setattr(subject, "settings", lambda: SimpleNamespace())
    monkeypatch.setattr(subject.os, "name", "nt")
    monkeypatch.setattr(subject.shutil, "which", lambda _name: "pwsh")
    monkeypatch.setattr(subject, "ROOT", tmp_path)
    (tmp_path / "artifacts").mkdir()
    seen = []

    class Lease:
        def __enter__(self):
            return SimpleNamespace()

        def __exit__(self, _kind, error, _trace):
            seen.append(vars(error).get("code"))
            return False

    def uncertain(*_args):
        raise ExceptionGroup("private", [subject.Rejected("COMMIT_UNCONFIRMED")])

    monkeypatch.setattr(subject, "isolated_process_database", lambda *_args, **_kwargs: Lease())
    monkeypatch.setattr(subject, "exercise", uncertain)
    if seal_error is not None:

        def seal_failed(*_args, **_kwargs):
            raise seal_error()

        monkeypatch.setattr(subject.support, "save", seal_failed)
    with pytest.raises(subject.Rejected, match="CLEANUP_UNCONFIRMED"):
        subject.run(tmp_path / "artifacts" / "uncertain")
    assert seen == [subject.UNKNOWN]
    if seal_error is not None:
        return
    saved = subject.support.files.strict_json(
        (tmp_path / "artifacts/uncertain/receipt.json").read_bytes()
    )
    assert saved["status"] == "unconfirmed" and saved["owned_database_cleaned"] is False


@pytest.mark.parametrize(
    "change", [None, "extra_event", "other_incident", "snapshot", "sequence", "numeric_type"]
)
def test_ack_raw_append_is_exactly_one_copy_only_event(change):
    old_id, new_id, incident_id = "a" * 64, "b" * 64, "c" * 64
    at = "2026-10-22T12:00:00Z"
    previous = {
        "id": old_id,
        "incident_id": incident_id,
        "ordinal": 2,
        "sequence": 10,
        "state": "open",
        "snapshot": {"data": 1},
        "signature": "d" * 64,
        "source_occurred_at": at,
        "detected_at": at,
        "recorded_at": at,
    }
    command = {
        "scope": "fixture",
        "expected_event_id": old_id,
        "request_id": "10000000-0000-4000-8000-000000000001",
    }
    receipt = {"event_id": new_id, "incident_id": incident_id, "version": 3, "acknowledged_at": at}
    event = {
        **previous,
        "id": new_id,
        "ordinal": 3,
        "sequence": 11,
        "previous_event_id": old_id,
        "acknowledged_event_id": old_id,
        "request_id": command["request_id"],
        "request_scope": "fixture",
        "event_type": "acknowledged",
    }
    before = {"platform_incident_events": {old_id: previous}, "source": {"1": {"raw": 1}}}
    after = deepcopy(before)
    after["platform_incident_events"][new_id] = event
    old_sequences = {"platform_incident_events_sequence_seq": [10, True], "financial": [1, False]}
    new_sequences = {**old_sequences, "platform_incident_events_sequence_seq": [11, True]}
    if change == "extra_event":
        after["platform_incident_events"]["e" * 64] = event
    elif change == "other_incident":
        event["incident_id"] = "f" * 64
    elif change == "snapshot":
        event["snapshot"] = {"data": True}
    elif change == "sequence":
        new_sequences["platform_incident_events_sequence_seq"] = [12, True]
    elif change == "numeric_type":
        event["ordinal"] = 3.0
    if change is None:
        subject.validate_ack_append(before, after, old_sequences, new_sequences, receipt, command)
    else:
        with pytest.raises(subject.Rejected):
            subject.validate_ack_append(
                before, after, old_sequences, new_sequences, receipt, command
            )


@pytest.mark.parametrize("failure", ["start", "callback_and_stop"])
def test_actual_exercise_cleanup_keeps_unknown_at_top(monkeypatch, tmp_path, failure):
    engine = SimpleNamespace(dispose=lambda: None)
    lease = SimpleNamespace(settings=SimpleNamespace())
    row = {
        "incident_id": "a" * 64,
        "version": 26,
        "snapshot": {"task_transition": {"source": {"run_id": "chosen"}}},
    }
    rows = [row] + [{"incident_id": f"{index:064x}", "snapshot": {}} for index in range(1, 21)]
    monkeypatch.setattr(subject.support, "environment", lambda _lease: {})
    monkeypatch.setattr(subject, "create_database_engine", lambda _settings: engine)
    monkeypatch.setattr(subject.resources, "identity", lambda *_args, **_kwargs: {"owned": True})
    monkeypatch.setattr(subject, "snapshot", lambda _engine: {"frozen": True})
    monkeypatch.setattr(
        subject,
        "create_task_app",
        lambda *_args, **_kwargs: SimpleNamespace(tasks={"research.observe": object()}),
    )
    monkeypatch.setattr(subject, "prepare", lambda *_args: {"run_id": "chosen"})
    monkeypatch.setattr(subject, "deliver", lambda *_args: ({"status": "recorded"}, rows))
    monkeypatch.setattr(
        subject, "write_phase", lambda _engine, _output, _label, callback, _allowed: callback()
    )
    monkeypatch.setattr(subject.resources, "quiesce", lambda _engine: None)
    monkeypatch.setattr(subject.support, "require_port_free", lambda _environment: None)
    stopped = []

    def start(*_args, **_kwargs):
        if failure == "start":
            raise RuntimeError("UNCONFIRMED_START_RETURN")
        return {"pid": 1}, {"contract": "runtime"}

    def stop(*_args):
        stopped.append(True)
        raise OSError("SECONDARY_CLEANUP")

    monkeypatch.setattr(subject.support, "start", start)
    monkeypatch.setattr(subject.support, "stop", stop)
    monkeypatch.setattr(
        subject, "backend_phases", lambda *_args: {"expected": {"incident_count": 22}}
    )
    monkeypatch.setattr(subject.browser, "asset_manifest", lambda: {"index.html": "a" * 64})
    monkeypatch.setattr(subject, "readonly", lambda _engine, _output, _label, callback: callback())

    def callback(*_args):
        raise ExceptionGroup("PRIVATE", [subject.Rejected("COMMIT_UNCONFIRMED")])

    with pytest.raises(subject.Rejected, match="CLEANUP_UNCONFIRMED") as stopped_error:
        subject.exercise(lease, tmp_path, {}, callback)
    assert stopped_error.value.code == subject.UNKNOWN
    assert stopped == ([] if failure == "start" else [True])


@pytest.mark.integration
@pytest.mark.skipif(
    any(os.environ.get(flag) != "1" for flag in subject.FLAGS),
    reason="Explicit normal pagination and owned TEST flags required",
)
def test_normal_current_api_serves_real_limit_twenty_boundaries(record_property):
    # The root agent alone authorizes actual execution. No browser callback is
    # supplied here, so a passing case proves the backend boundary only.
    from datetime import UTC, datetime
    from uuid import uuid4

    output = (
        subject.ROOT
        / "artifacts"
        / (
            "incident-pagination-service-"
            + datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ-")
            + uuid4().hex
        )
    )
    receipt = subject.run(output)
    record_property("artifact_directory", str(output))
    record_property("owned_database_name", receipt["identity"]["database"])
    record_property("owned_database_oid", receipt["identity"]["oid"])
    assert receipt["status"] == "backend_verified"
