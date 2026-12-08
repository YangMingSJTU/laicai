"""Pure synthetic inputs only; no PG, providers, processes or clock patching."""

from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock
from zoneinfo import ZoneInfo

import forward_v8_natural_fixture as fixture
import pytest

from laicai.execution import corporate_sources, kernel, readiness, replay
from laicai.market.models import Instrument
from laicai.research.pipeline import PipelineRejected, prepare_batch

TOKEN = "0123456789abcdef0123456789abcdef"
AT = datetime(2026, 10, 25, 6, 20, 10, 123456, UTC)


def plan(at=AT):
    return fixture.scenario(at, TOKEN)


def approved(item, *, stage2=False):
    now = item.stage2_not_before + timedelta(seconds=1) if stage2 else item.anchor
    batch = fixture.stage2_batch(item, now) if stage2 else fixture.initial_batch(item)
    inputs = fixture.source_inputs(item, batch, "a" * 64, now)
    return fixture.approve_inputs(inputs)


@pytest.mark.parametrize("hour", range(24))
def test_every_utc_hour_is_a_unique_same_local_day_calendar_and_readiness_ready(hour):
    item = plan(AT.replace(hour=hour))
    zone = ZoneInfo(item.timezone)
    assert item.boundary.astimezone(zone).time().isoformat() == "00:00:00"
    assert item.boundary >= item.anchor + timedelta(minutes=4)
    assert item.anchor < item.decision_close < item.boundary < item.next_open < item.next_close
    sessions = item.execution_calendar.sessions
    dates = [session.closes_at.astimezone(zone).date() for session in sessions]
    assert len(dates) == len(set(dates)) == 23
    assert dates == sorted(dates)
    assert all(
        session.opens_at.astimezone(zone).date() == session.closes_at.astimezone(zone).date()
        for session in sessions
    )
    for stage2 in (False, True):
        packet = approved(item, stage2=stage2)
        report = readiness.check_readiness(packet.request, packet.bundle, packet.registry)
        assert report.status == "fixture_ready", report.reasons
        assert report.fixture_data_ready and not report.formal_data_ready
        assert report.next_session == sessions[-1]


@pytest.mark.parametrize("minute,second", [(0, 0), (55, 59), (56, 0), (56, 1), (59, 59)])
def test_boundary_margin_does_not_shorten_original_delay_or_cutoff(minute, second):
    item = plan(AT.replace(minute=minute, second=second, microsecond=0))
    config = fixture.strategy_config(item)
    rules = fixture.fixture_rules()
    assert config.timing.delay_minutes == 30
    assert config.timing.deadline_minutes == 360
    assert rules.cutoff_minutes == 15
    assert item.stage2_not_before == item.decision_close + timedelta(minutes=30)
    assert item.window["window_start"] == item.stage2_not_before
    assert item.window["window_end"] == item.next_open - timedelta(minutes=15)
    assert item.window["window_end"] - item.stage2_not_before >= timedelta(minutes=15)
    assert timedelta(minutes=63) <= item.next_close - item.anchor <= timedelta(minutes=66)


@pytest.mark.parametrize("stage2", [False, True])
def test_normal_pipeline_accepts_complete_bullish_history_without_real_approval(stage2):
    item = plan()
    now = item.stage2_not_before if stage2 else item.initial_historical_at
    batch = fixture.stage2_batch(item, now) if stage2 else fixture.initial_batch(item)
    prepared = prepare_batch(batch)
    assert len(batch.bars) == (22 if stage2 else 21)
    assert prepared.result.status == "bullish"
    assert batch.data_mode == "fixture" and batch.instrument_id.startswith("TEST:")
    assert batch.kind == "formal"
    assert batch.cutoff == now
    assert batch.bars[-1].completed_at < batch.cutoff
    assert batch.calendar == item.calendar
    assert batch.source.evidence_refs == fixture.LIMITATIONS
    assert "INITIAL_HISTORICAL" in fixture.LIMITATIONS[1]


def test_initial_publication_is_explicit_historical_source_not_current_formal_collection():
    item = plan()
    batch = fixture.initial_batch(item)
    assert batch.cutoff < item.anchor - timedelta(hours=23)
    assert batch.cutoff == batch.bars[-1].completed_at + timedelta(minutes=30)
    with pytest.raises(PipelineRejected, match="OUTSIDE_FORMAL_WINDOW"):
        prepare_batch(batch.model_copy(update={"cutoff": item.anchor}))


def test_test_identity_fits_actual_instrument_storage_columns():
    value = fixture.identity(plan())
    for key in ("id", "symbol", "venue", "name", "currency", "timezone", "verification_status"):
        assert len(getattr(value, key)) <= Instrument.__table__.c[key].type.length


@pytest.mark.parametrize("hour", [0, 6, 12, 23])
def test_normal_registered_contract_accepts_the_actual_later_stage_without_clock_patch(
    monkeypatch, hour
):
    import test_registered_observation_contract as sealed

    from laicai.research.pipeline import digest
    from laicai.research.strategies.observation_contract import prepare_observation

    item = plan(AT.replace(hour=hour))
    source_at = item.stage2_not_before + timedelta(seconds=2)
    batch = fixture.stage2_batch(item, source_at)
    # Reuse the existing pure ORM-value builder, never a DB insert/registered writer.
    with monkeypatch.context() as scope:
        scope.setattr(sealed, "make_batch", lambda: batch)
        values = sealed.sealed_values()
    release = values[0]
    release.published_at = item.anchor
    release.config = fixture.strategy_config(item).model_dump(mode="json")
    release.config_hash = digest(release.config)
    generated_at = source_at + timedelta(seconds=2)
    result = prepare_observation(*values, kind="formal", generated_at=generated_at).values()
    assert result["status"] == "valid" and result["direction"] == "bullish"
    assert result["generated_at"] == generated_at
    assert result["valid_until"] == item.next_close
    assert result["source_observation_id"] == values[2].id
    assert result["input_refs"]["bar_ids"] == [bar.id for bar in values[-1]]
    assert item.window["window_start"] <= generated_at < item.window["window_end"]


@pytest.mark.parametrize("relative", [-1, 15 * 60])
def test_stage_two_rejects_too_early_or_at_frozen_window_end(relative):
    item = plan()
    with pytest.raises(fixture.FixtureRejected, match="STAGE2_OUTSIDE_WINDOW"):
        fixture.stage2_batch(item, item.stage2_not_before + timedelta(seconds=relative))


def test_candidates_cannot_be_consumed_without_operator_payload_approval():
    item = plan()
    inputs = fixture.source_inputs(item, fixture.initial_batch(item), "a" * 64, item.anchor)
    report = readiness.check_readiness(inputs.request, inputs.bundle, inputs.policy_template)
    assert report.status == "blocked"
    assert {reason.code for reason in report.reasons} == {"APPROVED_PAYLOAD_MISMATCH"}
    with pytest.raises(fixture.FixtureRejected, match="APPROVAL_REQUIRED"):
        fixture.provider_bindings(inputs)
    packet = fixture.approve_inputs(inputs)
    assert all(
        approval.normalized_payload_hash
        == readiness.evidence_digest(getattr(packet.bundle, approval.category))
        for approval in packet.registry.approvals
    )


def test_approved_inputs_have_exact_original_bar_times_and_empty_action_coverage():
    item = plan()
    now = item.stage2_not_before + timedelta(seconds=3)
    batch = fixture.stage2_batch(item, now)
    packet = fixture.approve_inputs(fixture.source_inputs(item, batch, "b" * 64, now))
    assert packet.bundle.actions.events == ()
    assert len(packet.bundle.actions.known_cases) == 2
    assert packet.bundle.market.volume_unit == "share"
    assert packet.bundle.market.price_basis == "unadjusted"
    for bar, sample in zip(batch.bars, packet.bundle.market.samples, strict=True):
        assert (bar.completed_at, bar.received_at, bar.open, bar.close, bar.volume) == (
            sample.closes_at,
            sample.recorded_at,
            sample.open,
            sample.close,
            sample.volume,
        )
        assert sample.available_at == bar.received_at
    assert packet.bundle.calendar.calendar.available_at == batch.calendar.as_of
    assert packet.bundle.market.proof.recorded_at == now


def test_packet_round_trip_is_closed_and_preserves_approved_decimal_scale():
    packet = approved(plan())
    payload = fixture.packet_payload(packet)
    assert set(payload) == {"request", "bundle", "registry", "snapshot_id"}
    assert fixture.packet_payload(fixture.packet_from_payload(payload)) == payload
    assert fixture.packet_from_payload(payload) == packet
    bad = deepcopy(payload)
    bad["bundle"]["market"]["samples"][0]["close"] = "1.00000"
    with pytest.raises(fixture.FixtureRejected, match="READINESS_BLOCKED"):
        fixture.packet_from_payload(bad)
    with pytest.raises(fixture.FixtureRejected, match="PACKET_INVALID"):
        fixture.packet_from_payload(payload | {"self_approved": True})


class Session:
    def __init__(self, database="owned_test_natural"):
        self.database = database

    def scalar(self, statement):
        assert str(statement) == "SELECT current_database()"
        return self.database

    def get_bind(self):
        return SimpleNamespace(url=SimpleNamespace(database=self.database))


def test_fixed_provider_maps_do_not_mutate_global_registries_or_approve_themselves(monkeypatch):
    packet = approved(plan())
    before = fixture.packet_payload(packet)
    # A provider must consume the captured approval, not call the operator again.
    monkeypatch.setattr(
        fixture, "approve_fixture", Mock(side_effect=AssertionError("self approval"))
    )
    bindings = fixture.provider_bindings(packet)
    identity = fixture.identity(plan())
    account = SimpleNamespace(instrument_id=identity.id, currency="CNY", data_mode="fixture")
    now = AT + timedelta(seconds=5)
    request, bundle = bindings.readiness[identity.id](Session(), identity, now)
    assert request.checked_at == now
    assert bundle == packet.bundle
    assert bindings.resume[identity.id](Session(), account, now) == (request, bundle)
    assert bindings.benchmark[identity.id](Session(), account, now) == (
        request,
        bundle,
        packet.snapshot_id,
    )
    assert fixture.packet_payload(packet) == before
    assert bindings.registry == packet.registry
    with pytest.raises(TypeError):
        bindings.readiness["TEST:OTHER"] = lambda *_: None


@pytest.mark.parametrize("database", ["laicai", "contest", "laicai_testing"])
def test_fixed_provider_rejects_non_test_database_even_for_test_instrument(database):
    item = plan()
    packet = approved(item)
    bindings = fixture.provider_bindings(packet)
    with pytest.raises(ValueError, match="FIXTURE_TEST_DATABASE_REQUIRED"):
        bindings.readiness[item.instrument_id](Session(database), fixture.identity(item), AT)


def test_fixed_provider_cannot_relabel_scope_or_another_identity():
    item = plan()
    bindings = fixture.provider_bindings(approved(item))
    with pytest.raises(fixture.FixtureRejected, match="SUBJECT_MISMATCH"):
        bindings.readiness[item.instrument_id](
            Session(), fixture.identity(item).model_copy(update={"id": "XSHG:510300"}), AT
        )
    with pytest.raises(fixture.FixtureRejected, match="SUBJECT_MISMATCH"):
        bindings.resume[item.instrument_id](
            Session(),
            SimpleNamespace(instrument_id=item.instrument_id, currency="CNY", data_mode="real"),
            AT,
        )
    with pytest.raises(fixture.FixtureRejected, match="CLOCK_REGRESSED"):
        bindings.readiness[item.instrument_id](
            Session(), fixture.identity(item), AT - timedelta(seconds=1)
        )


def test_future_market_receipts_cannot_be_moved_into_an_earlier_packet():
    item = plan()
    packet = approved(item)
    sample = packet.bundle.market.samples[-1]
    bundle = replace(
        packet.bundle,
        market=replace(
            packet.bundle.market,
            samples=(
                *packet.bundle.market.samples[:-1],
                replace(sample, recorded_at=AT + timedelta(hours=1)),
            ),
        ),
    )
    with pytest.raises(fixture.FixtureRejected, match="READINESS_BLOCKED"):
        fixture.approve_inputs(
            fixture.SourceInputs(packet.request, bundle, packet.registry, packet.snapshot_id)
        )


def test_readiness_approval_alone_never_installs_corporate_finalization_authority():
    bindings = fixture.provider_bindings(approved(plan()))
    assert dict(bindings.corporate) == {}
    assert bindings.corporate_registry == readiness.TrustedRegistry()
    assert bindings.finalization_approvals == ()


@pytest.mark.parametrize("role", ["strategy", "benchmark"])
def test_separate_empty_approval_passes_original_corporate_gate_for_both_accounts(role):
    item = plan()
    packet = approved(item, stage2=True)
    operator_at = packet.request.checked_at + timedelta(seconds=1)
    empty = fixture.approve_empty_actions(packet, operator_at)
    assert fixture.empty_actions_from_payload(fixture.empty_actions_payload(empty)) == empty
    bindings = fixture.provider_bindings(packet, empty)
    row = SimpleNamespace(
        role=role,
        instrument_id=item.instrument_id,
        currency="CNY",
        data_mode="fixture",
        created_at=item.anchor + timedelta(seconds=5),
    )
    now = item.next_close + timedelta(seconds=2)
    supplied = bindings.corporate[item.instrument_id](Session(), row, now)
    original, payload = corporate_sources.validate(
        supplied,
        row=row,
        identity=fixture.identity(item),
        now=now,
        registry=bindings.corporate_registry,
        finalization_approvals=bindings.finalization_approvals,
    )
    assert original == corporate_sources.CorporateInput(packet.bundle.actions, ())
    assert payload["actions"] == []
    assert payload["finalization_approvals"][0]["approved_at"] == replay.encode(operator_at)
    assert len(bindings.corporate_registry.approvals) == 1
    assert bindings.corporate_registry.approvals[0].category == "actions"


def test_empty_readiness_does_not_bypass_missing_finalization_approval():
    item = plan()
    packet = approved(item, stage2=True)
    row = SimpleNamespace(
        instrument_id=item.instrument_id,
        currency="CNY",
        data_mode="fixture",
        created_at=item.anchor,
    )
    with pytest.raises(corporate_sources.SourceRejected, match="ACTION_FINALIZATION_NOT_APPROVED"):
        corporate_sources.validate(
            corporate_sources.CorporateInput(packet.bundle.actions, ()),
            row=row,
            identity=fixture.identity(item),
            now=item.next_close,
            registry=packet.registry,
            finalization_approvals=(),
        )


def test_empty_approval_rejects_changed_payload_wrong_scope_or_backdated_operator_time():
    item = plan()
    packet = approved(item)
    with pytest.raises(fixture.FixtureRejected, match="EMPTY_ACTION_APPROVAL_INVALID"):
        fixture.approve_empty_actions(packet, item.anchor - timedelta(microseconds=1))
    empty = fixture.approve_empty_actions(packet, item.anchor)
    later = approved(item, stage2=True)
    with pytest.raises(fixture.FixtureRejected, match="EMPTY_ACTION_APPROVAL_INVALID"):
        fixture.provider_bindings(later, empty)
    bad = replace(
        empty,
        finalization_approvals=(
            replace(empty.finalization_approvals[0], instrument_id="XSHG:510300"),
        ),
    )
    with pytest.raises(corporate_sources.SourceRejected, match="ACTION_FINALIZATION_NOT_APPROVED"):
        fixture.provider_bindings(packet, bad)
    event = packet.bundle.actions.known_cases[0].normalized_event
    bundle = replace(packet.bundle, actions=replace(packet.bundle.actions, events=(event,)))
    nonempty = fixture.approve_inputs(
        fixture.SourceInputs(packet.request, bundle, packet.registry, packet.snapshot_id)
    )
    with pytest.raises(fixture.FixtureRejected, match="EMPTY_ACTION_APPROVAL_INVALID"):
        fixture.approve_empty_actions(nonempty, item.anchor)


def test_opening_payload_cannot_be_constructed_before_actual_close():
    item = plan()
    with pytest.raises(fixture.FixtureRejected, match="OPEN_NOT_AVAILABLE"):
        fixture.opening_evidence(item, item.next_close - timedelta(microseconds=1))
    evidence = fixture.opening_evidence(item, item.next_close)
    assert evidence.opens_at == item.next_open
    assert evidence.available_at == item.next_close
    assert replay.decode_open_evidence(replay.encode(evidence)) == evidence
    assert isinstance(evidence, kernel.OpenEvidence)


def test_source_writer_preserves_initial_history_and_stage2_actual_time(monkeypatch):
    item = plan()
    writes = []
    monkeypatch.setattr(fixture, "commit_observation", lambda *a, **k: writes.append((a, k)))
    session = Session()
    session.add = Mock()
    session.flush = Mock()
    fixture.publish_initial(session, item)
    actual = item.stage2_not_before + timedelta(seconds=4)
    fixture.publish_stage2(session, item, actual)
    assert writes[0][1]["observed_at"] == item.initial_historical_at
    assert writes[1][1]["observed_at"] == actual
    assert writes[0][0][1].batch.bars[-1].completed_at == item.decision_close - timedelta(days=1)
    assert writes[1][0][1].batch.bars[-1].completed_at == item.decision_close
    assert session.add.call_count == session.flush.call_count == 1


@pytest.mark.parametrize("value", [datetime(2026, 10, 25), None, True])
def test_no_naive_or_implicit_time_is_admitted(value):
    with pytest.raises(fixture.FixtureRejected, match="TIME_INVALID"):
        fixture.scenario(value, TOKEN)


@pytest.mark.parametrize("token", ["A" * 32, "a" * 31, "a" * 36, "../outside"])
def test_test_identity_token_is_explicit_and_bounded(token):
    with pytest.raises(fixture.FixtureRejected, match="TOKEN_INVALID"):
        fixture.scenario(AT, token)
