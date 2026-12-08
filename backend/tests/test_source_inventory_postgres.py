"""PostgreSQL enforces inventory isolation; no attempted write is committed."""

import os
from uuid import uuid4

import pytest
from pydantic import SecretStr
from restore_test_support import fingerprint
from sqlalchemy import insert, text
from sqlalchemy.exc import DBAPIError

from laicai.execution import source_inventory
from laicai.market.catalog import candidate_instrument
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.models import PlatformMetadata

pytestmark = pytest.mark.integration


def test_inventory_loader_cannot_write_and_reads_one_repeatable_database_snapshot(monkeypatch):
    declared = os.environ.get("LAICAI_TEST_DATABASE_URL")
    if not declared:
        pytest.skip("Set LAICAI_TEST_DATABASE_URL to a dedicated migrated PostgreSQL test DB")
    engine = create_database_engine(Settings(database_url=SecretStr(declared)))
    try:
        assert "test" in (engine.url.database or "").lower().split("_")

        def state():
            with engine.connect() as connection:
                driver = connection.connection.driver_connection
                value = fingerprint(driver)
                assert (
                    driver.execute("SELECT current_database()").fetchone()[0] == engine.url.database
                )
                return value

        before = state()
        attempted_key = "source-inventory-" + uuid4().hex
        secret = "synthetic-secret-not-for-http"
        observed = []

        def forbidden_loader(session, _instrument):
            observed.append(session.scalar(text("SHOW transaction_read_only")))
            observed.append(session.scalar(text("SHOW transaction_isolation")))
            try:
                session.execute(insert(PlatformMetadata).values(key=attempted_key, value=secret))
            except DBAPIError as error:
                observed.append(error.orig.sqlstate)
                raise

        monkeypatch.setattr(source_inventory, "_inventory", forbidden_loader)
        with pytest.raises(source_inventory.InventoryUnavailable) as rejected:
            source_inventory.get_inventory(candidate_instrument(), engine)
        assert rejected.value.code == "SOURCE_INVENTORY_STORAGE_UNAVAILABLE"
        assert rejected.value.status == 503
        assert observed == ["on", "repeatable read", "25006"]
        assert secret not in str(rejected.value)
        assert attempted_key not in str(rejected.value)
        assert state() == before
    finally:
        engine.dispose()
