"""Bounded pair reports, independent of strategy lifecycle and financial dispatch.

Discovery is lockless. Refresh owns sorted account locks before its job row. A
failure marker uses the same order and cannot overwrite newer heads, valuation
watermarks or a newer job result. No account fact or financial projection is written.
"""

import logging
import re
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, or_, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, aliased

from laicai.execution.benchmark_models import SimulationBenchmarkPair
from laicai.execution.comparison_models import SimulationComparisonJob
from laicai.execution.models import SimulationAccount
from laicai.execution.valuation_models import SimulationValuationJob, SimulationValuationReport

SCAN_LIMIT = 50
RECHECK_INTERVAL = timedelta(minutes=15)
STATUSES = ("waiting", "ready", "incomplete", "blocked")
SIDES = ("strategy", "benchmark")
logger = logging.getLogger(__name__)


class ComparisonJobRejected(ValueError):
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
        raise ComparisonJobRejected("COMPARISON_CLOCK_INVALID")
    return value


def _scope(session):
    configured = session.get_bind().engine.url.database
    connected = session.scalar(text("SELECT current_database()"))
    if not isinstance(configured, str) or configured != connected:
        raise ComparisonJobRejected("COMPARISON_DATABASE_MISMATCH")
    return True


def _safe_code(code):
    return (
        code
        if isinstance(code, str) and re.fullmatch(r"[A-Z][A-Z0-9_]{0,63}", code)
        else "COMPARISON_FAILED"
    )


def locked_job(session, pair_id, now):
    """Caller must already hold both account locks in sorted account-ID order."""
    now = _time(now)
    session.execute(
        insert(SimulationComparisonJob)
        .values(
            pair_id=pair_id,
            next_check_at=now,
            status="waiting",
        )
        .on_conflict_do_nothing(index_elements=[SimulationComparisonJob.pair_id])
    )
    job = session.scalar(
        select(SimulationComparisonJob)
        .where(SimulationComparisonJob.pair_id == pair_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if job is None:
        raise ComparisonJobRejected("COMPARISON_JOB_NOT_FOUND")
    _time(now, after=job.last_checked_at)
    return job


def _progress(heads, watermarks):
    if (
        type(heads) is not dict
        or set(heads) != set(SIDES)
        or type(watermarks) is not dict
        or set(watermarks) != set(SIDES)
    ):
        raise ComparisonJobRejected("COMPARISON_PROGRESS_INVALID")
    for side in SIDES:
        head = heads[side]
        if (
            type(head) is not dict
            or set(head) != {"revision", "state_hash"}
            or type(head["revision"]) is not int
            or head["revision"] < 0
            or type(head["state_hash"]) is not str
            or re.fullmatch(r"[0-9a-f]{64}", head["state_hash"]) is None
            or type(watermarks[side]) is not int
            or watermarks[side] < 0
        ):
            raise ComparisonJobRejected("COMPARISON_PROGRESS_INVALID")


def update_job(
    session,
    job,
    *,
    now,
    heads,
    watermarks,
    status,
    reason_code=None,
    input_hash=None,
    report_id=None,
):
    now = _time(now, after=job.last_checked_at)
    _progress(heads, watermarks)
    if status not in STATUSES:
        raise ComparisonJobRejected("COMPARISON_JOB_STATE_INVALID")
    for side in SIDES:
        old_revision = getattr(job, "last_" + side + "_revision")
        old_watermark = getattr(job, "last_" + side + "_valuation_sequence")
        if old_revision is not None and heads[side]["revision"] < old_revision:
            raise ComparisonJobRejected("COMPARISON_HEAD_REGRESSED")
        if old_watermark is not None and watermarks[side] < old_watermark:
            raise ComparisonJobRejected("COMPARISON_WATERMARK_REGRESSED")
    for value in (input_hash, report_id):
        if value is not None and (
            type(value) is not str or re.fullmatch(r"[0-9a-f]{64}", value) is None
        ):
            raise ComparisonJobRejected("COMPARISON_REFERENCE_INVALID")
    next_at = now + RECHECK_INTERVAL
    for side in SIDES:
        setattr(job, "last_" + side + "_revision", heads[side]["revision"])
        setattr(job, "last_" + side + "_valuation_sequence", watermarks[side])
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
            job.last_strategy_revision,
            job.last_benchmark_revision,
            job.last_strategy_valuation_sequence,
            job.last_benchmark_valuation_sequence,
            job.last_input_hash,
            job.last_report_id,
            job.last_checked_at,
            job.next_check_at,
            job.status,
            job.reason_code,
        )
    )


def _pair_rows(session, strategy_id, *, lock=False):
    from laicai.execution import job_subjects

    """Minimal immutable identity check, also usable when financial replay is unavailable."""
    from laicai.execution import accounts

    pair = session.scalar(
        select(SimulationBenchmarkPair).where(
            SimulationBenchmarkPair.strategy_account_id == strategy_id
        )
    )
    if pair is None:
        return None
    identifiers = {"strategy": pair.strategy_account_id, "benchmark": pair.benchmark_account_id}
    records = {
        identifier: accounts._row(session, identifier)
        if lock
        else session.get(SimulationAccount, identifier)
        for identifier in sorted(identifiers.values())
    }
    rows = {side: records[identifier] for side, identifier in identifiers.items()}
    if any(
        row is None
        or row.role != side
        or row.data_mode not in job_subjects.modes(session)
        or row.binding.get("pair_id") != pair.id
        or row.binding.get("role") != side
        for side, row in rows.items()
    ):
        return None
    if rows["strategy"].data_mode != rows["benchmark"].data_mode:
        return None
    for row in rows.values():
        job_subjects.require_account(session, row, activated=True)
    return pair, rows


def _heads(rows):
    return {
        side: {"revision": row.revision, "state_hash": row.state_hash} for side, row in rows.items()
    }


def _watermarks(session, rows):
    return {
        side: session.scalar(
            select(func.coalesce(func.max(SimulationValuationReport.sequence), 0)).where(
                SimulationValuationReport.account_id == row.id
            )
        )
        for side, row in rows.items()
    }


def _source_markers(session, rows):
    """A blocked valuation may change without emitting another immutable report."""
    result = {}
    for side, row in rows.items():
        source = session.scalar(
            select(SimulationValuationJob)
            .where(SimulationValuationJob.account_id == row.id)
            .execution_options(populate_existing=True)
        )
        result[side] = (
            None
            if source is None
            else (
                source.last_seen_revision,
                source.last_input_hash,
                source.last_report_id,
                source.last_checked_at,
                source.next_check_at,
                source.status,
                source.reason_code,
            )
        )
    return result


def _mark_error(
    engine, strategy_id, code, *, started_at, pair_id, heads, watermarks, source_markers, marker
):
    with Session(engine) as session, session.begin():
        if not _scope(session):
            return
        captured = _pair_rows(session, strategy_id, lock=True)
        if captured is None:
            return
        pair, rows = captured
        if (
            pair.id != pair_id
            or _heads(rows) != heads
            or _watermarks(session, rows) != watermarks
            or _source_markers(session, rows) != source_markers
        ):
            return
        now = _time(utc_now(), after=started_at)
        existing = session.scalar(
            select(SimulationComparisonJob)
            .where(SimulationComparisonJob.pair_id == pair.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if _marker(existing) != marker or (
            existing is not None
            and existing.last_checked_at is not None
            and existing.last_checked_at > started_at
        ):
            return
        job = existing if existing is not None else locked_job(session, pair.id, now)
        update_job(
            session,
            job,
            now=now,
            heads=heads,
            watermarks=watermarks,
            status="blocked",
            reason_code=_safe_code(code),
        )


def dispatch(engine, strategy_account_id):
    started_at = _time(utc_now())
    with Session(engine) as session:
        if not _scope(session):
            return False
        captured = _pair_rows(session, strategy_account_id)
        if captured is None:
            return False
        pair, rows = captured
        heads, watermarks = _heads(rows), _watermarks(session, rows)
        source_markers = _source_markers(session, rows)
        marker, pair_id = _marker(session.get(SimulationComparisonJob, pair.id)), pair.id
    try:
        from laicai.execution.comparison_service import refresh

        with Session(engine) as session, session.begin():
            refresh(
                session, strategy_account_id, test_scope=rows["strategy"].data_mode == "fixture"
            )
        return True
    except Exception as error:
        try:
            _mark_error(
                engine,
                strategy_account_id,
                getattr(error, "code", None),
                started_at=started_at,
                pair_id=pair_id,
                heads=heads,
                watermarks=watermarks,
                source_markers=source_markers,
                marker=marker,
            )
        except Exception:
            logger.warning(
                "Comparison diagnostic deferred; existing reports and financial history retained"
            )
        return False


def scan(engine, *, now=None):
    from laicai.execution import job_subjects

    at = _time(utc_now() if now is None else now)
    strategy, benchmark = (
        aliased(SimulationAccount, name="strategy"),
        aliased(SimulationAccount, name="benchmark"),
    )
    totals = (
        select(
            SimulationValuationReport.account_id.label("account_id"),
            func.max(SimulationValuationReport.sequence).label("sequence"),
        )
        .group_by(SimulationValuationReport.account_id)
        .subquery()
    )
    strategy_values, benchmark_values = (
        totals.alias("strategy_values"),
        totals.alias("benchmark_values"),
    )
    strategy_source, benchmark_source = (
        aliased(SimulationValuationJob, name="strategy_source"),
        aliased(SimulationValuationJob, name="benchmark_source"),
    )
    with Session(engine) as session:
        if not _scope(session):
            return {"checked": 0, "failed": 0}
        identifiers = list(
            session.scalars(
                select(SimulationBenchmarkPair.strategy_account_id)
                .join(strategy, strategy.id == SimulationBenchmarkPair.strategy_account_id)
                .join(benchmark, benchmark.id == SimulationBenchmarkPair.benchmark_account_id)
                .outerjoin(
                    SimulationComparisonJob,
                    SimulationComparisonJob.pair_id == SimulationBenchmarkPair.id,
                )
                .outerjoin(strategy_values, strategy_values.c.account_id == strategy.id)
                .outerjoin(benchmark_values, benchmark_values.c.account_id == benchmark.id)
                .outerjoin(strategy_source, strategy_source.account_id == strategy.id)
                .outerjoin(benchmark_source, benchmark_source.account_id == benchmark.id)
                .where(
                    strategy.role == "strategy",
                    benchmark.role == "benchmark",
                    job_subjects.account_clause(session, strategy),
                    job_subjects.account_clause(session, benchmark),
                    strategy.data_mode == benchmark.data_mode,
                    SimulationBenchmarkPair.created_at <= at,
                    or_(
                        SimulationComparisonJob.pair_id.is_(None),
                        SimulationComparisonJob.last_checked_at.is_(None),
                        SimulationComparisonJob.next_check_at <= at,
                        SimulationComparisonJob.last_strategy_revision.is_(None),
                        SimulationComparisonJob.last_benchmark_revision.is_(None),
                        SimulationComparisonJob.last_strategy_revision != strategy.revision,
                        SimulationComparisonJob.last_benchmark_revision != benchmark.revision,
                        SimulationComparisonJob.last_strategy_valuation_sequence.is_(None),
                        SimulationComparisonJob.last_benchmark_valuation_sequence.is_(None),
                        SimulationComparisonJob.last_strategy_valuation_sequence
                        != func.coalesce(strategy_values.c.sequence, 0),
                        SimulationComparisonJob.last_benchmark_valuation_sequence
                        != func.coalesce(benchmark_values.c.sequence, 0),
                        strategy_source.last_checked_at > SimulationComparisonJob.last_checked_at,
                        benchmark_source.last_checked_at > SimulationComparisonJob.last_checked_at,
                    ),
                )
                .order_by(
                    func.coalesce(
                        SimulationComparisonJob.next_check_at, SimulationBenchmarkPair.created_at
                    ),
                    SimulationBenchmarkPair.id,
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
