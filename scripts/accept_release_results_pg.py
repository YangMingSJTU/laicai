"""Explicit fresh private PG17 acceptance; default help allocates nothing.

--run checks the exact directory PG case. --run --with-browser additionally
checks the independently sealed normal TCP/built UI case in the same cluster.
--report-links selects the independent old-report link/reload/history acceptance.
--report-exports selects explicit authorized download and closed-error acceptance.
Unknown outcomes retain the cluster, credential, databases and originals.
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
CONTRACT = "release-results-pg-cluster/v1"
SCHEMA = "0046_forward_simulation"
UNKNOWN = "RELEASE_RESULTS_PG_CLUSTER_OUTCOME_UNCONFIRMED"
CASE = "test_exact_release_directories_page_beyond_one_hundred_without_financial_or_source_work"
LIVE_CASE = "test_normal_exact_release_tcp_and_four_width_built_results"
TEST = "backend/tests/test_release_results_pg.py::" + CASE
LIVE_TEST = "backend/tests/test_release_results_live_pg.py::" + LIVE_CASE
REPORT_CONTRACT = "release-report-link-pg-cluster/v1"
REPORT_UNKNOWN = "RELEASE_REPORT_LINK_PG_CLUSTER_OUTCOME_UNCONFIRMED"
REPORT_CASE = "test_exact_old_report_target_without_directory_scan_preserves_all_database_state"
REPORT_LIVE_CASE = "test_normal_old_report_links_reload_and_native_history"
REPORT_TEST = "backend/tests/test_release_report_target_pg.py::" + REPORT_CASE
REPORT_LIVE_TEST = "backend/tests/test_release_report_link_live_pg.py::" + REPORT_LIVE_CASE
TEST_SECONDS, MAX_SECONDS = 220, 300
FLAGS = ("LAICAI_RELEASE_RESULTS_PG_ACCEPTANCE", "LAICAI_E2E_DATABASE_ISOLATED")


def require(condition):
    if not condition:
        raise support.Rejected()


def _mode(report_links, report_exports=False):
    require(type(report_links) is bool)
    require(type(report_exports) is bool and not (report_links and report_exports))
    if report_exports:
        return {
            "contract": "release-report-export-pg-cluster/v1",
            "unknown": "RELEASE_REPORT_EXPORT_PG_CLUSTER_OUTCOME_UNCONFIRMED",
            "output_prefix": "release-report-export-pg-cluster-",
            "case": "test_normal_report_exports_are_readonly_and_recheck_permission",
            "case_module": "tests.test_release_report_export_pg",
            "test": (
                "backend/tests/test_release_report_export_pg.py::"
                "test_normal_report_exports_are_readonly_and_recheck_permission"
            ),
            "claims": {
                "normal_fixture_json_csv_and_closed_http_errors",
                "exports_unchanged_69_tables_106_protections_13_sequences",
            },
            "live_case": "test_normal_report_export_downloads_in_four_width_built_ui",
            "live_module": "tests.test_release_report_export_live_pg",
            "live_test": (
                "backend/tests/test_release_report_export_live_pg.py::"
                "test_normal_report_export_downloads_in_four_width_built_ui"
            ),
            "live_contract": "release-report-export-normal-tcp-built/v1",
            "live_prefix": "release-report-export-normal-",
            "live_flag": "LAICAI_RELEASE_REPORT_EXPORT_LIVE_E2E",
            "helper": "release_report_export_live_pg",
            "stdout": "RELEASE_REPORT_EXPORT_PG_",
        }
    return {
        "contract": REPORT_CONTRACT if report_links else CONTRACT,
        "unknown": REPORT_UNKNOWN if report_links else UNKNOWN,
        "output_prefix": "release-report-link-pg-cluster-"
        if report_links
        else "release-results-pg-cluster-",
        "case": REPORT_CASE if report_links else CASE,
        "case_module": "tests.test_release_report_target_pg"
        if report_links
        else "tests.test_release_results_pg",
        "test": REPORT_TEST if report_links else TEST,
        "claims": (
            {
                "direct_target_beyond_latest_one_hundred",
                "direct_get_unchanged_69_tables_106_protections_13_sequences",
            }
            if report_links
            else {
                "normal_test_openings_and_single_synchronous_job_not_worker",
                "get_whole_database_unchanged_69_tables_106_protections_13_sequences",
            }
        ),
        "live_case": REPORT_LIVE_CASE if report_links else LIVE_CASE,
        "live_module": "tests.test_release_report_link_live_pg"
        if report_links
        else "tests.test_release_results_live_pg",
        "live_test": REPORT_LIVE_TEST if report_links else LIVE_TEST,
        "live_contract": "release-report-link-normal-tcp-built/v1"
        if report_links
        else "release-results-normal-tcp-built/v1",
        "live_prefix": "release-report-link-normal-" if report_links else "release-results-normal-",
        "live_flag": "LAICAI_RELEASE_REPORT_LINK_LIVE_E2E"
        if report_links
        else "LAICAI_RELEASE_RESULTS_LIVE_E2E",
        "helper": "release_report_link_live_pg" if report_links else "release_results_live_pg",
        "stdout": "RELEASE_REPORT_LINK_PG_" if report_links else "RELEASE_RESULTS_PG_",
    }


def source_manifest():
    result = previous.source_manifest()
    require(
        {"scripts/accept_release_results_pg.py", "scripts/test_accept_release_results_pg.py"}
        <= set(result)
    )
    return result


def revalidate(directory, *, report_links=False, report_exports=False):
    mode = _mode(report_links, report_exports)
    for folder in ("backend/src", "backend/tests"):
        sys.path.insert(0, str(ROOT / folder))
    return importlib.import_module(mode["helper"]).revalidate(directory)


def resources_from_xml(
    path, old_directories, *, with_browser=False, report_links=False, report_exports=False
):
    mode = _mode(report_links, report_exports)
    report = ElementTree.fromstring(support.read_raw(previous._path(path), 4 * 1024 * 1024))
    cases, suites = list(report.iter("testcase")), list(report.iter("testsuite"))
    expected = {(mode["case"], mode["case_module"])}
    if with_browser:
        expected.add((mode["live_case"], mode["live_module"]))
    require(len(cases) == len(expected) and len(suites) == 1)
    require({(c.get("name"), c.get("classname")) for c in cases} == expected)
    require(
        all(
            suites[0].get(k) == v
            for k, v in {
                "tests": str(len(expected)),
                "failures": "0",
                "errors": "0",
                "skipped": "0",
            }.items()
        )
    )
    require(not any(list(report.iter(k)) for k in ("failure", "error", "skipped")))
    resources, live = [], None
    for case in cases:
        props = {}
        for prop in case.findall("properties/property"):
            name = prop.get("name")
            require(type(name) is str and name not in props)
            props[name] = prop.get("value")
        names = {"owned_test_identity", "owned_database_cleanup_confirmed"}
        is_live = case.get("name") == mode["live_case"]
        if is_live:
            names.add("artifact_directory")
        else:
            names.update(mode["claims"])
        require(set(props) == names and props["owned_database_cleanup_confirmed"] == "True")
        if not is_live:
            require(all(props[k] == "True" for k in names - {"owned_test_identity"}))
        identity = previous._identity(previous.boundary._json(props["owned_test_identity"]))
        resources.append(identity)
        if is_live:
            directory = previous._path(Path(props["artifact_directory"]), parent=ARTIFACTS)
            require(
                directory.name not in old_directories
                and re.fullmatch(re.escape(mode["live_prefix"]) + r"[0-9a-f]{32}", directory.name)
                is not None
            )
            receipt = previous._read(directory / "receipt.json")
            require(
                receipt["contract"] == mode["live_contract"]
                and receipt["status"] == "passed"
                and receipt["schema_revision"] == SCHEMA
            )
            require(previous._identity(receipt["identity"]) == identity)
            reopened = (
                revalidate(directory, report_exports=True)
                if report_exports
                else revalidate(directory, report_links=True)
                if report_links
                else revalidate(directory)
            )
            require(previous._identity(reopened) == identity)
            # This API is a normal Uvicorn thread, NOT a native child process.
            # The independent revalidator reopens its original lifecycle proof,
            # actual HTTP/UI bytes and WinJob executor terminal result.
            live = {"directory": str(directory), "identity": identity}
    require(len({x["database"] for x in resources}) == len(expected))
    require(len({x["oid"] for x in resources}) == len(expected))
    return {"resources": resources, "live": live}


def run(*, with_browser=False, report_links=False, report_exports=False):
    require(type(with_browser) is bool)
    mode = _mode(report_links, report_exports)
    require(not any(key.upper().startswith("PG") for key in os.environ))
    previous.port_free()
    require(
        sys.platform == "win32"
        and PYTHON.is_file()
        and all((BIN / name).is_file() for name in ("initdb.exe", "postgres.exe", "pg_ctl.exe"))
    )
    started, initial = time.monotonic(), source_manifest()
    deadline = started + MAX_SECONDS
    output = ARTIFACTS / (mode["output_prefix"] + uuid4().hex)
    private._private_container(output)
    data, pwfile = output / "data", output / "initdb-password.tmp"
    receipt = {
        "contract": mode["contract"],
        "status": "unknown",
        "reason_code": mode["unknown"],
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
            **(
                {"report_export_pg": True}
                if report_exports
                else {"report_link_pg": True}
                if report_links
                else {"directory_pg": True}
            ),
            "normal_tcp_built_ui": with_browser,
            "api_child_process": False,
            "worker": False,
            "monitor": False,
            "auth": False,
            "test_seconds": TEST_SECONDS,
            "total_seconds": MAX_SECONDS,
        },
    }
    support.write(output / "source-initial.json", initial)
    support.write(output / "owner.json", {"directory": str(output), "created_at": support.stamp()})
    password, env = secrets.token_hex(32), support.environment()
    server = baseline = resources = None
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
        receipt["processes"][name].update(exit_code=code, finished_at=support.stamp())
        return code

    def absent():
        with support.connect(password) as connection:
            support.identity(connection, data, server)
            for identity in resources:
                previous._cluster_membership(connection, identity)
            support.absent(connection, resources)
            result = support.catalog(connection)
            require(result == baseline)
            return result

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
                "LAICAI_RELEASE_RESULTS_TEST_ADMIN_URL": "postgresql+psycopg://laicai:"
                + password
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
        tests = [mode["test"]]
        if with_browser:
            tests.append(mode["live_test"])
            child_env[mode["live_flag"]] = "1"
        child = start(
            "pytest",
            [
                str(PYTHON),
                "-m",
                "pytest",
                *tests,
                "-q",
                "--tb=no",
                "--junitxml=" + str(output / "junit.xml"),
            ],
            child_env,
        )
        require(terminal("pytest", child, min(TEST_SECONDS, deadline - time.monotonic() - 20)) == 0)
        verified = resources_from_xml(
            output / "junit.xml",
            old_directories,
            with_browser=with_browser,
            report_links=report_links,
            report_exports=report_exports,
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
        print(
            "Usage: accept_release_results_pg.py --run "
            "[--report-links|--report-exports] [--with-browser] "
            "(new owned TEST cluster only)"
        )
        return 0
    if argv not in (
        ["--run"],
        ["--run", "--with-browser"],
        ["--run", "--report-links"],
        ["--run", "--report-links", "--with-browser"],
        ["--run", "--report-exports"],
        ["--run", "--report-exports", "--with-browser"],
    ):
        print("RELEASE_RESULTS_PG_ARGUMENTS_INVALID")
        return 2
    report_links = "--report-links" in argv
    report_exports = "--report-exports" in argv
    mode = _mode(report_links, report_exports)
    try:
        options = {"with_browser": "--with-browser" in argv, "report_links": report_links}
        if report_exports:
            options["report_exports"] = True
        receipt = run(**options)
        print(mode["stdout"] + ("PASSED" if receipt["status"] == "passed" else "UNKNOWN"))
        return 0 if receipt["status"] == "passed" else 3
    except BaseException:
        print(mode["stdout"] + "UNKNOWN" if report_links or report_exports else UNKNOWN)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
