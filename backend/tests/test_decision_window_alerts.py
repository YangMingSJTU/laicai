"""Original-window semantics and minimal fake SQL; never a database or Worker."""

import json
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta, timezone
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from sqlalchemy.dialects import postgresql

from laicai.execution import replay
from laicai.market.models import Instrument
from laicai.platform import alerts
from laicai.platform import decision_window_alerts as notices

NOW = datetime(2026, 10, 16, 8, tzinfo=UTC)
ACCOUNT = "20000000-0000-4000-8000-000000000001"
RELEASE = "30000000-0000-4000-8000-000000000001"
EPOCH = "a" * 64
PRIVATE = "postgresql://private-user:private-password@private-host/private-db"
WAIT_PAIRS = {
    ("waiting_input", "REGISTERED_FORMAL_OBSERVATION_REQUIRED"),
    ("blocked", "ACTIVE_ORDER_REQUIRES_CONFIRMATION"),
    ("blocked", "RESUME_EVIDENCE_MISSING"),
    ("blocked", "RESUME_EVIDENCE_EXPIRED"),
    ("blocked", "RESUME_HISTORY_INSUFFICIENT"),
    ("blocked", "RESUME_EXECUTION_COVERAGE_INCOMPLETE"),
}


def window(*, scope="fixture", **changes):
    value = {
        "account_id": ACCOUNT,
        "actual_account_id": ACCOUNT,
        "account_role": "strategy",
        "data_mode": scope,
        "currency": "CNY",
        "instrument_id": "TEST:window_abc" if scope == "fixture" else "XSHG:510300",
        "release_id": RELEASE,
        "account_release_id": RELEASE,
        "stored_release_id": RELEASE,
        "release_published_at": NOW - timedelta(days=4),
        "account_created_at": NOW - timedelta(days=3),
        "resume_fact_id": EPOCH,
        "resume_id": EPOCH,
        "resume_account_id": ACCOUNT,
        "resume_operation": "resume",
        "resume_processed_at": NOW - timedelta(days=2),
        "created_at": NOW - timedelta(days=2) + timedelta(seconds=1),
        "decision_close": NOW - timedelta(hours=1),
        "window_start": NOW - timedelta(minutes=30),
        "window_end": NOW + timedelta(minutes=30),
        "opens_at": NOW + timedelta(days=1),
        "execution_closes_at": NOW + timedelta(days=1, hours=6),
        "status": "waiting_input",
        "last_checked_at": NOW - timedelta(minutes=10),
        "next_check_at": NOW + timedelta(minutes=5),
        "reason_code": "REGISTERED_FORMAL_OBSERVATION_REQUIRED",
        "successor_reason_code": None,
        "order_id": None,
    }
    value["id"] = replay.digest(
        {"account_id": ACCOUNT, "epoch": EPOCH, "decision_close": value["decision_close"]}
    )
    return {**value, **changes}


def rehash(value):
    value["id"] = replay.digest(
        {
            "account_id": value["account_id"],
            "epoch": value["resume_fact_id"],
            "decision_close": value["decision_close"],
        }
    )
    return value


def project(value=None, *, scope="fixture", checked_at=NOW):
    return notices._project(
        window() if value is None else value, scope=scope, checked_at=checked_at
    )


def terminal(status="submitted", *, successor=True, **changes):
    value = window(
        status=status,
        next_check_at=None,
        successor_reason_code="NEXT_COVERAGE_MISSING" if successor else None,
        order_id="b" * 64 if status == "submitted" else None,
        reason_code=None
        if status == "submitted"
        else "TARGET_ALREADY_MET"
        if status == "no_trade"
        else "REGISTERED_VALIDITY_EXPIRED",
    )
    return {**value, **changes}


@pytest.mark.parametrize("scope", ["real", "fixture"])
def test_public_original_window_is_twelve_fields_not_money_attempt_or_recovery(scope):
    value = window(scope=scope)
    item = project(value, scope=scope)
    assert item["kind"] == "decision_window" and item["object_id"] == ACCOUNT
    assert item["id"] == sha256(f"alerts/v1:decision_window:{value['id']}".encode()).hexdigest()
    assert item["occurred_at"] == value["last_checked_at"]
    assert all(
        item[key] is None
        for key in (
            "attempt",
            "recovery",
            "confirmation",
            "account_job",
            "comparison_job",
            "prediction",
        )
    )
    assert set(item["decision_window"]) == {
        "account_id",
        "window_id",
        "resume_fact_id",
        "release_id",
        "decision_close",
        "window_start",
        "window_end",
        "opens_at",
        "execution_closes_at",
        "last_checked_at",
        "next_check_at",
        "successor_missing",
    }
    assert item["decision_window"]["window_id"] == value["id"]
    assert item["decision_window"]["successor_missing"] is False
    assert "不证明下单" in item["suggested_action"] and "历史恢复" in item["suggested_action"]


@pytest.mark.parametrize("status,code", sorted(WAIT_PAIRS))
def test_only_six_exact_state_and_reason_pairs_are_normal_input_wait(status, code):
    item = project(window(status=status, reason_code=code))
    assert item["state"] == "waiting" and item["severity"] == "info"
    assert item["reason_code"] == "DECISION_WAITING_INPUT"
    assert code not in json.dumps(item, default=str)
    assert notices.WAIT_PAIRS == WAIT_PAIRS


@pytest.mark.parametrize("code", sorted({code for _, code in WAIT_PAIRS}))
def test_same_code_in_the_other_mutable_state_is_not_softened_into_waiting(code):
    status = "blocked" if code == "REGISTERED_FORMAL_OBSERVATION_REQUIRED" else "waiting_input"
    item = project(window(status=status, reason_code=code))
    assert item["state"] == "active" and item["severity"] == "error"
    assert item["reason_code"] == "DECISION_CHECK_BLOCKED"


@pytest.mark.parametrize(
    "code,cause",
    [
        ("REGISTERED_FORMAL_OBSERVATION_REQUIRED", "正式有效性校验"),
        ("RESUME_READINESS_BLOCKED", "执行就绪检查未通过"),
        ("RESUME_ACCOUNT_UNSETTLED", "账户尚有未结事项"),
        ("RESUME_CORPORATE_ACTION_UNACCOUNTED", "公司行动未完成必要核算"),
        ("RESUME_PROVIDER_UNAVAILABLE", "来源读取失败"),
        ("RESUME_PROVIDER_STORAGE_UNAVAILABLE", "存储暂不可用"),
        ("RESUME_PROVIDER_INPUT_INVALID", "执行证据输入未通过校验"),
        ("RESUME_PROVIDER_IDENTITY_MISMATCH", "执行证据身份不一致"),
        ("RESUME_RULES_CHANGED", "冻结规则不一致"),
        ("REGISTERED_SNAPSHOT_NOT_FOUND", "封存依据缺失"),
        ("REGISTERED_RELEASE_MISMATCH", "发布绑定不一致"),
        ("REGISTERED_PUBLICATION_OR_TIME_MISMATCH", "原发布证明与时序未通过校验"),
        ("DECISION_CONSUMPTION_WINDOW_MISMATCH", "消费与原窗口绑定不一致"),
        ("ACTION_PRICE_UNIT_MISMATCH", "参考价格份额口径不一致"),
        ("ACTION_PRICE_TIME_MISMATCH", "参考价格时点与公司行动不一致"),
    ],
)
def test_known_checks_have_controlled_causes_not_generic_execution_failure(code, cause):
    item = project(window(status="blocked", reason_code=code))
    assert item["state"] == "active" and cause in item["message"]
    assert "执行失败" not in item["message"] and code not in json.dumps(item, default=str)


@pytest.mark.parametrize(
    "reason", [None, PRIVATE, "REGISTERED_FORMAL_OBSERVATION_REQUIRED_SUFFIX", []]
)
def test_unknown_private_and_bad_reason_values_never_escape_or_become_input_wait(reason):
    item = project(window(reason_code=reason))
    assert item["message"] == "最近检查：原决策窗口检查受阻。"
    assert item["state"] == "active" and PRIVATE not in json.dumps(item, default=str)


def test_next_check_becoming_due_before_deadline_does_not_invent_overdue():
    item = project(window(next_check_at=NOW - timedelta(seconds=1)))
    assert item["reason_code"] == "DECISION_WAITING_INPUT"


@pytest.mark.parametrize("status", ["waiting", "waiting_input", "blocked"])
def test_exact_deadline_derives_unupdated_notice_without_rewriting_stored_status(status):
    value = window(status=status, window_end=NOW)
    if status == "waiting":
        value.update(last_checked_at=None, reason_code=None, next_check_at=value["window_start"])
    else:
        value["next_check_at"] = NOW
    item = project(value)
    assert item["state"] == "active" and item["severity"] == "warning"
    assert item["reason_code"] == "DECISION_WINDOW_OVERDUE" and item["occurred_at"] == NOW
    assert item["source_status"] == value["status"] == status
    assert "不是已记录的错过" in item["message"]
    assert item["attempt"] is item["recovery"] is None
    before = project(value, checked_at=NOW - timedelta(microseconds=1))
    assert (
        before is None
        if status == "waiting"
        else before["reason_code"] != "DECISION_WINDOW_OVERDUE"
    )


def test_original_future_waiting_opportunity_is_legal_and_quiet():
    value = rehash(
        window(
            status="waiting",
            reason_code=None,
            last_checked_at=None,
            decision_close=NOW + timedelta(hours=1),
            window_start=NOW + timedelta(hours=2),
            window_end=NOW + timedelta(hours=3),
            next_check_at=NOW + timedelta(hours=2),
        )
    )
    assert project(value) is None


@pytest.mark.parametrize("code", ["WINDOW_EXPIRED", "DECISION_WINDOW_EXPIRED"])
def test_persisted_window_expiry_requires_check_at_or_after_its_deadline(code):
    value = terminal(
        "missed",
        successor=False,
        reason_code=code,
        window_end=NOW - timedelta(minutes=5),
        last_checked_at=NOW,
    )
    item = project(value)
    assert item["source_status"] == "missed" and item["reason_code"] == "DECISION_WINDOW_MISSED"
    assert item["severity"] == "error" and "历史错过" in item["message"]
    value["last_checked_at"] = value["window_end"] - timedelta(microseconds=1)
    with pytest.raises(alerts.AlertsInvalid):
        project(value)


def test_registered_validity_can_expire_before_window_end_without_being_no_trade():
    value = terminal("missed", successor=True)
    assert value["last_checked_at"] < value["window_end"]
    item = project(value)
    assert item["reason_code"] == "DECISION_WINDOW_MISSED" and item["state"] == "active"
    assert item["decision_window"]["successor_missing"] is True
    assert "一个历史错过提醒" in item["suggested_action"]
    assert "不可重试" not in item["message"]
    assert "当前可重试" in item["suggested_action"]


@pytest.mark.parametrize(
    "status,reason",
    [
        ("submitted", None),
        ("no_trade", "TARGET_ALREADY_MET"),
        ("no_trade", "CASH_RESERVE_LIMIT"),
        ("no_trade", "BELOW_LOT_SIZE"),
    ],
)
def test_successor_gap_refers_only_to_original_advance_not_current_global_schedule(status, reason):
    value = terminal(status, reason_code=reason)
    item = project(value)
    assert item["reason_code"] == "DECISION_NEXT_COVERAGE_MISSING" and item["severity"] == "warning"
    assert item["occurred_at"] == value["last_checked_at"]
    assert (
        "原窗口该次推进" in item["message"]
        and "不是后继覆盖缺口的独立发现时间" in item["suggested_action"]
    )
    assert "当前没有" not in item["message"] and "尚未登记" not in item["message"]


@pytest.mark.parametrize("status", ["submitted", "no_trade", "superseded"])
def test_ordinary_completed_or_superseded_window_does_not_generate_recovery_or_closed(status):
    value = terminal(status, successor=False)
    assert project(value) is None


@pytest.mark.parametrize(
    "status", ["coverage_missing", "unknown", "expired", "cancelled", "consumed", None]
)
def test_unproduced_or_nonexistent_status_is_fail_closed_not_legacy_fallback(status):
    with pytest.raises(alerts.AlertsInvalid):
        project(window(status=status))


@pytest.mark.parametrize(
    "changes",
    [
        {"id": "f" * 64},
        {"id": PRIVATE},
        {"actual_account_id": None},
        {"account_role": "benchmark"},
        {"account_role": "unknown"},
        {"data_mode": "real"},
        {"instrument_id": "XSHG:510300"},
        {"account_id": "private"},
        {"release_id": "private"},
        {"stored_release_id": None},
        {"account_release_id": ACCOUNT},
        {"resume_fact_id": "F" * 64},
        {"resume_id": None},
        {"resume_account_id": RELEASE},
        {"resume_operation": "state"},
        {"release_published_at": NOW},
        {"account_created_at": NOW},
        {"resume_processed_at": NOW},
        {"created_at": NOW},
        {"window_start": NOW - timedelta(hours=2)},
        {"window_end": NOW - timedelta(hours=2)},
        {"opens_at": NOW},
        {"execution_closes_at": NOW},
    ],
)
def test_missing_or_forged_original_binding_identity_role_scope_and_chronology_fail_closed(changes):
    with pytest.raises(alerts.AlertsInvalid):
        project(window(**changes))


@pytest.mark.parametrize(
    "changes",
    [
        {"last_checked_at": None},
        {"last_checked_at": NOW + timedelta(microseconds=1)},
        {"next_check_at": None},
        {"next_check_at": NOW + timedelta(hours=2)},
        {"next_check_at": NOW - timedelta(minutes=10)},
        {"order_id": "b" * 64},
        {"successor_reason_code": "UNKNOWN"},
        {"successor_reason_code": "NEXT_COVERAGE_MISSING"},
        {"window_end": NOW, "last_checked_at": NOW, "next_check_at": NOW},
    ],
)
def test_incoherent_active_check_and_successor_plan_are_unavailable(changes):
    with pytest.raises(alerts.AlertsInvalid):
        project(window(**changes))


@pytest.mark.parametrize("change", ["last", "reason", "next"])
def test_waiting_initial_state_requires_exact_unchecked_start_plan(change):
    value = window(status="waiting", last_checked_at=None, reason_code=None, window_end=NOW)
    value["next_check_at"] = value["window_start"]
    value[{"last": "last_checked_at", "reason": "reason_code", "next": "next_check_at"}[change]] = {
        "last": NOW - timedelta(minutes=1),
        "reason": PRIVATE,
        "next": NOW,
    }[change]
    with pytest.raises(alerts.AlertsInvalid):
        project(value)


@pytest.mark.parametrize(
    "status,changes",
    [
        ("submitted", {"order_id": None}),
        ("submitted", {"reason_code": "ANY"}),
        ("submitted", {"last_checked_at": NOW, "window_end": NOW}),
        ("no_trade", {"order_id": "b" * 64}),
        ("no_trade", {"reason_code": "UNKNOWN"}),
        ("no_trade", {"last_checked_at": NOW, "window_end": NOW}),
        ("missed", {"order_id": "b" * 64}),
        ("missed", {"last_checked_at": NOW - timedelta(minutes=31)}),
        ("missed", {"next_check_at": NOW}),
    ],
)
def test_terminal_reference_requires_actual_shape_and_original_exclusive_window(status, changes):
    value = terminal(status)
    value.update(changes)
    with pytest.raises(alerts.AlertsInvalid):
        project(value)


def test_all_original_clocks_normalize_offsets_but_naive_and_future_diagnostics_are_rejected():
    value = window()
    for key, at in value.items():
        if isinstance(at, datetime):
            value[key] = at.astimezone(timezone(timedelta(hours=8)))
    item = project(value)
    assert item["occurred_at"].tzinfo is UTC
    assert all(
        at.tzinfo is UTC for at in item["decision_window"].values() if isinstance(at, datetime)
    )
    for key in (
        "release_published_at",
        "account_created_at",
        "resume_processed_at",
        "created_at",
        "decision_close",
        "last_checked_at",
        "next_check_at",
    ):
        broken = window(**{key: window()[key].replace(tzinfo=None)})
        with pytest.raises(alerts.AlertsInvalid):
            project(broken)


def test_old_epoch_missed_survives_new_window_and_lifecycle_without_fabricating_recovery():
    old = terminal("missed", successor=False)
    new = rehash(
        window(
            status="waiting",
            reason_code=None,
            last_checked_at=None,
            resume_fact_id="c" * 64,
            resume_id="c" * 64,
            decision_close=NOW + timedelta(hours=1),
            window_start=NOW + timedelta(hours=2),
            window_end=NOW + timedelta(hours=3),
            next_check_at=NOW + timedelta(hours=2),
        )
    )
    session = FakeSession([old, {**new, "archived": True, "desired_state": "paused"}])
    result = notices.load_decision_window_alerts(session, scope="fixture", checked_at=NOW)
    assert len(result) == 1 and result[0]["source_status"] == "missed"
    assert result[0]["decision_window"]["resume_fact_id"] == EPOCH
    assert result[0]["recovery"] is None and result[0]["state"] == "active"


def test_private_payload_binding_order_projection_and_calendar_never_escape():
    item = project(
        window(
            reason_code=PRIVATE,
            payload={"secret": PRIVATE},
            binding={"token": PRIVATE},
            projection={"state": "running"},
            calendar={"secret": PRIVATE},
        )
    )
    assert PRIVATE not in json.dumps(item, default=str)


class Rows(list):
    def mappings(self):
        return self


class FakeSession:
    def __init__(self, rows=None, *, database="laicai_test_decision_window_alerts"):
        self.rows = [window()] if rows is None else rows
        self.database, self.connected = database, database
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
        return Rows(self.rows)


@pytest.mark.parametrize("scope", ["real", "fixture"])
def test_one_minimal_batched_left_select_uses_actual_scope_and_no_lifecycle_or_epoch_filter(scope):
    session = FakeSession([window(scope=scope)])
    assert len(notices.load_decision_window_alerts(session, scope=scope, checked_at=NOW)) == 1
    assert len(session.statements) == 2 and len(session.scalar_calls) == 1
    compiled = session.statements[0].compile(dialect=postgresql.dialect())
    sql = str(compiled).lower()
    assert sql.startswith("select ") and "from decision_windows " in sql
    for table in ("simulation_accounts", "strategy_releases", "simulation_facts"):
        assert f"left outer join {table}" in sql
    assert "simulation_accounts.data_mode =" in sql and "simulation_accounts.id is null" in sql
    assert compiled.params["data_mode_1"] == scope
    assert all(
        name not in sql
        for name in (
            " for update",
            " for share",
            "payload",
            "projection",
            "binding",
            "calendar",
            "archived",
            "desired_state",
            "max(",
            ".lease_",
            "initial_cash",
            "state_hash",
            "events",
        )
    )
    assert "simulation_accounts.role =" not in sql
    session.flush.assert_not_called()
    session.commit.assert_not_called()


@pytest.mark.parametrize(
    "database,connected",
    [
        ("laicai_preview", "laicai_preview"),
        ("laicai_testing", "laicai_testing"),
        ("laicai_test_windows", "laicai_preview"),
    ],
)
def test_fixture_actual_database_gate_precedes_all_original_window_reads(database, connected):
    session = FakeSession(database=database)
    session.connected = connected
    with pytest.raises(notices.DecisionWindowScopeRejected) as caught:
        notices.load_decision_window_alerts(session, scope="fixture", checked_at=NOW)
    assert str(caught.value) == "ALERTS_FIXTURE_ISOLATION_REQUIRED"
    assert session.scalar_calls == ["SELECT current_database()"] and not session.statements


@pytest.mark.parametrize(
    "scope,at",
    [
        ("REAL", NOW),
        ("fixture", NOW.replace(tzinfo=None)),
        ("real", NOW.astimezone(timezone(timedelta(hours=8)))),
    ],
)
def test_bad_scope_or_non_utc_request_clock_is_rejected_before_reads(scope, at):
    session = FakeSession()
    with pytest.raises(alerts.AlertsInvalid):
        notices.load_decision_window_alerts(session, scope=scope, checked_at=at)
    assert not session.statements and not session.scalar_calls


def test_broken_owner_duplicate_window_and_scope_never_return_partial_success():
    for rows in (
        [window(), window(actual_account_id=None)],
        [window(), window()],
        [window(), window(scope="real")],
    ):
        with pytest.raises(alerts.AlertsInvalid):
            notices.load_decision_window_alerts(FakeSession(rows), scope="fixture", checked_at=NOW)


def test_empty_batch_and_equal_check_time_order_are_stable():
    assert (
        notices.load_decision_window_alerts(FakeSession([]), scope="fixture", checked_at=NOW) == []
    )
    second = rehash(window(resume_fact_id="c" * 64, resume_id="c" * 64))
    result = notices.load_decision_window_alerts(
        FakeSession([window(), second]), scope="fixture", checked_at=NOW
    )
    assert [item["id"] for item in result] == sorted((item["id"] for item in result), reverse=True)
