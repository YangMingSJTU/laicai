"""Synthetic files and fake Popen only: no native tool, PostgreSQL or source IO."""

import hashlib
import io
import json
import os
import subprocess
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from pydantic import SecretStr

from laicai.platform import local_backup_tools as tools
from laicai.platform.config import Settings

PASSWORD = "synthetic-private-password"
ARCHIVE = b"PGDMPsynthetic archive, not a PostgreSQL backup"


@pytest.fixture(autouse=True)
def no_real_process(monkeypatch):
    monkeypatch.setattr(
        tools.subprocess if hasattr(tools, "subprocess") else subprocess,
        "Popen",
        Mock(side_effect=AssertionError("real process prohibited")),
    )
    monkeypatch.setattr(tools, "_QUARANTINE", None, raising=False)


@pytest.fixture
def files(tmp_path):
    binary = tmp_path / "bin"
    binary.mkdir()
    suffix = ".exe" if os.name == "nt" else ""
    for name in ("pg_dump", "pg_restore"):
        (binary / (name + suffix)).write_bytes(b"fake Popen only, not executable")
    archive = tmp_path / "archive.dump"
    return SimpleNamespace(binary=binary, archive=archive)


def settings(url=None):
    return Settings(
        database_url=SecretStr(
            url or (f"postgresql+psycopg://laicai:{PASSWORD}@127.0.0.1:15432/laicai_test_backup")
        )
    )


@pytest.fixture
def children(monkeypatch):
    calls, processes = [], []
    plan = {
        "output": b"safe diagnostic",
        "status": 0,
        "wait_error": None,
        "running": False,
        "dump_bytes": ARCHIVE,
        "version": "17.11",
    }

    class Child:
        def __init__(self, output):
            self.pid = 41000 + len(processes)

            class Stream(io.BytesIO):
                def close(self):
                    super().close()
                    if plan.get("close_error"):
                        raise RuntimeError(PASSWORD)

            self.stdout = Stream(output)
            self.terminated = False
            self.waits = []

        def poll(self):
            if plan.get("poll_error") is not None:
                error = plan.pop("poll_error")
                raise error
            return None if plan["running"] else plan["status"]

        def terminate(self):
            self.terminated = True
            plan["running"] = False

        def wait(self, timeout):
            assert 0 <= timeout <= 60
            self.waits.append(timeout)
            if plan["wait_error"]:
                raise plan["wait_error"]
            return plan["status"]

    def spawn(argv, **kwargs):
        calls.append((argv, kwargs))
        if "--version" in argv:
            name = "pg_restore" if "pg_restore" in argv[0] else "pg_dump"
            output = f"{name} (PostgreSQL) {plan['version']}\n".encode()
        else:
            output = plan["output"]
            for item in argv:
                if item.startswith("--file="):
                    Path(item.removeprefix("--file=")).write_bytes(plan["dump_bytes"])
        child = Child(output)
        processes.append(child)
        return child

    monkeypatch.setattr(subprocess, "Popen", spawn)
    return SimpleNamespace(calls=calls, processes=processes, plan=plan)


def test_verified_native_versions_match_server_major(files, children):
    assert tools.verify_toolchain(files.binary, server_version=170011) == {
        "pg_dump": "17.11",
        "pg_restore": "17.11",
    }
    assert len(children.calls) == 2


def test_dump_has_private_environment_and_no_secret_argv(files, children, monkeypatch):
    for key in ("PGHOST", "PGOPTIONS", "LAICAI_DATABASE_URL", "HTTPS_PROXY", "LD_PRELOAD"):
        monkeypatch.setenv(key, "synthetic-untrusted-inheritance")
    result = tools.dump_database(
        files.binary, settings(), files.archive, snapshot="00000003-0000001B-1"
    )
    argv, kwargs = children.calls[0]
    assert result.pid == children.processes[0].pid and result.exit_code == 0
    assert result.output_bytes == len(children.plan["output"])
    assert result.output_sha256 == hashlib.sha256(children.plan["output"]).hexdigest()
    assert PASSWORD not in repr(argv) and "postgresql" not in repr(argv)
    assert kwargs["env"]["PGPASSWORD"] == PASSWORD
    assert kwargs["env"]["PGHOST"] == "127.0.0.1"
    assert kwargs["env"]["PGDATABASE"] == "laicai_test_backup"
    assert not any(
        k.startswith("LAICAI_") or "PROXY" in k or k == "PGOPTIONS" for k in kwargs["env"]
    )
    assert "--snapshot=00000003-0000001B-1" in argv
    assert files.archive.read_bytes() == ARCHIVE


def test_inspection_lists_archive_without_any_connection_env(files, children):
    files.archive.write_bytes(ARCHIVE)
    tools.inspect_archive(files.binary, files.archive)
    argv, kwargs = children.calls[0]
    assert "--list" in argv and str(files.archive) in argv
    assert not any(key.startswith("PG") for key in kwargs["env"])


def test_restore_is_explicit_connection_single_transaction_not_script_or_clean(files, children):
    files.archive.write_bytes(ARCHIVE)
    tools.restore_database(files.binary, settings(), files.archive)
    argv = children.calls[0][0]
    assert "--dbname=laicai_test_backup" in argv
    assert {"--no-owner", "--single-transaction", "--exit-on-error"} <= set(argv)
    assert not {"--clean", "--create", "--disable-triggers"} & set(argv)


@pytest.mark.parametrize("server", [True, 17, 160011, 180000])
def test_invalid_server_major_does_not_spawn(files, children, server):
    with pytest.raises(tools.LocalBackupToolError):
        tools.verify_toolchain(files.binary, server_version=server)
    assert children.calls == []


@pytest.mark.parametrize(
    "url",
    [
        "postgresql+psycopg://laicai:secret@127.0.0.1/db",
        "postgresql+psycopg://laicai:secret@127.0.0.1:15432/db?host=other",
        "postgresql+psycopg://laicai@127.0.0.1:15432/db",
        "postgresql+psycopg://laicai:secret@127.0.0.1:15432/host=other",
    ],
)
def test_incomplete_or_override_connection_rejects_before_spawn(files, children, url):
    with pytest.raises(tools.LocalBackupToolError):
        tools.dump_database(files.binary, settings(url), files.archive)
    assert children.calls == [] and not files.archive.exists()


@pytest.mark.parametrize("version", ["16.11", "18.0", "17devel", "17.11 private", "17.11\nextra"])
def test_unreviewed_or_extra_version_banner_rejects(files, children, version):
    children.plan["version"] = version
    with pytest.raises(tools.LocalBackupToolError):
        tools.verify_toolchain(files.binary, server_version=170011)


def test_confirmed_nonzero_is_not_success_and_partial_dump_remains(files, children):
    children.plan["status"] = 1
    with pytest.raises(tools.LocalBackupToolError) as raised:
        tools.dump_database(files.binary, settings(), files.archive)
    assert raised.value.code == "LOCAL_BACKUP_TOOL_FAILED"
    assert raised.value.child_exit_confirmed is True
    assert raised.value.process is children.processes[0]
    assert files.archive.read_bytes() == ARCHIVE


@pytest.mark.parametrize("snapshot", [True, "", "-other", "00000003-0000001B-0", "A-B-1"])
def test_snapshot_never_becomes_unvalidated_tool_options(files, children, snapshot):
    with pytest.raises(tools.LocalBackupToolError):
        tools.dump_database(files.binary, settings(), files.archive, snapshot=snapshot)
    assert children.calls == [] and not files.archive.exists()


def test_existing_archive_is_never_overwritten(files, children):
    files.archive.write_bytes(b"old owned or unowned bytes")
    with pytest.raises(tools.LocalBackupToolError):
        tools.dump_database(files.binary, settings(), files.archive)
    assert children.calls == [] and files.archive.read_bytes() == b"old owned or unowned bytes"


@pytest.mark.parametrize("operation", [tools.inspect_archive, tools.restore_database])
def test_bad_archive_header_refuses_before_tool(files, children, operation):
    files.archive.write_bytes(b"not a PG custom archive")
    args = (
        (files.binary, files.archive)
        if operation is tools.inspect_archive
        else (files.binary, settings(), files.archive)
    )
    with pytest.raises(tools.LocalBackupToolError):
        operation(*args)
    assert children.calls == []


def test_output_over_limit_rejects_without_raw_text_in_error(files, children, monkeypatch):
    monkeypatch.setattr(tools, "MAX_OUTPUT", 8)
    children.plan["output"] = (PASSWORD * 100).encode()
    with pytest.raises(tools.LocalBackupToolError) as raised:
        tools.dump_database(files.binary, settings(), files.archive)
    assert raised.value.code == "LOCAL_BACKUP_TOOL_OUTPUT_LIMIT"
    assert PASSWORD not in str(raised.value) and not hasattr(raised.value, "output")


def test_dump_size_limit_rejects_and_preserves_partial(files, children, monkeypatch):
    monkeypatch.setattr(tools, "MAX_DUMP", 8)
    with pytest.raises(tools.LocalBackupToolError) as raised:
        tools.dump_database(files.binary, settings(), files.archive)
    assert raised.value.code == "LOCAL_BACKUP_TOOL_DUMP_LIMIT" and files.archive.exists()


def advance_deadline(monkeypatch):
    calls = iter([100.0, 156.0, 156.0, 156.0, 156.0, 156.0])
    monkeypatch.setattr(tools.time, "monotonic", lambda: next(calls, 156.0))


def test_timeout_terminates_only_original_handle_then_bounded_wait(files, children, monkeypatch):
    children.plan["running"] = True
    advance_deadline(monkeypatch)
    with pytest.raises(tools.LocalBackupToolError) as raised:
        tools.dump_database(files.binary, settings(), files.archive)
    assert raised.value.code == "LOCAL_BACKUP_TOOL_TIMEOUT"
    assert children.processes[0].terminated and len(children.calls) == 1


def test_unconfirmed_exit_keeps_exact_handle_same_exception_and_quarantines_parent(
    files, children, monkeypatch
):
    children.plan.update(running=True, wait_error=subprocess.TimeoutExpired("synthetic", 0))
    advance_deadline(monkeypatch)
    with pytest.raises(tools.LocalBackupToolError) as first:
        tools.dump_database(files.binary, settings(), files.archive)
    assert first.value.code == "LOCAL_BACKUP_TOOL_EXIT_UNCONFIRMED"
    assert first.value.process is children.processes[0]
    assert first.value.child_exit_confirmed is False
    with pytest.raises(tools.LocalBackupToolError) as second:
        tools.inspect_archive(files.binary, files.archive)
    assert second.value is first.value and len(children.calls) == 1


@pytest.mark.parametrize("error", [KeyboardInterrupt(), __import__("asyncio").CancelledError()])
def test_original_interruption_survives_secondary_exit_failure(files, children, error):
    children.plan.update(poll_error=error, wait_error=RuntimeError(PASSWORD))
    with pytest.raises(type(error)) as raised:
        tools.dump_database(files.binary, settings(), files.archive)
    assert raised.value is error
    assert tools._QUARANTINE.process is children.processes[0]


def test_hardlinked_tool_and_archive_are_rejected(files, children, tmp_path):
    executable = next(files.binary.iterdir())
    os.link(executable, tmp_path / "linked-tool")
    with pytest.raises(tools.LocalBackupToolError):
        tools.verify_toolchain(files.binary, server_version=170011)
    files.archive.write_bytes(ARCHIVE)
    os.link(files.archive, tmp_path / "linked-archive")
    with pytest.raises(tools.LocalBackupToolError):
        tools.inspect_archive(files.binary, files.archive)
    assert children.calls == []


@pytest.fixture
def workspace(tmp_path):
    root = tmp_path / "workspace"
    for name, raw in {
        "backend/src/laicai/main.py": b"print('synthetic')\n",
        "backend/migrations/versions/0044.py": b"revision='synthetic'\n",
        "backend/pyproject.toml": b"[project]\nname='synthetic'\n",
        "backend/uv.lock": b"version=1\n",
        "backend/alembic.ini": b"[alembic]\nscript_location=migrations\n",
        "frontend/package.json": b'{"name":"synthetic"}',
        "frontend/package-lock.json": b'{"lockfileVersion":3}',
        "frontend/dist/index.html": b"<h1>synthetic</h1>",
        "frontend/dist/assets/main.js": b"synthetic bundle",
        "README.md": b"synthetic instructions",
        ".env.example": b"DATABASE_URL=placeholder",
        ".env": b"private credentials must not be bundled",
        "backend/tests/not-runtime.py": b"not runtime",
        "artifacts/private.json": b"private artifact",
    }.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
    return root


def test_release_contains_real_allowlist_bytes_and_manifest_not_git_only(workspace, tmp_path):
    result = tools.build_release_bundle(workspace, tmp_path / "release.zip")
    assert result.path == tmp_path / "release.zip"
    assert result.sha256 == hashlib.sha256(result.path.read_bytes()).hexdigest()
    with zipfile.ZipFile(result.path) as archive:
        manifest_raw = archive.read("release.json")
        manifest = json.loads(manifest_raw)
        assert result.manifest_sha256 == hashlib.sha256(manifest_raw).hexdigest()
        assert manifest["schema_revision"] == "0051_intraday_monitor"
        assert manifest["python_version"] and manifest["platform"]
        assert set(archive.namelist()) == {row["path"] for row in manifest["files"]} | {
            "release.json"
        }
        assert ".env" not in archive.namelist()
        assert not any(
            name.startswith(("artifacts/", "backend/tests/")) for name in archive.namelist()
        )
        for row in manifest["files"]:
            raw = archive.read(row["path"])
            assert raw == (workspace / row["path"]).read_bytes()
            assert len(raw) == row["bytes"] and hashlib.sha256(raw).hexdigest() == row["sha256"]


def test_release_without_dist_is_explicitly_absent(workspace, tmp_path):
    from shutil import rmtree

    rmtree(workspace / "frontend/dist")
    result = tools.build_release_bundle(workspace, tmp_path / "release.zip")
    assert result.frontend_fingerprint is not None  # Dependency descriptions are still present.


def test_release_does_not_overwrite_output(workspace, tmp_path):
    output = tmp_path / "release.zip"
    output.write_bytes(b"existing")
    with pytest.raises(tools.LocalBackupToolError):
        tools.build_release_bundle(workspace, output)
    assert output.read_bytes() == b"existing"


def test_release_selected_hardlink_rejects(workspace, tmp_path):
    os.link(workspace / "backend/uv.lock", tmp_path / "outside-link")
    with pytest.raises(tools.LocalBackupToolError):
        tools.build_release_bundle(workspace, tmp_path / "release.zip")


def test_stdout_close_unknown_keeps_original_handle(files, children):
    children.plan["close_error"] = True
    with pytest.raises(tools.LocalBackupToolError) as raised:
        tools.dump_database(files.binary, settings(), files.archive)
    assert raised.value.code == "LOCAL_BACKUP_TOOL_EXIT_UNCONFIRMED"
    assert raised.value.process is children.processes[0]


@pytest.mark.parametrize("version", ["17." + "1" * 520, "17.é"])
def test_version_output_is_bounded_and_ascii_closed(files, children, version):
    children.plan["version"] = version
    with pytest.raises(tools.LocalBackupToolError):
        tools.verify_toolchain(files.binary, server_version=170011)


def test_tool_path_is_absolute_and_missing_binary_rejects(files, children):
    with pytest.raises(tools.LocalBackupToolError):
        tools.verify_toolchain(Path("relative"), server_version=170011)
    executable = next(files.binary.iterdir())
    executable.unlink()
    with pytest.raises(tools.LocalBackupToolError):
        tools.verify_toolchain(files.binary, server_version=170011)
    assert children.calls == []


def test_selected_symbolic_link_is_rejected_without_os_symlink_permission(
    files, children, monkeypatch
):
    executable = next(files.binary.iterdir())
    original = Path.is_symlink
    monkeypatch.setattr(Path, "is_symlink", lambda p: p == executable or original(p))
    with pytest.raises(tools.LocalBackupToolError):
        tools.verify_toolchain(files.binary, server_version=170011)
    assert children.calls == []


@pytest.mark.parametrize("limit", ["MAX_FILES", "MAX_FILE", "MAX_RELEASE"])
def test_release_declared_limits_fail_closed(workspace, tmp_path, monkeypatch, limit):
    monkeypatch.setattr(tools, limit, 1)
    with pytest.raises(tools.LocalBackupToolError) as raised:
        tools.build_release_bundle(workspace, tmp_path / "release.zip")
    assert raised.value.code == "LOCAL_BACKUP_RELEASE_LIMIT"


def test_release_second_scan_movement_rejects_before_output(workspace, tmp_path, monkeypatch):
    original = tools._catalog
    scans = []

    def moving(root):
        result = original(root)
        scans.append(True)
        if len(scans) == 1:
            (workspace / "backend/src/laicai/main.py").write_bytes(b"changed actual source")
        return result

    monkeypatch.setattr(tools, "_catalog", moving)
    with pytest.raises(tools.LocalBackupToolError) as raised:
        tools.build_release_bundle(workspace, tmp_path / "release.zip")
    assert raised.value.code == "LOCAL_BACKUP_RELEASE_UNSTABLE"
    assert not (tmp_path / "release.zip").exists()


def test_release_final_recheck_rejects_and_preserves_partial(workspace, tmp_path, monkeypatch):
    original = tools._zip_write

    def moving(bundle, name, raw):
        original(bundle, name, raw)
        if name == "README.md":
            (workspace / "backend/src/laicai/later.py").write_bytes(b"new runtime")

    monkeypatch.setattr(tools, "_zip_write", moving)
    with pytest.raises(tools.LocalBackupToolError) as raised:
        tools.build_release_bundle(workspace, tmp_path / "release.zip")
    assert raised.value.code == "LOCAL_BACKUP_RELEASE_UNSTABLE"
    assert (tmp_path / "release.zip").exists()


def test_dist_sensitive_file_fails_instead_of_silently_incomplete_bundle(workspace, tmp_path):
    (workspace / "frontend/dist/.env").write_bytes(b"synthetic private")
    with pytest.raises(tools.LocalBackupToolError):
        tools.build_release_bundle(workspace, tmp_path / "release.zip")


def test_fingerprints_recompute_from_actual_sorted_catalog(workspace, tmp_path):
    result = tools.build_release_bundle(workspace, tmp_path / "release.zip")
    with zipfile.ZipFile(result.path) as archive:
        manifest = json.loads(archive.read("release.json"))
    rows = manifest["files"]
    assert [r["path"] for r in rows] == sorted(r["path"] for r in rows)

    def digest(items):
        return hashlib.sha256(
            json.dumps(items, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
        ).hexdigest()

    assert result.backend_fingerprint == digest(
        [r for r in rows if r["path"].endswith(".py") or r["path"] == "backend/alembic.ini"]
    )
    assert result.locks_fingerprint == digest(
        [r for r in rows if r["path"] in {"backend/pyproject.toml", "backend/uv.lock"}]
    )
    assert result.frontend_fingerprint == digest(
        [r for r in rows if r["path"].startswith("frontend/")]
    )


def test_describe_release_is_readonly_and_matches_bundle_identity(workspace, tmp_path):
    before = {p.relative_to(workspace): p.read_bytes() for p in workspace.rglob("*") if p.is_file()}
    described = tools.describe_release(workspace)
    result = tools.build_release_bundle(workspace, tmp_path / "release.zip")
    assert described == {
        key: getattr(result, key)
        for key in (
            "manifest_sha256",
            "backend_fingerprint",
            "locks_fingerprint",
            "frontend_fingerprint",
        )
    }
    assert before == {
        p.relative_to(workspace): p.read_bytes() for p in workspace.rglob("*") if p.is_file()
    }


def test_describe_release_never_opens_or_creates_zip(workspace, monkeypatch):
    monkeypatch.setattr(tools.zipfile, "ZipFile", Mock(side_effect=AssertionError("zip creation")))
    assert set(tools.describe_release(workspace)) == {
        "manifest_sha256",
        "backend_fingerprint",
        "locks_fingerprint",
        "frontend_fingerprint",
    }


def test_cleanup_has_its_own_five_second_cap_even_after_early_finish(files, children):
    files.archive.write_bytes(ARCHIVE)
    tools.inspect_archive(files.binary, files.archive)
    assert 0 <= children.processes[0].waits[0] <= 5


@pytest.mark.parametrize("error", [KeyboardInterrupt(), __import__("asyncio").CancelledError()])
def test_first_interruption_during_wait_is_preserved_and_quarantined(files, children, error):
    children.plan["wait_error"] = error
    with pytest.raises(type(error)) as raised:
        tools.dump_database(files.binary, settings(), files.archive)
    assert raised.value is error
    assert tools._QUARANTINE.process is children.processes[0]


def test_quarantine_precedes_later_bad_path_and_creates_no_new_partial(
    files, children, monkeypatch
):
    children.plan.update(running=True, wait_error=subprocess.TimeoutExpired("synthetic", 0))
    advance_deadline(monkeypatch)
    with pytest.raises(tools.LocalBackupToolError) as first:
        tools.dump_database(files.binary, settings(), files.archive)
    later = files.archive.with_name("another.dump")
    with pytest.raises(tools.LocalBackupToolError) as second:
        tools.dump_database(Path("invalid-relative"), settings(), later)
    assert second.value is first.value and not later.exists()


def test_dump_and_zip_are_created_exclusively_with_explicit_0600(
    files, children, workspace, tmp_path, monkeypatch
):
    original = os.open
    opened = []

    def observe(path, flags, mode=0o777, **kwargs):
        opened.append((Path(path), flags, mode))
        return original(path, flags, mode, **kwargs)

    monkeypatch.setattr(tools.os, "open", observe)
    tools.dump_database(files.binary, settings(), files.archive)
    output = tmp_path / "release.zip"
    tools.build_release_bundle(workspace, output)
    for expected in (files.archive, output):
        matching = [(flags, mode) for path, flags, mode in opened if path == expected]
        assert len(matching) == 1
        flags, mode = matching[0]
        assert flags & os.O_EXCL and flags & os.O_CREAT and mode == 0o600
        if os.name != "nt":
            assert expected.stat().st_mode & 0o777 == 0o600


def test_release_includes_migration_config_and_optional_frontend_dependency_files(
    workspace, tmp_path
):
    result = tools.build_release_bundle(workspace, tmp_path / "release.zip")
    with zipfile.ZipFile(result.path) as archive:
        assert {
            "backend/alembic.ini",
            "frontend/package.json",
            "frontend/package-lock.json",
        } <= set(archive.namelist())
