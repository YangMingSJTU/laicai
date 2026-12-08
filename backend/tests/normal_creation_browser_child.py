"""New current0048 TEST-only API bootstrap; import is inert.

The controller owns all resources and records original native/lifespan outcomes.
This launcher admits one newly owned target, installs only fixed TEST readiness,
resume and benchmark mappings, and delegates unchanged to laicai.server.main.
There is deliberately no Worker mode or financial finalization authority.
"""

import argparse
import hashlib
import json
import os
import stat
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CAP = 2 * 1024 * 1024
HELPERS = (
    "backend/tests/normal_creation_browser_fixture.py",
    "backend/tests/normal_creation_browser_child.py",
    "backend/tests/forward_v8_natural_fixture.py",
    "backend/tests/resume_fixtures.py",
    "backend/tests/current_schema_restore_checks.py",
    "backend/tests/current_worker_restore_checks.py",
    "backend/tests/restore_test_support.py",
    "scripts/verify_restore.py",
)


def _require(condition):
    if not condition:
        raise ValueError("NORMAL_CREATION_BROWSER_CHILD_INPUT_INVALID")


def file_bytes(path):
    """Explicit stable bounded read, including hard-link and ancestor checks."""
    _require(type(path) is Path or isinstance(path, Path))
    _require(path.is_absolute() and path.is_file())
    _require(not any(item.is_symlink() or item.is_junction() for item in (path, *path.parents)))
    before = path.stat()
    _require(stat.S_ISREG(before.st_mode) and before.st_nlink == 1 and 0 < before.st_size <= CAP)
    with path.open("rb") as stream:
        raw = stream.read(CAP + 1)
        opened = os.fstat(stream.fileno())
    after = path.stat()

    def identity(info):
        return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns

    _require(identity(before) == identity(opened) == identity(after) and len(raw) == before.st_size)
    return raw


def document(path):
    raw = file_bytes(path)

    def pairs(items):
        value = {}
        for key, item in items:
            _require(key not in value)
            value[key] = item
        return value

    def reject(_):
        raise ValueError("NORMAL_CREATION_BROWSER_CHILD_INPUT_INVALID")

    return json.loads(raw, object_pairs_hook=pairs, parse_constant=reject)


def helper_fingerprints():
    return {
        relative: hashlib.sha256(file_bytes(ROOT / relative)).hexdigest() for relative in HELPERS
    }


def _control_binding(prepared, *, source_fingerprint, database_target_fingerprint):
    """Reopen the normal private ticket; never create/adopt a case-local control."""
    from laicai.platform import local_control as control

    _require(
        type(prepared) is dict
        and set(prepared)
        == {
            "contract",
            "control_directory",
            "launch_id",
            "launch_sha256",
        }
    )
    _require(prepared["contract"] == control.PREPARED)
    directory, launch, digest = control._launch(Path(prepared["control_directory"]))
    _require(
        str(directory) == prepared["control_directory"]
        and launch["launch_id"] == prepared["launch_id"]
    )
    _require(digest == prepared["launch_sha256"])
    _require(launch["host"] == "127.0.0.1" and launch["port"] == 28061)
    _require(launch["expected"]["schema_revision"] == "0048_stock_share_evidence")
    _require(launch["expected"]["source_fingerprint"] == source_fingerprint)
    _require(launch["expected"]["database_target_fingerprint"] == database_target_fingerprint)
    return {"prepared": dict(prepared), "launch": launch}


def descriptor(
    prepared, *, directory, source_fingerprint, database_target_fingerprint, control_prepared
):
    """Pure descriptor construction except explicit stable source-file reads.

    Root writes these returned bytes once, before starting the normal API. This
    does not create files, connect, launch resources, or confer stop authority.
    """
    from normal_creation_browser_fixture import CHILD_CONTRACT, Prepared, admit_prepared

    _require(type(prepared) is Prepared)
    value = prepared.payload()
    admit_prepared(value)
    expected = ROOT / ".local" / ("test-normal-creation-browser-" + value["token"])
    _require(directory == expected.absolute())
    import re

    _require(
        all(
            type(item) is str and re.fullmatch(r"[0-9a-f]{64}", item) is not None
            for item in (source_fingerprint, database_target_fingerprint)
        )
    )
    return {
        "contract": CHILD_CONTRACT,
        "directory": str(directory),
        "source_fingerprint": source_fingerprint,
        "database_target_fingerprint": database_target_fingerprint,
        "control": _control_binding(
            control_prepared,
            source_fingerprint=source_fingerprint,
            database_target_fingerprint=database_target_fingerprint,
        ),
        "helpers": helper_fingerprints(),
        "prepared": value,
    }


def install(path, *, control_directory, host, port):
    from normal_creation_browser_fixture import (
        CHILD_CONTRACT,
        _catalog,
        admit_prepared,
        require_remaining,
        require_settings,
        require_target,
        sha256,
    )
    from sqlalchemy import text

    from laicai.execution import (
        benchmark_sources,
        corporate_sources,
        readiness_service,
        resume_gate,
    )
    from laicai.platform.config import Settings
    from laicai.platform.database import create_database_engine
    from laicai.platform.local_control import dispose_checked
    from laicai.platform.runtime_identity import database_target_fingerprint, source_fingerprint

    # Do not resolve away a symlink/junction before file_bytes checks ancestors.
    _require(path.is_absolute() and path.name == "child-input.json")
    value = document(path)
    _require(
        type(value) is dict
        and set(value)
        == {
            "contract",
            "directory",
            "source_fingerprint",
            "database_target_fingerprint",
            "control",
            "helpers",
            "prepared",
        }
    )
    _require(value["contract"] == CHILD_CONTRACT and value["directory"] == str(path.parent))
    identity, packets, bindings = admit_prepared(value["prepared"])
    token = value["prepared"]["token"]
    _require(path.parent == ROOT / ".local" / ("test-normal-creation-browser-" + token))
    _require(value["helpers"] == helper_fingerprints())
    config = Settings()
    require_settings(config, token, identity)
    _require(source_fingerprint() == value["source_fingerprint"])
    _require(database_target_fingerprint(config) == value["database_target_fingerprint"])
    _require(type(value["control"]) is dict and set(value["control"]) == {"prepared", "launch"})
    _require(
        value["control"]
        == _control_binding(
            value["control"]["prepared"],
            source_fingerprint=value["source_fingerprint"],
            database_target_fingerprint=value["database_target_fingerprint"],
        )
    )
    _require(
        (host, port) == (value["control"]["launch"]["host"], value["control"]["launch"]["port"])
    )
    _require(control_directory == Path(value["control"]["prepared"]["control_directory"]))
    require_remaining(value["prepared"])
    # Fresh child only. Never preserve or overwrite an unrelated installed map.
    _require(
        not readiness_service.READINESS_PROVIDERS
        and not resume_gate.PROVIDERS
        and not benchmark_sources.PROVIDERS
    )
    _require(
        not readiness_service.TRUSTED_REGISTRY.approvals
        and not readiness_service.TRUSTED_REGISTRY.known_cases
    )
    _require(
        not resume_gate.TRUSTED_REGISTRY.approvals and not resume_gate.TRUSTED_REGISTRY.known_cases
    )
    _require(
        not benchmark_sources.TRUSTED_REGISTRY.approvals
        and not benchmark_sources.TRUSTED_REGISTRY.known_cases
    )
    _require(not corporate_sources.PROVIDERS and not corporate_sources.FINALIZATION_APPROVALS)
    _require(
        not corporate_sources.TRUSTED_REGISTRY.approvals
        and not corporate_sources.TRUSTED_REGISTRY.known_cases
    )
    engine = create_database_engine(config)
    primary = None
    try:
        with engine.connect() as connection, connection.begin():
            connection.execute(text("SET TRANSACTION READ ONLY"))
            require_target(connection, identity)
        _require(sha256(_catalog(engine)) == value["prepared"]["baseline_sha256"])
    except BaseException as error:
        primary = error
    finally:
        # A failed close remains unknown. Never turn that into a successful start.
        try:
            returned = engine.pool.checkedout() == 0
            disposed = dispose_checked(engine) is True
            clean = returned and disposed
        except BaseException:
            clean = False
        if not clean and primary is None:
            primary = ValueError("NORMAL_CREATION_BROWSER_CHILD_POOL_UNCONFIRMED")
    if primary is not None:
        raise primary from None
    require_remaining(value["prepared"])
    _require(
        value["helpers"] == helper_fingerprints()
        and source_fingerprint() == value["source_fingerprint"]
    )
    readiness_service.READINESS_PROVIDERS = bindings.readiness
    readiness_service.TRUSTED_REGISTRY = bindings.registry
    resume_gate.PROVIDERS = bindings.resume
    resume_gate.TRUSTED_REGISTRY = bindings.registry
    benchmark_sources.PROVIDERS = bindings.benchmark
    benchmark_sources.TRUSTED_REGISTRY = bindings.registry
    # Corporate providers/approvals and every real-source/monitor/auth gate stay
    # original. No Worker import, selector, clock replacement or network stub.
    return tuple(
        {
            key: item[key]
            for key in ("project", "viewport_width", "instrument_id", "release_id", "draft_id")
        }
        for item in value["prepared"]["scenarios"]
    )


class _Parser(argparse.ArgumentParser):
    def error(self, _message):
        raise SystemExit("NORMAL_CREATION_BROWSER_CHILD_ARGUMENTS_INVALID")


def main():
    from laicai.platform.safe_logging import configure_safe_logging

    configure_safe_logging()
    parser = _Parser(allow_abbrev=False)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--host", choices=("127.0.0.1",), required=True)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--control-directory", type=Path, required=True)
    args = parser.parse_args()
    _require(1024 <= args.port <= 65535 and args.port not in {8000, 15432, 5173})
    _require(args.control_directory.is_absolute())
    install(args.input, control_directory=args.control_directory, host=args.host, port=args.port)
    sys.argv = [
        sys.argv[0],
        "--host",
        args.host,
        "--port",
        str(args.port),
        "--control-directory",
        str(args.control_directory),
    ]
    from laicai.server import main as launch

    launch()


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except BaseException:
        raise SystemExit("NORMAL_CREATION_BROWSER_CHILD_UNCONFIRMED") from None
