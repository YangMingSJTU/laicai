"""Finite TEST inputs for a natural v8 window, never an exchange calendar.

Initial source publication is explicitly historical synthetic setup. Account
creation, enable, stage-two publication and confirmation use their real clocks.
This module neither installs providers nor starts resources. The operator must
verify ownership/TEST flags before installing the returned fixed bindings; a new
phase requires an explicitly approved packet and an owned child restart.
"""

import re
from copy import deepcopy
from dataclasses import dataclass, replace
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal
from types import MappingProxyType, SimpleNamespace
from zoneinfo import ZoneInfo

from resume_fixtures import approve_fixture, fixture_inputs, fixture_rules

from laicai.execution import (
    benchmark_sources,
    corporate_sources,
    decision_jobs,
    kernel,
    readiness,
    subjects,
)
from laicai.market.catalog import candidate_instrument
from laicai.market.models import Instrument
from laicai.research.pipeline import (
    BarInput,
    CalendarInput,
    CalendarSession,
    ObservationBatch,
    SourceEvidence,
    commit_observation,
    digest,
    prepare_batch,
)
from laicai.research.strategies import service as strategies
from laicai.research.strategies.schemas import CreateDraft, RevisionCommand, StrategyConfig

LIMITATIONS = (
    "SYNTHETIC_TEST_CALENDAR_NOT_EXCHANGE_HOURS",
    "INITIAL_HISTORICAL_SYNTHETIC_PUBLICATION_NOT_NATURAL_COLLECTION",
    "ACTUAL_CLOCK_REQUIRED_FOR_ACCOUNT_AND_LATER_STAGES",
    "EMPTY_CORPORATE_EVENTS_NO_NONEMPTY_ACTION_VALUATION_COMPARISON_CLAIM",
)


class FixtureRejected(ValueError):
    pass


def _time(value):
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise FixtureRejected("NATURAL_FIXTURE_TIME_INVALID")
    return value.astimezone(UTC)


@dataclass(frozen=True)
class Scenario:
    anchor: datetime
    token: str
    instrument_id: str
    timezone: str
    boundary: datetime
    decision_close: datetime
    next_open: datetime
    next_close: datetime
    calendar: CalendarInput
    execution_calendar: kernel.Calendar

    @property
    def initial_historical_at(self):
        return self.calendar.sessions[20].close_at + timedelta(minutes=30)

    @property
    def stage2_not_before(self):
        return self.decision_close + timedelta(minutes=30)

    @property
    def window(self):
        return decision_jobs.window_values(
            self.execution_calendar, strategy_config(self), fixture_rules(), self.decision_close
        )


def scenario(anchor, token):
    """Plan from one actual anchor; explicit TEST dates may include weekends."""
    anchor = _time(anchor)
    if type(token) is not str or re.fullmatch(r"[0-9a-f]{32}", token) is None:
        raise FixtureRejected("NATURAL_FIXTURE_TOKEN_INVALID")
    minimum = anchor + timedelta(minutes=4)
    boundary = minimum.replace(minute=0, second=0, microsecond=0)
    if boundary < minimum:
        boundary += timedelta(hours=1)
    offset = -boundary.hour if boundary.hour <= 12 else 24 - boundary.hour
    zone_name = "Etc/GMT" if not offset else f"Etc/GMT{-offset:+d}"
    zone = ZoneInfo(zone_name)
    close = anchor + timedelta(minutes=2)
    opening = max(boundary + timedelta(minutes=1), close + timedelta(minutes=60))
    final_close = opening + timedelta(minutes=1)
    closes = tuple(close - timedelta(days=days) for days in range(21, 0, -1)) + (
        close,
        final_close,
    )
    sessions = tuple(
        kernel.Session(
            opening
            if stamp == final_close
            else max(
                stamp - timedelta(hours=6),
                datetime.combine(stamp.astimezone(zone).date(), time.min, zone).astimezone(UTC),
            ),
            stamp,
        )
        for stamp in closes
    )
    dates = tuple(stamp.astimezone(zone).date() for stamp in closes)
    covered_from = datetime.combine(dates[0], time.min, zone).astimezone(UTC)
    covered_through = datetime.combine(dates[-1] + timedelta(days=1), time.min, zone).astimezone(
        UTC
    ) - timedelta(microseconds=1)
    available = covered_from - timedelta(days=1)
    calendar = CalendarInput(
        calendar_id="natural-test-calendar-" + token,
        evidence_hash=digest({"test_calendar": token, "closes": [s.isoformat() for s in closes]}),
        venue="TEST",
        timezone=zone_name,
        covered_start=dates[0],
        covered_end=dates[-1],
        as_of=available,
        verified=True,
        sessions=tuple(
            CalendarSession(trading_date=day, close_at=stamp)
            for day, stamp in zip(dates, closes, strict=True)
        ),
        evidence_refs=("Explicit synthetic daily TEST dates; no real-market-hours claim",),
    )
    return Scenario(
        anchor,
        token,
        "TEST:NATURAL" + token.upper(),
        zone_name,
        boundary,
        close,
        opening,
        final_close,
        calendar,
        kernel.Calendar(sessions, covered_from, covered_through, available),
    )


def strategy_config(plan):
    """Retain the normal 30m delay/360m deadline and original rules cutoff15."""
    return StrategyConfig.model_validate(
        {
            **strategies.templates()[0]["default_config"],
            "name": "Finite natural TEST window",
            "instrument_ids": [plan.instrument_id],
            "note": "; ".join(LIMITATIONS),
        }
    )


def identity(plan):
    return candidate_instrument().model_copy(
        update={
            "id": plan.instrument_id,
            "symbol": plan.token.upper(),
            "venue": "TEST",
            "timezone": plan.timezone,
            "name": "Finite natural TEST source",
            "verification_status": "fixture",
        }
    )


def _batch(plan, count, cutoff):
    bars = []
    for index, session in enumerate(plan.calendar.sessions[:count]):
        received = session.close_at + timedelta(minutes=1) if index < 21 else cutoff
        price = Decimal(100 + index)
        bars.append(
            BarInput(
                trading_date=session.trading_date,
                open=price,
                high=price + 2,
                low=price - 1,
                close=price + 1,
                volume=Decimal("100000"),
                turnover=(price + 1) * Decimal("100000"),
                completed_at=session.close_at,
                received_at=received,
                raw_hash=digest({"synthetic_test": plan.token, "position": index}),
            )
        )
    return ObservationBatch(
        instrument_id=plan.instrument_id,
        data_mode="fixture",
        decision_date=bars[-1].trading_date,
        cutoff=cutoff,
        source=SourceEvidence(
            source_id="natural-test-source-" + plan.token,
            evidence_hash=digest({"synthetic_source": plan.token}),
            reviewed_at=plan.calendar.as_of,
            covered_start=plan.calendar.covered_start,
            covered_end=plan.calendar.covered_end,
            normalization_version="finite-natural-test/v1",
            currency="CNY",
            evidence_refs=LIMITATIONS,
        ),
        calendar=plan.calendar,
        bars=tuple(bars),
    )


def initial_batch(plan):
    """Historical source time is intentional; it is not an account clock."""
    return _batch(plan, 21, plan.initial_historical_at)


def stage2_batch(plan, actual_now):
    now = _time(actual_now)
    if not plan.stage2_not_before <= now < plan.window["window_end"]:
        raise FixtureRejected("NATURAL_FIXTURE_STAGE2_OUTSIDE_WINDOW")
    return _batch(plan, 22, now)


def publish_initial(session, plan):
    """Caller commits. No account, task, registered fact or clock is fabricated."""
    subjects.require_database(session, "fixture")
    session.add(Instrument(**identity(plan).model_dump(mode="json")))
    session.flush()
    batch = initial_batch(plan)
    return commit_observation(
        session,
        prepare_batch(batch),
        run_id="natural-test-initial-" + plan.token,
        attempt=1,
        observed_at=plan.initial_historical_at,
    )


def publish_release(session, plan):
    """Normal service clock and commands; returned release remains disabled."""
    subjects.require_database(session, "fixture")
    now = datetime.now(UTC)
    if not plan.anchor <= now < plan.decision_close:
        raise FixtureRejected("NATURAL_FIXTURE_SETUP_WINDOW_EXPIRED")
    draft = strategies.create_draft(
        session,
        CreateDraft(config=strategy_config(plan), idempotency_key="natural-draft-" + plan.token),
    )
    strategies.validate_draft(
        session,
        draft["id"],
        RevisionCommand(expected_revision=1, idempotency_key="natural-validate-" + plan.token),
    )
    return strategies.publish_draft(
        session,
        draft["id"],
        RevisionCommand(expected_revision=1, idempotency_key="natural-publish-" + plan.token),
    )


def publish_stage2(session, plan, actual_now):
    """Publish source only; the normal registered-observation Worker writes its fact."""
    subjects.require_database(session, "fixture")
    batch = stage2_batch(plan, actual_now)
    return commit_observation(
        session,
        prepare_batch(batch),
        run_id="natural-test-stage2-" + plan.token,
        attempt=1,
        observed_at=_time(actual_now),
    )


@dataclass(frozen=True)
class SourceInputs:
    request: readiness.ReadinessRequest
    bundle: readiness.EvidenceBundle
    policy_template: readiness.TrustedRegistry
    snapshot_id: str


@dataclass(frozen=True)
class ApprovedSources:
    request: readiness.ReadinessRequest
    bundle: readiness.EvidenceBundle
    registry: readiness.TrustedRegistry
    snapshot_id: str


@dataclass(frozen=True)
class ApprovedEmptyActions:
    supplied: corporate_sources.CorporateInput
    registry: readiness.TrustedRegistry
    finalization_approvals: tuple[corporate_sources.FinalizationApproval, ...]


def source_inputs(plan, batch, snapshot_id, actual_checked_at):
    """Build candidates only; all category payload approvals are deliberately absent."""
    checked = _time(actual_checked_at)
    prepared = prepare_batch(batch)
    if (
        prepared.batch.instrument_id != plan.instrument_id
        or prepared.batch.data_mode != "fixture"
        or prepared.batch.calendar != plan.calendar
        or batch.cutoff > checked
        or re.fullmatch(r"[0-9a-f]{64}", snapshot_id) is None
    ):
        raise FixtureRejected("NATURAL_FIXTURE_SOURCE_MISMATCH")
    request, bundle, template = fixture_inputs(
        plan.instrument_id,
        now=checked,
        calendar=plan.execution_calendar,
        timezone=plan.timezone,
    )
    openings = {s.closes_at: s.opens_at for s in plan.execution_calendar.sessions}
    values = {}
    for category in readiness.CATEGORIES:
        item = getattr(bundle, category)
        values[category] = replace(
            item,
            proof=replace(
                item.proof,
                as_of=batch.cutoff,
                available_at=batch.cutoff,
                recorded_at=batch.cutoff,
            ),
        )
    values["market"] = replace(
        values["market"],
        samples=tuple(
            readiness.MarketSample(
                openings[bar.completed_at],
                bar.completed_at,
                bar.open,
                bar.close,
                bar.volume,
                bar.source_published_at or bar.received_at,
                bar.received_at,
                "tradable",
            )
            for bar in batch.bars
        ),
    )
    bundle = replace(bundle, **values)
    template = replace(
        template,
        approvals=tuple(
            replace(item, normalized_payload_hash="0" * 64) for item in template.approvals
        ),
    )
    return SourceInputs(request, bundle, template, snapshot_id)


def approve_inputs(inputs):
    """Explicit TEST operator action; this is never called by a provider."""
    if type(inputs) is not SourceInputs or inputs.request.data_mode != "fixture":
        raise FixtureRejected("NATURAL_FIXTURE_APPROVAL_INVALID")
    subjects.require_mode(inputs.request.instrument_id, "fixture")
    registry = approve_fixture(inputs.policy_template, inputs.bundle)
    report = readiness.check_readiness(inputs.request, inputs.bundle, registry)
    if report.status != "fixture_ready" or report.reasons:
        raise FixtureRejected("NATURAL_FIXTURE_READINESS_BLOCKED")
    return ApprovedSources(inputs.request, inputs.bundle, registry, inputs.snapshot_id)


def approve_empty_actions(packet, actual_approved_at=None):
    """Separate operator approval for TEST order confirmation, never a real policy.

    An empty readiness event list does not grant finalization authority. The
    caller must explicitly request this independent fixed-payload approval.
    """
    provider_bindings(packet)
    approved_at = _time(datetime.now(UTC) if actual_approved_at is None else actual_approved_at)
    if approved_at < packet.request.checked_at or packet.bundle.actions.events != ():
        raise FixtureRejected("NATURAL_FIXTURE_EMPTY_ACTION_APPROVAL_INVALID")
    supplied = corporate_sources.CorporateInput(deepcopy(packet.bundle.actions), ())
    registry = readiness.TrustedRegistry(
        tuple(item for item in packet.registry.approvals if item.category == "actions"),
        packet.registry.known_cases,
    )
    calendar = packet.bundle.calendar.calendar
    final = corporate_sources.FinalizationApproval(
        corporate_sources.input_digest(supplied),
        supplied.evidence.proof.source_id,
        packet.request.instrument_id,
        packet.request.currency,
        approved_at,
        calendar.covers_from,
        calendar.covers_through,
    )
    if not calendar.covers_from <= approved_at < calendar.covers_through:
        raise FixtureRejected("NATURAL_FIXTURE_EMPTY_ACTION_APPROVAL_INVALID")
    return ApprovedEmptyActions(supplied, registry, (final,))


def provider_bindings(packet, empty_actions=None):
    """Return fixed mappings; caller explicitly installs them after ownership guards.

    There is no IO, global mutation, policy update or clock replacement here.
    These cover creation/readiness, enable/resume and benchmark activation only.
    Corporate confirmation requires the separate explicit empty-action approval;
    no valuation/comparison or nonempty corporate provider is installed.
    """
    if type(packet) is not ApprovedSources:
        raise FixtureRejected("NATURAL_FIXTURE_APPROVAL_REQUIRED")
    packet = deepcopy(packet)
    report = readiness.check_readiness(packet.request, packet.bundle, packet.registry)
    if report.status != "fixture_ready" or report.reasons:
        raise FixtureRejected("NATURAL_FIXTURE_READINESS_BLOCKED")
    if empty_actions is not None:
        if (
            type(empty_actions) is not ApprovedEmptyActions
            or empty_actions.supplied.evidence != packet.bundle.actions
            or empty_actions.supplied.evidence.events != ()
            or empty_actions.supplied.finalizations != ()
            or len(empty_actions.finalization_approvals) != 1
        ):
            raise FixtureRejected("NATURAL_FIXTURE_EMPTY_ACTION_APPROVAL_INVALID")
        empty_actions = deepcopy(empty_actions)
        policy = empty_actions.finalization_approvals[0]
        probe_at = max(policy.approved_at, packet.request.checked_at) + timedelta(microseconds=1)
        corporate_sources.validate(
            empty_actions.supplied,
            row=SimpleNamespace(
                instrument_id=packet.request.instrument_id,
                currency=packet.request.currency,
                data_mode="fixture",
                created_at=packet.request.checked_at,
            ),
            identity=SimpleNamespace(
                id=packet.request.instrument_id,
                venue="TEST",
                currency=packet.request.currency,
                timezone=packet.request.timezone,
            ),
            now=probe_at,
            registry=empty_actions.registry,
            finalization_approvals=empty_actions.finalization_approvals,
        )

    def common(session, selected, checked_at, *, account):
        subjects.require_database(session, "fixture")
        now = _time(checked_at)
        if now < packet.request.checked_at:
            raise FixtureRejected("NATURAL_FIXTURE_CLOCK_REGRESSED")
        identifier = selected.instrument_id if account else selected.id
        if identifier != packet.request.instrument_id:
            raise FixtureRejected("NATURAL_FIXTURE_SUBJECT_MISMATCH")
        if account and (selected.currency, selected.data_mode) != ("CNY", "fixture"):
            raise FixtureRejected("NATURAL_FIXTURE_SUBJECT_MISMATCH")
        if not account and (selected.venue, selected.currency, selected.timezone) != (
            "TEST",
            "CNY",
            packet.request.timezone,
        ):
            raise FixtureRejected("NATURAL_FIXTURE_SUBJECT_MISMATCH")
        return replace(packet.request, checked_at=now), deepcopy(packet.bundle)

    def candidate(session, selected, checked_at):
        return common(session, selected, checked_at, account=False)

    def resume(session, selected, checked_at):
        return common(session, selected, checked_at, account=True)

    def benchmark(session, selected, checked_at):
        return (*common(session, selected, checked_at, account=True), packet.snapshot_id)

    def corporate(session, selected, checked_at):
        common(session, selected, checked_at, account=True)
        return deepcopy(empty_actions.supplied)

    return SimpleNamespace(
        readiness=MappingProxyType({packet.request.instrument_id: candidate}),
        resume=MappingProxyType({packet.request.instrument_id: resume}),
        benchmark=MappingProxyType({packet.request.instrument_id: benchmark}),
        registry=deepcopy(packet.registry),
        corporate=MappingProxyType(
            {packet.request.instrument_id: corporate} if empty_actions is not None else {}
        ),
        corporate_registry=(
            deepcopy(empty_actions.registry)
            if empty_actions is not None
            else readiness.TrustedRegistry()
        ),
        finalization_approvals=(
            deepcopy(empty_actions.finalization_approvals) if empty_actions is not None else ()
        ),
    )


def packet_payload(packet):
    """JSON-native fixed packet for a guarded child bootstrap, without file IO."""
    provider_bindings(packet)
    return benchmark_sources.evidence_payload(
        {"request": packet.request, "bundle": packet.bundle, "registry": packet.registry}
    ) | {"snapshot_id": packet.snapshot_id}


def packet_from_payload(value):
    if type(value) is not dict or set(value) != {"request", "bundle", "registry", "snapshot_id"}:
        raise FixtureRejected("NATURAL_FIXTURE_PACKET_INVALID")
    packet = ApprovedSources(
        benchmark_sources._decode(readiness.ReadinessRequest, value["request"]),
        benchmark_sources._decode(readiness.EvidenceBundle, value["bundle"]),
        benchmark_sources._decode(readiness.TrustedRegistry, value["registry"]),
        value["snapshot_id"],
    )
    if (
        type(packet.snapshot_id) is not str
        or re.fullmatch(r"[0-9a-f]{64}", packet.snapshot_id) is None
    ):
        raise FixtureRejected("NATURAL_FIXTURE_PACKET_INVALID")
    provider_bindings(packet)
    return packet


def empty_actions_payload(value):
    if type(value) is not ApprovedEmptyActions:
        raise FixtureRejected("NATURAL_FIXTURE_EMPTY_ACTION_APPROVAL_INVALID")
    return benchmark_sources.evidence_payload(value)


def empty_actions_from_payload(value):
    """Shape decode only; provider_bindings rechecks against the exact source packet."""
    return benchmark_sources._decode(ApprovedEmptyActions, value)


def opening_evidence(plan, actual_now):
    """Construct only after actual next-session close; caller registers normally."""
    if _time(actual_now) < plan.next_close:
        raise FixtureRejected("NATURAL_FIXTURE_OPEN_NOT_AVAILABLE")
    return kernel.OpenEvidence(
        "natural-test-open-" + plan.token,
        plan.instrument_id,
        plan.next_open,
        plan.next_close,
        "tradable",
        Decimal("122"),
    )
