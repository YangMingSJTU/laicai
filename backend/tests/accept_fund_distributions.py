"""Retained real-source acceptance; no Worker, fake clock, source override or trading.

The operator restores the verified T12 backup into this new database and applies
0027 explicitly. Capture precedes collection; all subsequent audits are read-only.
"""

import argparse
import json
import os
from decimal import Decimal
from pathlib import Path

from accept_account_matrix import fingerprint, store_new
from accept_comparison_ui import read_only_app
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from laicai.execution import corporate_sources
from laicai.market.distribution_contract import digest
from laicai.market.distribution_models import FundDistributionSnapshot
from laicai.market.distributions import load_page
from laicai.market.models import BarRevision, Instrument
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.health import database_health

DATABASE = "laicai_test_fund_distributions_live20261011"
ROOT = Path(__file__).resolve().parents[2]
BASELINE = ROOT / "artifacts" / "fund-distributions-before-20261011.json"
AUDIT = ROOT / "artifacts" / "fund-distributions-accepted-20261011.json"
KNOWN_PDF = "c8ff747d02fa90db72320458c38249f73720b932d61b7e088f033583aab63992"


def checked_engine(settings):
    if any(
        os.environ.get(flag) != "1"
        for flag in ("LAICAI_DISTRIBUTIONS_LIVE_E2E", "LAICAI_E2E_DATABASE_ISOLATED")
    ):
        raise RuntimeError("DISTRIBUTION_EXPLICIT_ISOLATION_REQUIRED")
    engine = create_database_engine(settings)
    if (engine.url.host, engine.url.port, engine.url.database) != ("127.0.0.1", 15432, DATABASE):
        engine.dispose()
        raise RuntimeError("DISTRIBUTION_EXACT_DATABASE_REQUIRED")
    with engine.connect() as connection:
        if connection.scalar(text("SELECT current_database()")) != DATABASE:
            raise RuntimeError("DISTRIBUTION_CONNECTED_DATABASE_MISMATCH")
    if database_health(engine).status != "ready":
        raise RuntimeError("DISTRIBUTION_MIGRATIONS_REQUIRED")
    return engine


def capture(engine):
    if BASELINE.exists() or AUDIT.exists():
        raise RuntimeError("DISTRIBUTION_NEW_BASELINE_REQUIRED")
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(FundDistributionSnapshot)) == 0
        identity = session.get(Instrument, "XSHG:510300")
        assert identity.verification_status == "verified"
        assert session.scalar(select(func.count()).select_from(BarRevision)) == 183
        capabilities = identity.capabilities
    store_new(BASELINE, {"fingerprint": fingerprint(engine), "capabilities": capabilities})


def audit(engine, settings):
    baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
    before = fingerprint(engine)
    allowed = {"fund_distribution_snapshots", "instruments", "platform_metadata"}
    assert set(before) == set(baseline["fingerprint"])
    assert all(
        value == baseline["fingerprint"][name]
        for name, value in before.items()
        if name not in allowed
    ), "unrelated data or schema changed"
    assert not corporate_sources.PROVIDERS
    assert not corporate_sources.TRUSTED_REGISTRY.approvals
    assert not corporate_sources.FINALIZATION_APPROVALS
    with Session(engine) as session:
        session.execute(text("SET TRANSACTION READ ONLY"))
        assert session.scalar(select(func.count()).select_from(FundDistributionSnapshot)) == 1
        page = load_page(session, "XSHG:510300")
        assert len(page["items"]) == page["summary"]["record_count"] == 1
        record = page["items"][0]
        assert record["cash_per_unit"] == "0.123"
        assert record["record_date"] == "2026-01-16"
        assert record["ex_date"] == "2026-01-19"
        assert record["payment_date"] == "2026-01-27"
        assert record["document_sha256"] == KNOWN_PDF
        assert page["summary"]["distribution_yield_ttm"] is None
        assert page["summary"]["ttm_cash_per_unit"] is None
        assert page["summary"]["history_complete"] is False
        capabilities = session.get(Instrument, "XSHG:510300").capabilities
        assert {k: v for k, v in capabilities.items() if k != "distributions"} == {
            k: v for k, v in baseline["capabilities"].items() if k != "distributions"
        }
    with TestClient(read_only_app(settings)) as client:
        response = client.get("/api/v1/instruments/XSHG:510300/distributions")
        assert response.status_code == 200 and response.json() == page
        market = client.get("/api/v1/instruments/XSHG:510300/overview")
        assert market.status_code == 200
        assert Decimal(market.json()["quote"]["close"]) == Decimal("4.385")
        assert client.post("/api/v1/simulations").status_code == 405
    after = fingerprint(engine)
    assert before == after
    return {
        "verified": True,
        "database": DATABASE,
        "snapshot_id": page["snapshot_id"],
        "data_mode": "real",
        "records": page["items"],
        "summary": page["summary"],
        "as_of": page["as_of"],
        "real_bars": 183,
        "unchanged_other_tables": len(before) - 1 - len(allowed),
        "readonly_fingerprint": digest(before),
        "worker_started": False,
        "simulation_enabled": False,
    }


def create_preview():
    settings = Settings().model_copy(
        update={
            "static_dir": ROOT / "frontend" / "dist",
            "market_collection_enabled": False,
            "fund_distributions_enabled": False,
        }
    )
    engine = checked_engine(settings)
    try:
        result = audit(engine, settings)
        expected = json.loads(AUDIT.read_text(encoding="utf-8"))
        if result != expected:
            raise RuntimeError("DISTRIBUTION_RETAINED_BASELINE_CHANGED")
    finally:
        engine.dispose()
    return read_only_app(settings)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("stage", choices=("capture", "audit"))
    args = parser.parse_args()
    settings = Settings()
    engine = checked_engine(settings)
    try:
        if args.stage == "capture":
            capture(engine)
            print("Retained pre-collection baseline captured")
        else:
            result = audit(engine, settings)
            if AUDIT.exists():
                assert json.loads(AUDIT.read_text(encoding="utf-8")) == result
            else:
                store_new(AUDIT, result)
            print(json.dumps(result, ensure_ascii=True))
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
