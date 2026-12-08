"""Pure parent boundary tests: synthetic bytes and doubles, no native/PG child."""

import ctypes
import hashlib
import json
import socket
from contextlib import nullcontext
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from xml.etree import ElementTree

import accept_current_worker_partial_backup_pg as runner
import pytest


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, sort_keys=True), encoding="utf-8")


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def info(raw):
    return {"bytes": len(raw), "sha256": sha(raw)}


def clock(second):
    return (datetime(2026, 10, 23, tzinfo=UTC) + timedelta(seconds=second)).isoformat()


def identity(target=False):
    suffix = ("c" if target else "a") * 32
    return {
        "database": ("laicai_test_restore_" if target else "laicai_test_process_") + suffix,
        "oid": 20001 if target else 20000,
        "owner": "laicai",
        "owner_oid": 10,
        "marker": ("laicai-local-backup-restore:" if target else "laicai-process-smoke-owner:")
        + suffix,
        "system_identifier": "12345678901234567890",
    }


def catalog():
    triggers = [{"name": str(i), "enabled": "O"} for i in range(106)]
    sequences = [{"name": str(i)} for i in range(13)]
    return {
        "logical": {
            key: {"count": 0, "sha256": "a" * 64}
            for key in [
                "schema",
                "alembic_version",
                "stock_cash_evidence_snapshots",
                "stock_cash_evidence_receipts",
                *[f"table_{i}" for i in range(66)],
            ]
        },
        "protection_and_sequences": {
            "schema_revision": runner.SCHEMA,
            "table_count": 69,
            "triggers": {"count": 106, "sha256": runner._digest(triggers), "items": triggers},
            "sequences": {"count": 13, "sha256": runner._digest(sequences), "items": sequences},
        },
    }


def financial():
    result = {"contract": "current-worker-partial-checks/v1", "financial": {}}
    for role, values in (
        ("strategy", ("70240", "30", "600", "30030", "300", "300", "0", "filled")),
        ("benchmark", ("50400", "50", "1000", "50050", "900", "500", "400", "partial_cancelled")),
    ):
        cash, fee, quantity, cost, request, fill, cancelled, status = values
        result["financial"][role] = {
            "account": {
                "cash": cash,
                "fees": fee,
                "frozen_cash": "0",
                "positions": [{"quantity": quantity, "cost": cost}],
                "orders": [
                    {
                        "quantity": request,
                        "filled_quantity": fill,
                        "cancelled_quantity": cancelled,
                        "status": status,
                        "liquidity_cap": "500",
                        "execution_price": "100",
                    }
                ],
            }
        }
    result["financial"]["strategy"]["export_hashes"] = {
        kind: sha(("strategy-" + kind).encode()) for kind in ("json", "csv")
    }
    result["comparison_export_hashes"] = {
        kind: sha(("comparison-" + kind).encode()) for kind in ("json", "csv")
    }
    return result


def health_row():
    return {
        "id": 4,
        "queue_name": "platform",
        "task_name": "platform.health_check",
        "priority": 0,
        "lock": None,
        "queueing_lock": None,
        "args": {"check_id": "00000000-0000-0000-0000-000000000001"},
        "status": "todo",
        "scheduled_at": None,
        "attempts": 0,
        "abort_requested": False,
        "worker_id": None,
    }


def archive(directory, receipt):
    source, target = receipt["source_identity"], receipt["target_identity"]
    backup_id, root_id = "d" * 32, "e" * 32
    root = directory / "backups"
    folder = root / backup_id
    folder.mkdir(parents=True)
    originals = {
        "database.dump": b"PGDMP-pure-fixture",
        "application.zip": b"PK-pure-fixture",
        "configuration.json": b"{}",
        "logical.json": b'{"pure":true}',
        "started.json": b'{"status":"started"}',
    }
    for name, raw in originals.items():
        (folder / name).write_bytes(raw)
    manifest = {
        "contract": "local-backup/v1",
        "backup_id": backup_id,
        "root_id": root_id,
        "reason": "manual",
        "started_at": clock(35),
        "completed_at": clock(37),
        "source": {
            "database_identity": runner._digest(
                {
                    "contract": "local-backup-database-identity/v1",
                    "system_identifier": source["system_identifier"],
                    "oid": source["oid"],
                    "name": source["database"],
                },
                ascii=False,
            ),
            "role_identity": runner._digest(
                {"contract": "local-backup-role-identity/v1", "role": "laicai"}, ascii=False
            ),
            "schema_revision": runner.SCHEMA,
            "pg_server_version": 170011,
        },
        "files": {
            key: info(originals[name])
            for key, name in (
                ("database", "database.dump"),
                ("application", "application.zip"),
                ("configuration", "configuration.json"),
                ("logical", "logical.json"),
            )
        },
        "release": {
            "manifest_sha256": "a" * 64,
            "backend_fingerprint": "b" * 64,
            "locks_fingerprint": "c" * 64,
            "frontend_fingerprint": None,
        },
        "archive_verification": "toc_only",
    }
    write(folder / "manifest.json", manifest)
    write(directory / "backup-manifest.json", manifest)
    receipt["archive_files"] = {
        name: info((folder / name).read_bytes()) for name in runner.ARCHIVE_NAMES
    }
    restore_id = "c" * 32
    restored = {
        "contract": "local-backup-restore/v1",
        "status": "restored_verified",
        "root_id": root_id,
        "backup_id": backup_id,
        "restore_id": restore_id,
        "started_at": clock(38),
        "completed_at": clock(40),
        "database": target["database"],
        "database_oid": target["oid"],
        "marker": target["marker"],
        "target_retained": True,
        "services_started": False,
        "verification": {
            "verified": True,
            "table_count": 69,
            "protection_count": 106,
            "sequence_count": 13,
            "logical_sha256": info(originals["logical.json"])["sha256"],
        },
    }
    write(root / (".restore-" + restore_id) / "result.json", restored)
    receipt["product_backup"] = {
        "contract": "current-worker-partial-product-backup/v1",
        "initialization": {"status": "initialized", "root_id": root_id},
        "created": {
            "status": "created",
            "backup_id": backup_id,
            "archive_verification": "toc_only",
            "retention": "confirmed",
            "removed_count": 0,
        },
        "restored": restored,
        "planned_target": {
            "restore_id": restore_id,
            "database": target["database"],
            "marker": target["marker"],
        },
        "native_results": [
            {
                "witness": "original_tool_result_not_independent_os_birth",
                "tool": tool,
                "operation": op,
                "started_at": clock(35),
                "finished_at": clock(36),
                "pid": 1000 + i,
                "exit_code": 0,
                "output_bytes": 0,
                "output_sha256": runner.EMPTY_HASH,
                "version": "17.11" if op == "version" else None,
            }
            for i, (tool, op) in enumerate(
                [
                    ("pg_dump", "version"),
                    ("pg_restore", "version"),
                    ("pg_dump", "dump"),
                    ("pg_restore", "toc"),
                    ("pg_dump", "version"),
                    ("pg_restore", "version"),
                    ("pg_restore", "toc"),
                    ("pg_restore", "restore"),
                ]
            )
        ],
        "outcome_unconfirmed": False,
        "restore_attempted": True,
        "cleanup_attempted": True,
        "cleanup": {"status": "removed", **target},
        "owned_target": {
            key: target[key] for key in ("database", "oid", "owner", "marker", "system_identifier")
        },
    }


@pytest.fixture
def evidence(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "ARTIFACTS", tmp_path)
    directory = tmp_path / ("current-worker-partial-backup-" + "a" * 32)
    directory.mkdir()
    receipt = {
        "contract": runner.CASE_CONTRACT,
        "status": "passed",
        "schema_revision": runner.SCHEMA,
        "source_cleanup_confirmed": True,
        "target_cleanup_confirmed": True,
        "daily_services_changed": False,
        "scope": dict(runner.SCOPE),
        "source_identity": identity(),
        "target_identity": identity(True),
        "started_at": clock(0),
        "finished_at": clock(950),
    }
    for name in ("source-before.json", "source-final.json", "target-before.json"):
        write(directory / name, catalog())
    state = financial()
    for name in ("financial-source.json", "financial-restored-final.json"):
        write(directory / name, state)
    for prefix in ("source", "restored", "processed"):
        for family in ("strategy", "comparison"):
            for kind in ("json", "csv"):
                (directory / f"{prefix}-{family}.{kind}").write_bytes(
                    (family + "-" + kind).encode()
                )
    descriptor = {
        "contract": "current-worker-partial-fixture/v1",
        "schema_revision": runner.SCHEMA,
        "database": identity()["database"],
        "chain": {"test_only": True},
    }
    write(directory / "fixture.json", descriptor)
    for i, kind in enumerate(("source-run", "target-run")):
        write(
            directory / kind / "manifest.json",
            {
                "contract": runner.CASE_CONTRACT,
                "source_identity": identity(),
                "target_identity": identity(True) if i else None,
                "fixture": descriptor,
                "created_at": clock(1 + i * 44),
                "financial_environment": {"test": "financial"},
                "valuation_environment": {"test": "valuation"},
                "comparison_environment": {"test": "comparison"},
            },
        )
    runs = []
    for i, start in enumerate((10, 20, 30, 931), 1):
        name = f"worker-source-{i}.log" if i < 4 else "worker-target.log"
        events = [
            {"time": clock(start + 0.2), "level": "INFO", "event": "worker_started"},
            {"time": clock(start + 0.8), "level": "INFO", "event": "worker_stopped"},
        ]
        raw = b"".join(json.dumps(event).encode() + b"\n" for event in events)
        path = directory / name
        path.write_bytes(raw)
        runs.append(
            {
                "contract": "current-worker-partial-once/v1",
                "status": "drained",
                "graceful": True,
                "pid": 2000 + i,
                "exit_code": 0,
                "started_at": clock(start),
                "finished_at": clock(start + 1),
                "process_identity": {
                    "pid": 2000 + i,
                    "created_at_ticks": str(100000 + i),
                    "witness": "original_windows_process_handle",
                },
                "manifest_sha256": sha(
                    (
                        directory / ("source-run" if i < 4 else "target-run") / "manifest.json"
                    ).read_bytes()
                ),
                "stdout": {"bytes": 0, "sha256": runner.EMPTY_HASH},
                "stderr": {"path": str(path), **info(raw)},
                "events": events,
                "scan": {
                    "run_id": str(i) * 32,
                    "cycle": 1,
                    "records": {
                        key: "disabled"
                        if key
                        in {
                            "market_collection",
                            "fund_distributions",
                            "fund_profiles",
                            "fund_cash_sources",
                            "stock_profiles",
                            "stock_daily",
                        }
                        else "returned"
                        for key in runner.COVERAGE
                    },
                },
            }
        )
    receipt.update(
        source_runs=runs[:3],
        target_run=runs[3],
        target_wait={
            "budget_seconds": 1050,
            "started_at": clock(50),
            "finished_at": clock(930),
            "original_max_due": clock(930),
        },
        target_delta={
            "contract": "current-worker-partial-restore-checks/v1",
            "jobs_rechecked": 5,
            "new_action_receipts": 0,
            "queue": {"test": True},
        },
    )
    job = {"last_checked_at": clock(30), "next_check_at": clock(930)}
    write(
        directory / "original-financial-jobs.json",
        {
            "corporate": {role: job for role in ("strategy", "benchmark")},
            "valuation": {role: job for role in ("strategy", "benchmark")},
            "comparison": job,
        },
    )
    for name in ("target-startup-catalog.json", "target-final-catalog.json"):
        write(directory / name, catalog())
    old = {"tables": {"procrastinate_jobs": [json.dumps(health_row(), sort_keys=True)]}}
    write(directory / "target-startup-operations.json", old)
    write(directory / "target-final-operations.json", {"test": "actual-final-original"})
    calls = []

    def oracle(*args, **kwargs):
        calls.append((args, kwargs))
        return deepcopy(receipt["target_delta"])

    monkeypatch.setattr(runner, "_restore_oracle", oracle)
    archive(directory, receipt)
    write(directory / "receipt.json", receipt)
    report = ElementTree.Element("testsuites")
    suite = ElementTree.SubElement(
        report, "testsuite", tests="1", failures="0", errors="0", skipped="0"
    )
    case = ElementTree.SubElement(
        suite, "testcase", classname="tests.test_current_worker_partial_backup_pg", name=runner.CASE
    )
    props = ElementTree.SubElement(case, "properties")
    ElementTree.SubElement(props, "property", name="artifact_directory", value=str(directory))
    xml = tmp_path / "junit.xml"
    ElementTree.ElementTree(report).write(xml)
    return SimpleNamespace(
        directory=directory, xml=xml, report=report, receipt=receipt, calls=calls
    )


def test_reopen_all_originals_and_pass_both_six_identities(evidence):
    e = evidence
    assert runner.resources_from_xml(e.xml, set()) == [
        {"directory": str(e.directory), **identity(target)} for target in (False, True)
    ]
    args, kwargs = e.calls[0]
    assert args == (catalog(), catalog())
    assert kwargs["after_operations"] == {"test": "actual-final-original"}
    assert kwargs["baseline_operations"]["tables"]["procrastinate_jobs"] == [
        json.dumps(health_row(), sort_keys=True)
    ]
    assert type(kwargs["baseline_operations"]["tables"]["procrastinate_jobs"][0]) is str
    assert kwargs["baseline_financial"] == financial()
    assert kwargs["target_identity"] == identity(True)
    assert kwargs["target_started_at"] == clock(931)
    assert kwargs["target_stopped_at"] == clock(932)
    assert kwargs["health_check_id"] == "00000000-0000-0000-0000-000000000001"


@pytest.mark.parametrize(
    "kind",
    ["failure", "error", "skipped", "wrong-name", "wrong-class", "duplicate", "old", "total"],
)
def test_junit_is_original_exact_case_not_self_reported_pass(evidence, kind):
    e = evidence
    case = next(e.report.iter("testcase"))
    if kind in {"failure", "error", "skipped"}:
        ElementTree.SubElement(case, kind)
    elif kind == "wrong-name":
        case.set("name", "old_historical_case")
    elif kind == "wrong-class":
        case.set("classname", "tests.test_current_worker_restore_pg")
    elif kind == "duplicate":
        next(e.report.iter("testsuite")).append(deepcopy(case))
    elif kind == "total":
        next(e.report.iter("testsuite")).set("skipped", "1")
    ElementTree.ElementTree(e.report).write(e.xml)
    with pytest.raises(runner.support.Rejected):
        runner.resources_from_xml(e.xml, {e.directory.name} if kind == "old" else set())


@pytest.mark.parametrize(
    "kind",
    [
        "cleanup",
        "scope",
        "daily",
        "old-head",
        "system",
        "owner",
        "duplicate-oid",
        "worker-nonzero",
        "worker-bool",
        "not-graceful",
        "duplicate-birth",
        "duplicate-run",
        "stdout",
        "log-hash",
        "scan",
        "source-budget",
        "target-budget",
        "target-not-due",
        "old-native",
        "native-bool",
        "services",
        "product-cleanup",
        "verification",
        "delta",
        "pid-bool",
    ],
)
def test_closed_receipt_failure_never_authorizes_cleanup(evidence, kind):
    e, r = evidence, evidence.receipt
    run = r["source_runs"][0]
    if kind == "cleanup":
        r["source_cleanup_confirmed"] = 1
    elif kind == "scope":
        r["scope"]["continuous_worker"] = True
    elif kind == "daily":
        r["daily_services_changed"] = True
    elif kind == "old-head":
        r["schema_revision"] = "0043_security_audit"
    elif kind == "system":
        r["target_identity"]["system_identifier"] = "123"
    elif kind == "owner":
        r["target_identity"]["owner_oid"] = 11
    elif kind == "duplicate-oid":
        r["target_identity"]["oid"] = r["source_identity"]["oid"]
    elif kind == "worker-nonzero":
        run["exit_code"] = 1
    elif kind == "worker-bool":
        run["exit_code"] = False
    elif kind == "not-graceful":
        run["graceful"] = False
    elif kind == "duplicate-birth":
        r["source_runs"][1].update(pid=run["pid"], process_identity=run["process_identity"])
    elif kind == "duplicate-run":
        r["source_runs"][1]["scan"]["run_id"] = run["scan"]["run_id"]
    elif kind == "stdout":
        run["stdout"] = {"bytes": 1, "sha256": sha(b"x")}
    elif kind == "log-hash":
        run["stderr"]["sha256"] = "a" * 64
    elif kind == "scan":
        run["scan"]["records"]["unknown"] = "returned"
    elif kind == "source-budget":
        run["started_at"] = clock(-100)
    elif kind == "target-budget":
        r["target_wait"]["budget_seconds"] = 1051
    elif kind == "target-not-due":
        r["target_wait"]["finished_at"] = clock(900)
    elif kind == "old-native":
        r["product_backup"]["native_results"][0]["witness"] = "independent_os_birth"
    elif kind == "native-bool":
        r["product_backup"]["native_results"][0]["exit_code"] = False
    elif kind == "services":
        r["product_backup"]["restored"]["services_started"] = True
    elif kind == "product-cleanup":
        r["product_backup"]["cleanup"]["marker"] = "foreign"
    elif kind == "verification":
        r["product_backup"]["restored"]["verification"]["table_count"] = 66
    elif kind == "delta":
        r["target_delta"]["jobs_rechecked"] = True
    elif kind == "pid-bool":
        run["pid"] = True
    write(e.directory / "receipt.json", r)
    with pytest.raises((runner.support.Rejected, ValueError)):
        runner.resources_from_xml(e.xml, set())


@pytest.mark.parametrize(
    "name",
    [
        "source-final.json",
        "target-before.json",
        "financial-restored-final.json",
        "processed-strategy.json",
        "restored-comparison.csv",
        "source-strategy.csv",
        "worker-target.log",
        "source-run/manifest.json",
        "target-run/manifest.json",
        "backups/" + "d" * 32 + "/database.dump",
    ],
)
def test_reopened_actual_bytes_not_planned_hashes(evidence, name):
    path = evidence.directory / name
    path.write_bytes(path.read_bytes() + b" ")
    # JSON whitespace preserves semantics; change one admitted field instead.
    if name in {"source-final.json", "target-before.json"}:
        value = json.loads(path.read_bytes())
        value["logical"]["table_0"]["count"] = 1
        write(path, value)
    elif name == "financial-restored-final.json":
        value = json.loads(path.read_bytes())
        value["financial"]["strategy"]["account"]["cash"] = "0"
        write(path, value)
    with pytest.raises((runner.support.Rejected, ValueError)):
        runner.resources_from_xml(evidence.xml, set())


@pytest.mark.parametrize(
    "field,value",
    [
        ("cash", "100000"),
        ("fees", "0"),
        ("frozen_cash", "1"),
        ("quantity", "901"),
        ("filled_quantity", "900"),
        ("cancelled_quantity", "0"),
        ("liquidity_cap", "900"),
        ("status", "filled"),
        ("positions", [{"quantity": "1800", "cost": "90090"}]),
    ],
)
def test_equal_old_full_fill_financial_snapshots_cannot_pass_partial_oracle(evidence, field, value):
    state = financial()
    account = state["financial"]["benchmark"]["account"]
    if field in account:
        account[field] = value
    else:
        account["orders"][0][field] = value
    for name in ("financial-source.json", "financial-restored-final.json"):
        write(evidence.directory / name, state)
    with pytest.raises(runner.support.Rejected):
        runner.resources_from_xml(evidence.xml, set())


def test_json_duplicate_keys_and_nonfinite_are_rejected(evidence):
    for raw in (b'{"a":1,"a":1}', b'{"a":NaN}'):
        with pytest.raises((runner.support.Rejected, ValueError)):
            runner._json(raw)
    e = evidence
    run = e.receipt["source_runs"][0]
    path = e.directory / "worker-source-1.log"
    raw = path.read_bytes().replace(b'"level": "INFO"', b'"level": "INFO", "level": "INFO"', 1)
    path.write_bytes(raw)
    run["stderr"].update(info(raw))
    write(e.directory / "receipt.json", e.receipt)
    with pytest.raises(runner.support.Rejected):
        runner.resources_from_xml(e.xml, set())


def test_target_delta_recomputed_from_reopened_operations(evidence, monkeypatch):
    monkeypatch.setattr(runner, "_restore_oracle", lambda *a, **k: {"different": True})
    with pytest.raises(runner.support.Rejected):
        runner.resources_from_xml(evidence.xml, set())


@pytest.mark.parametrize("kind", ["duplicate-health", "bad-health", "missing-file"])
def test_health_identity_must_come_from_unique_original_todo(evidence, kind):
    path = evidence.directory / "target-startup-operations.json"
    value = json.loads(path.read_bytes())
    if kind == "duplicate-health":
        value["tables"]["procrastinate_jobs"] *= 2
    elif kind == "bad-health":
        row = json.loads(value["tables"]["procrastinate_jobs"][0])
        row["args"]["check_id"] = "not-a-uuid"
        value["tables"]["procrastinate_jobs"][0] = json.dumps(row, sort_keys=True)
    else:
        path.unlink()
    if kind != "missing-file":
        write(path, value)
    with pytest.raises((runner.support.Rejected, FileNotFoundError)):
        runner.resources_from_xml(evidence.xml, set())


@pytest.mark.parametrize(
    "kind",
    [
        "malformed",
        "duplicate-key",
        "nested-duplicate-key",
        "nonfinite",
        "null",
        "list",
        "scalar",
        "direct-object",
        "unknown-row",
        "unknown-field",
        "missing-field",
        "bad-args",
        "bad-task-type",
        "outer-dict",
        "outer-string",
    ],
)
def test_original_pg_job_rows_fail_closed_before_oracle(evidence, kind):
    row = health_row()
    if kind == "malformed":
        raw = '{"broken":'
    elif kind == "duplicate-key":
        raw = json.dumps(row)[:-1] + ',"status":"todo"}'
    elif kind == "nested-duplicate-key":
        raw = json.dumps(row).replace('"args": {', '"args": {"check_id":"duplicate",')
    elif kind == "nonfinite":
        raw = json.dumps(row).replace('"priority": 0', '"priority": NaN')
    elif kind == "null":
        raw = "null"
    elif kind == "list":
        raw = "[]"
    elif kind == "scalar":
        raw = "1"
    elif kind == "direct-object":
        raw = row
    elif kind == "unknown-row":
        raw = '{"unknown":true}'
    else:
        if kind == "unknown-field":
            row["foreign"] = True
        elif kind == "missing-field":
            row.pop("task_name")
        elif kind == "bad-args":
            row["args"] = []
        elif kind == "bad-task-type":
            row["task_name"] = 1
        raw = json.dumps(row)
    rows = [raw]
    if kind == "outer-dict":
        rows = {"0": raw}
    elif kind == "outer-string":
        rows = raw
    path = evidence.directory / "target-startup-operations.json"
    write(path, {"tables": {"procrastinate_jobs": rows}})
    with pytest.raises(runner.support.Rejected):
        runner.resources_from_xml(evidence.xml, set())
    assert evidence.calls == []


def test_job_row_decoding_preserves_every_original_byte_and_nonhealth_row():
    first = health_row()
    first.update(
        id=1, task_name="simulation.confirm", status="succeeded", args={"run_id": "original"}
    )
    rows = [json.dumps(first, separators=(",", ":")), json.dumps(health_row(), indent=2)]
    original = deepcopy(rows)
    decoded = runner._job_rows(rows)
    assert decoded == [first, health_row()] and rows == original
    decoded[1]["args"]["check_id"] = "changed-copy"
    assert rows == original


@pytest.mark.parametrize("target", [False, True])
@pytest.mark.parametrize(
    "change",
    [
        {"oid": True},
        {"owner_oid": 0},
        {"owner": 10},
        {"system_identifier": 123},
        {"system_identifier": "0"},
        {"database": "laicai_daily"},
        {"marker": "foreign"},
        {"password": "PRIVATE"},
    ],
)
def test_six_identity_fields_are_not_coerced_or_adopted(target, change):
    value = identity(target)
    value.update(change)
    with pytest.raises(runner.support.Rejected):
        runner._identity(value, target=target)


@pytest.mark.parametrize(
    "row",
    [
        ("12345678901234567890", 10),
        ("other", 10),
        ("12345678901234567890", 11),
        (12345678901234567890, 10),
        ("12345678901234567890", True),
    ],
)
def test_actual_admin_system_and_role_must_pin_both_resources(row):
    queries = []
    connection = SimpleNamespace(
        execute=lambda sql: queries.append(sql) or SimpleNamespace(fetchone=lambda: row)
    )
    if row == (identity()["system_identifier"], 10):
        runner._cluster_membership(connection, [identity(), identity(True)])
    else:
        with pytest.raises(runner.support.Rejected):
            runner._cluster_membership(connection, [identity(), identity(True)])
    assert "pg_control_system()" in queries[0] and "current_user" in queries[0]


@pytest.mark.parametrize("family", [socket.AF_INET, socket.AF_INET6])
def test_all_tcp_states_gate_precedes_bind(monkeypatch, family):
    monkeypatch.setattr(runner, "_tcp_rows", lambda selected: [15432] if selected == family else [])
    monkeypatch.setattr(runner.support, "port_free", lambda: pytest.fail("must not bind occupant"))
    with pytest.raises(runner.support.Rejected):
        runner.port_free()


def test_endpoint_source_inventory_includes_new_parent_test_and_all_python(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "ROOT", tmp_path)
    for name in (
        "scripts/accept_current_worker_partial_backup_pg.py",
        "scripts/test_accept_current_worker_partial_backup_pg.py",
        "backend/src/a.py",
        "backend/migrations/a.py",
        "backend/tests/a.py",
        "scripts/a.py",
        "artifacts/not_source.py",
    ):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"# pure\n")
    initial = runner.source_manifest()
    assert len(initial) == 6 and "artifacts/not_source.py" not in initial
    (tmp_path / "backend/tests/a.py").write_bytes(b"# changed\n")
    assert runner.source_manifest() != initial


@pytest.mark.parametrize(
    "args,code", [([], 2), (["--help"], 0), (["--run", "extra"], 2), (["--force"], 2)]
)
def test_no_exact_run_allocates_nothing(monkeypatch, capsys, args, code):
    monkeypatch.setattr(runner, "run", lambda: pytest.fail("no resources"))
    assert runner.main(args) == code
    assert "PRIVATE" not in capsys.readouterr().out


def test_unknown_exception_never_echoes_secret(monkeypatch, capsys):
    def fail():
        raise KeyboardInterrupt("PRIVATE password")

    monkeypatch.setattr(runner, "run", fail)
    assert runner.main(["--run"]) == 3
    assert json.loads(capsys.readouterr().out) == {
        "status": "unknown",
        "reason_code": runner.UNKNOWN,
    }


@pytest.fixture
def lifecycle(tmp_path, monkeypatch):
    for key in list(runner.os.environ):
        if key.upper().startswith("PG"):
            monkeypatch.delenv(key)
    root = tmp_path / "repo"
    artifacts = root / "artifacts"
    artifacts.mkdir(parents=True)
    bin_dir = root / "bin"
    bin_dir.mkdir()
    for name in ("initdb.exe", "postgres.exe", "pg_ctl.exe"):
        (bin_dir / name).touch()
    python = root / "python.exe"
    python.touch()
    monkeypatch.setattr(runner, "ROOT", root)
    monkeypatch.setattr(runner, "ARTIFACTS", artifacts)
    monkeypatch.setattr(runner, "BIN", bin_dir)
    monkeypatch.setattr(runner, "PYTHON", python)
    calls = []
    controls = {
        "pytest": 0,
        "pg_ctl": 0,
        "change_source": False,
        "evidence": False,
        "native": False,
        "membership": False,
        "absent": False,
    }
    monkeypatch.setattr(runner, "port_free", lambda: calls.append("port-free"))
    monkeypatch.setattr(runner.private, "_private_container", lambda path: path.mkdir())
    count = 0

    def manifest():
        nonlocal count
        count += 1
        calls.append("manifest")
        return {"source.py": "changed" if count > 1 and controls["change_source"] else "same"}

    monkeypatch.setattr(runner, "source_manifest", manifest)

    def spawn(command, env):
        kind = "pytest" if command[0] == str(python) else Path(command[0]).stem
        calls.append(("spawn", kind, command, dict(env)))
        if kind == "initdb":
            Path(command[command.index("-D") + 1]).mkdir()

        def wait(*, timeout):
            calls.append(("wait", kind, timeout))
            result = controls.get(kind, 0)
            if isinstance(result, BaseException):
                raise result
            return result

        return SimpleNamespace(pid=100 + len(calls), wait=wait)

    monkeypatch.setattr(runner.support, "spawn", spawn)
    monkeypatch.setattr(runner.support, "ready", lambda *a: {"datadir": "owned"})
    monkeypatch.setattr(
        runner.support,
        "connect",
        lambda password: nullcontext(
            SimpleNamespace(
                execute=lambda sql: SimpleNamespace(
                    fetchone=lambda: (identity()["system_identifier"], 10)
                )
            )
        ),
    )
    monkeypatch.setattr(runner.support, "identity", lambda *a: calls.append("actual-identity"))
    monkeypatch.setattr(
        runner.support, "catalog", lambda *a: ["postgres", "template0", "template1"]
    )

    def absent(*args):
        calls.append("actual-absent")
        if controls["absent"]:
            raise runner.support.Rejected()

    monkeypatch.setattr(runner.support, "absent", absent)
    original_membership = runner._cluster_membership

    def membership(*args):
        calls.append("actual-membership")
        if controls["membership"]:
            raise runner.support.Rejected()
        return original_membership(*args)

    monkeypatch.setattr(runner, "_cluster_membership", membership)

    def resources(*args):
        if controls["evidence"]:
            raise runner.support.Rejected()
        return [
            {"directory": str(artifacts / "new-case"), **identity(target)}
            for target in (False, True)
        ]

    monkeypatch.setattr(runner, "resources_from_xml", resources)

    def exits(*args):
        if controls["native"]:
            raise runner.support.Rejected()
        return [{"state": "absent"}] * 4

    monkeypatch.setattr(runner, "worker_native_exits", exits)

    def receipt():
        output = next(artifacts.iterdir())
        return output, json.loads((output / "receipt.json").read_bytes())

    return SimpleNamespace(calls=calls, controls=controls, receipt=receipt)


def test_original_native_exits_absence_and_source_gate_precede_smart_stop(lifecycle, capsys):
    e = lifecycle
    assert runner.run() == 0
    output, receipt = e.receipt()
    assert receipt["status"] == "passed" and receipt["cleanup_confirmed"] is True
    assert not (output / "initdb-password.tmp").exists()
    spawns = [entry for entry in e.calls if isinstance(entry, tuple) and entry[0] == "spawn"]
    assert [entry[1] for entry in spawns] == ["initdb", "postgres", "pytest", "pg_ctl"]
    test = spawns[2]
    assert runner.TEST in test[2] and ("wait", "pytest", 1500) in e.calls
    assert test[3]["LAICAI_CURRENT_WORKER_PARTIAL_BACKUP_ACCEPTANCE"] == "1"
    assert test[3]["LAICAI_E2E_DATABASE_ISOLATED"] == "1"
    assert test[3]["LAICAI_CURRENT_WORKER_PARTIAL_BACKUP_TEST_ADMIN_URL"].endswith(
        "@127.0.0.1:15432/laicai_test_partial_backup_admin"
    )
    assert spawns[-1][2][-6:] == ["-m", "smart", "-w", "-t", "10", "stop"]
    stop_index = e.calls.index(spawns[-1])
    assert len([entry for entry in e.calls[:stop_index] if entry == "manifest"]) == 2
    assert len([entry for entry in e.calls[:stop_index] if entry == "actual-membership"]) == 2
    assert len([entry for entry in e.calls[:stop_index] if entry == "actual-absent"]) == 2
    assert set(json.loads(capsys.readouterr().out)) == {"status", "reason_code", "directory"}


@pytest.mark.parametrize(
    "kind",
    [
        "pytest-nonzero",
        "pytest-unknown",
        "evidence",
        "native",
        "membership",
        "absent",
        "change_source",
    ],
)
def test_unknown_never_stops_cluster_or_removes_private_credential(lifecycle, kind):
    e = lifecycle
    if kind == "pytest-nonzero":
        e.controls["pytest"] = 1
    elif kind == "pytest-unknown":
        e.controls["pytest"] = TimeoutError("PRIVATE")
    else:
        e.controls[kind] = True
    assert runner.run() == 3
    output, receipt = e.receipt()
    assert receipt["status"] == "unknown" and receipt["reason_code"] == runner.UNKNOWN
    assert receipt["cleanup_confirmed"] is False and receipt["credential_file_retained"] is True
    assert (output / "initdb-password.tmp").is_file()
    assert not any(
        isinstance(entry, tuple) and entry[:2] == ("spawn", "pg_ctl") for entry in e.calls
    )
    assert "PRIVATE" not in (output / "receipt.json").read_text()


def test_unknown_smartstop_retains_credential_and_no_kill_fallback(lifecycle):
    lifecycle.controls["pg_ctl"] = TimeoutError("PRIVATE")
    assert runner.run() == 3
    output, receipt = lifecycle.receipt()
    assert receipt["cleanup_confirmed"] is False and (output / "initdb-password.tmp").exists()
    assert not any(
        isinstance(entry, tuple) and entry[:2] == ("wait", "postgres") for entry in lifecycle.calls
    )


def test_worker_exit_reads_only_original_four_births(evidence, monkeypatch):
    calls = []
    monkeypatch.setattr(
        runner, "_native_exit", lambda birth: calls.append(birth) or {**birth, "state": "absent"}
    )
    assert len(runner.worker_native_exits(evidence.directory)) == 4
    assert calls == [
        r["process_identity"]
        for r in [*evidence.receipt["source_runs"], evidence.receipt["target_run"]]
    ]


def test_tcp_native_table_reads_all_local_ports_not_remote_port(monkeypatch):
    class Call:
        def __call__(self, buffer, size, ordered, family, kind, reserved):
            assert kind == 5 and reserved == 0
            width, offset = (24, 8) if family == socket.AF_INET else (56, 20)
            raw = bytearray(4 + width)
            raw[:4] = (1).to_bytes(4, "little")
            raw[4 + offset : 8 + offset] = socket.htons(15432).to_bytes(4, "little")
            size._obj.value = len(raw)
            if buffer is None:
                return 122
            ctypes.memmove(buffer, bytes(raw), len(raw))
            return 0

    monkeypatch.setattr(
        runner.ctypes, "WinDLL", lambda *a, **k: SimpleNamespace(GetExtendedTcpTable=Call())
    )
    assert runner._tcp_rows(socket.AF_INET) == [15432]
    assert runner._tcp_rows(socket.AF_INET6) == [15432]
