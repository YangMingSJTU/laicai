"""Pure runner admission tests; never spawn, bind, initialize or connect."""

import json
from types import SimpleNamespace
from xml.etree import ElementTree

import accept_fund_cash_recovery_pg as runner
import pytest


@pytest.fixture
def evidence(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "ARTIFACTS", tmp_path)
    report = ElementTree.Element("testsuite")
    resources = []
    for index, name in enumerate(sorted(runner.CASES), 1):
        directory = tmp_path / ("fund-cash-recovery-pg-" + f"{index:032x}")
        directory.mkdir()
        value = {
            "database": "laicai_test_process_" + f"{index:032x}",
            "oid": index + 100,
            "schema_revision": runner.SCHEMA,
            "table_count": 69,
            "protection_count": 106,
            "sequence_count": 13,
        }
        runner.write(directory / "resource.json", value)
        runner.write(
            directory / "cleanup.json", {**value, "owned_database_cleanup_confirmed": True}
        )
        resources.append({"directory": str(directory), **value})
        case = ElementTree.SubElement(report, "testcase", name=name)
        properties = ElementTree.SubElement(case, "properties")
        ElementTree.SubElement(
            properties, "property", name="artifact_directory", value=str(directory)
        )
    path = tmp_path / "junit.xml"
    ElementTree.ElementTree(report).write(path)
    return SimpleNamespace(path=path, report=report, resources=resources)


def test_help_and_missing_flag_never_reach_run(monkeypatch, capsys):
    monkeypatch.setattr(runner, "run", lambda: pytest.fail("no allocation without --run"))
    assert runner.main(["--help"]) == 0
    assert "--run" in capsys.readouterr().out
    assert runner.main([]) == 2
    assert json.loads(capsys.readouterr().out)["status"] == "rejected"


def test_environment_excludes_pg_overrides_and_all_inherited_secrets(monkeypatch):
    for key in (
        "PGHOST",
        "PGPASSFILE",
        "PGSERVICE",
        "LAICAI_DATABASE_URL",
        "HTTPS_PROXY",
        "PYTHONPATH",
    ):
        monkeypatch.setenv(key, "PRIVATE")
    env = runner.environment()
    assert not any(key.lower().startswith(("pg", "laicai_")) for key in env)
    assert "PRIVATE" not in repr(env) + repr(env.copy())


def test_seven_exact_resources_and_cleanup_receipts_are_required(evidence):
    assert len(runner.CASES) == 7
    assert (
        "test_v2_asgi_get_keeps_recovery_separate_and_every_database_fingerprint_unchanged"
        in runner.CASES
    )
    assert runner.verify_cases(evidence.path, set()) == evidence.resources
    with pytest.raises(runner.Rejected):
        runner.verify_cases(evidence.path, {evidence.resources[0]["directory"].split("\\")[-1]})


def test_original_six_cases_cannot_claim_the_new_asgi_case_completed(evidence):
    missing = next(
        case
        for case in evidence.report
        if case.get("name")
        == "test_v2_asgi_get_keeps_recovery_separate_and_every_database_fingerprint_unchanged"
    )
    evidence.report.remove(missing)
    ElementTree.ElementTree(evidence.report).write(evidence.path)
    with pytest.raises(runner.Rejected):
        runner.verify_cases(evidence.path, set())


@pytest.mark.parametrize("kind", ["failure", "error", "skipped"])
def test_terminal_xml_failure_cannot_be_overruled_by_cleanup(evidence, kind):
    ElementTree.SubElement(list(evidence.report)[0], kind)
    ElementTree.ElementTree(evidence.report).write(evidence.path)
    with pytest.raises(runner.Rejected):
        runner.verify_cases(evidence.path, set())


@pytest.mark.parametrize(
    "mutation",
    [
        {"oid": True},
        {"schema_revision": "0041_fund_cash_sources"},
        {"password": "PRIVATE"},
        {"table_count": 69.0},
        {"protection_count": 96},
        {"sequence_count": 14},
    ],
)
def test_bad_resource_descriptor_is_rejected_without_passing_unknown_fields(evidence, mutation):
    path = runner.Path(evidence.resources[0]["directory"])
    value = {**runner.read(path / "resource.json"), **mutation}
    (path / "resource.json").write_text(json.dumps(value), encoding="utf-8")
    (path / "cleanup.json").write_text(
        json.dumps({**value, "owned_database_cleanup_confirmed": True}), encoding="utf-8"
    )
    with pytest.raises(runner.Rejected):
        runner.verify_cases(evidence.path, set())


def test_unknown_preflight_never_prints_private_exception(monkeypatch, capsys):
    def failed():
        raise RuntimeError("PRIVATE_DSN_PASSWORD")

    monkeypatch.setattr(runner, "run", failed)
    assert runner.main(["--run"]) == 3
    output = capsys.readouterr()
    assert "PRIVATE" not in output.out + output.err
    assert json.loads(output.out)["reason_code"] == runner.UNKNOWN


def test_file_read_is_bounded_before_parsing_or_hashing(tmp_path):
    path = tmp_path / "oversize.json"
    path.write_bytes(b"x" * 101)
    with pytest.raises(runner.Rejected):
        runner.read_raw(path, 100)


def test_integer_cleanup_marker_is_not_a_confirmed_boolean(evidence):
    path = runner.Path(evidence.resources[0]["directory"]) / "cleanup.json"
    value = runner.read(path)
    value["owned_database_cleanup_confirmed"] = 1
    path.write_text(json.dumps(value), encoding="utf-8")
    with pytest.raises(runner.Rejected):
        runner.verify_cases(evidence.path, set())


def test_process_profile_is_explicit_and_cannot_borrow_transaction_success(evidence, monkeypatch):
    calls = []
    monkeypatch.setattr(runner, "run", lambda **kwargs: calls.append(kwargs) or 0)
    assert runner.main(["--run", "--process"]) == 0
    assert calls == [{"process": True}]
    with pytest.raises(runner.Rejected):
        runner.verify_cases(evidence.path, set(), process=True)


def test_process_profile_requires_its_one_exact_resource_and_prefix(evidence, tmp_path):
    directory = tmp_path / ("fund-cash-recovery-process-" + "a" * 32)
    directory.mkdir()
    resource = {key: value for key, value in evidence.resources[0].items() if key != "directory"}
    runner.write(directory / "resource.json", resource)
    runner.write(directory / "cleanup.json", {**resource, "owned_database_cleanup_confirmed": True})
    report = ElementTree.Element("testsuite")
    case = ElementTree.SubElement(report, "testcase", name=next(iter(runner.PROCESS_CASES)))
    properties = ElementTree.SubElement(case, "properties")
    ElementTree.SubElement(properties, "property", name="artifact_directory", value=str(directory))
    ElementTree.ElementTree(report).write(evidence.path)
    assert runner.verify_cases(evidence.path, set(), process=True) == [
        {"directory": str(directory), **resource}
    ]
    with pytest.raises(runner.Rejected):
        runner.verify_cases(evidence.path, set())


@pytest.mark.parametrize("value", [None, 0, 1, "process", [], {}])
def test_invalid_process_profile_never_reaches_resource_allocation(monkeypatch, value):
    monkeypatch.setattr(runner, "port_free", lambda: pytest.fail("no resource access"))
    with pytest.raises(runner.Rejected):
        runner.run(process=value)
