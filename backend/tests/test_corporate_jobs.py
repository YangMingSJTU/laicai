"""Database-free action sweep limits, isolation and phase transaction contracts."""

from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy.dialects import postgresql
from test_valuation_jobs import candidate, selected_ids

from laicai.execution import accounts, kernel, subjects
from laicai.execution import corporate_jobs as jobs
from laicai.execution.models import SimulationAccount
from laicai.market.models import Instrument

NOW = datetime(2026, 9, 21, 12, tzinfo=UTC)


class FakeSession:
    def __init__(self, configured="laicai_preview", connected=None, rows=(), log=None):
        self.configured = configured
        self.connected = configured if connected is None else connected
        self.rows = rows
        self.statement = None
        self.flushes = 0
        self.log = [] if log is None else log
        self.in_transaction = False

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        pass

    @contextmanager
    def begin(self):
        assert not self.in_transaction
        self.in_transaction = True
        self.log.append("begin")
        try:
            yield
        except Exception:
            self.log.append("rollback")
            raise
        else:
            self.log.append("commit")
        finally:
            self.in_transaction = False

    def get_bind(self):
        return SimpleNamespace(
            engine=SimpleNamespace(url=SimpleNamespace(database=self.configured))
        )

    def scalar(self, _statement):
        return self.connected

    def scalars(self, statement):
        self.statement = statement
        return selected_ids(statement, self.rows, self.configured)

    def get(self, cls, identifier):
        if cls is SimulationAccount:
            return SimpleNamespace(
                id=identifier,
                revision=0,
                data_mode="fixture",
                instrument_id="TEST:x",
                currency="CNY",
                binding={"data_mode": "fixture", "instrument_id": "TEST:x", "currency": "CNY"},
            )
        if cls is Instrument:
            return SimpleNamespace(
                id="TEST:x", venue="TEST", currency="CNY", verification_status="fixture"
            )
        return None

    def flush(self):
        self.flushes += 1


def job(**changes):
    return SimpleNamespace(
        **{
            "account_id": "fixture-account",
            "last_seen_revision": 3,
            "last_input_hash": "a" * 64,
            "last_checked_at": NOW,
            "next_check_at": NOW + timedelta(minutes=15),
            "status": "ready",
            "reason_code": None,
            **changes,
        }
    )


@pytest.mark.parametrize("name", ["laicai", "laicai_testing", "contest", "TESTING_DB"])
def test_ordinary_database_excludes_copied_fixture_accounts(monkeypatch, name):
    session = FakeSession(name, rows=("fixture-account",))
    monkeypatch.setattr(jobs, "Session", lambda _: session)
    assert jobs.scan(object(), now=NOW) == {"checked": 0, "failed": 0}
    assert jobs.dispatch(object(), "fixture-account") is False
    assert session.statement.compile().params["data_mode_1"] == ["real"]


def test_real_discovery_requires_consistent_identity_and_original_activation(monkeypatch):
    session = FakeSession(
        "laicai_preview",
        rows=(
            candidate("copied-test"),
            candidate("real", mode="real", instrument="XSHG:510300"),
            candidate("false-real", mode="real"),
            candidate("false-fixture", instrument="XSHG:510300"),
            candidate(
                "pending",
                mode="real",
                instrument="XSHG:510300",
                initial_state="created",
                activated=False,
            ),
            candidate("enabled", mode="real", instrument="XSHG:510300", initial_state="created"),
        ),
    )
    visited = []
    monkeypatch.setattr(jobs, "Session", lambda _: session)
    monkeypatch.setattr(jobs, "dispatch", lambda _, identifier: visited.append(identifier) or True)
    assert jobs.scan(object(), now=NOW) == {"checked": 2, "failed": 0}
    assert visited == ["real", "enabled"]


def test_connected_database_mismatch_fails_closed(monkeypatch):
    session = FakeSession("laicai_test_actions", "laicai")
    monkeypatch.setattr(jobs, "Session", lambda _: session)
    with pytest.raises(jobs.CorporateJobRejected, match="DATABASE_MISMATCH"):
        jobs.scan(object(), now=NOW)


def test_scan_is_fair_bounded_lockless_and_includes_all_lifecycle_states(monkeypatch):
    session = FakeSession("laicai_test_actions", rows=range(80))
    visited = []
    monkeypatch.setattr(jobs, "Session", lambda _: session)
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
    assert "LEFT OUTER JOIN action_jobs" in sql
    assert "desired_state" not in sql and "archived" not in sql
    assert "action_jobs.last_seen_revision != simulation_accounts.revision" in sql
    assert "ORDER BY coalesce(" in sql
    assert "simulation_accounts.created_at <= " in sql
    assert "simulation_accounts.instrument_id LIKE 'TEST:%%'" in sql


@pytest.mark.parametrize(
    "value", [None, 1, "2026", NOW.replace(tzinfo=None), NOW - timedelta(seconds=1)]
)
def test_clock_must_be_aware_and_monotonic(value):
    with pytest.raises(jobs.CorporateJobRejected, match="CLOCK_INVALID"):
        jobs._time(value, after=NOW)


@pytest.mark.parametrize("status", jobs.STATUSES)
def test_every_result_has_bounded_recheck_and_preserves_previous_input(status):
    session, value = FakeSession(), job()
    jobs.update_job(session, value, now=NOW, head_revision=4, status=status)
    assert value.last_seen_revision == 4 and value.status == status
    assert value.last_input_hash == "a" * 64
    assert value.next_check_at == NOW + timedelta(minutes=15)
    assert session.flushes == 1


@pytest.mark.parametrize(
    "changes,reason",
    [
        ({"head_revision": -1}, "STATE_INVALID"),
        ({"head_revision": True}, "STATE_INVALID"),
        ({"head_revision": 2}, "HEAD_REGRESSED"),
        ({"status": "running"}, "STATE_INVALID"),
        ({"input_hash": "x" * 64}, "REFERENCE_INVALID"),
        ({"input_hash": 1}, "REFERENCE_INVALID"),
        ({"next_check_at": NOW}, "RECHECK_NOT_FUTURE"),
        ({"next_check_at": NOW - timedelta(seconds=1)}, "CLOCK_INVALID"),
    ],
)
def test_invalid_job_update_rejected_before_mutation(changes, reason):
    value = job()
    before = jobs._marker(value)
    with pytest.raises(jobs.CorporateJobRejected, match=reason):
        jobs.update_job(
            FakeSession(), value, **{"now": NOW, "head_revision": 3, "status": "ready", **changes}
        )
    assert jobs._marker(value) == before


@pytest.mark.parametrize(
    "code", [None, "postgresql://secret:password@host/db", "bad code", "A" * 65]
)
def test_diagnostics_never_expose_credentials(code):
    value = job()
    jobs.update_job(
        FakeSession(), value, now=NOW, head_revision=3, status="blocked", reason_code=code
    )
    assert value.reason_code == (None if code is None else "ACTION_FAILED")


def dispatch_setup(monkeypatch):
    log, sessions = [], []

    def make_session(_):
        session = FakeSession("laicai_test_actions", log=log)
        sessions.append(session)
        return session

    monkeypatch.setattr(jobs, "Session", make_session)
    monkeypatch.setattr(jobs, "utc_now", lambda: NOW)

    # These tests isolate phase transactions, not financial replay. Keep actual
    # database/catalog/binding admission, while supplying its independent result.
    def reconstruct(session, row):
        assert subjects.require_account_subject(session, row).id == row.instrument_id
        return kernel.Account(row.id, row.currency, Decimal("1000"), NOW), [], False

    monkeypatch.setattr(accounts, "_reconstruct", reconstruct)
    return log, sessions


def test_dispatch_rejects_bad_binding_before_any_phase(monkeypatch):
    log, _ = dispatch_setup(monkeypatch)
    original = FakeSession.get

    def get(session, cls, identifier):
        row = original(session, cls, identifier)
        if cls is SimulationAccount:
            row.binding["data_mode"] = "real"
        return row

    monkeypatch.setattr(FakeSession, "get", get)
    monkeypatch.setattr(jobs, "_refresh", lambda *_: pytest.fail("invalid account cannot refresh"))
    with pytest.raises(subjects.SubjectRejected, match="ACCOUNT_MODE_BINDING_MISMATCH"):
        jobs.dispatch(object(), "account")
    assert log == []


def test_dispatch_commits_each_phase_before_acquiring_the_next(monkeypatch):
    log, sessions = dispatch_setup(monkeypatch)
    seen = []

    def refresh(session, account_id):
        assert session.in_transaction and sum(item.in_transaction for item in sessions) == 1
        assert log == ["begin", "commit"] * len(seen) + ["begin"]
        seen.append((session, account_id))
        return {"more_due": len(seen) < 3}

    monkeypatch.setattr(jobs, "_refresh", refresh)
    assert jobs.dispatch(object(), "account") is True
    assert len(seen) == 3 and len({id(item[0]) for item in seen}) == 3
    assert log == ["begin", "commit"] * 3


def test_dispatch_cannot_hot_loop_more_than_eight_phases(monkeypatch):
    log, _ = dispatch_setup(monkeypatch)
    monkeypatch.setattr(jobs, "_refresh", lambda *_: {"more_due": True})
    assert jobs.dispatch(object(), "account") is True
    assert log == ["begin", "commit"] * jobs.DISPATCH_LIMIT


@pytest.mark.parametrize("result", [None, {}, {"more_due": 1}, {"more_due": "false"}])
def test_bad_refresh_result_rolls_back_phase_before_recording_diagnostic(monkeypatch, result):
    log, _ = dispatch_setup(monkeypatch)
    errors = []
    monkeypatch.setattr(jobs, "_refresh", lambda *_: result)
    monkeypatch.setattr(jobs, "_mark_error", lambda *args, **kwargs: errors.append(args[2]))
    assert jobs.dispatch(object(), "account") is False
    assert log == ["begin", "rollback"] and errors == ["ACTION_REFRESH_RESULT_INVALID"]


def test_failed_later_phase_does_not_rollback_an_earlier_committed_phase(monkeypatch):
    log, _ = dispatch_setup(monkeypatch)
    calls, errors = [], []

    def refresh(*_):
        calls.append(True)
        if len(calls) == 2:
            raise jobs.CorporateJobRejected("ACTION_EVIDENCE_INVALID")
        return {"more_due": True}

    monkeypatch.setattr(jobs, "_refresh", refresh)
    monkeypatch.setattr(jobs, "_mark_error", lambda *args, **kwargs: errors.append(args[2]))
    assert jobs.dispatch(object(), "account") is False
    assert log == ["begin", "commit", "begin", "rollback"]
    assert errors == ["ACTION_EVIDENCE_INVALID"]
