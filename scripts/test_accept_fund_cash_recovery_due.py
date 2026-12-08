"""Natural-window admission checks; no ports, processes, databases or sources."""

import json
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta, timezone
from xml.etree import ElementTree

import accept_fund_cash_recovery_pg as runner
import pytest

TARGET = datetime(2026, 10, 23, 16, 5, tzinfo=UTC)


@pytest.mark.parametrize("seconds", [90, 90.000001, 100, 119.999999, 120])
def test_natural_window_is_the_original_upcoming_daily_boundary(seconds):
    assert runner.natural_target(TARGET - timedelta(seconds=seconds)) == TARGET


@pytest.mark.parametrize("seconds", [89.999999, 0, -1, 120.000001, 3600, 86400])
def test_too_early_or_late_is_not_a_pass_or_an_accelerated_schedule(seconds):
    with pytest.raises(runner.WindowRejected):
        runner.natural_target(TARGET - timedelta(seconds=seconds))


@pytest.mark.parametrize(
    "value",
    [
        None,
        True,
        TARGET.isoformat(),
        TARGET.replace(tzinfo=None),
        TARGET.astimezone(timezone(timedelta(hours=8))),
    ],
)
def test_window_requires_an_actual_utc_datetime(value):
    with pytest.raises(runner.WindowRejected):
        runner.natural_target(value)


def test_natural_profile_is_explicit_and_not_the_held_profile(monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(runner, "run", lambda **kwargs: calls.append(kwargs) or 0)
    assert runner.main(["--run", "--natural"]) == 0
    assert calls == [{"natural": True}]
    assert capsys.readouterr().out == ""
    assert runner.main(["--run", "--natural", "--process"]) == 2
    assert len(calls) == 1


def test_outside_window_is_rejected_before_port_or_directory_access(monkeypatch, capsys):
    monkeypatch.setattr(runner, "port_free", lambda: pytest.fail("resource accessed"))
    monkeypatch.setattr(
        runner, "natural_target", lambda value: (_ for _ in ()).throw(runner.WindowRejected())
    )
    assert runner.main(["--run", "--natural"]) == 2
    assert json.loads(capsys.readouterr().out) == {
        "status": "outside_window",
        "reason_code": "FUND_CASH_RECOVERY_NATURAL_WINDOW_REQUIRED",
    }


@pytest.mark.parametrize("value", [None, 0, 1, "natural", [], {}])
def test_invalid_natural_profile_never_reaches_allocation(monkeypatch, value):
    monkeypatch.setattr(runner, "port_free", lambda: pytest.fail("resource accessed"))
    with pytest.raises(runner.Rejected):
        runner.run(natural=value)


def test_profiles_cannot_be_combined_even_with_direct_function_call(monkeypatch):
    monkeypatch.setattr(runner, "port_free", lambda: pytest.fail("resource accessed"))
    with pytest.raises(runner.Rejected):
        runner.run(process=True, natural=True)


def test_natural_xml_requires_its_own_exact_test_and_new_owned_resource(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "ARTIFACTS", tmp_path)
    directory = tmp_path / ("fund-cash-recovery-process-" + "a" * 32)
    directory.mkdir()
    resource = {
        "database": "laicai_test_process_" + "b" * 32,
        "oid": 16384,
        "schema_revision": runner.SCHEMA,
        "table_count": 69,
        "protection_count": 106,
        "sequence_count": 13,
    }
    runner.write(directory / "resource.json", resource)
    runner.write(directory / "cleanup.json", {**resource, "owned_database_cleanup_confirmed": True})
    report = ElementTree.Element("testsuite")
    case = ElementTree.SubElement(report, "testcase", name=next(iter(runner.NATURAL_CASES)))
    properties = ElementTree.SubElement(case, "properties")
    ElementTree.SubElement(properties, "property", name="artifact_directory", value=str(directory))
    path = tmp_path / "junit.xml"
    ElementTree.ElementTree(report).write(path)
    assert runner.verify_cases(path, set(), natural=True) == [
        {"directory": str(directory), **resource}
    ]
    for options in ({}, {"process": True}):
        with pytest.raises(runner.Rejected):
            runner.verify_cases(path, set(), **options)
    with pytest.raises(runner.Rejected):
        runner.verify_cases(path, {directory.name}, natural=True)
    case.set("name", next(iter(runner.PROCESS_CASES)))
    ElementTree.ElementTree(report).write(path)
    with pytest.raises(runner.Rejected):
        runner.verify_cases(path, set(), natural=True)


@pytest.mark.parametrize(
    "profile", ["transactions-asgi", "cli-worker-hold", "natural-worker-consume"]
)
def test_complete_fake_runner_keeps_target_datetime_and_original_profile_deadlines(
    tmp_path, monkeypatch, profile
):
    # Closed fake handles only; this executes resource-control branches without
    # starting initdb/PostgreSQL/pytest, binding a port or making SQL calls.
    # run intentionally strips PG* in its own standalone process. Isolate the
    # fake in-process invocation so it cannot mutate the pytest caller's env.
    monkeypatch.setattr(runner.os, "environ", dict(runner.os.environ))
    binary = tmp_path / "bin"
    binary.mkdir()
    for name in ("initdb.exe", "postgres.exe", "pg_ctl.exe", "python.exe"):
        (binary / name).touch()
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    monkeypatch.setattr(runner, "BIN", binary)
    monkeypatch.setattr(runner, "PYTHON", binary / "python.exe")
    monkeypatch.setattr(runner, "ARTIFACTS", artifacts)
    monkeypatch.setattr(runner, "natural_target", lambda now: TARGET)
    monkeypatch.setattr(runner, "port_free", lambda: None)
    monkeypatch.setattr(runner, "connect", lambda password: nullcontext(object()))
    monkeypatch.setattr(runner, "identity", lambda *args: {})
    monkeypatch.setattr(runner, "ready", lambda *args: {})
    monkeypatch.setattr(
        runner, "catalog", lambda connection: [["postgres", 5], ["template0", 4], ["template1", 1]]
    )
    monkeypatch.setattr(runner, "absent", lambda *args: None)
    resource = {"database": "laicai_test_process_" + "a" * 32, "oid": 16384}
    monkeypatch.setattr(runner, "verify_cases", lambda *args, **kwargs: [resource])
    calls, waits = [], []

    class Child:
        def __init__(self, command):
            self.pid = 100 + len(calls)
            self.command, self.code = command, None

        def poll(self):
            return self.code

        def wait(self, timeout):
            waits.append((self.command[0], timeout))
            if self.command[0].endswith("initdb.exe"):
                runner.Path(self.command[self.command.index("-D") + 1]).mkdir()
            self.code = 0
            return 0

    def spawn(command, environment):
        calls.append((command, environment.copy()))
        return Child(command)

    monkeypatch.setattr(runner, "spawn", spawn)
    options = (
        {"process": True}
        if profile == "cli-worker-hold"
        else {"natural": True}
        if profile == "natural-worker-consume"
        else {}
    )
    assert runner.run(**options) == 0
    command, environment = calls[2]
    assert command[:3] == [str(binary / "python.exe"), "-m", "pytest"]
    assert next(value for name, value in waits if name.endswith("python.exe")) == (
        300 if options.get("natural") else 120
    )
    if options.get("natural"):
        assert environment["LAICAI_FUND_CASH_RECOVERY_DUE_TARGET"] == TARGET.isoformat()
    else:
        assert "LAICAI_FUND_CASH_RECOVERY_DUE_TARGET" not in environment
    receipt = runner.read(next(artifacts.iterdir()) / "receipt.json")
    assert receipt["status"] == "passed" and receipt["profile"] == profile
    if options.get("natural"):
        assert receipt["natural_target_at"] == TARGET.isoformat()
