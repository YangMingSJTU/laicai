"""Opt-in committed TEST diagnostics in one owned, normally migrated database.

Only the process-database helper creates/migrates/drops its marked random DB.
The configured source is fingerprinted, never seeded. Seed uses only synthetic
fixture providers; readonly GET forbids producers. No API/Worker process,
external source, historical relabelling, or disabled immutable trigger is involved.
"""

import os
from datetime import datetime, timedelta

import pytest
from accept_account_matrix import fingerprint
from fastapi.testclient import TestClient
from process_database_support import isolated_process_database
from pydantic import SecretStr
from sqlalchemy import event, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from test_comparison_service_postgres import prepare as prepare_comparison
from test_prediction_postgres import end_price_batch, publish_snapshot, service_fixture

from laicai.execution import comparison_service, valuation_service
from laicai.main import create_app
from laicai.platform import alert_routes
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.health import database_health
from laicai.research.predictions import service as predictions
from laicai.research.predictions.models import PredictionEvaluationRecord, PredictionRecord
from laicai.research.strategies import registry

FLAGS = (
    "LAICAI_EXTENDED_ALERTS_NONEMPTY_ACCEPTANCE",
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
PRIVATE_FIELDS = {
    "payload",
    "config",
    "projection",
    "binding",
    "start_close",
    "end_close",
    "price_return",
    "matched",
    "target_weight",
    "cash_weight",
    "evidence_hash",
    "report_hash",
    "revision_reason",
    "snapshot_id",
    "calendar_id",
    "bar_ids",
}
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(flag) != "1" for flag in FLAGS),
        reason="Explicit nonempty extended-alerts acceptance and isolated flags required",
    ),
]


def _source_settings():
    if any(os.environ.get(flag) != "1" for flag in FLAGS):
        raise RuntimeError("EXTENDED_ALERTS_EXPLICIT_ISOLATION_REQUIRED")
    configured = make_url(os.environ.get("LAICAI_TEST_DATABASE_URL", ""))
    if (
        configured.drivername != "postgresql+psycopg"
        or (configured.host, configured.port, configured.username) != ("127.0.0.1", 15432, "laicai")
        or not configured.database
        or "test" not in configured.database.lower().split("_")
        or configured.query
    ):
        raise RuntimeError("EXTENDED_ALERTS_SOURCE_TARGET_INVALID")
    return Settings(
        database_url=SecretStr(os.environ["LAICAI_TEST_DATABASE_URL"]),
        static_dir=None,
        market_collection_enabled=False,
        fund_distributions_enabled=False,
    )


def _actual_identity(engine):
    with engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
        with connection.begin():
            connection.execute(text("SET TRANSACTION READ ONLY"))
            actual = connection.execute(
                text(
                    "SELECT current_database(), current_user, "
                    "host(inet_server_addr()), inet_server_port()"
                )
            ).one()
            assert tuple(actual) == (engine.url.database, "laicai", "127.0.0.1", 15432)
            assert "test" in actual[0].lower().split("_")


def _seed_prediction(session, patch, scenario):
    release, batch, clock = service_fixture(session, patch)
    snapshot = publish_snapshot(session, batch)
    kind = "backfill" if scenario == "missing" else "formal"
    if kind == "backfill":
        clock[0] = batch.calendar.sessions[-1].close_at + timedelta(hours=2)
    prediction = predictions.issue_prediction(session, release["id"], snapshot.id, kind=kind)
    if scenario == "pending_due":
        pending = predictions.evaluate_record(session, prediction.id)
        assert pending.status == "pending" and pending.version == 1
        clock[0] = prediction.matures_at + timedelta(hours=2)
        issue, recovered = None, None
    else:
        clock[0] = prediction.matures_at + timedelta(hours=2)
        issue = predictions.evaluate_record(session, prediction.id)
        assert issue.status == "missing" and issue.version == 1
        recovered = None
        if scenario == "recovered":
            publish_snapshot(session, end_price_batch(batch))
            recovered = predictions.evaluate_record(session, prediction.id)
            assert recovered.status == "evaluated" and recovered.version == 2
            assert recovered.revises_id == issue.id
            assert recovered.recorded_at == issue.recorded_at == clock[0]
            assert recovered.evaluated_at == issue.evaluated_at == clock[0]
    return {
        "id": prediction.id,
        "release": release["id"],
        "instrument": prediction.instrument_id,
        "kind": kind,
        "due": prediction.matures_at,
        "checked_at": clock[0],
        "issue_id": issue.id if issue is not None else None,
        "recovered_id": recovered.id if recovered is not None else None,
        "private_ids": (prediction.snapshot_id, prediction.calendar_id, prediction.input_hash),
    }


def _no_private_fields(value):
    if isinstance(value, dict):
        assert not (PRIVATE_FIELDS & value.keys())
        for nested in value.values():
            _no_private_fields(nested)
    elif isinstance(value, list):
        for nested in value:
            _no_private_fields(nested)


def _guarded_requests(client, comparison, subjects, checked_at):
    typed_queries, calls = [], []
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
        table = next(
            (
                name
                for name in ("COMPARISON_JOBS", "PREDICTION_EVALUATIONS", "PREDICTIONS")
                if f" FROM {name} " in normalized
            ),
            None,
        )
        if table is None:
            return
        assert connection.get_isolation_level() == "REPEATABLE READ"
        assert connection.exec_driver_sql("SHOW transaction_read_only").scalar_one() == "on"
        assert "BAR_REVISIONS" not in normalized and "STRATEGY_INSTANCES" not in normalized
        modes = [value for key, value in parameters.items() if key.startswith("data_mode")]
        assert modes and set(modes) == {requested_scope[0]}
        typed_queries.append(table)

    def request(params):
        requested_scope[0] = params.get("scope", "real")
        before = len(typed_queries)
        response = client.get(PATH, params=params)
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        assert typed_queries[before:] == [
            "COMPARISON_JOBS",
            "PREDICTIONS",
            "PREDICTION_EVALUATIONS",
        ]
        body = response.json()
        assert body["scope"] == requested_scope[0] and body["coverage"] == COVERAGE
        assert datetime.fromisoformat(body["checked_at"]) == checked_at
        _no_private_fields(body)
        return response, body

    event.listen(client.app.state.engine, "before_cursor_execute", guard)
    try:
        response, body = request({"scope": "fixture", "status": "all", "limit": 20})
        assert body["next_cursor"] is None
        assert comparison.benchmark_account_id not in response.text
        for subject in subjects.values():
            for identifier in subject["private_ids"]:
                assert identifier not in response.text
        projected = {
            row["prediction"]["prediction_id"]: row for row in body["items"] if row["prediction"]
        }
        assert set(projected) == {subject["id"] for subject in subjects.values()}
        comparison_items = [row for row in body["items"] if row["kind"] == "account_comparison"]
        assert len(comparison_items) == 1
        compared = comparison_items[0]
        assert compared["object_id"] == comparison.strategy_account_id
        assert compared["source_status"] == "incomplete" and compared["state"] == "active"
        assert compared["comparison_job"]["account_id"] == comparison.strategy_account_id
        for subject in subjects.values():
            row = projected[subject["id"]]
            assert row["object_id"] == subject["release"]
            assert row["instrument_id"] == subject["instrument"]
            assert row["attempt"] is row["recovery"] is row["comparison_job"] is None
            assert row["confirmation"] is row["account_job"] is None
            assert row["prediction"]["prediction_kind"] == subject["kind"]
        pending = projected[subjects["pending_due"]["id"]]
        assert (pending["state"], pending["source_status"]) == ("waiting", "awaiting_evaluation")
        assert pending["prediction"]["evaluation"]["status"] == "pending"
        assert pending["prediction"]["issue"] is pending["prediction"]["revision_recovery"] is None
        assert datetime.fromisoformat(pending["occurred_at"]) == subjects["pending_due"]["due"]
        missing = projected[subjects["missing"]["id"]]
        assert (missing["state"], missing["severity"]) == ("waiting", "info")
        assert missing["prediction"]["issue"]["evaluation_id"] == subjects["missing"]["issue_id"]
        restored = projected[subjects["recovered"]["id"]]
        assert restored["state"] == "recovered" and restored["source_status"] == "evaluated"
        history = restored["prediction"]
        assert history["issue"]["evaluation_id"] == subjects["recovered"]["issue_id"]
        assert (
            history["revision_recovery"]["evaluation_id"] == subjects["recovered"]["recovered_id"]
        )
        assert history["revision_recovery"]["version"] == 2 > history["issue"]["version"]
        assert history["revision_recovery"]["recorded_at"] == history["issue"]["recorded_at"]

        _, first = request({"scope": "fixture", "status": "all", "limit": 1})
        paged, cursor = list(first["items"]), first["next_cursor"]
        while cursor is not None:
            assert len(paged) < 20
            _, following = request(
                {"scope": "fixture", "status": "all", "limit": 1, "cursor": cursor}
            )
            assert following["counts"] == first["counts"]
            assert following["attention"]["counts"] == first["attention"]["counts"]
            assert following["filtered_count"] == first["filtered_count"]
            paged.extend(following["items"])
            cursor = following["next_cursor"]
        assert paged == body["items"]
        assert len({row["id"] for row in paged}) == len(paged)
        _, active = request({"scope": "fixture", "status": "active", "limit": 20})
        assert active["counts"] == body["counts"]
        assert (
            active["filtered_count"]
            == body["attention"]["counts"]["active"] + body["attention"]["counts"]["waiting"]
        )
        assert all(row["state"] in {"active", "waiting"} for row in active["items"])
        for params in ({}, {"scope": "real", "status": "all"}):
            _, real = request(params)
            assert real["items"] == [] and not any(real["counts"].values())

        before = len(calls)
        for params, status, code in (
            (
                {"scope": "real", "status": "all", "limit": 1, "cursor": first["next_cursor"]},
                400,
                "ALERTS_CURSOR_INVALID",
            ),
            ({"scope": "fixture", "unknown": "PRIVATE_DIAGNOSTIC"}, 400, "ALERTS_QUERY_INVALID"),
            ({"scope": "PRIVATE_DIAGNOSTIC"}, 422, "ALERTS_QUERY_INVALID"),
        ):
            rejected = client.get(PATH, params=params)
            assert rejected.status_code == status
            assert rejected.headers["cache-control"] == "no-store"
            assert rejected.json()["detail"]["code"] == code
            assert "PRIVATE_DIAGNOSTIC" not in rejected.text
        for method in (client.post, client.put, client.patch, client.delete):
            assert method(PATH, params={"scope": "fixture"}).status_code == 405
        assert len(calls) == before
    finally:
        event.remove(client.app.state.engine, "before_cursor_execute", guard)


def _acceptance(monkeypatch, progress):
    source_settings = _source_settings()
    source = create_database_engine(source_settings)
    try:
        _actual_identity(source)
        original = fingerprint(source)
        try:
            with monkeypatch.context() as environment:
                environment.setenv("LAICAI_MARKET_COLLECTION_ENABLED", "0")
                environment.setenv("LAICAI_FUND_DISTRIBUTIONS_ENABLED", "0")
                with isolated_process_database(source_settings) as lease:
                    assert lease.name != source.url.database
                    engine = create_database_engine(lease.settings)
                    try:
                        progress["stage"] = "owned-database-identity"
                        _actual_identity(engine)
                        assert database_health(engine).status == "ready"
                        with Session(engine, expire_on_commit=False) as session, session.begin():
                            progress["stage"] = "seed-comparison"
                            # prepared_pair temporarily forbids strategy evaluation.
                            # That patch must end before normal prediction issuance.
                            with monkeypatch.context() as patch:
                                comparison = prepare_comparison(session, patch, mode="missing")
                                result = comparison_service.refresh(
                                    session, comparison.strategy_account_id, test_scope=True
                                )
                                assert result["status"] == "incomplete"
                            subjects = {}
                            for scenario in ("pending_due", "missing", "recovered"):
                                progress["stage"] = "seed-prediction-" + scenario
                                with monkeypatch.context() as patch:
                                    subjects[scenario] = _seed_prediction(session, patch, scenario)
                        # begin() has committed. A different connection now sees
                        # actual history, not a shared uncommitted test fixture.
                        progress["stage"] = "committed-history"
                        with engine.connect().execution_options(
                            isolation_level="REPEATABLE READ"
                        ) as connection:
                            with connection.begin():
                                connection.execute(text("SET TRANSACTION READ ONLY"))
                                with Session(connection, autoflush=False) as session:
                                    assert set(session.scalars(select(PredictionRecord.id))) == {
                                        subject["id"] for subject in subjects.values()
                                    }
                                    assert (
                                        len(
                                            list(
                                                session.scalars(
                                                    select(PredictionEvaluationRecord.id)
                                                )
                                            )
                                        )
                                        == 4
                                    )
                        baseline = fingerprint(engine)
                        checked_at = max(
                            comparison.clock.now,
                            *(subject["checked_at"] for subject in subjects.values()),
                        ) + timedelta(minutes=1)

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
                                (predictions, "issue_prediction"),
                                (predictions, "evaluate_record"),
                                (comparison_service, "refresh"),
                                (valuation_service, "refresh"),
                                (registry, "evaluate_snapshot"),
                            ):
                                patch.setattr(module, name, forbidden)
                            with TestClient(create_app(lease.settings)) as client:
                                _guarded_requests(client, comparison, subjects, checked_at)
                        progress["stage"] = "owned-history-preservation"
                        assert fingerprint(engine) == baseline
                    finally:
                        engine.dispose()
        finally:
            previous_stage = progress["stage"]
            progress["stage"] = "source-history-preservation"
            assert fingerprint(source) == original
            progress["stage"] = previous_stage
    finally:
        source.dispose()


def test_committed_nonempty_comparison_and_prediction_diagnostics_are_readonly(monkeypatch):
    # No automatic credential-bearing third-party exception traceback. The
    # operator receives only the controlled failing stage, never conninfo/rows.
    progress = {"stage": "source-isolation-guard"}
    failed_stage = None
    try:
        _acceptance(monkeypatch, progress)
    except Exception:
        failed_stage = progress["stage"]
    if failed_stage is not None:
        pytest.fail("EXTENDED_ALERTS_NONEMPTY_FAILED: " + failed_stage, pytrace=False)
