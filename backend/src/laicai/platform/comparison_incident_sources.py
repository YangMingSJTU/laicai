"""Bounded comparison check proof: hashes and heads, not report reproduction.

No per-point valuation/price reference, financial replay or return calculation is
validated here. A proof records the later ready cursor and its sealed envelope;
it is not equivalent to comparison_service.verify_report or current freshness.
"""

import math
import re
from collections import defaultdict
from datetime import UTC, datetime
from decimal import Decimal
from hashlib import sha256

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import aliased

from laicai.execution import benchmark_service, comparison_service, kernel, replay, subjects
from laicai.execution.benchmark_models import SimulationBenchmarkPair
from laicai.execution.comparison_models import SimulationComparisonJob, SimulationComparisonReport
from laicai.execution.models import SimulationAccount, SimulationFact
from laicai.execution.valuation_models import SimulationValuationJob, SimulationValuationReport
from laicai.platform import comparison_alerts
from laicai.platform import incident_contract as contract
from laicai.platform.incident_schemas import (
    ComparisonCheckEvidence,
    ComparisonReportReference,
    ComparisonSnapshot,
    Finding,
    IncidentRow,
)

SIDES = ("strategy", "benchmark")
_HASH = re.compile(r"[0-9a-f]{64}\Z")
_REPORT_FIELDS = tuple(column.name for column in SimulationComparisonReport.__table__.columns)


def _hash(value):
    if type(value) is not str or _HASH.fullmatch(value) is None:
        raise contract.IncidentError()
    return value


def _time(value, *, before=None):
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise contract.IncidentError()
    value = value.astimezone(UTC)
    if before is not None and value > before:
        raise contract.IncidentError()
    return value


def _raw(value):
    # Invalid clocks/private JSON still receive an opaque identity, never echo.
    if value is None or type(value) in (str, bool, int):
        return value
    if isinstance(value, datetime):
        aware = value.utcoffset() is not None
        try:
            normalized = value.astimezone(UTC) if aware else value
        except (ValueError, OverflowError):
            normalized = value
        return {"datetime": normalized.isoformat(), "aware": aware}
    if isinstance(value, Decimal):
        return {"decimal": str(value)}
    if type(value) is float:
        return {"float": value.hex() if math.isfinite(value) else str(value)}
    if isinstance(value, dict):
        return {str(key): _raw(child) for key, child in value.items()}
    if isinstance(value, (tuple, list)):
        return [_raw(child) for child in value]
    return {"invalid_type": type(value).__name__}


def _fingerprint(rows, reports, runtime):
    def ordered(values):
        return sorted((_raw(value) for value in values), key=contract.canonical)

    return contract.digest(
        {
            "contract": "platform-comparison-source-reference/v1",
            "jobs": ordered(rows),
            "reports": ordered(reports),
            "runtime": _raw(runtime),
        }
    )


def _jobs_statement(scope):
    accounts = {
        side: aliased(SimulationAccount, name=f"incident_comparison_{side}") for side in SIDES
    }
    totals = (
        select(
            SimulationValuationReport.account_id,
            func.max(SimulationValuationReport.sequence).label("sequence"),
        )
        .join(SimulationAccount, SimulationAccount.id == SimulationValuationReport.account_id)
        .where(SimulationAccount.data_mode == scope)
        .group_by(SimulationValuationReport.account_id)
        .subquery("incident_comparison_valuation_totals")
    )
    heads, values, anchors, sources = {}, {}, {}, {}
    job, pair = SimulationComparisonJob, SimulationBenchmarkPair
    columns = [
        job.pair_id.label("job_pair_id"),
        pair.id.label("pair_id"),
        pair.strategy_account_id.label("pair_strategy_account_id"),
        pair.benchmark_account_id.label("pair_benchmark_account_id"),
        pair.created_at.label("pair_created_at"),
        pair.policy,
        pair.policy_hash,
        job.status,
        job.reason_code,
        job.last_checked_at,
        job.next_check_at,
        job.last_input_hash,
        job.last_report_id,
    ]
    for side in SIDES:
        account = accounts[side]
        heads[side] = aliased(SimulationFact, name=f"incident_comparison_{side}_head")
        values[side] = totals.alias(f"incident_comparison_{side}_values")
        anchors[side] = aliased(
            SimulationValuationReport, name=f"incident_comparison_{side}_watermark"
        )
        sources[side] = aliased(SimulationValuationJob, name=f"incident_comparison_{side}_source")
        columns.extend(
            getattr(account, name).label(f"{side}_{name}")
            for name in (
                "role",
                "data_mode",
                "instrument_id",
                "currency",
                "created_at",
                "release_id",
                "initial_cash",
                "binding",
                "binding_hash",
                "state_hash",
            )
        )
        columns.extend(
            [
                account.id.label(f"{side}_account_id"),
                account.revision.label(f"current_{side}_revision"),
                getattr(job, f"last_{side}_revision"),
                getattr(job, f"last_{side}_valuation_sequence"),
                select(func.max(SimulationFact.sequence))
                .where(SimulationFact.account_id == account.id)
                .correlate(account)
                .scalar_subquery()
                .label(f"{side}_maximum_fact_sequence"),
                func.coalesce(values[side].c.sequence, 0).label(
                    f"current_{side}_valuation_sequence"
                ),
                sources[side].last_checked_at.label(f"{side}_valuation_checked_at"),
            ]
        )
        columns.extend(
            getattr(heads[side], name).label(f"{side}_head_{name}")
            for name in (
                "id",
                "account_id",
                "sequence",
                "result_hash",
                "processed_at",
            )
        )
        columns.extend(
            getattr(anchors[side], name).label(f"{side}_watermark_{name}")
            for name in (
                "account_id",
                "sequence",
                "recorded_at",
            )
        )
    statement = select(*columns).select_from(job).outerjoin(pair, pair.id == job.pair_id)
    for side in SIDES:
        account = accounts[side]
        statement = (
            statement.outerjoin(account, account.id == getattr(pair, side + "_account_id"))
            .outerjoin(
                heads[side],
                and_(
                    heads[side].account_id == account.id, heads[side].sequence == account.revision
                ),
            )
            .outerjoin(values[side], values[side].c.account_id == account.id)
            .outerjoin(
                anchors[side],
                and_(
                    anchors[side].account_id == account.id,
                    anchors[side].sequence == values[side].c.sequence,
                ),
            )
            .outerjoin(sources[side], sources[side].account_id == account.id)
        )
    return statement.where(
        or_(accounts["strategy"].data_mode == scope, accounts["strategy"].id.is_(None))
    )


def _reports_statement(identifiers):
    return select(*(getattr(SimulationComparisonReport, name) for name in _REPORT_FIELDS)).where(
        SimulationComparisonReport.id.in_(sorted(identifiers))
    )


def _pair_binding(row, *, pair, accounts, instrument, currency, created):
    principal = row["strategy_initial_cash"]
    if not isinstance(principal, Decimal) or not principal.is_finite() or principal <= 0:
        raise contract.IncidentError()
    for side in SIDES:
        binding = row[f"{side}_binding"]
        if (
            type(binding) is not dict
            or replay.digest(binding) != _hash(row[f"{side}_binding_hash"])
            or binding.get("role") != side
            or binding.get("data_mode") != row[f"{side}_data_mode"]
            or binding.get("instrument_id") != instrument
            or binding.get("currency") != currency
            or binding.get("initial_state") not in {"created", "running"}
            or binding.get("pair_id") != pair
            or row[f"{side}_initial_cash"] != principal
            or row[f"{side}_release_id"] != row["strategy_release_id"]
        ):
            raise contract.IncidentError()
        benchmark = binding.get("benchmark")
        if (
            type(benchmark) is not dict
            or benchmark.get("status") != "configured"
            or benchmark.get("pair_id") != pair
        ):
            raise contract.IncidentError()
    strategy, benchmark = row["strategy_binding"], row["benchmark_binding"]
    plan = benchmark["benchmark"].get("plan")
    policy = row["policy"]
    pending = type(policy) is dict and policy.get("contract") == "benchmark-pair/v2"
    expected_policy = {
        "contract": "benchmark-pair/v2" if pending else "benchmark-pair/v1",
        "strategy_binding_hash": row["strategy_binding_hash"],
        "benchmark_binding_hash": row["benchmark_binding_hash"],
        **({"definition": benchmark_service.PENDING_DEFINITION} if pending else {"plan": plan}),
    }
    if (
        (
            pending
            and (
                plan is not None
                or any(
                    value["benchmark"].get("definition") != benchmark_service.PENDING_DEFINITION
                    for value in (strategy, benchmark)
                )
            )
        )
        or (
            not pending
            and (
                type(plan) is not dict
                or plan.get("instrument_id") != instrument
                or plan.get("rules") != benchmark.get("rules")
            )
        )
        or strategy.get("rules") != benchmark.get("rules")
        or benchmark["benchmark"].get("strategy_decision") is not False
        or type(row["policy"]) is not dict
        or replay.digest(row["policy"]) != _hash(row["policy_hash"])
        or row["policy"] != expected_policy
    ):
        raise contract.IncidentError()
    return {
        "id": pair,
        "strategy_account_id": accounts["strategy"],
        "benchmark_account_id": accounts["benchmark"],
        "instrument_id": instrument,
        "currency": currency,
        "initial_cash": replay.encode(principal),
        "created_at": replay.encode(created),
        "strategy_binding_hash": row["strategy_binding_hash"],
        "benchmark_binding_hash": row["benchmark_binding_hash"],
        "policy_hash": row["policy_hash"],
    }


def _head(row, side, *, actual, created, checked, minimum):
    current = contract.integer(row[f"current_{side}_revision"])
    watermark = contract.integer(row[f"current_{side}_valuation_sequence"])
    maximum = row[f"{side}_maximum_fact_sequence"]
    if (
        contract.integer(row[f"last_{side}_revision"]) != current
        or contract.integer(row[f"last_{side}_valuation_sequence"]) != watermark
        or contract.integer(0 if maximum is None else maximum) != current
        or (
            minimum[f"minimum_{side}_revision"] is not None
            and current < minimum[f"minimum_{side}_revision"]
        )
        or (
            minimum[f"minimum_{side}_valuation_sequence"] is not None
            and watermark < minimum[f"minimum_{side}_valuation_sequence"]
        )
        or not created <= _time(row[f"{side}_valuation_checked_at"], before=checked)
    ):
        raise contract.IncidentError()
    state_hash = _hash(row[f"{side}_state_hash"])
    if current:
        _hash(row[f"{side}_head_id"])
        if (
            row[f"{side}_head_account_id"] != actual
            or contract.integer(row[f"{side}_head_sequence"], positive=True) != current
            or _hash(row[f"{side}_head_result_hash"]) != state_hash
            or not created <= _time(row[f"{side}_head_processed_at"], before=checked)
        ):
            raise contract.IncidentError()
    elif any(
        row[f"{side}_head_{key}"] is not None
        for key in ("id", "account_id", "sequence", "result_hash", "processed_at")
    ) or state_hash != replay.account_hash(
        kernel.Account(
            actual,
            row[f"{side}_currency"],
            row[f"{side}_initial_cash"],
            created,
            desired_state=row[f"{side}_binding"]["initial_state"],
        )
    ):
        raise contract.IncidentError()
    if watermark:
        if (
            row[f"{side}_watermark_account_id"] != actual
            or contract.integer(row[f"{side}_watermark_sequence"], positive=True) != watermark
            or not created <= _time(row[f"{side}_watermark_recorded_at"], before=checked)
        ):
            raise contract.IncidentError()
    elif any(
        row[f"{side}_watermark_{key}"] is not None
        for key in ("account_id", "sequence", "recorded_at")
    ):
        raise contract.IncidentError()
    return {"revision": current, "state_hash": state_hash}, watermark


def _verify(row, report, *, target, context, runtime, checked_at):
    pair, accounts, instrument, currency, created = comparison_alerts._identity(
        row, scope=target.binding.source_scope, checked_at=checked_at
    )
    checked = _time(row["last_checked_at"], before=checked_at)
    planned = _time(row["next_check_at"])
    if (
        accounts["strategy"] != context["object_id"]
        or currency != context["currency"]
        or instrument != target.binding.instrument_id
        or sha256(f"alerts/v1:account_comparison:{pair}".encode()).hexdigest()
        != target.binding.source_id
        or row["status"] != "ready"
        or row["reason_code"] is not None
        or checked < created
        or planned <= checked
    ):
        raise contract.IncidentError()
    pair_input = _pair_binding(
        row, pair=pair, accounts=accounts, instrument=instrument, currency=currency, created=created
    )
    heads, marks = {}, {}
    for side in SIDES:
        heads[side], marks[side] = _head(
            row, side, actual=accounts[side], created=created, checked=checked, minimum=context
        )
    for field in ("id", "input_hash", "manifest_hash", "payload_hash"):
        _hash(report[field])
    contract.integer(report["sequence"], positive=True)
    start, end, known, recorded = (
        _time(report[key], before=checked)
        for key in ("start_at", "end_at", "known_at", "recorded_at")
    )
    inputs, payload, manifest = (report[key] for key in ("inputs", "payload", "manifest"))
    if (
        any(type(value) is not dict for value in (inputs, payload, manifest))
        or report["id"] != _hash(row["last_report_id"])
        or report["pair_id"] != pair
        or report["status"] != "complete"
        or not start == created < end <= known <= recorded
        or replay.digest(inputs) != report["input_hash"]
        or report["input_hash"] != _hash(row["last_input_hash"])
        or replay.digest(manifest) != report["manifest_hash"]
        or runtime is None
        or manifest != runtime
        or replay.digest(payload) != report["payload_hash"]
        or report["id"]
        != replay.digest(
            {
                "pair_id": pair,
                "input_hash": report["input_hash"],
                "manifest_hash": report["manifest_hash"],
            }
        )
        or set(inputs)
        != {"contract", "pair", "heads", "watermarks", "valuation_blocks", "calendar", "points"}
        or inputs["contract"] != "comparison-input/v1"
        or inputs["pair"] != pair_input
        or inputs["heads"] != heads
        or inputs["watermarks"] != marks
        or type(inputs["points"]) is not list
        or type(inputs["calendar"]) is not dict
        or inputs["calendar"].get("as_of") != replay.encode(end)
        or type(inputs["valuation_blocks"]) is not dict
        or set(inputs["valuation_blocks"]) != set(SIDES)
        or any(contract.integer(report[side + "_watermark"]) != marks[side] for side in SIDES)
        or any(
            payload.get(key) != value
            for key, value in {
                "contract": "account-comparison/v1",
                "report_id": report["id"],
                "pair_id": pair,
                "currency": currency,
                "data_mode": target.binding.source_scope,
                "start_at": replay.encode(start),
                "end_at": replay.encode(end),
                "known_at": replay.encode(known),
                "published_at": replay.encode(recorded),
                "status": "complete",
                "reasons": [],
            }.items()
        )
        or type(payload.get("points")) is not list
        or type(payload.get("summary")) is not dict
        or payload["summary"].get("status") != "complete"
    ):
        raise contract.IncidentError()
    return (
        checked,
        planned,
        heads,
        marks,
        ComparisonReportReference(
            report_id=report["id"],
            strategy_revision=heads["strategy"]["revision"],
            benchmark_revision=heads["benchmark"]["revision"],
            strategy_state_hash=heads["strategy"]["state_hash"],
            benchmark_state_hash=heads["benchmark"]["state_hash"],
            strategy_watermark=marks["strategy"],
            benchmark_watermark=marks["benchmark"],
            input_hash=report["input_hash"],
            manifest_hash=report["manifest_hash"],
            payload_hash=report["payload_hash"],
            start_at=start,
            end_at=end,
            known_at=known,
            recorded_at=recorded,
            verification="hash_and_heads",
        ),
    )


def _finding(target, context, fingerprint, checked_at, verified=None):
    checked, planned, heads, marks, report = verified or (None, None, None, None, None)
    positive = verified is not None
    return Finding(
        binding=target.binding,
        state="recovered" if positive else "unverified",
        source_occurred_at=checked,
        snapshot=ComparisonSnapshot(
            contract="platform-comparison-check/v1",
            comparison=ComparisonCheckEvidence(
                basis_event_id=target.event_id,
                object_id=context["object_id"],
                currency=context["currency"],
                reference_kind=context["reference_kind"] if positive else "platform_observation",
                reference_at=context["reference_at"] if positive else checked_at,
                record_fingerprint=fingerprint,
                verification="verified" if positive else "unverified",
                reason_code="COMPARISON_REFERENCE_VERIFIED"
                if positive
                else "COMPARISON_RECOVERY_UNVERIFIED",
                source_checked_at=checked,
                next_check_at=planned,
                checked_strategy_revision=heads["strategy"]["revision"] if positive else None,
                checked_benchmark_revision=heads["benchmark"]["revision"] if positive else None,
                checked_strategy_valuation_sequence=marks["strategy"] if positive else None,
                checked_benchmark_valuation_sequence=marks["benchmark"] if positive else None,
                report=report,
            ),
        ),
    )


def collect_comparison_candidates(
    session, *, scope, checked_at, targets: list[IncidentRow]
) -> list[Finding]:
    """Two batched SELECTs plus fixture identity, entirely inside caller's snapshot."""
    try:
        contract.moment(checked_at)
        if scope not in {"real", "fixture"}:
            raise contract.IncidentError()
        wanted = {}
        for target in targets:
            target = IncidentRow.model_validate(target)
            binding = target.binding
            if (
                binding.source_scope != scope
                or binding.source_type != "task"
                or binding.source_key != "account_comparison"
            ):
                continue
            if (
                contract.binding_id(binding) != target.incident_id
                or target.recorded_at > checked_at
            ):
                raise contract.IncidentError()
            context = contract.financial_context(target, kind="account_comparison")
            if binding.source_id in wanted:
                raise contract.IncidentError()
            wanted[binding.source_id] = (target, context)
        if not wanted:
            return []
        with session.no_autoflush:
            try:
                subjects.require_database(session, scope)
            except subjects.SubjectRejected:
                raise contract.IncidentError("INCIDENTS_FIXTURE_ISOLATION_REQUIRED", 403) from None
            jobs = [dict(row) for row in session.execute(_jobs_statement(scope)).mappings()]
            matched = defaultdict(list)
            for row in jobs:
                identity = sha256(
                    f"alerts/v1:account_comparison:{row['job_pair_id']}".encode()
                ).hexdigest()
                if identity in wanted and row["status"] == "ready":
                    subjects.require_subject(session, row["strategy_instrument_id"], scope)
                    matched[identity].append(row)
            identifiers = {
                row["last_report_id"]
                for group in matched.values()
                for row in group
                if type(row["last_report_id"]) is str and _HASH.fullmatch(row["last_report_id"])
            }
            reports = [
                dict(row) for row in session.execute(_reports_statement(identifiers)).mappings()
            ]
        by_report = defaultdict(list)
        for report in reports:
            by_report[report["id"]].append(report)
        if not matched:
            return []
        try:
            runtime = comparison_service.manifest()
        except Exception:
            runtime = None
        result = []
        for identity, group in matched.items():
            target, context = wanted[identity]
            selected = [
                report
                for row in group
                if type(row["last_report_id"]) is str
                for report in by_report[row["last_report_id"]]
            ]
            fingerprint = _fingerprint(group, selected, runtime)
            try:
                if len(group) != 1 or len(selected) != 1:
                    raise contract.IncidentError()
                verified = _verify(
                    group[0],
                    selected[0],
                    target=target,
                    context=context,
                    runtime=runtime,
                    checked_at=checked_at,
                )
                if target.state == "recovered":
                    if verified[0] < context["reference_at"]:
                        raise contract.IncidentError()
                    continue
                if verified[0] <= context["reference_at"] or (
                    isinstance(target.snapshot, ComparisonSnapshot)
                    and fingerprint == context["record_fingerprint"]
                ):
                    raise contract.IncidentError()
                finding = _finding(target, context, fingerprint, checked_at, verified)
            except Exception:
                finding = _finding(target, context, fingerprint, checked_at)
            result.append(finding)
        return result
    except contract.IncidentError:
        raise
    except Exception:
        raise contract.IncidentError() from None
