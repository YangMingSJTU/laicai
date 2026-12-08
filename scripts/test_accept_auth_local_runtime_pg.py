"""Pure parent protocol checks with temporary files and forbidden resource seams."""

import hashlib
import json
from copy import deepcopy
from types import SimpleNamespace
from xml.etree import ElementTree

import accept_auth_local_runtime_pg as runner
import pytest


def identity():
    return {
        "database": "laicai_test_process_" + "1" * 32,
        "oid": 16385,
        "owner": "laicai",
        "owner_oid": 10,
        "marker": "laicai-process-smoke-owner:" + "2" * 32,
        "system_identifier": "7700130856057557020",
    }


@pytest.mark.parametrize(
    "argv,code",
    [
        ([], 0),
        (["--help"], 0),
        (["-h"], 0),
        (["--run", "--run"], 2),
        (["--run", "--with-browser"], 2),
        (["--run", "PRIVATE_ARGUMENT"], 2),
        (["--run=true"], 2),
        (["--help", "--run"], 2),
        (["--port", "8055"], 2),
    ],
)
def test_default_help_and_bad_arguments_never_touch_resources(monkeypatch, capsys, argv, code):
    def forbidden(*_args, **_kwargs):
        pytest.fail("unexpected resource operation")

    monkeypatch.setattr(runner, "run", forbidden)
    monkeypatch.setattr(runner.previous, "port_free", forbidden)
    monkeypatch.setattr(runner.support, "spawn", forbidden)
    monkeypatch.setattr(runner.support, "connect", forbidden)
    monkeypatch.setattr(runner.private, "_private_container", forbidden)
    monkeypatch.setattr(runner, "source_manifest", forbidden)
    assert runner.main(argv) == code
    assert capsys.readouterr() == (
        "Usage: accept_auth_local_runtime_pg.py --run (new owned TEST cluster only)\n"
        if code == 0
        else "AUTH_LOCAL_RUNTIME_PG_ARGUMENTS_INVALID\n",
        "",
    )


@pytest.mark.parametrize("status,code", [("passed", 0), ("unknown", 3)])
def test_explicit_run_keeps_terminal_outcomes_distinct(monkeypatch, capsys, status, code):
    monkeypatch.setattr(runner, "run", lambda: {"status": status})
    assert runner.main(["--run"]) == code
    assert capsys.readouterr() == ("AUTH_LOCAL_RUNTIME_PG_" + status.upper() + "\n", "")


@pytest.mark.parametrize(
    "error", [RuntimeError("PRIVATE_PASSWORD_SESSION_PROBE"), KeyboardInterrupt(), SystemExit(7)]
)
def test_primary_failure_stays_unknown_without_secret_diagnostics(monkeypatch, capsys, error):
    def fail():
        raise error

    monkeypatch.setattr(runner, "run", fail)
    assert runner.main(["--run"]) == 3
    assert capsys.readouterr() == (runner.UNKNOWN + "\n", "")


def test_contract_case_and_budgets_do_not_claim_browser_or_worker_coverage():
    assert runner.CONTRACT == "auth-local-runtime-pg-cluster/v1"
    assert runner.SCHEMA == "0046_forward_simulation"
    assert runner.CASE == "test_password_local_runtime_start_reuse_stop_and_restart"
    assert runner.TEST == "backend/tests/test_auth_local_runtime_live_pg.py::" + runner.CASE
    assert runner.MODULE == "tests.test_auth_local_runtime_live_pg"
    assert runner.FLAGS == (
        "LAICAI_AUTH_LOCAL_RUNTIME_ACCEPTANCE",
        "LAICAI_E2E_DATABASE_ISOLATED",
    )
    assert runner.CLAIMS == {
        "normal_password_start_reuse_stop_restart_verified",
        "whole_database_unchanged",
        "anonymous_and_narrow_capability_boundaries_verified",
    }
    assert (runner.TEST_SECONDS, runner.MAX_SECONDS) == (220, 300)


@pytest.mark.parametrize("port", ["8056", "08055", "8055 ", "private", "", "65536"])
def test_nonfixed_or_malformed_port_rejects_before_any_resource_probe(monkeypatch, port):
    monkeypatch.setattr(runner.os, "environ", {"LAICAI_AUTH_LOCAL_RUNTIME_TEST_PORT": port})

    def forbidden(*_args, **_kwargs):
        pytest.fail("invalid port reached resource operation")

    monkeypatch.setattr(runner.previous, "port_free", forbidden)
    monkeypatch.setattr(runner.support, "spawn", forbidden)
    monkeypatch.setattr(runner.private, "_private_container", forbidden)
    with pytest.raises(runner.support.Rejected):
        runner.run()


@pytest.fixture
def evidence(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "ARTIFACTS", tmp_path)
    directory = tmp_path / ("auth-local-runtime-normal-" + "a" * 32)
    directory.mkdir()
    receipt = {
        "contract": "auth-local-runtime-normal-process/v1",
        "status": "passed",
        "schema_revision": runner.SCHEMA,
        "identity": identity(),
    }
    (directory / "receipt.json").write_text(json.dumps(receipt), encoding="utf-8")
    document = ElementTree.Element("testsuites")
    suite = ElementTree.SubElement(
        document, "testsuite", tests="1", failures="0", errors="0", skipped="0"
    )
    case = ElementTree.SubElement(
        document[0], "testcase", name=runner.CASE, classname=runner.MODULE
    )
    properties = ElementTree.SubElement(case, "properties")
    values = {
        **dict.fromkeys(runner.CLAIMS, "True"),
        "owned_test_identity": json.dumps(identity()),
        "owned_database_cleanup_confirmed": "True",
        "artifact_directory": str(directory),
    }
    for name, value in values.items():
        ElementTree.SubElement(properties, "property", name=name, value=value)
    calls = []
    monkeypatch.setattr(runner, "revalidate", lambda path: calls.append(path) or identity())
    return SimpleNamespace(
        root=tmp_path,
        directory=directory,
        document=document,
        suite=suite,
        case=case,
        properties=properties,
        props={p.get("name"): p for p in properties},
        calls=calls,
    )


def accept(value, old=None):
    path = value.root / "junit.xml"
    ElementTree.ElementTree(value.document).write(path)
    return runner.resources_from_xml(path, set() if old is None else old)


def test_exact_xml_reopens_one_new_case_and_binds_six_identity_fields(evidence):
    assert accept(evidence) == {
        "resources": [identity()],
        "live": {"directory": str(evidence.directory), "identity": identity()},
    }
    assert evidence.calls == [evidence.directory]


@pytest.mark.parametrize(
    "issue",
    [
        "skipped",
        "failure",
        "error",
        "duplicate-case",
        "extra-suite",
        "wrong-case",
        "wrong-module",
        "count",
        "skip-count",
        "failure-count",
        "error-count",
        "duplicate-property",
        "missing-claim",
        "false-claim",
        "cleanup-unknown",
        "extra-property",
        "identity-extra",
        "identity-bool",
        "identity-duplicate",
        "old-directory",
        "wrong-prefix",
        "receipt-unknown",
        "receipt-head",
        "identity-mismatch",
    ],
)
def test_xml_rejects_missing_failed_stale_or_foreign_evidence(evidence, monkeypatch, issue):
    old = set()
    if issue in {"skipped", "failure", "error"}:
        ElementTree.SubElement(evidence.case, issue)
    elif issue == "duplicate-case":
        evidence.suite.append(deepcopy(evidence.case))
    elif issue == "extra-suite":
        ElementTree.SubElement(evidence.document, "testsuite", tests="0")
    elif issue in {"wrong-case", "wrong-module"}:
        evidence.case.set("name" if issue == "wrong-case" else "classname", "foreign")
    elif issue.endswith("count"):
        evidence.suite.set(
            {
                "count": "tests",
                "skip-count": "skipped",
                "failure-count": "failures",
                "error-count": "errors",
            }[issue],
            "2",
        )
    elif issue == "duplicate-property":
        evidence.properties.append(deepcopy(evidence.properties[0]))
    elif issue == "missing-claim":
        evidence.properties.remove(evidence.props[sorted(runner.CLAIMS)[0]])
    elif issue in {"false-claim", "cleanup-unknown"}:
        name = (
            sorted(runner.CLAIMS)[0]
            if issue == "false-claim"
            else "owned_database_cleanup_confirmed"
        )
        evidence.props[name].set("value", "False")
    elif issue == "extra-property":
        ElementTree.SubElement(evidence.properties, "property", name="extra", value="True")
    elif issue.startswith("identity-") and issue != "identity-mismatch":
        changed = identity()
        if issue == "identity-extra":
            changed["schema_revision"] = runner.SCHEMA
        elif issue == "identity-bool":
            changed["oid"] = True
        encoded = json.dumps(changed)
        if issue == "identity-duplicate":
            encoded = encoded[:-1] + ',"oid":16385}'
        evidence.props["owned_test_identity"].set("value", encoded)
    elif issue == "old-directory":
        old.add(evidence.directory.name)
    elif issue == "wrong-prefix":
        foreign = evidence.root / ("local-api-control-normal-" + "b" * 32)
        foreign.mkdir()
        evidence.props["artifact_directory"].set("value", str(foreign))
    elif issue.startswith("receipt-"):
        path = evidence.directory / "receipt.json"
        record = json.loads(path.read_text())
        record["status" if issue == "receipt-unknown" else "schema_revision"] = "unknown"
        path.write_text(json.dumps(record))
    else:
        monkeypatch.setattr(runner, "revalidate", lambda path: {**identity(), "oid": 16386})
    with pytest.raises((runner.support.Rejected, ValueError, KeyError)):
        accept(evidence, old)


def test_source_inventory_adds_four_powershell_originals_and_requires_both_parent_files(
    tmp_path, monkeypatch
):
    base = {
        "scripts/accept_auth_local_runtime_pg.py": "a" * 64,
        "scripts/test_accept_auth_local_runtime_pg.py": "b" * 64,
    }
    monkeypatch.setattr(runner, "ROOT", tmp_path)
    monkeypatch.setattr(runner.shared, "source_manifest", lambda: dict(base))
    (tmp_path / "scripts").mkdir()
    paths = [
        "scripts/start-backend.ps1",
        "scripts/stop-backend.ps1",
        "scripts/backend-local-control.ps1",
        "scripts/backend-runtime-check.ps1",
    ]
    for path in paths:
        (tmp_path / path).write_bytes(b"# synthetic exact source\n")
    result = runner.source_manifest()
    assert set(result) == set(base) | set(paths)
    assert all(
        result[path] == hashlib.sha256((tmp_path / path).read_bytes()).hexdigest() for path in paths
    )
    base.pop("scripts/test_accept_auth_local_runtime_pg.py")
    with pytest.raises(runner.support.Rejected):
        runner.source_manifest()
