"""Opt-in real-price, read-only inventory audit; never seed or launch a Worker."""

import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from restore_test_support import fingerprint
from sqlalchemy import text

from laicai.main import create_app
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine

pytestmark = pytest.mark.integration
ROOT = Path(__file__).resolve().parents[2]
SOURCE = "laicai_test_predictions_real20261011"
RESTORED = "laicai_test_predictions_real_restore20261011"


def database_fingerprint(engine, expected):
    with engine.connect() as connection:
        driver = connection.connection.driver_connection
        value = fingerprint(driver)
        assert driver.execute("SELECT current_database()").fetchone()[0] == expected
        return value


def test_existing_real_snapshots_have_identical_read_only_inventory_after_restore():
    if os.environ.get("LAICAI_SOURCE_INVENTORY_LIVE_E2E") != "1":
        pytest.skip("Set LAICAI_SOURCE_INVENTORY_LIVE_E2E=1 for dedicated real-price databases")
    assert os.environ.get("LAICAI_E2E_DATABASE_ISOLATED") == "1"
    declared = [
        os.environ.get("LAICAI_SOURCE_INVENTORY_DATABASE_URL"),
        os.environ.get("LAICAI_SOURCE_INVENTORY_RESTORE_DATABASE_URL"),
    ]
    assert all(declared), "Both dedicated database URLs are required"
    artifact = ROOT / "artifacts" / "source-inventory-live-20261011.json"
    baseline = json.loads(artifact.read_text(encoding="utf-8")) if artifact.is_file() else None
    reports, fingerprints = [], {}
    for url, expected in zip(declared, (SOURCE, RESTORED), strict=True):
        settings = Settings(database_url=SecretStr(url), market_collection_enabled=False)
        engine = create_database_engine(settings)
        try:
            assert engine.url.database == expected
            before = database_fingerprint(engine, expected)
            if baseline is not None:
                assert before == baseline["fingerprints"][expected]
            with engine.connect() as connection:
                assert connection.scalar(text("SELECT count(*) FROM simulation_accounts")) == 0
            with TestClient(create_app(settings)) as client:
                result = client.get(
                    "/api/v1/simulations/sources", params={"instrument_id": "XSHG:510300"}
                )
                assert result.status_code == 200
                assert result.headers["cache-control"] == "no-store"
                report = result.json()
                assert report["contract"] == "simulation-source-inventory/v1"
                assert report["formal_data_ready"] is False
                assert report["simulation_enabled"] is False
                entries = {item["category"]: item for item in report["items"]}
                assert set(entries) == {"market", "calendar", "opening", "actions", "rules"}
                market, calendar = entries["market"], entries["calendar"]
                assert market["record_status"] == calendar["record_status"] == "present"
                assert market["record_count"] == 183
                assert market["coverage_start"] == "2026-01-05"
                assert market["coverage_end"] == "2026-10-09"
                assert market["received_at"] is not None
                assert market["source_published_at"] is None
                assert calendar["coverage_start"] == "2026-01-01"
                assert calendar["coverage_end"] == "2026-12-31"
                assert calendar["as_of"] is not None
                assert calendar["received_at"] is None
                for category in ("opening", "actions", "rules"):
                    item = entries[category]
                    assert item["record_status"] == "missing"
                    assert item["record_count"] is None
                    assert item["evidence_id"] is None
                    assert item["blockers"]
                for query in (
                    "instrument_id=XSHG%3A510300&now=2099-01-01",
                    "instrument_id=XSHG%3A510300&instrument_id=XSHG%3A510300",
                    "instrument_id=TEST%3A510300",
                ):
                    refused = client.get("/api/v1/simulations/sources?" + query)
                    assert refused.status_code in (403, 404, 422)
                gate = client.get(
                    "/api/v1/simulations/readiness", params={"instrument_id": "XSHG:510300"}
                )
                assert gate.status_code == 200
                catalog = client.get("/api/v1/instruments")
                assert catalog.status_code == 200
                identity = next(
                    item for item in catalog.json()["items"] if item["id"] == "XSHG:510300"
                )
                assert identity["verification_status"] == "verified"
                assert gate.json()["verification_status"] == identity["verification_status"]
                assert gate.json()["formal_data_ready"] is False
                assert gate.json()["simulation_enabled"] is False
                reports.append({key: value for key, value in report.items() if key != "checked_at"})
            after = database_fingerprint(engine, expected)
            assert after == before
            fingerprints[expected] = before
        finally:
            engine.dispose()
    assert reports[0] == reports[1]
    assert fingerprints[SOURCE] == fingerprints[RESTORED]
    artifact.parent.mkdir(parents=True, exist_ok=True)
    artifact.write_text(
        json.dumps(
            {
                "verified": True,
                "worker_started": False,
                "all_tables_and_schema_unchanged": True,
                "restored_inventory_identical": True,
                "report": reports[0],
                "fingerprints": fingerprints,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
