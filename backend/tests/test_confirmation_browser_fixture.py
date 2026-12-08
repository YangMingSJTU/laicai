"""Safety contracts for the opt-in test helper, without opening ports or touching a database."""

import sys
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import confirmation_browser_fixture as fixture
import pytest


def test_fixture_research_is_explicitly_available_without_approving_real_simulation():
    class Captured(Exception):
        pass

    class Session:
        def add(self, row):
            assert row.id.startswith("TEST:") and row.verification_status == "fixture"
            assert row.capabilities["research"]["status"] == "available"
            assert row.capabilities["simulation"]["status"] == "disabled"
            assert row.capabilities["daily_bars"]["status"] == "disabled"
            raise Captured

    with pytest.raises(Captured):
        fixture._seed_one(
            Session(),
            label="explicit synthetic research",
            partial=True,
            decision_close=datetime(2026, 10, 8, 10, tzinfo=UTC),
        )


class FakeEngine:
    def __init__(self, configured, connected=None):
        self.url = SimpleNamespace(database=configured)
        self.connected = configured if connected is None else connected
        self.disposed = False
        self.connections = 0

    def connect(self):
        self.connections += 1
        return self

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        pass

    def scalar(self, _statement):
        return self.connected

    def dispose(self):
        self.disposed = True


def flags(monkeypatch):
    for name in fixture.ISOLATION_FLAGS:
        monkeypatch.setenv(name, "1")


@pytest.mark.parametrize("missing_flag", fixture.ISOLATION_FLAGS)
@pytest.mark.parametrize("value", [None, "0", "true"])
def test_both_exact_flags_are_required_before_connecting(monkeypatch, missing_flag, value):
    flags(monkeypatch)
    if value is None:
        monkeypatch.delenv(missing_flag)
    else:
        monkeypatch.setenv(missing_flag, value)

    def forbidden(_settings):
        raise AssertionError("disabled helper must not create an engine")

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
        ("laicai_preview", "laicai_preview", False, False),
        ("laicai_test_other", "laicai_test_other", False, False),
        (fixture.DATABASE, "laicai_preview", False, False),
    ],
)
def test_exact_configured_and_connected_database_are_bound(
    monkeypatch, configured, connected, development, accepted
):
    flags(monkeypatch)
    engine = FakeEngine(configured, connected)
    monkeypatch.setattr(fixture, "create_database_engine", lambda _settings: engine)
    monkeypatch.setattr(fixture, "database_health", lambda _engine: SimpleNamespace(status="ready"))
    if accepted:
        assert fixture.checked_engine(object(), development=development) is engine
        assert not engine.disposed
    else:
        with pytest.raises(RuntimeError):
            fixture.checked_engine(object(), development=development)
        assert engine.disposed


def test_unmigrated_database_cannot_seed(monkeypatch):
    flags(monkeypatch)
    engine = FakeEngine(fixture.DATABASE)
    monkeypatch.setattr(fixture, "create_database_engine", lambda _settings: engine)
    monkeypatch.setattr(
        fixture, "database_health", lambda _engine: SimpleNamespace(status="schema_pending")
    )
    with pytest.raises(RuntimeError, match="migrate"):
        fixture.checked_engine(object())
    assert engine.disposed


def test_owned_port_is_reserved_before_any_database_seed(monkeypatch):
    flags(monkeypatch)
    monkeypatch.setattr(sys, "argv", ["confirmation_browser_fixture.py"])
    monkeypatch.setattr(fixture.Path, "is_file", lambda _path: True)

    class OccupiedSocket:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def setsockopt(self, *_args):
            pass

        def bind(self, address):
            assert address == ("127.0.0.1", fixture.PORT)
            raise OSError("test port occupied")

    def forbidden(*_args, **_kwargs):
        raise AssertionError("port conflict must precede all database writes")

    monkeypatch.setattr(fixture.socket, "socket", lambda *_args: OccupiedSocket())
    monkeypatch.setattr(fixture, "seed", forbidden)
    with pytest.raises(OSError, match="occupied"):
        fixture.main()


def test_historical_test_clock_is_restored_even_when_seeding_fails(monkeypatch):
    original_strategy_clock = fixture.strategies.datetime
    original_account_clock = fixture.accounts.utc_now
    close = datetime(2026, 9, 17, 10, tzinfo=UTC)
    session = SimpleNamespace(add=lambda _row: None, flush=lambda: None)
    monkeypatch.setattr(fixture.strategies, "create_draft", lambda *_args: {"id": "draft"})
    monkeypatch.setattr(fixture.strategies, "validate_draft", lambda *_args: None)

    def publish(*_args):
        assert fixture.strategies.datetime.now(UTC) == close + timedelta(minutes=5)
        assert fixture.accounts.utc_now() == close + timedelta(minutes=5)
        return {"id": "release"}

    def reject_open(*_args, **_kwargs):
        assert fixture.accounts.utc_now() == close + timedelta(minutes=10)
        raise RuntimeError("synthetic opening interrupted")

    monkeypatch.setattr(fixture.strategies, "publish_draft", publish)
    monkeypatch.setattr(fixture.accounts, "open_account", reject_open)
    with pytest.raises(RuntimeError, match="interrupted"):
        fixture._seed_one(session, label="测试", partial=False, decision_close=close)
    assert fixture.strategies.datetime is original_strategy_clock
    assert fixture.accounts.utc_now is original_account_clock
