"""Only temporary evidence and fake processes; never connect to PG or start an API."""

import hashlib
import json
import subprocess
from contextlib import nullcontext
from copy import deepcopy
from types import SimpleNamespace
from xml.etree import ElementTree

import accept_dataset_preparation_pg as runner
import pytest


def identity():
    return {
        "database": "laicai_test_process_" + "1" * 32,
        "oid": 16385,
        "owner": "laicai",
        "owner_oid": 10,
        "marker": "laicai-process-smoke-owner:" + "1" * 32,
        "system_identifier": "12345678901234567890",
    }


def write_evidence(root):
    directory = root / ("reviewed-dataset-preparation-normal-" + "a" * 32)
    directory.mkdir()
    receipt = {
        "contract": "reviewed-dataset-preparation-normal-process/v1",
        "status": "passed",
        "schema_revision": "0046_forward_simulation",
        "identity": identity(),
        "api_port": 8053,
    }
    (directory / "receipt.json").write_text(json.dumps(receipt), encoding="utf-8")
    document = ElementTree.Element("testsuites")
    suite = ElementTree.SubElement(
        document, "testsuite", tests="1", failures="0", errors="0", skipped="0"
    )
    case = ElementTree.SubElement(
        suite,
        "testcase",
        name="test_normal_reviewed_dataset_preparation_api_browser_worker",
        classname="tests.test_dataset_preparation_live_pg",
    )
    properties = ElementTree.SubElement(case, "properties")
    values = {
        "normal_reviewed_dataset_preparation_verified": "True",
        "original_dataset_registered_once": "True",
        "normal_worker_report_verified": "True",
        "normal_four_width_browser_verified": "True",
        "original_restricted_export_denied": "True",
        "owned_test_identity": json.dumps(identity()),
        "owned_database_cleanup_confirmed": "True",
        "artifact_directory": str(directory),
    }
    for name, value in values.items():
        ElementTree.SubElement(properties, "property", name=name, value=value)
    return SimpleNamespace(
        directory=directory,
        receipt=receipt,
        document=document,
        suite=suite,
        case=case,
        properties=properties,
        mapping={p.get("name"): p for p in properties},
    )


@pytest.mark.parametrize(
    "argv,code",
    [
        ([], 0),
        (["--help"], 0),
        (["-h"], 0),
        (["--run", "--run"], 2),
        (["--run", "--with-browser"], 2),
        (["--run", "--report-links"], 2),
        (["--run", "--report-exports"], 2),
        (["--run", "PRIVATE_ARGUMENT"], 2),
        (["--run=true"], 2),
        (["--help", "--run"], 2),
        (["--port", "8049"], 2),
    ],
)
def test_default_help_and_invalid_flags_cannot_probe_or_allocate(monkeypatch, capsys, argv, code):
    def forbidden(*_args, **_kwargs):
        pytest.fail("resource operation reached without the one explicit run flag")

    monkeypatch.setattr(runner, "run", forbidden)
    monkeypatch.setattr(runner.previous, "port_free", forbidden)
    monkeypatch.setattr(runner, "api_port_free", forbidden)
    monkeypatch.setattr(runner.support, "spawn", forbidden)
    monkeypatch.setattr(runner.support, "connect", forbidden)
    monkeypatch.setattr(runner.private, "_private_container", forbidden)
    monkeypatch.setattr(runner, "source_manifest", forbidden)
    assert runner.main(argv) == code
    output = capsys.readouterr()
    assert output.err == ""
    assert output.out.strip() == (
        "Usage: accept_dataset_preparation_pg.py --run (new owned TEST cluster only)"
        if code == 0
        else "REVIEWED_DATASET_PREPARATION_PG_ARGUMENTS_INVALID"
    )


def test_default_main_uses_empty_real_argv_as_help(monkeypatch, capsys):
    monkeypatch.setattr(runner.sys, "argv", ["accept_dataset_preparation_pg.py"])
    monkeypatch.setattr(runner, "run", lambda: pytest.fail("default spawned resources"))
    assert runner.main() == 0
    assert "Usage:" in capsys.readouterr().out


@pytest.mark.parametrize("status,code", [("passed", 0), ("unknown", 3)])
def test_cli_preserves_closed_terminal_codes(monkeypatch, capsys, status, code):
    calls = []
    monkeypatch.setattr(runner, "run", lambda: calls.append("run") or {"status": status})
    assert runner.main(["--run"]) == code
    assert calls == ["run"]
    assert capsys.readouterr().out.strip() == "REVIEWED_DATASET_PREPARATION_PG_" + status.upper()


@pytest.mark.parametrize(
    "error", [RuntimeError("PRIVATE_CREDENTIAL"), KeyboardInterrupt(), SystemExit(17)]
)
def test_cli_primary_errors_remain_unknown_without_private_text(monkeypatch, capsys, error):
    def fail():
        raise error

    monkeypatch.setattr(runner, "run", fail)
    assert runner.main(["--run"]) == 3
    assert capsys.readouterr() == ("REVIEWED_DATASET_PREPARATION_PG_OUTCOME_UNCONFIRMED\n", "")


def test_contract_is_one_exact_normal_process_case_and_five_independent_claims():
    assert runner.CONTRACT == "reviewed-dataset-preparation-pg-cluster/v1"
    assert runner.UNKNOWN == "REVIEWED_DATASET_PREPARATION_PG_OUTCOME_UNCONFIRMED"
    assert runner.SCHEMA == "0046_forward_simulation"
    assert runner.TEST == (
        "backend/tests/test_dataset_preparation_live_pg.py::"
        "test_normal_reviewed_dataset_preparation_api_browser_worker"
    )
    assert runner.MODULE == "tests.test_dataset_preparation_live_pg"
    assert runner.CLAIMS == {
        "normal_reviewed_dataset_preparation_verified",
        "original_dataset_registered_once",
        "normal_worker_report_verified",
        "normal_four_width_browser_verified",
        "original_restricted_export_denied",
    }
    assert runner.FLAGS == (
        "LAICAI_DATASET_PREPARATION_LIVE_ACCEPTANCE",
        "LAICAI_E2E_DATABASE_ISOLATED",
    )
    assert (runner.TEST_SECONDS, runner.MAX_SECONDS) == (220, 300)


@pytest.fixture
def source_files(tmp_path, monkeypatch):
    names = (
        "scripts/start-worker.ps1",
        "scripts/stop-worker.ps1",
        "scripts/worker-local-control.ps1",
        "scripts/start-backend.ps1",
        "scripts/stop-backend.ps1",
        "scripts/backend-local-control.ps1",
        "scripts/backend-runtime-check.ps1",
    )
    bodies = {
        name: ("# exact source " + str(index) + " 中文\r\n").encode()
        for index, name in enumerate(names)
    }
    (tmp_path / "scripts").mkdir()
    for name, body in bodies.items():
        (tmp_path / name).write_bytes(body)
    archive = tmp_path / runner.ORIGINAL_ARCHIVE
    archive.parent.mkdir()
    archive.write_bytes(b"unit archive boundary only; never approved market input")
    monkeypatch.setattr(runner, "ORIGINAL_BYTES", archive.stat().st_size)
    monkeypatch.setattr(runner, "ORIGINAL_SHA256", hashlib.sha256(archive.read_bytes()).hexdigest())
    shared = {
        "scripts/accept_dataset_preparation_pg.py": "a" * 64,
        "scripts/test_accept_dataset_preparation_pg.py": "b" * 64,
        "backend/src/laicai/platform/local_control.py": "c" * 64,
        "backend/src/laicai/platform/worker_control.py": "d" * 64,
    }
    monkeypatch.setattr(runner, "ROOT", tmp_path)
    monkeypatch.setattr(runner.shared, "source_manifest", lambda: shared.copy())
    return SimpleNamespace(root=tmp_path, bodies=bodies, shared=shared, archive=archive)


def test_source_catalog_requires_this_parent_and_its_own_tests(source_files, monkeypatch):
    names = {
        "scripts/accept_dataset_preparation_pg.py": "a" * 64,
        "scripts/test_accept_dataset_preparation_pg.py": "b" * 64,
        "backend/src/laicai/platform/local_control.py": "c" * 64,
        "backend/src/laicai/platform/worker_control.py": "d" * 64,
    }
    monkeypatch.setattr(runner.shared, "source_manifest", lambda: names.copy())
    assert runner.source_manifest() == names | {
        name: hashlib.sha256(body).hexdigest() for name, body in source_files.bodies.items()
    } | {runner.ORIGINAL_ARCHIVE: runner.ORIGINAL_SHA256}
    for missing in names:
        monkeypatch.setattr(
            runner.shared,
            "source_manifest",
            lambda missing=missing: {k: v for k, v in names.items() if k != missing},
        )
        with pytest.raises(runner.support.Rejected):
            runner.source_manifest()


def test_seven_powershell_sources_seal_actual_bytes_and_same_size_change(source_files):
    original = runner.source_manifest()
    assert set(original) == set(source_files.shared) | set(source_files.bodies) | {
        runner.ORIGINAL_ARCHIVE
    }
    for name, body in source_files.bodies.items():
        assert original[name] == hashlib.sha256(body).hexdigest()
    target = source_files.root / "scripts/stop-worker.ps1"
    body = target.read_bytes()
    target.write_bytes(body.replace(b"exact", b"other"))
    changed = runner.source_manifest()
    assert (
        original[target.relative_to(source_files.root).as_posix()]
        != changed[target.relative_to(source_files.root).as_posix()]
    )
    assert {k: v for k, v in original.items() if k != "scripts/stop-worker.ps1"} == {
        k: v for k, v in changed.items() if k != "scripts/stop-worker.ps1"
    }


@pytest.mark.parametrize(
    "kind", ["missing", "size", "same_size_bytes", "duplicate", "symlink", "hardlink"]
)
def test_only_pinned_original_archive_is_included_in_source_seal(source_files, monkeypatch, kind):
    archive = source_files.archive
    if kind == "missing":
        archive.unlink()
    elif kind == "size":
        archive.write_bytes(archive.read_bytes() + b"extra")
    elif kind == "same_size_bytes":
        archive.write_bytes(b"x" * archive.stat().st_size)
    elif kind == "duplicate":
        source_files.shared[runner.ORIGINAL_ARCHIVE] = runner.ORIGINAL_SHA256
    elif kind == "symlink":
        original = runner.Path.is_symlink
        monkeypatch.setattr(
            runner.Path, "is_symlink", lambda path: path == archive or original(path)
        )
    else:
        archive.with_suffix(".owned-hardlink").hardlink_to(archive)
    with pytest.raises((runner.support.Rejected, FileNotFoundError)):
        runner.source_manifest()


def test_preexisting_powershell_key_cannot_be_reentered_or_override_original_bytes(source_files):
    for name in source_files.bodies:
        source_files.shared[name] = hashlib.sha256(source_files.bodies[name]).hexdigest()
        with pytest.raises(runner.support.Rejected):
            runner.source_manifest()
        del source_files.shared[name]


@pytest.mark.parametrize(
    "issue", ["missing", "empty", "oversize", "symlink", "junction", "stat-race"]
)
def test_powershell_source_invalid_file_or_stat_race_rejects(source_files, monkeypatch, issue):
    target = source_files.root / "scripts/start-worker.ps1"
    if issue == "missing":
        target.unlink()
    elif issue == "empty":
        target.write_bytes(b"")
    elif issue == "oversize":
        target.write_bytes(b"x" * (128 * 1024 + 1))
    elif issue in {"symlink", "junction"}:
        name = "is_symlink" if issue == "symlink" else "is_junction"
        original = getattr(runner.Path, name)
        monkeypatch.setattr(runner.Path, name, lambda path: path == target or original(path))
    else:
        original_read, original_stat = runner.Path.read_bytes, runner.Path.stat
        for changed_field in ("st_dev", "st_ino", "st_mtime_ns", "st_size"):
            state = {"read": False}

            def read(path, state=state):
                body = original_read(path)
                if path == target:
                    state["read"] = True
                return body

            def stat(path, *args, state=state, changed_field=changed_field, **kwargs):
                value = original_stat(path, *args, **kwargs)
                if path == target and state["read"]:
                    fields = {
                        key: getattr(value, key)
                        for key in ("st_dev", "st_ino", "st_mtime_ns", "st_size")
                    }
                    fields[changed_field] += 1
                    return SimpleNamespace(**fields)
                return value

            with monkeypatch.context() as patch:
                patch.setattr(runner.Path, "read_bytes", read)
                patch.setattr(runner.Path, "stat", stat)
                with pytest.raises(runner.support.Rejected):
                    runner.source_manifest()
        return
    with pytest.raises(runner.support.Rejected):
        runner.source_manifest()


def test_saved_revalidation_imports_only_the_new_normal_helper(monkeypatch):
    calls = []
    monkeypatch.setattr(runner.sys, "path", list(runner.sys.path))
    monkeypatch.setattr(
        runner.importlib,
        "import_module",
        lambda name: calls.append(name) or SimpleNamespace(revalidate=lambda path: path),
    )
    assert runner.revalidate("saved-only") == "saved-only"
    assert calls == ["dataset_preparation_live_pg"]


@pytest.fixture
def evidence(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "ARTIFACTS", tmp_path)
    value = write_evidence(tmp_path)
    value.xml = tmp_path / "junit.xml"
    ElementTree.ElementTree(value.document).write(value.xml)
    value.calls = []
    monkeypatch.setattr(
        runner,
        "revalidate",
        lambda path: value.calls.append(path) or identity(),
    )
    return value


def test_exact_pass_reopens_saved_originals_and_binds_all_six_identity_fields(evidence):
    assert runner.resources_from_xml(evidence.xml, set()) == {
        "resources": [identity()],
        "live": {"directory": str(evidence.directory), "identity": identity()},
    }
    assert evidence.calls == [evidence.directory]


@pytest.mark.parametrize(
    "kind",
    [
        "skip",
        "failure",
        "error",
        "duplicate-case",
        "extra-suite",
        "wrong-case",
        "wrong-module",
        "old-release-case",
        "old-report-link-case",
        "old-export-case",
        "old-api-case",
        "old-worker-case",
        "wrong-count",
        "failure-count",
        "error-count",
        "skip-count",
        "duplicate-property",
        "missing-claim",
        "legacy-claim",
        "unknown-property",
        "false-claim",
        "cleanup-false",
        "identity-extra",
        "identity-bool-oid",
        "identity-duplicate-key",
        "old-directory",
        "wrong-prefix",
        "outside-artifacts",
    ],
)
def test_xml_cannot_replace_original_case_claims_identity_or_new_artifacts(evidence, kind):
    if kind in {"skip", "failure", "error"}:
        ElementTree.SubElement(evidence.case, "skipped" if kind == "skip" else kind)
    elif kind == "duplicate-case":
        evidence.suite.append(deepcopy(evidence.case))
    elif kind == "extra-suite":
        ElementTree.SubElement(evidence.document, "testsuite", tests="0")
    elif kind == "wrong-case":
        evidence.case.set("name", "different_control_case")
    elif kind == "wrong-module":
        evidence.case.set("classname", "tests.foreign")
    elif kind.startswith("old-") and kind.endswith("-case"):
        evidence.case.set(
            "name",
            {
                "old-release-case": "test_release_results_are_exact_readonly_and_complete",
                "old-report-link-case": "test_normal_release_report_links_in_four_width_built_ui",
                "old-export-case": "test_normal_report_export_downloads_in_four_width_built_ui",
                "old-api-case": (
                    "test_normal_local_api_cooperative_stop_binds_original_instance_and_drains"
                ),
                "old-worker-case": (
                    "test_normal_worker_cooperative_stop_drains_health_job_and_restarts"
                ),
            }[kind],
        )
    elif kind.endswith("-count"):
        evidence.suite.set(
            {
                "wrong-count": "tests",
                "failure-count": "failures",
                "error-count": "errors",
                "skip-count": "skipped",
            }[kind],
            "2" if kind == "wrong-count" else "1",
        )
    elif kind == "duplicate-property":
        evidence.properties.append(deepcopy(list(evidence.properties)[0]))
    elif kind == "missing-claim":
        evidence.properties.remove(evidence.mapping[sorted(runner.CLAIMS)[0]])
    elif kind == "legacy-claim":
        evidence.mapping[sorted(runner.CLAIMS)[0]].set(
            "name", "exports_unchanged_69_tables_106_protections_13_sequences"
        )
    elif kind == "unknown-property":
        ElementTree.SubElement(evidence.properties, "property", name="not_a_claim", value="True")
    elif kind in {"false-claim", "cleanup-false"}:
        evidence.mapping[
            sorted(runner.CLAIMS)[0]
            if kind == "false-claim"
            else "owned_database_cleanup_confirmed"
        ].set("value", "False")
    elif kind.startswith("identity-"):
        changed = identity()
        if kind == "identity-extra":
            changed["schema_revision"] = runner.SCHEMA
        elif kind == "identity-bool-oid":
            changed["oid"] = True
        encoded = json.dumps(changed)
        if kind == "identity-duplicate-key":
            encoded = encoded[:-1] + ',"oid":16385}'
        evidence.mapping["owned_test_identity"].set("value", encoded)
    elif kind in {"wrong-prefix", "outside-artifacts"}:
        target = (
            evidence.directory.parent / ("release-report-link-normal-" + "a" * 32)
            if kind == "wrong-prefix"
            else evidence.directory.parent.parent / evidence.directory.name
        )
        evidence.mapping["artifact_directory"].set("value", str(target))
    ElementTree.ElementTree(evidence.document).write(evidence.xml)
    with pytest.raises(runner.support.Rejected):
        runner.resources_from_xml(
            evidence.xml, {evidence.directory.name} if kind == "old-directory" else set()
        )


@pytest.mark.parametrize(
    "field,value",
    [
        ("status", "unknown"),
        ("contract", "release-report-export-normal-tcp-built/v1"),
        ("schema_revision", "0044_exchange_schedule"),
        ("api_port", 8054),
        ("api_port", "8053"),
        ("api_port", True),
    ],
)
def test_saved_case_must_have_this_passed_contract_and_current_schema(evidence, field, value):
    evidence.receipt[field] = value
    (evidence.directory / "receipt.json").write_text(json.dumps(evidence.receipt), encoding="utf-8")
    with pytest.raises(runner.support.Rejected):
        runner.resources_from_xml(evidence.xml, set())
    assert evidence.calls == []


@pytest.mark.parametrize("field", tuple(identity()))
def test_xml_identity_must_equal_receipt_and_reopened_identity(evidence, monkeypatch, field):
    different = identity()
    different[field] = {
        "database": "laicai_test_process_" + "2" * 32,
        "oid": 16386,
        "owner": "different_owner",
        "owner_oid": 11,
        "marker": "laicai-process-smoke-owner:" + "2" * 32,
        "system_identifier": "22345678901234567890",
    }[field]
    monkeypatch.setattr(runner, "revalidate", lambda _path: different)
    with pytest.raises(runner.support.Rejected):
        runner.resources_from_xml(evidence.xml, set())


def test_passing_xml_cannot_override_failed_saved_revalidation(evidence, monkeypatch):
    def fail(_directory):
        raise runner.support.Rejected()

    monkeypatch.setattr(runner, "revalidate", fail)
    with pytest.raises(runner.support.Rejected):
        runner.resources_from_xml(evidence.xml, set())


@pytest.fixture
def resources(tmp_path, monkeypatch):
    for key in list(runner.os.environ):
        if key.upper().startswith("PG"):
            monkeypatch.delenv(key)
    monkeypatch.setattr(runner, "ARTIFACTS", tmp_path)
    monkeypatch.setattr(runner, "PYTHON", runner.Path(__file__))
    bin_path = tmp_path / "bin"
    bin_path.mkdir()
    for name in ("initdb.exe", "postgres.exe", "pg_ctl.exe"):
        (bin_path / name).touch()
    monkeypatch.setattr(runner, "BIN", bin_path)
    monkeypatch.setattr(runner.private, "_private_container", lambda path: path.mkdir())
    seal = {"synthetic_frozen_source": "a" * 64}
    monkeypatch.setattr(runner, "source_manifest", lambda: seal.copy())
    commands, environments, waits, reopens, absences, memberships, probes = ([] for _ in range(7))
    monkeypatch.setattr(runner.previous, "port_free", lambda: probes.append("free"))
    api_probes = []
    monkeypatch.setattr(runner, "api_port_free", lambda: api_probes.append(8053))
    monkeypatch.setattr(runner.support, "environment", lambda: {"SYSTEMROOT": "unit-only"})
    monkeypatch.setattr(runner.support, "connect", lambda *_: nullcontext(object()))
    monkeypatch.setattr(runner.support, "identity", lambda *_: {"system_identifier": "unit"})
    monkeypatch.setattr(runner.support, "catalog", lambda *_: [["postgres", 5]])
    monkeypatch.setattr(
        runner.support, "absent", lambda _conn, values: absences.append(deepcopy(values))
    )
    monkeypatch.setattr(
        runner.previous,
        "_cluster_membership",
        lambda _conn, value: memberships.append(deepcopy(value)),
    )
    monkeypatch.setattr(runner, "revalidate", lambda path: reopens.append(path) or identity())

    class Process:
        def __init__(self, command, environment):
            self.command = command
            self.environment = environment
            self.pid = 1000 + len(commands)

        def poll(self):
            return None

        def wait(self, timeout):
            waits.append((self.command, timeout))
            if "pytest" in self.command:
                xml = runner.Path(
                    next(c.split("=", 1)[1] for c in self.command if c.startswith("--junitxml="))
                )
                value = write_evidence(tmp_path)
                ElementTree.ElementTree(value.document).write(xml)
            return 0

        def kill(self):
            pytest.fail("unknown outcome must not trigger fallback kill")

        def terminate(self):
            pytest.fail("unknown outcome must not trigger fallback termination")

    def spawn(command, environment):
        commands.append(command)
        environments.append(environment)
        if str(command[0]).endswith("initdb.exe"):
            runner.Path(command[command.index("-D") + 1]).mkdir()
        return Process(command, environment)

    monkeypatch.setattr(runner.support, "spawn", spawn)
    return SimpleNamespace(
        commands=commands,
        environments=environments,
        waits=waits,
        reopens=reopens,
        absences=absences,
        memberships=memberships,
        probes=probes,
        api_probes=api_probes,
    )


def test_fake_success_requires_reopen_absence_source_seals_and_four_original_zero_exits(resources):
    receipt = runner.run()
    output = runner.Path(receipt["directory"])
    assert receipt["status"] == "passed" and receipt["cleanup_confirmed"] is True
    assert receipt["cluster_stopped"] is True
    assert receipt["contract"] == runner.CONTRACT and "reason_code" not in receipt
    assert receipt["data_preserved"] is True and (output / "data").is_dir()
    assert not (output / "initdb-password.tmp").exists()
    assert receipt["source_endpoints_match"] is True
    assert receipt["owned_database_name_and_oid_absent"] is True
    assert set(receipt["processes"]) == {"initdb", "postgres", "pytest", "pg_ctl"}
    assert all(row["exit_code"] == 0 for row in receipt["processes"].values())
    assert len(resources.commands) == 4 and len(resources.waits) == 4
    assert resources.commands[1][-2:] == ["-c", "timezone=UTC"]
    assert str(resources.commands[1][0]).endswith("postgres.exe")
    assert resources.api_probes == [8053, 8053]
    assert len(resources.reopens) == 1 and resources.absences == [[identity()], [identity()]]
    assert resources.memberships == [identity(), identity()] and resources.probes == [
        "free",
        "free",
    ]
    assert resources.commands[2][3:5] == [runner.TEST, "-q"]
    assert sum(".py::" in value for value in resources.commands[2]) == 1
    assert resources.commands[3][-5:] == ["smart", "-w", "-t", "10", "stop"]
    assert not any(
        set(command) & {"fast", "immediate", "force", "kill"} for command in resources.commands
    )
    assert receipt["scope"] == {
        "new_owned_test_only": True,
        "normal_worker_subprocesses": True,
        "normal_api_subprocesses": True,
        "normal_four_width_browser": True,
        "same_api_dist": True,
        "original_restricted_historical_inputs": True,
        "powershell_start_stop": True,
        "worker": True,
        "api": True,
        "api_port": 8053,
        "test_seconds": 220,
        "total_seconds": 300,
    }
    environment = resources.environments[2]
    assert all(environment[flag] == "1" for flag in runner.FLAGS + runner.shared.FLAGS)
    assert all(
        value == "0"
        for key, value in environment.items()
        if key.startswith("LAICAI_") and key.endswith("_ENABLED")
    )
    assert environment["LAICAI_RELEASE_RESULTS_TEST_ADMIN_URL"].endswith(
        "@127.0.0.1:15432/laicai_test_release_results_admin"
    )
    assert "LAICAI_RELEASE_RESULTS_CASE_DEADLINE" in environment
    assert 0 < resources.waits[0][1] <= 45
    assert 0 < resources.waits[1][1] <= 220
    assert 0 < resources.waits[2][1] <= 10
    assert 0 < resources.waits[3][1] <= 5
    assert json.loads((output / "receipt.json").read_text(encoding="utf-8")) == receipt


@pytest.mark.parametrize("process_name", ["initdb", "postgres", "pytest", "pg_ctl"])
@pytest.mark.parametrize("code", [1, False])
def test_any_original_nonzero_or_boolean_exit_keeps_unknown_and_credentials(
    resources, monkeypatch, process_name, code
):
    original = runner.support.spawn

    def spawn(command, environment):
        child = original(command, environment)
        is_target = (
            "pytest" in command
            if process_name == "pytest"
            else str(command[0]).endswith(process_name + ".exe")
        )
        if is_target:
            child.wait = lambda timeout: code
        return child

    monkeypatch.setattr(runner.support, "spawn", spawn)
    receipt = runner.run()
    assert receipt["status"] == "unknown" and receipt["cleanup_confirmed"] is False
    assert receipt["reason_code"] == runner.UNKNOWN
    assert receipt["data_preserved"] is True
    assert (runner.Path(receipt["directory"]) / "initdb-password.tmp").is_file()
    assert receipt["processes"][process_name]["exit_code"] == (None if type(code) is bool else code)
    if process_name in {"initdb", "pytest"}:
        assert not any("smart" in command for command in resources.commands)


@pytest.mark.parametrize(
    "stage",
    [
        "runner-timeout",
        "reopen",
        "membership",
        "absence",
        "source-seal",
        "smart-stop",
        "final-port",
    ],
)
def test_unknown_never_adopts_or_force_cleans_and_retains_original_password(
    resources, monkeypatch, stage
):
    def fail(*_args, **_kwargs):
        raise runner.support.Rejected()

    if stage in {"runner-timeout", "smart-stop"}:
        original = runner.support.spawn

        def spawn(command, environment):
            child = original(command, environment)
            if (stage == "runner-timeout" and "pytest" in command) or (
                stage == "smart-stop" and "smart" in command
            ):

                def timeout(_timeout=None, **_kwargs):
                    raise subprocess.TimeoutExpired("unit-only", 1)

                child.wait = timeout
            return child

        monkeypatch.setattr(runner.support, "spawn", spawn)
    elif stage == "reopen":
        monkeypatch.setattr(runner, "revalidate", fail)
    elif stage == "membership":
        monkeypatch.setattr(runner.previous, "_cluster_membership", fail)
    elif stage == "absence":
        monkeypatch.setattr(runner.support, "absent", fail)
    elif stage == "source-seal":
        values = iter(({"source": "a"}, {"source": "b"}))
        monkeypatch.setattr(runner, "source_manifest", lambda: next(values))
    else:

        def port():
            resources.probes.append("probe")
            if len(resources.probes) > 1:
                fail()

        monkeypatch.setattr(runner.previous, "port_free", port)
    receipt = runner.run()
    output = runner.Path(receipt["directory"])
    assert receipt["status"] == "unknown" and receipt["cleanup_confirmed"] is False
    assert receipt["reason_code"] == runner.UNKNOWN and receipt["data_preserved"] is True
    assert (output / "data").is_dir() and (output / "initdb-password.tmp").is_file()
    if stage not in {"smart-stop", "final-port"}:
        assert not any("smart" in command for command in resources.commands)
    assert not any(
        set(command) & {"fast", "immediate", "force", "kill"} for command in resources.commands
    )


def test_pg_override_refuses_before_any_probe_or_allocation(monkeypatch):
    monkeypatch.setenv("PGHOST", "unit-only")
    monkeypatch.setattr(runner.previous, "port_free", lambda: pytest.fail("probed with override"))
    monkeypatch.setattr(runner.support, "spawn", lambda *_: pytest.fail("spawned with override"))
    with pytest.raises(runner.support.Rejected):
        runner.run()


@pytest.mark.parametrize("owners", [set(), {123}, {123, 456}])
def test_fixed_api_port_guard_reads_only_8053_and_refuses_every_occupant(monkeypatch, owners):
    from laicai.platform import local_control

    calls = []
    monkeypatch.setattr(local_control, "_listeners", lambda port: calls.append(port) or owners)
    if owners:
        with pytest.raises(runner.support.Rejected):
            runner.api_port_free()
    else:
        runner.api_port_free()
    assert calls == [8053]


def test_occupied_api_port_refuses_before_allocating_or_spawning(resources, monkeypatch):
    def occupied():
        raise runner.support.Rejected()

    monkeypatch.setattr(runner, "api_port_free", occupied)
    monkeypatch.setattr(
        runner.private, "_private_container", lambda _path: pytest.fail("allocated with occupant")
    )
    with pytest.raises(runner.support.Rejected):
        runner.run()
    assert resources.commands == []


def test_late_api_port_occupant_cannot_be_adopted_as_clean_exit(resources, monkeypatch):
    def guarded():
        resources.api_probes.append(8053)
        if len(resources.api_probes) == 2:
            raise runner.support.Rejected()

    monkeypatch.setattr(runner, "api_port_free", guarded)
    receipt = runner.run()
    assert receipt["status"] == "unknown" and receipt["cleanup_confirmed"] is False
    assert receipt["reason_code"] == runner.UNKNOWN
    assert (runner.Path(receipt["directory"]) / "initdb-password.tmp").is_file()
    assert resources.api_probes == [8053, 8053]
