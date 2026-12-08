"""Finite owned PG17 schedule reference acceptance; no retained target or forced cleanup.

Only --run allocates. A child with unknown exit retains its resources. The
shared primitives identify exact process handles/data directories, not ports.
"""

import base64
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
UNKNOWN = "EXCHANGE_SCHEDULE_PG_OUTCOME_UNCONFIRMED"
CASES = dict.fromkeys(
    (
        "test_roundtrip_idempotency_and_read_only_projection_preserve_all_saved_state",
        "test_concurrent_identical_registration_has_one_unchanged_database_clock",
        "test_immutable_rewrites_and_nonempty_downgrade_are_rejected",
        "test_shape_size_finite_clock_and_id_constraints_reject_without_history_changes",
        "test_newest_bad_receipt_is_rejected_without_old_good_fallback",
        "test_equal_recorded_clocks_use_id_descending_and_empty_is_none",
    ),
    "tests.test_exchange_schedule_pg",
)
CASES["test_actual_sources_store_and_normal_asgi_reference_preserve_readonly_database"] = (
    "tests.test_exchange_schedule_live_pg"
)
LIVE_SOURCES = (
    ("rule_notice", "758840542d49dd5d448a4ff8f42e9210085afef7b5e5c01d2f56adfc4c8151c4", 33615),
    ("rules", "fc922c433438b2636cb631eab25cca405209712acbb6aaded768c45456ff8888", 65302),
    ("deferred", "f4a0d0976a01e3e95f82460170900993824b70d91183e42d09e13ba10a9958c5", 16476),
    ("holidays", "090c75b3fb9bbcbd447fd93607e28cca821603b897a58ef7df84eb05ea4be841", 28062),
)


def verify_live_evidence(directory):
    """Reopen original bodies and complete fingerprints, not only a passed flag."""
    receipt = support.read(directory / "receipt.json")
    payload_raw = support.read_raw(directory / "payload.json", 1024 * 1024)
    payload = support.read(directory / "payload.json", 1024 * 1024)
    canonical = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    ).encode()
    expected_scope = {
        "real_sources": True,
        "postgresql": True,
        "normal_asgi_get": True,
        "tcp_api": False,
        "browser": False,
        "worker": False,
        "actual_opening": False,
        "financial_permission": False,
    }
    if (
        receipt.get("contract") != "exchange-schedule-live-pg/v1"
        or receipt.get("status") != "passed"
        or type(receipt.get("source_collection_calls")) is not int
        or receipt["source_collection_calls"] != 1
        or receipt.get("all_reads_preserved_published_fingerprint") is not True
        or receipt.get("source_and_financial_approvals_unchanged") is not True
        or receipt.get("scope") != expected_scope
        or payload_raw != canonical
        or receipt.get("evidence_id") != hashlib.sha256(canonical).hexdigest()
        or set(payload) != {"contract", "documents"}
        or payload["contract"] != "sse-regular-session-source/v1"
        or type(payload["documents"]) is not list
        or len(payload["documents"]) != 4
        or type(receipt.get("original_files")) is not list
        or len(receipt["original_files"]) != 4
        or type(receipt.get("responses")) is not list
        or len(receipt["responses"]) != 4
    ):
        raise support.Rejected()

    def original(proof):
        if (
            type(proof) is not dict
            or set(proof) != {"filename", "sha256", "byte_length"}
            or type(proof["filename"]) is not str
            or re.fullmatch(r"[a-z_-]+[.](?:json|html|docx)", proof["filename"]) is None
            or type(proof["byte_length"]) is not int
            or not 0 < proof["byte_length"] <= 1048576
        ):
            raise support.Rejected()
        raw = support.read_raw(directory / proof["filename"], 1024 * 1024)
        if len(raw) != proof["byte_length"] or hashlib.sha256(raw).hexdigest() != proof["sha256"]:
            raise support.Rejected()
        return raw

    if original(receipt["payload_file"]) != canonical:
        raise support.Rejected()
    for source, document, proof in zip(
        LIVE_SOURCES, payload["documents"], receipt["original_files"], strict=True
    ):
        kind, digest, length = source
        expected_name = kind + (".docx" if kind in {"rules", "deferred"} else ".html")
        if (
            proof.get("filename") != expected_name
            or document.get("kind") != kind
            or document.get("sha256") != proof.get("sha256")
            or proof.get("sha256") != digest
            or document.get("byte_length") != proof.get("byte_length")
            or proof.get("byte_length") != length
            or base64.b64decode(document["body_base64"], validate=True) != original(proof)
        ):
            raise support.Rejected()
    response_names = (
        "public-response.json",
        "stock-public-response.json",
        "readiness-response.json",
        "inventory-response.json",
    )
    for index, (proof, filename) in enumerate(
        zip(receipt["responses"], response_names, strict=True)
    ):
        if (
            proof.get("filename") != filename
            or type(proof.get("status")) is not int
            or (proof["status"] != 200 or proof.get("cache_control") != "no-store")
        ):
            raise support.Rejected()
        body = json.loads(
            original({key: proof[key] for key in ("filename", "sha256", "byte_length")})
        )
        if index < 2:
            reference = body.get("reference")
            if (
                type(reference) is not dict
                or reference.get("evidence_id") != receipt["evidence_id"]
                or reference.get("simulation_enabled") is not False
                or reference.get("exception_coverage") != "unverified"
            ):
                raise support.Rejected()
        elif (
            body.get("simulation_enabled") is not False
            or body.get("formal_data_ready") is not False
        ):
            raise support.Rejected()
    initial = support.read(directory / "fingerprint-initial.json")
    published = support.read(directory / "fingerprint-published.json")
    final = support.read(directory / "fingerprint-final.json")
    policies = support.read(directory / "policies-initial.json")
    final_policies = support.read(directory / "policies-final.json")
    if (
        policies != final_policies
        or policies.get("formal_predictions") != {}
        or policies.get("derived_exports") != []
        or policies.get("valuation_approvals") != 0
        or policies.get("corporate_finalization_approvals") != 0
        or type(policies.get("backtest_execution")) is not dict
        or any(value is not False for value in policies["backtest_execution"].values())
        or policies.get("financial_provider_counts")
        != {"readiness": 0, "resume": 0, "benchmark": 0, "corporate": 0, "valuation": 0}
        or policies.get("financial_registry_approvals")
        != {"readiness": 0, "resume": 0, "benchmark": 0, "corporate": 0}
        or policies.get("financial_registry_known_cases")
        != {"readiness": 0, "resume": 0, "benchmark": 0, "corporate": 0}
    ):
        raise support.Rejected()
    if (
        len(initial) != 70
        or set(initial) != set(published)
        or {key for key in initial if initial[key] != published[key]}
        != {"market_exchange_schedule_receipts"}
        or published["market_exchange_schedule_receipts"].get("count") != 1
        or published != final
    ):
        raise support.Rejected()
    return receipt["evidence_id"]


def source_manifest():
    """Hash source inputs at both ends, not an inference of continuous immutability."""
    paths = {
        path
        for folder in ("backend/src", "backend/migrations", "backend/tests")
        for path in (ROOT / folder).rglob("*.py")
    }
    paths.update(
        ROOT / "scripts" / name
        for name in (
            "accept_exchange_schedule_pg.py",
            "test_accept_exchange_schedule_pg.py",
            "accept_fund_cash_recovery_pg.py",
            "verify_restore.py",
        )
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
        or {case.get("name") for case in cases} != set(CASES)
        or any(list(report.iter(kind)) for kind in ("failure", "error", "skipped"))
        or any(case.get("classname") != CASES[case.get("name")] for case in cases)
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
            or re.fullmatch(r"exchange-schedule-(?:live-)?pg-[0-9a-f]{32}", directory.name) is None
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
        if case.get("classname") == "tests.test_exchange_schedule_live_pg":
            verify_live_evidence(directory)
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
    output = ARTIFACTS / ("exchange-schedule-cluster-" + uuid4().hex)
    output.mkdir(exist_ok=False)
    data, pwfile = output / "data", output / "initdb-password.tmp"
    receipt = {
        "contract": "exchange-schedule-cluster/v1",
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
            "external_sources": True,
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
            LAICAI_EXCHANGE_SCHEDULE_PG="1",
            LAICAI_EXCHANGE_SCHEDULE_LIVE_PG="1",
            LAICAI_E2E_DATABASE_ISOLATED="1",
            LAICAI_EXCHANGE_SCHEDULE_TEST_ADMIN_URL="postgresql+psycopg://laicai:"
            + password
            + "@127.0.0.1:15432/laicai_test_exchange_schedule_admin",
            PYTHONPATH=str(ROOT / "backend/src"),
        )
        spawned = True
        tests = start(
            "pytest",
            [
                str(PYTHON),
                "-m",
                "pytest",
                "backend/tests/test_exchange_schedule_pg.py",
                "backend/tests/test_exchange_schedule_live_pg.py",
                "-q",
                "--tb=no",
                "--junitxml=" + str(output / "junit.xml"),
            ],
            child_env,
        )
        code = terminal("pytest", tests, 180)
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
            "Usage: python scripts/accept_exchange_schedule_pg.py --run "
            "(new owned PG17 cluster, four fixed public sources, finite SQL/ASGI only)"
        )
        return 0
    if args != ["--run"]:
        print('{"status":"rejected","reason_code":"EXCHANGE_SCHEDULE_PG_RUN_REQUIRED"}')
        return 2
    try:
        return run()
    except BaseException:
        print(json.dumps({"status": "unknown", "reason_code": UNKNOWN}))
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
