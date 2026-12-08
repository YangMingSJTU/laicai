"""Read-only, exact-head input diagnostics, never an issuance authorization."""

import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from pydantic import ValidationError
from sqlalchemy import select, text

from laicai.market.capabilities import research_disabled
from laicai.market.models import (
    BarRevision,
    CalendarSnapshot,
    DataSnapshot,
    Instrument,
    Observation,
    SnapshotBar,
    StrategyVersion,
)
from laicai.platform.models import ResearchAttempt, ResearchRun
from laicai.research.pipeline import SourceEvidence, digest, utc_string
from laicai.research.predictions import (
    engine,
    input_contract,
    input_preview_proof,
    service,
    use_review,
)
from laicai.research.strategies import registry
from laicai.research.strategies.models import StrategyInstance, StrategyRelease
from laicai.research.strategies.observation_models import StrategyObservation
from laicai.research.strategies.schemas import StrategyConfig

CONTRACT = "prediction-input-preview/v1"
REASONS = {
    "target": ("PREDICTION_TARGET_REQUIRED",),
    "sealed_input": (
        "SEALED_INPUT_INVALID",
        "SOURCE_NOT_VERIFIED",
        "CALENDAR_NOT_APPROVED",
        "IDENTITY_NOT_VERIFIED",
        "SOURCE_COVERAGE_INCOMPLETE",
        "SEALED_INPUT_UNAVAILABLE",
    ),
    "registered_observation": (
        "REGISTERED_PROOF_INVALID",
        "FORMAL_OBSERVATION_REQUIRED",
        "OBSERVATION_INSUFFICIENT",
        "INSTANCE_REVISION_MISMATCH",
        "OBSERVATION_EXPIRED",
        "REGISTERED_INPUT_NOT_CHECKED",
    ),
    "calendar_target": (
        "TARGET_NOT_CONFIGURED",
        "CALENDAR_INPUT_NOT_CHECKED",
        "FUTURE_CALENDAR_INCOMPLETE",
        "TARGET_CALENDAR_INVALID",
        "CALENDAR_COVERAGE_ENDED",
    ),
    "formal_window": (
        "FORMAL_WINDOW_NOT_CHECKED",
        "FORMAL_OBSERVATION_REQUIRED",
        "OUTSIDE_FORMAL_WINDOW",
        "HISTORICAL_REQUIRES_BACKFILL",
        "OBSERVATION_EXPIRED",
    ),
    "prediction_use": (
        "FIXTURE_PREVIEW_ONLY",
        "REAL_PREDICTION_NOT_APPROVED",
        "SOURCE_INPUT_NOT_CHECKED",
    ),
    "strategy_intent": ("STRATEGY_NOT_RUNNING", "RESEARCH_DISABLED", "INSTANCE_UNAVAILABLE"),
}
CATEGORIES = tuple(REASONS)
HASH = re.compile(r"[0-9a-f]{64}\Z", re.ASCII)
LIMITATIONS = [
    "只读封存输入核对，不是预测发行资格、用途许可或执行令牌。",
    "结构核验、原发布证明及当前时窗独立；日线研究许可不代替正式预测许可。",
    "不证明后台在线、预测已发行、已成交或账户可启用；不提供原始行情或新方向。",
]


class PreviewRejected(ValueError):
    def __init__(self, code, status=503):
        self.code, self.status = code, status
        super().__init__(code)


def utc_now():
    return datetime.now(UTC)


def _require(condition):
    if not condition:
        raise PreviewRejected("INPUT_PREVIEW_STORAGE_INVALID")


def _aware(value):
    return isinstance(value, datetime) and value.utcoffset() is not None


def _hash(value):
    return type(value) is str and HASH.fullmatch(value) is not None


def _check(category, status="verified", reason=None):
    _require(status in ("verified", "blocked", "not_checked"))
    _require(
        (status == "verified" and reason is None)
        or (status != "verified" and reason in REASONS[category])
    )
    return {"category": category, "status": status, "reason_code": reason}


@dataclass(frozen=True)
class Inputs:
    release: object
    config: StrategyConfig
    identity: object
    instance: object
    fact: object
    snapshot: object
    source: object
    calendar: object
    members: tuple
    run: object
    attempt: object


def load(session, release_id, observation_id, *, checked_at):
    """No locks, autoflush, source calls or implicit latest/formal fallback."""
    release = session.get(StrategyRelease, release_id)
    if release is None:
        raise PreviewRejected("RELEASE_NOT_FOUND", 404)
    fact = session.get(StrategyObservation, observation_id)
    if fact is None or fact.release_id != release_id:
        raise PreviewRejected("STRATEGY_OBSERVATION_NOT_FOUND", 404)
    head = session.scalar(
        select(StrategyObservation.id)
        .where(
            StrategyObservation.release_id == release_id,
        )
        .order_by(StrategyObservation.decision_date.desc(), StrategyObservation.sequence.desc())
        .limit(1)
    )
    if head != observation_id:
        raise PreviewRejected("INPUT_SELECTION_CHANGED", 409)
    config = StrategyConfig.model_validate(release.config)
    _require(
        _aware(checked_at)
        and release.config_hash == digest(config.model_dump(mode="json"))
        and release.code_hash == registry.CODE_HASH
        and _hash(release.config_hash)
        and release.id == fact.release_id
        and type(release.version) is int
        and release.version > 0
        and isinstance(fact.input_refs, dict)
    )
    version = session.get(StrategyVersion, release.strategy_version_id)
    _require(
        version is not None
        and version.id == release.strategy_version_id
        and version.code_hash == release.code_hash
        and version.parameters == config.model_dump(mode="json")["parameters"]
        and version.output_type == config.output_type
    )
    identity = session.get(Instrument, config.instrument_ids[0])
    _require(identity is not None and identity.id == config.instrument_ids[0])
    mode = fact.data_mode
    _require(mode in ("real", "fixture") and (mode == "fixture") == identity.id.startswith("TEST:"))
    actual_database = session.scalar(text("SELECT current_database()"))
    _require(actual_database == session.get_bind().engine.url.database)
    if mode == "fixture" and (
        "test" not in actual_database.lower().split("_")
        or identity.verification_status != "fixture"
        or identity.venue != "TEST"
    ):
        raise PreviewRejected("FIXTURE_TEST_DATABASE_REQUIRED", 403)
    instance = session.get(StrategyInstance, release.id)
    _require(
        instance is None
        or (
            instance.release_id == release.id
            and type(instance.revision) is int
            and instance.revision > 0
            and _aware(instance.updated_at)
            and instance.updated_at <= checked_at
        )
    )
    _require(
        fact.kind in ("formal", "initialization")
        and fact.status in ("valid", "insufficient")
        and type(fact.instance_revision) is int
        and fact.instance_revision > 0
        and type(fact.decision_date) is date
        and all(_aware(getattr(fact, k)) for k in ("generated_at", "recorded_at", "valid_until"))
        and all(
            _hash(v)
            for v in (
                fact.id,
                fact.snapshot_id,
                fact.source_observation_id,
                fact.input_refs.get("calendar_snapshot_id"),
            )
        )
        and fact.generated_at <= fact.recorded_at < fact.valid_until
        and fact.recorded_at <= checked_at
    )
    snapshot = session.get(DataSnapshot, fact.snapshot_id)
    source = session.get(Observation, fact.source_observation_id)
    calendar = session.get(CalendarSnapshot, fact.input_refs["calendar_snapshot_id"])
    members = tuple(
        session.execute(
            select(SnapshotBar.position, BarRevision)
            .join(
                BarRevision,
                SnapshotBar.bar_id == BarRevision.id,
            )
            .where(SnapshotBar.snapshot_id == fact.snapshot_id)
            .order_by(SnapshotBar.position)
            .limit(5001)
        )
    )
    run = session.get(ResearchRun, fact.run_id)
    attempt = session.get(ResearchAttempt, (fact.run_id, fact.attempt))
    return Inputs(
        release, config, identity, instance, fact, snapshot, source, calendar, members, run, attempt
    )


def _sealed(inputs, now):
    result = _check("sealed_input", "not_checked", "SEALED_INPUT_UNAVAILABLE")
    calendar, bars = None, None
    if inputs.calendar is None or inputs.snapshot is None or inputs.source is None:
        return calendar, bars, result
    try:
        calendar = input_contract.validate_calendar_seal(
            inputs.calendar,
            identity=inputs.identity,
            mode=inputs.fact.data_mode,
            evidence_cutoff=inputs.snapshot.cutoff,
        )
        _require(calendar.as_of <= now)
    except (ValueError, TypeError, AttributeError, KeyError, ArithmeticError) as error:
        code = getattr(error, "code", None)
        reason = (
            code
            if code in ("CALENDAR_NOT_APPROVED", "IDENTITY_NOT_VERIFIED")
            else "SEALED_INPUT_INVALID"
        )
        return None, None, _check("sealed_input", "blocked", reason)
    try:
        bars = input_contract.validate_snapshot_seal(
            inputs.snapshot,
            inputs.source,
            inputs.members,
            identity=inputs.identity,
            calendar=calendar,
            known_at=min(inputs.fact.generated_at, now),
        )
        if inputs.snapshot.instrument_id != inputs.identity.id:
            raise input_contract.InputRejected("SEALED_INPUT_MISMATCH")
        if inputs.fact.data_mode == "real":
            today = now.astimezone(ZoneInfo(calendar.timezone)).date()
            if not calendar.covered_start <= today <= calendar.covered_end or any(
                not SourceEvidence.model_validate(bar.source_evidence).covered_start
                <= today
                <= SourceEvidence.model_validate(bar.source_evidence).covered_end
                for bar in bars
            ):
                return (
                    calendar,
                    bars,
                    _check("sealed_input", "blocked", "SOURCE_COVERAGE_INCOMPLETE"),
                )
        return calendar, bars, _check("sealed_input")
    except (
        input_contract.InputRejected,
        PreviewRejected,
        ValueError,
        TypeError,
        AttributeError,
        KeyError,
        ArithmeticError,
    ) as error:
        code = getattr(error, "code", None)
        reason = (
            code
            if code in ("SOURCE_NOT_VERIFIED", "CALENDAR_NOT_APPROVED", "IDENTITY_NOT_VERIFIED")
            else "SEALED_INPUT_INVALID"
        )
        return calendar, None, _check("sealed_input", "blocked", reason)


def _registered(inputs, calendar, bars, now):
    if bars is None or calendar is None:
        return _check("registered_observation", "not_checked", "REGISTERED_INPUT_NOT_CHECKED")
    try:
        service.formal_fact_inputs(
            inputs.fact, inputs.release, inputs.snapshot, inputs.source, calendar, bars
        )
        input_preview_proof.validate(
            inputs.fact,
            inputs.release,
            inputs.snapshot,
            inputs.source,
            inputs.calendar,
            bars,
            inputs.run,
            inputs.attempt,
            checked_at=now,
        )
    except (
        input_preview_proof.ProofRejected,
        service.PredictionConflict,
        ValueError,
        TypeError,
        AttributeError,
    ):
        return _check("registered_observation", "blocked", "REGISTERED_PROOF_INVALID")
    if inputs.fact.kind != "formal":
        reason = "FORMAL_OBSERVATION_REQUIRED"
    elif inputs.fact.status != "valid":
        reason = "OBSERVATION_INSUFFICIENT"
    elif inputs.instance is None or inputs.instance.revision != inputs.fact.instance_revision:
        reason = "INSTANCE_REVISION_MISMATCH"
    elif now >= inputs.fact.valid_until:
        reason = "OBSERVATION_EXPIRED"
    else:
        return _check("registered_observation")
    return _check("registered_observation", "blocked", reason)


def _target(inputs, calendar, now):
    target = inputs.config.prediction_target
    value = {
        "status": "unavailable",
        "horizon_sessions": target.horizon_sessions if target else None,
        "start_date": None,
        "end_date": None,
        "start_close_at": None,
        "end_close_at": None,
    }
    if target is None:
        return value, _check("calendar_target", "not_checked", "TARGET_NOT_CONFIGURED")
    if calendar is None or inputs.snapshot is None:
        return value, _check("calendar_target", "not_checked", "CALENDAR_INPUT_NOT_CHECKED")
    try:
        if now.astimezone(ZoneInfo(calendar.timezone)).date() > calendar.covered_end:
            return value, _check("calendar_target", "blocked", "CALENDAR_COVERAGE_ENDED")
        resolved = engine.resolve_target(
            calendar, inputs.fact.decision_date, inputs.snapshot.cutoff, target
        )
        value.update(
            status="resolved",
            start_date=resolved.start_date.isoformat(),
            end_date=resolved.end_date.isoformat(),
            start_close_at=utc_string(resolved.start_close_at),
            end_close_at=utc_string(resolved.end_close_at),
        )
        return value, _check("calendar_target")
    except (engine.PredictionRejected, ValueError, TypeError, AttributeError) as error:
        reason = (
            "FUTURE_CALENDAR_INCOMPLETE"
            if getattr(error, "code", None) == "FUTURE_CALENDAR_INCOMPLETE"
            else "TARGET_CALENDAR_INVALID"
        )
        return value, _check("calendar_target", "blocked", reason)


def _window(inputs, calendar, now):
    if inputs.fact.kind != "formal":
        return _check("formal_window", "blocked", "FORMAL_OBSERVATION_REQUIRED")
    if now >= inputs.fact.valid_until:
        return _check("formal_window", "blocked", "OBSERVATION_EXPIRED")
    if calendar is None:
        return _check("formal_window", "not_checked", "FORMAL_WINDOW_NOT_CHECKED")
    try:
        close = next(
            s.close_at for s in calendar.sessions if s.trading_date == inputs.fact.decision_date
        )
        service.check_formal_window(inputs.config, calendar, close, now)
        return _check("formal_window")
    except (service.PredictionConflict, ValueError, StopIteration) as error:
        code = getattr(error, "code", None)
        reason = (
            code
            if code in ("OUTSIDE_FORMAL_WINDOW", "HISTORICAL_REQUIRES_BACKFILL")
            else "FORMAL_WINDOW_NOT_CHECKED"
        )
        return _check("formal_window", "blocked" if code else "not_checked", reason)


def _usage(inputs, bars, *, calendar, checked_at):
    if inputs.fact.data_mode == "fixture":
        return _check("prediction_use", "not_checked", "FIXTURE_PREVIEW_ONLY")
    if bars is None or calendar is None:
        return _check("prediction_use", "not_checked", "SOURCE_INPUT_NOT_CHECKED")
    try:
        # This is a present-use check; the observation's old cutoff/generation
        # remains solely the sealed-input boundary. No target is needed to
        # diagnose this one item; calendar-target admission stays independent.
        use_review.current_review(
            instrument_id=inputs.identity.id,
            calendar=calendar,
            resolved_target=None,
            bars=bars,
            generated_at=checked_at,
        )
    except (use_review.UseReviewRejected, ValueError, TypeError, AttributeError):
        return _check("prediction_use", "blocked", "REAL_PREDICTION_NOT_APPROVED")
    return _check("prediction_use")


def project(inputs, *, checked_at):
    """Exact v1 public DTO; no raw samples, output directions, or authority payload."""
    fact, now = inputs.fact, checked_at
    calendar, bars, sealed = _sealed(inputs, now)
    target, calendar_target = _target(inputs, calendar, now)
    checks = [
        _check("target")
        if inputs.config.prediction_target
        else _check("target", "blocked", "PREDICTION_TARGET_REQUIRED"),
        sealed,
        _registered(inputs, calendar, bars, now),
        calendar_target,
        _window(inputs, calendar, now),
    ]
    usage = _usage(inputs, bars, calendar=calendar, checked_at=now)
    if research_disabled(inputs.identity):
        intent = _check("strategy_intent", "blocked", "RESEARCH_DISABLED")
    elif inputs.instance is None:
        intent = _check("strategy_intent", "blocked", "INSTANCE_UNAVAILABLE")
    elif inputs.instance.desired_state != "running":
        intent = _check("strategy_intent", "blocked", "STRATEGY_NOT_RUNNING")
    else:
        intent = _check("strategy_intent")
    checks += [usage, intent]
    blocked = any(item["status"] == "blocked" for item in checks)
    market = {
        "record_status": "invalid" if sealed["status"] == "blocked" else "not_checked",
        "sample_count": None,
        "coverage_start": None,
        "coverage_end": None,
        "received_at": None,
    }
    if bars is not None:
        market.update(
            record_status="verified",
            sample_count=len(bars),
            coverage_start=bars[0].trading_date.isoformat(),
            coverage_end=bars[-1].trading_date.isoformat(),
            received_at=utc_string(max(b.received_at for b in bars)),
        )
    calendar_value = {
        "record_status": "invalid" if inputs.calendar is not None else "not_checked",
        "calendar_id": None,
        "evidence_hash": None,
        "coverage_start": None,
        "coverage_end": None,
        "session_count": None,
        "as_of": None,
    }
    if calendar is not None:
        calendar_value.update(
            record_status="verified",
            calendar_id=calendar.calendar_id,
            evidence_hash=calendar.evidence_hash,
            coverage_start=calendar.covered_start.isoformat(),
            coverage_end=calendar.covered_end.isoformat(),
            session_count=len(calendar.sessions),
            as_of=utc_string(calendar.as_of),
        )
    expires = (
        min(now + timedelta(seconds=60), fact.valid_until)
        if fact.valid_until > now
        else now + timedelta(seconds=60)
    )
    if calendar is not None:
        close = next(
            (s.close_at for s in calendar.sessions if s.trading_date == fact.decision_date), None
        )
        if close is not None:
            deadline = close + timedelta(minutes=inputs.config.timing.deadline_minutes)
            if now < deadline:
                expires = min(expires, deadline)
    result = {
        "contract": CONTRACT,
        "release_id": inputs.release.id,
        "strategy_observation_id": fact.id,
        "instrument_id": inputs.identity.id,
        "config_hash": inputs.release.config_hash,
        "code_hash": inputs.release.code_hash,
        "data_mode": fact.data_mode,
        "checked_at": utc_string(now),
        "expires_at": utc_string(expires),
        "status": "blocked" if blocked else "not_checked",
        "reason_code": "PREVIEW_BLOCKED" if blocked else "ISSUANCE_TRANSACTION_NOT_RUN",
        "snapshot_id": fact.snapshot_id,
        "source_observation_id": fact.source_observation_id,
        "calendar_snapshot_id": fact.input_refs["calendar_snapshot_id"],
        "instance_revision": inputs.instance.revision if inputs.instance is not None else None,
        "observation_instance_revision": fact.instance_revision,
        "observation": {
            "kind": fact.kind,
            "status": fact.status,
            "decision_date": fact.decision_date.isoformat(),
            **{
                k: utc_string(getattr(fact, k))
                for k in ("generated_at", "recorded_at", "valid_until")
            },
        },
        "market": market,
        "calendar": calendar_value,
        "target": target,
        "checks": checks,
        "limitations": [
            *LIMITATIONS,
            *(
                ["明确 TEST 合成预检，不是真实来源、发行或业绩验收。"]
                if fact.data_mode == "fixture"
                else []
            ),
        ],
    }
    result["input_context_hash"] = digest(
        {
            "result": result,
            "members": [b.id for b in bars] if bars else None,
            "request": inputs.run.request if inputs.run is not None else None,
        }
    )
    return result


def get_preview(session, release_id, observation_id):
    checked_at = utc_now()
    try:
        with session.no_autoflush:
            return project(
                load(session, release_id, observation_id, checked_at=checked_at),
                checked_at=checked_at,
            )
    except PreviewRejected:
        raise
    except (ValidationError, ValueError, TypeError, KeyError, AttributeError, ArithmeticError):
        raise PreviewRejected("INPUT_PREVIEW_STORAGE_INVALID") from None
