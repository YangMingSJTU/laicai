"""Calendar-only comparison authority and durable, offline proof boundaries."""

from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest

from laicai.execution import comparison_sources as sources
from laicai.execution import kernel, replay, valuation_sources
from laicai.execution.resume_gate import registry_payload

BASE = datetime(2026, 9, 1, tzinfo=UTC)
CREATED = BASE + timedelta(hours=2)
NOW = BASE + timedelta(days=1, hours=16)


def inputs():
    calendar = kernel.Calendar(
        tuple(
            kernel.Session(
                BASE + timedelta(days=day, hours=9), BASE + timedelta(days=day, hours=15)
            )
            for day in (0, 1, 3)
        ),
        BASE,
        BASE + timedelta(days=5),
        BASE - timedelta(days=2),
    )
    receipt = valuation_sources.CalendarReceipt(
        "fixture:comparison-calendar", "c" * 64, calendar, BASE - timedelta(days=1), "UTC"
    )
    supplied = valuation_sources.ValuationInput(calendar.sessions[1].closes_at, receipt)
    approval = valuation_sources.Approval(
        "calendar",
        receipt.source_id,
        valuation_sources.input_digest(receipt),
        "TEST:COMPARISON",
        "CNY",
        "UTC",
        "fixture",
        NOW - timedelta(hours=1),
        BASE,
        BASE + timedelta(days=10),
        timedelta(days=10),
    )
    row = SimpleNamespace(
        id="fixture-account",
        release_id="fixture-release",
        instrument_id="TEST:COMPARISON",
        currency="CNY",
        data_mode="fixture",
        initial_cash=Decimal("100000"),
        created_at=CREATED,
        binding={
            "config": {"instrument_ids": ["TEST:COMPARISON"]},
            "data_mode": "fixture",
            "instrument_id": "TEST:COMPARISON",
            "currency": "CNY",
        },
        binding_hash="b" * 64,
        revision=0,
        state_hash="d" * 64,
        projection={"cash": "100000"},
        archived=False,
    )
    identity = SimpleNamespace(
        id=row.instrument_id,
        venue="TEST",
        verification_status="fixture",
        currency="CNY",
        timezone="UTC",
    )
    row.binding["subject"] = {
        "id": row.instrument_id,
        "venue": identity.venue,
        "currency": row.currency,
        "timezone": identity.timezone,
        "data_mode": row.data_mode,
    }
    return SimpleNamespace(supplied=supplied, approval=approval, row=row, identity=identity)


def install(monkeypatch, item):
    monkeypatch.setattr(valuation_sources, "TRUSTED_REGISTRY", (item.approval,))
    monkeypatch.setattr(
        valuation_sources, "PROVIDERS", {item.row.instrument_id: lambda *_: item.supplied}
    )


@pytest.fixture
def case(monkeypatch):
    item = inputs()
    item.session = SimpleNamespace(
        get=lambda *_: item.identity,
        get_bind=lambda: SimpleNamespace(url=SimpleNamespace(database="laicai_test_comparison")),
        scalar=lambda *_: "laicai_test_comparison",
    )
    install(monkeypatch, item)
    monkeypatch.setattr(
        valuation_sources, "_load", lambda session, row, now, provider: provider(session, row, now)
    )
    return item


def proof(case, *, now=NOW):
    return sources.load(case.session, case.row, now)


def validate(value, *, known_at=NOW, **changes):
    kwargs = dict(instrument_id="TEST:COMPARISON", currency="CNY", created_at=CREATED)
    return sources.validate(value, known_at=known_at, **{**kwargs, **changes})


def change_receipt(case, monkeypatch, receipt):
    case.supplied = replace(case.supplied, calendar=receipt)
    case.approval = replace(case.approval, normalized_hash=valuation_sources.input_digest(receipt))
    install(monkeypatch, case)


def test_capture_only_calendar_and_unique_approval(case):
    captured = proof(case)
    assert set(captured) == {
        "contract",
        "identity",
        "receipt",
        "receipt_hash",
        "approval",
        "created_at",
        "as_of",
    }
    assert captured["contract"] == "comparison-calendar/v1"
    assert captured["receipt"] == replay.encode(case.supplied.calendar)
    assert captured["receipt_hash"] == valuation_sources.input_digest(case.supplied.calendar)
    assert captured["approval"] == registry_payload(case.approval)
    assert validate(captured) == case.supplied.calendar.calendar
    assert "prices" not in captured and "actions" not in captured


def test_receipt_may_be_independently_approved_after_recording(case):
    assert case.supplied.calendar.recorded_at < case.approval.approved_at <= NOW
    assert validate(proof(case)) == case.supplied.calendar.calendar


def test_same_inputs_do_not_change_proof_with_wall_clock(case):
    assert proof(case) == proof(case, now=NOW + timedelta(microseconds=1))


def test_offline_validation_uses_historical_time_not_current_registry(case, monkeypatch):
    captured = proof(case)
    monkeypatch.setattr(valuation_sources, "TRUSTED_REGISTRY", ())
    monkeypatch.setattr(valuation_sources, "PROVIDERS", {})
    assert validate(captured) == case.supplied.calendar.calendar
    with pytest.raises(sources.SourceRejected):
        validate(captured, known_at=NOW + timedelta(days=30))


def test_calendar_only_ignores_unapproved_price_and_action_payloads(case):
    case.supplied = replace(case.supplied, prices=(object(),), actions=object())
    assert validate(proof(case)) == case.supplied.calendar.calendar


def test_provider_cannot_self_approve_by_mutating_registry(case, monkeypatch):
    monkeypatch.setattr(valuation_sources, "TRUSTED_REGISTRY", ())

    def provider(*_):
        monkeypatch.setattr(valuation_sources, "TRUSTED_REGISTRY", (case.approval,))
        return case.supplied

    monkeypatch.setattr(valuation_sources, "PROVIDERS", {case.row.instrument_id: provider})
    with pytest.raises(sources.SourceRejected, match="COMPARISON_CALENDAR_UNAPPROVED"):
        proof(case)


def test_duplicate_approval_is_not_a_choice_of_more_permissive_policy(case, monkeypatch):
    monkeypatch.setattr(
        valuation_sources,
        "TRUSTED_REGISTRY",
        (case.approval, replace(case.approval, max_age=timedelta(days=365))),
    )
    with pytest.raises(sources.SourceRejected, match="COMPARISON_CALENDAR_UNAPPROVED"):
        proof(case)


def test_unrelated_identity_approval_does_not_make_matching_one_ambiguous(case, monkeypatch):
    monkeypatch.setattr(
        valuation_sources,
        "TRUSTED_REGISTRY",
        (case.approval, replace(case.approval, instrument_id="TEST:OTHER")),
    )
    assert validate(proof(case)) == case.supplied.calendar.calendar


@pytest.mark.parametrize(
    "field,value",
    [
        ("category", "market"),
        ("source_id", "other"),
        ("normalized_hash", "e" * 64),
        ("instrument_id", "TEST:OTHER"),
        ("currency", "USD"),
        ("timezone", "Asia/Shanghai"),
        ("data_mode", "real"),
        ("approved_at", NOW + timedelta(microseconds=1)),
        ("valid_from", CREATED + timedelta(microseconds=1)),
        ("valid_through", NOW),
        ("max_age", NOW - (BASE - timedelta(days=1))),
        ("max_age", timedelta(0)),
        ("max_age", timedelta(microseconds=-1)),
    ],
)
def test_approval_requires_exact_identity_complete_interval_and_strict_freshness(
    case, monkeypatch, field, value
):
    case.approval = replace(case.approval, **{field: value})
    install(monkeypatch, case)
    with pytest.raises(sources.SourceRejected):
        proof(case)


@pytest.mark.parametrize(
    "kind",
    [
        "available_future",
        "recorded_future",
        "recorded_before_available",
        "coverage_start",
        "coverage_end",
        "bad_source",
        "bad_hash",
        "bad_timezone",
        "timezone_mismatch",
    ],
)
def test_invalid_or_incomplete_calendar_receipt_is_rejected(case, monkeypatch, kind):
    receipt = case.supplied.calendar
    calendar = receipt.calendar
    if kind == "available_future":
        receipt = replace(
            receipt, calendar=replace(calendar, available_at=NOW + timedelta(seconds=1))
        )
    elif kind == "recorded_future":
        receipt = replace(receipt, recorded_at=NOW + timedelta(seconds=1))
    elif kind == "recorded_before_available":
        receipt = replace(receipt, recorded_at=calendar.available_at - timedelta(microseconds=1))
    elif kind == "coverage_start":
        receipt = replace(
            receipt, calendar=replace(calendar, covers_from=CREATED + timedelta(seconds=1))
        )
    elif kind == "coverage_end":
        receipt = replace(
            receipt,
            calendar=replace(
                calendar, sessions=calendar.sessions[:2], covers_through=NOW - timedelta(seconds=1)
            ),
        )
    elif kind == "bad_source":
        receipt = replace(receipt, source_id=" ")
    elif kind == "bad_hash":
        receipt = replace(receipt, input_hash="not-a-hash")
    elif kind == "bad_timezone":
        receipt = replace(receipt, timezone="not/a/zone")
    else:
        receipt = replace(receipt, timezone="Asia/Shanghai")
    change_receipt(case, monkeypatch, receipt)
    with pytest.raises(sources.SourceRejected):
        proof(case)


@pytest.mark.parametrize(
    "close",
    [
        CREATED,
        BASE + timedelta(hours=15),
        NOW,
        BASE + timedelta(days=3, hours=15),
    ],
)
def test_provider_cannot_select_old_future_or_non_session_close(case, close):
    case.supplied = replace(case.supplied, as_of=close)
    with pytest.raises(sources.SourceRejected, match="COMPARISON_CLOSE_MISMATCH"):
        proof(case)


def test_revalidation_after_next_close_requires_new_proof(case):
    captured = proof(case)
    next_close = case.supplied.calendar.calendar.sessions[2].closes_at
    assert validate(captured, known_at=next_close - timedelta(microseconds=1))
    with pytest.raises(sources.SourceRejected, match="COMPARISON_CLOSE_MISMATCH"):
        validate(captured, known_at=next_close)


def test_no_completed_close_after_creation_is_not_a_zero_return_period(case, monkeypatch):
    case.row.created_at = NOW - timedelta(minutes=1)
    with pytest.raises(sources.SourceRejected, match="COMPARISON_CLOSE_MISMATCH"):
        proof(case)


def test_approved_calendar_retains_holidays_without_inventing_weekdays(case):
    calendar = validate(proof(case))
    assert [item.closes_at.date().day for item in calendar.sessions] == [1, 2, 4]


def test_two_sessions_on_same_trading_date_are_ambiguous_for_daily_reports(case, monkeypatch):
    receipt = case.supplied.calendar
    extra = kernel.Session(BASE + timedelta(hours=16), BASE + timedelta(hours=17))
    sessions = tuple(sorted((*receipt.calendar.sessions, extra), key=lambda item: item.opens_at))
    change_receipt(
        case, monkeypatch, replace(receipt, calendar=replace(receipt.calendar, sessions=sessions))
    )
    with pytest.raises(sources.SourceRejected):
        proof(case)


def test_calendar_has_explicit_10000_session_bound(case, monkeypatch):
    receipt = case.supplied.calendar
    sessions = tuple(
        kernel.Session(BASE + timedelta(days=i, hours=9), BASE + timedelta(days=i, hours=15))
        for i in range(10001)
    )
    change_receipt(
        case,
        monkeypatch,
        replace(
            receipt,
            calendar=replace(
                receipt.calendar, sessions=sessions, covers_through=BASE + timedelta(days=10002)
            ),
        ),
    )
    with pytest.raises(sources.SourceRejected, match="COMPARISON_CALENDAR_TOO_LARGE"):
        proof(case)


@pytest.mark.parametrize(
    "field",
    [
        "contract",
        "identity",
        "receipt",
        "receipt_hash",
        "approval",
        "created_at",
        "as_of",
    ],
)
def test_proof_requires_every_field_and_no_extras(case, field):
    captured = proof(case)
    del captured[field]
    with pytest.raises(sources.SourceRejected):
        validate(captured)
    captured = {**proof(case), "unknown": None}
    with pytest.raises(sources.SourceRejected):
        validate(captured)


@pytest.mark.parametrize(
    "changes",
    [
        {"instrument_id": "TEST:OTHER"},
        {"currency": "USD"},
        {"created_at": CREATED + timedelta(microseconds=1)},
        {"known_at": NOW.replace(tzinfo=None)},
    ],
)
def test_proof_cannot_be_rebound_to_another_account_identity_or_creation(case, changes):
    with pytest.raises(sources.SourceRejected):
        validate(proof(case), **changes)


@pytest.mark.parametrize("target", ["proof_hash", "receipt_hash", "calendar", "approval", "scope"])
def test_tampered_frozen_proof_is_rejected(case, target):
    captured = proof(case)
    if target == "proof_hash":
        captured["receipt_hash"] = "f" * 64
    elif target == "receipt_hash":
        captured["receipt"]["input_hash"] = "f" * 64
    elif target == "calendar":
        captured["receipt"]["calendar"]["sessions"].pop(0)
    elif target == "approval":
        captured["approval"]["normalized_hash"] = "f" * 64
    else:
        captured["identity"]["data_mode"] = "real"
    with pytest.raises(sources.SourceRejected):
        validate(captured)


@pytest.mark.parametrize("value", [True, 0, -1, "1", 1.5, 10**100])
def test_frozen_freshness_requires_bounded_positive_integer_microseconds(case, value):
    captured = proof(case)
    captured["approval"]["max_age"] = {"microseconds": value}
    with pytest.raises(sources.SourceRejected):
        validate(captured)


@pytest.mark.parametrize("kind", ["real", "venue", "status", "currency", "missing", "no_provider"])
def test_load_requires_fixture_identity_and_provider(case, monkeypatch, kind):
    if kind == "real":
        case.row.data_mode = "real"
    elif kind == "venue":
        case.identity.venue = "XSHG"
    elif kind == "status":
        case.identity.verification_status = "verified"
    elif kind == "currency":
        case.identity.currency = "USD"
    elif kind == "missing":
        case.identity = None
    else:
        monkeypatch.setattr(valuation_sources, "PROVIDERS", {})
    with pytest.raises(sources.SourceRejected):
        proof(case)


@pytest.mark.parametrize("value", [None, {}, (), "calendar"])
def test_provider_must_return_existing_input_contract(case, monkeypatch, value):
    monkeypatch.setattr(valuation_sources, "PROVIDERS", {case.row.instrument_id: lambda *_: value})
    with pytest.raises(sources.SourceRejected, match="COMPARISON_INPUT_INVALID"):
        proof(case)


@pytest.mark.parametrize(
    "code", ["VALUATION_PROVIDER_UNAVAILABLE", "VALUATION_PROVIDER_STORAGE_UNAVAILABLE"]
)
def test_provider_errors_are_safely_namespaced(case, monkeypatch, code):
    def unavailable(*_):
        raise valuation_sources.SourceRejected(code)

    monkeypatch.setattr(valuation_sources, "_load", unavailable)
    with pytest.raises(sources.SourceRejected) as error:
        proof(case)
    assert str(error.value) == code.replace("VALUATION_", "COMPARISON_")


def report_inputs(case):
    return {
        "contract": "valuation-input/v1",
        "supplied": replay.encode(case.supplied),
        "registry": [],
        "accepted_prices": [],
        "accepted_actions": None,
        "reasons": [],
    }


def test_point_session_reads_original_calendar_not_current_registry(case, monkeypatch):
    captured = report_inputs(case)
    monkeypatch.setattr(valuation_sources, "PROVIDERS", {})
    monkeypatch.setattr(valuation_sources, "TRUSTED_REGISTRY", ())
    session, timezone = sources.point_session(captured, case.supplied.as_of)
    assert session == case.supplied.calendar.calendar.sessions[1]
    assert timezone == "UTC"
    assert captured == report_inputs(case)


@pytest.mark.parametrize("kind", ["contract", "missing", "as_of", "close", "timezone", "extra"])
def test_point_session_rejects_inconsistent_or_ambiguous_frozen_calendar(case, kind):
    captured = deepcopy(report_inputs(case))
    if kind == "contract":
        captured["contract"] = "valuation-input/v2"
    elif kind == "missing":
        del captured["supplied"]["calendar"]
    elif kind == "as_of":
        captured["supplied"]["as_of"] = replay.encode(NOW)
    elif kind == "close":
        captured["supplied"]["calendar"]["calendar"]["sessions"].pop(1)
    elif kind == "timezone":
        captured["supplied"]["calendar"]["timezone"] = "not/a/zone"
    else:
        captured["supplied"]["calendar"]["unexpected"] = True
    with pytest.raises(sources.SourceRejected, match="COMPARISON_POINT_CALENDAR_INVALID"):
        sources.point_session(captured, case.supplied.as_of)
