"""Minimal, explicit TEST research writer for natural API-monitor acceptance.

Import/help/tests perform no source, database or process work. The caller owns a
new migrated database. A blocked backfill uses the normal writer and no queue.
"""

import hashlib
import re
from datetime import UTC, date, datetime, timedelta

from process_database_support import NAME_PATTERN
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from laicai.execution import replay
from laicai.market.models import Instrument
from laicai.platform import research_jobs
from laicai.platform.models import ResearchRun
from laicai.platform.task_source_contract import validate_source_event
from laicai.platform.task_source_models import PlatformTaskSourceEvent

CONTRACT = "current-api-monitor-fixture/v1"
CREATION_CONTRACT = "current-api-monitor-source-created/v1"
HEAD = "0048_stock_share_evidence"
ERROR_CODES = frozenset(
    "CURRENT_API_MONITOR_" + name
    for name in (
        "FIXTURE_INVALID",
        "FIXTURE_DATABASE_INVALID",
        "FIXTURE_PREPARATION_FAILED",
        "SOURCE_CREATION_FAILED",
        "SOURCE_COMMIT_UNCONFIRMED",
        "SOURCE_INVALID",
        "CLOCK_INVALID",
    )
)
PRESERVE_ERRORS = frozenset({"CURRENT_API_MONITOR_SOURCE_COMMIT_UNCONFIRMED"})


class FixtureRejected(ValueError):
    def __init__(self, code):
        self.code = (
            code
            if type(code) is str and code in ERROR_CODES
            else "CURRENT_API_MONITOR_FIXTURE_INVALID"
        )
        super().__init__(self.code)


def reject(name):
    raise FixtureRejected("CURRENT_API_MONITOR_" + name)


def utc_now():
    return datetime.now(UTC)


def clock(value):
    if type(value) is str:
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if type(value) is not datetime or value.utcoffset() != timedelta(0):
        reject("CLOCK_INVALID")
    return value.astimezone(UTC)


def columns(row):
    return replay.encode(
        {
            column.name: value.isoformat() if type(value) is date else value
            for column in row.__table__.columns
            for value in (getattr(row, column.name),)
        }
    )


def _guard(session):
    url = session.get_bind().engine.url
    actual = session.scalar(text("SELECT current_database()"))
    if (
        type(actual) is not str
        or NAME_PATTERN.fullmatch(actual) is None
        or url.drivername != "postgresql+psycopg"
        or (url.host, url.port, url.username, url.database)
        != ("127.0.0.1", 15432, "laicai", actual)
        or url.query
        or not url.password
        or session.scalars(text("SELECT version_num FROM public.alembic_version")).all() != [HEAD]
    ):
        reject("FIXTURE_DATABASE_INVALID")


def validate_descriptor(value):
    try:
        if type(value) is not dict or set(value) != {
            "contract",
            "schema_revision",
            "token",
            "instrument",
            "spec",
        }:
            reject("FIXTURE_INVALID")
        token = value["token"]
        if (
            value["contract"] != CONTRACT
            or value["schema_revision"] != HEAD
            or (type(token) is not str or re.fullmatch(r"[0-9a-f]{32}", token) is None)
        ):
            reject("FIXTURE_INVALID")
        instrument = {
            "id": "TEST:API_MONITOR_" + token[:24],
            "symbol": token[:24],
            "venue": "TEST",
            "name": "合成API监测投递验收",
            "asset_type": "etf",
            "currency": "CNY",
            "timezone": "UTC",
            "verification_status": "fixture",
            "capabilities": {},
        }
        if replay.digest(value["instrument"]) != replay.digest(instrument):
            reject("FIXTURE_INVALID")
        spec = research_jobs.WindowSpec.model_validate(value["spec"])
        if (
            spec.instrument_id != instrument["id"]
            or spec.data_mode != "fixture"
            or spec.kind != "backfill"
            or spec.source_id != "test-api-monitor-" + token
            or spec.calendar_id != "test-api-monitor-calendar-" + token
            or spec.source_evidence_hash != hashlib.sha256(("source:" + token).encode()).hexdigest()
            or spec.calendar_evidence_hash
            != hashlib.sha256(("calendar:" + token).encode()).hexdigest()
            or spec.request_key != "natural-monitor-" + token
            or spec.window_start != spec.session_close + timedelta(minutes=5)
            or spec.window_end != spec.session_close + timedelta(minutes=20)
            or spec.decision_date != spec.session_close.date()
        ):
            reject("FIXTURE_INVALID")
        return {**value, "instrument": instrument, "spec": spec.model_dump(mode="json")}
    except FixtureRejected:
        raise
    except Exception:
        reject("FIXTURE_INVALID")


def prepare(session, *, token, now):
    """Insert one catalog identity, no research/market/queue/financial fact."""
    try:
        _guard(session)
        at = clock(now)
        spec = research_jobs.WindowSpec(
            instrument_id="TEST:API_MONITOR_" + token[:24],
            source_id="test-api-monitor-" + token,
            source_evidence_hash=hashlib.sha256(("source:" + token).encode()).hexdigest(),
            calendar_id="test-api-monitor-calendar-" + token,
            calendar_evidence_hash=hashlib.sha256(("calendar:" + token).encode()).hexdigest(),
            decision_date=(at - timedelta(minutes=10)).date(),
            session_close=at - timedelta(minutes=10),
            window_start=at - timedelta(minutes=5),
            window_end=at + timedelta(minutes=10),
            data_mode="fixture",
            kind="backfill",
            request_key="natural-monitor-" + token,
        )
        value = validate_descriptor(
            {
                "contract": CONTRACT,
                "schema_revision": HEAD,
                "token": token,
                "instrument": {
                    "id": spec.instrument_id,
                    "symbol": token[:24],
                    "venue": "TEST",
                    "name": "合成API监测投递验收",
                    "asset_type": "etf",
                    "currency": "CNY",
                    "timezone": "UTC",
                    "verification_status": "fixture",
                    "capabilities": {},
                },
                "spec": spec.model_dump(mode="json"),
            }
        )
        if session.get(Instrument, spec.instrument_id) is not None:
            reject("FIXTURE_INVALID")
        session.add(Instrument(**value["instrument"]))
        session.flush()
        return value
    except FixtureRejected:
        raise
    except Exception:
        reject("FIXTURE_PREPARATION_FAILED")


class NoQueue:
    def configure(self, **_kwargs):
        reject("SOURCE_INVALID")


def create_blocked(engine, descriptor, *, first_confirmed_at):
    """Commit exactly one normal blocked backfill after HTTP cycle1 confirmed.

    A failed/lost commit acknowledgement is an unknown outcome, never rollback
    success. The enclosing owned database must be retained in that case.
    """
    committed = False
    commit_attempted = False
    try:
        descriptor = validate_descriptor(descriptor)
        started = clock(utc_now())
        first = clock(first_confirmed_at)
        if started <= first:
            reject("CLOCK_INVALID")
        spec = research_jobs.WindowSpec.model_validate(descriptor["spec"])
        with Session(engine) as session:
            _guard(session)
            if columns(session.get(Instrument, spec.instrument_id)) != descriptor["instrument"]:
                reject("FIXTURE_INVALID")
            run = research_jobs.create_run(session, spec, NoQueue(), now=started, providers={})
            if (
                type(run) is not ResearchRun
                or run.status != "blocked"
                or run.reason_code != "PROVIDER_NOT_REGISTERED"
            ):
                reject("SOURCE_INVALID")
            sources = session.scalars(
                select(PlatformTaskSourceEvent).where(
                    PlatformTaskSourceEvent.source_relation == "research_runs",
                    PlatformTaskSourceEvent.run_id == run.id,
                )
            ).all()
            if len(sources) != 1:
                reject("SOURCE_INVALID")
            source = validate_source_event(columns(sources[0]))
            if (
                source.after.status != "blocked"
                or source.after.reason_code != "SOURCE_NOT_VERIFIED"
                or source.captured_at <= first
            ):
                reject("SOURCE_INVALID")
            run_value, source_value = columns(run), source.model_dump(mode="json")
            before_commit = clock(utc_now())
            if not first < started <= source.captured_at <= before_commit:
                reject("CLOCK_INVALID")
            commit_attempted = True
            session.commit()
            confirmed = clock(utc_now())
            committed = True
        if confirmed < before_commit:
            reject("CLOCK_INVALID")
        return {
            "contract": CREATION_CONTRACT,
            "run_id": run_value["id"],
            "run": run_value,
            "first_confirmed_at": replay.encode(first),
            "source": source_value,
            "create_started_at": replay.encode(started),
            "precommit_at": replay.encode(before_commit),
            "commit_confirmed_at": replay.encode(confirmed),
        }
    except BaseException:
        if commit_attempted and not committed:
            reject("SOURCE_COMMIT_UNCONFIRMED")
        reject("SOURCE_CREATION_FAILED")
