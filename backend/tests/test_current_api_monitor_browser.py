"""Offline contracts and fake process trees only; no DB/API/browser resources."""

import hashlib
import io
import json
import sys
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import current_api_monitor_browser as browser
import pytest
from test_task_source_contract import source_event

from laicai.platform import task_source_delivery as delivery
from laicai.platform.incident_schemas import IncidentRow
from laicai.platform.task_source_contract import validate_source_event

NOW = datetime(2026, 10, 21, 1, tzinfo=UTC)
H = "a" * 64


def stamp(seconds):
    return (NOW + timedelta(seconds=seconds)).isoformat()


def wire(state="source_unavailable"):
    raw = source_event()
    raw["captured_at"] = NOW
    raw["after"].update(
        status="blocked",
        reason_code="SOURCE_NOT_VERIFIED",
        attempt=0,
        created_at=stamp(0),
        updated_at=stamp(0),
        next_attempt_at=None,
        kind="backfill",
        window_start=stamp(-10),
        window_end=stamp(3600),
    )
    source = validate_source_event(raw)
    finding = delivery._finding(None, source, [], None, started=NOW - timedelta(days=1))
    row = IncidentRow(
        incident_id="b" * 64,
        binding=finding.binding,
        first_detected_at=stamp(3),
        version=1,
        event_id="c" * 64,
        state=finding.state,
        snapshot=finding.snapshot,
        source_occurred_at=finding.source_occurred_at,
        detected_at=stamp(3),
        recorded_at=stamp(4),
        acknowledgement=None,
        history_terminal=False,
    ).model_dump(mode="json")
    monitor = {
        "contract": "platform-incident-monitor/v2",
        "scope": "fixture",
        "authority": "serving_api",
        "observer_context": H,
        "history_complete": False,
        "checked_at": stamp(6),
        "valid_until": stamp(66),
        "interval_seconds": 60,
        "stale_after_seconds": 180,
        "process_started_at": stamp(-60),
        "enabled": True,
        "state": state,
        "attempt": {
            "cycle": 2,
            "queued_at": stamp(1),
            "started_at": stamp(2),
            "finished_at": stamp(5),
            "outcome": state,
        },
        "last_commit": {
            "cycle": 2,
            "source_checked_at": stamp(3),
            "confirmed_at": stamp(5),
            "source_outcome": "unavailable" if state == "source_unavailable" else "sampled",
            "delivery_outcome": "pending" if state == "delivery_pending" else "no_pending",
        },
    }
    return browser.build_manifest(
        incident=row,
        monitor=monitor,
        source={
            "id": source.id,
            "source_fingerprint": finding.snapshot.task_transition.source_fingerprint,
            "captured_at": stamp(0),
        },
        created_at=stamp(7),
        assets={"index.html": H, "assets/main.js": H},
    )


def write_json(path, value):
    raw = json.dumps(value).encode()
    path.write_bytes(raw)
    return hashlib.sha256(raw).hexdigest()


def results(tmp_path, monkeypatch, manifest=None):
    monkeypatch.setattr(browser, "ARTIFACTS", tmp_path)
    output = tmp_path / "owned"
    output.mkdir()
    manifest = wire() if manifest is None else manifest
    row = manifest["incident"]
    page = {
        "scope": "fixture",
        "checked_at": stamp(10),
        "history_complete": False,
        "watermark": 4,
        "counts": {
            "total": 1,
            "unacknowledged": 1,
            "acknowledged": 0,
            "open": 1,
            "waiting": 0,
            "recovered": 0,
            "closed": 0,
            "unverified": 0,
            "historical": 0,
        },
        "filtered_count": 1,
        "items": [row],
        "next_cursor": None,
    }
    timeline = {
        "scope": "fixture",
        "incident_id": row["incident_id"],
        "head_event_id": row["event_id"],
        "checked_at": stamp(11),
        "watermark": 4,
        "total_events": 1,
        "items": [
            {"sequence": 4, "event_type": "observed", "previous_event_id": None, "record": row}
        ],
        "next_cursor": None,
    }
    suites = []
    for name, (width, height) in browser.PROJECTS.items():
        suites.append(
            {
                "specs": [
                    {
                        "ok": True,
                        "tests": [
                            {
                                "projectName": name,
                                "expectedStatus": "passed",
                                "status": "expected",
                                "results": [
                                    {
                                        "status": "passed",
                                        "errors": [],
                                        "retry": 0,
                                        "startTime": stamp(8),
                                    }
                                ],
                            }
                        ],
                    }
                ]
            }
        )
        folder = output / "browser" / name
        folder.mkdir(parents=True)
        http_hash = write_json(
            folder / "http-proof.json",
            {
                "contract": browser.HTTP_CONTRACT,
                "monitor": {
                    **deepcopy(manifest["monitor"]),
                    "checked_at": stamp(9),
                    "valid_until": stamp(69),
                },
                "incidents": page,
                "timeline": timeline,
            },
        )
        screenshots = {}
        for image in ("summary.png", "details.png", "timeline.png"):
            # Minimal header for the result-oracle unit test, never browser evidence.
            raw = (
                b"\x89PNG\r\n\x1a\n"
                + b"\0" * 8
                + width.to_bytes(4, "big")
                + height.to_bytes(4, "big")
            )
            (folder / image).write_bytes(raw)
            screenshots[image] = hashlib.sha256(raw).hexdigest()
        write_json(
            folder / "monitor-proof.json",
            {
                "contract": browser.PROOF_CONTRACT,
                "project": name,
                "manifest_sha256": H,
                "incident_id": row["incident_id"],
                "event_id": row["event_id"],
                "source_id": manifest["source"]["id"],
                "source_fingerprint": manifest["source"]["source_fingerprint"],
                "observer_context": H,
                "monitor_cycle": 2,
                "client_width": width,
                "layout_checked": True,
                "started_at": stamp(8),
                "finished_at": stamp(12),
                "http_sha256": http_hash,
                "screenshots": screenshots,
            },
        )
    write_json(
        output / "playwright-results.json",
        {
            "stats": {
                "expected": 4,
                "unexpected": 0,
                "flaky": 0,
                "skipped": 0,
                "startTime": stamp(8),
            },
            "errors": [],
            "suites": suites,
        },
    )
    return output, manifest


def verify(output, manifest, **changes):
    args = dict(
        api_ready_at=stamp(-60),
        started_at=stamp(8),
        finished_at=stamp(18),
        runner_exit_code=0,
        runner_exit_confirmed=True,
        descendants_confirmed=True,
    )
    args.update(changes)
    return browser.verify_results(output, manifest, H, **args)


@pytest.mark.parametrize("state", sorted(browser.STATES))
def test_scoped_target_delivery_does_not_require_globally_healthy_monitor(state):
    value = wire(state)
    assert browser.validate_manifest(value) is value


@pytest.mark.parametrize(
    "mutate",
    [
        lambda v: v.update(database="PRIVATE_DATABASE"),
        lambda v: v.update(api_origin="http://127.0.0.1:8000"),
        lambda v: v.update(schema_revision="0033_stock_profiles"),
        lambda v: v["source"].update(id=True),
        lambda v: v["source"].update(source_fingerprint="d" * 64),
        lambda v: v["source"].update(captured_at=stamp(9)),
        lambda v: v["monitor"].update(enabled=False),
        lambda v: v["monitor"].update(state="running"),
        lambda v: v["monitor"]["last_commit"].update(cycle=1),
        lambda v: v["monitor"]["attempt"].update(started_at=stamp(4)),
        lambda v: v["incident"].update(state="closed"),
        lambda v: v["incident"]["snapshot"]["task_transition"]["source"]["after"].update(
            reason_code="PROVIDER_NOT_REGISTERED"
        ),
        lambda v: v["assets"].update({"../credential": H}),
        lambda v: v.update(created_at=stamp(4)),
    ],
)
def test_wrong_or_partial_public_anchor_rejected_without_private_text(mutate):
    value = deepcopy(wire())
    mutate(value)
    with pytest.raises(browser.BrowserRejected) as error:
        browser.validate_manifest(value)
    assert str(error.value) == "CURRENT_API_MONITOR_BROWSER_MANIFEST_INVALID"
    assert "PRIVATE" not in str(error.value)


def test_default_missing_flag_never_reads_artifact_or_launches(monkeypatch):
    for key in browser.FLAGS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(browser, "_document", lambda *_: pytest.fail("artifact read"))
    monkeypatch.setattr(browser, "_execute", lambda *_: pytest.fail("process launch"))
    with pytest.raises(browser.BrowserRejected, match="OPT_IN_REQUIRED"):
        browser.run_browser(Path("ignored"), Path("ignored"), api_ready_at=NOW)


def test_completed_four_project_proofs_are_accepted(tmp_path, monkeypatch):
    output, manifest = results(tmp_path, monkeypatch)
    value = verify(output, manifest)
    assert value["status"] == "passed" and len(value["proofs"]) == 4
    assert set(value) == {
        "status",
        "manifest_sha256",
        "results_sha256",
        "projects",
        "proofs",
        "runner_exit_code",
        "runner_exit_confirmed",
        "descendants_confirmed",
    }


@pytest.mark.parametrize(
    "arguments",
    [
        {"runner_exit_code": 1},
        {"runner_exit_code": False},
        {"runner_exit_confirmed": False},
        {"descendants_confirmed": False},
        {"finished_at": stamp(129)},
        {"started_at": stamp(6)},
    ],
)
def test_files_alone_never_override_failed_or_unknown_process(tmp_path, monkeypatch, arguments):
    output, manifest = results(tmp_path, monkeypatch)
    with pytest.raises(browser.BrowserRejected):
        verify(output, manifest, **arguments)


@pytest.mark.parametrize(
    "kind",
    ["skip", "flaky", "missing", "duplicate", "failed", "retried", "false_retry", "runner_error"],
)
def test_playwright_summary_requires_exact_four_first_attempt_passes(tmp_path, monkeypatch, kind):
    output, manifest = results(tmp_path, monkeypatch)
    file = output / "playwright-results.json"
    value = json.loads(file.read_bytes())
    if kind in {"skip", "flaky"}:
        value["stats"]["skipped" if kind == "skip" else "flaky"] = 1
    elif kind == "missing":
        value["suites"].pop()
    elif kind == "duplicate":
        value["suites"][-1] = value["suites"][0]
    elif kind == "runner_error":
        value["errors"] = [{"message": "PRIVATE"}]
    else:
        result = value["suites"][0]["specs"][0]["tests"][0]["results"][0]
        result["retry" if kind in {"retried", "false_retry"} else "status"] = (
            1 if kind == "retried" else False if kind == "false_retry" else "failed"
        )
    write_json(file, value)
    with pytest.raises(browser.BrowserRejected):
        verify(output, manifest)


@pytest.mark.parametrize(
    "field,bad",
    [
        ("layout_checked", False),
        ("client_width", 1),
        ("manifest_sha256", "e" * 64),
        ("source_id", True),
        ("source_id", 5),
        ("source_fingerprint", "e" * 64),
        ("observer_context", "e" * 64),
        ("monitor_cycle", 1),
        ("finished_at", stamp(50)),
    ],
)
def test_partial_or_other_run_viewport_proof_is_rejected(tmp_path, monkeypatch, field, bad):
    output, manifest = results(tmp_path, monkeypatch)
    file = output / "browser/desktop/monitor-proof.json"
    value = json.loads(file.read_bytes())
    value[field] = bad
    write_json(file, value)
    with pytest.raises(browser.BrowserRejected):
        verify(output, manifest)


@pytest.mark.parametrize(
    "kind",
    [
        "other_observer",
        "missing_target",
        "bad_head",
        "old_read",
        "relabel",
        "hash",
        "png",
        "missing_png",
    ],
)
def test_exact_actual_public_http_and_screenshot_proofs_required(tmp_path, monkeypatch, kind):
    output, manifest = results(tmp_path, monkeypatch)
    folder = output / "browser/desktop"
    http = json.loads((folder / "http-proof.json").read_bytes())
    if kind == "other_observer":
        http["monitor"]["observer_context"] = "e" * 64
    elif kind == "missing_target":
        http["incidents"]["items"] = []
    elif kind == "bad_head":
        http["timeline"]["head_event_id"] = "e" * 64
    elif kind == "old_read":
        http["timeline"]["checked_at"] = stamp(5)
    elif kind == "relabel":
        http["timeline"]["items"][0]["record"]["event_id"] = "e" * 64
    elif kind == "png":
        (folder / "summary.png").write_bytes(b"copied image")
    elif kind == "missing_png":
        (folder / "summary.png").unlink()
    digest = write_json(folder / "http-proof.json", http)
    file = folder / "monitor-proof.json"
    proof = json.loads(file.read_bytes())
    proof["http_sha256"] = H if kind == "hash" else digest
    write_json(file, proof)
    with pytest.raises(browser.BrowserRejected):
        verify(output, manifest)


def test_later_natural_cycle_preserves_original_target_cycle_binding(tmp_path, monkeypatch):
    output, manifest = results(tmp_path, monkeypatch)
    for folder in (output / "browser").iterdir():
        file = folder / "http-proof.json"
        http = json.loads(file.read_bytes())
        monitor = http["monitor"]
        monitor.update(checked_at=stamp(13), valid_until=stamp(73))
        monitor["attempt"].update(
            cycle=3, queued_at=stamp(9), started_at=stamp(10), finished_at=stamp(12)
        )
        monitor["last_commit"].update(cycle=3, source_checked_at=stamp(11), confirmed_at=stamp(12))
        http["incidents"]["checked_at"] = stamp(14)
        http["timeline"]["checked_at"] = stamp(15)
        digest = write_json(file, http)
        file = folder / "monitor-proof.json"
        proof = json.loads(file.read_bytes())
        proof.update(http_sha256=digest, monitor_cycle=3, finished_at=stamp(16))
        write_json(file, proof)
    assert verify(output, manifest)["status"] == "passed"


@pytest.mark.parametrize("kind", ["future", "old_monitor", "reversed_gets", "late_timeline"])
def test_each_http_observation_is_ordered_inside_its_actual_project_run(
    tmp_path, monkeypatch, kind
):
    output, manifest = results(tmp_path, monkeypatch)
    folder = output / "browser/desktop"
    file = folder / "http-proof.json"
    http = json.loads(file.read_bytes())
    if kind == "future":
        http["monitor"].update(checked_at=stamp(86400), valid_until=stamp(86460))
        http["monitor"]["state"] = "late"
    elif kind == "old_monitor":
        http["monitor"].update(checked_at=stamp(7), valid_until=stamp(67))
    elif kind == "reversed_gets":
        http["monitor"].update(checked_at=stamp(11), valid_until=stamp(71))
    else:
        http["timeline"]["checked_at"] = stamp(13)
    digest = write_json(file, http)
    file = folder / "monitor-proof.json"
    proof = json.loads(file.read_bytes())
    proof["http_sha256"] = digest
    write_json(file, proof)
    with pytest.raises(browser.BrowserRejected):
        verify(output, manifest)


def test_minimal_browser_environment_drops_credentials_and_preloads(monkeypatch):
    for key in (
        "DATABASE_URL",
        "PGPASSWORD",
        "HTTP_PROXY",
        "NODE_OPTIONS",
        "npm_config_script_shell",
        "PATH",
    ):
        monkeypatch.setenv(key, "PRIVATE_CANARY")
    value = browser._environment(Path("manifest"), H, Path("output"))
    assert "PRIVATE_CANARY" not in repr(value)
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


class FakeProcess:
    def __init__(self, calls, code=0, data=b"safe output", wait_error=False):
        self.calls, self.code, self.wait_error = calls, code, wait_error
        self.stdout = io.BytesIO(data)

    def poll(self):
        return self.code

    def wait(self, timeout):
        self.calls.append(("wait", timeout))
        if self.wait_error:
            raise TimeoutError
        return self.code

    def terminate(self):
        self.calls.append("direct_terminate")
        self.code = 1

    def close(self):
        self.calls.append("process_close")


def fake_tree(
    monkeypatch,
    *,
    code=0,
    active=False,
    stubborn=False,
    assign_error=False,
    data=b"safe output",
    wait_error=False,
):
    calls = []
    process = FakeProcess(calls, code=code, data=data, wait_error=wait_error)

    class Job:
        def __init__(self):
            self.running = active
            calls.append("job_create")

        def assign(self, value):
            assert value is process
            calls.append("assign")
            if assign_error:
                raise ValueError("PRIVATE")

        def resume(self, value):
            assert value is process
            calls.append("resume")

        def active(self):
            return int(self.running)

        def terminate(self):
            calls.append("job_terminate")
            if not stubborn:
                self.running = False

        def close(self):
            calls.append("job_close")

    tick = [0.0]

    def monotonic():
        tick[0] += 0.1
        return tick[0]

    monkeypatch.setattr(browser, "_Job", Job)
    monkeypatch.setattr(
        browser, "_spawn_suspended", lambda *_: calls.append("suspended") or process
    )
    monkeypatch.setattr(browser.time, "monotonic", monotonic)
    monkeypatch.setattr(browser.time, "sleep", lambda *_: None)
    return calls


def test_process_tree_is_assigned_before_resume_and_confirmed_empty(tmp_path, monkeypatch):
    calls = fake_tree(monkeypatch)
    assert browser._execute(["fixed"], {}, tmp_path / "log", 15) == 0
    assert calls.index("suspended") < calls.index("assign") < calls.index("resume")
    assert "job_close" in calls and "process_close" in calls


@pytest.mark.parametrize(
    "options,code",
    [
        ({"code": 1}, "PROCESS_FAILED"),
        ({"code": None}, "PROCESS_TIMEOUT"),
        ({"assign_error": True, "code": None}, "PROCESS_START_FAILED"),
        ({"active": True}, "CLEANUP_UNCONFIRMED"),
        ({"active": True, "stubborn": True}, "CLEANUP_UNCONFIRMED"),
        ({"wait_error": True}, "CLEANUP_UNCONFIRMED"),
        ({"data": b"x" * (browser.MAX_LOG + 1)}, "LOG_OVERFLOW"),
    ],
)
def test_process_failures_remain_failures_and_owned_descendants_are_stopped(
    tmp_path, monkeypatch, options, code
):
    calls = fake_tree(monkeypatch, **options)
    with pytest.raises(browser.BrowserRejected, match=code):
        browser._execute(["fixed"], {}, tmp_path / "log", 15)
    if options.get("active"):
        assert "job_terminate" in calls
    if options.get("assign_error"):
        assert "resume" not in calls and "direct_terminate" in calls


def test_log_is_bounded_even_when_child_overproduces(tmp_path, monkeypatch):
    fake_tree(monkeypatch, data=b"x" * (browser.MAX_LOG + 8192))
    with pytest.raises(browser.BrowserRejected):
        browser._execute(["fixed"], {}, tmp_path / "log", 15)
    assert (tmp_path / "log").stat().st_size <= browser.MAX_LOG


def test_spawn_uses_suspended_process_and_only_owned_pipe_handles(monkeypatch):
    captured = {}
    api = SimpleNamespace()

    def create(*args):
        captured["args"] = args
        return 100, 101, 102, 103

    api.CreateProcess = create
    monkeypatch.setitem(sys.modules, "_winapi", api)
    monkeypatch.setattr(browser.os, "set_handle_inheritable", lambda *_: None)
    process = browser._spawn_suspended([str(browser.NODE), str(browser.CLI)], {"CI": "1"})
    args = captured["args"]
    assert args[0] == str(browser.NODE) and args[4] is True and args[5] & 0x4
    assert args[6] == {"CI": "1"} and args[7] == str(browser.FRONTEND)
    assert len(args[8].lpAttributeList["handle_list"]) == 2
    assert args[8].hStdOutput == args[8].hStdError
    process.stdout.close()


def test_windows_job_layout_matches_native_64bit_contract():
    assert browser.ctypes.sizeof(browser._Extended) == 144
    assert browser.ctypes.sizeof(browser._Accounting) == 48


@pytest.mark.parametrize("previous", [0, 2, 0xFFFFFFFF])
def test_resume_requires_exact_single_owned_suspension(previous):
    value = browser._Job.__new__(browser._Job)
    value.api = SimpleNamespace(ResumeThread=lambda _: previous)
    process = SimpleNamespace(thread=123, close_thread=lambda: pytest.fail("unexpected close"))
    with pytest.raises(browser.BrowserRejected, match="PROCESS_START_FAILED"):
        value.resume(process)


def test_resume_closes_its_own_thread_only_after_exact_resume():
    closed = []
    value = browser._Job.__new__(browser._Job)
    value.api = SimpleNamespace(ResumeThread=lambda _: 1)
    value.resume(SimpleNamespace(thread=123, close_thread=lambda: closed.append(123)))
    assert closed == [123]


def runnable(tmp_path, monkeypatch):
    for flag in browser.FLAGS:
        monkeypatch.setenv(flag, "1")
    monkeypatch.setattr(browser, "ARTIFACTS", tmp_path)
    manifest = wire()
    file = tmp_path / "manifest.json"
    write_json(file, manifest)
    for name in ("NODE", "CLI", "CONFIG"):
        target = tmp_path / name
        target.write_text("fixed test file")
        monkeypatch.setattr(browser, name, target)
    monkeypatch.setattr(browser, "asset_manifest", lambda: manifest["assets"])

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            assert tz == UTC
            return NOW + timedelta(seconds=10)

    monkeypatch.setattr(browser, "datetime", Clock)
    # _clock uses exact datetime for rejection, so preserve its pure real type.
    monkeypatch.setattr(
        browser,
        "_clock",
        lambda value: (
            datetime.fromisoformat(value.replace("Z", "+00:00")) if type(value) is str else value
        ),
    )
    return file


def test_fixed_runner_entry_has_no_arbitrary_command_and_uses_clean_environment(
    tmp_path, monkeypatch
):
    file = runnable(tmp_path, monkeypatch)
    output = tmp_path / "new-output"
    observed = {}

    def execute(command, environment, logfile, timeout):
        observed.update(command=command, environment=environment, logfile=logfile, timeout=timeout)
        return 0

    def verified(*args, **kwargs):
        assert kwargs["runner_exit_code"] == 0 and kwargs["runner_exit_confirmed"] is True
        assert kwargs["descendants_confirmed"] is True
        return {"status": "passed"}

    monkeypatch.setattr(browser, "_execute", execute)
    monkeypatch.setattr(browser, "verify_results", verified)
    assert browser.run_browser(output, file, api_ready_at=stamp(-60)) == {"status": "passed"}
    assert observed["command"] == [
        str(browser.NODE),
        str(browser.CLI),
        "test",
        "--config",
        str(browser.CONFIG),
        "--workers=1",
        "--retries=0",
        "--global-timeout=110000",
    ]
    assert observed["logfile"] == output / "browser.log" and observed["timeout"] == 120
    assert observed["environment"][browser.MANIFEST_ENV] == str(file)


@pytest.mark.parametrize("timeout", [True, 0, 14, 121, float("nan"), float("inf"), "120"])
def test_invalid_timeout_never_creates_output_or_process(tmp_path, monkeypatch, timeout):
    file = runnable(tmp_path, monkeypatch)
    output = tmp_path / "new-output"
    monkeypatch.setattr(browser, "_execute", lambda *_: pytest.fail("launch"))
    with pytest.raises(browser.BrowserRejected, match="TIMEOUT_INVALID"):
        browser.run_browser(output, file, api_ready_at=stamp(-60), timeout=timeout)
    assert not output.exists()


def test_changed_assets_and_existing_output_are_not_adopted(tmp_path, monkeypatch):
    file = runnable(tmp_path, monkeypatch)
    output = tmp_path / "new-output"
    monkeypatch.setattr(browser, "_execute", lambda *_: pytest.fail("launch"))
    monkeypatch.setattr(browser, "asset_manifest", lambda: {})
    with pytest.raises(browser.BrowserRejected, match="ASSETS_CHANGED"):
        browser.run_browser(output, file, api_ready_at=stamp(-60))
    output.mkdir()
    with pytest.raises(browser.BrowserRejected, match="PATH_INVALID"):
        browser.run_browser(output, file, api_ready_at=stamp(-60))


@pytest.mark.parametrize("raw", [b'{"x":1,"x":2}', b'{"x":NaN}', b"[]", b""])
def test_bounded_json_rejects_duplicates_constants_and_nonobjects(tmp_path, raw):
    file = tmp_path / "input"
    file.write_bytes(raw)
    with pytest.raises(browser.BrowserRejected):
        browser._document(file, 64)
