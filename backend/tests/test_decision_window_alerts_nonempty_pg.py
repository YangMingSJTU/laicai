"""Opt-in committed decision-window diagnostics in one owned random TEST DB.

Only the reviewed process helper creates/migrates/drops its marked database.
Normal account/resume/dispatch services seed the temporary DB; the configured
source is never seeded. No Worker/API process, provider network or trigger bypass.
"""

import os
from datetime import UTC, datetime, timedelta

import pytest
from accept_account_matrix import fingerprint
from fastapi.testclient import TestClient
from process_database_support import isolated_process_database
from pydantic import SecretStr
from resume_account_fixtures import approve, key, seed
from sqlalchemy import event, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from test_extended_alerts_nonempty_pg import _actual_identity, _no_private_fields
from test_resume_accounts_postgres import cash_target_due, dispatch, resume, window

from laicai.execution import accounts, decision_jobs, resume_gate, signals
from laicai.execution.decision_receipt_models import SimulationDecisionReceipt
from laicai.execution.models import SimulationDecisionWindow, SimulationFact
from laicai.main import create_app
from laicai.platform import alert_routes
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.health import database_health
from laicai.research.strategies import registry

FLAGS = (
    "LAICAI_DECISION_WINDOW_ALERTS_NONEMPTY_ACCEPTANCE",
    "LAICAI_E2E_DATABASE_ISOLATED",
)
PATH = "/api/v1/system/alerts"
COVERAGE = [
    "market_research",
    "registered_observation",
    "backtest",
    "order_confirmation",
    "corporate_action",
    "account_valuation",
    "account_comparison",
    "prediction_maturity",
    "decision_window",
]
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(flag) != "1" for flag in FLAGS),
        reason="Explicit nonempty decision-alerts acceptance and isolated flags required",
    ),
]


def _source_settings():
    if any(os.environ.get(flag) != "1" for flag in FLAGS):
        raise RuntimeError("DECISION_ALERTS_EXPLICIT_ISOLATION_REQUIRED")
    configured = make_url(os.environ.get("LAICAI_TEST_DATABASE_URL", ""))
    if (
        configured.drivername != "postgresql+psycopg"
        or (configured.host, configured.port, configured.username) != ("127.0.0.1", 15432, "laicai")
        or not configured.database
        or "test" not in configured.database.lower().split("_")
        or configured.query
    ):
        raise RuntimeError("DECISION_ALERTS_SOURCE_TARGET_INVALID")
    return Settings(
        database_url=SecretStr(os.environ["LAICAI_TEST_DATABASE_URL"]),
        static_dir=None,
        market_collection_enabled=False,
        fund_distributions_enabled=False,
    )


def _seed_history(session, monkeypatch, progress):
    close = (datetime.now(UTC) + timedelta(days=10)).replace(
        hour=15, minute=0, second=0, microsecond=0
    )
    results = {}
    progress["stage"] = "seed-old-epoch-missed"
    with monkeypatch.context() as patch:
        item = seed(session, patch, decision_close=close, extra_sessions=2)
        resume(session, item)
        original = window(session, item)
        item.clock.now = original.window_end
        response = dispatch(session, item, original)
        assert original.status == "missed" and response["orders"] == []
        old_epoch, original_id = original.resume_fact_id, original.id
        item.clock.now += timedelta(minutes=1)
        paused = accounts.set_state(
            session,
            item.account_id,
            state="paused",
            expected_revision=response["revision"],
            key=key(),
            test_scope=True,
        )
        assert paused["desired_state"] == "paused"
        approve(item, patch)
        resumed = resume(session, item)
        assert resumed["desired_state"] == "running"
        epochs = list(
            session.scalars(
                select(SimulationFact)
                .where(
                    SimulationFact.account_id == item.account_id,
                    SimulationFact.operation == "resume",
                )
                .order_by(SimulationFact.sequence)
            )
        )
        assert len(epochs) == 2 and epochs[0].id == old_epoch != epochs[1].id
        assert session.get(SimulationDecisionWindow, original_id).status == "missed"
        results["missed"] = {
            "account_id": item.account_id,
            "window_id": original_id,
            "epoch": old_epoch,
            "new_epoch": epochs[1].id,
            "source": "missed",
        }

    progress["stage"] = "seed-unscanned-overdue"
    with monkeypatch.context() as patch:
        item = seed(session, patch, decision_close=close)
        resume(session, item)
        original = window(session, item)
        assert original.status == "waiting" and original.last_checked_at is None
        results["overdue"] = {
            "account_id": item.account_id,
            "window_id": original.id,
            "epoch": original.resume_fact_id,
            "source": "waiting",
        }

    progress["stage"] = "seed-no-trade-successor-gap"
    with monkeypatch.context() as patch:
        item = seed(session, patch, decision_close=close)
        cash_target_due(session, item, patch)
        original = window(session, item)
        response = dispatch(session, item, original)
        assert original.status == "no_trade" and original.reason_code == "TARGET_ALREADY_MET"
        assert original.successor_reason_code == "NEXT_COVERAGE_MISSING"
        assert response["orders"] == [] and response["frozen_cash"] == "0"
        receipt = session.scalar(
            select(SimulationDecisionReceipt).where(
                SimulationDecisionReceipt.window_id == original.id
            )
        )
        assert receipt is not None and receipt.reason_code == "TARGET_ALREADY_MET"
        results["coverage"] = {
            "account_id": item.account_id,
            "window_id": original.id,
            "epoch": original.resume_fact_id,
            "source": "no_trade",
            "receipt_id": receipt.id,
        }

    progress["stage"] = "seed-current-waiting-input"
    with monkeypatch.context() as patch:
        item = seed(session, patch, decision_close=close + timedelta(days=1))
        resume(session, item)
        original = window(session, item)
        item.clock.now = item.close + timedelta(hours=1)
        response = dispatch(session, item, original)
        assert original.status == "waiting_input"
        assert original.reason_code == "REGISTERED_FORMAL_OBSERVATION_REQUIRED"
        assert response["orders"] == [] and response["frozen_cash"] == "0"
        results["waiting"] = {
            "account_id": item.account_id,
            "window_id": original.id,
            "epoch": original.resume_fact_id,
            "source": "waiting_input",
        }
        checked_at = item.clock.now + timedelta(seconds=1)
    return results, checked_at


def _read_api(client, expected, checked_at):
    calls, snapshots = [], []
    requested_scope = ["fixture"]

    def guard(connection, _cursor, statement, parameters, *_args):
        normalized = " ".join(statement.upper().split())
        assert (
            normalized.startswith("SELECT ")
            or normalized.startswith("SHOW ")
            or normalized == "SET TRANSACTION READ ONLY"
        )
        assert not any(
            marker in normalized
            for marker in ("FOR UPDATE", "FOR SHARE", "PG_ADVISORY", "SKIP LOCKED")
        )
        calls.append(normalized.split()[0])
        if " FROM DECISION_WINDOWS " not in normalized:
            return
        assert connection.get_isolation_level() == "REPEATABLE READ"
        assert connection.exec_driver_sql("SHOW transaction_read_only").scalar_one() == "on"
        if "LEFT OUTER JOIN SIMULATION_ACCOUNTS" not in normalized:
            # Attention separately reads complete registered windows before
            # verifying the account/history. This is not the minimal diagnostic
            # projection, but it remains in the same RR/RO transaction above.
            assert "DECISION_WINDOWS.CALENDAR" in normalized
            assert "DECISION_WINDOWS.ACCOUNT_ID IN" in normalized
            return
        assert "SIMULATION_ACCOUNTS" in normalized and "DATA_MODE" in normalized
        assert not any(
            marker in normalized
            for marker in (
                ".PAYLOAD",
                ".BINDING",
                ".PROJECTION",
                "BAR_REVISIONS",
                "STRATEGY_INSTANCES",
            )
        )
        modes = [value for key, value in parameters.items() if key.startswith("data_mode")]
        assert modes and set(modes) == {requested_scope[0]}
        snapshots.append(requested_scope[0])

    def get(params):
        requested_scope[0] = params.get("scope", "real")
        before = len(snapshots)
        response = client.get(PATH, params=params)
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        assert len(snapshots) == before + 1
        body = response.json()
        assert body["scope"] == requested_scope[0] and body["coverage"] == COVERAGE
        assert datetime.fromisoformat(body["checked_at"]) == checked_at
        _no_private_fields(body)
        return body

    event.listen(client.app.state.engine, "before_cursor_execute", guard)
    try:
        body = get({"scope": "fixture", "status": "all", "limit": 20})
        projected = {
            row["decision_window"]["window_id"]: row
            for row in body["items"]
            if row["decision_window"] is not None
        }
        assert set(projected) == {value["window_id"] for value in expected.values()}
        for value in expected.values():
            row = projected[value["window_id"]]
            assert row["object_id"] == row["decision_window"]["account_id"] == value["account_id"]
            assert row["source_status"] == value["source"]
            assert row["decision_window"]["resume_fact_id"] == value["epoch"]
            assert row["instrument_id"].startswith("TEST:")
            assert row["attempt"] is row["recovery"] is row["account_job"] is None
            assert row["confirmation"] is row["comparison_job"] is row["prediction"] is None
        missed = projected[expected["missed"]["window_id"]]
        assert missed["reason_code"] == "DECISION_WINDOW_MISSED" and missed["state"] == "active"
        assert missed["decision_window"]["resume_fact_id"] != expected["missed"]["new_epoch"]
        assert "历史" in missed["message"]
        overdue = projected[expected["overdue"]["window_id"]]
        assert overdue["reason_code"] == "DECISION_WINDOW_OVERDUE"
        assert overdue["source_status"] == "waiting" and overdue["severity"] == "warning"
        assert overdue["decision_window"]["last_checked_at"] is None
        assert overdue["occurred_at"] == overdue["decision_window"]["window_end"]
        coverage = projected[expected["coverage"]["window_id"]]
        assert coverage["reason_code"] == "DECISION_NEXT_COVERAGE_MISSING"
        assert (
            coverage["source_status"] == "no_trade"
            and coverage["decision_window"]["successor_missing"]
        )
        assert coverage["occurred_at"] == coverage["decision_window"]["last_checked_at"]
        assert expected["coverage"]["receipt_id"] not in str(body)
        waiting = projected[expected["waiting"]["window_id"]]
        assert waiting["reason_code"] == "DECISION_WAITING_INPUT"
        assert waiting["state"] == "waiting" and waiting["severity"] == "info"
        assert datetime.fromisoformat(waiting["decision_window"]["next_check_at"]) > checked_at
        assert body["counts"] == {"active": 3, "waiting": 1, "recovered": 0, "closed": 0}

        first = get({"scope": "fixture", "status": "all", "limit": 1})
        rows, cursor = list(first["items"]), first["next_cursor"]
        while cursor is not None:
            assert len(rows) < 20
            following = get({"scope": "fixture", "status": "all", "limit": 1, "cursor": cursor})
            assert following["counts"] == first["counts"]
            assert following["attention"]["counts"] == first["attention"]["counts"]
            assert following["filtered_count"] == first["filtered_count"]
            rows.extend(following["items"])
            cursor = following["next_cursor"]
        assert rows == body["items"] and len({row["id"] for row in rows}) == 4
        active = get({"scope": "fixture", "status": "active", "limit": 20})
        assert active["counts"] == body["counts"]
        assert active["attention"]["counts"] == body["attention"]["counts"]
        assert active["attention"]["counts"] == {"active": 2, "waiting": 1, "historical_missed": 1}
        assert len(active["items"]) == active["filtered_count"] == 3
        assert active["attention"]["counts"]["historical_missed"] == 1
        expected_current = {
            item["alert_id"] for item in body["attention"]["items"] if item["state"] is not None
        }
        assert [item["id"] for item in active["items"]] == [
            item["id"] for item in body["items"] if item["id"] in expected_current
        ]
        assert missed["id"] not in expected_current  # New resume does not erase the old outcome.
        for params in ({}, {"scope": "real", "status": "all"}):
            real = get(params)
            assert real["items"] == [] and not any(real["counts"].values())
        before = len(calls)
        for params, status in (
            ({"scope": "real", "status": "all", "limit": 1, "cursor": first["next_cursor"]}, 400),
            ({"scope": "fixture", "account_id": "PRIVATE_DIAGNOSTIC"}, 400),
            ({"scope": "PRIVATE_DIAGNOSTIC"}, 422),
        ):
            response = client.get(PATH, params=params)
            assert response.status_code == status
            assert response.headers["cache-control"] == "no-store"
            assert "PRIVATE_DIAGNOSTIC" not in response.text and "items" not in response.json()
        for method in (client.post, client.put, client.patch, client.delete):
            assert method(PATH, params={"scope": "fixture"}).status_code == 405
        assert len(calls) == before
    finally:
        event.remove(client.app.state.engine, "before_cursor_execute", guard)


def _acceptance(monkeypatch, progress):
    settings = _source_settings()
    source = create_database_engine(settings)
    try:
        _actual_identity(source)
        original = fingerprint(source)
        try:
            with monkeypatch.context() as environment:
                environment.setenv("LAICAI_MARKET_COLLECTION_ENABLED", "0")
                environment.setenv("LAICAI_FUND_DISTRIBUTIONS_ENABLED", "0")
                with isolated_process_database(settings) as lease:
                    assert lease.name != source.url.database
                    engine = create_database_engine(lease.settings)
                    try:
                        progress["stage"] = "owned-database-identity"
                        _actual_identity(engine)
                        assert database_health(engine).status == "ready"
                        with Session(engine, expire_on_commit=False) as session, session.begin():
                            expected, checked_at = _seed_history(session, monkeypatch, progress)
                        progress["stage"] = "committed-history"
                        with engine.connect().execution_options(
                            isolation_level="REPEATABLE READ"
                        ) as connection:
                            with connection.begin():
                                connection.execute(text("SET TRANSACTION READ ONLY"))
                                with Session(connection, autoflush=False) as session:
                                    for value in expected.values():
                                        stored = session.get(
                                            SimulationDecisionWindow, value["window_id"]
                                        )
                                        assert stored.status == value["source"]
                                    assert (
                                        len(
                                            list(
                                                session.scalars(
                                                    select(SimulationDecisionReceipt.id)
                                                )
                                            )
                                        )
                                        == 1
                                    )
                        baseline = fingerprint(engine)

                        class FixtureDateTime(datetime):
                            @classmethod
                            def now(cls, tz=None):
                                return checked_at.astimezone(tz)

                        def forbidden(*_args, **_kwargs):
                            raise AssertionError("READONLY_ALERT_GET_CALLED_A_PRODUCER")

                        progress["stage"] = "committed-readonly-api"
                        with monkeypatch.context() as patch:
                            patch.setattr(alert_routes, "datetime", FixtureDateTime)
                            for module, name in (
                                (accounts, "submit_scheduled"),
                                (accounts, "resume_account"),
                                (decision_jobs, "scan"),
                                (decision_jobs, "dispatch"),
                                (resume_gate, "evaluate_submission"),
                                (signals, "build_registered_decision"),
                                (registry, "evaluate_snapshot"),
                            ):
                                patch.setattr(module, name, forbidden)
                            with TestClient(create_app(lease.settings)) as client:
                                _read_api(client, expected, checked_at)
                        progress["stage"] = "owned-history-preservation"
                        assert fingerprint(engine) == baseline
                    finally:
                        engine.dispose()
        finally:
            previous = progress["stage"]
            progress["stage"] = "source-history-preservation"
            assert fingerprint(source) == original
            progress["stage"] = previous
    finally:
        source.dispose()


def test_committed_decision_diagnostics_keep_old_missed_and_original_outcomes_readonly(monkeypatch):
    # Third-party errors may contain conninfo: emit only this controlled stage.
    progress = {"stage": "source-isolation-guard"}
    failed_stage = None
    try:
        _acceptance(monkeypatch, progress)
    except Exception:
        failed_stage = progress["stage"]
    if failed_stage is not None:
        pytest.fail("DECISION_ALERTS_NONEMPTY_FAILED: " + failed_stage, pytrace=False)
