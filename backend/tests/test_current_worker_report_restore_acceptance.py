"""Offline G coordinator checks; no PostgreSQL, real subprocess or source IO."""

import hashlib
import json
from contextlib import contextmanager, nullcontext
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import current_worker_report_restore_acceptance as acceptance
import pytest
from process_database_support import RedactedEnvironment
from sqlalchemy.engine import make_url

NOW = datetime(2026, 10, 20, 17, tzinfo=UTC)
SOURCE = {
    "database": "laicai_test_process_" + "a" * 32,
    "oid": 123,
    "owner": "laicai",
    "marker": "laicai-process-smoke-owner:" + "b" * 32,
    "schema_revision": acceptance.HEAD,
    "table_count": 72,
    "trigger_count": 112,
    "trigger_hash": "c" * 64,
}
TARGET = {
    "database": "laicai_test_restore_" + "d" * 32,
    "oid": 124,
    "owner": "laicai",
    "owner_oid": 10,
    "marker": "laicai-current-worker-restore-owner:" + "e" * 32,
}
CATALOG = {
    "logical": {"sample": "sealed"},
    "protection_and_sequences": {
        "schema_revision": acceptance.HEAD,
        "table_count": 72,
        "triggers": {"count": 112},
        "sequences": {"count": 13},
    },
}


def operations_value():
    """Closed raw-envelope double; the independent oracle owns row semantics."""
    journal = acceptance.checks.journal
    return {
        "contract": "current-worker-report-restore-checks/v2",
        "tables": {name: [] for name in acceptance.checks.TABLES},
        "sequence_runtime": {
            name: {"last_value": 1, "is_called": True}
            for name in (
                "observations_sequence_seq",
                "strategy_observations_sequence_seq",
                "account_valuations_sequence_seq",
                "account_comparisons_sequence_seq",
                "decision_receipts_sequence_seq",
                "predictions_sequence_seq",
                "prediction_evaluations_sequence_seq",
                "platform_incident_events_sequence_seq",
                "platform_task_source_events_id_seq",
                "procrastinate_jobs_id_seq",
                "procrastinate_events_id_seq",
                "procrastinate_workers_id_seq",
                "procrastinate_periodic_defers_id_seq",
            )
        },
        "capture_markers": {
            table: [
                json.dumps(
                    {"singleton": True, "contract": contract, "started_at": NOW.isoformat()},
                    sort_keys=True,
                )
            ]
            for table, contract in journal.MARKERS.items()
        },
        "proof_tables": {table: [] for table in journal.PROOF_MODELS},
    }


def financial_value():
    """Full F snapshot shape, doubled rather than claiming real financial proof."""
    return {
        "contract": acceptance.financial_checks.CONTRACT,
        "variant": "priced",
        "context_hash": "f" * 64,
        "financial": {
            role: {
                "account": {
                    "id": "00000000-0000-4000-8000-00000000000" + str(index),
                    "revision": revision,
                    "cash": cash,
                    "fees": fees,
                    "frozen_cash": "0",
                    "available_cash": cash,
                    "state_hash": str(index) * 64,
                    "binding_hash": "a" * 64,
                    "positions": [],
                    "orders": [],
                },
                "facts": [],
                "run": {},
                "attempts": [],
                "commands": [],
                "fact_receipts": [],
                **(
                    {"export_hashes": {"json": "1" * 64, "csv": "2" * 64}}
                    if role == "strategy"
                    else {}
                ),
            }
            for role, index, revision, cash, fees in (
                ("strategy", 1, 9, "70240", "30"),
                ("benchmark", 2, 6, "10720", "90"),
            )
        },
        "valuation_reports": {"strategy": [], "benchmark": []},
        "comparison_reports": [],
        "current": {
            "valuation_report_ids": {"strategy": "a" * 64, "benchmark": "b" * 64},
            "comparison_report_id": "c" * 64,
            "watermarks": {"strategy": 4, "benchmark": 3},
        },
        "comparison_export_hashes": {"json": "3" * 64, "csv": "4" * 64},
        "price_publication": {
            "snapshot_id": "5" * 64,
            "bar_id": "6" * 64,
            "observation_id": "7" * 64,
        },
    }


def oracle_result():
    # More than five events is intentional: comparison can legally recheck
    # after a valuation dependency, not only at its own original due time.
    return {
        "closed_delta": True,
        "journal": {
            "contract": acceptance.checks.journal.CONTRACT,
            "new_events": 7,
            "source_ids": list(range(10, 17)),
            "subjects": 5,
            "by_relation": {"action_jobs": 2, "valuation_jobs": 2, "comparison_jobs": 3},
        },
    }


@pytest.fixture(autouse=True)
def no_resources(monkeypatch):
    for module, names in (
        (acceptance, ("create_database_engine", "isolated_process_database")),
        (acceptance.process, ("owned_worker",)),
        (acceptance.tools, ("verify_toolchain", "dump_database", "restore_database")),
        (acceptance.restore_database, ("empty_restore_database",)),
    ):
        for name in names:
            monkeypatch.setattr(
                module, name, Mock(side_effect=AssertionError("resource forbidden"))
            )


@pytest.fixture
def opted_in(monkeypatch):
    monkeypatch.setattr(acceptance, "SCHEMA_REVISION", acceptance.HEAD)
    for flag in acceptance.FLAGS:
        monkeypatch.setenv(flag, "1")
    monkeypatch.setenv(
        acceptance.ADMIN_VARIABLE,
        "postgresql+psycopg://laicai:private-sentinel@127.0.0.1:15432/laicai_test_worker_report_restore_admin",
    )


@pytest.mark.parametrize("flag", acceptance.FLAGS)
def test_parent_requires_every_explicit_flag_before_resources(
    monkeypatch, opted_in, tmp_path, flag
):
    monkeypatch.delenv(flag)
    with pytest.raises(acceptance.AcceptanceRejected, match="OPT_IN_REQUIRED"):
        acceptance.run_acceptance(tmp_path / "not-created")
    assert list(tmp_path.iterdir()) == []
    acceptance.create_database_engine.assert_not_called()
    acceptance.tools.verify_toolchain.assert_not_called()


def test_restored_child_never_borrows_f_flag(monkeypatch, opted_in):
    monkeypatch.delenv("LAICAI_CURRENT_WORKER_SPLIT_ACCEPTANCE")
    acceptance.require_opt_in(child=True)
    with pytest.raises(acceptance.AcceptanceRejected, match="OPT_IN_REQUIRED"):
        acceptance.require_opt_in()


@pytest.mark.parametrize(
    "change",
    [
        {"host": "localhost"},
        {"host": "192.0.2.1"},
        {"port": 5432},
        {"username": "postgres"},
        {"database": "laicai_local_20261020"},
        {"database": "laicai_test_worker_split_admin"},
        {"query": {"service": "foreign"}},
        {"password": ""},
    ],
)
def test_exact_admin_placeholder_and_secret_safe_errors(monkeypatch, opted_in, change):
    url = make_url(acceptance.os.environ[acceptance.ADMIN_VARIABLE]).set(**change)
    monkeypatch.setenv(acceptance.ADMIN_VARIABLE, url.render_as_string(hide_password=False))
    with pytest.raises(acceptance.AcceptanceRejected, match="ADMIN_INVALID") as caught:
        acceptance.source_settings()
    assert "private-sentinel" not in str(caught.value)


def test_parent_settings_explicitly_close_external_and_static(monkeypatch, opted_in):
    for key in acceptance.SETTING_GATES:
        monkeypatch.setenv("LAICAI_" + key.upper(), "1")
    monkeypatch.setenv("LAICAI_STATIC_DIR", "foreign")
    settings = acceptance.source_settings()
    assert settings.static_dir is None
    assert not any(getattr(settings, key) for key in acceptance.SETTING_GATES)
    assert "private-sentinel" not in repr(settings)


@pytest.mark.parametrize("args,code", [([], 2), (["--help"], 0), (["--unknown"], 2)])
def test_explicit_command_and_help_do_not_touch_resources(args, code):
    assert acceptance.main(args) == code
    acceptance.tools.verify_toolchain.assert_not_called()
    acceptance.create_database_engine.assert_not_called()


@pytest.mark.parametrize("key", ["SCHEMA_REVISION", "COVERAGE"])
def test_current_schema_and_scan_contract_required(monkeypatch, opted_in, key):
    monkeypatch.setattr(acceptance, key, "old" if key == "SCHEMA_REVISION" else ())
    with pytest.raises(acceptance.AcceptanceRejected, match="CURRENT_CODE_REQUIRED"):
        acceptance.require_opt_in()


def test_g_v2_contract_pairs_current_process_and_checks_without_relabelling_f():
    assert acceptance.CONTRACT == acceptance.process.CONTRACT == "current-worker-report-restore/v2"
    assert acceptance.checks.CONTRACT == "current-worker-report-restore-checks/v2"
    assert acceptance.worker.CONTRACT == "current-worker-split/v1"
    assert len(acceptance.MANIFEST_KEYS) == 11 and acceptance.MAX_TARGET_SECONDS == 1050
    assert len(acceptance.checks.TABLES) == 10
    assert "platform_task_source_events" in acceptance.checks.TABLES
    assert acceptance.checks.MAX_ROWS == 1024
    assert acceptance.checks.MAX_ROW_BYTES == 256 * 1024
    assert acceptance.checks.MAX_TOTAL_BYTES == 4 * 1024 * 1024
    operations = operations_value()
    assert set(operations) == {
        "contract",
        "tables",
        "sequence_runtime",
        "capture_markers",
        "proof_tables",
    }
    assert len(operations["tables"]) == 10 and len(operations["sequence_runtime"]) == 13
    assert len(operations["capture_markers"]) == len(operations["proof_tables"]) == 6


@pytest.mark.parametrize("module", ["process", "checks"])
def test_stale_process_or_checker_version_cannot_start_v2_resources(monkeypatch, opted_in, module):
    target = getattr(acceptance, module)
    monkeypatch.setattr(target, "CONTRACT", target.CONTRACT.replace("/v2", "/v1"))
    with pytest.raises(acceptance.AcceptanceRejected, match="CURRENT_CODE_REQUIRED"):
        acceptance.require_opt_in()
    acceptance.tools.verify_toolchain.assert_not_called()
    acceptance.create_database_engine.assert_not_called()


def manifest_file(monkeypatch, tmp_path):
    import test_current_worker_split_fixture as fixture_tests

    descriptor = fixture_tests.descriptor()
    source = {**SOURCE, "database": descriptor["database"]}
    manifest = {
        "contract": acceptance.CONTRACT,
        "source_identity": source,
        "target_identity": deepcopy(TARGET),
        "fixture": descriptor,
        "source_started_at": (NOW - timedelta(minutes=2)).isoformat(),
        "source_financial_hash": "f" * 64,
        "startup_catalog": deepcopy(CATALOG),
        **acceptance.worker.runtime_environments(),
        "created_at": (NOW - timedelta(seconds=1)).isoformat(),
    }
    path = tmp_path / "manifest.json"
    monkeypatch.setattr(acceptance, "utc_now", lambda: NOW)

    def save(raw=None):
        path.write_bytes(json.dumps(manifest).encode() if raw is None else raw)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        monkeypatch.setenv(acceptance.process.MANIFEST_HASH, digest)
        return digest

    save()
    return path, manifest, save


def test_real_original_f_descriptor_stays_source_bound(monkeypatch, opted_in, tmp_path):
    path, value, save = manifest_file(monkeypatch, tmp_path)
    original = deepcopy(value["fixture"])
    digest = save()
    assert acceptance.load_manifest(path, expected_hash=digest) == value
    assert value["fixture"] == original
    assert value["source_identity"]["database"] == original["database"]
    assert value["target_identity"]["database"] != original["database"]
    assert len(value) == 11


@pytest.mark.parametrize(
    "contract", ["current-worker-report-restore/v1", "current-worker-report-restore/v3", True]
)
def test_old_or_unknown_g_manifest_tag_is_rejected_even_with_current_shape_and_fresh_hash(
    monkeypatch, opted_in, tmp_path, contract
):
    path, value, save = manifest_file(monkeypatch, tmp_path)
    value["contract"] = contract
    save()
    with pytest.raises(acceptance.AcceptanceRejected, match="MANIFEST_INVALID"):
        acceptance.load_manifest(path)
    acceptance.create_database_engine.assert_not_called()


@pytest.mark.parametrize(
    "change",
    [
        "contract",
        "source-name",
        "source-oid",
        "source-marker",
        "target-source-oid",
        "target-name",
        "extra",
        "missing-env",
        "financial_environment",
        "valuation_environment",
        "comparison_environment",
        "future",
        "naive",
        "source-after-created",
        "hash",
        "catalog",
    ],
)
def test_manifest_rejects_identity_runtime_or_original_context_drift(
    monkeypatch, opted_in, tmp_path, change
):
    path, value, save = manifest_file(monkeypatch, tmp_path)
    if change.endswith("_environment"):
        value[change] = {"changed": True}
    elif change == "contract":
        value["contract"] = "current-worker-restore/v1"
    elif change == "source-name":
        value["source_identity"]["database"] = TARGET["database"]
    elif change == "source-oid":
        value["source_identity"]["oid"] = True
    elif change == "source-marker":
        value["source_identity"]["marker"] = TARGET["marker"]
    elif change == "target-source-oid":
        value["target_identity"]["oid"] = value["source_identity"]["oid"]
    elif change == "target-name":
        value["target_identity"]["database"] = "laicai_local_20261020"
    elif change == "extra":
        value["entry"] = "foreign"
    elif change == "missing-env":
        del value["comparison_environment"]
    elif change == "future":
        value["created_at"] = (NOW + timedelta(microseconds=1)).isoformat()
    elif change == "naive":
        value["created_at"] = "2026-10-20T16:59:00"
    elif change == "source-after-created":
        value["source_started_at"] = NOW.isoformat()
    elif change == "hash":
        value["source_financial_hash"] = "not-a-hash"
    else:
        value["startup_catalog"]["protection_and_sequences"]["sequences"]["count"] = 12
    save()
    with pytest.raises(acceptance.AcceptanceRejected, match="MANIFEST_INVALID"):
        acceptance.load_manifest(path)


@pytest.mark.parametrize(
    "raw", [b'{"contract":1,"contract":2}', b'{"x":NaN}', b"not-json", b"\xff"]
)
def test_manifest_duplicate_or_invalid_encoding_is_closed(monkeypatch, opted_in, tmp_path, raw):
    path, _, save = manifest_file(monkeypatch, tmp_path)
    save(raw)
    with pytest.raises(acceptance.AcceptanceRejected, match="MANIFEST_INVALID"):
        acceptance.load_manifest(path)


def test_manifest_hash_size_and_local_path_are_pinned(monkeypatch, opted_in, tmp_path):
    path, _, save = manifest_file(monkeypatch, tmp_path)
    monkeypatch.setenv(acceptance.process.MANIFEST_HASH, "0" * 64)
    with pytest.raises(acceptance.AcceptanceRejected, match="MANIFEST_INVALID"):
        acceptance.load_manifest(path)
    save(b"x" * (acceptance.process.MAX_MANIFEST_BYTES + 1))
    for candidate in (path, path.with_name("foreign.json"), path.relative_to(path.anchor)):
        with pytest.raises(acceptance.AcceptanceRejected, match="MANIFEST_INVALID"):
            acceptance.load_manifest(candidate)


def test_nested_unknown_outcomes_preserve_both_owned_contexts():
    original = acceptance.process.WorkerProcessError("CURRENT_WORKER_CLEANUP_UNCONFIRMED")
    group = ExceptionGroup(
        "private-sentinel", [ValueError("foreign"), ExceptionGroup("inner", [original])]
    )
    bridged = acceptance.source_context_error(group)
    assert bridged.code == "CURRENT_REPORT_RESTORE_NESTED_OUTCOME_UNCONFIRMED"
    assert acceptance.preserved(bridged)
    assert "private-sentinel" not in json.dumps(acceptance.safe_failure(group))
    assert not acceptance.preserved(RuntimeError("ordinary"))
    assert acceptance.AcceptanceRejected([]).code == "CURRENT_REPORT_RESTORE_ACCEPTANCE_FAILED"


@pytest.mark.parametrize(
    "code,expected",
    [
        ("CURRENT_REPORT_RESTORE_METADATA_CHANGED", True),
        ("CURRENT_REPORT_RESTORE_JOB_SCHEDULE_INVALID", True),
        ("CURRENT_REPORT_RESTORE_INPUT_TARGET_IDENTITY_INVALID", True),
        ("CURRENT_REPORT_RESTORE_private-sentinel", False),
        ("CURRENT_REPORT_RESTORE_INPUT_private-sentinel", False),
        (["private-sentinel"], False),
    ],
)
def test_diagnostic_codes_are_closed_and_never_include_error_messages(code, expected):
    error = ValueError("private-sentinel")
    error.code = code
    result = acceptance.safe_failure(error)
    assert (result.get("code") == code) if expected else "code" not in result
    assert "private-sentinel" not in json.dumps(result)


@pytest.mark.parametrize("cleanup", [False, "raise"])
def test_parent_engine_unknown_close_gets_a_preservation_code(monkeypatch, cleanup):
    engine = object()
    monkeypatch.setattr(acceptance, "create_database_engine", lambda _: engine)

    def dispose(_):
        if cleanup == "raise":
            raise RuntimeError("private-sentinel")
        return cleanup

    monkeypatch.setattr(acceptance, "_dispose", dispose)
    with pytest.raises(acceptance.AcceptanceRejected, match="ENGINE_CLEANUP_UNCONFIRMED") as caught:
        with acceptance.checked_engine(object(), {}):
            pass
    assert acceptance.preserved(caught.value)


def test_connection_quiescence_failure_is_not_forced(monkeypatch):
    monkeypatch.setattr(
        acceptance.worker, "wait_stopped", Mock(side_effect=RuntimeError("private-sentinel"))
    )
    with pytest.raises(acceptance.AcceptanceRejected, match="CONNECTIONS_UNCONFIRMED") as caught:
        acceptance.quiesce(object())
    assert acceptance.preserved(caught.value)


@pytest.mark.parametrize("fault", [None, "user", "owner", "oid", "head", "retired", "health"])
def test_target_reads_its_actual_distinct_restore_identity(monkeypatch, fault):
    row = [TARGET["database"], TARGET["oid"], "laicai", 10, "laicai", TARGET["marker"]]
    if fault in {"user", "owner", "oid"}:
        row[{"user": 4, "owner": 3, "oid": 1}[fault]] = "foreign"

    class ReadSession:
        def execute(self, sql):
            assert str(sql).startswith("SELECT") and "FOR UPDATE" not in str(sql)
            return SimpleNamespace(one=lambda: row)

        def scalars(self, _):
            return SimpleNamespace(all=lambda: ["old" if fault == "head" else acceptance.HEAD])

        def scalar(self, _):
            return "retired" if fault == "retired" else None

    monkeypatch.setattr(acceptance, "read_session", lambda _: nullcontext(ReadSession()))
    monkeypatch.setattr(
        acceptance,
        "database_health",
        lambda _: SimpleNamespace(status="failed" if fault == "health" else "ready"),
    )
    monkeypatch.setattr(acceptance, "assert_worker_safe", Mock())
    engine = SimpleNamespace(
        url=make_url(
            "postgresql+psycopg://laicai:private-sentinel@127.0.0.1:15432/" + TARGET["database"]
        )
    )
    if fault is None:
        assert acceptance.target_identity(engine, TARGET) == TARGET
        acceptance.assert_worker_safe.assert_called_once_with(engine)
    else:
        with pytest.raises(acceptance.AcceptanceRejected, match="IDENTITY_(CHANGED|INVALID)"):
            acceptance.target_identity(engine, TARGET)


@pytest.mark.parametrize("fault", [None, "catalog", "financial", "dispose"])
def test_child_checks_startup_copy_then_closes_session_before_main(monkeypatch, fault):
    import laicai.worker as worker_module

    descriptor = {"original": "source-not-target"}
    financial = {"original_financial": True}
    manifest = {
        "target_identity": TARGET,
        "startup_catalog": deepcopy(CATALOG),
        "fixture": descriptor,
        "source_started_at": (NOW - timedelta(minutes=2)).isoformat(),
        "source_financial_hash": acceptance.replay.digest(financial),
    }
    events = []
    monkeypatch.setattr(acceptance, "load_manifest", lambda _: manifest)
    monkeypatch.setattr(
        acceptance,
        "Settings",
        lambda: SimpleNamespace(static_dir=None, **dict.fromkeys(acceptance.SETTING_GATES, False)),
    )
    monkeypatch.setattr(acceptance, "create_database_engine", lambda _: object())
    monkeypatch.setattr(acceptance, "target_identity", lambda *_: events.append("identity"))
    monkeypatch.setattr(
        acceptance.catalog,
        "snapshot",
        lambda _: {**CATALOG, **({"extra": True} if fault == "catalog" else {})},
    )
    monkeypatch.setattr(
        acceptance, "financial", lambda *_: {} if fault == "financial" else financial
    )

    @contextmanager
    def reading(_):
        events.append("session-open")
        try:
            yield object()
        finally:
            events.append("session-closed")

    @contextmanager
    def providing(_session, original, _now, *, target_identity):
        assert original is descriptor and target_identity is TARGET
        events.append("inputs-enter")
        try:
            yield
        finally:
            events.append("inputs-exit")

    monkeypatch.setattr(acceptance, "read_session", reading)
    monkeypatch.setattr(acceptance.inputs, "provide_inputs", providing)
    monkeypatch.setattr(
        acceptance, "_dispose", lambda _: events.append("dispose") or fault != "dispose"
    )
    monkeypatch.setattr(acceptance.sys, "argv", ["original"])

    def main():
        assert events[-1] == "session-closed"
        assert acceptance.sys.argv == ["laicai.worker"]
        events.append("normal-main")

    monkeypatch.setattr(worker_module, "main", main)
    if fault:
        with pytest.raises(acceptance.AcceptanceRejected):
            acceptance.worker_fixture(None)
    else:
        acceptance.worker_fixture(None)
    assert events[-1] == "dispose"
    if fault in {"catalog", "financial"}:
        assert "normal-main" not in events and "inputs-enter" not in events
    else:
        assert events == [
            "identity",
            "session-open",
            "inputs-enter",
            "session-closed",
            "normal-main",
            "inputs-exit",
            "dispose",
        ]


def target_pipeline(monkeypatch, tmp_path, *, fault=None):
    events, clock = [], [0.0]
    financial = financial_value()
    descriptor = {"chain": {"synthetic_times": {"next_close": "future"}}}
    jobs = {"original": "five-immutable-due-plans"}
    operations = operations_value()
    receipt = {
        "source": {},
        "target": {},
        "stages": [],
        "source_identity": SOURCE,
        "target_identity": TARGET,
        "source_workers": {
            "cycles": [
                {
                    "run_id": "source-one",
                    "presence_pid": 111,
                    "pid": 222,
                    "health_check_id": "old-one",
                },
                {
                    "run_id": "source-two",
                    "presence_pid": 333,
                    "pid": 444,
                    "health_check_id": "old-two",
                },
            ]
        },
    }
    original_start = NOW - timedelta(minutes=2)
    monkeypatch.setattr(acceptance, "utc_now", lambda: NOW + timedelta(seconds=clock[0]))
    monkeypatch.setattr(
        acceptance,
        "time",
        SimpleNamespace(
            monotonic=lambda: clock[0], sleep=lambda _: clock.__setitem__(0, clock[0] + 60)
        ),
    )
    monkeypatch.setattr(acceptance, "target_identity", lambda *_: events.append("target-identity"))
    monkeypatch.setattr(acceptance, "read_session", lambda _: nullcontext(object()))
    monkeypatch.setattr(acceptance.checks, "jobs_snapshot", lambda *_: jobs)
    monkeypatch.setattr(
        acceptance.checks,
        "max_due",
        lambda _: NOW + timedelta(seconds=1000 if fault == "budget" else 900),
    )
    monkeypatch.setattr(
        acceptance.worker.common,
        "check_runtime_window",
        lambda *_a, **_kw: events.append("rollover"),
    )

    def enqueue(_):
        events.append("health-enqueue")
        return "new-health"

    monkeypatch.setattr(acceptance.worker, "enqueue_health", enqueue)
    monkeypatch.setattr(acceptance, "quiesce", lambda _: events.append("quiesce"))

    def snapshot(_):
        events.append("catalog")
        return deepcopy(CATALOG)

    monkeypatch.setattr(acceptance.catalog, "snapshot", snapshot)
    monkeypatch.setattr(acceptance.checks, "operational_snapshot", lambda _: operations)

    def rechecked(_s, _d, baseline, *, target_started_at):
        assert baseline is jobs and target_started_at == NOW
        return clock[0] >= 900 and fault != "timeout"

    monkeypatch.setattr(acceptance.checks, "rechecks_ready", rechecked)

    def audit(before, after, **kwargs):
        events.append("delta-audit")
        assert before == after == CATALOG
        assert kwargs["target_identity"] is TARGET
        assert kwargs["baseline_operations"] is operations
        assert kwargs["after_operations"] is operations
        assert kwargs["baseline_financial"] is financial
        assert kwargs["target_started_at"] == NOW
        assert kwargs["baseline_jobs"] is jobs
        assert kwargs["health_check_id"] == "new-health"
        return oracle_result()

    monkeypatch.setattr(acceptance.checks, "after_run", audit)
    monkeypatch.setattr(
        acceptance.process, "checked_child_environment", lambda *_: RedactedEnvironment()
    )
    monkeypatch.setattr(acceptance.process, "direct_python_command", lambda _: ["fixed-g-entry"])
    saved_manifests = []

    def load(path, *, expected_hash):
        assert hashlib.sha256(path.read_bytes()).hexdigest() == expected_hash
        value = json.loads(path.read_text())
        saved_manifests.append(value)
        return value

    monkeypatch.setattr(acceptance, "load_manifest", load)

    @contextmanager
    def child(command, environment, logfile, *, timeout):
        assert command == ["fixed-g-entry"]
        assert timeout == 1050
        assert all(environment[key] == "1" for key in acceptance.CHILD_FLAGS)
        assert "LAICAI_CURRENT_WORKER_SPLIT_ACCEPTANCE" not in environment
        events.append("child-start")
        try:
            yield SimpleNamespace(pid=999, check=lambda: None)
        finally:
            events.append("child-stop")

    monkeypatch.setattr(acceptance.process, "owned_worker", child)

    def operational(_s, health, *, previous_run):
        assert health == "new-health" and previous_run == "source-two"
        return {
            "run_id": "source-one" if fault == "old-run" else "target-new",
            "records": {
                key: "failed" if fault == key else "returned"
                for key in ("corporate_action", "account_valuation", "account_comparison")
            },
            "health_check_id": health,
            "presence_pid": 888,
            "cycle": 1,
        }

    monkeypatch.setattr(acceptance.worker, "process_snapshot", operational)

    def read_financial(_engine, value, started):
        assert value is descriptor and started == original_start
        events.append("financial-original-start")
        return {} if fault == "financial" else financial

    monkeypatch.setattr(acceptance, "financial", read_financial)
    return descriptor, financial, receipt, original_start, events, clock, saved_manifests


def test_actual_target_protocol_waits_original_due_without_clock_or_plan_changes(
    monkeypatch, tmp_path
):
    descriptor, financial, receipt, start, events, clock, manifests = target_pipeline(
        monkeypatch, tmp_path
    )
    acceptance.run_target(
        object(),
        SimpleNamespace(settings=object()),
        descriptor,
        start,
        financial,
        CATALOG,
        tmp_path,
        receipt,
    )
    assert clock[0] == 900
    assert events.index("health-enqueue") < events.index("catalog") < events.index("child-start")
    assert (
        events.index("child-stop")
        < events.index("financial-original-start")
        < events.index("delta-audit")
    )
    assert receipt["target_worker"]["exit_confirmed"] is True
    assert receipt["target_worker"]["operations_verified"] == oracle_result()
    assert manifests[0] == manifests[1]
    assert manifests[0]["source_started_at"] == start.isoformat()
    assert manifests[0]["source_identity"] == SOURCE
    assert manifests[0]["target_identity"] == TARGET


@pytest.mark.parametrize(
    "fault,code",
    [
        ("budget", "RECHECK_BUDGET_INVALID"),
        ("timeout", "TARGET_DEADLINE_EXCEEDED"),
        ("old-run", "SCAN_INVALID"),
        ("corporate_action", "SCAN_INVALID"),
        ("account_valuation", "SCAN_INVALID"),
        ("account_comparison", "SCAN_INVALID"),
        ("financial", "FINANCIAL_MISMATCH"),
    ],
)
def test_pending_or_false_restored_worker_evidence_never_passes(monkeypatch, tmp_path, fault, code):
    descriptor, financial, receipt, start, events, _, _ = target_pipeline(
        monkeypatch, tmp_path, fault=fault
    )
    with pytest.raises(acceptance.AcceptanceRejected, match=code):
        acceptance.run_target(
            object(),
            SimpleNamespace(settings=object()),
            descriptor,
            start,
            financial,
            CATALOG,
            tmp_path,
            receipt,
        )
    if fault == "budget":
        assert "child-start" not in events and "health-enqueue" not in events
    else:
        assert "child-stop" in events
    assert "delta-audit" not in events
