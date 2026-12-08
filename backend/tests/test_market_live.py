"""Opt-in, real anonymous source through two real worker process lifetimes.

Use a new dedicated database, separate from time-injected synthetic suites.
No source approvals, market prices, calendars or service clocks are mocked.
"""

import os
import subprocess
import sys
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from laicai.main import create_app
from laicai.market.baostock_review import SOURCE_ID
from laicai.market.catalog import CANDIDATE_ID
from laicai.market.collection import load_provider
from laicai.market.history import load_view, snapshot_bars
from laicai.market.models import (
    BarRevision,
    CalendarSnapshot,
    DataSnapshot,
    Observation,
    SnapshotBar,
)
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.models import ResearchRun

pytestmark = pytest.mark.integration


def test_real_etf_automatic_observation_survives_worker_restart():
    if os.environ.get("LAICAI_MARKET_LIVE_E2E") != "1":
        pytest.skip("Set LAICAI_MARKET_LIVE_E2E=1 and a separate real-source acceptance database")
    url = os.environ.get("LAICAI_MARKET_LIVE_DATABASE_URL")
    assert url, "A separate live-source acceptance database is required"
    settings = Settings(database_url=SecretStr(url), market_collection_enabled=True)
    engine = create_database_engine(settings)
    assert "test" in (engine.url.database or "").lower().split("_")
    environment = {
        **os.environ,
        "LAICAI_DATABASE_URL": url,
        "LAICAI_MARKET_COLLECTION_ENABLED": "1",
    }
    # Do not propagate full synthetic-suite configuration to the real worker.
    environment.pop("LAICAI_TEST_DATABASE_URL", None)
    root = Path(__file__).resolve().parents[2]

    def run_worker():
        result = subprocess.run(
            [sys.executable, "-m", "laicai.worker", "--research-only", "--once"],
            cwd=root,
            env=environment,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=90,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        assert result.returncode == 0, "Real-source research worker did not complete"

    def counts():
        with Session(engine) as session:
            return tuple(
                session.scalar(select(func.count()).select_from(model))
                for model in (
                    BarRevision,
                    CalendarSnapshot,
                    DataSnapshot,
                    SnapshotBar,
                    Observation,
                    ResearchRun,
                )
            )

    try:
        run_worker()
        first_counts = counts()
        with Session(engine) as session:
            view = load_view(session, CANDIDATE_ID)
            assert view is not None and view.strategy is not None
            assert view.snapshot.data_mode == "real"
            bars = snapshot_bars(session, view.snapshot.id)
            assert len(bars) >= 20
            assert {bar.source_id for bar in bars} == {SOURCE_ID}
            provider = load_provider(engine, now=datetime.now(UTC))
            assert provider is not None
            expected = [
                item.trading_date
                for item in provider.calendar.sessions
                if provider.source.covered_start <= item.trading_date <= view.snapshot.decision_date
            ]
            assert [bar.trading_date for bar in bars] == expected
            assert view.strategy.ma5 == sum((bar.close for bar in bars[-5:]), Decimal(0)) / 5
            assert view.strategy.ma20 == sum((bar.close for bar in bars[-20:]), Decimal(0)) / 20
            assert view.strategy.status == (
                "bullish" if view.strategy.ma5 > view.strategy.ma20 else "neutral"
            )
            old_context = view.context()
            run = session.get(ResearchRun, view.strategy.run_id)
            assert run.status == "succeeded" and run.attempt >= 1
        # A second independent process loads local metadata and does not republish.
        run_worker()
        assert counts() == first_counts
        with TestClient(create_app(settings)) as client:
            catalog = client.get("/api/v1/instruments").json()
            identity = next(item for item in catalog["items"] if item["id"] == CANDIDATE_ID)
            assert catalog["catalog_source"] == "registered_catalog"
            assert identity["verification_status"] == "verified"
            response = client.get(f"/api/v1/instruments/{CANDIDATE_ID}/overview")
            assert response.status_code == 200
            overview = response.json()
            assert overview["data_mode"] == "real" and overview["view_context"] == old_context
            state = client.get("/api/v1/research/collection-status").json()
            assert state["status"] == "configured" and state["worker_status"] == "online"
            assert state["simulation_enabled"] is False
            assert client.get("/api/v1/ready").json()["collection_enabled"] is True
    finally:
        engine.dispose()
