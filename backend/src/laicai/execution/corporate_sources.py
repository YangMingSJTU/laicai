"""Read-only, independently approved complete company-action receipts.

No real provider or approval is installed. A scheduled payment date is not a
payment confirmation. Finalization is independently bound to the exact payload.
"""

import re
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime
from types import MappingProxyType

from laicai.execution import corporate_actions, kernel, readiness, replay, subjects
from laicai.execution.resume_gate import (
    _fixture_gate,
    _load_provider,
    registry_payload,
)


class SourceRejected(ValueError):
    def __init__(self, code):
        self.code = (
            code
            if isinstance(code, str) and re.fullmatch(r"[A-Z][A-Z0-9_]{0,63}", code)
            else "CORPORATE_PROVIDER_UNAVAILABLE"
        )
        super().__init__(self.code)


@dataclass(frozen=True)
class Finalization:
    action_id: str
    terms_hash: str
    finalized_at: datetime
    payment_confirmed_at: datetime | None = None


@dataclass(frozen=True)
class CorporateInput:
    evidence: readiness.ActionEvidence
    finalizations: tuple[Finalization, ...]


@dataclass(frozen=True)
class FinalizationApproval:
    input_hash: str
    source_id: str
    instrument_id: str
    currency: str
    approved_at: datetime
    valid_from: datetime
    valid_through: datetime


PROVIDERS: Mapping[str, object] = MappingProxyType({})
TRUSTED_REGISTRY = readiness.TrustedRegistry()
FINALIZATION_APPROVALS: tuple[FinalizationApproval, ...] = ()


def input_digest(value):
    return replay.digest(registry_payload(value))


def _time(value):
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise SourceRejected("CORPORATE_TIME_INVALID")
    return value


def validate(supplied, *, row, identity, now, registry, finalization_approvals):
    """Pure source gate; all policy is captured before calling the adapter."""
    _time(now)
    try:
        subjects.require_mode(row.instrument_id, row.data_mode)
        if identity.id != row.instrument_id or identity.currency != row.currency:
            raise subjects.SubjectRejected()
    except subjects.SubjectRejected:
        raise SourceRejected("CORPORATE_INPUT_INVALID") from None
    if not isinstance(supplied, CorporateInput) or not isinstance(
        supplied.evidence, readiness.ActionEvidence
    ):
        raise SourceRejected("CORPORATE_INPUT_INVALID")
    item = supplied.evidence
    request = readiness.ReadinessRequest(
        identity.id,
        identity.venue,
        identity.currency,
        identity.timezone,
        row.data_mode,
        now,
        row.created_at,
        now,
        now,
        row.data_mode == "fixture",
    )
    reasons = []
    try:
        approval, expires = readiness._common(
            "actions",
            item,
            request,
            registry,
            reasons.append,
            coverage_window=(row.created_at, now),
        )
        readiness._actions(item, request, approval, registry, reasons.append)
    except (ValueError, TypeError, AttributeError, ArithmeticError):
        raise SourceRejected("CORPORATE_INPUT_INVALID") from None
    if reasons:
        raise SourceRejected(reasons[0])
    if expires is None or now >= expires:
        raise SourceRejected("CORPORATE_APPROVAL_EXPIRED")
    if not isinstance(supplied.finalizations, tuple) or len(supplied.finalizations) != len(
        item.events
    ):
        raise SourceRejected("ACTION_FINALIZATIONS_INCOMPLETE")
    finals = {}
    for final in supplied.finalizations:
        if not isinstance(final, Finalization) or final.action_id in finals:
            raise SourceRejected("ACTION_FINALIZATION_INVALID")
        finals[final.action_id] = final
    for event in item.events:
        if not isinstance(event, (kernel.Dividend, readiness.SplitEvent)):
            raise SourceRejected("ACTION_UNSUPPORTED")
        final = finals.get(event.action_id)
        if final is None or final.terms_hash != corporate_actions.terms_hash(event):
            raise SourceRejected("ACTION_FINALIZATION_TERMS_MISMATCH")
        if not event.available_at <= _time(final.finalized_at) <= item.proof.available_at:
            raise SourceRejected("ACTION_TERMS_NOT_FINAL")
        if final.payment_confirmed_at is not None and (
            not isinstance(event, kernel.Dividend)
            or not max(event.pay_at, final.finalized_at)
            <= _time(final.payment_confirmed_at)
            <= item.proof.available_at
        ):
            raise SourceRejected("ACTION_PAYMENT_CONFIRMATION_INVALID")
    matching = [
        approval
        for approval in finalization_approvals
        if isinstance(approval, FinalizationApproval)
        and (approval.input_hash, approval.source_id, approval.instrument_id, approval.currency)
        == (input_digest(supplied), item.proof.source_id, row.instrument_id, row.currency)
    ]
    if len(matching) != 1:
        raise SourceRejected("ACTION_FINALIZATION_NOT_APPROVED")
    final_policy = matching[0]
    if not (
        _time(final_policy.approved_at) <= now
        and _time(final_policy.valid_from)
        <= row.created_at
        < now
        < _time(final_policy.valid_through)
    ):
        raise SourceRejected("ACTION_FINALIZATION_APPROVAL_EXPIRED")
    payload = {
        "contract": "corporate-evidence/v1",
        "supplied": registry_payload(supplied),
        "registry": registry_payload(registry),
        "finalization_approvals": registry_payload(tuple(matching)),
        "actions": [corporate_actions.action_payload(event) for event in item.events],
        "valid_until": replay.encode(min(expires, final_policy.valid_through)),
    }
    return supplied, payload


def load(session, row, *, now):
    try:
        identity = _fixture_gate(session, row)
        # An adapter cannot grant itself permission, even by mutating globals.
        registry = deepcopy(TRUSTED_REGISTRY)
        finalization_approvals = deepcopy(FINALIZATION_APPROVALS)
        provider = PROVIDERS.get(row.instrument_id)
        if provider is None:
            raise SourceRejected("CORPORATE_EVIDENCE_MISSING")
        supplied = _load_provider(session, row, now, provider)
        return validate(
            supplied,
            row=row,
            identity=identity,
            now=now,
            registry=registry,
            finalization_approvals=finalization_approvals,
        )
    except SourceRejected:
        raise
    except Exception as error:
        code = getattr(error, "code", "CORPORATE_PROVIDER_UNAVAILABLE")
        raise SourceRejected(code) from None
