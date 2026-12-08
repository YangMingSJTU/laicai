"""Bounded pure/SQL read regressions; never connect to a configured database."""

from contextlib import contextmanager
from datetime import UTC, datetime, timedelta, timezone
from uuid import UUID

import pytest
from sqlalchemy import (
    JSON,
    Column,
    DateTime,
    Integer,
    MetaData,
    String,
    Table,
    create_engine,
    event,
)
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session

from laicai.platform import alerts

NOW = datetime(2026, 10, 12, 8, tzinfo=UTC)
RUN_ID = "10000000-0000-4000-8000-000000000001"


def run(**changes):
    return {
        "id": RUN_ID,
        "instrument_id": "XSHG:510300",
        "job_type": None,
        "status": "failed",
        "reason_code": "PROCESSING_FAILED",
        "attempt": 0,
        "created_at": NOW - timedelta(minutes=10),
        "updated_at": NOW - timedelta(minutes=1),
        **changes,
    }


def attempt(number=1, status="failed", **changes):
    return {
        "run_id": RUN_ID,
        "number": number,
        "status": status,
        "reason_code": "CALCULATION_FAILED" if status == "failed" else None,
        "queued_at": NOW - timedelta(minutes=9 - 3 * (number - 1)),
        "started_at": NOW - timedelta(minutes=8 - 3 * (number - 1)),
        "finished_at": NOW - timedelta(minutes=7 - 3 * (number - 1)),
        **changes,
    }


def project(row=None, attempts=(), *, kind="market_research", scope="real"):
    return alerts._project(row or run(), list(attempts), kind=kind, scope=scope, checked=NOW)


def recovered():
    return run(
        status="succeeded", reason_code=None, attempt=2, updated_at=attempt(2)["finished_at"]
    ), [attempt(), attempt(2, "succeeded")]


@pytest.mark.parametrize("status", ["queued", "running", "retry_wait", "succeeded", "cancelled"])
def test_normal_task_or_user_cancellation_is_not_a_failure(status):
    assert project(run(status=status, reason_code=None)) is None


def test_expired_running_lease_is_not_invented_as_a_persisted_failure():
    row = run(status="running", reason_code=None, attempt=1, lease_until=NOW - timedelta(days=1))
    assert project(row, [attempt(status="running", finished_at=None)]) is None


@pytest.mark.parametrize("status", ["failed", "blocked", "missed"])
def test_run_failure_without_an_attempt_has_a_real_event_but_no_fabricated_attempt(status):
    result = project(run(status=status))
    assert result["state"] == "active" and result["attempt"] is None
    assert result["occurred_at"] == NOW - timedelta(minutes=1)
    assert result["recovery"] is None and result["source_status"] == status


def test_future_scheduled_retry_without_a_reason_is_not_an_alarm():
    assert (
        project(
            run(status="retry_wait", reason_code=None, next_attempt_at=NOW + timedelta(hours=1))
        )
        is None
    )
    assert (
        project(run(status="retry_wait", reason_code="SOURCE_TEMPORARILY_UNAVAILABLE"))["severity"]
        == "warning"
    )


@pytest.mark.parametrize(
    "status", ["queued", "running", "retry_wait", "succeeded", "something-private"]
)
def test_previous_failed_attempt_remains_visible_while_current_state_changes(status):
    result = project(run(status=status, reason_code=None, attempt=1), [attempt()])
    assert result["state"] == "active" and result["attempt"] == 1
    assert result["occurred_at"] == attempt()["finished_at"]
    assert result["source_status"] == (status if status in alerts.SOURCE_STATUSES else "unknown")
    assert result["recovery"] is None


def test_same_task_later_success_is_the_only_recovery_evidence():
    row, attempts = recovered()
    result = project(row, attempts)
    assert result["state"] == "recovered"
    assert result["attempt"] == 1 and result["source_status"] == "succeeded"
    assert result["recovery"] == {
        "occurred_at": attempts[1]["finished_at"],
        "attempt": 2,
        "message": alerts._RECOVERY_MESSAGE,
    }
    assert result["occurred_at"] < result["recovery"]["occurred_at"] <= NOW


@pytest.mark.parametrize(
    "change",
    [
        {"status": "running"},
        {"status": "queued"},
        {"status": "retry_wait", "reason_code": None},
        {"status": "blocked", "reason_code": "SOURCE_NOT_VERIFIED"},
    ],
)
def test_successful_attempt_without_successful_run_never_recovers(change):
    row, attempts = recovered()
    row.update(change)
    assert project(row, attempts)["state"] == "active"


@pytest.mark.parametrize(
    "change",
    [
        {"finished_at": None},
        {"started_at": None},
        {"status": "running"},
        {"status": "cancelled"},
    ],
)
def test_missing_or_non_success_final_attempt_is_not_recovery(change):
    row, attempts = recovered()
    attempts[-1].update(change)
    result = project(row, attempts)
    assert result["state"] == "active" and result["recovery"] is None


def test_success_before_or_at_failure_and_overlapping_attempts_never_recover():
    row, attempts = recovered()
    attempts[0]["finished_at"] = attempts[1]["finished_at"]
    assert project(row, attempts)["state"] == "active"
    row, attempts = recovered()
    attempts[0]["finished_at"] = attempts[1]["queued_at"] + timedelta(seconds=1)
    assert project(row, attempts)["state"] == "active"


def test_final_run_update_without_matching_success_receipt_never_recovers():
    row, attempts = recovered()
    row["updated_at"] += timedelta(seconds=1)
    assert project(row, attempts)["state"] == "active"


def test_missing_intermediate_attempt_is_not_silently_treated_as_success():
    final = attempt(3, "succeeded")
    result = project(
        run(status="succeeded", attempt=3, reason_code=None, updated_at=final["finished_at"]),
        [attempt(), final],
    )
    assert result["state"] == "active"


def test_incomplete_prior_attempt_prevents_recovery_even_if_latest_attempt_succeeded():
    final = attempt(3, "succeeded")
    row = run(status="succeeded", attempt=3, reason_code=None, updated_at=final["finished_at"])
    attempts = [attempt(), attempt(2, "running", finished_at=None), final]
    assert project(row, attempts)["state"] == "active"


def test_old_success_never_hides_a_newer_failed_attempt():
    attempts = [attempt(1, "succeeded"), attempt(2)]
    row = run(status="succeeded", attempt=2, reason_code=None)
    result = project(row, attempts)
    assert result["attempt"] == 2 and result["state"] == "active"


def test_cancelled_failed_task_is_closed_not_recovered():
    result = project(
        run(status="cancelled", reason_code="USER_CANCELLED", attempt=2),
        [attempt(), attempt(2, "cancelled")],
    )
    assert result["state"] == "closed" and result["source_status"] == "cancelled"
    assert result["reason_code"] == "PROCESSING_FAILED" and result["recovery"] is None


def test_multiple_failures_make_one_alert_using_latest_persisted_failure():
    attempts = [attempt(), attempt(2, "expired", reason_code="LEASE_EXPIRED")]
    result = project(run(status="queued", attempt=2, reason_code=None), attempts)
    assert result["attempt"] == 2 and result["reason_code"] == "LEASE_EXPIRED"
    assert result["occurred_at"] == attempts[1]["finished_at"]


def test_terminal_run_reason_wins_tie_with_its_last_attempt():
    failure = attempt(reason_code="LEASE_EXPIRED")
    row = run(attempt=1, updated_at=failure["finished_at"], reason_code="ATTEMPTS_EXHAUSTED")
    result = project(row, [failure])
    assert result["attempt"] == 1 and result["reason_code"] == "ATTEMPTS_EXHAUSTED"


@pytest.mark.parametrize(
    "value",
    [None, "", "SECRET: password=bad", "javascript:alert(1)", "new-private-code", {"secret": "x"}],
)
def test_unknown_reasons_never_disclose_original_error_or_payload(value):
    result = project(
        run(
            reason_code=value,
            request={"secret": "raw"},
            environment={"secret": "raw"},
            token="private-token",
        )
    )
    assert result["reason_code"] == "TASK_FAILURE_UNKNOWN"
    assert "SECRET" not in str(result) and "private-token" not in str(result)
    assert not {"request", "environment", "token", "error"} & set(result)
    assert set(result) == {
        "id",
        "kind",
        "object_id",
        "instrument_id",
        "occurred_at",
        "severity",
        "state",
        "reason_code",
        "message",
        "suggested_action",
        "attempt",
        "source_status",
        "recovery",
    }


@pytest.mark.parametrize(
    "reason,canonical",
    [
        ("WORKER_LEASE_EXPIRED", "LEASE_EXPIRED"),
        ("DELIVERY_LEASE_EXPIRED", "LEASE_EXPIRED"),
        ("CALENDAR_NOT_APPROVED", "SOURCE_NOT_VERIFIED"),
        ("TRADING_DAY_GAP", "INPUT_NOT_READY"),
        ("STRATEGY_NOT_RUNNING", "INSTANCE_REVISION_CHANGED"),
        ("FROZEN_STRATEGY_UNAVAILABLE", "FROZEN_ENVIRONMENT_UNAVAILABLE"),
        ("REGISTERED_CONTEXT_MISMATCH", "INVALID_FROZEN_INPUT"),
        ("CALCULATION_FAILED", "PROCESSING_FAILED"),
        ("CONFIRMATION_TRANSIENT_FAILURE", "SOURCE_TEMPORARILY_UNAVAILABLE"),
    ],
)
def test_internal_known_reasons_are_normalized_to_closed_public_categories(reason, canonical):
    assert project(run(reason_code=reason))["reason_code"] == canonical


def test_public_vocabularies_and_severities_are_finite():
    assert len(alerts.REASON_CODES) == 13 and len(alerts.SOURCE_STATUSES) == 9
    warnings = {
        "LEASE_EXPIRED",
        "SOURCE_TEMPORARILY_UNAVAILABLE",
        "INPUT_NOT_READY",
        "RESEARCH_DISABLED",
        "INSTANCE_REVISION_CHANGED",
    }
    for code in alerts.REASON_CODES:
        result = project(run(reason_code=code))
        assert result["severity"] == ("warning" if code in warnings else "error")
        assert 1 <= len(result["message"]) <= 300
        assert 1 <= len(result["suggested_action"]) <= 500


@pytest.mark.parametrize(
    "changes",
    [
        {"id": "not-a-uuid"},
        {"id": RUN_ID.upper().replace("10000000", "ABCDEFAB")},
        {"created_at": NOW.replace(tzinfo=None)},
        {"updated_at": NOW + timedelta(seconds=1)},
        {"created_at": NOW},
        {"attempt": -1},
        {"attempt": True},
    ],
)
def test_invalid_source_identity_or_run_chronology_is_unavailable_not_all_clear(changes):
    with pytest.raises(alerts.AlertsInvalid, match="^ALERTS_SOURCE_INVALID$"):
        project(run(**changes))


@pytest.mark.parametrize(
    "changes",
    [
        {"queued_at": NOW - timedelta(days=1)},
        {"started_at": NOW - timedelta(days=1)},
        {"finished_at": None},
        {"finished_at": NOW.replace(tzinfo=None)},
        {"finished_at": NOW + timedelta(seconds=1)},
        {"number": True},
        {"number": 0},
        {"number": 2},
    ],
)
def test_invalid_terminal_attempt_is_unavailable_not_hidden(changes):
    with pytest.raises(alerts.AlertsInvalid):
        project(run(attempt=1), [attempt(**changes)])


def test_duplicate_attempt_numbers_are_unavailable_not_arbitrarily_picked():
    with pytest.raises(alerts.AlertsInvalid):
        project(run(attempt=1), [attempt(), attempt()])


@pytest.mark.parametrize(
    "instrument",
    [
        None,
        "TEST:fixture",
        "javascript:alert(1)",
        "XSHG:510300\n",
        "xshg:510300",
        "XSHG:" + "A" * 80,
    ],
)
def test_unsafe_backtest_identity_becomes_null_without_fallback_to_raw_request(instrument):
    row = run(instrument_id=instrument, request={"input": {"instrument_id": "XSHG:510300"}})
    assert project(row, kind="backtest")["instrument_id"] is None


def test_research_instrument_identity_must_match_strict_scope():
    with pytest.raises(alerts.AlertsInvalid):
        project(run(instrument_id="TEST:fixture"))
    with pytest.raises(alerts.AlertsInvalid):
        project(run(), scope="fixture")
    assert (
        project(run(instrument_id="TEST:fixture"), scope="fixture")["instrument_id"]
        == "TEST:fixture"
    )


def test_alert_id_is_stable_per_namespace_and_task_not_status_or_attempt():
    row, attempts = recovered()
    recovered_id = project(row, attempts)["id"]
    active_id = project(run(attempt=1), [attempt()])["id"]
    assert recovered_id == active_id and len(active_id) == 64
    assert all(character in "0123456789abcdef" for character in active_id)
    assert project(kind="backtest")["id"] != project()["id"]
    assert project(kind="registered_observation")["id"] != project()["id"]


class Rows:
    def __init__(self, values):
        self.values = values

    def mappings(self):
        return self.values


class RecordingSession:
    def __init__(self, rows):
        self.rows = iter(rows)
        self.queries = []
        self.protected = False

    @property
    @contextmanager
    def no_autoflush(self):
        self.protected = True
        try:
            yield
        finally:
            self.protected = False

    def execute(self, query):
        assert self.protected
        self.queries.append(query)
        return Rows(next(self.rows))


def test_complete_candidate_read_is_exactly_four_unlocked_selects_and_safe_columns():
    research = run(job_type="registered_strategy_observation/v1")
    backtest = run(id=str(UUID(int=2)))
    session = RecordingSession([[research], [], [backtest], []])
    result = alerts.load_alerts(session, scope="real", checked_at=NOW)
    assert {item["kind"] for item in result} == {"registered_observation", "backtest"}
    assert len(session.queries) == 4
    for query in session.queries:
        compiled = query.compile(dialect=postgresql.dialect())
        sql = str(compiled)
        assert query.is_select and "FOR UPDATE" not in sql.upper()
        assert "LIMIT" not in sql.upper()
        assert "real" in compiled.params.values()
        assert not {"token", "environment", "queue_job_id"} & set(query.selected_columns.keys())
    assert "backtest_datasets.data_mode" in str(session.queries[2])
    assert "backtest_datasets.instrument_id" in str(session.queries[2])
    assert "backtest_runs.request" not in str(session.queries[2])
    assert "backtest_datasets.data_mode" in str(session.queries[3])


@pytest.mark.parametrize(
    "job_type,kind",
    [
        (None, "market_research"),
        ("registered_strategy_observation/v1", "registered_observation"),
        ("registered_strategy_observation/v1/secret", "market_research"),
    ],
)
def test_registered_classification_uses_only_exact_controlled_job_type(job_type, kind):
    session = RecordingSession([[run(job_type=job_type)], [], [], []])
    assert alerts.load_alerts(session, scope="real", checked_at=NOW)[0]["kind"] == kind


def test_complete_read_has_no_hidden_source_cap_and_uses_deterministic_tie_sorting():
    rows = [run(id=str(UUID(int=number))) for number in range(1, 302)]
    session = RecordingSession([rows, [], [], []])
    result = alerts.load_alerts(session, scope="real", checked_at=NOW)
    assert len(result) == 301
    assert [item["id"] for item in result] == sorted((item["id"] for item in result), reverse=True)


@pytest.mark.parametrize(
    "scope,clock",
    [
        ("all", NOW),
        ("REAL", NOW),
        (True, NOW),
        ("real", NOW.replace(tzinfo=None)),
        ("real", NOW.astimezone(timezone(timedelta(hours=8)))),
        ("real", "2026-10-12"),
    ],
)
def test_bad_reader_contract_is_rejected_before_any_sql(scope, clock):
    session = RecordingSession([])
    with pytest.raises(alerts.AlertsInvalid):
        alerts.load_alerts(session, scope=scope, checked_at=clock)
    assert not session.queries


def sql_database():
    """Minimal in-memory SQL tables: no business/queue DB and no frozen sources."""
    metadata = MetaData()

    def run_columns():
        return (
            Column("id", String, primary_key=True),
            Column("status", String),
            Column("reason_code", String),
            Column("attempt", Integer),
            Column("created_at", DateTime(timezone=True)),
            Column("updated_at", DateTime(timezone=True)),
        )

    research = Table(
        "research_runs",
        metadata,
        *run_columns(),
        Column("instrument_id", String),
        Column("data_mode", String),
        Column("request", JSON),
    )
    backtest = Table("backtest_runs", metadata, *run_columns(), Column("dataset_id", String))
    datasets = Table(
        "backtest_datasets",
        metadata,
        Column("id", String, primary_key=True),
        Column("instrument_id", String),
        Column("data_mode", String),
    )
    attempts = []
    for name in ("research_attempts", "backtest_attempts"):
        attempts.append(
            Table(
                name,
                metadata,
                Column("run_id", String, primary_key=True),
                Column("number", Integer, primary_key=True),
                Column("status", String),
                Column("reason_code", String),
                *(
                    Column(field, DateTime(timezone=True))
                    for field in ("queued_at", "started_at", "finished_at")
                ),
            )
        )
    engine = create_engine("sqlite+pysqlite:///:memory:")
    metadata.create_all(engine)
    return engine, research, backtest, datasets, attempts


def test_actual_sql_joins_scope_from_dataset_and_reader_never_writes(monkeypatch):
    # SQLite drops datetime timezones; normalize only its result boundary, while
    # exercising the production SELECTs and their real JOIN/filter expressions.
    engine, research, backtest, datasets, attempt_tables = sql_database()
    real = run()
    fixture = run(id=str(UUID(int=2)), instrument_id="TEST:fixture")
    with engine.begin() as connection:
        for value, mode in ((real, "real"), (fixture, "fixture")):
            stored = {key: value[key] for key in research.c.keys() if key in value}
            stored.update(
                data_mode=mode, request={"job_type": "registered_strategy_observation/v1"}
            )
            connection.execute(research.insert(), stored)
        connection.execute(
            datasets.insert(),
            [
                {"id": "real-dataset", "instrument_id": "XSHG:510300", "data_mode": "real"},
                {"id": "fixture-dataset", "instrument_id": "TEST:backtest", "data_mode": "fixture"},
            ],
        )
        connection.execute(
            backtest.insert(),
            [
                {
                    **{key: real[key] for key in backtest.c.keys() if key in real},
                    "id": str(UUID(int=3)),
                    "dataset_id": "real-dataset",
                },
                {
                    **{key: real[key] for key in backtest.c.keys() if key in real},
                    "id": str(UUID(int=4)),
                    "dataset_id": "fixture-dataset",
                },
            ],
        )
        for table in attempt_tables:
            identifier = RUN_ID if table.name == "research_attempts" else str(UUID(int=3))
            connection.execute(table.insert(), {**attempt(), "run_id": identifier})
        # Make run heads agree with their real, persisted attempt numbers.
        connection.execute(research.update().where(research.c.id == RUN_ID).values(attempt=1))
        connection.execute(
            backtest.update().where(backtest.c.id == str(UUID(int=3))).values(attempt=1)
        )
    original = alerts._moment
    monkeypatch.setattr(
        alerts,
        "_moment",
        lambda value, checked: original(
            value.replace(tzinfo=UTC)
            if isinstance(value, datetime) and value.tzinfo is None
            else value,
            checked,
        ),
    )
    statements = []
    event.listen(
        engine,
        "before_cursor_execute",
        lambda _conn, _cursor, statement, *_args: statements.append(statement),
    )
    try:
        with Session(engine) as session:
            before = [
                list(session.execute(table.select()))
                for table in (research, backtest, datasets, *attempt_tables)
            ]
            statements.clear()
            real_items = alerts.load_alerts(session, scope="real", checked_at=NOW)
            fixture_items = alerts.load_alerts(session, scope="fixture", checked_at=NOW)
            assert len(statements) == 8 and all(
                statement.lstrip().upper().startswith("SELECT") for statement in statements
            )
            assert {item["object_id"] for item in real_items} == {RUN_ID, str(UUID(int=3))}
            assert {item["object_id"] for item in fixture_items} == {
                str(UUID(int=2)),
                str(UUID(int=4)),
            }
            assert all(item["instrument_id"].startswith("TEST:") for item in fixture_items)
            after = [
                list(session.execute(table.select()))
                for table in (research, backtest, datasets, *attempt_tables)
            ]
            assert before == after
            assert not session.new and not session.dirty and not session.deleted
    finally:
        engine.dispose()
