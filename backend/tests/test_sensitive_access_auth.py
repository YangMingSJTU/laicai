"""Actual access middleware/routes, with closed recording seams and no database."""

import pytest
from fastapi.testclient import TestClient
from test_access_control import LOGIN, ORIGIN, PASSWORD, config

from laicai.main import create_app
from laicai.platform import access_control
from laicai.platform import sensitive_access_capture as capture


@pytest.fixture
def app(monkeypatch):
    monkeypatch.setattr(
        access_control, "verify_password", lambda password, _verifier: password == PASSWORD
    )
    return create_app(config())


def test_success_and_rejections_capture_actual_decisions_once_but_session_get_does_not(
    monkeypatch, app
):
    events = []

    def observed(context, **event):
        events.append(event)
        return capture.Registration(f"{len(events):032x}", "recorded")

    monkeypatch.setattr(capture, "capture", observed)
    with TestClient(app, base_url=ORIGIN) as client:
        response = client.post("/api/v1/auth/login", json={"password": PASSWORD}, headers=LOGIN)
        assert response.status_code == 200 and response.json()["state"] == "authenticated"
        assert response.headers[capture.STATUS_HEADER] == "recorded"
        assert response.headers[capture.ID_HEADER] == "0" * 31 + "1"
        csrf = response.json()["csrf_token"]
        assert client.get("/api/v1/auth/session").status_code == 200
        rejected = client.post("/api/v1/auth/logout", json={}, headers=LOGIN)
        assert rejected.status_code == 403
        assert rejected.headers[capture.STATUS_HEADER] == "recorded"
        ended = client.post("/api/v1/auth/logout", json={}, headers=LOGIN | {"X-Laicai-CSRF": csrf})
        assert ended.status_code == 200 and ended.json()["state"] == "anonymous"
        assert client.get("/api/v1/auth/session").json()["state"] == "anonymous"
        assert len(events) == 3
    assert [(e["action"], e["outcome"], e["reason"]) for e in events] == [
        ("access.login", "session_created", "ACCESS_SESSION_CREATED"),
        ("access.logout", "rejected", "ACCESS_CSRF_REJECTED"),
        ("access.logout", "logout_processed", "ACCESS_LOGOUT_PROCESSED"),
    ]


def test_capture_implementation_failure_does_not_reverse_authentication(monkeypatch, app):
    def broken(*args, **kwargs):
        raise RuntimeError("PRIVATE_CAPTURE_ERROR")

    monkeypatch.setattr(capture, "capture", broken)
    with TestClient(app, base_url=ORIGIN) as client:
        result = client.post("/api/v1/auth/login", json={"password": PASSWORD}, headers=LOGIN)
        assert result.status_code == 200 and result.json()["state"] == "authenticated"
        assert result.headers[capture.STATUS_HEADER] == "unconfirmed"
        assert capture.ID_HEADER not in result.headers
        csrf = result.json()["csrf_token"]
        result = client.post(
            "/api/v1/auth/logout", json={}, headers=LOGIN | {"X-Laicai-CSRF": csrf}
        )
        assert result.status_code == 200 and result.json()["state"] == "anonymous"
        assert result.headers[capture.STATUS_HEADER] == "unconfirmed"
        assert "PRIVATE" not in result.text


@pytest.mark.parametrize("failed", [False, True])
def test_access_engine_cleanup_is_sticky_in_normal_lifespan(app, failed):
    with TestClient(app, base_url=ORIGIN):
        assert app.state.access_audit_cleanup_confirmed is True
        if failed:
            app.state.access_audit_cleanup_confirmed = False
    assert app.state.local_shutdown_state == {
        "monitor_drained": True,
        "engine_cleanup_confirmed": not failed,
    }


def test_origin_rejection_is_an_access_event_only_for_the_actual_auth_endpoints(monkeypatch, app):
    events = []

    def observed(context, **event):
        events.append(event)
        return capture.Registration("a" * 32, "recorded")

    monkeypatch.setattr(capture, "capture", observed)
    with TestClient(app, base_url=ORIGIN) as client:
        ordinary = client.post("/api/v1/unknown", json={}, headers=LOGIN)
        assert ordinary.status_code == 401 and capture.STATUS_HEADER not in ordinary.headers
        rejected = client.post("/api/v1/auth/login", json={"password": PASSWORD})
        assert rejected.status_code == 403
        assert rejected.headers[capture.STATUS_HEADER] == "recorded"
    assert len(events) == 1 and events[0]["reason"] == "ACCESS_ORIGIN_REJECTED"
