"""Only new pytest-owned private files; no DB, API, scheduler or subprocess."""

import hashlib
import inspect
import json
import logging
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from laicai.platform import host_journal_files as files
from laicai.platform.host_journal_contract import Finished, Started, canonical, make_page

NOW = datetime(2026, 10, 27, 5, 6, 7, tzinfo=UTC)
PRIVATE = "private filesystem/credential diagnostic"


def start(root, occurrence="a" * 32, *, at=NOW):
    return Started(
        contract="host-journal-started/v1",
        root_id=root.descriptor.root_id,
        occurrence_id=occurrence,
        action="backup.create",
        actor={"kind": "local_program", "channel": "cli"},
        object={"kind": "operation_attempt", "id": occurrence},
        before_version=None,
        context={
            "api_instance_id": None,
            "schema_revision": None,
            "source_fingerprint": None,
            "access_policy_fingerprint": None,
        },
        occurred_at=at,
        recorded_at=at,
    )


def finish(started, **changes):
    return Finished.model_validate(
        {
            "contract": "host-journal-finished/v1",
            "root_id": started.root_id,
            "occurrence_id": started.occurrence_id,
            "started_sha256": hashlib.sha256(canonical(started)).hexdigest(),
            "object": None,
            "after_version": None,
            "outcome": "unconfirmed",
            "reason": "SOURCE_OUTCOME_UNCONFIRMED",
            "source_refs": [],
            "details": None,
            "occurred_at": NOW + timedelta(seconds=1),
            "recorded_at": NOW + timedelta(seconds=2),
        }
        | changes
    )


@pytest.fixture
def root(tmp_path):
    return files.open_root(tmp_path / "journal", create=True, now=NOW)


def write_new(path, raw):
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "wb") as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())


def test_explicit_new_private_root_and_stable_descriptor_reopen(root):
    files.check_root(root)
    again = files.open_root(root.path, now=NOW)
    assert again == root
    assert {item.name for item in root.path.iterdir()} == {"root.json"}
    assert files.read_all(root) == ()


def test_public_call_signatures_do_not_require_the_private_operation():
    for name in (
        "open_root",
        "check_root",
        "read_private_file",
        "append_started",
        "append_finished",
        "recheck_started",
        "recheck_finished",
        "read_all",
    ):
        signature = inspect.signature(getattr(files, name))
        assert "operation" not in signature.parameters
    assert list(inspect.signature(files.read_private_file).parameters) == ["path", "maximum"]


def test_general_existing_or_missing_root_is_not_adopted_or_initialized(tmp_path):
    path = tmp_path / "ordinary"
    path.mkdir()
    with pytest.raises(files.HostJournalFilesError):
        files.open_root(path, create=True, now=NOW)
    assert list(path.iterdir()) == []
    with pytest.raises(files.HostJournalFilesError):
        files.open_root(tmp_path / "missing", now=NOW)
    assert not (tmp_path / "missing").exists()


def test_started_only_is_unconfirmed_never_running_and_finish_preserves_business_unknown(root):
    value = start(root)
    assert files.append_started(root, value) == value
    original = (root.path / (value.occurrence_id + ".started.json")).read_bytes()
    pending = files.read_all(root)
    assert (
        len(pending) == 1
        and pending[0].journal_status == "unconfirmed"
        and pending[0].finished is None
    )
    result = files.append_finished(root, finish(value))
    assert result.journal_status == "recorded" and result.finished.outcome == "unconfirmed"
    assert files.read_all(root) == (result,)
    assert (root.path / (value.occurrence_id + ".started.json")).read_bytes() == original
    assert files.recheck_started(root, value) == value
    assert files.recheck_finished(root, finish(value)) == result


def test_append_collisions_never_auto_accept_same_bytes_and_explicit_recheck_does_no_writes(
    root, monkeypatch
):
    value = start(root)
    files.append_started(root, value)
    completed = finish(value)
    files.append_finished(root, completed)
    originals = {item.name: item.read_bytes() for item in root.path.iterdir()}
    for call, item in ((files.append_started, value), (files.append_finished, completed)):
        with pytest.raises(files.HostJournalFilesError) as caught:
            call(root, item)
        assert caught.value.code == "HOST_JOURNAL_COLLISION_UNCONFIRMED"
        assert caught.value.cleanup_confirmed is True
    monkeypatch.setattr(files, "_write_new", lambda *_: pytest.fail("recheck is read-only"))
    files.recheck_started(root, value)
    files.recheck_finished(root, completed)
    assert {item.name: item.read_bytes() for item in root.path.iterdir()} == originals


@pytest.mark.parametrize(
    "change", [{"started_sha256": "f" * 64}, {"root_id": "f" * 32}, {"occurrence_id": "b" * 32}]
)
def test_finish_binds_exact_root_occurrence_and_started_bytes(root, change):
    value = start(root)
    files.append_started(root, value)
    with pytest.raises(files.HostJournalFilesError):
        files.append_finished(root, finish(value, **change))
    assert len(list(root.path.iterdir())) == 2


def test_finished_without_started_is_not_repaired_by_append(root):
    value = start(root)
    with pytest.raises(files.HostJournalFilesError):
        files.append_finished(root, finish(value))
    write_new(root.path / (value.occurrence_id + ".finished.json"), canonical(finish(value)))
    with pytest.raises(files.HostJournalFilesError):
        files.read_all(root)
    with pytest.raises(files.HostJournalFilesError):
        files.append_started(root, value)
    assert not (root.path / (value.occurrence_id + ".started.json")).exists()


@pytest.mark.parametrize(
    "raw",
    [b"", b"partial", b'{"contract":1,"contract":2}', b'{"x":NaN}', b" " * 65537],
    ids=["empty", "partial", "duplicate", "nonfinite", "oversize"],
)
def test_corrupt_original_is_retained_never_an_empty_history(root, raw):
    path = root.path / ("a" * 32 + ".started.json")
    write_new(path, raw)
    with pytest.raises(files.HostJournalFilesError):
        files.read_all(root)
    assert path.read_bytes() == raw


def test_bad_hidden_old_member_blocks_latest_twenty(root):
    for index in range(22):
        files.append_started(
            root, start(root, f"{index + 1:032x}", at=NOW + timedelta(seconds=index))
        )
    complete = files.read_all(root)
    assert (
        len(complete) == 22
        and len(make_page(root.descriptor, complete, checked_at=NOW).items) == 20
    )
    path = root.path / ("1".zfill(32) + ".started.json")
    path.write_bytes(b"corrupt oldest original")
    with pytest.raises(files.HostJournalFilesError):
        files.read_all(root)


@pytest.mark.parametrize(
    "kind", ["root-id", "descriptor-id", "same-inode-content", "link", "hardlink", "extra"]
)
def test_root_and_member_no_follow_anchors_rechecked(root, tmp_path, monkeypatch, kind):
    value = start(root)
    files.append_started(root, value)
    path = root.path / (value.occurrence_id + ".started.json")
    if kind == "root-id":
        original = files._identity
        monkeypatch.setattr(
            files,
            "_identity",
            lambda op, p, **kw: (0, 0) if p == root.path else original(op, p, **kw),
        )
    elif kind == "descriptor-id":
        raw = (root.path / "root.json").read_bytes()
        (root.path / "root.json").unlink()
        write_new(root.path / "root.json", raw)
    elif kind == "same-inode-content":
        value = json.loads((root.path / "root.json").read_bytes())
        value["root_id"] = "f" * 32
        (root.path / "root.json").write_bytes(canonical(value))
    elif kind == "link":
        original = type(path).is_symlink
        monkeypatch.setattr(
            type(path), "is_symlink", lambda current: current == path or original(current)
        )
    elif kind == "hardlink":
        os.link(path, tmp_path / "other-link")
    else:
        write_new(root.path / "unrecognised.json", b"unknown")
    with pytest.raises(files.HostJournalFilesError):
        files.read_all(root)


@pytest.mark.parametrize("mutation", ["new-name", "changed-bytes", "same-bytes-new-identity"])
def test_changes_between_complete_passes_fail_closed(root, monkeypatch, mutation):
    value = start(root)
    files.append_started(root, value)
    original = files._read
    calls = 0
    target = root.path / (value.occurrence_id + ".started.json")

    def read(operation, path):
        nonlocal calls
        result = original(operation, path)
        if path == target:
            calls += 1
            if calls == 1:
                if mutation == "new-name":
                    write_new(
                        root.path / ("b" * 32 + ".started.json"), canonical(start(root, "b" * 32))
                    )
                elif mutation == "changed-bytes":
                    target.write_bytes(canonical(start(root, at=NOW + timedelta(seconds=1))))
                else:
                    target.unlink()
                    write_new(target, result[0])
        return result

    monkeypatch.setattr(files, "_read", read)
    with pytest.raises(files.HostJournalFilesError):
        files.read_all(root)


def test_concurrent_different_occurrences_need_no_global_lock(root):
    values = [start(root, f"{index + 1:032x}") for index in range(8)]
    with ThreadPoolExecutor(max_workers=4) as executor:
        assert list(executor.map(lambda value: files.append_started(root, value), values)) == values
    assert len(files.read_all(root)) == 8


def test_concurrent_capacity_overshoot_retains_originals_and_reader_refuses(root, monkeypatch):
    monkeypatch.setattr(files, "MAX_OCCURRENCES", 2)
    files.append_started(root, start(root))
    barrier = threading.Barrier(2)
    original = files._write_new

    def write(operation, path, raw):
        if path.name.endswith(".started.json"):
            barrier.wait(timeout=5)
        return original(operation, path, raw)

    monkeypatch.setattr(files, "_write_new", write)

    def attempt(occurrence):
        try:
            files.append_started(root, start(root, occurrence))
        except files.HostJournalFilesError as error:
            return error.code
        return "recorded"

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(attempt, ["b" * 32, "c" * 32]))
    assert "HOST_JOURNAL_CAPACITY_EXCEEDED" in results
    assert len(list(root.path.glob("*.started.json"))) == 3
    with pytest.raises(files.HostJournalFilesError, match="CAPACITY_EXCEEDED"):
        files.read_all(root)


def test_fsync_unknown_leaves_started_original_and_explicit_later_recheck(root, monkeypatch):
    value = start(root)
    original = files.os.fsync
    monkeypatch.setattr(files.os, "fsync", lambda _: (_ for _ in ()).throw(OSError(PRIVATE)))
    with pytest.raises(files.HostJournalFilesError) as caught:
        files.append_started(root, value)
    assert PRIVATE not in str(caught.value) and caught.value.cleanup_confirmed is True
    path = root.path / (value.occurrence_id + ".started.json")
    assert path.read_bytes() == canonical(value)
    monkeypatch.setattr(files.os, "fsync", original)
    assert files.recheck_started(root, value) == value


def test_operation_local_secondary_close_witness_preserves_primary_and_peer_independence():
    good, bad = files._Operation(), files._Operation()
    primary = KeyboardInterrupt()

    class Stream:
        def close(self):
            raise OSError(PRIVATE)

    with pytest.raises(KeyboardInterrupt) as caught:
        with bad.stream(Stream()):
            raise primary
    assert (
        caught.value is primary
        and bad.cleanup_confirmed is False
        and good.cleanup_confirmed is True
    )
    assert len(bad.retained) == 1


def test_public_boundary_never_returns_success_after_suppressed_secondary_close():
    @files._checked
    def controlled(operation):
        class Stream:
            def close(self):
                raise OSError(PRIVATE)

        try:
            with operation.stream(Stream()):
                raise ValueError(PRIVATE)
        except ValueError:
            return "must not escape as recorded"

    with pytest.raises(files.HostJournalFilesError) as caught:
        controlled()
    assert caught.value.cleanup_confirmed is False and PRIVATE not in str(caught.value)


def test_private_reader_has_explicit_cap_and_same_original_handle_identity(root, monkeypatch):
    path = root.path / "root.json"
    raw = path.read_bytes()
    assert files.read_private_file(path, maximum=len(raw)) == raw
    with pytest.raises(files.HostJournalFilesError):
        files.read_private_file(path, maximum=len(raw) - 1)
    original = files._identity
    monkeypatch.setattr(
        files, "_identity", lambda *a, **k: pytest.fail("invalid cap must not open")
    )
    for cap in [True, 0, -1, 65537]:
        with pytest.raises(files.HostJournalFilesError):
            files.read_private_file(path, maximum=cap)
    monkeypatch.setattr(files, "_identity", original)


def test_private_reader_refuses_same_bytes_from_another_original_file(root, tmp_path, monkeypatch):
    other = files.open_root(tmp_path / "other-journal", create=True, now=NOW)
    source, target = root.path / "root.json", other.path / "copied.json"
    write_new(target, source.read_bytes())
    original = files.os.open

    def redirected(path, *args, **kwargs):
        return original(target if path == source else path, *args, **kwargs)

    monkeypatch.setattr(files.os, "open", redirected)
    with pytest.raises(files.HostJournalFilesError) as caught:
        files.read_private_file(source)
    assert caught.value.cleanup_confirmed is True


@pytest.mark.parametrize("primary", [RuntimeError(PRIVATE), KeyboardInterrupt()])
@pytest.mark.parametrize("muted", [False, True])
def test_native_secondary_close_is_operation_local_and_logging_independent(
    monkeypatch, primary, muted
):
    # Exercise the inherited finally/_cleanup path, not just a hand-set flag.
    monkeypatch.setattr(files.private, "_RETAINED", [])
    previous = logging.root.manager.disable
    if muted:
        logging.disable(logging.CRITICAL)
    operations = []

    @files._checked
    def controlled(operation):
        operations.append(operation)
        adapter = object.__new__(files._ScopedWindows)
        adapter.operation = operation
        adapter.k = SimpleNamespace(CreateFileW=lambda *_: 123, CloseHandle=lambda _: 0)
        adapter.inspect = lambda *_args, **_kwargs: (_ for _ in ()).throw(primary)
        return adapter.path_identity("controlled-path", False, False)

    try:
        expected = (
            type(primary) if not isinstance(primary, Exception) else files.HostJournalFilesError
        )
        with pytest.raises(expected) as caught:
            controlled()
        assert caught.value.cleanup_confirmed is False
        if not isinstance(primary, Exception):
            assert caught.value is primary
        else:
            assert PRIVATE not in str(caught.value)
        assert operations[0].retained and files._Operation().cleanup_confirmed is True
    finally:
        logging.disable(previous)


def test_native_constructor_is_retained_before_its_first_secondary_close(monkeypatch):
    monkeypatch.setattr(files.private, "_RETAINED", [])

    def partial(adapter):
        adapter.k = SimpleNamespace(CloseHandle=lambda _: 0)
        try:
            raise ValueError(PRIVATE)
        finally:
            files.private._cleanup(lambda: adapter.close(123), 123)

    monkeypatch.setattr(files.private._Windows, "__init__", partial)

    @files._checked
    def controlled(operation):
        operation.windows()

    with pytest.raises(files.HostJournalFilesError) as caught:
        controlled()
    assert caught.value.cleanup_confirmed is False
    assert caught.value._operation.adapter is not None
    assert caught.value._operation.retained


def test_one_concurrent_native_close_failure_cannot_poison_another_operation(monkeypatch):
    retained = []
    monkeypatch.setattr(files.private, "_RETAINED", retained)
    both_started, failed = threading.Barrier(2), threading.Event()

    @files._checked
    def good(operation):
        adapter = object.__new__(files._ScopedWindows)
        adapter.operation = operation
        adapter.k = SimpleNamespace(CloseHandle=lambda _: 1)
        both_started.wait(timeout=5)
        assert failed.wait(timeout=5)
        assert retained  # A global witness would falsely attribute this peer failure.
        adapter.close(124)
        return "own cleanup confirmed"

    @files._checked
    def bad(operation):
        adapter = object.__new__(files._ScopedWindows)
        adapter.operation = operation
        adapter.k = SimpleNamespace(CreateFileW=lambda *_: 123, CloseHandle=lambda _: 0)
        adapter.inspect = lambda *_args, **_kwargs: (_ for _ in ()).throw(ValueError(PRIVATE))
        both_started.wait(timeout=5)
        adapter.path_identity("controlled-path", False, False)

    def failure():
        try:
            bad()
        except files.HostJournalFilesError as error:
            assert error.cleanup_confirmed is False
            failed.set()
            return "own cleanup unconfirmed"

    with ThreadPoolExecutor(max_workers=2) as executor:
        good_result = executor.submit(good)
        bad_result = executor.submit(failure)
        assert good_result.result(timeout=5) == "own cleanup confirmed"
        assert bad_result.result(timeout=5) == "own cleanup unconfirmed"


def test_partial_file_constructor_close_unknown_is_not_lost(root, monkeypatch):
    original = files.os.close

    def failed_close(descriptor):
        original(descriptor)
        raise OSError(PRIVATE)

    monkeypatch.setattr(files.os, "fdopen", lambda *_: (_ for _ in ()).throw(ValueError(PRIVATE)))
    monkeypatch.setattr(files.os, "close", failed_close)
    with pytest.raises(files.HostJournalFilesError) as caught:
        files.read_private_file(root.path / "root.json")
    assert caught.value.cleanup_confirmed is False and caught.value._operation.retained


@pytest.mark.parametrize("primary", [OSError(PRIVATE), KeyboardInterrupt()])
def test_fsync_primary_and_secondary_stream_close_remain_unknown(root, monkeypatch, primary):
    original = files._fd_stream

    class Proxy:
        def __init__(self, stream):
            self.stream = stream

        def __getattr__(self, name):
            return getattr(self.stream, name)

        def close(self):
            self.stream.close()
            raise OSError("secondary " + PRIVATE)

    def stream(operation, path, flags, mode):
        result = original(operation, path, flags, mode)
        return Proxy(result) if mode == "wb" else result

    monkeypatch.setattr(files, "_fd_stream", stream)
    monkeypatch.setattr(files.os, "fsync", lambda _: (_ for _ in ()).throw(primary))
    expected = type(primary) if not isinstance(primary, Exception) else files.HostJournalFilesError
    with pytest.raises(expected) as caught:
        files.append_started(root, start(root))
    assert caught.value.cleanup_confirmed is False
    if not isinstance(primary, Exception):
        assert caught.value is primary
    assert (root.path / ("a" * 32 + ".started.json")).exists()


def test_finish_does_not_confirm_a_started_original_replaced_during_write(root, monkeypatch):
    value = start(root)
    files.append_started(root, value)
    original = files._write_new

    def changed(operation, path, raw):
        original(operation, path, raw)
        if path.name.endswith(".finished.json"):
            (root.path / (value.occurrence_id + ".started.json")).write_bytes(
                canonical(start(root, at=NOW + timedelta(seconds=3)))
            )

    monkeypatch.setattr(files, "_write_new", changed)
    with pytest.raises(files.HostJournalFilesError):
        files.append_finished(root, finish(value))
    assert (root.path / (value.occurrence_id + ".finished.json")).exists()
    with pytest.raises(files.HostJournalFilesError):
        files.read_all(root)


def test_actual_999_concurrent_admissions_may_overshoot_1000_but_never_truncate(root, monkeypatch):
    for index in range(999):
        value = start(root, f"{index + 1:032x}")
        write_new(root.path / (value.occurrence_id + ".started.json"), canonical(value))
    barrier = threading.Barrier(2)
    original = files._write_new

    def write(operation, path, raw):
        barrier.wait(timeout=5)
        return original(operation, path, raw)

    monkeypatch.setattr(files, "_write_new", write)

    def attempt(index):
        try:
            files.append_started(root, start(root, f"{index:032x}"))
        except files.HostJournalFilesError as error:
            return error.code
        return "recorded"

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(attempt, [1000, 1001]))
    assert "HOST_JOURNAL_CAPACITY_EXCEEDED" in results
    assert len(list(root.path.glob("*.started.json"))) == 1001
    with pytest.raises(files.HostJournalFilesError, match="CAPACITY_EXCEEDED"):
        files.read_all(root)
