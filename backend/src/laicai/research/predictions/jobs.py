"""Bounded, idempotent worker sweeps; opening a browser never creates or evaluates predictions.

The immutable source tables are the durable work list. Interrupted sweeps retry next
minute; the release lock, unique issuance key and revision-chain trigger fence races.
No network I/O or mutable clock is accepted from HTTP clients.
"""

import json
import logging
from datetime import timedelta

from pydantic import ValidationError
from sqlalchemy import Date, cast, func, or_, select, tuple_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from laicai.market.models import BarRevision, DataSnapshot, Observation
from laicai.platform.models import PlatformMetadata
from laicai.research.predictions import service
from laicai.research.predictions.engine import PredictionRejected
from laicai.research.predictions.models import PredictionEvaluationRecord, PredictionRecord
from laicai.research.strategies.models import StrategyInstance, StrategyRelease
from laicai.research.strategies.observation_models import StrategyObservation
from laicai.research.strategies.registry import StrategyInputError

EXPECTED = (service.PredictionConflict, PredictionRejected, ValidationError, StrategyInputError)
logger = logging.getLogger(__name__)


def batch(session, key, query, ordering, *, limit):
    """Claim a rotating keyset, including deferred work, across process restarts.

    Cursors advance before processing. A crash skips only to the next cycle, never
    removes a candidate. Two scanners claim separate slices under one short lock.
    """
    session.execute(insert(PlatformMetadata).values(key=key, value="[]").on_conflict_do_nothing())
    cursor = session.scalar(
        select(PlatformMetadata).where(PlatformMetadata.key == key).with_for_update()
    )
    previous = json.loads(cursor.value)
    query = query.order_by(*ordering)
    selected = query.where(tuple_(*ordering) > tuple_(*previous)) if previous else query
    rows = list(session.execute(selected.limit(limit)))
    if not rows and previous:
        rows = list(session.execute(query.limit(limit)))
    cursor.value = (
        json.dumps(list(rows[-1][: len(ordering)]), separators=(",", ":")) if rows else "[]"
    )
    session.flush()
    return rows


def scan(engine, *, limit: int = 100) -> dict:
    if not 1 <= limit <= 500:
        raise ValueError("A sweep limit between 1 and 500 is required")
    now = service.utc_now()
    counts = {"issued": 0, "evaluated": 0, "deferred": 0}
    with Session(engine) as session, session.begin():
        candidates = batch(
            session,
            "prediction:issuance_cursor",
            select(StrategyRelease.id, DataSnapshot.id)
            .join(StrategyInstance, StrategyInstance.release_id == StrategyRelease.id)
            .join(
                DataSnapshot,
                DataSnapshot.instrument_id == StrategyRelease.config["instrument_ids"][0].astext,
            )
            .join(Observation, Observation.snapshot_id == DataSnapshot.id)
            .where(
                StrategyInstance.desired_state == "running",
                StrategyRelease.config["prediction_target"].is_not(None),
                StrategyRelease.config["prediction_target"].astext != "null",
                Observation.kind == "formal",
                or_(
                    DataSnapshot.data_mode == "fixture",
                    select(StrategyObservation.id)
                    .where(
                        StrategyObservation.release_id == StrategyRelease.id,
                        StrategyObservation.snapshot_id == DataSnapshot.id,
                        StrategyObservation.kind == "formal",
                        StrategyObservation.status == "valid",
                        StrategyObservation.data_mode == "real",
                        StrategyObservation.instance_revision == StrategyInstance.revision,
                    )
                    .exists(),
                ),
                DataSnapshot.cutoff >= now - timedelta(hours=6),
                DataSnapshot.cutoff <= now,
                ~select(PredictionRecord.id)
                .where(
                    PredictionRecord.release_id == StrategyRelease.id,
                    PredictionRecord.decision_date == DataSnapshot.decision_date,
                    PredictionRecord.kind == "formal",
                )
                .exists(),
            ),
            (StrategyRelease.id, DataSnapshot.id),
            limit=limit,
        )
    for release_id, snapshot_id in candidates:
        try:
            with Session(engine) as session, session.begin():
                service.issue_prediction(session, release_id, snapshot_id)
            counts["issued"] += 1
        except EXPECTED:
            counts["deferred"] += 1
    # Scan changed evidence instead of re-inserting identical missing reports every minute.
    latest = (
        select(
            PredictionEvaluationRecord.prediction_id.label("prediction_id"),
            PredictionEvaluationRecord.status.label("status"),
            PredictionEvaluationRecord.payload["end_price_evidence_id"].astext.label("bar_id"),
        )
        .distinct(PredictionEvaluationRecord.prediction_id)
        .order_by(
            PredictionEvaluationRecord.prediction_id, PredictionEvaluationRecord.version.desc()
        )
        .subquery()
    )
    newest_bar = (
        select(BarRevision.id)
        .where(
            BarRevision.instrument_id == PredictionRecord.instrument_id,
            BarRevision.data_mode == PredictionRecord.data_mode,
            BarRevision.trading_date
            == cast(PredictionRecord.payload["resolved_target"]["end_date"].astext, Date),
            BarRevision.received_at <= now,
        )
        .order_by(BarRevision.received_at.desc(), BarRevision.id.desc())
        .limit(1)
        .correlate(PredictionRecord)
        .scalar_subquery()
    )
    with Session(engine) as session, session.begin():
        due = batch(
            session,
            "prediction:maturity_cursor",
            select(PredictionRecord.sequence, PredictionRecord.id)
            .outerjoin(latest, latest.c.prediction_id == PredictionRecord.id)
            .where(
                PredictionRecord.matures_at <= now,
                or_(
                    latest.c.prediction_id.is_(None),
                    latest.c.status == "pending",
                    func.coalesce(newest_bar, "") != func.coalesce(latest.c.bar_id, ""),
                ),
            ),
            (PredictionRecord.sequence,),
            limit=limit,
        )
    for _, prediction_id in due:
        try:
            with Session(engine) as session, session.begin():
                service.evaluate_record(session, prediction_id)
            counts["evaluated"] += 1
        except EXPECTED:
            counts["deferred"] += 1
    if counts["deferred"]:
        logger.info("Prediction sweep retained %s gated or incomplete items", counts["deferred"])
    return counts
