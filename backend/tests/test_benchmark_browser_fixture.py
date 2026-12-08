"""Pure pytest checks plus explicit manual, rolled-back spawn diagnostics.

The collected tests never connect a database or start a live service.
"""

import pickle
import sys
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

import benchmark_browser_fixture as fixture
import pytest
from test_confirmation_browser_fixture import FakeEngine


def probe_worker_setup(connection, identifiers, children, supplied, registry, finals, queue):
    """Manual read-only spawn diagnostic; every financial entry is replaced before use."""
    with (
        patch.object(fixture, "_enqueue_owned", lambda *_: 0),
        patch.object(fixture, "_consume_queue", lambda *_: None),
        patch.object(fixture.corporate_jobs, "dispatch", lambda *_: True),
    ):
        fixture._dispatch_worker(
            connection, identifiers, children, supplied, registry, finals, queue
        )


def probe_worker_enqueue_rollback(
    connection, identifiers, children, supplied, registry, finals, queue
):
    """Manual diagnostic: real enqueue inside rollback, no queue consumption/actions."""
    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from laicai.execution.models import SimulationConfirmationRun

    def enqueue_rollback(engine, task, children):
        session = Session(engine)
        try:
            for identifier in children:
                run = session.scalar(
                    select(SimulationConfirmationRun)
                    .where(SimulationConfirmationRun.account_id == identifier)
                    .with_for_update()
                )
                fixture.confirmation_jobs._enqueue(
                    session, run, task, fixture.confirmation_jobs.utc_now()
                )
            return len(children)
        finally:
            session.rollback()
            session.close()

    with (
        patch.object(fixture, "_enqueue_owned", enqueue_rollback),
        patch.object(fixture, "_consume_queue", lambda *_: None),
        patch.object(fixture.corporate_jobs, "dispatch", lambda *_: True),
    ):
        fixture._dispatch_worker(
            connection, identifiers, children, supplied, registry, finals, queue
        )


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
        ("laicai_test_benchmark_work20260921", "laicai_test_benchmark_work20260921", False),
        ("laicai_test_benchmark_accepted20260921", "laicai_test_benchmark_accepted20260921", False),
        (
            "laicai_test_benchmark_accepted_final20260921",
            "laicai_test_benchmark_accepted_final20260921",
            False,
        ),
        ("laicai_test_pipeline20260916", "laicai_test_pipeline20260916", False),
        ("laicai_test_other", "laicai_test_other", False),
        (fixture.DATABASE, "laicai_test_other", False),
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
    monkeypatch.setattr(sys, "argv", ["benchmark_browser_fixture.py"])
    monkeypatch.setattr(fixture.Path, "is_file", lambda _path: True)

    class OccupiedSocket:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def setsockopt(self, *_args):
            pass

        def bind(self, address):
            assert address == ("127.0.0.1", 8021)
            raise OSError("occupied")

    def forbidden(*_args, **_kwargs):
        pytest.fail("occupied port reached database seeding")

    monkeypatch.setattr(fixture.socket, "socket", lambda *_args: OccupiedSocket())
    monkeypatch.setattr(fixture, "seed", forbidden)
    with pytest.raises(OSError, match="occupied"):
        fixture.main()


def test_missing_build_stops_before_port_or_seed(monkeypatch):
    flags(monkeypatch)
    monkeypatch.setattr(sys, "argv", ["benchmark_browser_fixture.py"])
    monkeypatch.setattr(fixture.Path, "is_file", lambda _path: False)
    monkeypatch.setattr(fixture, "seed", lambda *_: pytest.fail("missing build reached seed"))
    monkeypatch.setattr(
        fixture.socket, "socket", lambda *_: pytest.fail("missing build bound port")
    )
    with pytest.raises(RuntimeError, match="build frontend"):
        fixture.main()


@pytest.mark.parametrize("port", ["8000", "8020", "8022"])
def test_only_owned_port_is_accepted(monkeypatch, port):
    monkeypatch.setattr(sys, "argv", ["benchmark_browser_fixture.py", "--port", port])
    with pytest.raises(SystemExit):
        fixture.main()


def test_no_development_or_clock_override_is_accepted(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["benchmark_browser_fixture.py", "--development"])
    with pytest.raises(SystemExit):
        fixture.main()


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


def test_provider_values_are_distinct_and_mapping_is_read_only():
    first, second = object(), object()
    providers = fixture._providers({"TEST:A": first, "TEST:B": second})
    assert providers["TEST:A"]() is first
    assert providers["TEST:B"]() is second
    with pytest.raises(TypeError):
        providers["TEST:C"] = object()


class Endpoint:
    def __init__(self, result=None, ready=True):
        self.result, self.ready, self.closed = result, ready, False

    def poll(self, timeout):
        assert timeout <= 60
        return self.ready

    def recv(self):
        return self.result

    def send(self, result):
        self.result = result

    def close(self):
        self.closed = True


@pytest.mark.parametrize("outcome", ["success", "timeout", "failed", "dispatch", "clock", "start"])
def test_owned_process_and_pipe_cleanup(monkeypatch, outcome):
    result = {"system_clock": True, "outcomes": {"owned": True}}
    if outcome == "failed":
        result = {"error_type": "RuntimeError"}
    if outcome == "dispatch":
        result["outcomes"]["owned"] = False
    if outcome == "clock":
        result["system_clock"] = False
    reader, writer = Endpoint(result, outcome != "timeout"), Endpoint()

    class Process:
        def __init__(self):
            self.alive = False
            self.closed = False
            self.terminated = self.killed = False
            self.exitcode = 0

        def start(self):
            if outcome == "start":
                raise RuntimeError("spawn failed")
            self.alive = outcome == "timeout"

        def join(self, timeout):
            assert timeout <= 60

        def is_alive(self):
            return self.alive

        def terminate(self):
            self.terminated = True
            # Exercise forced kill when graceful termination does not finish.

        def kill(self):
            self.alive = False
            self.killed = True

        def close(self):
            self.closed = True

    process = Process()

    def make_process(**kwargs):
        assert kwargs["target"] is fixture._dispatch_worker
        assert kwargs["daemon"] is True
        return process

    context = SimpleNamespace(Pipe=lambda **_: (reader, writer), Process=make_process)
    monkeypatch.setattr(fixture.multiprocessing, "get_context", lambda kind: context)
    if outcome == "success":
        assert fixture.run_worker((), (), {}, (), (), "owned") is result
    else:
        with pytest.raises(RuntimeError):
            fixture.run_worker((), (), {}, (), (), "owned")
    assert reader.closed and writer.closed and process.closed
    assert not process.is_alive()
    if outcome == "timeout":
        assert process.terminated and process.killed


def test_spawned_worker_rejects_non_system_clock_before_database(monkeypatch):
    monkeypatch.setattr(fixture.accounts, "utc_now", lambda: datetime.now(UTC) + timedelta(days=1))
    monkeypatch.setattr(fixture, "checked_engine", lambda _: pytest.fail("patched worker hit DB"))
    connection = Endpoint()
    fixture._dispatch_worker(connection, (), (), {}, (), (), "owned")
    assert connection.result["error_type"] == "RuntimeError"
    assert connection.result["stage"] == "clock"
    assert connection.result["trace"][-1]["file"] == "benchmark_browser_fixture.py"
    assert connection.closed


def test_worker_errors_never_send_connection_credentials(monkeypatch):
    def denied(_settings):
        raise RuntimeError("postgresql://user:do-not-expose@example/private")

    monkeypatch.setattr(fixture, "checked_engine", denied)
    connection = Endpoint()
    fixture._dispatch_worker(connection, (), (), {}, (), (), "owned")
    assert connection.result["error_type"] == "RuntimeError"
    assert connection.result["stage"] == "database_gate"
    assert "do-not-expose" not in repr(connection.result)
    assert connection.closed


def test_safe_trace_never_contains_message_source_line_or_local_variables():
    secret = "credential-must-not-appear"
    try:
        raise ValueError(secret)
    except ValueError as error:
        result = fixture.safe_error(error, stage="probe")
    assert result["error_type"] == "ValueError" and result["stage"] == "probe"
    assert len(result["trace"]) == 1
    assert set(result["trace"][0]) == {"file", "function", "lineno"}
    assert result["trace"][0]["file"] == "test_benchmark_browser_fixture.py"
    assert secret not in repr(result)


def test_connector_cause_is_limited_to_type_and_sqlstate():
    class DatabaseFailure(Exception):
        sqlstate = "22023"

    try:
        try:
            raise DatabaseFailure("private SQL and credentials")
        except DatabaseFailure as cause:
            raise RuntimeError("outer private payload") from cause
    except RuntimeError as error:
        result = fixture.safe_error(error, stage="enqueue")
    assert result["causes"] == [{"error_type": "DatabaseFailure", "sqlstate": "22023"}]
    assert "private" not in repr(result)


def test_custom_queue_fits_procrastinate_notification_channel_byte_limit():
    identifiers = ("strategy-child-a", "strategy-child-b", "strategy-child-c")
    queue = fixture.confirmation_queue(identifiers)
    channel = "procrastinate_queue_v1#" + queue
    assert queue.startswith("bm_") and len(queue) == 27
    assert len(channel.encode("utf-8")) <= 63
    assert queue == fixture.confirmation_queue(identifiers)
    assert queue != fixture.confirmation_queue((*identifiers[:2], "different-child"))
    # Regression: the first helper used this legal queue name but an illegal
    # PostgreSQL NOTIFY channel after Procrastinate prepended its namespace.
    previous = "procrastinate_queue_v1#benchmark_acceptance_" + "a" * 24
    assert len(previous.encode("utf-8")) > 63


def test_financial_fingerprint_uses_internal_account_summary_fields():
    value = {
        "revision": 1,
        "state_hash": "a" * 64,
        "cash": "100000",
        "available_cash": "0",
        "frozen_cash": "100000",
        "fees": "0",
        "positions": [],
        "orders": [],
        "event_count": 1,
    }
    assert fixture._financial(value) == value


def test_expected_financial_contract_matches_nested_benchmark_read_model():
    parents = {
        mode: {"desired_state": "paused", "cash": "100000", "orders": []} for mode in fixture.MODES
    }
    reports = {}
    for mode, status, reason in (
        ("paid", "partial_cancelled", None),
        ("pending", "pending", "OPEN_EVIDENCE_MISSING"),
        ("blocked", "accepted", "CORPORATE_EVIDENCE_MISSING"),
    ):
        child = {
            **fixture.EXPECTED[mode],
            "fees": "20" if mode == "paid" else "0",
            "positions": [],
            "orders": [
                {
                    "status": status,
                    "quantity": "500",
                    "filled_quantity": "200",
                    "confirmation": {
                        "status": "succeeded" if mode == "paid" else "waiting_evidence",
                        "reason_code": reason,
                    },
                }
            ],
            "corporate": {
                "net_dividend_paid": "180",
                "dividend_tax_paid": "20",
                "receivables": "0",
                "payables": "0",
            },
        }
        if mode == "paid":
            child["positions"] = [
                {"instrument_id": "TEST:paid", "quantity": "400", "cost": "20020"}
            ]
        reports[mode] = {"instrument_id": "TEST:" + mode, "pair": {"account": child}}
    fixture._assert_outcomes(reports, parents)
    reports["paid"]["pair"]["account"]["cash"] = "79980"
    with pytest.raises(RuntimeError, match="cash expectation"):
        fixture._assert_outcomes(reports, parents)
