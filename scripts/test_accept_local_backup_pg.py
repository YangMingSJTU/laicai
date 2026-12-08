"""Pure parser/opt-in tests; no native tool, PostgreSQL or subprocess."""

import hashlib
import importlib.util
import json
from copy import deepcopy
from xml.etree import ElementTree

import accept_local_backup_pg as runner
import pytest
from pydantic import ValidationError


def _write(path, value):
    path.write_text(json.dumps(value, sort_keys=True), encoding="utf-8")


def _descriptor(target=False):
    return {
        "database": ("laicai_test_restore_" if target else "laicai_test_process_")
        + ("b" if target else "a") * 32,
        "oid": 20000 if target else 16384,
        "owner": 10,
        "marker": ("laicai-local-backup-restore:" if target else "laicai-process-smoke-owner:")
        + "c" * 32,
        "schema_revision": "0046_forward_simulation",
        "table_count": 69,
        "protection_count": 106,
        "sequence_count": 13,
    }


@pytest.fixture
def evidence(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "ARTIFACTS", tmp_path)
    directory = tmp_path / ("local-backup-pg-" + "a" * 32)
    directory.mkdir()
    resources = {"source": _descriptor(), "target": _descriptor(True)}
    _write(directory / "resource.json", resources)
    for key, value in resources.items():
        _write(
            directory / (key + "-cleanup.json"), {**value, "owned_database_cleanup_confirmed": True}
        )
    report = ElementTree.Element("testsuites")
    suite = ElementTree.SubElement(
        report, "testsuite", tests="1", failures="0", errors="0", skipped="0"
    )
    case = ElementTree.SubElement(
        suite, "testcase", classname="tests.test_local_backup_pg", name=runner.CASE
    )
    props = ElementTree.SubElement(case, "properties")
    ElementTree.SubElement(props, "property", name="artifact_directory", value=str(directory))
    xml = tmp_path / "junit.xml"
    ElementTree.ElementTree(report).write(xml)
    _write(directory / "receipt.json", {"status": "passed"})
    return directory, xml, report, resources


@pytest.mark.parametrize(
    "args,code", [([], 2), (["--help"], 0), (["--run", "extra"], 2), (["--force"], 2)]
)
def test_no_exact_optin_has_no_resources(monkeypatch, capsys, args, code):
    monkeypatch.setattr(runner, "run", lambda: pytest.fail("resource called"))
    assert runner.main(args) == code
    assert "PRIVATE" not in capsys.readouterr().out


def test_runtime_unknown_is_static_and_does_not_echo_exception(monkeypatch, capsys):
    def failed():
        raise KeyboardInterrupt("PRIVATE credential")

    monkeypatch.setattr(runner, "run", failed)
    assert runner.main(["--run"]) == 3
    assert json.loads(capsys.readouterr().out) == {
        "status": "unknown",
        "reason_code": runner.UNKNOWN,
    }


def test_one_exact_passed_case_and_two_actual_cleanup_descriptors(evidence, monkeypatch):
    directory, xml, _, resources = evidence
    observed = []
    monkeypatch.setattr(runner, "_evidence", lambda path, receipt: observed.append((path, receipt)))
    values = runner.resources_from_xml(xml, set())
    assert values == [
        {"directory": str(directory), **resources[key]} for key in ("source", "target")
    ]
    assert observed == [(directory, {"status": "passed"})]


@pytest.mark.parametrize(
    "kind",
    [
        "failure",
        "error",
        "skipped",
        "wrong-name",
        "wrong-class",
        "duplicate",
        "old-directory",
        "bad-total",
    ],
)
def test_junit_never_turns_skip_failure_or_an_old_case_into_pass(evidence, monkeypatch, kind):
    directory, xml, report, _ = evidence
    monkeypatch.setattr(runner, "_evidence", lambda *_: None)
    case = next(report.iter("testcase"))
    if kind in {"failure", "error", "skipped"}:
        ElementTree.SubElement(case, kind)
    elif kind == "wrong-name":
        case.set("name", "some_other_test")
    elif kind == "wrong-class":
        case.set("classname", "backend.tests.test_local_backup_pg")
    elif kind == "duplicate":
        next(report.iter("testsuite")).append(deepcopy(case))
    elif kind == "bad-total":
        next(report.iter("testsuite")).set("errors", "1")
    ElementTree.ElementTree(report).write(xml)
    with pytest.raises(runner.support.Rejected):
        runner.resources_from_xml(xml, {directory.name} if kind == "old-directory" else set())


@pytest.mark.parametrize(
    "change",
    [
        {"oid": True},
        {"owner": 0},
        {"schema_revision": "0042_fund_cash_recovery"},
        {"schema_revision": "0043_security_audit"},
        {"table_count": 66},
        {"table_count": 69.0},
        {"protection_count": 97},
        {"protection_count": 100},
        {"sequence_count": 12},
        {"database": "laicai_local_20261020"},
        {"marker": "unowned"},
        {"password": "PRIVATE"},
    ],
)
@pytest.mark.parametrize("target", [False, True])
def test_identity_counts_and_scope_are_not_coerced(change, target):
    value = _descriptor(target)
    value.update(change)
    with pytest.raises(runner.support.Rejected):
        runner._descriptor(value, target=target)


@pytest.mark.parametrize(
    "kind", ["missing", "false", "integer-true", "different-id", "duplicate-oid"]
)
def test_both_databases_need_exact_independent_cleanup(evidence, monkeypatch, kind):
    directory, xml, _, resources = evidence
    monkeypatch.setattr(runner, "_evidence", lambda *_: None)
    path = directory / "target-cleanup.json"
    value = {**resources["target"], "owned_database_cleanup_confirmed": True}
    if kind == "missing":
        value.pop("owned_database_cleanup_confirmed")
    elif kind == "false":
        value["owned_database_cleanup_confirmed"] = False
    elif kind == "integer-true":
        value["owned_database_cleanup_confirmed"] = 1
    elif kind == "different-id":
        value["oid"] += 1
    else:
        resources["target"]["oid"] = resources["source"]["oid"]
        value["oid"] = resources["source"]["oid"]
        _write(directory / "resource.json", resources)
    _write(path, value)
    with pytest.raises(runner.support.Rejected):
        runner.resources_from_xml(xml, set())


def _full_evidence(directory):
    def digest(value):
        return hashlib.sha256(
            json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
        ).hexdigest()

    logical = {
        name: {"count": count, "sha256": "a" * 64}
        for name, count in (
            ("platform_security_audit_events", 2),
            ("instruments", 3),
            ("watchlist_items", 1),
            ("stock_cash_evidence_snapshots", 0),
            ("stock_cash_evidence_receipts", 0),
        )
    }
    logical.update({"table_" + str(index): {"count": 0, "sha256": "b" * 64} for index in range(64)})
    logical["schema"] = {"sha256": "c" * 64}
    triggers = [{"name": str(index), "enabled": "O"} for index in range(106)]
    sequences = [
        {"name": str(index), "minimum": 1, "maximum": 9223372036854775807} for index in range(13)
    ]
    snapshot = {
        "logical": logical,
        "protection_and_sequences": {
            "schema_revision": "0046_forward_simulation",
            "table_count": 69,
            "triggers": {"count": 106, "items": triggers, "sha256": digest(triggers)},
            "sequences": {"count": 13, "items": sequences, "sha256": digest(sequences)},
        },
    }
    migrated = deepcopy(snapshot)
    for name, count in (
        ("instruments", 2),
        ("watchlist_items", 0),
        ("platform_security_audit_events", 0),
    ):
        migrated["logical"][name] = {"count": count, "sha256": "0" * 64}
    _write(directory / "migrated-before-seed.json", migrated)
    identifier = "TEST:LOCAL_BACKUP:" + "a" * 32
    old_rows = {
        "instruments": [
            {"id": "XSHG:510300", "name": "original ETF"},
            {"id": "XSHG:600519", "name": "original stock"},
        ],
        "watchlist_items": [],
        "platform_security_audit_events": [],
    }
    new_rows = deepcopy(old_rows)
    new_rows["instruments"].append({"id": identifier, "name": "TEST"})
    new_rows["watchlist_items"].append({"instrument_id": identifier})
    new_rows["platform_security_audit_events"] = [{"id": "a" * 64}, {"id": "b" * 64}]
    _write(
        directory / "seed-evidence.json",
        {
            "contract": "local-backup-seed/v1",
            "scope": "synthetic_owned_test",
            "instrument_id": identifier,
            "before": old_rows,
            "after": new_rows,
        },
    )
    for name in (
        "source-before.json",
        "source-after.json",
        "target-before.json",
        "target-after.json",
        "source-after-schema-cleanup.json",
        "target-after-session-guard.json",
    ):
        _write(directory / name, snapshot)
    for name in ("source-types-before.json", "target-types.json", "source-types-after.json"):
        _write(
            directory / name,
            [
                [value, "e" if index < 2 else "c", "laicai", None, [], []]
                for index, value in enumerate(
                    (
                        "procrastinate_job_status",
                        "procrastinate_job_event_type",
                        "procrastinate_job_to_defer_v1",
                    )
                )
            ],
        )
    _write(
        directory / "schema-rejection.json",
        {
            "contract": "local-backup-schema-rejection/v1",
            "schema": "pgx",
            "code": "LOCAL_BACKUP_DATABASE_SCHEMA_REJECTED",
            "actual_rejection": True,
        },
    )
    for name in ("audit-source.json", "audit-target.json"):
        _write(directory / name, [{"synthetic": True}])
    identity = "d" * 32
    archive = directory / "backups" / identity
    archive.mkdir(parents=True)
    payloads = {
        "database": ("database.dump", b"PGDMP"),
        "application": ("application.zip", b"ZIP"),
        "configuration": ("configuration.json", b"{}"),
        "logical": ("logical.json", b"{}"),
    }
    manifest = {
        "backup_id": identity,
        "root_id": "e" * 32,
        "reason": "manual",
        "started_at": "2026-10-24T01:00:00+00:00",
        "completed_at": "2026-10-24T01:00:01+00:00",
        "source": {
            "database_identity": "a" * 64,
            "role_identity": "b" * 64,
            "schema_revision": "0046_forward_simulation",
            "pg_server_version": 170011,
        },
        "files": {
            key: {"bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}
            for key, (_, raw) in payloads.items()
        },
        "release": {
            "manifest_sha256": "a" * 64,
            "backend_fingerprint": "b" * 64,
            "locks_fingerprint": "c" * 64,
            "frontend_fingerprint": None,
        },
        "archive_verification": "toc_only",
    }
    _write(archive / "manifest.json", manifest)
    _write(directory / "backup-manifest.json", manifest)
    _write(
        archive / "started.json",
        {
            "contract": "local-backup-start/v1",
            "root_id": "e" * 32,
            "backup_id": identity,
            "reason": "manual",
            "started_at": manifest["started_at"],
        },
    )
    _write(
        directory / "backups" / "root.json",
        {
            "contract": "local-backup-root/v1",
            "root_id": "e" * 32,
            "created_at": "2026-10-24T00:00:00+00:00",
        },
    )
    for name, raw in payloads.values():
        (archive / name).write_bytes(raw)
    receipt = {
        "contract": "local-backup-pg/v1",
        "status": "passed",
        "source_cleanup_confirmed": True,
        "target_cleanup_confirmed": True,
        "worker": False,
        "tcp_api": False,
        "sources": False,
        "scheduler": False,
        "initialize": {"status": "initialized", "root_id": "e" * 32},
        "create": {"status": "created", "backup_id": identity},
        "restore": {
            "status": "restored_verified",
            "backup_id": identity,
            "target_retained": True,
            "services_started": False,
            "root_id": "e" * 32,
        },
        "backup_root": str(directory / "backups"),
        "sealed_files": {
            path.name: {
                "bytes": path.stat().st_size,
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            }
            for path in archive.iterdir()
        },
    }
    target_resource = _descriptor(True)
    _write(directory / "target-resource.json", target_resource)
    descriptor = {key: target_resource[key] for key in ("database", "oid", "marker")}
    descriptor["owner"] = "laicai"
    arguments = {"expected_source": manifest["source"], "expected_logical": {}}
    arguments_sha256 = hashlib.sha256(
        json.dumps(arguments, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    ).hexdigest()
    verified = {
        "verified": True,
        "table_count": 69,
        "protection_count": 106,
        "sequence_count": 13,
        "logical_sha256": hashlib.sha256(b"{}").hexdigest(),
    }
    receipt["restore"]["verification"] = verified
    _write(
        directory / "foreign-session-rejection.json",
        {
            "contract": "local-backup-foreign-session/v1",
            "held_backend_pid": 12345,
            "rejection_code": "LOCAL_BACKUP_RESTORE_TARGET_REJECTED",
            "held_connection_closed": True,
            "rejected_descriptor": descriptor,
            "retried_descriptor": descriptor,
            "rejected_arguments_sha256": arguments_sha256,
            "retried_arguments_sha256": arguments_sha256,
            "verification_after_close": verified,
        },
    )
    expected_phases = [
        "source_creation",
        "source_identity",
        "migrated_baseline",
        "seed",
        "seed_validation",
        "initialize",
        "create",
        "sealed_verification",
        "restore",
        "target_identity",
        "restored_comparison",
        "schema_rejection",
        "target_cleanup",
        "source_cleanup",
        "complete",
    ]
    receipt.update(
        stage="complete",
        started_at="2026-10-24T00:00:00+00:00",
        finished_at="2026-10-24T02:00:00+00:00",
        phases=[],
    )
    for index, name in enumerate(expected_phases, 1):
        value = {
            "contract": "local-backup-pg-phase/v1",
            "stage": name,
            "checked_at": "2026-10-24T01:00:00+00:00",
        }
        receipt["phases"].append(value)
        _write(directory / f"phase-{index:02d}.json", value)
    native = []
    for index, operation in enumerate(
        ("version", "version", "dump", "toc", "version", "version", "toc", "restore"), 1
    ):
        value = {
            "contract": "local-backup-native-result/v1",
            "operation": operation,
            "tool": "pg_dump" if index in (1, 3, 5) else "pg_restore",
            "pid": index + 100,
            "exit_code": 0,
            "output_bytes": 0,
            "output_sha256": hashlib.sha256(b"").hexdigest(),
            "version": "17.11" if operation == "version" else None,
            "started_at": "2026-10-24T01:00:00+00:00",
            "finished_at": "2026-10-24T01:00:01+00:00",
            "witness": "original_tool_result_not_independent_os_birth",
        }
        native.append(value)
        _write(directory / f"native-{index:02d}.json", value)
    _write(directory / "native-results.json", native)
    raw = (directory / "native-results.json").read_bytes()
    receipt["native_results"] = {"bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}
    return snapshot, receipt, archive


def test_saved_full_fingerprints_and_every_sealed_original_hash_are_checked(evidence):
    directory, _, _, _ = evidence
    _, receipt, _ = _full_evidence(directory)
    runner._evidence(directory, receipt)


@pytest.mark.parametrize(
    "kind",
    [
        "snapshot",
        "disabled-trigger",
        "sequence",
        "payload",
        "missing-file",
        "extra-file",
        "receipt-status",
        "services-started",
        "bad-manifest",
    ],
)
def test_self_reported_passed_never_substitutes_for_original_evidence(evidence, kind):
    directory, _, _, _ = evidence
    snapshot, receipt, archive = _full_evidence(directory)
    if kind == "snapshot":
        snapshot["logical"]["instruments"]["count"] = 0
        _write(directory / "source-after.json", snapshot)
    elif kind == "disabled-trigger":
        snapshot["protection_and_sequences"]["triggers"]["items"][0]["enabled"] = "D"
        for name in (
            "source-before.json",
            "source-after.json",
            "target-before.json",
            "target-after.json",
            "source-after-schema-cleanup.json",
            "target-after-session-guard.json",
        ):
            _write(directory / name, snapshot)
    elif kind == "sequence":
        snapshot["protection_and_sequences"]["sequences"]["items"][0]["name"] = "changed"
        for name in (
            "source-before.json",
            "source-after.json",
            "target-before.json",
            "target-after.json",
            "source-after-schema-cleanup.json",
            "target-after-session-guard.json",
        ):
            _write(directory / name, snapshot)
    elif kind == "payload":
        (archive / "database.dump").write_bytes(b"CHANGED")
    elif kind == "missing-file":
        (archive / "logical.json").unlink()
    elif kind == "extra-file":
        (archive / "PRIVATE.raw").write_bytes(b"PRIVATE")
    elif kind == "receipt-status":
        receipt["status"] = "unconfirmed"
    elif kind == "services-started":
        receipt["restore"]["services_started"] = True
    else:
        manifest = json.loads((archive / "manifest.json").read_text())
        manifest["private"] = "extra"
        _write(archive / "manifest.json", manifest)
        _write(directory / "backup-manifest.json", manifest)
    with pytest.raises((runner.support.Rejected, ValidationError)):
        runner._evidence(directory, receipt)


@pytest.mark.parametrize(
    "change",
    [
        {"exit_code": 1},
        {"exit_code": True},
        {"pid": True},
        {"tool": "pg_restore"},
        {"witness": "independent_os_birth"},
        {"finished_at": "2026-10-24T01:00:01+08:00"},
    ],
)
def test_native_originals_require_exact_exit_types_tool_and_clock(evidence, change):
    directory, _, _, _ = evidence
    _, receipt, _ = _full_evidence(directory)
    values = json.loads((directory / "native-results.json").read_text())
    values[0].update(change)
    _write(directory / "native-results.json", values)
    _write(directory / "native-01.json", values[0])
    raw = (directory / "native-results.json").read_bytes()
    receipt["native_results"] = {"bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}
    with pytest.raises((runner.support.Rejected, ValueError)):
        runner._native_evidence(directory, receipt)


def test_type_definitions_are_compared_outside_the_old_generic_fingerprint(evidence):
    directory, _, _, _ = evidence
    _, receipt, _ = _full_evidence(directory)
    types = json.loads((directory / "target-types.json").read_text())
    types[0][2] = "other_owner"
    _write(directory / "target-types.json", types)
    with pytest.raises(runner.support.Rejected):
        runner._evidence(directory, receipt)


@pytest.mark.parametrize(
    "kind",
    [
        "old-row-changed",
        "old-row-replaced",
        "other-table",
        "sequence",
        "bad-increment",
        "bool-count",
    ],
)
def test_migration_baseline_and_exact_seed_delta_cannot_be_relaxed(evidence, kind):
    directory, _, _, _ = evidence
    after, _, _ = _full_evidence(directory)
    before = json.loads((directory / "migrated-before-seed.json").read_text())
    rows = json.loads((directory / "seed-evidence.json").read_text())
    if kind == "old-row-changed":
        rows["after"]["instruments"][0]["name"] = "rewritten"
    elif kind == "old-row-replaced":
        rows["after"]["instruments"][0]["id"] = "TEST:replacement"
    elif kind == "other-table":
        after["logical"]["table_0"]["sha256"] = "f" * 64
    elif kind == "sequence":
        before["protection_and_sequences"]["sequences"]["items"][0]["name"] = "different"
    elif kind == "bad-increment":
        after["logical"]["instruments"]["count"] = 1  # The original broken assumption.
    else:
        after["logical"]["watchlist_items"]["count"] = True
    _write(directory / "seed-evidence.json", rows)
    with pytest.raises(runner.support.Rejected):
        runner._seed_evidence(directory, before, after)


@pytest.mark.parametrize("kind", ["missing", "reordered", "bad-clock", "different-original"])
def test_phases_are_original_bounded_closed_and_ordered(evidence, kind):
    directory, _, _, _ = evidence
    _, receipt, _ = _full_evidence(directory)
    if kind == "missing":
        receipt["phases"].pop()
    elif kind == "reordered":
        receipt["phases"][0], receipt["phases"][1] = receipt["phases"][1], receipt["phases"][0]
    elif kind == "bad-clock":
        receipt["phases"][0]["checked_at"] = "2026-10-24T01:00:00+08:00"
    else:
        value = deepcopy(receipt["phases"][0])
        value["checked_at"] = "2026-10-24T01:00:01+00:00"
        _write(directory / "phase-01.json", value)
    with pytest.raises((runner.support.Rejected, ValueError)):
        runner._phases(directory, receipt)


def _case_helpers(monkeypatch):
    monkeypatch.syspath_prepend(str(runner.ROOT / "backend/tests"))
    path = runner.ROOT / "backend/tests/test_local_backup_pg.py"
    spec = importlib.util.spec_from_file_location("local_backup_case_pure_diagnostics", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_case_saves_full_catalog_with_exact_postgres_bigint_sequence_maximum(evidence, monkeypatch):
    from laicai.platform.local_backup_contract import LocalBackupRejected

    directory, _, _, _ = evidence
    snapshot, _, _ = _full_evidence(directory)
    case = _case_helpers(monkeypatch)
    with pytest.raises(LocalBackupRejected):
        case.canonical(snapshot)  # Production wire canonical remains JS-safe and unchanged.
    path = directory / "complete-catalog.json"
    proof = case._save(path, snapshot)
    raw = path.read_bytes()
    assert json.loads(raw) == snapshot
    assert proof == {"bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}
    for item in json.loads(raw)["protection_and_sequences"]["sequences"]["items"]:
        assert type(item["maximum"]) is int and item["maximum"] == 9223372036854775807
    assert b"9223372036854775807" in raw
    with pytest.raises(FileExistsError):
        case._save(path, {"replacement": True})
    assert path.read_bytes() == raw


def test_case_saves_admitted_manifest_as_explicit_json_tree_with_canonical_bytes(
    evidence, monkeypatch
):
    from laicai.platform.local_backup_contract import BackupManifest

    directory, _, _, _ = evidence
    _, _, archive = _full_evidence(directory)
    manifest = BackupManifest.model_validate(json.loads((archive / "manifest.json").read_bytes()))
    case = _case_helpers(monkeypatch)
    path = directory / "admitted-manifest.json"
    proof = case._save(path, manifest.model_dump(mode="json"))
    raw = path.read_bytes()
    assert raw == case.canonical(manifest)
    assert json.loads(raw) == manifest.model_dump(mode="json")
    assert proof == {"bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}
    with pytest.raises(TypeError):
        case._save(directory / "unsupported-model.json", manifest)
    assert not (directory / "unsupported-model.json").exists()


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_case_artifact_json_rejects_nonfinite_before_creating_a_file(monkeypatch, tmp_path, value):
    case = _case_helpers(monkeypatch)
    path = tmp_path / "invalid.json"
    with pytest.raises(ValueError):
        case._save(path, {"invalid": value})
    assert not path.exists()


def test_case_error_classification_never_uses_arbitrary_names_messages_or_codes(monkeypatch):
    case = _case_helpers(monkeypatch)
    original = AssertionError("PRIVATE assertion text")
    receipt = {"stage": "seed_validation"}
    case._remember(receipt, original)
    case._remember(receipt, case.Incomplete())
    case._remember(receipt, RuntimeError("PRIVATE cleanup"), secondary=True)
    assert receipt["primary_failure"] == {
        "stage": "seed_validation",
        "test_error_kind": "AssertionError",
        "code": "LOCAL_BACKUP_PG_ASSERTION_FAILED",
    }
    assert receipt["cleanup_failures"] == [
        {"stage": "seed_validation", "test_error_kind": "UNKNOWN", "code": runner.UNKNOWN}
    ]
    typed = case.files.LocalBackupFilesError("LOCAL_BACKUP_FILES_INVALID")
    assert case._diagnostic(typed) == {
        "test_error_kind": "LocalBackupFilesError",
        "code": "LOCAL_BACKUP_FILES_INVALID",
    }
    typed.code = "PRIVATE arbitrary code"
    assert case._diagnostic(typed) == {"test_error_kind": "UNKNOWN", "code": runner.UNKNOWN}
    assert "PRIVATE" not in json.dumps(receipt)


def test_case_phase_rejects_unlisted_stage_before_writing(monkeypatch, tmp_path):
    case = _case_helpers(monkeypatch)
    with pytest.raises(AssertionError):
        case._phase(tmp_path, {}, "PRIVATE STAGE")
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    "kind",
    [
        "wrong-rejection",
        "not-closed",
        "integer-closed",
        "bool-pid",
        "different-target",
        "different-arguments",
        "unverified-after",
        "float-count",
    ],
)
def test_foreign_session_proof_requires_original_rejection_and_same_args_success(evidence, kind):
    from laicai.platform.local_backup_contract import BackupManifest

    directory, _, _, _ = evidence
    _, receipt, archive = _full_evidence(directory)
    path = directory / "foreign-session-rejection.json"
    witness = json.loads(path.read_text())
    if kind == "wrong-rejection":
        witness["rejection_code"] = "LOCAL_BACKUP_DATABASE_SCHEMA_REJECTED"
    elif kind == "not-closed":
        witness["held_connection_closed"] = False
    elif kind == "integer-closed":
        witness["held_connection_closed"] = 1
    elif kind == "bool-pid":
        witness["held_backend_pid"] = True
    elif kind == "different-target":
        witness["retried_descriptor"]["oid"] += 1
    elif kind == "different-arguments":
        witness["retried_arguments_sha256"] = "f" * 64
    elif kind == "unverified-after":
        witness["verification_after_close"]["verified"] = False
    else:
        witness["verification_after_close"]["table_count"] = 69.0
    _write(path, witness)
    manifest = BackupManifest.model_validate(json.loads((archive / "manifest.json").read_text()))
    with pytest.raises(runner.support.Rejected):
        runner._foreign_session_evidence(directory, receipt, manifest, archive)
