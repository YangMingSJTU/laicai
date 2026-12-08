"""Opt-in current-chain GET acceptance: no seed, migration, server or Worker.

The operator privately supplies LAICAI_DATABASE_URL plus exactly the two flags
below. Existing synthetic task history may contain no failures; nonempty alert
projection is covered separately and is never manufactured in this database.
"""

import hashlib
import os
from datetime import UTC, datetime

import accept_current_account_chain as chain
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, text

from laicai import main
from laicai.execution import replay
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.health import database_health

FLAGS = ("LAICAI_ALERTS_READONLY_ACCEPTANCE", "LAICAI_E2E_DATABASE_ISOLATED")
PATH = "/api/v1/system/alerts"
DATABASE = "laicai_test_current_chain_accepted20261011"
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(flag) != "1" for flag in FLAGS),
        reason="Explicit alerts read-only acceptance and isolated database flags required",
    ),
]


def checked_engine(settings):
    if any(os.environ.get(flag) != "1" for flag in FLAGS):
        raise RuntimeError("ALERTS_READONLY_EXPLICIT_ISOLATION_REQUIRED")
    engine = create_database_engine(settings)
    try:
        if (
            engine.url.drivername != "postgresql+psycopg"
            or (engine.url.host, engine.url.port, engine.url.database, engine.url.username)
            != ("127.0.0.1", 15432, DATABASE, "laicai")
            or engine.url.query
        ):
            raise RuntimeError("ALERTS_READONLY_EXACT_DATABASE_REQUIRED")
        with engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
            with connection.begin():
                connection.execute(text("SET TRANSACTION READ ONLY"))
                identity = tuple(
                    connection.execute(
                        text(
                            "SELECT current_database(),current_user,"
                            "host(inet_server_addr()),inet_server_port()"
                        )
                    ).one()
                )
                if identity != (DATABASE, "laicai", "127.0.0.1", 15432):
                    raise RuntimeError("ALERTS_READONLY_CONNECTED_IDENTITY_MISMATCH")
        if database_health(engine).status != "ready":
            raise RuntimeError("ALERTS_READONLY_MIGRATED_DATABASE_REQUIRED")
        return engine
    except Exception:
        engine.dispose()
        raise RuntimeError("ALERTS_READONLY_DATABASE_CHECK_FAILED") from None


@pytest.fixture
def retained_api(monkeypatch):
    engine = None
    try:
        settings = Settings(
            static_dir=None, market_collection_enabled=False, fund_distributions_enabled=False
        )
        engine = checked_engine(settings)
        chain.provider_free()
        artifacts = {path: path.read_bytes() for path in (chain.MANIFEST, chain.BASELINE)}
        manifest = chain.validate_manifest(chain.read_json(chain.MANIFEST))
        baseline = chain.read_json(chain.BASELINE)
        before = chain.fingerprint(engine)
        if before != baseline or replay.digest(before) != manifest["fingerprint"]:
            raise RuntimeError("ALERTS_READONLY_RETAINED_BASELINE_CHANGED")
    except Exception:
        if engine is not None:
            engine.dispose()
        pytest.fail("ALERTS_READONLY_PREFLIGHT_FAILED", pytrace=False)

    calls = []
    snapshot_checks = []
    phase = {"alerts": True}

    def guard(connection, _cursor, statement, *_args):
        normalized = " ".join(statement.strip().split()).upper()
        verb = normalized.split()[0] if normalized else ""
        if ";" in normalized.rstrip(";") or (
            verb not in {"SELECT", "SHOW"} and normalized.rstrip(";") != "SET TRANSACTION READ ONLY"
        ):
            raise RuntimeError("ALERTS_READONLY_SQL_MUTATION_REFUSED")
        calls.append(normalized)
        if phase["alerts"] and any(
            f" FROM {table}" in normalized
            for table in (
                "RESEARCH_RUNS",
                "RESEARCH_ATTEMPTS",
                "BACKTEST_RUNS",
                "BACKTEST_ATTEMPTS",
                "CONFIRMATION_RUNS",
                "CONFIRMATION_ATTEMPTS",
                "ACTION_JOBS",
                "VALUATION_JOBS",
                "COMPARISON_JOBS",
                "PREDICTIONS",
                "PREDICTION_EVALUATIONS",
                "DECISION_WINDOWS",
            )
        ):
            if "FOR UPDATE" in normalized or "FOR SHARE" in normalized:
                raise RuntimeError("ALERTS_READONLY_TASK_LOCK_REFUSED")
            snapshot_checks.append(
                (
                    connection.get_isolation_level(),
                    connection.exec_driver_sql("SHOW transaction_read_only").scalar_one(),
                )
            )

    monkeypatch.setattr(main, "create_database_engine", lambda _: engine)
    event.listen(engine, "before_cursor_execute", guard)
    try:
        with TestClient(main.create_app(settings)) as client:
            try:
                yield client, manifest["items"][0], calls, snapshot_checks, phase
            finally:
                event.remove(engine, "before_cursor_execute", guard)
                try:
                    unchanged = chain.fingerprint(engine) == before and all(
                        path.read_bytes() == content for path, content in artifacts.items()
                    )
                except Exception:
                    pytest.fail("ALERTS_READONLY_FINAL_FINGERPRINT_FAILED", pytrace=False)
                if not unchanged:
                    pytest.fail("ALERTS_READONLY_CHANGED_RETAINED_DATA_OR_ARTIFACT", pytrace=False)
    finally:
        if event.contains(engine, "before_cursor_execute", guard):
            event.remove(engine, "before_cursor_execute", guard)
        engine.dispose()


def test_actual_api_alerts_and_fixed_financial_exports_preserve_retained_database(retained_api):
    client, item, calls, snapshot_checks, phase = retained_api
    for params in (
        {},
        {"scope": "real", "status": "all", "limit": 20},
        {"scope": "fixture", "status": "active", "limit": 1},
        {"scope": "fixture", "status": "all", "limit": 20},
    ):
        response = client.get(PATH, params=params)
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        body = response.json()
        scope, status = params.get("scope", "real"), params.get("status", "active")
        assert body["scope"] == scope
        assert datetime.fromisoformat(body["checked_at"]).astimezone(UTC) <= datetime.now(UTC)
        assert body["coverage"] == [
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
        assert set(body["counts"]) == {"active", "recovered", "closed", "waiting"}
        assert len(body["items"]) <= params.get("limit", 20)
        assert body["filtered_count"] == (
            sum(body["counts"].values())
            if status == "all"
            else body["attention"]["counts"]["active"] + body["attention"]["counts"]["waiting"]
        )
        assert [item["id"] for item in body["items"]] == [
            item["alert_id"] for item in body["attention"]["items"]
        ]
        for alert in body["items"]:
            assert status == "all" or alert["state"] in ("active", "waiting")
            assert alert["instrument_id"] is None or alert["instrument_id"].startswith("TEST:") == (
                scope == "fixture"
            )
    assert len(snapshot_checks) >= 48
    assert set(snapshot_checks) == {("REPEATABLE READ", "on")}

    before_invalid = len(calls)
    for query, status, code in (
        ("scope=real&scope=real", 400, "ALERTS_QUERY_INVALID"),
        ("limit=1&limit=1", 400, "ALERTS_QUERY_INVALID"),
        ("now=DO_NOT_ECHO_THIS_TOKEN", 400, "ALERTS_QUERY_INVALID"),
        ("scope=DO_NOT_ECHO_THIS_TOKEN", 422, "ALERTS_QUERY_INVALID"),
        ("status=recovered", 422, "ALERTS_QUERY_INVALID"),
        ("limit=0", 422, "ALERTS_QUERY_INVALID"),
        ("limit=21", 422, "ALERTS_QUERY_INVALID"),
        ("cursor=", 400, "ALERTS_CURSOR_INVALID"),
        ("cursor=e30", 400, "ALERTS_CURSOR_INVALID"),
        ("cursor=e30=", 400, "ALERTS_CURSOR_INVALID"),
        ("cursor=" + "a" * 2049, 422, "ALERTS_QUERY_INVALID"),
    ):
        response = client.get(PATH + "?" + query)
        assert response.status_code == status
        assert response.json()["detail"]["code"] == code
        assert response.headers["cache-control"] == "no-store"
        assert "DO_NOT_ECHO_THIS_TOKEN" not in response.text
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        assert client.request(method, PATH, json={"acknowledged": True}).status_code == 405
    assert len(calls) == before_invalid

    # Original financial exports retain their original locking semantics. The
    # fixed-path SQL filter still rejects writes; only alert task reads require RR RO.
    phase["alerts"] = False
    account = item["strategy_account_id"]
    report = item["current_report_id"]
    for kind in ("json", "csv"):
        for group, path, params in (
            (
                "strategy",
                f"/api/v1/simulations/accounts/{account}/export",
                {"scope": "fixture", "expected_revision": item["revision"], "format": kind},
            ),
            (
                "comparison",
                f"/api/v1/simulations/accounts/{account}/comparison-reports/{report}/export",
                {"scope": "fixture", "format": kind},
            ),
        ):
            response = client.get(path, params=params)
            assert response.status_code == 200
            assert response.headers["cache-control"] == "no-store"
            assert (
                hashlib.sha256(response.content).hexdigest() == item["export_hashes"][group][kind]
            )
