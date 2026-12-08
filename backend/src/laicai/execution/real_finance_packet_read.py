"""Read one explicitly fixed real snapshot in one owned RR/read-only session.

No source access, latest-view selection, queue calls, writes, financial locks,
provider registration or permission updates. A historical context stays fixed;
an invalid newest publisher inside that context never falls back to success.
"""

import copy
import logging
import os
import re
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from laicai.execution import real_finance_packet_contract as contract
from laicai.execution import real_session_close_projection as close
from laicai.market import baostock_review, source_policy
from laicai.market.calendar_receipt_models import MarketCalendarCollectionReceipt as Receipt
from laicai.market.calendar_receipt_store import (
    CalendarReceiptStorageRejected,
    admit_stored_receipt,
)
from laicai.market.catalog import candidate_instrument, registered_instrument
from laicai.market.models import (
    BarRevision,
    CalendarSnapshot,
    DataSnapshot,
    Instrument,
    Observation,
    SnapshotBar,
    StrategyVersion,
)
from laicai.platform.database import create_database_engine
from laicai.platform.health import SCHEMA_REVISION
from laicai.platform.local_control import dispose_checked
from laicai.platform.packet_driver_close import PacketDriverCloseWitness
from laicai.platform.pool_read_guard import PoolReadWitness

_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,62}\Z", re.ASCII)
_HASH = re.compile(r"[0-9a-f]{64}\Z", re.ASCII)
_IDENTITY = text(
    "SELECT current_database(),d.oid::bigint,pg_get_userbyid(d.datdba),d.datdba::bigint,"
    "shobj_description(d.oid,'pg_database'),(pg_control_system()).system_identifier::text,"
    "current_user,r.oid::bigint FROM pg_database d,pg_roles r "
    "WHERE d.datname=current_database() AND r.rolname=current_user"
)
_TRANSACTION = text(
    "SELECT current_setting('transaction_read_only'),current_setting('transaction_isolation')"
)
_CODES = frozenset(
    "REAL_FINANCE_PACKET_" + part
    for part in (
        "INPUT_REJECTED",
        "CONFIGURATION_REJECTED",
        "SOURCE_WITHDRAWN",
        "ORIGINALS_REJECTED",
        "READ_UNCONFIRMED",
        "CLEANUP_UNCONFIRMED",
    )
)


class ReadRejected(ValueError):
    def __init__(self, code="REAL_FINANCE_PACKET_READ_UNCONFIRMED"):
        self.code = (
            code if type(code) is str and code in _CODES else "REAL_FINANCE_PACKET_READ_UNCONFIRMED"
        )
        super().__init__(self.code)


class _PoolCleanupWitness(logging.Handler):
    """Observe severity only across this owned engine's complete read lifecycle."""

    def __init__(self):
        super().__init__(logging.ERROR)
        self.failed = False

    def emit(self, _record):
        self.failed = True


@dataclass(frozen=True)
class ReadResult:
    packet: contract.Candidate
    read_started_at: datetime
    read_completed_at: datetime


def _require(condition):
    if not condition:
        raise ReadRejected("REAL_FINANCE_PACKET_ORIGINALS_REJECTED")


def _settings_target(settings):
    try:
        url = make_url(settings.require_database_url())
        if (
            url.drivername != "postgresql+psycopg"
            or url.host != "127.0.0.1"
            or type(url.port) is not int
            or not 1 <= url.port <= 65535
            or type(url.username) is not str
            or not _NAME.fullmatch(url.username)
            or type(url.database) is not str
            or not _NAME.fullmatch(url.database)
            or not url.password
            or url.query
            or type(settings.db_connect_timeout) is not int
            or not 1 <= settings.db_connect_timeout <= 10
            or any(key.upper().startswith("PG") for key in os.environ)
        ):
            raise ValueError
        return url.database, url.username
    except (Exception, SystemExit):
        raise ReadRejected("REAL_FINANCE_PACKET_CONFIGURATION_REJECTED") from None


def _identity(connection, target):
    row = tuple(connection.execute(_IDENTITY).one())
    _require(len(row) == 8 and row[0] == target[0] and row[2] == row[6] == target[1])
    _require(type(row[3]) is int and row[3] == row[7])
    value = dict(zip(contract.DatabaseIdentity.model_fields, row[:6], strict=True))
    try:
        # Full JSON validation, not model_construct or coercion of OID/birth IDs.
        return contract.DatabaseIdentity.model_validate_json(contract._bytes(value))
    except (ValueError, TypeError):
        raise ReadRejected("REAL_FINANCE_PACKET_ORIGINALS_REJECTED") from None


def _original(item, fields):
    return {key: copy.deepcopy(getattr(item, key)) for key in fields}


def _current_source_permission(session):
    if (
        source_policy.REAL_SOURCE_APPROVALS.get(baostock_review.SOURCE_ID)
        != baostock_review.SOURCE_EVIDENCE_HASH
        or source_policy.REAL_CALENDAR_APPROVALS.get(baostock_review.CALENDAR_ID)
        != baostock_review.CALENDAR_EVIDENCE_HASH
    ):
        raise ReadRejected("REAL_FINANCE_PACKET_SOURCE_WITHDRAWN")
    summary = registered_instrument(session, candidate_instrument())
    item = session.get(Instrument, summary.id)
    if (
        item is None
        or item.verification_status != "verified"
        or summary.capabilities.get("daily_bars") is None
        or summary.capabilities["daily_bars"].status != "available"
    ):
        raise ReadRejected("REAL_FINANCE_PACKET_SOURCE_WITHDRAWN")


def _fixed_packet(
    session, *, identity, snapshot_id, view_context, calendar_receipt_id, read_started_at
):
    _require(type(calendar_receipt_id) is str and _HASH.fullmatch(calendar_receipt_id))
    _, reference_id, watermark = contract.fixed_selection(view_context, snapshot_id)
    _current_source_permission(session)
    snapshot = session.get(DataSnapshot, snapshot_id)
    _require(snapshot is not None and snapshot.instrument_id == "XSHG:510300")
    _require(snapshot.data_mode == "real" and snapshot.cutoff <= read_started_at)
    publisher = session.scalar(
        select(Observation)
        .where(
            Observation.instrument_id == "XSHG:510300",
            Observation.snapshot_id == snapshot_id,
            Observation.sequence <= watermark,
        )
        .order_by(Observation.sequence.desc())
        .limit(1)
    )
    # The query has no success filter. Do not select an older admissible row when
    # this exact newest publisher is unavailable, malformed or seal-inconsistent.
    _require(publisher is not None and publisher.observed_at <= read_started_at)
    maximum = session.scalar(
        select(func.max(Observation.sequence)).where(
            Observation.instrument_id == "XSHG:510300",
            Observation.strategy_version_id == publisher.strategy_version_id,
        )
    )
    _require(type(maximum) is int and watermark <= maximum)
    strategy = session.get(StrategyVersion, publisher.strategy_version_id)
    _require(strategy is not None)
    if reference_id is not None:
        reference = session.get(Observation, reference_id)
        _require(
            reference is not None
            and reference.instrument_id == "XSHG:510300"
            and reference.strategy_version_id == strategy.id
            and reference.sequence <= watermark
            and reference.decision_date <= snapshot.decision_date
            and reference.kind in ("formal", "initialization")
            and reference.status in ("bullish", "neutral")
            and reference.observed_at <= read_started_at
        )
        reference_snapshot = session.get(DataSnapshot, reference.snapshot_id)
        _require(
            reference_snapshot is not None
            and reference_snapshot.instrument_id == "XSHG:510300"
            and reference_snapshot.data_mode == "real"
            and reference_snapshot.input_hash == reference.input_hash
            and reference_snapshot.decision_date == reference.decision_date
            and reference_snapshot.cutoff <= reference.observed_at
        )
        # Intrinsic publication identity check without using it as a finance signal.
        contract.Publication.model_validate_json(
            contract._bytes(_original(reference, contract.Publication.model_fields))
        )
    calendar = (
        session.execute(
            select(CalendarSnapshot.__table__).where(CalendarSnapshot.id == snapshot.calendar_id)
        )
        .mappings()
        .one_or_none()
    )
    _require(calendar is not None and type(calendar["sessions"]) is list)
    _require(1 <= len(calendar["sessions"]) <= 10000)
    receipt = (
        session.execute(select(Receipt.__table__).where(Receipt.id == calendar_receipt_id))
        .mappings()
        .one_or_none()
    )
    _require(receipt is not None and receipt["id"] == calendar_receipt_id)
    _require(receipt["calendar_snapshot_id"] == snapshot.calendar_id)
    try:
        # The registration clock is an original DB insertion clock, not commit
        # time or historical availability at snapshot.cutoff. Only its actual
        # upper bound is established here, after both fixed raw SELECTs.
        admit_stored_receipt(receipt, calendar, checked_at=datetime.now(UTC))
    except CalendarReceiptStorageRejected:
        raise ReadRejected("REAL_FINANCE_PACKET_ORIGINALS_REJECTED") from None
    # Select membership independently of bars. An inner join must never hide a
    # dangling/corrupt member; all positions and the complete count are admitted.
    members = list(
        session.execute(
            select(SnapshotBar.snapshot_id, SnapshotBar.position, SnapshotBar.bar_id)
            .where(SnapshotBar.snapshot_id == snapshot_id)
            .order_by(SnapshotBar.position)
            .limit(5001)
        )
    )
    _require(20 <= len(members) <= 5000)
    _require(all(len(member) == 3 and member[0] == snapshot_id for member in members))
    identifiers = [member[2] for member in members]
    bars = list(session.scalars(select(BarRevision).where(BarRevision.id.in_(identifiers))))
    indexed = {bar.id: bar for bar in bars}
    _require(len(indexed) == len(bars) == len(members) and set(indexed) == set(identifiers))
    original_members = [
        (position, _original(indexed[identifier], close.OriginalBar.model_fields))
        for _, position, identifier in members
    ]
    projection = close.build_projection(
        _original(snapshot, close.Snapshot.model_fields),
        original_members,
        copy.deepcopy(dict(calendar)),
        subject={
            "id": "XSHG:510300",
            "venue": "XSHG",
            "currency": "CNY",
            "timezone": "Asia/Shanghai",
            "data_mode": "real",
        },
        source_strategy=_original(strategy, close.SourceStrategy.model_fields),
    )
    packet = contract.build_candidate(
        database_identity=identity,
        view_context=view_context,
        source_strategy=_original(strategy, contract.OriginalStrategy.model_fields),
        publication=_original(publisher, contract.Publication.model_fields),
        projection=projection,
        calendar_receipt=copy.deepcopy(dict(receipt)),
    )
    # Recheck current in-process display/research admission. It is not copied into
    # financial approval; every financial category in this packet remains blocked.
    _current_source_permission(session)
    return packet


def read_candidate(
    settings, *, instrument_id, snapshot_id, view_context, calendar_receipt_id
) -> ReadResult:
    """Own and close the engine; return only after transaction AND cleanup confirm."""
    try:
        if instrument_id != "XSHG:510300" or type(instrument_id) is not str:
            raise contract.PacketRejected()
        contract.fixed_selection(view_context, snapshot_id)
        if type(calendar_receipt_id) is not str or _HASH.fullmatch(calendar_receipt_id) is None:
            raise contract.PacketRejected()
    except (ValueError, TypeError):
        raise ReadRejected("REAL_FINANCE_PACKET_INPUT_REJECTED") from None
    target = _settings_target(settings)
    started = datetime.now(UTC)
    engine, packet, primary = None, None, None
    pool_logger = witness = checkout_witness = driver_witness = None
    attachment_attempted = False

    def retain(error):
        nonlocal primary
        if primary is None:
            primary = (
                error
                if isinstance(error, (ReadRejected, KeyboardInterrupt, SystemExit))
                else ReadRejected()
            )

    def cleanup_failed(error=None):
        retain(
            error
            if isinstance(error, (ReadRejected, KeyboardInterrupt, SystemExit))
            else ReadRejected("REAL_FINANCE_PACKET_CLEANUP_UNCONFIRMED")
        )

    try:
        engine = create_database_engine(settings)
        candidate_logger = getattr(getattr(engine, "pool", None), "logger", None)
        pool_logger = getattr(candidate_logger, "logger", candidate_logger)
        if not isinstance(pool_logger, logging.Logger):
            raise ReadRejected("REAL_FINANCE_PACKET_CLEANUP_UNCONFIRMED")
        witness = _PoolCleanupWitness()
        attachment_attempted = True
        try:
            pool_logger.addHandler(witness)
            if witness not in pool_logger.handlers:
                raise ReadRejected("REAL_FINANCE_PACKET_CLEANUP_UNCONFIRMED")
        except BaseException as error:
            cleanup_failed(error)
            raise primary from None
        try:
            # Own only this original pool's checkouts/returns. SQLAlchemy may
            # swallow an idle reset failure with operational logging disabled.
            checkout_witness = PoolReadWitness(engine.pool)
            checkout_witness.attach()
            driver_witness = PacketDriverCloseWitness(engine)
            driver_witness.attach()
        except BaseException as error:
            cleanup_failed(error)
            raise primary from None
        with engine.connect() as connection, connection.begin():
            try:
                connection.execute(
                    text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                )
                connection.execute(text("SET LOCAL TIME ZONE 'UTC'"))
                _require(tuple(connection.execute(_TRANSACTION).one()) == ("on", "repeatable read"))
                _require(
                    connection.execute(text("SELECT version_num FROM public.alembic_version"))
                    .scalars()
                    .all()
                    == [SCHEMA_REVISION]
                )
                identity = _identity(connection, target)
                with Session(bind=connection, autoflush=False) as session, session.no_autoflush:
                    try:
                        packet = _fixed_packet(
                            session,
                            identity=identity,
                            snapshot_id=snapshot_id,
                            view_context=view_context,
                            calendar_receipt_id=calendar_receipt_id,
                            read_started_at=started,
                        )
                    except BaseException as error:
                        # A later session/transaction/connection exit failure must
                        # not replace an already unconfirmed primary outcome.
                        retain(error)
                        raise
                _require(_identity(connection, target) == identity)
            except BaseException as error:
                retain(error)
                raise
    except BaseException as error:
        retain(error)
    finally:
        if engine is not None:
            try:
                cleaned = dispose_checked(engine) is True
            except BaseException as error:
                cleaned = False
                cleanup_failed(error)
            if not cleaned:
                cleanup_failed()
        if driver_witness is not None:
            try:
                driver_closed = driver_witness.finish() is True
            except BaseException as error:
                driver_closed = False
                cleanup_failed(error)
            if not driver_closed:
                cleanup_failed()
        if checkout_witness is not None:
            try:
                returned = checkout_witness.finish() is True
            except BaseException as error:
                returned = False
                cleanup_failed(error)
            if not returned:
                cleanup_failed()
        if witness is not None:
            if pool_logger is not None and attachment_attempted:
                try:
                    pool_logger.removeHandler(witness)
                    if witness in pool_logger.handlers:
                        cleanup_failed()
                except BaseException as error:
                    cleanup_failed(error)
            try:
                witness.close()
            except BaseException as error:
                cleanup_failed(error)
            if witness.failed:
                cleanup_failed()
    if primary is not None:
        raise primary from None
    if packet is None:
        raise ReadRejected()
    return ReadResult(packet, started, datetime.now(UTC))
