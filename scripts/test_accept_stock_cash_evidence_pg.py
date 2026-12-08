"""Pure parent admission/retention checks; all resource calls are fakes."""

import json
from contextlib import nullcontext
from copy import deepcopy
from types import SimpleNamespace
from xml.etree import ElementTree

import accept_stock_cash_evidence_pg as runner
import pytest


def write(path, value):
    path.write_text(json.dumps(value), encoding="utf-8")


def identity():
    return {
        "database": "laicai_test_process_" + "a" * 32,
        "oid": 16384,
        "owner": "laicai",
        "owner_oid": 10,
        "marker": "laicai-process-smoke-owner:" + "b" * 32,
        "system_identifier": "12345678901234567890",
    }


def storage_identities():
    return [
        {
            **identity(),
            "database": "laicai_test_process_" + str(index) * 32,
            "oid": 16384 + index,
            "marker": "laicai-process-smoke-owner:" + str(index) * 32,
        }
        for index in range(1, 5)
    ]


@pytest.fixture
def evidence(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "ARTIFACTS", tmp_path)
    directory = tmp_path / ("stock-cash-evidence-pg-" + "a" * 32)
    directory.mkdir()
    birth = {
        "pid": 1234,
        "created_at_ticks": "134372737224851029",
        "witness": "original_windows_process_handle",
    }
    receipt = {
        "contract": runner.CASE_CONTRACT,
        "status": "passed",
        "cleanup_confirmed": True,
        "schema_revision": runner.SCHEMA,
        "identity": identity(),
        "cli": {"pid": 1234, "process_identity": birth, "exit_code": 0, "exit_confirmed": True},
    }
    write(directory / "receipt.json", receipt)
    report = ElementTree.Element("testsuites")
    suite = ElementTree.SubElement(
        report, "testsuite", tests="5", errors="0", failures="0", skipped="0"
    )
    case = ElementTree.SubElement(
        suite, "testcase", name=runner.CASE, classname="tests.test_current_stock_cash_evidence_pg"
    )
    properties = ElementTree.SubElement(case, "properties")
    ElementTree.SubElement(properties, "property", name="artifact_directory", value=str(directory))
    for name, item in zip(sorted(runner.STORAGE_CASES), storage_identities(), strict=True):
        storage_case = ElementTree.SubElement(
            suite, "testcase", name=name, classname="tests.test_stock_cash_evidence_pg"
        )
        props = ElementTree.SubElement(storage_case, "properties")
        for key, value in {
            "owned_test_database": item["database"],
            "owned_test_identity": json.dumps(item),
            "owned_database_cleanup_confirmed": "True",
        }.items():
            ElementTree.SubElement(props, "property", name=key, value=value)
    xml = tmp_path / "junit.xml"
    ElementTree.ElementTree(report).write(xml)
    calls = []
    monkeypatch.setattr(runner, "revalidate", lambda path: calls.append(path) or identity())
    monkeypatch.setattr(
        runner.previous.boundary, "_native_exit", lambda item: {**item, "state": "absent"}
    )
    return SimpleNamespace(
        directory=directory, receipt=receipt, xml=xml, report=report, calls=calls
    )


def test_original_runner_and_reopened_case_and_native_cli_all_required(evidence):
    result = runner.resource_from_xml(evidence.xml, set())
    assert {key: result[key] for key in identity()} == identity()
    assert result["cli_native_exit"]["state"] == "absent"
    assert result["storage_resources"] == storage_identities()
    assert evidence.calls == [evidence.directory]


@pytest.mark.parametrize(
    "kind",
    [
        "skipped",
        "failure",
        "error",
        "duplicate",
        "wrong-case",
        "wrong-class",
        "wrong-count",
        "old-directory",
        "duplicate-path",
    ],
)
def test_receipt_cannot_replace_original_junit(evidence, kind):
    case = next(evidence.report.iter("testcase"))
    if kind in {"skipped", "failure", "error"}:
        ElementTree.SubElement(case, kind)
    elif kind == "duplicate":
        next(evidence.report.iter("testsuite")).append(deepcopy(case))
    elif kind == "wrong-case":
        case.set("name", "old_case")
    elif kind == "wrong-class":
        case.set("classname", "tests.test_stock_cash_evidence_pg")
    elif kind == "wrong-count":
        next(evidence.report.iter("testsuite")).set("tests", "2")
    elif kind == "duplicate-path":
        case.find("properties").append(deepcopy(case.find("properties/property")))
    ElementTree.ElementTree(evidence.report).write(evidence.xml)
    with pytest.raises(runner.support.Rejected):
        runner.resource_from_xml(
            evidence.xml, {evidence.directory.name} if kind == "old-directory" else set()
        )
    assert evidence.calls == []


@pytest.mark.parametrize(
    "kind",
    [
        "missing-storage",
        "storage-skip",
        "storage-fail",
        "wrong-storage-class",
        "storage-no-cleanup",
        "storage-same-name",
        "storage-same-oid",
        "storage-bad-identity",
        "storage-extra-property",
        "storage-artifact-property",
        "storage-duplicate-key",
    ],
)
def test_five_exact_original_cases_and_distinct_owned_identities(evidence, kind):
    suite = next(evidence.report.iter("testsuite"))
    case = list(suite)[1]
    props = case.find("properties")
    mapping = {item.get("name"): item for item in props}
    if kind == "missing-storage":
        suite.remove(case)
    elif kind == "storage-skip":
        ElementTree.SubElement(case, "skipped")
    elif kind == "storage-fail":
        ElementTree.SubElement(case, "failure")
    elif kind == "wrong-storage-class":
        case.set("classname", "tests.test_current_stock_cash_evidence_pg")
    elif kind == "storage-no-cleanup":
        mapping["owned_database_cleanup_confirmed"].set("value", "False")
    elif kind in {"storage-same-name", "storage-same-oid", "storage-bad-identity"}:
        item = storage_identities()[0]
        if kind == "storage-same-name":
            item["database"] = identity()["database"]
            mapping["owned_test_database"].set("value", item["database"])
        elif kind == "storage-same-oid":
            item["oid"] = identity()["oid"]
        else:
            item["oid"] = True
        mapping["owned_test_identity"].set("value", json.dumps(item))
    elif kind in {"storage-extra-property", "storage-artifact-property"}:
        ElementTree.SubElement(
            props,
            "property",
            name="artifact_directory" if kind == "storage-artifact-property" else "unexpected",
            value="PRIVATE",
        )
    else:
        props.append(deepcopy(mapping["owned_test_identity"]))
    ElementTree.ElementTree(evidence.report).write(evidence.xml)
    with pytest.raises(runner.support.Rejected):
        runner.resource_from_xml(evidence.xml, set())


@pytest.mark.parametrize(
    "change",
    [
        {"cleanup_confirmed": 1},
        {"cleanup_confirmed": False},
        {"status": "unknown"},
        {"schema_revision": "0044_exchange_schedule"},
        {"contract": "old"},
    ],
)
def test_exact_current_case_and_confirmed_cleanup(evidence, change):
    write(evidence.directory / "receipt.json", {**evidence.receipt, **change})
    with pytest.raises(runner.support.Rejected):
        runner.resource_from_xml(evidence.xml, set())


@pytest.mark.parametrize(
    "change",
    [
        {"exit_code": 1},
        {"exit_confirmed": False},
        {"pid": 1},
        {
            "process_identity": {
                "pid": True,
                "created_at_ticks": "1",
                "witness": "original_windows_process_handle",
            }
        },
        {
            "process_identity": {
                "pid": 1234,
                "created_at_ticks": "0",
                "witness": "original_windows_process_handle",
            }
        },
        {"process_identity": {"pid": 1234, "created_at_ticks": "1", "witness": "pid_lookup"}},
    ],
)
def test_cli_original_exit_and_birth_cannot_be_substituted(evidence, change):
    receipt = deepcopy(evidence.receipt)
    receipt["cli"].update(change)
    write(evidence.directory / "receipt.json", receipt)
    with pytest.raises(runner.support.Rejected):
        runner.resource_from_xml(evidence.xml, set())


def test_native_unknown_is_not_cleanup_success(evidence, monkeypatch):
    monkeypatch.setattr(
        runner.previous.boundary, "_native_exit", lambda item: {**item, "state": "alive"}
    )
    with pytest.raises(runner.support.Rejected):
        runner.resource_from_xml(evidence.xml, set())


@pytest.mark.parametrize(
    "argv,expected",
    [([], 0), (["--help"], 0), (["-h"], 0), (["--once"], 2), (["--run", "extra"], 2)],
)
def test_no_run_does_not_allocate(monkeypatch, argv, expected):
    monkeypatch.setattr(runner, "run", lambda: pytest.fail("allocation"))
    assert runner.main(argv) == expected


def test_failed_admission_is_static(monkeypatch, capsys):
    monkeypatch.setattr(runner, "run", lambda: (_ for _ in ()).throw(ValueError("PRIVATE")))
    assert runner.main(["--run"]) == 3
    assert capsys.readouterr().out.strip() == runner.UNKNOWN


@pytest.fixture
def resources(monkeypatch, tmp_path):
    for key in list(runner.os.environ):
        if key.upper().startswith("PG"):
            monkeypatch.delenv(key)
    monkeypatch.setattr(runner, "ARTIFACTS", tmp_path)
    monkeypatch.setattr(runner, "PYTHON", runner.Path(__file__))
    binaries = tmp_path / "bin"
    binaries.mkdir()
    for name in ("initdb.exe", "postgres.exe", "pg_ctl.exe"):
        (binaries / name).touch()
    monkeypatch.setattr(runner, "BIN", binaries)
    monkeypatch.setattr(runner.previous, "port_free", lambda: None)
    monkeypatch.setattr(runner.previous, "source_manifest", lambda: {"frozen": "source"})
    monkeypatch.setattr(runner.private, "_private_container", lambda path: path.mkdir())
    calls = []

    def spawn(command, environment):
        calls.append(command)
        if str(command[0]).endswith("initdb.exe"):
            runner.Path(command[command.index("-D") + 1]).mkdir()
        return SimpleNamespace(pid=1000 + len(calls), wait=lambda timeout: 0)

    monkeypatch.setattr(runner.support, "spawn", spawn)
    monkeypatch.setattr(runner.support, "ready", lambda *args: {})
    monkeypatch.setattr(runner.support, "connect", lambda *args: nullcontext(object()))
    monkeypatch.setattr(runner.support, "identity", lambda *args: {})
    monkeypatch.setattr(runner.support, "catalog", lambda *args: [["postgres", 5]])
    monkeypatch.setattr(runner.support, "absent", lambda *args: None)
    monkeypatch.setattr(runner.previous, "_cluster_membership", lambda *args: None)
    monkeypatch.setattr(
        runner,
        "resource_from_xml",
        lambda *args: {**identity(), "storage_resources": storage_identities()},
    )
    return calls


def test_smart_stop_keeps_data_and_removes_only_private_password(resources):
    receipt = runner.run()
    assert receipt["status"] == "passed" and receipt["cleanup_confirmed"] is True
    directory = runner.Path(receipt["directory"])
    assert receipt["data_preserved"] is True and (directory / "data").is_dir()
    assert not (directory / "initdb-password.tmp").exists()
    assert any("smart" in command for command in resources)
    assert not any(
        "force" in command or "immediate" in command or "fast" in command for command in resources
    )


@pytest.mark.parametrize(
    "stage",
    ["original-test-exit", "evidence", "membership", "absence", "source-seal", "smart-stop"],
)
def test_unknown_outcomes_retain_database_cluster_and_password(resources, monkeypatch, stage):
    def fail(*_args):
        raise runner.support.Rejected()

    if stage == "original-test-exit":
        original = runner.support.spawn

        def bad_spawn(command, env):
            child = original(command, env)
            if "pytest" in command:
                child.wait = lambda timeout: 1
            return child

        monkeypatch.setattr(runner.support, "spawn", bad_spawn)
    elif stage == "evidence":
        monkeypatch.setattr(runner, "resource_from_xml", fail)
    elif stage == "membership":
        monkeypatch.setattr(runner.previous, "_cluster_membership", fail)
    elif stage == "absence":
        monkeypatch.setattr(runner.support, "absent", fail)
    elif stage == "source-seal":
        values = iter(({"initial": "source"}, {"final": "source"}))
        monkeypatch.setattr(runner.previous, "source_manifest", lambda: next(values))
    elif stage == "smart-stop":
        original = runner.support.spawn

        def bad_stop(command, env):
            child = original(command, env)
            if "smart" in command:
                child.wait = lambda timeout: 1
            return child

        monkeypatch.setattr(runner.support, "spawn", bad_stop)
    receipt = runner.run()
    assert receipt["status"] == "unknown" and receipt["cleanup_confirmed"] is False
    directory = runner.Path(receipt["directory"])
    assert (directory / "data").is_dir() and (directory / "initdb-password.tmp").is_file()
    if stage != "smart-stop":
        assert not any("smart" in command for command in resources)


def test_pg_overrides_reject_before_any_resource_probe(monkeypatch):
    monkeypatch.setenv("PGHOST", "PRIVATE")
    monkeypatch.setattr(runner.previous, "port_free", lambda: pytest.fail("probe"))
    with pytest.raises(runner.support.Rejected):
        runner.run()
