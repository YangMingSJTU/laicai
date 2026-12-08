"""Mock-only preview boundaries; no database, source, socket or real child."""

import io
import json
from contextlib import contextmanager
from datetime import timedelta
from types import SimpleNamespace

import accept_stock_distribution_query_ui as harness
import current_worker_process_support as process_support
import process_database_support as database_support
import pytest
import stock_distribution_query_ui_preview as preview
from fastapi.testclient import TestClient
from stock_distribution_query_storage_support import MemorySession, query_batch

from laicai.market import stock_distribution_queries as storage
from laicai.market import stock_distribution_query_collection as collection
from laicai.market.providers.stock_distribution_query_transport import (
    StockDistributionQueryTransportError,
)
from laicai.market.stock_distribution_query_read_contract import project_query


def identity():
    return {
        "name": "laicai_test_process_" + "a" * 32,
        "oid": 12345,
        "owner_oid": 12,
        "owner": "laicai",
        "marker_sha256": "b" * 64,
        "head": "0046_forward_simulation",
        "table_count": 69,
    }


def publication(batch):
    return {
        "snapshot_id": batch.semantic_digest,
        "receipt_id": batch.receipt_digest,
        "snapshot_created": True,
        "receipt_created": True,
    }


@pytest.fixture
def pipeline(tmp_path, monkeypatch):
    import accept_account_matrix
    import test_stock_distribution_queries_pg
    from accept_account_matrix import fingerprint

    from laicai.market import profile_collection
    from laicai.platform import database

    assert callable(fingerprint)  # imported but never called against a database
    (tmp_path / "artifacts").mkdir()
    monkeypatch.setattr(harness, "ROOT", tmp_path)
    monkeypatch.setattr(harness, "preflight", lambda: tmp_path)
    monkeypatch.setattr(harness, "identity", lambda *_: identity())
    monkeypatch.setenv(harness.SOURCE_GATE, "1")
    events, data = [], {"query": 0, "tables": 58}
    batch = query_batch()
    monkeypatch.setattr(
        harness, "registered_at", lambda *_: batch.completed_at + timedelta(seconds=1)
    )
    lease = SimpleNamespace(
        name=identity()["name"],
        settings=SimpleNamespace(
            require_database_url=lambda: (
                "postgresql+psycopg://laicai:PRIVATE_SENTINEL@127.0.0.1:15432/" + identity()["name"]
            ),
            db_connect_timeout=3,
        ),
    )
    monkeypatch.setattr(test_stock_distribution_queries_pg, "_admin_settings", lambda: object())

    @contextmanager
    def owned(_settings, *, preserve_on_error_codes):
        events.append("database_created")
        try:
            yield lease
        except BaseException as error:
            events.append(
                "database_retained"
                if getattr(error, "code", None) in preserve_on_error_codes
                else "database_removed"
            )
            raise
        else:
            events.append("database_removed")

    monkeypatch.setattr(database_support, "isolated_process_database", owned)
    monkeypatch.setattr(database, "create_database_engine", lambda _: object())
    monkeypatch.setattr(
        accept_account_matrix,
        "fingerprint",
        lambda _: {
            "schema": "55tables",
            "instruments": "unchanged",
            "platform_metadata": "unchanged",
            "stock_distribution_query_snapshots": data["query"],
            "stock_distribution_query_receipts": data["query"],
        },
    )
    monkeypatch.setattr(
        profile_collection, "_dispose", lambda _: events.append("engine_disposed") or True
    )

    def collect(_engine, receipt):
        assert harness.os.environ[harness.SOURCE_GATE] == "1"
        events.append("one_real_chain_mock")
        receipt.update(source_calls=1, publication_confirmed=True, source_exit_confirmed=True)
        data["query"] = 1
        return publication(batch), batch

    monkeypatch.setattr(harness, "collect_once", collect)

    def popen(command, **kwargs):
        events.append("api_created")
        assert "PRIVATE_SENTINEL" not in repr(command)
        assert kwargs["env"][harness.SOURCE_GATE] == "0"
        assert all(kwargs["env"][f"LAICAI_{gate}_ENABLED"] == "0" for gate in harness.GATES)
        assert kwargs["stdin"] == harness.subprocess.DEVNULL
        return SimpleNamespace(pid=123456, stdout=io.BytesIO())

    monkeypatch.setattr(harness.subprocess, "Popen", popen)

    class API:
        def __init__(self, process, logfile, timeout):
            assert process.pid == 123456 and timeout <= 950
            self.logfile = logfile

        def start(self):
            events.append("api_started")

        def check(self):
            pass

        def stop(self):
            events.append("api_stopped")
            self.logfile.close()

    monkeypatch.setattr(process_support, "OwnedWorker", API)
    monkeypatch.setattr(
        harness,
        "_json",
        lambda path: (
            {"database": {"status": "ready"}}
            if path.endswith("/ready")
            else {"data_mode": "unavailable", "profile": None}
        ),
    )

    def verify(*_a, **_k):
        directory = next((tmp_path / "artifacts").iterdir())
        (directory / "STOP").touch()
        return [{"synthetic_offline_page": True}]

    monkeypatch.setattr(harness, "verify_pages", verify)
    return SimpleNamespace(
        events=events, data=data, batch=batch, lease=lease, API=API, root=tmp_path
    )


def test_normal_finite_preview_closes_api_before_confirmed_owned_drop(pipeline):
    result = harness.run()
    assert result["status"] == "accepted_and_owned_resources_cleaned"
    assert result["source_calls"] == 1 and result["worker_started"] is False
    assert result["api_exit_confirmed"] is True and result["database_cleanup_confirmed"] is True
    assert pipeline.events == [
        "database_created",
        "one_real_chain_mock",
        "api_created",
        "api_started",
        "api_stopped",
        "engine_disposed",
        "database_removed",
    ]
    directory = next((pipeline.root / "artifacts").iterdir())
    assert (directory / "identity.json").exists() and (directory / "source.json").exists()
    assert (directory / "ready.json").exists() and (directory / "receipt.json").exists()
    assert "PRIVATE_SENTINEL" not in (directory / "receipt.json").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "code,retained",
    [
        ("QUERY_UI_SOURCE_FAILED", False),
        ("QUERY_UI_PUBLICATION_UNCONFIRMED", True),
        ("QUERY_UI_SOURCE_EXIT_UNCONFIRMED", True),
    ],
)
def test_original_failure_is_kept_without_starting_api_or_importing_capture(
    pipeline, monkeypatch, code, retained
):
    def fail(_engine, receipt):
        receipt["source_calls"] = 1
        receipt["source_failure_code"] = "STOCK_DISTRIBUTION_QUERY_SOURCE_UNAVAILABLE"
        harness.reject(code)

    monkeypatch.setattr(harness, "collect_once", fail)
    result = harness.run()
    assert result["status"] == "unconfirmed" and result["failure_code"] == code
    assert result["failure_stage"] == "source_collecting"
    assert result["api_started"] is False and result["publication_confirmed"] is False
    assert result["database_cleanup_confirmed"] is (not retained)
    assert pipeline.events[-1] == ("database_retained" if retained else "database_removed")
    directory = next((pipeline.root / "artifacts").iterdir())
    assert not (directory / "ready.json").exists() and not (directory / "source.json").exists()


def test_unconfirmed_api_exit_retains_database_and_never_claims_removal(pipeline, monkeypatch):
    def failed_stop(self):
        self.logfile.close()
        raise process_support.WorkerProcessError("CURRENT_WORKER_CLEANUP_UNCONFIRMED")

    monkeypatch.setattr(pipeline.API, "stop", failed_stop)
    result = harness.run()
    assert result["failure_code"] == "QUERY_UI_API_EXIT_UNCONFIRMED"
    assert result["api_exit_confirmed"] is False and result["owned_database_retained"] is True
    assert "owned_database_removed" not in result and pipeline.events[-1] == "database_retained"


def test_owned_cleanup_failure_does_not_infer_success_or_leak_error(pipeline, monkeypatch):
    @contextmanager
    def failed(_settings, **_kwargs):
        yield pipeline.lease
        raise RuntimeError("PRIVATE_SENTINEL_DATABASE_CLEANUP")

    monkeypatch.setattr(database_support, "isolated_process_database", failed)
    result = harness.run()
    assert result["database_cleanup_confirmed"] is None
    assert "owned_database_removed" not in result
    assert "PRIVATE_SENTINEL" not in json.dumps(result)


def test_engine_cleanup_unconfirmed_retains_owned_database(pipeline, monkeypatch):
    from laicai.market import profile_collection

    monkeypatch.setattr(profile_collection, "_dispose", lambda _: False)
    result = harness.run()
    assert result["failure_code"] == "QUERY_UI_ENGINE_CLEANUP_UNCONFIRMED"
    assert result["database_cleanup_confirmed"] is False
    assert pipeline.events[-1] == "database_retained"


@pytest.mark.parametrize("stop_error", [False, True])
def test_diagnostic_write_error_cannot_skip_direct_child_stop_and_exit_policy(
    pipeline, monkeypatch, stop_error
):
    original = harness.stage

    def failed_stage(directory, receipt, name):
        if name == "api_stopping":
            raise OSError("PRIVATE_SENTINEL_DISK_FULL")
        return original(directory, receipt, name)

    monkeypatch.setattr(harness, "stage", failed_stage)
    if stop_error:

        def failed_stop(self):
            pipeline.events.append("api_stop_attempted")
            self.logfile.close()
            raise RuntimeError("PRIVATE_SENTINEL_STOP_UNKNOWN")

        monkeypatch.setattr(pipeline.API, "stop", failed_stop)
    result = harness.run()
    assert "engine_disposed" in pipeline.events
    if stop_error:
        assert "api_stop_attempted" in pipeline.events
        assert result["failure_code"] == "QUERY_UI_API_EXIT_UNCONFIRMED"
        assert pipeline.events[-1] == "database_retained"
    else:
        assert "api_stopped" in pipeline.events
        assert result["failure_code"] == "QUERY_UI_DIAGNOSTIC_WRITE_FAILED"
        assert pipeline.events[-1] == "database_removed"
    assert "PRIVATE_SENTINEL" not in json.dumps(result)


def test_diagnostic_failure_never_masks_unknown_commit_retention(pipeline, monkeypatch):
    def failed_collect(_engine, _receipt):
        harness.reject("QUERY_UI_PUBLICATION_UNCONFIRMED")

    monkeypatch.setattr(harness, "collect_once", failed_collect)
    original = harness.stage

    def failed_stage(directory, receipt, name):
        if name in {"api_stopping", "database_cleanup"}:
            raise OSError("PRIVATE_SENTINEL")
        return original(directory, receipt, name)

    monkeypatch.setattr(harness, "stage", failed_stage)
    result = harness.run()
    assert result["failure_code"] == "QUERY_UI_PUBLICATION_UNCONFIRMED"
    assert result["owned_database_retained"] is True
    assert pipeline.events[-1] == "database_retained"


@pytest.mark.parametrize(
    "args", [[], ["--serve-captured"], ["--serve", "--force"], ["PRIVATE_SENTINEL"]]
)
def test_cli_only_explicit_new_source_preview(args, monkeypatch, capsys):
    monkeypatch.setattr(harness, "configure_safe_logging", lambda: None)
    monkeypatch.setattr(harness, "run", lambda: pytest.fail("resources started"))
    assert harness.main(args) == 2
    assert "PRIVATE_SENTINEL" not in capsys.readouterr().out


def test_help_never_initializes_runtime(monkeypatch, capsys):
    monkeypatch.setattr(harness, "configure_safe_logging", lambda: None)
    monkeypatch.setattr(harness, "run", lambda: pytest.fail("resources started"))
    assert harness.main(["--help"]) == 0
    assert "15 minute" in capsys.readouterr().out


def test_minimal_environment_does_not_inherit_daily_flags_proxies_or_other_secrets(
    pipeline, monkeypatch
):
    for name in (
        "PGSERVICE",
        "PGOPTIONS",
        "HTTPS_PROXY",
        "LAICAI_STOCK_PROFILES_ENABLED",
        "PRIVATE_SECRET",
    ):
        monkeypatch.setenv(name, "PRIVATE_SENTINEL")
    environment = harness.api_environment(pipeline.lease, "c" * 64)
    assert all(
        name not in environment
        for name in ("PGSERVICE", "PGOPTIONS", "HTTPS_PROXY", "PRIVATE_SECRET")
    )
    assert environment["LAICAI_STOCK_PROFILES_ENABLED"] == "0"
    assert environment[harness.SOURCE_GATE] == "0"
    assert "PRIVATE_SENTINEL" not in repr(environment)
    assert set(environment) <= harness.OS_KEYS | {
        "LAICAI_DATABASE_URL",
        "LAICAI_DB_CONNECT_TIMEOUT",
        "PYTHONIOENCODING",
        "PYTHONUNBUFFERED",
        harness.HASH_VARIABLE,
        harness.SOURCE_GATE,
        *harness.FLAGS,
        *(f"LAICAI_{gate}_ENABLED" for gate in harness.GATES),
    }


@pytest.mark.parametrize(
    "code",
    [
        "STOCK_DISTRIBUTION_QUERY_SOURCE_UNAVAILABLE",
        "STOCK_DISTRIBUTION_QUERY_TIMEOUT",
        "STOCK_DISTRIBUTION_QUERY_RESPONSE_INVALID",
        "STOCK_DISTRIBUTION_QUERY_CLEANUP_UNCONFIRMED",
    ],
)
def test_actual_collection_wrapper_preserves_closed_source_failure(code, monkeypatch):
    monkeypatch.setattr(collection, "_load_runtime", lambda: None)

    def failed():
        raise StockDistributionQueryTransportError(code, child_pid=12345)

    monkeypatch.setattr(collection, "collect", failed)
    monkeypatch.setattr(collection, "collect_and_publish", lambda _: collection.collect())
    receipt = {"source_calls": 0}
    with pytest.raises(harness.PreviewRejected) as caught:
        harness.collect_once(object(), receipt)
    assert receipt["source_calls"] == 1 and receipt["source_failure_code"] == code
    assert caught.value.code == (
        "QUERY_UI_SOURCE_EXIT_UNCONFIRMED"
        if code.endswith("CLEANUP_UNCONFIRMED")
        else "QUERY_UI_SOURCE_FAILED"
    )


def test_actual_chain_source_returns_then_unknown_commit_retains_without_rollback_claim(
    monkeypatch,
):
    batch = query_batch()
    monkeypatch.setattr(collection, "_load_runtime", lambda: None)
    monkeypatch.setattr(collection, "collect", lambda: batch)

    def unknown(_):
        collection.collect()
        raise RuntimeError("PRIVATE_SENTINEL_COMMIT")

    monkeypatch.setattr(collection, "collect_and_publish", unknown)
    receipt = {"source_calls": 0, "publication_confirmed": False}
    with pytest.raises(harness.PreviewRejected, match="QUERY_UI_PUBLICATION_UNCONFIRMED"):
        harness.collect_once(object(), receipt)
    assert receipt["source_calls"] == 1 and receipt["publication_confirmed"] is False
    assert "PRIVATE_SENTINEL" not in json.dumps(receipt)


def test_actual_chain_allows_one_normal_return_only(monkeypatch):
    batch = query_batch()
    monkeypatch.setattr(collection, "_load_runtime", lambda: None)
    monkeypatch.setattr(collection, "collect", lambda: batch)

    def normal(_):
        collection.collect()
        return publication(batch)

    monkeypatch.setattr(collection, "collect_and_publish", normal)
    receipt = {"source_calls": 0, "publication_confirmed": False}
    assert harness.collect_once(object(), receipt) == (publication(batch), batch)
    assert receipt["publication_confirmed"] is True

    def repeated(_):
        collection.collect()
        collection.collect()

    monkeypatch.setattr(collection, "collect_and_publish", repeated)
    with pytest.raises(harness.PreviewRejected, match="QUERY_UI_PUBLICATION_UNCONFIRMED"):
        harness.collect_once(object(), {"source_calls": 0})


@pytest.mark.parametrize("total", [1, 9, 40])
def test_page_walk_compares_actual_bounded_source_rows_not_assumed_nine(total):
    batch, session = query_batch(total=total), MemorySession()
    session.add_history(batch)
    now = batch.completed_at + timedelta(seconds=2)
    loaded = storage.load_query(session, batch.instrument_id, now=now)
    offset = [0]

    def getter(_path):
        page = project_query(loaded, checked_at=now, limit=5, offset=offset[0])
        offset[0] += len(page["items"])
        return page

    pages = harness.verify_pages(batch, publication(batch), getter=getter)
    assert sum(len(page["items"]) for page in pages) == total


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE instruments SET name=name",
        "DELETE FROM instruments",
        "TRUNCATE instruments",
        "SET TRANSACTION READ WRITE",
        "SELECT 1; SELECT 2",
        "SELECT nextval('x')",
        "SELECT pg_advisory_lock(1)",
        "SELECT set_config('x','y',false)",
    ],
)
def test_readonly_sql_guard_rejects_writes_locks_and_multiple_statements(statement):
    with pytest.raises(preview.PreviewRejected):
        preview.guard_sql(None, None, statement)


@pytest.mark.parametrize(
    "statement",
    [
        "SELECT 1",
        "SHOW transaction_read_only",
        "SET TRANSACTION READ ONLY",
        "SET TRANSACTION READ ONLY;",
    ],
)
def test_readonly_sql_guard_allows_health_and_exact_readonly_set(statement):
    preview.guard_sql(None, None, statement)


@pytest.mark.parametrize("failed", [False, True])
def test_database_connection_defaults_readonly_before_any_app_sql_and_restores_autocommit(failed):
    operations = []

    class Cursor:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def execute(self, statement):
            operations.append((statement, connection.autocommit))
            if failed:
                raise RuntimeError("offline fault")

    connection = SimpleNamespace(autocommit=False, cursor=Cursor)
    if failed:
        with pytest.raises(RuntimeError):
            preview.readonly_connection(connection, None)
    else:
        preview.readonly_connection(connection, None)
    assert operations == [("SET default_transaction_read_only = on", True)]
    assert connection.autocommit is False


def test_factory_normal_app_is_get_head_only_and_monitor_false_without_connecting(monkeypatch):
    from laicai.platform import database
    from laicai.platform.config import Settings

    events = []
    engine = SimpleNamespace(dispose=lambda: events.append("dispose"))
    monkeypatch.setattr(database, "create_database_engine", lambda _: engine)
    monkeypatch.setattr(preview.event, "listen", lambda _e, event, _fn: events.append(event))
    monkeypatch.setattr(harness, "identity", lambda *_: identity())
    settings = Settings(database_url=None, static_dir=None, **dict.fromkeys(preview.GATES, False))
    app = preview.readonly_app(settings, {"identity": identity()})
    with TestClient(app) as client:
        assert app.state.incident_monitor_runtime.enabled is False
        for method in ("POST", "PUT", "PATCH", "DELETE", "OPTIONS"):
            response = client.request(
                method, "/api/v1/watchlist", json={"private": "PRIVATE_SENTINEL"}
            )
            assert response.status_code == 405 and response.headers["allow"] == "GET, HEAD"
            assert "PRIVATE_SENTINEL" not in response.text
    assert events == ["connect", "before_cursor_execute", "dispose"]


def test_new_manifest_is_hash_pinned_strict_source_and_refuses_reuse(tmp_path, monkeypatch):
    monkeypatch.setattr(preview, "ROOT", tmp_path)
    directory = (
        tmp_path / "artifacts" / ("stock-distribution-query-ui-20261020T140000Z-" + "a" * 32)
    )
    directory.mkdir(parents=True)
    batch = query_batch()
    manifest = {
        "contract": harness.CONTRACT,
        "identity": identity(),
        "port": 8042,
        "publication": publication(batch),
        "source_batch": batch.model_dump(mode="json"),
    }
    path = directory / "manifest.json"
    digest = harness._write(path, manifest)
    monkeypatch.setenv(preview.HASH_VARIABLE, digest)
    assert preview.manifest_at(path) == manifest
    with pytest.raises(FileExistsError):
        harness._write(path, manifest)
    monkeypatch.setenv(preview.HASH_VARIABLE, "b" * 64)
    with pytest.raises(preview.PreviewRejected):
        preview.manifest_at(path)


@pytest.mark.parametrize("code", ["PRIVATE_SENTINEL", "http://private/", None, True])
def test_failure_diagnostics_close_unexpected_codes_without_exception_text(code):
    error = harness.PreviewRejected(code)
    error.__cause__ = RuntimeError("PRIVATE_SENTINEL")
    assert harness.failure_code(error) == "QUERY_UI_UNCONFIRMED"


def test_finite_hold_and_no_worker_or_captured_fallback():
    assert harness.HOLD_SECONDS == 900 and harness.PORT == 8042
    assert "CURRENT_WORKER_CLEANUP_UNCONFIRMED" not in harness.PRESERVE_CODES
    assert "QUERY_UI_PUBLICATION_UNCONFIRMED" in harness.PRESERVE_CODES
    assert harness.SOURCE_GATE not in {"LAICAI_STOCK_PROFILES_ENABLED"}
