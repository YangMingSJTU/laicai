"""Real database + independent worker acceptance for sealed historical reports."""

import copy
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from test_backtest_engine import make_input

from laicai.main import create_app
from laicai.market.models import Instrument
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.tasks import create_task_app
from laicai.research.backtest.engine import report_to_dict, run_backtest
from laicai.research.backtest.types import input_from_dict
from laicai.research.backtests import jobs, service
from laicai.research.backtests.models import BacktestDataset, BacktestReportRecord, BacktestRun
from laicai.research.backtests.schemas import CreateBacktest
from laicai.research.strategies import service as strategies
from laicai.research.strategies.schemas import CreateDraft, RevisionCommand, StrategyConfig

pytestmark = pytest.mark.integration


def key():
    return "backtest-test-" + uuid4().hex


@pytest.fixture
def workspace():
    url = os.environ.get("LAICAI_TEST_DATABASE_URL")
    if not url:
        pytest.skip("A migrated isolated PostgreSQL test database is required")
    settings = Settings(database_url=SecretStr(url))
    engine = create_database_engine(settings)
    assert "test" in engine.url.database.lower().split("_")
    identity = "TEST:" + uuid4().hex
    with Session(engine) as session, session.begin():
        session.add(
            Instrument(
                id=identity,
                symbol=identity[5:],
                venue="TEST",
                name="历史研究隔离夹具",
                asset_type="etf",
                currency="CNY",
                timezone="UTC",
                verification_status="fixture",
                capabilities={},
            )
        )
        session.flush()
        config = StrategyConfig.model_validate(
            {
                **strategies.templates()[0]["default_config"],
                "instrument_ids": [identity],
                "parameters": {"fast_period": 1, "slow_period": 2},
                "minimum_history": 2,
            }
        )
        draft = strategies.create_draft(session, CreateDraft(config=config, idempotency_key=key()))
        strategies.validate_draft(
            session, draft["id"], RevisionCommand(expected_revision=1, idempotency_key=key())
        )
        release = strategies.publish_draft(
            session, draft["id"], RevisionCommand(expected_revision=1, idempotency_key=key())
        )
        spec = replace(make_input(manual=False), instrument_id=identity)
        dataset = service.register_dataset(
            session,
            spec,
            label="合成日历与价格研究",
            evidence={"kind": "synthetic", "test_id": identity},
        )
        dataset_id = dataset.id
    task = create_task_app(settings, synchronous=True).tasks["research.backtest"]
    body = CreateBacktest(release_id=release["id"], dataset_id=dataset_id, idempotency_key=key())
    yield engine, task, body, settings
    with Session(engine) as session, session.begin():
        for run_id in session.scalars(
            select(BacktestRun.id).where(
                BacktestRun.dataset_id == dataset_id, BacktestRun.status.in_(jobs.ACTIVE)
            )
        ).all():
            jobs.cancel(session, run_id)
    engine.dispose()


def new_run(workspace, body=None):
    engine, task, default, _ = workspace
    with Session(engine) as session, session.begin():
        run = service.create_run(session, body or default, task)
        return run.id, run.attempt, run.token


def result(workspace, run_id):
    with Session(workspace[0]) as session:
        run = session.get(BacktestRun, run_id)
        report = session.get(BacktestReportRecord, run.report_id) if run.report_id else None
        return service.run_dict(run), copy.deepcopy(report.payload) if report else None


def test_business_and_queue_share_rollback(workspace):
    engine, task, body, _ = workspace
    with Session(engine) as session:
        with pytest.raises(RuntimeError):
            with session.begin():
                before = session.scalar(text("SELECT count(*) FROM procrastinate_jobs"))
                service.create_run(session, body, task)
                assert session.scalar(text("SELECT count(*) FROM procrastinate_jobs")) == before + 1
                raise RuntimeError("rollback")
    with Session(engine) as session:
        assert (
            session.scalar(
                select(BacktestRun).where(BacktestRun.idempotency_key == body.idempotency_key)
            )
            is None
        )
        assert session.scalar(text("SELECT count(*) FROM procrastinate_jobs")) == before


def test_enqueue_failure_leaves_no_business_record(workspace):
    class BadTask:
        def configure(self, **kwargs):
            raise RuntimeError("queue unavailable")

    engine, _, body, _ = workspace
    with pytest.raises(RuntimeError), Session(engine) as session, session.begin():
        service.create_run(session, body, BadTask())
    with Session(engine) as session:
        assert (
            session.scalar(
                select(BacktestRun).where(BacktestRun.idempotency_key == body.idempotency_key)
            )
            is None
        )


def test_concurrent_idempotent_create_queues_once(workspace):
    engine, _, body, _ = workspace
    with Session(engine) as session:
        before = session.scalar(text("SELECT count(*) FROM procrastinate_jobs"))
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: new_run(workspace), range(2)))
    assert results[0] == results[1]
    with Session(engine) as session:
        assert session.scalar(text("SELECT count(*) FROM procrastinate_jobs")) == before + 1
    changed = body.model_copy(update={"initial_cash": body.initial_cash + 1})
    with pytest.raises(service.BacktestConflict, match="IDEMPOTENCY_CONFLICT"):
        new_run(workspace, changed)


def test_duplicate_worker_delivery_creates_one_immutable_report(workspace):
    engine = workspace[0]
    ticket = new_run(workspace)
    jobs.execute(engine, *ticket)
    first, payload = result(workspace, ticket[0])
    assert first["status"] == "succeeded", first
    assert payload["kind"] == "historical_backtest" and payload["data_mode"] == "fixture"
    jobs.execute(engine, *ticket)
    assert result(workspace, ticket[0]) == (first, payload)
    with Session(engine) as session:
        assert (
            session.scalar(
                select(func.count())
                .select_from(BacktestReportRecord)
                .where(BacktestReportRecord.run_id == ticket[0])
            )
            == 1
        )
        frozen = input_from_dict(session.get(BacktestRun, ticket[0]).request["input"])
    assert payload["result"] == report_to_dict(run_backtest(frozen))


@pytest.mark.parametrize("after_claim", [False, True])
def test_cancel_fences_queued_and_running_work(workspace, after_claim):
    engine = workspace[0]
    ticket = new_run(workspace)
    if after_claim:
        assert jobs.claim(engine, *ticket)
    with Session(engine) as session, session.begin():
        first = service.run_dict(jobs.cancel(session, ticket[0]))
        assert service.run_dict(jobs.cancel(session, ticket[0])) == first
    assert not jobs.publish(engine, *ticket, {"must_not_be_saved": True})
    jobs.execute(engine, *ticket)
    assert result(workspace, ticket[0])[0]["status"] == "cancelled"
    assert result(workspace, ticket[0])[1] is None


def test_expired_attempt_is_recovered_and_old_token_cannot_publish(workspace):
    engine, task, _, _ = workspace
    ticket = new_run(workspace)
    start = jobs.utc_now()
    assert jobs.claim(engine, *ticket, now=start)
    assert jobs.recover(engine, task, now=start + jobs.LEASE + timedelta(seconds=1)) >= 1
    assert not jobs.publish(engine, *ticket, {}, now=start + jobs.LEASE + timedelta(seconds=2))
    with Session(engine) as session:
        run = session.get(BacktestRun, ticket[0])
        current = (run.id, run.attempt, run.token)
    assert current[1] == 2 and current[2] != ticket[2]
    jobs.execute(engine, *current)
    assert result(workspace, ticket[0])[0]["status"] == "succeeded"


def test_retry_budget_is_bounded(workspace):
    engine, task, _, _ = workspace
    ticket = new_run(workspace)
    at = jobs.utc_now()
    for count in (2, 3, 4):
        at += jobs.LEASE + timedelta(seconds=1)
        jobs.recover(engine, task, now=at)
        run, _ = result(workspace, ticket[0])
        assert run["attempt"] == min(count, 3)
    assert run["status"] == "failed" and run["reason_code"] == "ATTEMPTS_EXHAUSTED"


def test_environment_change_does_not_silently_use_new_engine(workspace, monkeypatch):
    ticket = new_run(workspace)
    monkeypatch.setattr(service, "environment_manifest", lambda: {"different": True})
    jobs.execute(workspace[0], *ticket)
    run, payload = result(workspace, ticket[0])
    assert run["status"] == "failed" and run["reason_code"] == "FROZEN_ENVIRONMENT_UNAVAILABLE"
    assert payload is None


@pytest.mark.parametrize(
    "table,column,value",
    [
        ("backtest_datasets", "label", "changed"),
        ("backtest_reports", "payload", "{}"),
        ("backtest_runs", "status", "queued"),
    ],
)
def test_immutable_inputs_reports_and_finished_runs(workspace, table, column, value):
    ticket = new_run(workspace)
    jobs.execute(workspace[0], *ticket)
    run, _ = result(workspace, ticket[0])
    identity = {
        "backtest_datasets": workspace[2].dataset_id,
        "backtest_reports": run["report_id"],
        "backtest_runs": ticket[0],
    }[table]
    with pytest.raises(DBAPIError), Session(workspace[0]) as session, session.begin():
        session.execute(
            text(f"UPDATE {table} SET {column}=:value WHERE id=:id"),
            {"value": value, "id": identity},
        )


def test_revision_requires_reason_and_keeps_prior_report(workspace):
    first = new_run(workspace)
    jobs.execute(workspace[0], *first)
    old_run, old_report = result(workspace, first[0])
    body = workspace[2].model_copy(
        update={"idempotency_key": key(), "replaces_report_id": old_run["report_id"]}
    )
    with pytest.raises(service.BacktestConflict, match="REVISION_REASON_REQUIRED"):
        new_run(workspace, body)
    body = body.model_copy(
        update={"revision_reason": "复核费用假设", "initial_cash": body.initial_cash + 1}
    )
    second = new_run(workspace, body)
    jobs.execute(workspace[0], *second)
    new, payload = result(workspace, second[0])
    assert new["report_id"] != old_run["report_id"]
    assert payload["replaces_report_id"] == old_run["report_id"]
    assert result(workspace, first[0]) == (old_run, old_report)


def test_api_create_report_export_omits_raw_data_and_origin_guard(workspace):
    engine, _, body, settings = workspace
    with TestClient(create_app(settings), base_url="http://127.0.0.1:8000") as client:
        blocked = client.post(
            "/api/v1/backtests/runs",
            json=body.model_dump(mode="json"),
            headers={"Origin": "https://evil.invalid"},
        )
        assert blocked.status_code == 403
        response = client.post("/api/v1/backtests/runs", json=body.model_dump(mode="json"))
        assert response.status_code == 200, response.text
        created = response.json()
        assert created["created_at"].endswith("+00:00")
        assert created["updated_at"].endswith("+00:00")
        with Session(engine) as session:
            run = session.get(BacktestRun, created["id"])
            ticket = (run.id, run.attempt, run.token)
        jobs.execute(engine, *ticket)
        run, _ = result(workspace, created["id"])
        assert run["report_id"], run
        detail = client.get(f"/api/v1/backtests/reports/{run['report_id']}").json()
        assert detail["created_at"].endswith("+00:00")
        frozen = detail["result"]["manifest"]["input"]
        assert "bars" not in frozen and frozen["bars_summary"]["count"] == 5
        assert "sessions" not in frozen["calendar"]
        assert detail["dataset_basis"]["label"] == "合成日历与价格研究"
        assert detail["dataset_basis"]["bar_count"] == 5
        assert detail["dataset_basis"]["execution_model"] == "daily_open_proxy"
        for extension in ("json", "csv"):
            exported = client.get(
                f"/api/v1/backtests/reports/{run['report_id']}/export?format={extension}"
            )
            assert (
                exported.status_code == 200
                and "attachment" in exported.headers["content-disposition"]
            )
            assert "fixture" in exported.text and run["report_id"] in exported.text
            assert '"bars"' not in exported.text and "token" not in exported.text
            assert '"historical_volume"' not in exported.text
            assert '"open_price"' not in exported.text
            assert '"entitlements"' not in exported.text
        assert client.post("/api/v1/backtests/datasets", json={"raw": []}).status_code == 405


def test_unsafe_decimal_request_rejected(workspace):
    for value in (float("nan"), True, "NaN", "-1", "0", "1.001"):
        with pytest.raises(ValidationError):
            CreateBacktest.model_validate(
                {**workspace[2].model_dump(mode="json"), "initial_cash": value}
            )


def test_worker_process_and_restart_preserve_report(workspace):
    ticket = new_run(workspace)
    env = os.environ.copy()
    env["LAICAI_DATABASE_URL"] = workspace[3].require_database_url()
    previous = None
    for _ in range(2):
        process = subprocess.run(
            [sys.executable, "-m", "laicai.worker", "--once"],
            cwd=Path(__file__).resolve().parents[1],
            env=env,
            capture_output=True,
            timeout=45,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
        assert process.returncode == 0, "independent worker failed"
        run, payload = result(workspace, ticket[0])
        assert run["status"] == "succeeded", run
        current = (run["report_id"], json.dumps(payload, sort_keys=True))
        if previous:
            assert current == previous
        previous = current


def test_transaction_bound_session_can_check_dataset(workspace):
    with workspace[0].connect() as connection, Session(connection) as session:
        dataset = session.get(BacktestDataset, workspace[2].dataset_id)
        service.check_dataset(session, dataset)


def test_environment_files_missing_finishes_with_safe_reason(workspace, monkeypatch):
    ticket = new_run(workspace)

    def missing():
        raise FileNotFoundError("private path must not escape")

    monkeypatch.setattr(service, "environment_manifest", missing)
    jobs.execute(workspace[0], *ticket)
    run, payload = result(workspace, ticket[0])
    assert run["reason_code"] == "FROZEN_ENVIRONMENT_UNAVAILABLE" and payload is None
    with pytest.raises(service.BacktestConflict, match="FROZEN_ENVIRONMENT_UNAVAILABLE"):
        new_run(workspace, workspace[2].model_copy(update={"idempotency_key": key()}))


def test_revoked_evidence_blocks_delivery(workspace, monkeypatch):
    ticket = new_run(workspace)

    def revoked(*args):
        raise service.BacktestConflict("EXECUTION_DATA_NOT_APPROVED", 403)

    monkeypatch.setattr(service, "check_dataset", revoked)
    jobs.execute(workspace[0], *ticket)
    run, payload = result(workspace, ticket[0])
    assert run["status"] == "failed" and run["reason_code"] == "EXECUTION_DATA_NOT_APPROVED"
    assert payload is None


def disable_research(workspace):
    with Session(workspace[0]) as session, session.begin():
        dataset = session.get(BacktestDataset, workspace[2].dataset_id)
        instrument = session.get(Instrument, dataset.instrument_id)
        instrument.capabilities = {"research": {"status": "disabled"}}


@pytest.mark.parametrize("replay", [False, True])
def test_quote_only_blocks_creation_and_replayed_receipt(workspace, replay):
    if replay:
        new_run(workspace)
    disable_research(workspace)
    with pytest.raises(service.BacktestConflict, match="RESEARCH_DISABLED"):
        new_run(workspace)


def test_quote_only_before_claim_fails_without_report(workspace):
    ticket = new_run(workspace)
    disable_research(workspace)
    jobs.execute(workspace[0], *ticket)
    run, payload = result(workspace, ticket[0])
    assert run["status"] == "failed" and run["reason_code"] == "RESEARCH_DISABLED"
    assert payload is None


def test_quote_only_after_claim_fences_publication_but_allows_cancel(workspace):
    ticket = new_run(workspace)
    assert jobs.claim(workspace[0], *ticket)
    disable_research(workspace)
    with pytest.raises(service.BacktestConflict, match="RESEARCH_DISABLED"):
        jobs.publish(workspace[0], *ticket, {})
    assert result(workspace, ticket[0])[1] is None
    with Session(workspace[0]) as session, session.begin():
        assert jobs.cancel(session, ticket[0]).status == "cancelled"


def test_quote_only_preserves_report_reads_and_new_post_is_denied(workspace):
    ticket = new_run(workspace)
    jobs.execute(workspace[0], *ticket)
    run, before = result(workspace, ticket[0])
    disable_research(workspace)
    with TestClient(create_app(workspace[3]), base_url="http://127.0.0.1:8000") as client:
        assert client.get(f"/api/v1/backtests/reports/{run['report_id']}").status_code == 200
        response = client.post("/api/v1/backtests/runs", json=workspace[2].model_dump(mode="json"))
        assert response.status_code == 403
        assert response.json()["detail"]["code"] == "RESEARCH_DISABLED"
    assert result(workspace, ticket[0]) == (run, before)


def test_research_gate_refreshes_stale_identity(workspace):
    with Session(workspace[0]) as session:
        dataset = session.get(BacktestDataset, workspace[2].dataset_id)
        cached = session.get(Instrument, dataset.instrument_id)
        assert cached.capabilities == {}
        disable_research(workspace)
        with pytest.raises(service.BacktestConflict, match="RESEARCH_DISABLED"):
            service.check_research(session, dataset.instrument_id, lock=True)


def test_wrong_report_context_does_not_commit_success(workspace):
    ticket = new_run(workspace)
    assert jobs.claim(workspace[0], *ticket)
    with pytest.raises(service.BacktestConflict, match="REPORT_CONTEXT_MISMATCH"):
        jobs.publish(workspace[0], *ticket, {"result": {"status": "completed"}})
    run, payload = result(workspace, ticket[0])
    assert run["status"] == "running" and payload is None


def test_report_basis_cannot_be_relabelled_after_creation(workspace):
    ticket = new_run(workspace)
    frozen = jobs.claim(workspace[0], *ticket)
    assert frozen
    payload = {
        "kind": "historical_backtest",
        "release_id": frozen["release_id"],
        "dataset_id": frozen["dataset_id"],
        "data_mode": frozen["request"]["data_mode"],
        "strategy_config": frozen["request"]["strategy_config"],
        "environment": frozen["environment"],
        "dataset_basis": {**frozen["request"]["dataset_basis"], "label": "different"},
        "result": {"manifest": {"input": frozen["request"]["input"]}},
    }
    with pytest.raises(service.BacktestConflict, match="REPORT_CONTEXT_MISMATCH"):
        jobs.publish(workspace[0], *ticket, payload)
    assert result(workspace, ticket[0])[1] is None


def test_report_insert_rollback_never_commits_success(workspace, monkeypatch):
    ticket = new_run(workspace)
    original_flush = Session.flush

    def fail_after_insert(session, *args, **kwargs):
        pending = any(isinstance(item, BacktestReportRecord) for item in session.new)
        original_flush(session, *args, **kwargs)
        if pending:
            raise RuntimeError("simulate failure after report INSERT")

    monkeypatch.setattr(Session, "flush", fail_after_insert)
    jobs.execute(workspace[0], *ticket)
    run, payload = result(workspace, ticket[0])
    assert run["status"] == "retry_wait" and payload is None
    with Session(workspace[0]) as session:
        assert (
            session.scalar(
                select(func.count())
                .select_from(BacktestReportRecord)
                .where(BacktestReportRecord.run_id == ticket[0])
            )
            == 0
        )


def test_unconfigured_api_returns_safe_unavailable(workspace):
    with TestClient(create_app(Settings(database_url=None)), base_url="http://127.0.0.1") as client:
        response = client.post("/api/v1/backtests/runs", json=workspace[2].model_dump(mode="json"))
        assert response.status_code == 503
        assert response.json()["detail"]["code"] == "DATABASE_NOT_CONFIGURED"


def test_release_timing_cannot_shift_frozen_dataset_interval(workspace):
    engine, _, body, _ = workspace
    with Session(engine) as session, session.begin():
        config = copy.deepcopy(strategies.get_release(session, body.release_id).config)
        config["timing"]["delay_minutes"] = 60
        draft = strategies.create_draft(
            session,
            CreateDraft(config=StrategyConfig.model_validate(config), idempotency_key=key()),
        )
        strategies.validate_draft(
            session, draft["id"], RevisionCommand(expected_revision=1, idempotency_key=key())
        )
        release = strategies.publish_draft(
            session, draft["id"], RevisionCommand(expected_revision=1, idempotency_key=key())
        )
    shifted = body.model_copy(update={"release_id": release["id"], "idempotency_key": key()})
    with pytest.raises(service.BacktestConflict, match="DATASET_TIMING_MISMATCH"):
        new_run(workspace, shifted)


def test_dataset_end_must_match_report_valuation_clock(workspace):
    engine, _, body, _ = workspace
    with Session(engine) as session, session.begin():
        dataset = session.get(BacktestDataset, body.dataset_id)
        spec = input_from_dict(dataset.input)
        shortened = replace(spec, end_at=spec.end_at - timedelta(minutes=1))
        new = service.register_dataset(
            session,
            shortened,
            label="故意不对齐的区间",
            evidence={"kind": "synthetic", "case": "unaligned"},
        )
        new_id = new.id
    with pytest.raises(service.BacktestConflict, match="DATASET_INTERVAL_MISMATCH"):
        new_run(workspace, body.model_copy(update={"dataset_id": new_id, "idempotency_key": key()}))
