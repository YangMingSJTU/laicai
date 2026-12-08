"""Only fake processes and temporary files; no PG, API or browser resources."""

import json
from contextlib import nullcontext
from copy import deepcopy
from types import SimpleNamespace
from xml.etree import ElementTree

import accept_release_results_pg as runner
import pytest


def identity(index=1):
    return {
        "database": "laicai_test_process_" + str(index) * 32,
        "oid": 16384 + index,
        "owner": "laicai",
        "owner_oid": 10,
        "marker": "laicai-process-smoke-owner:" + str(index) * 32,
        "system_identifier": "12345678901234567890",
    }


@pytest.fixture(params=[False, True], ids=["directories", "report-links"])
def evidence(request, tmp_path, monkeypatch):
    report_links = request.param
    mode = runner._mode(report_links)
    monkeypatch.setattr(runner, "ARTIFACTS", tmp_path)
    directory = tmp_path / (mode["live_prefix"] + "a" * 32)
    directory.mkdir()
    receipt = {
        "contract": mode["live_contract"],
        "status": "passed",
        "schema_revision": runner.SCHEMA,
        "identity": identity(2),
    }
    (directory / "receipt.json").write_text(json.dumps(receipt), encoding="utf-8")
    report = ElementTree.Element("testsuites")
    suite = ElementTree.SubElement(
        report, "testsuite", tests="2", errors="0", failures="0", skipped="0"
    )
    for index, (name, module) in enumerate(
        (
            (mode["case"], mode["case_module"]),
            (mode["live_case"], mode["live_module"]),
        ),
        1,
    ):
        case = ElementTree.SubElement(suite, "testcase", name=name, classname=module)
        props = ElementTree.SubElement(case, "properties")
        values = {
            "owned_test_identity": json.dumps(identity(index)),
            "owned_database_cleanup_confirmed": "True",
        }
        if index == 1:
            values.update(dict.fromkeys(mode["claims"], "True"))
        else:
            values["artifact_directory"] = str(directory)
        for key, value in values.items():
            ElementTree.SubElement(props, "property", name=key, value=value)
    xml = tmp_path / "junit.xml"
    ElementTree.ElementTree(report).write(xml)
    calls = []
    monkeypatch.setattr(
        runner,
        "revalidate",
        lambda p, **options: calls.append((p, options.get("report_links", False))) or identity(2),
    )
    return SimpleNamespace(
        directory=directory,
        receipt=receipt,
        report=report,
        xml=xml,
        calls=calls,
        report_links=report_links,
        mode=mode,
    )


def test_two_exact_cases_and_thread_based_live_revalidation(evidence):
    result = runner.resources_from_xml(
        evidence.xml, set(), with_browser=True, report_links=evidence.report_links
    )
    assert result["resources"] == [identity(), identity(2)]
    assert evidence.calls == [(evidence.directory, evidence.report_links)]
    assert result["live"]["directory"] == str(evidence.directory)


def test_one_exact_case_mode_never_imports_browser_revalidation(evidence):
    suite = next(evidence.report.iter("testsuite"))
    suite.remove(list(suite)[1])
    suite.set("tests", "1")
    ElementTree.ElementTree(evidence.report).write(evidence.xml)
    assert runner.resources_from_xml(evidence.xml, set(), report_links=evidence.report_links)[
        "resources"
    ] == [identity()]
    assert evidence.calls == []


@pytest.mark.parametrize(
    "kind",
    [
        "skip",
        "failure",
        "error",
        "duplicate",
        "wrong-case",
        "wrong-class",
        "wrong-count",
        "missing-live",
        "old-directory",
        "duplicate-prop",
        "cleanup-false",
        "wrong-scope-claim",
        "bad-identity",
        "duplicate-name",
        "duplicate-oid",
        "duplicate-json-key",
        "unknown-prop",
    ],
)
def test_case_properties_never_replace_exact_original_runner_results(evidence, kind):
    suite = next(evidence.report.iter("testsuite"))
    first, live = list(suite)
    props = first.find("properties")
    mapping = {p.get("name"): p for p in props}
    if kind in {"skip", "failure", "error"}:
        ElementTree.SubElement(first, "skipped" if kind == "skip" else kind)
    elif kind == "duplicate":
        suite.append(deepcopy(first))
    elif kind == "wrong-case":
        first.set("name", "older_case")
    elif kind == "wrong-class":
        first.set("classname", "tests.old")
    elif kind == "wrong-count":
        suite.set("tests", "1")
    elif kind == "missing-live":
        suite.remove(live)
    elif kind == "duplicate-prop":
        props.append(deepcopy(list(props)[0]))
    elif kind == "cleanup-false":
        mapping["owned_database_cleanup_confirmed"].set("value", "False")
    elif kind == "wrong-scope-claim":
        mapping[sorted(evidence.mode["claims"])[0]].set("value", "False")
    elif kind == "bad-identity":
        mapping["owned_test_identity"].set("value", "{}")
    elif kind in {"duplicate-name", "duplicate-oid"}:
        original = identity(2)
        original["database" if kind == "duplicate-name" else "oid"] = identity()[
            "database" if kind == "duplicate-name" else "oid"
        ]
        next(
            p for p in live.findall("properties/property") if p.get("name") == "owned_test_identity"
        ).set("value", json.dumps(original))
    elif kind == "duplicate-json-key":
        mapping["owned_test_identity"].set("value", '{"oid":1,"oid":2}')
    elif kind == "unknown-prop":
        ElementTree.SubElement(props, "property", name="unsafe", value="True")
    ElementTree.ElementTree(evidence.report).write(evidence.xml)
    with pytest.raises(runner.support.Rejected):
        runner.resources_from_xml(
            evidence.xml,
            {evidence.directory.name} if kind == "old-directory" else set(),
            with_browser=True,
            report_links=evidence.report_links,
        )


@pytest.mark.parametrize(
    "field,value", [("status", "unknown"), ("contract", "old/v1"), ("schema_revision", "old")]
)
def test_live_receipt_must_agree_with_reopened_originals(evidence, field, value):
    evidence.receipt[field] = value
    (evidence.directory / "receipt.json").write_text(json.dumps(evidence.receipt), encoding="utf-8")
    with pytest.raises(runner.support.Rejected):
        runner.resources_from_xml(
            evidence.xml, set(), with_browser=True, report_links=evidence.report_links
        )


def test_mode_cannot_admit_other_acceptance_case_names_or_properties(evidence):
    with pytest.raises(runner.support.Rejected):
        runner.resources_from_xml(
            evidence.xml, set(), with_browser=True, report_links=not evidence.report_links
        )
    assert evidence.calls == []


@pytest.mark.parametrize("kind", ["claims", "live-contract", "artifact-prefix"])
def test_mode_contract_claims_and_artifact_namespace_are_independent(evidence, kind):
    other = runner._mode(not evidence.report_links)
    if kind == "claims":
        props = next(evidence.report.iter("testcase")).find("properties")
        for prop in list(props):
            if prop.get("name") in evidence.mode["claims"]:
                props.remove(prop)
        for claim in other["claims"]:
            ElementTree.SubElement(props, "property", name=claim, value="True")
        ElementTree.ElementTree(evidence.report).write(evidence.xml)
    elif kind == "live-contract":
        evidence.receipt["contract"] = other["live_contract"]
        (evidence.directory / "receipt.json").write_text(json.dumps(evidence.receipt))
    else:
        destination = evidence.directory.parent / (other["live_prefix"] + "a" * 32)
        evidence.directory.rename(destination)
        live = list(evidence.report.iter("testcase"))[1]
        next(
            prop
            for prop in live.findall("properties/property")
            if prop.get("name") == "artifact_directory"
        ).set("value", str(destination))
        ElementTree.ElementTree(evidence.report).write(evidence.xml)
    with pytest.raises(runner.support.Rejected):
        runner.resources_from_xml(
            evidence.xml, set(), with_browser=True, report_links=evidence.report_links
        )
    assert evidence.calls == []


@pytest.mark.parametrize("report_links", [False, True])
def test_revalidator_module_is_selected_from_the_closed_mode(monkeypatch, report_links):
    calls = []
    monkeypatch.setattr(
        runner.importlib,
        "import_module",
        lambda module: calls.append(module) or SimpleNamespace(revalidate=lambda p: p),
    )
    assert runner.revalidate("unit-only", report_links=report_links) == "unit-only"
    assert calls == [runner._mode(report_links)["helper"]]


@pytest.mark.parametrize(
    "argv,code",
    [
        ([], 0),
        (["--help"], 0),
        (["-h"], 0),
        (["--with-browser"], 2),
        (["--run", "other"], 2),
        (["--with-browser", "--run"], 2),
        (["--report-links"], 2),
        (["--run", "--with-browser", "--report-links"], 2),
        (["--run", "--report-links", "--report-links"], 2),
        (["--run", "--report-links", "other"], 2),
    ],
)
def test_default_help_and_bad_flags_never_allocate(monkeypatch, argv, code):
    monkeypatch.setattr(runner, "run", lambda **_: pytest.fail("allocated"))
    assert runner.main(argv) == code


@pytest.mark.parametrize("report_links", [False, True])
@pytest.mark.parametrize("with_browser", [False, True])
@pytest.mark.parametrize("status", ["passed", "unknown"])
def test_cli_dispatch_and_original_stdout_are_mode_specific_without_resources(
    monkeypatch, capsys, report_links, with_browser, status
):
    calls = []
    monkeypatch.setattr(
        runner, "run", lambda **options: calls.append(options) or {"status": status}
    )
    argv = ["--run"] + (["--report-links"] if report_links else [])
    argv += ["--with-browser"] if with_browser else []
    assert runner.main(argv) == (0 if status == "passed" else 3)
    assert calls == [{"with_browser": with_browser, "report_links": report_links}]
    assert capsys.readouterr().out.strip() == runner._mode(report_links)["stdout"] + (
        "PASSED" if status == "passed" else "UNKNOWN"
    )


@pytest.mark.parametrize("report_links", [False, True])
def test_cli_primary_exception_preserves_original_closed_unknown_output(
    monkeypatch, capsys, report_links
):
    def rejected(**_options):
        raise RuntimeError("private exception must not print")

    monkeypatch.setattr(runner, "run", rejected)
    assert runner.main(["--run"] + (["--report-links"] if report_links else [])) == 3
    assert capsys.readouterr().out.strip() == (
        "RELEASE_REPORT_LINK_PG_UNKNOWN" if report_links else runner.UNKNOWN
    )


@pytest.mark.parametrize("value", [None, 1, "true"])
def test_invalid_internal_mode_rejects_before_port_or_allocation(monkeypatch, value):
    monkeypatch.setattr(runner.previous, "port_free", lambda: pytest.fail("probe"))
    with pytest.raises(runner.support.Rejected):
        runner.run(report_links=value)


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
    monkeypatch.setattr(runner.previous, "port_free", lambda: None)
    monkeypatch.setattr(runner, "source_manifest", lambda: {"frozen": "source"})
    monkeypatch.setattr(runner.private, "_private_container", lambda p: p.mkdir())
    commands, environments = [], []

    def spawn(command, env):
        commands.append(command)
        environments.append(env)
        if str(command[0]).endswith("initdb.exe"):
            runner.Path(command[command.index("-D") + 1]).mkdir()
        return SimpleNamespace(pid=1000 + len(commands), wait=lambda timeout: 0)

    monkeypatch.setattr(runner.support, "spawn", spawn)
    monkeypatch.setattr(runner.support, "ready", lambda *_: {})
    monkeypatch.setattr(runner.support, "connect", lambda *_: nullcontext(object()))
    monkeypatch.setattr(runner.support, "identity", lambda *_: {})
    monkeypatch.setattr(runner.support, "catalog", lambda *_: [["postgres", 5]])
    monkeypatch.setattr(runner.support, "absent", lambda *_: None)
    monkeypatch.setattr(runner.previous, "_cluster_membership", lambda *_: None)
    monkeypatch.setattr(
        runner, "resources_from_xml", lambda *_a, **_k: {"resources": [identity()], "live": None}
    )
    return commands, environments


@pytest.mark.parametrize("report_links", [False, True])
@pytest.mark.parametrize("with_browser", [False, True])
def test_success_uses_only_smart_stop_retains_data_and_removes_its_password(
    resources, report_links, with_browser
):
    commands, environments = resources
    mode = runner._mode(report_links)
    result = runner.run(with_browser=with_browser, report_links=report_links)
    assert result["status"] == "passed" and result["cleanup_confirmed"] is True
    assert result["contract"] == mode["contract"]
    assert result["scope"]["normal_tcp_built_ui"] is with_browser
    assert result["scope"]["report_link_pg" if report_links else "directory_pg"] is True
    assert ("directory_pg" if report_links else "report_link_pg") not in result["scope"]
    assert result["scope"]["test_seconds"] == 220 and result["scope"]["total_seconds"] == 300
    output = runner.Path(result["directory"])
    assert output.name.startswith(mode["output_prefix"])
    assert (output / "data").is_dir() and result["data_preserved"] is True
    assert not (output / "initdb-password.tmp").exists()
    assert result["processes"]["pytest"]["exit_code"] == 0
    assert any("smart" in c for c in commands)
    assert not any(set(c) & {"fast", "immediate", "force"} for c in commands)
    assert mode["test"] in commands[2]
    assert (mode["live_test"] in commands[2]) is with_browser
    if with_browser:
        assert environments[2][mode["live_flag"]] == "1"
    else:
        assert mode["live_flag"] not in environments[2]
    assert (runner.TEST if report_links else runner.REPORT_TEST) not in commands[2]
    assert (
        "LAICAI_RELEASE_RESULTS_LIVE_E2E" if report_links else "LAICAI_RELEASE_REPORT_LINK_LIVE_E2E"
    ) not in environments[2]
    assert all(environments[2][flag] == "1" for flag in runner.FLAGS)
    assert "LAICAI_RELEASE_RESULTS_CASE_DEADLINE" in environments[2]
    assert environments[2]["LAICAI_RELEASE_RESULTS_TEST_ADMIN_URL"].endswith(
        "@127.0.0.1:15432/laicai_test_release_results_admin"
    )
    assert all(
        environments[2][flag] == "0"
        for flag in (
            "LAICAI_MARKET_COLLECTION_ENABLED",
            "LAICAI_FUND_DISTRIBUTIONS_ENABLED",
            "LAICAI_FUND_PROFILES_ENABLED",
            "LAICAI_FUND_CASH_SOURCES_ENABLED",
            "LAICAI_STOCK_PROFILES_ENABLED",
            "LAICAI_STOCK_DAILY_DISPLAY_ENABLED",
            "LAICAI_INCIDENT_MONITOR_ENABLED",
            "LAICAI_AUTH_ENABLED",
            "LAICAI_STOCK_CASH_EVIDENCE_ENABLED",
        )
    )


@pytest.mark.parametrize(
    "stage", ["original-exit", "evidence", "membership", "absence", "source-seal", "smart-stop"]
)
@pytest.mark.parametrize("report_links", [False, True])
def test_unknown_retains_cluster_and_credentials_without_force(
    resources, monkeypatch, stage, report_links
):
    commands, _ = resources

    def fail(*_a, **_k):
        raise runner.support.Rejected()

    if stage in {"original-exit", "smart-stop"}:
        original = runner.support.spawn

        def spawn(command, env):
            child = original(command, env)
            if (stage == "original-exit" and "pytest" in command) or (
                stage == "smart-stop" and "smart" in command
            ):
                child.wait = lambda timeout: 1
            return child

        monkeypatch.setattr(runner.support, "spawn", spawn)
    elif stage == "evidence":
        monkeypatch.setattr(runner, "resources_from_xml", fail)
    elif stage == "membership":
        monkeypatch.setattr(runner.previous, "_cluster_membership", fail)
    elif stage == "absence":
        monkeypatch.setattr(runner.support, "absent", fail)
    else:
        values = iter(({"initial": "a"}, {"final": "b"}))
        monkeypatch.setattr(runner, "source_manifest", lambda: next(values))
    result = runner.run(report_links=report_links)
    assert result["status"] == "unknown" and result["cleanup_confirmed"] is False
    assert result["reason_code"] == runner._mode(report_links)["unknown"]
    assert (runner.Path(result["directory"]) / "initdb-password.tmp").is_file()
    if stage != "smart-stop":
        assert not any("smart" in c for c in commands)


def test_pg_overrides_fail_before_port_or_allocation(monkeypatch):
    monkeypatch.setenv("PGHOST", "unit-only")
    monkeypatch.setattr(runner.previous, "port_free", lambda: pytest.fail("probe"))
    with pytest.raises(runner.support.Rejected):
        runner.run()
