"""Pure evidence-boundary tests: no PG, scheduler, API or browser resources."""

import copy
import hashlib
import json
import struct
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import UUID

import backup_schedule_live_pg as support
import pytest


@pytest.fixture(autouse=True)
def historical_v1_schedule_namespace(monkeypatch):
    """Exercise the saved0046 protocol without changing the current service."""
    original = support.schedule
    current_contract = original.CONTRACT
    frozen = SimpleNamespace(**(vars(original) | {"CONTRACT": "local-backup-schedule-status/v1"}))
    monkeypatch.setattr(support, "schedule", frozen)
    yield frozen
    assert original.CONTRACT == current_contract


def test_window_uses_the_original_next_beijing_0300_without_changing_time():
    clock = datetime(2026, 10, 25, 1, tzinfo=UTC)
    assert support.deadline_window(200, clock=clock, monotonic=0) == "2026-10-25T19:00:00+00:00"


@pytest.mark.parametrize("seconds", [229, 230])
def test_window_near_real_schedule_refuses_resource_preparation(seconds):
    boundary = datetime(2026, 10, 25, 19, tzinfo=UTC)
    with pytest.raises(AssertionError):
        support.deadline_window(200, clock=boundary - timedelta(seconds=seconds), monotonic=0)


def test_exact_boundary_selects_the_next_day_without_backdating():
    clock = datetime(2026, 10, 25, 19, tzinfo=UTC)
    assert support.deadline_window(200, clock=clock, monotonic=0) == "2026-10-26T19:00:00+00:00"


def test_saved_json_rejects_duplicates_and_nonfinite_but_preserves_geometry_floats(tmp_path):
    path = tmp_path / "evidence.json"
    path.write_bytes(b'{"width":44.5}')
    assert support.read(path) == {"width": 44.5}
    for body in (b'{"a":1,"a":2}', b'{"a":NaN}'):
        path.write_bytes(body)
        with pytest.raises((AssertionError, ValueError)):
            support.read(path)


def test_actual_bytes_are_reopened_instead_of_accepting_a_saved_digest(tmp_path):
    descriptor = support.blob(tmp_path, "actual.bin", b"original")
    assert support.reopen(tmp_path, descriptor) == b"original"
    (tmp_path / "actual.bin").write_bytes(b"changed")
    with pytest.raises(AssertionError):
        support.reopen(tmp_path, descriptor)


def test_status_task_presence_and_not_due_never_stand_in_for_a_known_archive():
    value = {
        "contract": "local-backup-schedule-status/v1",
        "checked_at": "2026-10-25T01:00:00Z",
        "state": "available",
        "reason_code": None,
        "plan": {
            "id": "a" * 32,
            "task_state": "ready",
            "local_time": "03:00",
            "timezone": "Asia/Shanghai",
            "session_required": True,
            "retention_days": 30,
        },
        "last_run": {"id": "b" * 32, "status": "not_due"},
        "last_archive": None,
    }
    with pytest.raises((AssertionError, TypeError)):
        support.status_matches(value, "a" * 32, "b" * 32, "c" * 32)


@pytest.mark.parametrize("exit_code", [7, None, False])
def test_child_exit_is_not_inferred_from_an_output_claim(tmp_path, exit_code):
    child = {"exit_code": exit_code, "exit_confirmed": True}
    with pytest.raises(AssertionError):
        support.child_check(tmp_path, child)


def test_native_birth_remains_original_decimal_100ns():
    value = {
        "pid": 123,
        "parent_pid": 100,
        "image": "C:/Python/pythonw.exe",
        "created_at_ticks": 134373241969010463,
    }
    assert support.native_record(value)["created_at_ticks"] == "134373241969010463"


def test_api_phase_nested_tuples_survive_exact_outer_receipt_roundtrip(monkeypatch, tmp_path):
    fingerprint = {
        "watchlist_items": "a" * 64,
        "triggers": [("watchlist_items", "frozen", "O", "CREATE TRIGGER frozen")],
        "sequence_definition": [("public", "events_id_seq", "bigint", -(2**63), 2**63 - 1)],
        "sequence_state": [("events_id_seq", (2**63 - 1, False)), ("other_seq", (-(2**63), True))],
    }
    phase = {
        "database_before": fingerprint,
        "database_after": None,
        "unchanged": {"body_sha256": "b" * 64},
    }

    def end(_owned, output, current, _server, _launcher, _deadline, *, port):
        assert port == 8054
        current["database_after"] = copy.deepcopy(fingerprint)
        assert current["database_before"] == current["database_after"]
        support.save(output, "schedule-api.json", current)

    monkeypatch.setattr(support.api, "_end", end)
    support.finish_api(None, tmp_path, phase, None, None, 0)
    receipt = {"api": phase}
    support.save(tmp_path, "receipt-before-cleanup.json", receipt)
    restored = support.read(tmp_path / "receipt-before-cleanup.json")
    assert restored == receipt
    assert phase == support.read(tmp_path / "schedule-api.json")
    assert phase["database_before"]["sequence_state"][0][1][0] == 2**63 - 1
    assert phase["database_after"]["sequence_state"][1][1][0] == -(2**63)
    assert type(phase["database_before"]["sequence_state"][0][1][0]) is int
    assert type(phase["database_after"]["sequence_state"][1][1][1]) is bool
    assert type(fingerprint["triggers"][0]) is tuple
    assert phase["unchanged"] == {"body_sha256": "b" * 64}


@pytest.mark.parametrize(
    "value", [1.0, float("nan"), b"not-a-json-string", {1: "not-a-string-key"}]
)
def test_fingerprint_conversion_does_not_admit_floats_bytes_or_nonstring_keys(value):
    with pytest.raises(AssertionError):
        support.json_fingerprint({"nested": [(value,)]})


def test_second_native_handle_failure_closes_first_without_stopping_process(monkeypatch, tmp_path):
    closed = []
    primary = RuntimeError("synthetic second native-handle admission failure")
    ready = {"server": {"pid": 1}, "launcher": {"pid": 2, "parent_pid": 7}}
    monkeypatch.setattr(support.control, "_listeners", lambda port: [])
    monkeypatch.setattr(support.api, "command", lambda *args, **kwargs: {"pid": 7})
    monkeypatch.setattr(support.api, "ps", lambda *args, **kwargs: [])
    monkeypatch.setattr(support, "child_check", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        support.control, "_read", lambda path: ({"control_directory": "synthetic"}, None)
    )
    monkeypatch.setattr(support.control, "ready", lambda directory: ready)

    class Handle:
        def __init__(self, pid):
            if pid == 2:
                raise primary

        def close(self):
            closed.append(1)

    monkeypatch.setattr(support.control, "NativeProcess", Handle)
    with pytest.raises(RuntimeError) as result:
        support.start_api(None, tmp_path, {}, 0)
    assert result.value is primary and closed == [1]


def test_plain_powershell_start_output_is_not_misparsed_as_json(tmp_path):
    child = {
        "exit_code": 0,
        "exit_confirmed": True,
        "pid": 12,
        "process_identity": {"pid": 12},
        "stdout": support.blob(
            tmp_path, "out.bin", b"Backend ready\r\nCooperative stop available.\r\n"
        ),
        "stderr": support.blob(tmp_path, "err.bin", b""),
    }
    assert support.child_check(tmp_path, child, json_output=False).startswith(b"Backend ready")
    with pytest.raises((ValueError, support.control.ControlError)):
        support.child_check(tmp_path, child)


@pytest.fixture
def saved_browser(tmp_path):
    """Synthetic protocol originals only; never a live browser success claim."""
    root, output = tmp_path, tmp_path / "ui"
    output.mkdir()
    status = {
        "contract": "local-backup-schedule-status/v1",
        "checked_at": "2026-10-25T01:00:01Z",
        "state": "available",
        "reason_code": None,
        "plan": {
            "id": "a" * 32,
            "created_at": "2026-10-25T00:00:00Z",
            "task_state": "ready",
            "next_run_at": "2026-10-25T19:00:00Z",
            "local_time": "03:00",
            "timezone": "Asia/Shanghai",
            "session_required": True,
            "retention_days": 30,
        },
        "last_run": {
            "id": "b" * 32,
            "started_at": "2026-10-25T00:02:00Z",
            "finished_at": "2026-10-25T00:02:01Z",
            "status": "not_due",
            "reason_code": None,
            "backup_id": None,
        },
        "last_archive": {
            "id": "c" * 32,
            "completed_at": "2026-10-25T00:01:00Z",
            "verification": "toc_only",
        },
    }
    assets = {
        "index.html": b"<html>synthetic only</html>",
        "assets/test.js": b"/* synthetic */",
        "assets/test.css": b"body{}",
    }
    manifest = {
        "contract": "local-backup-schedule-browser/v1",
        "schema_revision": support.HEAD,
        "origin": support.ORIGIN,
        "created_at": "2026-10-25T01:00:01Z",
        "identity": {},
        "status": status,
        "assets": {name: hashlib.sha256(body).hexdigest() for name, body in assets.items()},
    }
    support.save(root, "manifest.json", manifest)
    digest = hashlib.sha256(support.raw(root / "manifest.json")).hexdigest()
    log = support.blob(root, "browser.log", b"Synthetic runner boundary\n")
    support.save(
        root,
        "browser-execution.json",
        {
            "started_at": "2026-10-25T01:00:02Z",
            "finished_at": "2026-10-25T01:00:06Z",
            "exit_code": 0,
            "descendants_confirmed": True,
            "log": log,
        },
    )
    projects = {
        "desktop": (1440, 900),
        "tablet": (1024, 768),
        "mobile": (390, 844),
        "narrow320": (320, 844),
    }
    references, tests, proofs = [], [], {}
    for index, (project, (width, height)) in enumerate(projects.items(), 1):
        folder = output / project
        folder.mkdir()
        actual = copy.deepcopy(status)
        actual["checked_at"] = "2026-10-25T01:00:03.500000Z"
        rows = []
        inputs = [
            ("/?page=market", assets["index.html"], "document", "text/html"),
            ("/assets/test.js", assets["assets/test.js"], "script", "application/javascript"),
            ("/assets/test.css", assets["assets/test.css"], "stylesheet", "text/css"),
            ("/api/v1/backup-schedule", json.dumps(actual).encode(), "fetch", "application/json"),
        ]
        for ordinal, (path, body, kind, mime) in enumerate(inputs, 1):
            entry = support.blob(folder, f"http-{ordinal:04d}.bin", body)
            rows.append(
                {
                    "id": ordinal,
                    "phase": "explicit-check" if kind == "fetch" else "initial",
                    "resource_type": kind,
                    "method": "GET",
                    "url": support.ORIGIN + path,
                    "started_at": "2026-10-25T01:00:03Z",
                    "received_at": "2026-10-25T01:00:04Z",
                    "finished_at": "2026-10-25T01:00:04Z",
                    "status": 200,
                    "failure": None,
                    "capture": "actual_bytes",
                    "body_file": project + "/" + entry["file"],
                    "body_sha256": entry["sha256"],
                    "body_bytes": entry["bytes"],
                    "headers": {
                        "content_type": mime,
                        "cache_control": "no-store",
                        "nosniff": "nosniff",
                        "content_length": str(len(body)),
                    },
                }
            )
        shots = []
        for name in ("core.png", "evidence.png"):
            body = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + struct.pack(">II", width, height)
            entry = support.blob(folder, name, body)
            shots.append(
                {
                    "file": project + "/" + name,
                    "sha256": entry["sha256"],
                    "bytes": entry["bytes"],
                    "width": width,
                    "height": height,
                }
            )
        measurement = {
            "client_width": width,
            "scroll_width": width,
            "controls": [{"width": 120, "height": 44, "left": 0, "right": 120, "inside": True}] * 2,
            "text": [{"left": 0, "right": 120}],
        }
        proof = {
            "contract": "local-backup-schedule-browser-proof/v1",
            "project": project,
            "manifest_sha256": digest,
            "started_at": "2026-10-25T01:00:03Z",
            "finished_at": "2026-10-25T01:00:05Z",
            "viewport": {"width": width, "height": height},
            "completed": True,
            "context_closed": True,
            "requests": rows,
            "screenshots": shots,
            "measurements": {"core": measurement, "expanded": measurement},
            "observations": {
                "initial_backup_reads": 0,
                "explicit_backup_reads": 1,
                "reopened_backup_reads": 1,
                "mode": "demo",
                "document_id": str(UUID(int=index)),
            },
            "rejected": [],
            "errors": [],
            "request_guard": "native-fetch-parameter-guard/v1",
            "guard_rejections": [],
            "response_copy_observer": "single-native-backup-summary-copy/v1",
            "response_copy": {
                "url": support.ORIGIN + "/api/v1/backup-schedule",
                "bytes": len(inputs[-1][1]),
                "sha256": hashlib.sha256(inputs[-1][1]).hexdigest(),
                "error": None,
                "body_file": project + "/backup-response-copy.bin",
                "started_at": "2026-10-25T01:00:03Z",
                "finished_at": "2026-10-25T01:00:04Z",
            },
        }
        support.blob(folder, "backup-response-copy.bin", inputs[-1][1])
        support.save(folder, "proof.json", proof)
        proofs[project] = proof
        references.append(
            {
                "project": project,
                "file": project + "/proof.json",
                "sha256": hashlib.sha256(support.raw(folder / "proof.json")).hexdigest(),
            }
        )
        tests.append(
            {
                "projectName": project,
                "status": "expected",
                "results": [{"status": "passed", "errors": []}],
            }
        )
    support.save(
        output,
        "results.json",
        {
            "errors": [],
            "stats": {"expected": 4, "unexpected": 0, "flaky": 0, "skipped": 0},
            "suites": [{"specs": [{"ok": True, "tests": tests}]}],
        },
    )
    (output / "junit.xml").write_bytes(
        b"<testsuites><testsuite>" + b"<testcase/>" * 4 + b"</testsuite></testsuites>"
    )
    support.save(
        output,
        "summary.json",
        {
            "contract": "local-backup-schedule-browser-summary/v1",
            "manifest_sha256": digest,
            "cases": 4,
            "captured_bodies": 16,
            "screenshots": 8,
            "documents": 4,
            "assets": 3,
            "proofs": references,
        },
    )
    return root, output, proofs


def test_saved_browser_reopens_all_four_actual_protocols_and_separate_runner(saved_browser):
    root, output, _ = saved_browser
    assert support.verify_browser(output, root / "manifest.json")["captured_bodies"] == 16


def test_historical_reader_does_not_adopt_current_v2_contract(saved_browser):
    root, _, _ = saved_browser
    value = support.read(root / "manifest.json")["status"]
    value["contract"] = "local-backup-schedule-status/v2"
    with pytest.raises(AssertionError):
        support.status_matches(value, "a" * 32, "b" * 32, "c" * 32)


def test_historical_namespace_keeps_production_v2_and_original_plan_fields(saved_browser):
    from laicai.platform import backup_schedule as current

    assert support.schedule is not current
    assert current.CONTRACT == "local-backup-schedule-status/v2"
    assert support.schedule.CONTRACT == "local-backup-schedule-status/v1"
    root, _, _ = saved_browser
    value = support.read(root / "manifest.json")["status"]
    support.status_matches(value, "a" * 32, "b" * 32, "c" * 32)
    value["plan"]["host_journal_binding"] = "configured"
    with pytest.raises(AssertionError):
        support.status_matches(value, "a" * 32, "b" * 32, "c" * 32)


@pytest.mark.parametrize(
    "checked,accepted",
    [
        ("2026-10-25T01:00:02.968750Z", True),
        ("2026-10-25T01:00:02.968749Z", False),
        ("2026-10-25T01:00:04.031250Z", True),
        ("2026-10-25T01:00:04.031251Z", False),
    ],
)
def test_only_cross_domain_check_clock_has_the_fixed_31250_microsecond_boundary(
    saved_browser, checked, accepted
):
    root, output, proofs = saved_browser
    proof = proofs["mobile"]
    row, copied = proof["requests"][-1], proof["response_copy"]
    value = support.read(output / row["body_file"])
    value["checked_at"] = checked
    body = json.dumps(value).encode()
    (output / row["body_file"]).write_bytes(body)
    (output / copied["body_file"]).write_bytes(body)
    row.update(body_bytes=len(body), body_sha256=hashlib.sha256(body).hexdigest())
    copied.update(bytes=len(body), sha256=hashlib.sha256(body).hexdigest())
    path = output / "mobile/proof.json"
    path.write_text(json.dumps(proof), encoding="utf-8")
    summary = support.read(output / "summary.json")
    summary["proofs"][2]["sha256"] = hashlib.sha256(support.raw(path)).hexdigest()
    (output / "summary.json").write_text(json.dumps(summary), encoding="utf-8")
    if accepted:
        assert support.verify_browser(output, root / "manifest.json")["cases"] == 4
    else:
        with pytest.raises(AssertionError):
            support.verify_browser(output, root / "manifest.json")


@pytest.mark.parametrize(
    "fault",
    [
        "unknown-api",
        "wrong-body",
        "missing-css",
        "runner-error",
        "duplicate-document",
        "late-clock",
        "bad-header",
        "guard-rejected",
        "missing-copy",
        "different-copy",
        "pw-body-uncollected",
        "copy-too-late",
    ],
)
def test_saved_browser_rejects_wrong_originals_without_filling_missing_bytes(saved_browser, fault):
    root, output, proofs = saved_browser
    proof = proofs["mobile"]
    if fault == "unknown-api":
        proof["requests"][-1]["url"] = support.ORIGIN + "/api/v1/unknown"
    elif fault == "wrong-body":
        (output / "mobile/http-0001.bin").write_bytes(b"changed")
    elif fault == "missing-css":
        proof["requests"] = [r for r in proof["requests"] if r["resource_type"] != "stylesheet"]
    elif fault == "runner-error":
        execution = support.read(root / "browser-execution.json")
        execution["descendants_confirmed"] = False
        (root / "browser-execution.json").write_text(json.dumps(execution), encoding="utf-8")
    elif fault == "duplicate-document":
        proof["observations"]["document_id"] = proofs["desktop"]["observations"]["document_id"]
    elif fault == "late-clock":
        row = proof["requests"][-1]
        value = support.read(output / row["body_file"])
        value["checked_at"] = "2026-10-25T01:00:04.031251Z"
        body = json.dumps(value).encode()
        (output / row["body_file"]).write_bytes(body)
        row.update(body_bytes=len(body), body_sha256=hashlib.sha256(body).hexdigest())
    elif fault == "bad-header":
        proof["requests"][-1]["headers"]["authorization"] = "unexpected"
    elif fault == "guard-rejected":
        proof["guard_rejections"] = ["unknown_native_fetch"]
    elif fault == "missing-copy":
        proof["response_copy"] = None
    elif fault == "different-copy":
        copied = proof["response_copy"]
        body = b"different actual bytes"
        (output / copied["body_file"]).write_bytes(body)
        copied.update(bytes=len(body), sha256=hashlib.sha256(body).hexdigest())
    elif fault == "pw-body-uncollected":
        proof["requests"][-1].update(
            capture="failed", body_file=None, body_bytes=None, body_sha256=None
        )
    elif fault == "copy-too-late":
        proof["response_copy"]["finished_at"] = "2026-10-25T01:00:05.000001Z"
    (output / "mobile/proof.json").write_text(json.dumps(proof), encoding="utf-8")
    with pytest.raises((AssertionError, ValueError)):
        support.verify_browser(output, root / "manifest.json")
