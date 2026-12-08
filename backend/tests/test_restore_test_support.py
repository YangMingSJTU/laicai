"""Offline CI import regression: collect integration tests without running them."""

import os
import subprocess
import sys
from pathlib import Path

from restore_test_support import fingerprint

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"


def test_fingerprint_is_loaded_from_the_shared_script_not_a_copied_algorithm():
    assert callable(fingerprint)
    expected = ROOT / "scripts" / "verify_restore.py"
    assert Path(fingerprint.__code__.co_filename).resolve() == expected
    assert fingerprint.__module__ == "laicai_restore_verification"


def test_source_inventory_collection_from_backend_needs_no_repository_pythonpath():
    environment = {
        key: value
        for key, value in os.environ.items()
        if key.upper()
        in {
            "PATH",
            "SYSTEMROOT",
            "WINDIR",
            "COMSPEC",
            "PATHEXT",
            "TEMP",
            "TMP",
            "USERPROFILE",
            "LOCALAPPDATA",
            "APPDATA",
            "LANG",
            "LC_ALL",
        }
    }
    environment.update(
        PYTHONPATH=os.pathsep.join(str(BACKEND / directory) for directory in ("src", "tests")),
        PYTHONNOUSERSITE="1",
        PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
    )
    code = """
import os
import socket
import sys
from pathlib import Path

backend = Path.cwd().resolve()
assert backend.name == 'backend'
assert os.environ['PYTHONPATH'].split(os.pathsep) == [
    str(backend / 'src'), str(backend / 'tests')
]
assert backend.parent not in [Path(entry).resolve() for entry in sys.path]
paths_before = list(sys.path)
import restore_test_support
assert sys.path == paths_before

def offline_only(*args, **kwargs):
    raise AssertionError('OFFLINE_COLLECTION_NETWORK_ATTEMPT')

socket.create_connection = offline_only
socket.socket.connect = offline_only
socket.socket.connect_ex = offline_only
import pytest
raise SystemExit(pytest.main([
    '--collect-only', '-q', '-p', 'no:cacheprovider',
    'tests/test_source_inventory_live.py',
    'tests/test_source_inventory_postgres.py',
]))
"""
    collected = subprocess.run(
        [sys.executable, "-c", code],
        cwd=BACKEND,
        env=environment,
        capture_output=True,
        text=True,
        timeout=30,
        creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
    )
    assert collected.returncode == 0, collected.stdout + collected.stderr
    assert "test_existing_real_snapshots_have_identical_read_only_inventory_after_restore" in (
        collected.stdout
    )
    assert "test_inventory_loader_cannot_write_and_reads_one_repeatable_database_snapshot" in (
        collected.stdout
    )
    assert "2 tests collected" in collected.stdout
