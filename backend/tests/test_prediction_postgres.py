"""Real PostgreSQL append-only constraints; synthetic fixtures roll back per test."""

import hashlib
import os
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import SecretStr
from sqlalchemy import insert, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from test_snapshot_pipeline import make_batch

from laicai.market.catalog import candidate_instrument
from laicai.market.models import DataSnapshot, Instrument
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.health import database_health
from laicai.research.pipeline import commit_observation, prepare_batch
from laicai.research.predictions import service as predictions
from laicai.research.predictions.models import PredictionEvaluationRecord, PredictionRecord
from laicai.research.strategies import service as strategies
from laicai.research.strategies.schemas import (
    CreateDraft,
    InstanceCommand,
    RevisionCommand,
    StrategyConfig,
)

pytestmark = pytest.mark.integration


def unique_hash():
    return hashlib.sha256(uuid4().bytes).hexdigest()


@pytest.fixture
def workspace():
    url = os.environ.get("LAICAI_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set LAICAI_TEST_DATABASE_URL to a migrated dedicated PostgreSQL test database")
    engine = create_database_engine(Settings(database_url=SecretStr(url)))
    try:
        with engine.connect() as connection:
            assert "test" in connection.scalar(text("SELECT current_database()")).lower().split("_")
        assert database_health(engine).status == "ready"
        with engine.connect() as connection:
            transaction = connection.begin()
            with Session(connection, expire_on_commit=False) as session:
                try:
                    yield session
                finally:
                    session.close()
                    transaction.rollback()
    finally:
        engine.dispose()


def seed_prediction(session, **updates):
    token = uuid4().hex.upper()
    identity = candidate_instrument().model_copy(
        update={
            "id": f"TEST:{token}",
            "symbol": token,
            "venue": "TEST",
            "name": "合成预测约束验收",
            "verification_status": "fixture",
        }
    )
    session.add(Instrument(**identity.model_dump(mode="json")))
    session.flush()
    batch = make_batch(identity.id)
    observed = commit_observation(
        session,
        prepare_batch(batch),
        run_id=str(uuid4()),
        attempt=1,
        observed_at=batch.cutoff + timedelta(seconds=1),
    )
    snapshot = session.get(DataSnapshot, observed.snapshot_id)
    config = StrategyConfig.model_validate(
        {
            **strategies.templates()[0]["default_config"],
            "name": f"TEST prediction {token[:8]}",
            "instrument_ids": [identity.id],
        }
    )
    draft = strategies.create_draft(
        session, CreateDraft(config=config, idempotency_key=str(uuid4()))
    )
    strategies.validate_draft(
        session, draft["id"], RevisionCommand(expected_revision=1, idempotency_key=str(uuid4()))
    )
    release = strategies.publish_draft(
        session, draft["id"], RevisionCommand(expected_revision=1, idempotency_key=str(uuid4()))
    )
    values = {
        "id": unique_hash(),
        "release_id": release["id"],
        "snapshot_id": snapshot.id,
        "calendar_id": snapshot.calendar_id,
        "instrument_id": identity.id,
        "data_mode": "fixture",
        "kind": "formal",
        "decision_date": snapshot.decision_date,
        "matures_at": batch.cutoff + timedelta(days=1),
        "generated_at": batch.cutoff,
        "input_hash": unique_hash(),
        "payload": {"synthetic": True, "target": "direction"},
        **updates,
    }
    session.execute(insert(PredictionRecord).values(**values))
    return session.get(PredictionRecord, values["id"])


def evaluation(session, prediction, **updates):
    values = {
        "id": unique_hash(),
        "prediction_id": prediction.id,
        "version": 1,
        "evaluated_at": datetime.now(UTC),
        "status": "pending",
        "reason_code": "NOT_MATURED",
        "evidence_hash": unique_hash(),
        "revises_id": None,
        "revision_reason": None,
        "payload": {"synthetic": True, "outcome": None},
        **updates,
    }
    session.execute(insert(PredictionEvaluationRecord).values(**values))
    return session.get(PredictionEvaluationRecord, values["id"])


def prediction_copy(session, original, **updates):
    values = {
        column.name: getattr(original, column.name)
        for column in PredictionRecord.__table__.columns
        if column.name not in ("id", "sequence", "recorded_at")
    }
    session.execute(insert(PredictionRecord).values(**{**values, "id": unique_hash(), **updates}))


def test_prediction_and_first_evaluation_have_server_receipt_and_stable_sequences(workspace):
    prediction = seed_prediction(workspace)
    assessed = evaluation(workspace, prediction)
    assert prediction.sequence > 0 and assessed.sequence > 0
    assert prediction.recorded_at.utcoffset() is not None
    assert assessed.recorded_at.utcoffset() is not None
    assert assessed.version == 1 and assessed.revises_id is None
    assert prediction.payload == {"synthetic": True, "target": "direction"}


def test_one_prediction_per_release_kind_day_and_backfill_does_not_overwrite_formal(workspace):
    original = seed_prediction(workspace)
    with pytest.raises(DBAPIError), workspace.begin_nested():
        prediction_copy(workspace, original, input_hash=unique_hash())
    prediction_copy(workspace, original, kind="backfill")
    values = workspace.scalars(
        select(PredictionRecord)
        .where(PredictionRecord.release_id == original.release_id)
        .order_by(PredictionRecord.sequence)
    ).all()
    assert [value.kind for value in values] == ["formal", "backfill"]
    assert values[0].id == original.id


@pytest.mark.parametrize("table", ["predictions", "prediction_evaluations"])
@pytest.mark.parametrize("operation", ["UPDATE", "DELETE"])
def test_all_prediction_history_rejects_update_and_delete(workspace, table, operation):
    prediction = seed_prediction(workspace)
    assessed = evaluation(workspace, prediction)
    identity = prediction.id if table == "predictions" else assessed.id
    statement = (
        f"UPDATE {table} SET payload = '{{}}'::jsonb WHERE id = :identity"
        if operation == "UPDATE"
        else f"DELETE FROM {table} WHERE id = :identity"
    )
    with pytest.raises(DBAPIError, match="immutable"), workspace.begin_nested():
        workspace.execute(text(statement), {"identity": identity})
    workspace.expire_all()
    assert workspace.get(PredictionRecord, prediction.id).payload["synthetic"] is True
    assert workspace.get(PredictionEvaluationRecord, assessed.id).payload["synthetic"] is True


def test_evaluation_revisions_append_to_latest_and_keep_all_previous_states(workspace):
    prediction = seed_prediction(workspace)
    pending = evaluation(workspace, prediction)
    measured = evaluation(
        workspace,
        prediction,
        version=2,
        revises_id=pending.id,
        revision_reason="成熟日已到，取得新的完整证据",
        status="evaluated",
        reason_code=None,
        payload={"synthetic": True, "outcome": "up"},
    )
    corrected = evaluation(
        workspace,
        prediction,
        version=3,
        revises_id=measured.id,
        revision_reason="上游收盘价修订，保留首次评估",
        status="evaluated",
        reason_code=None,
        payload={"synthetic": True, "outcome": "neutral"},
    )
    rows = workspace.scalars(
        select(PredictionEvaluationRecord)
        .where(PredictionEvaluationRecord.prediction_id == prediction.id)
        .order_by(PredictionEvaluationRecord.version)
    ).all()
    assert [row.version for row in rows] == [1, 2, 3]
    assert [row.payload["outcome"] for row in rows] == [None, "up", "neutral"]
    assert corrected.revises_id == measured.id and measured.revises_id == pending.id


@pytest.mark.parametrize("version", [0, 2, 4])
def test_evaluation_chain_cannot_begin_after_version_one(workspace, version):
    prediction = seed_prediction(workspace)
    with pytest.raises(DBAPIError), workspace.begin_nested():
        evaluation(workspace, prediction, version=version)


@pytest.mark.parametrize("reason", [None, "", "   ", "\t\r\n"])
def test_revision_requires_nonblank_reason(workspace, reason):
    prediction = seed_prediction(workspace)
    first = evaluation(workspace, prediction)
    with pytest.raises(DBAPIError), workspace.begin_nested():
        evaluation(workspace, prediction, version=2, revises_id=first.id, revision_reason=reason)


def test_revision_cannot_cross_prediction_branch_or_skip_a_version(workspace):
    first_prediction = seed_prediction(workspace)
    other_prediction = seed_prediction(workspace)
    first = evaluation(workspace, first_prediction)
    other = evaluation(workspace, other_prediction)
    for updates in (
        {"version": 2, "revises_id": other.id},
        {"version": 3, "revises_id": first.id},
        {"version": 2, "revises_id": None},
    ):
        with pytest.raises(DBAPIError), workspace.begin_nested():
            evaluation(workspace, first_prediction, revision_reason="不能断链", **updates)
    second = evaluation(
        workspace, first_prediction, version=2, revises_id=first.id, revision_reason="有效修订"
    )
    with pytest.raises(DBAPIError), workspace.begin_nested():
        evaluation(
            workspace,
            first_prediction,
            version=3,
            revises_id=first.id,
            revision_reason="不可从旧节点分叉",
        )
    assert second.revises_id == first.id


def test_duplicate_evaluation_input_is_not_a_new_revision(workspace):
    prediction = seed_prediction(workspace)
    first = evaluation(workspace, prediction)
    with pytest.raises(DBAPIError), workspace.begin_nested():
        evaluation(
            workspace,
            prediction,
            version=2,
            revises_id=first.id,
            revision_reason="重复证据不能追加",
            evidence_hash=first.evidence_hash,
        )


@pytest.mark.parametrize("status", ["pending", "evaluated", "missing", "anomalous"])
def test_all_explicit_evaluation_states_persist_without_turning_missing_into_zero(
    workspace, status
):
    prediction = seed_prediction(workspace)
    row = evaluation(workspace, prediction, status=status, payload={"outcome": None})
    assert row.status == status and row.payload["outcome"] is None


@pytest.mark.parametrize(
    "updates",
    [
        {"kind": "revision"},
        {"data_mode": "demo"},
        {"data_mode": "real"},
        {"release_id": str(uuid4())},
        {"snapshot_id": "f" * 64},
        {"calendar_id": "f" * 64},
    ],
)
def test_prediction_mode_kind_and_references_are_database_constraints(workspace, updates):
    original = seed_prediction(workspace)
    with pytest.raises(DBAPIError), workspace.begin_nested():
        prediction_copy(workspace, original, **{"kind": "backfill", **updates})


def test_invalid_evaluation_status_and_first_revision_reason_are_rejected(workspace):
    prediction = seed_prediction(workspace)
    for updates in ({"status": "success"}, {"revision_reason": "首版不是修订"}):
        with pytest.raises(DBAPIError), workspace.begin_nested():
            evaluation(workspace, prediction, **updates)


def service_fixture(session, monkeypatch, *, target=True, running=True):
    """A controlled future test clock, not a backdated real-world prediction."""
    token = uuid4().hex.upper()
    identity = candidate_instrument().model_copy(
        update={
            "id": f"TEST:{token}",
            "symbol": token,
            "venue": "TEST",
            "name": "合成预测服务验收",
            "verification_status": "fixture",
        }
    )
    session.add(Instrument(**identity.model_dump(mode="json")))
    session.flush()
    original = make_batch(identity.id)
    future = (datetime.now(UTC) + timedelta(days=40)).replace(
        hour=8, minute=0, second=0, microsecond=0
    )
    shift = future - original.cutoff
    calendar = original.calendar.model_copy(
        update={
            "covered_start": original.calendar.covered_start + shift,
            "covered_end": original.calendar.covered_end + shift,
            "as_of": original.calendar.as_of + shift,
            "sessions": tuple(
                item.model_copy(
                    update={
                        "trading_date": item.trading_date + shift,
                        "close_at": item.close_at + shift,
                    }
                )
                for item in original.calendar.sessions
            ),
        }
    )
    batch = original.model_copy(
        update={
            "decision_date": original.decision_date + shift,
            "cutoff": future,
            "calendar": calendar,
            "source": original.source.model_copy(
                update={
                    "covered_start": original.source.covered_start + shift,
                    "covered_end": original.source.covered_end + shift,
                    "reviewed_at": original.source.reviewed_at + shift,
                }
            ),
            "bars": tuple(
                item.model_copy(
                    update={
                        "trading_date": item.trading_date + shift,
                        "completed_at": item.completed_at + shift,
                        "received_at": item.completed_at + shift + timedelta(minutes=1),
                    }
                )
                for item in original.bars
            ),
        }
    )
    config = StrategyConfig.model_validate(
        {
            **strategies.templates()[0]["default_config"],
            "name": f"TEST service {token[:8]}",
            "instrument_ids": [identity.id],
            "prediction_target": (
                {
                    "kind": "direction",
                    "return_basis": "close_to_close_price",
                    "price_basis": "unadjusted",
                    "horizon_sessions": 1,
                    "up_threshold": "0.01",
                    "down_threshold": "-0.01",
                }
                if target
                else None
            ),
        }
    )
    draft = strategies.create_draft(
        session, CreateDraft(config=config, idempotency_key=str(uuid4()))
    )
    strategies.validate_draft(
        session, draft["id"], RevisionCommand(expected_revision=1, idempotency_key=str(uuid4()))
    )
    release = strategies.publish_draft(
        session, draft["id"], RevisionCommand(expected_revision=1, idempotency_key=str(uuid4()))
    )
    if running:
        strategies.change_instance(
            session,
            release["id"],
            InstanceCommand(
                expected_revision=1,
                desired_state="running",
                idempotency_key=str(uuid4()),
            ),
        )
    clock = [future + timedelta(minutes=1)]
    monkeypatch.setattr(predictions, "utc_now", lambda: clock[0])
    return release, batch, clock


def publish_snapshot(session, batch, *, count=None, kind="formal"):
    bars = batch.bars if count is None else batch.bars[:count]
    sliced = batch.model_copy(
        update={
            "bars": bars,
            "decision_date": bars[-1].trading_date,
            "cutoff": max(
                bars[-1].completed_at + timedelta(hours=1), *(bar.received_at for bar in bars)
            ),
            "kind": kind,
        }
    )
    result = commit_observation(
        session,
        prepare_batch(sliced),
        run_id=str(uuid4()),
        attempt=1,
        observed_at=sliced.cutoff + timedelta(seconds=1),
    )
    return session.get(DataSnapshot, result.snapshot_id)


def end_price_batch(batch, *, close="133", received_delay=timedelta(minutes=1)):
    maturity = batch.calendar.sessions[-1]
    previous = batch.bars[-1]
    price = Decimal(close)
    bar = previous.model_copy(
        update={
            "trading_date": maturity.trading_date,
            "completed_at": maturity.close_at,
            "received_at": maturity.close_at + received_delay,
            "close": price,
            "open": price,
            "high": price + 1,
            "low": price - 1,
            "raw_hash": unique_hash(),
        }
    )
    return batch.model_copy(
        update={
            "bars": (*batch.bars, bar),
            "decision_date": bar.trading_date,
            "cutoff": maturity.close_at + max(timedelta(hours=1), received_delay),
        }
    )


def test_service_formal_and_backfill_stay_separate_and_generation_is_not_backdated(
    workspace, monkeypatch
):
    release, batch, clock = service_fixture(workspace, monkeypatch)
    snapshot = publish_snapshot(workspace, batch)
    formal = predictions.issue_prediction(workspace, release["id"], snapshot.id)
    first_time = formal.generated_at
    clock[0] += timedelta(minutes=1)
    assert predictions.issue_prediction(workspace, release["id"], snapshot.id).id == formal.id
    assert formal.generated_at == first_time
    clock[0] += timedelta(days=3)
    backfill = predictions.issue_prediction(workspace, release["id"], snapshot.id, kind="backfill")
    assert backfill.id != formal.id and backfill.generated_at == clock[0]
    assert datetime.fromisoformat(backfill.payload["data_as_of"]) < backfill.generated_at
    assert datetime.fromisoformat(backfill.payload["action_not_before"]) == clock[0]
    official = predictions.page(workspace, release["id"], scope="formal")
    historical = predictions.page(workspace, release["id"], scope="backfill")
    assert official["summary"]["total"] == historical["summary"]["total"] == 1
    assert official["items"][0]["id"] == formal.id
    assert historical["items"][0]["id"] == backfill.id


def test_service_requires_target_and_explicit_intent_before_formal_prediction(
    workspace, monkeypatch
):
    release, batch, _ = service_fixture(workspace, monkeypatch, target=False)
    snapshot = publish_snapshot(workspace, batch)
    with pytest.raises(predictions.PredictionConflict, match="PREDICTION_TARGET_REQUIRED"):
        predictions.issue_prediction(workspace, release["id"], snapshot.id)
    release, batch, _ = service_fixture(workspace, monkeypatch, running=False)
    snapshot = publish_snapshot(workspace, batch)
    with pytest.raises(predictions.PredictionConflict, match="STRATEGY_NOT_RUNNING"):
        predictions.issue_prediction(workspace, release["id"], snapshot.id)
    assert predictions.issue_prediction(workspace, release["id"], snapshot.id, kind="backfill")


def test_service_formal_window_and_original_snapshot_kind_are_enforced(workspace, monkeypatch):
    release, batch, clock = service_fixture(workspace, monkeypatch)
    snapshot = publish_snapshot(workspace, batch)
    clock[0] = batch.cutoff + timedelta(hours=7)
    with pytest.raises(predictions.PredictionConflict, match="OUTSIDE_FORMAL_WINDOW"):
        predictions.issue_prediction(workspace, release["id"], snapshot.id)
    release, batch, _ = service_fixture(workspace, monkeypatch)
    snapshot = publish_snapshot(workspace, batch, kind="backfill")
    with pytest.raises(predictions.PredictionConflict, match="FORMAL_SNAPSHOT_REQUIRED"):
        predictions.issue_prediction(workspace, release["id"], snapshot.id)


def test_service_rejects_unsealed_future_and_wrong_instrument_snapshot(workspace, monkeypatch):
    release, batch, clock = service_fixture(workspace, monkeypatch)
    snapshot = publish_snapshot(workspace, batch)
    clock[0] = batch.cutoff - timedelta(minutes=1)
    with pytest.raises(predictions.PredictionConflict, match="FUTURE_INPUT"):
        predictions.issue_prediction(workspace, release["id"], snapshot.id)
    clock[0] = batch.cutoff + timedelta(minutes=1)
    unsealed = DataSnapshot(
        id=unique_hash(),
        instrument_id=snapshot.instrument_id,
        calendar_id=snapshot.calendar_id,
        data_mode="fixture",
        decision_date=snapshot.decision_date,
        cutoff=snapshot.cutoff,
        input_hash=unique_hash(),
        quality={"status": "valid"},
    )
    workspace.add(unsealed)
    workspace.flush()
    with pytest.raises(predictions.PredictionConflict, match="SNAPSHOT_NOT_SEALED"):
        predictions.issue_prediction(workspace, release["id"], unsealed.id)
    other, _, _ = service_fixture(workspace, monkeypatch)
    with pytest.raises(predictions.PredictionConflict, match="SNAPSHOT_NOT_FOUND"):
        predictions.issue_prediction(workspace, other["id"], snapshot.id)


def test_service_real_source_gate_does_not_trust_fixture_or_self_attestation(workspace):
    with pytest.raises(predictions.PredictionConflict, match="REAL_IDENTITY_REQUIRED"):
        predictions.fixture_gate(workspace, "TEST:NOT_REAL", "real")
    bar = SimpleNamespace(
        data_mode="real",
        source_id="not-reviewed",
        source_evidence={
            "evidence_hash": "a" * 64,
            "identity_verified": True,
            "usage_verified": True,
            "units_verified": True,
            "completion_verified": True,
        },
    )
    calendar = SimpleNamespace(data_mode="real", evidence={"calendar_id": "not-reviewed"})
    with pytest.raises(predictions.PredictionConflict, match="SOURCE_NOT_VERIFIED"):
        predictions.source_gate(bar, calendar, "real")


def test_service_pending_missing_then_new_evidence_appends_and_preserves_original(
    workspace, monkeypatch
):
    release, batch, clock = service_fixture(workspace, monkeypatch)
    snapshot = publish_snapshot(workspace, batch)
    prediction = predictions.issue_prediction(workspace, release["id"], snapshot.id)
    frozen_payload = dict(prediction.payload)
    pending = predictions.evaluate_record(workspace, prediction.id)
    assert pending.status == "pending" and pending.version == 1
    assert predictions.evaluate_record(workspace, prediction.id).id == pending.id
    clock[0] = prediction.matures_at + timedelta(hours=2)
    missing = predictions.evaluate_record(workspace, prediction.id)
    assert missing.status == "missing" and missing.version == 2
    assert missing.payload["price_return"] is None and missing.payload["matched"] is None
    assert predictions.evaluate_record(workspace, prediction.id).id == missing.id
    publish_snapshot(workspace, end_price_batch(batch))
    measured = predictions.evaluate_record(workspace, prediction.id)
    assert measured.status == "evaluated" and measured.version == 3
    assert measured.revises_id == missing.id and measured.revision_reason
    assert measured.payload["actual_direction"] == "bullish" and measured.payload["matched"]
    assert predictions.evaluate_record(workspace, prediction.id).id == measured.id
    workspace.expire_all()
    assert workspace.get(PredictionRecord, prediction.id).payload == frozen_payload
    assert workspace.get(PredictionEvaluationRecord, pending.id).status == "pending"


def test_service_quote_correction_appends_revision_and_cannot_reissue_frozen_prediction(
    workspace, monkeypatch
):
    release, batch, clock = service_fixture(workspace, monkeypatch)
    snapshot = publish_snapshot(workspace, batch)
    original = predictions.issue_prediction(workspace, release["id"], snapshot.id)
    clock[0] = original.matures_at + timedelta(hours=3)
    publish_snapshot(workspace, end_price_batch(batch, close="133"))
    first = predictions.evaluate_record(workspace, original.id)
    publish_snapshot(
        workspace, end_price_batch(batch, close="125", received_delay=timedelta(hours=2))
    )
    revised = predictions.evaluate_record(workspace, original.id)
    assert first.version == 1 and first.payload["actual_direction"] == "bullish"
    assert revised.version == 2 and revised.payload["actual_direction"] == "bearish"
    assert revised.revises_id == first.id
    changed = batch.model_copy(
        update={
            "bars": (
                *batch.bars[:-1],
                batch.bars[-1].model_copy(
                    update={
                        "close": Decimal("131"),
                        "high": Decimal("132"),
                        "raw_hash": unique_hash(),
                    }
                ),
            )
        }
    )
    correction = publish_snapshot(workspace, changed)
    with pytest.raises(predictions.PredictionConflict, match="PREDICTION_ALREADY_FROZEN"):
        predictions.issue_prediction(workspace, release["id"], correction.id)


def test_service_pinned_context_keeps_both_prediction_and_evaluation_cohorts_fixed(
    workspace, monkeypatch
):
    release, batch, clock = service_fixture(workspace, monkeypatch)
    issued = []
    for count in range(25, 30):
        snapshot = publish_snapshot(workspace, batch, count=count)
        clock[0] = snapshot.cutoff + timedelta(minutes=1)
        issued.append(predictions.issue_prediction(workspace, release["id"], snapshot.id))
    first = predictions.page(workspace, release["id"], limit=2)
    assert first["summary"]["total"] == 5 and len(first["items"]) == 2
    snapshot = publish_snapshot(workspace, batch)
    clock[0] = snapshot.cutoff + timedelta(minutes=1)
    newest = predictions.issue_prediction(workspace, release["id"], snapshot.id)
    late_evaluation = predictions.evaluate_record(workspace, issued[0].id)
    assert late_evaluation.status == "evaluated"
    second = predictions.page(
        workspace, release["id"], context=first["context"], cursor=first["next_cursor"], limit=2
    )
    third = predictions.page(
        workspace, release["id"], context=first["context"], cursor=second["next_cursor"], limit=2
    )
    assert first["summary"] == second["summary"] == third["summary"]
    rows = first["items"] + second["items"] + third["items"]
    assert {row["id"] for row in rows} == {item.id for item in issued}
    assert newest.id not in {row["id"] for row in rows}
    assert all(row["evaluation"] is None for row in rows)
    fresh = predictions.page(workspace, release["id"], limit=20)
    assert fresh["summary"]["total"] == 6 and fresh["summary"]["valid"] == 1
    with pytest.raises(predictions.PredictionConflict, match="CURSOR_CONTEXT_MISMATCH"):
        predictions.page(
            workspace, release["id"], context=fresh["context"], cursor=first["next_cursor"]
        )
    with pytest.raises(predictions.PredictionConflict, match="PREDICTION_NOT_IN_CONTEXT"):
        predictions.evaluation_page(workspace, newest.id, context=first["context"])


def test_service_evaluation_history_pagination_remains_on_its_fixed_context(workspace, monkeypatch):
    release, batch, clock = service_fixture(workspace, monkeypatch)
    snapshot = publish_snapshot(workspace, batch)
    prediction = predictions.issue_prediction(workspace, release["id"], snapshot.id)
    pending = predictions.evaluate_record(workspace, prediction.id)
    clock[0] = prediction.matures_at + timedelta(hours=2)
    missing = predictions.evaluate_record(workspace, prediction.id)
    view = predictions.page(workspace, release["id"])
    first = predictions.evaluation_page(workspace, prediction.id, context=view["context"], limit=1)
    publish_snapshot(workspace, end_price_batch(batch))
    predictions.evaluate_record(workspace, prediction.id)
    second = predictions.evaluation_page(
        workspace, prediction.id, context=view["context"], cursor=first["next_cursor"], limit=1
    )
    assert first["items"][0]["id"] == missing.id
    assert second["items"][0]["id"] == pending.id and second["next_cursor"] is None
