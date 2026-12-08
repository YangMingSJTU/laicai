"""Actual ASGI timeline contract against fake persistence; no local service."""

from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from test_incident_timeline_pages import DATABASE, NOW, arguments, entries

from laicai.platform import incident_pages, incident_store, incident_timeline_pages
from laicai.platform import incident_timeline_routes as routes
from laicai.platform.health import DependencyHealth


@pytest.fixture
def api(monkeypatch):
    calls = []
    values = entries()

    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def execution_options(self, **options):
            calls.append(options)
            return self

        def begin(self):
            return nullcontext()

        def execute(self, sql):
            calls.append(str(sql))

    connection = Connection()
    engine = SimpleNamespace(connect=Mock(return_value=connection))

    class Session:
        def __init__(self, bind, **options):
            assert bind is connection and options == {"autoflush": False}

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            assert tz is UTC
            return NOW

    def read(_session, **options):
        assert calls.index("SET TRANSACTION READ ONLY") < calls.index("SELECT 1")
        assert {"isolation_level": "REPEATABLE READ"} in calls
        assert options["scope"] == "fixture"
        assert options["now"] == NOW
        context = options["cursor"]
        assert context is None or context.checked_at == NOW
        return incident_timeline_pages.build_page(
            values,
            head_event_id=options["expected_event_id"],
            **{key: value for key, value in options.items() if key != "expected_event_id"},
        )

    reader = Mock(side_effect=read)
    identity = Mock(return_value=DATABASE)
    health = Mock(return_value=DependencyHealth(status="ready"))
    monkeypatch.setattr(routes, "Session", Session)
    monkeypatch.setattr(routes, "datetime", Clock)
    monkeypatch.setattr(routes, "database_health", health)
    monkeypatch.setattr(incident_pages, "database_identity", identity)
    monkeypatch.setattr(incident_store, "read_timeline_page", reader)
    writer = Mock()
    monkeypatch.setattr(incident_store, "acknowledge", writer)
    app = FastAPI()
    app.state.engine = engine
    app.include_router(routes.router, prefix="/api/v1")
    path = f"/api/v1/system/incidents/{values[0].record.incident_id}/events"
    params = arguments(values)
    del params["incident_id"]
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        yield SimpleNamespace(
            client=client,
            calls=calls,
            values=values,
            reader=reader,
            writer=writer,
            engine=engine,
            health=health,
            identity=identity,
            path=path,
            params=params,
        )


def test_timeline_pins_parent_head_watermark_and_exact_chained_pages(api):
    first = api.client.get(api.path, params=api.params)
    assert first.status_code == 200 and first.headers["cache-control"] == "no-store"
    body = first.json()
    assert len(body["items"]) == 20 and body["total_events"] == 25
    assert body["head_event_id"] == api.params["head_event_id"]
    assert body["watermark"] == 200
    assert api.reader.call_args.kwargs == {
        "scope": "fixture",
        "incident_id": api.values[0].record.incident_id,
        "expected_event_id": api.params["head_event_id"],
        "watermark": 200,
        "limit": 20,
        "now": NOW,
        "database": DATABASE,
        "cursor": None,
    }
    second = api.client.get(api.path, params={**api.params, "cursor": body["next_cursor"]})
    assert second.status_code == 200
    tail = second.json()
    assert tail["checked_at"] == body["checked_at"] and tail["next_cursor"] is None
    assert [entry["record"]["version"] for entry in tail["items"]] == [5, 4, 3, 2, 1]
    api.writer.assert_not_called()


@pytest.mark.parametrize(
    "changes,status",
    [
        ({"scope": "private"}, 422),
        ({"scope": "shared"}, 422),
        ({"head_event_id": "PRIVATE_PASSWORD"}, 422),
        ({"watermark": "PRIVATE_PASSWORD"}, 422),
        ({"watermark": 0}, 422),
        ({"watermark": -1}, 422),
        ({"watermark": 9007199254740992}, 422),
        ({"limit": 0}, 422),
        ({"limit": 21}, 422),
        ({"cursor": ""}, 422),
        ({"cursor": "PRIVATE_PASSWORD"}, 400),
        ({"status": "all"}, 400),
        ({"private": "PRIVATE_PASSWORD"}, 400),
    ],
)
def test_bad_queries_are_controlled_before_database_and_do_not_echo(api, changes, status):
    response = api.client.get(api.path, params={**api.params, **changes})
    assert response.status_code == status and response.headers["cache-control"] == "no-store"
    assert "PRIVATE_PASSWORD" not in response.text
    api.health.assert_not_called()
    api.reader.assert_not_called()
    api.writer.assert_not_called()


@pytest.mark.parametrize("field", ["scope", "head_event_id", "watermark", "limit", "cursor"])
def test_duplicate_query_fields_rejected_before_storage(api, field):
    values = list(api.params.items()) + [(field, api.params.get(field, "abc"))]
    if field == "cursor":
        values.append((field, "def"))
    response = api.client.get(api.path, params=values)
    assert response.status_code == 400 and response.headers["cache-control"] == "no-store"
    api.health.assert_not_called()


@pytest.mark.parametrize("field", ["head_event_id", "watermark"])
def test_required_parent_anchor_cannot_be_omitted(api, field):
    params = {key: value for key, value in api.params.items() if key != field}
    response = api.client.get(api.path, params=params)
    assert response.status_code == 422
    api.health.assert_not_called()


@pytest.mark.parametrize(
    "error,status",
    [
        (incident_store.IncidentError("INCIDENTS_FIXTURE_ISOLATION_REQUIRED", 403), 403),
        (incident_store.IncidentError("INCIDENT_NOT_FOUND", 404), 404),
        (incident_store.IncidentError("INCIDENT_HEAD_CHANGED", 409), 409),
        (RuntimeError("postgresql://PRIVATE_PASSWORD@host/database"), 503),
    ],
)
def test_storage_refusals_are_static_and_never_fallback_to_current_head(api, error, status):
    api.reader.side_effect = error
    response = api.client.get(api.path, params=api.params)
    assert response.status_code == status and response.headers["cache-control"] == "no-store"
    assert "PRIVATE_PASSWORD" not in response.text
    api.writer.assert_not_called()


def test_unready_schema_is_not_a_successful_empty_timeline(api):
    api.health.return_value = DependencyHealth(status="schema_pending")
    response = api.client.get(api.path, params=api.params)
    assert response.status_code == 503
    api.reader.assert_not_called()


def test_cursor_binds_actual_database_before_stream_read(api):
    first = api.client.get(api.path, params=api.params).json()
    api.reader.reset_mock()
    api.identity.return_value = "e" * 64
    response = api.client.get(api.path, params={**api.params, "cursor": first["next_cursor"]})
    assert response.status_code == 400
    api.reader.assert_not_called()


def test_cursor_does_not_allow_unreviewed_head_to_replace_parent(api):
    first = api.client.get(api.path, params=api.params).json()
    api.health.reset_mock()
    response = api.client.get(
        api.path,
        params={**api.params, "head_event_id": "e" * 64, "cursor": first["next_cursor"]},
    )
    assert response.status_code == 400
    api.health.assert_not_called()


def test_new_page_clock_cannot_hide_a_changed_prefix(api):
    first = api.client.get(api.path, params=api.params).json()
    changed = api.values[-1].model_dump()
    changed["record"]["recorded_at"] = NOW + timedelta(seconds=1)
    from laicai.platform.incident_timeline_schemas import TimelineEntry

    api.values[-1] = TimelineEntry.model_validate(changed)
    response = api.client.get(api.path, params={**api.params, "cursor": first["next_cursor"]})
    assert response.status_code == 503
    api.writer.assert_not_called()


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
def test_timeline_is_get_only_with_no_historical_acknowledgement(api, method):
    response = api.client.request(method, api.path, params=api.params)
    assert response.status_code == 405
    api.reader.assert_not_called()
    api.writer.assert_not_called()
