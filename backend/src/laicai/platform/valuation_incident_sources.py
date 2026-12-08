"""Positive valuation references for existing incidents, never financial replay."""

import math
import re
from collections import defaultdict
from copy import deepcopy
from datetime import UTC, datetime
from decimal import Decimal
from hashlib import sha256
from types import SimpleNamespace

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import aliased

from laicai.execution import kernel, replay, subjects, valuation_service
from laicai.execution.benchmark_models import SimulationBenchmarkPair
from laicai.execution.models import SimulationAccount, SimulationFact
from laicai.execution.valuation_models import SimulationValuationJob, SimulationValuationReport
from laicai.platform import account_job_alerts
from laicai.platform import incident_contract as contract
from laicai.platform.incident_schemas import (
    Finding,
    IncidentRow,
    ValuationCheckEvidence,
    ValuationReportReference,
    ValuationSnapshot,
)

_HASH = re.compile(r"[0-9a-f]{64}\Z")
_REPORT_FIELDS = tuple(column.name for column in SimulationValuationReport.__table__.columns)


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


def _raw_value(value):
    """Fingerprint even invalid source values, without serializing them publicly."""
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
        return {str(key): _raw_value(child) for key, child in value.items()}
    if isinstance(value, (list, tuple)):
        return [_raw_value(child) for child in value]
    # PostgreSQL JSON/scalar columns cannot contain an arbitrary Python object.
    return {"invalid_type": type(value).__name__}


def _fingerprint(rows, reports, runtime):
    def ordered(values):
        return sorted((_raw_value(value) for value in values), key=contract.canonical)

    return contract.digest(
        {
            "contract": "platform-valuation-source-reference/v1",
            "jobs": ordered(rows),
            "reports": ordered(reports),
            "runtime": _raw_value(runtime),
        }
    )


def _jobs_statement(scope):
    owner = aliased(SimulationAccount, name="valuation_incident_visible_owner")
    head = aliased(SimulationFact, name="valuation_incident_current_head")
    maximum = (
        select(func.max(SimulationFact.sequence))
        .where(SimulationFact.account_id == SimulationAccount.id)
        .correlate(SimulationAccount)
        .scalar_subquery()
    )
    return (
        select(
            SimulationValuationJob.account_id.label("job_account_id"),
            SimulationValuationJob.status,
            SimulationValuationJob.reason_code,
            SimulationValuationJob.last_seen_revision,
            SimulationValuationJob.last_checked_at,
            SimulationValuationJob.next_check_at,
            SimulationValuationJob.last_input_hash,
            SimulationValuationJob.last_report_id,
            SimulationAccount.id.label("account_id"),
            SimulationAccount.role.label("account_role"),
            SimulationAccount.data_mode,
            SimulationAccount.instrument_id,
            SimulationAccount.currency,
            SimulationAccount.revision.label("current_revision"),
            SimulationAccount.state_hash.label("current_state_hash"),
            SimulationAccount.binding_hash,
            SimulationAccount.binding,
            SimulationAccount.initial_cash,
            SimulationAccount.created_at.label("account_created_at"),
            maximum.label("maximum_fact_sequence"),
            head.id.label("head_fact_id"),
            head.account_id.label("head_account_id"),
            head.sequence.label("head_sequence"),
            head.result_hash.label("head_state_hash"),
            head.processed_at.label("head_processed_at"),
            SimulationBenchmarkPair.id.label("pair_id"),
            SimulationBenchmarkPair.strategy_account_id.label("pair_strategy_account_id"),
            SimulationBenchmarkPair.benchmark_account_id.label("pair_benchmark_account_id"),
            SimulationBenchmarkPair.created_at.label("pair_created_at"),
            owner.id.label("owner_id"),
            owner.role.label("owner_role"),
            owner.data_mode.label("owner_data_mode"),
            owner.instrument_id.label("owner_instrument_id"),
            owner.currency.label("owner_currency"),
            owner.created_at.label("owner_created_at"),
        )
        .select_from(SimulationValuationJob)
        .outerjoin(SimulationAccount, SimulationAccount.id == SimulationValuationJob.account_id)
        .outerjoin(
            head,
            and_(
                head.account_id == SimulationAccount.id, head.sequence == SimulationAccount.revision
            ),
        )
        .outerjoin(
            SimulationBenchmarkPair,
            and_(
                SimulationAccount.role == "benchmark",
                SimulationBenchmarkPair.benchmark_account_id == SimulationAccount.id,
            ),
        )
        .outerjoin(owner, owner.id == SimulationBenchmarkPair.strategy_account_id)
        .where(or_(SimulationAccount.data_mode == scope, SimulationAccount.id.is_(None)))
    )


def _reports_statement(identifiers):
    anchor = aliased(SimulationFact, name="valuation_incident_report_anchor")
    return (
        select(
            *(getattr(SimulationValuationReport, name) for name in _REPORT_FIELDS),
            anchor.id.label("anchor_id"),
            anchor.account_id.label("anchor_account_id"),
            anchor.sequence.label("anchor_sequence"),
            anchor.result_hash.label("anchor_state_hash"),
            anchor.processed_at.label("anchor_processed_at"),
        )
        .select_from(SimulationValuationReport)
        .outerjoin(anchor, anchor.id == SimulationValuationReport.last_fact_id)
        .where(SimulationValuationReport.id.in_(sorted(identifiers)))
    )


def _initial_account(row, actual, created):
    binding = row["binding"]
    if (
        type(binding) is not dict
        or replay.digest(binding) != row["binding_hash"]
        or any(binding.get(key) != row[key] for key in ("instrument_id", "data_mode", "currency"))
        or binding.get("initial_state") not in {"created", "running"}
    ):
        raise contract.IncidentError()
    return kernel.Account(
        actual,
        row["currency"],
        row["initial_cash"],
        created,
        desired_state=binding["initial_state"],
    )


def _verify(row, report_row, *, target, context, runtime, checked_at):
    scope = target.binding.source_scope
    actual, owner, instrument = account_job_alerts._visible_account(row, scope=scope)
    if (
        owner != context["object_id"]
        or row["account_role"] != context["account_role"]
        or row["currency"] != context["currency"]
        or instrument != target.binding.instrument_id
        or row["status"] != "ready"
        or row["reason_code"] is not None
        or sha256(f"alerts/v1:account_valuation:{actual}".encode()).hexdigest()
        != target.binding.source_id
    ):
        raise contract.IncidentError()
    current = contract.integer(row["current_revision"])
    seen = contract.integer(row["last_seen_revision"])
    created = _time(row["account_created_at"], before=checked_at)
    source_checked = _time(row["last_checked_at"], before=checked_at)
    next_check = _time(row["next_check_at"])
    if (
        seen != current
        or source_checked < created
        or next_check <= source_checked
        or (context["minimum_revision"] is not None and current < context["minimum_revision"])
        or contract.integer(
            0 if row["maximum_fact_sequence"] is None else row["maximum_fact_sequence"]
        )
        != current
    ):
        raise contract.IncidentError()
    if row["account_role"] == "benchmark" and (
        _time(row["pair_created_at"], before=checked_at) != created
        or _time(row["owner_created_at"], before=checked_at) != created
    ):
        raise contract.IncidentError()
    binding_hash, current_hash = _hash(row["binding_hash"]), _hash(row["current_state_hash"])
    initial_cash = row["initial_cash"]
    if not isinstance(initial_cash, Decimal) or not initial_cash.is_finite() or initial_cash <= 0:
        raise contract.IncidentError()
    if current:
        _hash(row["head_fact_id"])
        if (
            row["head_account_id"] != actual
            or contract.integer(row["head_sequence"], positive=True) != current
            or _hash(row["head_state_hash"]) != current_hash
            or not created <= _time(row["head_processed_at"], before=source_checked)
        ):
            raise contract.IncidentError()
    elif any(
        row[key] is not None
        for key in (
            "head_fact_id",
            "head_account_id",
            "head_sequence",
            "head_state_hash",
            "head_processed_at",
        )
    ) or current_hash != replay.account_hash(_initial_account(row, actual, created)):
        raise contract.IncidentError()
    report = SimpleNamespace(**{name: deepcopy(report_row[name]) for name in _REPORT_FIELDS})
    for name in ("as_of", "known_at", "recorded_at"):
        setattr(report, name, _time(getattr(report, name), before=source_checked))
    for name in ("id", "state_hash", "binding_hash", "input_hash", "manifest_hash", "payload_hash"):
        _hash(getattr(report, name))
    contract.integer(report.sequence, positive=True)
    revision = contract.integer(report.account_revision)
    if (
        report.id != _hash(row["last_report_id"])
        or report.account_id != actual
        or report.status != "complete"
        or report.input_hash != _hash(row["last_input_hash"])
        or report.binding_hash != binding_hash
        or revision > current
        or (
            revision == current
            and (report.state_hash != current_hash or report.last_fact_id != row["head_fact_id"])
        )
        or not created <= report.as_of <= report.known_at <= report.recorded_at <= source_checked
        or any(
            type(getattr(report, name)) is not dict
            for name in ("account_payload", "inputs", "manifest", "payload")
        )
        or report.payload.get("reasons") != []
        or runtime is None
        or report.manifest != runtime
    ):
        raise contract.IncidentError()
    anchors = []
    if revision:
        if (
            _hash(report.last_fact_id) != _hash(report_row["anchor_id"])
            or report_row["anchor_account_id"] != actual
            or contract.integer(report_row["anchor_sequence"], positive=True) != revision
            or _hash(report_row["anchor_state_hash"]) != report.state_hash
            or not created <= _time(report_row["anchor_processed_at"], before=report.known_at)
            or (
                revision == current
                and _time(report_row["anchor_processed_at"]) != _time(row["head_processed_at"])
            )
        ):
            raise contract.IncidentError()
        anchors.append(
            SimpleNamespace(
                id=report_row["anchor_id"],
                sequence=revision,
                result_hash=report_row["anchor_state_hash"],
                processed_at=_time(report_row["anchor_processed_at"]),
            )
        )
    elif report.last_fact_id is not None or any(
        report_row[key] is not None
        for key in (
            "anchor_id",
            "anchor_account_id",
            "anchor_sequence",
            "anchor_state_hash",
            "anchor_processed_at",
        )
    ):
        raise contract.IncidentError()
    account = SimpleNamespace(
        id=actual,
        currency=row["currency"],
        initial_cash=initial_cash,
        created_at=created,
        revision=current,
        binding_hash=binding_hash,
        binding=row["binding"],
        instrument_id=instrument,
        data_mode=scope,
    )
    valuation_service.verify_report(account, report, facts=anchors)
    return (
        source_checked,
        next_check,
        current,
        ValuationReportReference(
            report_id=report.id,
            account_revision=revision,
            last_fact_id=report.last_fact_id,
            state_hash=report.state_hash,
            binding_hash=report.binding_hash,
            input_hash=report.input_hash,
            manifest_hash=report.manifest_hash,
            payload_hash=report.payload_hash,
            as_of=report.as_of,
            known_at=report.known_at,
            recorded_at=report.recorded_at,
            verification="hash_and_anchor",
        ),
    )


def _unverified(target, context, fingerprint, checked_at):
    return Finding(
        binding=target.binding,
        state="unverified",
        source_occurred_at=None,
        snapshot=ValuationSnapshot(
            contract="platform-valuation-check/v1",
            valuation=ValuationCheckEvidence(
                basis_event_id=target.event_id,
                object_id=context["object_id"],
                account_role=context["account_role"],
                currency=context["currency"],
                reference_kind="platform_observation",
                reference_at=checked_at,
                record_fingerprint=fingerprint,
                verification="unverified",
                reason_code="VALUATION_RECOVERY_UNVERIFIED",
                source_checked_at=None,
                next_check_at=None,
                checked_revision=None,
                report=None,
            ),
        ),
    )


def collect_valuation_candidates(
    session, *, scope, checked_at, targets: list[IncidentRow]
) -> list[Finding]:
    """Two batched SELECTs (+ actual fixture identity), no source or write calls."""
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
                or binding.source_key != "account_valuation"
            ):
                continue
            if (
                contract.binding_id(binding) != target.incident_id
                or target.recorded_at > checked_at
            ):
                raise contract.IncidentError()
            context = contract.valuation_context(target)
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
                    f"alerts/v1:account_valuation:{row['job_account_id']}".encode()
                ).hexdigest()
                if identity in wanted and row["status"] == "ready":
                    subjects.require_subject(session, row["instrument_id"], scope)
                    matched[identity].append(row)
            identifiers = {
                row["last_report_id"]
                for rows in matched.values()
                for row in rows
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
            runtime = valuation_service.manifest()
        except Exception:
            runtime = None
        result = []
        for identity, rows in matched.items():
            target, context = wanted[identity]
            selected = [
                report
                for row in rows
                if type(row["last_report_id"]) is str
                for report in by_report[row["last_report_id"]]
            ]
            fingerprint = _fingerprint(rows, selected, runtime)
            try:
                if len(rows) != 1 or len(selected) != 1:
                    raise contract.IncidentError()
                source_checked, next_check, revision, report = _verify(
                    rows[0],
                    selected[0],
                    target=target,
                    context=context,
                    runtime=runtime,
                    checked_at=checked_at,
                )
                if target.state == "recovered":
                    if source_checked < context["reference_at"]:
                        raise contract.IncidentError()
                    continue
                if source_checked <= context["reference_at"] or (
                    isinstance(target.snapshot, ValuationSnapshot)
                    and fingerprint == context["record_fingerprint"]
                ):
                    raise contract.IncidentError()
                finding = Finding(
                    binding=target.binding,
                    state="recovered",
                    source_occurred_at=source_checked,
                    snapshot=ValuationSnapshot(
                        contract="platform-valuation-check/v1",
                        valuation=ValuationCheckEvidence(
                            basis_event_id=target.event_id,
                            object_id=context["object_id"],
                            account_role=context["account_role"],
                            currency=context["currency"],
                            reference_kind=context["reference_kind"],
                            reference_at=context["reference_at"],
                            record_fingerprint=fingerprint,
                            verification="verified",
                            reason_code="VALUATION_REPORT_VERIFIED",
                            source_checked_at=source_checked,
                            next_check_at=next_check,
                            checked_revision=revision,
                            report=report,
                        ),
                    ),
                )
            except Exception:
                finding = _unverified(target, context, fingerprint, checked_at)
            if finding is not None:
                result.append(finding)
        return result
    except contract.IncidentError:
        raise
    except Exception:
        raise contract.IncidentError() from None
