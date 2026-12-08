"""Pure projection tests; these mocks are not live financial-chain acceptance."""

from copy import deepcopy
from datetime import timedelta
from decimal import Decimal, Inexact, localcontext
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from test_comparison import CREATED, FIRST, add_point, fixture_input

from laicai.execution import accounts, comparison, replay
from laicai.execution.benchmark_models import SimulationBenchmarkPair
from laicai.execution.comparison_models import SimulationComparisonReport
from laicai.execution.models import SimulationAccount
from laicai.market import experiment_views as views
from laicai.market.models import Instrument
from laicai.research.strategies.models import StrategyRelease, StrategyReleaseVisibility

INSTRUMENT = "TEST:COMPARISON"
ACCOUNT = "11111111-1111-1111-1111-111111111111"
RELEASE = "22222222-2222-2222-2222-222222222222"
BENCHMARK = "33333333-3333-3333-3333-333333333333"
PAIR = "a" * 64


class Store:
    def __init__(self):
        self.url = SimpleNamespace(host="localhost", port=15432, database="laicai_test_projection")
        self.actual, self.oid = self.url.database, 123
        self.objects, self.queries = {}, []
        self.accounts, self.reports, self.pair = [], [], None

    def get_bind(self):
        return SimpleNamespace(engine=SimpleNamespace(url=self.url))

    def get(self, model, identifier, **options):
        assert not options or options == {"populate_existing": True}
        return self.objects.get((model, identifier))

    def scalar(self, statement):
        sql = str(statement)
        self.queries.append(sql)
        assert "FOR UPDATE" not in sql and "pg_advisory" not in sql
        if sql == "SELECT current_database()":
            return self.actual
        if sql == "SELECT oid FROM pg_database WHERE datname = current_database()":
            return self.oid
        assert statement.column_descriptions[0]["entity"] is SimulationBenchmarkPair
        return self.pair

    def scalars(self, statement):
        sql, params = str(statement), statement.compile().params
        self.queries.append(sql)
        assert "FOR UPDATE" not in sql and "pg_advisory" not in sql
        model = statement.column_descriptions[0]["entity"]
        if model is SimulationAccount:
            rows = [
                row
                for row in self.accounts
                if row.instrument_id == params["instrument_id_1"]
                and row.data_mode == params["data_mode_1"]
                and row.role == params["role_1"]
            ]
            return sorted(rows, key=lambda row: (row.created_at, row.id), reverse=True)
        assert model is SimulationComparisonReport
        return sorted(
            (row for row in self.reports if row.pair_id == params["pair_id_1"]),
            key=lambda row: row.sequence,
            reverse=True,
        )


def opening(
    store,
    *,
    identifier=ACCOUNT,
    release_id=RELEASE,
    instrument=INSTRUMENT,
    role="strategy",
    archived=False,
    release_archived=False,
    at=CREATED,
    version=1,
    mode="fixture",
    name=None,
):
    config = {
        "name": f"Original {version}",
        "algorithm_id": "price-momentum",
        "instrument_ids": [instrument],
    }
    release = SimpleNamespace(
        id=release_id,
        config=config,
        config_hash=accounts.config_digest(config),
        code_hash="b" * 64,
        version=version,
        published_at=at - timedelta(seconds=1),
    )
    binding = {
        "name": config["name"] if name is None else name,
        "data_mode": mode,
        "subject": {
            "id": instrument,
            "venue": instrument.split(":", 1)[0],
            "currency": "CNY",
            "timezone": "UTC",
            "data_mode": mode,
        },
        "role": role,
        "release_id": release_id,
        "instrument_id": instrument,
        "currency": "CNY",
        "initial_cash": "100000",
        "created_at": replay.encode(at),
        "config": config,
        "config_hash": release.config_hash,
        "strategy_code_hash": release.code_hash,
        "pair_id": None,
        "benchmark": {"kind": "buy_and_hold", "status": "not_configured"},
    }
    row = SimpleNamespace(
        id=identifier,
        release_id=release_id,
        instrument_id=instrument,
        role=role,
        data_mode=mode,
        currency="CNY",
        initial_cash=Decimal("100000"),
        created_at=at,
        archived=archived,
        binding=binding,
        binding_hash=replay.digest(binding),
        revision=7,
        state_hash="c" * 64,
    )
    store.objects[StrategyRelease, release_id] = release
    store.objects[StrategyReleaseVisibility, release_id] = SimpleNamespace(
        archived=release_archived
    )
    store.objects[SimulationAccount, identifier] = row
    store.accounts.append(row)
    return row


@pytest.fixture
def store(monkeypatch):
    item = Store()
    item.objects[Instrument, INSTRUMENT] = SimpleNamespace(
        id=INSTRUMENT,
        name="Synthetic",
        currency="CNY",
        venue="TEST",
        symbol="COMPARISON",
        verification_status="fixture",
        timezone="UTC",
    )
    forbidden = Mock(side_effect=AssertionError("A readonly projection cannot lock or produce"))
    monkeypatch.setattr(accounts, "_row", forbidden)
    monkeypatch.setattr(views.comparison_service, "lock_pair", forbidden)
    monkeypatch.setattr(views.comparison_service, "history", forbidden)
    monkeypatch.setattr(views.comparison_service, "detail", forbidden)
    return item


def args(**changes):
    return {"instrument_id": INSTRUMENT, "scope": "fixture", **changes}


def selected(monkeypatch, store, *, pair=True, status="ready", current_id="d" * 64):
    row = opening(store)
    monkeypatch.setattr(accounts, "_reconstruct", Mock(return_value=(object(), [], False)))
    if pair:
        benchmark = opening(store, identifier=BENCHMARK, role="benchmark")
        store.pair = SimpleNamespace(
            id=PAIR, strategy_account_id=ACCOUNT, benchmark_account_id=BENCHMARK
        )
        monkeypatch.setattr(views.benchmark_service, "verify_pair", Mock())
        monkeypatch.setattr(
            views.comparison_service, "_current_selection", Mock(return_value=(status, current_id))
        )
        assert benchmark.id != row.id
    verify = Mock(side_effect=lambda _s, _p, _r, _f, report: report.payload)
    monkeypatch.setattr(views.comparison_service, "verify_report", verify)
    return row, verify


def saved_report(store, identifier="d" * 64, sequence=1, *, gap=False, pair_id=PAIR):
    inputs = fixture_input()
    add_point(
        inputs,
        strategy={"equity": "110000", "fees": "20"},
        benchmark={"equity": "120000", "fees": "40"},
    )
    point = add_point(
        inputs,
        FIRST + timedelta(days=1),
        strategy={"equity": "88000", "fees": "30"},
        benchmark={"equity": "108000", "fees": "60"},
    )
    if gap:
        point["benchmark"] = None
    payload = {
        **comparison.evaluate(inputs),
        "report_id": identifier,
        "known_at": replay.encode(FIRST + timedelta(days=2)),
        "published_at": replay.encode(FIRST + timedelta(days=2, seconds=1)),
    }
    row = SimpleNamespace(
        id=identifier,
        sequence=sequence,
        pair_id=pair_id,
        input_hash="e" * 64,
        payload_hash=replay.digest(payload),
        manifest_hash="f" * 64,
        start_at=CREATED,
        end_at=FIRST + timedelta(days=1),
        known_at=FIRST + timedelta(days=2),
        recorded_at=FIRST + timedelta(days=2, seconds=1),
        status=payload["status"],
        payload=payload,
    )
    store.objects[SimulationComparisonReport, identifier] = row
    store.reports.append(row)
    return row


def error(code, action, status=None):
    with pytest.raises(accounts.AccountConflict) as caught:
        action()
    assert caught.value.code == code
    if status:
        assert caught.value.status == status


def test_directory_is_complete_across_pages_and_hides_both_archive_types_and_benchmark(store):
    for index in range(47):
        opening(
            store,
            identifier=f"{index:08d}-1111-1111-1111-111111111111",
            release_id=f"{index:08d}-2222-2222-2222-222222222222",
            at=CREATED + timedelta(seconds=index),
            version=index + 1,
        )
    opening(store, identifier="hidden-benchmark", role="benchmark")
    opening(store, identifier="archived-account", archived=True)
    opening(store, identifier="archived-release", release_id="archived", release_archived=True)
    pages, ids, context, cursor = [], [], None, None
    while True:
        page = views.directory(store, **args(limit=20, context=context, cursor=cursor))
        pages.append(page)
        ids.extend(item["account_id"] for item in page["items"])
        context, cursor = page["context"], page["next_cursor"]
        if cursor is None:
            break
    assert [len(page["items"]) for page in pages] == [20, 20, 7]
    assert len(ids) == len(set(ids)) == 47
    assert all(page["total_count"] == 47 and page["context"] == context for page in pages)
    assert pages[0]["items"][0]["release"]["version"] == 47
    assert pages[0]["simulation_enabled"] is False
    assert views.directory(store, **args(include_archived=True))["total_count"] == 49


@pytest.mark.parametrize(
    "change", ["opening", "account_archive", "release_archive", "database_oid"]
)
def test_membership_or_actual_storage_changes_invalidate_fixed_pages(store, change):
    row = opening(store)
    page = views.directory(store, **args(limit=1))
    if change == "opening":
        opening(store, identifier="new", release_id="new")
    elif change == "account_archive":
        row.archived = True
    elif change == "release_archive":
        store.objects[StrategyReleaseVisibility, RELEASE].archived = True
    else:
        store.oid += 1
    error(
        "INVALID_MARKET_EXPERIMENT_CONTEXT"
        if change == "database_oid"
        else "MARKET_EXPERIMENT_CONTEXT_CHANGED",
        lambda: views.directory(store, **args(limit=1, context=page["context"])),
    )


@pytest.mark.parametrize("actual", ["laicai_daily", "laicai_testing", "contest"])
def test_even_empty_fixture_directory_checks_actual_test_database(store, actual):
    store.actual = store.url.database = actual
    error("FIXTURE_TEST_DATABASE_REQUIRED", lambda: views.directory(store, **args()), 403)


def test_configured_and_connected_storage_mismatch_is_not_empty_success(store):
    store.actual = "laicai_daily"
    error("DATABASE_IDENTITY_MISMATCH", lambda: views.directory(store, **args()), 503)


@pytest.mark.parametrize(
    "change", ["binding_hash", "frozen_config", "currency", "multi_instrument"]
)
def test_directory_does_not_list_broken_frozen_selection(store, change):
    row = opening(store)
    if change == "binding_hash":
        row.binding_hash = "0" * 64
    elif change == "frozen_config":
        store.objects[StrategyRelease, RELEASE].config_hash = "0" * 64
    elif change == "currency":
        row.currency = "USD"
    else:
        row.binding["config"]["instrument_ids"].append("TEST:OTHER")
    with pytest.raises(accounts.AccountConflict):
        views.directory(store, **args())


def test_no_pair_is_explicit_not_configured_with_no_zero_metrics(monkeypatch, store):
    selected(monkeypatch, store, pair=False)
    result = views.summary(store, ACCOUNT, **args(release_id=RELEASE))
    assert result["current_status"] == "not_configured" and result["pair_id"] is None
    assert result["report"] is result["current_report_id"] is None
    assert result["missing_reason"] == "BENCHMARK_NOT_CONFIGURED"
    assert result["max_drawdown"] == {
        "basis": "selected_report_points",
        "strategy": None,
        "benchmark": None,
        "reasons": ["REPORT_UNAVAILABLE"],
    }
    assert views.reports(store, ACCOUNT, **args(release_id=RELEASE))["items"] == []


def real_identity(store):
    instrument = "XSHG:510300"
    store.objects[Instrument, instrument] = SimpleNamespace(
        id=instrument,
        name="Verified identity only",
        currency="CNY",
        venue="XSHG",
        symbol="510300",
        verification_status="verified",
        timezone="UTC",
        capabilities={"simulation": {"status": "disabled"}},
    )
    return instrument


def test_matching_real_stored_account_is_readable_without_granting_creation(monkeypatch, store):
    instrument = real_identity(store)
    row = opening(store, instrument=instrument, mode="real", name="My independent experiment")
    reconstruct = Mock(return_value=(object(), [], False))
    monkeypatch.setattr(accounts, "_reconstruct", reconstruct)
    result = views.summary(
        store, row.id, instrument_id=instrument, scope="real", release_id=RELEASE
    )
    assert result["scope"] == result["account"]["scope"] == "real"
    assert result["current_status"] == "not_configured"
    assert result["report"] is None and result["pair_id"] is None
    directory = views.directory(store, instrument_id=instrument, scope="real")
    assert directory["items"][0]["account_id"] == row.id
    assert directory["simulation_enabled"] is False
    assert (
        views.reports(store, row.id, instrument_id=instrument, scope="real", release_id=RELEASE)[
            "items"
        ]
        == []
    )
    assert reconstruct.call_count == 2
    assert store.objects[Instrument, instrument].capabilities["simulation"]["status"] == "disabled"


def test_independent_name_is_original_binding_not_the_released_strategy_name(monkeypatch, store):
    row = opening(store, name="独立本金与费用实验")
    monkeypatch.setattr(accounts, "_reconstruct", Mock(return_value=(object(), [], False)))
    before = deepcopy(row.binding)
    directory = views.directory(store, **args())
    summary = views.summary(store, ACCOUNT, **args(release_id=RELEASE))
    assert directory["items"][0]["name"] == summary["account"]["name"] == row.binding["name"]
    assert row.binding["name"] != store.objects[StrategyRelease, RELEASE].config["name"]
    assert row.binding == before


@pytest.mark.parametrize("scope", ["fixture", "real"])
def test_stored_account_cannot_cross_fixture_and_real_scope(monkeypatch, store, scope):
    instrument = real_identity(store)
    row = opening(store) if scope == "real" else opening(store, instrument=instrument, mode="real")
    forbidden = Mock(side_effect=AssertionError("Cross-mode finance must not replay"))
    monkeypatch.setattr(accounts, "_reconstruct", forbidden)
    requested = instrument if scope == "real" else INSTRUMENT
    error(
        "ACCOUNT_SCOPE_MISMATCH" if scope == "real" else "FIXTURE_TEST_DATABASE_REQUIRED",
        lambda: views.summary(
            store,
            row.id,
            instrument_id=requested,
            scope=scope,
            release_id=RELEASE,
        ),
        403,
    )
    forbidden.assert_not_called()


@pytest.mark.parametrize("change", ["missing_name", "invalid_name", "subject", "mode"])
def test_directory_rejects_invalid_v8_binding_without_a_legacy_name_fallback(store, change):
    row = opening(store)
    if change == "missing_name":
        del row.binding["name"]
    elif change == "invalid_name":
        row.binding["name"] = " hidden "
    elif change == "subject":
        row.binding["subject"]["id"] = "TEST:OTHER"
    else:
        row.binding["data_mode"] = "real"
    row.binding_hash = replay.digest(row.binding)
    error("FROZEN_BINDING_MISMATCH", lambda: views.directory(store, **args()))


@pytest.mark.parametrize("status", ["waiting", "pending", "blocked"])
def test_noncurrent_state_never_borrows_last_good_but_explicit_history_can_display(
    monkeypatch, store, status
):
    _, verify = selected(monkeypatch, store, status=status, current_id=None)
    historical = saved_report(store)
    current = views.summary(store, ACCOUNT, **args(release_id=RELEASE))
    assert current["report"] is None
    assert (
        current["current_status"] == status
        and current["missing_reason"] == f"COMPARISON_{status.upper()}"
    )
    verify.assert_not_called()
    fixed = views.summary(store, ACCOUNT, **args(release_id=RELEASE, report_id=historical.id))
    assert fixed["current_status"] == status and fixed["current_report_id"] is None
    assert fixed["report"] is historical.payload and fixed["report_selection"] == "fixed"
    assert fixed["missing_reason"] is None


def test_current_is_not_newest_and_all_values_remain_one_frozen_report(monkeypatch, store):
    _, verify = selected(monkeypatch, store)
    current = saved_report(store)
    saved_report(store, "1" * 64, 2, gap=True)
    original = deepcopy(current.payload)
    result = views.summary(store, ACCOUNT, **args(release_id=RELEASE))
    assert result["report"] is current.payload
    assert result["current_report_id"] == current.id and result["current_status"] == "ready"
    assert result["max_drawdown"]["strategy"] == "0.2"
    assert result["max_drawdown"]["benchmark"] == "0.1"
    assert result["report"]["summary"]["strategy"]["period_fees"] == "30"
    assert current.payload == original and verify.call_count == 1


def test_exact_range_fees_and_drawdown_use_same_selected_saved_points(monkeypatch, store):
    selected(monkeypatch, store)
    report = saved_report(store)
    result = views.summary(
        store,
        ACCOUNT,
        **args(
            release_id=RELEASE,
            report_id=report.id,
            start_at=replay.encode(FIRST),
            end_at=replay.encode(FIRST + timedelta(days=1)),
        ),
    )
    assert result["report"]["summary"]["strategy"]["period_fees"] == "10"
    assert result["report"]["summary"]["strategy"]["cumulative_fees"] == "30"
    assert result["report"]["summary"]["strategy"]["period_return"] == "-0.2"
    assert result["report"]["summary"]["strategy"]["cumulative_return"] == "-0.12"
    assert result["max_drawdown"]["strategy"] == "0.2"
    same = views.summary(
        store,
        ACCOUNT,
        **args(
            release_id=RELEASE,
            report_id=report.id,
            start_at=replay.encode(FIRST),
            end_at=replay.encode(FIRST),
        ),
    )
    assert same["max_drawdown"]["strategy"] == "0"
    assert same["report"]["summary"]["strategy"]["period_fees"] == "0"


@pytest.mark.parametrize(
    "start,end",
    [
        (FIRST + timedelta(microseconds=1), FIRST + timedelta(days=1)),
        (FIRST + timedelta(days=1), FIRST),
    ],
)
def test_nonexistent_microsecond_or_reversed_endpoints_fail_not_round(
    monkeypatch, store, start, end
):
    selected(monkeypatch, store)
    report = saved_report(store)
    error(
        "COMPARISON_RANGE_ENDPOINT_INVALID",
        lambda: views.summary(
            store,
            ACCOUNT,
            **args(
                release_id=RELEASE,
                report_id=report.id,
                start_at=replay.encode(start),
                end_at=replay.encode(end),
            ),
        ),
        422,
    )


def test_incomplete_selected_report_has_no_drawdown_even_with_complete_endpoints(
    monkeypatch, store
):
    selected(monkeypatch, store, status="incomplete")
    saved_report(store, gap=True)
    result = views.summary(store, ACCOUNT, **args(release_id=RELEASE))
    assert result["max_drawdown"]["strategy"] is result["max_drawdown"]["benchmark"] is None
    assert result["max_drawdown"]["reasons"] == ["REPORT_POINTS_INCOMPLETE"]


@pytest.mark.parametrize(
    "status,current",
    [("ready", None), ("incomplete", None), ("blocked", "d" * 64), ("ready", "f" * 64)],
)
def test_invalid_current_reference_cannot_be_rescued_by_history(
    monkeypatch, store, status, current
):
    selected(monkeypatch, store, status=status, current_id=current)
    fixed = saved_report(store)
    error(
        "COMPARISON_JOB_REFERENCE_INVALID",
        lambda: views.summary(store, ACCOUNT, **args(release_id=RELEASE, report_id=fixed.id)),
    )


@pytest.mark.parametrize(
    "change,code,status",
    [
        ("release", "MARKET_EXPERIMENT_SELECTION_MISMATCH", 403),
        ("scope", "ACCOUNT_SCOPE_MISMATCH", 403),
        ("benchmark", "BENCHMARK_ACCOUNT_READ_ONLY", 403),
        ("archive", "MARKET_EXPERIMENT_ARCHIVED", 403),
    ],
)
def test_selected_scope_release_role_and_archive_fail_closed(
    monkeypatch, store, change, code, status
):
    row, _ = selected(monkeypatch, store, pair=False)
    release_id = RELEASE
    if change == "release":
        release_id = "wrong"
    elif change == "scope":
        row.data_mode = "real"
    elif change == "benchmark":
        row.role = "benchmark"
    else:
        row.archived = True
    error(code, lambda: views.summary(store, ACCOUNT, **args(release_id=release_id)), status)


def test_report_catalog_is_exhaustive_fixed_and_does_not_rank_returns(monkeypatch, store):
    selected(monkeypatch, store)
    for index in range(43):
        saved_report(store, f"{index:064x}", index + 1, gap=index % 2 == 0)
    first = views.reports(store, ACCOUNT, **args(release_id=RELEASE))
    second = views.reports(
        store,
        ACCOUNT,
        **args(release_id=RELEASE, context=first["context"], cursor=first["next_cursor"]),
    )
    last = views.reports(
        store,
        ACCOUNT,
        **args(release_id=RELEASE, context=second["context"], cursor=second["next_cursor"]),
    )
    assert [len(item["items"]) for item in (first, second, last)] == [20, 20, 3]
    assert first["items"][0]["report_id"] == f"{42:064x}"
    assert set(first["items"][0]) == {
        "report_id",
        "start_at",
        "end_at",
        "known_at",
        "published_at",
        "status",
    }
    saved_report(store, "f" * 64, 100)
    error(
        "MARKET_EXPERIMENT_CONTEXT_CHANGED",
        lambda: views.reports(
            store,
            ACCOUNT,
            **args(release_id=RELEASE, context=first["context"], cursor=first["next_cursor"]),
        ),
    )


def test_drawdown_zero_is_real_and_ambient_decimal_context_does_not_change_it():
    report = {
        "status": "complete",
        "points": [
            {"comparable": True, "strategy": {"nav": value}, "benchmark": {"nav": value}}
            for value in ["1", "3", "1", "0"]
        ],
    }
    assert views.max_drawdown(report)["strategy"] == "1"
    report["points"].pop()
    expected = views.max_drawdown(report)
    with localcontext() as context:
        context.prec = 2
        context.traps[Inexact] = True
        assert views.max_drawdown(report) == expected
    report["points"][0]["strategy"]["nav"] = "0"
    assert views.max_drawdown(report)["reasons"] == ["REPORT_INITIAL_NAV_INVALID"]


@pytest.mark.parametrize("value", ["NaN", "Infinity", "-1", "1e3", 1.2, True])
def test_corrupt_drawdown_values_are_not_missing_or_zero(value):
    report = {
        "status": "complete",
        "points": [{"comparable": True, "strategy": {"nav": value}, "benchmark": {"nav": "1"}}],
    }
    error("COMPARISON_REPORT_INVALID", lambda: views.max_drawdown(report))


@pytest.mark.parametrize("change", ["scope", "subject", "archive_filter", "limit", "kind"])
def test_pagination_context_cannot_cross_selection_or_contract(store, change):
    opening(store)
    first = views.directory(store, **args())
    identity = {"scope": "fixture", "instrument_id": INSTRUMENT, "include_archived": False}
    database = views.storage_identity(store)
    kind, limit = "directory", 20
    if change == "scope":
        identity["scope"] = "real"
    elif change == "subject":
        identity["instrument_id"] = "TEST:OTHER"
    elif change == "archive_filter":
        identity["include_archived"] = True
    elif change == "kind":
        kind = "reports"
    else:
        limit = 1
    error(
        "INVALID_MARKET_EXPERIMENT_CONTEXT",
        lambda: views._page(
            first["items"],
            database=database,
            kind=kind,
            identity=identity,
            limit=limit,
            context=first["context"],
        ),
        422,
    )


@pytest.mark.parametrize("cursor", ["", "latest", "e30", "bad:token"])
def test_invalid_cursor_never_selects_other_page(store, cursor):
    opening(store)
    first = views.directory(store, **args())
    error(
        "INVALID_MARKET_EXPERIMENT_CURSOR",
        lambda: views.directory(store, **args(context=first["context"], cursor=cursor)),
        422,
    )


def test_original_release_and_account_archive_can_be_explicitly_selected(monkeypatch, store):
    row, _ = selected(monkeypatch, store, pair=False)
    row.archived = True
    store.objects[StrategyReleaseVisibility, RELEASE].archived = True
    result = views.summary(store, ACCOUNT, **args(release_id=RELEASE, include_archived=True))
    assert result["account"]["archived"] is result["account"]["release_archived"] is True
    assert result["account"]["release"]["id"] == RELEASE


@pytest.mark.parametrize("target", ["missing", "foreign"])
def test_explicit_report_is_exact_and_never_latest_fallback(monkeypatch, store, target):
    selected(monkeypatch, store)
    saved_report(store)
    requested = "f" * 64
    if target == "foreign":
        saved_report(store, requested, 2, pair_id="0" * 64)
    error(
        "COMPARISON_REPORT_NOT_FOUND",
        lambda: views.summary(store, ACCOUNT, **args(release_id=RELEASE, report_id=requested)),
        404,
    )


def test_missing_registered_fixture_identity_is_not_created_as_empty_directory(store):
    del store.objects[Instrument, INSTRUMENT]
    error("INSTRUMENT_NOT_FOUND", lambda: views.directory(store, **args()), 404)


def test_real_directory_is_empty_verified_and_never_grants_financial_creation(store):
    instrument = "XSHG:510300"
    store.objects[Instrument, instrument] = SimpleNamespace(
        id=instrument,
        name="Candidate",
        currency="CNY",
        venue="XSHG",
        symbol="510300",
        verification_status="unverified",
        timezone="Asia/Shanghai",
    )
    result = views.directory(store, instrument_id=instrument, scope="real")
    assert result["items"] == [] and result["scope"] == "real"
    assert result["simulation_enabled"] is False


def test_actual_current_selection_with_valuation_refresh_withdraws_current_report(
    monkeypatch, store
):
    # Exercise the real selector rather than replacing pending with a mocked result.
    from laicai.execution.comparison_models import SimulationComparisonJob
    from laicai.execution.valuation_models import SimulationValuationJob

    original = views.comparison_service._current_selection
    selected(monkeypatch, store)
    monkeypatch.setattr(views.comparison_service, "_current_selection", original)
    report = saved_report(store)
    checked = FIRST + timedelta(days=2, seconds=2)
    job = SimpleNamespace(
        status="ready",
        last_report_id=report.id,
        last_strategy_revision=7,
        last_benchmark_revision=7,
        last_strategy_valuation_sequence=8,
        last_benchmark_valuation_sequence=8,
        last_checked_at=checked,
    )
    store.objects[SimulationComparisonJob, PAIR] = job
    monkeypatch.setattr(
        views.comparison_service, "watermarks", lambda _s, _r: {"strategy": 8, "benchmark": 8}
    )
    assert (
        views.summary(store, ACCOUNT, **args(release_id=RELEASE))["report"]["report_id"]
        == report.id
    )
    store.objects[SimulationValuationJob, ACCOUNT] = SimpleNamespace(
        last_checked_at=checked + timedelta(microseconds=1)
    )
    pending = views.summary(store, ACCOUNT, **args(release_id=RELEASE))
    assert pending["report"] is pending["current_report_id"] is None
    assert pending["current_status"] == "pending"


def test_context_boolean_is_not_an_integer_alias(store):
    opening(store)
    first = views.directory(store, **args())
    decoded = views.account_views._list_decode(first["context"], "bad")
    decoded["identity"]["include_archived"] = 0
    forged = views.account_views._list_encode(decoded)
    error(
        "INVALID_MARKET_EXPERIMENT_CONTEXT",
        lambda: views.directory(store, **args(context=forged)),
        422,
    )
