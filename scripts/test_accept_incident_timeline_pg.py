"""Pure admission and original terminal-report checks; no external resources."""

import json
from contextlib import nullcontext
from copy import deepcopy
from types import SimpleNamespace
from xml.etree import ElementTree

import accept_incident_timeline_pg as runner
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


@pytest.fixture
def evidence(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "ARTIFACTS", tmp_path)
    directory = tmp_path / ("incident-timeline-pg-" + "a" * 32)
    directory.mkdir()
    receipt = {
        "contract": runner.CASE_CONTRACT,
        "status": "passed",
        "cleanup_confirmed": True,
        "schema_revision": runner.SCHEMA,
        "identity": identity(),
    }
    write(directory / "receipt.json", receipt)
    report = ElementTree.Element("testsuites")
    suite = ElementTree.SubElement(
        report, "testsuite", tests="1", errors="0", failures="0", skipped="0"
    )
    case = ElementTree.SubElement(
        suite, "testcase", name=runner.CASE, classname="tests.test_current_incident_timeline_pg"
    )
    properties = ElementTree.SubElement(case, "properties")
    ElementTree.SubElement(properties, "property", name="artifact_directory", value=str(directory))
    xml = tmp_path / "junit.xml"
    ElementTree.ElementTree(report).write(xml)
    calls = []
    monkeypatch.setattr(runner, "revalidate", lambda path: calls.append(path) or identity())
    return SimpleNamespace(
        directory=directory, receipt=receipt, xml=xml, report=report, calls=calls
    )


def test_parent_requires_original_terminal_case_and_reopened_bytes(evidence):
    assert runner.resource_from_xml(evidence.xml, set()) == {
        "directory": str(evidence.directory),
        **identity(),
    }
    assert evidence.calls == [evidence.directory]


@pytest.mark.parametrize(
    "kind",
    [
        "skipped",
        "error",
        "failure",
        "duplicate",
        "wrong-case",
        "wrong-class",
        "wrong-count",
        "old-directory",
    ],
)
def test_parent_cannot_replace_original_runner_failure_with_receipt_pass(evidence, kind):
    case = next(evidence.report.iter("testcase"))
    if kind in {"skipped", "error", "failure"}:
        ElementTree.SubElement(case, kind)
    elif kind == "duplicate":
        next(evidence.report.iter("testsuite")).append(deepcopy(case))
    elif kind == "wrong-case":
        case.set("name", "old_test")
    elif kind == "wrong-class":
        case.set("classname", "tests.test_current_worker_alert_pg")
    elif kind == "wrong-count":
        next(evidence.report.iter("testsuite")).set("tests", "2")
    ElementTree.ElementTree(evidence.report).write(evidence.xml)
    with pytest.raises(runner.support.Rejected):
        runner.resource_from_xml(
            evidence.xml, {evidence.directory.name} if kind == "old-directory" else set()
        )
    assert evidence.calls == []


@pytest.mark.parametrize(
    "change",
    [
        {"cleanup_confirmed": 1},
        {"cleanup_confirmed": False},
        {"status": "unknown"},
        {"schema_revision": "0033"},
        {"contract": "old"},
    ],
)
def test_parent_requires_new_strict_case_contract(evidence, change):
    write(evidence.directory / "receipt.json", {**evidence.receipt, **change})
    with pytest.raises(runner.support.Rejected):
        runner.resource_from_xml(evidence.xml, set())
    assert evidence.calls == []


@pytest.mark.parametrize(
    "argv,expected",
    [([], 0), (["--help"], 0), (["-h"], 0), (["--once"], 2), (["--run", "extra"], 2)],
)
def test_default_help_and_bad_arguments_do_not_allocate(monkeypatch, argv, expected):
    monkeypatch.setattr(runner, "run", lambda: pytest.fail("resource operation"))
    assert runner.main(argv) == expected


def test_explicit_run_admission_failure_is_static_and_never_claims_cleanup(monkeypatch, capsys):
    monkeypatch.setattr(runner, "run", lambda: (_ for _ in ()).throw(RuntimeError("PRIVATE")))
    assert runner.main(["--run"]) == 3
    assert capsys.readouterr().out.strip() == runner.UNKNOWN


def test_pg_overrides_reject_before_port_or_directory_probe(monkeypatch):
    monkeypatch.setenv("PGHOST", "PRIVATE")
    monkeypatch.setattr(runner.previous, "port_free", lambda: pytest.fail("port operation"))
    with pytest.raises(runner.support.Rejected):
        runner.run()


def test_confirmed_smart_stop_keeps_pg_data_directory_and_removes_only_password(
    monkeypatch, tmp_path
):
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
    monkeypatch.setattr(runner.support, "ready", lambda *a: {})
    monkeypatch.setattr(runner.support, "connect", lambda *a: nullcontext(object()))
    monkeypatch.setattr(runner.support, "identity", lambda *a: {})
    monkeypatch.setattr(runner.support, "catalog", lambda *a: [["postgres", 5]])
    monkeypatch.setattr(runner.support, "absent", lambda *a: None)
    monkeypatch.setattr(runner.previous, "_cluster_membership", lambda *a: None)
    monkeypatch.setattr(runner, "resource_from_xml", lambda *a: identity())
    receipt = runner.run()
    assert receipt["status"] == "passed" and receipt["cleanup_confirmed"] is True
    assert receipt["data_preserved"] is True
    directory = runner.Path(receipt["directory"])
    assert (directory / "data").is_dir()
    assert not (directory / "initdb-password.tmp").exists()
    assert any("smart" in command for command in calls)
