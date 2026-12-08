"""CLI-only owned TEST provider bootstrap for the unchanged API or Worker.

This is deliberately a test entry point. It never changes production clocks,
intervals, writers, approvals for real identities, or process-stop semantics.
"""

import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def document(path):
    assert path.is_absolute() and path.is_file() and path.stat().st_nlink == 1
    assert not any(item.is_symlink() or item.is_junction() for item in (path, *path.parents))
    before = path.stat()
    assert 0 < before.st_size <= 2 * 1024 * 1024
    with path.open("rb") as stream:
        raw = stream.read(2 * 1024 * 1024 + 1)
    after = path.stat()
    assert (before.st_ino, before.st_size, before.st_mtime_ns) == (
        after.st_ino,
        after.st_size,
        after.st_mtime_ns,
    )
    assert 0 < len(raw) <= 2 * 1024 * 1024

    def pairs(items):
        value = {}
        for key, item in items:
            assert key not in value
            value[key] = item
        return value

    def reject(_):
        raise ValueError("TEST_DESCRIPTOR_INVALID")

    return json.loads(raw, object_pairs_hook=pairs, parse_constant=reject), hashlib.sha256(
        raw
    ).hexdigest()


def install(path):
    assert os.environ.get("LAICAI_FORWARD_V8_NATURAL_TEST") == "1"
    assert os.environ.get("LAICAI_E2E_DATABASE_ISOLATED") == "1"
    directory = path.parent
    assert directory.parent == (ROOT / ".local").resolve()
    assert re.fullmatch(r"test-forward-v8-natural-[0-9a-f]{32}", directory.name)
    value, _ = document(path)
    assert set(value) == {
        "contract",
        "directory",
        "identity",
        "instrument_id",
        "source_fingerprint",
        "packet",
        "packet_sha256",
        "empty_actions",
        "empty_actions_sha256",
    }
    assert value["contract"] == "forward-v8-natural-child-input/v1"
    assert value["directory"] == str(directory)
    token = directory.name.removeprefix("test-forward-v8-natural-")
    expected_name = "laicai_test_forward_v8_natural_" + token
    assert value["instrument_id"] == "TEST:NATURAL" + token.upper()
    identity = value["identity"]
    assert set(identity) == {"database", "oid", "owner", "owner_oid", "marker", "system_identifier"}
    assert identity["database"] == expected_name and identity["owner"] == "laicai"
    assert identity["marker"] == "laicai-forward-v8-natural-owner:" + token
    assert all(type(identity[key]) is int and identity[key] > 0 for key in ("oid", "owner_oid"))
    from sqlalchemy import text

    from laicai.platform.config import Settings
    from laicai.platform.database import create_database_engine
    from laicai.platform.health import SCHEMA_REVISION
    from laicai.platform.local_control import dispose_checked
    from laicai.platform.runtime_identity import source_fingerprint

    config = Settings()
    assert source_fingerprint() == value["source_fingerprint"]
    engine = create_database_engine(config)
    try:
        assert engine.url.database == expected_name and engine.url.host == "127.0.0.1"
        assert engine.url.port == 15432 and not engine.url.query
        with engine.connect() as connection:
            connection.execute(text("SET TRANSACTION READ ONLY"))
            row = connection.execute(
                text(
                    "SELECT current_database(),d.oid,r.rolname,d.datdba,"
                    "shobj_description(d.oid,'pg_database'),"
                    "(pg_control_system()).system_identifier::text "
                    "FROM pg_database d JOIN pg_roles r ON r.oid=d.datdba "
                    "WHERE d.datname=current_database()"
                )
            ).one()
            assert tuple(row) == tuple(
                identity[key]
                for key in ("database", "oid", "owner", "owner_oid", "marker", "system_identifier")
            )
            assert (
                connection.scalar(text("SELECT version_num FROM alembic_version"))
                == SCHEMA_REVISION
                == "0046_forward_simulation"
            )
    finally:
        dispose_checked(engine)
    from forward_v8_natural_fixture import (
        empty_actions_from_payload,
        packet_from_payload,
        provider_bindings,
    )

    from laicai.execution import (
        benchmark_sources,
        corporate_sources,
        readiness_service,
        resume_gate,
    )

    assert re.fullmatch(r"phase[12]-source\.json", value["packet"])
    assert re.fullmatch(r"phase[12]-empty-actions\.json", value["empty_actions"])
    payload, digest = document(directory / value["packet"])
    assert digest == value["packet_sha256"]
    packet = packet_from_payload(payload)
    assert packet.request.instrument_id == value["instrument_id"]
    assert packet.request.data_mode == "fixture" and packet.request.test_scope is True
    empty_payload, empty_digest = document(directory / value["empty_actions"])
    assert empty_digest == value["empty_actions_sha256"]
    empty = empty_actions_from_payload(empty_payload)
    bindings = provider_bindings(packet, empty)
    readiness_service.READINESS_PROVIDERS = bindings.readiness
    readiness_service.TRUSTED_REGISTRY = bindings.registry
    resume_gate.PROVIDERS = bindings.resume
    resume_gate.TRUSTED_REGISTRY = bindings.registry
    benchmark_sources.PROVIDERS = bindings.benchmark
    benchmark_sources.TRUSTED_REGISTRY = bindings.registry
    corporate_sources.PROVIDERS = bindings.corporate
    corporate_sources.TRUSTED_REGISTRY = bindings.corporate_registry
    corporate_sources.FINALIZATION_APPROVALS = bindings.finalization_approvals


def install_registered_test_selector():
    """Select the existing TEST scan contract only after owned-target admission."""
    if (
        os.environ.get("LAICAI_FORWARD_V8_NATURAL_TEST") != "1"
        or os.environ.get("LAICAI_E2E_DATABASE_ISOLATED") != "1"
    ):
        raise RuntimeError("TEST_BOOTSTRAP_FLAGS_REQUIRED")
    from laicai import worker
    from laicai.research.strategies.registered_observation_jobs import scan

    def selected(engine, task, *, mode="real", now=None, limit=100):
        if mode != "real":
            raise RuntimeError("TEST_BOOTSTRAP_ORIGINAL_SCAN_MODE_CHANGED")
        return scan(engine, task, mode="fixture", now=now, limit=limit)

    worker.scan_registered = selected


def main():
    from laicai.platform.safe_logging import configure_safe_logging

    configure_safe_logging()
    if sys.flags.optimize:
        raise RuntimeError("TEST_BOOTSTRAP_REQUIRES_ASSERTIONS")
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("kind", choices=("api", "worker"))
    parser.add_argument("--input", type=Path, required=True)
    args, remainder = parser.parse_known_args()
    install(args.input.resolve(strict=True))
    if args.kind == "worker":
        install_registered_test_selector()
    sys.argv = [sys.argv[0], *remainder]
    if args.kind == "api":
        from laicai.server import main as launch
    else:
        from laicai.worker import main as launch
    launch()


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except BaseException:
        raise SystemExit("FORWARD_V8_NATURAL_CHILD_UNCONFIRMED") from None
