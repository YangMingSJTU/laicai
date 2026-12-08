"""Synthetic orchestration seams; these tests do not restore, spawn or probe."""

from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import SecretStr

from laicai.platform import restore_preview as service
from laicai.platform import restore_preview_contract as contract
from laicai.platform.runtime_identity import ExpectedIdentity, RuntimeIdentity


@pytest.fixture
def seams(tmp_path, monkeypatch):
    (tmp_path / ".local").mkdir()
    dist = tmp_path / "frontend/dist"
    dist.mkdir(parents=True)
    (dist / "index.html").write_text(
        '<html><head><meta name="laicai-restore-preview-client" '
        'content="restore-preview/v1"></head><body></body></html>',
        encoding="utf-8",
    )
    identity = {
        "database": "laicai_test_restore_" + "a" * 32,
        "oid": 16384,
        "owner": "laicai",
        "owner_oid": 10,
        "marker": "laicai-local-backup-restore:" + "a" * 32,
        "system_identifier": "7700496648866530768",
    }
    observed, saved, closed = [], {}, []
    expected = ExpectedIdentity(
        source_fingerprint="b" * 64,
        database_target_fingerprint="c" * 64,
        access_policy_fingerprint="d" * 64,
    )
    prepared = {
        "contract": service.control.PREPARED,
        "control_directory": str(tmp_path / "ticket"),
        "launch_id": "e" * 32,
        "launch_sha256": "f" * 64,
    }
    launcher_id = {
        "pid": 111,
        "created_at_ticks": 134058600000000000,
        "image": "synthetic-python.exe",
        "parent_pid": 110,
    }
    server_id = {
        "pid": 112,
        "created_at_ticks": 134058600000000001,
        "image": "synthetic-base-python.exe",
        "parent_pid": 111,
    }
    runtime = RuntimeIdentity(
        source_fingerprint=expected.source_fingerprint,
        database_target_fingerprint=expected.database_target_fingerprint,
        access_policy_fingerprint=expected.access_policy_fingerprint,
        api_instance_id="12345678-1234-1234-1234-123456789abc",
        started_at=datetime.now(UTC),
    )
    ready = prepared | {
        "contract": service.control.READY,
        "runtime": runtime.model_dump(mode="json"),
        "server": server_id,
        "launcher": launcher_id,
    }
    restored = {
        "status": "restored_verified",
        "services_started": False,
        "target_retained": True,
        "restore_id": "a" * 32,
        "backup_id": "9" * 32,
        "database": identity["database"],
        "database_oid": identity["oid"],
        "marker": identity["marker"],
    }

    class Native:
        def __init__(self, pid):
            self.identity = dict(launcher_id if pid == 111 else server_id)

        def __enter__(self):
            return self

        def __exit__(self, *_):
            closed.append(self.identity["pid"])

        def exit_code(self):
            return 259

    class Child:
        pid = 111

        def poll(self):
            return None

    def identities(url, *, database):
        observed.append(("identity", database))
        return identity | ({"database": "postgres", "oid": 5} if database == "postgres" else {})

    def command(directory, name, arguments, environment, *, timeout):
        observed.append((name, arguments, environment, timeout))
        assert "restore secret" not in " ".join(arguments)
        return prepared if name == "prepare" else ready

    def save(path, value):
        saved[path.name] = value

    monkeypatch.setattr(
        service.control,
        "_listeners",
        lambda _: set() if not saved.get("launch-observation.json") else {112},
    )
    monkeypatch.setattr(service.control, "NativeProcess", Native)
    monkeypatch.setattr(service.control, "_launch", lambda _: (tmp_path / "ticket", {}, "f" * 64))
    monkeypatch.setattr(service.control, "_ready", lambda *_: (ready, "f" * 64))
    monkeypatch.setattr(service, "_identity", identities)
    monkeypatch.setattr(service, "_command", command)
    monkeypatch.setattr(service, "_save", save)
    monkeypatch.setattr(service, "expected_identity", lambda _: expected)
    monkeypatch.setattr(
        service.subprocess, "Popen", lambda *a, **k: observed.append(("server", a, k)) or Child()
    )
    monkeypatch.setattr(
        service.tools,
        "describe_release",
        lambda _: {"backend_fingerprint": "1" * 64, "frontend_fingerprint": "2" * 64},
    )
    monkeypatch.setattr(
        service.backup,
        "inspect",
        lambda *a, **k: {"status": "archive_verified", "completed_at": "2026-10-25T01:00:00Z"},
    )
    monkeypatch.setattr(
        service.backup, "restore", lambda *a, **k: observed.append(("restore",)) or restored
    )
    monkeypatch.setattr(service.files, "_mkdir", lambda path: path.mkdir())
    monkeypatch.setattr(service.files, "_inspect", lambda *_a, **_k: (1, 2))
    monkeypatch.setattr(service, "source_fingerprint", lambda: "b" * 64)
    monkeypatch.setattr(
        contract, "load_descriptor", lambda _: contract.admit_descriptor(saved["descriptor.json"])
    )
    settings = SimpleNamespace(
        restore_preview_descriptor=None, auth_enabled=False, auth_password_hash=None
    )
    options = SimpleNamespace(
        enabled=True,
        restore_admin_url=SecretStr(
            "postgresql+psycopg://laicai:restore secret@127.0.0.1:15432/postgres"
        ),
    )
    return SimpleNamespace(
        root=tmp_path,
        settings=settings,
        options=options,
        identity=identity,
        observed=observed,
        saved=saved,
        closed=closed,
        ready=ready,
    )


def test_restore_precedes_normal_prepare_and_only_new_target_enters_child_environment(seams):
    value = service.start(
        seams.options, backup_id="9" * 32, port=28059, workspace=seams.root, settings=seams.settings
    )
    assert value["status"] == "preview_ready" and value["target_retained"] is True
    assert value["worker_started"] is False
    events = [row[0] for row in seams.observed]
    assert events == [
        "identity",
        "restore",
        "identity",
        "prepare",
        "server",
        "probe-first",
        "probe-second",
    ]
    command = next(row for row in seams.observed if row[0] == "prepare")
    assert seams.identity["database"] in command[2]["LAICAI_DATABASE_URL"]
    assert all(command[2]["LAICAI_" + name.upper()] == "false" for name in service.GATES)
    assert "LAICAI_BACKUP_RESTORE_ADMIN_URL" not in command[2]
    assert seams.saved["descriptor.json"]["identity"] == seams.identity
    assert sorted(seams.closed) == [111, 112]
    assert "completion" not in value  # ready does not claim either running process exited.


def test_changed_restore_oid_prevents_prepare_or_server_spawn(seams, monkeypatch):
    original = service._identity

    def changed(url, *, database):
        result = original(url, database=database)
        return result | ({"oid": 20000} if database != "postgres" else {})

    monkeypatch.setattr(service, "_identity", changed)
    with pytest.raises(contract.PreviewRejected):
        service.start(
            seams.options,
            backup_id="9" * 32,
            port=28059,
            workspace=seams.root,
            settings=seams.settings,
        )
    assert "restore" in [row[0] for row in seams.observed]
    assert not any(row[0] in {"prepare", "server"} for row in seams.observed)


def test_probe_cannot_substitute_another_server_while_reusing_same_launcher(seams, monkeypatch):
    original = service._command

    def substituted(directory, name, arguments, environment, *, timeout):
        result = original(directory, name, arguments, environment, timeout=timeout)
        if name == "probe-first":
            return result | {"server": result["server"] | {"pid": 113}}
        return result

    monkeypatch.setattr(service, "_command", substituted)
    with pytest.raises(contract.PreviewRejected):
        service.start(
            seams.options,
            backup_id="9" * 32,
            port=28059,
            workspace=seams.root,
            settings=seams.settings,
        )
    assert "started.json" not in seams.saved
    assert sorted(seams.closed) == [111, 112]


def test_server_handle_open_failure_closes_launcher_and_never_falls_back_to_kill(
    seams, monkeypatch
):
    native = service.control.NativeProcess

    def fail_server(pid):
        if pid == 112:
            raise RuntimeError("synthetic native open failure")
        return native(pid)

    monkeypatch.setattr(service.control, "NativeProcess", fail_server)
    with pytest.raises(contract.PreviewRejected, match="RESTORE_PREVIEW_UNCONFIRMED"):
        service.start(
            seams.options,
            backup_id="9" * 32,
            port=28059,
            workspace=seams.root,
            settings=seams.settings,
        )
    assert seams.closed == [111]
    assert "started.json" not in seams.saved
    assert "descriptor.json" in seams.saved  # original target/control evidence is retained.


def test_stop_uses_original_ticket_without_current_settings_or_source(seams, monkeypatch):
    descriptor = contract.admit_descriptor(
        {
            "contract": "restore-preview-descriptor/v1",
            "preview_id": "3" * 32,
            "restore_id": "a" * 32,
            "backup_id": "9" * 32,
            "schema_revision": "0051_intraday_monitor",
            "created_at": "2026-10-25T10:00:00Z",
            "archive_completed_at": "2026-10-25T01:00:00Z",
            "origin": "http://127.0.0.1:28059",
            "identity": seams.identity,
            "source_fingerprint": "b" * 64,
            "backend_fingerprint": "1" * 64,
            "frontend_fingerprint": "2" * 64,
        }
    )
    path = seams.root / "descriptor.json"
    monkeypatch.setattr(service, "load_descriptor", lambda _: descriptor)
    started = {
        "preview_id": descriptor.preview_id,
        "descriptor": str(path),
        "control_directory": seams.ready["control_directory"],
        "api_instance_id": seams.ready["runtime"]["api_instance_id"],
    }
    monkeypatch.setattr(
        service.control,
        "_read",
        lambda file: ((started if file.name == "started.json" else seams.ready), "a" * 64),
    )
    monkeypatch.setattr(service, "Settings", lambda **_: pytest.fail("current config read"))
    monkeypatch.setattr(service, "expected_identity", lambda _: pytest.fail("current source read"))
    completion = {"server_exit_code": 0, "launcher_exit_code": 0}
    calls = []
    monkeypatch.setattr(service.control, "stop", lambda **kw: calls.append(kw) or completion)
    assert service.stop(descriptor_path=path)["completion"] == completion
    assert calls == [{"directory": Path(seams.ready["control_directory"]), "timeout": 30}]


def test_control_child_timeout_preserves_unknown_without_kill(monkeypatch, tmp_path):
    import subprocess

    saved = []

    class Child:
        pid = 123

        def wait(self, *, timeout):
            assert timeout == 5
            raise subprocess.TimeoutExpired("synthetic", timeout)

        def kill(self):
            pytest.fail("kill must not be used")

        def terminate(self):
            pytest.fail("terminate must not be used")

    monkeypatch.setattr(service.subprocess, "Popen", lambda *_a, **_k: Child())
    monkeypatch.setattr(service, "_save", lambda _path, value: saved.append(value.copy()))
    with pytest.raises(contract.PreviewRejected):
        service._command(tmp_path, "unknown", ["synthetic.exe"], {}, timeout=5)
    assert saved[0]["exit_code"] is None and saved[0]["exit_confirmed"] is False
    assert (tmp_path / "unknown.stdout").exists() and (tmp_path / "unknown.stderr").exists()


def test_preview_worker_is_rejected_before_control_engine_or_queue(monkeypatch):
    from laicai import worker

    monkeypatch.setattr(
        worker,
        "Settings",
        lambda: SimpleNamespace(restore_preview_descriptor=Path("descriptor.json")),
    )
    monkeypatch.setattr(
        worker, "create_database_engine", lambda *_: pytest.fail("engine must not open")
    )
    with pytest.raises(RuntimeError, match="RESTORE_PREVIEW_WORKER_FORBIDDEN"):
        worker._run(SimpleNamespace(control_directory="must-not-open"), None, None)
