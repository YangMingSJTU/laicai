"""Hash/identity proofs over immutable artifacts, never task rows or calculations."""

import re

from sqlalchemy import select

from laicai.market.models import DataSnapshot, Observation, SnapshotBar, StrategyVersion
from laicai.platform.task_source_contract import AttemptState, BacktestRunState, ResearchRunState
from laicai.platform.task_transition_contract import (
    TaskResultProof,
    captured_identity,
    task_identity,
)
from laicai.research import pipeline
from laicai.research.backtest import engine as backtest_engine
from laicai.research.backtests import service as backtest_service
from laicai.research.backtests.models import BacktestDataset, BacktestReportRecord
from laicai.research.strategies.models import StrategyRelease
from laicai.research.strategies.observation_models import StrategyObservation

_HASH = re.compile(r"[0-9a-f]{64}\Z")


def _proof(kind, reason, run=None, attempt=None, artifact_id=None):
    return TaskResultProof(
        status="verified" if reason == "VERIFIED" else "unverified",
        reason=reason,
        artifact_kind={
            "market_research": "observation",
            "registered_observation": "strategy_observation",
            "backtest": "backtest_report",
        }[kind],
        artifact_id=(
            artifact_id if isinstance(artifact_id, str) and _HASH.fullmatch(artifact_id) else None
        ),
        run_source_event_id=run.id if run else None,
        attempt_source_event_id=attempt.id if attempt else None,
        verification="hash_and_captured_identity",
    )


def _snapshot(session, row):
    snapshot = session.get(DataSnapshot, row.snapshot_id)
    if snapshot is None:
        return None, "MISSING_REFERENCE"
    if (
        snapshot.instrument_id != row.instrument_id
        or snapshot.data_mode != row.data_mode
        or snapshot.decision_date != row.decision_date
    ):
        return None, "IDENTITY_MISMATCH"
    if not isinstance(snapshot.quality, dict) or snapshot.quality.get("status") != "valid":
        return None, "INCOMPLETE_RESULT"
    if snapshot.id != pipeline.digest(
        {"input_hash": snapshot.input_hash, "cutoff": pipeline.utc_string(snapshot.cutoff)}
    ):
        return None, "HASH_MISMATCH"
    return snapshot, None


def _market(session, row):
    if row.observation_id is None or row.snapshot_id is None:
        return "MISSING_REFERENCE", row.observation_id
    artifact = session.get(Observation, row.observation_id)
    if artifact is None:
        return "MISSING_REFERENCE", row.observation_id
    if artifact.run_id != row.id or artifact.attempt != row.attempt:
        return "REUSED_RESULT", artifact.id
    snapshot, reason = _snapshot(session, row)
    if reason:
        return reason, artifact.id
    if (
        artifact.instrument_id != row.instrument_id
        or artifact.decision_date != row.decision_date
        or artifact.snapshot_id != snapshot.id
        or artifact.input_hash != snapshot.input_hash
        or artifact.strategy_version_id != pipeline.STRATEGY_ID
        or artifact.observed_at != row.updated_at
        or snapshot.cutoff > artifact.observed_at
        or not row.window_start <= artifact.observed_at <= row.window_end
    ):
        return "IDENTITY_MISMATCH", artifact.id
    if artifact.status not in {"bullish", "neutral"}:
        return "INCOMPLETE_RESULT", artifact.id
    if artifact.kind not in {"formal", "initialization", "backfill", "revision"}:
        return "IDENTITY_MISMATCH", artifact.id
    version = session.get(StrategyVersion, artifact.strategy_version_id)
    members = list(
        session.execute(
            select(SnapshotBar.position, SnapshotBar.bar_id)
            .where(SnapshotBar.snapshot_id == snapshot.id)
            .order_by(SnapshotBar.position)
        )
    )
    if (
        not members
        or [item[0] for item in members] != list(range(len(members)))
        or type(snapshot.quality.get("sample_count")) is not int
        or snapshot.quality["sample_count"] != len(members)
    ):
        return "INCOMPLETE_RESULT", artifact.id
    if version is None:
        return "MISSING_REFERENCE", artifact.id
    expected_input = pipeline.digest(
        {
            "bars": [item[1] for item in members],
            "calendar": snapshot.calendar_id,
            "strategy": artifact.strategy_version_id,
            "strategy_code": version.code_hash,
            "decision_date": row.decision_date.isoformat(),
        }
    )
    if snapshot.input_hash != expected_input or artifact.id != pipeline.digest(
        {"input_hash": expected_input, "instrument": row.instrument_id, "kind": artifact.kind}
    ):
        return "HASH_MISMATCH", artifact.id
    return "VERIFIED", artifact.id


def _registered(session, row):
    if row.reason_code == "OBSERVATION_ALREADY_EFFECTIVE":
        return "REUSED_RESULT", None
    if row.reason_code == "INSUFFICIENT_SAMPLES":
        return "INCOMPLETE_RESULT", None
    if row.snapshot_id is None or row.release_id is None or row.instance_revision is None:
        return "MISSING_REFERENCE", None
    artifact = session.scalar(
        select(StrategyObservation).where(StrategyObservation.run_id == row.id)
    )
    if artifact is None:
        return "MISSING_REFERENCE", None
    release = session.get(StrategyRelease, row.release_id)
    snapshot, reason = _snapshot(session, row)
    if reason:
        return reason, artifact.id
    if release is None:
        return "MISSING_REFERENCE", artifact.id
    if (
        artifact.run_id != row.id
        or artifact.attempt != row.attempt
        or artifact.instance_revision != row.instance_revision
        or artifact.release_id != row.release_id
        or artifact.snapshot_id != row.snapshot_id
        or artifact.decision_date != row.decision_date
        or artifact.kind != row.kind
        or artifact.data_mode != row.data_mode
        or artifact.strategy_version_id != release.strategy_version_id
        or artifact.config_hash != release.config_hash
        or artifact.code_hash != release.code_hash
        or artifact.recorded_at != row.updated_at
        or not row.window_start <= artifact.generated_at <= artifact.recorded_at <= row.window_end
        or snapshot.cutoff > artifact.generated_at
        or artifact.recorded_at >= artifact.valid_until
        or not isinstance(release.config, dict)
        or release.config.get("instrument_ids") != [row.instrument_id]
    ):
        return "IDENTITY_MISMATCH", artifact.id
    if artifact.status != "valid" or artifact.reason_code is not None:
        return "INCOMPLETE_RESULT", artifact.id
    refs = artifact.input_refs
    origin = session.get(Observation, artifact.source_observation_id)
    if origin is None:
        return "MISSING_REFERENCE", artifact.id
    if (
        not isinstance(refs, dict)
        or refs.get("snapshot_id") != snapshot.id
        or refs.get("source_observation_id") != origin.id
        or refs.get("calendar_snapshot_id") != snapshot.calendar_id
        or refs.get("cutoff") != pipeline.utc_string(snapshot.cutoff)
        or origin.snapshot_id != snapshot.id
        or origin.instrument_id != row.instrument_id
        or origin.input_hash != snapshot.input_hash
        or origin.status not in {"bullish", "neutral"}
        or origin.strategy_version_id != pipeline.STRATEGY_ID
        or origin.kind not in {"formal", "initialization"}
        or origin.decision_date != row.decision_date
        or origin.observed_at > artifact.generated_at
    ):
        return "IDENTITY_MISMATCH", artifact.id
    members = list(
        session.execute(
            select(SnapshotBar.position, SnapshotBar.bar_id)
            .where(SnapshotBar.snapshot_id == snapshot.id)
            .order_by(SnapshotBar.position)
        )
    )
    if (
        not members
        or [item[0] for item in members] != list(range(len(members)))
        or refs.get("bar_ids") != [item[1] for item in members]
        or type(refs.get("sample_count")) is not int
        or refs["sample_count"] != len(members)
        or snapshot.quality.get("sample_count") != len(members)
    ):
        return "INCOMPLETE_RESULT", artifact.id
    if (
        artifact.config_hash != pipeline.digest(release.config)
        or artifact.input_hash
        != pipeline.digest(
            {
                "contract": "registered-observation/v1",
                "release": row.release_id,
                "config": release.config_hash,
                "code": release.code_hash,
                "inputs": refs,
            }
        )
        or artifact.id != pipeline.digest({"run": row.id, "input": artifact.input_hash})
    ):
        return "HASH_MISMATCH", artifact.id
    return "VERIFIED", artifact.id


def _backtest(session, row):
    if row.report_id is None:
        return "MISSING_REFERENCE", None
    artifact = session.get(BacktestReportRecord, row.report_id)
    dataset = session.get(BacktestDataset, row.dataset_id)
    release = session.get(StrategyRelease, row.release_id)
    if artifact is None or dataset is None or release is None:
        return "MISSING_REFERENCE", row.report_id
    payload = artifact.payload
    if (
        artifact.run_id != row.id
        or artifact.created_at != row.updated_at
        or dataset.instrument_id != row.instrument_id
        or dataset.data_mode != row.data_mode
        or not isinstance(payload, dict)
        or payload.get("kind") != "historical_backtest"
        or payload.get("release_id") != row.release_id
        or payload.get("dataset_id") != row.dataset_id
        or payload.get("data_mode") != row.data_mode
        or payload.get("strategy_config") != release.config
    ):
        return "IDENTITY_MISMATCH", artifact.id
    if artifact.id != backtest_service.digest({"run_id": row.id, "payload": payload}):
        return "HASH_MISMATCH", artifact.id
    result = payload.get("result")
    if not isinstance(result, dict):
        return "INCOMPLETE_RESULT", artifact.id
    if (
        result.get("status") != "completed"
        or result.get("strategy_metrics", {}).get("complete") is not True
        or result.get("benchmark_metrics", {}).get("complete") is not True
        or not isinstance(result.get("warnings"), list)
        or "INSUFFICIENT_SAMPLES" in result["warnings"]
    ):
        return "INCOMPLETE_RESULT", artifact.id
    manifest = result.get("manifest")
    frozen = manifest.get("input") if isinstance(manifest, dict) else None
    if (
        not isinstance(frozen, dict)
        or frozen.get("instrument_id") != row.instrument_id
        or frozen.get("data_mode") != row.data_mode
        or frozen.get("dataset_id") != row.dataset_id
        or result.get("data_mode") != row.data_mode
        or not isinstance(frozen.get("strategy"), dict)
        or frozen["strategy"].get("release_id") != row.release_id
        or frozen["strategy"].get("code_hash") != release.code_hash
    ):
        return "IDENTITY_MISMATCH", artifact.id
    if result.get("input_hash") != backtest_engine.digest(frozen) or manifest.get(
        "input_hash"
    ) != result.get("input_hash"):
        return "HASH_MISMATCH", artifact.id
    # The engine sealed its original dataclass before report_to_dict replaced the
    # canonical manifest_json string. Restore only that representation; no replay.
    sealed = {key: value for key, value in result.items() if key != "manifest"}
    sealed["manifest_json"] = backtest_engine.canonical_json(manifest)
    sealed["report_hash"] = ""
    if result.get("report_hash") != backtest_engine.digest(sealed):
        return "HASH_MISMATCH", artifact.id
    return "VERIFIED", artifact.id


def prove_result(session, events, *, fault):
    """Only delivered prefix events may supply the final run/attempt pair."""
    current = events[-1]
    kind, _, _ = task_identity(current)
    run = next(
        (
            item
            for item in reversed(events)
            if isinstance(item.after, (ResearchRunState, BacktestRunState))
        ),
        None,
    )
    attempt = next(
        (
            item
            for item in reversed(events)
            if isinstance(item.after, AttemptState)
            and run is not None
            and item.after.number == run.after.attempt
        ),
        None,
    )
    if (
        run is None
        or attempt is None
        or run.after.status != "succeeded"
        or attempt.after.status != "succeeded"
        or run.run_id != current.run_id
        or attempt.run_id != current.run_id
        or task_identity(run) != task_identity(attempt)
        or captured_identity(run) != captured_identity(attempt)
        or attempt.after.started_at is None
        or attempt.after.finished_at != run.after.updated_at
        or run.after.attempt <= fault.attempt
        or attempt.after.queued_at < fault.occurred_at
        or run.after.updated_at <= fault.occurred_at
    ):
        return _proof(kind, "ATTEMPT_UNCONFIRMED", run, attempt)
    for event in (run, attempt):
        if event.after.reason_code in {
            "INSUFFICIENT_SAMPLES",
            "OBSERVATION_ALREADY_EFFECTIVE",
            "TASK_REASON_UNRECOGNIZED",
        }:
            reason = {
                "INSUFFICIENT_SAMPLES": "INCOMPLETE_RESULT",
                "OBSERVATION_ALREADY_EFFECTIVE": "REUSED_RESULT",
                "TASK_REASON_UNRECOGNIZED": "SOURCE_UNRECOGNIZED",
            }[event.after.reason_code]
            return _proof(kind, reason, run, attempt)
    try:
        reason, artifact = {
            "market_research": _market,
            "registered_observation": _registered,
            "backtest": _backtest,
        }[kind](session, run.after)
    except (ValueError, TypeError, KeyError, AttributeError):
        reason, artifact = "IDENTITY_MISMATCH", None
    return _proof(kind, reason, run, attempt, artifact)
