"""Closed ready-profile runner tests; no actual processes, ports or databases."""

import json
from contextlib import nullcontext
from types import SimpleNamespace
from xml.etree import ElementTree

import accept_fund_cash_recovery_pg as runner
import pytest

CASE = "test_ready_cash_worker_restart_and_current_tcp_to_four_width_page"
TARGET = "backend/tests/test_fund_cash_chain_live_pg.py::" + CASE


@pytest.fixture
def evidence(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "ARTIFACTS", tmp_path)
    directory = tmp_path / ("fund-cash-chain-live-20261024T002000Z-" + "a" * 32)
    directory.mkdir()
    resource = {
        "database": "laicai_test_process_" + "b" * 32,
        "oid": 16384,
        "schema_revision": runner.SCHEMA,
        "table_count": 69,
        "protection_count": 106,
        "sequence_count": 13,
    }
    receipt = {
        "status": "passed",
        "acceptance_profile": "cash-yield-ready",
        "cash_yield_status": "ready",
        "original_extra_evidence": {"preserved": True},
    }
    runner.write(directory / "resource.json", resource)
    runner.write(directory / "cleanup.json", {**resource, "owned_database_cleanup_confirmed": True})
    runner.write(directory / "receipt.json", receipt)
    report = ElementTree.Element("testsuites")
    suite = ElementTree.SubElement(
        report, "testsuite", tests="1", errors="0", failures="0", skipped="0"
    )
    case = ElementTree.SubElement(
        suite, "testcase", name=CASE, classname="tests.test_fund_cash_chain_live_pg"
    )
    properties = ElementTree.SubElement(case, "properties")
    ElementTree.SubElement(properties, "property", name="artifact_directory", value=str(directory))
    path = tmp_path / "junit.xml"
    ElementTree.ElementTree(report).write(path)
    return SimpleNamespace(
        path=path,
        report=report,
        suite=suite,
        case=case,
        directory=directory,
        resource=resource,
        receipt=receipt,
    )


def test_ready_profile_dispatch_is_explicit_and_selects_only_its_option(monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(runner, "run", lambda **kwargs: calls.append(kwargs) or 0)
    assert runner.main(["--run", "--cash-yield-ready"]) == 0
    assert calls == [{"cash_yield_ready": True}]
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize(
    "arguments",
    [
        ["--cash-yield-ready"],
        ["--run", "--cash-yield-ready", "--natural"],
        ["--run", "--cash-yield-ready", "--process"],
        ["--run", "--natural", "--cash-yield-ready"],
    ],
)
def test_ready_profile_requires_run_and_cannot_combine_profiles(monkeypatch, arguments):
    monkeypatch.setattr(runner, "run", lambda **kwargs: pytest.fail("must not allocate"))
    assert runner.main(arguments) == 2


def test_ready_terminal_requires_its_exact_new_case_and_ready_receipt(evidence):
    assert runner.verify_cases(evidence.path, set(), cash_yield_ready=True) == [
        {"directory": str(evidence.directory), **evidence.resource}
    ]
    for options in ({}, {"process": True}, {"natural": True}):
        with pytest.raises(runner.Rejected):
            runner.verify_cases(evidence.path, set(), **options)


@pytest.mark.parametrize(
    "mutation",
    [
        {"status": "failed"},
        {"status": True},
        {"acceptance_profile": "transactions-asgi"},
        {"cash_yield_status": "unknown"},
        {"cash_yield_status": None},
    ],
)
def test_terminal_xml_alone_cannot_upgrade_a_nonready_receipt(evidence, mutation):
    (evidence.directory / "receipt.json").write_text(
        json.dumps({**evidence.receipt, **mutation}), encoding="utf-8"
    )
    with pytest.raises(runner.Rejected):
        runner.verify_cases(evidence.path, set(), cash_yield_ready=True)


@pytest.mark.parametrize("kind", ["failure", "error", "skipped"])
def test_ready_receipt_cannot_override_terminal_nonpass(evidence, kind):
    ElementTree.SubElement(evidence.case, kind)
    ElementTree.ElementTree(evidence.report).write(evidence.path)
    with pytest.raises(runner.Rejected):
        runner.verify_cases(evidence.path, set(), cash_yield_ready=True)


@pytest.mark.parametrize("field", ["tests", "errors", "failures", "skipped"])
def test_ready_xml_counters_must_agree_with_exactly_one_pass(evidence, field):
    evidence.suite.set(field, "2" if field == "tests" else "1")
    ElementTree.ElementTree(evidence.report).write(evidence.path)
    with pytest.raises(runner.Rejected):
        runner.verify_cases(evidence.path, set(), cash_yield_ready=True)


@pytest.mark.parametrize(
    "mutation", ["missing-case", "duplicate-case", "missing-receipt", "reused"]
)
def test_ready_proof_requires_one_fresh_case_and_a_real_receipt(evidence, mutation):
    previous = set()
    if mutation == "missing-case":
        evidence.suite.remove(evidence.case)
    elif mutation == "duplicate-case":
        ElementTree.SubElement(evidence.suite, "testcase", name=CASE)
    elif mutation == "missing-receipt":
        (evidence.directory / "receipt.json").unlink()
    else:
        previous.add(evidence.directory.name)
    ElementTree.ElementTree(evidence.report).write(evidence.path)
    with pytest.raises(runner.Rejected):
        runner.verify_cases(evidence.path, previous, cash_yield_ready=True)


@pytest.mark.parametrize(
    "name",
    [
        "fund-cash-recovery-process-" + "c" * 32,
        "fund-cash-chain-live-" + "c" * 32,
        "fund-cash-chain-live-20261024T002000Z-" + "C" * 32,
    ],
)
def test_ready_profile_does_not_accept_another_artifact_namespace(evidence, tmp_path, name):
    replacement = tmp_path / name
    replacement.mkdir()
    for file in ("resource.json", "cleanup.json", "receipt.json"):
        (replacement / file).write_bytes((evidence.directory / file).read_bytes())
    evidence.case.find("properties/property").set("value", str(replacement))
    ElementTree.ElementTree(evidence.report).write(evidence.path)
    with pytest.raises(runner.Rejected):
        runner.verify_cases(evidence.path, set(), cash_yield_ready=True)


@pytest.mark.parametrize(
    "field,value",
    [
        ("name", "test_normal_cash_worker_restart_and_current_tcp_to_four_width_page"),
        ("classname", "tests.test_fund_cash_recovery_due_pg"),
    ],
)
def test_ready_case_cannot_borrow_another_module_or_unknown_capable_case(evidence, field, value):
    evidence.case.set(field, value)
    ElementTree.ElementTree(evidence.report).write(evidence.path)
    with pytest.raises(runner.Rejected):
        runner.verify_cases(evidence.path, set(), cash_yield_ready=True)


@pytest.mark.parametrize("value", [None, 0, 1, "ready", [], {}])
def test_invalid_ready_profile_rejects_before_resource_access(monkeypatch, value):
    monkeypatch.setattr(runner, "port_free", lambda: pytest.fail("must not access resources"))
    with pytest.raises(runner.Rejected):
        runner.run(cash_yield_ready=value)


@pytest.mark.parametrize("options", [{"natural": True}, {"process": True}])
def test_direct_ready_profile_cannot_combine_options(monkeypatch, options):
    monkeypatch.setattr(runner, "port_free", lambda: pytest.fail("must not access resources"))
    with pytest.raises(runner.Rejected):
        runner.run(cash_yield_ready=True, **options)


@pytest.fixture
def fake_runner(tmp_path, monkeypatch):
    monkeypatch.setattr(runner.os, "environ", dict(runner.os.environ))
    binary, artifacts = tmp_path / "bin", tmp_path / "artifacts"
    binary.mkdir()
    artifacts.mkdir()
    for name in ("initdb.exe", "postgres.exe", "pg_ctl.exe", "python.exe"):
        (binary / name).touch()
    monkeypatch.setattr(runner, "BIN", binary)
    monkeypatch.setattr(runner, "PYTHON", binary / "python.exe")
    monkeypatch.setattr(runner, "ARTIFACTS", artifacts)
    monkeypatch.setattr(runner, "port_free", lambda: None)
    monkeypatch.setattr(runner, "connect", lambda password: nullcontext(object()))
    monkeypatch.setattr(runner, "identity", lambda *args: {})
    monkeypatch.setattr(runner, "ready", lambda *args: {})
    monkeypatch.setattr(runner, "natural_target", lambda *args: pytest.fail("no natural clock"))
    monkeypatch.setattr(
        runner, "catalog", lambda connection: [["postgres", 5], ["template0", 4], ["template1", 1]]
    )
    monkeypatch.setattr(runner, "absent", lambda *args: None)
    monkeypatch.setattr(
        runner,
        "verify_cases",
        lambda *args, **kwargs: [{"database": "laicai_test_process_" + "b" * 32, "oid": 16384}],
    )
    calls, waits = [], []
    state = SimpleNamespace(test_exit=0, test_timeout=False)

    class Child:
        def __init__(self, command):
            self.pid, self.command, self.code = 100 + len(calls), command, None

        def poll(self):
            return self.code

        def wait(self, timeout):
            waits.append((self.command, timeout))
            if self.command[0].endswith("initdb.exe"):
                runner.Path(self.command[self.command.index("-D") + 1]).mkdir()
            if "pytest" in self.command:
                if state.test_timeout:
                    raise TimeoutError("PRIVATE_DSN")
                self.code = state.test_exit
            else:
                self.code = 0
            return self.code

    def spawn(command, environment):
        calls.append((command, environment.copy()))
        return Child(command)

    monkeypatch.setattr(runner, "spawn", spawn)
    return SimpleNamespace(calls=calls, waits=waits, state=state, artifacts=artifacts)


def test_ready_fake_lifecycle_has_exact_environment_target_scope_and_finite_budget(fake_runner):
    assert runner.run(cash_yield_ready=True) == 0
    command, environment = fake_runner.calls[2]
    assert command[1:4] == ["-m", "pytest", TARGET]
    assert {
        key: environment[key]
        for key in (
            "LAICAI_FUND_CASH_CHAIN_LIVE",
            "LAICAI_E2E_DATABASE_ISOLATED",
            "LAICAI_FUND_CASH_CHAIN_REQUIRE_READY",
        )
    } == {
        "LAICAI_FUND_CASH_CHAIN_LIVE": "1",
        "LAICAI_E2E_DATABASE_ISOLATED": "1",
        "LAICAI_FUND_CASH_CHAIN_REQUIRE_READY": "1",
    }
    admin = environment["LAICAI_FUND_CASH_CHAIN_TEST_ADMIN_URL"]
    assert admin.startswith("postgresql+psycopg://laicai:")
    assert admin.endswith("@127.0.0.1:15432/laicai_test_fund_cash_chain_admin")
    assert not any("RECOVERY" in key for key in environment)
    assert "LAICAI_FUND_CASH_SOURCE_TEST_ADMIN_URL" not in environment
    assert all(value == "0" for key, value in environment.items() if key.endswith("_ENABLED"))
    assert next(timeout for cmd, timeout in fake_runner.waits if "pytest" in cmd) == 300
    receipt = runner.read(next(fake_runner.artifacts.iterdir()) / "receipt.json")
    assert receipt["status"] == "passed" and receipt["profile"] == "cash-yield-ready"
    assert receipt["planned_execution_scope"] == {
        "tcp_api": True,
        "in_process_asgi": False,
        "normal_finite_workers": True,
        "test_fixture_parent_and_guard_child": False,
        "actual_recovery_cli": False,
        "source_network_collection": True,
    }
    assert fake_runner.calls[-1][0][-6:] == ["-m", "smart", "-w", "-t", "10", "stop"]


def test_unknown_test_exit_never_stops_or_retries_owned_cluster(fake_runner, capsys):
    fake_runner.state.test_timeout = True
    assert runner.run(cash_yield_ready=True) == 3
    assert len(fake_runner.calls) == 3
    receipt = runner.read(next(fake_runner.artifacts.iterdir()) / "receipt.json")
    assert receipt["status"] == "unknown" and receipt["cluster_stopped"] is False
    assert receipt["cleanup_confirmed"] is False
    assert "PRIVATE" not in capsys.readouterr().out


def test_nonzero_test_exit_cannot_become_success_after_confirmed_stop(fake_runner):
    fake_runner.state.test_exit = 1
    assert runner.run(cash_yield_ready=True) == 3
    receipt = runner.read(next(fake_runner.artifacts.iterdir()) / "receipt.json")
    assert receipt["status"] == "unknown" and receipt["cluster_stopped"] is True


def test_retained_database_never_authorizes_cluster_stop(fake_runner, monkeypatch):
    fake_runner.state.test_exit = 1
    baseline = [["postgres", 5], ["template0", 4], ["template1", 1]]
    monkeypatch.setattr(
        runner,
        "catalog",
        lambda connection: (
            baseline
            if len(fake_runner.calls) < 3
            else [
                *baseline,
                ["laicai_test_process_" + "b" * 32, 16384],
            ]
        ),
    )
    assert runner.run(cash_yield_ready=True) == 3
    assert len(fake_runner.calls) == 3
    receipt = runner.read(next(fake_runner.artifacts.iterdir()) / "receipt.json")
    assert receipt["cluster_stopped"] is False and receipt["cleanup_confirmed"] is False
