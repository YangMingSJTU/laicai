"""Finite pure contract checks; no PG, service, Worker or wallclock patch."""

import ast
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import domain_export_acceptance_inputs as inputs
import pytest
from resume_fixtures import fixture_rules

from laicai.execution import kernel, readiness, replay, valuation, valuation_sources
from laicai.research.predictions import engine as prediction_kernel
from laicai.research.predictions.schemas import PredictionTarget

TOKEN = "a" * 32
ANCHOR = datetime(2026, 10, 27, 8, tzinfo=UTC)


def identity():
    return {
        "database": inputs.database_name(TOKEN),
        "oid": 20000,
        "owner": "laicai",
        "owner_oid": 16384,
        "marker": inputs.owner_marker(TOKEN),
        "system_identifier": "9223372036854775808",
    }


def test_plan_keeps_original_close_delay_deadline_cutoff_and_distinct_daily_sessions():
    selected = inputs.plan(TOKEN, anchor=ANCHOR)
    config = inputs.strategy_config(selected)
    assert selected.instrument_id == "TEST:DOMAINEXPORT" + TOKEN.upper()
    assert selected.decision_close == ANCHOR + timedelta(seconds=120)
    assert config.timing.delay_minutes == 30
    assert config.timing.deadline_minutes == 360
    assert fixture_rules().cutoff_minutes == 15
    following = kernel.next_legal_session(ANCHOR, selected.execution_calendar)
    assert (
        following.opens_at == selected.next_open >= selected.decision_close + timedelta(minutes=60)
    )
    assert following.opens_at - timedelta(minutes=15) > selected.decision_close
    zone = ZoneInfo(selected.timezone)
    dates = [
        session.closes_at.astimezone(zone).date()
        for session in selected.execution_calendar.sessions
    ]
    assert len(dates) == len(set(dates))


def test_historic_batches_go_through_actual_pipeline_and_have_mature_backfill_target():
    selected = inputs.plan(TOKEN, anchor=ANCHOR)
    prior, full = inputs.batches(selected)
    assert len(prior.batch.bars) == 20 and len(full.batch.bars) == 21
    assert prior.batch.kind == full.batch.kind == "backfill"
    assert prior.result.status == full.result.status == "bullish"
    assert prior.batch.cutoff < full.batch.cutoff < ANCHOR
    assert full.batch.bars[:20] == prior.batch.bars
    assert full.batch.bars[-1].completed_at < ANCHOR
    target = PredictionTarget(
        kind="direction",
        horizon_sessions=1,
        return_basis="close_to_close_price",
        price_basis="unadjusted",
        up_threshold="0.01",
        down_threshold="-0.01",
    )
    resolved = prediction_kernel.resolve_target(
        selected.calendar, prior.batch.decision_date, prior.batch.cutoff, target
    )
    assert resolved.end_close_at == full.batch.bars[-1].completed_at < ANCHOR
    assert resolved.start_close_at == prior.batch.bars[-1].completed_at
    assert full.batch.source.source_id.startswith("domain-export-source-")


def test_original_readiness_checks_reproduce_namespaced_approval_and_exact_bindings():
    selected = inputs.plan(TOKEN, anchor=ANCHOR)
    _, full = inputs.batches(selected)
    candidate = inputs.source_inputs(selected, full.batch, "b" * 64, ANCHOR + timedelta(seconds=1))
    original = deepcopy(candidate)
    namespaced = inputs.namespaced_inputs(selected, candidate)
    packet = inputs.approve_inputs(namespaced)
    report = readiness.check_readiness(packet.request, packet.bundle, packet.registry)
    assert report.status == "fixture_ready" and not report.reasons
    assert candidate == original
    assert all(
        approval.source_id.startswith("domain-export-") for approval in packet.registry.approvals
    )
    slots = inputs.creation_slots(packet)
    assert len(slots) == 6
    assert all(len(value) == 1 for _, name, value in slots if name == "PROVIDERS")


@pytest.mark.parametrize("interrupted", [False, True])
def test_real_creation_module_slots_enter_and_restore_exact_originals(interrupted):
    selected = inputs.plan(TOKEN, anchor=ANCHOR)
    _, full = inputs.batches(selected)
    candidate = inputs.source_inputs(selected, full.batch, "b" * 64, ANCHOR + timedelta(seconds=1))
    packet = inputs.approve_inputs(inputs.namespaced_inputs(selected, candidate))
    slots = inputs.creation_slots(packet)
    missing = object()
    originals = [(module, name, getattr(module, name, missing)) for module, name, _ in slots]
    primary = RuntimeError("CONTROLLED_SEED_SLOT_INTERRUPTION")
    try:
        with inputs._bound(slots):
            assert inputs.readiness_service.READINESS_PROVIDERS is slots[0][2]
            assert all(getattr(module, name) is value for module, name, value in slots)
            assert not hasattr(inputs.readiness_service, "PROVIDERS")
            if interrupted:
                raise primary
    except RuntimeError as error:
        assert interrupted and error is primary
    finally:
        assert all(getattr(module, name, missing) is value for module, name, value in originals)


def test_calendar_authority_is_only_exact_test_calendar_without_market_or_action_grants():
    selected = inputs.plan(TOKEN, anchor=ANCHOR)
    receipt, approval = inputs.calendar_authority(
        selected, approved_at=ANCHOR + timedelta(seconds=1)
    )
    assert approval.category == "calendar"
    assert approval.normalized_hash == valuation_sources.input_digest(receipt)
    assert approval.data_mode == "fixture" and approval.instrument_id == selected.instrument_id
    assert approval.max_age == inputs.FINISH_WINDOW
    value = valuation_sources.ValuationInput(selected.decision_close, receipt)
    assert value.prices == () and value.actions is None


def test_actual_kernel_future_accepted_order_cash_valuation_is_complete_without_fills():
    selected = inputs.plan(TOKEN, anchor=ANCHOR)
    now = ANCHOR + timedelta(seconds=1)
    account = kernel.Account("test-account", "CNY", Decimal("100000"), ANCHOR)
    previous = selected.execution_calendar.sessions[20].closes_at
    request = kernel.Request(
        "test-order",
        "test-intent",
        selected.instrument_id,
        "buy",
        Decimal("100"),
        Decimal("100000"),
        now,
        previous + timedelta(minutes=30),
        now,
        Decimal("1000000"),
        previous,
        previous + timedelta(minutes=30),
    )
    submitted = kernel.submit_order(account, request, fixture_rules(), selected.execution_calendar)
    assert submitted.orders[0].status == "accepted"
    assert submitted.orders[0].session.opens_at > selected.decision_close
    result = valuation.evaluate(
        submitted,
        instrument_id=selected.instrument_id,
        revision=1,
        state_hash=replay.account_hash(submitted),
        binding_hash="b" * 64,
        last_fact_at=now,
        as_of=selected.decision_close,
        known_at=selected.decision_close + timedelta(seconds=1),
        prices=(),
        actions=None,
    )
    assert result["status"] == "complete" and result["reasons"] == []
    assert not kernel.project(submitted).positions
    assert submitted.orders[0].status == "accepted"  # valuation did not confirm execution


@pytest.mark.parametrize("elapsed,allowed", [(0, True), (60, True), (61, False), (120, False)])
def test_setup_floor_is_fixed_sixty_seconds(elapsed, allowed):
    selected = inputs.plan(TOKEN, anchor=ANCHOR)
    if allowed:
        inputs.require_setup(selected, ANCHOR + timedelta(seconds=elapsed))
    else:
        with pytest.raises(ValueError):
            inputs.require_setup(selected, ANCHOR + timedelta(seconds=elapsed))


@pytest.mark.parametrize("elapsed,allowed", [(119, False), (120, True), (299, True), (300, False)])
def test_complete_requires_original_actual_close_and_fixed_finite_window(elapsed, allowed):
    selected = inputs.plan(TOKEN, anchor=ANCHOR)
    if allowed:
        inputs.require_complete(selected, ANCHOR + timedelta(seconds=elapsed))
    else:
        with pytest.raises(ValueError):
            inputs.require_complete(selected, ANCHOR + timedelta(seconds=elapsed))


@pytest.mark.parametrize(
    "key,value",
    [
        ("database", "laicai_daily"),
        ("marker", "foreign"),
        ("owner", "other"),
        ("oid", True),
        ("owner_oid", 0),
        ("system_identifier", "01"),
        ("system_identifier", str(2**64)),
    ],
)
def test_six_field_owner_identity_rejects_aliases_and_unknown_targets(key, value):
    good = identity()
    assert inputs.identity_value(good, TOKEN) == tuple(good[key] for key in inputs.IDENTITY_FIELDS)
    good[key] = value
    with pytest.raises(ValueError):
        inputs.identity_value(good, TOKEN)


def test_missing_optin_stops_before_even_getting_a_bind(monkeypatch):
    monkeypatch.delenv("LAICAI_DOMAIN_EXPORT_SEED", raising=False)

    class Session:
        def get_bind(self):
            pytest.fail("missing opt-in reached SQL")

    with pytest.raises(ValueError):
        inputs.prepare(Session(), token=TOKEN, identity=identity())


def test_test_bindings_restore_original_objects_even_after_primary_interruption():
    before = {}
    target = SimpleNamespace(PROVIDERS=before)
    marker = KeyboardInterrupt()
    with pytest.raises(KeyboardInterrupt) as error:
        with inputs._bound(((target, "PROVIDERS", {"TEST:OWNED": object()}),)):
            assert target.PROVIDERS is not before
            raise marker
    assert error.value is marker and target.PROVIDERS is before
    target.PROVIDERS = {"real": object()}
    with pytest.raises(ValueError):
        with inputs._bound(((target, "PROVIDERS", {}),)):
            pytest.fail("existing authority was replaced")


def test_helper_defines_no_resource_or_clock_patch_or_direct_fact_insertion():
    source = Path(inputs.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    calls = {ast.unparse(node.func) for node in ast.walk(tree) if isinstance(node, ast.Call)}
    assert not calls & {"create_engine", "sleep", "time.sleep", "Popen", "subprocess.run"}
    assert not any(
        "monkeypatch" in name or "setattr" in name and name != "setattr" for name in calls
    )
    assert "PredictionRecord(" not in source and "SimulationFact(" not in source
    assert 'kind="backfill"' in source
