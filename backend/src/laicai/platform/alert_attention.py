"""Current attention is a read projection, never a rewrite of source outcomes."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from laicai.platform import alerts
from laicai.platform.alert_schemas import (
    AlertItem,
    AttentionItem,
    AttentionWindow,
    DecisionAttentionEvidence,
    Scope,
)
from laicai.platform.incident_contract import digest


@dataclass(frozen=True)
class VerifiedDecisionWindow:
    reference: AttentionWindow
    successor_missing: bool


@dataclass(frozen=True)
class VerifiedDecisionContext:
    account_id: str
    release_id: str
    instrument_id: str
    account_revision: int
    head_fact_id: str
    head_state_hash: str
    control_fact_id: str
    control_processed_at: datetime
    desired_state: Literal["running", "paused", "stopped"]
    archived: bool
    current_resume_fact_id: str
    windows: tuple[VerifiedDecisionWindow, ...]
    context_fingerprint: str
    observed_at: tuple[datetime, ...] = ()


@dataclass(frozen=True)
class AttentionBatch:
    items: tuple[AttentionItem, ...]
    context_digest: str
    observed_at: tuple[datetime, ...]


def _clock(value, checked_at):
    if not isinstance(value, datetime) or value.utcoffset() != timedelta(0) or value > checked_at:
        raise alerts.AlertsInvalid()


def _ordered(windows):
    return sorted(windows, key=lambda window: (window.decision_close, window.window_id))


def _context(value, *, account_id, scope, checked_at):
    if (
        not isinstance(value, VerifiedDecisionContext)
        or value.account_id != account_id
        or type(value.windows) is not tuple
        or type(value.observed_at) is not tuple
        or alerts._instrument(value.instrument_id, scope) is None
    ):
        raise alerts.AlertsInvalid()
    windows = []
    for item in value.windows:
        if not isinstance(item, VerifiedDecisionWindow) or type(item.successor_missing) is not bool:
            raise alerts.AlertsInvalid()
        reference = AttentionWindow.model_validate(item.reference.model_dump())
        _clock(reference.created_at, checked_at)
        if item.successor_missing and reference.status not in {"submitted", "no_trade", "missed"}:
            raise alerts.AlertsInvalid()
        windows.append(reference)
    if (
        not windows
        or len({item.window_id for item in windows}) != len(windows)
        or len({(item.resume_fact_id, item.decision_close) for item in windows}) != len(windows)
    ):
        raise alerts.AlertsInvalid()
    current = [item for item in windows if item.resume_fact_id == value.current_resume_fact_id]
    live = [item for item in current if item.status != "superseded"]
    if not current or (value.desired_state == "running" and not value.archived and not live):
        raise alerts.AlertsInvalid()
    frontier = _ordered(live or current)[-1]
    # Reuse the closed public contract to validate identifiers and strict scalars.
    DecisionAttentionEvidence(
        account_id=value.account_id,
        account_revision=value.account_revision,
        head_fact_id=value.head_fact_id,
        head_state_hash=value.head_state_hash,
        control_fact_id=value.control_fact_id,
        control_processed_at=value.control_processed_at,
        desired_state=value.desired_state,
        archived=value.archived,
        current_resume_fact_id=value.current_resume_fact_id,
        original_window_id=windows[0].window_id,
        original_resume_fact_id=windows[0].resume_fact_id,
        frontier=frontier,
        successor=None,
        context_fingerprint=value.context_fingerprint,
    )
    # release_id is private but must still be a canonical UUID, not a raw label.
    from laicai.platform.decision_window_alerts import _uuid

    _uuid(value.release_id)
    _clock(value.control_processed_at, checked_at)
    for observed in value.observed_at:
        _clock(observed, checked_at)
    return windows, frontier


def _decision(item, context, *, scope, checked_at):
    subject = item.decision_window
    if subject is None:
        raise alerts.AlertsInvalid()
    windows, frontier = _context(
        context, account_id=item.object_id, scope=scope, checked_at=checked_at
    )
    original = next((window for window in windows if window.window_id == subject.window_id), None)
    registration = next(
        (window for window in context.windows if window.reference.window_id == subject.window_id),
        None,
    )
    if (
        original is None
        or registration is None
        or subject.release_id != context.release_id
        or item.instrument_id != context.instrument_id
        or subject.resume_fact_id != original.resume_fact_id
        or item.source_status != original.status
        or subject.decision_close != original.decision_close
        or subject.window_start != original.window_start
        or subject.window_end != original.window_end
        or subject.next_check_at != original.next_check_at
        or subject.successor_missing != registration.successor_missing
    ):
        raise alerts.AlertsInvalid()
    successors = _ordered(
        [
            window
            for window in windows
            if window.resume_fact_id == original.resume_fact_id
            and window.decision_close > original.decision_close
            and window.status != "superseded"
        ]
    )
    successor = successors[0] if successors else None
    evidence = DecisionAttentionEvidence(
        account_id=context.account_id,
        account_revision=context.account_revision,
        head_fact_id=context.head_fact_id,
        head_state_hash=context.head_state_hash,
        control_fact_id=context.control_fact_id,
        control_processed_at=context.control_processed_at,
        desired_state=context.desired_state,
        archived=context.archived,
        current_resume_fact_id=context.current_resume_fact_id,
        original_window_id=original.window_id,
        original_resume_fact_id=original.resume_fact_id,
        frontier=frontier,
        successor=successor,
        context_fingerprint=context.context_fingerprint,
    )
    state = None
    if context.desired_state != "running" or context.archived:
        reason = "ACCOUNT_INACTIVE"
    elif original.resume_fact_id != context.current_resume_fact_id:
        reason = "OLD_RESUME_EPOCH"
    elif original.status in {"waiting", "waiting_input", "blocked"}:
        # An unfinished old window stays actionable even if a newer one exists.
        if checked_at >= original.window_end:
            state, reason = "active", "CURRENT_WINDOW_OVERDUE"
        elif item.state == "waiting":
            state, reason = "waiting", "CURRENT_WINDOW_WAITING"
        else:
            state, reason = "active", "CURRENT_WINDOW_ACTIVE"
    elif subject.successor_missing:
        if successor is not None:
            reason = "SUCCESSOR_REGISTERED"
        else:
            state, reason = "active", "CURRENT_SUCCESSOR_GAP"
    else:
        # Absence alone is not permission to invent another scheduling failure.
        reason = "HISTORICAL_WINDOW"
    return AttentionItem(
        alert_id=item.id,
        state=state,
        historical_missed=item.source_status == "missed",
        reason_code=reason,
        evidence=evidence,
    )


def build_attention(
    items: list[AlertItem],
    *,
    scope: Scope,
    checked_at: datetime,
    contexts: Mapping[str, VerifiedDecisionContext] | None = None,
) -> AttentionBatch:
    """Project the full candidate batch; raw reminders and ledger snapshots stay intact."""
    from laicai.platform.alert_pages import validate_batch

    try:
        if type(items) is not list:
            raise alerts.AlertsInvalid()
        parsed = validate_batch(
            [item.model_dump() if isinstance(item, AlertItem) else item for item in items],
            scope=scope,
            now=checked_at,
        )
        supplied = {} if contexts is None else dict(contexts)
        required = {item.object_id for item in parsed if item.kind == "decision_window"}
        if set(supplied) != required:
            raise alerts.AlertsInvalid()
        projected = []
        for item in parsed:
            if item.kind == "decision_window":
                projected.append(
                    _decision(item, supplied[item.object_id], scope=scope, checked_at=checked_at)
                )
                continue
            historical = (
                item.kind in {"market_research", "registered_observation", "backtest"}
                and item.source_status == "missed"
            )
            state = item.state if item.state in {"active", "waiting"} and not historical else None
            projected.append(
                AttentionItem(
                    alert_id=item.id,
                    state=state,
                    historical_missed=historical,
                    reason_code="HISTORICAL_MISSED"
                    if historical
                    else "SOURCE_ACTIVE"
                    if state == "active"
                    else "SOURCE_WAITING"
                    if state == "waiting"
                    else "SOURCE_TERMINAL",
                    evidence=None,
                )
            )
        context_digest = digest(
            {
                "contract": "platform-alert-attention-context-batch/v1",
                "scope": scope,
                "accounts": [
                    {
                        "account_id": context.account_id,
                        "release_id": context.release_id,
                        "instrument_id": context.instrument_id,
                        "account_revision": context.account_revision,
                        "head_fact_id": context.head_fact_id,
                        "head_state_hash": context.head_state_hash,
                        "control_fact_id": context.control_fact_id,
                        "control_processed_at": context.control_processed_at.isoformat(),
                        "desired_state": context.desired_state,
                        "archived": context.archived,
                        "current_resume_fact_id": context.current_resume_fact_id,
                        "context_fingerprint": context.context_fingerprint,
                        "windows": [
                            {
                                "reference": window.reference.model_dump(mode="json"),
                                "successor_missing": window.successor_missing,
                            }
                            for window in sorted(
                                context.windows, key=lambda entry: entry.reference.window_id
                            )
                        ],
                    }
                    for _, context in sorted(supplied.items())
                ],
            }
        )
        observed = tuple(
            sorted(
                {
                    clock
                    for context in supplied.values()
                    for clock in (
                        *context.observed_at,
                        context.control_processed_at,
                        *(window.reference.created_at for window in context.windows),
                    )
                }
            )
        )
        return AttentionBatch(tuple(projected), context_digest, observed)
    except Exception:
        raise alerts.AlertsInvalid() from None
