"""Append-only predictions and evaluations. Callers own every database transaction.

Issuance is an internal worker operation, never an HTTP upload of model output.
All writers lock the release before allocating sequence numbers; read contexts take
the same lock before freezing both watermarks, so later commits cannot enter a page.
"""

import base64
import json
import re
from datetime import UTC, datetime, timedelta
from decimal import Decimal, localcontext
from pathlib import Path
from zoneinfo import ZoneInfo

from pydantic import ValidationError
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from laicai.market import source_policy
from laicai.market.capabilities import research_disabled
from laicai.market.models import (
    BarRevision,
    CalendarSnapshot,
    DataSnapshot,
    Instrument,
    Observation,
    SnapshotBar,
)
from laicai.research.pipeline import CalendarInput, digest, utc_string
from laicai.research.predictions import engine as kernel
from laicai.research.predictions import input_contract, read_projection, use_review
from laicai.research.predictions.models import PredictionEvaluationRecord, PredictionRecord
from laicai.research.predictions.schemas import FrozenPrediction, PriceEvidence
from laicai.research.strategies import observation_contract, registry
from laicai.research.strategies.models import StrategyInstance, StrategyRelease
from laicai.research.strategies.observation_models import StrategyObservation
from laicai.research.strategies.schemas import StrategyConfig

# A reviewed source permission, not an environment switch or a browser checkbox.
REAL_DERIVED_EXPORT_APPROVALS: set[str] = set()


class PredictionConflict(ValueError):
    def __init__(self, code: str, status: int = 409):
        self.code, self.status = code, status
        super().__init__(code)


def utc_now() -> datetime:
    return datetime.now(UTC)


def verify_loaded_artifacts() -> None:
    """A hot-edited file must not label an already loaded function as the new artifact."""
    import hashlib

    from laicai.research.predictions import schemas

    for module, expected in (
        (kernel, kernel.CODE_HASH),
        (schemas, kernel.SCHEMA_CODE_HASH),
        (registry, registry.CODE_HASH),
        (input_contract, input_contract.CODE_HASH),
        (use_review, use_review.CODE_HASH),
        (use_review.current, use_review.REVIEW_CODE_HASH),
        (source_policy, use_review.POLICY_CODE_HASH),
    ):
        actual = hashlib.sha256(
            Path(module.__file__).read_text(encoding="utf-8").encode()
        ).hexdigest()
        if actual != expected:
            raise PredictionConflict("LOADED_ARTIFACT_MISMATCH")


def lock_release(session: Session, release_id: str) -> StrategyRelease:
    release = session.scalar(
        select(StrategyRelease).where(StrategyRelease.id == release_id).with_for_update()
    )
    if release is None:
        raise PredictionConflict("RELEASE_NOT_FOUND", 404)
    return release


def fixture_gate(session: Session, instrument_id: str, mode: str) -> None:
    if mode == "fixture":
        database = session.scalar(text("SELECT current_database()"))
        if not instrument_id.startswith("TEST:") or "test" not in database.lower().split("_"):
            raise PredictionConflict("FIXTURE_TEST_DATABASE_REQUIRED", 403)
    elif instrument_id.startswith("TEST:"):
        raise PredictionConflict("REAL_IDENTITY_REQUIRED", 403)


def source_gate(bar: BarRevision, calendar: CalendarSnapshot, mode: str) -> None:
    if bar.data_mode != mode or calendar.data_mode != mode:
        raise PredictionConflict("DATA_MODE_MISMATCH")
    if mode == "fixture":
        return
    evidence, dates = bar.source_evidence, calendar.evidence
    source_hash = evidence.get("evidence_hash") if isinstance(evidence, dict) else None
    calendar_hash = dates.get("evidence_hash") if isinstance(dates, dict) else None
    calendar_id = dates.get("calendar_id") if isinstance(dates, dict) else None
    if (
        not isinstance(source_hash, str)
        or re.fullmatch(r"[0-9a-f]{64}", source_hash) is None
        or source_policy.REAL_SOURCE_APPROVALS.get(bar.source_id) != source_hash
    ):
        raise PredictionConflict("SOURCE_NOT_VERIFIED", 403)
    if (
        not isinstance(calendar_id, str)
        or not calendar_id
        or not isinstance(calendar_hash, str)
        or re.fullmatch(r"[0-9a-f]{64}", calendar_hash) is None
        or source_policy.REAL_CALENDAR_APPROVALS.get(calendar_id) != calendar_hash
    ):
        raise PredictionConflict("CALENDAR_NOT_APPROVED", 403)
    if not all(
        evidence.get(key) is True
        for key in ("identity_verified", "usage_verified", "units_verified", "completion_verified")
    ):
        raise PredictionConflict("SOURCE_NOT_VERIFIED", 403)


def checked_input(function, *args, **kwargs):
    try:
        return function(*args, **kwargs)
    except input_contract.InputRejected as error:
        status = (
            403
            if error.code
            in ("SOURCE_NOT_VERIFIED", "CALENDAR_NOT_APPROVED", "IDENTITY_NOT_VERIFIED")
            else 409
        )
        raise PredictionConflict(error.code, status) from None


def frozen_prediction(record, release=None) -> FrozenPrediction:
    """Read only this current contract and its original column bindings.

    Missing old fields are unsupported facts, never invitations to fill them
    using today's review. This helper samples no clock and consults no policy.
    """
    try:
        prediction = FrozenPrediction.model_validate(record.payload)
    except (ValidationError, TypeError, ValueError, AttributeError):
        raise PredictionConflict("PREDICTION_CONTRACT_UNAVAILABLE") from None
    if (
        record.id != prediction.prediction_id
        or record.release_id != prediction.release_id
        or record.snapshot_id != prediction.snapshot_id
        or record.instrument_id != prediction.instrument_id
        or record.data_mode != prediction.data_mode
        or record.kind != prediction.kind
        or record.input_hash != prediction.input_hash
        or record.generated_at != prediction.generated_at
        or record.recorded_at != prediction.recorded_at
        or record.matures_at != prediction.valid_until
        or record.decision_date != prediction.resolved_target.start_date
        or record.id
        != digest(
            {
                "release_id": prediction.release_id,
                "kind": prediction.kind,
                "input_hash": prediction.input_hash,
            }
        )
        or (
            release is not None
            and (
                release.id != prediction.release_id
                or release.config_hash != prediction.config_hash
                or release.code_hash != prediction.strategy_code_hash
            )
        )
    ):
        raise PredictionConflict("FROZEN_TARGET_BINDING_MISMATCH")
    return prediction


def formal_fact_inputs(fact, release, snapshot, source, calendar, bars):
    sources = {}
    for bar in bars:
        evidence = bar.source_evidence
        sources[(bar.source_id, evidence["evidence_hash"])] = evidence["evidence_refs"]
    refs = {
        "snapshot_id": snapshot.id,
        "source_observation_id": source.id,
        "calendar_snapshot_id": snapshot.calendar_id,
        "calendar_id": calendar.calendar_id,
        "calendar_evidence_hash": calendar.evidence_hash,
        "cutoff": utc_string(snapshot.cutoff),
        "sample_count": len(bars),
        "bar_ids": [bar.id for bar in bars],
        "sources": [
            {"source_id": source_id, "evidence_hash": evidence_hash, "evidence_refs": list(refs)}
            for (source_id, evidence_hash), refs in sorted(sources.items())
        ],
    }
    if (
        fact.contract_hash != observation_contract.CONTRACT_HASH
        or fact.input_refs != refs
        or fact.input_hash
        != digest(
            {
                "contract": observation_contract.CONTRACT,
                "release": release.id,
                "config": release.config_hash,
                "code": release.code_hash,
                "inputs": refs,
            }
        )
    ):
        raise PredictionConflict("REGISTERED_FORMAL_INPUT_MISMATCH")


def anomalous_price_evidence(bar, *, close_at, now, reason_code):
    # A known bad revision must supersede a formerly scored revision. Unsafe
    # timestamps cannot be represented as known evidence and remain rejected.
    if any(
        not isinstance(value, datetime) or value.utcoffset() is None or value > now
        for value in (bar.completed_at, bar.received_at)
    ):
        raise PredictionConflict("INVALID_PRICE_EVIDENCE")
    anomaly_hash = digest(
        {
            "contract": "prediction-anomalous-price/v1",
            "bar_id": bar.id,
            "reported_content_hash": bar.content_hash,
            "raw_hash": bar.raw_hash,
            "source_id": bar.source_id,
            "source_evidence": bar.source_evidence,
            "normalization_version": bar.normalization_version,
            "currency": bar.currency,
            "volume_unit": bar.volume_unit,
            "price_basis": bar.price_basis,
            "instrument_id": bar.instrument_id,
            "trading_date": bar.trading_date.isoformat(),
            **{
                key: str(getattr(bar, key))
                for key in ("open", "high", "low", "close", "volume", "turnover")
            },
            "completed_at": utc_string(bar.completed_at),
            "received_at": utc_string(bar.received_at),
            "source_published_at": str(bar.source_published_at),
            "validation_error": reason_code,
        }
    )
    return PriceEvidence(
        evidence_id=bar.id,
        instrument_id=bar.instrument_id,
        trading_date=bar.trading_date,
        close_at=close_at,
        completed_at=bar.completed_at,
        available_at=bar.received_at,
        recorded_at=bar.received_at,
        close=None,
        price_basis=bar.price_basis if bar.price_basis in ("unadjusted", "adjusted") else "unknown",
        source_hash=anomaly_hash,
        status="anomalous",
    )


def check_formal_window(config, calendar: CalendarInput, start: datetime, at: datetime) -> None:
    if not (
        start + timedelta(minutes=config.timing.delay_minutes)
        <= at
        <= start + timedelta(minutes=config.timing.deadline_minutes)
    ):
        raise PredictionConflict("OUTSIDE_FORMAL_WINDOW")
    if any(item.close_at > start and item.close_at <= at for item in calendar.sessions):
        raise PredictionConflict("HISTORICAL_REQUIRES_BACKFILL")


def registered_formal_gate(session, release, snapshot, source_observation, instance, at):
    """Real issuance requires this release's actual formal fact, not a market MA seal."""
    fact = session.scalar(
        select(StrategyObservation).where(
            StrategyObservation.release_id == release.id,
            StrategyObservation.strategy_version_id == release.strategy_version_id,
            StrategyObservation.snapshot_id == snapshot.id,
            StrategyObservation.source_observation_id == source_observation.id,
            StrategyObservation.decision_date == snapshot.decision_date,
            StrategyObservation.data_mode == "real",
            StrategyObservation.kind == "formal",
            StrategyObservation.status == "valid",
            StrategyObservation.config_hash == release.config_hash,
            StrategyObservation.code_hash == release.code_hash,
            StrategyObservation.instance_revision == instance.revision,
            StrategyObservation.generated_at <= at,
            StrategyObservation.recorded_at <= at,
            StrategyObservation.valid_until > at,
        )
    )
    if fact is None:
        raise PredictionConflict("REGISTERED_FORMAL_OBSERVATION_REQUIRED")
    return fact


def issue_prediction(
    session: Session, release_id: str, snapshot_id: str, *, kind: str = "formal"
) -> PredictionRecord:
    """Use only a sealed, already published snapshot; never backdate a new prediction."""
    if kind not in ("formal", "backfill"):
        raise PredictionConflict("INVALID_PREDICTION_KIND", 422)
    verify_loaded_artifacts()
    release = lock_release(session, release_id)
    config = StrategyConfig.model_validate(release.config)
    if digest(release.config) != release.config_hash:
        raise PredictionConflict("FROZEN_CONFIG_MISMATCH")
    if config.prediction_target is None:
        raise PredictionConflict("PREDICTION_TARGET_REQUIRED", 422)
    if release.code_hash != registry.CODE_HASH:
        raise PredictionConflict("FROZEN_STRATEGY_UNAVAILABLE")
    snapshot = session.get(DataSnapshot, snapshot_id)
    if snapshot is None or snapshot.instrument_id not in config.instrument_ids:
        raise PredictionConflict("SNAPSHOT_NOT_FOUND", 404)
    existing = session.scalar(
        select(PredictionRecord).where(
            PredictionRecord.release_id == release_id,
            PredictionRecord.kind == kind,
            PredictionRecord.decision_date == snapshot.decision_date,
        )
    )
    instance = None
    if kind == "formal":
        # Match lifecycle lock order, including retries of an existing prediction.
        # An existing result remains replayable while paused/stopped; only new
        # issuance below requires running intent.
        instance = session.scalar(
            select(StrategyInstance)
            .where(StrategyInstance.release_id == release.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    identity = session.get(
        Instrument,
        snapshot.instrument_id,
        populate_existing=True,
        with_for_update={"read": True},
    )
    if identity is None:
        raise PredictionConflict("INSTRUMENT_NOT_FOUND", 404)
    if research_disabled(identity):
        raise PredictionConflict("RESEARCH_DISABLED", 403)
    if existing:
        if existing.snapshot_id != snapshot_id:
            raise PredictionConflict("PREDICTION_ALREADY_FROZEN")
        frozen_prediction(existing, release)
        return existing
    # Instrument lock waits can span the formal deadline. New issuance samples
    # its clock after every row lock; existing-result replay keeps its semantics.
    generated_at = utc_now()
    fixture_gate(session, snapshot.instrument_id, snapshot.data_mode)
    if not isinstance(snapshot.quality, dict) or snapshot.quality.get("status") != "valid":
        raise PredictionConflict("SNAPSHOT_NOT_VALID")
    sealed = session.scalar(
        select(Observation).where(
            Observation.snapshot_id == snapshot.id,
            Observation.strategy_version_id == input_contract.STRATEGY_ID,
        )
    )
    if sealed is None:
        raise PredictionConflict("SNAPSHOT_NOT_SEALED")
    calendar = session.get(CalendarSnapshot, snapshot.calendar_id)
    if calendar is None or identity.venue != calendar.venue:
        raise PredictionConflict("INSTRUMENT_CALENDAR_MISMATCH")
    if identity.timezone != calendar.timezone:
        raise PredictionConflict("INSTRUMENT_CALENDAR_MISMATCH")
    if snapshot.data_mode == "real" and identity.verification_status != "verified":
        raise PredictionConflict("IDENTITY_NOT_VERIFIED")
    calendar_input = checked_input(
        input_contract.validate_calendar_seal,
        calendar,
        identity=identity,
        mode=snapshot.data_mode,
        evidence_cutoff=snapshot.cutoff,
    )
    resolved = kernel.resolve_target(
        calendar_input, snapshot.decision_date, snapshot.cutoff, config.prediction_target
    )
    if kind == "formal":
        if instance is None or instance.desired_state != "running":
            raise PredictionConflict("STRATEGY_NOT_RUNNING")
    if release.published_at > generated_at or snapshot.cutoff > generated_at:
        raise PredictionConflict("FUTURE_INPUT")
    if kind == "formal":
        if sealed.kind != "formal":
            raise PredictionConflict("FORMAL_SNAPSHOT_REQUIRED")
        check_formal_window(config, calendar_input, resolved.start_close_at, generated_at)
    members = list(
        session.execute(
            select(SnapshotBar.position, BarRevision)
            .join(SnapshotBar, SnapshotBar.bar_id == BarRevision.id)
            .where(SnapshotBar.snapshot_id == snapshot.id)
            .order_by(SnapshotBar.position)
        )
    )
    bars = [row[1] for row in members]
    if not bars:
        raise PredictionConflict("SNAPSHOT_EMPTY")
    closes = {item.trading_date: item.close_at for item in calendar_input.sessions}
    for bar in bars:
        source_gate(bar, calendar, snapshot.data_mode)
        if (
            snapshot.data_mode == "real"
            and source_policy.REAL_PREDICTION_APPROVALS.get(bar.source_id)
            != bar.source_evidence["evidence_hash"]
        ):
            raise PredictionConflict("REAL_PREDICTION_NOT_APPROVED", 403)
        if (
            bar.instrument_id != identity.id
            or bar.currency != identity.currency
            or bar.price_basis != "unadjusted"
            or bar.completed_at < closes.get(bar.trading_date, generated_at + timedelta(days=1))
            or bar.received_at < bar.completed_at
            or bar.received_at > snapshot.cutoff
            or (
                bar.source_published_at is not None
                and not bar.completed_at <= bar.source_published_at <= bar.received_at
            )
        ):
            raise PredictionConflict("INVALID_PRICE_EVIDENCE")
    fact = None
    if kind == "formal" and snapshot.data_mode == "real":
        fact = registered_formal_gate(session, release, snapshot, sealed, instance, generated_at)
    bars = checked_input(
        input_contract.validate_snapshot_seal,
        snapshot,
        sealed,
        members,
        identity=identity,
        calendar=calendar_input,
        known_at=generated_at,
    )
    if kind == "formal" and snapshot.data_mode == "real":
        local_day = generated_at.astimezone(ZoneInfo(calendar_input.timezone)).date()
        if not calendar_input.covered_start <= local_day <= calendar_input.covered_end:
            raise PredictionConflict("CALENDAR_COVERAGE_INCOMPLETE")
        if any(
            not datetime.fromisoformat(bar.source_evidence["covered_start"]).date()
            <= local_day
            <= datetime.fromisoformat(bar.source_evidence["covered_end"]).date()
            for bar in bars
        ):
            raise PredictionConflict("SOURCE_COVERAGE_INCOMPLETE")
        formal_fact_inputs(fact, release, snapshot, sealed, calendar_input, bars)
    review_binding = None
    if snapshot.data_mode == "real":
        try:
            review_binding = use_review.current_review(
                instrument_id=identity.id,
                calendar=calendar_input,
                resolved_target=resolved,
                bars=bars,
                generated_at=generated_at,
            )
        except use_review.UseReviewRejected as error:
            raise PredictionConflict(error.code, 403) from None
    result = registry.evaluate_snapshot(
        config,
        registry.EvaluationSnapshot(
            instrument_id=identity.id,
            snapshot_id=snapshot.id,
            decision_date=snapshot.decision_date,
            decision_at=snapshot.cutoff,
            valid_until=resolved.end_close_at,
            expected_trading_dates=tuple(day for day in closes if day <= snapshot.decision_date),
            prices=tuple(
                registry.PriceSample(bar.trading_date, bar.close, bar.completed_at, bar.received_at)
                for bar in bars
            ),
        ),
    )["evaluation"]
    if result.status != "valid":
        raise PredictionConflict(result.reason_code or "PREDICTION_INPUT_INSUFFICIENT")
    if fact is not None and (
        fact.direction != result.direction
        or fact.target_weight != result.target_weight
        or fact.cash_weight != result.cash_weight
    ):
        raise PredictionConflict("REGISTERED_FORMAL_RESULT_MISMATCH")
    input_hash = digest(
        {
            "release": release.config_hash,
            "snapshot": snapshot.input_hash,
            "bar_ids": [bar.id for bar in bars],
            "calendar": calendar.id,
            "evaluation_code": kernel.CODE_HASH,
            "schema_code": kernel.SCHEMA_CODE_HASH,
            "input_contract": input_contract.CODE_HASH,
            "use_review_code": use_review.CODE_HASH,
            "use_review": review_binding.model_dump(mode="json") if review_binding else None,
        }
    )
    prediction_id = digest({"release_id": release.id, "kind": kind, "input_hash": input_hash})
    recorded_at = utc_now()
    if kind == "formal":
        # A lock wait or slow calculation must not publish beyond the original window.
        check_formal_window(config, calendar_input, resolved.start_close_at, recorded_at)
    prediction = FrozenPrediction(
        prediction_id=prediction_id,
        release_id=release.id,
        config_hash=release.config_hash,
        strategy_code_hash=release.code_hash,
        evaluation_code_hash=kernel.CODE_HASH,
        schema_code_hash=kernel.SCHEMA_CODE_HASH,
        instrument_id=identity.id,
        data_mode=snapshot.data_mode,
        kind=kind,
        use_review=review_binding,
        snapshot_id=snapshot.id,
        calendar_id=calendar_input.calendar_id,
        data_as_of=resolved.start_close_at,
        info_available_at=max(bar.received_at for bar in bars),
        generated_at=generated_at,
        recorded_at=recorded_at,
        target=config.prediction_target,
        resolved_target=resolved,
        start_close=bars[-1].close,
        valid_until=resolved.end_close_at,
        action_not_before=generated_at,
        direction=result.direction,
        target_weight=result.target_weight,
        cash_weight=result.cash_weight,
        input_hash=input_hash,
        explanation=result.explanation,
        limitations=(
            "未复权收盘价格变化，不含分红总回报；公司行动可能影响价格方向。",
            "起算价固定为生成时已知的收盘价，后续评估修订仅更新到期价格证据。",
            "方向和目标权重不是上涨概率、实际订单或账户收益。",
            *(
                ("历史补算，生成时间未回写至历史，不进入正式前瞻统计。",)
                if kind == "backfill"
                else ()
            ),
        ),
    )
    record = PredictionRecord(
        id=prediction_id,
        release_id=release.id,
        snapshot_id=snapshot.id,
        calendar_id=calendar.id,
        instrument_id=identity.id,
        data_mode=snapshot.data_mode,
        kind=kind,
        decision_date=snapshot.decision_date,
        matures_at=resolved.end_close_at,
        generated_at=generated_at,
        recorded_at=recorded_at,
        input_hash=input_hash,
        payload=prediction.model_dump(mode="json"),
    )
    session.add(record)
    session.flush()
    return record


def evaluate_record(session: Session, prediction_id: str) -> PredictionEvaluationRecord:
    verify_loaded_artifacts()
    record = session.get(PredictionRecord, prediction_id)
    if record is None:
        raise PredictionConflict("PREDICTION_NOT_FOUND", 404)
    release = lock_release(session, record.release_id)
    session.execute(
        select(PredictionRecord.id).where(PredictionRecord.id == prediction_id).with_for_update()
    )
    fixture_gate(session, record.instrument_id, record.data_mode)
    prediction = frozen_prediction(record, release)
    now = utc_now()
    calendar = session.get(CalendarSnapshot, record.calendar_id)
    identity = session.get(Instrument, record.instrument_id)
    if calendar is None or identity is None:
        raise PredictionConflict("FROZEN_TARGET_INPUT_MISSING")
    calendar_input = checked_input(
        input_contract.validate_calendar_seal,
        calendar,
        identity=identity,
        mode=record.data_mode,
        evidence_cutoff=prediction.resolved_target.cutoff,
    )
    resolved = kernel.resolve_target(
        calendar_input,
        record.decision_date,
        prediction.resolved_target.cutoff,
        prediction.target,
    )
    if (
        record.id != prediction.prediction_id
        or record.release_id != prediction.release_id
        or record.snapshot_id != prediction.snapshot_id
        or record.instrument_id != prediction.instrument_id
        or record.data_mode != prediction.data_mode
        or record.kind != prediction.kind
        or record.input_hash != prediction.input_hash
        or record.generated_at != prediction.generated_at
        or record.recorded_at != prediction.recorded_at
        or record.matures_at != resolved.end_close_at
        or prediction.calendar_id != calendar_input.calendar_id
        or prediction.resolved_target != resolved
        or prediction.config_hash != release.config_hash
        or prediction.strategy_code_hash != release.code_hash
        or prediction.recorded_at > now
    ):
        raise PredictionConflict("FROZEN_TARGET_BINDING_MISMATCH")
    bar = session.scalar(
        select(BarRevision)
        .where(
            BarRevision.instrument_id == record.instrument_id,
            BarRevision.data_mode == record.data_mode,
            BarRevision.trading_date == prediction.resolved_target.end_date,
            BarRevision.received_at <= now,
        )
        .order_by(BarRevision.received_at.desc(), BarRevision.id.desc())
        .limit(1)
    )
    evidence = None
    if bar:
        source_gate(bar, calendar, record.data_mode)
        if record.data_mode == "real":
            try:
                use_review.validate_maturity_source(
                    prediction.use_review,
                    bar,
                    instrument_id=prediction.instrument_id,
                    trading_date=resolved.end_date,
                )
            except use_review.UseReviewRejected as error:
                raise PredictionConflict(error.code, 403) from None
        try:
            checked_input(
                input_contract.validate_bar_seal,
                bar,
                identity=identity,
                calendar=calendar_input,
                mode=record.data_mode,
                receipt_cutoff=now,
            )
        except PredictionConflict as error:
            # Revoked/unapproved source access retains its explicit 403/defer
            # policy. Known malformed price evidence instead leaves the score
            # denominator by appending an anomalous evaluation, never a zero.
            if error.status == 403:
                raise
            evidence = anomalous_price_evidence(
                bar, close_at=resolved.end_close_at, now=now, reason_code=error.code
            )
        else:
            evidence = PriceEvidence(
                evidence_id=bar.id,
                instrument_id=bar.instrument_id,
                trading_date=bar.trading_date,
                close_at=resolved.end_close_at,
                completed_at=bar.completed_at,
                available_at=bar.received_at,
                recorded_at=bar.received_at,
                close=bar.close,
                price_basis=bar.price_basis,
                source_hash=bar.content_hash,
                status="valid",
            )
    previous = session.scalar(
        select(PredictionEvaluationRecord)
        .where(PredictionEvaluationRecord.prediction_id == prediction_id)
        .order_by(PredictionEvaluationRecord.version.desc())
        .limit(1)
    )
    # Time only changes the pending/matured boundary, not the identity of every retry.
    evidence_hash = digest(
        {
            "prediction": prediction_id,
            "due": now >= record.matures_at,
            "evidence": evidence.model_dump(mode="json") if evidence else None,
            "evaluation_code": kernel.CODE_HASH,
            "schema_code": kernel.SCHEMA_CODE_HASH,
        }
    )
    if previous and previous.evidence_hash == evidence_hash:
        return previous
    evaluation_id = digest({"prediction": prediction_id, "evidence": evidence_hash})
    reason = (
        None
        if previous is None
        else (
            "到期状态变化"
            if previous.status == "pending"
            else "到期价格证据新增或修订；原始预测及旧评估保留。"
        )
    )
    evaluated = kernel.evaluate_maturity(
        prediction,
        evidence,
        evaluated_at=now,
        evaluation_id=evaluation_id,
        replaces_evaluation_id=previous.id if previous else None,
        revision_reason=reason,
    )
    evaluation = PredictionEvaluationRecord(
        id=evaluation_id,
        prediction_id=prediction_id,
        version=previous.version + 1 if previous else 1,
        evaluated_at=now,
        recorded_at=utc_now(),
        status=evaluated.status,
        reason_code=evaluated.reason_code,
        evidence_hash=evidence_hash,
        revises_id=previous.id if previous else None,
        revision_reason=reason,
        payload=evaluated.model_dump(mode="json"),
    )
    session.add(evaluation)
    session.flush()
    return evaluation


def encode(value: dict) -> str:
    return (
        base64.urlsafe_b64encode(json.dumps(value, sort_keys=True, separators=(",", ":")).encode())
        .decode()
        .rstrip("=")
    )


def decode(value: str) -> dict:
    try:
        if len(value) > 2048:
            raise ValueError
        result = json.loads(
            base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)
        )
        if not isinstance(result, dict):
            raise ValueError
        return result
    except (ValueError, UnicodeError):
        raise PredictionConflict("INVALID_CONTEXT", 422) from None


def context_for(
    session: Session, release_id: str, scope: str, token: str | None
) -> tuple[dict, str]:
    release = lock_release(session, release_id)
    mode = "fixture" if release.config["instrument_ids"][0].startswith("TEST:") else "real"
    fixture_gate(session, release.config["instrument_ids"][0], mode)
    if scope not in ("formal", "backfill"):
        raise PredictionConflict("INVALID_SCOPE", 422)
    if token:
        data = decode(token)
        if set(data) != {
            "release_id",
            "scope",
            "data_mode",
            "as_of",
            "prediction_sequence",
            "evaluation_sequence",
        }:
            raise PredictionConflict("INVALID_CONTEXT", 422)
        if data["release_id"] != release_id or data["scope"] != scope or data["data_mode"] != mode:
            raise PredictionConflict("CONTEXT_MISMATCH", 422)
        try:
            moment = datetime.fromisoformat(data["as_of"])
            if moment.utcoffset() is None or moment > utc_now():
                raise ValueError
            if any(
                type(data[field]) is not int or data[field] < 0
                for field in ("prediction_sequence", "evaluation_sequence")
            ):
                raise ValueError
        except (ValueError, TypeError):
            raise PredictionConflict("INVALID_CONTEXT", 422) from None
        return data, token
    prediction_sequence = (
        session.scalar(
            select(func.max(PredictionRecord.sequence)).where(
                PredictionRecord.release_id == release_id
            )
        )
        or 0
    )
    evaluation_sequence = (
        session.scalar(
            select(func.max(PredictionEvaluationRecord.sequence))
            .join(PredictionRecord, PredictionRecord.id == PredictionEvaluationRecord.prediction_id)
            .where(PredictionRecord.release_id == release_id)
        )
        or 0
    )
    data = {
        "release_id": release_id,
        "scope": scope,
        "data_mode": mode,
        "as_of": utc_string(utc_now()),
        "prediction_sequence": prediction_sequence,
        "evaluation_sequence": evaluation_sequence,
    }
    return data, encode(data)


def evaluation_dict(item: PredictionEvaluationRecord) -> dict:
    return {
        "id": item.id,
        "version": item.version,
        "evaluated_at": utc_string(item.evaluated_at),
        "status": item.status,
        "actual_direction": item.payload["actual_direction"],
        "realized_return": item.payload["price_return"],
        "hit": item.payload["matched"],
        "reason_code": item.reason_code,
        "revises_id": item.revises_id,
        "revision_reason": item.revision_reason,
    }


def row_dict(
    item: PredictionRecord, evaluation: PredictionEvaluationRecord | None, as_of: datetime
) -> dict:
    prediction = frozen_prediction(item).model_dump(mode="json")
    resolved = prediction["resolved_target"]
    status = "pending" if item.matures_at > as_of else "awaiting_evaluation"
    if evaluation is not None and (evaluation.status != "pending" or item.matures_at > as_of):
        status = evaluation.status
    return {
        "id": item.id,
        "release_id": item.release_id,
        "instrument_id": item.instrument_id,
        "data_mode": item.data_mode,
        "kind": item.kind,
        "decision_date": item.decision_date.isoformat(),
        "start_date": resolved["start_date"],
        "end_date": resolved["end_date"],
        "start_close_at": resolved["start_close_at"],
        "matures_at": utc_string(item.matures_at),
        "generated_at": utc_string(item.generated_at),
        "recorded_at": utc_string(item.recorded_at),
        # Public cutoff is the allowed information boundary, not just the starting
        # bar's close time (already exposed separately as start_close_at).
        "data_as_of": resolved["cutoff"],
        "information_available_at": prediction["info_available_at"],
        "valid_until": prediction["valid_until"],
        "action_not_before": prediction["action_not_before"],
        "action_condition": prediction["action_condition"],
        "direction": prediction["direction"],
        "target_weight": prediction["target_weight"],
        "cash_weight": prediction["cash_weight"],
        "input_hash": item.input_hash,
        "snapshot_id": item.snapshot_id,
        "calendar_id": item.calendar_id,
        "strategy_code_hash": prediction["strategy_code_hash"],
        "evaluation_code_hash": prediction["evaluation_code_hash"],
        "schema_code_hash": prediction["schema_code_hash"],
        "use_review": prediction["use_review"],
        "config_hash": prediction["config_hash"],
        "target": prediction["target"],
        "explanation": prediction["explanation"],
        "limitations": prediction["limitations"],
        "status": status,
        "evaluation": evaluation_dict(evaluation) if evaluation else None,
    }


def visible_query(context: dict):
    return select(PredictionRecord).where(
        PredictionRecord.release_id == context["release_id"],
        PredictionRecord.kind == context["scope"],
        PredictionRecord.data_mode == context["data_mode"],
        PredictionRecord.sequence <= context["prediction_sequence"],
        PredictionRecord.recorded_at <= datetime.fromisoformat(context["as_of"]),
    )


def latest_evaluations(session: Session, context: dict) -> dict:
    # DISTINCT ON is deterministic and only reads revisions belonging to the pinned view.
    query = (
        select(PredictionEvaluationRecord)
        .join(PredictionRecord, PredictionRecord.id == PredictionEvaluationRecord.prediction_id)
        .where(
            PredictionRecord.release_id == context["release_id"],
            PredictionRecord.kind == context["scope"],
            PredictionRecord.sequence <= context["prediction_sequence"],
            PredictionEvaluationRecord.sequence <= context["evaluation_sequence"],
            PredictionEvaluationRecord.recorded_at <= datetime.fromisoformat(context["as_of"]),
        )
        .distinct(PredictionEvaluationRecord.prediction_id)
        .order_by(
            PredictionEvaluationRecord.prediction_id, PredictionEvaluationRecord.version.desc()
        )
    )
    return {row.prediction_id: row for row in session.scalars(query)}


def page(
    session: Session,
    release_id: str,
    *,
    scope: str = "formal",
    context: str | None = None,
    cursor: str | None = None,
    limit: int = 20,
) -> dict:
    data, token = context_for(session, release_id, scope, context)
    if not 1 <= limit <= 100:
        raise PredictionConflict("INVALID_LIMIT", 422)
    position = None
    if cursor:
        decoded = decode(cursor)
        if (
            set(decoded) != {"context_hash", "before"}
            or decoded["context_hash"] != digest(token)
            or type(decoded["before"]) is not int
            or decoded["before"] < 1
        ):
            raise PredictionConflict("CURSOR_CONTEXT_MISMATCH", 422)
        position = decoded["before"]
    release = session.get(StrategyRelease, release_id)
    as_of = datetime.fromisoformat(data["as_of"])
    evaluations = latest_evaluations(session, data)
    summary = {
        key: 0
        for key in (
            "total",
            "matured",
            "valid",
            "unassessable",
            "pending",
            "awaiting_evaluation",
            "missing",
            "anomalous",
            "hits",
        )
    }
    groups, overlapping, previous_end = set(), False, None
    # Server aggregation uses the complete frozen cohort, never just the visible page.
    for item in session.scalars(visible_query(data).order_by(PredictionRecord.decision_date)):
        row = row_dict(item, evaluations.get(item.id), as_of)
        summary["total"] += 1
        groups.add(item.decision_date)
        start = datetime.fromisoformat(item.payload["resolved_target"]["start_close_at"])
        overlapping |= previous_end is not None and start < previous_end
        previous_end = max(previous_end, item.matures_at) if previous_end else item.matures_at
        if row["status"] == "pending":
            summary["pending"] += 1
        else:
            summary["matured"] += 1
            if row["status"] == "evaluated":
                summary["valid"] += 1
                summary["hits"] += int(row["evaluation"]["hit"])
            else:
                summary["unassessable"] += 1
                summary[row["status"]] += 1
    with localcontext() as decimal_context:
        decimal_context.prec = 28
        summary["hit_rate"] = (
            format(Decimal(summary["hits"]) / Decimal(summary["valid"]), "f")
            if summary["valid"]
            else None
        )
    summary.update(
        small_sample=summary["valid"] < 30,
        decision_date_groups=len(groups),
        overlapping_horizons=overlapping,
    )
    query = visible_query(data).order_by(PredictionRecord.sequence.desc())
    if position:
        query = query.where(PredictionRecord.sequence < position)
    items = list(session.scalars(query.limit(limit + 1)))
    projections = read_projection.row_projections(
        session,
        items[:limit],
        evaluations,
        as_of=as_of,
        derived_approvals=REAL_DERIVED_EXPORT_APPROVALS,
    )
    return {
        "release_id": release_id,
        "instrument_id": release.config["instrument_ids"][0],
        "data_mode": data["data_mode"],
        "scope": scope,
        "target": release.config.get("prediction_target"),
        "context": token,
        "as_of": data["as_of"],
        "summary": summary,
        "issuance": read_projection.issuance_projection(
            session, release, mode=data["data_mode"], scope=scope
        ),
        "items": [
            {**row_dict(item, evaluations.get(item.id), as_of), **projections[item.id]}
            for item in items[:limit]
        ],
        "next_cursor": encode({"context_hash": digest(token), "before": items[limit - 1].sequence})
        if len(items) > limit
        else None,
        "reason_code": "PREDICTION_TARGET_REQUIRED"
        if not release.config.get("prediction_target")
        else ("NO_PREDICTIONS" if not summary["total"] else None),
    }


def evaluation_page(
    session: Session,
    prediction_id: str,
    *,
    context: str,
    cursor: str | None = None,
    limit: int = 20,
) -> dict:
    prediction = session.get(PredictionRecord, prediction_id)
    if prediction is None:
        raise PredictionConflict("PREDICTION_NOT_FOUND", 404)
    frozen_prediction(prediction)
    data, token = context_for(session, prediction.release_id, prediction.kind, context)
    if session.scalar(visible_query(data).where(PredictionRecord.id == prediction_id)) is None:
        raise PredictionConflict("PREDICTION_NOT_IN_CONTEXT", 422)
    query = (
        select(PredictionEvaluationRecord)
        .where(
            PredictionEvaluationRecord.prediction_id == prediction_id,
            PredictionEvaluationRecord.sequence <= data["evaluation_sequence"],
            PredictionEvaluationRecord.recorded_at <= datetime.fromisoformat(data["as_of"]),
        )
        .order_by(PredictionEvaluationRecord.version.desc())
    )
    if cursor:
        decoded = decode(cursor)
        if (
            set(decoded) != {"context_hash", "prediction_id", "before"}
            or decoded["context_hash"] != digest(token)
            or decoded["prediction_id"] != prediction_id
            or type(decoded["before"]) is not int
            or decoded["before"] < 1
        ):
            raise PredictionConflict("CURSOR_CONTEXT_MISMATCH", 422)
        query = query.where(PredictionEvaluationRecord.version < decoded["before"])
    if not 1 <= limit <= 100:
        raise PredictionConflict("INVALID_LIMIT", 422)
    rows = list(session.scalars(query.limit(limit + 1)))
    return {
        "prediction_id": prediction_id,
        "context": token,
        "items": [evaluation_dict(row) for row in rows[:limit]],
        "next_cursor": encode(
            {
                "context_hash": digest(token),
                "prediction_id": prediction_id,
                "before": rows[limit - 1].version,
            }
        )
        if len(rows) > limit
        else None,
    }
