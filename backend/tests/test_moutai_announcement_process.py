"""Opted-in owned bootstrap processes; fake runtime, no HTTP, PDF or database."""

import hashlib
import json
import os
import subprocess
import sys
import sysconfig
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest

ENABLED = os.environ.get("LAICAI_MOUTAI_PROCESS_E2E") == "1"
pytestmark = pytest.mark.skipif(not ENABLED, reason="Explicit owned Moutai process opt-in required")
BOOTSTRAP = (
    Path(__file__).resolve().parents[1]
    / "src/laicai/market/providers/_moutai_announcement_bootstrap.py"
)
WORK_SECONDS = 3
WAIT_SECONDS = 6
CLEANUP_SECONDS = 2

# Only standard-library modules and a deliberately fake package hierarchy are
# loaded before executing the actual bootstrap. No production collector imports.
CHILD_CODE = """
import json, runpy, sys, time, types
bootstrap, packages, mode, raw_deadline = sys.argv[1:]
for name in ('laicai', 'laicai.market', 'laicai.market.providers'):
    module = types.ModuleType(name)
    module.__path__ = []
    sys.modules[name] = module
module = types.ModuleType('laicai.market.providers._moutai_announcement_child')
def main(*, deadline):
    sys.stdout.write(json.dumps({
        'contract': 'moutai-owned-fake-child/v1',
        'mode': mode,
        'deadline': deadline,
    }, separators=(',', ':')))
    if mode == 'blocked':
        sys.stdout.flush()
        time.sleep(60)
    return 0
module.main = main
sys.modules[module.__name__] = module
sys.argv = [bootstrap, packages, raw_deadline]
runpy.run_path(bootstrap, run_name='__main__')
"""


class CleanupUnconfirmed(RuntimeError):
    def __init__(self, pid):
        self.pid = pid
        super().__init__("MOUTAI_PROCESS_SMOKE_CLEANUP_UNCONFIRMED")


@pytest.mark.parametrize("mode,expected_exit", [("blocked", 124), ("return-zero", 0)])
def test_original_bootstrap_native_watchdog_and_flush_exit(mode, expected_exit):
    assert BOOTSTRAP.is_file()
    interpreter = str(Path(sys._base_executable).resolve())
    packages = str(Path(sysconfig.get_path("purelib")).resolve())
    environment = {
        key: value
        for key, value in os.environ.items()
        if key.lower() in {"systemroot", "windir", "temp", "tmp", "lang", "lc_all"}
    }
    environment["PYTHONIOENCODING"] = "utf-8"
    started_at = datetime.now(UTC).isoformat()
    started = time.monotonic()
    deadline = started + WORK_SECONDS
    process = None
    timed_out = forced_cleanup = False
    with tempfile.TemporaryFile(mode="w+b") as output, tempfile.TemporaryFile(mode="w+b") as errors:
        try:
            process = subprocess.Popen(
                [
                    interpreter,
                    "-I",
                    "-S",
                    "-X",
                    "utf8",
                    "-c",
                    CHILD_CODE,
                    str(BOOTSTRAP),
                    packages,
                    mode,
                    str(deadline),
                ],
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=errors,
                env=environment,
                close_fds=True,
                shell=False,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
            try:
                process.wait(timeout=WAIT_SECONDS)
            except subprocess.TimeoutExpired:
                timed_out = True
        finally:
            if process is not None and process.poll() is None:
                forced_cleanup = True
                try:
                    process.kill()
                    process.wait(timeout=CLEANUP_SECONDS)
                except BaseException:
                    if process.poll() is None:
                        raise CleanupUnconfirmed(process.pid) from None
            if process is not None and type(process.poll()) is not int:
                raise CleanupUnconfirmed(process.pid)
        finished_at = datetime.now(UTC).isoformat()
        elapsed = time.monotonic() - started
        output.seek(0)
        errors.seek(0)
        raw, stderr = output.read(4097), errors.read(4097)
        assert process is not None
        print(
            json.dumps(
                {
                    "contract": "moutai-announcement-process-smoke/v1",
                    "mode": mode,
                    "pid": process.pid,
                    "started_at": started_at,
                    "finished_at": finished_at,
                    "original_monotonic_deadline": deadline,
                    "work_seconds": WORK_SECONDS,
                    "parent_wait_seconds": WAIT_SECONDS,
                    "elapsed_seconds": elapsed,
                    "native_exit_code": process.returncode,
                    "native_exit_confirmed": type(process.poll()) is int,
                    "parent_timeout": timed_out,
                    "forced_cleanup": forced_cleanup,
                    "stdout_bytes": len(raw),
                    "stdout_sha256": hashlib.sha256(raw).hexdigest(),
                    "stderr_bytes": len(stderr),
                    "stderr_sha256": hashlib.sha256(stderr).hexdigest(),
                },
                sort_keys=True,
            )
        )
        assert not timed_out and not forced_cleanup
        assert process.returncode == expected_exit
        assert len(raw) <= 4096 and stderr == b""
        assert json.loads(raw) == {
            "contract": "moutai-owned-fake-child/v1",
            "mode": mode,
            "deadline": deadline,
        }
        if mode == "blocked":
            assert elapsed >= WORK_SECONDS
