"""Parent protocol/resource tests with fake PG/process boundaries only."""

import json
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from xml.etree import ElementTree

import accept_backup_schedule_pg as runner
import pytest


def identity(target=False):
    return {
        "database": ("laicai_test_restore_" if target else "laicai_test_process_") + "1" * 32,
        "oid": 16385 if target else 16384,
        "owner": "laicai",
        "owner_oid": 10,
        "marker": ("laicai-local-backup-restore:" if target else "laicai-process-smoke-owner:")
        + "2" * 32,
        "system_identifier": "12345678901234567890",
    }


@pytest.mark.parametrize(
    "args,code",
    [
        ([], 0),
        (["--help"], 0),
        (["-h"], 0),
        (["--run", "--run"], 2),
        (["--with-browser"], 2),
        (["--run", "--port", "8054"], 2),
        (["--help", "--run"], 2),
        (["--run", "PRIVATE_ARGUMENT"], 2),
    ],
)
def test_default_help_and_invalid_arguments_never_probe_spawn_or_connect(
    monkeypatch, capsys, args, code
):
    def forbidden(*a, **k):
        pytest.fail("default or invalid entry allocated a resource")

    for obj, key in (
        (runner, "run"),
        (runner, "source_manifest"),
        (runner, "api_port_free"),
        (runner.previous, "port_free"),
        (runner.support, "spawn"),
        (runner.support, "connect"),
        (runner.private, "_private_container"),
    ):
        monkeypatch.setattr(obj, key, forbidden)
    assert runner.main(args) == code
    output = capsys.readouterr()
    assert output.err == "" and "PRIVATE_ARGUMENT" not in output.out


@pytest.mark.parametrize("args,browser", [(["--run"], False), (["--run", "--with-browser"], True)])
@pytest.mark.parametrize(
    "status,exit_code", [("passed", 0), ("backend_verified", 0), ("unknown", 3)]
)
def test_cli_modes_preserve_original_terminal_scope(
    monkeypatch, capsys, args, browser, status, exit_code
):
    calls = []
    monkeypatch.setattr(runner, "run", lambda **kw: calls.append(kw) or {"status": status})
    assert runner.main(args) == exit_code and calls == [{"with_browser": browser}]
    assert status.upper() in capsys.readouterr().out


@pytest.mark.parametrize(
    "error", [RuntimeError("PRIVATE_ERROR"), KeyboardInterrupt(), SystemExit(9)]
)
def test_cli_original_exception_is_closed_unknown(monkeypatch, capsys, error):
    def failed(**kwargs):
        raise error

    monkeypatch.setattr(runner, "run", failed)
    assert runner.main(["--run"]) == 3
    assert capsys.readouterr() == (runner.UNKNOWN + "\n", "")


@pytest.mark.parametrize("gap,accepted", [(330, False), (331, True), (600, True)])
def test_real_0300_window_does_not_shorten_or_shift_schedule(gap, accepted):
    boundary = datetime(2026, 10, 25, 19, tzinfo=UTC)
    current = boundary - timedelta(seconds=gap)
    if accepted:
        assert runner.admit_window(current) == boundary.isoformat()
    else:
        with pytest.raises(runner.support.Rejected):
            runner.admit_window(current)


@pytest.fixture
def evidence(tmp_path, monkeypatch):
    directory = tmp_path / ("backup-schedule-normal-" + "a" * 32)
    directory.mkdir()
    source, target = identity(), identity(True)
    receipt = {
        "contract": "local-backup-schedule-normal-process/v1",
        "status": "passed",
        "schema_revision": runner.SCHEMA,
        "identity": source,
        "target_identity": target,
        "api_port": 8054,
    }
    xml = ElementTree.Element("testsuites")
    suite = ElementTree.SubElement(
        xml, "testsuite", tests="1", errors="0", failures="0", skipped="0"
    )
    case = ElementTree.SubElement(suite, "testcase", name=runner.CASE, classname=runner.MODULE)
    props = ElementTree.SubElement(case, "properties")
    mapping = {
        **dict.fromkeys(runner.CLAIMS | {runner.BROWSER_CLAIM}, "True"),
        "artifact_directory": str(directory),
        "owned_test_identity": json.dumps(source),
        "restored_test_identity": json.dumps(target),
        "owned_database_cleanup_confirmed": "True",
        "restored_database_cleanup_confirmed": "True",
    }
    for name, value in mapping.items():
        ElementTree.SubElement(props, "property", name=name, value=value)
    monkeypatch.setattr(runner, "ARTIFACTS", tmp_path)
    monkeypatch.setattr(
        runner,
        "revalidate",
        lambda path: {"source": source, "target": target, "browser_verified": True},
    )

    def publish():
        (directory / "receipt.json").write_text(json.dumps(receipt), encoding="utf-8")
        path = tmp_path / "junit.xml"
        path.write_bytes(ElementTree.tostring(xml))
        return path

    return SimpleNamespace(
        directory=directory,
        receipt=receipt,
        source=source,
        target=target,
        xml=xml,
        suite=suite,
        case=case,
        props=props,
        publish=publish,
    )


def test_closed_full_junit_binds_two_distinct_actual_resource_identities(evidence):
    e = evidence
    result = runner.resources_from_xml(e.publish(), set(), with_browser=True)
    assert result["resources"] == [e.source, e.target]


@pytest.mark.parametrize(
    "fault",
    [
        "skip",
        "failure",
        "old-case",
        "duplicate-property",
        "old-path",
        "foreign-target-owner",
        "target-is-source",
        "target-cleanup-false",
        "missing-ui",
        "wrong-api",
    ],
)
def test_xml_claim_substitution_or_incomplete_cleanup_rejects(evidence, fault):
    e = evidence

    def prop(name):
        return next(p for p in e.props if p.get("name") == name)

    if fault == "skip":
        ElementTree.SubElement(e.case, "skipped")
    elif fault == "failure":
        ElementTree.SubElement(e.case, "failure")
    elif fault == "old-case":
        e.case.set("name", "old_backup_pass")
    elif fault == "duplicate-property":
        ElementTree.SubElement(
            e.props, "property", name="artifact_directory", value=str(e.directory)
        )
    elif fault == "foreign-target-owner":
        changed = {**e.target, "owner_oid": 99}
        prop("restored_test_identity").set("value", json.dumps(changed))
    elif fault == "target-is-source":
        prop("restored_test_identity").set("value", json.dumps(e.source))
    elif fault == "target-cleanup-false":
        prop("restored_database_cleanup_confirmed").set("value", "False")
    elif fault == "missing-ui":
        e.props.remove(prop(runner.BROWSER_CLAIM))
    elif fault == "wrong-api":
        e.receipt["api_port"] = 8000
    with pytest.raises((runner.support.Rejected, AssertionError, ValueError)):
        runner.resources_from_xml(
            e.publish(), {e.directory.name} if fault == "old-path" else set(), with_browser=True
        )


def test_revalidator_failure_is_not_replaced_by_junit_success(evidence, monkeypatch):
    def failed(_path):
        raise RuntimeError("synthetic saved-proof failure")

    monkeypatch.setattr(runner, "revalidate", failed)
    with pytest.raises(RuntimeError):
        runner.resources_from_xml(evidence.publish(), set(), with_browser=True)


@pytest.fixture
def cluster(tmp_path, monkeypatch):
    state = SimpleNamespace(
        failure=None, commands=[], environments=[], catalog=[["postgres", 5]], stopped=False
    )
    artifacts, binaries = tmp_path / "artifacts", tmp_path / "bin"
    artifacts.mkdir()
    binaries.mkdir()
    for name in ("initdb.exe", "postgres.exe", "pg_ctl.exe", "python.exe"):
        (binaries / name).write_bytes(b"explicit-fake-executable-not-run")
    monkeypatch.setattr(runner, "ARTIFACTS", artifacts)
    monkeypatch.setattr(runner, "BIN", binaries)
    monkeypatch.setattr(runner, "PYTHON", binaries / "python.exe")
    monkeypatch.setattr(runner, "admit_window", lambda: "2026-10-26T19:00:00+00:00")
    monkeypatch.setattr(runner.previous, "port_free", lambda: None)
    monkeypatch.setattr(runner, "api_port_free", lambda: None)
    monkeypatch.setattr(
        runner.private, "_private_container", lambda p: (p.mkdir(), (p / "data").mkdir())
    )
    monkeypatch.setattr(runner.support, "environment", lambda: {})
    monkeypatch.setattr(runner.support, "connect", lambda credential: nullcontext(object()))
    monkeypatch.setattr(
        runner.support,
        "identity",
        lambda *a: {"postmaster_pid": 200, "server_version_num": "170011"},
    )
    monkeypatch.setattr(runner.support, "catalog", lambda *a: state.catalog)
    monkeypatch.setattr(runner.previous, "_cluster_membership", lambda *a: None)
    monkeypatch.setattr(runner.support, "absent", lambda *a: None)
    monkeypatch.setattr(runner.support, "stamp", lambda: "2026-10-25T01:00:00+00:00")
    monkeypatch.setattr(
        runner.support, "write", lambda p, v: p.write_text(json.dumps(v), encoding="utf-8")
    )
    counter = [0]

    def manifest():
        counter[0] += 1
        return {"fake.py": "changed" if state.failure == "source" and counter[0] > 1 else "initial"}

    monkeypatch.setattr(runner, "source_manifest", manifest)
    monkeypatch.setattr(
        runner,
        "resources_from_xml",
        lambda *a, **k: {"resources": [identity(), identity(True)], "live": {}},
    )
    for key in list(runner.os.environ):
        if key.upper().startswith("PG"):
            monkeypatch.delenv(key)

    class Process:
        def __init__(self, kind):
            self.kind, self.pid = kind, 200 + len(state.commands)

        def poll(self):
            return 0 if self.kind != "postgres.exe" or state.stopped else None

        def wait(self, timeout):
            if self.kind == "pg_ctl.exe":
                state.stopped = True
                return 1 if state.failure == "stop" else 0
            if self.kind == "python.exe" and state.failure == "pytest":
                return 1
            return 0

    def spawn(arguments, env):
        state.commands.append(arguments)
        state.environments.append(dict(env))
        return Process(runner.Path(arguments[0]).name)

    monkeypatch.setattr(runner.support, "spawn", spawn)
    state.artifacts = artifacts
    return state


@pytest.mark.parametrize("fault", ["pytest", "source", "stop"])
def test_unknown_parent_preserves_data_and_credential_without_forcing_stop(cluster, fault):
    cluster.failure = fault
    record = runner.run(with_browser=True)
    assert record["status"] == "unknown" and record["cleanup_confirmed"] is False
    directory = runner.Path(record["directory"])
    assert (directory / "data").is_dir() and (directory / "initdb-password.tmp").is_file()
    assert not any(
        "kill" in str(arg).lower() or "-m immediate" in str(arg)
        for args in cluster.commands
        for arg in args
    )
    if fault != "stop":
        assert not any(runner.Path(args[0]).name == "pg_ctl.exe" for args in cluster.commands)


def test_parent_success_uses_utc_pg_and_original_child_environment_then_deletes_only_password(
    cluster,
):
    record = runner.run(with_browser=True)
    assert record["status"] == "passed" and record["cleanup_confirmed"] is True
    assert (
        record["data_preserved"] is True
        and not (runner.Path(record["directory"]) / "initdb-password.tmp").exists()
    )
    pg = next(args for args in cluster.commands if runner.Path(args[0]).name == "postgres.exe")
    assert "timezone=UTC" in pg
    env = next(
        env
        for args, env in zip(cluster.commands, cluster.environments, strict=True)
        if runner.Path(args[0]).name == "python.exe"
    )
    assert (
        env["LAICAI_BACKUP_SCHEDULE_LIVE_ACCEPTANCE"]
        == env["LAICAI_BACKUP_SCHEDULE_BROWSER_ACCEPTANCE"]
        == "1"
    )
    assert record["scope"]["test_seconds"] == 220 and record["scope"]["total_seconds"] == 300
