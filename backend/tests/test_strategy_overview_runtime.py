"""Pure preloaded runtime parity; no Session, provider, API or live data is used."""

import socket
import subprocess
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace as Row

import psycopg
import pytest
import sqlalchemy

from laicai.market import source_policy
from laicai.market.models import CalendarSnapshot, DataSnapshot, Instrument
from laicai.platform import database
from laicai.platform.models import ResearchRun
from laicai.research.pipeline import CalendarInput, SourceEvidence, digest
from laicai.research.strategies import observation_contract, registry, service
from laicai.research.strategies import observation_views as views
from laicai.research.strategies.models import StrategyInstance
from laicai.research.strategies.observation_models import StrategyObservation
from laicai.research.strategies.runtime_reads import RuntimeReadSet

NOW = datetime(2026, 10, 21, 9, tzinfo=UTC)
RELEASE_ID = "00000000-0000-4000-8000-000000000071"
RUN_ID = "00000000-0000-4000-8000-000000000072"


@pytest.fixture(autouse=True)
def no_external_resources(monkeypatch):
    def forbidden(*_args, **_kwargs):
        pytest.fail("OVERVIEW_RUNTIME_EXTERNAL_RESOURCE_FORBIDDEN", pytrace=False)

    for owner, names in (
        (socket, ("socket", "create_connection")),
        (subprocess, ("Popen", "run")),
        (psycopg, ("connect",)),
        (sqlalchemy, ("create_engine",)),
        (database, ("create_database_engine",)),
    ):
        for name in names:
            monkeypatch.setattr(owner, name, forbidden)


class ForbiddenSession:
    def __getattr__(self, name):
        pytest.fail(f"PRELOADED_RUNTIME_TOUCHED_SESSION_{name}", pytrace=False)


def fixture_case(*, desired="running", latest=True, run=False, scope="fixture"):
    instrument_id = "TEST:OVERVIEW_RUNTIME" if scope == "fixture" else "XSHG:510300"
    config = {
        **deepcopy(service.templates()[0]["default_config"]),
        "instrument_ids": [instrument_id],
    }
    release = Row(
        id=RELEASE_ID,
        strategy_version_id="strategy:overview-unit:v1",
        config=config,
        config_hash=digest(config),
        code_hash=registry.CODE_HASH,
        published_at=NOW - timedelta(days=1),
    )
    instance = Row(
        release_id=release.id,
        revision=2,
        desired_state=desired,
        updated_at=NOW - timedelta(minutes=1),
    )
    instrument = Row(
        id=instrument_id,
        venue="TEST" if scope == "fixture" else "XSHG",
        timezone="UTC",
        capabilities={},
    )
    refs = {
        "snapshot_id": "a" * 64,
        "source_observation_id": "b" * 64,
        "calendar_snapshot_id": "c" * 64,
        "calendar_id": "unit-overview-calendar",
        "calendar_evidence_hash": "e" * 64,
        "cutoff": (NOW - timedelta(minutes=5)).isoformat(),
        "sample_count": 21,
        "sources": [
            {
                "source_id": "unit-overview-source",
                "evidence_hash": "d" * 64,
                "evidence_refs": ["unit:metadata-only-not-live"],
            }
        ],
    }
    observation = Row(
        id=digest({"observation": 1}),
        sequence=1,
        release_id=release.id,
        strategy_version_id=release.strategy_version_id,
        run_id=RUN_ID,
        attempt=1,
        instance_revision=2,
        snapshot_id=refs["snapshot_id"],
        source_observation_id=refs["source_observation_id"],
        decision_date=NOW.date(),
        kind="formal",
        data_mode=scope,
        status="valid",
        direction="bullish",
        target_weight=Decimal("0.9"),
        cash_weight=Decimal("0.1"),
        reason_code=None,
        explanation="Synthetic runtime metadata only, not independently issued research.",
        metrics=[{"key": "fast_ma", "label": "MA5", "value": "1.25", "unit": "price"}],
        limitations=["UNIT_ONLY_NOT_MARKET_EVIDENCE"],
        input_refs=refs,
        input_hash="f" * 64,
        config_hash=release.config_hash,
        code_hash=release.code_hash,
        contract_hash="1" * 64,
        generated_at=NOW - timedelta(minutes=4),
        recorded_at=NOW - timedelta(minutes=3),
        valid_until=NOW + timedelta(days=1),
    )
    task = Row(
        id=RUN_ID,
        data_mode=scope,
        instrument_id=instrument_id,
        kind="formal",
        status="queued",
        attempt=0,
        decision_date=NOW.date(),
        updated_at=NOW - timedelta(seconds=2),
        reason_code=None,
        request={
            "job_type": views.JOB_TYPE,
            "release_id": release.id,
            "instance_revision": 2,
            **deepcopy(refs),
            "source_id": "unit-overview-source",
            "source_evidence_hash": "d" * 64,
        },
    )
    keys = views.metadata_keys(release.id)
    values = {
        f"registered_observation_scan.{scope}": NOW.isoformat(),
        keys["scan"]: NOW.isoformat(),
        keys["revision"]: "2",
        keys["reason"]: "OK",
    }
    if run:
        values[keys["run"]] = task.id
    reads = RuntimeReadSet(
        checked_at=NOW,
        release_ids=frozenset({release.id}),
        scope=scope,
        instances={release.id: instance},
        visibility={},
        versions={},
        instruments={instrument_id: instrument},
        values=values,
        latest={release.id: observation} if latest else {},
        runs={task.id: task} if run else {},
        snapshots={},
        calendars={},
        evidence={},
        next_calendars={},
    )
    return Row(
        release=release,
        instance=instance,
        instrument=instrument,
        observation=observation,
        run=task,
        reads=reads,
        keys=keys,
    )


def project(item, **kwargs):
    original = deepcopy(item)
    result = views.runtime_for_release(
        ForbiddenSession(), item.release, now=NOW, read_set=item.reads, **kwargs
    )
    assert item == original
    return result


class LegacySession:
    """Only the old reader's explicit in-memory SELECT/get shapes, never SQL IO."""

    def __init__(self, item):
        self.item, self.calls = item, []

    def _select(self, statement):
        sql = str(statement)
        assert sql.startswith("SELECT ") and "FOR UPDATE" not in sql
        self.calls.append(sql)

    def get(self, model, identifier, **kwargs):
        self.calls.append((model.__name__, identifier, kwargs))
        maps = {
            StrategyInstance: self.item.reads.instances,
            Instrument: self.item.reads.instruments,
            ResearchRun: self.item.reads.runs,
            DataSnapshot: self.item.reads.snapshots,
            CalendarSnapshot: self.item.reads.calendars,
        }
        return maps[model].get(identifier)

    def execute(self, statement):
        self._select(statement)
        assert "FROM platform_metadata" in str(statement)
        return Row(all=lambda: list(self.item.reads.values.items()))

    def scalar(self, statement):
        self._select(statement)
        if str(statement) == "SELECT current_database()":
            return "laicai_test_overview_runtime"
        model = statement.column_descriptions[0]["entity"]
        if model is StrategyObservation:
            return self.item.reads.latest.get(self.item.release.id)
        assert model is CalendarSnapshot
        return self.item.reads.next_calendar(self.item.instrument.id)

    def scalars(self, statement):
        self._select(statement)
        assert "bar_revisions.source_evidence" in str(statement)
        return self.item.reads.evidence.get(statement.compile().params["snapshot_id_1"], [])

    def __getattr__(self, name):
        pytest.fail(f"LEGACY_RUNTIME_UNEXPECTED_SESSION_{name}", pytrace=False)


@pytest.mark.parametrize("desired", ["disabled", "running", "paused", "stopped"])
def test_preloaded_runtime_preserves_four_desired_states_and_legacy_response(desired):
    item = fixture_case(desired=desired)
    result = project(item)
    assert result["instance"]["desired_state"] == desired
    assert result["instance"]["actual_state"] == desired
    assert result["registered"] is True and result["worker_status"] == "online"
    assert result["checked_at"] == NOW.isoformat()
    legacy = LegacySession(item)
    assert views.runtime_for_release(legacy, item.release, now=NOW) == result
    assert legacy.calls


def test_preloaded_exact_queued_run_registers_before_any_observation():
    item = fixture_case(latest=False, run=True)
    result = project(item)
    assert result["registered"] is True and result["instance"]["actual_state"] == "running"
    assert result["latest_observation"] is None and result["last_run"]["id"] == item.run.id
    assert result["last_run"]["attempt"] == 0
    assert views.runtime_for_release(LegacySession(item), item.release, now=NOW) == result


@pytest.mark.parametrize("verified", [True, False])
def test_next_window_uses_only_preloaded_calendar_and_real_pure_verifiers(verified):
    item = fixture_case()
    close = (NOW + timedelta(days=1)).replace(hour=15)
    parsed = CalendarInput(
        calendar_id="unit-next-overview-calendar",
        evidence_hash="e" * 64,
        venue="TEST",
        timezone="UTC",
        covered_start=NOW.date(),
        covered_end=close.date(),
        as_of=NOW - timedelta(days=1),
        verified=True,
        sessions=({"trading_date": close.date(), "close_at": close},),
        evidence_refs=("unit:synthetic-calendar-no-source",),
    )
    calendar = Row(
        id=digest({"mode": "fixture", **parsed.model_dump(mode="json")}),
        data_mode="fixture",
        venue=parsed.venue,
        timezone=parsed.timezone,
        covered_start=parsed.covered_start,
        covered_end=parsed.covered_end,
        as_of=parsed.as_of,
        verified=verified,
        evidence=parsed.model_dump(mode="json", exclude={"sessions"}),
        sessions=parsed.model_dump(mode="json")["sessions"],
    )
    item.reads.next_calendars[item.instrument.id] = calendar
    result = project(item)
    assert result["instance"]["actual_state"] == "running"
    if verified:
        timing = item.release.config["timing"]
        assert result["next_window"] == {
            "decision_date": close.date().isoformat(),
            "window_start": (close + timedelta(minutes=timing["delay_minutes"])).isoformat(),
            "window_end": (close + timedelta(minutes=timing["deadline_minutes"])).isoformat(),
        }
    else:
        assert result["next_window"] is None
    assert views.runtime_for_release(LegacySession(item), item.release, now=NOW) == result


@pytest.mark.parametrize(
    "delta,expected",
    [
        (timedelta(seconds=1), "unknown"),
        (-views.HEARTBEAT_AGE, "online"),
        (-views.HEARTBEAT_AGE - timedelta(microseconds=1), "late"),
    ],
)
def test_dedicated_heartbeat_uses_original_future_and_age_boundary(delta, expected):
    item = fixture_case()
    item.reads.values["registered_observation_scan.fixture"] = (NOW + delta).isoformat()
    result = project(item)
    assert result["worker_status"] == expected
    assert result["registered"] is True  # Registration and liveness are independent.
    assert result["instance"]["actual_state"] == ("running" if expected == "online" else "blocked")
    if expected != "online":
        assert result["instance"]["reason_code"] == "STRATEGY_WORKER_NOT_ONLINE"


@pytest.mark.parametrize("change", ["missing_heartbeat", "bad_heartbeat", "market_only"])
def test_missing_or_other_worker_metadata_never_proves_registered_worker_online(change):
    item = fixture_case()
    item.reads.values.pop("registered_observation_scan.fixture")
    if change == "bad_heartbeat":
        item.reads.values["registered_observation_scan.fixture"] = "not-a-clock"
    elif change == "market_only":
        item.reads.values["market:last_scan"] = NOW.isoformat()
    result = project(item)
    assert result["worker_status"] == "unknown" and result["instance"]["actual_state"] == "blocked"


@pytest.mark.parametrize(
    "change", ["old_scan", "future_scan", "missing_scan", "revision", "old_fact"]
)
def test_scan_and_instance_revision_require_exact_current_registration(change):
    item = fixture_case()
    if change == "old_scan":
        item.reads.values[item.keys["scan"]] = (NOW - timedelta(minutes=4)).isoformat()
    elif change == "future_scan":
        item.reads.values[item.keys["scan"]] = (NOW + timedelta(microseconds=1)).isoformat()
    elif change == "missing_scan":
        item.reads.values.pop(item.keys["scan"])
    elif change == "revision":
        item.reads.values[item.keys["revision"]] = "1"
    else:
        item.observation.instance_revision = 1
    result = project(item)
    assert result["registered"] is False
    assert result["instance"]["reason_code"] == "DISPATCH_NOT_REGISTERED"


@pytest.mark.parametrize(
    "change",
    [
        "job_type",
        "release_id",
        "instance_revision",
        "data_mode",
        "instrument_id",
        "kind",
        "missing_pointer_target",
    ],
)
def test_exact_run_binding_never_falls_back_to_sql_or_an_unrequested_task(change):
    item = fixture_case(latest=False, run=True)
    if change in {"job_type", "release_id", "instance_revision"}:
        item.run.request[change] = 1 if change == "instance_revision" else "other"
    elif change == "missing_pointer_target":
        item.reads.runs.clear()
    else:
        setattr(item.run, change, "real" if change == "data_mode" else "other")
    result = project(item)
    assert result["registered"] is False and result["last_run"] is None
    assert result["instance"]["actual_state"] == "blocked"


def test_new_insufficient_observation_is_not_replaced_by_older_valid_output():
    item = fixture_case()
    older = deepcopy(item.observation)
    item.observation.id = digest({"new-insufficient": 2})
    item.observation.sequence = 2
    item.observation.status = "insufficient"
    item.observation.direction = item.observation.target_weight = item.observation.cash_weight = (
        None
    )
    item.observation.reason_code, item.observation.metrics = "INSUFFICIENT_SAMPLES", []
    result = project(item)
    latest = result["latest_observation"]
    assert latest["id"] != older.id and latest["id"] == item.observation.id
    assert latest["status"] == "insufficient" and latest["metrics"] == []
    assert latest["direction"] is latest["target_weight"] is latest["cash_weight"] is None
    assert result["instance"]["actual_state"] == "blocked"
    assert result["instance"]["reason_code"] == "INPUT_INSUFFICIENT"


@pytest.mark.parametrize("change", ["release", "time", "scope"])
def test_preloaded_context_mismatch_closes_before_any_session_fallback(change):
    item = fixture_case()
    if change == "release":
        item.reads = replace(item.reads, release_ids=frozenset())
    elif change == "time":
        item.reads = replace(item.reads, checked_at=NOW - timedelta(microseconds=1))
    else:
        item.reads = replace(item.reads, scope="real")
    with pytest.raises(service.StrategyConflict, match="STRATEGY_STORAGE_INVALID") as caught:
        project(item)
    assert caught.value.status == 503


def real_fixture(monkeypatch):
    """Unit-only approval and calendar-verifier doubles; never real source permission."""
    item = fixture_case(latest=False, run=True, scope="real")
    snapshot = Row(
        id="a" * 64,
        data_mode="real",
        instrument_id=item.instrument.id,
        cutoff=NOW - timedelta(minutes=5),
        calendar_id="c" * 64,
    )
    calendar = Row(id="c" * 64)
    verified = Row(calendar_id="unit-overview-calendar", evidence_hash="e" * 64, timezone="UTC")
    checks = []

    def verify(row, scope, cutoff):
        assert row is calendar and scope == "real" and cutoff == snapshot.cutoff
        checks.append((row.id, scope, cutoff))
        return verified

    monkeypatch.setattr(observation_contract, "_calendar", verify)
    monkeypatch.setattr(source_policy, "REAL_SOURCE_APPROVALS", {"unit-overview-source": "d" * 64})
    monkeypatch.setattr(
        source_policy, "REAL_CALENDAR_APPROVALS", {"unit-overview-calendar": "e" * 64}
    )
    evidence = SourceEvidence(
        source_id="unit-overview-source",
        evidence_hash="d" * 64,
        identity_verified=True,
        usage_verified=True,
        units_verified=True,
        completion_verified=True,
        reviewed_at=NOW - timedelta(minutes=6),
        covered_start=NOW.date() - timedelta(days=1),
        covered_end=NOW.date() + timedelta(days=1),
        normalization_version="unit-overview/v1",
        price_basis="unadjusted",
        currency="CNY",
        volume_unit="share",
        evidence_refs=("unit:metadata-only-no-provider",),
    ).model_dump(mode="json")
    item.reads.snapshots[snapshot.id] = snapshot
    item.reads.calendars[calendar.id] = calendar
    item.reads.evidence[snapshot.id] = [evidence]
    return item, snapshot, verified, checks


def test_real_preloaded_runtime_preserves_source_gate_and_legacy_dto(monkeypatch):
    item, _, _, checks = real_fixture(monkeypatch)
    result = project(item)
    assert result["registered"] is True and result["instance"]["actual_state"] == "running"
    assert len(checks) == 1
    assert views.runtime_for_release(LegacySession(item), item.release, now=NOW) == result
    assert len(checks) == 2


@pytest.mark.parametrize(
    "change,reason",
    [
        ("no_source_approval", "SOURCE_NOT_VERIFIED"),
        ("no_calendar_approval", "SOURCE_NOT_VERIFIED"),
        ("calendar_hash", "CALENDAR_NOT_APPROVED"),
        ("source_hash", "SOURCE_NOT_VERIFIED"),
        ("snapshot_missing", "INPUT_NOT_READY"),
        ("snapshot_instrument", "SNAPSHOT_MEMBERSHIP_MISMATCH"),
        ("future_snapshot", "SNAPSHOT_MEMBERSHIP_MISMATCH"),
        ("calendar_missing", "CALENDAR_NOT_READY"),
        ("calendar_reference", "CALENDAR_BINDING_MISMATCH"),
        ("calendar_verified_hash", "CALENDAR_BINDING_MISMATCH"),
        ("calendar_timezone", "CALENDAR_INVALID"),
        ("evidence_missing", "INPUT_NOT_READY"),
        ("evidence_source", "SOURCE_NOT_VERIFIED"),
        ("evidence_expired", "SOURCE_COVERAGE_INCOMPLETE"),
        ("evidence_future", "SOURCE_COVERAGE_INCOMPLETE"),
    ],
)
def test_real_preloaded_inputs_fail_closed_without_provider_or_sql(monkeypatch, change, reason):
    item, snapshot, verified, _ = real_fixture(monkeypatch)
    if change == "no_source_approval":
        monkeypatch.setattr(source_policy, "REAL_SOURCE_APPROVALS", {})
    elif change == "no_calendar_approval":
        monkeypatch.setattr(source_policy, "REAL_CALENDAR_APPROVALS", {})
    elif change == "calendar_hash":
        item.run.request["calendar_evidence_hash"] = "f" * 64
    elif change == "source_hash":
        item.run.request["source_evidence_hash"] = "f" * 64
    elif change == "snapshot_missing":
        item.reads.snapshots.clear()
    elif change == "snapshot_instrument":
        snapshot.instrument_id = "XSHG:OTHER"
    elif change == "future_snapshot":
        snapshot.cutoff = NOW + timedelta(seconds=1)
    elif change == "calendar_missing":
        item.reads.calendars.clear()
    elif change == "calendar_reference":
        item.run.request["calendar_snapshot_id"] = "f" * 64
    elif change == "calendar_verified_hash":
        verified.evidence_hash = "f" * 64
    elif change == "calendar_timezone":
        verified.timezone = "Invalid/OverviewTimezone"
    elif change == "evidence_missing":
        item.reads.evidence.clear()
    else:
        evidence = item.reads.evidence[snapshot.id][0]
        field, value = {
            "evidence_source": ("source_id", "not-approved"),
            "evidence_expired": ("covered_end", (NOW.date() - timedelta(days=1)).isoformat()),
            "evidence_future": ("reviewed_at", (NOW + timedelta(seconds=1)).isoformat()),
        }[change]
        evidence[field] = value
    result = project(item)
    assert result["registered"] is True and result["worker_status"] == "online"
    assert result["instance"]["actual_state"] == "blocked"
    assert result["instance"]["reason_code"] == reason
