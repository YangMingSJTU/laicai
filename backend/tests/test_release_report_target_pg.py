"""Opt-in normal exact-report target reads in a fresh owned TEST database."""

import os
import re
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_release_results_pg import FLAGS, CleanupUnconfirmed, fingerprint, readonly_sql, seed
from test_release_results_pg import owned as owned

from laicai.execution import accounts
from laicai.main import create_app
from laicai.research.backtests import jobs, service
from laicai.research.backtests.models import BacktestRun

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(flag) != "1" for flag in FLAGS),
        reason="Explicit new-owned release-results PG and isolation opt-ins required",
    ),
]


def seed_report_target(owned):
    """Normal frozen input/job for ticket zero; no Worker or fabricated report."""
    resources = seed(owned, compute_report=False)
    jobs.execute(owned.engine, *resources.tickets[0])
    with Session(owned.engine) as session:
        row = session.get(BacktestRun, resources.tickets[0][0])
        assert row.status == "succeeded" and row.report_id is not None
        run = service.run_dict(row)
        ordered = list(
            session.scalars(
                select(BacktestRun.id)
                .where(BacktestRun.release_id == resources.release["id"])
                .order_by(BacktestRun.created_at.desc(), BacktestRun.id.desc())
            )
        )
        ordinal = ordered.index(row.id) + 1
        assert len(ordered) == 111 and ordinal > 100
    return SimpleNamespace(**vars(resources), target_run=run, target_ordinal=ordinal)


def _exercise(owned, monkeypatch, record_property):
    resources = seed_report_target(owned)
    selected, run = resources.release, resources.target_run
    assert selected["archived"] is True
    baseline = fingerprint(owned.engine)
    for name in ("read_account", "_reconstruct"):
        monkeypatch.setattr(accounts, name, lambda *_a, **_k: pytest.fail("financial replay"))
    # These are gates for new work/export, never historical metadata or report reads.
    for name in ("check_dataset", "check_research"):
        monkeypatch.setattr(service, name, lambda *_a, **_k: pytest.fail("new-work approval"))
    path = f"/api/v1/strategies/releases/{selected['id']}/backtests/{run['id']}"
    query = {
        "scope": "fixture",
        "instrument_id": resources.instrument_id,
        "report_id": run["report_id"],
    }
    with TestClient(create_app(owned.settings)) as client:
        with readonly_sql(client.app.state.engine) as queries:
            response = client.get(path, params=query)
            assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
            target = response.json()
            assert set(target) == {
                "contract",
                "release_id",
                "instrument_id",
                "scope",
                "config_hash",
                "code_hash",
                "checked_at",
                "item",
            }
            assert target["contract"] == "strategy-release-backtest/v1"
            assert target["release_id"] == selected["id"]
            assert target["config_hash"] == selected["config_hash"]
            assert target["code_hash"] == selected["code_hash"]
            assert target["item"] == run and len(target["item"]) == 16
            run_reads = [sql for sql in queries if "FROM BACKTEST_RUNS" in sql]
            assert len(run_reads) == 1
            assert "BACKTEST_RUNS.RELEASE_ID =" in run_reads[0]
            assert "BACKTEST_RUNS.ID =" in run_reads[0]
            assert not any(
                "BACKTEST_RUNS.ENVIRONMENT" in sql
                or "FROM BACKTEST_REPORTS" in sql
                or re.search(r"BACKTEST_RUNS\.REQUEST\s*(?:,|AS\b|FROM\b)", sql)
                for sql in queries
            )
        # Fetch only this original public report after the exact run was admitted.
        report_response = client.get(f"/api/v1/backtests/reports/{run['report_id']}")
        assert report_response.status_code == 200
        assert report_response.headers["cache-control"] == "no-store"
        report = report_response.json()
        assert report["id"] == run["report_id"] and report["run_id"] == run["id"]
        assert report["release_id"] == selected["id"] and report["dataset_id"] == run["dataset_id"]
        assert report["strategy_config"] == selected["config"]
        frozen = report["result"]["manifest"]["input"]
        assert frozen["strategy"]["code_hash"] == selected["code_hash"]
        assert frozen["instrument_id"] == resources.instrument_id
        assert "bars" not in frozen and "sessions" not in frozen["calendar"]
        with readonly_sql(client.app.state.engine):
            wrong = client.get(path, params={**query, "report_id": "f" * 64})
            assert wrong.status_code == 409
            assert wrong.json()["detail"]["code"] == "RELEASE_RESULTS_REPORT_CHANGED"
            pending = client.get(
                path.rsplit("/", 1)[0] + "/" + resources.tickets[1][0], params=query
            )
            assert pending.status_code == 409
            foreign = client.get(
                path.replace(selected["id"], resources.other_release["id"]), params=query
            )
            missing = client.get(
                path.rsplit("/", 1)[0] + "/11111111-1111-4111-8111-111111111111", params=query
            )
            assert foreign.status_code == missing.status_code == 404
            assert foreign.json()["detail"]["code"] == missing.json()["detail"]["code"]
            for response in (wrong, pending, foreign, missing):
                assert response.headers["cache-control"] == "no-store"
    assert fingerprint(owned.engine) == baseline
    record_property("direct_target_beyond_latest_one_hundred", True)
    record_property("direct_get_unchanged_69_tables_106_protections_13_sequences", True)


def test_exact_old_report_target_without_directory_scan_preserves_all_database_state(
    owned, monkeypatch, record_property
):
    try:
        _exercise(owned, monkeypatch, record_property)
    except BaseException as error:
        # pytest resumes yield fixtures via next(); explicitly bridge unknown outcomes.
        owned.outcome_unconfirmed = True
        raise CleanupUnconfirmed() from error
