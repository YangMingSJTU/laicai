"""Actual ASGI boundary, fake persistence; no local server or database."""

from contextlib import nullcontext
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from test_incident_pages import DATABASE, NOW, row

from laicai.platform import incident_pages
from laicai.platform import incident_routes as routes
from laicai.platform import incident_store as store
from laicai.platform.health import DependencyHealth
from laicai.platform.incident_schemas import AcknowledgeReceipt

PATH = "/api/v1/system/incidents"
PRIVATE = "postgresql://PRIVATE_USER:PRIVATE_PASSWORD@PRIVATE_HOST/database"


@pytest.fixture
def api(monkeypatch):
    events = []

    class Connection:
        def __enter__(self):
            events.append("connection_enter")
            return self

        def __exit__(self, *_):
            events.append("connection_exit")

        def execution_options(self, **kwargs):
            events.append(kwargs)
            return self

        def begin(self):
            events.append("begin")
            return nullcontext()

        def execute(self, statement):
            events.append(str(statement))

    connection = Connection()
    engine = SimpleNamespace(connect=Mock(return_value=connection))

    class Session:
        def __init__(self, bind, **kwargs):
            assert bind in (engine, connection) and kwargs == {"autoflush": False}

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def begin(self):
            return nullcontext()

        def execute(self, statement):
            events.append(str(statement))

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            assert tz == UTC
            return NOW

    values = [row()]

    def read(session, **options):
        assert "SET TRANSACTION READ ONLY" in events
        assert {"isolation_level": "REPEATABLE READ"} in events
        assert options["scope"] == "fixture" and options["checked_at"] == NOW
        return 100, values

    reader = Mock(side_effect=read)
    writer = Mock(
        return_value=AcknowledgeReceipt(
            scope="fixture",
            incident_id=values[0].incident_id,
            source_scope="fixture",
            version=2,
            event_id="b" * 64,
            acknowledged_event_id=values[0].event_id,
            request_id="10000000-0000-4000-8000-000000000001",
            acknowledged_at=NOW,
        )
    )
    monkeypatch.setattr(routes, "Session", Session)
    monkeypatch.setattr(routes, "datetime", Clock)
    health = Mock(return_value=DependencyHealth(status="ready"))
    monkeypatch.setattr(routes, "database_health", health)
    identity = Mock(return_value=DATABASE)
    monkeypatch.setattr(incident_pages, "database_identity", identity)
    monkeypatch.setattr(store, "read_rows", reader)
    monkeypatch.setattr(store, "acknowledge", writer)
    app = FastAPI()
    app.state.engine = engine
    app.include_router(routes.router, prefix="/api/v1")
    with TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 51000)) as client:
        yield SimpleNamespace(
            client=client,
            events=events,
            rows=values,
            reader=reader,
            writer=writer,
            health=health,
            identity=identity,
            engine=engine,
        )


def command(api):
    return {
        "scope": "fixture",
        "expected_event_id": api.rows[0].event_id,
        "request_id": "10000000-0000-4000-8000-000000000001",
    }


def target(api):
    return PATH + "/" + api.rows[0].incident_id + "/acknowledgements"


def test_actual_read_is_pinned_no_store_and_never_calls_writer(api):
    response = api.client.get(PATH, params={"scope": "fixture"})
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["watermark"] == 100 and body["history_complete"] is False
    assert body["counts"]["open"] == body["counts"]["unacknowledged"] == 1
    assert body["items"][0]["detected_at"] != body["items"][0]["source_occurred_at"]
    assert api.events.index("SELECT 1") < api.events.index("connection_exit")
    api.writer.assert_not_called()


@pytest.mark.parametrize(
    "query,status",
    [
        ("scope=fixture&scope=fixture", 400),
        ("now=PRIVATE_PASSWORD", 400),
        ("scope=PRIVATE_PASSWORD", 422),
        ("limit=0", 422),
        ("limit=21", 422),
        ("status=PRIVATE_PASSWORD", 422),
        ("cursor=", 422),
        ("cursor=PRIVATE_PASSWORD", 400),
    ],
)
def test_invalid_queries_are_static_before_storage(api, query, status):
    response = api.client.get(PATH + "?" + query)
    assert response.status_code == status and response.headers["cache-control"] == "no-store"
    assert "PRIVATE_PASSWORD" not in response.text
    api.reader.assert_not_called()
    api.writer.assert_not_called()


def test_acknowledgement_requires_exact_explicit_body_and_does_not_call_reader(api):
    response = api.client.post(
        target(api), json=command(api), headers={"Origin": "http://127.0.0.1:5173"}
    )
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    assert response.json()["acknowledged_event_id"] == api.rows[0].event_id
    assert api.writer.call_args.kwargs["command"].model_dump() == command(api)
    assert api.writer.call_args.kwargs["now"] == NOW
    api.reader.assert_not_called()


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Origin": "null"},
        {"Origin": "https://evil.invalid"},
        {"Origin": "http://127.0.0.1:8000/"},
        {"Origin": "http://evil.invalid", "Host": "evil.invalid"},
        {"Origin": "http://127.0.0.1:5173?secret=PRIVATE_PASSWORD"},
    ],
)
def test_untrusted_ack_authority_rejected_before_body_or_database(api, headers):
    response = api.client.post(
        target(api), content="PRIVATE_PASSWORD malformed json", headers=headers
    )
    assert response.status_code == 403 and response.headers["cache-control"] == "no-store"
    assert "PRIVATE_PASSWORD" not in response.text
    api.health.assert_not_called()
    api.writer.assert_not_called()


@pytest.mark.parametrize(
    "update",
    [
        {"expected_event_id": "PRIVATE_PASSWORD"},
        {"request_id": "PRIVATE_PASSWORD"},
        {"scope": "shared"},
        {"state": "recovered"},
        {"confirmed": True},
        {"now": "2026-01-01T00:00:00Z"},
        {"raw_error": PRIVATE},
    ],
)
def test_ack_extra_and_invalid_fields_cannot_change_source(api, update):
    response = api.client.post(
        target(api), json={**command(api), **update}, headers={"Origin": "http://127.0.0.1:8000"}
    )
    assert response.status_code == 422 and response.headers["cache-control"] == "no-store"
    assert "PRIVATE_PASSWORD" not in response.text
    api.writer.assert_not_called()


def test_ack_body_is_bounded_before_json_validation(api):
    response = api.client.post(
        target(api),
        content="PRIVATE_PASSWORD" * 200,
        headers={"Origin": "http://127.0.0.1:8000", "Content-Type": "application/json"},
    )
    assert response.status_code == 422
    assert "PRIVATE_PASSWORD" not in response.text
    api.health.assert_not_called()


def test_duplicate_json_authority_fields_are_rejected(api):
    response = api.client.post(
        target(api),
        content='{"scope":"fixture","scope":"real"}',
        headers={"Origin": "http://127.0.0.1:8000", "Content-Type": "application/json"},
    )
    assert response.status_code == 422
    api.health.assert_not_called()
    api.writer.assert_not_called()


def test_underdeclared_body_cannot_bypass_size_guard(api):
    response = api.client.post(
        target(api),
        content='{"scope":"fixture"}',
        headers={
            "Origin": "http://127.0.0.1:8000",
            "Content-Type": "application/json",
            "Content-Length": "1",
        },
    )
    assert response.status_code == 422
    api.health.assert_not_called()


def test_oversized_numeric_content_length_is_static_before_integer_conversion(api):
    response = api.client.post(
        target(api),
        content="{}",
        headers={
            "Origin": "http://127.0.0.1:8000",
            "Content-Type": "application/json",
            "Content-Length": "9" * 5000,
        },
    )
    assert response.status_code == 422 and response.headers["cache-control"] == "no-store"
    api.health.assert_not_called()
    api.writer.assert_not_called()


@pytest.mark.parametrize(
    "code,status",
    [
        ("INCIDENT_HEAD_CHANGED", 409),
        ("INCIDENT_REQUEST_CONFLICT", 409),
        ("INCIDENT_NOT_FOUND", 404),
        ("INCIDENTS_FIXTURE_ISOLATION_REQUIRED", 403),
    ],
)
def test_ack_controlled_refusal_is_not_success(api, code, status):
    api.writer.side_effect = store.IncidentError(code, status)
    response = api.client.post(
        target(api), json=command(api), headers={"Origin": "http://127.0.0.1:8000"}
    )
    assert response.status_code == status and response.json()["detail"]["code"] == code
    assert "event_id" not in response.json()


@pytest.mark.parametrize("point", ["read", "write", "identity"])
def test_driver_and_validation_exceptions_are_not_echoed(api, point):
    getattr(
        api, {"read": "reader", "write": "writer", "identity": "identity"}[point]
    ).side_effect = RuntimeError(PRIVATE)
    response = (
        api.client.post(target(api), json=command(api), headers={"Origin": "http://127.0.0.1:8000"})
        if point == "write"
        else api.client.get(PATH + "?scope=fixture")
    )
    assert response.status_code == 503 and response.headers["cache-control"] == "no-store"
    assert "PRIVATE_" not in response.text and "postgresql" not in response.text


@pytest.mark.parametrize("method", ["PUT", "PATCH", "DELETE"])
def test_no_generic_incident_mutation_endpoint(api, method):
    assert api.client.request(method, PATH).status_code == 405
    api.writer.assert_not_called()
