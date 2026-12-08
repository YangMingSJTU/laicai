"""One reviewed, local sealed-input recipe. No provider, upload or queue entry point."""

import copy
import re
from datetime import UTC, datetime

from sqlalchemy import text
from sqlalchemy.orm import Session

from laicai.market import history
from laicai.platform.health import SCHEMA_REVISION
from laicai.research.backtest.types import input_to_dict
from laicai.research.backtests import baostock_dataset as converter
from laicai.research.backtests import baostock_review as review
from laicai.research.backtests import service
from laicai.research.backtests.dataset_preparation_schemas import (
    LABEL,
    REASONS,
    Candidate,
    Preparation,
    Registration,
    ReviewedRegistration,
    uuid_string,
)
from laicai.research.backtests.models import BacktestDataset
from laicai.research.strategies.models import StrategyRelease
from laicai.research.strategies.schemas import StrategyConfig
from laicai.research.strategies.service import digest as config_digest

COMPATIBILITY = frozenset(
    {"FROZEN_STRATEGY_UNAVAILABLE", "DATASET_TIMING_MISMATCH", "DATASET_INTERVAL_MISMATCH"}
)


def utc_now():
    return datetime.now(UTC)


def _reject(code, status=503):
    raise service.BacktestConflict(code, status)


def _release(session, release_id):
    uuid_string(release_id)
    release = session.get(StrategyRelease, release_id, populate_existing=True)
    if release is None:
        _reject("RELEASE_NOT_FOUND", 404)
    config = StrategyConfig.model_validate(release.config)
    if (
        release.id != release_id
        or config.model_dump(mode="json") != release.config
        or config_digest(release.config) != release.config_hash
        or not re.fullmatch(r"[0-9a-f]{64}", release.code_hash)
        or not isinstance(release.published_at, datetime)
        or release.published_at.utcoffset() is None
        or release.published_at > utc_now()
    ):
        _reject("DATASET_PREPARATION_STORAGE_INVALID")
    return release, config


def _summary(spec):
    frozen = input_to_dict(spec)
    staged = BacktestDataset(
        id=service.dataset_content_id(spec, review.EVIDENCE),
        instrument_id=spec.instrument_id,
        label=LABEL,
        data_mode=spec.data_mode,
        input=frozen,
        evidence=copy.deepcopy(review.EVIDENCE),
        derived_export_allowed=False,
    )
    return Candidate.model_validate(
        {
            "snapshot_id": spec.snapshot_hash,
            "warmup_start": review.WARMUP_DATE,
            "label": LABEL,
            "data_mode": spec.data_mode,
            "currency": spec.currency,
            **{
                key: frozen[key]
                for key in (
                    "start_at",
                    "end_at",
                    "availability_policy",
                    "decision_delay_minutes",
                    "rules",
                    "corporate_action_coverage",
                )
            },
            "basis": service.dataset_basis(staged),
            "derived_export_allowed": False,
        }
    ).model_dump(mode="json")


def _review_admitted():
    # Membership permits this historical recipe; False restricts derived exports.
    if (
        review.EVIDENCE_HASH not in service.REAL_EXECUTION_APPROVALS
        or service.REAL_EXECUTION_APPROVALS[review.EVIDENCE_HASH] is not False
    ):
        _reject("EXECUTION_DATA_NOT_APPROVED", 403)


def preview(session, release_id):
    release, config = _release(session, release_id)
    instrument = config.instrument_ids[0]
    result = {
        "contract": "backtest-dataset-preparation/v1",
        "release_id": release_id,
        "instrument_id": instrument,
        "checked_at": None,
        "state": "no_input",
        "reason_code": "SEALED_INPUT_REQUIRED",
        "review_id": review.EVIDENCE["kind"],
        "review_hash": review.EVIDENCE_HASH,
        "view_context_id": None,
        "dataset_id": None,
        "candidate": None,
    }

    def done():
        result["checked_at"] = utc_now().isoformat()
        return Preparation.model_validate(result).model_dump(mode="json")

    if instrument != review.EVIDENCE["instrument_id"]:
        result.update(state="blocked", reason_code="DATASET_INSTRUMENT_UNSUPPORTED")
        return done()
    service.check_research(session, instrument, lock=False)
    try:
        # load_view pins the latest fixed-MA snapshot, even if that newest input
        # is unusable. Never filter success/status then fall back to an old seal.
        view = history.load_view(session, instrument)
    except history.coverage.CoverageRejected:
        result.update(state="blocked", reason_code="SEALED_INPUT_MISMATCH")
        return done()
    if view is None:
        return done()
    result["view_context_id"] = view.id
    try:
        _review_admitted()
        spec = converter._build_input(session, view.id, check_capability=False)
    except history.HistoryRejected:
        result.update(state="blocked", reason_code="SEALED_INPUT_MISMATCH")
        return done()
    except service.BacktestConflict as error:
        if error.code not in REASONS:
            raise
        result.update(state="blocked", reason_code=error.code)
        return done()
    candidate = _summary(spec)
    identifier = service.dataset_content_id(spec, review.EVIDENCE)
    result.update(candidate=candidate, dataset_id=identifier)
    existing = session.get(BacktestDataset, identifier, populate_existing=True)
    if existing is not None:
        service.validate_registered_dataset(existing, spec, label=LABEL, evidence=review.EVIDENCE)
    try:
        service.check_release_input(release, spec)
    except service.BacktestConflict as error:
        if error.code not in COMPATIBILITY:
            raise
        result.update(state="blocked", reason_code=error.code)
        return done()
    result.update(state="registered" if existing is not None else "ready", reason_code=None)
    return done()


def register(session, body):
    body = ReviewedRegistration.model_validate(body.model_dump(mode="python"))
    if body.review_hash != review.EVIDENCE_HASH:
        _reject("DATASET_REVIEW_MISMATCH", 422)
    release, config = _release(session, body.release_id)
    if config.instrument_ids != (review.EVIDENCE["instrument_id"],):
        _reject("DATASET_INSTRUMENT_UNSUPPORTED", 422)
    service.check_research(session, config.instrument_ids[0], lock=True)
    _review_admitted()
    # Explicit pinned context only. A later publication must never redirect the
    # user's tuple to another snapshot or silently change a lost-response retry.
    try:
        spec = converter._build_input(session, body.view_context_id, check_capability=False)
    except history.HistoryRejected:
        _reject("DATASET_PREPARATION_CHANGED", 409)
    service.check_release_input(release, spec)
    if service.dataset_content_id(spec, review.EVIDENCE) != body.expected_dataset_id:
        _reject("DATASET_PREPARATION_CHANGED", 409)
    dataset = service.register_dataset(
        session, spec, label=LABEL, evidence=copy.deepcopy(review.EVIDENCE)
    )
    service.validate_registered_dataset(dataset, spec, label=LABEL, evidence=review.EVIDENCE)
    return Registration.model_validate(
        {
            "contract": "backtest-dataset-registration/v1",
            "release_id": release.id,
            "view_context_id": body.view_context_id,
            "dataset": service.dataset_dict(dataset),
        }
    ).model_dump(mode="json")


def _schema(session):
    if list(session.scalars(text("SELECT version_num FROM public.alembic_version"))) != [
        SCHEMA_REVISION
    ]:
        _reject("DATABASE_UNAVAILABLE")


def read(engine, release_id):
    if engine is None:
        _reject("DATABASE_NOT_CONFIGURED")
    with engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
        with connection.begin():
            connection.execute(text("SET TRANSACTION READ ONLY"))
            with Session(connection, autoflush=False) as session:
                _schema(session)
                result = preview(session, release_id)
    return result


def write(engine, body):
    if engine is None:
        _reject("DATABASE_NOT_CONFIGURED")
    with Session(engine, autoflush=False) as session, session.begin():
        _schema(session)
        result = register(session, body)
    # Commit and Session.__exit__ both finished. Never publish a staged ID from
    # a finally block, and never claim rollback when either outcome is unknown.
    return result
