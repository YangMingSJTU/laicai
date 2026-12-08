"""In-process HTTP/fake-session safety; no database, listener, Worker or source."""

from contextlib import nullcontext

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
from sqlalchemy.exc import SQLAlchemyError
from test_prediction_input_preview import MemorySession, checked, inputs

from laicai.platform.http_safety import validation_error_response
from laicai.research.predictions import input_preview as preview
from laicai.research.predictions import input_preview_routes as routes

PRIVATE = "synthetic-private-postgresql+psycopg://credential@do-not-echo"


class RouteSession(MemorySession):
    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def begin(self):
        return nullcontext()


@pytest.fixture
def endpoint(monkeypatch):
    data = inputs()
    session = RouteSession(data)
    monkeypatch.setattr(routes, "require_engine", lambda *_: object())

    def factory(_engine, *, autoflush):
        assert autoflush is False
        return session

    monkeypatch.setattr(routes, "Session", factory)
    monkeypatch.setattr(preview, "utc_now", lambda: checked(data))
    app = FastAPI()
    app.add_exception_handler(RequestValidationError, validation_error_response)
    app.include_router(routes.router, prefix="/api/v1")
    with TestClient(app) as client:
        yield client, session, data


def path(data):
    return f"/api/v1/predictions/releases/{data.release.id}/input-preview"


def test_get_runs_single_rr_ro_first_and_never_exposes_private_task_material(endpoint):
    client, session, data = endpoint
    response = client.get(path(data), params={"strategy_observation_id": data.fact.id})
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    assert session.calls[0] == "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"
    assert response.json()["contract"] == preview.CONTRACT
    assert response.json()["status"] == "not_checked"
    assert data.run.attempt_token not in response.text and session.database not in response.text
    sql = [item for item in session.calls if isinstance(item, str)]
    assert all(item.startswith(("SELECT ", "SET TRANSACTION")) for item in sql)
    assert all(
        marker not in " ".join(sql).upper()
        for marker in ("FOR UPDATE", "FOR SHARE", "INSERT", "DELETE", "PG_ADVISORY")
    )


@pytest.mark.parametrize(
    "mutation,status,code",
    [
        ("head", 409, "INPUT_SELECTION_CHANGED"),
        ("unknown", 404, "STRATEGY_OBSERVATION_NOT_FOUND"),
        ("cross", 404, "STRATEGY_OBSERVATION_NOT_FOUND"),
        ("database", 403, "FIXTURE_TEST_DATABASE_REQUIRED"),
        ("future", 503, "INPUT_PREVIEW_STORAGE_INVALID"),
    ],
)
def test_every_subject_error_has_no_store_and_no_old_input_fallback(
    endpoint, mutation, status, code
):
    client, session, data = endpoint
    if mutation == "head":
        session.head = "f" * 64
    elif mutation == "unknown":
        session.rows.pop((preview.StrategyObservation, data.fact.id))
    elif mutation == "cross":
        data.fact.release_id = "another"
    elif mutation == "database":
        session.database = "laicai_local_20261020"
    else:
        from datetime import timedelta

        data.fact.recorded_at += timedelta(days=1)
        data.fact.valid_until += timedelta(days=2)
        # Keep the check time before the changed future head.
        preview.utc_now = lambda: data.fact.generated_at
    response = client.get(path(data), params={"strategy_observation_id": data.fact.id})
    assert response.status_code == status and response.json()["detail"]["code"] == code
    assert response.headers["cache-control"] == "no-store"
    assert "sample_count" not in response.text and PRIVATE not in response.text


@pytest.mark.parametrize(
    "query",
    [
        [],
        [("strategy_observation_id", "bad")],
        [("strategy_observation_id", "a" * 64), ("strategy_observation_id", "b" * 64)],
        [("strategy_observation_id", "a" * 64), ("now", "2026-08-30")],
        [("strategy_observation_id", "a" * 64), ("approved", "true")],
        [("strategy_observation_id", "a" * 64), ("latest", "true")],
    ],
)
def test_query_clock_approval_latest_unknown_and_duplicates_refuse_before_reads(endpoint, query):
    client, session, data = endpoint
    response = client.get(path(data), params=query)
    assert response.status_code == 422 and response.headers["cache-control"] == "no-store"
    assert session.calls == []


@pytest.mark.parametrize(
    "error,status,code",
    [
        (RuntimeError(PRIVATE), 503, "INPUT_PREVIEW_UNAVAILABLE"),
        (SQLAlchemyError(PRIVATE), 503, "INPUT_PREVIEW_STORAGE_UNAVAILABLE"),
        (
            preview.PreviewRejected("INPUT_PREVIEW_STORAGE_INVALID"),
            503,
            "INPUT_PREVIEW_STORAGE_INVALID",
        ),
        (
            HTTPException(503, detail={"code": "DATABASE_NOT_CONFIGURED"}),
            503,
            "DATABASE_NOT_CONFIGURED",
        ),
    ],
)
def test_storage_initialization_unknown_and_expected_failures_are_closed_and_no_store(
    endpoint, monkeypatch, error, status, code
):
    client, _, data = endpoint

    def fail(*_args):
        raise error

    if isinstance(error, HTTPException):
        monkeypatch.setattr(routes, "require_engine", fail)
    else:
        monkeypatch.setattr(preview, "get_preview", fail)
    response = client.get(path(data), params={"strategy_observation_id": data.fact.id})
    assert response.status_code == status and response.json()["detail"]["code"] == code
    assert response.headers["cache-control"] == "no-store" and PRIVATE not in response.text


@pytest.mark.parametrize("method", ["post", "put", "patch", "delete"])
def test_no_source_or_preview_upload_endpoint(endpoint, method):
    client, session, data = endpoint
    assert getattr(client, method)(path(data)).status_code == 405
    assert session.calls == []
