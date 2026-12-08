"""Database-free independent valuation scheduling and retry contracts."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy.dialects import postgresql

from laicai.execution import valuation_jobs as jobs

NOW = datetime(2026, 9, 20, 12, tzinfo=UTC)


def candidate(identifier, *, mode="fixture", instrument="TEST:VALUATION", **changes):
    """Discovery metadata only; this is not a reconstructed financial account."""
    return SimpleNamespace(
        identifier=identifier,
        account_mode=mode,
        account_instrument=instrument,
        initial_state=changes.pop("initial_state", "running"),
        activated=changes.pop("activated", True),
        benchmark_mode=changes.pop("benchmark_mode", mode),
        benchmark_instrument=changes.pop("benchmark_instrument", instrument),
        benchmark_initial_state=changes.pop("benchmark_initial_state", "running"),
        benchmark_activated=changes.pop("benchmark_activated", True),
        **changes,
    )


def selected_ids(statement, rows, configured):
    """Model only the asserted identity/activation predicates of a discovery SELECT."""
    compiled = statement.compile(dialect=postgresql.dialect())
    allowed = ["fixture", "real"] if "test" in configured.lower().split("_") else ["real"]
    scopes = [value for key, value in compiled.params.items() if key.startswith("data_mode_")]
    assert scopes and all(value == allowed for value in scopes if isinstance(value, list))
    sql = str(
        statement.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})
    )
    paired = "strategy.instrument_id" in sql
    for alias in ("strategy", "benchmark") if paired else ("simulation_accounts",):
        assert f"{alias}.data_mode IN (" in sql
        assert f"{alias}.instrument_id LIKE 'TEST:%%'" in sql
        assert f"{alias}.instrument_id NOT LIKE 'TEST:%%'" in sql
        assert f"simulation_facts.account_id = {alias}.id" in sql
        assert f"{alias}.binding ->> 'initial_state'" in sql
    assert "EXISTS" in sql and "simulation_facts.operation IN ('resume', 'submit')" in sql
    assert "projection" not in sql
    if paired:
        assert "strategy.data_mode = benchmark.data_mode" in sql
        assert "strategy.role = 'strategy'" in sql and "benchmark.role = 'benchmark'" in sql

    def admitted(mode, instrument, initial, activated):
        return (
            mode in allowed
            and (mode == "fixture") == instrument.startswith("TEST:")
            and (initial == "running" or activated)
        )

    eligible = []
    for raw in rows:
        row = raw if hasattr(raw, "account_mode") else candidate(raw)
        if not admitted(row.account_mode, row.account_instrument, row.initial_state, row.activated):
            continue
        if paired and (
            row.account_mode != row.benchmark_mode
            or not admitted(
                row.benchmark_mode,
                row.benchmark_instrument,
                row.benchmark_initial_state,
                row.benchmark_activated,
            )
        ):
            continue
        eligible.append(row.identifier)
    return eligible[: statement._limit_clause.value]


class FakeSession:
    def __init__(self, configured="laicai_preview", connected=None, rows=()):
        self.configured = configured
        self.connected = configured if connected is None else connected
        self.rows = rows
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
        return selected_ids(statement, self.rows, self.configured)

    def flush(self):
        self.flushes += 1


def job(**changes):
    return SimpleNamespace(
        **{
            "account_id": "fixture-account",
            "last_seen_revision": 3,
            "last_input_hash": "a" * 64,
            "last_report_id": "b" * 64,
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
    monkeypatch.setattr(jobs, "dispatch", lambda *_: pytest.fail("copied TEST must not run"))
    assert jobs.scan(object(), now=NOW) == {"checked": 0, "failed": 0}
    assert session.statement.compile().params["data_mode_1"] == ["real"]


def test_real_discovery_rejects_mixed_identity_and_unactivated_creations(monkeypatch):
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
            candidate(
                "enabled",
                mode="real",
                instrument="XSHG:510300",
                initial_state="created",
                activated=True,
            ),
        ),
    )
    visited = []
    monkeypatch.setattr(jobs, "Session", lambda _: session)
    monkeypatch.setattr(jobs, "dispatch", lambda _, identifier: visited.append(identifier) or True)
    assert jobs.scan(object(), now=NOW) == {"checked": 2, "failed": 0}
    assert visited == ["real", "enabled"]


def test_connected_database_mismatch_fails_closed(monkeypatch):
    session = FakeSession("laicai_test_valuation", "laicai")
    monkeypatch.setattr(jobs, "Session", lambda _: session)
    with pytest.raises(jobs.ValuationJobRejected, match="DATABASE_MISMATCH"):
        jobs.scan(object(), now=NOW)


def test_scan_is_fair_bounded_lockless_and_includes_all_lifecycle_states(monkeypatch):
    session = FakeSession("laicai_test_valuation", rows=range(80))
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
    assert "LEFT OUTER JOIN valuation_jobs" in sql
    assert "desired_state" not in sql and "archived" not in sql
    assert "valuation_jobs.last_seen_revision != simulation_accounts.revision" in sql
    assert "ORDER BY coalesce(" in sql
    assert "simulation_accounts.created_at <= " in sql
    assert "simulation_accounts.instrument_id LIKE 'TEST:%%'" in sql


@pytest.mark.parametrize(
    "value", [None, 1, "2026", NOW.replace(tzinfo=None), NOW - timedelta(seconds=1)]
)
def test_clock_must_be_aware_and_monotonic(value):
    with pytest.raises(jobs.ValuationJobRejected, match="CLOCK_INVALID"):
        jobs._time(value, after=NOW)


@pytest.mark.parametrize("status", jobs.STATUSES)
def test_every_result_gets_bounded_recheck_without_losing_old_report(status):
    session, value = FakeSession(), job()
    jobs.update_job(session, value, now=NOW, head_revision=4, status=status)
    assert value.last_seen_revision == 4 and value.status == status
    assert value.last_report_id == "b" * 64 and value.last_input_hash == "a" * 64
    assert value.next_check_at == NOW + timedelta(minutes=15)
    assert session.flushes == 1


def test_report_prefix_can_be_older_than_the_current_scanned_head():
    value = job()
    jobs.update_job(
        FakeSession(),
        value,
        now=NOW,
        head_revision=10,
        status="incomplete",
        input_hash="c" * 64,
        report_id="d" * 64,
        reason_code="MISSING_PRICE",
    )
    assert value.last_seen_revision == 10 and value.last_report_id == "d" * 64
    assert value.last_input_hash == "c" * 64 and value.reason_code == "MISSING_PRICE"


@pytest.mark.parametrize(
    "changes,reason",
    [
        ({"head_revision": -1}, "STATE_INVALID"),
        ({"head_revision": True}, "STATE_INVALID"),
        ({"head_revision": 2}, "HEAD_REGRESSED"),
        ({"status": "running"}, "STATE_INVALID"),
        ({"input_hash": "x" * 64}, "REFERENCE_INVALID"),
        ({"report_id": "a"}, "REFERENCE_INVALID"),
        ({"next_check_at": NOW}, "RECHECK_NOT_FUTURE"),
        ({"next_check_at": NOW - timedelta(seconds=1)}, "CLOCK_INVALID"),
    ],
)
def test_invalid_job_update_is_rejected_before_mutation(changes, reason):
    value = job()
    before = jobs._marker(value)
    with pytest.raises(jobs.ValuationJobRejected, match=reason):
        jobs.update_job(
            FakeSession(),
            value,
            **{
                "now": NOW,
                "head_revision": 3,
                "status": "ready",
                **changes,
            },
        )
    assert jobs._marker(value) == before


@pytest.mark.parametrize(
    "code", [None, "postgresql://secret:password@host/db", "bad code", "A" * 65]
)
def test_diagnostic_codes_do_not_leak_secrets(code):
    value = job()
    jobs.update_job(
        FakeSession(), value, now=NOW, head_revision=3, status="blocked", reason_code=code
    )
    assert value.reason_code == (None if code is None else "VALUATION_FAILED")


def test_valuation_jobs_remain_independent_of_the_frozen_account_dependency_set():
    from laicai.execution import accounts

    names = {module.__name__ for module in accounts._FROZEN_MODULES}
    assert "laicai.execution.valuation_jobs" not in names
    assert "laicai.execution.valuation_models" not in names
    assert accounts.environment_manifest()["contract"] == "forward-account/v8"
    assert {
        "laicai.execution.decision_receipt_contract",
        "laicai.execution.decision_receipts",
    } <= names
    assert {"laicai.execution.subjects", "laicai.execution.job_subjects"} <= names
    assert {
        "laicai.execution.benchmark",
        "laicai.execution.benchmark_service",
        "laicai.execution.benchmark_sources",
    } <= names
