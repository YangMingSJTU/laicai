"""Offline control-flow doubles only; no socket, database or child is started."""

import hashlib
import json
from contextlib import contextmanager, nullcontext
from copy import deepcopy
from types import SimpleNamespace

import current_worker_ui_acceptance as acceptance
import pytest
from sqlalchemy.engine import make_url


@pytest.fixture
def opted_in(monkeypatch):
    monkeypatch.setattr(acceptance, "SCHEMA_REVISION", acceptance.HEAD)
    for flag in acceptance.FLAGS:
        monkeypatch.setenv(flag, "1")
    monkeypatch.setenv(
        acceptance.ADMIN_VARIABLE,
        "postgresql+psycopg://laicai:private-sentinel@127.0.0.1:15432/laicai_test_worker_ui_admin",
    )


@pytest.mark.parametrize("flag", acceptance.FLAGS)
def test_optin_required_before_admin_or_resources(monkeypatch, tmp_path, flag):
    for name in acceptance.FLAGS:
        monkeypatch.setenv(name, "1")
    monkeypatch.delenv(flag)
    monkeypatch.setattr(acceptance, "source_settings", lambda: pytest.fail("admin"))
    with pytest.raises(acceptance.AcceptanceRejected, match="OPT_IN_REQUIRED"):
        acceptance.run_acceptance(tmp_path / "absent")
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("args,code", [([], 2), (["--help"], 0), (["--anything"], 2)])
def test_explicit_command_only(monkeypatch, args, code):
    monkeypatch.setattr(acceptance, "run_acceptance", lambda *_: pytest.fail("resource"))
    assert acceptance.main(args) == code


@pytest.mark.parametrize(
    "change",
    [
        {"host": "localhost"},
        {"host": "192.0.2.1"},
        {"port": 5432},
        {"username": "postgres"},
        {"database": "laicai_local_20261020"},
        {"query": {"service": "other"}},
        {"drivername": "postgresql"},
        {"password": ""},
    ],
)
def test_exact_private_admin_placeholder(monkeypatch, opted_in, change):
    url = make_url(acceptance.os.environ[acceptance.ADMIN_VARIABLE]).set(**change)
    monkeypatch.setenv(acceptance.ADMIN_VARIABLE, url.render_as_string(hide_password=False))
    with pytest.raises(acceptance.AcceptanceRejected, match="ADMIN_INVALID") as caught:
        acceptance.source_settings()
    assert "private-sentinel" not in str(caught.value)


def test_external_settings_off(monkeypatch, opted_in):
    for field in acceptance.worker.SETTING_GATES:
        monkeypatch.setenv("LAICAI_" + field.upper(), "1")
    settings = acceptance.source_settings()
    assert settings.static_dir is None
    assert not any(getattr(settings, field) for field in acceptance.worker.SETTING_GATES)


@pytest.mark.parametrize("value", [b"stop\n", b"stop\r\n"])
def test_exact_owned_stop_marker(tmp_path, value):
    assert not acceptance.stop_requested(tmp_path)
    (tmp_path / "STOP").write_bytes(value)
    assert acceptance.stop_requested(tmp_path)


@pytest.mark.parametrize("value", [b"", b"stop", b"other", b"x" * 129])
def test_invalid_stop_does_not_end_with_success(tmp_path, value):
    (tmp_path / "STOP").write_bytes(value)
    with pytest.raises(acceptance.AcceptanceRejected, match="STOP_INVALID"):
        acceptance.stop_requested(tmp_path)


def _diagnostic():
    return {
        "contract": acceptance.CONTRACT,
        "manifest_sha256": "a" * 64,
        "database": "owned-test",
        "oid": 123,
        "snapshot_hash": "b" * 64,
        "write_attempts": 0,
        "sql_statements": 10,
    }


@pytest.mark.parametrize(
    "fault",
    [
        None,
        "html",
        "duplicate",
        "nonfinite",
        "oversize",
        "wrong_hash",
        "wrong_db",
        "bool_oid",
        "writes",
        "bool_count",
        "extra_key",
    ],
)
def test_diagnostic_pins_same_api_and_never_accepts_html_or_writes(monkeypatch, fault):
    value = _diagnostic()
    if fault == "wrong_hash":
        value["manifest_sha256"] = "c" * 64
    if fault == "wrong_db":
        value["database"] = "daily"
    if fault == "bool_oid":
        value["oid"] = True
    if fault == "writes":
        value["write_attempts"] = 1
    if fault == "bool_count":
        value["sql_statements"] = True
    if fault == "extra_key":
        value["private"] = "private-sentinel"
    raw = json.dumps(value).encode()
    if fault == "duplicate":
        raw = raw.replace(b'{"contract":', b'{"contract":"other","contract":')
    if fault == "nonfinite":
        raw = raw.replace(b'"sql_statements": 10', b'"sql_statements": NaN')
    if fault == "oversize":
        raw += b" " * (16 * 1024)
    if fault == "html":
        raw = b"<html>not JSON</html>"

    @contextmanager
    def response(*_a, **_k):
        yield SimpleNamespace(
            status=200,
            headers={"Content-Type": "text/html" if fault == "html" else "application/json"},
            read=lambda count: raw[:count],
        )

    monkeypatch.setattr(acceptance, "urlopen", response)
    manifest = {"identity": {"database": "owned-test", "oid": 123}, "final_snapshot_hash": "b" * 64}
    if fault is None:
        assert acceptance.diagnostic(manifest, "a" * 64) == value
    else:
        with pytest.raises(acceptance.AcceptanceRejected, match="DIAGNOSTIC_INVALID") as caught:
            acceptance.diagnostic(manifest, "a" * 64)
        assert "private-sentinel" not in str(caught.value)


@pytest.mark.parametrize("cleanup_unknown", [False, True])
def test_held_api_restores_body_preserve_but_never_masks_unknown_exit(monkeypatch, cleanup_unknown):
    @contextmanager
    def api(*_a, **_k):
        try:
            yield SimpleNamespace(pid=123)
        except BaseException:
            code = (
                "CURRENT_UI_API_EXIT_UNCONFIRMED"
                if cleanup_unknown
                else "CURRENT_UI_API_BODY_FAILED"
            )
            raise acceptance.process.ApiProcessError(code) from None

    monkeypatch.setattr(acceptance.process, "owned_api", api)
    receipt = {}
    original = acceptance.AcceptanceRejected("CURRENT_UI_PREPARATION_COMMIT_UNCONFIRMED")
    with pytest.raises(RuntimeError) as caught:
        with acceptance.held_api(receipt, object(), object()):
            raise original
    assert receipt["primary_failure"]["code"] == original.code
    assert receipt["api_exit_confirmed"] is (not cleanup_unknown)
    assert caught.value.code == (
        "CURRENT_UI_API_EXIT_UNCONFIRMED" if cleanup_unknown else original.code
    )


def test_nested_preserve_bridges_top_level_only_manager():
    error = ExceptionGroup(
        "private-sentinel",
        [
            ValueError("raw"),
            ExceptionGroup(
                "nested", [acceptance.process.ApiProcessError("CURRENT_UI_API_EXIT_UNCONFIRMED")]
            ),
        ],
    )
    bridged = acceptance.source_context_error(error)
    assert bridged.code == "CURRENT_UI_NESTED_OUTCOME_UNCONFIRMED"
    assert acceptance.preserved(bridged)
    assert "private-sentinel" not in str(bridged)


@pytest.fixture
def pipeline(monkeypatch, tmp_path, opted_in):
    events, faults = [], {}
    monkeypatch.setattr(acceptance, "ROOT", tmp_path)
    (tmp_path / "artifacts").mkdir()
    output = tmp_path / "artifacts" / "ui-new"
    settings, engine = object(), object()
    identity = {
        "database": "laicai_test_process_" + "a" * 32,
        "oid": 123,
        "schema_revision": acceptance.HEAD,
    }
    descriptor = {
        "database": identity["database"],
        "variant": "priced",
        "dividend": {"strategy_account_id": "s", "benchmark_account_id": "b", "pair_id": "p"},
    }
    exports = {"json": "b" * 64, "csv": "c" * 64}
    final = {
        "financial": {"strategy": {"export_hashes": deepcopy(exports)}},
        "comparison_export_hashes": deepcopy(exports),
        "current": {"comparison_report_id": "d" * 64},
    }
    fingerprint = {"tables": 58, "sequences": 13}

    def fail(name):
        if name in faults:
            raise faults[name]

    @contextmanager
    def database(_settings, *, preserve_on_error_codes):
        events.append("create")
        fail("setup")
        try:
            yield SimpleNamespace(settings=settings, name=identity["database"])
        except BaseException as error:
            events.append(
                "retain" if vars(error).get("code") in preserve_on_error_codes else "drop"
            )
            fail("cleanup")
            raise
        else:
            events.append("drop")
            fail("cleanup")

    @contextmanager
    def session(_engine):
        yield "session"

    def prepare(_e, _l, _o, receipt):
        events.extend(["worker-1-stopped", "worker-2-stopped"])
        return descriptor, {
            "final": deepcopy(final),
            "actual_worker_started_after": "2026-10-20T15:00:00+00:00",
        }

    def quiesce(_engine):
        events.append("quiesce")
        fail("quiesce")

    def hold(_lease, _out, receipt, _manifest, _path, _hash):
        events.append("api-start")
        fail("api")
        receipt.update(api_pid=123, api_exit_confirmed=True, browser={"status": "passed"})
        events.append("api-stop")

    def snapshot(_engine):
        events.append("snapshot")
        return (
            {"changed": True}
            if "changed" in faults and "api-stop" in events
            else deepcopy(fingerprint)
        )

    def dispose(_engine):
        events.append("dispose")
        return "dispose" not in faults

    monkeypatch.setattr(acceptance, "source_settings", lambda: settings)
    monkeypatch.setattr(acceptance, "check_window", lambda *_: fail("window"))
    monkeypatch.setattr(acceptance.process, "require_port_free", lambda: fail("port"))
    monkeypatch.setattr(acceptance, "external_sources_disabled", nullcontext)
    monkeypatch.setattr(acceptance, "isolated_process_database", database)
    monkeypatch.setattr(acceptance, "create_database_engine", lambda _: engine)
    monkeypatch.setattr(acceptance.worker, "identity", lambda *_: deepcopy(identity))
    monkeypatch.setattr(acceptance, "prepare_workers", prepare)
    monkeypatch.setattr(acceptance.worker, "read_session", session)
    monkeypatch.setattr(acceptance.valuation_checks, "snapshot", lambda *_a, **_k: deepcopy(final))
    monkeypatch.setattr(acceptance.database_checks, "snapshot", snapshot)
    monkeypatch.setattr(acceptance, "quiesce", quiesce)
    monkeypatch.setattr(acceptance, "_dispose", dispose)
    monkeypatch.setattr(acceptance.preview, "asset_manifest", lambda: {"index.html": "e" * 64})
    monkeypatch.setattr(
        acceptance.worker,
        "runtime_environments",
        lambda: {
            "financial_environment": {},
            "valuation_environment": {},
            "comparison_environment": {},
        },
    )
    monkeypatch.setattr(acceptance, "hold_ui", hold)
    return SimpleNamespace(events=events, faults=faults, output=output)


def test_mock_pipeline_only_passes_after_api_stop_full_fingerprints_and_cleanup(pipeline):
    result = acceptance.run_acceptance(pipeline.output)
    assert result["status"] == "passed"
    assert result["database_unchanged"] is result["database_cleanup_confirmed"] is True
    assert result["api_exit_confirmed"] is True
    assert (
        pipeline.events.index("worker-2-stopped")
        < pipeline.events.index("snapshot")
        < pipeline.events.index("api-start")
    )
    assert pipeline.events[pipeline.events.index("api-stop") + 1] == "quiesce"
    assert pipeline.events[-2:] == ["dispose", "drop"]
    assert json.loads((pipeline.output / "receipt.json").read_text()) == result


@pytest.mark.parametrize("where", ["port", "window"])
def test_preflight_failure_creates_no_db_or_output(pipeline, where):
    pipeline.faults[where] = RuntimeError("private-sentinel")
    with pytest.raises(RuntimeError):
        acceptance.run_acceptance(pipeline.output)
    assert not pipeline.output.exists()
    assert pipeline.events == []


@pytest.mark.parametrize("kind", ["api", "quiesce", "dispose", "nested"])
def test_unknown_outcome_keeps_new_owned_db(pipeline, kind):
    if kind == "api":
        pipeline.faults["api"] = acceptance.process.ApiProcessError(
            "CURRENT_UI_API_EXIT_UNCONFIRMED"
        )
    elif kind == "quiesce":
        pipeline.faults[kind] = acceptance.AcceptanceRejected("CURRENT_UI_CONNECTIONS_UNCONFIRMED")
    elif kind == "dispose":
        pipeline.faults[kind] = RuntimeError("unknown")
    else:
        pipeline.faults["api"] = ExceptionGroup(
            "private-sentinel",
            [acceptance.process.ApiProcessError("CURRENT_UI_API_EXIT_UNCONFIRMED")],
        )
    result = acceptance.run_acceptance(pipeline.output)
    assert result["status"] == "failed"
    assert result["owned_database_retained"] is True
    assert result["owned_database_removed"] is False
    assert pipeline.events[-1] == "retain"
    assert "private-sentinel" not in json.dumps(result)


@pytest.mark.parametrize("where", ["setup", "cleanup"])
def test_unknown_create_or_manager_cleanup_never_claims_removal(pipeline, where):
    pipeline.faults[where] = RuntimeError("private-sentinel")
    result = acceptance.run_acceptance(pipeline.output)
    assert result["status"] == "failed"
    assert result.get("owned_database_removed") is not True
    assert result["database_cleanup_confirmed"] is None
    if where == "setup":
        assert result["owned_database_created"] is None


def test_post_ui_mutation_fails_and_known_resources_cleanup(pipeline):
    pipeline.faults["changed"] = True
    result = acceptance.run_acceptance(pipeline.output)
    assert result["status"] == "failed"
    assert result["terminal_failure"]["code"] == "CURRENT_UI_READ_CHANGED_DATABASE"
    assert result["owned_database_removed"] is True


def test_existing_output_not_adopted(pipeline):
    pipeline.output.mkdir()
    with pytest.raises(acceptance.AcceptanceRejected, match="NEW_OUTPUT_REQUIRED"):
        acceptance.run_acceptance(pipeline.output)
    assert pipeline.events == []


def test_hold_requires_browser_proof_before_return_and_always_stops(monkeypatch, tmp_path):
    path = tmp_path / "ui-manifest.json"
    path.write_bytes(b"test-only-manifest")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    events = []

    @contextmanager
    def owned(*_a, **_k):
        try:
            yield SimpleNamespace(pid=123, check=lambda: None)
        finally:
            events.append("stopped")

    def invalid_proof(*_a, **_k):
        events.append("proof-checked")
        raise acceptance.browser_checks.BrowserChecksRejected("RESULTS_INVALID")

    monkeypatch.setattr(acceptance.process, "owned_api", owned)
    monkeypatch.setattr(acceptance, "wait_ready", lambda *_: {"write_attempts": 0})
    monkeypatch.setattr(acceptance, "stop_requested", lambda _: True)
    monkeypatch.setattr(acceptance.browser_checks, "verify", invalid_proof)
    receipt = {"stages": []}
    with pytest.raises(acceptance.browser_checks.BrowserChecksRejected):
        acceptance.hold_ui(
            object(), tmp_path, receipt, {"expected": {"strategy_account_id": "s"}}, path, digest
        )
    assert events == ["proof-checked", "stopped"]


def test_preparation_passes_complete_receipt_to_real_worker_stage(monkeypatch, tmp_path):
    """Keep D's actual stage writer: a whole-run double hid the required variant."""
    descriptor = {"variant": "priced", "only": "offline-test"}
    engine = SimpleNamespace(begin=lambda: nullcontext(object()))
    lease = SimpleNamespace(settings=object())
    monkeypatch.setattr(acceptance.worker.common, "check_runtime_window", lambda *_a, **_k: None)
    monkeypatch.setattr(acceptance.fixture, "prepare_submitted", lambda *_: descriptor)
    monkeypatch.setattr(acceptance.fixture, "seal_after_commit", lambda *_: None)
    monkeypatch.setattr(acceptance.worker, "read_session", lambda _: nullcontext(object()))
    monkeypatch.setattr(acceptance.worker, "initial_snapshot", lambda *_: {})
    monkeypatch.setattr(acceptance.worker, "runtime_environments", lambda: {})
    monkeypatch.setattr(acceptance, "checked_child_environment", lambda *_: {})
    monkeypatch.setattr(acceptance, "quiesce", lambda _: None)

    def run_workers(_engine, _lease, actual_descriptor, output, receipt, _environment):
        assert actual_descriptor == descriptor
        assert receipt["variant"] == "priced"
        acceptance.worker.stage(output, receipt, "worker_1_starting")
        stage = json.loads((output / "stage-001.json").read_text())
        assert stage["variant"] == "priced"
        assert stage["identity"] == {"database": "offline-only"}
        return {"final": {}, "cycles": [], "actual_worker_started_after": "offline-only"}

    monkeypatch.setattr(acceptance.worker, "run_workers", run_workers)
    receipt = {"identity": {"database": "offline-only"}, "stages": []}
    actual, workers = acceptance.prepare_workers(engine, lease, tmp_path, receipt)
    assert actual == descriptor
    assert workers["variant"] == "priced"
    assert receipt["stage"] == "workers_stopped"
