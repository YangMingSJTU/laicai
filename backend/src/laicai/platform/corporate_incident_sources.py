"""Observe later ready checks and sealed action references, not phase accounting."""

import re
from collections import defaultdict
from copy import deepcopy
from dataclasses import fields
from datetime import datetime
from decimal import Decimal
from hashlib import sha256
from types import SimpleNamespace

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import aliased

from laicai.execution import corporate_service, readiness, replay, subjects
from laicai.execution.benchmark_models import SimulationBenchmarkPair
from laicai.execution.corporate_models import CorporateActionJob, SimulationActionEvidence
from laicai.execution.models import SimulationAccount, SimulationFact
from laicai.platform import account_job_alerts
from laicai.platform import incident_contract as contract
from laicai.platform.incident_schemas import (
    CorporateCheckEvidence,
    CorporateReceiptReference,
    CorporateSnapshot,
    Finding,
    IncidentRow,
)
from laicai.platform.valuation_incident_sources import _hash, _initial_account, _raw_value, _time

_HASH = re.compile(r"[0-9a-f]{64}\Z")
_UTC = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|\+00:00)\Z", re.ASCII)
_RECEIPT_FIELDS = tuple(column.name for column in SimulationActionEvidence.__table__.columns)


def _source_time(value):
    if type(value) is not str or _UTC.fullmatch(value) is None:
        raise contract.IncidentError()
    return contract.moment(datetime.fromisoformat(value))


def _fingerprint(rows, receipts):
    def ordered(values):
        return sorted((_raw_value(value) for value in values), key=contract.canonical)

    return contract.digest(
        {
            "contract": "platform-corporate-source-reference/v1",
            "jobs": ordered(rows),
            "receipts": ordered(receipts),
        }
    )


def _jobs_statement(scope):
    owner = aliased(SimulationAccount, name="corporate_incident_visible_owner")
    head = aliased(SimulationFact, name="corporate_incident_current_head")
    maximum = (
        select(func.max(SimulationFact.sequence))
        .where(SimulationFact.account_id == SimulationAccount.id)
        .correlate(SimulationAccount)
        .scalar_subquery()
    )
    return (
        select(
            CorporateActionJob.account_id.label("job_account_id"),
            CorporateActionJob.status,
            CorporateActionJob.reason_code,
            CorporateActionJob.last_seen_revision,
            CorporateActionJob.last_checked_at,
            CorporateActionJob.next_check_at,
            CorporateActionJob.last_input_hash,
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
        .select_from(CorporateActionJob)
        .outerjoin(SimulationAccount, SimulationAccount.id == CorporateActionJob.account_id)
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


def _receipts_statement(identifiers):
    return select(*(getattr(SimulationActionEvidence, name) for name in _RECEIPT_FIELDS)).where(
        SimulationActionEvidence.id.in_(sorted(identifiers))
    )


def _receipt_id(row):
    return replay.digest(
        {"account_id": row["job_account_id"], "input_hash": _hash(row["last_input_hash"])}
    )


def _head(row, *, target, context, checked_at):
    actual, owner, instrument = account_job_alerts._visible_account(
        row, scope=target.binding.source_scope
    )
    if (
        owner != context["object_id"]
        or row["account_role"] != context["account_role"]
        or row["currency"] != context["currency"]
        or instrument != target.binding.instrument_id
        or row["status"] != "ready"
        or row["reason_code"] is not None
        or sha256(f"alerts/v1:corporate_action:{actual}".encode()).hexdigest()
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
        or not created < source_checked < next_check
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
    _hash(row["binding_hash"])
    current_hash = _hash(row["current_state_hash"])
    initial_cash = row["initial_cash"]
    if not isinstance(initial_cash, Decimal) or not initial_cash.is_finite() or initial_cash <= 0:
        raise contract.IncidentError()
    if current:
        _hash(row["head_fact_id"])
        if (
            row["head_account_id"] != actual
            or contract.integer(row["head_sequence"], positive=True) != current
            or _hash(row["head_state_hash"]) != current_hash
            or _time(row["head_processed_at"], before=source_checked) < created
        ):
            raise contract.IncidentError()
    elif any(
        row[name] is not None
        for name in (
            "head_fact_id",
            "head_account_id",
            "head_sequence",
            "head_state_hash",
            "head_processed_at",
        )
    ) or current_hash != replay.account_hash(_initial_account(row, actual, created)):
        raise contract.IncidentError()
    return actual, created, source_checked, next_check, current


def _verify(row, receipt_row, *, target, context, checked_at):
    actual, created, source_checked, next_check, revision = _head(
        row, target=target, context=context, checked_at=checked_at
    )
    receipt = SimpleNamespace(**{name: deepcopy(receipt_row[name]) for name in _RECEIPT_FIELDS})
    for name in ("covered_from", "covered_through", "available_at", "recorded_at"):
        setattr(receipt, name, _time(getattr(receipt, name)))
    payload = receipt.payload
    if (
        _hash(receipt.id) != _receipt_id(row)
        or _hash(receipt.input_hash) != _hash(row["last_input_hash"])
        or type(payload) is not dict
        or set(payload)
        != {"contract", "supplied", "registry", "finalization_approvals", "actions", "valid_until"}
        or payload["contract"] != "corporate-evidence/v1"
        or type(payload["supplied"]) is not dict
        or set(payload["supplied"]) != {"evidence", "finalizations"}
        or type(payload["registry"]) is not dict
        or set(payload["registry"]) != {"approvals", "known_cases"}
    ):
        raise contract.IncidentError()
    evidence = payload["supplied"]["evidence"]
    if (
        type(evidence) is not dict
        or set(evidence) != {"proof", "events", "known_cases"}
        or type(evidence["proof"]) is not dict
        or set(evidence["proof"]) != {field.name for field in fields(readiness.Evidence)}
    ):
        raise contract.IncidentError()
    for values in (
        payload["actions"],
        payload["finalization_approvals"],
        payload["supplied"]["finalizations"],
        payload["registry"]["approvals"],
        payload["registry"]["known_cases"],
        evidence["events"],
        evidence["known_cases"],
    ):
        if type(values) is not list or any(type(item) is not dict for item in values):
            raise contract.IncidentError()
    proof = evidence["proof"]
    valid_until = _source_time(payload["valid_until"])
    if (
        proof["complete"] is not True
        or proof["venue"] != row["instrument_id"].split(":", 1)[0]
        or proof["data_mode"] != row["data_mode"]
        or proof["access_mode"] != "free_automatic"
        or not _source_time(proof["as_of"])
        <= receipt.available_at
        <= receipt.recorded_at
        <= source_checked
        or not receipt.covered_from <= created < source_checked <= receipt.covered_through
        or not source_checked < valid_until <= receipt.covered_through
    ):
        raise contract.IncidentError()
    account = SimpleNamespace(
        id=actual,
        instrument_id=row["instrument_id"],
        currency=row["currency"],
        data_mode=row["data_mode"],
    )
    # This is pure identity/hash/metadata validation. It does not re-authorize
    # historical policies, enumerate due stages, replay facts or book anything.
    corporate_service._validate_receipt(account, receipt)
    return (
        source_checked,
        next_check,
        revision,
        CorporateReceiptReference(
            receipt_id=receipt.id,
            input_hash=receipt.input_hash,
            covered_from=receipt.covered_from,
            covered_through=receipt.covered_through,
            available_at=receipt.available_at,
            recorded_at=receipt.recorded_at,
            valid_until=valid_until,
            verification="hash_and_metadata",
        ),
    )


def _finding(target, context, fingerprint, *, checked_at, verified=None):
    source_checked, next_check, revision, receipt = verified or (None, None, None, None)
    return Finding(
        binding=target.binding,
        state="recovered" if verified else "unverified",
        source_occurred_at=source_checked,
        snapshot=CorporateSnapshot(
            contract="platform-corporate-check/v1",
            corporate=CorporateCheckEvidence(
                basis_event_id=target.event_id,
                object_id=context["object_id"],
                account_role=context["account_role"],
                currency=context["currency"],
                reference_kind=context["reference_kind"] if verified else "platform_observation",
                reference_at=context["reference_at"] if verified else checked_at,
                record_fingerprint=fingerprint,
                verification="verified" if verified else "unverified",
                reason_code="CORPORATE_RECEIPT_VERIFIED"
                if verified
                else "CORPORATE_RECOVERY_UNVERIFIED",
                source_checked_at=source_checked,
                next_check_at=next_check,
                checked_revision=revision,
                receipt=receipt,
            ),
        ),
    )


def collect_corporate_candidates(
    session, *, scope, checked_at, targets: list[IncidentRow]
) -> list[Finding]:
    """Two batched SELECTs plus fixture identity; no provider or financial writes."""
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
                or binding.source_key != "corporate_action"
            ):
                continue
            if (
                contract.binding_id(binding) != target.incident_id
                or target.recorded_at > checked_at
                or binding.source_id in wanted
            ):
                raise contract.IncidentError()
            wanted[binding.source_id] = (
                target,
                contract.financial_context(target, kind="corporate_action"),
            )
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
                    f"alerts/v1:corporate_action:{row['job_account_id']}".encode()
                ).hexdigest()
                if identity in wanted and row["status"] == "ready":
                    subjects.require_subject(session, row["instrument_id"], scope)
                    matched[identity].append(row)
            identifiers = {
                _receipt_id(row)
                for rows in matched.values()
                for row in rows
                if type(row["last_input_hash"]) is str and _HASH.fullmatch(row["last_input_hash"])
            }
            receipts = [
                dict(row) for row in session.execute(_receipts_statement(identifiers)).mappings()
            ]
        by_id = defaultdict(list)
        for receipt in receipts:
            by_id[receipt["id"]].append(receipt)
        result = []
        for identity, rows in matched.items():
            target, context = wanted[identity]
            selected = [
                receipt
                for row in rows
                if type(row["last_input_hash"]) is str and _HASH.fullmatch(row["last_input_hash"])
                for receipt in by_id[_receipt_id(row)]
            ]
            fingerprint = _fingerprint(rows, selected)
            try:
                if len(rows) != 1 or len(selected) != 1:
                    raise contract.IncidentError()
                verified = _verify(
                    rows[0], selected[0], target=target, context=context, checked_at=checked_at
                )
                if target.state == "recovered":
                    if verified[0] < context["reference_at"]:
                        raise contract.IncidentError()
                    continue
                if verified[0] <= context["reference_at"] or (
                    isinstance(target.snapshot, CorporateSnapshot)
                    and fingerprint == context["record_fingerprint"]
                ):
                    raise contract.IncidentError()
                finding = _finding(
                    target, context, fingerprint, checked_at=checked_at, verified=verified
                )
            except Exception:
                # Keep same-fingerprint rejected candidates present. The store
                # dedupes across ACK/not_reported without moving first rejection.
                finding = _finding(target, context, fingerprint, checked_at=checked_at)
            result.append(finding)
        return result
    except contract.IncidentError:
        raise
    except Exception:
        raise contract.IncidentError() from None
