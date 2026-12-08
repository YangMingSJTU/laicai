"""Bounded dispatch, immutable opportunity and clock contracts without a database."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from resume_fixtures import fixture_rules
from sqlalchemy.dialects import postgresql

from laicai.execution import decision_jobs as jobs
from laicai.execution import kernel, replay
from laicai.research.strategies.schemas import StrategyConfig
from laicai.research.strategies.service import templates

NOW = datetime(2026, 9, 20, 12, tzinfo=UTC)


def config():
    return StrategyConfig.model_validate(templates()[0]["default_config"])


def test_config_accepts_explicit_strategy_role():
    expected_config = config()
    expected_rules = fixture_rules()
    row = SimpleNamespace(
        role="strategy",
        binding={
            "config": expected_config.model_dump(mode="json"),
            "rules": replay.encode(expected_rules),
        },
    )

    assert jobs._config(row) == (expected_config, expected_rules)


def test_config_rejects_benchmark_before_decoding_binding():
    row = SimpleNamespace(role="benchmark", binding={})

    with pytest.raises(jobs.DecisionRejected, match="^BENCHMARK_ACCOUNT_READ_ONLY$"):
        jobs._config(row)


def test_config_rejects_missing_role_without_defaulting_to_strategy():
    row = SimpleNamespace(
        binding={
            "config": config().model_dump(mode="json"),
            "rules": replay.encode(fixture_rules()),
        }
    )

    with pytest.raises(jobs.DecisionRejected, match="^DECISION_BINDING_INVALID$"):
        jobs._config(row)


def calendar():
    sessions = tuple(
        kernel.Session(NOW + timedelta(days=day), NOW + timedelta(days=day, hours=3))
        for day in range(4)
    )
    return kernel.Calendar(sessions, NOW, sessions[-1].closes_at, NOW - timedelta(days=1))


def window(**changes):
    return SimpleNamespace(
        **{
            "id": "d" * 64,
            "account_id": "fixture-account",
            "resume_fact_id": "a" * 64,
            "created_at": NOW,
            "decision_close": NOW + timedelta(hours=3),
            "window_start": NOW + timedelta(hours=3, minutes=30),
            "window_end": NOW + timedelta(hours=9),
            "opens_at": NOW + timedelta(days=1),
            "execution_closes_at": NOW + timedelta(days=1, hours=3),
            "status": "waiting",
            "next_check_at": NOW + timedelta(hours=3, minutes=30),
            "last_checked_at": None,
            "reason_code": None,
            "successor_reason_code": None,
            "order_id": None,
            "calendar": replay.encode(calendar()),
            "calendar_hash": replay.digest(calendar()),
            **changes,
        }
    )


def candidate(
    identifier,
    *,
    mode="fixture",
    instrument="TEST:DECISION",
    activated=True,
    initial_state="running",
    role="strategy",
):
    return SimpleNamespace(
        identifier=identifier,
        account_mode=mode,
        account_instrument=instrument,
        activated=activated,
        initial_state=initial_state,
        role=role,
    )


class FakeSession:
    def __init__(self, configured="laicai_preview", connected=None, rows=()):
        self.configured = configured
        self.connected = configured if connected is None else connected
        self.rows = [row if hasattr(row, "account_mode") else candidate(row) for row in rows]
        self.statement = None
        self.flushes = 0

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        pass

    def get_bind(self):
        return SimpleNamespace(
            engine=SimpleNamespace(url=SimpleNamespace(database=self.configured))
        )

    def scalar(self, _statement):
        return self.connected

    def scalars(self, statement):
        self.statement = statement
        allowed = statement.compile(dialect=postgresql.dialect()).params["data_mode_1"]
        assert allowed == (
            ["fixture", "real"] if "test" in self.configured.lower().split("_") else ["real"]
        )
        sql = str(
            statement.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})
        )
        assert "simulation_accounts.instrument_id LIKE 'TEST:%%'" in sql
        assert "simulation_accounts.instrument_id NOT LIKE 'TEST:%%'" in sql
        assert "simulation_facts.account_id = simulation_accounts.id" in sql and "EXISTS" in sql
        assert "simulation_accounts.role = 'strategy'" in sql and "projection" not in sql
        eligible = [
            row.identifier
            for row in self.rows
            if row.role == "strategy"
            and (row.initial_state == "running" or row.activated)
            and row.account_mode in allowed
            and (
                row.account_mode == "fixture"
                and row.account_instrument.startswith("TEST:")
                or row.account_mode == "real"
                and not row.account_instrument.startswith("TEST:")
            )
        ]
        return eligible[: statement._limit_clause.value]

    def flush(self):
        self.flushes += 1


def test_fixed_opportunity_and_exclusive_deadline():
    result = jobs.window_values(calendar(), config(), fixture_rules(), NOW + timedelta(hours=3))
    assert result == jobs.decision_context(window())
    assert set(result) == set(jobs.DECISION_FIELDS)


def test_near_original_open_is_rejected_not_skipped_to_later_open():
    first = kernel.Session(NOW, NOW + timedelta(hours=3))
    early = kernel.Session(first.closes_at + timedelta(minutes=20), NOW + timedelta(hours=6))
    later = kernel.Session(NOW + timedelta(days=1), NOW + timedelta(days=1, hours=3))
    supplied = kernel.Calendar((first, early, later), NOW, later.closes_at, NOW)
    with pytest.raises(jobs.DecisionRejected, match="DECISION_WINDOW_EMPTY"):
        jobs.window_values(supplied, config(), fixture_rules(), first.closes_at)


def test_cutoff_can_be_stricter_than_configured_deadline():
    first = kernel.Session(NOW, NOW + timedelta(hours=3))
    second = kernel.Session(NOW + timedelta(hours=5), NOW + timedelta(hours=8))
    supplied = kernel.Calendar((first, second), NOW, second.closes_at, NOW)
    result = jobs.window_values(supplied, config(), fixture_rules(), first.closes_at)
    assert result["window_end"] == second.opens_at - timedelta(minutes=15)


@pytest.mark.parametrize(
    "close,reason",
    [
        (NOW, "DECISION_CALENDAR_MISMATCH"),
        (NOW + timedelta(days=3, hours=3), "NEXT_COVERAGE_MISSING"),
    ],
)
def test_explicit_calendar_required_no_guessed_weekdays(close, reason):
    with pytest.raises(jobs.DecisionRejected, match=reason):
        jobs.window_values(calendar(), config(), fixture_rules(), close)


@pytest.mark.parametrize(
    "value", [None, 1, "2026", NOW.replace(tzinfo=None), NOW - timedelta(seconds=1)]
)
def test_invalid_and_regressed_clock_fails_closed(value):
    with pytest.raises(jobs.DecisionRejected, match="CLOCK_INVALID"):
        jobs._time(value, after=NOW)


@pytest.mark.parametrize("name", ["laicai_preview", "laicai_testing", "contest", "TESTING_DB"])
def test_non_test_database_quietly_disables_fixture_dispatch(monkeypatch, name):
    session = FakeSession(name, rows=(window().id,))
    monkeypatch.setattr(jobs, "Session", lambda _engine: session)
    monkeypatch.setattr(jobs, "dispatch", lambda *a: pytest.fail("copied TEST must not dispatch"))
    assert jobs.scan(object(), now=NOW) == {"checked": 0, "failed": 0}
    assert session.statement is not None
    assert session.statement.compile().params["data_mode_1"] == ["real"]


def test_connected_database_mismatch_is_an_error(monkeypatch):
    session = FakeSession("laicai_test_x", "laicai_preview")
    monkeypatch.setattr(jobs, "Session", lambda _engine: session)
    with pytest.raises(jobs.DecisionRejected, match="DATABASE_MISMATCH"):
        jobs.scan(object(), now=NOW)


def test_scan_is_bounded_fair_and_takes_no_row_locks(monkeypatch):
    session = FakeSession("laicai_test_x", rows=range(75))
    visited = []
    monkeypatch.setattr(jobs, "Session", lambda _engine: session)
    monkeypatch.setattr(
        jobs,
        "dispatch",
        lambda engine, identifier: visited.append(identifier) or identifier % 2 == 0,
    )
    assert jobs.scan(object(), now=NOW) == {"checked": 50, "failed": 25}
    assert visited == list(range(50))
    sql = str(
        session.statement.compile(
            dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
        )
    )
    assert "LIMIT 50" in sql and "FOR UPDATE" not in sql
    assert "ORDER BY decision_windows.next_check_at, decision_windows.id" in sql


def test_normal_scan_discovers_only_activated_real_strategy_namespace(monkeypatch):
    session = FakeSession(
        "laicai_preview",
        rows=(
            candidate("copied-test"),
            candidate(
                "real-original", mode="real", instrument="XSHG:510300", initial_state="created"
            ),
            candidate(
                "pending",
                mode="real",
                instrument="XSHG:510300",
                initial_state="created",
                activated=False,
            ),
            candidate("wrong-prefix", mode="real"),
            candidate("false-fixture", instrument="XSHG:510300"),
            candidate("passive", mode="real", instrument="XSHG:510300", role="benchmark"),
        ),
    )
    visited = []
    monkeypatch.setattr(jobs, "Session", lambda _: session)
    monkeypatch.setattr(jobs, "dispatch", lambda _e, identifier: visited.append(identifier) or True)
    assert jobs.scan(object(), now=NOW) == {"checked": 1, "failed": 0}
    assert visited == ["real-original"]


def test_missing_input_wait_is_bounded_and_deadline_checked_exactly():
    session, value = FakeSession(), window()
    at = value.window_start
    jobs.defer(session, value, now=at, reason_code="MISSING")
    assert value.status == "waiting_input"
    assert value.next_check_at == at + timedelta(minutes=15)
    jobs.defer(session, value, now=value.window_end - timedelta(minutes=2), reason_code="MISSING")
    assert value.next_check_at == value.window_end
    jobs.defer(session, value, now=value.window_end, reason_code="MISSING")
    assert value.status == "missed" and value.next_check_at is None
    assert value.order_id is None


@pytest.mark.parametrize("status", jobs.TERMINAL)
def test_terminal_outcomes_never_reopen(status):
    value = window(status=status)
    with pytest.raises(jobs.DecisionRejected, match="TERMINAL"):
        jobs.defer(FakeSession(), value, now=NOW, reason_code="ANY")
    with pytest.raises(jobs.DecisionRejected, match="TERMINAL"):
        jobs.finish(FakeSession(), value, now=NOW, status="no_trade")


@pytest.mark.parametrize(
    "status,order_id,reason",
    [
        ("submitted", None, "ORDER_ID_REQUIRED"),
        ("missed", "order", "ORDER_ID_UNEXPECTED"),
        ("waiting", None, "TERMINAL"),
    ],
)
def test_financial_outcome_requires_exact_order_binding(status, order_id, reason):
    with pytest.raises(jobs.DecisionRejected, match=reason):
        jobs.finish(FakeSession(), window(), now=NOW, status=status, order_id=order_id)


def test_advance_is_new_future_decision_not_expired_order_rollover(monkeypatch):
    value = window(status="submitted", order_id="original-order")
    row = SimpleNamespace(id=value.account_id, archived=False)
    monkeypatch.setattr(jobs, "current_epoch", lambda *_: SimpleNamespace(id=value.resume_fact_id))
    monkeypatch.setattr(jobs, "_running_epoch", lambda *_: True)
    monkeypatch.setattr(jobs, "_config", lambda _: (config(), fixture_rules()))
    monkeypatch.setattr(jobs, "_insert_window", lambda session, **kwargs: kwargs)
    at = NOW + timedelta(days=1, hours=8)
    result = jobs.advance(FakeSession(), value, row=row, now=at)
    assert result["decision"]["closes_at"] == NOW + timedelta(days=2, hours=3)
    assert result["decision"]["opens_at"] == NOW + timedelta(days=3)
    assert result["epoch"] == value.resume_fact_id
    assert value.status == "submitted" and value.order_id == "original-order"


def test_finite_coverage_keeps_previous_outcome_and_order(monkeypatch):
    value = window(status="submitted", order_id="original-order")
    monkeypatch.setattr(jobs, "current_epoch", lambda *_: SimpleNamespace(id=value.resume_fact_id))
    monkeypatch.setattr(jobs, "_running_epoch", lambda *_: True)
    monkeypatch.setattr(jobs, "_config", lambda _: (config(), fixture_rules()))
    assert (
        jobs.advance(
            FakeSession(),
            value,
            row=SimpleNamespace(id=value.account_id, archived=False),
            now=NOW + timedelta(days=2, hours=8),
        )
        is None
    )
    assert value.status == "submitted" and value.order_id == "original-order"
    assert value.reason_code is None and value.next_check_at is None
    assert value.successor_reason_code == "NEXT_COVERAGE_MISSING"


@pytest.mark.parametrize("status", ["submitted", "no_trade", "missed"])
def test_missing_successor_never_overwrites_the_completed_decision_reason(monkeypatch, status):
    value = window(
        status=status,
        reason_code="TARGET_ALREADY_MET" if status == "no_trade" else "ORIGINAL_REASON",
        order_id="original-order" if status == "submitted" else None,
    )
    original = value.reason_code
    monkeypatch.setattr(jobs, "current_epoch", lambda *_: SimpleNamespace(id=value.resume_fact_id))
    monkeypatch.setattr(jobs, "_running_epoch", lambda *_: True)
    monkeypatch.setattr(jobs, "_config", lambda _: (config(), fixture_rules()))
    assert (
        jobs.advance(
            FakeSession(),
            value,
            row=SimpleNamespace(id=value.account_id, archived=False),
            now=NOW + timedelta(days=2, hours=8),
        )
        is None
    )
    assert value.status == status and value.reason_code == original
    assert value.successor_reason_code == "NEXT_COVERAGE_MISSING"


def test_summary_exposes_outcome_and_successor_diagnostic_separately(monkeypatch):
    value = window(
        status="no_trade",
        reason_code="TARGET_ALREADY_MET",
        successor_reason_code="NEXT_COVERAGE_MISSING",
    )
    monkeypatch.setattr(jobs, "current_epoch", lambda *_: SimpleNamespace(id=value.resume_fact_id))
    result = jobs.summary(FakeSession(connected=value), value.account_id)
    assert result["status"] == "no_trade"
    assert result["reason_code"] == "TARGET_ALREADY_MET"
    assert result["successor_reason_code"] == "NEXT_COVERAGE_MISSING"


@pytest.mark.parametrize("change", ["archived", "paused", "old_epoch", "superseded", "waiting"])
def test_inactive_account_or_epoch_cannot_advance(monkeypatch, change):
    value = window(status=change if change in ("superseded", "waiting") else "missed")
    row = SimpleNamespace(id=value.account_id, archived=change == "archived")
    epoch = "old" if change == "old_epoch" else value.resume_fact_id
    monkeypatch.setattr(jobs, "current_epoch", lambda *_: SimpleNamespace(id=epoch))
    monkeypatch.setattr(jobs, "_running_epoch", lambda *_: change != "paused")
    assert jobs.advance(FakeSession(), value, row=row, now=NOW) is None


def test_running_state_uses_immutable_control_fact_not_projection():
    session = FakeSession(connected=SimpleNamespace(operation="state", payload={"state": "paused"}))
    assert jobs._running_epoch(session, "account", "epoch") is False
    session.connected = SimpleNamespace(operation="resume", id="epoch")
    assert jobs._running_epoch(session, "account", "epoch") is True
    session.connected = SimpleNamespace(operation="state", payload={"state": "running"})
    assert jobs._running_epoch(session, "account", "epoch") is True


def test_later_original_open_is_not_moved_by_longer_delay():
    supplied = calendar()
    changed = config().model_copy(update={"timing": replace_timing(config().timing, 180)})
    assert (
        jobs.window_values(supplied, changed, fixture_rules(), supplied.sessions[0].closes_at)[
            "opens_at"
        ]
        == supplied.sessions[1].opens_at
    )


def replace_timing(timing, minutes):
    return timing.model_copy(update={"delay_minutes": minutes})
