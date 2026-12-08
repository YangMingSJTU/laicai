"""Public exposure is a separate GET-only app, not a CORS switch on the private API."""

import os
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

from laicai.market import (
    intraday_collector,
    intraday_public,
    intraday_public_server,
    intraday_transport,
)

ORIGIN = "https://example.github.io"
DB = "postgresql+psycopg://reader:private-secret@127.0.0.1:5544/laicai_test_public_reader"


@pytest.fixture(autouse=True)
def isolated_environment(monkeypatch):
    for key in list(os.environ):
        if key.upper().startswith(("LAICAI_", "PG")):
            monkeypatch.delenv(key)


def config(**changes):
    return intraday_public.PublicMonitorSettings(
        **{
            "enabled": True,
            "allowed_origin": ORIGIN,
            **changes,
        }
    )


@pytest.mark.parametrize(
    "origin",
    [
        "*",
        "null",
        "http://example.github.io",
        "https://example.github.io/",
        "https://example.github.io/repository",
        "https://example.github.io?private=secret",
        "https://example.github.io#fragment",
        "https://user:secret@example.github.io",
        "https://example.github.io:443",
        "https://EXAMPLE.github.io",
        "https://example.github.io\n",
        "https://example.github.io,https://other.github.io",
    ],
)
def test_only_one_exact_https_origin_without_pages_path(origin):
    with pytest.raises(ValidationError) as caught:
        config(allowed_origin=origin)
    assert "private=secret" not in str(caught.value)


def test_enabled_requires_origin_and_auth_is_not_a_public_dependency(monkeypatch):
    with pytest.raises(ValidationError):
        intraday_public.PublicMonitorSettings(enabled=True)
    monkeypatch.setenv("LAICAI_AUTH_ENABLED", "1")
    # No password, auth origin, AccessRuntime or login is needed for this app.
    settings = config()
    assert not hasattr(settings, "auth_enabled")
    with TestClient(intraday_public.create_public_app(settings)) as client:
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json() == {
            "contract": "public-monitor-health/v1",
            "status": "unconfigured",
            "read_only": True,
        }
        assert "set-cookie" not in health.headers
        monitor = client.get("/api/v1/monitor")
        assert monitor.status_code == 200
        assert monitor.json()["quote_status"] == "unconfigured"
        assert monitor.json()["instruments"] == monitor.json()["alerts"] == []


@pytest.mark.parametrize(
    "enabled,source",
    [
        (False, None),
        (False, "http://127.0.0.1:8765/quotes"),
        (True, None),
    ],
)
def test_no_database_or_active_source_reuses_truthful_empty_contract(monkeypatch, enabled, source):
    def forbidden(*_args, **_kwargs):
        pytest.fail("Unconfigured public read must not create a DB, collect or fetch")

    monkeypatch.setattr(intraday_public, "create_database_engine", forbidden)
    monkeypatch.setattr(intraday_collector, "run_collector", forbidden)
    monkeypatch.setattr(intraday_transport, "fetch", forbidden)
    original_read = intraday_public.intraday_service.read_monitor
    reads = []

    def read(engine, settings):
        reads.append(engine)
        return original_read(engine, settings)

    monkeypatch.setattr(intraday_public.intraday_service, "read_monitor", read)
    settings = config(
        intraday_monitor_enabled=enabled,
        intraday_source_url=None if source is None else SecretStr(source),
    )
    with TestClient(intraday_public.create_public_app(settings)) as client:
        response = client.get("/api/v1/monitor", headers={"Origin": ORIGIN})
        assert response.status_code == 200
        body = response.json()
        assert body["contract"] == "intraday-monitor/v3"
        assert body["quote_status"] == "unconfigured"
        assert body["source_id"] is body["fresh_until"] is body["last_error_code"] is None
        assert body["instruments"] == body["rules"] == body["alerts"] == []
        assert body["poll_interval_seconds"] == 60
        assert body["collection_interval_seconds"] == 300
        assert body["time_policy"] == "five-minute-snapshot-skew60/v1"
        assert body["availability"] == "unconfigured"
        assert body["last_success_at"] is body["next_expected_check_at"] is None
        assert body["snapshot_expires_at"] is None
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["access-control-allow-origin"] == ORIGIN
        assert reads == [None]
        assert client.get("/health").json()["status"] == "unconfigured"
        assert client.post("/api/v1/monitor").status_code == 405


def test_source_without_database_still_returns_closed_failure_without_fetch(monkeypatch):
    def forbidden(*_args, **_kwargs):
        pytest.fail("No DB must never start collection or contact the relay")

    monkeypatch.setattr(intraday_public, "create_database_engine", forbidden)
    monkeypatch.setattr(intraday_collector, "run_collector", forbidden)
    monkeypatch.setattr(intraday_transport, "fetch", forbidden)
    settings = config(
        intraday_monitor_enabled=True,
        intraday_source_url=SecretStr("http://127.0.0.1:8765/quotes"),
    )
    with TestClient(intraday_public.create_public_app(settings)) as client:
        response = client.get("/api/v1/monitor", headers={"Origin": ORIGIN})
        assert response.status_code == 503
        assert response.json()["detail"]["code"] == "PUBLIC_MONITOR_DATABASE_NOT_CONFIGURED"
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["access-control-allow-origin"] == ORIGIN
        assert client.get("/health").json()["status"] == "unconfigured"


def test_default_disabled_creates_no_engine_or_collector(monkeypatch):
    def forbidden(*_args, **_kwargs):
        pytest.fail("Disabled public reader created an engine or started collection")

    monkeypatch.setattr(intraday_public, "create_database_engine", forbidden)
    monkeypatch.setattr(intraday_collector, "run_collector", forbidden)
    settings = intraday_public.PublicMonitorSettings(database_url=SecretStr(DB))
    app = intraday_public.create_public_app(settings)
    with TestClient(app) as client:
        assert client.get("/health").json()["status"] == "disabled"
        result = client.get("/api/v1/monitor")
        assert result.status_code == 403
        assert result.json()["detail"]["code"] == "PUBLIC_MONITOR_DISABLED"
    assert app.state.public_engine_cleanup_confirmed is True


@pytest.fixture
def public_client(monkeypatch):
    engine = object()
    created, disposed, reads = [], [], []
    sentinel = intraday_public.intraday_service.empty_monitor()

    def create(settings):
        created.append(settings)
        return engine

    def dispose(value):
        disposed.append(value)
        return True

    def read(value, settings):
        assert value is engine
        reads.append(settings)
        return sentinel

    monkeypatch.setattr(intraday_public, "create_database_engine", create)
    monkeypatch.setattr(intraday_public, "dispose_checked", dispose)
    monkeypatch.setattr(intraday_public.intraday_service, "read_monitor", read)
    monkeypatch.setattr(intraday_collector, "run_collector", lambda *_: pytest.fail("No collector"))
    app = intraday_public.create_public_app(config(database_url=SecretStr(DB)))
    with TestClient(app, base_url="https://reader.example.ts.net") as client:
        yield SimpleNamespace(
            app=app,
            client=client,
            created=created,
            disposed=disposed,
            reads=reads,
            sentinel=sentinel,
            engine=engine,
        )
    assert disposed == [engine]
    assert app.state.engine is None
    assert app.state.public_engine_cleanup_confirmed is True


def test_same_monitor_dto_exact_cors_without_credentials(public_client):
    env = public_client
    result = env.client.get("/api/v1/monitor", headers={"Origin": ORIGIN})
    assert result.status_code == 200
    assert result.json() == env.sentinel
    assert result.headers["access-control-allow-origin"] == ORIGIN
    assert "access-control-allow-credentials" not in result.headers
    assert "set-cookie" not in result.headers
    assert result.headers["cache-control"] == "no-store"
    assert result.headers["x-content-type-options"] == "nosniff"
    assert len(env.reads) == 1
    assert len(env.created) == 1


def test_non_browser_public_read_needs_no_cookie_or_token(public_client):
    response = public_client.client.get("/api/v1/monitor")
    assert response.status_code == 200
    assert response.json() == public_client.sentinel
    assert "access-control-allow-origin" not in response.headers
    assert "www-authenticate" not in response.headers


@pytest.mark.parametrize(
    "origin",
    [
        "https://other.github.io",
        "https://example.github.io.attacker.example",
        "null",
        "*",
    ],
)
def test_other_origins_rejected_before_reading(public_client, origin):
    response = public_client.client.get("/api/v1/monitor", headers={"Origin": origin})
    assert response.status_code == 403
    assert "access-control-allow-origin" not in response.headers
    assert public_client.reads == []


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE", "HEAD", "TRACE"])
@pytest.mark.parametrize("path", ["/api/v1/monitor", "/health"])
def test_no_write_or_head_method_reaches_reader(public_client, method, path):
    response = public_client.client.request(method, path, headers={"Origin": ORIGIN})
    assert response.status_code == 405
    assert response.headers["allow"] == "GET"
    assert public_client.reads == []


@pytest.mark.parametrize(
    "path",
    [
        "/",
        "/docs",
        "/redoc",
        "/openapi.json",
        "/api/v1/health",
        "/ready",
        "/api/v1/runtime",
        "/api/v1/access/session",
        "/api/v1/instruments",
        "/api/v1/monitor/rules",
        "/api/v1/monitor/commands/00000000-0000-4000-8000-000000000001",
        "/api/v1/accounts",
        "/api/v1/strategies",
        "/api/v1/monitor/",
        "/api/v1/%6donitor",
    ],
)
def test_private_and_unlisted_reads_never_exposed(public_client, path):
    response = public_client.client.get(path, headers={"Origin": ORIGIN})
    assert response.status_code == 404
    assert response.headers["cache-control"] == "no-store"
    assert "access-control-allow-origin" not in response.headers
    assert public_client.reads == []


def test_only_legal_get_preflight_is_allowed(public_client):
    result = public_client.client.options(
        "/api/v1/monitor",
        headers={
            "Origin": ORIGIN,
            "Access-Control-Request-Method": "GET",
        },
    )
    assert result.status_code == 200
    assert result.headers["access-control-allow-origin"] == ORIGIN
    assert result.headers["access-control-allow-methods"] == "GET"
    assert "access-control-allow-credentials" not in result.headers
    for path, method, expected in [
        ("/api/v1/monitor", "POST", 400),
        ("/api/v1/monitor/rules", "GET", 404),
    ]:
        denied = public_client.client.options(
            path,
            headers={
                "Origin": ORIGIN,
                "Access-Control-Request-Method": method,
            },
        )
        assert denied.status_code == expected
    assert public_client.reads == []


def test_queries_and_duplicate_origins_rejected_without_reads(public_client):
    assert public_client.client.get("/api/v1/monitor?account=private").status_code == 422
    response = public_client.client.get(
        "/api/v1/monitor",
        headers=[
            ("Origin", ORIGIN),
            ("Origin", "https://other.github.io"),
        ],
    )
    assert response.status_code == 403
    assert public_client.reads == []


def test_service_failure_is_closed_json_with_cors_and_no_private_diagnostics(
    public_client, monkeypatch
):
    def unavailable(*_args):
        raise RuntimeError("private-secret internal SQL host path and exception")

    monkeypatch.setattr(intraday_public.intraday_service, "read_monitor", unavailable)
    response = public_client.client.get("/api/v1/monitor", headers={"Origin": ORIGIN})
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "PUBLIC_MONITOR_UNAVAILABLE"
    assert "private-secret" not in response.text
    assert "RuntimeError" not in response.text
    assert response.headers["access-control-allow-origin"] == ORIGIN
    assert response.headers["cache-control"] == "no-store"


def test_public_reader_database_setting_overrides_shared_database_without_main_auth(monkeypatch):
    monkeypatch.setenv("LAICAI_DATABASE_URL", DB)
    dedicated = DB.replace("private-secret", "other-secret")
    monkeypatch.setenv("LAICAI_PUBLIC_MONITOR_DATABASE_URL", dedicated)
    monkeypatch.setenv("LAICAI_PUBLIC_MONITOR_ENABLED", "1")
    monkeypatch.setenv("LAICAI_PUBLIC_MONITOR_ALLOWED_ORIGIN", ORIGIN)
    monkeypatch.setenv("LAICAI_INTRADAY_MONITOR_ENABLED", "1")
    monkeypatch.setenv("LAICAI_INTRADAY_SOURCE_URL", "http://127.0.0.1:8765/quotes")
    settings = intraday_public.PublicMonitorSettings()
    assert settings.require_database_url() == dedicated
    assert settings.intraday_monitor_enabled is True
    assert "secret" not in repr(settings)


def test_launcher_is_default_off_and_preserves_global_logging_in_unit_test(monkeypatch):
    # CLI unit checks must not replace process-wide logging hooks in pytest.
    monkeypatch.setattr(intraday_public_server, "configure_safe_logging", lambda: None)
    monkeypatch.setattr(intraday_public_server, "emit_event", lambda *_: None)
    monkeypatch.setattr(intraday_public_server, "_run", lambda *_: pytest.fail("Default off"))
    assert intraday_public_server.main([]) == 2
    assert intraday_public_server.main(["--host", "0.0.0.0"]) == 2
    assert intraday_public_server.main(["--port", "invalid-private-value"]) == 2


@pytest.mark.parametrize(
    "name",
    [
        "PGOPTIONS",
        "PGSERVICE",
        "PGSERVICEFILE",
        "PGHOSTADDR",
        "PGHOST",
        "PGPORT",
        "PGDATABASE",
        "PGUSER",
        "PGPASSWORD",
        "PGPASSFILE",
        "PGSSLMODE",
        "PGAPPNAME",
    ],
)
def test_public_settings_reject_ambient_libpq_overrides_without_echo(monkeypatch, name):
    monkeypatch.setenv(name, "private-override-value")
    with pytest.raises(ValidationError) as caught:
        config(database_url=SecretStr(DB))
    assert "private-override-value" not in str(caught.value)
    assert "PUBLIC_MONITOR_DATABASE_ENVIRONMENT_REJECTED" in str(caught.value)


def test_late_environment_override_is_rejected_before_public_read(public_client, monkeypatch):
    monkeypatch.setenv("PGHOSTADDR", "private-foreign-host")
    response = public_client.client.get("/api/v1/monitor", headers={"Origin": ORIGIN})
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "PUBLIC_MONITOR_UNAVAILABLE"
    assert "private-foreign-host" not in response.text
    assert public_client.reads == []


def test_native_pool_connection_rechecks_environment_before_connect(monkeypatch):
    # Engine construction is lazy. Intercept native connection before any
    # socket is opened; this test does not contact the synthetic URL.
    engine = intraday_public._engine(config(database_url=SecretStr(DB)))
    try:
        monkeypatch.setenv("PGSERVICE", "private-service")
        with pytest.raises(ValueError, match="PUBLIC_MONITOR_DATABASE_ENVIRONMENT_REJECTED"):
            engine.connect()
    finally:
        engine.dispose()
