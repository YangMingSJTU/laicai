"""Synthetic pure admission; no source IO, database, approval or running service."""

from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from resume_fixtures import fixture_inputs

from laicai.execution import accounts, creation_contract, readiness, replay
from laicai.execution import creation_service as service
from laicai.market.models import Instrument
from laicai.research.strategies.models import StrategyRelease
from laicai.research.strategies.service import templates

AT = datetime(2026, 10, 25, 16, tzinfo=UTC)
RELEASE = "08df34b3-f5e7-4f45-9d79-1209c908648a"


def inputs(**changes):
    return creation_contract.admit_input(
        {
            "scope": "fixture",
            "release_id": RELEASE,
            "name": "独立实验",
            "initial_cash": "100000.00",
            "execution_profile_id": creation_contract.PROFILE_ID,
            **changes,
        }
    )


@pytest.fixture
def prepared(monkeypatch):
    config = deepcopy(templates()[0]["default_config"])
    config.update(instrument_ids=["TEST:CREATION"], minimum_history=2)
    release = StrategyRelease(
        id=RELEASE,
        version=1,
        config=config,
        config_hash=accounts.config_digest(config),
        code_hash=service.registry.CODE_HASH,
        published_at=AT - timedelta(days=1),
    )
    identity = Instrument(
        id="TEST:CREATION",
        symbol="CREATION",
        venue="TEST",
        name="Synthetic creation",
        asset_type="etf",
        currency="CNY",
        timezone="UTC",
        verification_status="fixture",
        capabilities={},
    )
    request, bundle, registry = fixture_inputs(identity.id, now=AT)
    state = SimpleNamespace(
        release=release,
        identity=identity,
        request=request,
        bundle=bundle,
        registry=registry,
        loads=0,
    )

    def load(*args):
        state.loads += 1
        return state.request, state.bundle

    monkeypatch.setattr(service, "_load", load)
    monkeypatch.setattr(service.subjects, "require_subject", lambda *a, **k: state.identity)
    monkeypatch.setattr(service.readiness_service, "READINESS_PROVIDERS", {identity.id: object()})
    monkeypatch.setattr(service.readiness_service, "TRUSTED_REGISTRY", registry)
    state.session = SimpleNamespace(scalar=lambda query: state.release)
    return state


def check(prepared, value=None, **kwargs):
    return service.prepare(prepared.session, value or inputs(), now=AT, **kwargs)


def test_complete_test_evidence_builds_server_rules_and_future_opportunity(prepared):
    result = check(prepared)
    preview = result.preview
    assert preview["status"] == "ready" and preview["creation_allowed"] is True
    assert preview["request"] == inputs().model_dump()
    assert preview["request"]["initial_cash"] == "100000.00"
    assert preview["execution"]["rules"] == replay.encode(prepared.bundle.rules.rules)
    assert preview["execution"]["first_decision"]["closes_at"] > replay.encode(AT)
    assert preview["check_id"] == replay.digest(result.proof)
    assert preview["reasons"] == [] and prepared.loads == 1
    assert "samples" not in str(preview) and "known_cases" not in str(preview)


def test_fresh_clock_does_not_change_the_original_selection_hash(prepared):
    first = check(prepared)
    later = service.prepare(prepared.session, inputs(), now=AT + timedelta(seconds=1))
    assert later.preview["checked_at"] != first.preview["checked_at"]
    assert later.preview["check_id"] == first.preview["check_id"]


@pytest.mark.parametrize(
    "change",
    [
        {"name": "另一个实验"},
        {"initial_cash": "200000"},
    ],
)
def test_check_binds_all_user_creation_configuration(prepared, change):
    assert (
        check(prepared, inputs(**change)).preview["check_id"] != check(prepared).preview["check_id"]
    )


def test_no_provider_is_blocked_without_loading_or_creating(prepared, monkeypatch):
    monkeypatch.setattr(service.readiness_service, "READINESS_PROVIDERS", {})
    result = check(prepared)
    assert result.preview["status"] == "blocked"
    assert result.preview["execution"] is result.preview["valid_until"] is None
    assert result.preview["check_id"] is None
    assert len(result.preview["reasons"]) == 4 and prepared.loads == 0


def test_unapproved_complete_provider_cannot_approve_itself(prepared, monkeypatch):
    monkeypatch.setattr(service.readiness_service, "TRUSTED_REGISTRY", readiness.TrustedRegistry())
    result = check(prepared)
    assert result.preview["creation_allowed"] is False
    assert result.preview["check_id"] is None
    assert result.preview["execution"] is None


def test_provider_registry_change_cannot_approve_its_own_response(prepared, monkeypatch):
    monkeypatch.setattr(service.readiness_service, "TRUSTED_REGISTRY", readiness.TrustedRegistry())

    def self_approving_loader(*args):
        monkeypatch.setattr(service.readiness_service, "TRUSTED_REGISTRY", prepared.registry)
        return prepared.request, prepared.bundle

    monkeypatch.setattr(service, "_load", self_approving_loader)
    assert check(prepared).preview["creation_allowed"] is False


@pytest.mark.parametrize(
    "field,value",
    [
        ("instrument_id", "TEST:FOREIGN"),
        ("data_mode", "real"),
        ("test_scope", False),
        ("currency", "USD"),
        ("timezone", "Asia/Shanghai"),
    ],
)
def test_provider_cannot_replace_subject_or_scope(prepared, field, value):
    prepared.request = replace(prepared.request, **{field: value})
    with pytest.raises(accounts.AccountConflict, match="CREATION_PROVIDER_IDENTITY_MISMATCH"):
        check(prepared)


def test_real_identity_never_borrows_test_ready_proof(prepared, monkeypatch):
    prepared.identity.id = "XSHG:510300"
    prepared.identity.venue = "XSHG"
    prepared.identity.verification_status = "verified"
    prepared.identity.capabilities = {"simulation": {"status": "available"}}
    monkeypatch.setattr(
        service.readiness_service, "READINESS_PROVIDERS", {prepared.identity.id: object()}
    )
    with pytest.raises(accounts.AccountConflict, match="CREATION_PROVIDER_IDENTITY_MISMATCH"):
        check(prepared, inputs(scope="real"))


def test_bad_current_release_never_returns_older_or_repaired_config(prepared):
    prepared.release.config["name"] = "changed-without-seal"
    with pytest.raises(accounts.AccountConflict, match="FROZEN_RELEASE_MISMATCH"):
        check(prepared)


def test_capital_below_one_lot_is_blocked_without_an_order_or_future_price(prepared):
    result = check(prepared, inputs(initial_cash="0.01"))
    assert result.preview["creation_allowed"] is False
    assert result.preview["reasons"] == [
        {"category": "creation", "code": "CREATION_CAPITAL_BELOW_LOT"}
    ]


def test_capital_buffer_is_checked_before_returning_creation_allowed(prepared):
    prepared.bundle = replace(
        prepared.bundle,
        rules=replace(
            prepared.bundle.rules,
            rules=replace(prepared.bundle.rules.rules, cash_buffer=Decimal("1")),
        ),
    )
    result = check(prepared, inputs(initial_cash="0.01"))
    assert result.preview["creation_allowed"] is False


def test_historical_volume_budget_below_one_lot_is_a_separate_block(prepared, monkeypatch):
    from resume_fixtures import approve_fixture

    market = prepared.bundle.market
    prepared.bundle = replace(
        prepared.bundle,
        market=replace(
            market,
            samples=(
                *market.samples[:-1],
                replace(market.samples[-1], volume=Decimal("1")),
            ),
        ),
    )
    registry = approve_fixture(prepared.registry, prepared.bundle)
    monkeypatch.setattr(service.readiness_service, "TRUSTED_REGISTRY", registry)
    result = check(prepared)
    assert result.preview["reasons"] == [
        {"category": "creation", "code": "CREATION_HISTORICAL_VOLUME_BELOW_LOT"}
    ]
    assert result.preview["check_id"] is None


def test_one_lot_requires_its_fee_and_accepts_the_exact_cost_boundary(prepared):
    # This explicit fixture is 100 shares * 10 yuan, plus 0.1% buy commission.
    assert check(prepared, inputs(initial_cash="1000")).preview["reasons"] == [
        {"category": "creation", "code": "CREATION_CAPITAL_BELOW_LOT"}
    ]
    assert check(prepared, inputs(initial_cash="1001")).preview["creation_allowed"] is True


def test_execution_profile_is_exactly_the_declared_server_profile(prepared):
    result = check(prepared)
    assert result.preview["execution"]["id"] == "daily-next-open-eod/v1"
    assert result.preview["execution"]["matching"] == "next_open_eod"
    assert result.preview["execution"]["benchmark"] == "independent_buy_and_hold"
