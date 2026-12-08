"""Synthetic session/engine seams only; no PG or actual real-source positive."""

import copy
import logging
from contextlib import nullcontext
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace

import pytest
from real_finance_packet_test_inputs import RECEIVED
from sqlalchemy.dialects import postgresql
from sqlalchemy.pool import QueuePool
from test_real_finance_packet_contract import inputs as inputs

from laicai.execution import real_finance_packet_read as reader
from laicai.market import calendar_receipt_contract as capture_contract
from laicai.market.collection import calendar_for_capture
from laicai.market.models import (
    CalendarSnapshot,
    DataSnapshot,
    Instrument,
    Observation,
    StrategyVersion,
)
from laicai.platform.config import Settings
from laicai.research.pipeline import digest


def _sql(statement):
    return str(statement.compile(dialect=postgresql.dialect())).lower()


class SyntheticSession:
    def __init__(self, inputs):
        self.queries = []
        self.publication_reads = 0
        projection = inputs["projection"]
        self.snapshot = SimpleNamespace(**projection.snapshot.model_dump(mode="python"))
        self.calendar = SimpleNamespace(**projection.calendar.model_dump(mode="python"))
        calendar_json = projection.calendar.model_dump(mode="json")
        self.calendar.sessions = copy.deepcopy(calendar_json["sessions"])
        self.calendar.evidence = copy.deepcopy(calendar_json["evidence"])
        self.receipt = copy.deepcopy(inputs["calendar_receipt"])
        self.publisher = SimpleNamespace(**copy.deepcopy(inputs["publication"]))
        self.strategy = SimpleNamespace(**copy.deepcopy(inputs["source_strategy"]))
        self.instrument = SimpleNamespace(
            id="XSHG:510300",
            symbol="510300",
            venue="XSHG",
            name="TEST:parser metadata only",
            asset_type="etf",
            currency="CNY",
            timezone="Asia/Shanghai",
            verification_status="verified",
            capabilities={
                "daily_bars": {
                    "status": "available",
                    "reason_code": "TEST_ONLY",
                    "reason": "closed unit input",
                }
            },
        )
        self.bars = [
            SimpleNamespace(**row.bar.model_dump(mode="python")) for row in projection.rows
        ]
        self.members = [
            (projection.snapshot.id, row.position, row.bar.id) for row in projection.rows
        ]
        self.objects = {
            (Instrument, self.instrument.id): self.instrument,
            (DataSnapshot, self.snapshot.id): self.snapshot,
            (CalendarSnapshot, self.calendar.id): self.calendar,
            (StrategyVersion, self.strategy.id): self.strategy,
            (Observation, self.publisher.id): self.publisher,
        }

    def get(self, model, key):
        self.queries.append(("get", model.__name__, key))
        return self.objects.get((model, key))

    def scalar(self, statement):
        sql = _sql(statement)
        self.queries.append(sql)
        assert "for update" not in sql and "insert " not in sql
        if "max(observations.sequence)" in sql:
            return 41
        assert (
            "order by observations.sequence desc" in sql and "status" not in sql.split("where")[1]
        )
        self.publication_reads += 1
        return self.publisher

    def scalars(self, statement):
        sql = _sql(statement)
        self.queries.append(sql)
        assert "from bar_revisions" in sql and "for update" not in sql
        return self.bars

    def execute(self, statement):
        sql = _sql(statement)
        self.queries.append(sql)
        assert "join " not in sql and "for update" not in sql
        if "from calendar_snapshots" in sql:
            assert statement.compile().params == {"id_1": self.snapshot.calendar_id}
            return Result(copy.deepcopy(vars(self.calendar)))
        if "from market_calendar_collection_receipts" in sql:
            return Result(copy.deepcopy(self.receipt))
        assert "snapshot_bars.position" in sql and "join " not in sql and "for update" not in sql
        assert statement._limit_clause.value == 5001
        return self.members


def _fixed(session, inputs):
    return reader._fixed_packet(
        session,
        identity=inputs["database_identity"],
        snapshot_id=inputs["projection"].snapshot.id,
        view_context=inputs["view_context"],
        calendar_receipt_id=inputs["calendar_receipt"]["id"],
        read_started_at=RECEIVED + timedelta(seconds=10),
    )


def test_complete_fixed_originals_from_synthetic_session_are_bound_without_writes(inputs):
    session = SyntheticSession(inputs)
    packet = _fixed(session, inputs)
    assert packet.close_projection == inputs["projection"]
    assert packet.source_publication.id == session.publisher.id
    assert packet.source_strategy.code_hash == inputs["source_strategy"]["code_hash"]
    assert session.publication_reads == 1
    assert all("for update" not in item for item in session.queries if isinstance(item, str))


@pytest.mark.parametrize(
    "failure",
    [
        "bad_latest",
        "missing_tail",
        "duplicate",
        "gap",
        "foreign_member",
        "wrong_raw_seal",
        "calendar_gap",
        "fixture",
        "future",
    ],
)
def test_bad_latest_and_complete_hidden_members_reject_without_older_fallback(inputs, failure):
    session = SyntheticSession(inputs)
    if failure == "bad_latest":
        session.publisher.status = "unavailable"
    elif failure == "missing_tail":
        session.members = session.members[:-1]
        session.bars = session.bars[:-1]
    elif failure == "duplicate":
        session.members[-1] = session.members[0]
    elif failure == "gap":
        session.members[4] = (session.snapshot.id, 77, session.members[4][2])
    elif failure == "foreign_member":
        session.members[4] = ("f" * 64, session.members[4][1], session.members[4][2])
    elif failure == "wrong_raw_seal":
        session.bars[0].content_hash = "a" * 64
    elif failure == "calendar_gap":
        session.calendar.sessions = session.calendar.sessions[:-1]
    elif failure == "fixture":
        session.snapshot.data_mode = "fixture"
    else:
        session.publisher.observed_at = RECEIVED + timedelta(days=1)
    with pytest.raises(ValueError):
        _fixed(session, inputs)
    assert session.publication_reads <= 1


@pytest.mark.parametrize(
    "failure",
    [
        "bar_cap",
        "calendar_cap",
        "reference_wrong_subject",
        "reference_unavailable",
        "permission",
        "policy",
    ],
)
def test_caps_references_and_current_withdrawals_reject_before_candidate(
    inputs, monkeypatch, failure
):
    session = SyntheticSession(inputs)
    if failure == "bar_cap":
        session.members = [(session.snapshot.id, index, "a" * 64) for index in range(5001)]
    elif failure == "calendar_cap":
        session.calendar.sessions = [{}] * 10001
    elif failure.startswith("reference"):
        inputs["view_context"] = inputs["view_context"].replace(
            ":none:", f":{session.publisher.id}:"
        )
        session.publisher.kind = "formal"
        if failure == "reference_wrong_subject":
            session.publisher.instrument_id = "TEST:closed-invalid-reference"
        else:
            session.publisher.status = "unavailable"
    elif failure == "permission":
        session.instrument.capabilities["daily_bars"]["status"] = "disabled"
    else:
        monkeypatch.setattr(reader.source_policy, "REAL_SOURCE_APPROVALS", {})
    with pytest.raises(ValueError):
        _fixed(session, inputs)


class Result:
    def __init__(self, value):
        self.value = value

    def one(self):
        return self.value

    def mappings(self):
        return self

    def one_or_none(self):
        return self.value

    def scalars(self):
        return self

    def all(self):
        return self.value


class Connection:
    def __init__(self, identity, events):
        self.identity = tuple(identity.values())
        self.events = events
        self.close_fails = False

    def __enter__(self):
        self.events.append("connection-enter")
        return self

    def __exit__(self, *args):
        self.events.append("connection-exit")
        if self.close_fails:
            raise RuntimeError("private driver connection-close text")

    def begin(self):
        return Transaction(self.events)

    def execute(self, statement):
        sql = str(statement).lower()
        self.events.append(sql)
        if "pg_control_system" in sql:
            return Result((*self.identity, self.identity[2], self.identity[3]))
        if "transaction_read_only" in sql:
            return Result(("on", "repeatable read"))
        if "alembic_version" in sql:
            return Result([reader.SCHEMA_REVISION])
        assert sql in (
            "set transaction isolation level repeatable read read only",
            "set local time zone 'utc'",
        )
        return Result(None)


class Transaction:
    def __init__(self, events):
        self.events = events

    def __enter__(self):
        self.events.append("transaction-enter")

    def __exit__(self, *args):
        self.events.append("transaction-exit")


class BoundSession:
    def __init__(self, *, bind, autoflush):
        assert not autoflush
        self.events = bind.events
        self.no_autoflush = nullcontext()

    def __enter__(self):
        self.events.append("session-enter")
        return self

    def __exit__(self, *args):
        self.events.append("session-exit")


@pytest.fixture
def lifecycle(inputs, monkeypatch):
    events = []
    connection = Connection(inputs["database_identity"], events)
    pool_logger = logging.Logger("TEST:packet-reader-pool", level=logging.ERROR)
    pool_logger.addHandler(logging.NullHandler())
    connection.pool_logger = pool_logger
    connection.original_fixed = reader._fixed_packet
    engine = SimpleNamespace(
        connect=lambda: connection,
        pool=SimpleNamespace(logger=SimpleNamespace(logger=pool_logger)),
    )
    original_witness = reader.PoolReadWitness

    class ClosedFixtureWitness:
        def attach(self):
            pass

        def finish(self):
            return True

    # This exact injected engine has no SQLAlchemy pool. Its original lifecycle
    # assertions remain separate from real Engine/QueuePool return evidence.
    monkeypatch.setattr(
        reader,
        "PoolReadWitness",
        lambda pool: ClosedFixtureWitness() if pool is engine.pool else original_witness(pool),
    )
    original_driver_witness = reader.PacketDriverCloseWitness
    monkeypatch.setattr(
        reader,
        "PacketDriverCloseWitness",
        lambda actual: (
            ClosedFixtureWitness() if actual is engine else original_driver_witness(actual)
        ),
    )
    monkeypatch.setattr(reader, "create_database_engine", lambda settings: engine)
    monkeypatch.setattr(reader, "Session", BoundSession)
    monkeypatch.setattr(
        reader, "_fixed_packet", lambda *args, **kwargs: "synthetic-packet-sentinel"
    )
    monkeypatch.setattr(
        reader, "dispose_checked", lambda value: events.append("dispose-confirmed") or True
    )
    for key in list(reader.os.environ):
        if key.upper().startswith("PG"):
            monkeypatch.delenv(key)
    settings = Settings(
        database_url="postgresql+psycopg://laicai_test_operator:TEST-SECRET@127.0.0.1:25432/laicai_test_packet_unit"
    )
    return settings, connection, events


def _read(settings, inputs):
    return reader.read_candidate(
        settings,
        instrument_id="XSHG:510300",
        snapshot_id=inputs["projection"].snapshot.id,
        view_context=inputs["view_context"],
        calendar_receipt_id=inputs["calendar_receipt"]["id"],
    )


@pytest.mark.parametrize("phase", ["session", "transaction", "connection"])
def test_swallowed_pool_error_before_dispose_never_returns_candidate(
    inputs, lifecycle, monkeypatch, phase
):
    settings, connection, events = lifecycle

    def swallowed(_self, *args):
        events.append("swallowed-pool-error")
        connection.pool_logger.error("private swallowed pool diagnostic: %s", "TEST:secret")

    monkeypatch.setattr(
        {"session": BoundSession, "transaction": Transaction, "connection": Connection}[phase],
        "__exit__",
        swallowed,
    )
    with pytest.raises(reader.ReadRejected, match="CLEANUP_UNCONFIRMED"):
        _read(settings, inputs)
    assert events[-1] == "dispose-confirmed"


def test_pool_witness_keeps_only_a_boolean_and_never_record_message_arguments():
    witness = reader._PoolCleanupWitness()
    try:
        record = logging.LogRecord(
            "TEST:pool",
            logging.ERROR,
            "TEST:path",
            1,
            "PRIVATE_MESSAGE_%s",
            ("PRIVATE_ARGUMENT",),
            None,
        )
        witness.emit(record)
        assert witness.failed is True
        assert not {"record", "message", "msg", "args", "exc_info"} & set(vars(witness))
        assert "PRIVATE" not in repr(vars(witness))
    finally:
        witness.close()


def test_warning_level_pool_record_does_not_withdraw_success(inputs, lifecycle, monkeypatch):
    settings, connection, _ = lifecycle
    connection.pool_logger.setLevel(logging.DEBUG)

    def warning(_self, *args):
        connection.pool_logger.warning("TEST: warning severity is not cleanup failure")

    monkeypatch.setattr(Connection, "__exit__", warning)
    assert _read(settings, inputs).packet == "synthetic-packet-sentinel"
    assert len(connection.pool_logger.handlers) == 1


@pytest.mark.parametrize("phase", ["install", "partial_install", "remove", "close"])
def test_pool_handler_setup_or_teardown_failure_cannot_return_candidate(
    inputs, lifecycle, monkeypatch, phase
):
    settings, connection, events = lifecycle
    logger = connection.pool_logger
    original_add, original_remove = logger.addHandler, logger.removeHandler
    original_class = reader._PoolCleanupWitness
    captured = []

    class Witness(original_class):
        def __init__(self):
            super().__init__()
            captured.append(self)
            self.fail_close_once = phase == "close"

        def close(self):
            events.append("witness-close-attempt")
            super().close()
            if self.fail_close_once:
                self.fail_close_once = False
                raise RuntimeError("private witness close diagnostic")

    def add(handler):
        if phase == "partial_install":
            original_add(handler)
        if phase in {"install", "partial_install"}:
            raise RuntimeError("private install diagnostic")
        original_add(handler)

    def remove(handler):
        events.append("witness-remove-attempt")
        original_remove(handler)
        if phase == "remove":
            raise RuntimeError("private remove diagnostic")

    monkeypatch.setattr(reader, "_PoolCleanupWitness", Witness)
    monkeypatch.setattr(logger, "addHandler", add)
    monkeypatch.setattr(logger, "removeHandler", remove)
    with pytest.raises(reader.ReadRejected, match="CLEANUP_UNCONFIRMED"):
        _read(settings, inputs)
    assert events.index("dispose-confirmed") < events.index("witness-remove-attempt")
    assert events.index("witness-remove-attempt") < events.index("witness-close-attempt")
    assert len(captured) == 1 and captured[0]._closed is True
    assert captured[0] not in logger.handlers
    if phase in {"install", "partial_install"}:
        assert "connection-enter" not in events


@pytest.mark.parametrize("primary_type", [reader.ReadRejected, KeyboardInterrupt, SystemExit])
def test_original_primary_precedes_swallowed_pool_error_and_both_handler_failures(
    inputs, lifecycle, monkeypatch, primary_type
):
    settings, connection, events = lifecycle
    primary = (
        primary_type("REAL_FINANCE_PACKET_ORIGINALS_REJECTED")
        if primary_type is reader.ReadRejected
        else primary_type()
    )
    logger = connection.pool_logger
    original_remove = logger.removeHandler
    original_class = reader._PoolCleanupWitness

    class Witness(original_class):
        def close(self):
            events.append("witness-close-attempt")
            super().close()
            if not getattr(self, "already_failed_close", False):
                self.already_failed_close = True
                raise RuntimeError("private secondary close diagnostic")

    def body(*args, **kwargs):
        logger.error("private swallowed pool error during body")
        raise primary

    def remove(handler):
        events.append("witness-remove-attempt")
        original_remove(handler)
        raise RuntimeError("private secondary remove diagnostic")

    monkeypatch.setattr(reader, "_PoolCleanupWitness", Witness)
    monkeypatch.setattr(reader, "_fixed_packet", body)
    monkeypatch.setattr(logger, "removeHandler", remove)
    monkeypatch.setattr(
        reader, "dispose_checked", lambda _: events.append("dispose-unknown") or False
    )
    with pytest.raises(primary_type) as caught:
        _read(settings, inputs)
    assert caught.value is primary
    assert events[-3:] == ["dispose-unknown", "witness-remove-attempt", "witness-close-attempt"]
    assert len(logger.handlers) == 1


def test_logger_unavailable_rejects_before_connect_but_still_disposes(
    inputs, lifecycle, monkeypatch
):
    settings, connection, events = lifecycle
    engine = SimpleNamespace(connect=lambda: connection, pool=SimpleNamespace(logger=None))
    monkeypatch.setattr(reader, "create_database_engine", lambda _: engine)
    with pytest.raises(reader.ReadRejected, match="CLEANUP_UNCONFIRMED"):
        _read(settings, inputs)
    assert events == ["dispose-confirmed"]


def test_pool_error_inside_checked_disposal_is_also_witnessed(inputs, lifecycle, monkeypatch):
    settings, connection, events = lifecycle

    def disposal(_):
        events.append("dispose-confirmed")
        connection.pool_logger.error("private swallowed error during disposal")
        return True

    monkeypatch.setattr(reader, "dispose_checked", disposal)
    with pytest.raises(reader.ReadRejected, match="CLEANUP_UNCONFIRMED"):
        _read(settings, inputs)
    assert events[-1] == "dispose-confirmed"
    assert len(connection.pool_logger.handlers) == 1


@pytest.mark.parametrize("operation", ["add", "remove"])
def test_noop_handler_method_is_not_a_confirmed_observation_or_cleanup(
    inputs, lifecycle, monkeypatch, operation
):
    settings, connection, events = lifecycle
    logger = connection.pool_logger
    original_remove = logger.removeHandler
    original_handlers = tuple(logger.handlers)
    monkeypatch.setattr(logger, operation + "Handler", lambda _: None)
    try:
        with pytest.raises(reader.ReadRejected, match="CLEANUP_UNCONFIRMED"):
            _read(settings, inputs)
        assert "dispose-confirmed" in events
        if operation == "add":
            assert "connection-enter" not in events
    finally:
        # Restore the injected failure's known local test logger; production
        # performs one removal attempt and retains the unknown result.
        for handler in tuple(logger.handlers):
            if handler not in original_handlers:
                original_remove(handler)
    assert tuple(logger.handlers) == original_handlers


def test_real_sqlalchemy_pool_swallows_fake_dbapi_close_error_but_read_stays_unknown(
    inputs, lifecycle, monkeypatch
):
    settings, connection, events = lifecycle
    closes = []

    class FakeDBAPIConnection:
        def rollback(self):
            pass

        def close(self):
            closes.append(True)
            raise RuntimeError("private fake DBAPI close diagnostic")

    # QueuePool runs its real ERROR-and-swallow close path against an in-memory
    # fake DBAPI object. No SQL driver, database, network or child is created.
    pool = QueuePool(FakeDBAPIConnection, pool_size=1, max_overflow=0)
    pool.logger = connection.pool_logger
    borrowed = pool.connect()
    engine = SimpleNamespace(connect=lambda: connection, pool=pool)
    original_driver_witness = reader.PacketDriverCloseWitness

    class ClosedFixtureDriverWitness:
        def attach(self):
            pass

        def finish(self):
            return True

    monkeypatch.setattr(
        reader,
        "PacketDriverCloseWitness",
        lambda actual: (
            ClosedFixtureDriverWitness() if actual is engine else original_driver_witness(actual)
        ),
    )
    monkeypatch.setattr(reader, "create_database_engine", lambda _: engine)

    def swallowed(_self, *args):
        events.append("connection-exit")
        borrowed.invalidate()  # SQLAlchemy emits ERROR and returns without raising.

    monkeypatch.setattr(Connection, "__exit__", swallowed)
    try:
        with pytest.raises(reader.ReadRejected, match="CLEANUP_UNCONFIRMED"):
            _read(settings, inputs)
        assert closes == [True] and events[-1] == "dispose-confirmed"
        assert len(connection.pool_logger.handlers) == 1
    finally:
        borrowed.close()
        pool.dispose()


def test_rrro_first_query_session_then_transaction_and_pool_exit_before_return(inputs, lifecycle):
    settings, _, events = lifecycle
    result = _read(settings, inputs)
    assert result.packet == "synthetic-packet-sentinel"
    assert result.read_started_at <= result.read_completed_at
    assert events[2] == "set transaction isolation level repeatable read read only"
    assert (
        events.index("session-exit")
        < events.index("transaction-exit")
        < events.index("connection-exit")
        < events.index("dispose-confirmed")
    )
    assert sum("pg_control_system" in event for event in events) == 2


def test_cleanup_unknown_never_returns_candidate_and_does_not_replace_primary(
    inputs, lifecycle, monkeypatch
):
    settings, _, events = lifecycle
    monkeypatch.setattr(
        reader, "dispose_checked", lambda _: events.append("cleanup-unknown") or False
    )
    with pytest.raises(reader.ReadRejected, match="CLEANUP_UNCONFIRMED"):
        _read(settings, inputs)
    primary = reader.ReadRejected("REAL_FINANCE_PACKET_ORIGINALS_REJECTED")

    def failed(*args, **kwargs):
        raise primary

    monkeypatch.setattr(reader, "_fixed_packet", failed)
    with pytest.raises(reader.ReadRejected) as raised:
        _read(settings, inputs)
    assert raised.value is primary and events[-1] == "cleanup-unknown"


@pytest.mark.parametrize("failure", ["identity", "connection_exit", "transaction_not_ro", "schema"])
def test_identity_or_exit_unknown_is_not_success(inputs, lifecycle, monkeypatch, failure):
    settings, connection, _ = lifecycle
    original = connection.execute
    if failure == "identity":
        connection.identity = ("another_test_database", *connection.identity[1:])
    elif failure == "connection_exit":
        connection.close_fails = True
    else:

        def modified(statement):
            if failure == "transaction_not_ro" and "transaction_read_only" in str(statement):
                return Result(("off", "read committed"))
            if failure == "schema" and "alembic_version" in str(statement):
                return Result(["older-schema"])
            return original(statement)

        monkeypatch.setattr(connection, "execute", modified)
    with pytest.raises(reader.ReadRejected):
        _read(settings, inputs)


@pytest.mark.parametrize(
    "field", ["database", "oid", "owner", "owner_oid", "marker", "system_identifier"]
)
def test_all_six_original_database_identity_fields_are_rechecked_before_exit(
    inputs, lifecycle, monkeypatch, field
):
    settings, connection, events = lifecycle
    original = connection.execute
    seen = 0
    field_index = list(reader.contract.DatabaseIdentity.model_fields).index(field)

    def modified(statement):
        nonlocal seen
        result = original(statement)
        if "pg_control_system" in str(statement):
            seen += 1
            if seen == 2:
                values = list(result.value)
                values[field_index] = {
                    "database": "different_test_database",
                    "oid": 19001,
                    "owner": "different_test_owner",
                    "owner_oid": 19002,
                    "marker": "TEST:identity-changed",
                    "system_identifier": "7410000000000000002",
                }[field]
                return Result(tuple(values))
        return result

    monkeypatch.setattr(connection, "execute", modified)
    with pytest.raises(reader.ReadRejected):
        _read(settings, inputs)
    assert seen == 2 and events[-1] == "dispose-confirmed"


@pytest.mark.parametrize("phase", ["session", "transaction", "connect"])
def test_session_transaction_or_connect_unknown_still_requires_disposal(
    inputs, lifecycle, monkeypatch, phase
):
    settings, connection, events = lifecycle

    def failed(*args):
        raise RuntimeError("private driver exit diagnostic")

    if phase == "session":
        monkeypatch.setattr(BoundSession, "__exit__", failed)
    elif phase == "transaction":
        monkeypatch.setattr(Transaction, "__exit__", failed)
    else:
        monkeypatch.setattr(Connection, "__enter__", failed)
    with pytest.raises(reader.ReadRejected, match="READ_UNCONFIRMED"):
        _read(settings, inputs)
    assert events[-1] == "dispose-confirmed"


@pytest.mark.parametrize("phase", ["session", "transaction", "connection"])
def test_secondary_context_exit_and_pool_failure_preserve_original_unknown(
    inputs, lifecycle, monkeypatch, phase
):
    settings, _, events = lifecycle
    primary = reader.ReadRejected("REAL_FINANCE_PACKET_ORIGINALS_REJECTED")

    def body(*args, **kwargs):
        raise primary

    def secondary(*args):
        raise RuntimeError("secondary private close text")

    monkeypatch.setattr(reader, "_fixed_packet", body)
    monkeypatch.setattr(
        {"session": BoundSession, "transaction": Transaction, "connection": Connection}[phase],
        "__exit__",
        secondary,
    )
    monkeypatch.setattr(
        reader, "dispose_checked", lambda _: events.append("cleanup-unconfirmed") or False
    )
    with pytest.raises(reader.ReadRejected) as raised:
        _read(settings, inputs)
    assert raised.value is primary and events[-1] == "cleanup-unconfirmed"


@pytest.mark.parametrize(
    "url",
    [
        "postgresql+psycopg://u:p@localhost:25432/laicai_test_packet",
        "postgresql+psycopg://u:p@127.0.0.1/laicai_test_packet",
        "postgresql+psycopg://u:p@127.0.0.1:25432/laicai_test_packet?options=-csearch_path=bad",
    ],
)
def test_configuration_is_explicit_loopback_no_query_overrides(url, monkeypatch):
    monkeypatch.setattr(
        reader, "create_database_engine", lambda _: pytest.fail("must reject before engine")
    )
    with pytest.raises(reader.ReadRejected, match="CONFIGURATION_REJECTED"):
        reader._settings_target(Settings(database_url=url))


def test_pg_override_and_implicit_or_test_subject_reject_without_engine(
    inputs, lifecycle, monkeypatch
):
    settings, _, events = lifecycle
    monkeypatch.setenv("PGSERVICE", "TEST:untrusted-override")
    with pytest.raises(reader.ReadRejected, match="CONFIGURATION_REJECTED"):
        _read(settings, inputs)
    assert events == []
    for subject in ("TEST:packet-negative", "XSHG:600519", None):
        with pytest.raises(reader.ReadRejected, match="INPUT_REJECTED"):
            reader.read_candidate(
                settings,
                instrument_id=subject,
                snapshot_id=inputs["projection"].snapshot.id,
                view_context=inputs["view_context"],
                calendar_receipt_id=inputs["calendar_receipt"]["id"],
            )
    with pytest.raises(reader.ReadRejected, match="INPUT_REJECTED"):
        reader.read_candidate(
            settings,
            instrument_id="XSHG:510300",
            snapshot_id=inputs["projection"].snapshot.id,
            view_context=None,
            calendar_receipt_id=inputs["calendar_receipt"]["id"],
        )


@pytest.mark.parametrize(
    "receipt_id", [None, True, 1, "", "a" * 63, "A" * 64, "latest", " " + "a" * 64]
)
def test_explicit_receipt_identity_rejected_before_engine(inputs, monkeypatch, receipt_id):
    monkeypatch.setattr(reader, "create_database_engine", lambda _: pytest.fail("engine opened"))
    with pytest.raises(reader.ReadRejected, match="INPUT_REJECTED"):
        reader.read_candidate(
            Settings(),
            instrument_id="XSHG:510300",
            snapshot_id=inputs["projection"].snapshot.id,
            view_context=inputs["view_context"],
            calendar_receipt_id=receipt_id,
        )


@pytest.mark.parametrize(
    "failure",
    [
        "missing",
        "wrong_id",
        "other_calendar",
        "extra_field",
        "payload_hash",
        "stdout_bytes",
        "registered_before_received",
        "registered_future",
        "calendar_hidden_gap",
        "calendar_evidence_extra",
        "calendar_extra_column",
    ],
)
def test_exact_receipt_and_complete_raw_calendar_fail_closed(inputs, monkeypatch, failure):
    session = SyntheticSession(inputs)
    checked = RECEIVED + timedelta(seconds=10)
    monkeypatch.setattr(reader, "datetime", SimpleNamespace(now=lambda zone: checked))
    if failure == "missing":
        session.receipt = None
    elif failure == "wrong_id":
        session.receipt["id"] = "f" * 64
    elif failure == "other_calendar":
        session.receipt["calendar_snapshot_id"] = "f" * 64
    elif failure == "extra_field":
        session.receipt["extra"] = None
    elif failure == "payload_hash":
        session.receipt["payload"]["metadata_sha256"] = "f" * 64
    elif failure == "stdout_bytes":
        session.receipt["payload"]["stdout_bytes"] += 1
    elif failure == "registered_before_received":
        session.receipt["registered_at"] = RECEIVED - timedelta(days=1)
    elif failure == "registered_future":
        session.receipt["registered_at"] = checked + timedelta(microseconds=1)
    elif failure == "calendar_hidden_gap":
        session.calendar.sessions = session.calendar.sessions[1:]
    elif failure == "calendar_evidence_extra":
        session.calendar.evidence["extra"] = True
    else:
        session.calendar.extra = True
    with pytest.raises(reader.ReadRejected, match="ORIGINALS_REJECTED"):
        _fixed(session, inputs)
    receipt_reads = [
        query
        for query in session.queries
        if isinstance(query, str) and "from market_calendar_collection_receipts" in query
    ]
    assert len(receipt_reads) == 1
    assert "order by" not in receipt_reads[0] and "join " not in receipt_reads[0]


def test_receipt_registration_after_snapshot_cutoff_is_not_historical_availability(
    inputs, monkeypatch
):
    session = SyntheticSession(inputs)
    checked = RECEIVED + timedelta(seconds=12)
    session.receipt["registered_at"] = session.snapshot.cutoff + timedelta(seconds=11)
    monkeypatch.setattr(reader, "datetime", SimpleNamespace(now=lambda zone: checked))
    packet = _fixed(session, inputs)
    assert packet.calendar_receipt.registered_at == session.receipt["registered_at"]
    assert packet.calendar_receipt.registered_at > packet.close_projection.snapshot.cutoff
    assert packet.calendar_receipt.registered_at > RECEIVED + timedelta(seconds=10)
    assert len(packet.blockers) == 5 and packet.purpose == "candidate_only"


def test_valid_other_capture_with_same_calendar_days_cannot_attach_to_original_snapshot(inputs):
    session = SyntheticSession(inputs)
    original = capture_contract.capture_from_payload(session.receipt["payload"])
    other = replace(
        original,
        request_started_at=original.request_started_at + timedelta(seconds=1),
        received_at=original.received_at + timedelta(seconds=1),
    )
    calendar = calendar_for_capture(other)
    assert [row.trading_date for row in calendar.sessions] == [
        row["trading_date"]
        for row in inputs["projection"].calendar.model_dump(mode="python")["sessions"]
    ]
    session.receipt = {
        "id": capture_contract.capture_id(other),
        "calendar_snapshot_id": digest({"mode": "real", **calendar.model_dump(mode="json")}),
        "registered_at": other.received_at + timedelta(milliseconds=50),
        "payload": capture_contract.capture_payload(other),
    }
    assert session.receipt["calendar_snapshot_id"] != session.snapshot.calendar_id
    with pytest.raises(reader.ReadRejected, match="ORIGINALS_REJECTED"):
        reader._fixed_packet(
            session,
            identity=inputs["database_identity"],
            snapshot_id=session.snapshot.id,
            view_context=inputs["view_context"],
            calendar_receipt_id=session.receipt["id"],
            read_started_at=RECEIVED + timedelta(seconds=10),
        )


def test_source_withdrawal_during_receipt_read_is_rechecked_before_return(inputs, monkeypatch):
    session = SyntheticSession(inputs)
    execute = session.execute

    def withdrawing(statement):
        value = execute(statement)
        if "from market_calendar_collection_receipts" in _sql(statement):
            monkeypatch.setattr(reader.source_policy, "REAL_SOURCE_APPROVALS", {})
        return value

    session.execute = withdrawing
    with pytest.raises(reader.ReadRejected, match="SOURCE_WITHDRAWN"):
        _fixed(session, inputs)


def test_one_owned_rrro_session_reads_candidate_receipt_and_raw_calendar_before_cleanup(
    inputs, lifecycle, monkeypatch
):
    settings, connection, events = lifecycle
    sessions = []

    class ActualSession(SyntheticSession):
        def __init__(self, *, bind, autoflush):
            assert bind is connection and autoflush is False
            super().__init__(inputs)
            self.no_autoflush = nullcontext()
            sessions.append(self)

        def __enter__(self):
            events.append("session-enter")
            return self

        def __exit__(self, *_):
            events.append("session-exit")

    monkeypatch.setattr(reader, "Session", ActualSession)
    monkeypatch.setattr(reader, "_fixed_packet", connection.original_fixed)
    result = _read(settings, inputs)
    assert len(sessions) == 1
    assert result.packet.calendar_receipt.id == inputs["calendar_receipt"]["id"]
    queries = [query for query in sessions[0].queries if isinstance(query, str)]
    assert sum("from calendar_snapshots" in query for query in queries) == 1
    assert sum("from market_calendar_collection_receipts" in query for query in queries) == 1
    assert events[-3:] == [
        "transaction-exit",
        "connection-exit",
        "dispose-confirmed",
    ]
    assert events.index("session-exit") < len(events) - 3
