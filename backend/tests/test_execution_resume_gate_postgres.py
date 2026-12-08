"""Read-only provider isolation against a dedicated PostgreSQL test database."""

import os
from copy import deepcopy
from dataclasses import replace
from uuid import uuid4

import pytest
from pydantic import SecretStr
from resume_fixtures import fixture_inputs
from sqlalchemy import insert, text
from sqlalchemy.orm import Session
from test_execution_resume_gate import context

from laicai.execution import readiness, resume_gate
from laicai.market.models import Instrument
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine

pytestmark = pytest.mark.integration


@pytest.fixture
def database():
    url = os.environ.get("LAICAI_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set LAICAI_TEST_DATABASE_URL to a migrated dedicated PostgreSQL test database")
    engine = create_database_engine(Settings(database_url=SecretStr(url)))
    assert "test" in engine.url.database.lower().split("_")
    with engine.connect() as connection:
        assert connection.scalar(text("SELECT current_database()")) == engine.url.database
        assert connection.scalar(text("SELECT to_regclass('instruments')"))
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture
def workspace(database, monkeypatch):
    request, bundle, registry = fixture_inputs("TEST:" + uuid4().hex)
    _, row, account = context(request, bundle)
    with database.connect() as connection, connection.begin():
        with Session(bind=connection, join_transaction_mode="rollback_only") as session:
            session.add(identity_values(row.instrument_id))
            session.flush()
            monkeypatch.setattr(resume_gate, "TRUSTED_REGISTRY", registry)
            yield session, row, account, request, bundle
        connection.rollback()


def identity_values(identifier):
    return Instrument(
        id=identifier,
        symbol=identifier.partition(":")[2],
        venue="TEST",
        name="Resume gate fixture",
        asset_type="etf",
        currency="CNY",
        timezone="UTC",
        verification_status="fixture",
        capabilities={},
    )


def install(monkeypatch, row, provider):
    monkeypatch.setattr(resume_gate, "PROVIDERS", {row.instrument_id: provider})


def test_provider_has_independent_readonly_transaction_and_detached_context(workspace, monkeypatch):
    session, row, account, request, bundle = workspace
    original_binding = deepcopy(row.binding)
    outer_pid = session.scalar(text("SELECT pg_backend_pid()"))

    def provider(loader, supplied, now):
        assert loader.scalar(text("SHOW transaction_read_only")) == "on"
        assert loader.scalar(text("SELECT pg_backend_pid()")) != outer_pid
        assert now == request.checked_at
        # Nested lists/dicts can change only in the detached provider copy.
        supplied.binding["config"]["instrument_ids"].append("TEST:MUTATION")
        supplied.projection["fake_cash"] = "0"
        # The parent's uncommitted fixture row is intentionally not visible here.
        assert loader.get(Instrument, row.instrument_id) is None
        return request, bundle

    install(monkeypatch, row, provider)
    result = resume_gate.evaluate(session, row, account, request.checked_at)
    assert result["account_id"] == row.id and row.binding == original_binding
    assert row.projection == {}
    assert session.scalar(text("SHOW transaction_read_only")) == "off"
    session.get(Instrument, row.instrument_id).name = "Outer transaction remains writable"
    session.flush()


@pytest.mark.parametrize("transaction_action", ["none", "commit", "rollback"])
def test_actual_provider_write_is_rejected_without_aborting_outer_transaction(
    workspace, monkeypatch, transaction_action
):
    session, row, account, request, bundle = workspace
    inserted_id = "TEST:" + uuid4().hex

    def provider(loader, supplied, now):
        if transaction_action != "none":
            getattr(loader, transaction_action)()
        loader.execute(
            insert(Instrument).values(
                id=inserted_id,
                symbol=inserted_id.partition(":")[2],
                venue="TEST",
                name="Must not persist",
                asset_type="etf",
                currency="CNY",
                timezone="UTC",
                verification_status="fixture",
                capabilities={},
            )
        )
        return request, bundle

    install(monkeypatch, row, provider)
    with pytest.raises(resume_gate.ResumeRejected, match="PROVIDER_STORAGE_UNAVAILABLE"):
        resume_gate.evaluate(session, row, account, request.checked_at)
    assert session.get(Instrument, inserted_id) is None
    assert session.scalar(text("SELECT 1")) == 1
    session.get(Instrument, row.instrument_id).name = "Still writable after rejected adapter"
    session.flush()


def test_loader_does_not_echo_provider_secrets_or_sql(workspace, monkeypatch):
    session, row, account, request, _ = workspace

    def provider(*args):
        raise RuntimeError("postgresql://secret:password@source.invalid/private")

    install(monkeypatch, row, provider)
    with pytest.raises(resume_gate.ResumeRejected) as error:
        resume_gate.evaluate(session, row, account, request.checked_at)
    assert str(error.value) == "RESUME_PROVIDER_UNAVAILABLE"
    assert "password" not in str(error.value)
    assert session.scalar(text("SELECT 1")) == 1


def test_provider_clock_cannot_backdate_evidence_after_receipt(workspace, monkeypatch):
    session, row, account, request, bundle = workspace
    # Actual proof recording remains later than the service acceptance clock.
    before_receipt = bundle.market.proof.recorded_at.replace(second=0)
    install(monkeypatch, row, lambda *args: (request, bundle))
    with pytest.raises(resume_gate.ResumeRejected, match="READINESS_BLOCKED"):
        resume_gate.evaluate(session, row, account, before_receipt.replace(minute=0))


def test_fixture_identity_is_verified_in_actual_database_before_provider(workspace, monkeypatch):
    session, row, account, request, _ = workspace
    session.get(Instrument, row.instrument_id).verification_status = "unverified"
    session.flush()

    def should_not_run(*args):
        pytest.fail("an unapproved identity reached the provider")

    install(monkeypatch, row, should_not_run)
    with pytest.raises(resume_gate.ResumeRejected, match="FIXTURE_IDENTITY_REQUIRED"):
        resume_gate.evaluate(session, row, account, request.checked_at)


def test_readonly_provider_cannot_self_approve_even_with_complete_fixture(workspace, monkeypatch):
    session, row, account, request, bundle = workspace
    monkeypatch.setattr(resume_gate, "TRUSTED_REGISTRY", readiness.TrustedRegistry())
    install(monkeypatch, row, lambda *args: (replace(request, test_scope=True), bundle))
    with pytest.raises(resume_gate.ResumeRejected, match="READINESS_BLOCKED"):
        resume_gate.evaluate(session, row, account, request.checked_at)
