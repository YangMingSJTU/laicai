"""Pure scan-boundary and Worker wiring regressions; no running services."""

import asyncio
import threading
from contextlib import asynccontextmanager
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from laicai import worker
from laicai.platform import safe_logging
from laicai.platform import worker_scans as module
from laicai.platform.scan_records import (
    COVERAGE,
    PROFILE_KEY,
    Profile,
    ScanRecord,
    decode_profile,
    decode_record,
    encode_profile,
    encode_record,
    metadata_key,
)
from laicai.platform.worker_guard import WorkerRejected

NOW = datetime(2026, 10, 16, 8, tzinfo=UTC)


@pytest.fixture(autouse=True)
def preserve_test_logging(monkeypatch):
    # Safe bootstrap has separate real-sink tests; keep caplog and hooks intact.
    monkeypatch.setattr(safe_logging, "configure_safe_logging", lambda: None)


class Connection:
    def __init__(self, engine):
        self.engine = engine

    def __enter__(self):
        self.before = deepcopy(self.engine.values)
        self.engine.events.append("begin")
        return self

    def __exit__(self, error, *_):
        if error:
            self.engine.values = self.before
            self.engine.events.append("rollback")
        else:
            self.engine.events.append("commit")

    def execute(self, statement, params):
        sql = str(statement)
        self.engine.calls.append((sql, deepcopy(params)))
        if self.engine.fail and self.engine.fail(sql, params):
            raise RuntimeError("postgresql://SECRET@private-host/raw")
        if sql.startswith("SELECT"):
            assert "WHERE key = ANY(:keys)" in sql and "FOR UPDATE" in sql
            return SimpleNamespace(
                all=lambda: [
                    (key, self.engine.values[key])
                    for key in params["keys"]
                    if key in self.engine.values
                ]
            )
        if sql.startswith("INSERT"):
            self.engine.values[params["key"]] = params["value"]
            return SimpleNamespace(rowcount=1)
        assert sql.startswith("UPDATE")
        matches = (
            self.engine.values.get(PROFILE_KEY) == params["profile"]
            and self.engine.values.get(params["key"]) == params["previous"]
        )
        if matches:
            self.engine.values[params["key"]] = params["value"]
        return SimpleNamespace(rowcount=int(matches))


class Engine:
    def __init__(self, database="laicai_test_scans"):
        self.url = SimpleNamespace(database=database)
        self.values = {}
        self.calls = []
        self.events = []
        self.fail = None

    def begin(self):
        return Connection(self)


class Presence:
    def __init__(self, engine):
        self.database = engine.url.database
        self.calls = 0
        self.reject_at = None
        self.events = engine.events

    def assert_owned(self):
        self.calls += 1
        self.events.append("owned")
        if self.calls == self.reject_at:
            raise WorkerRejected("WORKER_PRESENCE_LOST")

    def __enter__(self):
        self.events.append("presence")
        return self

    def close(self):
        self.events.append("presence_close")


@pytest.fixture
def setup():
    engine = Engine()
    presence = Presence(engine)
    moments = []

    def clock():
        value = NOW + timedelta(microseconds=len(moments))
        moments.append(value)
        return value

    def guard(engine, *, research_only):
        engine.events.append(("guard", research_only))

    def make(**options):
        return module.WorkerScans(
            engine,
            presence,
            research_only=options.pop("research_only", False),
            market_enabled=options.pop("market_enabled", True),
            disclosures_enabled=options.pop("disclosures_enabled", True),
            profiles_enabled=options.pop("profiles_enabled", True),
            fund_cash_sources_enabled=options.pop("fund_cash_sources_enabled", True),
            stock_profiles_enabled=options.pop("stock_profiles_enabled", True),
            stock_daily_enabled=options.pop("stock_daily_enabled", True),
            clock=options.pop("clock", clock),
            guard=options.pop("guard", guard),
            run_id=options.pop("run_id", "a" * 32),
            **options,
        )

    calls = []

    def producer(key):
        def call():
            calls.append(key)
            return 0

        return call

    producers = {key: producer(key) for key in COVERAGE}
    return SimpleNamespace(
        engine=engine, presence=presence, make=make, producers=producers, calls=calls
    )


def records(setup):
    return {key: decode_record(setup.engine.values[metadata_key(key)]) for key in COVERAGE}


def test_full_cycle_guard_first_atomic_profile_and_original_business_order(setup):
    profile = setup.make().run_cycle(setup.producers)
    assert setup.engine.events[0] == ("guard", False)
    assert setup.calls == list(module.ORDER)
    assert len(setup.engine.values) == 16
    assert decode_profile(setup.engine.values[PROFILE_KEY]) == profile
    assert all(record.phase == "returned" for record in records(setup).values())
    assert all(
        record.run_id == profile.run_id and record.cycle == 1 for record in records(setup).values()
    )
    assert all(
        profile.started_at <= record.started_at <= record.finished_at
        for record in records(setup).values()
    )
    first_commit = setup.engine.events.index("commit")
    assert setup.engine.events[:first_commit].count("begin") == 1
    assert [params["key"] for _, params in setup.engine.calls[1:17]] == [
        PROFILE_KEY,
        *(metadata_key(key) for key in COVERAGE),
    ]
    assert all(len(value) <= 128 for value in setup.engine.values.values())


@pytest.mark.parametrize("mode", [False, True])
@pytest.mark.parametrize(
    "database", ["laicai_preview", "laicai_contest", "test", "laicai_TEST_scans"]
)
def test_only_full_policy_calls_financial_producers_in_test_or_normal_database(
    setup, mode, database
):
    setup.engine.url.database = setup.presence.database = database
    profile = setup.make(research_only=mode).run_cycle(setup.producers)
    enabled = not mode
    assert profile.fixture_database is ("test" in database.lower().split("_"))
    for key in module.FINANCIAL:
        assert records(setup)[key].phase == ("returned" if enabled else "skipped")
        assert (key in setup.calls) is enabled


@pytest.mark.parametrize("research_only", [False, True])
def test_normal_database_does_not_change_financial_call_order_or_skip_research_only(
    setup, research_only
):
    setup.engine.url.database = setup.presence.database = "laicai_normal"
    profile = setup.make(research_only=research_only).run_cycle(setup.producers)
    assert profile.fixture_database is False
    assert setup.calls == [
        key for key in module.ORDER if not research_only or key not in module.FINANCIAL
    ]
    assert len(module.FINANCIAL) == 5
    assert len(setup.calls) == (10 if research_only else 15)


def test_actual_database_mismatch_is_fatal_before_any_metadata_or_producer(setup):
    setup.presence.database = "laicai_other_target"
    with pytest.raises(WorkerRejected, match="^WORKER_DATABASE_IDENTITY_MISMATCH$"):
        setup.make().run_cycle(setup.producers)
    assert not setup.calls and not setup.engine.values and not setup.engine.calls


def test_new_generation_writes_shared_financial_records_and_preserves_old_fixture_keys(setup):
    old = {
        f"worker_scan.v5.fixture.{key}": encode_record(
            ScanRecord(
                "b" * 32, 7, "returned", NOW - timedelta(seconds=2), NOW - timedelta(seconds=1)
            )
        )
        for key in module.FINANCIAL
    }
    setup.engine.values.update(old)
    setup.engine.url.database = setup.presence.database = "laicai_normal"
    profile = setup.make().run_cycle(setup.producers)
    assert {key: setup.engine.values[key] for key in old} == old
    for key in module.FINANCIAL:
        assert metadata_key(key) == f"worker_scan.v5.shared.{key}"
        assert records(setup)[key].run_id == profile.run_id
        assert records(setup)[key].phase == "returned"


@pytest.mark.parametrize("market", [False, True])
@pytest.mark.parametrize("disclosures", [False, True])
@pytest.mark.parametrize("profiles", [False, True])
@pytest.mark.parametrize("stock_profiles", [False, True])
@pytest.mark.parametrize("stock_daily", [False, True])
def test_disabled_producers_not_called_and_old_green_replaced(
    setup, market, disclosures, profiles, stock_profiles, stock_daily
):
    setup.make().run_cycle(setup.producers)
    setup.calls.clear()
    profile = setup.make(
        market_enabled=market,
        disclosures_enabled=disclosures,
        profiles_enabled=profiles,
        fund_cash_sources_enabled=False,
        stock_profiles_enabled=stock_profiles,
        stock_daily_enabled=stock_daily,
        run_id="b" * 32,
    ).run_cycle(setup.producers)
    for key, enabled in [
        ("market_collection", market),
        ("fund_distributions", disclosures),
        ("fund_profiles", profiles),
        ("stock_profiles", stock_profiles),
        ("stock_daily", stock_daily),
    ]:
        record = records(setup)[key]
        assert record.phase == ("returned" if enabled else "disabled")
        assert record.run_id == profile.run_id
        assert (key in setup.calls) is enabled
        if not enabled:
            assert record.started_at is None and record.finished_at is None


@pytest.mark.parametrize(
    "kind",
    ["old_eleven", "old_twelve", "old_thirteen", "old_fourteen", "extra", "noncallable", "notdict"],
)
def test_incomplete_or_ambiguous_producers_refused_before_any_generation_or_call(setup, kind):
    producers = dict(setup.producers)
    if kind == "old_eleven":
        producers.pop("fund_profiles")
        producers.pop("stock_profiles")
        producers.pop("stock_daily")
    elif kind == "old_twelve":
        producers.pop("stock_profiles")
        producers.pop("stock_daily")
    elif kind == "old_thirteen":
        producers.pop("stock_daily")
    elif kind == "old_fourteen":
        producers.pop("fund_cash_sources")
    elif kind == "extra":
        producers["unknown"] = lambda: 0
    elif kind == "noncallable":
        producers["fund_profiles"] = None
    else:
        producers = list(producers.items())
    with pytest.raises(WorkerRejected, match="^WORKER_SCAN_PRODUCERS_INVALID$"):
        setup.make().run_cycle(producers)
    assert not setup.calls and not setup.engine.calls and not setup.engine.values


@pytest.mark.parametrize(
    "field",
    [
        "market_enabled",
        "disclosures_enabled",
        "profiles_enabled",
        "fund_cash_sources_enabled",
        "stock_profiles_enabled",
        "stock_daily_enabled",
    ],
)
@pytest.mark.parametrize("value", [0, 1, "true", None])
def test_policy_flags_are_strict_and_cannot_create_a_false_green_cycle(setup, field, value):
    with pytest.raises(WorkerRejected, match="^WORKER_SCAN_RECORD_INVALID$"):
        setup.make(**{field: value}).run_cycle(setup.producers)
    assert not setup.calls and not setup.engine.values


@pytest.mark.parametrize(
    "missing", ["fund_cash_sources_enabled", "stock_profiles_enabled", "stock_daily_enabled"]
)
def test_stock_policy_arguments_are_required_before_any_worker_activity(setup, missing):
    flags = {
        "research_only": True,
        "market_enabled": False,
        "disclosures_enabled": False,
        "profiles_enabled": False,
        "fund_cash_sources_enabled": False,
        "stock_profiles_enabled": False,
        "stock_daily_enabled": False,
    }
    flags.pop(missing)
    with pytest.raises(TypeError, match=missing):
        module.WorkerScans(
            setup.engine,
            setup.presence,
            **flags,
        )
    assert not setup.calls and not setup.engine.calls and not setup.engine.values


@pytest.mark.parametrize("key", module.ORDER)
def test_every_producer_exception_is_recorded_and_other_stages_continue(setup, key, caplog):
    def broken():
        setup.calls.append(key)
        raise RuntimeError("provider SECRET https://private-host/token")

    setup.producers[key] = broken
    setup.make().run_cycle(setup.producers)
    assert setup.calls == list(module.ORDER)
    assert records(setup)[key].phase == "raised"
    assert all(
        record.phase == "returned" for other, record in records(setup).items() if other != key
    )
    assert "SECRET" not in caplog.text and "private-host" not in caplog.text
    assert all("SECRET" not in value for value in setup.engine.values.values())


@pytest.mark.parametrize("key", sorted(module.FINANCIAL - {"order_confirmation"}))
def test_only_explicit_financial_dispatch_failure_counts_get_dispatch_errors(setup, key):
    setup.producers[key] = lambda: {"checked": 3, "failed": 1}
    setup.make().run_cycle(setup.producers)
    assert records(setup)[key].phase == "dispatch_errors"


@pytest.mark.parametrize(
    "result",
    [
        None,
        0,
        1,
        {"checked": 0, "failed": 0},
        {"checked": 2, "failed": 0},
        {"checked": 1, "failed": 2},
        {"checked": True, "failed": 1},
        {"checked": 1, "failed": 1, "raw": "SECRET"},
        {"blocked": 1},
        {"failed": 1},
    ],
)
def test_non_contract_or_zero_results_do_not_infer_business_status(setup, result):
    setup.producers = {key: lambda: result for key in COVERAGE}
    setup.make().run_cycle(setup.producers)
    assert all(record.phase == "returned" for record in records(setup).values())


@pytest.mark.parametrize("field", ["discovery_failed", "registration_failed"])
def test_market_research_structured_internal_failure_is_visible_not_raised(setup, field):
    result = {"requeued": 0, "discovery_failed": 0, "registration_failed": 0}
    result[field] = 1
    setup.producers["market_research"] = lambda: result
    setup.make().run_cycle(setup.producers)
    assert records(setup)["market_research"].phase == "dispatch_errors"


def test_other_producers_cannot_claim_dispatch_errors_from_similar_dict(setup):
    setup.producers = {key: lambda: {"checked": 1, "failed": 1} for key in COVERAGE}
    setup.make().run_cycle(setup.producers)
    for key, record in records(setup).items():
        assert record.phase == (
            "dispatch_errors" if key in module.FINANCIAL - {"order_confirmation"} else "returned"
        )


def test_cycles_increase_and_new_cycle_atomically_clears_previous_green(setup):
    scans = setup.make()
    scans.run_cycle(setup.producers)

    def inspect_first():
        current = records(setup)
        assert current[module.ORDER[0]].phase == "running"
        assert all(current[key].phase == "pending" for key in module.ORDER[1:])
        assert all(value.cycle == 2 for value in current.values())

    setup.producers[module.ORDER[0]] = inspect_first
    assert scans.run_cycle(setup.producers).cycle == 2


@pytest.mark.parametrize("change", ["profile", "record"])
def test_late_result_generation_or_predecessor_change_is_fatal(setup, change):
    def replaced():
        key = PROFILE_KEY if change == "profile" else metadata_key(module.ORDER[0])
        setup.engine.values[key] = "changed"

    setup.producers[module.ORDER[0]] = replaced
    with pytest.raises(WorkerRejected, match="^WORKER_SCAN_GENERATION_CHANGED$"):
        setup.make().run_cycle(setup.producers)
    assert decode_record(setup.engine.values[metadata_key(module.ORDER[-1])]).phase == "pending"


@pytest.mark.parametrize("same_run", [False, True])
def test_new_profile_cannot_regress_previously_recorded_wall_clock(setup, same_run):
    setup.engine.values[PROFILE_KEY] = encode_profile(
        Profile(
            "a" * 32 if same_run else "b" * 32,
            1,
            "full",
            True,
            True,
            True,
            False,
            True,
            False,
            True,
            NOW + timedelta(seconds=1),
        )
    )
    with pytest.raises(WorkerRejected, match="^WORKER_SCAN_CLOCK_REGRESSION$"):
        setup.make().run_cycle(setup.producers)
    assert not setup.calls and len(setup.engine.values) == 1


def test_same_run_cannot_replace_same_or_higher_cycle(setup):
    setup.engine.values[PROFILE_KEY] = encode_profile(
        Profile("a" * 32, 2, "full", True, True, True, False, True, False, True, NOW)
    )
    with pytest.raises(WorkerRejected, match="^WORKER_SCAN_GENERATION_CHANGED$"):
        setup.make().run_cycle(setup.producers)
    assert not setup.calls


def test_new_run_cannot_move_before_previous_generation_stage_finish(setup):
    setup.engine.values[PROFILE_KEY] = encode_profile(
        Profile(
            "b" * 32,
            7,
            "full",
            True,
            True,
            True,
            False,
            True,
            False,
            True,
            NOW - timedelta(seconds=2),
        )
    )
    setup.engine.values[metadata_key(COVERAGE[0])] = encode_record(
        ScanRecord("b" * 32, 7, "returned", NOW - timedelta(seconds=1), NOW + timedelta(seconds=1))
    )
    with pytest.raises(WorkerRejected, match="^WORKER_SCAN_CLOCK_REGRESSION$"):
        setup.make().run_cycle(setup.producers)
    assert not setup.calls and len(setup.engine.values) == 2


def test_malformed_previous_profile_can_be_repaired_only_by_live_owner(setup):
    setup.engine.values[PROFILE_KEY] = "SECRET invalid profile"
    setup.make().run_cycle(setup.producers)
    assert decode_profile(setup.engine.values[PROFILE_KEY]).cycle == 1
    assert len(setup.engine.values) == 16


def test_after_unpersisted_cycle_gap_next_cycle_can_resume_recording(setup):
    scans = setup.make()
    scans.run_cycle(setup.producers)
    setup.engine.fail = lambda sql, params: sql.startswith("INSERT")
    scans.run_cycle(setup.producers)
    assert decode_profile(setup.engine.values[PROFILE_KEY]).cycle == 1
    setup.engine.fail = None
    scans.run_cycle(setup.producers)
    assert decode_profile(setup.engine.values[PROFILE_KEY]).cycle == 3
    assert all(record.cycle == 3 for record in records(setup).values())


def test_profile_write_failure_is_atomic_does_not_manufacture_completion(setup, caplog):
    setup.engine.values = {"legacy": "unchanged"}
    setup.engine.fail = lambda sql, params: params.get("key") == metadata_key(COVERAGE[3])
    setup.make().run_cycle(setup.producers)
    assert setup.engine.values == {"legacy": "unchanged"}
    assert setup.calls == list(module.ORDER)
    assert not any(sql.startswith("UPDATE") for sql, _ in setup.engine.calls)
    assert "SECRET" not in caplog.text and "private-host" not in caplog.text


@pytest.mark.parametrize("phase,expected", [("running", "pending"), ("returned", "running")])
def test_phase_write_failure_preserves_unfinished_record_and_continues(setup, phase, expected):
    target = metadata_key(module.ORDER[0])
    setup.engine.fail = lambda sql, params: (
        sql.startswith("UPDATE")
        and params["key"] == target
        and decode_record(params["value"]).phase == phase
    )
    setup.make().run_cycle(setup.producers)
    assert records(setup)[module.ORDER[0]].phase == expected
    assert records(setup)[module.ORDER[-1]].phase == "returned"


def test_guard_failure_before_cycle_prevents_any_write_or_producer(setup):
    def rejected(*_, **__):
        raise WorkerRejected("WORKER_SCHEMA_UNSUPPORTED")

    with pytest.raises(WorkerRejected, match="^WORKER_SCHEMA_UNSUPPORTED$"):
        setup.make(guard=rejected).run_cycle(setup.producers)
    assert not setup.engine.calls and not setup.calls and not setup.presence.calls


def test_presence_failure_is_not_swallowed_as_recording_outage(setup):
    setup.presence.reject_at = 3
    with pytest.raises(WorkerRejected, match="^WORKER_PRESENCE_LOST$"):
        setup.make().run_cycle(setup.producers)
    assert not setup.calls and not setup.engine.values


@pytest.mark.parametrize("clock", [lambda: NOW.replace(tzinfo=None), lambda: "SECRET"])
def test_invalid_clock_is_fatal_before_metadata(setup, clock):
    with pytest.raises(WorkerRejected, match="^WORKER_SCAN_CLOCK_INVALID$"):
        setup.make(clock=clock).run_cycle(setup.producers)
    assert not setup.engine.calls and not setup.calls


def test_wall_clock_regression_during_call_stops_following_producers(setup):
    values = iter([NOW, NOW + timedelta(seconds=1), NOW])
    with pytest.raises(WorkerRejected, match="^WORKER_SCAN_CLOCK_REGRESSION$"):
        setup.make(clock=lambda: next(values)).run_cycle(setup.producers)
    assert setup.calls == [module.ORDER[0]]
    assert records(setup)[module.ORDER[0]].phase == "running"


def test_clock_exception_is_static_not_a_private_trace(setup):
    def broken():
        raise RuntimeError("postgresql://SECRET@private-host/raw")

    with pytest.raises(WorkerRejected, match="^WORKER_SCAN_CLOCK_INVALID$") as error:
        setup.make(clock=broken).run_cycle(setup.producers)
    assert error.value.__suppress_context__ and "SECRET" not in str(error.value)
    assert not setup.engine.calls and not setup.calls


@pytest.mark.parametrize("key", module.ORDER)
def test_worker_rejected_from_producer_remains_fatal_not_raised(setup, key):
    def broken():
        raise WorkerRejected("WORKER_PRESENCE_LOST")

    setup.producers[key] = broken
    with pytest.raises(WorkerRejected, match="^WORKER_PRESENCE_LOST$"):
        setup.make().run_cycle(setup.producers)
    assert records(setup)[key].phase == "running"
    assert all(
        records(setup)[later].phase == "pending"
        for later in module.ORDER[module.ORDER.index(key) + 1 :]
    )


def test_profile_return_after_lost_ownership_cannot_record_completion_or_continue(setup):
    def profile_call():
        setup.calls.append("fund_profiles")
        setup.presence.reject_at = setup.presence.calls + 1
        return {"status": "reported"}

    setup.producers["fund_profiles"] = profile_call
    with pytest.raises(WorkerRejected, match="^WORKER_PRESENCE_LOST$"):
        setup.make().run_cycle(setup.producers)
    assert setup.calls == list(module.ORDER[:3])
    assert records(setup)["fund_profiles"].phase == "running"
    assert records(setup)[module.ORDER[3]].phase == "pending"


def test_profile_return_with_regressed_clock_remains_unfinished_and_stops_following_scans(setup):
    moments = []
    broken = [False]

    def clock():
        if broken[0]:
            return NOW - timedelta(microseconds=1)
        moments.append(NOW + timedelta(microseconds=len(moments)))
        return moments[-1]

    def profile_call():
        broken[0] = True

    setup.producers["fund_profiles"] = profile_call
    with pytest.raises(WorkerRejected, match="^WORKER_SCAN_CLOCK_REGRESSION$"):
        setup.make(clock=clock).run_cycle(setup.producers)
    assert records(setup)["fund_profiles"].phase == "running"
    assert records(setup)[module.ORDER[3]].phase == "pending"


@pytest.fixture
def runtime(monkeypatch):
    engine = Engine()
    engine.dispose = lambda: engine.events.append("dispose")
    app = SimpleNamespace()

    class Task:
        def defer(self, **_):
            pass

        async def defer_async(self, **_):
            engine.events.append("enqueue")

    app.tasks = {
        key: Task()
        for key in [
            "platform.health_check",
            "simulation.confirm",
            "research.observe",
            "research.observe_registered",
            "research.backtest",
        ]
    }

    @asynccontextmanager
    async def opened():
        engine.events.append("open")
        try:
            yield app
        finally:
            engine.events.append("close")

    async def consuming(**options):
        engine.events.append(("consumer", options))

    app.open_async = opened
    app.run_worker_async = consuming
    monkeypatch.setattr(
        worker,
        "Settings",
        lambda: SimpleNamespace(
            market_collection_enabled=False,
            fund_distributions_enabled=False,
            fund_profiles_enabled=False,
            fund_cash_sources_enabled=False,
            stock_profiles_enabled=False,
            stock_daily_display_enabled=False,
        ),
    )
    monkeypatch.setattr(worker, "create_database_engine", lambda _: engine)

    def create_app(*_, **__):
        engine.events.append("app")
        return app

    monkeypatch.setattr(worker, "create_task_app", create_app)
    monkeypatch.setattr(worker, "WorkerPresence", Presence)

    def safe(_, *, research_only):
        engine.events.append(("guard", research_only))

    monkeypatch.setattr(worker, "assert_worker_safe", safe)
    names = [
        "scan_actions",
        "scan_valuations",
        "scan_comparisons",
        "scan_decisions",
        "scan_confirmations",
        "recover_backtests",
        "scan_predictions",
        "scan_windows",
        "scan_registered",
    ]
    for name in names:
        monkeypatch.setattr(
            worker, name, lambda *_, _name=name, **kwargs: engine.events.append((_name, kwargs))
        )
    return SimpleNamespace(engine=engine, app=app)


def invoke(monkeypatch, *arguments):
    monkeypatch.setattr(worker.sys, "argv", ["worker", *arguments])
    worker.main()


@pytest.mark.parametrize("mode", [(), ("--research-only",)])
def test_worker_acquires_before_apps_and_releases_after_consumer(runtime, monkeypatch, mode):
    invoke(monkeypatch, "--once", *mode)
    events = runtime.engine.events
    assert events[0] == ("guard", bool(mode))
    assert events.index("presence") < events.index("app") < events.index("open")
    assert events[-3:] == ["close", "presence_close", "dispose"]
    consumer = next(
        value[1] for value in events if isinstance(value, tuple) and value[0] == "consumer"
    )
    assert consumer["queues"] == (
        ["platform", "research"] if mode else ["platform", "research", "simulation"]
    )
    research = next(
        value[1] for value in events if isinstance(value, tuple) and value[0] == "scan_windows"
    )
    assert research["report"] is True
    registered = next(
        value[1] for value in events if isinstance(value, tuple) and value[0] == "scan_registered"
    )
    assert registered["mode"] == "real"


@pytest.mark.parametrize("distributions", [False, True])
@pytest.mark.parametrize("profiles", [False, True])
@pytest.mark.parametrize("stock_profiles", [False, True])
@pytest.mark.parametrize("stock_daily", [False, True])
@pytest.mark.parametrize("research_only", [False, True])
def test_real_profile_sweep_is_independent_and_receives_actual_cycle_clock(
    runtime, monkeypatch, distributions, profiles, stock_profiles, stock_daily, research_only
):
    calls = []

    def collect(name):
        def sweep(engine, *, now):
            assert engine is runtime.engine and now == NOW
            calls.append(name)
            return {"checked": 1, "failed": 1}

        return SimpleNamespace(sweep=sweep)

    monkeypatch.setitem(
        worker.sys.modules, "laicai.market.distribution_collection", collect("fund_distributions")
    )
    monkeypatch.setitem(
        worker.sys.modules, "laicai.market.profile_refresh", collect("fund_profiles")
    )
    monkeypatch.setitem(
        worker.sys.modules, "laicai.market.stock_profile_refresh", collect("stock_profiles")
    )
    monkeypatch.setitem(
        worker.sys.modules, "laicai.market.stock_daily_refresh", collect("stock_daily")
    )
    monkeypatch.setattr(worker, "utc_now", lambda: NOW)
    monkeypatch.setattr(
        worker,
        "Settings",
        lambda: SimpleNamespace(
            market_collection_enabled=False,
            fund_distributions_enabled=distributions,
            fund_profiles_enabled=profiles,
            fund_cash_sources_enabled=False,
            stock_profiles_enabled=stock_profiles,
            stock_daily_display_enabled=stock_daily,
        ),
    )
    invoke(monkeypatch, "--once", *(("--research-only",) if research_only else ()))
    assert calls == [
        key
        for key, enabled in (
            ("fund_distributions", distributions),
            ("fund_profiles", profiles),
            ("stock_profiles", stock_profiles),
            ("stock_daily", stock_daily),
        )
        if enabled
    ]
    profile = decode_profile(runtime.engine.values[PROFILE_KEY])
    assert profile.disclosures_enabled is distributions
    assert profile.profiles_enabled is profiles
    assert profile.stock_profiles_enabled is stock_profiles
    assert profile.stock_daily_enabled is stock_daily
    for key, enabled in (
        ("fund_distributions", distributions),
        ("fund_profiles", profiles),
        ("stock_profiles", stock_profiles),
        ("stock_daily", stock_daily),
    ):
        record = decode_record(runtime.engine.values[metadata_key(key)])
        assert record.phase == ("returned" if enabled else "disabled")


@pytest.mark.parametrize(
    "missing",
    [
        "fund_profiles_enabled",
        "fund_cash_sources_enabled",
        "stock_profiles_enabled",
        "stock_daily_display_enabled",
    ],
)
def test_worker_missing_profile_flag_is_rejected_not_a_legacy_default(
    runtime, monkeypatch, missing
):
    flags = dict(
        market_collection_enabled=False,
        fund_distributions_enabled=False,
        fund_profiles_enabled=False,
        fund_cash_sources_enabled=False,
        stock_profiles_enabled=False,
        stock_daily_display_enabled=False,
    )
    del flags[missing]
    monkeypatch.setattr(
        worker,
        "Settings",
        lambda: SimpleNamespace(**flags),
    )
    with pytest.raises(SystemExit, match="^WORKER_FAILED$"):
        invoke(monkeypatch, "--once")
    assert not runtime.engine.values
    assert not any(
        isinstance(value, tuple) and value[0] == "consumer" for value in runtime.engine.events
    )
    assert runtime.engine.events[-2:] == ["presence_close", "dispose"]


@pytest.mark.parametrize("enabled", [False, True])
@pytest.mark.parametrize("other_sources", [False, True])
@pytest.mark.parametrize("research_only", [False, True])
def test_cash_source_producer_is_independent_uses_cycle_clock_and_does_not_claim_collection_success(
    runtime, monkeypatch, enabled, other_sources, research_only
):
    calls = []

    def sweep(engine, *, now):
        assert engine is runtime.engine and now == NOW
        calls.append("fund_cash_sources")
        return {"status": "in_progress"}  # Returned scan is not a successful collection.

    monkeypatch.setitem(
        worker.sys.modules, "laicai.market.fund_cash_refresh", SimpleNamespace(sweep=sweep)
    )
    for name in ("profile_refresh", "distribution_collection"):
        monkeypatch.setitem(
            worker.sys.modules,
            "laicai.market." + name,
            SimpleNamespace(sweep=lambda *_a, **_k: None),
        )
    monkeypatch.setattr(worker, "utc_now", lambda: NOW)
    monkeypatch.setattr(
        worker,
        "Settings",
        lambda: SimpleNamespace(
            market_collection_enabled=False,
            fund_distributions_enabled=other_sources,
            fund_profiles_enabled=other_sources,
            fund_cash_sources_enabled=enabled,
            stock_profiles_enabled=False,
            stock_daily_display_enabled=False,
        ),
    )
    invoke(monkeypatch, "--once", *(("--research-only",) if research_only else ()))
    profile = decode_profile(runtime.engine.values[PROFILE_KEY])
    assert profile.fund_cash_sources_enabled is enabled
    assert calls == (["fund_cash_sources"] if enabled else [])
    assert decode_record(runtime.engine.values[metadata_key("fund_cash_sources")]).phase == (
        "returned" if enabled else "disabled"
    )


def test_enqueue_check_is_client_only_no_presence_profile_or_sync_app(runtime, monkeypatch):
    invoke(monkeypatch, "--enqueue-check")
    assert runtime.engine.events == [("guard", False), "app", "open", "enqueue", "close", "dispose"]
    assert not runtime.engine.values


def test_lock_conflict_prevents_even_task_app_creation(runtime, monkeypatch):
    class Conflicting(Presence):
        def __enter__(self):
            raise WorkerRejected("WORKER_INSTANCE_CONFLICT")

    monkeypatch.setattr(worker, "WorkerPresence", Conflicting)
    with pytest.raises(SystemExit, match="^WORKER_INSTANCE_CONFLICT$"):
        invoke(monkeypatch)
    assert runtime.engine.events == [("guard", False), "dispose"]


def test_guard_failure_in_scan_loop_cancels_consumer_and_releases_presence(runtime, monkeypatch):
    checks = 0

    def guard(_, *, research_only):
        nonlocal checks
        checks += 1
        if checks == 4:
            raise WorkerRejected("WORKER_SCHEMA_UNSUPPORTED")

    original_sleep = asyncio.sleep

    async def sleep(_):
        await original_sleep(0)

    async def consuming(**_):
        try:
            await asyncio.Event().wait()
        finally:
            runtime.engine.events.append("consumer_stopped")

    monkeypatch.setattr(worker, "assert_worker_safe", guard)
    monkeypatch.setattr(worker.asyncio, "sleep", sleep)
    monkeypatch.setattr(runtime.app, "run_worker_async", consuming)
    with pytest.raises(SystemExit, match="^WORKER_SCHEMA_UNSUPPORTED$"):
        invoke(monkeypatch)
    assert "consumer_stopped" in runtime.engine.events
    assert runtime.engine.events[-3:] == ["close", "presence_close", "dispose"]


def test_consumer_exit_cannot_release_owner_while_scan_thread_still_runs(runtime, monkeypatch):
    started = threading.Event()
    released = threading.Event()

    class Scans:
        def __init__(self, *_, **__):
            pass

        def run_cycle(self, _):
            started.set()
            assert released.wait(2), "fake scan must be released"
            assert "presence_close" not in runtime.engine.events
            runtime.engine.events.append("scan_thread_finished")

    async def consumer(**_):
        assert await asyncio.to_thread(started.wait, 2)
        asyncio.get_running_loop().call_later(0.01, released.set)

    monkeypatch.setattr(worker, "WorkerScans", Scans)
    monkeypatch.setattr(runtime.app, "run_worker_async", consumer)
    invoke(monkeypatch)
    assert runtime.engine.events.index("scan_thread_finished") < runtime.engine.events.index(
        "presence_close"
    )
