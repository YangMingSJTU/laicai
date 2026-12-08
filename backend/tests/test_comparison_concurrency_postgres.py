"""Independent-session comparison acceptance on committed, uniquely owned TEST pairs.

These cases never scan queues or clean up immutable history. Setup is committed
so two real PostgreSQL connections see the same fixture; retained rows belong to
the explicitly configured dedicated test database.
"""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from threading import Barrier

import pytest
from sqlalchemy import event, select, text
from sqlalchemy.orm import Session
from test_comparison_service_postgres import prepare
from test_execution_accounts_postgres import counts, database

from laicai.execution import accounts, valuation_sources
from laicai.execution import comparison_service as service
from laicai.execution.comparison_models import SimulationComparisonJob, SimulationComparisonReport
from laicai.execution.models import SimulationAccount
from laicai.execution.valuation_models import SimulationValuationReport

pytestmark = pytest.mark.integration
__all__ = ["database"]


def financial_snapshot(session, item):
    result = {}
    # Reads also follow the account lock order, rather than introducing another
    # lock ordering merely to assert the before/after state.
    for identifier in sorted((item.strategy_account_id, item.benchmark_account_id)):
        result[identifier] = {
            "account": accounts.read_account(session, identifier, test_scope=True),
            "counts": counts(session, identifier),
            "valuations": list(
                session.scalars(
                    select(SimulationValuationReport.id)
                    .where(SimulationValuationReport.account_id == identifier)
                    .order_by(SimulationValuationReport.sequence)
                )
            ),
        }
    return deepcopy(result)


def comparison_ids(session, item):
    return list(
        session.scalars(
            select(SimulationComparisonReport.id)
            .where(SimulationComparisonReport.pair_id == item.pair_id)
            .order_by(SimulationComparisonReport.sequence)
        )
    )


def seed_committed(database, monkeypatch):
    with Session(database) as session, session.begin():
        item = prepare(session, monkeypatch)
        before = financial_snapshot(session, item)
        assert comparison_ids(session, item) == []
        assert session.get(SimulationComparisonJob, item.pair_id) is None
    return item, before


def test_two_sessions_lock_pair_in_same_order_and_create_one_comparison(database, monkeypatch):
    item, before = seed_committed(database, monkeypatch)
    supplied = item.valuation_input
    provider_pids = []

    def provider(loader, context, now):
        assert now == item.clock.now
        assert context.id == item.strategy_account_id
        assert loader.scalar(text("SHOW transaction_read_only")) == "on"
        provider_pids.append(loader.scalar(text("SELECT pg_backend_pid()")))
        assert loader.get(SimulationAccount, item.strategy_account_id) is not None
        # Keep the real separate read-only connection and detached context path.
        context.projection.clear()
        return supplied

    monkeypatch.setattr(valuation_sources, "PROVIDERS", {item.instrument_id: provider})
    barrier = Barrier(2)
    owned_ids = {item.strategy_account_id, item.benchmark_account_id}

    def run():
        locks, financial_writes = [], []

        def trace(_connection, _cursor, statement, parameters, *_args):
            sql = statement.strip()
            if "FROM simulation_accounts" in sql and "FOR UPDATE" in sql:
                identifiers = [value for value in parameters.values() if value in owned_ids]
                assert len(identifiers) == 1
                locks.append(("account", identifiers[0]))
            if "FROM comparison_jobs" in sql and "FOR UPDATE" in sql:
                locks.append(("job", item.pair_id))
            if sql.startswith(
                (
                    "INSERT INTO simulation_",
                    "UPDATE simulation_",
                    "DELETE FROM simulation_",
                    "INSERT INTO account_valuations",
                    "UPDATE account_valuations",
                    "DELETE FROM account_valuations",
                )
            ):
                financial_writes.append(sql.partition(" ")[0])

        with Session(database) as session, session.begin():
            session.execute(text("SET LOCAL lock_timeout = '5s'"))
            session.execute(text("SET LOCAL statement_timeout = '15s'"))
            pid = session.scalar(text("SELECT pg_backend_pid()"))
            connection = session.connection()
            event.listen(connection, "before_cursor_execute", trace)
            try:
                barrier.wait(timeout=5)
                result = service.refresh(session, item.strategy_account_id, test_scope=True)
            finally:
                event.remove(connection, "before_cursor_execute", trace)
        return result, pid, locks, financial_writes

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(run) for _ in range(2)]
        attempts = [future.result(timeout=25) for future in futures]

    results = [attempt[0] for attempt in attempts]
    writer_pids = {attempt[1] for attempt in attempts}
    assert len(writer_pids) == 2
    assert len(provider_pids) == 2 and not writer_pids.intersection(provider_pids)
    assert all(value["status"] == "complete" for value in results)
    assert sum(value["created"] for value in results) == 1
    assert results[0]["report_id"] == results[1]["report_id"]
    expected_locks = [("account", identifier) for identifier in sorted(owned_ids)]
    expected_locks.append(("job", item.pair_id))
    for _, _, locks, financial_writes in attempts:
        assert locks == expected_locks
        assert financial_writes == []

    with Session(database) as session, session.begin():
        assert financial_snapshot(session, item) == before
        assert comparison_ids(session, item) == [results[0]["report_id"]]
        job = session.get(SimulationComparisonJob, item.pair_id)
        assert job.status == "ready" and job.last_report_id == results[0]["report_id"]
        report = session.get(SimulationComparisonReport, job.last_report_id)
        pair, rows, facts = service.lock_pair(session, item.strategy_account_id, scope="fixture")
        assert (
            service.verify_report(session, pair, rows, facts, report, reproduce=True)["status"]
            == "complete"
        )


@pytest.mark.parametrize("fault", ["report_insert", "job_update"])
def test_real_service_flush_failure_rolls_back_report_job_and_preserves_both_ledgers(
    database, monkeypatch, fault
):
    item, before = seed_committed(database, monkeypatch)
    wanted = {
        "report_insert": "INSERT INTO account_comparisons",
        "job_update": "UPDATE comparison_jobs",
    }[fault]
    hit = []

    def fail(_connection, _cursor, statement, *_args):
        if statement.strip().startswith(wanted):
            hit.append(fault)
            raise RuntimeError("injected comparison transaction failure")

    with (
        pytest.raises(RuntimeError, match="injected comparison transaction failure"),
        Session(database) as session,
        session.begin(),
    ):
        connection = session.connection()
        event.listen(connection, "before_cursor_execute", fail)
        try:
            service.refresh(session, item.strategy_account_id, test_scope=True)
        finally:
            event.remove(connection, "before_cursor_execute", fail)
    assert hit == [fault]

    # A fresh connection observes the committed rollback, not a local identity map.
    with Session(database) as session, session.begin():
        assert comparison_ids(session, item) == []
        assert session.get(SimulationComparisonJob, item.pair_id) is None
        assert financial_snapshot(session, item) == before
        retried = service.refresh(session, item.strategy_account_id, test_scope=True)
        assert retried["created"] is True and retried["status"] == "complete"
    with Session(database) as session, session.begin():
        assert comparison_ids(session, item) == [retried["report_id"]]
        assert (
            session.get(SimulationComparisonJob, item.pair_id).last_report_id
            == retried["report_id"]
        )
        assert financial_snapshot(session, item) == before
