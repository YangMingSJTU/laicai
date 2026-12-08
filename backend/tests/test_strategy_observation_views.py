"""Read-only runtime evidence and context fencing, with isolated offline mock facts."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from laicai.market import source_policy
from laicai.market.baostock_review import (
    SOURCE_EVIDENCE_HASH,
    SOURCE_ID,
)
from laicai.market.collection import source_evidence
from laicai.market.models import CalendarSnapshot, DataSnapshot, Instrument
from laicai.platform.models import ResearchRun
from laicai.research import strategy_routes
from laicai.research.pipeline import CalendarInput, digest
from laicai.research.strategies import observation_views as views
from laicai.research.strategies import registry, service
from laicai.research.strategies.models import StrategyInstance, StrategyRelease
from laicai.research.strategies.observation_models import StrategyObservation

NOW = datetime(2026, 10, 11, 9, tzinfo=UTC)
RELEASE_ID = "00000000-0000-4000-8000-000000000001"


@pytest.fixture
def release(monkeypatch):
    config = {**service.templates()[0]["default_config"], "instrument_ids": ["TEST:READ_ONLY"]}
    monkeypatch.setattr(views, "utc_now", lambda: NOW)
    return StrategyRelease(
        id=RELEASE_ID,
        draft_id="00000000-0000-4000-8000-000000000002",
        draft_revision=1,
        version=1,
        strategy_version_id="strategy:read-only:v1",
        config=config,
        config_hash=digest(config),
        code_hash=registry.CODE_HASH,
        published_at=NOW - timedelta(days=1),
    )


def fact(release, sequence=1, **updates):
    values = {
        "id": digest({"observation": sequence}),
        "sequence": sequence,
        "release_id": release.id,
        "strategy_version_id": release.strategy_version_id,
        "run_id": "00000000-0000-4000-8000-000000000003",
        "attempt": 1,
        "instance_revision": 2,
        "snapshot_id": "a" * 64,
        "source_observation_id": "b" * 64,
        "decision_date": NOW.date(),
        "kind": "initialization",
        "data_mode": "fixture",
        "status": "valid",
        "direction": "bullish",
        "target_weight": Decimal("0.9"),
        "cash_weight": Decimal("0.1"),
        "reason_code": None,
        "explanation": "明确合成读取测试，不是市场价格或真实发布。",
        "metrics": [{"key": "fast_ma", "label": "短均线", "value": "1.25", "unit": "price"}],
        "limitations": ["synthetic read-only unit fixture"],
        "input_refs": {
            "snapshot_id": "a" * 64,
            "source_observation_id": "b" * 64,
            "calendar_snapshot_id": "e" * 64,
            "calendar_id": "unit-calendar",
            "calendar_evidence_hash": "f" * 64,
            "cutoff": (NOW - timedelta(minutes=5)).isoformat(),
            "sample_count": 21,
            "sources": [
                {
                    "source_id": "synthetic-read-unit",
                    "evidence_hash": "1" * 64,
                    "evidence_refs": ["unit:synthetic-not-live"],
                }
            ],
        },
        "input_hash": "c" * 64,
        "config_hash": release.config_hash,
        "code_hash": release.code_hash,
        "contract_hash": "d" * 64,
        "generated_at": NOW - timedelta(minutes=4),
        "recorded_at": NOW - timedelta(minutes=3),
        "valid_until": NOW + timedelta(days=1),
    }
    return StrategyObservation(**{**values, **updates})


def page_session(release, rows=(), maximum=1, database="laicai_test_read"):
    session = MagicMock(spec=Session)
    session.scalar.side_effect = [release, database, maximum]
    session.scalars.return_value = list(rows)
    return session


def runtime_session(release, *, latest=None, state="running", metadata=None, run=None):
    session = MagicMock(spec=Session)
    instance = StrategyInstance(
        release_id=release.id, revision=2, desired_state=state, updated_at=NOW
    )
    objects = {StrategyInstance: instance, Instrument: None, ResearchRun: run}
    session.get.side_effect = lambda model, _identifier, **_kwargs: objects[model]
    session.scalar.side_effect = ["laicai_test_read", latest]
    session.execute.return_value.all.return_value = list((metadata or {}).items())
    return session, instance


def scanner_metadata(release, **updates):
    keys = views.metadata_keys(release.id)
    values = {
        "registered_observation_scan.fixture": NOW.isoformat(),
        keys["scan"]: NOW.isoformat(),
        keys["revision"]: "2",
        keys["reason"]: "OK",
    }
    return {**values, **updates}


def assert_read_only(session):
    for name in ("add", "add_all", "delete", "flush", "commit"):
        getattr(session, name).assert_not_called()


def test_page_freezes_identity_watermark_and_uses_decimal_strings(release):
    session = page_session(release, [fact(release, 2), fact(release, 1)], maximum=2)
    result = views.page(session, release.id, limit=1)
    assert result["release_id"] == release.id and result["data_mode"] == "fixture"
    assert result["items"][0]["target_weight"] == "0.9"
    assert result["items"][0]["inputs"]["sample_count"] == 21
    assert result["as_of"] == NOW.isoformat()
    assert views.decode(result["context"])["sequence"] == 2
    assert views.decode(result["next_cursor"])["before"] == 2
    release_lock = session.scalar.call_args_list[0].args[0]
    assert "FOR UPDATE" in str(release_lock.compile(dialect=postgresql.dialect()))
    query = session.scalars.call_args.args[0].compile(dialect=postgresql.dialect())
    assert "recorded_at <=" in str(query) and "sequence <=" in str(query)
    assert "fixture" in query.params.values()
    assert_read_only(session)


def test_existing_context_remains_fixed_after_new_commits(release):
    first = views.page(page_session(release, maximum=2), release.id)
    session = page_session(release, [fact(release, 1)], maximum=3)
    cursor = views.encode({"context_hash": digest(first["context"]), "before": 2})
    result = views.page(session, release.id, context=first["context"], cursor=cursor)
    assert result["context"] == first["context"] and result["as_of"] == first["as_of"]
    query = session.scalars.call_args.args[0].compile(dialect=postgresql.dialect())
    assert list(query.params.values()).count(2) >= 2
    assert_read_only(session)


def test_inputs_expose_only_frozen_public_source_references_without_bar_payload(release):
    row = fact(release)
    row.input_refs["bar_ids"] = ["2" * 64]
    result = views.row_dict(row, views.identity(release))
    inputs = result["inputs"]
    assert inputs["source_observation_id"] == row.source_observation_id
    assert inputs["calendar_snapshot_id"] == "e" * 64
    assert inputs["calendar_evidence_hash"] == "f" * 64
    assert inputs["sources"] == row.input_refs["sources"]
    assert set(inputs) == {
        "snapshot_id",
        "input_hash",
        "source_observation_id",
        "calendar_snapshot_id",
        "calendar_id",
        "calendar_evidence_hash",
        "cutoff",
        "sample_count",
        "sources",
    }


@pytest.mark.parametrize(
    "updates",
    [
        {"source_observation_id": "2" * 64},
        {"calendar_snapshot_id": None},
        {"calendar_evidence_hash": "not-a-hash"},
        {"sources": None},
        {"sources": []},
        {"sources": [None]},
        {"sources": [{"source_id": "synthetic-read-unit"}]},
        {"sources": [{"source_id": "", "evidence_hash": "1" * 64, "evidence_refs": ["unit:a"]}]},
        {"sources": [{"source_id": "unit", "evidence_hash": True, "evidence_refs": ["unit:a"]}]},
        {"sources": [{"source_id": "unit", "evidence_hash": "1" * 64, "evidence_refs": []}]},
        {"sources": [{"source_id": "unit", "evidence_hash": "1" * 64, "evidence_refs": [None]}]},
        {
            "sources": [
                {"source_id": "unit", "evidence_hash": "1" * 64, "evidence_refs": {"url": "unit:a"}}
            ]
        },
        {
            "sources": [
                {
                    "source_id": "unit",
                    "evidence_hash": "1" * 64,
                    "evidence_refs": ["unit:a"],
                    "raw_response": "not-public",
                }
            ]
        },
    ],
)
def test_missing_or_malformed_frozen_source_is_not_fabricated(release, updates):
    row = fact(release)
    row.input_refs.update(updates)
    with pytest.raises(service.StrategyConflict, match="STRATEGY_OBSERVATION_STORAGE_INVALID"):
        views.row_dict(row, views.identity(release))


@pytest.mark.parametrize(
    "change",
    [
        {"release_id": "other-release"},
        {"data_mode": "real"},
        {"config_hash": "f" * 64},
        {"code_hash": "f" * 64},
        {"sequence": True},
        {"sequence": 3},
        {"version": True},
        {"as_of": (NOW + timedelta(seconds=1)).isoformat()},
        {"as_of": "2026-10-11T09:00:00"},
    ],
)
def test_context_cannot_cross_release_mode_hash_time_or_watermark(release, change):
    first = views.page(page_session(release, maximum=2), release.id)
    token = views.encode({**views.decode(first["context"]), **change})
    session = page_session(release, maximum=2)
    with pytest.raises(service.StrategyConflict, match="OBSERVATION_CONTEXT_MISMATCH"):
        views.page(session, release.id, context=token)
    assert_read_only(session)


@pytest.mark.parametrize("token", ["not-base64!", "W10", "e30", "x" * 2049])
def test_invalid_context_is_explicit_and_read_only(release, token):
    with pytest.raises(service.StrategyConflict):
        views.page(page_session(release), release.id, context=token)


def test_cursor_without_context_or_from_another_context_is_rejected(release):
    session = page_session(release)
    with pytest.raises(service.StrategyConflict, match="CURSOR_CONTEXT_MISMATCH"):
        views.page(session, release.id, cursor="unused")
    session.scalar.assert_not_called()
    first = views.page(page_session(release), release.id)
    cursor = views.encode({"context_hash": "f" * 64, "before": 1})
    with pytest.raises(service.StrategyConflict, match="CURSOR_CONTEXT_MISMATCH"):
        views.page(page_session(release), release.id, context=first["context"], cursor=cursor)


def test_empty_observations_are_empty_not_a_sample_result(release):
    result = views.page(page_session(release, maximum=0), release.id)
    assert result["items"] == [] and result["next_cursor"] is None


def test_fixture_reads_require_a_separate_test_database_segment(release):
    with pytest.raises(service.StrategyConflict, match="FIXTURE_TEST_DATABASE_REQUIRED"):
        views.page(page_session(release, database="laicai_personal_testdata"), release.id)


def test_insufficient_samples_preserve_null_signal_weights_and_metrics(release):
    row = fact(
        release,
        status="insufficient",
        direction=None,
        target_weight=None,
        cash_weight=None,
        reason_code="INSUFFICIENT_SAMPLES",
        metrics=[],
    )
    result = views.row_dict(row, views.identity(release))
    assert result["status"] == "insufficient"
    assert result["direction"] is result["target_weight"] is result["cash_weight"] is None
    assert result["metrics"] == [] and result["reason_code"] == "INSUFFICIENT_SAMPLES"


@pytest.mark.parametrize(
    "updates",
    [
        {"data_mode": "real"},
        {"config_hash": "f" * 64},
        {"code_hash": "f" * 64},
        {"status": "insufficient"},
        {"direction": "bearish"},
        {"generated_at": NOW + timedelta(hours=1)},
        {"metrics": [{"key": "a", "label": "a", "value": "NaN", "unit": "price"}]},
        {"metrics": [{"key": "a", "label": "a", "value": 1.2, "unit": "price"}]},
    ],
)
def test_invalid_or_mixed_mode_fact_is_not_rendered_as_available(release, updates):
    with pytest.raises(service.StrategyConflict, match="STRATEGY_OBSERVATION_STORAGE_INVALID"):
        views.row_dict(fact(release, **updates), views.identity(release))


def test_running_intent_and_market_heartbeat_do_not_prove_registered_worker(release):
    session, _ = runtime_session(
        release, latest=fact(release), metadata={"market:last_scan": NOW.isoformat()}
    )
    result = views.runtime_for_release(session, release)
    assert result["worker_status"] == "unknown" and not result["registered"]
    assert result["instance"]["actual_state"] == "blocked"
    assert_read_only(session)


def test_dedicated_fresh_worker_and_current_epoch_fact_prove_ready_not_merely_intent(release):
    session, _ = runtime_session(release, latest=fact(release), metadata=scanner_metadata(release))
    result = views.runtime_for_release(session, release)
    assert result["worker_status"] == "online" and result["registered"]
    assert result["instance"]["actual_state"] == "running"
    assert result["latest_observation"]["id"] == fact(release).id
    assert_read_only(session)


def registered_run(release, **updates):
    return SimpleNamespace(
        **{
            "id": "00000000-0000-4000-8000-000000000005",
            "data_mode": "fixture",
            "instrument_id": release.config["instrument_ids"][0],
            "kind": "formal",
            "status": "queued",
            "attempt": 0,
            "decision_date": NOW.date(),
            "updated_at": NOW,
            "reason_code": None,
            "request": {
                "job_type": views.JOB_TYPE,
                "release_id": release.id,
                "instance_revision": 2,
            },
            **updates,
        }
    )


def test_current_epoch_queued_task_proves_registration_before_first_result(release):
    run = registered_run(release)
    metadata = scanner_metadata(release, **{views.metadata_keys(release.id)["run"]: run.id})
    session, _ = runtime_session(release, run=run, metadata=metadata)
    result = views.runtime_for_release(session, release)
    assert result["registered"] and result["instance"]["actual_state"] == "running"
    assert result["last_run"]["attempt"] == 0 and result["latest_observation"] is None


@pytest.mark.parametrize("status", ["failed", "missed", "blocked"])
def test_failed_task_overrides_old_ok_scanner_reason(release, status):
    run = registered_run(release, status=status)
    metadata = scanner_metadata(release, **{views.metadata_keys(release.id)["run"]: run.id})
    session, _ = runtime_session(release, run=run, metadata=metadata)
    result = views.runtime_for_release(session, release)
    assert result["registered"] and result["instance"]["actual_state"] == "blocked"
    assert result["last_run"]["status"] == status


@pytest.mark.parametrize(
    "field,value", [("instance_revision", 1), ("release_id", "other"), ("job_type", "market")]
)
def test_foreign_or_old_epoch_task_does_not_prove_registration(release, field, value):
    run = registered_run(release)
    run.request[field] = value
    metadata = scanner_metadata(release, **{views.metadata_keys(release.id)["run"]: run.id})
    session, _ = runtime_session(release, run=run, metadata=metadata)
    result = views.runtime_for_release(session, release)
    assert not result["registered"] and result["instance"]["actual_state"] == "blocked"
    assert result["last_run"] is None


def evidence_inputs(monkeypatch, *, timezone="Asia/Shanghai"):
    # Metadata-only mock records: no quotes, database writes or approved real
    # calendar are fabricated. A unit-only approval exercises the shared reader.
    calendar_input = CalendarInput(
        calendar_id="unit-read-timezone",
        evidence_hash="e" * 64,
        venue="UNIT",
        timezone=timezone,
        covered_start=date(2026, 1, 1),
        covered_end=date(2027, 1, 2),
        as_of=NOW - timedelta(days=1),
        verified=True,
        sessions=(),
        evidence_refs=("unit:metadata-only-no-quotes",),
    )
    calendar = CalendarSnapshot(
        id=digest({"mode": "real", **calendar_input.model_dump(mode="json")}),
        data_mode="real",
        **calendar_input.model_dump(
            exclude={"calendar_id", "evidence_hash", "evidence_refs", "sessions"}
        ),
        sessions=[],
        evidence=calendar_input.model_dump(mode="json", exclude={"sessions"}),
    )
    snapshot = DataSnapshot(
        id="a" * 64,
        instrument_id="XSHG:510300",
        data_mode="real",
        calendar_id=calendar.id,
        cutoff=NOW,
    )
    session = MagicMock(spec=Session)
    records = {DataSnapshot: snapshot, CalendarSnapshot: calendar}
    session.get.side_effect = lambda model, _identifier, **_kwargs: records[model]
    session.scalars.return_value = [source_evidence().model_dump(mode="json")]
    request = {
        "source_id": SOURCE_ID,
        "source_evidence_hash": SOURCE_EVIDENCE_HASH,
        "calendar_snapshot_id": calendar.id,
        "calendar_id": calendar_input.calendar_id,
        "calendar_evidence_hash": calendar_input.evidence_hash,
        "snapshot_id": snapshot.id,
    }
    monkeypatch.setattr(
        source_policy,
        "REAL_CALENDAR_APPROVALS",
        {calendar_input.calendar_id: calendar_input.evidence_hash},
    )
    return session, request, snapshot, calendar, records


@pytest.mark.parametrize(
    "change,code",
    [
        ("source", "SOURCE_NOT_VERIFIED"),
        ("calendar", "CALENDAR_NOT_APPROVED"),
        ("expired", "SOURCE_COVERAGE_INCOMPLETE"),
    ],
)
def test_runtime_evidence_requires_exact_current_approval_and_coverage(monkeypatch, change, code):
    session, request, _, _, _ = evidence_inputs(monkeypatch)
    if change == "source":
        monkeypatch.setattr(source_policy, "REAL_SOURCE_APPROVALS", {SOURCE_ID: "f" * 64})
    elif change == "calendar":
        monkeypatch.setattr(
            source_policy, "REAL_CALENDAR_APPROVALS", {request["calendar_id"]: "f" * 64}
        )
    now = NOW.replace(year=2027) if change == "expired" else NOW
    assert (
        views.evidence_reason(
            session,
            {"data_mode": "real", "instrument_id": "XSHG:510300"},
            SimpleNamespace(request=request),
            None,
            now,
        )
        == code
    )
    assert_read_only(session)


@pytest.mark.parametrize("binding", ["run", "latest_observation"])
@pytest.mark.parametrize(
    "timezone,now,expected",
    [
        ("Asia/Shanghai", datetime(2026, 12, 31, 15, 59, 59, 999999, tzinfo=UTC), None),
        ("Asia/Shanghai", datetime(2026, 12, 31, 16, tzinfo=UTC), "SOURCE_COVERAGE_INCOMPLETE"),
        ("America/New_York", datetime(2027, 1, 1, 4, 59, 59, tzinfo=UTC), None),
        ("America/New_York", datetime(2027, 1, 1, 5, tzinfo=UTC), "SOURCE_COVERAGE_INCOMPLETE"),
        ("UTC", datetime(2026, 12, 31, 23, 59, 59, tzinfo=UTC), None),
        ("UTC", datetime(2027, 1, 1, tzinfo=UTC), "SOURCE_COVERAGE_INCOMPLETE"),
    ],
)
def test_source_expiry_uses_same_snapshot_frozen_calendar_local_day(
    monkeypatch, timezone, now, expected, binding
):
    session, request, snapshot, calendar, _ = evidence_inputs(monkeypatch, timezone=timezone)
    request["sources"] = [{"source_id": SOURCE_ID, "evidence_hash": SOURCE_EVIDENCE_HASH}]
    run = SimpleNamespace(request=request) if binding == "run" else None
    latest = SimpleNamespace(input_refs=request) if binding == "latest_observation" else None
    assert (
        views.evidence_reason(
            session,
            {"data_mode": "real", "instrument_id": snapshot.instrument_id},
            run,
            latest,
            now,
        )
        == expected
    )
    assert session.get.call_args_list[0].args == (DataSnapshot, snapshot.id)
    assert session.get.call_args_list[1].args == (CalendarSnapshot, snapshot.calendar_id)
    assert snapshot.calendar_id == calendar.id == request["calendar_snapshot_id"]
    assert_read_only(session)


@pytest.mark.parametrize(
    "change,expected",
    [
        ("snapshot_missing", "INPUT_NOT_READY"),
        ("snapshot_instrument", "SNAPSHOT_MEMBERSHIP_MISMATCH"),
        ("calendar_missing", "CALENDAR_NOT_READY"),
        ("calendar_snapshot_ref", "CALENDAR_BINDING_MISMATCH"),
        ("calendar_unverified", "CALENDAR_BINDING_MISMATCH"),
        ("calendar_hash", "CALENDAR_BINDING_MISMATCH"),
        ("calendar_timezone_column", "CALENDAR_BINDING_MISMATCH"),
        ("calendar_timezone_invalid", "CALENDAR_INVALID"),
        ("calendar_timezone_empty", "CALENDAR_INVALID"),
    ],
)
def test_missing_or_unverified_calendar_never_supplies_an_assumed_timezone(
    monkeypatch, change, expected
):
    timezone = (
        "Invalid/UnitTimezone"
        if change == "calendar_timezone_invalid"
        else ("" if change == "calendar_timezone_empty" else "Asia/Shanghai")
    )
    session, request, snapshot, calendar, records = evidence_inputs(monkeypatch, timezone=timezone)
    if change == "snapshot_missing":
        records[DataSnapshot] = None
    elif change == "snapshot_instrument":
        snapshot.instrument_id = "XSHG:OTHER"
    elif change == "calendar_missing":
        records[CalendarSnapshot] = None
    elif change == "calendar_snapshot_ref":
        request["calendar_snapshot_id"] = "f" * 64
    elif change == "calendar_unverified":
        calendar.verified = False
    elif change == "calendar_hash":
        calendar.id = "f" * 64
        snapshot.calendar_id = request["calendar_snapshot_id"] = calendar.id
    elif change == "calendar_timezone_column":
        calendar.timezone = "UTC"
    assert (
        views.evidence_reason(
            session,
            {"data_mode": "real", "instrument_id": "XSHG:510300"},
            SimpleNamespace(request=request),
            None,
            NOW,
        )
        == expected
    )
    session.scalars.assert_not_called()
    assert_read_only(session)


@pytest.mark.parametrize("change", ["calendar_missing", "timezone_invalid"])
def test_real_runtime_cannot_claim_online_dispatch_without_valid_snapshot_timezone(
    release, monkeypatch, change
):
    evidence_session, request, _, _, records = evidence_inputs(
        monkeypatch,
        timezone="Invalid/UnitTimezone" if change == "timezone_invalid" else "Asia/Shanghai",
    )
    if change == "calendar_missing":
        records[CalendarSnapshot] = None
    release.config = {**release.config, "instrument_ids": ["XSHG:510300"]}
    release.config_hash = digest(release.config)
    run = registered_run(release, data_mode="real")
    run.request.update(request)
    metadata = scanner_metadata(release, **{views.metadata_keys(release.id)["run"]: run.id})
    metadata["registered_observation_scan.real"] = metadata.pop(
        "registered_observation_scan.fixture"
    )
    session, instance = runtime_session(release, run=run, metadata=metadata)
    records.update({StrategyInstance: instance, Instrument: None, ResearchRun: run})
    session.get.side_effect = evidence_session.get.side_effect
    session.scalar.side_effect = [None]
    result = views.runtime_for_release(session, release)
    assert result["worker_status"] == "online" and result["registered"]
    assert result["instance"]["actual_state"] == "blocked"
    assert result["instance"]["reason_code"] == (
        "CALENDAR_NOT_READY" if change == "calendar_missing" else "CALENDAR_INVALID"
    )
    assert_read_only(session)


@pytest.mark.parametrize(
    "updates",
    [
        {"registered_observation_scan.fixture": (NOW - timedelta(minutes=4)).isoformat()},
        {"registered_observation_scan.fixture": (NOW + timedelta(seconds=1)).isoformat()},
        {"registered_observation_scan.fixture": "bad"},
        {views.metadata_keys(RELEASE_ID)["revision"]: "1"},
        {views.metadata_keys(RELEASE_ID)["scan"]: (NOW - timedelta(minutes=4)).isoformat()},
    ],
)
def test_stale_future_invalid_or_old_epoch_scan_never_promotes_running(release, updates):
    session, _ = runtime_session(
        release, latest=fact(release), metadata=scanner_metadata(release, **updates)
    )
    assert views.runtime_for_release(session, release)["instance"]["actual_state"] == "blocked"


def test_fresh_scanner_without_current_epoch_task_or_observation_is_not_registered(release):
    session, _ = runtime_session(
        release, latest=fact(release, instance_revision=1), metadata=scanner_metadata(release)
    )
    result = views.runtime_for_release(session, release)
    assert not result["registered"] and result["instance"]["actual_state"] == "blocked"


@pytest.mark.parametrize("state", ["disabled", "paused", "stopped"])
def test_worker_recovery_does_not_override_user_lifecycle(release, state):
    session, _ = runtime_session(
        release, latest=fact(release), state=state, metadata=scanner_metadata(release)
    )
    result = views.runtime_for_release(session, release)
    assert result["instance"]["actual_state"] == state
    assert result["latest_observation"] is not None


def test_insufficient_fact_is_visible_but_not_promoted_to_active_output(release):
    latest = fact(
        release,
        status="insufficient",
        direction=None,
        target_weight=None,
        cash_weight=None,
        reason_code="INSUFFICIENT_SAMPLES",
        metrics=[],
    )
    session, _ = runtime_session(release, latest=latest, metadata=scanner_metadata(release))
    result = views.runtime_for_release(session, release)
    assert result["registered"] and result["instance"]["actual_state"] == "blocked"
    assert result["instance"]["reason_code"] == "INPUT_INSUFFICIENT"


@pytest.mark.parametrize("field", ["code_hash", "config_hash"])
def test_runtime_hash_mismatch_keeps_history_but_blocks_new_execution(release, field):
    setattr(release, field, "f" * 64)
    session, _ = runtime_session(release, latest=fact(release), metadata=scanner_metadata(release))
    result = views.runtime_for_release(session, release)
    assert result["instance"]["actual_state"] == "blocked"
    assert result["latest_observation"] is not None


def client(monkeypatch, action=None, error=None):
    app = FastAPI()
    app.state.engine = object()
    app.include_router(strategy_routes.router, prefix="/api/v1")
    monkeypatch.setattr(
        strategy_routes, "database_health", lambda _: SimpleNamespace(status="ready")
    )
    session = MagicMock(spec=Session)
    session.__enter__.return_value = session
    monkeypatch.setattr(strategy_routes, "Session", lambda _: session)
    if action is not None:
        monkeypatch.setattr(views, "runtime", lambda *_: action)
        monkeypatch.setattr(views, "page", lambda *_, **__: action)
    if error is not None:

        def rejected(*_, **__):
            raise error

        monkeypatch.setattr(views, "runtime", rejected)
        monkeypatch.setattr(views, "page", rejected)
    return TestClient(app), session


@pytest.mark.parametrize("path", ["runtime", "observations"])
def test_http_views_are_no_store_reads_with_no_mutation_or_enqueue(monkeypatch, path):
    api, session = client(monkeypatch, action={"items": []})
    response = api.get(f"/api/v1/strategies/releases/{RELEASE_ID}/{path}")
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    assert_read_only(session)
    assert api.post(f"/api/v1/strategies/releases/{RELEASE_ID}/{path}", json={}).status_code == 405


def test_http_storage_failure_is_explicit_503_and_sanitized(monkeypatch):
    api, _ = client(monkeypatch, error=SQLAlchemyError("postgres://secret:password@private"))
    response = api.get(f"/api/v1/strategies/releases/{RELEASE_ID}/runtime")
    assert response.status_code == 503
    assert "password" not in response.text and "private" not in response.text


def test_http_context_conflict_and_limits_are_explicit(monkeypatch):
    api, _ = client(
        monkeypatch, error=service.StrategyConflict("CURSOR_CONTEXT_MISMATCH", status=422)
    )
    response = api.get(f"/api/v1/strategies/releases/{RELEASE_ID}/observations")
    assert (
        response.status_code == 422
        and response.json()["detail"]["code"] == "CURSOR_CONTEXT_MISMATCH"
    )
    assert (
        api.get(
            f"/api/v1/strategies/releases/{RELEASE_ID}/observations", params={"limit": 101}
        ).status_code
        == 422
    )
