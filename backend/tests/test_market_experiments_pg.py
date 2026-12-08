"""Finite real PG/HTTP proof on one newly owned TEST chain; no listening service."""

import os
from contextlib import contextmanager
from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import patch
from uuid import uuid4

import accept_current_account_chain as chain
import pytest
from accept_account_matrix import fingerprint
from fastapi.testclient import TestClient
from process_database_support import isolated_process_database
from pydantic import SecretStr
from sqlalchemy import event, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from laicai.execution import comparison_service, valuation_service
from laicai.main import create_app
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine

FLAGS = ("LAICAI_MARKET_EXPERIMENT_ACCEPTANCE", "LAICAI_E2E_DATABASE_ISOLATED")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(flag) != "1" for flag in FLAGS),
        reason="Explicit finite market-experiment and isolated TEST acceptance required",
    ),
]


@contextmanager
def readonly_sql(engine):
    queries = []

    def guard(connection, _cursor, statement, _parameters, *_args):
        normalized = " ".join(statement.upper().split())
        assert normalized.startswith(("SELECT ", "SHOW ")) or normalized == (
            "SET TRANSACTION READ ONLY"
        )
        assert not any(
            marker in normalized for marker in ("FOR UPDATE", "FOR SHARE", "PG_ADVISORY")
        )
        # Health is a separate schema-only preflight; all projection reads share
        # the route's RR/RO transaction, including its actual database identity.
        health = normalized == "SELECT 1" or normalized.startswith(
            (
                "SELECT TO_REGCLASS(",
                "SELECT VERSION_NUM FROM ALEMBIC_VERSION",
                "SELECT VALUE FROM PLATFORM_METADATA",
            )
        )
        if normalized.startswith("SELECT ") and not health:
            assert connection.get_isolation_level() == "REPEATABLE READ"
            assert connection.exec_driver_sql("SHOW transaction_read_only").scalar_one() == "on"
        queries.append(normalized)

    event.listen(engine, "before_cursor_execute", guard)
    try:
        yield queries
    finally:
        event.remove(engine, "before_cursor_execute", guard)


def _get(client, path, params, status=200):
    response = client.get(path, params=params)
    assert response.status_code == status
    assert response.headers["cache-control"] == "no-store"
    return response.json()


def _read_chain(engine, settings, item, progress, *, pending=False):
    before = fingerprint(engine)
    chain.provider_free()
    app = create_app(settings)
    with TestClient(app) as client:
        with (
            readonly_sql(app.state.engine) as queries,
            patch.object(
                comparison_service, "refresh", side_effect=AssertionError("producer called")
            ),
            patch.object(
                valuation_service, "refresh", side_effect=AssertionError("producer called")
            ),
        ):
            base = "/api/v1/market-experiments"
            directory_params = {"scope": "fixture", "instrument_id": item["instrument_id"]}
            selected = {**directory_params, "release_id": item["release_id"]}
            path = base + "/" + item["strategy_account_id"]
            directory = _get(client, base, directory_params)
            assert directory["total_count"] == 1 and len(directory["items"]) == 1
            assert directory["items"][0]["account_id"] == item["strategy_account_id"]
            assert directory["items"][0]["release"]["id"] == item["release_id"]
            assert directory["simulation_enabled"] is False
            assert directory["next_cursor"] is None
            summary = _get(client, path, selected)
            assert summary["account"]["account_id"] == item["strategy_account_id"]
            assert summary["pair_id"] == item["pair_id"]
            assert summary["report_selection"] == "current"
            if pending:
                assert summary["current_status"] == "pending"
                assert summary["current_report_id"] is None and summary["report"] is None
                assert summary["missing_reason"] == "COMPARISON_PENDING"
                assert summary["max_drawdown"]["strategy"] is None
                assert summary["max_drawdown"]["benchmark"] is None
            else:
                assert summary["current_status"] == "ready"
                assert summary["current_report_id"] == item["current_report_id"]
                assert summary["missing_reason"] is None
            fixed = _get(client, path, {**selected, "report_id": item["current_report_id"]})
            report = fixed["report"]
            assert fixed["report_selection"] == "fixed"
            assert fixed["current_status"] == ("pending" if pending else "ready")
            assert report["report_id"] == item["current_report_id"]
            assert report["summary"]["comparable_points"] == 8
            assert Decimal(report["summary"]["strategy"]["end_nav"]) == Decimal("1.0324")
            assert Decimal(report["summary"]["benchmark"]["end_nav"]) == Decimal("1.0972")
            assert Decimal(report["summary"]["strategy"]["period_fees"]) == Decimal("30")
            assert Decimal(report["summary"]["benchmark"]["period_fees"]) == Decimal("90")
            assert Decimal(report["summary"]["excess_return"]) == Decimal("-0.0648")
            assert Decimal(fixed["max_drawdown"]["strategy"]) == Decimal("0.0006")
            assert Decimal(fixed["max_drawdown"]["benchmark"]) == Decimal("0.0018")
            assert fixed["max_drawdown"]["reasons"] == []
            if not pending:
                assert summary["report"] == report
            points = report["points"]
            bounded = _get(
                client,
                path,
                {
                    **selected,
                    "report_id": report["report_id"],
                    "start_at": points[3]["as_of"],
                    "end_at": points[6]["as_of"],
                },
            )
            assert bounded["report"]["points"] == points[3:7]
            assert Decimal(bounded["report"]["summary"]["strategy"]["period_fees"]) == 0
            assert Decimal(bounded["report"]["summary"]["strategy"]["cumulative_fees"]) == 30
            same_point = _get(
                client,
                path,
                {
                    **selected,
                    "report_id": report["report_id"],
                    "start_at": points[0]["as_of"],
                    "end_at": points[0]["as_of"],
                },
            )
            assert len(same_point["report"]["points"]) == 1
            assert Decimal(same_point["max_drawdown"]["strategy"]) == 0
            assert Decimal(same_point["report"]["summary"]["strategy"]["period_return"]) == 0
            history = _get(client, path + "/reports", selected)
            assert history["total_count"] == 1
            assert history["items"][0]["report_id"] == report["report_id"]
            assert history["pair_id"] == item["pair_id"]
            _get(client, path, {**selected, "release_id": str(uuid4())}, 403)
            _get(client, base + "/" + item["benchmark_account_id"], selected, 403)
            _get(client, path, {**selected, "scope": "real"}, 403)
            _get(client, path, {**selected, "report_id": "f" * 64}, 404)
            _get(client, path, {**selected, "start_at": points[0]["as_of"]}, 422)
            _get(
                client,
                path,
                {
                    **selected,
                    "report_id": report["report_id"],
                    "start_at": points[-1]["as_of"],
                    "end_at": points[0]["as_of"],
                },
                422,
            )
            _get(client, base, [*directory_params.items(), ("scope", "fixture")], 422)
            _get(client, base, {**directory_params, "unknown": "1"}, 422)
            assert any("FROM SIMULATION_ACCOUNTS" in query for query in queries)
            assert any("FROM ACCOUNT_COMPARISONS" in query for query in queries)
    chain.provider_free()
    assert fingerprint(engine) == before
    progress["stage"] = (
        "pending-current-withdrawn-fixed-retained" if pending else "normal-chain-readonly-get"
    )


def test_selected_experiment_reads_one_fixed_report_and_withdraws_stale_current():
    progress = {"stage": "source-identity"}
    failed = None
    source, original = None, None
    try:
        settings = Settings(
            database_url=SecretStr(os.environ["LAICAI_TEST_DATABASE_URL"]),
            incident_monitor_enabled=False,
            market_collection_enabled=False,
            fund_distributions_enabled=False,
        )
        url = make_url(settings.require_database_url())
        assert (url.username, url.host, url.port, url.database) == (
            "laicai",
            "127.0.0.1",
            15432,
            chain.DATABASE,
        )
        assert not url.query
        source = create_database_engine(settings)
        with source.connect() as connection:
            assert connection.scalar(text("SELECT current_database()")) == chain.DATABASE
        original = fingerprint(source)
        assert original == chain.read_json(chain.BASELINE)
        with isolated_process_database(settings) as lease:
            engine = create_database_engine(lease.settings)
            try:
                with engine.connect() as connection:
                    assert connection.scalar(text("SELECT current_database()")) == lease.name
                    assert lease.name != chain.DATABASE and "test" in lease.name.split("_")
                progress["stage"] = "owned-normal-nonempty-chain"
                data = chain.scenario(datetime.now(UTC), token=uuid4().hex.upper())
                with engine.begin() as connection:
                    item = chain.prepare_history(connection, data)
                with engine.begin() as connection:
                    chain.finish(connection, data, item)
                _read_chain(engine, lease.settings, item, progress)
                progress["stage"] = "normal-later-valuation-check"
                # A real producer check, not a manually edited queue row, makes
                # the old comparison cease to be the current selection.
                with Session(engine) as session, session.begin():
                    now = datetime.now(UTC)
                    prepared = chain.prepared_valuation(session, data, 6, now)
                    with chain.valuation_inputs({data.frame.identity.id: prepared}):
                        valuation_service.refresh(
                            session, item["strategy_account_id"], test_scope=True
                        )
                _read_chain(engine, lease.settings, item, progress, pending=True)
                assert fingerprint(source) == original
            finally:
                engine.dispose()
    except Exception:
        failed = progress["stage"]
    finally:
        if source is not None:
            try:
                if original is not None and fingerprint(source) != original:
                    failed = "retained-source-changed"
            except Exception:
                failed = "retained-source-recheck"
            finally:
                source.dispose()
    if failed:
        pytest.fail("MARKET_EXPERIMENT_ACCEPTANCE_FAILED: " + failed, pytrace=False)
