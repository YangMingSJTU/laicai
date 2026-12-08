"""Pure resume-boundary probes; injected approvals never authorize live data."""

from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from resume_fixtures import approve_fixture, fixture_inputs

from laicai.execution import kernel, readiness, replay, resume_gate
from laicai.market.models import DataSnapshot


def context(request, bundle):
    account = kernel.Account(
        "resume-account",
        request.currency,
        Decimal("100000"),
        request.checked_at - timedelta(days=1),
        desired_state="paused",
    )
    config = {
        "name": "Resume fixture",
        "hypothesis": "Synthetic boundary only",
        "algorithm_id": "dual-ma",
        "instrument_ids": [request.instrument_id],
        "parameters": {"short_window": 2, "long_window": 3},
        "minimum_history": 3,
    }
    binding = {
        "rules": replay.encode(bundle.rules.rules),
        "config": config,
        "data_mode": request.data_mode,
        "instrument_id": request.instrument_id,
        "currency": request.currency,
        "initial_state": "paused",
        "subject": {
            "id": request.instrument_id,
            "venue": request.venue,
            "currency": request.currency,
            "timezone": request.timezone,
            "data_mode": request.data_mode,
        },
    }
    row = SimpleNamespace(
        id=account.account_id,
        release_id="fixture-release",
        instrument_id=request.instrument_id,
        currency=request.currency,
        data_mode="fixture",
        initial_cash=account.initial_cash,
        created_at=account.created_at,
        binding=binding,
        binding_hash=replay.digest(binding),
        revision=4,
        state_hash=replay.account_hash(account),
        projection={},
        archived=False,
    )
    identity = SimpleNamespace(
        id=row.instrument_id,
        venue="TEST",
        currency=row.currency,
        timezone=request.timezone,
        verification_status="fixture",
    )
    engine = SimpleNamespace(url=SimpleNamespace(database="laicai_test_resume"))
    session = SimpleNamespace(
        get_bind=lambda: SimpleNamespace(engine=engine),
        scalar=lambda query: "laicai_test_resume",
        get=lambda model, key: identity,
    )
    return session, row, account


@pytest.fixture
def setup(monkeypatch):
    request, bundle, registry = fixture_inputs()
    session, row, account = context(request, bundle)
    supplied = SimpleNamespace(request=request, bundle=bundle)
    monkeypatch.setattr(resume_gate, "TRUSTED_REGISTRY", registry)
    monkeypatch.setattr(
        resume_gate,
        "PROVIDERS",
        {row.instrument_id: lambda *args: (supplied.request, supplied.bundle)},
    )
    monkeypatch.setattr(resume_gate, "_load_provider", lambda s, r, n, p: p(s, r, n))
    return SimpleNamespace(
        session=session,
        row=row,
        account=account,
        supplied=supplied,
        registry=registry,
        now=request.checked_at,
    )


def evaluate(test):
    return resume_gate.evaluate(test.session, test.row, test.account, test.now)


def install_bundle(test, monkeypatch, bundle, *, approve=True):
    test.supplied.bundle = bundle
    if approve:
        monkeypatch.setattr(resume_gate, "TRUSTED_REGISTRY", approve_fixture(test.registry, bundle))


def submission(test, monkeypatch):
    proof = evaluate(test)
    test.account = replace(test.account, desired_state="running")
    test.row.state_hash = replay.account_hash(test.account)
    test.now = replay._timestamp(proof["decision"]["window_start"])
    req, bundle, registry = fixture_inputs(
        test.row.instrument_id,
        now=test.now,
        rules=test.supplied.bundle.rules.rules,
        calendar=test.supplied.bundle.calendar.calendar,
    )
    test.supplied.request, test.supplied.bundle, test.registry = req, bundle, registry
    monkeypatch.setattr(resume_gate, "TRUSTED_REGISTRY", registry)
    test.snapshot = SimpleNamespace(
        id="fixture-snapshot",
        instrument_id=test.row.instrument_id,
        data_mode="fixture",
        decision_date=req.history_end.date(),
        cutoff=test.now,
        quality={"status": "valid"},
    )
    test.bars = [
        (
            index,
            SimpleNamespace(
                instrument_id=test.row.instrument_id,
                data_mode="fixture",
                currency=test.row.currency,
                price_basis="unadjusted",
                volume_unit="share",
                trading_date=sample.closes_at.date(),
                completed_at=sample.closes_at,
                received_at=sample.recorded_at,
                source_published_at=sample.available_at,
                open=sample.open,
                close=sample.close,
                volume=sample.volume,
            ),
        )
        for index, sample in enumerate(bundle.market.samples)
    ]
    prior_get = test.session.get
    test.session.get = lambda model, key: (
        test.snapshot if model is DataSnapshot else prior_get(model, key)
    )
    test.session.execute = lambda query: SimpleNamespace(all=lambda: test.bars)
    return proof["decision"]


def evaluate_submission(test, window):
    return resume_gate.evaluate_submission(
        test.session, test.row, test.account, test.now, window, snapshot_id="fixture-snapshot"
    )


def test_explicit_fixture_proof_binds_complete_state_policy_and_original_future_window(setup):
    proof = evaluate(setup)
    assert proof["contract"] == "account-resume/v1"
    assert proof["account_id"] == setup.row.id
    assert proof["revision"] == 4
    assert proof["state_hash"] == replay.account_hash(setup.account)
    assert proof["binding_hash"] == setup.row.binding_hash
    assert proof["calendar"] == replay.encode(setup.supplied.bundle.calendar.calendar)
    assert proof["registry_hash"] == replay.digest(resume_gate.registry_payload(setup.registry))
    assert set(proof["evidence_hashes"]) == set(readiness.CATEGORIES)
    for category in readiness.CATEGORIES:
        assert proof["evidence_hashes"][category] == readiness.evidence_digest(
            getattr(setup.supplied.bundle, category)
        )
    window = {key: replay._timestamp(value) for key, value in proof["decision"].items()}
    assert window["closes_at"] > setup.now
    assert window["window_start"] == window["closes_at"] + timedelta(minutes=30)
    assert window["window_end"] == window["closes_at"] + timedelta(minutes=360)
    assert (
        kernel.next_legal_session(
            window["closes_at"], setup.supplied.bundle.calendar.calendar
        ).opens_at
        == window["opens_at"]
    )
    assert replay.encode(proof) == proof


def test_registry_freshness_hash_preserves_microseconds_without_float_rounding(setup):
    modified = replace(setup.registry.approvals[0], max_age=timedelta(days=1, microseconds=1))
    assert resume_gate.registry_payload(modified)["max_age"] == {"microseconds": 86400000001}
    assert replay.digest(resume_gate.registry_payload(modified)) != replay.digest(
        resume_gate.registry_payload(replace(modified, max_age=timedelta(days=1)))
    )


def test_empty_default_provider_does_not_guess_calendar_or_worker_coverage(setup, monkeypatch):
    monkeypatch.setattr(resume_gate, "PROVIDERS", {})
    with pytest.raises(resume_gate.ResumeRejected, match="EVIDENCE_MISSING"):
        evaluate(setup)


def test_complete_self_attested_proofs_cannot_approve_themselves(setup, monkeypatch):
    monkeypatch.setattr(resume_gate, "TRUSTED_REGISTRY", readiness.TrustedRegistry())
    with pytest.raises(resume_gate.ResumeRejected, match="READINESS_BLOCKED"):
        evaluate(setup)


def test_provider_cannot_replace_trusted_registry_during_load(setup, monkeypatch):
    def supply(*args):
        monkeypatch.setattr(resume_gate, "TRUSTED_REGISTRY", setup.registry)
        return setup.supplied.request, setup.supplied.bundle

    monkeypatch.setattr(resume_gate, "TRUSTED_REGISTRY", readiness.TrustedRegistry())
    monkeypatch.setattr(resume_gate, "PROVIDERS", {setup.row.instrument_id: supply})
    with pytest.raises(resume_gate.ResumeRejected, match="READINESS_BLOCKED"):
        evaluate(setup)


@pytest.mark.parametrize("category", readiness.CATEGORIES)
def test_each_category_is_mandatory(setup, category):
    setup.supplied.bundle = replace(setup.supplied.bundle, **{category: None})
    with pytest.raises(resume_gate.ResumeRejected, match="READINESS_BLOCKED"):
        evaluate(setup)


@pytest.mark.parametrize(
    "field,value",
    [
        ("instrument_id", "TEST:OTHER"),
        ("venue", "XSHG"),
        ("currency", "USD"),
        ("timezone", "Asia/Shanghai"),
        ("data_mode", "real"),
        ("test_scope", False),
        ("test_scope", 1),
    ],
)
def test_provider_request_cannot_change_identity_or_fixture_scope(setup, field, value):
    setup.supplied.request = replace(setup.supplied.request, **{field: value})
    with pytest.raises(resume_gate.ResumeRejected, match="IDENTITY_MISMATCH"):
        evaluate(setup)


def test_provider_checked_at_is_overwritten_by_server_clock(setup):
    setup.supplied.request = replace(
        setup.supplied.request, checked_at=setup.now - timedelta(days=30)
    )
    assert evaluate(setup)["checked_at"] == replay.encode(setup.now)


@pytest.mark.parametrize("category", readiness.CATEGORIES)
def test_changed_payload_needs_independent_new_approval(setup, category):
    item = getattr(setup.supplied.bundle, category)
    setup.supplied.bundle = replace(
        setup.supplied.bundle,
        **{category: replace(item, proof=replace(item.proof, evidence_id="changed"))},
    )
    with pytest.raises(resume_gate.ResumeRejected, match="READINESS_BLOCKED"):
        evaluate(setup)


@pytest.mark.parametrize("state", ["running", "stopped"])
def test_only_paused_accounts_can_resume(setup, state):
    setup.account = replace(setup.account, desired_state=state)
    with pytest.raises(resume_gate.ResumeRejected, match="STATE_INVALID"):
        evaluate(setup)


def test_archived_account_cannot_resume(setup):
    setup.row.archived = True
    with pytest.raises(resume_gate.ResumeRejected, match="STATE_INVALID"):
        evaluate(setup)


def test_account_state_hash_mismatch_rejected_before_provider(setup):
    setup.row.state_hash = "a" * 64
    with pytest.raises(resume_gate.ResumeRejected, match="BINDING_INVALID"):
        evaluate(setup)


@pytest.mark.parametrize("status", ["accepted", "pending"])
def test_existing_execution_opportunity_must_settle_before_resume(setup, status):
    request = kernel.Request(
        "old-order",
        "old-intent",
        setup.row.instrument_id,
        "buy",
        Decimal("100"),
        Decimal("2000"),
        setup.now,
        setup.now,
        setup.now,
        Decimal("10000"),
        setup.now,
        setup.now,
    )
    order = kernel.Order(
        request,
        setup.supplied.bundle.rules.rules,
        setup.supplied.bundle.calendar.calendar.sessions[-1],
        Decimal("1000"),
        status=status,
    )
    setup.account = replace(setup.account, orders=(order,))
    setup.row.state_hash = replay.account_hash(setup.account)
    with pytest.raises(resume_gate.ResumeRejected, match="UNSETTLED"):
        evaluate(setup)


def test_approved_but_changed_rules_cannot_replace_frozen_account_rules(setup, monkeypatch):
    old = setup.supplied.bundle.rules
    install_bundle(
        setup,
        monkeypatch,
        replace(
            setup.supplied.bundle,
            rules=replace(old, rules=replace(old.rules, minimum_fee=Decimal("5"))),
        ),
    )
    with pytest.raises(resume_gate.ResumeRejected, match="RULES_CHANGED"):
        evaluate(setup)


def test_equal_expiry_is_rejected_even_if_pure_readiness_reports_ready(setup, monkeypatch):
    item = setup.registry.approvals[0]
    duration = setup.now - getattr(setup.supplied.bundle, item.category).proof.as_of
    # Calendar, not market, avoids market's separate latest-close freshness bound.
    approvals = tuple(
        replace(item, max_age=duration) if item.category == "calendar" else item
        for item in setup.registry.approvals
    )
    monkeypatch.setattr(
        resume_gate, "TRUSTED_REGISTRY", replace(setup.registry, approvals=approvals)
    )
    with pytest.raises(resume_gate.ResumeRejected, match="EVIDENCE_EXPIRED"):
        evaluate(setup)


def test_resume_does_not_require_current_evidence_to_survive_entire_future_wait(setup, monkeypatch):
    approvals = tuple(
        replace(item, max_age=timedelta(hours=2)) for item in setup.registry.approvals
    )
    monkeypatch.setattr(
        resume_gate, "TRUSTED_REGISTRY", replace(setup.registry, approvals=approvals)
    )
    proof = evaluate(setup)
    assert replay._timestamp(proof["valid_until"]) < replay._timestamp(
        proof["decision"]["window_start"]
    )


def test_calendar_must_cover_execution_close_not_only_next_decision(setup):
    calendar = setup.supplied.bundle.calendar.calendar
    future = next(item for item in calendar.sessions if item.closes_at > setup.now)
    setup.supplied.request = replace(setup.supplied.request, execution_end=future.closes_at)
    with pytest.raises(resume_gate.ResumeRejected, match="EXECUTION_COVERAGE_INCOMPLETE"):
        evaluate(setup)


def test_no_later_open_is_substituted_for_too_close_original_opportunity(setup, monkeypatch):
    calendar = setup.supplied.bundle.calendar.calendar
    first_future = next(item for item in calendar.sessions if item.closes_at > setup.now)
    too_close = kernel.Session(
        first_future.closes_at + timedelta(minutes=35), first_future.closes_at + timedelta(hours=1)
    )
    calendar = replace(
        calendar, sessions=(*calendar.sessions[:-1], too_close, calendar.sessions[-1])
    )
    install_bundle(
        setup,
        monkeypatch,
        replace(
            setup.supplied.bundle,
            calendar=replace(setup.supplied.bundle.calendar, calendar=calendar),
        ),
    )
    with pytest.raises(resume_gate.ResumeRejected, match="WINDOW_EMPTY"):
        evaluate(setup)


@pytest.mark.parametrize("kind", ["dividend", "split"])
def test_existing_position_with_unaccounted_action_rejects(setup, monkeypatch, kind):
    event = kernel.Event(
        "position",
        "fill",
        setup.now - timedelta(hours=1),
        setup.now - timedelta(hours=1),
        instrument_id=setup.row.instrument_id,
        quantity=Decimal("100"),
        cost=Decimal("1000"),
    )
    setup.account = replace(setup.account, events=(event,))
    setup.row.state_hash = replay.account_hash(setup.account)
    action = (
        kernel.Dividend(
            "event",
            setup.row.instrument_id,
            "CNY",
            setup.now,
            setup.now + timedelta(days=2),
            setup.now + timedelta(days=3),
            setup.now - timedelta(days=1),
            Decimal("1"),
            Decimal("0"),
            Decimal("0.01"),
        )
        if kind == "dividend"
        else readiness.SplitEvent(
            "event",
            setup.row.instrument_id,
            "CNY",
            setup.now,
            setup.now - timedelta(days=1),
            Decimal("2"),
        )
    )
    install_bundle(
        setup,
        monkeypatch,
        replace(
            setup.supplied.bundle, actions=replace(setup.supplied.bundle.actions, events=(action,))
        ),
    )
    with pytest.raises(resume_gate.ResumeRejected, match="CORPORATE_ACTION_UNACCOUNTED"):
        evaluate(setup)


def test_submission_rechecks_new_evidence_for_exact_registered_window(setup, monkeypatch):
    window = submission(setup, monkeypatch)
    result = evaluate_submission(setup, window)
    assert result["decision"] == window
    assert result["checked_at"] == replay.encode(setup.now)


@pytest.mark.parametrize("boundary", ["before_start", "at_end", "after_end"])
def test_submission_window_end_is_exclusive_and_never_rolls_forward(setup, monkeypatch, boundary):
    window = submission(setup, monkeypatch)
    setup.now = (
        replay._timestamp(window["window_start"]) - timedelta(microseconds=1)
        if boundary == "before_start"
        else replay._timestamp(window["window_end"])
        + (timedelta(microseconds=1) if boundary == "after_end" else timedelta())
    )
    with pytest.raises(resume_gate.ResumeRejected, match="WINDOW_EXPIRED"):
        evaluate_submission(setup, window)


@pytest.mark.parametrize("change", ["extra", "missing", "changed", "none"])
def test_submission_window_is_strict_and_cannot_be_substituted(setup, monkeypatch, change):
    window = deepcopy(submission(setup, monkeypatch))
    if change == "extra":
        window["approved"] = True
    elif change == "missing":
        del window["opens_at"]
    elif change == "changed":
        window["opens_at"] = replay.encode(
            replay._timestamp(window["opens_at"]) + timedelta(days=1)
        )
    else:
        window = None
    with pytest.raises(resume_gate.ResumeRejected, match="WINDOW_(INVALID|CHANGED)"):
        evaluate_submission(setup, window)


def test_stale_pre_resume_evidence_cannot_authorize_later_submission(setup, monkeypatch):
    old = setup.supplied.request, setup.supplied.bundle, setup.registry
    window = submission(setup, monkeypatch)
    setup.supplied.request, setup.supplied.bundle, setup.registry = old
    monkeypatch.setattr(resume_gate, "TRUSTED_REGISTRY", setup.registry)
    with pytest.raises(resume_gate.ResumeRejected, match="READINESS_BLOCKED"):
        evaluate_submission(setup, window)


@pytest.mark.parametrize(
    "field,value",
    [
        ("close", Decimal("11")),
        ("open", Decimal("11")),
        ("volume", Decimal("1")),
        ("instrument_id", "TEST:OTHER"),
        ("data_mode", "real"),
        ("currency", "USD"),
        ("price_basis", "adjusted"),
        ("volume_unit", "lot"),
    ],
)
def test_submission_rejects_different_snapshot_values(setup, monkeypatch, field, value):
    window = submission(setup, monkeypatch)
    setattr(setup.bars[-1][1], field, value)
    with pytest.raises(resume_gate.ResumeRejected, match="SNAPSHOT_MARKET_MISMATCH"):
        evaluate_submission(setup, window)


@pytest.mark.parametrize("field", ["completed_at", "received_at", "source_published_at"])
def test_submission_rejects_different_snapshot_timestamps(setup, monkeypatch, field):
    window = submission(setup, monkeypatch)
    bar = setup.bars[-1][1]
    setattr(bar, field, getattr(bar, field) + timedelta(microseconds=1))
    with pytest.raises(resume_gate.ResumeRejected, match="SNAPSHOT_MARKET_MISMATCH"):
        evaluate_submission(setup, window)


@pytest.mark.parametrize(
    "change", ["missing_current_close", "missing_old_close", "extra", "order_gap"]
)
def test_submission_requires_all_and_only_approved_ordered_bars(setup, monkeypatch, change):
    window = submission(setup, monkeypatch)
    if change == "missing_current_close":
        setup.bars.pop()
    elif change == "missing_old_close":
        setup.bars.pop(0)
    elif change == "extra":
        setup.bars.append(setup.bars[-1])
    else:
        setup.bars[0] = (2, setup.bars[0][1])
    with pytest.raises(resume_gate.ResumeRejected, match="SNAPSHOT_MARKET_MISMATCH"):
        evaluate_submission(setup, window)


@pytest.mark.parametrize(
    "change", ["old_date", "old_cutoff", "future_cutoff", "missing", "invalid"]
)
def test_submission_rejects_old_future_or_invalid_snapshot(setup, monkeypatch, change):
    window = submission(setup, monkeypatch)
    if change == "old_date":
        setup.snapshot.decision_date -= timedelta(days=1)
    elif change == "old_cutoff":
        setup.snapshot.cutoff = replay._timestamp(window["closes_at"]) - timedelta(microseconds=1)
    elif change == "future_cutoff":
        setup.snapshot.cutoff = setup.now + timedelta(microseconds=1)
    elif change == "invalid":
        setup.snapshot.quality = {"status": "invalid"}
    else:
        setup.snapshot = None
    with pytest.raises(resume_gate.ResumeRejected, match="SNAPSHOT_WINDOW_MISMATCH"):
        evaluate_submission(setup, window)


def test_submission_cannot_omit_required_snapshot_binding(setup, monkeypatch):
    window = submission(setup, monkeypatch)
    with pytest.raises(resume_gate.ResumeRejected, match="SNAPSHOT_REQUIRED"):
        resume_gate.evaluate_submission(
            setup.session, setup.row, setup.account, setup.now, window, snapshot_id=None
        )
    with pytest.raises(TypeError, match="snapshot_id"):
        resume_gate.evaluate_submission(setup.session, setup.row, setup.account, setup.now, window)


@pytest.mark.parametrize("database", ["laicai", "laicai_testing", "testdata"])
def test_fixture_requires_separate_test_database_segment(setup, database):
    setup.session.get_bind().engine.url.database = database
    setup.session.scalar = lambda query: database
    with pytest.raises(resume_gate.ResumeRejected, match="TEST_DATABASE_REQUIRED"):
        evaluate(setup)


def test_configured_database_must_equal_actual_connected_database(setup):
    setup.session.scalar = lambda query: "laicai_test_other"
    with pytest.raises(resume_gate.ResumeRejected, match="TEST_DATABASE_REQUIRED"):
        evaluate(setup)


@pytest.mark.parametrize(
    "field,value",
    [
        ("verification_status", "verified"),
        ("venue", "XSHG"),
        ("currency", "USD"),
    ],
)
def test_actual_identity_must_be_bound_test_fixture(setup, field, value):
    setattr(setup.session.get(None, None), field, value)
    with pytest.raises(resume_gate.ResumeRejected, match="FIXTURE_IDENTITY_REQUIRED"):
        evaluate(setup)


@pytest.mark.parametrize("change", ["real_id", "real_mode", "mixed_config"])
def test_no_real_or_mixed_fixture_scope_can_resume(setup, change):
    if change == "real_id":
        setup.row.instrument_id = "XSHG:510300"
    elif change == "real_mode":
        setup.row.data_mode = "real"
    else:
        setup.row.binding["config"]["instrument_ids"] = ["TEST:OTHER"]
    with pytest.raises(
        resume_gate.ResumeRejected,
        match="RESUME_ACCOUNT_BINDING_INVALID"
        if change == "mixed_config"
        else "SIMULATION_MODE_IDENTITY_MISMATCH",
    ):
        evaluate(setup)


@pytest.mark.parametrize("supplied", [None, {}, [], (None, None), ("approved", True, {})])
def test_provider_shape_is_not_a_self_attestation(setup, monkeypatch, supplied):
    monkeypatch.setattr(resume_gate, "PROVIDERS", {setup.row.instrument_id: lambda *args: supplied})
    with pytest.raises(resume_gate.ResumeRejected, match="PROVIDER_INPUT_INVALID"):
        evaluate(setup)


def test_strategy_minimum_history_is_required_before_resume(setup):
    setup.row.binding["config"]["minimum_history"] = len(setup.supplied.bundle.market.samples) + 1
    with pytest.raises(resume_gate.ResumeRejected, match="HISTORY_INSUFFICIENT"):
        evaluate(setup)
