"""HTTP readiness boundaries with in-memory dependencies, never a live database."""

from contextlib import nullcontext
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError
from test_execution_readiness import inputs

from laicai.execution import readiness as gate
from laicai.execution import readiness_routes as routes
from laicai.execution import readiness_service as service
from laicai.market.catalog import (
    CatalogIdentityUnavailable,
    candidate_instrument,
    registered_instrument,
)
from laicai.platform.health import DependencyHealth

NOW = datetime(2026, 1, 9, 16, tzinfo=UTC)
PATH = "/api/v1/simulations/readiness"


@pytest.fixture
def endpoint(monkeypatch):
    identity = candidate_instrument().model_copy(
        update={
            "id": "XTEST:READINESS",
            "symbol": "READINESS",
            "venue": "XTEST",
            "timezone": "UTC",
            "verification_status": "verified",
        }
    )
    app = FastAPI()
    app.state.engine = object()
    app.include_router(routes.router, prefix="/api/v1")
    statements = []

    class ReadSession:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def begin(self):
            return nullcontext(self)

        def execute(self, statement):
            statements.append(str(statement))

    session = ReadSession()
    providers = {}
    health = Mock(return_value=DependencyHealth(status="ready"))
    registered = Mock(side_effect=lambda _session, _configured: identity)
    monkeypatch.setattr(service, "database_health", health)
    monkeypatch.setattr(service, "registered_instrument", registered)
    monkeypatch.setattr(service, "Session", lambda _: session)
    monkeypatch.setattr(service, "utc_now", lambda: NOW)
    monkeypatch.setattr(service, "READINESS_PROVIDERS", providers)
    monkeypatch.setattr(service, "TRUSTED_REGISTRY", gate.TrustedRegistry())
    monkeypatch.setattr(
        routes,
        "find_instrument",
        lambda instrument_id: identity if instrument_id == identity.id else None,
    )
    with TestClient(app) as client:
        yield SimpleNamespace(
            client=client,
            identity=identity,
            app=app,
            providers=providers,
            health=health,
            registered=registered,
            statements=statements,
            session=session,
        )


def read(endpoint, **params):
    return endpoint.client.get(PATH, params={"instrument_id": endpoint.identity.id, **params})


def register(endpoint, request=None, bundle=None):
    default, _, _ = inputs("real")
    provider = Mock(return_value=(request or default, bundle or gate.EvidenceBundle()))
    endpoint.providers[endpoint.identity.id] = provider
    return provider


def error(response, status, code):
    assert response.status_code == status, response.text
    assert response.json()["detail"]["code"] == code
    assert response.headers["cache-control"] == "no-store"
    assert "secret-password" not in response.text


def test_production_registries_start_empty():
    assert not service.READINESS_PROVIDERS
    assert service.TRUSTED_REGISTRY == gate.TrustedRegistry()


def test_unknown_identity_returns_404_without_loading_or_touching_storage(endpoint):
    error(read(endpoint, instrument_id="XTEST:UNKNOWN"), 404, "INSTRUMENT_NOT_FOUND")
    endpoint.health.assert_not_called()
    endpoint.registered.assert_not_called()
    assert endpoint.statements == []


@pytest.mark.parametrize(
    "query",
    [
        "",
        "?instrument_id=",
        "?instrument_id=" + "a" * 65,
        "?instrument_id=XTEST:READINESS&instrument_id=XTEST:READINESS",
        "?instrument_id=XTEST:READINESS&now=2026-01-09",
        "?instrument_id=XTEST:READINESS&checked_at=2026-01-09",
        "?instrument_id=XTEST:READINESS&clock=historical",
        "?instrument_id=XTEST:READINESS&approval=true",
        "?instrument_id=XTEST:READINESS&test_scope=true",
    ],
)
def test_client_cannot_supply_clock_scope_or_approval(endpoint, query):
    error(endpoint.client.get(PATH + query), 422, "READINESS_QUERY_INVALID")
    endpoint.health.assert_not_called()
    endpoint.registered.assert_not_called()
    assert endpoint.statements == []


@pytest.mark.parametrize("method", ["post", "put", "patch", "delete"])
def test_public_payload_upload_and_account_mutation_are_not_routes(endpoint, method):
    response = endpoint.client.request(method, PATH, json={"approved": True, "account": "new"})
    assert response.status_code == 405
    assert endpoint.statements == []


@pytest.mark.parametrize("database_configured", [True, False])
def test_missing_provider_reports_all_four_missing_without_fabricated_window(
    endpoint, database_configured
):
    if not database_configured:
        endpoint.app.state.engine = None
    response = read(endpoint)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["checked_at"] == NOW.isoformat()
    assert body["status"] == "blocked" and body["data_mode"] == "unavailable"
    assert not any(
        body[key] for key in ("simulation_enabled", "formal_data_ready", "fixture_data_ready")
    )
    assert body["valid_until"] is body["next_session"] is None
    assert [item["category"] for item in body["capabilities"]] == list(gate.CATEGORIES)
    assert all(
        item["status"] == "blocked" and item["evidence_id"] is None for item in body["capabilities"]
    )
    assert [reason["code"] for reason in body["reasons"]] == ["EVIDENCE_MISSING"] * 4
    assert "history_start" not in body and "history_end" not in body
    if database_configured:
        endpoint.health.assert_called_once_with(endpoint.app.state.engine)
        endpoint.registered.assert_called_once_with(endpoint.session, endpoint.identity)
        assert endpoint.statements == ["SET TRANSACTION READ ONLY"]
    else:
        endpoint.health.assert_not_called()
        endpoint.registered.assert_not_called()
        assert endpoint.statements == []


def use_registered_catalog(endpoint, monkeypatch):
    """Exercise the real catalog resolver against a memory-only registered row."""
    configured = endpoint.identity.model_copy(update={"verification_status": "unverified"})
    monkeypatch.setattr(
        routes,
        "find_instrument",
        lambda instrument_id: configured if instrument_id == configured.id else None,
    )
    monkeypatch.setattr(service, "registered_instrument", registered_instrument)

    def get(_model, _identifier):
        assert endpoint.statements == ["SET TRANSACTION READ ONLY"]
        # The real DB returns an ORM row, not an already-validated Pydantic model.
        return SimpleNamespace(**vars(endpoint.identity))

    endpoint.session.get = Mock(side_effect=get)
    return configured


@pytest.mark.parametrize("with_provider", [False, True])
def test_registered_verified_identity_matches_catalog_even_when_provider_is_missing(
    endpoint, monkeypatch, with_provider
):
    configured = use_registered_catalog(endpoint, monkeypatch)
    if with_provider:
        provider = register(endpoint)
    body = read(endpoint).json()
    assert body["verification_status"] == "verified"
    assert body["instrument_id"] == endpoint.identity.id
    assert body["status"] == "blocked"
    assert body["formal_data_ready"] is body["simulation_enabled"] is False
    assert configured.verification_status == "unverified"
    endpoint.session.get.assert_called_once()
    if with_provider:
        supplied_identity = provider.call_args.args[1]
        assert supplied_identity.verification_status == "verified"
        assert supplied_identity == endpoint.identity
    else:
        assert body["data_mode"] == "unavailable"
        assert [reason["code"] for reason in body["reasons"]] == ["EVIDENCE_MISSING"] * 4


@pytest.mark.parametrize("with_provider", [False, True])
def test_configured_unhealthy_database_is_503_even_without_provider(endpoint, with_provider):
    if with_provider:
        provider = register(endpoint)
    endpoint.health.return_value = DependencyHealth(status="unreachable")
    error(read(endpoint), 503, "READINESS_STORAGE_UNAVAILABLE")
    endpoint.registered.assert_not_called()
    assert endpoint.statements == []
    if with_provider:
        provider.assert_not_called()


@pytest.mark.parametrize("change", ["missing", "currency", "name", "invalid_status"])
def test_missing_or_conflicting_registered_identity_is_503_not_candidate_fallback(
    endpoint, monkeypatch, change
):
    use_registered_catalog(endpoint, monkeypatch)
    if change == "missing":
        endpoint.session.get.side_effect = None
        endpoint.session.get.return_value = None
    elif change == "currency":
        endpoint.identity.currency = "USD"
    elif change == "name":
        endpoint.identity.name = " "
    else:
        endpoint.identity.verification_status = "secret-password"
    error(read(endpoint), 503, "READINESS_IDENTITY_UNAVAILABLE")


def test_registered_fixture_cannot_be_promoted_from_unverified_candidate(endpoint, monkeypatch):
    use_registered_catalog(endpoint, monkeypatch)
    endpoint.identity.verification_status = "fixture"
    provider = register(endpoint)
    error(read(endpoint), 403, "FIXTURE_NOT_ALLOWED")
    provider.assert_not_called()


def test_no_database_no_provider_keeps_unverified_candidate_blocked(endpoint, monkeypatch):
    configured = use_registered_catalog(endpoint, monkeypatch)
    endpoint.app.state.engine = None
    body = read(endpoint).json()
    assert body["verification_status"] == configured.verification_status == "unverified"
    assert body["status"] == "blocked"
    assert body["formal_data_ready"] is body["simulation_enabled"] is False
    endpoint.health.assert_not_called()
    endpoint.session.get.assert_not_called()


def test_registered_identity_error_is_sanitized_before_provider(endpoint):
    provider = register(endpoint)
    endpoint.registered.side_effect = CatalogIdentityUnavailable("secret-password")
    error(read(endpoint), 503, "READINESS_IDENTITY_UNAVAILABLE")
    provider.assert_not_called()


def test_identity_database_read_failure_stays_503_without_provider(endpoint):
    endpoint.registered.side_effect = OperationalError(
        "SELECT secret-password", {}, Exception("secret-password")
    )
    error(read(endpoint), 503, "READINESS_STORAGE_UNAVAILABLE")


@pytest.mark.parametrize("status", ["not_configured", "unreachable", "schema_pending"])
def test_actual_provider_requires_healthy_storage_and_does_not_return_false_readiness(
    endpoint, status
):
    provider = register(endpoint)
    endpoint.health.return_value = DependencyHealth(status=status)
    if status == "not_configured":
        endpoint.app.state.engine = None
    error(read(endpoint), 503, "READINESS_STORAGE_UNAVAILABLE")
    provider.assert_not_called()
    assert endpoint.statements == []


def test_unverified_catalog_cannot_be_promoted_by_registering_provider(endpoint):
    endpoint.identity.verification_status = "unverified"
    provider = register(endpoint)
    result = read(endpoint)
    assert result.status_code == 200
    body = result.json()
    assert body["status"] == "blocked" and body["data_mode"] == "unavailable"
    assert [item["code"] for item in body["reasons"]] == ["IDENTITY_NOT_VERIFIED"] * 4
    assert not body["formal_data_ready"] and not body["simulation_enabled"]
    provider.assert_not_called()
    endpoint.health.assert_called_once_with(endpoint.app.state.engine)
    endpoint.registered.assert_called_once_with(endpoint.session, endpoint.identity)
    assert endpoint.statements == ["SET TRANSACTION READ ONLY"]


@pytest.mark.parametrize("fixture_field", ["id", "verification_status"])
def test_fixture_catalog_is_rejected_before_any_provider_is_loaded(endpoint, fixture_field):
    setattr(
        endpoint.identity, fixture_field, "TEST:READINESS" if fixture_field == "id" else "fixture"
    )
    provider = register(endpoint)
    error(read(endpoint), 403, "FIXTURE_NOT_ALLOWED")
    provider.assert_not_called()
    endpoint.health.assert_not_called()


@pytest.mark.parametrize(
    "field,value",
    [
        ("instrument_id", "XTEST:OTHER"),
        ("venue", "OTHER"),
        ("currency", "USD"),
        ("timezone", "Asia/Shanghai"),
        ("data_mode", "fixture"),
        ("test_scope", True),
    ],
)
def test_provider_request_identity_checks_precede_pure_evaluation(
    endpoint, monkeypatch, field, value
):
    request, _, _ = inputs("real")
    register(endpoint, replace(request, **{field: value}))
    checker = Mock(side_effect=AssertionError("must not evaluate an unbound request"))
    monkeypatch.setattr(gate, "check_readiness", checker)
    error(read(endpoint), 503, "READINESS_PROVIDER_IDENTITY_MISMATCH")
    checker.assert_not_called()


@pytest.mark.parametrize(
    "field,value",
    [
        ("instrument_id", "TEST:READINESS"),
        ("venue", "OTHER"),
        ("currency", "USD"),
        ("data_mode", "fixture"),
    ],
)
def test_provider_proof_identity_cannot_smuggle_fixture_or_another_asset(
    endpoint, monkeypatch, field, value
):
    request, bundle, _ = inputs("real")
    market = replace(bundle.market, proof=replace(bundle.market.proof, **{field: value}))
    register(endpoint, request, replace(bundle, market=market))
    checker = Mock(side_effect=AssertionError("must not evaluate mismatched proof"))
    monkeypatch.setattr(gate, "check_readiness", checker)
    error(read(endpoint), 503, "READINESS_PROVIDER_IDENTITY_MISMATCH")
    checker.assert_not_called()


def test_provider_calendar_timezone_is_bound_to_catalog_before_evaluation(endpoint, monkeypatch):
    request, bundle, _ = inputs("real")
    register(
        endpoint,
        request,
        replace(bundle, calendar=replace(bundle.calendar, timezone="Asia/Shanghai")),
    )
    checker = Mock()
    monkeypatch.setattr(gate, "check_readiness", checker)
    error(read(endpoint), 503, "READINESS_PROVIDER_IDENTITY_MISMATCH")
    checker.assert_not_called()


def test_provider_cannot_rewrite_catalog_identity_used_to_check_its_payload(endpoint, monkeypatch):
    request, _, _ = inputs("real")

    def provider(_session, identity, _checked_at):
        identity.currency = "USD"
        return replace(request, currency="USD"), gate.EvidenceBundle()

    endpoint.providers[endpoint.identity.id] = provider
    checker = Mock()
    monkeypatch.setattr(gate, "check_readiness", checker)
    error(read(endpoint), 503, "READINESS_PROVIDER_IDENTITY_MISMATCH")
    assert endpoint.identity.currency == "CNY"
    checker.assert_not_called()


@pytest.mark.parametrize(
    "payload", [None, (), [], (None, None), ("request", gate.EvidenceBundle())]
)
def test_malformed_provider_return_is_sanitized_without_evaluation(endpoint, monkeypatch, payload):
    endpoint.providers[endpoint.identity.id] = Mock(return_value=payload)
    checker = Mock()
    monkeypatch.setattr(gate, "check_readiness", checker)
    error(read(endpoint), 503, "READINESS_PROVIDER_INPUT_INVALID")
    checker.assert_not_called()


def test_server_owns_check_time_and_enforces_read_only_transaction(endpoint, monkeypatch):
    request, _, _ = inputs("real")
    provider = register(endpoint, replace(request, checked_at=datetime(2000, 1, 1, tzinfo=UTC)))
    checker = Mock(wraps=gate.check_readiness)
    monkeypatch.setattr(gate, "check_readiness", checker)
    result = read(endpoint)
    assert result.status_code == 200
    assert result.json()["checked_at"] == NOW.isoformat()
    provider.assert_called_once_with(endpoint.session, endpoint.identity, NOW)
    assert endpoint.statements == ["SET TRANSACTION READ ONLY"]
    bound_request, _, registry = checker.call_args.args
    assert bound_request.checked_at == NOW and bound_request.test_scope is False
    assert registry == gate.TrustedRegistry()


def test_unapproved_actual_evidence_stays_blocked_even_when_complete(endpoint):
    request, bundle, _ = inputs("real")
    register(endpoint, request, bundle)
    body = read(endpoint).json()
    assert body["status"] == "blocked" and body["data_mode"] == "real"
    assert sum(reason["code"] == "SOURCE_NOT_APPROVED" for reason in body["reasons"]) == 4
    assert not body["formal_data_ready"] and not body["simulation_enabled"]


def test_stale_evidence_is_blocked_using_server_clock_not_provider_clock(endpoint, monkeypatch):
    request, bundle, registry = inputs("real")
    register(endpoint, request, bundle)
    monkeypatch.setattr(service, "utc_now", lambda: NOW + timedelta(minutes=20))
    grants = tuple(replace(item, max_age=timedelta(minutes=10)) for item in registry.approvals)
    monkeypatch.setattr(service, "TRUSTED_REGISTRY", replace(registry, approvals=grants))
    response = read(endpoint)
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "blocked" and not body["formal_data_ready"]
    assert sum(reason["code"] == "EVIDENCE_STALE" for reason in body["reasons"]) == 4
    assert body["valid_until"] is body["next_session"] is None


@pytest.mark.parametrize(
    "failure", [TimeoutError("secret-password"), RuntimeError("secret-password")]
)
def test_provider_failures_are_503_without_raw_exception_leaks(endpoint, failure):
    endpoint.providers[endpoint.identity.id] = Mock(side_effect=failure)
    error(read(endpoint), 503, "READINESS_PROVIDER_UNAVAILABLE")


def test_database_read_failure_is_503_not_missing_or_ready(endpoint):
    endpoint.providers[endpoint.identity.id] = Mock(
        side_effect=OperationalError("SELECT secret-password", {}, Exception("secret-password"))
    )
    error(read(endpoint), 503, "READINESS_STORAGE_UNAVAILABLE")


def test_storage_health_failure_never_leaks_driver_details(endpoint):
    provider = register(endpoint)
    endpoint.health.side_effect = OperationalError(
        "SELECT secret-password", {}, Exception("secret-password")
    )
    error(read(endpoint), 503, "READINESS_STORAGE_UNAVAILABLE")
    provider.assert_not_called()


def test_data_ready_never_activates_simulation_or_exposes_raw_evidence(endpoint, monkeypatch):
    request, bundle, registry = inputs("real")
    register(endpoint, request, bundle)
    monkeypatch.setattr(service, "TRUSTED_REGISTRY", registry)
    response = read(endpoint)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["status"] == "data_ready" and body["formal_data_ready"]
    assert body["simulation_enabled"] is body["fixture_data_ready"] is False
    assert "SIMULATION_NOT_IMPLEMENTED" in body["limits"]
    assert "DATA_PREREQUISITES_ONLY_NOT_ACCOUNT_ACTIVATION" in body["limits"]
    assert len(body["capabilities"]) == 4 and body["reasons"] == []
    assert body["next_session"] == {
        "opens_at": bundle.calendar.calendar.sessions[-1].opens_at.isoformat(),
        "closes_at": bundle.calendar.calendar.sessions[-1].closes_at.isoformat(),
    }
    for forbidden in (
        "samples",
        "events",
        "known_cases",
        "proof",
        "evidence_hash",
        "adapter_hash",
        "volume",
        "open",
        "close",
    ):
        assert f'"{forbidden}"' not in response.text
    assert endpoint.statements == ["SET TRANSACTION READ ONLY"]


def test_fixture_ready_report_cannot_be_promoted_by_public_serializer(endpoint, monkeypatch):
    register(endpoint)
    fixture_request, fixture_bundle, fixture_registry = inputs("fixture")
    fixture_report = gate.check_readiness(fixture_request, fixture_bundle, fixture_registry)
    assert fixture_report.status == "fixture_ready"
    monkeypatch.setattr(gate, "check_readiness", Mock(return_value=fixture_report))
    error(read(endpoint), 503, "READINESS_PROVIDER_INPUT_INVALID")
