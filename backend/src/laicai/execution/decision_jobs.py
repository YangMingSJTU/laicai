"""Bounded account-level future decision dispatch, separate from order confirmation.

Windows retain their original resume epoch and explicit calendar. The scanner is
not a heartbeat claim: it discovers IDs without locks, then the account service
serializes command -> account -> window in one transaction before any money moves.
"""

import logging
import re
from datetime import UTC, datetime, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import Date, String, and_, cast, column, exists, func, or_, select, table, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from laicai.execution import kernel, replay
from laicai.execution.models import SimulationAccount, SimulationDecisionWindow, SimulationFact
from laicai.market.models import Instrument
from laicai.research.strategies.observation_models import StrategyObservation
from laicai.research.strategies.schemas import StrategyConfig

ACTIVE = ("waiting", "waiting_input", "blocked")
TERMINAL = ("submitted", "no_trade", "missed", "superseded")
RETRY_INTERVAL = timedelta(minutes=15)
SCAN_LIMIT = 50
DECISION_FIELDS = ("closes_at", "window_start", "window_end", "opens_at", "execution_closes_at")
logger = logging.getLogger(__name__)


class DecisionRejected(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def utc_now() -> datetime:
    return datetime.now(UTC)


def _time(value, *, after=None):
    if (
        not isinstance(value, datetime)
        or value.utcoffset() is None
        or (after is not None and value < after)
    ):
        raise DecisionRejected("DECISION_CLOCK_INVALID")
    return value


def _stamp(value):
    if not isinstance(value, str):
        raise DecisionRejected("DECISION_WINDOW_INVALID")
    try:
        return _time(datetime.fromisoformat(value))
    except ValueError:
        raise DecisionRejected("DECISION_WINDOW_INVALID") from None


def _scope(session):
    configured = session.get_bind().engine.url.database
    connected = session.scalar(text("SELECT current_database()"))
    if not isinstance(configured, str) or configured != connected:
        raise DecisionRejected("DECISION_DATABASE_MISMATCH")
    return True


def _config(row):
    try:
        role = row.role
    except AttributeError:
        raise DecisionRejected("DECISION_BINDING_INVALID") from None
    if role != "strategy":
        raise DecisionRejected("BENCHMARK_ACCOUNT_READ_ONLY")
    try:
        return (
            StrategyConfig.model_validate(row.binding["config"]),
            replay.decode_rules(row.binding["rules"]),
        )
    except (KeyError, TypeError, ValueError):
        raise DecisionRejected("DECISION_BINDING_INVALID") from None


def window_values(calendar: kernel.Calendar, config: StrategyConfig, rules: kernel.Rules, close):
    """Resolve exactly this decision close; never switch its execution opportunity."""
    _time(close)
    if not any(item.closes_at == close for item in calendar.sessions):
        raise DecisionRejected("DECISION_CALENDAR_MISMATCH")
    start = close + timedelta(minutes=config.timing.delay_minutes)
    try:
        execution = kernel.next_legal_session(close, calendar)
    except ValueError:
        raise DecisionRejected("NEXT_COVERAGE_MISSING") from None
    end = min(
        close + timedelta(minutes=config.timing.deadline_minutes),
        execution.opens_at - timedelta(minutes=rules.cutoff_minutes),
    )
    if end <= start:
        raise DecisionRejected("DECISION_WINDOW_EMPTY")
    return {
        "closes_at": close,
        "window_start": start,
        "window_end": end,
        "opens_at": execution.opens_at,
        "execution_closes_at": execution.closes_at,
    }


def decision_context(window) -> dict:
    return {
        "closes_at": window.decision_close,
        "window_start": window.window_start,
        "window_end": window.window_end,
        "opens_at": window.opens_at,
        "execution_closes_at": window.execution_closes_at,
    }


def _insert_window(session, *, row, epoch, calendar, decision, now):
    identifier = replay.digest(
        {"account_id": row.id, "epoch": epoch, "decision_close": decision["closes_at"]}
    )
    encoded_calendar = replay.encode(calendar)
    values = {
        "id": identifier,
        "account_id": row.id,
        "resume_fact_id": epoch,
        "release_id": row.release_id,
        "calendar": encoded_calendar,
        "calendar_hash": replay.digest(encoded_calendar),
        "decision_close": decision["closes_at"],
        **{name: decision[name] for name in DECISION_FIELDS if name != "closes_at"},
    }
    session.execute(
        insert(SimulationDecisionWindow)
        .values(
            **values,
            created_at=now,
            status="waiting",
            next_check_at=decision["window_start"],
        )
        .on_conflict_do_nothing(index_elements=[SimulationDecisionWindow.id])
    )
    window = session.get(SimulationDecisionWindow, identifier)
    if window is None or any(getattr(window, name) != value for name, value in values.items()):
        raise DecisionRejected("DECISION_WINDOW_CONFLICT")
    _time(now, after=window.created_at)
    return window


def current_epoch(session: Session, account_id: str) -> SimulationFact | None:
    return session.scalar(
        select(SimulationFact)
        .where(SimulationFact.account_id == account_id, SimulationFact.operation == "resume")
        .order_by(SimulationFact.sequence.desc())
        .limit(1)
    )


def _running_epoch(session: Session, account_id: str, epoch: str) -> bool:
    """Derive control state from immutable facts, not the replaceable projection."""
    latest = session.scalar(
        select(SimulationFact)
        .where(
            SimulationFact.account_id == account_id,
            SimulationFact.operation.in_(("state", "resume")),
        )
        .order_by(SimulationFact.sequence.desc())
        .limit(1)
    )
    return latest is not None and (
        (latest.operation == "resume" and latest.id == epoch)
        or (latest.operation == "state" and latest.payload.get("state") == "running")
    )


def register_resume(session: Session, *, row, fact_id: str, proof: dict, now):
    """Bind the first future window in the same transaction as the resume fact."""
    from laicai.execution import job_subjects

    job_subjects.require_account(session, row)
    now = _time(now, after=row.created_at)
    fact = session.get(SimulationFact, fact_id)
    if (
        fact is None
        or fact.account_id != row.id
        or fact.operation != "resume"
        or fact.processed_at != now
        or fact.payload.get("proof") != proof
        or proof.get("data_mode") != row.data_mode
        or proof.get("instrument_id") != row.instrument_id
    ):
        raise DecisionRejected("DECISION_RESUME_EPOCH_INVALID")
    try:
        calendar = replay.decode_calendar(proof["calendar"])
        supplied = proof["decision"]
        if type(supplied) is not dict or set(supplied) != set(DECISION_FIELDS):
            raise DecisionRejected("DECISION_WINDOW_INVALID")
        supplied = {name: _stamp(value) for name, value in supplied.items()}
        first_close = next(item.closes_at for item in calendar.sessions if item.closes_at > now)
        config, rules = _config(row)
        decision = window_values(calendar, config, rules, first_close)
        if supplied != decision or calendar.available_at > now:
            raise DecisionRejected("DECISION_WINDOW_MISMATCH")
    except (KeyError, TypeError, ValueError, StopIteration) as error:
        if isinstance(error, DecisionRejected):
            raise
        raise DecisionRejected("DECISION_PROOF_INVALID") from None
    return _insert_window(
        session, row=row, epoch=fact_id, calendar=calendar, decision=decision, now=now
    )


def locked_window(session: Session, account_id: str, window_id: str, now):
    """Caller must already own command and account locks, in that order."""
    window = session.scalar(
        select(SimulationDecisionWindow)
        .where(
            SimulationDecisionWindow.id == window_id,
            SimulationDecisionWindow.account_id == account_id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if window is None:
        raise DecisionRejected("DECISION_WINDOW_NOT_FOUND")
    _time(now, after=window.last_checked_at or window.created_at)
    row = session.get(SimulationAccount, account_id)
    fact = session.get(SimulationFact, window.resume_fact_id)
    try:
        from laicai.execution import job_subjects

        job_subjects.require_account(session, row)
        config, rules = _config(row)
        calendar = replay.decode_calendar(window.calendar)
        if (
            fact is None
            or row.release_id != window.release_id
            or fact.payload.get("proof", {}).get("data_mode") != row.data_mode
            or fact.account_id != account_id
            or fact.operation != "resume"
            or window.created_at < fact.processed_at
            or window.created_at >= window.decision_close
            or window.calendar != fact.payload.get("proof", {}).get("calendar")
            or replay.digest(window.calendar) != window.calendar_hash
            or window.id
            != replay.digest(
                {
                    "account_id": account_id,
                    "epoch": window.resume_fact_id,
                    "decision_close": window.decision_close,
                }
            )
            or window_values(calendar, config, rules, window.decision_close)
            != decision_context(window)
        ):
            raise DecisionRejected("DECISION_WINDOW_BINDING_INVALID")
    except (AttributeError, KeyError, TypeError, ValueError) as error:
        if isinstance(error, DecisionRejected):
            raise
        raise DecisionRejected("DECISION_WINDOW_BINDING_INVALID") from None
    return window


def defer(session: Session, window, *, now, reason_code, status="waiting_input"):
    _time(now, after=window.last_checked_at or window.created_at)
    if window.status not in ACTIVE or status not in ACTIVE:
        raise DecisionRejected("DECISION_WINDOW_TERMINAL")
    if now >= window.window_end:
        return finish(session, window, now=now, status="missed", reason_code="WINDOW_EXPIRED")
    window.status, window.reason_code, window.last_checked_at = status, reason_code, now
    window.next_check_at = min(now + RETRY_INTERVAL, window.window_end)
    session.flush()
    return window


def finish(session: Session, window, *, now, status, reason_code=None, order_id=None):
    _time(now, after=window.last_checked_at or window.created_at)
    if status not in TERMINAL or window.status not in ACTIVE:
        raise DecisionRejected("DECISION_WINDOW_TERMINAL")
    if status == "submitted" and not order_id:
        raise DecisionRejected("DECISION_ORDER_ID_REQUIRED")
    if status != "submitted" and order_id is not None:
        raise DecisionRejected("DECISION_ORDER_ID_UNEXPECTED")
    window.status, window.reason_code, window.last_checked_at = status, reason_code, now
    window.order_id, window.next_check_at = order_id, None
    session.flush()
    return window


def advance(session: Session, window, *, row, now):
    """Schedule a new future decision, never roll an expired intent to another open."""
    now = _time(now, after=window.last_checked_at or window.created_at)
    epoch = current_epoch(session, row.id)
    if (
        window.account_id != row.id
        or window.status not in ("submitted", "no_trade", "missed")
        or row.archived
        or epoch is None
        or epoch.id != window.resume_fact_id
        or not _running_epoch(session, row.id, window.resume_fact_id)
    ):
        return None
    config, rules = _config(row)
    try:
        calendar = replay.decode_calendar(window.calendar)
        if replay.digest(window.calendar) != window.calendar_hash:
            raise DecisionRejected("DECISION_WINDOW_BINDING_INVALID")
        close = next(
            item.closes_at
            for item in calendar.sessions
            if item.closes_at > max(now, window.decision_close)
        )
        decision = window_values(calendar, config, rules, close)
    except (StopIteration, DecisionRejected) as error:
        if isinstance(error, DecisionRejected) and error.code != "NEXT_COVERAGE_MISSING":
            raise
        # Keep the existing terminal outcome and financial order identity intact.
        window.successor_reason_code, window.next_check_at = "NEXT_COVERAGE_MISSING", None
        session.flush()
        return None
    return _insert_window(
        session, row=row, epoch=window.resume_fact_id, calendar=calendar, decision=decision, now=now
    )


def summary(session: Session, account_id: str) -> dict | None:
    epoch = current_epoch(session, account_id)
    if epoch is None:
        return None
    window = session.scalar(
        select(SimulationDecisionWindow)
        .where(
            SimulationDecisionWindow.account_id == account_id,
            SimulationDecisionWindow.resume_fact_id == epoch.id,
        )
        .order_by(SimulationDecisionWindow.decision_close.desc(), SimulationDecisionWindow.id)
        .limit(1)
    )
    if window is None:
        return None
    return {
        "id": window.id,
        "epoch": window.resume_fact_id,
        "status": window.status,
        "reason_code": window.reason_code,
        "successor_reason_code": window.successor_reason_code,
        "decision_close": replay.encode(window.decision_close),
        **{
            name: replay.encode(getattr(window, name))
            for name in DECISION_FIELDS
            if name != "closes_at"
        },
        "last_checked_at": replay.encode(window.last_checked_at),
        "next_check_at": replay.encode(window.next_check_at),
        "order_id": window.order_id,
    }


def _mark_error(engine, account_id, window_id, key, code):
    """Diagnostics only, with the same lock order; never mutate another resume epoch."""
    from laicai.execution import accounts

    safe_code = (
        code
        if isinstance(code, str) and re.fullmatch(r"[A-Z0-9_]{1,64}", code)
        else "DECISION_FAILED"
    )
    with Session(engine) as session, session.begin():
        if not _scope(session):
            return
        session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 91816))"), {"key": key}
        )
        row = accounts._row(session, account_id)
        now = utc_now()
        window = locked_window(session, account_id, window_id, now)
        epoch = current_epoch(session, account_id)
        if window.status not in ACTIVE or epoch is None or epoch.id != window.resume_fact_id:
            return
        if row.archived or not _running_epoch(session, account_id, window.resume_fact_id):
            finish(
                session, window, now=now, status="superseded", reason_code="RESUME_EPOCH_INACTIVE"
            )
            return
        defer(session, window, now=now, reason_code=safe_code, status="blocked")
        if window.status == "missed":
            advance(session, window, row=row, now=now)


def dispatch(engine, window_id: str) -> bool:
    """One local calculation transaction. Queue callers and the minute scan share this path."""
    from laicai.execution import job_subjects
    from laicai.execution.accounts import submit_scheduled

    with Session(engine) as session:
        if not _scope(session):
            return False
        account_id = session.scalar(
            select(SimulationDecisionWindow.account_id).where(
                SimulationDecisionWindow.id == window_id
            )
        )
        row = session.get(SimulationAccount, account_id) if account_id is not None else None
        if row is not None:
            job_subjects.require_account(session, row, activated=True)
        test_scope = row is not None and row.data_mode == "fixture"
    if account_id is None:
        return False
    key = f"decision:{window_id}:{uuid4().hex}"
    try:
        with Session(engine) as session, session.begin():
            submit_scheduled(
                session, account_id, window_id=window_id, key=key, test_scope=test_scope
            )
        return True
    except Exception as error:
        try:
            _mark_error(
                engine, account_id, window_id, key, getattr(error, "code", "DECISION_FAILED")
            )
        except Exception:
            logger.warning(
                "Decision diagnostics deferred; original window and financial history retained"
            )
        return False


def waiting_for_formal(window) -> bool:
    return (
        window.status == "waiting_input"
        and window.reason_code == "REGISTERED_FORMAL_OBSERVATION_REQUIRED"
    )


def _formal_predicates(release_id, mode, decision_date):
    return (
        StrategyObservation.release_id == release_id,
        StrategyObservation.data_mode == mode,
        StrategyObservation.decision_date == decision_date,
        StrategyObservation.kind == "formal",
        StrategyObservation.status == "valid",
    )


def formal_for_window(session, row, window):
    """Metadata candidate only; original locked submission still validates its full proof."""
    from laicai.execution import subjects

    identity = session.get(Instrument, row.instrument_id)
    try:
        frozen = subjects.frozen_subject(row)
        current = {
            "id": identity.id,
            "venue": identity.venue,
            "currency": identity.currency,
            "timezone": identity.timezone,
            "data_mode": row.data_mode,
        }
        if frozen != current or identity.verification_status != (
            "fixture" if row.data_mode == "fixture" else "verified"
        ):
            raise ValueError("formal identity mismatch")
        decision_date = window.decision_close.astimezone(ZoneInfo(identity.timezone)).date()
    except (AttributeError, KeyError, TypeError, ValueError):
        raise DecisionRejected("DECISION_FORMAL_IDENTITY_INVALID") from None
    return session.scalar(
        select(StrategyObservation)
        .where(*_formal_predicates(row.release_id, row.data_mode, decision_date))
        .limit(1)
    )


def _formal_visible_clause():
    # timezone() receives a name from PostgreSQL's own valid-name view, never an
    # arbitrary catalog/JSON value. Even planner reordering cannot evaluate an
    # invalid user timezone. Filtering happens before the original outer LIMIT.
    zones = table("pg_timezone_names", column("name", String), schema="pg_catalog").alias(
        "decision_formal_zone"
    )
    decision_date = cast(func.timezone(zones.c.name, SimulationDecisionWindow.decision_close), Date)
    frozen = func.jsonb_build_object(
        "id",
        SimulationAccount.instrument_id,
        "venue",
        Instrument.venue,
        "currency",
        SimulationAccount.currency,
        "timezone",
        zones.c.name,
        "data_mode",
        SimulationAccount.data_mode,
    )
    return exists(
        select(StrategyObservation.id)
        .select_from(StrategyObservation)
        .join(Instrument, Instrument.id == SimulationAccount.instrument_id)
        .join(zones, zones.c.name == Instrument.timezone)
        .where(
            *_formal_predicates(
                SimulationAccount.release_id, SimulationAccount.data_mode, decision_date
            ),
            Instrument.currency == SimulationAccount.currency,
            Instrument.venue == func.split_part(SimulationAccount.instrument_id, ":", 1),
            SimulationAccount.binding["subject"] == frozen,
            or_(
                and_(
                    SimulationAccount.data_mode == "fixture",
                    Instrument.verification_status == "fixture",
                ),
                and_(
                    SimulationAccount.data_mode == "real",
                    Instrument.verification_status == "verified",
                ),
            ),
        )
        .correlate(SimulationAccount, SimulationDecisionWindow)
    )


def candidate_statement(session, at):
    """Eligibility, not source admission; no mutation, timer rewrite or row lock."""
    from laicai.execution import job_subjects

    return (
        select(SimulationDecisionWindow.id)
        .join(SimulationAccount, SimulationAccount.id == SimulationDecisionWindow.account_id)
        .where(
            SimulationAccount.role == "strategy",
            job_subjects.account_clause(session),
            SimulationDecisionWindow.status.in_(ACTIVE),
            or_(
                SimulationDecisionWindow.next_check_at <= at,
                and_(
                    SimulationDecisionWindow.status == "waiting_input",
                    SimulationDecisionWindow.reason_code
                    == "REGISTERED_FORMAL_OBSERVATION_REQUIRED",
                    SimulationDecisionWindow.next_check_at > at,
                    SimulationDecisionWindow.window_start <= at,
                    at < SimulationDecisionWindow.window_end,
                    _formal_visible_clause(),
                ),
            ),
        )
        .order_by(SimulationDecisionWindow.next_check_at, SimulationDecisionWindow.id)
        .limit(SCAN_LIMIT)
    )


def scan(engine, *, now=None) -> dict:
    at = _time(utc_now() if now is None else now)
    with Session(engine) as session:
        if not _scope(session):
            return {"checked": 0, "failed": 0}
        # No row locks here: account commands own the global lock order. next_check_at
        # advances after every completed check so a missing-input window cannot starve peers.
        ids = list(session.scalars(candidate_statement(session, at)))
    counts = {"checked": 0, "failed": 0}
    for window_id in ids:
        counts["checked"] += 1
        if not dispatch(engine, window_id):
            counts["failed"] += 1
    return counts
