"""Offline collection/scheduling boundaries; no source, process or database access."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from distribution_storage_fixtures import batch
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from laicai.market import distribution_collection as collection
from laicai.market import distributions
from laicai.market.catalog import candidate_instrument
from laicai.market.models import Instrument
from laicai.market.providers.sse_distributions import DisclosureRejected

NOW = datetime(2026, 10, 11, 12, tzinfo=UTC)


def harness(monkeypatch, *, due=None, locked=True):
    """Capture transaction order without emulating SQL or durable storage."""
    engine = MagicMock(spec=Engine)
    connection = engine.connect.return_value.__enter__.return_value
    connection.scalar.return_value = locked
    identity = Instrument(**candidate_instrument().model_dump(mode="json"))
    events, sessions = [], []

    def session_factory(bind):
        assert bind is engine or bind is connection
        session = MagicMock(spec=Session)
        session.__enter__.return_value = session
        session.__exit__.return_value = False
        session.get.return_value = identity
        session.scalar.return_value = due
        index = len(sessions)

        def metadata_write(statement):
            assert statement.table.name == "platform_metadata"
            params = statement.compile().params
            events.append(("metadata", params["key"], params["value"]))

        def finish_transaction(error_type, error, traceback):
            events.append(("commit" if error_type is None else "rollback", index))
            return False

        session.execute.side_effect = metadata_write
        session.begin.return_value.__exit__.side_effect = finish_transaction
        sessions.append(session)
        return session

    monkeypatch.setattr(collection, "Session", session_factory)
    monkeypatch.setattr(collection, "database_health", lambda _: SimpleNamespace(status="ready"))
    fetch = MagicMock(return_value=batch())
    publish = MagicMock(return_value={"snapshot_id": "a" * 64, "created": True})
    monkeypatch.setattr(collection, "collect", fetch)
    monkeypatch.setattr(distributions, "publish", publish)
    return SimpleNamespace(
        engine=engine,
        connection=connection,
        identity=identity,
        sessions=sessions,
        events=events,
        fetch=fetch,
        publish=publish,
    )


def metadata_writes(item):
    return [event[1:] for event in item.events if event[0] == "metadata"]


def assert_unlocked(item):
    item.connection.execute.assert_called_once()
    statement, params = item.connection.execute.call_args.args
    assert str(statement) == "SELECT pg_advisory_unlock(:key)"
    assert params == {"key": collection.LOCK}
    assert item.connection.commit.call_count == 2


@pytest.mark.parametrize("status", ["unconfigured", "unavailable", "schema_mismatch", "error"])
def test_unready_database_rejects_before_identity_or_network(monkeypatch, status):
    item = harness(monkeypatch)
    monkeypatch.setattr(collection, "database_health", lambda _: SimpleNamespace(status=status))
    with pytest.raises(DisclosureRejected, match="^DISCLOSURE_DATABASE_NOT_READY$"):
        collection.collect_and_publish(item.engine)
    assert item.sessions == []
    item.fetch.assert_not_called()
    item.publish.assert_not_called()


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("symbol", "510301"),
        ("venue", "XSHE"),
        ("asset_type", "stock"),
        ("currency", "USD"),
        ("timezone", "UTC"),
    ],
)
def test_conflicting_identity_rejects_before_network(monkeypatch, field, value):
    item = harness(monkeypatch)
    setattr(item.identity, field, value)
    with pytest.raises(DisclosureRejected, match="^DISCLOSURE_IDENTITY_NOT_REGISTERED$"):
        collection.collect_and_publish(item.engine)
    item.fetch.assert_not_called()
    item.publish.assert_not_called()
    assert len(item.sessions) == 1
    item.sessions[0].begin.assert_not_called()


def test_missing_identity_rejects_before_network(monkeypatch):
    item = harness(monkeypatch)
    original = collection.Session

    def missing(bind):
        session = original(bind)
        session.get.return_value = None
        return session

    monkeypatch.setattr(collection, "Session", missing)
    with pytest.raises(DisclosureRejected, match="^DISCLOSURE_IDENTITY_NOT_REGISTERED$"):
        collection.collect_and_publish(item.engine)
    item.fetch.assert_not_called()
    item.publish.assert_not_called()


def test_disabled_source_rejects_before_network_and_publication(monkeypatch):
    item = harness(monkeypatch)
    item.identity.capabilities["distributions"] = {
        "status": "disabled",
        "reason_code": "WITHDRAWN",
        "reason": "Display access withdrawn.",
    }
    with pytest.raises(DisclosureRejected, match="^DISCLOSURE_SOURCE_DISABLED$"):
        collection.collect_and_publish(item.engine)
    item.fetch.assert_not_called()
    item.publish.assert_not_called()
    assert metadata_writes(item) == []


def test_complete_batch_and_success_metadata_share_one_write_transaction(monkeypatch):
    item = harness(monkeypatch)
    supplied = item.fetch.return_value
    result = collection.collect_and_publish(item.engine)
    assert result == {"snapshot_id": "a" * 64, "created": True}
    item.fetch.assert_called_once_with()
    assert len(item.sessions) == 2
    item.sessions[0].get.assert_called_once_with(Instrument, collection.INSTRUMENT_ID)
    item.sessions[0].begin.assert_not_called()
    item.publish.assert_called_once_with(item.sessions[1], supplied)
    assert item.events == [
        ("metadata", collection.SUCCESS_KEY, supplied.received_at.isoformat()),
        ("metadata", collection.REASON_KEY, "DISCLOSURE_RECORDS_ONLY"),
        ("commit", 1),
    ]


def test_rejected_download_does_not_open_publication_transaction(monkeypatch):
    item = harness(monkeypatch)
    item.fetch.side_effect = DisclosureRejected("DISCLOSURE_TIMEOUT")
    with pytest.raises(DisclosureRejected, match="^DISCLOSURE_TIMEOUT$"):
        collection.collect_and_publish(item.engine)
    assert len(item.sessions) == 1
    item.publish.assert_not_called()
    assert metadata_writes(item) == []


def test_publication_failure_rolls_back_and_never_marks_success(monkeypatch):
    item = harness(monkeypatch)
    item.publish.side_effect = RuntimeError("synthetic publication failure")
    with pytest.raises(RuntimeError, match="synthetic publication failure"):
        collection.collect_and_publish(item.engine)
    assert item.events == [("rollback", 1)]
    assert metadata_writes(item) == []


def test_naive_sweep_clock_is_rejected_before_connection(monkeypatch):
    item = harness(monkeypatch)
    with pytest.raises(DisclosureRejected, match="^DISCLOSURE_CLOCK_INVALID$"):
        collection.sweep(item.engine, now=NOW.replace(tzinfo=None))
    item.engine.connect.assert_not_called()


def test_busy_sweep_never_reads_schedule_collects_or_unlocks_someone_elses_lock(monkeypatch):
    item = harness(monkeypatch, locked=False)
    assert collection.sweep(item.engine, now=NOW) == {"status": "busy"}
    item.connection.scalar.assert_called_once()
    assert item.connection.scalar.call_args.args[1] == {"key": collection.LOCK}
    assert item.connection.commit.call_count == 1
    item.connection.execute.assert_not_called()
    item.fetch.assert_not_called()
    assert item.sessions == []


def test_not_due_sweep_is_read_only_and_releases_its_lock(monkeypatch):
    item = harness(monkeypatch, due=(NOW + timedelta(minutes=1)).isoformat())
    assert collection.sweep(item.engine, now=NOW) == {"status": "not_due"}
    assert len(item.sessions) == 1
    item.sessions[0].scalar.assert_called_once()
    item.sessions[0].execute.assert_not_called()
    item.sessions[0].begin.assert_not_called()
    item.fetch.assert_not_called()
    assert_unlocked(item)


@pytest.mark.parametrize("due", ["not-a-date", "2026-10-11T12:00:00", "2026-02-30T00:00:00Z", 1])
def test_invalid_schedule_fails_closed_but_releases_lock(monkeypatch, due):
    item = harness(monkeypatch, due=due)
    with pytest.raises(DisclosureRejected, match="^DISCLOSURE_SCHEDULE_INVALID$"):
        collection.sweep(item.engine, now=NOW)
    item.fetch.assert_not_called()
    assert metadata_writes(item) == []
    assert_unlocked(item)


@pytest.mark.parametrize("due", [None, NOW.isoformat(), (NOW - timedelta(hours=1)).isoformat()])
def test_due_sweep_commits_retry_before_collecting_then_advances_success_schedule(monkeypatch, due):
    item = harness(monkeypatch, due=due)
    retry = ("metadata", collection.NEXT_KEY, (NOW + timedelta(minutes=15)).isoformat())

    def succeed(engine):
        assert engine is item.engine
        assert item.events == [retry, ("commit", 1)]
        return {"snapshot_id": "a" * 64, "created": True}

    collector = MagicMock(side_effect=succeed)
    monkeypatch.setattr(collection, "collect_and_publish", collector)
    assert collection.sweep(item.engine, now=NOW) == {
        "status": "published",
        "snapshot_id": "a" * 64,
        "created": True,
    }
    collector.assert_called_once_with(item.engine)
    assert item.events == [
        retry,
        ("commit", 1),
        ("metadata", collection.NEXT_KEY, (NOW + timedelta(hours=12)).isoformat()),
        ("commit", 2),
    ]
    assert_unlocked(item)


@pytest.mark.parametrize(
    "code",
    ["DISCLOSURE_TIMEOUT", "DISCLOSURE_SOURCE_DISABLED", "DISCLOSURE_IDENTITY_NOT_REGISTERED"],
)
def test_expected_failure_keeps_retry_records_reason_and_never_clears_success(monkeypatch, code):
    item = harness(monkeypatch)

    def reject(engine):
        assert item.events[-1] == ("commit", 1)
        raise DisclosureRejected(code)

    monkeypatch.setattr(collection, "collect_and_publish", reject)
    assert collection.sweep(item.engine, now=NOW) == {"status": "waiting", "reason_code": code}
    assert metadata_writes(item) == [
        (collection.NEXT_KEY, (NOW + timedelta(minutes=15)).isoformat()),
        (collection.REASON_KEY, code),
    ]
    item.publish.assert_not_called()
    assert collection.SUCCESS_KEY not in [key for key, _ in metadata_writes(item)]
    assert_unlocked(item)


def test_unknown_failure_propagates_after_retry_commit_and_unlocks_without_fake_success(
    monkeypatch,
):
    item = harness(monkeypatch)
    monkeypatch.setattr(
        collection,
        "collect_and_publish",
        MagicMock(side_effect=RuntimeError("synthetic unexpected failure")),
    )
    with pytest.raises(RuntimeError, match="synthetic unexpected failure"):
        collection.sweep(item.engine, now=NOW)
    assert item.events == [
        ("metadata", collection.NEXT_KEY, (NOW + timedelta(minutes=15)).isoformat()),
        ("commit", 1),
    ]
    item.publish.assert_not_called()
    assert_unlocked(item)


def test_failed_retry_commit_prevents_any_collection_but_releases_lock(monkeypatch):
    item = harness(monkeypatch)
    original = collection.Session

    def fail_retry_commit(bind):
        session = original(bind)
        if len(item.sessions) == 2:
            session.begin.return_value.__exit__.side_effect = RuntimeError(
                "synthetic retry commit failed"
            )
        return session

    monkeypatch.setattr(collection, "Session", fail_retry_commit)
    with pytest.raises(RuntimeError, match="synthetic retry commit failed"):
        collection.sweep(item.engine, now=NOW)
    item.fetch.assert_not_called()
    item.publish.assert_not_called()
    assert_unlocked(item)
