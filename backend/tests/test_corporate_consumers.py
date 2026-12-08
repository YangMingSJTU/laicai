"""Independent consumer boundaries for accounted actions, using synthetic inputs."""

from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from test_corporate_actions import apply, holding, split
from test_corporate_replay import confirmation
from test_execution_kernel import (
    CLOSE,
    INSTRUMENT,
    OPEN,
    SECOND_CLOSE,
    START,
    account,
    calendar,
    dividend,
    evidence,
    request,
    rules,
)
from test_execution_resume_gate import evaluate as evaluate_resume
from test_execution_resume_gate import install_bundle
from test_execution_resume_gate import setup as resume_setup
from test_execution_signals import build as build_signal
from test_execution_signals import setup as signal_setup
from test_execution_valuation import actions as coverage
from test_execution_valuation import codes, price, report

from laicai.execution import (
    accounts,
    corporate_actions,
    corporate_service,
    corporate_sources,
    kernel,
    replay,
    resume_gate,
    signals,
)

__all__ = ["account", "calendar", "rules", "holding", "resume_setup", "signal_setup"]
D = Decimal


def accrued(holding, event=None):
    event = event or dividend()
    return apply(apply(holding, event, "record", event.record_at), event, "accrue", event.ex_at)


def paid(holding, event=None):
    event = event or dividend()
    return apply(accrued(holding, event), event, "pay", event.pay_at)


def test_accrued_before_payment_is_complete_and_claims_are_equity_not_cash(holding, rules):
    event = dividend()
    state = accrued(holding)
    value = report(
        state,
        at=SECOND_CLOSE,
        receipts=(price("9", SECOND_CLOSE),),
        coverage=coverage(SECOND_CLOSE, events=(event,)),
    )
    assert value["status"] == "complete" and value["reasons"] == []
    assert value["components"] == {
        "cash": "89990",
        "frozen_cash": "0",
        "available_cash": "89990",
        "fees": "10",
        "held_market_value": "9000",
        "receivables": "1000",
        "payables": "100",
        "equity": "99890",
    }
    side, _, budget, planning = signals._quantity_and_budget(
        state, rules, INSTRUMENT, D("9"), D("1"), D("0")
    )
    assert side == "buy" and budget == D("89990")
    assert D(planning["reference_equity"]) == D("99890")
    assert budget < D(planning["reference_equity"]) - D("9000")


def test_paid_entitlement_is_not_a_permanent_incomplete_flag(holding):
    event = dividend()
    state = paid(holding)
    value = report(
        state,
        at=event.pay_at,
        receipts=(price("9", event.pay_at),),
        coverage=coverage(event.pay_at, events=(event,)),
    )
    assert state.entitlements and value["status"] == "complete"
    assert value["components"]["equity"] == "99890"
    assert value["components"]["cash"] == "90890"
    assert value["components"]["receivables"] == value["components"]["payables"] == "0"


@pytest.mark.parametrize("kind", ["dividend", "split"])
def test_valuation_coverage_cannot_omit_a_bound_action(holding, kind):
    if kind == "dividend":
        event, state, at = dividend(), paid(holding), dividend().pay_at
    else:
        event = split()
        at = SECOND_CLOSE
        state = apply(holding, event, "split", event.effective_at)
    value = report(state, at=at, coverage=coverage(at, events=()))
    assert value["status"] == "incomplete"
    assert "ACTION_COVERAGE_INCOMPLETE" in codes(value)
    assert value["components"]["equity"] is None


@pytest.mark.parametrize("kind", ["dividend", "split"])
@pytest.mark.parametrize("change_time", ["amount", "before_creation", "after_report"])
def test_valuation_revised_bound_terms_remain_incomplete_even_before_creation(
    holding, kind, change_time
):
    if kind == "dividend":
        event = dividend()
        state, at = paid(holding), event.pay_at
        changes = (
            {"record_at": START - timedelta(microseconds=1)}
            if change_time == "before_creation"
            else {"gross_per_share": D("2")}
        )
        if change_time == "after_report":
            changes = {
                "record_at": at + timedelta(days=1),
                "ex_at": at + timedelta(days=2),
                "pay_at": at + timedelta(days=3),
            }
    else:
        event = split()
        state, at = apply(holding, event, "split", event.effective_at), SECOND_CLOSE
        changes = (
            {"effective_at": START - timedelta(microseconds=1)}
            if change_time == "before_creation"
            else {"ratio": D("3")}
        )
        if change_time == "after_report":
            changes = {"effective_at": at + timedelta(days=1)}
    changed = replace(event, **changes)
    value = report(state, at=at, coverage=coverage(at, events=(changed,)))
    assert value["status"] == "incomplete"
    assert value["components"]["equity"] is None


def test_split_new_unit_price_preserves_equity_and_missing_price_is_not_zero(holding):
    event = split()
    state = apply(holding, event, "split", event.effective_at)
    complete = report(
        state,
        at=SECOND_CLOSE,
        receipts=(price("5", SECOND_CLOSE),),
        coverage=coverage(SECOND_CLOSE, events=(event,)),
    )
    assert complete["status"] == "complete"
    assert complete["positions"][0]["quantity"] == "2000"
    assert complete["positions"][0]["cost"] == "10010"
    assert complete["components"]["equity"] == "99990"
    missing = report(
        state, at=SECOND_CLOSE, receipts=(), coverage=coverage(SECOND_CLOSE, events=(event,))
    )
    assert missing["status"] == "incomplete" and "PRICE_MISSING" in codes(missing)
    assert missing["components"]["equity"] is None
    assert missing["components"]["held_market_value"] is None
    assert missing["positions"][0]["market_value"] is None
    assert missing["components"]["cash"] == "89990"


def prepare_resume_action(setup, monkeypatch, *, kind="dividend", include=True):
    first = setup.supplied.bundle.calendar.calendar.sessions[0].opens_at
    created = first - timedelta(hours=2)
    held = replace(
        setup.account,
        created_at=created,
        events=(
            kernel.Event(
                "fixture-held",
                "fill",
                created + timedelta(minutes=1),
                created + timedelta(minutes=1),
                instrument_id=setup.row.instrument_id,
                cash=D("-10010"),
                quantity=D("1000"),
                cost=D("10010"),
                commission=D("10"),
            ),
        ),
    )
    if kind == "dividend":
        event = kernel.Dividend(
            "consumer-dividend",
            setup.row.instrument_id,
            "CNY",
            first,
            first + timedelta(hours=1),
            first + timedelta(hours=2),
            created,
            D("1"),
            D("0.1"),
            D("0.01"),
        )
        state = paid(held, event)
    else:
        event = split(
            action_id="consumer-split",
            instrument_id=setup.row.instrument_id,
            effective_at=first,
            available_at=created,
        )
        state = apply(held, event, "split", first)
    setup.account = state
    setup.row.created_at = state.created_at
    setup.row.state_hash = replay.account_hash(state)
    action_evidence = replace(setup.supplied.bundle.actions, events=(event,) if include else ())
    install_bundle(setup, monkeypatch, replace(setup.supplied.bundle, actions=action_evidence))
    return event


@pytest.mark.parametrize("kind", ["dividend", "split"])
def test_resume_accounted_actions_do_not_permanently_block(resume_setup, monkeypatch, kind):
    prepare_resume_action(resume_setup, monkeypatch, kind=kind)
    proof = evaluate_resume(resume_setup)
    assert proof["account_id"] == resume_setup.account.account_id


@pytest.mark.parametrize("kind", ["dividend", "split"])
def test_resume_coverage_cannot_omit_any_bound_action(resume_setup, monkeypatch, kind):
    prepare_resume_action(resume_setup, monkeypatch, kind=kind, include=False)
    with pytest.raises(resume_gate.ResumeRejected, match="RESUME_CORPORATE_ACTION_UNACCOUNTED"):
        evaluate_resume(resume_setup)


@pytest.mark.parametrize("kind", ["dividend", "split"])
def test_resume_bound_action_revised_before_creation_is_not_ignored(
    resume_setup, monkeypatch, kind
):
    event = prepare_resume_action(resume_setup, monkeypatch, kind=kind)
    before = resume_setup.account.created_at - timedelta(microseconds=1)
    changed = replace(
        event, **({"record_at": before} if kind == "dividend" else {"effective_at": before})
    )
    new_actions = replace(resume_setup.supplied.bundle.actions, events=(changed,))
    install_bundle(
        resume_setup, monkeypatch, replace(resume_setup.supplied.bundle, actions=new_actions)
    )
    with pytest.raises(resume_gate.ResumeRejected, match="RESUME_CORPORATE_ACTION_UNACCOUNTED"):
        evaluate_resume(resume_setup)


def test_resume_future_unaccounted_action_fences_original_opportunity(resume_setup, monkeypatch):
    old = prepare_resume_action(resume_setup, monkeypatch)
    proof = evaluate_resume(resume_setup)
    at = replay._timestamp(proof["decision"]["opens_at"])
    upcoming = replace(
        old,
        action_id="future-dividend",
        record_at=at - timedelta(hours=2),
        ex_at=at,
        pay_at=at + timedelta(days=1),
    )
    changed = replace(resume_setup.supplied.bundle.actions, events=(old, upcoming))
    install_bundle(
        resume_setup, monkeypatch, replace(resume_setup.supplied.bundle, actions=changed)
    )
    with pytest.raises(resume_gate.ResumeRejected, match="RESUME_CORPORATE_ACTION_UNACCOUNTED"):
        evaluate_resume(resume_setup)


def test_resume_mixed_pre_split_history_is_not_reused(resume_setup, monkeypatch):
    event = prepare_resume_action(resume_setup, monkeypatch, kind="split")
    samples = resume_setup.supplied.bundle.market.samples
    # Keep the calendar/history check genuine: use a split after the first
    # existing bar instead of fabricating a date absent from the calendar.
    later = replace(event, effective_at=samples[0].closes_at + timedelta(minutes=1))
    held = replace(resume_setup.account, events=resume_setup.account.events[:1])
    resume_setup.account = apply(held, later, "split", later.effective_at)
    resume_setup.row.state_hash = replay.account_hash(resume_setup.account)
    changed = replace(resume_setup.supplied.bundle.actions, events=(later,))
    install_bundle(
        resume_setup, monkeypatch, replace(resume_setup.supplied.bundle, actions=changed)
    )
    assert samples[0].closes_at < later.effective_at
    with pytest.raises(resume_gate.ResumeRejected, match="ACTION_PRICE_UNIT_MISMATCH"):
        evaluate_resume(resume_setup)


def prepare_signal_split(setup, *, mixed=False):
    first = setup.bars[0].completed_at - timedelta(hours=5)
    created = first - timedelta(hours=2)
    setup.release.published_at = created
    held = replace(
        setup.account,
        created_at=created,
        events=(
            kernel.Event(
                "fixture-held",
                "fill",
                created,
                created,
                instrument_id=setup.identity.id,
                cash=D("-10010"),
                quantity=D("1000"),
                cost=D("10010"),
                commission=D("10"),
            ),
        ),
    )
    event = split(instrument_id=setup.identity.id, effective_at=first, available_at=created)
    if mixed:
        event = replace(event, effective_at=setup.bars[0].completed_at + timedelta(minutes=1))
    setup.account = apply(held, event, "split", event.effective_at)
    return event


def test_signal_new_unit_planning_matches_price_and_positions(signal_setup):
    prepare_signal_split(signal_setup)
    value = build_signal(signal_setup)
    planning = value["provenance"]["planning"]
    assert D(planning["reference_close"]) == signal_setup.bars[-1].close == 10
    assert D(planning["reference_equity"]) == D("109990")
    assert D(value["request"]["cash_budget"]) <= kernel.project(signal_setup.account).available_cash


def test_signal_mixed_pre_split_raw_prices_and_volume_are_rejected(signal_setup):
    prepare_signal_split(signal_setup, mixed=True)
    with pytest.raises(signals.SignalRejected, match="ACTION_PRICE_UNIT_MISMATCH"):
        build_signal(signal_setup)


def test_signal_cannot_add_new_dividend_claims_to_pre_ex_reference_price(signal_setup):
    close = signal_setup.bars[-1].completed_at
    created = close - timedelta(hours=2)
    signal_setup.release.published_at = created
    held = replace(
        signal_setup.account,
        created_at=created,
        events=(
            kernel.Event(
                "fixture-held",
                "fill",
                created,
                created,
                instrument_id=signal_setup.identity.id,
                cash=D("-10010"),
                quantity=D("1000"),
                cost=D("10010"),
                commission=D("10"),
            ),
        ),
    )
    event = kernel.Dividend(
        "dividend-after-reference-close",
        signal_setup.identity.id,
        "CNY",
        close - timedelta(hours=1),
        close + timedelta(minutes=10),
        close + timedelta(days=1),
        created,
        D("1"),
        D("0.1"),
        D("0.01"),
    )
    signal_setup.account = accrued(held, event)
    with pytest.raises(signals.SignalRejected):
        build_signal(signal_setup)


def test_signal_payment_after_reference_close_does_not_double_count_claims(signal_setup):
    close = signal_setup.bars[-1].completed_at
    created = close - timedelta(days=3)
    signal_setup.release.published_at = created
    held = replace(
        signal_setup.account,
        created_at=created,
        events=(
            kernel.Event(
                "fixture-held",
                "fill",
                created,
                created,
                instrument_id=signal_setup.identity.id,
                cash=D("-10010"),
                quantity=D("1000"),
                cost=D("10010"),
                commission=D("10"),
            ),
        ),
    )
    event = kernel.Dividend(
        "paid-after-reference-close",
        signal_setup.identity.id,
        "CNY",
        close - timedelta(days=2),
        close - timedelta(days=1),
        close + timedelta(minutes=10),
        created,
        D("1"),
        D("0.1"),
        D("0.01"),
    )
    signal_setup.account = paid(held, event)
    result = build_signal(signal_setup)
    assert D(result["provenance"]["planning"]["reference_equity"]) == D("100890")
    assert kernel.project(signal_setup.account).cash == D("90890")


@pytest.mark.parametrize("kind", ["dividend", "split"])
def test_order_guard_does_not_accept_coverage_omitting_bound_action(holding, monkeypatch, kind):
    event = dividend() if kind == "dividend" else split()
    state = (
        paid(holding) if kind == "dividend" else apply(holding, event, "split", event.effective_at)
    )
    now = dividend().pay_at + timedelta(days=1)
    row = SimpleNamespace(
        id=state.account_id, instrument_id=INSTRUMENT, created_at=state.created_at
    )
    supplied = SimpleNamespace(
        evidence=SimpleNamespace(
            events=(), proof=SimpleNamespace(covered_through=now + timedelta(days=10))
        )
    )
    monkeypatch.setattr(corporate_sources, "PROVIDERS", {INSTRUMENT: object()})
    monkeypatch.setattr(corporate_sources, "load", lambda *a, **k: (supplied, {}))
    monkeypatch.setattr(
        corporate_service,
        "_store",
        lambda *a, **k: SimpleNamespace(
            id="a" * 64,
            input_hash="b" * 64,
            payload={"valid_until": replay.encode(now + timedelta(days=10))},
        ),
    )
    session = SimpleNamespace(scalar=lambda query: None)
    with pytest.raises(corporate_actions.ActionRejected, match="ACTION_HISTORY_OMITTED"):
        corporate_service.guard_order(
            session, row, state, opens_at=now + timedelta(days=1), now=now
        )


def stored_receipt(row, now, *, recorded_at=None):
    recorded_at = recorded_at or now
    values = {
        "source_id": "fixture-actions/v1",
        "instrument_id": row.instrument_id,
        "currency": row.currency,
        "data_mode": "fixture",
        "covered_from": row.created_at,
        "covered_through": now + timedelta(days=10),
        "available_at": recorded_at - timedelta(microseconds=1),
        "recorded_at": recorded_at,
    }
    value = {
        "supplied": {"evidence": {"proof": replay.encode(values)}},
        "actions": [],
        "valid_until": replay.encode(now + timedelta(days=2)),
    }
    input_hash = replay.digest(value)
    return SimpleNamespace(
        account_id=row.id,
        payload=value,
        input_hash=input_hash,
        id=replay.digest({"account_id": row.id, "input_hash": input_hash}),
        **values,
    )


def test_order_guard_cannot_freeze_a_future_stored_receipt(holding, monkeypatch):
    now = SECOND_CLOSE
    row = SimpleNamespace(
        id=holding.account_id,
        instrument_id=INSTRUMENT,
        currency="CNY",
        data_mode="fixture",
        created_at=holding.created_at,
    )
    receipt = stored_receipt(row, now, recorded_at=now + timedelta(microseconds=1))
    monkeypatch.setattr(corporate_sources, "PROVIDERS", {})
    session = SimpleNamespace(scalar=lambda query: receipt)
    with pytest.raises(corporate_actions.ActionRejected):
        corporate_service.guard_order(
            session, row, holding, opens_at=now + timedelta(days=1), now=now
        )


def test_order_guard_exact_receipt_clock_is_known_and_expiry_is_exclusive(holding, monkeypatch):
    now = SECOND_CLOSE
    row = SimpleNamespace(
        id=holding.account_id,
        instrument_id=INSTRUMENT,
        currency="CNY",
        data_mode="fixture",
        created_at=holding.created_at,
    )
    receipt = stored_receipt(row, now)
    monkeypatch.setattr(corporate_sources, "PROVIDERS", {})
    session = SimpleNamespace(scalar=lambda query: receipt)
    proof = corporate_service.guard_order(
        session, row, holding, opens_at=now + timedelta(days=1), now=now
    )
    assert proof["checked_at"] == replay.encode(now)
    assert proof["receipt_id"] == receipt.id and proof["input_hash"] == receipt.input_hash
    with pytest.raises(corporate_actions.ActionRejected, match="CORPORATE_APPROVAL_EXPIRED"):
        corporate_service.guard_order(
            session, row, holding, opens_at=now + timedelta(days=3), now=now + timedelta(days=2)
        )


@pytest.mark.parametrize("operation", ["submit", "confirm"])
@pytest.mark.parametrize(
    "change", ["future_check", "expiry_equal", "different_open", "extra_field", "bad_hash"]
)
def test_replay_checks_frozen_guard_time_and_original_opportunity(
    account, rules, calendar, operation, change
):
    req = request()
    value = {
        "request": replay.encode(req),
        "rules": replay.encode(rules),
        "calendar": replay.encode(calendar),
    }
    if operation == "confirm":
        state = kernel.submit_order(account, req, rules, calendar)
        value = confirmation(req.order_id, evidence())
        at = CLOSE + timedelta(minutes=2)
    else:
        state, at = account, req.submitted_at
    proof = {
        "receipt_id": "a" * 64,
        "input_hash": "b" * 64,
        "checked_at": replay.encode(at),
        "valid_until": replay.encode(at + timedelta(seconds=1)),
        "opens_at": replay.encode(OPEN),
    }
    if change == "future_check":
        proof["checked_at"] = replay.encode(at + timedelta(microseconds=1))
    elif change == "expiry_equal":
        proof["valid_until"] = replay.encode(at)
    elif change == "different_open":
        proof["opens_at"] = replay.encode(OPEN + timedelta(days=1))
    elif change == "extra_field":
        proof["approved"] = True
    else:
        proof["input_hash"] = "bad"
    if operation == "submit":
        value["provenance"] = {"corporate_guard": proof}
    else:
        value["corporate_guard"] = proof
    with pytest.raises(replay.ReplayError):
        replay.apply_operation(
            state, operation, value, processed_at=at, event_id="corporate-guard-test"
        )


def test_action_publication_cannot_outlive_approval_during_prevalidation(holding, monkeypatch):
    from test_corporate_actions import payload

    event = dividend()
    state = apply(holding, event, "record", event.record_at)
    now = event.ex_at + timedelta(minutes=1)
    expires = now + timedelta(seconds=1)
    clock = SimpleNamespace(now=now)
    row = SimpleNamespace(
        id=state.account_id,
        instrument_id=INSTRUMENT,
        currency=state.currency,
        data_mode="fixture",
        binding={
            "data_mode": "fixture",
            "instrument_id": INSTRUMENT,
            "currency": state.currency,
        },
        created_at=state.created_at,
        revision=1,
    )
    history = [
        SimpleNamespace(
            operation="action",
            payload=payload(event, "record", event.record_at),
            processed_at=event.record_at,
        )
    ]
    receipt = SimpleNamespace(
        id="a" * 64, input_hash="b" * 64, payload={"valid_until": replay.encode(expires)}
    )
    supplied = SimpleNamespace(evidence=SimpleNamespace(events=(event,)))
    identity = SimpleNamespace(
        id=INSTRUMENT, currency=state.currency, venue="TEST", verification_status="fixture"
    )
    session = SimpleNamespace(
        get=lambda model, _: row if model is accounts.SimulationAccount else identity,
        get_bind=lambda: SimpleNamespace(
            engine=SimpleNamespace(url=SimpleNamespace(database="owned_test_corporate_expiry"))
        ),
        scalar=lambda _: "owned_test_corporate_expiry",
    )
    published = []
    monkeypatch.setattr(corporate_service, "utc_now", lambda: clock.now)
    monkeypatch.setattr(corporate_sources, "load", lambda *a, **k: (supplied, {}))
    monkeypatch.setattr(corporate_service, "_store", lambda *a, **k: receipt)
    monkeypatch.setattr(corporate_service, "phase_payload", lambda r, e, p: payload(e, p, now))
    monkeypatch.setattr(corporate_service, "_job", lambda *a, **k: None)
    monkeypatch.setattr(accounts, "_row", lambda *a: row)
    monkeypatch.setattr(accounts, "_reconstruct", lambda *a, **k: (state, history, False))
    monkeypatch.setattr(accounts, "_command", lambda s, key, op, request, action: action())
    monkeypatch.setattr(accounts, "_append", lambda *a, **k: published.append(k) or {"revision": 2})
    original = corporate_actions.apply

    def slow(*args, **kwargs):
        result = original(*args, **kwargs)
        clock.now = expires
        return result

    monkeypatch.setattr(corporate_actions, "apply", slow)
    try:
        result = corporate_service.refresh(session, row.id, test_scope=True)
    except (corporate_actions.ActionRejected, accounts.AccountConflict) as error:
        assert error.code == "CORPORATE_APPROVAL_EXPIRED"
    else:
        assert not published, "An expired financial phase must not be accepted/committed"
        assert (
            result["status"] == "blocked" and result["reason_code"] == "CORPORATE_APPROVAL_EXPIRED"
        )
