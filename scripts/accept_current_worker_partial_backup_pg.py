"""One new private PG17 cluster for current partial product restore acceptance.

Only --run allocates. Original test/Worker exits, reopened originals and both
owned names/OIDs/sessions must be confirmed before smart shutdown. Unknowns
retain the cluster, private password file and original evidence; never kill,
force-disconnect, adopt a listener or retry a retained database.
"""

import ctypes
import hashlib
import json
import os
import re
import secrets
import socket
import sys
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import uuid4
from xml.etree import ElementTree

import accept_fund_cash_recovery_pg as support
import accept_local_backup_pg as private

ROOT, ARTIFACTS, BIN, PYTHON = support.ROOT, support.ARTIFACTS, support.BIN, support.PYTHON
SCHEMA = "0046_forward_simulation"
CONTRACT = "current-worker-partial-backup-cluster/v1"
CASE_CONTRACT = "current-worker-partial-backup-acceptance/v1"
UNKNOWN = "CURRENT_PARTIAL_BACKUP_CLUSTER_OUTCOME_UNCONFIRMED"
CASE = "test_current_partial_finance_product_restore_and_natural_once_recheck"
TEST = "backend/tests/test_current_worker_partial_backup_pg.py::" + CASE
TEST_SECONDS = 1500
EMPTY_HASH = hashlib.sha256(b"").hexdigest()
HASH = re.compile(r"[0-9a-f]{64}\Z", re.ASCII)
IDENTITY_KEYS = {"database", "oid", "owner", "owner_oid", "marker", "system_identifier"}
SCOPE = {
    "synthetic_test": True,
    "product_backup_restore": True,
    "normal_once_worker": True,
    "continuous_worker": False,
    "tcp_api": False,
    "browser": False,
    "real_permissions": False,
}
ARCHIVE_NAMES = {
    "database.dump",
    "application.zip",
    "configuration.json",
    "logical.json",
    "started.json",
    "manifest.json",
}
WORKER_KEYS = {
    "contract",
    "status",
    "graceful",
    "process_identity",
    "pid",
    "exit_code",
    "started_at",
    "finished_at",
    "manifest_sha256",
    "stdout",
    "stderr",
    "events",
    "scan",
}
COVERAGE = {
    "market_collection",
    "registered_observation",
    "market_research",
    "fund_distributions",
    "fund_profiles",
    "fund_cash_sources",
    "stock_profiles",
    "stock_daily",
    "backtest",
    "prediction",
    "corporate_action",
    "account_valuation",
    "account_comparison",
    "decision_window",
    "order_confirmation",
}


def _require(condition):
    if not condition:
        raise support.Rejected()


def _clock(value):
    _require(
        type(value) is str
        and re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?\+00:00", value
        )
        is not None
    )
    return datetime.fromisoformat(value)


def _digest(value, *, ascii=True):
    return hashlib.sha256(
        json.dumps(
            value, sort_keys=True, separators=(",", ":"), ensure_ascii=ascii, allow_nan=False
        ).encode()
    ).hexdigest()


def _json(raw):
    def pairs(items):
        result = {}
        for key, value in items:
            _require(key not in result)
            result[key] = value
        return result

    def invalid(_):
        raise support.Rejected()

    return json.loads(raw, object_pairs_hook=pairs, parse_constant=invalid)


def _read(path, limit=16 * 1024 * 1024):
    _path(path)
    return _json(support.read_raw(path, limit))


def _path(path, *, parent=None):
    _require(isinstance(path, Path) and path.is_absolute() and ".." not in path.parts)
    _require(not any(p.is_symlink() or p.is_junction() for p in (path, *path.parents)))
    _require(path.exists())
    if parent is not None:
        _require(path.parent == parent)
    return path


def source_manifest():
    """Both endpoint inventories include every runtime/migration/test/script Python file."""
    paths = {
        path
        for folder in ("backend/src", "backend/migrations", "backend/tests", "scripts")
        for path in (ROOT / folder).rglob("*.py")
    }
    _require(
        {
            ROOT / "scripts/accept_current_worker_partial_backup_pg.py",
            ROOT / "scripts/test_accept_current_worker_partial_backup_pg.py",
        }
        <= paths
    )
    result = {}
    for path in sorted(paths):
        _path(path)
        result[path.relative_to(ROOT).as_posix()] = hashlib.sha256(
            support.read_raw(path, 4 * 1024 * 1024)
        ).hexdigest()
    return result


def _tcp_rows(family):
    """All Windows TCP states, including TIME_WAIT; no shell/process or listener-only query."""
    _require(sys.platform == "win32" and family in (socket.AF_INET, socket.AF_INET6))
    from ctypes import wintypes

    function = ctypes.WinDLL("iphlpapi", use_last_error=True).GetExtendedTcpTable
    function.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(wintypes.ULONG),
        wintypes.BOOL,
        wintypes.ULONG,
        wintypes.ULONG,
        wintypes.ULONG,
    ]
    function.restype = wintypes.DWORD
    size = wintypes.ULONG()
    _require(function(None, ctypes.byref(size), False, family, 5, 0) == 122)
    _require(4 <= size.value <= 1024 * 1024)
    buffer = ctypes.create_string_buffer(size.value)
    _require(function(buffer, ctypes.byref(size), False, family, 5, 0) == 0)
    raw = buffer.raw[: size.value]
    count = int.from_bytes(raw[:4], "little")
    width, local = (24, 8) if family == socket.AF_INET else (56, 20)
    _require(4 + count * width <= len(raw))
    return [
        (
            socket.ntohs(
                int.from_bytes(raw[4 + i * width + offset : 8 + i * width + offset], "little")
                & 65535
            )
        )
        for i in range(count)
        for offset in (local,)
    ]


def port_free():
    _require(
        all(support.PORT not in _tcp_rows(family) for family in (socket.AF_INET, socket.AF_INET6))
    )
    support.port_free()


def _identity(value, *, target):
    _require(type(value) is dict and set(value) == IDENTITY_KEYS)
    _require(value["owner"] == "laicai" and type(value["owner"]) is str)
    _require(
        all(type(value[key]) is int and 0 < value[key] < 2**32 for key in ("oid", "owner_oid"))
    )
    _require(
        type(value["system_identifier"]) is str
        and re.fullmatch(r"[1-9][0-9]{0,19}", value["system_identifier"]) is not None
        and int(value["system_identifier"]) < 2**64
    )
    _require(type(value["database"]) is str and type(value["marker"]) is str)
    if target:
        match = re.fullmatch(r"laicai_test_restore_([0-9a-f]{32})", value["database"])
        _require(match is not None and value["marker"] == "laicai-local-backup-restore:" + match[1])
    else:
        _require(
            re.fullmatch(r"laicai_test_process_[0-9a-f]{32}", value["database"]) is not None
            and re.fullmatch(r"laicai-process-smoke-owner:[0-9a-f]{32}", value["marker"])
            is not None
        )
    return dict(value)


def _catalog(value):
    _require(type(value) is dict and set(value) == {"logical", "protection_and_sequences"})
    logical, guard = value["logical"], value["protection_and_sequences"]
    _require(
        type(logical) is dict
        and len(logical) == 70
        and {"schema", "alembic_version"} <= logical.keys()
    )
    _require(
        type(guard) is dict
        and guard.get("schema_revision") == SCHEMA
        and type(guard.get("table_count")) is int
        and guard["table_count"] == 69
    )
    for key, count in (("triggers", 106), ("sequences", 13)):
        part = guard[key]
        _require(
            type(part) is dict
            and set(part) == {"count", "sha256", "items"}
            and type(part["count"]) is int
            and part["count"] == count
            and type(part["items"]) is list
            and len(part["items"]) == count
            and part["sha256"] == _digest(part["items"])
        )
        if key == "triggers":
            _require(
                all(type(item) is dict and item.get("enabled") == "O" for item in part["items"])
            )
    return value


def _worker(directory, run, name, manifest_path):
    _require(
        type(run) is dict
        and set(run) == WORKER_KEYS
        and run["contract"] == "current-worker-partial-once/v1"
        and run["status"] == "drained"
        and run["graceful"] is True
        and type(run["exit_code"]) is int
        and run["exit_code"] == 0
        and type(run["pid"]) is int
        and 0 < run["pid"] < 2**32
    )
    start, finish = _clock(run["started_at"]), _clock(run["finished_at"])
    _require(start <= finish)
    birth = run["process_identity"]
    _require(
        type(birth) is dict
        and set(birth) == {"pid", "created_at_ticks", "witness"}
        and birth["pid"] == run["pid"]
        and type(birth["pid"]) is int
        and birth["witness"] == "original_windows_process_handle"
        and type(birth["created_at_ticks"]) is str
        and re.fullmatch(r"[1-9][0-9]{0,19}", birth["created_at_ticks"]) is not None
        and int(birth["created_at_ticks"]) < 2**64
    )
    _require(
        run["stdout"] == {"bytes": 0, "sha256": EMPTY_HASH} and type(run["stdout"]["bytes"]) is int
    )
    stderr = run["stderr"]
    path = _path(directory / name, parent=directory)
    _require(
        type(stderr) is dict
        and set(stderr) == {"path", "bytes", "sha256"}
        and stderr["path"] == str(path)
        and type(stderr["bytes"]) is int
    )
    raw = support.read_raw(path, 1024 * 1024)
    _require(stderr["bytes"] == len(raw) and stderr["sha256"] == hashlib.sha256(raw).hexdigest())
    events = [_json(line) for line in raw.splitlines()]
    _require(events == run["events"] and type(run["events"]) is list)
    previous = start
    for event in events:
        _require(
            type(event) is dict
            and set(event) == {"time", "level", "event"}
            and event["event"] in {"worker_started", "worker_stopped", "process_diagnostic"}
            and event["level"] in {"INFO", "WARNING", "ERROR", "CRITICAL"}
        )
        instant = _clock(event["time"])
        _require(previous <= instant <= finish)
        previous = instant
    _require(
        [e["event"] for e in events if e["event"] != "process_diagnostic"]
        == ["worker_started", "worker_stopped"]
    )
    for event in events:
        if event["event"] != "process_diagnostic":
            _require(event["level"] == "INFO")
    manifest_path = _path(manifest_path)
    _require(
        run["manifest_sha256"]
        == hashlib.sha256(support.read_raw(manifest_path, 256 * 1024)).hexdigest()
    )
    scan = run["scan"]
    _require(
        type(scan) is dict
        and set(scan) == {"run_id", "cycle", "records"}
        and type(scan["cycle"]) is int
        and scan["cycle"] == 1
        and type(scan["run_id"]) is str
        and re.fullmatch(r"[0-9a-f]{32}", scan["run_id"]) is not None
        and type(scan["records"]) is dict
        and set(scan["records"]) == COVERAGE
    )
    _require(
        all(
            value
            == (
                "disabled"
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
            )
            for key, value in scan["records"].items()
        )
    )
    return (run["pid"], birth["created_at_ticks"]), scan["run_id"]


def _exports(directory, state):
    _require(type(state) is dict and state.get("contract") == "current-worker-partial-checks/v1")
    # Independent partial-fill constants distinguish this case from full-fill
    # archives even if every restored byte is internally self-consistent.
    for role, expected in (
        ("strategy", ("70240", "30", "600", "30030", "300", "300", "0", "filled")),
        ("benchmark", ("50400", "50", "1000", "50050", "900", "500", "400", "partial_cancelled")),
    ):
        account = state["financial"][role]["account"]
        cash, fee, quantity, cost, request, fill, cancelled, status = expected
        orders = account["orders"]
        _require(
            Decimal(account["cash"]) == Decimal(cash)
            and Decimal(account["fees"]) == Decimal(fee)
            and Decimal(account["frozen_cash"]) == 0
            and sum((Decimal(p["quantity"]) for p in account["positions"]), Decimal(0))
            == Decimal(quantity)
            and sum((Decimal(p["cost"]) for p in account["positions"]), Decimal(0)) == Decimal(cost)
            and len(orders) == 1
            and orders[0]["status"] == status
            and Decimal(orders[0]["quantity"]) == Decimal(request)
            and Decimal(orders[0]["filled_quantity"]) == Decimal(fill)
            and Decimal(orders[0]["cancelled_quantity"]) == Decimal(cancelled)
            and Decimal(orders[0]["liquidity_cap"]) == 500
            and Decimal(orders[0]["execution_price"]) == 100
        )
    for family in ("strategy", "comparison"):
        for kind in ("json", "csv"):
            expected = (
                state["financial"]["strategy"]["export_hashes"][kind]
                if family == "strategy"
                else state["comparison_export_hashes"][kind]
            )
            originals = []
            for prefix in ("source", "restored", "processed"):
                path = _path(directory / f"{prefix}-{family}.{kind}", parent=directory)
                raw = support.read_raw(path, 16 * 1024 * 1024)
                _require(hashlib.sha256(raw).hexdigest() == expected)
                originals.append(raw)
            _require(originals[0] == originals[1] == originals[2])


def _archive(directory, receipt, source, target):
    sys.path.insert(0, str(ROOT / "backend/src"))
    from laicai.platform.local_backup_contract import BackupManifest

    product = receipt["product_backup"]
    _require(
        type(product) is dict
        and product["contract"] == "current-worker-partial-product-backup/v1"
        and product["outcome_unconfirmed"] is False
        and product["restore_attempted"] is True
        and product["cleanup_attempted"] is True
        and product["cleanup"] == {"status": "removed", **target}
    )
    initialized, created, restored = (
        product["initialization"],
        product["created"],
        product["restored"],
    )
    _require(
        initialized["status"] == "initialized"
        and created["status"] == "created"
        and created["archive_verification"] == "toc_only"
        and created["retention"] == "confirmed"
        and type(created["removed_count"]) is int
        and created["removed_count"] == 0
    )
    backup_id = created["backup_id"]
    _require(type(backup_id) is str and re.fullmatch(r"[0-9a-f]{32}", backup_id) is not None)
    root = _path(directory / "backups", parent=directory)
    archive = _path(root / backup_id, parent=root)
    _require({p.name for p in archive.iterdir()} == ARCHIVE_NAMES)
    manifest_value = _read(archive / "manifest.json", 32768)
    manifest = BackupManifest.model_validate(manifest_value)
    _require(
        manifest.model_dump(mode="json")
        == manifest_value
        == _read(directory / "backup-manifest.json", 32768)
    )
    _require(
        manifest.backup_id == backup_id
        and manifest.root_id == initialized["root_id"]
        and manifest.reason == "manual"
        and manifest.source.schema_revision == SCHEMA
        and manifest.source.pg_server_version == 170011
    )
    _require(
        manifest.source.database_identity
        == _digest(
            {
                "contract": "local-backup-database-identity/v1",
                "system_identifier": source["system_identifier"],
                "oid": source["oid"],
                "name": source["database"],
            },
            ascii=False,
        )
        and manifest.source.role_identity
        == _digest(
            {"contract": "local-backup-role-identity/v1", "role": source["owner"]}, ascii=False
        )
    )
    recorded = receipt["archive_files"]
    _require(type(recorded) is dict and set(recorded) == ARCHIVE_NAMES)
    for name in ARCHIVE_NAMES:
        path = _path(archive / name, parent=archive)
        digest, size = hashlib.sha256(), 0
        with path.open("rb") as stream:
            while block := stream.read(1024 * 1024):
                size += len(block)
                _require(size <= 512 * 1024 * 1024)
                digest.update(block)
        _require(
            recorded[name] == {"bytes": size, "sha256": digest.hexdigest()}
            and type(recorded[name]["bytes"]) is int
            and size > 0
        )
    for key, name in (
        ("database", "database.dump"),
        ("application", "application.zip"),
        ("configuration", "configuration.json"),
        ("logical", "logical.json"),
    ):
        _require(getattr(manifest.files, key).model_dump() == recorded[name])
    _require(
        restored["contract"] == "local-backup-restore/v1"
        and restored["status"] == "restored_verified"
        and restored["backup_id"] == backup_id
        and restored["root_id"] == manifest.root_id
        and restored["database"] == target["database"]
        and type(restored["database_oid"]) is int
        and restored["database_oid"] == target["oid"]
        and restored["marker"] == target["marker"]
        and restored["target_retained"] is True
        and restored["services_started"] is False
    )
    restore_id = target["database"].removeprefix("laicai_test_restore_")
    _require(
        restored["restore_id"] == restore_id
        and product["planned_target"]
        == {"restore_id": restore_id, "database": target["database"], "marker": target["marker"]}
        and product["owned_target"]
        == {key: target[key] for key in ("database", "oid", "owner", "marker", "system_identifier")}
    )
    _require(_read(root / (".restore-" + restore_id) / "result.json", 32768) == restored)
    verification = restored["verification"]
    _require(
        verification
        == {
            "verified": True,
            "table_count": 69,
            "protection_count": 106,
            "sequence_count": 13,
            "logical_sha256": recorded["logical.json"]["sha256"],
        }
        and verification["verified"] is True
        and all(
            type(verification[key]) is int
            for key in ("table_count", "protection_count", "sequence_count")
        )
    )
    _require(_clock(restored["started_at"]) <= _clock(restored["completed_at"]))
    native = product["native_results"]
    _require(
        type(native) is list
        and [item["operation"] for item in native]
        == ["version", "version", "dump", "toc", "version", "version", "toc", "restore"]
        and [item["tool"] for item in native]
        == [
            "pg_dump",
            "pg_restore",
            "pg_dump",
            "pg_restore",
            "pg_dump",
            "pg_restore",
            "pg_restore",
            "pg_restore",
        ]
    )
    for item in native:
        _require(
            item["witness"] == "original_tool_result_not_independent_os_birth"
            and item["tool"] in {"pg_dump", "pg_restore"}
            and type(item["pid"]) is int
            and 0 < item["pid"] < 2**32
            and type(item["exit_code"]) is int
            and item["exit_code"] == 0
            and type(item["output_bytes"]) is int
            and 0 <= item["output_bytes"] <= 1024 * 1024
            and type(item["output_sha256"]) is str
            and HASH.fullmatch(item["output_sha256"]) is not None
            and item["version"] == ("17.11" if item["operation"] == "version" else None)
            and _clock(item["started_at"]) <= _clock(item["finished_at"])
        )


def _restore_oracle(*args, **kwargs):
    # This module's after_run is pure: no connection, process, provider or writer.
    for folder in ("backend/src", "backend/tests"):
        sys.path.insert(0, str(ROOT / folder))
    from current_worker_partial_restore_checks import after_run

    return after_run(*args, **kwargs)


def _job_rows(raw_rows):
    """Decode copies for health selection; keep original PG JSON row text sealed."""
    try:
        _require(type(raw_rows) is list and len(raw_rows) <= 1024)
        decoded = []
        names = {
            "id",
            "queue_name",
            "task_name",
            "priority",
            "lock",
            "queueing_lock",
            "args",
            "status",
            "scheduled_at",
            "attempts",
            "abort_requested",
            "worker_id",
        }
        for raw in raw_rows:
            _require(type(raw) is str and 0 < len(raw.encode("utf-8")) <= 256 * 1024)
            row = _json(raw)
            _require(
                type(row) is dict
                and set(row) == names
                and type(row["task_name"]) is str
                and type(row["status"]) is str
                and type(row["args"]) is dict
            )
            decoded.append(row)
        return decoded
    except (ValueError, TypeError, UnicodeError, RecursionError):
        raise support.Rejected() from None


def _target_delta(directory, receipt, descriptor, jobs, state, target):
    before = _read(directory / "target-startup-catalog.json")
    after = _read(directory / "target-final-catalog.json")
    old = _read(directory / "target-startup-operations.json")
    new = _read(directory / "target-final-operations.json")
    health = [
        row
        for row in _job_rows(old["tables"]["procrastinate_jobs"])
        if row["task_name"] == "platform.health_check" and row["status"] == "todo"
    ]
    _require(len(health) == 1 and set(health[0]["args"]) == {"check_id"})
    check_id = health[0]["args"]["check_id"]
    _require(
        type(check_id) is str
        and re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", check_id)
        is not None
    )
    actual = _restore_oracle(
        before,
        after,
        baseline_operations=old,
        after_operations=new,
        descriptor=descriptor,
        baseline_jobs=jobs,
        baseline_financial=state,
        target_started_at=receipt["target_run"]["started_at"],
        target_stopped_at=receipt["target_run"]["finished_at"],
        health_check_id=check_id,
        target_identity=target,
    )
    _require(actual == receipt["target_delta"])


def _evidence(directory, receipt):
    _require(
        type(receipt) is dict
        and receipt["contract"] == CASE_CONTRACT
        and receipt["status"] == "passed"
        and receipt["schema_revision"] == SCHEMA
        and receipt["source_cleanup_confirmed"] is True
        and receipt["target_cleanup_confirmed"] is True
        and receipt["daily_services_changed"] is False
        and receipt["scope"] == SCOPE
        and all(type(v) is bool for v in receipt["scope"].values())
    )
    start, finish = _clock(receipt["started_at"]), _clock(receipt["finished_at"])
    _require(start <= finish)
    source, target = (
        _identity(receipt["source_identity"], target=False),
        _identity(receipt["target_identity"], target=True),
    )
    _require(
        source["database"] != target["database"]
        and source["oid"] != target["oid"]
        and source["owner_oid"] == target["owner_oid"]
        and source["system_identifier"] == target["system_identifier"]
    )
    prefix = [
        _catalog(_read(directory / name))
        for name in ("source-before.json", "source-final.json", "target-before.json")
    ]
    _require(prefix[0] == prefix[1] == prefix[2])
    state = _read(directory / "financial-source.json")
    _require(state == _read(directory / "financial-restored-final.json"))
    _exports(directory, state)
    descriptor = _read(directory / "fixture.json")
    manifests = [
        _read(directory / kind / "manifest.json", 256 * 1024)
        for kind in ("source-run", "target-run")
    ]
    for i, manifest in enumerate(manifests):
        _require(
            type(manifest) is dict
            and set(manifest)
            == {
                "contract",
                "source_identity",
                "target_identity",
                "fixture",
                "financial_environment",
                "valuation_environment",
                "comparison_environment",
                "created_at",
            }
            and manifest["contract"] == CASE_CONTRACT
            and manifest["source_identity"] == source
            and manifest["target_identity"] == (None if i == 0 else target)
            and manifest["fixture"] == descriptor
            and descriptor["database"] == source["database"]
            and descriptor["schema_revision"] == SCHEMA
            and start <= _clock(manifest["created_at"]) <= finish
        )
    _require(
        all(
            manifests[0][key] == manifests[1][key]
            for key in (
                "fixture",
                "financial_environment",
                "valuation_environment",
                "comparison_environment",
            )
        )
    )
    runs = receipt["source_runs"]
    _require(type(runs) is list and len(runs) == 3)
    pairs = [
        _worker(directory, run, f"worker-source-{i}.log", directory / "source-run/manifest.json")
        for i, run in enumerate(runs, 1)
    ]
    pairs.append(
        _worker(
            directory,
            receipt["target_run"],
            "worker-target.log",
            directory / "target-run/manifest.json",
        )
    )
    _require(len({pair[0] for pair in pairs}) == 4 and len({pair[1] for pair in pairs}) == 4)
    all_runs = [*runs, receipt["target_run"]]
    _require(
        all(
            start <= _clock(run["started_at"]) <= _clock(run["finished_at"]) <= finish
            for run in all_runs
        )
    )
    _require(
        all(
            _clock(a["finished_at"]) <= _clock(b["started_at"])
            for a, b in zip(all_runs, all_runs[1:], strict=False)
        )
    )
    _require(
        (_clock(runs[-1]["finished_at"]) - _clock(runs[0]["started_at"])).total_seconds() <= 90
    )
    wait = receipt["target_wait"]
    _require(
        type(wait["budget_seconds"]) is int
        and wait["budget_seconds"] == 1050
        and _clock(wait["started_at"]) <= _clock(wait["finished_at"])
        and _clock(wait["original_max_due"])
        <= _clock(wait["finished_at"])
        <= _clock(receipt["target_run"]["started_at"])
        and (
            _clock(receipt["target_run"]["finished_at"]) - _clock(wait["started_at"])
        ).total_seconds()
        <= 1050
    )
    jobs = _read(directory / "original-financial-jobs.json")
    _require(set(jobs) == {"corporate", "valuation", "comparison"})
    records = [
        jobs[key][role] for key in ("corporate", "valuation") for role in ("strategy", "benchmark")
    ] + [jobs["comparison"]]
    _require(
        all(
            _clock(row["next_check_at"]) - _clock(row["last_checked_at"]) == timedelta(minutes=15)
            for row in records
        )
    )
    _require(
        max(_clock(row["next_check_at"]) for row in records) == _clock(wait["original_max_due"])
    )
    _require(
        receipt["target_delta"]["contract"] == "current-worker-partial-restore-checks/v1"
        and type(receipt["target_delta"]["jobs_rechecked"]) is int
        and receipt["target_delta"]["jobs_rechecked"] == 5
        and type(receipt["target_delta"]["new_action_receipts"]) is int
        and receipt["target_delta"]["new_action_receipts"] == 0
    )
    _target_delta(directory, receipt, descriptor, jobs, state, target)
    _archive(directory, receipt, source, target)
    return [source, target]


def resources_from_xml(path, previous):
    report = ElementTree.fromstring(support.read_raw(path, 4 * 1024 * 1024))
    cases, suites = list(report.iter("testcase")), list(report.iter("testsuite"))
    _require(
        len(cases) == len(suites) == 1
        and all(
            suites[0].get(key) == value
            for key, value in {"tests": "1", "failures": "0", "errors": "0", "skipped": "0"}.items()
        )
        and cases[0].get("name") == CASE
        and cases[0].get("classname") == "tests.test_current_worker_partial_backup_pg"
        and not any(list(report.iter(kind)) for kind in ("failure", "error", "skipped"))
    )
    paths = [
        item.get("value")
        for item in cases[0].findall("properties/property")
        if item.get("name") == "artifact_directory"
    ]
    _require(len(paths) == 1 and type(paths[0]) is str)
    directory = _path(Path(paths[0]))
    _require(
        directory.parent == ARTIFACTS
        and directory.name not in previous
        and re.fullmatch(r"current-worker-partial-backup-[0-9a-f]{32}", directory.name) is not None
    )
    return [
        {"directory": str(directory), **value}
        for value in _evidence(directory, _read(directory / "receipt.json"))
    ]


def _native_exit(birth):
    """Read only: absence or a terminal original birth, never act on a reused PID."""
    _require(sys.platform == "win32")
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    opened, closed = kernel.OpenProcess, kernel.CloseHandle
    opened.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    opened.restype = wintypes.HANDLE
    closed.argtypes, closed.restype = [wintypes.HANDLE], wintypes.BOOL
    handle = opened(0x1000 | 0x100000, False, birth["pid"])
    if not handle:
        _require(ctypes.get_last_error() == 87)
        return {**birth, "state": "absent"}
    try:
        times = kernel.GetProcessTimes
        times.argtypes = [wintypes.HANDLE, *([ctypes.POINTER(wintypes.FILETIME)] * 4)]
        times.restype = wintypes.BOOL
        values = [wintypes.FILETIME() for _ in range(4)]
        _require(bool(times(handle, *(ctypes.byref(value) for value in values))))
        ticks = (values[0].dwHighDateTime << 32) | values[0].dwLowDateTime
        if str(ticks) != birth["created_at_ticks"]:
            return {**birth, "state": "original_birth_absent_pid_reused"}
        exit_code = wintypes.DWORD()
        terminal = kernel.GetExitCodeProcess
        terminal.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        terminal.restype = wintypes.BOOL
        _require(bool(terminal(handle, ctypes.byref(exit_code))) and exit_code.value == 0)
        return {**birth, "state": "original_birth_exited_zero"}
    finally:
        _require(bool(closed(handle)))


def worker_native_exits(directory):
    receipt = _read(directory / "receipt.json")
    return [
        _native_exit(run["process_identity"])
        for run in [*receipt["source_runs"], receipt["target_run"]]
    ]


def _cluster_membership(connection, resources):
    system, owner = connection.execute(
        "SELECT (pg_control_system()).system_identifier::text,"
        "(SELECT oid::bigint FROM pg_roles WHERE rolname=current_user)"
    ).fetchone()
    _require(
        type(system) is str
        and type(owner) is int
        and all(
            item["system_identifier"] == system and item["owner_oid"] == owner for item in resources
        )
    )


def run():
    _require(not any(key.upper().startswith("PG") for key in os.environ))
    port_free()
    _require(
        sys.platform == "win32"
        and PYTHON.is_file()
        and all((BIN / name).is_file() for name in ("initdb.exe", "postgres.exe", "pg_ctl.exe"))
    )
    initial = source_manifest()
    output = ARTIFACTS / ("current-worker-partial-backup-cluster-" + uuid4().hex)
    private._private_container(output)
    data, pwfile = output / "data", output / "initdb-password.tmp"
    receipt = {
        "contract": CONTRACT,
        "status": "unknown",
        "reason_code": UNKNOWN,
        "directory": str(output),
        "data_directory": str(data),
        "started_at": support.stamp(),
        "schema_revision": SCHEMA,
        "processes": {},
        "stage": "initdb",
        "cluster_stopped": False,
        "cleanup_confirmed": False,
        "data_preserved": True,
        "planned_execution_scope": {
            **SCOPE,
            "source_worker_seconds": 90,
            "target_wait_and_worker_seconds": 1050,
            "pytest_seconds": TEST_SECONDS,
        },
    }
    support.write(output / "owner.json", {"directory": str(output), "created_at": support.stamp()})
    support.write(output / "source-initial.json", initial)
    password, env = secrets.token_hex(32), support.environment()
    baseline = resources = tests = server = None
    completed = False

    def start(name, command, child_env):
        child = support.spawn(command, child_env)
        receipt["processes"][name] = {
            "pid": child.pid,
            "started_at": support.stamp(),
            "exit_code": None,
        }
        return child

    def terminal(name, child, timeout):
        code = child.wait(timeout=timeout)
        _require(type(code) is int)
        receipt["processes"][name].update(exit_code=code, ended_at=support.stamp())
        return code

    try:
        with os.fdopen(
            os.open(pwfile, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w", encoding="ascii"
        ) as stream:
            stream.write(password + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        initdb = start(
            "initdb",
            [
                str(BIN / "initdb.exe"),
                "-D",
                str(data),
                "-U",
                "laicai",
                "--auth=scram-sha-256",
                "--pwfile",
                str(pwfile),
                "--encoding=UTF8",
                "--no-locale",
            ],
            env,
        )
        _require(
            terminal("initdb", initdb, 30) == 0
            and data.is_dir()
            and data.resolve().parent == output.resolve()
        )
        data = data.resolve(strict=True)
        port_free()
        receipt["stage"] = "postgres-readiness"
        server = start(
            "postgres",
            [
                str(BIN / "postgres.exe"),
                "-D",
                str(data),
                "-h",
                "127.0.0.1",
                "-p",
                str(support.PORT),
            ],
            env,
        )
        receipt["identity"] = support.ready(data, server, password)
        with support.connect(password) as connection:
            support.identity(connection, data, server)
            baseline = support.catalog(connection)
        receipt["system_databases_before"] = baseline
        receipt["stage"] = "pytest"
        previous = {path.name for path in ARTIFACTS.iterdir()}
        child_env = env.copy()
        child_env.update(
            LAICAI_CURRENT_WORKER_PARTIAL_BACKUP_ACCEPTANCE="1",
            LAICAI_E2E_DATABASE_ISOLATED="1",
            LAICAI_CURRENT_WORKER_PARTIAL_BACKUP_TEST_ADMIN_URL="postgresql+psycopg://laicai:"
            + password
            + "@127.0.0.1:15432/laicai_test_partial_backup_admin",
            PYTHONPATH=str(ROOT / "backend/src"),
        )
        tests = start(
            "pytest",
            [
                str(PYTHON),
                "-m",
                "pytest",
                TEST,
                "-q",
                "--tb=no",
                "--junitxml=" + str(output / "junit.xml"),
            ],
            child_env,
        )
        _require(terminal("pytest", tests, TEST_SECONDS) == 0)
        receipt["stage"] = "resource-verification"
        resources = resources_from_xml(output / "junit.xml", previous)
        receipt["resources"] = resources
        receipt["worker_exit_checks"] = worker_native_exits(Path(resources[0]["directory"]))
        _require(len(receipt["worker_exit_checks"]) == 4)
        with support.connect(password) as connection:
            support.identity(connection, data, server)
            _cluster_membership(connection, resources)
            support.absent(connection, resources)
            after = support.catalog(connection)
            _require(after == baseline)
        receipt.update(system_databases_after=after, owned_database_names_and_oids_absent=True)
        # This gate precedes shutdown/credential removal: changed source is an
        # unknown run whose new cluster and credential must remain recoverable.
        final = source_manifest()
        support.write(output / "source-final.json", final)
        receipt["source_endpoints_match"] = final == initial
        _require(receipt["source_endpoints_match"])
        completed = True
    except BaseException:
        pass
    finally:
        # A failed/missing original test exit or any evidence failure never permits shutdown.
        if completed and resources is not None and server is not None and baseline is not None:
            try:
                with support.connect(password) as connection:
                    support.identity(connection, data, server)
                    _cluster_membership(connection, resources)
                    support.absent(connection, resources)
                    _require(support.catalog(connection) == baseline)
                stop = start(
                    "pg_ctl",
                    [
                        str(BIN / "pg_ctl.exe"),
                        "-D",
                        str(data),
                        "-m",
                        "smart",
                        "-w",
                        "-t",
                        "10",
                        "stop",
                    ],
                    env,
                )
                _require(terminal("pg_ctl", stop, 10) == 0 and terminal("postgres", server, 5) == 0)
                port_free()
                receipt.update(cluster_stopped=True, cleanup_confirmed=True)
                _require(pwfile.resolve().parent == output.resolve())
                pwfile.unlink()
            except BaseException:
                pass
        receipt["credential_file_retained"] = pwfile.exists()
        receipt.setdefault("source_endpoints_match", False)
        if not (output / "source-final.json").exists():
            try:
                support.write(output / "source-final.json", source_manifest())
            except BaseException:
                pass
        if (
            completed
            and receipt["cleanup_confirmed"]
            and receipt["source_endpoints_match"]
            and not receipt["credential_file_retained"]
        ):
            receipt.update(status="passed", reason_code=None, stage="complete")
        receipt["finished_at"] = support.stamp()
        support.write(output / "receipt.json", receipt)
    print(json.dumps({key: receipt[key] for key in ("status", "reason_code", "directory")}))
    return 0 if receipt["status"] == "passed" else 3


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if args == ["--help"]:
        print(
            "Usage: python scripts/accept_current_worker_partial_backup_pg.py --run "
            "(new owned TEST cluster only)"
        )
        return 0
    if args != ["--run"]:
        print('{"status":"rejected","reason_code":"CURRENT_PARTIAL_BACKUP_RUN_REQUIRED"}')
        return 2
    try:
        return run()
    except BaseException:
        print(json.dumps({"status": "unknown", "reason_code": UNKNOWN}))
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
