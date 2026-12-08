"""Offline coordinator wiring and retention graph; never launch any resources."""

import json
import socket
import subprocess
import threading
from contextlib import contextmanager
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock

import current_api_monitor_acceptance as acceptance
import current_api_monitor_child as child_module
import psycopg
import pytest
from test_current_api_monitor_checks import evidence, moment
from test_current_api_monitor_fixture import descriptor

PRIVATE = "synthetic-private-monitor-admin-never-render"
ADMIN = "postgresql+psycopg://laicai:" + PRIVATE + "@127.0.0.1:15432/laicai_test_api_monitor_admin"


@pytest.fixture(autouse=True)
def no_resources(monkeypatch):
    # These tests exercise CLI dispatch, not the production logging sink. Real
    # configuration replaces process-global hooks and captureWarnings state.
    monkeypatch.setattr(acceptance, "configure_safe_logging", Mock())
    for module, names in (
        (acceptance, ("create_database_engine", "isolated_process_database", "Session")),
        (acceptance.process, ("owned_api", "require_port_free")),
        (acceptance.fixture, ("prepare", "create_blocked")),
        (acceptance.browser, ("run_browser",)),
        (acceptance.http.client, ("HTTPConnection",)),
        (psycopg, ("connect",)),
        (socket, ("socket", "create_connection")),
        (subprocess, ("Popen", "run")),
        (threading, ("Thread",)),
    ):
        for name in names:
            monkeypatch.setattr(
                module, name, Mock(side_effect=AssertionError("resource forbidden"))
            )


@pytest.fixture
def opted(monkeypatch):
    # Unit orchestration simulates this frozen helper's original executable head only.
    monkeypatch.setattr(acceptance, "SCHEMA_REVISION", acceptance.fixture.HEAD)
    for flag in acceptance.FLAGS:
        monkeypatch.setenv(flag, "1")
    monkeypatch.setenv(acceptance.ADMIN_VARIABLE, ADMIN)


@pytest.mark.parametrize("flag", acceptance.FLAGS)
def test_missing_flag_rejected_before_private_admin_or_resources(opted, monkeypatch, flag):
    monkeypatch.delenv(flag)
    with pytest.raises(acceptance.AcceptanceRejected, match="OPT_IN_REQUIRED"):
        acceptance.source_settings()
    acceptance.create_database_engine.assert_not_called()
    acceptance.process.require_port_free.assert_not_called()


def test_exact_private_admin_placeholder_and_explicit_disabled_settings(opted):
    settings = acceptance.source_settings()
    assert settings.database_url.get_secret_value() == ADMIN
    assert PRIVATE not in repr(settings)
    assert settings.static_dir is None
    assert all(getattr(settings, key) is False for key in acceptance.process.SETTING_GATES)


@pytest.mark.parametrize(
    "value",
    [
        "postgresql+psycopg://laicai:x@127.0.0.1:15432/laicai_local_20261020",
        "postgresql+psycopg://laicai:x@localhost:15432/laicai_test_api_monitor_admin",
        "postgresql+psycopg://laicai:x@127.0.0.1:5432/laicai_test_api_monitor_admin",
        "postgresql+psycopg://other:x@127.0.0.1:15432/laicai_test_api_monitor_admin",
        "postgresql+psycopg://laicai@127.0.0.1:15432/laicai_test_api_monitor_admin",
        "postgresql+psycopg://laicai:x@127.0.0.1:15432/laicai_test_api_monitor_admin?service=other",
        "sqlite:///private.db",
    ],
)
def test_admin_target_is_never_adopted_or_rendered(opted, monkeypatch, value):
    monkeypatch.setenv(acceptance.ADMIN_VARIABLE, value)
    with pytest.raises(acceptance.AcceptanceRejected, match="ADMIN_INVALID") as error:
        acceptance.source_settings()
    assert str(error.value) == "CURRENT_API_MONITOR_ADMIN_INVALID"


def test_ui_and_current_head_have_independent_gates(opted, monkeypatch):
    monkeypatch.delenv(acceptance.UI_FLAG, raising=False)
    with pytest.raises(acceptance.AcceptanceRejected, match="OPT_IN_REQUIRED"):
        acceptance.source_settings(ui=True)
    monkeypatch.setenv(acceptance.UI_FLAG, "1")
    assert acceptance.source_settings(ui=True).incident_monitor_enabled is False
    monkeypatch.setattr(acceptance, "SCHEMA_REVISION", "0034_stock_distribution_queries")
    with pytest.raises(acceptance.AcceptanceRejected, match="CURRENT_CODE_REQUIRED"):
        acceptance.source_settings()


@pytest.mark.parametrize(
    "arguments,code",
    [
        (["--help"], 0),
        (["-h"], 0),
        ([], 1),
        (["--unknown", PRIVATE], 1),
        (["--once", "--port", "8000"], 1),
        (["--with-ui"], 1),
    ],
)
def test_help_and_invalid_argv_have_no_resource_side_effects(arguments, code, capsys):
    assert acceptance.main(arguments) == code
    acceptance.configure_safe_logging.assert_called_once_with()
    captured = capsys.readouterr()
    assert PRIVATE not in captured.out + captured.err
    acceptance.create_database_engine.assert_not_called()
    acceptance.isolated_process_database.assert_not_called()
    acceptance.process.require_port_free.assert_not_called()


def test_external_source_scope_restores_inherited_values(opted, monkeypatch):
    for key in (*acceptance.process.EXTERNAL_GATES, "LAICAI_INCIDENT_MONITOR_ENABLED"):
        monkeypatch.setenv(key, "1")
    for key in ("HTTPS_PROXY", "PGPASSWORD", "PYTHONPATH"):
        monkeypatch.setenv(key, PRIVATE)
    with acceptance.external_sources_disabled():
        assert all(acceptance.os.environ[key] == "0" for key in acceptance.process.EXTERNAL_GATES)
        assert all(
            key not in acceptance.os.environ for key in ("HTTPS_PROXY", "PGPASSWORD", "PYTHONPATH")
        )
    assert all(
        acceptance.os.environ[key] == PRIVATE for key in ("HTTPS_PROXY", "PGPASSWORD", "PYTHONPATH")
    )


@pytest.fixture
def parent(monkeypatch, tmp_path, opted):
    """Actual run_acceptance, with only the external resource contracts doubled."""
    events, failures = [], {}
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    output = artifacts / ("current-api-monitor-20261021T080000Z-" + "f" * 32)
    monkeypatch.setattr(acceptance, "ROOT", tmp_path)
    monkeypatch.setattr(acceptance, "utc_now", lambda: moment())
    monkeypatch.setattr(acceptance.process, "require_port_free", lambda: events.append("port-free"))
    settings = object()
    lease = SimpleNamespace(settings=settings, name="mock-only-owned-name")
    engine = SimpleNamespace(label="mock-only-engine")
    identity = {"database": lease.name, "oid": 123, "marker": "owned-mock"}

    def fail(name):
        if name in failures:
            raise failures[name]

    @contextmanager
    def owned_database(source_settings, *, preserve_on_error_codes):
        assert source_settings.database_url.get_secret_value() == ADMIN
        assert preserve_on_error_codes == acceptance.PRESERVE_ERRORS
        events.append("create-attempt")
        fail("setup")
        try:
            yield lease
        except BaseException as error:
            # Mirrors the real old helper's top-level-only preservation gate.
            retained = vars(error).get("code") in preserve_on_error_codes
            events.append("retain" if retained else "drop")
            fail("cleanup")
            if not retained:
                events.append("drop-confirmed")
            raise
        else:
            events.append("drop")
            fail("cleanup")
            events.append("drop-confirmed")

    monkeypatch.setattr(acceptance, "isolated_process_database", owned_database)

    def make_engine(value):
        assert value is settings
        events.append("engine")
        fail("engine")
        return engine

    monkeypatch.setattr(acceptance, "create_database_engine", make_engine)
    monkeypatch.setattr(
        acceptance,
        "identity",
        lambda value: identity if value is engine else pytest.fail("wrong engine"),
    )

    @contextmanager
    def transaction():
        yield
        fail("commit")

    class Session:
        def __init__(self, value):
            assert value is engine

        def __enter__(self):
            events.append("session")
            return self

        def __exit__(self, *_):
            events.append("session-close")

        def begin(self):
            return transaction()

    monkeypatch.setattr(acceptance, "Session", Session)

    def prepare(session, *, token, now):
        assert isinstance(session, Session) and len(token) == 32 and now == moment()
        events.append("prepare")
        fail("prepare")
        return {"contract": "mock-only-descriptor"}

    monkeypatch.setattr(acceptance.fixture, "prepare", prepare)

    def quiet(value):
        assert value is engine
        events.append("quiesce")
        fail("quiesce")

    monkeypatch.setattr(acceptance, "quiesce", quiet)

    def run_api(value, owned, original, directory, receipt, **kwargs):
        assert value is engine and owned is lease and directory == output
        assert original == {"contract": "mock-only-descriptor"}
        events.append("api")
        fail("api")
        receipt.update(api_exit_confirmed=True, verification={"mock": "no-real-resource-proof"})

    monkeypatch.setattr(acceptance, "run_api", run_api)
    return SimpleNamespace(output=output, events=events, failures=failures, engine=engine)


def test_success_waits_for_context_cleanup_and_records_only_known_exit(parent):
    result = acceptance.run_acceptance(parent.output)
    assert result["status"] == "passed"
    assert result["api_exit_confirmed"] is True
    assert result["database"] == {
        "creation_attempted": True,
        "created": True,
        "cleanup_confirmed": True,
        "removed": True,
    }
    assert parent.events.index("api") < parent.events.index("drop-confirmed")
    assert parent.events.count("quiesce") == 2
    assert json.loads((parent.output / "receipt.json").read_bytes()) == result


@pytest.mark.parametrize("code", sorted(acceptance.PRESERVE_ERRORS))
def test_unknown_commit_engine_sessions_child_and_browser_outcomes_retain(parent, code):
    parent.failures["api"] = acceptance.AcceptanceRejected(code)
    result = acceptance.run_acceptance(parent.output)
    assert result["status"] == "failed"
    assert result["database"]["retained"] is True
    assert result["database"]["cleanup_confirmed"] is False
    assert "removed" not in result["database"] and "api_exit_confirmed" not in result
    assert "retain" in parent.events and "drop" not in parent.events
    assert result["terminal_failure"]["code"] == code


def test_nested_unknown_is_bridged_for_top_level_only_owned_manager(parent):
    parent.failures["api"] = ExceptionGroup(
        PRIVATE,
        [
            RuntimeError(PRIVATE),
            acceptance.process.ApiProcessError("CURRENT_API_MONITOR_EXIT_UNCONFIRMED"),
        ],
    )
    result = acceptance.run_acceptance(parent.output)
    assert result["database"]["retained"] is True
    assert result["terminal_failure"]["code"] == "CURRENT_API_MONITOR_NESTED_OUTCOME_UNCONFIRMED"
    assert PRIVATE not in json.dumps(result)


def test_preparation_commit_loss_is_retained_not_rolled_back_success(parent):
    parent.failures["commit"] = RuntimeError(PRIVATE)
    result = acceptance.run_acceptance(parent.output)
    assert (
        result["terminal_failure"]["code"] == "CURRENT_API_MONITOR_PREPARATION_COMMIT_UNCONFIRMED"
    )
    assert result["database"]["retained"] is True and "api" not in parent.events


def test_engine_quiesce_unknown_overrides_no_cleanup_claim(parent):
    parent.failures["quiesce"] = RuntimeError(PRIVATE)
    result = acceptance.run_acceptance(parent.output)
    assert result["terminal_failure"]["code"] == "CURRENT_API_MONITOR_ENGINE_CLEANUP_UNCONFIRMED"
    assert result["database"]["retained"] is True
    assert "api" not in parent.events


def test_ordinary_body_failure_still_drops_but_never_passes(parent):
    parent.failures["api"] = RuntimeError(PRIVATE)
    result = acceptance.run_acceptance(parent.output)
    assert result["status"] == "failed" and "drop-confirmed" in parent.events
    assert result["terminal_failure"] == {"code": "CURRENT_API_MONITOR_ACCEPTANCE_FAILED"}
    assert result["database"]["cleanup_confirmed"] is None
    assert "removed" not in result["database"] and PRIVATE not in json.dumps(result)


def test_setup_unknown_does_not_claim_database_created_or_removed(parent):
    parent.failures["setup"] = acceptance.AcceptanceRejected(
        "CURRENT_API_MONITOR_ENGINE_CLEANUP_UNCONFIRMED"
    )
    result = acceptance.run_acceptance(parent.output)
    assert result["database"]["created"] is None
    assert result["database"]["cleanup_confirmed"] is False
    assert result["database"]["retained"] is True
    assert "removed" not in result["database"] and "engine" not in parent.events


def test_failed_drop_does_not_claim_removed_or_success(parent):
    parent.failures["cleanup"] = RuntimeError(PRIVATE)
    result = acceptance.run_acceptance(parent.output)
    assert result["status"] == "failed"
    assert result["database"]["cleanup_confirmed"] is None
    assert "removed" not in result["database"] and "drop-confirmed" not in parent.events


def test_output_reuse_is_rejected_before_database_creation(parent):
    parent.output.mkdir()
    with pytest.raises(acceptance.AcceptanceRejected, match="OUTPUT_INVALID"):
        acceptance.run_acceptance(parent.output)
    assert parent.events == ["port-free"]


@pytest.fixture
def api_pipeline(monkeypatch, tmp_path):
    """Actual run_api + real pure checks, with explicit IO doubles only."""
    values = evidence()
    original = descriptor()
    events, failures = [], {}
    state = {"at": moment(), "monitor": 0}
    output = tmp_path / "owned"
    output.mkdir()
    receipt = {
        "contract": acceptance.CONTRACT,
        "status": "not_completed",
        "stages": [],
        "identity": {"database": "mock-only-db", "oid": 123},
    }
    engine, lease = object(), object()
    monkeypatch.setattr(acceptance, "utc_now", lambda: state["at"])
    monkeypatch.setattr(acceptance.time, "sleep", lambda _: pytest.fail("unexpected polling"))
    monkeypatch.setattr(child_module, "static_catalog", lambda: {"index.html": "a" * 64})
    monkeypatch.setattr(
        acceptance,
        "snapshot",
        Mock(side_effect=[values["before_catalog"], values["after_catalog"]]),
    )
    monkeypatch.setattr(
        acceptance,
        "operations",
        Mock(side_effect=[values["before"], values["first_operations"], values["after"]]),
    )
    monkeypatch.setattr(
        acceptance,
        "quiesce",
        lambda value: events.append("quiesce") if value is engine else pytest.fail("engine"),
    )
    monkeypatch.setattr(
        acceptance, "identity", lambda value, expected: events.append("identity") or expected
    )
    owned = SimpleNamespace(pid=24680, check=Mock(), shutdown_checkpoint=values["shutdown"])

    @contextmanager
    def held(owned_lease, path, *, timeout):
        assert owned_lease is lease and path == output / "api-manifest.json" and timeout == 300
        events.append("api-enter")
        try:
            yield owned
        finally:
            events.append("api-stopped")
            state["at"] = moment(78)

    monkeypatch.setattr(acceptance, "held_api", held)

    def create(value, supplied, *, first_confirmed_at):
        assert value is engine and supplied == original
        assert first_confirmed_at == moment(6).isoformat()
        assert first_confirmed_at != values["first_monitor"]["last_commit"]["confirmed_at"]
        events.append("create-source")
        state["at"] = moment(10)
        return deepcopy(values["creation"])

    monkeypatch.setattr(acceptance.fixture, "create_blocked", create)
    monkeypatch.setattr(acceptance, "_target_rows", lambda *_: deepcopy(values["target_rows"]))

    def get(path):
        events.append("GET:" + path)
        if path == "/__acceptance/current-api-monitor":
            if "diagnostic" in failures:
                return {"contract": "wrong"}
            manifest = acceptance.process.strict_json((output / "api-manifest.json").read_bytes())
            return {
                "contract": acceptance.CONTRACT,
                "api_id": manifest["api_id"],
                "manifest_sha256": acceptance.process.digest_bytes(
                    (output / "api-manifest.json").read_bytes()
                ),
                "database": receipt["identity"]["database"],
                "oid": receipt["identity"]["oid"],
                "startup_catalog_sha256": acceptance.process.digest_bytes(
                    acceptance.process.json_bytes(manifest["startup_catalog"])
                ),
                "static_catalog_sha256": acceptance.process.digest_bytes(
                    acceptance.process.json_bytes(manifest["static_catalog"])
                ),
            }
        if "incident-monitor?" in path:
            state["monitor"] += 1
            first = state["monitor"] == 1
            state["at"] = moment(6 if first else 71)
            result = deepcopy(values["first_monitor"] if first else values["final_monitor"])
            if not first and "observer" in failures:
                result["observer_context"] = "f" * 64
            return acceptance.checks.IncidentMonitorStatus.model_validate(result).model_dump(
                mode="json"
            )
        if "events?" in path:
            state["at"] = moment(74)
            return deepcopy(values["http_timeline"])
        if path == "/api/v1/system/incidents?scope=fixture&status=all&limit=20":
            state["at"] = moment(72)
            return deepcopy(values["http_history"])
        pytest.fail("unrecognized fixed HTTP path")

    monkeypatch.setattr(acceptance, "http_get", get)
    real_oracle = acceptance.checks.after_run
    oracle_calls = []

    def oracle(before_catalog, after_catalog, **kwargs):
        events.append("oracle")
        disk = json.loads((output / "stopped-evidence.json").read_bytes())
        assert disk["status"] == "not_completed"
        assert disk["target_rows"] == kwargs["target_rows"] == values["target_rows"]
        assert disk["http_history"] == kwargs["http_history"] == values["http_history"]
        assert disk["http_timeline"] == kwargs["http_timeline"] == values["http_timeline"]
        assert disk["after_operations"] == kwargs["after"] == values["after"]
        for field, argument in (
            ("api_started_at", "started_at"),
            ("api_stopped_at", "stopped_at"),
            ("last_http_at", "last_http_at"),
        ):
            assert (
                disk[field]
                == receipt[field]
                == kwargs[argument].isoformat()
                == values[argument].isoformat()
            )
        oracle_calls.append(kwargs)
        if "oracle" in failures:
            raise acceptance.checks.ChecksRejected("CURRENT_API_MONITOR_EVIDENCE_INVALID")
        return real_oracle(before_catalog, after_catalog, **kwargs)

    monkeypatch.setattr(acceptance.checks, "after_run", oracle)

    def browser(directory, path, *, api_ready_at, timeout):
        assert directory == output / "ui" and not directory.exists()
        assert path == output / "browser-manifest.json" and api_ready_at == moment(6)
        assert 0 < timeout <= 120
        events.append("browser")
        if "browser" in failures:
            raise acceptance.browser.BrowserRejected(
                "CURRENT_API_MONITOR_BROWSER_CLEANUP_UNCONFIRMED"
            )
        result = {
            "status": "passed",
            "manifest_sha256": acceptance.process.digest_bytes(path.read_bytes()),
            "results_sha256": "a" * 64,
            "projects": sorted(acceptance.browser.PROJECTS),
            "proofs": [{"project": name} for name in sorted(acceptance.browser.PROJECTS)],
            "runner_exit_code": 0,
            "runner_exit_confirmed": True,
            "descendants_confirmed": True,
        }
        if "browser-result" in failures:
            result["descendants_confirmed"] = False
        return result

    return SimpleNamespace(
        values=values,
        descriptor=original,
        engine=engine,
        lease=lease,
        receipt=receipt,
        output=output,
        events=events,
        failures=failures,
        browser=browser,
        oracle_calls=oracle_calls,
    )


@pytest.mark.parametrize("with_ui", [False, True])
def test_actual_run_api_wires_ready_clock_raw_http_and_stopped_disk(api_pipeline, with_ui):
    value = api_pipeline
    acceptance.run_api(
        value.engine,
        value.lease,
        value.descriptor,
        value.output,
        value.receipt,
        ui=with_ui,
        browser_runner=value.browser,
    )
    assert value.receipt["api_exit_confirmed"] is True
    assert value.receipt["verification"]["graceful_shutdown_confirmed"] is True
    assert len(value.oracle_calls) == 1
    assert value.events.index("api-stopped") < value.events.index("oracle")
    assert value.events.count("quiesce") == 2
    assert ("browser" in value.events) is with_ui


def test_oracle_rejection_keeps_raw_stopped_bytes_and_never_confirms_success(api_pipeline):
    value = api_pipeline
    value.failures["oracle"] = True
    with pytest.raises(acceptance.checks.ChecksRejected, match="EVIDENCE_INVALID"):
        acceptance.run_api(value.engine, value.lease, value.descriptor, value.output, value.receipt)
    assert (value.output / "stopped-evidence.json").is_file()
    assert "verification" not in value.receipt and "api_exit_confirmed" not in value.receipt


@pytest.mark.parametrize("failure", ["diagnostic", "observer"])
def test_wrong_api_or_monitor_identity_stops_without_source_success(api_pipeline, failure):
    value = api_pipeline
    value.failures[failure] = True
    with pytest.raises(acceptance.AcceptanceRejected, match="IDENTITY_INVALID"):
        acceptance.run_api(value.engine, value.lease, value.descriptor, value.output, value.receipt)
    assert "api-stopped" in value.events and not value.oracle_calls
    assert "api_exit_confirmed" not in value.receipt


@pytest.mark.parametrize(
    "failure,code", [("browser", "BROWSER_CLEANUP_UNCONFIRMED"), ("browser-result", "UI_INVALID")]
)
def test_browser_unknown_or_incomplete_result_cannot_confirm_api_acceptance(
    api_pipeline, failure, code
):
    value = api_pipeline
    value.failures[failure] = True
    with pytest.raises(
        (acceptance.AcceptanceRejected, acceptance.browser.BrowserRejected), match=code
    ):
        acceptance.run_api(
            value.engine,
            value.lease,
            value.descriptor,
            value.output,
            value.receipt,
            ui=True,
            browser_runner=value.browser,
        )
    assert "api-stopped" in value.events and "api_exit_confirmed" not in value.receipt


def test_held_api_restores_private_body_preserve_code_without_rendering(monkeypatch):
    @contextmanager
    def owned(*args, **kwargs):
        try:
            yield object()
        except BaseException:
            raise acceptance.process.ApiProcessError("CURRENT_API_MONITOR_BODY_FAILED") from None

    monkeypatch.setattr(acceptance.process, "owned_api", owned)
    with pytest.raises(acceptance.fixture.FixtureRejected, match="SOURCE_COMMIT_UNCONFIRMED"):
        with acceptance.held_api(object(), object(), timeout=300):
            raise acceptance.fixture.FixtureRejected(
                "CURRENT_API_MONITOR_SOURCE_COMMIT_UNCONFIRMED"
            )


@pytest.mark.parametrize(
    "path",
    [
        "http://outside.example/",
        "/api/v1/system/incidents?scope=real&status=all&limit=20",
        "/ready",
        "/api/v1/system/incidents?scope=fixture&status=all&limit=1",
    ],
)
def test_http_allowlist_rejects_nonfixture_or_unfixed_requests_without_connection(path):
    with pytest.raises(acceptance.AcceptanceRejected, match="HTTP_INVALID"):
        acceptance.http_get(path)
    acceptance.http.client.HTTPConnection.assert_not_called()


@pytest.mark.parametrize("state", ["empty", "busy", "dispose_unknown"])
def test_actual_quiesce_requires_session_absence_without_forced_disconnect(monkeypatch, state):
    engine = SimpleNamespace(dispose=Mock())
    if state == "dispose_unknown":
        engine.dispose.side_effect = RuntimeError(PRIVATE)
    session = SimpleNamespace(scalar=Mock(return_value=state == "busy"))

    @contextmanager
    def read(value):
        assert value is engine
        yield session

    ticks = iter((0.0, 1.0, 6.0))
    monkeypatch.setattr(acceptance.checks, "read_session", read)
    monkeypatch.setattr(
        acceptance, "time", SimpleNamespace(monotonic=lambda: next(ticks), sleep=lambda _: None)
    )
    if state == "empty":
        acceptance.quiesce(engine)
        assert engine.dispose.call_count == 2
    else:
        code = "CONNECTIONS_UNCONFIRMED" if state == "busy" else "ENGINE_CLEANUP_UNCONFIRMED"
        with pytest.raises(acceptance.AcceptanceRejected, match=code) as error:
            acceptance.quiesce(engine)
        assert PRIVATE not in str(error.value)
    if session.scalar.call_count:
        assert "pg_terminate_backend" not in str(session.scalar.call_args.args[0])
        assert "pid<>pg_backend_pid()" in str(session.scalar.call_args.args[0])
