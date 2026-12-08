"""Opt-in real-clock, real-price registered observations in a dedicated restored DB.

This creates two acceptance-owned strategies, never accounts or orders. It does
not approve sources, inject clocks, replace prices or modify the daily database.
"""

import os
import subprocess
import sys
from decimal import Decimal, localcontext
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from laicai.main import create_app
from laicai.market.models import BarRevision, SnapshotBar
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.research.strategies import registry, service
from laicai.research.strategies.observation_models import StrategyObservation

pytestmark = pytest.mark.integration


def test_real_registered_strategies_run_with_two_worker_lifetimes():
    if os.environ.get("LAICAI_REGISTERED_LIVE_E2E") != "1":
        pytest.skip("Set LAICAI_REGISTERED_LIVE_E2E=1 with a dedicated real-price acceptance DB")
    url = os.environ.get("LAICAI_REGISTERED_LIVE_DATABASE_URL")
    assert url, "Separate registered-strategy live database required"
    settings = Settings(database_url=SecretStr(url), market_collection_enabled=True)
    engine = create_database_engine(settings)
    assert "test" in (engine.url.database or "").lower().split("_")
    root = Path(__file__).resolve().parents[2]
    environment = {
        **os.environ,
        "LAICAI_DATABASE_URL": url,
        "LAICAI_MARKET_COLLECTION_ENABLED": "1",
    }
    environment.pop("LAICAI_TEST_DATABASE_URL", None)

    def worker():
        result = subprocess.run(
            [sys.executable, "-m", "laicai.worker", "--research-only", "--once"],
            cwd=root,
            env=environment,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=90,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        assert result.returncode == 0, (
            "Registered real-price worker failed in isolated acceptance DB"
        )

    def count():
        with Session(engine) as session:
            return session.scalar(select(func.count()).select_from(StrategyObservation))

    try:
        with engine.connect() as connection:
            assert connection.scalar(text("SELECT current_database()")) == engine.url.database
            assert connection.scalar(text("SELECT count(*) FROM simulation_accounts")) == 0
        releases = []
        with TestClient(create_app(settings), base_url="http://127.0.0.1:8000") as client:
            for template in service.templates():
                algorithm = template["id"]
                config = {
                    **template["default_config"],
                    "name": "真实验收 · " + template["name"],
                    "hypothesis": "独立验收库中的真实行情观察，不是投资建议，不开户或交易。",
                }
                prefix = "registered-live-20261011-" + algorithm
                draft = client.post(
                    "/api/v1/strategies/drafts",
                    json={"config": config, "idempotency_key": prefix + "-create"},
                )
                assert draft.status_code == 200
                draft_id = draft.json()["id"]
                checked = client.post(
                    f"/api/v1/strategies/drafts/{draft_id}/validate",
                    json={"expected_revision": 1, "idempotency_key": prefix + "-validate"},
                )
                assert checked.status_code == 200 and checked.json()["status"] == "validated"
                published = client.post(
                    f"/api/v1/strategies/drafts/{draft_id}/publish",
                    json={"expected_revision": 1, "idempotency_key": prefix + "-publish"},
                )
                assert published.status_code == 200
                release = published.json()
                enabled = client.put(
                    f"/api/v1/strategies/instances/{release['id']}",
                    json={
                        "expected_revision": 1,
                        "desired_state": "running",
                        "idempotency_key": prefix + "-enable",
                    },
                )
                assert enabled.status_code == 200
                releases.append(release)
            worker()
            first_count = count()
            assert first_count == 2
            worker()
            assert count() == first_count
            for release in releases:
                runtime = client.get(f"/api/v1/strategies/releases/{release['id']}/runtime")
                assert runtime.status_code == 200
                state = runtime.json()
                assert state["worker_status"] == "online" and state["registered"] is True
                assert state["instance"]["actual_state"] == "running"
                latest = state["latest_observation"]
                assert latest["release_id"] == release["id"]
                assert latest["strategy_version_id"] == release["strategy_version_id"]
                assert latest["data_mode"] == "real" and latest["status"] == "valid"
                assert latest["config_hash"] == release["config_hash"]
                with Session(engine) as session:
                    bars = list(
                        session.scalars(
                            select(BarRevision)
                            .join(SnapshotBar, SnapshotBar.bar_id == BarRevision.id)
                            .where(SnapshotBar.snapshot_id == latest["inputs"]["snapshot_id"])
                            .order_by(SnapshotBar.position)
                        )
                    )
                    assert len(bars) == latest["inputs"]["sample_count"] >= 21
                    expected = registry.evaluate(
                        release["config"]["algorithm_id"],
                        release["config"]["parameters"],
                        [bar.close for bar in bars],
                    )
                    assert latest["direction"] == expected.direction
                    assert Decimal(latest["target_weight"]) == expected.target_weight
                    assert Decimal(latest["cash_weight"]) == expected.cash_weight
                    with localcontext() as context:
                        context.prec = 50
                        if release["config"]["algorithm_id"] == "dual-ma":
                            assert (
                                Decimal(latest["metrics"][0]["value"])
                                == sum((bar.close for bar in bars[-5:]), Decimal(0)) / 5
                            )
                        else:
                            assert (
                                Decimal(latest["metrics"][0]["value"])
                                == bars[-1].close / bars[-21].close - 1
                            )
                history = client.get(
                    f"/api/v1/strategies/releases/{release['id']}/observations"
                ).json()
                assert [item["id"] for item in history["items"]] == [latest["id"]]
                frozen = client.get(
                    f"/api/v1/strategies/releases/{release['id']}/observations",
                    params={"context": history["context"]},
                ).json()
                assert frozen == history
            with engine.connect() as connection:
                assert connection.scalar(text("SELECT count(*) FROM simulation_accounts")) == 0
                assert connection.scalar(text("SELECT count(*) FROM predictions")) == 0
    finally:
        engine.dispose()
