"""One finite product backup/restore on a new private owned PG17 cluster.

No opt-in means no filesystem/database/process operation. Unknown outcomes
retain data and the private credential file; no port occupant is adopted.
"""

import hashlib
import json
import os
import re
import secrets
import sys
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4
from xml.etree import ElementTree

import accept_fund_cash_recovery_pg as support
import accept_security_audit_pg as source_support

ROOT, ARTIFACTS, BIN, PYTHON = support.ROOT, support.ARTIFACTS, support.BIN, support.PYTHON
SCHEMA = "0046_forward_simulation"
UNKNOWN = "LOCAL_BACKUP_PG_OUTCOME_UNCONFIRMED"
CASE = "test_product_backup_and_new_empty_target_restore_preserve_nonempty_history"
TEST = "backend/tests/test_local_backup_pg.py::" + CASE


def source_manifest():
    result = source_support.source_manifest()
    for name in ("accept_local_backup_pg.py", "test_accept_local_backup_pg.py"):
        path = ROOT / "scripts" / name
        result[path.relative_to(ROOT).as_posix()] = hashlib.sha256(
            support.read_raw(path, 4 * 1024 * 1024)
        ).hexdigest()
    return dict(sorted(result.items()))


def _descriptor(value, *, target):
    if (
        type(value) is not dict
        or set(value)
        != {
            "database",
            "oid",
            "owner",
            "marker",
            "schema_revision",
            "table_count",
            "protection_count",
            "sequence_count",
        }
        or value["schema_revision"] != SCHEMA
        or any(
            type(value[key]) is not int or not 0 < value[key] < 2**32 for key in ("oid", "owner")
        )
        or any(
            type(value[key]) is not int or value[key] != count
            for key, count in (
                ("table_count", 69),
                ("protection_count", 106),
                ("sequence_count", 13),
            )
        )
        or type(value["database"]) is not str
        or re.fullmatch(
            r"laicai_test_restore_[0-9a-f]{32}" if target else r"laicai_test_process_[0-9a-f]{32}",
            value["database"],
        )
        is None
        or type(value["marker"]) is not str
        or re.fullmatch(
            r"laicai-local-backup-restore:[0-9a-f]{32}"
            if target
            else r"laicai-process-smoke-owner:[0-9a-f]{32}",
            value["marker"],
        )
        is None
    ):
        raise support.Rejected()
    return value


def _evidence(directory, receipt):
    snapshots = [
        support.read(directory / name, 4 * 1024 * 1024)
        for name in (
            "source-before.json",
            "source-after.json",
            "target-before.json",
            "target-after.json",
            "source-after-schema-cleanup.json",
            "target-after-session-guard.json",
        )
    ]
    if any(value != snapshots[0] for value in snapshots[1:]):
        raise support.Rejected()
    _seed_evidence(
        directory,
        support.read(directory / "migrated-before-seed.json", 4 * 1024 * 1024),
        snapshots[0],
    )
    types = [
        support.read(directory / name)
        for name in ("source-types-before.json", "target-types.json", "source-types-after.json")
    ]
    if (
        any(value != types[0] for value in types[1:])
        or type(types[0]) is not list
        or len(types[0]) != 3
        or {row[0] for row in types[0]}
        != {
            "procrastinate_job_status",
            "procrastinate_job_event_type",
            "procrastinate_job_to_defer_v1",
        }
    ):
        raise support.Rejected()
    value = snapshots[0]
    if type(value) is not dict or set(value) != {"logical", "protection_and_sequences"}:
        raise support.Rejected()
    proof = value["protection_and_sequences"]
    if (
        type(value["logical"]) is not dict
        or len(value["logical"]) != 70
        or value["logical"]["platform_security_audit_events"]["count"] != 2
        or proof["schema_revision"] != SCHEMA
        or proof["table_count"] != 69
        or any(item["enabled"] != "O" for item in proof["triggers"]["items"])
    ):
        raise support.Rejected()
    rejection = support.read(directory / "schema-rejection.json")
    if (
        rejection
        != {
            "contract": "local-backup-schema-rejection/v1",
            "schema": "pgx",
            "code": "LOCAL_BACKUP_DATABASE_SCHEMA_REJECTED",
            "actual_rejection": True,
        }
        or rejection.get("actual_rejection") is not True
    ):
        raise support.Rejected()
    for kind, count in (("triggers", 106), ("sequences", 13)):
        part = proof[kind]
        digest = hashlib.sha256(
            json.dumps(
                part["items"],
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=True,
                allow_nan=False,
            ).encode()
        ).hexdigest()
        if part["count"] != count or len(part["items"]) != count or digest != part["sha256"]:
            raise support.Rejected()
    if support.read(directory / "audit-source.json") != support.read(
        directory / "audit-target.json"
    ):
        raise support.Rejected()
    if (
        type(receipt) is not dict
        or receipt.get("contract") != "local-backup-pg/v1"
        or receipt.get("status") != "passed"
        or receipt.get("source_cleanup_confirmed") is not True
        or receipt.get("target_cleanup_confirmed") is not True
        or any(
            receipt.get(key) is not False for key in ("worker", "tcp_api", "sources", "scheduler")
        )
        or receipt.get("initialize", {}).get("status") != "initialized"
        or receipt.get("create", {}).get("status") != "created"
        or receipt.get("restore", {}).get("status") != "restored_verified"
        or "primary_failure" in receipt
        or receipt.get("cleanup_failures")
    ):
        raise support.Rejected()
    _phases(directory, receipt)
    backup_id = receipt["create"]["backup_id"]
    if type(backup_id) is not str or re.fullmatch(r"[0-9a-f]{32}", backup_id) is None:
        raise support.Rejected()
    archive = directory / "backups" / backup_id
    evidence = receipt.get("sealed_files")
    names = {
        "database.dump",
        "application.zip",
        "configuration.json",
        "logical.json",
        "started.json",
        "manifest.json",
    }
    if (
        type(evidence) is not dict
        or set(evidence) != names
        or {item.name for item in archive.iterdir()} != names
    ):
        raise support.Rejected()
    manifest = support.read(archive / "manifest.json")
    from laicai.platform.local_backup_contract import BackupManifest, RootDescriptor, utc_text

    admitted = BackupManifest.model_validate(manifest)
    root = RootDescriptor.model_validate(support.read(directory / "backups" / "root.json"))
    if manifest != support.read(directory / "backup-manifest.json"):
        raise support.Rejected()
    if (
        admitted.backup_id != backup_id
        or admitted.root_id != root.root_id
        or receipt["initialize"].get("root_id") != root.root_id
        or receipt["restore"].get("root_id") != root.root_id
        or support.read(archive / "started.json")
        != {
            "contract": "local-backup-start/v1",
            "root_id": root.root_id,
            "backup_id": backup_id,
            "reason": admitted.reason,
            "started_at": utc_text(admitted.started_at),
        }
        or receipt.get("backup_root") != str(directory / "backups")
        or receipt["restore"].get("backup_id") != backup_id
        or receipt["restore"].get("target_retained") is not True
        or receipt["restore"].get("services_started") is not False
    ):
        raise support.Rejected()
    for name, expected in evidence.items():
        path = archive / name
        if (
            path.is_symlink()
            or path.is_junction()
            or not path.is_file()
            or path.stat().st_nlink != 1
        ):
            raise support.Rejected()
        digest, size = hashlib.sha256(), 0
        with path.open("rb") as stream:
            while block := stream.read(65536):
                size += len(block)
                if size > 512 * 1024 * 1024:
                    raise support.Rejected()
                digest.update(block)
        if expected != {"bytes": size, "sha256": digest.hexdigest()}:
            raise support.Rejected()
    for key, name in (
        ("database", "database.dump"),
        ("application", "application.zip"),
        ("configuration", "configuration.json"),
        ("logical", "logical.json"),
    ):
        if manifest["files"][key] != evidence[name]:
            raise support.Rejected()
    _foreign_session_evidence(directory, receipt, admitted, archive)
    _native_evidence(directory, receipt)


def _foreign_session_evidence(directory, receipt, manifest, archive):
    from laicai.platform.local_backup_contract import canonical

    witness = support.read(directory / "foreign-session-rejection.json")
    target = support.read(directory / "target-resource.json")
    descriptor = {
        "database": target["database"],
        "oid": target["oid"],
        "owner": "laicai",
        "marker": target["marker"],
    }
    public_arguments = {
        "expected_source": manifest.source.model_dump(mode="json"),
        "expected_logical": support.read(archive / "logical.json", 4 * 1024 * 1024),
    }
    expected = hashlib.sha256(canonical(public_arguments)).hexdigest()
    verified = {
        "verified": True,
        "table_count": 69,
        "protection_count": 106,
        "sequence_count": 13,
        "logical_sha256": hashlib.sha256(
            canonical(public_arguments["expected_logical"])
        ).hexdigest(),
    }
    if (
        type(witness) is not dict
        or set(witness)
        != {
            "contract",
            "held_backend_pid",
            "rejection_code",
            "held_connection_closed",
            "rejected_descriptor",
            "retried_descriptor",
            "rejected_arguments_sha256",
            "retried_arguments_sha256",
            "verification_after_close",
        }
        or witness["contract"] != "local-backup-foreign-session/v1"
        or type(witness["held_backend_pid"]) is not int
        or not 0 < witness["held_backend_pid"] < 2**32
        or witness["rejection_code"] != "LOCAL_BACKUP_RESTORE_TARGET_REJECTED"
        or witness["held_connection_closed"] is not True
        or witness["rejected_descriptor"] != descriptor
        or witness["retried_descriptor"] != descriptor
        or witness["rejected_arguments_sha256"] != expected
        or witness["retried_arguments_sha256"] != expected
        or witness["verification_after_close"] != receipt["restore"]["verification"]
        or witness["verification_after_close"] != verified
        or witness["verification_after_close"].get("verified") is not True
        or any(
            type(witness["verification_after_close"].get(key)) is not int
            for key in ("table_count", "protection_count", "sequence_count")
        )
    ):
        raise support.Rejected()


def _seed_evidence(directory, before, after):
    changes = {"instruments": 1, "watchlist_items": 1, "platform_security_audit_events": 2}
    if (
        type(before) is not dict
        or set(before) != {"logical", "protection_and_sequences"}
        or before["protection_and_sequences"] != after["protection_and_sequences"]
        or type(before["logical"]) is not dict
        or set(before["logical"]) != set(after["logical"])
        or {name for name in before["logical"] if before["logical"][name] != after["logical"][name]}
        != set(changes)
    ):
        raise support.Rejected()
    rows = support.read(directory / "seed-evidence.json")
    if (
        type(rows) is not dict
        or set(rows) != {"contract", "scope", "instrument_id", "before", "after"}
        or rows["contract"] != "local-backup-seed/v1"
        or rows["scope"] != "synthetic_owned_test"
        or type(rows["instrument_id"]) is not str
        or re.fullmatch(r"TEST:LOCAL_BACKUP:[0-9a-f]{32}", rows["instrument_id"]) is None
        or any(
            type(rows[key]) is not dict or set(rows[key]) != set(changes)
            for key in ("before", "after")
        )
    ):
        raise support.Rejected()
    for name, increment in changes.items():
        counts = before["logical"][name]["count"], after["logical"][name]["count"]
        original, seeded = rows["before"][name], rows["after"][name]
        if (
            any(type(value) is not int or value < 0 for value in counts)
            or counts[1] != counts[0] + increment
            or type(original) is not list
            or type(seeded) is not list
            or (len(original), len(seeded)) != counts
        ):
            raise support.Rejected()
        key = "instrument_id" if name == "watchlist_items" else "id"
        old, new = ({row[key]: row for row in values} for values in (original, seeded))
        if (
            len(old) != len(original)
            or len(new) != len(seeded)
            or not all(new.get(identity) == row for identity, row in old.items())
            or len(set(new) - set(old)) != increment
        ):
            raise support.Rejected()
        if name != "platform_security_audit_events" and set(new) - set(old) != {
            rows["instrument_id"]
        }:
            raise support.Rejected()
    if (
        {row["id"] for row in rows["before"]["instruments"]} != {"XSHG:510300", "XSHG:600519"}
        or rows["before"]["watchlist_items"] != []
        or rows["before"]["platform_security_audit_events"] != []
    ):
        raise support.Rejected()


def _phases(directory, receipt):
    from laicai.platform.local_backup_contract import utc_clock

    expected = [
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
    values = receipt.get("phases")
    if (
        receipt.get("stage") != "complete"
        or type(values) is not list
        or len(values) != len(expected)
        or [value.get("stage") for value in values] != expected
    ):
        raise support.Rejected()
    previous = utc_clock(receipt["started_at"])
    for index, value in enumerate(values, 1):
        if (
            type(value) is not dict
            or set(value) != {"contract", "stage", "checked_at"}
            or value["contract"] != "local-backup-pg-phase/v1"
        ):
            raise support.Rejected()
        checked = utc_clock(value["checked_at"])
        if (
            checked < previous
            or checked > utc_clock(receipt["finished_at"])
            or value != support.read(directory / f"phase-{index:02d}.json")
        ):
            raise support.Rejected()
        previous = checked


def _native_evidence(directory, receipt):
    from laicai.platform.local_backup_contract import utc_clock

    raw = support.read_raw(directory / "native-results.json", 256 * 1024)
    if receipt.get("native_results") != {
        "bytes": len(raw),
        "sha256": hashlib.sha256(raw).hexdigest(),
    }:
        raise support.Rejected()
    values = support.read(directory / "native-results.json")
    if type(values) is not list or [value.get("operation") for value in values] != [
        "version",
        "version",
        "dump",
        "toc",
        "version",
        "version",
        "toc",
        "restore",
    ]:
        raise support.Rejected()
    if [value.get("tool") for value in values] != [
        "pg_dump",
        "pg_restore",
        "pg_dump",
        "pg_restore",
        "pg_dump",
        "pg_restore",
        "pg_restore",
        "pg_restore",
    ]:
        raise support.Rejected()
    for index, value in enumerate(values, 1):
        if (
            type(value) is not dict
            or set(value)
            != {
                "contract",
                "operation",
                "tool",
                "pid",
                "exit_code",
                "output_bytes",
                "output_sha256",
                "version",
                "started_at",
                "finished_at",
                "witness",
            }
            or value["contract"] != "local-backup-native-result/v1"
            or value["witness"] != "original_tool_result_not_independent_os_birth"
            or value["tool"] not in {"pg_dump", "pg_restore"}
            or type(value["pid"]) is not int
            or not 0 < value["pid"] < 2**32
            or type(value["exit_code"]) is not int
            or value["exit_code"] != 0
            or type(value["output_bytes"]) is not int
            or not 0 <= value["output_bytes"] <= 1024 * 1024
            or type(value["output_sha256"]) is not str
            or re.fullmatch(r"[0-9a-f]{64}", value["output_sha256"]) is None
            or utc_clock(value["started_at"]) > utc_clock(value["finished_at"])
            or value != support.read(directory / f"native-{index:02d}.json")
        ):
            raise support.Rejected()
        if value["operation"] == "version":
            if (
                type(value["version"]) is not str
                or re.fullmatch(r"17\.[0-9]{1,3}", value["version"]) is None
            ):
                raise support.Rejected()
        elif value["version"] is not None or (value["tool"] == "pg_dump") != (
            value["operation"] == "dump"
        ):
            raise support.Rejected()


def resources_from_xml(path, previous):
    report = ElementTree.fromstring(support.read_raw(path, 4 * 1024 * 1024))
    cases = list(report.iter("testcase"))
    suites = list(report.iter("testsuite"))
    if (
        len(cases) != 1
        or len(suites) != 1
        or any(
            suites[0].get(key) != count
            for key, count in (("tests", "1"), ("failures", "0"), ("errors", "0"), ("skipped", "0"))
        )
        or cases[0].get("name") != CASE
        or cases[0].get("classname") != "tests.test_local_backup_pg"
        or any(list(report.iter(kind)) for kind in ("failure", "error", "skipped"))
    ):
        raise support.Rejected()
    values = [
        item.get("value")
        for item in cases[0].findall("properties/property")
        if item.get("name") == "artifact_directory"
    ]
    if len(values) != 1:
        raise support.Rejected()
    directory = Path(values[0]).resolve(strict=True)
    if (
        directory.parent != ARTIFACTS.resolve()
        or directory.name in previous
        or re.fullmatch(r"local-backup-pg-[0-9a-f]{32}", directory.name) is None
    ):
        raise support.Rejected()
    resource = support.read(directory / "resource.json")
    if type(resource) is not dict or set(resource) != {"source", "target"}:
        raise support.Rejected()
    result = []
    for key in ("source", "target"):
        item = _descriptor(resource[key], target=key == "target")
        cleanup = support.read(directory / (key + "-cleanup.json"))
        if (
            cleanup != {**item, "owned_database_cleanup_confirmed": True}
            or cleanup.get("owned_database_cleanup_confirmed") is not True
        ):
            raise support.Rejected()
        result.append({"directory": str(directory), **item})
    if (
        len({item["database"] for item in result}) != 2
        or len({item["oid"] for item in result}) != 2
    ):
        raise support.Rejected()
    _evidence(directory, support.read(directory / "receipt.json"))
    return result


def _private_container(path):
    sys.path.insert(0, str(ROOT / "backend/src"))
    from laicai.platform.local_backup_files import open_root

    open_root(path, create=True, now=datetime.now(UTC))


def run():
    support.port_free()
    if (
        sys.platform != "win32"
        or not PYTHON.is_file()
        or any(not (BIN / name).is_file() for name in ("initdb.exe", "postgres.exe", "pg_ctl.exe"))
    ):
        raise support.Rejected()
    original = source_manifest()
    output = ARTIFACTS / ("local-backup-cluster-" + uuid4().hex)
    _private_container(output)
    data, pwfile = output / "data", output / "initdb-password.tmp"
    receipt = {
        "contract": "local-backup-cluster/v1",
        "status": "unknown",
        "reason_code": UNKNOWN,
        "started_at": support.stamp(),
        "directory": str(output),
        "data_directory": str(data),
        "schema_revision": SCHEMA,
        "processes": {},
        "stage": "initdb",
        "cluster_stopped": False,
        "cleanup_confirmed": False,
        "data_preserved": True,
        "planned_execution_scope": {
            "native_dump_restore": True,
            "worker": False,
            "tcp_api": False,
            "external_sources": False,
            "os_schedule": False,
        },
    }
    support.write(output / "owner.json", {"directory": str(output), "created_at": support.stamp()})
    support.write(output / "source-initial.json", original)
    password, env = secrets.token_hex(32), support.environment()
    for key in tuple(os.environ):
        if key.upper().startswith("PG"):
            os.environ.pop(key, None)
    initdb = server = tests = None
    baseline = resources = None
    completed = spawned = False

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
        if type(code) is not int:
            raise support.Rejected()
        receipt["processes"][name].update(exit_code=code, ended_at=support.stamp())
        return code

    try:
        descriptor = os.open(pwfile, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(descriptor, "w", encoding="ascii") as stream:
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
        if (
            terminal("initdb", initdb, 30) != 0
            or not data.is_dir()
            or data.resolve().parent != output.resolve()
        ):
            raise support.Rejected()
        data = data.resolve(strict=True)
        support.port_free()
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
            LAICAI_LOCAL_BACKUP_PG="1",
            LAICAI_E2E_DATABASE_ISOLATED="1",
            LAICAI_LOCAL_BACKUP_TEST_ADMIN_URL="postgresql+psycopg://laicai:"
            + password
            + "@127.0.0.1:15432/laicai_test_local_backup_admin",
            PYTHONPATH=str(ROOT / "backend/src"),
        )
        spawned = True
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
        code = terminal("pytest", tests, 300)
        receipt["stage"] = "resource-verification"
        resources = resources_from_xml(output / "junit.xml", previous)
        receipt["resources"] = resources
        if code != 0:
            raise support.Rejected()
        with support.connect(password) as connection:
            support.identity(connection, data, server)
            support.absent(connection, resources)
            after = support.catalog(connection)
            if after != baseline:
                raise support.Rejected()
        receipt["system_databases_after"] = after
        receipt["owned_database_names_and_oids_absent"] = True
        completed = True
    except BaseException:
        pass
    finally:
        if (
            server is not None
            and baseline is not None
            and (not spawned or (tests is not None and type(tests.poll()) is int))
        ):
            try:
                with support.connect(password) as connection:
                    support.identity(connection, data, server)
                    if support.catalog(connection) != baseline:
                        raise support.Rejected()
                    if resources is not None:
                        support.absent(connection, resources)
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
                if terminal("pg_ctl", stop, 10) != 0 or terminal("postgres", server, 5) != 0:
                    raise support.Rejected()
                support.port_free()
                receipt["cluster_stopped"] = True
                receipt["cleanup_confirmed"] = resources is not None
                if pwfile.resolve().parent != output.resolve():
                    raise support.Rejected()
                pwfile.unlink()
            except BaseException:
                pass
        receipt["credential_file_retained"] = pwfile.exists()
        receipt["source_endpoints_match"] = False
        try:
            final = source_manifest()
            support.write(output / "source-final.json", final)
            receipt["source_endpoints_match"] = final == original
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
        receipt["runner_sha256"] = hashlib.sha256(
            support.read_raw(Path(__file__), 1024 * 1024)
        ).hexdigest()
        receipt["support_sha256"] = hashlib.sha256(
            support.read_raw(Path(support.__file__), 1024 * 1024)
        ).hexdigest()
        support.write(output / "receipt.json", receipt)
    print(json.dumps({key: receipt[key] for key in ("status", "reason_code", "directory")}))
    return 0 if receipt["status"] == "passed" else 3


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if args == ["--help"]:
        print(
            "Usage: python scripts/accept_local_backup_pg.py --run "
            "(new owned TEST native backup/restore only)"
        )
        return 0
    if args != ["--run"]:
        print('{"status":"rejected","reason_code":"LOCAL_BACKUP_PG_RUN_REQUIRED"}')
        return 2
    try:
        return run()
    except BaseException:
        print(json.dumps({"status": "unknown", "reason_code": UNKNOWN}))
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
