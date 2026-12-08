"""Bounded independent valuation sweeps, including paused, stopped and archived accounts.

Discovery takes no account/job locks. Each refresh serializes account -> job in
one transaction; it never books money or alters the frozen account runtime.
Discovery follows the actual database and account mode; each source remains gated.
"""

import logging
import re
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, or_, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from laicai.execution.models import SimulationAccount
from laicai.execution.valuation_models import SimulationValuationJob

SCAN_LIMIT = 50
RECHECK_INTERVAL = timedelta(minutes=15)
STATUSES = ("waiting", "ready", "incomplete", "blocked")
logger = logging.getLogger(__name__)


class ValuationJobRejected(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def utc_now():
    return datetime.now(UTC)


def _time(value, *, after=None):
    if (
        not isinstance(value, datetime)
        or value.utcoffset() is None
        or (after is not None and value < after)
    ):
        raise ValuationJobRejected("VALUATION_CLOCK_INVALID")
    return value


def _scope(session):
    configured = session.get_bind().engine.url.database
    connected = session.scalar(text("SELECT current_database()"))
    if not isinstance(configured, str) or configured != connected:
        raise ValuationJobRejected("VALUATION_DATABASE_MISMATCH")
    return True


def _safe_code(code):
    return (
        code
        if isinstance(code, str) and re.fullmatch(r"[A-Z0-9_]{1,64}", code)
        else "VALUATION_FAILED"
    )


def locked_job(session, account_id, *, now):
    """Caller already holds the account lock; return its refreshed, row-locked cursor."""
    now = _time(now)
    session.execute(
        insert(SimulationValuationJob)
        .values(account_id=account_id, next_check_at=now, status="waiting")
        .on_conflict_do_nothing(index_elements=[SimulationValuationJob.account_id])
    )
    job = session.scalar(
        select(SimulationValuationJob)
        .where(SimulationValuationJob.account_id == account_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if job is None:
        raise ValuationJobRejected("VALUATION_JOB_NOT_FOUND")
    _time(now, after=job.last_checked_at)
    return job


def update_job(
    session,
    job,
    *,
    now,
    head_revision,
    status,
    reason_code=None,
    input_hash=None,
    report_id=None,
    next_check_at=None,
):
    """Persist head progress while preserving the last immutable report on blocked checks.

    ``head_revision`` is the current account head, not the report's possibly older
    complete fact prefix. Omitted input/report values keep the existing references.
    """
    now = _time(now, after=job.last_checked_at)
    if type(head_revision) is not int or head_revision < 0 or status not in STATUSES:
        raise ValuationJobRejected("VALUATION_JOB_STATE_INVALID")
    if job.last_seen_revision is not None and head_revision < job.last_seen_revision:
        raise ValuationJobRejected("VALUATION_HEAD_REGRESSED")
    for value in (input_hash, report_id):
        if value is not None and (
            not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{64}", value) is None
        ):
            raise ValuationJobRejected("VALUATION_REFERENCE_INVALID")
    next_at = now + RECHECK_INTERVAL if next_check_at is None else _time(next_check_at, after=now)
    if next_at <= now:
        raise ValuationJobRejected("VALUATION_RECHECK_NOT_FUTURE")
    job.last_seen_revision = head_revision
    job.last_checked_at, job.next_check_at = now, next_at
    job.status = status
    job.reason_code = _safe_code(reason_code) if reason_code is not None else None
    if input_hash is not None:
        job.last_input_hash = input_hash
    if report_id is not None:
        job.last_report_id = report_id
    session.flush()
    return job


def _marker(job):
    return (
        None
        if job is None
        else (
            job.last_seen_revision,
            job.last_input_hash,
            job.last_report_id,
            job.last_checked_at,
            job.next_check_at,
            job.status,
            job.reason_code,
        )
    )


def _mark_error(engine, account_id, code, *, started_at, head_revision, marker):
    """A stale failure cannot replace a newer refresh or erase an existing report."""
    from laicai.execution import accounts

    with Session(engine) as session, session.begin():
        if not _scope(session):
            return
        row = accounts._row(session, account_id)
        from laicai.execution import job_subjects

        job_subjects.require_account(session, row, activated=True)
        if row.revision != head_revision:
            return
        now = _time(utc_now(), after=started_at)
        existing = session.scalar(
            select(SimulationValuationJob)
            .where(SimulationValuationJob.account_id == account_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if _marker(existing) != marker:
            return
        if (
            existing is not None
            and existing.last_checked_at is not None
            and existing.last_checked_at > started_at
        ):
            return
        job = existing if existing is not None else locked_job(session, account_id, now=now)
        update_job(
            session,
            job,
            now=now,
            head_revision=row.revision,
            status="blocked",
            reason_code=_safe_code(code),
        )


def dispatch(engine, account_id):
    """Refresh one account with the same implementation used by the minute sweep."""
    from laicai.execution import job_subjects
    from laicai.execution.valuation_service import refresh

    started_at = _time(utc_now())
    with Session(engine) as session:
        if not _scope(session):
            return False
        row = session.get(SimulationAccount, account_id)
        if row is None or row.data_mode not in job_subjects.modes(session):
            return False
        job_subjects.require_account(session, row, activated=True)
        test_scope = row.data_mode == "fixture"
        head_revision = row.revision
        marker = _marker(session.get(SimulationValuationJob, account_id))
    try:
        with Session(engine) as session, session.begin():
            refresh(session, account_id, test_scope=test_scope)
        return True
    except Exception as error:
        try:
            _mark_error(
                engine,
                account_id,
                getattr(error, "code", None),
                started_at=started_at,
                head_revision=head_revision,
                marker=marker,
            )
        except Exception:
            logger.warning("Valuation diagnostic deferred; account and existing reports retained")
        return False


def scan(engine, *, now=None):
    from laicai.execution import job_subjects

    at = _time(utc_now() if now is None else now)
    with Session(engine) as session:
        if not _scope(session):
            return {"checked": 0, "failed": 0}
        # Head changes bypass the normal retry interval. No desired_state or
        # archived filter: visibility/trading controls must not stop valuation.
        identifiers = list(
            session.scalars(
                select(SimulationAccount.id)
                .outerjoin(
                    SimulationValuationJob,
                    SimulationValuationJob.account_id == SimulationAccount.id,
                )
                .where(
                    job_subjects.account_clause(session),
                    SimulationAccount.created_at <= at,
                    or_(
                        SimulationValuationJob.account_id.is_(None),
                        SimulationValuationJob.next_check_at <= at,
                        SimulationValuationJob.last_seen_revision.is_(None),
                        SimulationValuationJob.last_seen_revision != SimulationAccount.revision,
                    ),
                )
                .order_by(
                    func.coalesce(
                        SimulationValuationJob.next_check_at, SimulationAccount.created_at
                    ),
                    SimulationAccount.id,
                )
                .limit(SCAN_LIMIT)
            )
        )
    result = {"checked": 0, "failed": 0}
    for identifier in identifiers:
        result["checked"] += 1
        if not dispatch(engine, identifier):
            result["failed"] += 1
    return result
