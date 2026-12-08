"""Pure new-cluster parent checks; every native process and PG connection is fake."""

import importlib
import json
from contextlib import nullcontext
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from xml.etree import ElementTree

import accept_worker_alert_recovery_pg as runner
import pytest


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, sort_keys=True), encoding="utf-8")


def identity():
    return {
        "database": "laicai_test_process_" + "a" * 32,
        "oid": 16384,
        "owner": "laicai",
        "owner_oid": 10,
        "marker": "laicai-process-smoke-owner:" + "b" * 32,
        "system_identifier": "12345678901234567890",
    }


def child_records():
    return {
        **{
            name: {
                "pid": pid,
                "exit_code": 0,
                "process_identity": {
                    "pid": pid,
                    "created_at_ticks": str(100000 + pid),
                    "witness": "original_windows_process_handle",
                },
            }
            for name, pid in (("api", 2001), ("worker", 2002))
        },
        "ui": {
            "runner_exit_code": 0,
            "runner_exit_confirmed": True,
            "descendants_confirmed": True,
            "witness": "original_job_executor_result",
        },
    }


@pytest.fixture
def evidence(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "ARTIFACTS", tmp_path)
    directory = tmp_path / ("worker-alert-recovery-" + "a" * 32)
    directory.mkdir()
    receipt = {
        "contract": runner.CASE_CONTRACT,
        "status": "passed",
        "schema_revision": runner.SCHEMA,
        "cleanup_confirmed": True,
        "source_identity": identity(),
    }
    write(directory / "receipt.json", receipt)
    report = ElementTree.Element("testsuites")
    suite = ElementTree.SubElement(
        report, "testsuite", tests="1", failures="0", errors="0", skipped="0"
    )
    case = ElementTree.SubElement(
        suite, "testcase", classname="tests.test_current_worker_alert_pg", name=runner.CASE
    )
    props = ElementTree.SubElement(case, "properties")
    ElementTree.SubElement(props, "property", name="artifact_directory", value=str(directory))
    xml = tmp_path / "junit.xml"
    ElementTree.ElementTree(report).write(xml)
    calls = []
    monkeypatch.setattr(runner, "_revalidate", lambda path: calls.append(path) or identity())
    return SimpleNamespace(
        directory=directory, xml=xml, report=report, receipt=receipt, calls=calls
    )


def test_exact_original_case_and_reopened_business_validator(evidence):
    e = evidence
    assert runner.resources_from_xml(e.xml, set()) == {"directory": str(e.directory), **identity()}
    assert e.calls == [e.directory]


@pytest.mark.parametrize(
    "kind",
    [
        "failure",
        "error",
        "skipped",
        "wrong-name",
        "wrong-class",
        "duplicate",
        "wrong-total",
        "duplicate-property",
        "old-directory",
    ],
)
def test_junit_must_be_one_fresh_original_passing_case(evidence, kind):
    e = evidence
    case = next(e.report.iter("testcase"))
    if kind in {"failure", "error", "skipped"}:
        ElementTree.SubElement(case, kind)
    elif kind == "wrong-name":
        case.set("name", "historical_confirmation_case")
    elif kind == "wrong-class":
        case.set("classname", "tests.test_current_worker_partial_backup_pg")
    elif kind == "duplicate":
        next(e.report.iter("testsuite")).append(deepcopy(case))
    elif kind == "wrong-total":
        next(e.report.iter("testsuite")).set("errors", "1")
    elif kind == "duplicate-property":
        props = case.find("properties")
        props.append(deepcopy(props[0]))
    ElementTree.ElementTree(e.report).write(e.xml)
    with pytest.raises(runner.support.Rejected):
        runner.resources_from_xml(e.xml, {e.directory.name} if kind == "old-directory" else set())
    assert e.calls == []


@pytest.mark.parametrize(
    "change",
    [
        {"contract": "current-worker-partial-backup-acceptance/v1"},
        {"status": "unknown"},
        {"cleanup_confirmed": False},
        {"cleanup_confirmed": 1},
        {"schema_revision": "0043_security_audit"},
    ],
)
def test_case_pass_and_cleanup_are_strict_not_only_a_property(evidence, change):
    e = evidence
    e.receipt.update(change)
    write(e.directory / "receipt.json", e.receipt)
    with pytest.raises(runner.support.Rejected):
        runner.resources_from_xml(e.xml, set())
    assert e.calls == []


@pytest.mark.parametrize(
    "change",
    [
        {"oid": True},
        {"oid": 0},
        {"owner_oid": False},
        {"owner": 10},
        {"database": "laicai_local_20261020"},
        {"database": "laicai_test_restore_" + "a" * 32},
        {"marker": "unowned"},
        {"system_identifier": 123},
        {"system_identifier": "0"},
        {"system_identifier": str(2**64)},
        {"password": "PRIVATE"},
    ],
)
def test_source_six_identity_fields_cannot_be_coerced_or_adopted(change):
    value = identity()
    value.update(change)
    with pytest.raises(runner.support.Rejected):
        runner._identity(value)


def test_revalidator_must_return_the_same_full_original_identity(evidence, monkeypatch):
    value = identity()
    value["oid"] += 1
    monkeypatch.setattr(runner, "_revalidate", lambda _: value)
    with pytest.raises(runner.support.Rejected):
        runner.resources_from_xml(evidence.xml, set())


def test_business_validator_failure_is_not_replaced_with_receipt_pass(evidence, monkeypatch):
    def failed(_):
        raise ValueError("PRIVATE")

    monkeypatch.setattr(runner, "_revalidate", failed)
    with pytest.raises(ValueError):
        runner.resources_from_xml(evidence.xml, set())


def test_only_new_case_directory_directly_under_artifacts(evidence):
    e = evidence
    nested = e.directory / "nested"
    nested.mkdir()
    prop = next(e.report.iter("property"))
    prop.set("value", str(nested))
    ElementTree.ElementTree(e.report).write(e.xml)
    with pytest.raises(runner.support.Rejected):
        runner.resources_from_xml(e.xml, set())


@pytest.mark.parametrize("raw", [b'{"status":"passed","status":"passed"}', b'{"value":NaN}'])
def test_duplicate_and_nonfinite_receipt_text_fails_closed(tmp_path, raw):
    path = tmp_path / "receipt.json"
    path.write_bytes(raw)
    with pytest.raises(runner.support.Rejected):
        runner._read(path)


def test_dynamic_revalidation_imports_only_the_new_pure_callback(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(runner, "ROOT", tmp_path)
    original = list(runner.sys.path)
    module = SimpleNamespace(revalidate=lambda path: calls.append(("callback", path)) or identity())
    monkeypatch.setattr(
        importlib, "import_module", lambda name: calls.append(("module", name)) or module
    )
    try:
        assert runner._revalidate(tmp_path) == identity()
        assert calls == [("module", "current_worker_alert_acceptance"), ("callback", tmp_path)]
    finally:
        runner.sys.path[:] = original


def test_inventory_covers_backend_helpers_frontend_src_e2e_and_configs_not_dist(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(runner, "ROOT", tmp_path)
    included = [
        "scripts/accept_worker_alert_recovery_pg.py",
        "scripts/test_accept_worker_alert_recovery_pg.py",
        "backend/src/a.py",
        "backend/migrations/a.py",
        "backend/tests/a.py",
        "scripts/a.py",
        "frontend/src/App.tsx",
        "frontend/src/style.css",
        "frontend/src/fixture.json",
        "frontend/e2e/worker-alert-recovery.spec.ts",
        "frontend/playwright.worker-alert.config.ts",
        "frontend/package-lock.json",
        "frontend/index.html",
    ]
    excluded = [
        "frontend/dist/assets/index.js",
        "frontend/node_modules/x/a.ts",
        "artifacts/fake.py",
    ]
    for name in included + excluded:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"# source\n")
    original = runner.source_manifest()
    assert set(original) == set(included)
    for name in included:
        path = tmp_path / name
        before = path.read_bytes()
        path.write_bytes(b"# changed\n")
        assert runner.source_manifest() != original
        path.write_bytes(before)
    for name in excluded:
        (tmp_path / name).write_bytes(b"# changed\n")
    assert runner.source_manifest() == original


def test_readonly_tcp_guard_reuses_all_states_and_never_old_resource_runner(monkeypatch):
    calls = []
    monkeypatch.setattr(runner.boundary, "port_free", lambda: calls.append("all-states+bind"))
    monkeypatch.setattr(runner.boundary, "run", lambda: pytest.fail("never old run"))
    monkeypatch.setattr(
        runner.boundary, "resources_from_xml", lambda *a: pytest.fail("never old case")
    )
    runner.port_free()
    assert calls == ["all-states+bind"]


@pytest.mark.parametrize(
    "row",
    [
        ("12345678901234567890", 10),
        ("different", 10),
        ("12345678901234567890", 11),
        (12345678901234567890, 10),
        ("12345678901234567890", True),
    ],
)
def test_actual_cluster_system_and_role_pin_is_independent(row):
    queries = []
    connection = SimpleNamespace(
        execute=lambda sql: queries.append(sql) or SimpleNamespace(fetchone=lambda: row)
    )
    if row == (identity()["system_identifier"], 10):
        runner._cluster_membership(connection, identity())
    else:
        with pytest.raises(runner.support.Rejected):
            runner._cluster_membership(connection, identity())
    assert "pg_control_system()" in queries[0] and "current_user" in queries[0]


@pytest.mark.parametrize(
    "state", ["absent", "original_birth_exited_zero", "original_birth_absent_pid_reused"]
)
def test_native_recheck_observes_only_two_original_births_and_original_job_result(
    tmp_path, monkeypatch, state
):
    receipt = child_records()
    write(tmp_path / "receipt.json", receipt)
    calls = []
    monkeypatch.setattr(
        runner.boundary,
        "_native_exit",
        lambda birth: calls.append(deepcopy(birth)) or {**birth, "state": state},
    )
    result = runner.native_exit_checks(tmp_path)
    assert calls == [receipt[name]["process_identity"] for name in ("api", "worker")]
    assert result == {
        name: {**receipt[name]["process_identity"], "state": state} for name in ("api", "worker")
    } | {"browser": receipt["ui"]}
    assert "process_identity" not in result["browser"]


@pytest.mark.parametrize("name", ["api", "worker"])
@pytest.mark.parametrize(
    "kind",
    [
        "exit-nonzero",
        "exit-bool",
        "pid-bool",
        "birth-pid",
        "birth-int",
        "birth-zero",
        "birth-overflow",
        "birth-witness",
        "birth-extra",
    ],
)
def test_native_original_proof_must_be_exact_not_just_current_absence(
    tmp_path, monkeypatch, name, kind
):
    receipt = child_records()
    child = receipt[name]
    birth = child["process_identity"]
    if kind == "exit-nonzero":
        child["exit_code"] = 1
    elif kind == "exit-bool":
        child["exit_code"] = False
    elif kind == "pid-bool":
        child["pid"] = True
    elif kind == "birth-pid":
        birth["pid"] += 1
    elif kind == "birth-int":
        birth["created_at_ticks"] = 123
    elif kind == "birth-zero":
        birth["created_at_ticks"] = "0"
    elif kind == "birth-overflow":
        birth["created_at_ticks"] = str(2**64)
    elif kind == "birth-witness":
        birth["witness"] = "numeric_pid_only"
    else:
        birth["independent_browser_pid"] = 42
    write(tmp_path / "receipt.json", receipt)
    monkeypatch.setattr(runner.boundary, "_native_exit", lambda value: {**value, "state": "absent"})
    with pytest.raises(runner.support.Rejected):
        runner.native_exit_checks(tmp_path)


@pytest.mark.parametrize("kind", ["alive", "birth-changed", "duplicate-birth", "foreign-key"])
def test_native_observation_unknown_or_changed_original_is_not_a_pass(tmp_path, monkeypatch, kind):
    receipt = child_records()
    if kind == "duplicate-birth":
        receipt["worker"] = deepcopy(receipt["api"])
    write(tmp_path / "receipt.json", receipt)

    def observe(value):
        result = {**value, "state": "absent"}
        if kind == "alive":
            result["state"] = "still_running"
        elif kind == "birth-changed":
            result["created_at_ticks"] = "999"
        elif kind == "foreign-key":
            result["foreign"] = True
        return result

    monkeypatch.setattr(runner.boundary, "_native_exit", observe)
    with pytest.raises(runner.support.Rejected):
        runner.native_exit_checks(tmp_path)


@pytest.mark.parametrize(
    "change",
    [
        {"runner_exit_code": 1},
        {"runner_exit_code": False},
        {"runner_exit_confirmed": False},
        {"runner_exit_confirmed": 1},
        {"descendants_confirmed": False},
        {"descendants_confirmed": 1},
        {"witness": "planned_playwright_proof"},
    ],
)
def test_browser_requires_original_executor_exit_and_descendant_result(
    tmp_path, monkeypatch, change
):
    receipt = child_records()
    receipt["ui"].update(change)
    write(tmp_path / "receipt.json", receipt)
    monkeypatch.setattr(runner.boundary, "_native_exit", lambda value: {**value, "state": "absent"})
    with pytest.raises(runner.support.Rejected):
        runner.native_exit_checks(tmp_path)


@pytest.fixture
def lifecycle(tmp_path, monkeypatch):
    for key in list(runner.os.environ):
        if key.upper().startswith("PG"):
            monkeypatch.delenv(key)
    root = tmp_path / "repo"
    artifacts = root / "artifacts"
    artifacts.mkdir(parents=True)
    bin_dir = root / "bin"
    bin_dir.mkdir()
    for name in ("initdb.exe", "postgres.exe", "pg_ctl.exe"):
        (bin_dir / name).touch()
    python = root / "python.exe"
    python.touch()
    monkeypatch.setattr(runner, "ROOT", root)
    monkeypatch.setattr(runner, "ARTIFACTS", artifacts)
    monkeypatch.setattr(runner, "BIN", bin_dir)
    monkeypatch.setattr(runner, "PYTHON", python)
    calls = []
    controls = {
        "pytest": 0,
        "pg_ctl": 0,
        "postgres": 0,
        "manifest-change": False,
        "manifest-fail": False,
        "evidence": False,
        "absent": False,
        "membership": False,
        "catalog": False,
        "final-port": False,
        "native": False,
    }
    manifests = ports = catalogs = 0

    def manifest():
        nonlocal manifests
        manifests += 1
        calls.append("manifest")
        if manifests > 1 and controls["manifest-fail"]:
            raise KeyboardInterrupt("PRIVATE secondary")
        return {"source": "changed" if manifests > 1 and controls["manifest-change"] else "same"}

    monkeypatch.setattr(runner, "source_manifest", manifest)

    def port():
        nonlocal ports
        ports += 1
        calls.append("port-free")
        if ports == 3 and controls["final-port"]:
            raise runner.support.Rejected()

    monkeypatch.setattr(runner, "port_free", port)
    monkeypatch.setattr(runner.private, "_private_container", lambda path: path.mkdir())

    def spawn(command, env):
        kind = "pytest" if command[0] == str(python) else Path(command[0]).stem
        calls.append(("spawn", kind, command, dict(env)))
        if kind == "initdb":
            Path(command[command.index("-D") + 1]).mkdir()

        def wait(*, timeout):
            calls.append(("wait", kind, timeout))
            result = controls.get(kind, 0)
            if isinstance(result, BaseException):
                raise result
            return result

        return SimpleNamespace(pid=100 + len(calls), wait=wait)

    monkeypatch.setattr(runner.support, "spawn", spawn)
    monkeypatch.setattr(runner.support, "ready", lambda *a: {"data_directory": "owned"})
    monkeypatch.setattr(
        runner.support,
        "connect",
        lambda _: nullcontext(
            SimpleNamespace(
                execute=lambda sql: SimpleNamespace(
                    fetchone=lambda: (identity()["system_identifier"], 10)
                )
            )
        ),
    )
    monkeypatch.setattr(runner.support, "identity", lambda *a: calls.append("actual-identity"))

    def catalog(*_):
        nonlocal catalogs
        catalogs += 1
        calls.append("catalog")
        if catalogs > 1 and controls["catalog"]:
            raise runner.support.Rejected()
        return [["postgres", 5], ["template0", 4], ["template1", 1]]

    monkeypatch.setattr(runner.support, "catalog", catalog)

    def absent(_connection, resources):
        calls.append(("absent", resources))
        if controls["absent"]:
            raise runner.support.Rejected()

    monkeypatch.setattr(runner.support, "absent", absent)
    actual_membership = runner._cluster_membership

    def membership(*args):
        calls.append("actual-membership")
        if controls["membership"]:
            raise runner.support.Rejected()
        return actual_membership(*args)

    monkeypatch.setattr(runner, "_cluster_membership", membership)

    def resource(*args):
        calls.append("revalidate")
        if controls["evidence"]:
            raise ValueError("PRIVATE primary")
        return {"directory": str(artifacts / "new-case"), **identity()}

    monkeypatch.setattr(runner, "resources_from_xml", resource)

    def native_checks(*_):
        calls.append("native-checks")
        if controls["native"]:
            raise ValueError("PRIVATE native exit")
        return {
            "api": {"state": "absent"},
            "worker": {"state": "absent"},
            "browser": child_records()["ui"],
        }

    monkeypatch.setattr(runner, "native_exit_checks", native_checks)

    def receipt():
        output = next(artifacts.iterdir())
        return output, json.loads((output / "receipt.json").read_bytes())

    return SimpleNamespace(controls=controls, calls=calls, receipt=receipt)


def test_fresh_cluster_only_original_420s_test_and_smart_stop_after_all_gates(lifecycle, capsys):
    e = lifecycle
    assert runner.run() == 0
    output, receipt = e.receipt()
    assert receipt["status"] == "passed" and receipt["cleanup_confirmed"] is True
    assert receipt["cluster_stopped"] is True and receipt["source_endpoints_match"] is True
    assert not (output / "initdb-password.tmp").exists()
    spawns = [v for v in e.calls if isinstance(v, tuple) and v[0] == "spawn"]
    assert [v[1] for v in spawns] == ["initdb", "postgres", "pytest", "pg_ctl"]
    assert runner.TEST in spawns[2][2] and ("wait", "pytest", 420) in e.calls
    assert spawns[3][2][-6:] == ["-m", "smart", "-w", "-t", "10", "stop"]
    env = spawns[2][3]
    assert all(env[key] == "1" for key in runner.FLAGS)
    assert env["LAICAI_WORKER_ALERT_TEST_ADMIN_URL"].endswith(
        "@127.0.0.1:15432/laicai_test_worker_alert_admin"
    )
    stop_index = e.calls.index(spawns[3])
    assert e.calls[:stop_index].count("manifest") == 2
    assert e.calls[:stop_index].count("actual-membership") == 2
    assert e.calls[:stop_index].count("native-checks") == 1
    assert sum(isinstance(v, tuple) and v[0] == "absent" for v in e.calls[:stop_index]) == 2
    assert all(v["exit_code"] == 0 for v in receipt["processes"].values())
    assert set(json.loads(capsys.readouterr().out)) == {"status", "reason_code", "directory"}


@pytest.mark.parametrize(
    "kind",
    [
        "pytest-nonzero",
        "pytest-bool",
        "pytest-unknown",
        "evidence",
        "absent",
        "membership",
        "catalog",
        "manifest-change",
        "manifest-fail",
        "native",
    ],
)
def test_unknown_original_outcome_never_stops_cluster_or_discards_credential(lifecycle, kind):
    e = lifecycle
    if kind == "pytest-nonzero":
        e.controls["pytest"] = 1
    elif kind == "pytest-bool":
        e.controls["pytest"] = False
    elif kind == "pytest-unknown":
        e.controls["pytest"] = TimeoutError("PRIVATE")
    else:
        e.controls[kind] = True
    assert runner.run() == 3
    output, receipt = e.receipt()
    assert receipt["status"] == "unknown" and receipt["reason_code"] == runner.UNKNOWN
    assert receipt["cleanup_confirmed"] is False and receipt["credential_file_retained"] is True
    assert (output / "initdb-password.tmp").is_file()
    assert not any(isinstance(v, tuple) and v[:2] == ("spawn", "pg_ctl") for v in e.calls)
    assert "PRIVATE" not in (output / "receipt.json").read_text()


@pytest.mark.parametrize("kind", ["pg_ctl", "postgres", "final-port"])
def test_shutdown_unknown_retains_credential_without_a_kill_fallback(lifecycle, kind):
    e = lifecycle
    e.controls[kind] = True if kind == "final-port" else TimeoutError("PRIVATE")
    assert runner.run() == 3
    output, receipt = e.receipt()
    assert receipt["cleanup_confirmed"] is False and (output / "initdb-password.tmp").exists()
    assert receipt["reason_code"] == runner.UNKNOWN


def test_secondary_source_failure_cannot_hide_original_nonzero_exit(lifecycle):
    e = lifecycle
    e.controls.update({"pytest": 7, "manifest-fail": True})
    assert runner.run() == 3
    _, receipt = e.receipt()
    assert receipt["processes"]["pytest"]["exit_code"] == 7
    assert receipt["reason_code"] == runner.UNKNOWN and receipt["credential_file_retained"] is True


def test_inherited_pg_override_rejected_before_any_probe_or_allocation(monkeypatch):
    monkeypatch.setenv("PGPASSWORD", "PRIVATE")
    monkeypatch.setattr(runner, "port_free", lambda: pytest.fail("no probe"))
    monkeypatch.setattr(
        runner.private, "_private_container", lambda _: pytest.fail("no allocation")
    )
    with pytest.raises(runner.support.Rejected):
        runner.run()


@pytest.mark.parametrize(
    "args,code", [([], 2), (["--help"], 0), (["--run", "extra"], 2), (["--force"], 2)]
)
def test_only_exact_run_allocates(monkeypatch, capsys, args, code):
    monkeypatch.setattr(runner, "run", lambda: pytest.fail("must not allocate"))
    assert runner.main(args) == code
    assert "PRIVATE" not in capsys.readouterr().out


def test_main_failure_does_not_echo_unknown_exception_or_password(monkeypatch, capsys):
    def failed():
        raise KeyboardInterrupt("PRIVATE")

    monkeypatch.setattr(runner, "run", failed)
    assert runner.main(["--run"]) == 3
    assert json.loads(capsys.readouterr().out) == {
        "status": "unknown",
        "reason_code": runner.UNKNOWN,
    }
