"""Quote-only issuance fences; all generated price records are isolated TEST data."""

import os
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import SecretStr
from sqlalchemy import func, select, text, update
from sqlalchemy.orm import Session
from test_prediction_permissions import issuance
from test_prediction_postgres import end_price_batch, publish_snapshot, service_fixture
from test_prediction_postgres import workspace as workspace

from laicai.market import baostock_prediction_review as prediction_review
from laicai.market import source_policy
from laicai.market.models import Instrument
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.health import database_health
from laicai.research.predictions import service
from laicai.research.predictions.models import PredictionRecord
from laicai.research.strategies import service as strategies
from laicai.research.strategies.models import StrategyInstance
from laicai.research.strategies.schemas import InstanceCommand

DISABLED = {"research": {"status": "disabled"}}


@pytest.mark.parametrize("kind", ["formal", "backfill"])
@pytest.mark.parametrize("existing", [False, True])
def test_disabled_research_blocks_new_and_idempotent_issuance(monkeypatch, kind, existing):
    session, release, snapshot, _, _, _ = issuance(monkeypatch)
    scalar = session.scalar.side_effect
    cached = SimpleNamespace(snapshot_id=snapshot.id)

    def select_record(query):
        if getattr(query, "column_descriptions", [{}])[0].get("entity") is PredictionRecord:
            return cached if existing else None
        return scalar(query)

    session.scalar.side_effect = select_record
    get = session.get.side_effect

    def get_disabled(model, identifier, **options):
        value = get(model, identifier, **options)
        if model is Instrument:
            assert options == {"populate_existing": True, "with_for_update": {"read": True}}
            value.capabilities = DISABLED
        return value

    session.get.side_effect = get_disabled
    with pytest.raises(service.PredictionConflict, match="RESEARCH_DISABLED") as error:
        service.issue_prediction(session, release.id, snapshot.id, kind=kind)
    assert error.value.status == 403
    session.scalars.assert_not_called()
    session.add.assert_not_called()
    session.flush.assert_not_called()


@pytest.mark.parametrize("state", ["disabled", "paused", "stopped"])
def test_existing_formal_prediction_keeps_nonrunning_idempotency(monkeypatch, state):
    session, release, snapshot, _, instance, _ = issuance(monkeypatch)
    record = service.issue_prediction(session, release.id, snapshot.id)
    assert "use_review" in record.payload and record.payload["use_review"] is None
    instance.desired_state = state
    session.reset_mock()
    session.scalar.side_effect = [release, record, instance]
    monkeypatch.setattr(service, "utc_now", lambda: pytest.fail("Replay must not resample time"))
    assert service.issue_prediction(session, release.id, snapshot.id) is record
    assert session.get.call_args.kwargs == {
        "populate_existing": True,
        "with_for_update": {"read": True},
    }
    session.scalars.assert_not_called()
    session.add.assert_not_called()


@pytest.mark.parametrize("kind", ["formal", "backfill"])
def test_idempotent_replay_rejects_old_missing_review_without_rebinding(monkeypatch, kind):
    from copy import deepcopy

    session, release, snapshot, _, instance, _ = issuance(monkeypatch)
    record = service.issue_prediction(session, release.id, snapshot.id, kind=kind)
    record.payload.pop("use_review")
    original = deepcopy(record.payload)
    instance.desired_state = "paused"
    session.reset_mock()
    session.scalar.side_effect = (
        [release, record, instance] if kind == "formal" else [release, record]
    )
    monkeypatch.setattr(
        service, "utc_now", lambda: pytest.fail("Old replay cannot acquire a new clock")
    )
    with pytest.raises(service.PredictionConflict, match="PREDICTION_CONTRACT_UNAVAILABLE"):
        service.issue_prediction(session, release.id, snapshot.id, kind=kind)
    assert record.payload == original and "use_review" not in record.payload
    session.scalars.assert_not_called()
    session.add.assert_not_called()
    session.flush.assert_not_called()


@pytest.mark.parametrize("reader", ["row", "evaluation_history"])
def test_old_prediction_cannot_escape_through_current_read_projections(monkeypatch, reader):
    session, release, snapshot, _, _, clock = issuance(monkeypatch)
    record = service.issue_prediction(session, release.id, snapshot.id)
    record.payload.pop("use_review")
    session.reset_mock()
    with pytest.raises(service.PredictionConflict, match="PREDICTION_CONTRACT_UNAVAILABLE"):
        if reader == "row":
            service.row_dict(record, None, clock[0])
        else:
            session.get.side_effect = lambda *_a, **_k: record
            monkeypatch.setattr(
                service,
                "context_for",
                lambda *_a, **_k: pytest.fail("Old contract must reject before freezing a context"),
            )
            service.evaluation_page(session, record.id, context="not-a-current-context")
    assert "use_review" not in record.payload
    session.add.assert_not_called()


def test_existing_prediction_for_other_snapshot_remains_frozen(monkeypatch):
    session, release, snapshot, _, instance, _ = issuance(monkeypatch)
    session.scalar.side_effect = [release, SimpleNamespace(snapshot_id="f" * 64), instance]
    with pytest.raises(service.PredictionConflict, match="PREDICTION_ALREADY_FROZEN"):
        service.issue_prediction(session, release.id, snapshot.id)
    session.add.assert_not_called()


def test_instrument_lock_wait_uses_new_clock_and_cannot_publish_after_deadline(monkeypatch):
    session, release, snapshot, _, _, clock = issuance(monkeypatch)
    get = session.get.side_effect

    def delayed_get(model, identifier, **options):
        value = get(model, identifier, **options)
        if model is Instrument:
            clock[0] = snapshot.cutoff + timedelta(hours=7)
        return value

    session.get.side_effect = delayed_get
    with pytest.raises(service.PredictionConflict, match="OUTSIDE_FORMAL_WINDOW"):
        service.issue_prediction(session, release.id, snapshot.id)
    session.scalars.assert_not_called()
    session.add.assert_not_called()


def test_backfill_does_not_take_instance_lock_but_still_refreshes_capability(monkeypatch):
    session, release, snapshot, _, _, _ = issuance(monkeypatch, state="paused")
    service.issue_prediction(session, release.id, snapshot.id, kind="backfill")
    assert all(
        getattr(call.args[0], "column_descriptions", [{}])[0].get("entity") is not StrategyInstance
        for call in session.scalar.call_args_list
    )
    instrument_reads = [call for call in session.get.call_args_list if call.args[0] is Instrument]
    assert len(instrument_reads) == 1
    assert instrument_reads[0].kwargs["with_for_update"] == {"read": True}


@pytest.mark.integration
def test_quote_only_keeps_existing_history_and_maturity_evaluation(workspace, monkeypatch):
    release, batch, clock = service_fixture(workspace, monkeypatch)
    snapshot = publish_snapshot(workspace, batch)
    record = service.issue_prediction(workspace, release["id"], snapshot.id)
    identity = workspace.get(Instrument, snapshot.instrument_id)
    identity.capabilities = DISABLED
    workspace.flush()
    clock[0] = record.matures_at + timedelta(hours=2)
    publish_snapshot(workspace, end_price_batch(batch))
    result = service.evaluate_record(workspace, record.id)
    assert result.status == "evaluated"
    page = service.page(workspace, release["id"])
    assert page["items"][0]["id"] == record.id
    assert page["summary"]["valid"] == 1
    with pytest.raises(service.PredictionConflict, match="RESEARCH_DISABLED"):
        service.issue_prediction(workspace, release["id"], snapshot.id)


@pytest.fixture
def committed_case(monkeypatch):
    url = os.environ.get("LAICAI_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set LAICAI_TEST_DATABASE_URL to the dedicated migrated engineering database")
    engine = create_database_engine(Settings(database_url=SecretStr(url)))
    values = None
    try:
        with engine.connect() as connection:
            configured = engine.url.database
            connected = connection.scalar(text("SELECT current_database()"))
            assert isinstance(configured, str) and configured == connected
            assert configured.startswith("laicai_test_")
            assert "test" in configured.lower().split("_")
        assert database_health(engine).status == "ready"
        with Session(engine) as session, session.begin():
            release, batch, clock = service_fixture(session, monkeypatch)
            snapshot = publish_snapshot(session, batch)
            session.get(
                Instrument, snapshot.instrument_id
            ).name = f"TEST prediction-capability {uuid4().hex}"
            values = release["id"], snapshot.id, snapshot.instrument_id, clock
        # Keep immutable history, but finally end only this fixture's pending work.
        yield engine, values
    finally:
        try:
            if values is not None:
                finish_test_case(engine, values[0], values[2], values[3])
        finally:
            engine.dispose()


def finish_test_case(engine, release_id, instrument_id, clock):
    assert instrument_id.startswith("TEST:")
    with Session(engine) as session, session.begin():
        instance = session.scalar(
            select(StrategyInstance).where(StrategyInstance.release_id == release_id)
        )
        strategies.change_instance(
            session,
            release_id,
            InstanceCommand(
                expected_revision=instance.revision,
                desired_state="paused",
                idempotency_key=str(uuid4()),
            ),
        )
        records = list(
            session.scalars(
                select(PredictionRecord).where(PredictionRecord.release_id == release_id)
            )
        )
        assert all(record.instrument_id == instrument_id for record in records)
        if records:
            clock[0] = max(record.matures_at for record in records) + timedelta(hours=2)
            for record in records:
                service.evaluate_record(session, record.id)


@pytest.mark.integration
@pytest.mark.parametrize("existing", [False, True])
def test_stale_identity_map_cannot_bypass_committed_capability_revocation(committed_case, existing):
    engine, (release_id, snapshot_id, instrument_id, _) = committed_case
    if existing:
        with Session(engine) as session, session.begin():
            service.issue_prediction(session, release_id, snapshot_id)
    with Session(engine) as session, session.begin():
        cached = session.get(Instrument, instrument_id)
        assert cached.capabilities != DISABLED
        with engine.begin() as connection:
            connection.execute(
                update(Instrument)
                .where(Instrument.id == instrument_id)
                .values(capabilities=DISABLED)
            )
        assert cached.capabilities != DISABLED
        with pytest.raises(service.PredictionConflict, match="RESEARCH_DISABLED"):
            service.issue_prediction(session, release_id, snapshot_id)
        assert cached.capabilities == DISABLED


def wait_for_lock(engine, application_name):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        with engine.connect() as connection:
            waiting = connection.scalar(
                text(
                    "SELECT count(*) FROM pg_stat_activity "
                    "WHERE application_name=:name AND wait_event_type='Lock'"
                ),
                {"name": application_name},
            )
        if waiting:
            return
        time.sleep(0.01)
    raise AssertionError("Expected the independent connection to wait for a row lock")


@pytest.mark.integration
@pytest.mark.parametrize("existing", [False, True])
def test_committing_disable_during_instrument_lock_wait_blocks_issuance(committed_case, existing):
    engine, (release_id, snapshot_id, instrument_id, _) = committed_case
    if existing:
        with Session(engine) as session, session.begin():
            service.issue_prediction(session, release_id, snapshot_id)
    application_name = f"prediction-capability-{uuid4().hex}"

    def issue():
        with Session(engine) as session, session.begin():
            session.execute(
                text("SELECT set_config('application_name', :name, true)"),
                {"name": application_name},
            )
            # Preload a stale allowed identity before the explicit fresh SHARE read.
            cached = session.get(Instrument, instrument_id)
            try:
                service.issue_prediction(session, release_id, snapshot_id)
            except service.PredictionConflict as error:
                assert cached.capabilities == DISABLED
                return error.code
            return "UNEXPECTED_ISSUANCE"

    with engine.connect() as connection, ThreadPoolExecutor(max_workers=1) as pool:
        transaction = connection.begin()
        try:
            connection.execute(
                update(Instrument)
                .where(Instrument.id == instrument_id)
                .values(capabilities=DISABLED)
            )
            future = pool.submit(issue)
            wait_for_lock(engine, application_name)
            assert not future.done()
        finally:
            transaction.commit()
        assert future.result(timeout=5) == "RESEARCH_DISABLED"
    with Session(engine) as session:
        count = session.scalar(
            select(func.count())
            .select_from(PredictionRecord)
            .where(PredictionRecord.release_id == release_id)
        )
        assert count == int(existing)


def test_formal_default_uses_only_the_independent_local_direction_review():
    assert source_policy.REAL_PREDICTION_APPROVALS == {
        prediction_review.SOURCE_ID: prediction_review.SOURCE_EVIDENCE_HASH,
    }
