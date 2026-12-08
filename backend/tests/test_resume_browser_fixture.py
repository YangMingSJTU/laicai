"""Safety probes for private browser seeding; no network or database is opened."""

import sys
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
import resume_browser_fixture as fixture
from test_confirmation_browser_fixture import FakeEngine

from laicai.execution import accounts, kernel, readiness, resume_gate


def flags(monkeypatch):
    for name in fixture.ISOLATION_FLAGS:
        monkeypatch.setenv(name, "1")


@pytest.mark.parametrize("missing_flag", fixture.ISOLATION_FLAGS)
@pytest.mark.parametrize("value", [None, "0", "true"])
def test_exact_double_opt_in_precedes_any_database_connection(monkeypatch, missing_flag, value):
    flags(monkeypatch)
    if value is None:
        monkeypatch.delenv(missing_flag)
    else:
        monkeypatch.setenv(missing_flag, value)

    def forbidden(*args):
        pytest.fail("disabled helper reached the database")

    monkeypatch.setattr(fixture, "create_database_engine", forbidden)
    with pytest.raises(RuntimeError, match="both explicit"):
        fixture.checked_engine(object())


@pytest.mark.parametrize(
    "configured,connected,development,accepted",
    [
        (fixture.DATABASE, fixture.DATABASE, False, True),
        (fixture.DEVELOPMENT_DATABASE, fixture.DEVELOPMENT_DATABASE, True, True),
        (fixture.DEVELOPMENT_DATABASE, fixture.DEVELOPMENT_DATABASE, False, False),
        (fixture.DATABASE, fixture.DATABASE, True, False),
        ("laicai_test_other", "laicai_test_other", False, False),
        ("laicai_preview", "laicai_preview", False, False),
        (fixture.DATABASE, "laicai_preview", False, False),
    ],
)
def test_exact_database_name_and_actual_connection_must_both_match(
    monkeypatch, configured, connected, development, accepted
):
    flags(monkeypatch)
    engine = FakeEngine(configured, connected)
    monkeypatch.setattr(fixture, "create_database_engine", lambda settings: engine)
    monkeypatch.setattr(fixture, "database_health", lambda engine: SimpleNamespace(status="ready"))
    if accepted:
        assert fixture.checked_engine(object(), development=development) is engine
        assert not engine.disposed
    else:
        with pytest.raises(RuntimeError):
            fixture.checked_engine(object(), development=development)
        assert engine.disposed


def test_schema_must_be_current_before_seed(monkeypatch):
    flags(monkeypatch)
    engine = FakeEngine(fixture.DATABASE)
    monkeypatch.setattr(fixture, "create_database_engine", lambda settings: engine)
    monkeypatch.setattr(
        fixture, "database_health", lambda engine: SimpleNamespace(status="schema_pending")
    )
    with pytest.raises(RuntimeError, match="migrate"):
        fixture.checked_engine(object())
    assert engine.disposed


def test_reserved_port_conflict_stops_before_any_database_read_or_write(monkeypatch):
    flags(monkeypatch)
    monkeypatch.setattr(sys, "argv", ["resume_browser_fixture.py"])
    monkeypatch.setattr(fixture.Path, "is_file", lambda path: True)

    class OccupiedSocket:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def setsockopt(self, *args):
            pass

        def bind(self, address):
            assert address == ("127.0.0.1", 8018)
            raise OSError("occupied")

    def forbidden(*args, **kwargs):
        pytest.fail("port conflict reached database seed")

    monkeypatch.setattr(fixture.socket, "socket", lambda *args: OccupiedSocket())
    monkeypatch.setattr(fixture, "seed", forbidden)
    with pytest.raises(OSError, match="occupied"):
        fixture.main()


def test_no_arbitrary_port_or_clock_control_cli_is_accepted(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["resume_browser_fixture.py", "--port", "8000"])
    with pytest.raises(SystemExit):
        fixture.main()
    monkeypatch.setattr(sys, "argv", ["resume_browser_fixture.py", "--clock", "2030-01-01"])
    with pytest.raises(SystemExit):
        fixture.main()


def test_seed_clock_is_past_and_restored_even_when_account_creation_fails(monkeypatch):
    original_strategy_clock = fixture.strategies.datetime
    original_account_clock = accounts.utc_now
    original_providers, original_registry = resume_gate.PROVIDERS, resume_gate.TRUSTED_REGISTRY
    prepared_at = datetime(2026, 9, 20, 16, tzinfo=UTC)

    def interrupted(session, patcher, *, decision_close, now, intraday):
        assert intraday is True
        assert now == prepared_at - timedelta(minutes=2)
        assert decision_close == prepared_at + timedelta(hours=2)
        assert fixture.strategies.datetime.now(UTC) == now - timedelta(minutes=1)
        patcher.setattr(accounts, "utc_now", lambda: now)
        patcher.setattr(resume_gate, "PROVIDERS", {"TEST:temporary": object()})
        patcher.setattr(resume_gate, "TRUSTED_REGISTRY", readiness.TrustedRegistry())
        raise RuntimeError("seed interrupted")

    monkeypatch.setattr(fixture, "seed_account", interrupted)
    with pytest.raises(RuntimeError, match="interrupted"):
        fixture._seed_pair(object(), prepared_at)
    assert fixture.strategies.datetime is original_strategy_clock
    assert accounts.utc_now is original_account_clock
    assert resume_gate.PROVIDERS is original_providers
    assert resume_gate.TRUSTED_REGISTRY is original_registry


@pytest.mark.parametrize("hour", [0, 1, 5, 12, 23])
def test_explicit_fixture_sessions_do_not_become_overnight_at_utc_boundaries(hour):
    close = datetime(2026, 9, 20, hour, 1, tzinfo=UTC)
    old = kernel.Calendar(
        (kernel.Session(close - timedelta(hours=6), close),),
        close - timedelta(days=1),
        close + timedelta(days=1),
        close - timedelta(days=2),
    )
    transformed = fixture._intraday_calendar(old)
    assert transformed.sessions[0].opens_at.date() == close.date()
    assert transformed.sessions[0].opens_at < transformed.sessions[0].closes_at == close


def test_static_policy_enables_only_ready_account_and_clocks_are_real_before_checks(monkeypatch):
    prepared_at = datetime(2026, 9, 20, 16, tzinfo=UTC)
    original_account_clock, original_strategy_clock = accounts.utc_now, fixture.strategies.datetime
    original_providers, original_registry = resume_gate.PROVIDERS, resume_gate.TRUSTED_REGISTRY
    created, approved = [], []
    policy = readiness.TrustedRegistry()

    def fake_seed(session, patcher, *, decision_close, now, intraday):
        assert intraday is True
        number = len(created)
        item = SimpleNamespace(
            account_id=f"account-{number}",
            release_id=f"release-{number}",
            instrument_id=f"TEST:{number}",
            clock=SimpleNamespace(now=now),
            calendar=kernel.Calendar(
                (kernel.Session(decision_close - timedelta(hours=6), decision_close),),
                decision_close - timedelta(days=1),
                decision_close + timedelta(days=1),
                now,
            ),
        )
        patcher.setattr(accounts, "utc_now", lambda: now)
        patcher.setattr(resume_gate, "PROVIDERS", {item.instrument_id: lambda *args: None})
        created.append(item)
        return item

    def fake_approve(item, patcher):
        assert item.clock.now == prepared_at
        approved.append(item.instrument_id)
        patcher.setattr(
            resume_gate, "PROVIDERS", {item.instrument_id: lambda *args: ("static", "bundle")}
        )
        patcher.setattr(resume_gate, "TRUSTED_REGISTRY", policy)

    def check(session, account_id, *, scope):
        assert accounts.utc_now is original_account_clock
        assert fixture.strategies.datetime is original_strategy_clock
        assert set(resume_gate.PROVIDERS) == {"TEST:0"}
        assert resume_gate.TRUSTED_REGISTRY is policy
        if account_id == "account-1":
            return {"status": "blocked", "reasons": [{"code": "RESUME_EVIDENCE_MISSING"}]}
        return {
            "status": "ready",
            "revision": 1,
            "first_decision": {"closes_at": (prepared_at + timedelta(hours=2)).isoformat()},
        }

    monkeypatch.setattr(fixture, "seed_account", fake_seed)
    monkeypatch.setattr(fixture, "approve", fake_approve)
    monkeypatch.setattr(
        fixture, "_identity", lambda session, item, label: SimpleNamespace(id=item.instrument_id)
    )
    monkeypatch.setattr(fixture.account_views, "resume_check", check)
    monkeypatch.setattr(
        fixture.account_views,
        "list_accounts",
        lambda *args, **kwargs: {
            "items": [
                {"id": "account-0", "name": "Ready fixture"},
                {"id": "account-1", "name": "Blocked fixture"},
            ]
        },
    )
    identities, manifest, providers, returned_policy = fixture._seed_pair(
        SimpleNamespace(flush=lambda: None), prepared_at
    )
    assert len(identities) == 2 and approved == ["TEST:0"]
    assert set(providers) == {"TEST:0"} and returned_policy is policy
    with pytest.raises(TypeError):
        providers["TEST:1"] = lambda *args: None
    assert manifest["ready_account_name"] == "Ready fixture"
    assert manifest["blocked_account_name"] == "Blocked fixture"
    assert manifest["system_clock"] and not manifest["clock_control_exposed"]
    assert manifest["expected"]["order_count"] == 0
    assert (
        resume_gate.PROVIDERS is original_providers
        and resume_gate.TRUSTED_REGISTRY is original_registry
    )
