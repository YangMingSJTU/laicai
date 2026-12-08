"""Current pair diagnostics, not a financial replay or an incident ledger.

Comparison jobs overwrite their latest check. Independent heads, valuation
watermarks and source-check times explain what that check did not yet include;
none proves report readiness, a return, a first incident or historical recovery.
The caller owns the shared REPEATABLE READ READ ONLY transaction and pagination.
"""

import re
from collections import Counter
from datetime import UTC, datetime
from hashlib import sha256
from typing import Literal
from uuid import UUID

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import aliased

from laicai.execution import subjects
from laicai.execution.benchmark_models import SimulationBenchmarkPair
from laicai.execution.comparison_models import SimulationComparisonJob
from laicai.execution.models import SimulationAccount
from laicai.execution.valuation_models import SimulationValuationJob, SimulationValuationReport
from laicai.platform import alerts
from laicai.platform.financial_alert_subjects import require_catalog

SIDES = ("strategy", "benchmark")
MAX_SAFE_INTEGER = 2**53 - 1
_CURRENCY = re.compile(r"[A-Z]{3,8}\Z")
_HASH = re.compile(r"[0-9a-f]{64}\Z")
_STATUSES = frozenset({"waiting", "ready", "blocked", "incomplete"})
_INPUTS = {
    "COMPARISON_EVIDENCE_MISSING": "对比日历证据尚未齐备",
    "COMPARISON_CALENDAR_COVERAGE": "对比日历覆盖不足",
    "COMPARISON_CALENDAR_UNAPPROVED": "对比日历审批尚未通过",
    "COMPARISON_NO_COMPLETED_SESSION": "尚无可比较的已完成会话",
}
WAIT_CODES = frozenset(_INPUTS)
# These are existing source-defined codes, not raw stored diagnostics. In
# particular INCOMPLETE collapses missing data AND historical/price invalidity;
# without reading the report it must not be explained as an ordinary input wait.
_ERRORS = {
    "COMPARISON_INCOMPLETE": "未形成完整可比序列，具体原因需核对固定报告",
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
_ACTION = (
    "核对双方估值、覆盖和固定报告，保留原业务事实；本项仅为最近检查诊断，"
    "不推断历史恢复、当前报告就绪或收益为零。计划重查不代表后台在线。"
)


class ComparisonScopeRejected(ValueError):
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


def _integer(value):
    if type(value) is not int or not 0 <= value <= MAX_SAFE_INTEGER:
        raise alerts.AlertsInvalid()
    return value


def _identity(row, *, scope, checked_at):
    pair = row["pair_id"]
    if type(pair) is not str or _HASH.fullmatch(pair) is None or row["job_pair_id"] != pair:
        raise alerts.AlertsInvalid()
    created = alerts._moment(row["pair_created_at"], checked_at)
    accounts, instruments, currencies = {}, {}, {}
    for side in SIDES:
        accounts[side] = _uuid(row[f"{side}_account_id"])
        instruments[side] = alerts._instrument(row[f"{side}_instrument_id"], scope)
        currency = row[f"{side}_currency"]
        if (
            row[f"pair_{side}_account_id"] != accounts[side]
            or row[f"{side}_role"] != side
            or row[f"{side}_data_mode"] != scope
            or instruments[side] is None
            or type(currency) is not str
            or _CURRENCY.fullmatch(currency) is None
            or alerts._moment(row[f"{side}_created_at"], checked_at) != created
        ):
            raise alerts.AlertsInvalid()
        currencies[side] = currency
    if (
        accounts["strategy"] == accounts["benchmark"]
        or instruments["strategy"] != instruments["benchmark"]
        or currencies["strategy"] != currencies["benchmark"]
    ):
        raise alerts.AlertsInvalid()
    return pair, accounts, instruments["strategy"], currencies["strategy"], created


def _anchor(row, side, label, expected, *, account_id, created, before):
    keys = tuple(f"{side}_{label}_{name}" for name in ("account_id", "sequence", "recorded_at"))
    account, sequence, recorded = (row[key] for key in keys)
    if expected == 0:
        if any(value is not None for value in (account, sequence, recorded)):
            raise alerts.AlertsInvalid()
        return
    # A sequence is a global Identity: <= the side MAX does not prove that a
    # checked watermark belongs to that side. Require its exact scalar anchor.
    if (
        account != account_id
        or _integer(sequence) != expected
        or alerts._moment(recorded, before) < created
    ):
        raise alerts.AlertsInvalid()


def _side(row, side, *, account_id, created, occurred, checked_at):
    current_revision = _integer(row[f"current_{side}_revision"])
    seen_revision = _integer(row[f"last_{side}_revision"])
    current_sequence = _integer(row[f"current_{side}_valuation_sequence"])
    seen_sequence = _integer(row[f"last_{side}_valuation_sequence"])
    if seen_revision > current_revision or seen_sequence > current_sequence:
        raise alerts.AlertsInvalid()
    for label, sequence, before in (
        ("current", current_sequence, checked_at),
        ("seen", seen_sequence, occurred),
    ):
        _anchor(row, side, label, sequence, account_id=account_id, created=created, before=before)
    source_checked = row[f"{side}_valuation_checked_at"]
    if source_checked is not None:
        source_checked = alerts._moment(source_checked, checked_at)
        if source_checked < created:
            raise alerts.AlertsInvalid()
    return {
        "current_revision": current_revision,
        "last_seen_revision": seen_revision,
        "current_valuation_sequence": current_sequence,
        "last_seen_valuation_sequence": seen_sequence,
        "valuation_checked_at": source_checked,
    }


def _project(row, *, scope, checked_at):
    status = row["status"]
    if type(status) is not str or status not in _STATUSES:
        raise alerts.AlertsInvalid()
    if status in {"waiting", "ready"}:
        # Neither an initial scheduled cursor nor its overwritten ready result
        # is an incident or evidence of recovery from a previous diagnostic.
        return None
    if (
        status == "incomplete"
        and type(row["reason_code"]) is str
        and row["reason_code"] in WAIT_CODES
    ):
        # The producer records input waits as blocked, not an incomplete report.
        # This contradictory stored pair cannot safely claim a normal wait.
        raise alerts.AlertsInvalid()
    pair, accounts, instrument, currency, created = _identity(
        row, scope=scope, checked_at=checked_at
    )
    occurred = alerts._moment(row["last_checked_at"], checked_at)
    planned = row["next_check_at"]
    if occurred < created or not isinstance(planned, datetime) or planned.utcoffset() is None:
        raise alerts.AlertsInvalid()
    planned = planned.astimezone(UTC)
    if planned <= occurred:
        raise alerts.AlertsInvalid()
    sides = {
        side: _side(
            row,
            side,
            account_id=accounts[side],
            created=created,
            occurred=occurred,
            checked_at=checked_at,
        )
        for side in SIDES
    }
    raw_reason = row["reason_code"]
    dependency = _INPUTS.get(raw_reason) if type(raw_reason) is str else None
    if dependency is not None:
        state, severity, reason = "waiting", "info", "COMPARISON_WAITING_INPUT"
        message = f"最近检查：收益对比正在等待输入，{dependency}。"
    else:
        state, severity, reason = "active", "error", "COMPARISON_CHECK_BLOCKED"
        cause = _ERRORS.get(raw_reason) if type(raw_reason) is str else None
        message = (
            f"最近检查：收益对比处理受到阻断，{cause}。"
            if cause is not None
            else "最近检查：收益对比处理受到阻断。"
        )
    return {
        "id": sha256(f"alerts/v1:account_comparison:{pair}".encode()).hexdigest(),
        "kind": "account_comparison",
        "object_id": accounts["strategy"],
        "instrument_id": instrument,
        "occurred_at": occurred,
        "severity": severity,
        "state": state,
        "reason_code": reason,
        "message": message,
        "suggested_action": _ACTION,
        "attempt": None,
        "source_status": status,
        "recovery": None,
        "confirmation": None,
        "account_job": None,
        "prediction": None,
        "comparison_job": {
            "account_id": accounts["strategy"],
            "currency": currency,
            "next_check_at": planned,
            **sides,
        },
    }


def _statement(scope):
    strategy = aliased(SimulationAccount, name="comparison_strategy")
    benchmark = aliased(SimulationAccount, name="comparison_benchmark")
    # The MAX is per account, includes incomplete valuations, and is scoped by
    # the actual account rather than request JSON or environment configuration.
    totals = (
        select(
            SimulationValuationReport.account_id.label("account_id"),
            func.max(SimulationValuationReport.sequence).label("sequence"),
        )
        .join(SimulationAccount, SimulationAccount.id == SimulationValuationReport.account_id)
        .where(SimulationAccount.data_mode == scope)
        .group_by(SimulationValuationReport.account_id)
        .subquery("comparison_valuation_totals")
    )
    models = {"strategy": strategy, "benchmark": benchmark}
    values, current, seen, sources = {}, {}, {}, {}
    for side in SIDES:
        values[side] = totals.alias(f"comparison_{side}_values")
        current[side] = aliased(SimulationValuationReport, name=f"comparison_{side}_current")
        seen[side] = aliased(SimulationValuationReport, name=f"comparison_{side}_seen")
        sources[side] = aliased(SimulationValuationJob, name=f"comparison_{side}_valuation_job")
    job = SimulationComparisonJob
    columns = [
        job.pair_id.label("job_pair_id"),
        SimulationBenchmarkPair.id.label("pair_id"),
        SimulationBenchmarkPair.strategy_account_id.label("pair_strategy_account_id"),
        SimulationBenchmarkPair.benchmark_account_id.label("pair_benchmark_account_id"),
        SimulationBenchmarkPair.created_at.label("pair_created_at"),
        job.status,
        job.reason_code,
        job.last_checked_at,
        job.next_check_at,
    ]
    for side in SIDES:
        account = models[side]
        columns.extend(
            getattr(account, name).label(f"{side}_{name}")
            for name in ("role", "data_mode", "instrument_id", "currency", "created_at")
        )
        columns.extend(
            (
                account.id.label(f"{side}_account_id"),
                account.revision.label(f"current_{side}_revision"),
                getattr(job, f"last_{side}_revision"),
                func.coalesce(values[side].c.sequence, 0).label(
                    f"current_{side}_valuation_sequence"
                ),
                getattr(job, f"last_{side}_valuation_sequence"),
                sources[side].last_checked_at.label(f"{side}_valuation_checked_at"),
            )
        )
        for label, model in (("current", current[side]), ("seen", seen[side])):
            columns.extend(
                getattr(model, name).label(f"{side}_{label}_{name}")
                for name in ("account_id", "sequence", "recorded_at")
            )
    statement = (
        select(*columns)
        .select_from(job)
        .outerjoin(SimulationBenchmarkPair, SimulationBenchmarkPair.id == job.pair_id)
        .outerjoin(strategy, strategy.id == SimulationBenchmarkPair.strategy_account_id)
        .outerjoin(benchmark, benchmark.id == SimulationBenchmarkPair.benchmark_account_id)
    )
    for side in SIDES:
        account = models[side]
        statement = (
            statement.outerjoin(values[side], values[side].c.account_id == account.id)
            .outerjoin(
                current[side],
                and_(
                    current[side].account_id == account.id,
                    current[side].sequence == values[side].c.sequence,
                ),
            )
            .outerjoin(
                seen[side],
                and_(
                    seen[side].account_id == account.id,
                    seen[side].sequence == getattr(job, f"last_{side}_valuation_sequence"),
                ),
            )
            .outerjoin(sources[side], sources[side].account_id == account.id)
        )
    # Missing owner/pair cannot establish a scope, so retain a sentinel row and
    # fail unavailable for a candidate. Never disclose its unknown-scope identity
    # or WHERE-filter a malformed benchmark into a misleading all-clear result.
    return statement.where(or_(strategy.data_mode == scope, strategy.id.is_(None)))


def load_comparison_alerts(
    session, *, scope: Literal["real", "fixture"], checked_at: datetime
) -> list[dict]:
    """One task SELECT plus one candidate catalog batch in the shared snapshot."""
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
                raise ComparisonScopeRejected() from None
            raise alerts.AlertsInvalid() from None
        rows = [dict(row) for row in session.execute(_statement(scope)).mappings()]
    counts = Counter(row["job_pair_id"] for row in rows)
    result, expected = [], []
    for row in rows:
        item = _project(row, scope=scope, checked_at=checked_at)
        if item is not None:
            if counts[row["job_pair_id"]] != 1:
                raise alerts.AlertsInvalid()
            result.append(item)
            expected.extend(
                (row[f"{side}_instrument_id"], row[f"{side}_currency"])
                for side in ("strategy", "benchmark")
            )
    with session.no_autoflush:
        require_catalog(session, scope, expected)
    return sorted(result, key=lambda item: (item["occurred_at"], item["id"]), reverse=True)
