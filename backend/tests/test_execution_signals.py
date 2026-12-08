"""Synthetic, database-free coverage of the server-owned prospective signal adapter."""

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, Inexact, localcontext
from types import SimpleNamespace

import pytest
from sqlalchemy.sql.elements import TextClause

from laicai.execution import kernel, signals
from laicai.market.models import CalendarSnapshot, DataSnapshot, Instrument
from laicai.research.pipeline import digest
from laicai.research.strategies import registry
from laicai.research.strategies.schemas import StrategyConfig

D = Decimal
DAY = date(2026, 9, 18)
CLOSE = datetime(2026, 9, 18, 7, tzinfo=UTC)
CREATED = CLOSE + timedelta(minutes=5)
CUTOFF = CLOSE + timedelta(minutes=35)
OBSERVED = CLOSE + timedelta(minutes=40)
SUBMITTED = CLOSE + timedelta(minutes=45)
IDENTITY = "TEST:SIGNAL"


class FixtureSession:
    def __init__(self, objects, observation, bars):
        self.objects, self.observation, self.bars = objects, observation, bars
        self.database = "laicai_test_signals"

    def get_bind(self):
        return SimpleNamespace(engine=SimpleNamespace(url=SimpleNamespace(database=self.database)))

    def get(self, model, key):
        return self.objects.get((model, key))

    def scalar(self, statement):
        return self.database if isinstance(statement, TextClause) else self.observation

    def scalars(self, _statement):
        return self.bars


@pytest.fixture
def setup():
    config = StrategyConfig(
        name="Fixture MA",
        hypothesis="Synthetic mechanism only",
        algorithm_id="dual-ma",
        instrument_ids=(IDENTITY,),
        parameters={"fast_period": 2, "slow_period": 3},
        minimum_history=3,
    ).model_dump(mode="json")
    release = SimpleNamespace(
        id="test-release",
        published_at=CLOSE,
        config=config,
        config_hash=digest(config),
        code_hash=registry.CODE_HASH,
    )
    account = kernel.Account("fixture-account", "CNY", D("100000"), CREATED)
    rules = kernel.Rules(
        "CNY",
        D("100"),
        D("0.01"),
        D("0.001"),
        D("0.001"),
        D("5"),
        D("0"),
        D("0"),
        D("0"),
        D("0.01"),
        D("0.1"),
        D("0"),
    )
    days = [date(2026, 9, day) for day in (14, 15, 16, 17, 18, 21, 22)]
    sessions = tuple(
        kernel.Session(
            datetime(day.year, day.month, day.day, 1, 30, tzinfo=UTC),
            datetime(day.year, day.month, day.day, 7, tzinfo=UTC),
        )
        for day in days
    )
    known = datetime(2026, 9, 1, tzinfo=UTC)
    calendar = kernel.Calendar(
        sessions,
        datetime(2026, 9, 14, tzinfo=UTC),
        datetime(2026, 9, 22, 8, tzinfo=UTC),
        known,
    )
    evidence = {
        "calendar_id": "fixture-calendar",
        "evidence_hash": "a" * 64,
        "venue": "TEST",
        "timezone": "Asia/Shanghai",
        "covered_start": days[0].isoformat(),
        "covered_end": days[-1].isoformat(),
        "as_of": known.isoformat(),
        "verified": True,
        "evidence_refs": ["synthetic-calendar-only"],
    }
    stored = SimpleNamespace(
        id="b" * 64,
        venue="TEST",
        timezone="Asia/Shanghai",
        data_mode="fixture",
        covered_start=days[0],
        covered_end=days[-1],
        as_of=known,
        verified=True,
        evidence=evidence,
        sessions=[
            {"trading_date": day.isoformat(), "close_at": item.closes_at.isoformat()}
            for day, item in zip(days, sessions, strict=True)
        ],
    )
    snapshot = SimpleNamespace(
        id="c" * 64,
        input_hash="d" * 64,
        instrument_id=IDENTITY,
        calendar_id=stored.id,
        data_mode="fixture",
        cutoff=CUTOFF,
        decision_date=DAY,
        quality={"status": "valid"},
    )
    observation = SimpleNamespace(
        id="e" * 64,
        snapshot_id=snapshot.id,
        instrument_id=IDENTITY,
        decision_date=DAY,
        input_hash=snapshot.input_hash,
        observed_at=OBSERVED,
        kind="formal",
        status="bullish",
    )
    identity = SimpleNamespace(
        id=IDENTITY,
        venue="TEST",
        timezone="Asia/Shanghai",
        currency="CNY",
        asset_type="etf",
        verification_status="fixture",
    )
    bars = [
        SimpleNamespace(
            id=str(index) * 64,
            instrument_id=IDENTITY,
            data_mode="fixture",
            currency="CNY",
            price_basis="unadjusted",
            volume_unit="share",
            trading_date=day,
            close=D(6 + index),
            volume=D("1000000"),
            completed_at=item.closes_at,
            received_at=item.closes_at + timedelta(minutes=30),
            source_published_at=None,
        )
        for index, (day, item) in enumerate(zip(days[:5], sessions[:5], strict=True))
    ]
    session = FixtureSession(
        {
            (DataSnapshot, snapshot.id): snapshot,
            (CalendarSnapshot, stored.id): stored,
            (Instrument, IDENTITY): identity,
        },
        observation,
        bars,
    )
    return SimpleNamespace(
        session=session,
        account=account,
        release=release,
        snapshot=snapshot,
        observation=observation,
        identity=identity,
        rules=rules,
        calendar=calendar,
        stored=stored,
        bars=bars,
    )


def build(setup, **changes):
    values = {
        "account": setup.account,
        "release": setup.release,
        "snapshot_id": setup.snapshot.id,
        "rules": setup.rules,
        "calendar": setup.calendar,
        "submitted_at": SUBMITTED,
    }
    return signals.build_submission(setup.session, **(values | changes))


def test_bullish_signal_freezes_computed_order_and_provenance(setup):
    result = build(setup)
    request = result["request"]
    assert request["side"] == "buy"
    assert D(request["quantity"]) == D("8900")
    assert D(request["cash_budget"]) == D("90000")
    assert datetime.fromisoformat(request["decision_at"]) == SUBMITTED
    assert datetime.fromisoformat(request["submitted_at"]) == SUBMITTED
    assert datetime.fromisoformat(result["provenance"]["source_observed_at"]) == OBSERVED
    assert datetime.fromisoformat(result["provenance"]["decision_generated_at"]) == SUBMITTED
    assert D(request["historical_volume"]) == setup.bars[-1].volume
    assert result["provenance"]["bar_ids"] == [bar.id for bar in setup.bars]
    assert result["provenance"]["snapshot_input_hash"] == setup.snapshot.input_hash
    assert result["provenance"]["target_weight"] == "0.9"
    assert datetime.fromisoformat(result["provenance"]["submission_deadline_at"]) == (
        CLOSE + timedelta(hours=6)
    )
    assert result["provenance"]["planning"]["price_role"] == "planning_only_not_execution_price"
    assert datetime.fromisoformat(result["provenance"]["confirmed_due_at"]) == (
        setup.calendar.sessions[-2].closes_at
    )
    assert setup.account.events == ()
    assert setup.account.orders == ()


def test_identity_is_stable_across_later_submission_retry(setup):
    first = build(setup)
    later = build(setup, submitted_at=SUBMITTED + timedelta(minutes=1))
    assert first["request"]["order_id"] == later["request"]["order_id"]
    assert first["request"]["intent_id"] == later["request"]["intent_id"]
    assert first["request"]["submitted_at"] != later["request"]["submitted_at"]
    assert first["request"]["decision_at"] != later["request"]["decision_at"]
    assert first["provenance"]["source_observed_at"] == later["provenance"]["source_observed_at"]
    assert first["provenance"]["execution_opens_at"] == later["provenance"]["execution_opens_at"]
    assert (
        first["provenance"]["submission_cutoff_at"] == later["provenance"]["submission_cutoff_at"]
    )


@pytest.mark.parametrize("resumed_at", [CREATED, CUTOFF, OBSERVED])
def test_resume_rejects_prior_completed_session_even_if_snapshot_arrives_later(setup, resumed_at):
    paused = kernel.set_desired_state(setup.account, "paused", CREATED, "pause-test")
    resumed = kernel.set_desired_state(paused, "running", resumed_at, "resume-test")
    with pytest.raises(signals.SignalRejected, match="SIGNAL_BEFORE_RESUME_BOUNDARY"):
        build(setup, account=resumed)


@pytest.mark.parametrize("name", ["laicai_preview", "laicai_contest", "testcopy", None])
def test_fixture_database_is_mandatory(setup, name):
    setup.session.database = name
    with pytest.raises(signals.SignalRejected, match="FIXTURE_TEST_DATABASE_REQUIRED"):
        build(setup)


@pytest.mark.parametrize("kind", ["backfill", "initialization", "revision"])
def test_only_formal_seal_is_eligible(setup, kind):
    setup.observation.kind = kind
    with pytest.raises(signals.SignalRejected, match="SIGNAL_FORMAL_OBSERVATION_REQUIRED"):
        build(setup)


def test_unsealed_snapshot_is_rejected(setup):
    setup.session.observation = None
    with pytest.raises(signals.SignalRejected, match="SIGNAL_FORMAL_OBSERVATION_REQUIRED"):
        build(setup)


@pytest.mark.parametrize("field", ["input_hash", "instrument_id", "snapshot_id", "decision_date"])
def test_observation_must_bind_the_exact_snapshot(setup, field):
    setattr(setup.observation, field, "wrong")
    with pytest.raises(signals.SignalRejected, match="SIGNAL_FORMAL_OBSERVATION_REQUIRED"):
        build(setup)


@pytest.mark.parametrize("mode", ["real", "missing"])
def test_no_real_data_adapter_or_mode_fallback(setup, mode):
    setup.snapshot.data_mode = mode
    with pytest.raises(signals.SignalRejected, match="SIGNAL_FIXTURE_IDENTITY_REQUIRED"):
        build(setup)


@pytest.mark.parametrize(
    "field,value",
    [
        ("currency", "USD"),
        ("venue", "XSHG"),
        ("asset_type", "equity"),
        ("verification_status", "verified"),
    ],
)
def test_identity_must_match_fixture_account(setup, field, value):
    setattr(setup.identity, field, value)
    with pytest.raises(signals.SignalRejected, match="SIGNAL_FIXTURE_IDENTITY_REQUIRED"):
        build(setup)


@pytest.mark.parametrize(
    "field,code",
    [
        ("code_hash", "SIGNAL_STRATEGY_VERSION_UNAVAILABLE"),
        ("config_hash", "SIGNAL_CONFIG_HASH_MISMATCH"),
    ],
)
def test_frozen_release_hashes_are_checked(setup, field, code):
    setattr(setup.release, field, "f" * 64)
    with pytest.raises(signals.SignalRejected, match=code):
        build(setup)


@pytest.mark.parametrize("change", ["before_creation", "unpublished", "future_observation"])
def test_prospective_time_chain_cannot_be_backdated(setup, change):
    if change == "before_creation":
        setup.snapshot.cutoff = CREATED - timedelta(seconds=1)
    elif change == "unpublished":
        setup.release.published_at = CREATED + timedelta(seconds=1)
    else:
        setup.observation.observed_at = SUBMITTED + timedelta(seconds=1)
    with pytest.raises(signals.SignalRejected, match="SIGNAL_PROSPECTIVE_TIME_REQUIRED"):
        build(setup)


def test_naive_submission_clock_is_rejected(setup):
    with pytest.raises(signals.SignalRejected, match="SIGNAL_TIME_INVALID"):
        build(setup, submitted_at=SUBMITTED.replace(tzinfo=None))


def test_after_close_submission_deadline_is_not_extended_to_next_open(setup):
    with pytest.raises(signals.SignalRejected, match="SIGNAL_OUTSIDE_FORMAL_WINDOW"):
        build(setup, submitted_at=CLOSE + timedelta(hours=6, seconds=1))


def test_calendar_missing_next_session_cannot_skip_to_later_open(setup):
    calendar = replace(
        setup.calendar, sessions=setup.calendar.sessions[:-2] + setup.calendar.sessions[-1:]
    )
    with pytest.raises(signals.SignalRejected, match="SIGNAL_CALENDAR_MISMATCH"):
        build(setup, calendar=calendar)


def test_explicit_open_must_keep_sealed_close_and_date(setup):
    next_session = setup.calendar.sessions[-2]
    changed = replace(next_session, closes_at=next_session.closes_at + timedelta(minutes=1))
    calendar = replace(
        setup.calendar,
        sessions=setup.calendar.sessions[:-2] + (changed,) + setup.calendar.sessions[-1:],
    )
    with pytest.raises(signals.SignalRejected, match="SIGNAL_CALENDAR_MISMATCH"):
        build(setup, calendar=calendar)


def test_calendar_was_available_before_input_cutoff(setup):
    with pytest.raises(signals.SignalRejected, match="SIGNAL_CALENDAR_MISMATCH"):
        build(setup, calendar=replace(setup.calendar, available_at=CUTOFF + timedelta(seconds=1)))


def test_cutoff_equality_is_rejected_with_frozen_long_cutoff_rule(setup):
    # Same fictional next opening, but an explicit rule fixes cutoff at submission.
    minutes = int((setup.calendar.sessions[-2].opens_at - SUBMITTED).total_seconds() / 60)
    with pytest.raises(signals.SignalRejected, match="SIGNAL_SUBMISSION_CUTOFF_PASSED"):
        build(setup, rules=replace(setup.rules, cutoff_minutes=minutes))


@pytest.mark.parametrize(
    "field,value",
    [
        ("instrument_id", "TEST:OTHER"),
        ("data_mode", "real"),
        ("currency", "USD"),
        ("price_basis", "adjusted"),
        ("volume_unit", "lot"),
        ("close", D("0")),
        ("close", D("NaN")),
        ("volume", D("-1")),
        ("volume", 1000.0),
        ("completed_at", CLOSE - timedelta(seconds=1)),
        ("received_at", CUTOFF + timedelta(seconds=1)),
        ("source_published_at", CLOSE - timedelta(seconds=1)),
    ],
)
def test_each_bar_requires_proven_price_unit_and_available_time(setup, field, value):
    setattr(setup.bars[-1], field, value)
    with pytest.raises(signals.SignalRejected, match="SIGNAL_BAR_EVIDENCE_INVALID"):
        build(setup)


def test_history_gaps_are_rejected_even_with_enough_bars(setup):
    setup.bars.pop(2)
    with pytest.raises(signals.SignalRejected, match="TRADING_DAY_GAP"):
        build(setup)


def test_insufficient_history_does_not_become_cash_signal(setup):
    setup.bars[:] = setup.bars[-2:]
    with pytest.raises(signals.SignalRejected, match="INSUFFICIENT_SAMPLES"):
        build(setup)


def test_neutral_cash_account_returns_explicit_no_order(setup):
    for bar in setup.bars:
        bar.close = D("10")
    with pytest.raises(signals.SignalRejected, match="SIGNAL_NO_ORDER"):
        build(setup)


def test_sell_reduces_existing_position_from_neutral_target(setup):
    event = kernel.Event(
        "prior-fill",
        "fill",
        CREATED,
        CREATED,
        IDENTITY,
        cash=D("-10000"),
        quantity=D("1000"),
        cost=D("10000"),
    )
    account = replace(setup.account, events=(event,))
    for bar in setup.bars:
        bar.close = D("10")
    result = build(setup, account=account)
    assert result["request"]["side"] == "sell"
    assert D(result["request"]["quantity"]) == D("1000")
    assert D(result["request"]["cash_budget"]) == D("0")


def test_existing_pending_or_accepted_orders_cannot_duplicate_target(setup):
    for status in ("accepted", "pending"):
        account = replace(setup.account, orders=(SimpleNamespace(status=status),))
        with pytest.raises(signals.SignalRejected, match="SIGNAL_ACTIVE_ORDER"):
            build(setup, account=account)


@pytest.mark.parametrize("state", ["paused", "stopped"])
def test_inactive_accounts_cannot_submit(setup, state):
    with pytest.raises(signals.SignalRejected, match="SIGNAL_ACCOUNT_NOT_RUNNING"):
        build(setup, account=replace(setup.account, desired_state=state))


def test_fees_slippage_and_frozen_cash_buffer_affect_planned_quantity(setup):
    rules = replace(
        setup.rules, minimum_fee=D("200"), slippage_bps=D("100"), cash_buffer=D("20000")
    )
    result = build(setup, rules=rules)
    assert D(result["request"]["cash_budget"]) == D("80000")
    assert D(result["request"]["quantity"]) == D("7900")
    assert D("7900") * D("10.10") + D("200") <= D("80000")
    assert D("8000") * D("10.10") + D("200") > D("80000")


def test_optional_prediction_target_is_not_required(setup):
    setup.release.config.pop("prediction_target")
    setup.release.config_hash = digest(setup.release.config)
    result = build(setup)
    assert result["request"]["side"] == "buy"
    assert "prediction_target" not in result["provenance"]["release_config"]
    assert digest(result["provenance"]["release_config"]) == result["provenance"]["config_hash"]


def test_provenance_does_not_alias_mutable_release_config(setup):
    result = build(setup)
    result["provenance"]["release_config"]["parameters"]["fast_period"] = 1
    assert setup.release.config["parameters"]["fast_period"] == 2


def test_unbound_claims_are_not_accepted_as_valued_dividend_entitlements(setup):
    event = kernel.Event(
        "claim",
        "dividend_receivable",
        CREATED,
        CREATED,
        claim_id="dividend",
        receivable=D("100"),
    )
    with pytest.raises(signals.SignalRejected, match="SIGNAL_ACCOUNT_VALUATION_UNSUPPORTED"):
        build(setup, account=replace(setup.account, events=(event,)))


def test_another_instrument_position_cannot_use_this_price(setup):
    event = kernel.Event(
        "prior-fill",
        "fill",
        CREATED,
        CREATED,
        "TEST:OTHER",
        cash=D("-10000"),
        quantity=D("1000"),
        cost=D("10000"),
    )
    with pytest.raises(signals.SignalRejected, match="SIGNAL_ACCOUNT_INSTRUMENT_MISMATCH"):
        build(setup, account=replace(setup.account, events=(event,)))


def test_future_account_projection_cannot_fund_an_earlier_order(setup):
    stamp = SUBMITTED + timedelta(minutes=1)
    event = kernel.Event("future", "desired_state", stamp, stamp, reason="running")
    with pytest.raises(signals.SignalRejected, match="SIGNAL_ACCOUNT_FROM_FUTURE"):
        build(setup, account=replace(setup.account, events=(event,)))


def test_zero_volume_is_retained_as_zero_frozen_liquidity_not_missing(setup):
    setup.bars[-1].volume = D("0")
    result = build(setup)
    assert D(result["request"]["historical_volume"]) == 0


def test_too_small_budget_for_one_lot_including_minimum_fee_is_noop(setup):
    account = replace(setup.account, initial_cash=D("1120"))
    with pytest.raises(signals.SignalRejected, match="SIGNAL_NO_ORDER"):
        build(setup, account=account, rules=replace(setup.rules, minimum_fee=D("10")))


def test_price_momentum_uses_its_own_frozen_algorithm_not_observation_ma_direction(setup):
    setup.release.config["algorithm_id"] = "price-momentum"
    setup.release.config["parameters"] = {"lookback": 2, "threshold_ratio": "0.01"}
    setup.release.config_hash = digest(setup.release.config)
    result = build(setup)
    assert result["provenance"]["direction"] == "bullish"
    assert result["provenance"]["release_config"]["algorithm_id"] == "price-momentum"
    assert datetime.fromisoformat(result["request"]["decision_at"]) == SUBMITTED
    assert datetime.fromisoformat(result["provenance"]["decision_generated_at"]) == SUBMITTED
    assert datetime.fromisoformat(result["provenance"]["source_observed_at"]) == OBSERVED


def test_current_decision_clock_keeps_source_observations_original_opportunity(setup):
    from laicai.execution.replay import decode_request

    result = build(setup)
    request = decode_request(result["request"])
    expected = kernel.next_legal_session(OBSERVED, setup.calendar)
    actual = kernel.next_legal_session(request.decision_at, setup.calendar)
    assert actual == expected
    assert datetime.fromisoformat(result["provenance"]["execution_opens_at"]) == expected.opens_at
    assert datetime.fromisoformat(result["provenance"]["submission_cutoff_at"]) == (
        expected.opens_at - timedelta(minutes=setup.rules.cutoff_minutes)
    )


def test_recomputing_an_old_source_does_not_obtain_a_later_opportunity(setup):
    after_first_open = setup.calendar.sessions[-2].opens_at + timedelta(minutes=1)
    with pytest.raises(signals.SignalRejected, match="SIGNAL_OUTSIDE_FORMAL_WINDOW"):
        build(setup, submitted_at=after_first_open)


def test_frozen_risk_weights_control_budget_without_prediction_fields(setup):
    setup.release.config["risk"] = {"max_position_weight": "0.4", "min_cash_weight": "0.6"}
    setup.release.config_hash = digest(setup.release.config)
    result = build(setup)
    assert D(result["request"]["cash_budget"]) == D("40000")
    assert result["provenance"]["planning"]["required_cash_reserve"] == "60000.0"


def test_invalid_risk_combination_cannot_produce_an_order(setup):
    setup.release.config["risk"] = {"max_position_weight": "0.8", "min_cash_weight": "0.6"}
    setup.release.config_hash = digest(setup.release.config)
    with pytest.raises(signals.SignalRejected, match="RISK_LIMITS_INVALID"):
        build(setup)


def test_missing_history_never_becomes_a_manual_budget_order(setup):
    setup.bars.clear()
    with pytest.raises(signals.SignalRejected, match="SIGNAL_SNAPSHOT_EMPTY"):
        build(setup)


@pytest.mark.parametrize("field,value", [("verified", False), ("timezone", "UTC")])
def test_calendar_snapshot_metadata_cannot_be_overridden(setup, field, value):
    setattr(setup.stored, field, value)
    with pytest.raises(signals.SignalRejected, match="SIGNAL_CALENDAR_MISMATCH"):
        build(setup)


def test_unavailable_formal_observation_cannot_submit(setup):
    setup.observation.status = "unavailable"
    with pytest.raises(signals.SignalRejected, match="SIGNAL_FORMAL_OBSERVATION_REQUIRED"):
        build(setup)


def test_planning_is_independent_of_low_caller_decimal_precision(setup):
    reference = build(setup)
    with localcontext() as context:
        context.prec = 4
        result = build(setup)
    assert result == reference


def test_strategy_evaluation_does_not_inherit_caller_inexact_trap(setup):
    setup.bars[-1].close = D("10.01")
    reference = build(setup)
    with localcontext() as context:
        context.traps[Inexact] = True
        result = build(setup)
    assert result == reference
