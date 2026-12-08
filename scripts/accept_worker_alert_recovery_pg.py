"""One fresh private PG17 cluster for the finite Worker-alert recovery chain.

Only exact --run allocates. Unknown original exits or validation/cleanup outcomes
retain this new cluster, private credential and evidence. Never adopt, kill,
force-disconnect, reclassify an old run or touch the daily application.
"""

import hashlib
import importlib
import json
import os
import re
import secrets
import sys
from pathlib import Path
from uuid import uuid4
from xml.etree import ElementTree

import accept_current_worker_partial_backup_pg as boundary
import accept_fund_cash_recovery_pg as support
import accept_local_backup_pg as private

ROOT, ARTIFACTS, BIN, PYTHON = support.ROOT, support.ARTIFACTS, support.BIN, support.PYTHON
SCHEMA = "0046_forward_simulation"
CONTRACT = "worker-alert-recovery-cluster/v1"
CASE_CONTRACT = "worker-alert-recovery-acceptance/v1"
UNKNOWN = "WORKER_ALERT_RECOVERY_CLUSTER_OUTCOME_UNCONFIRMED"
CASE = "test_persistent_confirmation_fault_recovery_reaches_open_page"
TEST = "backend/tests/test_current_worker_alert_pg.py::" + CASE
TEST_SECONDS = 420
FLAGS = (
    "LAICAI_WORKER_ALERT_RECOVERY_ACCEPTANCE",
    "LAICAI_CURRENT_API_MONITOR_ACCEPTANCE",
    "LAICAI_WORKER_ALERT_LIVE_E2E",
    "LAICAI_E2E_DATABASE_ISOLATED",
)
IDENTITY_KEYS = {"database", "oid", "owner", "owner_oid", "marker", "system_identifier"}
FRONTEND_SUFFIXES = {
    ".ts",
    ".tsx",
    ".mts",
    ".cts",
    ".js",
    ".jsx",
    ".mjs",
    ".cjs",
    ".css",
    ".scss",
    ".html",
    ".json",
    ".yaml",
    ".yml",
}


def _require(condition):
    if not condition:
        raise support.Rejected()


def _path(path, *, parent=None):
    _require(
        isinstance(path, Path)
        and path.is_absolute()
        and ".." not in path.parts
        and not str(path).startswith(("\\\\", "//"))
        and not any(p.is_symlink() or p.is_junction() for p in (path, *path.parents))
        and path.exists()
    )
    if parent is not None:
        _require(path.parent == parent)
    return path


def _read(path, limit=16 * 1024 * 1024):
    _path(path)

    def pairs(items):
        result = {}
        for key, value in items:
            _require(key not in result)
            result[key] = value
        return result

    def invalid(_):
        raise support.Rejected()

    return json.loads(
        support.read_raw(path, limit), object_pairs_hook=pairs, parse_constant=invalid
    )


def source_manifest():
    """Endpoint inventory of runtime, migrations, helpers and built-client inputs.

    dist, dependencies and generated artifacts are not source. The root builds
    before admission; this parent never installs dependencies or builds assets.
    """
    paths = {
        p
        for folder in ("backend/src", "backend/migrations", "backend/tests", "scripts")
        for p in (ROOT / folder).rglob("*.py")
    }
    paths.update(
        p
        for folder in ("frontend/src", "frontend/e2e")
        for p in (ROOT / folder).rglob("*")
        if p.is_file() and p.suffix in FRONTEND_SUFFIXES
    )
    paths.update(
        p for p in (ROOT / "frontend").glob("*") if p.is_file() and p.suffix in FRONTEND_SUFFIXES
    )
    _require(
        {
            ROOT / "scripts/accept_worker_alert_recovery_pg.py",
            ROOT / "scripts/test_accept_worker_alert_recovery_pg.py",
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


def port_free():
    # The shared read-only guard checks IPv4/IPv6 ALL local TCP states, followed
    # by a short exclusive bind. It never stops an existing port occupant.
    boundary.port_free()


def _identity(value):
    _require(type(value) is dict and set(value) == IDENTITY_KEYS)
    _require(
        type(value["database"]) is str
        and re.fullmatch(r"laicai_test_process_[0-9a-f]{32}", value["database"]) is not None
        and type(value["marker"]) is str
        and re.fullmatch(r"laicai-process-smoke-owner:[0-9a-f]{32}", value["marker"]) is not None
        and value["owner"] == "laicai"
        and type(value["owner"]) is str
        and all(type(value[k]) is int and 0 < value[k] < 2**32 for k in ("oid", "owner_oid"))
        and type(value["system_identifier"]) is str
        and re.fullmatch(r"[1-9][0-9]{0,19}", value["system_identifier"]) is not None
        and int(value["system_identifier"]) < 2**64
    )
    return dict(value)


def _revalidate(directory):
    for folder in ("backend/src", "backend/tests"):
        sys.path.insert(0, str(ROOT / folder))
    return importlib.import_module("current_worker_alert_acceptance").revalidate(directory)


def resources_from_xml(path, previous):
    report = ElementTree.fromstring(support.read_raw(_path(path), 4 * 1024 * 1024))
    cases, suites = list(report.iter("testcase")), list(report.iter("testsuite"))
    _require(
        len(cases) == len(suites) == 1
        and all(
            suites[0].get(k) == v
            for k, v in {"tests": "1", "errors": "0", "failures": "0", "skipped": "0"}.items()
        )
        and cases[0].get("name") == CASE
        and cases[0].get("classname") == "tests.test_current_worker_alert_pg"
        and not any(list(report.iter(kind)) for kind in ("failure", "error", "skipped"))
    )
    paths = [
        item.get("value")
        for item in cases[0].findall("properties/property")
        if item.get("name") == "artifact_directory"
    ]
    _require(len(paths) == 1 and type(paths[0]) is str)
    directory = _path(Path(paths[0]), parent=ARTIFACTS)
    _require(
        directory.name not in previous
        and re.fullmatch(r"worker-alert-recovery-[0-9a-f]{32}", directory.name) is not None
    )
    receipt = _read(directory / "receipt.json")
    _require(
        type(receipt) is dict
        and receipt["contract"] == CASE_CONTRACT
        and receipt["status"] == "passed"
        and receipt["schema_revision"] == SCHEMA
        and receipt["cleanup_confirmed"] is True
    )
    source = _identity(receipt["source_identity"])
    _require(_identity(_revalidate(directory)) == source)
    return {"directory": str(directory), **source}


def native_exit_checks(directory):
    """Read original child proofs and observe OS births; never signal a process."""
    receipt = _read(directory / "receipt.json")
    checks, identities = {}, []
    for name in ("api", "worker"):
        child = receipt[name]
        _require(
            type(child) is dict
            and type(child["pid"]) is int
            and 0 < child["pid"] < 2**32
            and type(child["exit_code"]) is int
            and child["exit_code"] == 0
        )
        birth = child["process_identity"]
        _require(
            type(birth) is dict
            and set(birth) == {"pid", "created_at_ticks", "witness"}
            and type(birth["pid"]) is int
            and birth["pid"] == child["pid"]
            and birth["witness"] == "original_windows_process_handle"
            and type(birth["created_at_ticks"]) is str
            and re.fullmatch(r"[1-9][0-9]{0,19}", birth["created_at_ticks"]) is not None
            and int(birth["created_at_ticks"]) < 2**64
        )
        observed = boundary._native_exit(birth)
        _require(
            type(observed) is dict
            and set(observed) == {*birth, "state"}
            and all(observed[key] == value for key, value in birth.items())
            and observed["state"]
            in {
                "absent",
                "original_birth_exited_zero",
                "original_birth_absent_pid_reused",
            }
        )
        checks[name] = observed
        identities.append((birth["pid"], birth["created_at_ticks"]))
    _require(len(set(identities)) == 2)
    ui = receipt["ui"]
    _require(
        type(ui) is dict
        and type(ui["runner_exit_code"]) is int
        and ui["runner_exit_code"] == 0
        and ui["runner_exit_confirmed"] is True
        and ui["descendants_confirmed"] is True
        and ui["witness"] == "original_job_executor_result"
    )
    # This is the original Job executor's result, not an independent browser
    # process birth or a claim derived from Playwright proof JSON alone.
    checks["browser"] = {
        key: ui[key]
        for key in (
            "runner_exit_code",
            "runner_exit_confirmed",
            "descendants_confirmed",
            "witness",
        )
    }
    return checks


def _cluster_membership(connection, resource):
    system, owner = connection.execute(
        "SELECT (pg_control_system()).system_identifier::text,"
        "(SELECT oid::bigint FROM pg_roles WHERE rolname=current_user)"
    ).fetchone()
    _require(
        type(system) is str
        and type(owner) is int
        and resource["system_identifier"] == system
        and resource["owner_oid"] == owner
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
    output = ARTIFACTS / ("worker-alert-recovery-cluster-" + uuid4().hex)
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
            "synthetic_test": True,
            "persistent_worker": True,
            "normal_api_monitor": True,
            "four_browser_projects": True,
            "real_permissions": False,
            "pytest_seconds": TEST_SECONDS,
        },
    }
    support.write(output / "owner.json", {"directory": str(output), "created_at": support.stamp()})
    support.write(output / "source-initial.json", initial)
    password, env = secrets.token_hex(32), support.environment()
    baseline = resource = server = None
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
        child_env.update(dict.fromkeys(FLAGS, "1"))
        child_env.update(
            LAICAI_WORKER_ALERT_TEST_ADMIN_URL="postgresql+psycopg://laicai:"
            + password
            + "@127.0.0.1:15432/laicai_test_worker_alert_admin",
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
        resource = resources_from_xml(output / "junit.xml", previous)
        receipt["resource"] = resource
        receipt["native_exit_checks"] = native_exit_checks(Path(resource["directory"]))
        with support.connect(password) as connection:
            support.identity(connection, data, server)
            _cluster_membership(connection, resource)
            support.absent(connection, [resource])
            after = support.catalog(connection)
            _require(after == baseline)
        receipt.update(system_databases_after=after, owned_database_name_and_oid_absent=True)
        final = source_manifest()
        support.write(output / "source-final.json", final)
        receipt["source_endpoints_match"] = final == initial
        _require(receipt["source_endpoints_match"])
        completed = True
    except BaseException:
        pass
    finally:
        if completed and resource is not None and server is not None and baseline is not None:
            try:
                with support.connect(password) as connection:
                    support.identity(connection, data, server)
                    _cluster_membership(connection, resource)
                    support.absent(connection, [resource])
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
            "Usage: python scripts/accept_worker_alert_recovery_pg.py --run "
            "(new owned TEST cluster only)"
        )
        return 0
    if args != ["--run"]:
        print('{"status":"rejected","reason_code":"WORKER_ALERT_RECOVERY_RUN_REQUIRED"}')
        return 2
    try:
        return run()
    except BaseException:
        print(json.dumps({"status": "unknown", "reason_code": UNKNOWN}))
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
