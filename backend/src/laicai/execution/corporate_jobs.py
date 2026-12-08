"""Bounded action sweeps with command -> account -> cursor service transactions.

Discovery is lock-free. Each phase is a separate short transaction so one command
lock is never acquired while an earlier phase still holds the account lock.
Receipts and all financial transitions remain the corporate service's concern.
"""

import logging
import re
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, or_, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from laicai.execution.corporate_models import CorporateActionJob
from laicai.execution.models import SimulationAccount

SCAN_LIMIT = 50
DISPATCH_LIMIT = 8
RECHECK_INTERVAL = timedelta(minutes=15)
STATUSES = ("waiting", "ready", "blocked")
logger = logging.getLogger(__name__)


class CorporateJobRejected(ValueError):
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
        raise CorporateJobRejected("ACTION_CLOCK_INVALID")
    return value


def _scope(session):
    configured = session.get_bind().engine.url.database
    connected = session.scalar(text("SELECT current_database()"))
    if not isinstance(configured, str) or configured != connected:
        raise CorporateJobRejected("ACTION_DATABASE_MISMATCH")
    return True


def _safe_code(code):
    return (
        code
        if isinstance(code, str) and re.fullmatch(r"[A-Z0-9_]{1,64}", code)
        else "ACTION_FAILED"
    )


def locked_job(session, account_id, *, now):
    """Caller already holds the account lock after its command advisory lock."""
    now = _time(now)
    session.execute(
        insert(CorporateActionJob)
        .values(account_id=account_id, next_check_at=now, status="waiting")
        .on_conflict_do_nothing(index_elements=[CorporateActionJob.account_id])
    )
    job = session.scalar(
        select(CorporateActionJob)
        .where(CorporateActionJob.account_id == account_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if job is None:
        raise CorporateJobRejected("ACTION_JOB_NOT_FOUND")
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
    next_check_at=None,
):
    """Persist only scanner diagnostics; omitted input preserves its prior receipt hash."""
    now = _time(now, after=job.last_checked_at)
    if type(head_revision) is not int or head_revision < 0 or status not in STATUSES:
        raise CorporateJobRejected("ACTION_JOB_STATE_INVALID")
    if job.last_seen_revision is not None and head_revision < job.last_seen_revision:
        raise CorporateJobRejected("ACTION_HEAD_REGRESSED")
    if input_hash is not None and (
        not isinstance(input_hash, str) or re.fullmatch(r"[0-9a-f]{64}", input_hash) is None
    ):
        raise CorporateJobRejected("ACTION_REFERENCE_INVALID")
    next_at = now + RECHECK_INTERVAL if next_check_at is None else _time(next_check_at, after=now)
    if next_at <= now:
        raise CorporateJobRejected("ACTION_RECHECK_NOT_FUTURE")
    job.last_seen_revision = head_revision
    job.last_checked_at, job.next_check_at = now, next_at
    job.status = status
    job.reason_code = _safe_code(reason_code) if reason_code is not None else None
    if input_hash is not None:
        job.last_input_hash = input_hash
    session.flush()
    return job


def _marker(job):
    return (
        None
        if job is None
        else (
            job.last_seen_revision,
            job.last_input_hash,
            job.last_checked_at,
            job.next_check_at,
            job.status,
            job.reason_code,
        )
    )


def _mark_error(engine, account_id, code, *, started_at, head_revision, marker):
    """An expired failed check cannot overwrite newer phase progress or diagnostics."""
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
            select(CorporateActionJob)
            .where(CorporateActionJob.account_id == account_id)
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


def _refresh(session, account_id):
    from laicai.execution import accounts, job_subjects
    from laicai.execution.corporate_service import refresh

    row = accounts._row(session, account_id)
    job_subjects.require_account(session, row, activated=True)
    return refresh(session, account_id, test_scope=row.data_mode == "fixture")


def dispatch(engine, account_id):
    """Commit at most eight due phases, acquiring a fresh transaction for each."""
    for _ in range(DISPATCH_LIMIT):
        started_at = _time(utc_now())
        with Session(engine) as session:
            if not _scope(session):
                return False
            row = session.get(SimulationAccount, account_id)
            from laicai.execution import job_subjects

            if row is None or row.data_mode not in job_subjects.modes(session):
                return False
            job_subjects.require_account(session, row, activated=True)
            head_revision = row.revision
            marker = _marker(session.get(CorporateActionJob, account_id))
        try:
            with Session(engine) as session, session.begin():
                result = _refresh(session, account_id)
                if type(result) is not dict or type(result.get("more_due")) is not bool:
                    raise CorporateJobRejected("ACTION_REFRESH_RESULT_INVALID")
            if not result["more_due"]:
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
                logger.warning("Corporate action diagnostic deferred; account history retained")
            return False
    return True


def scan(engine, *, now=None):
    from laicai.execution import job_subjects

    at = _time(utc_now() if now is None else now)
    with Session(engine) as session:
        if not _scope(session):
            return {"checked": 0, "failed": 0}
        identifiers = list(
            session.scalars(
                select(SimulationAccount.id)
                .outerjoin(
                    CorporateActionJob, CorporateActionJob.account_id == SimulationAccount.id
                )
                .where(
                    job_subjects.account_clause(session),
                    SimulationAccount.created_at <= at,
                    or_(
                        CorporateActionJob.account_id.is_(None),
                        CorporateActionJob.next_check_at <= at,
                        CorporateActionJob.last_seen_revision.is_(None),
                        CorporateActionJob.last_seen_revision != SimulationAccount.revision,
                    ),
                )
                .order_by(
                    func.coalesce(CorporateActionJob.next_check_at, SimulationAccount.created_at),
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
