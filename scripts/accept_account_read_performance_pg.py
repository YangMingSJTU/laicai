"""Explicit fresh PG17/account-read acceptance; default help starts no resource."""

import hashlib
import importlib
import os
import secrets
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4
from xml.etree import ElementTree

import accept_release_results_pg as shared

previous = shared.previous
support, private = shared.support, shared.private
ROOT, ARTIFACTS, BIN, PYTHON = shared.ROOT, shared.ARTIFACTS, shared.BIN, shared.PYTHON
CONTRACT = "account-read-performance-pg-cluster/v1"
UNKNOWN = "ACCOUNT_READ_PERFORMANCE_PG_OUTCOME_UNCONFIRMED"
SCHEMA = "0046_forward_simulation"
CASE = "test_normal_account_command_batches_and_tcp_preserve_complete_ledger"
MODULE = "tests.test_account_read_performance_live_pg"
TEST = "backend/tests/test_account_read_performance_live_pg.py::" + CASE
FLAGS = ("LAICAI_ACCOUNT_READ_PERFORMANCE_ACCEPTANCE", "LAICAI_E2E_DATABASE_ISOLATED")
CLAIMS = {
    "bounded_command_queries_and_full_prefix_verified",
    "whole_database_unchanged",
    "normal_tcp_start_reuse_stop_verified",
}
TEST_SECONDS, MAX_SECONDS = 220, 300


def require(condition):
    if not condition:
        raise support.Rejected()


def source_manifest():
    result = shared.source_manifest()
    for relative in (
        "scripts/start-backend.ps1",
        "scripts/stop-backend.ps1",
        "scripts/backend-local-control.ps1",
        "scripts/backend-runtime-check.ps1",
    ):
        path = ROOT / relative
        require(path.is_file() and not path.is_symlink() and not path.is_junction())
        before = path.stat()
        body = path.read_bytes()
        after = path.stat()
        require(
            0 < len(body) == before.st_size == after.st_size <= 128 * 1024
            and (before.st_dev, before.st_ino, before.st_mtime_ns)
            == (after.st_dev, after.st_ino, after.st_mtime_ns)
            and relative not in result
        )
        result[relative] = hashlib.sha256(body).hexdigest()
    require(
        {
            "scripts/accept_account_read_performance_pg.py",
            "scripts/test_accept_account_read_performance_pg.py",
        }
        <= set(result)
    )
    return result


def revalidate(directory):
    for folder in ("backend/src", "backend/tests"):
        sys.path.insert(0, str(ROOT / folder))
    return importlib.import_module("account_read_performance_live_pg").revalidate(directory)


def resources_from_xml(path, old_directories, *, with_browser=False):
    claims = CLAIMS | ({"normal_four_width_browser_verified"} if with_browser else set())
    report = ElementTree.fromstring(support.read_raw(previous._path(path), 4 * 1024 * 1024))
    cases, suites = list(report.iter("testcase")), list(report.iter("testsuite"))
    require(len(cases) == len(suites) == 1)
    require(cases[0].get("name") == CASE and cases[0].get("classname") == MODULE)
    require(
        all(
            suites[0].get(k) == v
            for k, v in {"tests": "1", "failures": "0", "errors": "0", "skipped": "0"}.items()
        )
    )
    require(not any(list(report.iter(k)) for k in ("failure", "error", "skipped")))
    props = {}
    for p in cases[0].findall("properties/property"):
        name = p.get("name")
        require(type(name) is str and name not in props)
        props[name] = p.get("value")
    require(
        set(props)
        == claims
        | {"owned_test_identity", "owned_database_cleanup_confirmed", "artifact_directory"}
    )
    require(all(props[k] == "True" for k in claims | {"owned_database_cleanup_confirmed"}))
    identity = previous._identity(previous.boundary._json(props["owned_test_identity"]))
    directory = previous._path(Path(props["artifact_directory"]), parent=ARTIFACTS)
    import re

    require(
        directory.name not in old_directories
        and re.fullmatch(r"account-read-performance-normal-[a-f0-9]{32}", directory.name)
        is not None
    )
    record = previous._read(directory / "receipt.json")
    require(
        record["contract"] == "account-read-performance-normal/v1"
        and record["status"] == ("passed" if with_browser else "backend_verified")
        and record["schema_revision"] == SCHEMA
    )
    require(
        previous._identity(record["identity"])
        == identity
        == previous._identity(revalidate(directory))
    )
    return {"resources": [identity], "live": {"directory": str(directory), "identity": identity}}


def run(*, with_browser=False):
    require(type(with_browser) is bool)
    require(not any(key.upper().startswith("PG") for key in os.environ))
    port_value = os.environ.get("LAICAI_ACCOUNT_READ_PERFORMANCE_TEST_PORT", "8056")
    require(
        type(port_value) is str
        and 4 <= len(port_value) <= 5
        and port_value.isascii()
        and port_value.isdecimal()
        and port_value == str(int(port_value))
        and 1024 <= int(port_value) <= 65535
    )
    api_port = int(port_value)
    require(api_port == 8056)
    previous.port_free()
    require(
        sys.platform == "win32"
        and PYTHON.is_file()
        and all((BIN / name).is_file() for name in ("initdb.exe", "postgres.exe", "pg_ctl.exe"))
    )
    started, initial = time.monotonic(), source_manifest()
    deadline = started + MAX_SECONDS
    output = ARTIFACTS / ("account-read-performance-pg-cluster-" + uuid4().hex)
    private._private_container(output)
    data, credential_path = output / "data", output / "initdb-password.tmp"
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
            "normal_api_subprocesses": True,
            "sql_instrumentation": "inprocess_testclient_only",
            "browser": with_browser,
            "powershell_start_stop": True,
            "api_port": api_port,
            "worker": False,
            "test_seconds": TEST_SECONDS,
            "total_seconds": MAX_SECONDS,
        },
    }
    support.write(output / "source-initial.json", initial)
    support.write(output / "owner.json", {"directory": str(output), "created_at": support.stamp()})
    credential, env = secrets.token_hex(32), support.environment()
    server = baseline = resources = None
    complete = False

    def start(name, command, environment):
        require(time.monotonic() < deadline)
        process = support.spawn(command, environment)
        receipt["processes"][name] = {
            "pid": process.pid,
            "started_at": support.stamp(),
            "exit_code": None,
        }
        return process

    def terminal(name, process, cap):
        remaining = min(cap, deadline - time.monotonic())
        require(remaining > 0)
        code = process.wait(timeout=remaining)
        require(type(code) is int)
        receipt["processes"][name].update(exit_code=code, finished_at=support.stamp())
        return code

    def absent():
        with support.connect(credential) as connection:
            support.identity(connection, data, server)
            for identity in resources:
                previous._cluster_membership(connection, identity)
            support.absent(connection, resources)
            result = support.catalog(connection)
            require(result == baseline)
            return result

    try:
        with os.fdopen(
            os.open(credential_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600),
            "w",
            encoding="ascii",
        ) as stream:
            stream.write(credential + "\n")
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
                "--auth-host=scram-sha-256",
                "--auth-local=scram-sha-256",
                "--pwfile=" + str(credential_path),
                "--encoding=UTF8",
                "--locale=C",
            ],
            env,
        )
        require(terminal("initdb", initdb, 45) == 0)
        server = start(
            "postgres",
            [
                str(BIN / "postgres.exe"),
                "-D",
                str(data),
                "-h",
                "127.0.0.1",
                "-p",
                "15432",
                "-c",
                "logging_collector=on",
                "-c",
                "log_directory=log",
                "-c",
                "log_filename=server.log",
            ],
            env,
        )
        ready_deadline = min(time.monotonic() + 20, deadline - 20)
        while time.monotonic() < ready_deadline:
            require(server.poll() is None)
            try:
                with support.connect(credential) as connection:
                    identity = support.identity(connection, data, server)
                    baseline = support.catalog(connection)
                break
            except Exception:
                time.sleep(0.1)
        require(baseline is not None)
        receipt.update(identity=identity, system_databases_before=baseline)
        old_directories = {p.name for p in ARTIFACTS.iterdir()}
        child_env = env.copy()
        child_env.update(dict.fromkeys(FLAGS + shared.FLAGS, "1"))
        if with_browser:
            child_env["LAICAI_ACCOUNT_READ_PERFORMANCE_LIVE_E2E"] = "1"
        child_env.update(
            {
                "LAICAI_RELEASE_RESULTS_TEST_ADMIN_URL": "postgresql+psycopg://laicai:"
                + credential
                + "@127.0.0.1:15432/laicai_test_release_results_admin",
                "LAICAI_RELEASE_RESULTS_CASE_DEADLINE": (
                    datetime.now(UTC) + timedelta(seconds=TEST_SECONDS)
                ).isoformat(),
                "PYTHONPATH": str(ROOT / "backend/src"),
                "LAICAI_ACCOUNT_READ_PERFORMANCE_TEST_PORT": str(api_port),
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
                        "LAICAI_AUTH_ENABLED",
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
                TEST,
                "-q",
                "--tb=no",
                "--junitxml=" + str(output / "junit.xml"),
            ],
            child_env,
        )
        require(terminal("pytest", child, min(TEST_SECONDS, deadline - time.monotonic() - 20)) == 0)
        verified = resources_from_xml(
            output / "junit.xml", old_directories, with_browser=with_browser
        )
        require(
            previous._read(Path(verified["live"]["directory"]) / "receipt.json")["api_port"]
            == api_port
        )
        resources = verified["resources"]
        receipt.update(
            verified=verified,
            system_databases_after=absent(),
            owned_database_name_and_oid_absent=True,
        )
        final = source_manifest()
        support.write(output / "source-final.json", final)
        require(initial == final)
        receipt["source_endpoints_match"] = True
        complete = True
    except BaseException:
        pass
    finally:
        if complete and resources is not None and server is not None:
            try:
                absent()
                control = start(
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
                require(
                    terminal("pg_ctl", control, 10) == 0 and terminal("postgres", server, 5) == 0
                )
                receipt["cluster_stopped"] = True
                previous.port_free()
                require(credential_path.resolve().parent == output.resolve())
                credential_path.unlink()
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
        print(
            "Usage: accept_account_read_performance_pg.py --run [--with-browser] "
            "(new owned TEST cluster only)"
        )
        return 0
    if argv not in (["--run"], ["--run", "--with-browser"]):
        print("ACCOUNT_READ_PERFORMANCE_PG_ARGUMENTS_INVALID")
        return 2
    try:
        receipt = run(with_browser="--with-browser" in argv)
        print(
            "ACCOUNT_READ_PERFORMANCE_PG_"
            + ("PASSED" if receipt["status"] == "passed" else "UNKNOWN")
        )
        return 0 if receipt["status"] == "passed" else 3
    except BaseException:
        print(UNKNOWN)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
