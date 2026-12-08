"""Serving-API monitor HTTP/lifespan boundaries, memory-only and no processes."""

import asyncio
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta, timezone
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError

from laicai import main
from laicai.platform import incident_monitor, incident_monitor_state
from laicai.platform import incident_monitor_routes as routes
from laicai.platform.config import Settings
from laicai.platform.health import DependencyHealth
from laicai.platform.http_safety import LifespanFailedError
from laicai.platform.incident_monitor_schemas import IncidentMonitorStatus

NOW = datetime(2026, 10, 16, 12, tzinfo=UTC)
PATH = "/api/v1/system/incident-monitor"
PRIVATE = "postgresql://private-user:private-password@private-host/private-database"


def status(*, scope="real", checked_at=NOW, enabled=True, state="starting"):
    attempt, commit = None, None
    if state not in {"disabled", "starting", "stopping", "stopped"}:
        outcome = "recorded" if state == "late" else state
        age = 190 if state == "late" else 4
        attempt = {
            "cycle": 1,
            "queued_at": checked_at - timedelta(seconds=age + 4),
            "started_at": None if outcome == "queued" else checked_at - timedelta(seconds=age + 3),
            "finished_at": None
            if outcome in {"queued", "running"}
            else checked_at - timedelta(seconds=age),
            "outcome": outcome,
        }
        if outcome in {"recorded", "source_unavailable", "delivery_pending"}:
            commit = {
                "cycle": 1,
                "source_checked_at": checked_at - timedelta(seconds=age + 2),
                "confirmed_at": attempt["finished_at"],
                "source_outcome": "unavailable" if outcome == "source_unavailable" else "sampled",
                "delivery_outcome": "pending" if outcome == "delivery_pending" else "no_pending",
            }
    return IncidentMonitorStatus(
        contract="platform-incident-monitor/v2",
        scope=scope,
        authority="serving_api",
        observer_context="a" * 64,
        history_complete=False,
        checked_at=checked_at,
        valid_until=checked_at + timedelta(seconds=60),
        interval_seconds=60,
        stale_after_seconds=180,
        process_started_at=checked_at - timedelta(seconds=30)
        if state == "starting"
        else NOW - timedelta(days=1),
        enabled=enabled,
        state=state,
        attempt=attempt,
        last_commit=commit,
    )


@pytest.fixture
def api(monkeypatch):
    events = []
    database = "laicai_test_incident_monitor_routes"
    identity = [database, "laicai", "127.0.0.1", 15432]

    class Result:
        def scalar(self):
            return identity[0]

        def scalar_one(self):
            return identity[0]

        def one(self):
            return tuple(identity)

    class Connection:
        def __enter__(self):
            events.append("connect")
            return self

        def __exit__(self, *_args):
            events.append("close")

        def execution_options(self, **options):
            events.append(options)
            return self

        def begin(self):
            events.append("begin")
            return nullcontext()

        def execute(self, statement, *_args, **_kwargs):
            sql = str(statement)
            assert sql == "SET TRANSACTION READ ONLY" or sql.startswith(("SELECT ", "SHOW "))
            assert not any(
                token in sql.lower() for token in ("for update", "for share", "pg_advisory")
            )
            events.append(sql)
            return Result()

    connection = Connection()
    engine = SimpleNamespace(
        connect=Mock(return_value=connection),
        url=make_url(f"postgresql+psycopg://laicai@127.0.0.1:15432/{database}"),
    )
    connection.engine = engine
    session = SimpleNamespace(
        get_bind=lambda: connection,
        scalar=lambda statement: connection.execute(statement).scalar(),
        execute=connection.execute,
        no_autoflush=nullcontext(),
        flush=Mock(side_effect=AssertionError("Monitor GET must not flush")),
        commit=Mock(side_effect=AssertionError("Monitor GET must not commit")),
    )
    session_factory = Mock(return_value=nullcontext(session))
    health = Mock(return_value=DependencyHealth(status="ready"))
    runtime = SimpleNamespace(engine=engine, enabled=True)

    def read(*, scope, database):
        assert {"isolation_level": "REPEATABLE READ"} in events
        assert "SET TRANSACTION READ ONLY" in events and "SELECT 1" in events
        assert len(database) == 64 and engine.url.database not in database
        return status(
            scope=scope,
            checked_at=NOW,
            enabled=runtime.enabled,
            state="starting" if runtime.enabled else "disabled",
        )

    runtime.read = Mock(side_effect=read)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            assert tz is UTC
            assert "SELECT 1" in events  # Wall clock is sampled after the RR snapshot exists.
            return NOW

    monkeypatch.setattr(routes, "database_health", health)
    monkeypatch.setattr(routes, "Session", session_factory)
    monkeypatch.setattr(routes, "datetime", Clock)
    for module, name in ((incident_monitor, "run_monitor"), (incident_monitor, "publish_once")):
        monkeypatch.setattr(
            module, name, Mock(side_effect=AssertionError("GET must never start or publish"))
        )
    app = FastAPI()
    app.state.engine = engine
    app.state.settings = SimpleNamespace(incident_monitor_enabled=True)
    app.state.incident_monitor_runtime = runtime
    app.include_router(routes.router, prefix="/api/v1")
    with TestClient(app) as client:
        yield SimpleNamespace(
            client=client,
            app=app,
            engine=engine,
            connection=connection,
            session=session,
            session_factory=session_factory,
            health=health,
            events=events,
            runtime=runtime,
            identity=identity,
        )


def fail(response, code, expected):
    assert response.status_code == expected, response.text
    assert response.json()["detail"]["code"] == code
    assert response.headers["cache-control"] == "no-store"
    assert PRIVATE not in response.text and "private-password" not in response.text
    assert "attempt" not in response.json() and "last_commit" not in response.json()


@pytest.mark.parametrize("scope", ["real", "fixture"])
def test_status_is_current_serving_api_in_readonly_identity_snapshot(api, scope):
    response = api.client.get(PATH, params={"scope": scope})
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert set(body) == {
        "contract",
        "scope",
        "authority",
        "observer_context",
        "history_complete",
        "checked_at",
        "valid_until",
        "interval_seconds",
        "stale_after_seconds",
        "process_started_at",
        "enabled",
        "state",
        "attempt",
        "last_commit",
    }
    assert body["scope"] == scope and body["authority"] == "serving_api"
    assert body["history_complete"] is False and body["state"] == "starting"
    assert body["attempt"] is body["last_commit"] is None
    assert body["observer_context"] == "a" * 64
    assert datetime.fromisoformat(body["checked_at"]) == NOW
    assert datetime.fromisoformat(body["valid_until"]) == NOW + timedelta(seconds=60)
    assert api.events.index("SET TRANSACTION READ ONLY") < api.events.index("SELECT 1")
    api.session_factory.assert_called_once_with(api.connection, autoflush=False)
    assert set(api.runtime.read.call_args.kwargs) == {"scope", "database"}
    api.session.flush.assert_not_called()
    api.session.commit.assert_not_called()
    for private in (
        api.engine.url.database,
        "platform_metadata",
        "platform_incidents",
        "platform_incident_events",
        "research_runs",
        "run_id",
        "pid",
        "private-host",
    ):
        assert private not in response.text
    sql = [
        value
        for value in api.events
        if isinstance(value, str) and value not in {"connect", "begin", "close"}
    ]
    assert all(
        value == "SET TRANSACTION READ ONLY" or value.startswith(("SELECT ", "SHOW "))
        for value in sql
    )
    assert not any(" FROM " in value.upper() for value in sql)


def test_default_is_real_and_does_not_imply_worker_or_consumer_health(api):
    response = api.client.get(PATH)
    assert response.status_code == 200 and response.json()["scope"] == "real"
    assert "worker" not in response.text and "consumer" not in response.text
    assert "observations" not in response.text and "counts" not in response.text


@pytest.mark.parametrize(
    "state",
    [
        "starting",
        "queued",
        "running",
        "recorded",
        "source_unavailable",
        "delivery_pending",
        "busy",
        "failed",
        "stopping",
        "stopped",
        "late",
    ],
)
def test_every_runtime_lifecycle_state_is_returned_without_reinterpreting_it_as_health(api, state):
    api.runtime.read.side_effect = None
    api.runtime.read.return_value = status(state=state)
    response = api.client.get(PATH)
    assert response.status_code == 200, response.text
    assert response.json()["state"] == state
    if state == "source_unavailable":
        assert response.json()["last_commit"]["source_outcome"] == "unavailable"
    if state == "delivery_pending":
        assert response.json()["last_commit"]["delivery_outcome"] == "pending"
        assert response.json()["last_commit"]["source_outcome"] == "sampled"
    if state in {"busy", "failed"}:
        assert response.json()["last_commit"] is None


def test_disabled_runtime_is_still_readable_but_cannot_borrow_other_api_publication(api):
    api.runtime.enabled = api.app.state.settings.incident_monitor_enabled = False
    response = api.client.get(PATH)
    assert response.status_code == 200, response.text
    assert response.json()["state"] == "disabled" and response.json()["enabled"] is False
    assert response.json()["attempt"] is response.json()["last_commit"] is None


@pytest.mark.parametrize(
    "query",
    [
        "scope=real&scope=real",
        "scope=real&scope=fixture",
        "now=PRIVATE",
        "enabled=true",
        "refresh=true",
        "cursor=e30",
        "limit=1",
        "Scope=real",
    ],
)
def test_unknown_or_duplicate_query_is_rejected_without_reading_or_echoing(api, query):
    fail(api.client.get(PATH + "?" + query), "INCIDENT_MONITOR_QUERY_INVALID", 400)
    api.health.assert_not_called()
    api.engine.connect.assert_not_called()
    api.runtime.read.assert_not_called()


@pytest.mark.parametrize("scope", ["", "demo", "shared", "REAL", "PRIVATE_EXCEPTION"])
def test_invalid_scope_is_static_422_not_validation_input_echo(api, scope):
    response = api.client.get(PATH, params={"scope": scope})
    fail(response, "INCIDENT_MONITOR_QUERY_INVALID", 422)
    assert "PRIVATE_EXCEPTION" not in response.text
    api.engine.connect.assert_not_called()


@pytest.mark.parametrize(
    "kind", ["missing", "different_engine", "enabled_mismatch", "runtime_bool", "settings_bool"]
)
def test_runtime_is_bound_to_exact_current_engine_and_strict_configuration(api, kind):
    if kind == "missing":
        api.app.state.incident_monitor_runtime = None
    if kind == "different_engine":
        api.runtime.engine = object()
    if kind == "enabled_mismatch":
        api.runtime.enabled = False
    if kind == "runtime_bool":
        api.runtime.enabled = 1
    if kind == "settings_bool":
        api.app.state.settings.incident_monitor_enabled = 1
    fail(api.client.get(PATH), "INCIDENT_MONITOR_STORAGE_UNAVAILABLE", 503)
    api.engine.connect.assert_not_called()
    api.runtime.read.assert_not_called()


@pytest.mark.parametrize("health", ["not_configured", "unreachable", "schema_pending"])
def test_unready_database_never_becomes_disabled_or_successful_sampling(api, health):
    api.health.return_value = DependencyHealth(status=health)
    fail(api.client.get(PATH), "INCIDENT_MONITOR_STORAGE_UNAVAILABLE", 503)
    api.engine.connect.assert_not_called()


@pytest.mark.parametrize("stage", ["health", "connect", "identity", "runtime"])
def test_database_or_runtime_failure_is_static_without_private_diagnostics(api, stage, monkeypatch):
    failure = OperationalError("SELECT private_monitor_column", {}, RuntimeError(PRIVATE))
    if stage == "health":
        api.health.side_effect = failure
    if stage == "connect":
        api.engine.connect.side_effect = failure
    if stage == "identity":
        monkeypatch.setattr(incident_monitor_state, "database_context", Mock(side_effect=failure))
    if stage == "runtime":
        api.runtime.read.side_effect = failure
    response = api.client.get(PATH)
    fail(response, "INCIDENT_MONITOR_STORAGE_UNAVAILABLE", 503)
    assert "private_monitor_column" not in response.text


def test_actual_fixture_database_mismatch_is_static_403_before_runtime_read(api):
    api.identity[0] = "laicai_preview"
    fail(
        api.client.get(PATH, params={"scope": "fixture"}),
        "INCIDENT_MONITOR_FIXTURE_ISOLATION_REQUIRED",
        403,
    )
    api.runtime.read.assert_not_called()


@pytest.mark.parametrize(
    "index,value", [(0, "laicai_test_other"), (1, "other_role"), (2, "private-host"), (3, True)]
)
def test_invalid_actual_identity_is_static_503_even_with_no_monitor_attempt(api, index, value):
    api.identity[index] = value
    fail(api.client.get(PATH), "INCIDENT_MONITOR_STORAGE_UNAVAILABLE", 503)
    api.runtime.read.assert_not_called()


@pytest.mark.parametrize(
    "mutation",
    [
        {"scope": "fixture"},
        {"checked_at": NOW - timedelta(seconds=1)},
        {"checked_at": NOW + timedelta(microseconds=1)},
        {"enabled": False, "state": "disabled"},
        {"authority": "global"},
        {"state": PRIVATE},
        {"observer_context": "private"},
        {"raw_exception": PRIVATE},
        {"valid_until": NOW},
        {"process_started_at": NOW + timedelta(microseconds=1)},
    ],
)
def test_wrong_or_invalid_runtime_contract_fails_without_partial_response(api, mutation):
    value = status().model_dump()
    value.update(mutation)
    api.runtime.read.side_effect = None
    api.runtime.read.return_value = value
    response = api.client.get(PATH)
    fail(response, "INCIDENT_MONITOR_STORAGE_UNAVAILABLE", 503)


def test_invalid_model_copy_is_revalidated_not_trusted_from_runtime_class(api):
    api.runtime.read.side_effect = None
    api.runtime.read.return_value = status().model_copy(update={"state": PRIVATE})
    fail(api.client.get(PATH), "INCIDENT_MONITOR_STORAGE_UNAVAILABLE", 503)


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
def test_state_endpoint_has_no_start_stop_refresh_or_publish_mutation(api, method):
    assert (
        api.client.request(method, PATH, json={"enabled": True, "refresh": True}).status_code == 405
    )
    api.runtime.read.assert_not_called()
    api.engine.connect.assert_not_called()


def test_route_is_registered_but_runtime_is_not_created_until_lifespan():
    application = main.create_app(Settings(database_url=None, incident_monitor_enabled=False))
    assert set(application.openapi()["paths"][PATH]) == {"get"}
    assert application.state.engine is None and application.state.incident_monitor_runtime is None


@pytest.mark.parametrize("enabled", [False, True])
def test_lifespan_creates_runtime_even_disabled_and_passes_exact_required_third_argument(
    monkeypatch, enabled
):
    events, entered = [], Event()

    class Engine:
        def dispose(self):
            events.append("dispose")

    engine = Engine()

    def runtime_factory(received, *, enabled):
        assert received is engine
        value = SimpleNamespace(engine=received, enabled=enabled)
        events.append(("runtime", value))
        return value

    async def runner(received, settings, runtime):
        assert received is engine and runtime is application.state.incident_monitor_runtime
        assert runtime.enabled is settings.incident_monitor_enabled is True
        events.append("start")
        entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            events.append("stop")

    monkeypatch.setattr(main, "create_database_engine", lambda _: engine)
    install_actor = Mock()
    monkeypatch.setattr(main, "install_actor_context", install_actor)
    monkeypatch.setattr(incident_monitor_state, "MonitorRuntime", runtime_factory)
    monkeypatch.setattr(incident_monitor, "run_monitor", runner)
    application = main.create_app(
        Settings(
            database_url=SecretStr("postgresql+psycopg://laicai@127.0.0.1/laicai_test_monitor"),
            incident_monitor_enabled=enabled,
        )
    )
    with TestClient(application):
        assert application.state.incident_monitor_runtime.engine is engine
        assert application.state.incident_monitor_runtime.enabled is enabled
        assert entered.wait(1) if enabled else not entered.is_set()
    install_actor.assert_called_once_with(engine)
    assert events[1:] == (["start", "stop", "dispose"] if enabled else ["dispose"])


def test_runtime_initialization_failure_disposes_owned_engine_before_lifespan_exits(monkeypatch):
    engine = SimpleNamespace(dispose=Mock())
    monkeypatch.setattr(main, "create_database_engine", lambda _: engine)
    install_actor = Mock()
    monkeypatch.setattr(main, "install_actor_context", install_actor)
    monkeypatch.setattr(
        incident_monitor_state,
        "MonitorRuntime",
        Mock(side_effect=ValueError("MONITOR_STATE_INVALID")),
    )
    application = main.create_app(
        Settings(
            database_url=SecretStr("postgresql+psycopg://laicai@127.0.0.1/laicai_test_monitor")
        )
    )
    with pytest.raises(LifespanFailedError, match="^LIFESPAN_FAILED$") as caught:
        with TestClient(application):
            raise AssertionError("Failed runtime must not serve")
    assert caught.value.__suppress_context__ is True
    install_actor.assert_called_once_with(engine)
    engine.dispose.assert_called_once_with()


def real_runtime(api, monkeypatch):
    """Real controller object, fake identity-only connection and controlled clocks."""
    clock = SimpleNamespace(now=NOW - timedelta(seconds=20), tick=1000.0)
    runtime = incident_monitor_state.MonitorRuntime(
        api.engine, enabled=True, clock=lambda: clock.now, monotonic=lambda: clock.tick
    )
    api.app.state.incident_monitor_runtime = runtime

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            assert tz is UTC and "SELECT 1" in api.events
            return clock.now

    monkeypatch.setattr(routes, "datetime", Clock)
    return runtime, clock


def step(clock, seconds=1):
    clock.now += timedelta(seconds=seconds)
    clock.tick += seconds


def confirm_sample(api, runtime, clock, *, fixture_outcome="sampled", deliveries=None):
    database = incident_monitor_state.database_context(api.session, scope="real")
    cycle = runtime.queue()
    step(clock)
    assert runtime.enter(cycle)
    receipt = {
        "contract": "platform-incident-publication/v2",
        "status": "recorded",
        "database_context": database,
        "source_checked_at": clock.now,
        "recorded_at": clock.now,
        "scope_results": {"real": "sampled", "fixture": fixture_outcome},
        "delivery_results": {"real": "no_pending", "fixture": "no_pending"}
        if deliveries is None
        else deliveries,
        "observations": 0,
    }
    step(clock)
    assert runtime.finish(cycle, receipt)


@pytest.mark.parametrize("outcome", ["failed", "busy"])
def test_real_runtime_failed_or_busy_and_later_expiry_never_reuses_old_commit_as_success(
    api, monkeypatch, outcome
):
    runtime, clock = real_runtime(api, monkeypatch)
    confirm_sample(api, runtime, clock)
    sampled = api.client.get(PATH)
    assert sampled.status_code == 200, sampled.text
    initial = sampled.json()
    assert initial["state"] == "recorded" and initial["last_commit"]["cycle"] == 1
    step(clock)
    cycle = runtime.queue()
    assert runtime.enter(cycle)
    step(clock)
    if outcome == "failed":
        runtime.fail(cycle)
    else:
        assert runtime.finish(
            cycle,
            {
                "contract": "platform-incident-publication/v2",
                "status": "busy",
                "database_context": None,
                "source_checked_at": None,
                "recorded_at": None,
                "scope_results": {},
                "delivery_results": {},
                "observations": 0,
            },
        )
    response = api.client.get(PATH)
    assert response.status_code == 200, response.text
    current = response.json()
    assert current["state"] == current["attempt"]["outcome"] == outcome
    assert current["attempt"]["cycle"] == 2 and current["last_commit"] == initial["last_commit"]
    assert current["observer_context"] == initial["observer_context"]
    step(clock, 181)
    expired = api.client.get(PATH)
    assert expired.status_code == 200, expired.text
    stale = expired.json()
    assert stale["state"] == "late" and stale["attempt"]["outcome"] == outcome
    assert stale["last_commit"] == initial["last_commit"]
    assert stale["observer_context"] == initial["observer_context"]


def test_real_runtime_opaque_context_is_stable_but_database_switch_cannot_borrow_sample(
    api, monkeypatch
):
    runtime, clock = real_runtime(api, monkeypatch)
    confirm_sample(api, runtime, clock)
    first = api.client.get(PATH)
    second = api.client.get(PATH)
    assert first.status_code == second.status_code == 200
    assert first.json()["observer_context"] == second.json()["observer_context"]
    api.identity[0] = "laicai_test_other_monitor"
    api.engine.url = api.engine.url.set(database=api.identity[0])
    response = api.client.get(PATH)
    fail(response, "INCIDENT_MONITOR_STORAGE_UNAVAILABLE", 503)
    assert "laicai_test_other_monitor" not in response.text


def test_real_runtime_scoped_partial_publication_never_borrows_other_scope_success(
    api, monkeypatch
):
    runtime, clock = real_runtime(api, monkeypatch)
    confirm_sample(api, runtime, clock, fixture_outcome="unavailable")
    good = api.client.get(PATH).json()
    bad = api.client.get(PATH, params={"scope": "fixture"}).json()
    assert good["state"] == "recorded" and good["last_commit"]["source_outcome"] == "sampled"
    assert bad["state"] == "source_unavailable"
    assert bad["last_commit"]["source_outcome"] == "unavailable"
    assert good["observer_context"] != bad["observer_context"]
    assert "scope_results" not in bad and "observations" not in bad


@pytest.mark.parametrize("source", ["sampled", "unavailable"])
def test_http_keeps_delivery_pending_even_when_source_unavailable_is_primary(
    api, monkeypatch, source
):
    runtime, clock = real_runtime(api, monkeypatch)
    confirm_sample(
        api,
        runtime,
        clock,
        fixture_outcome=source,
        deliveries={"real": "no_pending", "fixture": "pending"},
    )
    good = api.client.get(PATH).json()
    pending = api.client.get(PATH, params={"scope": "fixture"}).json()
    assert good["contract"] == pending["contract"] == "platform-incident-monitor/v2"
    assert good["state"] == "recorded" and good["last_commit"]["delivery_outcome"] == "no_pending"
    assert pending["state"] == ("delivery_pending" if source == "sampled" else "source_unavailable")
    assert pending["last_commit"]["source_outcome"] == source
    assert pending["last_commit"]["delivery_outcome"] == "pending"
    assert "scope_results" not in pending and "delivery_results" not in pending


@pytest.mark.parametrize("changed", ["wall", "monotonic"])
def test_real_runtime_clock_regression_is_static_503_not_a_fresh_old_sample(
    api, monkeypatch, changed
):
    runtime, clock = real_runtime(api, monkeypatch)
    confirm_sample(api, runtime, clock)
    if changed == "wall":
        clock.now -= timedelta(microseconds=1)
    else:
        clock.tick -= 0.001
    fail(api.client.get(PATH), "INCIDENT_MONITOR_STORAGE_UNAVAILABLE", 503)


def test_real_completion_during_identity_query_is_read_at_runtime_clock_not_old_route_clock(
    api, monkeypatch
):
    runtime, clock = real_runtime(api, monkeypatch)
    identity = incident_monitor_state.database_context
    database = identity(api.session, scope="real")
    cycle = runtime.queue()
    step(clock)
    assert runtime.enter(cycle)
    receipt = {
        "contract": "platform-incident-publication/v2",
        "status": "recorded",
        "database_context": database,
        "source_checked_at": clock.now,
        "recorded_at": clock.now,
        "scope_results": {"real": "sampled", "fixture": "sampled"},
        "delivery_results": {"real": "no_pending", "fixture": "no_pending"},
        "observations": 0,
    }
    lower = clock.now

    def identity_while_finishing(session, *, scope):
        result = identity(session, scope=scope)
        step(clock)
        assert runtime.finish(cycle, receipt)
        return result

    monkeypatch.setattr(incident_monitor_state, "database_context", identity_while_finishing)
    response = api.client.get(PATH)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["state"] == "recorded"
    assert lower < datetime.fromisoformat(body["checked_at"]) == clock.now
    assert datetime.fromisoformat(body["last_commit"]["confirmed_at"]) == clock.now


@pytest.mark.parametrize("invalid", ["backward", "lower_offset", "upper_offset"])
def test_runtime_clock_bounds_reject_route_wall_regression_and_non_utc(api, monkeypatch, invalid):
    offset = NOW.astimezone(timezone(timedelta(hours=8)))
    clocks = iter(
        [
            offset if invalid == "lower_offset" else NOW,
            NOW - timedelta(microseconds=1)
            if invalid == "backward"
            else offset
            if invalid == "upper_offset"
            else NOW,
        ]
    )
    monkeypatch.setattr(routes, "datetime", SimpleNamespace(now=lambda _tz: next(clocks)))
    fail(api.client.get(PATH), "INCIDENT_MONITOR_STORAGE_UNAVAILABLE", 503)
