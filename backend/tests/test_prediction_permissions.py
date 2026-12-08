"""Offline issuance gates; real-mode cases contain metadata only, never fake quotes."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session
from test_market_calendars import rows as rows
from test_snapshot_pipeline import make_batch

from laicai.market import source_policy
from laicai.market.baostock_review import (
    CALENDAR_EVIDENCE_HASH,
    CALENDAR_ID,
    SOURCE_EVIDENCE_HASH,
    SOURCE_ID,
)
from laicai.market.calendars import calendar_from_rows
from laicai.market.models import CalendarSnapshot, DataSnapshot, Instrument, Observation
from laicai.research.pipeline import (
    STRATEGY_CODE_HASH,
    STRATEGY_ID,
    digest,
    prepare_batch,
    utc_string,
)
from laicai.research.predictions import service
from laicai.research.predictions.models import PredictionRecord
from laicai.research.strategies import registry
from laicai.research.strategies.models import StrategyInstance, StrategyRelease
from laicai.research.strategies.schemas import StrategyConfig
from laicai.research.strategies.service import templates


@pytest.fixture(autouse=True)
def unapproved_predictions(monkeypatch):
    monkeypatch.setattr(source_policy, "REAL_PREDICTION_APPROVALS", {})


def issuance(monkeypatch, *, calendar=None, mode="fixture", sealed_kind="formal", state="running"):
    batch = make_batch("TEST:PREDICTION_PERMISSION")
    cutoff = batch.cutoff if calendar is None else datetime(2026, 10, 26, 10, tzinfo=UTC)
    calendar = calendar or batch.calendar
    instrument_id = batch.instrument_id if mode == "fixture" else "XSHG:510300"
    config = StrategyConfig.model_validate(
        {
            **templates()[0]["default_config"],
            "instrument_ids": [instrument_id],
            "prediction_target": {
                "horizon_sessions": 1,
                "up_threshold": "0.01",
                "down_threshold": "-0.01",
            },
        }
    )
    release = SimpleNamespace(
        id="unit-release",
        strategy_version_id="strategy:unit-release:v1",
        config=config.model_dump(mode="json"),
        config_hash=digest(config.model_dump(mode="json")),
        code_hash=registry.CODE_HASH,
        published_at=cutoff - timedelta(minutes=1),
    )
    prepared = prepare_batch(batch)
    bars = (
        [
            SimpleNamespace(
                **bar.model_dump(),
                id=digest({"instrument": instrument_id, "bar": content_hash}),
                content_hash=content_hash,
                instrument_id=instrument_id,
                data_mode=mode,
                source_id=batch.source.source_id,
                source_evidence=batch.source.model_dump(mode="json"),
                normalization_version=batch.source.normalization_version,
                volume_unit=batch.source.volume_unit,
                currency="CNY",
                price_basis="unadjusted",
            )
            for bar, content_hash in zip(batch.bars, prepared.bar_hashes, strict=True)
        ]
        if mode == "fixture"
        else []
    )
    calendar_hash = digest({"mode": mode, **calendar.model_dump(mode="json")})
    input_hash = digest(
        {
            "bars": [bar.id for bar in bars],
            "calendar": calendar_hash,
            "strategy": STRATEGY_ID,
            "strategy_code": STRATEGY_CODE_HASH,
            "decision_date": cutoff.date().isoformat(),
        }
    )
    snapshot = SimpleNamespace(
        id=digest({"input_hash": input_hash, "cutoff": utc_string(cutoff)}),
        instrument_id=instrument_id,
        data_mode=mode,
        decision_date=cutoff.date(),
        cutoff=cutoff,
        calendar_id=calendar_hash,
        input_hash=input_hash,
        quality={"status": "valid", "sample_count": len(bars), "price_basis": "unadjusted"},
    )
    stored_calendar = SimpleNamespace(
        id=snapshot.calendar_id,
        data_mode=mode,
        venue=calendar.venue,
        timezone=calendar.timezone,
        covered_start=calendar.covered_start,
        covered_end=calendar.covered_end,
        as_of=calendar.as_of,
        verified=calendar.verified,
        evidence=calendar.model_dump(mode="json", exclude={"sessions"}),
        sessions=[item.model_dump(mode="json") for item in calendar.sessions],
    )
    identity = SimpleNamespace(
        id=instrument_id,
        venue=calendar.venue,
        timezone=calendar.timezone,
        currency="CNY",
        verification_status="fixture" if mode == "fixture" else "verified",
    )
    instance = SimpleNamespace(desired_state=state, revision=2)
    session = MagicMock(spec=Session)
    scalar_objects = {
        StrategyRelease: release,
        PredictionRecord: None,
        StrategyInstance: instance,
        Observation: SimpleNamespace(
            id=digest({"input_hash": input_hash, "instrument": instrument_id, "kind": sealed_kind}),
            kind=sealed_kind,
            instrument_id=instrument_id,
            strategy_version_id=STRATEGY_ID,
            snapshot_id=snapshot.id,
            decision_date=snapshot.decision_date,
            input_hash=input_hash,
            status="bullish",
            observed_at=cutoff + timedelta(seconds=1),
        ),
    }

    def scalar(query):
        if str(query) == "SELECT current_database()":
            return "laicai_test_unit"
        return scalar_objects[query.column_descriptions[0]["entity"]]

    session.scalar.side_effect = scalar
    objects = {DataSnapshot: snapshot, CalendarSnapshot: stored_calendar, Instrument: identity}
    session.get.side_effect = lambda model, _identifier, **_options: objects[model]
    # Keep the permission cases' mutable metadata list, but mirror the production
    # query's explicit positions rather than bypassing the seal validator.
    session.scalars.return_value = bars
    session.execute.side_effect = lambda _query: list(enumerate(session.scalars.return_value))
    clock = [cutoff + timedelta(minutes=1)]
    monkeypatch.setattr(service, "utc_now", lambda: clock[0])
    return session, release, snapshot, stored_calendar, instance, clock


@pytest.fixture
def real_metadata(monkeypatch, rows):
    calendar = calendar_from_rows(
        rows,
        now=datetime(2026, 10, 8, tzinfo=UTC),
        year=2026,
        evidence_hash=CALENDAR_EVIDENCE_HASH,
        evidence_refs=("https://www.baostock.com/mainContent?file=tradeDate.md",),
    )
    case = issuance(monkeypatch, calendar=calendar, mode="real")
    session, _, snapshot, _, _, _ = case
    # No OHLC/price is fabricated under a real identity. This metadata-only record
    # must be rejected by the capability gate before algorithm input is constructed.
    session.scalars.return_value = [
        SimpleNamespace(
            source_id=SOURCE_ID,
            data_mode="real",
            source_evidence={
                "evidence_hash": SOURCE_EVIDENCE_HASH,
                "identity_verified": True,
                "usage_verified": True,
                "units_verified": True,
                "completion_verified": True,
            },
            instrument_id=snapshot.instrument_id,
            currency="CNY",
            price_basis="unadjusted",
            trading_date=snapshot.decision_date,
            completed_at=snapshot.cutoff - timedelta(minutes=30),
            received_at=snapshot.cutoff,
            source_published_at=None,
        )
    ]
    return case


@pytest.mark.parametrize("approval", [None, True, False, "f" * 64, {"verified": True}])
def test_daily_research_approval_is_not_formal_prediction_permission(
    real_metadata, monkeypatch, approval
):
    session, release, snapshot, calendar, _, _ = real_metadata
    monkeypatch.setattr(source_policy, "REAL_SOURCE_APPROVALS", {SOURCE_ID: SOURCE_EVIDENCE_HASH})
    if approval is not None:
        monkeypatch.setattr(source_policy, "REAL_PREDICTION_APPROVALS", {SOURCE_ID: approval})
    # Existing daily-data and calendar checks genuinely pass; a separate capability fails.
    service.source_gate(session.scalars.return_value[0], calendar, "real")
    with pytest.raises(service.PredictionConflict, match="REAL_PREDICTION_NOT_APPROVED") as error:
        service.issue_prediction(session, release.id, snapshot.id)
    assert error.value.status == 403
    session.add.assert_not_called()
    session.flush.assert_not_called()


def test_exact_source_hash_permission_only_allows_further_validation(real_metadata, monkeypatch):
    session, release, snapshot, _, _, _ = real_metadata
    monkeypatch.setattr(
        source_policy, "REAL_PREDICTION_APPROVALS", {SOURCE_ID: SOURCE_EVIDENCE_HASH}
    )
    # An exact capability is necessary, not sufficient; no fake price is introduced.
    session.scalars.return_value[0].instrument_id = "UNVERIFIED:NO_QUOTE"
    with pytest.raises(service.PredictionConflict, match="INVALID_PRICE_EVIDENCE"):
        service.issue_prediction(session, release.id, snapshot.id)
    session.add.assert_not_called()


def test_matching_hash_under_another_source_does_not_authorize_prediction(
    real_metadata, monkeypatch
):
    session, release, snapshot, _, _, _ = real_metadata
    monkeypatch.setattr(
        source_policy, "REAL_PREDICTION_APPROVALS", {"another-source": SOURCE_EVIDENCE_HASH}
    )
    with pytest.raises(service.PredictionConflict, match="REAL_PREDICTION_NOT_APPROVED"):
        service.issue_prediction(session, release.id, snapshot.id)
    session.add.assert_not_called()


def test_prediction_permission_does_not_replace_daily_source_permission(real_metadata, monkeypatch):
    session, release, snapshot, _, _, _ = real_metadata
    monkeypatch.setattr(source_policy, "REAL_SOURCE_APPROVALS", {})
    monkeypatch.setattr(
        source_policy, "REAL_PREDICTION_APPROVALS", {SOURCE_ID: SOURCE_EVIDENCE_HASH}
    )
    with pytest.raises(service.PredictionConflict, match="SOURCE_NOT_VERIFIED"):
        service.issue_prediction(session, release.id, snapshot.id)
    session.add.assert_not_called()


def test_real_backfill_requires_current_independent_prediction_use_permission(real_metadata):
    session, release, snapshot, _, _, _ = real_metadata
    with pytest.raises(service.PredictionConflict, match="REAL_PREDICTION_NOT_APPROVED"):
        service.issue_prediction(session, release.id, snapshot.id, kind="backfill")
    session.add.assert_not_called()


def test_maturity_general_source_permission_cannot_replace_frozen_review_source(monkeypatch):
    """Orchestration unit only: metadata has no quote and no source-seal claim."""
    from test_prediction_engine import reviewed_prediction

    frozen = reviewed_prediction()
    identifier = digest(
        {"release_id": frozen.release_id, "kind": frozen.kind, "input_hash": frozen.input_hash}
    )
    frozen = frozen.model_copy(update={"prediction_id": identifier})
    record = SimpleNamespace(
        id=identifier,
        release_id=frozen.release_id,
        snapshot_id=frozen.snapshot_id,
        calendar_id="e" * 64,
        instrument_id=frozen.instrument_id,
        data_mode="real",
        kind=frozen.kind,
        input_hash=frozen.input_hash,
        generated_at=frozen.generated_at,
        recorded_at=frozen.recorded_at,
        matures_at=frozen.valid_until,
        decision_date=frozen.resolved_target.start_date,
        payload=frozen.model_dump(mode="json"),
    )
    release = SimpleNamespace(
        id=frozen.release_id, config_hash=frozen.config_hash, code_hash=frozen.strategy_code_hash
    )
    stored = SimpleNamespace(
        data_mode="real",
        evidence={"calendar_id": CALENDAR_ID, "evidence_hash": CALENDAR_EVIDENCE_HASH},
    )
    bar = SimpleNamespace(
        instrument_id=frozen.instrument_id,
        data_mode="real",
        source_id="different-general-research-source",
        trading_date=frozen.resolved_target.end_date,
        source_evidence={
            "evidence_hash": "f" * 64,
            **{
                name: True
                for name in (
                    "identity_verified",
                    "usage_verified",
                    "units_verified",
                    "completion_verified",
                )
            },
        },
    )
    session = MagicMock(spec=Session)
    session.get.side_effect = lambda model, *_args, **_kwargs: {
        PredictionRecord: record,
        CalendarSnapshot: stored,
        Instrument: SimpleNamespace(),
    }[model]
    session.scalar.side_effect = lambda query: (
        release if query.column_descriptions[0]["entity"] is StrategyRelease else bar
    )
    monkeypatch.setitem(source_policy.REAL_SOURCE_APPROVALS, bar.source_id, "f" * 64)
    monkeypatch.setitem(source_policy.REAL_PREDICTION_APPROVALS, bar.source_id, "f" * 64)
    service.source_gate(bar, stored, "real")
    # Calendar replay is a separate already-tested seal boundary, isolated here.
    monkeypatch.setattr(
        service.input_contract,
        "validate_calendar_seal",
        lambda *_a, **_k: SimpleNamespace(calendar_id=frozen.calendar_id),
    )
    monkeypatch.setattr(service.kernel, "resolve_target", lambda *_a, **_k: frozen.resolved_target)
    monkeypatch.setattr(service, "utc_now", lambda: frozen.valid_until + timedelta(hours=1))
    monkeypatch.setattr(
        service.input_contract,
        "validate_bar_seal",
        lambda *_a, **_k: pytest.fail("Unreviewed maturity source cannot reach price loading"),
    )
    with pytest.raises(service.PredictionConflict, match="REAL_PREDICTION_NOT_APPROVED"):
        service.evaluate_record(session, record.id)
    session.add.assert_not_called()
    session.flush.assert_not_called()


def test_real_formal_requires_registered_fact_for_same_release_and_snapshot(
    real_metadata, monkeypatch
):
    session, release, snapshot, _, instance, _ = real_metadata
    monkeypatch.setattr(
        source_policy, "REAL_PREDICTION_APPROVALS", {SOURCE_ID: SOURCE_EVIDENCE_HASH}
    )
    source = SimpleNamespace(id="e" * 64, kind="formal")
    session.scalar.side_effect = [release, None, instance, source, None]
    with pytest.raises(service.PredictionConflict, match="REGISTERED_FORMAL_OBSERVATION_REQUIRED"):
        service.issue_prediction(session, release.id, snapshot.id)
    query = session.scalar.call_args.args[0].compile(dialect=postgresql.dialect())
    sql = str(query)
    for name in (
        "release_id",
        "snapshot_id",
        "source_observation_id",
        "instance_revision",
        "config_hash",
        "code_hash",
        "generated_at",
        "recorded_at",
        "valid_until",
    ):
        assert f"strategy_observations.{name}" in sql
    for value in (release.id, snapshot.id, source.id, "formal", "valid", "real", instance.revision):
        assert value in query.params.values()
    session.add.assert_not_called()
    session.flush.assert_not_called()


def test_registered_formal_gate_returns_only_the_selected_frozen_fact(real_metadata):
    session, release, snapshot, _, instance, clock = real_metadata
    selected = SimpleNamespace(id="f" * 64)
    session.scalar.side_effect = None
    session.scalar.return_value = selected
    source = SimpleNamespace(id="e" * 64)
    assert (
        service.registered_formal_gate(session, release, snapshot, source, instance, clock[0])
        is selected
    )
    session.add.assert_not_called()


def test_prediction_permission_must_cover_every_bar_source(real_metadata, monkeypatch):
    session, release, snapshot, _, _, _ = real_metadata
    first = session.scalars.return_value[0]
    other_source = "unit-unapproved-source"
    second = SimpleNamespace(**{**vars(first), "source_id": other_source})
    session.scalars.return_value = [first, second]
    monkeypatch.setattr(
        source_policy,
        "REAL_SOURCE_APPROVALS",
        {SOURCE_ID: SOURCE_EVIDENCE_HASH, other_source: SOURCE_EVIDENCE_HASH},
    )
    monkeypatch.setattr(
        source_policy, "REAL_PREDICTION_APPROVALS", {SOURCE_ID: SOURCE_EVIDENCE_HASH}
    )
    with pytest.raises(service.PredictionConflict, match="REAL_PREDICTION_NOT_APPROVED"):
        service.issue_prediction(session, release.id, snapshot.id)
    session.add.assert_not_called()


@pytest.mark.parametrize("sealed_kind", ["initialization", "backfill", "revision"])
def test_nonformal_real_snapshot_never_becomes_formal_even_with_permission(
    real_metadata, monkeypatch, sealed_kind
):
    session, release, snapshot, _, instance, _ = real_metadata
    monkeypatch.setattr(
        source_policy, "REAL_PREDICTION_APPROVALS", {SOURCE_ID: SOURCE_EVIDENCE_HASH}
    )
    session.scalar.side_effect = [release, None, instance, SimpleNamespace(kind=sealed_kind)]
    with pytest.raises(service.PredictionConflict, match="FORMAL_SNAPSHOT_REQUIRED"):
        service.issue_prediction(session, release.id, snapshot.id)
    session.scalars.assert_not_called()
    session.add.assert_not_called()


def test_fixture_formal_keeps_engineering_path_without_real_permission(monkeypatch):
    session, release, snapshot, _, _, clock = issuance(monkeypatch)
    record = service.issue_prediction(session, release.id, snapshot.id)
    assert record.data_mode == "fixture" and record.kind == "formal"
    assert record.generated_at == clock[0] == record.recorded_at
    assert record.payload["target_weight"] == "0.9"
    assert record.payload["cash_weight"] == "0.1"
    session.add.assert_called_once_with(record)


def test_formal_locks_release_then_refreshes_same_instance_as_lifecycle(monkeypatch):
    session, release, snapshot, _, _, _ = issuance(monkeypatch)
    service.issue_prediction(session, release.id, snapshot.id)
    queries = [call.args[0] for call in session.scalar.call_args_list]
    release_query, instance_query = queries[0], queries[2]
    for query, table in (
        (release_query, "strategy_releases"),
        (instance_query, "strategy_instances"),
    ):
        sql = str(query.compile(dialect=postgresql.dialect()))
        assert table in sql and "FOR UPDATE" in sql
    assert instance_query.get_execution_options()["populate_existing"] is True
    assert all(call.args[0] is not StrategyInstance for call in session.get.call_args_list)


@pytest.mark.parametrize("state", ["disabled", "paused", "stopped"])
def test_locked_nonrunning_instance_cannot_publish(monkeypatch, state):
    session, release, snapshot, _, _, _ = issuance(monkeypatch, state=state)
    with pytest.raises(service.PredictionConflict, match="STRATEGY_NOT_RUNNING"):
        service.issue_prediction(session, release.id, snapshot.id)
    session.scalars.assert_not_called()
    session.add.assert_not_called()


def test_clock_is_read_after_lifecycle_lock_wait(monkeypatch):
    session, release, snapshot, _, instance, clock = issuance(monkeypatch)
    values = iter([release, None, instance, "laicai_test_unit", SimpleNamespace(kind="formal")])

    def locked(query):
        value = next(values)
        if value is instance:
            clock[0] = snapshot.cutoff + timedelta(hours=7)
        return value

    session.scalar.side_effect = locked
    with pytest.raises(service.PredictionConflict, match="OUTSIDE_FORMAL_WINDOW"):
        service.issue_prediction(session, release.id, snapshot.id)
    session.scalars.assert_not_called()
    session.add.assert_not_called()


def test_calculation_crossing_original_deadline_cannot_publish(monkeypatch):
    session, release, snapshot, _, _, clock = issuance(monkeypatch)
    readings = iter([clock[0], snapshot.cutoff + timedelta(hours=7)])
    monkeypatch.setattr(service, "utc_now", lambda: next(readings))
    with pytest.raises(service.PredictionConflict, match="OUTSIDE_FORMAL_WINDOW"):
        service.issue_prediction(session, release.id, snapshot.id)
    session.add.assert_not_called()
    session.flush.assert_not_called()


def test_fixture_backfill_keeps_actual_time_and_does_not_lock_running_intent(monkeypatch):
    session, release, snapshot, _, _, clock = issuance(monkeypatch, state="paused")
    clock[0] += timedelta(days=3)
    record = service.issue_prediction(session, release.id, snapshot.id, kind="backfill")
    assert record.kind == "backfill" and record.generated_at == clock[0]
    assert len(session.scalar.call_args_list) == 4
    assert record.payload["action_not_before"] == clock[0].isoformat().replace("+00:00", "Z")


@pytest.mark.parametrize(
    "field,code",
    [("code_hash", "FROZEN_STRATEGY_UNAVAILABLE"), ("config_hash", "FROZEN_CONFIG_MISMATCH")],
)
def test_frozen_release_hash_mismatch_rejects_before_input_read(monkeypatch, field, code):
    session, release, snapshot, _, _, _ = issuance(monkeypatch)
    setattr(release, field, "f" * 64)
    with pytest.raises(service.PredictionConflict, match=code):
        service.issue_prediction(session, release.id, snapshot.id)
    session.scalars.assert_not_called()
    session.add.assert_not_called()


@pytest.mark.parametrize(
    "module_name", ["registry", "kernel", "schemas", "use_review", "review", "source_policy"]
)
def test_loaded_source_mismatch_rejects_without_reading_or_writing_database(
    monkeypatch, module_name
):
    from laicai.market import baostock_prediction_review
    from laicai.research.predictions import schemas

    session = MagicMock(spec=Session)
    module = {
        "registry": registry,
        "kernel": service.kernel,
        "schemas": schemas,
        "use_review": service.use_review,
        "review": baostock_prediction_review,
        "source_policy": source_policy,
    }[module_name]
    target = service.Path(module.__file__)
    read_text = service.Path.read_text

    def changed_source(path, *args, **kwargs):
        value = read_text(path, *args, **kwargs)
        return value + "\n# simulated unloaded edit\n" if path == target else value

    monkeypatch.setattr(service.Path, "read_text", changed_source)
    with pytest.raises(service.PredictionConflict, match="LOADED_ARTIFACT_MISMATCH"):
        service.issue_prediction(session, "unit-release", "unit-snapshot")
    session.scalar.assert_not_called()
    session.add.assert_not_called()
