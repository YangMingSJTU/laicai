"""Pure cursor, projection, and fixed-watermark browsing boundaries."""

from contextlib import nullcontext
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from test_decision_receipt_contract import valid_receipt
from test_registered_execution_replay import registered_submission

from laicai.execution import accounts, kernel, replay
from laicai.execution import decision_history as history


def context():
    return {
        "v": 1,
        "database": "a" * 64,
        "account_id": "TEST:history",
        "scope": "fixture",
        "limit": 2,
        "binding_hash": "b" * 64,
        "account_revision": 0,
        "last_fact_id": None,
        "state_hash": "c" * 64,
        "receipt_sequence": 5,
        "members_hash": "d" * 64,
        "members_count": 4,
        "as_of": "2026-10-11T00:00:00.000000+00:00",
    }


def position():
    return (
        "2026-10-10T00:00:00.000000+00:00",
        "2026-10-10T00:00:01.000000+00:00",
        "no_trade",
        "e" * 64,
    )


def test_cursor_round_trip_is_canonical_and_bounded():
    token = history._cursor(context(), position())
    assert len(token) < 2048
    assert history.decode_cursor(token) == (context(), position())
    assert "raw_bars" not in str(history._decode(token))


@pytest.mark.parametrize("token", ["", "=", "e30", "e30=", "null", "x" * 2049, None, 1])
def test_malformed_cursors_are_rejected(token):
    with pytest.raises(accounts.AccountConflict, match="INVALID_DECISION_CURSOR") as error:
        history.decode_cursor(token)
    assert error.value.status == 422


@pytest.mark.parametrize(
    "field,value",
    [
        ("v", True),
        ("v", 2),
        ("scope", "unknown"),
        ("limit", 0),
        ("limit", 21),
        ("receipt_sequence", True),
        ("account_revision", -1),
        ("last_fact_id", "f" * 64),
        ("members_hash", "no"),
        ("as_of", "2026-10-11T00:00:00"),
        ("extra", 1),
    ],
)
def test_even_rechecksummed_cursor_cannot_supply_invalid_context_types(field, value):
    changed = context()
    changed[field] = value
    with pytest.raises(accounts.AccountConflict, match="INVALID_DECISION_CURSOR"):
        history.decode_cursor(history._cursor(changed, position()))


def test_changed_cursor_checksum_and_unknown_position_kind_are_rejected():
    body = history._decode(history._cursor(context(), position()))
    body["before"][3] = "f" * 64
    with pytest.raises(accounts.AccountConflict):
        history.decode_cursor(history._encode(body))
    before = list(position())
    before[2] = "missed"
    with pytest.raises(accounts.AccountConflict):
        history.decode_cursor(history._cursor(context(), before))


def test_submitted_projection_does_not_duplicate_a_trade_as_no_trade_or_publish_raw_proofs():
    item = registered_submission()
    fact = SimpleNamespace(
        id="f" * 64, payload=item.payload, processed_at=item.env.submitted, sequence=3
    )
    result = history.project_submit(fact)
    assert result["id"] == fact.id and result["kind"] == "submitted"
    assert (
        result["reason_code"] is None and result["order_id"] == item.payload["request"]["order_id"]
    )
    assert result["window_id"] == item.payload["provenance"]["decision_window_id"]
    registered = result["source"]["registered_observation"]
    assert registered["id"] == item.env.fact.id and len(registered) == 10
    assert set(result["source"]) == {
        "snapshot_id",
        "calendar_id",
        "observation_id",
        "source_observed_at",
        "decision_generated_at",
        "input_cutoff",
        "target_weight",
        "registered_observation",
    }
    assert not {"input_refs", "planning", "publication", "readiness_proof"} & set(registered)


def test_no_trade_projection_preserves_reason_and_consumption_time_without_a_fake_order():
    item = valid_receipt()
    receipt = SimpleNamespace(
        id=replay.digest(item.payload),
        payload=item.payload,
        decision_close=item.env.close,
        consumed_at=item.env.submitted,
        window_id=item.payload["window"]["id"],
        account_revision=2,
        reason_code=item.payload["plan"]["reason_code"],
    )
    result = history.project_no_trade(receipt)
    assert result["kind"] == "no_trade" and result["order_id"] is None
    assert result["reason_code"] == "TARGET_ALREADY_MET" and result["account_revision"] == 2
    assert result["processed_at"] == replay.encode(item.env.submitted)


@pytest.fixture
def listing(monkeypatch):
    """Exercise pagination separately; source/financial validation has dedicated suites."""
    at = datetime(2026, 10, 11, tzinfo=UTC)
    initial = kernel.Account("TEST:history", "CNY", Decimal("100"), at - timedelta(days=10))
    row = SimpleNamespace(
        id=initial.account_id,
        currency="CNY",
        initial_cash=initial.initial_cash,
        created_at=initial.created_at,
        data_mode="fixture",
        instrument_id="TEST:HISTORY",
        binding={"initial_state": "running"},
        binding_hash="b" * 64,
    )
    records = [
        SimpleNamespace(
            sequence=index,
            account_revision=0,
            id=f"{index:064x}",
            close=at - timedelta(days=5 - index),
        )
        for index in range(1, 5)
    ]
    calls = []
    schedule = {"id": "e" * 64, "status": "waiting"}

    class Session:
        no_autoflush = nullcontext()

        def get(self, model, identifier):
            assert identifier == row.id
            return row

        def scalars(self, query):
            assert "decision_receipts.account_id" in str(query)
            return records

    monkeypatch.setattr(history, "_database", lambda _: "a" * 64)
    monkeypatch.setattr(history.account_views, "require_scope", lambda *_args: None)
    monkeypatch.setattr(history.account_views, "require_strategy", lambda *_args: None)
    monkeypatch.setattr(accounts, "_reconstruct", lambda *_args: (initial, [], False))
    monkeypatch.setattr(accounts, "_clock", lambda _: at)
    monkeypatch.setattr(
        history, "validate_stored", lambda _session, receipt, **_: calls.append(receipt.id)
    )
    monkeypatch.setattr(
        history,
        "project_no_trade",
        lambda receipt, **_subject: {
            "id": receipt.id,
            "kind": "no_trade",
            "decision_close": replay.encode(receipt.close),
            "processed_at": replay.encode(receipt.close + timedelta(seconds=1)),
        },
    )
    monkeypatch.setattr(history.decision_jobs, "summary", lambda *_args: deepcopy(schedule))
    return SimpleNamespace(
        session=Session(), row=row, records=records, calls=calls, schedule=schedule
    )


def page(listing, **changes):
    return history.load_page(listing.session, listing.row.id, scope="fixture", limit=2, **changes)


def test_two_watermarks_freeze_members_while_schedule_remains_current(listing):
    first = page(listing)
    assert [item["id"] for item in first["items"]] == [f"{n:064x}" for n in (4, 3)]
    listing.records.append(
        SimpleNamespace(
            sequence=5,
            account_revision=0,
            id=f"{5:064x}",
            close=listing.records[-1].close + timedelta(days=1),
        )
    )
    listing.schedule["status"] = "submitted"
    second = page(listing, cursor=first["next_cursor"])
    assert [item["id"] for item in second["items"]] == [f"{n:064x}" for n in (2, 1)]
    assert second["context"] == first["context"] and second["watermarks"] == first["watermarks"]
    assert second["next_cursor"] is None and second["current_schedule"]["status"] == "submitted"
    refreshed = page(listing)
    assert (
        refreshed["watermarks"]["receipt_sequence"] == 5
        and refreshed["context"] != first["context"]
    )


@pytest.mark.parametrize("change", ["deleted", "account", "binding", "position"])
def test_fixed_context_drift_requires_explicit_refresh(listing, change):
    first = page(listing)
    token = first["next_cursor"]
    if change == "deleted":
        listing.records.pop(0)
    elif change == "account":
        listing.row.id = "TEST:other"
    elif change == "binding":
        listing.row.binding_hash = "d" * 64
    else:
        value = history._decode(token)
        value["before"][3] = "f" * 64
        token = history._cursor(value["context"], value["before"])
    with pytest.raises(accounts.AccountConflict) as error:
        page(listing, cursor=token)
    assert error.value.code == (
        "INVALID_DECISION_CURSOR" if change == "position" else "DECISION_HISTORY_CONTEXT_MISMATCH"
    )
