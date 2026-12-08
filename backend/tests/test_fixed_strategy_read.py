"""Exact fixed-MA focus: no latest fallback, real DB access or financial writes."""

from contextlib import contextmanager, nullcontext
from copy import deepcopy
from datetime import UTC, date, datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from laicai.market.catalog import CANDIDATE_ID, CatalogIdentityUnavailable
from laicai.market.history import HistoryRejected, MarketView
from laicai.platform.health import DependencyHealth
from laicai.research import routes

SNAPSHOT = "a" * 64
OBSERVATION = "b" * 64
CONTEXT = f"v1:{SNAPSHOT}:{OBSERVATION}:7"
EMPTY_STRATEGY_CONTEXT = f"v1:{SNAPSHOT}:none:7"
PRIVATE = "postgresql://private-user:private-password@private-host/private-db"
PATH = "/api/v1/strategies/ma-5-20"
FIXTURE_ID = "TEST:FIXED_MA"


@pytest.fixture
def client():
    app = FastAPI()
    app.state.engine = None
    app.include_router(routes.router, prefix="/api/v1")
    with TestClient(app) as result:
        yield result


@pytest.fixture
def observation():
    return SimpleNamespace(
        id=OBSERVATION,
        sequence=7,
        instrument_id=CANDIDATE_ID,
        strategy_version_id="ma-5-20/v1",
        kind="initialization",
        status="bullish",
        reason_code=None,
        decision_date=date(2026, 10, 9),
        observed_at=datetime(2026, 10, 11, 7, 1, 2, tzinfo=UTC),
        ma5=Decimal("4.28100000000000000000"),
        ma20=Decimal("4.19265000000000000000"),
        snapshot_id=SNAPSHOT,
        input_hash="c" * 64,
        run_id="published-run",
        attempt=2,
        revises_id=None,
    )


def install_view(monkeypatch, client, observation, *, mode="real", inputs=None):
    events = []
    instrument_id = FIXTURE_ID if mode == "fixture" else CANDIDATE_ID
    if observation is not None:
        observation.instrument_id = instrument_id
    snapshot = SimpleNamespace(
        id=SNAPSHOT,
        data_mode=mode,
        instrument_id=instrument_id,
        cutoff=datetime(2026, 10, 9, 8, tzinfo=UTC),
        decision_date=date(2026, 10, 9),
        input_hash="c" * 64,
    )
    context = CONTEXT if observation is not None else EMPTY_STRATEGY_CONTEXT
    view = MarketView(context, snapshot, observation, 7)
    state = SimpleNamespace(view=view, inputs=inputs, actual="laicai_test_fixed_strategy")
    state.fixture_identity = SimpleNamespace(
        id=FIXTURE_ID,
        symbol="FIXED_MA",
        venue="TEST",
        name="Fixed MA fixture",
        asset_type="etf",
        currency="CNY",
        timezone="UTC",
        verification_status="fixture",
        capabilities={},
    )

    class Connection:
        readonly = False
        in_transaction = False

        def __enter__(self):
            events.append("connection_enter")
            return self

        def __exit__(self, *_):
            events.append("connection_exit")

        def execution_options(self, **options):
            assert options == {"isolation_level": "REPEATABLE READ"}
            events.append("repeatable_read")
            return self

        @contextmanager
        def begin(self):
            self.in_transaction = True
            try:
                yield
            finally:
                self.in_transaction = False
                events.append("transaction_exit")

        def execute(self, statement):
            assert self.in_transaction
            assert str(statement) == "SET TRANSACTION READ ONLY"
            self.readonly = True
            events.append(str(statement))

    connection = Connection()
    engine = SimpleNamespace(
        url=SimpleNamespace(database=state.actual), connect=Mock(return_value=connection)
    )

    class Session:
        def __init__(self, bind, *, autoflush):
            assert bind is connection and autoflush is False
            self.bind = bind
            self.gets = []
            self.add = Mock(side_effect=AssertionError("No add"))
            self.flush = Mock(side_effect=AssertionError("No flush"))
            self.commit = Mock(side_effect=AssertionError("No session commit"))

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def scalar(self, statement):
            assert self.bind.in_transaction and self.bind.readonly
            assert str(statement) == "SELECT current_database()"
            events.append(str(statement))
            return state.actual

        def get(self, model, identifier):
            assert self.bind.in_transaction and self.bind.readonly
            if model is routes.Instrument:
                assert identifier == FIXTURE_ID
                return state.fixture_identity
            assert model is routes.DataSnapshot
            self.gets.append(identifier)
            return state.inputs

    session = Session(connection, autoflush=False)
    factory = Mock(return_value=session)
    monkeypatch.setattr(routes, "Session", factory)

    def read(received, instrument_id, exact_context):
        assert received is session and connection.in_transaction and connection.readonly
        assert instrument_id in {CANDIDATE_ID, FIXTURE_ID} and exact_context is not None
        events.append("exact_view")
        return state.view

    state.read = Mock(side_effect=read)
    monkeypatch.setattr(routes, "load_view", state.read)
    state.identity = Mock(return_value={"capabilities": {"research": {"status": "available"}}})
    monkeypatch.setattr(routes, "registered_instrument", state.identity)
    state.health = Mock(return_value=DependencyHealth(status="ready"))
    monkeypatch.setattr(routes, "database_health", state.health)
    client.app.state.engine = engine
    state.session, state.engine, state.events, state.factory = session, engine, events, factory
    return state


def get(client, *, context=CONTEXT, mode="real", **other):
    if mode == "fixture" and "instrument_id" not in other:
        other["instrument_id"] = FIXTURE_ID
    return client.get(PATH, params={"context": context, "data_mode": mode, **other})


def assert_error(response, status, code):
    assert response.status_code == status
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["detail"]["code"] == code
    assert PRIVATE not in response.text and "private-password" not in response.text


@pytest.mark.parametrize("mode", ["real", "fixture"])
@pytest.mark.parametrize("configured", [False, True])
def test_no_context_is_rules_only_and_never_checks_or_reads_a_database(
    monkeypatch, client, mode, configured
):
    if configured:
        client.app.state.engine = object()
    forbidden = Mock(side_effect=AssertionError("Rules must not inspect storage"))
    for name in ("database_health", "Session", "load_view", "registered_instrument"):
        monkeypatch.setattr(routes, name, forbidden)
    response = client.get(PATH, params={"data_mode": mode})
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    payload = response.json()
    assert payload == {
        "contract": "fixed-market-strategy/v1",
        "id": "ma-5-20",
        "strategy_version_id": "ma-5-20/v1",
        "instrument_id": CANDIDATE_ID,
        "data_mode": mode,
        "state": "rules_only",
        "view_context": None,
        "observation": None,
        "parameters": {"fast_period": 5, "slow_period": 20},
        "price_basis": "unadjusted",
        "rule": "MA5 > MA20 为偏多，否则中性；仅使用连续、已完成日线。",
        "output_type": "trend_observation",
        "limitations": ["不复权价格可能受除权除息影响", "不是交易信号或收益预测"],
    }
    forbidden.assert_not_called()


def test_test_target_rules_only_does_not_claim_or_read_synthetic_observations(monkeypatch, client):
    forbidden = Mock(side_effect=AssertionError("Static TEST rules must not read storage"))
    for name in ("database_health", "Session", "load_view", "registered_instrument"):
        monkeypatch.setattr(routes, name, forbidden)
    response = client.get(PATH, params={"data_mode": "fixture", "instrument_id": FIXTURE_ID})
    assert response.status_code == 200
    assert response.json()["instrument_id"] == FIXTURE_ID
    assert response.json()["state"] == "rules_only"
    assert response.json()["observation"] is None and response.json()["view_context"] is None
    forbidden.assert_not_called()


@pytest.mark.parametrize("kind", ["formal", "initialization"])
@pytest.mark.parametrize("mode", ["real", "fixture"])
def test_exact_observation_keeps_frozen_values_in_one_repeatable_read_only_transaction(
    monkeypatch, client, observation, kind, mode
):
    observation.kind = kind
    state = install_view(monkeypatch, client, observation, mode=mode)
    response = get(client, mode=mode)
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    payload = response.json()
    assert payload["state"] == "observed" and payload["data_mode"] == mode
    assert payload["view_context"]["id"] == CONTEXT
    saved = payload["observation"]
    assert saved["id"] == OBSERVATION and saved["kind"] == kind and saved["status"] == "bullish"
    assert saved["observed_at"] == "2026-10-11T07:01:02+00:00"
    assert saved["ma5"] == "4.281" and saved["ma20"] == "4.19265"
    assert "latest_observation" not in payload and "status" not in payload
    state.read.assert_called_once_with(
        state.session, FIXTURE_ID if mode == "fixture" else CANDIDATE_ID, CONTEXT
    )
    assert state.events == [
        "repeatable_read",
        "connection_enter",
        "SET TRANSACTION READ ONLY",
        "SELECT current_database()",
        "exact_view",
        "transaction_exit",
        "connection_exit",
    ]
    state.factory.assert_called_once()
    assert not state.session.gets
    state.session.add.assert_not_called()
    state.session.flush.assert_not_called()
    state.session.commit.assert_not_called()


def test_null_strategy_is_observed_context_not_a_neutral_judgment(monkeypatch, client):
    state = install_view(monkeypatch, client, None)
    response = get(client, context=EMPTY_STRATEGY_CONTEXT)
    assert response.status_code == 200
    assert response.json()["state"] == "observed" and response.json()["observation"] is None
    assert response.json()["view_context"]["strategy_result_id"] is None
    state.read.assert_called_once_with(state.session, CANDIDATE_ID, EMPTY_STRATEGY_CONTEXT)


def test_existing_old_context_never_borrows_a_newer_view(monkeypatch, client, observation):
    state = install_view(monkeypatch, client, observation)
    frozen = deepcopy(state.view)
    latest = MarketView(
        f"v1:{'d' * 64}:{'e' * 64}:8", state.view.snapshot, deepcopy(observation), 8
    )
    latest.strategy.status, latest.strategy.ma5 = "neutral", Decimal("0.1")

    def exact(_session, _instrument, requested):
        return frozen if requested == CONTEXT else latest

    state.read.side_effect = exact
    response = get(client)
    assert response.status_code == 200
    assert response.json()["observation"]["status"] == "bullish"
    assert response.json()["observation"]["ma5"] == "4.281"
    state.read.assert_called_once_with(state.session, CANDIDATE_ID, CONTEXT)


@pytest.mark.parametrize(
    "context",
    [
        "",
        " ",
        "latest",
        f"v1:{SNAPSHOT}:{OBSERVATION}:0",
        f"v1:{SNAPSHOT}:{OBSERVATION}:07",
        f"v1:{SNAPSHOT}:{OBSERVATION}:-1",
        f"v1:{SNAPSHOT}:{OBSERVATION}:9223372036854775808",
        f"v1:{SNAPSHOT.upper()}:{OBSERVATION}:7",
        f"v1:{SNAPSHOT}:{'g' * 64}:7",
        f"v1:{SNAPSHOT}:None:7",
        f"v1:{SNAPSHOT}:none:7:extra",
    ],
)
def test_malformed_or_noncanonical_context_rejected_before_storage(monkeypatch, client, context):
    forbidden = Mock(side_effect=AssertionError("Invalid context must not inspect storage"))
    monkeypatch.setattr(routes, "database_health", forbidden)
    response = get(client, context=context)
    assert_error(response, 400, "FIXED_STRATEGY_QUERY_INVALID")
    forbidden.assert_not_called()


@pytest.mark.parametrize(
    "query",
    [
        "context=x&context=y",
        "data_mode=real&data_mode=fixture",
        "instrument_id=XSHG%3A510300&instrument_id=XSHG%3A510300",
        "context=",
        "view_context=latest",
        "private_token=SECRET",
        "data_mode=",
        "data_mode=unavailable",
        "data_mode=REAL",
    ],
)
def test_unknown_duplicate_or_bad_query_is_closed_and_never_reads_database(
    monkeypatch, client, query
):
    read = Mock(side_effect=AssertionError("Bad query reached database"))
    monkeypatch.setattr(routes, "database_health", read)
    assert_error(client.get(f"{PATH}?{query}"), 400, "FIXED_STRATEGY_QUERY_INVALID")
    read.assert_not_called()


@pytest.mark.parametrize("instrument", ["", "TEST:other", "XSHE:510300", "UNKNOWN"])
def test_other_instrument_is_explicit_404_not_candidate_fallback(client, instrument):
    assert_error(get(client, instrument_id=instrument), 404, "INSTRUMENT_NOT_FOUND")


@pytest.mark.parametrize("database", ["laicai_daily", "laicai_testing", "contest"])
def test_fixture_requires_actual_separate_test_database_even_without_observation(
    monkeypatch, client, database
):
    state = install_view(monkeypatch, client, None, mode="fixture")
    state.engine.url.database = state.actual = database
    response = get(client, context=EMPTY_STRATEGY_CONTEXT, mode="fixture")
    assert_error(response, 403, "FIXTURE_TEST_DATABASE_REQUIRED")
    state.identity.assert_not_called()
    state.read.assert_not_called()


def test_connected_database_must_equal_configured_database_before_any_subject_read(
    monkeypatch, client, observation
):
    state = install_view(monkeypatch, client, observation)
    state.actual = "laicai_daily"
    assert_error(get(client), 503, "DATABASE_IDENTITY_MISMATCH")
    state.identity.assert_not_called()
    state.read.assert_not_called()


def test_research_disabled_revokes_exact_historical_observation(monkeypatch, client, observation):
    state = install_view(monkeypatch, client, observation)
    state.identity.return_value = {"capabilities": {"research": {"status": "disabled"}}}
    assert_error(get(client), 403, "RESEARCH_DISABLED")
    state.read.assert_not_called()


def test_fixture_context_cannot_use_the_real_candidate_even_in_a_test_database(
    monkeypatch, client, observation
):
    state = install_view(monkeypatch, client, observation)
    assert_error(
        get(client, mode="fixture", instrument_id=CANDIDATE_ID),
        403,
        "FIXTURE_TEST_INSTRUMENT_REQUIRED",
    )
    state.health.assert_not_called()
    state.read.assert_not_called()


def test_fixture_research_disabled_uses_actual_registered_capability(
    monkeypatch, client, observation
):
    state = install_view(monkeypatch, client, observation, mode="fixture")
    state.fixture_identity.capabilities = {
        "research": {
            "status": "disabled",
            "reason_code": "TEST_ONLY",
            "reason": "Synthetic research disabled",
        }
    }
    assert_error(get(client, mode="fixture"), 403, "RESEARCH_DISABLED")
    state.read.assert_not_called()


@pytest.mark.parametrize(
    "field,value",
    [
        ("id", "TEST:other"),
        ("venue", "XSHG"),
        ("symbol", "other"),
        ("verification_status", "verified"),
        ("name", " "),
        ("currency", "cny"),
        ("timezone", "INVALID_ZONE"),
        ("capabilities", {"research": {"status": "healthy"}}),
    ],
)
def test_fixture_identity_is_actual_canonical_and_explicitly_synthetic(
    monkeypatch, client, observation, field, value
):
    state = install_view(monkeypatch, client, observation, mode="fixture")
    setattr(state.fixture_identity, field, value)
    assert_error(get(client, mode="fixture"), 503, "CATALOG_UNAVAILABLE")
    state.read.assert_not_called()


def test_missing_fixture_identity_is_not_created_or_fallback_to_candidate(
    monkeypatch, client, observation
):
    state = install_view(monkeypatch, client, observation, mode="fixture")
    state.fixture_identity = None
    assert_error(get(client, mode="fixture"), 404, "INSTRUMENT_NOT_FOUND")
    state.read.assert_not_called()


@pytest.mark.parametrize(
    "identity", ["TEST:", "TEST:with space", "test:fixed", "TEST:../secret", "TEST:" + "a" * 48]
)
def test_noncanonical_fixture_identity_does_not_reach_storage(monkeypatch, client, identity):
    forbidden = Mock(side_effect=AssertionError("Bad fixture identity queried storage"))
    monkeypatch.setattr(routes, "database_health", forbidden)
    assert_error(get(client, mode="fixture", instrument_id=identity), 404, "INSTRUMENT_NOT_FOUND")
    forbidden.assert_not_called()


@pytest.mark.parametrize("mode", ["real", "fixture"])
def test_snapshot_mode_must_match_request_not_be_promoted(monkeypatch, client, observation, mode):
    install_view(monkeypatch, client, observation, mode="fixture" if mode == "real" else "real")
    assert_error(get(client, mode=mode), 409, "VIEW_CONTEXT_MISMATCH")


@pytest.mark.parametrize(
    "change",
    [
        "missing_view",
        "latest_view",
        "wrong_snapshot",
        "wrong_subject",
        "wrong_watermark",
        "missing_strategy",
    ],
)
def test_missing_old_context_and_mismatched_return_never_fallback(
    monkeypatch, client, observation, change
):
    state = install_view(monkeypatch, client, observation)
    if change == "missing_view":
        state.view = None
    elif change == "latest_view":
        state.view = MarketView("latest", state.view.snapshot, observation, 7)
    elif change == "wrong_snapshot":
        state.view.snapshot.id = "f" * 64
    elif change == "wrong_subject":
        state.view.snapshot.instrument_id = "TEST:other"
    elif change == "wrong_watermark":
        state.view = MarketView(CONTEXT, state.view.snapshot, observation, 8)
    else:
        state.view = MarketView(CONTEXT, state.view.snapshot, None, 7)
    assert_error(get(client), 409, "VIEW_CONTEXT_MISMATCH")
    assert state.read.call_count == 1


@pytest.mark.parametrize(
    "field,value",
    [
        ("instrument_id", "TEST:other"),
        ("strategy_version_id", "ma-3-10/v1"),
        ("kind", "backfill"),
        ("kind", "revision"),
        ("status", "unavailable"),
        ("sequence", 8),
        ("decision_date", date(2026, 10, 10)),
    ],
)
def test_explicit_observation_subject_version_and_formal_result_are_verified(
    monkeypatch, client, observation, field, value
):
    install_view(monkeypatch, client, observation)
    setattr(observation, field, value)
    assert_error(get(client), 409, "VIEW_CONTEXT_MISMATCH")


@pytest.mark.parametrize("change", [None, "mode", "subject", "id", "hash", "date"])
def test_older_effective_observation_checks_its_own_original_inputs(
    monkeypatch, client, observation, change
):
    observation.snapshot_id = "d" * 64
    inputs = SimpleNamespace(
        id=observation.snapshot_id,
        instrument_id=CANDIDATE_ID,
        data_mode="real",
        input_hash=observation.input_hash,
        decision_date=observation.decision_date,
    )
    state = install_view(monkeypatch, client, observation, inputs=inputs)
    if change == "mode":
        inputs.data_mode = "fixture"
    elif change == "subject":
        inputs.instrument_id = "TEST:other"
    elif change == "id":
        inputs.id = "e" * 64
    elif change == "hash":
        inputs.input_hash = "e" * 64
    elif change == "date":
        inputs.decision_date = date(2026, 10, 8)
    response = get(client)
    assert response.status_code == (200 if change is None else 409)
    assert state.session.gets == [observation.snapshot_id]


def test_missing_older_inputs_is_not_replaced_with_quote_snapshot(monkeypatch, client, observation):
    observation.snapshot_id = "d" * 64
    state = install_view(monkeypatch, client, observation)
    assert_error(get(client), 409, "VIEW_CONTEXT_MISMATCH")
    assert state.session.gets == [observation.snapshot_id]


def test_context_requires_configured_storage_not_rules_only_fallback(client):
    assert_error(get(client), 503, "DATABASE_NOT_CONFIGURED")


@pytest.mark.parametrize(
    "status,code",
    [("unreachable", "DATABASE_UNAVAILABLE"), ("schema_pending", "MIGRATIONS_REQUIRED")],
)
def test_unready_storage_is_static_unavailable_not_empty_observed(
    monkeypatch, client, observation, status, code
):
    state = install_view(monkeypatch, client, observation)
    state.health.return_value = DependencyHealth(status=status, reason_code=PRIVATE)
    assert_error(get(client), 503, code)
    state.engine.connect.assert_not_called()
    state.read.assert_not_called()


@pytest.mark.parametrize(
    "failure",
    [
        OperationalError("SELECT", {}, Exception(PRIVATE)),
        CatalogIdentityUnavailable(),
        RuntimeError(PRIVATE),
        HistoryRejected(PRIVATE),
    ],
)
def test_failures_are_controlled_no_store_and_never_leak_private_source_detail(
    monkeypatch, client, observation, failure
):
    state = install_view(monkeypatch, client, observation)
    state.read.side_effect = failure
    assert_error(
        get(client),
        409 if isinstance(failure, HistoryRejected) else 503,
        "VIEW_CONTEXT_MISMATCH"
        if isinstance(failure, HistoryRejected)
        else "CATALOG_UNAVAILABLE"
        if isinstance(failure, CatalogIdentityUnavailable)
        else "DATABASE_UNAVAILABLE",
    )


def test_unknown_strategy_404_never_reads_storage(monkeypatch, client):
    read = Mock(side_effect=AssertionError("Unknown strategy read storage"))
    monkeypatch.setattr(routes, "database_health", read)
    assert_error(client.get("/api/v1/strategies/unknown"), 404, "STRATEGY_NOT_FOUND")
    read.assert_not_called()


def test_simulation_creation_stays_rejected_independently_of_exact_observation(
    monkeypatch, client, observation
):
    from laicai.execution import accounts, benchmark_service, creation_routes, creation_service
    from laicai.execution.models import SimulationCommand
    from laicai.market.models import Instrument
    from laicai.research.strategies.models import StrategyRelease
    from laicai.research.strategies.service import templates

    state = install_view(monkeypatch, client, observation)
    assert get(client).json()["state"] == "observed"
    state.read.assert_called_once()
    config = deepcopy(templates()[0]["default_config"])
    config["instrument_ids"] = [CANDIDATE_ID]
    release = SimpleNamespace(
        id="11111111-1111-4111-8111-111111111111",
        version=1,
        config=config,
        config_hash=accounts.config_digest(config),
        code_hash=creation_service.registry.CODE_HASH,
        published_at=datetime(2026, 10, 1, tzinfo=UTC),
    )
    identity = SimpleNamespace(
        id=CANDIDATE_ID,
        venue="XSHG",
        currency="CNY",
        timezone="Asia/Shanghai",
        verification_status="verified",
        capabilities={"research": {"status": "available"}, "simulation": {"status": "disabled"}},
    )
    forbidden = Mock(side_effect=AssertionError("Research observation cannot authorize finance"))
    monkeypatch.setattr(benchmark_service, "create_pending_experiment", forbidden)
    monkeypatch.setattr(creation_service, "_load", forbidden)
    assert creation_service.readiness_service.READINESS_PROVIDERS.get(CANDIDATE_ID) is None
    sessions = []

    class CreationSession:
        """Detached SQL seam; normal creation admission and command checks remain real."""

        def __init__(self, bind=None, **options):
            self.add = Mock(side_effect=AssertionError("No account or command may be saved"))
            self.flush = Mock(side_effect=AssertionError("No financial flush"))
            sessions.append(self)

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def begin(self):
            return nullcontext()

        def begin_nested(self):
            return nullcontext()

        def get_bind(self):
            return SimpleNamespace(engine=state.engine)

        def get(self, model, identifier):
            if model is Instrument:
                assert identifier == CANDIDATE_ID
                return identity
            if model is StrategyRelease:
                assert identifier == release.id
                return release
            assert model is SimulationCommand
            return None

        def scalar(self, query):
            if str(query) == "SELECT current_database()":
                return state.actual
            if query.column_descriptions[0]["entity"] is Instrument:
                assert query.compile().params["id_1"] == CANDIDATE_ID
                assert query._for_update_arg is not None
                return identity
            assert query.column_descriptions[0]["entity"] is StrategyRelease
            return release

        def execute(self, query, parameters):
            assert str(query) == "SELECT pg_advisory_xact_lock(hashtextextended(:key, 91816))"
            assert parameters == {"key": "create:observation-is-not-permission"}

    monkeypatch.setattr(creation_routes, "Session", CreationSession)
    monkeypatch.setattr(creation_routes, "database_health", state.health)
    client.app.include_router(creation_routes.router, prefix="/api/v1")
    inputs = {
        "scope": "real",
        "release_id": release.id,
        "name": "Independent source check",
        "initial_cash": "100000.00",
        "execution_profile_id": "daily-next-open-eod/v1",
    }
    origin = "http://127.0.0.1:8000"
    headers = {"Origin": origin}
    check = client.post(origin + "/api/v1/simulations/creation-check", headers=headers, json=inputs)
    assert check.status_code == 200
    preview = check.json()
    assert preview["status"] == "blocked" and preview["creation_allowed"] is False
    assert {"category": "scope", "code": "REAL_SIMULATION_DISABLED"} in preview["reasons"]
    assert preview["execution"] is preview["check_id"] is preview["valid_until"] is None
    response = client.post(
        origin + "/api/v1/simulations",
        headers=headers,
        json={
            **inputs,
            "check_id": "a" * 64,
            "idempotency_key": "create:observation-is-not-permission",
            "confirmed": True,
        },
    )
    assert_error(response, 403, "CREATION_READINESS_BLOCKED")
    assert response.headers["x-content-type-options"] == "nosniff"
    forbidden.assert_not_called()
    state.read.assert_called_once()
    assert len(sessions) == 2
    for session in sessions:
        session.add.assert_not_called()
        session.flush.assert_not_called()
