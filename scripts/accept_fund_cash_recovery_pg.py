"""One fresh PG17 cluster for recovery tests; never adopt or force cleanup.

Only --run allocates resources. Unknown initdb/test/server exits preserve the
owned directory and any live process; this script never kills or retries them.
"""

import hashlib
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1]
ARTIFACTS = ROOT / "artifacts"
BIN = ROOT / ".tools/postgresql-17.11/pgsql/bin"
PYTHON = ROOT / "backend/.venv/Scripts/python.exe"
PORT = 15432
SCHEMA = "0046_forward_simulation"
UNKNOWN = "FUND_CASH_RECOVERY_PG_OUTCOME_UNCONFIRMED"
CASES = {
    "test_rearm_does_not_rewrite_pending_and_due_consumes_once_before_collection",
    "test_guard_busy_and_expired_preview_never_append_a_permit",
    "test_unknown_apply_commit_is_resolved_by_original_request_read_without_mutation",
    "test_journal_is_immutable_and_session_timezone_does_not_change_identity",
    "test_partial_consume_rolls_back_both_journal_events_and_new_pending",
    "test_concurrent_apply_can_commit_only_one_permit",
    "test_v2_asgi_get_keeps_recovery_separate_and_every_database_fingerprint_unchanged",
}
PROCESS_CASES = {"test_actual_recovery_cli_and_normal_workers_preserve_future_intent"}
NATURAL_CASES = {"test_natural_recovery_due_is_consumed_by_normal_worker_once_then_restarted"}
CASH_YIELD_READY_CASE = "test_ready_cash_worker_restart_and_current_tcp_to_four_width_page"
CASH_YIELD_READY_TEST = "backend/tests/test_fund_cash_chain_live_pg.py::" + CASH_YIELD_READY_CASE


class Rejected(ValueError):
    pass


class WindowRejected(Rejected):
    pass


def natural_target(now):
    """Only admit a new finite run 90-120 real seconds before the next 00:05.

    This is an acceptance admission bound, never a production clock override.
    The case independently compares the actual CLI permit with this target.
    """
    if type(now) is not datetime or now.utcoffset() != timedelta(0) or now.year < 1970:
        raise WindowRejected()
    target = now.replace(hour=16, minute=5, second=0, microsecond=0)
    if target <= now:
        target += timedelta(days=1)
    if not 90 <= (target - now).total_seconds() <= 120:
        raise WindowRejected()
    return target


def _profile(process, natural, cash_yield_ready=False):
    options = (process, natural, cash_yield_ready)
    if any(type(value) is not bool for value in options) or sum(options) > 1:
        raise Rejected()
    return (
        "cash-yield-ready"
        if cash_yield_ready
        else "natural-worker-consume"
        if natural
        else "cli-worker-hold"
        if process
        else "transactions-asgi"
    )


class PrivateEnvironment(dict):
    def __repr__(self):
        return "<private test environment>"

    __str__ = __repr__

    def copy(self):
        return type(self)(self)


def stamp():
    return datetime.now(UTC).isoformat()


def environment():
    allowed = {
        "systemroot",
        "windir",
        "temp",
        "tmp",
        "path",
        "userprofile",
        "localappdata",
        "appdata",
    }
    result = PrivateEnvironment(
        {key: value for key, value in os.environ.items() if key.lower() in allowed}
    )
    result.update(PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1", PYTHONDONTWRITEBYTECODE="1")
    return result


def port_free():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        probe.bind(("127.0.0.1", PORT))


def write(path, value):
    with path.open("x", encoding="utf-8") as target:
        json.dump(value, target, sort_keys=True, allow_nan=False)


def read_raw(path, limit):
    with path.open("rb") as source:
        raw = source.read(limit + 1)
    if not 0 < len(raw) <= limit:
        raise Rejected()
    return raw


def read(path, limit=256 * 1024):
    raw = read_raw(path, limit)

    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise Rejected()
            result[key] = value
        return result

    return json.loads(raw, object_pairs_hook=pairs)


def verify_cases(path, previous, *, process=False, natural=False, cash_yield_ready=False):
    _profile(process, natural, cash_yield_ready)
    expected = (
        {CASH_YIELD_READY_CASE}
        if cash_yield_ready
        else NATURAL_CASES
        if natural
        else PROCESS_CASES
        if process
        else CASES
    )
    raw = read_raw(path, 4 * 1024 * 1024)
    report = ElementTree.fromstring(raw)
    cases = list(report.iter("testcase"))
    if len(cases) != len(expected) or {case.get("name") for case in cases} != expected:
        raise Rejected()
    if any(list(report.iter(kind)) for kind in ("failure", "error", "skipped")):
        raise Rejected()
    if cash_yield_ready:
        suites = list(report.iter("testsuite"))
        if (
            len(suites) != 1
            or any(
                suites[0].get(key) != value
                for key, value in {
                    "tests": "1",
                    "errors": "0",
                    "failures": "0",
                    "skipped": "0",
                }.items()
            )
            or cases[0].get("classname") != "tests.test_fund_cash_chain_live_pg"
        ):
            raise Rejected()
    resources = []
    for case in cases:
        directories = [
            item.get("value")
            for item in case.findall("properties/property")
            if item.get("name") == "artifact_directory"
        ]
        if len(directories) != 1:
            raise Rejected()
        directory = Path(directories[0]).resolve(strict=True)
        if (
            directory.parent != ARTIFACTS.resolve()
            or directory.name in previous
            or re.fullmatch(
                r"fund-cash-chain-live-[0-9]{8}T[0-9]{6}Z-[0-9a-f]{32}"
                if cash_yield_ready
                else r"fund-cash-recovery-"
                + ("process-" if process or natural else "pg-")
                + r"[0-9a-f]{32}",
                directory.name,
            )
            is None
        ):
            raise Rejected()
        resource = read(directory / "resource.json")
        cleanup = read(directory / "cleanup.json")
        counts = {"table_count", "protection_count", "sequence_count"}
        if (
            type(resource) is not dict
            or not {"database", "oid", "schema_revision"} <= set(resource)
            or set(resource) != {"database", "oid", "schema_revision"} | counts
            or type(resource["database"]) is not str
            or re.fullmatch(r"laicai_test_process_[0-9a-f]{32}", resource["database"]) is None
            or type(resource["oid"]) is not int
            or not 0 < resource["oid"] < 2**32
            or resource["schema_revision"] != SCHEMA
            or any(type(resource[key]) is not int for key in counts)
            or tuple(resource[key] for key in ("table_count", "protection_count", "sequence_count"))
            != (69, 106, 13)
            or type(cleanup) is not dict
            or cleanup.get("owned_database_cleanup_confirmed") is not True
            or cleanup != {**resource, "owned_database_cleanup_confirmed": True}
        ):
            raise Rejected()
        if cash_yield_ready:
            try:
                outcome = read(directory / "receipt.json")
            except (OSError, ValueError, TypeError):
                raise Rejected() from None
            if (
                type(outcome) is not dict
                or outcome.get("status") != "passed"
                or outcome.get("acceptance_profile") != "cash-yield-ready"
                or outcome.get("cash_yield_status") != "ready"
            ):
                raise Rejected()
        resources.append({"directory": str(directory), **resource})
    if len({item["database"] for item in resources}) != len(expected) or len(
        {item["oid"] for item in resources}
    ) != len(expected):
        raise Rejected()
    return resources


def spawn(command, env):
    return subprocess.Popen(
        command,
        cwd=ROOT,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        shell=False,
        creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
    )


def identity(connection, data, process):
    row = connection.execute(
        "SELECT current_setting('data_directory'), pg_read_file('postmaster.pid',0,4096), "
        "current_database(), current_user, current_setting('server_version_num')"
    ).fetchone()
    lines = row[1].splitlines()
    if (
        process.poll() is not None
        or Path(row[0]).resolve(strict=True) != data
        or len(lines) < 2
        or lines[0] != str(process.pid)
        or Path(lines[1]).resolve(strict=True) != data
        or row[2:4] != ("postgres", "laicai")
        or row[4] != "170011"
    ):
        raise Rejected()
    return {
        "data_directory": str(data),
        "postmaster_pid": process.pid,
        "server_version_num": row[4],
    }


def connect(password):
    import psycopg

    return psycopg.connect(
        host="127.0.0.1",
        port=PORT,
        user="laicai",
        password=password,
        dbname="postgres",
        connect_timeout=1,
        autocommit=True,
        options="-c statement_timeout=1000 -c lock_timeout=1000",
    )


def ready(data, process, password):
    deadline = time.monotonic() + 10
    # Reserve the libpq connect floor plus one bounded identity statement.
    while time.monotonic() < deadline - 3:
        if process.poll() is not None:
            raise Rejected()
        try:
            with connect(password) as connection:
                result = identity(connection, data, process)
            if time.monotonic() >= deadline:
                raise Rejected()
            return result
        except Exception:
            time.sleep(min(0.1, max(0, deadline - time.monotonic())))
    raise Rejected()


def catalog(connection):
    rows = connection.execute(
        "SELECT datname,oid FROM pg_database ORDER BY datname LIMIT 10"
    ).fetchall()
    if [row[0] for row in rows] != ["postgres", "template0", "template1"]:
        raise Rejected()
    clients = connection.execute(
        "SELECT datname,pid FROM pg_stat_activity WHERE backend_type='client backend' "
        "AND pid<>pg_backend_pid()"
    ).fetchall()
    if clients:
        raise Rejected()
    return [list(row) for row in rows]


def absent(connection, resources):
    names, oids = [item["database"] for item in resources], [item["oid"] for item in resources]
    rows = connection.execute(
        "SELECT datname,oid FROM pg_database WHERE datname=ANY(%s) OR oid=ANY(%s::oid[])",
        (names, oids),
    ).fetchall()
    sessions = connection.execute(
        "SELECT datname,pid FROM pg_stat_activity WHERE datname=ANY(%s)",
        (names,),
    ).fetchall()
    if rows or sessions:
        raise Rejected()


def run(*, process=False, natural=False, cash_yield_ready=False):
    profile = _profile(process, natural, cash_yield_ready)
    target = natural_target(datetime.now(UTC)) if natural else None
    port_free()  # No directory, credential or process allocation before this admission.
    required = [BIN / name for name in ("initdb.exe", "postgres.exe", "pg_ctl.exe")]
    if (
        sys.platform != "win32"
        or not PYTHON.is_file()
        or any(not path.is_file() for path in required)
    ):
        raise Rejected()
    output = ARTIFACTS / ("fund-cash-recovery-cluster-" + uuid4().hex)
    output.mkdir(exist_ok=False)
    data = output / "data"
    receipt = {
        "contract": "fund-cash-recovery-cluster/v2",
        "status": "unknown",
        "reason_code": UNKNOWN,
        "started_at": stamp(),
        "directory": str(output),
        "data_directory": str(data),
        "cluster_stopped": False,
        "cleanup_confirmed": False,
        "data_preserved": True,
        "profile": profile,
        # This profile declaration does not establish which steps completed.
        # Only original testcase receipts and terminal XML can do that.
        "planned_execution_scope": {
            "tcp_api": cash_yield_ready,
            "in_process_asgi": not (process or natural or cash_yield_ready),
            "normal_finite_workers": process or natural or cash_yield_ready,
            "test_fixture_parent_and_guard_child": process or natural,
            "actual_recovery_cli": process or natural,
            "source_network_collection": natural or cash_yield_ready,
        },
        "stage": "initdb",
        "processes": {},
    }
    if natural:
        receipt["natural_target_at"] = target.isoformat()
    write(
        output / "owner.json",
        {"directory": str(output), "data_directory": str(data), "created_at": stamp()},
    )
    password, base_env = secrets.token_hex(32), environment()
    # Explicit connect kwargs do not neutralize every libpq PG* override.
    # This is the runner's own process environment, never the invoking shell.
    for key in tuple(os.environ):
        if key.upper().startswith("PG"):
            os.environ.pop(key, None)
    pwfile = output / "initdb-password.tmp"
    initdb = server = tests = None
    test_spawn_attempted = False
    completed, baseline, resources = False, None, None
    try:
        try:
            with pwfile.open("x", encoding="ascii") as credential_stream:
                credential_stream.write(password + "\n")
            initdb = spawn(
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
                base_env,
            )
            receipt["processes"]["initdb"] = {
                "pid": initdb.pid,
                "started_at": stamp(),
                "exit_code": None,
            }
            result = initdb.wait(timeout=30)
            receipt["processes"]["initdb"].update(exit_code=result, ended_at=stamp())
            if result != 0:
                raise Rejected()
        finally:
            receipt["credential_file_retained"] = pwfile.exists()
            if initdb is not None and type(initdb.poll()) is int:
                # Only the confirmed-ended initializer's exact owned credential file.
                if (
                    pwfile.parent.resolve() != output.resolve()
                    or pwfile.resolve().parent != output.resolve()
                ):
                    raise Rejected()
                if pwfile.exists():
                    pwfile.unlink()
                receipt["credential_file_retained"] = False
        if not data.is_dir() or data.resolve().parent != output.resolve():
            raise Rejected()
        data = data.resolve(strict=True)
        port_free()
        receipt["stage"] = "postgres-readiness"
        server = spawn(
            [str(BIN / "postgres.exe"), "-D", str(data), "-h", "127.0.0.1", "-p", str(PORT)],
            base_env,
        )
        receipt["processes"]["postgres"] = {
            "pid": server.pid,
            "started_at": stamp(),
            "exit_code": None,
        }
        receipt["identity"] = ready(data, server, password)
        with connect(password) as connection:
            identity(connection, data, server)
            baseline = catalog(connection)
        receipt["system_databases_before"] = baseline
        receipt["stage"] = "pytest"
        before = {path.name for path in ARTIFACTS.iterdir()}
        env = base_env.copy()
        env.update(LAICAI_E2E_DATABASE_ISOLATED="1", PYTHONPATH=str(ROOT / "backend/src"))
        if cash_yield_ready:
            env.update(
                LAICAI_FUND_CASH_CHAIN_TEST_ADMIN_URL=(
                    "postgresql+psycopg://laicai:"
                    + password
                    + "@127.0.0.1:15432/laicai_test_fund_cash_chain_admin"
                ),
                LAICAI_FUND_CASH_CHAIN_LIVE="1",
                LAICAI_FUND_CASH_CHAIN_REQUIRE_READY="1",
            )
        else:
            env.update(
                LAICAI_FUND_CASH_SOURCE_TEST_ADMIN_URL=(
                    "postgresql+psycopg://laicai:"
                    + password
                    + "@127.0.0.1:15432/laicai_test_fund_cash_source_admin"
                ),
                LAICAI_FUND_CASH_RECOVERY_PG="1",
            )
        if process:
            env["LAICAI_FUND_CASH_RECOVERY_PROCESS_PG"] = "1"
        if natural:
            env["LAICAI_FUND_CASH_RECOVERY_DUE_PG"] = "1"
            env["LAICAI_FUND_CASH_RECOVERY_DUE_TARGET"] = target.isoformat()
        for gate in (
            "MARKET_COLLECTION",
            "FUND_DISTRIBUTIONS",
            "FUND_PROFILES",
            "FUND_CASH_SOURCES",
            "STOCK_PROFILES",
            "STOCK_DAILY_DISPLAY",
            "INCIDENT_MONITOR",
            "STOCK_DISTRIBUTION_QUERIES",
        ):
            env["LAICAI_" + gate + "_ENABLED"] = "0"
        test_spawn_attempted = True
        receipt["pytest_spawn_attempted"] = True
        tests = spawn(
            [
                str(PYTHON),
                "-m",
                "pytest",
                CASH_YIELD_READY_TEST
                if cash_yield_ready
                else "backend/tests/test_fund_cash_recovery_due_pg.py"
                if natural
                else "backend/tests/test_fund_cash_recovery_process_pg.py"
                if process
                else "backend/tests/test_fund_cash_recovery_pg.py",
                "-q",
                "--tb=no",
                "--junitxml=" + str(output / "junit.xml"),
            ],
            env,
        )
        receipt["processes"]["pytest"] = {
            "pid": tests.pid,
            "started_at": stamp(),
            "exit_code": None,
        }
        # Natural waiting and the full ready TCP/browser profile are separate.
        # Existing profiles retain their original 120-second terminal bound.
        result = tests.wait(timeout=300 if natural or cash_yield_ready else 120)
        receipt["processes"]["pytest"].update(exit_code=result, ended_at=stamp())
        receipt["stage"] = "resource-verification"
        resources = verify_cases(
            output / "junit.xml",
            before,
            process=process,
            natural=natural,
            cash_yield_ready=cash_yield_ready,
        )
        receipt["resources"] = resources
        if result != 0:
            raise Rejected()
        with connect(password) as connection:
            identity(connection, data, server)
            receipt["system_databases_after"] = catalog(connection)
            absent(connection, resources)
            if receipt["system_databases_after"] != baseline:
                raise Rejected()
        receipt["owned_database_names_and_oids_absent"] = True
        receipt["schema_revision_counts"] = {SCHEMA: len(resources)}
        receipt["schema_counts"] = [
            {
                key: resource[key]
                for key in ("database", "table_count", "protection_count", "sequence_count")
                if key in resource
            }
            for resource in resources
        ]
        completed = True
    except BaseException:
        pass  # Never print a subprocess, DSN, environment or original driver error.
    finally:
        if (
            server is not None
            and baseline is not None
            and (not test_spawn_attempted or (tests is not None and type(tests.poll()) is int))
        ):
            try:
                with connect(password) as connection:
                    identity(connection, data, server)
                    if catalog(connection) != baseline:
                        raise Rejected()
                    if resources is not None:
                        absent(connection, resources)
                stop = spawn(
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
                    base_env,
                )
                receipt["processes"]["pg_ctl"] = {
                    "pid": stop.pid,
                    "started_at": stamp(),
                    "exit_code": None,
                }
                code = stop.wait(timeout=10)
                receipt["processes"]["pg_ctl"].update(exit_code=code, ended_at=stamp())
                if code != 0:
                    raise Rejected()
                code = server.wait(timeout=5)
                receipt["processes"]["postgres"].update(exit_code=code, ended_at=stamp())
                port_free()
                if code != 0:
                    raise Rejected()
                receipt["cluster_stopped"] = True
                receipt["cleanup_confirmed"] = resources is not None
            except BaseException:
                pass
        if completed and receipt["cleanup_confirmed"]:
            receipt.update(status="passed", reason_code=None, stage="complete")
        receipt["finished_at"] = stamp()
        receipt["runner_sha256"] = hashlib.sha256(read_raw(Path(__file__), 1024 * 1024)).hexdigest()
        write(output / "receipt.json", receipt)
    print(
        json.dumps(
            {
                "status": receipt["status"],
                "reason_code": receipt["reason_code"],
                "directory": str(output),
            }
        )
    )
    return 0 if receipt["status"] == "passed" else 3


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if args == ["--help"]:
        print(
            "Usage: python scripts/accept_fund_cash_recovery_pg.py --run "
            "[--process | --natural | --cash-yield-ready] "
            "(new owned cluster only; default transactions/ASGI, process CLI/Worker hold, "
            "natural 90-120 real seconds before next 00:05 Beijing; "
            "cash-yield-ready normal sources/Worker/TCP/four-width UI)"
        )
        return 0
    if args not in (
        ["--run"],
        ["--run", "--process"],
        ["--run", "--natural"],
        ["--run", "--cash-yield-ready"],
    ):
        print('{"status":"rejected","reason_code":"FUND_CASH_RECOVERY_PG_RUN_REQUIRED"}')
        return 2
    try:
        if args == ["--run", "--cash-yield-ready"]:
            return run(cash_yield_ready=True)
        if args == ["--run", "--natural"]:
            return run(natural=True)
        return run(process=True) if args == ["--run", "--process"] else run()
    except WindowRejected:
        print(
            '{"status":"outside_window","reason_code":"FUND_CASH_RECOVERY_NATURAL_WINDOW_REQUIRED"}'
        )
        return 2
    except BaseException:
        print(json.dumps({"status": "unknown", "reason_code": UNKNOWN}))
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
