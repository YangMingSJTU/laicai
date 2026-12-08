"""Pure acceptance guards and evidence protocols; never launch actual resources."""

import hashlib
import json
import logging
import runpy
import sys
from contextlib import contextmanager
from copy import deepcopy
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import current_worker_alert_acceptance as acceptance
import current_worker_alert_process as worker_process
import process_database_support
import pytest
from sqlalchemy.engine import make_url

from laicai.execution.models import SimulationConfirmationRun, SimulationOpenEvidence
from laicai.platform import database

NOW = datetime(2026, 10, 24, 1, tzinfo=UTC)
PRIVATE = "private-password-not-evidence"
ADMIN = (
    "postgresql+psycopg://laicai:" + PRIVATE + ("@127.0.0.1:15432/laicai_test_worker_alert_admin")
)
FLAGS = {
    acceptance.FLAG,
    "LAICAI_CURRENT_API_MONITOR_ACCEPTANCE",
    "LAICAI_WORKER_ALERT_LIVE_E2E",
    "LAICAI_E2E_DATABASE_ISOLATED",
}
BIRTH = {
    "pid": 1234,
    "created_at_ticks": "133000000000000000",
    "witness": "original_windows_process_handle",
}
EXPECTED_MUTABLE = {
    "simulation_accounts",
    "simulation_facts",
    "simulation_commands",
    "confirmation_runs",
    "confirmation_attempts",
    "simulation_action_evidence",
    "action_jobs",
    "valuation_jobs",
    "account_valuations",
    "comparison_jobs",
    "account_comparisons",
    "decision_windows",
    "procrastinate_jobs",
    "procrastinate_events",
    "procrastinate_workers",
    "platform_metadata",
    "platform_task_source_events",
    "platform_task_source_deliveries",
    "platform_incidents",
    "platform_incident_events",
}


@pytest.fixture(autouse=True)
def no_resources(monkeypatch):
    for key in FLAGS | {acceptance.ADMIN}:
        monkeypatch.delenv(key, raising=False)
    for key in tuple(acceptance.os.environ):
        if key.upper().startswith("PG"):
            monkeypatch.delenv(key)

    def deny(*args, **kwargs):
        raise AssertionError("Pure test attempted a real resource")

    for module, name in (
        (acceptance, "isolated_process_database"),
        (process_database_support, "isolated_process_database"),
        (database, "create_database_engine"),
        (acceptance.api_process, "owned_api"),
        (worker_process, "owned_worker"),
        (worker_process.subprocess, "Popen"),
    ):
        monkeypatch.setattr(module, name, Mock(side_effect=deny))


@pytest.fixture
def opted_in(monkeypatch):
    for key in FLAGS:
        monkeypatch.setenv(key, "1")
    monkeypatch.setenv(acceptance.ADMIN, ADMIN)


def stamp(seconds):
    return (NOW + timedelta(seconds=seconds)).isoformat()


def monitor(cycle=1, state="source_unavailable"):
    outcome = "source_unavailable" if state == "stopped" else state
    source = "unavailable" if outcome == "source_unavailable" else "sampled"
    delivery = "pending" if outcome == "delivery_pending" else "no_pending"
    shift = 0 if cycle == 1 else 64
    return {
        "contract": "platform-incident-monitor/v2",
        "scope": "fixture",
        "authority": "serving_api",
        "observer_context": "a" * 64,
        "history_complete": False,
        "checked_at": stamp(5 + shift),
        "valid_until": stamp(35 + shift),
        "interval_seconds": 60,
        "stale_after_seconds": 180,
        "process_started_at": stamp(0),
        "enabled": True,
        "state": state,
        "attempt": {
            "cycle": cycle,
            "queued_at": stamp(1 + shift),
            "started_at": stamp(2 + shift),
            "finished_at": stamp(4 + shift),
            "outcome": outcome,
        },
        "last_commit": {
            "cycle": cycle,
            "source_checked_at": stamp(3 + shift),
            "confirmed_at": stamp(4 + shift),
            "source_outcome": source,
            "delivery_outcome": delivery,
        },
    }


def fingerprints():
    # Synthetic unrelated stable slots, not an inventory of real table names.
    names = sorted(EXPECTED_MUTABLE) + [f"fixed_{number:02}" for number in range(48)]
    logical = {name: {"count": 0, "sha256": "a" * 64} for name in names}
    logical.update(
        {
            table: {"count": 0, "sha256": hashlib.sha256(b"").hexdigest()}
            for table in (
                "stock_cash_evidence_snapshots",
                "stock_cash_evidence_receipts",
                "stock_share_evidence_snapshots",
                "stock_share_evidence_receipts",
            )
        }
    )
    logical["schema"] = {
        "sha256": "b" * 64,
        "trigger_count": 112,
        "components": {
            name: "c" * 64
            for name in ("columns", "triggers", "sequences", "constraints", "indexes", "functions")
        },
    }
    return {
        "logical": logical,
        "protection_and_sequences": {
            "contract": acceptance.catalog.CONTRACT,
            "schema_revision": acceptance.HEAD,
            "table_count": 72,
            "triggers": {"count": 112, "sha256": "d" * 64, "items": []},
            "sequences": {
                "count": 13,
                "sha256": "e" * 64,
                "items": [{"name": f"sequence_{n:02}"} for n in range(13)],
            },
        },
    }


def sequence_operations(fingerprint):
    states = {
        row["name"]: {"last_value": number + 1, "is_called": number % 2 == 0}
        for number, row in enumerate(fingerprint["protection_and_sequences"]["sequences"]["items"])
    }
    values = [
        (key, (value["last_value"], value["is_called"])) for key, value in sorted(states.items())
    ]
    fingerprint["logical"]["schema"]["components"]["sequences"] = hashlib.sha256(
        json.dumps(values).encode()
    ).hexdigest()
    return {"sequence_runtime": states}


def test_unknown_has_exact_retention_instance_code():
    error = acceptance.OutcomeUnconfirmed()
    assert vars(error)["code"] == acceptance.UNKNOWN
    assert error.code in frozenset({acceptance.UNKNOWN})
    assert str(error) == acceptance.UNKNOWN


@pytest.mark.parametrize("key", sorted(FLAGS))
@pytest.mark.parametrize("value", [None, "", "0", "true", "01"])
def test_all_four_exact_flags_are_required_before_files_or_resources(
    monkeypatch, opted_in, tmp_path, key, value
):
    if value is None:
        monkeypatch.delenv(key)
    else:
        monkeypatch.setenv(key, value)
    with pytest.raises(acceptance.OutcomeUnconfirmed):
        acceptance.run(tmp_path / "must-not-exist")
    assert list(tmp_path.iterdir()) == []
    acceptance.isolated_process_database.assert_not_called()


def test_admin_settings_force_all_seven_gates_off_even_with_ambient_true(monkeypatch, opted_in):
    assert len(acceptance.api_process.SETTING_GATES) == 7
    for name in acceptance.api_process.SETTING_GATES:
        monkeypatch.setenv("LAICAI_" + name.upper(), "1")
    value = acceptance.settings()
    assert value.require_database_url() == ADMIN and value.static_dir is None
    assert all(getattr(value, name) is False for name in acceptance.api_process.SETTING_GATES)
    assert PRIVATE not in repr(value)


@pytest.mark.parametrize("key", ["PGHOST", "pgoptions", "PGPASSWORD", "PGSERVICEFILE"])
def test_pg_overrides_never_become_an_admin_fallback(monkeypatch, opted_in, key):
    monkeypatch.setenv(key, PRIVATE)
    with pytest.raises(acceptance.OutcomeUnconfirmed) as caught:
        acceptance.settings()
    assert PRIVATE not in str(caught.value)


@pytest.mark.parametrize(
    "change",
    [
        {"drivername": "postgresql"},
        {"host": "localhost"},
        {"host": "192.0.2.1"},
        {"port": 5432},
        {"username": "postgres"},
        {"password": ""},
        {"database": "laicai_local_20261020"},
        {"database": "laicai_test_other_admin"},
        {"query": {"options": "-c search_path=foreign"}},
        {"query": {"service": "foreign"}},
    ],
)
def test_closed_admin_endpoint_has_no_implicit_target(monkeypatch, opted_in, change):
    value = make_url(ADMIN).set(**change).render_as_string(hide_password=False)
    monkeypatch.setenv(acceptance.ADMIN, value)
    with pytest.raises(acceptance.OutcomeUnconfirmed) as caught:
        acceptance.settings()
    assert PRIVATE not in str(caught.value)


def test_api_original_body_returns_after_confirmed_normal_cleanup(monkeypatch):
    primary = KeyboardInterrupt()

    @contextmanager
    def owned(*args, **kwargs):
        try:
            yield "real-child-double"
        except BaseException:
            raise acceptance.api_process.ApiProcessError(
                "CURRENT_API_MONITOR_BODY_FAILED"
            ) from None

    monkeypatch.setattr(acceptance.api_process, "owned_api", owned)
    with pytest.raises(KeyboardInterrupt) as caught:
        with acceptance.held_api(None, None) as child:
            assert child == "real-child-double"
            raise primary
    assert caught.value is primary


@pytest.mark.parametrize(
    "code", ["CURRENT_API_MONITOR_EXIT_UNCONFIRMED", "CURRENT_API_MONITOR_GRACEFUL_UNCONFIRMED"]
)
def test_api_body_and_cleanup_unknown_preserve_original_group_order(monkeypatch, code):
    primary = KeyboardInterrupt()
    cleanup = acceptance.api_process.ApiProcessError(code)

    @contextmanager
    def owned(*args, **kwargs):
        try:
            yield "child"
        finally:
            raise cleanup

    monkeypatch.setattr(acceptance.api_process, "owned_api", owned)
    with pytest.raises(BaseExceptionGroup) as caught:
        with acceptance.held_api(None, None):
            raise primary
    assert caught.value.exceptions == (primary, cleanup)


def test_api_cleanup_unknown_without_body_remains_original(monkeypatch):
    cleanup = acceptance.api_process.ApiProcessError("CURRENT_API_MONITOR_EXIT_UNCONFIRMED")

    @contextmanager
    def owned(*args, **kwargs):
        yield "child"
        raise cleanup

    monkeypatch.setattr(acceptance.api_process, "owned_api", owned)
    with pytest.raises(acceptance.api_process.ApiProcessError) as caught:
        with acceptance.held_api(None, None):
            pass
    assert caught.value is cleanup


def test_worker_birth_is_saved_before_body_and_not_late_success_only(tmp_path, monkeypatch):
    child = SimpleNamespace(birth=deepcopy(BIRTH))
    receipt, configuration, base_path, spec = {}, object(), object(), {"fixed": "target"}

    @contextmanager
    def owned(settings, path, **kwargs):
        assert settings is configuration and path is base_path
        assert kwargs == {"output_dir": tmp_path / "worker", "fault": spec, "timeout": 280}
        yield child

    monkeypatch.setattr(worker_process, "owned_worker", owned)
    with acceptance.held_worker(
        configuration, base_path, output=tmp_path, spec=spec, receipt=receipt
    ) as current:
        assert current is child and receipt["worker_native_start"] == BIRTH
    child.birth["pid"] = 42
    assert receipt["worker_native_start"] == BIRTH


@pytest.mark.parametrize("confirmed", [True, False, None, 1, "true"])
def test_worker_closed_failure_retains_original_and_exact_native_metadata(
    tmp_path, monkeypatch, confirmed
):
    error = worker_process.WorkerProcessError("CURRENT_ALERT_WORKER_TIMEOUT_UNCONFIRMED")
    error.child_exit_confirmed, error.process_identity = confirmed, deepcopy(BIRTH)
    error.native_output = {"stderr": {"bytes": 100, "sha256": "a" * 64, "capture_complete": False}}
    receipt = {}

    @contextmanager
    def owned(*args, **kwargs):
        raise error
        yield  # pragma: no cover - model an error before the context yields.

    monkeypatch.setattr(worker_process, "owned_worker", owned)
    with pytest.raises(worker_process.WorkerProcessError) as caught:
        with acceptance.held_worker(None, None, output=tmp_path, spec={}, receipt=receipt):
            pytest.fail("No body")
    assert caught.value is error
    saved = receipt["worker_failures"][0]
    assert saved["code"] == error.code and saved["retain_required"] is True
    assert saved["child_exit_confirmed"] is (confirmed if type(confirmed) is bool else None)
    assert saved["process_identity"] == BIRTH
    assert saved["native_output"] == error.native_output
    error.native_output["stderr"]["bytes"] = 0
    assert saved["native_output"]["stderr"]["bytes"] == 100


def test_worker_group_keeps_original_interruption_and_nested_unknown(tmp_path, monkeypatch):
    primary = KeyboardInterrupt()
    cleanup = worker_process.WorkerProcessError()
    cleanup.process_identity = deepcopy(BIRTH)
    group = BaseExceptionGroup("closed", [primary, BaseExceptionGroup("nested", [cleanup])])
    receipt = {}

    @contextmanager
    def owned(*args, **kwargs):
        raise group
        yield  # pragma: no cover

    monkeypatch.setattr(worker_process, "owned_worker", owned)
    with pytest.raises(BaseExceptionGroup) as caught:
        with acceptance.held_worker(None, None, output=tmp_path, spec={}, receipt=receipt):
            pytest.fail("No body")
    assert caught.value is group and group.exceptions[0] is primary
    assert receipt["worker_failures"][0]["process_identity"] == BIRTH


@pytest.mark.parametrize(
    "identity",
    [
        None,
        {},
        {**BIRTH, "pid": True},
        {**BIRTH, "witness": "pid_lookup"},
        {**BIRTH, "created_at_ticks": "0"},
    ],
)
def test_worker_bad_birth_is_not_recorded_as_native_proof(tmp_path, monkeypatch, identity):
    error = worker_process.WorkerProcessError()
    error.process_identity = identity
    receipt = {}

    @contextmanager
    def owned(*args, **kwargs):
        raise error
        yield  # pragma: no cover

    monkeypatch.setattr(worker_process, "owned_worker", owned)
    with pytest.raises(worker_process.WorkerProcessError):
        with acceptance.held_worker(None, None, output=tmp_path, spec={}, receipt=receipt):
            pytest.fail("No body")
    assert "process_identity" not in receipt["worker_failures"][0]


def test_stable_allows_only_original_twenty_mutable_tables_and_runtime_sequences():
    assert acceptance.MUTABLE_TABLES == EXPECTED_MUTABLE and len(EXPECTED_MUTABLE) == 20
    before = fingerprints()
    after = deepcopy(before)
    for table in EXPECTED_MUTABLE:
        after["logical"][table] = {"count": 5, "sha256": "9" * 64}
    after["logical"]["schema"]["sha256"] = "9" * 64
    after["logical"]["schema"]["components"]["sequences"] = "9" * 64
    assert acceptance._stable(before, after) == sorted(
        [f"fixed_{number:02}" for number in range(48)]
        + [
            "stock_cash_evidence_snapshots",
            "stock_cash_evidence_receipts",
            "stock_share_evidence_snapshots",
            "stock_share_evidence_receipts",
        ]
    )


@pytest.mark.parametrize("missing", [("fixed_00",), ("fixed_00", "fixed_01")])
def test_current_catalog_requires_72_real_tables_without_counting_schema(missing):
    before = fingerprints()
    assert len(before["logical"].keys() - {"schema"}) == 72
    for table in missing:
        before["logical"].pop(table)
    # Matching catalogs and an unchanged declared count cannot replace real tables.
    with pytest.raises(acceptance.OutcomeUnconfirmed):
        acceptance._stable(before, deepcopy(before))


@pytest.mark.parametrize(
    "table", ["stock_share_evidence_snapshots", "stock_share_evidence_receipts"]
)
def test_stock_share_evidence_stays_empty_even_when_both_catalogs_match(table):
    before = fingerprints()
    assert before["logical"][table] == {"count": 0, "sha256": hashlib.sha256(b"").hexdigest()}
    before["logical"][table] = {"count": 1, "sha256": "1" * 64}
    with pytest.raises(acceptance.OutcomeUnconfirmed):
        acceptance._stable(before, deepcopy(before))


@pytest.mark.parametrize(
    "component", ["columns", "triggers", "constraints", "indexes", "functions"]
)
def test_schema_changes_are_not_hidden_by_runtime_sequence_exception(component):
    before = fingerprints()
    after = deepcopy(before)
    after["logical"]["schema"]["components"][component] = "9" * 64
    with pytest.raises(acceptance.OutcomeUnconfirmed):
        acceptance._stable(before, after)


@pytest.mark.parametrize(
    "change",
    [
        "stable_table",
        "missing_table",
        "new_table",
        "revision",
        "table_count",
        "trigger_count",
        "sequence_count",
        "protection",
        "schema_trigger_count",
        "schema_component",
    ],
)
def test_whole_catalog_shape_and_protections_remain_fixed(change):
    before = fingerprints()
    after = deepcopy(before)
    if change == "stable_table":
        after["logical"]["fixed_00"]["count"] = 1
    elif change == "missing_table":
        before["logical"].pop("fixed_00")
        after["logical"].pop("fixed_00")
    elif change == "new_table":
        after["logical"]["foreign"] = {}
    elif change == "revision":
        before["protection_and_sequences"]["schema_revision"] = "0043_security_audit"
        after = deepcopy(before)
    elif change == "table_count":
        before["protection_and_sequences"]["table_count"] = 66
        after = deepcopy(before)
    elif change in ("trigger_count", "sequence_count"):
        family = "triggers" if change == "trigger_count" else "sequences"
        before["protection_and_sequences"][family]["count"] -= 1
        after = deepcopy(before)
    elif change == "protection":
        after["protection_and_sequences"]["triggers"]["sha256"] = "9" * 64
    elif change == "schema_trigger_count":
        after["logical"]["schema"]["trigger_count"] = 101
    elif change == "schema_component":
        after["logical"]["schema"]["components"]["foreign"] = "9" * 64
    with pytest.raises(acceptance.OutcomeUnconfirmed):
        acceptance._stable(before, after)


def test_sequences_links_actual_runtime_values_and_names_to_original_hash():
    fingerprint = fingerprints()
    operations = sequence_operations(fingerprint)
    assert acceptance.sequences(operations, fingerprint) is None
    operations["sequence_runtime"] = dict(reversed(list(operations["sequence_runtime"].items())))
    assert acceptance.sequences(operations, fingerprint) is None


@pytest.mark.parametrize(
    "change",
    [
        "value",
        "called",
        "bool_value",
        "int_called",
        "missing",
        "renamed",
        "extra_field",
        "bad_hash",
    ],
)
def test_sequences_reject_wrong_values_types_names_or_hash(change):
    fingerprint = fingerprints()
    operations = sequence_operations(fingerprint)
    row = operations["sequence_runtime"]["sequence_00"]
    if change == "value":
        row["last_value"] += 1
    elif change == "called":
        row["is_called"] = not row["is_called"]
    elif change == "bool_value":
        row["last_value"] = True
    elif change == "int_called":
        row["is_called"] = 1
    elif change == "missing":
        operations["sequence_runtime"].pop("sequence_00")
    elif change == "renamed":
        operations["sequence_runtime"]["foreign"] = operations["sequence_runtime"].pop(
            "sequence_00"
        )
    elif change == "extra_field":
        row["foreign"] = True
    else:
        fingerprint["logical"]["schema"]["components"]["sequences"] = "0" * 64
    with pytest.raises(acceptance.OutcomeUnconfirmed):
        acceptance.sequences(operations, fingerprint)


def api_proof():
    manifest = {
        "api_id": "b51d7cc5-7ad0-4e4d-baca-4a32c1669020",
        "identity": {"database": "laicai_test_process_" + "a" * 32, "oid": 20000},
        "startup_catalog": {"b": 2, "a": 1},
        "static_catalog": {"index.html": "b" * 64, "assets/a.js": "a" * 64},
    }
    digest = "c" * 64
    return (
        manifest,
        digest,
        {
            "contract": acceptance.api_process.CONTRACT,
            "api_id": manifest["api_id"],
            "manifest_sha256": digest,
            "database": manifest["identity"]["database"],
            "oid": 20000,
            "startup_catalog_sha256": hashlib.sha256(
                acceptance.api_process.json_bytes(manifest["startup_catalog"])
            ).hexdigest(),
            "static_catalog_sha256": hashlib.sha256(
                acceptance.api_process.json_bytes(manifest["static_catalog"])
            ).hexdigest(),
        },
    )


def test_api_diagnostic_is_exact_but_not_json_key_order_dependent():
    manifest, digest, body = api_proof()
    assert acceptance.diagnostic(dict(reversed(list(body.items()))), manifest, digest) is None
    manifest["startup_catalog"] = dict(reversed(list(manifest["startup_catalog"].items())))
    assert acceptance.diagnostic(body, manifest, digest) is None


@pytest.mark.parametrize(
    "key",
    [
        "contract",
        "api_id",
        "manifest_sha256",
        "database",
        "oid",
        "startup_catalog_sha256",
        "static_catalog_sha256",
        "foreign",
    ],
)
def test_api_diagnostic_cannot_borrow_another_identity_or_extra_fields(key):
    manifest, digest, body = api_proof()
    body[key] = "foreign"
    with pytest.raises(acceptance.OutcomeUnconfirmed):
        acceptance.diagnostic(body, manifest, digest)


def test_recovery_publication_renames_only_complete_fsynced_new_bytes(tmp_path, monkeypatch):
    original_rename = Path.rename
    observed = []

    def rename(source, target):
        assert source.name == "service-recovery.tmp" and source.is_file() and not target.exists()
        value = acceptance.api_process.strict_json(source.read_bytes())
        assert value == {
            "contract": "worker-alert-service-recovery/v1",
            "run_id": "fixed",
            "incident": {"id": "real-row"},
            "timeline": {"items": []},
        }
        observed.append(True)
        return original_rename(source, target)

    fsync = Mock()
    monkeypatch.setattr(Path, "rename", rename)
    monkeypatch.setattr(acceptance.os, "fsync", fsync)
    acceptance.publish_recovery(tmp_path, {"run_id": "fixed"}, {"id": "real-row"}, {"items": []})
    assert observed == [True] and fsync.call_count == 1
    assert (tmp_path / "service-recovery.json").is_file()
    assert not (tmp_path / "service-recovery.tmp").exists()


@pytest.mark.parametrize("existing", ["service-recovery.json", "service-recovery.tmp"])
def test_recovery_duplicate_or_unconfirmed_pending_is_never_overwritten(tmp_path, existing):
    path = tmp_path / existing
    path.write_bytes(b"retained-original")
    with pytest.raises(acceptance.OutcomeUnconfirmed):
        acceptance.publish_recovery(tmp_path, {"run_id": "fixed"}, {}, {})
    assert path.read_bytes() == b"retained-original"
    assert list(tmp_path.iterdir()) == [path]


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_nonfinite_recovery_has_no_file_side_effect(tmp_path, value):
    with pytest.raises(ValueError):
        acceptance.publish_recovery(tmp_path, {"run_id": "fixed"}, {"bad": value}, {})
    assert list(tmp_path.iterdir()) == []


def test_recovery_rename_unknown_retains_full_pending_without_public_file(tmp_path, monkeypatch):
    original = OSError(PRIVATE)
    monkeypatch.setattr(Path, "rename", Mock(side_effect=original))
    with pytest.raises(OSError) as caught:
        acceptance.publish_recovery(tmp_path, {"run_id": "fixed"}, {}, {})
    assert caught.value is original and not (tmp_path / "service-recovery.json").exists()
    assert (
        acceptance.api_process.strict_json((tmp_path / "service-recovery.tmp").read_bytes())[
            "run_id"
        ]
        == "fixed"
    )


@pytest.mark.parametrize("state", ["recorded", "source_unavailable", "delivery_pending"])
def test_first_cycle_accepts_truthful_existing_prepared_source_state(state):
    body = monitor(state=state)
    assert acceptance.first_monitor(body, started_at=stamp(-1)) == (
        acceptance.IncidentMonitorStatus.model_validate(body).model_dump(mode="json")
    )
    assert body["last_commit"]["delivery_outcome"] == (
        "pending" if state == "delivery_pending" else "no_pending"
    )


def test_first_cycle_pending_process_does_not_invent_commit():
    body = monitor()
    body.update(attempt=None, last_commit=None, state="starting")
    assert acceptance.first_monitor(body, started_at=stamp(-1)) is None


@pytest.mark.parametrize("change", ["cycle2", "wrong_scope", "disabled", "late_anchor", "stopped"])
def test_first_cycle_never_adopts_another_cycle_or_false_start(change):
    body, anchor = monitor(), stamp(-1)
    if change == "cycle2":
        body = monitor(cycle=2)
    elif change == "wrong_scope":
        body["scope"] = "real"
    elif change == "disabled":
        body["enabled"] = False
    elif change == "late_anchor":
        anchor = stamp(1)
    else:
        body = monitor(state="stopped")
    with pytest.raises((acceptance.OutcomeUnconfirmed, ValueError)):
        acceptance.first_monitor(body, started_at=anchor)


@pytest.mark.parametrize("raw", [b'{"a":1,"a":2}', b'{"a":NaN}', b'{"a":Infinity}', b"\xff"])
def test_document_strict_json_rejects_ambiguous_saved_evidence(tmp_path, raw):
    path = tmp_path / "proof.json"
    path.write_bytes(raw)
    with pytest.raises(ValueError):
        acceptance.document(tmp_path, path.name)


@pytest.mark.parametrize("name", ["../proof.json", "", "/proof.json", "proof/json", "A.json"])
def test_document_name_cannot_escape_closed_artifact_scope(tmp_path, name):
    with pytest.raises(acceptance.OutcomeUnconfirmed):
        acceptance.document(tmp_path, name)


def test_default_live_module_is_skipped_and_import_never_starts_resource(monkeypatch):
    handlers, hook = list(logging.getLogger().handlers), sys.excepthook
    module = runpy.run_path(
        str(Path(__file__).with_name("test_current_worker_alert_pg.py")),
        run_name="pure_default_live_marker",
    )
    markers = module["pytestmark"]
    assert any(mark.name == "integration" for mark in markers)
    assert any(mark.name == "skipif" and mark.args == (True,) for mark in markers)
    loaded = runpy.run_module("current_worker_alert_acceptance", run_name="pure_import")
    assert loaded["CONTRACT"] == acceptance.CONTRACT
    assert logging.getLogger().handlers == handlers and sys.excepthook is hook
    acceptance.isolated_process_database.assert_not_called()
    acceptance.api_process.owned_api.assert_not_called()
    worker_process.owned_worker.assert_not_called()


def test_failure_diagnostic_has_only_closed_location_and_category():
    original = ValueError(PRIVATE)
    try:
        raise original
    except ValueError as caught:
        value = acceptance.failure_diagnostic(caught, "private_control")
    assert set(value) == {"stage", "category", "local_frames"}
    assert value["category"] == "validation" and value["stage"] == "private_control"
    assert value["local_frames"] and all(
        set(row) == {"file", "line"} for row in value["local_frames"]
    )
    assert PRIVATE not in json.dumps(value)


def test_group_diagnostic_preserves_primary_financial_and_stop_unknown_children_in_order():
    try:
        {}["snapshot_id"]
    except KeyError as error:
        primary = error
    try:
        raise worker_process.WorkerProcessError()
    except worker_process.WorkerProcessError as error:
        cleanup = error
    grouped = BaseExceptionGroup(PRIVATE, [primary, cleanup])
    value = acceptance.failure_diagnostic(grouped, "normal_monitor_recovery_verified")
    assert value["children"] == [
        acceptance.failure_diagnostic(primary, "normal_monitor_recovery_verified"),
        acceptance.failure_diagnostic(cleanup, "normal_monitor_recovery_verified"),
    ]
    assert len(value["children"]) == 2
    assert all(item["local_frames"] for item in value["children"])
    assert value["children"][0]["local_frames"] != value["children"][1]["local_frames"]
    assert PRIVATE not in json.dumps(value) and "snapshot_id" not in json.dumps(value)


def test_group_diagnostic_has_original_three_level_depth_cap():
    error = ValueError(PRIVATE)
    for _ in range(6):
        error = BaseExceptionGroup(PRIVATE, [error])
    value = acceptance.failure_diagnostic(error, "private_control")
    for _ in range(3):
        assert len(value["children"]) == 1
        value = value["children"][0]
    assert set(value) == {"stage", "category", "local_frames"}
    assert PRIVATE not in json.dumps(value)


def test_group_diagnostic_has_four_child_width_cap_and_keeps_closed_categories():
    errors = [
        ValueError(PRIVATE),
        OSError(PRIVATE),
        TypeError(PRIVATE),
        acceptance.OutcomeUnconfirmed(),
        RuntimeError(PRIVATE),
        KeyError(PRIVATE),
    ]
    value = acceptance.failure_diagnostic(BaseExceptionGroup(PRIVATE, errors), "private_control")
    assert [item["category"] for item in value["children"]] == [
        "validation",
        "io",
        "shape",
        "unconfirmed",
    ]
    assert all(set(item) == {"stage", "category", "local_frames"} for item in value["children"])
    assert PRIVATE not in json.dumps(value)


def test_custom_exception_name_args_code_and_renderers_never_enter_diagnostic():
    def forbidden(*args):
        pytest.fail("An arbitrary exception was rendered")

    secret_type = type(PRIVATE, (Exception,), {"__str__": forbidden, "__repr__": forbidden})
    original = secret_type(PRIVATE)
    original.code, original.payload = PRIVATE, {"body": PRIVATE}
    value = acceptance.failure_diagnostic(
        BaseExceptionGroup(PRIVATE, [original]), "private_control"
    )
    assert value["children"][0] == {
        "stage": "private_control",
        "category": "other",
        "local_frames": [],
    }
    assert PRIVATE not in json.dumps(value)


def test_group_diagnostic_keeps_only_bounded_local_file_line_frames():
    def nested(depth):
        if depth:
            return nested(depth - 1)
        exec(
            compile(
                "raise ValueError('private-password-not-evidence')",
                "C:/outside-private-password-not-evidence.py",
                "exec",
            )
        )

    try:
        nested(20)
    except ValueError as error:
        value = acceptance.failure_diagnostic(
            BaseExceptionGroup(PRIVATE, [error]), "private_control"
        )
    frames = value["children"][0]["local_frames"]
    assert len(frames) == 12
    assert all(set(row) == {"file", "line"} and type(row["line"]) is int for row in frames)
    assert all(
        row["file"] == "backend/tests/test_current_worker_alert_acceptance.py" for row in frames
    )
    assert PRIVATE not in json.dumps(value)


def retain_worker_failure(tmp_path, monkeypatch, native_output):
    error = worker_process.WorkerProcessError()
    error.native_output = native_output
    receipt = {}

    @contextmanager
    def owned(*args, **kwargs):
        raise error
        yield  # pragma: no cover

    monkeypatch.setattr(worker_process, "owned_worker", owned)
    with pytest.raises(worker_process.WorkerProcessError) as caught:
        with acceptance.held_worker(None, None, output=tmp_path, spec={}, receipt=receipt):
            pytest.fail("No body")
    assert caught.value is error
    return receipt["worker_failures"][0]


@pytest.mark.parametrize("size", [0, 1, 16 * 1024 * 1024])
@pytest.mark.parametrize("complete", [False, True])
def test_worker_prefix_copy_has_closed_exact_bounds(tmp_path, monkeypatch, size, complete):
    native_output = {
        "stdout": {"bytes": 0, "sha256": hashlib.sha256(b"").hexdigest(), "capture_complete": True},
        "stderr": {"bytes": size, "sha256": "a" * 64, "capture_complete": complete},
    }
    value = retain_worker_failure(tmp_path, monkeypatch, native_output)
    assert value["native_output"] == native_output and value["retain_required"]
    assert set(value["native_output"]) == {"stdout", "stderr"}
    native_output["stderr"]["capture_complete"] = not complete
    assert value["native_output"]["stderr"]["capture_complete"] is complete


@pytest.mark.parametrize(
    "change",
    [
        {"bytes": True},
        {"bytes": -1},
        {"bytes": 16 * 1024 * 1024 + 1},
        {"bytes": "1"},
        {"sha256": "A" * 64},
        {"sha256": "a" * 63},
        {"sha256": PRIVATE},
        {"capture_complete": 1},
        {"capture_complete": None},
        {"body": PRIVATE},
    ],
)
def test_worker_bad_output_metadata_is_not_saved_as_prefix_proof(tmp_path, monkeypatch, change):
    value = {"bytes": 1, "sha256": "a" * 64, "capture_complete": False, **change}
    saved = retain_worker_failure(tmp_path, monkeypatch, {"stderr": value})
    assert "native_output" not in saved and saved["retain_required"]
    assert PRIVATE not in json.dumps(saved)


@pytest.mark.parametrize(
    "value", [None, [], {"stderr": None}, {"body": PRIVATE}, {"stdout": {"bytes": 1}}]
)
def test_worker_nonclosed_stream_shape_is_discarded_without_replacing_original(
    tmp_path, monkeypatch, value
):
    saved = retain_worker_failure(tmp_path, monkeypatch, value)
    assert "native_output" not in saved and PRIVATE not in json.dumps(saved)


def prefix_documents():
    initial, final, descriptor = {}, {"financial": {}}, {"chain": {"prepared_accounts": {}}}
    for role in acceptance.partial.ROLES:

        def digest(name, role=role):
            return hashlib.sha256((role + ":" + name).encode()).hexdigest()

        prepared = {"revision": 3, "state_hash": digest("prepared-state")}
        descriptor["chain"]["prepared_accounts"][role] = deepcopy(prepared)
        facts = [
            {
                "id": digest(f"fact-{number}"),
                "sequence": number,
                "payload": {"immutable": f"original-{number}"},
            }
            for number in range(1, 4)
        ]
        commands = [
            {"key": f"{role}:original-{number}", "response": {"original": number}}
            for number in range(1, 4)
        ]
        receipt = {
            "id": digest("original-corporate-receipt"),
            "payload": {"terms": "original-sealed"},
            "recorded_at": stamp(-1),
        }
        initial[role] = {
            "account": {"id": role, **prepared},
            "facts": facts,
            "commands": commands,
            "fact_receipts": [receipt],
        }
        final["financial"][role] = {
            "account": {"id": role, "revision": 8, "state_hash": digest("final-state")},
            "facts": deepcopy(facts)
            + [
                {
                    "id": digest(f"fact-{number}"),
                    "sequence": number,
                    "payload": {"immutable": f"appended-{number}"},
                }
                for number in range(4, 9)
            ],
            "commands": deepcopy(commands)
            + [{"key": f"{role}:confirmation-attempt2", "response": {"new": True}}],
            "fact_receipts": [
                deepcopy(receipt),
                {"id": digest("new-corporate-receipt"), "payload": {"terms": "same-original"}},
            ],
        }
    return initial, final, descriptor


def test_financial_prefix_preserves_every_original_row_while_allowing_new_rows():
    initial, final, descriptor = prefix_documents()
    assert acceptance.financial_prefix(initial, final, descriptor) is None
    for role in acceptance.partial.ROLES:
        final["financial"][role]["commands"].reverse()
        final["financial"][role]["fact_receipts"].reverse()
    assert acceptance.financial_prefix(initial, final, descriptor) is None


@pytest.mark.parametrize("role", ["strategy", "benchmark"])
@pytest.mark.parametrize(
    "family,key", [("facts", "payload"), ("commands", "response"), ("fact_receipts", "payload")]
)
def test_financial_original_rows_cannot_be_changed(role, family, key):
    initial, final, descriptor = prefix_documents()
    final["financial"][role][family][0][key] = {"changed": True}
    with pytest.raises(acceptance.OutcomeUnconfirmed):
        acceptance.financial_prefix(initial, final, descriptor)


@pytest.mark.parametrize("role", ["strategy", "benchmark"])
@pytest.mark.parametrize("family", ["facts", "commands", "fact_receipts"])
def test_financial_original_rows_cannot_be_missing(role, family):
    initial, final, descriptor = prefix_documents()
    final["financial"][role][family].pop(0)
    with pytest.raises(acceptance.OutcomeUnconfirmed):
        acceptance.financial_prefix(initial, final, descriptor)


@pytest.mark.parametrize("family", ["commands", "fact_receipts"])
def test_financial_final_map_keys_cannot_be_duplicated(family):
    initial, final, descriptor = prefix_documents()
    final["financial"]["strategy"][family].append(
        deepcopy(final["financial"]["strategy"][family][0])
    )
    with pytest.raises(acceptance.OutcomeUnconfirmed):
        acceptance.financial_prefix(initial, final, descriptor)


@pytest.mark.parametrize(
    "change",
    [
        "initial_revision",
        "initial_hash",
        "final_regression",
        "final_no_progress",
        "old_fact_reorder",
        "old_sequence",
    ],
)
def test_financial_head_and_original_fact_order_are_fixed(change):
    initial, final, descriptor = prefix_documents()
    before, after = initial["strategy"], final["financial"]["strategy"]
    if change == "initial_revision":
        before["account"]["revision"] = 2
    elif change == "initial_hash":
        before["account"]["state_hash"] = "0" * 64
    elif change == "final_regression":
        after["account"]["revision"] = 2
    elif change == "final_no_progress":
        after["account"]["revision"] = 3
    elif change == "old_fact_reorder":
        after["facts"][0], after["facts"][1] = after["facts"][1], after["facts"][0]
    else:
        after["facts"][0]["sequence"] = 0
    with pytest.raises(acceptance.OutcomeUnconfirmed):
        acceptance.financial_prefix(initial, final, descriptor)


@pytest.mark.parametrize("side", ["initial", "final"])
@pytest.mark.parametrize("family", ["commands", "fact_receipts"])
def test_financial_both_original_and_final_map_keys_are_unique(side, family):
    initial, final, descriptor = prefix_documents()
    value = initial["strategy"] if side == "initial" else final["financial"]["strategy"]
    value[family].append(deepcopy(value[family][0]))
    with pytest.raises(acceptance.OutcomeUnconfirmed):
        acceptance.financial_prefix(initial, final, descriptor)


@pytest.mark.parametrize(
    "change",
    [
        "missing_new_facts",
        "duplicate_fact_id",
        "sequence_regression",
        "sequence_gap",
        "sequence_bool",
        "initial_duplicate_fact_id",
    ],
)
def test_financial_fact_count_unique_identity_and_dense_sequence_bind_claimed_heads(change):
    initial, final, descriptor = prefix_documents()
    before, after = initial["strategy"], final["financial"]["strategy"]
    if change == "missing_new_facts":
        after["facts"] = deepcopy(before["facts"])
    elif change == "duplicate_fact_id":
        after["facts"][-1]["id"] = after["facts"][0]["id"]
    elif change == "sequence_regression":
        after["facts"][-1]["sequence"] = 1
    elif change == "sequence_gap":
        after["facts"][-1]["sequence"] = 9
    elif change == "sequence_bool":
        after["facts"][-1]["sequence"] = True
    else:
        before["facts"][1]["id"] = before["facts"][0]["id"]
        after["facts"][1]["id"] = after["facts"][0]["id"]
    with pytest.raises(acceptance.OutcomeUnconfirmed):
        acceptance.financial_prefix(initial, final, descriptor)


@pytest.mark.parametrize(
    "offset",
    [
        timedelta(hours=8),
        timedelta(hours=-4),
        timedelta(0),
        timedelta(hours=5, minutes=30, seconds=17, microseconds=250000),
    ],
    ids=["plus08", "minus04", "utc", "fractional-second-offset"],
)
def test_fault_spec_serializes_actual_orm_instants_to_canonical_utc(offset, monkeypatch):
    """Read timezone-bearing ORM values, never rewrite the original receipts."""
    opens_at, due_at = NOW - timedelta(seconds=3), NOW - timedelta(seconds=1)
    account_id, run_id = (
        "b51d7cc5-7ad0-4e4d-baca-4a32c1669020",
        "a51d7cc5-7ad0-4e4d-baca-4a32c1669020",
    )
    run = SimulationConfirmationRun(
        id=run_id,
        account_id=account_id,
        order_id="a" * 64,
        submit_fact_id="b" * 64,
        due_at=due_at.astimezone(timezone(offset)),
        status="waiting",
        attempt=0,
    )
    receipt = SimulationOpenEvidence(
        id="c" * 64,
        instrument_id="TEST:TIMEZONE-BOUNDARY",
        input_hash="d" * 64,
        opens_at=opens_at.astimezone(timezone(offset)),
    )
    original_open, original_due = receipt.opens_at, run.due_at
    descriptor = {
        "chain": {
            "strategy_account_id": account_id,
            "strategy_order_id": run.order_id,
            "evidence_id": receipt.id,
            "instrument_id": receipt.instrument_id,
            "synthetic_times": {
                "opens_at": acceptance.replay.encode(opens_at),
                "execution_close": acceptance.replay.encode(due_at),
            },
        }
    }
    engine = object()

    class SimpleSession:
        def scalars(self, statement):
            assert statement.column_descriptions[0]["entity"] is SimulationConfirmationRun
            return SimpleNamespace(one=lambda: run)

        def get(self, model, identity):
            assert model is SimulationOpenEvidence and identity == receipt.id
            return receipt

    @contextmanager
    def scope(value):
        assert value is engine
        yield SimpleSession()

    monkeypatch.setattr(acceptance, "read_session", scope)
    value = acceptance.fault_spec(engine, descriptor)
    assert value["opens_at"] == acceptance.replay.encode(opens_at)
    assert value["due_at"] == acceptance.replay.encode(due_at)
    assert worker_process.control.fault_spec(value, descriptor) == value
    assert worker_process.base._clock(value["opens_at"]) == original_open
    assert worker_process.base._clock(value["due_at"]) == original_due
    assert receipt.opens_at is original_open and run.due_at is original_due
