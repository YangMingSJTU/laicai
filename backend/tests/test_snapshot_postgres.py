"""Opt-in PostgreSQL snapshots; all synthetic writes roll back with the test transaction."""

import os
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session
from test_snapshot_pipeline import make_batch

from laicai.main import create_app
from laicai.market import catalog, routes
from laicai.market.history import (
    HistoryRejected,
    bars_data,
    decode_cursor,
    load_view,
    observation_page,
    overview_data,
    snapshot_bars,
)
from laicai.market.models import (
    BarRevision,
    DataSnapshot,
    Instrument,
    Observation,
    SnapshotBar,
    StrategyVersion,
)
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.health import database_health
from laicai.research.pipeline import (
    CalendarSession,
    PipelineRejected,
    commit_observation,
    prepare_batch,
)

pytestmark = pytest.mark.integration


@pytest.fixture
def workspace():
    url = os.environ.get("LAICAI_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set LAICAI_TEST_DATABASE_URL to a migrated dedicated PostgreSQL test database")
    settings = Settings(database_url=SecretStr(url))
    engine = create_database_engine(settings)
    assert database_health(engine).status == "ready"
    with engine.connect() as connection:
        transaction = connection.begin()
        session = Session(connection, expire_on_commit=False)
        token = uuid4().hex.upper()
        identity = catalog.candidate_instrument().model_copy(
            update={
                "id": f"TEST:{token}",
                "symbol": token,
                "venue": "TEST",
                "name": "合成验收身份",
                "verification_status": "fixture",
            }
        )
        session.add(Instrument(**identity.model_dump(mode="json")))
        session.flush()
        try:
            yield session, identity, engine, settings
        finally:
            session.close()
            transaction.rollback()
    engine.dispose()


def publish(session, batch, attempt=1):
    return commit_observation(
        session,
        prepare_batch(batch),
        run_id="test-" + uuid4().hex,
        attempt=attempt,
        observed_at=batch.cutoff + timedelta(seconds=1),
    )


def test_idempotent_publication_keeps_exact_versions_and_frozen_view(workspace):
    session, identity, _, _ = workspace
    batch = make_batch(identity.id)
    result = publish(session, batch)
    repeated = publish(session, batch, attempt=2)
    assert repeated.reused and repeated.observation_id == result.observation_id
    assert (
        session.scalar(
            select(func.count())
            .select_from(Observation)
            .where(Observation.instrument_id == identity.id)
        )
        == 1
    )
    first = load_view(session, identity.id)
    payload = overview_data(session, identity.model_dump(mode="json"), first)
    chart = bars_data(session, first, "1m")
    assert payload["quote"]["close"] == chart["items"][-1]["close"] == "130"
    assert payload["strategy"]["ma20"] == chart["items"][-1]["ma20"] == "120.5"
    assert payload["data_mode"] == "fixture"
    assert payload["provenance"]["calendar_covered_start"] == "2026-08-01"
    assert len(snapshot_bars(session, first.snapshot.id)) == 30
    assert payload["quote"]["source_published_at"] is None
    assert session.get(Observation, result.observation_id).run_id.startswith("test-")


def test_correction_adds_revision_without_replacing_effective_observation_or_old_quote(workspace):
    session, identity, _, _ = workspace
    batch = make_batch(identity.id)
    original = publish(session, batch)
    first = load_view(session, identity.id)
    corrected = batch.model_copy(
        update={
            "cutoff": batch.cutoff + timedelta(minutes=15),
            "bars": (
                *batch.bars[:-1],
                batch.bars[-1].model_copy(
                    update={
                        "close": Decimal("131"),
                        "raw_hash": "d" * 64,
                        "received_at": batch.cutoff + timedelta(minutes=15),
                    }
                ),
            ),
        }
    )
    revision = publish(session, corrected)
    assert revision.kind == "revision" and not revision.reused
    assert revision.snapshot_id != original.snapshot_id
    assert session.get(Observation, revision.observation_id).revises_id == original.observation_id
    current = load_view(session, identity.id)
    assert current.strategy.id == original.observation_id
    current_payload = overview_data(session, {}, current)
    assert current_payload["quote"]["close"] == "131"
    assert current_payload["strategy_inputs_changed"] and current_payload["strategy_lagging"]
    frozen = load_view(session, identity.id, first.id)
    assert overview_data(session, {}, frozen)["quote"]["close"] == "130"
    old_versions = snapshot_bars(session, frozen.snapshot.id)
    new_versions = snapshot_bars(session, current.snapshot.id)
    assert old_versions[:-1] == new_versions[:-1]
    assert new_versions[-1].revises_id == old_versions[-1].id
    assert len(observation_page(session, frozen, limit=20)["items"]) == 1
    assert len(observation_page(session, current, limit=20)["items"]) == 2


def test_storage_prevents_modifying_or_deleting_frozen_history(workspace):
    session, identity, _, _ = workspace
    result = publish(session, make_batch(identity.id))
    for table, key, column in [
        ("observations", result.observation_id, "run_id"),
        ("data_snapshots", result.snapshot_id, "input_hash"),
        ("bar_revisions", snapshot_bars(session, result.snapshot_id)[0].id, "raw_hash"),
    ]:
        for operation in (f"UPDATE {table} SET {column} = {column}", f"DELETE FROM {table}"):
            with pytest.raises(DBAPIError, match="immutable research history"):
                with session.begin_nested():
                    session.execute(text(f"{operation} WHERE id = :id"), {"id": key})
    assert session.get(Observation, result.observation_id) is not None


def test_fixed_market_history_and_watermark_never_mix_another_strategy(workspace):
    session, identity, _, _ = workspace
    result = publish(session, make_batch(identity.id))
    original = session.get(Observation, result.observation_id)
    other_id = "test-other-strategy-" + uuid4().hex
    session.add(
        StrategyVersion(
            id=other_id, code_hash="f" * 64, parameters={}, output_type="trend_observation"
        )
    )
    session.flush()
    session.add(
        Observation(
            id=uuid4().hex,
            instrument_id=identity.id,
            strategy_version_id=other_id,
            snapshot_id=original.snapshot_id,
            input_hash=original.input_hash,
            decision_date=original.decision_date,
            observed_at=original.observed_at,
            kind="formal",
            status="neutral",
            run_id="test-other",
            attempt=1,
        )
    )
    session.flush()
    view = load_view(session, identity.id)
    assert view.watermark == original.sequence
    assert view.strategy.id == original.id
    assert [item["id"] for item in observation_page(session, view, limit=20)["items"]] == [
        original.id
    ]


def test_database_itself_allows_only_one_effective_output_per_day(workspace):
    session, identity, _, _ = workspace
    result = publish(session, make_batch(identity.id))
    original = session.get(Observation, result.observation_id)
    with pytest.raises(IntegrityError, match="uq_observations_effective_day"):
        with session.begin_nested():
            session.add(
                Observation(
                    id=uuid4().hex,
                    instrument_id=identity.id,
                    strategy_version_id=original.strategy_version_id,
                    snapshot_id=original.snapshot_id,
                    input_hash=original.input_hash,
                    decision_date=original.decision_date,
                    observed_at=original.observed_at,
                    kind="initialization",
                    status="neutral",
                    run_id="test-second-effective",
                    attempt=1,
                )
            )
            session.flush()


def test_failed_outer_business_transaction_rolls_back_all_observation_artifacts(workspace):
    session, identity, _, _ = workspace
    with pytest.raises(RuntimeError, match="late business failure"):
        with session.begin_nested():
            result = publish(session, make_batch(identity.id))
            assert session.get(DataSnapshot, result.snapshot_id) is not None
            raise RuntimeError("late business failure")
    for model in (Observation, DataSnapshot, BarRevision):
        assert (
            session.scalar(
                select(func.count()).select_from(model).where(model.instrument_id == identity.id)
            )
            == 0
        )
    assert (
        session.scalar(
            select(func.count())
            .select_from(SnapshotBar)
            .where(SnapshotBar.snapshot_id == result.snapshot_id)
        )
        == 0
    )


def test_initialization_stays_explicit_and_history_research_is_not_effective(workspace):
    session, identity, _, _ = workspace
    batch = make_batch(identity.id)
    initial = publish(session, batch.model_copy(update={"kind": "initialization"}))
    assert initial.kind == "initialization"
    assert publish(session, batch).kind == "initialization"
    older = make_batch(identity.id, count=29)
    backfill = publish(
        session,
        older.model_copy(
            update={
                "kind": "backfill",
                "cutoff": batch.cutoff,
            }
        ),
    )
    assert backfill.kind == "backfill"
    view = load_view(session, identity.id)
    assert view.strategy.id == initial.observation_id
    assert view.snapshot.decision_date == batch.decision_date


def test_observation_pagination_keeps_watermark_when_new_results_arrive(workspace):
    session, identity, _, _ = workspace
    batch = make_batch(identity.id)
    for count in range(1, 26):
        earlier = make_batch(identity.id, count=count).model_copy(
            update={
                "cutoff": batch.cutoff,
                "kind": "backfill",
            }
        )
        publish(session, earlier)
    view = load_view(session, identity.id)
    first = observation_page(session, view, limit=20)
    assert len(first["items"]) == 20
    context, before = decode_cursor(first["next_cursor"])
    publish(session, batch)
    frozen = load_view(session, identity.id, context)
    last = observation_page(session, frozen, limit=20, before=before)
    assert len(last["items"]) == 5 and last["next_cursor"] is None
    assert not {row["id"] for row in first["items"]} & {row["id"] for row in last["items"]}
    assert len(observation_page(session, load_view(session, identity.id), limit=20)["items"]) == 20
    assert all(row["decision_date"] != "2026-08-30" for row in first["items"] + last["items"])


def test_context_cannot_cross_instruments_or_reference_an_unpublished_snapshot(workspace):
    session, identity, _, _ = workspace
    publish(session, make_batch(identity.id))
    view = load_view(session, identity.id)
    with pytest.raises(HistoryRejected, match="VIEW_CONTEXT_MISMATCH"):
        load_view(session, "TEST:OTHER", view.id)
    fields = view.id.split(":")
    fields[-1] = str(view.watermark + 100)
    with pytest.raises(HistoryRejected, match="VIEW_CONTEXT_MISMATCH"):
        load_view(session, identity.id, ":".join(fields))


def test_real_http_contract_and_unavailable_profile_do_not_mix_fixture_details(
    workspace, monkeypatch
):
    session, identity, engine, settings = workspace
    publish(session, make_batch(identity.id))
    monkeypatch.setattr(
        catalog, "configured_instruments", lambda: [catalog.candidate_instrument(), identity]
    )

    @contextmanager
    def transaction_session(_):
        yield session

    monkeypatch.setattr(routes, "Session", transaction_session)
    with TestClient(create_app(settings)) as client:
        payload = client.get(f"/api/v1/instruments/{identity.id}/overview").json()
        context = payload["view_context"]["id"]
        response = client.get(
            f"/api/v1/instruments/{identity.id}/bars",
            params={
                "view_context": context,
                "interval": "3m",
            },
        )
        assert response.status_code == 200
        assert response.json()["items"][-1]["close"] == payload["quote"]["close"]
        assert response.headers["Cache-Control"] == "no-store"
        records = client.get(
            f"/api/v1/instruments/{identity.id}/observations",
            params={
                "view_context": context,
                "limit": 3,
            },
        )
        assert records.json()["items"][0]["inputs"]["sample_count"] == 30
        assert len(records.json()["items"][0]["inputs"]["bars"]) == 20
        profile = client.get(f"/api/v1/instruments/{identity.id}/profile").json()
        assert profile["data_mode"] == "unavailable" and profile["items"] == []
        assert (
            client.get(f"/api/v1/instruments/{identity.id}/observations?limit=21").status_code
            == 422
        )
        assert (
            client.get(
                "/api/v1/instruments/XSHG:510300/bars",
                params={
                    "view_context": context,
                },
            ).status_code
            == 409
        )


def test_precision_roundtrip_keeps_chart_ma_and_saved_result_identical(workspace):
    session, identity, _, _ = workspace
    batch = make_batch(identity.id)
    values = tuple(
        bar.model_copy(
            update={
                "open": Decimal("1"),
                "low": Decimal("1"),
                "high": Decimal("2"),
                "close": Decimal("1.0000000001") if i == len(batch.bars) - 1 else Decimal("1"),
            }
        )
        for i, bar in enumerate(batch.bars)
    )
    publish(session, batch.model_copy(update={"bars": values}))
    session.expire_all()
    view = load_view(session, identity.id)
    quote = overview_data(session, {}, view)
    points = bars_data(session, view, "1m")
    assert quote["strategy"]["ma20"] == points["items"][-1]["ma20"] == "1.000000000005"


def test_late_formal_attempt_cannot_publish_after_execution_window(workspace):
    session, identity, _, _ = workspace
    batch = make_batch(identity.id)
    with pytest.raises(PipelineRejected, match="OUTSIDE_FORMAL_WINDOW"):
        commit_observation(
            session,
            prepare_batch(batch),
            run_id="test-late",
            attempt=1,
            observed_at=batch.cutoff + timedelta(hours=10),
        )


def test_insufficient_formal_attempt_does_not_consume_effective_publication_slot(workspace):
    session, identity, _, _ = workspace
    batch = make_batch(identity.id)
    short = batch.model_copy(update={"bars": batch.bars[-12:]})
    with pytest.raises(PipelineRejected, match="INSUFFICIENT_SAMPLES"):
        publish(session, short)
    assert (
        session.scalar(
            select(func.count())
            .select_from(Observation)
            .where(Observation.instrument_id == identity.id)
        )
        == 0
    )
    result = publish(session, batch, attempt=2)
    assert result.kind == "formal" and result.status == "bullish"


def test_delayed_initialization_cannot_turn_past_window_into_current_effective_output(workspace):
    session, identity, _, _ = workspace
    batch = make_batch(identity.id).model_copy(update={"kind": "initialization"})
    with pytest.raises(PipelineRejected, match="HISTORICAL_REQUIRES_BACKFILL"):
        commit_observation(
            session,
            prepare_batch(batch),
            run_id="test-delayed-init",
            attempt=1,
            observed_at=batch.cutoff + timedelta(days=1),
        )


def test_chart_interval_uses_hidden_warmup_before_cropping_points(workspace):
    session, identity, _, _ = workspace
    batch = make_batch(identity.id)
    start = date(2026, 7, 2)
    days = [start + timedelta(days=i) for i in range(60)]
    sessions = tuple(
        CalendarSession(
            trading_date=day,
            close_at=datetime.combine(day, datetime.min.time(), tzinfo=UTC) + timedelta(hours=7),
        )
        for day in days
    )
    bars = tuple(
        batch.bars[0].model_copy(
            update={
                "trading_date": day,
                "completed_at": sessions[i].close_at,
                "open": Decimal(100 + i),
                "high": Decimal(102 + i),
                "low": Decimal(99 + i),
                "close": Decimal(101 + i),
            }
        )
        for i, day in enumerate(days)
    )
    long_batch = batch.model_copy(
        update={
            "bars": bars,
            "source": batch.source.model_copy(update={"covered_start": start}),
            "calendar": batch.calendar.model_copy(
                update={"covered_start": start, "sessions": sessions}
            ),
        }
    )
    publish(session, long_batch)
    view = load_view(session, identity.id)
    short = bars_data(session, view, "1m")["items"]
    full = bars_data(session, view, "1y")["items"]
    assert len(short) == 32 and len(full) == 60
    assert short[0]["trading_date"] == "2026-07-30"
    assert short[0]["ma20"] == "119.5"
    assert short[0] == full[28]


def test_configured_but_broken_database_returns_error_not_silent_empty_history(monkeypatch):
    from sqlalchemy.exc import OperationalError

    class BrokenEngine:
        def connect(self):
            raise OperationalError("SELECT 1", {}, Exception("postgres://TOP_SECRET"))

        def dispose(self):
            pass

    monkeypatch.delenv("LAICAI_DATABASE_URL", raising=False)
    with TestClient(create_app(Settings())) as client:
        client.app.state.engine = BrokenEngine()
        for section in ("overview", "bars", "observations"):
            response = client.get(f"/api/v1/instruments/XSHG:510300/{section}")
            assert response.status_code == 503
            assert response.json()["detail"]["code"] == "DATABASE_UNAVAILABLE"
            assert "TOP_SECRET" not in response.text


def test_published_snapshot_rejects_added_member_and_old_context_stays_identical(workspace):
    session, identity, _, _ = workspace
    batch = make_batch(identity.id)
    publish(session, batch)
    view = load_view(session, identity.id)
    before = (
        overview_data(session, {}, view),
        bars_data(session, view, "3m"),
        observation_page(session, view, limit=20),
    )
    corrected = batch.model_copy(
        update={
            "cutoff": batch.cutoff + timedelta(minutes=15),
            "bars": (
                *batch.bars[:-1],
                batch.bars[-1].model_copy(
                    update={
                        "close": Decimal("131"),
                        "received_at": batch.cutoff + timedelta(minutes=15),
                    }
                ),
            ),
        }
    )
    result = publish(session, corrected)
    revised_bar = snapshot_bars(session, result.snapshot_id)[-1]
    with pytest.raises(DBAPIError, match="published snapshot membership is sealed"):
        with session.begin_nested():
            session.add(
                SnapshotBar(
                    snapshot_id=view.snapshot.id,
                    position=30,
                    bar_id=revised_bar.id,
                )
            )
            session.flush()
    session.expire_all()
    frozen = load_view(session, identity.id, view.id)
    after = (
        overview_data(session, {}, frozen),
        bars_data(session, frozen, "3m"),
        observation_page(session, frozen, limit=20),
    )
    assert after == before
    assert len(snapshot_bars(session, frozen.snapshot.id)) == 30


@pytest.mark.parametrize("positions", [[], list(range(29)), [*range(29), 30]])
def test_database_rejects_publication_with_missing_or_noncontiguous_members(workspace, positions):
    session, identity, _, _ = workspace
    result = publish(session, make_batch(identity.id))
    original = session.get(Observation, result.observation_id)
    snapshot = session.get(DataSnapshot, result.snapshot_id)
    bars = snapshot_bars(session, result.snapshot_id)
    with pytest.raises(DBAPIError, match="snapshot membership is incomplete or unordered"):
        with session.begin_nested():
            new_snapshot_id = uuid4().hex * 2
            values = {
                column.name: getattr(snapshot, column.name)
                for column in DataSnapshot.__table__.columns
            }
            session.add(DataSnapshot(**{**values, "id": new_snapshot_id}))
            session.flush()
            for i, position in enumerate(positions):
                session.add(
                    SnapshotBar(
                        snapshot_id=new_snapshot_id,
                        position=position,
                        bar_id=bars[i].id,
                    )
                )
            session.flush()
            session.add(
                Observation(
                    id=uuid4().hex * 2,
                    instrument_id=identity.id,
                    strategy_version_id=original.strategy_version_id,
                    snapshot_id=new_snapshot_id,
                    input_hash=original.input_hash,
                    decision_date=original.decision_date,
                    observed_at=original.observed_at,
                    kind="backfill",
                    status="neutral",
                    run_id="test-incomplete-members",
                    attempt=1,
                )
            )
            session.flush()


@pytest.mark.parametrize("change", ["kind", "status", "strategy_version_id"])
def test_context_strategy_reference_cannot_promote_ineligible_research(workspace, change):
    session, identity, _, _ = workspace
    batch = make_batch(identity.id).model_copy(update={"kind": "backfill"})
    result = publish(session, batch)
    original = session.get(Observation, result.observation_id)
    values = {
        column.name: getattr(original, column.name)
        for column in Observation.__table__.columns
        if column.name != "sequence"
    }
    values.update(id=uuid4().hex * 2, kind="formal", status="neutral")
    if change == "kind":
        values["kind"] = "revision"
    elif change == "status":
        values["status"] = "unavailable"
    else:
        version_id = "test-strategy/" + uuid4().hex
        session.add(
            StrategyVersion(
                id=version_id, code_hash="a" * 64, parameters={}, output_type="trend_observation"
            )
        )
        session.flush()
        values["strategy_version_id"] = version_id
    ineligible = Observation(**values)
    session.add(ineligible)
    session.flush()
    view = load_view(session, identity.id)
    fields = view.id.split(":")
    fields[2] = ineligible.id
    with pytest.raises(HistoryRejected, match="VIEW_CONTEXT_MISMATCH"):
        load_view(session, identity.id, ":".join(fields))


def test_non_ascii_context_watermark_returns_conflict_not_server_error(workspace, monkeypatch):
    session, identity, _, settings = workspace
    publish(session, make_batch(identity.id))
    view = load_view(session, identity.id)
    fields = view.id.split(":")
    fields[-1] = "²"
    context = ":".join(fields)
    monkeypatch.setattr(catalog, "configured_instruments", lambda: [identity])

    @contextmanager
    def transaction_session(_):
        yield session

    monkeypatch.setattr(routes, "Session", transaction_session)
    with TestClient(create_app(settings)) as client:
        for section in ("bars", "observations"):
            response = client.get(
                f"/api/v1/instruments/{identity.id}/{section}", params={"view_context": context}
            )
            assert response.status_code == 409
            assert response.json()["detail"]["code"] == "VIEW_CONTEXT_MISMATCH"
