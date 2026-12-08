"""Current company-action/valuation checks, never a financial or incident ledger.

These jobs overwrite a single cursor per account. Their latest check can explain
current waiting/blocking, but cannot prove the first failure or any recovery.
The caller owns the shared REPEATABLE READ READ ONLY transaction and pagination.
"""

import re
from collections import Counter
from datetime import UTC, datetime
from hashlib import sha256
from typing import Literal
from uuid import UUID

from sqlalchemy import and_, select
from sqlalchemy.orm import aliased

from laicai.execution import subjects
from laicai.execution.benchmark_models import SimulationBenchmarkPair
from laicai.execution.corporate_models import CorporateActionJob
from laicai.execution.models import SimulationAccount
from laicai.execution.valuation_models import SimulationValuationJob
from laicai.platform import alerts
from laicai.platform.financial_alert_subjects import require_catalog

# Copy the reviewed input-dependency vocabulary rather than importing a frozen
# scheduler. Provider transport/storage failures are deliberately NOT normal wait.
_CORPORATE_INPUTS = {
    "CORPORATE_EVIDENCE_MISSING": "公司行动证据尚未齐备",
    "CORPORATE_APPROVAL_EXPIRED": "公司行动证据审批已过期",
    "ACTION_FINALIZATION_APPROVAL_EXPIRED": "行动最终条款审批已过期",
    "ACTION_FINALIZATION_NOT_APPROVED": "行动最终条款尚未获批",
    "SOURCE_NOT_APPROVED": "公司行动来源尚未获批",
    "APPROVAL_NOT_YET_AVAILABLE": "公司行动审批尚未到可用时点",
    "APPROVAL_WINDOW_INCOMPLETE": "公司行动审批覆盖窗口不完整",
    "EVIDENCE_STALE": "公司行动证据已过期",
    "COVERAGE_UNPROVEN": "公司行动覆盖尚未证明",
    "COVERAGE_INCOMPLETE": "公司行动覆盖尚不完整",
    "ACTION_ORDER_UNSETTLED": "行动关联订单尚未结清",
    "ACTION_PAYMENT_UNCONFIRMED": "派息支付确认尚未齐备",
    "ACTION_EXECUTION_UNRESOLVED": "行动关联执行尚未解决",
}
_VALUATION_INPUTS = {
    "VALUATION_EVIDENCE_MISSING": "估值证据尚未齐备",
    "VALUATION_CALENDAR_UNAPPROVED": "估值日历尚未通过核验",
    "VALUATION_MARKET_UNAPPROVED": "估值行情尚未通过核验",
    "VALUATION_ACTIONS_UNAPPROVED": "估值公司行动证据尚未通过核验",
    "EXECUTION_UNRESOLVED": "估值关联执行尚未解决",
    "PRICE_MISSING": "估值价格尚未齐备",
    "PRICE_STALE": "估值价格已过期",
    "ACTION_COVERAGE_MISSING": "估值所需公司行动覆盖缺失",
    "ACTION_COVERAGE_INCOMPLETE": "估值所需公司行动覆盖不完整",
    "CORPORATE_ACTION_UNACCOUNTED": "估值所需公司行动尚未入账",
}
# Only source-defined codes get specific public explanations. Never interpolate
# stored diagnostic text, even when it resembles a known code or private URL.
_CORPORATE_ERRORS = {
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
_VALUATION_ERRORS = {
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
CORPORATE_WAIT_CODES = frozenset(_CORPORATE_INPUTS)
VALUATION_WAIT_CODES = frozenset(_VALUATION_INPUTS)
_CURRENCY = re.compile(r"[A-Z]{3,8}\Z")
_HASH = re.compile(r"[0-9a-f]{64}\Z")
_STATUSES = {
    "corporate_action": frozenset({"waiting", "ready", "blocked"}),
    "account_valuation": frozenset({"waiting", "ready", "incomplete", "blocked"}),
}


class AccountJobsScopeRejected(ValueError):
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


def _visible_account(row, *, scope):
    actual = _uuid(row["account_id"])
    instrument = alerts._instrument(row["instrument_id"], scope)
    if (
        row["job_account_id"] != actual
        or row["data_mode"] != scope
        or instrument is None
        or type(row["currency"]) is not str
        or _CURRENCY.fullmatch(row["currency"]) is None
    ):
        raise alerts.AlertsInvalid()
    if row["account_role"] == "strategy":
        owner = actual
    elif row["account_role"] == "benchmark":
        owner = _uuid(row["owner_id"])
        if (
            type(row["pair_id"]) is not str
            or _HASH.fullmatch(row["pair_id"]) is None
            or row["pair_strategy_account_id"] != owner
            or row["pair_benchmark_account_id"] != actual
            or owner == actual
            or row["owner_role"] != "strategy"
            or row["owner_data_mode"] != scope
            or row["owner_instrument_id"] != instrument
            or row["owner_currency"] != row["currency"]
        ):
            raise alerts.AlertsInvalid()
    else:
        raise alerts.AlertsInvalid()
    return actual, owner, instrument


def _project(row, *, kind, scope, checked_at):
    if kind not in _STATUSES or row["status"] not in _STATUSES[kind]:
        raise alerts.AlertsInvalid()
    if row["status"] in {"waiting", "ready"}:
        # Ordinary scheduling and a never-checked initial cursor are not faults.
        # A ready cursor also cannot reconstruct an overwritten older incident.
        return None
    actual, owner, instrument = _visible_account(row, scope=scope)
    created = alerts._moment(row["account_created_at"], checked_at)
    occurred = alerts._moment(row["last_checked_at"], checked_at)
    planned = row["next_check_at"]
    current, seen = row["current_revision"], row["last_seen_revision"]
    if (
        type(current) is not int
        or type(seen) is not int
        or not 0 <= seen <= current
        or occurred < created
        or not isinstance(planned, datetime)
        or planned.utcoffset() is None
    ):
        raise alerts.AlertsInvalid()
    planned = planned.astimezone(UTC)
    if planned <= occurred:
        raise alerts.AlertsInvalid()
    inputs = _CORPORATE_INPUTS if kind == "corporate_action" else _VALUATION_INPUTS
    raw_reason = row["reason_code"]
    dependency = inputs.get(raw_reason) if type(raw_reason) is str else None
    label = "公司行动" if kind == "corporate_action" else "账户估值"
    if dependency is not None:
        state, severity, reason = "waiting", "info", "ACCOUNT_JOB_WAITING_INPUT"
        message = f"最近检查：{label}正在等待输入，{dependency}。"
        action = (
            "核对所列证据、覆盖或审批及原账户；计划重查不代表后台在线。"
            "本项仅为最近检查状态，不是历史恢复记录。"
        )
    else:
        state, severity, reason = "active", "error", "ACCOUNT_JOB_BLOCKED"
        errors = _CORPORATE_ERRORS if kind == "corporate_action" else _VALUATION_ERRORS
        cause = errors.get(raw_reason) if type(raw_reason) is str else None
        message = (
            f"最近检查：{label}处理受到阻断，{cause}。"
            if cause is not None
            else f"最近检查：{label}处理受到阻断。"
        )
        action = (
            "核对账户、输入完整性及服务端诊断，保留原业务事实；"
            "此处不公开内部诊断原文，也不根据覆盖行推断历史恢复。"
        )
    if kind == "account_valuation":
        action += "不完整或受阻估值不能当作零价格、零收益或最新完整净值。"
    else:
        action += "等待或阻断不代表派息到账、持仓已调整或资金已释放。"
    return {
        "id": sha256(f"alerts/v1:{kind}:{actual}".encode()).hexdigest(),
        "kind": kind,
        "object_id": owner,
        "instrument_id": instrument,
        "occurred_at": occurred,
        "severity": severity,
        "state": state,
        "reason_code": reason,
        "message": message,
        "suggested_action": action,
        "attempt": None,
        "source_status": row["status"],
        "recovery": None,
        "confirmation": None,
        "account_job": {
            "account_id": owner,
            "account_role": row["account_role"],
            "currency": row["currency"],
            "current_revision": current,
            "last_seen_revision": seen,
            "next_check_at": planned,
        },
    }


def _statement(model, owner, scope):
    # Only current cursor scalars and identity/head columns are selected. Pair
    # joins must stay LEFT: a broken benchmark relation must fail unavailable,
    # not disappear from the candidate list and suggest everything is clear.
    return (
        select(
            model.account_id.label("job_account_id"),
            model.last_seen_revision,
            model.last_checked_at,
            model.next_check_at,
            model.status,
            model.reason_code,
            SimulationAccount.id.label("account_id"),
            SimulationAccount.role.label("account_role"),
            SimulationAccount.data_mode,
            SimulationAccount.instrument_id,
            SimulationAccount.currency,
            SimulationAccount.revision.label("current_revision"),
            SimulationAccount.created_at.label("account_created_at"),
            SimulationBenchmarkPair.id.label("pair_id"),
            SimulationBenchmarkPair.strategy_account_id.label("pair_strategy_account_id"),
            SimulationBenchmarkPair.benchmark_account_id.label("pair_benchmark_account_id"),
            owner.id.label("owner_id"),
            owner.role.label("owner_role"),
            owner.data_mode.label("owner_data_mode"),
            owner.instrument_id.label("owner_instrument_id"),
            owner.currency.label("owner_currency"),
        )
        .select_from(model)
        .join(SimulationAccount, SimulationAccount.id == model.account_id)
        .outerjoin(
            SimulationBenchmarkPair,
            and_(
                SimulationAccount.role == "benchmark",
                SimulationBenchmarkPair.benchmark_account_id == SimulationAccount.id,
            ),
        )
        .outerjoin(owner, owner.id == SimulationBenchmarkPair.strategy_account_id)
        .where(SimulationAccount.data_mode == scope)
    )


def load_account_job_alerts(
    session, *, scope: Literal["real", "fixture"], checked_at: datetime
) -> list[dict]:
    """Two task SELECTs plus one candidate catalog batch in the shared snapshot."""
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
                raise AccountJobsScopeRejected() from None
            raise alerts.AlertsInvalid() from None
        owner = aliased(SimulationAccount, name="account_job_visible_owner")
        batches = [
            [dict(row) for row in session.execute(_statement(model, owner, scope)).mappings()]
            for model in (CorporateActionJob, SimulationValuationJob)
        ]
    result, expected = [], []
    for kind, rows in zip(_STATUSES, batches, strict=True):
        counts = Counter(row["job_account_id"] for row in rows)
        for row in rows:
            item = _project(row, kind=kind, scope=scope, checked_at=checked_at)
            if item is not None:
                if counts[row["job_account_id"]] != 1:
                    raise alerts.AlertsInvalid()
                result.append(item)
                expected.append((row["instrument_id"], row["currency"]))
    with session.no_autoflush:
        require_catalog(session, scope, expected)
    return sorted(result, key=lambda item: (item["occurred_at"], item["id"]), reverse=True)
