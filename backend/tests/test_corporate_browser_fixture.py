"""Pure safety checks: no real ports, processes, or database connections."""

import pickle
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from types import SimpleNamespace

import corporate_browser_fixture as fixture
import pytest
from test_confirmation_browser_fixture import FakeEngine


def flags(monkeypatch):
    for name in fixture.ISOLATION_FLAGS:
        monkeypatch.setenv(name, "1")


@pytest.mark.parametrize("missing_flag", fixture.ISOLATION_FLAGS)
@pytest.mark.parametrize("value", [None, "0", "true"])
def test_exact_flags_precede_engine_creation(monkeypatch, missing_flag, value):
    flags(monkeypatch)
    if value is None:
        monkeypatch.delenv(missing_flag)
    else:
        monkeypatch.setenv(missing_flag, value)

    def forbidden(*_args):
        pytest.fail("disabled helper reached the database")

    monkeypatch.setattr(fixture, "create_database_engine", forbidden)
    with pytest.raises(RuntimeError, match="both explicit"):
        fixture.checked_engine(object())


@pytest.mark.parametrize(
    "configured,connected,accepted",
    [
        (fixture.DATABASE, fixture.DATABASE, True),
        ("laicai_test_other", "laicai_test_other", False),
        ("laicai_test_actions_accepted20260921", "laicai_test_actions_accepted20260921", False),
        (fixture.DATABASE, "laicai_test_actions_accepted20260921", False),
        ("laicai_preview", "laicai_preview", False),
        (fixture.DATABASE, "laicai_preview", False),
    ],
)
def test_exact_configured_and_connected_database(monkeypatch, configured, connected, accepted):
    flags(monkeypatch)
    engine = FakeEngine(configured, connected)
    monkeypatch.setattr(fixture, "create_database_engine", lambda _settings: engine)
    monkeypatch.setattr(fixture, "database_health", lambda _engine: SimpleNamespace(status="ready"))
    if accepted:
        assert fixture.checked_engine(object()) is engine
        assert not engine.disposed
    else:
        with pytest.raises(RuntimeError):
            fixture.checked_engine(object())
        assert engine.disposed


def test_requires_current_schema(monkeypatch):
    flags(monkeypatch)
    engine = FakeEngine(fixture.DATABASE)
    monkeypatch.setattr(fixture, "create_database_engine", lambda _settings: engine)
    monkeypatch.setattr(
        fixture, "database_health", lambda _engine: SimpleNamespace(status="schema_pending")
    )
    with pytest.raises(RuntimeError, match="migrate"):
        fixture.checked_engine(object())
    assert engine.disposed


def test_exclusive_port_conflict_stops_before_seed(monkeypatch):
    flags(monkeypatch)
    monkeypatch.setattr(sys, "argv", ["corporate_browser_fixture.py"])
    monkeypatch.setattr(fixture.Path, "is_file", lambda _path: True)

    class OccupiedSocket:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def setsockopt(self, *_args):
            pass

        def bind(self, address):
            assert address == ("127.0.0.1", 8020)
            raise OSError("occupied")

    def forbidden(*_args, **_kwargs):
        pytest.fail("occupied port reached database seeding")

    monkeypatch.setattr(fixture.socket, "socket", lambda *_args: OccupiedSocket())
    monkeypatch.setattr(fixture, "seed", forbidden)
    with pytest.raises(OSError, match="occupied"):
        fixture.main()


def test_provider_closures_do_not_reuse_last_input():
    first, second = object(), object()
    providers = fixture._providers({"TEST:A": first, "TEST:B": second})
    assert providers["TEST:A"]() is first
    assert providers["TEST:B"]() is second
    with pytest.raises(TypeError):
        providers["TEST:C"] = object()


@dataclass(frozen=True)
class PortableFixture:
    timestamp: datetime


def test_historical_datetime_subclass_is_normalized_before_spawn():
    class HistoricalDateTime(datetime):
        pass

    value = {"TEST:time": (PortableFixture(HistoricalDateTime(2026, 9, 16, tzinfo=UTC)),)}
    with pytest.raises(AttributeError):
        pickle.dumps(value)
    portable = fixture._portable(value)
    assert portable == value
    assert type(portable["TEST:time"][0].timestamp) is datetime
    assert pickle.loads(pickle.dumps(portable)) == portable
