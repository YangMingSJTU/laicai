"""Controlled scanner reports without a database, provider I/O or Worker."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from laicai.platform import research_jobs as jobs

NOW = datetime(2026, 10, 16, 8, tzinfo=UTC)


@pytest.fixture
def scanner(monkeypatch):
    events, runs = [], []

    class Session:
        def __init__(self, engine):
            assert engine == "isolated-fake"

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def begin(self):
            return self

        def scalars(self, statement):
            sql = str(statement)
            assert "research_runs" in sql and "FOR UPDATE" in sql
            return SimpleNamespace(all=lambda: runs)

    monkeypatch.setattr(jobs, "Session", Session)
    monkeypatch.setattr(jobs, "WindowSpec", SimpleNamespace(model_validate=lambda request: request))
    monkeypatch.setattr(jobs, "gate_reason", lambda *args: None)

    def queue(session, run, task, now):
        assert now == NOW
        run.status = "queued"
        events.append(("queued", run.id))

    def retry(session, run, now, reason, *, recovery):
        assert recovery and reason == "WORKER_LEASE_EXPIRED"
        run.status, run.next_attempt_at = "retry_wait", now
        events.append(("recovered", run.id))

    def end(session, run, now, status, reason):
        run.status = status
        events.append((status, reason))

    def create(session, spec, task, *, now, providers):
        events.append(("registered", spec))
        if spec == "bad-window":
            raise RuntimeError("SECRET postgresql://private-host/source")

    monkeypatch.setattr(jobs, "queue_attempt", queue)
    monkeypatch.setattr(jobs, "retry_or_finish", retry)
    monkeypatch.setattr(jobs, "end_attempt", end)
    monkeypatch.setattr(jobs, "create_run", create)
    return SimpleNamespace(events=events, runs=runs)


def provider(windows, events):
    def discover(now):
        assert now == NOW
        events.append(("discovered", windows))
        if windows == "broken":
            raise RuntimeError("SECRET https://private-host?token=secret")
        return iter(windows)

    return SimpleNamespace(windows=discover)


@pytest.mark.parametrize("report", [False, True])
def test_recovery_precedes_discovery_and_partial_errors_are_controlled(scanner, caplog, report):
    scanner.runs.extend(
        [
            SimpleNamespace(
                id="recover",
                status="running",
                request={},
                window_end=NOW + timedelta(hours=1),
                lease_until=NOW - timedelta(seconds=1),
                next_attempt_at=None,
            ),
            SimpleNamespace(
                id="expired",
                status="retry_wait",
                window_end=NOW - timedelta(seconds=1),
            ),
        ]
    )
    registry = {
        "broken": provider("broken", scanner.events),
        "partial": provider(["bad-window", "good-window"], scanner.events),
        "empty": provider([], scanner.events),
    }
    result = jobs.scan_windows(
        "isolated-fake", object(), now=NOW, providers=registry, report=report
    )
    expected = {"requeued": 1, "discovery_failed": 1, "registration_failed": 1}
    assert result == (expected if report else 1)
    assert scanner.events[:3] == [
        ("recovered", "recover"),
        ("queued", "recover"),
        ("missed", "WINDOW_EXPIRED"),
    ]
    assert ("registered", "good-window") in scanner.events
    assert "SECRET" not in caplog.text and "private-host" not in caplog.text
    assert "SECRET" not in str(result)


def test_empty_report_is_not_a_business_success_count(scanner):
    assert jobs.scan_windows("isolated-fake", object(), now=NOW, providers={}, report=True) == {
        "requeued": 0,
        "discovery_failed": 0,
        "registration_failed": 0,
    }
    assert jobs.scan_windows("isolated-fake", object(), now=NOW, providers={}) == 0


@pytest.mark.parametrize("flag", [None, 0, 1, "true", [], {}])
def test_report_flag_is_strict_before_any_database_access(monkeypatch, flag):
    def unavailable(*_):
        raise AssertionError("invalid flag must not access a database")

    monkeypatch.setattr(jobs, "Session", unavailable)
    with pytest.raises(ValueError, match="^SCAN_REPORT_FLAG_INVALID$"):
        jobs.scan_windows("never-used", object(), now=NOW, providers={}, report=flag)


def test_recovery_failure_propagates_instead_of_reporting_returned(scanner, monkeypatch):
    scanner.runs.append(SimpleNamespace(id="expired", window_end=NOW - timedelta(seconds=1)))

    def fail(*_):
        raise RuntimeError("recovery transaction failed")

    monkeypatch.setattr(jobs, "end_attempt", fail)
    with pytest.raises(RuntimeError, match="^recovery transaction failed$"):
        jobs.scan_windows("isolated-fake", object(), now=NOW, providers={}, report=True)
