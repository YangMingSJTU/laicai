"""Opt-in normal TEST downloads; no claim of a real-source export permission."""

import copy
import csv
import hashlib
import io
import json
import os

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session
from test_backtest_export import RAW_KEYS, keys_recursively
from test_release_report_target_pg import seed_report_target
from test_release_results_pg import FLAGS, CleanupUnconfirmed, fingerprint, readonly_sql
from test_release_results_pg import owned as owned

from laicai.execution import accounts
from laicai.main import create_app
from laicai.research.backtests import routes, service
from laicai.research.backtests.models import BacktestDataset, BacktestReportRecord

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(flag) != "1" for flag in FLAGS),
        reason="Explicit new-owned release-results PG and isolation opt-ins required",
    ),
]


def seed_export_report(owned):
    """Preserve all normal seed resources and compute only the original oldest job."""
    return seed_report_target(owned)


def _headers(response, *, status, code=None):
    assert response.status_code == status
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    if code is not None:
        assert "content-disposition" not in response.headers
        assert set(response.json()) == {"detail"}
        assert set(response.json()["detail"]) == {"code", "message"}
        assert response.json()["detail"]["code"] == code


def _exercise(owned, monkeypatch, record_property):
    resources = seed_export_report(owned)
    run = resources.target_run
    assert resources.target_ordinal > 100 and len(resources.tickets) == 111
    with Session(owned.engine) as session:
        record = session.get(BacktestReportRecord, run["report_id"])
        dataset = session.get(BacktestDataset, run["dataset_id"])
        assert dataset.data_mode == "fixture" and dataset.derived_export_allowed is True
        assert record.run_id == run["id"]
        assert service.digest({"run_id": record.run_id, "payload": record.payload}) == record.id
        expected = routes.public_report(record)
        frozen_payload = copy.deepcopy(record.payload)
    baseline = fingerprint(owned.engine)
    for name in ("read_account", "_reconstruct"):
        monkeypatch.setattr(accounts, name, lambda *_a, **_k: pytest.fail("financial replay"))

    # Observe the actual policy function without replacing its behavior or permissions.
    original_check = service.check_dataset
    policy_reads = []

    def check_dataset(session, dataset):
        policy_reads.append((dataset.id, dataset.data_mode, dataset.derived_export_allowed))
        return original_check(session, dataset)

    monkeypatch.setattr(service, "check_dataset", check_dataset)
    path = f"/api/v1/backtests/reports/{run['report_id']}/export"
    with TestClient(create_app(owned.settings)) as client:
        with readonly_sql(client.app.state.engine) as queries:
            downloaded = client.get(path, params={"format": "json"})
            _headers(downloaded, status=200)
            assert downloaded.headers["content-type"] == "application/json"
            assert (
                downloaded.headers["content-disposition"]
                == f'attachment; filename="backtest-{run["report_id"]}.json"'
            )
            # Parse the received bytes, rather than substituting a planned response.
            actual = json.loads(downloaded.content)
            assert actual == expected
            assert not RAW_KEYS.intersection(keys_recursively(actual))
            assert downloaded.content == json.dumps(
                expected, ensure_ascii=False, allow_nan=False
            ).encode("utf-8")
            csv_download = client.get(path, params={"format": "csv"})
            _headers(csv_download, status=200)
            assert csv_download.headers["content-type"] == "text/csv; charset=utf-8"
            assert (
                csv_download.headers["content-disposition"]
                == f'attachment; filename="backtest-{run["report_id"]}.csv"'
            )
            assert csv_download.content.startswith(b"\xef\xbb\xbf")
            table = list(csv.DictReader(io.StringIO(csv_download.content.decode("utf-8-sig"))))
            series = expected["result"]["series"]
            assert len(table) == len(series) > 0
            assert list(table[0]) == [
                "report_id",
                "kind",
                "data_mode",
                "quality",
                "release_id",
                "instrument_id",
                "currency",
                "unit",
                "as_of",
                "known_at",
                "strategy_nav",
                "benchmark_nav",
                "strategy_equity",
                "benchmark_equity",
                "strategy_return",
                "benchmark_return",
            ]
            for row, point in zip(table, series, strict=True):
                assert row == {
                    "report_id": run["report_id"],
                    "kind": "historical_backtest",
                    "data_mode": "fixture",
                    "quality": expected["result"]["research_quality"],
                    "release_id": resources.release["id"],
                    "instrument_id": resources.instrument_id,
                    "currency": "CNY",
                    "unit": "nav=ratio;equity=currency",
                    "as_of": point["as_of"],
                    "known_at": point["known_at"],
                    "strategy_nav": point["strategy"]["nav"],
                    "benchmark_nav": point["benchmark"]["nav"],
                    "strategy_equity": point["strategy"]["equity"],
                    "benchmark_equity": point["benchmark"]["equity"],
                    "strategy_return": point["strategy_daily_return"] or "",
                    "benchmark_return": point["benchmark_daily_return"] or "",
                }
            missing = client.get("/api/v1/backtests/reports/" + "f" * 64 + "/export")
            _headers(missing, status=404, code="REPORT_NOT_FOUND")
            invalid = client.get(path, params={"format": "xml"})
            _headers(invalid, status=422, code="BACKTEST_EXPORT_INVALID_QUERY")
            # Both real downloads ran the unchanged original policy, no fake 403.
            assert policy_reads == [(resources.dataset_id, "fixture", True)] * 2
            assert sum("FROM BACKTEST_REPORTS" in sql for sql in queries) == 3
            assert sum("FROM BACKTEST_DATASETS" in sql for sql in queries) == 2
            assert not any(
                "FROM SIMULATION_FACTS" in sql or "FROM SIMULATION_COMMANDS" in sql
                for sql in queries
            )
            assert not any("FROM MARKET_" in sql for sql in queries)
        assert fingerprint(owned.engine) == baseline
        with Session(owned.engine) as session:
            assert session.get(BacktestReportRecord, run["report_id"]).payload == frozen_payload
    # Raw received bodies are nonempty and distinct formats; the parent live chain
    # independently retains actual files and hashes, not this unit's planned data.
    assert len(downloaded.content) > 0 and len(csv_download.content) > 0
    assert (
        hashlib.sha256(downloaded.content).digest() != hashlib.sha256(csv_download.content).digest()
    )
    record_property("normal_fixture_json_csv_and_closed_http_errors", True)
    record_property("exports_unchanged_69_tables_106_protections_13_sequences", True)


def test_normal_report_exports_are_readonly_and_recheck_permission(
    owned, monkeypatch, record_property
):
    owned.outcome_unconfirmed = True
    try:
        _exercise(owned, monkeypatch, record_property)
    except BaseException as error:
        raise CleanupUnconfirmed() from error
    # The yield fixture checks this flag itself; pytest does not throw body failures back.
    owned.outcome_unconfirmed = False
