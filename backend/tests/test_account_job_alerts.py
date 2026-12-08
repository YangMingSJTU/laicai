"""Current account-job notices: pure projection and fake SQL, never a database."""

import json
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from sqlalchemy.dialects import postgresql

from laicai.market.models import Instrument
from laicai.platform import account_job_alerts as notices
from laicai.platform import alerts

NOW = datetime(2026, 10, 16, 8, tzinfo=UTC)
OWNER = "20000000-0000-4000-8000-000000000001"
HIDDEN = "30000000-0000-4000-8000-000000000001"
PRIVATE = "postgresql://private-user:private-password@private-host/private-db"
KINDS = ("corporate_action", "account_valuation")
CORPORATE_WAIT = {
    "CORPORATE_EVIDENCE_MISSING",
    "CORPORATE_APPROVAL_EXPIRED",
    "ACTION_FINALIZATION_APPROVAL_EXPIRED",
    "ACTION_FINALIZATION_NOT_APPROVED",
    "SOURCE_NOT_APPROVED",
    "APPROVAL_NOT_YET_AVAILABLE",
    "APPROVAL_WINDOW_INCOMPLETE",
    "EVIDENCE_STALE",
    "COVERAGE_UNPROVEN",
    "COVERAGE_INCOMPLETE",
    "ACTION_ORDER_UNSETTLED",
    "ACTION_PAYMENT_UNCONFIRMED",
    "ACTION_EXECUTION_UNRESOLVED",
}
VALUATION_WAIT = {
    "VALUATION_EVIDENCE_MISSING",
    "VALUATION_CALENDAR_UNAPPROVED",
    "VALUATION_MARKET_UNAPPROVED",
    "VALUATION_ACTIONS_UNAPPROVED",
    "EXECUTION_UNRESOLVED",
    "PRICE_MISSING",
    "PRICE_STALE",
    "ACTION_COVERAGE_MISSING",
    "ACTION_COVERAGE_INCOMPLETE",
    "CORPORATE_ACTION_UNACCOUNTED",
}
CORPORATE_ERRORS = {
    "ACTION_HISTORY_OMITTED": "证据遗漏已记录的公司行动",
    "ACTION_TERMS_CONFLICT": "公司行动条款与已记录事实冲突",
    "ACTION_ORDER_AMBIGUOUS": "同一时点的行动执行顺序不明确",
    "ACTION_FRACTIONAL_UNSUPPORTED": "拆股产生当前不支持的零碎份额",
    "ACTION_SPLIT_ORDERING_CONFLICT": "拆股与既有持仓或权益时序冲突",
    "ACTION_FINALIZATIONS_INCOMPLETE": "最终条款确认集合不完整",
    "ACTION_FINALIZATION_INVALID": "最终条款确认格式或身份无效",
    "ACTION_UNSUPPORTED": "公司行动类型不受支持",
    "CORPORATE_PROVIDER_UNAVAILABLE": "公司行动证据来源读取失败",
    "RESUME_PROVIDER_UNAVAILABLE": "公司行动关联证据来源读取失败",
    "RESUME_PROVIDER_STORAGE_UNAVAILABLE": "公司行动关联证据存储暂不可用",
}
VALUATION_ERRORS = {
    "ACCOUNT_INTEGRITY_ISSUE": "账户存在未解决的核算问题",
    "VALUATION_HISTORY_INVALID": "估值所需账户历史未通过校验",
    "VALUATION_SNAPSHOT_PRICE_MISMATCH": "估值价格与封存行情不一致",
    "VALUATION_ARTIFACT_MISMATCH": "估值实现与冻结运行环境不匹配",
    "VALUATION_PROVIDER_UNAVAILABLE": "估值证据来源读取失败",
    "VALUATION_PROVIDER_STORAGE_UNAVAILABLE": "估值证据存储暂不可用",
    "VALUATION_PRICE_FROM_FUTURE": "估值价格或可用时间超出允许时点",
    "VALUATION_CLOSE_MISMATCH": "估值时点与最近完成收盘不一致",
    "VALUATION_PRICE_IDENTITY_MISMATCH": "估值价格品种或币种不匹配",
    "VALUATION_DUPLICATE_PRICE": "同一品种的估值价格重复",
}


def job(*, scope="fixture", benchmark=False, **changes):
    instrument = "TEST:job_abc" if scope == "fixture" else "XSHG:510300"
    actual = HIDDEN if benchmark else OWNER
    return {
        "job_account_id": actual,
        "account_id": actual,
        "account_role": "benchmark" if benchmark else "strategy",
        "data_mode": scope,
        "instrument_id": instrument,
        "currency": "CNY",
        "current_revision": 10,
        "account_created_at": NOW - timedelta(days=3),
        "pair_id": "a" * 64 if benchmark else None,
        "pair_strategy_account_id": OWNER if benchmark else None,
        "pair_benchmark_account_id": HIDDEN if benchmark else None,
        "owner_id": OWNER if benchmark else None,
        "owner_role": "strategy" if benchmark else None,
        "owner_data_mode": scope if benchmark else None,
        "owner_instrument_id": instrument if benchmark else None,
        "owner_currency": "CNY" if benchmark else None,
        "last_seen_revision": 7,
        "last_checked_at": NOW - timedelta(minutes=30),
        "next_check_at": NOW - timedelta(minutes=15),
        "status": "blocked",
        "reason_code": "ACTION_TERMS_CONFLICT",
        **changes,
    }


def project(row=None, *, kind="corporate_action", scope="fixture"):
    return notices._project(job() if row is None else row, kind=kind, scope=scope, checked_at=NOW)


@pytest.mark.parametrize("scope", ["real", "fixture"])
@pytest.mark.parametrize("kind", KINDS)
def test_current_block_is_not_history_recovery_or_a_financial_result(scope, kind):
    row = job(scope=scope)
    item = project(row, kind=kind, scope=scope)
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
    }
    assert item["kind"] == kind and item["object_id"] == OWNER
    assert item["reason_code"] == "ACCOUNT_JOB_BLOCKED"
    assert item["state"] == "active" and item["severity"] == "error"
    assert item["occurred_at"] == row["last_checked_at"]
    assert item["attempt"] is item["recovery"] is item["confirmation"] is None
    assert item["account_job"] == {
        "account_id": OWNER,
        "account_role": "strategy",
        "currency": "CNY",
        "current_revision": 10,
        "last_seen_revision": 7,
        "next_check_at": row["next_check_at"],
    }
    assert "最近检查" in item["message"]
    assert "历史" in item["suggested_action"]


@pytest.mark.parametrize("code", sorted(CORPORATE_WAIT))
def test_exact_corporate_input_waits_are_info_without_claiming_automatic_recovery(code):
    item = project(job(reason_code=code))
    assert item["state"] == "waiting" and item["severity"] == "info"
    assert item["reason_code"] == "ACCOUNT_JOB_WAITING_INPUT"
    assert item["recovery"] is None and item["attempt"] is None
    assert "等待" in item["message"]


@pytest.mark.parametrize("status", ["incomplete", "blocked"])
@pytest.mark.parametrize("code", sorted(VALUATION_WAIT))
def test_exact_valuation_input_waits_do_not_invent_zero_prices_or_returns(status, code):
    item = project(job(status=status, reason_code=code), kind="account_valuation")
    assert item["state"] == "waiting" and item["severity"] == "info"
    assert item["source_status"] == status and item["reason_code"] == "ACCOUNT_JOB_WAITING_INPUT"
    assert item["recovery"] is None and item["attempt"] is None
    assert "零" in item["suggested_action"]


@pytest.mark.parametrize(
    "kind,codes", [("corporate_action", CORPORATE_WAIT), ("account_valuation", VALUATION_WAIT)]
)
def test_wait_mapping_is_frozen_exactly_and_specific_missing_inputs_have_specific_copy(kind, codes):
    expected = (
        notices.CORPORATE_WAIT_CODES if kind == "corporate_action" else notices.VALUATION_WAIT_CODES
    )
    assert expected == codes
    messages = {project(job(reason_code=code), kind=kind)["message"] for code in codes}
    assert len(messages) >= 5


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize(
    "reason",
    [
        None,
        PRIVATE,
        "UNKNOWN",
        "ACCOUNT_INTEGRITY_ISSUE",
        "ACTION_FRACTIONAL_UNSUPPORTED",
        "ACTION_HISTORY_OMITTED",
        "ACTION_TERMS_CONFLICT",
        "CORPORATE_PROVIDER_UNAVAILABLE",
        "RESUME_PROVIDER_UNAVAILABLE",
        "RESUME_PROVIDER_STORAGE_UNAVAILABLE",
        "VALUATION_PROVIDER_UNAVAILABLE",
        "VALUATION_PROVIDER_STORAGE_UNAVAILABLE",
        "PRICE_MISSING_SUFFIX",
        ["PRICE_MISSING"],
    ],
)
def test_unknown_integrity_transport_and_storage_errors_are_static_active_errors(kind, reason):
    item = project(job(reason_code=reason), kind=kind)
    assert item["state"] == "active" and item["severity"] == "error"
    assert item["reason_code"] == "ACCOUNT_JOB_BLOCKED"
    assert PRIVATE not in json.dumps(item, default=str)


@pytest.mark.parametrize(
    "kind,code,cause",
    [
        (kind, code, cause)
        for kind, causes in (
            ("corporate_action", CORPORATE_ERRORS),
            ("account_valuation", VALUATION_ERRORS),
        )
        for code, cause in causes.items()
    ],
)
def test_known_blocking_cause_is_specific_static_copy_without_public_raw_code(kind, code, cause):
    item = project(job(reason_code=code), kind=kind)
    assert cause in item["message"]
    assert item["state"] == "active" and item["severity"] == "error"
    assert item["reason_code"] == "ACCOUNT_JOB_BLOCKED"
    assert item["attempt"] is item["recovery"] is None
    assert code not in json.dumps(item, default=str)


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("reason", [None, PRIVATE, "ACTION_TERMS_CONFLICT_SUFFIX", "UNKNOWN", []])
def test_unknown_blocking_cause_stays_generic_and_never_interpolates_stored_text(kind, reason):
    item = project(job(reason_code=reason), kind=kind)
    label = "公司行动" if kind == "corporate_action" else "账户估值"
    assert item["message"] == f"最近检查：{label}处理受到阻断。"
    assert PRIVATE not in json.dumps(item, default=str)
    assert item["reason_code"] == "ACCOUNT_JOB_BLOCKED" and item["state"] == "active"


@pytest.mark.parametrize(
    "kind,code",
    [
        ("corporate_action", "VALUATION_PRICE_FROM_FUTURE"),
        ("account_valuation", "ACTION_TERMS_CONFLICT"),
    ],
)
def test_known_cause_from_another_job_kind_is_not_relabelled_as_this_jobs_diagnosis(kind, code):
    item = project(job(reason_code=code), kind=kind)
    label = "公司行动" if kind == "corporate_action" else "账户估值"
    assert item["message"] == f"最近检查：{label}处理受到阻断。"


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("status", ["ready", "waiting"])
def test_normal_or_uninitialized_jobs_are_not_incidents_even_with_old_private_pointers(
    kind, status
):
    row = job(
        status=status,
        last_seen_revision=None,
        last_checked_at=None,
        pair_id=None,
        reason_code=PRIVATE,
        last_report_id=PRIVATE,
        last_input_hash=PRIVATE,
        benchmark=True,
    )
    assert project(row, kind=kind) is None


@pytest.mark.parametrize("kind", KINDS)
def test_latest_ready_cannot_create_a_recovered_record_from_an_overwritten_reason(kind):
    assert project(job(status="ready", reason_code="PRICE_MISSING"), kind=kind) is None


@pytest.mark.parametrize("kind", KINDS)
def test_benchmark_notice_exposes_only_its_visible_strategy_owner(kind):
    item = project(job(benchmark=True), kind=kind)
    assert item["object_id"] == OWNER and item["account_job"]["account_id"] == OWNER
    assert item["account_job"]["account_role"] == "benchmark"
    assert HIDDEN not in json.dumps(item, default=str)
    assert item["id"] != project(job(), kind=kind)["id"]
    assert item["id"] == project(job(benchmark=True, last_seen_revision=10), kind=kind)["id"]


@pytest.mark.parametrize(
    "changes",
    [
        {"pair_id": None},
        {"pair_id": PRIVATE},
        {"pair_strategy_account_id": HIDDEN},
        {"pair_benchmark_account_id": OWNER},
        {"owner_id": None},
        {"owner_id": HIDDEN},
        {"owner_role": "benchmark"},
        {"owner_data_mode": "real"},
        {"owner_instrument_id": "TEST:different"},
        {"owner_currency": "USD"},
    ],
)
def test_benchmark_relationship_is_required_not_silently_hidden_or_guessed(changes):
    row = job(benchmark=True, **changes)
    with pytest.raises(alerts.AlertsInvalid):
        project(row)


@pytest.mark.parametrize(
    "changes",
    [
        {"job_account_id": HIDDEN},
        {"account_id": PRIVATE},
        {"account_role": "unknown"},
        {"data_mode": "real"},
        {"instrument_id": "XSHG:510300"},
        {"instrument_id": None},
        {"instrument_id": "TEST:" + "a" * 48},
        {"currency": "cny"},
        {"currency": "CN"},
        {"currency": "A" * 9},
        {"currency": PRIVATE},
        {"current_revision": True},
        {"current_revision": -1},
        {"last_seen_revision": True},
        {"last_seen_revision": -1},
        {"last_seen_revision": None},
        {"last_seen_revision": 11},
        {"last_checked_at": None},
        {"last_checked_at": NOW.replace(tzinfo=None)},
        {"last_checked_at": NOW + timedelta(microseconds=1)},
        {"account_created_at": NOW},
        {"account_created_at": NOW.replace(tzinfo=None)},
        {"next_check_at": None},
        {"next_check_at": NOW.replace(tzinfo=None)},
        {"next_check_at": NOW - timedelta(minutes=30)},
        {"next_check_at": NOW - timedelta(days=1)},
    ],
)
def test_candidate_shape_clocks_scope_and_revisions_fail_closed(changes):
    with pytest.raises(alerts.AlertsInvalid):
        project(job(**changes))


@pytest.mark.parametrize(
    "kind,status",
    [(kind, status) for kind in KINDS for status in (None, "unknown", "failed", "complete")]
    + [("corporate_action", "incomplete")],
)
def test_unknown_or_wrong_kind_status_is_not_a_misleading_all_clear(kind, status):
    with pytest.raises(alerts.AlertsInvalid):
        project(job(status=status), kind=kind)


def test_overdue_plan_old_checked_revision_zero_head_and_offset_normalization_are_valid():
    zone = timezone(timedelta(hours=8))
    row = job(current_revision=0, last_seen_revision=0)
    for field in ("account_created_at", "last_checked_at", "next_check_at"):
        row[field] = row[field].astimezone(zone)
    item = project(row)
    assert item["occurred_at"].tzinfo is UTC
    assert item["account_job"]["next_check_at"].tzinfo is UTC
    assert item["account_job"]["next_check_at"] < NOW
    assert project(job(next_check_at=NOW + timedelta(days=1))) is not None


def test_old_report_and_private_financial_data_never_create_proof_or_escape():
    row = job(
        last_report_id=PRIVATE,
        last_input_hash=PRIVATE,
        payload={"secret": PRIVATE},
        binding={"token": PRIVATE},
        projection={"nav": 0},
        archived=True,
        desired_state="stopped",
    )
    item = project(row, kind="account_valuation")
    assert PRIVATE not in json.dumps(item, default=str)
    assert item["state"] == "active" and item["recovery"] is None


class Rows(list):
    def mappings(self):
        return self


class FakeSession:
    def __init__(self, corporate=None, valuation=None, *, database="laicai_test_account_jobs"):
        self.rows = (corporate or [], valuation or [])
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
        return Rows(self.rows[len(self.statements) - 1])


@pytest.mark.parametrize("scope", ["real", "fixture"])
def test_two_batched_selects_are_scoped_unlocked_scalar_only_and_never_flush(scope):
    session = FakeSession(
        corporate=[job(scope=scope)], valuation=[job(scope=scope, benchmark=True)]
    )
    result = notices.load_account_job_alerts(session, scope=scope, checked_at=NOW)
    assert len(result) == 2 and {item["kind"] for item in result} == set(KINDS)
    assert len(session.statements) == 3
    assert len(session.scalar_calls) == 1
    for statement, table in zip(
        session.statements[:2], ("action_jobs", "valuation_jobs"), strict=True
    ):
        compiled = statement.compile(dialect=postgresql.dialect())
        sql = str(compiled).lower()
        assert sql.startswith("select ") and f"from {table} " in sql
        assert "left outer join simulation_benchmark_pairs" in sql
        assert "left outer join simulation_accounts as account_job_visible_owner" in sql
        assert "where simulation_accounts.data_mode =" in sql
        assert compiled.params["data_mode_1"] == scope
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
                "account_valuations",
                "lease",
                "archived",
                "desired_state",
            )
        )
    session.flush.assert_not_called()
    session.commit.assert_not_called()


@pytest.mark.parametrize(
    "database,connected",
    [
        ("laicai_preview", "laicai_preview"),
        ("laicai_testing", "laicai_testing"),
        ("laicai_test_account_jobs", "laicai_preview"),
        (None, None),
    ],
)
def test_fixture_database_gate_precedes_all_financial_reads(database, connected, monkeypatch):
    monkeypatch.setenv("LAICAI_E2E_DATABASE_ISOLATED", "1")
    session = FakeSession(database=database)
    session.connected = connected
    with pytest.raises(notices.AccountJobsScopeRejected) as caught:
        notices.load_account_job_alerts(session, scope="fixture", checked_at=NOW)
    assert str(caught.value) == "ALERTS_FIXTURE_ISOLATION_REQUIRED"
    assert not session.statements and session.scalar_calls == ["SELECT current_database()"]


@pytest.mark.parametrize(
    "scope,clock",
    [
        ("REAL", NOW),
        ("fixture", NOW.replace(tzinfo=None)),
        ("real", NOW.astimezone(timezone(timedelta(hours=8)))),
    ],
)
def test_invalid_scope_or_non_utc_request_clock_is_rejected_before_reads(scope, clock):
    session = FakeSession()
    with pytest.raises(alerts.AlertsInvalid):
        notices.load_account_job_alerts(session, scope=scope, checked_at=clock)
    assert not session.statements and not session.scalar_calls


def test_missing_pair_candidate_and_duplicate_candidates_cannot_hide_or_inflate_counts():
    for rows in ([job(benchmark=True, pair_id=None)], [job(), job()]):
        session = FakeSession(corporate=rows)
        with pytest.raises(alerts.AlertsInvalid):
            notices.load_account_job_alerts(session, scope="fixture", checked_at=NOW)


def test_broken_query_cannot_cross_publish_scope_or_return_partial_success():
    session = FakeSession(corporate=[job()], valuation=[job(scope="real")])
    with pytest.raises(alerts.AlertsInvalid):
        notices.load_account_job_alerts(session, scope="fixture", checked_at=NOW)


def test_paused_stopped_archived_jobs_are_retained_sorted_without_lifecycle_filter():
    session = FakeSession(
        corporate=[job(archived=True, desired_state="stopped")],
        valuation=[
            job(
                benchmark=True,
                last_checked_at=NOW - timedelta(minutes=20),
                next_check_at=NOW - timedelta(minutes=5),
                desired_state="paused",
            )
        ],
    )
    result = notices.load_account_job_alerts(session, scope="fixture", checked_at=NOW)
    assert [item["kind"] for item in result] == ["account_valuation", "corporate_action"]
    session = FakeSession(corporate=[job()], valuation=[job()])
    result = notices.load_account_job_alerts(session, scope="fixture", checked_at=NOW)
    assert [item["id"] for item in result] == sorted((item["id"] for item in result), reverse=True)


def test_empty_or_all_normal_jobs_do_not_invent_recovery_history():
    session = FakeSession(
        corporate=[job(status="ready")],
        valuation=[job(status="waiting", last_checked_at=None, last_seen_revision=None)],
    )
    assert notices.load_account_job_alerts(session, scope="fixture", checked_at=NOW) == []
