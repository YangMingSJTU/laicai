"""Closed DTO/byte proofs and fake executor threads only; no process or DB."""

import hashlib
import json
import threading
import time
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from pathlib import Path

import current_worker_alert_browser as browser
import pytest
from test_alert_routes import alert, confirmation
from test_confirmation_source_contract import ACCOUNT, AT, RUN
from test_confirmation_transition_delivery import event, observe, previous, proof

from laicai.platform import confirmation_source_delivery as delivery
from laicai.platform.alert_schemas import AlertItem
from laicai.platform.confirmation_source_contract import validate_confirmation_source_event
from laicai.platform.incident_contract import binding_id
from laicai.platform.incident_schemas import IncidentRow

NOW = AT - timedelta(seconds=20)
H = "a" * 64


def stamp(seconds):
    return (NOW + timedelta(seconds=seconds)).isoformat()


def write(file, value):
    raw = json.dumps(value).encode()
    file.write_bytes(raw)
    return hashlib.sha256(raw).hexdigest()


def fixture_alert(state="active"):
    item = confirmation(scope="fixture")
    item.update(
        object_id=RUN,
        instrument_id="TEST:CONFIRMATION_SOURCE",
        occurred_at=stamp(20),
        reason_code="SOURCE_TEMPORARILY_UNAVAILABLE",
        severity="warning",
        state=state,
        source_status="retry_wait" if state == "active" else "succeeded",
        recovery=None
        if state == "active"
        else {
            "occurred_at": stamp(80),
            "attempt": 2,
            "message": "Synthetic later success",
        },
    )
    item["confirmation"].update(
        account_id=ACCOUNT,
        order_id="d" * 64,
        due_at=stamp(-40),
        next_attempt_at=stamp(80) if state == "active" else None,
    )
    return AlertItem.model_validate(item).model_dump(mode="json")


def page(at, state="baseline", *, all_records=False):
    other = AlertItem.model_validate(alert(scope="fixture")).model_dump(mode="json")
    own = fixture_alert("recovered" if state == "recovered" else "active")
    items = (
        [other]
        if state == "baseline" or (state == "recovered" and not all_records)
        else [own, other]
    )
    active, recovered = (2, 0) if state == "fault" else (1, 1 if state == "recovered" else 0)
    return {
        "scope": "fixture",
        "checked_at": stamp(at),
        "coverage": [
            "market_research",
            "registered_observation",
            "backtest",
            "order_confirmation",
            "corporate_action",
            "account_valuation",
            "account_comparison",
            "prediction_maturity",
            "decision_window",
        ],
        "counts": {"active": active, "waiting": 0, "recovered": recovered, "closed": 0},
        "attention": {
            "contract": "platform-alert-attention/v1",
            "counts": {"active": active, "waiting": 0, "historical_missed": 0},
            "items": [
                {
                    "alert_id": item["id"],
                    "state": "active" if item["state"] == "active" else None,
                    "historical_missed": False,
                    "reason_code": "SOURCE_ACTIVE"
                    if item["state"] == "active"
                    else "SOURCE_TERMINAL",
                    "evidence": None,
                }
                for item in items
            ],
        },
        "filtered_count": len(items),
        "items": items,
        "next_cursor": None,
    }


def incidents(monkeypatch):
    first = event(
        status="failed", reason_code="SOURCE_TEMPORARILY_UNAVAILABLE", attempt=1, updated_at=AT
    )
    first_finding = observe(first)
    fault = IncidentRow(
        incident_id=binding_id(first_finding.binding),
        binding=first_finding.binding,
        first_detected_at=stamp(25),
        version=1,
        event_id="b" * 64,
        state=first_finding.state,
        snapshot=first_finding.snapshot,
        source_occurred_at=first_finding.source_occurred_at,
        detected_at=stamp(25),
        recorded_at=stamp(25),
        acknowledgement=None,
        history_terminal=False,
    )
    raw = first.model_dump(mode="json")
    raw.update(id=2, operation="update", before=deepcopy(raw["after"]), captured_at=stamp(80))
    raw["after"].update(
        status="succeeded", reason_code=None, attempt=2, updated_at=stamp(80), next_attempt_at=None
    )
    current = validate_confirmation_source_event(raw)
    with monkeypatch.context() as patch:
        patch.setattr(
            delivery,
            "prove_confirmation_result",
            lambda *_args, **_kwargs: proof(current, run=2, attempt=1),
        )
        final = delivery.finding(
            None,
            current,
            [first],
            previous(first_finding, identifier=fault.event_id),
            started=AT - timedelta(days=1),
            checked=NOW + timedelta(seconds=85),
        )
    recovered = IncidentRow(
        incident_id=fault.incident_id,
        binding=fault.binding,
        first_detected_at=fault.first_detected_at,
        version=2,
        event_id="c" * 64,
        state=final.state,
        snapshot=final.snapshot,
        source_occurred_at=final.source_occurred_at,
        detected_at=stamp(85),
        recorded_at=stamp(85),
        acknowledgement=None,
        history_terminal=False,
    ).model_dump(mode="json")
    timeline = {
        "scope": "fixture",
        "incident_id": fault.incident_id,
        "head_event_id": recovered["event_id"],
        "checked_at": stamp(86),
        "watermark": 2,
        "total_events": 2,
        "items": [
            {
                "sequence": 2,
                "event_type": "observed",
                "previous_event_id": fault.event_id,
                "record": recovered,
            },
            {
                "sequence": 1,
                "event_type": "observed",
                "previous_event_id": None,
                "record": fault.model_dump(mode="json"),
            },
        ],
        "next_cursor": None,
    }
    history = {
        "scope": "fixture",
        "checked_at": stamp(134),
        "history_complete": False,
        "watermark": 2,
        "counts": {
            "total": 1,
            "unacknowledged": 1,
            "acknowledged": 0,
            "open": 0,
            "waiting": 0,
            "recovered": 1,
            "closed": 0,
            "unverified": 0,
            "historical": 0,
        },
        "filtered_count": 1,
        "items": [recovered],
        "next_cursor": None,
    }
    return recovered, timeline, history


def results(tmp_path, monkeypatch):
    monkeypatch.setattr(browser, "ARTIFACTS", tmp_path)
    control = tmp_path / "case"
    control.mkdir()
    output = control / "owned"
    output.mkdir()
    assets_raw = {"index.html": b"<html>closed TEST</html>", "assets/main.js": b"// closed TEST"}
    manifest = browser.build_manifest(
        created_at=stamp(1),
        assets={k: hashlib.sha256(v).hexdigest() for k, v in assets_raw.items()},
        run_id=RUN,
        account_id=ACCOUNT,
        order_id="d" * 64,
        instrument_id="TEST:CONFIRMATION_SOURCE",
        control_dir=control,
    )
    manifest_file = control / "manifest.json"
    digest = write(manifest_file, manifest)
    row, service_timeline, history = incidents(monkeypatch)
    service_hash = write(
        control / "service-recovery.json",
        {
            "contract": "worker-alert-service-recovery/v1",
            "run_id": RUN,
            "incident": row,
            "timeline": service_timeline,
        },
    )
    timeline = {**deepcopy(service_timeline), "checked_at": stamp(135)}
    suites = []
    for project, (width, height) in browser.PROJECTS.items():
        folder = output / "browser" / project
        folder.mkdir(parents=True)
        baseline = {"at": stamp(4), "summary": page(3), "client_width": width}
        fault = {
            "at": stamp(66),
            "summary": page(65, "fault"),
            "client_width": width,
            "alert": fixture_alert(),
        }
        recovery = {"at": stamp(131), "summary": page(130, "recovered"), "client_width": width}
        all_page = page(133, "recovered", all_records=True)
        http = []

        def response(route, data, at, phase="baseline", *, asset=False, http=http, folder=folder):
            identifier = len(http) + 1
            raw = data if asset else json.dumps(data).encode()
            name = f"actual-response-{identifier:03}.bin"
            (folder / name).write_bytes(raw)
            parsed = browser.urlsplit(browser.ORIGIN + route)
            http.append(
                {
                    "id": identifier,
                    "phase": phase,
                    "method": "GET",
                    "url": browser.ORIGIN + route,
                    "path": parsed.path,
                    "query": "?" + parsed.query if parsed.query else "",
                    "status": 200,
                    "headers": {}
                    if asset
                    else {"cache-control": "no-store", "content-type": "application/json"},
                    "received_at": stamp(at + 0.1),
                    "captured_at": stamp(at + 0.2),
                    "capture": "actual_body_saved",
                    "byte_length": len(raw),
                    "sha256": hashlib.sha256(raw).hexdigest(),
                    "body_file": name,
                }
            )

        response("/?page=market", assets_raw["index.html"], 2.5, asset=True)
        response("/assets/main.js", assets_raw["assets/main.js"], 2.6, asset=True)
        active = "/api/v1/system/alerts?scope=fixture&status=active&limit=20"
        response(active, baseline["summary"], 3)
        response(active, page(3.1), 3.1)
        response(active, fault["summary"], 65, "automatic_fault")
        response(active, page(67, "fault"), 67, "manual_fault")
        response(active, recovery["summary"], 130, "automatic_recovery")
        response(active.replace("status=active", "status=all"), all_page, 133, "verified")
        response(
            "/api/v1/system/incidents?scope=fixture&status=unacknowledged&limit=20",
            history,
            134,
            "verified",
        )
        response(
            f"/api/v1/system/incidents/{row['incident_id']}/events?scope=fixture&head_event_id={row['event_id']}&watermark=2&limit=20",
            timeline,
            135,
            "verified",
        )
        screenshots = {}
        for name in ("baseline.png", "fault.png", "frozen-recovery.png", "verified-recovery.png"):
            raw = (
                b"\x89PNG\r\n\x1a\n"
                + b"\0" * 8
                + width.to_bytes(4, "big")
                + height.to_bytes(4, "big")
            )
            (folder / name).write_bytes(raw)
            screenshots[name] = hashlib.sha256(raw).hexdigest()
        write(
            folder / "worker-alert-proof.json",
            {
                "contract": browser.PROOF_CONTRACT,
                "project": project,
                "manifest_sha256": digest,
                "run_id": RUN,
                "account_id": ACCOUNT,
                "order_id": "d" * 64,
                "instrument_id": manifest["instrument_id"],
                "client_width": width,
                "started_at": stamp(2.4),
                "finished_at": stamp(137),
                "completed": True,
                "baseline": baseline,
                "fault": fault,
                "recovery": recovery,
                "verified": {
                    "at": stamp(136),
                    "list": all_page,
                    "alert": fixture_alert("recovered"),
                    "incidents": history,
                    "incident": row,
                    "timeline": timeline,
                    "service_recovery_sha256": service_hash,
                    "fault_list_checked_at": stamp(67),
                    "baseline_list_checked_at": stamp(3.1),
                    "fault_summary_received_at": stamp(65.1),
                    "recovery_summary_received_at": stamp(130.1),
                },
                "http": http,
                "screenshots": screenshots,
                "rejected": [],
                "errors": [],
                "request_failures": [],
            },
        )
        for kind, value in (("baseline", baseline), ("fault", fault)):
            write(
                control / f"browser-{project}-{kind}.json",
                {
                    "contract": f"worker-alert-browser-{kind}/v1",
                    "project": project,
                    "manifest_sha256": digest,
                    **{key: value[key] for key in ("at", "summary", "client_width")},
                },
            )
        suites.append(
            {
                "specs": [
                    {
                        "ok": True,
                        "tests": [
                            {
                                "projectName": project,
                                "expectedStatus": "passed",
                                "status": "expected",
                                "results": [
                                    {
                                        "status": "passed",
                                        "errors": [],
                                        "retry": 0,
                                        "startTime": stamp(2.4),
                                    }
                                ],
                            }
                        ],
                    }
                ]
            }
        )
    write(
        output / "playwright-results.json",
        {
            "stats": {
                "expected": 4,
                "unexpected": 0,
                "flaky": 0,
                "skipped": 0,
                "startTime": stamp(2),
            },
            "errors": [],
            "suites": suites,
        },
    )
    (output / "browser.log").write_bytes(b"")
    return output, manifest_file, manifest, digest


def verify(output, manifest, digest, **changes):
    values = {
        "api_ready_at": stamp(0),
        "started_at": stamp(2),
        "finished_at": stamp(138),
        "runner_exit_code": 0,
        "runner_exit_confirmed": True,
        "descendants_confirmed": True,
    }
    return browser.verify_results(output, manifest, digest, **(values | changes))


def test_complete_saved_nonzero_aggregate_chain_and_replay(tmp_path, monkeypatch):
    output, file, manifest, digest = results(tmp_path, monkeypatch)
    receipt = verify(output, manifest, digest)
    assert receipt["projects"] == sorted(browser.PROJECTS)
    assert receipt["witness"] == "original_job_executor_result"
    monkeypatch.setattr(browser, "asset_manifest", lambda: manifest["assets"])
    monkeypatch.setattr(browser.executor, "_execute", lambda *_: pytest.fail("unexpected launch"))
    assert browser.revalidate_saved(output, file, receipt) == receipt


@pytest.mark.parametrize(
    "changes",
    [
        {"runner_exit_code": 1},
        {"runner_exit_code": False},
        {"runner_exit_confirmed": False},
        {"descendants_confirmed": False},
        {"finished_at": stamp(283)},
        {"started_at": stamp(0)},
    ],
)
def test_saved_files_cannot_override_original_runner_outcome(tmp_path, monkeypatch, changes):
    output, _, manifest, digest = results(tmp_path, monkeypatch)
    with pytest.raises(browser.BrowserRejected):
        verify(output, manifest, digest, **changes)


@pytest.mark.parametrize(
    "field,value",
    [
        ("contract", "old/v1"),
        ("completed", False),
        ("project", "mobile-copy"),
        ("client_width", True),
        ("client_width", 1),
        ("manifest_sha256", "e" * 64),
        ("run_id", "4" * 64),
        ("errors", ["PRIVATE"]),
        ("rejected", ["PRIVATE"]),
        ("request_failures", ["PRIVATE"]),
    ],
)
def test_partial_or_other_project_proof_rejected(tmp_path, monkeypatch, field, value):
    output, _, manifest, digest = results(tmp_path, monkeypatch)
    file = output / "browser/desktop/worker-alert-proof.json"
    data = json.loads(file.read_bytes())
    data[field] = value
    write(file, data)
    with pytest.raises(browser.BrowserRejected) as error:
        verify(output, manifest, digest)
    assert "PRIVATE" not in str(error.value)


@pytest.mark.parametrize(
    "kind",
    [
        "body",
        "digest",
        "byte_length",
        "headers",
        "method",
        "origin",
        "unknown_api",
        "query_duplicate",
        "fault_phase",
        "recovery_phase",
        "capture",
        "http_clock",
        "asset",
        "screenshot",
        "baseline",
        "service",
        "command",
        "recovered_empty",
        "history_missing",
        "timeline_fault_missing",
        "count_boolean",
    ],
)
def test_actual_bytes_phases_clocks_and_exact_recovery_required(tmp_path, monkeypatch, kind):
    output, _, manifest, digest = results(tmp_path, monkeypatch)
    folder = output / "browser/desktop"
    file = folder / "worker-alert-proof.json"
    data = json.loads(file.read_bytes())
    http = data["http"][4]
    if kind == "body":
        (folder / http["body_file"]).write_bytes(b"{}")
    elif kind in {"digest", "byte_length", "headers", "method", "capture"}:
        field, value = {
            "digest": ("sha256", H),
            "byte_length": ("byte_length", True),
            "headers": ("headers", {}),
            "method": ("method", "POST"),
            "capture": ("capture", "planned_body"),
        }[kind]
        http[field] = value
    elif kind == "origin":
        http["url"] = http["url"].replace("127.0.0.1", "localhost")
    elif kind == "unknown_api":
        http["url"] = browser.ORIGIN + "/api/v1/private?scope=fixture"
    elif kind == "query_duplicate":
        http["url"] += "&scope=fixture"
    elif kind == "fault_phase":
        http["phase"] = "manual_fault"
    elif kind == "recovery_phase":
        data["http"][6]["phase"] = "manual_fault"
    elif kind == "http_clock":
        http["received_at"] = stamp(64)
    elif kind == "asset":
        data["http"][0]["sha256"] = H
    elif kind == "screenshot":
        (folder / "fault.png").write_bytes(b"not PNG")
    elif kind == "baseline":
        (Path(manifest["control_dir"]) / "browser-desktop-baseline.json").write_bytes(b"{}")
    elif kind == "service":
        data["verified"]["service_recovery_sha256"] = H
    elif kind == "command":
        data["verified"]["incident"]["snapshot"]["confirmation_transition"]["result"][
            "command_key"
        ] += ":wrong"
    elif kind == "recovered_empty":
        data["verified"]["list"] = page(133, "recovered")
    elif kind == "history_missing":
        data["verified"]["incidents"]["items"] = []
    elif kind == "timeline_fault_missing":
        data["verified"]["timeline"]["items"].pop()
    elif kind == "count_boolean":
        data["fault"]["summary"]["attention"]["counts"]["active"] = True
    write(file, data)
    with pytest.raises(browser.BrowserRejected):
        verify(output, manifest, digest)


@pytest.mark.parametrize(
    "kind", ["skipped", "flaky", "failed", "duplicate", "retried", "false_retry"]
)
def test_all_four_original_first_attempts_must_pass(tmp_path, monkeypatch, kind):
    output, _, manifest, digest = results(tmp_path, monkeypatch)
    file = output / "playwright-results.json"
    data = json.loads(file.read_bytes())
    if kind in {"skipped", "flaky"}:
        data["stats"][kind] = 1
    elif kind == "duplicate":
        data["suites"][-1] = data["suites"][0]
    else:
        result = data["suites"][0]["specs"][0]["tests"][0]["results"][0]
        result["status" if kind == "failed" else "retry"] = (
            "failed" if kind == "failed" else False if kind == "false_retry" else 1
        )
    write(file, data)
    with pytest.raises((browser.BrowserRejected, browser.executor.BrowserRejected)):
        verify(output, manifest, digest)


def runnable(tmp_path, monkeypatch):
    monkeypatch.setattr(browser, "ARTIFACTS", tmp_path)
    for flag in browser.FLAGS:
        monkeypatch.setenv(flag, "1")
    for key in ("NODE", "CLI", "CONFIG"):
        file = tmp_path / key
        file.write_bytes(b"fixed")
        monkeypatch.setattr(browser, key, file)
    control = tmp_path / "case"
    control.mkdir()
    created = datetime.now(UTC) - timedelta(seconds=1)
    manifest = browser.build_manifest(
        created_at=created.isoformat(),
        assets={"index.html": H},
        run_id=RUN,
        account_id=ACCOUNT,
        order_id="d" * 64,
        instrument_id="TEST:CONFIRMATION_SOURCE",
        control_dir=control,
    )
    file = control / "manifest.json"
    write(file, manifest)
    monkeypatch.setattr(browser, "asset_manifest", lambda: manifest["assets"])
    return control / "owned", file, created - timedelta(seconds=1)


def test_default_opt_out_reads_nothing_and_starts_nothing(monkeypatch):
    for flag in browser.FLAGS:
        monkeypatch.delenv(flag, raising=False)
    monkeypatch.setattr(browser, "_document", lambda *_: pytest.fail("artifact read"))
    monkeypatch.setattr(browser.executor, "_execute", lambda *_: pytest.fail("launch"))
    with pytest.raises(browser.BrowserRejected, match="OPT_IN_REQUIRED"):
        with browser.owned_browser(Path("ignored"), Path("ignored"), NOW):
            pytest.fail("entered")


def test_minimal_environment_drops_database_credentials_preloads_and_proxies(monkeypatch):
    for key in (
        "DATABASE_URL",
        "PGPASSWORD",
        "HTTP_PROXY",
        "PATH",
        "NODE_OPTIONS",
        "npm_config_script_shell",
    ):
        monkeypatch.setenv(key, "PRIVATE")
    value = browser._environment(Path("manifest"), H, Path("output"))
    assert "PRIVATE" not in repr(value)
    assert set(value) <= {
        "SYSTEMROOT",
        "WINDIR",
        "TEMP",
        "TMP",
        "LOCALAPPDATA",
        "APPDATA",
        "USERPROFILE",
        *browser.FLAGS,
        browser.MANIFEST_ENV,
        browser.HASH_ENV,
        browser.OUTPUT_ENV,
        browser.RESULTS_ENV,
        "NO_COLOR",
        "CI",
    }


def test_context_uses_original_executor_fixed_four_worker_command_and_original_deadline(
    tmp_path, monkeypatch
):
    output, file, ready = runnable(tmp_path, monkeypatch)
    seen = {}

    def execute(command, environment, logfile, timeout):
        seen.update(command=command, environment=environment, logfile=logfile, timeout=timeout)
        logfile.write_bytes(b"")
        return 0

    monkeypatch.setattr(browser.executor, "_execute", execute)
    monkeypatch.setattr(browser, "verify_results", lambda *_a, **_k: {"status": "passed"})
    with browser.owned_browser(output, file, ready) as runner:
        original_deadline = runner.deadline
        assert runner.finish() == {"status": "passed"}
        assert runner.deadline == original_deadline
        assert runner.done is True
    assert seen["command"][-3:] == ["--workers=4", "--retries=0", "--global-timeout=270000"]
    assert seen["timeout"] == 280 and seen["logfile"] == output / "browser.log"
    assert seen["environment"][browser.MANIFEST_ENV] == str(file)


def test_original_executor_error_is_not_replaced(tmp_path, monkeypatch):
    output, file, ready = runnable(tmp_path, monkeypatch)
    original = browser.executor.BrowserRejected("CURRENT_API_MONITOR_BROWSER_PROCESS_FAILED")

    def failed(*_args):
        raise original

    monkeypatch.setattr(browser.executor, "_execute", failed)
    with pytest.raises(browser.executor.BrowserRejected) as error:
        with browser.owned_browser(output, file, ready) as runner:
            runner.thread.join(1)
            runner.check()
    assert error.value is original


def test_body_error_preserved_with_unknown_cleanup_in_exception_group(tmp_path, monkeypatch):
    output, file, ready = runnable(tmp_path, monkeypatch)
    release = threading.Event()
    original = RuntimeError("fixed body failure")
    cleanup = browser.executor.BrowserRejected("CURRENT_API_MONITOR_BROWSER_CLEANUP_UNCONFIRMED")

    def failed(*_args):
        release.wait(1)
        raise cleanup

    monkeypatch.setattr(browser.executor, "_execute", failed)
    with pytest.raises(ExceptionGroup) as error:
        with browser.owned_browser(output, file, ready):
            release.set()
            raise original
    assert error.value.exceptions == (original, cleanup)


@pytest.mark.parametrize("timeout", [True, 0, 14, 281, float("nan"), float("inf"), "280"])
def test_invalid_timeout_never_creates_output_or_starts_executor(tmp_path, monkeypatch, timeout):
    output, file, ready = runnable(tmp_path, monkeypatch)
    monkeypatch.setattr(browser.executor, "_execute", lambda *_: pytest.fail("launch"))
    with pytest.raises(browser.BrowserRejected, match="TIMEOUT_INVALID"):
        with browser.owned_browser(output, file, ready, timeout=timeout):
            pytest.fail("entered")
    assert not output.exists()


@pytest.mark.parametrize("raw", [b'{"x":1,"x":2}', b'{"x":NaN}', b"[]", b""])
def test_bounded_documents_reject_duplicates_constants_nonobjects_and_empty(tmp_path, raw):
    file = tmp_path / "input"
    file.write_bytes(raw)
    with pytest.raises((ValueError, browser.BrowserRejected)):
        browser._document(file, 64)


def baseline_runner(output, manifest, digest):
    class Alive:
        def is_alive(self):
            return True

    runner = browser.Runner.__new__(browser.Runner)
    runner.output, runner.manifest, runner.digest = output, manifest, digest
    runner.started_at = NOW + timedelta(seconds=2)
    runner.deadline, runner.thread = time.monotonic() + 1, Alive()
    runner.error, runner.baselines = None, None
    return runner


def test_four_baselines_are_exact_dicts_and_remain_frozen(tmp_path, monkeypatch):
    output, _, manifest, digest = results(tmp_path, monkeypatch)
    runner = baseline_runner(output, manifest, digest)
    values = runner.wait_baselines(timeout=1)
    assert len(values) == 4 and all(type(value) is dict and "at" in value for value in values)
    assert runner.wait_baselines(timeout=1) == values
    file = Path(manifest["control_dir"]) / "browser-desktop-baseline.json"
    changed = json.loads(file.read_bytes())
    changed["at"] = stamp(5)
    write(file, changed)
    with pytest.raises(browser.BrowserRejected, match="BASELINE_INVALID"):
        runner.wait_baselines(timeout=1)


@pytest.mark.parametrize("kind", ["contract", "hash", "project", "width", "clock", "dto", "extra"])
def test_bad_existing_baseline_is_not_ignored_as_not_ready(tmp_path, monkeypatch, kind):
    output, _, manifest, digest = results(tmp_path, monkeypatch)
    runner = baseline_runner(output, manifest, digest)
    file = Path(manifest["control_dir"]) / "browser-desktop-baseline.json"
    data = json.loads(file.read_bytes())
    if kind == "contract":
        data["contract"] = "old/v1"
    elif kind == "hash":
        data["manifest_sha256"] = "f" * 64
    elif kind == "project":
        data["project"] = "mobile"
    elif kind == "width":
        data["client_width"] = True
    elif kind == "clock":
        data["at"] = stamp(0)
    elif kind == "dto":
        data["summary"]["attention"]["counts"]["active"] = True
    else:
        data["PRIVATE"] = "not a transient partial read"
    write(file, data)
    with pytest.raises(browser.BrowserRejected) as error:
        runner.wait_baselines(timeout=1)
    assert "PRIVATE" not in str(error.value)


@pytest.mark.parametrize("timeout", [True, 0, 31, float("nan"), "30"])
def test_baseline_wait_does_not_accept_an_unbounded_or_reset_budget(tmp_path, monkeypatch, timeout):
    output, _, manifest, digest = results(tmp_path, monkeypatch)
    runner = baseline_runner(output, manifest, digest)
    with pytest.raises(browser.BrowserRejected, match="TIMEOUT_INVALID"):
        runner.wait_baselines(timeout=timeout)


@pytest.mark.parametrize("kind", ["existing", "assets", "manifest"])
def test_owned_context_refuses_reuse_or_changed_frozen_inputs(tmp_path, monkeypatch, kind):
    output, file, ready = runnable(tmp_path, monkeypatch)
    if kind == "existing":
        output.mkdir()
    elif kind == "assets":
        monkeypatch.setattr(browser, "asset_manifest", lambda: {})
    else:
        value = json.loads(file.read_bytes())
        value["control_dir"] = str(tmp_path / "other")
        write(file, value)
    monkeypatch.setattr(browser.executor, "_execute", lambda *_: pytest.fail("unexpected launch"))
    with pytest.raises(browser.BrowserRejected):
        with browser.owned_browser(output, file, ready):
            pytest.fail("entered")


@pytest.mark.parametrize("boundary", [31_250, 31_251])
@pytest.mark.parametrize("kind", ["header", "dom"])
def test_original_cross_clock_quantization_exact_bound(tmp_path, monkeypatch, boundary, kind):
    output, _, manifest, digest = results(tmp_path, monkeypatch)
    file = output / "browser/desktop/worker-alert-proof.json"
    data = json.loads(file.read_bytes())
    node_at = (NOW + timedelta(seconds=65) - timedelta(microseconds=boundary)).isoformat()
    data["http"][4]["received_at"] = node_at
    data["verified"]["fault_summary_received_at"] = node_at
    if kind == "dom":
        data["http"][4]["captured_at"] = node_at
        data["fault"]["at"] = node_at
        control = Path(manifest["control_dir"]) / "browser-desktop-fault.json"
        checkpoint = json.loads(control.read_bytes())
        checkpoint["at"] = node_at
        write(control, checkpoint)
    write(file, data)
    if boundary == 31_250:
        assert verify(output, manifest, digest)["status"] == "passed"
    else:
        with pytest.raises(browser.BrowserRejected):
            verify(output, manifest, digest)


def test_quantization_does_not_relax_same_node_clock_order(tmp_path, monkeypatch):
    output, _, manifest, digest = results(tmp_path, monkeypatch)
    file = output / "browser/desktop/worker-alert-proof.json"
    data = json.loads(file.read_bytes())
    data["http"][4]["captured_at"] = stamp(65.099999)
    write(file, data)
    with pytest.raises(browser.BrowserRejected):
        verify(output, manifest, digest)
