"""Opt-in dump/owned restore28/normal upgrade29, preserving the retained source.

No source upgrade, seed, Worker/API process, provider or immutable-trigger bypass.
Old 45-table artifacts remain unchanged; only the disposable clone reaches29.
"""

import os
from copy import deepcopy
from hashlib import sha256

import accept_current_account_chain as chain
import incident_restore_support as support
import pytest
from accept_account_matrix import fingerprint
from sqlalchemy import event
from sqlalchemy.orm import Session

from laicai.execution import replay
from laicai.platform.database import create_database_engine
from laicai.platform.health import database_health

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(flag) != "1" for flag in support.FLAGS),
        reason="Explicit incident upgrade and isolated source flags required",
    ),
]


def _exports_on_clone(engine, item):
    chain.provider_free()
    before = fingerprint(engine)
    copied = deepcopy(item)

    def guard(_connection, _cursor, statement, *_args):
        normalized = " ".join(statement.upper().split())
        # Frozen financial exports retain their original SELECT FOR UPDATE
        # semantics. They run only on the clone, never on the retained source.
        assert normalized.startswith(("SELECT ", "SHOW "))

    event.listen(engine, "before_cursor_execute", guard)
    try:
        with Session(engine, autoflush=False) as session, session.begin():
            result = chain.exports(session, copied)
    finally:
        event.remove(engine, "before_cursor_execute", guard)
    assert result == item["export_hashes"] and copied == item
    assert fingerprint(engine) == before
    assert set(result) == {"strategy", "comparison"}
    assert all(set(value) == {"json", "csv"} for value in result.values())
    return result


def _acceptance(tmp_path, progress, evidence):
    settings = support.source_settings()
    source = create_database_engine(settings)
    artifacts = {path: path.read_bytes() for path in (chain.MANIFEST, chain.BASELINE)}
    try:
        progress["stage"] = "source-original-0028-baseline"
        manifest = chain.validate_manifest(chain.read_json(chain.MANIFEST))
        baseline = chain.read_json(chain.BASELINE)
        assert replay.digest(baseline) == manifest["fingerprint"]
        original = fingerprint(source)
        assert original == baseline and len(original) - 1 == 45
        revision, source_catalog = support.catalog_snapshot(source)
        assert revision == [support.FROM]
        assert original["schema"]["trigger_count"] == 44
        # Current-code health must reject the old schema, never be monkeypatched.
        assert database_health(source).status == "schema_pending"
        try:
            progress["stage"] = "dump-owned-restore"
            archive = tmp_path / "incident-upgrade-source-0028.dump"
            with support.restored_database(settings, archive) as lease:
                assert lease.name != support.SOURCE
                engine = create_database_engine(lease.settings)
                try:
                    progress["stage"] = "restored-0028-exact-copy"
                    restored = fingerprint(engine)
                    assert restored == original
                    revision, before_catalog = support.catalog_snapshot(engine)
                    assert revision == [support.FROM] and before_catalog == source_catalog
                    assert database_health(engine).status == "schema_pending"
                    prior_exports = _exports_on_clone(engine, manifest["items"][0])
                    assert fingerprint(source) == original

                    progress["stage"] = "normal-owned-0029-upgrade"
                    engine.dispose()
                    support.upgrade(lease)
                    revision, after_catalog = support.catalog_snapshot(engine)
                    assert revision == [support.TO]
                    after = fingerprint(engine)
                    support.verify_rows(restored, after)
                    support.verify_delta(before_catalog, after_catalog)
                    assert len(after) - 1 == 47
                    assert after["schema"]["trigger_count"] == 49
                    assert database_health(engine).status == "ready"
                    assert _exports_on_clone(engine, manifest["items"][0]) == prior_exports
                    assert fingerprint(engine) == after
                    progress["stage"] = "upgraded-original-content-and-exports-preserved"
                    assert fingerprint(source) == original
                    assert all(path.read_bytes() == content for path, content in artifacts.items())
                finally:
                    engine.dispose()
            assert archive.is_file() and archive.stat().st_size > 0
            evidence.update(
                source_revision=support.FROM,
                restored_revision=support.TO,
                original_tables=45,
                upgraded_tables=47,
                original_triggers=44,
                upgraded_triggers=49,
                financial_exports_preserved=4,
                backup_bytes=archive.stat().st_size,
                backup_sha256=sha256(archive.read_bytes()).hexdigest(),
                owned_cleanup="verified",
            )
        finally:
            previous = progress["stage"]
            progress["stage"] = "source-final-preservation"
            assert fingerprint(source) == original
            assert all(path.read_bytes() == content for path, content in artifacts.items())
            progress["stage"] = previous
    finally:
        source.dispose()


def test_owned_restore_and_upgrade_preserve_original_tables_protections_and_four_exports(
    tmp_path, record_testsuite_property
):
    # Private process/driver errors are collapsed to a controlled phase, never
    # an exception repr, conninfo, subprocess environment or URL.
    progress = {"stage": "explicit-source-guard"}
    evidence = {}
    failed_stage = None
    try:
        _acceptance(tmp_path, progress, evidence)
    except Exception:
        failed_stage = progress["stage"]
    if failed_stage is not None:
        pytest.fail("INCIDENT_UPGRADE_ACCEPTANCE_FAILED: " + failed_stage, pytrace=False)
    for key, value in evidence.items():
        record_testsuite_property(key, value)
