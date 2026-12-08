"""Closed preparation HTTP framing with explicit offline storage/converter doubles."""

import json
from contextlib import contextmanager

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from test_dataset_preparation import CONTEXT, RELEASE, request_for
from test_dataset_preparation import prepared as prepared

from laicai.research.backtests import dataset_preparation as prep
from laicai.research.backtests import routes, service

GET = "/api/v1/backtests/dataset-preparation"
POST = "/api/v1/backtests/datasets/reviewed-registration"
ACTUAL_WRITE = prep.write


@pytest.fixture
def client(prepared, monkeypatch):
    monkeypatch.setattr(
        prep, "read", lambda _engine, identifier: prep.preview(prepared.session, identifier)
    )
    monkeypatch.setattr(prep, "write", lambda _engine, body: prep.register(prepared.session, body))
    app = FastAPI()
    app.state.engine = object()
    app.include_router(routes.router, prefix="/api/v1")
    with TestClient(app, base_url="http://127.0.0.1:8053") as result:
        yield result


def headers(response, *, status, code=None):
    assert response.status_code == status
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    if code is not None:
        assert set(response.json()) == {"detail"}
        assert set(response.json()["detail"]) == {"code", "message"}
        assert response.json()["detail"]["code"] == code
    assert "private-db" not in response.text and "sql details" not in response.text


def test_normal_preview_and_explicit_registration_are_closed_without_starting_a_run(
    client, prepared
):
    response = client.get(GET, params={"release_id": RELEASE})
    headers(response, status=200)
    value = response.json()
    assert value["state"] == "ready" and prepared.session.datasets == {}
    registered = client.post(POST, json=request_for(prepared.spec).model_dump())
    headers(registered, status=200)
    assert set(registered.json()) == {"contract", "release_id", "view_context_id", "dataset"}
    assert registered.json()["view_context_id"] == CONTEXT
    assert len(prepared.session.datasets) == 1
    assert all(event[0] != "insert" or len(event) == 1 for event in prepared.session.events)


@pytest.mark.parametrize(
    "query",
    [
        "",
        "release_id=",
        f"release_id={RELEASE}&release_id={RELEASE}",
        f"release_id={RELEASE}&scope=real",
        f"release_id={RELEASE}&context=anything",
        f"release_id={RELEASE.upper()}",
        "release_id=not-a-uuid",
    ],
)
def test_get_query_is_single_explicit_canonical_release(client, query):
    headers(
        client.get(GET + ("?" + query if query else "")),
        status=422,
        code="DATASET_PREPARATION_INVALID_QUERY",
    )


@pytest.mark.parametrize(
    "body",
    [
        b"",
        b"[]",
        b"{}",
        b'{"release_id":"a","release_id":"b"}',
        b'{"release_id":NaN}',
        b'{"release_id":1.0}',
        b'{"release_id":Infinity}',
        b" " * 4097,
    ],
)
def test_invalid_json_duplicate_float_nonfinite_and_size_fail_closed(client, body):
    headers(
        client.post(POST, content=body, headers={"content-type": "application/json"}),
        status=422,
        code="DATASET_PREPARATION_INVALID_QUERY",
    )


@pytest.mark.parametrize(
    "field", ["raw", "evidence", "prices", "derived_export_allowed", "label", "scope"]
)
def test_http_body_never_accepts_input_or_permission_overrides(client, prepared, field):
    body = request_for(prepared.spec).model_dump()
    body[field] = True
    headers(client.post(POST, json=body), status=422, code="DATASET_PREPARATION_INVALID_QUERY")
    assert prepared.session.datasets == {}


def test_post_has_no_query_options_or_plain_text_body(client, prepared):
    body = request_for(prepared.spec).model_dump()
    headers(
        client.post(POST + "?scope=real", json=body),
        status=422,
        code="DATASET_PREPARATION_INVALID_QUERY",
    )
    headers(
        client.post(POST, content=json.dumps(body), headers={"content-type": "text/plain"}),
        status=422,
        code="DATASET_PREPARATION_INVALID_QUERY",
    )


def test_same_new_route_handler_adds_headers_to_origin_dependency_failure(client, prepared):
    response = client.post(
        POST,
        json=request_for(prepared.spec).model_dump(),
        headers={"origin": "https://foreign.invalid"},
    )
    headers(response, status=403, code="ORIGIN_NOT_ALLOWED")
    assert prepared.session.datasets == {}


@pytest.mark.parametrize(
    ("code", "status"),
    [
        ("RESEARCH_DISABLED", 403),
        ("RELEASE_NOT_FOUND", 404),
        ("DATASET_PREPARATION_CHANGED", 409),
        ("DATASET_TIMING_MISMATCH", 422),
    ],
)
def test_expected_registration_refusals_are_static_and_uncacheable(
    client, prepared, monkeypatch, code, status
):
    def refused(*_args):
        raise service.BacktestConflict(code, status)

    monkeypatch.setattr(prep, "write", refused)
    headers(
        client.post(POST, json=request_for(prepared.spec).model_dump()), status=status, code=code
    )


def test_arbitrary_domain_error_or_http_detail_is_not_forwarded(client, monkeypatch):
    def private(*_args):
        raise HTTPException(500, detail={"code": "private-db sql details", "message": "private-db"})

    monkeypatch.setattr(prep, "read", private)
    headers(
        client.get(GET, params={"release_id": RELEASE}),
        status=503,
        code="DATASET_PREPARATION_STORAGE_INVALID",
    )


@pytest.mark.parametrize("stage", ["commit", "session-exit"])
def test_post_does_not_publish_staged_id_before_commit_and_session_exit(
    client, prepared, monkeypatch, stage
):
    @contextmanager
    def transaction():
        yield
        if stage == "commit":
            raise RuntimeError("private-db sql details")

    class Session:
        def __init__(self, _engine, *, autoflush):
            assert autoflush is False

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            if stage == "session-exit":
                raise RuntimeError("private-db sql details")

        def begin(self):
            return transaction()

        def scalars(self, _statement):
            return ["0051_intraday_monitor"]

    monkeypatch.setattr(prep, "Session", Session)
    monkeypatch.setattr(prep, "register", lambda *_args: {"staged_private_id": "not-a-response"})
    monkeypatch.setattr(prep, "write", ACTUAL_WRITE)
    result = client.post(POST, json=request_for(prepared.spec).model_dump())
    headers(result, status=503, code="DATASET_REGISTRATION_UNCONFIRMED")
    assert "staged_private_id" not in result.text


def test_new_route_class_does_not_wrap_historical_backtest_routes(client):
    prepared_routes = routes._preparation_router.routes
    assert {route.path for route in prepared_routes} == {
        "/dataset-preparation",
        "/datasets/reviewed-registration",
    }
    assert all(isinstance(route, routes._PreparationRoute) for route in prepared_routes)
    legacy = {route.path: route for route in routes.router.routes if isinstance(route, APIRoute)}
    assert not isinstance(legacy["/backtests/datasets"], routes._PreparationRoute)
    assert not isinstance(legacy["/backtests/reports/{report_id}/export"], routes._PreparationRoute)


@pytest.mark.parametrize(("method", "path"), [("PUT", GET), ("GET", POST)])
def test_method_rejection_before_route_handler_is_still_closed_and_uncacheable(
    client, method, path
):
    headers(client.request(method, path), status=405, code="DATASET_PREPARATION_METHOD_NOT_ALLOWED")
