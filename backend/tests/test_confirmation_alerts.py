"""Pure confirmation notices and fake SQL; never use a configured database."""

import json
from contextlib import contextmanager
from copy import deepcopy
from datetime import UTC, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from sqlalchemy.dialects import postgresql

from laicai.market.models import Instrument
from laicai.platform import alerts
from laicai.platform import confirmation_alerts as notices

NOW = datetime(2026, 10, 16, 8, tzinfo=UTC)
RUN = "10000000-0000-4000-8000-000000000001"
OWNER = "20000000-0000-4000-8000-000000000001"
HIDDEN = "30000000-0000-4000-8000-000000000001"
PRIVATE = "postgresql://private-user:private-password@private-host/private-db"


def context(*, scope="fixture", benchmark=False):
    instrument = "TEST:notice_abc" if scope == "fixture" else "XSHG:510300"
    return {
        "account_id": HIDDEN if benchmark else OWNER,
        "account_role": "benchmark" if benchmark else "strategy",
        "data_mode": scope,
        "instrument_id": instrument,
        "currency": "CNY",
        "pair_id": "a" * 64 if benchmark else None,
        "pair_strategy_account_id": OWNER if benchmark else None,
        "pair_benchmark_account_id": HIDDEN if benchmark else None,
        "owner_id": OWNER if benchmark else None,
        "owner_role": "strategy" if benchmark else None,
        "owner_data_mode": scope if benchmark else None,
        "owner_instrument_id": instrument if benchmark else None,
        "owner_currency": "CNY" if benchmark else None,
        "submit_fact_id": "b" * 64,
        "submit_id": "b" * 64,
        "submit_account_id": HIDDEN if benchmark else OWNER,
        "submit_operation": "submit",
    }


def run(**changes):
    return {
        **context(),
        "id": RUN,
        "order_id": "c" * 64,
        "due_at": NOW - timedelta(minutes=50),
        "status": "failed",
        "attempt": 1,
        "reason_code": "PROCESSING_FAILED",
        "next_attempt_at": None,
        "created_at": NOW - timedelta(minutes=60),
        "updated_at": NOW - timedelta(minutes=45),
        **changes,
    }


def attempt(number=1, status="failed", **changes):
    return {
        **context(),
        "run_id": RUN,
        "number": number,
        "status": status,
        "reason_code": "PROCESSING_FAILED" if status == "failed" else None,
        "queued_at": NOW - timedelta(minutes=49 - 9 * (number - 1)),
        "started_at": NOW - timedelta(minutes=48 - 9 * (number - 1)),
        "finished_at": NOW - timedelta(minutes=47 - 9 * (number - 1)),
        **changes,
    }


def project(row=None, history=None, scope="fixture"):
    return notices._project(
        row or run(), [attempt()] if history is None else history, scope=scope, checked_at=NOW
    )


def waiting():
    receipt = attempt(status="waiting_evidence", reason_code="OPEN_EVIDENCE_MISSING")
    row = run(
        status="waiting_evidence",
        reason_code="OPEN_EVIDENCE_MISSING",
        updated_at=receipt["finished_at"],
        next_attempt_at=NOW + timedelta(minutes=10),
    )
    return row, [receipt]


def recovered(*, include_wait=False):
    history = [attempt()]
    if include_wait:
        history.append(attempt(2, "waiting_evidence", reason_code="OPEN_EVIDENCE_MISSING"))
    final = attempt(len(history) + 1, "succeeded")
    history.append(final)
    return run(
        status="succeeded", reason_code=None, attempt=len(history), updated_at=final["finished_at"]
    ), history


def test_current_evidence_wait_is_info_not_a_failure_or_recovery():
    row, history = waiting()
    result = project(row, history)
    assert result["kind"] == "order_confirmation"
    assert result["state"] == "waiting" and result["severity"] == "info"
    assert result["reason_code"] == "CONFIRMATION_WAITING_EVIDENCE"
    assert result["source_status"] == "waiting_evidence" and result["recovery"] is None
    assert result["attempt"] == 1 and result["occurred_at"] == row["updated_at"]
    assert result["confirmation"] == {
        "account_id": OWNER,
        "account_role": "strategy",
        "order_id": "c" * 64,
        "due_at": row["due_at"],
        "next_attempt_at": row["next_attempt_at"],
    }


@pytest.mark.parametrize("status", ["waiting", "queued", "running", "retry_wait", "succeeded"])
def test_no_execution_failure_history_means_no_fault_notice(status):
    row = run(status=status, reason_code="PRIVATE_REASON", attempt=0)
    assert project(row, []) is None


def test_completed_task_with_only_normal_wait_history_has_no_fault_or_fake_recovery():
    first = attempt(status="waiting_evidence", reason_code="OPEN_EVIDENCE_MISSING")
    final = attempt(2, "succeeded")
    row = run(status="succeeded", reason_code=None, attempt=2, updated_at=final["finished_at"])
    assert project(row, [first, final]) is None


def test_failed_run_without_any_attempt_is_a_real_run_level_failure_not_invented_receipt():
    result = project(run(attempt=0), [])
    assert result["state"] == "active" and result["attempt"] is None
    assert result["occurred_at"] == run()["updated_at"]
    assert result["confirmation"]["next_attempt_at"] is None


def test_retry_wait_uses_actual_failed_history_and_keeps_future_schedule():
    first = attempt()
    result = project(
        run(
            status="retry_wait",
            updated_at=first["finished_at"],
            next_attempt_at=NOW + timedelta(days=1),
        ),
        [first],
    )
    assert result["state"] == "active" and result["attempt"] == 1
    assert result["occurred_at"] == first["finished_at"]
    assert result["confirmation"]["next_attempt_at"] > NOW


@pytest.mark.parametrize("current", ["queued", "running", "waiting_evidence"])
def test_prior_failure_stays_active_during_new_attempt_or_evidence_wait(current):
    receipt = attempt(2, current)
    if current in {"queued", "running"}:
        receipt["finished_at"] = None
        if current == "queued":
            receipt["started_at"] = None
    updated = receipt["finished_at"] or receipt["started_at"] or receipt["queued_at"]
    result = project(
        run(
            status=current,
            attempt=2,
            updated_at=updated,
            next_attempt_at=NOW + timedelta(minutes=10) if current == "waiting_evidence" else None,
        ),
        [attempt(), receipt],
    )
    assert result["state"] == "active" and result["severity"] == "error"
    assert result["occurred_at"] == attempt()["finished_at"] and result["recovery"] is None


def test_expired_receipt_is_a_persisted_warning_but_expired_lease_is_not_invented():
    row = run(status="queued", attempt=2, updated_at=attempt(2)["queued_at"])
    current = attempt(2, "queued", started_at=None, finished_at=None)
    result = project(row, [attempt(status="expired", reason_code="LEASE_EXPIRED"), current])
    assert result["severity"] == "warning" and result["reason_code"] == "LEASE_EXPIRED"
    clean = run(status="running", reason_code=None, lease_until=NOW - timedelta(days=1))
    assert project(clean, [attempt(status="running", finished_at=None)]) is None


@pytest.mark.parametrize("include_wait", [False, True])
def test_complete_ordered_attempt_chain_proves_task_recovery_only(include_wait):
    row, history = recovered(include_wait=include_wait)
    result = project(row, history)
    assert result["state"] == "recovered" and result["attempt"] == 1
    assert result["recovery"]["occurred_at"] == row["updated_at"]
    assert result["recovery"]["attempt"] == len(history)
    assert "不代表订单全部成交或资金已释放" in result["recovery"]["message"]
    assert result["confirmation"]["next_attempt_at"] is None


@pytest.mark.parametrize("latest", ["succeeded", "failed"])
def test_terminal_success_cannot_be_followed_by_another_attempt(latest):
    row, history = recovered(include_wait=True)
    history[1].update(status="succeeded", reason_code=None)
    history[-1].update(status=latest)
    row["status"] = latest
    with pytest.raises(alerts.AlertsInvalid):
        project(row, history)


@pytest.mark.parametrize(
    "change",
    [
        lambda row, history: history[-1].update(started_at=None),
        lambda row, history: history[-1].update(finished_at=None),
        lambda row, history: row.update(updated_at=row["updated_at"] + timedelta(microseconds=1)),
        lambda row, history: history[0].update(
            finished_at=history[-1]["queued_at"] + timedelta(microseconds=1)
        ),
        lambda row, history: history[-1].update(status="running"),
    ],
)
def test_ambiguous_or_overlapping_success_never_marks_recovered(change):
    row, history = recovered()
    change(row, history)
    result = project(row, history)
    assert result["state"] == "active" and result["recovery"] is None


def test_missing_nonterminal_or_unstarted_intermediate_wait_never_proves_recovery():
    row, history = recovered(include_wait=True)
    assert project(row, [history[0], history[-1]])["state"] == "active"
    for changes in ({"status": "running", "finished_at": None}, {"started_at": None}):
        modified = deepcopy(history)
        modified[1].update(changes)
        assert project(row, modified)["state"] == "active"


def test_very_small_time_ordering_is_not_rounded_to_milliseconds():
    row, history = recovered()
    history[0]["finished_at"] = NOW - timedelta(microseconds=3)
    history[1].update(
        queued_at=NOW - timedelta(microseconds=2),
        started_at=NOW - timedelta(microseconds=1),
        finished_at=NOW,
    )
    row["updated_at"] = NOW
    assert project(row, history)["state"] == "recovered"
    history[0]["finished_at"] = NOW
    assert project(row, history)["state"] == "active"


def test_benchmark_fault_maps_to_visible_owner_without_exposing_hidden_account_id():
    row = run(**context(benchmark=True))
    history = [attempt(**context(benchmark=True))]
    result = project(row, history)
    assert result["confirmation"]["account_id"] == OWNER
    assert result["confirmation"]["account_role"] == "benchmark"
    encoded = json.dumps(result, default=str)
    assert HIDDEN not in encoded
    assert "pair_id" not in encoded and "submit_fact_id" not in encoded


@pytest.mark.parametrize(
    "changes",
    [
        {"pair_id": None},
        {"pair_id": "private"},
        {"pair_strategy_account_id": HIDDEN},
        {"pair_benchmark_account_id": OWNER},
        {"owner_id": None},
        {"owner_id": HIDDEN},
        {"owner_role": "benchmark"},
        {"owner_data_mode": "real"},
        {"owner_instrument_id": "TEST:another"},
        {"owner_currency": "USD"},
    ],
)
def test_missing_or_invalid_benchmark_ownership_is_unavailable_not_silently_empty(changes):
    row = run(**context(benchmark=True))
    row.update(changes)
    with pytest.raises(alerts.AlertsInvalid):
        project(row, [])


def test_broken_pair_with_no_candidate_notice_does_not_invent_an_incident():
    row = run(**{**context(benchmark=True), "status": "succeeded", "pair_id": None})
    assert project(row, [attempt(status="waiting_evidence")]) is None


@pytest.mark.parametrize(
    "changes",
    [
        {"submit_id": None},
        {"submit_id": "d" * 64},
        {"submit_account_id": HIDDEN},
        {"submit_operation": "confirm"},
        {"order_id": "C" * 64},
        {"order_id": PRIVATE},
        {"id": "not-canonical"},
        {"account_id": "private"},
        {"data_mode": "real"},
        {"instrument_id": "XSHG:510300"},
        {"instrument_id": None},
        {"account_role": "unrecognized"},
    ],
)
def test_canonical_identity_scope_submit_ownership_and_operation_are_required(changes):
    with pytest.raises(alerts.AlertsInvalid):
        project(run(**changes), [])


@pytest.mark.parametrize(
    "changes",
    [
        {"due_at": NOW + timedelta(seconds=1)},
        {"due_at": NOW.replace(tzinfo=None)},
        {"updated_at": NOW + timedelta(seconds=1)},
        {"created_at": NOW},
        {"attempt": True},
        {"attempt": -1},
        {"status": "cancelled"},
        {"next_attempt_at": NOW + timedelta(seconds=1)},
    ],
)
def test_malformed_failed_run_is_not_displayed_as_a_valid_confirmation(changes):
    with pytest.raises(alerts.AlertsInvalid):
        project(run(**changes))


@pytest.mark.parametrize(
    "changes",
    [
        {"next_attempt_at": None},
        {"next_attempt_at": NOW.replace(tzinfo=None)},
        {"next_attempt_at": NOW - timedelta(days=1)},
        {"due_at": NOW + timedelta(seconds=1)},
        {"attempt": 2},
    ],
)
def test_current_wait_requires_actual_due_highest_receipt_and_valid_retry_time(changes):
    row, history = waiting()
    row.update(changes)
    with pytest.raises(alerts.AlertsInvalid):
        project(row, history)


@pytest.mark.parametrize(
    "changes",
    [
        {"status": "queued"},
        {"started_at": None},
        {"finished_at": None},
        {"finished_at": NOW - timedelta(minutes=48)},
    ],
)
def test_waiting_without_matching_current_finished_attempt_is_not_guessed(changes):
    row, history = waiting()
    history[-1].update(changes)
    with pytest.raises(alerts.AlertsInvalid):
        project(row, history)


@pytest.mark.parametrize(
    "changes",
    [
        {"run_id": OWNER},
        {"number": 0},
        {"number": True},
        {"number": 2},
        {"status": "cancelled"},
        {"finished_at": None},
        {"queued_at": NOW - timedelta(minutes=51)},
        {"started_at": NOW.replace(tzinfo=None)},
        {"finished_at": NOW + timedelta(seconds=1)},
        {"instrument_id": "TEST:wrong"},
        {"submit_operation": "confirm"},
    ],
)
def test_invalid_fault_receipts_or_cross_joined_context_fail_closed(changes):
    with pytest.raises(alerts.AlertsInvalid):
        project(history=[attempt(**changes)])


def test_duplicate_attempt_number_is_not_counted_twice():
    with pytest.raises(alerts.AlertsInvalid):
        project(history=[attempt(), attempt()])


def test_unknown_errors_private_values_order_projection_and_archive_never_escape_or_guess_closed():
    row = run(
        reason_code=PRIVATE,
        binding={"password": PRIVATE},
        projection={"status": "cancelled"},
        archived=True,
        desired_state="stopped",
        token=PRIVATE,
        lease_until=NOW,
    )
    result = project(row, [attempt(reason_code=PRIVATE, token=PRIVATE)])
    assert result["reason_code"] == "TASK_FAILURE_UNKNOWN" and result["state"] == "active"
    encoded = json.dumps(result, default=str)
    assert PRIVATE not in encoded
    assert all(
        field not in result
        for field in ("binding", "projection", "token", "lease_until", "archived")
    )


def test_nonzero_offsets_are_normalized_and_future_scheduled_checks_are_allowed():
    row, history = waiting()
    zone = timezone(timedelta(hours=8))
    for key in ("created_at", "updated_at", "due_at", "next_attempt_at"):
        row[key] = row[key].astimezone(zone)
    for key in ("queued_at", "started_at", "finished_at"):
        history[0][key] = history[0][key].astimezone(zone)
    result = project(row, history)
    assert result["occurred_at"].tzinfo is UTC
    assert result["confirmation"]["due_at"].tzinfo is UTC
    assert result["confirmation"]["next_attempt_at"].tzinfo is UTC


class Rows(list):
    def mappings(self):
        return self


class FakeSession:
    def __init__(self, runs=None, history=None, *, database="laicai_test_confirmation_alerts"):
        self.runs = [run()] if runs is None else runs
        self.history = [attempt()] if history is None else history
        self.database = database
        self.connected = database
        self.statements, self.scalar_calls = [], []
        self.inside = False
        self.flush = Mock(side_effect=AssertionError("No flush"))
        self.commit = Mock(side_effect=AssertionError("No commit"))

    @property
    @contextmanager
    def no_autoflush(self):
        self.inside = True
        try:
            yield
        finally:
            self.inside = False

    def get_bind(self):
        return SimpleNamespace(engine=SimpleNamespace(url=SimpleNamespace(database=self.database)))

    def scalar(self, statement):
        assert self.inside
        self.scalar_calls.append(str(statement))
        return self.connected

    def execute(self, statement):
        assert self.inside
        self.statements.append(statement)
        if statement.column_descriptions[0]["entity"] is Instrument:
            return Rows(
                {
                    "id": identifier,
                    "venue": identifier.split(":", 1)[0],
                    "currency": "CNY",
                    "verification_status": "fixture"
                    if identifier.startswith("TEST:")
                    else "verified",
                }
                for identifier in statement.compile().params["id_1"]
            )
        return Rows(deepcopy(self.runs if len(self.statements) == 1 else self.history))


@pytest.mark.parametrize("status", ["retry_wait", "failed"])
@pytest.mark.parametrize("benchmark", [False, True])
def test_normal_confirmation_reader_canonicalizes_persisted_transient_failure(status, benchmark):
    raw_reason = "CONFIRMATION_TRANSIENT_FAILURE"
    failed = attempt(reason_code=raw_reason, **context(benchmark=benchmark))
    row = run(
        status=status,
        reason_code=raw_reason,
        updated_at=failed["finished_at"],
        next_attempt_at=failed["finished_at"] + timedelta(seconds=60)
        if status == "retry_wait"
        else None,
        **context(benchmark=benchmark),
    )
    originals = deepcopy((row, failed))
    session = FakeSession(runs=[row], history=[failed])

    (result,) = notices.load_confirmation_alerts(session, scope="fixture", checked_at=NOW)

    assert result["reason_code"] == "SOURCE_TEMPORARILY_UNAVAILABLE"
    assert result["severity"] == "warning"
    assert result["message"] == "订单确认任务需要的来源暂时不可用。"
    assert result["suggested_action"] == (
        "核对原订单、确认任务及批准证据；本提醒不判定订单是否成交或资金是否释放。"
    )
    assert result["state"] == "active" and result["recovery"] is None
    assert result["occurred_at"] == failed["finished_at"] and result["attempt"] == 1
    assert result["source_status"] == status
    assert result["confirmation"]["account_id"] == OWNER
    assert result["confirmation"]["account_role"] == ("benchmark" if benchmark else "strategy")
    assert result["confirmation"]["next_attempt_at"] == row["next_attempt_at"]
    encoded = json.dumps(result, default=str)
    assert raw_reason not in encoded and HIDDEN not in encoded
    assert (row, failed) == originals
    assert len(session.statements) == 3
    session.flush.assert_not_called()
    session.commit.assert_not_called()


@pytest.mark.parametrize("benchmark", [False, True])
def test_normal_confirmation_reader_retains_canonical_warning_after_verified_task_recovery(
    benchmark,
):
    row, history = recovered()
    row.update(context(benchmark=benchmark))
    for item in history:
        item.update(context(benchmark=benchmark))
    history[0]["reason_code"] = "CONFIRMATION_TRANSIENT_FAILURE"
    session = FakeSession(runs=[row], history=history)

    (result,) = notices.load_confirmation_alerts(session, scope="fixture", checked_at=NOW)

    assert result["reason_code"] == "SOURCE_TEMPORARILY_UNAVAILABLE"
    assert result["severity"] == "warning" and result["state"] == "recovered"
    assert result["occurred_at"] == history[0]["finished_at"] and result["attempt"] == 1
    assert result["recovery"] == {
        "occurred_at": history[1]["finished_at"],
        "attempt": 2,
        "message": "该确认任务在故障后已有后续成功尝试；这不代表订单全部成交或资金已释放。",
    }
    assert result["message"] == "订单确认任务需要的来源暂时不可用。"
    assert "不判定订单是否成交或资金是否释放" in result["suggested_action"]
    assert result["confirmation"]["next_attempt_at"] is None
    assert HIDDEN not in json.dumps(result, default=str)
    session.flush.assert_not_called()
    session.commit.assert_not_called()


@pytest.mark.parametrize(
    "reason",
    [
        "confirmation_transient_failure",
        "CONFIRMATION_TRANSIENT_FAILURE_PRIVATE",
        "CONFIRMATION_TRANSIENT_FAILURE ",
        " " + "CONFIRMATION_TRANSIENT_FAILURE",
    ],
)
def test_transient_alias_does_not_admit_nearby_unknown_stored_text(reason):
    session = FakeSession(runs=[run(reason_code=reason)], history=[attempt(reason_code=reason)])
    (result,) = notices.load_confirmation_alerts(session, scope="fixture", checked_at=NOW)
    assert result["reason_code"] == "TASK_FAILURE_UNKNOWN" and result["severity"] == "error"
    assert reason not in json.dumps(result, default=str)


def test_two_read_selects_join_actual_scope_pair_owner_and_fact_without_sensitive_columns():
    session = FakeSession()
    result = notices.load_confirmation_alerts(session, scope="fixture", checked_at=NOW)
    assert len(result) == 1
    assert session.scalar_calls == ["SELECT current_database()"]
    assert len(session.statements) == 3
    for statement in session.statements[:2]:
        compiled = statement.compile(dialect=postgresql.dialect())
        query = str(compiled)
        assert query.startswith("SELECT ")
        assert "JOIN simulation_accounts ON" in query
        assert "LEFT OUTER JOIN simulation_benchmark_pairs" in query
        assert "LEFT OUTER JOIN simulation_accounts AS confirmation_visible_owner" in query
        assert "LEFT OUTER JOIN simulation_facts" in query
        assert "simulation_accounts.data_mode =" in query
        assert "fixture" in compiled.params.values()
        assert "FOR UPDATE" not in query and "FOR SHARE" not in query
        assert all(
            private not in query
            for private in (
                ".binding",
                ".projection",
                ".payload",
                ".events",
                ".token",
                ".lease_until",
                ".policy",
                ".archived",
            )
        )
    session.flush.assert_not_called()
    session.commit.assert_not_called()


def test_real_scope_does_not_use_fixture_gate_or_any_real_account_mutation():
    session = FakeSession(
        runs=[run(**context(scope="real"))],
        history=[attempt(**context(scope="real"))],
        database="daily",
    )
    result = notices.load_confirmation_alerts(session, scope="real", checked_at=NOW)
    assert result[0]["instrument_id"] == "XSHG:510300"
    assert session.scalar_calls == ["SELECT current_database()"]
    assert all(
        "real" in statement.compile().params.values() for statement in session.statements[:2]
    )


@pytest.mark.parametrize("database", ["laicai_preview", "laicai_testimony", "contest", "testbed"])
def test_fixture_requires_existing_independent_test_segment_before_any_business_read(database):
    session = FakeSession(database=database)
    with pytest.raises(notices.ConfirmationScopeRejected) as raised:
        notices.load_confirmation_alerts(session, scope="fixture", checked_at=NOW)
    assert raised.value.code == "ALERTS_FIXTURE_ISOLATION_REQUIRED"
    assert session.scalar_calls == ["SELECT current_database()"] and session.statements == []


def test_mismatched_actual_fixture_database_is_refused_without_using_environment(monkeypatch):
    monkeypatch.setenv("LAICAI_E2E_DATABASE_ISOLATED", "1")
    session = FakeSession()
    session.connected = "laicai_preview"
    with pytest.raises(notices.ConfirmationScopeRejected):
        notices.load_confirmation_alerts(session, scope="fixture", checked_at=NOW)
    assert session.statements == []


@pytest.mark.parametrize(
    "scope,clock",
    [
        ("REAL", NOW),
        ("fixture", NOW.replace(tzinfo=None)),
        ("real", NOW.astimezone(timezone(timedelta(hours=8)))),
    ],
)
def test_bad_scope_or_non_utc_checked_clock_is_rejected_before_reads(scope, clock):
    session = FakeSession()
    with pytest.raises(alerts.AlertsInvalid):
        notices.load_confirmation_alerts(session, scope=scope, checked_at=clock)
    assert not session.statements and not session.scalar_calls


def test_duplicate_candidate_pair_or_run_cannot_inflate_counts_or_choose_an_owner():
    session = FakeSession(runs=[run(), run()])
    with pytest.raises(alerts.AlertsInvalid):
        notices.load_confirmation_alerts(session, scope="fixture", checked_at=NOW)


def test_unmatched_attempt_from_an_inconsistent_query_is_not_silently_discarded():
    session = FakeSession(runs=[], history=[attempt()])
    with pytest.raises(alerts.AlertsInvalid):
        notices.load_confirmation_alerts(session, scope="fixture", checked_at=NOW)


def test_missing_pair_or_fact_candidates_are_preserved_by_left_joins_and_rejected():
    for changes in ({**context(benchmark=True), "pair_id": None}, {"submit_id": None}):
        session = FakeSession(runs=[run(**changes)], history=[])
        with pytest.raises(alerts.AlertsInvalid):
            notices.load_confirmation_alerts(session, scope="fixture", checked_at=NOW)


def test_mixed_scope_returned_by_a_broken_query_is_unavailable_not_cross_published():
    session = FakeSession(runs=[run(**context(scope="real"))], history=[])
    with pytest.raises(alerts.AlertsInvalid):
        notices.load_confirmation_alerts(session, scope="fixture", checked_at=NOW)


def test_stopped_paused_archived_tasks_still_project_and_public_order_is_stable():
    one = run(archived=True, desired_state="stopped")
    two = run(
        id="10000000-0000-4000-8000-000000000002",
        updated_at=NOW - timedelta(minutes=44),
        desired_state="paused",
    )
    session = FakeSession(runs=[one, two], history=[])
    result = notices.load_confirmation_alerts(session, scope="fixture", checked_at=NOW)
    assert [item["object_id"] for item in result] == [two["id"], one["id"]]
    same = FakeSession(runs=[one, {**two, "updated_at": one["updated_at"]}], history=[])
    result = notices.load_confirmation_alerts(same, scope="fixture", checked_at=NOW)
    assert [item["id"] for item in result] == sorted((item["id"] for item in result), reverse=True)
