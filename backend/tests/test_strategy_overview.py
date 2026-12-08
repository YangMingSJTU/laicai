"""Offline bounded projections; these facts are synthetic, not source coverage."""

from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy.dialects import postgresql
from starlette.datastructures import QueryParams
from test_strategy_observation_views import fact

from laicai.market import strategy_views
from laicai.research.pipeline import digest
from laicai.research.strategies import observation_views, registry, service
from laicai.research.strategies import overview_views as views
from laicai.research.strategies.runtime_reads import RuntimeReadSet

NOW = datetime(2026, 10, 11, 9, tzinfo=UTC)


class NoSession:
    def __getattr__(self, _name):
        pytest.fail("OVERVIEW_UNEXPECTED_SQL", pytrace=False)


def fixture(index=1, *, name="Synthetic overview", desired="disabled", scope="fixture"):
    instrument_id = "TEST:OVERVIEW" if scope == "fixture" else "XSHG:510300"
    config = {
        **deepcopy(service.templates()[0]["default_config"]),
        "name": name,
        "instrument_ids": [instrument_id],
    }
    draft_id = f"00000000-0000-4000-8000-{index:012d}"
    row = SimpleNamespace(
        id=f"10000000-0000-4000-8000-{index:012d}",
        draft_id=draft_id,
        version=1,
        draft_revision=1,
        strategy_version_id=f"strategy:{draft_id}:v1",
        config=config,
        config_hash=digest(config),
        code_hash=registry.CODE_HASH,
        published_at=NOW - timedelta(days=1),
    )
    instance = SimpleNamespace(
        release_id=row.id, revision=2, desired_state=desired, updated_at=NOW - timedelta(hours=1)
    )
    visibility = SimpleNamespace(
        release_id=row.id, revision=1, archived=False, updated_at=row.published_at
    )
    version = SimpleNamespace(
        id=row.strategy_version_id,
        code_hash=row.code_hash,
        parameters=deepcopy(config["parameters"]),
        output_type=config["output_type"],
    )
    instrument = SimpleNamespace(
        id=instrument_id,
        symbol=instrument_id.split(":")[1],
        venue=instrument_id.split(":")[0],
        name="Synthetic TEST instrument",
        asset_type="etf",
        currency="CNY",
        timezone="Asia/Shanghai",
        verification_status="fixture" if scope == "fixture" else "verified",
        capabilities={"research": {"status": "enabled"}},
    )
    reads = RuntimeReadSet(
        NOW,
        frozenset({row.id}),
        scope,
        {row.id: instance},
        {row.id: visibility},
        {version.id: version},
        {instrument.id: instrument},
        {},
        {},
        {},
        {},
        {},
        {},
        {},
    )
    return row, reads


def install(monkeypatch, rows, reads, counts=None):
    monkeypatch.setattr(views, "utc_now", lambda: NOW)
    monkeypatch.setattr(views, "_scope", lambda *_: None)
    monkeypatch.setattr(views, "_candidates", lambda *_: rows)
    monkeypatch.setattr(views, "load_runtime_reads", lambda *_args, **_kwargs: reads)
    monkeypatch.setattr(views, "_accounts", lambda *_: counts or {})


def filters(**values):
    return views.parse_filters(QueryParams(values))


def test_complete_release_and_original_runtime_are_reused_without_any_sql(monkeypatch):
    row, reads = fixture()
    install(monkeypatch, [row], reads, {row.id: 2})
    result = views.overview(NoSession(), filters(scope="fixture"))
    assert set(result) == {
        "contract",
        "scope",
        "checked_at",
        "expires_at",
        "filters",
        "categories",
        "capacity",
        "total",
        "items",
    }
    assert set(result["filters"]) == views.QUERY_KEYS - {"scope"}
    assert result["total"] == len(result["items"]) == 1
    item = result["items"][0]
    assert item["category_ids"] == []
    assert item["visible_account_count"] == 2
    assert item["release"]["instance"] == item["runtime"]["instance"]
    assert item["runtime"] == observation_views.runtime_for_release(
        NoSession(), row, now=NOW, read_set=reads
    )
    assert item["runtime"]["checked_at"] == result["checked_at"]
    assert datetime.fromisoformat(result["expires_at"]) == NOW + timedelta(seconds=60)


@pytest.mark.parametrize(
    "field,value",
    [
        ("id", "bad"),
        ("draft_id", "bad"),
        ("version", True),
        ("version", 0),
        ("draft_revision", 1.0),
        ("strategy_version_id", "strategy:other:v1"),
        ("config_hash", "f" * 64),
        ("code_hash", "not-a-hash"),
        ("published_at", NOW + timedelta(microseconds=1)),
        ("published_at", NOW.replace(tzinfo=None)),
    ],
)
def test_release_anchor_corruption_is_closed(field, value):
    row, reads = fixture()
    setattr(row, field, value)
    with pytest.raises(service.StrategyConflict, match="STRATEGY_STORAGE_INVALID"):
        views._validate_release(row, reads, NOW)


@pytest.mark.parametrize(
    "table,field,value",
    [
        ("instances", "revision", True),
        ("instances", "desired_state", "online"),
        ("instances", "updated_at", NOW + timedelta(seconds=1)),
        ("visibility", "archived", 0),
        ("visibility", "revision", 0),
        ("visibility", "updated_at", NOW - timedelta(days=2)),
        ("versions", "code_hash", "f" * 64),
        ("versions", "parameters", {"fast_period": True, "slow_period": 20}),
        ("versions", "output_type", "other"),
    ],
)
def test_related_static_anchors_are_closed(table, field, value):
    row, reads = fixture()
    obj = next(iter(getattr(reads, table).values()))
    setattr(obj, field, value)
    with pytest.raises(service.StrategyConflict, match="STRATEGY_STORAGE_INVALID"):
        views._validate_release(row, reads, NOW)


@pytest.mark.parametrize("table", ["instances", "visibility", "versions", "instruments"])
def test_missing_preloaded_anchor_never_falls_back(table):
    row, reads = fixture()
    reads = replace(reads, **{table: {}})
    with pytest.raises(service.StrategyConflict, match="STRATEGY_STORAGE_INVALID"):
        views._validate_release(row, reads, NOW)


@pytest.mark.parametrize(
    "field,value",
    [
        ("id", "TEST:OTHER"),
        ("venue", "XSHG"),
        ("symbol", "OTHER"),
        ("asset_type", "unknown"),
        ("currency", "cny"),
        ("name", " "),
        ("timezone", "not/a-zone"),
        ("verification_status", "verified"),
    ],
)
def test_fixture_instrument_is_not_inferred_or_relabelled(field, value):
    row, reads = fixture()
    setattr(next(iter(reads.instruments.values())), field, value)
    with pytest.raises(service.StrategyConflict, match="STRATEGY_STORAGE_INVALID"):
        views._validate_release(row, reads, NOW)


def test_closed_config_json_types_cannot_be_rehashed_into_a_valid_release():
    row, reads = fixture()
    row.config["timing"]["completed_data_required"] = 1
    row.config_hash = digest(row.config)
    with pytest.raises(service.StrategyConflict, match="STRATEGY_STORAGE_INVALID"):
        views._validate_release(row, reads, NOW)


@pytest.mark.parametrize("change", ["future", "mode", "hash", "revision", "sequence"])
def test_bad_latest_raw_observation_fails_without_showing_an_older_good_one(monkeypatch, change):
    row, reads = fixture()
    value = fact(row)
    if change == "future":
        value.recorded_at = NOW + timedelta(seconds=1)
    elif change == "mode":
        value.data_mode = "real"
    elif change == "hash":
        value.config_hash = "f" * 64
    elif change == "revision":
        value.instance_revision = 3
    else:
        value.sequence = True
    reads = replace(reads, latest={row.id: value})
    install(monkeypatch, [row], reads)
    with pytest.raises(service.StrategyConflict, match="STRATEGY_OBSERVATION_STORAGE_INVALID"):
        views.overview(NoSession(), filters(scope="fixture"))


def test_actual_state_filter_is_applied_to_the_complete_batch(monkeypatch):
    row, reads = fixture(desired="running")
    install(monkeypatch, [row], reads)
    blocked = views.overview(NoSession(), filters(scope="fixture", actual_state="blocked"))
    assert blocked["total"] == 1
    running = views.overview(NoSession(), filters(scope="fixture", actual_state="running"))
    assert running["total"] == 0 and running["items"] == []


@pytest.mark.parametrize("remaining", [0, 1, 30, 60, 180])
def test_expiry_cannot_cross_a_positive_scan_or_heartbeat_boundary(remaining):
    row, reads = fixture()
    boundary = NOW + timedelta(seconds=remaining)
    scan = boundary - observation_views.HEARTBEAT_AGE
    reads.values[observation_views.metadata_keys(row.id)["scan"]] = scan.isoformat()
    runtime = {
        "release_id": row.id,
        "worker_status": "online",
        "worker_last_scan": scan.isoformat(),
        "registered": True,
        "latest_observation": None,
    }
    assert views._expires(runtime, reads, NOW) == min(boundary, NOW + timedelta(seconds=60))


def test_observation_validity_bounds_expiry_but_expired_history_does_not_become_current():
    row, reads = fixture()
    runtime = {
        "release_id": row.id,
        "worker_status": "unknown",
        "registered": False,
        "latest_observation": {"valid_until": (NOW + timedelta(seconds=2)).isoformat()},
    }
    assert views._expires(runtime, reads, NOW) == NOW + timedelta(seconds=2)
    runtime["latest_observation"]["valid_until"] = (NOW - timedelta(days=1)).isoformat()
    assert views._expires(runtime, reads, NOW) == NOW + timedelta(seconds=60)


class RowsSession:
    def __init__(self, rows):
        self.rows, self.queries = rows, []

    def scalars(self, query):
        self.queries.append(query)
        return self.rows


def test_capacity_is_checked_before_actual_state_filter_and_never_truncated():
    session = RowsSession([object() for _ in range(201)])
    with pytest.raises(service.StrategyConflict, match="OVERVIEW_CAPACITY_EXCEEDED") as error:
        views._candidates(session, filters(actual_state="running"), [])
    assert error.value.status == 422
    sql = str(session.queries[0].compile(dialect=postgresql.dialect()))
    assert "LEFT OUTER JOIN" in sql and "FOR UPDATE" not in sql
    assert session.queries[0]._limit_clause.value == 201


def test_search_is_literal_contains_and_matches_name_hypothesis_and_instrument_identity():
    session = RowsSession([])
    views._candidates(session, filters(q="  %_\\  "), [])
    compiled = session.queries[0].compile(dialect=postgresql.dialect())
    assert all(
        name in str(compiled) for name in ("instruments.name", "instruments.id", "ILIKE", "ESCAPE")
    )
    assert any(value == "/%/_\\" for value in compiled.params.values())


@pytest.mark.parametrize("scope", ["real", "fixture"])
def test_environment_identity_guard_also_runs_for_real_scope(monkeypatch, scope):
    called = []
    monkeypatch.setattr(
        strategy_views,
        "storage_identity",
        lambda session: called.append(session) or ("laicai_test_unit", "a" * 64),
    )
    session = object()
    views._scope(session, scope)
    assert called == [session]


def test_fixture_scope_cannot_use_a_retained_database(monkeypatch):
    monkeypatch.setattr(
        strategy_views, "storage_identity", lambda session: ("laicai_local", "a" * 64)
    )
    with pytest.raises(service.StrategyConflict, match="FIXTURE_TEST_DATABASE_REQUIRED") as error:
        views._scope(object(), "fixture")
    assert error.value.status == 403


def task(row):
    return SimpleNamespace(
        id="20000000-0000-4000-8000-000000000001",
        data_mode="fixture",
        instrument_id=row.config["instrument_ids"][0],
        kind="formal",
        attempt=1,
        request={
            "job_type": observation_views.JOB_TYPE,
            "release_id": row.id,
            "instance_revision": 2,
        },
        created_at=NOW - timedelta(minutes=3),
        updated_at=NOW - timedelta(minutes=1),
        status="succeeded",
        reason_code=None,
        decision_date=NOW.date(),
    )


@pytest.mark.parametrize(
    "field,value",
    [
        ("id", "bad"),
        ("attempt", True),
        ("attempt", -1),
        ("status", "private-secret"),
        ("updated_at", NOW + timedelta(microseconds=1)),
        ("updated_at", NOW - timedelta(minutes=4)),
        ("created_at", NOW.replace(tzinfo=None)),
        ("reason_code", "PRIVATE_DIAGNOSTIC_MUST_NOT_LEAK"),
        ("decision_date", NOW),
    ],
)
def test_exact_current_task_static_fields_and_clock_are_closed(field, value):
    row, reads = fixture()
    current = task(row)
    setattr(current, field, value)
    reads.values[observation_views.metadata_keys(row.id)["run"]] = current.id
    reads.runs[current.id] = current
    with pytest.raises(service.StrategyConflict, match="STRATEGY_STORAGE_INVALID"):
        views._runtime_anchors(row, reads, NOW)


def test_boolean_task_revision_is_not_an_exact_integer_identity():
    row, reads = fixture()
    current = task(row)
    reads.instances[row.id].revision = 1
    current.request["instance_revision"] = True
    reads.values[observation_views.metadata_keys(row.id)["run"]] = current.id
    reads.runs[current.id] = current
    with pytest.raises(service.StrategyConflict, match="STRATEGY_STORAGE_INVALID"):
        views._runtime_anchors(row, reads, NOW)


def test_unrelated_pointer_does_not_expose_or_validate_another_accounts_task():
    row, reads = fixture()
    current = task(row)
    current.request["release_id"] = "other-release"
    current.reason_code = "private-other-task"
    current.updated_at = NOW + timedelta(days=1)
    reads.values[observation_views.metadata_keys(row.id)["run"]] = current.id
    reads.runs[current.id] = current
    views._runtime_anchors(row, reads, NOW)
    runtime = observation_views.runtime_for_release(NoSession(), row, now=NOW, read_set=reads)
    assert runtime["last_run"] is None


def test_unknown_metadata_reason_is_never_returned_as_a_public_diagnostic():
    row, reads = fixture()
    reads.values[observation_views.metadata_keys(row.id)["reason"]] = "private-url-or-message"
    with pytest.raises(service.StrategyConflict, match="STRATEGY_STORAGE_INVALID"):
        views._runtime_anchors(row, reads, NOW)


def test_name_sort_and_published_ties_have_exact_release_identity_tiebreakers(monkeypatch):
    pairs = [fixture(3, name=" alpha "), fixture(2, name="Alpha"), fixture(1, name="Zulu")]
    rows = [pair[0] for pair in pairs]
    reads = pairs[0][1]
    mapping_names = ("instances", "visibility", "versions", "instruments")
    reads = replace(
        reads,
        release_ids=frozenset(row.id for row in rows),
        **{
            name: {key: value for _, item in pairs for key, value in getattr(item, name).items()}
            for name in mapping_names
        },
    )
    # normal stored config is already normalized by the writer
    rows[0].config["name"] = "alpha"
    rows[0].config_hash = digest(rows[0].config)
    install(monkeypatch, rows, reads)
    result = views.overview(NoSession(), filters(scope="fixture", sort="name"))
    assert [item["release"]["id"] for item in result["items"]] == [
        rows[1].id,
        rows[0].id,
        rows[2].id,
    ]
    result = views.overview(NoSession(), filters(scope="fixture"))
    assert [item["release"]["id"] for item in result["items"]] == sorted(row.id for row in rows)


def test_visible_account_query_excludes_hidden_benchmarks_without_reading_financial_state():
    queries = []

    class Session:
        def execute(self, query):
            queries.append(query)
            return SimpleNamespace(all=lambda: [("release-unit", 2)])

    assert views._accounts(Session(), {"release-unit"}, "fixture") == {"release-unit": 2}
    compiled = queries[0].compile(dialect=postgresql.dialect())
    assert "strategy" in compiled.params.values()
    assert "fixture" in compiled.params.values()
    assert "archived IS false" in str(compiled)
    assert not any(
        word in str(compiled)
        for word in ("projection", "balance", "binding", "FOR UPDATE", "benchmark_pairs")
    )


@pytest.mark.parametrize("owner", ["run", "latest"])
@pytest.mark.parametrize("seconds", [0, 1, 59, 60, 120])
def test_real_running_expiry_is_bounded_by_original_calendar_local_midnight(owner, seconds):
    row, reads = fixture(scope="real")
    now = datetime(2026, 10, 11, 16, tzinfo=UTC) - timedelta(seconds=seconds)
    snapshot_id, calendar_id = "a" * 64, "b" * 64
    original = SimpleNamespace(request={"snapshot_id": snapshot_id})
    latest = SimpleNamespace(input_refs={"snapshot_id": snapshot_id})
    reads = replace(
        reads,
        runs={"exact-run": original},
        latest={row.id: latest},
        snapshots={snapshot_id: SimpleNamespace(calendar_id=calendar_id)},
        calendars={calendar_id: SimpleNamespace(timezone="Asia/Shanghai")},
    )
    runtime = {
        "release_id": row.id,
        "data_mode": "real",
        "worker_status": "unknown",
        "registered": False,
        "latest_observation": None,
        "instance": {"actual_state": "running"},
        "last_run": {"id": "exact-run"} if owner == "run" else None,
    }
    expected = now + timedelta(seconds=min(seconds, 60)) if seconds else now + timedelta(seconds=60)
    assert views._expires(runtime, reads, now) == expected


def test_real_running_midnight_uses_exact_admissible_run_before_latest_refs():
    row, reads = fixture(scope="real")
    now = datetime(2026, 10, 11, 15, 59, 55, tzinfo=UTC)
    reads = replace(
        reads,
        runs={"exact-run": SimpleNamespace(request={"snapshot_id": "run-snapshot"})},
        latest={row.id: SimpleNamespace(input_refs={"snapshot_id": "later-wrong-snapshot"})},
        snapshots={"run-snapshot": SimpleNamespace(calendar_id="original-calendar")},
        calendars={"original-calendar": SimpleNamespace(timezone="Asia/Shanghai")},
    )
    runtime = {
        "release_id": row.id,
        "data_mode": "real",
        "worker_status": "unknown",
        "registered": False,
        "latest_observation": None,
        "instance": {"actual_state": "running"},
        "last_run": {"id": "exact-run"},
    }
    assert views._expires(runtime, reads, now) == now + timedelta(seconds=5)


def test_filtered_out_positive_candidate_still_bounds_overview_expiry(monkeypatch):
    row, reads = fixture(desired="running")
    install(monkeypatch, [row], reads)
    keys = observation_views.metadata_keys(row.id)
    reads.values.update(
        {
            "registered_observation_scan.fixture": (NOW - timedelta(seconds=179)).isoformat(),
            keys["scan"]: (NOW - timedelta(seconds=179)).isoformat(),
            keys["revision"]: "2",
            keys["reason"]: "OK",
            keys["run"]: "current-run",
        }
    )
    current = task(row)
    current.id = "20000000-0000-4000-8000-000000000001"
    reads.values[keys["run"]] = current.id
    reads.runs[current.id] = current
    result = views.overview(NoSession(), filters(scope="fixture", actual_state="blocked"))
    assert result["items"] == []
    assert datetime.fromisoformat(result["expires_at"]) == NOW + timedelta(seconds=1)
