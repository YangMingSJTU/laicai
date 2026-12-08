"""Database-free confirmation fencing, scope, and bounded scanner query contracts."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy.dialects import postgresql

from laicai.execution import confirmation_jobs as jobs

NOW = datetime(2026, 9, 20, 12, tzinfo=UTC)


def run(**changes):
    return SimpleNamespace(
        **{
            "id": "test-run",
            "attempt": 1,
            "token": "test-token",
            "status": "queued",
            "updated_at": NOW,
            "due_at": NOW,
            "lease_until": NOW + jobs.LEASE,
            "next_attempt_at": NOW,
            "account_mode": "fixture",
            "account_instrument": "TEST:CONFIRMATION",
            **changes,
        }
    )


@pytest.mark.parametrize(
    "changes,accepted",
    [
        ({}, True),
        ({"status": "running"}, True),
        ({"status": "waiting"}, False),
        ({"status": "waiting_evidence"}, False),
        ({"status": "retry_wait"}, False),
        ({"status": "succeeded"}, False),
        ({"status": "failed"}, False),
        ({"attempt": 2}, False),
        ({"token": "replacement"}, False),
        ({"lease_until": None}, False),
        ({"lease_until": NOW}, False),
        ({"due_at": NOW + timedelta(microseconds=1)}, False),
        ({"updated_at": NOW + timedelta(microseconds=1)}, False),
    ],
)
def test_only_current_due_unexpired_attempt_can_publish(changes, accepted):
    assert jobs.matches(run(**changes), 1, "test-token", NOW) is accepted
    assert jobs.matches(None, 1, "test-token", NOW) is False


@pytest.mark.parametrize("value", ["2026", 1, NOW.replace(tzinfo=None), NOW - timedelta(seconds=1)])
def test_invalid_or_regressed_clocks_fail_closed(value):
    with pytest.raises(jobs.ConfirmationRejected, match="CLOCK_INVALID"):
        jobs._time(value, after=NOW)


class FakeSession:
    def __init__(self, configured="laicai_preview", connected=None, rows=()):
        self.configured = configured
        self.connected = configured if connected is None else connected
        self.rows = rows
        self.statement = None

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        pass

    def begin(self):
        return self

    def get_bind(self):
        return SimpleNamespace(
            engine=SimpleNamespace(url=SimpleNamespace(database=self.configured))
        )

    def scalar(self, _statement):
        return self.connected

    def scalars(self, statement):
        self.statement = statement
        compiled = statement.compile(dialect=postgresql.dialect())
        allowed = compiled.params["data_mode_1"]
        assert allowed == (
            ["fixture", "real"] if "test" in self.configured.lower().split("_") else ["real"]
        )
        sql = str(
            statement.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})
        )
        assert "simulation_accounts.instrument_id LIKE 'TEST:%%'" in sql
        assert "simulation_accounts.instrument_id NOT LIKE 'TEST:%%'" in sql
        eligible = [
            row
            for row in self.rows
            if row.account_mode in allowed
            and (
                row.account_mode == "fixture"
                and row.account_instrument.startswith("TEST:")
                or row.account_mode == "real"
                and not row.account_instrument.startswith("TEST:")
            )
        ]
        return SimpleNamespace(all=lambda: eligible[: statement._limit_clause.value])


@pytest.mark.parametrize("name", ["laicai_preview", "laicai_testing", "contest", "TESTING_DB"])
def test_normal_database_never_enqueues_copied_fixture_accounts(monkeypatch, name):
    session = FakeSession(name, rows=(run(),))
    monkeypatch.setattr(jobs, "Session", lambda _engine: session)
    monkeypatch.setattr(jobs, "_enqueue", lambda *a: pytest.fail("copied TEST must not run"))
    assert jobs.scan(object(), object(), now=NOW) == 0
    assert session.statement is not None
    assert session.statement.compile().params["data_mode_1"] == ["real"]


def test_database_identity_mismatch_is_not_silently_treated_as_disabled(monkeypatch):
    session = FakeSession("laicai_test_x", "laicai_preview")
    monkeypatch.setattr(jobs, "Session", lambda _engine: session)
    with pytest.raises(jobs.ConfirmationRejected, match="DATABASE_MISMATCH"):
        jobs.scan(object(), object(), now=NOW)


def test_scanner_query_is_bounded_ordered_and_skip_locked(monkeypatch):
    session = FakeSession(
        "laicai_test_x", rows=tuple(run(id=str(index), status="waiting") for index in range(75))
    )
    scheduled = []
    monkeypatch.setattr(jobs, "Session", lambda _engine: session)
    monkeypatch.setattr(
        jobs, "_enqueue", lambda _session, row, _task, _now: scheduled.append(row.id)
    )
    assert jobs.scan(object(), object(), now=NOW) == 50
    assert len(scheduled) == len(set(scheduled)) == 50
    statement = str(
        session.statement.compile(
            dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
        )
    )
    assert "LIMIT 50 FOR UPDATE OF confirmation_runs SKIP LOCKED" in statement
    assert "FOR UPDATE OF simulation_accounts" not in statement
    assert "ORDER BY coalesce(" in statement
    assert "confirmation_runs.id" in statement


def test_normal_database_discovers_real_confirmation_without_adopting_test_or_mixed_mode(
    monkeypatch,
):
    session = FakeSession(
        "laicai_preview",
        rows=(
            run(id="copied-test", status="waiting"),
            run(
                id="real-original",
                status="waiting",
                account_mode="real",
                account_instrument="XSHG:510300",
            ),
            run(id="wrong-prefix", status="waiting", account_mode="real"),
            run(id="false-fixture", status="waiting", account_instrument="XSHG:510300"),
        ),
    )
    scheduled = []
    monkeypatch.setattr(jobs, "Session", lambda _: session)
    monkeypatch.setattr(jobs, "_enqueue", lambda _s, row, _t, _now: scheduled.append(row.id))
    assert jobs.scan(object(), object(), now=NOW) == 1
    assert scheduled == ["real-original"]
