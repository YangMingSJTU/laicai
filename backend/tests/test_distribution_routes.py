"""Display-only API contracts with memory-only sessions and no source access."""

from unittest.mock import patch

import pytest
from distribution_storage_fixtures import snapshot
from sqlalchemy.exc import OperationalError
from test_market_identity_wiring import client, ready_database, registered  # noqa: F401

from laicai.market import distributions
from laicai.market.distribution_models import FundDistributionSnapshot
from laicai.market.models import Instrument

__all__ = ["client"]
PATH = "/api/v1/instruments/XSHG:510300/distributions"


def test_unconfigured_distributions_remains_explicit_unavailable(client):
    response = client.get(PATH)
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    assert response.json()["data_mode"] == "unavailable"
    assert response.json()["items"] == []
    assert response.json()["summary"] is None
    assert response.json()["as_of"] is None
    assert response.json()["quality"]["reason_code"] == "DISTRIBUTIONS_NOT_CONNECTED"
    assert "行情" not in response.json()["quality"]["reason"]


def test_unconfigured_cursor_does_not_infer_a_snapshot(client):
    response = client.get(PATH, params={"cursor": "unknown"})
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "CURSOR_NOT_AVAILABLE"


def test_database_empty_distributions_is_read_only_and_does_not_claim_zero(client):
    with ready_database(client, registered()) as session:
        session.scalar.return_value = None
        response = client.get(PATH)
    assert response.status_code == 200
    assert response.json()["data_mode"] == "unavailable"
    assert response.json()["summary"] is None
    assert response.json()["quality"]["reason_code"] == "DISTRIBUTIONS_NOT_CONNECTED"
    assert [str(call.args[0]) for call in session.execute.call_args_list] == [
        "SET TRANSACTION READ ONLY"
    ]
    session.flush.assert_not_called()
    session.commit.assert_not_called()


def test_api_paginates_same_snapshot_without_any_quote_or_financial_reads(client):
    identity, row = registered(), snapshot()
    with ready_database(client, identity) as session:

        def get(model, key):
            assert model in (Instrument, FundDistributionSnapshot)
            return identity if model is Instrument else row

        session.get.side_effect = get
        session.scalar.return_value = row
        first = client.get(PATH)
        second = client.get(PATH, params={"cursor": first.json()["next_cursor"]})
    assert first.status_code == second.status_code == 200
    assert first.json()["snapshot_id"] == second.json()["snapshot_id"] == row.id
    assert len(first.json()["items"]) == 20
    assert len(second.json()["items"]) == 5
    assert first.json()["summary"]["history_complete"] is False
    assert first.json()["summary"]["distribution_yield_ttm"] is None
    assert second.json()["next_cursor"] is None
    assert session.scalar.call_count == 1
    session.commit.assert_not_called()
    session.flush.assert_not_called()


@pytest.mark.parametrize("limit", ["0", "21", "-1", "true", "1.1"])
def test_api_limit_bounds_remain_strict(client, limit):
    assert client.get(PATH, params={"limit": limit}).status_code == 422


def test_api_oversize_cursor_is_rejected_before_database_access(client):
    with patch("laicai.market.routes.history_engine") as engine:
        response = client.get(PATH, params={"cursor": "a" * 1001})
    assert response.status_code == 422
    engine.assert_not_called()


@pytest.mark.parametrize(
    "code,status",
    [
        ("DISTRIBUTIONS_DISABLED", 403),
        ("DISTRIBUTION_CURSOR_INVALID", 400),
        ("DISTRIBUTION_CURSOR_NOT_FOUND", 400),
        ("DISTRIBUTION_SNAPSHOT_MISMATCH", 503),
        ("DISTRIBUTION_PAYLOAD_INVALID", 503),
        ("DISTRIBUTION_IDENTITY_MISMATCH", 503),
    ],
)
def test_api_invalid_source_or_cursor_fails_closed(client, code, status):
    with (
        ready_database(client, registered()),
        patch(
            "laicai.market.routes.distribution_page",
            side_effect=distributions.DistributionRejected(code),
        ),
    ):
        response = client.get(PATH)
    assert response.status_code == status
    assert response.json()["detail"]["code"] == code
    assert "items" not in response.json()


def test_storage_errors_do_not_leak_connection_secrets(client):
    with ready_database(client, registered()) as session:
        session.scalar.side_effect = OperationalError(
            "query", {}, Exception("postgresql://TOP_SECRET@host")
        )
        response = client.get(PATH)
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "DATABASE_UNAVAILABLE"
    assert "TOP_SECRET" not in response.text


@pytest.mark.parametrize("instrument_id", ["XSHE:510300", "510300", "TEST:UNKNOWN"])
def test_distributions_unknown_identity_rejected_before_database_access(client, instrument_id):
    with patch("laicai.market.routes.history_engine") as engine:
        response = client.get(f"/api/v1/instruments/{instrument_id}/distributions")
    assert response.status_code == 404
    engine.assert_not_called()


def test_distributions_route_has_no_write_refresh_endpoint(client):
    assert client.post(PATH).status_code == 405
