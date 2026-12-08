"""Frozen registered decisions are enforced by financial replay, without a DB."""

from copy import deepcopy
from datetime import datetime, time, timedelta
from decimal import Decimal
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy.sql.selectable import Select
from test_registered_signal_contract import ReadSession, published_values, sealed

from laicai.execution import kernel, replay, signals
from laicai.market.models import Instrument


class PlanningSession(ReadSession):
    def get(self, model, key):
        if model is Instrument:
            assert self.autoflush_disabled
            return self.objects.get((model, key))
        return super().get(model, key)

    def scalars(self, statement):
        assert self.autoflush_disabled and isinstance(statement, Select)
        assert "FROM bar_revisions JOIN snapshot_bars" in str(statement)
        return [bar for _, bar in self.members]


def registered_submission(*, resumed=False, algorithm="dual-ma"):
    """Use real sealing, publication proof validation, and canonical planning."""
    env = published_values(algorithm=algorithm)
    session = PlanningSession(env.session.objects, env.bars)
    env.session = session
    identity = Instrument(
        id=env.snapshot.instrument_id,
        symbol="REGISTERED_REPLAY",
        venue="TEST",
        name="Synthetic registered replay",
        asset_type="etf",
        currency="CNY",
        timezone=env.calendar.timezone,
        verification_status="fixture",
        capabilities={},
    )
    session.objects[(Instrument, identity.id)] = identity
    account = kernel.Account(
        "TEST:registered-replay-account", "CNY", Decimal("100000"), env.created
    )
    if resumed:
        account = kernel.set_desired_state(
            account, "paused", env.created + timedelta(minutes=1), "synthetic-pause"
        )
        env.resumed = env.created + timedelta(minutes=2)
        account = kernel.set_desired_state(account, "running", env.resumed, "synthetic-resume")
    rules = kernel.Rules(
        currency="CNY",
        lot_size=Decimal("100"),
        tick_size=Decimal("0.01"),
        buy_fee_rate=Decimal("0.001"),
        sell_fee_rate=Decimal("0.001"),
        minimum_fee=Decimal("0"),
        buy_tax_rate=Decimal("0"),
        sell_tax_rate=Decimal("0"),
        slippage_bps=Decimal("0"),
        money_quantum=Decimal("0.01"),
        participation=Decimal("0.1"),
        cash_buffer=Decimal("0"),
    )
    sessions = tuple(
        kernel.Session(close - timedelta(hours=5, minutes=30), close)
        for close in (datetime.fromisoformat(item["close_at"]) for item in env.calendar.sessions)
    )
    calendar = kernel.Calendar(
        sessions,
        datetime.combine(env.calendar.covered_start, time.min, ZoneInfo(env.calendar.timezone)),
        datetime.combine(env.calendar.covered_end, time.max, ZoneInfo(env.calendar.timezone)),
        env.calendar.as_of,
    )
    # This is a complete independently sealed proof, not a success shortcut such
    # as monkeypatching the contract loader or passing only a registered ID.
    expected = sealed(env)
    with session.no_autoflush:
        payload = signals.build_registered_submission(
            session,
            account=account,
            release=env.release,
            registered_observation_id=env.fact.id,
            rules=rules,
            calendar=calendar,
            submitted_at=env.submitted,
        )
    assert payload["provenance"]["registered_observation"] == expected
    payload["provenance"]["decision_window_id"] = replay.digest({"synthetic-window": env.fact.id})
    return SimpleNamespace(env=env, account=account, payload=payload)


def apply(value, *, account=None, payload=None, at=None):
    return replay.apply_operation(
        value.account if account is None else account,
        "submit",
        value.payload if payload is None else payload,
        processed_at=value.env.submitted if at is None else at,
        event_id="synthetic-registered-submit",
    )


def receipt(value):
    return value.payload["provenance"]["registered_observation"]


def reseal(proof):
    proof["result_hash"] = replay.digest(
        {key: item for key, item in proof.items() if key != "result_hash"}
    )


@pytest.mark.parametrize("algorithm", ["dual-ma", "price-momentum"])
@pytest.mark.parametrize("resumed", [False, True])
def test_canonical_registered_payload_replays_same_balances_and_keeps_input_untouched(
    algorithm, resumed
):
    value = registered_submission(resumed=resumed, algorithm=algorithm)
    original_payload, original_account = deepcopy(value.payload), value.account
    first, second = apply(value), apply(value)
    assert first == second
    assert len(first.orders) == 1 and first.orders[0].status == "accepted"
    assert kernel.project(first).frozen == Decimal("90000")
    assert first.orders[0].request.submitted_at == value.env.submitted
    assert first.orders[0].request.decision_at == value.env.submitted
    assert value.payload == original_payload and value.account == original_account
    assert original_account.orders == ()


@pytest.mark.parametrize("mutation", ["missing", "null", "empty", "list", "text"])
def test_scheduled_replay_never_accepts_missing_or_invalid_receipt(mutation):
    value = registered_submission()
    provenance = value.payload["provenance"]
    if mutation == "missing":
        del provenance["registered_observation"]
    else:
        provenance["registered_observation"] = {
            "null": None,
            "empty": {},
            "list": [],
            "text": "untrusted success",
        }[mutation]
    with pytest.raises(replay.ReplayError, match="FROZEN_REGISTERED_SIGNAL_INVALID"):
        apply(value)
    assert value.account.orders == ()


@pytest.mark.parametrize("marker", ["window", "kind", "receipt"])
def test_manual_relabel_does_not_bypass_registered_replay_when_an_automatic_marker_remains(marker):
    value = registered_submission()
    provenance = value.payload["provenance"]
    if marker != "receipt":
        del provenance["registered_observation"]
    if marker != "window":
        del provenance["decision_window_id"]
    if marker != "kind":
        provenance["kind"] = "formal_fixture_submission"
    with pytest.raises(replay.ReplayError):
        apply(value)


@pytest.mark.parametrize("field", ["result_hash", "input_hash", "contract_hash", "id"])
def test_replay_checks_complete_receipt_hashes_not_only_registered_id(field):
    value = registered_submission()
    receipt(value)[field] = "f" * 64
    if field != "result_hash":
        reseal(receipt(value))
    with pytest.raises(replay.ReplayError, match="FROZEN_REGISTERED_SIGNAL_INVALID"):
        apply(value)


@pytest.mark.parametrize(
    "field,new_value",
    [
        ("config_hash", "f" * 64),
        ("strategy_code_hash", "f" * 64),
        ("direction", "neutral"),
        ("target_weight", "0.4"),
        ("cash_weight", "0.6"),
    ],
)
def test_trade_result_and_strategy_binding_must_match_registered_receipt(field, new_value):
    value = registered_submission()
    value.payload["provenance"][field] = new_value
    with pytest.raises(replay.ReplayError, match="registered result does not match"):
        apply(value)


@pytest.mark.parametrize(
    "field", ["release_id", "snapshot_id", "observation_id", "decision_close_at"]
)
def test_replay_binds_registered_receipt_to_exact_release_snapshot_market_source_and_close(field):
    value = registered_submission()
    value.payload["provenance"][field] = (
        replay.encode(value.env.close + timedelta(microseconds=1))
        if field == "decision_close_at"
        else "foreign-context"
    )
    with pytest.raises(replay.ReplayError, match="FROZEN_REGISTERED_SIGNAL_INVALID"):
        apply(value)


@pytest.mark.parametrize(
    "mutation", ["created", "invented_resume", "removed_resume", "other_resume"]
)
def test_replay_compares_frozen_account_epoch_to_actual_account_events(mutation):
    value = registered_submission(resumed=mutation in {"removed_resume", "other_resume"})
    proof = receipt(value)
    if mutation == "created":
        proof["account_created_at"] = replay.encode(value.env.created + timedelta(seconds=1))
    elif mutation == "invented_resume":
        proof["resumed_at"] = replay.encode(value.env.created + timedelta(minutes=1))
    elif mutation == "removed_resume":
        proof["resumed_at"] = None
    else:
        proof["resumed_at"] = replay.encode(value.env.resumed + timedelta(seconds=1))
    reseal(proof)
    with pytest.raises(
        replay.ReplayError, match="registered receipt belongs to another account epoch"
    ):
        apply(value)


@pytest.mark.parametrize("which", ["intent", "order", "both", "other_account"])
def test_registered_order_identity_is_stable_and_account_bound(which):
    value = registered_submission()
    account = value.account
    request = value.payload["request"]
    if which in {"intent", "both"}:
        request["intent_id"] = "other-intent"
    if which in {"order", "both"}:
        request["order_id"] = replay.digest({"intent": request["intent_id"], "operation": "order"})
        if which == "order":
            request["order_id"] = "other-order"
    if which == "other_account":
        account = kernel.Account("TEST:other-account", "CNY", Decimal("100000"), value.env.created)
    with pytest.raises(replay.ReplayError, match="registered order identity does not match"):
        apply(value, account=account)


@pytest.mark.parametrize("field", ["decision_at", "submitted_at"])
def test_registered_replay_cannot_use_a_preparation_clock_instead_of_acceptance(field):
    value = registered_submission()
    delta = timedelta(microseconds=1 if field == "submitted_at" else -1)
    value.payload["request"][field] = replay.encode(value.env.submitted + delta)
    with pytest.raises(replay.ReplayError, match="acceptance clock|server timestamp"):
        apply(value)


@pytest.mark.parametrize("boundary", ["recording", "validity", "formal_end"])
def test_replay_rechecks_final_acceptance_time_against_frozen_publication(boundary):
    value = registered_submission()
    at = {
        "recording": value.env.fact.recorded_at - timedelta(microseconds=1),
        "validity": value.env.fact.valid_until,
        "formal_end": value.env.run.window_end,
    }[boundary]
    value.payload["request"]["decision_at"] = value.payload["request"]["submitted_at"] = (
        replay.encode(at)
    )
    with pytest.raises(replay.ReplayError, match="FROZEN_REGISTERED_SIGNAL_INVALID"):
        apply(value, at=at)


def test_already_replayed_registered_intent_cannot_book_a_second_order():
    value = registered_submission()
    accepted = apply(value)
    before = deepcopy(accepted)
    with pytest.raises(replay.ReplayError, match="cannot be submitted a second time"):
        apply(value, account=accepted)
    assert accepted == before and len(accepted.orders) == 1


def test_replay_uses_frozen_publication_after_original_mutable_run_has_changed():
    value = registered_submission()
    before = apply(value)
    value.env.run.status = value.env.receipt.status = "failed"
    value.env.run.request.clear()
    value.env.run.updated_at = value.env.submitted + timedelta(days=1)
    value.env.receipt.finished_at = value.env.run.updated_at
    assert apply(value) == before


def test_frozen_history_chain_reuses_registered_receipt_without_any_research_session(monkeypatch):
    value = registered_submission()
    updated = apply(value)
    record = {
        "sequence": 1,
        "operation": "submit",
        "payload": deepcopy(value.payload),
        "payload_hash": replay.digest(value.payload),
        "processed_at": replay.encode(value.env.submitted),
        "event_id": "synthetic-registered-submit",
        "previous_hash": replay.account_hash(value.account),
        "result_hash": replay.account_hash(updated),
        "events": replay.encode(updated.events[len(value.account.events) :]),
    }

    def forbidden(*_args, **_kwargs):
        pytest.fail("Frozen financial replay must not load a live registered fact or job")

    monkeypatch.setattr(value.env.session, "get", forbidden)
    assert replay.replay(value.account, [record]) == updated
    assert replay.replay(value.account, [record]) == updated
