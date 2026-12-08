"""Pure persistence/pagination guards; no source, process or database is opened."""

import base64
import json
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock

import pytest
from distribution_storage_fixtures import RECEIVED, batch, snapshot
from sqlalchemy.orm import Session

from laicai.execution import corporate_sources
from laicai.market import distributions
from laicai.market.catalog import candidate_instrument
from laicai.market.distribution_models import FundDistributionSnapshot
from laicai.market.models import Instrument


def identity():
    return Instrument(**candidate_instrument().model_dump(mode="json"))


def page_session(row=None):
    session = MagicMock(spec=Session)
    session.get.side_effect = lambda model, key: identity() if model is Instrument else row
    session.scalar.return_value = row
    return session


def cursor_body(value):
    return json.loads(base64.urlsafe_b64decode(value + "=" * (-len(value) % 4)))


def encoded(value):
    return base64.urlsafe_b64encode(json.dumps(value).encode()).decode().rstrip("=")


def test_publish_is_atomic_idempotent_and_changes_only_display_capability():
    supplied, row, registered = batch(), snapshot(), identity()
    before = deepcopy(registered.capabilities)
    financial = (
        dict(corporate_sources.PROVIDERS),
        corporate_sources.TRUSTED_REGISTRY,
        corporate_sources.FINALIZATION_APPROVALS,
    )
    session = MagicMock(spec=Session)
    session.scalar.side_effect = [registered, row.id, registered, None]
    session.get.return_value = row
    first = distributions.publish(session, supplied)
    second = distributions.publish(session, supplied)
    assert first == {"snapshot_id": row.id, "created": True}
    assert second == {"snapshot_id": row.id, "created": False}
    assert registered.verification_status == "unverified"
    assert registered.name == candidate_instrument().name
    assert registered.capabilities["distributions"]["status"] == "available"
    assert registered.capabilities["distributions"]["reason_code"] == "DISCLOSURE_RECORDS_ONLY"
    assert {k: v for k, v in registered.capabilities.items() if k != "distributions"} == {
        k: v for k, v in before.items() if k != "distributions"
    }
    assert financial == (
        dict(corporate_sources.PROVIDERS),
        corporate_sources.TRUSTED_REGISTRY,
        corporate_sources.FINALIZATION_APPROVALS,
    )
    session.commit.assert_not_called()
    session.begin.assert_not_called()
    session.flush.assert_called()


def test_explicit_disabled_distributions_is_not_reenabled_by_ingestion():
    registered, row = identity(), snapshot()
    registered.capabilities["distributions"] = {
        "status": "disabled",
        "reason_code": "WITHDRAWN",
        "reason": "Display disabled.",
    }
    before = deepcopy(registered.capabilities)
    session = MagicMock(spec=Session)
    session.scalar.side_effect = [registered, row.id]
    session.get.return_value = row
    distributions.publish(session, batch())
    assert registered.capabilities == before


@pytest.mark.parametrize("continuation", [False, True])
def test_explicit_disabled_distributions_fences_first_page_and_existing_cursor(continuation):
    registered, row = identity(), snapshot()
    registered.capabilities["distributions"] = {
        "status": "disabled",
        "reason_code": "WITHDRAWN",
        "reason": "Display disabled.",
    }
    session = page_session(row)
    session.get.side_effect = lambda model, key: registered if model is Instrument else row
    cursor = distributions.encode_cursor(registered.id, row.id, 20) if continuation else None
    with pytest.raises(distributions.DistributionRejected, match="DISTRIBUTIONS_DISABLED"):
        distributions.load_page(session, registered.id, cursor=cursor)
    session.scalar.assert_not_called()
    assert session.get.call_count == 1


@pytest.mark.parametrize(
    "name,value",
    [
        ("id", "XSHE:510300"),
        ("symbol", "510301"),
        ("venue", "XSHE"),
        ("currency", "USD"),
        ("timezone", "UTC"),
        ("asset_type", "stock"),
        ("verification_status", "invented"),
        ("name", " "),
        ("capabilities", None),
    ],
)
def test_publish_rejects_identity_before_snapshot_insert(name, value):
    registered = identity()
    setattr(registered, name, value)
    session = MagicMock(spec=Session)
    session.scalar.return_value = registered
    with pytest.raises(distributions.DistributionRejected, match="DISTRIBUTION_IDENTITY_MISMATCH"):
        distributions.publish(session, batch())
    assert session.scalar.call_count == 1
    session.get.assert_not_called()
    session.flush.assert_not_called()


def test_publish_missing_identity_does_not_invent_one():
    session = MagicMock(spec=Session)
    session.scalar.return_value = None
    with pytest.raises(distributions.DistributionRejected, match="DISTRIBUTION_IDENTITY_MISMATCH"):
        distributions.publish(session, batch())
    assert session.scalar.call_count == 1


def test_publish_revalidates_frozen_constructed_instance_before_database_access():
    supplied = batch().model_copy(update={"announcement_count": -1})
    session = MagicMock(spec=Session)
    with pytest.raises(distributions.DistributionRejected, match="DISTRIBUTION_PAYLOAD_INVALID"):
        distributions.publish(session, supplied)
    session.scalar.assert_not_called()


def test_future_receipt_is_rejected_before_database_access(monkeypatch):
    supplied = batch()
    monkeypatch.setattr(distributions, "utc_now", lambda: RECEIVED - timedelta(seconds=1))
    session = MagicMock(spec=Session)
    with pytest.raises(distributions.DistributionRejected, match="DISTRIBUTION_PAYLOAD_INVALID"):
        distributions.publish(session, supplied)
    session.scalar.assert_not_called()


@pytest.mark.parametrize(
    "name,value",
    [
        ("id", "a" * 64),
        ("instrument_id", "XSHE:510300"),
        ("received_at", RECEIVED - timedelta(seconds=1)),
        ("coverage_start", datetime(2026, 1, 6, tzinfo=UTC).date()),
        ("coverage_end", datetime(2026, 9, 29, tzinfo=UTC).date()),
    ],
)
def test_read_rejects_snapshot_column_payload_mismatch(name, value):
    row = snapshot()
    setattr(row, name, value)
    session = page_session(row)
    with pytest.raises(distributions.DistributionRejected, match="DISTRIBUTION_SNAPSHOT_MISMATCH"):
        distributions.load_page(session, "XSHG:510300")
    session.flush.assert_not_called()


def test_read_rejects_invalid_payload_instead_of_displaying_partial_records():
    row = snapshot()
    row.payload = {**row.payload, "records": [{"id": "a" * 64}]}
    session = page_session(row)
    with pytest.raises(distributions.DistributionRejected, match="DISTRIBUTION_PAYLOAD_INVALID"):
        distributions.load_page(session, "XSHG:510300")


def test_fixed_snapshot_pagination_and_partial_summary_do_not_infer_yield():
    supplied, row = batch(), snapshot()
    session = page_session(row)
    first = distributions.load_page(session, supplied.instrument_id)
    assert [item["id"] for item in first["items"]] == [item.id for item in supplied.records[:20]]
    assert first["data_mode"] == "real"
    assert first["quality"]["status"] == "partial"
    assert first["summary"] == {
        "record_count": 25,
        "coverage_start": "2026-01-05",
        "coverage_end": "2026-09-30",
        "history_complete": False,
        "ttm_cash_per_unit": None,
        "distribution_yield_ttm": None,
    }
    second = distributions.load_page(session, supplied.instrument_id, cursor=first["next_cursor"])
    assert [item["id"] for item in second["items"]] == [item.id for item in supplied.records[20:]]
    assert first["snapshot_id"] == second["snapshot_id"] == row.id
    assert second["next_cursor"] is None
    assert session.scalar.call_count == 1  # Continuation never reads the latest snapshot.
    assert session.no_autoflush.__enter__.call_count == 2
    session.flush.assert_not_called()
    session.commit.assert_not_called()
    session.execute.assert_not_called()


@pytest.mark.parametrize("count", [0, 1, 20, 200])
def test_page_boundary_counts_are_exact(count):
    supplied = batch(count)
    row = snapshot(supplied)
    page = distributions.load_page(page_session(row), supplied.instrument_id)
    assert len(page["items"]) == min(count, 20)
    assert page["summary"]["record_count"] == count
    assert (page["next_cursor"] is not None) == (count > 20)


@pytest.mark.parametrize("limit", [0, -1, 21, True, 1.1, "20", None])
def test_invalid_limit_fails_before_database_reads(limit):
    session = MagicMock(spec=Session)
    with pytest.raises(distributions.DistributionRejected, match="DISTRIBUTION_LIMIT_INVALID"):
        distributions.load_page(session, "XSHG:510300", limit=limit)
    session.get.assert_not_called()
    session.scalar.assert_not_called()


@pytest.mark.parametrize("cursor", ["", "!", "a" * 1001, "e30", "W10", "bnVsbA", "5Lit5paH"])
def test_invalid_cursor_encoding_or_shape_is_rejected(cursor):
    with pytest.raises(distributions.DistributionRejected, match="DISTRIBUTION_CURSOR_INVALID"):
        distributions.decode_cursor(cursor, "XSHG:510300")


@pytest.mark.parametrize(
    "field,value",
    [
        ("v", True),
        ("v", 2),
        ("instrument_id", "XSHE:510300"),
        ("snapshot_id", "a"),
        ("offset", True),
        ("offset", 0),
        ("offset", -1),
        ("offset", 200),
        ("offset", "20"),
        ("checksum", "0" * 64),
        ("extra", "not allowed"),
    ],
)
def test_cursor_tampering_or_cross_identity_fails(field, value):
    cursor = distributions.encode_cursor("XSHG:510300", "a" * 64, 20)
    payload = cursor_body(cursor)
    payload[field] = value
    with pytest.raises(distributions.DistributionRejected, match="DISTRIBUTION_CURSOR_INVALID"):
        distributions.decode_cursor(encoded(payload), "XSHG:510300")


def test_valid_cursor_round_trip_uses_canonical_encoding():
    cursor = distributions.encode_cursor("XSHG:510300", "a" * 64, 20)
    assert distributions.decode_cursor(cursor, "XSHG:510300") == ("a" * 64, 20)
    with pytest.raises(distributions.DistributionRejected, match="DISTRIBUTION_CURSOR_INVALID"):
        distributions.decode_cursor(cursor + "=", "XSHG:510300")


def test_missing_cursor_snapshot_is_not_replaced_with_latest():
    session = page_session(None)
    cursor = distributions.encode_cursor("XSHG:510300", "a" * 64, 20)
    with pytest.raises(distributions.DistributionRejected, match="DISTRIBUTION_CURSOR_NOT_FOUND"):
        distributions.load_page(session, "XSHG:510300", cursor=cursor)
    session.scalar.assert_not_called()


def test_cursor_offset_outside_snapshot_is_rejected():
    row = snapshot(batch(20))
    cursor = distributions.encode_cursor("XSHG:510300", row.id, 20)
    with pytest.raises(distributions.DistributionRejected, match="DISTRIBUTION_CURSOR_INVALID"):
        distributions.load_page(page_session(row), "XSHG:510300", cursor=cursor)


def test_empty_storage_returns_none_not_zero_distributions():
    assert distributions.load_page(page_session(), "XSHG:510300") is None


def test_unknown_runtime_error_is_not_sanitized_into_a_valid_empty_page():
    session = page_session()
    session.scalar.side_effect = RuntimeError("unexpected storage failure")
    with pytest.raises(RuntimeError, match="unexpected storage failure"):
        distributions.load_page(session, "XSHG:510300")


def test_snapshot_model_is_separate_from_financial_action_evidence():
    assert FundDistributionSnapshot.__tablename__ == "fund_distribution_snapshots"
    assert set(FundDistributionSnapshot.__table__.columns.keys()) == {
        "id",
        "instrument_id",
        "received_at",
        "coverage_start",
        "coverage_end",
        "payload",
    }
    assert len(FundDistributionSnapshot.__table__.foreign_keys) == 1
