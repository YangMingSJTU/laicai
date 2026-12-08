"""Original decision-window diagnostics, not attempts or a consumption ledger.

Window bindings are immutable; status and diagnostic columns can be overwritten.
Retain persisted old missed windows, without inventing recovery or cancellation.
A deadline-derived notice keeps the original stored status and is not a missed
fact. The caller owns the shared REPEATABLE READ READ ONLY transaction.
"""

import re
from collections import Counter
from datetime import UTC, datetime
from hashlib import sha256
from typing import Literal
from uuid import UUID

from sqlalchemy import or_, select

from laicai.execution import replay, subjects
from laicai.execution.models import SimulationAccount, SimulationDecisionWindow, SimulationFact
from laicai.platform import alerts
from laicai.platform.financial_alert_subjects import require_catalog
from laicai.research.strategies.models import StrategyRelease

_HASH = re.compile(r"[0-9a-f]{64}\Z")
_ACTIVE = frozenset({"waiting", "waiting_input", "blocked"})
_TERMINAL = frozenset({"submitted", "no_trade", "missed"})
_STATUSES = _ACTIVE | _TERMINAL | {"superseded"}
_NO_TRADE = frozenset({"TARGET_ALREADY_MET", "CASH_RESERVE_LIMIT", "BELOW_LOT_SIZE"})
_NEXT = "NEXT_COVERAGE_MISSING"
_WAITING = {
    ("waiting_input", "REGISTERED_FORMAL_OBSERVATION_REQUIRED"): "等待本发布当日有效正式观察",
    ("blocked", "ACTIVE_ORDER_REQUIRES_CONFIRMATION"): "原订单尚待确认",
    ("blocked", "RESUME_EVIDENCE_MISSING"): "执行证据尚未齐备",
    ("blocked", "RESUME_EVIDENCE_EXPIRED"): "执行证据已过有效期",
    ("blocked", "RESUME_HISTORY_INSUFFICIENT"): "必要历史样本不足",
    ("blocked", "RESUME_EXECUTION_COVERAGE_INCOMPLETE"): "原执行机会覆盖不足",
}
WAIT_PAIRS = frozenset(_WAITING)
_CAUSES = {
    "REGISTERED_FORMAL_OBSERVATION_REQUIRED": "注册观察未通过正式有效性校验",
    "ACTIVE_ORDER_REQUIRES_CONFIRMATION": "原订单尚待确认",
    "RESUME_EVIDENCE_MISSING": "执行证据尚未齐备",
    "RESUME_EVIDENCE_EXPIRED": "执行证据已过有效期",
    "RESUME_HISTORY_INSUFFICIENT": "必要历史样本不足",
    "RESUME_EXECUTION_COVERAGE_INCOMPLETE": "原执行机会覆盖不足",
    "RESUME_READINESS_BLOCKED": "执行就绪检查未通过",
    "RESUME_ACCOUNT_UNSETTLED": "账户尚有未结事项",
    "RESUME_CORPORATE_ACTION_UNACCOUNTED": "公司行动未完成必要核算",
    "RESUME_PROVIDER_UNAVAILABLE": "执行证据来源读取失败",
    "RESUME_PROVIDER_STORAGE_UNAVAILABLE": "执行证据存储暂不可用",
    "RESUME_PROVIDER_INPUT_INVALID": "执行证据输入未通过校验",
    "RESUME_PROVIDER_IDENTITY_MISMATCH": "执行证据身份不一致",
    "RESUME_RULES_CHANGED": "执行规则与冻结规则不一致",
    "REGISTERED_SNAPSHOT_NOT_FOUND": "注册观察封存依据缺失",
    "REGISTERED_SEALED_INPUT_MISSING": "注册观察封存依据缺失",
    "REGISTERED_RELEASE_MISMATCH": "注册观察与账户发布绑定不一致",
    "REGISTERED_SNAPSHOT_MEMBERSHIP_MISMATCH": "注册观察样本成员校验失败",
    "REGISTERED_RESULT_MISMATCH": "注册观察输出一致性校验失败",
    "REGISTERED_PUBLICATION_REQUIRED": "注册观察原发布证明未通过校验",
    "REGISTERED_PUBLICATION_MISMATCH": "注册观察原发布证明未通过校验",
    "REGISTERED_PUBLICATION_OR_TIME_MISMATCH": "注册观察原发布证明与时序未通过校验",
    "DECISION_WINDOW_BINDING_INVALID": "决策窗口绑定不一致",
    "DECISION_CONSUMPTION_WINDOW_MISMATCH": "决策消费与原窗口绑定不一致",
    "ACTION_PRICE_UNIT_MISMATCH": "参考价格份额口径不一致",
    "ACTION_PRICE_TIME_MISMATCH": "参考价格时点与公司行动不一致",
}
_ACTION = (
    "核对原窗口、注册观察、批准证据及账户；不要补做过期信号或改换原执行机会。"
    "本项不证明下单、成交、资金释放或历史恢复；计划不代表后台在线。"
)


class DecisionWindowScopeRejected(ValueError):
    code = "ALERTS_FIXTURE_ISOLATION_REQUIRED"

    def __init__(self):
        super().__init__(self.code)


def _uuid(value):
    try:
        canonical = str(UUID(value))
    except (ValueError, TypeError, AttributeError):
        raise alerts.AlertsInvalid() from None
    if canonical != value:
        raise alerts.AlertsInvalid()
    return value


def _hash(value):
    if type(value) is not str or _HASH.fullmatch(value) is None:
        raise alerts.AlertsInvalid()
    return value


def _time(value):
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise alerts.AlertsInvalid()
    return value.astimezone(UTC)


def _binding(row, *, scope, checked_at):
    account = _uuid(row["account_id"])
    release = _uuid(row["release_id"])
    window = _hash(row["id"])
    epoch = _hash(row["resume_fact_id"])
    instrument = alerts._instrument(row["instrument_id"], scope)
    published = alerts._moment(row["release_published_at"], checked_at)
    account_created = alerts._moment(row["account_created_at"], checked_at)
    resumed = alerts._moment(row["resume_processed_at"], checked_at)
    created = alerts._moment(row["created_at"], checked_at)
    times = {
        name: _time(row[name])
        for name in (
            "decision_close",
            "window_start",
            "window_end",
            "opens_at",
            "execution_closes_at",
        )
    }
    if (
        row["actual_account_id"] != account
        or row["account_role"] != "strategy"
        or row["data_mode"] != scope
        or instrument is None
        or row["account_release_id"] != release
        or row["stored_release_id"] != release
        or row["resume_id"] != epoch
        or row["resume_account_id"] != account
        or row["resume_operation"] != "resume"
        or not (
            published
            <= account_created
            <= resumed
            <= created
            < times["decision_close"]
            <= times["window_start"]
            < times["window_end"]
            <= times["opens_at"]
            < times["execution_closes_at"]
        )
        or window
        != replay.digest(
            {"account_id": account, "epoch": epoch, "decision_close": times["decision_close"]}
        )
    ):
        raise alerts.AlertsInvalid()
    return account, release, window, epoch, instrument, created, times


def _diagnostic(row, times, *, created, checked_at):
    status = row["status"]
    last = row["last_checked_at"]
    if last is not None:
        last = alerts._moment(last, checked_at)
        if last < created:
            raise alerts.AlertsInvalid()
    planned = _time(row["next_check_at"]) if row["next_check_at"] is not None else None
    if status in _ACTIVE:
        if planned is None or planned > times["window_end"] or row["order_id"] is not None:
            raise alerts.AlertsInvalid()
        if status == "waiting":
            if (
                planned != times["window_start"]
                or last is not None
                or row["reason_code"] is not None
            ):
                raise alerts.AlertsInvalid()
        elif last is None or planned <= last:
            raise alerts.AlertsInvalid()
        if last is not None and last >= times["window_end"]:
            # The writer ends these states at the exclusive deadline. Do not
            # disguise an impossible post-deadline check as merely unprocessed.
            raise alerts.AlertsInvalid()
    else:
        if planned is not None or last is None or last < times["window_start"]:
            raise alerts.AlertsInvalid()
        if status == "submitted":
            _hash(row["order_id"])
            if row["reason_code"] is not None or last >= times["window_end"]:
                raise alerts.AlertsInvalid()
        elif row["order_id"] is not None:
            raise alerts.AlertsInvalid()
        if status == "no_trade" and (
            type(row["reason_code"]) is not str
            or row["reason_code"] not in _NO_TRADE
            or last >= times["window_end"]
        ):
            raise alerts.AlertsInvalid()
        if (
            status == "missed"
            and row["reason_code"] in ("WINDOW_EXPIRED", "DECISION_WINDOW_EXPIRED")
            and last < times["window_end"]
        ):
            raise alerts.AlertsInvalid()
    return last, planned


def _project(row, *, scope, checked_at):
    status = row["status"]
    # coverage_missing is in the old DDL enum but has no current producer. The
    # real successor gap is a separate diagnostic, never a replacement outcome.
    if type(status) is not str or status not in _STATUSES:
        raise alerts.AlertsInvalid()
    successor = row["successor_reason_code"]
    if successor not in (None, _NEXT) or (successor is not None and status not in _TERMINAL):
        raise alerts.AlertsInvalid()
    if status == "superseded" or (status in {"submitted", "no_trade"} and successor is None):
        return None
    account, release, window, epoch, instrument, created, times = _binding(
        row, scope=scope, checked_at=checked_at
    )
    last, planned = _diagnostic(row, times, created=created, checked_at=checked_at)
    action = _ACTION
    if status in _ACTIVE and checked_at >= times["window_end"]:
        state, severity, code, occurred = (
            "active",
            "warning",
            "DECISION_WINDOW_OVERDUE",
            times["window_end"],
        )
        message = "原决策窗口已结束，尚无持久化终态检查更新；这是派生提示，不是已记录的错过。"
    elif status == "waiting":
        return None
    elif status == "missed":
        state, severity, code, occurred = "active", "error", "DECISION_WINDOW_MISSED", last
        message = "原决策窗口登记为历史错过，不能补做为过去的正式执行。"
        action += "统计包含需核对的历史错过，不表示该窗口当前可重试，也不是未读数。"
    elif status in {"submitted", "no_trade"}:
        state, severity, code, occurred = (
            "active",
            "warning",
            "DECISION_NEXT_COVERAGE_MISSING",
            last,
        )
        message = "原窗口该次推进因日历覆盖不足未能登记后续窗口，原结果保留。"
        action += "所列时点仅为原结果的检查参考，不是后继覆盖缺口的独立发现时间。"
    else:
        raw_reason = row["reason_code"]
        dependency = _WAITING.get((status, raw_reason)) if type(raw_reason) is str else None
        occurred = last
        if dependency is not None:
            state, severity, code = "waiting", "info", "DECISION_WAITING_INPUT"
            message = f"最近检查：原决策窗口正在等待输入，{dependency}。"
        else:
            state, severity, code = "active", "error", "DECISION_CHECK_BLOCKED"
            cause = _CAUSES.get(raw_reason) if type(raw_reason) is str else None
            message = (
                f"最近检查：原决策窗口检查受阻，{cause}。"
                if cause
                else "最近检查：原决策窗口检查受阻。"
            )
    if status == "missed" and successor is not None:
        action += "原窗口该次推进同时登记后继日历覆盖不足；保留一个历史错过提醒，不重复计数。"
    return {
        "id": sha256(f"alerts/v1:decision_window:{window}".encode()).hexdigest(),
        "kind": "decision_window",
        "object_id": account,
        "instrument_id": instrument,
        "occurred_at": occurred,
        "severity": severity,
        "state": state,
        "reason_code": code,
        "message": message,
        "suggested_action": action,
        "source_status": status,
        "attempt": None,
        "recovery": None,
        "confirmation": None,
        "account_job": None,
        "comparison_job": None,
        "prediction": None,
        "decision_window": {
            "account_id": account,
            "window_id": window,
            "resume_fact_id": epoch,
            "release_id": release,
            **times,
            "last_checked_at": last,
            "next_check_at": planned,
            "successor_missing": successor is not None,
        },
    }


def _statement(scope):
    window, account, release, fact = (
        SimulationDecisionWindow,
        SimulationAccount,
        StrategyRelease,
        SimulationFact,
    )
    return (
        select(
            *(
                getattr(window, name)
                for name in (
                    "id",
                    "account_id",
                    "resume_fact_id",
                    "release_id",
                    "decision_close",
                    "window_start",
                    "window_end",
                    "opens_at",
                    "execution_closes_at",
                    "created_at",
                    "status",
                    "next_check_at",
                    "last_checked_at",
                    "reason_code",
                    "successor_reason_code",
                    "order_id",
                )
            ),
            account.id.label("actual_account_id"),
            account.role.label("account_role"),
            account.data_mode,
            account.instrument_id,
            account.currency,
            account.release_id.label("account_release_id"),
            account.created_at.label("account_created_at"),
            release.id.label("stored_release_id"),
            release.published_at.label("release_published_at"),
            fact.id.label("resume_id"),
            fact.account_id.label("resume_account_id"),
            fact.operation.label("resume_operation"),
            fact.processed_at.label("resume_processed_at"),
        )
        .select_from(window)
        .outerjoin(account, account.id == window.account_id)
        .outerjoin(release, release.id == window.release_id)
        .outerjoin(fact, fact.id == window.resume_fact_id)
        .where(or_(account.data_mode == scope, account.id.is_(None)))
    )


def load_decision_window_alerts(
    session, *, scope: Literal["real", "fixture"], checked_at: datetime
) -> list[dict]:
    if (
        scope not in ("real", "fixture")
        or not isinstance(checked_at, datetime)
        or checked_at.utcoffset() is None
        or checked_at.utcoffset().total_seconds() != 0
    ):
        raise alerts.AlertsInvalid()
    with session.no_autoflush:
        try:
            subjects.require_database(session, scope)
        except subjects.SubjectRejected:
            if scope == "fixture":
                raise DecisionWindowScopeRejected() from None
            raise alerts.AlertsInvalid() from None
        rows = [dict(row) for row in session.execute(_statement(scope)).mappings()]
    counts = Counter(row["id"] for row in rows)
    result, expected = [], []
    for row in rows:
        item = _project(row, scope=scope, checked_at=checked_at)
        if item is not None:
            if counts[row["id"]] != 1:
                raise alerts.AlertsInvalid()
            result.append(item)
            expected.append((row["instrument_id"], row["currency"]))
    with session.no_autoflush:
        require_catalog(session, scope, expected)
    return sorted(result, key=lambda item: (item["occurred_at"], item["id"]), reverse=True)
