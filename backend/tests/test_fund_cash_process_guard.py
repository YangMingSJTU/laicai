"""Pure injected guard tests: no real handle, child, registry or filesystem IO."""

import builtins
import io
import json
import os
import stat
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from laicai.market.providers import _fund_cash_process_guard as guard

ATTEMPT = "a123456789ab4cde8fab0123456789ab"
HOST = "a" * 64
ROOT = Path("C:/guard") if os.name == "nt" else Path("/guard")


class Backend:
    def __init__(self):
        self.content = b""
        self.events = []
        self.identity_value = ("0" * 15 + "1", "0" * 31 + "2")
        self.open_error = None
        self.validation_error = None

    def open(self, root, name, *, create):
        self.events.append(("open", root, name, create))
        if self.open_error:
            raise guard.GuardRejected(self.open_error)
        return 41

    def validate(self, handle, name):
        self.events.append(("validate", handle, name))
        if self.validation_error:
            raise guard.GuardRejected(self.validation_error)
        return self.identity_value

    def read(self, handle):
        self.events.append(("read", handle))
        return self.content

    def write(self, handle, content):
        self.events.append(("write", handle))
        self.content = content

    def close(self, handle):
        self.events.append(("close", handle))

    def duplicate(self, handle):
        self.events.append(("duplicate", handle))
        return 42

    def options(self, handle):
        return {"pass_fds": (handle,), "close_fds": True}

    def admit(self, handle):
        self.events.append(("admit", handle))


@pytest.fixture
def backend(monkeypatch):
    value = Backend()
    monkeypatch.setattr(guard, "_backend", lambda: value, raising=False)
    monkeypatch.setattr(guard, "_host_fingerprint", lambda: HOST, raising=False)
    monkeypatch.setattr(guard, "_RETAINED", [])
    return value


def test_create_returns_strict_path_free_anchor_and_permanent_random_token(backend):
    value = guard.create_guard(ROOT, ATTEMPT)
    anchor = value.anchor()
    assert set(anchor) == {
        "version",
        "attempt_id",
        "host_fingerprint",
        "device",
        "file_id",
        "content_sha256",
    }
    assert anchor["version"] == "fund-cash-process-guard/v1"
    assert anchor["attempt_id"] == ATTEMPT and anchor["host_fingerprint"] == HOST
    assert backend.events[0] == ("open", ROOT, ATTEMPT + ".guard", True)
    assert len(json.loads(backend.content)["token"]) == 64
    anchor["attempt_id"] = "changed"
    assert value.anchor()["attempt_id"] == ATTEMPT
    value.close()
    value.close()
    assert backend.events.count(("close", 41)) == 1
    assert all(
        "unlink" not in str(event) and "unlock" not in str(event) for event in backend.events
    )


@pytest.mark.parametrize(
    "attempt",
    [None, True, "", "A" * 32, "0" * 31, "../" + "a" * 32, "a1234567-89ab-4cde-8fab-0123456789ab"],
)
def test_bad_attempt_is_rejected_before_open(backend, attempt):
    with pytest.raises(guard.GuardRejected) as error:
        guard.create_guard(ROOT, attempt)
    assert error.value.code is guard.GuardCode.INVALID_ATTEMPT
    assert backend.events == []


def test_inheritance_owns_duplicate_and_keeps_original_reference(backend):
    value = guard.create_guard(ROOT, ATTEMPT)
    with value.inheritance() as inherited:
        assert inherited["popen_options"] == {"pass_fds": (42,), "close_fds": True}
        assert inherited["arguments"][0] == "42"
        assert json.loads(inherited["arguments"][1]) == value.anchor()
        assert ("close", 42) not in backend.events
    assert backend.events[-1] == ("close", 42)
    assert ("close", 41) not in backend.events
    value.close()
    with pytest.raises(guard.GuardRejected) as error:
        with value.inheritance():
            pytest.fail("Closed guard cannot be inherited")
    assert error.value.code is guard.GuardCode.CLOSED


def test_probe_is_fresh_exclusive_open_not_reused_parent_reference(backend):
    first = guard.create_guard(ROOT, ATTEMPT)
    anchor = first.anchor()
    first.close()
    reopened = guard.probe_guard(ROOT, anchor)
    assert reopened.anchor() == anchor
    assert ("open", ROOT, ATTEMPT + ".guard", False) in backend.events
    reopened.close()


def test_probe_reference_is_evidence_only_and_cannot_spawn_old_attempt(backend):
    first = guard.create_guard(ROOT, ATTEMPT)
    anchor = first.anchor()
    first.close()
    reopened = guard.probe_guard(ROOT, anchor)
    backend.events.clear()
    with pytest.raises(guard.GuardRejected) as error:
        with reopened.inheritance():
            pytest.fail("A recovery probe cannot launch an old attempt")
    assert error.value.code is guard.GuardCode.PROBE_ONLY
    assert backend.events == []
    reopened.close()


@pytest.mark.parametrize(
    "code",
    [
        guard.GuardCode.IN_USE,
        guard.GuardCode.NOT_FOUND,
        guard.GuardCode.UNSAFE_FILE,
        guard.GuardCode.UNSUPPORTED,
    ],
)
def test_probe_never_recreates_or_overrides_rejected_guard(backend, code):
    anchor = guard.create_guard(ROOT, ATTEMPT).anchor()
    backend.open_error = code
    with pytest.raises(guard.GuardRejected) as error:
        guard.probe_guard(ROOT, anchor)
    assert error.value.code is code
    assert backend.events[-1] == ("open", ROOT, ATTEMPT + ".guard", False)


@pytest.mark.parametrize(
    "field,value",
    [
        ("version", "other"),
        ("attempt_id", "A" * 32),
        ("host_fingerprint", "x" * 64),
        ("device", 1),
        ("file_id", "1"),
        ("content_sha256", "x" * 64),
        ("path", "C:/private"),
    ],
)
def test_anchor_shape_is_strict_before_os_operations(backend, field, value):
    anchor = guard.create_guard(ROOT, ATTEMPT).anchor()
    anchor[field] = value
    backend.events.clear()
    with pytest.raises(guard.GuardRejected) as error:
        guard.probe_guard(ROOT, anchor)
    assert error.value.code is guard.GuardCode.INVALID_ANCHOR
    assert backend.events == []


def test_host_mismatch_fails_before_open(backend, monkeypatch):
    anchor = guard.create_guard(ROOT, ATTEMPT).anchor()
    monkeypatch.setattr(guard, "_host_fingerprint", lambda: "b" * 64)
    backend.events.clear()
    with pytest.raises(guard.GuardRejected) as error:
        guard.probe_guard(ROOT, anchor)
    assert error.value.code is guard.GuardCode.HOST_MISMATCH
    assert backend.events == []


def test_replaced_file_identity_and_mutated_token_are_rejected(backend):
    anchor = guard.create_guard(ROOT, ATTEMPT).anchor()
    backend.identity_value = ("0" * 16, "0" * 32)
    with pytest.raises(guard.GuardRejected) as error:
        guard.probe_guard(ROOT, anchor)
    assert error.value.code is guard.GuardCode.IDENTITY_MISMATCH
    assert backend.events[-1] == ("close", 41)
    backend.identity_value = (anchor["device"], anchor["file_id"])
    backend.content += b" "
    with pytest.raises(guard.GuardRejected) as error:
        guard.probe_guard(ROOT, anchor)
    assert error.value.code is guard.GuardCode.CONTENT_MISMATCH


def test_child_checks_identity_and_content_before_noninherit_and_never_closes(backend):
    anchor = guard.create_guard(ROOT, ATTEMPT).anchor()
    backend.events.clear()
    assert guard.admit_inherited("42", guard._json(anchor).decode("ascii")) == 42
    assert [row[0] for row in backend.events] == ["validate", "read", "admit"]
    backend.content += b"!"
    backend.events.clear()
    with pytest.raises(guard.GuardRejected):
        guard.admit_inherited("42", guard._json(anchor).decode("ascii"))
    assert [row[0] for row in backend.events] == ["validate", "read"]


@pytest.mark.parametrize("raw", [None, True, 42, "-1", "+42", "042", "", "1" * 100])
def test_child_rejects_noncanonical_handle(backend, raw):
    anchor = guard.create_guard(ROOT, ATTEMPT).anchor()
    backend.events.clear()
    with pytest.raises(guard.GuardRejected) as error:
        guard.admit_inherited(raw, json.dumps(anchor))
    assert error.value.code is guard.GuardCode.INVALID_HANDLE
    assert backend.events == []


@pytest.mark.parametrize("root", [None, True, "C:/guard", Path("relative"), ROOT / ".."])
def test_root_must_be_explicit_absolute_path_without_parent_traversal(backend, root):
    with pytest.raises(guard.GuardRejected) as error:
        guard.create_guard(root, ATTEMPT)
    assert error.value.code is guard.GuardCode.INVALID_ROOT
    assert backend.events == []


def test_create_uses_new_random_token_and_does_not_overwrite_existing(backend):
    guard.create_guard(ROOT, ATTEMPT).close()
    first = backend.content
    guard.create_guard(ROOT, "b" * 32).close()
    assert json.loads(first)["token"] != json.loads(backend.content)["token"]
    backend.open_error = guard.GuardCode.EXISTS
    before = backend.content
    with pytest.raises(guard.GuardRejected) as error:
        guard.create_guard(ROOT, ATTEMPT)
    assert error.value.code is guard.GuardCode.EXISTS
    assert backend.content == before


@pytest.mark.parametrize(
    "change",
    [
        lambda value: value.update(token="0"),
        lambda value: value.update(attempt_id="b" * 32),
        lambda value: value.update(host_fingerprint="b" * 64),
        lambda value: value.update(version="unknown"),
        lambda value: value.update(extra="not allowed"),
    ],
)
def test_content_grammar_checked_even_when_caller_supplies_matching_hash(backend, change):
    import hashlib

    anchor = guard.create_guard(ROOT, ATTEMPT).anchor()
    body = json.loads(backend.content)
    change(body)
    backend.content = guard._json(body)
    anchor["content_sha256"] = hashlib.sha256(backend.content).hexdigest()
    with pytest.raises(guard.GuardRejected) as error:
        guard.probe_guard(ROOT, anchor)
    assert error.value.code is guard.GuardCode.CONTENT_MISMATCH


@pytest.mark.parametrize("content", [b"", b"x" * 513, b"\xff", b"{}", b'{"token":1,"token":2}'])
def test_invalid_or_oversized_token_file_fails_closed(backend, content):
    anchor = guard.create_guard(ROOT, ATTEMPT).anchor()
    backend.content = content
    with pytest.raises(guard.GuardRejected) as error:
        guard.probe_guard(ROOT, anchor)
    assert error.value.code is guard.GuardCode.CONTENT_MISMATCH


@pytest.mark.parametrize("raw", ["{}", "[]", "null", "{" * 1025, '{"version":1,"version":2}'])
def test_child_rejects_bad_anchor_json_without_closing_inherited_handle(backend, raw):
    with pytest.raises(guard.GuardRejected) as error:
        guard.admit_inherited("42", raw)
    assert error.value.code is guard.GuardCode.INVALID_ANCHOR
    assert backend.events == []


def test_secondary_close_error_cannot_replace_original_rejection(backend, monkeypatch):
    anchor = guard.create_guard(ROOT, ATTEMPT).anchor()
    original = guard.GuardRejected(guard.GuardCode.IDENTITY_MISMATCH)
    monkeypatch.setattr(backend, "validate", Mock(side_effect=original))
    monkeypatch.setattr(backend, "close", Mock(side_effect=OSError("PRIVATE")))
    with pytest.raises(guard.GuardRejected) as error:
        guard.probe_guard(ROOT, anchor)
    assert error.value is original
    assert guard._RETAINED[0][:3] == (backend, 41, anchor)
    assert guard._RETAINED[0][3].code is guard.GuardCode.CLEANUP_UNCONFIRMED


def test_inheritance_secondary_close_error_preserves_primary_exception(backend, monkeypatch):
    value = guard.create_guard(ROOT, ATTEMPT)
    monkeypatch.setattr(backend, "close", Mock(side_effect=OSError("PRIVATE")))
    original = RuntimeError("original")
    with pytest.raises(RuntimeError) as error:
        with value.inheritance():
            raise original
    assert error.value is original
    assert guard._RETAINED[0][:3] == (backend, 42, value.anchor())


def test_close_unconfirmed_keeps_original_reference_and_same_error_without_retry(
    backend, monkeypatch
):
    value = guard.create_guard(ROOT, ATTEMPT)
    close = Mock(side_effect=OSError("PRIVATE"))
    monkeypatch.setattr(backend, "close", close)
    with pytest.raises(guard.GuardRejected) as first:
        value.close()
    assert first.value.code is guard.GuardCode.CLEANUP_UNCONFIRMED
    assert value._handle == 41
    assert guard._RETAINED[0] == (backend, 41, value.anchor(), first.value)
    with pytest.raises(guard.GuardRejected) as second:
        value.close()
    assert second.value is first.value
    close.assert_called_once_with(41)
    with pytest.raises(guard.GuardRejected) as inherited:
        with value.inheritance():
            pytest.fail("An uncertain handle may not be duplicated again")
    assert inherited.value is first.value


def test_inheritance_unknown_duplicate_close_is_explicit_and_retained(backend, monkeypatch):
    value = guard.create_guard(ROOT, ATTEMPT)
    monkeypatch.setattr(backend, "close", Mock(side_effect=OSError("PRIVATE")))
    with pytest.raises(guard.GuardRejected) as error:
        with value.inheritance():
            pass
    assert error.value.code is guard.GuardCode.CLEANUP_UNCONFIRMED
    assert guard._RETAINED[0] == (backend, 42, value.anchor(), error.value)
    with pytest.raises(guard.GuardRejected) as repeated:
        with value.inheritance():
            pytest.fail("Unknown duplicate cleanup quarantines this guard")
    assert repeated.value is error.value


def test_module_import_does_not_discover_host_open_files_or_construct_backend(monkeypatch):
    source = Path(guard.__file__).read_text(encoding="utf-8")
    forbidden = Mock(side_effect=AssertionError("Import must not perform OS discovery"))
    monkeypatch.setattr(builtins, "open", forbidden)
    monkeypatch.setattr(os, "open", forbidden)
    monkeypatch.setattr(os, "readlink", forbidden)
    exec(compile(source, guard.__file__, "exec"), {"__name__": "guard_import_test"})
    forbidden.assert_not_called()


def test_unknown_platform_and_missing_machine_identity_are_explicitly_unsupported(monkeypatch):
    monkeypatch.setattr(sys, "platform", "not-supported")
    with pytest.raises(guard.GuardRejected) as error:
        guard._backend()
    assert error.value.code is guard.GuardCode.UNSUPPORTED
    with pytest.raises(guard.GuardRejected) as error:
        guard._host_fingerprint()
    assert error.value.code is guard.GuardCode.UNSUPPORTED


def test_linux_machine_id_is_bounded_and_hashed_not_returned(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    reader = Mock(return_value=io.BytesIO(b"a" * 32 + b"\n"))
    monkeypatch.setattr(builtins, "open", reader)
    fingerprint = guard._host_fingerprint()
    assert len(fingerprint) == 64 and "a" * 32 not in fingerprint
    reader.assert_called_once_with("/etc/machine-id", "rb")
    monkeypatch.setattr(builtins, "open", Mock(return_value=io.BytesIO(b"x" * 100)))
    with pytest.raises(guard.GuardRejected) as error:
        guard._host_fingerprint()
    assert error.value.code is guard.GuardCode.UNSUPPORTED


@pytest.mark.parametrize("kind", ["ext4", "xfs", "btrfs", "tmpfs", "overlay"])
def test_linux_longest_mount_accepts_only_observed_local_kernel_kinds(kind):
    # PurePosixPath would fail Path's platform check; kernel mount parsing uses
    # the current Path flavour consistently, including in injected Windows CI.
    path = ROOT / "safe"
    raw = f"1 0 8:1 / {ROOT.as_posix()} rw - {kind} /dev/local rw\n".encode()
    guard._linux_mount(path, "8:1", raw)


@pytest.mark.parametrize("kind", ["nfs", "nfs4", "cifs", "fuse.sshfs", "unknown"])
def test_linux_nested_network_or_unknown_mount_overrides_safe_ancestor(kind):
    path = ROOT / "unsafe"
    raw = (
        f"1 0 8:1 / {ROOT.as_posix()} rw - ext4 /dev/local rw\n"
        f"2 1 0:2 / {path.as_posix()} rw - {kind} remote rw\n"
    ).encode()
    with pytest.raises(guard.GuardRejected) as error:
        guard._linux_mount(path, "0:2", raw)
    assert error.value.code is guard.GuardCode.UNSUPPORTED


@pytest.mark.parametrize(
    "raw,device",
    [
        (b"", "8:1"),
        (b"bad", "8:1"),
        (b"x" * (2 * 1024 * 1024 + 1), "8:1"),
        (b"1 0 8:1 / / rw - ext4 local rw", "8:2"),
    ],
    ids=["empty", "malformed", "oversized", "wrong-device"],
)
def test_linux_mount_unknown_or_wrong_device_fails_closed(raw, device):
    with pytest.raises(guard.GuardRejected) as error:
        guard._linux_mount(ROOT, device, raw)
    assert error.value.code is guard.GuardCode.UNSUPPORTED


@pytest.mark.parametrize(
    "mode,links", [(stat.S_IFREG, 2), (stat.S_IFLNK, 1), (stat.S_IFIFO, 1), (stat.S_IFDIR, 1)]
)
def test_linux_handle_must_be_single_link_regular_file(monkeypatch, mode, links):
    fake_os = SimpleNamespace(fstat=lambda _: SimpleNamespace(st_mode=mode, st_nlink=links))
    monkeypatch.setattr(guard, "os", fake_os)
    with pytest.raises(guard.GuardRejected) as error:
        guard._Linux().validate(42, ATTEMPT + ".guard")
    assert error.value.code is guard.GuardCode.UNSAFE_FILE


def test_linux_close_only_closes_local_fd_without_flock_unlock(monkeypatch):
    calls = []
    monkeypatch.setattr(guard, "os", SimpleNamespace(close=lambda fd: calls.append(fd)))
    guard._Linux.close(42)
    assert calls == [42]


def test_linux_inheritance_and_admission_do_not_toggle_parent_or_close_child(monkeypatch):
    calls = []
    fake_fcntl = SimpleNamespace(
        LOCK_EX=2, LOCK_NB=4, flock=lambda fd, flags: calls.append(("flock", fd, flags))
    )
    monkeypatch.setitem(sys.modules, "fcntl", fake_fcntl)
    monkeypatch.setattr(
        guard,
        "os",
        SimpleNamespace(
            dup=lambda fd: calls.append(("dup", fd)) or 43,
            set_inheritable=lambda fd, flag: calls.append(("inherit", fd, flag)),
        ),
    )
    assert guard._Linux.duplicate(42) == 43
    assert guard._Linux.options(43) == {"pass_fds": (43,), "close_fds": True}
    guard._Linux.admit(43)
    assert calls == [("dup", 42), ("flock", 43, 6), ("inherit", 43, False)]


def test_windows_admission_sets_noninherit_and_protect_close_after_validation():
    value = object.__new__(guard._Windows)
    value.api = SimpleNamespace(SetHandleInformation=Mock(return_value=True))
    value._ok = lambda result: result
    value.admit(42)
    value.api.SetHandleInformation.assert_called_once_with(42, 3, 2)


def test_windows_requires_local_fixed_ntfs_before_opening_any_directory(monkeypatch):
    value = object.__new__(guard._Windows)
    value.api = SimpleNamespace(GetDriveTypeW=Mock(return_value=4))
    root = SimpleNamespace(anchor="C:\\")
    with pytest.raises(guard.GuardRejected) as error:
        value._volume(root)
    assert error.value.code is guard.GuardCode.UNSUPPORTED
    with pytest.raises(guard.GuardRejected) as error:
        value._volume(SimpleNamespace(anchor="\\\\server\\share\\"))
    assert error.value.code is guard.GuardCode.UNSUPPORTED


def test_windows_rejects_reparse_file_and_multiple_hardlinks_before_content_read():
    value = object.__new__(guard._Windows)
    value._info = lambda handle: SimpleNamespace(attributes=0, links=2)
    with pytest.raises(guard.GuardRejected) as error:
        value.validate(42, ATTEMPT + ".guard")
    assert error.value.code is guard.GuardCode.UNSAFE_FILE
    information = SimpleNamespace(attributes=0x400)
    value.Information = lambda: information
    value.ct = SimpleNamespace(byref=lambda item: item)
    value.api = SimpleNamespace(GetFileInformationByHandle=lambda handle, result: True)
    value._ok = lambda result: result
    with pytest.raises(guard.GuardRejected) as error:
        guard._Windows._info(value, 42)
    assert error.value.code is guard.GuardCode.UNSAFE_FILE


def test_windows_rejects_local_non_ntfs_volume_without_claiming_support():
    import ctypes

    value = object.__new__(guard._Windows)
    value.ct = SimpleNamespace(
        create_unicode_buffer=lambda size: ctypes.create_unicode_buffer("ReFS", size)
    )
    value.api = SimpleNamespace(
        GetDriveTypeW=lambda root: 3, GetVolumeInformationW=lambda *arguments: True
    )
    value._ok = lambda result: result
    with pytest.raises(guard.GuardRejected) as error:
        value._volume(SimpleNamespace(anchor="C:\\"))
    assert error.value.code is guard.GuardCode.UNSUPPORTED


def test_linux_open_rejects_symbolic_directory_before_any_file_or_flock(monkeypatch):
    import errno

    backend = guard._Linux()
    backend._directory = Mock(side_effect=OSError(errno.ELOOP, "PRIVATE"))
    fake_os = SimpleNamespace(close=Mock(), open=Mock())
    monkeypatch.setattr(guard, "os", fake_os)
    monkeypatch.setitem(sys.modules, "fcntl", SimpleNamespace(flock=Mock()))
    with pytest.raises(guard.GuardRejected) as error:
        backend.open(ROOT, ATTEMPT + ".guard", create=False)
    assert error.value.code is guard.GuardCode.UNSAFE_FILE
    fake_os.open.assert_not_called()


def test_os_suite_unknown_witness_bridge_retains_original_evidence_without_process_actions(
    monkeypatch,
):
    import test_fund_cash_process_guard_os as suite

    written = []

    class Output:
        def write_text(self, value, *, encoding):
            written.append(json.loads(value))

    class Root:
        def __truediv__(self, name):
            assert name == "cleanup-unconfirmed.json"
            return Output()

        def __str__(self):
            return "OWNED-RETAINED"

    root, middle = Root(), SimpleNamespace(pid=42)
    monkeypatch.setattr(suite, "_RETAINED_CHILDREN", [])
    error = suite._unknown_descendant(root, middle, {"pid": 43, "birth": "123"})
    assert "FUND_CASH_GUARD_OS_DESCENDANT_CLEANUP_UNCONFIRMED" in str(error)
    assert written[0]["child_exit_confirmed"] is False
    assert written[0]["original_stdout"] == "middle.stdout"
    assert suite._RETAINED_CHILDREN[0][:2] == (middle, root)


def test_os_suite_attempts_all_known_cleanup_and_preserves_first_unknown(monkeypatch):
    import test_fund_cash_process_guard_os as suite

    first = AssertionError("primary unknown")
    calls = []

    def cleanup(process, root):
        calls.append(process)
        raise first if process == 1 else AssertionError("secondary unknown")

    monkeypatch.setattr(suite, "_cleanup", cleanup)
    with pytest.raises(AssertionError) as error:
        suite._cleanup_both(1, 2, ROOT)
    assert error.value is first and calls == [1, 2]


def test_diagnostic_never_retains_untrusted_text():
    error = guard.GuardRejected("PRIVATE")
    assert error.code is guard.GuardCode.IO_ERROR
    assert str(error) == "FUND_CASH_GUARD_IO_ERROR"
