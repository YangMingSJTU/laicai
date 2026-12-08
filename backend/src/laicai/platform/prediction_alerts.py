"""Read-only maturity/revision diagnostics, never issuance or evaluation work.

The immutable evaluation chain proves ordinal revisions, not queue attempts or
forecast accuracy. Source metadata is bound without loading original bar prices,
recomputing a prediction, or asking current permissions to authorize old history.
"""

import re
from collections import defaultdict
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Context, Decimal, localcontext
from hashlib import sha256
from typing import Literal
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import or_, select

from laicai.execution.accounts import AccountConflict, fixture_gate
from laicai.market.models import CalendarSnapshot, DataSnapshot, Instrument, Observation
from laicai.platform import alerts
from laicai.research.pipeline import STRATEGY_ID
from laicai.research.predictions import engine
from laicai.research.predictions.models import PredictionEvaluationRecord, PredictionRecord
from laicai.research.predictions.schemas import (
    FrozenPrediction,
    PredictionEvaluation,
    PredictionTarget,
)
from laicai.research.strategies.models import StrategyRelease

_HASH = re.compile(r"[0-9a-f]{64}\Z")
_DECIMAL = re.compile(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?\Z")
_MAX_SAFE = 9007199254740991
_ANOMALIES = {
    "EVIDENCE_TIME_ORDER_INVALID": "到期价格证据的时间顺序不一致",
    "EVIDENCE_INSTRUMENT_MISMATCH": "到期证据与原预测品种不一致",
    "EVIDENCE_TARGET_MISMATCH": "到期证据与原冻结目标时点不一致",
    "EVIDENCE_PRICE_BASIS_MISMATCH": "到期证据的价格口径不一致",
    "EVIDENCE_REPORTED_ANOMALOUS": "到期价格证据未通过核验",
    "EVIDENCE_STATUS_MISMATCH": "到期证据状态与价格内容不一致",
    "END_PRICE_NOT_POSITIVE": "到期价格不是有效正数",
}
ANOMALOUS_REASONS = frozenset(_ANOMALIES)
_SCORED = ("actual_direction", "end_close", "price_return", "matched")
_PRED_COLUMNS = (
    "id",
    "sequence",
    "release_id",
    "snapshot_id",
    "calendar_id",
    "instrument_id",
    "data_mode",
    "kind",
    "decision_date",
    "matures_at",
    "generated_at",
    "recorded_at",
    "input_hash",
    "payload",
)
_EVAL_COLUMNS = (
    "id",
    "sequence",
    "prediction_id",
    "version",
    "evaluated_at",
    "recorded_at",
    "status",
    "reason_code",
    "evidence_hash",
    "revises_id",
    "revision_reason",
    "payload",
)


class PredictionScopeRejected(ValueError):
    code = "ALERTS_FIXTURE_ISOLATION_REQUIRED"

    def __init__(self):
        super().__init__(self.code)


def _hash(value):
    if type(value) is not str or _HASH.fullmatch(value) is None:
        raise alerts.AlertsInvalid()
    return value


def _uuid(value):
    try:
        canonical = str(UUID(value))
    except (ValueError, TypeError, AttributeError):
        raise alerts.AlertsInvalid() from None
    if canonical != value:
        raise alerts.AlertsInvalid()
    return value


def _integer(value, *, maximum=None):
    if type(value) is not int or value < 1 or (maximum is not None and value > maximum):
        raise alerts.AlertsInvalid()
    return value


def _decimal(value):
    if type(value) is not str or len(value) > 128 or _DECIMAL.fullmatch(value) is None:
        raise alerts.AlertsInvalid()
    result = Decimal(value)
    if not result.is_finite():
        raise alerts.AlertsInvalid()
    return result


def _prediction(row, *, scope, checked_at):
    """Validate the existing frozen object and original source metadata, not its algorithm."""
    identifier, release_id = _hash(row["id"]), _uuid(row["release_id"])
    _integer(row["sequence"])
    prediction = FrozenPrediction.model_validate(row["payload"])
    generated = alerts._moment(row["generated_at"], checked_at)
    recorded = alerts._moment(row["recorded_at"], checked_at)
    due = row["matures_at"]
    if not isinstance(due, datetime) or due.utcoffset() is None:
        raise alerts.AlertsInvalid()
    due = due.astimezone(UTC)
    instrument = alerts._instrument(row["instrument_id"], scope)
    binding = {
        "prediction_id": identifier,
        "release_id": release_id,
        "snapshot_id": row["snapshot_id"],
        "instrument_id": instrument,
        "data_mode": scope,
        "kind": row["kind"],
        "input_hash": row["input_hash"],
        "generated_at": generated,
        "recorded_at": recorded,
        "valid_until": due,
    }
    if (
        instrument is None
        or row["data_mode"] != scope
        or row["kind"] not in {"formal", "backfill"}
        or any(getattr(prediction, key) != value for key, value in binding.items())
        or identifier
        != engine.digest(
            {"release_id": release_id, "kind": row["kind"], "input_hash": _hash(row["input_hash"])}
        )
        or row["original_release_id"] != release_id
        or type(row["release_config"]) is not dict
        or engine.digest(row["release_config"]) != _hash(row["release_config_hash"])
        or prediction.config_hash != row["release_config_hash"]
        or prediction.strategy_code_hash != _hash(row["release_code_hash"])
        or row["release_config"].get("instrument_ids") != [instrument]
        or PredictionTarget.model_validate(row["release_config"].get("prediction_target"))
        != prediction.target
        or alerts._moment(row["release_published_at"], checked_at) > generated
    ):
        raise alerts.AlertsInvalid()
    resolved = prediction.resolved_target
    cutoff = alerts._moment(row["snapshot_cutoff"], checked_at)
    if (
        row["snapshot_identity"] != _hash(row["snapshot_id"])
        or row["snapshot_instrument"] != instrument
        or row["snapshot_calendar"] != _hash(row["calendar_id"])
        or row["snapshot_mode"] != scope
        or row["snapshot_date"] != row["decision_date"]
        or type(row["decision_date"]) is not date
        or row["decision_date"] != resolved.start_date
        or cutoff != resolved.cutoff
        or cutoff > generated
        or row["snapshot_status"] != "valid"
        or row["snapshot_basis"] != "unadjusted"
        or type(row["snapshot_count"]) is not int
        or not 1 <= row["snapshot_count"] <= 5000
        or row["calendar_identity"] != row["calendar_id"]
        or row["calendar_mode"] != scope
        or row["calendar_verified"] is not True
        or row["calendar_venue"] != row["identity_venue"]
        or row["calendar_venue"] != resolved.venue
        or row["calendar_timezone"] != row["identity_timezone"]
        or row["calendar_timezone"] != resolved.timezone
        or row["canonical_calendar_id"] != prediction.calendar_id
        or row["calendar_evidence_hash"] != resolved.calendar_evidence_hash
        or alerts._moment(row["calendar_as_of"], checked_at) != resolved.calendar_as_of
        or not row["calendar_start"]
        <= resolved.start_date
        < resolved.end_date
        <= row["calendar_end"]
        or row["identity_id"] != instrument
        or row["original_observation_present"] is not True
    ):
        raise alerts.AlertsInvalid()
    return prediction


def _evaluation(row, prediction, previous, *, checked_at):
    """Bind every column/payload/hash and verify score arithmetic without source prices."""
    identifier, evidence_hash = _hash(row["id"]), _hash(row["evidence_hash"])
    _integer(row["sequence"])
    version = _integer(row["version"], maximum=_MAX_SAFE)
    evaluated = alerts._moment(row["evaluated_at"], checked_at)
    recorded = alerts._moment(row["recorded_at"], checked_at)
    payload = row["payload"]
    value = PredictionEvaluation.model_validate(payload)
    if (
        row["prediction_id"] != prediction.prediction_id
        or identifier
        != engine.digest({"prediction": prediction.prediction_id, "evidence": evidence_hash})
        or value.evaluation_id != identifier
        or value.prediction_id != prediction.prediction_id
        or value.prediction_hash != engine.digest(prediction)
        or value.evaluation_code_hash != prediction.evaluation_code_hash
        or value.schema_code_hash != prediction.schema_code_hash
        or value.evaluated_at != evaluated
        or value.status != row["status"]
        or value.reason_code != row["reason_code"]
        or value.replaces_evaluation_id != row["revises_id"]
        or value.revision_reason != row["revision_reason"]
        or value.report_hash
        != engine.digest(value.model_dump(mode="json", exclude={"report_hash"}))
        or not prediction.recorded_at <= evaluated <= recorded
        or value.predicted_direction != prediction.direction
        or _decimal(payload["start_close"]) != prediction.start_close
    ):
        raise alerts.AlertsInvalid()
    if previous is None:
        if version != 1 or row["revises_id"] is not None or row["revision_reason"] is not None:
            raise alerts.AlertsInvalid()
    elif (
        version != previous["version"] + 1
        or row["revises_id"] != previous["id"]
        or type(row["revision_reason"]) is not str
        or not row["revision_reason"].strip()
        or row["sequence"] <= previous["sequence"]
        or evaluated < previous["recorded_at"]
        or recorded < previous["recorded_at"]
    ):
        raise alerts.AlertsInvalid()
    expected = {
        "pending": {"TARGET_NOT_MATURED"},
        "missing": {"END_PRICE_MISSING"},
        "anomalous": ANOMALOUS_REASONS,
        "evaluated": {None},
    }
    if value.reason_code not in expected[value.status]:
        raise alerts.AlertsInvalid()
    if (value.status == "pending") != (evaluated < prediction.valid_until):
        raise alerts.AlertsInvalid()
    refs = (value.end_price_evidence_id, value.end_price_evidence_hash)
    if (refs[0] is None) != (refs[1] is None):
        raise alerts.AlertsInvalid()
    for reference in refs:
        if reference is not None:
            _hash(reference)
    if value.status == "evaluated":
        end_close, price_return = _decimal(payload["end_close"]), _decimal(payload["price_return"])
        with localcontext(Context(prec=40, rounding=ROUND_HALF_UP)):
            actual_return = end_close / prediction.start_close - 1
            actual = (
                "bullish"
                if actual_return >= prediction.target.up_threshold
                else "bearish"
                if actual_return <= prediction.target.down_threshold
                else "neutral"
            )
        if (
            refs[0] is None
            or end_close <= 0
            or price_return != actual_return
            or value.actual_direction != actual
            or type(payload["matched"]) is not bool
            or value.matched != (actual == prediction.direction)
        ):
            raise alerts.AlertsInvalid()
    elif any(payload[field] is not None for field in _SCORED) or (
        value.status == "anomalous" and refs[0] is None
    ):
        raise alerts.AlertsInvalid()
    return {**row, "evaluated_at": evaluated, "recorded_at": recorded}


def _public_evaluation(row):
    return (
        None
        if row is None
        else {
            "evaluation_id": row["id"],
            "version": row["version"],
            "status": row["status"],
            "evaluated_at": row["evaluated_at"],
            "recorded_at": row["recorded_at"],
        }
    )


def _project(row, revisions, *, scope, checked_at):
    prediction = _prediction(row, scope=scope, checked_at=checked_at)
    chain, seen = [], set()
    for revision in sorted(revisions, key=lambda item: item["version"]):
        validated = _evaluation(
            revision, prediction, chain[-1] if chain else None, checked_at=checked_at
        )
        if validated["id"] in seen:
            raise alerts.AlertsInvalid()
        seen.add(validated["id"])
        chain.append(validated)
    if prediction.valid_until > checked_at:
        return None
    latest = chain[-1] if chain else None
    bad = [item for item in chain if item["status"] in {"missing", "anomalous"}]
    issue = bad[-1] if bad else None
    revision_recovery = None
    if latest is None or latest["status"] == "pending":
        occurred = max(
            prediction.valid_until,
            prediction.recorded_at,
            latest["recorded_at"] if latest else prediction.recorded_at,
        )
        state, severity, reason, source = (
            "waiting",
            "info",
            "PREDICTION_EVALUATION_PENDING",
            "awaiting_evaluation",
        )
        message = "预测已到原定评估时点，尚无到期评估记录。"
        action = "核对原预测与后台评估状态；这是到期等待，不是已持久化故障，也不代表预测命中。"
        issue = None
    elif latest["status"] == "evaluated" and issue is None:
        return None
    else:
        assert issue is not None
        occurred, source = issue["recorded_at"], latest["status"]
        if issue["status"] == "missing":
            severity, reason = "info", "PREDICTION_EVIDENCE_MISSING"
            message = "到期评估缺少有效价格证据，暂不能评价原预测。"
        else:
            severity, reason = "error", "PREDICTION_EVALUATION_ANOMALOUS"
            message = f"到期评估存在异常：{_ANOMALIES[issue['reason_code']]}。"
        state = "waiting" if issue["status"] == "missing" else "active"
        action = "核对原预测和已存评估修订；不使用零价格补齐，不把价格方向当作账户收益。"
        if latest["status"] == "evaluated":
            state = "recovered"
            message = (
                "评估已补齐，原缺失记录保留。"
                if issue["status"] == "missing"
                else "异常已修订，原异常评估保留。"
            )
            action = "后续版本只证明评估依据已修订；不代表预测命中、任务尝试成功或金融账户恢复。"
            revision_recovery = {
                "evaluation_id": latest["id"],
                "version": latest["version"],
                "recorded_at": latest["recorded_at"],
            }
    return {
        "id": sha256(
            f"alerts/v1:prediction_maturity:{prediction.prediction_id}".encode()
        ).hexdigest(),
        "kind": "prediction_maturity",
        "object_id": prediction.release_id,
        "instrument_id": prediction.instrument_id,
        "occurred_at": occurred,
        "severity": severity,
        "state": state,
        "reason_code": reason,
        "message": message,
        "suggested_action": action,
        "attempt": None,
        "source_status": source,
        "recovery": None,
        "confirmation": None,
        "account_job": None,
        "comparison_job": None,
        "prediction": {
            "prediction_id": prediction.prediction_id,
            "release_id": prediction.release_id,
            "prediction_kind": prediction.kind,
            "matures_at": prediction.valid_until.astimezone(UTC),
            "evaluation": _public_evaluation(latest),
            "issue": None
            if issue is None
            else {
                "evaluation_id": issue["id"],
                "version": issue["version"],
                "status": issue["status"],
                "recorded_at": issue["recorded_at"],
            },
            "revision_recovery": revision_recovery,
        },
    }


def _predictions_statement(scope):
    original = (
        select(Observation.id)
        .where(
            Observation.snapshot_id == PredictionRecord.snapshot_id,
            Observation.instrument_id == PredictionRecord.instrument_id,
            Observation.strategy_version_id == STRATEGY_ID,
            Observation.decision_date == PredictionRecord.decision_date,
            Observation.input_hash == DataSnapshot.input_hash,
            Observation.status.in_(("bullish", "neutral")),
            Observation.observed_at >= DataSnapshot.cutoff,
            Observation.observed_at <= PredictionRecord.generated_at,
            or_(PredictionRecord.kind != "formal", Observation.kind == "formal"),
        )
        .correlate(PredictionRecord, DataSnapshot)
        .exists()
    )
    return (
        select(
            *(getattr(PredictionRecord, field) for field in _PRED_COLUMNS),
            StrategyRelease.id.label("original_release_id"),
            StrategyRelease.config.label("release_config"),
            StrategyRelease.config_hash.label("release_config_hash"),
            StrategyRelease.code_hash.label("release_code_hash"),
            StrategyRelease.published_at.label("release_published_at"),
            DataSnapshot.id.label("snapshot_identity"),
            DataSnapshot.instrument_id.label("snapshot_instrument"),
            DataSnapshot.calendar_id.label("snapshot_calendar"),
            DataSnapshot.data_mode.label("snapshot_mode"),
            DataSnapshot.decision_date.label("snapshot_date"),
            DataSnapshot.cutoff.label("snapshot_cutoff"),
            DataSnapshot.quality["status"].astext.label("snapshot_status"),
            DataSnapshot.quality["price_basis"].astext.label("snapshot_basis"),
            DataSnapshot.quality["sample_count"].label("snapshot_count"),
            CalendarSnapshot.id.label("calendar_identity"),
            CalendarSnapshot.data_mode.label("calendar_mode"),
            CalendarSnapshot.venue.label("calendar_venue"),
            CalendarSnapshot.timezone.label("calendar_timezone"),
            CalendarSnapshot.covered_start.label("calendar_start"),
            CalendarSnapshot.covered_end.label("calendar_end"),
            CalendarSnapshot.as_of.label("calendar_as_of"),
            CalendarSnapshot.verified.label("calendar_verified"),
            CalendarSnapshot.evidence["calendar_id"].astext.label("canonical_calendar_id"),
            CalendarSnapshot.evidence["evidence_hash"].astext.label("calendar_evidence_hash"),
            Instrument.id.label("identity_id"),
            Instrument.venue.label("identity_venue"),
            Instrument.timezone.label("identity_timezone"),
            original.label("original_observation_present"),
        )
        .select_from(PredictionRecord)
        .outerjoin(StrategyRelease, StrategyRelease.id == PredictionRecord.release_id)
        .outerjoin(DataSnapshot, DataSnapshot.id == PredictionRecord.snapshot_id)
        .outerjoin(CalendarSnapshot, CalendarSnapshot.id == PredictionRecord.calendar_id)
        .outerjoin(Instrument, Instrument.id == PredictionRecord.instrument_id)
        .where(PredictionRecord.data_mode == scope)
    )


def load_prediction_alerts(
    session, *, scope: Literal["real", "fixture"], checked_at: datetime
) -> list[dict]:
    if (
        scope not in {"real", "fixture"}
        or not isinstance(checked_at, datetime)
        or checked_at.utcoffset() is None
        or checked_at.utcoffset().total_seconds() != 0
    ):
        raise alerts.AlertsInvalid()
    try:
        with session.no_autoflush:
            if scope == "fixture":
                try:
                    fixture_gate(session, "TEST:alerts", test_scope=True)
                except AccountConflict:
                    raise PredictionScopeRejected() from None
            predictions = [
                dict(row) for row in session.execute(_predictions_statement(scope)).mappings()
            ]
            revisions = [
                dict(row)
                for row in session.execute(
                    select(*(getattr(PredictionEvaluationRecord, field) for field in _EVAL_COLUMNS))
                    .join(
                        PredictionRecord,
                        PredictionRecord.id == PredictionEvaluationRecord.prediction_id,
                    )
                    .where(PredictionRecord.data_mode == scope)
                ).mappings()
            ]
        by_id, grouped = {}, defaultdict(list)
        for prediction in predictions:
            if prediction["id"] in by_id:
                raise alerts.AlertsInvalid()
            by_id[prediction["id"]] = prediction
        for revision in revisions:
            if revision["prediction_id"] not in by_id:
                raise alerts.AlertsInvalid()
            grouped[revision["prediction_id"]].append(revision)
        result = []
        for identifier, row in by_id.items():
            item = _project(row, grouped[identifier], scope=scope, checked_at=checked_at)
            if item is not None:
                result.append(item)
        return sorted(result, key=lambda item: (item["occurred_at"], item["id"]), reverse=True)
    except PredictionScopeRejected:
        raise
    except (ValidationError, ValueError, TypeError, KeyError, AttributeError, ArithmeticError):
        raise alerts.AlertsInvalid() from None
