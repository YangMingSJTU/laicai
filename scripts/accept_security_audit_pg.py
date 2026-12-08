"""Finite owned PG17 audit acceptance; no retained target or forced cleanup.

Only --run allocates. A child with unknown exit retains its resources. The
shared primitives identify exact process handles/data directories, not ports.
"""

import hashlib
import json
import os
import re
import secrets
import sys
from pathlib import Path
from uuid import uuid4
from xml.etree import ElementTree

import accept_fund_cash_recovery_pg as support

ROOT, ARTIFACTS, BIN, PYTHON = support.ROOT, support.ARTIFACTS, support.BIN, support.PYTHON
SCHEMA = "0046_forward_simulation"
UNKNOWN = "SECURITY_AUDIT_PG_OUTCOME_UNCONFIRMED"
CASES = {
    "test_current_schema_append_idempotency_rollback_and_timezone",
    "test_database_insert_guards_and_immutable_history",
    "test_append_lock_serializes_and_rollback_leaves_no_gap",
    "test_real_guard_capture_and_twenty_row_readonly_pagination",
}


def source_manifest():
    """Hash source inputs at both ends, not an inference of continuous immutability."""
    paths = {
        path
        for folder in ("backend/src", "backend/migrations", "backend/tests")
        for path in (ROOT / folder).rglob("*.py")
    }
    paths.update(
        ROOT / "scripts" / name
        for name in ("accept_security_audit_pg.py", "accept_fund_cash_recovery_pg.py")
    )
    result = {}
    for path in sorted(paths):
        with path.open("rb") as stream:
            raw = stream.read(4 * 1024 * 1024 + 1)
        if len(raw) > 4 * 1024 * 1024:
            raise support.Rejected()
        result[path.relative_to(ROOT).as_posix()] = hashlib.sha256(raw).hexdigest()
    return result


def resources_from_xml(path, previous):
    report = ElementTree.fromstring(support.read_raw(path, 4 * 1024 * 1024))
    cases = list(report.iter("testcase"))
    if (
        len(cases) != len(CASES)
        or {case.get("name") for case in cases} != CASES
        or any(list(report.iter(kind)) for kind in ("failure", "error", "skipped"))
        or any(case.get("classname") != "tests.test_security_audit_pg" for case in cases)
    ):
        raise support.Rejected()
    result = []
    for case in cases:
        properties = [
            item.get("value")
            for item in case.findall("properties/property")
            if item.get("name") == "artifact_directory"
        ]
        if len(properties) != 1:
            raise support.Rejected()
        directory = Path(properties[0]).resolve(strict=True)
        if (
            directory.parent != ARTIFACTS.resolve()
            or directory.name in previous
            or re.fullmatch(r"security-audit-pg-[0-9a-f]{32}", directory.name) is None
        ):
            raise support.Rejected()
        value = support.read(directory / "resource.json")
        cleanup = support.read(directory / "cleanup.json")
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
            or type(value["database"]) is not str
            or re.fullmatch(r"laicai_test_process_[0-9a-f]{32}", value["database"]) is None
            or any(
                type(value[key]) is not int or not 0 < value[key] < 2**32
                for key in ("oid", "owner")
            )
            or type(value["marker"]) is not str
            or re.fullmatch(r"laicai-process-smoke-owner:[0-9a-f]{32}", value["marker"]) is None
            or value["schema_revision"] != SCHEMA
            or any(
                type(value[key]) is not int
                for key in ("table_count", "protection_count", "sequence_count")
            )
            or tuple(value[key] for key in ("table_count", "protection_count", "sequence_count"))
            != (69, 106, 13)
            or cleanup != {**value, "owned_database_cleanup_confirmed": True}
            or cleanup.get("owned_database_cleanup_confirmed") is not True
        ):
            raise support.Rejected()
        result.append({"directory": str(directory), **value})
    if len({item["database"] for item in result}) != len(CASES) or len(
        {item["oid"] for item in result}
    ) != len(CASES):
        raise support.Rejected()
    return result


def run():
    support.port_free()
    if (
        sys.platform != "win32"
        or not PYTHON.is_file()
        or any(not (BIN / name).is_file() for name in ("initdb.exe", "postgres.exe", "pg_ctl.exe"))
    ):
        raise support.Rejected()
    original_sources = source_manifest()
    output = ARTIFACTS / ("security-audit-cluster-" + uuid4().hex)
    output.mkdir(exist_ok=False)
    data, pwfile = output / "data", output / "initdb-password.tmp"
    receipt = {
        "contract": "security-audit-cluster/v1",
        "status": "unknown",
        "reason_code": UNKNOWN,
        "started_at": support.stamp(),
        "directory": str(output),
        "data_directory": str(data),
        "schema_revision": SCHEMA,
        "stage": "initdb",
        "processes": {},
        "cluster_stopped": False,
        "cleanup_confirmed": False,
        "data_preserved": True,
        "planned_execution_scope": {
            "in_process_asgi": True,
            "tcp_api": False,
            "worker": False,
            "external_sources": False,
        },
    }
    support.write(output / "owner.json", {"directory": str(output), "created_at": support.stamp()})
    support.write(output / "source-initial.json", original_sources)
    password, env = secrets.token_hex(32), support.environment()
    for key in tuple(os.environ):
        if key.upper().startswith("PG"):
            os.environ.pop(key, None)
    initdb = server = tests = None
    baseline = resources = None
    spawned = completed = False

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
        receipt["processes"][name].update(exit_code=code, ended_at=support.stamp())
        return code

    try:
        try:
            with pwfile.open("x", encoding="ascii") as stream:
                stream.write(password + "\n")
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
            if terminal("initdb", initdb, 30) != 0:
                raise support.Rejected()
        finally:
            if initdb is not None and type(initdb.poll()) is int:
                if pwfile.resolve().parent != output.resolve():
                    raise support.Rejected()
                if pwfile.exists():
                    pwfile.unlink()
            receipt["credential_file_retained"] = pwfile.exists()
        if not data.is_dir() or data.resolve().parent != output.resolve():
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
            LAICAI_SECURITY_AUDIT_PG="1",
            LAICAI_E2E_DATABASE_ISOLATED="1",
            LAICAI_SECURITY_AUDIT_TEST_ADMIN_URL="postgresql+psycopg://laicai:"
            + password
            + "@127.0.0.1:15432/laicai_test_security_audit_admin",
            PYTHONPATH=str(ROOT / "backend/src"),
        )
        spawned = True
        tests = start(
            "pytest",
            [
                str(PYTHON),
                "-m",
                "pytest",
                "backend/tests/test_security_audit_pg.py",
                "-q",
                "--tb=no",
                "--junitxml=" + str(output / "junit.xml"),
            ],
            child_env,
        )
        code = terminal("pytest", tests, 120)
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
        pass  # Keep driver/credential/exception text out of the protocol.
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
            except BaseException:
                pass
        receipt["source_endpoints_match"] = False
        try:
            final_sources = source_manifest()
            support.write(output / "source-final.json", final_sources)
            receipt["source_endpoints_match"] = final_sources == original_sources
        except BaseException:
            pass
        if completed and receipt["cleanup_confirmed"] and receipt["source_endpoints_match"]:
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
            "Usage: python scripts/accept_security_audit_pg.py --run "
            "(new owned PG17 cluster, finite SQL/ASGI only)"
        )
        return 0
    if args != ["--run"]:
        print('{"status":"rejected","reason_code":"SECURITY_AUDIT_PG_RUN_REQUIRED"}')
        return 2
    try:
        return run()
    except BaseException:
        print(json.dumps({"status": "unknown", "reason_code": UNKNOWN}))
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
