"""Actual no-DB app/lifespan seams and fresh private temp roots only."""

import asyncio
import os
import threading
from datetime import UTC, datetime
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from laicai import main
from laicai.platform import host_journal as journal
from laicai.platform import host_journal_files as files
from laicai.platform import runtime_identity
from laicai.platform.config import Settings
from laicai.platform.host_journal_contract import ConfigurationSummary, digest

COLLECTED_JOURNAL_ROOT = os.environ.get("LAICAI_HOST_JOURNAL_ROOT")
NOW = datetime(2026, 10, 27, 7, 8, 9, tzinfo=UTC)
PRIVATE = "SYNTHETIC_PRIVATE_DATABASE_OR_ACCESS_CONFIGURATION"
IDENTITY = runtime_identity.RuntimeIdentity(
    source_fingerprint="a" * 64,
    database_target_fingerprint="b" * 64,
    access_policy_fingerprint="c" * 64,
    api_instance_id="00000000-0000-0000-0000-000000000001",
    started_at=NOW,
)


@pytest.fixture(autouse=True)
def isolated_application(monkeypatch):
    for name in list(os.environ):
        if name.upper().startswith(("LAICAI_", "PG")):
            monkeypatch.delenv(name)
    frozen = Mock(return_value=IDENTITY)
    monkeypatch.setattr(runtime_identity, "freeze_identity", frozen)
    monkeypatch.setattr(journal, "now", lambda: NOW)
    return frozen


@pytest.fixture
def root(tmp_path):
    return files.open_root(tmp_path / "journal", create=True, now=NOW)


def original_files(root):
    return {
        path.name: (path.read_bytes(), path.stat().st_ino, path.stat().st_mtime_ns)
        for path in root.path.iterdir()
    }


def assert_closed_error(response, status, code):
    assert response.status_code == status
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    value = response.json()
    assert set(value) == {"detail"} and set(value["detail"]) == {"code", "message"}
    assert value["detail"]["code"] == code and PRIVATE not in response.text


def test_collection_hook_removes_inherited_root_before_global_application_import(pytestconfig):
    assert hasattr(pytestconfig, "_laicai_inherited_host_journal")
    assert COLLECTED_JOURNAL_ROOT is None


def test_actual_default_off_lifespan_and_GET_do_no_journal_IO(monkeypatch, isolated_application):
    opened, read, private, placement = (Mock(side_effect=OSError(PRIVATE)) for _ in range(4))
    observed = Mock(side_effect=OSError(PRIVATE))
    monkeypatch.setattr(files, "open_root", opened)
    monkeypatch.setattr(files, "read_all", read)
    monkeypatch.setattr(files, "read_private_file", private)
    monkeypatch.setattr(journal, "PlacementOptions", placement)
    monkeypatch.setattr(main, "observe_effective_configuration", observed)
    app = main.create_app(Settings())
    with TestClient(app) as client:
        assert app.state.host_journal_configuration_registration is None
        response = client.get("/api/v1/system/host-journal")
        assert response.status_code == 200 and response.json()["state"] == "disabled"
        assert response.json()["items"] == [] and response.json()["member_count"] is None
    isolated_application.assert_called_once()
    for boundary in (opened, read, private, placement, observed):
        boundary.assert_not_called()
    assert app.state.local_shutdown_state == {
        "monitor_drained": True,
        "engine_cleanup_confirmed": True,
    }


def test_owned_startup_records_one_safe_frozen_configuration_and_repeated_GET_is_read_only(
    root, isolated_application
):
    settings = Settings(host_journal_root=root.path, db_connect_timeout=3)
    app = main.create_app(settings)
    with TestClient(app) as client:
        registration = app.state.host_journal_configuration_registration
        assert registration.status == "recorded"
        records = files.read_all(root)
        assert len(records) == 1
        record = records[0]
        assert record.started.occurrence_id == registration.occurrence_id
        assert record.started.action == "config.observed_effective"
        assert record.started.context.model_dump() == {
            "api_instance_id": IDENTITY.api_instance_id,
            "schema_revision": IDENTITY.schema_revision,
            "source_fingerprint": IDENTITY.source_fingerprint,
            "access_policy_fingerprint": IDENTITY.access_policy_fingerprint,
        }
        summary = record.finished.details.summary
        assert set(summary.model_dump()) == set(ConfigurationSummary.model_fields)
        assert len(summary.model_dump()) == 14 and summary.db_connect_timeout == 3
        assert summary.database_configured is False
        assert record.finished.object.id == IDENTITY.api_instance_id
        assert record.finished.after_version.sha256 == digest(summary)
        before = original_files(root)
        # The already-recorded effective startup observation stays frozen.
        settings.db_connect_timeout = 2
        for _ in range(2):
            response = client.get("/api/v1/system/host-journal")
            assert response.status_code == 200
            assert response.headers["cache-control"] == "no-store"
            assert response.headers["x-content-type-options"] == "nosniff"
            assert response.json()["member_count"] == 1
            assert response.json()["items"] == [record.model_dump(mode="json")]
        assert original_files(root) == before
        assert app.state.access_observation_runtime.idle()
    isolated_application.assert_called_once()
    assert app.state.local_runtime_identity is None
    assert app.state.local_shutdown_state["engine_cleanup_confirmed"] is True


def test_actual_query_and_corrupt_original_fail_closed_without_repair(root, monkeypatch):
    app = main.create_app(Settings(host_journal_root=root.path))
    with TestClient(app) as client:
        before = original_files(root)
        reader = Mock(wraps=files.read_all)
        monkeypatch.setattr(files, "read_all", reader)
        bad = client.get("/api/v1/system/host-journal?root=" + PRIVATE)
        assert_closed_error(bad, 400, "HOST_JOURNAL_QUERY_INVALID")
        reader.assert_not_called()
        assert original_files(root) == before
        started = next(root.path.glob("*.started.json"))
        started.write_bytes(b"{")
        corrupt = original_files(root)
        response = client.get("/api/v1/system/host-journal")
        assert_closed_error(response, 503, "HOST_JOURNAL_UNAVAILABLE")
        assert original_files(root) == corrupt and started.read_bytes() == b"{"
    # Read admission failure is separate from confirmed resource closure.
    assert app.state.local_shutdown_state["engine_cleanup_confirmed"] is True


@pytest.mark.parametrize("phase", ["started", "finished", "GET"])
def test_own_file_cleanup_unknown_reaches_actual_no_engine_shutdown_aggregate(
    root, monkeypatch, phase
):
    error = files.HostJournalFilesError(cleanup_confirmed=False)
    if phase != "GET":
        monkeypatch.setattr(files, "append_" + phase, Mock(side_effect=error))
    app = main.create_app(Settings(host_journal_root=root.path))
    with TestClient(app) as client:
        if phase == "GET":
            monkeypatch.setattr(files, "read_all", Mock(side_effect=error))
            assert_closed_error(
                client.get("/api/v1/system/host-journal"), 503, "HOST_JOURNAL_UNAVAILABLE"
            )
        else:
            assert app.state.host_journal_configuration_registration.status == "unconfirmed"
        assert app.state.host_journal_cleanup_confirmed is False
        assert app.state.engine is None
    assert app.state.local_shutdown_state == {
        "monitor_drained": True,
        "engine_cleanup_confirmed": False,
    }


def test_actual_sync_route_cannot_admit_reads_after_lifespan_closing(root, monkeypatch):
    app = main.create_app(Settings(host_journal_root=root.path))
    with TestClient(app) as client:
        reader = Mock(wraps=files.read_all)
        monkeypatch.setattr(files, "read_all", reader)
        before = original_files(root)
        runtime = app.state.access_observation_runtime
        runtime.close()
        assert_closed_error(
            client.get("/api/v1/system/host-journal"), 503, "HOST_JOURNAL_UNAVAILABLE"
        )
        reader.assert_not_called()
        assert runtime.idle() and original_files(root) == before
    assert app.state.local_shutdown_state["engine_cleanup_confirmed"] is True


def test_cancelled_startup_keeps_actual_configuration_offload_owned_until_its_exit(
    root, monkeypatch
):
    entered, release = threading.Event(), threading.Event()
    actual = main.observe_effective_configuration
    observations = []

    def blocked(state, settings):
        entered.set()
        assert release.wait(3)
        result = actual(state, settings)
        observations.append((result.status, state.local_runtime_identity.api_instance_id))
        return result

    monkeypatch.setattr(main, "observe_effective_configuration", blocked)
    app = main.create_app(Settings(host_journal_root=root.path))

    async def run():
        async def startup():
            async with app.router.lifespan_context(app):
                pytest.fail("cancelled startup cannot publish a ready application")

        waiter = asyncio.create_task(startup())
        try:
            assert await asyncio.to_thread(entered.wait, 1)
            runtime = app.state.access_observation_runtime
            assert not runtime.idle()
            waiter.cancel()
            for _ in range(100):
                if runtime._closing:
                    break
                await asyncio.sleep(0)
            assert runtime._closing
            assert not waiter.done() and not runtime.idle() and observations == []
            assert app.state.local_runtime_identity is IDENTITY
            assert app.state.local_shutdown_state["engine_cleanup_confirmed"] is False
            release.set()
            with pytest.raises(asyncio.CancelledError):
                await waiter
            assert observations == [("recorded", IDENTITY.api_instance_id)]
            assert runtime.idle() and app.state.local_runtime_identity is None
            assert app.state.local_shutdown_state["engine_cleanup_confirmed"] is True
        finally:
            release.set()
            if not waiter.done():
                await asyncio.gather(waiter, return_exceptions=True)

    asyncio.run(run())
    assert len(files.read_all(root)) == 1
