"""Pair-level current diagnostics: pure/fake SQL only, never configured storage."""

import json
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta, timezone
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from sqlalchemy.dialects import postgresql

from laicai.market.models import Instrument
from laicai.platform import alerts
from laicai.platform import comparison_alerts as notices

NOW = datetime(2026, 10, 16, 8, tzinfo=UTC)
OWNER = "20000000-0000-4000-8000-000000000001"
HIDDEN = "30000000-0000-4000-8000-000000000001"
PAIR = "a" * 64
PRIVATE = "postgresql://private-user:private-password@private-host/private-db"
MAX_SAFE = 2**53 - 1
WAIT_CODES = {
    "COMPARISON_EVIDENCE_MISSING": "对比日历证据尚未齐备",
    "COMPARISON_CALENDAR_COVERAGE": "对比日历覆盖不足",
    "COMPARISON_CALENDAR_UNAPPROVED": "对比日历审批尚未通过",
    "COMPARISON_NO_COMPLETED_SESSION": "尚无可比较的已完成会话",
}
ERROR_CODES = {
    "COMPARISON_INCOMPLETE": "未形成完整可比序列",
    "COMPARISON_PROVIDER_UNAVAILABLE": "对比证据来源读取失败",
    "COMPARISON_PROVIDER_STORAGE_UNAVAILABLE": "对比证据存储暂不可用",
    "COMPARISON_CLOSE_MISMATCH": "对比时点与最近完成收盘不一致",
    "COMPARISON_CALENDAR_PROOF_INVALID": "对比日历证据未通过校验",
    "COMPARISON_CALENDAR_TOO_LARGE": "对比日历超出允许规模",
    "COMPARISON_POINT_CALENDAR_INVALID": "估值点交易日历未通过校验",
    "COMPARISON_INPUT_INVALID": "对比输入未通过校验",
    "COMPARISON_PRICE_CORRUPT": "对比价格依据未通过一致性校验",
    "COMPARISON_HEAD_INVALID": "对比账户修订依据无效",
    "COMPARISON_HEAD_REGRESSED": "对比账户修订倒退",
    "COMPARISON_WATERMARK_INVALID": "对比估值水位依据无效",
    "COMPARISON_WATERMARK_EXCEEDED": "对比引用超出冻结估值水位",
    "COMPARISON_WATERMARK_REGRESSED": "对比估值水位倒退",
    "COMPARISON_PREFIX_CONFLICT": "对比账户历史前缀冲突",
    "COMPARISON_PREFIX_REGRESSED": "对比账户历史前缀倒退",
    "COMPARISON_VALUATION_BLOCK_INVALID": "对比估值阻断依据无效",
    "COMPARISON_REFERENCE_INVALID": "对比估值引用未通过校验",
    "COMPARISON_REFERENCE_FROM_FUTURE": "对比估值引用超出允许时点",
    "COMPARISON_REFERENCE_TIME_INVALID": "对比估值引用时序无效",
    "COMPARISON_IDENTITY_INVALID": "对比账户身份不匹配",
    "COMPARISON_PRICE_REQUIRED": "完整估值缺少必要价格依据",
    "COMPARISON_PAYLOAD_HASH_INVALID": "对比估值内容未通过指纹校验",
    "COMPARISON_HASH_INVALID": "对比输入指纹无效",
    "COMPARISON_AMOUNT_INVALID": "对比数值未通过格式校验",
    "COMPARISON_POINT_ORDER_INVALID": "对比估值点时序无效",
    "COMPARISON_ARTIFACT_MISMATCH": "对比实现与冻结运行环境不匹配",
    "COMPARISON_RUNTIME_UNAVAILABLE": "对比冻结运行环境不可用",
    "COMPARISON_REPORT_INVALID": "固定对比报告未通过校验",
    "BENCHMARK_PAIR_INVALID": "策略与基准配对依据未通过校验",
}


def row(*, scope="fixture", **changes):
    instrument = "TEST:comparison_abc" if scope == "fixture" else "XSHG:510300"
    result = {
        "job_pair_id": PAIR,
        "pair_id": PAIR,
        "pair_strategy_account_id": OWNER,
        "pair_benchmark_account_id": HIDDEN,
        "pair_created_at": NOW - timedelta(days=3),
        "status": "blocked",
        "reason_code": "COMPARISON_PRICE_CORRUPT",
        "last_checked_at": NOW - timedelta(minutes=30),
        "next_check_at": NOW - timedelta(minutes=15),
    }
    for side, identifier, current, seen, watermark, old in (
        ("strategy", OWNER, 10, 7, 30, 10),
        ("benchmark", HIDDEN, 20, 6, 40, 11),
    ):
        result.update(
            {
                f"{side}_account_id": identifier,
                f"{side}_role": side,
                f"{side}_data_mode": scope,
                f"{side}_instrument_id": instrument,
                f"{side}_currency": "CNY",
                f"{side}_created_at": result["pair_created_at"],
                f"current_{side}_revision": current,
                f"last_{side}_revision": seen,
                f"current_{side}_valuation_sequence": watermark,
                f"last_{side}_valuation_sequence": old,
                f"{side}_valuation_checked_at": NOW - timedelta(minutes=10),
                f"{side}_current_account_id": identifier,
                f"{side}_current_sequence": watermark,
                f"{side}_current_recorded_at": NOW - timedelta(minutes=5),
                f"{side}_seen_account_id": identifier,
                f"{side}_seen_sequence": old,
                f"{side}_seen_recorded_at": NOW - timedelta(hours=1),
            }
        )
    return {**result, **changes}


def project(value=None, *, scope="fixture"):
    return notices._project(row() if value is None else value, scope=scope, checked_at=NOW)


@pytest.mark.parametrize("scope", ["real", "fixture"])
def test_two_actual_heads_and_watermarks_are_preserved_without_hidden_identity_or_returns(scope):
    value = row(scope=scope)
    item = project(value, scope=scope)
    assert set(item) == {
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
        "confirmation",
        "account_job",
        "comparison_job",
        "prediction",
    }
    assert item["kind"] == "account_comparison" and item["object_id"] == OWNER
    assert item["id"] == sha256(f"alerts/v1:account_comparison:{PAIR}".encode()).hexdigest()
    assert item["occurred_at"] == value["last_checked_at"]
    assert (
        item["attempt"] is item["recovery"] is item["confirmation"] is item["account_job"] is None
    )
    assert item["prediction"] is None
    subject = item["comparison_job"]
    assert set(subject) == {"account_id", "currency", "next_check_at", "strategy", "benchmark"}
    assert subject["account_id"] == OWNER and subject["currency"] == "CNY"
    for side in ("strategy", "benchmark"):
        assert subject[side] == {
            "current_revision": value[f"current_{side}_revision"],
            "last_seen_revision": value[f"last_{side}_revision"],
            "current_valuation_sequence": value[f"current_{side}_valuation_sequence"],
            "last_seen_valuation_sequence": value[f"last_{side}_valuation_sequence"],
            "valuation_checked_at": value[f"{side}_valuation_checked_at"],
        }
    assert HIDDEN not in json.dumps(item, default=str)
    assert "最近检查" in item["message"] and "历史恢复" in item["suggested_action"]


@pytest.mark.parametrize("code,cause", WAIT_CODES.items())
def test_exact_input_waits_are_info_without_failure_or_fake_recovery(code, cause):
    item = project(row(reason_code=code))
    assert item["state"] == "waiting" and item["severity"] == "info"
    assert item["reason_code"] == "COMPARISON_WAITING_INPUT" and cause in item["message"]
    assert item["attempt"] is item["recovery"] is None
    assert code not in json.dumps(item, default=str)


@pytest.mark.parametrize("code,cause", ERROR_CODES.items())
def test_known_blocks_have_static_specific_copy_but_not_raw_reason_codes(code, cause):
    item = project(row(reason_code=code))
    assert item["state"] == "active" and item["severity"] == "error"
    assert item["reason_code"] == "COMPARISON_CHECK_BLOCKED" and cause in item["message"]
    assert code not in json.dumps(item, default=str)


def test_incomplete_does_not_guess_missing_input_from_collapsed_report_reasons():
    item = project(row(status="incomplete", reason_code="COMPARISON_INCOMPLETE"))
    assert item["state"] == "active" and item["source_status"] == "incomplete"
    assert "未形成完整可比序列" in item["message"]
    assert "等待输入" not in item["message"]
    assert notices.WAIT_CODES == set(WAIT_CODES)


def test_incomplete_with_a_wait_only_reason_is_contradictory_not_normal_input_wait():
    for code in WAIT_CODES:
        with pytest.raises(alerts.AlertsInvalid):
            project(row(status="incomplete", reason_code=code))
    for code in (None, PRIVATE, "UNKNOWN"):
        item = project(row(status="incomplete", reason_code=code))
        assert item["state"] == "active" and item["reason_code"] == "COMPARISON_CHECK_BLOCKED"
        assert item["message"] == "最近检查：收益对比处理受到阻断。"
        assert PRIVATE not in json.dumps(item, default=str)


@pytest.mark.parametrize(
    "reason", [None, PRIVATE, "COMPARISON_EVIDENCE_MISSING_SUFFIX", "UNKNOWN", []]
)
def test_unknown_and_private_stored_reasons_stay_generic_and_safe(reason):
    item = project(row(reason_code=reason))
    assert item["message"] == "最近检查：收益对比处理受到阻断。"
    assert item["state"] == "active" and item["reason_code"] == "COMPARISON_CHECK_BLOCKED"
    assert PRIVATE not in json.dumps(item, default=str)


@pytest.mark.parametrize("status", ["ready", "waiting"])
def test_normal_uninitialized_or_latest_ready_cursors_never_create_incident_or_recovery(status):
    value = row(
        status=status,
        last_checked_at=None,
        last_strategy_revision=None,
        last_benchmark_revision=None,
        last_strategy_valuation_sequence=None,
        last_benchmark_valuation_sequence=None,
        reason_code=PRIVATE,
        pair_id=None,
        last_report_id=PRIVATE,
        last_input_hash=PRIVATE,
    )
    assert project(value) is None


@pytest.mark.parametrize("status", [None, "unknown", "failed", "complete", []])
def test_invalid_source_status_is_unavailable_not_silently_normal(status):
    with pytest.raises(alerts.AlertsInvalid):
        project(row(status=status))


@pytest.mark.parametrize(
    "changes",
    [
        {"job_pair_id": "b" * 64},
        {"pair_id": None},
        {"pair_id": PRIVATE},
        {"pair_strategy_account_id": HIDDEN},
        {"pair_benchmark_account_id": OWNER},
        {"strategy_account_id": None},
        {"benchmark_account_id": None},
        {"benchmark_account_id": OWNER},
        {"strategy_account_id": PRIVATE},
        {"strategy_role": "benchmark"},
        {"benchmark_role": "strategy"},
        {"strategy_data_mode": "real"},
        {"benchmark_data_mode": "real"},
        {"strategy_instrument_id": "XSHG:510300"},
        {"benchmark_instrument_id": "TEST:other"},
        {"benchmark_currency": "USD"},
        {"strategy_currency": "cny"},
        {"strategy_currency": "CN", "benchmark_currency": "CN"},
        {"strategy_currency": "A" * 9, "benchmark_currency": "A" * 9},
        {"strategy_created_at": NOW - timedelta(days=2)},
        {"benchmark_created_at": NOW - timedelta(days=2)},
    ],
)
def test_candidate_pair_scope_and_both_actual_identities_must_be_coherent(changes):
    with pytest.raises(alerts.AlertsInvalid):
        project(row(**changes))


@pytest.mark.parametrize("side", ["strategy", "benchmark"])
@pytest.mark.parametrize(
    "field",
    ["current_revision", "last_revision", "current_valuation_sequence", "last_valuation_sequence"],
)
@pytest.mark.parametrize("invalid", [None, True, -1, 1.0, "1", MAX_SAFE + 1])
def test_each_side_revision_and_watermark_requires_nonnegative_safe_integer(side, field, invalid):
    key = field.replace("_revision", f"_{side}_revision").replace(
        "_valuation_sequence", f"_{side}_valuation_sequence"
    )
    with pytest.raises(alerts.AlertsInvalid):
        project(row(**{key: invalid}))


@pytest.mark.parametrize("side", ["strategy", "benchmark"])
@pytest.mark.parametrize("suffix,current", [("revision", 100), ("valuation_sequence", 100)])
def test_checked_side_revision_or_watermark_cannot_exceed_current(side, suffix, current):
    with pytest.raises(alerts.AlertsInvalid):
        project(row(**{f"last_{side}_{suffix}": current}))


@pytest.mark.parametrize("side", ["strategy", "benchmark"])
@pytest.mark.parametrize("anchor", ["current", "seen"])
@pytest.mark.parametrize(
    "field,invalid",
    [
        ("account_id", None),
        ("account_id", "00000000-0000-4000-8000-000000000004"),
        ("sequence", None),
        ("sequence", 999),
        ("recorded_at", None),
        ("recorded_at", NOW.replace(tzinfo=None)),
        ("recorded_at", NOW + timedelta(microseconds=1)),
        ("recorded_at", NOW - timedelta(days=4)),
    ],
)
def test_each_exact_valuation_anchor_requires_own_account_sequence_and_valid_time(
    side, anchor, field, invalid
):
    with pytest.raises(alerts.AlertsInvalid):
        project(row(**{f"{side}_{anchor}_{field}": invalid}))


@pytest.mark.parametrize("side", ["strategy", "benchmark"])
def test_checked_watermark_cannot_reference_valuation_recorded_after_the_check(side):
    with pytest.raises(alerts.AlertsInvalid):
        project(row(**{f"{side}_seen_recorded_at": NOW - timedelta(minutes=29)}))


def test_global_sequences_belong_to_the_side_not_merely_a_smaller_number():
    value = row(strategy_seen_account_id=HIDDEN, strategy_seen_sequence=10)
    assert value["last_strategy_valuation_sequence"] < value["current_strategy_valuation_sequence"]
    with pytest.raises(alerts.AlertsInvalid):
        project(value)


@pytest.mark.parametrize("side", ["strategy", "benchmark"])
def test_zero_checked_watermark_remains_valid_when_new_side_reports_exist(side):
    value = row(**{f"last_{side}_valuation_sequence": 0})
    for field in ("account_id", "sequence", "recorded_at"):
        value[f"{side}_seen_{field}"] = None
    assert project(value)["comparison_job"][side]["last_seen_valuation_sequence"] == 0


def test_absent_valuation_reports_have_zero_watermarks_and_no_invented_anchor():
    value = row()
    for side in ("strategy", "benchmark"):
        value[f"current_{side}_valuation_sequence"] = value[f"last_{side}_valuation_sequence"] = 0
        for anchor in ("current", "seen"):
            for field in ("account_id", "sequence", "recorded_at"):
                value[f"{side}_{anchor}_{field}"] = None
    assert project(value)["comparison_job"]["benchmark"]["current_valuation_sequence"] == 0
    value["strategy_current_sequence"] = 0
    with pytest.raises(alerts.AlertsInvalid):
        project(value)


@pytest.mark.parametrize(
    "field",
    [
        "pair_created_at",
        "strategy_created_at",
        "benchmark_created_at",
        "last_checked_at",
        "next_check_at",
        "strategy_valuation_checked_at",
        "benchmark_valuation_checked_at",
    ],
)
def test_cursor_and_source_clocks_require_awareness(field):
    with pytest.raises(alerts.AlertsInvalid):
        project(row(**{field: NOW.replace(tzinfo=None)}))


@pytest.mark.parametrize(
    "changes",
    [
        {"last_checked_at": None},
        {"last_checked_at": NOW + timedelta(microseconds=1)},
        {"pair_created_at": NOW},
        {"next_check_at": None},
        {"next_check_at": NOW - timedelta(minutes=30)},
        {"next_check_at": NOW - timedelta(days=1)},
        {"strategy_valuation_checked_at": NOW + timedelta(microseconds=1)},
        {"benchmark_valuation_checked_at": NOW - timedelta(days=4)},
    ],
)
def test_future_checks_invalid_plan_and_source_chronology_fail_closed(changes):
    with pytest.raises(alerts.AlertsInvalid):
        project(row(**changes))


def test_new_valuation_checks_without_reports_old_heads_and_overdue_plan_are_visible_not_ready():
    value = row(strategy_valuation_checked_at=None)
    item = project(value)
    assert item["comparison_job"]["strategy"]["valuation_checked_at"] is None
    assert item["comparison_job"]["benchmark"]["valuation_checked_at"] > item["occurred_at"]
    assert item["comparison_job"]["next_check_at"] < NOW
    assert "当前报告就绪" in item["suggested_action"]
    assert item["source_status"] == "blocked" and item["recovery"] is None


def test_offset_clocks_normalize_to_utc_and_future_plan_does_not_imply_worker_alive():
    value = row(next_check_at=NOW + timedelta(days=1))
    zone = timezone(timedelta(hours=8))
    for key, field in value.items():
        if isinstance(field, datetime):
            value[key] = field.astimezone(zone)
    item = project(value)
    assert (
        item["occurred_at"].tzinfo is UTC and item["comparison_job"]["next_check_at"].tzinfo is UTC
    )
    assert item["comparison_job"]["benchmark"]["valuation_checked_at"].tzinfo is UTC
    assert "不代表后台在线" in item["suggested_action"]


def test_private_payload_old_report_lifecycle_and_hash_fields_cannot_become_public_proof():
    item = project(
        row(
            last_report_id=PRIVATE,
            last_input_hash=PRIVATE,
            payload={"secret": PRIVATE},
            binding={"token": PRIVATE},
            projection={"nav": 0},
            archived=True,
            desired_state="stopped",
            reason_code=PRIVATE,
        )
    )
    assert PRIVATE not in json.dumps(item, default=str)
    assert item["recovery"] is None and item["state"] == "active"


class Rows(list):
    def mappings(self):
        return self


class FakeSession:
    def __init__(self, values=None, *, database="laicai_test_comparison_alerts"):
        self.values = [row()] if values is None else values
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
        return Rows(self.values)


@pytest.mark.parametrize("scope", ["real", "fixture"])
def test_one_batched_scoped_select_is_unlocked_minimal_and_never_flushes(scope):
    session = FakeSession([row(scope=scope)])
    result = notices.load_comparison_alerts(session, scope=scope, checked_at=NOW)
    assert len(result) == 1 and result[0]["kind"] == "account_comparison"
    assert len(session.statements) == 2
    assert len(session.scalar_calls) == 1
    compiled = session.statements[0].compile(dialect=postgresql.dialect())
    sql = str(compiled).lower()
    assert sql.startswith("select ") and "from comparison_jobs " in sql
    assert "left outer join simulation_benchmark_pairs" in sql
    assert "left outer join simulation_accounts as comparison_strategy" in sql
    assert "left outer join simulation_accounts as comparison_benchmark" in sql
    assert "max(account_valuations.sequence)" in sql
    assert "group by account_valuations.account_id" in sql
    assert "comparison_strategy.data_mode =" in sql and "comparison_strategy.id is null" in sql
    assert "comparison_benchmark.data_mode =" not in sql
    assert set(value for key, value in compiled.params.items() if key.startswith("data_mode")) == {
        scope
    }
    assert all(
        value not in sql
        for value in (
            " for update",
            " for share",
            "payload",
            "binding",
            "projection",
            "last_report_id",
            "last_input_hash",
            "simulation_facts",
            "lease",
            "archived",
            "desired_state",
            "initial_cash",
            "equity",
            "nav",
        )
    )
    session.flush.assert_not_called()
    session.commit.assert_not_called()


@pytest.mark.parametrize(
    "database,connected",
    [
        ("laicai_preview", "laicai_preview"),
        ("laicai_testing", "laicai_testing"),
        ("laicai_test_comparison_alerts", "laicai_preview"),
        (None, None),
    ],
)
def test_fixture_gate_precedes_comparison_and_valuation_reads_even_with_environment_flag(
    database, connected, monkeypatch
):
    monkeypatch.setenv("LAICAI_E2E_DATABASE_ISOLATED", "1")
    session = FakeSession(database=database)
    session.connected = connected
    with pytest.raises(notices.ComparisonScopeRejected) as caught:
        notices.load_comparison_alerts(session, scope="fixture", checked_at=NOW)
    assert str(caught.value) == "ALERTS_FIXTURE_ISOLATION_REQUIRED"
    assert session.scalar_calls == ["SELECT current_database()"] and not session.statements


@pytest.mark.parametrize(
    "scope,clock",
    [
        ("REAL", NOW),
        ("fixture", NOW.replace(tzinfo=None)),
        ("real", NOW.astimezone(timezone(timedelta(hours=8)))),
    ],
)
def test_invalid_scope_or_non_utc_request_clock_is_rejected_before_any_query(scope, clock):
    session = FakeSession()
    with pytest.raises(alerts.AlertsInvalid):
        notices.load_comparison_alerts(session, scope=scope, checked_at=clock)
    assert not session.statements and not session.scalar_calls


@pytest.mark.parametrize(
    "changes",
    [
        {"pair_id": None},
        {"strategy_account_id": None},
        {"benchmark_account_id": None},
        {"benchmark_data_mode": "real"},
    ],
)
def test_missing_relation_and_cross_scope_benchmark_candidates_fail_unavailable_not_empty(changes):
    session = FakeSession([row(**changes)])
    with pytest.raises(alerts.AlertsInvalid):
        notices.load_comparison_alerts(session, scope="fixture", checked_at=NOW)


def test_duplicate_candidate_relation_cannot_inflate_counts_or_choose_an_owner():
    session = FakeSession([row(), row()])
    with pytest.raises(alerts.AlertsInvalid):
        notices.load_comparison_alerts(session, scope="fixture", checked_at=NOW)


def test_one_bad_candidate_prevents_partial_success_or_cross_scope_publication():
    session = FakeSession([row(), row(scope="real", job_pair_id="b" * 64, pair_id="b" * 64)])
    with pytest.raises(alerts.AlertsInvalid):
        notices.load_comparison_alerts(session, scope="fixture", checked_at=NOW)


def test_no_lifecycle_filter_and_current_check_order_is_stable():
    first = row(archived=True, desired_state="stopped")
    second = row(
        job_pair_id="b" * 64,
        pair_id="b" * 64,
        last_checked_at=NOW - timedelta(minutes=20),
        next_check_at=NOW - timedelta(minutes=5),
        desired_state="paused",
    )
    result = notices.load_comparison_alerts(
        FakeSession([first, second]), scope="fixture", checked_at=NOW
    )
    assert (
        result[0]["id"] == sha256(f"alerts/v1:account_comparison:{'b' * 64}".encode()).hexdigest()
    )
    second["last_checked_at"] = first["last_checked_at"]
    result = notices.load_comparison_alerts(
        FakeSession([first, second]), scope="fixture", checked_at=NOW
    )
    assert [item["id"] for item in result] == sorted((item["id"] for item in result), reverse=True)


def test_empty_and_ordinary_cursors_do_not_invent_notifications():
    assert notices.load_comparison_alerts(FakeSession([]), scope="fixture", checked_at=NOW) == []
    assert (
        notices.load_comparison_alerts(
            FakeSession([row(status="waiting"), row(status="ready")]),
            scope="fixture",
            checked_at=NOW,
        )
        == []
    )
