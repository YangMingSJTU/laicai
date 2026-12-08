"""Real PostgreSQL read-only enforcement; no synthetic row is ever committed.

The XTEST catalog entry and complete evidence exist in test memory only. They do
not approve a real source, populate the catalog, or authorize a simulation account.
"""

import os
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import insert, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from test_execution_readiness import inputs

from laicai.execution import readiness as gate
from laicai.execution import readiness_routes as routes
from laicai.execution import readiness_service as service
from laicai.market.catalog import candidate_instrument
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.health import database_health
from laicai.platform.models import PlatformMetadata
from laicai.research.routes import router as research_router

pytestmark = pytest.mark.integration
PATH = "/api/v1/simulations/readiness"


def database_counts(engine):
    """Check every public table, including queue tables, without changing any row."""
    with engine.connect() as connection:
        tables = connection.scalars(
            text("SELECT tablename FROM pg_catalog.pg_tables WHERE schemaname = 'public'")
        ).all()
        quote = engine.dialect.identifier_preparer.quote
        return {
            table: connection.scalar(text(f"SELECT count(*) FROM public.{quote(table)}"))
            for table in tables
        }


@pytest.fixture
def endpoint(monkeypatch):
    url = os.environ.get("LAICAI_TEST_DATABASE_URL")
    if not url:
        pytest.skip(
            "Set LAICAI_TEST_DATABASE_URL to the migrated dedicated PostgreSQL test database"
        )
    # Pytest uses a disposable suite DB, never the preserved browser acceptance
    # database. Keep identity/schema isolation, without forcing its archived name.
    engine = create_database_engine(Settings(database_url=SecretStr(url), static_dir=None))
    assert "test" in engine.url.database.lower().split("_")
    with engine.connect() as connection:
        assert connection.scalar(text("SELECT current_database()")) == engine.url.database
    assert database_health(engine).status == "ready"
    request, bundle, _ = inputs("real")
    identity = candidate_instrument().model_copy(
        update={
            "id": request.instrument_id,
            "symbol": "READINESS",
            "venue": request.venue,
            "currency": request.currency,
            "timezone": request.timezone,
            "name": "合成只读门禁验收（未入库）",
            "verification_status": "verified",
        }
    )
    providers = {}
    monkeypatch.setattr(service, "READINESS_PROVIDERS", providers)
    monkeypatch.setattr(service, "TRUSTED_REGISTRY", gate.TrustedRegistry())
    # The synthetic XTEST identity stays memory-only; this fixture exercises the
    # actual PostgreSQL read-only provider transaction, not catalog registration.
    monkeypatch.setattr(service, "registered_instrument", lambda _session, _configured: identity)
    monkeypatch.setattr(service, "utc_now", lambda: request.checked_at)
    monkeypatch.setattr(
        routes,
        "find_instrument",
        lambda instrument_id: identity if instrument_id == identity.id else None,
    )
    app = FastAPI()
    app.state.engine = engine
    app.include_router(routes.router, prefix="/api/v1")
    app.include_router(research_router, prefix="/api/v1")
    try:
        with engine.connect() as connection:
            transaction = connection.begin()

            def isolated_session(requested_engine):
                assert requested_engine is engine
                # This remains a real PostgreSQL Session. The outer rollback also
                # prevents persistence if a regression removes the read-only SET.
                return Session(bind=connection, join_transaction_mode="rollback_only")

            monkeypatch.setattr(service, "Session", isolated_session)
            try:
                with TestClient(app) as client:
                    yield SimpleNamespace(
                        client=client,
                        engine=engine,
                        identity=identity,
                        providers=providers,
                        request=request,
                        bundle=bundle,
                    )
            finally:
                if transaction.is_active:
                    transaction.rollback()
    finally:
        engine.dispose()


def test_get_provider_write_is_rejected_by_postgres_without_record_or_queue_changes(endpoint):
    before = database_counts(endpoint.engine)
    attempted_key = "readiness-" + uuid4().hex
    secret_value = "synthetic-secret-must-not-be-echoed"
    observed = []

    def provider(session, _instrument, _checked_at):
        observed.append(session.scalar(text("SHOW transaction_read_only")))
        try:
            session.execute(insert(PlatformMetadata).values(key=attempted_key, value=secret_value))
        except DBAPIError as error:
            observed.append(error.orig.sqlstate)
            raise
        return endpoint.request, endpoint.bundle

    endpoint.providers[endpoint.identity.id] = provider
    response = endpoint.client.get(PATH, params={"instrument_id": endpoint.identity.id})
    assert observed == ["on", "25006"]
    assert response.status_code == 503
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {
        "detail": {
            "code": "READINESS_STORAGE_UNAVAILABLE",
            "message": "核验所需的数据库暂不可用，请稍后重试。",
        }
    }
    for forbidden in (attempted_key, secret_value, "INSERT", "25006", "platform_metadata"):
        assert forbidden not in response.text
    assert database_counts(endpoint.engine) == before
    with endpoint.engine.connect() as connection:
        assert (
            connection.scalar(
                text("SELECT count(*) FROM platform_metadata WHERE key = :key"),
                {"key": attempted_key},
            )
            == 0
        )


def test_select_provider_completes_in_read_only_transaction_but_empty_approvals_block(endpoint):
    before = database_counts(endpoint.engine)
    observed = []

    def provider(session, _instrument, _checked_at):
        observed.append(session.scalar(text("SHOW transaction_read_only")))
        observed.append(session.scalar(text("SELECT 1")))
        return endpoint.request, endpoint.bundle

    endpoint.providers[endpoint.identity.id] = provider
    response = endpoint.client.get(PATH, params={"instrument_id": endpoint.identity.id})
    assert observed == ["on", 1]
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "blocked" and body["data_mode"] == "real"
    assert not any(
        body[key] for key in ("formal_data_ready", "fixture_data_ready", "simulation_enabled")
    )
    assert body["valid_until"] is body["next_session"] is None
    assert {(item["category"], item["code"]) for item in body["reasons"]} == {
        (category, "SOURCE_NOT_APPROVED") for category in gate.CATEGORIES
    } | {("actions", "KNOWN_CASE_NOT_APPROVED")}
    assert database_counts(endpoint.engine) == before


def test_public_account_post_remains_403_with_healthy_postgres_and_no_mutations(endpoint):
    before = database_counts(endpoint.engine)

    def forbidden_provider(*_args):
        raise AssertionError("account rejection must not call a readiness provider")

    endpoint.providers[endpoint.identity.id] = forbidden_provider
    response = endpoint.client.post(
        "/api/v1/simulations",
        json={"instrument_id": endpoint.identity.id, "approved": True, "test_scope": True},
    )
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "SIMULATION_NOT_IMPLEMENTED"
    assert database_counts(endpoint.engine) == before
