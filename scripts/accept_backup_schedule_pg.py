"""Finite owned PG17/Task Scheduler backup acceptance; default help performs no IO."""

import hashlib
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

import accept_release_results_pg as shared

previous = shared.previous
support, private = shared.support, shared.private
ROOT, ARTIFACTS, BIN, PYTHON = shared.ROOT, shared.ARTIFACTS, shared.BIN, shared.PYTHON
CONTRACT = "backup-schedule-pg-cluster/v1"
UNKNOWN = "BACKUP_SCHEDULE_PG_OUTCOME_UNCONFIRMED"
SCHEMA = "0046_forward_simulation"
CASE = "test_normal_backup_schedule_tasks_restore_and_status"
MODULE = "tests.test_backup_schedule_live_pg"
TEST = "backend/tests/test_backup_schedule_live_pg.py::" + CASE
FLAGS = ("LAICAI_BACKUP_SCHEDULE_LIVE_ACCEPTANCE", "LAICAI_E2E_DATABASE_ISOLATED")
CLAIMS = {
    "normal_backup_schedule_task_runs_verified",
    "original_archive_restored_unchanged",
    "normal_status_tcp_verified",
    "original_task_removed_and_resources_confirmed",
}
BROWSER_CLAIM = "normal_four_width_browser_verified"
TEST_SECONDS, MAX_SECONDS = 220, 300
API_PORT = 8054


def require(condition):
    if not condition:
        raise support.Rejected()


def source_manifest():
    result = shared.source_manifest()
    for relative in (
        "scripts/start-worker.ps1",
        "scripts/stop-worker.ps1",
        "scripts/worker-local-control.ps1",
        "scripts/start-backend.ps1",
        "scripts/stop-backend.ps1",
        "scripts/backend-local-control.ps1",
        "scripts/backend-runtime-check.ps1",
    ):
        path = ROOT / relative
        require(path.is_file() and not path.is_symlink() and not path.is_junction())
        before, body = path.stat(), path.read_bytes()
        after = path.stat()
        require(0 < len(body) == before.st_size == after.st_size <= 128 * 1024)
        require(
            (before.st_dev, before.st_ino, before.st_mtime_ns)
            == (after.st_dev, after.st_ino, after.st_mtime_ns)
        )
        require(relative not in result)
        result[relative] = hashlib.sha256(body).hexdigest()
    require(
        {
            "backend/src/laicai/platform/backup_schedule.py",
            "backend/src/laicai/platform/backup_schedule_windows.py",
            "backend/src/laicai/platform/local_backup_service.py",
            "backend/tests/backup_schedule_live_pg.py",
            "backend/tests/test_backup_schedule_live_pg.py",
            "scripts/accept_backup_schedule_pg.py",
        }
        <= set(result)
    )
    return result


def admit_window(value=None):
    value = datetime.now(UTC) if value is None else value
    require(type(value) is datetime and value.utcoffset() == timedelta(0))
    boundary = value.replace(hour=19, minute=0, second=0, microsecond=0)
    if boundary <= value:
        boundary += timedelta(days=1)
    require((boundary - value).total_seconds() > MAX_SECONDS + 30)
    return boundary.isoformat()


def target_identity(value):
    require(type(value) is dict and set(value) == set(previous.IDENTITY_KEYS))
    require(
        type(value["database"]) is str
        and re.fullmatch(r"laicai_test_restore_[0-9a-f]{32}", value["database"])
    )
    require(
        type(value["marker"]) is str
        and re.fullmatch(
            r"laicai-local-backup-restore:[0-9a-f]{32}(?::[0-9a-f]{32})?", value["marker"]
        )
    )
    require(value["owner"] == "laicai" and type(value["owner"]) is str)
    require(all(type(value[k]) is int and 0 < value[k] < 2**32 for k in ("oid", "owner_oid")))
    require(
        type(value["system_identifier"]) is str
        and re.fullmatch(r"[1-9][0-9]{0,19}", value["system_identifier"])
        and int(value["system_identifier"]) < 2**64
    )
    return dict(value)


def revalidate(directory):
    for folder in ("backend/src", "backend/tests"):
        sys.path.insert(0, str(ROOT / folder))
    return importlib.import_module("backup_schedule_live_pg").revalidate(directory)


def resources_from_xml(path, old_directories, *, with_browser=False):
    require(type(with_browser) is bool)
    raw = support.read_raw(previous._path(path), 4 * 1024 * 1024)
    require(b"<!DOCTYPE" not in raw and b"<!ENTITY" not in raw)
    report = ElementTree.fromstring(raw)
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
    for item in cases[0].findall("properties/property"):
        name = item.get("name")
        require(type(name) is str and name not in props)
        props[name] = item.get("value")
    claims = CLAIMS | ({BROWSER_CLAIM} if with_browser else set())
    require(
        set(props)
        == claims
        | {
            "owned_test_identity",
            "owned_database_cleanup_confirmed",
            "restored_test_identity",
            "restored_database_cleanup_confirmed",
            "artifact_directory",
        }
    )
    require(
        all(
            props[k] == "True"
            for k in claims
            | {"owned_database_cleanup_confirmed", "restored_database_cleanup_confirmed"}
        )
    )
    source = previous._identity(previous.boundary._json(props["owned_test_identity"]))
    target = target_identity(previous.boundary._json(props["restored_test_identity"]))
    require(source["database"] != target["database"] and source["oid"] != target["oid"])
    require(all(source[k] == target[k] for k in ("owner", "owner_oid", "system_identifier")))
    directory = previous._path(Path(props["artifact_directory"]), parent=ARTIFACTS)
    require(
        directory.name not in old_directories
        and re.fullmatch(r"backup-schedule-normal-[a-f0-9]{32}", directory.name)
    )
    record = previous._read(directory / "receipt.json")
    require(record["contract"] == "local-backup-schedule-normal-process/v1")
    require(record["status"] == ("passed" if with_browser else "backend_verified"))
    require(
        record["schema_revision"] == SCHEMA
        and type(record["api_port"]) is int
        and record["api_port"] == API_PORT
    )
    replay = revalidate(directory)
    require(replay["source"] == source == record["identity"])
    require(replay["target"] == target == record["target_identity"])
    require(replay["browser_verified"] is with_browser)
    return {
        "resources": [source, target],
        "live": {"directory": str(directory), "identity": source, "target_identity": target},
    }


def api_port_free():
    from laicai.platform.local_control import _listeners

    require(not _listeners(API_PORT))


def run(*, with_browser=False):
    require(type(with_browser) is bool)
    next_boundary = admit_window()
    require(not any(key.upper().startswith("PG") for key in os.environ))
    previous.port_free()
    api_port_free()
    require(
        sys.platform == "win32"
        and PYTHON.is_file()
        and all((BIN / name).is_file() for name in ("initdb.exe", "postgres.exe", "pg_ctl.exe"))
    )
    started, initial = time.monotonic(), source_manifest()
    deadline = started + MAX_SECONDS
    output = ARTIFACTS / ("backup-schedule-pg-cluster-" + uuid4().hex)
    private._private_container(output)
    data, credential_path = output / "data", output / "initdb-password.tmp"
    receipt = {
        "contract": CONTRACT,
        "status": "unknown",
        "with_browser": with_browser,
        "next_real_boundary": next_boundary,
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
            "normal_worker_subprocesses": False,
            "normal_api_subprocesses": True,
            "normal_four_width_browser": with_browser,
            "same_api_dist": True,
            "original_restricted_historical_inputs": False,
            "powershell_start_stop": True,
            "worker": False,
            "api": True,
            "api_port": API_PORT,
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
                "-c",
                "timezone=UTC",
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
        child_env["LAICAI_BACKUP_SCHEDULE_BROWSER_ACCEPTANCE"] = "1" if with_browser else "0"
        child_env.update(
            {
                "LAICAI_RELEASE_RESULTS_TEST_ADMIN_URL": "postgresql+psycopg://laicai:"
                + credential
                + "@127.0.0.1:15432/laicai_test_release_results_admin",
                "LAICAI_RELEASE_RESULTS_CASE_DEADLINE": (
                    datetime.now(UTC) + timedelta(seconds=TEST_SECONDS)
                ).isoformat(),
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
                api_port_free()
                require(credential_path.resolve().parent == output.resolve())
                credential_path.unlink()
                receipt.update(
                    status="passed" if with_browser else "backend_verified", cleanup_confirmed=True
                )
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
            "Usage: accept_backup_schedule_pg.py --run [--with-browser] "
            "(new owned TEST cluster only)"
        )
        return 0
    if argv not in (["--run"], ["--run", "--with-browser"]):
        print("BACKUP_SCHEDULE_PG_ARGUMENTS_INVALID")
        return 2
    try:
        receipt = run(with_browser=argv == ["--run", "--with-browser"])
        print(
            "BACKUP_SCHEDULE_PG_"
            + (
                "PASSED"
                if receipt["status"] == "passed"
                else "BACKEND_VERIFIED"
                if receipt["status"] == "backend_verified"
                else "UNKNOWN"
            )
        )
        return 0 if receipt["status"] in {"passed", "backend_verified"} else 3
    except BaseException:
        print(UNKNOWN)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
