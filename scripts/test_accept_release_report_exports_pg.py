"""Export-mode parent regression with fake processes and temporary files only."""

import json
from copy import deepcopy
from types import SimpleNamespace
from xml.etree import ElementTree

import accept_release_results_pg as runner
import pytest
import test_accept_release_results_pg as legacy

# Reuse the unchanged legacy fake-process fixture, not any PG lifecycle implementation.
resources = legacy.resources
PG_CASE = "test_normal_report_exports_are_readonly_and_recheck_permission"
PG_MODULE = "tests.test_release_report_export_pg"
LIVE_CASE = "test_normal_report_export_downloads_in_four_width_built_ui"
LIVE_MODULE = "tests.test_release_report_export_live_pg"
CLAIMS = {
    "normal_fixture_json_csv_and_closed_http_errors",
    "exports_unchanged_69_tables_106_protections_13_sequences",
}


def test_export_mode_is_an_independent_closed_contract():
    mode = runner._mode(False, True)
    assert mode["contract"] == "release-report-export-pg-cluster/v1"
    assert mode["unknown"] == "RELEASE_REPORT_EXPORT_PG_CLUSTER_OUTCOME_UNCONFIRMED"
    assert mode["claims"] == CLAIMS
    assert (mode["case"], mode["case_module"]) == (PG_CASE, PG_MODULE)
    assert (mode["live_case"], mode["live_module"]) == (LIVE_CASE, LIVE_MODULE)
    assert mode["test"] == "backend/tests/test_release_report_export_pg.py::" + PG_CASE
    assert mode["live_test"] == "backend/tests/test_release_report_export_live_pg.py::" + LIVE_CASE
    assert mode["helper"] == "release_report_export_live_pg"
    assert mode["live_contract"] == "release-report-export-normal-tcp-built/v1"
    assert mode["live_flag"] == "LAICAI_RELEASE_REPORT_EXPORT_LIVE_E2E"
    assert mode["output_prefix"] == "release-report-export-pg-cluster-"
    assert mode["live_prefix"] == "release-report-export-normal-"


@pytest.mark.parametrize(
    "argv,code",
    [
        ([], 0),
        (["--help"], 0),
        (["-h"], 0),
        (["--report-exports"], 2),
        (["--run", "--report-exports", "--report-exports"], 2),
        (["--run", "--run", "--report-exports"], 2),
        (["--run", "--report-exports", "--report-links"], 2),
        (["--run", "--report-links", "--report-exports"], 2),
        (["--run", "--with-browser", "--report-exports"], 2),
        (["--report-exports", "--run"], 2),
        (["--run", "--report-exports", "--with-browser", "--with-browser"], 2),
        (["--run", "--report-exports", "unexpected"], 2),
        (["--run", "--report-exports=true"], 2),
        (["--help", "--report-exports"], 2),
    ],
)
def test_help_and_invalid_modes_do_not_probe_spawn_or_connect(monkeypatch, capsys, argv, code):
    def forbidden(*_args, **_kwargs):
        pytest.fail("resource operation reached before explicit valid run")

    monkeypatch.setattr(runner, "run", forbidden)
    monkeypatch.setattr(runner.previous, "port_free", forbidden)
    monkeypatch.setattr(runner.support, "spawn", forbidden)
    monkeypatch.setattr(runner.support, "connect", forbidden)
    monkeypatch.setattr(runner, "source_manifest", forbidden)
    assert runner.main(argv) == code
    text = capsys.readouterr().out.strip()
    assert (
        ("--report-exports" in text)
        if code == 0
        else text == "RELEASE_RESULTS_PG_ARGUMENTS_INVALID"
    )


def test_default_main_reads_only_help_from_empty_argv(monkeypatch, capsys):
    monkeypatch.setattr(runner.sys, "argv", ["accept_release_results_pg.py"])
    monkeypatch.setattr(runner, "run", lambda **_: pytest.fail("spawned from default help"))
    assert runner.main() == 0
    assert "Usage:" in capsys.readouterr().out


@pytest.mark.parametrize("with_browser", [False, True])
@pytest.mark.parametrize("status,code", [("passed", 0), ("unknown", 3)])
def test_export_cli_dispatch_and_original_exit_codes(
    monkeypatch, capsys, with_browser, status, code
):
    calls = []
    monkeypatch.setattr(
        runner, "run", lambda **options: calls.append(options) or {"status": status}
    )
    args = ["--run", "--report-exports"] + (["--with-browser"] if with_browser else [])
    assert runner.main(args) == code
    assert calls == [{"with_browser": with_browser, "report_links": False, "report_exports": True}]
    assert capsys.readouterr().out.strip() == "RELEASE_REPORT_EXPORT_PG_" + (
        "PASSED" if status == "passed" else "UNKNOWN"
    )


@pytest.mark.parametrize(
    "error", [RuntimeError("PRIVATE_CREDENTIAL"), SystemExit(19), KeyboardInterrupt()]
)
def test_original_primary_failures_map_to_closed_unknown_without_private_output(
    monkeypatch, capsys, error
):
    def failed(**_options):
        raise error

    monkeypatch.setattr(runner, "run", failed)
    assert runner.main(["--run", "--report-exports", "--with-browser"]) == 3
    assert capsys.readouterr().out.strip() == "RELEASE_REPORT_EXPORT_PG_UNKNOWN"


@pytest.mark.parametrize("links,exports", [(True, True), (False, 1), (False, "true"), (None, True)])
def test_invalid_internal_modes_refuse_before_any_port_probe(monkeypatch, links, exports):
    monkeypatch.setattr(runner.previous, "port_free", lambda: pytest.fail("probed"))
    with pytest.raises(runner.support.Rejected):
        runner.run(report_links=links, report_exports=exports)


def test_export_replay_imports_only_its_normal_helper(monkeypatch):
    calls = []
    monkeypatch.setattr(runner.sys, "path", list(runner.sys.path))
    monkeypatch.setattr(
        runner.importlib,
        "import_module",
        lambda name: calls.append(name) or SimpleNamespace(revalidate=lambda path: path),
    )
    assert runner.revalidate("saved-only", report_exports=True) == "saved-only"
    assert calls == ["release_report_export_live_pg"]


@pytest.fixture
def evidence(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "ARTIFACTS", tmp_path)
    directory = tmp_path / ("release-report-export-normal-" + "a" * 32)
    directory.mkdir()
    receipt = {
        "contract": "release-report-export-normal-tcp-built/v1",
        "status": "passed",
        "schema_revision": "0046_forward_simulation",
        "identity": legacy.identity(2),
    }
    (directory / "receipt.json").write_text(json.dumps(receipt), encoding="utf-8")
    xml = tmp_path / "junit.xml"
    document = ElementTree.Element("testsuites")
    suite = ElementTree.SubElement(
        document, "testsuite", tests="2", failures="0", errors="0", skipped="0"
    )
    for index, (name, module) in enumerate(((PG_CASE, PG_MODULE), (LIVE_CASE, LIVE_MODULE)), 1):
        case = ElementTree.SubElement(suite, "testcase", name=name, classname=module)
        props = ElementTree.SubElement(case, "properties")
        values = {
            "owned_test_identity": json.dumps(legacy.identity(index)),
            "owned_database_cleanup_confirmed": "True",
        }
        values.update(
            dict.fromkeys(CLAIMS, "True") if index == 1 else {"artifact_directory": str(directory)}
        )
        for key, value in values.items():
            ElementTree.SubElement(props, "property", name=key, value=value)
    ElementTree.ElementTree(document).write(xml)
    calls = []

    def replay(path, *, report_links=False, report_exports=False):
        calls.append((path, report_links, report_exports))
        return legacy.identity(2)

    monkeypatch.setattr(runner, "revalidate", replay)
    return SimpleNamespace(
        directory=directory, receipt=receipt, document=document, suite=suite, xml=xml, calls=calls
    )


def test_two_exact_export_cases_reopen_original_normal_http_and_browser_proof(evidence):
    result = runner.resources_from_xml(evidence.xml, set(), with_browser=True, report_exports=True)
    assert result["resources"] == [legacy.identity(), legacy.identity(2)]
    assert evidence.calls == [(evidence.directory, False, True)]
    assert result["live"] == {"directory": str(evidence.directory), "identity": legacy.identity(2)}


def test_pg_only_does_not_import_or_require_browser_artifacts(evidence):
    evidence.suite.remove(list(evidence.suite)[1])
    evidence.suite.set("tests", "1")
    ElementTree.ElementTree(evidence.document).write(evidence.xml)
    result = runner.resources_from_xml(evidence.xml, set(), report_exports=True)
    assert result == {"resources": [legacy.identity()], "live": None}
    assert evidence.calls == []


@pytest.mark.parametrize(
    "kind",
    [
        "wrong-case",
        "wrong-module",
        "old-directory-case",
        "old-link-case",
        "duplicate-case",
        "missing-live",
        "extra-suite",
        "skip",
        "failure",
        "error",
        "bad-count",
        "bad-failure-count",
        "duplicate-property",
        "missing-claim",
        "legacy-claim",
        "unknown-claim",
        "false-claim",
        "cleanup-false",
        "live-cleanup-false",
        "duplicate-database",
        "duplicate-oid",
        "identity-extra",
        "identity-bool-oid",
        "identity-duplicate-json",
        "old-artifact",
    ],
)
def test_exact_pg_claims_and_xml_results_cannot_be_replaced(evidence, kind):
    first, live = list(evidence.suite)
    properties = first.find("properties")
    props = {row.get("name"): row for row in properties}
    live_props = {row.get("name"): row for row in live.find("properties")}
    if kind == "wrong-case":
        first.set("name", "different_export_case")
    elif kind == "wrong-module":
        first.set("classname", "tests.foreign")
    elif kind == "old-directory-case":
        first.set("name", runner.CASE)
    elif kind == "old-link-case":
        first.set("name", runner.REPORT_CASE)
    elif kind == "duplicate-case":
        evidence.suite.append(deepcopy(first))
    elif kind == "missing-live":
        evidence.suite.remove(live)
    elif kind == "extra-suite":
        ElementTree.SubElement(evidence.document, "testsuite", tests="0")
    elif kind in {"skip", "failure", "error"}:
        ElementTree.SubElement(first, "skipped" if kind == "skip" else kind)
    elif kind == "bad-count":
        evidence.suite.set("tests", "1")
    elif kind == "bad-failure-count":
        evidence.suite.set("failures", "1")
    elif kind == "duplicate-property":
        properties.append(deepcopy(props["owned_test_identity"]))
    elif kind == "missing-claim":
        properties.remove(props[sorted(CLAIMS)[0]])
    elif kind == "legacy-claim":
        props[sorted(CLAIMS)[0]].set("name", sorted(runner._mode(False)["claims"])[0])
    elif kind == "unknown-claim":
        ElementTree.SubElement(properties, "property", name="worker_ran", value="True")
    elif kind == "false-claim":
        props[sorted(CLAIMS)[0]].set("value", "False")
    elif kind == "cleanup-false":
        props["owned_database_cleanup_confirmed"].set("value", "False")
    elif kind == "live-cleanup-false":
        live_props["owned_database_cleanup_confirmed"].set("value", "False")
    elif kind == "identity-duplicate-json":
        props["owned_test_identity"].set("value", '{"oid":1,"oid":2}')
    elif kind in {"identity-extra", "identity-bool-oid"}:
        identity = legacy.identity()
        identity["extra" if kind == "identity-extra" else "oid"] = True
        props["owned_test_identity"].set("value", json.dumps(identity))
    elif kind in {"duplicate-database", "duplicate-oid"}:
        identity = legacy.identity(2)
        key = "database" if kind == "duplicate-database" else "oid"
        identity[key] = legacy.identity()[key]
        live_props["owned_test_identity"].set("value", json.dumps(identity))
    ElementTree.ElementTree(evidence.document).write(evidence.xml)
    with pytest.raises(runner.support.Rejected):
        runner.resources_from_xml(
            evidence.xml,
            {evidence.directory.name} if kind == "old-artifact" else set(),
            with_browser=True,
            report_exports=True,
        )


@pytest.mark.parametrize(
    "field,value",
    [
        ("status", "unknown"),
        ("contract", "release-report-link-normal-tcp-built/v1"),
        ("schema_revision", "0044_exchange_schedule"),
        ("identity", legacy.identity(3)),
    ],
)
def test_live_receipt_must_match_the_original_export_case(evidence, field, value):
    evidence.receipt[field] = value
    (evidence.directory / "receipt.json").write_text(json.dumps(evidence.receipt), encoding="utf-8")
    with pytest.raises(runner.support.Rejected):
        runner.resources_from_xml(evidence.xml, set(), with_browser=True, report_exports=True)
    assert evidence.calls == []


def test_passing_xml_cannot_override_a_failed_reopen(evidence, monkeypatch):
    def failed(*_args, **_kwargs):
        raise runner.support.Rejected()

    monkeypatch.setattr(runner, "revalidate", failed)
    with pytest.raises(runner.support.Rejected):
        runner.resources_from_xml(evidence.xml, set(), with_browser=True, report_exports=True)


@pytest.mark.parametrize("with_browser", [False, True])
def test_fake_export_run_preserves_shared_budget_and_uses_only_its_cases(resources, with_browser):
    commands, environments = resources
    result = runner.run(with_browser=with_browser, report_exports=True)
    assert result["status"] == "passed" and result["cleanup_confirmed"] is True
    assert result["contract"] == "release-report-export-pg-cluster/v1"
    assert result["scope"]["report_export_pg"] is True
    assert result["scope"]["normal_tcp_built_ui"] is with_browser
    assert "report_link_pg" not in result["scope"] and "directory_pg" not in result["scope"]
    assert result["scope"]["test_seconds"] == 220 and result["scope"]["total_seconds"] == 300
    assert result["data_preserved"] is True and (runner.Path(result["directory"]) / "data").is_dir()
    assert not (runner.Path(result["directory"]) / "initdb-password.tmp").exists()
    assert "backend/tests/test_release_report_export_pg.py::" + PG_CASE in commands[2]
    assert (
        "backend/tests/test_release_report_export_live_pg.py::" + LIVE_CASE in commands[2]
    ) is with_browser
    assert runner.TEST not in commands[2] and runner.REPORT_TEST not in commands[2]
    assert all(environments[2][flag] == "1" for flag in runner.FLAGS)
    assert (environments[2].get("LAICAI_RELEASE_REPORT_EXPORT_LIVE_E2E") == "1") is with_browser
    assert "LAICAI_RELEASE_RESULTS_LIVE_E2E" not in environments[2]
    assert "LAICAI_RELEASE_REPORT_LINK_LIVE_E2E" not in environments[2]
    assert all(
        value == "0"
        for key, value in environments[2].items()
        if key.startswith("LAICAI_") and key.endswith("_ENABLED")
    )
    assert len([command for command in commands if "smart" in command]) == 1
    assert not any(set(command) & {"fast", "immediate", "force"} for command in commands)


@pytest.mark.parametrize("exit_code", [1, 5, 124, False])
def test_original_nonzero_or_invalid_pytest_exit_retains_unknown_and_credentials(
    resources, monkeypatch, exit_code
):
    commands, _ = resources
    original = runner.support.spawn

    def spawn(command, environment):
        child = original(command, environment)
        if "pytest" in command:
            child.wait = lambda timeout: exit_code
        return child

    monkeypatch.setattr(runner.support, "spawn", spawn)
    result = runner.run(report_exports=True)
    assert result["status"] == "unknown" and result["cleanup_confirmed"] is False
    assert result["reason_code"] == "RELEASE_REPORT_EXPORT_PG_CLUSTER_OUTCOME_UNCONFIRMED"
    assert result["processes"]["pytest"]["exit_code"] == (
        None if type(exit_code) is bool else exit_code
    )
    assert (runner.Path(result["directory"]) / "initdb-password.tmp").is_file()
    assert not any("smart" in command for command in commands)


@pytest.mark.parametrize(
    "stage", ["evidence", "membership", "absence", "source-seal", "smart-stop"]
)
def test_export_unknown_never_adopts_or_forces_cleanup(resources, monkeypatch, stage):
    commands, _ = resources

    def failed(*_args, **_kwargs):
        raise runner.support.Rejected()

    if stage == "evidence":
        monkeypatch.setattr(runner, "resources_from_xml", failed)
    elif stage == "membership":
        monkeypatch.setattr(runner.previous, "_cluster_membership", failed)
    elif stage == "absence":
        monkeypatch.setattr(runner.support, "absent", failed)
    elif stage == "source-seal":
        seals = iter(({"initial": "a"}, {"final": "b"}))
        monkeypatch.setattr(runner, "source_manifest", lambda: next(seals))
    else:
        original = runner.support.spawn

        def spawn(command, environment):
            child = original(command, environment)
            if "smart" in command:
                child.wait = lambda timeout: 1
            return child

        monkeypatch.setattr(runner.support, "spawn", spawn)
    result = runner.run(report_exports=True)
    assert result["status"] == "unknown" and result["cleanup_confirmed"] is False
    assert result["data_preserved"] is True
    assert (runner.Path(result["directory"]) / "initdb-password.tmp").is_file()
    if stage != "smart-stop":
        assert not any("smart" in command for command in commands)
    assert not any(set(command) & {"fast", "immediate", "force"} for command in commands)


def test_pg_override_is_rejected_before_port_or_allocation(monkeypatch):
    monkeypatch.setenv("PGHOST", "unit-only")
    monkeypatch.setattr(runner.previous, "port_free", lambda: pytest.fail("probed"))
    with pytest.raises(runner.support.Rejected):
        runner.run(report_exports=True)
