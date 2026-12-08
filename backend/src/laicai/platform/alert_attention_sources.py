"""Verified read-only attention inputs, never scheduling or financial commands.

The caller owns a REPEATABLE READ READ ONLY transaction. Full account reconstruction
also reads commands, releases and necessary pair/action references; this is not a
two-query shortcut. Only controlled references and opaque context digests escape.
"""

from copy import deepcopy
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from sqlalchemy import select

from laicai.execution import accounts, decision_jobs, replay, subjects
from laicai.execution.models import SimulationAccount, SimulationDecisionWindow
from laicai.platform import alerts, decision_window_alerts
from laicai.platform.alert_schemas import AlertItem, AttentionWindow, Scope
from laicai.platform.financial_alert_subjects import require_catalog
from laicai.research.strategies.models import StrategyRelease

if TYPE_CHECKING:
    from laicai.platform.alert_attention import AttentionBatch, VerifiedDecisionContext

_WINDOW_FIELDS = tuple(column.name for column in SimulationDecisionWindow.__table__.columns)
_WINDOW_CLOCKS = (
    "created_at",
    "decision_close",
    "window_start",
    "window_end",
    "opens_at",
    "execution_closes_at",
    "next_check_at",
    "last_checked_at",
)


def _time(value, *, checked_at=None):
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise alerts.AlertsInvalid()
    result = value.astimezone(UTC)
    if checked_at is not None and result > checked_at:
        raise alerts.AlertsInvalid()
    return result


def _count(value):
    if type(value) is not int or not 0 <= value <= 9007199254740991:
        raise alerts.AlertsInvalid()
    return value


def _window_copy(window):
    values = {name: deepcopy(getattr(window, name)) for name in _WINDOW_FIELDS}
    for name in _WINDOW_CLOCKS:
        if values[name] is not None:
            values[name] = _time(values[name])
    return values


def _validate_window(values, *, row, release, facts_by_id, checked_at):
    """Pure equivalent of locked_window's binding predicates, without its lock."""
    fact = facts_by_id.get(values["resume_fact_id"])
    if fact is None or fact.operation != "resume" or fact.account_id != row.id:
        raise alerts.AlertsInvalid()
    supplied = {
        **values,
        "actual_account_id": row.id,
        "account_role": row.role,
        "data_mode": row.data_mode,
        "instrument_id": row.instrument_id,
        "currency": row.currency,
        "account_release_id": row.release_id,
        "account_created_at": _time(row.created_at, checked_at=checked_at),
        "stored_release_id": release.id,
        "release_published_at": _time(release.published_at, checked_at=checked_at),
        "resume_id": fact.id,
        "resume_account_id": fact.account_id,
        "resume_operation": fact.operation,
        "resume_processed_at": _time(fact.processed_at, checked_at=checked_at),
    }
    _, _, _, _, _, created, times = decision_window_alerts._binding(
        supplied, scope=row.data_mode, checked_at=checked_at
    )
    config, rules = decision_jobs._config(row)
    calendar = replay.decode_calendar(values["calendar"])
    if (
        values["calendar"] != fact.payload["proof"]["calendar"]
        or replay.digest(values["calendar"]) != values["calendar_hash"]
        or decision_jobs.window_values(calendar, config, rules, values["decision_close"])
        != {
            "closes_at": times["decision_close"],
            **{k: v for k, v in times.items() if k != "decision_close"},
        }
        or values["decision_close"]
        != next(item.closes_at for item in calendar.sessions if item.closes_at > created)
    ):
        raise alerts.AlertsInvalid()
    status, successor = values["status"], values["successor_reason_code"]
    if (
        type(status) is not str
        or status not in decision_window_alerts._STATUSES
        or successor not in (None, "NEXT_COVERAGE_MISSING")
        or (successor is not None and status not in {"submitted", "no_trade", "missed"})
    ):
        raise alerts.AlertsInvalid()
    if status == "superseded":
        # Supersession may precede the original start; it is never a continuation
        # witness. Preserve that fact rather than borrowing terminal trade rules.
        last = _time(values["last_checked_at"], checked_at=checked_at)
        if last < created or values["next_check_at"] is not None or values["order_id"] is not None:
            raise alerts.AlertsInvalid()
    else:
        decision_window_alerts._diagnostic(supplied, times, created=created, checked_at=checked_at)
    return supplied


def _context(session, row, windows, *, scope, checked_at):
    from laicai.platform.alert_attention import VerifiedDecisionContext, VerifiedDecisionWindow

    if (
        row.role != "strategy"
        or row.data_mode != scope
        or alerts._instrument(row.instrument_id, scope) is None
    ):
        raise alerts.AlertsInvalid()
    decision_window_alerts._uuid(row.id)
    decision_window_alerts._uuid(row.release_id)
    _count(row.revision)
    _time(row.created_at, checked_at=checked_at)
    account, facts, archived = accounts._reconstruct(session, row, verify_cache=True)
    if (
        not facts
        or row.revision != len(facts)
        or type(archived) is not bool
        or archived != row.archived
        or account.desired_state not in {"running", "paused", "stopped"}
    ):
        raise alerts.AlertsInvalid()
    observed = [_time(row.created_at, checked_at=checked_at)]
    by_id = {}
    for sequence, fact in enumerate(facts, start=1):
        if fact.account_id != row.id or fact.sequence != sequence or fact.id in by_id:
            raise alerts.AlertsInvalid()
        decision_window_alerts._hash(fact.id)
        decision_window_alerts._hash(fact.result_hash)
        observed.append(_time(fact.processed_at, checked_at=checked_at))
        by_id[fact.id] = fact
    head = facts[-1]
    if head.result_hash != row.state_hash:
        raise alerts.AlertsInvalid()
    resume = next((fact for fact in reversed(facts) if fact.operation == "resume"), None)
    state_control = next(
        (fact for fact in reversed(facts) if fact.operation in {"state", "resume"}), None
    )
    control = next(
        (fact for fact in reversed(facts) if fact.operation in {"state", "resume", "archive"}), None
    )
    if (
        resume is None
        or state_control is None
        or control is None
        or (
            ("running" if state_control.operation == "resume" else state_control.payload["state"])
            != account.desired_state
        )
    ):
        raise alerts.AlertsInvalid()
    release = session.get(StrategyRelease, row.release_id)
    if release is None:
        raise alerts.AlertsInvalid()
    observed.append(_time(release.published_at, checked_at=checked_at))
    copied = [_window_copy(window) for window in windows]
    if len({value["id"] for value in copied}) != len(copied):
        raise alerts.AlertsInvalid()
    supplied, verified = {}, []
    for value in copied:
        raw = _validate_window(
            value, row=row, release=release, facts_by_id=by_id, checked_at=checked_at
        )
        supplied[value["id"]] = raw
        observed.append(value["created_at"])
        if value["last_checked_at"] is not None:
            observed.append(value["last_checked_at"])
        verified.append(
            VerifiedDecisionWindow(
                reference=AttentionWindow(
                    window_id=value["id"],
                    resume_fact_id=value["resume_fact_id"],
                    created_at=value["created_at"],
                    decision_close=value["decision_close"],
                    window_start=value["window_start"],
                    window_end=value["window_end"],
                    status=value["status"],
                    next_check_at=value["next_check_at"],
                ),
                successor_missing=value["successor_reason_code"] is not None,
            )
        )
    current = [value for value in verified if value.reference.resume_fact_id == resume.id]
    if not current or (
        account.desired_state == "running"
        and not archived
        and not any(value.reference.status != "superseded" for value in current)
    ):
        raise alerts.AlertsInvalid()
    fingerprint = replay.digest(
        {
            "contract": "platform-alert-attention-context/v1",
            "account_id": row.id,
            "release_id": row.release_id,
            "instrument_id": row.instrument_id,
            "binding_hash": row.binding_hash,
            "account_revision": row.revision,
            "head_fact_id": head.id,
            "head_state_hash": row.state_hash,
            "head_processed_at": _time(head.processed_at),
            "control_fact_id": control.id,
            "control_processed_at": _time(control.processed_at),
            "desired_state": account.desired_state,
            "archived": archived,
            "current_resume_fact_id": resume.id,
            "windows": sorted(copied, key=lambda value: (value["decision_close"], value["id"])),
        }
    )
    context = VerifiedDecisionContext(
        account_id=row.id,
        release_id=row.release_id,
        instrument_id=row.instrument_id,
        account_revision=row.revision,
        head_fact_id=head.id,
        head_state_hash=row.state_hash,
        control_fact_id=control.id,
        control_processed_at=_time(control.processed_at),
        desired_state=account.desired_state,
        archived=archived,
        current_resume_fact_id=resume.id,
        windows=tuple(verified),
        context_fingerprint=fingerprint,
        observed_at=tuple(sorted(set(observed))),
    )
    return context, supplied, observed


def load_attention(
    session, *, scope: Scope, checked_at: datetime, items: list[AlertItem]
) -> "AttentionBatch":
    """Read each affected account once, including normal windows omitted by alerts."""
    from laicai.platform.alert_attention import AttentionBatch, build_attention

    try:
        if (
            type(scope) is not str
            or scope not in {"real", "fixture"}
            or not isinstance(checked_at, datetime)
            or checked_at.utcoffset() != timedelta(0)
            or type(items) is not list
        ):
            raise alerts.AlertsInvalid()
        parsed = [AlertItem.model_validate(item) for item in items]
        contexts: dict[str, VerifiedDecisionContext] = {}
        observed = []
        with session.no_autoflush:
            try:
                subjects.require_database(session, scope)
            except subjects.SubjectRejected:
                if scope == "fixture":
                    raise decision_window_alerts.DecisionWindowScopeRejected() from None
                raise alerts.AlertsInvalid() from None
            decisions = [item for item in parsed if item.kind == "decision_window"]
            if decisions:
                needed = {item.object_id for item in decisions}
                rows = list(
                    session.scalars(
                        select(SimulationAccount).where(SimulationAccount.id.in_(needed))
                    )
                )
                if {row.id for row in rows} != needed or len(rows) != len(needed):
                    raise alerts.AlertsInvalid()
                require_catalog(session, scope, [(row.instrument_id, row.currency) for row in rows])
                windows = list(
                    session.scalars(
                        select(SimulationDecisionWindow)
                        .where(SimulationDecisionWindow.account_id.in_(needed))
                        .order_by(
                            SimulationDecisionWindow.decision_close, SimulationDecisionWindow.id
                        )
                    )
                )
                if any(window.account_id not in needed for window in windows):
                    raise alerts.AlertsInvalid()
                for row in rows:
                    context, supplied, clocks = _context(
                        session,
                        row,
                        [window for window in windows if window.account_id == row.id],
                        scope=scope,
                        checked_at=checked_at,
                    )
                    contexts[row.id] = context
                    observed.extend(clocks)
                    for item in decisions:
                        if item.object_id != row.id:
                            continue
                        raw = supplied.get(item.decision_window.window_id)
                        if (
                            raw is None
                            or AlertItem.model_validate(
                                decision_window_alerts._project(
                                    raw, scope=scope, checked_at=checked_at
                                )
                            )
                            != item
                        ):
                            raise alerts.AlertsInvalid()
            batch = build_attention(parsed, scope=scope, checked_at=checked_at, contexts=contexts)
        return AttentionBatch(
            items=batch.items,
            context_digest=batch.context_digest,
            observed_at=tuple(sorted(set((*batch.observed_at, *observed)))),
        )
    except decision_window_alerts.DecisionWindowScopeRejected:
        raise
    except Exception:
        raise alerts.AlertsInvalid() from None
