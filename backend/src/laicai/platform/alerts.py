"""Read-only task-failure projections, not an immutable notification ledger.

Only existing research/backtest facts are read. In particular, this reader does
not recover leases, enqueue work, approve sources, or replay financial accounts.
"""

import re
from collections import defaultdict
from datetime import UTC, datetime
from hashlib import sha256
from typing import Literal
from uuid import UUID

from sqlalchemy import select

from laicai.platform.models import ResearchAttempt, ResearchRun
from laicai.research.backtests.models import BacktestAttempt, BacktestDataset, BacktestRun

SOURCE_STATUSES = frozenset(
    {
        "queued",
        "running",
        "retry_wait",
        "succeeded",
        "failed",
        "missed",
        "blocked",
        "cancelled",
        "unknown",
    }
)
_FAILURE_RUNS = frozenset({"failed", "missed", "blocked"})
_FAILURE_ATTEMPTS = frozenset({"failed", "expired", "missed", "blocked", "retry_wait"})
_TERMINAL_ATTEMPTS = _FAILURE_ATTEMPTS | {"succeeded", "cancelled"}
_REGISTERED_JOB_TYPE = "registered_strategy_observation/v1"

# Unknown stored text is never returned, even if it looks like an error code.
_REASONS = {
    "WINDOW_EXPIRED": (
        "error",
        "任务已错过允许的运行窗口。",
        "检查数据与后台任务；不要补造过去的正式输出或成交。",
    ),
    "ATTEMPTS_EXHAUSTED": (
        "error",
        "任务的有限重试次数已用尽。",
        "检查输入、来源及后台日志，排除原因后再处理后续任务。",
    ),
    "LEASE_EXPIRED": (
        "warning",
        "任务执行或交付租约已过期。",
        "检查后台进程及持久化重试状态；旧任务结果不得直接生效。",
    ),
    "SOURCE_TEMPORARILY_UNAVAILABLE": (
        "warning",
        "任务需要的数据来源暂时不可用。",
        "检查来源连接和下次重试时间，不用样例数据替代真实输入。",
    ),
    "SOURCE_NOT_VERIFIED": (
        "error",
        "任务需要的来源或用途尚未通过核验。",
        "核对来源、用途和覆盖审批；连接成功不代表获得使用权限。",
    ),
    "INPUT_NOT_READY": (
        "warning",
        "任务需要的完整输入尚未就绪。",
        "检查必要数据与覆盖；超过原窗口后不可回填正式输出。",
    ),
    "INVALID_FROZEN_INPUT": (
        "error",
        "任务输入未通过冻结契约或质量检查。",
        "核对封存数据、日历及绑定关系；保留旧事实，不直接覆盖修复。",
    ),
    "RESEARCH_DISABLED": (
        "warning",
        "该品种的策略研究已停用。",
        "确认当前研究权限；既有历史保留，停用期间不产生新研究。",
    ),
    "INSTANCE_REVISION_CHANGED": (
        "warning",
        "任务绑定的策略运行状态或修订已经变化。",
        "核对策略当前状态和版本；不要把旧任务结果用于新的运行周期。",
    ),
    "FROZEN_ENVIRONMENT_UNAVAILABLE": (
        "error",
        "任务的冻结实现或运行环境不匹配。",
        "核对发布版本和依赖环境；不要通过重标旧记录绕过保护。",
    ),
    "COMPUTE_TIME_LIMIT": (
        "error",
        "后台计算超过了允许的时间上限。",
        "检查计算规模和后台资源；未完成的结果不能发布。",
    ),
    "PROCESSING_FAILED": (
        "error",
        "后台任务处理失败。",
        "检查后台日志及持久化尝试记录，确认原因后处理后续任务。",
    ),
    "TASK_FAILURE_UNKNOWN": (
        "error",
        "后台任务存在未识别的异常。",
        "检查受影响任务和服务端日志；此处不公开内部错误内容。",
    ),
}
REASON_CODES = frozenset(_REASONS)
_ALIASES = {
    "DELIVERY_LEASE_EXPIRED": "LEASE_EXPIRED",
    "PROCESSING_LEASE_EXPIRED": "LEASE_EXPIRED",
    "WORKER_LEASE_EXPIRED": "LEASE_EXPIRED",
    "CONFIRMATION_TRANSIENT_FAILURE": "SOURCE_TEMPORARILY_UNAVAILABLE",
    "CALENDAR_NOT_APPROVED": "SOURCE_NOT_VERIFIED",
    "PROVIDER_NOT_REGISTERED": "SOURCE_NOT_VERIFIED",
    "EXECUTION_DATA_NOT_APPROVED": "SOURCE_NOT_VERIFIED",
    "SOURCE_NOT_VERIFIED": "SOURCE_NOT_VERIFIED",
    "FORMAL_SNAPSHOT_REQUIRED": "INPUT_NOT_READY",
    "SNAPSHOT_NOT_SEALED": "INPUT_NOT_READY",
    "INCOMPLETE_BAR": "INPUT_NOT_READY",
    "TRADING_DAY_GAP": "INPUT_NOT_READY",
    "STRATEGY_NOT_RUNNING": "INSTANCE_REVISION_CHANGED",
    "FROZEN_STRATEGY_UNAVAILABLE": "FROZEN_ENVIRONMENT_UNAVAILABLE",
    "FROZEN_STRATEGY_MISMATCH": "FROZEN_ENVIRONMENT_UNAVAILABLE",
    "CALCULATION_FAILED": "PROCESSING_FAILED",
    **{
        code: "INVALID_FROZEN_INPUT"
        for code in (
            "FUTURE_INPUT",
            "SEALED_INPUT_MISMATCH",
            "SNAPSHOT_MEMBERSHIP_MISMATCH",
            "REGISTERED_REQUEST_INVALID",
            "REGISTERED_RELEASE_INVALID",
            "REGISTERED_CALENDAR_INVALID",
            "REGISTERED_CONFIG_INVALID",
            "REGISTERED_WINDOW_INVALID",
            "REGISTERED_WINDOW_MISMATCH",
            "REGISTERED_CONTEXT_MISMATCH",
            "REGISTERED_VALIDITY_EXPIRED",
            "DAY_ALREADY_EFFECTIVE",
            "BATCH_RUN_CONTEXT_MISMATCH",
            "REPORT_CONTEXT_MISMATCH",
            "DATASET_TIMING_MISMATCH",
            "DATASET_INTERVAL_MISMATCH",
            "CALENDAR_COVERAGE_EXPIRED",
        )
    },
}
_INSTRUMENT = re.compile(r"[A-Z][A-Z0-9_]{0,15}:[A-Za-z0-9._-]{1,47}\Z")
_RECOVERY_MESSAGE = "该任务在上述故障之后已有后续尝试成功；原故障记录仍保留。"


class AlertsInvalid(ValueError):
    """The caller must return unavailable, not an empty/all-clear projection."""

    code = "ALERTS_SOURCE_INVALID"

    def __init__(self):
        super().__init__(self.code)


def _moment(value: object, checked_at: datetime) -> datetime:
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise AlertsInvalid()
    value = value.astimezone(UTC)
    if value > checked_at:
        raise AlertsInvalid()
    return value


def _instrument(value: object, scope: str) -> str | None:
    if (
        not isinstance(value, str)
        or len(value) > 64
        or _INSTRUMENT.fullmatch(value) is None
        or value.startswith("TEST:") != (scope == "fixture")
    ):
        return None
    return value


def _reason(value: object) -> str:
    if not isinstance(value, str):
        return "TASK_FAILURE_UNKNOWN"
    return value if value in _REASONS else _ALIASES.get(value, "TASK_FAILURE_UNKNOWN")


def _attempt_clock(attempt: dict, created: datetime, updated: datetime, checked: datetime):
    queued = _moment(attempt["queued_at"], checked)
    started = _moment(attempt["started_at"], checked) if attempt["started_at"] is not None else None
    finished = (
        _moment(attempt["finished_at"], checked) if attempt["finished_at"] is not None else None
    )
    if not created <= queued <= updated:
        raise AlertsInvalid()
    if started is not None and not queued <= started <= updated:
        raise AlertsInvalid()
    if finished is not None and not (started or queued) <= finished <= updated:
        raise AlertsInvalid()
    return queued, started, finished


def _project(run: dict, attempts: list[dict], *, kind: str, scope: str, checked: datetime):
    status = run["status"]
    failures = [item for item in attempts if item["status"] in _FAILURE_ATTEMPTS]
    run_failure = status in _FAILURE_RUNS or (
        status == "retry_wait" and run["reason_code"] is not None
    )
    if not failures and not run_failure:
        return None
    try:
        object_id = str(UUID(run["id"]))
    except (ValueError, TypeError, AttributeError):
        raise AlertsInvalid() from None
    if object_id != run["id"]:
        raise AlertsInvalid()
    created = _moment(run["created_at"], checked)
    updated = _moment(run["updated_at"], checked)
    if updated < created or type(run["attempt"]) is not int or run["attempt"] < 0:
        raise AlertsInvalid()
    instrument = _instrument(run["instrument_id"], scope)
    if kind != "backtest" and instrument is None:
        raise AlertsInvalid()
    by_number = {}
    for item in attempts:
        number = item["number"]
        if type(number) is not int or not 1 <= number <= run["attempt"] or number in by_number:
            raise AlertsInvalid()
        by_number[number] = item
    faults = []
    for item in failures:
        _, _, finished = _attempt_clock(item, created, updated, checked)
        if finished is None:
            raise AlertsInvalid()
        faults.append((finished, item["number"], False, _reason(item["reason_code"])))
    if run_failure:
        # A run may have failed before any attempt was enqueued. Do not invent one.
        number = run["attempt"] if run["attempt"] in by_number else None
        faults.append((updated, number, True, _reason(run["reason_code"])))
    occurred, attempt, _, reason = max(faults, key=lambda item: (item[0], item[2], item[1] or 0))
    state, recovery = "active", None
    if status == "cancelled":
        state = "closed"
    elif status == "succeeded" and attempt is not None:
        success = by_number.get(run["attempt"])
        if success is not None and success["status"] == "succeeded":
            queued, started, finished = _attempt_clock(success, created, updated, checked)
            reliable = (
                finished is not None
                and started is not None
                and finished == updated
                and finished > occurred
                and queued >= occurred
                and success["number"] > max(item[1] or 0 for item in faults)
                and len(by_number) == run["attempt"]
            )
            # Missing/interrupted intermediate attempts never prove recovery.
            previous_end = created
            for _, previous in sorted(by_number.items()):
                if previous["number"] >= success["number"]:
                    continue
                previous_queued, _, previous_finished = _attempt_clock(
                    previous, created, updated, checked
                )
                if (
                    previous["status"] not in _TERMINAL_ATTEMPTS
                    or previous_finished is None
                    or previous_finished > queued
                    or previous_queued < previous_end
                ):
                    reliable = False
                if previous_finished is not None:
                    previous_end = previous_finished
            if reliable:
                state = "recovered"
                recovery = {
                    "occurred_at": finished,
                    "attempt": success["number"],
                    "message": _RECOVERY_MESSAGE,
                }
    severity, message, action = _REASONS[reason]
    return {
        "id": sha256(f"alerts/v1:{kind}:{object_id}".encode()).hexdigest(),
        "kind": kind,
        "object_id": object_id,
        "instrument_id": instrument,
        "occurred_at": occurred,
        "severity": severity,
        "state": state,
        "reason_code": reason,
        "message": message,
        "suggested_action": action,
        "attempt": attempt,
        "source_status": status if status in SOURCE_STATUSES else "unknown",
        "recovery": recovery,
    }


def _attempt_columns(model):
    return tuple(
        getattr(model, key)
        for key in (
            "run_id",
            "number",
            "status",
            "reason_code",
            "queued_at",
            "started_at",
            "finished_at",
        )
    )


def _run_columns(model):
    return tuple(
        getattr(model, key)
        for key in ("id", "status", "reason_code", "attempt", "created_at", "updated_at")
    )


def load_alerts(session, *, scope: Literal["real", "fixture"], checked_at: datetime) -> list[dict]:
    """Read every eligible task/attempt; route owns RR READ ONLY and pagination.

    Scope for backtests comes from the sealed dataset, never request/environment
    JSON. Columns exclude raw inputs, tokens, error text, and source payloads.
    """
    if scope not in ("real", "fixture"):
        raise AlertsInvalid()
    if (
        not isinstance(checked_at, datetime)
        or checked_at.utcoffset() is None
        or checked_at.utcoffset().total_seconds() != 0
    ):
        raise AlertsInvalid()
    statements = (
        select(
            *_run_columns(ResearchRun),
            ResearchRun.instrument_id,
            ResearchRun.request["job_type"].as_string().label("job_type"),
        ).where(ResearchRun.data_mode == scope),
        select(*_attempt_columns(ResearchAttempt))
        .join(ResearchRun, ResearchRun.id == ResearchAttempt.run_id)
        .where(ResearchRun.data_mode == scope),
        select(*_run_columns(BacktestRun), BacktestDataset.instrument_id)
        .join(BacktestDataset, BacktestDataset.id == BacktestRun.dataset_id)
        .where(BacktestDataset.data_mode == scope),
        select(*_attempt_columns(BacktestAttempt))
        .join(BacktestRun, BacktestRun.id == BacktestAttempt.run_id)
        .join(BacktestDataset, BacktestDataset.id == BacktestRun.dataset_id)
        .where(BacktestDataset.data_mode == scope),
    )
    # Also prevent autoflush if a caller mistakenly supplies a dirty Session.
    with session.no_autoflush:
        research, research_attempts, backtests, backtest_attempts = (
            [dict(row) for row in session.execute(statement).mappings()] for statement in statements
        )
    items = []
    for runs, attempts, is_backtest in (
        (research, research_attempts, False),
        (backtests, backtest_attempts, True),
    ):
        grouped = defaultdict(list)
        for item in attempts:
            grouped[item["run_id"]].append(item)
        for run in runs:
            kind = (
                "backtest"
                if is_backtest
                else (
                    "registered_observation"
                    if run["job_type"] == _REGISTERED_JOB_TYPE
                    else "market_research"
                )
            )
            item = _project(run, grouped[run["id"]], kind=kind, scope=scope, checked=checked_at)
            if item is not None:
                items.append(item)
    return sorted(items, key=lambda item: (item["occurred_at"], item["id"]), reverse=True)
