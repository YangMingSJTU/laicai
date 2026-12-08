"""Confirmation-task notices from existing facts; never replay or alter an account.

Waiting for evidence is separate from execution failures. A successful attempt
only resolves the task incident: it does not prove a fill or released money.
Hidden benchmark tasks are attributed to their immutable visible strategy pair.
"""

import re
from collections import defaultdict
from datetime import UTC, datetime
from hashlib import sha256
from typing import Literal
from uuid import UUID

from sqlalchemy import and_, select
from sqlalchemy.orm import aliased

from laicai.execution import subjects
from laicai.execution.benchmark_models import SimulationBenchmarkPair
from laicai.execution.models import (
    SimulationAccount,
    SimulationConfirmationAttempt,
    SimulationConfirmationRun,
    SimulationFact,
)
from laicai.platform import alerts
from laicai.platform.financial_alert_subjects import require_catalog

RUN_STATUSES = frozenset(
    {"waiting", "queued", "running", "retry_wait", "waiting_evidence", "succeeded", "failed"}
)
ATTEMPT_STATUSES = frozenset(
    {"queued", "running", "waiting_evidence", "succeeded", "failed", "expired"}
)
FAILURES = frozenset({"failed", "expired"})
TERMINAL = FAILURES | {"waiting_evidence"}
_HASH = re.compile(r"[0-9a-f]{64}\Z")
_MESSAGES = {
    "WINDOW_EXPIRED": "订单确认任务已错过允许的处理窗口。",
    "ATTEMPTS_EXHAUSTED": "订单确认任务的有限重试次数已用尽。",
    "LEASE_EXPIRED": "订单确认任务已有持久化的尝试过期记录。",
    "SOURCE_TEMPORARILY_UNAVAILABLE": "订单确认任务需要的来源暂时不可用。",
    "SOURCE_NOT_VERIFIED": "订单确认任务需要的来源或用途尚未通过核验。",
    "INPUT_NOT_READY": "订单确认任务需要的完整输入尚未就绪。",
    "INVALID_FROZEN_INPUT": "订单确认任务未通过冻结输入检查。",
    "RESEARCH_DISABLED": "订单确认任务所依赖的研究能力已停用。",
    "INSTANCE_REVISION_CHANGED": "订单确认任务绑定的运行状态或修订发生变化。",
    "FROZEN_ENVIRONMENT_UNAVAILABLE": "订单确认任务的冻结运行环境不匹配。",
    "COMPUTE_TIME_LIMIT": "订单确认任务超过允许的处理时限。",
    "PROCESSING_FAILED": "订单确认任务处理失败。",
    "TASK_FAILURE_UNKNOWN": "订单确认任务存在未识别的执行异常。",
}
_ACTION = "核对原订单、确认任务及批准证据；本提醒不判定订单是否成交或资金是否释放。"
_RECOVERY = "该确认任务在故障后已有后续成功尝试；这不代表订单全部成交或资金已释放。"
_CONTEXT = (
    "account_id",
    "account_role",
    "data_mode",
    "instrument_id",
    "currency",
    "pair_id",
    "pair_strategy_account_id",
    "pair_benchmark_account_id",
    "owner_id",
    "owner_role",
    "owner_data_mode",
    "owner_instrument_id",
    "owner_currency",
    "submit_fact_id",
    "submit_id",
    "submit_account_id",
    "submit_operation",
)


class ConfirmationScopeRejected(ValueError):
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


def _planned(value):
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise alerts.AlertsInvalid()
    return value.astimezone(UTC)


def _visible_account(run, *, scope):
    account_id = _uuid(run["account_id"])
    instrument = alerts._instrument(run["instrument_id"], scope)
    if (
        run["data_mode"] != scope
        or instrument is None
        or (type(run["currency"]) is not str or not run["currency"])
    ):
        raise alerts.AlertsInvalid()
    if run["account_role"] == "strategy":
        owner = account_id
    elif run["account_role"] == "benchmark":
        _hash(run["pair_id"])
        owner = _uuid(run["owner_id"])
        if (
            run["pair_strategy_account_id"] != owner
            or run["pair_benchmark_account_id"] != account_id
            or owner == account_id
            or run["owner_role"] != "strategy"
            or run["owner_data_mode"] != scope
            or run["owner_instrument_id"] != instrument
            or run["owner_currency"] != run["currency"]
        ):
            raise alerts.AlertsInvalid()
    else:
        raise alerts.AlertsInvalid()
    if (
        _hash(run["submit_fact_id"]) != _hash(run["submit_id"])
        or run["submit_account_id"] != account_id
        or run["submit_operation"] != "submit"
    ):
        raise alerts.AlertsInvalid()
    return owner, instrument


def _has_notice(run, attempts):
    return run["status"] in {"failed", "waiting_evidence"} or any(
        item["status"] in FAILURES for item in attempts
    )


def _project(run, attempts, *, scope, checked_at):
    failures = [item for item in attempts if item["status"] in FAILURES]
    if not _has_notice(run, attempts):
        return None
    object_id = _uuid(run["id"])
    owner, instrument = _visible_account(run, scope=scope)
    order = _hash(run["order_id"])
    created = alerts._moment(run["created_at"], checked_at)
    updated = alerts._moment(run["updated_at"], checked_at)
    due = alerts._moment(run["due_at"], checked_at)
    status, number = run["status"], run["attempt"]
    if (
        status not in RUN_STATUSES
        or type(number) is not int
        or number < 0
        or not (created <= due <= updated)
    ):
        raise alerts.AlertsInvalid()
    next_attempt = None
    if status in {"waiting", "retry_wait", "waiting_evidence"}:
        next_attempt = _planned(run["next_attempt_at"])
        if next_attempt < updated or (status == "waiting" and next_attempt != due):
            raise alerts.AlertsInvalid()
    elif run["next_attempt_at"] is not None:
        raise alerts.AlertsInvalid()
    by_number, clocks = {}, {}
    for item in attempts:
        attempt_number = item["number"]
        if (
            item["run_id"] != object_id
            or type(attempt_number) is not int
            or not 1 <= attempt_number <= number
            or attempt_number in by_number
            or item["status"] not in ATTEMPT_STATUSES
            or any(item[field] != run[field] for field in _CONTEXT)
        ):
            raise alerts.AlertsInvalid()
        _visible_account(item, scope=scope)
        clock = alerts._attempt_clock(item, created, updated, checked_at)
        if clock[0] < due:
            raise alerts.AlertsInvalid()
        by_number[attempt_number], clocks[attempt_number] = item, clock
    # Success ends confirmation scheduling. A later attempt after an already
    # successful receipt is contradictory, not an incomplete recovery proof.
    if any(
        prior_number < number and prior["status"] == "succeeded"
        for prior_number, prior in by_number.items()
    ):
        raise alerts.AlertsInvalid()
    highest = by_number.get(number)
    state, recovery = "active", None
    if not failures and status == "waiting_evidence":
        if (
            highest is None
            or highest["status"] != "waiting_evidence"
            or (clocks[number][1] is None or clocks[number][2] != updated)
        ):
            raise alerts.AlertsInvalid()
        state, reason, occurred, failed_attempt = (
            "waiting",
            "CONFIRMATION_WAITING_EVIDENCE",
            updated,
            number,
        )
        severity = "info"
        message = "订单确认正在等待必要证据。"
        action = "查看原订单及证据覆盖；等待不是执行失败，也不是确定零成交。"
    else:
        faults = []
        for item in failures:
            finished = clocks[item["number"]][2]
            if finished is None:
                raise alerts.AlertsInvalid()
            faults.append((finished, item["number"], False, alerts._reason(item["reason_code"])))
        if status == "failed":
            faults.append(
                (
                    updated,
                    number if highest is not None else None,
                    True,
                    alerts._reason(run["reason_code"]),
                )
            )
        if not faults:
            return None
        occurred, failed_attempt, _, reason = max(
            faults,
            key=lambda fault: (fault[0], fault[2], fault[1] or 0),
        )
        if occurred < due:
            raise alerts.AlertsInvalid()
        if status == "succeeded" and highest is not None and highest["status"] == "succeeded":
            queued, started, finished = clocks[number]
            reliable = (
                finished is not None
                and started is not None
                and finished == updated
                and finished > occurred
                and queued >= occurred
                and number > max(fault[1] or 0 for fault in faults)
                and len(by_number) == number
            )
            previous_end = created
            for prior_number, prior in sorted(by_number.items()):
                if prior_number >= number:
                    continue
                prior_queued, prior_started, prior_finished = clocks[prior_number]
                if (
                    prior["status"] not in TERMINAL
                    or prior_finished is None
                    or prior_queued < previous_end
                    or prior_finished > queued
                    or (prior["status"] == "waiting_evidence" and prior_started is None)
                ):
                    reliable = False
                if prior_finished is not None:
                    previous_end = prior_finished
            if reliable:
                state = "recovered"
                recovery = {"occurred_at": finished, "attempt": number, "message": _RECOVERY}
        severity = alerts._REASONS[reason][0]
        message, action = _MESSAGES[reason], _ACTION
    return {
        "id": sha256(f"alerts/v1:order_confirmation:{object_id}".encode()).hexdigest(),
        "kind": "order_confirmation",
        "object_id": object_id,
        "instrument_id": instrument,
        "occurred_at": occurred,
        "severity": severity,
        "state": state,
        "reason_code": reason,
        "message": message,
        "suggested_action": action,
        "attempt": failed_attempt,
        "source_status": status,
        "recovery": recovery,
        "confirmation": {
            "account_id": owner,
            "account_role": run["account_role"],
            "order_id": order,
            "due_at": due,
            "next_attempt_at": next_attempt,
        },
    }


def _context_columns(owner):
    return (
        SimulationAccount.id.label("account_id"),
        SimulationAccount.role.label("account_role"),
        SimulationAccount.data_mode,
        SimulationAccount.instrument_id,
        SimulationAccount.currency,
        SimulationBenchmarkPair.id.label("pair_id"),
        SimulationBenchmarkPair.strategy_account_id.label("pair_strategy_account_id"),
        SimulationBenchmarkPair.benchmark_account_id.label("pair_benchmark_account_id"),
        owner.id.label("owner_id"),
        owner.role.label("owner_role"),
        owner.data_mode.label("owner_data_mode"),
        owner.instrument_id.label("owner_instrument_id"),
        owner.currency.label("owner_currency"),
        SimulationConfirmationRun.submit_fact_id,
        SimulationFact.id.label("submit_id"),
        SimulationFact.account_id.label("submit_account_id"),
        SimulationFact.operation.label("submit_operation"),
    )


def _join_context(statement, owner, scope):
    # Pair/fact/owner are deliberately LEFT JOINed: a broken relation must not
    # turn an existing incident into a misleading empty/all-clear result.
    return (
        statement.join(
            SimulationAccount, SimulationAccount.id == SimulationConfirmationRun.account_id
        )
        .outerjoin(
            SimulationBenchmarkPair,
            and_(
                SimulationAccount.role == "benchmark",
                SimulationBenchmarkPair.benchmark_account_id == SimulationAccount.id,
            ),
        )
        .outerjoin(owner, owner.id == SimulationBenchmarkPair.strategy_account_id)
        .outerjoin(SimulationFact, SimulationFact.id == SimulationConfirmationRun.submit_fact_id)
        .where(SimulationAccount.data_mode == scope)
    )


def load_confirmation_alerts(session, *, scope: Literal["real", "fixture"], checked_at: datetime):
    if (
        scope not in ("real", "fixture")
        or not isinstance(checked_at, datetime)
        or (checked_at.utcoffset() is None or checked_at.utcoffset().total_seconds() != 0)
    ):
        raise alerts.AlertsInvalid()
    with session.no_autoflush:
        try:
            subjects.require_database(session, scope)
        except subjects.SubjectRejected:
            if scope == "fixture":
                raise ConfirmationScopeRejected() from None
            raise alerts.AlertsInvalid() from None
        owner = aliased(SimulationAccount, name="confirmation_visible_owner")
        run_columns = tuple(
            getattr(SimulationConfirmationRun, name)
            for name in (
                "id",
                "order_id",
                "due_at",
                "status",
                "attempt",
                "reason_code",
                "next_attempt_at",
                "created_at",
                "updated_at",
            )
        )
        attempt_columns = alerts._attempt_columns(SimulationConfirmationAttempt)
        statements = (
            _join_context(
                select(*run_columns, *_context_columns(owner)).select_from(
                    SimulationConfirmationRun
                ),
                owner,
                scope,
            ),
            _join_context(
                select(*attempt_columns, *_context_columns(owner))
                .select_from(SimulationConfirmationAttempt)
                .join(
                    SimulationConfirmationRun,
                    SimulationConfirmationRun.id == SimulationConfirmationAttempt.run_id,
                ),
                owner,
                scope,
            ),
        )
        runs, attempts = (
            [dict(row) for row in session.execute(statement).mappings()] for statement in statements
        )
    grouped, run_counts = defaultdict(list), defaultdict(int)
    for run in runs:
        run_counts[run["id"]] += 1
    for item in attempts:
        if item["run_id"] not in run_counts:
            raise alerts.AlertsInvalid()
        grouped[item["run_id"]].append(item)
    result, expected = [], []
    for run in runs:
        history = grouped[run["id"]]
        if _has_notice(run, history) and run_counts[run["id"]] != 1:
            raise alerts.AlertsInvalid()
        item = _project(run, history, scope=scope, checked_at=checked_at)
        if item is not None:
            result.append(item)
            expected.append((run["instrument_id"], run["currency"]))
    with session.no_autoflush:
        require_catalog(session, scope, expected)
    return sorted(result, key=lambda item: (item["occurred_at"], item["id"]), reverse=True)
