"""Complete scan projection and fake read-only HTTP; no DB, Worker or network."""

import json
from contextlib import nullcontext
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError

from laicai.platform import scan_records as records
from laicai.platform import scan_routes as routes
from laicai.platform import scans
from laicai.platform.health import DependencyHealth
from laicai.platform.scan_schemas import COVERAGE, ScanStatus

NOW = datetime(2026, 10, 13, 6, 0, tzinfo=UTC)
PATH = "/api/v1/system/scans"
PRIVATE = "postgresql://private-user:private-password@private-host/private-db"
RUN = "a" * 32


def project(
    data=None,
    *,
    scope="real",
    checked_at=NOW,
    enabled=True,
    distributions=True,
    profiles=True,
    fund_cash=True,
    stock_profiles=True,
    stock_daily=True,
    fixture=True,
):
    return scans.project_scans(
        {} if data is None else data,
        scope=scope,
        checked_at=checked_at,
        market_enabled=enabled,
        distributions_enabled=distributions,
        profiles_enabled=profiles,
        fund_cash_sources_enabled=fund_cash,
        stock_profiles_enabled=stock_profiles,
        stock_daily_enabled=stock_daily,
        fixture_database=fixture,
    )


def values(
    age=0,
    *,
    phase="returned",
    mode="full",
    market=True,
    distributions=True,
    profiles=True,
    fund_cash=True,
    stock_profiles=True,
    stock_daily=True,
    fixture=True,
):
    anchor = NOW - timedelta(seconds=age)
    profile = records.Profile(
        RUN,
        1,
        mode,
        market,
        distributions,
        profiles,
        fund_cash,
        stock_profiles,
        stock_daily,
        fixture,
        anchor,
    )
    data = {records.PROFILE_KEY: records.encode_profile(profile)}
    for key in COVERAGE:
        actual = phase
        if (
            (key == "market_collection" and not market)
            or (key == "fund_distributions" and not distributions)
            or (key == "fund_profiles" and not profiles)
            or (key == "fund_cash_sources" and not fund_cash)
            or (key == "stock_profiles" and not stock_profiles)
            or (key == "stock_daily" and not stock_daily)
        ):
            actual = "disabled"
        elif key in records.FINANCIAL and mode == "research_only":
            actual = "skipped"
        start = anchor if actual in {"running", "returned", "raised", "dispatch_errors"} else None
        finish = anchor if actual in {"returned", "raised", "dispatch_errors"} else None
        data[records.metadata_key(key)] = records.encode_record(
            records.ScanRecord(RUN, 1, actual, start, finish)
        )
    return data


def items(result):
    return {item.key: item for item in result.items}


def applicable(scope):
    return {key for key in COVERAGE if records.COMPONENT_SCOPES[key] in {scope, "shared"}}


@pytest.mark.parametrize("scope", ["real", "fixture"])
@pytest.mark.parametrize(
    "age,state",
    [
        (0, "fresh"),
        (1, "fresh"),
        (179, "fresh"),
        (180, "fresh"),
        (180.000001, "late"),
        (86400, "late"),
    ],
)
def test_exact_freshness_boundary_and_cache_expiry(scope, age, state):
    result = project(values(age), scope=scope)
    assert tuple(item.key for item in result.items) == COVERAGE
    assert len(result.items) == 15 and result.threshold_seconds == 180
    assert all(
        item.state == (state if item.key in applicable(scope) else "not_scheduled")
        for item in result.items
    )
    expected = min(
        NOW + timedelta(seconds=60), NOW - timedelta(seconds=age) + timedelta(seconds=180)
    )
    assert result.expires_at == (expected if state == "fresh" else NOW + timedelta(seconds=60))


def test_scanners_are_independent_and_earliest_current_deadline_wins():
    data = values(170)
    data[records.metadata_key("market_collection")] = records.encode_record(
        records.ScanRecord(
            RUN, 1, "returned", NOW - timedelta(seconds=30), NOW - timedelta(seconds=30)
        )
    )
    result = project(data)
    assert result.expires_at == NOW + timedelta(seconds=10)
    data[records.metadata_key("market_collection")] = records.encode_record(
        records.ScanRecord(RUN, 1, "returned", NOW - timedelta(days=1), NOW - timedelta(days=1))
    )
    assert items(project(data))["market_collection"].state == "invalid"
    data.pop(records.metadata_key("registered_observation"))
    assert items(project(data))["registered_observation"].state == "missing"
    assert items(project(data))["prediction"].state == "fresh"


@pytest.mark.parametrize(
    "value",
    [
        "",
        " ",
        None,
        True,
        12,
        {},
        [],
        "private-password",
        "x" * 10000,
        "2026-10-13",
        "2026-10-13T06:00:00",
        "2026-10-13 06:00:00Z",
        "20261013T060000Z",
        "2026-02-30T06:00:00Z",
        "2026-10-13T24:00:00Z",
        "2026-10-13T06:00:60Z",
        "2026-10-13T06:00:00+24:00",
        "2026-10-13T06:00:00.0000001Z",
        "2026-10-13T06:00:00Z ",
        "2026-10-13T06:00:00.000001Z",
        "0001-01-01T00:00:00+01:00",
    ],
)
def test_present_bad_legacy_naive_future_or_unbounded_value_is_invalid_not_missing(value):
    data = {
        records.PROFILE_KEY: values()[records.PROFILE_KEY],
        records.metadata_key("market_collection"): value,
    }
    result = project(data)
    item = items(result)["market_collection"]
    assert (item.state, item.reason_code, item.last_scan, item.outcome) == (
        "invalid",
        "SCAN_RECORD_INVALID",
        None,
        None,
    )
    assert items(result)["registered_observation"].state == "missing"
    assert "private-password" not in result.model_dump_json()


@pytest.mark.parametrize(
    "stamp",
    [
        "2026-10-13T06:00:00Z",
        "2026-10-13T06:00:00+00:00",
        "2026-10-13T14:00:00+08:00",
        "2026-10-13T01:00:00-05:00",
    ],
)
def test_old_iso_timestamps_cannot_impersonate_versioned_generation_records(stamp):
    data = values()
    data[records.metadata_key("market_collection")] = stamp
    assert items(project(data))["market_collection"].state == "invalid"


@pytest.mark.parametrize("phase", ["pending", "running", "returned", "dispatch_errors", "raised"])
@pytest.mark.parametrize("age", [0, 179, 180, 180.000001, 86400])
def test_unfinished_and_failed_calls_keep_actual_shapes_and_expiry(phase, age):
    # Structured partial errors exist for research, unlike collectors/predictions.
    result = project(values(age, phase=phase))
    item = items(result)["market_research"]
    recent = age <= 180
    expected = (
        "failed"
        if phase == "raised"
        else ("fresh" if phase in {"returned", "dispatch_errors"} else phase)
        if recent
        else "late"
    )
    assert item.state == expected
    assert item.outcome == (phase if phase in {"returned", "dispatch_errors", "raised"} else None)
    assert (item.started_at is None) == (phase == "pending")
    assert (item.last_scan is not None) == (phase in {"returned", "dispatch_errors", "raised"})
    assert result.expires_at == (
        min(NOW + timedelta(seconds=60), NOW - timedelta(seconds=age) + timedelta(seconds=180))
        if recent and phase != "raised"
        else NOW + timedelta(seconds=60)
    )


@pytest.mark.parametrize(
    "key", ["market_collection", "fund_distributions", "fund_profiles", "stock_profiles"]
)
def test_disabled_collector_requires_matching_worker_and_api_policy(key):
    market, distributions, profiles, stock_profiles = (
        key != "market_collection",
        key != "fund_distributions",
        key != "fund_profiles",
        key != "stock_profiles",
    )
    result = project(
        values(
            market=market,
            distributions=distributions,
            profiles=profiles,
            stock_profiles=stock_profiles,
        ),
        enabled=market,
        distributions=distributions,
        profiles=profiles,
        stock_profiles=stock_profiles,
    )
    assert items(result)[key].state == "disabled"
    assert items(result)[key].reason_code == "COMPONENT_DISABLED"
    assert items(result)[key].started_at is None and items(result)[key].last_scan is None
    assert items(result)["registered_observation"].state == "fresh"


@pytest.mark.parametrize("worker_enabled", [False, True])
@pytest.mark.parametrize("api_enabled", [False, True])
def test_fund_cash_source_has_independent_real_v5_policy(worker_enabled, api_enabled):
    result = project(values(fund_cash=worker_enabled), fund_cash=api_enabled)
    item = items(result)["fund_cash_sources"]
    assert item.execution_scope == "real"
    assert item.state == (
        "invalid" if worker_enabled != api_enabled else "fresh" if worker_enabled else "disabled"
    )
    other = project(values(fund_cash=worker_enabled), scope="fixture", fund_cash=api_enabled)
    assert items(other)["fund_cash_sources"].state == "not_scheduled"


@pytest.mark.parametrize(
    "key", ["market_collection", "fund_distributions", "fund_profiles", "stock_profiles"]
)
@pytest.mark.parametrize("worker_enabled", [False, True])
def test_api_policy_difference_is_visible_not_silently_disabled(key, worker_enabled):
    worker_flags = dict(market=True, distributions=True, profiles=True, stock_profiles=True)
    api_flags = dict(enabled=True, distributions=True, profiles=True, stock_profiles=True)
    worker_name = {
        "market_collection": "market",
        "fund_distributions": "distributions",
        "fund_profiles": "profiles",
        "stock_profiles": "stock_profiles",
    }[key]
    api_name = "enabled" if key == "market_collection" else worker_name
    worker_flags[worker_name] = worker_enabled
    api_flags[api_name] = not worker_enabled
    result = project(values(**worker_flags), **api_flags)
    assert result.configuration_match == "mismatch"
    assert items(result)[key].reason_code == "SCAN_CONFIGURATION_MISMATCH"
    assert items(result)[key].last_scan is None
    assert items(result)["registered_observation"].state == "fresh"


def test_fixture_never_reads_or_recovers_from_other_scope_values():
    data = values()
    for key in COVERAGE:
        if records.COMPONENT_SCOPES[key] == "real":
            data[records.metadata_key(key)] = PRIVATE
    result = project(data, scope="fixture", enabled=False, distributions=False)
    assert result.configuration_match == "matched"
    assert all(
        item.state == ("fresh" if item.key in applicable("fixture") else "not_scheduled")
        for item in result.items
    )
    assert PRIVATE not in result.model_dump_json()


@pytest.mark.parametrize("scope", ["real", "fixture"])
def test_research_only_policy_cannot_inherit_old_full_financial_green(scope):
    data = values()
    profile = records.decode_profile(data[records.PROFILE_KEY])
    data[records.PROFILE_KEY] = records.encode_profile(replace(profile, mode="research_only"))
    result = project(data, scope=scope)
    assert result.worker_mode == "research_only"
    for item in result.items:
        if item.key in {
            "corporate_action",
            "account_valuation",
            "account_comparison",
            "decision_window",
            "order_confirmation",
        }:
            assert (
                item.state,
                item.reason_code,
                item.started_at,
                item.last_scan,
                item.outcome,
            ) == ("not_scheduled", "RESEARCH_ONLY_NOT_SCHEDULED", None, None, None)
        elif item.execution_scope == "shared":
            assert item.state == "fresh" and item.outcome == "returned"


@pytest.mark.parametrize("scope", ["real", "fixture"])
@pytest.mark.parametrize(
    "key",
    [
        "corporate_action",
        "account_valuation",
        "account_comparison",
        "decision_window",
        "order_confirmation",
    ],
)
def test_old_fixture_namespace_is_not_current_shared_call_evidence(scope, key):
    data = values()
    current = records.metadata_key(key)
    record = data.pop(current)
    data[f"worker_scan.v5.fixture.{key}"] = record
    result = items(project(data, scope=scope))[key]
    assert result.execution_scope == "shared"
    assert result.state == "missing" and result.reason_code == "SCAN_NOT_RECORDED"
    assert result.started_at is result.last_scan is result.outcome is None


@pytest.mark.parametrize("key", sorted(records.FINANCIAL))
def test_current_scan_dto_rejects_a_frozen_legacy_scope_even_when_history_accepts_it(key):
    body = project(values()).model_dump()
    item = next(item for item in body["items"] if item["key"] == key)
    item["execution_scope"] = "fixture"
    with pytest.raises(ValidationError):
        ScanStatus.model_validate(body)


@pytest.mark.parametrize("key", COVERAGE)
def test_partial_dispatch_errors_require_one_of_five_actual_structured_producers(key):
    scope = "fixture" if records.COMPONENT_SCOPES[key] == "fixture" else "real"
    data = values()
    data[records.metadata_key(key)] = records.encode_record(
        records.ScanRecord(RUN, 1, "dispatch_errors", NOW, NOW)
    )
    item = items(project(data, scope=scope))[key]
    if key in records.DISPATCH_ERROR_COMPONENTS:
        assert item.state == "fresh" and item.outcome == "dispatch_errors"
    else:
        assert item.state == "invalid" and item.outcome is None


@pytest.mark.parametrize("state", ["pending", "running", "returned"])
def test_cache_cutoff_preserves_exact_microsecond_deadline(state):
    result = project(values(179.999999, phase=state))
    assert result.expires_at - NOW == timedelta(microseconds=1)
    assert project(values(180.000001, phase=state)).expires_at == NOW + timedelta(seconds=60)


@pytest.mark.parametrize(
    "change",
    [
        lambda row: replace(row, run_id="b" * 32),
        lambda row: replace(row, cycle=2),
        lambda row: replace(
            row,
            started_at=NOW + timedelta(microseconds=1),
            finished_at=NOW + timedelta(microseconds=1),
        ),
        lambda row: replace(row, started_at=NOW - timedelta(microseconds=1)),
    ],
)
def test_old_generation_wrong_cycle_future_or_precycle_clock_is_invalid(change):
    data = values()
    key = records.metadata_key("market_collection")
    data[key] = records.encode_record(change(records.decode_record(data[key])))
    assert items(project(data))["market_collection"].state == "invalid"


@pytest.mark.parametrize("bad", [PRIVATE, "", None, "[]", "[1]", "x" * 129])
def test_invalid_profile_cannot_claim_worker_mode_or_healthy_scans(bad):
    result = project({**values(), records.PROFILE_KEY: bad})
    assert result.worker_mode is None and result.cycle_started_at is None
    assert result.configuration_match == "unrecorded"
    assert all(
        item.state == ("invalid" if item.key in applicable("real") else "not_scheduled")
        for item in result.items
    )
    assert PRIVATE not in result.model_dump_json()


@pytest.mark.parametrize(
    "change",
    [
        lambda p: replace(p, started_at=NOW + timedelta(microseconds=1)),
        lambda p: replace(p, fixture_database=False),
    ],
)
def test_profile_future_cycle_or_actual_database_class_mismatch_is_invalid(change):
    data = values()
    data[records.PROFILE_KEY] = records.encode_profile(
        change(records.decode_profile(data[records.PROFILE_KEY]))
    )
    assert project(data).worker_mode is None


def test_absent_profile_and_old_two_keys_do_not_invent_policy_or_task_claims():
    body = project(
        {
            "market_worker_last_scan": NOW.isoformat(),
            "registered_observation_last_scan": NOW.isoformat(),
        },
        enabled=False,
        distributions=False,
    ).model_dump(mode="json")
    assert set(body) == {
        "scope",
        "checked_at",
        "expires_at",
        "threshold_seconds",
        "coverage",
        "items",
        "worker_mode",
        "configuration_match",
        "cycle_started_at",
    }
    assert body["coverage"] == list(COVERAGE)
    assert all(
        set(item)
        == {"key", "state", "last_scan", "reason_code", "execution_scope", "started_at", "outcome"}
        for item in body["items"]
    )
    assert all(
        item["state"] == ("missing" if item["key"] in applicable("real") else "not_scheduled")
        for item in body["items"]
    )
    assert not any(
        name in str(body)
        for name in (
            "worker_online",
            "recovered",
            "strategy_enabled",
            "task_success",
            "generation",
            RUN,
        )
    )


@pytest.mark.parametrize("legacy_version", [1, 2, 3, 4])
def test_old_eleven_v1_or_twelve_v2_metadata_is_not_read_as_current_cycle_or_coverage(
    legacy_version,
):
    old = values()
    legacy = {
        key.replace("worker_scan.v5.", f"worker_scan.v{legacy_version}."): value
        for key, value in old.items()
    }
    result = project(legacy)
    assert result.worker_mode is None and result.configuration_match == "unrecorded"
    assert len(result.items) == 15
    assert all(
        item.state == "missing" for item in result.items if item.execution_scope != "fixture"
    )


@pytest.mark.parametrize("version", [2, 3, 4])
def test_old_arrays_under_v5_keys_are_invalid_not_relabelled_as_current(version):
    data = values()
    for key, encoded in data.items():
        parsed = json.loads(encoded)
        parsed[0] = version
        data[key] = json.dumps(parsed, separators=(",", ":"))
    result = project(data)
    assert result.worker_mode is None and result.configuration_match == "unrecorded"
    assert len(result.items) == 15
    assert all(
        item.state == "invalid" for item in result.items if item.execution_scope != "fixture"
    )


@pytest.mark.parametrize(
    "omitted", ["fund_cash_sources_enabled", "stock_profiles_enabled", "stock_daily_enabled"]
)
def test_stock_policy_is_required_on_both_projection_and_loader(omitted):
    policy = dict(
        scope="real",
        checked_at=NOW,
        market_enabled=False,
        distributions_enabled=False,
        profiles_enabled=False,
        fund_cash_sources_enabled=True,
        stock_profiles_enabled=False,
        stock_daily_enabled=False,
    )
    policy.pop(omitted)
    with pytest.raises(TypeError, match=omitted):
        scans.project_scans({}, fixture_database=True, **policy)
    with pytest.raises(TypeError, match=omitted):
        scans.load_scans(object(), **policy)


@pytest.mark.parametrize("omission", ["items", "coverage", "both"])
@pytest.mark.parametrize("component", ["fund_profiles", "stock_profiles", "stock_daily"])
def test_incomplete_or_misordered_coverage_is_rejected_not_filled(omission, component):
    body = deepcopy(project(values()).model_dump())
    if omission in {"items", "both"}:
        body["items"] = [item for item in body["items"] if item["key"] != component]
    if omission in {"coverage", "both"}:
        body["coverage"] = tuple(key for key in body["coverage"] if key != component)
    with pytest.raises(ValidationError):
        ScanStatus.model_validate(body)


@pytest.mark.parametrize(
    "change",
    [
        lambda v: v.update(extra=PRIVATE),
        lambda v: v.update(threshold_seconds=True),
        lambda v: v.update(threshold_seconds=180.0),
        lambda v: v.update(expires_at=NOW + timedelta(seconds=61)),
        lambda v: v.update(expires_at=NOW - timedelta(seconds=1)),
        lambda v: v["items"].reverse(),
        lambda v: v["coverage"].reverse(),
        lambda v: v["items"][0].update(reason_code="RECENT_SCAN"),
        lambda v: v["items"][0].update(last_scan=NOW),
        lambda v: v["items"][0].update(extra=PRIVATE),
        lambda v: v["items"][0].update(state="recovered"),
        lambda v: v["items"][1].update(state="disabled", reason_code="COMPONENT_DISABLED"),
        lambda v: v.update(scope="fixture"),
        lambda v: v.update(worker_mode="full"),
        lambda v: v.update(configuration_match="matched"),
        lambda v: v.update(cycle_started_at=NOW),
        lambda v: v["items"][2].update(execution_scope="real"),
        lambda v: v["items"][0].update(outcome="returned"),
    ],
)
def test_public_contract_rejects_incoherent_extra_or_invented_fields(change):
    body = deepcopy(project().model_dump())
    body["coverage"] = list(body["coverage"])
    change(body)
    with pytest.raises(ValidationError):
        ScanStatus.model_validate(body)


@pytest.mark.parametrize(
    "options",
    [
        {"checked_at": NOW.replace(tzinfo=None)},
        {"checked_at": NOW.astimezone(timezone(timedelta(hours=8)))},
        {"scope": "other"},
        {"market_enabled": "true"},
        {"distributions_enabled": 1},
        {"profiles_enabled": 1},
        {"stock_profiles_enabled": 1},
        {"fixture_database": 1},
    ],
)
def test_projection_requires_strict_utc_clock_scope_and_boolean_policy(options):
    args = dict(
        scope="real",
        checked_at=NOW,
        market_enabled=True,
        distributions_enabled=True,
        profiles_enabled=True,
        fund_cash_sources_enabled=True,
        stock_profiles_enabled=True,
        stock_daily_enabled=True,
        fixture_database=True,
    )
    args.update(options)
    with pytest.raises(scans.ScanInvalid):
        scans.project_scans({}, **args)


class Result(list):
    def all(self):
        return list(self)

    def scalar(self):
        return self[0][0] if self else None

    scalar_one = scalar


def session_for(*, scope="real", database="laicai_test_scans", connected=None, rows=None):
    engine = SimpleNamespace(url=make_url(f"postgresql:///{database}"))
    engine.engine = engine
    wanted = {records.PROFILE_KEY, *(records.metadata_key(key) for key in applicable(scope))}
    return SimpleNamespace(
        no_autoflush=nullcontext(),
        get_bind=Mock(return_value=engine),
        scalar=Mock(return_value=database if connected is None else connected),
        execute=Mock(
            return_value=Result(
                [(key, value) for key, value in values().items() if key in wanted]
                if rows is None
                else rows
            )
        ),
    )


@pytest.mark.parametrize("scope", ["real", "fixture"])
def test_loader_selects_only_profile_and_requested_or_shared_keys_without_flushing(scope):
    session = session_for(scope=scope)
    result = scans.load_scans(
        session,
        scope=scope,
        checked_at=NOW,
        market_enabled=True,
        distributions_enabled=True,
        profiles_enabled=True,
        fund_cash_sources_enabled=True,
        stock_profiles_enabled=True,
        stock_daily_enabled=True,
    )
    statement = session.execute.call_args.args[0]
    assert str(statement).startswith("SELECT platform_metadata.key, platform_metadata.value")
    assert statement.compile().params == {
        "key_1": sorted(
            {records.PROFILE_KEY, *(records.metadata_key(key) for key in applicable(scope))}
        )
    }
    assert all(
        item.state == ("fresh" if item.key in applicable(scope) else "not_scheduled")
        for item in result.items
    )
    assert session.scalar.call_count == (2 if scope == "fixture" else 1)


@pytest.mark.parametrize(
    "rows",
    [
        [("private-key", PRIVATE)],
        [(records.PROFILE_KEY, ""), (records.PROFILE_KEY, "")],
        [("worker_scan.v5.fixture.decision_window", PRIVATE)],
    ],
)
def test_loader_rejects_unexpected_duplicate_or_cross_scope_rows(rows):
    with pytest.raises(scans.ScanInvalid):
        scans.load_scans(
            session_for(rows=rows),
            scope="real",
            checked_at=NOW,
            market_enabled=True,
            distributions_enabled=True,
            profiles_enabled=True,
            fund_cash_sources_enabled=True,
            stock_profiles_enabled=True,
            stock_daily_enabled=False,
        )


@pytest.mark.parametrize(
    "database,connected",
    [
        ("laicai_preview", None),
        ("laicai_contest_preview", None),
        ("laicai_test_scans", "laicai_preview"),
    ],
)
def test_fixture_gate_rejects_non_test_or_actual_database_mismatch_before_metadata(
    database, connected
):
    session = session_for(database=database, connected=connected)
    with pytest.raises(scans.ScanScopeRejected):
        scans.load_scans(
            session,
            scope="fixture",
            checked_at=NOW,
            market_enabled=True,
            distributions_enabled=True,
            profiles_enabled=True,
            fund_cash_sources_enabled=True,
            stock_profiles_enabled=True,
            stock_daily_enabled=False,
        )
    session.execute.assert_not_called()


def test_real_loader_rejects_actual_database_mismatch_before_metadata():
    session = session_for(connected="laicai_preview")
    with pytest.raises(scans.ScanInvalid):
        scans.load_scans(
            session,
            scope="real",
            checked_at=NOW,
            market_enabled=True,
            distributions_enabled=True,
            profiles_enabled=True,
            fund_cash_sources_enabled=True,
            stock_profiles_enabled=True,
            stock_daily_enabled=False,
        )
    session.execute.assert_not_called()


@pytest.fixture
def api(monkeypatch):
    events, data = [], values()
    state = SimpleNamespace(database="laicai_test_scans")

    class Connection:
        def __enter__(self):
            events.append("connect")
            return self

        def __exit__(self, *_):
            events.append("close")

        def execution_options(self, **options):
            events.append(options)
            return self

        def begin(self):
            events.append("begin")
            return nullcontext()

        def execute(self, statement, *_args, **_kwargs):
            query = str(statement)
            events.append(query)
            if query.startswith("SELECT platform_metadata"):
                wanted = statement.compile().params["key_1"]
                return Result([(key, value) for key, value in data.items() if key in wanted])
            if query == "SELECT current_database()":
                return Result([(state.database,)])
            assert query in ("SET TRANSACTION READ ONLY", "SELECT 1")
            return Result()

    connection = Connection()
    engine = SimpleNamespace(
        connect=Mock(return_value=connection), url=make_url("postgresql:///laicai_test_scans")
    )
    connection.engine = engine
    session = SimpleNamespace(
        no_autoflush=nullcontext(),
        execute=connection.execute,
        scalar=lambda statement: connection.execute(statement).scalar(),
        get_bind=lambda: connection,
        flush=Mock(side_effect=AssertionError("No flush")),
        commit=Mock(side_effect=AssertionError("No commit")),
    )
    factory = Mock(return_value=nullcontext(session))
    health = Mock(return_value=DependencyHealth(status="ready"))

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            assert tz is UTC and "SELECT 1" in events
            events.append("clock-after-snapshot")
            return NOW

    monkeypatch.setattr(routes, "Session", factory)
    monkeypatch.setattr(routes, "database_health", health)
    monkeypatch.setattr(routes, "datetime", Clock)
    app = FastAPI()
    app.state.engine = engine
    app.state.settings = SimpleNamespace(
        market_collection_enabled=True,
        fund_distributions_enabled=True,
        fund_profiles_enabled=True,
        fund_cash_sources_enabled=True,
        stock_profiles_enabled=True,
        stock_daily_display_enabled=True,
    )
    app.include_router(routes.router, prefix="/api/v1")
    with TestClient(app) as client:
        yield SimpleNamespace(
            client=client,
            app=app,
            events=events,
            engine=engine,
            factory=factory,
            session=session,
            health=health,
            data=data,
            state=state,
        )


def assert_failure(response, status, code):
    assert response.status_code == status
    assert response.json() == {
        "detail": {"code": code, "message": response.json()["detail"]["message"]}
    }
    assert response.headers["cache-control"] == "no-store"
    assert PRIVATE not in response.text and "private-password" not in response.text
    assert "items" not in response.json()


@pytest.mark.parametrize("scope", ["real", "fixture"])
def test_route_reads_complete_scoped_snapshot_and_clock_in_correct_order(api, scope):
    response = api.client.get(PATH, params={} if scope == "real" else {"scope": scope})
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["scope"] == scope and body["checked_at"] == "2026-10-13T06:00:00Z"
    assert body["expires_at"] == "2026-10-13T06:01:00Z"
    assert body["coverage"] == list(COVERAGE)
    assert body["worker_mode"] == "full" and body["configuration_match"] == "matched"
    assert all(
        item["state"] == ("fresh" if item["key"] in applicable(scope) else "not_scheduled")
        for item in body["items"]
    )
    assert {"isolation_level": "REPEATABLE READ"} in api.events
    assert (
        api.events.index("SET TRANSACTION READ ONLY")
        < api.events.index("SELECT 1")
        < api.events.index("clock-after-snapshot")
    )
    api.factory.assert_called_once_with(api.factory.call_args.args[0], autoflush=False)
    api.session.flush.assert_not_called()
    api.session.commit.assert_not_called()
    assert all(
        not isinstance(event, str)
        or event in ("connect", "close", "begin", "clock-after-snapshot")
        or event.startswith(("SELECT", "SET TRANSACTION READ ONLY"))
        for event in api.events
    )


def test_fixture_http_checks_readiness_but_does_not_read_real_component_records(api):
    for key in COVERAGE:
        if records.COMPONENT_SCOPES[key] == "real":
            api.data[records.metadata_key(key)] = PRIVATE
    response = api.client.get(PATH, params={"scope": "fixture"})
    assert response.status_code == 200
    assert len([item for item in response.json()["items"] if item["state"] == "fresh"]) == 8
    assert PRIVATE not in response.text
    api.health.assert_called_once_with(api.engine)


def test_route_uses_server_flags_to_show_mismatch_without_hiding_registered_scan(api):
    api.app.state.settings.market_collection_enabled = False
    body = api.client.get(PATH).json()
    assert body["configuration_match"] == "mismatch"
    assert body["items"][0]["reason_code"] == "SCAN_CONFIGURATION_MISMATCH"
    assert body["items"][1]["state"] == "fresh"


@pytest.mark.parametrize(
    "flag,key,unrelated",
    [
        ("fund_profiles_enabled", "fund_profiles", "stock_profiles"),
        ("stock_profiles_enabled", "stock_profiles", "fund_profiles"),
    ],
)
def test_profile_route_flag_is_required_and_not_inferred_from_other_configuration(
    api, flag, key, unrelated
):
    setattr(api.app.state.settings, flag, False)
    body = api.client.get(PATH).json()
    by_key = {item["key"]: item for item in body["items"]}
    assert body["configuration_match"] == "mismatch"
    assert by_key[key]["reason_code"] == "SCAN_CONFIGURATION_MISMATCH"
    assert by_key[unrelated]["state"] == "fresh"
    assert by_key["fund_distributions"]["state"] == "fresh"
    delattr(api.app.state.settings, flag)
    assert_failure(api.client.get(PATH), 503, "SCANS_STORAGE_UNAVAILABLE")


def test_fixture_http_actual_database_gate_is_static_403_before_record_read(api):
    api.state.database = "laicai_preview"
    assert_failure(
        api.client.get(PATH, params={"scope": "fixture"}), 403, "SCANS_FIXTURE_ISOLATION_REQUIRED"
    )
    assert not any("platform_metadata" in str(event) for event in api.events)


@pytest.mark.parametrize(
    "query,status",
    [
        ("scope=real&scope=real", 400),
        ("scope=real&scope=fixture", 400),
        ("unknown=private-password", 400),
        ("cursor=private-password", 400),
        ("scope=fixture&scope=private-password", 400),
        ("scope=", 422),
        ("scope=REAL", 422),
        ("scope=private-password", 422),
    ],
)
def test_invalid_queries_fail_static_no_store_without_any_database_read(api, query, status):
    assert_failure(api.client.get(PATH + "?" + query), status, "SCANS_QUERY_INVALID")
    api.health.assert_not_called()
    api.engine.connect.assert_not_called()


@pytest.mark.parametrize("state", ["not_configured", "unreachable", "schema_pending"])
def test_no_database_unreachable_or_old_schema_is_unavailable_not_missing_online(api, state):
    api.health.return_value = DependencyHealth(status=state)
    assert_failure(api.client.get(PATH), 503, "SCANS_STORAGE_UNAVAILABLE")
    api.engine.connect.assert_not_called()


@pytest.mark.parametrize("phase", ["health", "connect", "session"])
def test_driver_and_external_errors_are_static_and_not_an_all_clear(api, phase):
    broken = OperationalError(PRIVATE, {"password": PRIVATE}, Exception(PRIVATE))
    if phase == "health":
        api.health.side_effect = broken
    elif phase == "connect":
        api.engine.connect.side_effect = broken
    else:
        api.factory.side_effect = broken
    assert_failure(api.client.get(PATH), 503, "SCANS_STORAGE_UNAVAILABLE")


@pytest.mark.parametrize("method", ["post", "put", "patch", "delete"])
def test_scans_has_no_mutation_endpoint(api, method):
    assert getattr(api.client, method)(PATH).status_code == 405
    api.health.assert_not_called()
    api.engine.connect.assert_not_called()
