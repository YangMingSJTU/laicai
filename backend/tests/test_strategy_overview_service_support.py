"""Pure protocol/lifecycle branches; no PostgreSQL, server or browser is run."""

import base64
import errno
import hashlib
import json
import stat
import subprocess
from concurrent.futures import Future
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import strategy_overview_live_fixtures as fixture_module
import strategy_overview_service_support as support
import test_strategy_overview_service_live_pg as live
from process_database_support import ProcessDatabaseLease, RedactedEnvironment
from pydantic import SecretStr

from laicai.platform.config import Settings


@pytest.fixture(autouse=True)
def no_resources(monkeypatch):
    def forbidden(*_args, **_kwargs):
        pytest.fail("STRATEGY_SERVICE_PURE_RESOURCE_FORBIDDEN", pytrace=False)

    monkeypatch.setattr(support, "_powershell", forbidden)
    monkeypatch.setattr(support.browser, "_execute", forbidden)
    monkeypatch.setattr(support.http.client, "HTTPConnection", forbidden)
    monkeypatch.setattr(live, "create_database_engine", forbidden)
    monkeypatch.setattr(live, "create_task_app", forbidden)
    monkeypatch.setattr(live, "isolated_process_database", forbidden)


def lease():
    name = "laicai_test_process_" + "a" * 32
    url = "postgresql+psycopg://laicai:synthetic-canary@127.0.0.1:15432/" + name
    settings = Settings(
        database_url=SecretStr(url),
        static_dir=None,
        market_collection_enabled=False,
        fund_distributions_enabled=False,
        fund_profiles_enabled=False,
        fund_cash_sources_enabled=False,
        stock_profiles_enabled=False,
        stock_daily_display_enabled=False,
        incident_monitor_enabled=False,
    )
    return ProcessDatabaseLease(
        name,
        settings,
        RedactedEnvironment(
            {
                "SYSTEMROOT": "test-system",
                "LAICAI_DATABASE_URL": url,
                "PRIVATE_CREDENTIAL": "must-not-be-forwarded",
                "PYTHONPATH": "untrusted-path",
                "HTTP_PROXY": "untrusted-proxy",
            }
        ),
    )


def test_minimal_api_environment_has_exact_owned_target_all_seven_gates_off_and_static_build():
    value = support.environment(lease())
    assert type(value) is RedactedEnvironment
    assert all(value[key] == "0" for key in support.GATES)
    assert value["LAICAI_STATIC_DIR"] == str(support.ROOT / "frontend/dist")
    assert not {"PRIVATE_CREDENTIAL", "PYTHONPATH", "HTTP_PROXY"} & value.keys()
    assert value["LAICAI_DATABASE_URL"] == value["LAICAI_TEST_DATABASE_URL"]


@pytest.mark.parametrize("value", [None, "not-a-lease", SimpleNamespace()])
def test_fake_lease_is_rejected(value):
    with pytest.raises(support.ServiceRejected, match="ENVIRONMENT_INVALID"):
        support.environment(value)


@pytest.mark.parametrize("bad", [[], {}, 1, None])
def test_unhashable_diagnostic_never_masks_nested_unknown_or_crashes(bad):
    outer = RuntimeError("private")
    outer.code = bad
    assert support.unknown(outer) is False
    original = support.OutcomeUnconfirmed()
    outer.__cause__ = original
    assert support.unknown(outer) is True
    assert isinstance(support.final_failure(outer, []), support.OutcomeUnconfirmed)


def test_nested_groups_and_cycles_preserve_top_level_instance_code():
    original = support.OutcomeUnconfirmed()
    grouped = ExceptionGroup("private", [RuntimeError("known"), original])
    assert isinstance(support.final_failure(grouped, []), support.OutcomeUnconfirmed)
    assert support.final_failure(original, [OSError("secondary")]) is original
    first, second = RuntimeError("first"), RuntimeError("second")
    first.__cause__, second.__cause__ = second, first
    assert support.unknown(first) is True


def test_cleanup_unknown_takes_priority_over_known_body_failure():
    original = support.OutcomeUnconfirmed()
    assert support.final_failure(AssertionError("ordinary"), [original]) is original
    assert vars(original)["code"] in support.PRESERVE
    assert support.final_failure(None, []) is None


@pytest.mark.parametrize("code", ["private-dsn", [], "STRATEGY_OVERVIEW_SERVICE_PRIVATE_VALUE"])
def test_unknown_diagnostic_codes_are_not_persisted(code):
    error = RuntimeError("private")
    error.code = code
    assert support.safe_reason(error) == "STRATEGY_OVERVIEW_SERVICE_FAILED"


def test_control_documents_have_exact_shape_nonce_hash_and_atomic_publication(tmp_path):
    support.control(tmp_path, "stopped", "a" * 64, "b" * 32)
    stopped = json.loads((tmp_path / "server-stopped.json").read_text())
    assert set(stopped) == {"contract", "phase", "nonce", "manifest_sha256", "stopped_at"}
    assert stopped["phase"] == "stopped" and stopped["nonce"] == "b" * 32
    assert not list(tmp_path.glob("*.pending"))
    with pytest.raises(support.ServiceRejected, match="CONTROL_INVALID"):
        support.control(tmp_path, "stopped", "a" * 64, "b" * 32)
    support.control(tmp_path, "restarted", "a" * 64, "b" * 32, runtime={"actual": "runtime"})
    restarted = json.loads((tmp_path / "server-restarted.json").read_text())
    assert set(restarted) == {"contract", "phase", "nonce", "manifest_sha256", "runtime"}


@pytest.mark.parametrize("phase", ["ready", "offline"])
def test_barrier_requires_all_four_exact_project_documents(tmp_path, phase):
    for project in support.PROJECTS:
        support.save(
            tmp_path,
            f"browser-{phase}-{project}.json",
            {
                "contract": support.CONTROL,
                "phase": phase,
                "nonce": "b" * 32,
                "manifest_sha256": "a" * 64,
                "project": project,
            },
        )
    support.wait_projects(
        tmp_path, phase, "a" * 64, "b" * 32, Future(), support.time.monotonic() + 1
    )


def test_early_browser_failure_is_observed_before_waiting_for_control_files(tmp_path):
    future = Future()
    original = support.browser.BrowserRejected("CURRENT_API_MONITOR_BROWSER_CLEANUP_UNCONFIRMED")
    future.set_exception(original)
    with pytest.raises(support.browser.BrowserRejected) as error:
        support.wait_projects(
            tmp_path, "ready", "a" * 64, "b" * 32, future, support.time.monotonic() + 30
        )
    assert error.value is original


def test_successful_early_runner_exit_cannot_substitute_for_all_barriers(tmp_path):
    future = Future()
    future.set_result(0)
    with pytest.raises(support.ServiceRejected, match="BROWSER_EARLY_EXIT"):
        support.wait_projects(
            tmp_path, "ready", "a" * 64, "b" * 32, future, support.time.monotonic() + 1
        )


def test_malformed_control_nonce_is_not_accepted(tmp_path):
    support.save(
        tmp_path,
        "browser-ready-desktop.json",
        {
            "contract": support.CONTROL,
            "phase": "ready",
            "nonce": "wrong",
            "manifest_sha256": "a" * 64,
            "project": "desktop",
        },
    )
    with pytest.raises(support.ServiceRejected, match="CONTROL_INVALID"):
        support.wait_projects(
            tmp_path, "ready", "a" * 64, "b" * 32, Future(), support.time.monotonic() + 1
        )


def _ready_controls(output):
    for project in support.PROJECTS:
        support.save(
            output,
            f"browser-ready-{project}.json",
            {
                "contract": support.CONTROL,
                "phase": "ready",
                "nonce": "b" * 32,
                "manifest_sha256": "a" * 64,
                "project": project,
            },
        )


def _control_clock(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(support.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(
        support.time, "sleep", lambda duration: clock.__setitem__(0, clock[0] + duration)
    )
    return clock


@pytest.mark.parametrize("denial", ["eacces", 32, 33])
def test_ready_control_retries_transient_windows_sharing_denial_then_verifies(
    tmp_path, monkeypatch, denial
):
    _ready_controls(tmp_path)
    clock = _control_clock(monkeypatch)
    original = support.files.read_bounded
    denied = []

    def read(path, cap):
        if path.name == "browser-ready-engineering-305.json" and len(denied) < 2:
            denied.append(clock[0])
            error = PermissionError(errno.EACCES, "synthetic sharing conflict")
            if type(denial) is int:
                error = OSError(errno.EINVAL, "synthetic sharing conflict")
                error.winerror = denial
            raise error
        return original(path, cap)

    monkeypatch.setattr(support.files, "read_bounded", read)

    support.wait_projects(tmp_path, "ready", "a" * 64, "b" * 32, Future(), 110)

    assert len(denied) == 2
    assert 100 < clock[0] < 102


@pytest.mark.parametrize("budget", [0.04, 10])
def test_ready_control_persistent_denial_is_bounded_by_file_and_original_deadline(
    tmp_path, monkeypatch, budget
):
    _ready_controls(tmp_path)
    clock = _control_clock(monkeypatch)
    calls = []

    def read(*_):
        calls.append(clock[0])
        raise PermissionError(errno.EACCES, "synthetic persistent denial")

    monkeypatch.setattr(support.files, "read_bounded", read)

    with pytest.raises(support.ServiceRejected, match="CONTROL_INVALID"):
        support.wait_projects(tmp_path, "ready", "a" * 64, "b" * 32, Future(), 100 + budget)

    assert 100 < clock[0] <= min(102, 100 + budget)
    assert 1 < len(calls) < 100


@pytest.mark.parametrize("failure", ["json", "unrelated_oserror"])
def test_ready_control_invalid_content_or_unrelated_oserror_never_retries(
    tmp_path, monkeypatch, failure
):
    _ready_controls(tmp_path)
    original = support.files.read_bounded
    calls = []

    def read(path, cap):
        calls.append(path)
        if failure == "json":
            return b'{"nonce":'
        raise OSError(errno.EIO, "synthetic unrelated failure")

    monkeypatch.setattr(support.files, "read_bounded", read)
    monkeypatch.setattr(support.time, "sleep", lambda *_: pytest.fail("CONTROL_MUST_NOT_RETRY"))
    with pytest.raises((ValueError, OSError)):
        support.wait_projects(
            tmp_path, "ready", "a" * 64, "b" * 32, Future(), support.time.monotonic() + 10
        )
    assert len(calls) == 1
    monkeypatch.setattr(support.files, "read_bounded", original)


def test_browser_join_never_uses_an_unbounded_wait(monkeypatch):
    monkeypatch.setattr(support.time, "monotonic", lambda: 100)
    future = Future()
    thread = SimpleNamespace(join=Mock(), is_alive=lambda: True)
    with pytest.raises(support.OutcomeUnconfirmed):
        support.finish_browser(future, thread, 101)
    thread.join.assert_called_once_with(1)


def test_dead_thread_with_unsettled_future_is_unconfirmed_not_an_unbounded_wait():
    thread = SimpleNamespace(join=Mock(), is_alive=lambda: False)
    with pytest.raises(support.OutcomeUnconfirmed):
        support.finish_browser(Future(), thread, support.time.monotonic() + 1)


def test_normal_launcher_is_literal_fixed_port_and_startup_failure_is_unconfirmed(
    monkeypatch, tmp_path
):
    calls = []
    monkeypatch.setattr(support, "seal_logs", lambda *_: {})

    def command(script, env):
        calls.append(script)
        return subprocess.CompletedProcess([], 1, "private arbitrary stdout", "private stderr")

    monkeypatch.setattr(support, "_powershell", command)
    with pytest.raises(support.OutcomeUnconfirmed):
        support.start(tmp_path, lease(), {}, {}, label="first")
    assert "start-backend.ps1" in calls[0] and "-Port 8046" in calls[0]
    assert "private" not in (tmp_path / "first-startup.json").read_text()
    assert (tmp_path / "first-startup.stdout.txt").read_bytes() == b""


def test_stop_rechecks_identity_then_holds_both_native_handles_before_kill(monkeypatch):
    value = {
        "listener_pid": 12,
        "root_pid": 10,
        "listener_created_at": 1000,
        "root_created_at": 900,
        "listener_executable": "python",
        "root_executable": "python",
        "listener_command": "-m laicai.server",
        "root_command": "-m laicai.server",
    }
    calls = []
    monkeypatch.setattr(
        support,
        "_powershell",
        lambda script, _env, **_kw: calls.append(script) or subprocess.CompletedProcess([], 0),
    )
    support.stop(value, {})
    script = calls[0]
    assert (
        script.index("Assert-LaicaiProcessAnchorPair")
        < script.index("$taskHandle.Handle")
        < script.index("$taskHandle.Kill()")
    )
    assert "%10" in script and "WaitForExit(5000)" in script
    assert "-LocalPort 8046" in script and "Stop-Process" not in script
    value["listener_pid"] = "12;bad"
    with pytest.raises(support.OutcomeUnconfirmed):
        support.stop(value, {})
    assert len(calls) == 1


@pytest.fixture
def exercise(monkeypatch, tmp_path):
    engine = SimpleNamespace(dispose=Mock())
    connector = SimpleNamespace(close=Mock())
    prepared = {
        "editor": {"id": "00000000-0000-4000-8000-000000000001"},
        "targets": {},
        "cash_account_id": "private",
        "instrument_id": "TEST:UNIT",
    }
    monkeypatch.setattr(fixture_module, "prepare", lambda *_: prepared)
    monkeypatch.setattr(live, "create_database_engine", lambda *_: engine)
    monkeypatch.setattr(
        live,
        "create_task_app",
        lambda *_a, **_k: SimpleNamespace(
            connector=connector, tasks={"research.observe_registered": object()}
        ),
    )
    monkeypatch.setattr(live.resources, "identity", lambda *_: {"owned": True})
    monkeypatch.setattr(live.resources, "quiesce", lambda *_: None)
    monkeypatch.setattr(live, "_catalog", lambda *_: {"stable": True})
    monkeypatch.setattr(support, "environment", lambda *_: {})
    monkeypatch.setattr(support, "require_port_free", lambda *_: None)
    runtime = {
        "schema_revision": support.HEAD,
        "source_fingerprint": "a" * 64,
        "database_target_fingerprint": "b" * 64,
        "api_instance_id": "first",
    }
    calls = []

    def start(_output, _lease, _env, receipt, *, label):
        receipt[label] = {}
        calls.append("start-" + label)
        return {"owned": label}, {**runtime, "api_instance_id": label}

    monkeypatch.setattr(support, "start", start)
    monkeypatch.setattr(support, "stop", lambda *_: calls.append("stop"))
    monkeypatch.setattr(support, "seal_logs", lambda *_: {})
    monkeypatch.setattr(
        support,
        "get",
        lambda path: (
            prepared["editor"] if "/drafts/" in path else {"actual": "overview"},
            {},
            b"{}",
        ),
    )
    monkeypatch.setattr(live.browser, "asset_manifest", lambda: {})
    future = Future()
    future.set_result(0)
    thread = SimpleNamespace(join=Mock(), is_alive=lambda: False)
    monkeypatch.setattr(
        support, "launch_browser", lambda *_: (future, thread, support.time.monotonic() + 1)
    )
    monkeypatch.setattr(support, "wait_projects", lambda *_: None)
    monkeypatch.setattr(live, "_browser_proof", lambda *_: {"status": "passed"})
    return SimpleNamespace(output=tmp_path, engine=engine, connector=connector, calls=calls)


def test_parent_normal_path_stops_both_actual_instances_before_return(exercise):
    receipt = {}
    live._exercise(lease(), exercise.output, receipt)
    assert exercise.calls == ["start-first", "stop", "start-restart", "stop"]
    assert receipt["all_tables_protection_and_sequences_unchanged"] is True
    assert receipt["first"]["stop_confirmed"] is True
    assert receipt["restart"]["stop_confirmed"] is True


@pytest.mark.parametrize("stage", ["start", "stop", "browser", "dispose", "quiesce"])
def test_parent_bridges_all_resource_unknowns_to_the_top_lease_code(exercise, monkeypatch, stage):
    def failure(*_a, **_k):
        raise support.OutcomeUnconfirmed()

    if stage in ("start", "stop"):
        monkeypatch.setattr(support, stage, failure)
    elif stage == "browser":
        monkeypatch.setattr(support, "finish_browser", failure)
    elif stage == "dispose":
        exercise.engine.dispose = failure
    else:
        monkeypatch.setattr(live.resources, "quiesce", failure)
    with pytest.raises(support.OutcomeUnconfirmed) as error:
        live._exercise(lease(), exercise.output, {})
    assert vars(error.value)["code"] in live.PRESERVE


def test_parent_startup_post_spawn_ordinary_error_still_retains_unknown_child(
    exercise, monkeypatch
):
    def fail(*_a, **_k):
        raise support.ServiceRejected("RUNTIME_MISMATCH")

    monkeypatch.setattr(support, "start", fail)
    with pytest.raises(support.OutcomeUnconfirmed):
        live._exercise(lease(), exercise.output, {})


def test_api_log_sealing_preserves_legal_empty_stdout_and_nonempty_stderr(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    artifact = root / "artifacts"
    output = tmp_path / "run"
    artifact.mkdir(parents=True)
    output.mkdir()
    (artifact / "backend-8046.stdout.log").write_bytes(b"")
    (artifact / "backend-8046.stderr.log").write_bytes(b"safe diagnostic\n")
    monkeypatch.setattr(support, "ROOT", root)

    hashes = support.seal_logs(output, "final-stopped")

    assert hashes == {
        "stdout": hashlib.sha256(b"").hexdigest(),
        "stderr": hashlib.sha256(b"safe diagnostic\n").hexdigest(),
    }
    assert (output / "final-stopped-backend-8046.stdout.log").read_bytes() == b""
    assert (output / "final-stopped-backend-8046.stderr.log").read_bytes() == b"safe diagnostic\n"


def test_closed_browser_process_failure_is_not_cleanup_unknown():
    future = Future()
    original = support.browser.BrowserRejected("CURRENT_API_MONITOR_BROWSER_PROCESS_FAILED")
    future.set_exception(original)
    thread = SimpleNamespace(join=Mock(), is_alive=lambda: False)

    with pytest.raises(support.browser.BrowserRejected) as result:
        support.finish_browser(future, thread, support.time.monotonic() + 1)

    assert result.value is original
    assert support.unknown(original) is False
    assert support.final_failure(original, [original]) is original


@pytest.mark.parametrize("invalid", ["type", "links", "cap", "length"])
def test_api_log_sealing_keeps_original_file_and_read_bounds(tmp_path, monkeypatch, invalid):
    artifact = tmp_path / "artifacts"
    artifact.mkdir()
    (artifact / "backend-8046.stdout.log").write_bytes(b"log")
    monkeypatch.setattr(support, "ROOT", tmp_path)
    info = {"st_mode": stat.S_IFREG, "st_nlink": 1, "st_size": 3}
    key, value = {
        "type": ("st_mode", stat.S_IFDIR),
        "links": ("st_nlink", 2),
        "cap": ("st_size", support.MAX_LOG + 1),
        "length": ("st_size", 4),
    }[invalid]
    info[key] = value
    monkeypatch.setattr(support.os, "fstat", lambda *_: SimpleNamespace(**info))

    with pytest.raises(support.ServiceRejected, match="LOG_PATH_INVALID"):
        support.seal_logs(tmp_path, "stopped")

    assert not list(tmp_path.glob("stopped-*.log"))


def http_evidence(raw=b'{"value":true}'):
    return {
        "responses": [
            {
                "path": "/api/v1/runtime",
                "query": "",
                "status": 200,
                "received_at": "2026-10-21T00:00:01+00:00",
                "sha256": hashlib.sha256(raw).hexdigest(),
                "raw_base64": base64.b64encode(raw).decode(),
                "body": json.loads(raw),
            }
        ]
    }


def test_http_original_bytes_are_rehashed_and_closed_body_types_match():
    lower = datetime(2026, 10, 21, tzinfo=UTC)
    live._http_originals(http_evidence(), lower, lower + timedelta(seconds=2))
    numeric = http_evidence(b'{"number":1.0}')
    numeric["responses"][0]["body"]["number"] = 1
    live._http_originals(numeric, lower, lower + timedelta(seconds=2))


@pytest.mark.parametrize("mutation", ["base64", "hash", "body_type", "future", "extra"])
def test_http_originals_reject_unbound_bytes_body_and_response_clock(mutation):
    value = http_evidence()
    row = value["responses"][0]
    if mutation == "base64":
        row["raw_base64"] += "!!"
    elif mutation == "hash":
        row["sha256"] = "0" * 64
    elif mutation == "body_type":
        row["body"]["value"] = 1
    elif mutation == "future":
        row["received_at"] = "2026-10-22T00:00:00+00:00"
    else:
        row["private"] = True
    lower = datetime(2026, 10, 21, tzinfo=UTC)
    with pytest.raises((support.ServiceRejected, ValueError)):
        live._http_originals(value, lower, lower + timedelta(seconds=2))
