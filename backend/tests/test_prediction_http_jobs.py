"""HTTP and independent worker sweeps share the same immutable PostgreSQL facts."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from functools import partial

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from test_prediction_postgres import (
    end_price_batch,
    publish_snapshot,
    service_fixture,
)
from test_prediction_postgres import (
    workspace as workspace,
)

from laicai.research.predictions import jobs, routes, service
from laicai.research.predictions.models import PredictionEvaluationRecord, PredictionRecord

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def isolated_sessions(monkeypatch):
    # Expected HTTP/worker failures must roll back only their nested transaction,
    # not the outer fixture's seed records on the shared test connection.
    session_factory = partial(Session, join_transaction_mode="create_savepoint")
    monkeypatch.setattr(routes, "Session", session_factory)
    monkeypatch.setattr(jobs, "Session", session_factory)


def client_for(session, monkeypatch):
    app = FastAPI()
    app.state.engine = session.connection()
    # workspace already verifies real schema health; bind HTTP to its rollback transaction.
    monkeypatch.setattr(routes, "require_engine", lambda _: session.connection())
    app.include_router(routes.router, prefix="/api/v1")
    return TestClient(app)


def test_http_no_target_is_empty_not_fake_performance(workspace, monkeypatch):
    release, _, _ = service_fixture(workspace, monkeypatch, target=False)
    with client_for(workspace, monkeypatch) as client:
        response = client.get(f"/api/v1/predictions/releases/{release['id']}")
        assert response.status_code == 200
        data = response.json()
        assert response.headers["cache-control"] == "no-store"
        assert data["items"] == [] and data["summary"]["hit_rate"] is None
        assert data["reason_code"] == "PREDICTION_TARGET_REQUIRED"


def test_http_reads_never_issue_or_score_predictions(workspace, monkeypatch):
    release, batch, _ = service_fixture(workspace, monkeypatch)
    publish_snapshot(workspace, batch)
    with client_for(workspace, monkeypatch) as client:
        for _ in range(2):
            assert (
                client.get(f"/api/v1/predictions/releases/{release['id']}").json()["summary"][
                    "total"
                ]
                == 0
            )
        assert (
            client.post("/api/v1/predictions", json={"release_id": release["id"]}).status_code
            == 404
        )
    assert (
        workspace.scalar(
            select(func.count())
            .select_from(PredictionRecord)
            .where(PredictionRecord.release_id == release["id"])
        )
        == 0
    )


def test_http_context_history_and_exports_are_consistent_and_sanitized(workspace, monkeypatch):
    release, batch, clock = service_fixture(workspace, monkeypatch)
    snapshot = publish_snapshot(workspace, batch)
    prediction = service.issue_prediction(workspace, release["id"], snapshot.id)
    clock[0] = prediction.matures_at + timedelta(hours=2)
    service.evaluate_record(workspace, prediction.id)
    with client_for(workspace, monkeypatch) as client:
        prefix = f"/api/v1/predictions/{prediction.id}"
        data = client.get(f"/api/v1/predictions/releases/{release['id']}").json()
        assert datetime.fromisoformat(data["items"][0]["data_as_of"]) == snapshot.cutoff
        token = data["context"]
        assert data["summary"]["missing"] == 1 and data["summary"]["valid"] == 0
        history = client.get(prefix + "/evaluations", params={"context": token}).json()
        assert history["items"][0]["status"] == "missing"
        publish_snapshot(workspace, end_price_batch(batch))
        service.evaluate_record(workspace, prediction.id)
        old = client.get(prefix + "/export", params={"context": token}).json()
        assert old["record"]["evaluation"]["version"] == 1
        fresh = client.get(f"/api/v1/predictions/releases/{release['id']}").json()
        assert fresh["items"][0]["evaluation"]["version"] == 2
        assert fresh["summary"]["valid"] == 1 and fresh["summary"]["hit_rate"] == "1"
        exported = client.get(prefix + "/export", params={"context": fresh["context"]})
        assert exported.status_code == 200
        text = exported.text
        for private in (
            'start_close"',
            'end_close"',
            "raw_hash",
            "source_evidence",
            "received_at",
            'bars"',
        ):
            assert private not in text
        csv = client.get(prefix + "/export", params={"context": fresh["context"], "format": "csv"})
        assert csv.status_code == 200 and "prediction_id,release_id" in csv.text
        assert ",fixture," in csv.text and ",evaluated," in csv.text
        invalid = client.get(prefix + "/evaluations", params={"context": "!"})
        assert invalid.status_code == 422 and invalid.json()["detail"]["code"] == "INVALID_CONTEXT"


def test_worker_issues_without_browser_and_matures_without_running_intent(workspace, monkeypatch):
    release, batch, clock = service_fixture(workspace, monkeypatch)
    publish_snapshot(workspace, batch)
    result = jobs.scan(workspace.connection())
    assert result["issued"] >= 1
    prediction = workspace.scalar(
        select(PredictionRecord).where(PredictionRecord.release_id == release["id"])
    )
    assert prediction and prediction.kind == "formal"
    assert jobs.scan(workspace.connection())["issued"] == 0
    # Pausing new signals cannot stop evaluation of already generated predictions.
    from laicai.research.strategies.models import StrategyInstance

    instance = workspace.get(StrategyInstance, release["id"])
    instance.desired_state = "paused"
    workspace.flush()
    clock[0] = prediction.matures_at + timedelta(hours=2)
    publish_snapshot(workspace, end_price_batch(batch))
    result = jobs.scan(workspace.connection())
    assert result["evaluated"] >= 1
    assessed = workspace.scalar(
        select(PredictionEvaluationRecord).where(
            PredictionEvaluationRecord.prediction_id == prediction.id
        )
    )
    assert assessed.status == "evaluated"
    assert jobs.scan(workspace.connection())["evaluated"] == 0


def test_worker_rotates_past_rejected_candidates_across_sweeps(workspace, monkeypatch):
    first, batch, clock = service_fixture(workspace, monkeypatch)
    publish_snapshot(workspace, batch)
    second, other, _ = service_fixture(workspace, monkeypatch)
    publish_snapshot(workspace, other)
    # Keep both fixtures within the same controlled session window.
    monkeypatch.setattr(service, "utc_now", lambda: clock[0])
    blocked, healthy = sorted((first["id"], second["id"]))
    original = service.issue_prediction

    def gated(session, release_id, snapshot_id, **kwargs):
        if release_id == blocked:
            raise service.PredictionConflict("SOURCE_NOT_VERIFIED")
        return original(session, release_id, snapshot_id, **kwargs)

    monkeypatch.setattr(service, "issue_prediction", gated)
    # Existing global cursor may point at any previous test: at most two sweeps visit both.
    results = [jobs.scan(workspace.connection(), limit=1) for _ in range(3)]
    assert sum(result["issued"] for result in results) == 1
    assert sum(result["deferred"] for result in results) >= 1
    assert workspace.scalar(
        select(PredictionRecord.id).where(PredictionRecord.release_id == healthy)
    )


def test_maturity_sweeps_rotate_past_a_permanently_rejected_version(workspace, monkeypatch):
    records = []
    for _ in range(2):
        release, batch, clock = service_fixture(workspace, monkeypatch)
        snapshot = publish_snapshot(workspace, batch)
        records.append(service.issue_prediction(workspace, release["id"], snapshot.id))
    clock[0] = max(item.matures_at for item in records) + timedelta(hours=2)
    original = service.evaluate_record

    def gated(session, prediction_id):
        if prediction_id == records[0].id:
            raise service.PredictionConflict("EVALUATION_VERSION_UNAVAILABLE")
        return original(session, prediction_id)

    monkeypatch.setattr(service, "evaluate_record", gated)
    results = [jobs.scan(workspace.connection(), limit=1) for _ in range(3)]
    assert sum(result["evaluated"] for result in results) == 1
    assert sum(result["deferred"] for result in results) >= 1
    assert workspace.scalar(
        select(PredictionEvaluationRecord.id).where(
            PredictionEvaluationRecord.prediction_id == records[1].id
        )
    )


def test_two_independent_connections_publish_one_evaluation_version(workspace, monkeypatch):
    engine = workspace.connection().engine
    # Unique TEST facts intentionally remain for audit; no immutable history is cleaned up.
    with Session(engine) as session, session.begin():
        release, batch, clock = service_fixture(session, monkeypatch)
        snapshot = publish_snapshot(session, batch)
        prediction = service.issue_prediction(session, release["id"], snapshot.id)
        prediction_id = prediction.id
        clock[0] = prediction.matures_at + timedelta(hours=2)

    def assess(_):
        with Session(engine) as session, session.begin():
            result = service.evaluate_record(session, prediction_id)
            return result.id, result.version, result.status

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(assess, range(2)))
    assert results[0] == results[1]
    assert results[0][1:] == (1, "missing")
    with Session(engine) as session:
        assert (
            session.scalar(
                select(func.count())
                .select_from(PredictionEvaluationRecord)
                .where(PredictionEvaluationRecord.prediction_id == prediction_id)
            )
            == 1
        )
