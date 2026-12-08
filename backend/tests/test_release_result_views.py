"""Exact-release directory projections; synthetic metadata, not finance acceptance."""

from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from test_backtest_engine import make_input

from laicai.execution import accounts, replay
from laicai.execution.models import SimulationAccount
from laicai.market.models import Instrument
from laicai.research.backtest.engine import report_to_dict, run_backtest
from laicai.research.backtests.models import BacktestRun
from laicai.research.strategies import release_result_views as views
from laicai.research.strategies import service
from laicai.research.strategies.models import StrategyRelease, StrategyReleaseVisibility

RELEASE = "11111111-1111-4111-8111-111111111111"
OTHER_RELEASE = "22222222-2222-4222-8222-222222222222"
DRAFT = "33333333-3333-4333-8333-333333333333"
INSTRUMENT = "TEST:DIRECTORY"
BASE = datetime(2026, 1, 1, tzinfo=UTC)
NOW = BASE + timedelta(days=2)


def identifier(index):
    return f"{index:08x}-0000-4000-8000-000000000001"


def release():
    config = deepcopy(service.templates()[0]["default_config"])
    config["instrument_ids"] = [INSTRUMENT]
    return SimpleNamespace(
        id=RELEASE,
        draft_id=DRAFT,
        version=1,
        strategy_version_id=f"strategy:{DRAFT}:v1",
        config=config,
        config_hash=service.digest(config),
        code_hash="b" * 64,
        published_at=BASE - timedelta(days=1),
    )


def opening(index, selected):
    created = BASE + timedelta(seconds=index)
    binding = {
        "name": selected.config["name"],
        "data_mode": "fixture",
        "subject": {
            "id": INSTRUMENT,
            "venue": "TEST",
            "currency": "CNY",
            "timezone": "UTC",
            "data_mode": "fixture",
        },
        "role": "strategy",
        "release_id": RELEASE,
        "instrument_id": INSTRUMENT,
        "currency": "CNY",
        "initial_cash": "100000",
        "created_at": replay.encode(created),
        "config": deepcopy(selected.config),
        "config_hash": selected.config_hash,
        "strategy_code_hash": selected.code_hash,
    }
    return SimpleNamespace(
        id=identifier(index),
        release_id=RELEASE,
        instrument_id=INSTRUMENT,
        data_mode="fixture",
        role="strategy",
        currency="CNY",
        initial_cash=Decimal("100000"),
        created_at=created,
        binding=binding,
        binding_hash=replay.digest(binding),
        archived=False,
    )


def run(index):
    at = BASE + timedelta(seconds=index)
    return {
        "id": identifier(1000 + index),
        "release_id": RELEASE,
        "dataset_id": "d" * 64,
        "request_hash": f"{index:064x}",
        "created_at": at,
        "updated_at": at,
        "status": "queued",
        "reason_code": None,
        "attempt": 0,
        "report_id": None,
        "data_mode": "fixture",
        "instrument_id": INSTRUMENT,
        "currency": "CNY",
        "start_at": (BASE - timedelta(days=1)).isoformat(),
        "end_at": BASE.isoformat(),
        "initial_cash": "100000",
        "frozen_release_id": RELEASE,
        "frozen_code_hash": "b" * 64,
    }


class Result(list):
    def mappings(self):
        return iter(self)


class Store:
    def __init__(self, *, account_count=22, run_count=121):
        self.release = release()
        self.visibility = SimpleNamespace(archived=False)
        self.instrument = SimpleNamespace(
            id=INSTRUMENT,
            name="合成目录",
            currency="CNY",
            timezone="UTC",
            venue="TEST",
            symbol="DIRECTORY",
            verification_status="fixture",
        )
        self.accounts = [opening(i, self.release) for i in range(1, account_count + 1)]
        self.runs = [run(i) for i in range(1, run_count + 1)]
        self.url = SimpleNamespace(host="127.0.0.1", port=15432, database="laicai_test_directory")
        self.actual, self.oid = self.url.database, 123
        self.sql, self.full_binding_reads = [], []
        self.binding_size_override = None

    def get_bind(self):
        return SimpleNamespace(engine=SimpleNamespace(url=self.url))

    def get(self, model, key):
        if model is StrategyRelease:
            return self.release if key == RELEASE else None
        if model is StrategyReleaseVisibility:
            return self.visibility if key == RELEASE else None
        if model is Instrument:
            return self.instrument if key == INSTRUMENT else None
        raise AssertionError("unexpected get")

    def scalar(self, query):
        sql = str(query)
        self.sql.append(sql)
        if sql == "SELECT current_database()":
            return self.actual
        if sql == "SELECT oid FROM pg_database WHERE datname = current_database()":
            return self.oid
        raise AssertionError(sql)

    def execute(self, query):
        sql, params = str(query), query.compile().params
        self.sql.append(sql)
        assert "FOR UPDATE" not in sql and "FOR SHARE" not in sql
        if "octet_length" in sql:
            return Result(
                (row.id, self.binding_size_override or len(views._json(row.binding).encode()))
                for row in self.accounts
                if row.id in params["id_1"]
            )
        if query.column_descriptions[0]["entity"] is BacktestRun:
            assert "backtest_runs.request," not in sql
            assert "backtest_runs.environment" not in sql
            return Result(
                sorted(
                    (
                        deepcopy(row)
                        for row in self.runs
                        if row["release_id"] == params["release_id_1"]
                    ),
                    key=lambda row: (row["created_at"], row["id"]),
                    reverse=True,
                )
            )
        assert query.column_descriptions[0]["entity"] is SimulationAccount
        names = (
            "id",
            "release_id",
            "instrument_id",
            "data_mode",
            "role",
            "currency",
            "initial_cash",
            "created_at",
            "binding_hash",
        )
        selected = [
            row
            for row in self.accounts
            if (
                row.release_id == params["release_id_1"]
                and row.instrument_id == params["instrument_id_1"]
                and row.data_mode == params["data_mode_1"]
                and row.role == "strategy"
                and ("archived IS false" not in sql or not row.archived)
            )
        ]
        return Result(
            {key: getattr(row, key) for key in names}
            for row in sorted(
                selected,
                key=lambda row: (row.created_at, row.id),
                reverse=True,
            )
        )

    def scalars(self, query):
        sql, params = str(query), query.compile().params
        self.sql.append(sql)
        assert "simulation_accounts.projection" not in sql
        assert "simulation_accounts.state_hash" not in sql
        assert "FOR UPDATE" not in sql
        selected = sorted(
            (row for row in self.accounts if row.id in params["id_1"]),
            key=lambda row: (row.created_at, row.id),
            reverse=True,
        )
        self.full_binding_reads.extend(row.id for row in selected)
        return selected


@pytest.fixture
def store(monkeypatch):
    monkeypatch.setattr(views, "utc_now", lambda: NOW)
    monkeypatch.setattr(accounts, "read_account", lambda *_a, **_k: pytest.fail("financial read"))
    monkeypatch.setattr(accounts, "_reconstruct", lambda *_a, **_k: pytest.fail("financial replay"))
    return Store()


def page(store, kind="backtests", **changes):
    options = dict(instrument_id=INSTRUMENT, scope="fixture", **changes)
    reader = views.backtest_directory if kind == "backtests" else views.account_directory
    return reader(store, RELEASE, **options)


def test_complete_history_beyond_one_hundred_and_current_status_not_frozen(store):
    first = page(store)
    assert first["total_count"] == 121 and len(first["items"]) == 20
    assert len(first["items"][0]) == 16
    ids = [item["id"] for item in first["items"]]
    cursor = first["next_cursor"]
    while cursor:
        result = page(store, context=first["context"], cursor=cursor)
        ids.extend(item["id"] for item in result["items"])
        cursor = result["next_cursor"]
    assert len(ids) == len(set(ids)) == 121
    assert ids == [row["id"] for row in reversed(store.runs)]
    store.runs[-1].update(status="succeeded", report_id="e" * 64, attempt=1, updated_at=NOW)
    refreshed = page(store, context=first["context"])
    assert refreshed["context"] == first["context"]
    assert refreshed["items"][0]["status"] == "succeeded"
    assert refreshed["items"][0]["report_id"] == "e" * 64
    assert refreshed["checked_at"] == NOW.isoformat()
    assert store.full_binding_reads == []


def test_account_pages_are_exact_and_never_read_finance_or_benchmark(store):
    other, benchmark = opening(30, store.release), opening(31, store.release)
    other.release_id, benchmark.role = OTHER_RELEASE, "benchmark"
    store.accounts.extend([other, benchmark])
    first = page(store, "accounts", include_archived=True)
    assert first["total_count"] == 22 and len(first["items"]) == 20
    assert len(first["items"][0]) == 9 and len(first["items"][0]["release"]) == 6
    assert len(store.full_binding_reads) == 20
    assert first["simulation_enabled"] is False
    assert not {"cash", "revision", "state_hash", "benchmark_account_id"} & set(first["items"][0])
    second = page(
        store,
        "accounts",
        include_archived=True,
        context=first["context"],
        cursor=first["next_cursor"],
    )
    assert [item["account_id"] for item in second["items"]] == [identifier(2), identifier(1)]
    assert second["next_cursor"] is None


@pytest.mark.parametrize("kind", ["accounts", "backtests"])
@pytest.mark.parametrize("change", ["newer", "older", "removed", "immutable"])
def test_any_committed_membership_change_requires_refresh_not_an_allocated_id_prefix(
    store, kind, change
):
    first = page(store, kind)
    rows = store.accounts if kind == "accounts" else store.runs
    if change in {"newer", "older"}:
        row = opening(500, store.release) if kind == "accounts" else run(500)
        if change == "older":
            if kind == "accounts":
                row.created_at = BASE
            else:
                row["created_at"], row["updated_at"] = BASE, BASE
        rows.append(row)
    elif change == "removed":
        rows.pop(0)
    elif kind == "accounts":
        rows[0].binding_hash = "f" * 64
    else:
        rows[0]["request_hash"] = "f" * 64
    with pytest.raises(views.ResultsRejected) as error:
        page(store, kind, context=first["context"], cursor=first["next_cursor"])
    assert (error.value.code, error.value.status) == ("RELEASE_RESULTS_CONTEXT_CHANGED", 409)


def test_archive_eligibility_is_bound_but_included_flags_are_current(store):
    first = page(store, "accounts", include_archived=True)
    store.accounts[-1].archived = True
    same = page(store, "accounts", include_archived=True, context=first["context"])
    assert same["items"][0]["archived"] is True and same["context"] == first["context"]
    visible = page(store, "accounts")
    store.accounts[-2].archived = True
    with pytest.raises(views.ResultsRejected, match="RELEASE_RESULTS_CONTEXT_CHANGED"):
        page(store, "accounts", context=visible["context"])
    with pytest.raises(views.ResultsRejected, match="RELEASE_RESULTS_INVALID_CONTEXT"):
        page(store, "accounts", include_archived=False, context=first["context"])


@pytest.mark.parametrize("kind", ["accounts", "backtests"])
@pytest.mark.parametrize(
    "mutation", ["database", "limit", "identity", "kind", "bool-version", "extra"]
)
def test_context_cannot_cross_database_filter_or_directory_kind(store, kind, mutation):
    first = page(store, kind)
    value = views.decode(first["context"], "bad")
    if mutation == "database":
        value["database"] = "f" * 64
    elif mutation == "limit":
        value["limit"] = 1
    elif mutation == "identity":
        value["identity"]["release_id"] = OTHER_RELEASE
    elif mutation == "kind":
        value["kind"] = "other"
    elif mutation == "bool-version":
        value["version"] = True
    else:
        value["extra"] = None
    with pytest.raises(views.ResultsRejected, match="RELEASE_RESULTS_INVALID_CONTEXT"):
        page(store, kind, context=views.encode(value))


@pytest.mark.parametrize(
    "value",
    [
        None,
        "",
        "=",
        "not-json",
        [],
        {"offset": True},
        {"offset": 0},
        {"offset": 1},
        {"offset": 200},
        {"offset": 20, "extra": 1},
    ],
)
def test_cursor_is_exact_and_cannot_skip_or_escape_its_context(store, value):
    first = page(store)
    if isinstance(value, dict):
        value = views.encode({"context_id": views.context_id(first["context"]), **value})
    elif value is None:
        value = views.encode({"context_id": "f" * 64, "offset": 20})
    with pytest.raises(views.ResultsRejected, match="RELEASE_RESULTS_INVALID_CURSOR"):
        page(store, context=first["context"], cursor=value)


@pytest.mark.parametrize(
    "value", ["e30=", "eyJ4IjoxLCJ4IjoyfQ", "eyJ4IjpOYU59", "W10", "bnVsbA", "e30\n"]
)
def test_token_codec_rejects_noncanonical_duplicate_nonfinite_or_nonobject(value):
    with pytest.raises(views.ResultsRejected):
        views.decode(value, "RELEASE_RESULTS_INVALID_CONTEXT")


def test_full_metadata_capacity_is_a_closed_rejection_not_a_truncated_success(store, monkeypatch):
    monkeypatch.setattr(views, "MAX_METADATA_BYTES", 600)
    for kind in ("accounts", "backtests"):
        with pytest.raises(views.ResultsRejected, match="RELEASE_RESULTS_CAPACITY_EXCEEDED"):
            page(store, kind)
    assert store.full_binding_reads == []


def test_selected_binding_budget_is_checked_before_loading_private_bindings(store):
    store.binding_size_override = views.MAX_METADATA_BYTES + 1
    with pytest.raises(views.ResultsRejected, match="RELEASE_RESULTS_CAPACITY_EXCEEDED"):
        page(store, "accounts")
    assert store.full_binding_reads == []


@pytest.mark.parametrize(
    "field,value",
    [
        ("instrument_id", "TEST:OTHER"),
        ("data_mode", "real"),
        ("frozen_release_id", OTHER_RELEASE),
        ("frozen_code_hash", "f" * 64),
        ("initial_cash", 100),
        ("attempt", True),
        ("report_id", "invalid"),
    ],
)
def test_bad_hidden_run_metadata_is_not_hidden_by_page_twenty(store, field, value):
    store.runs[0][field] = value
    with pytest.raises(views.ResultsRejected):
        page(store)


def test_selected_bad_binding_fails_closed_without_fallback(store):
    store.accounts[-1].binding["initial_cash"] = "1"
    with pytest.raises(views.ResultsRejected, match="RELEASE_RESULTS_STORAGE_INVALID"):
        page(store, "accounts")


@pytest.mark.parametrize(
    "field,value,code,status",
    [
        ("scope", "real", "RELEASE_RESULTS_SCOPE_MISMATCH", 403),
        ("instrument_id", "TEST:OTHER", "RELEASE_RESULTS_SELECTION_MISMATCH", 403),
    ],
)
def test_release_selection_is_enforced_server_side(store, field, value, code, status):
    options = {"instrument_id": INSTRUMENT, "scope": "fixture", field: value}
    with pytest.raises(views.ResultsRejected) as error:
        views.backtest_directory(store, RELEASE, **options)
    assert (error.value.code, error.value.status) == (code, status)


def test_empty_directory_is_explicit_and_never_creates_work(store):
    store.accounts, store.runs = [], []
    for kind in ("accounts", "backtests"):
        result = page(store, kind)
        assert result["total_count"] == 0 and result["items"] == []
        assert result["next_cursor"] is None and isinstance(result["context"], str)


@pytest.mark.parametrize("kind", ["accounts", "backtests"])
def test_hidden_static_time_before_release_is_rejected(store, kind):
    if kind == "accounts":
        store.accounts[0].created_at = store.release.published_at - timedelta(seconds=1)
    else:
        store.runs[0]["created_at"] = store.release.published_at - timedelta(seconds=1)
    with pytest.raises(views.ResultsRejected, match="RELEASE_RESULTS_STORAGE_INVALID"):
        page(store, kind)


def test_normal_synthetic_kernel_supports_the_large_cash_seed_without_fake_report():
    original = make_input(manual=False)
    value = Decimal("999999999999.99")
    spec = replace(
        original,
        initial_cash=value,
        benchmark_budget=value,
        strategy=replace(
            original.strategy,
            release_id=RELEASE,
            max_position_weight=Decimal("0.9"),
            min_cash_weight=Decimal("0.1"),
        ),
    )
    report = report_to_dict(run_backtest(spec))
    assert report["manifest"]["input"]["initial_cash"] == "999999999999.99"
    assert report["series"] and any(
        point["strategy"]["nav"] is not None for point in report["series"]
    )
