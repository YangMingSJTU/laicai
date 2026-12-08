"""New private PG17 finite timeline TCP acceptance; only --run allocates.

The original PG/pytest handles own this run. Unknown exits retain the new
cluster and credential. No kill, adoption or forced database disconnect exists.
"""

import importlib
import os
import secrets
import sys
import time
from pathlib import Path
from uuid import uuid4
from xml.etree import ElementTree

import accept_worker_alert_recovery_pg as previous

support, private = previous.support, previous.private
ROOT, ARTIFACTS, BIN, PYTHON = previous.ROOT, previous.ARTIFACTS, previous.BIN, previous.PYTHON
SCHEMA = "0046_forward_simulation"
CONTRACT = "incident-timeline-pg-cluster/v1"
CASE_CONTRACT = "incident-timeline-pg-tcp/v1"
UNKNOWN = "INCIDENT_TIMELINE_PG_CLUSTER_OUTCOME_UNCONFIRMED"
CASE = "test_owned_201_event_normal_tcp_timeline_prefix_ack_and_performance"
TEST = "backend/tests/test_current_incident_timeline_pg.py::" + CASE
MAX_SECONDS = 300
FLAGS = ("LAICAI_INCIDENT_TIMELINE_PG_ACCEPTANCE", "LAICAI_E2E_DATABASE_ISOLATED")


def require(condition):
    if not condition:
        raise support.Rejected()


def revalidate(directory):
    for folder in ("backend/src", "backend/tests"):
        sys.path.insert(0, str(ROOT / folder))
    return importlib.import_module("current_incident_timeline_pg").revalidate(directory)


def resource_from_xml(path, previous_directories):
    report = ElementTree.fromstring(support.read_raw(previous._path(path), 4 * 1024 * 1024))
    cases, suites = list(report.iter("testcase")), list(report.iter("testsuite"))
    require(len(cases) == len(suites) == 1)
    require(
        all(
            suites[0].get(k) == v
            for k, v in {"tests": "1", "errors": "0", "failures": "0", "skipped": "0"}.items()
        )
    )
    require(
        cases[0].get("name") == CASE
        and cases[0].get("classname") == "tests.test_current_incident_timeline_pg"
    )
    require(not any(list(report.iter(kind)) for kind in ("failure", "error", "skipped")))
    paths = [
        p.get("value")
        for p in cases[0].findall("properties/property")
        if p.get("name") == "artifact_directory"
    ]
    require(len(paths) == 1 and type(paths[0]) is str)
    directory = previous._path(Path(paths[0]), parent=ARTIFACTS)
    require(directory.name not in previous_directories)
    import re

    require(re.fullmatch(r"incident-timeline-pg-[0-9a-f]{32}", directory.name) is not None)
    receipt = previous._read(directory / "receipt.json")
    require(
        receipt["contract"] == CASE_CONTRACT
        and receipt["status"] == "passed"
        and receipt["cleanup_confirmed"] is True
        and receipt["schema_revision"] == SCHEMA
    )
    identity = previous._identity(receipt["identity"])
    require(previous._identity(revalidate(directory)) == identity)
    return {"directory": str(directory), **identity}


def run():
    require(not any(k.upper().startswith("PG") for k in os.environ))
    previous.port_free()
    require(
        sys.platform == "win32"
        and PYTHON.is_file()
        and all((BIN / name).is_file() for name in ("initdb.exe", "postgres.exe", "pg_ctl.exe"))
    )
    started = time.monotonic()
    deadline = started + MAX_SECONDS
    initial = previous.source_manifest()
    output = ARTIFACTS / ("incident-timeline-pg-cluster-" + uuid4().hex)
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
            "same_process_normal_api_tcp": True,
            "synthetic_finding_seed": True,
            "worker": False,
            "browser": False,
            "financial_facts": False,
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
                "LAICAI_INCIDENT_TIMELINE_TEST_ADMIN_URL": "postgresql+psycopg://laicai:"
                + password
                + "@127.0.0.1:15432/laicai_test_incident_timeline_admin",
                "PYTHONPATH": str(ROOT / "backend/src"),
                **dict.fromkeys(
                    (
                        "LAICAI_MARKET_COLLECTION_ENABLED",
                        "LAICAI_FUND_DISTRIBUTIONS_ENABLED",
                        "LAICAI_FUND_PROFILES_ENABLED",
                        "LAICAI_FUND_CASH_SOURCES_ENABLED",
                        "LAICAI_STOCK_PROFILES_ENABLED",
                        "LAICAI_STOCK_DAILY_DISPLAY_ENABLED",
                        "LAICAI_INCIDENT_MONITOR_ENABLED",
                    ),
                    "0",
                ),
            }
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
        # Leave the original bounded shutdown reserve, not a second deadline.
        require(terminal("pytest", tests, max(0, deadline - time.monotonic() - 20)) == 0)
        resource = resource_from_xml(output / "junit.xml", old_directories)
        receipt["resource"] = resource
        with support.connect(password) as connection:
            support.identity(connection, data, server)
            previous._cluster_membership(connection, resource)
            support.absent(connection, [resource])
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
                    previous._cluster_membership(connection, resource)
                    support.absent(connection, [resource])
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
                previous.port_free()
                require(pwfile.resolve().parent == output.resolve())
                pwfile.unlink()
                receipt.update(
                    status="passed",
                    cluster_stopped=True,
                    cleanup_confirmed=True,
                    data_preserved=True,
                )
                receipt.pop("reason_code", None)
            except BaseException:
                pass
        receipt["finished_at"] = support.stamp()
        receipt["elapsed_seconds"] = time.monotonic() - started
        support.write(output / "receipt.json", receipt)
    return receipt


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv in ([], ["--help"], ["-h"]):
        print("Usage: accept_incident_timeline_pg.py --run (new owned TEST cluster only)")
        return 0
    if argv != ["--run"]:
        print("INCIDENT_TIMELINE_PG_ARGUMENTS_INVALID")
        return 2
    try:
        receipt = run()
        print("INCIDENT_TIMELINE_PG_" + ("PASSED" if receipt["status"] == "passed" else "UNKNOWN"))
        return 0 if receipt["status"] == "passed" else 3
    except BaseException:
        print(UNKNOWN)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
