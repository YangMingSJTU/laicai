"""Read-only HTTP projections over TEST history in an isolated engineering database."""

from datetime import datetime, timedelta
from functools import partial

import pytest
from sqlalchemy import event, func, select
from sqlalchemy.orm import Session
from test_prediction_http_jobs import client_for
from test_prediction_postgres import end_price_batch, publish_snapshot, service_fixture
from test_prediction_postgres import workspace as workspace

from laicai.research.predictions import routes, service
from laicai.research.predictions.models import PredictionEvaluationRecord, PredictionRecord
from laicai.research.strategies import registry

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def nested_http_sessions(monkeypatch):
    monkeypatch.setattr(
        routes, "Session", partial(Session, join_transaction_mode="create_savepoint")
    )


def test_gets_project_sources_and_permissions_without_calculation_or_writes(workspace, monkeypatch):
    release, batch, clock = service_fixture(workspace, monkeypatch)
    snapshot = publish_snapshot(workspace, batch)
    record = service.issue_prediction(workspace, release["id"], snapshot.id)
    before = [
        workspace.scalar(select(func.count()).select_from(model))
        for model in (
            PredictionRecord,
            PredictionEvaluationRecord,
        )
    ]
    workspace.flush()
    statements = []

    def capture(_connection, _cursor, statement, _parameters, _context, _many):
        statements.append(statement.lstrip().split(None, 1)[0].upper())

    def unexpected(*_args, **_kwargs):
        pytest.fail("GET must neither issue, evaluate nor calculate a strategy")

    monkeypatch.setattr(service, "issue_prediction", unexpected)
    monkeypatch.setattr(service, "evaluate_record", unexpected)
    monkeypatch.setattr(registry, "evaluate_snapshot", unexpected)
    connection = workspace.connection()
    event.listen(connection, "before_cursor_execute", capture)
    try:
        with client_for(workspace, monkeypatch) as client:
            page = client.get(f"/api/v1/predictions/releases/{release['id']}")
            assert page.status_code == 200
            data = page.json()
            row = data["items"][0]
            assert row["export_permission"] == {"allowed": True, "reason_code": None}
            assert [ref["role"] for ref in row["source_refs"]] == ["input"]
            assert data["issuance"]["status"] == "not_checked"
            assert data["issuance"]["reason_code"] == "SEALED_INPUT_NOT_CHECKED"
            assert datetime.fromisoformat(data["issuance"]["checked_at"]).utcoffset() is not None
            assert data["issuance"]["checked_at"] != data["as_of"]
            export = client.get(
                f"/api/v1/predictions/{record.id}/export",
                params={
                    "context": data["context"],
                },
            )
            assert export.status_code == 200
            assert export.json()["record"]["source_refs"] == row["source_refs"]
    finally:
        event.remove(connection, "before_cursor_execute", capture)
    assert not {"INSERT", "UPDATE", "DELETE"}.intersection(statements)
    after = [
        workspace.scalar(select(func.count()).select_from(model))
        for model in (
            PredictionRecord,
            PredictionEvaluationRecord,
        )
    ]
    assert after == before
    assert clock[0] == snapshot.cutoff + timedelta(minutes=1)


def test_pinned_context_uses_original_revision_sources_for_page_and_export(workspace, monkeypatch):
    release, batch, clock = service_fixture(workspace, monkeypatch)
    snapshot = publish_snapshot(workspace, batch)
    record = service.issue_prediction(workspace, release["id"], snapshot.id)
    clock[0] = record.matures_at + timedelta(hours=2)
    service.evaluate_record(workspace, record.id)
    with client_for(workspace, monkeypatch) as client:
        prefix = f"/api/v1/predictions/releases/{release['id']}"
        original = client.get(prefix).json()
        assert original["items"][0]["evaluation"]["version"] == 1
        assert [ref["role"] for ref in original["items"][0]["source_refs"]] == ["input"]
        publish_snapshot(workspace, end_price_batch(batch))
        service.evaluate_record(workspace, record.id)
        old = client.get(prefix, params={"context": original["context"]}).json()
        new = client.get(prefix).json()
        assert old["items"][0]["evaluation"]["version"] == 1
        assert old["items"][0]["source_refs"] == original["items"][0]["source_refs"]
        assert new["items"][0]["evaluation"]["version"] == 2
        assert [ref["role"] for ref in new["items"][0]["source_refs"]] == ["input", "maturity"]
        exported = client.get(
            f"/api/v1/predictions/{record.id}/export",
            params={
                "context": original["context"],
            },
        ).json()
        assert exported["record"]["source_refs"] == old["items"][0]["source_refs"]


def test_missing_target_reports_a_known_block_without_creating_records(workspace, monkeypatch):
    release, _, _ = service_fixture(workspace, monkeypatch, target=False)
    with client_for(workspace, monkeypatch) as client:
        data = client.get(f"/api/v1/predictions/releases/{release['id']}").json()
        assert data["issuance"]["status"] == "blocked"
        assert data["issuance"]["reason_code"] == "PREDICTION_TARGET_REQUIRED"
        assert data["items"] == []
        assert data["summary"]["hit_rate"] is None
