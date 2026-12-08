"""Explicitly opted-in owned guard OS test; never source, DB or daily processes."""

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from uuid import uuid4

import pytest

from laicai.market.providers import _fund_cash_process_guard as guard

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        os.environ.get("LAICAI_FUND_CASH_GUARD_OS") != "1",
        reason="Requires LAICAI_FUND_CASH_GUARD_OS=1; creates bounded owned child only",
    ),
]

_SRC = str(Path(__file__).resolve().parents[1] / "src")
_RETAINED_CHILDREN = []
_STARTED = None
_CHILD = r"""
import sys, time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from laicai.market.providers._fund_cash_process_guard import admit_inherited
admit_inherited(sys.argv[2], sys.argv[3])
print('admitted', flush=True)
end = time.monotonic() + 12
while not Path(sys.argv[4]).exists():
    if time.monotonic() >= end:
        raise SystemExit(7)
    time.sleep(0.025)
"""

_MIDDLE = r"""
import ctypes, json, os, subprocess, sys, tempfile, threading, time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from laicai.market.providers._fund_cash_process_guard import create_guard
timer = threading.Timer(12, lambda: os._exit(9))
timer.daemon = True
timer.start()
owned = create_guard(Path(sys.argv[2]), sys.argv[3])
output = tempfile.TemporaryFile(mode='w+b')
with owned.inheritance() as inherited:
    child = subprocess.Popen(
        [sys.executable, '-I', '-S', '-c', sys.argv[4], sys.argv[1],
         *inherited['arguments'], sys.argv[5]],
        stdout=output, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0,
        **inherited['popen_options'])
end = time.monotonic() + 5
while True:
    output.seek(0)
    if output.read(128).strip() == b'admitted':
        break
    if child.poll() is not None or time.monotonic() >= end:
        child.kill()
        child.wait(timeout=5)
        raise SystemExit(8)
    time.sleep(0.025)
if os.name == 'nt':
    from ctypes import wintypes as w
    api = ctypes.WinDLL('kernel32', use_last_error=True)
    api.GetProcessTimes.argtypes = [w.HANDLE, *([ctypes.POINTER(w.FILETIME)] * 4)]
    api.GetProcessTimes.restype = w.BOOL
    stamps = [w.FILETIME() for _ in range(4)]
    if not api.GetProcessTimes(int(child._handle), *(ctypes.byref(x) for x in stamps)):
        raise SystemExit(8)
    birth = str((stamps[0].dwHighDateTime << 32) | stamps[0].dwLowDateTime)
else:
    status = Path('/proc/%s/stat' % child.pid).read_bytes()
    birth = status.rsplit(b') ', 1)[1].split()[19].decode('ascii')
print(json.dumps({'anchor': owned.anchor(), 'pid': child.pid, 'birth': birth}), flush=True)
if sys.stdin.readline() != 'parent-exit\n':
    child.kill()
    child.wait(timeout=5)
    raise SystemExit(8)
# Deliberately exit normally without waiting for/closing the source child.
# The external test has already captured that exact child's OS identity.
"""


def _remaining(cap=5):
    global _STARTED
    if _STARTED is None:
        _STARTED = time.monotonic()
    left = min(cap, _STARTED + 30 - time.monotonic())
    if left <= 0:
        raise AssertionError("Owned guard OS tests exceeded their original 30-second budget")
    return left


def _read(output, process):
    end = time.monotonic() + _remaining()
    while time.monotonic() < end:
        output.seek(0)
        raw = output.read(4096)
        if raw.endswith(b"\n"):
            return raw
        if process.poll() is not None:
            raise AssertionError("Owned child exited before admission")
        time.sleep(0.025)
    raise AssertionError("Owned child admission was not confirmed within five seconds")


class _Witness:
    """Capture exact OS identity before allowing the intermediate parent to exit."""

    def __init__(self, pid, birth):
        self.handle = None
        self.verified = False
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes as w

            self.ct, self.w, self.api = ctypes, w, ctypes.WinDLL("kernel32", use_last_error=True)
            for name, arguments, result in [
                ("OpenProcess", [w.DWORD, w.BOOL, w.DWORD], w.HANDLE),
                ("WaitForSingleObject", [w.HANDLE, w.DWORD], w.DWORD),
                ("TerminateProcess", [w.HANDLE, w.UINT], w.BOOL),
                ("CloseHandle", [w.HANDLE], w.BOOL),
                ("GetProcessTimes", [w.HANDLE, *([ctypes.POINTER(w.FILETIME)] * 4)], w.BOOL),
            ]:
                call = getattr(self.api, name)
                call.argtypes, call.restype = arguments, result
            self.handle = self.api.OpenProcess(0x100000 | 0x1000 | 1, False, pid)
            assert self.handle, "Exact owned child process handle unavailable"
            stamps = [w.FILETIME() for _ in range(4)]
            assert self.api.GetProcessTimes(self.handle, *(ctypes.byref(x) for x in stamps))
            actual = str((stamps[0].dwHighDateTime << 32) | stamps[0].dwLowDateTime)
        else:
            if not hasattr(os, "pidfd_open"):
                raise AssertionError("Exact orphan witness unsupported: no pidfd_open")
            self.handle = os.pidfd_open(pid, 0)
            actual = Path(f"/proc/{pid}/stat").read_bytes().rsplit(b") ", 1)[1].split()[19].decode()
        assert actual == birth, "Owned child creation identity mismatch"
        self.verified = True

    def ended(self, timeout=0):
        if os.name == "nt":
            result = self.api.WaitForSingleObject(self.handle, int(timeout * 1000))
            assert result in (0, 258), "Exact child wait outcome unknown"
            return result == 0
        import select

        poll = select.poll()
        poll.register(self.handle, select.POLLIN)
        return bool(poll.poll(int(timeout * 1000)))

    def kill(self):
        if os.name == "nt":
            assert self.api.TerminateProcess(self.handle, 9), "Owned child termination unknown"
        else:
            import signal

            signal.pidfd_send_signal(self.handle, signal.SIGKILL)

    def close(self):
        if os.name == "nt":
            assert self.api.CloseHandle(self.handle)
        else:
            os.close(self.handle)


def _cleanup(process, root):
    if process is None:
        return
    try:
        if isinstance(process, _Witness) and not process.verified:
            raise AssertionError("Reported process identity was not admitted; never kill by PID")
        ended = process.ended() if isinstance(process, _Witness) else process.poll() is not None
        if not ended:
            process.kill()
        if isinstance(process, _Witness):
            assert process.ended(_remaining()), "Exact owned child exit unconfirmed"
            process.close()
        else:
            process.wait(timeout=_remaining())
    except BaseException:
        _RETAINED_CHILDREN.append((process, root))
        raise AssertionError(
            f"Owned process cleanup unconfirmed; guard root retained: {root}"
        ) from None


def _cleanup_both(first, second, root):
    primary = None
    for process in (first, second):
        try:
            _cleanup(process, root)
        except BaseException as error:
            if primary is None:
                primary = error
    if primary is not None:
        raise primary


def _owned_root(record_property):
    _remaining()
    # Deliberately not a TemporaryDirectory/pytest tmp_path: even a later test
    # run must not automatically delete an unknown source's permanent token.
    root = Path(tempfile.mkdtemp(prefix="laicai-fund-cash-guard-os-"))
    record_property("retained_guard_root", str(root))
    return root


def _unknown_descendant(root, middle, original):
    """Bridge incomplete witness acquisition; never claim that killing parent is enough."""
    record = {
        "code": "FUND_CASH_GUARD_OS_DESCENDANT_CLEANUP_UNCONFIRMED",
        "child_exit_confirmed": False,
        "middle_pid": middle.pid if middle is not None else None,
        "reported_child_pid": original.get("pid") if type(original) is dict else None,
        "reported_child_birth": original.get("birth") if type(original) is dict else None,
        "original_stdout": "middle.stdout",
        "guard_root_retained": True,
    }
    _RETAINED_CHILDREN.append((middle, root, record))
    try:
        (root / "cleanup-unconfirmed.json").write_text(json.dumps(record), encoding="utf-8")
    except OSError:
        pass  # Original unknown remains primary, including a failed audit write.
    return AssertionError(f"{record['code']}; original evidence/guard retained: {root}")


def test_parent_close_does_not_release_live_child_guard(record_property):
    root, child, owned = _owned_root(record_property), None, None
    release = root / "release"
    try:
        owned = guard.create_guard(root, uuid4().hex)
        anchor = owned.anchor()
        with (root / "child.stdout").open("w+b") as output:
            with owned.inheritance() as inherited:
                child = subprocess.Popen(
                    [
                        sys.executable,
                        "-I",
                        "-S",
                        "-c",
                        _CHILD,
                        _SRC,
                        *inherited["arguments"],
                        str(release),
                    ],
                    stdin=subprocess.DEVNULL,
                    stdout=output,
                    stderr=subprocess.DEVNULL,
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                    **inherited["popen_options"],
                )
            assert _read(output, child).strip() == b"admitted"
            owned.close()
            with pytest.raises(guard.GuardRejected) as error:
                guard.probe_guard(root, anchor)
            assert error.value.code is guard.GuardCode.IN_USE
            release.write_bytes(b"release")
            assert child.wait(timeout=_remaining()) == 0
        with_guard = guard.probe_guard(root, anchor)
        assert with_guard.anchor() == anchor
        with_guard.close()
        assert (root / (anchor["attempt_id"] + ".guard")).exists()
    finally:
        _cleanup(child, root)
        if owned is not None:
            owned.close()


@pytest.mark.parametrize("mode", ["natural_exit", "abrupt_exit"])
def test_intermediate_parent_exit_does_not_release_exact_live_child(record_property, mode):
    root, middle, witness = _owned_root(record_property), None, None
    release, attempt = root / "release", uuid4().hex
    original, spawned = None, False
    try:
        with (root / "middle.stdout").open("w+b") as output:
            spawned = True
            middle = subprocess.Popen(
                [
                    sys.executable,
                    "-I",
                    "-S",
                    "-c",
                    _MIDDLE,
                    _SRC,
                    str(root),
                    attempt,
                    _CHILD,
                    str(release),
                ],
                stdin=subprocess.PIPE,
                stdout=output,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
            original = json.loads(_read(output, middle))
            witness = _Witness.__new__(_Witness)
            _Witness.__init__(witness, original["pid"], original["birth"])
            assert not witness.ended()
            # Both modes act only after capturing the exact owned child. The
            # abrupt mode kills the original Popen handle, never a PID lookup.
            if mode == "natural_exit":
                middle.stdin.write(b"parent-exit\n")
                middle.stdin.flush()
                assert middle.wait(timeout=_remaining()) == 0
            else:
                middle.kill()
                assert middle.wait(timeout=_remaining()) != 0
            assert not witness.ended()
            with pytest.raises(guard.GuardRejected) as error:
                guard.probe_guard(root, original["anchor"])
            assert error.value.code is guard.GuardCode.IN_USE
            release.write_bytes(b"release")
            assert witness.ended(_remaining())
            reopened = guard.probe_guard(root, original["anchor"])
            assert reopened.anchor() == original["anchor"]
            reopened.close()
            assert (root / (attempt + ".guard")).exists()
    finally:
        unconfirmed = None
        if spawned and (witness is None or not witness.verified):
            unconfirmed = _unknown_descendant(root, middle, original)
        try:
            _cleanup_both(witness, middle, root)
        finally:
            if middle is not None and middle.stdin is not None:
                middle.stdin.close()
            if unconfirmed is not None:
                raise unconfirmed
