"""Explicit opt-in acceptance using restored real data, never synthetic XSHG prices.

Run only against a dedicated copy of the verified T12 backup. No future clock,
source network call, approval override, continuous worker, account or prediction.
"""

import copy
import json
import os
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest
from backtest_live_audit import audit_dual_ma_price_only
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from laicai.main import create_app
from laicai.market.history import load_view
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.research.backtest.types import input_from_dict, input_to_dict
from laicai.research.backtests import service
from laicai.research.backtests.baostock_dataset import register_reviewed_dataset
from laicai.research.backtests.models import BacktestDataset, BacktestReportRecord, BacktestRun
from laicai.research.strategies import service as strategies
from laicai.research.strategies.schemas import CreateDraft, RevisionCommand, StrategyConfig

pytestmark = pytest.mark.integration
PROTECTED = (
    "bar_revisions",
    "data_snapshots",
    "observations",
    "strategy_observations",
    "predictions",
    "prediction_evaluations",
    "simulation_accounts",
    "simulation_facts",
)


def protected_counts(session):
    return {table: session.scalar(text(f"SELECT count(*) FROM {table}")) for table in PROTECTED}


def test_real_bounded_backtest_worker_restart_and_source_isolation():
    if (
        os.environ.get("LAICAI_BACKTEST_LIVE_ACCEPTANCE") != "1"
        or os.environ.get("LAICAI_E2E_DATABASE_ISOLATED") != "1"
    ):
        pytest.skip("Real backtest requires explicit opt-in and an isolated restored real database")
    url = os.environ.get("LAICAI_TEST_DATABASE_URL")
    assert url, "Dedicated PostgreSQL URL is required"
    settings = Settings(database_url=SecretStr(url), market_collection_enabled=False)
    engine = create_database_engine(settings)
    assert engine.url.database.startswith("laicai_test_backtests_live")
    try:
        with Session(engine) as session, session.begin():
            assert (
                session.scalar(text("SELECT count(*) FROM data_snapshots WHERE data_mode<>'real'"))
                == 0
            )
            assert (
                session.scalar(text("SELECT count(*) FROM bar_revisions WHERE data_mode<>'real'"))
                == 0
            )
            before = protected_counts(session)
            assert before["bar_revisions"] >= 116
            assert before["simulation_accounts"] == before["predictions"] == 0
            view = load_view(session, "XSHG:510300")
            assert view
            dataset = register_reviewed_dataset(session, view.id)
            assert register_reviewed_dataset(session, view.id).id == dataset.id
            assert dataset.derived_export_allowed is False
            source_spec = input_from_dict(dataset.input)
            assert len(source_spec.bars) == 116
            assert all(bar.available_at is None for bar in source_spec.bars)
            assert min(bar.captured_at for bar in source_spec.bars) > source_spec.end_at
            assert source_spec.decision_delay_minutes == 180
            assert source_spec.corporate_action_coverage.complete
            assert not source_spec.dividends and not source_spec.splits
            # A matching reviewed label never authorizes a wider or altered input.
            altered = (
                replace(source_spec, initial_cash=source_spec.initial_cash + 1),
                replace(source_spec, decision_delay_minutes=30),
                replace(
                    source_spec,
                    corporate_action_coverage=replace(
                        source_spec.corporate_action_coverage, complete=False
                    ),
                ),
                replace(
                    source_spec,
                    rules=replace(source_spec.rules, minimum_fee=source_spec.rules.minimum_fee + 1),
                ),
                replace(
                    source_spec,
                    bars=(
                        replace(source_spec.bars[0], volume=source_spec.bars[0].volume + 1),
                        *source_spec.bars[1:],
                    ),
                ),
            )
            for changed in altered:
                forged = BacktestDataset(
                    id=dataset.id,
                    instrument_id=dataset.instrument_id,
                    data_mode="real",
                    input=input_to_dict(changed),
                    evidence=copy.deepcopy(dataset.evidence),
                )
                with pytest.raises(service.BacktestConflict, match="SEALED_INPUT_MISMATCH"):
                    service.check_dataset(session, forged)
            config = copy.deepcopy(strategies.templates()[0]["default_config"])
            config["name"] = "真实历史验收 · 双均线 · 18:00"
            config["timing"]["delay_minutes"] = 180
            config["note"] = "受限历史研究；不启动观察、预测或模拟。"
            suffix = service.digest(
                {"dataset": dataset.id, "environment": service.environment_manifest()}
            )
            draft = strategies.create_draft(
                session,
                CreateDraft(
                    config=StrategyConfig.model_validate(config),
                    idempotency_key="live-backtest-draft-" + suffix,
                ),
            )
            strategies.validate_draft(
                session,
                draft["id"],
                RevisionCommand(
                    expected_revision=1, idempotency_key="live-backtest-validate-" + suffix
                ),
            )
            release = strategies.publish_draft(
                session,
                draft["id"],
                RevisionCommand(
                    expected_revision=1, idempotency_key="live-backtest-publish-" + suffix
                ),
            )
            dataset_id = dataset.id
        with TestClient(create_app(settings), base_url="http://127.0.0.1:8030") as client:
            directory = client.get("/api/v1/backtests/datasets?instrument_id=XSHG:510300")
            assert directory.status_code == 200
            assert any(item["id"] == dataset_id for item in directory.json()["items"])
            body = {
                "release_id": release["id"],
                "dataset_id": dataset_id,
                "initial_cash": "100000",
                "idempotency_key": "live-backtest-run-" + suffix,
            }
            created = client.post("/api/v1/backtests/runs", json=body)
            assert created.status_code == 200, created.text
            run_id = created.json()["id"]
            duplicate = client.post("/api/v1/backtests/runs", json=body)
            assert duplicate.status_code == 200 and duplicate.json()["id"] == run_id
            env = os.environ.copy()
            env["LAICAI_DATABASE_URL"] = settings.require_database_url()
            env["LAICAI_MARKET_COLLECTION_ENABLED"] = "0"
            previous = None
            for _ in range(2):
                worker = subprocess.run(
                    [sys.executable, "-m", "laicai.worker", "--research-only", "--once"],
                    cwd=Path(__file__).resolve().parents[1],
                    env=env,
                    capture_output=True,
                    timeout=60,
                    creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
                )
                assert worker.returncode == 0, (
                    "Finite research worker failed; inspect safe reason codes"
                )
                with Session(engine) as session:
                    run = session.get(BacktestRun, run_id)
                    assert run.status == "succeeded", (run.status, run.reason_code)
                    record = session.get(BacktestReportRecord, run.report_id)
                    payload = copy.deepcopy(record.payload)
                    report_id = record.id
                serialized = json.dumps(payload, sort_keys=True)
                if previous is not None:
                    assert previous == (report_id, serialized)
                previous = (report_id, serialized)
            result = payload["result"]
            frozen_spec = input_from_dict(payload["result"]["manifest"]["input"])
            audited = audit_dual_ma_price_only(frozen_spec, payload)
            assert result["status"] == "completed" and result["research_quality"] == "limited"
            assert result["strategy_metrics"]["fill_count"] > 0
            assert result["benchmark_metrics"]["fill_count"] == 1
            assert "HISTORICAL_AVAILABILITY_ASSUMED_AFTER_CLOSE" in result["warnings"]
            public = client.get(f"/api/v1/backtests/reports/{report_id}")
            assert public.status_code == 200
            public_input = public.json()["result"]["manifest"]["input"]
            assert "bars" not in public_input and public_input["bars_summary"]["count"] == 116
            assert public.json()["dataset_basis"]["unknown_publication_count"] == 116
            for extension in ("json", "csv"):
                denied = client.get(
                    f"/api/v1/backtests/reports/{report_id}/export?format={extension}"
                )
                assert denied.status_code == 403
                assert denied.json()["detail"]["code"] == "DERIVED_EXPORT_NOT_ALLOWED"
            with Session(engine) as session:
                assert protected_counts(session) == before
                assert (
                    len(
                        session.scalars(
                            select(BacktestReportRecord).where(
                                BacktestReportRecord.run_id == run_id
                            )
                        ).all()
                    )
                    == 1
                )
            print(
                json.dumps(
                    {
                        "run_id": run_id,
                        "report_id": report_id,
                        "dataset_id": dataset_id,
                        "strategy": result["strategy_metrics"],
                        "benchmark": result["benchmark_metrics"],
                        "quality": "limited",
                        "independent_audit": audited,
                    },
                    ensure_ascii=False,
                )
            )
    finally:
        engine.dispose()
