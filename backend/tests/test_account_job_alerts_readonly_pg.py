"""Opt-in minimal-column current diagnostics on retained TEST history, without writes.

Never seed a diagnostic, trigger a financial refresh, or infer recovery from the
retained normal jobs. The existing fixture protects all 45 tables and artifacts.
"""

import os
from datetime import datetime, timedelta

import pytest
from sqlalchemy import event
from test_alerts_readonly_pg import retained_api  # noqa: F401 - shared exact-target fixture
from test_alerts_readonly_pg import (
    test_actual_api_alerts_and_fixed_financial_exports_preserve_retained_database as verify_exports,
)

PATH = "/api/v1/system/alerts"
FLAGS = (
    "LAICAI_ACCOUNT_JOB_ALERTS_READONLY_ACCEPTANCE",
    "LAICAI_ALERTS_READONLY_ACCEPTANCE",
    "LAICAI_E2E_DATABASE_ISOLATED",
)
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(flag) != "1" for flag in FLAGS),
        reason="Explicit account-job/alerts read-only and isolated flags required",
    ),
]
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


def expected_columns(table):
    return [
        f"{table}.ACCOUNT_ID AS JOB_ACCOUNT_ID",
        f"{table}.LAST_SEEN_REVISION",
        f"{table}.LAST_CHECKED_AT",
        f"{table}.NEXT_CHECK_AT",
        f"{table}.STATUS",
        f"{table}.REASON_CODE",
        "SIMULATION_ACCOUNTS.ID AS ACCOUNT_ID",
        "SIMULATION_ACCOUNTS.ROLE AS ACCOUNT_ROLE",
        "SIMULATION_ACCOUNTS.DATA_MODE",
        "SIMULATION_ACCOUNTS.INSTRUMENT_ID",
        "SIMULATION_ACCOUNTS.CURRENCY",
        "SIMULATION_ACCOUNTS.REVISION AS CURRENT_REVISION",
        "SIMULATION_ACCOUNTS.CREATED_AT AS ACCOUNT_CREATED_AT",
        "SIMULATION_BENCHMARK_PAIRS.ID AS PAIR_ID",
        "SIMULATION_BENCHMARK_PAIRS.STRATEGY_ACCOUNT_ID AS PAIR_STRATEGY_ACCOUNT_ID",
        "SIMULATION_BENCHMARK_PAIRS.BENCHMARK_ACCOUNT_ID AS PAIR_BENCHMARK_ACCOUNT_ID",
        "ACCOUNT_JOB_VISIBLE_OWNER.ID AS OWNER_ID",
        "ACCOUNT_JOB_VISIBLE_OWNER.ROLE AS OWNER_ROLE",
        "ACCOUNT_JOB_VISIBLE_OWNER.DATA_MODE AS OWNER_DATA_MODE",
        "ACCOUNT_JOB_VISIBLE_OWNER.INSTRUMENT_ID AS OWNER_INSTRUMENT_ID",
        "ACCOUNT_JOB_VISIBLE_OWNER.CURRENCY AS OWNER_CURRENCY",
    ]


def test_current_account_checks_and_fixed_exports_preserve_retained_financial_history(request):
    if any(os.environ.get(flag) != "1" for flag in FLAGS):
        pytest.skip("Explicit account-job/alerts read-only and isolated flags required")
    retained = request.getfixturevalue("retained_api")
    client, item, calls, _, _ = retained
    engine = client.app.state.engine
    snapshots = []
    requested_scope = {"value": None}

    def guard(connection, _cursor, statement, parameters, *_args):
        normalized = " ".join(statement.upper().split())
        table = next(
            (name for name in ("ACTION_JOBS", "VALUATION_JOBS") if f" FROM {name}" in normalized),
            None,
        )
        if table is None:
            return
        assert normalized.startswith("SELECT ")
        assert "FOR UPDATE" not in normalized and "FOR SHARE" not in normalized
        assert "JOIN SIMULATION_ACCOUNTS ON" in normalized
        assert "LEFT OUTER JOIN SIMULATION_BENCHMARK_PAIRS" in normalized
        assert "LEFT OUTER JOIN SIMULATION_ACCOUNTS AS ACCOUNT_JOB_VISIBLE_OWNER" in normalized
        assert "SIMULATION_ACCOUNTS.DATA_MODE =" in normalized
        assert parameters["data_mode_1"] == requested_scope["value"]
        selected = normalized.split(" FROM ", 1)[0].removeprefix("SELECT ").split(", ")
        assert selected == expected_columns(table)
        assert not any(
            value in normalized
            for value in (
                ".BINDING",
                ".PROJECTION",
                ".PAYLOAD",
                ".EVENTS",
                ".CASH",
                ".FROZEN",
                ".LAST_REPORT_ID",
                ".LAST_INPUT_HASH",
                ".LEASE",
                ".TOKEN",
                ".ARCHIVED",
                ".DESIRED_STATE",
                "SIMULATION_FACTS",
                "ACCOUNT_VALUATIONS",
                "SIMULATION_ACTION_EVIDENCE",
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
                assert body["scope"] == scope and body["coverage"] == COVERAGE
                assert set(body["counts"]) == {"active", "waiting", "recovered", "closed"}
                assert body["filtered_count"] == (
                    sum(body["counts"].values())
                    if status == "all"
                    else body["attention"]["counts"]["active"]
                    + body["attention"]["counts"]["waiting"]
                )
                assert [row[0] for row in snapshots[before:]] == ["ACTION_JOBS", "VALUATION_JOBS"]
                assert len(snapshots) == before + 2
                assert item["benchmark_account_id"] not in response.text
                for row in body["items"]:
                    if row["kind"] not in {"corporate_action", "account_valuation"}:
                        assert row["account_job"] is None
                        continue
                    subject = row["account_job"]
                    assert row["state"] in ("active", "waiting")
                    assert (
                        row["attempt"] is None
                        and row["recovery"] is None
                        and row["confirmation"] is None
                    )
                    assert subject["account_id"] == row["object_id"] == item["strategy_account_id"]
                    assert (
                        subject["account_role"] in ("strategy", "benchmark")
                        and subject["currency"] == "CNY"
                    )
                    expected_revision = (
                        item["benchmark"]["revision"]
                        if subject["account_role"] == "benchmark"
                        else item["revision"]
                    )
                    assert (
                        0
                        <= subject["last_seen_revision"]
                        <= subject["current_revision"]
                        == expected_revision
                    )
                    occurred, planned = (
                        datetime.fromisoformat(row["occurred_at"]),
                        datetime.fromisoformat(subject["next_check_at"]),
                    )
                    assert planned > occurred and planned.utcoffset() == timedelta(0)
                    assert row["instrument_id"].startswith("TEST:") == (scope == "fixture")
                    assert row["source_status"] in (
                        {"blocked", "incomplete"}
                        if row["kind"] == "account_valuation"
                        else {"blocked"}
                    )
                    assert (row["severity"], row["reason_code"]) == (
                        ("info", "ACCOUNT_JOB_WAITING_INPUT")
                        if row["state"] == "waiting"
                        else ("error", "ACCOUNT_JOB_BLOCKED")
                    )
        assert len(snapshots) == 8
        assert {(isolation, readonly) for _, isolation, readonly in snapshots} == {
            ("REPEATABLE READ", "on")
        }
        before_invalid = len(calls)
        for query, status in (
            ("scope=fixture&scope=real", 400),
            ("scope=DO_NOT_ECHO_THIS_TOKEN", 422),
            ("refresh=DO_NOT_ECHO_THIS_TOKEN", 400),
        ):
            response = client.get(PATH + "?" + query)
            assert response.status_code == status
            assert response.headers["cache-control"] == "no-store"
            assert "DO_NOT_ECHO_THIS_TOKEN" not in response.text
        assert len(calls) == before_invalid
    finally:
        event.remove(engine, "before_cursor_execute", guard)
    # No minimum nonempty count: overwriting normal jobs cannot create genuine
    # historical incidents. The shared fixture checks original manifests, every
    # table's fingerprint and all four fixed financial export hashes.
    verify_exports(retained)
