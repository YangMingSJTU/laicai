"""Private filesystem and synthetic seams only; no DB, child or TCP resource."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_restore_preview_service import seams as seams

from laicai.platform import local_backup_files as files
from laicai.platform import restore_preview as service
from laicai.platform import restore_preview_cli as cli
from laicai.platform.restore_preview_contract import PreviewRejected

CLIENT = '<meta name="laicai-restore-preview-client" content="restore-preview/v1">'


def test_fresh_private_parent_is_created_and_inspected_without_any_database(tmp_path):
    root, identity = service._preview_root(tmp_path)
    assert root == tmp_path / ".local" and root.is_dir()
    assert identity == files._inspect(root, directory=True, protected=True)
    assert service._preview_root(tmp_path) == (root, identity)


def test_fresh_workspace_parent_and_intent_precede_original_restore(seams, monkeypatch):
    (seams.root / ".local").rmdir()
    original = service.backup.restore

    def restored(*args, **kwargs):
        assert (seams.root / ".local").is_dir()
        intent = seams.saved["operation-intent.json"]
        assert intent["status"] == "unconfirmed"
        assert intent["backup_id"] == "9" * 32
        assert "operation-source.json" in seams.saved
        assert "operation-phase-restore.json" in seams.saved
        return original(*args, **kwargs)

    monkeypatch.setattr(service.backup, "restore", restored)
    value = service.start(
        seams.options,
        backup_id="9" * 32,
        port=28059,
        workspace=seams.root,
        settings=seams.settings,
    )
    assert value["status"] == "preview_ready"
    assert seams.saved["operation-intent.json"]["operation_id"] == value["preview_id"]
    assert seams.saved["operation-outcome.json"]["status"] == "preview_ready"
    assert seams.saved["restore.json"]["database"] == seams.identity["database"]


@pytest.mark.parametrize("failed_directory", ["parent", "operation"])
def test_private_directory_creation_failure_never_reaches_database(
    seams,
    monkeypatch,
    failed_directory,
):
    local = seams.root / ".local"
    if failed_directory == "parent":
        local.rmdir()
    original = service.files._mkdir

    def failed(path):
        if (path == local) is (failed_directory == "parent"):
            raise OSError("private filesystem error")
        return original(path)

    monkeypatch.setattr(service.files, "_mkdir", failed)
    expected = PreviewRejected if failed_directory == "parent" else OSError
    with pytest.raises(expected):
        service.start(
            seams.options,
            backup_id="9" * 32,
            port=28059,
            workspace=seams.root,
            settings=seams.settings,
        )
    assert seams.observed == [] and seams.saved == {}


@pytest.mark.parametrize("unsafe", ["file", "symlink", "junction", "foreign_acl"])
def test_unsafe_parent_rejects_before_db_restore_or_process_and_is_not_repaired(
    tmp_path,
    monkeypatch,
    unsafe,
):
    dist = tmp_path / "frontend/dist"
    dist.mkdir(parents=True)
    (dist / "index.html").write_text(
        "<html><head>" + CLIENT + "</head><body></body></html>",
        encoding="utf-8",
    )
    local = tmp_path / ".local"
    if unsafe == "file":
        local.write_text("owned sentinel", encoding="utf-8")
    else:
        local.mkdir()
    if unsafe in {"symlink", "junction"}:
        member = "is_symlink" if unsafe == "symlink" else "is_junction"
        original = getattr(Path, member)
        monkeypatch.setattr(Path, member, lambda p: p == local or original(p))
    if unsafe == "foreign_acl":
        original = files._inspect

        def rejected(path, **kwargs):
            if path == local:
                raise files.LocalBackupFilesError("LOCAL_BACKUP_PRIVATE_REQUIRED")
            return original(path, **kwargs)

        monkeypatch.setattr(files, "_inspect", rejected)
    monkeypatch.setattr(service.control, "_listeners", lambda _: set())
    for target, name in (
        (files, "_mkdir"),
        (service, "_identity"),
        (service.backup, "restore"),
        (service, "_command"),
        (service.subprocess, "Popen"),
    ):
        monkeypatch.setattr(target, name, lambda *_a, **_k: pytest.fail("resource/repair reached"))
    with pytest.raises(PreviewRejected, match="RESTORE_PREVIEW_CONFIGURATION_INVALID") as error:
        service.start(
            object(),
            backup_id="9" * 32,
            port=28059,
            workspace=tmp_path,
            settings=SimpleNamespace(restore_preview_descriptor=None, auth_enabled=False),
        )
    assert error.value.operation_id is None
    if unsafe == "file":
        assert local.read_text(encoding="utf-8") == "owned sentinel"


def test_post_restore_identity_failure_retains_original_result_and_locatable_unknown(
    seams,
    monkeypatch,
):
    original = service._identity

    def failed(url, *, database):
        if database != "postgres":
            raise RuntimeError("private DSN must never be printed")
        return original(url, database=database)

    monkeypatch.setattr(service, "_identity", failed)
    with pytest.raises(PreviewRejected) as error:
        service.start(
            seams.options,
            backup_id="9" * 32,
            port=28059,
            workspace=seams.root,
            settings=seams.settings,
        )
    identifier = seams.saved["operation-intent.json"]["operation_id"]
    assert error.value.operation_id == identifier and len(identifier) == 32
    assert str(error.value) == "RESTORE_PREVIEW_UNCONFIRMED"
    assert seams.saved["restore.json"]["database"] == seams.identity["database"]
    assert seams.saved["operation-outcome.json"]["phase"] == "target-identity"
    assert seams.saved["operation-outcome.json"]["status"] == "unconfirmed"
    assert not any(row[0] in {"prepare", "server"} for row in seams.observed)


@pytest.mark.parametrize("failed_leaf", ["operation-intent.json", "restore.json"])
def test_journal_failure_has_operation_id_and_never_claims_rollback_or_ready(
    seams,
    monkeypatch,
    failed_leaf,
):
    original = service._save

    def failed(path, value):
        if path.name == failed_leaf:
            raise OSError("private diagnostic")
        return original(path, value)

    monkeypatch.setattr(service, "_save", failed)
    with pytest.raises(PreviewRejected) as error:
        service.start(
            seams.options,
            backup_id="9" * 32,
            port=28059,
            workspace=seams.root,
            settings=seams.settings,
        )
    assert len(error.value.operation_id) == 32
    outcome = seams.saved["operation-outcome.json"]
    assert outcome["operation_id"] == error.value.operation_id
    assert outcome["status"] == "unconfirmed"
    assert "rollback" not in json.dumps(outcome).lower()
    assert not any(row[0] in {"prepare", "server"} for row in seams.observed)
    if failed_leaf == "operation-intent.json":
        assert seams.observed == []
    else:
        assert "restore" in [row[0] for row in seams.observed]


def test_failed_diagnostic_write_does_not_replace_original_unknown(seams, monkeypatch):
    primary = RuntimeError("original private error")

    def failed_restore(*_a, **_k):
        raise primary

    original = service._save

    def failed_outcome(path, value):
        if path.name == "operation-outcome.json":
            raise OSError("secondary private error")
        return original(path, value)

    monkeypatch.setattr(service.backup, "restore", failed_restore)
    monkeypatch.setattr(service, "_save", failed_outcome)
    with pytest.raises(PreviewRejected) as error:
        service.start(
            seams.options,
            backup_id="9" * 32,
            port=28059,
            workspace=seams.root,
            settings=seams.settings,
        )
    assert error.value.__context__ is primary
    assert error.value.operation_id == seams.saved["operation-intent.json"]["operation_id"]
    assert "operation-outcome.json" not in seams.saved
    assert "operation-phase-restore.json" in seams.saved


def test_changed_private_parent_after_restore_retains_target_without_preparing(seams, monkeypatch):
    original = service.files._inspect
    original_restore = service.backup.restore
    restored = False

    def restore(*args, **kwargs):
        nonlocal restored
        result = original_restore(*args, **kwargs)
        restored = True
        return result

    def changed(path, **kwargs):
        if path == seams.root / ".local":
            return (1, 3 if restored else 2)
        return original(path, **kwargs)

    monkeypatch.setattr(service.files, "_inspect", changed)
    monkeypatch.setattr(service.backup, "restore", restore)
    with pytest.raises(PreviewRejected) as error:
        service.start(
            seams.options,
            backup_id="9" * 32,
            port=28059,
            workspace=seams.root,
            settings=seams.settings,
        )
    assert error.value.operation_id is not None
    assert "restore.json" in seams.saved and "descriptor.json" not in seams.saved
    assert not any(row[0] in {"prepare", "server"} for row in seams.observed)


def test_changed_private_parent_before_restore_prevents_new_target(seams, monkeypatch):
    original = service.files._inspect
    original_inspect_archive = service.backup.inspect
    archive_inspected = False

    def inspect_archive(*args, **kwargs):
        nonlocal archive_inspected
        result = original_inspect_archive(*args, **kwargs)
        archive_inspected = True
        return result

    def changed(path, **kwargs):
        if path == seams.root / ".local":
            return (1, 3 if archive_inspected else 2)
        return original(path, **kwargs)

    monkeypatch.setattr(service.files, "_inspect", changed)
    monkeypatch.setattr(service.backup, "inspect", inspect_archive)
    with pytest.raises(PreviewRejected) as error:
        service.start(
            seams.options,
            backup_id="9" * 32,
            port=28059,
            workspace=seams.root,
            settings=seams.settings,
        )
    assert error.value.operation_id is not None
    assert "restore.json" not in seams.saved
    assert not any(row[0] in {"restore", "prepare", "server"} for row in seams.observed)


@pytest.mark.parametrize("kind", ["valid", "arbitrary", "subclass", "invalid_id"])
def test_cli_exposes_only_exact_closed_exception_and_lower_hex_operation_id(
    monkeypatch,
    capsys,
    kind,
):
    identifier = "a" * 32
    if kind == "arbitrary":
        failure = RuntimeError("secret exception text")
        failure.operation_id = identifier
    elif kind == "subclass":

        class Child(PreviewRejected):
            pass

        failure = Child(operation_id=identifier)
    else:
        failure = PreviewRejected(operation_id=identifier)
        if kind == "invalid_id":
            failure.operation_id = "secret/path"

    def failed(*_a, **_k):
        raise failure

    monkeypatch.setattr(cli, "configure_safe_logging", lambda **_: None)
    monkeypatch.setattr(service, "start", failed)
    assert cli.main(["start", "--backup-id", "9" * 32, "--port", "28059"]) == 3
    output = capsys.readouterr()
    value = json.loads(output.out)
    assert value == {
        "status": "unconfirmed",
        "reason_code": "RESTORE_PREVIEW_UNCONFIRMED",
        **({"operation_id": identifier} if kind == "valid" else {}),
    }
    assert "secret" not in output.out + output.err


def test_original_operation_leaf_is_never_overwritten(tmp_path):
    root, _ = service._preview_root(tmp_path)
    operation = root / ("restore-preview-" + "a" * 32)
    files._mkdir(operation)
    leaf = operation / "operation-outcome.json"
    original = {"status": "unconfirmed", "operation_id": "a" * 32}
    service._save(leaf, original)
    raw = leaf.read_bytes()
    with pytest.raises(service.control.ControlError):
        service._save(leaf, {"status": "preview_ready", "operation_id": "a" * 32})
    assert leaf.read_bytes() == raw
