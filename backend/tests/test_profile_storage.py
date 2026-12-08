"""Offline contract-shaped fixtures, not proof of actual official extraction."""

from copy import deepcopy
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from sqlalchemy.orm import Session

from laicai.market import profiles
from laicai.market.catalog import candidate_instrument
from laicai.market.models import Instrument
from laicai.market.profile_contract import SOURCE_QUALITY_REASON, FundProfileBatch, snapshot_id
from laicai.market.profile_models import FundProfileSnapshot

RECEIVED = datetime(2026, 10, 19, 8, tzinfo=UTC)


def batch():
    return FundProfileBatch.model_validate(
        {
            "report": {
                "title": "TEST contract fixture for 2026H1; not an actual downloaded report",
                "period_start": "2026-01-01",
                "period_end": "2026-06-30",
                "announced_on": "2026-08-29",
                "received_at": RECEIVED.isoformat(),
                "document_url": "https://www.sse.com.cn/disclosure/fund/announcement/c/new/2026-08-29/510300_20260829_UNIT.pdf",
                "document_sha256": "a" * 64,
                "evidence_pages": [1, 2, 5],
            },
            "full_name": "TEST fund profile",
            "manager": "TEST manager",
            "custodian": "TEST custodian",
            "benchmark": "TEST benchmark",
            "inception_date": "2012-05-04",
            "listing_date": "2012-05-28",
            "net_assets_cny": "94872183996.40",
            "total_units": "18914887690.00",
            "unit_nav_cny": "5.0157",
            "management_fee_annual_rate": "0.0015",
            "custody_fee_annual_rate": "0.0005",
        }
    )


def snapshot(supplied=None):
    supplied = supplied or batch()
    return FundProfileSnapshot(
        id=snapshot_id(supplied),
        instrument_id=supplied.instrument_id,
        received_at=supplied.report.received_at,
        period_start=supplied.report.period_start,
        period_end=supplied.report.period_end,
        payload=supplied.model_dump(mode="json"),
    )


def identity():
    return Instrument(**candidate_instrument().model_dump(mode="json"))


def read_session(row=None, registered=None):
    session = MagicMock(spec=Session)
    session.get_bind.return_value = SimpleNamespace(
        engine=SimpleNamespace(url=SimpleNamespace(database="laicai_test_profile"))
    )
    session.scalar.side_effect = ["laicai_test_profile", row]
    session.get.return_value = registered or identity()
    return session


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    monkeypatch.setattr(profiles, "utc_now", lambda: RECEIVED + timedelta(seconds=1))


def test_publish_is_idempotent_and_changes_only_profile_capability():
    row, registered = snapshot(), identity()
    before = deepcopy(registered.capabilities)
    session = MagicMock(spec=Session)
    session.scalar.side_effect = [registered, row.id, registered, None]
    session.get.return_value = row
    assert profiles.publish(session, batch()) == {"snapshot_id": row.id, "created": True}
    assert profiles.publish(session, batch()) == {"snapshot_id": row.id, "created": False}
    assert registered.capabilities["profile"] == {
        "status": "available",
        "reason_code": "FUND_REPORTED_PROFILE",
        "reason": SOURCE_QUALITY_REASON,
    }
    assert {k: v for k, v in registered.capabilities.items() if k != "profile"} == {
        k: v for k, v in before.items() if k != "profile"
    }
    assert registered.name == candidate_instrument().name
    assert registered.verification_status == "unverified"
    sql = str(session.scalar.call_args_list[0].args[0])
    assert "FOR UPDATE" in sql
    assert session.flush.call_count == 2
    session.commit.assert_not_called()
    session.begin.assert_not_called()


def test_explicit_disabled_display_is_not_reopened_by_publish():
    row, registered = snapshot(), identity()
    registered.capabilities["profile"] = {
        "status": "disabled",
        "reason_code": "WITHDRAWN",
        "reason": "Display withdrawn.",
    }
    before = deepcopy(registered.capabilities)
    session = MagicMock(spec=Session)
    session.scalar.side_effect = [registered, row.id]
    session.get.return_value = row
    profiles.publish(session, batch())
    assert registered.capabilities == before


@pytest.mark.parametrize(
    "field,value",
    [
        ("id", "XSHE:510300"),
        ("symbol", "510301"),
        ("venue", "TEST"),
        ("asset_type", "stock"),
        ("currency", "USD"),
        ("timezone", "UTC"),
        ("verification_status", "fixture"),
        ("name", " "),
        ("capabilities", None),
    ],
)
def test_bad_registered_identity_fails_before_snapshot_write(field, value):
    registered = identity()
    setattr(registered, field, value)
    session = MagicMock(spec=Session)
    session.scalar.return_value = registered
    with pytest.raises(profiles.ProfileRejected, match="PROFILE_IDENTITY_MISMATCH"):
        profiles.publish(session, batch())
    assert session.scalar.call_count == 1
    session.get.assert_not_called()
    session.flush.assert_not_called()


@pytest.mark.parametrize("change", ["foreign-instrument", "future-receipt", "bad-contract"])
def test_constructed_or_copied_batch_is_revalidated_before_any_database_access(change):
    supplied = batch()
    if change == "foreign-instrument":
        supplied = supplied.model_copy(update={"instrument_id": "TEST:PRIVATE"})
    elif change == "future-receipt":
        supplied = supplied.model_copy(
            update={
                "report": supplied.report.model_copy(
                    update={"received_at": RECEIVED + timedelta(days=1)}
                )
            }
        )
    else:
        supplied = supplied.model_copy(update={"contract": "unknown"})
    session = MagicMock(spec=Session)
    with pytest.raises(profiles.ProfileRejected, match="PROFILE_PAYLOAD_INVALID"):
        profiles.publish(session, supplied)
    session.scalar.assert_not_called()


def test_read_is_select_only_and_report_period_is_not_fetch_time_or_current_rate():
    row, registered = snapshot(), identity()
    registered.capabilities["research"] = {
        "status": "disabled",
        "reason_code": "QUOTE_ONLY",
        "reason": "Quotes only.",
    }
    session = read_session(row, registered)
    result = profiles.load_profile(session, registered.id)
    assert set(result) == {
        "instrument_id",
        "data_mode",
        "quality",
        "items",
        "summary",
        "next_cursor",
        "as_of",
    }
    assert result["items"] == [] and result["next_cursor"] is None
    assert result["as_of"] == "2026-06-30"
    assert result["summary"] == {"snapshot_id": row.id, **batch().model_dump(mode="json")}
    assert result["summary"]["net_assets_cny"] == "94872183996.40"
    assert result["summary"]["management_fee_annual_rate"] == "0.0015"
    assert result["summary"]["fee_effective_from"] is None
    assert result["quality"] == profiles.QUALITY
    assert session.no_autoflush.__enter__.call_count == 1
    assert all(str(call.args[0]).startswith("SELECT") for call in session.scalar.call_args_list)
    assert all("FOR UPDATE" not in str(call.args[0]) for call in session.scalar.call_args_list)
    session.flush.assert_not_called()
    session.execute.assert_not_called()
    session.commit.assert_not_called()


def test_disabled_profile_fences_read_before_latest_snapshot_select():
    registered = identity()
    registered.capabilities["profile"] = {
        "status": "disabled",
        "reason_code": "WITHDRAWN",
        "reason": "Display withdrawn.",
    }
    session = read_session(snapshot(), registered)
    with pytest.raises(profiles.ProfileRejected, match="PROFILE_DISABLED"):
        profiles.load_profile(session, registered.id)
    assert session.scalar.call_count == 1  # actual database only


def test_database_identity_mismatch_fails_before_subject_read():
    session = read_session()
    session.scalar.side_effect = ["other_database"]
    with pytest.raises(profiles.ProfileRejected, match="DATABASE_IDENTITY_MISMATCH"):
        profiles.load_profile(session, "XSHG:510300")
    session.get.assert_not_called()


def test_empty_storage_is_none_not_zero_and_unknown_instrument_is_not_read():
    session = read_session()
    assert profiles.load_profile(session, "XSHG:510300") is None
    session.reset_mock()
    with pytest.raises(profiles.ProfileRejected, match="PROFILE_IDENTITY_MISMATCH"):
        profiles.load_profile(session, "TEST:UNKNOWN")
    session.get.assert_not_called()
    session.scalar.assert_not_called()


@pytest.mark.parametrize(
    "field,value",
    [
        ("id", "f" * 64),
        ("instrument_id", "XSHE:510300"),
        ("received_at", RECEIVED - timedelta(seconds=1)),
        ("period_start", date(2026, 2, 1)),
        ("period_end", date(2026, 5, 31)),
    ],
)
def test_bad_latest_snapshot_columns_cannot_fall_back_to_an_older_good_one(field, value):
    row = snapshot()
    setattr(row, field, value)
    session = read_session(row)
    with pytest.raises(profiles.ProfileRejected, match="PROFILE_SNAPSHOT_MISMATCH"):
        profiles.load_profile(session, "XSHG:510300")
    assert session.scalar.call_count == 2


@pytest.mark.parametrize("change", ["hash-content", "bad-contract", "bad-value", "extra"])
def test_bad_latest_payload_never_becomes_partial_success_or_old_fallback(change):
    row = snapshot()
    row.payload = deepcopy(row.payload)
    if change == "hash-content":
        row.payload["manager"] = "different manager"
    elif change == "bad-contract":
        row.payload["contract"] = "unknown"
    elif change == "bad-value":
        row.payload["net_assets_cny"] = "-1"
    else:
        row.payload["financial_permission"] = True
    session = read_session(row)
    with pytest.raises(profiles.ProfileRejected):
        profiles.load_profile(session, "XSHG:510300")
    assert session.scalar.call_count == 2


def test_storage_verification_failure_never_flushes_or_updates_capability():
    registered = identity()
    before = deepcopy(registered.capabilities)
    row = snapshot()
    row.id = "f" * 64
    session = MagicMock(spec=Session)
    session.scalar.side_effect = [registered, row.id]
    session.get.return_value = row
    with pytest.raises(profiles.ProfileRejected, match="PROFILE_SNAPSHOT_MISMATCH"):
        profiles.publish(session, batch())
    assert registered.capabilities == before
    session.flush.assert_not_called()
