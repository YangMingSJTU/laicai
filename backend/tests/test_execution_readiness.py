"""Synthetic source/registry probes: no test grants live-source approval."""

from copy import copy
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import ROUND_DOWN, Decimal, localcontext

import pytest

from laicai.execution import kernel
from laicai.execution import readiness as gate

D = Decimal


def inputs(mode="fixture"):
    venue = "TEST" if mode == "fixture" else "XTEST"
    instrument = venue + ":READINESS"
    sessions = tuple(
        kernel.Session(
            datetime(2026, 1, day, 9, tzinfo=UTC), datetime(2026, 1, day, 15, tzinfo=UTC)
        )
        for day in (8, 9, 12)
    )
    at = sessions[1].closes_at + timedelta(hours=1)
    start, end = sessions[0].opens_at, sessions[-1].closes_at
    request = gate.ReadinessRequest(
        instrument,
        venue,
        "CNY",
        "UTC",
        mode,
        at,
        start,
        sessions[1].closes_at,
        end,
        mode == "fixture",
    )
    proofs = {
        category: gate.Evidence(
            category + "-evidence",
            category + "-source",
            "a" * 64,
            "b" * 64,
            instrument,
            venue,
            "CNY",
            mode,
            start,
            end,
            at - timedelta(minutes=5),
            at - timedelta(minutes=4),
            at - timedelta(minutes=3),
            True,
            "free_automatic",
        )
        for category in gate.CATEGORIES
    }
    calendar = kernel.Calendar(sessions, start, end, at - timedelta(days=2))
    market = gate.MarketEvidence(
        proofs["market"],
        tuple(
            gate.MarketSample(
                session.opens_at,
                session.closes_at,
                D("10"),
                D("10"),
                D("100000"),
                session.closes_at + timedelta(minutes=1),
                session.closes_at + timedelta(minutes=2),
                "tradable",
            )
            for session in sessions[:2]
        ),
        "unadjusted",
        "share",
    )
    dividend = kernel.Dividend(
        "known-dividend",
        instrument,
        "CNY",
        at - timedelta(days=9),
        at - timedelta(days=8),
        at - timedelta(days=7),
        at - timedelta(days=10),
        D("1"),
        D("0.1"),
        D("0.01"),
    )
    split = gate.SplitEvent(
        "known-split", instrument, "CNY", at - timedelta(days=8), at - timedelta(days=10), D("2")
    )
    known_cases = tuple(
        gate.KnownCase(
            kind + "-case",
            proofs["actions"].source_id,
            proofs["actions"].adapter_hash,
            event,
            at - timedelta(days=6),
            at - timedelta(days=5),
        )
        for kind, event in (("cash_dividend", dividend), ("split", split))
    )
    features = tuple(sorted(gate.SUPPORTED_RULE_FEATURES))
    rules = kernel.Rules(
        "CNY",
        D("100"),
        D("0.01"),
        D("0.001"),
        D("0.001"),
        D("1"),
        D("0"),
        D("0.001"),
        D("2"),
        D("0.01"),
        D("0.1"),
        D("100"),
    )
    bundle = gate.EvidenceBundle(
        market,
        gate.CalendarEvidence(proofs["calendar"], calendar, "UTC"),
        gate.ActionEvidence(proofs["actions"], (), known_cases),
        gate.RuleEvidence(proofs["rules"], rules, features, gate.EXECUTION_CODE_HASH),
    )
    approvals = tuple(
        gate.Approval(
            category,
            proof.source_id,
            proof.evidence_hash,
            proof.adapter_hash,
            instrument,
            venue,
            "CNY",
            "UTC",
            mode,
            at - timedelta(days=3),
            start,
            end + timedelta(days=5),
            timedelta(days=4),
            "free_automatic",
            gate.evidence_digest(getattr(bundle, category)),
            ("cash_dividend", "split") if category == "actions" else (),
            features if category == "rules" else (),
        )
        for category, proof in proofs.items()
    )
    expected = tuple(
        gate.KnownCaseApproval(
            case.case_id,
            case.source_id,
            case.adapter_hash,
            kind,
            mode,
            gate.event_digest(case.normalized_event),
            at - timedelta(days=4),
        )
        for kind, case in zip(("cash_dividend", "split"), known_cases, strict=True)
    )
    return request, bundle, gate.TrustedRegistry(approvals, expected)


def codes(result, category=None):
    return {
        reason.code for reason in result.reasons if category is None or reason.category == category
    }


def change_proof(bundle, category, **updates):
    item = getattr(bundle, category)
    return replace(bundle, **{category: replace(item, proof=replace(item.proof, **updates))})


def approve_fixture(registry, bundle):
    """Explicit new synthetic approvals; never used by content-tampering regressions."""
    return replace(
        registry,
        approvals=tuple(
            replace(
                item, normalized_payload_hash=gate.evidence_digest(getattr(bundle, item.category))
            )
            for item in registry.approvals
        ),
    )


def test_explicit_fixture_gate_never_grants_real_capability():
    request, bundle, registry = inputs()
    result = gate.check_readiness(request, bundle, registry)
    assert result.status == "fixture_ready" and result.fixture_data_ready
    assert not result.formal_data_ready
    assert result.reasons == () and all(item.status == "ready" for item in result.capabilities)
    assert result.next_session == bundle.calendar.calendar.sessions[-1]
    assert request.checked_at < result.valid_until <= request.execution_end
    assert "DATA_PREREQUISITES_ONLY_NOT_ACCOUNT_ACTIVATION" in result.limits
    assert "FIXTURE_NEVER_AUTHORIZES_REAL_SIMULATION" in result.limits
    blocked = gate.check_readiness(replace(request, test_scope=False), bundle, registry)
    assert blocked.status == "blocked" and not blocked.fixture_data_ready
    assert "FIXTURE_TEST_SCOPE_REQUIRED" in codes(blocked)


def test_real_requires_an_external_registry_not_self_reported_complete_proofs():
    request, bundle, registry = inputs("real")
    blocked = gate.check_readiness(request, bundle, gate.TrustedRegistry())
    assert blocked.status == "blocked" and not blocked.formal_data_ready
    assert len([reason for reason in blocked.reasons if reason.code == "SOURCE_NOT_APPROVED"]) == 4
    # Synthetic trusted grants exercise the pure branch; no production registry is changed.
    ready = gate.check_readiness(request, bundle, registry)
    assert ready.status == "data_ready" and ready.formal_data_ready and not ready.fixture_data_ready


def test_all_missing_categories_are_reported_without_zero_or_placeholder_evidence():
    request, _, registry = inputs()
    result = gate.check_readiness(request, gate.EvidenceBundle(), registry)
    assert len(result.reasons) == 4
    assert {reason.category for reason in result.reasons} == set(gate.CATEGORIES)
    assert codes(result) == {"EVIDENCE_MISSING"}
    assert all(
        item.evidence_id is None and item.valid_until is None for item in result.capabilities
    )
    assert result.next_session is result.valid_until is None


@pytest.mark.parametrize("category", gate.CATEGORIES)
@pytest.mark.parametrize(
    "field,value,reason",
    [
        ("instrument_id", "TEST:OTHER", "IDENTITY_CURRENCY_OR_MODE_MISMATCH"),
        ("currency", "USD", "IDENTITY_CURRENCY_OR_MODE_MISMATCH"),
        ("data_mode", "real", "IDENTITY_CURRENCY_OR_MODE_MISMATCH"),
        ("evidence_hash", "f" * 64, "SOURCE_NOT_APPROVED"),
        ("adapter_hash", "f" * 64, "SOURCE_NOT_APPROVED"),
        ("complete", False, "COVERAGE_UNPROVEN"),
        ("access_mode", "paid", "FREE_AUTOMATIC_SOURCE_REQUIRED"),
        ("access_mode", "manual", "FREE_AUTOMATIC_SOURCE_REQUIRED"),
    ],
)
def test_approved_hash_does_not_bypass_actual_payload_validation(category, field, value, reason):
    request, bundle, registry = inputs()
    changed = change_proof(bundle, category, **{field: value})
    result = gate.check_readiness(request, changed, registry)
    assert result.status == "blocked" and reason in codes(result, category)


@pytest.mark.parametrize("category", gate.CATEGORIES)
def test_each_category_checks_coverage_time_order_and_freshness(category):
    request, bundle, registry = inputs()
    for change, expected in (
        ({"covered_through": request.history_start}, "COVERAGE_INCOMPLETE"),
        ({"recorded_at": request.checked_at + timedelta(seconds=1)}, "EVIDENCE_TIME_ORDER_INVALID"),
        ({"as_of": request.checked_at - timedelta(days=5)}, "EVIDENCE_STALE"),
    ):
        assert expected in codes(
            gate.check_readiness(request, change_proof(bundle, category, **change), registry),
            category,
        )


def test_approval_scope_expiry_future_review_and_ambiguity_fail_closed():
    request, bundle, registry = inputs()
    index = next(
        index for index, item in enumerate(registry.approvals) if item.category == "market"
    )
    original = registry.approvals[index]
    for change, reason in (
        ({"currency": "USD"}, "APPROVAL_SCOPE_MISMATCH"),
        ({"timezone": "Asia/Shanghai"}, "APPROVAL_SCOPE_MISMATCH"),
        ({"approved_at": request.checked_at + timedelta(seconds=1)}, "APPROVAL_NOT_YET_AVAILABLE"),
        (
            {"valid_through": request.checked_at - timedelta(minutes=1)},
            "APPROVAL_WINDOW_INCOMPLETE",
        ),
        ({"access_mode": "manual"}, "FREE_AUTOMATIC_SOURCE_REQUIRED"),
    ):
        grants = list(registry.approvals)
        grants[index] = replace(original, **change)
        assert reason in codes(
            gate.check_readiness(request, bundle, replace(registry, approvals=tuple(grants)))
        )
    duplicate = replace(registry, approvals=(*registry.approvals, original))
    assert "AMBIGUOUS_APPROVAL" in codes(gate.check_readiness(request, bundle, duplicate))
    other_asset = replace(original, instrument_id="TEST:OTHER")
    assert gate.check_readiness(
        request, bundle, replace(registry, approvals=(*registry.approvals, other_asset))
    ).fixture_data_ready


@pytest.mark.parametrize(
    "field,value,reason",
    [
        ("price_basis", "adjusted", "RAW_PRICE_BASIS_REQUIRED"),
        ("volume_unit", "lot", "SHARE_VOLUME_UNIT_REQUIRED"),
        ("samples", (), "MARKET_SAMPLES_REQUIRED"),
    ],
)
def test_market_units_and_required_data_are_explicit(field, value, reason):
    request, bundle, registry = inputs()
    changed = replace(bundle, market=replace(bundle.market, **{field: value}))
    assert reason in codes(gate.check_readiness(request, changed, registry), "market")


@pytest.mark.parametrize(
    "value", [D("NaN"), D("Infinity"), D("-1"), D("1.0000000000001"), 1000.0, True, None]
)
def test_historical_volume_is_not_fabricated_or_accepted_as_an_unsafe_number(value):
    request, bundle, registry = inputs()
    last = replace(bundle.market.samples[-1], volume=value)
    market = replace(bundle.market, samples=(*bundle.market.samples[:-1], last))
    result = gate.check_readiness(request, replace(bundle, market=market), registry)
    assert result.status == "blocked" and not result.fixture_data_ready
    assert codes(result, "market") & {"INVALID_CATEGORY_INPUT", "MARKET_DATA_MISSING"}


def test_historical_volume_availability_cannot_be_after_the_check_clock():
    request, bundle, registry = inputs()
    last = replace(
        bundle.market.samples[-1], available_at=request.checked_at + timedelta(seconds=1)
    )
    result = gate.check_readiness(
        request,
        replace(bundle, market=replace(bundle.market, samples=(*bundle.market.samples[:-1], last))),
        registry,
    )
    assert "MARKET_TIME_ORDER_INVALID" in codes(result, "market")


def test_calendar_gaps_future_coverage_timezone_and_latest_session_are_checked():
    request, bundle, registry = inputs()
    shortened = replace(bundle.market, samples=bundle.market.samples[-1:])
    assert "MARKET_CALENDAR_GAP_OR_MISMATCH" in codes(
        gate.check_readiness(request, replace(bundle, market=shortened), registry)
    )
    no_future = replace(bundle.calendar.calendar, sessions=bundle.calendar.calendar.sessions[:-1])
    assert "NEXT_EXECUTION_SESSION_MISSING" in codes(
        gate.check_readiness(
            request,
            replace(bundle, calendar=replace(bundle.calendar, calendar=no_future)),
            registry,
        )
    )
    wrong_zone = replace(bundle.calendar, timezone="Asia/Shanghai")
    assert "CALENDAR_TIMEZONE_MISMATCH" in codes(
        gate.check_readiness(request, replace(bundle, calendar=wrong_zone), registry)
    )
    stale_end = replace(request, history_end=bundle.calendar.calendar.sessions[0].closes_at)
    assert "LATEST_COMPLETED_SESSION_MISMATCH" in codes(
        gate.check_readiness(stale_end, bundle, registry)
    )
    malformed = copy(bundle.calendar.calendar)
    object.__setattr__(malformed, "sessions", tuple(reversed(malformed.sessions)))
    assert "INVALID_CATEGORY_INPUT" in codes(
        gate.check_readiness(
            request,
            replace(bundle, calendar=replace(bundle.calendar, calendar=malformed)),
            registry,
        ),
        "calendar",
    )


def test_confirmed_zero_volume_or_suspension_is_not_missing_open_evidence():
    request, bundle, registry = inputs()
    for state in ("zero_volume", "suspended", "price_limit_blocked"):
        last = replace(bundle.market.samples[-1], state=state, open=None, volume=D("0"))
        changed = replace(
            bundle, market=replace(bundle.market, samples=(*bundle.market.samples[:-1], last))
        )
        result = gate.check_readiness(
            request,
            changed,
            approve_fixture(registry, changed),
        )
        assert result.fixture_data_ready, result.reasons
    missing = replace(bundle.market.samples[-1], state="missing", open=None)
    result = gate.check_readiness(
        request,
        replace(
            bundle, market=replace(bundle.market, samples=(*bundle.market.samples[:-1], missing))
        ),
        registry,
    )
    assert "MARKET_DATA_MISSING" in codes(result)


def test_empty_actions_require_independent_coverage_and_known_event_adapter_acceptance():
    request, bundle, registry = inputs()
    assert bundle.actions.events == ()
    assert gate.check_readiness(request, bundle, registry).fixture_data_ready
    no_cases = replace(bundle, actions=replace(bundle.actions, known_cases=()))
    assert "KNOWN_EVENT_ADAPTATION_UNPROVEN" in codes(
        gate.check_readiness(request, no_cases, registry)
    )
    no_reference = replace(registry, known_cases=())
    assert "KNOWN_CASE_NOT_APPROVED" in codes(gate.check_readiness(request, bundle, no_reference))
    incomplete = change_proof(bundle, "actions", complete=False)
    assert "COVERAGE_UNPROVEN" in codes(gate.check_readiness(request, incomplete, registry))


def test_known_case_checks_actual_normalized_fields_adapter_source_mode_and_times():
    request, bundle, registry = inputs()
    case = bundle.actions.known_cases[0]
    for change, code in (
        (
            {"normalized_event": replace(case.normalized_event, gross_per_share=D("2"))},
            "KNOWN_CASE_NORMALIZATION_MISMATCH",
        ),
        ({"source_id": "other"}, "KNOWN_CASE_ADAPTER_MISMATCH"),
        ({"adapter_hash": "f" * 64}, "KNOWN_CASE_ADAPTER_MISMATCH"),
        (
            {"recorded_at": request.checked_at + timedelta(seconds=1)},
            "KNOWN_CASE_NOT_YET_AVAILABLE",
        ),
        (
            {"normalized_event": replace(case.normalized_event, instrument_id="XTEST:OTHER")},
            "KNOWN_CASE_MARKET_MISMATCH",
        ),
    ):
        actions = replace(
            bundle.actions, known_cases=(replace(case, **change), *bundle.actions.known_cases[1:])
        )
        assert code in codes(
            gate.check_readiness(request, replace(bundle, actions=actions), registry)
        )
    refs = tuple(replace(item, data_mode="real") for item in registry.known_cases)
    assert "KNOWN_CASE_NOT_APPROVED" in codes(
        gate.check_readiness(request, bundle, replace(registry, known_cases=refs))
    )


def test_unknown_late_duplicate_or_wrong_currency_company_action_blocks_readiness():
    request, bundle, registry = inputs()
    event = gate.SplitEvent(
        "upcoming-split",
        request.instrument_id,
        request.currency,
        request.execution_end,
        request.checked_at - timedelta(minutes=10),
        D("2"),
    )
    changed = replace(bundle, actions=replace(bundle.actions, events=(event,)))
    assert gate.check_readiness(
        request, changed, approve_fixture(registry, changed)
    ).fixture_data_ready
    unknown = gate.UnsupportedAction(
        "rights",
        request.instrument_id,
        request.currency,
        request.execution_end,
        request.checked_at - timedelta(minutes=10),
        "rights_issue",
    )
    for events, reason in (
        ((unknown,), "ACTION_UNSUPPORTED"),
        ((event, event), "DUPLICATE_ACTION_ID"),
        ((replace(event, currency="USD"),), "ACTION_IDENTITY_MISMATCH"),
        (
            (replace(event, available_at=request.checked_at + timedelta(seconds=1)),),
            "ACTION_NOT_YET_AVAILABLE",
        ),
    ):
        assert reason in codes(
            gate.check_readiness(
                request, replace(bundle, actions=replace(bundle.actions, events=events)), registry
            )
        )


def test_rules_reuse_kernel_validation_and_cannot_claim_unimplemented_market_features():
    request, bundle, registry = inputs()
    corrupt = copy(bundle.rules.rules)
    object.__setattr__(corrupt, "buy_fee_rate", 0.001)
    assert "INVALID_CATEGORY_INPUT" in codes(
        gate.check_readiness(
            request, replace(bundle, rules=replace(bundle.rules, rules=corrupt)), registry
        ),
        "rules",
    )
    rules = replace(bundle.rules, execution_code_hash="0" * 64)
    assert "EXECUTION_VERSION_MISMATCH" in codes(
        gate.check_readiness(request, replace(bundle, rules=rules), registry)
    )
    features = (*bundle.rules.required_features, "t_plus_one_settlement")
    grants = tuple(
        replace(item, required_rule_features=features) if item.category == "rules" else item
        for item in registry.approvals
    )
    result = gate.check_readiness(
        request,
        replace(bundle, rules=replace(bundle.rules, required_features=features)),
        replace(registry, approvals=grants),
    )
    assert "EXECUTION_FEATURE_UNSUPPORTED" in codes(result)


def test_submission_cutoff_comes_from_the_frozen_kernel_rules():
    request, bundle, registry = inputs()
    at = bundle.calendar.calendar.sessions[-1].opens_at - timedelta(minutes=15)
    result = gate.check_readiness(replace(request, checked_at=at), bundle, registry)
    assert "NEXT_SUBMISSION_CUTOFF_MISSED" in codes(result, "rules")
    assert result.status == "blocked"


def test_a_refreshed_proof_does_not_make_old_market_prices_fresh():
    request, bundle, registry = inputs()
    grants = tuple(
        replace(item, max_age=timedelta(minutes=30)) if item.category == "market" else item
        for item in registry.approvals
    )
    result = gate.check_readiness(request, bundle, replace(registry, approvals=grants))
    assert "LATEST_MARKET_DATA_STALE" in codes(result, "market")
    historical_coverage = change_proof(bundle, "market", covered_through=request.history_end)
    fresh = gate.check_readiness(
        request, historical_coverage, approve_fixture(registry, historical_coverage)
    )
    assert fresh.fixture_data_ready and fresh.valid_until > request.checked_at


@pytest.mark.parametrize(
    "change",
    [
        {"checked_at": datetime(2026, 1, 9)},
        {"data_mode": "real"},
        {"timezone": "Unknown/Market"},
        {"currency": "not-currency"},
        {"history_end": datetime(2030, 1, 1, tzinfo=UTC)},
    ],
)
def test_malformed_requests_return_structured_reasons_not_exceptions(change):
    request, bundle, registry = inputs()
    result = gate.check_readiness(replace(request, **change), bundle, registry)
    assert result.status == "blocked" and "INVALID_READINESS_INPUT" in codes(result)
    assert result.checked_at is result.valid_until is None
    assert len(result.capabilities) == 4


def test_check_is_immutable_deterministic_and_independent_of_decimal_context():
    request, bundle, registry = inputs()
    first = gate.check_readiness(request, bundle, registry)
    with localcontext() as context:
        context.prec, context.rounding = 2, ROUND_DOWN
        second = gate.check_readiness(request, bundle, registry)
    assert first == second
    assert bundle.actions.events == () and bundle.market.samples[-1].volume == D("100000")


@pytest.mark.parametrize(
    "change",
    [
        {"lot_size": D("1")},
        {"buy_fee_rate": D("0"), "minimum_fee": D("0")},
        {"tick_size": D("0.001")},
    ],
)
def test_unchanged_approval_cannot_authorize_changed_rules(change):
    request, bundle, registry = inputs()
    rules = replace(bundle.rules, rules=replace(bundle.rules.rules, **change))
    changed = replace(bundle, rules=rules)
    result = gate.check_readiness(request, changed, registry)
    assert codes(result, "rules") == {"APPROVED_PAYLOAD_MISMATCH"}
    assert result.status == "blocked" and not result.fixture_data_ready
    assert changed.rules.proof == bundle.rules.proof
    # The same valid rule values can only pass under a new trusted fixture approval.
    assert gate.check_readiness(
        request, changed, approve_fixture(registry, changed)
    ).fixture_data_ready


def test_coherent_calendar_and_market_deletion_cannot_reuse_original_approvals():
    request, bundle, registry = inputs()
    calendar = replace(bundle.calendar.calendar, sessions=bundle.calendar.calendar.sessions[1:])
    changed = replace(
        bundle,
        calendar=replace(bundle.calendar, calendar=calendar),
        market=replace(bundle.market, samples=bundle.market.samples[1:]),
    )
    result = gate.check_readiness(request, changed, registry)
    assert result.status == "blocked"
    assert codes(result, "calendar") == {"APPROVED_PAYLOAD_MISMATCH"}
    assert codes(result, "market") == {"APPROVED_PAYLOAD_MISMATCH"}


@pytest.mark.parametrize("field,value", [("close", D("11")), ("volume", D("200000"))])
def test_plausible_changed_market_values_cannot_reuse_approved_payload(field, value):
    request, bundle, registry = inputs()
    sample = replace(bundle.market.samples[0], **{field: value})
    changed = replace(
        bundle, market=replace(bundle.market, samples=(sample, *bundle.market.samples[1:]))
    )
    result = gate.check_readiness(request, changed, registry)
    assert codes(result, "market") == {"APPROVED_PAYLOAD_MISMATCH"}
    assert not result.fixture_data_ready


def test_approved_action_set_cannot_omit_a_known_upcoming_event():
    request, bundle, registry = inputs()
    event = gate.SplitEvent(
        "upcoming-split",
        request.instrument_id,
        request.currency,
        request.execution_end,
        request.checked_at - timedelta(minutes=10),
        D("2"),
    )
    approved = replace(bundle, actions=replace(bundle.actions, events=(event,)))
    registry = approve_fixture(registry, approved)
    assert gate.check_readiness(request, approved, registry).fixture_data_ready
    result = gate.check_readiness(request, bundle, registry)
    assert codes(result, "actions") == {"APPROVED_PAYLOAD_MISMATCH"}
    assert result.status == "blocked"


@pytest.mark.parametrize("category", gate.CATEGORIES)
def test_proof_metadata_is_part_of_the_approved_normalized_payload(category):
    request, bundle, registry = inputs()
    proof = getattr(bundle, category).proof
    changed = change_proof(bundle, category, covered_from=proof.covered_from - timedelta(days=1))
    result = gate.check_readiness(request, changed, registry)
    assert codes(result, category) == {"APPROVED_PAYLOAD_MISMATCH"}
    assert result.status == "blocked"


def test_known_case_cannot_postdate_its_enclosing_snapshot_even_if_reapproved():
    request, bundle, registry = inputs()
    case = replace(
        bundle.actions.known_cases[0],
        recorded_at=bundle.actions.proof.recorded_at + timedelta(seconds=1),
    )
    changed = replace(
        bundle, actions=replace(bundle.actions, known_cases=(case, *bundle.actions.known_cases[1:]))
    )
    result = gate.check_readiness(request, changed, approve_fixture(registry, changed))
    assert "KNOWN_CASE_OUTSIDE_EVIDENCE" in codes(result, "actions")
    assert "APPROVED_PAYLOAD_MISMATCH" not in codes(result)
    assert result.status == "blocked"


@pytest.mark.parametrize("value", [None, "", "not-a-sha256"])
def test_missing_or_invalid_trusted_payload_digest_is_not_self_approved(value):
    request, bundle, registry = inputs()
    grants = tuple(replace(item, normalized_payload_hash=value) for item in registry.approvals)
    result = gate.check_readiness(request, bundle, replace(registry, approvals=grants))
    assert result.status == "blocked"
    assert all(item.status == "blocked" for item in result.capabilities)
    assert codes(result) == {"INVALID_CATEGORY_INPUT"}


def test_normalized_evidence_digest_is_stable_and_does_not_depend_on_decimal_context():
    _, bundle, _ = inputs()
    before = tuple(gate.evidence_digest(getattr(bundle, category)) for category in gate.CATEGORIES)
    with localcontext() as context:
        context.prec, context.rounding = 2, ROUND_DOWN
        after = tuple(
            gate.evidence_digest(getattr(bundle, category)) for category in gate.CATEGORIES
        )
    assert before == after and len(set(before)) == 4
