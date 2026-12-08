"""Pure bounded registration counts and strictly reproduced current MA evidence."""

from copy import deepcopy
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from analysis_markers_test_support import add_release, fixture_case
from market_summaries_test_support import no_external_resources as no_external_resources
from sqlalchemy.dialects import postgresql

from laicai.market import analysis_markers as views
from laicai.market.catalog import candidate_instrument, stock_candidate_instrument
from laicai.research.pipeline import digest
from laicai.research.strategies.models import StrategyRelease


def read(case):
    return views.load_markers(case.session, checked_at=case.now)


def test_counts_are_versions_not_drafts_online_accounts_or_the_fixed_ma(monkeypatch):
    case = fixture_case(monkeypatch)
    first = add_release(case, 1, desired="disabled")
    add_release(case, 2, draft=first.draft_id, version=2, desired="paused")
    add_release(case, 3, desired="stopped")
    add_release(case, 4, desired="running")
    add_release(case, 5, archived=True)
    add_release(case, 6, asset=1)
    before = deepcopy(
        (case.releases, case.visibility, case.instances, case.versions, vars(case.observation))
    )
    value = read(case)
    assert set(value) == {"contract", "scope", "checked_at", "expires_at", "capacity", "items"}
    assert value["scope"] == "fixture" and value["capacity"] == 200
    assert [item["registered_release_count"] for item in value["items"]] == [4, 1]
    assert value["items"][0]["fixed_ma"]["observation"]["status"] == "bullish"
    assert value["items"][1]["fixed_ma"] == {
        "state": "not_applicable",
        "observation": None,
        "quality": None,
    }
    assert (
        case.releases,
        case.visibility,
        case.instances,
        case.versions,
        vars(case.observation),
    ) == before
    sql = "\n".join(str(query) for query in case.queries)
    assert not any(
        name in sql
        for name in (
            "simulation_",
            "account_valuations",
            "account_comparisons",
            "platform_metadata",
            "research_runs",
            "strategy_observations",
            "FOR UPDATE",
            "FOR SHARE",
        )
    )
    assert (
        sum(
            query[0] == "scalars" and "FROM strategy_instances" in query[1]
            for query in case.queries
        )
        == 1
    )


@pytest.mark.parametrize("count", [0, 20, 200, 201])
def test_all_candidates_including_archived_are_capped_before_filtering(monkeypatch, count):
    case = fixture_case(monkeypatch)
    case.observation = None
    for index in range(count):
        add_release(case, index + 1, archived=True)
    if count > 200:
        with pytest.raises(views.AnalysisMarkersRejected) as error:
            read(case)
        assert (error.value.status, error.value.code) == (
            422,
            "MARKET_ANALYSIS_MARKERS_CAPACITY_EXCEEDED",
        )
    else:
        assert read(case)["items"][0]["registered_release_count"] == 0


def test_selector_is_201_bounded_and_does_not_pre_filter_broken_archived_or_multi_identity(
    monkeypatch,
):
    case = fixture_case(monkeypatch)
    queries = []

    class Session:
        def scalars(self, query):
            queries.append(query)
            return []

    assert views._candidates(Session(), tuple(row.id for row in case.identities)) == []
    query = queries[0]
    sql = str(query.compile(dialect=postgresql.dialect()))
    assert query._limit_clause.value == 201
    assert "@>" in sql and "IS NULL" in sql and " IN " in sql
    assert "JOIN" not in sql and "archived" not in sql and "desired_state" not in sql
    assert query.column_descriptions[0]["entity"] is StrategyRelease


@pytest.mark.parametrize(
    "change",
    [
        "visibility",
        "instance",
        "version",
        "future_archive",
        "archive_bool",
        "instance_bool",
        "raw_hash",
        "canonical_hash",
        "code_version",
        "parameter_bool",
        "multi_binding",
        "other_scope",
        "duplicate",
    ],
)
def test_bad_registration_is_not_silently_lost_or_counted_as_zero(monkeypatch, change):
    case = fixture_case(monkeypatch)
    row = add_release(case, archived=True)
    if change == "visibility":
        case.visibility.clear()
    elif change == "instance":
        case.instances.clear()
    elif change == "version":
        case.versions.clear()
    elif change == "future_archive":
        case.visibility[row.id].updated_at = case.now + timedelta(seconds=1)
    elif change == "archive_bool":
        case.visibility[row.id].archived = 1
    elif change == "instance_bool":
        case.instances[row.id].revision = True
    elif change == "raw_hash":
        row.config_hash = "e" * 64
    elif change == "canonical_hash":
        row.config["name"] = "  " + row.config["name"]
        row.config_hash = digest(row.config)
    elif change == "code_version":
        case.versions[row.strategy_version_id].code_hash = "e" * 64
    elif change == "parameter_bool":
        case.versions[row.strategy_version_id].parameters["fast_period"] = True
    elif change == "multi_binding":
        row.config["instrument_ids"].append(case.identities[1].id)
        row.config_hash = digest(row.config)
    elif change == "other_scope":
        row.config["instrument_ids"] = ["XSHG:510300"]
        row.config_hash = digest(row.config)
    elif change == "duplicate":
        case.releases.append(row)
    with pytest.raises(views.AnalysisMarkersRejected, match="MARKET_ANALYSIS_MARKERS_UNAVAILABLE"):
        read(case)


def test_frozen_registered_code_does_not_become_zero_when_loaded_code_changes(monkeypatch):
    case = fixture_case(monkeypatch)
    row = add_release(case)
    row.code_hash = case.versions[row.strategy_version_id].code_hash = "e" * 64
    assert read(case)["items"][0]["registered_release_count"] == 1


@pytest.mark.parametrize("kind", ["backfill", "revision"])
def test_current_insufficient_result_keeps_its_own_kind_date_and_never_uses_old_success(
    monkeypatch, kind
):
    case = fixture_case(monkeypatch, count=2)
    case.observation.kind = kind
    case.observation.id = digest(
        {"input_hash": case.snapshot.input_hash, "instrument": case.identities[0].id, "kind": kind}
    )
    value = read(case)
    marker = value["items"][0]["fixed_ma"]
    assert marker["state"] == "recorded"
    assert marker["observation"]["status"] == "unavailable"
    assert marker["observation"]["reason_code"] == "INSUFFICIENT_SAMPLES"
    assert marker["observation"]["kind"] == kind
    assert marker["observation"]["decision_date"] == "2026-08-02"
    assert set(marker["observation"]) == {
        "id",
        "kind",
        "status",
        "reason_code",
        "decision_date",
        "observed_at",
        "snapshot_id",
        "input_hash",
        "strategy_version_id",
    }


@pytest.mark.parametrize(
    "field,value",
    [
        ("status", "neutral"),
        ("reason_code", "PRIVATE_UNKNOWN"),
        ("ma5", Decimal("129")),
        ("ma20", Decimal("120")),
        ("ma5", 128),
        ("ma5", 128.0),
        ("ma5", True),
        ("ma20", Decimal("NaN")),
        ("ma20", Decimal("Infinity")),
        ("run_id", ""),
        ("run_id", "x" * 65),
        ("run_id", 1),
        ("attempt", True),
        ("attempt", 0),
        ("sequence", True),
    ],
)
def test_current_original_ma_outputs_are_strictly_reproduced_not_trusted_by_id(
    monkeypatch, field, value
):
    case = fixture_case(monkeypatch)
    setattr(case.observation, field, value)
    with pytest.raises(views.AnalysisMarkersRejected):
        read(case)


@pytest.mark.parametrize("kind", ["formal", "initialization"])
def test_unavailable_cannot_masquerade_as_normal_effective_publication(monkeypatch, kind):
    case = fixture_case(monkeypatch, count=2)
    case.observation.kind = kind
    case.observation.id = digest(
        {"input_hash": case.snapshot.input_hash, "instrument": case.identities[0].id, "kind": kind}
    )
    with pytest.raises(views.AnalysisMarkersRejected):
        read(case)


@pytest.mark.parametrize(
    "change",
    [
        "no_observation",
        "disabled_research",
        "disabled_daily",
        "unconnected_research",
        "future",
        "orphan",
        "missing_calendar",
        "bad_bar",
    ],
)
def test_permission_absence_and_bad_latest_have_distinct_closed_results(monkeypatch, change):
    case = fixture_case(monkeypatch)
    if change == "no_observation":
        case.observation = None
    elif change in {"disabled_research", "disabled_daily", "unconnected_research"}:
        key = "daily_bars" if change == "disabled_daily" else "research"
        item = case.identities[0]
        case.identities[0] = item.model_copy(
            update={
                "capabilities": {
                    **item.capabilities,
                    key: item.capabilities[key].model_copy(
                        update={
                            "status": "not_connected"
                            if change.startswith("unconnected")
                            else "disabled"
                        }
                    ),
                }
            }
        )
    elif change == "future":
        case.observation.observed_at = case.now + timedelta(seconds=1)
    elif change == "orphan":
        case.observation, case.orphan = None, True
    elif change == "missing_calendar":
        case.calendar = None
    elif change == "bad_bar":
        case.members[-1][1].content_hash = "f" * 64
    if change in {"no_observation", "disabled_research", "disabled_daily"}:
        marker = read(case)["items"][0]["fixed_ma"]
        assert marker["state"] == (
            "not_collected" if change == "no_observation" else "not_permitted"
        )
        assert marker["observation"] is marker["quality"] is None
        if change.startswith("disabled"):
            assert not any("FROM observations" in str(query) for query in case.queries)
    else:
        with pytest.raises(views.AnalysisMarkersRejected):
            read(case)


def test_all_real_uncollected_is_legal_but_mixed_or_non_test_fixture_is_not(monkeypatch):
    case = fixture_case(monkeypatch)
    case.observation = None
    case.configured[:] = [candidate_instrument(), stock_candidate_instrument()]
    case.identities[:] = case.configured
    assert read(case)["scope"] == "real"
    case = fixture_case(monkeypatch)
    case.configured[1] = stock_candidate_instrument()
    with pytest.raises(views.AnalysisMarkersRejected):
        read(case)
    case = fixture_case(monkeypatch)
    case.database = "contest_testing_only"
    with pytest.raises(views.AnalysisMarkersRejected):
        read(case)


def test_known_ma_boundary_shortens_global_ttl_and_uses_one_clock(monkeypatch):
    case = fixture_case(monkeypatch, count=2)
    case.now = datetime(2026, 8, 3, 7, 29, 45, tzinfo=UTC)
    calls = []

    def clock():
        assert [query[1] for query in case.queries] == [
            "SELECT current_database()",
            "SELECT version_num FROM alembic_version",
        ]
        calls.append(True)
        return case.now

    monkeypatch.setattr(views, "utc_now", clock)
    value = views.load_markers(case.session)
    assert calls == [True] and value["expires_at"] == "2026-08-03T07:30:00Z"
    assert value["items"][0]["fixed_ma"]["quality"]["status"] == "latest_completed"
