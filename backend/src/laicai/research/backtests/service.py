"""Freeze validated releases and execution evidence; never infer missing market rules."""

import hashlib
import json
import platform
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from importlib.metadata import version
from pathlib import Path
from uuid import uuid4

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from laicai.market.capabilities import research_disabled
from laicai.market.models import Instrument
from laicai.research.backtest.types import FrozenStrategy, input_from_dict, input_to_dict
from laicai.research.backtests.baostock_review import EVIDENCE_HASH as BAOSTOCK_EXECUTION_REVIEW
from laicai.research.backtests.jobs import enqueue, utc_now
from laicai.research.backtests.models import BacktestDataset, BacktestReportRecord, BacktestRun
from laicai.research.backtests.schemas import CreateBacktest
from laicai.research.strategies.models import StrategyRelease
from laicai.research.strategies.registry import CODE_HASH
from laicai.research.strategies.schemas import StrategyConfig

# Audited evidence digest -> derived export permission. No environment/API bypass.
# Execution evidence includes source use rights, rules, calendar and action coverage.
REAL_EXECUTION_APPROVALS: dict[str, bool] = {BAOSTOCK_EXECUTION_REVIEW: False}


class BacktestConflict(ValueError):
    def __init__(self, code: str, status: int = 409):
        self.code, self.status = code, status
        super().__init__(code)


def digest(value) -> str:
    return hashlib.sha256(
        json.dumps(
            value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
        ).encode()
    ).hexdigest()


def environment_manifest() -> dict:
    from laicai.research.backtest.engine import (
        ENGINE_CODE_HASH,
        EXECUTION_CODE_HASH,
        INPUT_CONTRACT_CODE_HASH,
    )

    base = Path(__file__).resolve().parents[2]
    files = (
        base / "execution/kernel.py",
        base / "research/backtest/engine.py",
        base / "research/backtest/types.py",
        base / "research/strategies/registry.py",
    )
    lock = Path(__file__).resolve().parents[4] / "uv.lock"
    hashes = {
        str(path.relative_to(base)).replace("\\", "/"): hashlib.sha256(
            path.read_text(encoding="utf-8").encode()
        ).hexdigest()
        for path in files
    }
    loaded_hashes = {
        "execution/kernel.py": EXECUTION_CODE_HASH,
        "research/backtest/engine.py": ENGINE_CODE_HASH,
        "research/backtest/types.py": INPUT_CONTRACT_CODE_HASH,
        "research/strategies/registry.py": CODE_HASH,
    }
    if hashes != loaded_hashes:
        # A long-lived process must restart after edits, not label old loaded code as new code.
        raise ValueError("loaded calculation code differs from files on disk")
    return {
        "python": platform.python_version(),
        "implementation": platform.python_implementation(),
        "packages": {name: version(name) for name in ("pydantic", "sqlalchemy", "psycopg")},
        "dependency_lock_hash": hashlib.sha256(lock.read_bytes()).hexdigest(),
        "execution_code_hash": EXECUTION_CODE_HASH,
        "strategy_code_hash": CODE_HASH,
        "source_hashes": hashes,
    }


def check_dataset(session: Session, dataset: BacktestDataset) -> None:
    if dataset.data_mode == "fixture":
        database = session.scalar(text("SELECT current_database()"))
        if "test" not in database.lower().split("_") or not dataset.instrument_id.startswith(
            "TEST:"
        ):
            raise BacktestConflict("FIXTURE_DATABASE_REQUIRED", 403)
    elif digest(dataset.evidence) not in REAL_EXECUTION_APPROVALS:
        raise BacktestConflict("EXECUTION_DATA_NOT_APPROVED", 403)
    else:
        # An approved source label cannot bless arbitrary prices or a wider interval.
        # Rebuild against the exact sealed snapshot; immutable history remains readable
        # without decoding old inputs through this new-work gate.
        from laicai.market.models import Observation
        from laicai.research.backtests.baostock_dataset import _build_input
        from laicai.research.pipeline import STRATEGY_ID

        anchor = session.scalar(
            select(Observation).where(
                Observation.snapshot_id == dataset.input["snapshot_hash"],
                Observation.instrument_id == dataset.instrument_id,
                Observation.strategy_version_id == STRATEGY_ID,
            )
        )
        if anchor is None or digest(dataset.evidence) != BAOSTOCK_EXECUTION_REVIEW:
            raise BacktestConflict("EXECUTION_DATA_NOT_APPROVED", 403)
        context = f"v1:{anchor.snapshot_id}:none:{anchor.sequence}"
        expected = replace(
            _build_input(session, context, check_capability=False), dataset_id=dataset.id
        )
        if dataset.input != input_to_dict(expected):
            raise BacktestConflict("SEALED_INPUT_MISMATCH", 422)


def check_research(session: Session, instrument_id: str, *, lock: bool = False) -> None:
    """Fence new work, not reads of history. Writers lock run before instrument."""
    instrument = session.get(
        Instrument,
        instrument_id,
        populate_existing=True,
        with_for_update={"read": True} if lock else None,
    )
    if research_disabled(instrument):
        raise BacktestConflict("RESEARCH_DISABLED", 403)


def dataset_content_id(spec, evidence: dict) -> str:
    """The original content address, independent of adapter placeholder or receipt time."""
    spec = input_from_dict(input_to_dict(spec))
    if not isinstance(evidence, dict) or not evidence:
        raise BacktestConflict("DATASET_METADATA_REQUIRED", 422)
    payload = input_to_dict(spec)
    payload["dataset_id"] = "content-addressed"
    return digest({"input": payload, "evidence": evidence})


def validate_registered_dataset(dataset, spec, *, label: str, evidence: dict, now=None):
    """A content conflict never refreshes or silently reinterprets the existing row."""
    identity = dataset_content_id(spec, evidence)
    expected = input_to_dict(replace(spec, dataset_id=identity))
    allowed = spec.data_mode == "fixture" or REAL_EXECUTION_APPROVALS.get(digest(evidence), False)
    checked_at = utc_now() if now is None else now
    original_content_matches = False
    if dataset is not None and type(dataset.input) is dict and type(dataset.evidence) is dict:
        try:
            original_content_matches = (
                digest(
                    {
                        "input": {**dataset.input, "dataset_id": "content-addressed"},
                        "evidence": dataset.evidence,
                    }
                )
                == identity
            )
        except (ValueError, TypeError):
            pass
    if (
        dataset is None
        or not original_content_matches
        or dataset.id != identity
        or dataset.instrument_id != spec.instrument_id
        or dataset.label != label.strip()
        or dataset.data_mode != spec.data_mode
        or type(dataset.input) is not dict
        or dataset.input != expected
        or type(dataset.evidence) is not dict
        or dataset.evidence != evidence
        or type(dataset.derived_export_allowed) is not bool
        or dataset.derived_export_allowed is not allowed
        or not isinstance(dataset.created_at, datetime)
        or dataset.created_at.utcoffset() is None
        or not isinstance(checked_at, datetime)
        or checked_at.utcoffset() is None
        or dataset.created_at > checked_at
        or (
            spec.data_mode == "real"
            and any(bar.captured_at > dataset.created_at for bar in spec.bars)
        )
    ):
        raise BacktestConflict("DATASET_STORED_INVALID", 503)
    input_from_dict(dataset.input)
    return dataset


def register_dataset(session: Session, spec, *, label: str, evidence: dict) -> BacktestDataset:
    """Adapter-only registration. No uploaded execution input is admitted."""
    spec = input_from_dict(input_to_dict(spec))
    if not label.strip() or len(label) > 160 or not isinstance(evidence, dict) or not evidence:
        raise BacktestConflict("DATASET_METADATA_REQUIRED", 422)
    identity = dataset_content_id(spec, evidence)
    spec = replace(spec, dataset_id=identity)
    allowed = spec.data_mode == "fixture" or REAL_EXECUTION_APPROVALS.get(digest(evidence), False)
    dataset = BacktestDataset(
        id=identity,
        instrument_id=spec.instrument_id,
        label=label.strip(),
        data_mode=spec.data_mode,
        input=input_to_dict(spec),
        evidence=evidence,
        derived_export_allowed=allowed,
        created_at=utc_now(),
    )
    check_dataset(session, dataset)
    session.execute(
        insert(BacktestDataset)
        .values(
            **{
                key: getattr(dataset, key)
                for key in (
                    "id",
                    "instrument_id",
                    "label",
                    "data_mode",
                    "input",
                    "evidence",
                    "derived_export_allowed",
                    "created_at",
                )
            }
        )
        .on_conflict_do_nothing(index_elements=[BacktestDataset.id])
    )
    return validate_registered_dataset(
        session.get(BacktestDataset, identity, populate_existing=True),
        spec,
        label=label,
        evidence=evidence,
    )


def dataset_basis(dataset: BacktestDataset) -> dict:
    """Public provenance summary, frozen into each new request; never raw OHLC."""
    spec = input_from_dict(dataset.input)
    received = [bar.captured_at for bar in spec.bars]
    return {
        "label": dataset.label,
        "price_basis": "unadjusted",
        "bar_count": len(spec.bars),
        "captured_from": min(received).astimezone(UTC).isoformat() if received else None,
        "captured_through": max(received).astimezone(UTC).isoformat() if received else None,
        "unknown_publication_count": sum(bar.available_at is None for bar in spec.bars),
        "source_refs": dataset.evidence.get("public_refs", []),
        "execution_model": "daily_open_proxy",
    }


def dataset_dict(dataset: BacktestDataset) -> dict:
    spec = dataset.input
    return {
        "id": dataset.id,
        "label": dataset.label,
        "instrument_id": dataset.instrument_id,
        "data_mode": dataset.data_mode,
        "currency": spec["currency"],
        "start_at": spec["start_at"],
        "end_at": spec["end_at"],
        "availability_policy": spec["availability_policy"],
        "decision_delay_minutes": spec["decision_delay_minutes"],
        "rules": spec["rules"],
        "corporate_action_coverage": spec["corporate_action_coverage"],
        "derived_export_allowed": dataset.derived_export_allowed,
        "created_at": dataset.created_at.astimezone(UTC).isoformat(),
        "basis": dataset_basis(dataset),
    }


def _release_input_config(release: StrategyRelease, instrument_id):
    config = StrategyConfig.model_validate(release.config)
    if list(config.instrument_ids) != [instrument_id]:
        raise BacktestConflict("INSTRUMENT_MISMATCH", 422)
    if release.code_hash != CODE_HASH:
        raise BacktestConflict("FROZEN_STRATEGY_UNAVAILABLE")
    return config


def _input_timing(config, frozen_input):
    if config.timing.delay_minutes != frozen_input.decision_delay_minutes:
        raise BacktestConflict("DATASET_TIMING_MISMATCH", 422)
    decision_clocks = {
        item.closes_at + timedelta(minutes=config.timing.delay_minutes)
        for item in frozen_input.calendar.sessions
    }
    if frozen_input.start_at not in decision_clocks or frozen_input.end_at not in decision_clocks:
        raise BacktestConflict("DATASET_INTERVAL_MISMATCH", 422)


def check_release_input(release: StrategyRelease, frozen_input):
    """Shared original compatibility gate; it neither edits a release nor replays finance."""
    config = _release_input_config(release, frozen_input.instrument_id)
    _input_timing(config, frozen_input)
    return config


def create_run(session: Session, body: CreateBacktest, task) -> BacktestRun:
    body = CreateBacktest.model_validate(body.model_dump(mode="python"))
    command = body.model_dump(mode="json", exclude={"idempotency_key"})
    fingerprint = digest(command)
    # Replayed receipts do not enqueue again, but cannot claim a disabled capability.
    previous = session.scalar(
        select(BacktestRun).where(BacktestRun.idempotency_key == body.idempotency_key)
    )
    if previous is not None:
        if previous.request_hash != fingerprint:
            raise BacktestConflict("IDEMPOTENCY_CONFLICT")
        previous = session.get(
            BacktestRun, previous.id, populate_existing=True, with_for_update=True
        )
        check_research(session, previous.request["input"]["instrument_id"], lock=True)
        return previous
    release = session.get(StrategyRelease, body.release_id)
    dataset = session.get(BacktestDataset, body.dataset_id)
    if release is None:
        raise BacktestConflict("RELEASE_NOT_FOUND", 404)
    if dataset is None:
        raise BacktestConflict("DATASET_NOT_FOUND", 404)
    check_research(session, dataset.instrument_id)
    check_dataset(session, dataset)
    config = _release_input_config(release, dataset.instrument_id)
    frozen_input = input_from_dict(dataset.input)
    _input_timing(config, frozen_input)
    if body.replaces_report_id:
        previous_report = session.get(BacktestReportRecord, body.replaces_report_id)
        if previous_report is None:
            raise BacktestConflict("REPORT_NOT_FOUND", 404)
        prior_run = session.get(BacktestRun, previous_report.run_id)
        prior_dataset = session.get(BacktestDataset, prior_run.dataset_id)
        if prior_dataset.instrument_id != dataset.instrument_id:
            raise BacktestConflict("REVISION_INSTRUMENT_MISMATCH", 422)
        if not body.revision_reason or not body.revision_reason.strip():
            raise BacktestConflict("REVISION_REASON_REQUIRED", 422)
    elif body.revision_reason:
        raise BacktestConflict("REVISION_TARGET_REQUIRED", 422)
    spec = replace(
        frozen_input,
        initial_cash=body.initial_cash,
        benchmark_budget=body.initial_cash,
        strategy=FrozenStrategy(
            release.id,
            config.algorithm_id,
            tuple(sorted(config.parameters.items())),
            release.code_hash,
            config.risk.max_position_weight,
            config.risk.min_cash_weight,
            config.minimum_history,
        ),
    )
    frozen = {
        "input": input_to_dict(spec),
        "strategy_config": release.config,
        "data_mode": dataset.data_mode,
        "replaces_report_id": body.replaces_report_id,
        "revision_reason": body.revision_reason,
        "dataset_basis": dataset_basis(dataset),
    }
    now = utc_now()
    try:
        environment = environment_manifest()
    except (OSError, ValueError):
        raise BacktestConflict("FROZEN_ENVIRONMENT_UNAVAILABLE", 503) from None
    inserted = session.execute(
        insert(BacktestRun)
        .values(
            id=str(uuid4()),
            idempotency_key=body.idempotency_key,
            request_hash=fingerprint,
            release_id=release.id,
            dataset_id=dataset.id,
            request=frozen,
            environment=environment,
            status="queued",
            attempt=0,
            created_at=now,
            updated_at=now,
        )
        .on_conflict_do_nothing(index_elements=[BacktestRun.idempotency_key])
        .returning(BacktestRun.id)
    )
    fresh = inserted.scalar_one_or_none()
    run = session.scalar(
        select(BacktestRun)
        .where(BacktestRun.idempotency_key == body.idempotency_key)
        .with_for_update()
    )
    if run.request_hash != fingerprint:
        raise BacktestConflict("IDEMPOTENCY_CONFLICT")
    check_research(session, dataset.instrument_id, lock=True)
    if fresh:
        enqueue(session, run, task, now)
    return run


def run_dict(run: BacktestRun) -> dict:
    spec = run.request["input"]
    return {
        **{
            key: getattr(run, key)
            for key in (
                "id",
                "release_id",
                "dataset_id",
                "status",
                "reason_code",
                "attempt",
                "report_id",
            )
        },
        "kind": "historical_backtest",
        "created_at": run.created_at.astimezone(UTC).isoformat(),
        "updated_at": run.updated_at.astimezone(UTC).isoformat(),
        "data_mode": run.request["data_mode"],
        "instrument_id": spec["instrument_id"],
        "currency": spec["currency"],
        "start_at": spec["start_at"],
        "end_at": spec["end_at"],
        "initial_cash": spec["initial_cash"],
    }
