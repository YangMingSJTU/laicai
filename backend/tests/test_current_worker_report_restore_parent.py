"""Offline G parent cleanup graph; every database/tool/Worker boundary is doubled."""

import json
from contextlib import contextmanager, nullcontext
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import current_worker_report_restore_acceptance as acceptance
import pytest

NOW = datetime(2026, 10, 20, 17, tzinfo=UTC)
SOURCE_STARTED = NOW - timedelta(minutes=2)


@pytest.fixture(autouse=True)
def no_resources(monkeypatch):
    for module, names in (
        (acceptance, ("create_database_engine", "isolated_process_database")),
        (acceptance.process, ("owned_worker",)),
        (acceptance.worker, ("run_workers",)),
        (acceptance.tools, ("verify_toolchain", "dump_database", "restore_database")),
        (acceptance.restore_database, ("empty_restore_database",)),
        (acceptance.inputs, ("provide_inputs",)),
    ):
        for name in names:
            monkeypatch.setattr(
                module, name, Mock(side_effect=AssertionError("resource forbidden"))
            )


@pytest.fixture
def pipeline(monkeypatch, tmp_path):
    """Keep actual parent/restore/checked-engine logic and model both context contracts."""
    monkeypatch.setattr(acceptance, "SCHEMA_REVISION", acceptance.HEAD)
    for flag in acceptance.FLAGS:
        monkeypatch.setenv(flag, "1")
    events, failures = [], {}
    source_identity = {
        "database": "laicai_test_process_" + "a" * 32,
        "oid": 123,
        "owner": "laicai",
        "marker": "laicai-process-smoke-owner:" + "b" * 32,
        "schema_revision": acceptance.HEAD,
        "table_count": 72,
        "trigger_count": 112,
        "trigger_hash": "c" * 64,
    }
    target_identity = {
        "database": "laicai_test_restore_" + "d" * 32,
        "oid": 124,
        "owner": "laicai",
        "owner_oid": 10,
        "marker": "laicai-current-worker-restore-owner:" + "e" * 32,
    }
    catalog = {
        "logical": {"sealed_rows": "unchanged"},
        "protection_and_sequences": {
            "schema_revision": acceptance.HEAD,
            "table_count": 72,
            "triggers": {"count": 112},
            "sequences": {"count": 13},
        },
    }
    from test_current_worker_report_restore_acceptance import financial_value, oracle_result

    financial = financial_value()
    descriptor = {"database": source_identity["database"], "context_hash": "original-f"}
    source_settings, target_settings = object(), object()
    source = SimpleNamespace(name=source_identity["database"], settings=source_settings)
    target = SimpleNamespace(name=target_identity["database"], settings=target_settings)
    engines = {
        source_settings: SimpleNamespace(label="source"),
        target_settings: SimpleNamespace(label="target"),
    }
    monkeypatch.setattr(acceptance, "ROOT", tmp_path)
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    output = artifacts / ("current-worker-restore-20261020T170000Z-" + "f" * 32)
    monkeypatch.setattr(acceptance, "source_settings", lambda: source_settings)
    monkeypatch.setattr(acceptance, "utc_now", lambda: NOW)
    monkeypatch.setattr(acceptance, "external_sources_disabled", nullcontext)
    monkeypatch.setattr(acceptance.fixture, "scenario", lambda *_: "preflight-scenario")
    monkeypatch.setattr(
        acceptance.fixture,
        "synthetic_times",
        lambda scenario: {"next_close": "2026-10-21T15:00:00+00:00"},
    )

    def maybe_fail(name):
        if name in failures:
            raise failures[name]

    @contextmanager
    def database_context(label, lease, codes, *, recursive):
        assert codes == acceptance.PRESERVE_ERRORS
        events.append(label + "-creation-attempt")
        maybe_fail(label + "-setup")
        try:
            yield lease
        except BaseException as error:
            retain = acceptance.preserved(error) if recursive else vars(error).get("code") in codes
            events.append(label + ("-retain" if retain else "-drop-attempt"))
            maybe_fail(label + "-cleanup")
            if not retain:
                events.append(label + "-drop-confirmed")
            raise
        else:
            events.append(label + "-drop-attempt")
            maybe_fail(label + "-cleanup")
            events.append(label + "-drop-confirmed")

    monkeypatch.setattr(
        acceptance,
        "isolated_process_database",
        lambda settings, *, preserve_on_error_codes: database_context(
            "source", source, preserve_on_error_codes, recursive=False
        ),
    )
    monkeypatch.setattr(
        acceptance.restore_database,
        "empty_restore_database",
        lambda settings, *, preserve_on_error_codes: database_context(
            "target", target, preserve_on_error_codes, recursive=True
        ),
    )

    def make_engine(settings):
        engine = engines[settings]
        events.append(engine.label + "-engine")
        return engine

    def dispose(engine):
        events.append(engine.label + "-dispose")
        return not (
            (engine.label + "-dispose" in failures)
            or (
                engine.label + "-close" in failures
                and (
                    (engine.label == "target" and "target-worker-stopped" in events)
                    or (engine.label == "source" and "stage:source_final_verified" in events)
                )
            )
        )

    monkeypatch.setattr(acceptance, "create_database_engine", make_engine)
    monkeypatch.setattr(acceptance, "_dispose", dispose)
    monkeypatch.setattr(
        acceptance.worker,
        "wait_stopped",
        lambda engine: events.append(engine.label + "-no-sessions"),
    )

    def source_check(engine, expected=None):
        assert engine is engines[source_settings]
        assert expected is None or expected == source_identity
        events.append("source-identity")
        return deepcopy(source_identity)

    def target_check(lease, *, empty=False):
        assert lease is target
        events.append("target-empty" if empty else "target-identity")
        return deepcopy(target_identity)

    def engine_target_check(engine, expected):
        assert engine is engines[target_settings]
        assert expected == target_identity
        events.append("target-engine-identity")
        return deepcopy(target_identity)

    monkeypatch.setattr(acceptance.worker, "identity", source_check)
    monkeypatch.setattr(
        acceptance.restore_database, "check_empty", lambda lease: target_check(lease, empty=True)
    )
    monkeypatch.setattr(acceptance.restore_database, "check_identity", target_check)
    monkeypatch.setattr(acceptance, "target_identity", engine_target_check)

    def verify_tools():
        events.append("toolchain")
        maybe_fail("toolchain")
        return {"pg_dump": "17.11", "pg_restore": "17.11"}

    def runtime_window(*_args, **kwargs):
        assert kwargs == {"seconds": 1800, "now": NOW}
        events.append("runtime-window")
        maybe_fail("runtime-window")

    def prepare(engine, lease, directory, receipt):
        assert engine is engines[source_settings] and lease is source and directory == output
        events.append("source-prepare")
        maybe_fail("source-prepare")
        events.extend(["source-worker-1-stopped", "source-worker-2-stopped"])
        receipt["source_workers"] = {
            "final": deepcopy(financial),
            "cycles": [{"run_id": "source-first"}, {"run_id": "source-second"}],
            "worker_exit_confirmed": True,
        }
        return deepcopy(descriptor), SOURCE_STARTED

    def snapshot(engine):
        events.append(engine.label + "-catalog")
        maybe_fail(engine.label + "-catalog")
        return deepcopy(failures.get(engine.label + "-fingerprint", catalog))

    def financial_snapshot(engine, original, started_at):
        assert original == descriptor
        assert started_at == SOURCE_STARTED
        events.append(engine.label + "-financial")
        return deepcopy(failures.get(engine.label + "-financial", financial))

    def dump(lease, directory, *, source_identity):
        assert lease is source and directory == output
        assert source_identity["oid"] == 123
        events.append("dump")
        maybe_fail("dump")
        return acceptance.tools.BackupInfo(
            directory / "backup.dump", 50, "0" * 64, source.name, 123
        )

    def restore(lease, backup):
        assert lease is target and backup.source_oid == 123
        events.append("restore")
        maybe_fail("restore")

    def run_target(
        engine,
        lease,
        original,
        original_start,
        original_financial,
        original_catalog,
        directory,
        receipt,
    ):
        assert engine is engines[target_settings] and lease is target
        assert original == descriptor and original_start == SOURCE_STARTED
        assert original_financial == financial and original_catalog == catalog
        assert directory == output and receipt["restored_full_match"] is True
        assert "source-drop-attempt" not in events and "target-drop-attempt" not in events
        events.append("target-worker-started")
        state = {"started_at": NOW.isoformat(), "pid": 999, "exit_confirmed": False}
        receipt["target_worker"] = state
        failure = failures.get("target-run")
        if failure is not None:
            state["exit_confirmed"] = not acceptance.preserved(failure)
            if state["exit_confirmed"]:
                events.append("target-worker-stopped")
            raise failure
        state.update(exit_confirmed=True, operations_verified=oracle_result())
        events.append("target-worker-stopped")

    actual_stage = acceptance.stage

    def stage(directory, receipt, name):
        events.append("stage:" + name)
        actual_stage(directory, receipt, name)

    monkeypatch.setattr(acceptance.tools, "verify_toolchain", verify_tools)
    monkeypatch.setattr(acceptance.tools, "dump_database", dump)
    monkeypatch.setattr(acceptance.tools, "restore_database", restore)
    monkeypatch.setattr(acceptance.worker.common, "check_runtime_window", runtime_window)
    monkeypatch.setattr(acceptance, "prepare_and_run", prepare)
    monkeypatch.setattr(acceptance.catalog, "snapshot", snapshot)
    monkeypatch.setattr(acceptance, "financial", financial_snapshot)
    monkeypatch.setattr(acceptance, "run_target", run_target)
    monkeypatch.setattr(acceptance, "stage", stage)
    return SimpleNamespace(
        output=output,
        events=events,
        failures=failures,
        source=source,
        target=target,
        source_identity=source_identity,
        target_identity=target_identity,
        catalog=catalog,
    )


def run(pipeline):
    receipt = acceptance.run_acceptance(pipeline.output)
    saved = json.loads((pipeline.output / "receipt.json").read_text(encoding="utf-8"))
    assert saved == receipt
    assert "private-sentinel" not in json.dumps(saved)
    acceptance.process.owned_worker.assert_not_called()
    acceptance.worker.run_workers.assert_not_called()
    return receipt


def assert_retained(pipeline, receipt, *roles):
    assert receipt["status"] == "failed"
    assert not receipt.get("actual_natural_financial_rechecks", False)
    for role in roles:
        assert receipt[role]["retained"] is True
        assert receipt[role]["removed"] is False
        assert receipt[role]["cleanup_confirmed"] is False
        assert role + "-retain" in pipeline.events
        assert role + "-drop-attempt" not in pipeline.events


def test_pass_is_recorded_only_after_both_contexts_confirm_cleanup(pipeline):
    receipt = run(pipeline)
    assert receipt["contract"] == "current-worker-report-restore/v2"
    assert receipt["status"] == "passed"
    assert receipt["actual_dump_restore"] is True  # Protocol double, not actual resource evidence.
    assert receipt["restored_worker_started"] is True
    assert receipt["actual_natural_financial_rechecks"] is True
    assert receipt["source_before"] == receipt["source_after"] == pipeline.catalog
    assert receipt["target_worker"]["exit_confirmed"] is True
    for role in ("source", "target"):
        assert receipt[role]["created"] is True
        assert receipt[role]["removed"] is receipt[role]["cleanup_confirmed"] is True
    events = pipeline.events
    ordered = (
        "source-worker-2-stopped",
        "source-no-sessions",
        "dump",
        "target-creation-attempt",
        "target-empty",
        "restore",
        "target-financial",
        "target-worker-started",
        "target-worker-stopped",
        "target-drop-confirmed",
        "stage:source_final_verified",
        "source-drop-confirmed",
    )
    positions = [events.index(event) for event in ordered]
    assert positions == sorted(positions)


@pytest.mark.parametrize("code", sorted(acceptance.tools.PRESERVE_ERRORS))
def test_unknown_restore_tool_outcome_retains_both(pipeline, code):
    pipeline.failures["restore"] = acceptance.tools.ToolRejected(code)
    receipt = run(pipeline)
    assert receipt["primary_failure"]["code"] == code
    assert_retained(pipeline, receipt, "target", "source")
    assert "target-worker-started" not in pipeline.events


def test_unconfirmed_target_worker_exit_retains_both(pipeline):
    pipeline.failures["target-run"] = acceptance.process.WorkerProcessError(
        "CURRENT_WORKER_CLEANUP_UNCONFIRMED"
    )
    receipt = run(pipeline)
    assert receipt["target_worker"]["exit_confirmed"] is False
    assert_retained(pipeline, receipt, "target", "source")


@pytest.mark.parametrize("where", ["restore", "target-run", "source-prepare"])
def test_nested_unknown_bridge_reaches_top_level_only_source_manager(pipeline, where):
    pipeline.failures[where] = ExceptionGroup(
        "private-sentinel",
        [
            ValueError("private-sentinel"),
            ExceptionGroup(
                "inner",
                [acceptance.process.WorkerProcessError("CURRENT_WORKER_CLEANUP_UNCONFIRMED")],
            ),
        ],
    )
    receipt = run(pipeline)
    assert (
        receipt["terminal_failure"]["code"] == "CURRENT_REPORT_RESTORE_NESTED_OUTCOME_UNCONFIRMED"
    )
    assert_retained(
        pipeline, receipt, *(("source",) if where == "source-prepare" else ("target", "source"))
    )


@pytest.mark.parametrize("where", ["restore", "target-run"])
def test_ordinary_body_failure_with_confirmed_stop_cleans_both(pipeline, where):
    pipeline.failures[where] = ValueError("private-sentinel")
    receipt = run(pipeline)
    assert receipt["status"] == "failed"
    for role in ("source", "target"):
        assert receipt[role]["cleanup_confirmed"] is receipt[role]["removed"] is True
        assert role + "-drop-confirmed" in pipeline.events
        assert role + "-retain" not in pipeline.events
    if where == "target-run":
        assert receipt["target_worker"]["exit_confirmed"] is True


@pytest.mark.parametrize("label", ["target", "source"])
def test_final_engine_dispose_false_retains_unconfirmed_owned_state(pipeline, label):
    pipeline.failures[label + "-close"] = True
    receipt = run(pipeline)
    assert (
        receipt["terminal_failure"]["code"] == "CURRENT_REPORT_RESTORE_ENGINE_CLEANUP_UNCONFIRMED"
    )
    assert_retained(pipeline, receipt, "source")
    if label == "target":
        assert receipt["target_worker"]["exit_confirmed"] is True
        assert_retained(pipeline, receipt, "target")
    else:
        assert receipt["target"]["removed"] is True


def test_source_preparation_commit_unknown_preserves_source_before_target_creation(pipeline):
    pipeline.failures["source-prepare"] = acceptance.worker.AcceptanceRejected(
        "CURRENT_SPLIT_PREPARATION_COMMIT_UNCONFIRMED"
    )
    receipt = run(pipeline)
    assert_retained(pipeline, receipt, "source")
    assert receipt["target"]["created"] is False
    assert "target-creation-attempt" not in pipeline.events


@pytest.mark.parametrize("body_failed", [False, True])
def test_target_cleanup_replacement_preserves_source_and_never_claims_drop(pipeline, body_failed):
    if body_failed:
        pipeline.failures["target-run"] = ValueError("private-sentinel")
    pipeline.failures["target-cleanup"] = RuntimeError("private-sentinel")
    receipt = run(pipeline)
    assert (
        receipt["terminal_failure"]["code"] == "CURRENT_REPORT_RESTORE_TARGET_CLEANUP_UNCONFIRMED"
    )
    assert receipt["target"]["cleanup_confirmed"] is None
    assert receipt["target"].get("removed") is not True
    assert "target-drop-confirmed" not in pipeline.events
    assert_retained(pipeline, receipt, "source")
    if body_failed:
        assert receipt["primary_failure"]["type"] == "value_error"
        assert receipt["primary_failure"].get("code") is None


def test_source_cleanup_replacement_never_claims_pass_or_removal(pipeline):
    pipeline.failures["source-cleanup"] = RuntimeError("private-sentinel")
    receipt = run(pipeline)
    assert receipt["status"] == "failed"
    assert receipt["source"]["cleanup_confirmed"] is None
    assert receipt["source"].get("removed") is not True
    assert "source-drop-confirmed" not in pipeline.events
    assert receipt["target"]["removed"] is True


@pytest.mark.parametrize("label", ["source", "target"])
def test_unknown_context_creation_is_never_reported_as_absent_or_clean(pipeline, label):
    pipeline.failures[label + "-setup"] = RuntimeError("private-sentinel")
    receipt = run(pipeline)
    assert receipt["status"] == "failed"
    assert receipt[label]["creation_attempted"] is True
    assert receipt[label]["created"] is None
    assert receipt[label]["cleanup_confirmed"] is None
    assert receipt[label].get("removed") is not True
    assert label + "-drop-confirmed" not in pipeline.events
    if label == "target":
        assert_retained(pipeline, receipt, "source")
    else:
        assert receipt["target"]["created"] is False


@pytest.mark.parametrize("field", ["database", "oid"])
def test_restore_target_must_be_distinct_before_restore(pipeline, field):
    pipeline.target_identity[field] = pipeline.source_identity[field]
    receipt = run(pipeline)
    assert receipt["terminal_failure"]["code"] == "CURRENT_REPORT_RESTORE_IDENTITY_INVALID"
    assert "restore" not in pipeline.events
    assert receipt["source"]["removed"] is receipt["target"]["removed"] is True


@pytest.mark.parametrize("label", ["target-fingerprint", "target-financial", "source-financial"])
def test_inexact_restored_or_original_state_cannot_start_target_worker(pipeline, label):
    pipeline.failures[label] = {"different": True}
    receipt = run(pipeline)
    assert receipt["status"] == "failed"
    assert "target-worker-started" not in pipeline.events
    assert receipt["source"]["removed"] is True
    if label != "source-financial":
        assert receipt["target"]["removed"] is True


@pytest.mark.parametrize("which", ["existing", "outside", "wrong-family"])
def test_invalid_output_preflight_never_creates_resources(pipeline, which):
    output = pipeline.output
    if which == "existing":
        output.mkdir()
    elif which == "outside":
        output = output.parent.parent / output.name
    else:
        output = output.with_name("current-worker-split-20261020T170000Z-" + "f" * 32)
    with pytest.raises(acceptance.AcceptanceRejected, match="NEW_OUTPUT_REQUIRED"):
        acceptance.run_acceptance(output)
    assert pipeline.events == []
    acceptance.process.owned_worker.assert_not_called()


@pytest.mark.parametrize("where", ["toolchain", "runtime-window"])
def test_failed_toolchain_or_rollover_preflight_creates_neither_output_nor_database(
    pipeline, where
):
    pipeline.failures[where] = ValueError("private-sentinel")
    with pytest.raises(ValueError, match="private-sentinel"):
        acceptance.run_acceptance(pipeline.output)
    assert not pipeline.output.exists()
    assert pipeline.events == (
        ["toolchain"] if where == "toolchain" else ["toolchain", "runtime-window"]
    )
    acceptance.process.owned_worker.assert_not_called()


@pytest.mark.parametrize("source_cycle", [0, 1])
@pytest.mark.parametrize(
    "field,target_value",
    [("pid", 999), ("presence_pid", 888), ("health_check_id", "new-health")],
)
def test_restored_worker_rejects_reused_identity_from_either_source_cycle(
    monkeypatch, tmp_path, source_cycle, field, target_value
):
    # Reuse the root's closed target protocol double, not a parent run_target stub.
    from test_current_worker_report_restore_acceptance import target_pipeline

    descriptor, financial, receipt, start, events, _, _ = target_pipeline(monkeypatch, tmp_path)
    receipt["source_workers"]["cycles"][source_cycle][field] = target_value
    with pytest.raises(acceptance.AcceptanceRejected, match="SCAN_INVALID"):
        acceptance.run_target(
            object(),
            SimpleNamespace(settings=object()),
            descriptor,
            start,
            financial,
            acceptance.require_catalog(deepcopy(receipt_catalog())),
            tmp_path,
            receipt,
        )
    assert "child-stop" in events
    assert "delta-audit" not in events
    assert "final_scan" not in receipt["target_worker"]
    assert receipt["primary_failure"]["code"] == "CURRENT_REPORT_RESTORE_SCAN_INVALID"
    acceptance.create_database_engine.assert_not_called()
    acceptance.tools.restore_database.assert_not_called()


def receipt_catalog():
    """Only the schema envelope is relevant to this early identity rejection."""
    return {
        "logical": {},
        "protection_and_sequences": {
            "schema_revision": acceptance.HEAD,
            "table_count": 72,
            "triggers": {"count": 112},
            "sequences": {"count": 13},
        },
    }


def test_stopped_target_snapshots_are_retained_before_delta_oracle_can_reject(
    monkeypatch, tmp_path
):
    from test_current_worker_report_restore_acceptance import operations_value, target_pipeline

    descriptor, financial, receipt, start, events, _, _ = target_pipeline(monkeypatch, tmp_path)
    restored_catalog = receipt_catalog()

    def reject_delta(before, after, **kwargs):
        assert "child-stop" in events
        assert receipt["target_worker"]["exit_confirmed"] is True
        assert receipt["target_before"] == restored_catalog
        assert receipt["target_startup"] == before
        assert receipt["target_after"] == after
        assert receipt["target_after_operations"] == kwargs["after_operations"]
        assert receipt["target_after_financial_hash"] == acceptance.replay.digest(financial)
        captured = datetime.fromisoformat(receipt["target_after_snapshotted_at"])
        assert captured == NOW + timedelta(seconds=900)
        assert datetime.fromisoformat(receipt["target_worker"]["stopped_at"]) <= captured
        persisted = json.loads((tmp_path / "stopped-evidence.json").read_text(encoding="utf-8"))
        assert persisted == {
            "contract": "current-worker-report-restore/v2",
            "status": "not_completed",
            "source_identity": receipt["source_identity"],
            "target_identity": receipt["target_identity"],
            "target_worker_exit_confirmed": True,
            "oracle_inputs": acceptance.replay.encode({"before": before, "after": after, **kwargs}),
            **{
                key: receipt[key]
                for key in (
                    "target_before",
                    "target_startup",
                    "target_after",
                    "target_after_operations",
                    "target_after_financial_hash",
                    "target_after_snapshotted_at",
                )
            },
        }
        assert kwargs["baseline_financial"] is financial
        raise acceptance.checks.ReportRestoreChecksRejected(
            "CURRENT_REPORT_RESTORE_METADATA_CHANGED"
        )

    monkeypatch.setattr(acceptance.checks, "after_run", reject_delta)
    with pytest.raises(acceptance.checks.ReportRestoreChecksRejected):
        acceptance.run_target(
            object(),
            SimpleNamespace(settings=object()),
            descriptor,
            start,
            financial,
            restored_catalog,
            tmp_path,
            receipt,
        )
    assert receipt["target_after"]["protection_and_sequences"]["table_count"] == 72
    assert receipt["target_after_operations"] == operations_value()
    assert receipt["target_after_financial_hash"] == acceptance.replay.digest(financial)
    assert receipt["target_worker"]["exit_confirmed"] is True
    assert "operations_verified" not in receipt["target_worker"]
    assert "restored_worker_stopped_verified" not in {row["stage"] for row in receipt["stages"]}
    assert json.loads((tmp_path / "stopped-evidence.json").read_text())["status"] == "not_completed"
    acceptance.create_database_engine.assert_not_called()
    acceptance.tools.restore_database.assert_not_called()
