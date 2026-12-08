"""Actual empty database lifecycle and source preservation; no Worker is launched."""

import os
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from process_database_support import RedactedEnvironment, isolated_process_database
from pydantic import SecretStr
from restore_test_support import fingerprint
from sqlalchemy.engine import make_url

from laicai.main import create_app
from laicai.platform.config import Settings
from laicai.platform.health import SCHEMA_REVISION

pytestmark = pytest.mark.integration


@pytest.fixture
def source_settings():
    if not os.environ.get("LAICAI_TEST_DATABASE_URL"):
        pytest.skip("Set LAICAI_TEST_DATABASE_URL for isolated process database acceptance")
    settings = Settings(database_url=SecretStr(os.environ["LAICAI_TEST_DATABASE_URL"]))
    assert "test" in make_url(settings.require_database_url()).database.lower().split("_")
    return settings


def source_fingerprint(settings):
    with psycopg.connect(settings.psycopg_conninfo(), connect_timeout=3) as connection:
        assert (
            connection.execute("SELECT current_database()").fetchone()[0]
            == make_url(settings.require_database_url()).database
        )
        # The identity read opened a transaction: end it before the repeatable-read audit.
        connection.rollback()
        return fingerprint(connection)


def process_databases(settings):
    with psycopg.connect(settings.psycopg_conninfo(), connect_timeout=3) as connection:
        connection.execute("SET TRANSACTION READ ONLY")
        return set(
            connection.execute(
                "SELECT datname FROM pg_database WHERE datname LIKE 'laicai_test_process_%'"
            ).fetchall()
        )


def test_process_database_is_migrated_empty_and_only_owned_database_is_removed(source_settings):
    before = source_fingerprint(source_settings)
    databases_before = process_databases(source_settings)
    with isolated_process_database(source_settings) as lease:
        assert lease.name not in {item[0] for item in databases_before}
        assert type(lease.environment) is RedactedEnvironment
        for name in ("LAICAI_DATABASE_URL", "LAICAI_TEST_DATABASE_URL"):
            assert make_url(lease.environment[name]).database == lease.name
        assert lease.environment["LAICAI_MARKET_COLLECTION_ENABLED"] == "0"
        assert lease.environment["LAICAI_STOCK_PROFILES_ENABLED"] == "0"
        assert "LAICAI_STATIC_DIR" not in lease.environment
        with psycopg.connect(lease.settings.psycopg_conninfo(), connect_timeout=3) as connection:
            assert connection.execute("SELECT current_database()").fetchone()[0] == lease.name
            assert connection.execute("SELECT version_num FROM alembic_version").fetchall() == [
                (SCHEMA_REVISION,)
            ]
            assert connection.execute("SELECT count(*) FROM procrastinate_jobs").fetchone()[0] == 0
            assert connection.execute("SELECT count(*) FROM simulation_accounts").fetchone()[0] == 0
            assert connection.execute("SELECT count(*) FROM worker_checks").fetchone()[0] == 0
            connection.execute("INSERT INTO worker_checks (id) VALUES (%s)", (str(uuid4()),))
        with TestClient(create_app(lease.settings)) as client:
            result = client.get("/api/v1/ready")
            assert result.status_code == 200
            assert result.json()["collection_enabled"] is False
            assert result.json()["simulation_enabled"] is False
    assert process_databases(source_settings) == databases_before
    assert source_fingerprint(source_settings) == before


def test_process_database_is_removed_after_body_failure_without_touching_source(source_settings):
    before = source_fingerprint(source_settings)
    databases_before = process_databases(source_settings)
    with pytest.raises(RuntimeError, match="synthetic consumer failure"):
        with isolated_process_database(source_settings) as lease:
            assert lease.name not in {item[0] for item in databases_before}
            raise RuntimeError("synthetic consumer failure")
    assert process_databases(source_settings) == databases_before
    assert source_fingerprint(source_settings) == before
