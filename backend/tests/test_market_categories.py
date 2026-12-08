"""Explicit browsing categories and sealed quote-only views never grant research."""

from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from test_market_identity_wiring import ready_database, registered
from test_snapshot_pipeline import make_batch
from test_snapshot_postgres import publish
from test_snapshot_postgres import workspace as workspace

from laicai.main import create_app
from laicai.market import catalog, categories, routes
from laicai.market.capabilities import research_disabled
from laicai.market.categories import CORE_CATEGORY_IDS, MarketCategory
from laicai.market.history import MarketView, encode_cursor, load_view
from laicai.market.models import DataSnapshot, Instrument, Observation
from laicai.market.schemas import Capability
from laicai.platform.config import Settings


@pytest.fixture
def client(monkeypatch):
    monkeypatch.delenv("LAICAI_DATABASE_URL", raising=False)
    monkeypatch.delenv("LAICAI_STATIC_DIR", raising=False)
    with TestClient(create_app(Settings()), base_url="http://127.0.0.1:8000") as result:
        yield result


def core_categories(*, a_shares=(), metals=(), hong_kong=()):
    return [
        MarketCategory("a-shares", "A 股", "内地品种", tuple(a_shares)),
        MarketCategory("hong-kong", "港股", "香港品种", tuple(hong_kong)),
        MarketCategory("us", "美股", "美国品种"),
        MarketCategory("metals", "贵金属", "贵金属主题", tuple(metals)),
    ]


def configure(monkeypatch, instruments, entries):
    monkeypatch.setattr(catalog, "configured_instruments", lambda: instruments)
    monkeypatch.setattr(routes, "configured_instruments", lambda: instruments)
    monkeypatch.setattr(categories, "configured_categories", lambda: entries)


def disable_research(identity):
    identity.capabilities = {
        **identity.capabilities,
        "research": {
            "status": "disabled",
            "reason_code": "RESEARCH_DISABLED",
            "reason": "仅行情验收",
        },
    }
    return identity


def test_default_categories_keep_all_core_sections_without_granting_data(client):
    response = client.get("/api/v1/market-categories")
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    items = response.json()["items"]
    assert [item["id"] for item in items] == list(CORE_CATEGORY_IDS)
    assert items[0]["instrument_ids"] == [catalog.CANDIDATE_ID, catalog.STOCK_CANDIDATE_ID]
    assert all(item["instrument_ids"] == [] for item in items[1:])
    assert all(set(item) == {"id", "label", "description", "instrument_ids"} for item in items)
    assert client.get("/api/v1/instruments?category_id=us").json()["items"] == []


def test_explicit_multi_membership_visibility_and_same_symbol_distinct_venues(client, monkeypatch):
    first = catalog.candidate_instrument()
    second = first.model_copy(update={"id": "XHKG:510300", "venue": "XHKG", "currency": "HKD"})
    entries = core_categories(a_shares=[first.id], metals=[first.id], hong_kong=[second.id])
    entries += [
        MarketCategory("test-quotes", "测试行情", "明确配置", (first.id,)),
        MarketCategory("test-hidden", "隐藏", "明确隐藏", (first.id,), False),
    ]
    configure(monkeypatch, [first, second], entries)
    payload = client.get("/api/v1/market-categories").json()
    assert [item["id"] for item in payload["items"]] == [*CORE_CATEGORY_IDS, "test-quotes"]
    for category in ("a-shares", "metals", "test-quotes"):
        assert client.get(f"/api/v1/instruments?category_id={category}").json()["items"] == [
            first.model_dump(mode="json")
        ]
    assert len(client.get("/api/v1/instruments?q=510300").json()["items"]) == 2
    assert client.get("/api/v1/instruments?category_id=hong-kong&q=510300").json()["items"] == [
        second.model_dump(mode="json")
    ]
    assert client.get("/api/v1/instruments?category_id=metals&venue=XHKG").json()["items"] == []


@pytest.mark.parametrize("category", ["unknown", "A-shares", "test-hidden", " metals "])
def test_unknown_or_hidden_category_is_not_an_empty_success(client, monkeypatch, category):
    configure(monkeypatch, [catalog.candidate_instrument()], core_categories())
    response = client.get("/api/v1/instruments", params={"category_id": category})
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "CATEGORY_NOT_FOUND"


@pytest.mark.parametrize("category", ["", "x" * 65])
def test_category_query_length_is_bounded(client, category):
    assert client.get("/api/v1/instruments", params={"category_id": category}).status_code == 422


@pytest.mark.parametrize(
    "mutation",
    [
        lambda items: [*items, items[0]],
        lambda items: items[1:],
        lambda items: [replace(items[0], visible=False), *items[1:]],
        lambda items: [replace(items[0], id="A-shares"), *items[1:]],
        lambda items: [replace(items[0], label=" "), *items[1:]],
        lambda items: [replace(items[0], description=""), *items[1:]],
        lambda items: [replace(items[0], visible=1), *items[1:]],
        lambda items: [replace(items[0], instrument_ids=[catalog.CANDIDATE_ID]), *items[1:]],
        lambda items: [replace(items[0], instrument_ids=(catalog.CANDIDATE_ID,) * 2), *items[1:]],
        lambda items: [replace(items[0], instrument_ids=("UNKNOWN:510300",)), *items[1:]],
        lambda items: [replace(items[0], instrument_ids=(None,)), *items[1:]],
        lambda items: [*items, MarketCategory("hidden", "隐藏", "无效成员", ("TEST:NO",), False)],
    ],
)
def test_invalid_registry_fails_closed_for_category_and_filtered_catalog(
    client, monkeypatch, mutation
):
    configure(monkeypatch, [catalog.candidate_instrument()], mutation(core_categories()))
    for path in ("/api/v1/market-categories", "/api/v1/instruments?category_id=metals"):
        response = client.get(path)
        assert response.status_code == 503
        assert response.json()["detail"]["code"] == "CATEGORY_CONFIGURATION_INVALID"
        assert "items" not in response.json()


@pytest.mark.parametrize(
    "updates",
    [
        {"id": "510300"},
        {"id": "xshg:510300", "venue": "xshg"},
        {"symbol": "wrong"},
        {"symbol": "A:B", "id": "XSHG:A:B"},
        {"venue": None},
    ],
)
def test_category_validation_rejects_noncanonical_catalog_but_unfiltered_stays_compatible(
    client, monkeypatch, updates
):
    identity = catalog.candidate_instrument().model_copy(update=updates)
    configure(monkeypatch, [identity], core_categories())
    assert client.get("/api/v1/instruments").status_code == 200
    assert client.get("/api/v1/market-categories").status_code == 503
    assert client.get("/api/v1/instruments?category_id=us").status_code == 503


def test_category_validation_rejects_duplicate_catalog_ids(client, monkeypatch):
    identity = catalog.candidate_instrument()
    configure(monkeypatch, [identity, identity], core_categories())
    assert client.get("/api/v1/market-categories").status_code == 503
    assert len(client.get("/api/v1/instruments").json()["items"]) == 2


@pytest.mark.parametrize(
    "value,expected",
    [
        ({}, False),
        ({"capabilities": None}, False),
        ({"capabilities": {}}, False),
        ({"capabilities": {"research": None}}, False),
        ({"capabilities": {"research": {"status": True}}}, False),
        ({"capabilities": {"research": {"status": "not_connected"}}}, False),
        ({"capabilities": {"research": {"status": "available"}}}, False),
        ({"capabilities": {"research": {"status": "DISABLED"}}}, False),
        ({"capabilities": {"research": {"status": "disabled"}}}, True),
        (SimpleNamespace(capabilities={"research": {"status": "disabled"}}), True),
        (
            SimpleNamespace(
                capabilities={
                    "research": Capability(status="disabled", reason_code="X", reason="X")
                }
            ),
            True,
        ),
    ],
)
def test_quote_only_helper_requires_explicit_disabled(value, expected):
    assert research_disabled(value) is expected


def published_view():
    snapshot = SimpleNamespace(
        id="a" * 64,
        instrument_id=catalog.CANDIDATE_ID,
        cutoff=datetime(2026, 8, 30, 8, tzinfo=UTC),
    )
    strategy = SimpleNamespace(id="b" * 64)
    return MarketView(f"v1:{snapshot.id}:{strategy.id}:3", snapshot, strategy, 3)


def test_quote_only_overview_projects_sealed_view_without_mutating_anchor(client):
    identity = disable_research(registered())
    original = published_view()
    with (
        ready_database(client, identity) as session,
        patch.object(routes, "load_view", return_value=original) as load,
        patch.object(
            routes, "overview_data", side_effect=lambda _, __, view: view.context()
        ) as render,
    ):
        response = client.get(f"/api/v1/instruments/{identity.id}/overview")
    assert response.status_code == 200
    projected = render.call_args.args[2]
    assert projected.snapshot is original.snapshot
    assert projected.watermark == original.watermark
    assert projected.strategy is None
    assert response.json()["id"] == f"v1:{original.snapshot.id}:none:3"
    assert response.json()["strategy_result_id"] is None
    assert response.json()["strategy_lagging"] is False
    assert response.json()["strategy_inputs_changed"] is False
    assert original.strategy is not None
    load.assert_called_once_with(session, identity.id)


@pytest.mark.parametrize("endpoint", ["bars", "observations"])
def test_quote_only_rejects_previously_research_bearing_context(client, endpoint):
    identity = disable_research(registered())
    original = published_view()
    with (
        ready_database(client, identity),
        patch.object(routes, "load_view", return_value=original),
        patch.object(routes, "bars_data") as bars,
        patch.object(routes, "observation_page") as page,
    ):
        response = client.get(
            f"/api/v1/instruments/{identity.id}/{endpoint}", params={"view_context": original.id}
        )
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "VIEW_CONTEXT_MISMATCH"
    bars.assert_not_called()
    page.assert_not_called()


@pytest.mark.parametrize("endpoint", ["bars", "observations"])
@pytest.mark.parametrize("identity", [None, "conflicting"])
def test_history_sections_require_registered_identity_even_for_empty_context(
    client, endpoint, identity
):
    if identity == "conflicting":
        identity = registered()
        identity.currency = "USD"
    with ready_database(client, identity), patch.object(routes, "load_view") as load:
        response = client.get(
            f"/api/v1/instruments/{catalog.CANDIDATE_ID}/{endpoint}",
            params={"view_context": catalog.empty_context_id(catalog.CANDIDATE_ID)},
        )
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "CATALOG_UNAVAILABLE"
    load.assert_not_called()


def test_quote_only_observations_validate_projected_context_before_empty_result(client):
    identity = disable_research(registered())
    original = published_view()
    context = f"v1:{original.snapshot.id}:none:3"
    with (
        ready_database(client, identity) as session,
        patch.object(routes, "load_view", return_value=original) as load,
        patch.object(routes, "observation_page") as page,
    ):
        response = client.get(
            f"/api/v1/instruments/{identity.id}/observations", params={"view_context": context}
        )
    assert response.status_code == 200
    assert response.json()["items"] == []
    assert response.json()["quality"]["reason_code"] == "RESEARCH_DISABLED"
    assert response.json()["data_mode"] == "unavailable"
    load.assert_called_once_with(session, identity.id, context)
    page.assert_not_called()


def test_quote_only_bars_remove_derived_research_without_changing_prices_or_shared_payload(client):
    identity = disable_research(registered())
    original = published_view()
    context = f"v1:{original.snapshot.id}:none:3"
    payload = {
        "items": [{"close": "130", "ma5": "128", "ma20": "120.5"}],
        "data_mode": "fixture",
        "provenance": {"source_id": "synthetic-unit-source"},
    }
    with (
        ready_database(client, identity),
        patch.object(routes, "load_view", return_value=original),
        patch.object(routes, "bars_data", return_value=payload) as render,
    ):
        response = client.get(
            f"/api/v1/instruments/{identity.id}/bars", params={"view_context": context}
        )
    assert response.status_code == 200
    assert response.json()["items"] == [{"close": "130", "ma5": None, "ma20": None}]
    assert response.json()["data_mode"] == "fixture"
    assert response.json()["provenance"] == payload["provenance"]
    assert payload["items"][0]["ma5"] == "128"
    assert render.call_args.args[1].strategy is None


def test_quote_only_does_not_hide_invalid_cursor_or_context(client):
    identity = disable_research(registered())
    original = published_view()
    context = f"v1:{original.snapshot.id}:none:3"
    with ready_database(client, identity), patch.object(routes, "load_view", return_value=original):
        path = f"/api/v1/instruments/{identity.id}/observations"
        stale = client.get(path, params={"cursor": encode_cursor(original.id, 2)})
        future = client.get(path, params={"cursor": encode_cursor(context, 4)})
        malformed = client.get(path, params={"cursor": "broken"})
        mismatch = client.get(
            path, params={"cursor": encode_cursor(context, 2), "view_context": original.id}
        )
    assert stale.status_code == mismatch.status_code == 409
    assert future.status_code == malformed.status_code == 400
    assert future.json()["detail"]["code"] == "INVALID_CURSOR"


def test_quote_only_without_database_returns_no_research_and_rejects_context(client, monkeypatch):
    candidate = catalog.candidate_instrument()
    data = candidate.model_dump(mode="json")
    data["capabilities"]["research"]["status"] = "disabled"
    candidate = type(candidate).model_validate(data)
    monkeypatch.setattr(catalog, "configured_instruments", lambda: [candidate])
    path = f"/api/v1/instruments/{candidate.id}/observations"
    response = client.get(path)
    assert response.json()["quality"]["reason_code"] == "RESEARCH_DISABLED"
    assert response.json()["items"] == []
    assert client.get(path, params={"view_context": published_view().id}).status_code == 409


@pytest.mark.integration
def test_postgres_quote_only_reads_exact_sealed_fixture_and_rejects_strategy_context(
    workspace, monkeypatch
):
    session, candidate, _, settings = workspace
    publish(session, make_batch(candidate.id))
    original = load_view(session, candidate.id)
    instrument = disable_research(session.get(Instrument, candidate.id))
    session.flush()
    configure(
        monkeypatch, [candidate], core_categories(a_shares=[candidate.id], metals=[candidate.id])
    )

    @contextmanager
    def bound_session(_):
        yield session

    monkeypatch.setattr(routes, "Session", bound_session)
    with TestClient(create_app(settings), base_url="http://127.0.0.1:8000") as client:
        category_items = client.get("/api/v1/market-categories").json()["items"]
        assert (
            category_items[0]["instrument_ids"]
            == category_items[3]["instrument_ids"]
            == [candidate.id]
        )
        first = client.get("/api/v1/instruments?category_id=a-shares")
        second = client.get("/api/v1/instruments?category_id=metals")
        assert first.status_code == second.status_code == 200
        assert first.json() == second.json()
        assert first.json()["catalog_source"] == "registered_catalog"
        assert first.json()["items"][0]["capabilities"]["research"]["status"] == "disabled"
        root = f"/api/v1/instruments/{instrument.id}"
        overview = client.get(f"{root}/overview")
        assert overview.status_code == 200
        data = overview.json()
        assert data["data_mode"] == "fixture"
        assert data["quote"]["close"] == "130"
        assert data["strategy"] is None
        assert data["strategy_lagging"] is False
        assert data["strategy_inputs_changed"] is False
        assert data["instrument"]["verification_status"] == "fixture"
        context = data["view_context"]
        assert context["id"] == f"v1:{original.snapshot.id}:none:{original.watermark}"
        assert context["strategy_result_id"] is None
        bars = client.get(f"{root}/bars", params={"view_context": context["id"]})
        assert bars.status_code == 200
        assert bars.json()["data_mode"] == "fixture"
        assert bars.json()["items"][-1]["close"] == data["quote"]["close"]
        assert all(item["ma5"] is None and item["ma20"] is None for item in bars.json()["items"])
        assert bars.json()["view_context"] == context
        observations = client.get(f"{root}/observations", params={"view_context": context["id"]})
        assert observations.status_code == 200
        assert observations.json()["items"] == []
        assert observations.json()["quality"]["reason_code"] == "RESEARCH_DISABLED"
        for endpoint in ("bars", "observations"):
            stale = client.get(f"{root}/{endpoint}", params={"view_context": original.id})
            assert stale.status_code == 409
    assert (
        session.scalar(
            select(func.count())
            .select_from(Observation)
            .where(Observation.instrument_id == candidate.id)
        )
        == 1
    )
    assert load_view(session, candidate.id).strategy.id == original.strategy.id


@pytest.mark.integration
def test_postgres_projected_context_remains_frozen_after_price_revision(workspace, monkeypatch):
    session, candidate, _, settings = workspace
    batch = make_batch(candidate.id)
    publish(session, batch)
    original = load_view(session, candidate.id)
    old_context = f"v1:{original.snapshot.id}:none:{original.watermark}"
    revised = batch.model_copy(
        update={
            "cutoff": batch.cutoff + timedelta(minutes=15),
            "bars": (
                *batch.bars[:-1],
                batch.bars[-1].model_copy(
                    update={
                        "close": Decimal("131"),
                        "raw_hash": "d" * 64,
                        "received_at": batch.cutoff + timedelta(minutes=15),
                    }
                ),
            ),
        }
    )
    publish(session, revised)
    disable_research(session.get(Instrument, candidate.id))
    session.flush()
    configure(monkeypatch, [candidate], core_categories(a_shares=[candidate.id]))

    @contextmanager
    def bound_session(_):
        yield session

    monkeypatch.setattr(routes, "Session", bound_session)
    with TestClient(create_app(settings), base_url="http://127.0.0.1:8000") as client:
        root = f"/api/v1/instruments/{candidate.id}"
        current = client.get(f"{root}/overview").json()
        old = client.get(f"{root}/bars", params={"view_context": old_context})
        assert old.status_code == 200
        assert current["quote"]["close"] == "131"
        assert old.json()["items"][-1]["close"] == "130"
        assert old.json()["view_context"]["id"] == old_context
        assert old.json()["view_context"]["strategy_result_id"] is None


@pytest.mark.integration
def test_postgres_quote_only_rejects_unpublished_or_cross_instrument_snapshot(
    workspace, monkeypatch
):
    session, candidate, _, settings = workspace
    publish(session, make_batch(candidate.id))
    original = load_view(session, candidate.id)
    # A raw snapshot row alone is not an approved/publication-sealed quote view.
    raw = {
        column.name: getattr(original.snapshot, column.name)
        for column in DataSnapshot.__table__.columns
    }
    raw["id"] = "f" * 64
    session.add(DataSnapshot(**raw))
    other_symbol = candidate.symbol[:20] + "_OTHER"
    other = candidate.model_copy(update={"id": f"TEST:{other_symbol}", "symbol": other_symbol})
    session.add(Instrument(**other.model_dump(mode="json")))
    session.flush()
    publish(session, make_batch(other.id))
    other_view = load_view(session, other.id)
    disable_research(session.get(Instrument, candidate.id))
    session.flush()
    configure(monkeypatch, [candidate], core_categories(a_shares=[candidate.id]))

    @contextmanager
    def bound_session(_):
        yield session

    monkeypatch.setattr(routes, "Session", bound_session)
    unknown_context = f"v1:{'f' * 64}:none:{original.watermark}"
    future_context = f"v1:{original.snapshot.id}:none:{original.watermark + 1000}"
    cross_context = f"v1:{other_view.snapshot.id}:none:{original.watermark}"
    assert session.get(DataSnapshot, "f" * 64) is not None
    with TestClient(create_app(settings), base_url="http://127.0.0.1:8000") as client:
        root = f"/api/v1/instruments/{candidate.id}"
        for context in (unknown_context, future_context, cross_context):
            for endpoint in ("bars", "observations"):
                response = client.get(f"{root}/{endpoint}", params={"view_context": context})
                assert response.status_code == 409
