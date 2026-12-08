"""Read-only inventory boundaries; metadata only, no fake real OHLC or database."""

from contextlib import nullcontext
from copy import deepcopy
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import OperationalError
from test_market_calendars import rows as rows

from laicai.execution import readiness_routes as routes
from laicai.execution import source_inventory as inventory
from laicai.market.baostock_review import CALENDAR_EVIDENCE_HASH, SOURCE_ID
from laicai.market.calendars import calendar_from_rows
from laicai.market.catalog import candidate_instrument
from laicai.market.models import CalendarSnapshot, Instrument
from laicai.platform.health import DependencyHealth
from laicai.research.pipeline import STRATEGY_ID, digest
from laicai.research.predictions import input_contract

NOW = datetime(2026, 10, 11, 10, tzinfo=UTC)
PATH = "/api/v1/simulations/sources"
ITEM_KEYS = {
    "category",
    "record_status",
    "evidence_id",
    "coverage_start",
    "coverage_end",
    "record_count",
    "received_at",
    "as_of",
    "source_published_at",
    "source_ids",
    "blockers",
    "collection_receipt",
}


@pytest.fixture
def endpoint(monkeypatch, rows):
    configured = candidate_instrument()
    identity = configured.model_copy(update={"verification_status": "verified"})
    calendar = calendar_from_rows(
        rows,
        now=datetime(2026, 10, 10, tzinfo=UTC),
        year=2026,
        evidence_hash=CALENDAR_EVIDENCE_HASH,
        evidence_refs=("reviewed public calendar",),
    )
    stored = SimpleNamespace(
        **calendar.model_dump(
            exclude={"calendar_id", "evidence_hash", "sessions", "evidence_refs"}
        ),
        id=digest({"mode": "real", **calendar.model_dump(mode="json")}),
        data_mode="real",
        evidence=calendar.model_dump(mode="json", exclude={"sessions"}),
        sessions=[item.model_dump(mode="json") for item in calendar.sessions],
    )
    snapshot = SimpleNamespace(
        id="a" * 64,
        instrument_id=identity.id,
        calendar_id=stored.id,
        data_mode="real",
        cutoff=datetime(2026, 10, 10, 10, tzinfo=UTC),
        decision_date=date(2026, 10, 9),
        input_hash="b" * 64,
        quality={"status": "valid", "sample_count": 1, "price_basis": "unadjusted"},
    )
    source = SimpleNamespace(
        id="c" * 64,
        instrument_id=identity.id,
        snapshot_id=snapshot.id,
        strategy_version_id=STRATEGY_ID,
        decision_date=snapshot.decision_date,
        input_hash=snapshot.input_hash,
        status="neutral",
        kind="revision",
        sequence=7,
        observed_at=snapshot.cutoff + timedelta(seconds=1),
    )
    view = SimpleNamespace(
        id=f"v1:{snapshot.id}:none:7", snapshot=snapshot, strategy=None, watermark=7
    )
    app = FastAPI()
    app.state.engine = object()
    app.include_router(routes.router, prefix="/api/v1")
    statements = []
    case = SimpleNamespace(
        app=app,
        configured=configured,
        identity=identity,
        calendar=calendar,
        stored=stored,
        snapshot=snapshot,
        source=source,
        view=view,
        members=[],
        statements=statements,
    )

    class ReadSession:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def begin(self):
            return nullcontext(self)

        @property
        def no_autoflush(self):
            return nullcontext(self)

        def execute(self, query):
            statements.append(str(query.compile(dialect=postgresql.dialect())))
            if str(query).startswith("SELECT market_calendar_collection_receipts."):
                return SimpleNamespace(mappings=lambda: SimpleNamespace(one_or_none=lambda: None))
            return case.members

        def get(self, model, identifier):
            statements.append(f"SELECT {model.__tablename__} {identifier}")
            if model is CalendarSnapshot:
                return case.stored
            assert model is Instrument
            return case.identity

        def scalar(self, query):
            statements.append(str(query.compile(dialect=postgresql.dialect())))
            case.source_query = query
            return case.source

    case.session = ReadSession()
    case.health = Mock(return_value=DependencyHealth(status="ready"))
    case.load_view = Mock(side_effect=lambda *_args: case.view)
    monkeypatch.setattr(inventory, "database_health", case.health)
    monkeypatch.setattr(inventory, "Session", lambda _: case.session)
    monkeypatch.setattr(inventory, "utc_now", lambda: NOW)
    monkeypatch.setattr(inventory, "load_view", case.load_view)
    monkeypatch.setattr(
        routes,
        "find_instrument",
        lambda instrument_id: configured if instrument_id == configured.id else None,
    )
    with TestClient(app) as client:
        case.client = client
        yield case


def read(case, **params):
    return case.client.get(PATH, params={"instrument_id": case.configured.id, **params})


def assert_error(response, status, code):
    assert response.status_code == status, response.text
    assert response.json()["detail"]["code"] == code
    assert response.headers["cache-control"] == "no-store"
    assert "secret-password" not in response.text


def projection_receipts(case, monkeypatch):
    # The mocked validator supplies receipt metadata, not prices. These tests
    # exercise projection only; real seal acceptance is verified independently.
    evidence = {
        "source_id": SOURCE_ID,
        "evidence_hash": "d" * 64,
        "reviewed_at": "2026-10-10T00:00:00+00:00",
        "covered_start": "2026-01-05",
        "covered_end": "2026-12-31",
        "normalization_version": "TEST:inventory-metadata",
        "currency": "CNY",
        "evidence_refs": ["TEST:receipt metadata only"],
    }
    receipts = [
        SimpleNamespace(
            trading_date=date(2026, 10, 8),
            received_at=datetime(2026, 10, 10, 9, tzinfo=UTC),
            source_published_at=None,
            source_id=SOURCE_ID,
            source_evidence=deepcopy(evidence),
        ),
        SimpleNamespace(
            trading_date=date(2026, 10, 9),
            received_at=datetime(2026, 10, 10, 9, 30, tzinfo=UTC),
            source_published_at=None,
            source_id=SOURCE_ID,
            source_evidence=deepcopy(evidence),
        ),
    ]
    case.members = list(enumerate(receipts))
    checker = Mock(return_value=tuple(receipts))
    monkeypatch.setattr(input_contract, "validate_snapshot_seal", checker)
    return receipts, checker


def test_empty_published_history_returns_missing_not_zero_and_never_enables_simulation(endpoint):
    endpoint.view = None
    response = read(endpoint)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert set(body) == {
        "contract",
        "instrument_id",
        "venue",
        "currency",
        "timezone",
        "checked_at",
        "simulation_enabled",
        "formal_data_ready",
        "view_context",
        "items",
    }
    assert body["contract"] == inventory.CONTRACT
    assert body["checked_at"] == NOW.isoformat()
    assert body["view_context"] is None
    assert body["simulation_enabled"] is body["formal_data_ready"] is False
    assert [item["category"] for item in body["items"]] == list(inventory.CATEGORIES)
    for item in body["items"]:
        assert set(item) == ITEM_KEYS
        assert item["record_status"] == "missing"
        assert item["record_count"] is None
        assert item["evidence_id"] is item["received_at"] is item["as_of"] is None
        assert item["coverage_start"] is item["coverage_end"] is None
        assert item["source_published_at"] is None
        assert item["source_ids"] == [] and item["blockers"] == [
            inventory.MISSING[item["category"]]
        ]


def test_projection_keeps_snapshot_context_actual_receipt_and_calendar_as_of_distinct(
    endpoint, monkeypatch
):
    receipts, checker = projection_receipts(endpoint, monkeypatch)
    before = deepcopy((vars(endpoint.snapshot), vars(endpoint.stored), vars(endpoint.source)))
    body = read(endpoint).json()
    market, calendar, opening, actions, rules = body["items"]
    assert body["view_context"] == endpoint.view.id
    assert not body["simulation_enabled"] and not body["formal_data_ready"]
    assert market == {
        "category": "market",
        "record_status": "present",
        "evidence_id": endpoint.snapshot.id,
        "coverage_start": "2026-10-08",
        "coverage_end": "2026-10-09",
        "record_count": 2,
        "received_at": receipts[-1].received_at.isoformat(),
        "as_of": endpoint.snapshot.cutoff.isoformat(),
        "source_published_at": None,
        "source_ids": [SOURCE_ID],
        "blockers": ["SIMULATION_USE_NOT_APPROVED", "OPENING_LIQUIDITY_UNPROVEN"],
        "collection_receipt": None,
    }
    assert calendar["record_status"] == "present" and calendar["evidence_id"] == endpoint.stored.id
    assert calendar["coverage_start"] == "2026-01-01" and calendar["coverage_end"] == "2026-12-31"
    assert calendar["record_count"] == 242
    assert calendar["received_at"] is calendar["source_published_at"] is None
    assert calendar["as_of"] == endpoint.calendar.as_of.isoformat()
    assert calendar["source_ids"] == [endpoint.calendar.calendar_id]
    assert calendar["blockers"] == [
        "OPEN_TIMES_NOT_CAPTURED",
        "SIMULATION_USE_NOT_APPROVED",
        "CALENDAR_COLLECTION_RECEIPT_MISSING",
    ]
    assert all(item["record_status"] == "missing" for item in (opening, actions, rules))
    checker.assert_called_once_with(
        endpoint.snapshot,
        endpoint.source,
        endpoint.members,
        identity=endpoint.identity,
        calendar=endpoint.calendar,
        known_at=NOW,
    )
    assert (vars(endpoint.snapshot), vars(endpoint.stored), vars(endpoint.source)) == before


def test_source_observation_is_bound_to_snapshot_and_watermark_not_lagging_strategy(
    endpoint, monkeypatch
):
    _, checker = projection_receipts(endpoint, monkeypatch)
    endpoint.view.strategy = SimpleNamespace(snapshot_id="older-snapshot", id="older-observation")
    assert read(endpoint).json()["items"][0]["record_status"] == "present"
    assert checker.call_args.args[1] is endpoint.source
    query = endpoint.source_query.compile(dialect=postgresql.dialect())
    assert endpoint.snapshot.id in query.params.values()
    assert STRATEGY_ID in query.params.values() and 7 in query.params.values()
    assert "observations.sequence <=" in str(query)
    assert "observations.snapshot_id =" in str(query)


def test_read_only_repeatable_read_is_first_statement_and_no_mutations_exist(endpoint, monkeypatch):
    projection_receipts(endpoint, monkeypatch)
    assert read(endpoint).status_code == 200
    assert endpoint.statements[0] == "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"
    assert all(statement.startswith("SELECT") for statement in endpoint.statements[1:])
    endpoint.load_view.assert_called_once_with(endpoint.session, endpoint.configured.id)


def test_complete_quality_label_without_full_seal_is_invalid_not_present(endpoint):
    body = read(endpoint).json()
    assert body["items"][0] == inventory.empty_item("market", invalid=True)
    assert body["items"][1]["record_status"] == "present"
    assert body["view_context"] == endpoint.view.id
    endpoint.load_view.assert_called_once()


@pytest.mark.parametrize("field", ["id", "as_of", "sessions", "evidence"])
def test_invalid_calendar_seal_blocks_both_records_and_never_uses_older_success(
    endpoint, monkeypatch, field
):
    if field == "id":
        endpoint.stored.id = "f" * 64
    elif field == "as_of":
        endpoint.stored.as_of = NOW + timedelta(days=1)
    elif field == "sessions":
        endpoint.stored.sessions.pop(0)
    else:
        endpoint.stored.evidence["verified"] = "true"
    checker = Mock()
    monkeypatch.setattr(input_contract, "validate_snapshot_seal", checker)
    body = read(endpoint).json()
    assert [item["record_status"] for item in body["items"][:2]] == ["invalid", "invalid"]
    assert all(item["evidence_id"] is None for item in body["items"][:2])
    checker.assert_not_called()
    endpoint.load_view.assert_called_once()


def test_calendar_validation_cutoff_is_snapshot_not_current_time(endpoint, monkeypatch):
    checker = Mock(wraps=input_contract.validate_calendar_seal)
    monkeypatch.setattr(input_contract, "validate_calendar_seal", checker)
    read(endpoint)
    assert checker.call_args.kwargs["evidence_cutoff"] == endpoint.snapshot.cutoff


@pytest.mark.parametrize("naive", [False, True])
def test_future_or_naive_snapshot_cutoff_invalidates_both_items_before_calendar_projection(
    endpoint, naive
):
    endpoint.snapshot.cutoff = NOW.replace(tzinfo=None) if naive else NOW + timedelta(days=1)
    body = read(endpoint).json()
    assert [item["record_status"] for item in body["items"][:2]] == ["invalid", "invalid"]
    assert all(item["as_of"] is item["received_at"] is None for item in body["items"][:2])


def test_even_validated_calendar_cannot_project_a_future_as_of(endpoint, monkeypatch):
    future = endpoint.calendar.model_copy(update={"as_of": NOW + timedelta(seconds=1)})
    monkeypatch.setattr(input_contract, "validate_calendar_seal", Mock(return_value=future))
    body = read(endpoint).json()
    assert [item["record_status"] for item in body["items"][:2]] == ["invalid", "invalid"]
    assert all(item["as_of"] is None for item in body["items"][:2])


def test_missing_calendar_is_missing_while_dependent_market_is_invalid(endpoint):
    endpoint.stored = None
    body = read(endpoint).json()
    assert body["items"][0]["record_status"] == "invalid"
    assert body["items"][1] == inventory.empty_item("calendar")


@pytest.mark.parametrize("status", ["unverified", "fixture"])
def test_registered_unverified_or_fixture_identity_cannot_show_verified_real_inventory(
    endpoint, status
):
    endpoint.identity.verification_status = status
    body = read(endpoint).json()
    assert [item["record_status"] for item in body["items"][:2]] == ["invalid", "invalid"]


def test_mismatched_registered_identity_is_invalid_not_leaked(endpoint):
    endpoint.identity.currency = "USD"
    body = read(endpoint).json()
    assert [item["record_status"] for item in body["items"][:2]] == ["invalid", "invalid"]
    assert body["currency"] == "CNY"


def test_fixture_snapshot_cannot_be_present_for_real_identity(endpoint):
    endpoint.snapshot.data_mode = "fixture"
    body = read(endpoint).json()
    assert [item["record_status"] for item in body["items"][:2]] == ["invalid", "invalid"]


@pytest.mark.parametrize(
    "reason", ["BAR_HASH_MISMATCH", "SNAPSHOT_MEMBERSHIP_MISMATCH", "FUTURE_INPUT"]
)
def test_bad_latest_seal_is_invalid_without_exposing_rejection_or_falling_back(
    endpoint, monkeypatch, reason
):
    monkeypatch.setattr(
        input_contract,
        "validate_snapshot_seal",
        Mock(side_effect=input_contract.InputRejected(reason)),
    )
    body = read(endpoint).json()
    assert body["items"][0] == inventory.empty_item("market", invalid=True)
    assert body["items"][1]["record_status"] == "present"
    endpoint.load_view.assert_called_once()


def test_stale_market_and_calendar_are_present_historical_inventory_not_current_readiness(
    endpoint, monkeypatch
):
    projection_receipts(endpoint, monkeypatch)
    monkeypatch.setattr(inventory, "utc_now", lambda: NOW + timedelta(days=3))
    body = read(endpoint).json()
    assert [item["record_status"] for item in body["items"][:2]] == ["present", "present"]
    assert "LATEST_MARKET_DATA_STALE" in body["items"][0]["blockers"]
    assert "CALENDAR_REFRESH_REQUIRED" in body["items"][1]["blockers"]
    assert not body["simulation_enabled"] and not body["formal_data_ready"]


def test_expired_calendar_coverage_is_an_explicit_blocker(endpoint, monkeypatch):
    projection_receipts(endpoint, monkeypatch)
    monkeypatch.setattr(inventory, "utc_now", lambda: datetime(2027, 1, 1, tzinfo=UTC))
    assert "CALENDAR_COVERAGE_ENDED" in read(endpoint).json()["items"][1]["blockers"]


@pytest.mark.parametrize("minute,stale", [(0, False), (29, False), (30, True)])
def test_daily_source_maturity_is_1730_not_exchange_close(endpoint, monkeypatch, minute, stale):
    projection_receipts(endpoint, monkeypatch)
    # 09:xx UTC is 17:xx Shanghai on the next trading day after the stored bar.
    monkeypatch.setattr(inventory, "utc_now", lambda: datetime(2026, 10, 12, 9, minute, tzinfo=UTC))
    market = read(endpoint).json()["items"][0]
    assert ("LATEST_MARKET_DATA_STALE" in market["blockers"]) is stale


def test_source_coverage_expiry_is_diagnostic_not_missing_history(endpoint, monkeypatch):
    receipts, _ = projection_receipts(endpoint, monkeypatch)
    receipts[0].source_evidence["covered_end"] = "2026-10-10"
    body = read(endpoint).json()
    market = body["items"][0]
    assert market["record_status"] == "present" and market["record_count"] == 2
    assert "SOURCE_COVERAGE_ENDED" in market["blockers"]
    assert body["formal_data_ready"] is body["simulation_enabled"] is False


@pytest.mark.parametrize("mixed", [False, True])
def test_publication_time_only_exists_when_all_receipts_agree_on_known_time(
    endpoint, monkeypatch, mixed
):
    receipts, _ = projection_receipts(endpoint, monkeypatch)
    published = datetime(2026, 10, 10, 8, tzinfo=UTC)
    receipts[0].source_published_at = published
    receipts[1].source_published_at = None if mixed else published
    market = read(endpoint).json()["items"][0]
    assert market["source_published_at"] == (None if mixed else published.isoformat())


@pytest.mark.parametrize(
    "query",
    [
        "",
        "?instrument_id=",
        "?instrument_id=%20",
        "?instrument_id=" + "a" * 65,
        "?instrument_id=XSHG:510300&instrument_id=XSHG:510300",
        "?instrument_id=XSHG:510300&checked_at=2000-01-01",
        "?instrument_id=XSHG:510300&approved=true",
        "?instrument_id=XSHG:510300&scope=TEST",
        "?instrument_id=XSHG:510300&context=old",
    ],
)
def test_query_rejects_duplicates_clock_scope_approvals_and_context(endpoint, query):
    assert_error(endpoint.client.get(PATH + query), 422, "SOURCE_INVENTORY_QUERY_INVALID")
    endpoint.health.assert_not_called()
    assert not endpoint.statements


def test_query_normalizes_identity_without_accepting_unknown_symbol(endpoint):
    endpoint.view = None
    assert read(endpoint, instrument_id=" xshg:510300 ").status_code == 200
    assert_error(read(endpoint, instrument_id="510300"), 404, "INSTRUMENT_NOT_FOUND")


def test_test_identity_is_403_even_when_not_in_catalog(endpoint):
    assert_error(read(endpoint, instrument_id="TEST:INVENTORY"), 403, "FIXTURE_NOT_ALLOWED")
    endpoint.health.assert_not_called()
    assert not endpoint.statements


def test_direct_service_rejects_fixture_catalog_before_storage(endpoint):
    endpoint.configured.verification_status = "fixture"
    with pytest.raises(inventory.InventoryUnavailable, match="FIXTURE_NOT_ALLOWED") as caught:
        inventory.get_inventory(endpoint.configured, endpoint.app.state.engine)
    assert caught.value.status == 403
    endpoint.health.assert_not_called()


@pytest.mark.parametrize("method", ["post", "put", "patch", "delete"])
def test_no_source_payload_upload_or_mutation_route(endpoint, method):
    assert endpoint.client.request(method, PATH, json={"approved": True}).status_code == 405
    assert not endpoint.statements


@pytest.mark.parametrize("status", ["not_configured", "unreachable", "schema_pending"])
def test_unhealthy_storage_is_503_not_an_empty_inventory(endpoint, status):
    endpoint.health.return_value = DependencyHealth(status=status)
    assert_error(read(endpoint), 503, "SOURCE_INVENTORY_STORAGE_UNAVAILABLE")
    assert not endpoint.statements


def test_unconfigured_database_is_503_without_connection_attempt(endpoint):
    endpoint.app.state.engine = None
    assert_error(read(endpoint), 503, "SOURCE_INVENTORY_STORAGE_UNAVAILABLE")
    endpoint.health.assert_not_called()


@pytest.mark.parametrize("where", ["health", "read"])
def test_driver_failures_are_sanitized(endpoint, where):
    failure = OperationalError("SELECT secret-password", {}, Exception("secret-password"))
    if where == "health":
        endpoint.health.side_effect = failure
    else:
        endpoint.load_view.side_effect = failure
    assert_error(read(endpoint), 503, "SOURCE_INVENTORY_STORAGE_UNAVAILABLE")


def test_unexpected_failure_does_not_leak_private_payload(endpoint):
    endpoint.load_view.side_effect = RuntimeError("secret-password provider raw response")
    assert_error(read(endpoint), 503, "SOURCE_INVENTORY_UNAVAILABLE")


def test_response_only_projects_whitelisted_metadata_not_raw_samples_or_approvals(
    endpoint, monkeypatch
):
    projection_receipts(endpoint, monkeypatch)
    endpoint.snapshot.quality["raw"] = {"secret-password": True}
    response = read(endpoint)
    assert response.status_code == 200
    for item in response.json()["items"]:
        assert set(item) == ITEM_KEYS
    for private in (
        "secret-password",
        '"raw"',
        '"open"',
        '"volume"',
        '"evidence_hash"',
        '"approvals"',
    ):
        assert private not in response.text
