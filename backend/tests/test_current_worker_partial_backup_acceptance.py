"""Pure current product-restore boundaries; no DB, Worker or native tool runs."""

import asyncio
import hashlib
import json
import runpy
from contextlib import contextmanager, nullcontext
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import current_worker_partial_backup_acceptance as acceptance
import process_database_support
import pytest
from sqlalchemy.engine import make_url

from laicai.platform import database as database_module

NOW = datetime(2026, 10, 24, 2, tzinfo=UTC)
PRIVATE = "private-source-password-or-error"
ADMIN_URL = (
    "postgresql+psycopg://laicai:" + PRIVATE + "@127.0.0.1:15432/laicai_test_partial_backup_admin"
)


@pytest.fixture(autouse=True)
def no_resources(monkeypatch):
    for name in (acceptance.FLAG, acceptance.ADMIN, "LAICAI_E2E_DATABASE_ISOLATED"):
        monkeypatch.delenv(name, raising=False)
    for name in tuple(acceptance.os.environ):
        if name.upper().startswith("PG"):
            monkeypatch.delenv(name)
    for module, names in (
        (acceptance, ("create_database_engine", "isolated_process_database")),
        (database_module, ("create_database_engine",)),
        (process_database_support, ("isolated_process_database",)),
        (acceptance.process, ("run_once",)),
        (acceptance.backup, ("create_backup", "restore_backup", "cleanup_target")),
        (acceptance.service, ("initialize", "create", "restore")),
    ):
        for name in names:
            monkeypatch.setattr(
                module, name, Mock(side_effect=AssertionError("resource forbidden"))
            )


@pytest.fixture
def opted_in(monkeypatch):
    monkeypatch.setattr(acceptance, "SCHEMA_REVISION", acceptance.HEAD)
    monkeypatch.setenv(acceptance.FLAG, "1")
    monkeypatch.setenv("LAICAI_E2E_DATABASE_ISOLATED", "1")
    monkeypatch.setenv(acceptance.ADMIN, ADMIN_URL)


def test_unknown_instance_matches_the_actual_owned_database_retention_protocol():
    original = acceptance.OutcomeUnconfirmed()
    preserved_codes = frozenset({acceptance.UNKNOWN})
    assert vars(original).get("code") in preserved_codes
    assert acceptance.diagnostic(original)["code"] == acceptance.UNKNOWN


@pytest.mark.parametrize("flag", [acceptance.FLAG, "LAICAI_E2E_DATABASE_ISOLATED"])
@pytest.mark.parametrize("value", [None, "", "0", "true", "01"])
def test_every_exact_opt_in_is_required_before_resources(
    monkeypatch, opted_in, tmp_path, flag, value
):
    if value is None:
        monkeypatch.delenv(flag)
    else:
        monkeypatch.setenv(flag, value)
    with pytest.raises(acceptance.Rejected, match="OPT_IN_REQUIRED"):
        acceptance.run(tmp_path / "not-created")
    assert list(tmp_path.iterdir()) == []
    acceptance.create_database_engine.assert_not_called()
    acceptance.isolated_process_database.assert_not_called()
    acceptance.backup.create_backup.assert_not_called()


@pytest.mark.parametrize(
    "change",
    [
        {"drivername": "postgresql"},
        {"host": "localhost"},
        {"host": "192.0.2.1"},
        {"port": 5432},
        {"username": "postgres"},
        {"database": "laicai_local_20261020"},
        {"database": "laicai_test_other_admin"},
        {"query": {"service": "foreign"}},
        {"query": {"options": "-c search_path=foreign"}},
        {"password": ""},
    ],
)
def test_admin_placeholder_has_no_network_role_database_or_query_fallback(
    monkeypatch, opted_in, change
):
    value = make_url(ADMIN_URL).set(**change).render_as_string(hide_password=False)
    monkeypatch.setenv(acceptance.ADMIN, value)
    with pytest.raises(acceptance.Rejected, match="ADMIN_INVALID") as caught:
        acceptance.settings()
    assert PRIVATE not in str(caught.value)
    acceptance.create_database_engine.assert_not_called()


@pytest.mark.parametrize(
    "raw", ["", "not a URL", "postgresql+psycopg://", ADMIN_URL.replace(":15432", "")]
)
def test_missing_or_incomplete_admin_is_rejected(monkeypatch, opted_in, raw):
    monkeypatch.setenv(acceptance.ADMIN, raw)
    with pytest.raises(acceptance.Rejected, match="ADMIN_INVALID"):
        acceptance.settings()


def test_settings_close_all_external_gates_and_static_even_if_environment_enables_them(
    monkeypatch, opted_in
):
    for name in acceptance.backup.GATES:
        monkeypatch.setenv("LAICAI_" + name.upper(), "1")
    monkeypatch.setenv("LAICAI_STATIC_DIR", "foreign")
    source = acceptance.settings()
    assert source.static_dir is None
    assert all(getattr(source, name) is False for name in acceptance.backup.GATES)
    assert PRIVATE not in repr(source)
    target = acceptance.admin_settings(source)
    assert make_url(target.require_database_url()) == make_url(ADMIN_URL).set(database="postgres")
    assert target.static_dir is None
    assert all(getattr(target, name) is False for name in acceptance.backup.GATES)


@pytest.mark.parametrize("key,value", [("SCHEMA_REVISION", "old"), ("COVERAGE", ())])
def test_exact_current_schema_and_scan_contract_are_required(monkeypatch, opted_in, key, value):
    monkeypatch.setattr(acceptance, key, value)
    with pytest.raises(acceptance.Rejected, match="CODE_CHANGED"):
        acceptance.settings()


@pytest.mark.parametrize("suffix", [PRIVATE, [PRIVATE], None, True, "UNKNOWN_DYNAMIC_CODE"])
def test_rejection_diagnostics_never_accept_arbitrary_exception_codes(suffix):
    result = acceptance.diagnostic(acceptance.Rejected(suffix))
    assert result["code"] == "CURRENT_PARTIAL_BACKUP_ACCEPTANCE_FAILED"
    assert PRIVATE not in json.dumps(result)


@pytest.mark.parametrize("value", [float("nan"), float("inf"), -float("inf")])
def test_json_nonfinite_rejection_has_no_file_side_effect(tmp_path, value):
    path = tmp_path / "receipt.json"
    with pytest.raises(ValueError):
        acceptance.save(path, {"nested": [value]})
    assert not path.exists()


def test_json_save_preserves_bigints_utf8_exact_bytes_and_refuses_overwrite(tmp_path):
    path = tmp_path / "receipt.json"
    value = {"maximum": 9223372036854775807, "label": "原始收据", "null": None}
    expected = json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False).encode()
    result = acceptance.save(path, value)
    assert path.read_bytes() == expected
    assert result == {"bytes": len(expected), "sha256": hashlib.sha256(expected).hexdigest()}
    with pytest.raises(FileExistsError):
        acceptance.save(path, {"replacement": True})
    assert path.read_bytes() == expected


def test_json_size_rejection_happens_before_open(tmp_path):
    path = tmp_path / "receipt.json"
    with pytest.raises(acceptance.Rejected, match="ARTIFACT_INVALID"):
        acceptance.save(path, "x" * (16 * 1024 * 1024))
    assert not path.exists()


@pytest.mark.parametrize("cleanup", [False, None, 0, 1, "raise", "interrupt"])
def test_engine_cleanup_requires_exact_confirmation_and_marks_unknown(monkeypatch, cleanup):
    engine, receipt = object(), {}
    monkeypatch.setattr(acceptance, "create_database_engine", lambda _: engine)

    def dispose(value):
        assert value is engine
        if cleanup == "raise":
            raise RuntimeError(PRIVATE)
        if cleanup == "interrupt":
            raise KeyboardInterrupt(PRIVATE)
        return cleanup

    monkeypatch.setattr(acceptance, "_dispose", dispose)
    with pytest.raises(acceptance.OutcomeUnconfirmed) as caught:
        with acceptance.checked_engine(object(), receipt) as actual:
            assert actual is engine
    assert vars(caught.value)["code"] == acceptance.UNKNOWN
    assert PRIVATE not in json.dumps(acceptance.diagnostic(caught.value))


@pytest.mark.parametrize(
    "kind", [RuntimeError, KeyboardInterrupt, SystemExit, asyncio.CancelledError]
)
@pytest.mark.parametrize("cleanup", [True, False])
def test_engine_preserves_first_body_exception_and_diagnostic(monkeypatch, kind, cleanup):
    original, engine, receipt = kind(PRIVATE), object(), {}
    monkeypatch.setattr(acceptance, "create_database_engine", lambda _: engine)
    monkeypatch.setattr(acceptance, "_dispose", lambda _: cleanup)
    with pytest.raises(BaseException) as caught:
        with acceptance.checked_engine(object(), receipt):
            raise original
    if cleanup:
        assert caught.value is original
    else:
        assert isinstance(caught.value, BaseExceptionGroup)
        assert caught.value.exceptions[0] is original
        assert isinstance(caught.value.exceptions[1], acceptance.OutcomeUnconfirmed)
    assert_original_diagnostic(receipt, original)
    assert PRIVATE not in json.dumps(receipt)


def test_engine_does_not_replace_an_earlier_preparation_diagnostic(monkeypatch):
    first = {"type": "interrupted", "locations": [{"original": True}]}
    receipt = {"primary_failure": first}
    monkeypatch.setattr(acceptance, "create_database_engine", lambda _: object())
    monkeypatch.setattr(acceptance, "_dispose", lambda _: False)
    with pytest.raises(BaseExceptionGroup):
        with acceptance.checked_engine(object(), receipt):
            raise RuntimeError(PRIVATE)
    assert receipt["primary_failure"] is first


class Transaction:
    def __init__(self, *, exit_error=None, suppress=False):
        self.connection = object()
        self.exit_error, self.suppress, self.body_error = exit_error, suppress, None

    def __enter__(self):
        return self.connection

    def __exit__(self, _kind, error, _traceback):
        self.body_error = error
        if self.exit_error is not None:
            raise self.exit_error
        return self.suppress


def assert_original_diagnostic(receipt, original):
    # Propagation changes outer traceback frames after the first observation.
    # The original exception kind and innermost fault location must stay fixed.
    expected = acceptance.diagnostic(original)
    assert receipt["primary_failure"]["type"] == expected["type"]
    assert receipt["primary_failure"]["locations"][-1] == expected["locations"][-1]


def preparation(monkeypatch, *, body_error=None, exit_error=None, suppress=False):
    transaction = Transaction(exit_error=exit_error, suppress=suppress)
    descriptor = {"original_descriptor": True}

    def prepare(connection, anchor, token):
        assert connection is transaction.connection and anchor is NOW and token == "a" * 32
        if body_error is not None:
            raise body_error
        return descriptor

    monkeypatch.setattr(acceptance.fixture, "prepare_submitted", prepare)
    return SimpleNamespace(begin=lambda: transaction), transaction, descriptor


def test_source_preparation_marks_commit_only_after_transaction_success(monkeypatch):
    engine, transaction, descriptor = preparation(monkeypatch)
    receipt = {}
    assert acceptance.prepare_source(engine, NOW, "a" * 32, receipt) is descriptor
    assert transaction.body_error is None
    assert receipt == {"preparation_commit_confirmed": True}


@pytest.mark.parametrize(
    "kind", [RuntimeError, KeyboardInterrupt, SystemExit, asyncio.CancelledError]
)
def test_source_commit_unknown_retains_original_diagnostic(monkeypatch, kind):
    original, receipt = kind(PRIVATE), {}
    engine, _, _ = preparation(monkeypatch, exit_error=original)
    with pytest.raises(BaseException) as caught:
        acceptance.prepare_source(engine, NOW, "a" * 32, receipt)
    assert caught.value is original
    assert receipt["preparation_commit_confirmed"] is False
    assert_original_diagnostic(receipt, original)
    assert PRIVATE not in json.dumps(receipt)


@pytest.mark.parametrize(
    "kind", [RuntimeError, KeyboardInterrupt, SystemExit, asyncio.CancelledError]
)
@pytest.mark.parametrize("exit_fails", [False, True])
def test_source_body_interrupt_survives_transaction_exit(monkeypatch, kind, exit_fails):
    original, secondary, receipt = kind(PRIVATE), RuntimeError("secondary " + PRIVATE), {}
    engine, transaction, _ = preparation(
        monkeypatch, body_error=original, exit_error=secondary if exit_fails else None
    )
    with pytest.raises(BaseException) as caught:
        acceptance.prepare_source(engine, NOW, "a" * 32, receipt)
    assert transaction.body_error is original
    if exit_fails:
        assert isinstance(caught.value, BaseExceptionGroup)
        assert caught.value.exceptions == (original, secondary)
    else:
        assert caught.value is original
    assert receipt["preparation_commit_confirmed"] is False
    assert_original_diagnostic(receipt, original)
    assert PRIVATE not in json.dumps(receipt)


def test_source_transaction_cannot_suppress_the_original_interrupt(monkeypatch):
    original, receipt = KeyboardInterrupt(PRIVATE), {}
    engine, _, _ = preparation(monkeypatch, body_error=original, suppress=True)
    with pytest.raises(KeyboardInterrupt) as caught:
        acceptance.prepare_source(engine, NOW, "a" * 32, receipt)
    assert caught.value is original
    assert receipt["preparation_commit_confirmed"] is False


def failed_worker():
    original = acceptance.process.WorkerProcessError("CURRENT_PARTIAL_WORKER_EXIT_UNCONFIRMED")
    original.child_exit_confirmed = False
    original.process_identity = {
        "pid": 123,
        "created_at_ticks": "134060904000000000",
        "witness": "original_windows_process_handle",
    }
    original.native_output = {
        "stdout": {
            "bytes": 0,
            "sha256": hashlib.sha256(b"").hexdigest(),
            "capture_complete": True,
        },
        "stderr": {"bytes": 17, "sha256": "a" * 64, "capture_complete": False},
    }
    original.process = object()
    original.args = (PRIVATE,)
    return original


def worker_failure(monkeypatch, original, receipt):
    monkeypatch.setattr(acceptance.process, "run_once", Mock(side_effect=original))
    with pytest.raises(BaseException) as caught:
        acceptance.run_worker_once(
            object(), Path("manifest.json"), logfile=Path("worker.log"), timeout=90, receipt=receipt
        )
    assert caught.value is original


def test_worker_success_is_transparent_without_fabricating_a_failure_receipt(monkeypatch):
    result, configuration, path, logfile, receipt = object(), object(), object(), object(), {}
    monkeypatch.setattr(acceptance.process, "run_once", Mock(return_value=result))
    assert (
        acceptance.run_worker_once(
            configuration, path, logfile=logfile, timeout=43.25, receipt=receipt
        )
        is result
    )
    acceptance.process.run_once.assert_called_once_with(
        configuration, path, logfile=logfile, timeout=43.25
    )
    assert receipt == {}


def test_failed_worker_keeps_closed_original_identity_and_partial_bytes_not_raw_output(monkeypatch):
    original, receipt = failed_worker(), {}
    worker_failure(monkeypatch, original, receipt)
    failed = receipt["failed_worker"]
    assert failed["retain_required"] is True
    assert failed["child_exit_confirmed"] is False
    assert failed["diagnostic"]["code"] == "CURRENT_PARTIAL_WORKER_EXIT_UNCONFIRMED"
    assert failed["process_identity"] == original.process_identity
    assert failed["process_identity"] is not original.process_identity
    assert failed["native_output"] == original.native_output
    assert failed["native_output"]["stderr"] is not original.native_output["stderr"]
    assert failed["native_output"]["stderr"]["capture_complete"] is False
    assert "process" not in failed
    assert PRIVATE not in json.dumps(receipt)
    original.process_identity["pid"] = 456
    original.native_output["stderr"]["bytes"] = 18
    assert failed["process_identity"]["pid"] == 123
    assert failed["native_output"]["stderr"]["bytes"] == 17


@pytest.mark.parametrize("value", [None, 0, 1, "true", "false"])
def test_worker_exit_confirmation_never_coerces_unknown_values(monkeypatch, value):
    original, receipt = failed_worker(), {}
    original.child_exit_confirmed = value
    worker_failure(monkeypatch, original, receipt)
    assert receipt["failed_worker"]["child_exit_confirmed"] is None


@pytest.mark.parametrize(
    "key,value",
    [
        ("pid", True),
        ("pid", 0),
        ("pid", 2**32),
        ("created_at_ticks", 123),
        ("created_at_ticks", "0"),
        ("created_at_ticks", str(2**64)),
        ("created_at_ticks", PRIVATE),
        ("witness", "planned_pid_only"),
        ("raw", PRIVATE),
    ],
)
def test_invalid_worker_birth_proof_is_omitted_without_replacing_unknown(monkeypatch, key, value):
    original, receipt = failed_worker(), {}
    original.process_identity[key] = value
    worker_failure(monkeypatch, original, receipt)
    assert "process_identity" not in receipt["failed_worker"]
    assert receipt["failed_worker"]["diagnostic"]["code"] in acceptance.process.ERROR_CODES
    assert PRIVATE not in json.dumps(receipt)


@pytest.mark.parametrize(
    "key,value",
    [
        ("bytes", True),
        ("bytes", -1),
        ("bytes", 16 * 1024 * 1024 + 1),
        ("sha256", "A" * 64),
        ("sha256", PRIVATE),
        ("capture_complete", 1),
        ("raw", PRIVATE),
    ],
)
def test_invalid_native_output_proof_is_omitted_without_preserving_raw_diagnostics(
    monkeypatch, key, value
):
    original, receipt = failed_worker(), {}
    original.native_output["stderr"][key] = value
    worker_failure(monkeypatch, original, receipt)
    assert "native_output" not in receipt["failed_worker"]
    assert receipt["failed_worker"]["child_exit_confirmed"] is False
    assert PRIVATE not in json.dumps(receipt)


def test_first_worker_failure_and_primary_diagnostic_cannot_be_overwritten(monkeypatch):
    first_failure, first_diagnostic = {"first": "closed proof"}, {"first": "diagnostic"}
    receipt = {"failed_worker": first_failure, "primary_failure": first_diagnostic}
    worker_failure(monkeypatch, failed_worker(), receipt)
    assert receipt["failed_worker"] is first_failure
    assert receipt["primary_failure"] is first_diagnostic


def test_diagnostics_do_not_borrow_closed_worker_codes_from_untrusted_error_types():
    foreign = RuntimeError(PRIVATE)
    foreign.code = "CURRENT_PARTIAL_WORKER_EXIT_UNCONFIRMED"

    class ForeignWorkerError(acceptance.process.WorkerProcessError):
        pass

    for error in (foreign, ForeignWorkerError("CURRENT_PARTIAL_WORKER_EXIT_UNCONFIRMED")):
        result = acceptance.diagnostic(error)
        assert "code" not in result
        assert PRIVATE not in json.dumps(result)


def coordinator(monkeypatch, tmp_path, *, source_closes=True, source_drop_error=None):
    """Mock all evidence/resources; this witnesses ordering, never financial truth."""
    events, saved, retained = [], {}, []
    source_settings = SimpleNamespace(name="source")
    target_settings = SimpleNamespace(name="target")
    source, target_engine = object(), object()
    target = SimpleNamespace(settings=target_settings)
    witness = SimpleNamespace(owned_target=target, public=lambda: {"test_double": True})
    source_identity, target_identity = {"source": "original"}, {"target": "product-owned"}
    descriptor, state, catalog, jobs = {"chain": {}}, {"financial": "fixed"}, {"all": "fixed"}, {}
    monkeypatch.setattr(acceptance, "ROOT", tmp_path)
    monkeypatch.setattr(acceptance, "settings", lambda: source_settings)
    monkeypatch.setattr(acceptance, "admin_settings", lambda _: SimpleNamespace(database_url=None))
    monkeypatch.setattr(acceptance, "utc_now", lambda: NOW)
    monkeypatch.setattr(acceptance.fixture.chain, "scenario", lambda *_: None)
    monkeypatch.setattr(acceptance.fixture.chain, "synthetic_times", lambda _: {"next_close": "x"})
    monkeypatch.setattr(acceptance.common, "check_runtime_window", lambda *_a, **_kw: None)
    monkeypatch.setattr(acceptance.files, "open_root", lambda *_a, **_kw: None)
    monkeypatch.setattr(acceptance, "external_sources_disabled", nullcontext)
    monkeypatch.setattr(acceptance.backup, "BackupWitness", lambda: witness)
    monkeypatch.setattr(acceptance.service, "BackupSettings", lambda **_: object())
    monkeypatch.setattr(acceptance, "save", lambda path, value: saved.__setitem__(path.name, value))
    monkeypatch.setattr(acceptance, "stage", lambda _o, _r, name: events.append(name))
    monkeypatch.setattr(acceptance, "prepare_source", lambda *_: descriptor)
    monkeypatch.setattr(acceptance, "read_session", lambda _: nullcontext(object()))
    monkeypatch.setattr(acceptance.fixture, "seal_after_commit", lambda *_: None)
    monkeypatch.setattr(acceptance.checks, "financial_snapshot", lambda *_a, **_kw: {})
    monkeypatch.setattr(acceptance, "source_identity", lambda *_: source_identity)
    monkeypatch.setattr(acceptance, "source_workers", lambda *_: (NOW, state))
    monkeypatch.setattr(acceptance, "manifest", lambda *_: tmp_path / "manifest.json")
    monkeypatch.setattr(acceptance, "export_files", lambda *_: {"json": b"original"})
    monkeypatch.setattr(acceptance.restored, "jobs_snapshot", lambda *_: jobs)
    monkeypatch.setattr(acceptance, "quiet", lambda _: None)
    monkeypatch.setattr(acceptance.backup, "snapshot", lambda _: catalog)
    monkeypatch.setattr(acceptance.backup, "create_backup", lambda *_a, **_kw: None)
    monkeypatch.setattr(acceptance.backup, "restore_backup", lambda *_a, **_kw: target)
    monkeypatch.setattr(acceptance.backup, "assert_target", lambda *_a, **_kw: target_identity)
    monkeypatch.setattr(acceptance, "archive_files", lambda *_: {"original_archive": True})
    monkeypatch.setattr(acceptance, "financial", lambda *_: state)
    monkeypatch.setattr(acceptance, "target_worker", lambda *_: state)
    monkeypatch.setattr(
        acceptance,
        "create_database_engine",
        lambda configuration: source if configuration is source_settings else target_engine,
    )

    def dispose(engine):
        name = "source" if engine is source else "target"
        events.append(name + "-engine-close")
        return source_closes if engine is source else True

    monkeypatch.setattr(acceptance, "_dispose", dispose)

    @contextmanager
    def isolated(configuration, *, preserve_on_error_codes):
        assert configuration is source_settings
        try:
            yield SimpleNamespace(settings=source_settings)
        except BaseException as error:
            retained.append(vars(error).get("code") in preserve_on_error_codes)
            events.append("source-preserved")
            raise
        else:
            events.append("source-drop")
            if source_drop_error is not None:
                raise source_drop_error

    def cleanup(_settings, original_witness, *, expected_identity, verified, primary=None):
        assert original_witness is witness and expected_identity is target_identity
        if verified:
            assert primary is None
            events.append("target-drop")
            return {"status": "removed"}
        assert primary is not None
        events.append("target-preserved")
        return {"status": "retained"}

    monkeypatch.setattr(acceptance, "isolated_process_database", isolated)
    monkeypatch.setattr(acceptance.backup, "cleanup_target", cleanup)
    return tmp_path / "artifacts" / "case", events, saved, retained


def test_target_cleanup_waits_for_both_parent_engine_exits(monkeypatch, tmp_path):
    output, events, saved, retained = coordinator(monkeypatch, tmp_path)
    result = acceptance.run(output)
    assert result["status"] == "passed"
    assert (
        events.index("target-engine-close")
        < events.index("source-engine-close")
        < events.index("target-drop")
        < events.index("source-drop")
    )
    assert result["target_cleanup_confirmed"] is result["source_cleanup_confirmed"] is True
    assert saved["receipt.json"] is result and not retained


def test_unknown_source_engine_close_prevents_target_drop_and_preserves_source(
    monkeypatch, tmp_path
):
    output, events, _, retained = coordinator(monkeypatch, tmp_path, source_closes=False)
    result = acceptance.run(output)
    assert result["status"] == "failed"
    assert retained == [True]
    assert "target-drop" not in events and "source-drop" not in events
    assert events[-2:] == ["source-preserved", "target-preserved"]
    assert result["source_cleanup_confirmed"] is result["target_cleanup_confirmed"] is False
    assert result["primary_failure"]["code"] == acceptance.UNKNOWN


def test_later_source_drop_unknown_never_relabels_the_confirmed_target_removal(
    monkeypatch, tmp_path
):
    output, events, _, _ = coordinator(
        monkeypatch, tmp_path, source_drop_error=RuntimeError(PRIVATE)
    )
    result = acceptance.run(output)
    assert result["status"] == "failed"
    assert result["target_cleanup_confirmed"] is True
    assert result["source_cleanup_confirmed"] is False
    assert "target-preserved" not in events
    assert PRIVATE not in json.dumps(result)


def test_plain_module_and_default_pg_collection_never_allocate_resources(monkeypatch):
    namespace = runpy.run_path(acceptance.__file__, run_name="offline_acceptance_import")
    assert callable(namespace["run"])
    pg_test = Path(acceptance.__file__).with_name("test_current_worker_partial_backup_pg.py")
    default = runpy.run_path(str(pg_test), run_name="offline_pg_test_import")
    assert any(mark.name == "skipif" and mark.args[0] is True for mark in default["pytestmark"])
    acceptance.create_database_engine.assert_not_called()
    database_module.create_database_engine.assert_not_called()
    acceptance.isolated_process_database.assert_not_called()
    process_database_support.isolated_process_database.assert_not_called()
    acceptance.process.run_once.assert_not_called()
    acceptance.backup.create_backup.assert_not_called()
    acceptance.backup.restore_backup.assert_not_called()
