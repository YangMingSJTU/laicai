"""Only new pytest-owned files; no database, subprocess or external directory."""

import ctypes
import hashlib
import os
from datetime import UTC, datetime, timedelta

import pytest

from laicai.platform import local_backup_files as files
from laicai.platform.local_backup_contract import BackupManifest, canonical, retention_candidates
from laicai.platform.local_backup_files import (
    LocalBackupFilesError,
    begin,
    begin_restore,
    check_root,
    fail_stage,
    finish_restore,
    has_unconfirmed,
    list_archives,
    locked,
    open_root,
    prune,
    publish,
    read_archive,
)

NOW = datetime(2026, 10, 24, 1, 2, 3, tzinfo=UTC)


def write_new(path, raw):
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "wb") as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())


def package(root, backup_id="a" * 32, *, at=NOW):
    stage = begin(root, backup_id, reason="manual", now=at)
    payloads = {key: key.encode() for key in files.FILES}
    for key, name in files.FILES.items():
        write_new(stage / name, payloads[key])
    manifest = BackupManifest.model_validate(
        {
            "backup_id": backup_id,
            "root_id": root.descriptor.root_id,
            "reason": "manual",
            "started_at": at,
            "completed_at": at + timedelta(seconds=1),
            "source": {
                "database_identity": "a" * 64,
                "role_identity": "b" * 64,
                "schema_revision": "0051_intraday_monitor",
                "pg_server_version": 170011,
            },
            "files": {
                key: {"bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}
                for key, raw in payloads.items()
            },
            "release": {
                "manifest_sha256": "c" * 64,
                "backend_fingerprint": "d" * 64,
                "locks_fingerprint": "e" * 64,
                "frontend_fingerprint": None,
            },
            "archive_verification": "toc_only",
        }
    )
    return stage, manifest


def test_new_private_root_reopens_without_adoption_or_identity_change(tmp_path):
    root = open_root(tmp_path / "backups", create=True, now=NOW)
    assert root.path == tmp_path / "backups"
    check_root(root)
    again = open_root(root.path, now=NOW)
    assert again.descriptor == root.descriptor and again.anchor == root.anchor


def test_general_existing_directory_is_never_adopted(tmp_path):
    path = tmp_path / "ordinary"
    path.mkdir()
    with pytest.raises(LocalBackupFilesError):
        open_root(path, create=True, now=NOW)
    assert list(path.iterdir()) == []


def test_pending_stage_is_durable_and_never_guessed_finished(tmp_path):
    root = open_root(tmp_path / "backups", create=True, now=NOW)
    with locked(root):
        stage = begin(root, "a" * 32, reason="manual", now=NOW)
        assert stage.name == ".partial-" + "a" * 32
        assert (stage / "started.json").is_file()
        assert has_unconfirmed(root) is True


def test_publish_retains_started_and_revalidates_all_four_files(tmp_path):
    root = open_root(tmp_path / "backups", create=True, now=NOW)
    with locked(root):
        stage, manifest = package(root)
        target = publish(root, stage, manifest)
        assert not stage.exists()
        assert {item.name for item in target.iterdir()} == set(files.FILES.values()) | {
            "started.json",
            "manifest.json",
        }
        assert list_archives(root) == (manifest,)
        assert read_archive(root, manifest.backup_id) == target
        assert not has_unconfirmed(root)
        assert (target / "manifest.json").read_bytes() == canonical(manifest)


@pytest.mark.parametrize(
    "kind", ["payload", "extra", "directory", "hardlink", "started", "missing"]
)
def test_bad_stage_cannot_become_a_sealed_package(tmp_path, kind):
    root = open_root(tmp_path / "backups", create=True, now=NOW)
    with locked(root):
        stage, manifest = package(root)
        if kind == "payload":
            (stage / "database.dump").write_bytes(b"wrong")
        elif kind == "extra":
            write_new(stage / "private.raw", b"secret")
        elif kind == "directory":
            (stage / "database.dump").unlink()
            (stage / "database.dump").mkdir()
        elif kind == "hardlink":
            os.link(stage / "database.dump", tmp_path / "other-link")
        elif kind == "started":
            (stage / "started.json").write_bytes(canonical({"extra": True}))
        else:
            (stage / "logical.json").unlink()
        with pytest.raises(LocalBackupFilesError):
            publish(root, stage, manifest)
        assert stage.exists() and not (root.path / manifest.backup_id).exists()


def test_real_exclusive_lock_rejects_second_open_handle_and_is_reusable(tmp_path):
    root = open_root(tmp_path / "backups", create=True, now=NOW)
    other = open_root(root.path, now=NOW)
    with locked(root):
        for value in (root, other):
            with pytest.raises(LocalBackupFilesError, match="LOCAL_BACKUP_BUSY"):
                with locked(value):
                    pytest.fail("second lock admitted")
    with locked(other):
        assert other._owner is not None


def test_mutation_without_lock_rejected_before_creating_a_stage(tmp_path):
    root = open_root(tmp_path / "backups", create=True, now=NOW)
    with pytest.raises(LocalBackupFilesError, match="LOCAL_BACKUP_LOCK_REQUIRED"):
        begin(root, "a" * 32, reason="manual", now=NOW)
    assert {item.name for item in root.path.iterdir()} == {"root.json", ".lock"}


@pytest.mark.parametrize("confirmed", [True, False])
def test_only_explicit_confirmed_failure_permits_next_attempt(tmp_path, confirmed):
    root = open_root(tmp_path / "backups", create=True, now=NOW)
    with locked(root):
        stage = begin(root, "a" * 32, reason="manual", now=NOW)
        fail_stage(
            root,
            stage,
            code="LOCAL_BACKUP_STAGE_FAILED" if confirmed else "LOCAL_BACKUP_OUTCOME_UNCONFIRMED",
            confirmed=confirmed,
        )
        assert has_unconfirmed(root) is not confirmed
        assert stage.exists() and list_archives(root) == ()


@pytest.mark.parametrize(
    "change", ["extra-start", "wrong-clock", "extra-file", "bad-failure", "bool-as-int"]
)
def test_forged_confirmed_failure_stays_unconfirmed(tmp_path, change):
    root = open_root(tmp_path / "backups", create=True, now=NOW)
    with locked(root):
        stage = begin(root, "a" * 32, reason="manual", now=NOW)
        fail_stage(root, stage, code="LOCAL_BACKUP_STAGE_FAILED", confirmed=True)
        started = files._json(stage / "started.json")
        failure = files._json(stage / "failure.json")
        if change == "extra-start":
            started["extra"] = True
        elif change == "wrong-clock":
            started["started_at"] = "2026-10-24T01:00:00+08:00"
        elif change == "extra-file":
            write_new(stage / "unreviewed", b"unknown")
        elif change == "bad-failure":
            failure["code"] = "PRIVATE EXCEPTION"
        else:
            failure["confirmed"] = 1
        (stage / "started.json").write_bytes(canonical(started))
        (stage / "failure.json").write_bytes(canonical(failure))
        assert has_unconfirmed(root) is True


@pytest.mark.parametrize("reader", [list_archives, has_unconfirmed])
def test_all_root_entries_are_bounded_including_retained_directories(tmp_path, monkeypatch, reader):
    root = open_root(tmp_path / "backups", create=True, now=NOW)
    with locked(root):
        for value in ("a" * 32, "b" * 32):
            stage = begin(root, value, reason="manual", now=NOW)
            fail_stage(root, stage, code="LOCAL_BACKUP_STAGE_FAILED", confirmed=True)
    monkeypatch.setattr(files, "MAX_ENTRIES", 3)
    with pytest.raises(LocalBackupFilesError):
        reader(root)


def test_prune_only_explicit_contract_candidates_and_never_failed_or_restore(tmp_path):
    root = open_root(tmp_path / "backups", create=True, now=NOW)
    with locked(root):
        old_stage, old = package(root, at=NOW - timedelta(days=32))
        publish(root, old_stage, old)
        new_stage, new = package(root, "b" * 32)
        publish(root, new_stage, new)
        failed = begin(root, "c" * 32, reason="manual", now=NOW)
        fail_stage(root, failed, code="LOCAL_BACKUP_STAGE_FAILED", confirmed=True)
        restore = begin_restore(root, "d" * 32, backup_id=new.backup_id, now=NOW)
        candidates = retention_candidates(list_archives(root), NOW + timedelta(seconds=2))
        assert candidates == (old.backup_id,)
        assert prune(root, candidates) == candidates
        assert list_archives(root) == (new,) and failed.exists() and restore.exists()
        assert not has_unconfirmed(root)


def test_prune_rechecks_bad_later_package_before_deleting_any_candidate(tmp_path):
    root = open_root(tmp_path / "backups", create=True, now=NOW)
    with locked(root):
        for value in ("a" * 32, "b" * 32):
            stage, manifest = package(root, value)
            publish(root, stage, manifest)
        (root.path / ("b" * 32) / "logical.json").write_bytes(b"tampered")
        with pytest.raises(LocalBackupFilesError):
            prune(root, ("a" * 32, "b" * 32))
        assert all((root.path / value).exists() for value in ("a" * 32, "b" * 32))


def test_restore_records_are_exclusive_bound_and_do_not_block_backups(tmp_path):
    root = open_root(tmp_path / "backups", create=True, now=NOW)
    with locked(root):
        stage, manifest = package(root)
        publish(root, stage, manifest)
        path = begin_restore(root, "b" * 32, backup_id=manifest.backup_id, now=NOW)
        assert has_unconfirmed(root) is False
        receipt = {
            "contract": "test-result/v1",
            "root_id": root.descriptor.root_id,
            "restore_id": "b" * 32,
            "backup_id": manifest.backup_id,
            "status": "unconfirmed",
        }
        finish_restore(root, path, receipt)
        assert files._json(path / "result.json") == receipt
        with pytest.raises(LocalBackupFilesError):
            finish_restore(root, path, receipt)
        assert list_archives(root) == (manifest,)


@pytest.mark.parametrize("field", ["root_id", "restore_id", "backup_id"])
def test_restore_result_must_match_its_original_started_record(tmp_path, field):
    root = open_root(tmp_path / "backups", create=True, now=NOW)
    with locked(root):
        stage, manifest = package(root)
        publish(root, stage, manifest)
        path = begin_restore(root, "b" * 32, backup_id=manifest.backup_id, now=NOW)
        receipt = {
            "root_id": root.descriptor.root_id,
            "restore_id": "b" * 32,
            "backup_id": manifest.backup_id,
        }
        receipt[field] = "c" * 32
        with pytest.raises(LocalBackupFilesError):
            finish_restore(root, path, receipt)
        assert not (path / "result.json").exists()


@pytest.mark.parametrize("kind", ["descriptor", "identity", "junction"])
def test_root_anchors_and_no_follow_rules_are_rechecked(tmp_path, monkeypatch, kind):
    root = open_root(tmp_path / "backups", create=True, now=NOW)
    if kind == "descriptor":
        (root.path / "root.json").write_bytes(
            canonical(root.descriptor.model_copy(update={"root_id": "a" * 32}))
        )
    elif kind == "identity":
        original = root.path / "root.json"
        saved = original.read_bytes()
        original.rename(root.path / "old-root.json")
        write_new(original, saved)
    else:
        original = type(root.path).is_junction
        monkeypatch.setattr(
            type(root.path), "is_junction", lambda value: value == root.path or original(value)
        )
    with pytest.raises(LocalBackupFilesError):
        check_root(root)


@pytest.mark.skipif(os.name != "nt", reason="Native Windows owner/DACL regression")
def test_windows_current_token_owner_is_verified_not_a_chmod_claim(tmp_path, monkeypatch):
    root = open_root(tmp_path / "backups", create=True, now=NOW)
    monkeypatch.setattr(files._windows(), "sid", "S-1-5-21-1-2-3-9876")
    with pytest.raises(LocalBackupFilesError, match="PRIVATE_REQUIRED"):
        check_root(root)


@pytest.mark.skipif(os.name != "nt", reason="Native Windows ACL regression")
@pytest.mark.parametrize("scope", ["root", "payload"])
def test_windows_extra_public_read_ace_is_rejected_without_repair(tmp_path, scope):
    root = open_root(tmp_path / "backups", create=True, now=NOW)
    with locked(root):
        stage, manifest = package(root)
        target = root.path if scope == "root" else stage / "database.dump"
        windows = files._windows()
        descriptor = ctypes.c_void_p()
        sddl = f"O:{windows.sid}D:P(A;OICI;FA;;;{windows.sid})(A;OICI;GR;;;WD)"
        assert windows.a.ConvertStringSecurityDescriptorToSecurityDescriptorW(
            sddl, 1, ctypes.byref(descriptor), None
        )
        setter = windows.a.SetFileSecurityW
        setter.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_void_p]
        setter.restype = ctypes.c_int
        try:
            assert setter(str(target), 0x80000004, descriptor)
        finally:
            windows.free(descriptor)
        with pytest.raises(LocalBackupFilesError, match="PRIVATE_REQUIRED"):
            if scope == "root":
                check_root(root)
            else:
                publish(root, stage, manifest)
        # The production check did not repair the ACL; repeating still rejects.
        with pytest.raises(LocalBackupFilesError, match="PRIVATE_REQUIRED"):
            files._inspect(target, directory=scope == "root", protected=scope == "root")


def test_sealed_bad_newest_never_falls_back_and_prune_keeps_other_packages(tmp_path):
    root = open_root(tmp_path / "backups", create=True, now=NOW)
    with locked(root):
        for value in ("a" * 32, "b" * 32):
            stage, manifest = package(root, value)
            publish(root, stage, manifest)
        (root.path / ("b" * 32) / "database.dump").write_bytes(b"bad")
        with pytest.raises(LocalBackupFilesError):
            list_archives(root)
        with pytest.raises(LocalBackupFilesError):
            read_archive(root, "b" * 32)
        assert read_archive(root, "a" * 32).exists()


def test_publication_never_replaces_an_existing_target_even_empty(tmp_path):
    root = open_root(tmp_path / "backups", create=True, now=NOW)
    with locked(root):
        stage, manifest = package(root)
        files._mkdir(root.path / manifest.backup_id)
        with pytest.raises(LocalBackupFilesError):
            publish(root, stage, manifest)
        assert stage.exists() and list((root.path / manifest.backup_id).iterdir()) == []


def test_failed_rename_preserves_partial_original_and_no_success(tmp_path, monkeypatch):
    root = open_root(tmp_path / "backups", create=True, now=NOW)
    with locked(root):
        stage, manifest = package(root)
        original = files._rename

        def failed(source, target):
            if source == stage:
                raise OSError("PRIVATE SOURCE PATH AND DETAILS")
            return original(source, target)

        monkeypatch.setattr(files, "_rename", failed)
        with pytest.raises(LocalBackupFilesError) as caught:
            publish(root, stage, manifest)
        assert "PRIVATE" not in str(caught.value)
        assert caught.value.__context__ is None
        assert stage.exists() and has_unconfirmed(root)
        assert not (root.path / manifest.backup_id).exists()


def test_cleanup_failure_preserves_original_interruption_and_retains_reference():
    original = KeyboardInterrupt("original")

    def bad_close():
        raise OSError("PRIVATE")

    before = len(files._RETAINED)
    with pytest.raises(KeyboardInterrupt) as caught:
        try:
            raise original
        finally:
            files._cleanup(bad_close, "owned-reference")
    assert caught.value is original and len(files._RETAINED) == before + 1
    with pytest.raises(LocalBackupFilesError, match="UNCONFIRMED"):
        files._cleanup(bad_close, "owned-reference-2")


@pytest.mark.parametrize("value", ["../escape", "A" * 32, "a" * 31, 1, None])
def test_ids_are_exact_and_cannot_escape_owned_root(tmp_path, value):
    root = open_root(tmp_path / "backups", create=True, now=NOW)
    with locked(root):
        with pytest.raises(LocalBackupFilesError):
            begin(root, value, reason="manual", now=NOW)
        assert len(list(root.path.iterdir())) == 2


@pytest.mark.parametrize("operation", [list_archives, has_unconfirmed])
def test_links_for_retained_stage_are_not_followed(tmp_path, monkeypatch, operation):
    root = open_root(tmp_path / "backups", create=True, now=NOW)
    with locked(root):
        stage = begin(root, "a" * 32, reason="manual", now=NOW)
    original = type(stage).is_symlink
    monkeypatch.setattr(type(stage), "is_symlink", lambda value: value == stage or original(value))
    if operation is has_unconfirmed:
        assert operation(root) is True
    else:
        with pytest.raises(LocalBackupFilesError):
            operation(root)


@pytest.mark.parametrize("interrupted", [False, True])
def test_unknown_lock_close_poisons_root_and_preserves_primary(tmp_path, monkeypatch, interrupted):
    root = open_root(tmp_path / "backups", create=True, now=NOW)
    original_close = os.close
    failure = KeyboardInterrupt("original interruption")

    def closed_but_unconfirmed(descriptor):
        original_close(descriptor)
        raise OSError("PRIVATE close details")

    expected = KeyboardInterrupt if interrupted else LocalBackupFilesError
    with pytest.raises(expected) as caught:
        with locked(root):
            monkeypatch.setattr(files.os, "close", closed_but_unconfirmed)
            if interrupted:
                raise failure
    monkeypatch.setattr(files.os, "close", original_close)
    if interrupted:
        assert caught.value is failure
    else:
        assert caught.value.code == "LOCAL_BACKUP_LOCK_UNCONFIRMED"
    with pytest.raises(LocalBackupFilesError, match="ROOT_INVALID"):
        check_root(root)


def test_read_archive_needs_no_writer_lock_but_rechecks_actual_payload(tmp_path):
    root = open_root(tmp_path / "backups", create=True, now=NOW)
    with locked(root):
        stage, manifest = package(root)
        publish(root, stage, manifest)
    assert read_archive(root, manifest.backup_id) == root.path / manifest.backup_id
    (root.path / manifest.backup_id / "logical.json").write_bytes(b"changed")
    with pytest.raises(LocalBackupFilesError):
        read_archive(root, manifest.backup_id)


@pytest.mark.parametrize("change", ["copy-extra", "copy-clock", "nested-extra"])
def test_publish_revalidates_poisoned_model_instances(tmp_path, change):
    root = open_root(tmp_path / "backups", create=True, now=NOW)
    with locked(root):
        stage, manifest = package(root)
        if change == "copy-extra":
            forged = manifest.model_copy(update={"private": "raw"})
        elif change == "copy-clock":
            forged = manifest.model_copy(update={"completed_at": NOW - timedelta(seconds=1)})
        else:
            forged = manifest.model_copy(
                update={"files": manifest.files.model_copy(update={"extra": True})}
            )
        with pytest.raises(LocalBackupFilesError):
            publish(root, stage, forged)
        assert stage.exists() and not (root.path / manifest.backup_id).exists()


def test_invalid_clock_rejected_before_new_stage_directory(tmp_path):
    root = open_root(tmp_path / "backups", create=True, now=NOW)
    with locked(root):
        with pytest.raises(LocalBackupFilesError):
            begin(root, "a" * 32, reason="manual", now=NOW.replace(tzinfo=None))
        assert len(list(root.path.iterdir())) == 2


def test_hash_reader_must_use_the_same_private_file_identity(tmp_path, monkeypatch):
    root = open_root(tmp_path / "backups", create=True, now=NOW)
    with locked(root):
        stage, manifest = package(root)
        actual = stage / "database.dump"
        other = root.path / "same-bytes-other-file"
        write_new(other, actual.read_bytes())
        original = type(actual).open

        def redirected(path, *args, **kwargs):
            return original(other if path == actual else path, *args, **kwargs)

        monkeypatch.setattr(type(actual), "open", redirected)
        with pytest.raises(LocalBackupFilesError):
            publish(root, stage, manifest)


def test_lock_must_be_on_the_original_anchored_file(tmp_path, monkeypatch):
    root = open_root(tmp_path / "backups", create=True, now=NOW)
    other = root.path / "different-lock"
    write_new(other, b"0")
    original = os.open

    def redirected(path, *args, **kwargs):
        return original(other if path == root.path / ".lock" else path, *args, **kwargs)

    monkeypatch.setattr(files.os, "open", redirected)
    with pytest.raises(LocalBackupFilesError):
        with locked(root):
            pass


@pytest.mark.skipif(os.name == "nt", reason="Unix exact uid/mode regression")
@pytest.mark.parametrize("mode", [0o755, 0o770, 0o777])
def test_existing_root_permissions_are_rejected_not_fixed(tmp_path, mode):
    root = open_root(tmp_path / "backups", create=True, now=NOW)
    root.path.chmod(mode)
    with pytest.raises(LocalBackupFilesError):
        check_root(root)
    assert root.path.stat().st_mode & 0o777 == mode
