"""Only --run allocates a new private PG17 issuer/TCP/built-UI acceptance.

No existing database, port occupant or retained cluster is adopted. Any unknown
source/commit/exit/cleanup retains data and credential; only smart stop is used.
"""

import importlib
import os
import re
import secrets
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4
from xml.etree import ElementTree

import accept_worker_alert_recovery_pg as previous

support, private = previous.support, previous.private
ROOT, ARTIFACTS, BIN, PYTHON = previous.ROOT, previous.ARTIFACTS, previous.BIN, previous.PYTHON
SCHEMA = "0046_forward_simulation"
CONTRACT = "stock-cash-evidence-pg-cluster/v1"
CASE_CONTRACT = "stock-cash-evidence-pg-tcp/v1"
UNKNOWN = "STOCK_CASH_EVIDENCE_PG_CLUSTER_OUTCOME_UNCONFIRMED"
CASE = "test_normal_four_pdf_cli_to_readonly_tcp_and_four_width_built_page"
TEST = "backend/tests/test_current_stock_cash_evidence_pg.py::" + CASE
STORAGE_TEST = "backend/tests/test_stock_cash_evidence_pg.py"
STORAGE_CASES = {
    "test_owned_stock_evidence_same_semantics_a_b_a_and_old_idempotency",
    "test_owned_stock_evidence_rr_readonly_get_never_collects_or_changes_any_private_row",
    "test_owned_stock_evidence_writer_requires_original_instrument_row_lock",
    "test_owned_stock_evidence_update_delete_and_truncate_are_immutable",
}
TEST_SECONDS = 220
MAX_SECONDS = 300
FLAGS = (
    "LAICAI_STOCK_CASH_EVIDENCE_CHAIN_ACCEPTANCE",
    "LAICAI_STOCK_CASH_EVIDENCE_LIVE_E2E",
    "LAICAI_E2E_DATABASE_ISOLATED",
)


def require(condition):
    if not condition:
        raise support.Rejected()


def revalidate(directory):
    for folder in ("backend/src", "backend/tests"):
        sys.path.insert(0, str(ROOT / folder))
    return importlib.import_module("current_stock_cash_evidence_pg").revalidate(directory)


def resource_from_xml(path, previous_directories):
    report = ElementTree.fromstring(support.read_raw(previous._path(path), 4 * 1024 * 1024))
    cases, suites = list(report.iter("testcase")), list(report.iter("testsuite"))
    require(len(cases) == 5 and len(suites) == 1)
    require(
        all(
            suites[0].get(k) == v
            for k, v in {"tests": "5", "errors": "0", "failures": "0", "skipped": "0"}.items()
        )
    )
    expected = {(name, "tests.test_stock_cash_evidence_pg") for name in STORAGE_CASES}
    expected.add((CASE, "tests.test_current_stock_cash_evidence_pg"))
    require({(case.get("name"), case.get("classname")) for case in cases} == expected)
    require(not any(list(report.iter(kind)) for kind in ("failure", "error", "skipped")))
    main_case = next(case for case in cases if case.get("name") == CASE)
    require(
        [prop.get("name") for prop in main_case.findall("properties/property")]
        == ["artifact_directory"]
    )
    paths = [
        p.get("value")
        for p in main_case.findall("properties/property")
        if p.get("name") == "artifact_directory"
    ]
    require(len(paths) == 1 and type(paths[0]) is str)
    directory = previous._path(Path(paths[0]), parent=ARTIFACTS)
    require(
        directory.name not in previous_directories
        and re.fullmatch(r"stock-cash-evidence-pg-[0-9a-f]{32}", directory.name) is not None
    )
    receipt = previous._read(directory / "receipt.json")
    require(
        receipt["contract"] == CASE_CONTRACT
        and receipt["status"] == "passed"
        and receipt["cleanup_confirmed"] is True
        and receipt["schema_revision"] == SCHEMA
    )
    identity = previous._identity(receipt["identity"])
    require(previous._identity(revalidate(directory)) == identity)
    cli = receipt["cli"]
    require(
        type(cli["exit_code"]) is int
        and cli["exit_code"] == 0
        and cli["exit_confirmed"] is True
        and cli["pid"] == cli["process_identity"]["pid"]
    )
    birth = cli["process_identity"]
    require(
        type(birth) is dict
        and set(birth) == {"pid", "created_at_ticks", "witness"}
        and type(birth["pid"]) is int
        and 0 < birth["pid"] < 2**32
        and type(birth["created_at_ticks"]) is str
        and re.fullmatch(r"[1-9][0-9]{0,19}", birth["created_at_ticks"]) is not None
        and 0 < int(birth["created_at_ticks"]) < 2**64
        and birth["witness"] == "original_windows_process_handle"
    )
    native = previous.boundary._native_exit(cli["process_identity"])
    require(
        native["state"]
        in {"absent", "original_birth_absent_pid_reused", "original_birth_exited_zero"}
    )
    storage_resources = []
    for case in cases:
        if case is main_case:
            continue
        properties = {}
        for prop in case.findall("properties/property"):
            name = prop.get("name")
            require(name not in properties)
            properties[name] = prop.get("value")
        require(
            set(properties)
            == {"owned_test_database", "owned_test_identity", "owned_database_cleanup_confirmed"}
            and properties["owned_database_cleanup_confirmed"] == "True"
        )
        item = previous._identity(previous.boundary._json(properties["owned_test_identity"]))
        require(item["database"] == properties["owned_test_database"])
        storage_resources.append(item)
    all_resources = [identity, *storage_resources]
    require(
        len({item["database"] for item in all_resources}) == 5
        and len({item["oid"] for item in all_resources}) == 5
    )
    return {
        "directory": str(directory),
        "cli_native_exit": native,
        "storage_resources": storage_resources,
        **identity,
    }


def run():
    require(not any(k.upper().startswith("PG") for k in os.environ))
    previous.port_free()
    require(
        sys.platform == "win32"
        and PYTHON.is_file()
        and all((BIN / name).is_file() for name in ("initdb.exe", "postgres.exe", "pg_ctl.exe"))
    )
    started, initial = time.monotonic(), previous.source_manifest()
    deadline = started + MAX_SECONDS
    output = ARTIFACTS / ("stock-cash-evidence-pg-cluster-" + uuid4().hex)
    private._private_container(output)
    data, pwfile = output / "data", output / "initdb-password.tmp"
    receipt = {
        "contract": CONTRACT,
        "status": "unknown",
        "reason_code": UNKNOWN,
        "started_at": support.stamp(),
        "directory": str(output),
        "data_directory": str(data),
        "schema_revision": SCHEMA,
        "processes": {},
        "cluster_stopped": False,
        "cleanup_confirmed": False,
        "data_preserved": True,
        "scope": {
            "new_owned_test_only": True,
            "normal_source_cli": True,
            "normal_tcp": True,
            "built_ui": True,
            "worker": False,
            "monitor": False,
            "auth": False,
            "economic_coverage": False,
            "yield_ttm": False,
            "total_seconds": MAX_SECONDS,
        },
    }
    support.write(output / "source-initial.json", initial)
    support.write(output / "owner.json", {"directory": str(output), "created_at": support.stamp()})
    password, env = secrets.token_hex(32), support.environment()
    server = baseline = resource = None
    complete = False

    def start(name, command, child_env):
        require(time.monotonic() < deadline)
        child = support.spawn(command, child_env)
        receipt["processes"][name] = {
            "pid": child.pid,
            "started_at": support.stamp(),
            "exit_code": None,
        }
        return child

    def terminal(name, child, cap):
        remaining = min(cap, deadline - time.monotonic())
        require(remaining > 0)
        code = child.wait(timeout=remaining)
        require(type(code) is int)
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
        require(
            terminal("initdb", initdb, 30) == 0
            and data.is_dir()
            and data.resolve().parent == output.resolve()
        )
        data = data.resolve(strict=True)
        previous.port_free()
        server = start(
            "postgres",
            [str(BIN / "postgres.exe"), "-D", str(data), "-h", "127.0.0.1", "-p", "15432"],
            env,
        )
        receipt["identity"] = support.ready(data, server, password)
        with support.connect(password) as connection:
            support.identity(connection, data, server)
            baseline = support.catalog(connection)
        receipt["system_databases_before"] = baseline
        old_directories = {p.name for p in ARTIFACTS.iterdir()}
        child_env = env.copy()
        child_env.update(dict.fromkeys(FLAGS, "1"))
        child_env.update(
            {
                "LAICAI_STOCK_CASH_EVIDENCE_CHAIN_TEST_ADMIN_URL": "postgresql+psycopg://laicai:"
                + password
                + "@127.0.0.1:15432/laicai_test_stock_cash_evidence_chain_admin",
                "PYTHONPATH": str(ROOT / "backend/src"),
                "LAICAI_AUTH_ENABLED": "0",
                "LAICAI_STOCK_CASH_EVIDENCE_PG_ACCEPTANCE": "1",
                "LAICAI_STOCK_CASH_EVIDENCE_TEST_ADMIN_URL": "postgresql+psycopg://laicai:"
                + password
                + "@127.0.0.1:15432/laicai_test_stock_cash_evidence_admin",
                "LAICAI_STOCK_CASH_EVIDENCE_CHAIN_DEADLINE": (
                    datetime.now(UTC) + timedelta(seconds=TEST_SECONDS)
                ).isoformat(),
                **dict.fromkeys(
                    (
                        "LAICAI_MARKET_COLLECTION_ENABLED",
                        "LAICAI_FUND_DISTRIBUTIONS_ENABLED",
                        "LAICAI_FUND_PROFILES_ENABLED",
                        "LAICAI_FUND_CASH_SOURCES_ENABLED",
                        "LAICAI_STOCK_PROFILES_ENABLED",
                        "LAICAI_STOCK_DAILY_DISPLAY_ENABLED",
                        "LAICAI_INCIDENT_MONITOR_ENABLED",
                        "LAICAI_STOCK_DISTRIBUTION_QUERIES_ENABLED",
                        "LAICAI_STOCK_CASH_EVIDENCE_ENABLED",
                    ),
                    "0",
                ),
            }
        )
        child = start(
            "pytest",
            [
                str(PYTHON),
                "-m",
                "pytest",
                STORAGE_TEST,
                TEST,
                "-q",
                "--tb=no",
                "--junitxml=" + str(output / "junit.xml"),
            ],
            child_env,
        )
        require(terminal("pytest", child, min(TEST_SECONDS, deadline - time.monotonic() - 20)) == 0)
        resource = resource_from_xml(output / "junit.xml", old_directories)
        receipt["resource"] = resource
        with support.connect(password) as connection:
            support.identity(connection, data, server)
            for item in [resource, *resource["storage_resources"]]:
                previous._cluster_membership(connection, item)
            support.absent(connection, [resource, *resource["storage_resources"]])
            after = support.catalog(connection)
            require(after == baseline)
        receipt.update(system_databases_after=after, owned_database_name_and_oid_absent=True)
        final = previous.source_manifest()
        support.write(output / "source-final.json", final)
        require(initial == final)
        receipt["source_endpoints_match"] = True
        complete = True
    except BaseException:
        pass
    finally:
        if complete and resource is not None and server is not None:
            try:
                with support.connect(password) as connection:
                    support.identity(connection, data, server)
                    for item in [resource, *resource["storage_resources"]]:
                        previous._cluster_membership(connection, item)
                    support.absent(connection, [resource, *resource["storage_resources"]])
                    require(support.catalog(connection) == baseline)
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
                require(terminal("pg_ctl", stop, 10) == 0 and terminal("postgres", server, 5) == 0)
                receipt["cluster_stopped"] = True
                previous.port_free()
                require(pwfile.resolve().parent == output.resolve())
                pwfile.unlink()
                receipt.update(status="passed", cleanup_confirmed=True)
                receipt.pop("reason_code", None)
            except BaseException:
                pass
        receipt.update(finished_at=support.stamp(), elapsed_seconds=time.monotonic() - started)
        support.write(output / "receipt.json", receipt)
    return receipt


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv in ([], ["--help"], ["-h"]):
        print("Usage: accept_stock_cash_evidence_pg.py --run (new owned TEST cluster only)")
        return 0
    if argv != ["--run"]:
        print("STOCK_CASH_EVIDENCE_PG_ARGUMENTS_INVALID")
        return 2
    try:
        receipt = run()
        print(
            "STOCK_CASH_EVIDENCE_PG_" + ("PASSED" if receipt["status"] == "passed" else "UNKNOWN")
        )
        return 0 if receipt["status"] == "passed" else 3
    except BaseException:
        print(UNKNOWN)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
