"""Real dependency import in a fresh interpreter, never migration or database IO."""

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CHILD = r"""
import importlib
import json
import logging
import sys

attempts = []

def audit(name, args):
    if name in {'socket.connect', 'socket.getaddrinfo', 'subprocess.Popen', 'os.system'}:
        attempts.append('outside_io')
        raise RuntimeError('MIGRATION_IMPORT_OUTSIDE_IO_REJECTED')

sys.addaudithook(audit)

from laicai.platform import migrate

initially_unloaded = all(getattr(migrate, name) is None for name in migrate._RUNTIME)
hooks = (sys.excepthook, sys.unraisablehook)
handlers = tuple(logging.getLogger().handlers)
phase = 'load_runtime'
imported = importlib.import_module
dependencies = {package: name for name, (package, _) in migrate._RUNTIME.items()}

def observed_import(name, package=None):
    global phase
    if name in dependencies:
        phase = 'import_' + dependencies[name]
    return imported(name, package)

importlib.import_module = observed_import
try:
    migrate._load_runtime()
    phase = 'capability_checks'
    original = {name: getattr(migrate, name) for name in migrate._RUNTIME}
    checks = {
        'psycopg_connect': callable(migrate.psycopg.connect),
        'alembic_upgrade': callable(migrate.command.upgrade),
        'config_factory': callable(migrate.Config),
        'schema_manager_factory': callable(migrate.SchemaManager),
        'schema_sql': callable(migrate.SchemaManager.get_schema),
        'settings_factory': callable(migrate.Settings),
    }
    phase = 'module_identity'
    modules = {
        'psycopg': migrate.psycopg.__name__,
        'command': migrate.command.__name__,
        'Config': migrate.Config.__module__,
        'SchemaManager': migrate.SchemaManager.__module__,
        'Settings': migrate.Settings.__module__,
    }
    phase = 'idempotent_load'
    migrate._load_runtime()
    result = {
        'status': 'loaded',
        'initially_unloaded': initially_unloaded,
        'checks': checks,
        'modules': modules,
        'same_objects': all(getattr(migrate, name) is item for name, item in original.items()),
        'logging_unchanged': (
            hooks == (sys.excepthook, sys.unraisablehook)
            and handlers == tuple(logging.getLogger().handlers)
        ),
        'outside_io_attempts': attempts,
    }
except BaseException as error:
    kind = 'IMPORT_ERROR' if isinstance(error, ImportError) else (
        'ATTRIBUTE_ERROR' if isinstance(error, AttributeError) else 'OTHER'
    )
    print(json.dumps({'status': 'unavailable', 'phase': phase, 'kind': kind,
                      'outside_io_attempts': attempts}))
    raise SystemExit(1) from None
finally:
    importlib.import_module = imported
print(json.dumps(result, sort_keys=True))
"""


def test_real_migration_runtime_resolves_every_entry_point_without_configuration(tmp_path):
    # Isolated admission envelope; PATH contains only fixed OS/interpreter
    # directories for driver DLLs, never inherited application/preload paths.
    environment = {
        key: os.environ[key] for key in ("SYSTEMROOT", "WINDIR", "TEMP", "TMP") if key in os.environ
    }
    environment.update(
        PYTHONPATH=str(ROOT / "backend/src"),
        PYTHONIOENCODING="utf-8",
        PYTHONNOUSERSITE="1",
    )
    if sys.platform == "win32":
        system_root = Path(os.environ["SYSTEMROOT"])
        directories = (system_root / "System32", system_root, Path(sys.executable).parent)
    else:
        directories = (Path("/usr/bin"), Path("/bin"), Path(sys.executable).parent)
    environment["PATH"] = os.pathsep.join(str(path) for path in directories)
    result = subprocess.run(
        [sys.executable, "-c", CHILD],
        cwd=tmp_path,
        env=environment,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=15,
        check=False,
        creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
    )
    assert result.returncode == 0
    assert result.stderr == ""
    assert json.loads(result.stdout) == {
        "status": "loaded",
        "initially_unloaded": True,
        "checks": {
            "psycopg_connect": True,
            "alembic_upgrade": True,
            "config_factory": True,
            "schema_manager_factory": True,
            "schema_sql": True,
            "settings_factory": True,
        },
        "modules": {
            "psycopg": "psycopg",
            "command": "alembic.command",
            "Config": "alembic.config",
            "SchemaManager": "procrastinate.schema",
            "Settings": "laicai.platform.config",
        },
        "same_objects": True,
        "logging_unchanged": True,
        "outside_io_attempts": [],
    }
