"""Server-only mode-bound resume prerequisites and original-window revalidation.

Providers load evidence; they cannot approve it, backdate the clock, mutate the
account transaction, or turn a fixture into a live source. No provider is enabled
by default. A successful proof expresses readiness, not worker liveness.
"""

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass, fields, is_dataclass, replace
from datetime import datetime, timedelta
from decimal import Decimal
from types import MappingProxyType
from typing import Protocol
from zoneinfo import ZoneInfo

from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from laicai.execution import kernel, readiness, replay, subjects
from laicai.market.models import BarRevision, DataSnapshot, Instrument, SnapshotBar
from laicai.research.strategies.schemas import StrategyConfig


class ResumeRejected(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class AccountContext:
    """Detached provider input, with no reference to the outer ORM identity map."""

    id: str
    release_id: str
    instrument_id: str
    currency: str
    data_mode: str
    initial_cash: Decimal
    created_at: datetime
    binding: dict
    binding_hash: str
    revision: int
    state_hash: str
    projection: dict
    archived: bool


class ResumeProvider(Protocol):
    def __call__(
        self, session: Session, row: AccountContext, now: datetime
    ) -> tuple[readiness.ReadinessRequest, readiness.EvidenceBundle]: ...


PROVIDERS: Mapping[str, ResumeProvider] = MappingProxyType({})
TRUSTED_REGISTRY = readiness.TrustedRegistry()
_WINDOW_FIELDS = {"closes_at", "window_start", "window_end", "opens_at", "execution_closes_at"}


def registry_payload(value):
    """Exact policy hash, including subsecond freshness without float conversion."""
    if isinstance(value, timedelta):
        return {"microseconds": (value.days * 86400 + value.seconds) * 1000000 + value.microseconds}
    if is_dataclass(value) and not isinstance(value, type):
        return {field.name: registry_payload(getattr(value, field.name)) for field in fields(value)}
    if isinstance(value, dict):
        return {key: registry_payload(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [registry_payload(item) for item in value]
    return replay.encode(value)


def _time(value):
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ResumeRejected("RESUME_TIME_INVALID")
    return value


def _fixture_gate(session: Session, row) -> Instrument:
    """Original private entry name; admission now follows the frozen account mode."""
    try:
        return subjects.source_subject(session, row)
    except subjects.SubjectRejected as error:
        raise ResumeRejected(error.code) from None


def _load_provider(session, row, now, provider):
    context = AccountContext(
        **{field.name: deepcopy(getattr(row, field.name)) for field in fields(AccountContext)}
    )
    # An independent connection preserves the caller's account write transaction.
    # Binding a Session to an external transaction also prevents provider commit()
    # from silently dropping the read-only protection and starting a writable one.
    engine = session.get_bind().engine
    try:
        with engine.connect() as connection, connection.begin():
            connection.execute(text("SET TRANSACTION READ ONLY"))
            with Session(bind=connection, join_transaction_mode="rollback_only") as loader:
                return deepcopy(provider(loader, context, now))
    except SQLAlchemyError:
        raise ResumeRejected("RESUME_PROVIDER_STORAGE_UNAVAILABLE") from None
    except Exception:
        # Never expose provider exceptions, SQL, secrets, or source payloads.
        raise ResumeRejected("RESUME_PROVIDER_UNAVAILABLE") from None


def _bound_inputs(supplied, identity, now):
    if not isinstance(supplied, tuple) or len(supplied) != 2:
        raise ResumeRejected("RESUME_PROVIDER_INPUT_INVALID")
    request, bundle = supplied
    if not isinstance(request, readiness.ReadinessRequest) or not isinstance(
        bundle, readiness.EvidenceBundle
    ):
        raise ResumeRejected("RESUME_PROVIDER_INPUT_INVALID")
    mode = subjects.mode_for(identity.id)
    if (
        request.instrument_id,
        request.venue,
        request.currency,
        request.timezone,
        request.data_mode,
        request.test_scope,
    ) != (
        identity.id,
        identity.venue,
        identity.currency,
        identity.timezone,
        mode,
        mode == "fixture",
    ):
        raise ResumeRejected("RESUME_PROVIDER_IDENTITY_MISMATCH")
    if type(request.test_scope) is not bool:
        raise ResumeRejected("RESUME_PROVIDER_IDENTITY_MISMATCH")
    return replace(request, checked_at=now), bundle


def _decision(calendar, rules, config, close):
    if not any(item.closes_at == close for item in calendar.sessions):
        raise ResumeRejected("RESUME_DECISION_MISSING")
    try:
        following = kernel.next_legal_session(close, calendar)
    except ValueError:
        raise ResumeRejected("RESUME_EXECUTION_SESSION_MISSING") from None
    start = close + timedelta(minutes=config.timing.delay_minutes)
    cutoff = following.opens_at - timedelta(minutes=rules.cutoff_minutes)
    end = min(close + timedelta(minutes=config.timing.deadline_minutes), cutoff)
    # Never skip the original next opening just to obtain a more convenient one.
    if not start < end or not start < following.opens_at:
        raise ResumeRejected("RESUME_SUBMISSION_WINDOW_EMPTY")
    return {
        "closes_at": close,
        "window_start": start,
        "window_end": end,
        "opens_at": following.opens_at,
        "execution_closes_at": following.closes_at,
    }


def _window(calendar, rules, config, now, supplied):
    if supplied is None:
        close = next((item.closes_at for item in calendar.sessions if item.closes_at > now), None)
        if close is None:
            raise ResumeRejected("RESUME_FUTURE_DECISION_MISSING")
        return _decision(calendar, rules, config, close)
    try:
        if not isinstance(supplied, dict) or set(supplied) != _WINDOW_FIELDS:
            raise ValueError("window required")
        decoded = {key: replay._timestamp(value) for key, value in supplied.items()}
    except (ValueError, TypeError):
        raise ResumeRejected("RESUME_SUBMISSION_WINDOW_INVALID") from None
    expected = _decision(calendar, rules, config, decoded["closes_at"])
    if decoded != expected:
        raise ResumeRejected("RESUME_SUBMISSION_WINDOW_CHANGED")
    cutoff = expected["opens_at"] - timedelta(minutes=rules.cutoff_minutes)
    if not expected["window_start"] <= now < expected["window_end"] or now >= cutoff:
        raise ResumeRejected("RESUME_SUBMISSION_WINDOW_EXPIRED")
    return expected


def _snapshot_matches(session, snapshot_id, row, request, bundle, window, now):
    if not isinstance(snapshot_id, str) or not snapshot_id:
        raise ResumeRejected("RESUME_SNAPSHOT_REQUIRED")
    snapshot = session.get(DataSnapshot, snapshot_id)
    zone = ZoneInfo(request.timezone)
    close = window["closes_at"]
    if (
        snapshot is None
        or snapshot.instrument_id != row.instrument_id
        or snapshot.data_mode != row.data_mode
        or snapshot.decision_date != close.astimezone(zone).date()
        or not close <= snapshot.cutoff <= now
        or request.history_end != close
        or not isinstance(snapshot.quality, dict)
        or snapshot.quality.get("status") != "valid"
    ):
        raise ResumeRejected("RESUME_SNAPSHOT_WINDOW_MISMATCH")
    bars = session.execute(
        select(SnapshotBar.position, BarRevision)
        .join(BarRevision, SnapshotBar.bar_id == BarRevision.id)
        .where(SnapshotBar.snapshot_id == snapshot.id)
        .order_by(SnapshotBar.position)
    ).all()
    samples = bundle.market.samples
    if len(bars) != len(samples) or [position for position, _ in bars] != list(range(len(bars))):
        raise ResumeRejected("RESUME_SNAPSHOT_MARKET_MISMATCH")
    # Every strategy/planning/liquidity input must be the exact approved revision.
    # This intentionally narrow v3 fixture contract supports completed_at equal
    # to the session close; it does not infer normalization of delayed bars.
    for (_, bar), sample in zip(bars, samples, strict=True):
        if (
            bar.instrument_id != row.instrument_id
            or bar.data_mode != row.data_mode
            or bar.currency != row.currency
            or bar.price_basis != "unadjusted"
            or bar.volume_unit != "share"
            or bar.trading_date != sample.closes_at.astimezone(zone).date()
            or bar.completed_at != sample.closes_at
            or bar.received_at != sample.recorded_at
            or (bar.source_published_at or bar.received_at) != sample.available_at
            or bar.open != sample.open
            or bar.close != sample.close
            or bar.volume != sample.volume
            or bar.received_at > snapshot.cutoff
        ):
            raise ResumeRejected("RESUME_SNAPSHOT_MARKET_MISMATCH")


def _evaluate(session, row, account, now, supplied_window, *, desired_state, snapshot_id=None):
    _time(now)
    if row.archived is not False or account.desired_state != desired_state:
        raise ResumeRejected("RESUME_ACCOUNT_STATE_INVALID")
    if account.issues or any(order.status in ("accepted", "pending") for order in account.orders):
        raise ResumeRejected("RESUME_ACCOUNT_UNSETTLED")
    if (
        account.account_id != row.id
        or account.currency != row.currency
        or account.created_at > now
        or replay.account_hash(account) != row.state_hash
        or type(row.revision) is not int
        or row.revision < 0
    ):
        raise ResumeRejected("RESUME_ACCOUNT_BINDING_INVALID")
    identity = _fixture_gate(session, row)
    try:
        subjects.require_execution(identity, row.data_mode)
    except subjects.SubjectRejected as error:
        raise ResumeRejected(error.code) from None
    try:
        config = StrategyConfig.model_validate(row.binding["config"])
        rules = replay.decode_rules(row.binding["rules"])
        if config.instrument_ids != (row.instrument_id,) or rules.currency != row.currency:
            raise ValueError("binding mismatch")
    except (ValueError, TypeError, KeyError):
        raise ResumeRejected("RESUME_ACCOUNT_BINDING_INVALID") from None
    # Capture the service policy before invoking an adapter. Adapter output never
    # populates this registry, including for apparently complete empty action data.
    registry = deepcopy(TRUSTED_REGISTRY)
    provider = PROVIDERS.get(row.instrument_id)
    if provider is None:
        raise ResumeRejected("RESUME_EVIDENCE_MISSING")
    request, bundle = _bound_inputs(_load_provider(session, row, now, provider), identity, now)
    report = readiness.check_readiness(request, bundle, registry)
    if (
        not subjects.ready_report(report, row.data_mode)
        or report.checked_at != now
        or report.reasons
        or len(report.capabilities) != 4
        or {item.category for item in report.capabilities} != set(readiness.CATEGORIES)
        or any(item.status != "ready" for item in report.capabilities)
        or report.execution_code_hash != readiness.EXECUTION_CODE_HASH
    ):
        raise ResumeRejected("RESUME_READINESS_BLOCKED")
    if report.valid_until is None or not now < report.valid_until:
        raise ResumeRejected("RESUME_EVIDENCE_EXPIRED")
    if replay.encode(bundle.rules.rules) != replay.encode(rules):
        raise ResumeRejected("RESUME_RULES_CHANGED")
    if len(bundle.market.samples) < config.minimum_history:
        raise ResumeRejected("RESUME_HISTORY_INSUFFICIENT")
    calendar = replay.decode_calendar(replay.encode(bundle.calendar.calendar))
    window = _window(calendar, rules, config, now, supplied_window)
    if request.execution_end < window["execution_closes_at"]:
        raise ResumeRejected("RESUME_EXECUTION_COVERAGE_INCOMPLETE")
    if supplied_window is not None:
        _snapshot_matches(session, snapshot_id, row, request, bundle, window, now)
    from laicai.execution import corporate_actions

    if corporate_actions.coverage_status(account, bundle.actions.events):
        raise ResumeRejected("RESUME_CORPORATE_ACTION_UNACCOUNTED")
    exposed = any(
        event.instrument_id == row.instrument_id and event.quantity > 0 for event in account.events
    ) or bool(account.entitlements)
    known_ids = {event.action_id for event in bundle.actions.events}
    if not {item.dividend.action_id for item in account.entitlements} <= known_ids:
        raise ResumeRejected("RESUME_CORPORATE_ACTION_UNACCOUNTED")
    for event in bundle.actions.events:
        effective = event.record_at if isinstance(event, kernel.Dividend) else event.effective_at
        if event.instrument_id != row.instrument_id or effective < account.created_at:
            continue
        if effective <= window["execution_closes_at"] and exposed:
            # No unnecessary permanent ban after a correctly settled action.
            # Future due phases still fence this original execution window.
            if (
                isinstance(event, readiness.UnsupportedAction)
                or not corporate_actions.phase_status(
                    account, event, window["execution_closes_at"]
                )["complete"]
            ):
                raise ResumeRejected("RESUME_CORPORATE_ACTION_UNACCOUNTED")
        if (
            isinstance(event, readiness.SplitEvent)
            and effective <= window["opens_at"]
            and any(sample.closes_at < effective for sample in bundle.market.samples)
        ):
            raise ResumeRejected("ACTION_PRICE_UNIT_MISMATCH")
    return {
        "contract": "account-resume/v1",
        "account_id": row.id,
        "release_id": row.release_id,
        "instrument_id": row.instrument_id,
        "currency": row.currency,
        "data_mode": row.data_mode,
        "revision": row.revision,
        "state_hash": row.state_hash,
        "binding_hash": row.binding_hash,
        "checked_at": replay.encode(now),
        "valid_until": replay.encode(report.valid_until),
        "calendar": replay.encode(calendar),
        "decision": replay.encode(window),
        "evidence_hashes": {
            category: readiness.evidence_digest(getattr(bundle, category))
            for category in readiness.CATEGORIES
        },
        "registry_hash": replay.digest(registry_payload(registry)),
        "execution_code_hash": readiness.EXECUTION_CODE_HASH,
    }


def evaluate(session: Session, row, account: kernel.Account, now: datetime) -> dict:
    if account.desired_state not in {"created", "paused"}:
        raise ResumeRejected("RESUME_ACCOUNT_STATE_INVALID")
    return _evaluate(session, row, account, now, None, desired_state=account.desired_state)


def evaluate_submission(
    session: Session, row, account: kernel.Account, now: datetime, window, *, snapshot_id: str
) -> dict:
    """Recheck current evidence without rolling a registered decision forward."""
    if window is None:
        raise ResumeRejected("RESUME_SUBMISSION_WINDOW_INVALID")
    return _evaluate(
        session, row, account, now, window, desired_state="running", snapshot_id=snapshot_id
    )
