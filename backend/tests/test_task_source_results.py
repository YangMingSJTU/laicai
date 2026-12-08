"""Detached immutable result proofs, without strategy evaluation or a database."""

from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace as Row

import pytest
from test_task_source_contract import NOW, OTHER, source_event

from laicai.market.models import DataSnapshot, Observation, StrategyVersion
from laicai.platform import task_source_results as results
from laicai.platform.task_source_contract import validate_source_event
from laicai.platform.task_transition_contract import TaskFaultReference
from laicai.research import pipeline
from laicai.research.backtests.models import BacktestDataset, BacktestReportRecord
from laicai.research.strategies.models import StrategyRelease

FAULT = TaskFaultReference(
    origin="source",
    source_event_id=1,
    platform_event_id=None,
    status="failed",
    reason_code="PROCESSING_FAILED",
    attempt=1,
    occurred_at=NOW - timedelta(minutes=30),
)


def pair(kind="market_research"):
    family = "backtest" if kind == "backtest" else "research"
    run = source_event(f"{family}_runs")
    run["id"] = 3
    run["after"].update(status="succeeded", attempt=2, updated_at=NOW, reason_code=None)
    attempt = source_event(f"{family}_attempts")
    attempt["id"] = 4
    attempt["after"].update(
        number=2,
        status="succeeded",
        queued_at=NOW - timedelta(minutes=20),
        started_at=NOW - timedelta(minutes=15),
        finished_at=NOW,
    )
    if kind == "registered_observation":
        for identity in (run["after"], attempt["context"]):
            identity.update(
                job_type="registered_strategy_observation/v1", release_id=OTHER, instance_revision=1
            )
    return run, attempt


class Session:
    def __init__(self):
        self.rows, self.members, self.strategy_observation, self.reads = (
            {},
            [(0, "b" * 64)],
            None,
            [],
        )

    def get(self, model, identity):
        self.reads.append(model.__tablename__)
        return self.rows.get((model, identity))

    def scalar(self, statement):
        self.reads.append(str(statement))
        return self.strategy_observation

    def execute(self, statement):
        self.reads.append(str(statement))
        return self.members


def observation_fixture(kind="market_research"):
    session = Session()
    run, attempt = pair(kind)
    identity = run["after"]
    day = validate_source_event(run).after.decision_date
    input_hash = pipeline.digest(
        {
            "bars": ["b" * 64],
            "calendar": "c" * 64,
            "strategy": pipeline.STRATEGY_ID,
            "strategy_code": "d" * 64,
            "decision_date": day.isoformat(),
        }
    )
    snapshot_id = pipeline.digest({"input_hash": input_hash, "cutoff": pipeline.utc_string(NOW)})
    identity["snapshot_id"] = snapshot_id
    snapshot = Row(
        id=snapshot_id,
        instrument_id=identity["instrument_id"],
        data_mode="fixture",
        decision_date=day,
        input_hash=input_hash,
        calendar_id="c" * 64,
        cutoff=NOW,
        quality={"status": "valid", "sample_count": 1},
    )
    artifact_id = pipeline.digest(
        {"input_hash": input_hash, "instrument": identity["instrument_id"], "kind": "formal"}
    )
    origin = Row(
        id=artifact_id,
        run_id=identity["id"],
        attempt=2,
        instrument_id=identity["instrument_id"],
        decision_date=day,
        snapshot_id=snapshot_id,
        input_hash=input_hash,
        strategy_version_id=pipeline.STRATEGY_ID,
        observed_at=NOW,
        kind="formal",
        status="bullish",
    )
    session.rows[DataSnapshot, snapshot_id] = snapshot
    session.rows[Observation, artifact_id] = origin
    session.rows[StrategyVersion, pipeline.STRATEGY_ID] = Row(code_hash="d" * 64)
    if kind == "market_research":
        identity["observation_id"] = artifact_id
        return session, run, attempt, origin
    config = {"instrument_ids": [identity["instrument_id"]], "label": "中文不可变配置"}
    release = Row(
        config=config,
        config_hash=pipeline.digest(config),
        code_hash="e" * 64,
        strategy_version_id="registered/v1",
    )
    refs = dict(
        snapshot_id=snapshot_id,
        source_observation_id=artifact_id,
        calendar_snapshot_id=snapshot.calendar_id,
        cutoff=pipeline.utc_string(NOW),
        sample_count=1,
        bar_ids=["b" * 64],
    )
    registered_input = pipeline.digest(
        {
            "contract": "registered-observation/v1",
            "release": OTHER,
            "config": release.config_hash,
            "code": release.code_hash,
            "inputs": refs,
        }
    )
    registered = Row(
        id=pipeline.digest({"run": identity["id"], "input": registered_input}),
        run_id=identity["id"],
        attempt=2,
        instance_revision=1,
        release_id=OTHER,
        snapshot_id=snapshot_id,
        decision_date=day,
        kind="formal",
        data_mode="fixture",
        strategy_version_id=release.strategy_version_id,
        config_hash=release.config_hash,
        code_hash=release.code_hash,
        recorded_at=NOW,
        generated_at=NOW,
        valid_until=NOW + timedelta(hours=1),
        status="valid",
        reason_code=None,
        input_refs=refs,
        source_observation_id=artifact_id,
        input_hash=registered_input,
    )
    session.rows[StrategyRelease, OTHER] = release
    session.strategy_observation = registered
    return session, run, attempt, registered


def backtest_fixture():
    session = Session()
    run, attempt = pair("backtest")
    identity = run["after"]
    config = {"instrument_ids": [identity["instrument_id"]], "label": "中文配置"}
    frozen = dict(
        instrument_id=identity["instrument_id"],
        data_mode="fixture",
        dataset_id=identity["dataset_id"],
        strategy=dict(release_id=OTHER, code_hash="e" * 64),
    )
    input_hash = results.backtest_engine.digest(frozen)
    payload = dict(
        kind="historical_backtest",
        release_id=OTHER,
        dataset_id=identity["dataset_id"],
        data_mode="fixture",
        strategy_config=config,
        result=dict(
            status="completed",
            data_mode="fixture",
            warnings=[],
            strategy_metrics={"complete": True},
            benchmark_metrics={"complete": True},
            manifest={"input": frozen, "input_hash": input_hash},
            input_hash=input_hash,
        ),
    )
    result = payload["result"]
    sealed = {key: value for key, value in result.items() if key != "manifest"}
    sealed["manifest_json"] = results.backtest_engine.canonical_json(result["manifest"])
    sealed["report_hash"] = ""
    result["report_hash"] = results.backtest_engine.digest(sealed)
    artifact_id = results.backtest_service.digest({"run_id": identity["id"], "payload": payload})
    identity["report_id"] = artifact_id
    artifact = Row(id=artifact_id, run_id=identity["id"], created_at=NOW, payload=payload)
    session.rows[BacktestReportRecord, artifact_id] = artifact
    session.rows[BacktestDataset, identity["dataset_id"]] = Row(
        instrument_id=identity["instrument_id"], data_mode="fixture"
    )
    session.rows[StrategyRelease, OTHER] = Row(config=config, code_hash="e" * 64)
    return session, run, attempt, artifact


def prove(session, run, attempt):
    return results.prove_result(
        session, [validate_source_event(run), validate_source_event(attempt)], fault=FAULT
    )


@pytest.mark.parametrize("kind", ["market_research", "registered_observation", "backtest"])
def test_exact_captured_pair_and_immutable_artifact_is_verified_without_task_reads(kind):
    fixture = backtest_fixture() if kind == "backtest" else observation_fixture(kind)
    session, run, attempt, artifact = fixture
    proof = prove(session, run, attempt)
    assert proof.status == "verified" and proof.artifact_id == artifact.id
    assert proof.run_source_event_id == 3 and proof.attempt_source_event_id == 4
    assert all(
        "research_runs" not in item and "backtest_runs" not in item for item in session.reads
    )


def test_undelivered_attempt_success_cannot_be_borrowed_from_future_or_database():
    session, run, _, _ = observation_fixture()
    proof = results.prove_result(session, [validate_source_event(run)], fault=FAULT)
    assert proof.reason == "ATTEMPT_UNCONFIRMED" and session.reads == []


@pytest.mark.parametrize("field", ["instance_revision", "release_id", "decision_date"])
def test_attempt_parent_identity_must_equal_captured_run(field):
    session, run, attempt, _ = observation_fixture("registered_observation")
    attempt["context"][field] = {
        "instance_revision": 2,
        "release_id": "33333333-3333-4333-8333-333333333333",
        "decision_date": "2026-10-18",
    }[field]
    assert prove(session, run, attempt).reason == "ATTEMPT_UNCONFIRMED"
    assert session.reads == []


@pytest.mark.parametrize(
    "reason,expected",
    [
        ("INSUFFICIENT_SAMPLES", "INCOMPLETE_RESULT"),
        ("OBSERVATION_ALREADY_EFFECTIVE", "REUSED_RESULT"),
    ],
)
def test_registered_success_with_no_new_usable_output_is_not_recovery(reason, expected):
    session, run, attempt, _ = observation_fixture("registered_observation")
    run["after"]["reason_code"] = reason
    assert prove(session, run, attempt).reason == expected


def test_unknown_success_reason_cannot_become_verified_recovery():
    session, run, attempt, _ = observation_fixture()
    run["after"]["reason_code"] = "TASK_REASON_UNRECOGNIZED"
    assert prove(session, run, attempt).reason == "SOURCE_UNRECOGNIZED"
    assert session.reads == []


@pytest.mark.parametrize("fault", ["missing", "reuse", "hash", "incomplete", "members"])
def test_market_artifact_missing_reused_incomplete_or_wrong_hash_is_unverified(fault):
    session, run, attempt, artifact = observation_fixture()
    if fault == "missing":
        session.rows.clear()
    elif fault == "reuse":
        artifact.run_id = OTHER
    elif fault == "hash":
        artifact.id = "f" * 64
    elif fault == "incomplete":
        artifact.status = "unavailable"
    else:
        session.members = [(1, "b" * 64)]
    proof = prove(session, run, attempt)
    assert proof.status == "unverified"
    assert (
        proof.reason
        == {
            "missing": "MISSING_REFERENCE",
            "reuse": "REUSED_RESULT",
            "hash": "HASH_MISMATCH",
            "incomplete": "INCOMPLETE_RESULT",
            "members": "INCOMPLETE_RESULT",
        }[fault]
    )


@pytest.mark.parametrize("fault", ["incomplete", "samples", "metrics", "identity", "hash"])
def test_backtest_success_does_not_bless_incomplete_or_mismatched_report(fault):
    session, run, attempt, artifact = backtest_fixture()
    payload = deepcopy(artifact.payload)
    if fault == "incomplete":
        payload["result"]["status"] = "incomplete"
    elif fault == "samples":
        payload["result"]["warnings"] = ["INSUFFICIENT_SAMPLES"]
    elif fault == "metrics":
        payload["result"]["strategy_metrics"]["complete"] = False
    elif fault == "identity":
        payload["data_mode"] = "real"
    else:
        payload["result"]["input_hash"] = "f" * 64
    artifact.payload = payload
    old = artifact.id
    artifact.id = results.backtest_service.digest({"run_id": run["run_id"], "payload": payload})
    session.rows.pop((BacktestReportRecord, old))
    session.rows[BacktestReportRecord, artifact.id] = artifact
    run["after"]["report_id"] = artifact.id
    proof = prove(session, run, attempt)
    assert proof.status == "unverified"
    assert proof.reason == (
        "IDENTITY_MISMATCH"
        if fault == "identity"
        else "HASH_MISMATCH"
        if fault == "hash"
        else "INCOMPLETE_RESULT"
    )


def test_backtest_hash_uses_its_original_unicode_encoding_not_pipeline_encoding():
    session, run, attempt, artifact = backtest_fixture()
    wrong_hash = pipeline.digest({"run_id": run["run_id"], "payload": artifact.payload})
    assert wrong_hash != artifact.id
    session.rows.pop((BacktestReportRecord, artifact.id))
    session.rows[BacktestReportRecord, wrong_hash] = artifact
    artifact.id = run["after"]["report_id"] = wrong_hash
    assert prove(session, run, attempt).reason == "HASH_MISMATCH"
