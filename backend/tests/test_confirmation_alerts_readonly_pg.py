"""Opt-in confirmation query proof on retained history; never manufacture faults.

This does not run a Worker, seed, migrate, or alter the accepted success chain.
Nonempty failure/wait/recovery behavior is tested separately with explicit fakes.
"""

import os

import pytest
from sqlalchemy import event
from test_alerts_readonly_pg import (
    retained_api,  # noqa: F401 - imported pytest fixture
)
from test_alerts_readonly_pg import (
    test_actual_api_alerts_and_fixed_financial_exports_preserve_retained_database as verify_exports,
)

PATH = "/api/v1/system/alerts"
FLAGS = (
    "LAICAI_CONFIRMATION_ALERTS_READONLY_ACCEPTANCE",
    "LAICAI_ALERTS_READONLY_ACCEPTANCE",
    "LAICAI_E2E_DATABASE_ISOLATED",
)
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(flag) != "1" for flag in FLAGS),
        reason="Explicit confirmation/alerts read-only and isolated flags required",
    ),
]


def test_confirmation_reads_and_four_original_exports_preserve_retained_history(request):
    # Recheck before acquiring the fixture, even if an environment was changed
    # after collection. An alerts-only opt-in does not authorize this new proof.
    if any(os.environ.get(flag) != "1" for flag in FLAGS):
        pytest.skip("Explicit confirmation/alerts read-only and isolated flags required")
    retained = request.getfixturevalue("retained_api")
    client, item, calls, _, _ = retained
    engine = client.app.state.engine
    snapshots = []
    requested_scope = {"value": None}

    def guard(connection, _cursor, statement, parameters, *_args):
        normalized = " ".join(statement.upper().split())
        table = next(
            (
                name
                for name in ("CONFIRMATION_RUNS", "CONFIRMATION_ATTEMPTS")
                if f" FROM {name}" in normalized
            ),
            None,
        )
        if table is not None:
            assert "FOR UPDATE" not in normalized and "FOR SHARE" not in normalized
            assert "JOIN SIMULATION_ACCOUNTS ON" in normalized
            assert "LEFT OUTER JOIN SIMULATION_BENCHMARK_PAIRS" in normalized
            assert "LEFT OUTER JOIN SIMULATION_ACCOUNTS AS CONFIRMATION_VISIBLE_OWNER" in normalized
            assert "LEFT OUTER JOIN SIMULATION_FACTS" in normalized
            assert "SIMULATION_ACCOUNTS.DATA_MODE =" in normalized
            assert parameters.get("data_mode_1") == requested_scope["value"]
            assert all(
                value not in normalized
                for value in (
                    ".TOKEN",
                    ".LEASE_UNTIL",
                    ".BINDING",
                    ".PROJECTION",
                    ".PAYLOAD",
                    ".EVENTS",
                )
            )
            snapshots.append(
                (
                    table,
                    connection.get_isolation_level(),
                    connection.exec_driver_sql("SHOW transaction_read_only").scalar_one(),
                )
            )

    event.listen(engine, "before_cursor_execute", guard)
    try:
        for scope in ("real", "fixture"):
            for status in ("active", "all"):
                requested_scope["value"] = scope
                before = len(snapshots)
                response = client.get(PATH, params={"scope": scope, "status": status, "limit": 20})
                assert response.status_code == 200
                assert response.headers["cache-control"] == "no-store"
                body = response.json()
                assert body["scope"] == scope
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
                assert set(body["counts"]) == {"active", "waiting", "recovered", "closed"}
                assert body["filtered_count"] == (
                    sum(body["counts"].values())
                    if status == "all"
                    else body["attention"]["counts"]["active"]
                    + body["attention"]["counts"]["waiting"]
                )
                assert len(snapshots) == before + 2
                assert [row[0] for row in snapshots[before:]] == [
                    "CONFIRMATION_RUNS",
                    "CONFIRMATION_ATTEMPTS",
                ]
                assert item["benchmark_account_id"] not in response.text
                # The retained chain was financially confirmed through finite
                # service calls. That is not evidence of a task fault/recovery,
                # nor permission to rewrite mutable confirmation job state.
                assert all(row["kind"] != "order_confirmation" for row in body["items"])
                assert all(row["confirmation"] is None for row in body["items"])
                for row in body["items"]:
                    assert row["instrument_id"] is None or row["instrument_id"].startswith(
                        "TEST:"
                    ) == (scope == "fixture")
        assert len(snapshots) == 8
        assert {(isolation, readonly) for _, isolation, readonly in snapshots} == {
            ("REPEATABLE READ", "on")
        }
        before_invalid = len(calls)
        for query, status in (
            ("scope=fixture&scope=real", 400),
            ("scope=DO_NOT_ECHO_THIS_TOKEN", 422),
            ("account_id=DO_NOT_ECHO_THIS_TOKEN", 400),
        ):
            response = client.get(PATH + "?" + query)
            assert response.status_code == status
            assert response.headers["cache-control"] == "no-store"
            assert "DO_NOT_ECHO_THIS_TOKEN" not in response.text
        assert len(calls) == before_invalid
    finally:
        event.remove(engine, "before_cursor_execute", guard)
    # The reused fixture owns complete pre/post database and manifest checks;
    # this existing proof additionally checks all four original export hashes.
    # Financial export locking semantics are intentionally unchanged, not RO.
    verify_exports(retained)
