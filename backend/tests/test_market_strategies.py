"""Offline market strategy projections; not live market/worker acceptance."""

from copy import deepcopy
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from test_strategy_observation_views import fact

from laicai.market import strategy_views as views
from laicai.market.models import CalendarSnapshot, Instrument, StrategyVersion
from laicai.research.pipeline import digest
from laicai.research.strategies import observation_views, registry, service
from laicai.research.strategies.models import (
    StrategyInstance,
    StrategyRelease,
    StrategyReleaseVisibility,
)
from laicai.research.strategies.observation_models import StrategyObservation

NOW = datetime(2026, 10, 19, 8, tzinfo=UTC)
INSTRUMENT = "TEST:READ_ONLY"
CHOICE_FIELDS = {
    "release_id",
    "draft_id",
    "name",
    "version",
    "strategy_version_id",
    "algorithm_id",
    "config_hash",
    "code_hash",
    "published_at",
    "archived",
}
BASE = {"contract", "scope", "instrument_id", "include_archived", "as_of"}


class Store:
    def __init__(self):
        self.url = SimpleNamespace(host="localhost", port=15432, database="laicai_test_strategy")
        self.actual, self.oid = self.url.database, 123
        self.objects, self.releases, self.observations, self.queries = {}, [], [], []

    def get_bind(self):
        return SimpleNamespace(engine=SimpleNamespace(url=self.url))

    def get(self, model, identifier, **options):
        assert not options or options == {"populate_existing": True}
        return self.objects.get((model, identifier))

    def _query(self, statement):
        sql = str(statement)
        assert not any(word in sql.upper() for word in ("FOR UPDATE", "FOR SHARE", "PG_ADVISORY"))
        assert sql.startswith("SELECT")
        self.queries.append(sql)
        return sql, statement.compile().params

    def scalar(self, statement):
        sql, _ = self._query(statement)
        if sql == "SELECT current_database()":
            return self.actual
        if sql == "SELECT oid FROM pg_database WHERE datname = current_database()":
            return self.oid
        entity = statement.column_descriptions[0]["entity"]
        if entity is StrategyObservation:
            values = self.scalars(statement)
            return max(values, key=lambda item: (item.decision_date, item.sequence), default=None)
        assert entity is CalendarSnapshot
        return None

    def scalars(self, statement):
        sql, params = self._query(statement)
        entity = statement.column_descriptions[0]["entity"]
        if entity is StrategyRelease:
            values = [
                row
                for row in self.releases
                if row.config.get("instrument_ids") == params["param_1"]
            ]
            if "archived IS false" in sql:
                values = [
                    row
                    for row in values
                    if not self.get(StrategyReleaseVisibility, row.id).archived
                ]
            return sorted(values, key=lambda row: (row.published_at, row.id), reverse=True)
        assert entity is StrategyObservation
        return sorted(
            (
                row
                for row in self.observations
                if row.release_id == params["release_id_1"]
                and ("data_mode_1" not in params or row.data_mode == params["data_mode_1"])
                and row.recorded_at <= params["recorded_at_1"]
                and row.sequence <= params.get("sequence_1", 2**53 - 1)
            ),
            key=lambda row: row.sequence,
            reverse=True,
        )

    def execute(self, statement):
        self._query(statement)
        return SimpleNamespace(all=lambda: [])

    def add_release(
        self,
        number=1,
        *,
        instrument=INSTRUMENT,
        archived=False,
        state="running",
        algorithm=0,
        version=1,
    ):
        release_id = f"00000000-0000-4000-8000-{number:012d}"
        draft_id = f"00000000-0000-4000-9000-{number:012d}"
        config = {
            **service.templates()[algorithm]["default_config"],
            "instrument_ids": [instrument],
            "name": f"TEST strategy {number}",
        }
        row = StrategyRelease(
            id=release_id,
            draft_id=draft_id,
            draft_revision=1,
            version=version,
            strategy_version_id=f"strategy:{draft_id}:v{version}",
            config=config,
            config_hash=digest(config),
            code_hash=registry.CODE_HASH,
            published_at=NOW - timedelta(hours=1),
        )
        instance = StrategyInstance(
            release_id=row.id,
            revision=2,
            desired_state=state,
            updated_at=NOW - timedelta(minutes=10),
        )
        visibility = StrategyReleaseVisibility(
            release_id=row.id, revision=1, archived=archived, updated_at=NOW - timedelta(minutes=10)
        )
        version_row = StrategyVersion(
            id=row.strategy_version_id,
            code_hash=row.code_hash,
            parameters=config["parameters"],
            output_type=config["output_type"],
        )
        for item in (row, instance, visibility, version_row):
            key = getattr(item, "id", None) or item.release_id
            self.objects[(type(item), key)] = item
        self.releases.append(row)
        return row


@pytest.fixture
def store(monkeypatch):
    monkeypatch.setattr(views, "utc_now", lambda: NOW)
    result = Store()
    result.objects[(Instrument, INSTRUMENT)] = SimpleNamespace(
        id=INSTRUMENT,
        name="TEST fixture",
        symbol="READ_ONLY",
        venue="TEST",
        currency="CNY",
        timezone="Asia/Shanghai",
        verification_status="fixture",
        capabilities={},
    )
    return result


def kwargs(**updates):
    return {"instrument_id": INSTRUMENT, "scope": "fixture", **updates}


def rejected(code, status=503):
    def check(error):
        assert error.value.code == code and error.value.status == status

    return check


def test_directory_is_exhaustive_minimal_sorted_without_choosing_or_running(store, monkeypatch):
    for index in range(1, 24):
        store.add_release(index, algorithm=index % 2)
    store.add_release(24, archived=True)
    store.add_release(25, instrument="TEST:OTHER")
    monkeypatch.setattr(observation_views, "runtime_for_release", Mock(side_effect=AssertionError))
    first = views.directory(store, **kwargs())
    assert set(first) == BASE | {"context", "total_count", "items", "next_cursor"}
    assert first["contract"] == "market-strategies/v1" and first["total_count"] == 23
    assert len(first["items"]) == 20 and set(first["items"][0]) == CHOICE_FIELDS
    assert [item["release_id"] for item in first["items"]] == [
        row.id for row in sorted(store.releases[:23], key=lambda row: row.id, reverse=True)[:20]
    ]
    later = views.directory(store, **kwargs(context=first["context"], cursor=first["next_cursor"]))
    assert later["as_of"] == first["as_of"] and later["context"] == first["context"]
    assert len(later["items"]) == 3 and later["next_cursor"] is None
    assert {item["release_id"] for item in first["items"] + later["items"]} == {
        row.id for row in store.releases[:23]
    }


@pytest.mark.parametrize("change", ["new", "archive", "archive-metadata"])
def test_directory_changes_require_refresh_instead_of_mixing_members(store, change):
    row = store.add_release()
    old = views.directory(store, **kwargs(include_archived=change == "archive-metadata"))
    if change == "new":
        store.add_release(2)
    else:
        store.get(StrategyReleaseVisibility, row.id).archived = True
    with pytest.raises(service.StrategyConflict) as error:
        views.directory(
            store, **kwargs(include_archived=change == "archive-metadata", context=old["context"])
        )
    rejected("MARKET_STRATEGY_CONTEXT_CHANGED", 409)(error)


def test_directory_runtime_revision_does_not_change_membership(store):
    row = store.add_release()
    old = views.directory(store, **kwargs())
    store.get(StrategyInstance, row.id).revision += 1
    assert views.directory(store, **kwargs(context=old["context"])) == old


def test_empty_directory_never_creates_release_or_sample_observation(store):
    result = views.directory(store, **kwargs())
    assert result["items"] == [] and result["total_count"] == 0 and result["next_cursor"] is None
    assert not store.releases and not store.observations


def test_summary_uses_one_clock_and_one_runtime_instance_not_release_serializer(store, monkeypatch):
    row = store.add_release()
    item = fact(row)
    item.generated_at, item.recorded_at = NOW - timedelta(minutes=4), NOW - timedelta(minutes=3)
    item.valid_until, item.decision_date = NOW + timedelta(days=1), NOW.date()
    item.input_refs["cutoff"] = (NOW - timedelta(minutes=5)).isoformat()
    store.observations.append(item)
    monkeypatch.setattr(
        service, "release_dict", Mock(side_effect=AssertionError("no second clock"))
    )
    result = views.summary(store, row.id, **kwargs())
    assert set(result) == BASE | {"release", "runtime", "instrument_research_enabled"}
    assert result["as_of"] == result["runtime"]["checked_at"] == NOW.isoformat()
    assert result["release"]["instance"] is result["runtime"]["instance"]
    assert result["runtime"]["latest_observation"]["id"] == item.id
    assert result["runtime"]["latest_observation"]["target_weight"] == "0.9"
    assert result["instrument_research_enabled"]
    assert result["runtime"]["instance"]["actual_state"] == "blocked"
    assert all("FOR UPDATE" not in sql and "FOR SHARE" not in sql for sql in store.queries)


def add_fact(store, row, number=1, **changes):
    item = fact(row, sequence=number, **changes)
    item.generated_at, item.recorded_at = NOW - timedelta(minutes=4), NOW - timedelta(minutes=3)
    item.valid_until, item.decision_date = NOW + timedelta(days=1), NOW.date()
    item.input_refs["cutoff"] = (NOW - timedelta(minutes=5)).isoformat()
    for key, value in changes.items():
        setattr(item, key, value)
    store.observations.append(item)
    return item


def test_history_keeps_fixed_cohort_while_later_high_sequence_commits(store):
    row = store.add_release()
    first, second = add_fact(store, row, 1), add_fact(store, row, 2)
    old = views.history(store, row.id, **kwargs(limit=1))
    assert set(old) == BASE | {
        "release_id",
        "config_hash",
        "code_hash",
        "strategy_version_id",
        "context",
        "total_count",
        "items",
        "next_cursor",
    }
    assert old["items"][0]["id"] == second.id
    third = add_fact(store, row, 3)
    page = views.history(
        store, row.id, **kwargs(limit=1, context=old["context"], cursor=old["next_cursor"])
    )
    assert page["items"][0]["id"] == first.id and page["total_count"] == 2
    assert page["as_of"] == old["as_of"] and page["next_cursor"] is None
    assert views.history(store, row.id, **kwargs())["items"][0]["id"] == third.id


def test_history_detects_a_late_committed_low_sequence_instead_of_trusting_max(store):
    row = store.add_release()
    add_fact(store, row, 1)
    add_fact(store, row, 3)
    old = views.history(store, row.id, **kwargs(limit=1))
    add_fact(store, row, 2)
    with pytest.raises(service.StrategyConflict) as error:
        views.history(
            store, row.id, **kwargs(limit=1, context=old["context"], cursor=old["next_cursor"])
        )
    rejected("MARKET_STRATEGY_CONTEXT_CHANGED", 409)(error)


def test_history_does_not_admit_fact_recorded_after_context_asof(store, monkeypatch):
    row = store.add_release()
    add_fact(store, row, 2)
    old = views.history(store, row.id, **kwargs())
    add_fact(store, row, 1, recorded_at=NOW + timedelta(seconds=1))
    monkeypatch.setattr(views, "utc_now", lambda: NOW + timedelta(seconds=2))
    assert views.history(store, row.id, **kwargs(context=old["context"])) == old


@pytest.mark.parametrize(
    "field,value", [("scope", "real"), ("include_archived", True), ("instrument_id", "TEST:OTHER")]
)
def test_directory_context_cannot_cross_selection(store, field, value):
    store.add_release()
    old = views.directory(store, **kwargs())
    if field == "instrument_id":
        store.objects[(Instrument, value)] = SimpleNamespace(
            **{**vars(store.get(Instrument, INSTRUMENT)), "id": value, "symbol": "OTHER"}
        )
    with pytest.raises(service.StrategyConflict) as error:
        views.directory(store, **kwargs(context=old["context"], **{field: value}))
    assert error.value.code in ("INVALID_MARKET_STRATEGY_CONTEXT", "STRATEGY_SCOPE_MISMATCH")


@pytest.mark.parametrize("change", ["database", "oid", "host"])
def test_context_cannot_cross_actual_storage_identity(store, change):
    store.add_release()
    old = views.directory(store, **kwargs())
    if change == "database":
        store.actual = store.url.database = "another_test_strategy"
    elif change == "oid":
        store.oid += 1
    else:
        store.url.host = "other"
    with pytest.raises(service.StrategyConflict) as error:
        views.directory(store, **kwargs(context=old["context"]))
    rejected("INVALID_MARKET_STRATEGY_CONTEXT", 422)(error)


@pytest.mark.parametrize("target", ["summary", "history"])
def test_exact_release_never_substitutes_newest_or_another_instrument(store, target):
    row = store.add_release()
    other = store.add_release(2, instrument="TEST:OTHER")
    read = getattr(views, target)
    with pytest.raises(service.StrategyConflict) as error:
        read(store, "00000000-0000-4000-8000-000000999999", **kwargs())
    rejected("STRATEGY_RELEASE_NOT_FOUND", 404)(error)
    with pytest.raises(service.StrategyConflict) as error:
        read(store, other.id, **kwargs())
    rejected("STRATEGY_RELEASE_IDENTITY_MISMATCH", 409)(error)
    assert (
        read(store, row.id, **kwargs())["release" if target == "summary" else "items"] is not None
    )


@pytest.mark.parametrize("target", ["summary", "history"])
def test_archive_is_explicit_and_quote_only_retains_registered_history(store, target):
    row = store.add_release(archived=True)
    item = add_fact(store, row)
    with pytest.raises(service.StrategyConflict) as error:
        getattr(views, target)(store, row.id, **kwargs())
    rejected("STRATEGY_RELEASE_ARCHIVED", 403)(error)
    store.get(Instrument, INSTRUMENT).capabilities = {"research": {"status": "disabled"}}
    result = getattr(views, target)(store, row.id, **kwargs(include_archived=True))
    if target == "summary":
        assert result["instrument_research_enabled"] is False
        assert result["runtime"]["instance"]["reason_code"] == "RESEARCH_DISABLED"
        assert result["runtime"]["latest_observation"]["id"] == item.id
    else:
        assert result["items"][0]["id"] == item.id


@pytest.mark.parametrize("latest_state", ["insufficient", "expired", "old-instance", "bad"])
def test_latest_never_falls_back_to_older_valid_result(store, latest_state):
    row = store.add_release()
    add_fact(store, row, 1)
    latest = add_fact(store, row, 2)
    if latest_state == "insufficient":
        latest.status, latest.reason_code, latest.metrics = (
            "insufficient",
            "INSUFFICIENT_SAMPLES",
            [],
        )
        latest.direction = latest.target_weight = latest.cash_weight = None
    elif latest_state == "expired":
        latest.valid_until = NOW - timedelta(minutes=1)
    elif latest_state == "old-instance":
        latest.instance_revision = 1
    else:
        latest.config_hash = "f" * 64
        with pytest.raises(service.StrategyConflict) as error:
            views.summary(store, row.id, **kwargs())
        rejected("STRATEGY_OBSERVATION_STORAGE_INVALID")(error)
        return
    result = views.summary(store, row.id, **kwargs())["runtime"]["latest_observation"]
    assert result["id"] == latest.id
    if latest_state == "insufficient":
        assert result["direction"] is result["target_weight"] is result["cash_weight"] is None
        assert result["metrics"] == []


def test_loaded_code_change_blocks_running_but_keeps_frozen_release_and_history(store):
    row = store.add_release()
    item = add_fact(store, row)
    row.code_hash = item.code_hash = "e" * 64
    store.get(StrategyVersion, row.strategy_version_id).code_hash = row.code_hash
    result = views.summary(store, row.id, **kwargs())
    assert result["runtime"]["instance"]["reason_code"] == "FROZEN_STRATEGY_UNAVAILABLE"
    assert result["release"]["code_hash"] == "e" * 64
    assert result["runtime"]["latest_observation"]["id"] == item.id


@pytest.mark.parametrize(
    "change",
    ["config-hash", "version-code", "parameters", "visibility", "instance", "future-publication"],
)
def test_corrupt_release_is_unavailable_not_an_empty_or_alternative_choice(store, change):
    row = store.add_release()
    if change == "config-hash":
        row.config_hash = "f" * 64
    elif change == "version-code":
        store.get(StrategyVersion, row.strategy_version_id).code_hash = "f" * 64
    elif change == "parameters":
        store.get(StrategyVersion, row.strategy_version_id).parameters = {}
    elif change == "visibility":
        del store.objects[(StrategyReleaseVisibility, row.id)]
    elif change == "instance":
        del store.objects[(StrategyInstance, row.id)]
    else:
        row.published_at = NOW + timedelta(seconds=1)
    with pytest.raises(service.StrategyConflict) as error:
        views.summary(store, row.id, **kwargs())
    rejected("STRATEGY_STORAGE_INVALID")(error)


@pytest.mark.parametrize("token", ["", "raw:private", "e30", "A" * 2049])
def test_bad_context_is_closed(store, token):
    store.add_release()
    with pytest.raises(service.StrategyConflict) as error:
        views.directory(store, **kwargs(context=token))
    rejected("INVALID_MARKET_STRATEGY_CONTEXT", 422)(error)


@pytest.mark.parametrize(
    "field,value",
    [
        ("version", True),
        ("limit", True),
        ("members_count", False),
        ("as_of", "2026-10-19"),
        ("as_of", (NOW + timedelta(seconds=1)).isoformat()),
    ],
)
def test_context_types_and_time_are_strict(store, field, value):
    store.add_release()
    first = views.directory(store, **kwargs())
    saved = views._decode(first["context"], "INVALID_MARKET_STRATEGY_CONTEXT")
    saved[field] = value
    with pytest.raises(service.StrategyConflict) as error:
        views.directory(store, **kwargs(context=views._encode(saved)))
    rejected("INVALID_MARKET_STRATEGY_CONTEXT", 422)(error)


@pytest.mark.parametrize("limit", [True, 0, 21, "1"])
def test_service_limit_has_no_boolean_or_string_alias(store, limit):
    with pytest.raises(service.StrategyConflict) as error:
        views.directory(store, **kwargs(limit=limit))
    rejected("INVALID_MARKET_STRATEGY_QUERY", 422)(error)


def test_cursor_is_bound_to_exact_context_limit_and_offset(store):
    for number in range(1, 4):
        store.add_release(number)
    first = views.directory(store, **kwargs(limit=1))
    for value in (
        {"context_hash": "a" * 64, "offset": 1},
        {"context_hash": digest(first["context"]), "offset": True},
        {"context_hash": digest(first["context"]), "offset": 0},
        {"context_hash": digest(first["context"]), "offset": 3},
    ):
        with pytest.raises(service.StrategyConflict) as error:
            views.directory(
                store, **kwargs(limit=1, context=first["context"], cursor=views._encode(value))
            )
        rejected("INVALID_MARKET_STRATEGY_CURSOR", 422)(error)


@pytest.mark.parametrize(
    "change,code",
    [
        ("actual", "DATABASE_IDENTITY_MISMATCH"),
        ("not-test", "FIXTURE_TEST_DATABASE_REQUIRED"),
        ("missing", "INSTRUMENT_NOT_FOUND"),
        ("symbol", "CATALOG_UNAVAILABLE"),
    ],
)
def test_actual_storage_and_registered_fixture_identity_are_required(store, change, code):
    if change == "actual":
        store.actual = "other"
    elif change == "not-test":
        store.actual = store.url.database = "contest_database"
    elif change == "missing":
        del store.objects[(Instrument, INSTRUMENT)]
    else:
        store.get(Instrument, INSTRUMENT).symbol = "OTHER"
    with pytest.raises(service.StrategyConflict) as error:
        views.directory(store, **kwargs())
    assert error.value.code == code


def test_history_hash_is_of_full_immutable_member_projection_not_only_ids(store):
    row = store.add_release()
    item = add_fact(store, row)
    old = views.history(store, row.id, **kwargs())
    original = deepcopy(item.metrics)
    item.metrics[0]["value"] = "999"
    with pytest.raises(service.StrategyConflict) as error:
        views.history(store, row.id, **kwargs(context=old["context"]))
    rejected("MARKET_STRATEGY_CONTEXT_CHANGED", 409)(error)
    item.metrics = original


def test_empty_history_remains_the_explicit_empty_cohort_after_first_commit(store):
    row = store.add_release()
    old = views.history(store, row.id, **kwargs())
    assert old["items"] == [] and old["total_count"] == 0 and old["next_cursor"] is None
    add_fact(store, row)
    pinned = views.history(store, row.id, **kwargs(context=old["context"]))
    assert pinned == old
    assert views.history(store, row.id, **kwargs())["total_count"] == 1


@pytest.mark.parametrize("target", ["directory", "history"])
def test_missing_visibility_cannot_disappear_as_an_empty_directory(store, target):
    row = store.add_release()
    del store.objects[(StrategyReleaseVisibility, row.id)]
    with pytest.raises(service.StrategyConflict) as error:
        if target == "directory":
            views.directory(store, **kwargs())
        else:
            views.history(store, row.id, **kwargs())
    rejected("STRATEGY_STORAGE_INVALID")(error)


@pytest.mark.parametrize(
    "field,value",
    [("watermark", True), ("watermark", -1), ("watermark", 2**53), ("extra", "private")],
)
def test_history_context_has_closed_strict_safe_integer_watermark(store, field, value):
    row = store.add_release()
    add_fact(store, row)
    old = views.history(store, row.id, **kwargs())
    saved = views._decode(old["context"], "INVALID_MARKET_STRATEGY_CONTEXT")
    saved[field] = value
    with pytest.raises(service.StrategyConflict) as error:
        views.history(store, row.id, **kwargs(context=views._encode(saved)))
    rejected("INVALID_MARKET_STRATEGY_CONTEXT", 422)(error)


def test_history_context_and_cursor_are_not_reusable_for_another_release_or_directory(store):
    row, other = store.add_release(), store.add_release(2)
    add_fact(store, row, 1)
    add_fact(store, row, 2)
    old = views.history(store, row.id, **kwargs(limit=1))
    for target in ("other-release", "directory"):
        with pytest.raises(service.StrategyConflict) as error:
            if target == "directory":
                views.directory(store, **kwargs(limit=1, context=old["context"]))
            else:
                views.history(
                    store,
                    other.id,
                    **kwargs(limit=1, context=old["context"], cursor=old["next_cursor"]),
                )
        rejected("INVALID_MARKET_STRATEGY_CONTEXT", 422)(error)


@pytest.mark.parametrize("status", ["disabled", "paused", "stopped"])
def test_user_lifecycle_does_not_become_running_or_erase_recent_history(store, status):
    row = store.add_release(state=status)
    item = add_fact(store, row)
    result = views.summary(store, row.id, **kwargs())
    assert result["runtime"]["instance"]["actual_state"] == status
    assert result["runtime"]["latest_observation"]["id"] == item.id


def test_unrelated_account_and_fixed_report_models_are_never_read(store):
    row = store.add_release()
    add_fact(store, row)
    views.directory(store, **kwargs())
    views.summary(store, row.id, **kwargs())
    views.history(store, row.id, **kwargs())
    assert all(
        not any(
            name in query
            for name in (
                "simulation_accounts",
                "account_valuations",
                "account_comparisons",
                "backtest_reports",
            )
        )
        for query in store.queries
    )


@pytest.mark.parametrize(
    "field,value",
    [
        ("data_mode", "real"),
        ("config_hash", "f" * 64),
        ("code_hash", "f" * 64),
        ("strategy_version_id", "strategy:other:v1"),
    ],
)
@pytest.mark.parametrize("target", ["summary", "history"])
def test_original_latest_candidate_binding_is_checked_before_filters_or_fallback(
    store, field, value, target
):
    row = store.add_release()
    old = add_fact(store, row, 1)
    latest = add_fact(store, row, 2)
    setattr(latest, field, value)
    with pytest.raises(service.StrategyConflict) as error:
        getattr(views, target)(store, row.id, **kwargs())
    rejected("STRATEGY_OBSERVATION_STORAGE_INVALID")(error)
    assert old.id != latest.id


@pytest.mark.parametrize("model", [StrategyReleaseVisibility, StrategyInstance])
def test_release_metadata_cannot_predate_its_publication(store, model):
    row = store.add_release()
    store.get(model, row.id).updated_at = row.published_at - timedelta(microseconds=1)
    with pytest.raises(service.StrategyConflict) as error:
        views.summary(store, row.id, **kwargs())
    rejected("STRATEGY_STORAGE_INVALID")(error)


@pytest.mark.parametrize("target", ["summary", "history"])
@pytest.mark.parametrize("case", ["valid-below", "valid-at-minimum", "insufficient-below"])
def test_declared_samples_must_satisfy_the_exact_release_before_valid_display(store, target, case):
    row = store.add_release(algorithm=1)
    item = add_fact(store, row)
    minimum = row.config["minimum_history"]
    item.input_refs["sample_count"] = minimum if case == "valid-at-minimum" else minimum - 1
    if case == "insufficient-below":
        item.status, item.reason_code, item.metrics = "insufficient", "INSUFFICIENT_SAMPLES", []
        item.direction = item.target_weight = item.cash_weight = None
    if case == "valid-below":
        with pytest.raises(service.StrategyConflict) as error:
            getattr(views, target)(store, row.id, **kwargs())
        rejected("STRATEGY_OBSERVATION_STORAGE_INVALID")(error)
        return
    result = getattr(views, target)(store, row.id, **kwargs())
    observed = (
        result["runtime"]["latest_observation"] if target == "summary" else result["items"][0]
    )
    assert observed["status"] == item.status
    assert observed["inputs"]["sample_count"] == item.input_refs["sample_count"]
    if case == "insufficient-below":
        assert observed["direction"] is observed["target_weight"] is observed["cash_weight"] is None
