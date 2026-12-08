"""Explicit opt-in, new-owned TEST normal source/API/Worker/built-UI chain."""

import copy
import json
import os
import time
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4
from xml.etree import ElementTree

import dataset_preparation_live_pg as support
import pytest
from test_release_results_pg import FLAGS, CleanupUnconfirmed
from test_release_results_pg import owned as owned


@pytest.mark.integration
@pytest.mark.skipif(
    any(os.environ.get(flag) != "1" for flag in (*FLAGS, support.FLAG)),
    reason="Explicit new-owned reviewed dataset preparation and isolation opt-ins required",
)
def test_normal_reviewed_dataset_preparation_api_browser_worker(owned, record_property):
    owned.outcome_unconfirmed = True
    output = support.ROOT / "artifacts" / ("reviewed-dataset-preparation-normal-" + uuid4().hex)
    support.control._private(output, create=True)
    record_property("artifact_directory", str(output))
    receipt = {"contract": support.CONTRACT, "status": "unknown", "started_at": support.now()}
    primary = None
    try:
        shared = datetime.fromisoformat(os.environ["LAICAI_RELEASE_RESULTS_CASE_DEADLINE"])
        assert shared.utcoffset() is not None
        remaining = (shared - datetime.now(UTC)).total_seconds()
        assert remaining >= 160
        support.exercise(owned, output, receipt, time.monotonic() + min(200, remaining - 5))
        receipt.update(status="passed", finished_at=support.now())
        support.save(output, "receipt-candidate.json", receipt)
        support.revalidate(output, receipt_name="receipt-candidate.json")
    except BaseException as error:
        primary = error
        receipt.update(
            status="unknown", reason_code="REVIEWED_DATASET_PREPARATION_CHAIN_UNCONFIRMED"
        )
        cursor, frames = error.__traceback__, []
        while cursor is not None and len(frames) < 64:
            path = support.Path(cursor.tb_frame.f_code.co_filename).resolve()
            frames.append(
                {
                    "file": path.relative_to(support.ROOT).as_posix()
                    if path.is_relative_to(support.ROOT)
                    else "external",
                    "line": cursor.tb_lineno,
                }
            )
            cursor = cursor.tb_next
        receipt["failure_frames"] = frames
    receipt["finished_at"] = support.now()
    support.save(output, "receipt.json", receipt)
    if primary is not None:
        raise CleanupUnconfirmed() from primary
    try:
        support.revalidate(output)
    except BaseException as error:
        raise CleanupUnconfirmed() from error
    for claim in support.CLAIMS:
        record_property(claim, True)
    owned.outcome_unconfirmed = False


def source_prefix():
    """Synthetic metadata only; contains no prices, approval or live-worker claim."""
    start = datetime(2026, 10, 24, tzinfo=UTC)
    run_id, release_id = (
        "384787cb-fb19-473c-a4ae-dc73cdf421e3",
        "d9c44aa5-9b97-46e8-ac25-c287c706b730",
    )
    dataset, report = "a" * 64, "b" * 64

    def stamp(n):
        return (start + timedelta(seconds=n)).isoformat()

    identity = {
        "release_id": release_id,
        "dataset_id": dataset,
        "instrument_id": "XSHG:510300",
        "data_mode": "real",
    }
    queued0 = {
        **identity,
        "id": run_id,
        "status": "queued",
        "reason_code": None,
        "attempt": 0,
        "created_at": stamp(0),
        "updated_at": stamp(0),
        "next_attempt_at": None,
        "lease_until": None,
        "report_id": None,
    }
    queued1 = {**queued0, "attempt": 1, "lease_until": stamp(300)}
    running = {**queued1, "status": "running", "updated_at": stamp(1)}
    succeeded = {
        **running,
        "status": "succeeded",
        "updated_at": stamp(2),
        "lease_until": None,
        "report_id": report,
    }
    aq = {
        "run_id": run_id,
        "number": 1,
        "status": "queued",
        "reason_code": None,
        "queued_at": stamp(0),
        "started_at": None,
        "finished_at": None,
    }
    ar = {**aq, "status": "running", "started_at": stamp(1)}
    af = {**ar, "status": "succeeded", "finished_at": stamp(2)}
    edges = [
        ("backtest_runs", None, queued0),
        ("backtest_runs", queued0, queued1),
        ("backtest_attempts", None, aq),
        ("backtest_runs", queued1, running),
        ("backtest_attempts", aq, ar),
        ("backtest_runs", running, succeeded),
        ("backtest_attempts", ar, af),
    ]
    rows = [
        {
            "id": index + 1,
            "contract": "platform-task-source/v1",
            "source_relation": relation,
            "run_id": run_id,
            "captured_at": stamp(3 + index),
            "operation": "insert" if before is None else "update",
            "before": before,
            "after": after,
            "context": identity if relation == "backtest_attempts" else None,
        }
        for index, (relation, before, after) in enumerate(edges)
    ]
    return rows, [{"id": run_id, "report_id": report}], [af], release_id, dataset


def test_complete_run_and_attempt_prefix_keeps_queued_zero_then_queued_one():
    support.validate_sources(*source_prefix())


@pytest.mark.parametrize(
    "kind",
    [
        "missing_zero",
        "missing_attempt",
        "broken_before",
        "foreign_context",
        "old_report",
        "duplicate_id",
        "wrong_attempt",
    ],
)
def test_truncated_or_substituted_source_capture_cannot_look_complete(kind):
    args = list(copy.deepcopy(source_prefix()))
    rows = args[0]
    if kind == "missing_zero":
        rows.pop(0)
    elif kind == "missing_attempt":
        rows.pop(2)
    elif kind == "broken_before":
        rows[3]["before"]["updated_at"] = "2026-10-23T00:00:00+00:00"
    elif kind == "foreign_context":
        rows[2]["context"]["dataset_id"] = "c" * 64
    elif kind == "old_report":
        rows[5]["after"]["report_id"] = "d" * 64
    elif kind == "duplicate_id":
        rows[-1]["id"] = 1
    else:
        rows[-1]["after"]["number"] = 2
    with pytest.raises((AssertionError, ValueError)):
        support.validate_sources(*args)


@pytest.mark.parametrize("cycle", [1, 2])
def test_scanner_current_generation_allows_release_cursor_and_later_cycle(cycle):
    from test_local_scanner_drain_support import INSTANCE, snapshot

    value = snapshot(cycle)
    release = "d9c44aa5-9b97-46e8-ac25-c287c706b730"
    rows = [json.loads(row) for row in value["operational"]["platform_metadata"]]
    next(row for row in rows if row["key"] == "registered_observation_cursor.real")["value"] = (
        release
    )
    value["operational"]["platform_metadata"] = [json.dumps(row) for row in rows]
    profile, _returned = support.scan_state(value, {"presence": {"instance_id": INSTANCE}}, release)
    assert profile.cycle == cycle


def test_scanner_foreign_release_cursor_is_not_treated_as_empty_success():
    from test_local_scanner_drain_support import INSTANCE, snapshot

    value = snapshot(2)
    rows = [json.loads(row) for row in value["operational"]["platform_metadata"]]
    next(row for row in rows if row["key"] == "registered_observation_cursor.real")["value"] = (
        "foreign-release"
    )
    value["operational"]["platform_metadata"] = [json.dumps(row) for row in rows]
    with pytest.raises(AssertionError):
        support.scan_state(
            value, {"presence": {"instance_id": INSTANCE}}, "d9c44aa5-9b97-46e8-ac25-c287c706b730"
        )


@pytest.fixture
def fake_http(monkeypatch):
    state = SimpleNamespace(
        status=403,
        body=b'{"detail":{"code":"DERIVED_EXPORT_NOT_ALLOWED"}}',
        headers={
            "Content-Type": "application/json",
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )

    class Response:
        def __enter__(self):
            self.status, self.headers = state.status, state.headers
            return self

        def __exit__(self, *_args):
            pass

        def read(self, maximum):
            return state.body[:maximum]

    monkeypatch.setattr(
        support, "build_opener", lambda *_args: SimpleNamespace(open=lambda *_a, **_k: Response())
    )
    return state


def test_actual_http_bytes_are_saved_before_status_or_header_admission(tmp_path, fake_http):
    fake_http.status = 500
    entries = []
    with pytest.raises(AssertionError):
        support.http(tmp_path, entries, "/api/v1/example", expected=403)
    assert entries[0]["status"] == 500
    assert support.reopen(tmp_path, entries[0]["body"]) == fake_http.body
    assert support.read(tmp_path / "http-000.json") == entries[0]


@pytest.mark.parametrize("changed", ["attachment", "cache", "nosniff", "mime"])
def test_restricted_export_transport_is_closed(tmp_path, fake_http, changed):
    if changed == "attachment":
        fake_http.headers["Content-Disposition"] = 'attachment; filename="leak.csv"'
    elif changed == "cache":
        fake_http.headers["Cache-Control"] = "public"
    elif changed == "nosniff":
        fake_http.headers.pop("X-Content-Type-Options")
    else:
        fake_http.headers["Content-Type"] = "text/html"
    with pytest.raises((AssertionError, KeyError)):
        support.http(
            tmp_path,
            [],
            "/api/v1/backtests/reports/" + "a" * 64 + "/export?format=csv",
            expected=403,
        )


@pytest.mark.parametrize("exit_code", [0, 17, None])
def test_browser_original_exit_and_descendant_outcome_are_not_replaced(
    tmp_path, monkeypatch, exit_code
):
    import dataset_preparation_browser as verifier

    calls = []

    def execute(command, environment, logfile, timeout):
        calls.append((command, environment, logfile, timeout))
        if exit_code is None:
            raise RuntimeError("fake-executor-unconfirmed")
        return exit_code

    monkeypatch.setattr(support.browser, "_execute", execute)
    monkeypatch.setattr(verifier, "verify_browser", lambda *_args: {"fake-verifier": True})
    output, manifest = tmp_path / "ui", tmp_path / "manifest.json"
    if exit_code == 0:
        assert support.run_browser(output, manifest, time.monotonic() + 160) == {
            "fake-verifier": True
        }
    else:
        with pytest.raises((AssertionError, RuntimeError)):
            support.run_browser(output, manifest, time.monotonic() + 160)
    proof = support.read(tmp_path / "browser-execution.json")
    assert proof["exit_code"] == exit_code and proof["descendants_confirmed"] is (
        exit_code is not None
    )
    arguments, environment, _log, timeout = calls[0]
    assert (
        arguments[-3:] == ["--workers=1", "--retries=0", "--global-timeout=90000"]
        and timeout == 100
    )
    assert environment[support.BROWSER_FLAG] == environment["LAICAI_E2E_DATABASE_ISOLATED"] == "1"
    assert not any(
        key.upper().startswith("PG") or key == "LAICAI_DATABASE_URL" for key in environment
    )


@pytest.fixture
def empty_pg_xml(tmp_path):
    identity = {
        "database": "laicai_test_process_" + "2" * 32,
        "oid": 222,
        "owner": "laicai",
        "owner_oid": 10,
        "marker": "laicai-process-smoke-owner:" + "3" * 32,
        "system_identifier": "123",
    }
    original = {
        **identity,
        "database": "laicai_test_process_" + "1" * 32,
        "oid": 111,
        "marker": "laicai-process-smoke-owner:" + "4" * 32,
    }
    report = ElementTree.Element("testsuites")
    suite = ElementTree.SubElement(
        report, "testsuite", tests="1", failures="0", errors="0", skipped="0"
    )
    case = ElementTree.SubElement(
        suite, "testcase", name=support.EMPTY_CASE, classname="tests.test_dataset_preparation_pg"
    )
    properties = ElementTree.SubElement(case, "properties")
    mapping = {
        **dict.fromkeys(support.EMPTY_CLAIMS, "True"),
        "owned_database_cleanup_confirmed": "True",
        "owned_test_identity": json.dumps(identity),
    }
    for key, value in mapping.items():
        ElementTree.SubElement(properties, "property", name=key, value=value)
    entry = {
        "contract": "reviewed-dataset-preparation-original-child/v1",
        "name": "empty-pg-child",
        "pid": 1234,
        "process_identity": {
            "pid": 1234,
            "created_at_ticks": 134000000000000000,
            "witness": "original_windows_process_handle",
        },
        "exit_code": 0,
        "exit_confirmed": True,
        "stdout": support.blob(tmp_path, "empty.stdout.bin", b"one fake test"),
        "stderr": support.blob(tmp_path, "empty.stderr.bin", b""),
        "arguments": [
            str(support.api.PYTHON),
            "-m",
            "pytest",
            "backend/tests/test_dataset_preparation_pg.py::" + support.EMPTY_CASE,
            "-q",
            "--tb=no",
            "--junitxml=" + str(tmp_path / "empty-pg-junit.xml"),
        ],
    }

    def publish():
        (tmp_path / "empty-pg-junit.xml").write_bytes(ElementTree.tostring(report))
        path = tmp_path / "empty-pg-child.json"
        if path.exists():
            path.unlink()
        support.save(tmp_path, "empty-pg-child.json", entry)

    publish()
    return SimpleNamespace(
        output=tmp_path,
        original=original,
        identity=identity,
        suite=suite,
        case=case,
        properties=properties,
        entry=entry,
        publish=publish,
    )


def test_empty_asgi_child_is_separate_owned_database_and_closed_junit(empty_pg_xml):
    item = empty_pg_xml
    proof = support.validate_empty_pg(item.output, item.entry, item.original)
    assert proof["identity"] == item.identity and proof["cleanup_confirmed"] is True
    assert proof["kind"] == "normal_ASGI_owned_PG_no_listener_no_worker"


@pytest.mark.parametrize(
    "kind",
    [
        "skip",
        "failure",
        "foreign_case",
        "duplicate_property",
        "missing_claim",
        "same_database",
        "foreign_system",
        "boolean_exit",
        "false_cleanup",
        "missing_stdout",
    ],
)
def test_empty_child_failure_or_identity_substitution_cannot_be_admitted(empty_pg_xml, kind):
    item = empty_pg_xml
    if kind == "skip":
        item.suite.set("skipped", "1")
        ElementTree.SubElement(item.case, "skipped")
    elif kind == "failure":
        item.suite.set("failures", "1")
        ElementTree.SubElement(item.case, "failure")
    elif kind == "foreign_case":
        item.case.set("name", "old_accepted_case")
    elif kind == "duplicate_property":
        item.properties.append(copy.deepcopy(item.properties[0]))
    elif kind == "missing_claim":
        item.properties.remove(
            next(p for p in item.properties if p.get("name") in support.EMPTY_CLAIMS)
        )
    elif kind in {"same_database", "foreign_system"}:
        prop = next(p for p in item.properties if p.get("name") == "owned_test_identity")
        changed = dict(item.identity)
        if kind == "same_database":
            changed["database"] = item.original["database"]
        else:
            changed["system_identifier"] = "foreign"
        prop.set("value", json.dumps(changed))
    elif kind == "boolean_exit":
        item.entry["exit_code"] = False
    elif kind == "false_cleanup":
        next(p for p in item.properties if p.get("name") == "owned_database_cleanup_confirmed").set(
            "value", "False"
        )
    else:
        (item.output / "empty.stdout.bin").unlink()
    item.publish()
    with pytest.raises((AssertionError, ValueError)):
        support.validate_empty_pg(item.output, item.entry, item.original)


def lifecycle_log(kind="server"):
    """Synthetic safe-log records, never a replacement for HTTP/native evidence."""
    common = {"time": "2026-10-24T12:00:00.123+00:00", "level": "INFO"}
    rows = [{**common, "event": kind + "_started"}, {**common, "event": "process_diagnostic"}]
    if kind == "server":
        rows.extend(
            {
                **common,
                "event": "http_completed",
                "method": method,
                "status": status,
                "request_id": f"{index:032x}",
            }
            for index, (method, status) in enumerate(
                (("GET", 200), ("POST", 200), ("HEAD", 200), ("GET", 403)), 1
            )
        )
    rows.append({**common, "event": kind + "_stopped"})
    return rows


@pytest.mark.parametrize("kind", ["server", "worker"])
def test_safe_http_records_are_separate_from_exact_lifecycle_pair(kind):
    rows = lifecycle_log(kind)
    body = b"\n".join(json.dumps(row).encode() for row in rows)
    support.validate_lifecycle_log(body, kind)


@pytest.mark.parametrize(
    "changed",
    [
        "missing_stop",
        "duplicate_start",
        "reversed",
        "foreign_event",
        "error_diagnostic",
        "http_failed",
        "bad_request_id",
        "extra_private",
        "wrong_status",
        "wrong_method",
        "bad_clock",
    ],
)
def test_safe_log_schema_or_lifecycle_error_is_never_filtered_away(changed):
    rows = lifecycle_log()
    if changed == "missing_stop":
        rows.pop()
    elif changed == "duplicate_start":
        rows.insert(0, dict(rows[0]))
    elif changed == "reversed":
        rows[0], rows[-1] = rows[-1], rows[0]
    elif changed == "foreign_event":
        rows[1]["event"] = "source_collected"
    elif changed == "error_diagnostic":
        rows[1]["level"] = "ERROR"
    elif changed == "http_failed":
        rows[2]["event"] = "http_failed"
    elif changed == "bad_request_id":
        rows[2]["request_id"] = "caller-controlled\n"
    elif changed == "extra_private":
        rows[2]["message"] = "must-not-be-admitted"
    elif changed == "wrong_status":
        rows[2]["status"] = 500
    elif changed == "wrong_method":
        rows[2]["method"] = "DELETE"
    else:
        rows[0]["time"] = "2026-10-24T12:00:00.123"
    body = b"\n".join(json.dumps(row).encode() for row in rows)
    with pytest.raises((AssertionError, ValueError)):
        support.validate_lifecycle_log(body, "server")
