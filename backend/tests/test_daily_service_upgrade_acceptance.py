"""Pure safety tests for the finite audit CLI; never connect or operate PostgreSQL."""

import json
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock

import accept_daily_service_upgrade as audit
import pytest
from sqlalchemy.engine import make_url


@pytest.fixture
def isolated(monkeypatch, tmp_path):
    monkeypatch.setenv("LAICAI_DAILY_UPGRADE_AUDIT", "1")
    for name in ("CAPTURE", "RESTORE_CHECK", "VERIFIED"):
        monkeypatch.setattr(audit, name, tmp_path / getattr(audit, name).name)
    engine = SimpleNamespace(
        url=make_url(f"postgresql+psycopg://laicai:private-token@127.0.0.1:15432/{audit.DATABASE}"),
        dispose=Mock(),
    )
    baseline = {
        "contract": audit.preservation.CONTRACT,
        "database": audit.DATABASE,
        "schema_revision": audit.preservation.FROM_REVISION,
        "catalog": dict.fromkeys(audit.preservation.CATALOG_SQL, {}),
        "rows": {"old_table": {"count": 1, "sha256": "a" * 64}},
    }
    full = {"schema": {"sha256": "b" * 64}, "alembic_version": {"count": 1, "sha256": "c" * 64}}
    monkeypatch.setattr(audit.preservation, "capture", Mock(return_value=baseline))
    monkeypatch.setattr(audit, "read_fingerprint", Mock(return_value=full))
    return engine, baseline, full


def test_capture_is_exclusive_and_contains_only_baseline_and_hashed_rows(isolated):
    engine, baseline, full = isolated
    audit.capture(engine)
    saved = audit.read_capture()
    assert saved["baseline"] == baseline and saved["fingerprint"] == full
    assert "private-token" not in audit.CAPTURE.read_text()
    with pytest.raises(FileExistsError):
        audit.capture(engine)
    assert audit.read_capture() == saved


@pytest.mark.parametrize(
    "change",
    [
        {"drivername": "postgresql"},
        {"host": "localhost"},
        {"port": 15433},
        {"username": "postgres"},
        {"database": "laicai_test_daily_upgrade_preflight20261011"},
        {"query": {"host": "elsewhere"}},
        {"query": {"sslmode": "disable"}},
    ],
)
def test_url_guard_refuses_non_exact_targets_without_connecting(isolated, change):
    engine, _, _ = isolated
    engine.url = engine.url.set(**change)
    with pytest.raises(audit.AuditRejected, match="EXACT_TARGET_REQUIRED"):
        audit.capture(engine)
    audit.preservation.capture.assert_not_called()


def test_explicit_flag_and_actual_database_user_host_port_are_required(isolated, monkeypatch):
    engine, _, _ = isolated
    monkeypatch.delenv("LAICAI_DAILY_UPGRADE_AUDIT")
    with pytest.raises(audit.AuditRejected, match="EXPLICIT_AUDIT_REQUIRED"):
        audit.capture(engine)
    for identity in [
        (audit.RESTORE_DATABASE, "laicai", "127.0.0.1", 15432),
        (audit.DATABASE, "postgres", "127.0.0.1", 15432),
        (audit.DATABASE, "laicai", "127.0.0.2", 15432),
        (audit.DATABASE, "laicai", "127.0.0.1", 5432),
    ]:
        connection = Mock()
        connection.execute.return_value.one.return_value = identity
        with pytest.raises(audit.AuditRejected, match="CONNECTED_IDENTITY_MISMATCH"):
            audit.connected_identity(connection, audit.DATABASE)


def test_restore_matches_saved_full_fingerprint_and_still_stopped_source(isolated):
    engine, _, _ = isolated
    audit.capture(engine)
    restored = SimpleNamespace(url=engine.url.set(database=audit.RESTORE_DATABASE))
    result = audit.restore_check(engine, restored)
    assert result["complete_fingerprint_equal"] is True and result["source_unchanged"] is True
    assert audit.RESTORE_CHECK.exists()


@pytest.mark.parametrize("changed", ["source", "restore", "source-after"])
def test_any_fingerprint_change_refuses_restore_evidence(isolated, changed):
    engine, _, full = isolated
    audit.capture(engine)
    different = {**full, "unexpected": {"count": 1, "sha256": "d" * 64}}
    reads = [full, full, full]
    reads[{"source": 0, "restore": 1, "source-after": 2}[changed]] = different
    audit.read_fingerprint.side_effect = reads
    with pytest.raises(audit.AuditRejected, match="CHANGED|MISMATCH"):
        audit.restore_check(
            engine, SimpleNamespace(url=engine.url.set(database=audit.RESTORE_DATABASE))
        )
    assert not audit.RESTORE_CHECK.exists()


def test_source_baseline_change_refuses_restore_and_capture(isolated):
    engine, baseline, _ = isolated
    audit.capture(engine)
    altered = deepcopy(baseline)
    altered["rows"]["old_table"]["count"] = 2
    audit.preservation.capture.return_value = altered
    with pytest.raises(audit.AuditRejected, match="STOPPED_SOURCE_CHANGED"):
        audit.restore_check(
            engine, SimpleNamespace(url=engine.url.set(database=audit.RESTORE_DATABASE))
        )


def test_verify_reuses_reviewed_preservation_and_emits_a_compact_summary(isolated, monkeypatch):
    engine, baseline, _ = isolated
    audit.capture(engine)
    checked = {
        "verified": True,
        "from_revision": audit.preservation.FROM_REVISION,
        "to_revision": audit.preservation.TO_REVISION,
        "preserved_tables": 41,
        "added_tables": sorted(audit.preservation.NEW_TABLES),
        "trigger_count": 44,
        "catalog_sha256": "e" * 64,
        "extra_private": "private-token",
    }
    verify = Mock(return_value=checked)
    monkeypatch.setattr(audit.preservation, "verify", verify)
    result = audit.verify(engine)
    verify.assert_called_once_with(engine, baseline)
    assert result["stable_during_verification"] is True
    assert "private-token" not in audit.VERIFIED.read_text()


def test_tampered_capture_is_rejected_before_verification(isolated):
    engine, _, _ = isolated
    audit.capture(engine)
    saved = json.loads(audit.CAPTURE.read_text())
    saved["baseline"]["rows"]["old_table"]["count"] = 99
    audit.CAPTURE.write_text(json.dumps(saved))
    with pytest.raises(audit.AuditRejected, match="CAPTURE_INVALID"):
        audit.verify(engine)
    assert not audit.VERIFIED.exists()


@pytest.mark.parametrize("args", [["private-token"], ["capture", "private-token"]])
def test_invalid_cli_arguments_never_echo_arbitrary_input(args, capsys):
    assert audit.main(args) == 1
    captured = capsys.readouterr()
    assert "INVALID_ARGUMENTS" in captured.err
    assert "private-token" not in captured.out + captured.err


def test_driver_failures_and_cleanup_errors_never_emit_raw_diagnostics(
    isolated, monkeypatch, capsys
):
    engine, _, _ = isolated
    engine.dispose.side_effect = RuntimeError("private-token")
    monkeypatch.setattr(audit, "Settings", Mock(return_value=SimpleNamespace()))
    monkeypatch.setattr(audit, "create_database_engine", Mock(return_value=engine))
    audit.preservation.capture.side_effect = RuntimeError("postgresql://private-token")
    assert audit.main(["capture"]) == 1
    output = capsys.readouterr()
    assert "DAILY_CUTOVER_AUDIT_FAILED" in output.err
    assert "private-token" not in output.out + output.err
    engine.dispose.assert_called_once()


def test_existing_artifact_or_missing_capture_never_creates_a_database(
    isolated, monkeypatch, capsys
):
    engine, _, _ = isolated
    audit.capture(engine)
    create = Mock()
    monkeypatch.setattr(audit, "create_database_engine", create)
    assert audit.main(["capture"]) == 1
    create.assert_not_called()
    assert "ARTIFACT_ALREADY_EXISTS" in capsys.readouterr().err
    audit.CAPTURE.unlink()
    with pytest.raises(FileNotFoundError):
        audit.verify(engine)
    assert not audit.VERIFIED.exists()
