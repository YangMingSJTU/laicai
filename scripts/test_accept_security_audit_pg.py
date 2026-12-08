"""Pure runner evidence admission; never spawn, bind or connect."""

import json
from pathlib import Path
from types import SimpleNamespace
from xml.etree import ElementTree

import accept_security_audit_pg as runner
import pytest


@pytest.fixture
def evidence(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "ARTIFACTS", tmp_path)
    report = ElementTree.Element("testsuite")
    resources = []
    for index, name in enumerate(sorted(runner.CASES), 1):
        directory = tmp_path / ("security-audit-pg-" + f"{index:032x}")
        directory.mkdir()
        value = {
            "database": "laicai_test_process_" + f"{index:032x}",
            "oid": index + 100,
            "owner": 10,
            "marker": "laicai-process-smoke-owner:" + f"{index:032x}",
            "schema_revision": runner.SCHEMA,
            "table_count": 69,
            "protection_count": 106,
            "sequence_count": 13,
        }
        runner.support.write(directory / "resource.json", value)
        runner.support.write(
            directory / "cleanup.json", {**value, "owned_database_cleanup_confirmed": True}
        )
        resources.append({"directory": str(directory), **value})
        case = ElementTree.SubElement(
            report, "testcase", name=name, classname="tests.test_security_audit_pg"
        )
        properties = ElementTree.SubElement(case, "properties")
        ElementTree.SubElement(
            properties, "property", name="artifact_directory", value=str(directory)
        )
    path = tmp_path / "junit.xml"
    ElementTree.ElementTree(report).write(path)
    return SimpleNamespace(path=path, report=report, resources=resources)


def test_help_and_missing_run_never_allocate(monkeypatch, capsys):
    monkeypatch.setattr(runner, "run", lambda: pytest.fail("No resources without explicit run"))
    assert runner.main(["--help"]) == 0
    assert "--run" in capsys.readouterr().out
    for arguments in ([], ["--run", "--unknown"], ["--RUN"]):
        assert runner.main(arguments) == 2
        assert json.loads(capsys.readouterr().out)["status"] == "rejected"


def test_all_four_original_cases_and_independent_cleanup_are_required(evidence):
    assert len(runner.CASES) == 4
    assert runner.resources_from_xml(evidence.path, set()) == evidence.resources
    first = evidence.resources[0]
    with pytest.raises(runner.support.Rejected):
        runner.resources_from_xml(evidence.path, {Path(first["directory"]).name})


@pytest.mark.parametrize("kind", ["failure", "error", "skipped"])
def test_any_terminal_failure_overrules_successful_cleanup(evidence, kind):
    ElementTree.SubElement(list(evidence.report)[0], kind)
    ElementTree.ElementTree(evidence.report).write(evidence.path)
    with pytest.raises(runner.support.Rejected):
        runner.resources_from_xml(evidence.path, set())


@pytest.mark.parametrize(
    "mutation",
    [
        {"oid": True},
        {"owner": True},
        {"owner": 0},
        {"oid": 2**32},
        {"database": "laicai_local_20261020"},
        {"schema_revision": "0042_fund_cash_recovery"},
        {"table_count": 65},
        {"protection_count": 97},
        {"sequence_count": 14},
        {"marker": "unverified"},
        {"unexpected": "private"},
        {"table_count": True},
    ],
)
def test_invalid_or_historical_resources_are_not_current_evidence(evidence, mutation):
    directory = Path(evidence.resources[0]["directory"])
    value = runner.support.read(directory / "resource.json") | mutation
    for filename, body in (
        ("resource.json", value),
        ("cleanup.json", {**value, "owned_database_cleanup_confirmed": True}),
    ):
        path = directory / filename
        path.unlink()
        runner.support.write(path, body)
    with pytest.raises(runner.support.Rejected):
        runner.resources_from_xml(evidence.path, set())


@pytest.mark.parametrize("kind", ["missing", "wrong_class", "extra", "duplicate"])
def test_case_identity_must_be_complete_and_exact(evidence, kind):
    first = list(evidence.report)[0]
    if kind == "missing":
        evidence.report.remove(first)
    elif kind == "wrong_class":
        first.set("classname", "tests.unrelated")
    elif kind == "extra":
        ElementTree.SubElement(evidence.report, "testcase", name="not_requested")
    else:
        list(evidence.report)[1].set("name", first.get("name"))
    ElementTree.ElementTree(evidence.report).write(evidence.path)
    with pytest.raises(runner.support.Rejected):
        runner.resources_from_xml(evidence.path, set())


def test_unknown_run_never_prints_original_exception(monkeypatch, capsys):
    def fail():
        raise RuntimeError("private://credential")

    monkeypatch.setattr(runner, "run", fail)
    assert runner.main(["--run"]) == 3
    output = capsys.readouterr().out
    assert "private" not in output
    assert json.loads(output) == {"status": "unknown", "reason_code": runner.UNKNOWN}


def test_source_manifest_detects_changed_and_added_source_but_not_ignored_artifacts(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(runner, "ROOT", tmp_path)
    for relative in (
        "backend/src/a.py",
        "backend/migrations/m.py",
        "backend/tests/t.py",
        "scripts/accept_security_audit_pg.py",
        "scripts/accept_fund_cash_recovery_pg.py",
    ):
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"# synthetic source\n")
    (tmp_path / "backend/src/__init__.py").touch()
    initial = runner.source_manifest()
    assert len(initial) == 6
    assert initial["backend/src/__init__.py"] == (
        "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    )
    assert initial == runner.source_manifest()
    (tmp_path / "backend/src/a.py").write_bytes(b"# changed synthetic source\n")
    assert runner.source_manifest() != initial
    original = runner.source_manifest()
    (tmp_path / "backend/src/new.py").write_bytes(b"# another synthetic source\n")
    assert runner.source_manifest() != original
    with_new = runner.source_manifest()
    (tmp_path / "artifacts").mkdir()
    (tmp_path / "artifacts/not-source.py").write_bytes(b"# ignored synthetic artifact\n")
    assert runner.source_manifest() == with_new
