"""Single-version worker fencing; no external services or database writes."""

import asyncio
import json
from contextlib import asynccontextmanager
from copy import deepcopy
from types import SimpleNamespace

import pytest

from laicai import worker
from laicai.platform import health, safe_logging
from laicai.platform import worker_guard as guard
from laicai.platform.worker_scans import FINANCIAL, ORDER


@pytest.fixture(autouse=True)
def preserve_test_logging(monkeypatch):
    # This module tests business orchestration, not process-global log setup.
    monkeypatch.setattr(safe_logging, "configure_safe_logging", lambda: None)


class Result:
    def __init__(self, value):
        self.value = value

    def scalar(self):
        return self.value

    def scalars(self):
        return self

    def all(self):
        return self.value


class Connection:
    def __init__(self, *, revisions=None, experiment=False, environments=(), database="local"):
        self.revisions = [health.SCHEMA_REVISION] if revisions is None else revisions
        self.experiment = experiment
        self.environments = environments
        self.database = database
        self.queries = []
        self.closed = False

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.closed = True

    def execute(self, statement, parameters=None):
        sql = str(statement)
        self.queries.append((sql, parameters))
        if sql == "SET TRANSACTION READ ONLY":
            return Result(None)
        if sql == "SELECT current_database()":
            return Result(self.database)
        if sql == "SELECT version_num FROM public.alembic_version":
            return Result(self.revisions)
        if sql == "SELECT to_regclass('public.runtime_database_identity')":
            return Result("runtime_database_identity" if self.experiment else None)
        if "public.simulation_accounts" in sql:
            assert "binding->'environment' IS DISTINCT FROM CAST(:manifest AS jsonb)" in sql
            manifest = json.loads(parameters["manifest"])
            return Result(any(item != manifest for item in self.environments))
        raise AssertionError("unexpected worker guard SQL")

    def scalar(self, statement, parameters=None):
        return self.execute(statement, parameters).scalar()


@pytest.fixture
def current(monkeypatch):
    manifest = {"contract": "current", "source_hashes": {"accounts": "a" * 64}}
    monkeypatch.setattr(guard, "_environment_manifest", lambda: deepcopy(manifest))
    return manifest


def check(connection, *, research_only=False):
    guard.assert_worker_safe(
        SimpleNamespace(connect=lambda: connection, url=SimpleNamespace(database="local")),
        research_only=research_only,
    )


@pytest.mark.parametrize("count", [0, 1, 3])
def test_empty_or_current_accounts_pass_without_writes(current, count):
    connection = Connection(environments=[current] * count)
    before = deepcopy(connection.environments)
    check(connection)
    assert connection.closed and connection.environments == before
    assert connection.queries[0][0] == "SET TRANSACTION READ ONLY"
    assert all(
        sql.startswith(("SELECT ", "SET TRANSACTION READ ONLY")) for sql, _ in connection.queries
    )


@pytest.mark.parametrize(
    "revisions",
    [
        [],
        [None],
        ["0016_benchmark_pairs"],
        ["0018_runtime_confirmation"],
        ["0025_runtime_product_actions"],
        ["0032_fund_profiles"],
        [health.SCHEMA_REVISION] * 2,
        [health.SCHEMA_REVISION + " "],
    ],
)
@pytest.mark.parametrize("research_only", [False, True])
def test_unknown_old_or_ambiguous_schema_fails(current, revisions, research_only):
    with pytest.raises(guard.WorkerRejected, match="^WORKER_SCHEMA_UNSUPPORTED$"):
        check(Connection(revisions=revisions), research_only=research_only)


@pytest.mark.parametrize("research_only", [False, True])
def test_experiment_table_blocks_even_when_schema_label_is_current(
    current, monkeypatch, research_only
):
    def unexpected_manifest():
        raise AssertionError("must reject before loading financial code")

    monkeypatch.setattr(guard, "_environment_manifest", unexpected_manifest)
    connection = Connection(experiment=True)
    with pytest.raises(guard.WorkerRejected, match="^WORKER_EXPERIMENT_DATABASE_UNSUPPORTED$"):
        check(connection, research_only=research_only)
    assert not any("simulation_accounts" in sql for sql, _ in connection.queries)


@pytest.mark.parametrize("other", [None, {}, "current", {"contract": "current"}])
def test_missing_or_different_full_manifest_blocks_all_simulation(current, other):
    with pytest.raises(guard.WorkerRejected, match="^WORKER_ACCOUNT_ENVIRONMENT_MISMATCH$"):
        check(Connection(environments=[current, other]))


def test_same_contract_with_changed_source_is_not_accepted(current):
    changed = deepcopy(current)
    changed["source_hashes"]["accounts"] = "b" * 64
    with pytest.raises(guard.WorkerRejected, match="^WORKER_ACCOUNT_ENVIRONMENT_MISMATCH$"):
        check(Connection(environments=[changed]))


@pytest.mark.parametrize("research_only", [False, True])
def test_wrong_database_is_rejected(current, research_only):
    with pytest.raises(guard.WorkerRejected, match="^WORKER_DATABASE_IDENTITY_MISMATCH$"):
        check(Connection(database="other"), research_only=research_only)


def test_research_only_checks_database_without_loading_financial_manifest(monkeypatch):
    def unexpected_manifest():
        raise AssertionError("research must not load or validate account environments")

    monkeypatch.setattr(guard, "_environment_manifest", unexpected_manifest)
    connection = Connection(environments=[None, {"contract": "other-version"}])
    check(connection, research_only=True)
    assert connection.closed
    assert len(connection.queries) == 4
    assert connection.queries[0][0] == "SET TRANSACTION READ ONLY"
    assert not any("simulation_accounts" in sql for sql, _ in connection.queries)


@pytest.mark.parametrize("point", ["connect", "manifest"])
def test_unexpected_failure_is_closed_and_sanitized(current, monkeypatch, point):
    def broken():
        raise RuntimeError("postgresql://user:SECRET@private-host/database")

    if point == "manifest":
        monkeypatch.setattr(guard, "_environment_manifest", broken)
    engine = SimpleNamespace(
        connect=broken if point == "connect" else lambda: Connection(),
        url=SimpleNamespace(database="local"),
    )
    with pytest.raises(guard.WorkerRejected, match="^WORKER_SAFETY_CHECK_UNAVAILABLE$") as error:
        guard.assert_worker_safe(engine)
    assert "SECRET" not in str(error.value) and error.value.__suppress_context__


@pytest.fixture
def runtime(monkeypatch):
    events = []
    modes = []
    engine = SimpleNamespace(
        url=SimpleNamespace(database="laicai_test_worker_guard"),
        dispose=lambda: events.append("dispose"),
    )

    class Presence:
        def __init__(self, received):
            assert received is engine
            self.database = engine.url.database

        def __enter__(self):
            events.append("presence_acquired")
            return self

        def assert_owned(self):
            events.append("presence_checked")

        def close(self):
            events.append("presence_closed")

    class Scans:
        # Actual persistence/ownership tests use WorkerScans itself. This seam
        # keeps orchestration tests independent of PostgreSQL and SQL mocks.
        def __init__(self, received, presence, **options):
            assert received is engine
            self.options, self.presence = options, presence

        def run_cycle(self, producers):
            self.options["guard"](engine, research_only=self.options["research_only"])
            self.presence.assert_owned()
            for key in ORDER:
                if key in FINANCIAL and self.options["research_only"]:
                    continue
                if key in {
                    "market_collection",
                    "fund_distributions",
                    "fund_profiles",
                    "fund_cash_sources",
                    "stock_profiles",
                    "stock_daily",
                }:
                    continue  # All independent collectors are disabled in this fixture.
                producers[key]()

    monkeypatch.setattr(worker, "WorkerPresence", Presence)
    monkeypatch.setattr(worker, "WorkerScans", Scans)

    class Task:
        async def defer_async(self, **_):
            events.append("enqueue_health")

    class App:
        tasks = {
            name: Task()
            for name in (
                "platform.health_check",
                "research.backtest",
                "research.observe",
                "research.observe_registered",
                "simulation.confirm",
            )
        }

        @asynccontextmanager
        async def open_async(self):
            events.append("open")
            try:
                yield self
            finally:
                events.append("close")

        async def run_worker_async(self, **options):
            events.append(("consumer", options))

    app = App()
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
    monkeypatch.setattr(worker, "create_database_engine", lambda settings: engine)
    monkeypatch.setattr(worker, "create_task_app", lambda *args, **kwargs: app)

    def safe(engine, *, research_only):
        events.append("guard")
        modes.append(research_only)

    monkeypatch.setattr(worker, "assert_worker_safe", safe)
    names = (
        "scan_actions",
        "scan_valuations",
        "scan_comparisons",
        "scan_decisions",
        "scan_confirmations",
        "recover_backtests",
        "scan_predictions",
        "scan_windows",
        "scan_registered",
    )
    for name in names:
        monkeypatch.setattr(worker, name, lambda *args, _name=name, **kwargs: events.append(_name))
    return SimpleNamespace(events=events, modes=modes, app=app, names=names)


def invoke(monkeypatch, *arguments):
    monkeypatch.setattr(worker.sys, "argv", ["worker", *arguments])
    worker.main()


def test_research_only_does_not_scan_or_consume_simulation(runtime, monkeypatch):
    invoke(monkeypatch, "--research-only", "--once")
    assert runtime.events[0] == "guard" and runtime.modes == [True] * 3
    assert not any(name in runtime.events for name in runtime.names[:5])
    assert all(name in runtime.events for name in runtime.names[5:])
    options = next(event[1] for event in runtime.events if isinstance(event, tuple))
    assert options["queues"] == ["platform", "research"] and options["wait"] is False
    assert runtime.events[-1] == "dispose"


def test_default_once_checks_before_open_scan_and_consumption(runtime, monkeypatch):
    invoke(monkeypatch, "--once")
    assert runtime.events[0] == "guard" and runtime.events.count("guard") == 3
    assert runtime.modes == [False] * 3
    assert runtime.events.index("guard", 1) < runtime.events.index("scan_actions")
    consumer = next(event for event in runtime.events if isinstance(event, tuple))
    assert consumer[1]["queues"] == ["platform", "research", "simulation"]
    assert runtime.events[runtime.events.index(consumer) - 2 : runtime.events.index(consumer)] == [
        "guard",
        "presence_checked",
    ]
    assert runtime.events.index("presence_acquired") < runtime.events.index("open")
    assert runtime.events[-2] == "presence_closed"
    assert runtime.events[-1] == "dispose"


@pytest.mark.parametrize("arguments", [("--once",), (), ("--enqueue-check",)])
@pytest.mark.parametrize("mode", [(), ("--research-only",)])
def test_rejection_prevents_open_scan_or_enqueue(runtime, monkeypatch, arguments, mode):
    def reject(_, *, research_only):
        assert research_only is bool(mode)
        raise guard.WorkerRejected("WORKER_SCHEMA_UNSUPPORTED")

    monkeypatch.setattr(worker, "assert_worker_safe", reject)
    with pytest.raises(SystemExit, match="^WORKER_SCHEMA_UNSUPPORTED$"):
        invoke(monkeypatch, *arguments, *mode)
    assert runtime.events == ["dispose"]


def test_research_health_check_has_no_financial_effect(runtime, monkeypatch):
    invoke(monkeypatch, "--research-only", "--enqueue-check")
    assert runtime.events == ["guard", "open", "enqueue_health", "close", "dispose"]
    assert runtime.modes == [True]


def test_second_worker_refusal_prevents_app_or_consumer_open(runtime, monkeypatch):
    class Conflict:
        def __init__(self, _):
            pass

        def __enter__(self):
            raise guard.WorkerRejected("WORKER_INSTANCE_CONFLICT")

    monkeypatch.setattr(worker, "WorkerPresence", Conflict)
    with pytest.raises(SystemExit, match="^WORKER_INSTANCE_CONFLICT$"):
        invoke(monkeypatch, "--once")
    assert runtime.events == ["guard", "dispose"]


@pytest.mark.parametrize("mode", [(), ("--research-only",)])
def test_guard_rechecks_and_cancels_live_consumer_on_rejection(runtime, monkeypatch, mode):
    checks = 0

    def changing(_, *, research_only):
        assert research_only is bool(mode)
        nonlocal checks
        checks += 1
        if checks == 4:
            raise guard.WorkerRejected("WORKER_SCHEMA_UNSUPPORTED")

    original_sleep = asyncio.sleep

    async def next_cycle(seconds):
        assert seconds == 60
        await original_sleep(0)

    async def consuming(**_):
        runtime.events.append("consumer_started")
        try:
            await asyncio.Event().wait()
        finally:
            runtime.events.append("consumer_stopped")

    monkeypatch.setattr(worker, "assert_worker_safe", changing)
    monkeypatch.setattr(worker.asyncio, "sleep", next_cycle)
    monkeypatch.setattr(runtime.app, "run_worker_async", consuming)
    with pytest.raises(SystemExit, match="^WORKER_SCHEMA_UNSUPPORTED$"):
        invoke(monkeypatch, *mode)
    assert checks == 4
    expected_scans = runtime.names[5:] if mode else runtime.names
    assert all(runtime.events.count(name) == 1 for name in expected_scans)
    if mode:
        assert not any(name in runtime.events for name in runtime.names[:5])
    assert "consumer_started" in runtime.events and "consumer_stopped" in runtime.events
    assert runtime.events[-1] == "dispose"


@pytest.mark.parametrize("mode", [(), ("--research-only",)])
def test_changed_guard_after_once_scan_prevents_consumption(runtime, monkeypatch, mode):
    checks = 0

    def changing(_, *, research_only):
        assert research_only is bool(mode)
        nonlocal checks
        checks += 1
        if checks == 3:
            raise guard.WorkerRejected("WORKER_SCHEMA_UNSUPPORTED")

    monkeypatch.setattr(worker, "assert_worker_safe", changing)
    with pytest.raises(SystemExit, match="^WORKER_SCHEMA_UNSUPPORTED$"):
        invoke(monkeypatch, "--once", *mode)
    expected_scans = runtime.names[5:] if mode else runtime.names
    assert all(name in runtime.events for name in expected_scans)
    if mode:
        assert not any(name in runtime.events for name in runtime.names[:5])
    assert not any(isinstance(item, tuple) for item in runtime.events)
    assert runtime.events[-1] == "dispose"
